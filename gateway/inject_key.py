#!/usr/bin/env python3
"""Incrusta keys/<kid>.pem en el bloque marcado de kong.yml, una credencial
`jwt_secrets` por clave.

El YAML declarativo de Kong no admite includes, y `rsa_public_key` no es un
campo "referenceable", así que tampoco vale un `{vault://env/...}`: cada clave
tiene que quedar literal en el fichero. Se reescribe únicamente el bloque
entre marcadores para no tocar el resto de la config.

El `key` de cada credencial es el `kid` del JWKS: kong.yml configura el plugin
con `key_claim_name: kid`, que Kong lee de la cabecera del token.
"""
import pathlib
import re
import sys

here = pathlib.Path(__file__).parent
pems = sorted((here / "keys").glob("*.pem"))
if not pems:
    sys.exit("no hay claves en keys/: corre sync-jwks.sh")

credenciales = []
for pem in pems:
    kid = pem.stem
    if not re.fullmatch(r"[A-Za-z0-9_\-]+", kid):
        sys.exit(f"kid con caracteres inesperados: {kid!r}")
    cuerpo = "\n".join("          " + linea for linea in pem.read_text().strip().splitlines())
    credenciales.append(
        f'      - key: "{kid}"\n'
        f"        algorithm: RS256\n"
        f"        rsa_public_key: |\n{cuerpo}"
    )

kong = here / "kong.yml"
nuevo, n = re.subn(
    r"(# BEGIN-AUTHENTIK-KEYS[^\n]*\n)(.*?)(^[ \t]*# END-AUTHENTIK-KEYS)",
    lambda m: m.group(1) + "\n".join(credenciales) + "\n" + m.group(3),
    kong.read_text(),
    flags=re.S | re.M,
)
if n != 1:
    sys.exit("no se encontró el bloque BEGIN/END-AUTHENTIK-KEYS en kong.yml")
kong.write_text(nuevo)
print(f"→ {len(credenciales)} clave(s) en kong.yml: {', '.join(p.stem for p in pems)}")
