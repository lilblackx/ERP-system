import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import 'package:shared_preferences/shared_preferences.dart';

/// Donde se guarda el token de sesion entre una apertura de la app y la siguiente.
abstract class AlmacenToken {
  Future<String?> leer();

  Future<void> guardar(String token);

  Future<void> borrar();
}

/// Guarda el token cifrado con el Keystore de Android (flutter_secure_storage), no en texto plano.
class AlmacenTokenSeguro implements AlmacenToken {
  const AlmacenTokenSeguro();

  static const _clave = 'movil_token';
  static const _storage = FlutterSecureStorage();

  // Las versiones anteriores de la app lo guardaban en SharedPreferences, que es un archivo de texto legible.
  static const _clavesAnteriores = ['movil_token', 'movil_user'];

  @override
  Future<String?> leer() async {
    await _borrarRestosAnteriores();
    try {
      return await _storage.read(key: _clave);
    } catch (_) {
      // El Keystore a veces no puede descifrar lo guardado (copia de seguridad restaurada en otro telefono, cambio
      // de bloqueo de pantalla). Se descarta: el vendedor vuelve a iniciar sesion y se guarda de nuevo.
      await _storage.deleteAll();
      return null;
    }
  }

  @override
  Future<void> guardar(String token) => _storage.write(key: _clave, value: token);

  @override
  Future<void> borrar() => _storage.delete(key: _clave);

  Future<void> _borrarRestosAnteriores() async {
    final prefs = await SharedPreferences.getInstance();
    for (final clave in _clavesAnteriores) {
      if (prefs.containsKey(clave)) await prefs.remove(clave);
    }
  }
}
