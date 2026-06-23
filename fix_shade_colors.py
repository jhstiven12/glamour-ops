import re
import argparse
from pymongo import MongoClient
from bson import ObjectId
from collections import Counter



# ── logger JSON canonico ───────────────────────────────────────────────────
sys.path.insert(0, '/home/johanhome/Documents/GLAMOUR/ops')
from logger import setup_logger, install_print_shim
log = setup_logger("ops.fix_shade_colors")
install_print_shim(log)
MONGO_URI = "mongodb://localhost:27017/glamour"
client = MongoClient(MONGO_URI)
db = client.glamour

# ─────────────────────────────────────────────────────────────────────────────
# Diccionario de colores — ES + EN — para tonos de maquillaje
# Orden: de más específico (multi-palabra) a más general. Longest match first.
# ─────────────────────────────────────────────────────────────────────────────
COLOR_ENTRIES = [
    # ── Multi-palabra (específicos, verificar primero) ──
    ("wet sand", "#C9B89C"), ("sun baked", "#B8763D"), ("toasted coconut", "#B8763D"),
    ("pink chai", "#D4A88A"), ("sugar plum", "#9B4D7A"), ("cherry pie", "#9B1B30"),
    ("scarlet fever", "#C41E3A"), ("pink crush", "#E91E63"), ("orange week", "#FF8C00"),
    ("night cherry", "#6B1F2B"), ("electric pink", "#FF1493"), ("apricot nude", "#F4C8A0"),
    ("robust red", "#C41E3A"), ("dusty rose", "#B76E79"), ("pink pearl", "#E8C4D0"),
    ("coral haze", "#FF7F50"), ("cherry glaze", "#9B1B30"), ("candy glaze", "#FF69B4"),
    ("cherry bliss", "#9B1B30"), ("deep plum", "#5C2A4B"), ("cool mint", "#A8E6CF"),
    ("hot chocolate", "#5C3A21"), ("cherry spark", "#9B1B30"), ("pink sugar", "#FFB6C1"),
    ("honey truffle", "#D4A574"), ("fairy dust", "#F0D4E8"), ("bright pink", "#FF1493"),
    ("cool ice", "#A8D8E8"),

    # ── Skin tones (bases, correctores) ──
    ("porcelain", "#F5E6D3"), ("porcelana", "#F5E6D3"), ("ivory", "#F3E8D8"),
    ("marfil", "#F3E8D8"), ("vanilla", "#EFE0CC"), ("vainilla", "#EFE0CC"),
    ("cream", "#F0DAC8"), ("crema", "#F0DAC8"), ("champagne", "#E8D4B8"),
    ("champaña", "#E8D4B8"), ("champana", "#E8D4B8"), ("beige", "#E8C9A8"),
    ("sand", "#DEB887"), ("arena", "#DEB887"), ("durazno", "#F4C8A0"),
    ("peach", "#F4C8A0"), ("melocotón", "#F4C8A0"), ("melocoton", "#F4C8A0"),
    ("natural", "#E0B98C"), ("avellana", "#C8A07A"), ("hazelnut", "#C8A07A"),
    ("caramel", "#C19A6B"), ("caramelo", "#C19A6B"), ("capuchino", "#A67B5B"),
    ("cappuccino", "#A67B5B"), ("cocoa", "#8B5A3C"), ("cacao", "#8B5A3C"),
    ("espresso", "#5C3A21"), ("honey", "#D4A574"), ("miel", "#D4A574"),
    ("nude", "#D4A88A"), ("olive", "#9D8B6B"), ("oliva", "#9D8B6B"),
    ("light", "#F2DCC4"), ("ligero", "#F2DCC4"), ("fair", "#F5E6D3"),
    ("medium", "#D4A88A"), ("tan", "#C19A6B"), ("deep", "#8B5A3C"),
    ("warm", "#E0B080"), ("neutral", "#D4A88A"), ("nude ", "#D4A88A"),

    # ── Colores básicos ES ──
    ("negro", "#1A1A1A"), ("blanco", "#FFFFFF"), ("rojo", "#C41E3A"),
    ("rosa", "#E91E63"), ("rosado", "#E91E63"), ("rosita", "#FFB6C1"),
    ("azul", "#1E5BA8"), ("verde", "#2E7D32"), ("amarillo", "#F5C518"),
    ("naranja", "#FF8C00"), ("morado", "#7B3F97"), ("violeta", "#7B3F97"),
    ("café", "#6B4423"), ("cafe", "#6B4423"), ("marrón", "#6B4423"),
    ("marron", "#6B4423"), ("gris", "#808080"), ("dorado", "#C9A227"),
    ("plateado", "#B8B8B8"), ("plata", "#B8B8B8"), ("bronce", "#8C6A3F"),
    ("cobre", "#B87333"), ("borgoña", "#6B1F2B"), ("borgona", "#6B1F2B"),

    # ── Colores básicos EN ──
    ("black", "#1A1A1A"), ("white", "#FFFFFF"), ("red", "#C41E3A"),
    ("pink", "#E91E63"), ("blue", "#1E5BA8"), ("green", "#2E7D32"),
    ("yellow", "#F5C518"), ("orange", "#FF8C00"), ("purple", "#7B3F97"),
    ("brown", "#6B4423"), ("gray", "#808080"), ("grey", "#808080"),
    ("gold", "#C9A227"), ("golden", "#C9A227"), ("silver", "#B8B8B8"),
    ("bronze", "#8C6A3F"), ("copper", "#B87333"), ("burgundy", "#6B1F2B"),
    ("wine", "#6B1F2B"),

    # ── Tonos de maquillaje con nombre creativo ──
    ("cherry", "#9B1B30"), ("cereza", "#9B1B30"), ("berry", "#7A1F3D"),
    ("plum", "#5C2A4B"), ("ciruela", "#5C2A4B"), ("coral", "#FF7F50"),
    ("melon", "#E47852"), ("melon", "#E47852"), ("rose", "#B76E79"),
    ("sandia", "#FF6B6B"), ("sandía", "#FF6B6B"),
    ("fresa", "#E91E63"), ("frutilla", "#E91E63"), ("mora", "#7A1F3D"),
    ("ruby", "#9B111E"), ("mauve", "#9B7A8E"), ("taupe", "#483C32"),
    ("mocha", "#6F4E37"), ("terracota", "#B76E4D"), ("terracotta", "#B76E4D"),
    ("amber", "#B57400"), ("ambar", "#B57400"), ("salmon", "#E9967A"),
    ("salmón", "#E9967A"), ("muse", "#8B5A3C"), ("coffee", "#6F4E37"),
    ("tropical", "#FF6B35"), ("boreal", "#5B9BD5"), ("lilo", "#B76E79"),
    ("lanai", "#FF7F50"), ("whisper", "#F5E6E0"), ("amaretto", "#8B5A3C"),
    ("cinematic", "#E91E63"), ("matcha", "#8DB600"), ("gleam", "#D4AF37"),
    ("petal", "#F5D5DD"), ("lily", "#F5F0E8"), ("dusk", "#9B7A8E"),
    ("radiant", "#E8B4B8"), ("sunset", "#E47852"), ("clay", "#B76E4D"),
    ("dune", "#D4B896"), ("sahara", "#C19A6B"), ("basalt", "#4A4A4A"),
    ("caoba", "#4A2020"), ("mahogany", "#4A2020"), ("dream", "#F0D4E8"),
    ("cranberry", "#9B1B30"), ("flame", "#FF6B35"), ("terranova", "#A65A3D"),
    ("scarlet", "#C41E3A"), ("coco", "#6B4423"), ("candy", "#FF69B4"),
    ("merlot", "#6B1F2B"), ("brick", "#9B4D3D"), ("rust", "#B7410E"),
    ("olive", "#9D8B6B"),

    # ── Familias genéricas ──
    ("dark", "#3D3D3D"), ("claro", "#F2DCC4"), ("oscuro", "#3D3D3D"),
    ("light", "#F2DCC4"),
]

# Construir lista ordenada por longitud descendente (longest match first)
COLOR_ENTRIES_SORTED = sorted(COLOR_ENTRIES, key=lambda x: -len(x[0]))

# ─────────────────────────────────────────────────────────────────────────────
# Fallback por categoría — cuando el nombre del tono no tiene palabra de color
# ─────────────────────────────────────────────────────────────────────────────
CATEGORY_SLUGS = {
    "69f501159c74d673f009bbdf": "bases",        # Bases
    "69f501159c74d673f009bbe1": "sombras",      # Sombras para Ojos
    "69f501159c74d673f009bbe3": "rubores",      # Rubores
    "69f501159c74d673f009bbe5": "contorno",     # Contorno & Iluminador
    "69f501159c74d673f009bbe7": "delineadores", # Delineadores
    "69f501159c74d673f009bbe9": "mascaras",     # Máscaras de Pestañas
    "69f501159c74d673f009bbed": "brochas",      # Brochas & Pinceles
    "69f501159c74d673f009bbdd": "labiales",     # Labiales
    "69f501159c74d673f009bbd3": "maquillaje",   # Maquillaje (default)
    "69f501159c74d673f009bbd7": "accesorios",   # Accesorios
    "69f501159c74d673f009bbdb": "skin",         # Skin Care
    "69f501159c74d673f009bbd9": "capilar",      # Cuidado Capilar
    "69f501159c74d673f009bbf1": "kits",         # Kits & Sets
    "69f501159c74d673f009bbd5": "perfumeria",   # Perfumería
    "69f501159c74d673f009bbfd": "limpiadores",  # Limpiadores Faciales
    "69f501159c74d673f009bbf9": "hidratantes",  # Hidratantes & Cremas
    "69f501159c74d673f009bbfb": "serums",       # Sérums & Tratamientos
    "69f501159c74d673f009bbef": "esponjas",     # Esponjas & Aplicadores
    "69f501159c74d673f009bbff": "shampoo",      # Shampoo & Acondicionador
    "69f501159c74d673f009bc01": "mascarillas",  # Mascarillas Capilares
    "69f501159c74d673f009bc03": "aceites",      # Aceites & Serums Capilares
    "69f501159c74d673f009bc05": "tratamientos", # Tratamientos Capilares
    "69f501159c74d673f009bbeb": "esmaltes",     # Esmaltes de Uñas
    "69f501159c74d673f009bbf3": "perfumes",     # Perfumes Mujer
    "69f501159c74d673f009bbf5": "bodysplash",   # Body Splash
    "69f501159c74d673f009bbf7": "setsregalo",   # Sets de Regalo
}

CAT_FALLBACK = {
    "bases":        "#D4A88A",
    "sombras":      "#6B4423",
    "rubores":      "#E91E63",
    "contorno":     "#8C6A3F",
    "delineadores": "#1A1A1A",
    "mascaras":     "#1A1A1A",
    "brochas":      "#6B4423",
    "labiales":     "#C41E3A",
    "maquillaje":   "#D4A88A",
    "accesorios":   "#808080",
    "skin":         "#A8D8E8",
    "capilar":      "#D4A574",
    "kits":         "#D4AF37",
    "perfumeria":   "#F5C518",
    "limpiadores":  "#A8D8E8",
    "hidratantes":  "#A8D8E8",
    "serums":       "#A8D8E8",
    "esponjas":     "#D4A88A",
    "shampoo":      "#D4A574",
    "mascarillas":  "#D4A574",
    "aceites":      "#D4A574",
    "tratamientos": "#D4A574",
    "esmaltes":     "#E91E63",
    "perfumes":     "#F5C518",
    "bodysplash":   "#A8D8E8",
    "setsregalo":   "#D4AF37",
}

UNICO_HEX = "#C9C9C9"

TARGET_BRANDS = None  # None = all brands; or list slugs to target specific brands


def normalize(name):
    n = name.lower().strip()
    n = (n.replace("á", "a").replace("é", "e").replace("í", "i")
           .replace("ó", "o").replace("ú", "u").replace("ñ", "n"))
    return n


def find_color(name_lower):
    best = None
    best_pos = None
    best_len = 0
    for keyword, hex_val in COLOR_ENTRIES:
        kw = keyword.strip()
        if " " in kw:
            # Multi-word: substring match
            pos = name_lower.find(kw)
        elif len(kw) <= 4:
            # Short words (tan, red, pink, sand, gold, dark, etc.):
            # word-boundary match to avoid false positives
            # (e.g. "tan" inside "pestanina", "red" inside "reduced")
            m = re.search(r"\b" + re.escape(kw) + r"\b", name_lower)
            pos = m.start() if m else -1
        else:
            # Long words (≥5 chars): substring match is safe
            # (catches "cherry" in "CHERRYPIE", "scarlet" in "SCARLETFEVER")
            pos = name_lower.find(kw)
        if pos == -1:
            continue
        if (best is None
                or pos < best_pos
                or (pos == best_pos and len(kw) > best_len)):
            best = (hex_val, kw)
            best_pos = pos
            best_len = len(kw)
    return best if best else (None, None)


def compute_hex(shade_name, cat_id):
    name_lower = normalize(shade_name or "")
    cat_key = CATEGORY_SLUGS.get(str(cat_id), "maquillaje")
    if name_lower in ("único", "unico", "default title", "default", "", "unica", "única"):
        return CAT_FALLBACK.get(cat_key, "#D4A88A"), f"unico:{cat_key}"
    hex_val, matched = find_color(name_lower)
    if hex_val:
        return hex_val, matched
    return CAT_FALLBACK.get(cat_key, "#D4A88A"), f"cat:{cat_key}"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true", help="Escribe en DB (sin esto es dry-run)")
    args = ap.parse_args()

    brand_ids = []
    if TARGET_BRANDS is None:
        for b in db.brands.find({}, {"_id": 1, "name": 1, "slug": 1}):
            brand_ids.append((b.get("slug") or b.get("name") or str(b["_id"]), b["_id"]))
    else:
        for slug in TARGET_BRANDS:
            b = db.brands.find_one({"slug": slug})
            if b:
                brand_ids.append((slug, b["_id"]))

    print(f"=== {'APPLY' if args.apply else 'DRY-RUN'} — Fix shade hex ===\n")
    grand_total = 0
    grand_matched = 0
    grand_unico = 0
    grand_catfallback = 0

    # Process ALL products with shades, grouped by brand string for reporting
    pipeline = [
        {"$match": {"shades.0": {"$exists": True}}},
        {"$group": {"_id": "$brand", "count": {"$sum": 1}}},
        {"$sort": {"count": -1}},
    ]
    brand_groups = list(db.products.aggregate(pipeline))

    for bg in brand_groups:
        brand_name = bg["_id"] or "(sin marca)"
        total = 0
        matched = 0
        unico = 0
        catfallback = 0
        examples = []

        products = list(db.products.find({"brand": bg["_id"], "shades.0": {"$exists": True}}, {"shades": 1, "category": 1, "name": 1}))
        for p in products:
            cat_id = p.get("category")
            new_shades = []
            changed = False
            for s in p.get("shades", []):
                total += 1
                old_hex = s.get("hex", "")
                new_hex, reason = compute_hex(s.get("name", ""), cat_id)
                if reason.startswith("unico"):
                    unico += 1
                elif reason.startswith("cat:"):
                    catfallback += 1
                else:
                    matched += 1
                if old_hex != new_hex:
                    changed = True
                new_shades.append({**s, "hex": new_hex})
                if len(examples) < 5 and not reason.startswith("unico") and not reason.startswith("cat:"):
                    examples.append((s.get("name"), old_hex, new_hex, reason))
            if changed and args.apply:
                db.products.update_one({"_id": p["_id"]}, {"$set": {"shades": new_shades}})

        if total == 0:
            continue
        pct = round(matched / total * 100) if total else 0
        print(f"{brand_name:22s}  tonos={total:4d}  color-word={matched:4d} ({pct}%)  único={unico:3d}  cat-fallback={catfallback:3d}")
        if examples:
            for nm, oh, nh, r in examples:
                print(f"    '{nm}'  {oh} → {nh}  ({r})")
        grand_total += total
        grand_matched += matched
        grand_unico += unico
        grand_catfallback += catfallback

    print(f"\n{'='*60}")
    print(f"TOTAL  tonos={grand_total}  color-word={grand_matched} ({round(grand_matched/grand_total*100)}%)  único={grand_unico}  cat-fallback={grand_catfallback}")
    if not args.apply:
        print("\n[Dry-run] No se modificó la DB. Ejecuta con --apply para aplicar.")


if __name__ == "__main__":
    main()
