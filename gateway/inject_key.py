#!/usr/bin/env python3
"""Incrusta keys/authentik.pem dentro del bloque marcado de kong.yml.

El YAML declarativo de Kong no admite includes, y `rsa_public_key` no es un
campo "referenceable", así que tampoco vale un `{vault://env/...}`: la clave
tiene que quedar literal en el fichero. Se reescribe únicamente el bloque
entre marcadores para no tocar el resto de la config.
"""
import pathlib
import re
import sys

here = pathlib.Path(__file__).parent
pem = (here / "keys/authentik.pem").read_text().strip()
body = "\n".join("          " + line for line in pem.splitlines())

kong = here / "kong.yml"
new, n = re.subn(
    r"(# BEGIN-AUTHENTIK-KEY[^\n]*\n)(.*?)(\n\s*# END-AUTHENTIK-KEY)",
    lambda m: m.group(1) + "        rsa_public_key: |\n" + body + m.group(3),
    kong.read_text(),
    flags=re.S,
)
if n != 1:
    sys.exit("no se encontró el bloque BEGIN/END-AUTHENTIK-KEY en kong.yml")
kong.write_text(new)
print("→ kong.yml actualizado con la clave de Authentik")
