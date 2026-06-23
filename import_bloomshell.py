import requests
import json
import re
from html import unescape
from pymongo import MongoClient
from bson import ObjectId
from datetime import datetime
import time




# ── logger JSON canonico ───────────────────────────────────────────────────
sys.path.insert(0, '/home/johanhome/Documents/GLAMOUR/ops')
from logger import setup_logger, install_print_shim
log = setup_logger("ops.import_bloomshell")
install_print_shim(log)
def strip_html(html):
    if not html:
        return ""
    s = re.sub(r"<[^>]+>", " ", html)
    s = unescape(s)
    s = re.sub(r"\s+", " ", s).strip()
    return s

# MongoDB Setup
client = MongoClient("mongodb://localhost:27017/glamour")
db = client.glamour

# Heuristic category mapping since Bloomshell uses different categories
SUB_MAP = {
    "69f501159c74d673f009bbdf": ["base", "corrector", "primer", "polvo", "fijador"], # Bases/Rostro
    "69f501159c74d673f009bbe3": ["rubor", "blush"], # Rubores
    "69f501159c74d673f009bbe5": ["iluminador", "contorno", "bronzer", "glow"], # Iluminadores
    "69f501159c74d673f009bbdd": ["labial", "tinta", "gloss", "lip", "bálsamo", "balsamo"], # Labios
    "69f501159c74d673f009bbe1": ["sombra", "paleta", "ojos"], # Sombras
    "69f501159c74d673f009bbe7": ["delineador", "lápiz", "lapiz", "eyeliner"], # Delineadores
    "69f501159c74d673f009bbe9": ["pestañina", "mascara", "máscara", "pestaña"], # Pestañinas
    "69f501159c74d673f009bbfd": ["desmaquillante", "limpiador", "agua micelar", "jabón", "jabon", "cleanser"], # Limpiadores
    "69f501159c74d673f009bbfb": ["serum", "sérum", "suero", "tratamiento", "repair"], # Serums
    "69f501159c74d673f009bbf9": ["crema", "hidratante", "lotion", "moisturizer"], # Cremas
    "69f501159c74d673f009bbf5": ["splash", "perfume", "mist", "fragancia"], # Splash
    "69f501159c74d673f009bbef": ["esponja", "blender", "pompom"], # Esponjas
    "69f501159c74d673f009bbed": ["brocha", "pincel", "brush"], # Brochas
    "69f501159c74d673f009bbd7": ["cosmetiquera", "hebilla", "accesorio", "pin", "espejo", "bag", "moño", "scrunchie"], # Accesorios
}
DEFAULT_CAT = ObjectId("69f501159c74d673f009bbd3") # Maquillaje General

def get_category_by_name(name):
    n = name.lower()
    for cat_id_str, keywords in SUB_MAP.items():
        if any(kw in n for kw in keywords):
            return ObjectId(cat_id_str)
    return DEFAULT_CAT

def fetch_bloomshell_products():
    print("Fetching ALL products from Bloomshell via WC Store API...")
    base_url = "https://bloomshell.co/wp-json/wc/store/products"
    page = 1
    per_page = 100
    total_processed = 0
    total_new = 0

    while True:
        url = f"{base_url}?page={page}&per_page={per_page}"
        print(f"   Fetching page {page}...")
        resp = requests.get(url)
        
        if resp.status_code != 200:
            print(f"   Error fetching or end of pagination {url}: {resp.status_code}")
            break
        
        products = resp.json()
        if not products:
            print("   No more products found.")
            break
            
        for p in products:
            # Bloomshell uses variations poorly in the store API, often creating separate products
            # e.g., "My foundation 2 en 1 (base lÍquida)(capuchino)"
            # We'll try to group them or just insert as-is with "Único" shade
            
            raw_name = p.get('name', 'Unknown')
            sku = p.get('sku') or f"BS-{p['id']}" # Fallback SKU
            
            # Extract shade from name if pattern exists: Name (Shade)
            match = re.search(r'\(([^)]+)\)$', raw_name)
            shade_name = "Único"
            base_name = raw_name
            if match:
                possible_shade = match.group(1).strip()
                # If it's a color/shade indicator
                if len(possible_shade) < 20 and not any(kw in possible_shade.lower() for kw in ['base', 'líquida', 'liquida', 'hebilla']):
                    shade_name = possible_shade.title()
                    base_name = raw_name[:match.start()].strip()

            price_str = p.get('prices', {}).get('price', '0')
            # WC Store API returns price in cents or minor units sometimes. Let's check format.
            # In previous curl, "8000" meant 8000 COP.
            price = float(price_str) / 100 if int(p.get('prices', {}).get('currency_minor_unit', 0)) > 0 else float(price_str)

            images = [img['src'] for img in p.get('images', [])]
            description = strip_html(p.get('description', ''))

            glamour_cat_id = get_category_by_name(raw_name)
            
            # Stock
            is_in_stock = p.get('is_in_stock', True)
            stock = 100 if is_in_stock else 0 # WC Store API doesn't always give exact count without auth
            
            shade = {
                "_id": ObjectId(),
                "name": shade_name,
                "hex": "#FF8C6B",
                "stock": stock,
                "colorFamily": "General",
                "barcodes": []
            }
            
            product_doc = {
                "name": base_name,
                "productCode": sku,
                "slug": p.get('slug', base_name.lower().replace(' ', '-')),
                "description": description,
                "price": float(price),
                "category": glamour_cat_id,
                "brand": "Bloomshell",
                "stock": stock,
                "images": images[:5],
                "shades": [shade],
                "active": True,
                "showOnline": True,
                "createdAt": datetime.utcnow(),
                "updatedAt": datetime.utcnow(),
                "tags": ["Bloomshell Import"],
                "isTikTokTrend": False,
                "isBestseller": False,
                "rating": 5.0,
                "reviewCount": 0,
                "viewCount": 0,
                "sold": 0
            }

            existing = db.products.find_one({"productCode": sku})
            if existing:
                # Merge existing shades IDs if name matches
                old_shades = existing.get("shades", [])
                for new_shade in product_doc["shades"]:
                    for old_shade in old_shades:
                        if old_shade.get("name") == new_shade["name"] and "_id" in old_shade:
                            new_shade["_id"] = old_shade["_id"]

                db.products.update_one(
                    {"_id": existing["_id"]},
                    {"$set": {
                        "name": product_doc["name"],
                        "category": product_doc["category"],
                        "stock": product_doc["stock"],
                        "shades": product_doc["shades"],
                        "price": product_doc["price"],
                        "images": product_doc["images"],
                        "updatedAt": datetime.utcnow()
                    }}
                )
            else:
                db.products.insert_one(product_doc)
                total_new += 1
            
            total_processed += 1

        if len(products) < per_page:
            break
            
        page += 1
        time.sleep(0.5)

    print(f"\nDone. Processed/Updated {total_processed} products from Bloomshell. New insertions: {total_new}")

if __name__ == "__main__":
    fetch_bloomshell_products()
