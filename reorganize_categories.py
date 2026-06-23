import re
from datetime import datetime, timezone
from pymongo import MongoClient



# ── logger JSON canonico ───────────────────────────────────────────────────
sys.path.insert(0, '/home/johanhome/Documents/GLAMOUR/ops')
from logger import setup_logger, install_print_shim
log = setup_logger("ops.reorganize_categories")
install_print_shim(log)
MONGO_URI = "mongodb://localhost:27017/glamour"
client = MongoClient(MONGO_URI)
db = client.glamour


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


def ensure_subcategory(name, parent_slug, icon=""):
    parent = db.categories.find_one({"slug": parent_slug})
    if not parent:
        raise SystemExit(f"Falta categoria padre: {parent_slug}")
    slug = slugify(name)
    existing = db.categories.find_one({"slug": slug})
    if existing:
        print(f"  Existe: {name} ({slug})")
        return existing["_id"]
    now = datetime.now(timezone.utc)
    _id = db.categories.insert_one({
        "name": name,
        "slug": slug,
        "description": "",
        "image": "",
        "icon": icon or "✨",
        "parent": parent["_id"],
        "type": parent.get("type", "top-level"),
        "order": 50,
        "active": True,
        "featured": False,
        "createdAt": now,
        "updatedAt": now,
    }).inserted_id
    print(f"  Creada: {name} ({slug}) -> {parent_slug}")
    return _id


def move_products_to_subcategory(parent_slug, classifier_fn, dest_map):
    parent = db.categories.find_one({"slug": parent_slug})
    if not parent:
        print(f"  Padre no encontrado: {parent_slug}")
        return
    moved = 0
    for p in db.products.find({"category": parent["_id"]}, {"name": 1}):
        sub_slug = classifier_fn(p["name"].lower())
        if sub_slug and sub_slug in dest_map:
            db.products.update_one(
                {"_id": p["_id"]},
                {"$set": {"category": dest_map[sub_slug], "updatedAt": datetime.now(timezone.utc)}}
            )
            moved += 1
    print(f"  {parent_slug}: movidos {moved}")


def main():
    print("== Creando subcategorías ==")
    subs = {
        "lapices-labiales": ensure_subcategory("Lápices Labiales", "labiales", "✏️"),
        "labiales-liquidos": ensure_subcategory("Labiales Líquidos", "labiales", "💋"),
        "gloss-balsamos": ensure_subcategory("Gloss & Bálsamos", "labiales", "✨"),
        "base-liquida": ensure_subcategory("Base Líquida", "bases", "🧴"),
        "polvos-compactos": ensure_subcategory("Polvos & Compactos", "bases", "🫓"),
        "bb-cc-cream": ensure_subcategory("BB & CC Cream", "bases", "🌸"),
        "brochas-rostro": ensure_subcategory("Brochas para Rostro", "brochas-pinceles", "🖌️"),
        "brochas-ojos": ensure_subcategory("Brochas para Ojos", "brochas-pinceles", "👁️"),
        "sets-brochas": ensure_subcategory("Sets de Brochas", "brochas-pinceles", "🎨"),
        "contorno": ensure_subcategory("Contorno", "contorno-iluminador", "🟫"),
        "iluminador": ensure_subcategory("Iluminador", "contorno-iluminador", "✨"),
        "fijadores": ensure_subcategory("Fijadores & Primers", "maquillaje", "🔒"),
    }

    print("\n== Clasificando Labiales ==")
    def classify_labiales(n):
        if any(k in n for k in ["lápiz", "lapiz", "pencil", "delineador de labios"]):
            return "lapices-labiales"
        if any(k in n for k in ["tinta", "líquido", "liquido", "liquid", "lip tint", "velvet"]):
            return "labiales-liquidos"
        if any(k in n for k in ["gloss", "brillo", "bálsamo", "balsamo", "balm", "lip oil", "voluminizador"]):
            return "gloss-balsamos"
        return None
    move_products_to_subcategory("labiales", classify_labiales, subs)

    print("\n== Clasificando Bases ==")
    def classify_bases(n):
        if any(k in n for k in ["bb", "cc", "cushion"]):
            return "bb-cc-cream"
        if any(k in n for k in ["polvo", "polvos", "compacto", "suelto", "translúcido", "translucido", "banana", "setting powder"]):
            return "polvos-compactos"
        if any(k in n for k in ["líquida", "liquida", "base líquida", "base liquida", "foundation", "base aura", "base mousse", "base aqua", "base truly matte"]):
            return "base-liquida"
        if any(k in n for k in ["primer", "fijador", "setting spray", "fix", "fixador"]):
            return "fijadores"
        return None
    move_products_to_subcategory("bases", classify_bases, subs)

    print("\n== Clasificando Brochas & Pinceles ==")
    def classify_brochas(n):
        if any(k in n for k in ["kit", "set ", "pcs", "x ", "collection", "pack"]):
            return "sets-brochas"
        if any(k in n for k in ["ojos", "cejas", "sombra", "delineador", "difuminador", "pestañas", "eyeliner", "ceja"]):
            return "brochas-ojos"
        if any(k in n for k in ["base", "corrector", "contorno", "iluminador", "rubor", "polvo", "rostro", "foundation", "brocha para corrector"]):
            return "brochas-rostro"
        return None
    move_products_to_subcategory("brochas-pinceles", classify_brochas, subs)

    print("\n== Clasificando Contorno & Iluminador ==")
    def classify_contorno(n):
        if any(k in n for k in ["contorno", "bronzer", "bronce", "contouring", "sculp"]):
            return "contorno"
        if any(k in n for k in ["iluminador", "highlighter", "glow", "iluminar", "destello", "radiant", "shimmer", "polvo de hadas"]):
            return "iluminador"
        return None
    move_products_to_subcategory("contorno-iluminador", classify_contorno, subs)

    print("\n== Moviendo residuos de Maquillaje ==")
    maq = db.categories.find_one({"slug": "maquillaje"})
    fij = subs["fijadores"]
    for p in db.products.find({"category": maq["_id"]}, {"name": 1}):
        n = p["name"].lower()
        if any(k in n for k in ["fijador", "papel de arroz", "primer", "setting", "fix"]):
            db.products.update_one(
                {"_id": p["_id"]},
                {"$set": {"category": fij, "updatedAt": datetime.now(timezone.utc)}}
            )
            print(f"  -> Fijadores: {p['name']}")

    print("\n== Resumen final ==")
    for slug, _id in subs.items():
        count = db.products.count_documents({"category": _id})
        print(f"  {slug:25s} {count:4d}")


if __name__ == "__main__":
    main()
