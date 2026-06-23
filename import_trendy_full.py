import json
import re
import time
from html import unescape
from playwright.sync_api import sync_playwright
from pymongo import MongoClient
from bson import ObjectId
from datetime import datetime




# ── logger JSON canonico ───────────────────────────────────────────────────
sys.path.insert(0, '/home/johanhome/Documents/GLAMOUR/ops')
from logger import setup_logger, install_print_shim
log = setup_logger("ops.import_trendy_full")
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

# Category Mapping (Trendy Slug/Name -> GLAMOUR ID)
CATEGORY_MAP = {
    "maquillaje": "69f501159c74d673f009bbd3",
    "rostro": "69f501159c74d673f009bbd3",
    "bases": "69f501159c74d673f009bbdf",
    "labios": "69f501159c74d673f009bbdd",
    "ojos": "69f501159c74d673f009bbe1",
    "cuidado-de-la-piel": "69f501159c74d673f009bbdb",
    "skin-care": "69f501159c74d673f009bbdb",
    "brochas-y-esponjas": "69f501159c74d673f009bbed",
    "capilar": "69f501159c74d673f009bbd9",
    "accesorios": "69f501159c74d673f009bbd7",
    "rubores": "69f501159c74d673f009bbe3",
    "iluminadores": "69f501159c74d673f009bbe5",
    "contornos": "69f501159c74d673f009bbe5",
}

def get_vtex_state(page):
    try:
        return page.evaluate("window.__STATE__")
    except:
        return None

def parse_product_from_state(state):
    product_key = next((k for k in state if k.startswith('Product:')), None)
    if not product_key: return None
    
    prod = state[product_key]
    full_name = prod.get('productName', '')
    
    ref_match = re.search(r'Ref\s+([A-Z0-9-]+)', full_name, re.IGNORECASE)
    product_code = ref_match.group(1) if ref_match else prod.get('productReference', 'UNKNOWN')
    
    name = full_name.split(' Ref ')[0].strip()
    description = strip_html(prod.get('description', ''))

    images = []
    for k, v in state.items():
        if k.startswith('Image:'):
            img_url = v.get('imageUrl')
            if img_url and img_url not in images:
                images.append(img_url)

    price = 0
    offers = [v for k, v in state.items() if v.get('__typename') == 'Offer']
    if offers:
        price = offers[0].get('Price', 0)

    shades = []
    for k, v in state.items():
        if v.get('__typename') == 'SKU':
            s_name = v.get('name')
            if s_name and s_name != full_name:
                shades.append({
                    "name": s_name,
                    "hex": "#FF8C6B",
                    "stock": 0,
                    "colorFamily": "General",
                    "barcodes": []
                })

    return {
        "name": name,
        "productCode": product_code,
        "slug": prod.get('linkText', name.lower().replace(' ', '-')),
        "description": description,
        "price": float(price),
        "brand": prod.get('brand', 'Trendy'),
        "images": images,
        "shades": shades,
        "stock": 0,
        "active": True,
        "showOnline": True,
        "createdAt": datetime.utcnow(),
        "updatedAt": datetime.utcnow(),
        "tags": ["Trendy Import"],
        "isTikTokTrend": False,
        "isBestseller": False,
        "rating": 5.0,
        "reviewCount": 0,
        "viewCount": 0,
        "sold": 0
    }

def import_all():
    with open('categories.json', 'r') as f:
        categories = json.load(f)
    
    all_seen_refs = set()
    total_imported = 0

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page()

        for cat_info in categories:
            # Skip non-category links if any
            if '#' in cat_info['url'] or 'perfil' in cat_info['url']:
                continue

            print(f"\n--- Scraping Category: {cat_info['name']} ({cat_info['url']}) ---")
            try:
                page.goto(cat_info['url'], timeout=60000)
                page.wait_for_load_state('networkidle')
            except:
                print(f"   Failed to load {cat_info['url']}")
                continue
            
            # Scroll & Load More
            for _ in range(5): 
                page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
                page.wait_for_timeout(2000)
                try:
                    btn = page.locator('button:has-text("Mostrar más"), button:has-text("VER MÁS")').first
                    if btn.is_visible(): btn.click()
                except: pass

            links = page.locator('a').all()
            hrefs = []
            for l in links:
                h = l.get_attribute('href')
                if h and ('/p' in h) and not h.startswith('http'):
                    if re.search(r'/[^/]+/p($|\?)', h):
                        hrefs.append(h)
            hrefs = list(set(hrefs))
            print(f"Found {len(hrefs)} product links.")

            for i, href in enumerate(hrefs):
                try:
                    if not href.startswith('http'): href = "https://www.maquillajetrendyshop.com" + href
                    
                    # Check DB quickly first
                    # Need to extract slug from href to check DB efficiently?
                    # No, better to check after parsing.
                    
                    page.goto(href, timeout=30000)
                    page.wait_for_load_state('networkidle')
                    state = get_vtex_state(page)
                    if not state: continue
                    
                    product = parse_product_from_state(state)
                    if not product: continue
                    
                    if product['productCode'] in all_seen_refs: continue
                    
                    # Map Category
                    cat_slug = cat_info['url'].split('?')[0].split('/')[-1]
                    cat_id_str = CATEGORY_MAP.get(cat_slug) or CATEGORY_MAP.get(cat_info['name'].lower()) or CATEGORY_MAP['maquillaje']
                    product['category'] = ObjectId(cat_id_str)
                    
                    if db.products.find_one({"productCode": product['productCode']}):
                        all_seen_refs.add(product['productCode'])
                        continue

                    db.products.insert_one(product)
                    all_seen_refs.add(product['productCode'])
                    total_imported += 1
                    print(f"      Imported: {product['name']} ({product['productCode']})")
                except Exception as e:
                    print(f"      Error scraping {href}: {e}")

        browser.close()
    
    print(f"\nDone! Total new products imported: {total_imported}")

if __name__ == "__main__":
    import_all()
