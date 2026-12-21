import 'package:nexoerp_vendedores/services/almacen_local.dart';
import 'package:nexoerp_vendedores/services/almacen_token.dart';

/// Almacen local en memoria para las pruebas (el real usa SharedPreferences).
class AlmacenLocalMemoria implements AlmacenLocal {
  final guardados = <String, String>{};

  @override
  Future<String?> leer(String clave) async => guardados[clave];

  @override
  Future<void> guardar(String clave, String valor) async => guardados[clave] = valor;

  @override
  Future<void> borrar(String clave) async => guardados.remove(clave);
}

/// Almacen de token en memoria para las pruebas (el real usa el Keystore de Android).
class AlmacenMemoria implements AlmacenToken {
  AlmacenMemoria([this.token]);

  String? token;

  @override
  Future<String?> leer() async => token;

  @override
  Future<void> guardar(String nuevo) async => token = nuevo;

  @override
  Future<void> borrar() async => token = null;
}
