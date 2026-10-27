// ¿A dónde te manda cada salto de sesión? Entrar por un enlace directo debe
// devolverte a ese enlace tras Authentik; cerrar sesión, a la app de donde
// saliste; y ningún enlace entre apps debe caer en una ruta inexistente.
//
// Uso (stack nativo arriba: tienda :3000, admin :3001, API, Authentik):
//   node redirecciones.js                    todos los escenarios
//   node redirecciones.js tienda_cambiar_clave
// Credenciales: auth-poc/.poc-secrets.env (no se imprimen).
const fs = require('fs');
const path = require('path');
const { chromium } = require('playwright-core');

const secretos = Object.fromEntries(fs.readFileSync(path.resolve(__dirname, '../../../auth-poc/.poc-secrets.env'), 'utf8')
  .split('\n').filter((l) => l.includes('=') && !l.startsWith('#')).map((l) => [l.slice(0, l.indexOf('=')), l.slice(l.indexOf('=') + 1).trim()]));
const TIENDA = 'http://localhost:3000';
const ADMIN = 'http://localhost:3001';
const AUTHENTIK = 'http://localhost:9000';
const ADMINISTRADOR = { usuario: secretos.ADMIN_EMAIL || secretos.ADMIN_USERNAME, clave: secretos.ADMIN_PASSWORD };
const CLIENTE = { usuario: secretos.CLIENTE_EMAIL || secretos.CLIENTE_USERNAME, clave: secretos.CLIENTE_PASSWORD };
const esperar = (ms) => new Promise((r) => setTimeout(r, ms));

async function autenticar(pagina, { usuario, clave }) {
  await pagina.waitForURL((u) => u.origin === AUTHENTIK, { timeout: 30000 });
  await pagina.locator('input[name="uidField"]').fill(usuario);
  await pagina.locator('button[type="submit"]').first().click();
  const campo = pagina.locator('ak-stage-password input[name="password"]');
  await campo.waitFor({ state: 'visible', timeout: 30000 });
  await campo.fill(clave);
  await campo.press('Enter');
  await pagina.waitForURL((u) => u.origin !== AUTHENTIK, { timeout: 60000 });
}

// El panel pregunta si guardar el inicio de sesión al volver de Authentik.
async function responderGuardarSesion(pagina) {
  const boton = pagina.getByRole('button', { name: 'Solo esta vez' });
  if (await boton.waitFor({ timeout: 8000 }).then(() => true).catch(() => false)) await boton.click();
}

// Dónde quedó la página cuando dejó de redirigir (ruta + consulta si es del
// mismo origen, URL completa si no).
async function destinoFinal(pagina, origen, ms = 4000) {
  let anterior = '';
  let estable = 0;
  const limite = Date.now() + 20000;
  while (Date.now() < limite) {
    const actual = pagina.url();
    const u = new URL(actual);
    const enTransito = u.pathname.startsWith('/auth/callback') || u.searchParams.has('code');
    if (actual === anterior && !enTransito) {
      estable += 250;
      if (estable >= ms) break;
    } else {
      estable = 0;
      anterior = actual;
    }
    await esperar(250);
  }
  const u = new URL(pagina.url());
  // De otro origen, sin la consulta: Authentik lleva ahí id_token_hint.
  return u.origin === origen ? `${u.pathname}${u.search}` : `${u.origin}${u.pathname}`;
}

async function entrarAdmin(nav, destino = '/admin/login') {
  const ctx = await nav.newContext();
  const p = await ctx.newPage();
  await p.goto(`${ADMIN}${destino}`, { waitUntil: 'domcontentloaded' });
  await p.waitForURL((u) => u.pathname === '/admin/login', { timeout: 20000 });
  await p.getByRole('button', { name: /iniciar|continuar|entrar|authentik/i }).first().click();
  await autenticar(p, ADMINISTRADOR);
  await responderGuardarSesion(p);
  return { ctx, p };
}

async function entrarTienda(nav, quien = CLIENTE, desde = '/login') {
  const ctx = await nav.newContext();
  const p = await ctx.newPage();
  await p.goto(`${TIENDA}${desde}`, { waitUntil: 'domcontentloaded' });
  await p.waitForURL((u) => u.pathname === '/login', { timeout: 20000 });
  await p.getByRole('button', { name: /iniciar|continuar|entrar|authentik/i }).first().click();
  await autenticar(p, quien);
  return { ctx, p };
}

// Antes de hidratar, el clic no abre nada: se reintenta hasta ver el menú.
// Tras cerrar sesión, «Iniciar sesión» debe llegar al formulario de Authentik
// y no volver a entrar solo con la sesión del IdP.
async function pideCredenciales(p) {
  await p.waitForURL((u) => u.origin === AUTHENTIK || !u.pathname.includes('login'), { timeout: 30000 });
  const campo = p.locator('input[name="uidField"]');
  return (await campo.waitFor({ state: 'visible', timeout: 15000 }).then(() => true).catch(() => false))
    ? 'pide credenciales' : `entró sin pedirlas (${new URL(p.url()).pathname})`;
}

async function abrirMenuCuenta(p) {
  const menu = p.locator('a[href="/cuenta/dashboard"], a[href^="/login"]').first();
  for (let intento = 0; intento < 10; intento++) {
    await p.locator('nav button:has(svg.lucide-user)').first().click();
    if (await menu.waitFor({ state: 'visible', timeout: 1000 }).then(() => true).catch(() => false)) return;
  }
  throw new Error('el menú de la cuenta no se abrió');
}

const ESCENARIOS = {
  // Sin sesión, un enlace a una página del panel: tras Authentik debe volver
  // a esa página con su búsqueda, no al Dashboard.
  async admin_enlace_directo(nav) {
    const destino = '/admin/productos?q=samy';
    const { ctx, p } = await entrarAdmin(nav, destino);
    const real = await destinoFinal(p, ADMIN);
    await ctx.close();
    return { esperado: destino, real };
  },

  // Cerrar sesión deja en el login del panel y cierra también la de Authentik:
  // volver a entrar pide la contraseña.
  async admin_cerrar_sesion(nav) {
    const { ctx, p } = await entrarAdmin(nav);
    await destinoFinal(p, ADMIN, 1500);
    await p.getByRole('button', { name: 'Menú de usuario' }).click();
    await p.getByText('Cerrar sesión', { exact: true }).last().click();
    const destino = await destinoFinal(p, ADMIN);
    await p.getByRole('button', { name: /iniciar|continuar|entrar|authentik/i }).first().click();
    const real = `${destino} · ${await pideCredenciales(p)}`;
    await ctx.close();
    return { esperado: '/admin/login · pide credenciales', real };
  },

  // «Punto de Venta» del menú lateral: al POS de este mismo entorno.
  async admin_enlace_pos(nav) {
    const { ctx, p } = await entrarAdmin(nav);
    await destinoFinal(p, ADMIN, 1500);
    const href = await p.getByRole('link', { name: /Punto de Venta/ }).first().getAttribute('href');
    await ctx.close();
    return { esperado: 'http://localhost:3002', real: new URL(href, ADMIN).origin };
  },

  // Sin sesión, un enlace a una página de la cuenta: tras Authentik, de vuelta ahí.
  async tienda_enlace_directo(nav) {
    const destino = '/cuenta/pedidos';
    const { ctx, p } = await entrarTienda(nav, CLIENTE, destino);
    const real = await destinoFinal(p, TIENDA);
    await ctx.close();
    return { esperado: destino, real };
  },

  // «Iniciar sesión» del menú, estando en el carrito: después se vuelve al carrito.
  async tienda_login_desde_carrito(nav) {
    const ctx = await nav.newContext();
    const p = await ctx.newPage();
    await p.goto(`${TIENDA}/carrito`, { waitUntil: 'domcontentloaded' });
    await abrirMenuCuenta(p);
    await p.getByRole('link', { name: 'Iniciar Sesión', exact: true }).first().click();
    await p.waitForURL((u) => u.pathname === '/login', { timeout: 20000 });
    await p.getByRole('button', { name: /iniciar|continuar|entrar|authentik/i }).first().click();
    await autenticar(p, CLIENTE);
    const real = await destinoFinal(p, TIENDA);
    await ctx.close();
    return { esperado: '/carrito', real };
  },

  // Un administrador con sesión en la tienda que abre /login: la tienda no
  // tiene /admin; antes lo mandaba allí y caía en «página no encontrada».
  async tienda_personal_en_login(nav) {
    const { ctx, p } = await entrarTienda(nav, ADMINISTRADOR);
    await destinoFinal(p, TIENDA, 1500);
    await p.goto(`${TIENDA}/login`, { waitUntil: 'domcontentloaded' });
    const real = await destinoFinal(p, TIENDA);
    await ctx.close();
    return { esperado: '/cuenta/dashboard', real };
  },

  // «Administración» del menú de la tienda: al panel, no a /admin de la tienda.
  async tienda_enlace_administracion(nav) {
    const { ctx, p } = await entrarTienda(nav, ADMINISTRADOR);
    await destinoFinal(p, TIENDA, 1500);
    await abrirMenuCuenta(p);
    const href = await p.getByRole('link', { name: 'Administración' }).first().getAttribute('href');
    await ctx.close();
    return { esperado: `${ADMIN}/admin`, real: new URL(href, TIENDA).href.replace(/\/$/, '') };
  },

  // «Ir al portal de identidad» (cambiar contraseña) abre una página que existe.
  async tienda_cambiar_clave(nav) {
    const { ctx, p } = await entrarTienda(nav);
    await destinoFinal(p, TIENDA, 1500);
    await p.goto(`${TIENDA}/cuenta/perfil`, { waitUntil: 'domcontentloaded' });
    await p.getByRole('button', { name: 'Contraseña', exact: true }).click();
    await p.getByRole('button', { name: 'Ir al portal de identidad' }).click();
    await p.waitForURL((u) => u.origin === AUTHENTIK, { timeout: 20000 });
    await p.waitForLoadState('domcontentloaded');
    const estado = await p.evaluate(() => performance.getEntriesByType('navigation')[0]?.responseStatus);
    const real = `${estado} ${new URL(p.url()).pathname}`;
    await ctx.close();
    return { esperado: '200 /if/user/', real };
  },

  // Cerrar sesión en la tienda deja en su inicio y cierra la de Authentik.
  async tienda_cerrar_sesion(nav) {
    const { ctx, p } = await entrarTienda(nav);
    await destinoFinal(p, TIENDA, 1500);
    await abrirMenuCuenta(p);
    await p.getByRole('button', { name: /Cerrar Sesión/i }).first().click();
    await p.getByRole('button', { name: 'Cerrar sesión', exact: true }).click();
    const destino = await destinoFinal(p, TIENDA);
    await p.goto(`${TIENDA}/login`, { waitUntil: 'domcontentloaded' });
    await p.getByRole('button', { name: /iniciar|continuar|entrar|authentik/i }).first().click();
    const real = `${destino} · ${await pideCredenciales(p)}`;
    await ctx.close();
    return { esperado: '/ · pide credenciales', real };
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
      console.log(`${ok ? 'VERDE' : 'ROJO '} ${nombre.padEnd(30)} esperado=${r.esperado} real=${r.real} ${((Date.now() - inicio) / 1000).toFixed(1)}s`);
    } catch (e) {
      rojos++;
      console.log(`ERROR ${nombre.padEnd(30)} ${e.message.split('\n')[0]}`);
    }
  }
  await nav.close();
  process.exit(rojos ? 1 : 0);
})();
