// ¿Puede el gestor de contraseñas (Google, Apple, el del navegador) guardar y
// rellenar el login de Authentik? El aviso de «guardar contraseña» no aparece
// en un navegador automatizado, así que se comprueba lo que esos gestores
// necesitan: correo y contraseña en el mismo <form>, fuera de shadow DOM y con
// su autocomplete; y que el correo quede recordado al volver tras cerrar sesión.
//
// Uso (stack nativo arriba: admin :3001, Authentik :9000):
//   node credenciales.js
// Credenciales: auth-poc/.poc-secrets.env (no se imprimen).
const fs = require('fs');
const path = require('path');
const { chromium } = require('playwright-core');

const secretos = Object.fromEntries(fs.readFileSync(path.resolve(__dirname, '../../../auth-poc/.poc-secrets.env'), 'utf8')
  .split('\n').filter((l) => l.includes('=') && !l.startsWith('#')).map((l) => [l.slice(0, l.indexOf('=')), l.slice(l.indexOf('=') + 1).trim()]));
const ADMIN = 'http://localhost:3001';
const AUTHENTIK = 'http://localhost:9000';
const USUARIO = secretos.ADMIN_EMAIL || secretos.ADMIN_USERNAME;
const CLAVE = secretos.ADMIN_PASSWORD;

async function irAlLogin(p) {
  // Tras cerrar sesión ya se está en /admin/login: volver a pedirla aborta.
  if (new URL(p.url()).pathname !== '/admin/login') await p.goto(`${ADMIN}/admin/login`, { waitUntil: 'domcontentloaded' });
  await p.getByRole('button', { name: /iniciar|continuar|entrar|authentik/i }).first().click();
  await p.waitForURL((u) => u.origin === AUTHENTIK, { timeout: 30000 });
  await p.locator('form.pf-c-form input[name="uidField"], form.pf-c-form input[name="password"]').first().waitFor({ timeout: 30000 });
}

// Lo que ve un gestor de contraseñas: el DOM real, sin entrar a shadow roots.
// Se lee por CDP porque en modo compatibilidad Authentik carga ShadyDOM, que
// parchea document.querySelector y esconde justo los campos que importan.
// Cuenta el campo que la persona escribe (uidField), no el formulario auxiliar
// oculto que Authentik deja para los gestores.
async function formularioVisible(p) {
  const cdp = await p.context().newCDPSession(p);
  const { root } = await cdp.send('DOM.getDocument', { depth: -1, pierce: false });
  let usuario = null;
  let clave = null;
  const recorrer = (nodo, form) => {
    const attrs = Object.fromEntries((nodo.attributes || []).reduce((acc, v, i, a) => (i % 2 ? acc : [...acc, [v, a[i + 1]]]), []));
    const enForm = nodo.nodeName === 'FORM' ? nodo.nodeId : form;
    if (nodo.nodeName === 'INPUT' && attrs.name === 'uidField') usuario = { form: enForm };
    if (nodo.nodeName === 'INPUT' && attrs.type === 'password' && attrs.name === 'password') clave = { form: enForm, autocomplete: attrs.autocomplete || null };
    (nodo.children || []).forEach((h) => recorrer(h, enForm));
  };
  recorrer(root, null);
  await cdp.detach();
  return {
    usuario: !!usuario,
    clave: !!clave,
    autocompleteClave: clave?.autocomplete || null,
    mismoForm: !!(usuario && clave && usuario.form && usuario.form === clave.form),
  };
}

async function entrar(p, { recordar }) {
  const uid = p.locator('form.pf-c-form input[name="uidField"]');
  if (await uid.isVisible().catch(() => false)) await uid.fill(USUARIO);
  if (recordar) {
    const casilla = p.locator('form.pf-c-form').getByLabel(/recordar|remember/i).first();
    if (await casilla.count()) await casilla.check().catch(() => casilla.click());
  }
  const clave = p.locator('form.pf-c-form input[name="password"]');
  if (!(await clave.isVisible().catch(() => false))) {
    await p.locator('form.pf-c-form button[type="submit"]').first().click();
    await clave.waitFor({ state: 'visible', timeout: 30000 });
  }
  await clave.fill(CLAVE);
  await clave.press('Enter');
  await p.waitForURL((u) => u.origin === ADMIN && !/callback|login/.test(u.pathname), { timeout: 60000 });
  const guardar = p.getByRole('button', { name: 'Solo esta vez' });
  if (await guardar.waitFor({ timeout: 8000 }).then(() => true).catch(() => false)) await guardar.click();
}

const ESCENARIOS = {
  // Correo y contraseña en un solo <form> que el gestor puede leer.
  async formulario_para_el_gestor(nav) {
    const ctx = await nav.newContext();
    const p = await ctx.newPage();
    await irAlLogin(p);
    const f = await formularioVisible(p);
    await ctx.close();
    const real = `usuario=${f.usuario} clave=${f.clave} mismoForm=${f.mismoForm} autocomplete=${f.autocompleteClave}`;
    return { esperado: 'usuario=true clave=true mismoForm=true autocomplete=current-password', real };
  },

  // Tras entrar con «recordarme» y cerrar sesión, el login ya trae el correo.
  async recuerda_el_correo(nav) {
    const ctx = await nav.newContext();
    const p = await ctx.newPage();
    await irAlLogin(p);
    await entrar(p, { recordar: true });
    await p.getByRole('button', { name: 'Menú de usuario' }).click();
    await p.getByText('Cerrar sesión', { exact: true }).last().click();
    await p.waitForURL((u) => u.origin === ADMIN && u.pathname === '/admin/login', { timeout: 60000 });
    await irAlLogin(p);
    // Por el localizador de Playwright: ShadyDOM esconde el campo a document.querySelector.
    const valor = await p.locator('form.pf-c-form input[name="uidField"]').inputValue({ timeout: 5000 }).catch(() => '');
    const recordado = valor === USUARIO || await p.getByText(USUARIO).first().isVisible().catch(() => false);
    await ctx.close();
    return { esperado: 'correo recordado', real: recordado ? 'correo recordado' : 'pide el correo de nuevo' };
  },
};

(async () => {
  const elegidos = process.argv.slice(2).length ? process.argv.slice(2) : Object.keys(ESCENARIOS);
  const nav = await chromium.launch({ executablePath: '/usr/sbin/google-chrome', headless: true, args: ['--no-sandbox'] });
  let rojos = 0;
  for (const nombre of elegidos) {
    const inicio = Date.now();
    try {
      const r = await ESCENARIOS[nombre](nav);
      const ok = r.real === r.esperado;
      if (!ok) rojos++;
      console.log(`${ok ? 'VERDE' : 'ROJO '} ${nombre.padEnd(28)} esperado=${r.esperado} real=${r.real} ${((Date.now() - inicio) / 1000).toFixed(1)}s`);
    } catch (e) {
      rojos++;
      console.log(`ERROR ${nombre.padEnd(28)} ${e.message.split('\n')[0]}`);
    }
  }
  await nav.close();
  process.exit(rojos ? 1 : 0);
})();
