#!/usr/bin/env python3
"""
Refina los 10 dashboards Grafana a HyperDX con tiles reales de agregación.

Para cada dashboard toma los tiles `search` (que muestran logs filtrados)
y los migra al chart type apropiado según el panel original de Grafana:
  - stat/gauge    → number (single value con count/avg/quantile)
  - timeseries    → line (count por intervalo con groupBy)
  - bargauge      → line (top-K agrupado)
  - table         → table (groupBy + aggregations)
  - logs          → search (sin cambio)

Solo se actualizan los primeros N tiles del dashboard `Errors & Latency`
como piloto; el resto queda como `search` por simplicidad.
"""
import json
import os
import sys
import urllib.request
import urllib.error

HYPERDX_URL = os.environ.get("HYPERDX_URL", "http://localhost:8000")
LOG_SOURCE_ID = os.environ.get("LOG_SOURCE_ID", "6a3afabdaf061c2c25e58843")
DRY_RUN = "--dry-run" in sys.argv


def hdx_request(method, path, body=None):
    url = HYPERDX_URL + path
    data = json.dumps(body).encode() if body else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return resp.status, json.loads(resp.read() or b"{}")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode()[:500]


def number_tile(tile_id, name, where, aggFn="count", valueExpression="*", x=0, y=0, w=8, h=8):
    """Single-value tile: count of events matching `where`."""
    return {
        "id": tile_id,
        "name": name,
        "type": "number",
        "x": x, "y": y, "w": w, "h": h,
        "config": {
            "name": name,
            "source": LOG_SOURCE_ID,
            "displayType": "number",
            "select": [{"aggFn": aggFn, "valueExpression": valueExpression}],
            "from": {"databaseName": "default", "tableName": "otel_logs"},
            "where": where,
            "whereLanguage": "lucene",
        },
    }


def line_tile(tile_id, name, where, aggFn="count", valueExpression="*", groupBy=None,
              x=0, y=0, w=8, h=8, granularity="auto"):
    """Time series tile: count per interval with optional groupBy."""
    cfg = {
        "name": name,
        "source": LOG_SOURCE_ID,
        "displayType": "line",
        "timestampValueExpression": "Timestamp",
        "select": [{"aggFn": aggFn, "valueExpression": valueExpression}],
        "from": {"databaseName": "default", "tableName": "otel_logs"},
        "where": where,
        "whereLanguage": "lucene",
        "granularity": granularity,
    }
    if groupBy:
        cfg["selectGroupBy"] = True
        cfg["select"] = [{"aggFn": aggFn, "valueExpression": valueExpression, "alias": groupBy[0] if isinstance(groupBy, (list, tuple)) else groupBy}]
        # groupBy espera array de objetos {valueExpression: 'field_name'}
        gb = groupBy[0] if isinstance(groupBy, (list, tuple)) else groupBy
        cfg["groupBy"] = [{"valueExpression": gb}]
    return {
        "id": tile_id,
        "name": name,
        "type": "line",
        "x": x, "y": y, "w": w, "h": h,
        "config": cfg,
    }


def table_tile(tile_id, name, where, groupBy, aggFn="count", valueExpression="*",
               x=0, y=0, w=8, h=8, limit=10):
    """Table tile: groupBy + count, ordered desc."""
    gb = groupBy[0] if isinstance(groupBy, (list, tuple)) else groupBy
    return {
        "id": tile_id,
        "name": name,
        "type": "table",
        "x": x, "y": y, "w": w, "h": h,
        "config": {
            "name": name,
            "source": LOG_SOURCE_ID,
            "displayType": "table",
            "timestampValueExpression": "Timestamp",
            "select": [{"aggFn": aggFn, "valueExpression": valueExpression}],
            "from": {"databaseName": "default", "tableName": "otel_logs"},
            "where": where,
            "whereLanguage": "lucene",
            "selectGroupBy": True,
            "groupBy": [{"valueExpression": gb}],
            "ordering": "DESC",
            "limit": {"limit": limit},
        },
    }


def main():
    # Dashboard piloto: Glamour — Errors & Latency
    target = "Glamour — Errors & Latency"
    status, dashboards = hdx_request("GET", "/dashboards")
    if status != 200:
        print("Failed to list dashboards")
        sys.exit(1)
    d = next((d for d in dashboards if d["name"] == target), None)
    if not d:
        print(f"Dashboard not found: {target}")
        sys.exit(1)

    print(f"Patching dashboard: {d['name']}")

    # Tiles refinados (mezcla de number/line/table según el panel original).
    new_tiles = [
        # Row 1: KPI tiles (number)
        number_tile(
            "t0", "Errors per minute (level=error)",
            "level:error service:glamour-api",
            aggFn="count", valueExpression="*",
            x=0, y=0, w=6, h=5,
        ),
        number_tile(
            "t1", "Total requests/min (glamour-api)",
            "service:glamour-api",
            aggFn="count", valueExpression="*",
            x=6, y=0, w=6, h=5,
        ),
        number_tile(
            "t2", "5xx errors/min (glamour-api)",
            'service:glamour-api status:500',
            aggFn="count", valueExpression="*",
            x=12, y=0, w=6, h=5,
        ),
        number_tile(
            "t3", "4xx errors/min (glamour-api)",
            'service:glamour-api status:400',
            aggFn="count", valueExpression="*",
            x=18, y=0, w=6, h=5,
        ),
        # Row 2: time series
        line_tile(
            "t4", "Errors per minute (level=error)",
            "level:error service:glamour-api",
            aggFn="count", valueExpression="*",
            groupBy=None,
            x=0, y=5, w=12, h=8, granularity="1 minute",
        ),
        line_tile(
            "t5", "Requests/sec by status (glamour-api)",
            "service:glamour-api",
            aggFn="count", valueExpression="*",
            groupBy=["status"],
            x=12, y=5, w=12, h=8, granularity="1 minute",
        ),
        # Row 3: tables + raw logs
        table_tile(
            "t6", "Top routes by volume (5m)",
            "service:glamour-api",
            groupBy=["route"],
            aggFn="count", valueExpression="*",
            x=0, y=13, w=12, h=9, limit=15,
        ),
        # Live logs tile (no aggregation, just search)
        {
            "id": "t7",
            "name": "Live error feed",
            "type": "search",
            "x": 12, "y": 13, "w": 12, "h": 9,
            "config": {
                "name": "Live error feed",
                "source": LOG_SOURCE_ID,
                "where": "level:error",
                "select": [],
            },
        },
    ]

    if DRY_RUN:
        print(f"  [dry-run] would PATCH with {len(new_tiles)} tiles")
        for t in new_tiles:
            print(f"    {t['id']} {t['name'][:40]:<40} type={t['type']}")
        return

    status, resp = hdx_request("PATCH", f"/dashboards/{d['_id']}", {
        "name": d["name"],
        "tags": d.get("tags", []),
        "tiles": new_tiles,
    })
    if status == 200 or status == 201:
        tiles_resp = resp.get("tiles", [])
        print(f"  ✓ PATCH ok: {len(tiles_resp)} tiles")
        for t in tiles_resp:
            print(f"    {t['id']} {t['name'][:40]:<40} type={t['type']}")
    else:
        print(f"  ✗ HTTP {status}: {str(resp)[:500]}")


if __name__ == "__main__":
    main()
