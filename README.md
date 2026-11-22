<div align="center">

# 🔧 GLAMOUR Ops

**Herramientas operativas — importación, corrección de datos y orquestación**

[![Python](https://img.shields.io/badge/Python-3.12-3776AB?style=for-the-badge&logo=python&logoColor=white)](https://python.org)
[![MongoDB](https://img.shields.io/badge/MongoDB-7-47A248?style=for-the-badge&logo=mongodb&logoColor=white)](https://mongodb.com)
[![Bash](https://img.shields.io/badge/Bash-5-4EAA25?style=for-the-badge&logo=gnubash&logoColor=white)](https://gnu.org/software/bash)
[![Shopify](https://img.shields.io/badge/Shopify-API-7AB55C?style=for-the-badge&logo=shopify&logoColor=white)](#)
[![WooCommerce](https://img.shields.io/badge/WooCommerce-Scraping-96588A?style=for-the-badge&logo=woo&logoColor=white)](#)

</div>

---

## 🗂️ Estructura

```
ops/
├── 📜 start.sh                     # Orquestador Docker + Mongo nativo
├── 📜 native.sh                    # Arranque completo sin Docker
├── 📘 CLAUDE.md                    # Documento de arquitectura del sistema
├── 📘 README.md                    # Este archivo
│
├── 🛒 Scripts de Importación
│   ├── import_atenea.py            # Atenea Profesional    → 228 prod · 417 tonos · 1790 imgs
│   ├── import_elaya.py             # Elaya                 →  86 prod · 206 tonos ·  325 imgs
│   ├── import_anikmakeup.py        # Anik Makeup           →  49 prod · 124 tonos ·  341 imgs
│   ├── import_clickhair.py         # Click Hair            →  34 prod ·  57 tonos ·  170 imgs
│   ├── import_origenbotanico.py    # Origen Botánico       →  21 prod ·  23 tonos ·   85 imgs
│   ├── import_bloomshell.py        # Bloomshell (legado)   → WooCommerce Store API
│   ├── import_samy.py              # Samy Cosmetics        → VTEX Catalog API
│   ├── import_trendy_full.py       # Trendy Shop           → Playwright + VTEX
│   └── import_vtex_all.py          # Trendy Shop           → VTEX API (todos)
│
├── 🎨 fix_shade_colors.py          # Corrección de hex de tonos (150+ colores ES+EN)
│
└── 📂 scripts/
    ├── seed_product_images.js      # mongosh: imágenes Unsplash por categoría
    ├── migrate_legacy_stock_movements.js
    ├── gen-inventory-load-template.mjs # Plantilla Excel para carga de inventario
    └── bench/                      # Scripts de benchmark
```

## 📦 Stack Operativo

| 🐍 Script | 📡 Fuente | 🔌 Driver DB |
|---|---|---|
| `import_atenea.py` | Shopify `products.json` | PyMongo |
| `import_elaya.py` | WooCommerce + HTML scraping | PyMongo |
| `import_anikmakeup.py` | Shopify `products.json` | PyMongo |
| `import_clickhair.py` | Shopify `products.json` | PyMongo |
| `import_origenbotanico.py` | Shopify `products.json` | PyMongo |
| `import_bloomshell.py` | WooCommerce Store API | PyMongo |
| `import_samy.py` | VTEX Catalog API | PyMongo |
| `import_trendy_full.py` | Playwright + VTEX scraping | PyMongo |
| `import_vtex_all.py` | VTEX Catalog API | PyMongo |
| `fix_shade_colors.py` | MongoDB (read/write) | PyMongo |
| `start.sh` | systemd + process mgmt | — |

## 🔗 Dependencia

```
┌───────────────────────────────────────────────┐
│  MongoDB :27017/glamour                       │
│  → Todos los scripts leen/escriben productos  │
└───────────────────────────────────────────────┘
```

---

## 🛒 Scripts de Importación — Patrón Canónico

Cada script sigue el mismo flujo (definido por `import_samy.py`):

```
┌──────────┐    ┌──────────┐    ┌──────────┐    ┌──────────┐    ┌──────────┐
│ 1.FETCH  │───▶│2.EXTRACT │───▶│ 3.MAP    │───▶│4.DOWNLOAD│───▶│ 5.UPSERT │
│          │    │          │    │          │    │          │    │          │
│ Shopify  │    │ Nombre   │    │ Categoría│    │ Imágenes │    │ MongoDB  │
│ WC API   │    │ Precio   │    │ keywords │    │ → uploads│    │ upsert   │
│ VTEX API │    │ Tonos    │    │ Marca    │    │ Thread   │    │ merge id │
│ HTML     │    │ Descr.   │    │ Slug     │    │ Pool     │    │ shades   │
└──────────┘    └──────────┘    └──────────┘    └──────────┘    └──────────┘
```

### 🔑 Características

| ✅ Feature | 📝 Detalle |
|---|---|
| **Idempotente** | Re-ejecución segura: upsert por `productCode`, merge de `_id` de tonos |
| **Dry-run** | `python3 import_x.py` → muestra resumen sin escribir |
| **Tonos reales** | Extrae variantes de Shopify, swatches de WooCommerce, `<select>` de HTML |
| **Categorización** | Keyword mapping ES+EN con word-boundary para evitar falsos positivos |
| **Imágenes locales** | Descarga con `ThreadPoolExecutor(8)`, UUID filenames, `/uploads/` paths |
| **Fallback** | Hotlink si falla la descarga; categoría por defecto si no hay keyword match |

### 🚀 Uso

```bash
# Dry-run — previsualiza sin modificar nada
python3 import_atenea.py

# Apply — importa productos + descarga imágenes
python3 import_atenea.py --apply

# Apply sin imágenes — solo metadatos, mantiene hotlinks
python3 import_atenea.py --apply --no-images
```

---

## 🎨 Fix de Colores de Tonos

**Problema**: los 2.036 tonos del catálogo tenían `#FF8C6B` uniforme (coral-rosado).  
**Solución**: diccionario ES+EN de 150+ colores de maquillaje + fallback por categoría.

```
┌─────────────────────────────────────────────────────────────┐
│  ANTES:  2.036 tonos → 1 solo hex (#FF8C6B)               │
│  AHORA:  2.036 tonos → 65 hex únicos                       │
│                                                             │
│  Ejemplos:                                                  │
│    "BROWN"       → #6B4423   "Beige"     → #E8C9A8        │
│    "BURGUNDY"    → #6B1F2B   "Espresso"  → #5C3A21        │
│    "Porcelana"   → #F5E6D3   "Rosado"    → #E91E63        │
│    "Amarillo"    → #F5C518   "Morado"    → #7B3F97        │
└─────────────────────────────────────────────────────────────┘
```

```bash
python3 fix_shade_colors.py          # dry-run
python3 fix_shade_colors.py --apply  # aplicar cambios
```

---

## 🎛️ Orquestador (`start.sh`)

```bash
./start.sh              # ▶ Inicia todos los servicios
./native.sh start       # ▶ Inicia toda la aplicación sin Docker
./native.sh status      # 📊 Estado, pid, puerto y salud HTTP de cada servicio
./native.sh logs pos    # 📜 Sigue el log de un servicio
./native.sh help        # ❓ Comandos y variables
./native.sh creds       # 🔑 Credenciales de prueba por rol
./native.sh stop-infra  # ⏹ Detiene MongoDB, Redis y Meilisearch
./start.sh stop         # ⏹ Detiene todo (kill + libera puertos)
./start.sh restart      # 🔄 Reinicio robusto (verify ports free)
./start.sh status       # 📊 Estado + URLs + repos GitHub
./start.sh health       # 🩺 Health check de todos los endpoints
./start.sh logs         # 📜 Logs en tiempo real
./start.sh creds        # 🔑 Credenciales de prueba por rol
```

### Inicio nativo

Desde la raíz del proyecto: `./ops/native.sh start`.
Requiere Go, Node/npm, curl, setsid, ss, MongoDB con replica set, mongosh,
Redis (`redis-cli`/`redis-server`) o Valkey (`valkey-cli`/`valkey-server`); Meilisearch necesita un servicio accesible o su binario local.
Authentik debe estar disponible en las URLs configuradas en `glamour-go/.env`.
Las dependencias npm de los frontends se instalan solas (`npm ci`) si faltan o si
cambió el `package-lock.json`; `NATIVE_NPM_INSTALL=0` lo desactiva.

El modo nativo usa los puertos 6010, 6001, 3000–3002 y 3101–3102.
Si el stack Docker ocupa esos puertos, ejecuta `./ops/start.sh stop` antes
para cambiar de modo. El lanzador no detiene procesos ajenos automáticamente.
Admin y POS usan proxies directos a los backends mediante `GLAMOUR_NATIVE=1`.
Antes de iniciar la aplicación, el lanzador sincroniza todo el catálogo desde MongoDB
hacia Meilisearch y espera su confirmación para evitar búsquedas incompletas.
El arranque verifica HTTP y termina con error si un servicio falla;
los logs quedan en `logs/native/`. `./ops/native.sh stop` detiene los procesos
iniciados, incluso si el arranque anterior quedó incompleto.
api y pos se recompilan y reinician solos al guardar cambios en `glamour-go`
(espera a que terminen los guardados en ráfaga y confirma `/health`); si no compila
sigue la versión anterior. `GO_RECARGA=0` vuelve a `go run`. Los logs rotan al
superar `NATIVE_LOG_MAX_MB` (20 por defecto) y los PID se validan contra el
instante de arranque del proceso para no confundir procesos ajenos tras reiniciar.

Validación del lanzador: `python3 -m unittest discover -s ops/tests -p test_native.py`.

### Orden de inicio

```
MongoDB nativo → Redis → Meilisearch → mock Mercado Pago → API + POS → Storefront → Admin → POS Frontend
```

---

## 📊 Marcas Importadas

| 🏷 Marca | 📦 Productos | 🎨 Tonos | 🖼 Imágenes |
|---|---|---|---|
| **Atenea Profesional** | 228 | 417 | 1.790 |
| **Elaya** | 86 | 206 | 325 |
| **Anik Makeup** | 49 | 124 | 341 |
| **Click Hair** | 34 | 57 | 170 |
| **Origen Botánico** | 21 | 23 | 85 |
| **Bloomshell** | ~100 | ~587 | hotlink |
| **Trendy** | ~335 | ~455 | hotlink |
| **Samy** | 8 | 28 | hotlink |

---

<div align="center">

**[⚙️ API](https://github.com/jhstiven12/glamour-api) · [🏠 Storefront](https://github.com/jhstiven12/glamour-storefront) · [📊 Admin](https://github.com/jhstiven12/glamour-admin) · [🖥️ POS](https://github.com/jhstiven12/glamour-pos)**

</div>

## Producción

Instalación en cualquier servidor Ubuntu 22.04/24.04 (x86_64 o arm64, cualquier proveedor) con `produccion/install.sh`; la guía completa está en [`produccion/DESPLIEGUE_PRODUCCION.md`](produccion/DESPLIEGUE_PRODUCCION.md).
