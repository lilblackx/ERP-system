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
