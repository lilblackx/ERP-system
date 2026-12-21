import 'dart:convert';

import 'item_pedido.dart';

/// El pedido a medio armar, para no perderlo si vence la sesion o Android cierra la app.
class BorradorPedido {
  BorradorPedido({
    required this.idClienteLocal,
    required this.cliente,
    required this.condicionPago,
    required this.observaciones,
    required this.items,
  });

  /// Se guarda con el pedido: si el envio llego al servidor pero la app no se entero, el reenvio no lo duplica.
  final String idClienteLocal;
  final Map<String, dynamic>? cliente;
  final String condicionPago;
  final String observaciones;
  final List<ItemPedido> items;

  String codificar() => jsonEncode({
        'id_cliente_local': idClienteLocal,
        'cliente': cliente,
        'condicion_pago': condicionPago,
        'observaciones': observaciones,
        'items': [for (final item in items) item.aBorrador()],
      });

  /// Null si no hay borrador o lo guardado no se entiende (por ejemplo, lo escribio otra version de la app).
  static BorradorPedido? decodificar(String? texto) {
    if (texto == null) return null;
    try {
      final datos = jsonDecode(texto) as Map<String, dynamic>;
      return BorradorPedido(
        idClienteLocal: datos['id_cliente_local'] as String,
        cliente: datos['cliente'] as Map<String, dynamic>?,
        condicionPago: datos['condicion_pago'] as String,
        observaciones: datos['observaciones'] as String,
        items: [for (final item in datos['items'] as List) ItemPedido.deBorrador(item as Map<String, dynamic>)],
      );
    } on Object {
      return null;
    }
  }
}
