import argparse
from pymongo import MongoClient
from datetime import datetime, timezone
from bson import ObjectId



# ── logger JSON canonico ───────────────────────────────────────────────────
sys.path.insert(0, '/home/johanhome/Documents/GLAMOUR/ops')
from logger import setup_logger, install_print_shim
log = setup_logger("ops.balance_categories")
install_print_shim(log)
MONGO_URI = "mongodb://localhost:27017/glamour"
TARGET_TOTAL = 300
MIN_PER_CAT = 2

client = MongoClient(MONGO_URI)
db = client.glamour


def score(p):
    return (
        int(p.get("featured", False)),
        p.get("sold", 0),
        p.get("viewCount", 0),
        p.get("reviewCount", 0),
        len(p.get("images", [])),
        p.get("price", 0),
    )


def main():
    parser = argparse.ArgumentParser(description="Garantiza al menos 2 productos activos por categoría")
    parser.add_argument("--apply", action="store_true", help="Aplicar cambios")
    args = parser.parse_args()

    cats = {c["_id"]: c for c in db.categories.find({"active": True})}
    parent_ids = {c["parent"] for c in cats.values() if c.get("parent")}
    leaf_ids = {cid for cid in cats if cid not in parent_ids}

    active_counts = {}
    for cat_id in cats:
        active_counts[cat_id] = db.products.count_documents({"category": cat_id, "active": True})

    deficits = {}
    to_activate = []
    for cat_id, count in active_counts.items():
        if cat_id not in leaf_ids:
            continue
        if cats[cat_id]["slug"] == "test":
            continue
        if count >= MIN_PER_CAT:
            continue
        need = MIN_PER_CAT - count
        candidates = list(db.products.find({
            "category": cat_id,
            "active": False,
        }, {
            "name": 1, "featured": 1, "sold": 1, "viewCount": 1,
            "reviewCount": 1, "images": 1, "price": 1
        }).sort("_id", 1))
        candidates.sort(key=score, reverse=True)
        selected = candidates[:need]
        deficits[cats[cat_id]["slug"]] = {
            "cat_id": cat_id,
            "current": count,
            "need": need,
            "selected": selected,
        }
        to_activate.extend([p["_id"] for p in selected])

    print("Categorías con déficit:")
    for slug, info in sorted(deficits.items()):
        print(f"  {slug:<35} actual={info['current']}  necesita={info['need']}")
        for p in info["selected"]:
            print(f"      + {p['name']}")

    current_active = db.products.count_documents({"active": True})
    projected = current_active + len(to_activate)
    print(f"\nActivos actuales: {current_active}")
    print(f"A reactivar: {len(to_activate)}")
    print(f"Proyectado: {projected}")

    if not args.apply:
        print("\n[Dry-run] Ejecuta con --apply")
        return

    now = datetime.now(timezone.utc)
    if to_activate:
        res = db.products.update_many(
            {"_id": {"$in": to_activate}},
            {"$set": {"active": True, "updatedAt": now}}
        )
        print(f"\nReactivados: {res.modified_count}")

    # Si nos pasamos del target, reducir proporcionalmente de marcas con exceso
    new_active = db.products.count_documents({"active": True})
    if new_active > TARGET_TOTAL:
        excess = new_active - TARGET_TOTAL
        print(f"\nExceso sobre {TARGET_TOTAL}: {excess}")

        brand_counts = {}
        for p in db.products.find({"active": True}, {"brandId": 1}):
            brand_counts[p.get("brandId")] = brand_counts.get(p.get("brandId"), 0) + 1

        # Ordenar marcas por cantidad descendente
        sorted_brands = sorted(brand_counts.items(), key=lambda x: -x[1])
        removable = []
        for bid, count in sorted_brands:
            prods = list(db.products.find({
                "active": True,
                "brandId": bid,
            }, {
                "name": 1, "category": 1, "featured": 1, "sold": 1,
                "viewCount": 1, "reviewCount": 1, "images": 1, "price": 1
            }).sort("_id", 1))
            prods.sort(key=score)
            for p in prods:
                cat_id = p.get("category")
                if cat_id and db.products.count_documents({"category": cat_id, "active": True}) > MIN_PER_CAT:
                    removable.append(p["_id"])
                    if len(removable) >= excess:
                        break
            if len(removable) >= excess:
                break

        if removable:
            db.products.update_many(
                {"_id": {"$in": removable}},
                {"$set": {"active": False, "updatedAt": now}}
            )
            print(f"Desactivados por exceso: {len(removable)}")

    final_active = db.products.count_documents({"active": True})
    print(f"\nActivos finales: {final_active}")


if __name__ == "__main__":
    main()
