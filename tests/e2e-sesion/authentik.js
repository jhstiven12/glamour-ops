// Completar el formulario de login de Authentik, ya en su página.
//
// Desde 2026-10-27 el correo y la contraseña van en la misma pantalla (la
// identificación tiene password_stage) para que los gestores de contraseñas
// los guarden juntos; antes eran dos pasos. Esto sirve para los dos casos y
// para cuando «Recuérdame» ya trae el correo escrito. Se apunta al formulario
// real (form.pf-c-form): Authentik deja otro, oculto, para los gestores.
async function completarLogin(pagina, usuario, clave) {
  const correo = pagina.locator('form.pf-c-form input[name="uidField"]');
  const campoClave = pagina.locator('form.pf-c-form input[name="password"]');
  await correo.or(campoClave).first().waitFor({ state: 'visible', timeout: 30000 });
  if (await correo.isVisible().catch(() => false)) await correo.fill(usuario);
  if (!(await campoClave.isVisible().catch(() => false))) {
    await pagina.locator('form.pf-c-form button[type="submit"]').first().click();
    await campoClave.waitFor({ state: 'visible', timeout: 30000 });
  }
  await campoClave.fill(clave);
  await campoClave.press('Enter');
}

module.exports = { completarLogin };
