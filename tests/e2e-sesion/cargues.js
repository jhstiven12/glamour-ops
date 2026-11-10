// Cargues masivos en el navegador, con login real, SIN escribir nada: llega
// hasta la vista previa (dry-run) de los dos cargues y comprueba que la
// pantalla dice lo que el servidor va a hacer. No importa ni legaliza.
//
//   · Productos → «Cargue masivo»: nuevo / actualiza / sin cambios / error,
//     destino del stock inicial obligatorio, stock de un existente que no se aplica.
//   · Entradas de Mercancía: la operación (inicial / sumar / reemplazar /
//     ajuste) es obligatoria y la tabla muestra cómo queda cada fila.
//
// Al terminar verifica contra Mongo que no cambió ningún documento.
//
// Uso (stack nativo arriba: admin :3001, api :6010, Authentik :9000):
//   node cargues.js
const fs = require('fs');
const os = require('os');
const path = require('path');
const { execFileSync } = require('child_process');
const { chromium } = require('playwright-core');
const { completarLogin } = require('./authentik');
const ExcelJS = require(path.resolve(__dirname, '../../../admin-panel/node_modules/exceljs'));

const secretos = Object.fromEntries(fs.readFileSync(path.resolve(__dirname, '../../../auth-poc/.poc-secrets.env'), 'utf8')
  .split('\n').filter((l) => l.includes('=') && !l.startsWith('#')).map((l) => [l.slice(0, l.indexOf('=')), l.slice(l.indexOf('=') + 1).trim()]));
const ADMIN = 'http://localhost:3001';
const AUTHENTIK = 'http://localhost:9000';
const BASE = process.env.MONGO_DB || 'glamour';

const mongo = (js) => JSON.parse(execFileSync('mongosh', ['--quiet', BASE, '--eval', `print(JSON.stringify(${js}))`], { encoding: 'utf8' }));
const conteos = () => mongo(`({productos: db.products.countDocuments({}), inventario: db.branchstocks.countDocuments({}), kardex: db.stockmovements.countDocuments({}), cargues: db.inventory_loads.countDocuments({}), bitacora: db.product_imports.countDocuments({}), codigos: db.barcode_lookup.countDocuments({}), unidades: db.branchstocks.aggregate([{$group:{_id:null,n:{$sum:"$stock"}}}]).toArray()[0].n})`);

const fallos = [];
const comprobar = (ok, que) => { console.log(`${ok ? '  ✔' : '  ✘'} ${que}`); if (!ok) fallos.push(que); };

async function libro(hojas) {
  const wb = new ExcelJS.Workbook();
  for (const [nombre, filas] of Object.entries(hojas)) wb.addWorksheet(nombre).addRows(filas);
  const ruta = path.join(fs.mkdtempSync(path.join(os.tmpdir(), 'cargue-')), 'cargue.xlsx');
  await wb.xlsx.writeFile(ruta);
  return ruta;
}

const elegir = async (p, etiqueta, valor) => {
  await p.getByRole('combobox', { name: etiqueta }).click();
  await p.locator(`.adm-opt-panel [data-valor="${valor}"]`).click();
};

// Navega dentro de la SPA (sin recargar la página).
const ir = (p, ruta) => p.evaluate((r) => { window.history.pushState({}, '', r); window.dispatchEvent(new PopStateEvent('popstate')); }, ruta);

(async () => {
  // Un producto real de un solo tono (o sin tonos), con inventario en las dos sucursales.
  const ref = mongo(`(() => { const p = db.products.aggregate([{$match:{active:true,$expr:{$lte:[{$size:{$ifNull:["$shades",[]]}},1]}}},{$lookup:{from:"branchstocks",localField:"_id",foreignField:"product",as:"bs"}},{$match:{"bs.1":{$exists:true}}},{$limit:1}]).toArray()[0]; return {sku:p.productCode,nombre:p.name,precio:p.price,marca:db.brands.findOne({_id:p.brandId}).name,categoria:db.categories.findOne({_id:p.category}).name,s1:p.bs.find(x=>x.branch=="sucursal-1").stock}; })()`);
  const antes = conteos();
  console.log(`Referencia: ${ref.sku} (${ref.nombre}) · sucursal-1 = ${ref.s1}`);

  const nav = await chromium.launch({ executablePath: '/usr/sbin/google-chrome', headless: true });
  const p = await (await nav.newContext()).newPage();
  const escrituras = [];
  p.on('request', (r) => {
    const u = r.url();
    if (r.method() === 'GET' || !/\/api\/v1\//.test(u)) return;
    const seca = /dryRun=true/.test(u) || /inventory-loads\/validate/.test(u) || /\/auth\//.test(u);
    if (!seca) escrituras.push(`${r.method()} ${u}`);
  });

  await p.goto(`${ADMIN}/admin/login`, { waitUntil: 'domcontentloaded' });
  await p.getByRole('button', { name: /iniciar|continuar|entrar|authentik/i }).first().click();
  await p.waitForURL((u) => u.origin === AUTHENTIK, { timeout: 30000 });
  await completarLogin(p, secretos.ADMIN_EMAIL || secretos.ADMIN_USERNAME, secretos.ADMIN_PASSWORD);
  await p.waitForURL((u) => u.origin !== AUTHENTIK, { timeout: 60000 });
  // El panel pregunta si guardar el inicio de sesión al volver de Authentik.
  const soloEstaVez = p.getByRole('button', { name: 'Solo esta vez' });
  if (await soloEstaVez.waitFor({ timeout: 8000 }).then(() => true).catch(() => false)) await soloEstaVez.click();
  await p.waitForFunction(() => location.pathname.startsWith('/admin') && location.pathname !== '/admin/login' && !location.pathname.includes('callback'), null, { timeout: 30000 })
    .catch(async (e) => { console.error('tras el login quedó en', p.url(), '\n', (await p.locator('body').innerText()).slice(0, 400)); throw e; });

  // ── Cargue masivo de productos ─────────────────────────────────────────
  console.log('\nCargue masivo de productos (vista previa)');
  const productos = await libro({
    Productos: [
      ['codigo', 'nombre', 'descripcion', 'marca', 'categoria', 'precio', 'precioComparacion', 'costo', 'stock', 'activo'],
      ['E2E-NUEVO-1', 'Producto nuevo E2E', 'Prueba', ref.marca, ref.categoria, 15000, '', 7000, 12, 'sí'],
      [ref.sku.toLowerCase(), ref.nombre, '', ref.marca, ref.categoria, ref.precio + 1000, '', '', 999, ''],
      ['E2E-MALO-1', 'Marca que no existe', '', 'MARCA-FANTASMA', ref.categoria, 1000, '', '', 0, ''],
      ['E2E-MALO-2', 'Stock con texto', '', ref.marca, ref.categoria, 1000, '', '', 'muchos', ''],
      ['e2e-nuevo-1', 'Repetido en el archivo', '', ref.marca, ref.categoria, 1000, '', '', 5, ''],
    ],
  });
  await ir(p, '/admin/productos');
  await p.getByRole('button', { name: /cargue masivo|importar/i }).first().click();
  const modal = p.getByRole('dialog');
  await modal.locator('input[type="file"]').setInputFiles(productos);
  await modal.getByRole('button', { name: 'Validar archivo' }).click();
  await modal.locator('tbody tr').first().waitFor({ timeout: 30000 });
  let texto = await modal.innerText();
  comprobar(/elige arriba a dónde van/i.test(texto), 'sin destino del stock, lo pide');
  comprobar(await modal.getByRole('button', { name: /^Importar \d+ producto/ }).isDisabled(), 'sin destino, el botón Importar está bloqueado');

  await elegir(p, 'Destino del stock inicial', 'sucursal:sucursal-2');
  await modal.locator('[data-resumen-stock]').filter({ hasText: 'Entran' }).waitFor({ timeout: 30000 });
  texto = await modal.innerText();
  const fila = async (codigo) => (await modal.locator('tbody tr').filter({ hasText: codigo }).first().innerText()).replace(/\s+/g, ' ');
  comprobar(/NUEVO/i.test(await fila('E2E-NUEVO-1')), 'el SKU que no existe sale como Nuevo');
  const existente = await fila(ref.sku.toUpperCase());
  comprobar(/ACTUALIZA/i.test(existente) && /precio/.test(existente), 'el SKU existente (en minúsculas) sale como Actualiza y solo cambia el precio');
  comprobar(/no se aplica/.test(existente), 'dice que el stock del archivo (999) no se aplica al existente');
  const resumenStock = (await modal.locator('[data-resumen-stock]').innerText()).replace(/\s+/g, ' ');
  comprobar(/Entran 12 unidad/.test(resumenStock) && /GUATEQUE: 12/.test(resumenStock) && !/GARAGOA/.test(resumenStock),
    `las 12 unidades del nuevo van a GUATEQUE, no repartidas («${resumenStock.slice(0, 90)}»)`);
  comprobar(/MARCA-FANTASMA.*no existe/.test(texto), 'reporta la marca inexistente con su fila');
  comprobar(/fila 5: stock inválido/.test(texto), 'reporta el stock con texto (no lo lee como 0)');
  comprobar(/fila 6: el producto .* ya viene en la fila 2/.test(texto), 'reporta el SKU repetido dentro del archivo');
  comprobar(/3 fila\(s\) con error/.test(texto), 'cuenta 3 filas con error');
  comprobar(await modal.getByRole('button', { name: /^Importar 2 productos/ }).isEnabled(), 'con destino elegido, deja importar las 2 válidas');
  await modal.getByRole('button', { name: 'Cancelar' }).click();

  // ── Entradas de Mercancía ──────────────────────────────────────────────
  console.log('\nCargue masivo de stock (vista previa)');
  const stock = await libro({
    Cargue: [
      ['sku', 'cantidad', 'costoUnitario', 'tono'],
      [ref.sku, ref.s1 + 3, 5000, ''],
      ['NO-EXISTE-E2E', 4, 100, ''],
      [ref.sku.toUpperCase() + '-X', 'dos', 100, ''],
    ],
  });
  await ir(p, '/admin/inventario/carga');
  await elegir(p, 'Sucursal de destino', 'sucursal-1');
  const siguiente = p.getByRole('button', { name: /siguiente|continuar/i }).first();
  await siguiente.click();
  await p.waitForTimeout(600);
  comprobar(await p.locator('[data-operacion="reemplazar"]').isVisible(), 'sin elegir operación no pasa del primer paso');
  await p.locator('[data-operacion="reemplazar"]').click();
  await siguiente.click();
  await p.locator('input[type="file"][accept*=".xlsx"]').first().setInputFiles(stock);
  await p.locator('tbody tr').filter({ hasText: ref.sku }).first().waitFor({ timeout: 30000 });
  const linea = (await p.locator('tbody tr').filter({ hasText: ref.sku }).first().innerText()).replace(/\s+/g, ' ');
  comprobar(linea.includes(`${ref.s1 + 3} (+3)`), `reemplazar: la fila muestra que queda en ${ref.s1 + 3} (+3) partiendo de ${ref.s1}`);
  texto = await p.locator('body').innerText();
  comprobar(/SKU no encontrado|no existe en el catálogo/i.test(texto), 'el SKU inexistente queda en error');
  comprobar(/Cantidad ilegible/i.test(texto) || /no es un número/i.test(texto), 'la cantidad con texto queda en error (no como 0)');

  await nav.close();

  const despues = conteos();
  console.log('\nBase de datos');
  comprobar(JSON.stringify(antes) === JSON.stringify(despues), `ningún documento ni unidad cambió (${JSON.stringify(despues)})`);
  comprobar(escrituras.length === 0, `el navegador no hizo ninguna petición de escritura${escrituras.length ? `: ${escrituras.join(', ')}` : ''}`);

  console.log(fallos.length ? `\nROJO — ${fallos.length} comprobación(es) fallaron` : '\nVERDE');
  process.exit(fallos.length ? 1 : 0);
})().catch((e) => { console.error(e); process.exit(1); });

