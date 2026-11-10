// Permiso «Abrir/Cerrar caja» para los cajeros activos que no lo tienen.
//
// Hasta API v1.5 ese permiso lo concedía a TODOS el token de Authentik, así que
// los cajeros creados desde el panel (que nacían sin ningún permiso marcado)
// abrían caja igual. Desde v1.6 valen solo los permisos del panel: sin esta
// migración esos cajeros no podrían abrir, cerrar ni anotar movimientos.
// Conserva lo que ya podían hacer; no concede ningún otro permiso.
//
//   Ver qué haría (no escribe):  mongosh --quiet "<uri>/glamour" 2026-11-permiso-caja.js
//   Aplicar:                     mongosh --quiet "<uri>/glamour" --eval "var APLICAR=true" 2026-11-permiso-caja.js
//
// Idempotente. Para deshacer: poner permissions.openCloseBox=false a los
// usuarios que imprime (o desmarcarlo en POS → Cajeros).
const filtro = { active: true, role: "cashier", "permissions.openCloseBox": { $ne: true } };
const afectados = db.pos_cashiers.find(filtro, { username: 1, branch: 1 }).toArray().map((c) => `${c.username} (${c.branch || "sin sucursal"})`);
print("Cajeros activos sin permiso de caja:", afectados.length ? afectados.join(", ") : "ninguno");
if (typeof APLICAR !== "undefined" && APLICAR === true) {
  const r = db.pos_cashiers.updateMany(filtro, { $set: { "permissions.openCloseBox": true, updatedAt: new Date() } });
  print("Actualizados:", r.modifiedCount);
} else {
  print("Simulación: no se cambió nada. Para aplicar, añade --eval \"var APLICAR=true\".");
}
