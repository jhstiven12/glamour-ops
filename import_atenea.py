import requests
import re
import os
import sys
import uuid
import time
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from pymongo import MongoClient
from bson import ObjectId
from datetime import datetime
from html import unescape

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from logger import setup_logger, log_progress, section

MONGO_URI = "mongodb://localhost:27017/glamour"
SHOPIFY_BASE = "https://ateneaprofesional.com"
UPLOADS_DIR = "/home/johanhome/Documents/GLAMOUR/.archived-node/backend/uploads"
URL_BASE = "/uploads"
BRAND_NAME = "Atenea Profesional"
BRAND_SLUG = "atenea-profesional"
BRAND_DESC = ("Marca colombiana de maquillaje profesional con pigmentos de alta "
              "intensidad, fórmulas de larga duración y tonos diseñados para "
              "pieles latinas. Rostro, ojos, labios, brochas y kits.")
DEFAULT_SLUG = "maquillaje"

client = MongoClient(MONGO_URI)
db = client.glamour

CAT_BY_SLUG = {}

log = setup_logger("ops.import.atenea", brand=BRAND_SLUG)


def load_categories():
    for c in db.categories.find({}, {"slug": 1}):
        CAT_BY_SLUG[c["slug"]] = c["_id"]
    if DEFAULT_SLUG not in CAT_BY_SLUG:
        log.error("categories.missing_default", expected=DEFAULT_SLUG)
        raise SystemExit(f"Falta la categoria por defecto '{DEFAULT_SLUG}' en la DB")


KEYWORD_MAP = [
    (["pestañina", "pestanina", "mascara de pestañas", "mascara pestañas"], "mascaras-pestanas"),
    (["delineador", "eyeliner", "gel delineador", "lapiz delineador"], "delineadores"),
    (["sombra", "eyeshadow", "paleta de sombras", "sombras cremosas"], "sombras-para-ojos"),
    (["capilar", "rescate capilar", "ampolleta", "crecimiento capilar"], "tratamientos-capilares"),
    (["protector solar", "bloqueador solar", "sunscreen", "spf", "aqua waves",
      "mascarilla en velo", "mascarilla facial"], "skin-care"),
    (["agua limpiadora", "desmaquillante", "limpiador facial", "algodón", "algodon"], "limpiadores-faciales"),
    (["adhesivo", "pestañas postizas", "pestañas-postizas", "pestañas individuales", "pestañas",
      "lashes", "pegamento para pestañas", "cosmetiquera", "vanity", "maletin", "maletín",
      "tijeras", "pinzas", "espejo", "merch", "tote bag", "termo", "correa",
      "maleta maquillador", "papel de arroz", "desinfectante", "hand sanitizer",
      "case + hand", "accesorio"], "accesorios"),
    (["tinta de maquillaje", "serum tinted", "tinted foundation", "base de maquillaje",
      "base liquida", "base líquida", "mini base", "base "], "bases"),
    (["corrector"], "bases"),
    (["polvo", "polvos", "polvo suelto", "setting powder", "hd skin", "paleta de polvos"], "bases"),
    (["primer", "gummy primer"], "bases"),
    (["creamy cheeks"], "rubores"),
    (["rubor", "rubores", "paleta de rubores"], "rubores"),
    (["bronzer", "bronceador", "contorno", "contourn", "contornos e iluminador",
      "paleta de contornos"], "contorno-iluminador"),
    (["iluminador", "highlighter", "paleta de iluminadores"], "contorno-iluminador"),
    (["fijador", "setting spray"], "maquillaje"),
    (["labial", "lip gloss", "lip oil", "lip balm", "lipstick", "color pencil",
      "lip maximizer", "lip repair", "labios", "gloss", "brillo labial",
      "click lipstick", "lipstick balm"], "labiales"),
    (["brocha", "pincel", "kit de brochas", "runway collection", "black gold",
      "scarlet", "flawless"], "brochas-pinceles"),
    (["esponja", "aplicador", "beauty blender"], "esponjas-aplicadores"),
    (["entrelazos", "kit ", " set", "combo", "x21", "x36", "x46", "x6 pcs", "pcs",
      "kits & sets"], "kits-sets"),
]


def map_category(name, tags):
    text = (name + " " + " ".join(tags or [])).lower()
    for keys, slug in KEYWORD_MAP:
        for k in keys:
            if k in text:
                return CAT_BY_SLUG.get(slug) or CAT_BY_SLUG[DEFAULT_SLUG]
    return CAT_BY_SLUG[DEFAULT_SLUG]


def slugify(text):
    s = text.lower().strip()
    s = re.sub(r"\s+", "-", s)
    s = (s.replace("á", "a").replace("à", "a").replace("ä", "a").replace("â", "a")
           .replace("é", "e").replace("è", "e").replace("ë", "e").replace("ê", "e")
           .replace("í", "i").replace("ì", "i").replace("ï", "i").replace("î", "i")
           .replace("ó", "o").replace("ò", "o").replace("ö", "o").replace("ô", "o")
           .replace("ú", "u").replace("ù", "u").replace("ü", "u").replace("û", "u")
           .replace("ñ", "n").replace("ç", "c"))
    s = re.sub(r"[^\w\-]+", "", s)
    s = re.sub(r"-{2,}", "-", s).strip("-")
    return s


def strip_html(html):
    if not html:
        return ""
    s = re.sub(r"<[^>]+>", " ", html)
    s = unescape(s)
    s = re.sub(r"\s+", " ", s).strip()
    return s


def ensure_brand():
    b = db.brands.find_one({"slug": BRAND_SLUG})
    if b:
        return b["_id"]
    res = db.brands.insert_one({
        "name": BRAND_NAME,
        "slug": BRAND_SLUG,
        "logo": "",
        "description": BRAND_DESC,
        "country": "Colombia",
        "website": "https://ateneaprofesional.com",
        "active": True,
        "featured": False,
        "order": 0,
        "createdAt": datetime.utcnow(),
        "updatedAt": datetime.utcnow(),
    })
    log.info("brand.created", name=BRAND_NAME, brand_id=str(res.inserted_id))
    return res.inserted_id


def fetch_all_products():
    all_products = []
    page = 1
    while True:
        url = f"{SHOPIFY_BASE}/products.json?limit=250&page={page}"
        log.debug("source.fetch", url=url, page=page)
        resp = requests.get(url, timeout=30)
        if resp.status_code != 200:
            log.warn("source.http_error", url=url, status=resp.status_code, page=page)
            break
        products = resp.json().get("products", [])
        if not products:
            break
        all_products.extend(products)
        log.info("source.page_fetched", page=page, count=len(products), total=len(all_products))
        if len(products) < 250:
            break
        page += 1
        time.sleep(0.3)
    return all_products


_img_cache = {}


def download_image(url, apply):
    if url in _img_cache:
        return _img_cache[url]
    if not apply:
        _img_cache[url] = f"{URL_BASE}/<placeholder>.jpg"
        return _img_cache[url]
    ext = ""
    path = url.split("?")[0]
    m = re.search(r"\.([a-zA-Z]{3,4})$", path)
    if m:
        ext = "." + m.group(1).lower()
    try:
        r = requests.get(url, timeout=45, stream=True)
        r.raise_for_status()
        if not ext:
            ctype = r.headers.get("Content-Type", "").lower()
            ext = ".jpg" if "jpeg" in ctype or "jpg" in ctype else (
                  ".png" if "png" in ctype else ".webp" if "webp" in ctype else ".jpg")
        fname = f"{uuid.uuid4().hex}{ext}"
        dst = os.path.join(UPLOADS_DIR, fname)
        with open(dst, "wb") as f:
            for chunk in r.iter_content(8192):
                f.write(chunk)
        local = f"{URL_BASE}/{fname}"
        _img_cache[url] = local
        return local
    except Exception as e:
        _img_cache[url] = url
        log.warn("image.download_failed", url=url, err=e)
        return url


def build_doc(p, brand_id, apply):
    name = p.get("title", "").strip()
    sid = p.get("id")
    product_code = f"ATENEA-{sid}"
    tags = [t for t in (p.get("tags") or []) if t] + ["Atenea Import"]

    variants = p.get("variants", [])
    shades = []
    total_stock = 0
    prices = []
    compares = []
    for v in variants:
        vname = (v.get("title") or "Único").strip()
        if vname.lower() == "default title" or not vname:
            vname = "Único"
        avail = v.get("available", False)
        sstock = 10 if avail else 0
        total_stock += sstock
        prices.append(float(v.get("price") or 0))
        if v.get("compare_at_price"):
            compares.append(float(v["compare_at_price"]))
        sku = v.get("sku")
        shades.append({
            "_id": ObjectId(),
            "name": vname,
            "hex": "#FF8C6B",
            "stock": sstock,
            "colorFamily": "General",
            "barcodes": [sku] if sku else [],
        })

    price = min(prices) if prices else 0
    compare_price = None
    if compares:
        cp = max(compares)
        if cp > price:
            compare_price = cp

    image_urls = []
    seen = set()
    for img in p.get("images", []):
        src = img.get("src")
        if src and src not in seen:
            seen.add(src)
            image_urls.append(src)
    for v in variants:
        fi = v.get("featured_image") or {}
        src = fi.get("src")
        if src and src not in seen:
            seen.add(src)
            image_urls.append(src)

    cat_id = map_category(name, p.get("tags"))

    slug_base = slugify(name) + "-" + BRAND_SLUG
    slug = slug_base
    existing_slug = db.products.find_one({"slug": slug}, {"_id": 1})
    if existing_slug:
        slug = f"{slug_base}-{str(sid)[-6:]}"

    description = strip_html(p.get("body_html"))
    if not description:
        description = f"{name} — {BRAND_NAME}. Producto de maquillaje profesional."

    product_doc = {
        "name": name,
        "productCode": product_code,
        "slug": slug,
        "description": description,
        "price": price,
        "comparePrice": compare_price,
        "category": cat_id,
        "brand": BRAND_NAME,
        "brandId": brand_id,
        "stock": total_stock,
        "images": [],
        "shades": shades,
        "active": True,
        "showOnline": True,
        "createdAt": datetime.utcnow(),
        "updatedAt": datetime.utcnow(),
        "tags": tags,
        "isTikTokTrend": False,
        "isBestseller": False,
        "rating": 5.0,
        "reviewCount": 0,
        "viewCount": 0,
        "sold": 0,
    }
    return product_doc, image_urls


def slug_name(slug):
    for name, s in [("Maquillaje","maquillaje"),("Skin Care","skin-care"),
                    ("Accesorios","accesorios"),("Bases","bases"),("Sombras","sombras-para-ojos"),
                    ("Rubores","rubores"),("Contorno & Iluminador","contorno-iluminador"),
                    ("Delineadores","delineadores"),("Máscaras de Pestañas","mascaras-pestanas"),
                    ("Labiales","labiales"),("Brochas & Pinceles","brochas-pinceles"),
                    ("Esponjas & Aplicadores","esponjas-aplicadores"),("Kits & Sets","kits-sets"),
                    ("Skin Care","skin-care"),("Limpiadores Faciales","limpiadores-faciales"),
                    ("Tratamientos Capilares","tratamientos-capilares"),
                    ("Cuidado Capilar","cuidado-capilar")]:
        if s == slug: return name
    return slug


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true", help="Escribe en DB y descarga imagenes (sin esto es dry-run)")
    ap.add_argument("--no-images", action="store_true", help="En --apply, omite descarga (mantiene hotlinks)")
    args = ap.parse_args()

    op = "apply" if args.apply else "dry-run"
    slog = log.with_op(op, no_images=args.no_images)

    os.makedirs(UPLOADS_DIR, exist_ok=True)
    load_categories()
    if args.apply:
        brand_id = ensure_brand()
    else:
        b = db.brands.find_one({"slug": BRAND_SLUG}, {"_id": 1})
        brand_id = b["_id"] if b else None

    section(slog, f"import.start brand={BRAND_SLUG} op={op}")
    products = fetch_all_products()
    slog.info("source.fetched_total", count=len(products))

    docs = []
    default_hits = []
    cat_dist = {}
    total_imgs = 0
    total_shades = 0

    for p in products:
        doc, image_urls = build_doc(p, brand_id, args.apply and not args.no_images)
        docs.append((p, doc, image_urls))
        total_imgs += len(image_urls)
        total_shades += len(doc["shades"])
        cslug = None
        for s, oid in CAT_BY_SLUG.items():
            if oid == doc["category"]:
                cslug = s
                break
        cat_dist[cslug] = cat_dist.get(cslug, 0) + 1
        if cslug == DEFAULT_SLUG:
            default_hits.append((p.get("title"), p.get("tags")))

    slog.info("summary.preview",
              op=op,
              products=len(docs),
              shades=total_shades,
              images_to_fetch=total_imgs,
              unique_image_urls=len(_img_cache))
    slog.info("summary.category_distribution",
              distribution={slug_name(s) or "default": n for s, n in cat_dist.items()})
    slog.info("summary.unmapped",
              count=len(default_hits),
              sample=[{"title": t, "tags": tg} for t, tg in default_hits[:40]])

    if not args.apply:
        slog.info("dry_run.complete",
                  hint="Re-run with --apply to persist products and download images.")
        return

    section(slog, "import.apply")
    do_images = not args.no_images
    new_n, upd_n, img_ok, img_fail = 0, 0, 0, 0

    if do_images:
        all_urls = []
        for _, _, iu in docs:
            all_urls.extend(iu)
        all_urls = list(dict.fromkeys(all_urls))
        slog.info("images.download.start", unique=len(all_urls), workers=8)
        with ThreadPoolExecutor(max_workers=8) as ex:
            futs = {ex.submit(download_image, u, True): u for u in all_urls}
            done = 0
            for fut in as_completed(futs):
                local = fut.result()
                if local.startswith(URL_BASE + "/"):
                    img_ok += 1
                else:
                    img_fail += 1
                done += 1
                log_progress(slog, done, len(all_urls), label="images", every=100)
        slog.info("images.download.done", ok=img_ok, fallback=img_fail)

    for p, doc, image_urls in docs:
        if do_images:
            doc["images"] = [download_image(u, True) for u in image_urls]
        else:
            doc["images"] = image_urls[:5]

        existing = db.products.find_one({"productCode": doc["productCode"]})
        if existing:
            old_shades = existing.get("shades", [])
            for ns in doc["shades"]:
                for os_ in old_shades:
                    if os_.get("name") == ns["name"] and "_id" in os_:
                        ns["_id"] = os_["_id"]
            db.products.update_one(
                {"_id": existing["_id"]},
                {"$set": {
                    "name": doc["name"], "category": doc["category"],
                    "stock": doc["stock"], "shades": doc["shades"],
                    "price": doc["price"], "comparePrice": doc["comparePrice"],
                    "images": doc["images"], "description": doc["description"],
                    "brandId": doc["brandId"], "tags": doc["tags"],
                    "updatedAt": datetime.utcnow(),
                }})
            upd_n += 1
        else:
            db.products.insert_one(doc)
            new_n += 1

    slog.info("import.done",
              new=new_n,
              updated=upd_n,
              total=new_n + upd_n,
              brand=BRAND_NAME,
              brand_id=str(brand_id) if brand_id else None)


if __name__ == "__main__":
    main()
