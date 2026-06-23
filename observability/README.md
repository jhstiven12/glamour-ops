# Observability — quick reference

Stack de observabilidad local: **Loki** para logs (push-based, etiquetado
por Loki labels) + **Grafana** para dashboards. El backend Go y el
cliente Next.js envían sus logs vía la Push API de Loki. Un
`transaction_id` UUID v4 generado en el cliente viaja en el header
`X-Request-Id` y se loguea en cada capa, permitiendo reconstruir una
sesión completa con un solo ID.

> **Por qué Loki y no OpenObserve (Fase 0)**: OpenObserve v0.90.3 (y
> v0.80.3, latest=0.91-rc3) tenían un bug de persistencia en este
> entorno: el ingester aceptaba los writes con 200/successful pero el
> querier no encontraba los archivos parquet (`get file list files: 0`,
> `doc_num: 0` incluso tras `finish persist file: records: 1`).
> Migramos a Loki 3.5, que indexa correctamente y Grafana provee la UI
> de queries. El cliente Go cambió a la Push API de Loki
> (`/loki/api/v1/push` con NDJSON `{streams: [{stream, values}]}`). El
> handler y middleware son backend-agnósticos (dependen de la
> interface `Sink`).

## Acceso local

| Recurso | URL | Auth |
|---|---|---|
| **Grafana** (UI de logs) | `http://localhost:3050` | `admin` / `glamour` |
| **Loki** (API HTTP) | `http://localhost:3100` | sin auth (dev) |
| **Loki ready check** | `http://localhost:3100/ready` | — |
| **Loki metrics** | `http://localhost:3100/metrics` | — |

El datasource Loki se provisiona automáticamente en Grafana vía el
archivo `deploy/grafana/provisioning/datasources/datasource.yaml` —
no requiere login ni config manual. Los dashboards también se
auto-importan desde `deploy/grafana/dashboards/`. Las 5 alertas
base se provisionan vía `deploy/grafana/provisioning/alerting/rules.yaml`.

## Dashboards incluidos

| Dashboard | UID | Propósito |
|---|---|---|
| **Glamour — Errors & Latency** | `glamour-errors` | p95/p99 por route, rate por status, errors/min, drill-down a logs |
| **Glamour — Conversion Funnel** | `glamour-funnel` | Funnel completo, conversion rate, cart abandonment, revenue, top productos |
| **Glamour — Requests & Status Codes** | `glamour-requests` | Total RPS, 4xx/5xx rate, error ratio, requests por status class, top 20 rutas, p50/p95/p99 latency por servicio |
| **Glamour — Services Overview** | `glamour-services` | Throughput, latencia, errores y bytes por servicio. Distribución por env y release |
| **Glamour — Business KPIs** | `glamour-business` | Funnel completo, view→cart→checkout→paid conversion rates, payment events, top sources/UTMs |
| **Glamour — Loki Sink Health** | `glamour-sink` | Aperturas/cierres del circuit breaker, scheduled flush failures, sink events timeline |
| **Glamour — PII Redaction Audit** | `glamour-pii` | Conteo de redactions por kind (email/card/key), top routes, audit log no-PII |

## Alertas incluidas

| Alerta | Severidad | Cuándo dispara |
|---|---|---|
| `high-error-rate` | critical | >5 errors/min del API por 5 min |
| `api-latency-high` | warning | p95 >1.5s por 5 min |
| `pos-api-5xx` | critical | >2 errors/min del POS backend por 5 min (bloquea ventas) |
| `auth-failures-spike` | warning | >30 401/403/min del API/POS por 5 min (bad OIDC config o credential stuffing) |
| `slow-route` | warning | Top-5 rutas con p99 >3s por 10 min |
| `payment-failed-spike` | critical | >5 payment_failed/min por 2 min |
| `order-drop` | critical | payment_completed <50% del baseline 4h por 30 min |
| `cart-abandonment-high` | warning | >80% abandonment por 1h |
| `loki-sink-down` | critical | ≥2 "loki: circuit opened" en 5 min — el sink está perdiendo logs |
| `pii-card-redaction-spike` | critical | Cualquier redaction de tarjeta en 1h — alguien está logueando PANs |
| `pii-redaction-burst` | warning | >200 redactions/min por 5 min — probable test o script con PII |

Las alertas van al contact point `devnull` (no-op). En prod, configurar
Slack/PagerDuty/email vía Grafana UI → Alerting → Contact points.

## RUNBOOK

Ver `glamour-go/deploy/grafana/RUNBOOK.md` para troubleshooting
operacional (logs que no aparecen, alertas que no disparan, cómo
agregar nuevos eventos, rotación de TELEMETRY_SALT, sizing, backup
del volumen, migración a producción).

## Comandos rápidos

```bash
# Arrancar (si no está corriendo)
cd glamour-go && docker compose up -d loki grafana

# Parar (conserva datos)
cd glamour-go && docker compose stop loki grafana

# Eliminar container + volumen (BORRA LOGS)
cd glamour-go && docker compose down -v loki grafana

# Ver logs del container
docker logs -f glamour-loki
docker logs -f glamour-grafana

# Estado
docker ps --filter name=glamour-loki --filter name=glamour-grafana
```

## Comandos `ops/start.sh`

`ops/start.sh` integra Loki y Grafana como pasos del orquestador
(paso 0 y 1 de 7), con healthchecks en `/ready` y `/api/health`
respectivamente. Los puertos se exponen en `PORTS=("loki=3100"
"grafana=3050")`.

## Modelo de labels de Loki

Loki indexa por **labels** (low-cardinality, agrupados en streams) y
almacena las **líneas** (high-cardinality, parseadas con `| json` en
LogQL). El cliente Go separa así:

**Labels (Loki streams):**
- `service` — `glamour-api`, `storefront-next`, `admin-panel`, `pos-frontend`
- `level` — `debug`, `info`, `warn`, `error`
- `method` — HTTP verb
- `status` — HTTP status code
- `env` — `development`, `staging`, `production`
- `release` — git SHA corto

**Line content (JSON, parsed con `| json`):**
- `_timestamp` (Unix s)
- `transaction_id` (correlation key)
- `session_id`
- `user_id_hash` (sha256 con `TELEMETRY_SALT`; user_id raw nunca se loguea)
- `route`, `url`
- `duration_ms`
- `message`, `error_name`, `error_stack`
- `ip`

**Regla:** NUNCA añadir `transaction_id`, `user_id_hash`, `route` o
`session_id` como labels. Son únicos por request y explotarían la
cardinalidad. Si necesitas filtrar por transaction_id: usa
`{service="glamour-api"} | json | transaction_id="abc-123"`.

## Consultas LogQL útiles (curl)

```bash
# 1. Buscar todos los logs de un transaction_id específico
curl -sS -G "http://localhost:3100/loki/api/v1/query_range" \
  --data-urlencode 'query={service="glamour-api"} | json | transaction_id="abc-123"' \
  --data-urlencode "start=$(date -d '1 hour ago' +%s)000000000" \
  --data-urlencode "end=$(date +%s)000000000"

# 2. Top errores del último día por mensaje
curl -sS -G "http://localhost:3100/loki/api/v1/query_range" \
  --data-urlencode 'query={service=~".+"} | json | level="error" | line_format "{{.message}}" | unwrap _timestamp [24h]'

# 3. Latencia p95 por endpoint (backend Go)
curl -sS -G "http://localhost:3100/loki/api/v1/query_range" \
  --data-urlencode 'query={service="glamour-api"} | json | duration_ms>0 | unwrap duration_ms' \
  --data-urlencode "start=$(date -d '1 hour ago' +%s)000000000"

# 4. Sesión completa de un usuario (todos los logs de un session_id)
curl -sS -G "http://localhost:3100/loki/api/v1/query_range" \
  --data-urlencode 'query={service=~".+"} | json | session_id="5b8e1f7d-..."'

# 5. Conteo por minuto por nivel (gráfico de barras en Grafana)
curl -sS -G "http://localhost:3100/loki/api/v1/query_range" \
  --data-urlencode 'query=sum by (level) (count_over_time({service="glamour-api"}[1m]))'
```

## Esquema de un log entry (Grafana Explore)

```json
{
  "_timestamp": 1782103700,
  "service": "glamour-api",
  "level": "info",
  "method": "GET",
  "status": 200,
  "duration_ms": 12,
  "route": "/api/v1/products",
  "url": "/api/v1/products?limit=1",
  "transaction_id": "b66f952d-c4c9-42ca-a7f9-78bf3c40972a",
  "user_id_hash": "69778fdbe8a9003ced7ed36a48e6d3a52f0a0698f...",
  "ip": "127.0.0.1",
  "env": "development",
  "release": "dev",
  "message": "request.completed"
}
```

## Logging en scripts Python (ops/import_*.py)

Los scripts de `ops/` adoptan un logger JSON canónico (`ops/logger.py`)
que mirror el contrato del backend Go:

- **Niveles**: `debug`, `info`, `warn`, `error`.
- **Timestamp**: ISO 8601 con milisegundos en UTC (`_timestamp`).
- **PII redactada por defecto**: emails, tarjetas, y keys sensibles
  (password/token/cookie/secret/api_key/etc.) — mismo regex que el
  backend, mismo flag de "defense in depth".
- **Pretty en TTY** (con colores ANSI por nivel), **JSON line en pipe**
  (capturable por `start.sh logs ops` o cualquier collector).
- **`run_id`** UUID v4 corto en cada entry para correlacionar una
  ejecución completa del script.
- **`shim de print`**: cualquier `print()` existente se enruta al
  logger sin tocar el código (`install_print_shim(log)`). Los scripts
  pueden ir migrando `print` → `log.info`/`log.warn` gradualmente.

Uso canónico:

```python
import sys, os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from logger import setup_logger, install_print_shim

log = setup_logger("ops.import.atenea", brand="atenea-profesional", run_id=True)
install_print_shim(log)

log.info("import.start", products=120, source="ateneaprofesional.com")
log.warn("rate.limited", retry_in_ms=250)
log.error("import.product_failed", err=e, slug=slug)
```

Salida (pipe / TTY-redirigido):

```json
{"_timestamp":"2026-06-22T23:09:13.006Z","level":"info","service":"ops.import.atenea","message":"import.start","brand":"atenea-profesional","run_id":"c53dbe4f","script":"import_atenea.py","products":120,"source":"ateneaprofesional.com"}
```

Para forzar JSON en TTY: `LOG_FORCE_JSON=1 python3 import_*.py`. Para
bajar el nivel: `LOG_LEVEL=DEBUG python3 import_*.py`.

## Política de PII (defense in depth)

**Cliente** (futuro, Fase 2 en `storefront-next/src/lib/logger.js`):
- Keys con regex `password|token|authorization|cookie|secret|api[-_]?key` → dropeadas antes de enviar
- Values con regex de email → `[REDACTED]`
- Values con regex de tarjeta (13-19 dígitos, 4-4-4-4 o 4-6-5) → `[REDACTED]`
- `user_id` raw → se envía al server; el server es quien hashea con `TELEMETRY_SALT`

**Server** (`internal/handler/api/logs.go` + `pkg/observability/pii.go`):
- Aplica los mismos regex de PII sobre el payload recibido (defense in depth)
- `user_id` raw → reemplazado por `user_id_hash = sha256(user_id + ":" + TELEMETRY_SALT)` antes de ingestar a Loki
- El `TELEMETRY_SALT` nunca sale del backend (no se expone en el bundle del cliente)
- Cada entry que sufre redaction lleva adjunto el conteo por kind
  (`pii_redactions`, `pii_email_matches`, `pii_card_matches`,
  `pii_key_matches`, `pii_redaction_kinds`) para que el dashboard
  `glamour-pii` pueda alertar sobre spikes (firma de bug o ataque).

## Política de retención

- **30 días hot storage** (configurado en `deploy/loki/local-config.yaml: retention_period: 720h`)
- **Single-instance** filesystem store — suficiente para dev
- Volumen estimado: ~50 MB/día con 1.000 sesiones/día y 50 eventos/sesión
- Si el volumen se llena: `docker volume rm glamour-go_loki_data` (BORRA LOGS)

## Apps que emiten logs y eventos

Las 4 fuentes de telemetría se separan en `service` (label de Loki) para
mantener streams distintos y queries limpias:

| App | service (logs técnicos) | service (eventos) | Stack |
|---|---|---|---|
| **Backend Go** (`glamour-go`) | `glamour-api` | (no emite eventos) | Go 1.23 + Fiber v2 |
| **Storefront** (`storefront-next`) | `storefront-next` | `storefront-events` | Next.js 16.2.9 + React 19 |
| **Admin Panel** (`admin-panel`) | `admin-panel` | `admin-events` | React 18 + Vite 5 |
| **POS Frontend** (`pos-frontend`) | `pos-frontend` | `pos-events` | React 18 + Vite 5 |

Cada app tiene su propio `lib/transaction.js`, `lib/logger.js` y
`lib/analytics.js` con el mismo patrón:

- `transaction_id` en `sessionStorage` (1 por tab del browser)
- `session_id` en `localStorage` (1 por sesión del browser)
- Logger con batching async (flush 2s, cap 50 entries)
- PII redact antes de salir del browser (defense in depth)
- `navigator.sendBeacon` en `pagehide` para no perder logs al cerrar
- Axios interceptor añade `X-Request-Id` y `X-Session-Id` a cada request

Para listar todos los `service` activos en Loki:

```bash
curl -sS -u admin:glamour \
  "http://localhost:3050/api/datasources/proxy/1/loki/api/v1/label/service/values" | python3 -m json.tool
```

## Rotación de `TELEMETRY_SALT`

Si se rota el sal en `.env`:
- Los logs nuevos usan el nuevo sal (correcto)
- Los logs viejos mantienen el `user_id_hash` calculado con el sal anterior
  (no se migran — esperado)
- La correlación cross-environment se pierde para logs anteriores a la
  rotación
- No requiere acción operacional; documentar en `docs/observability.md`

## Troubleshooting

| Síntoma | Causa probable | Fix |
|---|---|---|
| `connection refused` en `localhost:3100` | Container arrancando | Esperar 5-10s, healthcheck debe pasar |
| `error parsing config: delete_request_store_dir not found` | Config de Loki 3.5 incompatible con versiones viejas | Verificar `deploy/loki/local-config.yaml` (sin `delete_request_store_dir`) |
| `auth failed: invalid user` en logs de Grafana | Credenciales cambiadas en compose pero no en `.env` | Mantener sincronizados |
| Labels en queries vacías | El cliente Go no las está seteando (entries con `service=""` se dropean) | Verificar `pkg/observability/loki.go:labelKeys` |
| `max line size exceeded` | Entry > 256KB | Limitar payload en el handler (ya está: 64KB) |
| Queries lentas | Millones de logs sin índice | Reducir `retention_period` o agregar filtros |
| Card labels altísima | PII accidentalmente como label | Verificar `labelKeys`; NO añadir transaction_id, user_id, route |

## Migración a producción

En K8s, los containers se reemplazan por:
- **Loki**: chart oficial `grafana/loki` con distributed mode (ingester +
  querier separados) y S3/GCS como storage
- **Grafana**: chart oficial con SSO (Google, GitHub, Okta) y alertas
  configuradas vía Terraform

El `glamour-go` y los frontends siguen usando la URL vía `LOKI_URL`
env var — solo cambia el host. Si Loki está en modo multi-tenant,
agregar `LOKI_TENANT_ID=acme-corp` al `.env` del backend.
