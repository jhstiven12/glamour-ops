#!/usr/bin/env python3
"""Vuelca a OpenSearch las ventas y pedidos que ya están en MongoDB.

Los eventos de negocio sólo se emiten desde que el backend los publica, así
que el panel contable arrancaría vacío pese a haber 488 ventas históricas en
la base. Este script las indexa con el MISMO esquema que emite
glamour-go/pkg/observability/business.go, de modo que los paneles no
distinguen entre lo histórico y lo que llegue en vivo.

Los documentos van marcados con `backfill: true` (NO `synthetic`): son datos
REALES del negocio, no de demostración, y no deben borrarse con
`seed_demo_data.py --purge`.

Idempotente: el _id del documento se deriva del id de la venta, así que
volver a correrlo sobreescribe en vez de duplicar.

Uso:
    python3 ops/observability/backfill_sales.py            # volcar
    python3 ops/observability/backfill_sales.py --dry-run
    python3 ops/observability/backfill_sales.py --purge    # deshacer
"""

import argparse
import json
import subprocess
import sys
import urllib.error
import urllib.request

OPENSEARCH_URL = "http://localhost:9200"
MONGO_DB = "glamour"


def mongo(js):
    """Ejecuta JS en mongosh y devuelve el JSON impreso."""
    out = subprocess.run(
        ["mongosh", "--quiet", MONGO_DB, "--eval", js],
        capture_output=True, text=True, timeout=180,
    )
    if out.returncode != 0:
        raise RuntimeError(out.stderr.strip()[:300])
    return json.loads(out.stdout.strip() or "[]")


def traer_ventas_pos():
    # branch_name y cashier_name se resuelven con un lookup, igual que hace el
    # backend al emitir: en la gráfica un slug o un ObjectID no dicen nada.
    return mongo("""
    var sucursales = {}; db.branches.find({}, {slug:1, name:1}).forEach(function(b){ sucursales[b.slug] = b.name; });
    var cajeros = {}; db.cashiers.find({}, {name:1}).forEach(function(c){ cajeros[c._id.toString()] = c.name; });
    print(JSON.stringify(db.pos_sales.find({}).toArray().map(function(s){
      var f = s.fiscal || {};
      var uds = (s.items||[]).reduce(function(a,i){ return a + (i.quantity||0); }, 0);
      return {
        id: s._id.toString(),
        ts: (s.createdAt || s.date || new Date()).toISOString(),
        folio: s.folio || "",
        branch: s.branch || "",
        branch_name: sucursales[s.branch] || s.branch || "",
        cashier: s.cashier ? s.cashier.toString() : "",
        cashier_name: s.cashier ? (cajeros[s.cashier.toString()] || s.cashier.toString()) : "",
        status: s.status || "",
        payment: s.paymentMethod || "",
        total: s.total || 0, subtotal: s.subtotal || 0, discount: s.discount || 0,
        tax_base: f.taxBase || 0, tax_amount: f.taxAmount || 0, iva_rate: f.ivaRate || 0,
        items: uds, lines: (s.items||[]).length,
        customer: s.customer ? s.customer.toString() : ""
      };
    })));
    """)


def traer_pedidos_online():
    return mongo("""
    print(JSON.stringify(db.orders.find({}).toArray().map(function(o){
      var uds = (o.items||[]).reduce(function(a,i){ return a + (i.quantity||0); }, 0);
      return {
        id: o._id.toString(),
        ts: (o.createdAt || new Date()).toISOString(),
        status: o.status || "",
        payment: o.paymentMethod || "",
        total: o.total || 0, subtotal: o.subtotal || 0, discount: o.discount || 0,
        items: uds, lines: (o.items||[]).length,
        customer: o.user ? o.user.toString() : ""
      };
    })));
    """)


def doc_pos(v):
    anulada = v["status"] == "voided"
    return {
        "backfill": True,
        "timestamp": v["ts"],
        "service": "glamour-pos",
        "env": "development", "release": "backfill", "host": "mongo",
        "component": "business",
        "level": "info",
        "event": "pos_sale_void" if anulada else "pos_sale",
        "message": "pos_sale_void" if anulada else "pos_sale",
        "channel": "pos",
        "branch": v["branch"], "branch_name": v["branch_name"],
        "cashier": v["cashier"], "cashier_name": v["cashier_name"],
        "order_id": v["id"], "order_number": v["folio"],
        "order_status": v["status"],
        "payment_method": v["payment"],
        "total": v["total"], "subtotal": v["subtotal"], "discount": v["discount"],
        "tax_base": v["tax_base"], "tax_amount": v["tax_amount"],
        **({"iva_rate": v["iva_rate"]} if v["iva_rate"] else {}),
        "item_count": v["items"], "line_count": v["lines"],
        **({"customer_ref": v["customer"]} if v["customer"] else {}),
    }


# Estados que YA representan ingreso: un pedido entregado o enviado se pagó
# antes, aunque su estado actual ya no diga "paid". Contabilizar sólo `paid`
# dejaba fuera toda venta que hubiera avanzado en el ciclo — que son
# justamente las completadas.
COBRADOS = {"paid", "processing", "shipped", "delivered"}


def doc_online(o):
    cobrado = o["status"] in COBRADOS
    return {
        "backfill": True,
        "timestamp": o["ts"],
        "service": "glamour-api",
        "env": "development", "release": "backfill", "host": "mongo",
        "component": "business",
        "level": "info",
        "event": "order_paid" if cobrado else "order_created",
        "message": "order_paid" if cobrado else "order_created",
        "channel": "online",
        "branch_name": "Tienda online",
        "order_id": o["id"], "order_status": o["status"],
        "payment_method": o["payment"],
        # Los pedidos online no llevan discriminación de IVA: el checkout no la
        # calcula. Se dejan en cero y el panel contable los excluye por filtro,
        # en vez de contarlos como ventas sin impuesto.
        "total": o["total"], "subtotal": o["subtotal"], "discount": o["discount"],
        "tax_base": 0, "tax_amount": 0,
        "item_count": o["items"], "line_count": o["lines"],
        **({"customer_ref": o["customer"]} if o["customer"] else {}),
    }


def indexar(docs, prefijo):
    """Bulk con _id determinista para que reejecutar no duplique."""
    lineas, n = [], 0
    for d in docs:
        # Índice mensual, igual que el que escribe Vector para negocio.
        mes = d["timestamp"][:7].replace("-", ".")
        lineas.append(json.dumps({"index": {
            "_index": f"ventas-glamour-{mes}",
            "_id": f"{prefijo}-{d['order_id']}",
        }}) + "\n")
        lineas.append(json.dumps(d) + "\n")
        n += 1
        if len(lineas) >= 1000:
            enviar(lineas); lineas = []
    if lineas:
        enviar(lineas)
    return n


def enviar(lineas):
    req = urllib.request.Request(
        f"{OPENSEARCH_URL}/_bulk", data="".join(lineas).encode(),
        method="POST", headers={"Content-Type": "application/x-ndjson"})
    res = json.loads(urllib.request.urlopen(req, timeout=180).read())
    if res.get("errors"):
        primero = next((i["index"]["error"] for i in res["items"] if i["index"].get("error")), None)
        raise RuntimeError(f"bulk con errores: {json.dumps(primero)[:300]}")


def purgar():
    req = urllib.request.Request(
        f"{OPENSEARCH_URL}/ventas-glamour-*/_delete_by_query?refresh=true&conflicts=proceed",
        data=json.dumps({"query": {"term": {"backfill": True}}}).encode(),
        method="POST", headers={"Content-Type": "application/json"})
    res = json.loads(urllib.request.urlopen(req, timeout=300).read())
    print(f"  ✓ {res.get('deleted', 0)} documentos de backfill borrados")


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--purge", action="store_true")
    args = p.parse_args()

    if args.purge:
        print("Purgando backfill…"); purgar(); return 0

    ventas = traer_ventas_pos()
    pedidos = traer_pedidos_online()
    print(f"MongoDB: {len(ventas)} ventas POS, {len(pedidos)} pedidos online")

    con_iva = sum(1 for v in ventas if v["tax_amount"] > 0)
    print(f"  con IVA discriminado: {con_iva}/{len(ventas)}")

    if args.dry_run:
        if ventas:
            print("\n  ejemplo POS:", json.dumps(doc_pos(ventas[0]), ensure_ascii=False)[:260])
        return 0

    n1 = indexar([doc_pos(v) for v in ventas], "pos")
    n2 = indexar([doc_online(o) for o in pedidos], "web")
    urllib.request.urlopen(urllib.request.Request(
        f"{OPENSEARCH_URL}/ventas-glamour-*/_refresh", method="POST"), timeout=60)
    print(f"  ✓ {n1} ventas POS y {n2} pedidos indexados (backfill:true)")
    print("    reejecutable sin duplicar · deshacer con --purge")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as e:
        print(f"✗ {e}"); sys.exit(1)
