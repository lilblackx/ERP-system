import 'package:nexoerp_vendedores/services/almacen_token.dart';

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
