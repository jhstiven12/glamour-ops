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
from html import unescape



# ── logger JSON canonico ───────────────────────────────────────────────────
sys.path.insert(0, '/home/johanhome/Documents/GLAMOUR/ops')
from logger import setup_logger, install_print_shim
log = setup_logger("ops.import_clickhair")
install_print_shim(log)
warnings.filterwarnings("ignore", category=DeprecationWarning)

MONGO_URI = "mongodb://localhost:27017/glamour"
SHOPIFY_BASE = "https://clickhair.com.co"
UPLOADS_DIR = "/home/johanhome/Documents/GLAMOUR/.archived-node/backend/uploads"
URL_BASE = "/uploads"
BRAND_NAME = "Click Hair"
BRAND_SLUG = "click-hair"
BRAND_DESC = ("Marca colombiana especializada en cuidado y styling capilar: "
              "shampoo, acondicionador, mascarillas, aceites, serums y "
              "tratamientos profesionales para todo tipo de cabello.")
DEFAULT_SLUG = "cuidado-capilar"

client = MongoClient(MONGO_URI)
db = client.glamour

CAT_BY_SLUG = {}


def load_categories():
    for c in db.categories.find({}, {"slug": 1}):
        CAT_BY_SLUG[c["slug"]] = c["_id"]
    if DEFAULT_SLUG not in CAT_BY_SLUG:
        raise SystemExit(f"Falta la categoria por defecto '{DEFAULT_SLUG}' en la DB")


# Keyword map tailored for hair care. Order matters: first match wins.
KEYWORD_MAP = [
    # Kits / sets first to avoid being overridden by component keywords
    (["kit ", " set", "combo", "x2", "x3", "duo", "dúo", "trío", "trio", "pack",
      "routine", "rutina"], "kits-sets"),
    # Skin-care / corporal (algunos productos Click Hair son body care)
    (["exfoliante", "jabón", "jabon", "corporal", "crema corporal",
      "manteca corporal", "aceite corporal", "rosas", "rosa y lichis"],
     "skin-care"),
    # Perfumes / fragrance (perfumes capilares o corporales)
    (["perfume capilar", "perfume para el cabello", "perfume"],
     "perfumeria"),
    # Shampoo / acondicionador
    (["shampoo", "champú", "champu", "shampo", "acondicionador", "conditioner",
      "co-wash", "cowash", "low poo", "no poo", "shampoo ", "crema para peinar",
      "crema de peinado"], "shampoo-acondicionador"),
    # Mascarillas capilares (incluye butters / mascarillas hidratantes)
    (["mascarilla", "mascara capilar", "hair mask", "mask capilar",
      "tratamiento intensivo", "ampolleta capilar", "tratamiento ampolla",
      "manteca", "mantecquilla", "mantequilla", "butter"], "mascarillas-capilares"),
    # Aceites y serums capilares
    (["aceite", "oil ", "serum capilar", "sérum capilar", "aceite capilar",
      "argan", "argán", "coconut oil", "keratin oil", "split end"],
     "aceites-serums-capilares"),
    # Tratamientos capilares (específicos: caída, crecimiento, queratina, vitaminas)
    (["tratamiento", "treatment", "crecimiento", "caída", "caida",
      "anti caída", "anticaida", "keratina", "queratina", "botox capilar",
      "alaciado", "alisado", "desfrizz", "frizz", "decoloración",
      "decoloracion", "toner capilar", "matizador", "matization", "ampolleta",
      "anti-dandruff", "caspa", "seborregulador", "reconstructor",
      "reestructurante", "reparador", "repair", "fibra capilar",
      "energizante", "vitalizante", "gummies", "gummy", "vitaminas",
      "vitamina", "suplemento"],
     "tratamientos-capilares"),
    # Accesorios para cabello
    (["peine", "cepillo", "secador", "plancha", "tenacillas", "tenaza",
      "rizador", "difusor", "boar bristle", "cerdas", "scrunchie",
      "colete", "collete", "goma", "horquilla", "pasador", "moño",
      "donut", "bandana", "cintillo", "vincha", "headband", "turbante",
      "gorro termico", "gorro térmico", "gorro de ducha", "toalla",
      "caperuza", "clip", "pinza"], "accesorios"),
    # Default fallback bucket - productos que sean de cabello genéricos
    (["cabello", "capilar", "hair", "pelo", "rulos", "rizos", "ondas",
      "mechones", "extensiones", "tupé", "tupe", "postizo"],
     "cuidado-capilar"),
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
        "website": "https://clickhair.com.co",
        "active": True,
        "featured": False,
        "order": 0,
        "createdAt": datetime.utcnow(),
        "updatedAt": datetime.utcnow(),
    })
    print(f"   Marca creada: {BRAND_NAME} ({res.inserted_id})")
    return res.inserted_id


def fetch_all_products():
    all_products = []
    page = 1
    while True:
        url = f"{SHOPIFY_BASE}/products.json?limit=250&page={page}"
        print(f"   Fetching {url} ...")
        resp = requests.get(url, timeout=30)
        if resp.status_code != 200:
            print(f"   HTTP {resp.status_code} en page {page}, deteniendo.")
            break
        products = resp.json().get("products", [])
        if not products:
            break
        all_products.extend(products)
        print(f"   page {page}: {len(products)} productos (total acum: {len(all_products)})")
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
        print(f"      [WARN] no se pudo descargar {url}: {e} — hotlink fallback")
        return url


def build_doc(p, brand_id, apply):
    name = p.get("title", "").strip()
    sid = p.get("id")
    product_code = f"CLICK-{sid}"
    tags = [t for t in (p.get("tags") or []) if t] + ["Click Hair Import"]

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
        description = f"{name} — {BRAND_NAME}. Producto de cuidado capilar profesional."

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
    mapping = {
        "maquillaje": "Maquillaje",
        "skin-care": "Skin Care",
        "accesorios": "Accesorios",
        "perfumeria": "Perfumería",
        "cuidado-capilar": "Cuidado Capilar",
        "bases": "Bases",
        "sombras-para-ojos": "Sombras para Ojos",
        "rubores": "Rubores",
        "contorno-iluminador": "Contorno & Iluminador",
        "delineadores": "Delineadores",
        "mascaras-pestanas": "Máscaras de Pestañas",
        "labiales": "Labiales",
        "brochas-pinceles": "Brochas & Pinceles",
        "esponjas-aplicadores": "Esponjas & Aplicadores",
        "kits-sets": "Kits & Sets",
        "perfumes-mujer": "Perfumes Mujer",
        "body-splash": "Body Splash",
        "sets-regalo": "Sets Regalo",
        "hidratantes-cremas": "Hidratantes & Cremas",
        "serums-faciales": "Serums Faciales",
        "limpiadores-faciales": "Limpiadores Faciales",
        "shampoo-acondicionador": "Shampoo & Acondicionador",
        "mascarillas-capilares": "Mascarillas Capilares",
        "aceites-serums-capilares": "Aceites & Serums Capilares",
        "tratamientos-capilares": "Tratamientos Capilares",
        "esmaltes-unas": "Esmaltes para Uñas",
    }
    return mapping.get(slug, slug)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true", help="Escribe en DB y descarga imagenes (sin esto es dry-run)")
    ap.add_argument("--no-images", action="store_true", help="En --apply, omite descarga (mantiene hotlinks)")
    args = ap.parse_args()

    os.makedirs(UPLOADS_DIR, exist_ok=True)
    load_categories()
    if args.apply:
        brand_id = ensure_brand()
    else:
        b = db.brands.find_one({"slug": BRAND_SLUG}, {"_id": 1})
        brand_id = b["_id"] if b else None

    products = fetch_all_products()
    print(f"\nTotal productos obtenidos: {len(products)}")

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

    print(f"\n=== RESUMEN {'(DRY-RUN)' if not args.apply else '(APPLY)'} ===")
    print(f"Productos: {len(docs)} | Tonos(shades): {total_shades} | Imágenes a traer: {total_imgs}")
    print(f"Imágenes únicas: {len(_img_cache)}")
    print("\nDistribución por categoría:")
    for s, n in sorted(cat_dist.items(), key=lambda x: -x[1]):
        print(f"   {slug_name(s):28s} {n:4d}")
    print(f"\nProductos sin mapeo (-> {slug_name(DEFAULT_SLUG)} por defecto): {len(default_hits)}")
    for t, tg in default_hits[:40]:
        print(f"   - {t}  | tags={tg}")

    if not args.apply:
        print("\n[Dry-run] No se escribió nada en la DB ni se descargaron imágenes.")
        print("Ejecuta con --apply para importar.")
        return

    print(f"\n>>> Aplicando: upsert en db.products + descarga de imágenes...")
    do_images = not args.no_images
    new_n, upd_n, img_ok, img_fail = 0, 0, 0, 0

    if do_images:
        all_urls = []
        for _, _, iu in docs:
            all_urls.extend(iu)
        all_urls = list(dict.fromkeys(all_urls))
        print(f"   Descargando {len(all_urls)} imágenes únicas con 8 workers...")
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
                if done % 100 == 0:
                    print(f"      {done}/{len(all_urls)}...")
        print(f"   Imágenes: {img_ok} descargadas, {img_fail} fallback hotlink")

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

    print(f"\n=== LISTO ===")
    print(f"Nuevos: {new_n} | Actualizados: {upd_n} | Total: {new_n + upd_n}")
    print(f"Marca: {BRAND_NAME} ({brand_id})")


if __name__ == "__main__":
    main()
