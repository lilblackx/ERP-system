# NexoERP Vendedores (Flutter)

Aplicación móvil para que los vendedores consulten clientes, inventario y facturación, y envíen pedidos al ERP.

## Requisitos

- Flutter SDK 3.4 o superior.
- El servidor API del ERP ejecutándose (ver sección siguiente).

## Ejecutar la API

Desde la raíz del ERP:

```bash
python -m uvicorn app.api.app:app --host 0.0.0.0 --port 8000
```

La API usa la misma base de datos SQL Server y los mismos servicios/permisos que la aplicación de escritorio.

Configuración necesaria en `.env`:

```env
APP_MOVIL_SECRET=<cadena-aleatoria-de-al-menos-32-caracteres>
```

Puedes generar una con:

```bash
python -c "import secrets; print(secrets.token_urlsafe(48))"
```

## Ejecutar la app

Desde `mobile_app/`:

```bash
flutter pub get
flutter run --dart-define=API_BASE_URL=http://<IP-del-servidor>:8000
```

En el emulador Android, `http://10.0.2.2:8000` apunta al `localhost` de la PC. En un teléfono físico usa la IP local del servidor.

## Funciones

- Inicio de sesión con usuario y clave del módulo Usuarios.
- Consulta de clientes asignados al vendedor.
- Consulta de inventario con stock disponible (descontando reservas de pedidos).
- Creación de pedidos con `id_cliente_local` para evitar duplicados si el envío se repite.
- Consulta de pedidos y anulación de pedidos enviados/vencidos.
- Consulta de facturas y detalle de factura (solo las del vendedor).
