// READ-ONLY accounting diagnostic for production (it modifies nothing).
//   mongosh --quiet "<uri>/glamour" accounting_audit_readonly.js
// Anything that does not come out as 0 or [] is reported; it is not fixed on the server.

const duplicates = db.vouchers.aggregate([
  { $match: { status: 'active', 'source.id': { $type: 'string' } } },
  { $group: { _id: { tipo: '$source.type', id: '$source.id' }, n: { $sum: 1 }, folios: { $push: { tipo: '$type', consecutivo: '$consecutive' } } } },
  { $match: { n: { $gt: 1 } } },
]).toArray();
print('origenes_asentados_mas_de_una_vez:', duplicates.length);
duplicates.slice(0, 20).forEach((d) => print('  ', JSON.stringify(d)));

const hasIndex = db.vouchers.getIndexes().some((i) => i.name === 'origen_vigente_unico');
print('indice_origen_vigente_unico:', hasIndex ? 'presente' : 'AUSENTE (normal antes de desplegar 1.9; después indica duplicados)');

const activeSources = new Set(db.vouchers.distinct('source.id', { 'source.type': 'pos_deposit', status: 'active' }));
const hasJournalEntry = (id) => [...activeSources].some((s) => s === id || s.startsWith(id + '-'));
const byStatus = {};
const approvedWithoutEntry = [];
const unapprovedInBank = [];
db.pos_consignaciones.find({}, { status: 1, montoConsignado: 1, branch: 1 }).forEach((c) => {
  byStatus[c.status] = (byStatus[c.status] || 0) + 1;
  const posted = hasJournalEntry(String(c._id));
  if (c.status === 'verificada' && !posted) approvedWithoutEntry.push(String(c._id));
  if ((c.status === 'pendiente' || c.status === 'rechazada') && posted) unapprovedInBank.push(String(c._id));
});
print('consignaciones_por_estado:', JSON.stringify(byStatus));
print('consignaciones_aprobadas_sin_asiento:', JSON.stringify(approvedWithoutEntry));
print('consignaciones_sin_aprobar_que_suman_en_banco:', JSON.stringify(unapprovedInBank));

const unbalanced = db.vouchers.aggregate([
  { $project: { type: 1, consecutive: 1, d: { $sum: '$lines.debit' }, c: { $sum: '$lines.credit' } } },
  { $match: { $expr: { $gt: [{ $abs: { $subtract: ['$d', '$c'] } }, 0.01] } } },
]).toArray();
print('comprobantes_descuadrados:', unbalanced.length);

print('eventos_contables_atascados:', db.eventos_pendientes.countDocuments({ estado: { $ne: 'completado' }, intentos: { $gte: 5 } }));
print('cuentas_bancarias_activas:', db.bank_accounts.countDocuments({ active: true }),
  '| con punto de venta:', db.bank_accounts.countDocuments({ active: true, 'sucursales.0': { $exists: true } }),
  '| principal:', db.bank_accounts.countDocuments({ active: true, principal: true }));
