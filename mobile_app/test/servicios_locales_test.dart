import 'dart:convert';
import 'dart:io';

import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:nexoerp_vendedores/services/api_client.dart';
import 'package:nexoerp_vendedores/services/cambios_pedidos.dart';
import 'package:nexoerp_vendedores/services/catalogo_local.dart';
import 'package:nexoerp_vendedores/services/cola_pedidos.dart';
import 'package:nexoerp_vendedores/services/contacto.dart';
import 'package:nexoerp_vendedores/services/session.dart';
import 'package:nexoerp_vendedores/version.dart';

import 'helpers/almacen_memoria.dart';

http.Response _json(Object cuerpo, [int estado = 200]) => http.Response(
      jsonEncode(cuerpo),
      estado,
      headers: {'content-type': 'application/json; charset=utf-8'},
    );

ApiClient _api(Future<http.Response> Function(http.Request) respuesta) =>
    ApiClient(baseUrl: 'http://servidor.test', httpClient: MockClient(respuesta), almacen: AlmacenMemoria('token'));

PedidoPendiente _pendiente(String id) =>
    PedidoPendiente(cuerpo: {'id_cliente_local': id}, cliente: 'Bodega', total: 10);

void main() {
  group('cola de pedidos', () {
    test('lo que llega sale de la cola y lo rechazado queda con el motivo', () async {
      final almacen = AlmacenLocalMemoria();
      final cola = ColaPedidos(
        _api((peticion) async {
          final id = (jsonDecode(peticion.body) as Map)['id_cliente_local'];
          if (id == 'b') return _json({'detail': 'Stock insuficiente'}, 400);
          if (id == 'c') return _json({'detail': 'Ya había llegado'}, 409);
          return _json({'id': 1}, 201);
        }),
        almacen,
        () => '7',
      );
      for (final id in ['a', 'b', 'c']) {
        await cola.agregar(_pendiente(id));
      }

      expect(await cola.enviar(), 1);

      expect(cola.items.map((p) => p.id), ['b', 'c']);
      expect(cola.items.first.problema, 'Stock insuficiente');
      expect(cola.items.first.yaLlego, isFalse);
      expect(cola.items.last.yaLlego, isTrue);
      // Sobrevive a cerrar la app.
      final otra = ColaPedidos(_api((_) async => _json({})), almacen, () => '7');
      await otra.cargar();
      expect(otra.items.map((p) => p.id), ['b', 'c']);
    });

    test('sin senal no se pierde nada', () async {
      final cola = ColaPedidos(
        _api((_) async => throw const SocketException('sin red')),
        AlmacenLocalMemoria(),
        () => '7',
      );
      await cola.agregar(_pendiente('a'));

      expect(await cola.enviar(), 0);

      expect(cola.items.single.problema, isNull);
    });
  });

  test('el catalogo sincronizado se puede buscar sin senal', () async {
    var caido = false;
    final catalogo = CatalogoLocal(
      _api((peticion) async {
        if (caido) throw const SocketException('sin red');
        if (peticion.url.path == '/api/movil/tasa') return _json({'bcv': '200.00'});
        final pagina = int.parse(peticion.url.queryParameters['pagina']!);
        final nombre = peticion.url.path.endsWith('clientes') ? 'Cliente' : 'Producto';
        return _json({
          'items': [
            {'id_producto': pagina, 'nombre': '$nombre $pagina'},
          ],
          'total_paginas': 2,
        });
      }),
      AlmacenLocalMemoria(),
      () => '7',
    );
    await catalogo.sincronizar();
    caido = true;

    final encontrados = await catalogo.clientes(buscar: 'cliente 2');

    expect((encontrados['items'] as List).single['nombre'], 'Cliente 2');
    expect((await catalogo.producto(1))['nombre'], 'Producto 1');
    expect((await catalogo.tasa())['bcv'], '200.00');
    expect(catalogo.sinConexion.value, isTrue);
  });

  test('otro vendedor en el mismo telefono descarga su propia copia sin esperar', () async {
    final almacen = AlmacenLocalMemoria();
    var usuario = '7';
    final catalogo = CatalogoLocal(_api((_) async => _json({'items': [], 'total_paginas': 1})), almacen, () => usuario);
    await catalogo.sincronizar();

    usuario = '8';
    await catalogo.sincronizar();

    expect(almacen.guardados.keys, contains('catalogo_clientes_8'));
  });

  test('cualquier respuesta del servidor quita el aviso de sin conexion', () async {
    final api = _api((_) async => _json({'detail': 'Sin permiso'}, 403));
    final session = Session(api, almacen: AlmacenLocalMemoria());
    session.catalogo.sinConexion.value = true;

    await expectLater(api.pedidos(), throwsA(isA<ApiException>()));

    expect(session.catalogo.sinConexion.value, isFalse);
  });

  test('borrar la copia al cerrar sesion borra la del usuario que salio', () async {
    final almacen = AlmacenLocalMemoria()
      ..guardados['catalogo_clientes_7'] = '[]'
      ..guardados['catalogo_inventario_7'] = '[]';
    var usuario = '7';
    final catalogo = CatalogoLocal(_api((_) async => _json({})), almacen, () => usuario);

    final borrado = catalogo.borrar();
    usuario = 'sin_usuario';
    await borrado;

    expect(almacen.guardados, isEmpty);
  });

  test('avisa los pedidos que cambiaron de estado desde la ultima vez', () async {
    final almacen = AlmacenLocalMemoria();
    Map<String, dynamic> pedido(int id, String estado) => {'id': id, 'numero': 'PED-$id', 'estado': estado};

    expect(await cambiosDeEstado(almacen, '7', [pedido(1, 'ENVIADO'), pedido(2, 'ENVIADO')]), isEmpty);
    expect(
      await cambiosDeEstado(almacen, '7', [pedido(1, 'APROBADO'), pedido(2, 'ANULADO'), pedido(3, 'ENVIADO')]),
      ['PED-1: aprobado'],
    );
    expect(await cambiosDeEstado(almacen, '7', [pedido(1, 'APROBADO')]), isEmpty);
  });

  test('el telefono local se convierte al formato de WhatsApp', () {
    expect(numeroWhatsApp('0414-123.45.67'), '584141234567');
    expect(numeroWhatsApp('4141234567'), '584141234567');
    expect(numeroWhatsApp('+57 300 123 4567'), '573001234567');
    expect(numeroWhatsApp('12345'), isNull);
  });

  test('la version que se envia es la de pubspec.yaml', () {
    final pubspec = File('pubspec.yaml').readAsStringSync();

    expect(RegExp(r'^version: ([\d.]+)', multiLine: true).firstMatch(pubspec)!.group(1), versionApp);
  });
}
