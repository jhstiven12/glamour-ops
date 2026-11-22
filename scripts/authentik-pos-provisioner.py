"""Creates in Authentik the service account that issues the POS PINs.

WHY IT EXISTS
-------------
The PIN the cashier types at the register is not an Authentik credential: the
backend translates it into an "app password" (App password Token) of the
cashier and exchanges it for a JWT with grant_type=password.

Authentik only allows creating a token ON BEHALF OF ANOTHER USER if the caller is
a superuser — `authentik/core/api/tokens.py::TokenViewSet.perform_create`
reassigns the token to `request.user` for any other account, without warning.
There is no RBAC permission that enables it. That is why PIN provisioning uses a
dedicated service account, separate from `glamour-consulta-identidades` (which
keeps only add_user/view_user), and its token lives only in the POS backend,
in AUTHENTIK_TOKEN_POS.

HOW TO RUN IT (dev, Authentik in Docker)
----------------------------------------
    docker cp ops/scripts/authentik-pos-provisioner.py authpoc-server:/tmp/p.py
    docker exec authpoc-server ak shell -c "exec(open('/tmp/p.py').read())"
    docker exec authpoc-server cat /tmp/pos-provisioner.key   # → the token

Then, in glamour-go/.env:

    AUTHENTIK_TOKEN_POS=<the printed token>

and restart glamour-pos. Without that variable the backend uses AUTHENTIK_TOKEN,
which is not a superuser: saving a PIN fails with an explicit message instead of
leaving a PIN that would never work.

In production the UI equivalent is: Directory → Users → Create service
account `glamour-pos-provisioner`, add it to a group with "Is superuser",
create a non-expiring API intent token and copy it to AUTHENTIK_TOKEN_POS.
"""

from authentik.core.models import Group, Token, TokenIntents, User, UserTypes

USERNAME = "glamour-pos-provisioner"
GROUP = "glamour-pos-provisioner"
TOKEN_IDENTIFIER = "glamour-pos-provisioner-api"
KEY_PATH = "/tmp/pos-provisioner.key"

account = User.objects.filter(username=USERNAME).first()
if account is None:
    account = User.objects.create(
        username=USERNAME,
        name="Aprovisionamiento de PIN del POS (GLAMOUR)",
        path="users/glamour",
        type=UserTypes.INTERNAL_SERVICE_ACCOUNT,
        attributes={"goauthentik.io/user/service-account": True},
    )
    print("service account created")
else:
    print("service account already existed")

group, created = Group.objects.get_or_create(name=GROUP, defaults={"is_superuser": True})
if not group.is_superuser:
    group.is_superuser = True
    group.save()
account.ak_groups.add(group)
account.save()
print(f"superuser group {'created' if created else 'reused'}: {group.name}")

token = Token.objects.filter(identifier=TOKEN_IDENTIFIER).first()
if token is None:
    token = Token.objects.create(
        identifier=TOKEN_IDENTIFIER,
        user=account,
        intent=TokenIntents.INTENT_API,
        description="Emite las contrasenas de aplicacion del PIN del POS",
        expiring=False,
    )
    print("API token created")
else:
    token.user = account
    token.expiring = False
    token.save()
    print("API token reused")

print("is superuser:", account.is_superuser)
with open(KEY_PATH, "w", encoding="utf-8") as target:
    target.write(token.key)
print(f"key written to {KEY_PATH} (read it with: docker exec <container> cat {KEY_PATH})")
