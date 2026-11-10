// Recorre las vistas del panel con login real y reporta las que fallan:
// respuestas 4xx/5xx de la API, errores de consola o pantalla de error.
// Solo navega (GET); no pulsa nada.   Uso: node recorrido_vistas.js [archivo-de-rutas]
const fs = require('fs');
const path = require('path');
const { chromium } = require('playwright-core');
const { completarLogin } = require('./authentik');

const secretos = Object.fromEntries(fs.readFileSync(path.resolve(__dirname, '../../../auth-poc/.poc-secrets.env'), 'utf8')
  .split('\n').filter((l) => l.includes('=') && !l.startsWith('#')).map((l) => [l.slice(0, l.indexOf('=')), l.slice(l.indexOf('=') + 1).trim()]));
const ADMIN = 'http://localhost:3001';
const AUTHENTIK = 'http://localhost:9000';
const app = fs.readFileSync(path.resolve(__dirname, '../../../admin-panel/src/App.jsx'), 'utf8');
const rutas = process.argv[2]
  ? fs.readFileSync(process.argv[2], 'utf8').split('\n').filter(Boolean)
  : [...new Set([...app.matchAll(/path="(\/admin[^"]*)"/g)].map((m) => m[1]))].filter((r) => !/:|login|callback|nuevo/.test(r)).sort();

(async () => {
  const nav = await chromium.launch({ executablePath: '/usr/sbin/google-chrome', headless: true });
  const p = await (await nav.newContext()).newPage();
  let actual = '';
  const fallos = {};
  const anotar = (t) => { (fallos[actual] = fallos[actual] || new Set()).add(t); };
  p.on('response', (r) => {
    const u = r.url();
    if (r.status() >= 400 && /\/(api\/v1|pos)\//.test(u)) anotar(`${r.status()} ${r.request().method()} ${u.replace(/^https?:\/\/[^/]+/, '').split('?')[0]}`);
  });
  p.on('pageerror', (e) => anotar(`error JS: ${String(e.message).slice(0, 140)}`));
  p.on('console', (m) => { if (m.type() === 'error' && !/Failed to load resource|tiktok|favicon/i.test(m.text())) anotar(`consola: ${m.text().slice(0, 140)}`); });

  await p.goto(`${ADMIN}/admin/login`, { waitUntil: 'domcontentloaded' });
  await p.getByRole('button', { name: /iniciar|continuar|entrar|authentik/i }).first().click();
  await p.waitForURL((u) => u.origin === AUTHENTIK, { timeout: 30000 });
  await completarLogin(p, secretos.ADMIN_EMAIL || secretos.ADMIN_USERNAME, secretos.ADMIN_PASSWORD);
  await p.waitForURL((u) => u.origin !== AUTHENTIK, { timeout: 60000 });
  const soloEstaVez = p.getByRole('button', { name: 'Solo esta vez' });
  if (await soloEstaVez.waitFor({ timeout: 8000 }).then(() => true).catch(() => false)) await soloEstaVez.click();
  await p.waitForFunction(() => location.pathname.startsWith('/admin') && location.pathname !== '/admin/login' && !location.pathname.includes('callback'), null, { timeout: 30000 });

  for (const ruta of rutas) {
    actual = ruta;
    await p.evaluate((r) => { window.history.pushState({}, '', r); window.dispatchEvent(new PopStateEvent('popstate')); }, ruta);
    await p.waitForLoadState('networkidle', { timeout: 15000 }).catch(() => {});
    await p.waitForTimeout(500);
    const texto = (await p.locator('body').innerText().catch(() => '')).trim();
    if (new URL(p.url()).pathname === '/admin/login') anotar('redirigió al login');
    if (texto.length < 40) anotar('pantalla en blanco');
    if (/algo salió mal|something went wrong|error inesperado/i.test(texto)) anotar('pantalla de error');
    console.log(`${fallos[ruta] ? '✘' : '✔'} ${ruta}`);
  }
  await nav.close();
  const malas = Object.entries(fallos);
  console.log(`\n${rutas.length - malas.length}/${rutas.length} vistas sin fallos`);
  for (const [ruta, lista] of malas) { console.log(`\n${ruta}`); [...lista].slice(0, 8).forEach((f) => console.log(`   ${f}`)); }
  process.exit(malas.length ? 1 : 0);
})().catch((e) => { console.error(e); process.exit(2); });
