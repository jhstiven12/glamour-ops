# GLAMOUR glossary — Spanish business terms → English code names

Code, comments, commits and docs are written in English. Everything the end user
sees (screens, e-mails, receipts, visible URLs, error messages) stays in Spanish.

Rules:

1. Reuse the English name the codebase already has before coining a new one
   (`Branch`, `Shade`, `pos_sessions`, `Voucher`, `InventoryLoad`, `Coupon`…).
2. One Spanish term maps to exactly one English term. Add a row here before using a new one.
3. Colombian legal terms are proper nouns and are not translated: DIAN, NIT, DV, PILA, PUC, IVA, ICA.
4. Language idioms apply: `MixedCaps` in Go, `camelCase`/`PascalCase` in JS, `snake_case` in Python and Bash, `kebab-case` in CSS.
5. Wire and storage names (JSON keys, BSON fields, routes, error codes, collection names) are frozen until the
   contracts phase. `ops/tests/contract_snapshot.py` enforces it.

## Business domain

| Spanish | English | Notes |
|---|---|---|
| sucursal / punto de venta | branch | |
| alcance de sucursal | branch scope | |
| cajero | cashier | |
| encargado | operator | role name already in RBAC |
| turno (de caja) | session | matches `pos_sessions` |
| apertura / cierre de turno | session open / session close | |
| arqueo | cash count | |
| esperado | expected | |
| descuadre / diferencia | discrepancy / difference | |
| faltante / sobrante | shortage / overage | |
| venta | sale | |
| pedido | order | |
| cliente | customer | |
| proveedor | supplier | |
| tono | shade | |
| marca / categoría | brand / category | |
| carrito | cart | |
| cupón | coupon | |
| envío | shipping | |
| devolución | return | |
| fidelización | loyalty | |
| reseña | review | |
| mensaje de regalo | gift message | |
| consignación (bancaria) | bank deposit | |
| comprobante (de consignación) | deposit slip | |
| cartera | receivables | |
| abono | payment (on account) | |
| comisión de medio de pago | payment fee | |
| datáfono | card terminal | |
| efectivo | cash | |
| vuelto | change | |
| tirilla | receipt | |
| cajón monedero | cash drawer | |
| impresora | printer | |
| contabilidad | accounting | |
| asiento | journal entry | |
| comprobante (contable) | voucher | |
| nota de contabilidad | accounting note | |
| ingreso / egreso | income / expense | |
| saldo / saldo inicial | balance / opening balance | |
| cierre de mes | month close | |
| reparto entre socios | partner distribution | |
| socio | partner | |
| nómina | payroll | |
| empleado | employee | |
| recargo nocturno | night surcharge | |
| tope diario | daily target | |
| bono | bonus | |
| inventario | inventory | |
| cargue de inventario | inventory load | |
| cargue masivo | bulk import | |
| traslado / transferencia | transfer | |
| ajuste | adjustment | |
| kárdex | stock ledger | |
| código de barras | barcode | |
| solicitud de activación | activation request | |
| solicitante | requester | |
| motivo (de rechazo, anulación) | reason | |
| anular / anulación | void | sales; accounting uses reverse |
| revertir / reversión | reverse / reversal | |
| aprobar / rechazar / verificar | approve / reject / verify | |
| eventos pendientes | pending events | outbox |
| liquidar (un turno) | settle | |
| etiquetadora | label printer | |
| agente de impresión | print agent | |
| emparejar | pair | |
| tiquetera | receipt printer | |
| caja (el computador del POS) | till | |
| plantilla / maqueta | template / layout | |
| legalizar | legalize | |
| sede | site | |
| colchón | cushion | |
| franja | time slot | |
| tramo | bucket (ranges) / segment (print) | |
| bimestre | bimester | |
| tono (estilo visual de un componente) | tone | a product's tono is shade |

## Generic

| Spanish | English | | Spanish | English |
|---|---|---|---|---|
| nombre | name | | fecha | date |
| estado | status | | tipo | type |
| valor / monto | value / amount | | cantidad | quantity |
| precio / costo | price / cost | | clave | key |
| desde / hasta | from / to | | ahora / hoy | now / today |
| fila / columna / celda | row / column / cell | | lista / tabla | list / table |
| cuerpo / respuesta | body / response | | resultado | result |
| ruta | path (file) / route (HTTP) | | datos | data |
| filtro / búsqueda | filter / search | | resumen / detalle | summary / detail |
| aviso | notice | | atajo | shortcut |
| cargando | loading | | guardar / cargar | save / load |

## UI components

| Spanish | English | | Spanish | English |
|---|---|---|---|---|
| Campo | Field | | CampoBuscar | SearchField |
| CampoMonto | AmountField | | GuiaFormulario / AyudaGuia | FormGuide / GuideHint |
| ResumenFaltantes | MissingSummary | | CabeceraPagina | PageHeader |
| ListaMovil | MobileList | | SuperficieOpciones | OptionsSurface |
| FiltroOpciones | OptionsFilter | | SelectorPeriodo | PeriodPicker |
| VueloAlCarrito | FlyToCart | | BotonCarrito | CartButton |
| GestorSesion | SessionManager | | urlsApps | appUrls |
| AtajosModal | ShortcutsModal | | VentasFallidas | FailedSales |
