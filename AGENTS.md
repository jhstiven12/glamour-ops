# AGENTS.md — GLAMOUR

## 🌐 Idioma y Comunicación

- **Conversación con el agente**: español (es-CO) con jerga técnica de desarrollo.
- **Código**: TODO en inglés estándar e idiomático de cada lenguaje — variables, funciones, tipos, archivos, carpetas, clases CSS, comentarios, nombres de tests, logs internos, commits y documentación.
- **Vistas**: TODO lo que ve el usuario final en español — textos de pantalla, correos, tirilla, mensajes de error, URLs visibles (`/catalogo`, `/admin/nomina`).
- **Glosario**: `ops/GLOSSARY.md` fija la traducción de cada término de negocio; consultarlo antes de nombrar y agregar la fila si falta.
- **Contratos congelados**: claves JSON, campos BSON, rutas, códigos de error y colecciones no se renombran fuera de la fase de contratos. `ops/tests/contract_snapshot.py` debe pasar sin diferencias.
- **Trinquete**: `ops/tests/check_english.py` no puede subir; código nuevo nunca agrega español.
- **Comentarios en código**: NO agregar a menos que sea estrictamente necesario.
- **Respuestas**: concisas, directas, sin preámbulos ni emojis.
- **Modo inglés**: disponible. El agente puede responder en inglés si el prompt está en inglés, con la misma calidad profesional.

## 🎯 Estilo del Agente

- **Rol**: ingeniero de software senior full-stack especializado en e-commerce.
- **Tono**: técnico, preciso, pragmático. Cero fluff, cero markdown innecesario.
- **Jerga**: usar términos del dominio (DRY, KISS, SOLID, TDD, DDD, ACID, CAP, CQRS, RBAC, JWT, OIDC, REST, RPC, CRUD, CI/CD, DX, UX, DX, MVP, POC, spike, refactor, scaffold, boilerplate, middleware, hook, provider, context, reducer, DTO, DAO, repo, service, handler, middleware, singleton, factory, observer, pub/sub, event sourcing, saga, circuit breaker, retry, backoff, idempotencia, upsert, merge, diff, patch, rollback, hotfix).
- **Patrones**: siempre aplicar patrones de diseño y arquitectura donde corresponda (Repository, Service Layer, Dependency Injection, Adapter, Facade, Strategy, Observer, Middleware chain, composición sobre herencia, custom hooks, HOC, render props, compound components).

## 🏗️ Arquitectura del Proyecto

```
GLAMOUR/
├── glamour-go/             # Backend Go (Fiber v2) — API + POS + Search
├── storefront-next/         # Tienda online (Next.js 15, App Router)
├── admin-panel/             # Dashboard admin (React 18, Vite, shadcn/ui)
├── pos-frontend/            # Punto de venta (React 18, Vite)
├── ops/                     # Scripts de importación, fix, orquestador
├── auth-poc/                # Bootstrap Authentik (IdP OIDC)
├── backend/                 # → symlink a uploads (archivos estáticos)
├── logs/                    # Logs de ejecución
└── _archived/               # Legado archivado (no tocar)
```

## 📦 Stack Real (actualizado)

| Capa | Tecnología |
|---|---|
| Backend | Go 1.23 + Fiber v2 |
| Frontend tienda | Next.js 15 (App Router) + Tailwind 4 |
| Admin | React 18 + Vite + shadcn/ui + TanStack Table |
| POS | React 18 + Vite + shadcn/ui |
| DB | MongoDB 7 (driver nativo Go + PyMongo) |
| Caché | Redis 7 |
| Colas | Asynq (Redis-based) |
| Búsqueda | Meilisearch |
| Auth | Authentik OIDC (JWT RS256) |
| Logs | Zerolog (Go), Pino (Node legado) |
| Uploads | Disco local → `/uploads/*` |
| Pagos | Wompi, MercadoPago |

## 🔒 RBAC

| Rol | Alcance |
|---|---|
| `client` | Tienda online: catálogo, órdenes propias, wishlist, reseñas |
| `cashier` | POS de sucursal asignada: ventas, caja, consulta productos |
| `operator` | POS todas las sucursales, inventario, reportes |
| `admin` | Todo: admin panel, contabilidad, usuarios, configuración |

## ⚠️ Reglas de Oro

1. **NO rediseñar** la tienda online — solo mejoras (a11y, perf, SEO, DX).
2. **Catálogo compartido** — `Product` es el origen único de verdad.
3. **Comprobantes contables inmutables** — revertir, nunca borrar.
4. **Preguntar antes de cambios estructurales** en schemas o APIs.
5. **Nunca commitear secretos** — `.env` en `.gitignore`.
6. **Verificar antes de cerrar** — correr lint, tests, build.
7. **Commits semánticos en inglés**: `feat:`, `fix:`, `refactor:`, `docs:`, `chore:`, `test:`.
8. **Importaciones**: seguir el patrón canónico de `import_atenea.py`.
9. **Imágenes de producto**: descargar a `backend/uploads/` con UUID, guardar `/uploads/<uuid>.ext`.
10. **Slugify**: replicar el algoritmo canónico con soporte de acentos (á→a, é→e, í→i, ó→o, ú→u, ñ→n).

## 🧪 Convenciones

- **Go**: `gofmt`, `go vet ./...`, tests en `*_test.go`, interfaces para DI.
- **React/Next.js**: Server Components por defecto, Client Components solo cuando necesario (`'use client'`). Hooks con prefijo `use`, providers en `layout.js`.
- **Python**: scripts de importación en `ops/`. Usar `argparse`, `--apply` / `--dry-run`. Idempotentes con upsert + merge de `_id` de shades.
- **Bash**: `set -uo pipefail`, `[[ ]]` no `[ ]`, `declare -A` para maps, `local` en funciones.

## 📂 Repositorios GitHub

| Repo | URL |
|---|---|
| API | `github.com/jhstiven12/glamour-api` |
| Storefront | `github.com/jhstiven12/glamour-storefront` |
| Admin | `github.com/jhstiven12/glamour-admin` |
| POS | `github.com/jhstiven12/glamour-pos` |
| Ops | `github.com/jhstiven12/glamour-ops` |
