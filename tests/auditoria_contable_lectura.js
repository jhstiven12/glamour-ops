// Diagnóstico contable de SOLO LECTURA para producción (no modifica nada).
//   mongosh --quiet "<uri>/glamour" auditoria_contable_lectura.js
// Todo lo que no salga en 0 o [] se reporta; no se corrige en el servidor.

const duplicados = db.vouchers.aggregate([
  { $match: { status: 'active', 'source.id': { $type: 'string' } } },
  { $group: { _id: { tipo: '$source.type', id: '$source.id' }, n: { $sum: 1 }, folios: { $push: { tipo: '$type', consecutivo: '$consecutive' } } } },
  { $match: { n: { $gt: 1 } } },
]).toArray();
print('origenes_asentados_mas_de_una_vez:', duplicados.length);
duplicados.slice(0, 20).forEach((d) => print('  ', JSON.stringify(d)));

const indice = db.vouchers.getIndexes().some((i) => i.name === 'origen_vigente_unico');
print('indice_origen_vigente_unico:', indice ? 'presente' : 'AUSENTE (normal antes de desplegar 1.9; después indica duplicados)');

const vigentes = new Set(db.vouchers.distinct('source.id', { 'source.type': 'pos_deposit', status: 'active' }));
const conAsiento = (id) => [...vigentes].some((s) => s === id || s.startsWith(id + '-'));
const porEstado = {};
const aprobadasSinAsiento = [];
const sinAprobarEnBanco = [];
db.pos_consignaciones.find({}, { status: 1, montoConsignado: 1, branch: 1 }).forEach((c) => {
  porEstado[c.status] = (porEstado[c.status] || 0) + 1;
  const tiene = conAsiento(String(c._id));
  if (c.status === 'verificada' && !tiene) aprobadasSinAsiento.push(String(c._id));
  if ((c.status === 'pendiente' || c.status === 'rechazada') && tiene) sinAprobarEnBanco.push(String(c._id));
});
print('consignaciones_por_estado:', JSON.stringify(porEstado));
print('consignaciones_aprobadas_sin_asiento:', JSON.stringify(aprobadasSinAsiento));
print('consignaciones_sin_aprobar_que_suman_en_banco:', JSON.stringify(sinAprobarEnBanco));

const descuadrados = db.vouchers.aggregate([
  { $project: { type: 1, consecutive: 1, d: { $sum: '$lines.debit' }, c: { $sum: '$lines.credit' } } },
  { $match: { $expr: { $gt: [{ $abs: { $subtract: ['$d', '$c'] } }, 0.01] } } },
]).toArray();
print('comprobantes_descuadrados:', descuadrados.length);

print('eventos_contables_atascados:', db.eventos_pendientes.countDocuments({ estado: { $ne: 'completado' }, intentos: { $gte: 5 } }));
print('cuentas_bancarias_activas:', db.bank_accounts.countDocuments({ active: true }),
  '| con punto de venta:', db.bank_accounts.countDocuments({ active: true, 'sucursales.0': { $exists: true } }),
  '| principal:', db.bank_accounts.countDocuments({ active: true, principal: true }));
