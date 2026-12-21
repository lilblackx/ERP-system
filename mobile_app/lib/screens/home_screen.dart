import 'package:material_ui/material_ui.dart';
import 'package:provider/provider.dart';

import '../services/session.dart';
import '../theme.dart';
import '../widgets/comunes.dart';
import 'clientes_screen.dart';
import 'facturas_screen.dart';
import 'inventario_screen.dart';
import 'nuevo_pedido_screen.dart';
import 'pedidos_screen.dart';
import 'reportes_screen.dart';

class HomeScreen extends StatefulWidget {
  const HomeScreen({super.key});

  @override
  State<HomeScreen> createState() => _HomeScreenState();
}

class _HomeScreenState extends State<HomeScreen> {
  static const _titulos = ['Pedidos', 'Clientes', 'Inventario', 'Facturas', 'Reportes'];

  int _index = 0;

  /// Pestanas ya abiertas: cada una se construye la primera vez que se visita y despues queda viva en el
  /// IndexedStack (no se recarga ni pierde la busqueda ni el scroll al ir y volver).
  final Set<int> _visitadas = {0};
  final _pedidosKey = GlobalKey<PedidosScreenState>();

  Future<void> _nuevoPedido() async {
    final creado = await Navigator.of(context).push<bool>(
      MaterialPageRoute(builder: (_) => const NuevoPedidoScreen()),
    );
    if (creado == true) {
      setState(() {
        _index = 0;
        _visitadas.add(0);
      });
      _pedidosKey.currentState?.recargar();
    }
  }

  /// Los datos ya llegaron al iniciar sesion (o al validar la sesion guardada): no hace falta otra llamada al servidor.
  void _verPerfil() {
    final perfil = context.read<Session>().user ?? {};
    showModalBottomSheet<void>(
      context: context,
      builder: (context) => SafeArea(
        child: Padding(
          padding: const EdgeInsets.fromLTRB(20, 0, 20, 20),
          child: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              Text('Mi perfil', style: Theme.of(context).textTheme.titleLarge),
              const SizedBox(height: 12),
              FilaDato.texto('Usuario', perfil['usuario']),
              FilaDato.texto('Nombre', perfil['nombre']),
              FilaDato.texto('Rol', perfil['rol'] ?? '-'),
              FilaDato.texto('Vendedor', perfil['vendedor']?['nombre'] ?? '-'),
            ],
          ),
        ),
      ),
    );
  }

  Widget _pestana(int index) {
    if (!_visitadas.contains(index)) return const SizedBox.shrink();
    return switch (index) {
      0 => PedidosScreen(key: _pedidosKey),
      1 => const ClientesScreen(),
      2 => const InventarioScreen(),
      3 => const FacturasScreen(),
      _ => const ReportesScreen(),
    };
  }

  @override
  Widget build(BuildContext context) {
    final session = context.watch<Session>();
    final usuario = session.user ?? {};
    final nombre = usuario['nombre']?.toString() ?? 'Vendedor';
    final vendedor = usuario['vendedor'] is Map
        ? usuario['vendedor']['nombre']?.toString()
        : usuario['vendedor']?.toString();
    final inicial = nombre.isNotEmpty ? nombre[0].toUpperCase() : 'V';

    return Scaffold(
      appBar: AppBar(
        titleSpacing: 12,
        title: Row(
          children: [
            const NexoLogo(size: 32),
            const SizedBox(width: 10),
            Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Text(_titulos[_index]),
                Text(
                  vendedor ?? nombre,
                  style: const TextStyle(fontSize: 12, fontWeight: FontWeight.w400, color: Color(0xFFBFDBFE)),
                ),
              ],
            ),
          ],
        ),
        actions: [
          PopupMenuButton<String>(
            tooltip: 'Cuenta',
            offset: const Offset(0, 48),
            icon: CircleAvatar(
              radius: 16,
              backgroundColor: NexoColors.primaryLight,
              child: Text(inicial, style: const TextStyle(color: Colors.white, fontWeight: FontWeight.w600)),
            ),
            onSelected: (value) async {
              if (value == 'perfil') {
                _verPerfil();
              } else if (value == 'salir') {
                await context.read<Session>().logout();
              }
            },
            itemBuilder: (_) => const [
              PopupMenuItem(
                value: 'perfil',
                child: ListTile(leading: Icon(Icons.person_outline), title: Text('Mi perfil')),
              ),
              PopupMenuItem(
                value: 'salir',
                child: ListTile(leading: Icon(Icons.logout), title: Text('Cerrar sesión')),
              ),
            ],
          ),
          const SizedBox(width: 4),
        ],
      ),
      body: IndexedStack(
        index: _index,
        children: List.generate(_titulos.length, _pestana),
      ),
      bottomNavigationBar: DecoratedBox(
        decoration: const BoxDecoration(border: Border(top: BorderSide(color: NexoColors.borderSoft))),
        child: NavigationBar(
          selectedIndex: _index,
          onDestinationSelected: (index) => setState(() {
            _index = index;
            _visitadas.add(index);
          }),
          destinations: const [
            NavigationDestination(
              icon: Icon(Icons.receipt_long_outlined),
              selectedIcon: Icon(Icons.receipt_long),
              label: 'Pedidos',
            ),
            NavigationDestination(
              icon: Icon(Icons.people_outline),
              selectedIcon: Icon(Icons.people),
              label: 'Clientes',
            ),
            NavigationDestination(
              icon: Icon(Icons.inventory_2_outlined),
              selectedIcon: Icon(Icons.inventory_2),
              label: 'Inventario',
            ),
            NavigationDestination(
              icon: Icon(Icons.description_outlined),
              selectedIcon: Icon(Icons.description),
              label: 'Facturas',
            ),
            NavigationDestination(
              icon: Icon(Icons.insights_outlined),
              selectedIcon: Icon(Icons.insights),
              label: 'Reportes',
            ),
          ],
        ),
      ),
      floatingActionButton: _index == 0
          ? FloatingActionButton.extended(
              onPressed: _nuevoPedido,
              icon: const Icon(Icons.add_shopping_cart),
              label: const Text('Nuevo pedido'),
            )
          : null,
    );
  }
}
