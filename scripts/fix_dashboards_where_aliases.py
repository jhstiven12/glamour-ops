#!/usr/bin/env python3
"""
Corrige los `where` filters de los tiles que usan aliases que el UI no
traduce a columnas reales.

Aliases que el bundle NO traduce (generan SQL `level ILIKE ...` que falla):
  level   -> SeverityText
  service -> ServiceName
  status  -> NO EXISTE en otel_logs (es parte del Body, requiere parse)

Reescribe los `where` filters usando las columnas reales.
"""
import json
import os
import re
import sys
import urllib.request
import urllib.error

HYPERDX_URL = os.environ.get("HYPERDX_URL", "http://localhost:8000")
DRY_RUN = "--apply" not in sys.argv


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


def fix_where(where: str) -> str:
    """Reemplaza aliases por nombres de columna reales."""
    if not where:
        return where
    s = where
    s = re.sub(r'\bservice:', 'ServiceName:', s)
    s = re.sub(r'\blevel:', 'SeverityText:', s)
    s = re.sub(r'\bstatus:\S+', '', s)
    s = re.sub(r'\s+', ' ', s).strip()
    return s


def main():
    dashboards = hdx("GET", "/dashboards")
    print(f"Dashboards: {len(dashboards)}\n")

    total = 0
    for d in dashboards:
        changed = False
        for t in d.get("tiles", []):
            cfg = t.get("config", {})
            where = cfg.get("where", "")
            new_where = fix_where(where)
            if new_where != where:
                print(f"  [{d['name']}] {t.get('name','?')}")
                print(f"    - {where!r}")
                print(f"    + {new_where!r}")
                cfg["where"] = new_where
                cfg["whereLanguage"] = "lucene"
                t["config"] = cfg
                changed = True
                total += 1
        if changed and not DRY_RUN:
            hdx("PATCH", f"/dashboards/{d['_id']}", d)
            print(f"  PATCH {d['_id']} OK\n")

    action = "APPLIED" if not DRY_RUN else "DRY-RUN"
    print(f"{action}: {total} filtros corregidos")


if __name__ == "__main__":
    main()
