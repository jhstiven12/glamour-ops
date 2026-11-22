// READ ONLY: consistency diagnostic of the inventory and the catalog.
// Usage: mongosh --quiet "<uri>/glamour" ops/tests/inventory_audit_readonly.js
// Anything that is not 0 / [] deserves a review; it modifies nothing.
const r = {};
const activeBranches = db.branches.find({active:true}).toArray().map(b=>b.slug);
r.sucursalesActivas = activeBranches;
r.productos = db.products.countDocuments({});
r.branchstocks = db.branchstocks.countDocuments({});
r.duplicadosProductoSucursal = db.branchstocks.aggregate([{$group:{_id:{p:"$product",b:"$branch"},n:{$sum:1}}},{$match:{n:{$gt:1}}},{$count:"n"}]).toArray()[0]?.n||0;
r.stockNegativo = db.branchstocks.countDocuments({$or:[{stock:{$lt:0}},{"shadeStocks.stock":{$lt:0}},{reserved:{$lt:0}},{"shadeStocks.reserved":{$lt:0}}]});
r.sucursalDistintaDeSumaTonos = db.branchstocks.aggregate([{$match:{"shadeStocks.0":{$exists:true}}},{$project:{stock:1,s:{$sum:"$shadeStocks.stock"}}},{$match:{$expr:{$ne:["$stock","$s"]}}},{$count:"n"}]).toArray()[0]?.n||0;
r.productStockDistintoDeSumaSucursales = db.products.aggregate([{$lookup:{from:"branchstocks",localField:"_id",foreignField:"product",as:"bs"}},{$project:{stock:1,s:{$sum:"$bs.stock"},n:{$size:"$bs"}}},{$match:{$expr:{$and:[{$gt:["$n",0]},{$ne:[{$ifNull:["$stock",0]},"$s"]}]}}},{$count:"n"}]).toArray()[0]?.n||0;
r.productosSinNingunBranchstock = db.products.aggregate([{$lookup:{from:"branchstocks",localField:"_id",foreignField:"product",as:"bs"}},{$match:{bs:{$size:0}}},{$group:{_id:"$active",n:{$sum:1},conStock:{$sum:{$cond:[{$gt:["$stock",0]},1,0]}}}}]).toArray();
r.productosActivosConCoberturaParcial = db.products.aggregate([{$match:{active:true}},{$lookup:{from:"branchstocks",localField:"_id",foreignField:"product",as:"bs"}},{$project:{n:{$size:{$filter:{input:"$bs",cond:{$in:["$$this.branch",activeBranches]}}}}}},{$match:{n:{$gt:0,$lt:activeBranches.length}}},{$count:"n"}]).toArray()[0]?.n||0;
r.branchstocksHuerfanos = db.branchstocks.aggregate([{$lookup:{from:"products",localField:"product",foreignField:"_id",as:"p"}},{$match:{p:{$size:0}}},{$count:"n"}]).toArray()[0]?.n||0;
r.branchstocksDeSucursalInexistente = db.branchstocks.countDocuments({branch:{$nin:db.branches.find().toArray().map(b=>b.slug)}});
r.casillasDeTonoQueElProductoNoTiene = db.branchstocks.aggregate([{$match:{"shadeStocks.0":{$exists:true}}},{$lookup:{from:"products",localField:"product",foreignField:"_id",as:"p"}},{$unwind:"$p"},{$project:{sobran:{$filter:{input:"$shadeStocks",as:"b",cond:{$not:{$in:[{$toLower:"$$b.name"},{$map:{input:{$ifNull:["$p.shades",[]]},as:"s",in:{$toLower:"$$s.name"}}}]}}}}}},{$match:{"sobran.0":{$exists:true}}},{$group:{_id:null,docs:{$sum:1},conUnidades:{$sum:{$cond:[{$gt:[{$sum:"$sobran.stock"},0]},1,0]}}}}]).toArray();
r.tonosSinId = db.products.countDocuments({shades:{$elemMatch:{_id:{$exists:false}}}});
r.skuRepetidoSinMayusculas = db.products.aggregate([{$match:{productCode:{$type:"string"}}},{$group:{_id:{$toLower:"$productCode"},n:{$sum:1}}},{$match:{n:{$gt:1}}},{$count:"n"}]).toArray()[0]?.n||0;
r.productosSinSKU = db.products.countDocuments({$or:[{productCode:{$exists:false}},{productCode:""}]});
r.codigosDeBarrasHuerfanos = db.barcode_lookup.aggregate([{$lookup:{from:"products",localField:"productId",foreignField:"_id",as:"p"}},{$match:{p:{$size:0}}},{$count:"n"}]).toArray()[0]?.n||0;
r.codigosConTonoInexistente = db.barcode_lookup.aggregate([{$match:{shadeId:{$exists:true,$ne:null}}},{$lookup:{from:"products",localField:"productId",foreignField:"_id",as:"p"}},{$unwind:"$p"},{$match:{$expr:{$not:{$in:["$shadeId",{$map:{input:{$ifNull:["$p.shades",[]]},as:"s",in:"$$s._id"}}]}}}},{$count:"n"}]).toArray()[0]?.n||0;
r.activosOcultosEnTienda = db.products.countDocuments({active:true,showOnline:false});
r.categoriaInexistente = db.products.aggregate([{$lookup:{from:"categories",localField:"category",foreignField:"_id",as:"c"}},{$match:{c:{$size:0}}},{$group:{_id:"$active",n:{$sum:1}}}]).toArray();
r.marcaSinVinculo = db.products.aggregate([{$match:{active:true}},{$lookup:{from:"brands",localField:"brandId",foreignField:"_id",as:"b"}},{$match:{b:{$size:0}}},{$count:"n"}]).toArray()[0]?.n||0;
r.indices = {products: db.products.getIndexes().filter(i=>i.unique).map(i=>i.name), branchstocks: db.branchstocks.getIndexes().filter(i=>i.unique).map(i=>i.name), barcode_lookup: db.barcode_lookup.getIndexes().filter(i=>i.unique).map(i=>i.name), inventory_loads: db.inventory_loads.getIndexes().map(i=>i.name)};
r.movimientosSinOrigen = db.stockmovements.aggregate([{$group:{_id:{$ifNull:["$source","(vacío)"]},n:{$sum:1}}}]).toArray();
r.movimientosDeCargueSinOrigen = db.stockmovements.countDocuments({loadId:{$exists:true},source:{$exists:false}});
printjson(r);
