#!/usr/bin/env python3
"""Seeds demo data into logs-glamour-* to populate the dashboards.

Panels with aggregations (time series, percentiles, top-N) need volume spread
over time to say anything. With only the traffic one generates by hand they
look like a single spike and you cannot tell whether they work.

EVERY seeded document carries `synthetic: true`. That allows:
  - telling it apart from real traffic in Discover  (`not synthetic:true`)
  - deleting it entirely with `--purge`, without touching the real logs

The data mimics the shape of the real logs (same schema as
internal/middleware/logging.go) with plausible distributions: mostly
2xx, a minority of errors, right-skewed latencies and a traffic curve
shaped like a working day.

Usage:
    python3 ops/observability/seed_demo_data.py              # 24h of data
    python3 ops/observability/seed_demo_data.py --hours 72
    python3 ops/observability/seed_demo_data.py --purge      # delete the seeded data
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

# (route, weight, base_latency_ms) per service. The weights decide how
# frequent each route is; the base latency is perturbed per request.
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
    """Working-day curve in Colombia time (UTC-5)."""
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

    # Right-skewed latency: most near the base, long tail.
    latency = max(1, int(random.lognormvariate(0, 0.55) * max(base, 8)))

    # 94% 2xx / 4% 4xx / 2% 5xx. Checkout and payments fail somewhat more.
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

    # 1.5% carry PII redaction, so that dashboard does not come out empty.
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



# ── Business events ────────────────────────────────────────────────────────
#
# HTTP logs are no good for an orders panel: counting requests to
# POST /sales is not counting sales. These events mimic the ones the
# backend emits (component="business") so the panel can be validated with volume.

# (slug, display name, weight). The slug filters reliably; the name is
# what the charts show — "sucursal-1" means nothing to anyone.
BRANCHES = [("sucursal-1", "GARAGOA", 55), ("sucursal-2", "GUATEQUE", 45)]
POS_PAYMENTS = [("cash", 55), ("card", 33), ("transfer", 12)]
# Cashier names: in the ranking an ObjectID identifies nobody.
CASHIERS = ["Ana Rodríguez", "Luis Prieto", "Marcela Gómez", "Diego Cárdenas", "Sofía Ruiz"]
WEB_PAYMENTS = [("wompi", 78), ("mercadopago", 22)]

# Typical ticket: most purchases are 1-3 units of 20-90 thousand COP.
def _ticket():
    lines = random.choices([1, 2, 3, 4], weights=[52, 28, 14, 6], k=1)[0]
    units, subtotal = 0, 0.0
    for _ in range(lines):
        q = random.choices([1, 2, 3], weights=[75, 20, 5], k=1)[0]
        price = random.choice([18000, 25000, 32000, 45000, 58000, 79000, 92000])
        units += q
        subtotal += q * price
    return lines, units, float(subtotal)


def make_pos_sale(ts):
    lines, units, subtotal = _ticket()
    # 12% carry a discount; the rest go at full price.
    discount = round(subtotal * random.choice([0.05, 0.10, 0.15]), 0) if random.random() < 0.12 else 0.0
    total = subtotal - discount
    voided = random.random() < 0.03   # 3% of sales are voided
    return {
        "synthetic": True,
        "timestamp": ts.isoformat().replace("+00:00", "Z"),
        "service": "glamour-pos",
        "env": "development", "release": "dev", "host": "fedora",
        "component": "business",
        "level": "info",
        "event": "pos_sale_void" if voided else "pos_sale",
        "message": "pos_sale_void" if voided else "pos_sale",
        "channel": "pos",
        **dict(zip(("branch", "branch_name"),
                   random.choices([(s_, n) for s_, n, _ in BRANCHES],
                                  weights=[w for _, _, w in BRANCHES], k=1)[0])),
        "order_id": hex_id(24),
        "order_number": f"POS-{ts:%Y%m}-{random.randint(1, 9999):05d}",
        "order_status": "voided" if voided else "completed",
        "payment_method": pick(POS_PAYMENTS),
        "cashier": hex_id(24),
        "cashier_name": random.choice(CASHIERS),
        "total": total, "subtotal": subtotal, "discount": discount,
        "item_count": units, "line_count": lines,
        **({"void_reason": random.choice(["error de cobro", "cliente desistió", "producto equivocado"])} if voided else {}),
    }


def make_online_order(ts):
    lines, units, subtotal = _ticket()
    shipping = random.choice([0, 8000, 12000])
    total = subtotal + shipping
    # Funnel: all are created, ~72% end up paid.
    paid = random.random() < 0.72
    return {
        "synthetic": True,
        "timestamp": ts.isoformat().replace("+00:00", "Z"),
        "service": "glamour-api",
        "env": "development", "release": "dev", "host": "fedora",
        "component": "business",
        "level": "info",
        "event": "order_paid" if paid else "order_created",
        "message": "order_paid" if paid else "order_created",
        "channel": "online",
        # No branch on purpose: a web order has no point of sale.
        # It is labelled as a channel so it shows up next to the POS in the charts.
        "branch_name": "Tienda online",
        "order_id": hex_id(24),
        "order_status": "paid" if paid else "pending",
        "payment_method": pick(WEB_PAYMENTS),
        "total": total, "subtotal": subtotal, "discount": 0.0,
        "item_count": units, "line_count": lines,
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
        raise RuntimeError(f"bulk with errors: {json.dumps(first)[:300]}")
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
    print(f"  ✓ {res.get('deleted', 0)} synthetic documents deleted")
    print("    (the real logs are left intact)")


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--hours", type=int, default=24, help="hours of history (default 24)")
    p.add_argument("--rate", type=int, default=110,
                   help="requests per hour at the peak (default 110)")
    p.add_argument("--purge", action="store_true", help="delete the seeded data and exit")
    args = p.parse_args()

    if args.purge:
        print("Purging synthetic data…")
        purge()
        return 0

    now = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)
    start = now - timedelta(hours=args.hours)
    print(f"Seeding {args.hours}h of data ({start:%Y-%m-%d %H:%M} → {now:%H:%M} UTC)")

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

            # Orders are much less frequent than HTTP requests:
            # ~1 sale every 12 requests keeps a believable ratio.
            if random.random() < 0.08:
                order = make_pos_sale(ts) if random.random() < 0.58 else make_online_order(ts)
                lines.append(json.dumps({"index": {"_index": index}}) + "\n")
                lines.append(json.dumps(order) + "\n")
            if len(lines) >= 2000:
                total += bulk(lines)
                lines = []
    if lines:
        total += bulk(lines)

    # refresh so the dashboards see it immediately
    urllib.request.urlopen(
        urllib.request.Request(f"{OPENSEARCH_URL}/logs-glamour-*/_refresh", method="POST"),
        timeout=60,
    )

    print(f"  ✓ {total} documents seeded")
    print("    marked with synthetic:true — purgeable with --purge")
    print("    in Discover, to see only real traffic: not synthetic:true")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except urllib.error.URLError as e:
        print(f"✗ could not talk to OpenSearch at {OPENSEARCH_URL}: {e}")
        sys.exit(1)
