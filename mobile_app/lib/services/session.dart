import 'package:flutter/foundation.dart';

import 'api_client.dart';

class Session extends ChangeNotifier {
  Session(this.api);

  final ApiClient api;
  bool loading = true;
  Map<String, dynamic>? user;

  bool get isAuthenticated => user != null;

  Future<void> initialize() async {
    try {
      await api.cargarSesion();
      final perfil = await api.perfil();
      user = perfil;
    } on ApiException {
      await api.cerrarSesion();
      user = null;
    } finally {
      loading = false;
      notifyListeners();
    }
  }

  Future<void> login(String usuario, String clave) async {
    final response = await api.login(usuario, clave);
    user = response['usuario'] as Map<String, dynamic>?;
    notifyListeners();
  }

  Future<void> logout() async {
    await api.cerrarSesion();
    user = null;
    notifyListeners();
  }
}
