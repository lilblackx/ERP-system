import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:nexoerp_vendedores/services/api_client.dart';

import 'helpers/almacen_memoria.dart';

http.Response _json(Object cuerpo, [int estado = 200]) => http.Response(
      jsonEncode(cuerpo),
      estado,
      headers: {'content-type': 'application/json; charset=utf-8'},
    );

ApiClient _cliente(
  Future<http.Response> Function(http.Request) respuesta, {
  AlmacenMemoria? almacen,
}) {
  return ApiClient(
    baseUrl: 'http://servidor.test',
    httpClient: MockClient(respuesta),
    almacen: almacen ?? AlmacenMemoria(),
  );
}

void main() {
  group('errores de red', () {
    test('un fallo de conexion se muestra como mensaje claro, no como excepcion tecnica', () async {
      final api = _cliente((_) async => throw const SocketException('Connection refused'));

      await expectLater(
        api.perfil(),
        throwsA(
          isA<ApiException>().having((e) => e.message, 'message', contains('No se pudo conectar con el servidor')),
        ),
      );
    });

    test('un fallo del cliente http tambien se traduce', () async {
      final api = _cliente((_) async => throw http.ClientException('Connection closed'));

      await expectLater(api.perfil(), throwsA(isA<ApiException>()));
    });

    test('una lectura reintenta una vez si la primera conexion falla', () async {
      var intentos = 0;
      final api = _cliente((_) async {
        intentos++;
        if (intentos == 1) throw http.ClientException('Connection closed');
        return _json({'usuario': 'vendedor1'});
      });

      final perfil = await api.perfil();

      expect(perfil['usuario'], 'vendedor1');
      expect(intentos, 2);
    });

    test('una lectura no reintenta mas de una vez', () async {
      var intentos = 0;
      final api = _cliente((_) async {
        intentos++;
        throw const SocketException('Connection refused');
      });

      await expectLater(api.perfil(), throwsA(isA<ApiException>()));
      expect(intentos, 2);
    });

    test('un POST nunca se reintenta: podria duplicar un pedido', () async {
      var intentos = 0;
      final api = _cliente((_) async {
        intentos++;
        throw http.ClientException('Connection closed');
      });

      await expectLater(api.crearPedido({}), throwsA(isA<ApiException>()));
      expect(intentos, 1);
    });

    testWidgets('si el servidor no responde, la llamada termina con un aviso en vez de quedar colgada', (tester) async {
      final api = _cliente((_) => Completer<http.Response>().future);

      Object? error;
      api.perfil().then<void>((_) {}, onError: (Object e) {
        error = e;
      });
      await tester.pump(const Duration(seconds: 16));

      expect(error, isA<ApiException>());
      expect((error! as ApiException).message, contains('tardó demasiado'));
    });
  });

  group('respuestas del servidor', () {
    test('usa el detalle que manda la API como mensaje', () async {
      final api = _cliente((_) async => _json({'detail': 'Cliente no encontrado'}, 400));

      await expectLater(
        api.pedido(1),
        throwsA(
          isA<ApiException>()
              .having((e) => e.message, 'message', 'Cliente no encontrado')
              .having((e) => e.statusCode, 'statusCode', 400),
        ),
      );
    });

    test('sin detalle usa el codigo de estado', () async {
      final api = _cliente((_) async => http.Response('<html>Bad gateway</html>', 502));

      await expectLater(
        api.perfil(),
        throwsA(isA<ApiException>().having((e) => e.statusCode, 'statusCode', 502)),
      );
    });
  });

  group('sesion y token', () {
    test('al iniciar sesion guarda el token y lo manda en las llamadas siguientes', () async {
      final almacen = AlmacenMemoria();
      String? autorizacion;
      final api = _cliente((peticion) async {
        if (peticion.url.path == '/api/movil/login') {
          return _json({'token': 'abc123', 'usuario': {'id': 1}});
        }
        autorizacion = peticion.headers['Authorization'];
        return _json({'id': 1});
      }, almacen: almacen);

      await api.login('vendedor1', 'clave');
      await api.perfil();

      expect(almacen.token, 'abc123');
      expect(autorizacion, 'Bearer abc123');
    });

    test('rechaza un login sin token en la respuesta', () async {
      final api = _cliente((_) async => _json({'usuario': {}}));

      await expectLater(api.login('u', 'c'), throwsA(isA<ApiException>()));
    });

    test('cerrar sesion borra el token guardado', () async {
      final almacen = AlmacenMemoria('abc123');
      final api = _cliente((_) async => _json({}), almacen: almacen);

      await api.cerrarSesion();

      expect(almacen.token, isNull);
    });

    test('un 401 con sesion iniciada avisa que la sesion expiro', () async {
      final api = _cliente((_) async => _json({'detail': 'Sesión inválida o expirada'}, 401),
          almacen: AlmacenMemoria('vencido'));
      await api.cargarSesion();
      var avisos = 0;
      api.onSesionExpirada = () => avisos++;

      await expectLater(api.perfil(), throwsA(isA<ApiException>()));

      expect(avisos, 1);
    });

    test('un 401 en el login (clave incorrecta) no se confunde con sesion vencida', () async {
      final api = _cliente((_) async => _json({'detail': 'Usuario o clave incorrectos'}, 401));
      var avisos = 0;
      api.onSesionExpirada = () => avisos++;

      await expectLater(
        api.login('u', 'mala'),
        throwsA(isA<ApiException>().having((e) => e.message, 'message', 'Usuario o clave incorrectos')),
      );

      expect(avisos, 0);
    });
  });
}
