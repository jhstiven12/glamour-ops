# Prueba de sesión en navegador

Login real por Authentik (tienda y admin), renovación automática del token,
llamadas a la API con el token original ya vencido, logout con revocación y
reportes de CSP. Usa el Chrome del sistema (`/usr/sbin/google-chrome`) en
headless; las credenciales salen de `auth-poc/.poc-secrets.env`.

```bash
cd ops/tests/e2e-sesion && npm install
node sesion.js tienda
node sesion.js admin
```

Para ver la renovación sin esperar 10 min, bajar temporalmente la vida del
access token en Authentik y restaurarla después:

```bash
docker exec authpoc-server ak shell -c "from authentik.providers.oauth2.models import OAuth2Provider as P
for n in ['glamour-store','glamour-admin-panel']:
    p=P.objects.get(name=n); p.access_token_validity='minutes=2'; p.save()"
# … correr la prueba … y volver a minutes=10
```

Qué debe salir: `renovación automática: sí`, `sesión viva` con 0 401,
`revocaciones en Authentik=2` al cerrar sesión, 0 errores y 0 reportes CSP.

## Caídas de sesión del admin (`caidas.js`)

Cada escenario entra de cero y comprueba si la sesión sobrevive a un evento
real: recargar, reabrir el navegador con la sesión guardada, otra pestaña, un
502 o un corte de red en `/auth/me`, la red caída justo al renovar (también en
la renovación automática), dos pestañas renovando a la vez y el aviso de
«guardar el inicio de sesión». De control, un refresh revocado debe cerrarla.

```bash
cd ops/tests/e2e-sesion && npm install
node caidas.js                       # ~3 min, 12 escenarios
node caidas.js dos_pestanas_renuevan # uno solo
```

Todo debe salir en VERDE. El de dos pestañas informa cuántos canjes del refresh
hubo: debe ser 1 (con 2, Authentik rechaza el segundo con invalid_grant).

## Caídas de sesión de la tienda (`caidas-tienda.js`)

Lo mismo para el cliente de la tienda (:3000), con sus escenarios propios:
reabrir el navegador u otra pestaña con el token vencido, volver de la
suspensión, la red caída al renovar, un 401 de la API (no debe pasar por
/login), dos pestañas renovando, cerrar sesión en una pestaña (se cierran
todas) y una sesión guardada por la versión anterior en sessionStorage.

```bash
node caidas-tienda.js                # ~3 min, 10 escenarios
```

