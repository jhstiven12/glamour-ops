#!/usr/bin/env python3
"""
Refina los 9 dashboards GLAMOUR que quedaron con tiles tipo 'search' (tabla
de logs) a tiles de agregación (number/line) que sí muestran métricas de
negocio. Solo 'Errors & Latency' ya está refinado, se omite.

Idempotente: si el tile ya es number/line/etc., no lo toca.
"""
import json
import os
import sys
import urllib.request
import urllib.error

HYPERDX_URL = os.environ.get("HYPERDX_URL", "http://localhost:8000")
DRY_RUN = "--apply" not in sys.argv

CONNECTION_ID = "6a3aee66af061c2c25e58608"
LOGS_DB = "default"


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
        body = e.read().decode(errors="replace")
        raise RuntimeError(f"{method} {path} -> {e.code}: {body}") from e


def make_count_tile(orig, idx):
    """Convierte un tile search en un tile number con count() y filtros del original."""
    cfg = orig.get("config", {})
    name = orig.get("name", f"Tile {idx}")

    new_config = {
        "name": name,
        "source": cfg.get("source"),
        "connection": CONNECTION_ID,
        "from": cfg.get("from") or {"databaseName": LOGS_DB, "tableName": "otel_logs"},
        "timestampValueExpression": cfg.get("timestampValueExpression", "Timestamp"),
        "implicitColumnExpression": "Body",
        "where": cfg.get("where", ""),
        "whereLanguage": cfg.get("whereLanguage", "lucene"),
        "select": [],
        "aggFn": "count",
        "aggCondition": "",
        "aggConditionLanguage": "lucene",
        "granularity": "1 minute",
        "fillNulls": 0,
    }

    return {
        "id": orig.get("id", f"t{idx}"),
        "name": name,
        "type": "number",
        "x": orig.get("x", 0),
        "y": orig.get("y", idx * 4),
        "w": orig.get("w", 6),
        "h": orig.get("h", 4),
        "config": new_config,
    }


def main():
    dashboards = hdx("GET", "/dashboards")
    print(f"Dashboards: {len(dashboards)}\n")

    SKIP = {"Glamour — Errors & Latency"}
    total_changed = 0
    for d in dashboards:
        if d["name"] in SKIP:
            print(f"  skip (ya refinado): {d['name']}")
            continue

        new_tiles = []
        changed = False
        for i, t in enumerate(d.get("tiles", [])):
            if t.get("type") in ("number", "line", "stacked_bar", "table"):
                new_tiles.append(t)
                continue
            new_tiles.append(make_count_tile(t, i))
            changed = True
            total_changed += 1

        if not changed:
            print(f"  sin cambios: {d['name']}")
            continue

        d["tiles"] = new_tiles
        action = "APPLY" if not DRY_RUN else "DRY-RUN"
        print(f"  {action}: {d['name']} ({len(new_tiles)} tiles)")
        if not DRY_RUN:
            hdx("PATCH", f"/dashboards/{d['_id']}", d)

    print(f"\nTotal tiles refinados: {total_changed}")


if __name__ == "__main__":
    main()
