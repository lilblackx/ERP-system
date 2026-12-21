import 'package:material_ui/material_ui.dart';
import 'package:provider/provider.dart';

import '../services/session.dart';
import '../theme.dart';
import '../widgets/comunes.dart';
import 'pedido_detalle_screen.dart';

class PedidosScreen extends StatefulWidget {
  const PedidosScreen({super.key});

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

  Future<void> recargar() async => _listaKey.currentState?.recargar();

  @override
  Widget build(BuildContext context) {
    final api = context.read<Session>().api;
    return Column(
      children: [
        SizedBox(
          height: 52,
          child: ListView.separated(
            scrollDirection: Axis.horizontal,
            padding: const EdgeInsets.fromLTRB(12, 10, 12, 6),
            itemCount: _estados.length,
            separatorBuilder: (_, __) => const SizedBox(width: 8),
            itemBuilder: (_, index) {
              final (valor, etiqueta) = _estados[index];
              return ChoiceChip(
                label: Text(etiqueta),
                selected: _estado == valor,
                onSelected: (_) => setState(() => _estado = valor),
              );
            },
          ),
        ),
        Expanded(
          child: ListaPaginada(
            key: _listaKey,
            filtro: _estado,
            vacio: 'No hay pedidos',
            iconoVacio: Icons.receipt_long_outlined,
            cargar: (pagina) => api.pedidos(estado: _estado.isEmpty ? null : _estado, pagina: pagina),
            itemBuilder: (context, pedido) => TarjetaLista(
              icono: const IconoTarjeta(Icons.receipt_long_outlined),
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
                await Navigator.of(context).push(
                  MaterialPageRoute(builder: (_) => PedidoDetalleScreen(idPedido: pedido['id'] as int)),
                );
                recargar();
              },
            ),
          ),
        ),
      ],
    );
  }
}
