import 'dart:convert';

import 'package:flutter/foundation.dart';

import 'almacen_local.dart';
import 'api_client.dart';

/// Un pedido tomado sin senal, esperando para enviarse.
class PedidoPendiente {
  PedidoPendiente({required this.cuerpo, required this.cliente, required this.total, this.problema, this.yaLlego = false});

  factory PedidoPendiente.deJson(Map<String, dynamic> datos) => PedidoPendiente(
        cuerpo: datos['cuerpo'] as Map<String, dynamic>,
        cliente: datos['cliente'] as String,
        total: (datos['total'] as num).toDouble(),
        problema: datos['problema'] as String?,
        yaLlego: datos['ya_llego'] as bool? ?? false,
      );

  /// Lo que se manda a `POST /api/movil/pedidos`. Su `id_cliente_local` evita que un reenvio lo duplique.
  final Map<String, dynamic> cuerpo;
  final String cliente;
  final double total;

  /// Por que lo rechazo el servidor la ultima vez.
  String? problema;

  /// El servidor ya tenia un pedido con este id: reintentar no sirve.
  bool yaLlego;

  String get id => cuerpo['id_cliente_local'] as String;

  Map<String, dynamic> aJson() =>
      {'cuerpo': cuerpo, 'cliente': cliente, 'total': total, 'problema': problema, 'ya_llego': yaLlego};
}

/// Pedidos sin enviar de un vendedor, guardados en el telefono.
class ColaPedidos extends ChangeNotifier {
  ColaPedidos(this.api, this.almacen, this.duenio);

  final ApiClient api;
  final AlmacenLocal almacen;
  final String Function() duenio;

  List<PedidoPendiente> items = [];
  bool enviando = false;

  String get _clave => 'pendientes_${duenio()}';

  /// Deja de mostrar lo cargado (al cerrar sesion); lo guardado se conserva.
  void olvidar() {
    items = [];
    notifyListeners();
  }

  Future<void> cargar() async {
    final texto = await almacen.leer(_clave);
    var leidos = <PedidoPendiente>[];
    if (texto != null) {
      try {
        leidos = [
          for (final dato in jsonDecode(texto) as List<dynamic>) PedidoPendiente.deJson(dato as Map<String, dynamic>),
        ];
      } on Object {
        leidos = [];
      }
    }
    items = leidos;
    notifyListeners();
  }

  Future<void> agregar(PedidoPendiente pedido) async {
    await cargar();
    items = [...items.where((p) => p.id != pedido.id), pedido];
    await _guardar();
  }

  Future<void> quitar(String id) async {
    items = [...items.where((p) => p.id != id)];
    await _guardar();
  }

  /// Envia lo pendiente, en orden. Devuelve cuantos llegaron. Sin senal (o con la sesion vencida) se detiene.
  Future<int> enviar() async {
    if (enviando) return 0;
    enviando = true;
    var enviados = 0;
    final usuario = duenio();
    try {
      for (final pedido in List.of(items)) {
        if (pedido.yaLlego) continue;
        try {
          await api.crearPedido(pedido.cuerpo);
          enviados++;
          // Cambio de usuario a mitad del envio: su cola no se toca (reenviar no duplica).
          if (duenio() != usuario) break;
          await quitar(pedido.id);
        } on ApiException catch (error) {
          final estado = error.statusCode;
          if (estado == null || estado == 401 || estado >= 500) break;
          pedido
            ..problema = error.message
            ..yaLlego = estado == 409;
          await _guardar();
        }
      }
    } finally {
      enviando = false;
      notifyListeners();
    }
    return enviados;
  }

  Future<void> _guardar() async {
    await almacen.guardar(_clave, jsonEncode([for (final p in items) p.aJson()]));
    notifyListeners();
  }
}
