import 'dart:convert';

import 'package:http/http.dart' as http;
import 'package:shared_preferences/shared_preferences.dart';

class ApiException implements Exception {
  ApiException(this.message, {this.statusCode});

  final String message;
  final int? statusCode;

  @override
  String toString() => message;
}

class ApiClient {
  ApiClient({required this.baseUrl, http.Client? httpClient})
      : _http = httpClient ?? http.Client();

  final String baseUrl;
  final http.Client _http;
  String? _token;

  static const _tokenKey = 'movil_token';
  static const _userKey = 'movil_user';

  Future<void> cargarSesion() async {
    final prefs = await SharedPreferences.getInstance();
    _token = prefs.getString(_tokenKey);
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
    final prefs = await SharedPreferences.getInstance();
    await prefs.setString(_tokenKey, token);
    await prefs.setString(_userKey, jsonEncode(response['usuario'] ?? {}));
    return response;
  }

  Future<void> cerrarSesion() async {
    _token = null;
    final prefs = await SharedPreferences.getInstance();
    await prefs.remove(_tokenKey);
    await prefs.remove(_userKey);
  }

  Future<Map<String, dynamic>> perfil() => _get('/api/movil/perfil');

  Future<Map<String, dynamic>> clientes({String? buscar, int pagina = 1}) {
    return _get('/api/movil/clientes', {
      if (buscar != null && buscar.isNotEmpty) 'buscar': buscar,
      'pagina': pagina,
      'por_pagina': 30,
    });
  }

  Future<Map<String, dynamic>> inventario({String? buscar, int pagina = 1}) {
    return _get('/api/movil/inventario', {
      if (buscar != null && buscar.isNotEmpty) 'buscar': buscar,
      'pagina': pagina,
      'por_pagina': 30,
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
    final response = await _http.get(uri, headers: await _headers());
    return _decode(response);
  }

  Future<Map<String, dynamic>> _post(String path, Map<String, dynamic> body) async {
    final uri = Uri.parse('$baseUrl$path');
    final response = await _http.post(
      uri,
      headers: {...await _headers(), 'Content-Type': 'application/json'},
      body: jsonEncode(body),
    );
    return _decode(response);
  }

  Future<Map<String, String>> _headers() async {
    final headers = <String, String>{'Accept': 'application/json'};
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
      final detail = data['detail'];
      throw ApiException(
        detail is String ? detail : 'Error ${response.statusCode}',
        statusCode: response.statusCode,
      );
    }
    return data;
  }
}
