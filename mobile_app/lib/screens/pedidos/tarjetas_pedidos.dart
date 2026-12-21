import 'package:material_ui/material_ui.dart';

import '../../services/cola_pedidos.dart';
import '../../theme.dart';
import '../../widgets/comunes.dart';

/// Como va el mes: lo facturado, la comision y lo que los clientes tienen vencido.
class TarjetaResumen extends StatelessWidget {
  const TarjetaResumen({super.key, required this.resumen});

  /// Respuesta de `GET /api/movil/resumen`.
  final Map<String, dynamic> resumen;

  @override
  Widget build(BuildContext context) {
    final vencidas = (resumen['vencidas_cantidad'] as num?)?.toInt() ?? 0;
    Widget dato(String etiqueta, Object? monto, [Color color = NexoColors.textDark]) => Expanded(
          child: Column(
            children: [
              Text(
                etiqueta,
                textAlign: TextAlign.center,
                style: const TextStyle(color: NexoColors.textMuted, fontSize: 12),
              ),
              const SizedBox(height: 2),
              FittedBox(
                child: Text(
                  dinero(monto),
                  style: TextStyle(fontWeight: FontWeight.w700, fontSize: 16, color: color),
                ),
              ),
            ],
          ),
        );
    return Card(
      margin: const EdgeInsets.fromLTRB(12, 10, 12, 0),
      child: Padding(
        padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 10),
        child: Row(
          children: [
            dato('Ventas del mes', resumen['ventas_mes']),
            dato('Comisión del mes', resumen['comision_mes'], NexoColors.success),
            dato(
              vencidas == 0 ? 'Vencido por cobrar' : 'Vencido ($vencidas)',
              resumen['vencidas_total'],
              vencidas == 0 ? NexoColors.textDark : NexoColors.danger,
            ),
          ],
        ),
      ),
    );
  }
}

/// Aviso de pedidos que cambiaron de estado desde la ultima vez que se vio la lista.
class AvisoCambios extends StatelessWidget {
  const AvisoCambios({super.key, required this.cambios, required this.onEntendido});

  final List<String> cambios;
  final VoidCallback onEntendido;

  @override
  Widget build(BuildContext context) {
    return Card(
      margin: const EdgeInsets.fromLTRB(12, 10, 12, 0),
      color: NexoColors.infoBg,
      child: Padding(
        padding: const EdgeInsets.fromLTRB(12, 8, 8, 4),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            const Text('Novedades en sus pedidos', style: TextStyle(fontWeight: FontWeight.w700)),
            for (final cambio in cambios.take(4)) Text(cambio),
            if (cambios.length > 4) Text('y ${cambios.length - 4} más'),
            Align(
              alignment: Alignment.centerRight,
              child: TextButton(onPressed: onEntendido, child: const Text('Entendido')),
            ),
          ],
        ),
      ),
    );
  }
}

/// Pedidos tomados sin senal que todavia no llegan al servidor.
class TarjetaPendientes extends StatelessWidget {
  const TarjetaPendientes({super.key, required this.cola, required this.onEnviar});

  final ColaPedidos cola;
  final VoidCallback onEnviar;

  Future<void> _quitar(BuildContext context, PedidoPendiente pedido) async {
    final quitar = await showDialog<bool>(
      context: context,
      builder: (context) => AlertDialog(
        title: const Text('¿Quitar este pedido?'),
        content: Text(
          pedido.yaLlego
              ? 'El servidor ya tiene una versión de este pedido: revísela en la lista.'
              : 'No se ha enviado: si lo quita, se pierde.',
        ),
        actions: [
          TextButton(onPressed: () => Navigator.pop(context, false), child: const Text('Cancelar')),
          TextButton(
            style: TextButton.styleFrom(foregroundColor: NexoColors.danger),
            onPressed: () => Navigator.pop(context, true),
            child: const Text('Quitar'),
          ),
        ],
      ),
    );
    if (quitar == true) await cola.quitar(pedido.id);
  }

  @override
  Widget build(BuildContext context) {
    return Card(
      margin: const EdgeInsets.fromLTRB(12, 10, 12, 0),
      color: NexoColors.warningBg,
      child: ConstrainedBox(
        constraints: const BoxConstraints(maxHeight: 220),
        child: ListView(
          shrinkWrap: true,
          padding: const EdgeInsets.fromLTRB(12, 4, 4, 8),
          children: [
            Row(
              children: [
                Expanded(
                  child: Text(
                    'Sin enviar (${cola.items.length})',
                    style: const TextStyle(fontWeight: FontWeight.w700),
                  ),
                ),
                TextButton(
                  onPressed: cola.enviando ? null : onEnviar,
                  child: Text(cola.enviando ? 'Enviando...' : 'Enviar ahora'),
                ),
              ],
            ),
            for (final pedido in cola.items)
              Row(
                children: [
                  Expanded(
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        Text('${pedido.cliente} · ${dinero(pedido.total)}'),
                        if (pedido.problema != null)
                          Text(pedido.problema!, style: const TextStyle(color: NexoColors.danger, fontSize: 12)),
                      ],
                    ),
                  ),
                  IconButton(
                    tooltip: 'Quitar de pendientes',
                    icon: const Icon(Icons.delete_outline),
                    onPressed: () => _quitar(context, pedido),
                  ),
                ],
              ),
          ],
        ),
      ),
    );
  }
}
