import os
import sys
from pathlib import Path
from PIL import Image
from pymongo import MongoClient



# ── logger JSON canonico ───────────────────────────────────────────────────
sys.path.insert(0, '/home/johanhome/Documents/GLAMOUR/ops')
from logger import setup_logger, install_print_shim
log = setup_logger("ops.fix_prosa_promo_images")
install_print_shim(log)
MONGO_URI = "mongodb://localhost:27017/glamour"
UPLOADS_DIR = "/home/johanhome/Documents/GLAMOUR/backend/uploads"

client = MongoClient(MONGO_URI)
db = client.glamour


def has_promo_banner(path):
    try:
        with Image.open(path) as img:
            img = img.convert("RGB")
            w, h = img.size
            if w < 100 or h < 100:
                return False

            region = img.crop((w // 2, 0, w, h // 2))
            pixels = list(region.getdata())
            red = 0
            for r, g, b in pixels:
                if r > 200 and g < 90 and b < 90:
                    red += 1
            ratio = red / len(pixels) if pixels else 0
            return ratio > 0.08
    except Exception as e:
        print(f"   [!] Error leyendo {path}: {e}")
        return False


def main():
    brand = db.brands.find_one({"slug": "prosa-colombia"})
    if not brand:
        print("Marca Prosa Colombia no encontrada")
        sys.exit(1)

    products = list(db.products.find({"brandId": brand["_id"]}, {"name": 1, "images": 1}))
    removed_total = 0

    for p in products:
        keep = []
        removed = []
        for url in p.get("images", []):
            fname = url.split("/")[-1]
            path = os.path.join(UPLOADS_DIR, fname)
            if os.path.exists(path) and has_promo_banner(path):
                removed.append(url)
                os.remove(path)
            else:
                keep.append(url)

        if removed:
            db.products.update_one({"_id": p["_id"]}, {"$set": {"images": keep}})
            removed_total += len(removed)
            print(f"  {p['name']}: eliminadas {len(removed)} img promo, quedan {len(keep)}")

    print(f"\nTotal imágenes de promoción eliminadas: {removed_total}")


if __name__ == "__main__":
    main()
