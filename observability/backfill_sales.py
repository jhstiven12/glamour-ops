#!/usr/bin/env python3
"""Dumps into OpenSearch the sales and orders that are already in MongoDB.

Business events are only emitted since the backend started publishing them, so
the accounting panel would start empty despite there being 488 historical sales
in the database. This script indexes them with the SAME schema emitted by
glamour-go/pkg/observability/business.go, so the panels cannot tell the
historical data from what arrives live.

The documents are marked with `backfill: true` (NOT `synthetic`): they are REAL
business data, not demo data, and must not be deleted by
`seed_demo_data.py --purge`.

Idempotent: the document _id is derived from the sale id, so running it again
overwrites instead of duplicating.

Usage:
    python3 ops/observability/backfill_sales.py            # dump
    python3 ops/observability/backfill_sales.py --dry-run
    python3 ops/observability/backfill_sales.py --purge    # undo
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
    """Runs JS in mongosh and returns the printed JSON."""
    out = subprocess.run(
        ["mongosh", "--quiet", MONGO_DB, "--eval", js],
        capture_output=True, text=True, timeout=180,
    )
    if out.returncode != 0:
        raise RuntimeError(out.stderr.strip()[:300])
    return json.loads(out.stdout.strip() or "[]")


def fetch_pos_sales():
    # branch_name and cashier_name are resolved with a lookup, just like the
    # backend does when emitting: in the chart a slug or an ObjectID says nothing.
    return mongo("""
    var branchNames = {}; db.branches.find({}, {slug:1, name:1}).forEach(function(b){ branchNames[b.slug] = b.name; });
    var cashierNames = {}; db.cashiers.find({}, {name:1}).forEach(function(c){ cashierNames[c._id.toString()] = c.name; });
    print(JSON.stringify(db.pos_sales.find({}).toArray().map(function(s){
      var f = s.fiscal || {};
      var units = (s.items||[]).reduce(function(a,i){ return a + (i.quantity||0); }, 0);
      return {
        id: s._id.toString(),
        ts: (s.createdAt || s.date || new Date()).toISOString(),
        folio: s.folio || "",
        branch: s.branch || "",
        branch_name: branchNames[s.branch] || s.branch || "",
        cashier: s.cashier ? s.cashier.toString() : "",
        cashier_name: s.cashier ? (cashierNames[s.cashier.toString()] || s.cashier.toString()) : "",
        status: s.status || "",
        payment: s.paymentMethod || "",
        total: s.total || 0, subtotal: s.subtotal || 0, discount: s.discount || 0,
        tax_base: f.taxBase || 0, tax_amount: f.taxAmount || 0, iva_rate: f.ivaRate || 0,
        items: units, lines: (s.items||[]).length,
        customer: s.customer ? s.customer.toString() : ""
      };
    })));
    """)


def fetch_online_orders():
    return mongo("""
    print(JSON.stringify(db.orders.find({}).toArray().map(function(o){
      var units = (o.items||[]).reduce(function(a,i){ return a + (i.quantity||0); }, 0);
      return {
        id: o._id.toString(),
        ts: (o.createdAt || new Date()).toISOString(),
        status: o.status || "",
        payment: o.paymentMethod || "",
        total: o.total || 0, subtotal: o.subtotal || 0, discount: o.discount || 0,
        items: units, lines: (o.items||[]).length,
        customer: o.user ? o.user.toString() : ""
      };
    })));
    """)


def doc_pos(v):
    voided = v["status"] == "voided"
    return {
        "backfill": True,
        "timestamp": v["ts"],
        "service": "glamour-pos",
        "env": "development", "release": "backfill", "host": "mongo",
        "component": "business",
        "level": "info",
        "event": "pos_sale_void" if voided else "pos_sale",
        "message": "pos_sale_void" if voided else "pos_sale",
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


# Statuses that ALREADY represent income: a delivered or shipped order was paid
# before, even if its current status no longer says "paid". Counting only `paid`
# left out every sale that had moved forward in the cycle — which are
# precisely the completed ones.
COLLECTED_STATUSES = {"paid", "processing", "shipped", "delivered"}


def doc_online(o):
    collected = o["status"] in COLLECTED_STATUSES
    return {
        "backfill": True,
        "timestamp": o["ts"],
        "service": "glamour-api",
        "env": "development", "release": "backfill", "host": "mongo",
        "component": "business",
        "level": "info",
        "event": "order_paid" if collected else "order_created",
        "message": "order_paid" if collected else "order_created",
        "channel": "online",
        "branch_name": "Tienda online",
        "order_id": o["id"], "order_status": o["status"],
        "payment_method": o["payment"],
        # Online orders carry no IVA breakdown: the checkout does not compute
        # it. They are left at zero and the accounting panel excludes them with a
        # filter, instead of counting them as tax-free sales.
        "total": o["total"], "subtotal": o["subtotal"], "discount": o["discount"],
        "tax_base": 0, "tax_amount": 0,
        "item_count": o["items"], "line_count": o["lines"],
        **({"customer_ref": o["customer"]} if o["customer"] else {}),
    }


def index_docs(docs, prefix):
    """Bulk with a deterministic _id so that re-running does not duplicate."""
    lines, n = [], 0
    for d in docs:
        # Monthly index, the same one Vector writes for business events.
        month = d["timestamp"][:7].replace("-", ".")
        lines.append(json.dumps({"index": {
            "_index": f"ventas-glamour-{month}",
            "_id": f"{prefix}-{d['order_id']}",
        }}) + "\n")
        lines.append(json.dumps(d) + "\n")
        n += 1
        if len(lines) >= 1000:
            send(lines); lines = []
    if lines:
        send(lines)
    return n


def send(lines):
    req = urllib.request.Request(
        f"{OPENSEARCH_URL}/_bulk", data="".join(lines).encode(),
        method="POST", headers={"Content-Type": "application/x-ndjson"})
    res = json.loads(urllib.request.urlopen(req, timeout=180).read())
    if res.get("errors"):
        first = next((i["index"]["error"] for i in res["items"] if i["index"].get("error")), None)
        raise RuntimeError(f"bulk with errors: {json.dumps(first)[:300]}")


def purge():
    req = urllib.request.Request(
        f"{OPENSEARCH_URL}/ventas-glamour-*/_delete_by_query?refresh=true&conflicts=proceed",
        data=json.dumps({"query": {"term": {"backfill": True}}}).encode(),
        method="POST", headers={"Content-Type": "application/json"})
    res = json.loads(urllib.request.urlopen(req, timeout=300).read())
    print(f"  ✓ {res.get('deleted', 0)} backfill documents deleted")


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--purge", action="store_true")
    args = p.parse_args()

    if args.purge:
        print("Purging backfill…"); purge(); return 0

    sales = fetch_pos_sales()
    orders = fetch_online_orders()
    print(f"MongoDB: {len(sales)} POS sales, {len(orders)} online orders")

    with_iva = sum(1 for v in sales if v["tax_amount"] > 0)
    print(f"  with IVA breakdown: {with_iva}/{len(sales)}")

    if args.dry_run:
        if sales:
            print("\n  POS example:", json.dumps(doc_pos(sales[0]), ensure_ascii=False)[:260])
        return 0

    n1 = index_docs([doc_pos(v) for v in sales], "pos")
    n2 = index_docs([doc_online(o) for o in orders], "web")
    urllib.request.urlopen(urllib.request.Request(
        f"{OPENSEARCH_URL}/ventas-glamour-*/_refresh", method="POST"), timeout=60)
    print(f"  ✓ {n1} POS sales and {n2} orders indexed (backfill:true)")
    print("    re-runnable without duplicating · undo with --purge")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as e:
        print(f"✗ {e}"); sys.exit(1)
