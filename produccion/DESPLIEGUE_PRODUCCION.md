# GLAMOUR 1.0 production deployment — handover to the installing agent

> **For the installing agent:** this document is your complete guide. Follow it in order. The `install.sh` script does the heavy lifting; your job is to prepare the server, run it, verify every step and hand over. If anything does not match what is described here, **stop and report it** instead of improvising.

## 1. What gets installed

An **Ubuntu 22.04/24.04 (x86_64 or arm64)** or **Oracle Linux Server 9.8 or later** server. Oracle Linux x86_64 installs native MongoDB with RHCK; Oracle Linux ARM64 temporarily uses the official `mongo:8.0` image with a persistent volume. MongoDB does not certify Oracle Linux ARM64 nor UEK, so this combination is a temporary workaround. 1 CPU and 6 GB of RAM are recommended. Oracle Cloud, AWS, Google Cloud, Azure, DigitalOcean, Hetzner, Contabo, Vultr or your own server all work. No custom domain (`sslip.io` is used), no online payments and no e-mail for now. The database stays **empty**, with the base admin.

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

- `<dominio>` = `<ip-con-guiones>.sslip.io`. For example, with the IP `129.146.1.2` it becomes `tienda.129-146-1-2.sslip.io`.
- Only Caddy publishes ports (80/443). Kong, the APIs, Authentik, Mongo, Redis and Meili cannot be reached from the internet.
- **Left out of production:** Mailpit, the Wompi and MercadoPago mocks, Asynqmon and observability (OpenSearch/Vector). The API starts with `PAGOS_ONLINE=false` and `CORREO=false`.

### Memory budget

| Service | Limit | Typical idle usage |
|---|---|---|
| MongoDB | 0.4 GB cache | ~500–700 MB |
| Authentik server / worker / Postgres | 700 / 450 / 256 MB | ~440 / 300 / 90 MB |
| Meilisearch | 400 MB | ~60 MB empty |
| Kong | 300 MB | ~150 MB |
| glamour-api / glamour-pos | 256 MB each | ~40 MB each |
| storefront | 384 MB | ~120 MB |
| Redis, Caddy, admin, POS | 200 / 128 / 64 / 64 MB | small |

Total of the limits: ~4.2 GB, with 3 GB of swap as a cushion (`swappiness=10`). The Authentik figures were measured in the rehearsal; the rest are estimates.

## 2. Before starting (done by the owner, not by the agent)

1. **Server** at the provider of your choice:
   - **Ubuntu 22.04/24.04** or **Oracle Linux Server 9.8+**.
   - Ubuntu supports **x86_64 or arm64**. Oracle Linux x86_64 requires **RHCK (Red Hat Compatible Kernel)**. Oracle Linux ARM64 uses the official `mongo:8.0` container as a temporary workaround; MongoDB does not certify Oracle Linux ARM64 nor UEK.
   - From **1 CPU**.
   - **6 GB of RAM** recommended. With 4 GB it works, but tight; with less, the script stops.
   - A disk of **50 GB** or more (at least 20 GB free).
   - A fixed public IP.
2. **Provider firewall**, if it has one in its panel: allow **TCP 80** and **TCP 443** from any source, plus SSH 22. The script configures the host firewall (`firewalld` on Oracle Linux; `ufw` or `iptables` on Ubuntu), but it cannot change the panel's rules.

   | Provider | Where it is opened |
   |---|---|
   | Oracle Cloud | The subnet's Security List (or NSG): ingress rules 80 and 443 |
   | AWS (EC2/Lightsail) | The instance's Security Group (in Lightsail: the *Networking* tab) |
   | Google Cloud | The VM's *Allow HTTP/HTTPS traffic* checkboxes, or a VPC firewall rule |
   | Azure | The VM's Network Security Group |
   | DigitalOcean / Hetzner / Vultr | Only if a *Cloud Firewall* was created; otherwise nothing |
   | Contabo / own server | Usually nothing; if there is a router or NAT, forward 80 and 443 to the server |

3. **SSH access** for the agent, with a sudo user: usually `opc` on OCI's Oracle Linux, `ubuntu` on Ubuntu and `root` on some DigitalOcean/Hetzner images.
4. **Read-only GitHub token** (*fine-grained*, *Contents: Read* permission) for the private repos `glamour-api`, `glamour-storefront`, `glamour-admin`, `glamour-pos` and `glamour-ops`.
5. **Base admin data:** a real e-mail and, optionally, name and username. The public IP is detected automatically if left empty in `datos.env`.

### Version to install

The server installs **what is on GitHub**, not what is on the development computer. The API uses **`v1.18.5-stable`**; the admin, **`v1.19.1-stable`**; the POS, **`v1.9.0-stable`**; the store, **`v1.7.2-stable`**. `.env.prod.example` pins these references.

- `glamour-ops`, where this installer lives, is at **`v1.21.2-stable`**. It is used with `git -C ops checkout v1.21.2-stable` after cloning it (§3).
- If another version is to be deployed later, changing the `REF_*` in `datos.env` is enough.
- The API needs the `PAGOS_ONLINE`/`CORREO` switches, included since `v1.0.0-stable`. Without them it does not start in production, because it requires Wompi and SMTP.

## 3. Step-by-step installation (agent)

```bash
# En el servidor, como el usuario con sudo
sudo mkdir -p /opt/glamour && sudo chown "$USER" /opt/glamour
cd /opt/glamour
export GITHUB_TOKEN=<token de solo lectura>          # no se guarda en disco
git clone "https://x-access-token:${GITHUB_TOKEN}@github.com/jhstiven12/glamour-ops.git" ops
git -C ops remote set-url origin https://github.com/jhstiven12/glamour-ops.git
git -C ops checkout -q v1.21.2-stable      # instalador para cualquier proveedor

cd ops/produccion
cp .env.prod.example datos.env
nano datos.env        # IP_PUBLICA, ADMIN_EMAIL y CORREO_LETSENCRYPT (las REF_* ya traen las versiones)

sudo -E ./install.sh --lista     # ver los 14 pasos
sudo -E ./install.sh             # -E conserva GITHUB_TOKEN para el paso 5
```

The full installation takes **35 to 50 minutes**; most of it is the build in step 11 with 1 CPU; with 2 or more CPUs it takes less. The detailed progress goes to `/var/log/glamour-instalacion.log`. If a step fails, the script says which one; after fixing the cause, resume with `sudo -E ./install.sh --desde N`. Every step can be repeated without breaking anything: they neither duplicate users nor change passwords.

| Step | What it does | What to verify |
|---|---|---|
| 1 | Requirements (OS, compatible kernel, architecture, RAM, disk), detected provider, public IP and reading of `datos.env` | It prints the base domain |
| 2 | Base packages, 3 GB swap, `swappiness`, `America/Bogota` time zone, automatic patches | `swapon --show` |
| 3 | Host firewall: `firewalld` on Oracle Linux, `ufw` or iptables on Ubuntu; opens 80/443 and limits MongoDB to Docker | Check `sudo firewall-cmd --list-all` on Oracle Linux |
| 4 | Docker Engine and Compose v2, with log rotation | `docker compose version` |
| 5 | Clones the repos as siblings of `ops/`, at the `REF_*` | Shows the hash of each one |
| 6 | Native MongoDB on Ubuntu/Oracle x86_64 or the official `mongo:8.0` image on Oracle Linux ARM64; `rs0` replica set, authentication and keyFile | "glamour database: 0 collections" |
| 7 | Generates all the secrets (`ops/produccion/.env`) and `/root/glamour-credenciales.txt` | Permissions `600` |
| 8 | Starts Authentik and waits until it is healthy (2 to 5 min the first time) | — |
| 9 | Configures Authentik: apps, groups, brand, customer sign-up, **only the base admin** (skipped, here and in step 12, if there are other administrators already and the owner deleted it) and the 2 service accounts | "service accounts: …" |
| 10 | Starts Caddy and waits for the HTTPS certificate of `auth.<dominio>` | If it keeps waiting, see §9 |
| 11 | Generates the production `kong.yml`, syncs the JWKS keys, builds the 4 images **one by one** and starts everything | The containers end up *healthy* |
| 12 | MongoDB: document of the base admin and of the POS technical identity; reindexes Meili | — |
| 13 | JWKS keys timer (every 15 min) and daily backup at 03:00 (it takes one right away) | `systemctl list-timers \| grep glamour` |
| 14 | Verification: URLs, user count, exposed ports and memory | Ends with "✓ GLAMOUR in production." |

### What is left in the database

- `users`: **1 person** (the base admin, `role: admin`, `externalId` equal to its username) and **1 technical identity** (`svc-pos-backend@glamour.internal`). The technical identity is not a person and does not log in: it is the `sub` of the token with which the POS backend queries the catalog from the API. Without it the POS does not work.
- Nothing else: no products, branches, cashiers, sales, orders nor coupons.
- In Authentik: `akadmin` (maintenance superuser), the base admin and the service accounts `glamour-consulta-identidades` and `glamour-pos-provisioner`.

**Never run** `go run ./cmd/seed-data`, `seed_demo_data.py`, `seed_test_banks.py`, `auth-poc/bootstrap.py` nor `provision_cashiers.py` in production: they create test data and users.

## 4. Manual verification (before handing over)

- [ ] `sudo ./install.sh --solo 14` ends in green.
- [ ] From an external computer: `https://tienda.<dominio>`, `https://admin.<dominio>` and `https://pos.<dominio>` load with a valid padlock.
- [ ] From outside, `nmap -Pn <IP>` only shows 22, 80 and 443.
- [ ] `docker stats --no-stream`: no container close to its limit, and `free -m` with more than 1 GB available.
- [ ] `sudo reboot`: after 3 minutes everything comes back by itself (`docker ps` healthy; native MongoDB active or the `glamour-mongodb` container active).
- [ ] There is a backup in `/var/backups/glamour/<fecha>/` with `SHA256SUMS`.
- [ ] Saved passwords: on an Android (Chrome) and on an iPhone (Safari), go to `https://tienda.<dominio>` or `https://admin.<dominio>`.
  - The phone must offer to save the password, and when coming back after logging out it must offer to fill it in.
  - With «Recuérdame en este dispositivo» (remember me on this device), the e-mail must come already typed.
  - This comes from the compatibility mode and the password on the same screen of step 9.
- [ ] Redirects: in the admin, «Punto de Venta» opens `https://pos.<dominio>`. Logging out of the admin goes back to `https://admin.<dominio>/admin/login`, and in the store to `https://tienda.<dominio>/`. When logging in again, Authentik asks for the password. The `glamour-cierre-*` flows of step 9 do this.

## 5. Credentials

They all end up in **`/root/glamour-credenciales.txt`** (`600`). The agent does **not** copy them to the chat nor anywhere else: it tells the owner to read them over SSH and store them in their password manager. The technical secrets live in `ops/produccion/.env` and `glamour-go/.env`, both `600` and outside git.

## 6. First use (owner, with the base admin)

1. Go to `https://admin.<dominio>` with the base admin's **e-mail** and password.
2. Create the **branch** or branches (without a branch no register can be opened).
3. In **Cajeros** (cashiers), create the admin's own register access (the same username, admin role and a PIN) and the real cashiers, each one with their PIN.
4. Go to `https://pos.<dominio>` with username and PIN, and open the register.
5. **Print agent** on every register or label PC (Fedora or Windows): open the POS → Impresoras (or the admin → Imprimir etiquetas) on that PC and download the installer it offers; it is served from `/descargas/` by this same server, built from `REF_PRINT_AGENT` in step 5. The short link `https://pos.<dominio>/agente` downloads it too. On Fedora no administrator is needed: in the file manager, mark the file as executable and choose "Run as a program" (or `bash ~/Descargas/glamour-print-agent-linux-amd64.run`). Back in the POS, click **Autorizar esta caja** once (it also covers the admin of the same domain); pairing is automatic and no code or address is typed.
6. Load the catalog from the panel. If a bulk import is done by script, reindex afterwards: `docker exec glamour-api /app/reindex`.

## 7. Daily operation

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

**Upgrading to a new version** (for example `v1.1.0-stable`):
1. Fetch the new ops tag with the read-only token, which is not left stored in the remote:
   ```bash
   export GITHUB_TOKEN=<token>
   git -C /opt/glamour/ops -c http.extraHeader="Authorization: Basic $(printf 'x-access-token:%s' "$GITHUB_TOKEN" | base64 -w0)" fetch -q --tags
   git -C /opt/glamour/ops checkout -q <tag>
   ```
2. Change the `REF_*` in `datos.env` to the same tag.
3. `sudo -E ./install.sh --desde 5`. It updates the code, keeps secrets and data, rebuilds and restarts; the store is out of service for a few minutes while it builds.
4. If the tag changes `authentik/custom-templates` (the login template), run `$C restart authentik-server` when it finishes. Authentik keeps the templates in memory and step 8 does not restart it if it was already running; the login is unavailable for the minute it takes to come back.

**Shutting down or starting:** `$C stop` / `$C start`. Native MongoDB is a separate service (`sudo systemctl stop|start mongod`); Oracle ARM64 uses `sudo docker stop|start glamour-mongodb`.

## 8. Backups and restore

- **Daily at 03:00** in `/var/backups/glamour/<fecha>/`, with 7-day retention. Log in `/var/log/glamour-respaldo.log`.
- **Contents:** `mongo-glamour.archive.gz`, `authentik.pgdump`, `uploads.tar.gz`, `secretos.tar.gz` and `SHA256SUMS`.
- **Off the server (recommended):** install `rclone` with `sudo apt install rclone` (Ubuntu) or `sudo dnf install rclone` (Oracle Linux), configure the destination with `sudo rclone config` and add `GLAMOUR_RCLONE_DESTINO=<remoto>:<bucket>/glamour` to the line in `/etc/cron.d/glamour-respaldo`. Any compatible storage works: AWS S3, Google Cloud Storage, Azure Blob, Backblaze B2, Oracle Object Storage (10 GB free), Google Drive…

**Restore** (on this server or on a new one already installed with `install.sh`):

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

The secrets in `secretos.tar.gz` are only used on a **new** server: they go in before running step 7, so the passwords match the restored databases.

## 9. Known problems

| Symptom | Cause and solution |
|---|---|
| Step 10 does not get the certificate | The installer validates Caddy over loopback to avoid hairpin NAT blocks. If the deadline passes, check from another machine `curl -v http://tienda.<dominio>` and open TCP 80/443 in the **provider firewall** (§2); also review `docker logs --tail 100 glamour-caddy` and `/var/log/glamour-instalacion.log`. |
| Let's Encrypt answers *rate limit* on sslip.io | The `sslip.io` domain is shared and sometimes hits the weekly limit. Wait and retry step 10, or use a custom domain (§10). |
| Step 11 fails building `storefront` (killed / exit 137) | Out of memory. Raise the swap to 6 GB (`swapoff /swapfile; fallocate -l 6G /swapfile; mkswap /swapfile; swapon /swapfile`) and `--desde 11`. |
| The panel says "Token inválido" or Kong answers 401 to everything | The Authentik keys are not in Kong. Run `sudo systemctl start glamour-sync-jwks.service` and check `journalctl -u glamour-sync-jwks`. |
| "Emisor del token no reconocido" | The domain was changed without regenerating: `--desde 9`, which rewrites Authentik, Kong and the frontends. |
| The API does not start: "configuración no apta para producción" | Read the list in the error in `docker logs glamour-api`. If it mentions Wompi or SMTP, the deployed code does not have the switches (§2, prior check). |
| Creating a cashier fails with Authentik permissions | Repeat step 9 (it recreates the service accounts) and restart `glamour-api` and `glamour-pos`. |
| After upgrading, `api.<dominio>/api/v1/*` answers 502 and `docker logs glamour-kong` shows `connect() failed` towards an old IP | Kong kept the previous IP of the recreated backends. `$C restart kong`. Step 11 already does it by itself. |
| Container restarting because of memory (`OOMKilled` in `docker inspect`) | Raise **only** that `mem_limit` in `docker-compose.prod.yml` (64 MB at a time) and `$C up -d <servicio>`. Write the change down. |

## 10. Moving to a custom domain (later)

1. Create **A** records for `tienda`, `admin`, `pos`, `auth` and `api` (and the domain itself) pointing to the IP.
2. In `datos.env`: `DOMINIO_BASE=midominio.com`.
3. `sudo -E ./install.sh --desde 7`. It regenerates the URLs, reconfigures Authentik, Kong and Caddy and **rebuilds** the frontends, because the public URLs are fixed at build time.
4. On every register PC: open the POS → Impresoras and click **Autorizar esta caja** again (the domain changed); it pairs by itself.

To enable payments or e-mail when they are ready, add the real Wompi or SMTP keys to `glamour-go/.env`, remove `PAGOS_ONLINE: "false"` or `CORREO: "false"` and the empty `WOMPI_*`/`SMTP_HOST` from `x-backend-env` in `docker-compose.prod.yml`, and restart the APIs. The production validation requires everything to be complete again.

## 11. Rules for the agent

- Do not expose ports other than 22/80/443, nor publish Mongo, Redis, Meili, Kong, Postgres or Authentik ports "to test".
- Do not create users, products nor test data in production. To test the store, register a real customer and delete it afterwards from the panel.
- Do not print nor paste passwords or tokens in the chat, in commits nor in files other than the ones already planned.
- Do not edit `ops/produccion/.env`, `glamour-go/.env` nor `generado/` by hand: `install.sh` rewrites them.
- If you change anything in the deployment (a memory limit, a step), do it in the `glamour-ops` repo and write it down in this document.
- When finished, hand over: the URLs, where the credentials are, the output of step 14 and the §4 list checked.

## 12. What is tested and what is not

**Rehearsed before the handover** (x86, Docker, Authentik 2025.10.4):
- Authentik startup with the production memory limits.
- `configure_authentik.py`, repeated several times without duplicating anything. The rehearsal found and fixed three incompatibilities of the POC bootstrap with 2025.10: brands by `brand_uuid`, flows by `slug` and policy bindings by `policybindingmodel_ptr_id`.
- `service_accounts.py`: the lookup account creates and views users but gets 403 when deleting, and is not a superuser.
- The S2S token and its `sub`.
- `generate_kong.py` produces valid YAML, with no development leftovers.
- `docker compose config` and `caddy validate` without errors; `bash -n` and `shellcheck` clean.
- Tests of `glamour-go/internal/config`.
- Step 1 on Ubuntu 22.04 x86_64: detects the public IP and the provider, and builds the `sslip.io` domain.
- Step 3 on Ubuntu 22.04 in three scenarios: `iptables` with Oracle's `REJECT` (inserts before it and persists), active `ufw` (uses `ufw` without uninstalling it) and repetition without duplicating rules.

**Not tested:**
- The full run of `install.sh` on a real server, at any provider.
- MongoDB in an ARM64 container on Oracle Linux 9.8, including the boot on UEK, the volume and the backup restore.
- The real issuing of certificates on sslip.io.
- The build times with 1 CPU (on ARM or x86).
- The end-to-end OIDC login with the public domains.

If any of this fails, the step reports it and is resumed with `--desde`.
