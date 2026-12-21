import 'package:material_ui/material_ui.dart';
import 'package:provider/provider.dart';

import '../services/session.dart';
import '../theme.dart';
import '../widgets/comunes.dart';

class ClientesScreen extends StatefulWidget {
  const ClientesScreen({super.key});

  @override
  State<ClientesScreen> createState() => _ClientesScreenState();
}

class _ClientesScreenState extends State<ClientesScreen> {
  String _buscar = '';

  void _verCliente(Map<String, dynamic> cliente) {
    showModalBottomSheet<void>(
      context: context,
      builder: (context) => SafeArea(
        child: Padding(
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
            ],
          ),
        ),
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    final api = context.read<Session>().api;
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
            cargar: (pagina) => api.clientes(buscar: _buscar, pagina: pagina),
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
