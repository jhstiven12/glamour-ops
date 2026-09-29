#!/usr/bin/env python3
"""Genera el kong.yml de PRODUCCIÓN a partir de la plantilla de desarrollo.

ops/gateway/kong.yml sigue siendo la única fuente de las rutas, la audiencia,
los límites y las cabeceras. Aquí solo se cambia lo que depende del entorno:

  - destinos: host.docker.internal:6010/6001/9000 → contenedores del stack
  - emisor de los tokens: http://localhost:9000/ → https://auth.<dominio>/
  - CORS: localhost:3000-3002 → https://tienda|admin|pos.<dominio>
  - se quitan los plugins http-log y opentelemetry (Vector y Data Prepper
    no se despliegan: fallarían en cada petición gastando CPU)
  - se vacía el bloque de claves: sync-jwks.sh pone las del Authentik real

El secreto del gateway sigue como __GATEWAY_SHARED_SECRET__: lo pone render.sh
dentro del contenedor, igual que en desarrollo.

Uso:  generar_kong.py <plantilla> <salida> <dominio_base>
"""

from __future__ import annotations

import re
import sys


def quitar_plugin_global(texto: str, nombre: str) -> str:
    """Borra `  - name: <nombre>` hasta el siguiente plugin, comentario de
    sección o el final del archivo."""
    patron = re.compile(
        rf"^  - name: {re.escape(nombre)}\n(?:(?!^  - name: |^  # ──).*\n?)*",
        re.MULTILINE,
    )
    nuevo, n = patron.subn("", texto)
    if n != 1:
        sys.exit(f"generar_kong: esperaba 1 plugin {nombre}, encontré {n}")
    return nuevo


def main() -> None:
    if len(sys.argv) != 4:
        sys.exit(__doc__)
    plantilla, salida, dominio = sys.argv[1], sys.argv[2], sys.argv[3].strip().rstrip("/")
    if not re.fullmatch(r"[a-z0-9.-]+", dominio):
        sys.exit(f"generar_kong: dominio inválido: {dominio!r}")
    texto = open(plantilla, encoding="utf-8").read()

    reemplazos = [
        ("url: http://host.docker.internal:6010", "url: http://glamour-api:6010", 1),
        ("url: http://host.docker.internal:6001", "url: http://glamour-pos:6001", 1),
        ("url: http://host.docker.internal:9000", "url: http://glamour-authentik-server:9000", 1),
        ('claims.iss ~= "http://localhost:9000/"', f'claims.iss ~= "https://auth.{dominio}/"', 2),
    ]
    for viejo, nuevo, veces in reemplazos:
        encontrados = texto.count(viejo)
        if encontrados != veces:
            sys.exit(f"generar_kong: esperaba {veces}× {viejo!r} y hay {encontrados}; ¿cambió ops/gateway/kong.yml?")
        texto = texto.replace(viejo, nuevo)

    origenes_dev = (
        "        - http://localhost:3000\n"
        "        - http://localhost:3001\n"
        "        - http://localhost:3002\n"
    )
    if texto.count(origenes_dev) != 1:
        sys.exit("generar_kong: no encontré la lista de orígenes CORS de desarrollo")
    texto = texto.replace(
        origenes_dev,
        f"        - https://tienda.{dominio}\n"
        f"        - https://admin.{dominio}\n"
        f"        - https://pos.{dominio}\n",
    )

    texto = quitar_plugin_global(texto, "http-log")
    texto = quitar_plugin_global(texto, "opentelemetry")

    # Claves del IdP: fuera las de desarrollo. sync-jwks.sh (inject_key.py)
    # reescribe lo que haya entre los marcadores.
    bloque = re.compile(
        r"(      # BEGIN-AUTHENTIK-KEYS[^\n]*\n).*?(      # END-AUTHENTIK-KEYS)",
        re.DOTALL,
    )
    texto, n = bloque.subn(r"\1\2", texto)
    if n != 1:
        sys.exit("generar_kong: no encontré el bloque BEGIN/END-AUTHENTIK-KEYS")

    # Nada de desarrollo puede quedar fuera de los comentarios.
    for linea in texto.splitlines():
        codigo = linea.split("#", 1)[0] if not linea.lstrip().startswith("--") else linea.split("--", 1)[0]
        for prohibido in ("localhost", "host.docker.internal", "glamour-vector", "glamour-data-prepper"):
            if prohibido in codigo:
                sys.exit(f"generar_kong: quedó {prohibido!r} en: {linea.strip()}")

    with open(salida, "w", encoding="utf-8") as f:
        f.write(texto)
    print(f"kong.yml de producción → {salida}")


if __name__ == "__main__":
    main()
