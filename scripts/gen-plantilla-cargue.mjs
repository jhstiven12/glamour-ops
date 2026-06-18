// Genera la plantilla .xlsx de "Carga de Saldo Inicial de Inventario".
// Usa exceljs del admin-panel. Produce 2 hojas de cargue (única y mixta) +
// instrucciones + sucursales de referencia.
import { createRequire } from 'module';
const require = createRequire(import.meta.url);
const ExcelJS = require('/home/johanhome/Documents/GLAMOUR/admin-panel/node_modules/exceljs/excel.js');

const wb = new ExcelJS.Workbook();
wb.creator = 'GLAMOUR';
wb.created = new Date();

const HEADER_FILL = { type: 'pattern', pattern: 'solid', fgColor: { argb: 'FF1A73E8' } };
const HEADER_FONT = { color: { argb: 'FFFFFFFF' }, bold: true };

function styleHeader(row) {
  row.eachCell((c) => { c.fill = HEADER_FILL; c.font = HEADER_FONT; c.alignment = { vertical: 'middle' }; });
  row.height = 22;
}

// ── Hoja 1: Cargue (sucursal única) ──
const s1 = wb.addWorksheet('Cargue');
s1.columns = [
  { header: 'sku', key: 'sku', width: 16 },
  { header: 'cantidad', key: 'cantidad', width: 12 },
  { header: 'costoUnitario', key: 'costoUnitario', width: 16 },
  { header: 'ubicacion', key: 'ubicacion', width: 14 },
  { header: 'lote', key: 'lote', width: 12 },
  { header: 'vencimiento', key: 'vencimiento', width: 14 },
  { header: 'tono', key: 'tono', width: 16 },
];
styleHeader(s1.getRow(1));
s1.addRow({ sku: 'LAB-001', cantidad: 24, costoUnitario: 9000, ubicacion: 'A-01', lote: 'L2406', vencimiento: '2026-12-31', tono: '' });
s1.addRow({ sku: 'PER-010', cantidad: 6, costoUnitario: 38000, ubicacion: 'B-03', lote: '', vencimiento: '', tono: '' });
s1.addRow({ sku: 'SOM-005', cantidad: 10, costoUnitario: 15000, ubicacion: '', lote: '', vencimiento: '', tono: 'Bronce' });

// ── Hoja 2: Cargue mixto (columna sucursal) ──
const s2 = wb.addWorksheet('Cargue_Mixto');
s2.columns = [
  { header: 'sucursal', key: 'sucursal', width: 14 },
  { header: 'sku', key: 'sku', width: 16 },
  { header: 'cantidad', key: 'cantidad', width: 12 },
  { header: 'costoUnitario', key: 'costoUnitario', width: 16 },
  { header: 'ubicacion', key: 'ubicacion', width: 14 },
  { header: 'lote', key: 'lote', width: 12 },
  { header: 'vencimiento', key: 'vencimiento', width: 14 },
  { header: 'tono', key: 'tono', width: 16 },
];
styleHeader(s2.getRow(1));
s2.addRow({ sucursal: 'centro', sku: 'LAB-001', cantidad: 20, costoUnitario: 9000, ubicacion: 'A-01' });
s2.addRow({ sucursal: 'norte', sku: 'LAB-001', cantidad: 4, costoUnitario: 9000, ubicacion: 'A-01' });
s2.addRow({ sucursal: 'norte', sku: 'PER-010', cantidad: 6, costoUnitario: 38000 });

// ── Hoja 3: Instrucciones ──
const s3 = wb.addWorksheet('Instrucciones');
s3.getColumn(1).width = 100;
const ins = [
  'CARGA DE SALDO INICIAL DE INVENTARIO — Instrucciones',
  '',
  '1. Esta plantilla SOLO asigna/actualiza cantidades de productos YA EXISTENTES. No crea productos.',
  '2. Usa la hoja "Cargue" si todo el cargue va a UNA sola sucursal (la eliges en el formulario).',
  '3. Usa la hoja "Cargue_Mixto" si cada fila va a una sucursal distinta (columna "sucursal" obligatoria).',
  '4. Sube SOLO una de las dos hojas según el modo elegido.',
  '',
  'COLUMNAS:',
  '  sku            (obligatorio) Código del producto o código de barras. Si no existe => fila con error.',
  '  cantidad       (obligatorio) Entero mayor que 0.',
  '  costoUnitario  (obligatorio en COMPRA; opcional en saldo inicial) Numero >= 0.',
  '  ubicacion      (opcional) Bodega/ubicacion dentro de la sucursal.',
  '  lote           (opcional) Lote.',
  '  vencimiento    (opcional) Fecha AAAA-MM-DD.',
  '  tono           (opcional) Nombre del tono, si el producto maneja tonos.',
  '  sucursal       (solo hoja mixta, obligatorio) slug de la sucursal: ver hoja "Sucursales".',
  '',
  'VALIDACION: las filas con SKU inexistente, cantidad invalida o sucursal sin permiso se marcan en rojo',
  'y no se aplican. Corrige o eliminalas antes de confirmar.',
];
ins.forEach((t, i) => {
  const cell = s3.getCell(`A${i + 1}`);
  cell.value = t;
  if (i === 0) cell.font = { bold: true, size: 14, color: { argb: 'FF1A73E8' } };
  if (t.endsWith(':')) cell.font = { bold: true };
});

// ── Hoja 4: Sucursales (referencia; reemplazar con las reales del negocio) ──
const s4 = wb.addWorksheet('Sucursales');
s4.columns = [
  { header: 'slug', key: 'slug', width: 16 },
  { header: 'nombre', key: 'nombre', width: 28 },
];
styleHeader(s4.getRow(1));
s4.addRow({ slug: 'centro', nombre: 'Sucursal Centro (ejemplo)' });
s4.addRow({ slug: 'norte', nombre: 'Sucursal Norte (ejemplo)' });

const out = 'docs/plantillas/cargue-inventario-plantilla.xlsx';
await wb.xlsx.writeFile(out);
console.log('Plantilla generada:', out);
