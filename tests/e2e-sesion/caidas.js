// ¿Sobrevive la sesión del admin a lo que pasa en la vida real? Un 502 de la
// API, el wifi que se cae justo al renovar, el equipo que despierta de la
// suspensión, dos pestañas renovando a la vez… y, de control, que un refresh
// revocado SÍ cierre la sesión. Cada escenario entra de cero por Authentik.
//
// Uso (stack nativo arriba: admin :3001, API, Authentik):
//   node caidas.js                    todos los escenarios
//   node caidas.js dos_pestanas_renuevan api_me_sin_red
// Credenciales: auth-poc/.poc-secrets.env (no se imprimen).
const fs = require('fs');
const path = require('path');
const { chromium } = require('playwright-core');

const secretos = Object.fromEntries(fs.readFileSync(path.resolve(__dirname, '../../../auth-poc/.poc-secrets.env'), 'utf8')
  .split('\n').filter((l) => l.includes('=') && !l.startsWith('#')).map((l) => [l.slice(0, l.indexOf('=')), l.slice(l.indexOf('=') + 1).trim()]));
const BASE = 'http://localhost:3001';
const TOKEN = '**/application/o/token/**';
const esperar = (ms) => new Promise((r) => setTimeout(r, ms));

async function entrarSinResponder(pagina) {
  await pagina.goto(`${BASE}/admin/login`, { waitUntil: 'domcontentloaded' });
  await pagina.getByRole('button', { name: /iniciar|continuar|entrar|authentik/i }).first().click();
  await pagina.waitForURL(/localhost:9000/, { timeout: 30000 });
  await pagina.locator('input[name="uidField"]').fill(secretos.ADMIN_EMAIL || secretos.ADMIN_USERNAME);
  await pagina.locator('button[type="submit"]').first().click();
  const clave = pagina.locator('ak-stage-password input[name="password"]');
  await clave.waitFor({ state: 'visible', timeout: 30000 });
  await clave.fill(secretos.ADMIN_PASSWORD);
  await clave.press('Enter');
  await pagina.waitForURL((u) => u.origin === BASE && !/callback|login/.test(u.pathname), { timeout: 60000 });
  await pagina.getByRole('button', { name: 'Sí, guardar' }).waitFor({ state: 'visible', timeout: 20000 });
}

async function entrar(pagina, recordar) {
  await pagina.goto(`${BASE}/admin/login`, { waitUntil: 'domcontentloaded' });
  await pagina.getByRole('button', { name: /iniciar|continuar|entrar|authentik/i }).first().click();
  await pagina.waitForURL(/localhost:9000/, { timeout: 30000 });
  await pagina.locator('input[name="uidField"]').fill(secretos.ADMIN_EMAIL || secretos.ADMIN_USERNAME);
  await pagina.locator('button[type="submit"]').first().click();
  const clave = pagina.locator('ak-stage-password input[name="password"]');
  await clave.waitFor({ state: 'visible', timeout: 30000 });
  await clave.fill(secretos.ADMIN_PASSWORD);
  await clave.press('Enter');
  await pagina.waitForURL((u) => u.origin === BASE && !/callback|login/.test(u.pathname), { timeout: 60000 });
  const boton = pagina.getByRole('button', { name: recordar ? 'Sí, guardar' : 'Solo esta vez' });
  await boton.waitFor({ state: 'visible', timeout: 20000 });
  await boton.click();
  await pagina.locator('.swal2-container').waitFor({ state: 'detached', timeout: 10000 }).catch(() => {});
}

// 'dentro' si el panel está montado con el usuario; 'fuera' si terminó en el login.
async function estado(pagina, ms = 8000) {
  const limite = Date.now() + ms;
  let ultimo = 'indefinido';
  while (Date.now() < limite) {
    const url = new URL(pagina.url());
    if (url.pathname.startsWith('/admin/login')) ultimo = 'fuera';
    else if (await pagina.locator('[aria-label="Menú de usuario"]').count()) ultimo = 'dentro';
    await esperar(250);
  }
  return ultimo;
}

async function vencerTokenGuardado(pagina) {
  return pagina.evaluate(() => {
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
    return n;
  });
}

const ESCENARIOS = {
  async recargar(nav) {
    const ctx = await nav.newContext(); const p = await ctx.newPage();
    await entrar(p, false);
    await p.reload({ waitUntil: 'domcontentloaded' });
    return { esperado: 'dentro', real: await estado(p) };
  },
  async reabrir_recordada(nav) {
    const ctx = await nav.newContext(); const p = await ctx.newPage();
    await entrar(p, true);
    const guardado = await ctx.storageState();
    await ctx.close();
    const otro = await nav.newContext({ storageState: guardado }); const q = await otro.newPage();
    await q.goto(`${BASE}/admin`, { waitUntil: 'domcontentloaded' });
    return { esperado: 'dentro', real: await estado(q, 12000) };
  },
  async pestana_nueva_recordada(nav) {
    const ctx = await nav.newContext(); const p = await ctx.newPage();
    await entrar(p, true);
    const q = await ctx.newPage();
    await q.goto(`${BASE}/admin/productos`, { waitUntil: 'domcontentloaded' });
    return { esperado: 'dentro', real: await estado(q, 12000) };
  },
  async api_me_falla_un_momento(nav) {
    const ctx = await nav.newContext(); const p = await ctx.newPage();
    await entrar(p, true);
    let fallas = 0;
    await p.route('**/auth/me', (r) => (fallas++ < 1 ? r.fulfill({ status: 502, body: '{"message":"Bad Gateway"}' }) : r.continue()));
    await p.evaluate(() => window.dispatchEvent(new Event('focus')));
    return { esperado: 'dentro', real: await estado(p), detalle: `/auth/me falló ${fallas} vez` };
  },
  async api_me_sin_red(nav) {
    const ctx = await nav.newContext(); const p = await ctx.newPage();
    await entrar(p, true);
    let fallas = 0;
    await p.route('**/auth/me', (r) => (fallas++ < 1 ? r.abort('internetdisconnected') : r.continue()));
    await p.evaluate(() => window.dispatchEvent(new Event('focus')));
    return { esperado: 'dentro', real: await estado(p), detalle: `/auth/me sin red ${fallas} vez` };
  },
  async renovar_con_red_caida(nav) {
    // Equipo que despierta de la suspensión: el token venció y la red aún no vuelve.
    const ctx = await nav.newContext(); const p = await ctx.newPage();
    await entrar(p, true);
    await vencerTokenGuardado(p);
    let fallas = 0;
    await p.route(TOKEN, (r) => (fallas++ < 1 ? r.abort('internetdisconnected') : r.continue()));
    await p.reload({ waitUntil: 'domcontentloaded' });
    await esperar(3000);
    await p.evaluate(() => window.dispatchEvent(new Event('online')));
    return { esperado: 'dentro', real: await estado(p, 12000), detalle: `token sin red ${fallas} vez` };
  },
  async renovar_normal(nav) {
    const ctx = await nav.newContext(); const p = await ctx.newPage();
    await entrar(p, true);
    await vencerTokenGuardado(p);
    await p.reload({ waitUntil: 'domcontentloaded' });
    return { esperado: 'dentro', real: await estado(p, 10000) };
  },
  async renovacion_automatica_con_red_caida(nav) {
    // El temporizador de oidc-client-ts renueva 60 s antes de vencer; la red falla justo entonces.
    const ctx = await nav.newContext(); const p = await ctx.newPage();
    await entrar(p, true);
    await p.evaluate(() => {
      for (const almacen of [localStorage, sessionStorage]) {
        for (let i = 0; i < almacen.length; i++) {
          const k = almacen.key(i);
          if (!k.startsWith('oidc.user:')) continue;
          const u = JSON.parse(almacen.getItem(k));
          u.expires_at = Math.floor(Date.now() / 1000) + 64;
          almacen.setItem(k, JSON.stringify(u));
        }
      }
    });
    let fallas = 0;
    await p.route(TOKEN, (r) => (fallas++ < 1 ? r.abort('internetdisconnected') : r.continue()));
    await p.reload({ waitUntil: 'domcontentloaded' });
    await esperar(9000);
    return { esperado: 'dentro', real: await estado(p, 6000), detalle: `token sin red ${fallas} vez` };
  },
  async refresh_revocado_si_cierra(nav) {
    // Control: si Authentik rechaza el refresh (revocado o vencido), la sesión SÍ debe cerrarse.
    const ctx = await nav.newContext(); const p = await ctx.newPage();
    await entrar(p, true);
    await vencerTokenGuardado(p);
    await p.route(TOKEN, (r) => r.fulfill({ status: 400, contentType: 'application/json', body: JSON.stringify({ error: 'invalid_grant', error_description: 'Revoked refresh token was used' }) }));
    await p.reload({ waitUntil: 'domcontentloaded' });
    return { esperado: 'fuera', real: await estado(p, 10000) };
  },
  async aviso_de_guardar_no_se_descarta(nav) {
    // Cerrar el aviso sin querer (Escape, tocar fuera) contaba como «Solo esta vez».
    const ctx = await nav.newContext(); const p = await ctx.newPage();
    await entrarSinResponder(p);
    await p.keyboard.press('Escape');
    await p.mouse.click(5, 5);
    await esperar(800);
    const sigue = await p.getByRole('button', { name: 'Sí, guardar' }).isVisible();
    return { esperado: 'sigue abierto', real: sigue ? 'sigue abierto' : 'se cerró solo' };
  },
  async guardar_desde_el_menu(nav) {
    // Quien eligió «Solo esta vez» la guarda después desde el menú, sin cerrar sesión.
    const ctx = await nav.newContext(); const p = await ctx.newPage();
    await entrar(p, false);
    await p.getByRole('button', { name: 'Menú de usuario' }).click();
    await p.getByRole('menuitem', { name: /Mantener la sesión en este equipo: no/ }).click();
    await esperar(500);
    const guardado = await ctx.storageState();
    await ctx.close();
    const otro = await nav.newContext({ storageState: guardado }); const q = await otro.newPage();
    await q.goto(`${BASE}/admin`, { waitUntil: 'domcontentloaded' });
    return { esperado: 'dentro', real: await estado(q, 12000) };
  },
  async dos_pestanas_renuevan(nav) {
    const ctx = await nav.newContext(); const p = await ctx.newPage();
    await entrar(p, true);
    const q = await ctx.newPage();
    await q.goto(`${BASE}/admin/productos`, { waitUntil: 'domcontentloaded' });
    await estado(q, 6000);
    let canjes = 0;
    const respuestas = [];
    ctx.on('request', (r) => { if (r.url().includes('/application/o/token/')) canjes++; });
    ctx.on('response', async (r) => {
      if (!r.url().includes('/application/o/token/')) return;
      let error = '';
      try { const j = await r.json(); error = j.error ? `${j.error}: ${j.error_description || ''}` : 'tokens emitidos'; } catch { /* sin cuerpo */ }
      respuestas.push(`${r.status()} ${error}`.slice(0, 90));
    });
    await vencerTokenGuardado(p);
    await Promise.all([p.reload({ waitUntil: 'domcontentloaded' }), q.reload({ waitUntil: 'domcontentloaded' })]);
    const [a, b] = await Promise.all([estado(p, 12000), estado(q, 12000)]);
    return { esperado: 'dentro', real: a === 'dentro' && b === 'dentro' ? 'dentro' : `pestaña1=${a} pestaña2=${b}`, detalle: `${canjes} canjes de refresh → ${respuestas.join(' | ')}` };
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
      console.log(`${ok ? 'VERDE' : 'ROJO '} ${nombre.padEnd(26)} esperado=${r.esperado} real=${r.real}${r.detalle ? ` (${r.detalle})` : ''} ${((Date.now() - inicio) / 1000).toFixed(1)}s`);
    } catch (e) {
      rojos++;
      console.log(`ERROR ${nombre.padEnd(26)} ${e.message.split('\n')[0]}`);
    }
  }
  await nav.close();
  process.exit(rojos ? 1 : 0);
})();
