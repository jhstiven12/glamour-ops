#!/usr/bin/env python3
"""Aplica mejoras pendientes a los 10 dashboards de Grafana.

Fixes:
1. Links cruzados: cada dashboard linkea a los otros 9
2. Annotations de deploy en business, logs, pii, sink
3. Variable $env en errors, funnel, pii, requests, sink
4. Rows en funnel
5. $env en queries de command-center (panels 5, 31, 32)
6. Descriptions genéricas en pii (panels 2, 3)
7. SLO thresholds en timeseries (services panel 3, pii panels 11/12)
8. Sidebar navigation links status-table agregado a command-center y todos
"""
import json, pathlib, copy

DASH_DIR = pathlib.Path("/home/johanhome/Documents/GLAMOUR/glamour-go/deploy/grafana/dashboards")

# ─── Catálogo de links por dashboard ───
ALL_DASHBOARDS = [
    {"uid": "glamour-command-center", "title": "Command Center"},
    {"uid": "glamour-services",       "title": "Services Overview"},
    {"uid": "glamour-requests",        "title": "Requests & Status"},
    {"uid": "glamour-errors",          "title": "Errors & Latency"},
    {"uid": "glamour-status-table",    "title": "Service Status Table"},
    {"uid": "glamour-logs",            "title": "Live Logs"},
    {"uid": "glamour-business",        "title": "Business KPIs"},
    {"uid": "glamour-funnel",          "title": "Conversion Funnel"},
    {"uid": "glamour-pii",             "title": "PII Audit"},
    {"uid": "glamour-sink",             "title": "Loki Sink Health"},
]

DEPLOY_ANNOTATION = {
    "name": "Deploys (release changes)",
    "datasource": "Loki",
    "enable": True,
    "iconColor": "rgba(0, 211, 255, 1)",
    "titleFormat": "deploy {release}",
    "expr": '{service=~"glamour-(api|pos)"} | json | message=~".*starting.*"',
    "tagKeys": "service,release"
}

ENV_VARIABLE = {
    "name": "env",
    "type": "query",
    "datasource": "Loki",
    "query": "label_values(env)",
    "refresh": 2,
    "includeAll": True,
    "multi": True,
    "current": {"selected": True, "text": "All", "value": "$__all"},
    "label": "Env"
}

def build_links(current_uid):
    """Construye lista de links a todos los dashboards excepto el actual."""
    links = []
    for d in ALL_DASHBOARDS:
        if d["uid"] == current_uid:
            continue
        is_back = d["uid"] == "glamour-command-center"
        title = f"← {d['title']}" if is_back else d["title"]
        links.append({
            "title": title,
            "url": f"/d/{d['uid']}",
            "type": "link",
            "icon": "external link",
            "targetBlank": False
        })
    return links

def apply_links(data, uid):
    data["links"] = build_links(uid)

def apply_annotations(data):
    if "annotations" not in data or not data.get("annotations", {}).get("list"):
        data["annotations"] = {"list": [copy.deepcopy(DEPLOY_ANNOTATION)]}
    else:
        existing = data["annotations"]["list"]
        if not any(a.get("name", "").startswith("Deploy") for a in existing):
            existing.insert(0, copy.deepcopy(DEPLOY_ANNOTATION))

def apply_env_variable(data):
    templating = data.get("templating", {})
    if "list" not in templating:
        templating["list"] = []
    if not any(v.get("name") == "env" for v in templating["list"]):
        templating["list"].insert(0, copy.deepcopy(ENV_VARIABLE))
    data["templating"] = templating

def apply_env_to_storefront_queries(data):
    """Agrega env=~\"$env\" a queries de storefront-events que no lo tienen."""
    for panel in data.get("panels", []):
        for target in panel.get("targets", []):
            expr = target.get("expr", "")
            if not expr:
                continue
            # Pattern: {service="storefront-events"} without env
            if 'service="storefront-events"' in expr and 'env=~' not in expr:
                expr = expr.replace(
                    '{service="storefront-events"}',
                    '{service="storefront-events", env=~"$env"}'
                )
                target["expr"] = expr

def apply_env_to_all_queries(data):
    """Agrega env=~\"$env\" a todos los selectors de label que no lo tienen."""
    for panel in data.get("panels", []):
        for target in panel.get("targets", []):
            expr = target.get("expr", "")
            if not expr:
                continue
            # Si no tiene env=~ en el primer selector {service=...
            # Solo aplica a queries con labels de Loki (que tienen {service=)
            if 'service=~' in expr and 'env=~' not in expr:
                # Insertar env=~"$env" después del primer {
                expr = expr.replace(
                    '{service=~',
                    '{env=~"$env", service=~',
                    1  # solo la primera ocurrencia
                )
                target["expr"] = expr
            elif 'service="' in expr and 'env=~' not in expr:
                expr = expr.replace(
                    '{service="',
                    '{env=~"$env", service="',
                    1
                )
                target["expr"] = expr

def add_funnel_rows(data):
    """Agrega rows al dashboard de funnel que no tiene ninguno."""
    panels = data.get("panels", [])
    if any(p.get("type") == "row" for p in panels):
        return  # ya tiene rows

    # Layout original:
    # id=1  timeseries y=0  h=8  w=24  "Conversion funnel"
    # id=2  stat y=8 h=4 w=6  "Conversion rate"
    # id=3  stat y=8 h=4 w=6  "Cart abandonment"
    # id=4  stat y=8 h=4 w=6  "Revenue"
    # id=5  stat y=8 h=4 w=6  "Failed payments"
    # id=6  timeseries y=12 h=8 w=12 "Revenue rate"
    # id=7  bargauge  y=12 h=8 w=12 "Top 10 productos"
    # id=8  logs      y=20 h=8 w=24 "Recent events"

    # Nuevo layout con rows:
    # row  y=0  h=1  "Funnel events"
    # id=1 timeseries y=1 h=8 w=24
    # row y=9 h=1 "Conversion KPIs"
    # id=2-5 stats y=10 h=4 w=6 each
    # row y=14 h=1 "Revenue & products"
    # id=6 timeseries y=15 h=8 w=12
    # id=7 bargauge y=15 h=8 w=12
    # row y=23 h=1 "Recent events"
    # id=8 logs y=24 h=8 w=24

    new_rows = [
        {"id": 100, "type": "row", "title": "Funnel events",
         "gridPos": {"x": 0, "y": 0, "w": 24, "h": 1}, "transparent": True},
        {"id": 101, "type": "row", "title": "Conversion KPIs",
         "gridPos": {"x": 0, "y": 9, "w": 24, "h": 1}, "transparent": True},
        {"id": 102, "type": "row", "title": "Revenue & products",
         "gridPos": {"x": 0, "y": 14, "w": 24, "h": 1}, "transparent": True},
        {"id": 103, "type": "row", "title": "Recent events (drill-down)",
         "gridPos": {"x": 0, "y": 23, "w": 24, "h": 1}, "transparent": True},
    ]

    # Shift panels
    shifts = {
        1: {"y": 1},   # timeseries
        2: {"y": 10},  # stats
        3: {"y": 10},
        4: {"y": 10},
        5: {"y": 10},
        6: {"y": 15},  # timeseries
        7: {"y": 15},  # bargauge
        8: {"y": 24},  # logs
    }

    for p in panels:
        pid = p.get("id")
        if pid in shifts:
            p["gridPos"].update(shifts[pid])

    # Insert rows at the beginning, maintain sort order
    panels.extend(new_rows)
    panels.sort(key=lambda p: (p.get("gridPos", {}).get("y", 0), p.get("gridPos", {}).get("x", 0)))

def fix_pii_descriptions(data):
    """Corrige descriptions genéricas en pii.json panels 2 y 3."""
    for p in data.get("panels", []):
        pid = p.get("id")
        if pid == 2:
            p["description"] = "Number of log entries that triggered at least one PII redaction. Healthy = any count; spike = investigate deploy or credential-stuffing."
        elif pid == 3:
            p["description"] = "Total number of PII fields redacted (sum of pii_redactions across all entries). Each entry can have multiple redactions (email + card + key)."

def add_slo_thresholds(data):
    """Agrega thresholds SLO a timeseries que no los tienen."""
    for p in data.get("panels", []):
        if p.get("type") != "timeseries":
            continue
        fc = p.get("fieldConfig", {})
        defaults = fc.get("defaults", {})
        custom = defaults.get("custom", {})

        # Si no tiene thresholds, no agregar (dependerá del panel)
        if "thresholds" not in defaults:
            continue

        # Si tiene thresholds pero no thresholdsStyle, agregar line
        if "thresholds" in defaults and "thresholdsStyle" not in custom:
            custom["thresholdsStyle"] = {"mode": "line", "fill": False}
            custom["lineStyle"] = {"fill": "dash"}

def add_error_rate_thresholds_to_services(data):
    """Services panel 3 (Error rate) necesita thresholds yellow=1, red=10."""
    for p in data.get("panels", []):
        if p.get("id") == 3 and p.get("title", "").startswith("Error rate"):
            fc = p.get("fieldConfig", {})
            defaults = fc.get("defaults", {})
            defaults["thresholds"] = {
                "mode": "absolute",
                "steps": [
                    {"color": "green", "value": None},
                    {"color": "yellow", "value": 1},
                    {"color": "red", "value": 10}
                ]
            }
            custom = defaults.get("custom", {})
            custom["thresholdsStyle"] = {"mode": "line", "fill": False}
            custom["lineStyle"] = {"fill": "dash"}

def add_pii_ts_thresholds(data):
    """PII timeseries panels 11 y 12 necesitan thresholds."""
    for p in data.get("panels", []):
        pid = p.get("id")
        if pid not in (11, 12):
            continue
        fc = p.get("fieldConfig", {})
        defaults = fc.get("defaults", {})
        defaults["thresholds"] = {
            "mode": "absolute",
            "steps": [
                {"color": "green", "value": None},
                {"color": "yellow", "value": 10},
                {"color": "red", "value": 50}
            ]
        }
        custom = defaults.get("custom", {})
        custom["thresholdsStyle"] = {"mode": "line", "fill": False}
        custom["lineStyle"] = {"fill": "dash"}

# ──────────────────────────────────────────────────────────
# Procesar cada dashboard
# ──────────────────────────────────────────────────────────
fixes_applied = {}

for d_file in sorted(DASH_DIR.glob("glamour-*.json")):
    uid = d_file.stem
    with open(d_file) as f:
        data = json.load(f)

    fixes = []

    # 1. Links cruzados
    apply_links(data, uid)
    fixes.append("links")

    # 2. Annotations (business, logs, pii, sink)
    needs_annotations = uid in ("glamour-business", "glamour-logs", "glamour-pii", "glamour-sink")
    if needs_annotations:
        apply_annotations(data)
        fixes.append("annotations")

    # 3. Variable $env (errors, funnel, pii, requests, sink)
    needs_env = uid in ("glamour-errors", "glamour-funnel", "glamour-pii", "glamour-requests", "glamour-sink")
    if needs_env:
        apply_env_variable(data)
        fixes.append("+$env var")
        # Aplicar $env a queries
        apply_env_to_all_queries(data)
        fixes.append("+$env queries")

    # 4. Rows en funnel
    if uid == "glamour-funnel":
        add_funnel_rows(data)
        fixes.append("+4 rows")

    # 5. $env en queries de command-center (storefront-events)
    if uid == "glamour-command-center":
        apply_env_to_storefront_queries(data)
        fixes.append("+$env storefront queries")

    # 6. PII descriptions genéricas
    if uid == "glamour-pii":
        fix_pii_descriptions(data)
        fixes.append("descriptions")

    # 7. SLO thresholds en services panel 3
    if uid == "glamour-services":
        add_error_rate_thresholds_to_services(data)
        fixes.append("+SLO error rate")

    # 7b. PII timeseries thresholds
    if uid == "glamour-pii":
        add_pii_ts_thresholds(data)
        fixes.append("+SLO redaction rate")

    # 8. General: asegurar SLO threshold lines en timeseries con thresholds existentes
    add_slo_thresholds(data)

    # Bump version
    data["version"] = data.get("version", 1) + 1

    with open(d_file, "w") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)

    fixes_applied[uid] = fixes
    n_panels = len(data.get("panels", []))
    n_links = len(data.get("links", []))
    n_vars = len(data.get("templating", {}).get("list", []))
    has_ann = bool(data.get("annotations", {}).get("list"))
    print(f"  ✓ {uid:45s} {n_panels:2d}p  {n_links:2d}links  {n_vars}vars  ann={'✓' if has_ann else '✗'}  fixes: {', '.join(fixes)}")

print(f"\nTotal: {len(fixes_applied)} dashboards procesados")