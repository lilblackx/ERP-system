import 'package:shared_preferences/shared_preferences.dart';

/// Lo que la app guarda en el telefono para funcionar sin senal (borrador, pedidos por enviar, catalogo, perfil). Un
/// fallo al guardar no debe impedir que el vendedor siga trabajando.
abstract class AlmacenLocal {
  Future<String?> leer(String clave);

  Future<void> guardar(String clave, String valor);

  Future<void> borrar(String clave);
}

class AlmacenLocalPreferencias implements AlmacenLocal {
  const AlmacenLocalPreferencias();

  @override
  Future<String?> leer(String clave) async {
    try {
      return (await SharedPreferences.getInstance()).getString(clave);
    } catch (_) {
      return null;
    }
  }

  @override
  Future<void> guardar(String clave, String valor) async {
    try {
      await (await SharedPreferences.getInstance()).setString(clave, valor);
    } catch (_) {
      // sin copia en el telefono: lo que esta en pantalla sigue ahi
    }
  }

  @override
  Future<void> borrar(String clave) async {
    try {
      await (await SharedPreferences.getInstance()).remove(clave);
    } catch (_) {
      // un pedido que se reenvia no se duplica: el servidor reconoce su id
    }
  }
}
