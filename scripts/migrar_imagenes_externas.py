#!/usr/bin/env python3
"""Trae a uploads/ las fotos de producto enlazadas desde sitios de proveedores.

Regla de oro 9: las imágenes de producto viven en uploads/<uuid>.<ext> y el
producto guarda /uploads/<uuid>.<ext>. Los importadores dejaron ~2000 fotos
enlazadas al CDN del proveedor (VTEX de Trendy/Samy, WordPress de
Bloomshell); a 2026-09-26 la mitad daba 404.

Qué hace, por producto:
  - Descarga cada URL externa que responde con una imagen válida y la
    reemplaza por /uploads/<uuid>.<ext> (misma URL → mismo archivo).
  - Quita las URLs que están muertas (404/410, o no devuelven una imagen).
  - Conserva las que fallan por algo transitorio (timeout, 5xx): se reintentan
    en la próxima corrida.
  - Si un producto VISIBLE en la tienda (active + showOnline) queda sin
    ninguna foto, lo oculta de la tienda (showOnline=false). Sigue en el POS
    y en el admin; al cargarle una foto se vuelve a mostrar desde el panel.

Idempotente: una segunda corrida solo ve lo que siga siendo externo.
Deja un informe CSV en logs/ con los productos ocultados y las fotos quitadas.

    python3 ops/scripts/migrar_imagenes_externas.py            # dry-run
    python3 ops/scripts/migrar_imagenes_externas.py --apply

Después de --apply: reindexar Meilisearch (la miniatura es images[0]):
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

RAIZ = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..'))
MAX_BYTES = 15 * 1024 * 1024
EXTENSIONES = {
    'image/jpeg': '.jpg', 'image/jpg': '.jpg', 'image/png': '.png',
    'image/webp': '.webp', 'image/gif': '.gif', 'image/avif': '.avif',
}
# Firmas de archivo: un 200 con HTML de "página no encontrada" no es una foto.
FIRMAS = [
    (b'\xff\xd8\xff', '.jpg'), (b'\x89PNG\r\n\x1a\n', '.png'), (b'GIF8', '.gif'),
]
MUERTAS = {404, 410}


def es_externa(url):
    return isinstance(url, str) and url.startswith(('http://', 'https://'))


def detectar_ext(contenido, content_type):
    for firma, ext in FIRMAS:
        if contenido.startswith(firma):
            return ext
    if contenido[:4] == b'RIFF' and contenido[8:12] == b'WEBP':
        return '.webp'
    if contenido[4:12] in (b'ftypavif', b'ftypavis'):
        return '.avif'
    return None if not content_type.startswith('image/') else EXTENSIONES.get(content_type)


def descargar(url):
    """Devuelve ('ok', bytes, ext) | ('muerta', motivo) | ('transitoria', motivo)."""
    try:
        r = requests.get(url, timeout=25, stream=True, headers={'User-Agent': 'GLAMOUR-migracion-imagenes/1.0'})
    except requests.RequestException as e:
        return ('transitoria', type(e).__name__)
    with r:
        if r.status_code in MUERTAS:
            return ('muerta', f'HTTP {r.status_code}')
        if r.status_code >= 500 or r.status_code == 429:
            return ('transitoria', f'HTTP {r.status_code}')
        if r.status_code != 200:
            return ('muerta', f'HTTP {r.status_code}')
        contenido = r.raw.read(MAX_BYTES + 1, decode_content=True)
        if len(contenido) > MAX_BYTES:
            return ('muerta', 'más de 15 MB')
        tipo = (r.headers.get('Content-Type') or '').split(';')[0].strip().lower()
        ext = detectar_ext(contenido, tipo)
        if not ext or len(contenido) < 100:
            return ('muerta', f'no es una imagen ({tipo or "sin tipo"})')
        return ('ok', contenido, ext)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--apply', action='store_true', help='escribe archivos y actualiza la base (por defecto dry-run)')
    ap.add_argument('--uri', default=os.environ.get('MONGODB_URI', 'mongodb://localhost:27017/?directConnection=true'))
    ap.add_argument('--db', default=os.environ.get('MONGODB_NAME', 'glamour'))
    ap.add_argument('--uploads', default=os.path.join(RAIZ, 'uploads'))
    ap.add_argument('--hilos', type=int, default=12)
    args = ap.parse_args()

    if not os.path.isdir(args.uploads):
        sys.exit(f'no existe el directorio de uploads: {args.uploads}')
    db = MongoClient(args.uri)[args.db]
    productos = list(db.products.find(
        {'images': {'$elemMatch': {'$regex': '^https?://'}}},
        {'name': 1, 'brand': 1, 'images': 1, 'active': 1, 'showOnline': 1},
    ))
    urls = sorted({u for p in productos for u in p.get('images', []) if es_externa(u)})
    print(f'{len(productos)} productos con fotos externas, {len(urls)} URLs únicas. Verificando…')

    with ThreadPoolExecutor(max_workers=args.hilos) as pool:
        resultados = dict(zip(urls, pool.map(descargar, urls)))

    # Guardar cada foto válida una sola vez (misma URL → mismo archivo).
    locales = {}
    for url, res in resultados.items():
        if res[0] != 'ok':
            continue
        nombre = uuid.uuid4().hex + res[2]
        if args.apply:
            ruta = os.path.join(args.uploads, nombre)
            with open(ruta + '.tmp', 'wb') as f:
                f.write(res[1])
            os.replace(ruta + '.tmp', ruta)
        locales[url] = f'/uploads/{nombre}'

    conteo = {'ok': 0, 'muerta': 0, 'transitoria': 0}
    for res in resultados.values():
        conteo[res[0]] += 1
    print(f"  descargables: {conteo['ok']} · muertas: {conteo['muerta']} · transitorias (se conservan): {conteo['transitoria']}")

    informe = []
    actualizados = ocultados = 0
    for p in productos:
        nuevas, quitadas = [], []
        for img in p.get('images', []):
            if not es_externa(img):
                nuevas.append(img)
                continue
            res = resultados[img]
            if res[0] == 'ok':
                nuevas.append(locales[img])
            elif res[0] == 'transitoria':
                nuevas.append(img)
            else:
                quitadas.append((img, res[1]))
        visible = p.get('active') is not False and p.get('showOnline') is not False
        ocultar = visible and not nuevas
        cambios = {}
        if nuevas != p.get('images', []):
            cambios['images'] = nuevas
        if ocultar:
            cambios['showOnline'] = False
            ocultados += 1
        if cambios:
            actualizados += 1
            if args.apply:
                cambios['updatedAt'] = dt.datetime.now(dt.timezone.utc)
                db.products.update_one({'_id': p['_id']}, {'$set': cambios})
        if ocultar or quitadas:
            informe.append({
                'producto_id': str(p['_id']), 'marca': p.get('brand', ''), 'nombre': p.get('name', ''),
                'accion': 'OCULTADO de la tienda (sin fotos)' if ocultar else 'fotos rotas quitadas',
                'fotos_quitadas': len(quitadas), 'fotos_que_quedan': len(nuevas),
                'motivos': '; '.join(sorted({m for _, m in quitadas})),
            })

    modo = 'APPLY' if args.apply else 'DRY-RUN'
    print(f'[{modo}] productos a actualizar: {actualizados} · ocultados de la tienda por quedar sin foto: {ocultados}')
    os.makedirs(os.path.join(RAIZ, 'logs'), exist_ok=True)
    salida = os.path.join(RAIZ, 'logs', f"imagenes-externas-{dt.datetime.now():%Y%m%d-%H%M%S}-{modo.lower()}.csv")
    with open(salida, 'w', newline='', encoding='utf-8') as f:
        campos = ['producto_id', 'marca', 'nombre', 'accion', 'fotos_quitadas', 'fotos_que_quedan', 'motivos']
        w = csv.DictWriter(f, fieldnames=campos)
        w.writeheader()
        w.writerows(sorted(informe, key=lambda r: (r['accion'], r['marca'], r['nombre'])))
    print(f'informe: {salida}')
    if not args.apply:
        print('Dry-run: nada escrito. Usa --apply.')
    return 0


if __name__ == '__main__':
    sys.exit(main())
