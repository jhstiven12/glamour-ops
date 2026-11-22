# GLAMOUR — Proyecto Full Stack

## 🏢 Descripción del Negocio

GLAMOUR es una tienda de belleza y lifestyle con **dos sucursales físicas** y tienda online. Vende maquillaje, accesorios, perfumería, kits, skin care y cuidado capilar. Opera en el mercado colombiano con pagos vía Wompi y MercadoPago.

## 🏗️ Arquitectura — Monolito Backend + Micro-frontends

```
GLAMOUR/
├── glamour-go/             # Backend Go (Fiber v2) monolítico
│   ├── cmd/api/            # Entrypoint API principal ( :6010 )
│   ├── cmd/pos/            # Entrypoint POS backend ( :6001 )
│   ├── cmd/reindex/        # Reindex Meilisearch
│   ├── cmd/seed-data/      # Siembra datos iniciales
│   ├── internal/
│   │   ├── domain/         # Entidades — Product, Order, User, Sale...
│   │   ├── service/        # Lógica de negocio
│   │   ├── handler/api/    # Handlers HTTP API pública
│   │   ├── handler/pos/    # Handlers HTTP POS backend
│   │   ├── repository/     # Acceso a datos MongoDB
│   │   ├── middleware/     # Auth OIDC + RBAC
│   │   ├── search/         # Cliente Meilisearch
│   │   └── worker/         # Tareas asíncronas Asynq
│   └── pkg/                # Utilidades compartidas
│
├── storefront-next/         # Tienda online (Next.js 15)
├── admin-panel/             # Dashboard admin (React 18 + Vite)
├── pos-frontend/            # Punto de venta (React 18 + Vite)
├── print-agent/             # Agente de impresión local (Go, servicio Windows)
├── ops/                     # Scripts de importación, fix, orquestador
├── auth-poc/                # Bootstrap Authentik (IdP OIDC)
├── backend/                 # → symlink a uploads (archivos estáticos)
├── logs/                    # Logs de ejecución
└── _archived/               # Legado archivado (no tocar)
```

## 📦 Stack Real

| Capa | Tecnología |
|---|---|
| Backend | Go 1.23 + Fiber v2 (monolito: API + POS + search) |
| Storefront | Next.js 15 (App Router) + Tailwind 4 |
| Admin | React 18 + Vite + shadcn/ui + TanStack Table + TanStack Query |
| POS | React 18 + Vite + shadcn/ui + TanStack Query |
| DB | MongoDB 7 (driver nativo Go + PyMongo para scripts) |
| Caché | Redis 7 |
| Colas | Asynq (Redis-based) — emails, tareas de inventario |
| Búsqueda | Meilisearch — full-text, facetas, typo-tolerant |
| Auth | Authentik OIDC (JWT RS256) + PIN para cajeros |
| Logs | Zerolog (Go) → OTLP → Vector → OpenSearch |
| Observabilidad | Vector + OpenSearch Dashboards (:5601) + Prometheus — ver `ops/observability/` |
| Uploads | Disco local → servidos como `/uploads/*` |
| Pagos | Wompi (principal), MercadoPago |
| CI/CD | GitHub repos — build manual con `go build` / `npx vite build` |

## 🔗 Flujo de Datos

```
 Tienda online ──► glamour-api :6010 ──► MongoDB ──► Meilisearch
 Admin panel  ──► glamour-api :6010 ──► MongoDB ──► Redis
 POS frontend  ──► glamour-pos :6001 ──► glamour-api :6010 ──► MongoDB
 Authentik     ──► OIDC JWT ──► middleware validate ──► RBAC check
```

## 🔒 RBAC

| Rol | Alcance |
|---|---|
| `client` | Tienda online: catálogo, órdenes propias, wishlist, reseñas |
| `cashier` | POS de su sucursal: ventas y consulta de productos; el resto (caja, descuentos, cartera, anular…) según los permisos que se le marquen en POS → Cajeros |
| `operator` | Encargado de UNA sucursal (la asignada): ve su stock, sus pedidos y sus ventas/reportes POS; ajusta stock y cambia el estado de pedidos de su sucursal. Puede PEDIR que se active un producto desactivado; solo se activa si un admin acepta la solicitud. En reportes, ventas POS y turnos de caja solo consulta los últimos 7 días (hoy y los 6 anteriores); lo anterior es del admin. Sin sucursal asignada no entra. No ve contabilidad, nómina, usuarios ni configuración |
| `admin` | Todo: admin panel, contabilidad, usuarios, configuración |

## 🌐 Idioma

- **Conversación con el agente**: español (es-CO) con jerga técnica de desarrollo.
- **Código**: TODO en inglés estándar e idiomático de cada lenguaje — variables, funciones, tipos, archivos, carpetas, clases CSS, comentarios, nombres de tests, logs internos, commits y documentación.
- **Vistas**: TODO lo que ve el usuario final en español — textos de pantalla, correos, tirilla, mensajes de error, URLs visibles (`/catalogo`, `/admin/nomina`).
- **Glosario**: `ops/GLOSSARY.md` fija la traducción de cada término de negocio; consultarlo antes de nombrar y agregar la fila si falta.
- **Contratos congelados**: claves JSON, campos BSON, rutas, códigos de error y colecciones no se renombran fuera de la fase de contratos. `ops/tests/contract_snapshot.py` debe pasar sin diferencias.
- **Trinquete**: `ops/tests/check_english.py` no puede subir; código nuevo nunca agrega español.

## ⚠️ Reglas de Oro

1. **NO rediseñar** la tienda online — solo mejoras (a11y, perf, SEO, DX).
2. **Catálogo compartido** — `Product` es el origen único de verdad para tienda, admin y POS.
3. **Comprobantes contables inmutables** — revertir, nunca borrar.
4. **Preguntar antes de cambios estructurales** en schemas Go o APIs.
5. **Nunca commitear secretos** — `.env` en `.gitignore` de cada repo.
6. **Verificar antes de cerrar** — `go vet`, `npm run lint`, build.
7. **Commits semánticos en inglés**: `feat:`, `fix:`, `refactor:`, `docs:`, `chore:`, `test:`.
8. **Imágenes de producto**: descargar a `backend/uploads/` con UUID, guardar `/uploads/<uuid>.ext`.
9. **Slugify**: replicar el algoritmo canónico de `glamour-go/pkg/slug/slug.go` (á→a, é→e, í→i, ó→o, ú→u, ñ→n).
10. **Shades**: siempre generar `_id: ObjectId()` por tono (el frontend lo requiere) y preservar en upserts.

## 🧪 Convenciones

- **Go**: `gofmt`, `go vet ./...`, tests en `*_test.go`, interfaces para DI, repository pattern.
- **React/Next.js**: Server Components por defecto, `'use client'` solo cuando necesario. Hooks con prefijo `use`. Tailwind para estilos. Estados con `useReducer` + Context.
- **Python**: scripts en `ops/`. `argparse` con `--apply` / `--dry-run`. Idempotentes con upsert + merge de `_id` de shades. Conexión PyMongo directa a MongoDB.
- **Bash**: `set -uo pipefail`, `[[ ]]` no `[ ]`, `declare -A` para maps asociativos, `local` en funciones.

## 📂 Repositorios GitHub

| Repo | Componente | URL |
|---|---|---|
| `glamour-api` | Backend Go | `github.com/jhstiven12/glamour-api` |
| `glamour-storefront` | Tienda Next.js | `github.com/jhstiven12/glamour-storefront` |
| `glamour-admin` | Admin React | `github.com/jhstiven12/glamour-admin` |
| `glamour-pos` | POS React | `github.com/jhstiven12/glamour-pos` |
| `glamour-ops` | Scripts + docs | `github.com/jhstiven12/glamour-ops` |
| `glamour-print-agent` | Agente de impresión | `github.com/jhstiven12/glamour-print-agent` |

## 📡 Servicios en Desarrollo Local

| Servicio | Puerto | Comando |
|---|---|---|
| MongoDB | 27017 | `sudo systemctl start mongod` |
| Redis | 6379 | `sudo systemctl start redis` |
| Meilisearch | 7700 | `docker start glamour-meili` |
| API | 6010 | `go run ./cmd/api` |
| POS Backend | 6001 | `go run ./cmd/pos` |
| Storefront | 3000 | `npx next dev` |
| Admin | 3001 | `npx vite --port 3001` |
| POS Frontend | 3002 | `npx vite --port 3002` |
| Print Agent | 9123 | `go run ./cmd/agent -archivo /tmp/pa` (solo 127.0.0.1) |
| Authentik | 9000 | `docker compose up` |

## 🔧 Comandos Frecuentes

```bash
# Orquestador (desde ops/)
./start.sh          # Iniciar todo
./start.sh status   # Estado de servicios
./start.sh restart  # Reiniciar

# Reindexar búsqueda (desde glamour-go/)
go run ./cmd/reindex

# Importar productos (desde ops/)
python3 import_marca.py --apply

# Corregir colores de tonos (desde ops/)
python3 fix_shade_colors.py --apply

# Sembrar datos iniciales (desde glamour-go/)
go run ./cmd/seed-data
```

## 🚀 Producción

Despliegue en cualquier servidor Ubuntu 22.04/24.04 (x86_64 o arm64; Oracle, AWS, Google Cloud, Azure, DigitalOcean, Hetzner…): `ops/produccion/instalar.sh`. Guía y traspaso para el agente instalador en `ops/produccion/DESPLIEGUE_PRODUCCION.md`. En producción nunca se corre `seed-data` ni datos de demo.

