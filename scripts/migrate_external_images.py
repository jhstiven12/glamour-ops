#!/usr/bin/env python3
"""Brings into uploads/ the product photos linked from supplier sites.

Golden rule 9: product images live in uploads/<uuid>.<ext> and the product
stores /uploads/<uuid>.<ext>. The importers left ~2000 photos linked to the
supplier's CDN (VTEX for Trendy/Samy, WordPress for Bloomshell); as of
2026-09-26 half of them returned 404.

What it does, per product:
  - Downloads every external URL that answers with a valid image and
    replaces it with /uploads/<uuid>.<ext> (same URL → same file).
  - Removes the URLs that are dead (404/410, or do not return an image).
  - Keeps the ones that fail for a transient reason (timeout, 5xx): they are
    retried on the next run.
  - If a product VISIBLE in the store (active + showOnline) is left without
    any photo, it hides it from the store (showOnline=false). It stays in the
    POS and in the admin; once a photo is uploaded it is shown again from the panel.

Idempotent: a second run only sees what is still external.
Leaves a CSV report in logs/ with the hidden products and the removed photos.

    python3 ops/scripts/migrate_external_images.py            # dry-run
    python3 ops/scripts/migrate_external_images.py --apply

After --apply: reindex Meilisearch (the thumbnail is images[0]):
    cd glamour-go && go run ./cmd/reindex
"""
import argparse
import csv
import datetime as dt
import os
import sys
import uuid
from concurrent.futures import ThreadPoolExecutor

import requests
from pymongo import MongoClient

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..'))
MAX_BYTES = 15 * 1024 * 1024
EXTENSIONS = {
    'image/jpeg': '.jpg', 'image/jpg': '.jpg', 'image/png': '.png',
    'image/webp': '.webp', 'image/gif': '.gif', 'image/avif': '.avif',
}
# File signatures: a 200 with a "page not found" HTML is not a photo.
SIGNATURES = [
    (b'\xff\xd8\xff', '.jpg'), (b'\x89PNG\r\n\x1a\n', '.png'), (b'GIF8', '.gif'),
]
DEAD_STATUSES = {404, 410}


def is_external(url):
    return isinstance(url, str) and url.startswith(('http://', 'https://'))


def detect_ext(content, content_type):
    for signature, ext in SIGNATURES:
        if content.startswith(signature):
            return ext
    if content[:4] == b'RIFF' and content[8:12] == b'WEBP':
        return '.webp'
    if content[4:12] in (b'ftypavif', b'ftypavis'):
        return '.avif'
    return None if not content_type.startswith('image/') else EXTENSIONS.get(content_type)


def download(url):
    """Returns ('ok', bytes, ext) | ('dead', reason) | ('transient', reason)."""
    try:
        r = requests.get(url, timeout=25, stream=True, headers={'User-Agent': 'GLAMOUR-migracion-imagenes/1.0'})
    except requests.RequestException as e:
        return ('transient', type(e).__name__)
    with r:
        if r.status_code in DEAD_STATUSES:
            return ('dead', f'HTTP {r.status_code}')
        if r.status_code >= 500 or r.status_code == 429:
            return ('transient', f'HTTP {r.status_code}')
        if r.status_code != 200:
            return ('dead', f'HTTP {r.status_code}')
        content = r.raw.read(MAX_BYTES + 1, decode_content=True)
        if len(content) > MAX_BYTES:
            return ('dead', 'más de 15 MB')
        mime = (r.headers.get('Content-Type') or '').split(';')[0].strip().lower()
        ext = detect_ext(content, mime)
        if not ext or len(content) < 100:
            return ('dead', f'no es una imagen ({mime or "sin tipo"})')
        return ('ok', content, ext)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--apply', action='store_true', help='writes files and updates the database (dry-run by default)')
    ap.add_argument('--uri', default=os.environ.get('MONGODB_URI', 'mongodb://localhost:27017/?directConnection=true'))
    ap.add_argument('--db', default=os.environ.get('MONGODB_NAME', 'glamour'))
    ap.add_argument('--uploads', default=os.path.join(ROOT, 'uploads'))
    ap.add_argument('--hilos', dest='threads', type=int, default=12)
    args = ap.parse_args()

    if not os.path.isdir(args.uploads):
        sys.exit(f'uploads directory does not exist: {args.uploads}')
    db = MongoClient(args.uri)[args.db]
    products = list(db.products.find(
        {'images': {'$elemMatch': {'$regex': '^https?://'}}},
        {'name': 1, 'brand': 1, 'images': 1, 'active': 1, 'showOnline': 1},
    ))
    urls = sorted({u for p in products for u in p.get('images', []) if is_external(u)})
    print(f'{len(products)} products with external photos, {len(urls)} unique URLs. Checking…')

    with ThreadPoolExecutor(max_workers=args.threads) as pool:
        results = dict(zip(urls, pool.map(download, urls)))

    # Save every valid photo only once (same URL → same file).
    local = {}
    for url, res in results.items():
        if res[0] != 'ok':
            continue
        name = uuid.uuid4().hex + res[2]
        if args.apply:
            path = os.path.join(args.uploads, name)
            with open(path + '.tmp', 'wb') as f:
                f.write(res[1])
            os.replace(path + '.tmp', path)
        local[url] = f'/uploads/{name}'

    count = {'ok': 0, 'dead': 0, 'transient': 0}
    for res in results.values():
        count[res[0]] += 1
    print(f"  downloadable: {count['ok']} · dead: {count['dead']} · transient (kept): {count['transient']}")

    report = []
    updated = hidden = 0
    for p in products:
        kept, removed = [], []
        for img in p.get('images', []):
            if not is_external(img):
                kept.append(img)
                continue
            res = results[img]
            if res[0] == 'ok':
                kept.append(local[img])
            elif res[0] == 'transient':
                kept.append(img)
            else:
                removed.append((img, res[1]))
        visible = p.get('active') is not False and p.get('showOnline') is not False
        hide = visible and not kept
        changes = {}
        if kept != p.get('images', []):
            changes['images'] = kept
        if hide:
            changes['showOnline'] = False
            hidden += 1
        if changes:
            updated += 1
            if args.apply:
                changes['updatedAt'] = dt.datetime.now(dt.timezone.utc)
                db.products.update_one({'_id': p['_id']}, {'$set': changes})
        if hide or removed:
            report.append({
                'producto_id': str(p['_id']), 'marca': p.get('brand', ''), 'nombre': p.get('name', ''),
                'accion': 'OCULTADO de la tienda (sin fotos)' if hide else 'fotos rotas quitadas',
                'fotos_quitadas': len(removed), 'fotos_que_quedan': len(kept),
                'motivos': '; '.join(sorted({m for _, m in removed})),
            })

    mode = 'APPLY' if args.apply else 'DRY-RUN'
    print(f'[{mode}] products to update: {updated} · hidden from the store for having no photo left: {hidden}')
    os.makedirs(os.path.join(ROOT, 'logs'), exist_ok=True)
    output = os.path.join(ROOT, 'logs', f"imagenes-externas-{dt.datetime.now():%Y%m%d-%H%M%S}-{mode.lower()}.csv")
    with open(output, 'w', newline='', encoding='utf-8') as f:
        columns = ['producto_id', 'marca', 'nombre', 'accion', 'fotos_quitadas', 'fotos_que_quedan', 'motivos']
        w = csv.DictWriter(f, fieldnames=columns)
        w.writeheader()
        w.writerows(sorted(report, key=lambda r: (r['accion'], r['marca'], r['nombre'])))
    print(f'report: {output}')
    if not args.apply:
        print('Dry-run: nothing written. Use --apply.')
    return 0


if __name__ == '__main__':
    sys.exit(main())
