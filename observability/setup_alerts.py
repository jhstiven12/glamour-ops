#!/usr/bin/env python3
"""Creates the OpenSearch Alerting monitors.

The thresholds come from the 11 original Grafana rules, which went through
HyperDX without ever being created. Here they are the source of truth: the
ALERTS list in this file replaces the reference YAML that was being dragged along.

This step was impossible in HyperDX: its self-hosted API returned 500 on
POST /saved-search, so the 11 alerts were only documented and
never came to exist. The OpenSearch API does create them.

Idempotent: it looks the monitor up by name and does a PUT if it already exists.

Usage:
    python3 ops/observability/setup_alerts.py            # create/update
    python3 ops/observability/setup_alerts.py --dry-run  # only show
"""

import argparse
import json
import sys
import urllib.error
import urllib.request

OPENSEARCH_URL = "http://localhost:9200"
INDEX = "logs-glamour-*"

# Each monitor runs every `interval_min` and evaluates the `window_min` window.
#
# `kind` decides how it is evaluated:
#   count      → fires if the number of matching documents exceeds threshold
#   percentile → fires if the duration_ms percentile exceeds threshold (ms)
#
# The legacy alerts on `service:storefront-events` are kept but
# point at the real storefront service; if that service does not emit
# events yet, the monitor simply never fires.
ALERTS = [
    {
        "id": "high-error-rate",
        "title": "Tasa de errores alta (glamour-api)",
        "kind": "count",
        "filter": [{"term": {"service": "glamour-api"}}, {"term": {"level": "error"}}],
        "threshold": 60,
        "interval_min": 5,
        "window_min": 5,
        "severity": "1",
    },
    {
        "id": "api-latency-high",
        "title": "Latencia p95 alta (glamour-api)",
        "kind": "percentile",
        "filter": [{"term": {"service": "glamour-api"}}],
        "percentile": 95.0,
        "threshold": 1500,  # ms — the YAML's 1.5 was in seconds
        "interval_min": 5,
        "window_min": 5,
        "severity": "2",
    },
    {
        "id": "pos-api-5xx",
        "title": "Errores 5xx en POS",
        "kind": "count",
        "filter": [
            {"term": {"service": "glamour-pos"}},
            {"range": {"status": {"gte": 500}}},
        ],
        "threshold": 60,
        "interval_min": 5,
        "window_min": 5,
        "severity": "1",
    },
    {
        "id": "auth-failures-spike",
        "title": "Pico de fallos de autenticación (401/403)",
        "kind": "count",
        "filter": [
            {"terms": {"service": ["glamour-api", "glamour-pos"]}},
            {"terms": {"status": [401, 403]}},
        ],
        "threshold": 60,
        "interval_min": 5,
        "window_min": 5,
        "severity": "2",
    },
    {
        "id": "slow-route",
        "title": "Ruta lenta (p99 > 3s)",
        "kind": "percentile",
        "filter": [{"terms": {"service": ["glamour-api", "glamour-pos"]}}],
        "percentile": 99.0,
        "threshold": 3000,
        "interval_min": 5,
        "window_min": 5,
        "severity": "2",
    },
    {
        "id": "payment-failed-spike",
        "title": "Pico de pagos fallidos",
        "kind": "count",
        "filter": [
            {"match_phrase": {"message": "payment"}},
            {"terms": {"level": ["error", "warn"]}},
        ],
        "threshold": 10,
        "interval_min": 5,
        "window_min": 5,
        "severity": "1",
    },
    {
        "id": "order-drop",
        "title": "Caída de órdenes completadas",
        "kind": "count",
        "filter": [
            {"match_phrase": {"message": "order"}},
            {"terms": {"level": ["error", "warn"]}},
        ],
        "threshold": 20,
        "interval_min": 30,
        "window_min": 30,
        "severity": "1",
    },
    {
        "id": "checkout-errors",
        "title": "Errores en checkout",
        "kind": "count",
        "filter": [
            {"prefix": {"route": "/api/v1/checkout"}},
            {"range": {"status": {"gte": 400}}},
        ],
        "threshold": 5,
        "interval_min": 60,
        "window_min": 60,
        "severity": "2",
    },
    {
        "id": "log-pipeline-silent",
        "title": "Pipeline de logs en silencio (posible caída de Vector)",
        "kind": "count",
        "filter": [{"terms": {"service": ["glamour-api", "glamour-pos"]}}],
        # Replaces the legacy `loki-sink-down` alert, which measured the circuit
        # breaker of the Loki sink (no longer exists). Here the equivalent signal is
        # the absence of logs: if NOTHING arrives in 10 min, the pipeline is broken.
        "threshold": 1,
        "comparison": "below",
        "interval_min": 10,
        "window_min": 10,
        "severity": "1",
    },
    {
        "id": "pii-card-redaction-spike",
        "title": "Redacción de tarjetas detectada",
        "kind": "count",
        "filter": [{"range": {"pii_card_matches": {"gte": 1}}}],
        # Any redacted card is a bug: it means a card number made it
        # all the way to the logs layer. Hence threshold=0.
        #
        # web_vital events are excluded because of a known FALSE POSITIVE:
        # the Core Web Vitals `metric_id` has the shape
        # "v4-1787541240000-8481449704419" and its two numeric segments are
        # 13 digits long, so the card pattern (\d{13,19}) captures them.
        # Without this exclusion the alert would fire on every page load and
        # would be pure noise.
        #
        # The real cause is in glamour-go/pkg/observability/pii.go: the pattern
        # does not validate Luhn. Fixing it there (and in the mirrors in vector.yaml and
        # storefront-next/src/lib/logger.js) would allow removing this exclusion.
        "must_not": [{"match": {"event": "web_vital"}}],
        "threshold": 0,
        "interval_min": 60,
        "window_min": 60,
        "severity": "1",
    },
    {
        "id": "pii-redaction-burst",
        "title": "Ráfaga de redacciones de PII",
        "kind": "count",
        "filter": [{"range": {"pii_redactions": {"gte": 1}}}],
        "threshold": 60,
        "interval_min": 5,
        "window_min": 5,
        "severity": "2",
    },
]


def build_monitor(a):
    """Translates an alert definition into an OpenSearch Alerting monitor."""
    window = f"now-{a['window_min']}m"
    bool_q = {
        "filter": [{"range": {"timestamp": {"gte": window, "lte": "now"}}}] + a["filter"]
    }
    if a.get("must_not"):
        bool_q["must_not"] = a["must_not"]
    query = {"size": 0, "query": {"bool": bool_q}}

    if a["kind"] == "percentile":
        query["aggs"] = {
            "latency": {
                "percentiles": {
                    "field": "duration_ms",
                    "percents": [a["percentile"]],
                }
            }
        }
        pct_key = str(a["percentile"])
        # painless: the value can be null if there were no documents in the window.
        condition = (
            f"def v = ctx.results[0].aggregations.latency.values['{pct_key}']; "
            f"return v != null && v > {a['threshold']};"
        )
    else:
        op = "<" if a.get("comparison") == "below" else ">"
        condition = f"ctx.results[0].hits.total.value {op} {a['threshold']}"

    return {
        "type": "monitor",
        "name": a["title"],
        "monitor_type": "query_level_monitor",
        "enabled": True,
        "schedule": {"period": {"interval": a["interval_min"], "unit": "MINUTES"}},
        "inputs": [{"search": {"indices": [INDEX], "query": query}}],
        "triggers": [
            {
                "query_level_trigger": {
                    "name": f"{a['id']}-trigger",
                    "severity": a["severity"],
                    "condition": {
                        "script": {"source": condition, "lang": "painless"}
                    },
                    # No actions: there is no notification channel configured
                    # locally. The alerts are seen in Dashboards → Alerting.
                    # To notify, add a channel and an `actions` block.
                    "actions": [],
                }
            }
        ],
    }


def api(method, path, body=None):
    url = f"{OPENSEARCH_URL}{path}"
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(
        url, data=data, method=method, headers={"Content-Type": "application/json"}
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status, json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"{}")


def find_existing():
    """Returns {name: id} of the monitors already created."""
    status, body = api(
        "POST",
        "/_plugins/_alerting/monitors/_search",
        {"size": 200, "query": {"match_all": {}}},
    )
    if status != 200:
        return {}
    out = {}
    for h in body.get("hits", {}).get("hits", []):
        name = h.get("_source", {}).get("monitor", {}).get("name") or h.get(
            "_source", {}
        ).get("name")
        if name:
            out[name] = h["_id"]
    return out


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--dry-run", action="store_true")
    args = p.parse_args()

    existing = {} if args.dry_run else find_existing()
    created = updated = failed = 0

    for a in ALERTS:
        mon = build_monitor(a)
        if args.dry_run:
            print(f"  {a['id']:28} {a['title']}")
            continue

        if mon["name"] in existing:
            status, body = api(
                "PUT", f"/_plugins/_alerting/monitors/{existing[mon['name']]}", mon
            )
            verb, ok = "updated", status in (200, 201)
        else:
            status, body = api("POST", "/_plugins/_alerting/monitors", mon)
            verb, ok = "created", status in (200, 201)

        if ok:
            print(f"  ✓ {a['id']:28} {verb}")
            created += verb == "created"
            updated += verb == "updated"
        else:
            print(f"  ✗ {a['id']:28} HTTP {status}: {json.dumps(body)[:220]}")
            failed += 1

    if args.dry_run:
        print(f"\n{len(ALERTS)} alerts (dry-run)")
        return 0

    print(f"\n{created} created, {updated} updated, {failed} failed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
