import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import 'package:provider/provider.dart';

import 'app_gate.dart';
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
      child: const NexoErpApp(),
    ),
  );
}

class NexoErpApp extends StatelessWidget {
  const NexoErpApp({super.key});

  @override
  Widget build(BuildContext context) {
    return MaterialApp(
      title: 'NexoERP Vendedores',
      debugShowCheckedModeBanner: false,
      theme: ThemeData(
        colorScheme: ColorScheme.fromSeed(seedColor: const Color(0xFF1565C0)),
        useMaterial3: true,
      ),
      home: const AppGate(),
    );
  }
}
