# Observability — quick reference

Stack de observabilidad local: **HyperDX self-hosted** (todo-en-uno:
ClickHouse + OpenTelemetry collector + UI) reemplazando el anterior
Loki + Grafana. Los backends Go y el cliente Next.js exportan logs
vía **OpenTelemetry OTLP HTTP** al collector interno de HyperDX
(puerto 4318). Un `transaction_id` UUID v4 generado en el cliente
viaja en el header `X-Request-Id` y se loguea en cada capa,
permitiendo reconstruir una sesión completa con un solo ID.

HyperDX almacena los logs en ClickHouse (tabla `otel_logs` con
columnas `Timestamp`, `ServiceName`, `SeverityText`, `Body`, más
`LogAttributes` y `ResourceAttributes` como `Map(String, String)`).
La UI de HyperDX permite búsqueda full-text sobre `Body` y filtrado
sobre cualquier atributo con sintaxis `campo:valor`.

## Acceso local

| Recurso | URL | Auth |
|---|---|---|
| **HyperDX UI** (search, dashboards, alerts) | `http://localhost:8080` | sin auth (dev) |
| **HyperDX API** (gestión de dashboards/alerts) | `http://localhost:8000` | sin auth en self-hosted (IS_LOCAL_APP_MODE) |
| **ClickHouse HTTP** (queries SQL directas) | `http://localhost:8123` | sin auth (dev) |
| **OpenTelemetry collector** (OTLP/HTTP) | `http://localhost:4318` | sin auth (dev) |
| **OpenTelemetry collector** (OTLP/gRPC) | `http://localhost:4317` | sin auth (dev) |

Para HyperDX Cloud, configurar `OTEL_EXPORTER_OTLP_HEADERS=authorization=<api_key>`
y apuntar `OTEL_EXPORTER_OTLP_ENDPOINT` al endpoint cloud
(https://in-otel.hyperdx.io:4318).

## Dashboards incluidos

10 dashboards pre-creados via `ops/scripts/migrate_dashboards_to_hyperdx.py`.
Cada uno se compone de `tiles` de tipo `search` con la query traducida
de LogQL a HyperDX search syntax. Refinar a chart de agregación (time,
number, table) es una segunda iteración — el JSON de Grafana no
mapea 1:1 al schema de HyperDX v2 self-hosted.

| Dashboard | Propósito |
|---|---|
| **Glamour — Business KPIs** | Funnel completo, conversion rates, payment events, top sources/UTMs |
| **Glamour — Command Center** | RPS, error ratio, p95 latency, conversion, payment events, service health |
| **Glamour — Errors & Latency** | Errors/min, p95/p99 latency por route, requests por level/status |
| **Glamour — Conversion Funnel** | Funnel por evento, conversion rate, cart abandonment, revenue, top productos |
| **Glamour — Live Logs** | Total log lines, errors/warnings, live tail por servicio |
| **Glamour — PII Redaction Audit** | Redactions por kind, top routes, audit log |
| **Glamour — Requests & Status Codes** | Total RPS, 4xx/5xx, error ratio, requests por status, top 20 rutas, latencia |
| **Glamour — Services Overview** | Throughput, latencia, errores, bytes por servicio |
| **Glamour — Loki Sink Health** | (legacy: circuito del sink OTel, ahora N/A con el SDK OTel) |
| **Glamour — Service Status & Request Breakdown** | Status por servicio, top 30 rutas con desglose de códigos |

## Alertas

Las 11 alertas Grafana originales están documentadas en
`ops/observability/alerts/legacy-grafana.yaml` con la query traducida,
threshold, interval y severity. La API self-hosted de HyperDX v2-beta
tiene un bug en `POST /saved-search` (500) que bloquea la creación
programática de alertas `source=saved_search`. Las alertas se crean
manualmente en el UI con la info del YAML.

Workflow de creación:
1. Settings → Webhooks → crear un canal (Slack/email/webhook)
2. Saved Searches → New → pegar el `where` del YAML, guardar
3. Alerts → New → source=saved_search, threshold=umbral,
   threshold_type=above, interval=cada N minutos, channel=webhook

## Query syntax: LogQL → HyperDX search

| LogQL | HyperDX search |
|---|---|
| `{service="X"}` | `service:X` |
| `{service=~"X\|Y"}` | `service:/X\|Y/` |
| `{service!="X"}` | `NOT service:X` |
| `{env=~"$env"}` | `env:$env` (variable) |
| `\| json \| field="X"` | `field:"X"` (los atributos ya están parseados por el SDK) |
| `sum(rate(…[5m]))` | chart de tipo time con `aggFn=count` y `groupBy=service` |
| `quantile_over_time(0.95, …)` | chart de tipo time con `aggFn=p95` |
| `count_over_time(…[5m])` | chart de tipo number con `aggFn=count` |
| `topk(10, sum by (route) (…))` | chart de tipo table con `groupBy=route` |

Los atributos del SDK OTel están en `LogAttributes` (un `Map(String,
String)` en ClickHouse). Para queries SQL directas:

```sql
SELECT Timestamp, ServiceName, Body, LogAttributes
FROM otel_logs
WHERE Timestamp > now() - INTERVAL 1 HOUR
  AND ServiceName = 'glamour-api'
  AND LogAttributes['level'] = 'error'
ORDER BY Timestamp DESC
LIMIT 100;
```

## Comandos útiles

```bash
# Health check
./ops/start.sh health

# Logs en vivo del API
docker logs -f glamour-api

# Query directa a ClickHouse
curl "http://localhost:8123/" --data "SELECT count() FROM otel_logs WHERE ServiceName='glamour-api'"

# Listar dashboards via API
curl "http://localhost:8000/dashboards" | jq '.[].name'

# Listar alertas
curl "http://localhost:8000/alerts" | jq '.[].name'
```

## Archivado

`glamour-go/deploy/grafana/` se mantiene archivado como referencia de
las queries LogQL originales. El provisioning de Grafana ya no se
carga — el compose no incluye el servicio `grafana` ni `loki`.
