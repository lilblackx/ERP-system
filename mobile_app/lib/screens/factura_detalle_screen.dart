import 'package:flutter/material.dart';
import 'package:provider/provider.dart';

import '../services/session.dart';

class FacturaDetalleScreen extends StatefulWidget {
  const FacturaDetalleScreen({super.key, required this.idFactura});

  final int idFactura;

  @override
  State<FacturaDetalleScreen> createState() => _FacturaDetalleScreenState();
}

class _FacturaDetalleScreenState extends State<FacturaDetalleScreen> {
  Map<String, dynamic>? _factura;
  String? _error;

  @override
  void initState() {
    super.initState();
    _cargar();
  }

  Future<void> _cargar() async {
    try {
      final data = await context.read<Session>().api.factura(widget.idFactura);
      setState(() {
        _factura = data;
        _error = null;
      });
    } catch (error) {
      setState(() => _error = error.toString());
    }
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(title: Text('Factura ${_factura?['numero'] ?? ''}')),
      body: _error != null
          ? Center(child: Text(_error!))
          : _factura == null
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
                            Text(_factura!['cliente']?.toString() ?? '', style: Theme.of(context).textTheme.titleMedium),
                            const SizedBox(height: 8),
                            Text('Vendedor: ${_factura!['vendedor'] ?? '-'}'),
                            Text('Fecha: ${_factura!['fecha_emision'] ?? '-'}'),
                            Text('Condición: ${_factura!['condicion_pago'] ?? '-'}'),
                            Text('Estado: ${_factura!['estado'] ?? '-'}'),
                            const Divider(),
                            Text('Total: \$${_factura!['total'] ?? '0.00'}', style: Theme.of(context).textTheme.titleLarge),
                          ],
                        ),
                      ),
                    ),
                    const SizedBox(height: 12),
                    Text('Productos', style: Theme.of(context).textTheme.titleMedium),
                    const SizedBox(height: 8),
                    ...(_factura!['detalles'] as List<dynamic>? ?? []).map((linea) {
                      final item = linea as Map<String, dynamic>;
                      return Card(
                        child: ListTile(
                          title: Text(item['nombre']?.toString() ?? ''),
                          subtitle: Text('${item['cantidad']} ${item['tipo_venta'] ?? 'unidad'}'),
                          trailing: Text('\$${item['precio_unitario'] ?? '0.00'}'),
                        ),
                      );
                    }),
                    if ((_factura!['pagos'] as List<dynamic>? ?? []).isNotEmpty) ...[
                      const SizedBox(height: 12),
                      Text('Pagos', style: Theme.of(context).textTheme.titleMedium),
                      ...(_factura!['pagos'] as List<dynamic>).map((pago) {
                        final item = pago as Map<String, dynamic>;
                        return ListTile(
                          dense: true,
                          leading: const Icon(Icons.payments_outlined),
                          title: Text(item['metodo']?.toString() ?? ''),
                          subtitle: Text(item['referencia']?.toString() ?? ''),
                          trailing: Text('\$${item['monto'] ?? '0.00'}'),
                        );
                      }),
                    ],
                  ],
                ),
    );
  }
}
