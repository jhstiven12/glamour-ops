# Prueba de sesión en navegador

Login real por Authentik (tienda y admin), renovación automática del token,
llamadas a la API con el token original ya vencido, logout con revocación y
reportes de CSP. Usa el Chrome del sistema (`/usr/sbin/google-chrome`) en
headless; las credenciales salen de `auth-poc/.poc-secrets.env`.

```bash
cd ops/tests/e2e-session && npm install
node session.js tienda
node session.js admin
```

Para ver la renovación sin esperar 10 min, bajar temporalmente la vida del
access token en Authentik y restaurarla después:

```bash
docker exec authpoc-server ak shell -c "from authentik.providers.oauth2.models import OAuth2Provider as P
for n in ['glamour-store','glamour-admin-panel']:
    p=P.objects.get(name=n); p.access_token_validity='minutes=2'; p.save()"
# … correr la prueba … y volver a minutes=10
```

Qué debe salir: `automatic renewal: yes`, `session alive` con 0 401,
`revocations in Authentik=2` al cerrar sesión, 0 errores y 0 reportes CSP.

## Caídas de sesión del admin (`resilience.js`)

Cada escenario entra de cero y comprueba si la sesión sobrevive a un evento
real: recargar, reabrir el navegador con la sesión guardada, otra pestaña, un
502 o un corte de red en `/auth/me`, la red caída justo al renovar (también en
la renovación automática), dos pestañas renovando a la vez y el aviso de
«guardar el inicio de sesión». De control, un refresh revocado debe cerrarla.

```bash
cd ops/tests/e2e-session && npm install
node resilience.js                   # ~3 min, 12 escenarios
node resilience.js dos_pestanas_renuevan # uno solo
```

Todo debe salir en GREEN. El de dos pestañas informa cuántos canjes del refresh
hubo: debe ser 1 (con 2, Authentik rechaza el segundo con invalid_grant).

## Caídas de sesión de la tienda (`resilience-store.js`)

Lo mismo para el cliente de la tienda (:3000), con sus escenarios propios:
reabrir el navegador u otra pestaña con el token vencido, volver de la
suspensión, la red caída al renovar, un 401 de la API (no debe pasar por
/login), dos pestañas renovando, cerrar sesión en una pestaña (se cierran
todas) y una sesión guardada por la versión anterior en sessionStorage.

```bash
node resilience-store.js             # ~3 min, 10 escenarios
```


## Redirecciones de sesión (`redirects.js`)

Comprueba a dónde manda cada salto de sesión, con login real por Authentik:

- un enlace directo sin sesión vuelve a esa página tras entrar, tanto en el admin (`/admin/productos?q=…`) como en la tienda (`/cuenta/pedidos`, o el carrito desde «Iniciar sesión»);
- cerrar sesión deja en el login del panel o en el inicio de la tienda, y volver a entrar **pide la contraseña**;
- el enlace «Punto de Venta» del admin y «Administración» de la tienda llevan a la otra app y no a una ruta inexistente;
- «Ir al portal de identidad» (cambiar contraseña) abre una página que existe.

```bash
node redirects.js                           # los 9 escenarios (~1,5 min)
node redirects.js tienda_cerrar_sesion      # uno
```

El cierre de sesión depende de los flujos `glamour-cierre-admin` y
`glamour-cierre-tienda` de Authentik. Authentik 2025.10 ignora
`post_logout_redirect_uri`, así que esos flujos cierran su sesión y redirigen.
Los crean `auth-poc/bootstrap.py` (desarrollo) y
`ops/produccion/authentik/configurar_authentik.py` (paso 9 de `instalar.sh`).

## Nada horneado apunta a localhost (`../no-localhost.sh`)

Construye admin, POS y tienda con los args del compose de producción y sin
los `.env` locales, y lista toda URL a `localhost` o `127.0.0.1` que quede en
lo que descarga el navegador. Se exceptúa el agente de impresión, que sí corre
en el equipo de la caja. Desde la raíz de GLAMOUR:

```bash
ops/tests/no-localhost.sh              # ~3 min; sale 1 si algo apunta a localhost
```

## Gestores de contraseñas (`credentials.js`)

Google, Apple y el gestor del navegador no guardaban ni rellenaban el login: el formulario de Authentik vivía en shadow DOM, que los gestores del celular no ven, y el correo y la contraseña iban en dos pantallas. Ahora:

- los flujos de Authentik tienen el **modo compatibilidad**: sin shadow DOM, porque se carga ShadyDOM;
- la identificación lleva la contraseña en la misma pantalla y **«Recuérdame en este dispositivo»**.

```bash
node credentials.js      # ~10 s
```

Comprueba lo que esos gestores necesitan, leyendo el DOM real por CDP:

- correo (`uidField`) y contraseña en el mismo `<form>`, fuera de shadow DOM y con `autocomplete="current-password"`;
- tras entrar con «Recuérdame» y cerrar sesión, el login ya trae el correo.

El aviso de «guardar contraseña» no sale en un navegador automatizado: eso se confirma en un teléfono.

**GOTCHA:** con ShadyDOM, `document.querySelector` no encuentra los campos. ShadyDOM lo parchea para esconder los «shadow roots» emulados. Hay que usar CDP o los localizadores de Playwright.

`authentik.js` (`completeLogin`) completa el login para todas estas pruebas, en uno o dos pasos.

## Cargues masivos (`bulk-imports.js`)

Login real y los dos cargues hasta la **vista previa**, sin importar ni
legalizar: productos (nuevo / actualiza / error, destino obligatorio del stock
inicial, stock de un existente que no se aplica) y Entradas de Mercancía
(operación obligatoria, «queda en» por fila). Al final compara los conteos de
Mongo: no debe cambiar ningún documento.

```bash
node bulk-imports.js # debe terminar en GREEN
```
