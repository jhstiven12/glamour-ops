import requests
import re
from pymongo import MongoClient
from bson import ObjectId
from datetime import datetime
import time



# ── logger JSON canonico ───────────────────────────────────────────────────
sys.path.insert(0, '/home/johanhome/Documents/GLAMOUR/ops')
from logger import setup_logger, install_print_shim
log = setup_logger("ops.import_samy")
install_print_shim(log)
# MongoDB Setup
client = MongoClient("mongodb://localhost:27017/glamour")
db = client.glamour

# Target Category
CATEGORY_ID = ObjectId("69f501159c74d673f009bbdf") # Bases

def clean_shade_name(item_name, product_name):
    # Example: item_name = "Base liquida Skinlicious #01", product_name = "Base liquida Skinlicious"
    # Remove product name from item name
    s = item_name.replace(product_name, "").strip()
    # If the remaining string is just an ID or empty, it could be the ref
    if not s:
        return "Único"
    # Sometimes it has a dash or something, clean it up
    s = re.sub(r'^[- ]+', '', s).strip()
    return s

def fetch_samy_bases():
    print("Fetching Bases from Samy Cosmetics...")
    url = "https://www.samycosmetics.com/api/catalog_system/pub/products/search/maquillaje/rostro/bases"
    
    resp = requests.get(url)
    if resp.status_code not in [200, 206]:
        print(f"Error fetching {url}: {resp.status_code}")
        return
    
    products = resp.json()
    if not products:
        print("No products found.")
        return
        
    total_new = 0
    total_updated = 0
    
    for p in products:
        full_name = p['productName']
        # Try to find a reference, Samy uses productReference
        product_code = p.get('productReference', f"SAMY-{p['productId']}")
        if not product_code or product_code == "UNKNOWN":
            product_code = f"SAMY-{p['productId']}"
            
        name = full_name.strip()
        
        # Prepare Shades
        shades = []
        total_stock = 0
        items = p.get('items', [])
        
        price = 0
        if items and items[0].get('sellers'):
            price = items[0]['sellers'][0]['commertialOffer'].get('Price', 0)

        for item in items:
            raw_shade_name = item.get('name', 'Único')
            clean_name = clean_shade_name(raw_shade_name, name)
            
            sellers = item.get('sellers', [])
            item_stock = 0
            if sellers:
                offer = sellers[0].get('commertialOffer', {})
                item_stock = offer.get('AvailableQuantity', 0)
            
            total_stock += item_stock
            
            shades.append({
                "_id": ObjectId(),
                "name": clean_name,
                "hex": "#FF8C6B",
                "stock": item_stock,
                "colorFamily": "General",
                "barcodes": [item.get('ean')] if item.get('ean') else []
            })

        existing = db.products.find_one({"productCode": product_code})
        
        product_doc = {
            "name": name,
            "productCode": product_code,
            "slug": p.get('linkText', name.lower().replace(' ', '-')),
            "description": p.get('description', ''),
            "price": float(price),
            "category": CATEGORY_ID,
            "brand": p.get('brand', 'Samy Cosmetics'),
            "stock": total_stock,
            "images": [img['imageUrl'] for item in items for img in item.get('images', [])][:5],
            "shades": shades,
            "active": True,
            "showOnline": True,
            "createdAt": datetime.utcnow(),
            "updatedAt": datetime.utcnow(),
            "tags": ["Samy Cosmetics Import"],
            "isTikTokTrend": False,
            "isBestseller": False,
            "rating": 5.0,
            "reviewCount": 0,
            "viewCount": 0,
            "sold": 0
        }

        if existing:
            # Merge IDs
            old_shades = existing.get("shades", [])
            for new_shade in product_doc["shades"]:
                for old_shade in old_shades:
                    if old_shade.get("name") == new_shade["name"] and "_id" in old_shade:
                        new_shade["_id"] = old_shade["_id"]

            db.products.update_one(
                {"_id": existing["_id"]},
                {"$set": {
                    "name": product_doc["name"],
                    "stock": product_doc["stock"],
                    "shades": product_doc["shades"],
                    "price": product_doc["price"],
                    "images": product_doc["images"],
                    "updatedAt": datetime.utcnow()
                }}
            )
            total_updated += 1
            print(f"   Updated: {name} ({product_code}) - {len(shades)} shades")
        else:
            db.products.insert_one(product_doc)
            total_new += 1
            print(f"   Imported: {name} ({product_code}) - {len(shades)} shades")

    print(f"\nDone. Imported {total_new} new products, Updated {total_updated}.")

if __name__ == "__main__":
    fetch_samy_bases()
