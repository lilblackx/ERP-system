import 'dart:convert';
import 'dart:io';

import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:material_ui/material_ui.dart';
import 'package:nexoerp_vendedores/app.dart';
import 'package:nexoerp_vendedores/screens/clientes_screen.dart';
import 'package:nexoerp_vendedores/screens/facturas_screen.dart';
import 'package:nexoerp_vendedores/screens/inventario_screen.dart';
import 'package:nexoerp_vendedores/screens/pedido_detalle_screen.dart';
import 'package:nexoerp_vendedores/screens/pedidos_screen.dart';
import 'package:nexoerp_vendedores/screens/reportes_screen.dart';
import 'package:nexoerp_vendedores/services/api_client.dart';
import 'package:nexoerp_vendedores/services/session.dart';
import 'package:nexoerp_vendedores/widgets/comunes.dart';
import 'package:provider/provider.dart';

import 'helpers/almacen_memoria.dart';
import 'helpers/fuentes.dart';

http.Response _json(Object cuerpo, [int estado = 200]) => http.Response(
      jsonEncode(cuerpo),
      estado,
      headers: {'content-type': 'application/json; charset=utf-8'},
    );

Map<String, dynamic> _pagina(List<Map<String, dynamic>> items) =>
    {'items': items, 'total': items.length, 'pagina': 1, 'total_paginas': 1};

/// Servidor falso: responde por "METODO /ruta" y recuerda todo lo que le pidieron.
class _Servidor {
  _Servidor(this.rutas);

  final Map<String, http.Response Function(http.Request)> rutas;
  final peticiones = <http.Request>[];

  Future<http.Response> responder(http.Request peticion) async {
    peticiones.add(peticion);
    final ruta = rutas['${peticion.method} ${peticion.url.path}'];
    if (ruta == null) {
      return _json({'detail': 'ruta no prevista: ${peticion.method} ${peticion.url.path}'}, 404);
    }
    return ruta(peticion);
  }

  List<http.Request> de(String metodo, String ruta) =>
      peticiones.where((p) => p.method == metodo && p.url.path == ruta).toList();
}

/// [ancho]: la fuente de las pruebas (Ahem) dibuja cada letra casi el doble de ancha que Roboto, asi que una
/// pantalla con etiquetas largas se monta mas ancha cuando la prueba verifica contenido y no maquetacion.
Future<void> _montar(
  WidgetTester tester,
  _Servidor servidor,
  Widget pantalla, {
  double alto = 1000,
  double ancho = 400,
  double escala = 1,
}) async {
  await tester.binding.setSurfaceSize(Size(ancho, alto));
  addTearDown(() => tester.binding.setSurfaceSize(null));
  final session = Session(
    ApiClient(
      baseUrl: 'http://servidor.test',
      httpClient: MockClient(servidor.responder),
      almacen: AlmacenMemoria('token'),
    ),
    almacen: AlmacenLocalMemoria(),
  );
  await tester.pumpWidget(
    ChangeNotifierProvider.value(
      value: session,
      child: NexoApp(
        // La letra grande del sistema: [escala] la simula para ver si algo se desborda o se corta.
        home: escala == 1
            ? pantalla
            : Builder(
                builder: (context) => MediaQuery(
                  data: MediaQuery.of(context).copyWith(textScaler: TextScaler.linear(escala)),
                  child: pantalla,
                ),
              ),
      ),
    ),
  );
  await tester.pumpAndSettle();
}

/// Una pestana de la app: va dentro de un Scaffold, como en `HomeScreen`.
Widget _pestana(Widget pantalla) => Scaffold(body: pantalla);

/// Escribe en el unico campo de busqueda y espera a que pase el retardo de 400 ms.
Future<void> _buscar(WidgetTester tester, String texto) async {
  await tester.enterText(find.byType(EditableText), texto);
  await tester.pump(const Duration(milliseconds: 500));
  await tester.pumpAndSettle();
}

const _clientes = [
  {
    'id_cliente': 1,
    'codigo': 'C-001',
    'nombre': 'Abasto Doña Carmen',
    'identificacion': 'V-20000005',
    'telefono': '0261-0000000',
    'direccion': 'Av. 5 de Julio',
    'condicion_credito': 15,
    'limite_credito': '500.00',
  },
  {
    'id_cliente': 2,
    'codigo': 'C-002',
    'nombre': 'Bodega El Centro',
    'identificacion': 'J-40000002',
    'telefono': null,
    'condicion_credito': 0,
  },
];

const _productos = [
  {
    'id_producto': 1,
    'codigo': 'P-0003',
    'nombre': 'Aceite vegetal 1L',
    'precio_1': '33.60',
    'unidades_por_caja': '12',
    'disponible_unidades': '118',
  },
  {
    'id_producto': 2,
    'codigo': 'P-0005',
    'nombre': 'Azúcar 1kg',
    'precio_1': '29.00',
    'unidades_por_caja': '20',
    'disponible_unidades': '0',
  },
  {
    'id_producto': 3,
    'codigo': 'P-0200',
    'nombre': 'Producto sin tarifa',
    'precio_1': null,
    'disponible_unidades': '4',
  },
];

Map<String, dynamic> _pedido({String estado = 'ENVIADO', String? motivo}) => {
      'id': 1,
      'numero': 'PED-000001',
      'estado': estado,
      'cliente': {'id': 5, 'nombre': 'Bodega El Sol'},
      'vendedor': {'id': 3, 'nombre': 'Vendedor Prueba'},
      'condicion_pago': 'CONTADO',
      'observaciones': null,
      'motivo': motivo,
      'fecha_creacion': '2026-12-07T19:20:00',
      'total': '48.00',
      'lineas': [
        {
          'id_producto': 10,
          'nombre': 'Harina Pan',
          'cantidad': '2.00',
          'tipo_venta': 'bulto',
          'precio_unitario': '24.00',
          'subtotal': '48.00',
        },
      ],
    };

void main() {
  setUpAll(cargarFuentes);

  group('Clientes', () {
    testWidgets('lista a los clientes y abre su ficha al tocarlos', (tester) async {
      final servidor = _Servidor({'GET /api/movil/clientes': (_) => _json(_pagina(_clientes))});
      await _montar(tester, servidor, _pestana(const ClientesScreen()));

      expect(find.text('Abasto Doña Carmen'), findsOneWidget);
      expect(find.text('Bodega El Centro'), findsOneWidget);
      expect(find.text('J-40000002 · Sin teléfono'), findsOneWidget);

      await tester.tap(find.text('Abasto Doña Carmen'));
      await tester.pumpAndSettle();

      expect(find.text('C-001'), findsOneWidget);
      expect(find.text('Av. 5 de Julio'), findsOneWidget);
      expect(find.text(r'$500.00'), findsOneWidget);
      expect(find.text('15 días'), findsOneWidget);
    });

    testWidgets('un cliente de solo contado se indica asi y no muestra limite de credito', (tester) async {
      final servidor = _Servidor({'GET /api/movil/clientes': (_) => _json(_pagina(_clientes))});
      await _montar(tester, servidor, _pestana(const ClientesScreen()));

      await tester.tap(find.text('Bodega El Centro'));
      await tester.pumpAndSettle();

      expect(find.text('Solo contado'), findsOneWidget);
      expect(find.text('Límite de crédito'), findsNothing);
    });

    testWidgets('escribir en el buscador consulta al servidor con ese texto', (tester) async {
      final servidor = _Servidor({'GET /api/movil/clientes': (_) => _json(_pagina(_clientes))});
      await _montar(tester, servidor, _pestana(const ClientesScreen()));

      await _buscar(tester, 'carmen');

      expect(servidor.de('GET', '/api/movil/clientes').last.url.queryParameters['buscar'], 'carmen');
    });

    testWidgets('sin clientes lo explica; con una busqueda sin resultados nombra lo buscado', (tester) async {
      final servidor = _Servidor({'GET /api/movil/clientes': (_) => _json(_pagina([]))});
      await _montar(tester, servidor, _pestana(const ClientesScreen()));
      expect(find.text('No tiene clientes asignados'), findsOneWidget);

      await _buscar(tester, 'zzz');

      expect(find.text('Ningún cliente coincide con "zzz"'), findsOneWidget);
    });

    testWidgets('si falla la conexion avisa y "Reintentar" vuelve a cargar', (tester) async {
      var intentos = 0;
      final servidor = _Servidor({
        'GET /api/movil/clientes': (_) {
          // Las lecturas se reintentan una vez solas: la lista solo falla si fallan dos seguidas.
          intentos++;
          if (intentos <= 2) throw const SocketException('Network is unreachable');
          return _json(_pagina(_clientes));
        },
      });
      await _montar(tester, servidor, _pestana(const ClientesScreen()));
      expect(find.textContaining('No se pudo conectar con el servidor'), findsOneWidget);
      expect(find.text('Abasto Doña Carmen'), findsNothing);

      await tester.tap(find.text('Reintentar'));
      await tester.pumpAndSettle();

      expect(find.text('Abasto Doña Carmen'), findsOneWidget);
      expect(find.textContaining('No se pudo conectar'), findsNothing);
    });
  });

  group('Inventario', () {
    testWidgets('muestra precio, presentacion por caja y stock disponible', (tester) async {
      final servidor = _Servidor({'GET /api/movil/inventario': (_) => _json(_pagina(_productos))});
      await _montar(tester, servidor, _pestana(const InventarioScreen()));

      expect(find.text('Aceite vegetal 1L'), findsOneWidget);
      expect(find.text(r'$33.60'), findsOneWidget);
      expect(find.text('P-0003 · Caja de 12'), findsOneWidget);
      expect(find.text('118 und'), findsOneWidget);
    });

    testWidgets('un producto agotado dice "Sin stock" con texto, no solo con color', (tester) async {
      final servidor = _Servidor({'GET /api/movil/inventario': (_) => _json(_pagina(_productos))});
      await _montar(tester, servidor, _pestana(const InventarioScreen()));

      expect(find.text('Sin stock'), findsOneWidget);
    });

    testWidgets('un producto sin tarifa dice "Sin precio" en vez de cero', (tester) async {
      final servidor = _Servidor({'GET /api/movil/inventario': (_) => _json(_pagina(_productos))});
      await _montar(tester, servidor, _pestana(const InventarioScreen()));

      expect(find.text('Sin precio'), findsOneWidget);
      expect(find.text('P-0200'), findsOneWidget);
    });

    testWidgets('tocar un producto abre su ficha con precio por caja y por unidad', (tester) async {
      final servidor = _Servidor({'GET /api/movil/inventario': (_) => _json(_pagina(_productos))});
      await _montar(tester, servidor, _pestana(const InventarioScreen()), alto: 1600);

      await tester.tap(find.text('Aceite vegetal 1L'));
      await tester.pumpAndSettle();

      expect(find.text('Precio 1'), findsOneWidget);
      expect(find.text(r'$33.60 por caja'), findsOneWidget);
      expect(find.text(r'$2.80 por unidad'), findsOneWidget);
      // Los niveles que el producto no trae no se inventan.
      expect(find.text('Precio 2'), findsOneWidget);
      expect(
          find.text('Sin precio'), findsNWidgets(3)); // precios 2 y 3 de la ficha, y el producto sin tarifa de la lista
      expect(find.text('Caja de 12'), findsOneWidget);
    });

    testWidgets('el buscador consulta por codigo o nombre', (tester) async {
      final servidor = _Servidor({'GET /api/movil/inventario': (_) => _json(_pagina(_productos))});
      await _montar(tester, servidor, _pestana(const InventarioScreen()));

      await _buscar(tester, 'aceite');

      expect(servidor.de('GET', '/api/movil/inventario').last.url.queryParameters['buscar'], 'aceite');
    });
  });

  group('Facturas', () {
    final factura = {
      'id': 1,
      'numero': 'FV-000001',
      'estado': 'EMITIDA',
      'cliente': 'Bodega El Centro',
      'vendedor': 'Vendedor Prueba',
      'fecha_emision': '2026-12-07T15:24:00',
      'condicion_pago': 'CREDITO',
      'total': '1.50',
      'detalles': [
        {
          'nombre': 'Avena en hojuelas 400g',
          'cantidad': '1.00',
          'tipo_venta': 'unidad',
          'precio_unitario': '1.50',
          'subtotal': '1.50',
        },
      ],
      'pagos': [
        {'metodo': 'Transferencia', 'referencia': 'REF-123', 'monto': '1.50'},
      ],
    };

    testWidgets('lista las facturas con su total y estado', (tester) async {
      final servidor = _Servidor({
        'GET /api/movil/facturas': (_) => _json(_pagina([factura]))
      });
      await _montar(tester, servidor, _pestana(const FacturasScreen()));

      expect(find.text('Bodega El Centro'), findsOneWidget);
      expect(find.text('FV-000001 · 07/12/2026 15:24'), findsOneWidget);
      expect(find.text(r'$1.50'), findsOneWidget);
      expect(find.text('Emitida'), findsOneWidget);
    });

    testWidgets('tocar una factura abre su detalle con productos, pagos y el boton de PDF', (tester) async {
      final servidor = _Servidor({
        'GET /api/movil/facturas': (_) => _json(_pagina([factura])),
        'GET /api/movil/facturas/1': (_) => _json(factura),
      });
      await _montar(tester, servidor, _pestana(const FacturasScreen()));

      await tester.tap(find.text('Bodega El Centro'));
      await tester.pumpAndSettle();

      expect(find.text('Factura FV-000001'), findsOneWidget);
      expect(find.text('Avena en hojuelas 400g'), findsOneWidget);
      expect(find.text('1 unidad × \$1.50'), findsOneWidget);
      expect(find.text('Transferencia'), findsOneWidget);
      expect(find.text('REF-123'), findsOneWidget);
      expect(find.text('Ver PDF · compartir o descargar'), findsOneWidget);
    });

    testWidgets('una factura sin pagos no muestra la seccion de pagos', (tester) async {
      final sinPagos = {...factura, 'pagos': <Map<String, dynamic>>[]};
      final servidor = _Servidor({
        'GET /api/movil/facturas': (_) => _json(_pagina([sinPagos])),
        'GET /api/movil/facturas/1': (_) => _json(sinPagos),
      });
      await _montar(tester, servidor, _pestana(const FacturasScreen()));

      await tester.tap(find.text('Bodega El Centro'));
      await tester.pumpAndSettle();

      expect(find.text('PAGOS'), findsNothing);
    });

    testWidgets('si el detalle falla ofrece reintentar', (tester) async {
      var intentos = 0;
      final servidor = _Servidor({
        'GET /api/movil/facturas': (_) => _json(_pagina([factura])),
        'GET /api/movil/facturas/1': (_) {
          intentos++;
          return intentos == 1 ? _json({'detail': 'No tiene permiso para ver esta factura'}, 403) : _json(factura);
        },
      });
      await _montar(tester, servidor, _pestana(const FacturasScreen()));
      await tester.tap(find.text('Bodega El Centro'));
      await tester.pumpAndSettle();
      expect(find.text('No tiene permiso para ver esta factura'), findsOneWidget);

      await tester.tap(find.text('Reintentar'));
      await tester.pumpAndSettle();

      expect(find.text('Avena en hojuelas 400g'), findsOneWidget);
    });

    testWidgets('el buscador filtra por numero o cliente', (tester) async {
      final servidor = _Servidor({
        'GET /api/movil/facturas': (_) => _json(_pagina([factura]))
      });
      await _montar(tester, servidor, _pestana(const FacturasScreen()));

      await _buscar(tester, 'FV-000001');

      expect(servidor.de('GET', '/api/movil/facturas').last.url.queryParameters['buscar'], 'FV-000001');
    });
  });

  group('Detalle de pedido', () {
    testWidgets('muestra cliente, estado, productos y total', (tester) async {
      final servidor = _Servidor({'GET /api/movil/pedidos/1': (_) => _json(_pedido())});
      await _montar(tester, servidor, const PedidoDetalleScreen(idPedido: 1));

      expect(find.text('Pedido PED-000001'), findsOneWidget);
      expect(find.text('Bodega El Sol'), findsOneWidget);
      expect(find.text('Enviado'), findsOneWidget);
      expect(find.text('Harina Pan'), findsOneWidget);
      expect(find.text('2 cajas × \$24.00'), findsOneWidget);
      expect(find.text(r'$48.00'), findsWidgets);
    });

    testWidgets('un pedido enviado se puede anular', (tester) async {
      final servidor = _Servidor({'GET /api/movil/pedidos/1': (_) => _json(_pedido())});
      await _montar(tester, servidor, const PedidoDetalleScreen(idPedido: 1));

      expect(find.text('Anular pedido'), findsOneWidget);
    });

    for (final estado in ['FACTURADO', 'ANULADO', 'APROBADO']) {
      testWidgets('un pedido $estado no se puede anular', (tester) async {
        final servidor = _Servidor({'GET /api/movil/pedidos/1': (_) => _json(_pedido(estado: estado))});
        await _montar(tester, servidor, const PedidoDetalleScreen(idPedido: 1));

        expect(find.text('Anular pedido'), findsNothing);
      });
    }

    testWidgets('anular envia el motivo, recarga el pedido y quita el boton', (tester) async {
      var estado = 'ENVIADO';
      final servidor = _Servidor({
        'GET /api/movil/pedidos/1': (_) =>
            _json(_pedido(estado: estado, motivo: estado == 'ANULADO' ? 'Cliente canceló' : null)),
        'POST /api/movil/pedidos/1/anular': (_) {
          estado = 'ANULADO';
          return _json(_pedido(estado: 'ANULADO'));
        },
      });
      await _montar(tester, servidor, const PedidoDetalleScreen(idPedido: 1));

      await tester.tap(find.text('Anular pedido'));
      await tester.pumpAndSettle();
      await tester.enterText(find.byType(EditableText), 'Cliente canceló');
      await tester.tap(find.text('Anular'));
      await tester.pumpAndSettle();

      final envios = servidor.de('POST', '/api/movil/pedidos/1/anular');
      expect(envios, hasLength(1));
      expect(jsonDecode(envios.single.body), {'motivo': 'Cliente canceló'});
      expect(find.text('Anulado'), findsOneWidget);
      expect(find.text('Anular pedido'), findsNothing);
    });

    testWidgets('anular sin escribir motivo no manda el campo', (tester) async {
      final servidor = _Servidor({
        'GET /api/movil/pedidos/1': (_) => _json(_pedido()),
        'POST /api/movil/pedidos/1/anular': (_) => _json(_pedido(estado: 'ANULADO')),
      });
      await _montar(tester, servidor, const PedidoDetalleScreen(idPedido: 1));

      await tester.tap(find.text('Anular pedido'));
      await tester.pumpAndSettle();
      await tester.tap(find.text('Anular'));
      await tester.pumpAndSettle();

      expect(jsonDecode(servidor.de('POST', '/api/movil/pedidos/1/anular').single.body), isEmpty);
    });

    testWidgets('cancelar el dialogo no anula nada', (tester) async {
      final servidor = _Servidor({'GET /api/movil/pedidos/1': (_) => _json(_pedido())});
      await _montar(tester, servidor, const PedidoDetalleScreen(idPedido: 1));

      await tester.tap(find.text('Anular pedido'));
      await tester.pumpAndSettle();
      await tester.tap(find.text('Cancelar'));
      await tester.pumpAndSettle();

      expect(servidor.de('POST', '/api/movil/pedidos/1/anular'), isEmpty);
      expect(find.text('Anular pedido'), findsOneWidget);
    });

    testWidgets('si el servidor rechaza la anulacion muestra el motivo y deja el pedido como estaba', (tester) async {
      final servidor = _Servidor({
        'GET /api/movil/pedidos/1': (_) => _json(_pedido()),
        'POST /api/movil/pedidos/1/anular': (_) => _json({'detail': 'El pedido ya fue facturado'}, 400),
      });
      await _montar(tester, servidor, const PedidoDetalleScreen(idPedido: 1));

      await tester.tap(find.text('Anular pedido'));
      await tester.pumpAndSettle();
      await tester.tap(find.text('Anular'));
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 100));

      expect(find.text('El pedido ya fue facturado'), findsOneWidget);
      expect(find.text('Enviado'), findsOneWidget);
    });
  });

  group('Letra grande del sistema (160 %, pantalla de 360)', () {
    // Un desborde lanza una excepcion de maquetacion y la prueba falla; con letra normal no se ven.
    testWidgets('clientes e inventario', (tester) async {
      final servidor = _Servidor({
        'GET /api/movil/clientes': (_) => _json(_pagina(_clientes)),
        'GET /api/movil/inventario': (_) => _json(_pagina(_productos)),
      });
      await _montar(tester, servidor, _pestana(const ClientesScreen()), ancho: 360, alto: 740, escala: 1.6);
      expect(tester.takeException(), isNull);
      await _montar(tester, servidor, _pestana(const InventarioScreen()), ancho: 360, alto: 740, escala: 1.6);
      expect(tester.takeException(), isNull);
    });

    testWidgets('reportes: ventas y comisiones', (tester) async {
      final servidor = _Servidor({
        'GET /api/movil/reportes/ventas': (_) => _json({
              'total': '1250.00',
              'total_periodo_anterior': '1000.00',
              'facturas': 5,
              'ticket_promedio': '250.00',
              'anuladas': 1,
              'contado': '250.00',
              'credito': '1000.00',
              'agrupacion': 'dia',
              'serie': [
                {'periodo': '2026-12-05', 'total': '500.00', 'facturas': 2},
                {'periodo': '2026-12-07', 'total': '750.00', 'facturas': 3},
              ],
              'clientes': [
                {'cliente': 'Bodega El Centro con un nombre bastante largo', 'facturas': 3, 'total': '900.00'},
              ],
              'productos': [
                {'producto': 'Avena 400g', 'facturas': 2, 'total': '300.00'},
              ],
            }),
      });
      await _montar(tester, servidor, _pestana(const ReportesScreen()), ancho: 360, alto: 2800, escala: 1.6);
      expect(tester.takeException(), isNull);
    });
  });

  group('Reportes', () {
    final ventas = {
      'total': '1250.00',
      'total_periodo_anterior': '1000.00',
      'facturas': 5,
      'ticket_promedio': '250.00',
      'anuladas': 1,
      'contado': '250.00',
      'credito': '1000.00',
      'agrupacion': 'dia',
      'serie': [
        {'periodo': '2026-12-05', 'total': '500.00', 'facturas': 2},
        {'periodo': '2026-12-07', 'total': '750.00', 'facturas': 3},
      ],
      'clientes': [
        {'cliente': 'Bodega El Centro', 'facturas': 3, 'total': '900.00'},
      ],
      'productos': [
        {'producto': 'Avena 400g', 'facturas': 2, 'total': '300.00'},
      ],
    };

    final comisiones = {
      'saldo_por_cobrar': '80.00',
      'saldo_en_espera': '20.00',
      'pendiente': '20.00',
      'liberada': '80.00',
      'pagada': '0.00',
      'total': '100.00',
      'facturas': [
        {
          'id_factura': 1,
          'cliente': 'Bodega El Centro',
          'numero': 'FV-000001',
          'fecha': '2026-12-07T15:24:00',
          'monto': '10.00',
          'estado': 'LIBERADA',
        },
      ],
    };

    _Servidor servidor0({Map<String, dynamic>? v, Map<String, dynamic>? c}) => _Servidor({
          'GET /api/movil/reportes/ventas': (_) => _json(v ?? ventas),
          'GET /api/movil/reportes/comisiones': (_) => _json(c ?? comisiones),
        });

    testWidgets('mis ventas: total, variacion contra el periodo anterior, cifras y rankings', (tester) async {
      await _montar(tester, servidor0(), _pestana(const ReportesScreen()), alto: 2400);

      expect(find.text('Total vendido'), findsOneWidget);
      expect(find.text(r'$1,250.00'), findsOneWidget);
      expect(find.text(r'25.0% vs. periodo anterior ($1,000.00)'), findsOneWidget);
      expect(find.text('5'), findsOneWidget);
      expect(find.text(r'$250.00'), findsOneWidget);
      expect(find.text('1 factura(s) anulada(s) en el periodo, fuera del total.'), findsOneWidget);
      expect(find.text('MIS MEJORES CLIENTES'), findsOneWidget);
      expect(find.text('Bodega El Centro'), findsOneWidget);
      expect(find.text('Avena 400g'), findsOneWidget);
    });

    testWidgets('pide por defecto "este mes": del dia 1 a hoy', (tester) async {
      final servidor = servidor0();
      await _montar(tester, servidor, _pestana(const ReportesScreen()), alto: 2400);

      final ahora = DateTime.now();
      String dos(int v) => v.toString().padLeft(2, '0');
      final consulta = servidor.de('GET', '/api/movil/reportes/ventas').single.url.queryParameters;
      expect(consulta['desde'], '${ahora.year}-${dos(ahora.month)}-01');
      expect(consulta['hasta'], '${ahora.year}-${dos(ahora.month)}-${dos(ahora.day)}');
    });

    testWidgets('el periodo "Hoy" consulta un solo dia', (tester) async {
      final servidor = servidor0();
      await _montar(tester, servidor, _pestana(const ReportesScreen()), alto: 2400);

      await tester.tap(find.text('Hoy'));
      await tester.pumpAndSettle();

      final consulta = servidor.de('GET', '/api/movil/reportes/ventas').last.url.queryParameters;
      expect(consulta['desde'], consulta['hasta']);
    });

    testWidgets('sin ventas lo dice en vez de dibujar un grafico vacio', (tester) async {
      final vacio = {
        'total': '0',
        'total_periodo_anterior': '0',
        'facturas': 0,
        'ticket_promedio': '0',
        'anuladas': 0,
        'contado': '0',
        'credito': '0',
        'agrupacion': 'dia',
        'serie': <Map<String, dynamic>>[],
        'clientes': <Map<String, dynamic>>[],
        'productos': <Map<String, dynamic>>[],
      };
      await _montar(tester, servidor0(v: vacio), _pestana(const ReportesScreen()), alto: 2400);

      expect(find.text('Sin ventas en el periodo anterior'), findsOneWidget);
      expect(find.text('Sin ventas en el periodo'), findsOneWidget);
      expect(find.text('MIS MEJORES CLIENTES'), findsNothing);
    });

    testWidgets('mis comisiones: lo que puede cobrar hoy y el desglose', (tester) async {
      final servidor = servidor0();
      await _montar(tester, servidor, _pestana(const ReportesScreen()), alto: 2400, ancho: 800);

      await tester.tap(find.text('Comisiones'));
      await tester.pumpAndSettle();

      expect(servidor.de('GET', '/api/movil/reportes/comisiones'), hasLength(1));
      expect(find.text('Por cobrar hoy'), findsOneWidget);
      expect(find.text(r'$80.00'), findsWidgets);
      expect(find.text('Pendientes (cliente no ha pagado)'), findsOneWidget);
      expect(find.text('POR FACTURA (1)'), findsOneWidget);
      expect(find.text('FV-000001 · 07/12/2026 15:24'), findsOneWidget);
    });

    testWidgets('si el reporte falla ofrece reintentar', (tester) async {
      var intentos = 0;
      final servidor = _Servidor({
        'GET /api/movil/reportes/ventas': (_) {
          intentos++;
          if (intentos <= 2) throw const SocketException('Network is unreachable');
          return _json(ventas);
        },
      });
      await _montar(tester, servidor, _pestana(const ReportesScreen()), alto: 2400);
      expect(find.textContaining('No se pudo conectar con el servidor'), findsOneWidget);

      await tester.tap(find.text('Reintentar'));
      await tester.pumpAndSettle();

      expect(find.text(r'$1,250.00'), findsOneWidget);
    });
  });
  group('Pedidos', () {
    testWidgets('arrastrar para refrescar actualiza tambien el resumen del mes', (tester) async {
      var ventas = '0.00';
      final servidor = _Servidor({
        'GET /api/movil/pedidos': (_) => _json(_pagina([])),
        'GET /api/movil/resumen': (_) => _json({
              'ventas_mes': ventas,
              'comision_mes': '0.00',
              'vencidas_cantidad': 0,
              'vencidas_total': '0.00',
            }),
      });
      await _montar(tester, servidor, _pestana(const PedidosScreen()));
      expect(find.text(r'$22.30'), findsNothing);

      ventas = '22.30';
      await tester.fling(
          find.text('Aún no hay pedidos.\nToque «Nuevo pedido» para crear el primero.'), const Offset(0, 400), 1000);
      await tester.pumpAndSettle();

      expect(find.text(r'$22.30'), findsOneWidget);
      expect(servidor.de('GET', '/api/movil/resumen').length, 2);
    });
  });

  test('la cantidad de una linea lleva su unidad en singular o plural', () {
    expect(cantidadConUnidad('1.00', 'unidad'), '1 unidad');
    expect(cantidadConUnidad('5.00', 'unidad'), '5 unidades');
    expect(cantidadConUnidad('1', 'bulto'), '1 caja');
    expect(cantidadConUnidad('2', 'bulto'), '2 cajas');
    expect(cantidadConUnidad('2.5', null), '2.5 unidades');
  });

  test('la condicion de pago se muestra con mayuscula y tilde', () {
    expect(condicionDePago('contado'), 'Contado');
    expect(condicionDePago('credito'), 'Crédito');
    expect(condicionDePago(null), '-');
  });
}
