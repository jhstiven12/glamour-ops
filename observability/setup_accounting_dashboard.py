#!/usr/bin/env python3
"""Dashboard de ventas con enfoque contable, sobre ventas-glamour-*.

Índice distinto al de logs a propósito: los logs se borran a los 7 días y un
histórico contable no puede autodestruirse cada semana (ver el template
ventas-glamour.json y el transform `separar` de vector.yaml).

Reutiliza los constructores de setup_dashboards.py para que ambos tableros
compartan paleta y estilos.

QUÉ NO INCLUYE Y POR QUÉ
------------------------
El pedido original contemplaba margen de utilidad, análisis por categoría y
producto, y tipo de venta contado/crédito. No se incluyen porque el dato NO
existe:

  - costo: vive en Product, no en la línea de venta. Calcularlo exigiría una
    consulta por línea en el camino crítico de un cobro en caja; no se añade
    latencia a una venta por alimentar un tablero.
  - categoría / producto: mismo motivo. Además los eventos son a nivel de
    VENTA, no de línea; un análisis por producto necesita un evento por línea.
  - tipo de venta (contado/crédito): no existe en el dominio. El POS registra
    medios de pago, no ventas a crédito.

Añadir esas secciones exigiría emitir eventos por línea con costo y categoría
denormalizados. Es un cambio de modelo, no de tablero.

Uso:
    python3 ops/observability/setup_accounting_dashboard.py
"""

import json
import sys
import urllib.error
import urllib.request

from setup_dashboards import (
    OSD_URL, HEADERS, COUNT, avg, suma, api, layout,
    metric_vis, histogram_vis, table_vis, pie_vis, barras_vis,
)

PATRON = "ventas-glamour-*"

# Filtros base. `event` distingue la venta cerrada de la anulada y del pedido
# online aún sin pagar.
POS = "channel:pos and event:pos_sale"
ONLINE = "channel:online and event:order_paid"
VENTAS = "(event:pos_sale or event:order_paid)"
SUCURSALES = ["GARAGOA", "GUATEQUE"]
CANALES = ["pos", "online"]


def buscar_patron():
    status, body = api("GET", "/api/saved_objects/_find?type=index-pattern&per_page=200")
    if status != 200:
        return None
    for o in body.get("saved_objects", []):
        if o["attributes"].get("title") == PATRON:
            return o["id"]
    return None


def paneles(idx):
    return [
        # ── Indicadores destacados ──────────────────────────────────────
        # La venta NETA es la base gravable, no el subtotal: en Colombia los
        # precios llevan IVA incluido, así que total = base + IVA.
        metric_vis("ct-01", "Ventas netas (base gravable)", idx, VENTAS,
                   suma("tax_base"), color="#00A98F"),
        metric_vis("ct-02", "IVA recaudado", idx, VENTAS,
                   suma("tax_amount"), color="#F5A623"),
        metric_vis("ct-03", "Ventas brutas (total)", idx, VENTAS,
                   suma("total"), color="#2E7CF6"),
        metric_vis("ct-04", "Ventas POS", idx, POS, suma("total"), color="#00A98F"),
        metric_vis("ct-05", "Ventas online", idx, ONLINE, suma("total"), color="#7B61FF"),
        # Cuentas por cobrar: pedidos creados que nunca llegaron a pagarse.
        metric_vis("ct-06", "Por cobrar (pendiente)", idx,
                   "order_status:pending", suma("total"), color="#E5484D"),

        # ── Resumen contable ────────────────────────────────────────────
        histogram_vis("ct-10", "Evolución mensual: ventas netas", idx, VENTAS,
                      None, suma("tax_base"), tipo="line", apilado=False),
        histogram_vis("ct-11", "Evolución mensual: IVA recaudado", idx, VENTAS,
                      None, suma("tax_amount"), tipo="line", apilado=False),
        histogram_vis("ct-12", "Evolución mensual: ventas brutas", idx, VENTAS,
                      None, suma("total"), tipo="line", apilado=False),
        table_vis("ct-13", "Resumen contable por sucursal", idx, "branch_name",
                  VENTAS, 20,
                  [suma("tax_base"), suma("tax_amount"), suma("total"), avg("total")]),

        # ── Ventas POS por sucursal ─────────────────────────────────────
        barras_vis("ct-20", "Ventas POS por sucursal (COP)", idx, "branch_name",
                   POS, 10, suma("total"), series=SUCURSALES),
        histogram_vis("ct-21", "Evolución mensual por sucursal", idx, POS,
                      "branch_name", suma("total"), tipo="line",
                      series=SUCURSALES, apilado=False),
        table_vis("ct-22", "Comparativa por sucursal", idx, "branch_name", POS, 20,
                  [suma("tax_base"), suma("tax_amount"), suma("total"), avg("total")]),
        table_vis("ct-23", "Método de pago por sucursal", idx, "branch_name", POS, 20,
                  [suma("total")]),
        barras_vis("ct-24", "Métodos de pago en caja (COP)", idx, "payment_method",
                   POS, 10, suma("total")),

        # ── Ventas online ───────────────────────────────────────────────
        metric_vis("ct-30", "Pedidos online pagados", idx, ONLINE, color="#7B61FF"),
        histogram_vis("ct-31", "Evolución mensual de ventas online", idx, ONLINE,
                      None, suma("total"), tipo="area", apilado=False),
        pie_vis("ct-32", "Método de pago online", idx, "payment_method", ONLINE),
        table_vis("ct-33", "Detalle de pedidos online", idx, "order_id",
                  "channel:online", 25, [suma("total")]),
        pie_vis("ct-34", "Estado de pago (online)", idx, "order_status", "channel:online"),

        # ── Comparativo de canal ────────────────────────────────────────
        histogram_vis("ct-40", "POS vs online por mes", idx, VENTAS, "channel",
                      suma("total"), tipo="histogram", series=CANALES),
        pie_vis("ct-41", "Participación por canal (bruto)", idx, "channel", VENTAS,
                series=CANALES),
        table_vis("ct-42", "Participación por canal", idx, "channel", VENTAS, 10,
                  [suma("tax_base"), suma("tax_amount"), suma("total")]),
        barras_vis("ct-43", "Vendedores por ingreso (COP)", idx, "cashier_name",
                   POS, 10, suma("total")),
    ]


def main():
    idx = buscar_patron()
    if not idx:
        print(f"✗ falta el index pattern '{PATRON}'. Corre antes bootstrap.sh")
        return 1
    print(f"index pattern: {idx}")

    vis = paneles(idx)
    objetos = list(vis)
    refs = [{"name": f"panel_{i}", "type": "visualization", "id": v["id"]}
            for i, v in enumerate(vis)]
    objetos.append({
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

    status, body = api("POST", "/api/saved_objects/_bulk_create?overwrite=true", objetos)
    if status not in (200, 201):
        print(f"✗ HTTP {status}: {json.dumps(body)[:400]}")
        return 1

    fallos = 0
    for o in body.get("saved_objects", []):
        if o.get("error"):
            print(f"  ✗ {o.get('type')}/{o.get('id')}: {o['error'].get('message')}")
            fallos += 1
    if not fallos:
        print(f"  ✓ dashboard contable con {len(vis)} paneles")
    print(f"→ {OSD_URL}/app/dashboards")
    return 1 if fallos else 0


if __name__ == "__main__":
    sys.exit(main())
