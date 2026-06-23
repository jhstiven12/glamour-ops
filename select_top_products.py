import argparse
from pymongo import MongoClient
from datetime import datetime, timezone
from bson import ObjectId



# ── logger JSON canonico ───────────────────────────────────────────────────
sys.path.insert(0, '/home/johanhome/Documents/GLAMOUR/ops')
from logger import setup_logger, install_print_shim
log = setup_logger("ops.select_top_products")
install_print_shim(log)
MONGO_URI = "mongodb://localhost:27017/glamour"
TARGET_TOTAL = 300

client = MongoClient(MONGO_URI)
db = client.glamour


def main():
    parser = argparse.ArgumentParser(description="Deja solo los productos más importantes activos")
    parser.add_argument("--apply", action="store_true", help="Aplicar cambios")
    args = parser.parse_args()

    all_active = list(db.products.find({"active": True}, {
        "name": 1, "brandId": 1, "featured": 1, "sold": 1,
        "viewCount": 1, "reviewCount": 1, "images": 1, "price": 1
    }))

    brand_counts = {}
    for p in all_active:
        bid = p.get("brandId")
        brand_counts[bid] = brand_counts.get(bid, 0) + 1

    total = len(all_active)
    if total <= TARGET_TOTAL:
        print(f"Solo hay {total} productos activos. No es necesario reducir.")
        return

    brand_quotas = {}
    for bid, count in brand_counts.items():
        quota = round(count / total * TARGET_TOTAL)
        brand_quotas[bid] = max(1, quota)

    # Ajustar para no pasarse del target
    while sum(brand_quotas.values()) > TARGET_TOTAL:
        max_bid = max(brand_quotas, key=lambda b: brand_quotas[b])
        brand_quotas[max_bid] -= 1

    def score(p):
        return (
            int(p.get("featured", False)),
            p.get("sold", 0),
            p.get("viewCount", 0),
            p.get("reviewCount", 0),
            len(p.get("images", [])),
            p.get("price", 0),
        )

    by_brand = {}
    for p in all_active:
        bid = p.get("brandId")
        by_brand.setdefault(bid, []).append(p)

    selected_ids = set()
    for bid, quota in brand_quotas.items():
        prods = sorted(by_brand.get(bid, []), key=score, reverse=True)
        for p in prods[:quota]:
            selected_ids.add(p["_id"])

    to_deactivate = [p["_id"] for p in all_active if p["_id"] not in selected_ids]

    print(f"Productos activos actuales: {total}")
    print(f"Objetivo: {TARGET_TOTAL}")
    print(f"Seleccionados: {len(selected_ids)}")
    print(f"A desactivar: {len(to_deactivate)}\n")

    print("Distribución por marca:")
    for bid in sorted(brand_quotas, key=lambda b: brand_quotas[b], reverse=True):
        brand = db.brands.find_one({"_id": bid}, {"name": 1})
        name = brand["name"] if brand else str(bid)
        selected = len([p for p in all_active if p.get("brandId") == bid and p["_id"] in selected_ids])
        print(f"  {name:<30} seleccionados {selected:>3} / activos {brand_counts[bid]:>4}")

    if not args.apply:
        print("\n[Dry-run] Ejecuta con --apply para desactivar el resto")
        return

    now = datetime.now(timezone.utc)
    result = db.products.update_many(
        {"_id": {"$in": list(to_deactivate)}},
        {"$set": {"active": False, "updatedAt": now}}
    )
    print(f"\nDesactivados: {result.modified_count}")


if __name__ == "__main__":
    main()
