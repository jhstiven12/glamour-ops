# Kong Gateway — GLAMOUR

Single entry point in front of the two Go backends. Kong OSS 3.9 in
**DB-less** mode: the whole configuration lives in [`kong.yml`](kong.yml), which is
versioned with the code. There is no Postgres and no state to back up.

```bash
docker compose -f ops/gateway/docker-compose.yml up -d
```

| Endpoint | Port | What for |
|---|---|---|
| Proxy | `http://localhost:8000` | Entry point of the API and the POS |
| Admin API | `http://127.0.0.1:8001` | Inspection (read-only in DB-less) |
| Status | `http://localhost:8100` | `/status` and `/metrics` |

`./start.sh` brings it up together with the rest of the stack (it shows up in `status` and in
`health` as `gateway`). The direct ports (`6010`, `6001`) **stay
open**, so you can always debug without the gateway in between.

**Who routes through it today:** the **three frontends** (storefront, admin-panel and
pos-frontend) in gateway mode, and the containerized stack. The native dev setup
(`ops/native.sh`) goes straight to the ports; with `REQUIRE_GATEWAY=true` those
ports reject everything that does not go through Kong.

## Route map

```
http://localhost:8000/api/v1/…    →  glamour-api  (host:6010)
http://localhost:8000/feed|/sitemap.xml|/robots.txt|/uploads|/health
                                  →  glamour-api  (host:6010)
http://localhost:8000/pos/…       →  glamour-pos  (host:6001, sin el prefijo)
```

The backends run **natively** on the host (systemd / `start.sh`), not in Docker;
that is why every service points to `host.docker.internal`.

## Authorization model: deny-by-default

**Every route requires a JWT except the ones `kong.yml` opens on purpose.** The catch-all
of each service (`/api/v1`, `/pos`) carries `jwt`; the exceptions are routes with
`methods` and anchored regexes, which Kong prefers because they match more fields.

The API's authorization is **per method**: `/api/v1/products` is public on
GET and admin on POST. That is why the open routes declare the method: a POST to the
same path does not match them and falls into the catch-all with JWT.

| Level | In Go | In Kong |
|---|---|---|
| public | handler without `Protect`/`OptionalAuth` | route without `jwt` (`api-publica-get`, `api-publica-post`, `pos-public`) |
| optional | `OptionalAuth` | `jwt` + `anonymous: anonimo` (`api-opcional-*`, `api-checkout`) |
| protected | `Protect`, `POSAuthenticate*` | catch-all with `jwt` |

**Contract verified by a test.** `glamour-go/internal/router/gateway_contract_test.go`
mounts the Go routers, classifies their ~278 routes *by executing them* and fails if
any of them does not match the level `kong.yml` gives it (a protected route open in Kong,
or a public one blocked). It also requires every `jwt` to use `kid` and a maximum lifetime, and
every route `request-transformer` to repeat the gateway secret.
**New route in Go ⇒ `go test ./internal/router/`.**

### What the gateway validates

- **`jwt` plugin**: signature (key looked up by the header's `kid`), `exp`, and
  `maximum_expiration: 3600` — a token that lives longer than 1 h is rejected.
- **`post-function` per service** (Lua sandbox): `iss`, `iat` not in the future, and that
  `azp`/`aud` is an allowed app *for that service*:
  - API: `glamour-store`, `glamour-admin-panel`, `pos-backend-svc`
  - POS: `glamour-pos`, `glamour-admin-panel`

  All Authentik apps sign with the same key: without this, a POS
  token was valid on the store API. On optional routes, a token that is present but
  invalid is rejected (same as `OptionalAuth`). `?token=` in the URL is
  rejected except on the inventory SSE.
- `nbf` is **not** required in Kong: Authentik does not issue it and the plugin requires every
  listed claim to exist. Go validates it when it comes.

**Go repeats everything** (defense in depth: `OIDC_ALLOWED_CLIENTS`,
`OIDC_ALLOWED_CLIENTS_POS`) and also decides the role, which lives in Mongo. POS
writes also require a token from the register app: a token from the
admin panel can only read.

### Nothing reaches the backend without going through here

Kong adds `X-Gateway-Auth: <secreto>` to every request (request-transformer with
`replace` + `add`: it overwrites whatever the client sends). With `REQUIRE_GATEWAY=true` the
backends answer 403 to anything that does not carry it; only `/health` from loopback
stays open (start.sh).

- The secret lives in `ops/gateway/.env` (ignored by git) and the same value in
  `glamour-go/.env`. To generate it: `openssl rand -hex 32`.
- `kong.yml` is a **template** with `__GATEWAY_SHARED_SECRET__`: `render.sh`
  materializes it into `/tmp/kong.yml` inside the container before starting and
  before every `kong reload`. Do not paste the secret into `kong.yml`.
- **Native dev** (`ops/native.sh`) goes straight to :6010/:6001, so there
  `REQUIRE_GATEWAY=false`. The containerized compose sets it to `true`.

### Token lifetimes

| App | Access | Renewal |
|---|---|---|
| store (`glamour-store`) | 10 min | refresh token (7 d), rotated on every use |
| admin (`glamour-admin-panel`) | 10 min | refresh token (10 h), rotated on every use |
| register (`glamour-pos`) | 15 min | the POS backend's own session (12 h) in an HttpOnly cookie |

Authentik **does not issue a refresh token in the password grant** of the PIN (it handles it
as client_credentials, `providers/oauth2/views/token.py`). That is why the register
has its own session: `POST /pos/auth/refresh` and `/pos/auth/logout` are
authenticated with the `glamour_pos_refresh` cookie (HttpOnly, SameSite=Strict,
stored in Redis as a hash, rotated on every use; reusing one that was already consumed revokes
the whole session) and ask Authentik for a new access token with the cashier's App password.

A revoked access token **stays valid until its `exp`**: a JWT is validated
without asking the IdP. The short lifetime is the real mitigation.

### Authentik key rotation

Kong OSS's `jwt` plugin does not read remote JWKS (that is `openid-connect`,
Enterprise), so the keys are embedded in `kong.yml`, **one credential
per `kid`**. `sync-jwks.sh` keeps them up to date:

```bash
./sync-jwks.sh            # baja el JWKS de cada app y actualiza kong.yml
./sync-jwks.sh --reload   # además recarga Kong, SOLO si algo cambió
./sync-jwks.sh --prune    # retira claves que el IdP ya no publica
```

It never deletes a key without `--prune`: after a rotation the old and the
new one coexist, and tokens signed with either validate. Runbook:

1. Authentik issues the new certificate and assigns it to the providers.
2. The timer (below) syncs it within ≤15 min; Kong accepts both keys.
3. Once 1 h has passed (a token's maximum lifetime), `./sync-jwks.sh --prune --reload`.

systemd timer (files included, installed by hand):

```bash
sudo cp glamour-sync-jwks.service glamour-sync-jwks.timer /etc/systemd/system/
sudo systemctl daemon-reload && sudo systemctl enable --now glamour-sync-jwks.timer
```

Go needs nothing: `keyfunc` refreshes the JWKS every hour and on an unknown
`kid`.

### Verification

```bash
ops/tests/gateway-authz.sh            # matriz de autorización contra :8000
DIRECTO=1 ops/tests/gateway-authz.sh  # + bypass (requiere REQUIRE_GATEWAY=true)
```

It tells who rejected by `X-Kong-Upstream-Latency`: if it is missing, the request did not
reach the backend.

## Observability

- **Metrics** — `prometheus` plugin on `:8100/metrics`. **Vector** collects it
  (`app_metrics`), just as it does with the Go backends, and pushes them to Prometheus
  via `remote_write`. Prometheus does not scrape on its own here.
- **Per-request logs** — `http-log` plugin → Vector `:9880/kong` →
  `kong_access_normalize` → the same PII redaction and the same
  `logs-glamour-*` index as the rest. They are correlated with the backend's by
  `transaction_id`, and include `duration_ms` (total) and `gateway_ms` (what
  Kong adds), which together tell whether a slow route is slow because of the gateway or the
  backend.
- **Internal logs** — `opentelemetry` plugin → Vector `:4318/v1/logs`. It covers what
  Kong writes to its `error_log` (startup, warnings, plugin failures). It does not
  replace the previous one: a successful request writes nothing there.
- **Traces** — see below. The gateway's three signals are connected.

### Traces

`opentelemetry` plugin → Data Prepper, which is what produces the
`otel-v1-apm-span-*` indexes that OpenSearch's Trace Analytics requires. Its
`otel_trace_source` speaks gRPC and this plugin only OTLP/HTTP, so
`unframed_requests: true` was enabled in
`ops/observability/data-prepper/pipelines.yaml`: it accepts the protobuf POST on the
same port, on the gRPC service's path (hence the long URL of the
`traces_endpoint`). The Go backends keep using gRPC against that same source.

With the default W3C propagation, the `traceparent` that Kong injects is
continued by the backend's tracer: **a single gateway → API trace**, verified with
`glamour-kong` and `glamour-api` spans sharing `traceId`.

**If traces stop showing up, check `KONG_TRACING_INSTRUMENTATIONS` first.**
It is off by default: without it, the plugin has no spans to export and the
`traces_endpoint` goes silent **without a single error in the log**. It is set to
`all` with `KONG_TRACING_SAMPLING_RATE=1.0` (lowered in production).

When querying OpenSearch, `serviceName` and `service` are analyzed fields: a
`term` with `"glamour-kong"` returns zero. Use `match`.

## The frontends — migrated

All three route through the gateway. In the two panels the change is in Vite's
proxy (in dev the `VITE_*` variables are not used); the storefront has no
proxy, so it goes through `.env.local`.

| Frontend | Where | Detail |
|---|---|---|
| admin-panel | `vite.config.js` + `.env` | `/api/main` and `/api/pos` → `:8000`; `/api/pos` rewrites to `/pos`. A `/uploads` proxy was added. |
| pos-frontend | `vite.config.js` | Same, plus `/main-assets`. The PIN login depends on the POS public regex. |
| storefront-next | `.env.local` | `NEXT_PUBLIC_API_URL` and `NEXT_PUBLIC_IMAGE_HOST` → `:8000`. Covers browser and SSR (`src/lib/env.js` falls back to the public one if there is no `API_URL`). |

Reverting any of them means putting its `target` / variable back to the direct port.

**Watch out for `next.config.mjs`:** both the `remotePattern` of `next/image` and the
`/uploads` rewrite derive from `NEXT_PUBLIC_IMAGE_HOST`, and that file is
evaluated **at startup**. Changing `.env.local` is not enough: you have to restart Next or
the images keep going out through the old port and the optimizer answers 400.

### Verified end to end

Besides the route smoke test, the two complete write flows were run
**through the gateway**, with a reversal:

- **POS sale** — register session → sale (number `POS-202609-00001`, 89 000) →
  stock of sucursal-1 78 → 77 → the stock ledger records "Venta POS" → void → stock
  back to 78.
- **Online checkout** — order created (97 000, `pending`, no reservation because
  `RESERVE_UNPAID_ONLINE` is disabled) → cancelled.

The stock ended up **identical to the initial one**. The records of the voided sale and of the
cancelled order remain, as they should: they are immutable, they are not deleted.

The order e-mail could not be checked: Mailpit was not running.

### Payments with the Wompi mock

The mock's webhook comes in **through the gateway**
(`WOMPI_MOCK_WEBHOOK_URL=http://host.docker.internal:8000/api/v1/payments/webhook`,
in `ops/docker-compose.yml`), which is where the real Wompi one would arrive: the
route is public inside the catch-all, and that way the event shows up in the traces and in
the access log. It used to point to `glamour-api:6010`, a container that does not
exist because the API runs natively.

Flow verified end to end, both paths:

- **Approved** — order → `/payments/initiate` → approve in the mock → webhook
  200 → order `pending → paid` with `paidAt` and `wompiTransactionId`, and stock
  deducted (78 → 77). When it is cancelled, `fulfillmentRestocked: true` and the stock
  goes back to 78.
- **Declined** — same flow with `/checkout/decline` → order `cancelled`, without
  `paidAt` and without touching the stock.

To reproduce it, the checkout URL that `initiate` returns becomes the
user's action by changing `/checkout?` to `/checkout/approve?` (or
`/checkout/decline?`).

### Route smoke test

20 checks green: the store pages (home, catalog, kits,
cart, checkout, favorites, blog, real PDP), the admin (dashboard, users,
POS sales with the admin-token fallback), the register (operators and branches without
a token, PIN login, profile, search, active session) and Kong's cutoff on
a missing or tampered token.

**Not tested, on purpose:** creating a sale in the POS and completing a checkout.
Both write to inventory and the stock ledger; they are left for a manual test.

## Taking it to production

None of this is needed in dev: the compose ships safe defaults and `.env.example`
documents the variables. What has to be reviewed before exposing it:

1. **Real IPs.** `KONG_TRUSTED_IPS` with the load balancer's range and only
   then `KONG_REAL_IP_HEADER=X-Forwarded-For`. Without the first, rate
   limiting counts everyone under the LB's IP; with the second but without the
   first, anyone forges their origin and dodges the limit.
2. **The consumer's `iss`.** In `kong.yml` it is `http://localhost:9000/`, which
   is Authentik's issuer in dev. With a real domain it has to be changed (and
   `sync-jwks.sh` run again), or every protected endpoint will return 401.
3. **Trace sampling.** `KONG_TRACING_SAMPLING_RATE=1.0` is fine in dev;
   in production it is expensive.
4. **Admin API.** It already listens only on loopback. In DB-less it cannot change the
   config, but it does reveal routes, plugins and the consumer's key.
5. **HTTPS.** The proxy only listens in plain text (`:8000`). With TLS terminated at the
   load balancer that is enough; if it terminates in Kong, the 8443 listener and its
   certificates have to be added.
6. **Limits.** The current ones are calibrated for development (catalog
   6000/min, checkout 30/min, POS login 60/min). With real IPs they can be lowered
   quite a bit.

## Gotchas

**The per-IP rate limit is effectively global locally.** The counter is
`limit_by: ip`, but traffic comes in through `docker-proxy`, which does SNAT: Kong sees
`10.0.5.1` (the bridge's gateway) for everything coming from the host, so all
the machine's browsers share the 600/min. In production, behind a real
load balancer, it is fixed with:

```
KONG_TRUSTED_IPS=<cidr del balanceador>
KONG_REAL_IP_HEADER=X-Forwarded-For
```

**The gateway's limit does not replace the backend's.** The fine-grained ones stay in Go
—PIN login 0.2/s per IP+user, checkout 1/s, payments 2/s— because they are per
user and read the body, something Kong cannot replicate. The 600/min is a ceiling
against scraping, not a credentials defense.

**`strip_path` removes the whole matched prefix, not just `/pos`.** With literal
paths and `strip_path: true`, `/pos/auth/operators` reached the backend as
`/` and returned 404. That is why the POS public routes are regexes with a
capture and `request-transformer` is what rebuilds the URI. Any new route
under `/pos` that needs to be public has to follow that same pattern.

**The inventory SSE does not work, and it is not the gateway's fault.**
`response_buffering: false` is set on `api-inventory-events`, which is what
Kong needs in order not to hold back the stream. But when testing it with a real stock change,
`/api/v1/inventory/events` **emits nothing — neither the
`event: connected` handshake, nor the headers— not even with direct access to `:6010`**. The
suspect is `app.Use(compress.New())` (`cmd/api/main.go:235`), global and
incompatible with the handler's `SetBodyStreamWriter`. It is a pre-existing bug
in the backend: until it is fixed, Kong's SSE config cannot really be validated.

**The gateway's CORS has to list ALL the custom headers.** The three
frontends add `X-Request-Id` and `X-Session-Id` to every request (axios/fetch
interceptors, to correlate with the client logs) and `Idempotency-Key`
in the checkout. If one is missing from `config.headers` of the `cors` plugin, the browser
kills the **preflight** and the request never goes out: the store is left without
catalog, banners or categories, with `Request header field ... is not allowed`.

It slipped through in the migration because **`curl` does not trigger a preflight**: all the
command-line tests passed green while the browser was broken.
When adding a custom header in any frontend, it has to be added here.
To test it without a browser, an `OPTIONS` with `Origin` and
`Access-Control-Request-Headers`.

**The backend built URLs with the host without the port.** `hero_slide_handler.go` and
`banner_handler.go` compose the absolute URL of their images with `c.BaseURL()`,
which Fiber resolves from `X-Forwarded-Host` — and Kong emits it **without** the port
(it sends it separately in `X-Forwarded-Port`). Through the gateway they came out as
`http://localhost/uploads/...` and `next/image` rejected them for an unconfigured
hostname. It was fixed in the backend (`internal/handler/api/baseurl.go`), not in
Kong: **Kong restores its `X-Forwarded-*` headers after running the
plugins**, so neither `request-transformer` nor `preserve_host` fixes it
(both were tried). If another place that uses `c.BaseURL()` shows up, use
`publicBaseURL(c)`.

**`http-log`'s retry parameters live in `queue`.** Placed at the
root of the config, Kong rejects them as `unknown field` and **does not start** (the
container stays `unhealthy` and the whole gateway stops serving). The old
`retry_count` became obsolete in 3.x and warned on every request.

**Redis db 3.** Rate limiting uses database 3 so its keys do not mix with
Asynq's (database 0). If Redis goes down, `fault_tolerant: true` lets traffic through
instead of taking down the API.
