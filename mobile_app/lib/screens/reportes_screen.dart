import 'package:material_ui/material_ui.dart';
import 'package:shadcn_ui/shadcn_ui.dart';
import 'package:provider/provider.dart';

import '../precios.dart';
import '../services/session.dart';
import '../theme.dart';
import '../widgets/comunes.dart';
import 'factura_detalle_screen.dart';

/// Reportes del vendedor sobre lo suyo: sus ventas y sus comisiones en un periodo.
class ReportesScreen extends StatefulWidget {
  const ReportesScreen({super.key});

  @override
  State<ReportesScreen> createState() => _ReportesScreenState();
}

enum _Periodo { hoy, semana, mes, mesPasado, anio, otro }

class _ReportesScreenState extends State<ReportesScreen> {
  String _vista = 'ventas';
  _Periodo _periodo = _Periodo.mes;
  late DateTimeRange _rango = _rangoDe(_Periodo.mes);

  Map<String, dynamic>? _datos;
  String? _error;
  bool _cargando = false;
  int _generacion = 0;

  @override
  void initState() {
    super.initState();
    _cargar();
  }

  static DateTimeRange _rangoDe(_Periodo periodo) {
    final ahora = DateTime.now();
    final hoy = DateTime(ahora.year, ahora.month, ahora.day);
    return switch (periodo) {
      _Periodo.hoy => DateTimeRange(start: hoy, end: hoy),
      _Periodo.semana => DateTimeRange(start: hoy.subtract(const Duration(days: 6)), end: hoy),
      _Periodo.mesPasado => DateTimeRange(
          start: DateTime(hoy.year, hoy.month - 1, 1),
          end: DateTime(hoy.year, hoy.month, 0),
        ),
      _Periodo.anio => DateTimeRange(start: DateTime(hoy.year, 1, 1), end: hoy),
      _ => DateTimeRange(start: DateTime(hoy.year, hoy.month, 1), end: hoy),
    };
  }

  Future<void> _cargar() async {
    final generacion = ++_generacion;
    setState(() {
      _cargando = true;
      _error = null;
    });
    try {
      final api = context.read<Session>().api;
      final datos = _vista == 'ventas'
          ? await api.reporteVentas(_rango.start, _rango.end)
          : await api.reporteComisiones(_rango.start, _rango.end);
      if (!mounted || generacion != _generacion) return;
      setState(() => _datos = datos);
    } catch (error) {
      if (mounted && generacion == _generacion) setState(() => _error = error.toString());
    } finally {
      if (mounted && generacion == _generacion) setState(() => _cargando = false);
    }
  }

  Future<void> _elegirPeriodo(_Periodo periodo) async {
    if (periodo == _Periodo.otro) {
      final ahora = DateTime.now();
      final elegido = await showShadDialog<DateTimeRange>(
        context: context,
        builder: (_) => _DialogoPeriodo(inicial: _rango, desde: DateTime(ahora.year - 3), hasta: ahora),
      );
      if (elegido == null) return;
      if (elegido.duration.inDays > 366) {
        if (mounted) avisar(context, 'El periodo no puede superar un año', error: true);
        return;
      }
      setState(() {
        _periodo = periodo;
        _rango = elegido;
        _datos = null;
      });
    } else {
      setState(() {
        _periodo = periodo;
        _rango = _rangoDe(periodo);
        _datos = null;
      });
    }
    _cargar();
  }

  void _cambiarVista(String vista) {
    if (vista == _vista) return;
    setState(() {
      _vista = vista;
      _datos = null;
    });
    _cargar();
  }

  static const _nombresPeriodo = {
    _Periodo.hoy: 'Hoy',
    _Periodo.semana: '7 días',
    _Periodo.mes: 'Este mes',
    _Periodo.mesPasado: 'Mes pasado',
    _Periodo.anio: 'Este año',
    _Periodo.otro: 'Otro…',
  };

  @override
  Widget build(BuildContext context) {
    final datos = _datos;
    Widget cuerpo;
    if (_error != null && datos == null) {
      cuerpo = MensajeLista(icono: LucideIcons.cloudOff, texto: _error!, error: true, onReintentar: _cargar);
    } else if (datos == null) {
      cuerpo = const Center(child: CircularProgressIndicator());
    } else {
      cuerpo = RefreshIndicator(
        onRefresh: _cargar,
        child: ListView(
          physics: const AlwaysScrollableScrollPhysics(),
          padding: const EdgeInsets.fromLTRB(12, 4, 12, 24),
          children: _vista == 'ventas' ? _ventas(datos) : _comisiones(datos),
        ),
      );
    }

    return Column(
      children: [
        Container(
          color: NexoColors.cardBg,
          padding: const EdgeInsets.fromLTRB(12, 10, 12, 8),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              Row(
                children: [
                  Expanded(
                    child: OpcionFiltro(
                      etiqueta: 'Mis ventas',
                      icono: LucideIcons.trendingUp,
                      elegida: _vista == 'ventas',
                      onTap: () => _cambiarVista('ventas'),
                    ),
                  ),
                  const SizedBox(width: 8),
                  Expanded(
                    child: OpcionFiltro(
                      etiqueta: 'Mis comisiones',
                      icono: LucideIcons.piggyBank,
                      elegida: _vista == 'comisiones',
                      onTap: () => _cambiarVista('comisiones'),
                    ),
                  ),
                ],
              ),
              const SizedBox(height: 8),
              SingleChildScrollView(
                scrollDirection: Axis.horizontal,
                child: Row(
                  children: [
                    for (final periodo in _Periodo.values)
                      Padding(
                        padding: const EdgeInsets.only(right: 6),
                        child: OpcionFiltro(
                          etiqueta: _nombresPeriodo[periodo]!,
                          elegida: _periodo == periodo,
                          onTap: () => _elegirPeriodo(periodo),
                        ),
                      ),
                  ],
                ),
              ),
              const SizedBox(height: 4),
              Text(
                '${fecha(_rango.start.toIso8601String())} – ${fecha(_rango.end.toIso8601String())}',
                style: const TextStyle(color: NexoColors.textMuted, fontSize: 12),
              ),
            ],
          ),
        ),
        if (_cargando && datos != null) const ShadProgress(minHeight: 2) else const SizedBox(height: 2),
        Expanded(child: cuerpo),
      ],
    );
  }

  // ── Ventas ───────────────────────────────────────────────────────────

  List<Widget> _ventas(Map<String, dynamic> datos) {
    final total = numero(datos['total']) ?? 0;
    final anterior = numero(datos['total_periodo_anterior']) ?? 0;
    final serie = (datos['serie'] as List<dynamic>? ?? []).cast<Map<String, dynamic>>();
    final clientes = (datos['clientes'] as List<dynamic>? ?? []).cast<Map<String, dynamic>>();
    final productos = (datos['productos'] as List<dynamic>? ?? []).cast<Map<String, dynamic>>();
    final anuladas = (datos['anuladas'] as num?) ?? 0;

    return [
      _TarjetaPrincipal(
        etiqueta: 'Total vendido',
        valor: dinero(total),
        detalle: _variacion(total, anterior),
      ),
      const SizedBox(height: 8),
      Row(
        children: [
          Expanded(child: _Indicador(etiqueta: 'Facturas', valor: '${datos['facturas'] ?? 0}')),
          const SizedBox(width: 8),
          Expanded(child: _Indicador(etiqueta: 'Ticket promedio', valor: dinero(datos['ticket_promedio']))),
        ],
      ),
      if (anuladas > 0)
        Padding(
          padding: const EdgeInsets.only(top: 6, left: 4),
          child: Text(
            '$anuladas factura(s) anulada(s) en el periodo, fuera del total.',
            style: const TextStyle(color: NexoColors.textMuted, fontSize: 12),
          ),
        ),
      if (total > 0) ...[
        const TituloSeccion('Contado y crédito'),
        ShadCard(
          padding: EdgeInsets.zero,
          child: Padding(
            padding: const EdgeInsets.all(14),
            child: _BarraDividida(
              partes: [
                ('Contado', numero(datos['contado']) ?? 0, NexoColors.primary),
                ('Crédito', numero(datos['credito']) ?? 0, const Color(0xFF7FA8DE)),
              ],
            ),
          ),
        ),
      ],
      TituloSeccion(datos['agrupacion'] == 'mes' ? 'Ventas por mes' : 'Ventas por día'),
      ShadCard(
        padding: EdgeInsets.zero,
        child: Padding(
          padding: const EdgeInsets.fromLTRB(12, 14, 12, 10),
          child: serie.isEmpty
              ? const Padding(
                  padding: EdgeInsets.symmetric(vertical: 24),
                  child: Center(child: Text('Sin ventas en el periodo', style: TextStyle(color: NexoColors.textMuted))),
                )
              : _GraficoBarras(serie: serie, porMes: datos['agrupacion'] == 'mes'),
        ),
      ),
      if (clientes.isNotEmpty) ...[
        const TituloSeccion('Mis mejores clientes'),
        _Ranking(filas: clientes, campo: 'cliente'),
      ],
      if (productos.isNotEmpty) ...[
        const TituloSeccion('Productos más vendidos'),
        _Ranking(filas: productos, campo: 'producto'),
      ],
    ];
  }

  Widget? _variacion(double actual, double anterior) {
    if (anterior <= 0) {
      return const Text('Sin ventas en el periodo anterior', style: TextStyle(color: Color(0xFFBFDBFE), fontSize: 12));
    }
    final cambio = (actual - anterior) / anterior * 100;
    final sube = cambio >= 0;
    return Row(
      mainAxisSize: MainAxisSize.min,
      children: [
        Icon(sube ? LucideIcons.arrowUp : LucideIcons.arrowDown, size: 14, color: Colors.white),
        const SizedBox(width: 2),
        // Flexible: con letra grande en el sistema el texto baja de linea en vez de desbordar la tarjeta.
        Flexible(
          child: Text(
            '${cambio.abs().toStringAsFixed(1)}% vs. periodo anterior (${dinero(anterior)})',
            style: const TextStyle(color: Colors.white, fontSize: 12),
          ),
        ),
      ],
    );
  }

  // ── Comisiones ───────────────────────────────────────────────────────

  List<Widget> _comisiones(Map<String, dynamic> datos) {
    final facturas = (datos['facturas'] as List<dynamic>? ?? []).cast<Map<String, dynamic>>();
    return [
      _TarjetaPrincipal(
        etiqueta: 'Por cobrar hoy',
        valor: dinero(datos['saldo_por_cobrar']),
        detalle: Text(
          'Liberadas: el cliente ya pagó. En espera de pago del cliente: ${dinero(datos['saldo_en_espera'])}',
          style: const TextStyle(color: Color(0xFFBFDBFE), fontSize: 12),
        ),
      ),
      const TituloSeccion('Generadas en el periodo'),
      ShadCard(
        padding: EdgeInsets.zero,
        child: Padding(
          padding: const EdgeInsets.all(16),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              FilaDato.texto('Pendientes (cliente no ha pagado)', dinero(datos['pendiente'])),
              FilaDato.texto('Liberadas (por cobrar)', dinero(datos['liberada'])),
              FilaDato.texto('Pagadas', dinero(datos['pagada'])),
              const ShadSeparator.horizontal(margin: EdgeInsets.symmetric(vertical: 6)),
              FilaDato.texto('Total', dinero(datos['total']), destacado: true),
            ],
          ),
        ),
      ),
      TituloSeccion('Por factura (${facturas.length})'),
      if (facturas.isEmpty)
        const ShadCard(
          padding: EdgeInsets.zero,
          child: Padding(
            padding: EdgeInsets.symmetric(vertical: 24),
            child: Center(
              child: Text('Sin comisiones en el periodo', style: TextStyle(color: NexoColors.textMuted)),
            ),
          ),
        )
      else
        for (final factura in facturas) ...[
          TarjetaLista(
            icono: const IconoTarjeta(LucideIcons.receipt),
            titulo: factura['cliente']?.toString() ?? '',
            subtitulo: Text('${factura['numero'] ?? ''} · ${fecha(factura['fecha'])}'),
            trailing: Column(
              mainAxisAlignment: MainAxisAlignment.center,
              crossAxisAlignment: CrossAxisAlignment.end,
              children: [
                Text(dinero(factura['monto']), style: const TextStyle(fontWeight: FontWeight.w700)),
                const SizedBox(height: 4),
                EstadoChip(factura['estado']?.toString()),
              ],
            ),
            onTap: () => Navigator.of(context).push(
              MaterialPageRoute<void>(
                builder: (_) => FacturaDetalleScreen(idFactura: factura['id_factura'] as int),
              ),
            ),
          ),
          const SizedBox(height: 8),
        ],
    ];
  }
}

/// Cifra principal sobre fondo azul.
class _TarjetaPrincipal extends StatelessWidget {
  const _TarjetaPrincipal({required this.etiqueta, required this.valor, this.detalle});

  final String etiqueta;
  final String valor;
  final Widget? detalle;

  @override
  Widget build(BuildContext context) {
    return Container(
      margin: const EdgeInsets.only(top: 8),
      padding: const EdgeInsets.all(18),
      decoration: BoxDecoration(
        color: NexoColors.primary,
        borderRadius: BorderRadius.circular(14),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Text(etiqueta, style: const TextStyle(color: Color(0xFFBFDBFE), fontSize: 13)),
          const SizedBox(height: 4),
          Text(valor, style: const TextStyle(color: Colors.white, fontSize: 30, fontWeight: FontWeight.w700)),
          if (detalle != null) ...[const SizedBox(height: 6), detalle!],
        ],
      ),
    );
  }
}

class _Indicador extends StatelessWidget {
  const _Indicador({required this.etiqueta, required this.valor});

  final String etiqueta;
  final String valor;

  @override
  Widget build(BuildContext context) {
    return ShadCard(
      padding: const EdgeInsets.all(14),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Text(etiqueta, style: const TextStyle(color: NexoColors.textMuted, fontSize: 12)),
          const SizedBox(height: 4),
          Text(valor, style: const TextStyle(fontSize: 20, fontWeight: FontWeight.w700, color: NexoColors.textDark)),
        ],
      ),
    );
  }
}

/// Barra horizontal partida en segmentos (2 px de separacion), con leyenda que nombra cada parte y su valor.
class _BarraDividida extends StatelessWidget {
  const _BarraDividida({required this.partes});

  final List<(String, double, Color)> partes;

  @override
  Widget build(BuildContext context) {
    final total = partes.fold<double>(0, (suma, parte) => suma + parte.$2);
    final visibles = partes.where((parte) => parte.$2 > 0).toList();
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        ClipRRect(
          borderRadius: BorderRadius.circular(4),
          child: SizedBox(
            height: 14,
            // Sin stretch los ColoredBox (que no tienen hijo) miden 0 de alto y la barra no se ve.
            child: Row(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                for (var i = 0; i < visibles.length; i++) ...[
                  if (i > 0) const SizedBox(width: 2),
                  Expanded(
                    flex: (visibles[i].$2 / total * 1000).round().clamp(1, 1000),
                    child: ColoredBox(color: visibles[i].$3),
                  ),
                ],
              ],
            ),
          ),
        ),
        const SizedBox(height: 10),
        for (final (nombre, valor, color) in partes)
          Padding(
            padding: const EdgeInsets.only(top: 4),
            child: Row(
              children: [
                Container(
                  width: 10,
                  height: 10,
                  decoration: BoxDecoration(color: color, borderRadius: BorderRadius.circular(2)),
                ),
                const SizedBox(width: 8),
                Expanded(child: Text(nombre, style: const TextStyle(color: NexoColors.textDark))),
                Text(
                  '${dinero(valor)}  ·  ${total > 0 ? (valor / total * 100).toStringAsFixed(0) : 0}%',
                  style: const TextStyle(fontWeight: FontWeight.w600, color: NexoColors.textDark),
                ),
              ],
            ),
          ),
      ],
    );
  }
}

/// Barras verticales de una sola serie (total por dia o por mes). Tocar una barra muestra su fecha y su monto.
class _GraficoBarras extends StatefulWidget {
  const _GraficoBarras({required this.serie, required this.porMes});

  final List<Map<String, dynamic>> serie;
  final bool porMes;

  @override
  State<_GraficoBarras> createState() => _GraficoBarrasState();
}

class _GraficoBarrasState extends State<_GraficoBarras> {
  int? _tocada;

  static const _anchoMaximoBarra = 32.0;
  static const _meses = ['ene', 'feb', 'mar', 'abr', 'may', 'jun', 'jul', 'ago', 'sep', 'oct', 'nov', 'dic'];

  String _etiqueta(Map<String, dynamic> punto) {
    final dia = DateTime.tryParse(punto['periodo']?.toString() ?? '');
    if (dia == null) return '';
    return widget.porMes ? '${_meses[dia.month - 1]} ${dia.year}' : '${dia.day} ${_meses[dia.month - 1]}';
  }

  @override
  Widget build(BuildContext context) {
    final serie = widget.serie;
    final maximo = serie.fold<double>(0, (m, punto) => (numero(punto['total']) ?? 0) > m ? numero(punto['total'])! : m);
    final indice = _tocada ?? serie.length - 1;
    final punto = serie[indice.clamp(0, serie.length - 1)];

    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        Text(
          _tocada == null ? 'Último: ${_etiqueta(punto)}' : _etiqueta(punto),
          style: const TextStyle(color: NexoColors.textMuted, fontSize: 12),
        ),
        Text(
          '${dinero(punto['total'])} · ${punto['facturas']} factura(s)',
          style: const TextStyle(fontWeight: FontWeight.w700, fontSize: 16, color: NexoColors.textDark),
        ),
        const SizedBox(height: 12),
        Semantics(
          label: 'Gráfico de ventas por ${widget.porMes ? 'mes' : 'día'}: ${serie.length} barras, la mayor de '
              '${dinero(maximo)}',
          child: SizedBox(
            height: 140,
            child: LayoutBuilder(
              builder: (context, restricciones) {
                final ancho = restricciones.maxWidth / serie.length;
                return GestureDetector(
                  behavior: HitTestBehavior.opaque,
                  onTapDown: (detalles) => setState(
                    () => _tocada = (detalles.localPosition.dx / ancho).floor().clamp(0, serie.length - 1),
                  ),
                  onHorizontalDragUpdate: (detalles) => setState(
                    () => _tocada = (detalles.localPosition.dx / ancho).floor().clamp(0, serie.length - 1),
                  ),
                  child: Row(
                    crossAxisAlignment: CrossAxisAlignment.end,
                    children: [
                      for (var i = 0; i < serie.length; i++)
                        Expanded(
                          // Con pocas barras cada una ocuparia todo el ancho: se limita y se centra en su columna.
                          child: Align(
                            alignment: Alignment.bottomCenter,
                            child: ConstrainedBox(
                              constraints: const BoxConstraints(maxWidth: _anchoMaximoBarra),
                              child: Padding(
                                padding: const EdgeInsets.symmetric(horizontal: 1),
                                child: AnimatedContainer(
                                  duration: const Duration(milliseconds: 250),
                                  height: maximo <= 0 ? 0 : 140 * ((numero(serie[i]['total']) ?? 0) / maximo),
                                  decoration: BoxDecoration(
                                    color:
                                        _tocada == null || _tocada == i ? NexoColors.primary : const Color(0xFF7FA8DE),
                                    borderRadius: const BorderRadius.vertical(top: Radius.circular(4)),
                                  ),
                                ),
                              ),
                            ),
                          ),
                        ),
                    ],
                  ),
                );
              },
            ),
          ),
        ),
        Container(height: 1, color: NexoColors.border),
        const SizedBox(height: 4),
        Row(
          children: [
            Text(_etiqueta(serie.first), style: const TextStyle(color: NexoColors.textMuted, fontSize: 11)),
            const Spacer(),
            if (serie.length > 1)
              Text(_etiqueta(serie.last), style: const TextStyle(color: NexoColors.textMuted, fontSize: 11)),
          ],
        ),
      ],
    );
  }
}

/// Lista corta ordenada (top clientes o productos) con monto y facturas.
class _Ranking extends StatelessWidget {
  const _Ranking({required this.filas, required this.campo});

  final List<Map<String, dynamic>> filas;
  final String campo;

  @override
  Widget build(BuildContext context) {
    return ShadCard(
      padding: EdgeInsets.zero,
      child: Column(
        children: [
          for (var i = 0; i < filas.length; i++) ...[
            if (i > 0) const ShadSeparator.horizontal(margin: EdgeInsets.symmetric(horizontal: 16)),
            FilaLista(
              leading: AvatarInicial('${i + 1}', tamano: 28),
              title: Text(filas[i][campo]?.toString() ?? '', style: const TextStyle(fontWeight: FontWeight.w500)),
              subtitle: Text('${filas[i]['facturas']} factura(s)'),
              trailing: Text(dinero(filas[i]['total']), style: const TextStyle(fontWeight: FontWeight.w600)),
            ),
          ],
        ],
      ),
    );
  }
}

/// Calendario para elegir el periodo del reporte: dos toques (inicio y fin) y Aplicar.
class _DialogoPeriodo extends StatefulWidget {
  const _DialogoPeriodo({required this.inicial, required this.desde, required this.hasta});

  final DateTimeRange inicial;
  final DateTime desde;
  final DateTime hasta;

  @override
  State<_DialogoPeriodo> createState() => _DialogoPeriodoState();
}

class _DialogoPeriodoState extends State<_DialogoPeriodo> {
  late ShadDateTimeRange _rango = ShadDateTimeRange(start: widget.inicial.start, end: widget.inicial.end);

  bool get _completo => _rango.start != null && _rango.end != null;

  @override
  Widget build(BuildContext context) {
    return ShadDialog(
      title: const Text('Periodo del reporte'),
      description: const Text('Máximo un año.'),
      actions: [
        ShadButton.outline(onPressed: () => Navigator.pop(context), child: const Text('Cancelar')),
        ShadButton(
          onPressed:
              _completo ? () => Navigator.pop(context, DateTimeRange(start: _rango.start!, end: _rango.end!)) : null,
          child: const Text('Aplicar'),
        ),
      ],
      child: Padding(
        padding: const EdgeInsets.only(top: 12),
        child: Center(
          child: ShadCalendar.range(
            selected: _rango,
            initialMonth: widget.inicial.end,
            fromMonth: widget.desde,
            toMonth: widget.hasta,
            selectableDayPredicate: (dia) => !dia.isAfter(widget.hasta),
            onChanged: (rango) => setState(() => _rango = rango ?? const ShadDateTimeRange()),
          ),
        ),
      ),
    );
  }
}
