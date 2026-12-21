# NexoERP Vendedores (Flutter)

Aplicación móvil para que los vendedores consulten clientes, inventario, facturas y reportes, y envíen pedidos al ERP.

## Requisitos

- Flutter SDK 3.4 o superior.
- El servidor API del ERP en ejecución (ver abajo) y la base SQL Server (Docker) levantada.

## Funciones

- Inicio de sesión con usuario y clave del módulo Usuarios, y recuperación de clave por código al correo.
- Clientes asignados al vendedor, con teléfono, dirección y límite de crédito.
- Inventario con stock disponible (descontando reservas de pedidos).
- Creación de pedidos en tres pasos (cliente, productos, confirmar) con precio 1/2/3 o libre; `id_cliente_local` evita duplicados si el envío se repite.
- Consulta de pedidos y anulación de los enviados o vencidos.
- Facturas, detalle y PDF de la factura (ver, compartir o guardar).
- Reportes de ventas y comisiones por rango de fechas.

## La API móvil

La API usa la misma base de datos y los mismos servicios y permisos que la aplicación de escritorio.

**Escucha solo en `127.0.0.1` a propósito** (`app/api/servidor.py`): no abre ningún puerto a la red, porque la clave y el token viajarían sin cifrar. No uses `--host 0.0.0.0`. Para que un teléfono llegue a ella hay dos caminos:

- **Desarrollo:** por cable USB con `adb reverse` (ver más abajo).
- **Producción:** publicada con HTTPS por Tailscale Serve, que habla con la API desde el mismo equipo. En el servicio de Windows, `python -m app.servicio_api_movil instalar`.

Para correrla en la consola (diagnóstico), desde la raíz del ERP:

```bash
python -m app.api
```

Necesita en el `.env` un secreto de al menos 32 caracteres para firmar los tokens:

```env
APP_MOVIL_SECRET=<cadena-aleatoria-de-al-menos-32-caracteres>
```

Puedes generarlo con:

```bash
python -c "import secrets; print(secrets.token_urlsafe(48))"
```

Si cambias el secreto, las sesiones abiertas en los teléfonos dejan de valer y hay que volver a iniciar sesión.

Variables opcionales del mismo `.env`:

- `API_MOVIL_VERSION_MINIMA=1.0.0`: las apps anteriores (o que no dicen su versión) reciben un aviso para actualizar.
- `API_MOVIL_DOCS=1`: publica `/docs` y `/openapi.json` (solo para desarrollo).

`GET /api/movil/estado` responde sin sesión y sirve para vigilar que la API y la base estén arriba.

## Ejecutar la app en un teléfono (desarrollo)

1. Activa la depuración USB en el teléfono, conéctalo con un cable de datos y acepta la autorización.
2. Levanta Docker (SQL Server) y la API.
3. Redirige el puerto del teléfono al de la PC. El `127.0.0.1:8000` del teléfono pasa a ser la API de tu PC:

```bash
adb -s <serie-del-telefono> reverse tcp:8000 tcp:8000
```

4. Ejecuta la app apuntando a esa dirección, desde `mobile_app/`:

```bash
flutter pub get
flutter run -d <serie-del-telefono> --dart-define=API_BASE_URL=http://127.0.0.1:8000
```

El `reverse` se pierde si desconectas el cable: hay que repetirlo.

En Android Studio hay dos configuraciones de ejecución en `mobile_app/.run/`, que ya hacen el `adb reverse`:

- **Telefono (flutter run):** depuración con hot reload (`r` recarga, `R` reinicia).
- **Instalar en telefono:** compila el APK de debug, lo instala encima de la versión anterior y abre la app, sin dejar una sesión de depuración abierta.

Ambas llevan la serie del teléfono (`R5GL412S9DV`) escrita: edítala si usas otro.

En el emulador de Android, `http://10.0.2.2:8000` es el `localhost` de la PC y funciona sin `adb reverse`.

## Versión de producción

- El release **exige `https://`** en `API_BASE_URL`: la app se niega a iniciar con una dirección `http://`. El tráfico sin cifrar solo está permitido en el build de debug.
- **Firma:** sin `android/key.properties`, el release se firma con la llave de debug (sirve para probar, no para repartir ni publicar). Para firmar con tu propia llave:
  1. Crea el keystore una sola vez y guárdalo con copia de respaldo (si se pierde, no podrás publicar actualizaciones):

     ```bash
     keytool -genkey -v -keystore <ruta>\nexoerp-vendedores.jks -keyalg RSA -keysize 2048 -validity 10000 -alias nexoerp
     ```

  2. Copia `android/key.properties.example` como `android/key.properties` y completa los valores. Ese archivo y los `.jks` están en `.gitignore`.
  3. Compila con `flutter build apk --release --dart-define=API_BASE_URL=https://<dirección-pública>`.
- El token de sesión se guarda cifrado con el Keystore de Android (`flutter_secure_storage`), no en texto plano.

## Pruebas

```bash
flutter test
```

Cubren la lógica de precios, el cliente de la API (errores de red, tiempo límite, 401), la sesión y la pantalla de login (golden). Si cambias el diseño del login, regenera el golden con `flutter test --update-goldens`.
