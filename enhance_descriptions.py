import argparse
import re
from collections import Counter
from datetime import datetime, timezone
from html import unescape

from pymongo import MongoClient



# ── logger JSON canonico ───────────────────────────────────────────────────
sys.path.insert(0, '/home/johanhome/Documents/GLAMOUR/ops')
from logger import setup_logger, install_print_shim
log = setup_logger("ops.enhance_descriptions")
install_print_shim(log)
MONGO_URI = "mongodb://localhost:27017/glamour"

HTML_TAG_RE = re.compile(r"<[^>]+>")
WHITESPACE_RE = re.compile(r"\s+")


def strip_html(text):
    if not text:
        return ""
    s = HTML_TAG_RE.sub(" ", text)
    s = unescape(s)
    s = WHITESPACE_RE.sub(" ", s).strip()
    return s


TEMPLATES = {
    "labiales": "{name} de {brand}. Labial con color intenso, fórmula confortable y acabado profesional. Aplica directamente en labios limpios y construye la intensidad deseada. Ideal para realzar tu look diario o eventos especiales.",
    "labiales-liquidos": "{name} de {brand}. Labial líquido de larga duración con pigmentación vibrante y acabado impecable. Aplica una capa fina y deja secar antes de cerrar los labios.",
    "lapices-labiales": "{name} de {brand}. Lápiz labial de alta pigmentación, textura cremosa y fácil aplicación. Define el contorno de tus labios o rellénalos por completo.",
    "gloss-balsamos": "{name} de {brand}. Brillo o bálsamo labial que hidrata y aporta un toque de color y luminosidad. Lleva siempre contigo para labios cuidados y radiantes.",
    "bases": "{name} de {brand}. Base de maquillaje con fórmula de calidad que unifica el tono, disimula imperfecciones y deja la piel con acabado profesional. Aplica con brocha, esponja o dedos y difumina bien.",
    "base-liquida": "{name} de {brand}. Base líquida de fácil aplicación con cobertura adaptable y acabado natural. Unifica el rostro y mantiene el maquillaje fresco durante horas.",
    "bb-cc-cream": "{name} de {brand}. BB/CC Cream que hidrata, unifica el tono y aporta ligera cobertura en un solo paso. Ideal para looks naturales y rutinas rápidas.",
    "correctores": "{name} de {brand}. Corrector con alta cobertura y fácil difuminación. Disimula ojeras, manchas y pequeñas imperfecciones para un rostro uniforme y luminoso.",
    "rubores": "{name} de {brand}. Rubor con pigmentación balanceada y acabado natural. Aporta color y frescura a los pómulos. Aplica sobre el maquillaje y difumina hacia las sienes.",
    "contorno": "{name} de {brand}. Contorno en polvo, crema o stick para esculpir el rostro con precisión. Textura sedosa, fácil de difuminar y acabado profesional.",
    "contorno-iluminador": "{name} de {brand}. Producto para esculpir e iluminar el rostro. Textura suave, alta pigmentación y fácil difuminación para un look definido y radiante.",
    "iluminador": "{name} de {brand}. Iluminador que aporta luminosidad y glow al rostro. Aplica en pómulos, nariz y arco de cupido para destacar tus facciones.",
    "polvos-compactos": "{name} de {brand}. Polvo compacto que fija el maquillaje, controla brillos y aporta acabado uniforme. Ideal para retocar durante el día.",
    "delineadores": "{name} de {brand}. Delineador de precisión para lograr trazos finos o dramáticos. Fórmula de larga duración, resistente al agua y de secado rápido.",
    "mascaras-pestanas": "{name} de {brand}. Máscara de pestañas que aporta volumen, longitud y definición. Fórmula ligera que no apesga ni deja grumos. Aplica desde la raíz con movimientos de zigzag.",
    "cejas": "{name} de {brand}. Producto para cejas con acabado definido y natural. Fija, rellena o perfila según su formato. Aplica siguiendo la dirección del vello.",
    "sombras-para-ojos": "{name} de {brand}. Sombra o paleta de ojos con tonos de alta pigmentación. Textura suave, fácil de difuminar y larga duración para looks versátiles.",
    "brochas-pinceles": "{name} de {brand}. Brocha o pincel con cerdas sintéticas de alta calidad. Diseñado para aplicar y difuminar producto con precisión y acabado profesional.",
    "brochas-ojos": "{name} de {brand}. Brocha para ojos que deposita y difumina sombras con precisión. Cerdas sintéticas suaves y resistentes para un look bien definido.",
    "brochas-rostro": "{name} de {brand}. Brocha para rostro ideal para aplicar bases, polvos, rubores o contour. Cerdas sintéticas de alta calidad para acabado uniforme.",
    "sets-brochas": "{name} de {brand}. Set de brochas profesionales con cerdas sintéticas de alta calidad. Incluye los formatos esenciales para rostro y ojos.",
    "esponjas-aplicadores": "{name} de {brand}. Esponja o aplicador para maquillaje. Difumina bases, correctores y cremas dejando un acabado uniforme. Húmedecer ligeramente para mejor resultado.",
    "fijadores": "{name} de {brand}. Fijador de maquillaje que prolonga la duración del look y refresca la piel. Spray ligero, rápida absorción y acabado natural.",
    "skin-care": "{name} de {brand}. Producto de cuidado facial formulado para mejorar la apariencia de la piel. Textura agradable, ingredientes seleccionados y resultados visibles con uso constante.",
    "serums-faciales": "{name} de {brand}. Sérum facial concentrado con activos seleccionados. Aplica sobre piel limpia antes de la crema hidratante para potenciar tu rutina de cuidado.",
    "hidratantes-cremas": "{name} de {brand}. Hidratante facial que nutre y mantiene la barrera de la piel. Textura agradable, absorción rápida y sensación de confort.",
    "limpiadores-faciales": "{name} de {brand}. Limpiador facial que remueve impurezas, maquillaje y exceso de grasa sin resecar. Deja la piel fresca, limpia y lista para tu rutina.",
    "tratamientos-capilares": "{name} de {brand}. Tratamiento capilar que nutre, repara y fortalece el cabello. Fórmula enriquecida para cabellos más sanos, manejables y con brillo.",
    "mascarillas-capilares": "{name} de {brand}. Mascarilla capilar intensiva que hidrata, repara y suaviza la fibra capilar. Aplica de medios a puntas, deja actuar y enjuaga.",
    "aceites-serums-capilares": "{name} de {brand}. Aceite o sérum capilar que aporta brillo, suavidad y nutrición. Aplica en medios y puntas sobre cabello húmedo o seco.",
    "cuidado-capilar": "{name} de {brand}. Producto de cuidado capilar pensado para mantener el cabello sano, fuerte y con brillo. Inclúyelo en tu rutina semanal.",
    "shampoo-acondicionador": "{name} de {brand}. Shampoo o acondicionador que limpia, hidrata y acondiciona el cabello. Fórmula suave para uso frecuente y resultados visibles.",
    "cepillos-capilares": "{name} de {brand}. Cepillo capilar diseñado para desenredar sin lastimar la fibra. Ideal para uso diario y para llevar en el bolso.",
    "perfumes-mujer": "{name} de {brand}. Fragancia femenina con notas envolventes y duraderas. Perfecta para acompañar tu rutina diaria o momentos especiales. Aplica en puntos de pulso.",
    "perfumeria": "{name} de {brand}. Fragancia con notas cuidadosamente seleccionadas. Aroma duradero y elegante para uso diario o eventos especiales.",
    "perfumeria-capilar": "{name} de {brand}. Perfume capilar que perfuma y aporta frescura al cabello. Aplica a distancia sobre cabello seco o húmedo.",
    "body-splash": "{name} de {brand}. Body splash refrescante con aroma delicado y duradero. Ideal para hidratar ligeramente la piel y perfumar tu día.",
    "accesorios": "{name} de {brand}. Accesorio de belleza pensado para complementar tu rutina. Diseño práctico, funcional y con acabado cuidado.",
    "sets-regalo": "{name} de {brand}. Set de regalo con productos seleccionados para consentirte o sorprender a alguien especial. Presentación ideal para cualquier ocasión.",
    "kits-sets": "{name} de {brand}. Kit o set con productos complementarios para completar tu rutina de belleza. Práctico, funcional y con excelente relación calidad-precio.",
    "esmaltes-unas": "{name} de {brand}. Esmalte de uñas con color intenso y acabado duradero. Aplica sobre uñas limpias y sella con capa protectora.",
    "encrespadores": "{name} de {brand}. Encrespador de pestañas para curvar y abrir la mirada. Diseño ergonómico con almohadilla suave para uso seguro.",
    "maquillaje": "{name} de {brand}. Producto de maquillaje profesional con fórmula de calidad. Aporta acabado impecable y larga duración para tu rutina de belleza.",
}


def load_categories(db):
    return {
        str(c["_id"]): {"slug": c.get("slug", ""), "name": c.get("name", "")}
        for c in db.categories.find({}, {"slug": 1, "name": 1})
    }


def normalize_text(text):
    return WHITESPACE_RE.sub(" ", (text or "").lower().strip())


def words_overlap(a, b):
    stop = {"de", "la", "el", "en", "y", "a", "o", "un", "una", "con", "por", "para", "del", "al", "los", "las"}
    aw = {w for w in re.findall(r"\b\w+\b", normalize_text(a)) if w not in stop and len(w) > 2}
    bw = {w for w in re.findall(r"\b\w+\b", normalize_text(b)) if w not in stop and len(w) > 2}
    if not aw or not bw:
        return 0
    return len(aw & bw) / min(len(aw), len(bw))


def is_generic(text, product_name, brand_name, dupes_counter):
    clean = strip_html(text)
    norm = normalize_text(clean)
    norm_name = normalize_text(product_name)
    norm_brand = normalize_text(brand_name)

    if len(clean) < 80:
        return True
    if norm == norm_name:
        return True
    if re.sub(r"\W+", "", norm) == re.sub(r"\W+", "", norm_name):
        return True
    if norm.startswith(norm_name) and len(norm) < len(norm_name) + 30:
        return True
    if "producto de" in norm and brand_name.lower() in norm:
        return True
    if dupes_counter.get(clean, 0) > 5:
        return True
    return False


def token_set(text):
    stop = {"de", "la", "el", "en", "y", "a", "o", "un", "una", "con", "por", "para", "del", "al", "los", "las", "que", "se", "es", "su"}
    return {w for w in re.findall(r"\b\w+\b", normalize_text(text)) if w not in stop and len(w) > 2}


def jaccard(a, b):
    sa, sb = token_set(a), token_set(b)
    if not sa or not sb:
        return 0.0
    return len(sa & sb) / len(sa | sb)


def shared_prefix(a, b):
    limit = min(len(a), len(b))
    i = 0
    while i < limit and a[i] == b[i]:
        i += 1
    return i


def find_similar_descriptions(products, jaccard_threshold=0.82, prefix_threshold=160):
    by_brand = {}
    for p in products:
        by_brand.setdefault(p.get("brand", ""), []).append(p)

    similar_ids = set()
    for brand, prods in by_brand.items():
        if len(prods) < 2:
            continue
        for i in range(len(prods)):
            for j in range(i + 1, len(prods)):
                d1 = strip_html(prods[i].get("description", ""))
                d2 = strip_html(prods[j].get("description", ""))
                if len(d1) < 120 or len(d2) < 120:
                    continue

                name_i = prods[i].get("name", "")
                name_j = prods[j].get("name", "")
                name_words_i = token_set(name_i)
                name_words_j = token_set(name_j)

                jac = jaccard(d1, d2)
                prefix_len = shared_prefix(d1, d2)
                prefix_text = d1[:prefix_len]
                prefix_words = token_set(prefix_text)

                is_similar = jac >= jaccard_threshold or prefix_len >= prefix_threshold
                prefix_has_distinctive = (
                    len(name_words_i & prefix_words) >= 2
                    or len(name_words_j & prefix_words) >= 2
                )

                if is_similar and not prefix_has_distinctive:
                    similar_ids.add(str(prods[i]["_id"]))
                    similar_ids.add(str(prods[j]["_id"]))
    return similar_ids


def pick_template(category_slug, name):
    slug = category_slug or "maquillaje"
    if slug in TEMPLATES:
        return TEMPLATES[slug]
    for key in TEMPLATES:
        if key in slug or slug in key:
            return TEMPLATES[key]
    return TEMPLATES["maquillaje"]


def enhance_description(product, categories):
    name = product.get("name", "").strip()
    brand = product.get("brand", "").strip() or "GLAMOUR"
    cat_id = str(product.get("category", ""))
    cat = categories.get(cat_id, {})
    cat_slug = cat.get("slug", "maquillaje")

    template = pick_template(cat_slug, name)
    return template.format(name=name, brand=brand)


def process_product(product, categories, dupes_counter, similar_ids):
    original = product.get("description", "") or ""
    cleaned = strip_html(original)
    name = product.get("name", "")
    brand = product.get("brand", "")
    pid = str(product.get("_id", ""))

    force_enhance = pid in similar_ids

    if is_generic(cleaned, name, brand, dupes_counter) or force_enhance:
        new_desc = enhance_description(product, categories)
        return cleaned, new_desc, "enhanced"

    if cleaned != original:
        return cleaned, cleaned, "cleaned"

    return original, original, "unchanged"


def main():
    parser = argparse.ArgumentParser(description="Limpia y mejora descripciones de productos en MongoDB")
    parser.add_argument("--apply", action="store_true", help="Aplicar cambios en la base de datos")
    parser.add_argument("--brand", default=None, help="Filtrar por nombre de marca")
    parser.add_argument("--limit", type=int, default=0, help="Procesar solo N productos (útil para pruebas)")
    parser.add_argument("--only-html", action="store_true", help="Solo limpiar HTML, no regenerar descripciones")
    parser.add_argument("--aggressive", action="store_true", help="Detectar y regenerar descripciones muy similares dentro de la misma marca")
    args = parser.parse_args()

    client = MongoClient(MONGO_URI)
    db = client.glamour
    categories = load_categories(db)

    query = {}
    if args.brand:
        query["brand"] = args.brand

    cursor = db.products.find(query, {"name": 1, "brand": 1, "description": 1, "category": 1})
    if args.limit:
        cursor = cursor.limit(args.limit)

    products = list(cursor)

    all_clean = [strip_html(p.get("description", "")) for p in products]
    dupes_counter = Counter(all_clean)
    similar_ids = find_similar_descriptions(products) if args.aggressive else set()

    changes = []
    stats = {"unchanged": 0, "cleaned": 0, "enhanced": 0}

    for p in products:
        original = p.get("description", "") or ""
        if args.only_html:
            cleaned = strip_html(original)
            new_desc = cleaned
            action = "cleaned" if cleaned != original else "unchanged"
        else:
            cleaned, new_desc, action = process_product(p, categories, dupes_counter, similar_ids)

        stats[action] += 1
        if action != "unchanged":
            changes.append({
                "_id": p["_id"],
                "name": p.get("name", ""),
                "brand": p.get("brand", ""),
                "action": action,
                "original": original,
                "new": new_desc,
            })

    print(f"=== {'APPLY' if args.apply else 'DRY-RUN'} ===")
    print(f"Productos analizados: {len(products)}")
    print(f"  Sin cambios: {stats['unchanged']}")
    print(f"  Solo limpieza HTML: {stats['cleaned']}")
    print(f"  Mejoradas con plantilla: {stats['enhanced']}")

    print("\nMuestras de cambios:")
    for ch in changes[:15]:
        print(f"\n[{ch['action'].upper()}] {ch['brand']} — {ch['name']}")
        print(f"  ANTES: {ch['original'][:180]!r}")
        print(f"  DESPUÉS: {ch['new'][:180]!r}")

    if not args.apply:
        print("\n[Dry-run] No se escribió nada. Ejecuta con --apply para aplicar.")
        return

    now = datetime.now(timezone.utc)
    updated = 0
    for ch in changes:
        db.products.update_one(
            {"_id": ch["_id"]},
            {"$set": {"description": ch["new"], "updatedAt": now}}
        )
        updated += 1

    print(f"\n=== LISTO ===")
    print(f"Productos actualizados: {updated}")


if __name__ == "__main__":
    main()
