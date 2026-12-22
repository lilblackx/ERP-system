import 'package:flutter/foundation.dart';
import 'package:material_ui/material_ui.dart';
import 'package:provider/provider.dart';

import 'app.dart';
import 'services/api_client.dart';
import 'services/session.dart';

const _apiBaseUrl = String.fromEnvironment(
  'API_BASE_URL',
  defaultValue: 'http://10.0.2.2:8000',
);

void main() {
  // Usuario, clave y token viajan en cada solicitud: en la version de produccion solo se admite https.
  if (kReleaseMode && !_apiBaseUrl.startsWith('https://')) {
    throw StateError('API_BASE_URL debe empezar con https:// en la version de produccion');
  }
  runApp(
    ChangeNotifierProvider(
      create: (_) => Session(ApiClient(baseUrl: _apiBaseUrl))..initialize(),
      child: const NexoApp(),
    ),
  );
}
