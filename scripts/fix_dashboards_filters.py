#!/usr/bin/env python3
"""
Limpia los `where` filters de los 10 dashboards GLAMOUR en HyperDX.

Bug origen: `migrate_dashboards_to_hyperdx.py` generó placeholders tipo
`env:/"$env/`, `service:/"$service/`, `level:/"$level/`, etc., que
nunca se interpolaron. Esos filtros son regex Lucene inválidos y los
tiles devuelven 0 aunque haya datos reales en ClickHouse.

Estrategia: parsear el `where` como lista de tokens `key:value` y
descartar los que contengan `$PLACEHOLDER` o regexes malformados.
"""
import json
import os
import re
import sys
import urllib.request
import urllib.error

HYPERDX_URL = os.environ.get("HYPERDX_URL", "http://localhost:8000")
DRY_RUN = "--apply" not in sys.argv

PLACEHOLDER_RE = re.compile(r"\$[\w-]+")
# tokens que contengan `/"/"X.../` o `/"X/`  con un $ adentro son malformados
BROKEN_TOKEN_RE = re.compile(
    r"\b\w+:/\$[\w-]+/|"            # env:/"$env/  service:/"$service/
    r"\b\w+:/\$[\w-]+\|.*?/|"       # service:/"$service|glamour-(api|pos)/
    r'\b\w+:/"[\w\-|()]+/|'         # service:/"glamour-(api|pos)/  (sin $)
    r'\b\w+:/"\$|"[^"]*\$|"'        # cualquier /"$X"  suelto
)


def hdx(method, path, body=None):
    req = urllib.request.Request(
        HYPERDX_URL + path,
        data=json.dumps(body).encode() if body is not None else None,
        method=method,
    )
    req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.loads(r.read().decode() or "null")
    except urllib.error.HTTPError as e:
        body = e.read().decode(errors="replace")
        raise RuntimeError(f"{method} {path} -> {e.code}: {body}") from e


def clean_where(where: str) -> str:
    if not where:
        return ""
    if "$" not in where and not re.search(r'/"[^"]*?/[^"]', where):
        return where
    tokens = where.split()
    kept = []
    for tok in tokens:
        if "$" in tok:
            continue
        if re.search(r'/".*?/"', tok) and tok.count('"') > 0:
            if re.search(r'/\$|"[^"]*\$|"', tok):
                continue
            if "/" in tok and tok.startswith('service:/"') and "(" in tok:
                m = re.match(r'(\w+):/"([^"]+)/"', tok)
                if m:
                    key, val = m.group(1), m.group(2)
                    tok = f"{key}:/^{val}$/"
        kept.append(tok)
    return " ".join(kept)


def main():
    dashboards = hdx("GET", "/dashboards")
    print(f"Dashboards: {len(dashboards)}\n")

    fixed = 0
    skipped = 0
    for d in dashboards:
        tiles = d.get("tiles", [])
        changed = False
        for t in tiles:
            cfg = t.get("config") or {}
            where = cfg.get("where", "")
            new_where = clean_where(where)
            if new_where != where:
                old = where[:60] + ("..." if len(where) > 60 else "")
                new = new_where[:60] + ("..." if len(new_where) > 60 else "")
                print(f"  [{d['name']}] {t.get('name','?')[:30]}")
                print(f"    -  {old!r}")
                print(f"    +  {new!r}")
                cfg["where"] = new_where
                t["config"] = cfg
                changed = True
                fixed += 1
        if changed and not DRY_RUN:
            hdx("PATCH", f"/dashboards/{d['_id']}", d)
            print(f"  PATCH {d['_id']} OK")
        elif changed:
            skipped += 1

    action = "DRY-RUN" if DRY_RUN else "APPLIED"
    print(f"\n{action}: {fixed} filtros limpios en {skipped if DRY_RUN else fixed and '?'} dashboards")


if __name__ == "__main__":
    main()
