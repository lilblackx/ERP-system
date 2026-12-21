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

/// Niveles de precio que el vendedor elige en cada linea (PedidoService.NIVELES_PRECIO en el servidor). Con uno de la
/// lista el servidor pone el precio; con [nivelLibre] manda el que escribio el vendedor.
const nivelesDeLista = ['precio_1', 'precio_2', 'precio_3'];
const nivelLibre = 'libre';

/// Precio de un nivel de la lista para una linea, el mismo que usa el servidor (PedidoService.crear_pedido): por bulto
/// el de la caja; por unidad el de la caja entre las unidades que trae. Null si el producto no tiene ese precio.
double? precioDeNivel(Map<String, dynamic> producto, String nivel, String tipoVenta) {
  final lista = numero(producto[nivel]);
  if (lista == null || lista <= 0) return null;
  final cajas = unidadesPorCaja(producto);
  if (tipoVenta == 'unidad' && cajas != null && cajas > 1) {
    return _aCentavos(lista / cajas);
  }
  return _aCentavos(lista);
}

/// Precio de lista (el precio 1) de una linea. Null si el producto no tiene precio.
double? precioDeLista(Map<String, dynamic> producto, String tipoVenta) =>
    precioDeNivel(producto, 'precio_1', tipoVenta);

/// Comision estimada de una linea: lo vendido por encima del precio 1 (ComisionService en el servidor). Cero al
/// precio 1 o por debajo. Es estimada: la definitiva la calcula el servidor al facturar.
double comisionEstimada(Map<String, dynamic> producto, String tipoVenta, double precio, double cantidad) {
  final lista = precioDeLista(producto, tipoVenta);
  if (lista == null || precio <= lista) return 0;
  return _aCentavos((precio - lista) * cantidad);
}

/// Unidades de inventario que pide una linea: un bulto trae las unidades de su caja (1 si no tiene caja).
double unidadesDeLinea(Map<String, dynamic> producto, String tipoVenta, double cantidad) {
  if (tipoVenta == 'bulto') return cantidad * (unidadesPorCaja(producto) ?? 1);
  return cantidad;
}
