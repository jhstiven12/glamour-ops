#!/usr/bin/env python3
"""Configures Authentik for GLAMOUR in PRODUCTION (derived from auth-poc/bootstrap.py).

Creates or updates (idempotent):
  - Property mappings: glamour-roles, glamour-pos
  - Groups: admin, operator, cashier, client
  - OAuth2 providers + applications: glamour-api, glamour-admin-panel,
    glamour-pos, pos-backend-svc, glamour-store — with the real public URLs
  - A SINGLE human user: the base admin (ADMIN_USUARIO, admin group)
  - GLAMOUR brand, Spanish texts and customer sign-up for the store

It does NOT create test users (operador1, cajero1, cliente-demo) nor touch MongoDB:
ops/produccion/install.sh does that.

Variables (exported by install.sh):
  AUTHENTIK_URL      internal URL, e.g. http://127.0.0.1:9000
  AUTHENTIK_TOKEN    API token (AUTHENTIK_BOOTSTRAP_TOKEN)
  ADMIN_URL, POS_URL, STORE_URL, API_URL   public https URLs without a trailing slash
  ADMIN_USUARIO, ADMIN_EMAIL, ADMIN_NOMBRE, ADMIN_PASSWORD
  CREAR_ADMIN_BASE   "0" = do not create nor touch the base admin (install.sh
                     sends it when there are other administrators already)
  SALIDA             file where the providers' secrets are written (600)

The client_secret values are regenerated on every run: install.sh always
rewrites glamour-go/.env with what this script leaves in SALIDA.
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
ADMIN_URL = (os.environ.get("ADMIN_URL") or sys.exit("Missing variable ADMIN_URL")).rstrip("/")
POS_URL = (os.environ.get("POS_URL") or sys.exit("Missing variable POS_URL")).rstrip("/")
API_URL = (os.environ.get("API_URL") or sys.exit("Missing variable API_URL")).rstrip("/")
ADMIN_USERNAME = (os.environ.get("ADMIN_USUARIO") or sys.exit("Missing variable ADMIN_USUARIO")).strip().lower()
ADMIN_EMAIL = (os.environ.get("ADMIN_EMAIL") or sys.exit("Missing variable ADMIN_EMAIL")).strip().lower()
ADMIN_NAME = os.environ.get("ADMIN_NOMBRE", "Administrador GLAMOUR").strip()
ADMIN_PASSWORD = os.environ.get("ADMIN_PASSWORD") or sys.exit("Missing variable ADMIN_PASSWORD")
OUTPUT_FILE = os.environ.get("SALIDA") or sys.exit("Missing variable SALIDA")
if not TOKEN:
    sys.exit(
        "AUTHENTIK_TOKEN is not set.\n"
        "Generate it in the UI: Directory → Tokens & App passwords → Create\n"
        "  identifier: poc-bootstrap\n"
        "  user: akadmin\n"
        "  intent: API Access\n"
        "Then: export AUTHENTIK_TOKEN=<key>"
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
            f"[FAIL] {label} with {slug_or_name_field}={value} not found.\n"
            "Make sure Authentik has finished starting up and that the\n"
            "initial wizard is complete."
        )
    return item

print(f"→ Connecting to {URL}")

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
# offline_access: without it Authentik does not issue a refresh token and the only way
# to renew is asking for credentials again. The interactive clients (store,
# admin, register) carry it; the machine ones (client_credentials) do not need it.
offline_pk = find_scope("offline_access")

base_scope_pks = [pk for pk in (openid_pk, email_pk, profile_pk) if pk]
api_scope_pks  = base_scope_pks + [roles_mapping["pk"]]
pos_scope_pks  = base_scope_pks + [roles_mapping["pk"], pos_mapping["pk"]]
interactive_pks = [offline_pk] if offline_pk else []

# ── Groups ────────────────────────────────────────────────────────────────────

print("→ Groups")
group_pks = {}
for name in ("admin", "operator", "cashier", "client"):
    g, c = upsert("/core/groups/", "name", name, {"name": name})
    group_pks[name] = g["pk"]
    print(f"  {name:<8} = {g['pk']} ({'created' if c else 'exists'})")

# ── OAuth2 Providers ──────────────────────────────────────────────────────────

print("→ OAuth2 providers")

# Token lifetime: the access token is short (Kong rejects any that
# lives longer than 1 h, see ops/gateway/kong.yml maximum_expiration) and it is
# renewed with the refresh token, which Authentik rotates on every use (threshold 0).
# ── Log out: back to the app ──────────────────────────────────────────────────
# Authentik 2025.10 ignores post_logout_redirect_uri: its end-session only runs
# the provider's invalidation flow and leaves the user on its own screen
# (the "you have logged out of…" page). Each app has its own: it also closes the Authentik
# session (otherwise the "log in" button logged back in without asking for the
# password) and returns to the app.
def logout_flow(slug, name, target):
    logout_stage, _ = upsert("/stages/user_logout/", "name", "glamour-cerrar-sesion",
                             {"name": "glamour-cerrar-sesion"})
    back_body = {"name": f"{slug}-volver", "mode": "static",
                 "target_static": target, "keep_context": False}
    back_stage, created = upsert("/stages/redirect/", "name", back_body["name"], back_body)
    if not created:
        update("/stages/redirect/", back_stage["pk"], back_body)
    flow_body = {"name": name, "slug": slug, "title": name,
                 "designation": "invalidation", "authentication": "none"}
    flow, created = upsert("/flows/instances/", "slug", slug, flow_body)
    if not created:
        update("/flows/instances/", slug, flow_body)
    for order, stage in ((10, logout_stage), (20, back_stage)):
        if not list_first("/flows/bindings/", target=flow["pk"], stage=stage["pk"]):
            req("POST", "/flows/bindings/", {"target": flow["pk"], "stage": stage["pk"], "order": order})
    print(f"  flow {slug:35} → {target}")
    return flow["pk"]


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
        # user_username → same `sub` in every provider (needed so that
        # an admin/cashier user has a single externalId in Mongo).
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


STORE_URL_PROVIDER = (os.environ.get("STORE_URL") or sys.exit("Missing variable STORE_URL")).rstrip("/")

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
    api_scope_pks + interactive_pks,
    access_validity="minutes=10",
    # With "save the login" the panel stays logged in like an app:
    # the refresh is rotated on every use, so the session lasts as long as it is
    # used at least once every 30 days. Without saving it, it lives in sessionStorage
    # and goes away when the browser closes; logging out revokes the refresh.
    refresh_validity="days=30",
    invalidation_flow=logout_flow("glamour-cierre-admin", "Cerrar sesión del panel",
                                   f"{ADMIN_URL}/admin/login"),
)
print(f"  glamour-admin-panel = {prov_admin['pk']} ({'created' if c else 'updated'})")

prov_pos, c = make_provider(
    "glamour-pos", "confidential",
    [],
    pos_scope_pks,
    # Previously 12 h of access token in localStorage. Now 15 min. The 12 h
    # session is kept alive by the POS backend with its own refresh in an HttpOnly
    # cookie (POST /pos/auth/refresh): Authentik does NOT issue a refresh token in the
    # password grant (it handles it like client_credentials, token.py:595), so
    # offline_access would be of no use here.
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
    api_scope_pks + interactive_pks,
    access_validity="minutes=10",
    refresh_validity="days=7",
    invalidation_flow=logout_flow("glamour-cierre-tienda", "Cerrar sesión de la tienda",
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
    # The password comes from install.sh's credentials file: repeating the
    # installation does not change it.
    req("POST", f"/core/users/{u['pk']}/set_password/", {"password": password})
    return u, created

# The Authentik login is by e-mail (identification stage further below); the
# username is the `sub` (sub_mode=user_username) and therefore the admin's
# externalId in MongoDB.
# The base admin is only for the first access: when there are real
# administrators already and the owner deleted it, repeating the installation does not revive it.
if os.environ.get("CREAR_ADMIN_BASE", "1") == "0":
    u_admin = {"pk": ""}
    print(f"  {ADMIN_USERNAME} skipped: there are other administrators already")
else:
    u_admin, c = make_user(
        ADMIN_USERNAME, ADMIN_NAME, ADMIN_EMAIL,
        [group_pks["admin"]],
        {},
        ADMIN_PASSWORD,
    )
    print(f"  {ADMIN_USERNAME} (uid={u_admin['pk']}) ({'created' if c else 'updated'})")

# ── Brand customization (GLAMOUR look & feel for flow pages) ─────────────────
# Authentik renders login and enrollment with PatternFly. branding_custom_css
# is injected into ALL flow pages, that is how we re-theme them to the brand.
# The assets (logo/favicon/bg) live in ./media/public/ and Authentik serves them
# at /media/public/<file>. brand-css.css is kept as the source of truth so it
# can be edited comfortably on disk and re-applied with a bootstrap re-run.
print("→ Branding (GLAMOUR theme)")
brand_css_path = os.path.join(os.path.dirname(__file__), "brand-css.css")
brand_css = ""
if os.path.exists(brand_css_path):
    with open(brand_css_path, "r", encoding="utf-8") as f:
        brand_css = f.read()
else:
    print(f"  WARN: brand-css.css not found at {brand_css_path} — skip CSS")

# Storefront URL for the flow's "back to the store" button (custom-templates/if/flow.html).
# Parameterized by env: STORE_URL (default = redirect of the glamour-store provider).
STORE_URL = os.environ.get("STORE_URL", "http://localhost:3000").rstrip("/")
STORE_LABEL = os.environ.get("STORE_LABEL", "Volver a la tienda")

brands = req("GET", "/core/brands/", params={"page_size": 999})
for b in (brands or {}).get("results", []):
    # Merge over the existing attributes; settings.locale=es forces the Authentik
    # UI into Spanish (buttons, "sign up", password page, etc.).
    attributes = dict(b.get("attributes") or {})
    settings = dict(attributes.get("settings") or {})
    settings["locale"] = "es"
    attributes["settings"] = settings
    attributes["store_url"] = STORE_URL
    attributes["store_label"] = STORE_LABEL
    # Authentik 2025.x identifies brands by brand_uuid (there is no "pk").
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
        # Flows are addressed by slug in the API.
        update("/flows/instances/", f["slug"], {"title": title})
        print(f"  flow {slug:35} → \"{title}\"")

# Identification stage: email-only login (cleaner UX than "Email or username").
# E-mail and password on the same screen and "remember me on this device":
# with two steps, password managers (Google, Apple, the browser's own) did not
# save them together nor was the e-mail remembered. The policy of the
# "default-authentication-flow-password-stage" flow skips the separate
# password stage, so it is not asked twice.
ident = list_first("/stages/identification/", name="default-authentication-identification")
password_stage = list_first("/stages/password/", name="default-authentication-password")
if ident:
    update("/stages/identification/", ident["pk"], {
        "user_fields": ["email"],
        "password_stage": password_stage["pk"] if password_stage else None,
        "enable_remember_me": True,
    })
    print("  identification stage → user_fields=['email'] · password on the same screen · remember me")

# Compatibility mode: no shadow DOM (ShadyDOM), so the phone's password
# managers see the fields to log in, sign up, recover and change
# the password.
for designation in ("authentication", "enrollment", "recovery", "stage_configuration"):
    for f in (req("GET", "/flows/instances/", params={"designation": designation, "page_size": 999}) or {}).get("results", []):
        if not f.get("compatibility_mode"):
            update("/flows/instances/", f["slug"], {"compatibility_mode": True})
            print(f"  flow {f['slug']:35} → compatibility with password managers")

# Prompts: translate label + placeholder into Spanish.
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

def find_enrollment_flow():
    f = list_first("/flows/instances/", slug="default-enrollment-flow")
    return f if f and f.get("slug") == "default-enrollment-flow" else None

# Only applied if the flow does not exist: applying it again recreates its bindings
# in the original order and duplicates the stage that is reordered further below.
if not find_enrollment_flow():
    req("POST", f"/managed/blueprints/{bp['pk']}/apply/")

# Look up the enrollment flow. The worker applies the blueprint in the background:
# wait up to 2 min for the flow to exist before binding it.
import time
enroll_flow = None
for _ in range(24):
    enroll_flow = find_enrollment_flow()
    if enroll_flow:
        break
    time.sleep(5)
if enroll_flow and bp.get("enabled"):
    # Once disabled, Authentik stops reconciling it (it does so periodically) and
    # keeps what was created: the customizations below are not undone.
    # The validator requires sending the path even if it does not change.
    update("/managed/blueprints/", bp["pk"], {"enabled": False, "name": bp["name"], "path": bp["path"]})
    print("  blueprint disabled after creating the flow (not reconciled)")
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
    sys.exit("[FAIL] the enrollment flow did not appear after applying the blueprint: check the Authentik worker logs and retry")

# ── Sign-up without "username": username = email (consistent with email-only login) ─
# The sample enrollment asks for a username the customer does not need (the login
# is by email). We remove that field, copy email→username with an expression
# policy on the user-write, and ask for name+e-mail BEFORE the password.
if enroll_flow:
    print("→ Enrollment: remove username (username=email)")

    # 1) Remove the 'username' prompt from the first stage
    ps_first = list_first("/stages/prompt/stages/", name="default-enrollment-prompt-first")
    if ps_first:
        username_prompts = req("GET", "/stages/prompt/prompts/",
                               params={"field_key": "username", "page_size": 999})
        uname_pks = {p["pk"] for p in (username_prompts or {}).get("results", [])}
        new_fields = [f for f in ps_first["fields"] if f not in uname_pks]
        if new_fields != ps_first["fields"]:
            update("/stages/prompt/stages/", ps_first["pk"], {"fields": new_fields})
            print("  prompt-first → username field removed")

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

    # 3) user-write: re_evaluate + bind policy · reorder name+e-mail first
    e_bindings = req("GET", "/flows/bindings/",
                     params={"target": enroll_flow["pk"], "page_size": 999})
    # Cleanup: a re-applied blueprint may have duplicated prompt-second. The
    # binding already moved to order 5 (or the first one) is kept and the rest are deleted.
    second_bindings = [b for b in (e_bindings or {}).get("results", [])
                       if (b.get("stage_obj") or {}).get("name") == "default-enrollment-prompt-second"]
    if len(second_bindings) > 1:
        keep = next((b for b in second_bindings if b.get("order") == 5), second_bindings[0])
        for b in second_bindings:
            if b["pk"] != keep["pk"]:
                req("DELETE", f"/flows/bindings/{b['pk']}/")
                print(f"  duplicate prompt-second binding deleted (order={b.get('order')})")
        e_bindings = req("GET", "/flows/bindings/",
                         params={"target": enroll_flow["pk"], "page_size": 999})
    for b in (e_bindings or {}).get("results", []):
        sname = (b.get("stage_obj") or {}).get("name", "")
        if sname == "default-enrollment-user-write":
            if not b.get("re_evaluate_policies"):
                update("/flows/bindings/", b["pk"], {"re_evaluate_policies": True})
            # Policies are bound to the binding's base model, not to its pk.
            target = b.get("policybindingmodel_ptr_id") or b["pk"]
            pbs = req("GET", "/policies/bindings/",
                      params={"target": target, "page_size": 999})
            if not any(pb.get("policy") == pol["pk"] for pb in (pbs or {}).get("results", [])):
                req("POST", "/policies/bindings/",
                    {"policy": pol["pk"], "target": target, "order": 0, "enabled": True})
            print("  user-write → re_evaluate + policy username=email")
        elif sname == "default-enrollment-prompt-second" and b.get("order") != 5:
            update("/flows/bindings/", b["pk"], {"order": 5})
            print("  prompt-second (name+e-mail) → order 5 (before password)")

# ── Secrets for install.sh ──────────────────────────────────────────────────

fd = os.open(OUTPUT_FILE, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
with os.fdopen(fd, "w") as f:
    f.write(f"""# Generated by configure_authentik.py — DO NOT commit.
OIDC_CLIENT_SECRET={api_secret}
POS_CLIENT_SECRET={pos_secret}
S2S_CLIENT_SECRET={svc_secret}
ADMIN_UID={u_admin['pk']}
""")
os.chmod(OUTPUT_FILE, 0o600)
print(f"\n✓ Authentik configured. Provider secrets in {OUTPUT_FILE}")
