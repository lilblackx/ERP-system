import 'dart:convert';

import 'package:flutter/foundation.dart';

import 'almacen_local.dart';
import 'api_client.dart';

/// Clientes, inventario y tasa con copia en el telefono: con senal responde el servidor; sin ella, la ultima copia.
/// El precio y el stock definitivos siempre los decide el servidor al recibir el pedido.
class CatalogoLocal {
  CatalogoLocal(this.api, this.almacen, this.duenio);

  final ApiClient api;
  final AlmacenLocal almacen;

  /// Id del usuario: cada vendedor tiene su copia.
  final String Function() duenio;

  /// True cuando lo ultimo que se mostro salio de la copia.
  final sinConexion = ValueNotifier<bool>(false);

  static const _porPagina = 30;
  static const _vigencia = Duration(minutes: 30);
  static const _partes = ['clientes', 'inventario', 'tasa'];

  DateTime? _sincronizado;
  String? _sincronizadoPor;

  String _clave(String parte, [String? usuario]) => 'catalogo_${parte}_${usuario ?? duenio()}';

  Future<Map<String, dynamic>> clientes({String buscar = '', int pagina = 1}) => _conRespaldo(
        () => api.clientes(buscar: buscar, pagina: pagina),
        () => _buscarEnCopia('clientes', buscar, pagina, const ['nombre', 'identificacion', 'codigo', 'telefono']),
      );

  Future<Map<String, dynamic>> inventario({String buscar = '', int pagina = 1}) => _conRespaldo(
        () => api.inventario(buscar: buscar, pagina: pagina),
        () => _buscarEnCopia('inventario', buscar, pagina, const ['codigo', 'nombre']),
      );

  Future<Map<String, dynamic>> producto(int idProducto) => _conRespaldo(
        () => api.producto(idProducto),
        () async {
          for (final producto in await _copia('inventario') ?? const <Map<String, dynamic>>[]) {
            if (producto['id_producto'] == idProducto) return producto;
          }
          return null;
        },
      );

  Future<Map<String, dynamic>> tasa() => _conRespaldo(
        () async {
          final tasa = await api.tasa();
          await almacen.guardar(_clave('tasa'), jsonEncode(tasa));
          return tasa;
        },
        () async {
          final texto = await almacen.leer(_clave('tasa'));
          return texto == null ? null : jsonDecode(texto) as Map<String, dynamic>;
        },
      );

  /// Descarga el catalogo completo del vendedor. Sin senal no hace nada: queda la copia anterior.
  Future<void> sincronizar({bool forzar = false}) async {
    final usuario = duenio();
    // Con la sesion vencida puede entrar otro vendedor sin pasar por borrar(): la vigencia es por usuario.
    final ultima = _sincronizadoPor == usuario ? _sincronizado : null;
    if (!forzar && ultima != null && DateTime.now().difference(ultima) < _vigencia) return;
    try {
      await _descargar(usuario, 'clientes', (pagina) => api.clientes(pagina: pagina, porPagina: 100));
      await _descargar(usuario, 'inventario', (pagina) => api.inventario(pagina: pagina, porPagina: 100));
      await tasa();
      _sincronizado = DateTime.now();
      _sincronizadoPor = usuario;
    } on ApiException {
      // se intentara en la proxima apertura
    }
  }

  Future<void> borrar() async {
    _sincronizado = null;
    // Las claves se calculan antes de esperar: al cerrar sesion el usuario cambia enseguida.
    for (final clave in [for (final parte in _partes) _clave(parte)]) {
      await almacen.borrar(clave);
    }
  }

  Future<void> _descargar(
    String usuario,
    String parte,
    Future<Map<String, dynamic>> Function(int pagina) cargar,
  ) async {
    final items = <dynamic>[];
    var paginas = 1;
    for (var pagina = 1; pagina <= paginas; pagina++) {
      final data = await cargar(pagina);
      items.addAll(data['items'] as List<dynamic>? ?? const []);
      paginas = (data['total_paginas'] as num?)?.toInt() ?? 1;
    }
    // Si entretanto cerro sesion, lo descargado no es de quien esta ahora.
    if (duenio() == usuario) await almacen.guardar(_clave(parte, usuario), jsonEncode(items));
  }

  Future<List<Map<String, dynamic>>?> _copia(String parte) async {
    final texto = await almacen.leer(_clave(parte));
    if (texto == null) return null;
    try {
      return (jsonDecode(texto) as List<dynamic>).cast<Map<String, dynamic>>();
    } on Object {
      return null;
    }
  }

  Future<Map<String, dynamic>?> _buscarEnCopia(String parte, String buscar, int pagina, List<String> campos) async {
    final todos = await _copia(parte);
    if (todos == null) return null;
    final texto = buscar.trim().toLowerCase();
    final coinciden = texto.isEmpty
        ? todos
        : [
            for (final item in todos)
              if (campos.any((campo) => (item[campo]?.toString().toLowerCase() ?? '').contains(texto))) item,
          ];
    return {
      'items': coinciden.skip((pagina - 1) * _porPagina).take(_porPagina).toList(),
      'total': coinciden.length,
      'pagina': pagina,
      'total_paginas': (coinciden.length / _porPagina).ceil().clamp(1, 1 << 30),
    };
  }

  /// Solo un fallo de red (sin codigo HTTP) usa la copia: un 401 o un 403 deben verse tal cual.
  Future<Map<String, dynamic>> _conRespaldo(
    Future<Map<String, dynamic>> Function() servidor,
    Future<Map<String, dynamic>?> Function() copia,
  ) async {
    try {
      final data = await servidor();
      sinConexion.value = false;
      return data;
    } on ApiException catch (error) {
      if (error.statusCode != null) rethrow;
      final guardado = await copia();
      if (guardado == null) rethrow;
      sinConexion.value = true;
      return guardado;
    }
  }
}
