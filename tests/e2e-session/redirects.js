// Where does each session hop send you? Logging in through a direct link must
// bring you back to that link after Authentik; logging out, to the app you
// left from; and no link between apps may land on a nonexistent route.
//
// Usage (native stack up: store :3000, admin :3001, API, Authentik):
//   node redirects.js                    all scenarios
//   node redirects.js tienda_cambiar_clave
// Credentials: auth-poc/.poc-secrets.env (not printed).
const fs = require('fs');
const path = require('path');
const { chromium } = require('playwright-core');
const { completeLogin } = require('./authentik');

const secrets = Object.fromEntries(fs.readFileSync(path.resolve(__dirname, '../../../auth-poc/.poc-secrets.env'), 'utf8')
  .split('\n').filter((l) => l.includes('=') && !l.startsWith('#')).map((l) => [l.slice(0, l.indexOf('=')), l.slice(l.indexOf('=') + 1).trim()]));
const STORE = 'http://localhost:3000';
const ADMIN = 'http://localhost:3001';
const AUTHENTIK = 'http://localhost:9000';
const ADMINISTRATOR = { username: secrets.ADMIN_EMAIL || secrets.ADMIN_USERNAME, password: secrets.ADMIN_PASSWORD };
const CUSTOMER = { username: secrets.CLIENTE_EMAIL || secrets.CLIENTE_USERNAME, password: secrets.CLIENTE_PASSWORD };
const wait = (ms) => new Promise((r) => setTimeout(r, ms));

async function authenticate(page, { username, password }) {
  await page.waitForURL((u) => u.origin === AUTHENTIK, { timeout: 30000 });
  await completeLogin(page, username, password);
  await page.waitForURL((u) => u.origin !== AUTHENTIK, { timeout: 60000 });
}

// The panel asks whether to save the login when coming back from Authentik.
async function answerSaveSession(page) {
  const button = page.getByRole('button', { name: 'Solo esta vez' });
  if (await button.waitFor({ timeout: 8000 }).then(() => true).catch(() => false)) await button.click();
}

// Where the page ended up when it stopped redirecting (path + query if it is
// the same origin, full URL if not).
async function finalDestination(page, origin, ms = 4000) {
  let previous = '';
  let stable = 0;
  const deadline = Date.now() + 20000;
  while (Date.now() < deadline) {
    const current = page.url();
    const u = new URL(current);
    const inTransit = u.pathname.startsWith('/auth/callback') || u.searchParams.has('code');
    if (current === previous && !inTransit) {
      stable += 250;
      if (stable >= ms) break;
    } else {
      stable = 0;
      previous = current;
    }
    await wait(250);
  }
  const u = new URL(page.url());
  // From another origin, without the query: Authentik carries id_token_hint there.
  return u.origin === origin ? `${u.pathname}${u.search}` : `${u.origin}${u.pathname}`;
}

async function loginAdmin(nav, target = '/admin/login') {
  const ctx = await nav.newContext();
  const p = await ctx.newPage();
  await p.goto(`${ADMIN}${target}`, { waitUntil: 'domcontentloaded' });
  await p.waitForURL((u) => u.pathname === '/admin/login', { timeout: 20000 });
  await p.getByRole('button', { name: /iniciar|continuar|entrar|authentik/i }).first().click();
  await authenticate(p, ADMINISTRATOR);
  await answerSaveSession(p);
  return { ctx, p };
}

async function loginStore(nav, who = CUSTOMER, from = '/login') {
  const ctx = await nav.newContext();
  const p = await ctx.newPage();
  await p.goto(`${STORE}${from}`, { waitUntil: 'domcontentloaded' });
  await p.waitForURL((u) => u.pathname === '/login', { timeout: 20000 });
  await p.getByRole('button', { name: /iniciar|continuar|entrar|authentik/i }).first().click();
  await authenticate(p, who);
  return { ctx, p };
}

// Before hydrating, the click opens nothing: it retries until the menu shows up.
// After logging out, the "log in" button must reach the Authentik form
// and not log back in just with the IdP session.
async function asksForCredentials(p) {
  await p.waitForURL((u) => u.origin === AUTHENTIK || !u.pathname.includes('login'), { timeout: 30000 });
  const field = p.locator('form.pf-c-form input[name="uidField"]');
  return (await field.waitFor({ state: 'visible', timeout: 15000 }).then(() => true).catch(() => false))
    ? 'asks for credentials' : `logged in without asking for them (${new URL(p.url()).pathname})`;
}

async function openAccountMenu(p) {
  const menu = p.locator('a[href="/cuenta/dashboard"], a[href^="/login"]').first();
  for (let attempt = 0; attempt < 10; attempt++) {
    await p.locator('nav button:has(svg.lucide-user)').first().click();
    if (await menu.waitFor({ state: 'visible', timeout: 1000 }).then(() => true).catch(() => false)) return;
  }
  throw new Error('the account menu did not open');
}

const SCENARIOS = {
  // Without a session, a link to a panel page: after Authentik it must come back
  // to that page with its search, not to the Dashboard.
  async admin_enlace_directo(nav) {
    const target = '/admin/productos?q=samy';
    const { ctx, p } = await loginAdmin(nav, target);
    const actual = await finalDestination(p, ADMIN);
    await ctx.close();
    return { expected: target, actual };
  },

  // Logging out leaves you on the panel's login and also closes the Authentik one:
  // logging back in asks for the password.
  async admin_cerrar_sesion(nav) {
    const { ctx, p } = await loginAdmin(nav);
    await finalDestination(p, ADMIN, 1500);
    await p.getByRole('button', { name: 'Menú de usuario' }).click();
    await p.getByText('Cerrar sesión', { exact: true }).last().click();
    const target = await finalDestination(p, ADMIN);
    await p.getByRole('button', { name: /iniciar|continuar|entrar|authentik/i }).first().click();
    const actual = `${target} · ${await asksForCredentials(p)}`;
    await ctx.close();
    return { expected: '/admin/login · asks for credentials', actual };
  },

  // The point-of-sale link in the side menu: to the POS of this same environment.
  async admin_enlace_pos(nav) {
    const { ctx, p } = await loginAdmin(nav);
    await finalDestination(p, ADMIN, 1500);
    const href = await p.getByRole('link', { name: /Punto de Venta/ }).first().getAttribute('href');
    await ctx.close();
    return { expected: 'http://localhost:3002', actual: new URL(href, ADMIN).origin };
  },

  // Without a session, a link to an account page: after Authentik, back there.
  async tienda_enlace_directo(nav) {
    const target = '/cuenta/pedidos';
    const { ctx, p } = await loginStore(nav, CUSTOMER, target);
    const actual = await finalDestination(p, STORE);
    await ctx.close();
    return { expected: target, actual };
  },

  // The "log in" link in the menu, while on the cart: afterwards it goes back to the cart.
  async tienda_login_desde_carrito(nav) {
    const ctx = await nav.newContext();
    const p = await ctx.newPage();
    await p.goto(`${STORE}/carrito`, { waitUntil: 'domcontentloaded' });
    await openAccountMenu(p);
    await p.getByRole('link', { name: 'Iniciar Sesión', exact: true }).first().click();
    await p.waitForURL((u) => u.pathname === '/login', { timeout: 20000 });
    await p.getByRole('button', { name: /iniciar|continuar|entrar|authentik/i }).first().click();
    await authenticate(p, CUSTOMER);
    const actual = await finalDestination(p, STORE);
    await ctx.close();
    return { expected: '/carrito', actual };
  },

  // An administrator with a session in the store who opens /login: the store does not
  // have /admin; it used to send them there and they landed on "page not found".
  async tienda_personal_en_login(nav) {
    const { ctx, p } = await loginStore(nav, ADMINISTRATOR);
    await finalDestination(p, STORE, 1500);
    await p.goto(`${STORE}/login`, { waitUntil: 'domcontentloaded' });
    const actual = await finalDestination(p, STORE);
    await ctx.close();
    return { expected: '/cuenta/dashboard', actual };
  },

  // The administration link in the store menu: to the panel, not to the store's /admin.
  async tienda_enlace_administracion(nav) {
    const { ctx, p } = await loginStore(nav, ADMINISTRATOR);
    await finalDestination(p, STORE, 1500);
    await openAccountMenu(p);
    const href = await p.getByRole('link', { name: 'Administración' }).first().getAttribute('href');
    await ctx.close();
    return { expected: `${ADMIN}/admin`, actual: new URL(href, STORE).href.replace(/\/$/, '') };
  },

  // «Ir al portal de identidad» (change password) opens a page that exists.
  async tienda_cambiar_clave(nav) {
    const { ctx, p } = await loginStore(nav);
    await finalDestination(p, STORE, 1500);
    await p.goto(`${STORE}/cuenta/perfil`, { waitUntil: 'domcontentloaded' });
    await p.getByRole('button', { name: 'Contraseña', exact: true }).click();
    await p.getByRole('button', { name: 'Ir al portal de identidad' }).click();
    await p.waitForURL((u) => u.origin === AUTHENTIK, { timeout: 20000 });
    await p.waitForLoadState('domcontentloaded');
    const status = await p.evaluate(() => performance.getEntriesByType('navigation')[0]?.responseStatus);
    const actual = `${status} ${new URL(p.url()).pathname}`;
    await ctx.close();
    return { expected: '200 /if/user/', actual };
  },

  // Logging out in the store leaves you on its home page and closes the Authentik one.
  async tienda_cerrar_sesion(nav) {
    const { ctx, p } = await loginStore(nav);
    await finalDestination(p, STORE, 1500);
    await openAccountMenu(p);
    await p.getByRole('button', { name: /Cerrar Sesión/i }).first().click();
    await p.getByRole('button', { name: 'Cerrar sesión', exact: true }).click();
    const target = await finalDestination(p, STORE);
    await p.goto(`${STORE}/login`, { waitUntil: 'domcontentloaded' });
    await p.getByRole('button', { name: /iniciar|continuar|entrar|authentik/i }).first().click();
    const actual = `${target} · ${await asksForCredentials(p)}`;
    await ctx.close();
    return { expected: '/ · asks for credentials', actual };
  },
};

(async () => {
  const chosen = process.argv.slice(2).length ? process.argv.slice(2) : Object.keys(SCENARIOS);
  const nav = await chromium.launch({ executablePath: '/usr/sbin/google-chrome', headless: true, args: ['--no-sandbox'] });
  let reds = 0;
  for (const name of chosen) {
    const start = Date.now();
    try {
      const r = await SCENARIOS[name](nav);
      const ok = r.actual === r.expected;
      if (!ok) reds++;
      console.log(`${ok ? 'GREEN' : 'RED  '} ${name.padEnd(30)} expected=${r.expected} actual=${r.actual} ${((Date.now() - start) / 1000).toFixed(1)}s`);
    } catch (e) {
      reds++;
      console.log(`ERROR ${name.padEnd(30)} ${e.message.split('\n')[0]}`);
    }
  }
  await nav.close();
  process.exit(reds ? 1 : 0);
})();
