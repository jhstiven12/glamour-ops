# Kong Gateway — GLAMOUR

Punto de entrada único delante de los dos backends Go. Kong OSS 3.9 en modo
**DB-less**: toda la configuración vive en [`kong.yml`](kong.yml), que se
versiona con el código. No hay Postgres ni estado que respaldar.

```bash
docker compose -f ops/gateway/docker-compose.yml up -d
```

| Endpoint | Puerto | Para qué |
|---|---|---|
| Proxy | `http://localhost:8000` | Punto de entrada de la API y del POS |
| Admin API | `http://127.0.0.1:8001` | Inspección (en DB-less es de solo lectura) |
| Status | `http://localhost:8100` | `/status` y `/metrics` |

Lo levanta `./start.sh` junto al resto del stack (aparece en `status` y en
`health` como `gateway`). Los puertos directos (`6010`, `6001`) **siguen
abiertos**, así que siempre se puede depurar sin el gateway de por medio.

**Quién enruta por él hoy:** los **tres frontends** (storefront, admin-panel y
pos-frontend) en el modo gateway, y el stack contenerizado. El dev nativo
(`ops/native.sh`) va directo a los puertos; con `REQUIRE_GATEWAY=true` esos
puertos rechazan todo lo que no pase por Kong.

## Mapa de rutas

```
http://localhost:8000/api/v1/…    →  glamour-api  (host:6010)
http://localhost:8000/feed|/sitemap.xml|/robots.txt|/uploads|/health
                                  →  glamour-api  (host:6010)
http://localhost:8000/pos/…       →  glamour-pos  (host:6001, sin el prefijo)
```

Los backends corren **nativos** en el host (systemd / `start.sh`), no en Docker;
por eso cada servicio apunta a `host.docker.internal`.

## Modelo de autorización: deny-by-default

**Toda ruta exige JWT salvo las que `kong.yml` abre a propósito.** El catch-all
de cada servicio (`/api/v1`, `/pos`) lleva `jwt`; las excepciones son rutas con
`methods` y regex anclados, que Kong prefiere porque casan más campos.

La autorización de la API es **por método**: `/api/v1/products` es público en
GET y admin en POST. Por eso las rutas abiertas declaran el método: un POST al
mismo path no las casa y cae en el catch-all con JWT.

| Nivel | En Go | En Kong |
|---|---|---|
| pública | handler sin `Protect`/`OptionalAuth` | ruta sin `jwt` (`api-publica-get`, `api-publica-post`, `pos-public`) |
| opcional | `OptionalAuth` | `jwt` + `anonymous: anonimo` (`api-opcional-*`, `api-checkout`) |
| protegida | `Protect`, `POSAuthenticate*` | catch-all con `jwt` |

**Contrato verificado por test.** `glamour-go/internal/router/gateway_contract_test.go`
monta los routers de Go, clasifica sus ~278 rutas *ejecutándolas* y falla si
alguna no casa con el nivel que le da `kong.yml` (ruta protegida abierta en Kong,
o pública bloqueada). También exige que todo `jwt` use `kid` y vida máxima, y
que cualquier `request-transformer` de ruta repita el secreto del gateway.
**Ruta nueva en Go ⇒ `go test ./internal/router/`.**

### Qué valida el gateway

- **plugin `jwt`**: firma (clave buscada por el `kid` de la cabecera), `exp`, y
  `maximum_expiration: 3600` — un token que viva más de 1 h se rechaza.
- **`post-function` por servicio** (sandbox Lua): `iss`, `iat` no futuro, y que
  `azp`/`aud` sea una app permitida *para ese servicio*:
  - API: `glamour-store`, `glamour-admin-panel`, `pos-backend-svc`
  - POS: `glamour-pos`, `glamour-admin-panel`

  Todas las apps de Authentik firman con la misma clave: sin esto, un token del
  POS valía en la API de la tienda. En rutas opcionales, un token presente pero
  inválido se rechaza (igual que `OptionalAuth`). `?token=` en la URL se
  rechaza salvo en el SSE de inventario.
- `nbf` **no** se exige en Kong: Authentik no lo emite y el plugin exige que todo
  claim listado exista. Go lo valida cuando viene.

**Go repite todo** (defensa en profundidad: `OIDC_ALLOWED_CLIENTS`,
`OIDC_ALLOWED_CLIENTS_POS`) y además decide el rol, que vive en Mongo. Las
escrituras del POS exigen además un token de la app de la caja: un token del
panel admin solo lee.

### Nada llega al backend sin pasar por aquí

Kong añade `X-Gateway-Auth: <secreto>` a toda petición (request-transformer con
`replace` + `add`: pisa lo que mande el cliente). Con `REQUIRE_GATEWAY=true` los
backends responden 403 a lo que no lo traiga; solo `/health` desde loopback
queda abierto (start.sh).

- El secreto vive en `ops/gateway/.env` (ignorado por git) y el mismo valor en
  `glamour-go/.env`. Generarlo: `openssl rand -hex 32`.
- `kong.yml` es una **plantilla** con `__GATEWAY_SHARED_SECRET__`: `render.sh`
  la materializa en `/tmp/kong.yml` dentro del contenedor antes de arrancar y
  antes de cada `kong reload`. No pegar el secreto en `kong.yml`.
- **Dev nativo** (`ops/native.sh`) va directo a :6010/:6001, así que ahí
  `REQUIRE_GATEWAY=false`. El compose contenerizado lo pone en `true`.

### Vida de los tokens

| App | Access | Renovación |
|---|---|---|
| tienda (`glamour-store`) | 10 min | refresh token (7 d), rotado en cada uso |
| admin (`glamour-admin-panel`) | 10 min | refresh token (10 h), rotado en cada uso |
| caja (`glamour-pos`) | 15 min | sesión propia del backend POS (12 h) en cookie HttpOnly |

Authentik **no emite refresh token en el password grant** del PIN (lo atiende
como client_credentials, `providers/oauth2/views/token.py`). Por eso la caja
tiene su propia sesión: `POST /pos/auth/refresh` y `/pos/auth/logout` se
autentican con la cookie `glamour_pos_refresh` (HttpOnly, SameSite=Strict,
guardada en Redis como hash, rotada en cada uso; reusar una ya consumida revoca
la sesión entera) y piden a Authentik un access token nuevo con la App password
del cajero.

Un access token revocado **sigue siendo válido hasta su `exp`**: un JWT se valida
sin consultar al IdP. La vida corta es la mitigación real.

### Rotación de la clave de Authentik

El plugin `jwt` de Kong OSS no lee JWKS remotos (eso es `openid-connect`,
Enterprise), así que las claves van incrustadas en `kong.yml`, **una credencial
por `kid`**. `sync-jwks.sh` las mantiene:

```bash
./sync-jwks.sh            # baja el JWKS de cada app y actualiza kong.yml
./sync-jwks.sh --reload   # además recarga Kong, SOLO si algo cambió
./sync-jwks.sh --prune    # retira claves que el IdP ya no publica
```

Nunca borra una clave sin `--prune`: tras una rotación conviven la vieja y la
nueva, y los tokens firmados con cualquiera validan. Runbook:

1. Authentik emite el certificado nuevo y lo asigna a los providers.
2. El timer (abajo) lo sincroniza en ≤15 min; Kong acepta ambas claves.
3. Pasada 1 h (vida máxima de un token), `./sync-jwks.sh --prune --reload`.

Timer de systemd (archivos incluidos, se instalan a mano):

```bash
sudo cp glamour-sync-jwks.service glamour-sync-jwks.timer /etc/systemd/system/
sudo systemctl daemon-reload && sudo systemctl enable --now glamour-sync-jwks.timer
```

Go no necesita nada: `keyfunc` refresca el JWKS cada hora y ante un `kid`
desconocido.

### Verificación

```bash
ops/tests/gateway-authz.sh            # matriz de autorización contra :8000
DIRECTO=1 ops/tests/gateway-authz.sh  # + bypass (requiere REQUIRE_GATEWAY=true)
```

Distingue quién rechazó por `X-Kong-Upstream-Latency`: si falta, la petición no
llegó al backend.

## Observabilidad

- **Métricas** — plugin `prometheus` en `:8100/metrics`. Lo recoge **Vector**
  (`app_metrics`), igual que hace con los backends Go, y las empuja a Prometheus
  por `remote_write`. Prometheus aquí no scrapea por su cuenta.
- **Logs por petición** — plugin `http-log` → Vector `:9880/kong` →
  `kong_access_normalize` → misma redacción de PII y mismo índice
  `logs-glamour-*` que el resto. Quedan correlacionados con los del backend por
  `transaction_id`, e incluyen `duration_ms` (total) y `gateway_ms` (lo que
  añade Kong), que juntos dicen si una ruta lenta lo es por el gateway o por el
  backend.
- **Logs internos** — plugin `opentelemetry` → Vector `:4318/v1/logs`. Cubre lo
  que Kong escribe en su `error_log` (arranque, avisos, fallos de plugin). No
  sustituye al anterior: una petición correcta no escribe nada ahí.
- **Trazas** — ver abajo. Las tres señales del gateway están conectadas.

### Trazas

Plugin `opentelemetry` → Data Prepper, que es quien produce los índices
`otel-v1-apm-span-*` que exige Trace Analytics de OpenSearch. Su
`otel_trace_source` habla gRPC y este plugin solo OTLP/HTTP, así que se activó
`unframed_requests: true` en
`ops/observability/data-prepper/pipelines.yaml`: acepta el POST protobuf en el
mismo puerto, en la ruta del servicio gRPC (de ahí la URL larga del
`traces_endpoint`). Los backends Go siguen usando gRPC contra ese mismo source.

Con la propagación W3C por defecto, el `traceparent` que inyecta Kong lo
continúa el tracer del backend: **una sola traza gateway → API**, verificado con
spans de `glamour-kong` y `glamour-api` compartiendo `traceId`.

**Si las trazas dejan de aparecer, mira primero `KONG_TRACING_INSTRUMENTATIONS`.**
Viene apagado por defecto: sin él, el plugin no tiene spans que exportar y el
`traces_endpoint` queda mudo **sin un solo error en el log**. Está puesto en
`all` con `KONG_TRACING_SAMPLING_RATE=1.0` (en producción se baja).

Al consultar en OpenSearch, `serviceName` y `service` son campos analizados: un
`term` con `"glamour-kong"` devuelve cero. Usa `match`.

## Los frontends — migrados

Los tres enrutan por el gateway. En los dos paneles el cambio está en el proxy
de Vite (en dev las variables `VITE_*` no se usan); el storefront no tiene
proxy, así que va por `.env.local`.

| Frontend | Dónde | Detalle |
|---|---|---|
| admin-panel | `vite.config.js` + `.env` | `/api/main` y `/api/pos` → `:8000`; `/api/pos` reescribe a `/pos`. Se añadió un proxy `/uploads`. |
| pos-frontend | `vite.config.js` | Igual, más `/main-assets`. El login por PIN depende de la regex pública del POS. |
| storefront-next | `.env.local` | `NEXT_PUBLIC_API_URL` y `NEXT_PUBLIC_IMAGE_HOST` → `:8000`. Cubre navegador y SSR (`src/lib/env.js` cae a la pública si no hay `API_URL`). |

Revertir cualquiera es devolver su `target` / variable al puerto directo.

**Ojo con `next.config.mjs`:** de `NEXT_PUBLIC_IMAGE_HOST` derivan tanto el
`remotePattern` de `next/image` como el rewrite de `/uploads`, y ese fichero se
evalúa **al arrancar**. Cambiar `.env.local` no basta: hay que reiniciar Next o
las imágenes siguen saliendo por el puerto viejo y el optimizador responde 400.

### Verificado de punta a punta

Además del smoke de rutas, se ejecutaron los dos flujos de escritura completos
**a través del gateway**, con reverso:

- **Venta POS** — sesión de caja → venta (folio `POS-202609-00001`, 89 000) →
  stock de sucursal-1 78 → 77 → kárdex registra "Venta POS" → anulación → stock
  de vuelta a 78.
- **Checkout online** — pedido creado (97 000, `pending`, sin reserva porque
  `RESERVE_UNPAID_ONLINE` está desactivado) → cancelado.

El stock quedó **idéntico al inicial**. Los registros de la venta anulada y del
pedido cancelado permanecen, como debe ser: son inmutables, no se borran.

No se pudo comprobar el correo del pedido: Mailpit no estaba levantado.

### Pagos con el mock de Wompi

El webhook del mock entra **por el gateway**
(`WOMPI_MOCK_WEBHOOK_URL=http://host.docker.internal:8000/api/v1/payments/webhook`,
en `ops/docker-compose.yml`), que es por donde llegaría el de Wompi real: la
ruta es pública dentro del catch-all, y así el evento queda en las trazas y en
el log de acceso. Antes apuntaba a `glamour-api:6010`, un contenedor que no
existe porque el API corre nativo.

Flujo verificado de punta a punta, ambos caminos:

- **Aprobado** — pedido → `/payments/initiate` → aprobar en el mock → webhook
  200 → pedido `pending → paid` con `paidAt` y `wompiTransactionId`, y stock
  descontado (78 → 77). Al cancelarlo, `fulfillmentRestocked: true` y el stock
  vuelve a 78.
- **Rechazado** — mismo flujo con `/checkout/decline` → pedido `cancelled`, sin
  `paidAt` y sin tocar el stock.

Para reproducirlo, la URL de checkout que devuelve `initiate` se convierte en la
acción del usuario cambiando `/checkout?` por `/checkout/approve?` (o
`/checkout/decline?`).

### Smoke de rutas

20 comprobaciones en verde: las páginas de la tienda (home, catálogo, kits,
carrito, checkout, favoritos, blog, PDP real), el admin (dashboard, usuarios,
ventas POS con el fallback de admin-token), la caja (operadores y sucursales sin
token, login por PIN, perfil, búsqueda, sesión activa) y el corte de Kong ante
un token ausente o adulterado.

**Sin probar, a propósito:** crear una venta en el POS y completar un checkout.
Ambas escriben en inventario y kárdex; quedan para una prueba manual.

## Llevarlo a producción

Nada de esto hace falta en dev: el compose trae defaults seguros y `.env.example`
documenta las variables. Lo que hay que revisar antes de exponerlo:

1. **IPs reales.** `KONG_TRUSTED_IPS` con el rango del balanceador y solo
   entonces `KONG_REAL_IP_HEADER=X-Forwarded-For`. Sin lo primero, el rate
   limiting cuenta a todos bajo la IP del LB; con lo segundo pero sin lo
   primero, cualquiera falsifica su origen y esquiva el límite.
2. **El `iss` del consumidor.** En `kong.yml` es `http://localhost:9000/`, que
   es el emisor de Authentik en dev. Con un dominio real hay que cambiarlo (y
   volver a correr `sync-jwks.sh`), o todo endpoint protegido dará 401.
3. **Muestreo de trazas.** `KONG_TRACING_SAMPLING_RATE=1.0` está bien en dev;
   en producción es caro.
4. **Admin API.** Ya escucha solo en loopback. En DB-less no puede cambiar la
   config, pero sí revela rutas, plugins y la clave del consumidor.
5. **HTTPS.** El proxy solo escucha en claro (`:8000`). Con TLS terminado en el
   balanceador basta; si termina en Kong, hay que añadir el listener 8443 y sus
   certificados.
6. **Límites.** Los actuales están calibrados para desarrollo (catálogo
   6000/min, checkout 30/min, login POS 60/min). Con IPs reales se pueden bajar
   bastante.

## Gotchas

**El rate limit por IP es efectivamente global en local.** El contador es
`limit_by: ip`, pero el tráfico entra por `docker-proxy`, que hace SNAT: Kong ve
`10.0.5.1` (el gateway del bridge) para todo lo que salga del host, así que todos
los navegadores del equipo comparten los 600/min. En producción, detrás de un
balanceador real, se arregla con:

```
KONG_TRUSTED_IPS=<cidr del balanceador>
KONG_REAL_IP_HEADER=X-Forwarded-For
```

**El límite del gateway no sustituye a los del backend.** Los finos siguen en Go
—login por PIN 0.2/s por IP+usuario, checkout 1/s, pagos 2/s— porque son por
usuario y leen el body, algo que Kong no puede replicar. Los 600/min son un techo
contra scraping, no una defensa de credenciales.

**`strip_path` quita todo el prefijo que casó, no solo `/pos`.** Con paths
literales y `strip_path: true`, `/pos/auth/operators` llegaba al backend como
`/` y devolvía 404. Por eso las rutas públicas del POS van como regex con
captura y es `request-transformer` quien reconstruye la URI. Cualquier ruta nueva
bajo `/pos` que necesite ser pública tiene que seguir ese mismo patrón.

**El SSE de inventario no funciona, y no es cosa del gateway.**
`response_buffering: false` está puesto en `api-inventory-events`, que es lo que
Kong necesita para no retener el stream. Pero al probarlo con un cambio de stock
real, `/api/v1/inventory/events` **no emite nada — ni el handshake
`event: connected`, ni las cabeceras— tampoco en acceso directo a `:6010`**. El
sospechoso es `app.Use(compress.New())` (`cmd/api/main.go:235`), global e
incompatible con el `SetBodyStreamWriter` del handler. Es un bug preexistente
del backend: hasta arreglarlo, la config de Kong para SSE no se puede validar de
verdad.

**El CORS del gateway tiene que listar TODAS las cabeceras propias.** Los tres
frontends añaden `X-Request-Id` y `X-Session-Id` en cada petición (interceptores
de axios/fetch, para correlacionar con los logs de cliente) y `Idempotency-Key`
en el checkout. Si falta una en `config.headers` del plugin `cors`, el navegador
tumba el **preflight** y la petición no llega a salir: la tienda se queda sin
catálogo, banners ni categorías, con `Request header field ... is not allowed`.

Se coló en la migración porque **`curl` no dispara preflight**: todas las
pruebas de línea de comandos pasaban en verde mientras el navegador estaba roto.
Al añadir una cabecera propia en cualquier frontend, hay que añadirla aquí.
Para probarlo sin navegador, un `OPTIONS` con `Origin` y
`Access-Control-Request-Headers`.

**El backend construía URLs con el host sin puerto.** `hero_slide_handler.go` y
`banner_handler.go` componen la URL absoluta de sus imágenes con `c.BaseURL()`,
que Fiber resuelve desde `X-Forwarded-Host` — y Kong la emite **sin** el puerto
(lo manda aparte en `X-Forwarded-Port`). A través del gateway salían como
`http://localhost/uploads/...` y `next/image` las rechazaba por hostname no
configurado. Se arregló en el backend (`internal/handler/api/baseurl.go`), no en
Kong: **Kong repone sus cabeceras `X-Forwarded-*` después de ejecutar los
plugins**, así que ni `request-transformer` ni `preserve_host` lo corrigen
(ambos se probaron). Si aparece otro sitio que use `c.BaseURL()`, usar
`publicBaseURL(c)`.

**Los parámetros de reintento de `http-log` viven en `queue`.** Puestos en la
raíz del config, Kong los rechaza como `unknown field` y **no arranca** (el
contenedor queda `unhealthy` y el gateway entero deja de servir). El antiguo
`retry_count` quedó obsoleto en 3.x y avisaba en cada request.

**Redis db 3.** El rate limiting usa la base 3 para no mezclar sus llaves con las
de Asynq (base 0). Si Redis cae, `fault_tolerant: true` deja pasar el tráfico en
vez de tumbar la API.
