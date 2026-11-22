#!/usr/bin/env python3
"""Sales dashboard with an accounting focus, over ventas-glamour-*.

A different index from the logs on purpose: the logs are deleted after 7 days
and an accounting history cannot self-destruct every week (see the
ventas-glamour.json template and the `separar` transform in vector.yaml).

It reuses the builders from setup_dashboards.py so both boards
share palette and styles.

WHAT IT DOES NOT INCLUDE AND WHY
--------------------------------
The original request included profit margin, analysis by category and
product, and cash/credit sale type. They are not included because the data
does NOT exist:

  - cost: it lives in Product, not in the sale line. Computing it would require
    a query per line in the critical path of a register checkout; latency is
    not added to a sale just to feed a board.
  - category / product: same reason. Besides, the events are at SALE level,
    not line level; an analysis by product needs one event per line.
  - sale type (cash/credit): it does not exist in the domain. The POS records
    payment methods, not credit sales.

Adding those sections would require emitting per-line events with denormalized
cost and category. It is a model change, not a board change.

Usage:
    python3 ops/observability/setup_accounting_dashboard.py
"""

import json
import sys
import urllib.error
import urllib.request

from setup_dashboards import (
    OSD_URL, HEADERS, COUNT, avg, sum_of, api, layout,
    metric_vis, histogram_vis, table_vis, pie_vis, bar_vis,
)

SALES_INDEX_PATTERN = "ventas-glamour-*"

# Base filters. `event` tells the closed sale apart from the voided one and from
# the online order not yet paid.
POS = "channel:pos and event:pos_sale"
ONLINE = "channel:online and event:order_paid"
SALES = "(event:pos_sale or event:order_paid)"
BRANCHES = ["GARAGOA", "GUATEQUE"]
CHANNELS = ["pos", "online"]


def find_sales_index_pattern():
    status, body = api("GET", "/api/saved_objects/_find?type=index-pattern&per_page=200")
    if status != 200:
        return None
    for o in body.get("saved_objects", []):
        if o["attributes"].get("title") == SALES_INDEX_PATTERN:
            return o["id"]
    return None


def panels(idx):
    return [
        # ── Key indicators ──────────────────────────────────────────────
        # The NET sale is the taxable base, not the subtotal: in Colombia
        # prices include IVA, so total = base + IVA.
        metric_vis("ct-01", "Ventas netas (base gravable)", idx, SALES,
                   sum_of("tax_base"), color="#00A98F"),
        metric_vis("ct-02", "IVA recaudado", idx, SALES,
                   sum_of("tax_amount"), color="#F5A623"),
        metric_vis("ct-03", "Ventas brutas (total)", idx, SALES,
                   sum_of("total"), color="#2E7CF6"),
        metric_vis("ct-04", "Ventas POS", idx, POS, sum_of("total"), color="#00A98F"),
        metric_vis("ct-05", "Ventas online", idx, ONLINE, sum_of("total"), color="#7B61FF"),
        # Receivables: orders created that never got paid.
        metric_vis("ct-06", "Por cobrar (pendiente)", idx,
                   "order_status:pending", sum_of("total"), color="#E5484D"),

        # ── Accounting summary ──────────────────────────────────────────
        histogram_vis("ct-10", "Evolución mensual: ventas netas", idx, SALES,
                      None, sum_of("tax_base"), chart_type="line", stacked=False),
        histogram_vis("ct-11", "Evolución mensual: IVA recaudado", idx, SALES,
                      None, sum_of("tax_amount"), chart_type="line", stacked=False),
        histogram_vis("ct-12", "Evolución mensual: ventas brutas", idx, SALES,
                      None, sum_of("total"), chart_type="line", stacked=False),
        table_vis("ct-13", "Resumen contable por sucursal", idx, "branch_name",
                  SALES, 20,
                  [sum_of("tax_base"), sum_of("tax_amount"), sum_of("total"), avg("total")]),

        # ── POS sales by branch ─────────────────────────────────────────
        bar_vis("ct-20", "Ventas POS por sucursal (COP)", idx, "branch_name",
                POS, 10, sum_of("total"), series=BRANCHES),
        histogram_vis("ct-21", "Evolución mensual por sucursal", idx, POS,
                      "branch_name", sum_of("total"), chart_type="line",
                      series=BRANCHES, stacked=False),
        table_vis("ct-22", "Comparativa por sucursal", idx, "branch_name", POS, 20,
                  [sum_of("tax_base"), sum_of("tax_amount"), sum_of("total"), avg("total")]),
        table_vis("ct-23", "Método de pago por sucursal", idx, "branch_name", POS, 20,
                  [sum_of("total")]),
        bar_vis("ct-24", "Métodos de pago en caja (COP)", idx, "payment_method",
                POS, 10, sum_of("total")),

        # ── Online sales ────────────────────────────────────────────────
        metric_vis("ct-30", "Pedidos online pagados", idx, ONLINE, color="#7B61FF"),
        histogram_vis("ct-31", "Evolución mensual de ventas online", idx, ONLINE,
                      None, sum_of("total"), chart_type="area", stacked=False),
        pie_vis("ct-32", "Método de pago online", idx, "payment_method", ONLINE),
        table_vis("ct-33", "Detalle de pedidos online", idx, "order_id",
                  "channel:online", 25, [sum_of("total")]),
        pie_vis("ct-34", "Estado de pago (online)", idx, "order_status", "channel:online"),

        # ── Channel comparison ──────────────────────────────────────────
        histogram_vis("ct-40", "POS vs online por mes", idx, SALES, "channel",
                      sum_of("total"), chart_type="histogram", series=CHANNELS),
        pie_vis("ct-41", "Participación por canal (bruto)", idx, "channel", SALES,
                series=CHANNELS),
        table_vis("ct-42", "Participación por canal", idx, "channel", SALES, 10,
                  [sum_of("tax_base"), sum_of("tax_amount"), sum_of("total")]),
        bar_vis("ct-43", "Vendedores por ingreso (COP)", idx, "cashier_name",
                POS, 10, sum_of("total")),
    ]


def main():
    idx = find_sales_index_pattern()
    if not idx:
        print(f"✗ the index pattern '{SALES_INDEX_PATTERN}' is missing. Run bootstrap.sh first")
        return 1
    print(f"index pattern: {idx}")

    vis = panels(idx)
    objects = list(vis)
    refs = [{"name": f"panel_{i}", "type": "visualization", "id": v["id"]}
            for i, v in enumerate(vis)]
    objects.append({
        "id": "glamour-contable",
        "type": "dashboard",
        "attributes": {
            "title": "GLAMOUR — Análisis Contable de Ventas",
            "description": ("Ventas netas, IVA y ventas brutas, con POS segmentado por "
                            "sucursal y el canal online aparte. Sobre ventas-glamour-*, "
                            "que no caduca a los 7 días como el índice de logs."),
            "panelsJSON": json.dumps(layout(vis)),
            "optionsJSON": json.dumps({"hidePanelTitles": False, "useMargins": True}),
            "version": 1,
            "timeRestore": False,
            "kibanaSavedObjectMeta": {"searchSourceJSON": json.dumps(
                {"query": {"query": "", "language": "kuery"}, "filter": []})},
        },
        "references": refs,
    })

    status, body = api("POST", "/api/saved_objects/_bulk_create?overwrite=true", objects)
    if status not in (200, 201):
        print(f"✗ HTTP {status}: {json.dumps(body)[:400]}")
        return 1

    failures = 0
    for o in body.get("saved_objects", []):
        if o.get("error"):
            print(f"  ✗ {o.get('type')}/{o.get('id')}: {o['error'].get('message')}")
            failures += 1
    if not failures:
        print(f"  ✓ accounting dashboard with {len(vis)} panels")
    print(f"→ {OSD_URL}/app/dashboards")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
