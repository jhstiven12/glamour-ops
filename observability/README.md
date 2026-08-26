# Observabilidad — GLAMOUR

Stack local: **Vector** (el proyecto open source de Datadog) como pipeline
único, **OpenSearch** como almacenamiento y **OpenSearch Dashboards** como
UI. Reemplaza al anterior HyperDX self-hosted.

Todo corre en local. No se envía nada a ninguna nube.

## Arquitectura

```
Frontends (storefront / admin / pos-frontend)
   │  POST /api/v1/logs
   ▼
glamour-api :6010 ─┬─ zerolog → OTel logs ──OTLP/HTTP :4318──┐
glamour-pos  :6001 ┘                                          │
   │                                                          ▼
   ├─ /metrics (fiberprometheus) ◄──scrape───────────────  VECTOR
   │                                                       │     │
   └─ OTel traces ──OTLP/gRPC :21890──► DATA PREPPER       │     │
                                             │             │     │
                     otel-v1-apm-span-*      │  logs-glamour-*   │ remote_write
                     otel-v1-apm-service-map ▼             ▼     ▼
                                       ┌──────────────┐  ┌────────────┐
                                       │  OpenSearch  │  │ Prometheus │
                                       └──────────────┘  └────────────┘
                                                ▲              ▲
                                    ┌───────────────────────────┐
                                    │ OpenSearch Dashboards:5601│
                                    └───────────────────────────┘
```

**Por qué Data Prepper además de Vector.** La UI de Trace Analytics de
OpenSearch (waterfall + mapa de servicios) sólo funciona con los índices
`otel-v1-apm-span-*` y `otel-v1-apm-service-map`, que únicamente produce
Data Prepper — el mapa exige correlacionar spans padre/hijo, algo que Vector
con VRL no resuelve razonablemente. Vector se queda con el volumen grande
(logs y métricas); Data Prepper sólo con trazas.

**Las métricas no requieren instrumentar nada.** Los backends ya exponían
`/metrics` con `fiberprometheus`; Vector lo scrapea y lo empuja a Prometheus.

## Levantar

```bash
docker compose -f ops/observability/docker-compose.yml up -d
./ops/observability/bootstrap.sh          # templates, ISM, datasource, index patterns
python3 ops/observability/setup_dashboards.py
python3 ops/observability/setup_alerts.py
```

`./ops/start.sh` levanta y baja este stack junto con el resto.

## Acceso

| Recurso | URL | Auth |
|---|---|---|
| **OpenSearch Dashboards** (la UI) | http://localhost:5601 | sin auth (dev) |
| OpenSearch | http://localhost:9200 | sin auth (dev) |
| Prometheus | http://localhost:9090 | sin auth (dev) |
| API de Vector | http://localhost:8686 | sin auth (dev) |
| OTLP HTTP — logs | http://localhost:4318 | — |
| OTLP gRPC — logs | localhost:4317 | — |
| OTLP gRPC — trazas | localhost:21890 | — |

El plugin de seguridad de OpenSearch va **desactivado** (nodo único, sin TLS),
igual que Redis y Meilisearch en local. No usar esta configuración en producción.

## Dónde mirar qué

| Necesito… | Ir a |
|---|---|
| Buscar en los logs | **Discover** → `logs-glamour-*` |
| Ver una petición completa entre servicios | **Trace Analytics** |
| RPS, latencia por PromQL | **Metrics** (datasource `glamour-prometheus`) |
| Estado general | Dashboard **Command Center** |
| Si saltó una alerta | **Alerting** |

## Dashboards

10 dashboards creados por `setup_dashboards.py`, todos con agregaciones reales
(los de HyperDX eran tiles de búsqueda que no agregaban nada):

Command Center · Errores y Latencia · Requests y Códigos de Estado ·
Servicios · Logs en Vivo · Auditoría de PII · Trazabilidad ·
Checkout y Pagos · POS · **Pedidos por Canal y Sucursal**

Se descartó el dashboard `glamour-sink`: medía el circuit breaker del sink
Loki, que ya no existe. Su reemplazo es la alerta `log-pipeline-silent`.

### Poblarlos con datos

Los paneles de agregación necesitan volumen repartido en el tiempo para decir
algo; con el tráfico que uno genera a mano se ven como un pico único.

```bash
python3 ops/observability/seed_demo_data.py --hours 48   # sembrar historia
python3 ops/observability/seed_demo_data.py --purge      # borrarla
```

Todo lo sembrado lleva `synthetic: true`, así que se distingue del tráfico
real y se puede purgar sin tocarlo. En Discover, para ver sólo lo real:

```
not synthetic:true
```

Las distribuciones imitan las reales — mayoría de 2xx, minoría de errores,
latencias sesgadas a la derecha y una curva con forma de jornada laboral —
pero **son datos falsos**: no sirven para sacar conclusiones de negocio, sólo
para comprobar que los dashboards funcionan.

## Alertas

11 monitors creados por `setup_alerts.py` en el plugin de Alerting. Este paso
era **imposible en HyperDX**: su API self-hosted devolvía 500 en
`POST /saved-search`, así que las alertas quedaron sólo documentadas.

No tienen canal de notificación configurado: se ven en Dashboards → Alerting.
Para notificar por Slack/email, crear un channel en Notifications y añadir un
bloque `actions` al trigger en `setup_alerts.py`.

## Eventos de negocio

Los logs HTTP dicen que alguien llamó a `POST /sales`; no dicen cuánto se
vendió, en qué sucursal ni con qué medio de pago. **Contar peticiones no es
contar ventas**: un reintento, un 500 o una venta rechazada golpean la misma
ruta. Por eso los backends emiten eventos de negocio aparte
(`glamour-go/pkg/observability/business.go`).

Viajan por el mismo sink que el resto —un solo pipeline— pero marcados con
`component: business`, así que se separan de los logs HTTP con un filtro y no
ensucian los paneles de errores y latencia.

| Evento | Origen | Cuándo |
|---|---|---|
| `pos_sale` | glamour-pos | Venta cerrada en caja |
| `pos_sale_void` | glamour-pos | Venta de caja anulada |
| `order_created` | glamour-api | Pedido online creado (aún sin pagar) |
| `order_paid` | glamour-api | Pedido online confirmado por la pasarela |
| `order_status` | glamour-api | Cualquier otra transición de estado |

Campos: `channel` (online/pos), `branch` (punto de venta — **la clave de
segmentación**), `total`, `subtotal`, `discount`, `item_count`, `line_count`,
`payment_method`, `order_status`, `cashier`, `order_id`.

Un pedido online **no tiene sucursal** por definición, así que `branch` viene
vacío en ese canal. El panel lo trata como canal aparte en vez de inventarle
un punto de venta.

Es best-effort: si el sink está caído, la venta ya quedó registrada en Mongo y
no pasa nada. La observabilidad nunca puede hacer fallar un cobro.

Para consultar sólo negocio en Discover:

```
component:business
```

## Índice de ventas (contable)

Las ventas y pedidos NO viven en `logs-glamour-*` sino en **`ventas-glamour-*`**,
mensual y **sin la política ISM de 7 días**. El motivo es de ciclo de vida: un
log a los 7 días no le importa a nadie, una venta de hace seis meses es
información contable. Con una sola retención, el tablero contable se vaciaba
solo cada semana.

Vector los separa con el transform `separar` (`component == "business"`).

```bash
python3 ops/observability/backfill_sales.py           # volcar el histórico de Mongo
python3 ops/observability/setup_accounting_dashboard.py
```

El backfill marca los documentos con `backfill: true` — datos REALES, no de
demostración, así que `seed_demo_data.py --purge` no los toca. Es idempotente:
el `_id` deriva del id de la venta.

### Qué NO cubre el tablero contable

Tres cosas que suelen pedirse y para las que **no hay dato**:

| Falta | Por qué |
|---|---|
| Margen / utilidad | El costo vive en `Product`, no en la línea de venta. Calcularlo exigiría una consulta por línea en el camino crítico de un cobro en caja. |
| Categoría y producto | Mismo motivo, y además los eventos son a nivel de VENTA, no de línea: un análisis por producto necesita un evento por línea. |
| Tipo de venta (contado/crédito) | No existe en el dominio. El POS registra medios de pago, no ventas a crédito. |

Añadirlas es un cambio de modelo (eventos por línea con costo y categoría
denormalizados), no de tablero.

**El IVA sólo lo lleva el POS.** El documento equivalente lo discrimina
(`tax_base` + `tax_amount` = `total`); el checkout online no calcula impuesto,
así que esos pedidos van con IVA en cero.

## Correlación entre señales

Tres identificadores, tres alcances:

| Campo | Alcance | Sirve para |
|---|---|---|
| `transaction_id` | navegador → API → POS | Reconstruir una sesión de usuario de punta a punta |
| `trace_id` | dentro del backend | Saltar de un log al waterfall en Trace Analytics |
| `span_id` | una operación | Ubicar el punto exacto dentro de la traza |

En Discover, copiar el `trace_id` de una línea y pegarlo en Trace Analytics
abre la traza completa de esa petición.

## Sintaxis de consulta: LogQL → DQL

Los dashboards viejos usaban LogQL (Grafana/Loki). El equivalente en
Dashboards Query Language:

| LogQL | DQL (Discover) |
|---|---|
| `{service="glamour-api"}` | `service:glamour-api` |
| `{service=~"glamour-(api\|pos)"}` | `service:(glamour-api or glamour-pos)` |
| `{service!="glamour-api"}` | `not service:glamour-api` |
| `\| json \| status=500` | `status:500` |
| `status >= 400` | `status >= 400` |
| `count_over_time(…[5m])` | panel de métrica con `Count` + rango de 5m |
| `quantile_over_time(0.95, …)` | agregación `Percentiles` sobre `duration_ms` |
| `topk(10, sum by (route) …)` | tabla con bucket `terms` sobre `route`, size 10 |

## Campos del índice

`logs-glamour-*` (mapping en `opensearch/index-templates/logs-glamour.json`):

- Identidad: `service`, `env`, `release`, `host`, `component`, `level`
- HTTP: `route`, `method`, `url`, `status`, `duration_ms`, `response_time_ms`,
  `bytes_sent`, `request_size`, `user_agent`, `referer`, `content_type`, `ip`
- Correlación: `transaction_id`, `session_id`, `trace_id`, `span_id`
- PII: `pii_redactions`, `pii_redaction_kinds`, `pii_email_matches`,
  `pii_card_matches`, `pii_key_matches`

Retención: **7 días** vía política ISM `glamour-logs-retention` (equivale al
`ttl:168h` que tenía el exporter de ClickHouse). Prometheus retiene 7 días también.

## Redacción de PII

Tres barreras independientes, todas con los mismos patrones:

1. Navegador — `storefront-next/src/lib/logger.js`
2. Backend — `glamour-go/pkg/observability/pii.go`
3. Pipeline — transform `redact` de `vector/vector.yaml`

Emails y tarjetas se sustituyen por `[REDACTED]`; las claves sensibles
(`password`, `token`, `secret`, `session_id`…) se eliminan enteras.
`transaction_id`, `service` y `level` están exentos: son claves de correlación.

**Si cambian los patrones hay que cambiarlos en los tres sitios.**

Una tarjeta redactada siempre es un bug: significa que un número de tarjeta
llegó a la capa de logs. La alerta `pii-card-redaction-spike` dispara con una sola.

### Falso positivo conocido en el patrón de tarjeta

El patrón `\d{13,19}` no valida Luhn, así que captura cualquier secuencia
larga de dígitos. En concreto marca el `metric_id` de los Core Web Vitals
(`v4-1787541240000-8481449704419`: sus dos segmentos son de 13 dígitos), con
dos efectos: el `metric_id` se destruye y la alerta de tarjetas dispararía en
cada carga de página.

Por eso `pii-card-redaction-spike` excluye los eventos `web_vital`. La solución
de fondo es añadir validación Luhn en `glamour-go/pkg/observability/pii.go` y
replicarla en `vector/vector.yaml` y `storefront-next/src/lib/logger.js`; hecho
eso, la exclusión sobra.

## Límites conocidos y pruebas de carga

Medido en junio de 2026 contra el stack anterior (Loki), con
`ops/loadtest/main.go` — un load tester en Go sin dependencias. El endpoint
y el sink no han cambiado desde entonces, así que las cifras siguen valiendo
como referencia; el backend de destino sí cambió.

**`POST /api/v1/logs` bajo carga** (15s por escalón, desde una sola IP):

| Rate | 2xx | 429 | 5xx | p99 |
|---|---|---|---|---|
| 50 RPS | 62.8% | 37.2% | 0% | 3ms |
| 200 RPS | 29.7% | 70.3% | 0% | 3ms |
| 500 RPS | 12.0% | 88.0% | 0% | 13ms |

- Los 429 son el rate limit intencional: **60 RPS por IP con burst 10**
  (`internal/handler/api/ratelimit.go`). Desde una sola IP es lo esperado.
- **Cero 5xx en todos los escalones**: el handler nunca falla bajo carga.
- Memoria del API: 4 MB → 40 MB a 200 RPS, y ahí se estabiliza. No es un
  leak: el buffer del sink está capeado en `Batch*2`.
- En producción, con varias IPs detrás de NAT, conviene subir el límite a
  ~200 RPS. Para más throughput, subir `Batch`/`Interval` del sink
  (hoy 100 / 2s) reduce las peticiones al upstream.

**Circuit breaker del sink** (probado matando el backend de logs):

- La API sigue respondiendo 200 a `POST /api/v1/logs`: el sink es asíncrono
  y nunca bloquea la petición del usuario.
- Tras 5 fallos consecutivos el circuito abre y `Enqueue` empieza a
  descartar. El contador de drops sube pero el buffer no crece — sin panics
  ni crashes.
- Al volver el backend, el circuito cierra solo tras `cooldown` (30s) +
  `Interval` (2s), sin reiniciar la API. Para recuperación más rápida en
  producción, bajar el cooldown.

**OWASP ZAP baseline** sobre `/api/v1/health`: 0 hallazgos de severidad
alta, media o baja; 65 PASS y 2 WARN que son falsos positivos del scanner.

## Diagnóstico

```bash
# Salud del cluster y de los componentes
curl -s localhost:9200/_cluster/health | jq .status
curl -s localhost:8686/health
docker compose -f ops/observability/docker-compose.yml ps

# ¿Está entrando algo?
curl -s 'localhost:9200/logs-glamour-*/_count'
curl -s 'localhost:9200/otel-v1-apm-span-*/_count'

# Qué está haciendo Vector ahora mismo
docker exec glamour-vector vector top --url http://localhost:8686/graphql
docker exec glamour-vector vector tap --url http://localhost:8686/graphql redact

# Métricas
curl -s 'localhost:9090/api/v1/query?query=http_request_duration_seconds_count' | jq '.data.result | length'
```

### Gotchas conocidos

- **La imagen de Vector no trae `curl`, `wget` ni `nc`** — sólo bash. El
  healthcheck usa el `/dev/tcp` de bash, invocando `bash -c` explícitamente
  porque `CMD-SHELL` usa `sh` (dash), que no lo soporta.
- **`api_version` del sink de OpenSearch**: sólo funciona `v7` +
  `suppress_type_name: true`. Con `v8` Vector manda el content-type de
  compatibilidad ES8 y OpenSearch responde **406**, que Vector reintenta en
  bucle hasta atascar el sink. Con `v7` a secas manda `_type` y responde 400.
  La deprecación de `suppress_type_name` es cosmética: es el único camino
  que OpenSearch acepta.
- **Precedencia de `service`**: en el transform `normalize` gana el atributo
  del registro sobre el resource attribute. Los logs de los frontends viajan
  reenviados por la API, cuyo resource dice `glamour-api`; si ganara el
  resource, todos los logs de navegador quedarían mal etiquetados.
- **`http.compression` de OpenSearch tiene que ir DESACTIVADA.** Con el valor
  por defecto, OpenSearch indexa el bulk de Vector pero falla al codificar la
  respuesta y cierra el canal:

  ```
  Failed to initialize a channel. Closing: [id: 0x…, L:embedded - R:embedded]
  EncoderException: java.nio.channels.ClosedChannelException
  ```

  Vector nunca recibe el 200, agota el timeout y reintenta en bucle: el sink
  deja de drenar y **se pierden logs** (medido: 100 peticiones → 36 indexadas).
  Con `http.compression=false` la entrega es exacta (150/150, 0 timeouts).
  El síntoma engaña — parece un problema de Vector o del buffer, y no lo es.
- **La entrega es at-least-once.** Ante un timeout Vector reintenta el bulk.
  El `_dedup_id` (hash SHA-256 del contenido, calculado en `redact`) hace que
  el reintento sobrescriba en vez de duplicar.
- **VRL rechaza el `??` redundante**: `.campo ?? fallback` no compila porque
  un path nunca falla. Hay que usar un `if is_null(...)` explícito.
