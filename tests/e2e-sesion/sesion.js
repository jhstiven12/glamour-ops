// Prueba de sesión real en navegador: login OIDC (Authentik), renovación
// automática del token, llamadas a la API tras renovar, logout con revocación
// y reportes de CSP. Uso: node sesion.js tienda|admin
const fs = require('fs');
const { chromium } = require('playwright-core');

const secretos = Object.fromEntries(
  fs.readFileSync(require('path').resolve(__dirname, '../../../auth-poc/.poc-secrets.env'), 'utf8')
    .split('\n').filter((l) => l.includes('=') && !l.startsWith('#'))
    .map((l) => [l.slice(0, l.indexOf('=')), l.slice(l.indexOf('=') + 1).trim()]),
);

const cual = process.argv[2];
const CFG = {
  tienda: {
    base: 'http://localhost:3000', login: '/login', claveToken: 'glamour_token',
    usuario: secretos.CLIENTE_EMAIL || secretos.CLIENTE_USERNAME, clave: secretos.CLIENTE_PASSWORD,
    paginasAnonimas: ['/', '/catalogo', '/blog', '/carrito'],
    paginasSesion: ['/cuenta', '/cuenta/pedidos', '/favoritos'],
    textoLogout: /cerrar sesi/i, rutaLogout: '/cuenta/dashboard',
  },
  admin: {
    base: 'http://localhost:3001', login: '/admin/login', claveToken: 'glamour_admin_token',
    usuario: secretos.ADMIN_EMAIL || secretos.ADMIN_USERNAME, clave: secretos.ADMIN_PASSWORD,
    paginasAnonimas: [],
    paginasSesion: ['/admin', '/admin/pedidos', '/admin/productos', '/admin/inventario'],
    textoLogout: /cerrar sesi|salir/i, rutaLogout: '/admin',
  },
}[cual];

const esperar = (ms) => new Promise((r) => setTimeout(r, ms));
const decodificar = (t) => JSON.parse(Buffer.from(t.split('.')[1], 'base64url').toString());

(async () => {
  const navegador = await chromium.launch({ executablePath: '/usr/sbin/google-chrome', headless: true, args: ['--no-sandbox'] });
  const pagina = await (await navegador.newContext({ viewport: { width: 1366, height: 900 }, locale: 'es-CO' })).newPage();
  global.__pagina = pagina;
  const informe = { csp: new Set(), errores: [], api401: [], api5xx: [], revocaciones: 0, renovaciones: 0 };

  pagina.on('console', (m) => {
    const t = m.text();
    if (/Content.Security.Policy|Content Security Policy/i.test(t)) informe.csp.add(t.slice(0, 220));
    else if (m.type() === 'error') informe.errores.push(`[${new URL(pagina.url()).pathname}] ${t.slice(0, 160)} ${m.location()?.url ? '<' + m.location().url.replace(/\?.*/, '') + '>' : ''}`);
  });
  pagina.on('pageerror', (e) => informe.errores.push(`[${new URL(pagina.url()).pathname}] pageerror: ${e.message.slice(0, 160)}`));
  pagina.on('response', (r) => {
    const u = r.url();
    if (/\/application\/o\/revoke\/|\/idp\/revoke/.test(u) && r.ok()) informe.revocaciones++;
    if (/\/application\/o\/token\//.test(u) && r.request().postData()?.includes('refresh_token')) informe.renovaciones++;
    if (!/\/api\/|:6010|:6001|:8000/.test(u)) return;
    if (r.status() === 401) informe.api401.push(`${r.request().method()} ${u.replace(/\?.*/, '')}`);
    if (r.status() >= 500) informe.api5xx.push(`${r.status()} ${u.replace(/\?.*/, '')}`);
  });

  const visitar = async (ruta) => {
    await pagina.goto(CFG.base + ruta, { waitUntil: 'domcontentloaded', timeout: 60000 });
    await pagina.waitForLoadState('networkidle', { timeout: 20000 }).catch(() => {});
  };

  console.log(`\n══ ${cual.toUpperCase()} ══`);
  for (const r of CFG.paginasAnonimas) await visitar(r);

  // ── Login por Authentik ────────────────────────────────────────────────
  await visitar(CFG.login);
  await pagina.getByRole('button', { name: /iniciar|continuar|entrar|authentik/i }).first().click();
  await pagina.waitForURL(/localhost:9000/, { timeout: 30000 });
  await pagina.locator('input[name="uidField"]').fill(CFG.usuario);
  await pagina.locator('button[type="submit"]').first().click();
  if (!CFG.clave) throw new Error('sin contraseña de prueba en .poc-secrets.env');
  const campoClave = pagina.locator('ak-stage-password input[name="password"]');
  await campoClave.waitFor({ state: 'visible', timeout: 30000 });
  await campoClave.fill(CFG.clave);
  await campoClave.press('Enter');
  await pagina.waitForURL((u) => u.origin === CFG.base && !/auth\/callback/.test(u.pathname), { timeout: 60000 });
  await pagina.waitForFunction((k) => !!localStorage.getItem(k), CFG.claveToken, { timeout: 30000 });
  const t1 = await pagina.evaluate((k) => localStorage.getItem(k), CFG.claveToken);
  const c1 = decodificar(t1);
  console.log(`login ok: azp=${c1.azp} vida=${c1.exp - c1.iat}s url=${pagina.url()}`);

  for (const r of CFG.paginasSesion) await visitar(r);

  // ── Renovación: el token vence a los 2 min; debe cambiar solo ──────────
  const inicio = Date.now();
  let t2 = t1;
  while (Date.now() - inicio < 200000) {
    await esperar(15000);
    t2 = await pagina.evaluate((k) => localStorage.getItem(k), CFG.claveToken);
    if (t2 && t2 !== t1) break;
  }
  const renovado = t2 && t2 !== t1;
  console.log(`renovación automática: ${renovado ? 'sí' : 'NO'} en ${Math.round((Date.now() - inicio) / 1000)}s (refresh_token canjeados: ${informe.renovaciones})`);

  // Tras vencer el token original, la app debe seguir trabajando.
  await esperar(Math.max(0, c1.exp * 1000 - Date.now() + 5000));
  const antes401 = informe.api401.length;
  for (const r of CFG.paginasSesion) await visitar(r);
  const sigue = await pagina.evaluate((k) => !!localStorage.getItem(k), CFG.claveToken);
  console.log(`con el token original ya vencido: sesión ${sigue ? 'viva' : 'PERDIDA'}, url=${pagina.url()}, 401 nuevos=${informe.api401.length - antes401}`);

  // ── Logout con revocación ──────────────────────────────────────────────
  await visitar(CFG.rutaLogout);
  if (cual === 'admin') await pagina.getByRole('button', { name: 'Menú de usuario' }).click().catch(() => {});
  const boton = pagina.locator('button, a, [role="button"]').filter({ hasText: CFG.textoLogout }).locator('visible=true').first();
  if (await boton.count()) {
    await boton.click();
    // Confirmación con SweetAlert (tienda y admin).
    const confirmar = pagina.locator('.swal2-confirm');
    if (await confirmar.waitFor({ state: 'visible', timeout: 4000 }).then(() => true).catch(() => false)) await confirmar.click();
    await pagina.waitForTimeout(6000);
    const queda = await pagina.evaluate((k) => localStorage.getItem(k), CFG.claveToken);
    console.log(`logout: revocaciones en Authentik=${informe.revocaciones}, token local ${queda ? 'SIGUE' : 'borrado'}, url=${pagina.url()}`);
  } else {
    console.log('logout: no se encontró el botón');
  }

  console.log(`401 en la API: ${informe.api401.length}${informe.api401.length ? ' → ' + [...new Set(informe.api401)].slice(0, 5).join(', ') : ''}`);
  console.log(`5xx en la API: ${informe.api5xx.length}${informe.api5xx.length ? ' → ' + [...new Set(informe.api5xx)].slice(0, 5).join(', ') : ''}`);
  console.log(`errores de consola: ${informe.errores.length}`);
  [...new Set(informe.errores)].slice(0, 8).forEach((e) => console.log('   · ' + e));
  console.log(`reportes CSP (distintos): ${informe.csp.size}`);
  [...informe.csp].slice(0, 12).forEach((e) => console.log('   · ' + e));
  await navegador.close();
})().catch(async (e) => {
  console.error('FALLÓ:', e.message.split('\n')[0]);
  const p = global.__pagina;
  if (p) {
    console.error('url:', p.url());
    await p.screenshot({ path: `fallo-${cual}.png` }).catch(() => {});
    const texto = await p.evaluate(() => document.body.innerText.slice(0, 400)).catch(() => '');
    console.error('texto:', texto.replace(/\s+/g, ' '));
  }
  process.exit(1);
});
