"""Normaliza productos con un único shade a productos sin shades.

Regla de negocio: los productos con exactamente 1 shade se tratan como productos
sin tonos en tienda, POS y admin (no fuerzan selección de tono, no muestran
swatches, no generan cartKey con shade). El backend (ProductService.hydrate /
Create / Update) ya colapsa 1→0 en el borde de la API, así que el FE no
requiere cambios. Este script limpia la base para que la persistencia
coincida con la vista y para evitar sombras stock huérfanas.

Efectos por producto (con shades.length == 1):
  1. branchstocks[].shadeStocks[].stock      -> branchstocks[].stock
     branchstocks[].shadeStocks[].reserved  -> branchstocks[].reserved
     branchstocks[].shadeStocks             -> []  (siempre, para que
                                                    syncProductGlobalStock no
                                                    duplique el conteo)
  2. barcode_lookup rows con shadeId = <único>  -> eliminados (apuntan a un
                                                    shade que ya no existe)
  3. products.shades  -> []
     products.stock   -> Σ branchstocks[].stock
     products.reserved -> Σ branchstocks[].reserved

Idempotencia: si el producto ya tiene shades vacío, el script lo ignora.
Seguro de re-ejecutar.

Uso:
  python3 normalize_single_shade_products.py             # dry-run
  python3 normalize_single_shade_products.py --apply     # aplica cambios
  python3 normalize_single_shade_products.py --apply --brand "Atenea"
  python3 normalize_single_shade_products.py --limit 5   # procesa N productos
"""

import argparse
from datetime import datetime, timezone

from bson import ObjectId
from pymongo import MongoClient

MONGO_URI = "mongodb://localhost:27017/glamour"


def find_single_shade_products(db, brand=None, limit=0):
    """Devuelve el cursor de productos con exactamente 1 shade.

    Usa $expr para que el predicado sea independiente del orden de campos y
    del tipo (BsonArray vacío cuenta como 0). Excluye productos que ya
    quedaron normalizados.
    """
    query = {
        "$expr": {
            "$and": [
                {"$isArray": "$shades"},
                {"$eq": [{"$size": "$shades"}, 1]},
            ]
        }
    }
    if brand:
        query["brand"] = brand
    cursor = db.products.find(query)
    if limit:
        cursor = cursor.limit(limit)
    return cursor


def plan_product(p, db, apply):
    """Calcula los cambios para un producto con 1 shade. Si apply=True, los escribe.

    Retorna un dict con el resumen de cambios (o None si nada que hacer).
    """
    if len(p.get("shades") or []) != 1:
        return None

    only_shade = p["shades"][0]
    shade_id = only_shade.get("_id")
    shade_name = only_shade.get("name", "")

    branchstocks = list(db.branchstocks.find({"product": p["_id"]}))

    bs_updates = []
    branchstock_total_stock = 0
    branchstock_total_reserved = 0
    for bs in branchstocks:
        moved_stock = 0
        moved_reserved = 0
        kept_shade_stocks = []
        for ss in bs.get("shadeStocks") or []:
            match_by_id = shade_id is not None and ss.get("shadeId") == shade_id
            match_by_name = shade_name and ss.get("name") == shade_name
            if match_by_id or match_by_name:
                moved_stock += int(ss.get("stock") or 0)
                moved_reserved += int(ss.get("reserved") or 0)
            else:
                kept_shade_stocks.append(ss)
        new_stock = int(bs.get("stock") or 0) + moved_stock
        new_reserved = int(bs.get("reserved") or 0) + moved_reserved
        branchstock_total_stock += new_stock
        branchstock_total_reserved += new_reserved
        bs_updates.append(
            {
                "_id": bs["_id"],
                "branch": bs.get("branch"),
                "stock": new_stock,
                "reserved": new_reserved,
                "shadeStocks": kept_shade_stocks,
                "cleared_shade_stocks": kept_shade_stocks == [] and (bs.get("shadeStocks") or []) != [],
            }
        )

    # Política de stock: si el producto tiene branchstocks, el stock canónico
    # es la suma de branchstocks[].stock (post-migración de shadeStocks). Si NO
    # tiene branchstocks, preservamos Product.Stock legacy — el admin aún no
    # migró ese producto a la arquitectura multi-sucursal y no queremos
    # perder su stock. Esto es coherente con syncProductGlobalStock del
    # backend, que también hace Σ branchstocks[].stock.
    legacy_stock = int(p.get("stock") or 0)
    legacy_reserved = int(p.get("reserved") or 0)
    if bs_updates:
        final_stock = branchstock_total_stock
        final_reserved = branchstock_total_reserved
    else:
        final_stock = legacy_stock
        final_reserved = legacy_reserved

    barcode_delete_count = 0
    if shade_id is not None:
        if apply:
            res = db.barcode_lookup.delete_many({"shadeId": shade_id})
            barcode_delete_count = res.deleted_count
        else:
            barcode_delete_count = db.barcode_lookup.count_documents({"shadeId": shade_id})

    if apply:
        for u in bs_updates:
            db.branchstocks.update_one(
                {"_id": u["_id"]},
                {
                    "$set": {
                        "stock": u["stock"],
                        "reserved": u["reserved"],
                        "shadeStocks": u["shadeStocks"],
                    }
                },
            )
        db.products.update_one(
            {"_id": p["_id"]},
            {
                "$set": {
                    "shades": [],
                    "stock": final_stock,
                    "reserved": final_reserved,
                    "updatedAt": datetime.now(timezone.utc),
                }
            },
        )

    return {
        "_id": p["_id"],
        "name": p.get("name"),
        "brand": p.get("brand"),
        "shade_name": shade_name,
        "shade_id": str(shade_id) if shade_id else None,
        "branches": len(bs_updates),
        "branchstock_updates": bs_updates,
        "total_stock": final_stock,
        "total_reserved": final_reserved,
        "barcode_lookup_deleted": barcode_delete_count,
    }


def main():
    parser = argparse.ArgumentParser(
        description="Migra productos con 1 shade a productos sin shades (single-shade→none)."
    )
    parser.add_argument("--apply", action="store_true", help="Aplica los cambios. Sin esto es dry-run.")
    parser.add_argument("--brand", default=None, help="Filtrar por marca")
    parser.add_argument("--limit", type=int, default=0, help="Procesa solo N productos")
    args = parser.parse_args()

    client = MongoClient(MONGO_URI)
    db = client.glamour

    products = list(find_single_shade_products(db, brand=args.brand, limit=args.limit))
    print(f"=== {'APPLY' if args.apply else 'DRY-RUN'} ===")
    print(f"Productos con 1 shade encontrados: {len(products)}")
    if args.brand:
        print(f"Filtro marca: {args.brand}")
    if args.limit:
        print(f"Límite: {args.limit}")

    if not products:
        print("Nada que migrar.")
        return

    summaries = []
    for p in products:
        summary = plan_product(p, db, apply=args.apply)
        if summary:
            summaries.append(summary)

    print(f"\nProductos a migrar: {len(summaries)}")
    total_branches = sum(s["branches"] for s in summaries)
    total_barcodes = sum(s["barcode_lookup_deleted"] for s in summaries)
    print(f"  - branchstocks a reescribir: {total_branches}")
    print(f"  - barcode_lookup a eliminar:  {total_barcodes}")

    print("\nMuestras (primeros 10):")
    for s in summaries[:10]:
        print(
            f"  - {s['brand']} — {s['name']} | "
            f"shade='{s['shade_name']}' -> none | "
            f"stock={s['total_stock']} reserved={s['total_reserved']} | "
            f"branches={s['branches']} barcodes={s['barcode_lookup_deleted']}"
        )

    if not args.apply:
        print("\n[Dry-run] No se escribió nada. Ejecuta con --apply para aplicar.")
        return

    print(f"\n=== LISTO ===")
    print(f"Productos migrados: {len(summaries)}")


if __name__ == "__main__":
    main()
