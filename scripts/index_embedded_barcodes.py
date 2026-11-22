#!/usr/bin/env python3
"""Indexes into barcode_lookup the barcodes stored only inside the product.

The POS scanner and the search by code query barcode_lookup. Codes that were
left only in products.barcodes or products.shades[].barcodes (old imports) are
not found: the cashier scans and gets «Código no encontrado». This script adds
them as GLOBAL codes (no branch):

  - code of a single shade, in a product with 2+ shades → bound to that shade
    (the POS preselects the shade when it is scanned);
  - product code, of a product with 0/1 shade (the view hides that shade)
    or repeated in several shades of the same product → at product level
    (the POS asks for the shade).

It never modifies or deletes existing rows. It skips, and lists, the codes that
would clash:
  - already indexed for ANOTHER product, or equal to an indexed one except for case;
  - present in two different active products (duplicated product);
  - equal to another product's productCode (the scanner would resolve to the wrong one).

Active products only: the scanner does not sell deactivated ones. Idempotent: a
second run inserts nothing.

    python3 ops/scripts/index_embedded_barcodes.py            # dry-run
    python3 ops/scripts/index_embedded_barcodes.py --apply
"""
import argparse
import os
import sys
from collections import Counter, defaultdict
from datetime import datetime, timezone

from pymongo import MongoClient
from pymongo.errors import BulkWriteError


def _codes(value):
    """Non-empty, trimmed strings, without repeats, in their order."""
    seen, out = set(), []
    for c in value if isinstance(value, list) else []:
        if isinstance(c, str) and c.strip() and c.strip() not in seen:
            seen.add(c.strip())
            out.append(c.strip())
    return out


def candidates_for(product):
    """[(code, shadeId|None)] that the product declares in its embedded fields."""
    own = _codes(product.get('barcodes'))
    shades = product.get('shades') if isinstance(product.get('shades'), list) else []
    shades_for = defaultdict(list)  # code → shades that carry it
    for shade in shades:
        for c in _codes((shade or {}).get('barcodes')):
            shades_for[c].append(shade)

    out = [(c, None) for c in own]
    for c, with_code in shades_for.items():
        if c in own:
            continue
        shade = with_code[0]
        # Bound to the shade only if it identifies ONE, in a product that really
        # has a picker (2+ shades) and the shade has an _id (rule 10).
        if len(shades) >= 2 and len(with_code) == 1 and shade.get('_id') is not None:
            out.append((c, shade['_id']))
        else:
            out.append((c, None))
    return out


def plan(products, indexed, product_codes):
    """Decides which rows to insert.

    products       active docs {_id, name, productCode, barcodes, shades}
    indexed        {barcode: productId} from barcode_lookup
    product_codes  {upper-case PRODUCTCODE: {productId, …}} from the whole catalog

    Returns (new_rows, skipped, already_indexed): new_rows = rows to insert,
    skipped = [(code, product, reason)], already_indexed = how many were already there.
    """
    by_key = defaultdict(list)  # upper-case code → [(code, shadeId, product)]
    for p in products:
        for c, shade in candidates_for(p):
            by_key[c.upper()].append((c, shade, p))

    indexed_by_key = {b.upper(): b for b in indexed}
    new_rows, skipped, already = [], [], 0
    for key, entries in by_key.items():
        owners = {p['_id'] for _, _, p in entries}
        if len(owners) > 1:
            names = ' / '.join(sorted({f"{p.get('name')} ({p.get('productCode') or 'no code'})" for _, _, p in entries}))
            for c, _, p in entries:
                skipped.append((c, p, f'in several active products: {names}'))
            continue
        for c, shade, p in entries:
            if c in indexed:
                if indexed[c] == p['_id']:
                    already += 1
                else:
                    skipped.append((c, p, 'already indexed for another product'))
                continue
            if key in indexed_by_key:
                skipped.append((c, p, f'clashes with {indexed_by_key[key]!r} (differs only in case)'))
                continue
            if product_codes.get(key, set()) - {p['_id']}:
                skipped.append((c, p, "is another product's productCode"))
                continue
            row = {'barcode': c, 'productId': p['_id']}
            if shade is not None:
                row['shadeId'] = shade
            new_rows.append(row)
    return new_rows, skipped, already


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--apply', action='store_true', help='writes to the database (dry-run by default)')
    ap.add_argument('--dry-run', action='store_true', help='only shows what it would do (default)')
    ap.add_argument('--uri', default=os.environ.get('MONGODB_URI', 'mongodb://localhost:27017/glamour'))
    ap.add_argument('--db', default=os.environ.get('MONGODB_NAME', 'glamour'))
    args = ap.parse_args()
    apply = args.apply and not args.dry_run

    db = MongoClient(args.uri)[args.db]
    products = list(db.products.find(
        {'active': True}, {'name': 1, 'productCode': 1, 'barcodes': 1, 'shades._id': 1, 'shades.name': 1, 'shades.barcodes': 1}))
    indexed = {f['barcode']: f['productId'] for f in db.barcode_lookup.find({}, {'barcode': 1, 'productId': 1})}
    product_codes = defaultdict(set)
    for p in db.products.find({'productCode': {'$type': 'string', '$ne': ''}}, {'productCode': 1}):
        product_codes[p['productCode'].strip().upper()].add(p['_id'])

    new_rows, skipped, already = plan(products, indexed, product_codes)
    with_shade = sum(1 for f in new_rows if 'shadeId' in f)
    print(f'Active products reviewed ........... {len(products)}')
    print(f'Codes already indexed .............. {already}')
    print(f'Codes to index ..................... {len(new_rows)}  ({with_shade} bound to a shade, {len(new_rows) - with_shade} product-level)')
    print(f'Codes skipped due to conflict ...... {len(skipped)}')
    for reason, n in Counter(m.split(':')[0] for _, _, m in skipped).most_common():
        print(f'    {n:4}  {reason}')
    for c, p, reason in skipped:
        print(f'    - {c!r:18} {p.get("name")} ({p.get("productCode") or "no code"}): {reason}')
    name_of = {p['_id']: p.get('name') for p in products}
    shade_name = {t['_id']: t.get('name') for p in products for t in (p.get('shades') or []) if t.get('_id') is not None}
    for f in new_rows[:12]:
        print(f'    + {f["barcode"]!r:18} {name_of[f["productId"]]}' + (f' · shade {shade_name[f["shadeId"]]}' if 'shadeId' in f else ''))
    if len(new_rows) > 12:
        print(f'    … and {len(new_rows) - 12} more')

    if not apply:
        print('\nDry-run: nothing was written. To index them: --apply')
        return 0
    if not new_rows:
        print('\nNothing to index.')
        return 0
    now = datetime.now(timezone.utc)
    for f in new_rows:
        f['createdAt'] = now
    try:
        res = db.barcode_lookup.insert_many(new_rows, ordered=False)
        inserted = len(res.inserted_ids)
    except BulkWriteError as e:
        # Another process indexed some of them between the read and the write: the
        # unique index rejects them and the rest go through (ordered=False).
        inserted = e.details.get('nInserted', 0)
        print(f'Notice: {len(e.details.get("writeErrors", []))} codes already existed at write time; left untouched.')
    print(f'\nIndexed {inserted} codes into barcode_lookup.')
    return 0


if __name__ == '__main__':
    sys.exit(main())
