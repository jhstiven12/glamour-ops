import requests
import re
import os
import sys
import uuid
import time
import argparse
import warnings
from concurrent.futures import ThreadPoolExecutor, as_completed
from pymongo import MongoClient
from bson import ObjectId
from datetime import datetime, timezone



# ── logger JSON canonico ───────────────────────────────────────────────────
sys.path.insert(0, '/home/johanhome/Documents/GLAMOUR/ops')
from logger import setup_logger, install_print_shim
log = setup_logger("ops.import_samycosmetics")
install_print_shim(log)
warnings.filterwarnings("ignore", category=DeprecationWarning)

MONGO_URI = "mongodb://localhost:27017/glamour"
VTEX_BASE = "https://www.samycosmetics.com"
SEARCH_API = f"{VTEX_BASE}/api/io/_v/api/intelligent-search/product_search"
UPLOADS_DIR = "/home/johanhome/Documents/GLAMOUR/backend/uploads"
URL_BASE = "/uploads"
BRAND_NAME = "Samy Cosmetics"
BRAND_SLUG = "samy-cosmetics"
BRAND_DESC = "Marca colombiana de maquillaje y cuidado de la piel. Productos de alta calidad para labios, rostro, ojos y cuidado personal."
BRAND_WEBSITE = "https://www.samycosmetics.com"
DEFAULT_SLUG = "maquillaje"

client = MongoClient(MONGO_URI)
db = client.glamour

CAT_BY_SLUG = {}

CATEGORY_MAP = {
    "/Maquillaje/Labios/": "labiales",
    "/Maquillaje/Labios/Tintas/": "labiales",
    "/Maquillaje/Labios/Labiales/": "labiales",
    "/Maquillaje/Labios/Delineadores/": "delineadores",
    "/Maquillaje/Labios/Cuidado de labios/": "labiales",
    "/Maquillaje/Rostro/Bases/": "bases",
    "/Maquillaje/Rostro/Correctores/": "correctores",
    "/Maquillaje/Rostro/Rubores/": "rubores",
    "/Maquillaje/Rostro/Bronzers/": "contorno-iluminador",
    "/Maquillaje/Rostro/Iluminadores/": "contorno-iluminador",
    "/Maquillaje/Rostro/Polvos Faciales/": "polvos-compactos",
    "/Maquillaje/Rostro/Fijadores de maquillaje/": "fijadores",
    "/Maquillaje/Ojos/Delineadores/": "delineadores",
    "/Maquillaje/Ojos/Mascaras de pestañas/": "mascaras-pestanas",
    "/Maquillaje/Ojos/Sombras/": "sombras-para-ojos",
    "/Maquillaje/Ojos/Lapices/": "delineadores",
    "/Maquillaje/Cejas/": "cejas",
    "/Maquillaje/Cejas/Fijadores de cejas/": "cejas",
    "/Maquillaje/Cejas/Maquillaje de cejas/": "cejas",
    "/Accesorios/Brochas/": "brochas-pinceles",
    "/Accesorios/Brochas/Kits/": "sets-brochas",
    "/Kits/Kits de Maquillaje/": "kits-sets",
    "/SAMY Skin/Cuidado para labios/": "skin-care",
    "/SAMY Skin/Exfoliantes/": "skin-care",
    "/SAMY Skin/Rutinas/": "skin-care",
    "/SAMY Skin/Serums/": "skin-care",
    "/BYPHASSE/Capilar/Finalizadores/": "tratamientos-capilares",
    "/BYPHASSE/Cuidado de la piel/Serums/": "skin-care",
    "/KOLOR FACTORY/Labios/Labiales/": "labiales",
    "/KOLOR FACTORY/Ojos/Delineadores/": "delineadores",
    "/KOLOR FACTORY/Rostro/Correctores/": "correctores",
    "/Maquillaje/": "maquillaje",
}


def load_categories():
    global CAT_BY_SLUG
    CAT_BY_SLUG = {
        c["slug"]: {"_id": c["_id"], "slug": c["slug"], "name": c.get("name")}
        for c in db.categories.find({"active": True})
    }


def slugify(text):
    s = text.lower().strip()
    s = (s.replace("á", "a").replace("à", "a").replace("ä", "a").replace("â", "a")
           .replace("é", "e").replace("è", "e").replace("ë", "e").replace("ê", "e")
           .replace("í", "i").replace("ì", "i").replace("ï", "i").replace("î", "i")
           .replace("ó", "o").replace("ò", "o").replace("ö", "o").replace("ô", "o")
           .replace("ú", "u").replace("ù", "u").replace("ü", "u").replace("û", "u")
           .replace("ñ", "n").replace("ç", "c"))
    s = re.sub(r"\s+", "-", s)
    s = re.sub(r"[^\w\-]+", "", s)
    s = re.sub(r"\-{2,}", "-", s).strip("-")
    return s


def strip_html(html):
    if not html:
        return ""
    s = re.sub(r"<[^>]+>", " ", html)
    s = re.sub(r"\s+", " ", s).strip()
    return s


NAME_KEYWORD_MAP = [
    (["base", "bases"], "bases"),
    (["corrector", "concealer"], "correctores"),
    (["rubor", "blush"], "rubores"),
    (["sombra", "eyeshadow", "paleta"], "sombras-para-ojos"),
    (["delineador", "eyeliner", "lapiz"], "delineadores"),
    (["labial", "lipstick", "tinta", "lip"], "labiales"),
    (["mascara", "pestañas", "rimmel"], "mascaras-pestanas"),
    (["iluminador", "bronzer", "contorno"], "contorno-iluminador"),
    (["polvo", "compacto"], "polvos-compactos"),
    (["fijador", "setting spray", "fix"], "fijadores"),
    (["brocha", "pincel", "brush"], "brochas-pinceles"),
    (["kit brochas", "set brochas"], "sets-brochas"),
    (["kit", "set"], "kits-sets"),
    (["ceja", "cejas"], "cejas"),
]


def category_from_keywords(name):
    n = name.lower()
    for keywords, slug in NAME_KEYWORD_MAP:
        if any(k in n for k in keywords):
            return CAT_BY_SLUG.get(slug)
    return None


def category_from_vtex(categories, name=""):
    if not categories:
        return category_from_keywords(name) or CAT_BY_SLUG.get(DEFAULT_SLUG)
    for cat in sorted(categories, key=len, reverse=True):
        target = CATEGORY_MAP.get(cat)
        if target and target in CAT_BY_SLUG:
            if target == DEFAULT_SLUG:
                kw = category_from_keywords(name)
                if kw:
                    return kw
            return CAT_BY_SLUG[target]
    return category_from_keywords(name) or CAT_BY_SLUG.get(DEFAULT_SLUG)


def extract_images(items):
    urls = []
    for item in items:
        for img in item.get("images", []):
            u = img.get("imageUrl")
            if u and u not in urls:
                urls.append(u)
    return urls


def extract_variants(items, seen_skus):
    variants = []
    for item in items:
        sku = None
        for ref in item.get("referenceId", []):
            if ref.get("Key") == "RefId":
                sku = ref.get("Value")
                break
        if not sku:
            sku = item.get("itemId")
        if sku in seen_skus:
            continue
        seen_skus.add(sku)

        seller = item.get("sellers", [{}])[0]
        offer = seller.get("commertialOffer", {})
        price = offer.get("Price") or offer.get("spotPrice") or 0
        list_price = offer.get("ListPrice") or price
        available = offer.get("IsAvailable", True)
        stock = offer.get("AvailableQuantity", 0)

        image = ""
        imgs = item.get("images", [])
        if imgs:
            image = imgs[0].get("imageUrl", "")

        variants.append({
            "sku": str(sku),
            "name": item.get("name", "").strip(),
            "price": price,
            "compareAtPrice": list_price if list_price != price else 0,
            "stock": int(stock) if available else 0,
            "available": available,
            "attributes": {v.get("name", "Opción"): v.get("values", [""])[0] for v in item.get("variations", [])},
            "images": [image],
            "barcode": str(item.get("ean", "")) or None,
        })
    return variants


def ensure_brand():
    brand = db.brands.find_one({"slug": BRAND_SLUG})
    if brand:
        return brand["_id"]
    now = datetime.now(timezone.utc)
    return db.brands.insert_one({
        "name": BRAND_NAME,
        "slug": BRAND_SLUG,
        "description": BRAND_DESC,
        "website": BRAND_WEBSITE,
        "active": True,
        "createdAt": now,
        "updatedAt": now,
    }).inserted_id


def download_image(url, dest):
    try:
        r = requests.get(url, timeout=60, headers={"User-Agent": "Mozilla/5.0"})
        r.raise_for_status()
        ext = os.path.splitext(url.split("?")[0].split("/")[-1])[1]
        if not ext or len(ext) > 5:
            ext = ".jpg"
        ext = ext.lower()
        if ext not in (".jpg", ".jpeg", ".png", ".webp", ".gif"):
            ext = ".jpg"
        fname = f"{uuid.uuid4()}{ext}"
        path = os.path.join(dest, fname)
        with open(path, "wb") as f:
            f.write(r.content)
        return f"{URL_BASE}/{fname}"
    except Exception as e:
        print(f"      [!] Error descargando {url}: {e}")
        return None


def fetch_products():
    products = []
    page = 1
    per_page = 50
    while True:
        url = f"{SEARCH_API}/?page={page}&count={per_page}"
        print(f"   Fetching {url} ...")
        r = requests.get(url, timeout=120, headers={"User-Agent": "Mozilla/5.0", "Accept": "application/json"})
        r.raise_for_status()
        data = r.json()
        batch = data.get("products", [])
        if not batch:
            break
        products.extend(batch)
        print(f"   page {page}: {len(batch)} (total {len(products)})")
        if len(batch) < per_page:
            break
        page += 1
        time.sleep(0.2)
    return products


def variants_to_shades(variants):
    shades = []
    for v in variants:
        name = v.get("attributes", {}).get("Tono") or v.get("name") or "Único"
        name = name.strip()
        stock = int(v.get("stock", 0)) if v.get("available", True) else 0
        barcodes = []
        if v.get("sku"):
            barcodes.append(str(v["sku"]))
        if v.get("barcode"):
            barcodes.append(str(v["barcode"]))
        shades.append({
            "_id": ObjectId(),
            "name": name,
            "hex": "#FF8C6B",
            "stock": stock,
            "colorFamily": "General",
            "barcodes": barcodes,
        })
    return shades


def build_product_doc(p, brand_id, cat, images_map):
    now = datetime.now(timezone.utc)
    name = p.get("productName", "").strip()
    base_slug = slugify(name)
    slug = f"{base_slug}-{p.get('productId')}"
    product_code = f"SAMY-{p.get('productId')}"

    seen_skus = set()
    variants = extract_variants(p.get("items", []), seen_skus)
    shades = variants_to_shades(variants)
    total_stock = sum(s["stock"] for s in shades)

    images = []
    raw_urls = extract_images(p.get("items", []))
    for u in raw_urls:
        local = images_map.get(u)
        if local:
            images.append(local)

    if variants and not images and raw_urls:
        images.append(download_image(raw_urls[0], UPLOADS_DIR) or raw_urls[0])

    first_price = variants[0].get("price", 0) if variants else 0
    compare_price = None
    compares = [float(v.get("compareAtPrice", 0) or 0) for v in variants]
    if compares:
        cp = max(compares)
        if cp > first_price:
            compare_price = cp

    return {
        "name": name,
        "productCode": product_code,
        "slug": slug,
        "description": strip_html(p.get("description", "")) or f"{name} — {BRAND_NAME}.",
        "category": cat["_id"],
        "brand": BRAND_NAME,
        "brandId": brand_id,
        "shades": shades,
        "stock": total_stock,
        "tags": [],
        "images": images,
        "featured": False,
        "active": True,
        "showOnline": True,
        "source": {
            "provider": "vtex",
            "store": "samycosmetics",
            "externalId": str(p.get("productId")),
            "url": f"{VTEX_BASE}{p.get('link', '')}",
        },
        "price": first_price,
        "comparePrice": compare_price,
        "isTikTokTrend": False,
        "isBestseller": False,
        "rating": 5.0,
        "reviewCount": 0,
        "viewCount": 0,
        "sold": 0,
        "createdAt": now,
        "updatedAt": now,
    }


def main():
    parser = argparse.ArgumentParser(description="Importa productos de Samy Cosmetics (VTEX)")
    parser.add_argument("--apply", action="store_true", help="Aplicar cambios en MongoDB")
    parser.add_argument("--no-images", action="store_true", help="No descargar imágenes")
    parser.add_argument("--brand-only", default=None, help="Solo importar productos de esta marca (slug)")
    args = parser.parse_args()

    load_categories()
    if DEFAULT_SLUG not in CAT_BY_SLUG:
        print(f"[ERROR] Categoría default '{DEFAULT_SLUG}' no existe en MongoDB")
        sys.exit(1)

    print("\nCargando productos desde VTEX Intelligent Search ...")
    products = fetch_products()
    print(f"\nTotal: {len(products)}")

    brand_id = ensure_brand()

    filtered = products
    if args.brand_only:
        filtered = [p for p in products if slugify(p.get("brand", "")) == args.brand_only]
        print(f"Filtrados por marca '{args.brand_only}': {len(filtered)}/{len(products)}")

    images_map = {}
    raw_urls = []
    for p in filtered:
        raw_urls.extend(extract_images(p.get("items", [])))
    raw_urls = list(set(raw_urls))

    if not args.no_images and raw_urls:
        print(f"\nDescargando {len(raw_urls)} imágenes ...")
        os.makedirs(UPLOADS_DIR, exist_ok=True)
        with ThreadPoolExecutor(max_workers=8) as ex:
            futures = {ex.submit(download_image, u, UPLOADS_DIR): u for u in raw_urls}
            for i, fut in enumerate(as_completed(futures), 1):
                u = futures[fut]
                local = fut.result()
                if local:
                    images_map[u] = local
                if i % 50 == 0 or i == len(raw_urls):
                    print(f"      {i}/{len(raw_urls)} ...")

    docs_by_slug = {}
    distribution = {}
    for p in filtered:
        cat = category_from_vtex(p.get("categories", []), p.get("productName", ""))
        doc = build_product_doc(p, brand_id, cat, images_map)
        distribution[cat["slug"]] = distribution.get(cat["slug"], 0) + 1
        docs_by_slug[doc["slug"]] = doc

    print(f"\n=== ({'APPLY' if args.apply else 'DRY-RUN'}) ===")
    print(f"Productos: {len(docs_by_slug)}")
    print(f"Imágenes únicas: {len(images_map)}")
    print("\nDistribución:")
    for slug, count in sorted(distribution.items(), key=lambda x: -x[1]):
        print(f"  {slug:<30} {count}")

    if not args.apply:
        print("\n[Dry-run] Ejecuta con --apply")
        return

    print("\n>>> Aplicando ...")
    nuevos = 0
    actualizados = 0
    for slug, doc in docs_by_slug.items():
        existing = db.products.find_one({"source.provider": "vtex", "source.externalId": doc["source"]["externalId"]})
        if existing:
            doc["updatedAt"] = datetime.now(timezone.utc)
            doc.pop("createdAt", None)
            db.products.update_one({"_id": existing["_id"]}, {"$set": doc})
            actualizados += 1
        else:
            db.products.insert_one(doc)
            nuevos += 1

    print(f"\n=== LISTO ===")
    print(f"Nuevos: {nuevos} | Actualizados: {actualizados} | Total: {nuevos + actualizados}")
    print(f"Marca: {BRAND_NAME} ({brand_id})")


if __name__ == "__main__":
    main()
