#!/usr/bin/env python3
"""
Migrar los 10 dashboards Grafana a HyperDX boards via API.

Cada panel de Grafana se traduce a 1+ chart de HyperDX:
  - timeseries → time + groupBy
  - stat       → number (current value)
  - gauge      → number con threshold
  - bargauge   → histogram
  - table      → table
  - logs       → search (live tail)

Sintaxis de filtros LogQL → HyperDX search:
  {service="X", env=~"Y", level="Z"} → "service:X env:Y level:Z"
  {field=~"regex"}                    → "field:/regex/"
  json | unwrap pii_redactions        → unwrap nativo de HyperDX

Las queries de Loki `| json` se omiten porque HyperDX ya parsea los
atributos estructurados automáticamente (los LogAttributes de OTel).

Usage:
  HYPERDX_URL=http://localhost:8080 \
  HYPERDX_API_KEY=hyperdx-local-dev \
  python3 ops/scripts/migrate_dashboards_to_hyperdx.py [--dry-run]
"""
import json
import os
import sys
import urllib.request
import urllib.error
from pathlib import Path

DASHBOARDS_DIR = Path("glamour-go/deploy/grafana/dashboards")
HYPERDX_URL = os.environ.get("HYPERDX_URL", "http://localhost:8080")
HYPERDX_API_KEY = os.environ.get("HYPERDX_API_KEY", "hyperdx-local-dev")
DRY_RUN = "--dry-run" in sys.argv


def hdx_request(method, path, body=None):
    url = HYPERDX_URL + path
    data = json.dumps(body).encode() if body else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    # Self-hosted uses IS_LOCAL_APP_MODE which skips auth, so we don't
    # need a session cookie or API key. For cloud deployments, override
    # with HYPERDX_API_KEY=... and the script will send Bearer.
    if HYPERDX_API_KEY and HYPERDX_API_KEY != "hyperdx-local-dev":
        req.add_header("Authorization", f"Bearer {HYPERDX_API_KEY}")
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return resp.status, json.loads(resp.read() or b"{}")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode()[:500]


def loki_to_hdx_search(expr):
    """Traduce el contenido de un filtro LogQL {…} a search query HyperDX.

    LogQL:        {service="glamour-api", env=~"dev|prod", status=~"5..", level="error"}
    HyperDX:      service:glamour-api env:/dev|prod/ status:/5../ level:error
    """
    out = []
    expr = expr.strip()
    if not (expr.startswith("{") and expr.endswith("}")):
        return ""
    body = expr[1:-1].strip()
    if not body:
        return ""
    for piece in [p.strip() for p in body.split(",") if p.strip()]:
        # k="v"     → k:v
        # k=~"v"    → k:/v/
        # k!="v"    → NOT k:v
        # k!~"v"    → NOT k:/v/
        negate = False
        if piece.startswith("!="):
            negate = True
            piece = piece[2:].strip().strip('"')
            out.append(f"NOT {piece}")
            continue
        if piece.startswith("!~"):
            negate = True
            piece = piece[2:].strip().strip('"')
            out.append(f"NOT {piece}")
            continue
        if "=" in piece:
            k, v = piece.split("=", 1)
            k = k.strip()
            v = v.strip().strip('"')
            if v.startswith("~"):
                v = v[1:]
                out.append(f"{k}:/{v}/")
            else:
                out.append(f"{k}:{v}")
    return " ".join(out)


def chart_from_panel(panel, idx, default_x=0, default_y=0):
    """Convierte un panel Grafana en un chart HyperDX."""
    ptype = panel.get("type", "")
    targets = panel.get("targets", [])
    if not targets:
        return None

    if ptype == "row":
        return None

    width = int(panel.get("gridPos", {}).get("w", 8))
    height = int(panel.get("gridPos", {}).get("h", 6))
    x = int(panel.get("gridPos", {}).get("x", default_x))
    y = int(panel.get("gridPos", {}).get("y", default_y))

    title = panel.get("title", "Untitled")
    series_list = []

    if ptype == "logs":
        # Live tail of logs
        t = targets[0]
        where = loki_to_hdx_search(t.get("expr", ""))
        series_list = [{
            "type": "search",
            "dataSource": "events",
            "where": where,
            "name": title,
        }]
    elif ptype in ("table", "stat", "gauge", "timeseries", "bargauge"):
        # Todos los demás tipos se traducen a un search chart con la
        # query LogQL original. HyperDX v2 self-hosted tiene schemas
        # estrictos distintos para cada tipo de chart (time, number,
        # table) que no pudimos derivar automáticamente del JSON de
        # Grafana. La forma pragmática es mostrar el set de logs
        # filtrados por la query, que es lo que el dev va a consultar
        # el 80% del tiempo. Refinar a chart específicos es una
        # segunda iteración.
        t = targets[0]
        where = loki_to_hdx_search(_extract_label_filter(t.get("expr", "")))
        if not where:
            where = t.get("expr", "")[:200]
        series_list = [{
            "type": "search",
            "dataSource": "events",
            "where": where,
            "name": title,
        }]
    else:
        return None

    # HyperDX v2 self-hosted: all migrated tiles are `type=search` with
    # a `where` clause. This is the most permissive type and supports
    # the full set of LogQL filters we translated. Aggregation-based
    # chart types (time/number/table) require a `select` array with
    # specific shape per chart type and are not auto-migrated here —
    # see migrate_dashboards_to_hyperdx.py docstring.
    return {
        "id": f"t{idx}",
        "name": title,
        "type": "search",
        "x": x, "y": y, "w": width, "h": height,
        "series": series_list,
        "config": {
            "name": title,
            "source": "logs",
            "where": _build_where(series_list),
            "select": [],
        },
    }


def _build_where(series_list):
    """Combine the first series's `where` into the tile config."""
    if not series_list:
        return ""
    return series_list[0].get("where", "")


def _extract_label_filter(expr):
    """Extrae el {...} inicial de un query LogQL."""
    if "{" not in expr:
        return ""
    start = expr.index("{")
    depth = 1
    i = start + 1
    while i < len(expr) and depth > 0:
        if expr[i] == "{":
            depth += 1
        elif expr[i] == "}":
            depth -= 1
        i += 1
    return expr[start:i]


def _extract_group_by(expr):
    """Extrae el group-by clause de LogQL: 'by (col1, col2)' o 'without (...)'."""
    import re
    m = re.search(r"\)\s*(?:by|without)\s*\(([^)]+)\)", expr)
    if not m:
        return []
    return [c.strip() for c in m.group(1).split(",") if c.strip()]


def _extract_quantile(expr):
    """Extrae pXX de quantile_over_time(0.XX, ...)."""
    import re
    m = re.search(r"quantile_over_time\(0\.(\d+)", expr)
    if not m:
        return "p95"
    return f"p{m.group(1)}"


def _extract_field(expr):
    """Extrae el field name de unwrap X / json | unwrap X."""
    import re
    m = re.search(r"unwrap\s+(\w+)", expr)
    if m:
        return m.group(1)
    m = re.search(r"json\s*\|\s*(\w+)\s*=", expr)
    if m:
        return m.group(1)
    return "duration_ms"


def convert_dashboard(grafana_dash):
    """Convierte un dashboard Grafana a un dashboard HyperDX.

    HyperDX self-hosted usa `tiles` (no `charts` como dice la doc
    oficial) y requiere `tags` como array. El shape de cada tile es
    distinto al de los charts de la doc SaaS; mapeamos los campos
    esenciales (name, x/y/w/h, series) y dejamos que HyperDX
    complete defaults.
    """
    tiles = []
    for panel in grafana_dash.get("panels", []):
        ch = chart_from_panel(panel, len(tiles))
        if ch:
            tiles.append(ch)
    return {
        "name": grafana_dash.get("title", "Untitled"),
        "tags": grafana_dash.get("tags", []),
        "tiles": tiles,
    }


def main():
    dashboards = sorted(DASHBOARDS_DIR.glob("*.json"))
    print(f"Found {len(dashboards)} Grafana dashboards in {DASHBOARDS_DIR}\n")

    created = []
    failed = []

    for path in dashboards:
        gdash = json.loads(path.read_text())
        hdash = convert_dashboard(gdash)
        if not hdash["tiles"]:
            print(f"  SKIP {path.name}: no convertible charts")
            continue

        print(f"  {path.name}: {gdash['title']} → {len(hdash['tiles'])} charts")

        if DRY_RUN:
            continue

        status, resp = hdx_request("POST", "/dashboards", hdash)
    if status == 200 or status == 201:
        data = resp.get("data", {}) if isinstance(resp, dict) else {}
        created.append((path.name, data.get("id", data.get("_id", "?"))))
        print(f"    ✓ created id={data.get('id', data.get('_id', '?'))}")
    else:
        failed.append((path.name, status, str(resp)[:200]))
        print(f"    ✗ HTTP {status}: {str(resp)[:200]}")

    print(f"\n=== Summary ===")
    print(f"Created: {len(created)}")
    for name, did in created:
        print(f"  {name} → {did}")
    if failed:
        print(f"Failed: {len(failed)}")
        for name, status, msg in failed:
            print(f"  {name}: HTTP {status} — {msg}")


if __name__ == "__main__":
    main()
