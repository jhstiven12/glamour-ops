# HyperDX — Connections & Sources

HyperDX self-hosted (v2-beta) necesita dos cosas para mostrar datos
reales en los dashboards:

1. **Connection**: credenciales de ClickHouse.
2. **Sources**: definición de qué tabla en ClickHouse corresponde a
   cada "tipo" de evento (logs, traces, metrics, sessions).

HyperDX **NO** auto-detecta la infra local en el primer boot. Hay
que crearlas via API o UI. La imagen `docker.hyperdx.io/hyperdx/
hyperdx-local:2-beta` viene con un seed que crea una connection
`Default` apuntando a `http://localhost:8123` (correcto), pero las
sources iniciales apuntan a tablas incorrectas (hyperdx_sessions
en la connection Demo cloud) y los dashboards no muestran datos
hasta que se reconfiguren.

## Setup automático

El script `ops/scripts/setup_hyperdx_sources.py` hace todo:

```bash
HYPERDX_URL=http://localhost:8000 \
  python3 ops/scripts/setup_hyperdx_sources.py
```

Pasos que ejecuta:
1. Encuentra la connection `Default` (o falla si no existe).
2. Borra todas las connections `Demo` (que apuntan a
   `sql-clickhouse.clickhouse.com`, creadas por el seed self-hosted).
3. Borra todas las sources existentes (que apuntan a tablas
   incorrectas).
4. Crea 4 sources correctas: `Logs`, `Traces`, `Metrics`, `Sessions`,
   todas apuntando a la connection `Default` con `databaseName=default`
   y las tablas OTel estándar (`otel_logs`, `otel_traces`,
   `otel_metrics_*`, `hyperdx_sessions`).

Después, `ops/scripts/update_dashboards_sources.py` actualiza los 10
dashboards para que cada tile apunte a la source `Logs` con su
`sourceId` correcto.

## Estado esperado después del setup

```
$ curl http://localhost:8000/connections | jq 'length'
1
$ curl http://localhost:8000/connections | jq '.[0] | {name, host, username}'
{
  "name": "Default",
  "host": "http://localhost:8123",
  "username": "admin"
}

$ curl http://localhost:8000/sources | jq '.[] | {kind, name, connection, from}'
{
  "kind": "log",
  "name": "Logs",
  "connection": "<id>",
  "from": { "databaseName": "default", "tableName": "otel_logs" }
}
{
  "kind": "trace",
  "name": "Traces",
  ...
}
{
  "kind": "metric",
  "name": "Metrics",
  ...
}
{
  "kind": "session",
  "name": "Sessions",
  ...
}
```

## Crear manualmente vía UI (alternativa)

Si preferís no usar la API, en el browser:

1. **Connection**:
   - Settings → Connections → Add Connection
   - Name: `Default` (o el que quieras)
   - Host: `http://localhost:8123` (HTTP, no HTTPS)
   - Username: `default`
   - Password: (vacío)
   - Click Test, después Save

2. **Sources**:
   - Settings → Sources → Add Source
   - Por cada una (Logs, Traces, Metrics, Sessions):
     - **Logs**: kind=`log`, table=`otel_logs`, database=`default`,
       timestamp=`Timestamp`, body=`Body`, severity=`SeverityText`,
       service=`ServiceName`, attributes=`LogAttributes`,
       resource=`ResourceAttributes`, defaultSelect=`Timestamp,ServiceName,SeverityText,Body`
     - **Traces**: kind=`trace`, table=`otel_traces`, timestamp=`Timestamp`,
       spanName=`SpanName`, service=`ServiceName`,
       attributes=`SpanAttributes`, statusCode=`StatusCode`,
       duration=`Duration`, defaultSelect=`Timestamp,ServiceName,StatusCode,SpanName`
     - **Metrics**: kind=`metric`, database=`default`, timestamp=`TimeUnix`,
       metricTables: gauge=`otel_metrics_gauge`,
       sum=`otel_metrics_sum`, histogram=`otel_metrics_histogram`,
       summary=`otel_metrics_summary`,
       exponential histogram=`otel_metrics_exponential_histogram`
     - **Sessions**: kind=`session`, table=`hyperdx_sessions`,
       database=`default`, timestamp=`TimestampTime`

3. **Dashboards**:
   - HyperDX puede auto-crear los 10 dashboards via el script
     `ops/scripts/migrate_dashboards_to_hyperdx.py`. Si ya los creaste
     con la versión vieja, corré `ops/scripts/update_dashboards_sources.py`
     para que apunten a las nuevas source-ids.

## Si tenés que reconfigurar después de un rebuild

Si recreás el contenedor `glamour-hyperdx`, las connections y sources
**se pierden** (ClickHouse data persiste, pero HyperDX app state
está en MongoDB interna del contenedor). Para re-configurar:

```bash
docker compose --project-directory . -f ops/docker-compose.yml up -d --force-recreate hyperdx-local
sleep 60  # HyperDX tarda en arrancar
HYPERDX_URL=http://localhost:8000 python3 ops/scripts/setup_hyperdx_sources.py
HYPERDX_URL=http://localhost:8000 python3 ops/scripts/update_dashboards_sources.py
```

Para evitar este problema en el futuro, el volumen
`hyperdx_data` incluye `/data/db` (MongoDB) además de ClickHouse data.
Verificar que el path en el compose está bien.

## Tiles refinados

`ops/scripts/refine_dashboards_to_aggregations.py` actualiza el
dashboard `Glamour — Errors & Latency` con 8 tiles que usan
agregaciones reales (no solo `search`):

| Tile | Type | Query |
|---|---|---|
| t0 Errors per minute | number | count where level:error service:glamour-api |
| t1 Total requests/min | number | count where service:glamour-api |
| t2 5xx errors/min | number | count where status:500 |
| t3 4xx errors/min | number | count where status:400 |
| t4 Errors/min over time | line | count per 1 minute bucket, level:error |
| t5 Requests/sec by status | line | count per 1 minute, groupBy status |
| t6 Top routes by volume | table | count, groupBy route, top 15 |
| t7 Live error feed | search | level:error (live tail) |

Aplicar el mismo patrón a los otros 9 dashboards es un trabajo de
mapeo 1:1 que queda como iteración futura.

## Troubleshooting

| Síntoma | Causa probable | Fix |
|---|---|---|
| "Cannot connect to ClickHouse" en la UI | Connection no apunta a `http://localhost:8123` | Verificar `GET /connections` |
| Dashboards muestran "No data" | Sources apuntan a tabla incorrecta | `setup_hyperdx_sources.py` |
| Tiles con `where: "level:error"` no filtra | El field no está como LogAttribute | Verificar con `SELECT * FROM otel_logs WHERE ServiceName='glamour-api' LIMIT 1` |
| Tiles con `type: number` devuelven 0 | `whereLanguage: "lucene"` no matchea la query | Usar `whereLanguage: "sql"` o ajustar la query |
