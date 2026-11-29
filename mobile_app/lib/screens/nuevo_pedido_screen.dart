import 'package:flutter/material.dart';
import 'package:provider/provider.dart';
import 'package:uuid/uuid.dart';

import '../services/session.dart';

class NuevoPedidoScreen extends StatefulWidget {
  const NuevoPedidoScreen({super.key});

  @override
  State<NuevoPedidoScreen> createState() => _NuevoPedidoScreenState();
}

class _ItemPedido {
  _ItemPedido(this.producto);

  final Map<String, dynamic> producto;
  final TextEditingController cantidad = TextEditingController(text: '1');
  final TextEditingController precio = TextEditingController();
  String tipoVenta = 'unidad';

  double get total {
    final c = double.tryParse(cantidad.text.replaceAll(',', '.')) ?? 0;
    final p = double.tryParse(precio.text.replaceAll(',', '.')) ?? 0;
    return c * p;
  }

  void dispose() {
    cantidad.dispose();
    precio.dispose();
  }
}

class _NuevoPedidoScreenState extends State<NuevoPedidoScreen> {
  final _idClienteLocal = const Uuid().v4();
  final _buscarClienteController = TextEditingController();
  final _buscarProductoController = TextEditingController();
  final _observacionesController = TextEditingController();

  List<Map<String, dynamic>> _clientes = [];
  List<dynamic> _productos = [];
  Map<String, dynamic>? _cliente;
  String _condicionPago = 'contado';
  final List<_ItemPedido> _items = [];
  bool _cargandoCatalogos = false;
  bool _enviando = false;
  String? _error;

  @override
  void initState() {
    super.initState();
    _cargarClientes();
    _cargarProductos();
  }

  @override
  void dispose() {
    _buscarClienteController.dispose();
    _buscarProductoController.dispose();
    _observacionesController.dispose();
    for (final item in _items) {
      item.dispose();
    }
    super.dispose();
  }

  Future<void> _cargarClientes() async {
    setState(() {
      _cargandoCatalogos = true;
      _cliente = null;
    });
    try {
      final data = await context.read<Session>().api.clientes(
            buscar: _buscarClienteController.text.trim(),
          );
      setState(() => _clientes = (data['items'] as List<dynamic>? ?? []).cast<Map<String, dynamic>>());
    } catch (error) {
      setState(() => _error = error.toString());
    } finally {
      if (mounted) setState(() => _cargandoCatalogos = false);
    }
  }

  Future<void> _cargarProductos() async {
    setState(() => _cargandoCatalogos = true);
    try {
      final data = await context.read<Session>().api.inventario(
            buscar: _buscarProductoController.text.trim(),
          );
      setState(() => _productos = data['items'] as List<dynamic>? ?? []);
    } catch (error) {
      setState(() => _error = error.toString());
    } finally {
      if (mounted) setState(() => _cargandoCatalogos = false);
    }
  }

  void _agregarProducto(Map<String, dynamic> producto) {
    if (_items.any((item) => item.producto['id_producto'] == producto['id_producto'])) {
      ScaffoldMessenger.of(context).showSnackBar(
        const SnackBar(content: Text('Ese producto ya está en el pedido')),
      );
      return;
    }
    final item = _ItemPedido(producto);
    item.precio.text = producto['precio_1']?.toString() ?? '0';
    setState(() => _items.add(item));
  }

  double get _total => _items.fold(0, (total, item) => total + item.total);

  Future<void> _enviar() async {
    if (_cliente == null) {
      ScaffoldMessenger.of(context).showSnackBar(const SnackBar(content: Text('Seleccione un cliente')));
      return;
    }
    if (_items.isEmpty) {
      ScaffoldMessenger.of(context).showSnackBar(const SnackBar(content: Text('Agregue al menos un producto')));
      return;
    }
    for (final item in _items) {
      final cantidad = double.tryParse(item.cantidad.text.replaceAll(',', '.'));
      final precio = double.tryParse(item.precio.text.replaceAll(',', '.'));
      if (cantidad == null || cantidad <= 0 || precio == null || precio <= 0) {
        ScaffoldMessenger.of(context).showSnackBar(
          const SnackBar(content: Text('Revise cantidades y precios: deben ser mayores a cero')),
        );
        return;
      }
    }

    setState(() {
      _enviando = true;
      _error = null;
    });
    try {
      final body = {
        'id_cliente': _cliente!['id_cliente'],
        'condicion_pago': _condicionPago,
        'observaciones': _observacionesController.text.trim().isEmpty
            ? null
            : _observacionesController.text.trim(),
        'id_cliente_local': _idClienteLocal,
        'items': _items
            .map(
              (item) => {
                'id_producto': item.producto['id_producto'],
                'cantidad': item.cantidad.text.replaceAll(',', '.'),
                'precio_unitario': item.precio.text.replaceAll(',', '.'),
                'tipo_venta': item.tipoVenta,
              },
            )
            .toList(),
      };
      await context.read<Session>().api.crearPedido(body);
      if (!mounted) return;
      ScaffoldMessenger.of(context).showSnackBar(
        const SnackBar(content: Text('Pedido enviado correctamente')),
      );
      Navigator.of(context).pop();
    } catch (error) {
      setState(() => _error = error.toString());
    } finally {
      if (mounted) setState(() => _enviando = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(title: const Text('Nuevo pedido')),
      body: ListView(
        padding: const EdgeInsets.all(16),
        children: [
          Text('Cliente', style: Theme.of(context).textTheme.titleMedium),
          const SizedBox(height: 8),
          TextField(
            controller: _buscarClienteController,
            decoration: InputDecoration(
              hintText: 'Buscar por nombre, código o teléfono',
              prefixIcon: const Icon(Icons.search),
              suffixIcon: IconButton(icon: const Icon(Icons.refresh), onPressed: _cargarClientes),
              border: const OutlineInputBorder(),
            ),
            onSubmitted: (_) => _cargarClientes(),
          ),
          const SizedBox(height: 8),
          if (_cargandoCatalogos)
            const LinearProgressIndicator()
          else
            DropdownButtonFormField<int>(
              value: _cliente?['id_cliente'] as int?,
              decoration: const InputDecoration(
                labelText: 'Cliente del pedido',
                border: OutlineInputBorder(),
              ),
              items: _clientes.map<DropdownMenuItem<int>>((cliente) {
                return DropdownMenuItem<int>(
                  value: cliente['id_cliente'] as int,
                  child: Text(cliente['nombre']?.toString() ?? ''),
                );
              }).toList(),
              onChanged: (id) {
                if (id == null) {
                  setState(() => _cliente = null);
                  return;
                }
                setState(() {
                  _cliente = _clientes.firstWhere(
                    (cliente) => cliente['id_cliente'] == id,
                    orElse: () => <String, dynamic>{},
                  );
                });
              },
            ),
          const SizedBox(height: 20),
          Text('Productos', style: Theme.of(context).textTheme.titleMedium),
          const SizedBox(height: 8),
          TextField(
            controller: _buscarProductoController,
            decoration: InputDecoration(
              hintText: 'Buscar producto...',
              prefixIcon: const Icon(Icons.search),
              suffixIcon: IconButton(icon: const Icon(Icons.refresh), onPressed: _cargarProductos),
              border: const OutlineInputBorder(),
            ),
            onSubmitted: (_) => _cargarProductos(),
          ),
          const SizedBox(height: 8),
          SizedBox(
            height: 180,
            child: _productos.isEmpty
                ? const Center(child: Text('Busque un producto para agregarlo'))
                : ListView.builder(
                    itemCount: _productos.length,
                    itemBuilder: (_, index) {
                      final producto = _productos[index] as Map<String, dynamic>;
                      return ListTile(
                        dense: true,
                        title: Text(producto['nombre']?.toString() ?? ''),
                        subtitle: Text('Disponible: ${producto['disponible_unidades'] ?? '0'}'),
                        trailing: Text('\$${producto['precio_1'] ?? '-'}'),
                        onTap: () => _agregarProducto(producto),
                      );
                    },
                  ),
          ),
          const SizedBox(height: 20),
          if (_items.isNotEmpty) ...[
            Text('Detalle del pedido', style: Theme.of(context).textTheme.titleMedium),
            const SizedBox(height: 8),
            ..._items.map((item) => Card(
                  child: Padding(
                    padding: const EdgeInsets.all(12),
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        Row(
                          children: [
                            Expanded(child: Text(item.producto['nombre']?.toString() ?? '')),
                            IconButton(
                              icon: const Icon(Icons.delete_outline),
                              onPressed: () {
                                item.dispose();
                                setState(() => _items.remove(item));
                              },
                            ),
                          ],
                        ),
                        Row(
                          children: [
                            Expanded(
                              child: TextField(
                                controller: item.cantidad,
                                keyboardType: const TextInputType.numberWithOptions(decimal: true),
                                decoration: const InputDecoration(labelText: 'Cantidad', isDense: true),
                                onChanged: (_) => setState(() {}),
                              ),
                            ),
                            const SizedBox(width: 12),
                            Expanded(
                              child: DropdownButtonFormField<String>(
                                value: item.tipoVenta,
                                decoration: const InputDecoration(labelText: 'Tipo', isDense: true),
                                items: const [
                                  DropdownMenuItem(value: 'unidad', child: Text('Unidad')),
                                  DropdownMenuItem(value: 'bulto', child: Text('Bulto')),
                                ],
                                onChanged: (value) => setState(() => item.tipoVenta = value ?? 'unidad'),
                              ),
                            ),
                          ],
                        ),
                        const SizedBox(height: 8),
                        TextField(
                          controller: item.precio,
                          keyboardType: const TextInputType.numberWithOptions(decimal: true),
                          decoration: const InputDecoration(labelText: 'Precio unitario', prefixText: '\$ ', isDense: true),
                          onChanged: (_) => setState(() {}),
                        ),
                        Align(
                          alignment: Alignment.centerRight,
                          child: Text('Subtotal: \$${item.total.toStringAsFixed(2)}'),
                        ),
                      ],
                    ),
                  ),
                )),
            const SizedBox(height: 12),
            Text('Total estimado: \$${_total.toStringAsFixed(2)}', style: Theme.of(context).textTheme.titleLarge),
          ],
          const SizedBox(height: 16),
          DropdownButtonFormField<String>(
            value: _condicionPago,
            decoration: const InputDecoration(labelText: 'Condición de pago', border: OutlineInputBorder()),
            items: const [
              DropdownMenuItem(value: 'contado', child: Text('Contado')),
              DropdownMenuItem(value: 'credito', child: Text('Crédito')),
            ],
            onChanged: (value) => setState(() => _condicionPago = value ?? 'contado'),
          ),
          const SizedBox(height: 16),
          TextField(
            controller: _observacionesController,
            maxLines: 3,
            maxLength: 255,
            decoration: const InputDecoration(
              labelText: 'Observaciones',
              border: OutlineInputBorder(),
            ),
          ),
          if (_error != null) ...[
            const SizedBox(height: 8),
            Text(_error!, style: TextStyle(color: Theme.of(context).colorScheme.error)),
          ],
          const SizedBox(height: 20),
          FilledButton.icon(
            onPressed: _enviando ? null : _enviar,
            icon: _enviando
                ? const SizedBox(width: 18, height: 18, child: CircularProgressIndicator(strokeWidth: 2))
                : const Icon(Icons.send),
            label: Text(_enviando ? 'Enviando...' : 'Enviar pedido'),
          ),
        ],
      ),
    );
  }
}
