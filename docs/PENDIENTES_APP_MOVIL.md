# Pendientes de la app móvil de vendedores

Lista de mejoras, correcciones y funcionalidades nuevas para seguir luego. Creada el 2026-12-09 tras revisar el código de `mobile_app/` y de la API (`app/api/app.py`). Actualizada el mismo día después de hacer las secciones A y C originales.
Estado general del proyecto: ver `ESTADO_APP_MOVIL_PEDIDOS.md`.

Leyenda: `[ ]` pendiente · `[x]` hecho y verificado.

## A. Ya hecho y verificado (2026-12-09)

Verificado con `pytest` (165 pruebas de la API y pedidos), `flutter test` (51 pruebas), `flutter analyze` (sin avisos) y en el teléfono real (Samsung SM-A576B).

- [x] **Tiempo límite en las llamadas a la API:** 15 s, y 45 s para el PDF (`mobile_app/lib/services/api_client.dart`). Antes la app se quedaba en la pantalla azul si la API no respondía.
- [x] **Mensajes claros** cuando falla la red ("No se pudo conectar con el servidor…") en lugar del texto técnico de la excepción.
- [x] **Un error pasajero del servidor** (500, 429, 503) ya no borra la sesión guardada; solo un 401 la borra (`session.dart`). Si el token vence con la app abierta, la app vuelve al login.
- [x] **Token cifrado** con `flutter_secure_storage` (Keystore de Android) en lugar de `SharedPreferences` (`lib/services/almacen_token.dart`). Probado en el teléfono: la sesión sobrevive a cerrar la app por completo.
- [x] **Firma de release:** `android/app/build.gradle.kts` firma con `android/key.properties` si existe (ejemplo en `android/key.properties.example`; `.gitignore` excluye `key.properties`, `*.jks` y `*.keystore`). Sin ese archivo cae a la llave de debug y avisa. **Falta crear el keystore** (ver punto 1).
- [x] **"Mi perfil" sin consulta extra:** usa los datos de `Session.user`.
- [x] **Lista de pedidos sin consultas repetidas:** `PedidoService.detalles_de()` arma los datos de toda la página con una consulta de productos; antes eran 2 consultas por pedido (`app/services/pedidos.py`, `app/api/app.py`). Probado en el teléfono con datos reales.
- [x] **Migración a `material_ui`:** los 17 archivos que usaban `package:flutter/material.dart` (obsoleto en Flutter 3.50). `flutter analyze` pasó de 17 avisos a 0; la imagen de referencia del login no cambió.
- [x] **`nuevo_pedido_screen.dart` separado:** de unas 970 a 532 líneas. Los componentes están en `lib/screens/nuevo_pedido/` (`item_pedido`, `indicador_pasos`, `tarjeta_item`, `selector_busqueda`).
- [x] **Pruebas nuevas (51 en total):** `api_client_test`, `session_test`, `item_pedido_test` (precios, comisión, stock) y `nuevo_pedido_flujo_test` (flujo de tres pasos de la pantalla, precio libre, errores del servidor). Se quitó el `widget_test.dart` de relleno.
- [x] **README de `mobile_app/`** reescrito: API solo en `127.0.0.1`, `adb reverse`, configuraciones de ejecución, regla de https y firma de release.
- [x] **Configuraciones de ejecución** en `mobile_app/.run/`: "Telefono (flutter run)" e "Instalar en telefono".

## B. Pendientes que necesitan una decisión o una acción tuya

1. [ ] **Crear el keystore de release.** Es un secreto que debes guardar y respaldar tú: si se pierde no se pueden publicar actualizaciones. Pasos en el README (`keytool …`) y en `android/key.properties.example`.
2. [ ] **Cómo llega el teléfono a la API en producción.** La API escucha solo en `127.0.0.1` a propósito (`app/api/servidor.py`) y el release exige `https://` (`main.dart`). El camino previsto es Tailscale Serve. Falta configurarlo en el servidor. No usar `--host 0.0.0.0`: la clave y el token viajarían sin cifrar.
3. [x] **Cerrar sesión invalida el token en el servidor** (2026-12-09). Contador `usuarios.sesion_movil` (migración `0101`, ya aplicada a `distribuidora_dj`): el token lleva el dato `sv`, `POST /api/movil/logout` suma 1 y los tokens anteriores dan 401. Se eligió un contador y no una lista de tokens revocados para no tener una tabla que limpiar. La app avisa al servidor al cerrar sesión (4 s máximo; sin red cierra igual en el teléfono) y, si el token ya venció, no llama al servidor. Probado: 90 pruebas de la API, 57 de Flutter, `flutter analyze` sin avisos. **Efectos:** cerrar sesión en un teléfono cierra la del mismo usuario en los demás; los tokens emitidos antes de este cambio (sin `sv`) dan 401 y obligan a iniciar sesión una vez; en cualquier otra base (producción) hay que correr `python -m app.db.migrar` antes de arrancar la API. **Falta:** probarlo en el teléfono real (hay que reiniciar la API de desarrollo).
4. [ ] **Nombre de paquete con mayúsculas** (`com.distribuidoradJ.nexoerp_vendedores`). Cámbialo antes de publicar; después obliga a reinstalar.

## C. Mantenimiento pendiente

5. [x] **Pruebas de las demás pantallas** (2026-12-09): `test/pantallas_test.dart`, 29 pruebas de clientes, inventario, facturas (lista, detalle, pagos, PDF), detalle de pedido (anular con y sin motivo, cancelar, rechazo del servidor) y reportes (ventas, comisiones, periodos, vacío, error). Total: 86 pruebas Flutter; `flutter analyze` sin avisos. Las pruebas destaparon dos fallos reales, ya corregidos: (a) `PedidoDetalleScreen` liberaba el controlador del motivo mientras el diálogo aún se cerraba (ahora el diálogo `_DialogoAnular` es dueño de su controlador); (b) la fila "% vs. periodo anterior" de Reportes no tenía `Flexible` y desbordaba con texto ancho. Limitación: la fuente de las pruebas (Ahem) es el doble de ancha que Roboto, así que no detectan desbordes reales de pantalla; eso se revisa en el teléfono o con letra grande (punto 34).
6. [x] **Probado en el teléfono** (2026-12-09): con la API apagada la app muestra el mensaje de conexión, tanto al abrir como dentro de "Nuevo pedido"; con el token vencido al abrir la app, va al login; y el cierre de sesión invalida el token en el servidor (punto 3). Esta prueba destapó un fallo real: con el token vencido *dentro* de una pantalla secundaria (p. ej. "Nuevo pedido") la app se quedaba en esa pantalla con el error "Sesión inválida o expirada" porque tapaba al login. Corregido en `lib/app_gate.dart`: al cerrarse la sesión se descartan todas las pantallas apiladas y se ve el login. Probado en `test/app_gate_test.dart` (3 pruebas: token vencido y cierre manual con una pantalla encima). **Falta:** reinstalar la app y confirmarlo en el teléfono.
7. [ ] **Anular un pedido y crear uno nuevo desde el teléfono** con datos reales. **Bloqueado:** la base de desarrollo no tiene licencia activa y el ERP bloquea las escrituras ("modo solo lectura"); no se debe saltar. Hay que activar la licencia por el flujo normal del ERP. Detalle menor al probarlo: el mensaje de licencia termina en ".." (doble punto).

## D. Entorno de desarrollo

8. [ ] **Disco C: justo** (6,9 GB libres el 2026-12-09; luego 17,9 GB). Una compilación falló con "Espacio en disco insuficiente". D: tiene unos 460 GB libres. Plan acordado, aún sin hacer:
    - Mover la caché de Gradle a D: (`GRADLE_USER_HOME`).
    - Mover la caché de Pub a D: (`PUB_CACHE`).
    - Revisar cuánto ocupa Docker Desktop en C: (la imagen de disco se mueve desde sus ajustes).
    - Antes de mover: cerrar Android Studio y detener los daemons de Gradle.
9. [ ] **Claves de prueba.** `vendedor1` y `admin` tienen claves temporales fijadas el 2026-12-09. Cambiarlas desde el módulo Usuarios antes de usar la app con vendedores reales.
10. [ ] **API en la consola de desarrollo** (`python -m app.api`): se detiene al cerrar la sesión y genera un secreto nuevo en cada arranque, lo que cierra las sesiones de los teléfonos. Para uso continuo, instalar el servicio de Windows (`python -m app.servicio_api_movil instalar`).
11. [ ] **La compilación de debug tarda unos 3 minutos** (186 s el 2026-12-09, con las librerías nativas nuevas). Para cambios de código usar "Telefono (flutter run)" y hot reload (`r`).

## E. Funcionalidades útiles (datos o endpoints que ya existen)

12. [x] **Pedidos sin conexión.** El servidor ya tiene `id_cliente_local` para evitar duplicados. Falta una cola local que guarde el pedido sin señal y lo envíe al volver la red. *Hecho 2026-12-21: cola local (`cola_pedidos.dart`); se envía al abrir o volver a la app, o con «Enviar ahora». Sin probar en teléfono.*
13. [x] **Tasa BCV y bolívares.** El endpoint `/api/movil/tasa` existe y la app no lo usa. Mostrar totales en `$` y en Bs, y la tasa del día en el inicio. *Hecho 2026-12-21: total en Bs en el pedido nuevo (tasa del día) y en la factura (tasa de la factura).*
14. [x] **Repetir último pedido** de un cliente: copiarlo al carrito. *Hecho 2026-12-21: «Repetir pedido» en el detalle del pedido.*
15. [ ] **Acciones en el cliente:** llamar, escribir por WhatsApp y abrir la dirección en el mapa (`url_launcher`). *Parcial 2026-12-21: llamar, WhatsApp, cuenta y nuevo pedido desde la ficha. Falta abrir el mapa.*
16. [x] **Aviso de crédito al pedir.** La app recibe `limite_credito` y solo lo muestra en el cliente. Avisar si el total del pedido lo supera. *Hecho 2026-12-21: avisa crédito disponible superado y facturas vencidas.*
17. [ ] **Búsqueda de productos más rápida:** escáner de código de barras (`mobile_scanner`) y filtro por categoría (la API ya envía `categoria`).
18. [x] **Caché de clientes e inventario** para verlos sin red, con la fecha de la última actualización. *Hecho 2026-12-21: copia de clientes, inventario y tasa (`catalogo_local.dart`); sin señal se muestra un aviso, aún sin la fecha de la copia.*

(Corrección: la lista anterior incluía "filtros de estado en Pedidos". Ya existen en la app: Todos, Enviados, Aprobados, Facturados…)

## F. Ideas para darle un plus

19. [ ] **Pantalla de inicio con tablero:** ventas de hoy y del mes, comisión acumulada, pedidos pendientes y clientes que llevan tiempo sin comprar (los datos salen de los reportes). *Parcial 2026-12-21: ventas y comisión del mes y cartera vencida sobre la lista de pedidos.*
20. [ ] **Notificaciones push** cuando un pedido se factura o se anula, o un producto vuelve a tener stock (Firebase Cloud Messaging). *Parcial 2026-12-21: la app avisa al abrir Pedidos qué cambió de estado. Las push necesitan un proyecto de Firebase.*
21. [ ] **Entrada con huella o rostro** (`local_auth`).
22. [x] **Cuentas por cobrar:** saldo y facturas vencidas por cliente, con recordatorio de cobro por WhatsApp. *Hecho 2026-12-21: «Ver cuenta» en la ficha del cliente.*
23. [ ] **Visitas y ruta del día:** clientes a visitar, check-in con GPS y notas.
24. [ ] **Compartir el pedido como PDF o imagen** por WhatsApp (hoy solo se comparte el PDF de la factura).
25. [ ] **Cotizaciones:** un pedido que no reserva stock y se convierte en pedido al confirmar el cliente.
26. [ ] **Modo oscuro** y diseño para tabletas. *2026-12-22: con shadcn_ui el modo oscuro es definir un segundo `ShadColorScheme` en `theme.dart`; falta decidir la paleta.*
27. [ ] **Aviso de versión nueva** y reporte de fallos (Crashlytics). *Parcial 2026-12-21: el servidor puede exigir versión mínima (`API_MOVIL_VERSION_MINIMA`). Falta el reporte de fallos.*

## G. UX / UI (análisis del 2026-12-09, hecho leyendo el código; falta verificar en el teléfono)

Contrastes medidos con la regla WCAG AA (4.5:1 para texto normal).

**Accesibilidad y legibilidad**

28. [x] **Texto gris claro ilegible.** `textLight` (#94A3B8) sobre blanco da 2.56:1. Usarlo solo en elementos decorativos; para texto, `textMuted` (#64748B, 4.55:1 sobre `contentBg`, justo al límite). *Hecho 2026-12-21.*
29. [x] **Chips de estado con poco contraste.** Ámbar sobre amarillo claro (Pendiente, Parcial, Vencida) da 2.86:1 y verde sobre verde claro (Pagada, Facturada) 3.0:1. Oscurecer el texto (por ejemplo #92400E y #166534) o usar texto oscuro con fondo de color. *Hecho 2026-12-21.*
30. [x] **Verde de éxito sobre blanco** (stock disponible, pagos, comisión estimada): 3.3:1. Oscurecerlo a #15803D o similar. *Hecho 2026-12-21.*
31. [x] **Estado solo por color.** *Hecho 2026-12-22 en el inventario: icono + texto ("Sin stock" / "80 und"). El "stock bajo" no existe porque la API no manda el mínimo; si se quiere, hay que añadir `stock_minimo` a `_serializar_producto`.* Original: En el inventario el stock se distingue por verde/rojo y en los chips solo cambia el color. Añadir icono o texto ("Sin stock", "Stock bajo") para quien no distingue colores.
32. [ ] **Casi sin etiquetas para lectores de pantalla** (TalkBack): solo hay `tooltip` en 4 botones. Faltan `Semantics` en tarjetas de lista, gráfico de barras, indicador de pasos y botones de cantidad (+/−). *Parcial 2026-12-21: etiquetas en botones de cantidad, indicador de pasos y gráfico. Falta probar con TalkBack.*
33. [x] **Áreas táctiles pequeñas.** Los botones +/− de cantidad, los chips de precio (`P1 · $…`) y el selector Und/Caja usan densidad compacta (por debajo de 48 dp). Subirlos a 48 dp; es el punto donde más se toca al tomar un pedido. *Hecho 2026-12-21.*
34. [x] **Tamaño de letra del sistema.** *Hecho 2026-12-22: pruebas a 160 % en pantalla de 360 (clientes, inventario, reportes y los tres pasos del nuevo pedido) y revisión en el emulador. Corregido: Contado/Crédito, Ventas/Comisiones, la fila cantidad+Und/Caja y la barra inferior del pedido se desbordaban; la barra superior limita la letra a 120 %.* Original: Hay muchos `fontSize` fijos de 11–13 y filas con ancho justo. Probar con letra al 130–200 % para ver desbordes (tarjeta de totales, chips de periodo, tarjetas de lista).

**Navegación y flujo**

35. [x] **Filas de chips con scroll horizontal sin indicio.** *Hecho 2026-12-22: `FilaDesplazable` desvanece el borde derecho mientras haya más opciones.* Original: Estados en Pedidos (7 chips) y periodos en Reportes (6 chips) esconden opciones a la derecha. Añadir un degradado en el borde o reducir a menos chips.
36. [x] **Inventario sin detalle.** *Hecho 2026-12-22: al tocar un producto se abre su ficha con precios 1 a 3 (por caja y por unidad), presentación, cajas, stock y apartado. Falta el botón "Agregar a pedido".* Original: Es solo lectura y no muestra los 4 niveles de precio, la presentación por caja ni el stock por unidad/caja al tocar. Añadir hoja de detalle con "Agregar a pedido".
37. [ ] **Clientes sin acciones** al abrir la ficha (llamar, WhatsApp, mapa, nuevo pedido para ese cliente). Ver punto 15; aquí lo importante es el botón "Nuevo pedido" desde la ficha. *Parcial 2026-12-21: ver punto 15.*
38. [ ] **Reportes: gráfico de barras no navegable.** Solo responde al toque o arrastre; no tiene ejes con montos ni equivalente para lector de pantalla. Añadir eje con el máximo y descripción en texto.
39. [ ] **Detalle de factura:** el botón de PDF está fijo abajo y no hay acción para la factura (por ejemplo, compartir por WhatsApp directo). Revisar que no tape el último producto en pantallas pequeñas.
40. [x] **Recuperar clave:** *Hecho 2026-12-22: checklist en vivo con las mismas reglas del servidor y ojo para mostrar la clave.* Original: las reglas de la clave nueva se muestran en texto de 12 px, sin validación en vivo; el error llega solo al enviar. Mostrar checklist que se marca al escribir, y botón de mostrar/ocultar clave (el login ya lo tiene).
41. [x] **Recuperar clave: sangría rota** en `recuperar_clave_screen.dart`. *Hecho 2026-12-22: la pantalla se reescribió con shadcn_ui y se formateó (sección I).*

**Consistencia visual y textos**

42. [ ] **Tarjeta del nuevo pedido muy cargada:** nombre, cantidad, Und/Caja, 5 chips de precio, precio libre, avisos de comisión, de lista y de stock, todo apilado. Plegar los chips de precio en un selector y mostrar un solo aviso a la vez.
43. [ ] **Avisos con el mismo color para cosas distintas.** Ámbar se usa para "bajo precio 1", "sin stock suficiente" y estados Pendiente. Diferenciar gravedad: informativo (azul), advertencia (ámbar), bloqueo (rojo).
44. [ ] **Tratamiento y tono:** los mensajes usan "usted" ("Ingrese su usuario") pero algunos botones y avisos son impersonales. Fijar una guía de textos y revisar errores genéricos.
45. [ ] **Solo dólares.** Montos con `$` sin tasa ni Bs. Ver punto 13.
46. [ ] **Sin modo oscuro ni diseño para tableta** (punto 26): colores fijos en `NexoColors` y pantallas de una columna con tarjetas a todo el ancho.
47. [ ] **Estados vacíos y de error mejorables:** *Parcial 2026-12-22: la lista de pedidos vacía explica qué tocar.* hay mensaje con icono y "Reintentar", pero no hay ilustración ni acción útil (por ejemplo "Crear primer pedido" cuando la lista está vacía).
48. [ ] **Falta verificar en el teléfono:** nuevo pedido en sus 3 pasos, la pantalla de inicio, el detalle de pedido y de factura, y el teclado sobre el login (ya se vio que desplaza el campo Clave y hace fallar el toque).

**Hallazgos confirmados en el teléfono (2026-12-09, Samsung SM-A576B)**

49. [x] **Error: la barra "Contado y crédito" no se ve** en Reportes. Queda un hueco en blanco sobre la leyenda. Causa probable: en `_BarraDividida` (`reportes_screen.dart`) el `Row` no tiene `crossAxisAlignment: CrossAxisAlignment.stretch`, así que los `ColoredBox` hijos miden 0 de alto. Arreglo de una línea. *Hecho 2026-12-21: corregido antes; estaba sin marcar.*
50. [x] **Primera petición tras reabrir la app falla** con "No se pudo conectar con el servidor" aunque la API y el túnel responden (pasó en Facturas; "Reintentar" lo resolvió). Probablemente una conexión HTTP vieja. Reintentar una vez de forma automática las peticiones GET que fallen por `IOException`. *Hecho 2026-12-21: corregido antes; estaba sin marcar.*
51. [x] **Un solo día en el gráfico de barras** *(ya limitado a 32 px por barra; estaba sin marcar)* ocupa todo el ancho y 140 px de alto: parece un bloque, no un gráfico. Limitar el ancho máximo de cada barra (por ejemplo 32 px, centrada).
52. [ ] **Texto de búsqueda cortado** en Clientes: "Buscar cliente por nombre, código o …". Acortarlo ("Buscar cliente").
53. [x] **Chips cortados a la derecha** *(resuelto con el punto 35)* ("Facturados" en Pedidos, "Otro…" en Reportes): el recorte funciona como indicio de scroll, pero no hay degradado ni flecha (ver punto 35).
54. [ ] **Montos del ranking de Reportes** (clientes y productos) salen más pequeños y con menos peso que el resto de montos de la app. Unificar con el estilo de `TarjetaLista`.
55. [ ] **Darle identidad propia a la interfaz.** Hoy se ve genérica: es Material 3 casi de fábrica (tarjetas blancas con borde, chips y barra de navegación estándar, encabezado azul plano). El rediseño debe mantener la identidad del ERP de escritorio (azul `#12459B` y su paleta de `NexoColors`, tono sobrio y profesional) y aportar carácter propio. Antes de tocar nada:
    - Revisar las pantallas del ERP en `app/ui` para fijar qué se conserva (colores, logo "N", tono) y qué se puede cambiar (tipografía, formas, jerarquía, iconografía).
    - Ideas a evaluar: tipografía con personalidad para títulos y cifras (números tabulares en montos), encabezados con más jerarquía (cifra del día), tarjetas con acento de color por estado en el borde, iconos propios del negocio (cajas, bodega) en lugar de los genéricos, estados vacíos con ilustración, microanimaciones al agregar al pedido.
    - Hacerlo desde `theme.dart` y los widgets de `comunes.dart` para que el cambio llegue a todas las pantallas a la vez; conviene decidirlo junto con los puntos 28–31 (contrastes) y 46 (modo oscuro), porque tocan la misma paleta.
    - Proponer 2 o 3 direcciones con una pantalla de muestra antes de aplicarlo a toda la app.

Corrección al punto 31: en el inventario el stock agotado ya dice "Sin stock" con texto; lo que sigue dependiendo solo del color es el stock bajo, que no se distingue del normal (ambos verde).

Bien en el teléfono: Pedidos, Clientes, Inventario y Facturas cargan con datos reales, el mensaje de sin conexión aparece con botón Reintentar (esto cubre el punto 6, parte del mensaje) y la sesión se conserva al reabrir.

## H. Correcciones del 2026-12-21 (sin probar en teléfono)

- [x] El rol VENDEDOR puede ver clientes, ventas y tasas (migración `0119`). **Efecto en el escritorio:** esos usuarios ven también Clientes, Facturación y Control de tasas, acotados a sus clientes y facturas; se puede quitar desde Roles.
- [x] El detalle de una factura anulada ya no da error 500.
- [x] Reenviar un pedido cambiado responde 409 en vez de "enviado".
- [x] El servicio de Windows espera a la base al arrancar y sale con error si el servidor se cae.
- [x] El pedido a medio armar se guarda y se recupera.
- [x] "Disponible" descuenta el stock mínimo; detalle de factura con subtotales, IVA, descuento y saldo.
- [x] API: `/docs` cerrado (se abre con `API_MOVIL_DOCS=1`), mensajes de validación en texto, máximo 200 productos por pedido, `GET /api/movil/estado`, y recuperar clave ya no revela si un usuario existe.
- [x] El buscador de productos queda abierto para agregar varios y carga más al bajar.

## I. Migración a shadcn_ui (2026-12-22)

Toda la interfaz pasó de Material 3 a `shadcn_ui` 0.61 con iconos Lucide; la paleta `NexoColors` se conserva.

- `lib/app.dart` monta `ShadApp.custom` con un `MaterialApp` dentro (así siguen Scaffold, AppBar, NavigationBar, Navigator y ScaffoldMessenger). `lib/theme.dart` define `buildShadTheme()` y `ajustarMaterial()`.
- Componentes propios en `lib/widgets/comunes.dart`: `avisar` (toast), `confirmar` (diálogo), `OpcionFiltro`, `BotonIcono`, `FilaLista`, `AvatarInicial`.
- Siguen siendo Material: Scaffold, AppBar, barra de navegación inferior, spinners y el arrastrar para refrescar (shadcn no tiene equivalentes).
- La fuente pasa a ser Geist (la de shadcn_ui). En los tests hay que cargarla (`test/helpers/fuentes.dart`, `setUpAll(cargarFuentes)`); sin eso el texto se mide con cuadrados anchos y se desborda.
- **Costo:** 20 dependencias nuevas y un APK más grande. `shadcn_ui` es 0.x: el `^0.61.2` solo admite parches; revisar cambios al subir de versión.
- Verificado en emulador (login, pedidos, clientes, reportes, nuevo pedido en 3 pasos, perfil, diálogos). **Falta** verlo en el teléfono real.

## J. Ciclo de pruebas en emulador con datos reales (2026-12-22)

Base `distribuidora_dj_pedidos` con licencia de prueba activa y API local. Recorrido: pedido de contado, pedido a crédito con precio libre, aprobación y facturación desde el servicio de pedidos, abono parcial, Pedidos, Facturas (búsqueda y detalle), Clientes (ficha y cuenta), Inventario, Reportes (ventas y comisiones), pedido sin conexión → cola → envío al volver la red, anular con motivo, repetir pedido, cerrar sesión, clave incorrecta y volver a entrar. Las cifras coinciden entre pantallas (ventas $22.30, comisión pendiente $1.50, deuda $6.10, disponible $493.90 de $500).

Corregido a raíz de la prueba:
- [x] El resumen de Pedidos (ventas, comisión, vencido) no se actualizaba al arrastrar para refrescar ni al cambiar de filtro: ahora se recarga con cada primera página.
- [x] Detalle de factura y de pedido: "credito" → "Crédito", "5 unidad" → "5 unidades", "2 bulto" → "2 cajas".
- [x] "Und/Caja" quedaba pegado al "+" en la fila de cantidad; ahora va al borde derecho.
- [x] "Caja" deshabilitada (producto sin caja configurada) se ve atenuada.
- [x] Contado/Crédito y los botones de Continuar/Enviar solo ocupan todo el ancho con letra del sistema muy grande; con letra normal quedan con el icono junto al texto.

Observado y sin cambiar:
- [ ] Sin conexión, abrir el selector de productos tarda hasta el límite de red (15 s) antes de usar la copia local. Conviene mostrar la copia al instante y refrescar detrás.
- [ ] El aviso emergente (toast) tapa la barra de navegación unos segundos.
- [ ] El campo de búsqueda de Facturas crece de alto al escribir (aparece el botón de borrar).
- [ ] El rol en "Mi perfil" sale en mayúsculas (VENDEDOR).
- [ ] No se probó "Ver PDF · compartir o descargar" (abre una app externa) ni la recuperación de clave por correo (enviaría un correo real).
- Las horas de pedidos (UTC del contenedor) y facturas (hora de Windows) difieren 4 h solo en este entorno de prueba.

## Orden sugerido

1. Salida a producción: puntos 1, 2 y 4.
2. Lo que más se nota: 12, 13 y 19.
3. Rápidos de hacer: 14, 15 y 16.
4. UX rápidos y de alto impacto: 28–31 (contrastes), 33 (áreas táctiles), 41 (formato) y 48 (verificar en el teléfono).
5. En cualquier momento: 8 (liberar espacio en C:).
