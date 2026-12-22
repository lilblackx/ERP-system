import 'dart:convert';

import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:material_ui/material_ui.dart';
import 'package:nexoerp_vendedores/app.dart';
import 'package:nexoerp_vendedores/screens/recuperar_clave_screen.dart';
import 'package:nexoerp_vendedores/services/api_client.dart';
import 'package:nexoerp_vendedores/services/session.dart';
import 'package:nexoerp_vendedores/widgets/comunes.dart';
import 'package:provider/provider.dart';
import 'package:shadcn_ui/shadcn_ui.dart';

import 'helpers/almacen_memoria.dart';
import 'helpers/fuentes.dart';

Future<void> _abrirPasoDelCodigo(WidgetTester tester) async {
  await tester.binding.setSurfaceSize(const Size(400, 1400));
  addTearDown(() => tester.binding.setSurfaceSize(null));
  final session = Session(
    ApiClient(
      baseUrl: 'http://servidor.test',
      httpClient: MockClient(
        (_) async => http.Response(
          jsonEncode({'mensaje': 'Le enviamos un código.'}),
          200,
          headers: {'content-type': 'application/json; charset=utf-8'},
        ),
      ),
      almacen: AlmacenMemoria(),
    ),
    almacen: AlmacenLocalMemoria(),
  );
  await tester.pumpWidget(
    ChangeNotifierProvider.value(value: session, child: const NexoApp(home: RecuperarClaveScreen())),
  );
  await tester.pumpAndSettle();
  await tester.enterText(find.byType(EditableText), 'vendedor');
  await tester.tap(find.text('Enviar código al correo'));
  await tester.pumpAndSettle();
}

/// Las reglas que se ven marcadas: cada una lleva un icono de circulo con check cuando se cumple.
bool _cumple(WidgetTester tester, String regla) {
  final fila = find.ancestor(of: find.text(regla), matching: find.byType(Row)).first;
  return find.descendant(of: fila, matching: find.byIcon(LucideIcons.circleCheck)).evaluate().isNotEmpty;
}

void main() {
  setUpAll(cargarFuentes);

  testWidgets('las reglas de la clave se marcan mientras se escribe', (tester) async {
    await _abrirPasoDelCodigo(tester);

    expect(_cumple(tester, 'Mínimo 8 caracteres'), isFalse);

    // El campo de la clave nueva es el tercero (usuario ya no esta: codigo, clave, confirmar).
    final campos = find.byType(EditableText);
    await tester.enterText(campos.at(1), 'abc');
    await tester.pump();
    expect(_cumple(tester, 'Una minúscula'), isTrue);
    expect(_cumple(tester, 'Una mayúscula'), isFalse);
    expect(_cumple(tester, 'Mínimo 8 caracteres'), isFalse);

    await tester.enterText(campos.at(1), 'Abcdefg1!');
    await tester.pump();
    for (final regla in [
      'Mínimo 8 caracteres',
      'Una mayúscula',
      'Una minúscula',
      'Un número',
      'Un carácter especial',
    ]) {
      expect(_cumple(tester, regla), isTrue, reason: regla);
    }
  });

  testWidgets('una letra con tilde no cuenta como caracter especial (igual que el servidor)', (tester) async {
    await _abrirPasoDelCodigo(tester);

    await tester.enterText(find.byType(EditableText).at(1), 'Contraseña1');
    await tester.pump();

    expect(_cumple(tester, 'Un carácter especial'), isFalse);
  });

  testWidgets('el ojo muestra y oculta la clave nueva', (tester) async {
    await _abrirPasoDelCodigo(tester);

    EditableText campo() => tester.widget<EditableText>(find.byType(EditableText).at(1));
    expect(campo().obscureText, isTrue);

    await tester.tap(find.byType(BotonOjo));
    await tester.pump();

    expect(campo().obscureText, isFalse);
  });
}
