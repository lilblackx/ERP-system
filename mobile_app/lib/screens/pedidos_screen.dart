import 'dart:async';

import 'package:material_ui/material_ui.dart';
import 'package:shadcn_ui/shadcn_ui.dart';
import 'package:provider/provider.dart';

import '../services/api_client.dart';
import '../services/cambios_pedidos.dart';
import '../services/session.dart';
import '../theme.dart';
import '../widgets/comunes.dart';
import 'pedido_detalle_screen.dart';
import 'pedidos/tarjetas_pedidos.dart';

class PedidosScreen extends StatefulWidget {
  const PedidosScreen({super.key, this.onRepetir, this.onEnviarPendientes});

  /// Abrir un pedido nuevo con las lineas de este.
  final void Function(Map<String, dynamic> pedido)? onRepetir;
  final VoidCallback? onEnviarPendientes;

  @override
  State<PedidosScreen> createState() => PedidosScreenState();
}

class PedidosScreenState extends State<PedidosScreen> {
  static const _estados = [
    ('', 'Todos'),
    ('ENVIADO', 'Enviados'),
    ('APROBADO', 'Aprobados'),
    ('FACTURADO', 'Facturados'),
    ('RECHAZADO', 'Rechazados'),
    ('VENCIDO', 'Vencidos'),
    ('ANULADO', 'Anulados'),
  ];

  final _listaKey = GlobalKey<ListaPaginadaState>();
  String _estado = '';
  Map<String, dynamic>? _resumen;
  List<String> _cambios = const [];

  @override
  void initState() {
    super.initState();
    _cargarResumen();
  }

  Future<void> recargar() async {
    unawaited(_cargarResumen());
    await _listaKey.currentState?.recargar();
  }

  Future<void> _cargarResumen() async {
    try {
      final data = await context.read<Session>().api.resumen();
      if (mounted && data['ventas_mes'] != null) setState(() => _resumen = data);
    } on ApiException {
      // es un extra: sin el, la lista funciona igual
    }
  }

  Future<Map<String, dynamic>> _cargar(int pagina) async {
    final session = context.read<Session>();
    final data = await session.api.pedidos(estado: _estado.isEmpty ? null : _estado, pagina: pagina);
    if (pagina == 1 && _estado.isEmpty) unawaited(_revisarCambios(session, data));
    return data;
  }

  Future<void> _revisarCambios(Session session, Map<String, dynamic> data) async {
    final pedidos = (data['items'] as List<dynamic>? ?? const []).cast<Map<String, dynamic>>();
    final cambios = await cambiosDeEstado(session.almacen, '${session.user?['id']}', pedidos);
    if (mounted && cambios.isNotEmpty) setState(() => _cambios = [..._cambios, ...cambios]);
  }

  @override
  Widget build(BuildContext context) {
    final cola = context.read<Session>().pendientes;
    return Column(
      children: [
        if (_resumen != null) TarjetaResumen(resumen: _resumen!),
        ListenableBuilder(
          listenable: cola,
          builder: (context, _) => cola.items.isEmpty
              ? const SizedBox.shrink()
              : TarjetaPendientes(cola: cola, onEnviar: widget.onEnviarPendientes ?? () => cola.enviar()),
        ),
        if (_cambios.isNotEmpty)
          AvisoCambios(cambios: _cambios, onEntendido: () => setState(() => _cambios = const [])),
        SizedBox(
          height: 56,
          child: ListView.separated(
            scrollDirection: Axis.horizontal,
            padding: const EdgeInsets.fromLTRB(12, 8, 12, 4),
            itemCount: _estados.length,
            separatorBuilder: (_, __) => const SizedBox(width: 8),
            itemBuilder: (_, index) {
              final (valor, etiqueta) = _estados[index];
              return OpcionFiltro(
                etiqueta: etiqueta,
                elegida: _estado == valor,
                onTap: () => setState(() => _estado = valor),
              );
            },
          ),
        ),
        Expanded(
          child: ListaPaginada(
            key: _listaKey,
            filtro: _estado,
            vacio: 'No hay pedidos',
            iconoVacio: LucideIcons.receiptText,
            cargar: _cargar,
            itemBuilder: (context, pedido) => TarjetaLista(
              icono: const IconoTarjeta(LucideIcons.receiptText),
              titulo: pedido['cliente']?['nombre']?.toString() ?? '',
              subtitulo: Text('${pedido['numero'] ?? ''} · ${fecha(pedido['fecha_creacion'])}'),
              trailing: Column(
                mainAxisSize: MainAxisSize.min,
                crossAxisAlignment: CrossAxisAlignment.end,
                children: [
                  Text(
                    dinero(pedido['total']),
                    style: const TextStyle(fontWeight: FontWeight.w700, color: NexoColors.textDark),
                  ),
                  const SizedBox(height: 4),
                  EstadoChip(pedido['estado']?.toString()),
                ],
              ),
              onTap: () async {
                final repetir = await Navigator.of(context).push<Map<String, dynamic>>(
                  MaterialPageRoute(builder: (_) => PedidoDetalleScreen(idPedido: pedido['id'] as int)),
                );
                if (repetir != null) widget.onRepetir?.call(repetir);
                unawaited(recargar());
              },
            ),
          ),
        ),
      ],
    );
  }
}
