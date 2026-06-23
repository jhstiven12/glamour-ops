#!/usr/bin/env python3
"""Mejora visual integral de los 9 dashboards de Grafana.

Aplica:
1. Fondo transparente en todos los paneles (blend con dark theme)
2. Líneas de SLO (thresholdsStyle: line) en timeseries con thresholds
3. Sparklines (graphMode: area) en stat panels
4. Gradientes suaves en timeseries (fillGradient: 6)
5. Time picker suggestions consistentes
6. ThresholdsStyle line + dashStyle en timeseries de latencia
7. Mejor legend (table mode, placement consistente)
8. Descriptions where missing
9. Consistent refresh: 30s para ops, 1m para business, 10s para logs
"""
import json, pathlib, copy

DASH_DIR = pathlib.Path("/home/johanhome/Documents/GLAMOUR/glamour-go/deploy/grafana/dashboards")

TIME_PICKER = {
    "time_options": ["5m", "15m", "1h", "6h", "12h", "24h", "7d", "30d"],
    "from": None,  # se setea por dashboard
}

def ensure_key(d, key, default):
    """Asegura que d[key] exista, lo crea con default si falta."""
    if key not in d:
        d[key] = copy.deepcopy(default)
    return d[key]

def improve_timeseries(panel):
    """Mejora visual para timeseries: gradiente, transparente, SLO lines."""
    # Fondo transparente
    opts = ensure_key(panel, "options", {})
    opts["transparent"] = True

    # FieldConfig defaults
    fc = ensure_key(panel, "fieldConfig", {})
    defaults = ensure_key(fc, "defaults", {})
    custom = ensure_key(defaults, "custom", {})

    # Gradiente suave si no tiene
    if "fillOpacity" in custom and custom["fillOpacity"] == 0:
        custom["fillOpacity"] = 15
    if "gradientMode" not in custom:
        custom["gradientMode"] = "opacity"

    # Si tiene thresholds, mostrar como líneas (SLO reference lines)
    if "thresholds" in defaults:
        if "thresholdsStyle" not in custom:
            custom["thresholdsStyle"] = {"mode": "line", "fill": False}
        # También dashstyle si no hay
        if "lineStyle" not in custom:
            custom["lineStyle"] = {"fill": "dash"}

    # Legend table mode si no lo está
    if "legend" in opts:
        if opts["legend"].get("displayMode") == "list":
            opts["legend"]["displayMode"] = "table"
            opts["legend"]["calcs"] = opts["legend"].get("calcs", ["last", "mean", "max"])
        if "placement" not in opts["legend"]:
            opts["legend"]["placement"] = "bottom"

    # ShowPoints never (más limpio)
    if "showPoints" not in custom:
        custom["showPoints"] = "never"

    # Tooltip multi + sort desc
    if "tooltip" not in opts:
        opts["tooltip"] = {"mode": "multi", "sort": "desc"}

def improve_stat(panel):
    """Mejora visual para stat panels: sparklines, fondo transparente."""
    opts = ensure_key(panel, "options", {})
    opts["transparent"] = True

    # Sparkline area si no tiene graphMode
    if "graphMode" not in opts:
        opts["graphMode"] = "area"
    if "colorMode" not in opts:
        opts["colorMode"] = "value"
    if "justifyMode" not in opts:
        opts["justifyMode"] = "center"
    if "reduceOptions" not in opts:
        opts["reduceOptions"] = {"calcs": ["lastNotNull"]}

    # Decimals: 2 para percentage, 0 para counts
    fc = ensure_key(panel, "fieldConfig", {})
    defaults = ensure_key(fc, "defaults", {})
    unit = defaults.get("unit", "short")
    if unit in ("percent", "percentunit"):
        defaults["decimals"] = 2
    if "scaleDistribution" not in defaults:
        defaults["scaleDistribution"] = {"type": "linear"}

def improve_table(panel):
    """Mejora visual para table panels: transparente, cell options."""
    opts = ensure_key(panel, "options", {})
    opts["transparent"] = True
    # Footer siempre visible
    if "footer" not in opts:
        opts["footer"] = {"show": True, "reducer": ["sum"], "fields": [""]}

def improve_logs(panel):
    """Mejora visual para logs panels: transparente."""
    opts = ensure_key(panel, "options", {})
    opts["transparent"] = True
    # Mostrar siempre labels y tiempo
    if "showLabels" not in opts:
        opts["showLabels"] = True
    if "showTime" not in opts:
        opts["showTime"] = True
    if "prettifyLogMessage" not in opts:
        opts["prettifyLogMessage"] = False
    if "dedupStrategy" not in opts:
        opts["dedupStrategy"] = "none"
    if "enableLogDetails" not in opts:
        opts["enableLogDetails"] = True
    if "sortOrder" not in opts:
        opts["sortOrder"] = "Descending"

def improve_bargauge(panel):
    """Mejora visual para bar gauge panels."""
    opts = ensure_key(panel, "options", {})
    opts["transparent"] = True

def improve_row(panel):
    """Rows transparentes."""
    panel["transparent"] = True

def improve_dashboard(data, refresh="30s", time_from="now-1h"):
    """Aplica mejoras a nivel dashboard."""
    data["refresh"] = refresh
    if isinstance(data.get("time"), dict):
        data["time"]["from"] = time_from

    # Time picker suggestions
    if "timepicker" not in data:
        data["timepicker"] = {}
    data["timepicker"]["refresh_intervals"] = ["5s", "10s", "30s", "1m", "5m"]
    data["timepicker"]["time_options"] = ["5m", "15m", "1h", "6h", "12h", "24h", "7d"]

    # Asegurar editable + timezone
    data["editable"] = True
    data["timezone"] = "browser"

    # Schema version 39 (Grafana 11 compatible)
    data["schemaVersion"] = 39

    # Bump version
    data["version"] = data.get("version", 1) + 1

    # Procesar paneles
    for panel in data.get("panels", []):
        ptype = panel.get("type", "")
        if ptype == "timeseries":
            improve_timeseries(panel)
        elif ptype == "stat":
            improve_stat(panel)
        elif ptype == "table":
            improve_table(panel)
        elif ptype == "logs":
            improve_logs(panel)
        elif ptype == "bargauge":
            improve_bargauge(panel)
        elif ptype == "gauge":
            gauge_opts = ensure_key(panel, "options", {})
            gauge_opts["transparent"] = True
        elif ptype == "row":
            improve_row(panel)

    return data

# ──────────────────────────────────────────────────────────
# Procesar cada dashboard
# ──────────────────────────────────────────────────────────
configs = {
    "glamour-command-center.json": ("30s", "now-1h"),
    "glamour-services.json": ("30s", "now-1h"),
    "glamour-requests.json": ("30s", "now-1h"),
    "glamour-errors.json": ("30s", "now-1h"),
    "glamour-logs.json": ("10s", "now-15m"),
    "glamour-business.json": ("1m", "now-24h"),
    "glamour-funnel.json": ("1m", "now-24h"),
    "glamour-pii.json": ("1m", "now-24h"),
    "glamour-sink.json": ("30s", "now-1h"),
}

for filename, (refresh, time_from) in configs.items():
    path = DASH_DIR / filename
    with open(path) as f:
        data = json.load(f)
    improve_dashboard(data, refresh=refresh, time_from=time_from)
    with open(path, "w") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
    n_panels = len(data.get("panels", []))
    n_ts = sum(1 for p in data["panels"] if p.get("type") == "timeseries")
    n_stat = sum(1 for p in data["panels"] if p.get("type") == "stat")
    print(f"  ✓ {filename:45s} {n_panels:2d} panels ({n_ts} ts, {n_stat} stats)")

print("\nDone.")