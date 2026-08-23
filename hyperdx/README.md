# HyperDX — Stack completa (self-hosted v2)

Reemplaza la imagen `hyperdx-local:2-beta` del compose raíz, cuya UI
está incompleta (404 en `/connections`, `/sources`, `/settings`).

## Componentes

| Servicio | Puerto host | Función |
|---|---|---|
| `hyperdx-app` | 8080 (UI), 8000 (API) | App + API server con `/api/v2/connections` |
| `hyperdx-clickhouse` | 8123 (HTTP), 9001 (native) | Storage de telemetría |
| `hyperdx-otel` | 4317 (gRPC), 4318 (HTTP) | OTLP receiver + exporter a ClickHouse |
| `hyperdx-mongo` | interno | Metadata de HyperDX (connections, sources, dashboards) |

## Levantar

```bash
docker compose -f ops/hyperdx/docker-compose.yml up -d
```

## Verificar

```bash
# API health
curl http://localhost:8000/api/health

# Listar connections
curl -H "Authorization: Bearer ${HYPERDX_API_KEY}" \
  http://localhost:8000/api/v2/connections

# Verificar UI sirve /settings
curl -o /dev/null -w "%{http_code}\n" http://localhost:8080/settings/connections
```

## Configurar datasources

```bash
export HYPERDX_URL=http://localhost:8000
export HYPERDX_API_KEY="d392015e-8306-4cb3-ba2f-b36df22bc88d"
./setup_datasources.sh
```

## Conectar glamour-api

El `OTEL_EXPORTER_OTLP_ENDPOINT=http://hyperdx-otel:4318` (o
`http://localhost:4318` si corre nativo en host) sigue funcionando
sin cambios — el OTel collector sigue escuchando en los mismos puertos.

## Migrar datos del setup anterior

Si tenías connections/sources creados en la imagen local previa, exporta:

```bash
curl http://localhost:8000/connections > /tmp/old-conns.json
```

Después recrea vía `setup_datasources.sh` apuntando al nuevo `:8000`.
