import 'package:flutter/material.dart';
import 'package:provider/provider.dart';

import '../services/session.dart';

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
      setState(() {
        _pedido = data;
        _error = null;
      });
    } catch (error) {
      setState(() => _error = error.toString());
    }
  }

  Future<void> _anular() async {
    final motivoController = TextEditingController();
    final confirmar = await showDialog<bool>(
      context: context,
      builder: (context) => AlertDialog(
        title: const Text('Anular pedido'),
        content: TextField(
          controller: motivoController,
          maxLength: 255,
          decoration: const InputDecoration(labelText: 'Motivo (opcional)'),
        ),
        actions: [
          TextButton(onPressed: () => Navigator.pop(context, false), child: const Text('Cancelar')),
          FilledButton(onPressed: () => Navigator.pop(context, true), child: const Text('Anular')),
        ],
      ),
    );
    if (confirmar != true) return;

    setState(() => _procesando = true);
    try {
      await context.read<Session>().api.anularPedido(
            widget.idPedido,
            motivoController.text.trim().isEmpty ? null : motivoController.text.trim(),
          );
      await _cargar();
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(const SnackBar(content: Text('Pedido anulado')));
      }
    } catch (error) {
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(error.toString())));
      }
    } finally {
      if (mounted) setState(() => _procesando = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final pedido = _pedido;
    final puedeAnular = pedido != null && ['ENVIADO', 'VENCIDO'].contains(pedido['estado']);
    return Scaffold(
      appBar: AppBar(title: Text('Pedido ${pedido?['numero'] ?? ''}')),
      body: _error != null
          ? Center(child: Text(_error!))
          : pedido == null
              ? const Center(child: CircularProgressIndicator())
              : ListView(
                  padding: const EdgeInsets.all(16),
                  children: [
                    Card(
                      child: Padding(
                        padding: const EdgeInsets.all(16),
                        child: Column(
                          crossAxisAlignment: CrossAxisAlignment.start,
                          children: [
                            Text(pedido['cliente']?['nombre']?.toString() ?? '', style: Theme.of(context).textTheme.titleMedium),
                            const SizedBox(height: 8),
                            Text('Vendedor: ${pedido['vendedor']?['nombre'] ?? '-'}'),
                            Text('Estado: ${pedido['estado'] ?? '-'}'),
                            Text('Condición: ${pedido['condicion_pago'] ?? '-'}'),
                            Text('Fecha: ${pedido['fecha_creacion'] ?? '-'}'),
                            if (pedido['motivo'] != null) Text('Motivo: ${pedido['motivo']}'),
                            const Divider(),
                            Text('Total: \$${pedido['total'] ?? '0.00'}', style: Theme.of(context).textTheme.titleLarge),
                          ],
                        ),
                      ),
                    ),
                    const SizedBox(height: 12),
                    Text('Productos', style: Theme.of(context).textTheme.titleMedium),
                    const SizedBox(height: 8),
                    ...(pedido['lineas'] as List<dynamic>? ?? []).map((linea) {
                      final item = linea as Map<String, dynamic>;
                      return Card(
                        child: ListTile(
                          title: Text(item['nombre']?.toString() ?? ''),
                          subtitle: Text('${item['cantidad']} ${item['tipo_venta'] ?? 'unidad'}'),
                          trailing: Text('\$${item['subtotal'] ?? '0.00'}'),
                        ),
                      );
                    }),
                    if (puedeAnular) ...[
                      const SizedBox(height: 20),
                      FilledButton.icon(
                        style: FilledButton.styleFrom(backgroundColor: Theme.of(context).colorScheme.error),
                        onPressed: _procesando ? null : _anular,
                        icon: const Icon(Icons.cancel_outlined),
                        label: Text(_procesando ? 'Procesando...' : 'Anular pedido'),
                      ),
                    ],
                  ],
                ),
    );
  }
}
