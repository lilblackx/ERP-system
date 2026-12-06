/// Convierte un valor del API (texto, numero o null) a double; null si no es un numero.
double? numero(Object? valor) {
  if (valor == null) return null;
  if (valor is num) return valor.toDouble();
  return double.tryParse(valor.toString().trim().replaceAll(',', '.'));
}

/// Unidades por caja del producto, o null si no tiene caja configurada (entonces no se vende por bulto).
double? unidadesPorCaja(Map<String, dynamic> producto) {
  final unidades = numero(producto['unidades_por_caja']);
  return (unidades != null && unidades > 0) ? unidades : null;
}

double _aCentavos(double valor) => (valor * 100).roundToDouble() / 100;

/// Precio de lista de una linea, el mismo que usa el servidor (PedidoService.crear_pedido): por bulto el de la caja
/// (`precio_1`); por unidad el de la caja entre las unidades que trae. Null si el producto no tiene precio.
double? precioDeLista(Map<String, dynamic> producto, String tipoVenta) {
  final lista = numero(producto['precio_1']);
  if (lista == null || lista <= 0) return null;
  final cajas = unidadesPorCaja(producto);
  if (tipoVenta == 'unidad' && cajas != null && cajas > 1) {
    return _aCentavos(lista / cajas);
  }
  return _aCentavos(lista);
}

/// Unidades de inventario que pide una linea: un bulto trae las unidades de su caja (1 si no tiene caja).
double unidadesDeLinea(Map<String, dynamic> producto, String tipoVenta, double cantidad) {
  if (tipoVenta == 'bulto') return cantidad * (unidadesPorCaja(producto) ?? 1);
  return cantidad;
}
