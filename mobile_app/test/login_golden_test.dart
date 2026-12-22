// La imagen de referencia se genero en Windows: en CI (Linux) se excluye.
@Tags(['golden'])
library;

import 'package:material_ui/material_ui.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:nexoerp_vendedores/app.dart';
import 'package:nexoerp_vendedores/screens/login_screen.dart';
import 'package:nexoerp_vendedores/services/api_client.dart';
import 'package:nexoerp_vendedores/services/session.dart';
import 'package:provider/provider.dart';

import 'helpers/fuentes.dart';

void main() {
  setUpAll(cargarFuentes);

  testWidgets('login screen golden', (tester) async {
    await tester.binding.setSurfaceSize(const Size(400, 800));
    addTearDown(() => tester.binding.setSurfaceSize(null));

    final session = Session(ApiClient(baseUrl: 'http://localhost:8000'));
    await tester.pumpWidget(
      ChangeNotifierProvider.value(
        value: session,
        child: const NexoApp(home: LoginScreen()),
      ),
    );
    await tester.pumpAndSettle();

    await expectLater(
      find.byType(LoginScreen),
      matchesGoldenFile('goldens/login.png'),
    );
  });
}
