// Bulk imports in the browser, with a real login, WITHOUT writing anything: it goes
// as far as the preview (dry-run) of both imports and checks that the
// screen says what the server is going to do. It neither imports nor posts.
//
//   · Productos → «Cargue masivo»: new / updates / unchanged / error,
//     mandatory target for the opening stock, stock of an existing product that is not applied.
//   · Goods receipts: the operation (initial / add / replace /
//     adjustment) is mandatory and the table shows how each row ends up.
//
// When done it verifies against Mongo that no document changed.
//
// Usage (native stack up: admin :3001, api :6010, Authentik :9000):
//   node bulk-imports.js
const fs = require('fs');
const os = require('os');
const path = require('path');
const { execFileSync } = require('child_process');
const { chromium } = require('playwright-core');
const { completeLogin } = require('./authentik');
const ExcelJS = require(path.resolve(__dirname, '../../../admin-panel/node_modules/exceljs'));

const secrets = Object.fromEntries(fs.readFileSync(path.resolve(__dirname, '../../../auth-poc/.poc-secrets.env'), 'utf8')
  .split('\n').filter((l) => l.includes('=') && !l.startsWith('#')).map((l) => [l.slice(0, l.indexOf('=')), l.slice(l.indexOf('=') + 1).trim()]));
const ADMIN = 'http://localhost:3001';
const AUTHENTIK = 'http://localhost:9000';
const BASE = process.env.MONGO_DB || 'glamour';

const mongo = (js) => JSON.parse(execFileSync('mongosh', ['--quiet', BASE, '--eval', `print(JSON.stringify(${js}))`], { encoding: 'utf8' }));
const counts = () => mongo(`({products: db.products.countDocuments({}), inventory: db.branchstocks.countDocuments({}), kardex: db.stockmovements.countDocuments({}), loads: db.inventory_loads.countDocuments({}), importLog: db.product_imports.countDocuments({}), barcodes: db.barcode_lookup.countDocuments({}), units: db.branchstocks.aggregate([{$group:{_id:null,n:{$sum:"$stock"}}}]).toArray()[0].n})`);

const failures = [];
const check = (ok, what) => { console.log(`${ok ? '  ✔' : '  ✘'} ${what}`); if (!ok) failures.push(what); };

async function workbook(sheets) {
  const wb = new ExcelJS.Workbook();
  for (const [name, rows] of Object.entries(sheets)) wb.addWorksheet(name).addRows(rows);
  const filePath = path.join(fs.mkdtempSync(path.join(os.tmpdir(), 'bulk-import-')), 'bulk-import.xlsx');
  await wb.xlsx.writeFile(filePath);
  return filePath;
}

const choose = async (p, label, value) => {
  await p.getByRole('combobox', { name: label }).click();
  await p.locator(`.adm-opt-panel [data-valor="${value}"]`).click();
};

// Navigates inside the SPA (without reloading the page).
const go = (p, route) => p.evaluate((r) => { window.history.pushState({}, '', r); window.dispatchEvent(new PopStateEvent('popstate')); }, route);

(async () => {
  // A real product with a single shade (or no shades), with inventory in both branches.
  const ref = mongo(`(() => { const p = db.products.aggregate([{$match:{active:true,$expr:{$lte:[{$size:{$ifNull:["$shades",[]]}},1]}}},{$lookup:{from:"branchstocks",localField:"_id",foreignField:"product",as:"bs"}},{$match:{"bs.1":{$exists:true}}},{$limit:1}]).toArray()[0]; return {sku:p.productCode,name:p.name,price:p.price,brand:db.brands.findOne({_id:p.brandId}).name,category:db.categories.findOne({_id:p.category}).name,s1:p.bs.find(x=>x.branch=="sucursal-1").stock}; })()`);
  const before = counts();
  console.log(`Reference: ${ref.sku} (${ref.name}) · sucursal-1 = ${ref.s1}`);

  const nav = await chromium.launch({ executablePath: '/usr/sbin/google-chrome', headless: true });
  const p = await (await nav.newContext()).newPage();
  const writes = [];
  p.on('request', (r) => {
    const u = r.url();
    if (r.method() === 'GET' || !/\/api\/v1\//.test(u)) return;
    const dry = /dryRun=true/.test(u) || /inventory-loads\/validate/.test(u) || /\/auth\//.test(u);
    if (!dry) writes.push(`${r.method()} ${u}`);
  });

  await p.goto(`${ADMIN}/admin/login`, { waitUntil: 'domcontentloaded' });
  await p.getByRole('button', { name: /iniciar|continuar|entrar|authentik/i }).first().click();
  await p.waitForURL((u) => u.origin === AUTHENTIK, { timeout: 30000 });
  await completeLogin(p, secrets.ADMIN_EMAIL || secrets.ADMIN_USERNAME, secrets.ADMIN_PASSWORD);
  await p.waitForURL((u) => u.origin !== AUTHENTIK, { timeout: 60000 });
  // The panel asks whether to save the login when coming back from Authentik.
  const justThisOnce = p.getByRole('button', { name: 'Solo esta vez' });
  if (await justThisOnce.waitFor({ timeout: 8000 }).then(() => true).catch(() => false)) await justThisOnce.click();
  await p.waitForFunction(() => location.pathname.startsWith('/admin') && location.pathname !== '/admin/login' && !location.pathname.includes('callback'), null, { timeout: 30000 })
    .catch(async (e) => { console.error('after the login it stayed on', p.url(), '\n', (await p.locator('body').innerText()).slice(0, 400)); throw e; });

  // ── Product bulk import ────────────────────────────────────────────────
  console.log('\nProduct bulk import (preview)');
  const products = await workbook({
    Productos: [
      ['codigo', 'nombre', 'descripcion', 'marca', 'categoria', 'precio', 'precioComparacion', 'costo', 'stock', 'activo'],
      ['E2E-NUEVO-1', 'Producto nuevo E2E', 'Prueba', ref.brand, ref.category, 15000, '', 7000, 12, 'sí'],
      [ref.sku.toLowerCase(), ref.name, '', ref.brand, ref.category, ref.price + 1000, '', '', 999, ''],
      ['E2E-MALO-1', 'Marca que no existe', '', 'MARCA-FANTASMA', ref.category, 1000, '', '', 0, ''],
      ['E2E-MALO-2', 'Stock con texto', '', ref.brand, ref.category, 1000, '', '', 'muchos', ''],
      ['e2e-nuevo-1', 'Repetido en el archivo', '', ref.brand, ref.category, 1000, '', '', 5, ''],
    ],
  });
  await go(p, '/admin/productos');
  await p.getByRole('button', { name: /cargue masivo|importar/i }).first().click();
  const modal = p.getByRole('dialog');
  await modal.locator('input[type="file"]').setInputFiles(products);
  await modal.getByRole('button', { name: 'Validar archivo' }).click();
  await modal.locator('tbody tr').first().waitFor({ timeout: 30000 });
  let text = await modal.innerText();
  check(/elige arriba a dónde van/i.test(text), 'without a stock target, it asks for one');
  check(await modal.getByRole('button', { name: /^Importar \d+ producto/ }).isDisabled(), 'without a target, the Import button is blocked');

  await choose(p, 'Destino del stock inicial', 'sucursal:sucursal-2');
  await modal.locator('[data-resumen-stock]').filter({ hasText: 'Entran' }).waitFor({ timeout: 30000 });
  text = await modal.innerText();
  const row = async (code) => (await modal.locator('tbody tr').filter({ hasText: code }).first().innerText()).replace(/\s+/g, ' ');
  check(/NUEVO/i.test(await row('E2E-NUEVO-1')), 'the SKU that does not exist shows up as New');
  const existing = await row(ref.sku.toUpperCase());
  check(/ACTUALIZA/i.test(existing) && /precio/.test(existing), 'the existing SKU (in lower case) shows up as Updates and only the price changes');
  check(/no se aplica/.test(existing), "it says the file's stock (999) is not applied to the existing one");
  const stockSummary = (await modal.locator('[data-resumen-stock]').innerText()).replace(/\s+/g, ' ');
  check(/Entran 12 unidad/.test(stockSummary) && /GUATEQUE: 12/.test(stockSummary) && !/GARAGOA/.test(stockSummary),
    `the new product's 12 units go to GUATEQUE, not split («${stockSummary.slice(0, 90)}»)`);
  check(/MARCA-FANTASMA.*no existe/.test(text), 'reports the nonexistent brand with its row');
  check(/fila 5: stock inválido/.test(text), 'reports the stock with text (does not read it as 0)');
  check(/fila 6: el producto .* ya viene en la fila 2/.test(text), 'reports the SKU repeated inside the file');
  check(/3 fila\(s\) con error/.test(text), 'counts 3 rows with errors');
  check(await modal.getByRole('button', { name: /^Importar 2 productos/ }).isEnabled(), 'with a target chosen, it lets the 2 valid ones be imported');
  await modal.getByRole('button', { name: 'Cancelar' }).click();

  // ── Goods receipts ─────────────────────────────────────────────────────
  console.log('\nStock bulk import (preview)');
  const stock = await workbook({
    Cargue: [
      ['sku', 'cantidad', 'costoUnitario', 'tono'],
      [ref.sku, ref.s1 + 3, 5000, ''],
      ['NO-EXISTE-E2E', 4, 100, ''],
      [ref.sku.toUpperCase() + '-X', 'dos', 100, ''],
    ],
  });
  await go(p, '/admin/inventario/carga');
  await choose(p, 'Sucursal de destino', 'sucursal-1');
  const next = p.getByRole('button', { name: /siguiente|continuar/i }).first();
  await next.click();
  await p.waitForTimeout(600);
  check(await p.locator('[data-operacion="reemplazar"]').isVisible(), 'without choosing an operation it does not get past the first step');
  await p.locator('[data-operacion="reemplazar"]').click();
  await next.click();
  await p.locator('input[type="file"][accept*=".xlsx"]').first().setInputFiles(stock);
  await p.locator('tbody tr').filter({ hasText: ref.sku }).first().waitFor({ timeout: 30000 });
  const line = (await p.locator('tbody tr').filter({ hasText: ref.sku }).first().innerText()).replace(/\s+/g, ' ');
  check(line.includes(`${ref.s1 + 3} (+3)`), `replace: the row shows it ends up at ${ref.s1 + 3} (+3) starting from ${ref.s1}`);
  text = await p.locator('body').innerText();
  check(/SKU no encontrado|no existe en el catálogo/i.test(text), 'the nonexistent SKU ends up in error');
  check(/Cantidad ilegible/i.test(text) || /no es un número/i.test(text), 'the quantity with text ends up in error (not as 0)');

  await nav.close();

  const after = counts();
  console.log('\nDatabase');
  check(JSON.stringify(before) === JSON.stringify(after), `no document or unit changed (${JSON.stringify(after)})`);
  check(writes.length === 0, `the browser made no write request${writes.length ? `: ${writes.join(', ')}` : ''}`);

  console.log(failures.length ? `\nRED — ${failures.length} check(s) failed` : '\nGREEN');
  process.exit(failures.length ? 1 : 0);
})().catch((e) => { console.error(e); process.exit(1); });

