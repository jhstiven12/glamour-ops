// Walks through the panel's views with a real login and reports the ones that fail:
// 4xx/5xx responses from the API, console errors or an error screen.
// It only navigates (GET); it clicks nothing.   Usage: node view_tour.js [routes-file]
const fs = require('fs');
const path = require('path');
const { chromium } = require('playwright-core');
const { completeLogin } = require('./authentik');

const secrets = Object.fromEntries(fs.readFileSync(path.resolve(__dirname, '../../../auth-poc/.poc-secrets.env'), 'utf8')
  .split('\n').filter((l) => l.includes('=') && !l.startsWith('#')).map((l) => [l.slice(0, l.indexOf('=')), l.slice(l.indexOf('=') + 1).trim()]));
const ADMIN = 'http://localhost:3001';
const AUTHENTIK = 'http://localhost:9000';
const app = fs.readFileSync(path.resolve(__dirname, '../../../admin-panel/src/App.jsx'), 'utf8');
const routes = process.argv[2]
  ? fs.readFileSync(process.argv[2], 'utf8').split('\n').filter(Boolean)
  : [...new Set([...app.matchAll(/path="(\/admin[^"]*)"/g)].map((m) => m[1]))].filter((r) => !/:|login|callback|nuevo/.test(r)).sort();

(async () => {
  const nav = await chromium.launch({ executablePath: '/usr/sbin/google-chrome', headless: true });
  const p = await (await nav.newContext()).newPage();
  let current = '';
  const failures = {};
  const note = (t) => { (failures[current] = failures[current] || new Set()).add(t); };
  p.on('response', (r) => {
    const u = r.url();
    if (r.status() >= 400 && /\/(api\/v1|pos)\//.test(u)) note(`${r.status()} ${r.request().method()} ${u.replace(/^https?:\/\/[^/]+/, '').split('?')[0]}`);
  });
  p.on('pageerror', (e) => note(`JS error: ${String(e.message).slice(0, 140)}`));
  p.on('console', (m) => { if (m.type() === 'error' && !/Failed to load resource|tiktok|favicon/i.test(m.text())) note(`console: ${m.text().slice(0, 140)}`); });

  await p.goto(`${ADMIN}/admin/login`, { waitUntil: 'domcontentloaded' });
  await p.getByRole('button', { name: /iniciar|continuar|entrar|authentik/i }).first().click();
  await p.waitForURL((u) => u.origin === AUTHENTIK, { timeout: 30000 });
  await completeLogin(p, secrets.ADMIN_EMAIL || secrets.ADMIN_USERNAME, secrets.ADMIN_PASSWORD);
  await p.waitForURL((u) => u.origin !== AUTHENTIK, { timeout: 60000 });
  const justThisOnce = p.getByRole('button', { name: 'Solo esta vez' });
  if (await justThisOnce.waitFor({ timeout: 8000 }).then(() => true).catch(() => false)) await justThisOnce.click();
  await p.waitForFunction(() => location.pathname.startsWith('/admin') && location.pathname !== '/admin/login' && !location.pathname.includes('callback'), null, { timeout: 30000 });

  for (const route of routes) {
    current = route;
    await p.evaluate((r) => { window.history.pushState({}, '', r); window.dispatchEvent(new PopStateEvent('popstate')); }, route);
    await p.waitForLoadState('networkidle', { timeout: 15000 }).catch(() => {});
    await p.waitForTimeout(500);
    const text = (await p.locator('body').innerText().catch(() => '')).trim();
    if (new URL(p.url()).pathname === '/admin/login') note('redirected to the login');
    if (text.length < 40) note('blank screen');
    if (/algo salió mal|something went wrong|error inesperado/i.test(text)) note('error screen');
    console.log(`${failures[route] ? '✘' : '✔'} ${route}`);
  }
  await nav.close();
  const bad = Object.entries(failures);
  console.log(`\n${routes.length - bad.length}/${routes.length} views without failures`);
  for (const [route, list] of bad) { console.log(`\n${route}`); [...list].slice(0, 8).forEach((f) => console.log(`   ${f}`)); }
  process.exit(bad.length ? 1 : 0);
})().catch((e) => { console.error(e); process.exit(2); });
