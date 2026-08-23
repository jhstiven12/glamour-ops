#!/usr/bin/env python3
"""
Dashboard minimal absoluto: 1 solo tile 'number' con count() sin filtros.
Sirve para verificar que el pipeline UI -> API -> ClickHouse funciona.
"""
import json
import os
import sys
import urllib.request
import urllib.error

HYPERDX_URL = os.environ.get("HYPERDX_URL", "http://localhost:8000")
SOURCE_ID = "6a4720e6cf66351bb3e243f7"
CONNECTION_ID = "6a3aee66af061c2c25e58608"
DASHBOARD_NAME = "Glamour — Services (minimal)"


def hdx(method, path, body=None):
    req = urllib.request.Request(
        HYPERDX_URL + path,
        data=json.dumps(body).encode() if body is not None else None,
        method=method,
    )
    req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            raw = r.read().decode() or "null"
            return json.loads(raw)
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"{method} {path} -> {e.code}: {e.read().decode(errors='replace')}") from e


def main():
    existing = hdx("GET", "/dashboards")
    target = next((d for d in existing if d["name"] == DASHBOARD_NAME), None)

    tile = {
        "id": "t0",
        "name": "Total logs",
        "type": "number",
        "x": 0,
        "y": 0,
        "w": 12,
        "h": 4,
        "config": {
            "name": "Total logs",
            "source": SOURCE_ID,
            "connection": CONNECTION_ID,
            "from": {"databaseName": "default", "tableName": "otel_logs"},
            "timestampValueExpression": "Timestamp",
            "implicitColumnExpression": "Body",
            "where": "",
            "whereLanguage": "lucene",
            "select": [{"aggFn": "count", "valueExpression": "Body"}],
            "aggFn": "count",
            "aggCondition": "",
            "aggConditionLanguage": "lucene",
            "granularity": "1 minute",
            "fillNulls": 0,
        },
    }

    if target:
        target["tiles"] = [tile]
        hdx("PATCH", f"/dashboards/{target['_id']}", target)
        print(f"PATCH: {target['_id']}")
    else:
        r = hdx("POST", "/dashboards", {
            "name": DASHBOARD_NAME,
            "tiles": [tile],
            "tags": [],
        })
        print(f"POST: {r.get('_id')}")


if __name__ == "__main__":
    main()
