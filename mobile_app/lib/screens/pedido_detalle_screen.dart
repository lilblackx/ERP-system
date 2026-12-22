import 'package:material_ui/material_ui.dart';
import 'package:shadcn_ui/shadcn_ui.dart';
import 'package:provider/provider.dart';

import '../services/session.dart';
import '../theme.dart';
import '../widgets/comunes.dart';

class PedidoDetalleScreen extends StatefulWidget {
  const PedidoDetalleScreen({super.key, required this.idPedido});

  final int idPedido;

  @override
  State<PedidoDetalleScreen> createState() => _PedidoDetalleScreenState();
}

class _PedidoDetalleScreenState extends State<PedidoDetalleScreen> {
  Map<String, dynamic>? _pedido;
  String? _error;
  bool _procesando = false;

  @override
  void initState() {
    super.initState();
    _cargar();
  }

  Future<void> _cargar() async {
    try {
      final data = await context.read<Session>().api.pedido(widget.idPedido);
      if (!mounted) return;
      setState(() {
        _pedido = data;
        _error = null;
      });
    } catch (error) {
      if (mounted) setState(() => _error = error.toString());
    }
  }

  Future<void> _anular() async {
    // null = el vendedor cancelo; si no, el motivo escrito (puede ser vacio).
    final motivo = await showShadDialog<String>(context: context, builder: (_) => const _DialogoAnular());
    if (motivo == null || !mounted) return;

    setState(() => _procesando = true);
    try {
      await context.read<Session>().api.anularPedido(widget.idPedido, motivo.isEmpty ? null : motivo);
      await _cargar();
      if (mounted) {
        avisar(context, 'Pedido anulado');
      }
    } catch (error) {
      if (mounted) {
        avisar(context, error.toString(), error: true);
      }
    } finally {
      if (mounted) setState(() => _procesando = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final pedido = _pedido;
    final puedeAnular = pedido != null && ['ENVIADO', 'VENCIDO'].contains(pedido['estado']);
    final lineas = (pedido?['lineas'] as List<dynamic>? ?? []).cast<Map<String, dynamic>>();

    Widget cuerpo;
    if (_error != null) {
      cuerpo = MensajeLista(icono: LucideIcons.cloudOff, texto: _error!, error: true, onReintentar: _cargar);
    } else if (pedido == null) {
      cuerpo = const Center(child: CircularProgressIndicator());
    } else {
      cuerpo = RefreshIndicator(
        onRefresh: _cargar,
        child: ListView(
          physics: const AlwaysScrollableScrollPhysics(),
          padding: const EdgeInsets.fromLTRB(12, 12, 12, 24),
          children: [
            ShadCard(
              padding: EdgeInsets.zero,
              child: Padding(
                padding: const EdgeInsets.all(16),
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.stretch,
                  children: [
                    Row(
                      children: [
                        Expanded(
                          child: Text(
                            pedido['cliente']?['nombre']?.toString() ?? '',
                            style: ShadTheme.of(context).textTheme.large,
                          ),
                        ),
                        EstadoChip(pedido['estado']?.toString()),
                      ],
                    ),
                    const SizedBox(height: 8),
                    FilaDato.texto('Fecha', fecha(pedido['fecha_creacion'])),
                    FilaDato.texto('Vendedor', pedido['vendedor']?['nombre'] ?? '-'),
                    FilaDato.texto('Condición de pago', _capitalizar(pedido['condicion_pago'])),
                    if (pedido['observaciones'] != null) FilaDato.texto('Observaciones', pedido['observaciones']),
                    if (pedido['motivo'] != null) FilaDato.texto('Motivo', pedido['motivo']),
                    const ShadSeparator.horizontal(margin: EdgeInsets.symmetric(vertical: 6)),
                    FilaDato.texto('Total', dinero(pedido['total']), destacado: true),
                  ],
                ),
              ),
            ),
            const SizedBox(height: 10),
            ShadButton.outline(
              // La pantalla se cierra devolviendo el pedido: quien la abrio empieza uno nuevo con sus lineas.
              onPressed: () => Navigator.of(context).pop(pedido),
              leading: const Icon(LucideIcons.rotateCcw, size: 18),
              child: const Text('Repetir pedido'),
            ),
            TituloSeccion('Productos (${lineas.length})'),
            ShadCard(
              padding: EdgeInsets.zero,
              child: Column(
                children: [
                  for (var i = 0; i < lineas.length; i++) ...[
                    if (i > 0) const ShadSeparator.horizontal(margin: EdgeInsets.symmetric(horizontal: 16)),
                    FilaLista(
                      title: Text(
                        lineas[i]['nombre']?.toString() ?? '',
                        style: const TextStyle(fontWeight: FontWeight.w500),
                      ),
                      subtitle: Text(
                        '${cantidad(lineas[i]['cantidad'])} ${lineas[i]['tipo_venta'] ?? 'unidad'}'
                        '${lineas[i]['precio_unitario'] != null ? ' × ${dinero(lineas[i]['precio_unitario'])}' : ''}',
                      ),
                      trailing: Text(
                        dinero(lineas[i]['subtotal']),
                        style: const TextStyle(fontWeight: FontWeight.w600, color: NexoColors.textDark),
                      ),
                    ),
                  ],
                ],
              ),
            ),
          ],
        ),
      );
    }

    return Scaffold(
      appBar: AppBar(title: Text(pedido?['numero'] != null ? 'Pedido ${pedido!['numero']}' : 'Pedido')),
      body: cuerpo,
      bottomNavigationBar: puedeAnular
          ? SafeArea(
              child: Padding(
                padding: const EdgeInsets.fromLTRB(12, 8, 12, 12),
                child: ShadButton.destructive(
                  onPressed: _procesando ? null : _anular,
                  leading: const Icon(LucideIcons.circleX, size: 18),
                  child: Text(_procesando ? 'Procesando...' : 'Anular pedido'),
                ),
              ),
            )
          : null,
    );
  }
}

/// Pide confirmacion y el motivo opcional. Es un widget propio para que el controlador se libere junto con el
/// dialogo: liberarlo desde la pantalla, justo despues de cerrarlo, lo deja en uso durante la animacion de salida.
class _DialogoAnular extends StatefulWidget {
  const _DialogoAnular();

  @override
  State<_DialogoAnular> createState() => _DialogoAnularState();
}

class _DialogoAnularState extends State<_DialogoAnular> {
  final _motivo = TextEditingController();

  @override
  void dispose() {
    _motivo.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    return ShadDialog(
      title: const Text('Anular pedido'),
      description: const Text('El pedido se anula y su stock reservado vuelve a estar disponible.'),
      actions: [
        ShadButton.outline(onPressed: () => Navigator.pop(context), child: const Text('Cancelar')),
        ShadButton.destructive(
          onPressed: () => Navigator.pop(context, _motivo.text.trim()),
          child: const Text('Anular'),
        ),
      ],
      child: Padding(
        padding: const EdgeInsets.only(top: 12),
        child: ShadInputFormField(
          id: 'motivo',
          controller: _motivo,
          maxLength: 255,
          label: const Text('Motivo (opcional)'),
        ),
      ),
    );
  }
}

String _capitalizar(Object? valor) {
  final texto = valor?.toString() ?? '';
  if (texto.isEmpty) return '-';
  return texto[0].toUpperCase() + texto.substring(1).toLowerCase();
}
