<div align="center">

# 🔧 GLAMOUR Ops

**Operations tooling — import, data fixes and orchestration**

[![Python](https://img.shields.io/badge/Python-3.12-3776AB?style=for-the-badge&logo=python&logoColor=white)](https://python.org)
[![MongoDB](https://img.shields.io/badge/MongoDB-7-47A248?style=for-the-badge&logo=mongodb&logoColor=white)](https://mongodb.com)
[![Bash](https://img.shields.io/badge/Bash-5-4EAA25?style=for-the-badge&logo=gnubash&logoColor=white)](https://gnu.org/software/bash)
[![Shopify](https://img.shields.io/badge/Shopify-API-7AB55C?style=for-the-badge&logo=shopify&logoColor=white)](#)
[![WooCommerce](https://img.shields.io/badge/WooCommerce-Scraping-96588A?style=for-the-badge&logo=woo&logoColor=white)](#)

</div>

---

## 🗂️ Structure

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

## 📦 Operations Stack

| 🐍 Script | 📡 Source | 🔌 DB driver |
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

## 🔗 Dependency

```
┌───────────────────────────────────────────────┐
│  MongoDB :27017/glamour                       │
│  → Todos los scripts leen/escriben productos  │
└───────────────────────────────────────────────┘
```

---

## 🛒 Import Scripts — Canonical Pattern

Every script follows the same flow (defined by `import_samy.py`):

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

### 🔑 Features

| ✅ Feature | 📝 Detail |
|---|---|
| **Idempotent** | Safe re-run: upsert by `productCode`, merge of shade `_id`s |
| **Dry-run** | `python3 import_x.py` → shows a summary without writing |
| **Real shades** | Extracts Shopify variants, WooCommerce swatches, HTML `<select>` |
| **Categorization** | ES+EN keyword mapping with word boundaries to avoid false positives |
| **Local images** | Downloads with `ThreadPoolExecutor(8)`, UUID filenames, `/uploads/` paths |
| **Fallback** | Hotlink if the download fails; default category if there is no keyword match |

### 🚀 Usage

```bash
# Dry-run — previsualiza sin modificar nada
python3 import_atenea.py

# Apply — importa productos + descarga imágenes
python3 import_atenea.py --apply

# Apply sin imágenes — solo metadatos, mantiene hotlinks
python3 import_atenea.py --apply --no-images
```

---

## 🎨 Shade Color Fix

**Problem**: the catalog's 2,036 shades all had the same `#FF8C6B` (coral pink).  
**Solution**: ES+EN dictionary of 150+ makeup colors + fallback by category.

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

## 🎛️ Orchestrator (`start.sh`)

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

### Native start

From the project root: `./ops/native.sh start`.
It requires Go, Node/npm, curl, setsid, ss, MongoDB with a replica set, mongosh,
Redis (`redis-cli`/`redis-server`) or Valkey (`valkey-cli`/`valkey-server`); Meilisearch needs a reachable service or its local binary.
Authentik must be available at the URLs configured in `glamour-go/.env`.
The frontends' npm dependencies install themselves (`npm ci`) if they are missing or if
`package-lock.json` changed; `NATIVE_NPM_INSTALL=0` disables it.

Native mode uses ports 6010, 6001, 3000–3002 and 3101–3102.
If the Docker stack holds those ports, run `./ops/start.sh stop` first
to switch modes. The launcher does not stop foreign processes automatically.
Admin and POS use direct proxies to the backends through `GLAMOUR_NATIVE=1`.
Before starting the application, the launcher syncs the whole catalog from MongoDB
into Meilisearch and waits for its confirmation to avoid incomplete searches.
Startup checks HTTP and exits with an error if a service fails;
the logs stay in `logs/native/`. `./ops/native.sh stop` stops the processes
that were started, even if the previous startup was left incomplete.
api and pos rebuild and restart by themselves when changes are saved in `glamour-go`
(it waits for burst saves to finish and confirms `/health`); if it does not compile
the previous version keeps running. `GO_RECARGA=0` goes back to `go run`. The logs rotate when
they exceed `NATIVE_LOG_MAX_MB` (20 by default) and PIDs are validated against the
process start time so foreign processes are not mistaken for ours after a reboot.

Launcher validation: `python3 -m unittest discover -s ops/tests -p test_native.py`.

### Startup order

```
MongoDB nativo → Redis → Meilisearch → mock Mercado Pago → API + POS → Storefront → Admin → POS Frontend
```

---

## 📊 Imported Brands

| 🏷 Brand | 📦 Products | 🎨 Shades | 🖼 Images |
|---|---|---|---|
| **Atenea Profesional** | 228 | 417 | 1,790 |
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

## Production

Installation on any Ubuntu 22.04/24.04 server (x86_64 or arm64, any provider) with `produccion/install.sh`; the full guide is in [`produccion/DESPLIEGUE_PRODUCCION.md`](produccion/DESPLIEGUE_PRODUCCION.md).
