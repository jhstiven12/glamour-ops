import requests
import re
import os
import sys
import json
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
log = setup_logger("ops.import_elaya")
install_print_shim(log)
warnings.filterwarnings("ignore", category=DeprecationWarning)

MONGO_URI = "mongodb://localhost:27017/glamour"
SHOP_BASE = "https://elayabelleza.com"
UPLOADS_DIR = "/home/johanhome/Documents/GLAMOUR/.archived-node/backend/uploads"
URL_BASE = "/uploads"
BRAND_NAME = "Elaya"
BRAND_SLUG = "elaya"
BRAND_DESC = ("Marca colombiana de maquillaje y belleza. Rostro, ojos, labios, "
              "brochas, accesorios y cuidado de la piel con tonos diseñados para "
              "pieles latinas.")
DEFAULT_SLUG = "maquillaje"

BROWSER_HEADERS = {
    "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                   "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"),
    "Accept": ("text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8"),
    "Accept-Language": "es-CO,es;q=0.9",
    "Referer": "https://elayabelleza.com/",
}

client = MongoClient(MONGO_URI)
db = client.glamour

CAT_BY_SLUG = {}


def load_categories():
    for c in db.categories.find({}, {"slug": 1}):
        CAT_BY_SLUG[c["slug"]] = c["_id"]
    if DEFAULT_SLUG not in CAT_BY_SLUG:
        raise SystemExit(f"Falta la categoria por defecto '{DEFAULT_SLUG}' en la DB")


KEYWORD_MAP = [
    (["pestanina", "pestañina", "mascara de pestañas", "mascara pestañas",
      "mascara pesta\u00f1a", "rimmel"], "mascaras-pestanas"),
    (["delineador", "eyeliner", "lapiz delineador", "l\u00e1piz delineador",
      "delineo", "lapiz de ojos", "l\u00e1piz de ojos", "lapiz para ojos",
      "l\u00e1piz para ojos", "lapiz ojos", "l\u00e1piz ojos", "cejas",
      "ceja", "lapiz de cejas", "l\u00e1piz de cejas"], "delineadores"),
    (["sombra", "eyeshadow", "paleta de sombras", "sombras cremosas",
      "paleta de ojos", "paleta ojos"], "sombras-para-ojos"),
    (["iluminador", "highlighter", "paleta de iluminadores",
      "paleta iluminador", "todo en uno", "paleta todo en uno",
      "imprescindibles en crema", "imprescindibles"], "contorno-iluminador"),
    (["contorno", "contourn", "bronzer", "bronceador", "paleta de contornos",
      "paleta de rostro", "paleta rostro"], "contorno-iluminador"),
    (["rubor", "rubores", "paleta de rubores", "blush", "creamy cheeks"], "rubores"),
    (["base", "base fluida", "base l\u00edquida", "base liquida", "base mate",
      "base de maquillaje", "base multibeneficio", "tinted foundation",
      "mini base", "corrector", "polvo", "polvos", "polvo suelto",
      "setting powder", "hd skin", "paleta de polvos", "paleta esencial",
      "prebase", "primer", "fijador", "matificante"], "bases"),
    (["labial", "lip gloss", "lip oil", "lip balm", "lipstick", "color pencil",
      "lip maximizer", "lip repair", "labios", "gloss", "brillo labial",
      "brillo", "tintura", "tinta", "click lipstick", "lipstick balm",
      "tinte", "tinte labial"], "labiales"),
    (["brocha", "pincel", "kit de brochas", "runway collection",
      "black gold", "scarlet", "flawless"], "brochas-pinceles"),
    (["esponja", "aplicador", "beauty blender", "blender", "puff"], "esponjas-aplicadores"),
    (["agua micelar", "desmaquillante", "desmaquillador", "limpiador facial",
      "agua de rosas", "limpiadora", "espuma limpiadora", "espuma bifasica",
      "espuma bif\u00e1sica", "t\u00f3nico facial", "tonico facial"], "limpiadores-faciales"),
    (["cuidado de la piel", "crema facial", "hidratante", "crema hidratante",
      "contorno de ojos", "serum facial", "s\u00e9rum facial", "serum",
      "s\u00e9rum", "protector solar", "bloqueador solar", "sunscreen",
      "spf", "mascarilla facial", "mascarilla en velo", "mascarilla arcilla",
      "mascarilla purificante", "mascarilla rosada", "ampolleta",
      "tratamiento facial", "acido hialuronico", "\u00e1cido hialur\u00f3nico"], "skin-care"),
    (["kit ", " set", "combo", "pack", "coleccion", "colecci\u00f3n",
      " beauty box", "x21", "x36", "x46", "x6 pcs", "pcs"], "kits-sets"),
    (["complemento", "accesorio", "cosmetiquera", "vanity", "maletin",
      "malet\u00edn", "tijeras", "pinzas", "espejo", "merch", "tote bag",
      "termo", "correa", "papel de arroz", "desinfectante", "neceser",
      "estuche", "silla", "encrespador", "pesta\u00f1as postizas",
      "pestañas postizas", "pesta\u00f1as"], "accesorios"),
]


def map_category(name):
    text = (name or "").lower()
    for keys, slug in KEYWORD_MAP:
        for k in keys:
            if k in text:
                return CAT_BY_SLUG.get(slug) or CAT_BY_SLUG[DEFAULT_SLUG]
    return CAT_BY_SLUG[DEFAULT_SLUG]


def slugify(text):
    s = (text or "").lower().strip()
    s = re.sub(r"\s+", "-", s)
    s = (s.replace("\u00e1", "a").replace("\u00e0", "a").replace("\u00e4", "a").replace("\u00e2", "a")
           .replace("\u00e9", "e").replace("\u00e8", "e").replace("\u00eb", "e").replace("\u00ea", "e")
           .replace("\u00ed", "i").replace("\u00ec", "i").replace("\u00ef", "i").replace("\u00ee", "i")
           .replace("\u00f3", "o").replace("\u00f2", "o").replace("\u00f6", "o").replace("\u00f4", "o")
           .replace("\u00fa", "u").replace("\u00f9", "u").replace("\u00fc", "u").replace("\u00fb", "u")
           .replace("\u00f1", "n").replace("\u00e7", "c"))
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
        "website": "https://elayabelleza.com",
        "active": True,
        "featured": False,
        "order": 0,
        "createdAt": datetime.utcnow(),
        "updatedAt": datetime.utcnow(),
    })
    print(f"   Marca creada: {BRAND_NAME} ({res.inserted_id})")
    return res.inserted_id


def new_session():
    s = requests.Session()
    s.headers.update(BROWSER_HEADERS)
    return s


def fetch_with_retry(session, url, attempts=3):
    last = None
    for _ in range(attempts):
        try:
            r = session.get(url, timeout=45)
            if r.status_code == 406:
                time.sleep(0.6)
                continue
            return r
        except Exception as e:
            last = e
            time.sleep(0.6)
    if last:
        raise last
    return None


def fetch_product_urls(session):
    urls = []
    seen = set()
    page = 1
    while True:
        url = f"{SHOP_BASE}/shop/page/{page}/" if page > 1 else f"{SHOP_BASE}/shop/"
        try:
            r = fetch_with_retry(session, url)
        except Exception as e:
            print(f"   [WARN] shop page {page} fetch err: {e}; deteniendo paginacion.")
            break
        if r is None or r.status_code != 200:
            print(f"   shop page {page}: HTTP {r.status_code if r else 'N/A'} — fin.")
            break
        hrefs = re.findall(r'href="(https://elayabelleza\.com/product/[^"]+)"', r.text)
        new = 0
        for h in hrefs:
            if h not in seen:
                seen.add(h)
                urls.append(h)
                new += 1
        print(f"   shop page {page}: {len(hrefs)} links, {new} nuevos (acum: {len(urls)})")
        if new == 0:
            break
        page += 1
        time.sleep(0.3)
    return urls


def parse_ldjson_product(html):
    for m in re.finditer(r'<script[^>]+application/ld\+json[^>]*>(.*?)</script>', html, re.DOTALL):
        try:
            d = json.loads(m.group(1))
        except Exception:
            continue
        if d.get("@type") == "Product":
            return d
        if isinstance(d.get("@graph"), list):
            for g in d["@graph"]:
                if isinstance(g, dict) and g.get("@type") == "Product":
                    return g
    return None


def normalize_image_url(u):
    u = u.split("?")[0]
    u = re.sub(r"-\d+x\d+(\.[a-zA-Z]{3,4})$", r"\1", u)
    return u


def parse_product_html(html, url):
    name = None
    sku = None
    description = None
    price = None
    in_stock = True
    images = []
    shades = []
    product_id = None

    ld = parse_ldjson_product(html)
    if ld:
        n = ld.get("name")
        name = str(n).strip() if n is not None else None
        sk = ld.get("sku")
        sku = str(sk).strip() if sk is not None else None
        ds = ld.get("description")
        description = str(ds).strip() if ds is not None else None
        of = ld.get("offers")
        if isinstance(of, dict):
            of = [of]
        prices = []
        for o in (of or []):
            ps = o.get("priceSpecification")
            if isinstance(ps, list):
                for p in ps:
                    if p.get("price") is not None:
                        try: prices.append(float(p["price"]))
                        except: pass
            if o.get("price") is not None:
                try: prices.append(float(o["price"]))
                except: pass
            av = o.get("availability", "")
            if isinstance(av, str) and "OutOfStock" in av:
                in_stock = False
        if prices:
            price = min(prices)
        img = ld.get("image")
        if isinstance(img, list):
            for i in img:
                if isinstance(i, str):
                    images.append(i)
        elif isinstance(img, str):
            images.append(img)

    if not name:
        m = re.search(r"<title>([^<]+)</title>", html)
        if m:
            t = unescape(m.group(1)).strip()
            for suf in [" - Elaya", " | Elaya", " – Elaya"]:
                if t.endswith(suf):
                    t = t[:-len(suf)].strip()
            name = t
    if not name:
        m = re.search(r'<h1[^>]*>(.*?)</h1>', html, re.DOTALL)
        if m:
            name = strip_html(m.group(1))
    if not description:
        m = re.search(r'<meta\s+property="og:description"\s+content="([^"]*)"', html)
        if m:
            description = unescape(m.group(1)).strip()
    if not sku:
        m = re.search(r'<span class="sku">([^<]*)</span>', html)
        if m:
            sku = m.group(1).strip() or None
    if product_id is None:
        m = re.search(r'data-product_id="(\d+)"', html)
        if m:
            product_id = m.group(1)
    if product_id is None:
        m = re.search(r'"product_id":\s*(\d+)', html)
        if m:
            product_id = m.group(1)

    if price is None:
        amts = []
        for m in re.finditer(
            r'<span class="woocommerce-Price-amount[^"]*"[^>]*>(.*?)</span>', html, re.DOTALL):
            blk = m.group(1)
            txt = unescape(re.sub(r"<[^>]+>", "", blk))
            digits = re.sub(r"[^\d]", "", txt)
            if digits:
                try: amts.append(int(digits))
                except: pass
        if amts:
            price = float(min(amts))

    html_imgs = re.findall(
        r'<img[^>]+src="(https://elayabelleza\.com/wp-content/uploads/[^"]+\.(?:jpg|jpeg|png|webp)[^"]*)"',
        html, re.IGNORECASE)
    for i in html_imgs:
        images.append(i)

    seen = set()
    norm_imgs = []
    for i in images:
        n = normalize_image_url(i)
        if n not in seen and "elayabelleza.com/wp-content/uploads" in n:
            seen.add(n)
            norm_imgs.append(n)
    images = norm_imgs

    for m in re.finditer(
        r'<select[^>]*name="(attribute_pa_[^"]+)"[^>]*>(.*?)</select>', html, re.DOTALL):
        opts = []
        for o in re.finditer(
            r'<option[^>]*value="([^"]*)"[^>]*>([^<]*)</option>', m.group(2)):
            val = o.group(1).strip()
            label = unescape(o.group(2)).strip()
            if not val or not label:
                continue
            low = label.lower()
            if low in ("elige una opcion", "elige una opción",
                       "elige una opci\u00f3n", "selecciona una opción",
                       "selecciona una opcion", "choose an option"):
                continue
            opts.append(label)
        if opts:
            shades = [{"name": lab} for lab in opts]
            break

    if not shades:
        shades = [{"name": "\u00danico"}]

    return {
        "url": url,
        "name": name or "Producto sin nombre",
        "sku": sku,
        "description": description or "",
        "price": price if price is not None else 0.0,
        "in_stock": in_stock,
        "images": images,
        "shades": shades,
        "product_id": product_id,
    }


def make_product_code(p):
    pid = p.get("product_id")
    if pid:
        code = f"ELAYA-{pid}"
        if re.match(r"^[A-Z0-9-]{2,30}$", code):
            return code
    sku = (p.get("sku") or "").upper()
    sku = re.sub(r"[^A-Z0-9-]", "", sku)
    if sku and re.match(r"^[A-Z0-9-]{2,28}$", sku):
        code = f"ELAYA-{sku}"
        if re.match(r"^[A-Z0-9-]{2,30}$", code):
            return code
    base = slugify(p.get("name") or "producto")[:20].upper()
    base = re.sub(r"[^A-Z0-9-]", "", base) or "PROD"
    code = f"ELAYA-{base}"
    if not re.match(r"^[A-Z0-9-]{2,30}$", code):
        code = f"ELAYA-{uuid.uuid4().hex[:8].upper()}"
    return code


_img_cache = {}


def download_image(url, apply):
    if url in _img_cache:
        return _img_cache[url]
    if not apply:
        _img_cache[url] = f"{URL_BASE}/<placeholder>.jpg"
        return _img_cache[url]
    path = url.split("?")[0]
    ext = ""
    m = re.search(r"\.([a-zA-Z]{3,4})$", path)
    if m:
        ext = "." + m.group(1).lower()
    try:
        r = requests.get(url, timeout=45, stream=True,
                         headers=BROWSER_HEADERS)
        r.raise_for_status()
        if not ext:
            ctype = r.headers.get("Content-Type", "").lower()
            if "png" in ctype: ext = ".png"
            elif "webp" in ctype: ext = ".webp"
            else: ext = ".jpg"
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


def build_doc(p, brand_id):
    name = p["name"]
    product_code = make_product_code(p)
    stock = 10 if p["in_stock"] else 0
    shades = []
    for s in p["shades"]:
        shades.append({
            "_id": ObjectId(),
            "name": s["name"],
            "hex": "#FF8C6B",
            "stock": stock,
            "colorFamily": "General",
            "barcodes": [p["sku"]] if p.get("sku") else [],
        })

    description = strip_html(p["description"]) if p["description"] else ""
    if not description:
        description = f"{name} — {BRAND_NAME}. Producto de maquillaje y belleza."

    cat_id = map_category(name)

    slug_base = slugify(name) + "-" + BRAND_SLUG
    slug = slug_base
    if db.products.find_one({"slug": slug}, {"_id": 1}):
        suffix = (p.get("product_id") or "")[-6:] or uuid.uuid4().hex[:6]
        slug = f"{slug_base}-{suffix}"

    tags = ["Elaya Import"]

    doc = {
        "name": name,
        "productCode": product_code,
        "slug": slug,
        "description": description,
        "price": float(p["price"]),
        "comparePrice": None,
        "category": cat_id,
        "brand": BRAND_NAME,
        "brandId": brand_id,
        "stock": stock,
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
    return doc, p["images"]


def slug_name(slug):
    names = {
        "maquillaje": "Maquillaje", "skin-care": "Skin Care",
        "accesorios": "Accesorios", "bases": "Bases",
        "sombras-para-ojos": "Sombras para Ojos", "rubores": "Rubores",
        "contorno-iluminador": "Contorno & Iluminador",
        "delineadores": "Delineadores", "mascaras-pestanas": "Máscaras de Pestañas",
        "labiales": "Labiales", "brochas-pinceles": "Brochas & Pinceles",
        "esponjas-aplicadores": "Esponjas & Aplicadores",
        "kits-sets": "Kits & Sets", "limpiadores-faciales": "Limpiadores Faciales",
        "tratamientos-capilares": "Tratamientos Capilares",
    }
    return names.get(slug, slug)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true",
                    help="Escribe en DB y descarga imagenes (sin esto es dry-run)")
    ap.add_argument("--no-images", action="store_true",
                    help="En --apply, omite descarga (mantiene hotlinks)")
    args = ap.parse_args()

    os.makedirs(UPLOADS_DIR, exist_ok=True)
    load_categories()
    if args.apply:
        brand_id = ensure_brand()
    else:
        b = db.brands.find_one({"slug": BRAND_SLUG}, {"_id": 1})
        brand_id = b["_id"] if b else None

    session = new_session()
    print(f">>> Descubriendo URLs de productos en {SHOP_BASE}/shop/ ...")
    product_urls = fetch_product_urls(session)
    print(f"   Total URLs unicas: {len(product_urls)}\n")

    parsed = []
    failed = []
    for i, u in enumerate(product_urls, 1):
        try:
            r = fetch_with_retry(session, u)
            if r is None or r.status_code != 200:
                print(f"   [{i}/{len(product_urls)}] HTTP {r.status_code if r else 'N/A'} {u}")
                failed.append((u, f"HTTP {r.status_code if r else 'N/A'}"))
                continue
            p = parse_product_html(r.text, u)
            parsed.append(p)
            print(f"   [{i}/{len(product_urls)}] OK {p['name'][:45]:45s} "
                  f"sku={p.get('sku') or '-':8s} tonos={len(p['shades']):2d} "
                  f"imgs={len(p['images'])} precio={p['price']}")
        except Exception as e:
            print(f"   [{i}/{len(product_urls)}] [WARN] parse fail {u}: {e}")
            failed.append((u, str(e)))
        time.sleep(0.3)

    print(f"\nParseados: {len(parsed)} | Fallidos: {len(failed)}")

    docs = []
    default_hits = []
    cat_dist = {}
    total_imgs = 0
    total_shades = 0
    for p in parsed:
        doc, image_urls = build_doc(p, brand_id)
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
            default_hits.append(p["name"])

    seen_codes = {}
    for _, doc, _ in docs:
        code = doc["productCode"]
        if code in seen_codes:
            seen_codes[code] += 1
        else:
            seen_codes[code] = 1
    dup_codes = {c: n for c, n in seen_codes.items() if n > 1}

    print(f"\n=== RESUMEN {'(DRY-RUN)' if not args.apply else '(APPLY)'} ===")
    print(f"Productos: {len(docs)} | Tonos(shades): {total_shades} | "
          f"Imagenes a traer: {total_imgs}")
    if dup_codes:
        print(f"[WARN] productCode duplicados internos: {dup_codes}")
    print("\nDistribucion por categoria:")
    for s, n in sorted(cat_dist.items(), key=lambda x: -x[1]):
        print(f"   {slug_name(s):28s} {n:4d}")
    print(f"\nProductos sin mapeo (-> Maquillaje por defecto): {len(default_hits)}")
    for t in default_hits[:60]:
        print(f"   - {t}")

    if failed:
        print(f"\nProductos que fallaron al parsear/fetch ({len(failed)}):")
        for u, why in failed:
            print(f"   - {u}  ({why})")

    if not args.apply:
        print("\n[Dry-run] No se escribio nada en la DB ni se descargaron imagenes.")
        print("Ejecuta con --apply para importar.")
        return

    print(f"\n>>> Aplicando: upsert en db.products + descarga de imagenes...")
    do_images = not args.no_images
    new_n, upd_n, img_ok, img_fail = 0, 0, 0, 0

    if do_images:
        all_urls = []
        for _, _, iu in docs:
            all_urls.extend(iu)
        all_urls = list(dict.fromkeys(all_urls))
        print(f"   Descargando {len(all_urls)} imagenes unicas con 8 workers...")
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
        print(f"   Imagenes: {img_ok} descargadas, {img_fail} fallback hotlink")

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
