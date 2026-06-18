# GLAMOUR — Proyecto Full Stack

## 🏢 Descripción del Negocio

GLAMOUR es una tienda de belleza y lifestyle con **dos puntos de venta físicos** y tienda online. Vende:
- 💄 Maquillaje
- 💍 Accesorios
- 🌸 Perfumería
- 🎁 Kits y combos
- 🧴 Skin care

---

## 🏗️ Arquitectura — Microservicios

```
glamour/
├── frontend/              # Next.js — Tienda online (e-commerce público)
├── admin-panel/           # Next.js — Zona administrativa (dashboard)
├── pos-frontend/          # Next.js — Interfaz POS (punto de venta)
│
├── backend/               # Node.js/Express — API principal (catálogo, auth, órdenes)
├── pos-backend/           # Node.js/Express — Servicio POS: ventas, caja, transacciones
│
├── logs/                  # Servicio de logs y auditoría (Winston ya configurado)
│
└── [futuros servicios sugeridos]
    ├── inventory-service/     # Inventario multi-sucursal y redistribución
    ├── accounting-service/    # Contabilidad, PUC, asientos, informes fiscales
    └── auth-service/          # Autenticación centralizada y roles
```

---

## 🛠️ Stack Tecnológico

| Capa             | Tecnología                                        |
|------------------|---------------------------------------------------|
| Frontend web     | React / Next.js                                   |
| Backend API      | Node.js / Express                                 |
| Base de datos    | MongoDB + Mongoose                                |
| Estilos          | Tailwind CSS                                      |
| Auth             | JWT + bcryptjs (ya implementado)                  |
| Pagos            | Wompi (principal), MercadoPago, ePayco            |
| Logs             | Winston — `/backend/logs/` y `/logs/`             |
| Uploads          | Multer — `/backend/uploads/`                      |
| Cache            | Middleware de cache ya existente                  |

---

## 🎨 Directrices de Diseño

### Tienda Online — `frontend/`
- ⚠️ **CONSERVAR el diseño existente** — No modificar la identidad visual actual
- Solo aplicar mejoras: accesibilidad, rendimiento, SEO y buenas prácticas
- Respetar paleta de colores, tipografía y componentes ya definidos
- Usar `ui-ux-pro-max` solo para **validar**, NO para rediseñar

### POS y Zona Administrativa — `pos-frontend/` y `admin-panel/`
- ✅ Diseño moderno y actual — Se puede proponer diseño nuevo
- Estilo recomendado: **Bento Grid** o **Minimalism & Swiss Style**
- Interfaz clara, eficiente y rápida para uso en caja
- Priorizar usabilidad sobre estética elaborada

---

## 👥 Roles y Permisos (RBAC)

El modelo `User` ya tiene el campo `role` con enum. Los roles a usar son:

```js
role: {
  type: String,
  enum: ['client', 'cashier', 'operator', 'admin'],
  default: 'client'
}
```

| Rol        | Descripción | Acceso |
|------------|-------------|--------|
| `client`   | Cliente de la tienda online | Tienda, perfil, órdenes, wishlist, reseñas |
| `cashier`  | Cajero en punto de venta | Solo POS de su sucursal asignada, consulta productos, caja |
| `operator` | Operador / supervisor | POS todas las sucursales, inventario, reportes operativos |
| `admin`    | Administrador | Todo: admin panel, contabilidad, usuarios, configuración |

### Middlewares de auth ya existentes en `backend/src/middleware/auth.js`
- `protect` — verifica JWT y adjunta `req.user` ✅
- `isAdmin` — solo rol `admin` ✅
- `isStaff` — roles `admin` y `operator` ✅ (extender para incluir `cashier` donde aplique)
- `optionalAuth` — adjunta usuario si hay token, no bloquea ✅

### Cambios necesarios en el middleware
```js
// Agregar middleware para cajero
const isCashier = (req, res, next) => {
  if (!req.user || !['admin', 'operator', 'cashier'].includes(req.user.role)) {
    return res.status(403).json({ success: false, message: 'Acceso denegado.' });
  }
  next();
};

// Agregar campo sucursal al User para cajeros
branch: { type: String, enum: ['sucursal-1', 'sucursal-2', null], default: null }
```

---

## 📦 Modelos Existentes en `backend/src/models/`

### User.js ✅
- Campos: `name`, `email`, `password` (bcrypt), `role`, `phone`, `addresses[]`, `birthdate`, `active`, `avatar`, `wishlist[]`
- Roles actuales: `['user', 'admin', 'operator']` → **actualizar a** `['client', 'cashier', 'operator', 'admin']`
- Métodos: `comparePassword()`, `toJSON()` (oculta password)

### Product.js ✅ (catálogo dinámico completo)
- Campos principales: `name`, `slug`, `description`, `price`, `comparePrice`, `category`, `brand`, `brandId`, `stock`, `images[]`, `tags[]`
- Variantes de color: `shade`, `shades[]` (con nombre, hex y stock por tono)
- Flags: `active`, `featured`, `isTikTokTrend`, `isBestseller`
- Métricas: `rating`, `reviewCount`, `viewCount`, `sold`
- Extra: `ingredients`, `shippingInfo`, `videoUrl`
- Virtuals: `isInStock`, `discountPercent`
- **Índices de texto** para búsqueda full-text ya configurados ✅
- **El catálogo es compartido** entre tienda online, POS y admin — un solo origen de verdad

### Category.js ✅ (jerárquico y dinámico)
- Soporta categorías padre/hijo (virtual `children`)
- Tipos: `top-level`, `makeup`, `perfumery`, `accessories`, `hair`, `skincare`
- Campos: `name`, `slug`, `description`, `image`, `icon` (emoji), `parent`, `order`, `active`, `featured`

### Brand.js ✅
- Campos: `name`, `slug`, `logo`, `description`, `country`, `website`, `active`, `featured`, `order`

### StockMovement.js ✅
- Campos: `product`, `type` (`in/out/adjustment/reset/correction`), `qty`, `previousStock`, `newStock`, `reason`, `notes`, `user`
- **Ampliar para multi-sucursal:** agregar `branch` (sucursal origen/destino) y `transferTo` (para transferencias entre sucursales)

### Order.js ✅
- Soporta compras como invitado (`user: null`)
- Pagos: Wompi (principal), MercadoPago, ePayco
- Estados: `pending → paid → processing → shipped → delivered → cancelled`

### Otros modelos existentes
- `Bundle.js` — Kits y combos ✅
- `Coupon.js` — Cupones de descuento ✅
- `Review.js` — Reseñas de productos ✅
- `Newsletter.js` — Suscriptores ✅

---

## 🏪 Módulos del Sistema

### 🛒 E-commerce (`frontend/` + `backend/`)
- ⚠️ **Diseño ya existente — CONSERVAR**
- Catálogo dinámico por categorías (ya implementado y funcional)
- Carrito de compras y checkout con Wompi
- Gestión de órdenes
- Wishlist, reseñas, cupones, newsletter
- Solo aplicar buenas prácticas, no rediseñar

---

### 🖥️ POS — Punto de Venta (`pos-frontend/` + `pos-backend/`)
Sistema completo tipo Siigo POS. Soporta **Sucursal 1** y **Sucursal 2**.

#### 📋 Facturación y Ventas
- Factura de venta (electrónica y tiquete POS)
- Nota crédito / débito sobre ventas
- Cotizaciones y pedidos preventa
- Devoluciones parciales y totales
- Descuentos por ítem, porcentaje o valor fijo
- Ventas a crédito y contado
- Venta por código de barras / SKU / nombre
- Múltiples métodos de pago en una venta: efectivo, tarjeta, transferencia, mixto
- Cambio automático en pagos en efectivo
- Historial de ventas por turno, día, semana, mes
- Reimprimir / reenviar facturas

#### 💰 Gestión de Caja
- Apertura con monto inicial
- Cierre con arqueo detallado
- Ingresos y egresos de caja (gastos menores)
- Cuadre por turno y cajero
- Soporte multi-turno por sucursal

#### 🗂️ Gestión de Clientes desde POS
- Historial de compras por cliente
- Saldo de cartera (crédito pendiente)
- Recibo de pago de cartera
- Clasificación: mayorista, minorista, VIP

#### 📦 Inventario multi-sucursal
- Stock en tiempo real **por sucursal** (Sucursal 1 / Sucursal 2)
- **Catálogo compartido** — mismo Product del backend principal
- Alerta de stock mínimo
- Ajuste de inventario (entrada, salida, corrección) con trazabilidad
- Transferencia de productos entre sucursales con registro completo:
  - Usuario que transfiere, fecha, sucursal origen, sucursal destino, cantidad
- Ampliar `StockMovement` con campo `branch` y `transferTo`

#### 🧾 Compras y Proveedores
- Órdenes de compra
- Recepción de mercancía con ajuste automático de inventario
- CRUD de proveedores
- Facturas de compra y notas crédito
- Cuentas por pagar

#### 📊 Reportes POS
- Ventas por sucursal y global
- Productos más vendidos
- Inventario valorizado por sucursal
- Caja por turno
- Cartera pendiente
- Exportar a PDF y Excel

---

### 📒 Contabilidad (`admin-panel/` + `accounting-service/`)

#### 🗃️ Plan Único de Cuentas (PUC)
- PUC colombiano precargado y editable
- Cuentas auxiliares personalizadas
- Clasificación: activo, pasivo, patrimonio, ingresos, gastos, costos

#### 📝 Comprobantes y Asientos
- Generación automática desde ventas, compras y pagos
- Comprobante de egreso / ingreso
- Nota de contabilidad (asiento manual)
- Reversión de comprobantes (nunca eliminar — solo reversar)
- Consecutivos automáticos por tipo

#### 💳 Bancos y Tesorería
- Registro de cuentas bancarias
- Conciliación bancaria
- Registro de pagos y recaudos
- Transferencias entre cuentas

#### 🧮 Impuestos
- Parametrización IVA (0%, 5%, 19%)
- Retención en la fuente e ICA
- Informe de IVA por período

#### 📈 Informes Financieros
- Balance general
- Estado de resultados
- Libro auxiliar, diario y balance de prueba
- Flujo de caja
- Exportar a PDF y Excel

---

### 📊 Zona Administrativa (`admin-panel/`)
- KPIs: ventas del día, semana, mes por sucursal y global
- Gestión de inventario por sucursal
- CRUD completo de productos, categorías, marcas, bundles
- Redistribución de productos entre sucursales
- Gestión de usuarios y roles
- Módulo contable
- Configuración general (empresa, impuestos, sucursales)

---

## 📐 Convenciones de Código

- Componentes en PascalCase: `ProductCard.tsx`
- Hooks con prefijo `use`: `useCart.ts`
- Rutas API en kebab-case: `/api/products`, `/api/pos/sales`, `/api/inventory/transfer`
- Servicios en camelCase: `inventoryService.ts`, `accountingService.ts`
- Variables de entorno en SCREAMING_SNAKE_CASE
- Commits descriptivos: `feat: agregar transferencia de stock entre sucursales`

---

## 🔒 Seguridad (OWASP)

- Validar y sanitizar todos los inputs del lado del servidor
- JWT con refresh tokens — ya implementado con `bcryptjs` y `config/jwt.js`
- RBAC estricto en cada endpoint — usar middlewares `protect`, `isAdmin`, `isStaff`
- Variables sensibles solo en `.env` — nunca en código (ya tiene `.env.example`)
- Rate limiting en endpoints de auth
- Logs de auditoría en todos los movimientos de inventario, ventas y asientos
- Comprobantes contables **inmutables** — solo se reversan, nunca se eliminan

---

## ✅ Skills Instalados en `.claude/skills/`

| Skill | Propósito |
|-------|-----------|
| `ui-ux-pro-max` | Diseño UI/UX inteligente por industria |
| `frontend-design` | Evitar diseño genérico "AI slop" |
| `owasp-security` | Seguridad OWASP Top 10 |
| `test-driven-development` | TDD antes de implementar |
| `systematic-debugging` | Debugging estructurado |
| `verification-before-completion` | Verificar antes de cerrar tareas |
| `receiving-code-review` | Revisión de código |

---

## 🌿 Ramas Git

- `main` — Producción
- `develop` — Desarrollo activo
- `feature/*` — Nuevas funcionalidades
- `fix/*` — Correcciones

---

## ⚠️ Reglas Importantes

1. **NO rediseñar** la tienda online — el catálogo dinámico ya funciona, solo mejorar
2. El modelo `Product` es el **origen único de verdad** del catálogo para todos los servicios
3. Actualizar enum de roles en `User.js`: `['client', 'cashier', 'operator', 'admin']`
4. Agregar campo `branch` a `User` para asignar sucursal a cajeros
5. Ampliar `StockMovement` con `branch` y `transferTo` para trazabilidad multi-sucursal
6. El POS debe soportar **modo offline** ante conexión inestable
7. Respetar RBAC en cada endpoint y vista
8. Comprobantes contables son **inmutables** — solo se reversan
9. **Siempre preguntar** antes de hacer cambios estructurales en modelos existentes
10. MongoDB: los índices de `Product.js` ya están optimizados — no duplicar
