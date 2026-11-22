// Real browser session test: OIDC login (Authentik), automatic token
// renewal, API calls after renewing, logout with revocation
// and CSP reports. Usage: node session.js tienda|admin
const fs = require('fs');
const { chromium } = require('playwright-core');
const { completeLogin } = require('./authentik');

const secrets = Object.fromEntries(
  fs.readFileSync(require('path').resolve(__dirname, '../../../auth-poc/.poc-secrets.env'), 'utf8')
    .split('\n').filter((l) => l.includes('=') && !l.startsWith('#'))
    .map((l) => [l.slice(0, l.indexOf('=')), l.slice(l.indexOf('=') + 1).trim()]),
);

const which = process.argv[2];
const CFG = {
  tienda: {
    base: 'http://localhost:3000', login: '/login', tokenKey: 'glamour_token',
    username: secrets.CLIENTE_EMAIL || secrets.CLIENTE_USERNAME, password: secrets.CLIENTE_PASSWORD,
    anonymousPages: ['/', '/catalogo', '/blog', '/carrito'],
    sessionPages: ['/cuenta', '/cuenta/pedidos', '/favoritos'],
    logoutText: /cerrar sesi/i, logoutRoute: '/cuenta/dashboard',
  },
  admin: {
    base: 'http://localhost:3001', login: '/admin/login', tokenKey: 'glamour_admin_token',
    username: secrets.ADMIN_EMAIL || secrets.ADMIN_USERNAME, password: secrets.ADMIN_PASSWORD,
    anonymousPages: [],
    sessionPages: ['/admin', '/admin/pedidos', '/admin/productos', '/admin/inventario'],
    logoutText: /cerrar sesi|salir/i, logoutRoute: '/admin',
  },
}[which];

const wait = (ms) => new Promise((r) => setTimeout(r, ms));
const decode = (t) => JSON.parse(Buffer.from(t.split('.')[1], 'base64url').toString());

(async () => {
  const browser = await chromium.launch({ executablePath: '/usr/sbin/google-chrome', headless: true, args: ['--no-sandbox'] });
  const page = await (await browser.newContext({ viewport: { width: 1366, height: 900 }, locale: 'es-CO' })).newPage();
  global.__page = page;
  const report = { csp: new Set(), errors: [], api401: [], api5xx: [], revocations: 0, renewals: 0 };

  page.on('console', (m) => {
    const t = m.text();
    if (/Content.Security.Policy|Content Security Policy/i.test(t)) report.csp.add(t.slice(0, 220));
    else if (m.type() === 'error') report.errors.push(`[${new URL(page.url()).pathname}] ${t.slice(0, 160)} ${m.location()?.url ? '<' + m.location().url.replace(/\?.*/, '') + '>' : ''}`);
  });
  page.on('pageerror', (e) => report.errors.push(`[${new URL(page.url()).pathname}] pageerror: ${e.message.slice(0, 160)}`));
  page.on('response', (r) => {
    const u = r.url();
    if (/\/application\/o\/revoke\/|\/idp\/revoke/.test(u) && r.ok()) report.revocations++;
    if (/\/application\/o\/token\//.test(u) && r.request().postData()?.includes('refresh_token')) report.renewals++;
    if (!/\/api\/|:6010|:6001|:8000/.test(u)) return;
    if (r.status() === 401) report.api401.push(`${r.request().method()} ${u.replace(/\?.*/, '')}`);
    if (r.status() >= 500) report.api5xx.push(`${r.status()} ${u.replace(/\?.*/, '')}`);
  });

  const visit = async (route) => {
    await page.goto(CFG.base + route, { waitUntil: 'domcontentloaded', timeout: 60000 });
    await page.waitForLoadState('networkidle', { timeout: 20000 }).catch(() => {});
  };

  console.log(`\n══ ${which.toUpperCase()} ══`);
  for (const r of CFG.anonymousPages) await visit(r);

  // ── Login through Authentik ────────────────────────────────────────────
  await visit(CFG.login);
  await page.getByRole('button', { name: /iniciar|continuar|entrar|authentik/i }).first().click();
  await page.waitForURL(/localhost:9000/, { timeout: 30000 });
  if (!CFG.password) throw new Error('no test password in .poc-secrets.env');
  await completeLogin(page, CFG.username, CFG.password);
  await page.waitForURL((u) => u.origin === CFG.base && !/auth\/callback/.test(u.pathname), { timeout: 60000 });
  await page.waitForFunction((k) => !!localStorage.getItem(k), CFG.tokenKey, { timeout: 30000 });
  const t1 = await page.evaluate((k) => localStorage.getItem(k), CFG.tokenKey);
  const c1 = decode(t1);
  console.log(`login ok: azp=${c1.azp} lifetime=${c1.exp - c1.iat}s url=${page.url()}`);

  for (const r of CFG.sessionPages) await visit(r);

  // ── Renewal: the token expires after 2 min; it must change by itself ───
  const start = Date.now();
  let t2 = t1;
  while (Date.now() - start < 200000) {
    await wait(15000);
    t2 = await page.evaluate((k) => localStorage.getItem(k), CFG.tokenKey);
    if (t2 && t2 !== t1) break;
  }
  const renewed = t2 && t2 !== t1;
  console.log(`automatic renewal: ${renewed ? 'yes' : 'NO'} in ${Math.round((Date.now() - start) / 1000)}s (refresh_token exchanged: ${report.renewals})`);

  // After the original token expires, the app must keep working.
  await wait(Math.max(0, c1.exp * 1000 - Date.now() + 5000));
  const before401 = report.api401.length;
  for (const r of CFG.sessionPages) await visit(r);
  const stillThere = await page.evaluate((k) => !!localStorage.getItem(k), CFG.tokenKey);
  console.log(`with the original token already expired: session ${stillThere ? 'alive' : 'LOST'}, url=${page.url()}, new 401s=${report.api401.length - before401}`);

  // ── Logout with revocation ─────────────────────────────────────────────
  await visit(CFG.logoutRoute);
  if (which === 'admin') await page.getByRole('button', { name: 'Menú de usuario' }).click().catch(() => {});
  const button = page.locator('button, a, [role="button"]').filter({ hasText: CFG.logoutText }).locator('visible=true').first();
  if (await button.count()) {
    await button.click();
    // Confirmation with SweetAlert (store and admin).
    const confirm = page.locator('.swal2-confirm');
    if (await confirm.waitFor({ state: 'visible', timeout: 4000 }).then(() => true).catch(() => false)) await confirm.click();
    await page.waitForTimeout(6000);
    const remaining = await page.evaluate((k) => localStorage.getItem(k), CFG.tokenKey);
    console.log(`logout: revocations in Authentik=${report.revocations}, local token ${remaining ? 'STILL THERE' : 'deleted'}, url=${page.url()}`);
  } else {
    console.log('logout: button not found');
  }

  console.log(`401 in the API: ${report.api401.length}${report.api401.length ? ' → ' + [...new Set(report.api401)].slice(0, 5).join(', ') : ''}`);
  console.log(`5xx in the API: ${report.api5xx.length}${report.api5xx.length ? ' → ' + [...new Set(report.api5xx)].slice(0, 5).join(', ') : ''}`);
  console.log(`console errors: ${report.errors.length}`);
  [...new Set(report.errors)].slice(0, 8).forEach((e) => console.log('   · ' + e));
  console.log(`CSP reports (distinct): ${report.csp.size}`);
  [...report.csp].slice(0, 12).forEach((e) => console.log('   · ' + e));
  await browser.close();
})().catch(async (e) => {
  console.error('FAILED:', e.message.split('\n')[0]);
  const p = global.__page;
  if (p) {
    console.error('url:', p.url());
    await p.screenshot({ path: `failure-${which}.png` }).catch(() => {});
    const text = await p.evaluate(() => document.body.innerText.slice(0, 400)).catch(() => '');
    console.error('text:', text.replace(/\s+/g, ' '));
  }
  process.exit(1);
});
