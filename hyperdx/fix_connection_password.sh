#!/usr/bin/env bash
#
# Fix de la password de la connection 'Default' en MongoDB.
#
# Bug: la imagen hyperdx-local:2-beta arranca con la connection
# `Default` que tiene `password: "admin"`. El ClickHouse bundled sólo
# acepta `default` con password vacía. Resultado: cada query via proxy
# devuelve 403 (Authentication failed), y los dashboards no cargan.
#
# El handler `PUT /connections/:id` tiene otro bug: sólo actualiza la
# password si el valor enviado es truthy (`req.body.password ? new : old`),
# así que no se puede fixear via API. Hay que hacerlo directo en Mongo.
#
set -euo pipefail

CONTAINER="${HYPERDX_CONTAINER:-glamour-hyperdx}"

CONN_ID=$(curl -fsS "http://localhost:8000/connections" \
  | python3 -c "import json,sys; print(next(c for c in json.load(sys.stdin) if c['name']=='Default')['_id'])")

echo "connection Default id: ${CONN_ID}"

CURRENT=$(docker exec "${CONTAINER}" sh -c "/usr/bin/mongo --quiet hyperdx --eval \"db.connections.findOne({_id:ObjectId('${CONN_ID}')}).password\"" | tr -d '\n')
echo "password actual: [${CURRENT}]"

if [[ "${CURRENT}" == "" ]]; then
  echo "  ya está vacía, nada que hacer"
  exit 0
fi

docker exec "${CONTAINER}" sh -c "/usr/bin/mongo --quiet hyperdx --eval \"
  db.connections.updateOne(
    { _id: ObjectId('${CONN_ID}') },
    { \$set: { password: '' } }
  );
  print('updated');
\""

echo
echo "verificación:"
curl -sS -G "http://localhost:8000/clickhouse-proxy" \
  -H "x-hyperdx-connection-id: ${CONN_ID}" \
  --data-urlencode "query=SELECT count() FROM default.otel_logs" \
  -w "  http=%{http_code}\n"
