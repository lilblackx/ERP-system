import 'dart:async';
import 'dart:convert';

import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:material_ui/material_ui.dart';
import 'package:shadcn_ui/shadcn_ui.dart';
import 'package:nexoerp_vendedores/app.dart';
import 'package:nexoerp_vendedores/screens/login_screen.dart';
import 'package:nexoerp_vendedores/services/api_client.dart';
import 'package:nexoerp_vendedores/services/session.dart';
import 'package:nexoerp_vendedores/version.dart';
import 'package:provider/provider.dart';

import 'helpers/almacen_memoria.dart';
import 'helpers/fuentes.dart';

Future<void> _abrir(WidgetTester tester, Future<http.Response> Function(http.Request) respuesta) async {
  final api = ApiClient(baseUrl: 'http://servidor.test', httpClient: MockClient(respuesta), almacen: AlmacenMemoria());
  await tester.pumpWidget(
    ChangeNotifierProvider(
      create: (_) => Session(api, almacen: AlmacenLocalMemoria()),
      child: const NexoApp(home: LoginScreen()),
    ),
  );
}

Finder get _usuario => find.widgetWithText(ShadInputFormField, 'Usuario');
Finder get _clave => find.widgetWithText(ShadInputFormField, 'Clave');

http.Response _rechazo() => http.Response(
      jsonEncode({'detail': 'Usuario o clave incorrectos'}),
      401,
      headers: {'content-type': 'application/json; charset=utf-8'},
    );

void main() {
  setUpAll(cargarFuentes);

  testWidgets('sin usuario o clave avisa sin llamar al servidor', (tester) async {
    var llamadas = 0;
    await _abrir(tester, (_) async {
      llamadas++;
      return _rechazo();
    });

    await tester.enterText(_usuario, 'vendedor');
    await tester.tap(find.text('Ingresar'));
    await tester.pumpAndSettle();

    expect(find.text('No se pudo ingresar'), findsOneWidget);
    expect(find.text('Escriba su usuario y su clave.'), findsOneWidget);
    expect(llamadas, 0);
  });

  testWidgets('un rechazo conserva lo escrito y se quita al corregir', (tester) async {
    await _abrir(tester, (_) async => _rechazo());

    await tester.enterText(_usuario, 'vendedor');
    await tester.enterText(_clave, 'equivocada');
    await tester.tap(find.text('Ingresar'));
    await tester.pumpAndSettle();

    expect(find.text('Usuario o clave incorrectos'), findsOneWidget);
    expect(tester.widget<ShadInputFormField>(_usuario).controller!.text, 'vendedor');
    expect(tester.widget<ShadInputFormField>(_clave).controller!.text, 'equivocada');

    await tester.enterText(_clave, 'correcta');
    await tester.pumpAndSettle();

    expect(find.text('Usuario o clave incorrectos'), findsNothing);
  });

  testWidgets('enviar con el teclado mientras entra no repite la peticion', (tester) async {
    final respuesta = Completer<http.Response>();
    var llamadas = 0;
    await _abrir(tester, (_) {
      llamadas++;
      return respuesta.future;
    });
    await tester.enterText(_usuario, 'vendedor');
    await tester.enterText(_clave, 'clave');

    await tester.testTextInput.receiveAction(TextInputAction.done);
    await tester.pump();
    await tester.testTextInput.receiveAction(TextInputAction.done);
    await tester.pump();

    expect(llamadas, 1);

    respuesta.complete(_rechazo());
    await tester.pumpAndSettle();
  });

  testWidgets('el usuario no pasa por el corrector y se ve la version', (tester) async {
    await _abrir(tester, (_) async => _rechazo());

    final campo = tester.widget<ShadInput>(find.descendant(of: _usuario, matching: find.byType(ShadInput)));
    expect(campo.autocorrect, isFalse);
    expect(campo.enableSuggestions, isFalse);
    expect(find.text('Versión $versionApp'), findsOneWidget);
  });

  testWidgets('con poca altura no desborda y el boton se alcanza desplazando', (tester) async {
    await tester.binding.setSurfaceSize(const Size(360, 360));
    addTearDown(() => tester.binding.setSurfaceSize(null));
    await _abrir(tester, (_) async => _rechazo());

    await tester.ensureVisible(find.text('Ingresar'));
    await tester.pumpAndSettle();

    expect(tester.takeException(), isNull);
    expect(find.text('Ingresar'), findsOneWidget);
  });
}
