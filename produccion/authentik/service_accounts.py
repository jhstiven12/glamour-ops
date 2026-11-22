"""Authentik service accounts the Go backends need (production).

It runs INSIDE the Authentik container (install.sh does it):

    docker cp service_accounts.py glamour-authentik-server:/tmp/cs.py
    docker exec glamour-authentik-server ak shell -c "exec(open('/tmp/cs.py').read())"

Creates or reuses (idempotent):

1. glamour-consulta-identidades → AUTHENTIK_TOKEN
   Creation and lookup of users when the admin creates customers, operators or
   cashiers from the panel. Least privilege (glamour-go/docs/
   sub-automatico-authentik.md): create and view users and set their
   password (the panel asks for it when creating operators and administrators;
   Authentik only accepts it via /set_password/) globally; view the providers
   glamour-api/glamour-pos and the role groups. It is NOT a superuser.

2. glamour-pos-provisioner → AUTHENTIK_TOKEN_POS
   Issues the app passwords of the register PIN. Authentik only allows
   creating a token on behalf of another user if the caller is a superuser
   (see ops/scripts/authentik-pos-provisioner.py), that is why it is separate and
   its token lives only in the POS backend.

The keys are left in /tmp/glamour-token-*.key; install.sh reads and deletes them.
"""

from authentik.core.models import Application, Group, Token, TokenIntents, User, UserTypes
from authentik.providers.oauth2.models import OAuth2Provider
from authentik.rbac.models import Role


def service_account(username, name):
    account = User.objects.filter(username=username).first()
    if account is None:
        account = User.objects.create(
            username=username,
            name=name,
            path="users/glamour",
            type=UserTypes.INTERNAL_SERVICE_ACCOUNT,
            attributes={"goauthentik.io/user/service-account": True},
        )
        print(f"account created: {username}")
    else:
        print(f"existing account: {username}")
    return account


def token_api(identifier, account, description, path):
    token = Token.objects.filter(identifier=identifier).first()
    if token is None:
        token = Token.objects.create(
            identifier=identifier,
            user=account,
            intent=TokenIntents.INTENT_API,
            description=description,
            expiring=False,
        )
        print(f"token created: {identifier}")
    else:
        token.user = account
        token.expiring = False
        token.save()
        print(f"token reused: {identifier}")
    with open(path, "w", encoding="utf-8") as target:
        target.write(token.key)


# ── 1. Identity lookup (least privilege) ──────────────────────────────────────
lookup = service_account("glamour-consulta-identidades", "Alta y consulta de identidades (GLAMOUR)")
lookup_group, _ = Group.objects.get_or_create(name="glamour-consulta-identidades", defaults={"is_superuser": False})
if lookup_group.is_superuser:
    lookup_group.is_superuser = False
    lookup_group.save()
role, _ = Role.objects.get_or_create(name="glamour-consulta-identidades")
role.assign_permission("authentik_core.add_user", "authentik_core.view_user", "authentik_core.reset_user_password")
for name in ("glamour-api", "glamour-pos"):
    provider = OAuth2Provider.objects.filter(name=name).first()
    if provider is None:
        raise SystemExit(f"provider {name} is missing: run configure_authentik.py first")
    role.assign_permission("authentik_providers_oauth2.view_oauth2provider", obj=provider)
for name in ("client", "cashier", "operator", "admin"):
    group = Group.objects.filter(name=name).first()
    if group is None:
        raise SystemExit(f"group {name} is missing: run configure_authentik.py first")
    if group.is_superuser:
        raise SystemExit(f"group {name} cannot be a superuser")
    role.assign_permission("authentik_core.view_group", obj=group)
lookup_group.roles.add(role)
lookup.ak_groups.add(lookup_group)
lookup.save()
print("consulta-identidades is superuser:", lookup.is_superuser)
token_api("glamour-consulta-identidades-api", lookup,
          "Alta y consulta de usuarios desde los backends Go", "/tmp/glamour-token-consulta.key")

# ── 2. POS PIN provisioner (superuser, only in the POS backend) ───────────────
provisioner = service_account("glamour-pos-provisioner", "Aprovisionamiento de PIN del POS (GLAMOUR)")
pos_group, created = Group.objects.get_or_create(name="glamour-pos-provisioner", defaults={"is_superuser": True})
if not pos_group.is_superuser:
    pos_group.is_superuser = True
    pos_group.save()
provisioner.ak_groups.add(pos_group)
provisioner.save()
print("pos-provisioner is superuser:", provisioner.is_superuser)
token_api("glamour-pos-provisioner-api", provisioner,
          "Emite las contrasenas de aplicacion del PIN del POS", "/tmp/glamour-token-pos.key")

# Check: the applications the backends use exist.
missing = [s for s in ("glamour-api", "glamour-pos", "pos-backend-svc") if not Application.objects.filter(slug=s).exists()]
if missing:
    raise SystemExit(f"missing applications: {missing}")
print("OK service accounts ready")
