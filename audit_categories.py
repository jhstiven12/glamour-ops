import os
import sys
import re
import argparse
from pymongo import MongoClient
from bson import ObjectId
from datetime import datetime, timezone



# ── logger JSON canonico ───────────────────────────────────────────────────
sys.path.insert(0, '/home/johanhome/Documents/GLAMOUR/ops')
from logger import setup_logger, install_print_shim
log = setup_logger("ops.audit_categories")
install_print_shim(log)
MONGO_URI = "mongodb://localhost:27017/glamour"

client = MongoClient(MONGO_URI)
db = client.glamour


def slugify(text):
    s = text.lower().strip()
    s = (s.replace("á", "a").replace("é", "e").replace("í", "i")
           .replace("ó", "o").replace("ú", "u").replace("ñ", "n"))
    s = re.sub(r"\s+", "-", s)
    s = re.sub(r"[^\w\-]", "", s)
    s = re.sub(r"\-{2,}", "-", s).strip("-")
    return s


KEYWORD_RULES = [
    # Maquillaje - rostro
    (("base liquida", "base fluida", "foundation"), "base-liquida"),
    (("bb cream", "cc cream", "bb & cc", "bbcream", "cccream"), "bb-cc-cream"),
    (("polvo compacto", "polvo suelto", "compact powder", "loose powder", "polvos faciales"), "polvos-compactos"),
    (("base correctora",), "correctores"),
    (("tinta de maquillaje", "tinta facial"), "bases"),
    (("base", "maquillaje rostro"), "bases"),

    # Maquillaje - labios
    (("tinta para labios", "tinta labial", "labial liquido", "liquid lipstick", "lip tint"), "labiales-liquidos"),
    (("lip gloss", "gloss", "balsamo labial", "lip balm", "lip oil"), "gloss-balsamos"),
    (("lapiz labial", "lip liner", "delineador labial"), "lapices-labiales"),
    (("labial", "lipstick", "lip stick", "tinta"), "labiales"),

    # Maquillaje - ojos
    (("sombras", "sombra", "eyeshadow", "paleta de ojos"), "sombras-para-ojos"),
    (("ceja", "brow", "cejas", "delineador cejas", "delineador para cejas", "delineador de cejas"), "cejas"),
    (("delineador", "eyeliner"), "delineadores"),
    (("pestañina", "mascara de pestañas", "mascara pestañas", "rimel", "pestañas postizas"), "mascaras-pestanas"),

    # Brochas / pinceles (antes que rubor/contorno para que "brocha" gane)
    (("kit brochas", "set brochas", "kit pinceles", "set pinceles"), "sets-brochas"),
    (("brocha ojos", "pincel ojos", "brochas ojos"), "brochas-ojos"),
    (("brocha rostro", "pincel rostro", "brochas rostro"), "brochas-rostro"),
    (("brocha", "pincel", "brush"), "brochas-pinceles"),

    # Maquillaje - rostro contorno/rubor
    (("rubor", "blush"), "rubores"),
    (("contorno", "bronzer"), "contorno"),
    (("iluminador", "highlighter"), "iluminador"),
    (("corrector", "concealer"), "correctores"),
    (("fijador", "setting spray", "fix spray"), "fijadores"),

    # Cuidado capilar (antes que accesorios para evitar que "cepillo" caiga en accesorios)
    (("shampoo", "acondicionador", "champu", "champú"), "shampoo-acondicionador"),
    (("mascarilla capilar", "mask capilar"), "mascarillas-capilares"),
    (("aceite capilar", "serum capilar", "suero capilar"), "aceites-serums-capilares"),
    (("perfume capilar", "perfume cabello", "fragancia capilar"), "perfumeria-capilar"),
    (("tratamiento capilar", "crecimiento cabello", "anti caspa", "antifrizz",
      "reparacion capilar", "biorepolarizacion"), "tratamientos-capilares"),
    (("cepillo capilar", "cepillo desenredante", "cepillo madera", "cepillo masajeador",
      "tangle teezer", "cepillo para desenredar"), "cepillos-capilares"),

    # Aplicadores / esponjas / accesorios
    (("esponja", "beauty blender", "sponge", "blender"), "esponjas-aplicadores"),
    (("removedor de esmalte", "dilusor de esmalte", "gotas para secar esmalte", "esmalte", "uñas", "unas"), "esmaltes-unas"),
    (("keratina",), "tratamientos-capilares"),
    (("cosmetiquera", "maleta", "organizador", "neceser", "espejo", "pinza", "tijera",
      "rizador", "encrespador", "separador"), "accesorios"),

    # Kits / sets
    (("kit de brochas", "set de brochas", "kit de pinceles", "set de pinceles"), "sets-brochas"),
    (("kit", "combo", "pack", "bundle"), "kits-sets"),

    # Perfumería / corporal
    (("perfume capilar", "perfume termoprotector", "perfume para el cabello", "fragancia capilar"), "perfumeria-capilar"),
    (("body splash", "bodysplash"), "body-splash"),
    (("perfume", "fragancia", "colonia", "eau de"), "perfumes-mujer"),

    # Skin care
    (("serum facial", "suero facial", "vitamina c", "niacinamida", "retinol"), "serums-faciales"),
    (("limpiador facial", "desmaquillante", "jabon facial", "gel limpiador"), "limpiadores-faciales"),
    (("crema", "hidratante", "humectante", "tónico", "toner", "protector solar"), "hidratantes-cremas"),
]


def normalize(text):
    s = text.lower().strip()
    s = (s.replace("á", "a").replace("é", "e").replace("í", "i")
           .replace("ó", "o").replace("ú", "u").replace("ñ", "n"))
    return s


def suggest_category(name, brand_name=""):
    text = normalize(name)
    brand = slugify(brand_name)

    # Reglas específicas de marca
    if brand == "prosa-colombia":
        if "delineador" in text:
            return "delineadores"
        if "pestañina" in text or "mascara" in text:
            return "mascaras-pestanas"

    # Evitar que "a base de" active la regla de bases
    has_base_phrase = "a base de" in text

    for keywords, slug in KEYWORD_RULES:
        for kw in keywords:
            if kw == "base" and has_base_phrase:
                continue
            if re.search(r"(^|\s)" + re.escape(kw) + r"(\s|$|[^a-z])", text):
                return slug
    return None


def is_descendant(child_id, ancestor_id, cats):
    if child_id == ancestor_id:
        return True
    node = cats.get(child_id)
    while node and node.get("parent"):
        if node["parent"] == ancestor_id:
            return True
        node = cats.get(node["parent"])
    return False


def get_category_tree():
    cats = {c["_id"]: c for c in db.categories.find({"active": True})}
    tree = {}
    for oid, c in cats.items():
        tree.setdefault(str(c.get("parent") or "root"), []).append(c)
    return cats, tree


def get_leaf_slugs(cats):
    parents = set(c.get("parent") for c in cats.values() if c.get("parent"))
    return [c["slug"] for oid, c in cats.items() if oid not in parents]


def main():
    parser = argparse.ArgumentParser(description="Audita y corrige categorías de productos")
    parser.add_argument("--apply", action="store_true", help="Aplicar correcciones")
    args = parser.parse_args()

    cats, tree = get_category_tree()
    slug_to_id = {c["slug"]: c["_id"] for c in cats.values()}

    products = list(db.products.find({"active": True}, {
        "name": 1, "category": 1, "brand": 1, "brandId": 1
    }))

    brand_cache = {}
    def brand_name_of(bid):
        if not bid:
            return ""
        if bid not in brand_cache:
            b = db.brands.find_one({"_id": bid}, {"name": 1})
            brand_cache[bid] = b["name"] if b else ""
        return brand_cache[bid]

    mismatches = []
    for p in products:
        current = cats.get(p.get("category"))
        current_slug = current["slug"] if current else None
        brand_name = brand_name_of(p.get("brandId"))
        suggested = suggest_category(p["name"], brand_name)

        if not suggested or suggested == current_slug:
            continue

        if current:
            target = cats.get(slug_to_id.get(suggested))
            target_id = target["_id"] if target else None

            # Si la categoría actual es descendiente de la sugerida, no mover a una más general
            if target_id and is_descendant(current["_id"], target_id, cats):
                continue

            # Si sugerimos una categoría más general en el mismo árbol y la actual es hoja, mantener hoja
            if target_id and is_descendant(target_id, current["_id"], cats):
                continue

            # No sacar productos capilares de su rama salvo que sea claramente otra cosa
            capilar_root = slug_to_id.get("cuidado-capilar")
            if capilar_root and is_descendant(current["_id"], capilar_root, cats):
                if not is_descendant(target_id, capilar_root, cats):
                    continue

            # No sacar sets de brochas a kits genéricos
            if current_slug == "sets-brochas" and suggested == "kits-sets":
                continue

            # No sacar productos de subcategorías de brochas/pinceles
            brochas_root = slug_to_id.get("brochas-pinceles")
            if brochas_root and is_descendant(current["_id"], brochas_root, cats):
                if suggested not in ("brochas-pinceles", "brochas-ojos", "brochas-rostro", "sets-brochas"):
                    continue

            # No sacar cepillos capilares salvo a otra subcategoría capilar
            cepillos_root = slug_to_id.get("cepillos-capilares")
            if cepillos_root and is_descendant(current["_id"], cepillos_root, cats):
                if not is_descendant(target_id, capilar_root, cats):
                    continue
                # Mantener cepillos en cepillos-capilares a menos que sea claramente otro producto
                if current_slug == "cepillos-capilares":
                    continue

        mismatches.append({
            "_id": p["_id"],
            "name": p["name"],
            "brand": brand_name,
            "current": current_slug,
            "suggested": suggested,
        })

    print(f"Productos activos: {len(products)}")
    print(f"Cambios sugeridos: {len(mismatches)}\n")

    by_target = {}
    for m in mismatches:
        by_target.setdefault(m["suggested"], []).append(m)

    for slug, items in sorted(by_target.items()):
        target_name = cats.get(slug_to_id.get(slug), {}).get("name", slug)
        print(f"  -> {target_name} ({slug}): {len(items)}")
        for m in items[:10]:
            print(f"      {m['current'] or 'N/A'} -> {slug} | {m['name'][:70]}")
        if len(items) > 10:
            print(f"      ... y {len(items) - 10} más")

    if not args.apply:
        print("\n[Dry-run] Ejecuta con --apply para corregir")
        return

    now = datetime.now(timezone.utc)
    changed = 0
    for m in mismatches:
        target_id = slug_to_id.get(m["suggested"])
        if not target_id:
            continue
        db.products.update_one({"_id": m["_id"]}, {"$set": {
            "category": target_id,
            "updatedAt": now,
        }})
        changed += 1

    print(f"\nCorregidos: {changed} productos")


if __name__ == "__main__":
    main()
