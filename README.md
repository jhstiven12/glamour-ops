# Glamour Ops

Herramientas operativas de GLAMOUR — scripts de importación de productos, corrección de datos, orquestación de servicios y documentación del sistema.

## Estructura

```
ops/
├── start.sh                     # Orquestador de servicios (start, stop, restart, status, health, logs)
├── CLAUDE.md                    # Documento de arquitectura y directrices del proyecto
├── README.md                    # Este archivo
│
├── import_atenea.py             # Import: ateneaprofesional.com (Shopify) → 228 productos, 417 tonos, 1790 imgs
├── import_elaya.py              # Import: elayabelleza.com (WooCommerce + HTML scraping) → 86 productos, 206 tonos
├── import_anikmakeup.py         # Import: anikmakeup.com (Shopify) → 49 productos, 124 tonos
├── import_clickhair.py          # Import: clickhair.com.co (Shopify) → 34 productos, 57 tonos
├── import_origenbotanico.py     # Import: origenbotanico.com (Shopify) → 21 productos, 23 tonos
├── import_bloomshell.py         # Import: bloomshell.co (WooCommerce Store API) — legado
├── import_samy.py               # Import: samycosmetics.com (VTEX API) — legado
├── import_trendy_full.py        # Import: maquillajetrendyshop.com (Playwright + VTEX) — legado
├── import_vtex_all.py           # Import: maquillajetrendyshop.com (VTEX API) — todos los productos
│
├── fix_shade_colors.py          # Fix: asigna hex reales a tonos desde diccionario ES+EN (150+ colores)
│
└── scripts/
    ├── seed_product_images.js   # mongosh: asigna imágenes Unsplash por categoría
    ├── migrate_legacy_stockmovements.js  # Migración de datos históricos
    ├── bench/                   # Scripts de benchmark
    └── gen-plantilla-cargue.mjs # Generador de plantilla Excel para carga de inventario
```

## Dependencia

```
MongoDB ───────────────────────► Todos los scripts escriben a mongodb://localhost:27017/glamour
```

## Scripts de Importación

Cada script de importación sigue el patrón canónico definido por `import_samy.py`:

1. **Fetch** de productos desde la fuente (Shopify `products.json`, WooCommerce API, HTML scraping con Playwright)
2. **Mapeo** de categorías vía keywords (nombre + tags del producto → categoría GLAMOUR)
3. **Extracción** de tonos (variantes, swatches, opciones de `<select>`)
4. **Descarga** de imágenes con `ThreadPoolExecutor` → `backend/uploads/` → `/uploads/<uuid>.jpg`
5. **Upsert** en MongoDB con merge de `_id` de tonos existentes (preserva referencias de carritos/órdenes)
6. **Reporte** de categorías asignadas y productos sin mapear

### Uso

```bash
# Dry-run (no escribe en DB, no descarga imágenes)
python3 import_atenea.py

# Apply — escribe en DB y descarga imágenes
python3 import_atenea.py --apply

# Apply sin descargar imágenes (mantiene hotlinks existentes)
python3 import_atenea.py --apply --no-images
```

Todos los scripts son **idempotentes**: se pueden re-ejecutar sin duplicar datos.

## Fix de Colores de Tonos

`fix_shade_colors.py` corrige los hex de los tonos en la base de datos:

- **Antes**: todos los 2.036 tonos tenían `#FF8C6B` (coral-rosado uniforme)
- **Ahora**: 65 hex únicos asignados desde un diccionario ES+EN de 150+ colores de maquillaje

```bash
python3 fix_shade_colors.py          # dry-run
python3 fix_shade_colors.py --apply  # aplicar cambios en DB
```

## Orquestador (`start.sh`)

```bash
./start.sh              # Inicia todos los servicios en orden de dependencia
./start.sh stop         # Detiene todo (fuerza kill + libera puertos)
./start.sh restart      # Reinicio robusto: kill → verify ports free → start
./start.sh status       # Estado de cada servicio + URLs + repos GitHub
./start.sh health       # Health check rápido de todos los endpoints
./start.sh logs         # Logs en tiempo real (tail -f)
./start.sh creds        # Credenciales de prueba por rol
```

El orquestador levanta en orden:
```
MongoDB → Redis → Meilisearch → Backend API + POS → Storefront → Admin Panel → POS Frontend
```

## Stack Operativo

| Script | Lenguaje | DB Driver | Fuente de datos |
|---|---|---|---|
| `import_atenea.py` | Python 3 | PyMongo | Shopify `products.json` |
| `import_elaya.py` | Python 3 | PyMongo | WooCommerce HTML scraping |
| `import_anikmakeup.py` | Python 3 | PyMongo | Shopify `products.json` |
| `import_clickhair.py` | Python 3 | PyMongo | Shopify `products.json` |
| `import_origenbotanico.py` | Python 3 | PyMongo | Shopify `products.json` |
| `import_bloomshell.py` | Python 3 | PyMongo | WooCommerce Store API |
| `import_samy.py` | Python 3 | PyMongo | VTEX Catalog API |
| `import_trendy_full.py` | Python 3 | PyMongo + Playwright | VTEX scraping |
| `import_vtex_all.py` | Python 3 | PyMongo | VTEX Catalog API |
| `fix_shade_colors.py` | Python 3 | PyMongo | MongoDB (lectura/escritura) |
| `start.sh` | Bash 4 | — | systemd + process |
