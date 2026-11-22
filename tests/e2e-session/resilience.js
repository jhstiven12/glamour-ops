// Does the admin session survive what happens in real life? A 502 from the
// API, the wifi dropping right when renewing, the computer waking up from
// sleep, two tabs renewing at once… and, as a control, that a revoked
// refresh DOES close the session. Each scenario logs in from scratch through Authentik.
//
// Usage (native stack up: admin :3001, API, Authentik):
//   node resilience.js                    all scenarios
//   node resilience.js dos_pestanas_renuevan api_me_sin_red
// Credentials: auth-poc/.poc-secrets.env (not printed).
const fs = require('fs');
const path = require('path');
const { chromium } = require('playwright-core');
const { completeLogin } = require('./authentik');

const secrets = Object.fromEntries(fs.readFileSync(path.resolve(__dirname, '../../../auth-poc/.poc-secrets.env'), 'utf8')
  .split('\n').filter((l) => l.includes('=') && !l.startsWith('#')).map((l) => [l.slice(0, l.indexOf('=')), l.slice(l.indexOf('=') + 1).trim()]));
const BASE = 'http://localhost:3001';
const TOKEN = '**/application/o/token/**';
const wait = (ms) => new Promise((r) => setTimeout(r, ms));

async function loginWithoutAnswering(page) {
  await page.goto(`${BASE}/admin/login`, { waitUntil: 'domcontentloaded' });
  await page.getByRole('button', { name: /iniciar|continuar|entrar|authentik/i }).first().click();
  await page.waitForURL(/localhost:9000/, { timeout: 30000 });
  await completeLogin(page, secrets.ADMIN_EMAIL || secrets.ADMIN_USERNAME, secrets.ADMIN_PASSWORD);
  await page.waitForURL((u) => u.origin === BASE && !/callback|login/.test(u.pathname), { timeout: 60000 });
  await page.getByRole('button', { name: 'Sí, guardar' }).waitFor({ state: 'visible', timeout: 20000 });
}

async function login(page, remember) {
  await page.goto(`${BASE}/admin/login`, { waitUntil: 'domcontentloaded' });
  await page.getByRole('button', { name: /iniciar|continuar|entrar|authentik/i }).first().click();
  await page.waitForURL(/localhost:9000/, { timeout: 30000 });
  await completeLogin(page, secrets.ADMIN_EMAIL || secrets.ADMIN_USERNAME, secrets.ADMIN_PASSWORD);
  await page.waitForURL((u) => u.origin === BASE && !/callback|login/.test(u.pathname), { timeout: 60000 });
  const button = page.getByRole('button', { name: remember ? 'Sí, guardar' : 'Solo esta vez' });
  await button.waitFor({ state: 'visible', timeout: 20000 });
  await button.click();
  await page.locator('.swal2-container').waitFor({ state: 'detached', timeout: 10000 }).catch(() => {});
}

// 'in' if the panel is mounted with the user; 'out' if it ended up on the login.
async function state(page, ms = 8000) {
  const deadline = Date.now() + ms;
  let last = 'undefined';
  while (Date.now() < deadline) {
    const url = new URL(page.url());
    if (url.pathname.startsWith('/admin/login')) last = 'out';
    else if (await page.locator('[aria-label="Menú de usuario"]').count()) last = 'in';
    await wait(250);
  }
  return last;
}

async function expireStoredToken(page) {
  return page.evaluate(() => {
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
    return n;
  });
}

const SCENARIOS = {
  async recargar(nav) {
    const ctx = await nav.newContext(); const p = await ctx.newPage();
    await login(p, false);
    await p.reload({ waitUntil: 'domcontentloaded' });
    return { expected: 'in', actual: await state(p) };
  },
  async reabrir_recordada(nav) {
    const ctx = await nav.newContext(); const p = await ctx.newPage();
    await login(p, true);
    const saved = await ctx.storageState();
    await ctx.close();
    const other = await nav.newContext({ storageState: saved }); const q = await other.newPage();
    await q.goto(`${BASE}/admin`, { waitUntil: 'domcontentloaded' });
    return { expected: 'in', actual: await state(q, 12000) };
  },
  async pestana_nueva_recordada(nav) {
    const ctx = await nav.newContext(); const p = await ctx.newPage();
    await login(p, true);
    const q = await ctx.newPage();
    await q.goto(`${BASE}/admin/productos`, { waitUntil: 'domcontentloaded' });
    return { expected: 'in', actual: await state(q, 12000) };
  },
  async api_me_falla_un_momento(nav) {
    const ctx = await nav.newContext(); const p = await ctx.newPage();
    await login(p, true);
    let failures = 0;
    await p.route('**/auth/me', (r) => (failures++ < 1 ? r.fulfill({ status: 502, body: '{"message":"Bad Gateway"}' }) : r.continue()));
    await p.evaluate(() => window.dispatchEvent(new Event('focus')));
    return { expected: 'in', actual: await state(p), detail: `/auth/me failed ${failures} time(s)` };
  },
  async api_me_sin_red(nav) {
    const ctx = await nav.newContext(); const p = await ctx.newPage();
    await login(p, true);
    let failures = 0;
    await p.route('**/auth/me', (r) => (failures++ < 1 ? r.abort('internetdisconnected') : r.continue()));
    await p.evaluate(() => window.dispatchEvent(new Event('focus')));
    return { expected: 'in', actual: await state(p), detail: `/auth/me without network ${failures} time(s)` };
  },
  async renovar_con_red_caida(nav) {
    // Computer waking up from sleep: the token expired and the network is not back yet.
    const ctx = await nav.newContext(); const p = await ctx.newPage();
    await login(p, true);
    await expireStoredToken(p);
    let failures = 0;
    await p.route(TOKEN, (r) => (failures++ < 1 ? r.abort('internetdisconnected') : r.continue()));
    await p.reload({ waitUntil: 'domcontentloaded' });
    await wait(3000);
    await p.evaluate(() => window.dispatchEvent(new Event('online')));
    return { expected: 'in', actual: await state(p, 12000), detail: `token without network ${failures} time(s)` };
  },
  async renovar_normal(nav) {
    const ctx = await nav.newContext(); const p = await ctx.newPage();
    await login(p, true);
    await expireStoredToken(p);
    await p.reload({ waitUntil: 'domcontentloaded' });
    return { expected: 'in', actual: await state(p, 10000) };
  },
  async renovacion_automatica_con_red_caida(nav) {
    // The oidc-client-ts timer renews 60 s before expiring; the network fails right then.
    const ctx = await nav.newContext(); const p = await ctx.newPage();
    await login(p, true);
    await p.evaluate(() => {
      for (const storage of [localStorage, sessionStorage]) {
        for (let i = 0; i < storage.length; i++) {
          const k = storage.key(i);
          if (!k.startsWith('oidc.user:')) continue;
          const u = JSON.parse(storage.getItem(k));
          u.expires_at = Math.floor(Date.now() / 1000) + 64;
          storage.setItem(k, JSON.stringify(u));
        }
      }
    });
    let failures = 0;
    await p.route(TOKEN, (r) => (failures++ < 1 ? r.abort('internetdisconnected') : r.continue()));
    await p.reload({ waitUntil: 'domcontentloaded' });
    await wait(9000);
    return { expected: 'in', actual: await state(p, 6000), detail: `token without network ${failures} time(s)` };
  },
  async refresh_revocado_si_cierra(nav) {
    // Control: if Authentik rejects the refresh (revoked or expired), the session DOES have to close.
    const ctx = await nav.newContext(); const p = await ctx.newPage();
    await login(p, true);
    await expireStoredToken(p);
    await p.route(TOKEN, (r) => r.fulfill({ status: 400, contentType: 'application/json', body: JSON.stringify({ error: 'invalid_grant', error_description: 'Revoked refresh token was used' }) }));
    await p.reload({ waitUntil: 'domcontentloaded' });
    return { expected: 'out', actual: await state(p, 10000) };
  },
  async aviso_de_guardar_no_se_descarta(nav) {
    // Closing the notice by accident (Escape, tapping outside) counted as "just this once".
    const ctx = await nav.newContext(); const p = await ctx.newPage();
    await loginWithoutAnswering(p);
    await p.keyboard.press('Escape');
    await p.mouse.click(5, 5);
    await wait(800);
    const stillOpen = await p.getByRole('button', { name: 'Sí, guardar' }).isVisible();
    return { expected: 'still open', actual: stillOpen ? 'still open' : 'closed by itself' };
  },
  async guardar_desde_el_menu(nav) {
    // Whoever chose "just this once" saves it later from the menu, without logging out.
    const ctx = await nav.newContext(); const p = await ctx.newPage();
    await login(p, false);
    await p.getByRole('button', { name: 'Menú de usuario' }).click();
    await p.getByRole('menuitem', { name: /Mantener la sesión en este equipo: no/ }).click();
    await wait(500);
    const saved = await ctx.storageState();
    await ctx.close();
    const other = await nav.newContext({ storageState: saved }); const q = await other.newPage();
    await q.goto(`${BASE}/admin`, { waitUntil: 'domcontentloaded' });
    return { expected: 'in', actual: await state(q, 12000) };
  },
  async dos_pestanas_renuevan(nav) {
    const ctx = await nav.newContext(); const p = await ctx.newPage();
    await login(p, true);
    const q = await ctx.newPage();
    await q.goto(`${BASE}/admin/productos`, { waitUntil: 'domcontentloaded' });
    await state(q, 6000);
    let exchanges = 0;
    const responses = [];
    ctx.on('request', (r) => { if (r.url().includes('/application/o/token/')) exchanges++; });
    ctx.on('response', async (r) => {
      if (!r.url().includes('/application/o/token/')) return;
      let error = '';
      try { const j = await r.json(); error = j.error ? `${j.error}: ${j.error_description || ''}` : 'tokens issued'; } catch { /* no body */ }
      responses.push(`${r.status()} ${error}`.slice(0, 90));
    });
    await expireStoredToken(p);
    await Promise.all([p.reload({ waitUntil: 'domcontentloaded' }), q.reload({ waitUntil: 'domcontentloaded' })]);
    const [a, b] = await Promise.all([state(p, 12000), state(q, 12000)]);
    return { expected: 'in', actual: a === 'in' && b === 'in' ? 'in' : `tab1=${a} tab2=${b}`, detail: `${exchanges} refresh exchanges → ${responses.join(' | ')}` };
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
      console.log(`${ok ? 'GREEN' : 'RED  '} ${name.padEnd(26)} expected=${r.expected} actual=${r.actual}${r.detail ? ` (${r.detail})` : ''} ${((Date.now() - start) / 1000).toFixed(1)}s`);
    } catch (e) {
      reds++;
      console.log(`ERROR ${name.padEnd(26)} ${e.message.split('\n')[0]}`);
    }
  }
  await nav.close();
  process.exit(reds ? 1 : 0);
})();
