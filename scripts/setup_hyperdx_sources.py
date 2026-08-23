#!/usr/bin/env python3
"""
Limpia y configura HyperDX para el stack GLAMOUR:

  1. Borra las Demo connections duplicadas (de self-hosted seed).
  2. Borra las sources incorrectas (apuntan a otel_clickpy.hyperdx_sessions
     con la connection Demo).
  3. Crea las sources correctas: Logs, Traces, Metrics, Sessions — todas
     apuntando a la connection Default (localhost:8123, db default).

Usage:
  HYPERDX_URL=http://localhost:8000 python3 ops/scripts/setup_hyperdx_sources.py [--dry-run]
"""
import json
import os
import sys
import urllib.request
import urllib.error

HYPERDX_URL = os.environ.get("HYPERDX_URL", "http://localhost:8000")
DRY_RUN = "--dry-run" in sys.argv

DEFAULT_CONNECTION_HOST = "http://localhost:8123"
DEFAULT_CONNECTION_USERNAME = "default"  # ClickHouse self-hosted has no `admin` user
DEFAULT_CONNECTION_PASSWORD = ""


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


def get_default_connection():
    """Encuentra la connection Default (la que apunta a localhost:8123)."""
    status, conns = hdx_request("GET", "/connections")
    if status != 200 or not isinstance(conns, list):
        return None
    for c in conns:
        if c.get("host", "").startswith(DEFAULT_CONNECTION_HOST):
            return c
    return None


def get_sources():
    status, srcs = hdx_request("GET", "/sources")
    if status != 200 or not isinstance(srcs, list):
        return []
    return srcs


def delete(path, label):
    if DRY_RUN:
        print(f"  [dry-run] DELETE {path}")
        return True
    status, _ = hdx_request("DELETE", path)
    if status == 200:
        print(f"  ✓ deleted {label}")
        return True
    print(f"  ✗ delete failed (HTTP {status})")
    return False


def create_source(payload, label):
    if DRY_RUN:
        print(f"  [dry-run] POST /sources {label}")
        return True
    status, resp = hdx_request("POST", "/sources", payload)
    if status == 200 or status == 201:
        data = resp.get("data", resp) if isinstance(resp, dict) else {}
        print(f"  ✓ created {label} id={data.get('id', data.get('_id', '?'))}")
        return True
    print(f"  ✗ create failed (HTTP {status}): {str(resp)[:200]}")
    return False


def main():
    # 1. Connection Default
    conn = get_default_connection()
    if not conn:
        print(f"No connection found pointing to {DEFAULT_CONNECTION_HOST}.")
        print("Create one via the UI (Settings → Connections) or via POST /connections first.")
        sys.exit(1)
    conn_id = conn["_id"]
    print(f"Using connection: {conn['name']} → {conn['host']} (id={conn_id})")

    # 1b. Fix the username/password. Self-hosted ClickHouse only has
    # the `default` user (no auth). If the connection has the wrong
    # username, the clickhouse-proxy.test fails and all chart queries
    # return 0 rows.
    if conn.get("username") != DEFAULT_CONNECTION_USERNAME:
        print(f"  Connection has username='{conn.get('username')}' — fixing to '{DEFAULT_CONNECTION_USERNAME}'")
        if not DRY_RUN:
            status, _ = hdx_request("PUT", f"/connections/{conn_id}", {
                "id": conn_id,
                "name": conn["name"],
                "host": conn["host"],
                "username": DEFAULT_CONNECTION_USERNAME,
                "password": DEFAULT_CONNECTION_PASSWORD,
            })
            if status == 200:
                print("  ✓ username updated")
            else:
                print(f"  ✗ update failed (HTTP {status})")

    # 2. Delete demo connections (all connections pointing to sql-clickhouse.clickhouse.com)
    print("\nCleaning up demo connections (sql-clickhouse.clickhouse.com)...")
    status, conns = hdx_request("GET", "/connections")
    if status == 200:
        for c in conns:
            if "sql-clickhouse.clickhouse.com" in c.get("host", ""):
                delete(f"/connections/{c['_id']}", f"{c['name']} (demo)")

    # 3. Delete all existing sources (they may point to the wrong conn/table)
    print("\nCleaning up all existing sources...")
    for src in get_sources():
        delete(f"/sources/{src['_id']}", f"{src['kind']} {src['name']}")

    # 4. Create the correct sources
    print("\nCreating sources on connection Default...")
    sources = [
        {
            "kind": "log",
            "name": "Logs",
            "connection": conn_id,
            "from": {"databaseName": "default", "tableName": "otel_logs"},
            "timestampValueExpression": "Timestamp",
            "displayedTimestampValueExpression": "Timestamp",
            "implicitColumnExpression": "Body",
            "serviceNameExpression": "ServiceName",
            "bodyExpression": "Body",
            "eventAttributesExpression": "LogAttributes",
            "resourceAttributesExpression": "ResourceAttributes",
            "defaultTableSelectExpression": "Timestamp, ServiceName, SeverityText, Body",
            "severityTextExpression": "SeverityText",
            "traceIdExpression": "TraceId",
            "spanIdExpression": "SpanId",
        },
        {
            "kind": "trace",
            "name": "Traces",
            "connection": conn_id,
            "from": {"databaseName": "default", "tableName": "otel_traces"},
            "timestampValueExpression": "Timestamp",
            "displayedTimestampValueExpression": "Timestamp",
            "implicitColumnExpression": "SpanName",
            "serviceNameExpression": "ServiceName",
            "bodyExpression": "SpanName",
            "eventAttributesExpression": "SpanAttributes",
            "resourceAttributesExpression": "ResourceAttributes",
            "defaultTableSelectExpression": "Timestamp, ServiceName, StatusCode, SpanName",
            "traceIdExpression": "TraceId",
            "spanIdExpression": "SpanId",
            "durationExpression": "Duration",
            "parentSpanIdExpression": "ParentSpanId",
            "spanNameExpression": "SpanName",
            "spanKindExpression": "SpanKind",
            "statusCodeExpression": "StatusCode",
            "statusMessageExpression": "StatusMessage",
        },
        {
            "kind": "metric",
            "name": "Metrics",
            "connection": conn_id,
            "from": {"databaseName": "default", "tableName": ""},
            "timestampValueExpression": "TimeUnix",
            "resourceAttributesExpression": "ResourceAttributes",
            "metricTables": {
                "gauge": "otel_metrics_gauge",
                "histogram": "otel_metrics_histogram",
                "sum": "otel_metrics_sum",
                "summary": "otel_metrics_summary",
                "exponential histogram": "otel_metrics_exponential_histogram",
            },
        },
        {
            "kind": "session",
            "name": "Sessions",
            "connection": conn_id,
            "from": {"databaseName": "default", "tableName": "hyperdx_sessions"},
            "timestampValueExpression": "TimestampTime",
            "displayedTimestampValueExpression": "Timestamp",
            "implicitColumnExpression": "Body",
            "serviceNameExpression": "ServiceName",
            "bodyExpression": "Body",
            "eventAttributesExpression": "LogAttributes",
            "resourceAttributesExpression": "ResourceAttributes",
            "defaultTableSelectExpression": "Timestamp, ServiceName, SeverityText, Body",
            "severityTextExpression": "SeverityText",
            "traceIdExpression": "TraceId",
            "spanIdExpression": "SpanId",
        },
    ]

    for src in sources:
        create_source(src, f"{src['kind']} {src['name']}")

    # 5. Final state
    print("\nFinal state:")
    status, conns = hdx_request("GET", "/connections")
    print(f"  Connections: {len(conns) if isinstance(conns, list) else '?'}")
    for c in conns:
        print(f"    {c['_id']} {c['name']} → {c['host']}")
    srcs = get_sources()
    print(f"  Sources: {len(srcs)}")
    for s in srcs:
        print(f"    {s['kind']:8} {s['name']:12} conn={s.get('connection','?')[:8]}… table={s.get('from',{}).get('tableName','-')}")


if __name__ == "__main__":
    main()
