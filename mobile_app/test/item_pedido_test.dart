import 'package:flutter_test/flutter_test.dart';
import 'package:nexoerp_vendedores/precios.dart';
import 'package:nexoerp_vendedores/screens/nuevo_pedido/item_pedido.dart';

/// Una caja de 12 unidades: P1 24.00 (2.00 por unidad), P2 22.00 (1.83 por unidad), P3 20.00 (1.67 por unidad).
Map<String, dynamic> _producto({String disponible = '30', String? porCaja = '12'}) => {
      'id_producto': 10,
      'nombre': 'Harina',
      'precio_1': '24.00',
      'precio_2': '22.00',
      'precio_3': '20.00',
      'unidades_por_caja': porCaja,
      'disponible_unidades': disponible,
    };

ItemPedido _item({String disponible = '30', String? porCaja = '12'}) {
  final item = ItemPedido(_producto(disponible: disponible, porCaja: porCaja));
  addTearDown(item.dispose);
  return item;
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  group('precio por defecto', () {
    test('arranca con 1 unidad al precio 1, sin comision ni aviso', () {
      final item = _item();

      expect(item.cantidadNumero, 1);
      expect(item.tipoVenta, 'unidad');
      expect(item.nivelPrecio, 'precio_1');
      expect(item.esLibre, isFalse);
      expect(item.precio, 2.0);
      expect(item.total, 2.0);
      expect(item.comision, 0);
      expect(item.bajoLista, isFalse);
      expect(item.etiquetaPrecio, 'Precio 1');
    });

    test('por caja usa el precio completo de la lista', () {
      final item = _item()..tipoVenta = 'bulto';

      expect(item.precio, 24.0);
    });

    test('un producto sin caja configurada se vende al precio de lista por unidad', () {
      final item = _item(porCaja: null);

      expect(item.precio, 24.0);
    });
  });

  group('niveles de precio', () {
    test('el precio 2 queda bajo la lista: pide autorizacion y no da comision', () {
      final item = _item()..nivelPrecio = 'precio_2';

      expect(item.precio, 1.83);
      expect(item.bajoLista, isTrue);
      expect(item.comision, 0);
      expect(item.etiquetaPrecio, 'Precio 2');
    });
  });

  group('precio libre', () {
    test('sobre la lista genera comision por lo que excede el precio 1', () {
      final item = _item()
        ..nivelPrecio = nivelLibre
        ..cantidad.text = '4'
        ..precioLibre.text = '2.50';

      expect(item.esLibre, isTrue);
      expect(item.precio, 2.5);
      expect(item.total, 10.0);
      expect(item.comision, 2.0); // (2.50 - 2.00) x 4
      expect(item.bajoLista, isFalse);
      expect(item.etiquetaPrecio, 'Otro precio');
    });

    test('bajo la lista no genera comision y avisa', () {
      final item = _item()
        ..nivelPrecio = nivelLibre
        ..precioLibre.text = '1.50';

      expect(item.comision, 0);
      expect(item.bajoLista, isTrue);
    });

    test('sin escribir el precio vale cero (la pantalla no deja enviar)', () {
      final item = _item()..nivelPrecio = nivelLibre;

      expect(item.precio, 0);
      expect(item.bajoLista, isFalse);
    });

    test('precargarLibre parte del precio 1 de la unidad o de la caja', () {
      final porUnidad = _item()..precargarLibre();
      final porCaja = _item()
        ..tipoVenta = 'bulto'
        ..precargarLibre();

      expect(porUnidad.precioLibre.text, '2.00');
      expect(porCaja.precioLibre.text, '24.00');
    });
  });

  group('cantidad', () {
    test('acepta la coma como separador decimal', () {
      final item = _item()..cantidad.text = '3,5';

      expect(item.cantidadNumero, 3.5);
    });

    test('un texto vacio o invalido cuenta como cero', () {
      final item = _item()..cantidad.text = '';

      expect(item.cantidadNumero, 0);
      expect(item.total, 0);
    });
  });

  group('stock disponible', () {
    test('una caja trae las unidades de su caja', () {
      final item = _item()
        ..tipoVenta = 'bulto'
        ..cantidad.text = '2';

      expect(item.unidadesPedidas, 24);
    });

    test('avisa solo cuando pide mas de lo disponible', () {
      final item = _item(disponible: '30')..cantidad.text = '30';
      expect(item.excedeDisponible, isFalse);

      item.cantidad.text = '31';
      expect(item.excedeDisponible, isTrue);
    });

    test('3 cajas de 12 superan las 30 unidades disponibles', () {
      final item = _item(disponible: '30')
        ..tipoVenta = 'bulto'
        ..cantidad.text = '3';

      expect(item.excedeDisponible, isTrue);
    });
  });
}
