import 'package:material_ui/material_ui.dart';

import '../../precios.dart';

/// Una linea del pedido en construccion: el producto elegido, la cantidad y el precio que escoge el vendedor.
class ItemPedido {
  ItemPedido(this.producto);

  /// Linea recuperada de un borrador (ver `aBorrador`).
  factory ItemPedido.deBorrador(Map<String, dynamic> datos) {
    final item = ItemPedido(datos['producto'] as Map<String, dynamic>)
      ..tipoVenta = datos['tipo'] as String
      ..nivelPrecio = datos['nivel'] as String;
    item.cantidad.text = datos['cantidad'] as String;
    item.precioLibre.text = datos['precio_libre'] as String;
    return item;
  }

  Map<String, dynamic> aBorrador() => {
        'producto': producto,
        'cantidad': cantidad.text,
        'precio_libre': precioLibre.text,
        'tipo': tipoVenta,
        'nivel': nivelPrecio,
      };

  /// Se reemplaza al recuperar un borrador: los precios y el disponible pueden haber cambiado.
  Map<String, dynamic> producto;
  final TextEditingController cantidad = TextEditingController(text: '1');
  final TextEditingController precioLibre = TextEditingController();
  String tipoVenta = 'unidad';

  /// 'precio_1', 'precio_2', 'precio_3' (el servidor pone ese precio de la lista) o 'libre' (manda el escrito).
  String nivelPrecio = 'precio_1';

  double get cantidadNumero => numero(cantidad.text) ?? 0;

  bool get esLibre => nivelPrecio == nivelLibre;

  double get precio =>
      esLibre ? (numero(precioLibre.text) ?? 0) : (precioDeNivel(producto, nivelPrecio, tipoVenta) ?? 0);

  double get total => cantidadNumero * precio;

  double get comision => comisionEstimada(producto, tipoVenta, precio, cantidadNumero);

  /// Bajo el precio 1: al facturar, la oficina necesita la autorizacion de un supervisor.
  bool get bajoLista {
    final lista = precioDeLista(producto, tipoVenta);
    return lista != null && precio > 0 && precio < lista;
  }

  String get etiquetaPrecio => esLibre ? 'Otro precio' : 'Precio ${nivelPrecio.substring(7)}';

  /// Deja el precio libre en el precio actual de la linea, como punto de partida para editarlo.
  void precargarLibre() {
    final base = precioDeLista(producto, tipoVenta) ?? 0;
    precioLibre.text = base.toStringAsFixed(2);
  }

  /// Unidades de inventario que pide la linea: un bulto trae las unidades de su caja.
  double get unidadesPedidas => unidadesDeLinea(producto, tipoVenta, cantidadNumero);

  /// True si pide mas de lo que hay disponible (el servidor tiene la ultima palabra).
  bool get excedeDisponible {
    final disponible = numero(producto['disponible_unidades']);
    return disponible != null && unidadesPedidas > disponible;
  }

  void dispose() {
    cantidad.dispose();
    precioLibre.dispose();
  }
}
