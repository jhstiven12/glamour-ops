#!/usr/bin/env python3
"""Siembra datos de demostración en logs-glamour-* para poblar los dashboards.

Los paneles con agregaciones (series temporales, percentiles, top-N) necesitan
volumen repartido en el tiempo para decir algo. Con sólo el tráfico que uno
genera a mano se ven como un pico único y no se aprecia si funcionan.

TODO documento sembrado lleva `synthetic: true`. Eso permite:
  - distinguirlo del tráfico real en Discover  (`not synthetic:true`)
  - borrarlo por completo con `--purge`, sin tocar los logs de verdad

Los datos imitan la forma de los logs reales (mismo esquema que
internal/middleware/logging.go) con distribuciones plausibles: mayoría de
2xx, una minoría de errores, latencias sesgadas a la derecha y una curva de
tráfico con forma de jornada laboral.

Uso:
    python3 ops/observability/seed_demo_data.py              # 24h de datos
    python3 ops/observability/seed_demo_data.py --hours 72
    python3 ops/observability/seed_demo_data.py --purge      # borrar lo sembrado
"""

import argparse
import json
import random
import sys
import urllib.error
import urllib.request
import uuid
from datetime import datetime, timedelta, timezone

OPENSEARCH_URL = "http://localhost:9200"

# (ruta, peso, latencia_base_ms) por servicio. Los pesos deciden qué tan
# frecuente es cada ruta; la latencia base se perturba por petición.
ROUTES = {
    "glamour-api": [
        ("/api/v1/products", 30, 45),
        ("/api/v1/brands", 18, 20),
        ("/api/v1/categories", 14, 18),
        ("/api/v1/products/featured", 10, 60),
        ("/api/v1/search", 9, 110),
        ("/api/v1/cart", 7, 30),
        ("/api/v1/checkout", 4, 220),
        ("/api/v1/orders", 4, 130),
        ("/api/v1/payments/initiate", 2, 340),
        ("/api/v1/users", 2, 25),
    ],
    "glamour-pos": [
        ("/products", 34, 35),
        ("/sales", 22, 160),
        ("/sessions", 12, 40),
        ("/inventory/summary", 12, 90),
        ("/pos-customers", 10, 30),
        ("/auth/login", 10, 210),
    ],
    "storefront-next": [
        ("/", 30, 0),
        ("/coleccion/maquillaje", 20, 0),
        ("/producto", 20, 0),
        ("/carrito", 12, 0),
        ("/checkout", 10, 0),
        ("/cuenta/fidelizacion", 8, 0),
    ],
}

SERVICE_WEIGHTS = [("glamour-api", 62), ("glamour-pos", 20), ("storefront-next", 18)]
METHODS = [("GET", 78), ("POST", 16), ("PUT", 4), ("DELETE", 2)]

UA = [
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0.0.0 Safari/537.36",
    "Mozilla/5.0 (iPhone; CPU iPhone OS 18_1 like Mac OS X) AppleWebKit/605.1.15 Mobile/15E148",
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/130.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 Chrome/131.0.0.0",
]


def pick(weighted):
    total = sum(w for _, w in weighted)
    r = random.uniform(0, total)
    acc = 0
    for item, w in weighted:
        acc += w
        if r <= acc:
            return item
    return weighted[-1][0]


def hex_id(n):
    return "".join(random.choice("0123456789abcdef") for _ in range(n))


def traffic_weight(hour_utc):
    """Curva de jornada laboral en hora de Colombia (UTC-5)."""
    h = (hour_utc - 5) % 24
    if 9 <= h <= 21:
        return 1.0 if 11 <= h <= 20 else 0.65
    if 7 <= h < 9 or 21 < h <= 23:
        return 0.35
    return 0.08


def make_doc(ts, service):
    route, _, base = random.choices(
        ROUTES[service], weights=[w for _, w, _ in ROUTES[service]], k=1
    )[0]

    # Latencia sesgada a la derecha: la mayoría cerca de la base, cola larga.
    latency = max(1, int(random.lognormvariate(0, 0.55) * max(base, 8)))

    # 94% 2xx / 4% 4xx / 2% 5xx. Checkout y pagos fallan algo más.
    roll = random.random()
    risky = route in ("/api/v1/checkout", "/api/v1/payments/initiate", "/sales")
    if roll < (0.05 if risky else 0.02):
        status = random.choice([500, 502, 503])
        level = "error"
    elif roll < (0.11 if risky else 0.06):
        status = random.choice([400, 401, 403, 404, 409, 422])
        level = "warn"
    else:
        status = random.choice([200, 200, 200, 201, 204])
        level = "info"

    doc = {
        "synthetic": True,
        "timestamp": ts.isoformat().replace("+00:00", "Z"),
        "service": service,
        "env": "development",
        "release": "dev",
        "host": "fedora",
        "component": "http",
        "level": level,
        "message": "request.completed",
        "route": route,
        "method": pick(METHODS),
        "url": route,
        "status": status,
        "duration_ms": latency,
        "response_time_ms": round(latency + random.random(), 3),
        "bytes_sent": random.randint(200, 40000),
        "request_size": random.choice([0, 0, 0, random.randint(50, 3000)]),
        "transaction_id": str(uuid.uuid4()),
        "user_agent": random.choice(UA),
        "content_type": "application/json",
        "ip": f"10.0.{random.randint(0,4)}.{random.randint(2,254)}",
        "trace_id": hex_id(32),
        "span_id": hex_id(16),
    }

    # Un 1.5% arrastra redacción de PII, para que ese dashboard no salga vacío.
    if random.random() < 0.015:
        kinds = random.choice([["email"], ["email", "key"], ["card"], ["key"]])
        doc["message"] = "request.completed [REDACTED]"
        doc["pii_redaction_kinds"] = kinds
        doc["pii_email_matches"] = 1 if "email" in kinds else 0
        doc["pii_card_matches"] = 1 if "card" in kinds else 0
        doc["pii_key_matches"] = 1 if "key" in kinds else 0
        doc["pii_redactions"] = sum(
            doc[k] for k in ("pii_email_matches", "pii_card_matches", "pii_key_matches")
        )
    return doc



# ── Eventos de negocio ─────────────────────────────────────────────────────
#
# Los logs HTTP no sirven para un panel de pedidos: contar peticiones a
# POST /sales no es contar ventas. Estos eventos imitan los que emite el
# backend (component="business") para poder validar el panel con volumen.

# (slug, nombre visible, peso). El slug filtra de forma estable; el nombre es
# lo que se muestra en las gráficas — "sucursal-1" no le dice nada a nadie.
SUCURSALES = [("sucursal-1", "GARAGOA", 55), ("sucursal-2", "GUATEQUE", 45)]
PAGOS_POS = [("cash", 55), ("card", 33), ("transfer", 12)]
# Nombres de cajero: en el ranking un ObjectID no identifica a nadie.
CAJEROS = ["Ana Rodríguez", "Luis Prieto", "Marcela Gómez", "Diego Cárdenas", "Sofía Ruiz"]
PAGOS_WEB = [("wompi", 78), ("mercadopago", 22)]

# Ticket típico: la mayoría de compras son de 1-3 unidades de 20-90 mil COP.
def _ticket():
    lineas = random.choices([1, 2, 3, 4], weights=[52, 28, 14, 6], k=1)[0]
    unidades, subtotal = 0, 0.0
    for _ in range(lineas):
        q = random.choices([1, 2, 3], weights=[75, 20, 5], k=1)[0]
        precio = random.choice([18000, 25000, 32000, 45000, 58000, 79000, 92000])
        unidades += q
        subtotal += q * precio
    return lineas, unidades, float(subtotal)


def make_pos_sale(ts):
    lineas, unidades, subtotal = _ticket()
    # Un 12% lleva descuento; el resto va a precio pleno.
    descuento = round(subtotal * random.choice([0.05, 0.10, 0.15]), 0) if random.random() < 0.12 else 0.0
    total = subtotal - descuento
    anulada = random.random() < 0.03   # 3% de las ventas se anulan
    return {
        "synthetic": True,
        "timestamp": ts.isoformat().replace("+00:00", "Z"),
        "service": "glamour-pos",
        "env": "development", "release": "dev", "host": "fedora",
        "component": "business",
        "level": "info",
        "event": "pos_sale_void" if anulada else "pos_sale",
        "message": "pos_sale_void" if anulada else "pos_sale",
        "channel": "pos",
        **dict(zip(("branch", "branch_name"),
                   random.choices([(s_, n) for s_, n, _ in SUCURSALES],
                                  weights=[w for _, _, w in SUCURSALES], k=1)[0])),
        "order_id": hex_id(24),
        "order_number": f"POS-{ts:%Y%m}-{random.randint(1, 9999):05d}",
        "order_status": "voided" if anulada else "completed",
        "payment_method": pick(PAGOS_POS),
        "cashier": hex_id(24),
        "cashier_name": random.choice(CAJEROS),
        "total": total, "subtotal": subtotal, "discount": descuento,
        "item_count": unidades, "line_count": lineas,
        **({"void_reason": random.choice(["error de cobro", "cliente desistió", "producto equivocado"])} if anulada else {}),
    }


def make_online_order(ts):
    lineas, unidades, subtotal = _ticket()
    envio = random.choice([0, 8000, 12000])
    total = subtotal + envio
    # Embudo: se crean todos, ~72% terminan pagados.
    pagado = random.random() < 0.72
    return {
        "synthetic": True,
        "timestamp": ts.isoformat().replace("+00:00", "Z"),
        "service": "glamour-api",
        "env": "development", "release": "dev", "host": "fedora",
        "component": "business",
        "level": "info",
        "event": "order_paid" if pagado else "order_created",
        "message": "order_paid" if pagado else "order_created",
        "channel": "online",
        # Sin sucursal a propósito: un pedido web no tiene punto de venta.
        # Se etiqueta como canal para que aparezca junto al POS en las gráficas.
        "branch_name": "Tienda online",
        "order_id": hex_id(24),
        "order_status": "paid" if pagado else "pending",
        "payment_method": pick(PAGOS_WEB),
        "total": total, "subtotal": subtotal, "discount": 0.0,
        "item_count": unidades, "line_count": lineas,
    }


def bulk(lines):
    body = "".join(lines).encode()
    req = urllib.request.Request(
        f"{OPENSEARCH_URL}/_bulk",
        data=body,
        method="POST",
        headers={"Content-Type": "application/x-ndjson"},
    )
    with urllib.request.urlopen(req, timeout=120) as r:
        res = json.loads(r.read())
    if res.get("errors"):
        first = next(
            (i["index"]["error"] for i in res["items"] if i["index"].get("error")), None
        )
        raise RuntimeError(f"bulk con errores: {json.dumps(first)[:300]}")
    return len(lines) // 2


def purge():
    req = urllib.request.Request(
        f"{OPENSEARCH_URL}/logs-glamour-*/_delete_by_query?refresh=true&conflicts=proceed",
        data=json.dumps({"query": {"term": {"synthetic": True}}}).encode(),
        method="POST",
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=300) as r:
        res = json.loads(r.read())
    print(f"  ✓ {res.get('deleted', 0)} documentos sintéticos borrados")
    print("    (los logs reales quedan intactos)")


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--hours", type=int, default=24, help="horas de historia (default 24)")
    p.add_argument("--rate", type=int, default=110,
                   help="peticiones por hora en el pico (default 110)")
    p.add_argument("--purge", action="store_true", help="borrar lo sembrado y salir")
    args = p.parse_args()

    if args.purge:
        print("Purgando datos sintéticos…")
        purge()
        return 0

    now = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)
    start = now - timedelta(hours=args.hours)
    print(f"Sembrando {args.hours}h de datos ({start:%Y-%m-%d %H:%M} → {now:%H:%M} UTC)")

    total = 0
    lines = []
    for h in range(args.hours):
        hour_start = start + timedelta(hours=h)
        n = int(args.rate * traffic_weight(hour_start.hour))
        for _ in range(n):
            ts = hour_start + timedelta(seconds=random.randint(0, 3599),
                                        milliseconds=random.randint(0, 999))
            service = pick(SERVICE_WEIGHTS)
            doc = make_doc(ts, service)
            index = f"logs-glamour-{ts:%Y.%m.%d}"
            lines.append(json.dumps({"index": {"_index": index}}) + "\n")
            lines.append(json.dumps(doc) + "\n")

            # Los pedidos son mucho menos frecuentes que las peticiones HTTP:
            # ~1 venta cada 12 requests mantiene una proporción creíble.
            if random.random() < 0.08:
                pedido = make_pos_sale(ts) if random.random() < 0.58 else make_online_order(ts)
                lines.append(json.dumps({"index": {"_index": index}}) + "\n")
                lines.append(json.dumps(pedido) + "\n")
            if len(lines) >= 2000:
                total += bulk(lines)
                lines = []
    if lines:
        total += bulk(lines)

    # refresh para que los dashboards lo vean de inmediato
    urllib.request.urlopen(
        urllib.request.Request(f"{OPENSEARCH_URL}/logs-glamour-*/_refresh", method="POST"),
        timeout=60,
    )

    print(f"  ✓ {total} documentos sembrados")
    print("    marcados con synthetic:true — purgables con --purge")
    print("    en Discover, para ver sólo tráfico real: not synthetic:true")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except urllib.error.URLError as e:
        print(f"✗ no se pudo hablar con OpenSearch en {OPENSEARCH_URL}: {e}")
        sys.exit(1)
