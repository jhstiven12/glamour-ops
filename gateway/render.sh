#!/bin/sh
# Renders kong.yml (template, versioned) into /tmp/kong.yml with the gateway
# secret. Runs inside the container before Kong starts and before every
# `kong reload`.
#
# The secret cannot go literally in kong.yml (it is versioned) nor as a vault
# reference: request-transformer does not mark its fields as "referenceable".
set -eu

SECRET="${GATEWAY_SHARED_SECRET:-}"
if [ "${#SECRET}" -lt 32 ]; then
  echo "render.sh: GATEWAY_SHARED_SECRET is missing or shorter than 32 characters" >&2
  exit 1
fi
case "$SECRET" in
  *[!A-Za-z0-9_-]*)
    echo "render.sh: GATEWAY_SHARED_SECRET only allows [A-Za-z0-9_-] (use: openssl rand -hex 32)" >&2
    exit 1 ;;
esac

sed "s|__GATEWAY_SHARED_SECRET__|${SECRET}|g" /kong/declarative/kong.yml > /tmp/kong.yml.nuevo
mv /tmp/kong.yml.nuevo /tmp/kong.yml
