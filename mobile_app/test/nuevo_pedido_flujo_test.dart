import 'dart:convert';
import 'dart:io';

import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:material_ui/material_ui.dart';
import 'package:shadcn_ui/shadcn_ui.dart';
import 'package:nexoerp_vendedores/app.dart';
import 'package:nexoerp_vendedores/screens/nuevo_pedido_screen.dart';
import 'package:nexoerp_vendedores/services/api_client.dart';
import 'package:nexoerp_vendedores/widgets/comunes.dart';
import 'package:nexoerp_vendedores/services/session.dart';
import 'package:provider/provider.dart';

import 'helpers/almacen_memoria.dart';
import 'helpers/fuentes.dart';

http.Response _json(Object cuerpo, [int estado = 200]) => http.Response(
      jsonEncode(cuerpo),
      estado,
      headers: {'content-type': 'application/json; charset=utf-8'},
    );

const _cliente = {
  'id_cliente': 5,
  'nombre': 'Bodega El Sol',
  'identificacion': 'J-123',
  'telefono': '0414-0000000',
  'condicion_credito': 0,
};

const _producto = {
  'id_producto': 10,
  'codigo': 'A1',
  'nombre': 'Harina Pan',
  'precio_1': '24.00',
  'precio_2': '22.00',
  'precio_3': '20.00',
  'unidades_por_caja': '12',
  'disponible_unidades': '100',
};

const _borrador = 'borrador_pedido_sin_usuario';

class _Escenario {
  _Escenario({this.respuestaPedido, this.sinSenalAlEnviar = false});

  /// Lo que contesta el servidor al enviar el pedido; por omision, lo acepta.
  final http.Response? respuestaPedido;
  final bool sinSenalAlEnviar;
  Map<String, dynamic>? cuenta;
  final enviados = <Map<String, dynamic>>[];
  final borradores = AlmacenLocalMemoria();
  bool? resultado;
  var resultadoRecibido = false;

  http.Response responder(http.Request peticion) {
    final ruta = peticion.url.path;
    if (ruta == '/api/movil/clientes') {
      return _json({
        'items': [_cliente],
        'total': 1,
        'pagina': 1,
        'total_paginas': 1
      });
    }
    if (ruta == '/api/movil/clientes/5' && cuenta != null) return _json(cuenta!);
    if (ruta == '/api/movil/tasa') return _json({'bcv': '200.00', 'paralelo': '250.00'});
    if (ruta == '/api/movil/inventario/10') return _json(_producto);
    if (ruta == '/api/movil/inventario') {
      return _json({
        'items': [_producto],
        'total': 1,
        'pagina': 1,
        'total_paginas': 1
      });
    }
    if (ruta == '/api/movil/pedidos' && peticion.method == 'POST') {
      if (sinSenalAlEnviar) throw const SocketException('sin red');
      enviados.add(jsonDecode(peticion.body) as Map<String, dynamic>);
      return respuestaPedido ?? _json({'id': 1, 'numero': 'P-0001'}, 201);
    }
    return _json({'detail': 'ruta no prevista: $ruta'}, 404);
  }
}

Future<void> _abrir(
  WidgetTester tester,
  _Escenario escenario, {
  NuevoPedidoScreen pantalla = const NuevoPedidoScreen(),
  Size tamano = const Size(400, 1000),
  double escala = 1,
}) async {
  await tester.binding.setSurfaceSize(tamano);
  addTearDown(() => tester.binding.setSurfaceSize(null));

  final session = Session(
    ApiClient(
      baseUrl: 'http://servidor.test',
      httpClient: MockClient((peticion) async => escenario.responder(peticion)),
      almacen: AlmacenMemoria('token'),
    ),
    almacen: escenario.borradores,
  );
  await tester.pumpWidget(
    ChangeNotifierProvider.value(
      value: session,
      child: NexoApp(
        home: Builder(
          builder: (context) => Scaffold(
            body: Center(
              child: ElevatedButton(
                onPressed: () async {
                  escenario.resultado = await Navigator.of(context).push<bool>(
                    MaterialPageRoute(
                      builder: (context) => escala == 1
                          ? pantalla
                          : MediaQuery(
                              data: MediaQuery.of(context).copyWith(textScaler: TextScaler.linear(escala)),
                              child: pantalla,
                            ),
                    ),
                  );
                  escenario.resultadoRecibido = true;
                },
                child: const Text('Abrir'),
              ),
            ),
          ),
        ),
      ),
    ),
  );
  await tester.tap(find.text('Abrir'));
  await tester.pumpAndSettle();
}

Future<void> _elegirClienteYProducto(WidgetTester tester) async {
  await tester.tap(find.text('Bodega El Sol'));
  await tester.pumpAndSettle();

  await tester.tap(find.text('Toque para agregar productos'));
  await tester.pumpAndSettle();
  await tester.tap(find.text('Harina Pan'));
  await tester.pumpAndSettle();
  await tester.tap(find.text('Listo (1)'));
  await tester.pumpAndSettle();
}

Future<void> _continuar(WidgetTester tester) async {
  await tester.tap(find.text('Continuar'));
  await tester.pumpAndSettle();
}

Future<void> _enviar(WidgetTester tester) async {
  await tester.tap(find.text('Enviar pedido'));
  await tester.pumpAndSettle();
}

void main() {
  setUpAll(cargarFuentes);

  testWidgets('arma el pedido en tres pasos y manda el precio 1 sin precio_unitario', (tester) async {
    final escenario = _Escenario();
    await _abrir(tester, escenario);

    expect(find.text('Bodega El Sol'), findsOneWidget);
    await _elegirClienteYProducto(tester);
    expect(find.text('Harina Pan'), findsOneWidget);
    await _continuar(tester);
    expect(find.text('Enviar pedido'), findsOneWidget);
    await _enviar(tester);

    expect(escenario.enviados, hasLength(1));
    final pedido = escenario.enviados.single;
    expect(pedido['id_cliente'], 5);
    expect(pedido['condicion_pago'], 'contado');
    expect(pedido['id_cliente_local'], isA<String>().having((id) => id, 'no vacio', isNotEmpty));
    final linea = (pedido['items'] as List).single as Map<String, dynamic>;
    expect(linea['id_producto'], 10);
    expect(linea['cantidad'], '1');
    expect(linea['tipo_venta'], 'unidad');
    expect(linea['nivel_precio'], 'precio_1');
    // Con un precio de la lista el servidor pone el monto: el celular no manda precio_unitario.
    expect(linea.containsKey('precio_unitario'), isFalse);
    // El envio cierra la pantalla devolviendo true, para que Pedidos se recargue.
    expect(escenario.resultadoRecibido, isTrue);
    expect(escenario.resultado, isTrue);
  });

  testWidgets('con letra grande (160 %) los tres pasos no se desbordan', (tester) async {
    final escenario = _Escenario();
    await _abrir(tester, escenario, tamano: const Size(360, 740), escala: 1.6);
    expect(tester.takeException(), isNull);
    await _elegirClienteYProducto(tester);
    // Precio libre: es el estado con mas controles apilados en la tarjeta del producto.
    await tester.tap(find.text('Otro'));
    await tester.pumpAndSettle();
    await _continuar(tester);
    expect(find.text('Enviar pedido'), findsOneWidget);
    expect(tester.takeException(), isNull);
  });

  testWidgets('con precio libre manda el monto escrito', (tester) async {
    final escenario = _Escenario();
    await _abrir(tester, escenario);
    await _elegirClienteYProducto(tester);

    await tester.tap(find.text('Otro'));
    await tester.pumpAndSettle();
    // El primer campo es la cantidad; el segundo, el precio libre (precargado con el precio 1).
    await tester.enterText(find.byType(EditableText).at(1), '2.50');
    await tester.pumpAndSettle();
    await _continuar(tester);
    await _enviar(tester);

    final linea = (escenario.enviados.single['items'] as List).single as Map<String, dynamic>;
    expect(linea['nivel_precio'], 'libre');
    expect(linea['precio_unitario'], '2.50');
  });

  testWidgets('un precio libre vacio impide pasar a confirmar', (tester) async {
    final escenario = _Escenario();
    await _abrir(tester, escenario);
    await _elegirClienteYProducto(tester);

    await tester.tap(find.text('Otro'));
    await tester.pumpAndSettle();
    await tester.enterText(find.byType(EditableText).at(1), '');
    await tester.pumpAndSettle();
    await _continuar(tester);

    expect(find.textContaining('Escriba el precio de'), findsOneWidget);
    expect(find.text('Enviar pedido'), findsNothing);
    expect(escenario.enviados, isEmpty);
  });

  testWidgets('el buscador sigue abierto despues de agregar y avisa si se repite', (tester) async {
    final escenario = _Escenario();
    await _abrir(tester, escenario);
    await tester.tap(find.text('Bodega El Sol'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('Toque para agregar productos'));
    await tester.pumpAndSettle();
    expect(find.text('Cerrar'), findsOneWidget);

    await tester.tap(find.widgetWithText(FilaLista, 'Harina Pan'));
    await tester.pumpAndSettle();
    expect(find.text('Listo (1)'), findsOneWidget);

    await tester.tap(find.widgetWithText(FilaLista, 'Harina Pan'));
    await tester.pumpAndSettle();
    expect(find.text('Ese producto ya está en el pedido'), findsOneWidget);
    expect(find.text('Listo (1)'), findsOneWidget);
  });

  testWidgets('sin senal el pedido se guarda para enviarlo despues', (tester) async {
    final escenario = _Escenario(sinSenalAlEnviar: true);
    await _abrir(tester, escenario);
    await _elegirClienteYProducto(tester);
    await _continuar(tester);
    await _enviar(tester);

    await tester.tap(find.text('Guardar y enviar luego'));
    await tester.pumpAndSettle();

    expect(escenario.resultado, isTrue);
    final guardados = escenario.borradores.guardados;
    expect(guardados.keys, isNot(contains(_borrador)));
    final pendiente = (jsonDecode(guardados['pendientes_sin_usuario']!) as List).single as Map<String, dynamic>;
    expect(pendiente['cliente'], 'Bodega El Sol');
    expect(pendiente['total'], 2.0);
    expect((pendiente['cuerpo'] as Map)['id_cliente_local'], isNotEmpty);
  });

  testWidgets('avisa de facturas vencidas y muestra el total en bolivares', (tester) async {
    final escenario = _Escenario()..cuenta = {'cliente': _cliente, 'vencidas': 2, 'disponible': '0.00'};
    await _abrir(tester, escenario);
    await _elegirClienteYProducto(tester);

    expect(find.textContaining('tiene 2 facturas vencidas'), findsOneWidget);
    expect(find.text('Bs 400.00 a BCV'), findsOneWidget);
  });

  testWidgets('repetir un pedido copia sus lineas con el nivel de precio que corresponde', (tester) async {
    final escenario = _Escenario()..cuenta = {'cliente': _cliente, 'vencidas': 0, 'disponible': '0.00'};
    await _abrir(
      tester,
      escenario,
      pantalla: const NuevoPedidoScreen(
        repetir: {
          'cliente': {'id': 5, 'nombre': 'Bodega El Sol'},
          'lineas': [
            {'id_producto': 10, 'cantidad': '3.00', 'tipo_venta': 'bulto', 'precio_unitario': '22.00'},
          ],
        },
      ),
    );
    await _continuar(tester);
    await _enviar(tester);

    final linea = (escenario.enviados.single['items'] as List).single as Map<String, dynamic>;
    expect(linea, {'id_producto': 10, 'cantidad': '3', 'tipo_venta': 'bulto', 'nivel_precio': 'precio_2'});
  });

  testWidgets('empezar para un cliente con un borrador pregunta antes de reemplazarlo', (tester) async {
    final escenario = _Escenario();
    await _abrir(tester, escenario);
    await _elegirClienteYProducto(tester);
    await tester.pumpWidget(const SizedBox());

    await _abrir(tester, escenario, pantalla: const NuevoPedidoScreen(cliente: _cliente));
    await tester.tap(find.text('Seguir con ese'));
    await tester.pumpAndSettle();

    expect(find.text('Harina Pan'), findsOneWidget);
    expect(escenario.borradores.guardados.keys, contains(_borrador));
  });

  testWidgets('no deja continuar sin productos', (tester) async {
    final escenario = _Escenario();
    await _abrir(tester, escenario);
    await tester.tap(find.text('Bodega El Sol'));
    await tester.pumpAndSettle();

    await _continuar(tester);

    expect(find.text('Agregue al menos un producto'), findsOneWidget);
    expect(find.text('Enviar pedido'), findsNothing);
  });

  testWidgets('si el servidor rechaza el pedido muestra el motivo y se queda en la pantalla', (tester) async {
    final escenario = _Escenario(respuestaPedido: _json({'detail': 'Stock insuficiente de Harina Pan'}, 400));
    await _abrir(tester, escenario);
    await _elegirClienteYProducto(tester);
    await _continuar(tester);
    await _enviar(tester);

    expect(find.text('Stock insuficiente de Harina Pan'), findsOneWidget);
    expect(find.text('Enviar pedido'), findsOneWidget);
    expect(escenario.resultadoRecibido, isFalse);
    expect(escenario.borradores.guardados.keys, contains(_borrador));
  });

  testWidgets('el pedido sin enviar se recupera al volver a abrir, con el mismo id local', (tester) async {
    final escenario = _Escenario(respuestaPedido: _json({'detail': 'Sin conexión con la base'}, 503));
    await _abrir(tester, escenario);
    await _elegirClienteYProducto(tester);
    await tester.tap(find.byIcon(LucideIcons.plus).last);
    await tester.pumpAndSettle();
    await _continuar(tester);
    await tester.enterText(find.byType(EditableText).last, 'Entregar temprano');
    await _enviar(tester);

    // La app se cierra (o vence la sesion) y despues el vendedor vuelve a entrar en "Nuevo pedido".
    await tester.pumpWidget(const SizedBox());
    await _abrir(tester, escenario);

    expect(find.text('Se recuperó el pedido sin enviar'), findsOneWidget);
    expect(find.text('Harina Pan'), findsOneWidget);
    await _continuar(tester);
    await _enviar(tester);

    expect(escenario.enviados, hasLength(2));
    expect(escenario.enviados.last, escenario.enviados.first);
    expect(escenario.enviados.last['observaciones'], 'Entregar temprano');
    expect((escenario.enviados.last['items'] as List).single['cantidad'], '2');
  });

  testWidgets('empezar de nuevo borra el pedido recuperado', (tester) async {
    final escenario = _Escenario();
    await _abrir(tester, escenario);
    await _elegirClienteYProducto(tester);
    await tester.pumpWidget(const SizedBox());
    await _abrir(tester, escenario);

    await tester.tap(find.text('Empezar de nuevo'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('Descartar'));
    await tester.pumpAndSettle();

    expect(find.text('Se recuperó el pedido sin enviar'), findsNothing);
    expect(find.text('Bodega El Sol'), findsOneWidget);
    expect(escenario.borradores.guardados.keys, isNot(contains(_borrador)));
  });

  testWidgets('enviado el pedido, no queda borrador', (tester) async {
    final escenario = _Escenario();
    await _abrir(tester, escenario);
    await _elegirClienteYProducto(tester);
    await _continuar(tester);
    await _enviar(tester);

    expect(escenario.borradores.guardados.keys, isNot(contains(_borrador)));
  });

  testWidgets('si el pedido ya habia llegado distinto, lo dice y vuelve a Pedidos', (tester) async {
    const mensaje = 'El pedido P-0001 ya había llegado al servidor y los cambios no se guardaron.';
    final escenario = _Escenario(respuestaPedido: _json({'detail': mensaje}, 409));
    await _abrir(tester, escenario);
    await _elegirClienteYProducto(tester);
    await _continuar(tester);
    await _enviar(tester);

    expect(find.text(mensaje), findsOneWidget);
    expect(escenario.borradores.guardados.keys, isNot(contains(_borrador)));
    await tester.tap(find.text('Ver mis pedidos'));
    await tester.pumpAndSettle();
    expect(escenario.resultado, isTrue);
  });
}
