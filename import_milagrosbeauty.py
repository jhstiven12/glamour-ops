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
from datetime import datetime



# ── logger JSON canonico ───────────────────────────────────────────────────
sys.path.insert(0, '/home/johanhome/Documents/GLAMOUR/ops')
from logger import setup_logger, install_print_shim
log = setup_logger("ops.import_milagrosbeauty")
install_print_shim(log)
warnings.filterwarnings("ignore", category=DeprecationWarning)

MONGO_URI = "mongodb://localhost:27017/glamour"
SHOPIFY_BASE = "https://milagrosbeauty.com"
UPLOADS_DIR = "/home/johanhome/Documents/GLAMOUR/backend/uploads"
URL_BASE = "/uploads"
BRAND_NAME = "Milagros Beauty"
BRAND_SLUG = "milagros-beauty"
BRAND_DESC = "Marca colombiana de cuidado capilar, corporal y perfumes. Fórmulas para cabello maltratado, crecimiento, caspa, frizz y fragancias capilares."
BRAND_WEBSITE = "https://milagrosbeauty.com"
DEFAULT_SLUG = "cuidado-capilar"

client = MongoClient(MONGO_URI)
db = client.glamour

CAT_BY_SLUG = {}

def load_categories():
    for c in db.categories.find({}, {"slug": 1}):
        CAT_BY_SLUG[c["slug"]] = c["_id"]
    if DEFAULT_SLUG not in CAT_BY_SLUG:
        raise SystemExit(f"Falta la categoria por defecto '{DEFAULT_SLUG}'")

KEYWORD_MAP = [
    (["shampoo", "champú", "champu", "acondicionador", "shamp", "acondiciona"], "shampoo-acondicionador"),
    (["mascarilla capilar", "mascarilla", "mask capilar"], "mascarillas-capilares"),
    (["aceite capilar", "serum capilar", "oil capilar", "aceite", "serum"], "aceites-serums-capilares"),
    (["tratamiento", "keratina", "crecimiento", "rehabilitacion", "rehabilitación", "caida", "caída", "frizz", "caspa", "maltratado", "biorepolarizacion", "biorepolarización", "enrredos", "enredos", "definicion", "definición", "rizos", "antifrizz", "puntas sanas", "menos grasa", "emergencia", "reparacion", "reparación", "ultra nutritivo", "rescate instantaneo", "rescate instantáneo", "martina", "gold"], "tratamientos-capilares"),
    (["perfume capilar", "perfume para el cabello", "fragancia capilar", "fragancia y brillo"], "perfumeria-capilar"),
    (["perfume", "fragancia", "colonia", "eau de"], "perfumes-mujer"),
    (["body splash", "bodysplash", "splash corporal"], "body-splash"),
    (["crema corporal", "exfoliante corporal", "gel corporal", "hidratante corporal", "mantequilla corporal", "body", "serum corporal", "piel luminosa"], "skin-care"),
    (["crema facial", "hidratante facial", "serum facial", "sérum facial", "protector solar", "exfoliante facial", "mascarilla facial"], "skin-care"),
    (["kit", " set ", "combo", "pack", "bundle", "kids"], "kits-sets"),
    (["organizador", "cosmetiquera", "bolso", "cepillo", "peine", "accesorio", "complementos capilares"], "accesorios"),
    (["labial", "lip", "brillo", "gloss", "balsamo labial"], "labiales"),
    (["base", "bases", "polvo", "compacto"], "bases"),
    (["sombra", "paleta de sombras", "eyeshadow"], "sombras-para-ojos"),
    (["rubor", "blush"], "rubores"),
    (["delineador", "eyeliner"], "delineadores"),
    (["mascara de pestañas", "pestañas", "rimmel"], "mascaras-pestanas"),
]

def map_category(name, tags):
    text = (name + " " + " ".join(tags or [])).lower()
    for keys, slug in KEYWORD_MAP:
        for k in keys:
            if k in text:
                return CAT_BY_SLUG.get(slug) or CAT_BY_SLUG[DEFAULT_SLUG]
    # Fallback inteligente según tags
    tags_text = " ".join(tags).lower()
    if "corporal" in tags_text:
        return CAT_BY_SLUG.get("skin-care", CAT_BY_SLUG[DEFAULT_SLUG])
    if "capilar" in tags_text:
        return CAT_BY_SLUG.get("tratamientos-capilares", CAT_BY_SLUG[DEFAULT_SLUG])
    if "perfumes" in tags_text or "perfume" in tags_text:
        return CAT_BY_SLUG.get("perfumes-mujer", CAT_BY_SLUG[DEFAULT_SLUG])
    if "kids" in tags_text:
        return CAT_BY_SLUG.get("kits-sets", CAT_BY_SLUG[DEFAULT_SLUG])
    return CAT_BY_SLUG[DEFAULT_SLUG]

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
    s = re.sub(r"-{2,}", "-", s).strip("-")
    return s

def strip_html(html):
    if not html: return ""
    s = re.sub(r"<[^>]+>", " ", html)
    s = re.sub(r"\s+", " ", s).strip()
    return s

def ensure_brand():
    b = db.brands.find_one({"slug": BRAND_SLUG})
    if b: return b["_id"]
    res = db.brands.insert_one({
        "name": BRAND_NAME, "slug": BRAND_SLUG, "logo": "",
        "description": BRAND_DESC, "country": "Colombia",
        "website": BRAND_WEBSITE, "active": True, "featured": False, "order": 0,
        "createdAt": datetime.utcnow(), "updatedAt": datetime.utcnow(),
    })
    print(f"   Marca creada: {BRAND_NAME} ({res.inserted_id})")
    return res.inserted_id

def fetch_all_products():
    all_p = []
    page = 1
    while True:
        url = f"{SHOPIFY_BASE}/products.json?limit=250&page={page}"
        print(f"   Fetching {url} ...")
        r = requests.get(url, timeout=30)
        if r.status_code != 200: break
        ps = r.json().get("products", [])
        if not ps: break
        all_p.extend(ps)
        print(f"   page {page}: {len(ps)} (total {len(all_p)})")
        if len(ps) < 250: break
        page += 1
        time.sleep(0.3)
    return all_p

_img_cache = {}

def download_image(url, apply):
    if url in _img_cache: return _img_cache[url]
    if not apply:
        _img_cache[url] = f"{URL_BASE}/<placeholder>.jpg"
        return _img_cache[url]
    ext = ""
    m = re.search(r"\.([a-zA-Z]{3,4})(?:\?|$)", url.split("?")[0])
    if m: ext = "." + m.group(1).lower()
    try:
        r = requests.get(url, timeout=45, stream=True)
        r.raise_for_status()
        if not ext:
            ct = r.headers.get("Content-Type", "").lower()
            ext = ".jpg" if "jpeg" in ct or "jpg" in ct else (
                  ".png" if "png" in ct else ".webp" if "webp" in ct else ".jpg")
        fname = f"{uuid.uuid4().hex}{ext}"
        dst = os.path.join(UPLOADS_DIR, fname)
        with open(dst, "wb") as f:
            for chunk in r.iter_content(8192): f.write(chunk)
        _img_cache[url] = f"{URL_BASE}/{fname}"
        return _img_cache[url]
    except Exception as e:
        _img_cache[url] = url
        return url

def build_doc(p, brand_id, apply):
    name = p.get("title", "").strip()
    sid = p.get("id")
    product_code = f"LULA-{sid}"
    tags = [t for t in (p.get("tags") or []) if t] + ["Lula Beauty Import"]

    variants = p.get("variants", [])
    shades = []
    total_stock = 0
    prices = []
    compares = []
    for v in variants:
        vname = (v.get("title") or "Único").strip()
        if vname.lower() in ("default title", "") or not vname: vname = "Único"
        avail = v.get("available", False)
        sstock = 10 if avail else 0
        total_stock += sstock
        prices.append(float(v.get("price") or 0))
        if v.get("compare_at_price"):
            compares.append(float(v["compare_at_price"]))
        sku = v.get("sku")
        shades.append({
            "_id": ObjectId(), "name": vname, "hex": "#FF8C6B",
            "stock": sstock, "colorFamily": "General",
            "barcodes": [sku] if sku else [],
        })

    price = min(prices) if prices else 0
    compare_price = None
    if compares:
        cp = max(compares)
        if cp > price: compare_price = cp

    img_urls = []
    seen = set()
    for img in p.get("images", []):
        s = img.get("src")
        if s and s not in seen:
            seen.add(s); img_urls.append(s)
    for v in variants:
        fi = v.get("featured_image") or {}
        s = fi.get("src")
        if s and s not in seen:
            seen.add(s); img_urls.append(s)

    cat_id = map_category(name, p.get("tags"))
    slug_base = slugify(name) + "-" + BRAND_SLUG
    slug = slug_base
    existing = db.products.find_one({"slug": slug}, {"_id": 1})
    if existing: slug = f"{slug_base}-{str(sid)[-6:]}"

    description = strip_html(p.get("body_html")) or f"{name} — Milagros Beauty. Producto de cuidado capilar y belleza."

    return {
        "name": name, "productCode": product_code, "slug": slug,
        "description": description, "price": price, "comparePrice": compare_price,
        "category": cat_id, "brand": BRAND_NAME, "brandId": brand_id,
        "stock": total_stock, "images": [], "shades": shades,
        "active": True, "showOnline": True,
        "createdAt": datetime.utcnow(), "updatedAt": datetime.utcnow(),
        "tags": tags, "isTikTokTrend": False, "isBestseller": False,
        "rating": 5.0, "reviewCount": 0, "viewCount": 0, "sold": 0,
    }, img_urls

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--no-images", action="store_true")
    args = ap.parse_args()

    os.makedirs(UPLOADS_DIR, exist_ok=True)
    load_categories()
    if args.apply:
        brand_id = ensure_brand()
    else:
        b = db.brands.find_one({"slug": BRAND_SLUG}, {"_id": 1})
        brand_id = b["_id"] if b else None

    products = fetch_all_products()
    print(f"\nTotal: {len(products)}")

    docs = []
    default_hits = []
    cat_dist = {}
    total_imgs = 0
    total_shades = 0

    for p in products:
        doc, img_urls = build_doc(p, brand_id, args.apply and not args.no_images)
        docs.append((p, doc, img_urls))
        total_imgs += len(img_urls)
        total_shades += len(doc["shades"])
        cslug = None
        for s, oid in CAT_BY_SLUG.items():
            if oid == doc["category"]:
                cslug = s; break
        cat_dist[cslug] = cat_dist.get(cslug, 0) + 1
        if cslug == DEFAULT_SLUG:
            default_hits.append(p.get("title"))

    print(f"\n=== {'(APPLY)' if args.apply else '(DRY-RUN)'} ===")
    print(f"Productos: {len(docs)} | Tonos: {total_shades} | Imgs: {total_imgs}")
    print(f"Imgs únicas: {len(_img_cache)}")
    print("\nDistribución:")
    for s, n in sorted(cat_dist.items(), key=lambda x: -x[1]):
        print(f"  {s:30s} {n:4d}")
    print(f"\nDefault: {len(default_hits)}")
    for t in default_hits[:15]: print(f"  - {t}")

    if not args.apply:
        print("\n[Dry-run] Ejecuta con --apply")
        return

    print(f"\n>>> Aplicando...")

    if not args.no_images:
        all_urls = []
        for _, _, iu in docs: all_urls.extend(iu)
        all_urls = list(dict.fromkeys(all_urls))
        print(f"   Descargando {len(all_urls)} imágenes (8 workers)...")
        with ThreadPoolExecutor(max_workers=8) as ex:
            futs = {ex.submit(download_image, u, True): u for u in all_urls}
            done = 0
            for fut in as_completed(futs):
                fut.result()
                done += 1
                if done % 100 == 0: print(f"      {done}/{len(all_urls)}...")

    new_n, upd_n = 0, 0
    for p, doc, img_urls in docs:
        if not args.no_images:
            doc["images"] = [download_image(u, True) for u in img_urls]
        else:
            doc["images"] = img_urls[:5]

        existing = db.products.find_one({"productCode": doc["productCode"]})
        if existing:
            old_shades = existing.get("shades", [])
            for ns in doc["shades"]:
                for os_ in old_shades:
                    if os_.get("name") == ns["name"] and "_id" in os_:
                        ns["_id"] = os_["_id"]
            db.products.update_one({"_id": existing["_id"]}, {"$set": {
                "name": doc["name"], "category": doc["category"], "stock": doc["stock"],
                "shades": doc["shades"], "price": doc["price"], "comparePrice": doc["comparePrice"],
                "images": doc["images"], "description": doc["description"],
                "brandId": doc["brandId"], "tags": doc["tags"],
                "updatedAt": datetime.utcnow(),
            }})
            upd_n += 1
        else:
            db.products.insert_one(doc)
            new_n += 1

    print(f"\n=== LISTO ===")
    print(f"Nuevos: {new_n} | Actualizados: {upd_n} | Total: {new_n + upd_n}")
    print(f"Marca: {BRAND_NAME} ({brand_id})")

if __name__ == "__main__":
    main()
