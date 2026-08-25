#!/usr/bin/env python3
"""Crea los monitors de OpenSearch Alerting.

Los umbrales vienen de las 11 reglas de Grafana originales, que pasaron por
HyperDX sin llegar a crearse nunca. Aquí son la fuente de verdad: la lista
ALERTAS de este archivo reemplaza al YAML de referencia que se arrastraba.

Este paso era imposible en HyperDX: su API self-hosted devolvía 500 en
POST /saved-search, así que las 11 alertas quedaron sólo documentadas y
nunca llegaron a existir. La API de OpenSearch sí las crea.

Idempotente: busca el monitor por nombre y hace PUT si ya existe.

Uso:
    python3 ops/observability/setup_alerts.py            # crear/actualizar
    python3 ops/observability/setup_alerts.py --dry-run  # sólo mostrar
"""

import argparse
import json
import sys
import urllib.error
import urllib.request

OPENSEARCH_URL = "http://localhost:9200"
INDEX = "logs-glamour-*"

# Cada monitor corre cada `interval_min` y evalúa la ventana `window_min`.
#
# `kind` decide cómo se evalúa:
#   count      → dispara si el nº de documentos que matchean supera threshold
#   percentile → dispara si el percentil de duration_ms supera threshold (ms)
#
# Las alertas legacy sobre `service:storefront-events` se conservan pero
# apuntan al servicio real del storefront; si ese servicio aún no emite
# eventos, el monitor simplemente nunca dispara.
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
        "threshold": 1500,  # ms — el 1.5 del YAML estaba en segundos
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
        # Reemplaza a la alerta legacy `loki-sink-down`, que medía el circuit
        # breaker del sink Loki (ya inexistente). Aquí la señal equivalente es
        # la ausencia de logs: si no llega NADA en 10 min, el pipeline está roto.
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
        # Cualquier tarjeta redactada es un bug: significa que un número de
        # tarjeta llegó hasta la capa de logs. Por eso threshold=0.
        #
        # Se excluyen los eventos web_vital por un FALSO POSITIVO conocido:
        # el `metric_id` de Core Web Vitals tiene forma
        # "v4-1787541240000-8481449704419" y sus dos segmentos numéricos son
        # de 13 dígitos, así que el patrón de tarjeta (\d{13,19}) los captura.
        # Sin esta exclusión la alerta dispararía en cada carga de página y
        # sería ruido puro.
        #
        # La causa real está en glamour-go/pkg/observability/pii.go: el patrón
        # no valida Luhn. Arreglarlo allí (y en el espejo de vector.yaml y
        # storefront-next/src/lib/logger.js) permitiría quitar esta exclusión.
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
    """Traduce una definición de alerta a un monitor de OpenSearch Alerting."""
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
        # painless: el valor puede ser null si no hubo documentos en la ventana.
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
                    # Sin acciones: no hay canal de notificación configurado en
                    # local. Las alertas se ven en Dashboards → Alerting.
                    # Para notificar, añadir un channel y un bloque `actions`.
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
    """Devuelve {nombre: id} de los monitors ya creados."""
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
            verb, ok = "actualizado", status in (200, 201)
        else:
            status, body = api("POST", "/_plugins/_alerting/monitors", mon)
            verb, ok = "creado", status in (200, 201)

        if ok:
            print(f"  ✓ {a['id']:28} {verb}")
            created += verb == "creado"
            updated += verb == "actualizado"
        else:
            print(f"  ✗ {a['id']:28} HTTP {status}: {json.dumps(body)[:220]}")
            failed += 1

    if args.dry_run:
        print(f"\n{len(ALERTS)} alertas (dry-run)")
        return 0

    print(f"\n{created} creadas, {updated} actualizadas, {failed} con error")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
