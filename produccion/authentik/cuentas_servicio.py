"""Cuentas de servicio de Authentik que necesitan los backends Go (producción).

Se ejecuta DENTRO del contenedor de Authentik (lo hace instalar.sh):

    docker cp cuentas_servicio.py glamour-authentik-server:/tmp/cs.py
    docker exec glamour-authentik-server ak shell -c "exec(open('/tmp/cs.py').read())"

Crea o reutiliza (idempotente):

1. glamour-consulta-identidades → AUTHENTIK_TOKEN
   Alta y consulta de usuarios cuando el admin crea clientes, operadores o
   cajeros desde el panel. Mínimo privilegio (glamour-go/docs/
   sub-automatico-authentik.md): crear y ver usuarios y fijarles la
   contraseña (el panel la pide al crear operadores y administradores;
   Authentik solo la acepta por /set_password/) en global; ver los providers
   glamour-api/glamour-pos y los grupos de rol. NO es superusuario.

2. glamour-pos-provisioner → AUTHENTIK_TOKEN_POS
   Emite las contraseñas de aplicación del PIN de caja. Authentik solo deja
   crear un token a nombre de otro usuario si quien llama es superusuario
   (ver ops/scripts/authentik-pos-provisioner.py), por eso va aparte y su
   token vive únicamente en el backend POS.

Las claves quedan en /tmp/glamour-token-*.key; instalar.sh las lee y las borra.
"""

from authentik.core.models import Application, Group, Token, TokenIntents, User, UserTypes
from authentik.providers.oauth2.models import OAuth2Provider
from authentik.rbac.models import Role


def cuenta_de_servicio(usuario, nombre):
    cuenta = User.objects.filter(username=usuario).first()
    if cuenta is None:
        cuenta = User.objects.create(
            username=usuario,
            name=nombre,
            path="users/glamour",
            type=UserTypes.INTERNAL_SERVICE_ACCOUNT,
            attributes={"goauthentik.io/user/service-account": True},
        )
        print(f"cuenta creada: {usuario}")
    else:
        print(f"cuenta existente: {usuario}")
    return cuenta


def token_api(identificador, cuenta, descripcion, ruta):
    token = Token.objects.filter(identifier=identificador).first()
    if token is None:
        token = Token.objects.create(
            identifier=identificador,
            user=cuenta,
            intent=TokenIntents.INTENT_API,
            description=descripcion,
            expiring=False,
        )
        print(f"token creado: {identificador}")
    else:
        token.user = cuenta
        token.expiring = False
        token.save()
        print(f"token reutilizado: {identificador}")
    with open(ruta, "w", encoding="utf-8") as destino:
        destino.write(token.key)


# ── 1. Consulta de identidades (mínimo privilegio) ──────────────────────────
consulta = cuenta_de_servicio("glamour-consulta-identidades", "Alta y consulta de identidades (GLAMOUR)")
grupo_consulta, _ = Group.objects.get_or_create(name="glamour-consulta-identidades", defaults={"is_superuser": False})
if grupo_consulta.is_superuser:
    grupo_consulta.is_superuser = False
    grupo_consulta.save()
rol, _ = Role.objects.get_or_create(name="glamour-consulta-identidades")
rol.assign_permission("authentik_core.add_user", "authentik_core.view_user", "authentik_core.reset_user_password")
for nombre in ("glamour-api", "glamour-pos"):
    proveedor = OAuth2Provider.objects.filter(name=nombre).first()
    if proveedor is None:
        raise SystemExit(f"falta el provider {nombre}: corre antes configurar_authentik.py")
    rol.assign_permission("authentik_providers_oauth2.view_oauth2provider", obj=proveedor)
for nombre in ("client", "cashier", "operator", "admin"):
    grupo = Group.objects.filter(name=nombre).first()
    if grupo is None:
        raise SystemExit(f"falta el grupo {nombre}: corre antes configurar_authentik.py")
    if grupo.is_superuser:
        raise SystemExit(f"el grupo {nombre} no puede ser superusuario")
    rol.assign_permission("authentik_core.view_group", obj=grupo)
grupo_consulta.roles.add(rol)
consulta.ak_groups.add(grupo_consulta)
consulta.save()
print("consulta-identidades es superusuario:", consulta.is_superuser)
token_api("glamour-consulta-identidades-api", consulta,
          "Alta y consulta de usuarios desde los backends Go", "/tmp/glamour-token-consulta.key")

# ── 2. Provisionador de PIN del POS (superusuario, solo en el backend POS) ──
provisionador = cuenta_de_servicio("glamour-pos-provisioner", "Aprovisionamiento de PIN del POS (GLAMOUR)")
grupo_pos, creado = Group.objects.get_or_create(name="glamour-pos-provisioner", defaults={"is_superuser": True})
if not grupo_pos.is_superuser:
    grupo_pos.is_superuser = True
    grupo_pos.save()
provisionador.ak_groups.add(grupo_pos)
provisionador.save()
print("pos-provisioner es superusuario:", provisionador.is_superuser)
token_api("glamour-pos-provisioner-api", provisionador,
          "Emite las contrasenas de aplicacion del PIN del POS", "/tmp/glamour-token-pos.key")

# Comprobación: las aplicaciones que usan los backends existen.
faltan = [s for s in ("glamour-api", "glamour-pos", "pos-backend-svc") if not Application.objects.filter(slug=s).exists()]
if faltan:
    raise SystemExit(f"faltan aplicaciones: {faltan}")
print("OK cuentas de servicio listas")
