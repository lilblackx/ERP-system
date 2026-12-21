import 'dart:async';
import 'dart:convert';

import 'package:flutter/foundation.dart';

import 'almacen_local.dart';
import 'api_client.dart';
import 'catalogo_local.dart';
import 'cola_pedidos.dart';

class Session extends ChangeNotifier {
  Session(this.api, {this.almacen = const AlmacenLocalPreferencias()}) {
    api.onSesionExpirada = _alExpirar;
    api.onRespuesta = () => catalogo.sinConexion.value = false;
  }

  final ApiClient api;
  final AlmacenLocal almacen;
  bool loading = true;
  Map<String, dynamic>? user;

  late final catalogo = CatalogoLocal(api, almacen, _idUsuario);
  late final pendientes = ColaPedidos(api, almacen, _idUsuario);

  static const _clavePerfil = 'perfil';

  bool get isAuthenticated => user != null;

  String _idUsuario() => '${user?['id'] ?? 'sin_usuario'}';

  /// Cada vendedor recupera solo su propio pedido sin enviar, aunque compartan telefono.
  String get claveBorrador => 'borrador_pedido_${_idUsuario()}';

  Future<void> initialize() async {
    try {
      await api.cargarSesion();
      user = await api.perfil();
      _guardarPerfil();
    } on ApiException catch (error) {
      // Solo un 401 invalida la sesion guardada. Sin senal se entra con el perfil guardado, para poder tomar
      // pedidos; con un error del servidor se conserva el token y la app va al login.
      if (error.statusCode == 401) {
        await api.cerrarSesion();
        unawaited(almacen.borrar(_clavePerfil));
      }
      user = error.statusCode == null && api.tieneToken ? await _perfilGuardado() : null;
    } finally {
      loading = false;
      notifyListeners();
    }
  }

  Future<void> login(String usuario, String clave) async {
    final response = await api.login(usuario, clave);
    user = response['usuario'] as Map<String, dynamic>?;
    _guardarPerfil();
    notifyListeners();
  }

  /// Cierre voluntario del vendedor: invalida el token en el servidor y limpia este telefono. Los pedidos sin enviar
  /// se conservan para cuando vuelva a entrar.
  Future<void> logout() async {
    await api.revocarSesion();
    unawaited(almacen.borrar(_clavePerfil));
    unawaited(catalogo.borrar());
    pendientes.olvidar();
    user = null;
    notifyListeners();
  }

  /// El servidor rechazo el token en plena sesion (vencio o cambiaron la clave): de vuelta al login. No se avisa al
  /// servidor: el token ya no sirve y la llamada solo devolveria otro 401.
  Future<void> _alExpirar() async {
    if (user == null) return;
    await api.cerrarSesion();
    unawaited(almacen.borrar(_clavePerfil));
    user = null;
    notifyListeners();
  }

  void _guardarPerfil() {
    final perfil = user;
    if (perfil != null) unawaited(almacen.guardar(_clavePerfil, jsonEncode(perfil)));
  }

  Future<Map<String, dynamic>?> _perfilGuardado() async {
    final texto = await almacen.leer(_clavePerfil);
    if (texto == null) return null;
    try {
      return jsonDecode(texto) as Map<String, dynamic>;
    } on Object {
      return null;
    }
  }
}
