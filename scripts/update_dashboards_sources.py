#!/usr/bin/env python3
"""
Actualiza los 10 dashboards creados en Fase 3 para apuntar a las sources
correctas que acabamos de crear (Fase 7).

HyperDX v2 self-hosted espera que cada tile tenga en su `config`:
  - source: <id de la source> (no el nombre "logs")
  - select: []
  - where: <filtro de búsqueda>

Sin el source-id correcto, los tiles no saben a qué tabla/connection
apuntar y devuelven 0 resultados.
"""
import json
import os
import sys
import urllib.request
import urllib.error

HYPERDX_URL = os.environ.get("HYPERDX_URL", "http://localhost:8000")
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


def main():
    # 1. Source IDs
    status, srcs = hdx_request("GET", "/sources")
    if status != 200 or not isinstance(srcs, list):
        print("Failed to list sources")
        sys.exit(1)
    by_kind = {s["kind"]: s for s in srcs}
    if "log" not in by_kind:
        print("No log source found — run setup_hyperdx_sources.py first")
        sys.exit(1)
    logs_id = by_kind["log"]["_id"]
    print(f"Using Logs source: {logs_id}")

    # 2. Update each dashboard
    status, dashboards = hdx_request("GET", "/dashboards")
    if status != 200 or not isinstance(dashboards, list):
        print("Failed to list dashboards")
        sys.exit(1)
    print(f"Found {len(dashboards)} dashboards\n")

    updated = 0
    failed = 0
    for d in dashboards:
        new_tiles = []
        for tile in d.get("tiles", []):
            config = tile.get("config", {})
            # Reemplaza "logs" string con el source-id real.
            if config.get("source") != logs_id:
                config["source"] = logs_id
            new_tiles.append(tile)

        if DRY_RUN:
            print(f"  [dry-run] would update {d['name']}")
            updated += 1
            continue

        # PATCH espera el dashboard parcial. Self-hosted v2-beta usa
        # PATCH /dashboards/:id, no PUT como dice la doc oficial.
        status, resp = hdx_request("PATCH", f"/dashboards/{d['_id']}", {
            "name": d["name"],
            "tags": d.get("tags", []),
            "tiles": new_tiles,
        })
        if status == 200 or status == 201:
            print(f"  ✓ {d['name']}")
            updated += 1
        else:
            print(f"  ✗ {d['name']}: HTTP {status} — {str(resp)[:200]}")
            failed += 1

    print(f"\nUpdated: {updated}")
    print(f"Failed: {failed}")


if __name__ == "__main__":
    main()
