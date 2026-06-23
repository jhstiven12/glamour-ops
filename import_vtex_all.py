import requests
import json
import re
from pymongo import MongoClient
from bson import ObjectId
from datetime import datetime
import time



# ── logger JSON canonico ───────────────────────────────────────────────────
sys.path.insert(0, '/home/johanhome/Documents/GLAMOUR/ops')
from logger import setup_logger, install_print_shim
log = setup_logger("ops.import_vtex_all")
install_print_shim(log)
# MongoDB Setup
client = MongoClient("mongodb://localhost:27017/glamour")
db = client.glamour

# Base mapping for top-level categories
BASE_MAP = {
    "1": "69f501159c74d673f009bbd3", # Maquillaje
    "20": "69f501159c74d673f009bbdb", # Cuidado de la piel
    "34": "69f501159c74d673f009bbed", # Brochas y esponjas
    "39": "69f501159c74d673f009bbd7", # Accesorios
    "45": "69f501159c74d673f009bbd9", # Capilar
}

SUB_MAP = {
    "3": "69f501159c74d673f009bbdf", # Bases
    "7": "69f501159c74d673f009bbe3", # Rubores
    "8": "69f501159c74d673f009bbe5", # Iluminadores
    "6": "69f501159c74d673f009bbe5", # Contornos
    "11": "69f501159c74d673f009bbdd", # Labios
    "12": "69f501159c74d673f009bbdd", # Gloss
    "13": "69f501159c74d673f009bbdd", # Tintas
    "14": "69f501159c74d673f009bbdd", # Labiales
    "16": "69f501159c74d673f009bbe1", # Sombras
    "17": "69f501159c74d673f009bbe7", # Delineadores
    "18": "69f501159c74d673f009bbe9", # Pestañinas
    "22": "69f501159c74d673f009bbfd", # Desmaquillantes
    "23": "69f501159c74d673f009bbfd", # Jabones
    "24": "69f501159c74d673f009bbfb", # Serums
    "29": "69f501159c74d673f009bbf9", # Corporal
    "30": "69f501159c74d673f009bbf9", # Cremas corporales
    "32": "69f501159c74d673f009bbf5", # Splash
    "35": "69f501159c74d673f009bbef", # Esponjas
    "36": "69f501159c74d673f009bbed", # Brochas individuales
    "37": "69f501159c74d673f009bbed", # Kits de brochas
}

def get_glamour_category(vtex_cat_ids, p_name=""):
    for cid_path in vtex_cat_ids:
        parts = cid_path.strip('/').split('/')
        for part in reversed(parts):
            if part in SUB_MAP:
                return ObjectId(SUB_MAP[part])
            if part in BASE_MAP:
                return ObjectId(BASE_MAP[part])
    
    # Fallback to name heuristic
    n = p_name.lower()
    if 'base' in n: return ObjectId(SUB_MAP["3"])
    if 'rubor' in n: return ObjectId(SUB_MAP["7"])
    if 'iluminador' in n: return ObjectId(SUB_MAP["8"])
    if 'labial' in n or 'tinta' in n or 'gloss' in n: return ObjectId(SUB_MAP["11"])
    if 'sombra' in n: return ObjectId(SUB_MAP["16"])
    if 'pestañina' in n or 'mascara' in n: return ObjectId(SUB_MAP["18"])
    
    return ObjectId(BASE_MAP["1"]) # Default to Maquillaje

def clean_shade_name(shade_name, ref):
    if not ref or ref == "UNKNOWN":
        return shade_name
    # Remove "-BMT1675" or " BMT1675"
    s = re.sub(rf'[- ]?{ref}$', '', shade_name, flags=re.IGNORECASE).strip()
    # If the shade name is literally the ref, change it to "Único"
    if s.upper() == ref.upper() or s == "":
        return "Único"
    return s

def fetch_all_vtex_products():
    print("Fetching ALL products from VTEX without category filters...")
    base_url = "https://www.maquillajetrendyshop.com/api/catalog_system/pub/products/search"
    page_size = 50
    current_from = 0
    total_processed = 0

    while current_from < 2500:
        url = f"{base_url}?_from={current_from}&_to={current_from + page_size - 1}"
        print(f"   Fetching products {current_from} to {current_from + page_size - 1}...")
        resp = requests.get(url)
        if resp.status_code not in [200, 206]:
            print(f"   Error fetching {url}: {resp.status_code}")
            break
        
        products = resp.json()
        if not products:
            print("   No more products found.")
            break
        
        for p in products:
            full_name = p['productName']
            ref_match = re.search(r'Ref\s+([A-Z0-9-]+)', full_name, re.IGNORECASE)
            product_code = ref_match.group(1) if ref_match else p.get('productReference', 'UNKNOWN')
            
            name = full_name.split(' Ref ')[0].strip()
            glamour_cat_id = get_glamour_category(p.get('categoriesIds', []), name)
            
            # Prepare Shades
            shades = []
            total_stock = 0
            items = p.get('items', [])
            
            # Ensure price is available
            price = 0
            if items and items[0].get('sellers'):
                price = items[0]['sellers'][0]['commertialOffer'].get('Price', 0)

            for item in items:
                raw_shade_name = item.get('name', 'Único')
                clean_name = clean_shade_name(raw_shade_name, product_code)
                
                sellers = item.get('sellers', [])
                item_stock = 0
                if sellers:
                    offer = sellers[0].get('commertialOffer', {})
                    item_stock = offer.get('AvailableQuantity', 0)
                
                total_stock += item_stock
                
                shades.append({
                    "_id": ObjectId(), # VERY IMPORTANT: Generate ID for frontend rendering
                    "name": clean_name,
                    "hex": "#FF8C6B",
                    "stock": item_stock,
                    "colorFamily": "General",
                    "barcodes": [item.get('ean')] if item.get('ean') else []
                })

            # Check if this exact shade structure solves the frontend issue
            # Let's see if the product is already in the DB to keep its custom ObjectIDs?
            existing = db.products.find_one({"productCode": product_code})
            
            product_doc = {
                "name": name,
                "productCode": product_code,
                "slug": p.get('linkText', name.lower().replace(' ', '-')),
                "description": p.get('description', ''),
                "price": float(price),
                "category": glamour_cat_id,
                "brand": p.get('brand', 'Trendy'),
                "stock": total_stock,
                "images": [img['imageUrl'] for item in items for img in item.get('images', [])][:5],
                "shades": shades,
                "active": True,
                "showOnline": True,
                "createdAt": datetime.utcnow(),
                "updatedAt": datetime.utcnow(),
                "tags": ["Trendy API Import"],
                "isTikTokTrend": False,
                "isBestseller": False,
                "rating": 5.0,
                "reviewCount": 0,
                "viewCount": 0,
                "sold": 0
            }

            if existing:
                # Merge existing shades IDs if name matches to prevent breaking existing carts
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
            
            total_processed += 1

        if len(products) < page_size:
            print("   Less than page size returned, stopping pagination.")
            break
        current_from += page_size
        time.sleep(0.5)

    print(f"\nDone. Processed/Updated {total_processed} products from VTEX.")

if __name__ == "__main__":
    fetch_all_vtex_products()
