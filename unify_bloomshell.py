import re
import pymongo
from bson import ObjectId
from collections import defaultdict



# ── logger JSON canonico ───────────────────────────────────────────────────
sys.path.insert(0, '/home/johanhome/Documents/GLAMOUR/ops')
from logger import setup_logger, install_print_shim
log = setup_logger("ops.unify_bloomshell")
install_print_shim(log)
client = pymongo.MongoClient('mongodb://localhost:27017/glamour')
db = client.glamour

bloom = db.brands.find_one({'name': 'Bloomshell'})
BLOOM_ID = bloom['_id']

# Cluster products by their name tokens (sorted alphabetically as a "fingerprint")
# Products with overlapping name tokens are candidates for merging.
# But simpler: group by first K words, then verify they share shades.

products = list(db.products.find({'brandId': BLOOM_ID}, {
    'name': 1, 'shades': 1, 'images': 1, 'price': 1, 'productCode': 1,
    'description': 1, 'stock': 1, 'comparePrice': 1, 'slug': 1, 'category': 1
}))

# Build sorted token set for each product as a fingerprint
def tokens(s):
    return set(re.findall(r'[a-z0-9áéíóúñ]+', s.lower()))

# Group by sorted token set similarity: use jaccard
def jaccard(a, b):
    if not a or not b: return 0
    return len(a & b) / len(a | b)

# Bucket by first word (cheap prefilter)
buckets = defaultdict(list)
for p in products:
    name = p.get('name', '').lower()
    if not name: continue
    first_word = name.split()[0] if name.split() else ''
    buckets[first_word].append(p)

# Within each bucket, cluster by token similarity
groups = []  # list of list of products
for word, bucket in buckets.items():
    # Greedy clustering: for each product, find existing group with jaccard >= 0.5
    for p in bucket:
        pt = tokens(p.get('name', ''))
        if not pt: continue
        best_group = None
        best_score = 0
        for g in groups:
            # Compare to group's "representative" (first member)
            gt = g[0]['_tokens']
            score = jaccard(pt, gt)
            if score > best_score:
                best_score = score
                best_group = g
        if best_score >= 0.5:
            best_group.append(p)
        else:
            p['_tokens'] = pt
            groups.append([p])
        p['_tokens'] = pt

# Filter groups with duplicates
duplicates = [g for g in groups if len(g) > 1]
print(f'Grupos con duplicados: {len(duplicates)}')
print(f'Total productos a unificar: {sum(len(g) for g in duplicates)}')

# Only merge groups where the products share at least 60% of the longest name's tokens
# (to avoid merging genuinely different products)
def should_merge(group):
    if len(group) < 2: return False
    # Compute token overlap of each pair
    sizes = [len(p['_tokens']) for p in group]
    max_size = max(sizes) if sizes else 0
    if max_size == 0: return False
    # Each product must share at least 60% of its tokens with the group representative
    rep = group[0]['_tokens']
    for p in group[1:]:
        if jaccard(p['_tokens'], rep) < 0.5:
            return False
    return True

# Sort by size (most dup first)
duplicates.sort(key=lambda g: -len(g))

merged_count = 0
skipped = 0
for group in duplicates:
    if not should_merge(group):
        skipped += 1
        continue
    primary = group[0]
    primary_id = primary['_id']
    merged_shades = []
    seen_shade_names = set()
    for p in group:
        for s in p.get('shades', []):
            sn = (s.get('name') or '').strip()
            if sn and sn.lower() not in seen_shade_names:
                seen_shade_names.add(sn.lower())
                merged_shades.append(s)
    seen_imgs = set()
    merged_images = []
    for p in group:
        for img in p.get('images', []):
            if img and img not in seen_imgs:
                seen_imgs.add(img)
                merged_images.append(img)
    total_stock = sum(p.get('stock', 0) for p in group)
    update = {
        '$set': {
            'shades': merged_shades,
            'images': merged_images[:10],
            'stock': total_stock,
        }
    }
    db.products.update_one({'_id': primary_id}, update)
    dup_ids = [p['_id'] for p in group[1:]]
    if dup_ids:
        db.products.delete_many({'_id': {'$in': dup_ids}})
    merged_count += 1
    # Print top examples
    if merged_count <= 15 or len(group) >= 4:
        rep_name = primary.get('name', '')[:55]
        print(f'  "{rep_name:55s}" | {len(group)} → 1 | {len(merged_shades)} tonos')

print(f'\nUnificados: {merged_count} grupos (skipped: {skipped})')
print(f'Productos eliminados: {sum(len(g)-1 for g in duplicates if should_merge(g))}')
print(f'\nBloomshell restantes: {db.products.count_documents({"brandId": BLOOM_ID})}')
print(f'Con 2+ shades: {db.products.count_documents({"brandId": BLOOM_ID, "shades.1": {"$exists": True}})}')
