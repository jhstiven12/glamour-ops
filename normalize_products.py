import argparse
import re
from datetime import datetime, timezone
from html import unescape

from bson import ObjectId
from pymongo import MongoClient



# ── logger JSON canonico ───────────────────────────────────────────────────
sys.path.insert(0, '/home/johanhome/Documents/GLAMOUR/ops')
from logger import setup_logger, install_print_shim
log = setup_logger("ops.normalize_products")
install_print_shim(log)
MONGO_URI = "mongodb://localhost:27017/glamour"

HTML_TAG_RE = re.compile(r"<[^>]+>")
WHITESPACE_RE = re.compile(r"\s+")


def strip_html(text):
    if not text:
        return ""
    s = HTML_TAG_RE.sub(" ", text)
    s = unescape(s)
    s = WHITESPACE_RE.sub(" ", s).strip()
    return s


def ensure_shades(product):
    shades = product.get("shades") or []
    if shades:
        return shades, False

    variants = product.get("variants") or []
    if variants:
        new_shades = []
        for v in variants:
            name = v.get("attributes", {}).get("Tono") or v.get("name") or "Único"
            name = name.strip()
            stock = int(v.get("stock", 0)) if v.get("available", True) else 0
            barcodes = []
            if v.get("sku"):
                barcodes.append(str(v["sku"]))
            if v.get("barcode"):
                barcodes.append(str(v["barcode"]))
            new_shades.append({
                "_id": ObjectId(),
                "name": name,
                "hex": "#FF8C6B",
                "stock": stock,
                "colorFamily": "General",
                "barcodes": barcodes,
            })
        return new_shades, True

    return [{
        "_id": ObjectId(),
        "name": "Único",
        "hex": "#FF8C6B",
        "stock": int(product.get("stock", 0) or 0),
        "colorFamily": "General",
        "barcodes": [],
    }], True


def compute_stock(shades):
    return sum(int(s.get("stock", 0) or 0) for s in shades)


def compute_compare_price(product):
    variants = product.get("variants") or []
    compares = [float(v.get("compareAtPrice", 0) or 0) for v in variants]
    price = float(product.get("price", 0) or 0)
    valid = [c for c in compares if c > price]
    if valid:
        return max(valid)
    return product.get("comparePrice")


def generate_product_code(product):
    source = product.get("source", {})
    ext = source.get("externalId")
    if ext:
        provider = source.get("provider", "")
        if provider == "vtex":
            return f"SAMY-{ext}"
        return f"{provider.upper()}-{ext}"
    sku = product.get("sku")
    if sku:
        return str(sku)
    return f"GLAM-{str(product['_id'])[-8:]}"


def normalize_product(product):
    now = datetime.now(timezone.utc)
    changes = []
    set_doc = {}
    unset_doc = {}

    if "showOnline" not in product:
        set_doc["showOnline"] = True
        changes.append("showOnline default true")

    if "active" not in product:
        set_doc["active"] = True
        changes.append("active default true")

    if "stock" not in product:
        set_doc["stock"] = 0
        changes.append("stock default 0")

    if "tags" not in product:
        set_doc["tags"] = []
        changes.append("tags default []")

    for field, default in [
        ("rating", 5.0),
        ("reviewCount", 0),
        ("viewCount", 0),
        ("sold", 0),
        ("isTikTokTrend", False),
        ("isBestseller", False),
    ]:
        if field not in product:
            set_doc[field] = default
            changes.append(f"{field} default")

    if "createdAt" not in product:
        set_doc["createdAt"] = now
        changes.append("createdAt default")

    if "productCode" not in product or not product.get("productCode"):
        set_doc["productCode"] = generate_product_code(product)
        changes.append("productCode generado")

    if "description" not in product:
        set_doc["description"] = f"{product.get('name', '')} — {product.get('brand', 'GLAMOUR')}."
        changes.append("description default")

    shades, shades_changed = ensure_shades(product)
    if shades_changed:
        set_doc["shades"] = shades
        changes.append(f"shades creados ({len(shades)})")
        set_doc["stock"] = compute_stock(shades)
        changes.append("stock recalculado desde shades")

    if "variants" in product:
        unset_doc["variants"] = ""
        changes.append("variants removido")

    compare_price = compute_compare_price(product)
    if compare_price is not None:
        set_doc["comparePrice"] = compare_price
        changes.append("comparePrice desde variants")
    if "compareAtPrice" in product:
        unset_doc["compareAtPrice"] = ""
        changes.append("compareAtPrice removido")

    if "attributes" in product and not product.get("attributes"):
        unset_doc["attributes"] = ""
        changes.append("attributes vacío removido")

    set_doc["updatedAt"] = now
    return set_doc, unset_doc, changes


def main():
    parser = argparse.ArgumentParser(description="Normaliza productos al schema canónico de GLAMOUR")
    parser.add_argument("--apply", action="store_true", help="Aplicar cambios en MongoDB")
    parser.add_argument("--brand", default=None, help="Filtrar por marca")
    parser.add_argument("--limit", type=int, default=0, help="Procesar solo N productos")
    args = parser.parse_args()

    client = MongoClient(MONGO_URI)
    db = client.glamour

    query = {}
    if args.brand:
        query["brand"] = args.brand

    cursor = db.products.find(query)
    if args.limit:
        cursor = cursor.limit(args.limit)

    products = list(cursor)

    stats = {"ok": 0, "fixed": 0}
    samples = []

    for p in products:
        set_doc, unset_doc, changes = normalize_product(p)
        if not changes:
            stats["ok"] += 1
            continue

        stats["fixed"] += 1
        if len(samples) < 10:
            samples.append({
                "_id": p["_id"],
                "name": p.get("name"),
                "brand": p.get("brand"),
                "changes": changes,
            })

        if args.apply:
            update = {"$set": set_doc}
            if unset_doc:
                update["$unset"] = unset_doc
            db.products.update_one({"_id": p["_id"]}, update)

    print(f"=== {'APPLY' if args.apply else 'DRY-RUN'} ===")
    print(f"Productos analizados: {len(products)}")
    print(f"Sin cambios: {stats['ok']}")
    print(f"A corregir: {stats['fixed']}")

    print("\nMuestras de correcciones:")
    for s in samples:
        print(f"\n{s['brand']} — {s['name']}")
        for c in s["changes"]:
            print(f"  - {c}")

    if not args.apply:
        print("\n[Dry-run] No se escribió nada. Ejecuta con --apply para aplicar.")
        return

    print(f"\n=== LISTO ===")
    print(f"Productos corregidos: {stats['fixed']}")


if __name__ == "__main__":
    main()
