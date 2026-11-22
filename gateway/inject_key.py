#!/usr/bin/env python3
"""Embeds keys/<kid>.pem into the marked block of kong.yml, one `jwt_secrets`
credential per key.

Kong's declarative YAML does not support includes, and `rsa_public_key` is not
a "referenceable" field, so a `{vault://env/...}` does not work either: every key
has to be literal in the file. Only the block between markers is rewritten so
the rest of the config is left untouched.

The `key` of each credential is the JWKS `kid`: kong.yml configures the plugin
with `key_claim_name: kid`, which Kong reads from the token header.
"""
import pathlib
import re
import sys

here = pathlib.Path(__file__).parent
pems = sorted((here / "keys").glob("*.pem"))
if not pems:
    sys.exit("no keys in keys/: run sync-jwks.sh")

credentials = []
for pem in pems:
    kid = pem.stem
    if not re.fullmatch(r"[A-Za-z0-9_\-]+", kid):
        sys.exit(f"kid with unexpected characters: {kid!r}")
    body = "\n".join("          " + line for line in pem.read_text().strip().splitlines())
    credentials.append(
        f'      - key: "{kid}"\n'
        f"        algorithm: RS256\n"
        f"        rsa_public_key: |\n{body}"
    )

kong = here / "kong.yml"
new_text, n = re.subn(
    r"(# BEGIN-AUTHENTIK-KEYS[^\n]*\n)(.*?)(^[ \t]*# END-AUTHENTIK-KEYS)",
    lambda m: m.group(1) + "\n".join(credentials) + "\n" + m.group(3),
    kong.read_text(),
    flags=re.S | re.M,
)
if n != 1:
    sys.exit("BEGIN/END-AUTHENTIK-KEYS block not found in kong.yml")
kong.write_text(new_text)
print(f"→ {len(credentials)} key(s) in kong.yml: {', '.join(p.stem for p in pems)}")
