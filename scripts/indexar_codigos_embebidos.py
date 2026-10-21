#!/usr/bin/env python3
"""Indexa en barcode_lookup los códigos de barras guardados solo dentro del producto.

El escáner del POS y la búsqueda por código consultan barcode_lookup. Los códigos
que quedaron únicamente en products.barcodes o products.shades[].barcodes (cargues
viejos) no se encuentran: el cajero escanea y recibe «Código no encontrado». Este
script los agrega como códigos GLOBALES (sin sucursal):

  - código de un solo tono, en un producto con 2+ tonos → atado a ese tono
    (el POS preselecciona el tono al escanearlo);
  - código del producto, de un producto de 0/1 tono (la vista oculta ese tono)
    o repetido en varios tonos del mismo producto → a nivel de producto
    (el POS pregunta el tono).

Nunca modifica ni borra filas existentes. Se salta, y los lista, los códigos que
chocarían:
  - ya indexados para OTRO producto, o iguales salvo mayúsculas a uno indexado;
  - presentes en dos productos activos distintos (producto duplicado);
  - iguales al productCode de otro producto (el escáner resolvería al equivocado).

Solo productos activos: el escáner no vende los desactivados. Idempotente: una
segunda corrida no inserta nada.

    python3 ops/scripts/indexar_codigos_embebidos.py            # dry-run
    python3 ops/scripts/indexar_codigos_embebidos.py --apply
"""
import argparse
import os
import sys
from collections import Counter, defaultdict
from datetime import datetime, timezone

from pymongo import MongoClient
from pymongo.errors import BulkWriteError


def _codigos(valor):
    """Strings no vacíos y recortados, sin repetir, en su orden."""
    vistos, out = set(), []
    for c in valor if isinstance(valor, list) else []:
        if isinstance(c, str) and c.strip() and c.strip() not in vistos:
            vistos.add(c.strip())
            out.append(c.strip())
    return out


def candidatos_de(producto):
    """[(código, shadeId|None)] que el producto declara en sus campos embebidos."""
    propios = _codigos(producto.get('barcodes'))
    tonos = producto.get('shades') if isinstance(producto.get('shades'), list) else []
    tonos_de = defaultdict(list)  # código → tonos que lo traen
    for tono in tonos:
        for c in _codigos((tono or {}).get('barcodes')):
            tonos_de[c].append(tono)

    out = [(c, None) for c in propios]
    for c, con_codigo in tonos_de.items():
        if c in propios:
            continue
        tono = con_codigo[0]
        # Atado al tono solo si identifica UNO, en un producto que de verdad
        # tiene selector (2+ tonos) y el tono tiene _id (regla 10).
        if len(tonos) >= 2 and len(con_codigo) == 1 and tono.get('_id') is not None:
            out.append((c, tono['_id']))
        else:
            out.append((c, None))
    return out


def planificar(productos, indexados, codigos_producto):
    """Decide qué filas insertar.

    productos         docs activos {_id, name, productCode, barcodes, shades}
    indexados         {barcode: productId} de barcode_lookup
    codigos_producto  {PRODUCTCODE en mayúsculas: {productId, …}} de todo el catálogo

    Devuelve (nuevas, saltados, ya_indexados): nuevas = filas a insertar,
    saltados = [(código, producto, motivo)], ya_indexados = cuántos ya estaban.
    """
    por_clave = defaultdict(list)  # código en mayúsculas → [(código, shadeId, producto)]
    for p in productos:
        for c, shade in candidatos_de(p):
            por_clave[c.upper()].append((c, shade, p))

    indexado_por_clave = {b.upper(): b for b in indexados}
    nuevas, saltados, ya = [], [], 0
    for clave, lista in por_clave.items():
        dueños = {p['_id'] for _, _, p in lista}
        if len(dueños) > 1:
            nombres = ' / '.join(sorted({f"{p.get('name')} ({p.get('productCode') or 's/c'})" for _, _, p in lista}))
            for c, _, p in lista:
                saltados.append((c, p, f'está en varios productos activos: {nombres}'))
            continue
        for c, shade, p in lista:
            if c in indexados:
                if indexados[c] == p['_id']:
                    ya += 1
                else:
                    saltados.append((c, p, 'ya está indexado para otro producto'))
                continue
            if clave in indexado_por_clave:
                saltados.append((c, p, f'choca con {indexado_por_clave[clave]!r} (solo difiere en mayúsculas)'))
                continue
            if codigos_producto.get(clave, set()) - {p['_id']}:
                saltados.append((c, p, 'es el productCode de otro producto'))
                continue
            fila = {'barcode': c, 'productId': p['_id']}
            if shade is not None:
                fila['shadeId'] = shade
            nuevas.append(fila)
    return nuevas, saltados, ya


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--apply', action='store_true', help='escribe en la base (por defecto dry-run)')
    ap.add_argument('--dry-run', action='store_true', help='sólo muestra lo que haría (por defecto)')
    ap.add_argument('--uri', default=os.environ.get('MONGODB_URI', 'mongodb://localhost:27017/glamour'))
    ap.add_argument('--db', default=os.environ.get('MONGODB_NAME', 'glamour'))
    args = ap.parse_args()
    aplicar = args.apply and not args.dry_run

    db = MongoClient(args.uri)[args.db]
    productos = list(db.products.find(
        {'active': True}, {'name': 1, 'productCode': 1, 'barcodes': 1, 'shades._id': 1, 'shades.name': 1, 'shades.barcodes': 1}))
    indexados = {f['barcode']: f['productId'] for f in db.barcode_lookup.find({}, {'barcode': 1, 'productId': 1})}
    codigos_producto = defaultdict(set)
    for p in db.products.find({'productCode': {'$type': 'string', '$ne': ''}}, {'productCode': 1}):
        codigos_producto[p['productCode'].strip().upper()].add(p['_id'])

    nuevas, saltados, ya = planificar(productos, indexados, codigos_producto)
    con_tono = sum(1 for f in nuevas if 'shadeId' in f)
    print(f'Productos activos revisados ........ {len(productos)}')
    print(f'Códigos ya indexados ............... {ya}')
    print(f'Códigos por indexar ................ {len(nuevas)}  ({con_tono} atados a un tono, {len(nuevas) - con_tono} de producto)')
    print(f'Códigos saltados por conflicto ..... {len(saltados)}')
    for motivo, n in Counter(m.split(':')[0] for _, _, m in saltados).most_common():
        print(f'    {n:4}  {motivo}')
    for c, p, motivo in saltados:
        print(f'    - {c!r:18} {p.get("name")} ({p.get("productCode") or "s/c"}): {motivo}')
    nombre = {p['_id']: p.get('name') for p in productos}
    tono_de = {t['_id']: t.get('name') for p in productos for t in (p.get('shades') or []) if t.get('_id') is not None}
    for f in nuevas[:12]:
        print(f'    + {f["barcode"]!r:18} {nombre[f["productId"]]}' + (f' · tono {tono_de[f["shadeId"]]}' if 'shadeId' in f else ''))
    if len(nuevas) > 12:
        print(f'    … y {len(nuevas) - 12} más')

    if not aplicar:
        print('\nDry-run: no se escribió nada. Para indexarlos: --apply')
        return 0
    if not nuevas:
        print('\nNada que indexar.')
        return 0
    ahora = datetime.now(timezone.utc)
    for f in nuevas:
        f['createdAt'] = ahora
    try:
        res = db.barcode_lookup.insert_many(nuevas, ordered=False)
        insertadas = len(res.inserted_ids)
    except BulkWriteError as e:
        # Otro proceso indexó alguno entre la lectura y la escritura: el índice
        # único lo rechaza y el resto sigue (ordered=False).
        insertadas = e.details.get('nInserted', 0)
        print(f'Aviso: {len(e.details.get("writeErrors", []))} códigos ya existían al escribir; no se tocaron.')
    print(f'\nIndexados {insertadas} códigos en barcode_lookup.')
    return 0


if __name__ == '__main__':
    sys.exit(main())
