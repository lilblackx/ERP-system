import 'package:flutter_test/flutter_test.dart';
import 'package:nexoerp_vendedores/precios.dart';

void main() {
  Map<String, dynamic> producto({Object? lista = '24.00', Object? cajas = '12.00'}) =>
      {'precio_1': lista, 'unidades_por_caja': cajas};

  group('precioDeLista', () {
    test('por bulto es el precio de la caja', () {
      expect(precioDeLista(producto(), 'bulto'), 24.0);
    });

    test('por unidad es el precio de la caja entre sus unidades', () {
      expect(precioDeLista(producto(), 'unidad'), 2.0);
    });

    test('redondea a centavos como el servidor', () {
      expect(precioDeLista(producto(lista: '10.00', cajas: '3'), 'unidad'), 3.33);
    });

    test('sin caja o con una sola unidad por caja el precio de la unidad es el de lista', () {
      expect(precioDeLista(producto(cajas: null), 'unidad'), 24.0);
      expect(precioDeLista(producto(cajas: '1'), 'unidad'), 24.0);
    });

    test('sin precio, o con precio cero, no hay precio de lista', () {
      expect(precioDeLista(producto(lista: null), 'unidad'), isNull);
      expect(precioDeLista(producto(lista: '0'), 'unidad'), isNull);
    });

    test('acepta numeros y texto con coma', () {
      expect(precioDeLista(producto(lista: 24, cajas: 12), 'unidad'), 2.0);
      expect(precioDeLista(producto(lista: '24,00', cajas: '12,0'), 'unidad'), 2.0);
    });
  });

  group('precioDeNivel', () {
    final conNiveles = {'precio_1': '24.00', 'precio_2': '21.60', 'precio_3': null, 'unidades_por_caja': '12'};

    test('usa el precio del nivel, por caja o por unidad', () {
      expect(precioDeNivel(conNiveles, 'precio_2', 'bulto'), 21.6);
      expect(precioDeNivel(conNiveles, 'precio_2', 'unidad'), 1.8);
    });

    test('un nivel sin precio es null', () {
      expect(precioDeNivel(conNiveles, 'precio_3', 'bulto'), isNull);
    });
  });

  group('comisionEstimada', () {
    test('es lo vendido por encima del precio 1', () {
      expect(comisionEstimada(producto(), 'bulto', 26.5, 2), 5.0);
      expect(comisionEstimada(producto(), 'unidad', 2.5, 10), 5.0);
    });

    test('es cero al precio 1 o por debajo', () {
      expect(comisionEstimada(producto(), 'bulto', 24, 3), 0);
      expect(comisionEstimada(producto(), 'bulto', 20, 3), 0);
    });
  });

  group('unidadesPorCaja', () {
    test('es null si no hay caja configurada', () {
      expect(unidadesPorCaja(producto(cajas: null)), isNull);
      expect(unidadesPorCaja(producto(cajas: '0')), isNull);
      expect(unidadesPorCaja(producto(cajas: '12.00')), 12.0);
    });
  });

  group('unidadesDeLinea', () {
    test('un bulto trae las unidades de su caja', () {
      expect(unidadesDeLinea(producto(), 'bulto', 2), 24.0);
      expect(unidadesDeLinea(producto(), 'unidad', 5), 5.0);
    });

    test('un bulto sin caja cuenta como una unidad por bulto', () {
      expect(unidadesDeLinea(producto(cajas: null), 'bulto', 3), 3.0);
    });
  });

  group('numero', () {
    test('devuelve null si no es un numero', () {
      expect(numero(null), isNull);
      expect(numero('abc'), isNull);
      expect(numero(' 7,5 '), 7.5);
    });
  });
}
