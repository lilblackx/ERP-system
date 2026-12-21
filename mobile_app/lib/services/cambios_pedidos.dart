import 'dart:convert';

import 'almacen_local.dart';

const _avisables = {
  'APROBADO': 'aprobado',
  'FACTURADO': 'facturado',
  'RECHAZADO': 'rechazado',
  'VENCIDO': 'vencido (ya no aparta stock)',
};

/// Compara los estados de `pedidos` con los de la ultima vez y devuelve lo que cambio ("PED-000001: aprobado").
/// Guarda lo nuevo. La primera vez no avisa nada.
Future<List<String>> cambiosDeEstado(
  AlmacenLocal almacen,
  String idUsuario,
  List<Map<String, dynamic>> pedidos,
) async {
  final clave = 'estados_pedidos_$idUsuario';
  var antes = <String, dynamic>{};
  final texto = await almacen.leer(clave);
  if (texto != null) {
    try {
      antes = jsonDecode(texto) as Map<String, dynamic>;
    } on Object {
      antes = {};
    }
  }
  final cambios = <String>[];
  final ahora = <String, dynamic>{...antes};
  for (final pedido in pedidos) {
    final id = '${pedido['id']}';
    final estado = pedido['estado']?.toString() ?? '';
    final anterior = antes[id];
    if (anterior != null && anterior != estado && _avisables.containsKey(estado)) {
      cambios.add('${pedido['numero']}: ${_avisables[estado]}');
    }
    ahora[id] = estado;
  }
  await almacen.guardar(clave, jsonEncode(ahora));
  return cambios;
}
