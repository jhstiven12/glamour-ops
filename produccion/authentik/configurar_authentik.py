#!/usr/bin/env python3
"""Configura Authentik para GLAMOUR en PRODUCCIÓN (derivado de auth-poc/bootstrap.py).

Crea o actualiza (idempotente):
  - Property mappings: glamour-roles, glamour-pos
  - Groups: admin, operator, cashier, client
  - OAuth2 providers + applications: glamour-api, glamour-admin-panel,
    glamour-pos, pos-backend-svc, glamour-store — con las URLs públicas reales
  - UN solo usuario humano: el admin base (ADMIN_USUARIO, grupo admin)
  - Marca GLAMOUR, textos en español y registro de clientes de la tienda

NO crea usuarios de prueba (operador1, cajero1, cliente-demo) ni toca MongoDB:
eso lo hace ops/produccion/instalar.sh.

Variables (las exporta instalar.sh):
  AUTHENTIK_URL      URL interna, p. ej. http://127.0.0.1:9000
  AUTHENTIK_TOKEN    token de API (AUTHENTIK_BOOTSTRAP_TOKEN)
  ADMIN_URL, POS_URL, STORE_URL, API_URL   URLs públicas https sin barra final
  ADMIN_USUARIO, ADMIN_EMAIL, ADMIN_NOMBRE, ADMIN_PASSWORD
  CREAR_ADMIN_BASE   "0" = no crear ni tocar el admin base (instalar.sh lo
                     manda cuando ya hay otros administradores)
  SALIDA             archivo donde escribir los secretos de los providers (600)

Los client_secret se regeneran en cada ejecución: instalar.sh siempre vuelve a
escribir glamour-go/.env con lo que este script deja en SALIDA.
"""

from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from secrets import token_urlsafe

URL = os.environ.get("AUTHENTIK_URL", "http://127.0.0.1:9000").rstrip("/")
TOKEN = os.environ.get("AUTHENTIK_TOKEN")
ADMIN_URL = (os.environ.get("ADMIN_URL") or sys.exit("Falta la variable ADMIN_URL")).rstrip("/")
POS_URL = (os.environ.get("POS_URL") or sys.exit("Falta la variable POS_URL")).rstrip("/")
API_URL = (os.environ.get("API_URL") or sys.exit("Falta la variable API_URL")).rstrip("/")
ADMIN_USUARIO = (os.environ.get("ADMIN_USUARIO") or sys.exit("Falta la variable ADMIN_USUARIO")).strip().lower()
ADMIN_EMAIL = (os.environ.get("ADMIN_EMAIL") or sys.exit("Falta la variable ADMIN_EMAIL")).strip().lower()
ADMIN_NOMBRE = os.environ.get("ADMIN_NOMBRE", "Administrador GLAMOUR").strip()
ADMIN_PASSWORD = os.environ.get("ADMIN_PASSWORD") or sys.exit("Falta la variable ADMIN_PASSWORD")
SALIDA = os.environ.get("SALIDA") or sys.exit("Falta la variable SALIDA")
if not TOKEN:
    sys.exit(
        "AUTHENTIK_TOKEN no está seteado.\n"
        "Generar en la UI: Directory → Tokens & App passwords → Create\n"
        "  identifier: poc-bootstrap\n"
        "  user: akadmin\n"
        "  intent: API Access\n"
        "Luego: export AUTHENTIK_TOKEN=<key>"
    )

# ── HTTP helpers ──────────────────────────────────────────────────────────────

def req(method: str, path: str, body=None, params=None):
    qs = ""
    if params:
        qs = "?" + "&".join(
            f"{urllib.parse.quote(k)}={urllib.parse.quote(str(v))}"
            for k, v in params.items()
        )
    full = f"{URL}/api/v3{path}{qs}"
    data = None
    if body is not None:
        data = json.dumps(body).encode()
    r = urllib.request.Request(
        full,
        method=method,
        data=data,
        headers={
            "Authorization": f"Bearer {TOKEN}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        },
    )
    try:
        with urllib.request.urlopen(r, timeout=20) as resp:
            txt = resp.read().decode()
            return json.loads(txt) if txt else None
    except urllib.error.HTTPError as e:
        detail = e.read().decode()
        sys.exit(f"\n[FAIL] {method} {path}\n  HTTP {e.code}\n  body: {detail[:600]}")
    except urllib.error.URLError as e:
        sys.exit(f"\n[FAIL] {method} {path}\n  network: {e.reason}")


def list_first(path: str, **params):
    res = req("GET", path, params=params)
    if not res:
        return None
    results = res.get("results", []) if isinstance(res, dict) else []
    return results[0] if results else None


def upsert(path: str, lookup_field: str, lookup_value: str, body: dict):
    """GET-or-CREATE. Returns the entity dict. Re-run safe."""
    found = list_first(path, **{lookup_field: lookup_value})
    if found:
        return found, False
    return req("POST", path, body), True


def update(path: str, pk, patch: dict):
    return req("PATCH", f"{path}{pk}/", patch)


# ── Resolve dependencies (flows, signing key) ─────────────────────────────────

def pick(slug_or_name_field: str, value: str, path: str, label: str):
    item = list_first(path, **{slug_or_name_field: value})
    if not item:
        sys.exit(
            f"[FAIL] No se encontró {label} con {slug_or_name_field}={value}.\n"
            "Asegúrate de que Authentik haya terminado de arrancar y que el\n"
            "wizard inicial esté completo."
        )
    return item

print(f"→ Conectando a {URL}")

auth_flow = pick(
    "slug", "default-provider-authorization-implicit-consent",
    "/flows/instances/", "authorization flow",
)
invalidation_flow = pick(
    "slug", "default-provider-invalidation-flow",
    "/flows/instances/", "invalidation flow",
)
# Authentication flow — used by /authorize to identify the user before issuing
# tokens. Without this set explicitly, Authentik 2025.x leaves it null and the
# enrollment-then-authorize chain fails because the provider can't promote the
# Django session into a flow-plan-validated session → access-denied.
authentication_flow = pick(
    "slug", "default-authentication-flow",
    "/flows/instances/", "authentication flow",
)
signing_key = pick(
    "name", "authentik Self-signed Certificate",
    "/crypto/certificatekeypairs/", "signing key",
)

flow_auth_pk = auth_flow["pk"]
flow_inv_pk = invalidation_flow["pk"]
flow_authn_pk = authentication_flow["pk"]
signing_key_pk = signing_key["pk"]

print(f"  authorization_flow  = {flow_auth_pk}")
print(f"  authentication_flow = {flow_authn_pk}")
print(f"  invalidation_flow   = {flow_inv_pk}")
print(f"  signing_key         = {signing_key_pk}")

# ── Property Mappings (scope mappings) ────────────────────────────────────────

GLAMOUR_ROLES_EXPR = '''canonical = {"admin", "operator", "cashier", "client"}
role = "client"
for g in request.user.ak_groups.all():
    if g.name in canonical:
        role = g.name
        break
branch = request.user.attributes.get("branch")
return {"role": role, "branch": branch}
'''

GLAMOUR_POS_EXPR = '''perms_default = {
    "cashier": ["sale.create", "session.open_own"],
    "operator": ["sale.create", "sale.refund", "session.open_any", "inventory.adjust"],
    "admin": ["*"],
}
canonical = {"admin", "operator", "cashier"}
role = "client"
for g in request.user.ak_groups.all():
    if g.name in canonical:
        role = g.name
        break
perms = request.user.attributes.get("pos_permissions") or perms_default.get(role, [])
return {"permissions": perms, "username": request.user.username}
'''

print("→ Property mappings")
roles_mapping, c = upsert(
    "/propertymappings/provider/scope/", "scope_name", "glamour-roles",
    {
        "name": "glamour-roles",
        "scope_name": "glamour-roles",
        "description": "Adds role + branch to the token",
        "expression": GLAMOUR_ROLES_EXPR,
    },
)
print(f"  glamour-roles  = {roles_mapping['pk']} ({'created' if c else 'exists'})")

pos_mapping, c = upsert(
    "/propertymappings/provider/scope/", "scope_name", "glamour-pos",
    {
        "name": "glamour-pos",
        "scope_name": "glamour-pos",
        "description": "Adds permissions + username for POS",
        "expression": GLAMOUR_POS_EXPR,
    },
)
print(f"  glamour-pos    = {pos_mapping['pk']} ({'created' if c else 'exists'})")

# Lookup the built-in openid/email/profile mappings to attach as well.
def find_scope(scope_name):
    m = list_first("/propertymappings/provider/scope/", scope_name=scope_name)
    return m["pk"] if m else None

openid_pk  = find_scope("openid")
email_pk   = find_scope("email")
profile_pk = find_scope("profile")
# offline_access: sin él Authentik no emite refresh token y la única forma de
# renovar es volver a pedir credenciales. Los clientes interactivos (tienda,
# admin, caja) lo llevan; los de máquina (client_credentials) no lo necesitan.
offline_pk = find_scope("offline_access")

base_scope_pks = [pk for pk in (openid_pk, email_pk, profile_pk) if pk]
api_scope_pks  = base_scope_pks + [roles_mapping["pk"]]
pos_scope_pks  = base_scope_pks + [roles_mapping["pk"], pos_mapping["pk"]]
interactivo_pks = [offline_pk] if offline_pk else []

# ── Groups ────────────────────────────────────────────────────────────────────

print("→ Groups")
group_pks = {}
for name in ("admin", "operator", "cashier", "client"):
    g, c = upsert("/core/groups/", "name", name, {"name": name})
    group_pks[name] = g["pk"]
    print(f"  {name:<8} = {g['pk']} ({'created' if c else 'exists'})")

# ── OAuth2 Providers ──────────────────────────────────────────────────────────

print("→ OAuth2 providers")

# Vida de los tokens: el access token es corto (Kong rechaza cualquiera que
# viva más de 1 h, ver ops/gateway/kong.yml maximum_expiration) y se renueva
# con el refresh token, que Authentik rota en cada uso (threshold 0).
# ── Cerrar sesión: de vuelta a la app ────────────────────────────────────────
# Authentik 2025.10 ignora post_logout_redirect_uri: su end-session solo corre
# el invalidation flow del provider y deja al usuario en su propia pantalla
# («Has cerrado sesión de…»). Cada app tiene el suyo: cierra también la sesión
# de Authentik (si no, «Iniciar sesión» volvía a entrar sin pedir la
# contraseña) y regresa a la app.
def flujo_cierre(slug, nombre, destino):
    salir, _ = upsert("/stages/user_logout/", "name", "glamour-cerrar-sesion",
                      {"name": "glamour-cerrar-sesion"})
    cuerpo_volver = {"name": f"{slug}-volver", "mode": "static",
                     "target_static": destino, "keep_context": False}
    volver, creado = upsert("/stages/redirect/", "name", cuerpo_volver["name"], cuerpo_volver)
    if not creado:
        update("/stages/redirect/", volver["pk"], cuerpo_volver)
    cuerpo_flujo = {"name": nombre, "slug": slug, "title": nombre,
                    "designation": "invalidation", "authentication": "none"}
    flujo, creado = upsert("/flows/instances/", "slug", slug, cuerpo_flujo)
    if not creado:
        update("/flows/instances/", slug, cuerpo_flujo)
    for orden, etapa in ((10, salir), (20, volver)):
        if not list_first("/flows/bindings/", target=flujo["pk"], stage=etapa["pk"]):
            req("POST", "/flows/bindings/", {"target": flujo["pk"], "stage": etapa["pk"], "order": orden})
    print(f"  flow {slug:35} → {destino}")
    return flujo["pk"]


def make_provider(name, client_type, redirect_uris, scope_pks, *,
                  access_validity="minutes=10",
                  refresh_validity="days=1",
                  client_secret=None,
                  invalidation_flow=None):
    body = {
        "name": name,
        "client_type": client_type,            # confidential | public
        "client_id": name,
        "authorization_flow": flow_auth_pk,
        "authentication_flow": flow_authn_pk,
        "invalidation_flow": invalidation_flow or flow_inv_pk,
        "signing_key": signing_key_pk,
        "access_code_validity": "minutes=10",
        "access_token_validity": access_validity,
        "refresh_token_validity": refresh_validity,
        "refresh_token_threshold": "seconds=0",
        "include_claims_in_id_token": True,
        # user_username → mismo `sub` en todos los providers (necesario para que
        # un usuario admin/cajero tenga un único externalId en Mongo).
        "sub_mode": "user_username",
        "issuer_mode": "global",
        "property_mappings": scope_pks,
        "redirect_uris": [
            {"matching_mode": "strict", "url": u} for u in redirect_uris
        ],
    }
    if client_secret is not None:
        body["client_secret"] = client_secret

    existing = list_first("/providers/oauth2/", name=name)
    if existing:
        update("/providers/oauth2/", existing["pk"], body)
        return req("GET", f"/providers/oauth2/{existing['pk']}/"), False
    return req("POST", "/providers/oauth2/", body), True


STORE_URL_PROVIDER = (os.environ.get("STORE_URL") or sys.exit("Falta la variable STORE_URL")).rstrip("/")

# Confidential providers get fixed secrets so the .env file is reproducible.
api_secret     = token_urlsafe(48)
pos_secret     = token_urlsafe(48)
svc_secret     = token_urlsafe(48)

prov_api, c = make_provider(
    "glamour-api", "confidential",
    [f"{API_URL}/auth/callback"],
    api_scope_pks,
    client_secret=api_secret,
)
print(f"  glamour-api         = {prov_api['pk']} ({'created' if c else 'updated'})")

prov_admin, c = make_provider(
    "glamour-admin-panel", "public",
    [
        f"{ADMIN_URL}/auth/callback",
        f"{ADMIN_URL}/silent-renew",
    ],
    api_scope_pks + interactivo_pks,
    access_validity="minutes=10",
    # Con «guardar el inicio de sesión» el panel queda iniciado como una app:
    # el refresh se rota en cada uso, así que la sesión sigue mientras se use
    # al menos una vez cada 30 días. Sin guardarla vive en sessionStorage y se
    # va al cerrar el navegador; cerrar sesión revoca el refresh.
    refresh_validity="days=30",
    invalidation_flow=flujo_cierre("glamour-cierre-admin", "Cerrar sesión del panel",
                                   f"{ADMIN_URL}/admin/login"),
)
print(f"  glamour-admin-panel = {prov_admin['pk']} ({'created' if c else 'updated'})")

prov_pos, c = make_provider(
    "glamour-pos", "confidential",
    [],
    pos_scope_pks,
    # Antes 12 h de access token en localStorage. Ahora 15 min. El turno de
    # 12 h lo sostiene el backend POS con un refresh propio en cookie HttpOnly
    # (POST /pos/auth/refresh): Authentik NO emite refresh token en el
    # password grant (lo atiende como client_credentials, token.py:595), así
    # que offline_access aquí no serviría de nada.
    access_validity="minutes=15",
    refresh_validity="hours=12",
    client_secret=pos_secret,
)
print(f"  glamour-pos         = {prov_pos['pk']} ({'created' if c else 'updated'})")

prov_svc, c = make_provider(
    "pos-backend-svc", "confidential",
    [],
    base_scope_pks + [pos_mapping["pk"]],
    access_validity="minutes=15",
    refresh_validity="minutes=15",
    client_secret=svc_secret,
)
print(f"  pos-backend-svc     = {prov_svc['pk']} ({'created' if c else 'updated'})")

# Storefront — public PKCE for the e-commerce store (clients with role=client).
prov_store, c = make_provider(
    "glamour-store", "public",
    [
        f"{STORE_URL_PROVIDER}/auth/callback",
        f"{STORE_URL_PROVIDER}/silent-renew",
    ],
    api_scope_pks + interactivo_pks,
    access_validity="minutes=10",
    refresh_validity="days=7",
    invalidation_flow=flujo_cierre("glamour-cierre-tienda", "Cerrar sesión de la tienda",
                                   f"{STORE_URL_PROVIDER}/"),
)
print(f"  glamour-store       = {prov_store['pk']} ({'created' if c else 'updated'})")

# ── Applications (bind to providers) ─────────────────────────────────────────

print("→ Applications")
def make_app(name, slug, provider_pk):
    # Apps don't drift in the POC scope — only create if missing. Patching with
    # the same slug+provider fails on Authentik 2025.x (validator complains).
    #
    # NOTE: Authentik's ?slug= filter on /core/applications/ is fuzzy, not
    # strict — it falls back to returning all apps when there's no exact match,
    # which made list_first() return the wrong app. We list all and exact-match
    # client-side.
    res = req("GET", "/core/applications/", params={"page_size": 999})
    for r in (res or {}).get("results", []):
        if r.get("slug") == slug:
            return r, False
    body = {
        "name": name,
        "slug": slug,
        "provider": provider_pk,
        "policy_engine_mode": "any",
        "meta_launch_url": "",
    }
    return req("POST", "/core/applications/", body), True

for name, slug, pk in [
    ("Glamour API",                "glamour-api",          prov_api["pk"]),
    ("Glamour Admin Panel",        "glamour-admin",        prov_admin["pk"]),
    ("Glamour POS",                "glamour-pos",          prov_pos["pk"]),
    ("Glamour POS Backend Service","pos-backend-svc",      prov_svc["pk"]),
    ("Glamour Store",              "glamour-store",        prov_store["pk"]),
]:
    app, c = make_app(name, slug, pk)
    print(f"  {slug:<20} ({'created' if c else 'exists'})")

# ── Users ─────────────────────────────────────────────────────────────────────

print("→ Users")

def make_user(username, name, email, group_pks_for_user, attributes, password):
    existing = list_first("/core/users/", username=username)
    body = {
        "username": username,
        "name": name,
        "email": email,
        "groups": group_pks_for_user,
        "attributes": attributes,
        "is_active": True,
        "path": "users",
    }
    if existing:
        u = update("/core/users/", existing["pk"], body)
        created = False
    else:
        u = req("POST", "/core/users/", body)
        created = True
    # La contraseña sale del archivo de credenciales de instalar.sh: repetir la
    # instalación no la cambia.
    req("POST", f"/core/users/{u['pk']}/set_password/", {"password": password})
    return u, created

# El login de Authentik es por correo (identification stage más abajo); el
# username es el `sub` (sub_mode=user_username) y por tanto el externalId del
# admin en MongoDB.
# El admin base es solo para el primer acceso: cuando ya hay administradores
# reales y la persona dueña lo borró, repetir la instalación no lo revive.
if os.environ.get("CREAR_ADMIN_BASE", "1") == "0":
    u_admin = {"pk": ""}
    print(f"  {ADMIN_USUARIO} omitido: ya hay otros administradores")
else:
    u_admin, c = make_user(
        ADMIN_USUARIO, ADMIN_NOMBRE, ADMIN_EMAIL,
        [group_pks["admin"]],
        {},
        ADMIN_PASSWORD,
    )
    print(f"  {ADMIN_USUARIO} (uid={u_admin['pk']}) ({'created' if c else 'updated'})")

# ── Brand customization (GLAMOUR look & feel para flow pages) ────────────────
# Authentik renderiza login y enrollment con PatternFly. branding_custom_css
# se inyecta en TODAS las páginas de flow, así re-tematizamos a la marca.
# Los assets (logo/favicon/bg) viven en ./media/public/ y Authentik los sirve
# en /media/public/<file>. brand-css.css se mantiene como source-of-truth para
# poder editarlo cómodo en disco y re-aplicar con un bootstrap re-run.
print("→ Branding (GLAMOUR theme)")
brand_css_path = os.path.join(os.path.dirname(__file__), "brand-css.css")
brand_css = ""
if os.path.exists(brand_css_path):
    with open(brand_css_path, "r", encoding="utf-8") as f:
        brand_css = f.read()
else:
    print(f"  WARN: brand-css.css no encontrado en {brand_css_path} — skip CSS")

# Storefront URL para el botón "Volver a la tienda" del flow (custom-templates/if/flow.html).
# Parametrizado por env: STORE_URL (default = redirect del provider glamour-store).
STORE_URL = os.environ.get("STORE_URL", "http://localhost:3000").rstrip("/")
STORE_LABEL = os.environ.get("STORE_LABEL", "Volver a la tienda")

brands = req("GET", "/core/brands/", params={"page_size": 999})
for b in (brands or {}).get("results", []):
    # Merge sobre attributes existentes; settings.locale=es fuerza la UI de
    # Authentik en español (botones, "Regístrate", página de contraseña, etc.).
    attributes = dict(b.get("attributes") or {})
    settings = dict(attributes.get("settings") or {})
    settings["locale"] = "es"
    attributes["settings"] = settings
    attributes["store_url"] = STORE_URL
    attributes["store_label"] = STORE_LABEL
    # Authentik 2025.x identifica las marcas por brand_uuid (no hay "pk").
    update("/core/brands/", b.get("brand_uuid") or b["pk"], {
        "branding_title": "GLAMOUR",
        "branding_logo": "/media/public/glamour-logo.png",
        "branding_favicon": "/media/public/glamour-favicon.png",
        "branding_custom_css": brand_css,
        "attributes": attributes,
    })
    print(f"  brand {b['domain']} → title=GLAMOUR · css={len(brand_css)}B · "
          f"locale=es · store={STORE_URL}")

# Localize flow titles ("Welcome to authentik!" → GLAMOUR copy).
flow_titles = {
    "default-authentication-flow": "Bienvenida a GLAMOUR",
    "default-enrollment-flow":     "Crea tu cuenta GLAMOUR",
    "default-source-enrollment":   "Elige tu nombre de usuario",
}
for slug, title in flow_titles.items():
    f = list_first("/flows/instances/", slug=slug)
    if f:
        # Los flujos se direccionan por slug en la API.
        update("/flows/instances/", f["slug"], {"title": title})
        print(f"  flow {slug:35} → \"{title}\"")

# Identification stage: email-only login (cleaner UX que "Email or username").
# Correo y contraseña en la misma pantalla y «Recuérdame en este dispositivo»:
# en dos pasos, los gestores de contraseñas (Google, Apple, el del navegador)
# no los guardaban juntos ni el correo quedaba recordado. La política del
# flujo "default-authentication-flow-password-stage" salta la etapa de
# contraseña aparte, así que no se pide dos veces.
ident = list_first("/stages/identification/", name="default-authentication-identification")
clave_stage = list_first("/stages/password/", name="default-authentication-password")
if ident:
    update("/stages/identification/", ident["pk"], {
        "user_fields": ["email"],
        "password_stage": clave_stage["pk"] if clave_stage else None,
        "enable_remember_me": True,
    })
    print("  identification stage → user_fields=['email'] · contraseña en la misma pantalla · recuérdame")

# Modo compatibilidad: sin shadow DOM (ShadyDOM), así los gestores de
# contraseñas del celular ven los campos de entrar, registrarse, recuperar y
# cambiar la contraseña.
for designacion in ("authentication", "enrollment", "recovery", "stage_configuration"):
    for f in (req("GET", "/flows/instances/", params={"designation": designacion, "page_size": 999}) or {}).get("results", []):
        if not f.get("compatibility_mode"):
            update("/flows/instances/", f["slug"], {"compatibility_mode": True})
            print(f"  flow {f['slug']:35} → compatibilidad con gestores de contraseñas")

# Prompts: traducir label + placeholder al español.
prompt_translations = {
    "username":        ("Nombre de usuario",    "Elige tu usuario"),
    "email":           ("Correo electrónico",   "tu@email.com"),
    "name":            ("Nombre completo",      "Como quieres que te llamemos"),
    "password":        ("Contraseña",           "Mínimo 8 caracteres"),
    "password_repeat": ("Repite la contraseña", "Repite la contraseña"),
}
prompts = req("GET", "/stages/prompt/prompts/", params={"page_size": 999})
for p in (prompts or {}).get("results", []):
    fk = p.get("field_key")
    if fk in prompt_translations:
        label, placeholder = prompt_translations[fk]
        update("/stages/prompt/prompts/", p["pk"], {
            "label": label,
            "placeholder": placeholder,
        })
        print(f"  prompt {fk:18} → \"{label}\"")

# ── Self-enrollment flow (storefront "Sign up" link) ─────────────────────────
# Authentik ships a 2-stage enrollment flow as an example blueprint but it's
# not instantiated by default. We enable it and bind it to the identification
# stage of default-authentication-flow so the login page shows a "Sign up" link.
print("→ Self-enrollment flow")

def find_blueprint_by_name(name):
    res = req("GET", "/managed/blueprints/", params={"page_size": 999})
    for b in (res or {}).get("results", []):
        if b.get("name") == name:
            return b
    return None

ENROLL_BLUEPRINT_NAME = "glamour-enrollment-flow"
bp = find_blueprint_by_name(ENROLL_BLUEPRINT_NAME)
if not bp:
    bp = req("POST", "/managed/blueprints/", {
        "name": ENROLL_BLUEPRINT_NAME,
        "path": "example/flows-enrollment-2-stage.yaml",
        "enabled": True,
    })
    print(f"  blueprint created (pk={bp['pk']})")
else:
    print(f"  blueprint exists  (pk={bp['pk']})")

def flujo_registro():
    f = list_first("/flows/instances/", slug="default-enrollment-flow")
    return f if f and f.get("slug") == "default-enrollment-flow" else None

# Solo se aplica si el flujo no existe: aplicarlo de nuevo recrea sus enlaces
# en el orden original y duplica la etapa que se reordena más abajo.
if not flujo_registro():
    req("POST", f"/managed/blueprints/{bp['pk']}/apply/")

# Look up the enrollment flow. El worker aplica el blueprint en segundo plano:
# se espera hasta 2 min a que el flujo exista antes de enlazarlo.
import time
enroll_flow = None
for _ in range(24):
    enroll_flow = flujo_registro()
    if enroll_flow:
        break
    time.sleep(5)
if enroll_flow and bp.get("enabled"):
    # Desactivado, Authentik deja de reconciliarlo (lo hace periódicamente) y
    # conserva lo creado: las personalizaciones de abajo no se deshacen.
    # El validador exige mandar la ruta aunque no cambie.
    update("/managed/blueprints/", bp["pk"], {"enabled": False, "name": bp["name"], "path": bp["path"]})
    print("  blueprint desactivado tras crear el flujo (no se reconcilia)")
if enroll_flow:
    print(f"  enrollment_flow   = {enroll_flow['pk']} (slug={enroll_flow['slug']})")
    # Bind it to the identification stage so the "Sign up" link appears.
    ident = list_first("/stages/identification/", name="default-authentication-identification")
    if ident:
        # PATCH requires user_fields to satisfy the "at least one source"
        # validator that fires when enrollment_flow is set.
        update("/stages/identification/", ident["pk"], {
            "enrollment_flow": enroll_flow["pk"],
            "user_fields": ident.get("user_fields") or ["email", "username"],
        })
        print(f"  identification stage → bound enrollment flow")
    else:
        print("  WARN: no identification stage found — bind manually in UI")
else:
    sys.exit("[FAIL] el flujo de registro no apareció tras aplicar el blueprint: revisa los logs del worker de Authentik y repite")

# ── Registro sin "usuario": username = email (consistente con login email-only) ─
# El enrollment de ejemplo pide un username que el cliente no necesita (el login
# es por email). Quitamos ese campo, copiamos email→username con una expression
# policy en el user-write, y pedimos nombre+correo ANTES que la contraseña.
if enroll_flow:
    print("→ Enrollment: quitar username (username=email)")

    # 1) Quitar el prompt 'username' del primer stage
    ps_first = list_first("/stages/prompt/stages/", name="default-enrollment-prompt-first")
    if ps_first:
        uprompts = req("GET", "/stages/prompt/prompts/",
                       params={"field_key": "username", "page_size": 999})
        uname_pks = {p["pk"] for p in (uprompts or {}).get("results", [])}
        new_fields = [f for f in ps_first["fields"] if f not in uname_pks]
        if new_fields != ps_first["fields"]:
            update("/stages/prompt/stages/", ps_first["pk"], {"fields": new_fields})
            print("  prompt-first → campo username removido")

    # 2) Expression policy: username = email
    EXPR_USERNAME = (
        'data = request.context.get("prompt_data", {})\n'
        'email = data.get("email")\n'
        'if email:\n'
        '    data["username"] = email\n'
        'return True'
    )
    pol = list_first("/policies/expression/", name="glamour-username-from-email")
    if not pol:
        pol = req("POST", "/policies/expression/",
                  {"name": "glamour-username-from-email", "expression": EXPR_USERNAME})
    else:
        update("/policies/expression/", pol["pk"], {"expression": EXPR_USERNAME})
    print(f"  expression policy username=email (pk={pol['pk']})")

    # 3) user-write: re_evaluate + bind policy · reordenar nombre+correo primero
    e_bindings = req("GET", "/flows/bindings/",
                     params={"target": enroll_flow["pk"], "page_size": 999})
    # Limpieza: un blueprint re-aplicado pudo duplicar prompt-second. Se
    # conserva el enlace ya movido al orden 5 (o el primero) y se borra el resto.
    segundos = [b for b in (e_bindings or {}).get("results", [])
                if (b.get("stage_obj") or {}).get("name") == "default-enrollment-prompt-second"]
    if len(segundos) > 1:
        conservar = next((b for b in segundos if b.get("order") == 5), segundos[0])
        for b in segundos:
            if b["pk"] != conservar["pk"]:
                req("DELETE", f"/flows/bindings/{b['pk']}/")
                print(f"  enlace duplicado de prompt-second eliminado (order={b.get('order')})")
        e_bindings = req("GET", "/flows/bindings/",
                         params={"target": enroll_flow["pk"], "page_size": 999})
    for b in (e_bindings or {}).get("results", []):
        sname = (b.get("stage_obj") or {}).get("name", "")
        if sname == "default-enrollment-user-write":
            if not b.get("re_evaluate_policies"):
                update("/flows/bindings/", b["pk"], {"re_evaluate_policies": True})
            # Las políticas se atan al modelo base del enlace, no a su pk.
            destino = b.get("policybindingmodel_ptr_id") or b["pk"]
            pbs = req("GET", "/policies/bindings/",
                      params={"target": destino, "page_size": 999})
            if not any(pb.get("policy") == pol["pk"] for pb in (pbs or {}).get("results", [])):
                req("POST", "/policies/bindings/",
                    {"policy": pol["pk"], "target": destino, "order": 0, "enabled": True})
            print("  user-write → re_evaluate + policy username=email")
        elif sname == "default-enrollment-prompt-second" and b.get("order") != 5:
            update("/flows/bindings/", b["pk"], {"order": 5})
            print("  prompt-second (nombre+correo) → order 5 (antes que contraseña)")

# ── Secretos para instalar.sh ───────────────────────────────────────────────

fd = os.open(SALIDA, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
with os.fdopen(fd, "w") as f:
    f.write(f"""# Generado por configurar_authentik.py — NO commitear.
OIDC_CLIENT_SECRET={api_secret}
POS_CLIENT_SECRET={pos_secret}
S2S_CLIENT_SECRET={svc_secret}
ADMIN_UID={u_admin['pk']}
""")
os.chmod(SALIDA, 0o600)
print(f"\n✓ Authentik configurado. Secretos de providers en {SALIDA}")
