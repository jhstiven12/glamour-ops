// SOLO LECTURA: quién tiene qué rol y qué permisos en el sistema (Mongo).
// Uso: mongosh --quiet "<uri>/glamour" ops/tests/auditoria_accesos_lectura.js
// No imprime correos completos ni credenciales. No modifica nada.
// Se cruza a mano con auditoria_accesos_authentik.py (grupos del IdP).
const tapar = (e) => (e || "").replace(/^(.{2}).*@/, "$1***@");
const r = {};
r.usuariosPorRol = db.users.aggregate([{ $group: { _id: { rol: "$role", activo: "$active" }, n: { $sum: 1 } } }, { $sort: { "_id.rol": 1 } }]).toArray();
// Personal: el rol que vale es el MENOR entre este y el grupo de Authentik.
r.personal = db.users.find({ role: { $ne: "client" } }).toArray().map((u) => ({
  nombre: u.name, correo: tapar(u.email), rol: u.role, activo: u.active, sucursal: u.branch || null,
  identidad: u.externalId || "SIN IDENTIDAD (no puede entrar)", actualizado: u.updatedAt,
}));
r.operadoresSinSucursal = db.users.find({ role: "operator", active: true, $or: [{ branch: null }, { branch: "" }, { branch: { $exists: false } }] }).toArray().map((u) => tapar(u.externalId || u.email));
r.personalSinIdentidad = db.users.countDocuments({ role: { $ne: "client" }, $or: [{ externalId: null }, { externalId: { $exists: false } }] });
r.nombresDePersonalRepetidos = db.users.aggregate([{ $match: { role: { $ne: "client" }, active: true } }, { $group: { _id: { $toLower: "$name" }, n: { $sum: 1 }, cuentas: { $push: "$externalId" } } }, { $match: { n: { $gt: 1 } } }]).toArray();
const marcados = (p) => Object.entries(p || {}).filter(([, v]) => v === true).map(([k]) => k);
r.cajeros = db.pos_cashiers.find({}).toArray().map((c) => ({
  usuario: c.username, nombre: c.name, rol: c.role, activo: c.active, sucursal: c.branch || null,
  permisos: marcados(c.permissions), ultimoIngreso: c.lastLogin || null,
}));
// Desde API v1.6 los permisos del cajero son SOLO los marcados en el panel.
// Estos cajeros activos dejarán de poder abrir/cerrar caja y anotar
// movimientos si no se les marca «Abrir/Cerrar caja» antes de desplegar:
r.cajerosActivosSinPermisoDeCaja = db.pos_cashiers.find({ active: true, role: "cashier", "permissions.openCloseBox": { $ne: true } }).toArray().map((c) => `${c.username} (${c.branch || "sin sucursal"})`);
r.cajerosConRolElevado = db.pos_cashiers.find({ role: { $ne: "cashier" } }).toArray().map((c) => `${c.username}: ${c.role}${c.active ? "" : " (inactivo)"}`);
r.cajerosActivosSinSucursal = db.pos_cashiers.find({ active: true, role: "cashier", $or: [{ branch: null }, { branch: "" }, { branch: { $exists: false } }] }).toArray().map((c) => c.username);
r.cajerosInactivosConCredencialDeCaja = db.pos_cashiers.aggregate([{ $match: { active: false } }, { $lookup: { from: "pos_cashier_app_passwords", localField: "_id", foreignField: "cashierId", as: "cred" } }, { $match: { "cred.0": { $exists: true } } }, { $project: { username: 1 } }]).toArray().map((c) => c.username);
r.credencialesDeCajaSinCajero = db.pos_cashier_app_passwords.aggregate([{ $lookup: { from: "pos_cashiers", localField: "cashierId", foreignField: "_id", as: "c" } }, { $match: { c: { $size: 0 } } }, { $project: { username: 1 } }]).toArray().map((c) => c.username);
printjson(r);
