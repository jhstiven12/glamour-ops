#!/bin/sh
# Renderiza kong.yml (plantilla, versionada) en /tmp/kong.yml con el secreto
# del gateway. Corre dentro del contenedor antes de arrancar Kong y antes de
# cada `kong reload`.
#
# El secreto no puede ir literal en kong.yml (se versiona) ni como referencia
# de vault: request-transformer no marca sus campos como "referenceable".
set -eu

SECRETO="${GATEWAY_SHARED_SECRET:-}"
if [ "${#SECRETO}" -lt 32 ]; then
  echo "render.sh: GATEWAY_SHARED_SECRET falta o tiene menos de 32 caracteres" >&2
  exit 1
fi
case "$SECRETO" in
  *[!A-Za-z0-9_-]*)
    echo "render.sh: GATEWAY_SHARED_SECRET solo admite [A-Za-z0-9_-] (usa: openssl rand -hex 32)" >&2
    exit 1 ;;
esac

sed "s|__GATEWAY_SHARED_SECRET__|${SECRETO}|g" /kong/declarative/kong.yml > /tmp/kong.yml.nuevo
mv /tmp/kong.yml.nuevo /tmp/kong.yml
