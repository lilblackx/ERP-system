import 'dart:convert';

import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:material_ui/material_ui.dart';
import 'package:nexoerp_vendedores/screens/nuevo_pedido_screen.dart';
import 'package:nexoerp_vendedores/services/api_client.dart';
import 'package:nexoerp_vendedores/services/session.dart';
import 'package:nexoerp_vendedores/theme.dart';
import 'package:provider/provider.dart';

import 'helpers/almacen_memoria.dart';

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

class _Escenario {
  _Escenario({this.respuestaPedido});

  /// Lo que contesta el servidor al enviar el pedido; por omision, lo acepta.
  final http.Response? respuestaPedido;
  final enviados = <Map<String, dynamic>>[];
  bool? resultado;
  var resultadoRecibido = false;

  http.Response responder(http.Request peticion) {
    final ruta = peticion.url.path;
    if (ruta == '/api/movil/clientes') {
      return _json({'items': [_cliente], 'total': 1, 'pagina': 1, 'total_paginas': 1});
    }
    if (ruta == '/api/movil/inventario') {
      return _json({'items': [_producto], 'total': 1, 'pagina': 1, 'total_paginas': 1});
    }
    if (ruta == '/api/movil/pedidos' && peticion.method == 'POST') {
      enviados.add(jsonDecode(peticion.body) as Map<String, dynamic>);
      return respuestaPedido ?? _json({'id': 1, 'numero': 'P-0001'}, 201);
    }
    return _json({'detail': 'ruta no prevista: $ruta'}, 404);
  }
}

Future<void> _abrir(WidgetTester tester, _Escenario escenario) async {
  await tester.binding.setSurfaceSize(const Size(400, 1000));
  addTearDown(() => tester.binding.setSurfaceSize(null));

  final session = Session(
    ApiClient(
      baseUrl: 'http://servidor.test',
      httpClient: MockClient((peticion) async => escenario.responder(peticion)),
      almacen: AlmacenMemoria('token'),
    ),
  );
  await tester.pumpWidget(
    ChangeNotifierProvider.value(
      value: session,
      child: MaterialApp(
        theme: buildNexoTheme(),
        home: Builder(
          builder: (context) => Scaffold(
            body: Center(
              child: ElevatedButton(
                onPressed: () async {
                  escenario.resultado = await Navigator.of(context).push<bool>(
                    MaterialPageRoute(builder: (_) => const NuevoPedidoScreen()),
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

  testWidgets('con precio libre manda el monto escrito', (tester) async {
    final escenario = _Escenario();
    await _abrir(tester, escenario);
    await _elegirClienteYProducto(tester);

    await tester.tap(find.text('Otro'));
    await tester.pumpAndSettle();
    // El primer campo es la cantidad; el segundo, el precio libre (precargado con el precio 1).
    await tester.enterText(find.byType(TextField).at(1), '2.50');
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
    await tester.enterText(find.byType(TextField).at(1), '');
    await tester.pumpAndSettle();
    await _continuar(tester);

    expect(find.textContaining('Escriba el precio de'), findsOneWidget);
    expect(find.text('Enviar pedido'), findsNothing);
    expect(escenario.enviados, isEmpty);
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
  });
}
