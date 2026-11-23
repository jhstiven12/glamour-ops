# Observability — GLAMOUR

Local stack: **Vector** (Datadog's open source project) as the single
pipeline, **OpenSearch** as storage and **OpenSearch Dashboards** as the
UI. It replaces the previous self-hosted HyperDX.

Everything runs locally. Nothing is sent to any cloud.

## Architecture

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

**Why Data Prepper on top of Vector.** OpenSearch's Trace Analytics UI
(waterfall + service map) only works with the
`otel-v1-apm-span-*` and `otel-v1-apm-service-map` indexes, which only
Data Prepper produces — the map requires correlating parent/child spans, something Vector
with VRL does not solve reasonably. Vector keeps the large volume
(logs and metrics); Data Prepper only traces.

**Metrics do not require instrumenting anything.** The backends already exposed
`/metrics` with `fiberprometheus`; Vector scrapes it and pushes it to Prometheus.

## Bringing it up

```bash
docker compose -f ops/observability/docker-compose.yml up -d
./ops/observability/bootstrap.sh          # templates, ISM, datasource, index patterns
python3 ops/observability/setup_dashboards.py
python3 ops/observability/setup_alerts.py
```

`./ops/start.sh` brings this stack up and down together with the rest.

## Access

| Resource | URL | Auth |
|---|---|---|
| **OpenSearch Dashboards** (the UI) | http://localhost:5601 | no auth (dev) |
| OpenSearch | http://localhost:9200 | no auth (dev) |
| Prometheus | http://localhost:9090 | no auth (dev) |
| Vector API | http://localhost:8686 | no auth (dev) |
| OTLP HTTP — logs | http://localhost:4318 | — |
| OTLP gRPC — logs | localhost:4317 | — |
| OTLP gRPC — traces | localhost:21890 | — |

The OpenSearch security plugin is **disabled** (single node, no TLS),
just like Redis and Meilisearch locally. Do not use this configuration in production.

## Where to look for what

| I need… | Go to |
|---|---|
| Search the logs | **Discover** → `logs-glamour-*` |
| See a complete request across services | **Trace Analytics** |
| RPS, latency via PromQL | **Metrics** (datasource `glamour-prometheus`) |
| Overall status | Dashboard **Command Center** |
| Whether an alert fired | **Alerting** |

## Dashboards

10 dashboards created by `setup_dashboards.py`, all with real aggregations
(the HyperDX ones were search tiles that aggregated nothing):

Command Center · Errores y Latencia · Requests y Códigos de Estado ·
Servicios · Logs en Vivo · Auditoría de PII · Trazabilidad ·
Checkout y Pagos · POS · **Pedidos por Canal y Sucursal**

The `glamour-sink` dashboard was dropped: it measured the circuit breaker of the
Loki sink, which no longer exists. Its replacement is the `log-pipeline-silent` alert.

### Filling them with data

The aggregation panels need volume spread over time to say
anything; with the traffic you generate by hand they look like a single spike.

```bash
python3 ops/observability/seed_demo_data.py --hours 48   # sembrar historia
python3 ops/observability/seed_demo_data.py --purge      # borrarla
```

Everything seeded carries `synthetic: true`, so it can be told apart from real
traffic and purged without touching it. In Discover, to see only the real data:

```
not synthetic:true
```

The distributions mimic the real ones — mostly 2xx, a minority of errors,
right-skewed latencies and a curve shaped like a working day —
but **they are fake data**: they are not good for drawing business conclusions, only
for checking that the dashboards work.

## Alerts

11 monitors created by `setup_alerts.py` in the Alerting plugin. This step
was **impossible in HyperDX**: its self-hosted API returned 500 on
`POST /saved-search`, so the alerts were only documented.

They have no notification channel configured: they are visible in Dashboards → Alerting.
To notify via Slack/email, create a channel in Notifications and add an
`actions` block to the trigger in `setup_alerts.py`.

## Business events

The HTTP logs say that someone called `POST /sales`; they do not say how much was
sold, at which branch or with which payment method. **Counting requests is not
counting sales**: a retry, a 500 or a rejected sale hit the same
route. That is why the backends emit separate business events
(`glamour-go/pkg/observability/business.go`).

They travel through the same sink as the rest —a single pipeline— but tagged with
`component: business`, so they are separated from the HTTP logs with a filter and do not
pollute the errors and latency panels.

| Event | Origin | When |
|---|---|---|
| `pos_sale` | glamour-pos | Sale closed at the register |
| `pos_sale_void` | glamour-pos | Register sale voided |
| `order_created` | glamour-api | Online order created (not paid yet) |
| `order_paid` | glamour-api | Online order confirmed by the payment gateway |
| `order_status` | glamour-api | Any other status transition |

Fields: `channel` (online/pos), `branch` (point of sale — **the segmentation
key**), `total`, `subtotal`, `discount`, `item_count`, `line_count`,
`payment_method`, `order_status`, `cashier`, `order_id`.

An online order **has no branch** by definition, so `branch` comes
empty on that channel. The panel treats it as a separate channel instead of making up
a point of sale for it.

It is best-effort: if the sink is down, the sale is already recorded in Mongo and
nothing happens. Observability can never make a charge fail.

To query only business events in Discover:

```
component:business
```

## Sales index (accounting)

Sales and orders do NOT live in `logs-glamour-*` but in **`ventas-glamour-*`**,
monthly and **without the 7-day ISM policy**. The reason is lifecycle: nobody
cares about a 7-day-old log, a sale from six months ago is
accounting information. With a single retention, the accounting dashboard emptied
itself every week.

Vector separates them with the `separar` transform (`component == "business"`).

```bash
python3 ops/observability/backfill_sales.py           # volcar el histórico de Mongo
python3 ops/observability/setup_accounting_dashboard.py
```

The backfill tags the documents with `backfill: true` — REAL data, not
demo data, so `seed_demo_data.py --purge` does not touch them. It is idempotent:
the `_id` derives from the sale id.

### What the accounting dashboard does NOT cover

Three things that are often asked for and for which **there is no data**:

| Missing | Why |
|---|---|
| Margin / profit | The cost lives in `Product`, not in the sale line. Computing it would require one query per line in the critical path of a register charge. |
| Category and product | Same reason, and besides the events are at SALE level, not line level: a per-product analysis needs one event per line. |
| Sale type (cash/credit) | It does not exist in the domain. The POS records payment methods, not credit sales. |

Adding them is a model change (per-line events with denormalized cost and category),
not a dashboard change.

**Only the POS carries VAT (IVA).** The equivalent document breaks it out
(`tax_base` + `tax_amount` = `total`); the online checkout does not compute tax,
so those orders go with zero IVA.

## Correlation between signals

Three identifiers, three scopes:

| Field | Scope | Useful for |
|---|---|---|
| `transaction_id` | browser → API → POS | Rebuilding a user session end to end |
| `trace_id` | inside the backend | Jumping from a log to the waterfall in Trace Analytics |
| `span_id` | one operation | Locating the exact point inside the trace |

In Discover, copying the `trace_id` of a line and pasting it into Trace Analytics
opens the complete trace of that request.

## Query syntax: LogQL → DQL

The old dashboards used LogQL (Grafana/Loki). The equivalent in
Dashboards Query Language:

| LogQL | DQL (Discover) |
|---|---|
| `{service="glamour-api"}` | `service:glamour-api` |
| `{service=~"glamour-(api\|pos)"}` | `service:(glamour-api or glamour-pos)` |
| `{service!="glamour-api"}` | `not service:glamour-api` |
| `\| json \| status=500` | `status:500` |
| `status >= 400` | `status >= 400` |
| `count_over_time(…[5m])` | metric panel with `Count` + a 5m range |
| `quantile_over_time(0.95, …)` | `Percentiles` aggregation over `duration_ms` |
| `topk(10, sum by (route) …)` | table with a `terms` bucket over `route`, size 10 |

## Index fields

`logs-glamour-*` (mapping in `opensearch/index-templates/logs-glamour.json`):

- Identity: `service`, `env`, `release`, `host`, `component`, `level`
- HTTP: `route`, `method`, `url`, `status`, `duration_ms`, `response_time_ms`,
  `bytes_sent`, `request_size`, `user_agent`, `referer`, `content_type`, `ip`
- Correlation: `transaction_id`, `session_id`, `trace_id`, `span_id`
- PII: `pii_redactions`, `pii_redaction_kinds`, `pii_email_matches`,
  `pii_card_matches`, `pii_key_matches`

Retention: **7 days** via the ISM policy `glamour-logs-retention` (equivalent to the
`ttl:168h` the ClickHouse exporter had). Prometheus also retains 7 days.

## PII redaction

Three independent barriers, all with the same patterns:

1. Browser — `storefront-next/src/lib/logger.js`
2. Backend — `glamour-go/pkg/observability/pii.go`
3. Pipeline — `redact` transform in `vector/vector.yaml`

E-mails and cards are replaced by `[REDACTED]`; sensitive keys
(`password`, `token`, `secret`, `session_id`…) are removed entirely.
`transaction_id`, `service` and `level` are exempt: they are correlation keys.

**If the patterns change, they have to be changed in all three places.**

A redacted card is always a bug: it means a card number
reached the logging layer. The `pii-card-redaction-spike` alert fires with a single one.

### Known false positive in the card pattern

The `\d{13,19}` pattern does not validate Luhn, so it catches any long
sequence of digits. Specifically it flags the `metric_id` of the Core Web Vitals
(`v4-1787541240000-8481449704419`: its two segments have 13 digits), with
two effects: the `metric_id` is destroyed and the card alert would fire on
every page load.

That is why `pii-card-redaction-spike` excludes the `web_vital` events. The proper
fix is to add Luhn validation in `glamour-go/pkg/observability/pii.go` and
replicate it in `vector/vector.yaml` and `storefront-next/src/lib/logger.js`; once that is
done, the exclusion is no longer needed.

## Known limits and load tests

Measured in June 2026 against the previous stack (Loki), with
`ops/loadtest/main.go` — a dependency-free load tester in Go. The endpoint
and the sink have not changed since then, so the figures are still valid
as a reference; the target backend did change.

**`POST /api/v1/logs` under load** (15s per step, from a single IP):

| Rate | 2xx | 429 | 5xx | p99 |
|---|---|---|---|---|
| 50 RPS | 62.8% | 37.2% | 0% | 3ms |
| 200 RPS | 29.7% | 70.3% | 0% | 3ms |
| 500 RPS | 12.0% | 88.0% | 0% | 13ms |

- The 429s are the intentional rate limit: **60 RPS per IP with burst 10**
  (`internal/handler/api/ratelimit.go`). From a single IP that is expected.
- **Zero 5xx at every step**: the handler never fails under load.
- API memory: 4 MB → 40 MB at 200 RPS, and it stabilizes there. It is not a
  leak: the sink buffer is capped at `Batch*2`.
- In production, with several IPs behind NAT, it is worth raising the limit to
  ~200 RPS. For more throughput, raising the sink's `Batch`/`Interval`
  (today 100 / 2s) reduces the requests to the upstream.

**Sink circuit breaker** (tested by killing the log backend):

- The API keeps answering 200 to `POST /api/v1/logs`: the sink is asynchronous
  and never blocks the user's request.
- After 5 consecutive failures the circuit opens and `Enqueue` starts
  dropping. The drop counter goes up but the buffer does not grow — no panics
  or crashes.
- When the backend comes back, the circuit closes by itself after `cooldown` (30s) +
  `Interval` (2s), without restarting the API. For faster recovery in
  production, lower the cooldown.

**OWASP ZAP baseline** on `/api/v1/health`: 0 high, medium or low severity
findings; 65 PASS and 2 WARN that are scanner false positives.

## Diagnostics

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

### Known gotchas

- **The Vector image ships no `curl`, `wget` nor `nc`** — only bash. The
  healthcheck uses bash's `/dev/tcp`, invoking `bash -c` explicitly
  because `CMD-SHELL` uses `sh` (dash), which does not support it.
- **`api_version` of the OpenSearch sink**: only `v7` +
  `suppress_type_name: true` works. With `v8` Vector sends the ES8
  compatibility content-type and OpenSearch answers **406**, which Vector retries in a
  loop until the sink clogs. With plain `v7` it sends `_type` and gets 400.
  The deprecation of `suppress_type_name` is cosmetic: it is the only path
  OpenSearch accepts.
- **`service` precedence**: in the `normalize` transform the record's attribute
  wins over the resource attribute. The frontend logs travel
  forwarded by the API, whose resource says `glamour-api`; if the
  resource won, every browser log would end up mislabelled.
- **OpenSearch's `http.compression` has to be DISABLED.** With the default
  value, OpenSearch indexes Vector's bulk but fails to encode the
  response and closes the channel:

  ```
  Failed to initialize a channel. Closing: [id: 0x…, L:embedded - R:embedded]
  EncoderException: java.nio.channels.ClosedChannelException
  ```

  Vector never receives the 200, runs out the timeout and retries in a loop: the sink
  stops draining and **logs are lost** (measured: 100 requests → 36 indexed).
  With `http.compression=false` delivery is exact (150/150, 0 timeouts).
  The symptom is misleading — it looks like a Vector or buffer problem, and it is not.
- **Delivery is at-least-once.** On a timeout Vector retries the bulk.
  The `_dedup_id` (SHA-256 hash of the content, computed in `redact`) makes
  the retry overwrite instead of duplicate.
- **VRL rejects the redundant `??`**: `.campo ?? fallback` does not compile because
  a path never fails. An explicit `if is_null(...)` has to be used.
