import 'package:flutter/foundation.dart';

import 'api_client.dart';

class Session extends ChangeNotifier {
  Session(this.api) {
    api.onSesionExpirada = _alExpirar;
  }

  final ApiClient api;
  bool loading = true;
  Map<String, dynamic>? user;

  bool get isAuthenticated => user != null;

  Future<void> initialize() async {
    try {
      await api.cargarSesion();
      user = await api.perfil();
    } on ApiException catch (error) {
      // Solo un 401 invalida la sesion guardada. Si la API esta caida o responde un error pasajero se conserva el
      // token: la app va al login y la proxima vez que abra, con el servidor arriba, vuelve a entrar sola.
      if (error.statusCode == 401) await api.cerrarSesion();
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

  /// Cierre voluntario del vendedor: invalida el token en el servidor y limpia este telefono.
  Future<void> logout() async {
    await api.revocarSesion();
    user = null;
    notifyListeners();
  }

  /// El servidor rechazo el token en plena sesion (vencio o cambiaron la clave): de vuelta al login. No se avisa al
  /// servidor: el token ya no sirve y la llamada solo devolveria otro 401.
  Future<void> _alExpirar() async {
    if (user == null) return;
    await api.cerrarSesion();
    user = null;
    notifyListeners();
  }
}
