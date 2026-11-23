# Browser session test

Real login through Authentik (store and admin), automatic token renewal,
API calls with the original token already expired, logout with revocation and
CSP reports. It uses the system Chrome (`/usr/sbin/google-chrome`) in
headless mode; the credentials come from `auth-poc/.poc-secrets.env`.

```bash
cd ops/tests/e2e-session && npm install
node session.js tienda
node session.js admin
```

To see the renewal without waiting 10 min, temporarily lower the
access token lifetime in Authentik and restore it afterwards:

```bash
docker exec authpoc-server ak shell -c "from authentik.providers.oauth2.models import OAuth2Provider as P
for n in ['glamour-store','glamour-admin-panel']:
    p=P.objects.get(name=n); p.access_token_validity='minutes=2'; p.save()"
# … correr la prueba … y volver a minutes=10
```

What should come out: `automatic renewal: yes`, `session alive` with 0 401s,
`revocations in Authentik=2` on logout, 0 errors and 0 CSP reports.

## Admin session failures (`resilience.js`)

Each scenario logs in from scratch and checks whether the session survives a real
event: reloading, reopening the browser with the saved session, another tab, a
502 or a network cut on `/auth/me`, the network going down right while renewing (also during
the automatic renewal), two tabs renewing at the same time and the
«guardar el inicio de sesión» (save the login) prompt. As a control, a revoked refresh must close it.

```bash
cd ops/tests/e2e-session && npm install
node resilience.js                   # ~3 min, 12 escenarios
node resilience.js dos_pestanas_renuevan # uno solo
```

Everything must come out GREEN. The two-tab one reports how many refresh exchanges
there were: it must be 1 (with 2, Authentik rejects the second one with invalid_grant).

## Store session failures (`resilience-store.js`)

The same for the store customer (:3000), with its own scenarios:
reopening the browser or another tab with the expired token, coming back from
suspend, the network down while renewing, a 401 from the API (it must not go through
/login), two tabs renewing, logging out in one tab (all of them
close) and a session saved by the previous version in sessionStorage.

```bash
node resilience-store.js             # ~3 min, 10 escenarios
```


## Session redirects (`redirects.js`)

Checks where each session hop sends you, with a real login through Authentik:

- a direct link without a session comes back to that page after logging in, both in the admin (`/admin/productos?q=…`) and in the store (`/cuenta/pedidos`, or the cart from «Iniciar sesión»);
- logging out leaves you on the panel login or on the store home, and logging back in **asks for the password**;
- the admin's «Punto de Venta» link and the store's «Administración» link lead to the other app and not to a nonexistent route;
- «Ir al portal de identidad» (change password) opens a page that exists.

```bash
node redirects.js                           # los 9 escenarios (~1,5 min)
node redirects.js tienda_cerrar_sesion      # uno
```

Logout depends on the Authentik flows `glamour-cierre-admin` and
`glamour-cierre-tienda`. Authentik 2025.10 ignores
`post_logout_redirect_uri`, so those flows close their session and redirect.
They are created by `auth-poc/bootstrap.py` (development) and
`ops/produccion/authentik/configure_authentik.py` (step 9 of `install.sh`).

## Nothing baked in points to localhost (`../no-localhost.sh`)

Builds admin, POS and store with the production compose args and without
the local `.env` files, and lists every URL to `localhost` or `127.0.0.1` left in
what the browser downloads. The print agent is exempt, since it does run
on the register's computer. From the GLAMOUR root:

```bash
ops/tests/no-localhost.sh              # ~3 min; sale 1 si algo apunta a localhost
```

## Password managers (`credentials.js`)

Google, Apple and the browser's manager neither saved nor filled in the login: the Authentik form lived in shadow DOM, which phone managers cannot see, and the e-mail and the password were on two screens. Now:

- the Authentik flows have **compatibility mode**: no shadow DOM, because ShadyDOM is loaded;
- the identification stage carries the password on the same screen and **«Recuérdame en este dispositivo»** (remember me on this device).

```bash
node credentials.js      # ~10 s
```

It checks what those managers need, reading the real DOM via CDP:

- e-mail (`uidField`) and password in the same `<form>`, outside shadow DOM and with `autocomplete="current-password"`;
- after logging in with remember-me checked and logging out, the login already has the e-mail filled in.

The browser's "save password" prompt does not show up in an automated browser: that is confirmed on a phone.

**GOTCHA:** with ShadyDOM, `document.querySelector` does not find the fields. ShadyDOM patches it to hide the emulated "shadow roots". You have to use CDP or Playwright locators.

`authentik.js` (`completeLogin`) completes the login for all these tests, in one or two steps.

## Bulk imports (`bulk-imports.js`)

Real login and both imports up to the **preview**, without importing or
posting: products (new / updates / error, mandatory target of the opening
stock, stock of an existing product that is not applied) and «Entradas de Mercancía» (goods receipts)
(mandatory operation, «queda en» (ends up at) per row). At the end it compares the
Mongo counts: no document must change.

```bash
node bulk-imports.js # debe terminar en GREEN
```
