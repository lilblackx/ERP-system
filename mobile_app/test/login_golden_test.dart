// La imagen de referencia se genero en Windows: en CI (Linux) se excluye.
@Tags(['golden'])
library;

import 'package:material_ui/material_ui.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:nexoerp_vendedores/screens/login_screen.dart';
import 'package:nexoerp_vendedores/services/api_client.dart';
import 'package:nexoerp_vendedores/services/session.dart';
import 'package:nexoerp_vendedores/theme.dart';
import 'package:provider/provider.dart';

void main() {
  testWidgets('login screen golden', (tester) async {
    await tester.binding.setSurfaceSize(const Size(400, 800));
    addTearDown(() => tester.binding.setSurfaceSize(null));

    final session = Session(ApiClient(baseUrl: 'http://localhost:8000'));
    await tester.pumpWidget(
      ChangeNotifierProvider.value(
        value: session,
        child: MaterialApp(
          theme: buildNexoTheme(),
          home: const LoginScreen(),
        ),
      ),
    );
    await tester.pumpAndSettle();

    await expectLater(
      find.byType(LoginScreen),
      matchesGoldenFile('goldens/login.png'),
    );
  });
}
