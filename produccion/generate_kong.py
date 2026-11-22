#!/usr/bin/env python3
"""Generates the PRODUCTION kong.yml from the development template.

ops/gateway/kong.yml is still the only source of the routes, the audience,
the limits and the headers. Only what depends on the environment changes here:

  - targets: host.docker.internal:6010/6001/9000 → stack containers
  - token issuer: http://localhost:9000/ → https://auth.<domain>/
  - CORS: localhost:3000-3002 → https://tienda|admin|pos.<domain>
  - the http-log and opentelemetry plugins are removed (Vector and Data Prepper
    are not deployed: they would fail on every request, wasting CPU)
  - the keys block is emptied: sync-jwks.sh adds the ones from the real Authentik

The gateway secret stays as __GATEWAY_SHARED_SECRET__: render.sh fills it in
inside the container, just like in development.

Usage:  generate_kong.py <template> <output> <base_domain>
"""

from __future__ import annotations

import re
import sys


def remove_global_plugin(text: str, name: str) -> str:
    """Deletes `  - name: <name>` up to the next plugin, section comment or
    the end of the file."""
    pattern = re.compile(
        rf"^  - name: {re.escape(name)}\n(?:(?!^  - name: |^  # ──).*\n?)*",
        re.MULTILINE,
    )
    new_text, n = pattern.subn("", text)
    if n != 1:
        sys.exit(f"generate_kong: expected 1 {name} plugin, found {n}")
    return new_text


def main() -> None:
    if len(sys.argv) != 4:
        sys.exit(__doc__)
    template, output, domain = sys.argv[1], sys.argv[2], sys.argv[3].strip().rstrip("/")
    if not re.fullmatch(r"[a-z0-9.-]+", domain):
        sys.exit(f"generate_kong: invalid domain: {domain!r}")
    text = open(template, encoding="utf-8").read()

    replacements = [
        ("url: http://host.docker.internal:6010", "url: http://glamour-api:6010", 1),
        ("url: http://host.docker.internal:6001", "url: http://glamour-pos:6001", 1),
        ("url: http://host.docker.internal:9000", "url: http://glamour-authentik-server:9000", 1),
        ('claims.iss ~= "http://localhost:9000/"', f'claims.iss ~= "https://auth.{domain}/"', 2),
    ]
    for old, new, times in replacements:
        found = text.count(old)
        if found != times:
            sys.exit(f"generate_kong: expected {times}× {old!r} and there are {found}; did ops/gateway/kong.yml change?")
        text = text.replace(old, new)

    dev_origins = (
        "        - http://localhost:3000\n"
        "        - http://localhost:3001\n"
        "        - http://localhost:3002\n"
    )
    if text.count(dev_origins) != 1:
        sys.exit("generate_kong: development CORS origins list not found")
    text = text.replace(
        dev_origins,
        f"        - https://tienda.{domain}\n"
        f"        - https://admin.{domain}\n"
        f"        - https://pos.{domain}\n",
    )

    text = remove_global_plugin(text, "http-log")
    text = remove_global_plugin(text, "opentelemetry")

    # IdP keys: out with the development ones. sync-jwks.sh (inject_key.py)
    # rewrites whatever sits between the markers.
    block = re.compile(
        r"(      # BEGIN-AUTHENTIK-KEYS[^\n]*\n).*?(      # END-AUTHENTIK-KEYS)",
        re.DOTALL,
    )
    text, n = block.subn(r"\1\2", text)
    if n != 1:
        sys.exit("generate_kong: BEGIN/END-AUTHENTIK-KEYS block not found")

    # Nothing from development may remain outside the comments.
    for line in text.splitlines():
        code = line.split("#", 1)[0] if not line.lstrip().startswith("--") else line.split("--", 1)[0]
        for forbidden in ("localhost", "host.docker.internal", "glamour-vector", "glamour-data-prepper"):
            if forbidden in code:
                sys.exit(f"generate_kong: {forbidden!r} left in: {line.strip()}")

    with open(output, "w", encoding="utf-8") as f:
        f.write(text)
    print(f"production kong.yml → {output}")


if __name__ == "__main__":
    main()
