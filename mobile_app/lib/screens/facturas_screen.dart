import 'package:flutter/material.dart';
import 'package:provider/provider.dart';

import '../services/session.dart';
import 'factura_detalle_screen.dart';

class FacturasScreen extends StatefulWidget {
  const FacturasScreen({super.key});

  @override
  State<FacturasScreen> createState() => _FacturasScreenState();
}

class _FacturasScreenState extends State<FacturasScreen> {
  final _buscarController = TextEditingController();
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

  @override
  void dispose() {
    _buscarController.dispose();
    super.dispose();
  }

  Future<void> _cargar({int pagina = 1}) async {
    setState(() {
      _cargando = true;
      _error = null;
      _pagina = pagina;
    });
    try {
      final data = await context.read<Session>().api.facturas(
            buscar: _buscarController.text.trim(),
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
          child: TextField(
            controller: _buscarController,
            textInputAction: TextInputAction.search,
            onSubmitted: (_) => _cargar(),
            decoration: InputDecoration(
              hintText: 'Buscar factura, cliente o vendedor...',
              prefixIcon: const Icon(Icons.search),
              suffixIcon: IconButton(
                icon: const Icon(Icons.clear),
                onPressed: () {
                  _buscarController.clear();
                  _cargar();
                },
              ),
              border: const OutlineInputBorder(),
            ),
          ),
        ),
        Expanded(
          child: _cargando
              ? const Center(child: CircularProgressIndicator())
              : _error != null
                  ? Center(child: Text(_error!))
                  : _items.isEmpty
                      ? const Center(child: Text('No hay facturas'))
                      : ListView.separated(
                          itemCount: _items.length,
                          separatorBuilder: (_, __) => const Divider(height: 1),
                          itemBuilder: (_, index) {
                            final factura = _items[index] as Map<String, dynamic>;
                            return ListTile(
                              leading: const Icon(Icons.receipt_outlined),
                              title: Text(factura['numero']?.toString() ?? ''),
                              subtitle: Text('${factura['cliente'] ?? ''} · ${factura['vendedor'] ?? ''}'),
                              trailing: Column(
                                mainAxisAlignment: MainAxisAlignment.center,
                                crossAxisAlignment: CrossAxisAlignment.end,
                                children: [
                                  Text('\$${factura['total'] ?? '0.00'}'),
                                  Text(factura['estado']?.toString() ?? '', style: Theme.of(context).textTheme.bodySmall),
                                ],
                              ),
                              onTap: () async {
                                await Navigator.of(context).push(
                                  MaterialPageRoute(
                                    builder: (_) => FacturaDetalleScreen(idFactura: factura['id'] as int),
                                  ),
                                );
                                _cargar(pagina: _pagina);
                              },
                            );
                          },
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
