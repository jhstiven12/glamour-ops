# Despliegue a producción de GLAMOUR 1.0 — traspaso al agente instalador

> **Para el agente que instala:** este documento es tu guía completa. Síguelo en orden. El script `instalar.sh` hace el trabajo pesado; tu tarea es preparar el servidor, ejecutarlo, verificar cada paso y entregar. Si algo no coincide con lo descrito aquí, **detente y avisa** en vez de improvisar.

## 1. Qué se instala

Servidor **Ubuntu 22.04/24.04 (x86_64 o arm64)** u **Oracle Linux Server 9.8 o posterior**. Oracle Linux x86_64 instala MongoDB nativo con RHCK; Oracle Linux ARM64 usa temporalmente la imagen oficial `mongo:8.0` con volumen persistente. MongoDB no certifica Oracle Linux ARM64 ni UEK, así que esta combinación es un workaround temporal. Se recomienda 1 CPU y 6 GB de RAM. Sirven Oracle Cloud, AWS, Google Cloud, Azure, DigitalOcean, Hetzner, Contabo, Vultr o un servidor propio. Sin dominio propio (se usa `sslip.io`), sin pagos en línea y sin correo por ahora. La base de datos queda **vacía**, con el admin base.

```
Internet ──► 80/443 ─► Caddy (HTTPS automático, Let's Encrypt)
                         ├─ tienda.<dominio> ─► storefront (Next.js)
                         ├─ admin.<dominio>  ─► admin-panel (nginx) ─┐
                         ├─ pos.<dominio>    ─► pos-frontend (nginx) ─┤
                         ├─ api.<dominio>    ─► Kong (gateway) ◄──────┘
                         │                        ├─ glamour-api  (Go)  ─┬─ MongoDB (nativo o contenedor ARM64)
                         │                        └─ glamour-pos  (Go)  ─┼─ Redis · Meilisearch
                         └─ auth.<dominio>   ─► Authentik (+ Postgres)   │
                                                                         └─ uploads/ (fotos)
```

- `<dominio>` = `<ip-con-guiones>.sslip.io`. Por ejemplo, con la IP `129.146.1.2` queda `tienda.129-146-1-2.sslip.io`.
- Solo Caddy publica puertos (80/443). Kong, las APIs, Authentik, Mongo, Redis y Meili no son alcanzables desde internet.
- **Fuera de producción:** Mailpit, los simulados de Wompi y MercadoPago, Asynqmon y la observabilidad (OpenSearch/Vector). La API arranca con `PAGOS_ONLINE=false` y `CORREO=false`.

### Presupuesto de memoria

| Servicio | Límite | Uso típico en reposo |
|---|---|---|
| MongoDB | caché 0,4 GB | ~500–700 MB |
| Authentik server / worker / Postgres | 700 / 450 / 256 MB | ~440 / 300 / 90 MB |
| Meilisearch | 400 MB | ~60 MB vacío |
| Kong | 300 MB | ~150 MB |
| glamour-api / glamour-pos | 256 MB c/u | ~40 MB c/u |
| storefront | 384 MB | ~120 MB |
| Redis, Caddy, admin, POS | 200 / 128 / 64 / 64 MB | pequeños |

Total de límites: ~4,2 GB, con 3 GB de swap como colchón (`swappiness=10`). Las cifras de Authentik son medidas en el ensayo; las demás son estimaciones.

## 2. Antes de empezar (lo hace la persona dueña, no el agente)

1. **Servidor** en el proveedor que se prefiera:
   - **Ubuntu 22.04/24.04** o **Oracle Linux Server 9.8+**.
   - Ubuntu admite **x86_64 o arm64**. Oracle Linux x86_64 requiere **RHCK (Red Hat Compatible Kernel)**. Oracle Linux ARM64 usa el contenedor oficial `mongo:8.0` como workaround temporal; MongoDB no certifica Oracle Linux ARM64 ni UEK.
   - Desde **1 CPU**.
   - **6 GB de RAM** recomendados. Con 4 GB funciona, pero ajustado; con menos, el script se detiene.
   - Disco de **50 GB** o más (mínimo 20 GB libres).
   - IP pública fija.
2. **Firewall del proveedor**, si tiene uno en su panel: permitir **TCP 80** y **TCP 443** desde cualquier origen, además de SSH 22. El script configura el firewall del host (`firewalld` en Oracle Linux; `ufw` o `iptables` en Ubuntu), pero no puede cambiar las reglas del panel.

   | Proveedor | Dónde se abre |
   |---|---|
   | Oracle Cloud | Security List (o NSG) de la subred: reglas de ingreso 80 y 443 |
   | AWS (EC2/Lightsail) | Security Group de la instancia (en Lightsail: pestaña *Networking*) |
   | Google Cloud | Casillas *Permitir tráfico HTTP/HTTPS* de la VM, o una regla de firewall de VPC |
   | Azure | Network Security Group de la VM |
   | DigitalOcean / Hetzner / Vultr | Solo si se creó un *Cloud Firewall*; si no, nada |
   | Contabo / servidor propio | Normalmente nada; si hay router o NAT, reenviar 80 y 443 al servidor |

3. **Acceso SSH** para el agente, con un usuario con sudo: normalmente `opc` en Oracle Linux de OCI, `ubuntu` en Ubuntu y `root` en algunas imágenes de DigitalOcean/Hetzner.
4. **Token de GitHub de solo lectura** (*fine-grained*, permiso *Contents: Read*) para los repos privados `glamour-api`, `glamour-storefront`, `glamour-admin`, `glamour-pos` y `glamour-ops`.
5. **Datos del admin base:** correo real y, opcionalmente, nombre y usuario. La IP pública se detecta sola si se deja vacía en `datos.env`.

### Versión a instalar

El servidor instala **lo que está en GitHub**, no lo que haya en el computador de desarrollo. La API usa **`v1.14.1-stable`**; el admin, **`v1.13.0-stable`**; el POS, **`v1.6.0-stable`**; la tienda, **`v1.4.0-stable`**. `.env.prod.example` fija estas referencias.

- `glamour-ops`, donde vive este instalador, va en **`v1.17.0-stable`**. Se usa con `git -C ops checkout v1.17.0-stable` después de clonarlo (§3).
- Si más adelante se quiere desplegar otra versión, basta cambiar las `REF_*` de `datos.env`.
- La API necesita los interruptores `PAGOS_ONLINE`/`CORREO`, incluidos desde `v1.0.0-stable`. Sin ellos no arranca en producción, porque exige Wompi y SMTP.

## 3. Instalación paso a paso (agente)

```bash
# En el servidor, como el usuario con sudo
sudo mkdir -p /opt/glamour && sudo chown "$USER" /opt/glamour
cd /opt/glamour
export GITHUB_TOKEN=<token de solo lectura>          # no se guarda en disco
git clone "https://x-access-token:${GITHUB_TOKEN}@github.com/jhstiven12/glamour-ops.git" ops
git -C ops remote set-url origin https://github.com/jhstiven12/glamour-ops.git
git -C ops checkout -q v1.17.0-stable      # instalador para cualquier proveedor

cd ops/produccion
cp .env.prod.example datos.env
nano datos.env        # IP_PUBLICA, ADMIN_EMAIL y CORREO_LETSENCRYPT (las REF_* ya traen las versiones)

sudo -E ./instalar.sh --lista     # ver los 14 pasos
sudo -E ./instalar.sh             # -E conserva GITHUB_TOKEN para el paso 5
```

La instalación completa tarda de **35 a 50 minutos**; la mayor parte es la compilación del paso 11 con 1 CPU; con 2 o más CPU tarda menos. El progreso detallado queda en `/var/log/glamour-instalacion.log`. Si un paso falla, el script dice cuál es; tras corregir la causa, se retoma con `sudo -E ./instalar.sh --desde N`. Todos los pasos se pueden repetir sin romper nada: no duplican usuarios ni cambian contraseñas.

| Paso | Qué hace | Qué verificar |
|---|---|---|
| 1 | Requisitos (SO, kernel compatible, arquitectura, RAM, disco), proveedor detectado, IP pública y lectura de `datos.env` | Imprime el dominio base |
| 2 | Paquetes base, swap de 3 GB, `swappiness`, zona `America/Bogota`, parches automáticos | `swapon --show` |
| 3 | Firewall del host: `firewalld` en Oracle Linux, `ufw` o iptables en Ubuntu; abre 80/443 y limita MongoDB a Docker | Revisa `sudo firewall-cmd --list-all` en Oracle Linux |
| 4 | Docker Engine y Compose v2, con rotación de logs | `docker compose version` |
| 5 | Clona los repos como hermanos de `ops/`, en las `REF_*` | Muestra el hash de cada uno |
| 6 | MongoDB nativo en Ubuntu/Oracle x86_64 o imagen oficial `mongo:8.0` en Oracle Linux ARM64; replica set `rs0`, autenticación y keyFile | "base glamour: 0 colecciones" |
| 7 | Genera todos los secretos (`ops/produccion/.env`) y `/root/glamour-credenciales.txt` | Permisos `600` |
| 8 | Levanta Authentik y espera a que esté sano (2 a 5 min la primera vez) | — |
| 9 | Configura Authentik: apps, grupos, marca, registro de clientes, **solo el admin base** (se omite, aquí y en el paso 12, si ya hay otros administradores y la persona dueña lo borró) y las 2 cuentas de servicio | "cuentas de servicio: …" |
| 10 | Levanta Caddy y espera el certificado HTTPS de `auth.<dominio>` | Si se queda esperando, ver §9 |
| 11 | Genera el `kong.yml` de producción, sincroniza las claves JWKS, compila las 4 imágenes **una por una** y levanta todo | Los contenedores quedan *healthy* |
| 12 | MongoDB: documento del admin base y de la identidad técnica del POS; reindexa Meili | — |
| 13 | Timer de claves JWKS (cada 15 min) y respaldo diario a las 03:00 (hace uno de inmediato) | `systemctl list-timers \| grep glamour` |
| 14 | Verificación: URLs, conteo de usuarios, puertos expuestos y memoria | Termina con "✓ GLAMOUR en producción." |

### Qué queda en la base de datos

- `users`: **1 persona** (el admin base, `role: admin`, `externalId` igual a su usuario) y **1 identidad técnica** (`svc-pos-backend@glamour.internal`). La identidad técnica no es una persona y no inicia sesión: es el `sub` del token con que el backend del POS consulta el catálogo a la API. Sin ella el POS no funciona.
- Nada más: sin productos, sucursales, cajeros, ventas, pedidos ni cupones.
- En Authentik: `akadmin` (superusuario de mantenimiento), el admin base y las cuentas de servicio `glamour-consulta-identidades` y `glamour-pos-provisioner`.

**Nunca ejecutes** `go run ./cmd/seed-data`, `seed_demo_data.py`, `seed_bancos_prueba.py`, `auth-poc/bootstrap.py` ni `provision_cashiers.py` en producción: crean datos y usuarios de prueba.

## 4. Verificación manual (antes de entregar)

- [ ] `sudo ./instalar.sh --solo 14` termina en verde.
- [ ] Desde un computador externo: `https://tienda.<dominio>`, `https://admin.<dominio>` y `https://pos.<dominio>` cargan con candado válido.
- [ ] Desde fuera, `nmap -Pn <IP>` solo muestra 22, 80 y 443.
- [ ] `docker stats --no-stream`: ningún contenedor cerca de su límite, y `free -m` con más de 1 GB disponible.
- [ ] `sudo reboot`: a los 3 minutos todo vuelve solo (`docker ps` sano; MongoDB nativo activo o contenedor `glamour-mongodb` activo).
- [ ] Existe un respaldo en `/var/backups/glamour/<fecha>/` con `SHA256SUMS`.
- [ ] Contraseñas guardadas: en un Android (Chrome) y en un iPhone (Safari), entrar a `https://tienda.<dominio>` o `https://admin.<dominio>`.
  - El teléfono debe ofrecer guardar la contraseña, y al volver tras cerrar sesión debe ofrecer rellenarla.
  - Con «Recuérdame en este dispositivo», el correo debe venir escrito.
  - Esto lo dan el modo compatibilidad y la contraseña en la misma pantalla del paso 9.
- [ ] Redirecciones: en el admin, «Punto de Venta» abre `https://pos.<dominio>`. Cerrar sesión en el admin vuelve a `https://admin.<dominio>/admin/login`, y en la tienda a `https://tienda.<dominio>/`. Al volver a entrar, Authentik pide la contraseña. Esto lo hacen los flujos `glamour-cierre-*` del paso 9.

## 5. Credenciales

Todas quedan en **`/root/glamour-credenciales.txt`** (`600`). El agente **no** las copia al chat ni a ningún otro lugar: le indica a la persona dueña que las lea por SSH y las guarde en su gestor de contraseñas. Los secretos técnicos viven en `ops/produccion/.env` y `glamour-go/.env`, ambos `600` y fuera de git.

## 6. Primer uso (persona dueña, con el admin base)

1. Entrar a `https://admin.<dominio>` con el **correo** y la contraseña del admin base.
2. Crear la **sucursal** o sucursales (sin sucursal no se pueden abrir cajas).
3. En **Cajeros**, crear el acceso a caja del propio admin (su mismo usuario, rol admin y un PIN) y los cajeros reales, cada uno con su PIN.
4. Entrar a `https://pos.<dominio>` con usuario y PIN, y abrir la caja.
5. **Agente de impresión** en cada PC de caja (Windows): al instalarlo, en "Dirección del POS" poner `https://pos.<dominio>` (o `glamour-print-agent allow-origin https://pos.<dominio>` y reiniciar el servicio). Luego en el POS: Impresoras → Emparejar.
6. Cargar el catálogo desde el panel. Si se hace una carga masiva por script, después reindexar: `docker exec glamour-api /app/reindex`.

## 7. Operación diaria

```bash
cd /opt/glamour/ops/produccion
C="docker compose --env-file .env -f docker-compose.prod.yml"

$C ps                                   # estado
$C logs -f --tail 100 glamour-api       # logs de un servicio
$C restart glamour-pos                  # reiniciar uno
docker stats --no-stream                # memoria
sudo journalctl -u mongod -n 50         # MongoDB nativo
sudo docker logs --tail 100 glamour-mongodb # MongoDB en contenedor (Oracle ARM64)
cat /root/glamour-credenciales.txt      # credenciales (solo root)
```

**Actualizar a una versión nueva** (por ejemplo `v1.1.0-stable`):
1. Traer el tag nuevo de ops con el token de solo lectura, que no queda guardado en el remoto:
   ```bash
   export GITHUB_TOKEN=<token>
   git -C /opt/glamour/ops -c http.extraHeader="Authorization: Basic $(printf 'x-access-token:%s' "$GITHUB_TOKEN" | base64 -w0)" fetch -q --tags
   git -C /opt/glamour/ops checkout -q <tag>
   ```
2. Cambiar las `REF_*` de `datos.env` al mismo tag.
3. `sudo -E ./instalar.sh --desde 5`. Actualiza el código, conserva secretos y datos, recompila y reinicia; la tienda queda sin servicio unos minutos mientras compila.
4. Si el tag cambia `authentik/custom-templates` (la plantilla del login), `$C restart authentik-server` al terminar. Authentik guarda las plantillas en memoria y el paso 8 no lo reinicia si ya estaba corriendo; el login no está disponible el minuto que tarda en volver.

**Apagar o encender:** `$C stop` / `$C start`. MongoDB nativo es un servicio aparte (`sudo systemctl stop|start mongod`); Oracle ARM64 usa `sudo docker stop|start glamour-mongodb`.

## 8. Respaldos y restauración

- **Diario a las 03:00** en `/var/backups/glamour/<fecha>/`, con retención de 7 días. Log en `/var/log/glamour-respaldo.log`.
- **Contenido:** `mongo-glamour.archive.gz`, `authentik.pgdump`, `uploads.tar.gz`, `secretos.tar.gz` y `SHA256SUMS`.
- **Fuera del servidor (recomendado):** instala `rclone` con `sudo apt install rclone` (Ubuntu) o `sudo dnf install rclone` (Oracle Linux), configura el destino con `sudo rclone config` y añade `GLAMOUR_RCLONE_DESTINO=<remoto>:<bucket>/glamour` a la línea de `/etc/cron.d/glamour-respaldo`. Sirve cualquier almacenamiento compatible: S3 de AWS, Google Cloud Storage, Azure Blob, Backblaze B2, Object Storage de Oracle (10 GB gratis), Google Drive…

**Restaurar** (en este servidor o uno nuevo ya instalado con `instalar.sh`):

```bash
R=/var/backups/glamour/<fecha>; cd /opt/glamour/ops/produccion; C="docker compose --env-file .env -f docker-compose.prod.yml"
sha256sum -c "$R/SHA256SUMS"
$C stop glamour-api glamour-pos storefront authentik-server authentik-worker
P=$(grep ^MONGO_ROOT_PASSWORD= .env | cut -d= -f2-)
if docker container inspect glamour-mongodb >/dev/null 2>&1; then
  docker exec -i glamour-mongodb mongorestore --drop --gzip --archive \
    --uri "mongodb://mongoAdmin:$P@127.0.0.1:27017/?authSource=admin&directConnection=true" < "$R/mongo-glamour.archive.gz"
else
  mongorestore --drop --gzip --archive="$R/mongo-glamour.archive.gz" \
    --uri "mongodb://mongoAdmin:$P@127.0.0.1:27017/?authSource=admin&directConnection=true"
fi
docker exec -i glamour-authentik-postgres pg_restore -U authentik -d authentik --clean --if-exists < "$R/authentik.pgdump"
sudo tar -C /opt/glamour -xzf "$R/uploads.tar.gz"
$C start authentik-server authentik-worker glamour-api glamour-pos storefront
docker exec glamour-api /app/reindex
```

Los secretos de `secretos.tar.gz` solo se usan en un servidor **nuevo**: van antes de correr el paso 7, para que las contraseñas coincidan con las bases restauradas.

## 9. Problemas conocidos

| Síntoma | Causa y solución |
|---|---|
| Paso 10 no obtiene el certificado | El instalador valida Caddy por loopback para evitar bloqueos de hairpin NAT. Si vence el plazo, comprobar desde otro equipo `curl -v http://tienda.<dominio>` y abrir TCP 80/443 en el **firewall del proveedor** (§2); revisar también `docker logs --tail 100 glamour-caddy` y `/var/log/glamour-instalacion.log`. |
| Let's Encrypt responde *rate limit* en sslip.io | El dominio `sslip.io` es compartido y a veces alcanza el límite semanal. Esperar y reintentar el paso 10, o usar un dominio propio (§10). |
| Paso 11 falla compilando `storefront` (killed / exit 137) | Falta memoria. Subir el swap a 6 GB (`swapoff /swapfile; fallocate -l 6G /swapfile; mkswap /swapfile; swapon /swapfile`) y `--desde 11`. |
| El panel dice "Token inválido" o Kong responde 401 a todo | Las claves de Authentik no están en Kong. Correr `sudo systemctl start glamour-sync-jwks.service` y revisar `journalctl -u glamour-sync-jwks`. |
| "Emisor del token no reconocido" | Se cambió el dominio sin regenerar: `--desde 9`, que reescribe Authentik, Kong y los frontends. |
| La API no arranca: "configuración no apta para producción" | Leer la lista del error en `docker logs glamour-api`. Si menciona Wompi o SMTP, el código desplegado no tiene los interruptores (§2, revisión previa). |
| Crear un cajero falla con permisos de Authentik | Repetir el paso 9 (recrea las cuentas de servicio) y reiniciar `glamour-api` y `glamour-pos`. |
| Tras actualizar, `api.<dominio>/api/v1/*` responde 502 y `docker logs glamour-kong` muestra `connect() failed` hacia una IP vieja | Kong guardó la IP anterior de los backends recreados. `$C restart kong`. El paso 11 ya lo hace solo. |
| Contenedor reiniciándose por memoria (`OOMKilled` en `docker inspect`) | Subir **solo** ese `mem_limit` en `docker-compose.prod.yml` (de 64 en 64 MB) y `$C up -d <servicio>`. Anotar el cambio. |

## 10. Pasar a dominio propio (más adelante)

1. Crear registros **A** para `tienda`, `admin`, `pos`, `auth` y `api` (y el propio dominio) apuntando a la IP.
2. En `datos.env`: `DOMINIO_BASE=midominio.com`.
3. `sudo -E ./instalar.sh --desde 7`. Regenera las URLs, reconfigura Authentik, Kong y Caddy y **recompila** los frontends, porque las URLs públicas quedan fijas en la compilación.
4. En cada PC de caja: `glamour-print-agent allow-origin https://pos.midominio.com` y volver a emparejar.

Para activar pagos o correo cuando estén listos, agregar las llaves reales de Wompi o SMTP a `glamour-go/.env`, quitar `PAGOS_ONLINE: "false"` o `CORREO: "false"` y los `WOMPI_*`/`SMTP_HOST` vacíos de `x-backend-env` en `docker-compose.prod.yml`, y reiniciar las APIs. La validación de producción vuelve a exigir todo completo.

## 11. Reglas para el agente

- No expongas puertos distintos de 22/80/443, ni publiques puertos de Mongo, Redis, Meili, Kong, Postgres o Authentik "para probar".
- No crees usuarios, productos ni datos de prueba en producción. Para probar la tienda, registra un cliente real y bórralo después desde el panel.
- No imprimas ni pegues contraseñas o tokens en el chat, en commits ni en archivos fuera de los ya previstos.
- No edites a mano `ops/produccion/.env`, `glamour-go/.env` ni `generado/`: los reescribe `instalar.sh`.
- Si cambias algo del despliegue (un límite de memoria, un paso), hazlo en el repo `glamour-ops` y anótalo en este documento.
- Al terminar, entrega: las URLs, dónde están las credenciales, la salida del paso 14 y la lista de §4 marcada.

## 12. Qué está probado y qué no

**Ensayado antes del traspaso** (x86, Docker, Authentik 2025.10.4):
- Arranque de Authentik con los límites de memoria de producción.
- `configurar_authentik.py`, repetido varias veces sin duplicar nada. El ensayo encontró y corrigió tres incompatibilidades del bootstrap del POC con 2025.10: marcas por `brand_uuid`, flujos por `slug` y enlaces de políticas por `policybindingmodel_ptr_id`.
- `cuentas_servicio.py`: la cuenta de consulta crea y ve usuarios pero recibe 403 al borrar, y no es superusuaria.
- El token S2S y su `sub`.
- `generar_kong.py` produce YAML válido, sin restos de desarrollo.
- `docker compose config` y `caddy validate` sin errores; `bash -n` y `shellcheck` limpios.
- Pruebas de `glamour-go/internal/config`.
- Paso 1 en Ubuntu 22.04 x86_64: detecta la IP pública y el proveedor, y arma el dominio `sslip.io`.
- Paso 3 en Ubuntu 22.04 en tres escenarios: `iptables` con el `REJECT` de Oracle (inserta antes y persiste), `ufw` activo (usa `ufw` sin desinstalarlo) y repetición sin duplicar reglas.

**No probado:**
- La corrida completa de `instalar.sh` en un servidor real, en cualquier proveedor.
- MongoDB en contenedor ARM64 sobre Oracle Linux 9.8, incluido el arranque en UEK, el volumen y la restauración del respaldo.
- La emisión real de certificados en sslip.io.
- Los tiempos de compilación con 1 CPU (en ARM o x86).
- El login OIDC de punta a punta con los dominios públicos.

Si algo de esto falla, el paso lo reporta y se retoma con `--desde`.
