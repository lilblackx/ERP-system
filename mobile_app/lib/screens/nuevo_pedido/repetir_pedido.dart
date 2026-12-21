import '../../precios.dart';
import '../../services/api_client.dart';
import '../../services/catalogo_local.dart';
import '../../widgets/comunes.dart';
import 'item_pedido.dart';

/// Lineas de un pedido anterior con los productos como estan hoy. `omitidos` cuenta los que ya no se pueden pedir.
Future<({List<ItemPedido> items, int omitidos})> lineasDe(Map<String, dynamic> pedido, CatalogoLocal catalogo) async {
  final items = <ItemPedido>[];
  var omitidos = 0;
  for (final linea in (pedido['lineas'] as List<dynamic>? ?? const []).cast<Map<String, dynamic>>()) {
    try {
      final producto = await catalogo.producto(linea['id_producto'] as int);
      if (precioDeLista(producto, 'unidad') == null) {
        omitidos++;
        continue;
      }
      items.add(_linea(producto, linea));
    } on ApiException {
      omitidos++;
    }
  }
  return (items: items, omitidos: omitidos);
}

/// Si el precio de entonces es hoy uno de los de la lista se elige ese nivel; si no, va como precio libre.
ItemPedido _linea(Map<String, dynamic> producto, Map<String, dynamic> linea) {
  final item = ItemPedido(producto);
  if (linea['tipo_venta'] == 'bulto' && unidadesPorCaja(producto) != null) item.tipoVenta = 'bulto';
  item.cantidad.text = cantidad(linea['cantidad']);
  final precio = numero(linea['precio_unitario']);
  if (precio == null) return item;
  for (final nivel in nivelesDeLista) {
    final deLista = precioDeNivel(producto, nivel, item.tipoVenta);
    if (deLista != null && (deLista - precio).abs() < 0.005) {
      item.nivelPrecio = nivel;
      return item;
    }
  }
  item.nivelPrecio = nivelLibre;
  item.precioLibre.text = precio.toStringAsFixed(2);
  return item;
}
