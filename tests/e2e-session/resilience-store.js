// Does the customer's session in the store survive what happens in real life?
// Reopening the browser or opening another tab after the token expired,
// coming back from sleep, the network down when renewing, a 401 from the API, two
// tabs renewing at once, logging out in one tab (all of them must
// close) and the session saved by the previous version. As a control, a revoked
// refresh must close it. Each scenario logs in from scratch through Authentik.
//
// Usage (native stack up: store :3000, API, Authentik):
//   node resilience-store.js                    all scenarios
//   node resilience-store.js dos_pestanas_renuevan
// Credentials: auth-poc/.poc-secrets.env (not printed).
const fs = require('fs');
const path = require('path');
const { chromium } = require('playwright-core');
const { completeLogin } = require('./authentik');

const secrets = Object.fromEntries(fs.readFileSync(path.resolve(__dirname, '../../../auth-poc/.poc-secrets.env'), 'utf8')
  .split('\n').filter((l) => l.includes('=') && !l.startsWith('#')).map((l) => [l.slice(0, l.indexOf('=')), l.slice(l.indexOf('=') + 1).trim()]));
const BASE = 'http://localhost:3000';
const TOKEN = '**/application/o/token/**';
const wait = (ms) => new Promise((r) => setTimeout(r, ms));

async function login(page) {
  await page.goto(`${BASE}/login`, { waitUntil: 'domcontentloaded' });
  await page.getByRole('button', { name: /iniciar|continuar|entrar|authentik/i }).first().click();
  await page.waitForURL(/localhost:9000/, { timeout: 30000 });
  await completeLogin(page, secrets.CLIENTE_EMAIL || secrets.CLIENTE_USERNAME, secrets.CLIENTE_PASSWORD);
  await page.waitForURL((u) => u.origin === BASE && u.pathname.startsWith('/cuenta'), { timeout: 60000 });
  await page.getByText('Panel de Control').first().waitFor({ timeout: 20000 });
}

// 'in' if the account is in view; 'out' if it ended up on the login.
async function state(page, ms = 8000) {
  const deadline = Date.now() + ms;
  let last = 'undefined';
  while (Date.now() < deadline) {
    const route = new URL(page.url()).pathname;
    if (route.startsWith('/login')) last = 'out';
    else if (route.startsWith('/cuenta') && await page.getByText('Panel de Control').first().isVisible().catch(() => false)) last = 'in';
    await wait(250);
  }
  return last;
}

// "Time went by": the access token expired (in the OIDC user, wherever it is stored).
const expireSession = (page) => page.evaluate(() => {
  let n = 0;
  for (const storage of [localStorage, sessionStorage]) {
    for (let i = 0; i < storage.length; i++) {
      const k = storage.key(i);
      if (!k.startsWith('oidc.user:')) continue;
      const u = JSON.parse(storage.getItem(k));
      u.expires_at = Math.floor(Date.now() / 1000) - 30;
      storage.setItem(k, JSON.stringify(u));
      n++;
    }
  }
  // The token used by the HTTP client is expired too: the API rejects it.
  if (localStorage.getItem('glamour_token')) localStorage.setItem('glamour_token', 'expired-token');
  return n;
});

const SCENARIOS = {
  async recargar(nav) {
    const ctx = await nav.newContext(); const p = await ctx.newPage();
    await login(p);
    await p.reload({ waitUntil: 'domcontentloaded' });
    return { expected: 'in', actual: await state(p) };
  },
  async reabrir_navegador_mas_tarde(nav) {
    const ctx = await nav.newContext(); const p = await ctx.newPage();
    await login(p);
    await expireSession(p);
    const saved = await ctx.storageState();
    await ctx.close();
    const other = await nav.newContext({ storageState: saved }); const q = await other.newPage();
    await q.goto(`${BASE}/cuenta/dashboard`, { waitUntil: 'domcontentloaded' });
    return { expected: 'in', actual: await state(q, 12000) };
  },
  async pestana_nueva_mas_tarde(nav) {
    const ctx = await nav.newContext(); const p = await ctx.newPage();
    await login(p);
    await expireSession(p);
    const q = await ctx.newPage();
    await q.goto(`${BASE}/cuenta/dashboard`, { waitUntil: 'domcontentloaded' });
    return { expected: 'in', actual: await state(q, 12000) };
  },
  async vuelve_de_suspension(nav) {
    const ctx = await nav.newContext(); const p = await ctx.newPage();
    await login(p);
    await expireSession(p);
    await p.reload({ waitUntil: 'domcontentloaded' });
    return { expected: 'in', actual: await state(p, 12000) };
  },
  async renovar_con_red_caida(nav) {
    const ctx = await nav.newContext(); const p = await ctx.newPage();
    await login(p);
    await expireSession(p);
    let failures = 0;
    await p.route(TOKEN, (r) => (failures++ < 1 ? r.abort('internetdisconnected') : r.continue()));
    await p.reload({ waitUntil: 'domcontentloaded' });
    await wait(3000);
    await p.evaluate(() => window.dispatchEvent(new Event('online')));
    return { expected: 'in', actual: await state(p, 12000), detail: `token: ${failures} requests` };
  },
  async api_401_renueva(nav) {
    // The API rejects the token once (it expired on the server before it did in the browser).
    const ctx = await nav.newContext(); const p = await ctx.newPage();
    await login(p);
    let rejections = 0;
    let wentThroughLogin = false;
    p.on('framenavigated', (f) => { if (f === p.mainFrame() && new URL(f.url()).pathname.startsWith('/login')) wentThroughLogin = true; });
    await p.route('**/orders/user/my-orders**', (r) => (rejections++ < 1 ? r.fulfill({ status: 401, contentType: 'application/json', body: '{"message":"Token inválido o expirado."}' }) : r.continue()));
    await p.reload({ waitUntil: 'domcontentloaded' });
    const final = await state(p, 12000);
    return { expected: 'in', actual: wentThroughLogin ? `${final} (went through the login)` : final, detail: `orders: ${rejections} calls` };
  },
  async refresh_revocado_si_cierra(nav) {
    const ctx = await nav.newContext(); const p = await ctx.newPage();
    await login(p);
    await expireSession(p);
    await p.route(TOKEN, (r) => r.fulfill({ status: 400, contentType: 'application/json', body: JSON.stringify({ error: 'invalid_grant', error_description: 'Revoked refresh token was used' }) }));
    await p.reload({ waitUntil: 'domcontentloaded' });
    return { expected: 'out', actual: await state(p, 10000) };
  },
  async salir_en_una_pestana_cierra_todas(nav) {
    const ctx = await nav.newContext(); const p = await ctx.newPage();
    await login(p);
    const q = await ctx.newPage();
    await q.goto(`${BASE}/cuenta/dashboard`, { waitUntil: 'domcontentloaded' });
    await state(q, 5000);
    await p.getByRole('button', { name: /cerrar sesi/i }).first().click();
    const confirm = p.locator('.swal2-confirm');
    if (await confirm.waitFor({ state: 'visible', timeout: 4000 }).then(() => true).catch(() => false)) await confirm.click();
    return { expected: 'out', actual: await state(q, 10000) };
  },
  async sesion_de_la_version_anterior(nav) {
    // On deploy, whoever had the session in sessionStorage must not lose it.
    const ctx = await nav.newContext(); const p = await ctx.newPage();
    await login(p);
    const moved = await p.evaluate(() => {
      const keys = Object.keys(localStorage).filter((k) => k.startsWith('oidc.user:'));
      for (const k of keys) { sessionStorage.setItem(k, localStorage.getItem(k)); localStorage.removeItem(k); }
      return keys.length;
    });
    await p.reload({ waitUntil: 'domcontentloaded' });
    const actual = await state(p, 8000);
    const inLocal = await p.evaluate(() => Object.keys(localStorage).some((k) => k.startsWith('oidc.user:')));
    return { expected: 'in', actual: actual === 'in' && inLocal ? 'in' : `${actual} (in localStorage: ${inLocal})`, detail: `${moved} session(s) moved to sessionStorage` };
  },
  async dos_pestanas_renuevan(nav) {
    const ctx = await nav.newContext(); const p = await ctx.newPage();
    await login(p);
    const q = await ctx.newPage();
    await q.goto(`${BASE}/cuenta/dashboard`, { waitUntil: 'domcontentloaded' });
    await state(q, 5000);
    const responses = [];
    ctx.on('response', async (r) => {
      if (!r.url().includes('/application/o/token/')) return;
      let error = '';
      try { const j = await r.json(); error = j.error ? j.error : 'tokens issued'; } catch { /* no body */ }
      responses.push(`${r.status()} ${error}`);
    });
    await expireSession(p);
    await expireSession(q);
    await Promise.all([p.reload({ waitUntil: 'domcontentloaded' }), q.reload({ waitUntil: 'domcontentloaded' })]);
    const [a, b] = await Promise.all([state(p, 12000), state(q, 12000)]);
    return { expected: 'in', actual: a === 'in' && b === 'in' ? 'in' : `tab1=${a} tab2=${b}`, detail: `${responses.length} exchanges → ${responses.join(' | ')}` };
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
      console.log(`${ok ? 'GREEN' : 'RED  '} ${name.padEnd(28)} expected=${r.expected} actual=${r.actual}${r.detail ? ` (${r.detail})` : ''} ${((Date.now() - start) / 1000).toFixed(1)}s`);
    } catch (e) {
      reds++;
      console.log(`ERROR ${name.padEnd(28)} ${e.message.split('\n')[0]}`);
    }
  }
  await nav.close();
  process.exit(reds ? 1 : 0);
})();
