import re
import pymongo
from collections import Counter



# ── logger JSON canonico ───────────────────────────────────────────────────
sys.path.insert(0, '/home/johanhome/Documents/GLAMOUR/ops')
from logger import setup_logger, install_print_shim
log = setup_logger("ops.reassign_subcategories")
install_print_shim(log)
client = pymongo.MongoClient('mongodb://localhost:27017/glamour')
db = client.glamour

KEYWORD_TO_SUBCAT = [
    ('base ', 'bases'), ('base de', 'bases'), ('base l', 'bases'), ('base c', 'bases'),
    ('tinta de', 'bases'), ('serum tinted', 'bases'),
    ('labial', 'labiales'), ('lip ', 'labiales'), ('brillo', 'labiales'), ('gloss', 'labiales'),
    ('lip balm', 'labiales'), ('lip oil', 'labiales'),
    ('sombra', 'sombras-para-ojos'), ('paleta de sombras', 'sombras-para-ojos'),
    ('rubor', 'rubores'), ('blush', 'rubores'),
    ('contorno', 'contorno-iluminador'), ('iluminador', 'contorno-iluminador'),
    ('highlighter', 'contorno-iluminador'), ('bronce', 'contorno-iluminador'),
    ('delineador', 'delineadores'), ('eyeliner', 'delineadores'),
    ('pesta', 'mascaras-pestanas'), ('mascara de pest', 'mascaras-pestanas'),
    ('brocha', 'brochas-pinceles'), ('pincel', 'brochas-pinceles'),
    ('esponja', 'esponjas-aplicadores'), ('beauty blender', 'esponjas-aplicadores'),
    ('kit', 'kits-sets'), ('set ', 'kits-sets'), ('combo', 'kits-sets'),
    ('esmalte', 'esmaltes-unas'),
    ('shampoo', 'shampoo-acondicionador'), ('champú', 'shampoo-acondicionador'),
    ('acondicionador', 'shampoo-acondicionador'),
    ('mascarilla', 'mascarillas-capilares'),
    ('aceite', 'aceites-serums-capilares'), ('serum capilar', 'aceites-serums-capilares'),
    ('tratamiento', 'tratamientos-capilares'), ('keratina', 'tratamientos-capilares'),
    ('crema', 'hidratantes-cremas'), ('hidratante', 'hidratantes-cremas'),
    ('serum', 'serums-faciales'),
    ('limpiador', 'limpiadores-faciales'), ('desmaquillante', 'limpiadores-faciales'),
    ('protector solar', 'limpiadores-faciales'),
    ('perfume', 'perfumes-mujer'),
    ('body splash', 'body-splash'),
    # Bloom brand products
    ('petal', 'rubores'), ('petan', 'rubores'),
    ('puff', 'esponjas-aplicadores'), ('borla', 'esponjas-aplicadores'),
    ('voluminizer', 'labiales'), ('volumen', 'labiales'),
    ('defin', 'delineadores'),
    ('pearl', 'contorno-iluminador'),
    ('shell', 'labiales'),
    ('tijer', 'kits-sets'),
    ('candy', 'labiales'),
    ('aplicador', 'esponjas-aplicadores'),
    ('desenred', 'mascarillas-capilares'),
    ('cera', 'tratamientos-capilares'),
    ('pezo', 'kits-sets'),
    ('amore mio', 'labiales'),
    ('mascara', 'mascaras-pestanas'),
    # General
    ('polvo', 'bases'), ('full cover', 'bases'), ('cover', 'bases'),
    ('desodorante', 'kits-sets'),
    ('aceite', 'aceites-serums-capilares'),
    ('tinte', 'labiales'),
    ('lips', 'labiales'),
    ('ojo', 'delineadores'),
    ('cara', 'hidratantes-cremas'),
    ('cuerpo', 'hidratantes-cremas'),
    ('cabeza', 'shampoo-acondicionador'),
    ('cabello', 'shampoo-acondicionador'),
    ('facial', 'limpiadores-faciales'),
    ('pomada', 'tratamientos-capilares'),
    ('toner', 'limpiadores-faciales'),
    ('cosmetiquera', 'kits-sets'),
    ('bolso', 'kits-sets'),
    ('gel', 'mascarillas-capilares'),
    ('cremoso', 'hidratantes-cremas'),
    ('olores', 'perfumes-mujer'),
    ('fragan', 'perfumes-mujer'),
    ('bouquet', 'rubores'),
    ('puff', 'esponjas-aplicadores'),
    ('x 24', 'kits-sets'),
    ('x 12', 'kits-sets'),
    ('x 9', 'kits-sets'),
    ('pcs', 'kits-sets'),
    ('jabón', 'limpiadores-faciales'),
    ('estuche', 'kits-sets'),
    ('silicon', 'esponjas-aplicadores'),
    ('peinilla', 'brochas-pinceles'),
    ('espatula', 'esponjas-aplicadores'),
    ('secador', 'brochas-pinceles'),
    ('planch', 'brochas-pinceles'),
    ('pulser', 'kits-sets'),
    ('collar', 'kits-sets'),
    ('anillo', 'kits-sets'),
    ('gafas', 'kits-sets'),
    ('sombrero', 'kits-sets'),
    ('mochil', 'kits-sets'),
    ('cepillo', 'brochas-pinceles'),
    ('banda', 'kits-sets'),
    ('sombrilla', 'kits-sets'),
    ('reloj', 'kits-sets'),
    ('postizos', 'kits-sets'),
    ('extens', 'kits-sets'),
    ('pestañina', 'mascaras-pestanas'),
    ('lagrim', 'kits-sets'),
    ('tonico', 'serums-faciales'),
    ('gel', 'limpiadores-faciales'),
    ('miel', 'hidratantes-cremas'),
    ('jale', 'tratamientos-capilares'),
    ('shamp', 'shampoo-acondicionador'),
    ('acond', 'shampoo-acondicionador'),
    ('balsam', 'hidratantes-cremas'),
    ('enjuag', 'mascarillas-capilares'),
    ('tónico', 'serums-faciales'),
    ('gel limpiador', 'limpiadores-faciales'),
    ('estuche de maquillaje', 'kits-sets'),
    ('palo', 'mascarillas-capilares'),
    ('reparador', 'tratamientos-capilares'),
    ('fijador', 'kits-sets'),
    ('infusion', 'serums-faciales'),
    ('bala', 'kits-sets'),
    ('jabón de', 'limpiadores-faciales'),
    ('talla', 'kits-sets'),
    ('grande', 'kits-sets'),
    ('pequeñ', 'kits-sets'),
    ('ciruela', 'hidratantes-cremas'),
    ('flor', 'kits-sets'),
    ('paleta', 'sombras-para-ojos'),
    ('gel para', 'limpiadores-faciales'),
    ('peeling', 'limpiadores-faciales'),
    ('shav', 'kits-sets'),
    ('bals', 'hidratantes-cremas'),
    ('polvo', 'kits-sets'),
    ('soluciones', 'serums-faciales'),
    ('exfoliant', 'limpiadores-faciales'),
    ('corporal', 'hidratantes-cremas'),
    ('rodill', 'mascarillas-capilares'),
    ('oleo', 'aceites-serums-capilares'),
    ('secad', 'kits-sets'),
    ('bloom fuller', 'labiales'),
    ('bloom contor', 'contorno-iluminador'),
    ('bloom over', 'sombras-para-ojos'),
    ('bloom shap', 'contorno-iluminador'),
    ('bloom cream', 'hidratantes-cremas'),
    ('bloom care', 'limpiadores-faciales'),
    ('bloom face', 'limpiadores-faciales'),
    ('bloom kiss', 'labiales'),
    ('bloom wedg', 'brochas-pinceles'),
    ('bloom touch up', 'bases'),
    ('bloom lash', 'mascaras-pestanas'),
    ('bloom press', 'sombras-para-ojos'),
    ('bloom vivid', 'labiales'),
    ('bloom ink', 'delineadores'),
    ('bloom sweet', 'labiales'),
    ('bloom game', 'kits-sets'),
    ('bloom fan', 'kits-sets'),
    ('bloom wing', 'delineadores'),
    ('bloom line', 'delineadores'),
    ('bloom bend', 'delineadores'),
    ('bloom bead', 'kits-sets'),
    ('bloom bag', 'kits-sets'),
    ('bloom ssa', 'kits-sets'),
    ('bloom bb', 'bases'),
    ('bloom cc', 'bases'),
    ('bloom tan', 'contorno-iluminador'),
    ('bloom glow', 'contorno-iluminador'),
    ('bloom color', 'rubores'),
    ('bloom bell', 'kits-sets'),
    ('bloom flex', 'kits-sets'),
    ('bloom full', 'labiales'),
    ('bloom comb', 'brochas-pinceles'),
    ('bloom pad', 'esponjas-aplicadores'),
    ('bloom sculpt', 'contorno-iluminador'),
    ('bloom fib', 'kits-sets'),
    ('bloom cleans', 'limpiadores-faciales'),
    ('bloom mois', 'hidratantes-cremas'),
    ('bloom oil', 'aceites-serums-capilares'),
    ('bloom powd', 'sombras-para-ojos'),
    ('bloom spa', 'limpiadores-faciales'),
    ('bloom ey', 'sombras-para-ojos'),
    ('bloom lash', 'mascaras-pestanas'),
    ('bloom bal', 'labiales'),
    ('bloom br', 'rubores'),
    ('bloom pi', 'kits-sets'),
    ('bloom ca', 'kits-sets'),
    ('bloom qu', 'kits-sets'),
    ('bloom lo', 'kits-sets'),
    ('bloom o', 'kits-sets'),
    ('bloom p', 'kits-sets'),
    ('bloom s', 'kits-sets'),
    # Catch-all for remaining accesorios
    ('collar', 'kits-sets'),
    ('pulser', 'kits-sets'),
    ('anillo', 'kits-sets'),
    ('gafas', 'kits-sets'),
    ('sombrero', 'kits-sets'),
    ('mochil', 'kits-sets'),
    ('banda', 'kits-sets'),
    ('sombrilla', 'kits-sets'),
    ('reloj', 'kits-sets'),
    ('postizos', 'kits-sets'),
    ('extens', 'kits-sets'),
    ('cosmetiquera', 'kits-sets'),
    ('cosmetiq', 'kits-sets'),
    ('vanity', 'kits-sets'),
    ('neceser', 'kits-sets'),
    ('organizador', 'kits-sets'),
    ('moon', 'kits-sets'),
]

cats_by_id = {c['_id']: c for c in db.categories.find({})}
cats_by_slug = {c['slug']: c for c in db.categories.find({})}

parents = [c for c in cats_by_id.values() if not c.get('parent')]
subcats = [c for c in cats_by_id.values() if c.get('parent')]
print(f'Categorias top-level: {len(parents)}, subcategorias: {len(subcats)}')

stats = Counter()
unmatched = []
total_reassigned = 0

# Para cada parent, contar la subcategoría más común entre los productos ya asignados
# así los sin-match caen en la subcategoría dominante de su parent
parent_dominant_subcat = {}
for c in db.categories.find({'parent': {'$ne': None}}, {'_id': 1, 'slug': 1, 'parent': 1}):
    count = db.products.count_documents({'category': c['_id']})
    parent_id = str(c['parent'])
    if count > parent_dominant_subcat.get(parent_id, (0, None))[0]:
        parent_dominant_subcat[parent_id] = (count, c['slug'])

print('Subcategoría dominante por parent:')
parent_by_id = {str(p['_id']): p['slug'] for p in parents}
for pid, (cnt, slug) in parent_dominant_subcat.items():
    if cnt > 0:
        print(f'  {parent_by_id.get(pid, "?")} → {slug} ({cnt} productos)')

for p in db.products.find({'category': {'$ne': None}}, {'name': 1, 'category': 1, 'tags': 1}):
    cat = cats_by_id.get(p.get('category'))
    if not cat or cat.get('parent'):
        continue

    name = (p.get('name') or '').lower()
    tags = ' '.join(p.get('tags') or []).lower()
    haystack = f' {name} {tags} '

    target_slug = None
    for kw, slug in KEYWORD_TO_SUBCAT:
        if kw in haystack:
            target_slug = slug
            break

    if not target_slug:
        # Fallback: subcategoría dominante del parent
        parent_id = str(cat['_id'])
        if parent_id in parent_dominant_subcat:
            target_slug = parent_dominant_subcat[parent_id][1]

    if not target_slug:
        unmatched.append((cat['slug'], p.get('name')))
        continue

    new_cat = cats_by_slug.get(target_slug)
    if not new_cat:
        continue

    db.products.update_one({'_id': p['_id']}, {'$set': {'category': new_cat['_id']}})
    stats[f'{cat["slug"]}→{target_slug}'] += 1
    total_reassigned += 1

print(f'\nProductos reasignados: {total_reassigned}')
print(f'Sin match: {len(unmatched)}')
print(f'\nTop 15 reasignaciones:')
for k, v in stats.most_common(15):
    print(f'  {k:50s} {v}')
print(f'\nSin match (primeros 25):')
for pslug, name in unmatched[:25]:
    print(f'  [{pslug}] {name}')
