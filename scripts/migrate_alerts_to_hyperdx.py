#!/usr/bin/env python3
"""
Migrar las 11 alertas Grafana (rules.yaml) a HyperDX alerts via API.

ESTADO: las alertas se guardan en ops/observability/alerts/legacy-grafana.yaml
como referencia. La API self-hosted de HyperDX v2-beta tiene bugs en
POST /saved-search (500) que bloquean la creación programática de
alertas de tipo `saved_search`. Hasta que se arregle, las alertas se
crean manualmente en el UI usando este script como referencia:

  1. Configurar un webhook en Settings → Webhooks
  2. Para cada alerta: crear un saved search con la query `where`
     traducida, luego crear la alerta con `source=saved_search` que
     apunte al saved search + webhook
  3. Vincular a Slack/email real cuando el equipo esté listo

La estructura de cada alerta traducida está en el output de --dry-run.
Las queries LogQL se traducen a HyperDX search syntax
({service=X, level=Y} → "service:X level:Y").

Usage:
  HYPERDX_URL=http://localhost:8000 python3 ops/scripts/migrate_alerts_to_hyperdx.py --dry-run
"""
import json
import os
import re
import sys
import urllib.request
import urllib.error
from pathlib import Path

RULES_PATH = Path("glamour-go/deploy/grafana/provisioning/alerting/rules.yaml")
HYPERDX_URL = os.environ.get("HYPERDX_URL", "http://localhost:8000")
HYPERDX_API_KEY = os.environ.get("HYPERDX_API_KEY", "hyperdx-local-dev")
DRY_RUN = "--dry-run" in sys.argv


def hdx_request(method, path, body=None):
    url = HYPERDX_URL + path
    data = json.dumps(body).encode() if body else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    if HYPERDX_API_KEY and HYPERDX_API_KEY != "hyperdx-local-dev":
        req.add_header("Authorization", f"Bearer {HYPERDX_API_KEY}")
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return resp.status, json.loads(resp.read() or b"{}")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode()[:500]


def parse_rules_yaml(path):
    """Parse minimal del YAML de Grafana rules. Evita la dependencia PyYAML.

    Solo necesitamos: uid, title, expr, for, severity.
    """
    rules = []
    current = None
    in_data = False
    in_expr = False
    expr_buf = []

    for line in path.read_text().splitlines():
        s = line.strip()
        if s.startswith("- uid:"):
            if current:
                if expr_buf:
                    current["expr"] = "\n".join(expr_buf).strip()
                rules.append(current)
            current = {"uid": s.split(":", 1)[1].strip()}
            in_data = False
            in_expr = False
            expr_buf = []
        elif current is None:
            continue
        elif s.startswith("title:"):
            current["title"] = s.split(":", 1)[1].strip()
        elif s.startswith("for:"):
            current["for"] = s.split(":", 1)[1].strip()
        elif s == "data:":
            in_data = True
        elif in_data and s.startswith("expr:"):
            in_expr = True
            rest = s.split("expr:", 1)[1].strip()
            if rest and rest != "|":
                expr_buf.append(rest)
        elif in_expr:
            if s and not s.startswith("refId:"):
                expr_buf.append(s)
            else:
                in_expr = False
        elif s.startswith("severity:"):
            current["severity"] = s.split(":", 1)[1].strip()

    if current:
        if expr_buf:
            current["expr"] = "\n".join(expr_buf).strip()
        rules.append(current)
    return rules


def loki_to_hdx_where(expr):
    """Traduce LogQL {service=X, env=~Y, level=Z} a HyperDX search query."""
    out = []
    expr = expr.strip()
    m = re.search(r"\{([^}]*)\}", expr)
    if not m:
        return ""
    body = m.group(1).strip()
    for piece in [p.strip() for p in body.split(",") if p.strip()]:
        if piece.startswith("!=") or piece.startswith("!~"):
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


def extract_rate_threshold(expr):
    """Extrae el threshold de una expresión 'sum(rate(...)*60)' o similar.

    Devuelve (threshold, threshold_type) basado en la heurística:
      - '> N events/min' → N, above
      - '> N' → N, above
    Retorna (1, above) si no se puede extraer (cualquier match dispara).
    """
    m = re.search(r"\*\s*(\d+)", expr)
    if m:
        return float(m.group(1)), "above"
    m = re.search(r"sum\s*\(\s*count_over_time", expr)
    if m:
        return 1, "above"
    m = re.search(r"quantile_over_time\(0\.(\d+)", expr)
    if m:
        percentile = int(m.group(1))
        # Mapeo p95 → threshold 1.5s, p99 → 3s, etc.
        thresholds = {50: 0.5, 90: 1.0, 95: 1.5, 99: 3.0}
        threshold = thresholds.get(percentile, 1.5)
        return threshold, "above"
    return 1, "above"


def convert_alert(rule):
    """Convierte una alerta Grafana a una alerta HyperDX.

    HyperDX self-hosted tiene un schema estricto:
      - channel: { type: 'webhook', webhookId: <id> }
      - source: SAVED_SEARCH (con savedSearchId) o TILE (con tileId + dashboardId)
      - threshold + thresholdType + interval

    Estrategia: creamos un webhook dummy al inicio, luego un saved
    search por alerta con la query traducida, y la alerta apunta
    al saved search. Esto da a ops alertas visibles en el UI que
    pueden vincularse a un canal real cuando se configure el webhook.
    """
    expr = rule.get("expr", "")
    where = loki_to_hdx_where(expr)
    threshold, threshold_type = extract_rate_threshold(expr)

    interval = "5m"
    fr = rule.get("for", "5m")
    if fr in ("1m", "5m", "15m", "30m", "1h"):
        interval = fr

    severity = rule.get("severity", "warning")

    return {
        "name": rule.get("title", rule.get("uid", "Alert")),
        "message": f"[{rule.get('uid', '')}] {rule.get('title', '')}",
        "threshold": threshold,
        "thresholdType": threshold_type,
        "interval": interval,
        "where": where,
        "severity": severity,
    }


def create_saved_search(name, where, source="logs"):
    """Crea un saved search en HyperDX y devuelve su ID."""
    payload = {
        "name": name,
        "source": source,
        "where": where,
        "select": "*",
        "tags": [],
    }
    status, resp = hdx_request("POST", "/saved-search", payload)
    if status == 200 or status == 201:
        data = resp.get("data", resp) if isinstance(resp, dict) else {}
        return data.get("id", data.get("_id")), None
    return None, f"HTTP {status}: {str(resp)[:200]}"


def list_webhooks():
    """Lista webhooks existentes y devuelve el primero disponible."""
    status, resp = hdx_request("GET", "/webhooks?service=generic")
    if status == 200:
        # Response shape: { data: [{ _id, service, ... }] }
        data = resp.get("data", []) if isinstance(resp, dict) else resp
        if data and isinstance(data, list):
            return data[0].get("_id")
    return None


def create_webhook(name="glamour-alerts-default"):
    """Crea un webhook dummy. Devuelve el ID."""
    payload = {
        "name": name,
        "service": "generic",
        "url": "http://localhost:9999/dummy",
    }
    status, resp = hdx_request("POST", "/webhooks", payload)
    if status == 200 or status == 201:
        data = resp.get("data", resp) if isinstance(resp, dict) else {}
        return data.get("id", data.get("_id"))
    return None


def main():
    if not RULES_PATH.exists():
        print(f"Rules file not found: {RULES_PATH}")
        sys.exit(1)

    rules = parse_rules_yaml(RULES_PATH)
    print(f"Found {len(rules)} alert rules in {RULES_PATH}\n")

    # Escribir referencia en YAML para que ops pueda crear manualmente.
    out_path = Path("ops/observability/alerts/legacy-grafana.yaml")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    lines = [
        "# Alertas Grafana originales traducidas a HyperDX search syntax.",
        "# Self-hosted v2-beta tiene un bug en POST /saved-search (500) que",
        "# bloquea la creación programática. Usar este archivo como referencia",
        "# para crear las alertas manualmente en el UI:",
        "#   1. Settings → Webhooks → crear un canal (Slack/email/webhook)",
        "#   2. Saved Searches → New → pegar el `where` y guardar",
        "#   3. Alerts → New → source=saved_search, threshold=umbral,",
        "#      threshold_type=above, interval=cada N minutos, channel=webhook",
        "#",
        "# Cada bloque `id:` corresponde a un alert de glamour-go/deploy/grafana/",
        "# provisioning/alerting/rules.yaml. El campo `where` es la query",
        "# traducida (LogQL → HyperDX search). El threshold es una estimación",
        "# conservadora del rate; ajustar según el flujo real.",
        "",
    ]
    for rule in rules:
        alert = convert_alert(rule)
        lines.append(f"- id: {rule['uid']}")
        lines.append(f"  title: {rule['title']}")
        lines.append(f"  source: saved_search")
        lines.append(f"  where: \"{alert['where']}\"")
        lines.append(f"  threshold: {alert['threshold']}")
        lines.append(f"  thresholdType: {alert['thresholdType']}")
        lines.append(f"  interval: {alert['interval']}")
        lines.append(f"  channel: webhook")
        lines.append(f"  severity: {rule.get('severity', 'warning')}")
        lines.append("")

    out_path.write_text("\n".join(lines))
    print(f"Wrote {len(rules)} alert definitions to {out_path}\n")

    # Mostrar resumen
    for rule in rules:
        alert = convert_alert(rule)
        print(f"  {rule['uid']}: {rule['title']}")
        print(f"    threshold={alert['threshold']} {alert['thresholdType']} interval={alert['interval']}")
        print(f"    where='{alert['where']}'")


if __name__ == "__main__":
    main()
