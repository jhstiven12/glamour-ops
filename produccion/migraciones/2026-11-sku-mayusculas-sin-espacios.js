// SKU heredados en minúsculas o con espacios → mayúsculas y sin espacios.
//
// Desde admin v1.13.1 la ficha de producto escribe el SKU siempre en mayúsculas
// y sin espacios. Los que venían de antes ("Dy2209", "CEPILLO SECADOR") se
// conservaban mientras nadie tocara el campo; esta migración los deja con la
// misma regla. Hace lo mismo que cambiar el SKU desde el panel:
//
//   - el SKU anterior queda en previousProductCodes (sin repetir y al final,
//     para que el [0] siga siendo el original): el escáner, los cargues y el
//     feed de Google/Meta lo siguen resolviendo;
//   - los cargues de inventario en borrador reciben el SKU nuevo;
//   - ventas, compras y kárdex ya registrados NO se tocan: guardan el SKU como
//     foto del momento.
//
// No cambia un producto si el SKU limpio ya lo usa otro producto (sin distinguir
// mayúsculas), es código de barras de otro producto o no cumple el formato:
// lo deja como está y lo lista para resolverlo a mano.
//
//   Ver qué haría (no escribe):  mongosh --quiet "<uri>/glamour" 2026-11-sku-mayusculas-sin-espacios.js
//   Aplicar:                     mongosh --quiet "<uri>/glamour" --eval "var APLICAR=true" 2026-11-sku-mayusculas-sin-espacios.js
//
// Idempotente. Después de aplicar: reindexar la búsqueda (binario `reindex` de
// la imagen de la API) y vaciar la caché del catálogo del POS
// (claves `pos:catalog:*` en Redis).
// Para deshacer un producto: en su ficha, volver a escribir el SKU que aparece
// en «Antes fue».
const aplicar = typeof APLICAR !== "undefined" && APLICAR === true;
const limpiar = (s) => s.replace(/\s+/g, "").toUpperCase();
const FORMATO = /^[\p{Lu}0-9][\p{Lu}0-9._#()-]{1,29}$/u;
const escaparRegex = (s) => s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");

const candidatos = db.products
  .find({ productCode: { $type: "string", $regex: /\s|\p{Ll}/u } }, { productCode: 1, name: 1 })
  .toArray()
  .filter((p) => limpiar(p.productCode) !== p.productCode);

const destinos = {};
candidatos.forEach((p) => { const n = limpiar(p.productCode); destinos[n] = (destinos[n] || 0) + 1; });

let cambiados = 0;
const omitidos = [];
candidatos.forEach((p) => {
  const nuevo = limpiar(p.productCode);
  let motivo = "";
  if (!FORMATO.test(nuevo)) motivo = "no cumple el formato";
  else if (destinos[nuevo] > 1) motivo = "otro producto de esta lista queda con el mismo SKU";
  else {
    const otro = db.products.findOne({ _id: { $ne: p._id }, productCode: { $regex: `^${escaparRegex(nuevo)}$`, $options: "i" } }, { name: 1 });
    if (otro) motivo = `ya lo usa «${otro.name}»`;
    else if (db.barcode_lookup.findOne({ barcode: nuevo, productId: { $ne: p._id } })) motivo = "es código de barras de otro producto";
  }
  if (motivo) { omitidos.push(`${JSON.stringify(p.productCode)} → ${nuevo}: ${motivo} (${p.name})`); return; }

  print(`${JSON.stringify(p.productCode)} → ${nuevo}   ${p.name}`);
  if (!aplicar) { cambiados++; return; }
  const ahora = new Date();
  const r = db.products.updateOne(
    { _id: p._id, productCode: p.productCode },
    { $set: { productCode: nuevo, updatedAt: ahora }, $addToSet: { previousProductCodes: p.productCode } },
  );
  if (r.modifiedCount !== 1) { omitidos.push(`${JSON.stringify(p.productCode)}: cambió mientras corría la migración`); return; }
  db.inventory_loads.updateMany(
    { status: "draft", "lines.productId": p._id },
    { $set: { "lines.$[l].sku": nuevo, updatedAt: ahora } },
    { arrayFilters: [{ "l.productId": p._id }] },
  );
  cambiados++;
});

print("");
print(`SKU por corregir: ${candidatos.length} · ${aplicar ? "corregidos" : "se corregirían"}: ${cambiados} · omitidos: ${omitidos.length}`);
omitidos.forEach((o) => print("  OMITIDO " + o));
if (!aplicar) print("Simulación: no se cambió nada. Para aplicar, añade --eval \"var APLICAR=true\".");
else if (cambiados > 0) print("Falta: reindexar la búsqueda y vaciar la caché pos:catalog:* de Redis.");
