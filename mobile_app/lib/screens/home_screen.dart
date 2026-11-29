import 'package:flutter/material.dart';
import 'package:provider/provider.dart';

import '../services/session.dart';
import 'clientes_screen.dart';
import 'facturas_screen.dart';
import 'inventario_screen.dart';
import 'nuevo_pedido_screen.dart';
import 'pedidos_screen.dart';

class HomeScreen extends StatefulWidget {
  const HomeScreen({super.key});

  @override
  State<HomeScreen> createState() => _HomeScreenState();
}

class _HomeScreenState extends State<HomeScreen> {
  int _index = 0;

  Future<void> _nuevoPedido() async {
    await Navigator.of(context).push(
      MaterialPageRoute(builder: (_) => const NuevoPedidoScreen()),
    );
    setState(() => _index = 2);
  }

  @override
  Widget build(BuildContext context) {
    final session = context.watch<Session>();
    final usuario = session.user ?? {};
    final nombre = usuario['nombre']?.toString() ?? 'Vendedor';
    final vendedor = usuario['vendedor'] is Map
        ? usuario['vendedor']['nombre']?.toString()
        : usuario['vendedor']?.toString();

    final screens = [
      PedidosScreen(onNuevoPedido: _nuevoPedido),
      ClientesScreen(),
      InventarioScreen(),
      FacturasScreen(),
    ];

    return Scaffold(
      appBar: AppBar(
        title: const Text('NexoERP'),
        actions: [
          PopupMenuButton<String>(
            onSelected: (value) async {
              if (value == 'perfil') {
                final perfil = await context.read<Session>().api.perfil();
                if (!context.mounted) return;
                showDialog<void>(
                  context: context,
                  builder: (_) => AlertDialog(
                    title: const Text('Mi perfil'),
                    content: Text(
                      'Usuario: ${perfil['usuario']}\n'
                      'Nombre: ${perfil['nombre']}\n'
                      'Rol: ${perfil['rol'] ?? '-'}\n'
                      'Vendedor: ${perfil['vendedor']?['nombre'] ?? '-'}',
                    ),
                    actions: [
                      TextButton(
                        onPressed: () => Navigator.of(context).pop(),
                        child: const Text('Cerrar'),
                      ),
                    ],
                  ),
                );
              } else if (value == 'salir') {
                await context.read<Session>().logout();
              }
            },
            itemBuilder: (_) => const [
              PopupMenuItem(value: 'perfil', child: Text('Mi perfil')),
              PopupMenuItem(value: 'salir', child: Text('Cerrar sesión')),
            ],
          ),
        ],
      ),
      body: Column(
        children: [
          Container(
            width: double.infinity,
            color: Theme.of(context).colorScheme.primaryContainer,
            padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 10),
            child: Text(
              '$nombre${vendedor != null ? ' · $vendedor' : ''}',
              style: Theme.of(context).textTheme.titleSmall,
            ),
          ),
          Expanded(child: screens[_index]),
        ],
      ),
      bottomNavigationBar: NavigationBar(
        selectedIndex: _index,
        onDestinationSelected: (index) => setState(() => _index = index),
        destinations: const [
          NavigationDestination(icon: Icon(Icons.receipt_long_outlined), label: 'Pedidos'),
          NavigationDestination(icon: Icon(Icons.people_outline), label: 'Clientes'),
          NavigationDestination(icon: Icon(Icons.inventory_2_outlined), label: 'Inventario'),
          NavigationDestination(icon: Icon(Icons.description_outlined), label: 'Facturas'),
        ],
      ),
      floatingActionButton: FloatingActionButton.extended(
        onPressed: _nuevoPedido,
        icon: const Icon(Icons.add_shopping_cart),
        label: const Text('Nuevo pedido'),
      ),
    );
  }
}
