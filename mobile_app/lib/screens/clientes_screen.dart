import 'package:material_ui/material_ui.dart';
import 'package:provider/provider.dart';

import '../services/contacto.dart';
import '../services/session.dart';
import '../theme.dart';
import '../widgets/comunes.dart';
import 'cuenta_cliente_screen.dart';

class ClientesScreen extends StatefulWidget {
  const ClientesScreen({super.key, this.onNuevoPedido});

  final void Function(Map<String, dynamic> cliente)? onNuevoPedido;

  @override
  State<ClientesScreen> createState() => _ClientesScreenState();
}

class _ClientesScreenState extends State<ClientesScreen> {
  String _buscar = '';

  Future<void> _abrir(Uri? uri) async {
    if (uri != null && await abrirEnlace(uri)) return;
    if (!mounted) return;
    ScaffoldMessenger.of(context).showSnackBar(const SnackBar(content: Text('No se pudo abrir ese número')));
  }

  void _verCliente(Map<String, dynamic> cliente) {
    final telefono = cliente['telefono']?.toString().trim() ?? '';
    showModalBottomSheet<void>(
      context: context,
      isScrollControlled: true,
      builder: (hoja) => SafeArea(
        child: SingleChildScrollView(
          padding: const EdgeInsets.fromLTRB(20, 0, 20, 20),
          child: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              Text(cliente['nombre']?.toString() ?? '', style: Theme.of(context).textTheme.titleLarge),
              const SizedBox(height: 12),
              FilaDato.texto('Código', cliente['codigo'] ?? '-'),
              FilaDato.texto('Identificación', cliente['identificacion'] ?? '-'),
              FilaDato.texto('Teléfono', cliente['telefono'] ?? '-'),
              if (cliente['direccion'] != null) FilaDato.texto('Dirección', cliente['direccion']),
              if (cliente['limite_credito'] != null) FilaDato.texto('Límite de crédito', dinero(cliente['limite_credito'])),
              FilaDato.texto(
                'Crédito',
                (cliente['condicion_credito'] ?? 0) == 0 ? 'Solo contado' : '${cliente['condicion_credito']} días',
              ),
              const SizedBox(height: 12),
              if (telefono.isNotEmpty) ...[
                Row(
                  children: [
                    Expanded(
                      child: OutlinedButton.icon(
                        onPressed: () => _abrir(uriLlamada(telefono)),
                        icon: const Icon(Icons.call_outlined),
                        label: const Text('Llamar'),
                      ),
                    ),
                    const SizedBox(width: 8),
                    Expanded(
                      child: OutlinedButton.icon(
                        onPressed: () => _abrir(uriWhatsApp(telefono)),
                        icon: const Icon(Icons.chat_outlined),
                        label: const Text('WhatsApp'),
                      ),
                    ),
                  ],
                ),
                const SizedBox(height: 8),
              ],
              OutlinedButton.icon(
                onPressed: () {
                  Navigator.of(hoja).pop();
                  Navigator.of(context).push(
                    MaterialPageRoute<void>(
                      builder: (_) => CuentaClienteScreen(
                        idCliente: cliente['id_cliente'] as int,
                        nombre: cliente['nombre']?.toString() ?? '',
                      ),
                    ),
                  );
                },
                icon: const Icon(Icons.account_balance_wallet_outlined),
                label: const Text('Ver cuenta'),
              ),
              if (widget.onNuevoPedido != null) ...[
                const SizedBox(height: 8),
                FilledButton.icon(
                  onPressed: () {
                    Navigator.of(hoja).pop();
                    widget.onNuevoPedido!(cliente);
                  },
                  icon: const Icon(Icons.add_shopping_cart),
                  label: const Text('Nuevo pedido'),
                ),
              ],
            ],
          ),
        ),
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    final catalogo = context.read<Session>().catalogo;
    return Column(
      children: [
        Padding(
          padding: const EdgeInsets.fromLTRB(12, 12, 12, 8),
          child: CampoBusqueda(
            hint: 'Buscar cliente',
            onBuscar: (texto) => setState(() => _buscar = texto),
          ),
        ),
        Expanded(
          child: ListaPaginada(
            filtro: _buscar,
            vacio: _buscar.isEmpty ? 'No tiene clientes asignados' : 'Ningún cliente coincide con "$_buscar"',
            iconoVacio: Icons.people_outline,
            cargar: (pagina) => catalogo.clientes(buscar: _buscar, pagina: pagina),
            itemBuilder: (context, cliente) {
              final nombre = cliente['nombre']?.toString() ?? '';
              return TarjetaLista(
                icono: CircleAvatar(
                  radius: 21,
                  backgroundColor: NexoColors.blueLight,
                  child: Text(
                    nombre.isNotEmpty ? nombre[0].toUpperCase() : '?',
                    style: const TextStyle(color: NexoColors.primary, fontWeight: FontWeight.w700),
                  ),
                ),
                titulo: nombre,
                subtitulo: Text(
                  '${cliente['identificacion'] ?? '-'} · ${cliente['telefono'] ?? 'Sin teléfono'}',
                ),
                trailing: const Icon(Icons.chevron_right, color: NexoColors.textLight),
                onTap: () => _verCliente(cliente),
              );
            },
          ),
        ),
      ],
    );
  }
}
