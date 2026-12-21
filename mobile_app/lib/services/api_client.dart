import 'dart:async';
import 'dart:convert';
import 'dart:io';
import 'dart:typed_data';

import 'package:http/http.dart' as http;

import '../version.dart';
import 'almacen_token.dart';

class ApiException implements Exception {
  ApiException(this.message, {this.statusCode});

  final String message;
  final int? statusCode;

  @override
  String toString() => message;
}

class ApiClient {
  ApiClient({required this.baseUrl, http.Client? httpClient, AlmacenToken? almacen})
      : _http = httpClient ?? http.Client(),
        _almacen = almacen ?? const AlmacenTokenSeguro();

  final String baseUrl;
  final http.Client _http;
  final AlmacenToken _almacen;
  String? _token;

  /// Se llama cuando el servidor rechaza el token (401) en una sesion ya iniciada: vencio o la clave cambio.
  void Function()? onSesionExpirada;

  /// Se llama con cada respuesta del servidor, sea cual sea su codigo: hay conexion.
  void Function()? onRespuesta;

  /// Sin esto una API caida o un firewall que descarta paquetes dejan la pantalla cargando para siempre.
  static const _limite = Duration(seconds: 15);
  static const _limitePdf = Duration(seconds: 45);
  // Cerrar sesion no debe dejar al vendedor esperando si no hay red.
  static const _limiteCierre = Duration(seconds: 4);
  static const _sinConexion = 'No se pudo conectar con el servidor. Revise su conexión e intente de nuevo.';

  bool get tieneToken => _token != null;

  Future<void> cargarSesion() async {
    _token = await _almacen.leer();
  }

  Future<Map<String, dynamic>> login(String usuario, String clave) async {
    final response = await _post('/api/movil/login', {
      'usuario': usuario,
      'clave': clave,
    });
    final token = response['token']?.toString();
    if (token == null || token.isEmpty) {
      throw ApiException('El servidor no devolvió una sesión válida');
    }
    _token = token;
    await _almacen.guardar(token);
    return response;
  }

  /// Borra el token de este telefono, sin avisar al servidor. Para cuando el servidor ya lo rechazo (401).
  Future<void> cerrarSesion() async {
    _token = null;
    await _almacen.borrar();
  }

  /// "Cerrar sesion" del vendedor: invalida el token en el servidor y luego lo borra de este telefono. Si no hay
  /// red el aviso se pierde (el token sigue vigente hasta que venza) pero la sesion local se cierra igual.
  Future<void> revocarSesion() async {
    final token = _token;
    if (token != null) {
      try {
        await _http
            .post(
              Uri.parse('$baseUrl/api/movil/logout'),
              headers: {'Authorization': 'Bearer $token', 'Accept': 'application/json', 'X-App-Version': versionApp},
            )
            .timeout(_limiteCierre);
      } on TimeoutException {
        // sin red: se cierra solo en este telefono
      } on IOException {
        // idem
      } on http.ClientException {
        // idem
      }
    }
    await cerrarSesion();
  }

  Future<Map<String, dynamic>> perfil() => _get('/api/movil/perfil');

  Future<Map<String, dynamic>> clientes({String? buscar, int pagina = 1, int porPagina = 30}) {
    return _get('/api/movil/clientes', {
      if (buscar != null && buscar.isNotEmpty) 'buscar': buscar,
      'pagina': pagina,
      'por_pagina': porPagina,
    });
  }

  /// El cliente con sus facturas abiertas: deuda, limite disponible y vencidas.
  Future<Map<String, dynamic>> cuentaCliente(int idCliente) => _get('/api/movil/clientes/$idCliente');

  Future<Map<String, dynamic>> resumen() => _get('/api/movil/resumen');

  Future<Map<String, dynamic>> tasa() => _get('/api/movil/tasa');

  Future<Map<String, dynamic>> inventario({String? buscar, int pagina = 1, int porPagina = 30}) {
    return _get('/api/movil/inventario', {
      if (buscar != null && buscar.isNotEmpty) 'buscar': buscar,
      'pagina': pagina,
      'por_pagina': porPagina,
    });
  }

  Future<Map<String, dynamic>> producto(int idProducto) =>
      _get('/api/movil/inventario/$idProducto');

  Future<Map<String, dynamic>> pedidos({String? estado, int pagina = 1}) {
    return _get('/api/movil/pedidos', {
      if (estado != null && estado.isNotEmpty) 'estado': estado,
      'pagina': pagina,
      'por_pagina': 20,
    });
  }

  Future<Map<String, dynamic>> pedido(int idPedido) =>
      _get('/api/movil/pedidos/$idPedido');

  Future<Map<String, dynamic>> crearPedido(Map<String, dynamic> body) =>
      _post('/api/movil/pedidos', body);

  Future<Map<String, dynamic>> anularPedido(int idPedido, String? motivo) =>
      _post('/api/movil/pedidos/$idPedido/anular', {
        if (motivo != null && motivo.isNotEmpty) 'motivo': motivo,
      });

  Future<Map<String, dynamic>> facturas({String? buscar, int pagina = 1}) {
    return _get('/api/movil/facturas', {
      if (buscar != null && buscar.isNotEmpty) 'buscar': buscar,
      'pagina': pagina,
      'por_pagina': 20,
    });
  }

  Future<Map<String, dynamic>> factura(int idFactura) =>
      _get('/api/movil/facturas/$idFactura');

  Future<Map<String, dynamic>> reporteVentas(DateTime desde, DateTime hasta) =>
      _get('/api/movil/reportes/ventas', {'desde': _dia(desde), 'hasta': _dia(hasta)});

  Future<Map<String, dynamic>> reporteComisiones(DateTime desde, DateTime hasta) =>
      _get('/api/movil/reportes/comisiones', {'desde': _dia(desde), 'hasta': _dia(hasta)});

  static String _dia(DateTime fecha) => fecha.toIso8601String().substring(0, 10);

  /// El mismo PDF que exporta e imprime la caja. Devuelve los bytes tal cual.
  Future<Uint8List> facturaPdf(int idFactura) async {
    final uri = Uri.parse('$baseUrl/api/movil/facturas/$idFactura/pdf');
    final headers = {...await _headers(), 'Accept': 'application/pdf'};
    final response = await _enviar(() => _http.get(uri, headers: headers), limite: _limitePdf, reintentar: true);
    if (response.statusCode >= 400) _decode(response);
    return response.bodyBytes;
  }

  Future<Map<String, dynamic>> solicitarRecuperarClave(String usuario) =>
      _post('/api/movil/recuperar-clave/solicitar', {'usuario': usuario});

  Future<Map<String, dynamic>> verificarRecuperarClave(
          String usuario, String codigo, String nuevaClave) =>
      _post('/api/movil/recuperar-clave/verificar', {
        'usuario': usuario,
        'codigo': codigo,
        'nueva_clave': nuevaClave,
      });

  Future<Map<String, dynamic>> _get(String path, [Map<String, dynamic>? query]) async {
    final uri = Uri.parse('$baseUrl$path').replace(queryParameters: _queryParameters(query));
    final headers = await _headers();
    final response = await _enviar(() => _http.get(uri, headers: headers), reintentar: true);
    return _decode(response);
  }

  Future<Map<String, dynamic>> _post(String path, Map<String, dynamic> body) async {
    final uri = Uri.parse('$baseUrl$path');
    final headers = {...await _headers(), 'Content-Type': 'application/json'};
    final response = await _enviar(() => _http.post(uri, headers: headers, body: jsonEncode(body)));
    return _decode(response);
  }

  /// Hace la peticion con tiempo limite y traduce los fallos de red a un mensaje que el vendedor entienda.
  ///
  /// Con [reintentar] un fallo de conexion se repite una vez: tras reabrir la app la primera peticion suele salir
  /// por una conexion vieja que el sistema ya cerro. Solo para lecturas (GET); un POST repetido podria duplicar
  /// un pedido. Un tiempo agotado no se reintenta: ya esperamos el limite completo.
  Future<http.Response> _enviar(
    Future<http.Response> Function() peticion, {
    Duration limite = _limite,
    bool reintentar = false,
  }) async {
    for (var intento = 0;; intento++) {
      try {
        final respuesta = await peticion().timeout(limite);
        onRespuesta?.call();
        return respuesta;
      } on TimeoutException {
        throw ApiException('El servidor tardó demasiado en responder. Revise su conexión e intente de nuevo.');
      } on IOException {
        if (!reintentar || intento > 0) throw ApiException(_sinConexion);
      } on http.ClientException {
        if (!reintentar || intento > 0) throw ApiException(_sinConexion);
      }
    }
  }

  Future<Map<String, String>> _headers() async {
    final headers = <String, String>{'Accept': 'application/json', 'X-App-Version': versionApp};
    if (_token != null) headers['Authorization'] = 'Bearer $_token';
    return headers;
  }

  Map<String, String>? _queryParameters(Map<String, dynamic>? query) {
    if (query == null) return null;
    final parameters = <String, String>{};
    query.forEach((key, value) {
      if (value != null && value.toString().isNotEmpty) {
        parameters[key] = value.toString();
      }
    });
    return parameters.isEmpty ? null : parameters;
  }

  Map<String, dynamic> _decode(http.Response response) {
    Map<String, dynamic> data;
    try {
      final decoded = jsonDecode(response.body);
      data = decoded is Map<String, dynamic> ? decoded : {'data': decoded};
    } catch (_) {
      data = {'detail': response.body};
    }
    if (response.statusCode >= 400) {
      // Con token puesto, un 401 es "sesion vencida". Sin token es un login fallido: eso lo muestra la pantalla.
      if (response.statusCode == 401 && _token != null) onSesionExpirada?.call();
      final detail = data['detail'];
      throw ApiException(
        detail is String ? detail : 'Error ${response.statusCode}',
        statusCode: response.statusCode,
      );
    }
    return data;
  }
}
