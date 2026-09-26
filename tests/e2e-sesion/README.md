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
