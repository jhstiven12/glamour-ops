"""Crea en Authentik la cuenta de servicio que emite los PIN del POS.

POR QUÉ EXISTE
--------------
El PIN que el cajero teclea en la caja no es una credencial de Authentik: el
backend lo traduce a una "contraseña de aplicación" (App password Token) del
cajero y la canjea por un JWT con grant_type=password.

Authentik solo deja crear un token A NOMBRE DE OTRO USUARIO si quien llama es
superusuario — `authentik/core/api/tokens.py::TokenViewSet.perform_create`
reasigna el token a `request.user` para cualquier otra cuenta, sin avisar. No
hay permiso RBAC que lo habilite. Por eso el aprovisionamiento de PINes usa una
cuenta de servicio propia y separada de `glamour-consulta-identidades` (que se
queda solo con add_user/view_user), y su token vive únicamente en el backend
POS, en AUTHENTIK_TOKEN_POS.

CÓMO SE EJECUTA (dev, Authentik en Docker)
------------------------------------------
    docker cp ops/scripts/authentik-pos-provisioner.py authpoc-server:/tmp/p.py
    docker exec authpoc-server ak shell -c "exec(open('/tmp/p.py').read())"
    docker exec authpoc-server cat /tmp/pos-provisioner.key   # → el token

Luego, en glamour-go/.env:

    AUTHENTIK_TOKEN_POS=<el token impreso>

y se reinicia glamour-pos. Sin esa variable el backend usa AUTHENTIK_TOKEN, que
no es superusuario: guardar un PIN falla con un mensaje explícito en vez de
dejar un PIN que nunca serviría.

En producción el equivalente por UI es: Directory → Users → Create service
account `glamour-pos-provisioner`, agregarlo a un grupo con "Is superuser",
crear un token de intent API no expirante y copiarlo a AUTHENTIK_TOKEN_POS.
"""

from authentik.core.models import Group, Token, TokenIntents, User, UserTypes

USUARIO = "glamour-pos-provisioner"
GRUPO = "glamour-pos-provisioner"
IDENTIFICADOR_TOKEN = "glamour-pos-provisioner-api"
RUTA_CLAVE = "/tmp/pos-provisioner.key"

cuenta = User.objects.filter(username=USUARIO).first()
if cuenta is None:
    cuenta = User.objects.create(
        username=USUARIO,
        name="Aprovisionamiento de PIN del POS (GLAMOUR)",
        path="users/glamour",
        type=UserTypes.INTERNAL_SERVICE_ACCOUNT,
        attributes={"goauthentik.io/user/service-account": True},
    )
    print("cuenta de servicio creada")
else:
    print("cuenta de servicio ya existía")

grupo, creado = Group.objects.get_or_create(name=GRUPO, defaults={"is_superuser": True})
if not grupo.is_superuser:
    grupo.is_superuser = True
    grupo.save()
cuenta.ak_groups.add(grupo)
cuenta.save()
print(f"grupo superusuario {'creado' if creado else 'reutilizado'}: {grupo.name}")

token = Token.objects.filter(identifier=IDENTIFICADOR_TOKEN).first()
if token is None:
    token = Token.objects.create(
        identifier=IDENTIFICADOR_TOKEN,
        user=cuenta,
        intent=TokenIntents.INTENT_API,
        description="Emite las contrasenas de aplicacion del PIN del POS",
        expiring=False,
    )
    print("token de API creado")
else:
    token.user = cuenta
    token.expiring = False
    token.save()
    print("token de API reutilizado")

print("es superusuario:", cuenta.is_superuser)
with open(RUTA_CLAVE, "w", encoding="utf-8") as destino:
    destino.write(token.key)
print(f"clave escrita en {RUTA_CLAVE} (leerla con: docker exec <contenedor> cat {RUTA_CLAVE})")
