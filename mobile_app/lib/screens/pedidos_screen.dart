import 'package:flutter/material.dart';
import 'package:provider/provider.dart';

import '../services/session.dart';
import 'pedido_detalle_screen.dart';

class PedidosScreen extends StatefulWidget {
  const PedidosScreen({super.key, required this.onNuevoPedido});

  final VoidCallback onNuevoPedido;

  @override
  State<PedidosScreen> createState() => _PedidosScreenState();
}

class _PedidosScreenState extends State<PedidosScreen> {
  String _estado = '';
  List<dynamic> _items = [];
  bool _cargando = false;
  String? _error;
  int _pagina = 1;
  int _totalPaginas = 1;

  @override
  void initState() {
    super.initState();
    _cargar();
  }

  Future<void> _cargar({int pagina = 1}) async {
    setState(() {
      _cargando = true;
      _error = null;
      _pagina = pagina;
    });
    try {
      final data = await context.read<Session>().api.pedidos(
            estado: _estado.isEmpty ? null : _estado,
            pagina: pagina,
          );
      setState(() {
        _items = data['items'] as List<dynamic>? ?? [];
        _totalPaginas = (data['total_paginas'] as num?)?.toInt() ?? 1;
      });
    } catch (error) {
      setState(() => _error = error.toString());
    } finally {
      if (mounted) setState(() => _cargando = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    return Column(
      children: [
        Padding(
          padding: const EdgeInsets.all(12),
          child: DropdownButtonFormField<String>(
            value: _estado,
            decoration: const InputDecoration(
              labelText: 'Estado del pedido',
              border: OutlineInputBorder(),
            ),
            items: const [
              DropdownMenuItem(value: '', child: Text('Todos')),
              DropdownMenuItem(value: 'ENVIADO', child: Text('Enviado')),
              DropdownMenuItem(value: 'APROBADO', child: Text('Aprobado')),
              DropdownMenuItem(value: 'RECHAZADO', child: Text('Rechazado')),
              DropdownMenuItem(value: 'FACTURADO', child: Text('Facturado')),
              DropdownMenuItem(value: 'ANULADO', child: Text('Anulado')),
              DropdownMenuItem(value: 'VENCIDO', child: Text('Vencido')),
            ],
            onChanged: (value) {
              setState(() => _estado = value ?? '');
              _cargar();
            },
          ),
        ),
        Expanded(
          child: RefreshIndicator(
            onRefresh: () => _cargar(pagina: _pagina),
            child: _cargando
                ? const Center(child: CircularProgressIndicator())
                : _error != null
                    ? ListView(children: [const SizedBox(height: 80), Center(child: Text(_error!))])
                    : _items.isEmpty
                        ? ListView(children: const [
                            SizedBox(height: 80),
                            Center(child: Text('No hay pedidos')),
                          ])
                        : ListView.separated(
                            itemCount: _items.length,
                            separatorBuilder: (_, __) => const Divider(height: 1),
                            itemBuilder: (_, index) {
                              final pedido = _items[index] as Map<String, dynamic>;
                              return ListTile(
                                leading: const Icon(Icons.receipt_long_outlined),
                                title: Text(pedido['numero']?.toString() ?? ''),
                                subtitle: Text('${pedido['cliente']?['nombre'] ?? ''} · ${pedido['estado'] ?? ''}'),
                                trailing: Text('\$${pedido['total'] ?? '0.00'}'),
                                onTap: () async {
                                  await Navigator.of(context).push(
                                    MaterialPageRoute(
                                      builder: (_) => PedidoDetalleScreen(idPedido: pedido['id'] as int),
                                    ),
                                  );
                                  _cargar(pagina: _pagina);
                                },
                              );
                            },
                          ),
          ),
        ),
        if (_totalPaginas > 1)
          Padding(
            padding: const EdgeInsets.all(8),
            child: Row(
              mainAxisAlignment: MainAxisAlignment.center,
              children: [
                IconButton(
                  onPressed: _pagina > 1 ? () => _cargar(pagina: _pagina - 1) : null,
                  icon: const Icon(Icons.chevron_left),
                ),
                Text('Página $_pagina de $_totalPaginas'),
                IconButton(
                  onPressed: _pagina < _totalPaginas ? () => _cargar(pagina: _pagina + 1) : null,
                  icon: const Icon(Icons.chevron_right),
                ),
              ],
            ),
          ),
      ],
    );
  }
}
