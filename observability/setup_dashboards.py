#!/usr/bin/env python3
"""Crea los dashboards de GLAMOUR en OpenSearch Dashboards.

Reemplaza los 10 dashboards de Grafana (ya eliminados) y los que
quedaron a medias en HyperDX, donde eran tiles de tipo `search` en vez de
agregaciones reales — el README del stack viejo lo admitía: "el JSON de
Grafana no mapea 1:1 al schema de HyperDX v2".

Aquí cada panel es una agregación de verdad sobre logs-glamour-*.

Se omite `glamour-sink`: medía el circuit breaker del sink Loki, que ya no
existe. Su reemplazo es la alerta `log-pipeline-silent` de setup_alerts.py.
Las métricas (RPS, latencia por PromQL) viven en Prometheus y se consultan
desde la sección Metrics de OSD con el datasource `glamour-prometheus`.

Idempotente: IDs deterministas + overwrite=true.

Uso:
    python3 ops/observability/setup_dashboards.py
"""

import json
import sys
import urllib.error
import urllib.request

OSD_URL = "http://localhost:5601"
INDEX_PATTERN_TITLE = "logs-glamour-*"
HEADERS = {"Content-Type": "application/json", "osd-xsrf": "true"}

COUNT = {"type": "count", "params": {}}


def avg(field):
    return {"type": "avg", "params": {"field": field}}


def suma(field):
    return {"type": "sum", "params": {"field": field}}


def pctl(field, pct):
    return {"type": "percentiles", "params": {"field": field, "percents": [pct]}}


# ── constructores de visualizaciones ───────────────────────────────────────

def _search_source(query):
    return json.dumps(
        {
            "query": {"query": query, "language": "kuery"},
            "filter": [],
            "indexRefName": "kibanaSavedObjectMeta.searchSourceJSON.index",
        }
    )


def _vis(vid, title, vis_state, index_id, query):
    return {
        "id": vid,
        "type": "visualization",
        "attributes": {
            "title": title,
            "visState": json.dumps(vis_state),
            "uiStateJSON": "{}",
            "description": "",
            "kibanaSavedObjectMeta": {"searchSourceJSON": _search_source(query)},
        },
        "references": [
            {
                "name": "kibanaSavedObjectMeta.searchSourceJSON.index",
                "type": "index-pattern",
                "id": index_id,
            }
        ],
    }


def metric_vis(vid, title, index_id, query="", metric=None):
    state = {
        "title": title,
        "type": "metric",
        "aggs": [dict(metric or COUNT, id="1", enabled=True, schema="metric")],
        "params": {
            "addTooltip": True,
            "addLegend": False,
            "type": "metric",
            "metric": {
                "percentageMode": False,
                "useRanges": False,
                "colorSchema": "Green to Red",
                "metricColorMode": "None",
                "colorsRange": [{"from": 0, "to": 100000}],
                "labels": {"show": True},
                "invertColors": False,
                "style": {
                    "bgFill": "#000",
                    "bgColor": False,
                    "labelColor": False,
                    "subText": "",
                    "fontSize": 42,
                },
            },
        },
    }
    return _vis(vid, title, state, index_id, query)


def histogram_vis(vid, title, index_id, query="", group_field=None, metric=None):
    aggs = [dict(metric or COUNT, id="1", enabled=True, schema="metric")]
    aggs.append(
        {
            "id": "2",
            "enabled": True,
            "type": "date_histogram",
            "schema": "segment",
            "params": {
                "field": "timestamp",
                "useNormalizedOpenSearchInterval": True,
                "interval": "auto",
                "drop_partials": False,
                "min_doc_count": 1,
                "extended_bounds": {},
            },
        }
    )
    if group_field:
        aggs.append(
            {
                "id": "3",
                "enabled": True,
                "type": "terms",
                "schema": "group",
                "params": {
                    "field": group_field,
                    "orderBy": "1",
                    "order": "desc",
                    "size": 8,
                    "otherBucket": False,
                    "missingBucket": False,
                },
            }
        )
    state = {
        "title": title,
        "type": "histogram",
        "aggs": aggs,
        "params": {
            "type": "histogram",
            "grid": {"categoryLines": False},
            "categoryAxes": [
                {
                    "id": "CategoryAxis-1",
                    "type": "category",
                    "position": "bottom",
                    "show": True,
                    "style": {},
                    "scale": {"type": "linear"},
                    "labels": {"show": True, "filter": True, "truncate": 100},
                    "title": {},
                }
            ],
            "valueAxes": [
                {
                    "id": "ValueAxis-1",
                    "name": "LeftAxis-1",
                    "type": "value",
                    "position": "left",
                    "show": True,
                    "style": {},
                    "scale": {"type": "linear", "mode": "normal"},
                    "labels": {"show": True, "rotate": 0, "filter": False, "truncate": 100},
                    "title": {"text": title},
                }
            ],
            "seriesParams": [
                {
                    "show": True,
                    "type": "histogram",
                    "mode": "stacked",
                    "data": {"label": title, "id": "1"},
                    "valueAxis": "ValueAxis-1",
                    "drawLinesBetweenPoints": True,
                    "lineWidth": 2,
                    "showCircles": True,
                }
            ],
            "addTooltip": True,
            "addLegend": True,
            "legendPosition": "right",
            "times": [],
            "addTimeMarker": False,
            "labels": {"show": False},
            "thresholdLine": {
                "show": False,
                "value": 10,
                "width": 1,
                "style": "full",
                "color": "#E7664C",
            },
        },
    }
    return _vis(vid, title, state, index_id, query)


def table_vis(vid, title, index_id, bucket_field, query="", size=20, metrics=None):
    aggs = [dict(COUNT, id="1", enabled=True, schema="metric")]
    nid = 2
    for m in metrics or []:
        aggs.append(dict(m, id=str(nid), enabled=True, schema="metric"))
        nid += 1
    aggs.append(
        {
            "id": str(nid),
            "enabled": True,
            "type": "terms",
            "schema": "bucket",
            "params": {
                "field": bucket_field,
                "orderBy": "1",
                "order": "desc",
                "size": size,
                "otherBucket": False,
                "missingBucket": False,
            },
        }
    )
    state = {
        "title": title,
        "type": "table",
        "aggs": aggs,
        "params": {
            "perPage": 10,
            "showPartialRows": False,
            "showMetricsAtAllLevels": False,
            "showTotal": False,
            "totalFunc": "sum",
            "percentageCol": "",
        },
    }
    return _vis(vid, title, state, index_id, query)


def pie_vis(vid, title, index_id, bucket_field, query="", size=8):
    state = {
        "title": title,
        "type": "pie",
        "aggs": [
            dict(COUNT, id="1", enabled=True, schema="metric"),
            {
                "id": "2",
                "enabled": True,
                "type": "terms",
                "schema": "segment",
                "params": {
                    "field": bucket_field,
                    "orderBy": "1",
                    "order": "desc",
                    "size": size,
                    "otherBucket": False,
                    "missingBucket": False,
                },
            },
        ],
        "params": {
            "type": "pie",
            "addTooltip": True,
            "addLegend": True,
            "legendPosition": "right",
            "isDonut": True,
            "labels": {"show": True, "values": True, "last_level": True, "truncate": 100},
        },
    }
    return _vis(vid, title, state, index_id, query)


# ── definición de los dashboards ───────────────────────────────────────────
#
# (slug, título, descripción, [paneles]) — cada panel es (constructor, kwargs).
# El layout se calcula automáticamente: 2 columnas de 24 unidades.

def build_all(index_id):
    D = []

    # 1. Command Center — la vista de un vistazo
    D.append((
        "command-center", "GLAMOUR — Command Center",
        "Salud general: volumen, errores, latencia y reparto por servicio.",
        [
            metric_vis("gl-cc-1", "Total de requests", index_id, "component:http"),
            metric_vis("gl-cc-2", "Errores (4xx+5xx)", index_id, "status >= 400"),
            metric_vis("gl-cc-3", "Latencia media (ms)", index_id, "component:http", avg("duration_ms")),
            histogram_vis("gl-cc-4", "Requests por servicio", index_id, "component:http", "service"),
            histogram_vis("gl-cc-5", "Errores en el tiempo", index_id, "status >= 400", "status"),
            table_vis("gl-cc-6", "Rutas más lentas", index_id, "route", "component:http", 15,
                      [avg("duration_ms"), pctl("duration_ms", 95)]),
        ],
    ))

    # 2. Errores y latencia
    D.append((
        "errors-latency", "GLAMOUR — Errores y Latencia",
        "5xx, 4xx y percentiles de latencia por ruta y servicio.",
        [
            metric_vis("gl-el-1", "Errores 5xx", index_id, "status >= 500"),
            metric_vis("gl-el-2", "Errores 4xx", index_id, "status >= 400 and status < 500"),
            histogram_vis("gl-el-3", "5xx en el tiempo", index_id, "status >= 500", "service"),
            histogram_vis("gl-el-4", "4xx en el tiempo", index_id, "status >= 400 and status < 500", "status"),
            table_vis("gl-el-5", "Rutas con más errores", index_id, "route", "status >= 400", 20),
            table_vis("gl-el-6", "p95 / p99 por ruta", index_id, "route", "component:http", 20,
                      [pctl("duration_ms", 95), pctl("duration_ms", 99)]),
        ],
    ))

    # 3. Requests y códigos de estado
    D.append((
        "requests-status", "GLAMOUR — Requests y Códigos de Estado",
        "Volumen por status, método y ruta.",
        [
            pie_vis("gl-rs-1", "Reparto por status", index_id, "status", "component:http"),
            pie_vis("gl-rs-2", "Reparto por método", index_id, "method", "component:http"),
            histogram_vis("gl-rs-3", "Requests por status", index_id, "component:http", "status"),
            table_vis("gl-rs-4", "Top 30 rutas", index_id, "route", "component:http", 30,
                      [avg("duration_ms")]),
        ],
    ))

    # 4. Servicios
    D.append((
        "services", "GLAMOUR — Servicios",
        "Throughput, latencia y errores desglosados por servicio.",
        [
            pie_vis("gl-sv-1", "Volumen por servicio", index_id, "service"),
            histogram_vis("gl-sv-2", "Throughput por servicio", index_id, "", "service"),
            table_vis("gl-sv-3", "Resumen por servicio", index_id, "service", "", 10,
                      [avg("duration_ms"), pctl("duration_ms", 95)]),
            histogram_vis("gl-sv-4", "Bytes enviados", index_id, "component:http", "service",
                          avg("bytes_sent")),
        ],
    ))

    # 5. Logs en vivo
    D.append((
        "live-logs", "GLAMOUR — Logs en Vivo",
        "Volumen por nivel y desglose para tail rápido. Para el detalle, usar Discover.",
        [
            metric_vis("gl-ll-1", "Total de líneas", index_id),
            metric_vis("gl-ll-2", "Errores", index_id, "level:error"),
            metric_vis("gl-ll-3", "Warnings", index_id, "level:warn"),
            pie_vis("gl-ll-4", "Reparto por nivel", index_id, "level"),
            histogram_vis("gl-ll-5", "Líneas por nivel", index_id, "", "level"),
            histogram_vis("gl-ll-6", "Líneas por servicio", index_id, "", "service"),
        ],
    ))

    # 6. Auditoría de PII
    D.append((
        "pii-audit", "GLAMOUR — Auditoría de PII",
        "Redacciones aplicadas. Una tarjeta redactada SIEMPRE es un bug: "
        "significa que un número de tarjeta llegó a la capa de logs.",
        [
            metric_vis("gl-pi-1", "Redacciones totales", index_id, "pii_redactions >= 1"),
            metric_vis("gl-pi-2", "Tarjetas redactadas", index_id, "pii_card_matches >= 1"),
            metric_vis("gl-pi-3", "Emails redactados", index_id, "pii_email_matches >= 1"),
            pie_vis("gl-pi-4", "Tipo de redacción", index_id, "pii_redaction_kinds",
                    "pii_redactions >= 1"),
            histogram_vis("gl-pi-5", "Redacciones en el tiempo", index_id,
                          "pii_redactions >= 1", "pii_redaction_kinds"),
            table_vis("gl-pi-6", "Rutas con más redacciones", index_id, "route",
                      "pii_redactions >= 1", 20),
        ],
    ))

    # 7. Trazabilidad — correlación entre señales
    D.append((
        "tracing", "GLAMOUR — Trazabilidad",
        "Cobertura de trace_id en los logs. Copiar un trace_id y pegarlo en "
        "Trace Analytics abre el waterfall completo de esa petición.",
        [
            metric_vis("gl-tr-1", "Logs con traza", index_id, "trace_id:*"),
            metric_vis("gl-tr-2", "Logs sin traza", index_id, "not trace_id:*"),
            histogram_vis("gl-tr-3", "Cobertura en el tiempo", index_id, "trace_id:*", "service"),
            table_vis("gl-tr-4", "Trazas más lentas", index_id, "trace_id", "trace_id:*", 20,
                      [avg("duration_ms")]),
        ],
    ))

    # 8. Checkout y pagos
    D.append((
        "checkout", "GLAMOUR — Checkout y Pagos",
        "Salud de las rutas críticas de compra: checkout, órdenes y pagos.",
        [
            metric_vis("gl-ck-1", "Requests de checkout", index_id, 'route:"/api/v1/checkout*"'),
            metric_vis("gl-ck-2", "Errores en pagos", index_id,
                       'route:*payment* and status >= 400'),
            histogram_vis("gl-ck-3", "Tráfico de órdenes", index_id, "route:*order*", "status"),
            table_vis("gl-ck-4", "Rutas de compra", index_id, "route",
                      "route:*checkout* or route:*order* or route:*payment*", 20,
                      [avg("duration_ms")]),
        ],
    ))

    # 9. POS
    D.append((
        "pos", "GLAMOUR — POS",
        "Actividad del punto de venta: ventas, caja e inventario por sucursal.",
        [
            metric_vis("gl-po-1", "Requests POS", index_id, "service:glamour-pos"),
            metric_vis("gl-po-2", "Errores POS", index_id, "service:glamour-pos and status >= 400"),
            metric_vis("gl-po-3", "Latencia media POS (ms)", index_id,
                       "service:glamour-pos", avg("duration_ms")),
            histogram_vis("gl-po-4", "Actividad POS", index_id, "service:glamour-pos", "status"),
            table_vis("gl-po-5", "Rutas POS", index_id, "route", "service:glamour-pos", 20,
                      [avg("duration_ms")]),
        ],
    ))

    # 10. Pedidos — ecommerce vs POS, segmentado por punto de venta
    #
    # Se alimenta de los eventos de negocio (component:business) que emiten los
    # backends, NO de los logs HTTP: contar peticiones a POST /sales no es
    # contar ventas — un reintento, un 500 o una venta rechazada golpean la
    # misma ruta. Ver pkg/observability/business.go.
    D.append((
        "pedidos", "GLAMOUR — Pedidos por Canal y Sucursal",
        "Ventas de caja y pedidos online. El POS se segmenta por punto de "
        "venta; los pedidos web no tienen sucursal por definición.",
        [
            metric_vis("gl-pd-1", "Ventas POS", index_id, "component:business and event:pos_sale"),
            metric_vis("gl-pd-2", "Pedidos online pagados", index_id, "component:business and event:order_paid"),
            metric_vis("gl-pd-3", "Ingresos POS (COP)", index_id,
                       "component:business and event:pos_sale", suma("total")),
            metric_vis("gl-pd-4", "Ingresos online (COP)", index_id,
                       "component:business and event:order_paid", suma("total")),
            metric_vis("gl-pd-5", "Ticket promedio POS", index_id,
                       "component:business and event:pos_sale", avg("total")),
            metric_vis("gl-pd-6", "Ventas anuladas", index_id, "component:business and event:pos_sale_void"),

            pie_vis("gl-pd-7", "Reparto por canal", index_id, "channel",
                    "component:business and (event:pos_sale or event:order_paid)"),
            pie_vis("gl-pd-8", "Ventas POS por punto de venta", index_id, "branch",
                    "component:business and event:pos_sale"),

            histogram_vis("gl-pd-9", "Ventas POS en el tiempo, por sucursal", index_id,
                          "component:business and event:pos_sale", "branch"),
            histogram_vis("gl-pd-10", "Pedidos por canal en el tiempo", index_id,
                          "component:business and (event:pos_sale or event:order_paid)", "channel"),
            histogram_vis("gl-pd-11", "Ingresos por sucursal (COP)", index_id,
                          "component:business and event:pos_sale", "branch", suma("total")),

            table_vis("gl-pd-12", "Resumen por punto de venta", index_id, "branch",
                      "component:business and event:pos_sale", 10,
                      [suma("total"), avg("total"), suma("item_count")]),
            table_vis("gl-pd-13", "Medios de pago", index_id, "payment_method",
                      "component:business and (event:pos_sale or event:order_paid)", 10,
                      [suma("total")]),
            table_vis("gl-pd-14", "Cajeros por volumen", index_id, "cashier",
                      "component:business and event:pos_sale", 10,
                      [suma("total"), avg("total")]),
        ],
    ))

    return D


def layout(panels):
    """2 columnas de 24 unidades; los `metric` van en fila de 3."""
    out, x, y = [], 0, 0
    for i, p in enumerate(panels):
        is_metric = '"type": "metric"' in p["attributes"]["visState"]
        w, h = (16, 10) if is_metric else (24, 15)
        if x + w > 48:
            x, y = 0, y + h
        out.append(
            {
                "version": "2.19.0",
                "gridData": {"x": x, "y": y, "w": w, "h": h, "i": str(i + 1)},
                "panelIndex": str(i + 1),
                "embeddableConfig": {},
                "panelRefName": f"panel_{i}",
            }
        )
        x += w
        if x >= 48:
            x, y = 0, y + h
    return out


def api(method, path, body=None):
    req = urllib.request.Request(
        f"{OSD_URL}{path}",
        data=json.dumps(body).encode() if body is not None else None,
        method=method,
        headers=HEADERS,
    )
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.status, json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"{}")


def find_index_pattern():
    status, body = api("GET", "/api/saved_objects/_find?type=index-pattern&per_page=100")
    if status != 200:
        return None
    for o in body.get("saved_objects", []):
        if o["attributes"].get("title") == INDEX_PATTERN_TITLE:
            return o["id"]
    return None


def main():
    index_id = find_index_pattern()
    if not index_id:
        print(f"✗ no existe el index pattern '{INDEX_PATTERN_TITLE}'. "
              f"Corre primero ops/observability/bootstrap.sh")
        return 1
    print(f"index pattern: {index_id}\n")

    objects, ok, fail = [], 0, 0
    for slug, title, desc, panels in build_all(index_id):
        objects.extend(panels)
        refs = [
            {"name": f"panel_{i}", "type": "visualization", "id": p["id"]}
            for i, p in enumerate(panels)
        ]
        objects.append(
            {
                "id": f"glamour-{slug}",
                "type": "dashboard",
                "attributes": {
                    "title": title,
                    "description": desc,
                    "panelsJSON": json.dumps(layout(panels)),
                    "optionsJSON": json.dumps({"hidePanelTitles": False, "useMargins": True}),
                    "version": 1,
                    "timeRestore": False,
                    "kibanaSavedObjectMeta": {
                        "searchSourceJSON": json.dumps(
                            {"query": {"query": "", "language": "kuery"}, "filter": []}
                        )
                    },
                },
                "references": refs,
            }
        )

    # _bulk_create con overwrite → idempotente
    status, body = api(
        "POST", "/api/saved_objects/_bulk_create?overwrite=true", objects
    )
    if status not in (200, 201):
        print(f"✗ HTTP {status}: {json.dumps(body)[:400]}")
        return 1

    for o in body.get("saved_objects", []):
        if o.get("error"):
            print(f"  ✗ {o.get('type')}/{o.get('id')}: {o['error'].get('message')}")
            fail += 1
        elif o.get("type") == "dashboard":
            print(f"  ✓ {o['attributes']['title']}")
            ok += 1

    print(f"\n{ok} dashboards, {fail} errores")
    print(f"→ {OSD_URL}/app/dashboards")
    return 1 if fail else 0


if __name__ == "__main__":
    sys.exit(main())
