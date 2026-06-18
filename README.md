# 💄 GLAMOUR — Tienda de Maquillaje Premium

E-commerce completo para ventas de maquillaje con panel administrativo, integración con Wompi (Colombia) y diseño elegante tipo marca premium.

---

## 🗂️ Estructura del Proyecto

```
GLAMOUR/
├── admin-panel/              # SPA Panel Administrativo (Vite + React)
├── backend/                  # API REST Principal (Node.js + Express + MongoDB)
│   ├── src/                  # Código fuente (controllers, routes, models)
│   └── package.json
├── frontend/                 # Web E-commerce Tienda (CRA + React)
│   ├── src/                  # Componentes y páginas
│   └── package.json
├── pos-frontend/             # SPA Punto de Venta (Vite + React)
├── pos-backend/              # API Microservicio Punto de Venta (Fastify)
└── README.md
```

---

## ⚡ Instalación paso a paso

### Prerrequisitos
- **Node.js** >= 18
- **MongoDB** corriendo localmente (o MongoDB Atlas)
- npm o yarn

### 1. Instalar dependencias

```bash
# Backend
cd backend
npm install

# Frontend (en otra terminal)
cd frontend
npm install
```

### 2. Configurar variables de entorno

```bash
# Backend
cd backend
cp .env.example .env
# Editar .env con tu configuración
```

Contenido mínimo del `.env` del backend:
```env
PORT=5000
MONGODB_URI=mongodb://localhost:27017/glamour
JWT_SECRET=cambia_esto_por_algo_seguro_en_produccion
JWT_EXPIRES_IN=7d
WOMPI_PUBLIC_KEY=pub_test_xxxxx
WOMPI_PRIVATE_KEY=prv_test_xxxxx
WOMPI_EVENTS_SECRET=test_events_xxxxx
WOMPI_SANDBOX=true
FRONTEND_URL=http://localhost:3000
UPLOAD_PATH=uploads/
NODE_ENV=development
```

```bash
# Frontend
cd frontend
cp .env.example .env
```

Contenido del `.env` del frontend:
```env
REACT_APP_API_URL=http://localhost:5000/api/v1
REACT_APP_WOMPI_PUBLIC_KEY=pub_test_xxxxx
```

### 3. Cargar datos de ejemplo (seed)

```bash
cd backend
npm run seed
```

Esto crea:
- 4 categorías (Labiales, Bases, Sombras, Rubores)
- 12 productos de ejemplo (MAC, NYX, Maybelline, Charlotte Tilbury, etc.)
- 1 usuario administrador

### 4. Ejecutar en desarrollo

**Terminal 1 — Backend:**
```bash
cd backend
npm run dev
# API disponible en http://localhost:5000/api/v1
```

**Terminal 2 — Frontend:**
```bash
cd frontend
npm start
# App disponible en http://localhost:3000
```

---

## 🔑 Credenciales por defecto

| Campo    | Valor             |
|----------|-------------------|
| Email    | admin@glamour.com |
| Password | Admin123!         |
| Rol      | Administrador     |

---

## 🌐 API Endpoints

| Método | Ruta | Descripción |
|--------|------|-------------|
| POST | `/api/v1/auth/register` | Registrar usuario |
| POST | `/api/v1/auth/login` | Iniciar sesión |
| GET | `/api/v1/auth/profile` | Perfil del usuario (token) |
| GET | `/api/v1/products` | Listar productos (filtros, paginación) |
| GET | `/api/v1/products/featured` | Productos destacados |
| GET | `/api/v1/products/:id` | Detalle de producto (ID o slug) |
| POST | `/api/v1/products` | Crear producto (admin) |
| PUT | `/api/v1/products/:id` | Actualizar producto (admin) |
| DELETE | `/api/v1/products/:id` | Eliminar producto (admin) |
| GET | `/api/v1/categories` | Listar categorías |
| POST | `/api/v1/orders` | Crear pedido (guest o auth) |
| GET | `/api/v1/orders/:id` | Detalle del pedido |
| GET | `/api/v1/orders/user/my-orders` | Mis pedidos (token) |
| POST | `/api/v1/payments/initiate` | Iniciar pago Wompi |
| POST | `/api/v1/payments/webhook` | Webhook de eventos Wompi |
| GET | `/api/v1/payments/status/:ref` | Estado de transacción |
| GET | `/api/v1/admin/dashboard` | Métricas (admin) |
| GET | `/api/v1/admin/orders` | Todos los pedidos (admin) |
| GET | `/api/v1/admin/users` | Todos los usuarios (admin) |

---

## 💳 Integración Wompi

### Configuración sandbox
1. Crear cuenta en [wompi.co](https://wompi.co)
2. Ir al dashboard → Desarrolladores → API Keys
3. Copiar las claves **sandbox**:
   ```
   WOMPI_PUBLIC_KEY=pub_test_xxxxx
   WOMPI_PRIVATE_KEY=prv_test_xxxxx
   WOMPI_EVENTS_SECRET=test_events_xxxxx
   ```
4. Configurar webhook en el dashboard de Wompi:
   ```
   https://tu-dominio.com/api/v1/payments/webhook
   ```

### Flujo de pago
```
Usuario → Checkout → POST /orders → POST /payments/initiate
→ Redirect a Wompi Checkout → Usuario paga → Wompi Webhook
→ PATCH order.status = "paid" → Redirect a /confirmacion/:id
```

### Tarjetas de prueba
| Número | Red | Resultado |
|--------|-----|-----------|
| 4242 4242 4242 4242 | Visa | ✅ Aprobada |
| 4111 1111 1111 1111 | Visa | ❌ Declinada |
| CVV: cualquiera | Exp: cualquier fecha futura | — |

---

## 🎨 Diseño

| Elemento | Valor |
|----------|-------|
| Primario | Rosa `#EC4899` |
| Fondo | Negro `#0F0F0F` |
| Neutro | Blanco `#FAFAFA` |
| Acento | Dorado `#D4AF37` |
| Títulos | Playfair Display |
| Texto | Lato |

---

## 🔒 Seguridad

- Contraseñas encriptadas con **bcrypt** (12 salt rounds)
- Autenticación **JWT** (7 días de expiración)
- Rutas admin protegidas por middleware
- Validación de datos con **express-validator**
- Cabeceras de seguridad con **Helmet**
- Webhook Wompi validado con **HMAC SHA-256**
- **CORS** configurado solo para el frontend

---

## 🚀 Despliegue en producción

### Opción A: VPS (DigitalOcean / Hetzner / Contabo)

```bash
# 1. Instalar dependencias en el servidor
sudo apt update && sudo apt install -y nodejs npm nginx

# 2. Backend con PM2
npm install -g pm2
cd backend && npm install --production
pm2 start server.js --name glamour-api
pm2 save && pm2 startup

# 3. Build del frontend
cd frontend && npm run build

# 4. Nginx como reverse proxy
# /etc/nginx/sites-available/glamour
server {
    server_name glamour.com www.glamour.com;

    location /api {
        proxy_pass http://localhost:5000;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
    }

    location /uploads {
        alias /var/www/glamour/backend/uploads;
    }

    location / {
        root /var/www/glamour/frontend/build;
        try_files $uri /index.html;
    }
}

# 5. SSL con Let's Encrypt
sudo certbot --nginx -d glamour.com
```

### Opción B: Cloud gratuito

| Servicio | Uso | Link |
|----------|-----|------|
| MongoDB Atlas | Base de datos | cloud.mongodb.com |
| Render | Backend (API) | render.com |
| Vercel | Frontend | vercel.com |

---

## 📦 Scripts disponibles

### Backend
```bash
npm run dev    # Desarrollo con nodemon
npm start      # Producción
npm run seed   # Cargar datos de ejemplo
```

### Frontend
```bash
npm start      # Servidor de desarrollo
npm run build  # Build para producción
```

---

*Desarrollado para GLAMOUR — Maquillaje Premium Colombia 🇨🇴*
