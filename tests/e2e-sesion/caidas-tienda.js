// ¿Sobrevive la sesión del cliente en la tienda a lo que pasa en la vida real?
// Reabrir el navegador o abrir otra pestaña después de que venció el token,
// volver de la suspensión, la red caída al renovar, un 401 de la API, dos
// pestañas renovando a la vez, cerrar sesión en una pestaña (deben cerrarse
// todas) y la sesión guardada por la versión anterior. De control, un refresh
// revocado debe cerrarla. Cada escenario entra de cero por Authentik.
//
// Uso (stack nativo arriba: tienda :3000, API, Authentik):
//   node caidas-tienda.js                    todos los escenarios
//   node caidas-tienda.js dos_pestanas_renuevan
// Credenciales: auth-poc/.poc-secrets.env (no se imprimen).
const fs = require('fs');
const path = require('path');
const { chromium } = require('playwright-core');

const secretos = Object.fromEntries(fs.readFileSync(path.resolve(__dirname, '../../../auth-poc/.poc-secrets.env'), 'utf8')
  .split('\n').filter((l) => l.includes('=') && !l.startsWith('#')).map((l) => [l.slice(0, l.indexOf('=')), l.slice(l.indexOf('=') + 1).trim()]));
const BASE = 'http://localhost:3000';
const TOKEN = '**/application/o/token/**';
const esperar = (ms) => new Promise((r) => setTimeout(r, ms));

async function entrar(pagina) {
  await pagina.goto(`${BASE}/login`, { waitUntil: 'domcontentloaded' });
  await pagina.getByRole('button', { name: /iniciar|continuar|entrar|authentik/i }).first().click();
  await pagina.waitForURL(/localhost:9000/, { timeout: 30000 });
  await pagina.locator('input[name="uidField"]').fill(secretos.CLIENTE_EMAIL || secretos.CLIENTE_USERNAME);
  await pagina.locator('button[type="submit"]').first().click();
  const clave = pagina.locator('ak-stage-password input[name="password"]');
  await clave.waitFor({ state: 'visible', timeout: 30000 });
  await clave.fill(secretos.CLIENTE_PASSWORD);
  await clave.press('Enter');
  await pagina.waitForURL((u) => u.origin === BASE && u.pathname.startsWith('/cuenta'), { timeout: 60000 });
  await pagina.getByText('Panel de Control').first().waitFor({ timeout: 20000 });
}

// 'dentro' si la cuenta está a la vista; 'fuera' si terminó en el login.
async function estado(pagina, ms = 8000) {
  const limite = Date.now() + ms;
  let ultimo = 'indefinido';
  while (Date.now() < limite) {
    const ruta = new URL(pagina.url()).pathname;
    if (ruta.startsWith('/login')) ultimo = 'fuera';
    else if (ruta.startsWith('/cuenta') && await pagina.getByText('Panel de Control').first().isVisible().catch(() => false)) ultimo = 'dentro';
    await esperar(250);
  }
  return ultimo;
}

// "Pasó el tiempo": el access token venció (en el usuario OIDC, donde esté guardado).
const vencerSesion = (pagina) => pagina.evaluate(() => {
  let n = 0;
  for (const almacen of [localStorage, sessionStorage]) {
    for (let i = 0; i < almacen.length; i++) {
      const k = almacen.key(i);
      if (!k.startsWith('oidc.user:')) continue;
      const u = JSON.parse(almacen.getItem(k));
      u.expires_at = Math.floor(Date.now() / 1000) - 30;
      almacen.setItem(k, JSON.stringify(u));
      n++;
    }
  }
  // El token que usa el cliente HTTP también está vencido: la API lo rechaza.
  if (localStorage.getItem('glamour_token')) localStorage.setItem('glamour_token', 'token-vencido');
  return n;
});

const ESCENARIOS = {
  async recargar(nav) {
    const ctx = await nav.newContext(); const p = await ctx.newPage();
    await entrar(p);
    await p.reload({ waitUntil: 'domcontentloaded' });
    return { esperado: 'dentro', real: await estado(p) };
  },
  async reabrir_navegador_mas_tarde(nav) {
    const ctx = await nav.newContext(); const p = await ctx.newPage();
    await entrar(p);
    await vencerSesion(p);
    const guardado = await ctx.storageState();
    await ctx.close();
    const otro = await nav.newContext({ storageState: guardado }); const q = await otro.newPage();
    await q.goto(`${BASE}/cuenta/dashboard`, { waitUntil: 'domcontentloaded' });
    return { esperado: 'dentro', real: await estado(q, 12000) };
  },
  async pestana_nueva_mas_tarde(nav) {
    const ctx = await nav.newContext(); const p = await ctx.newPage();
    await entrar(p);
    await vencerSesion(p);
    const q = await ctx.newPage();
    await q.goto(`${BASE}/cuenta/dashboard`, { waitUntil: 'domcontentloaded' });
    return { esperado: 'dentro', real: await estado(q, 12000) };
  },
  async vuelve_de_suspension(nav) {
    const ctx = await nav.newContext(); const p = await ctx.newPage();
    await entrar(p);
    await vencerSesion(p);
    await p.reload({ waitUntil: 'domcontentloaded' });
    return { esperado: 'dentro', real: await estado(p, 12000) };
  },
  async renovar_con_red_caida(nav) {
    const ctx = await nav.newContext(); const p = await ctx.newPage();
    await entrar(p);
    await vencerSesion(p);
    let fallas = 0;
    await p.route(TOKEN, (r) => (fallas++ < 1 ? r.abort('internetdisconnected') : r.continue()));
    await p.reload({ waitUntil: 'domcontentloaded' });
    await esperar(3000);
    await p.evaluate(() => window.dispatchEvent(new Event('online')));
    return { esperado: 'dentro', real: await estado(p, 12000), detalle: `token: ${fallas} pedidos` };
  },
  async api_401_renueva(nav) {
    // La API rechaza el token una vez (venció en el servidor antes que en el navegador).
    const ctx = await nav.newContext(); const p = await ctx.newPage();
    await entrar(p);
    let rechazos = 0;
    let pasoPorLogin = false;
    p.on('framenavigated', (f) => { if (f === p.mainFrame() && new URL(f.url()).pathname.startsWith('/login')) pasoPorLogin = true; });
    await p.route('**/orders/user/my-orders**', (r) => (rechazos++ < 1 ? r.fulfill({ status: 401, contentType: 'application/json', body: '{"message":"Token inválido o expirado."}' }) : r.continue()));
    await p.reload({ waitUntil: 'domcontentloaded' });
    const final = await estado(p, 12000);
    return { esperado: 'dentro', real: pasoPorLogin ? `${final} (pasó por el login)` : final, detalle: `pedidos: ${rechazos} llamadas` };
  },
  async refresh_revocado_si_cierra(nav) {
    const ctx = await nav.newContext(); const p = await ctx.newPage();
    await entrar(p);
    await vencerSesion(p);
    await p.route(TOKEN, (r) => r.fulfill({ status: 400, contentType: 'application/json', body: JSON.stringify({ error: 'invalid_grant', error_description: 'Revoked refresh token was used' }) }));
    await p.reload({ waitUntil: 'domcontentloaded' });
    return { esperado: 'fuera', real: await estado(p, 10000) };
  },
  async salir_en_una_pestana_cierra_todas(nav) {
    const ctx = await nav.newContext(); const p = await ctx.newPage();
    await entrar(p);
    const q = await ctx.newPage();
    await q.goto(`${BASE}/cuenta/dashboard`, { waitUntil: 'domcontentloaded' });
    await estado(q, 5000);
    await p.getByRole('button', { name: /cerrar sesi/i }).first().click();
    const confirmar = p.locator('.swal2-confirm');
    if (await confirmar.waitFor({ state: 'visible', timeout: 4000 }).then(() => true).catch(() => false)) await confirmar.click();
    return { esperado: 'fuera', real: await estado(q, 10000) };
  },
  async sesion_de_la_version_anterior(nav) {
    // Al desplegar, quien tenía la sesión en sessionStorage no debe perderla.
    const ctx = await nav.newContext(); const p = await ctx.newPage();
    await entrar(p);
    const movidas = await p.evaluate(() => {
      const claves = Object.keys(localStorage).filter((k) => k.startsWith('oidc.user:'));
      for (const k of claves) { sessionStorage.setItem(k, localStorage.getItem(k)); localStorage.removeItem(k); }
      return claves.length;
    });
    await p.reload({ waitUntil: 'domcontentloaded' });
    const real = await estado(p, 8000);
    const enLocal = await p.evaluate(() => Object.keys(localStorage).some((k) => k.startsWith('oidc.user:')));
    return { esperado: 'dentro', real: real === 'dentro' && enLocal ? 'dentro' : `${real} (en localStorage: ${enLocal})`, detalle: `${movidas} sesión movida a sessionStorage` };
  },
  async dos_pestanas_renuevan(nav) {
    const ctx = await nav.newContext(); const p = await ctx.newPage();
    await entrar(p);
    const q = await ctx.newPage();
    await q.goto(`${BASE}/cuenta/dashboard`, { waitUntil: 'domcontentloaded' });
    await estado(q, 5000);
    const respuestas = [];
    ctx.on('response', async (r) => {
      if (!r.url().includes('/application/o/token/')) return;
      let error = '';
      try { const j = await r.json(); error = j.error ? j.error : 'tokens emitidos'; } catch { /* sin cuerpo */ }
      respuestas.push(`${r.status()} ${error}`);
    });
    await vencerSesion(p);
    await vencerSesion(q);
    await Promise.all([p.reload({ waitUntil: 'domcontentloaded' }), q.reload({ waitUntil: 'domcontentloaded' })]);
    const [a, b] = await Promise.all([estado(p, 12000), estado(q, 12000)]);
    return { esperado: 'dentro', real: a === 'dentro' && b === 'dentro' ? 'dentro' : `pestaña1=${a} pestaña2=${b}`, detalle: `${respuestas.length} canjes → ${respuestas.join(' | ')}` };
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
      console.log(`${ok ? 'VERDE' : 'ROJO '} ${nombre.padEnd(28)} esperado=${r.esperado} real=${r.real}${r.detalle ? ` (${r.detalle})` : ''} ${((Date.now() - inicio) / 1000).toFixed(1)}s`);
    } catch (e) {
      rojos++;
      console.log(`ERROR ${nombre.padEnd(28)} ${e.message.split('\n')[0]}`);
    }
  }
  await nav.close();
  process.exit(rojos ? 1 : 0);
})();
