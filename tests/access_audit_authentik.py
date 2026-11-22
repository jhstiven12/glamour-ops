"""READ ONLY: Authentik groups, privileged accounts and tokens.

    docker cp ops/tests/access_audit_authentik.py <authentik-server-container>:/tmp/aud.py
    docker exec <authentik-server-container> ak shell -c "exec(open('/tmp/aud.py').read())" 2>&1 | grep '^AUD'

It does not print keys nor full e-mails. It modifies nothing.
"""
import re
from authentik.core.models import Group, Token, User

ROLES = ("admin", "operator", "cashier", "client")
mask = lambda s: re.sub(r"^(.{2}).*@", r"\1***@", s or "")

print("AUD == grupos de rol y miembros")
for g in Group.objects.all().order_by("name"):
    print("AUD", g.name, "| SUPERUSUARIO" if g.is_superuser else "", "|", sorted(mask(u.username) for u in g.users.all()))

print("AUD == superusuarios (deben ser solo akadmin y glamour-pos-provisioner)")
for u in User.objects.all():
    if u.is_superuser:
        print("AUD", mask(u.username), "| tipo", u.type, "| activo" if u.is_active else "| inactivo")

print("AUD == usuarios en más de un grupo de rol (el rol que reciben no es predecible)")
for u in User.objects.all():
    role_groups = sorted(g.name for g in u.ak_groups.all() if g.name in ROLES)
    if len(role_groups) > 1:
        print("AUD", mask(u.username), role_groups)

print("AUD == personal activo: sucursal y último ingreso")
for u in User.objects.filter(ak_groups__name__in=("admin", "operator", "cashier"), is_active=True).distinct().order_by("username"):
    print("AUD", mask(u.username), "|", sorted(g.name for g in u.ak_groups.all() if g.name in ROLES),
          "| sucursal", (u.attributes or {}).get("branch"), "| último ingreso", str(u.last_login)[:10])

print("AUD == tokens que no expiran")
for t in Token.objects.filter(expiring=False).order_by("user__username"):
    if t.identifier.startswith("ak-outpost"):
        continue
    print("AUD", t.identifier[:48], "|", t.intent, "| de", mask(t.user.username), "| SUPERUSUARIO" if t.user.is_superuser else "")
