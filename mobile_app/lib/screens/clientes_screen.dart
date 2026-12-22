import 'package:material_ui/material_ui.dart';
import 'package:shadcn_ui/shadcn_ui.dart';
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
    avisar(context, 'No se pudo abrir ese número', error: true);
  }

  void _verCliente(Map<String, dynamic> cliente) {
    final telefono = cliente['telefono']?.toString().trim() ?? '';
    showShadSheet<void>(
      context: context,
      side: ShadSheetSide.bottom,
      builder: (hoja) => ShadSheet(
        title: Text(cliente['nombre']?.toString() ?? ''),
        child: Padding(
          padding: const EdgeInsets.only(top: 12),
          child: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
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
                      child: ShadButton.outline(
                        onPressed: () => _abrir(uriLlamada(telefono)),
                        leading: const Icon(LucideIcons.phone),
                        child: const Text('Llamar'),
                      ),
                    ),
                    const SizedBox(width: 8),
                    Expanded(
                      child: ShadButton.outline(
                        onPressed: () => _abrir(uriWhatsApp(telefono)),
                        leading: const Icon(LucideIcons.messageCircle),
                        child: const Text('WhatsApp'),
                      ),
                    ),
                  ],
                ),
                const SizedBox(height: 8),
              ],
              ShadButton.outline(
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
                leading: const Icon(LucideIcons.wallet),
                child: const Text('Ver cuenta'),
              ),
              if (widget.onNuevoPedido != null) ...[
                const SizedBox(height: 8),
                ShadButton(
                  onPressed: () {
                    Navigator.of(hoja).pop();
                    widget.onNuevoPedido!(cliente);
                  },
                  leading: const Icon(LucideIcons.shoppingCart),
                  child: const Text('Nuevo pedido'),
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
            iconoVacio: LucideIcons.users,
            cargar: (pagina) => catalogo.clientes(buscar: _buscar, pagina: pagina),
            itemBuilder: (context, cliente) {
              final nombre = cliente['nombre']?.toString() ?? '';
              return TarjetaLista(
                icono: AvatarInicial(nombre),
                titulo: nombre,
                subtitulo: Text(
                  '${cliente['identificacion'] ?? '-'} · ${cliente['telefono'] ?? 'Sin teléfono'}',
                ),
                trailing: const Icon(LucideIcons.chevronRight, color: NexoColors.textLight),
                onTap: () => _verCliente(cliente),
              );
            },
          ),
        ),
      ],
    );
  }
}
