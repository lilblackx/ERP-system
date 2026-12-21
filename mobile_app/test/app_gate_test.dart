import 'dart:convert';

import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:material_ui/material_ui.dart';
import 'package:nexoerp_vendedores/app_gate.dart';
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

const _perfil = {'id': 7, 'nombre': 'Vendedor Prueba', 'usuario': 'vendedor1', 'rol': 'VENDEDOR'};

/// Abre la app ya con sesion, y apila una pantalla encima como lo hacen "Nuevo pedido" o los detalles.
Future<Session> _abrirConPantallaApilada(WidgetTester tester, {int? estadoDeClientes}) async {
  await tester.binding.setSurfaceSize(const Size(400, 1000));
  addTearDown(() => tester.binding.setSurfaceSize(null));

  final session = Session(
    ApiClient(
      baseUrl: 'http://servidor.test',
      httpClient: MockClient((peticion) async {
        final ruta = peticion.url.path;
        if (ruta == '/api/movil/perfil') return _json(_perfil);
        if (ruta == '/api/movil/facturas' && estadoDeClientes != null) {
          return _json({'detail': 'Sesión inválida o expirada'}, estadoDeClientes);
        }
        if (peticion.method == 'POST') return http.Response('', 204);
        return _json({'items': <Object>[], 'total': 0, 'pagina': 1, 'total_paginas': 1});
      }),
      almacen: AlmacenMemoria('token'),
    ),
    almacen: AlmacenLocalMemoria(),
  );
  await session.initialize();
  await tester.pumpWidget(
    ChangeNotifierProvider.value(
      value: session,
      child: MaterialApp(theme: buildNexoTheme(), home: const AppGate()),
    ),
  );
  await tester.pumpAndSettle();

  tester.state<NavigatorState>(find.byType(Navigator)).push(
        MaterialPageRoute<void>(builder: (_) => const Scaffold(body: Text('Pantalla apilada'))),
      );
  await tester.pumpAndSettle();
  expect(find.text('Pantalla apilada'), findsOneWidget);
  return session;
}

void main() {
  testWidgets('con sesion muestra la app y no el login', (tester) async {
    await _abrirConPantallaApilada(tester);

    expect(find.text('Iniciar sesión'), findsNothing);
  });

  testWidgets('si el token vence con una pantalla abierta encima, vuelve al login y la descarta', (tester) async {
    final session = await _abrirConPantallaApilada(tester, estadoDeClientes: 401);

    await expectLater(session.api.facturas(), throwsA(isA<ApiException>()));
    await tester.pumpAndSettle();

    expect(find.text('Pantalla apilada'), findsNothing);
    expect(find.text('Iniciar sesión'), findsOneWidget);
  });

  testWidgets('al cerrar sesion con una pantalla abierta encima, tambien vuelve al login', (tester) async {
    final session = await _abrirConPantallaApilada(tester);

    await session.logout();
    await tester.pumpAndSettle();

    expect(find.text('Pantalla apilada'), findsNothing);
    expect(find.text('Iniciar sesión'), findsOneWidget);
  });
}
