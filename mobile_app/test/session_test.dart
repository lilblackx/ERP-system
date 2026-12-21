import 'dart:convert';
import 'dart:io';

import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:nexoerp_vendedores/services/api_client.dart';
import 'package:nexoerp_vendedores/services/session.dart';

import 'helpers/almacen_memoria.dart';

http.Response _json(Object cuerpo, [int estado = 200]) => http.Response(
      jsonEncode(cuerpo),
      estado,
      headers: {'content-type': 'application/json; charset=utf-8'},
    );

const _perfil = {
  'id': 7,
  'nombre': 'Vendedor Prueba',
  'usuario': 'vendedor1',
  'rol': 'VENDEDOR',
};

Session _sesion(
  Future<http.Response> Function(http.Request) respuesta,
  AlmacenMemoria almacen, [
  AlmacenLocalMemoria? local,
]) {
  return Session(
    ApiClient(baseUrl: 'http://servidor.test', httpClient: MockClient(respuesta), almacen: almacen),
    almacen: local ?? AlmacenLocalMemoria(),
  );
}

void main() {
  group('initialize', () {
    test('con un token valido deja al usuario dentro', () async {
      final almacen = AlmacenMemoria('valido');
      final sesion = _sesion((_) async => _json(_perfil), almacen);

      await sesion.initialize();

      expect(sesion.loading, isFalse);
      expect(sesion.isAuthenticated, isTrue);
      expect(sesion.user?['usuario'], 'vendedor1');
    });

    test('sin token guardado va al login', () async {
      final sesion = _sesion((_) async => _json({'detail': 'Autenticación requerida'}, 401), AlmacenMemoria());

      await sesion.initialize();

      expect(sesion.loading, isFalse);
      expect(sesion.isAuthenticated, isFalse);
    });

    test('un 401 borra el token guardado', () async {
      final almacen = AlmacenMemoria('vencido');
      final sesion = _sesion((_) async => _json({'detail': 'Sesión inválida o expirada'}, 401), almacen);

      await sesion.initialize();

      expect(sesion.isAuthenticated, isFalse);
      expect(almacen.token, isNull);
    });

    test('un error 500 del servidor NO borra el token', () async {
      final almacen = AlmacenMemoria('valido');
      final sesion = _sesion((_) async => _json({'detail': 'Error interno del servidor'}, 500), almacen);

      await sesion.initialize();

      expect(sesion.loading, isFalse);
      expect(sesion.isAuthenticated, isFalse);
      expect(almacen.token, 'valido');
    });

    test('sin senal entra con el perfil guardado, para poder tomar pedidos', () async {
      final local = AlmacenLocalMemoria()..guardados['perfil'] = jsonEncode(_perfil);
      final sesion = _sesion(
        (_) async => throw const SocketException('Connection refused'),
        AlmacenMemoria('valido'),
        local,
      );

      await sesion.initialize();

      expect(sesion.isAuthenticated, isTrue);
      expect(sesion.user?['usuario'], 'vendedor1');
    });

    test('con un 401 el perfil guardado no sirve para entrar', () async {
      final local = AlmacenLocalMemoria()..guardados['perfil'] = jsonEncode(_perfil);
      final sesion = _sesion(
        (_) async => _json({'detail': 'Sesión inválida o expirada'}, 401),
        AlmacenMemoria('vencido'),
        local,
      );

      await sesion.initialize();

      expect(sesion.isAuthenticated, isFalse);
      expect(local.guardados, isNot(contains('perfil')));
    });

    test('con el servidor caido termina de cargar, va al login y conserva el token', () async {
      final almacen = AlmacenMemoria('valido');
      final sesion = _sesion((_) async => throw const SocketException('Connection refused'), almacen);

      await sesion.initialize();

      expect(sesion.loading, isFalse);
      expect(sesion.isAuthenticated, isFalse);
      expect(almacen.token, 'valido');
    });
  });

  group('durante el uso', () {
    test('iniciar sesion guarda al usuario', () async {
      final almacen = AlmacenMemoria();
      final sesion = _sesion((_) async => _json({'token': 'nuevo', 'usuario': _perfil}), almacen);

      await sesion.login('vendedor1', 'clave');

      expect(sesion.isAuthenticated, isTrue);
      expect(almacen.token, 'nuevo');
    });

    test('cerrar sesion limpia al usuario y el token', () async {
      final almacen = AlmacenMemoria();
      final sesion = _sesion((_) async => _json({'token': 'nuevo', 'usuario': _perfil}), almacen);
      await sesion.login('vendedor1', 'clave');

      await sesion.logout();

      expect(sesion.isAuthenticated, isFalse);
      expect(almacen.token, isNull);
    });

    test('cerrar sesion avisa al servidor con el token vigente', () async {
      final peticiones = <http.Request>[];
      final almacen = AlmacenMemoria();
      final sesion = _sesion((peticion) async {
        peticiones.add(peticion);
        if (peticion.url.path == '/api/movil/login') return _json({'token': 'nuevo', 'usuario': _perfil});
        return http.Response('', 204);
      }, almacen);
      await sesion.login('vendedor1', 'clave');

      await sesion.logout();

      final cierre = peticiones.last;
      expect(cierre.method, 'POST');
      expect(cierre.url.path, '/api/movil/logout');
      expect(cierre.headers['Authorization'], 'Bearer nuevo');
      expect(sesion.isAuthenticated, isFalse);
      expect(almacen.token, isNull);
    });

    test('cerrar sesion sin red cierra igual en el telefono', () async {
      final almacen = AlmacenMemoria();
      final sesion = _sesion((peticion) async {
        if (peticion.url.path == '/api/movil/login') return _json({'token': 'nuevo', 'usuario': _perfil});
        throw const SocketException('Network is unreachable');
      }, almacen);
      await sesion.login('vendedor1', 'clave');

      await sesion.logout();

      expect(sesion.isAuthenticated, isFalse);
      expect(almacen.token, isNull);
    });

    test('cerrar sesion con el servidor respondiendo error tambien cierra en el telefono', () async {
      final almacen = AlmacenMemoria();
      final sesion = _sesion((peticion) async {
        if (peticion.url.path == '/api/movil/login') return _json({'token': 'nuevo', 'usuario': _perfil});
        return _json({'detail': 'Error interno del servidor'}, 500);
      }, almacen);
      await sesion.login('vendedor1', 'clave');

      await sesion.logout();

      expect(sesion.isAuthenticated, isFalse);
      expect(almacen.token, isNull);
    });

    test('si el token vence en plena sesion, la app vuelve al login', () async {
      var llamadas = 0;
      final almacen = AlmacenMemoria();
      final sesion = _sesion((peticion) async {
        if (peticion.url.path == '/api/movil/login') return _json({'token': 'nuevo', 'usuario': _perfil});
        llamadas++;
        return _json({'detail': 'Sesión inválida o expirada'}, 401);
      }, almacen);
      await sesion.login('vendedor1', 'clave');
      var notificaciones = 0;
      sesion.addListener(() => notificaciones++);

      await expectLater(sesion.api.clientes(), throwsA(isA<ApiException>()));
      await Future<void>.delayed(Duration.zero);

      // Una sola llamada: al vencer no se intenta "cerrar sesion" en el servidor, que solo daria otro 401.
      expect(llamadas, 1);
      expect(sesion.isAuthenticated, isFalse);
      expect(almacen.token, isNull);
      expect(notificaciones, greaterThan(0));
    });
  });
}
