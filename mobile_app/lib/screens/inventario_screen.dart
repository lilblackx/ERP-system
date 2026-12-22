import 'package:material_ui/material_ui.dart';
import 'package:shadcn_ui/shadcn_ui.dart';
import 'package:provider/provider.dart';

import '../precios.dart';
import '../services/session.dart';
import '../theme.dart';
import '../widgets/comunes.dart';

class InventarioScreen extends StatefulWidget {
  const InventarioScreen({super.key});

  @override
  State<InventarioScreen> createState() => _InventarioScreenState();
}

class _InventarioScreenState extends State<InventarioScreen> {
  String _buscar = '';

  @override
  Widget build(BuildContext context) {
    final catalogo = context.read<Session>().catalogo;
    return Column(
      children: [
        Padding(
          padding: const EdgeInsets.fromLTRB(12, 12, 12, 8),
          child: CampoBusqueda(
            hint: 'Buscar producto por código o nombre',
            onBuscar: (texto) => setState(() => _buscar = texto),
          ),
        ),
        Expanded(
          child: ListaPaginada(
            filtro: _buscar,
            vacio: _buscar.isEmpty ? 'No hay productos' : 'Ningún producto coincide con "$_buscar"',
            iconoVacio: LucideIcons.package,
            cargar: (pagina) => catalogo.inventario(buscar: _buscar, pagina: pagina),
            itemBuilder: (context, producto) {
              final disponible = numero(producto['disponible_unidades']) ?? 0;
              final sinStock = disponible <= 0;
              final porCaja = unidadesPorCaja(producto);
              return TarjetaLista(
                icono: IconoTarjeta(
                  LucideIcons.package,
                  color: sinStock ? NexoColors.danger : NexoColors.primary,
                  fondo: sinStock ? NexoColors.dangerBg : NexoColors.blueLight,
                ),
                titulo: producto['nombre']?.toString() ?? '',
                subtitulo: Text(
                  '${producto['codigo'] ?? '-'}'
                  '${porCaja != null ? ' · Caja de ${cantidad(porCaja)}' : ''}',
                ),
                trailing: Column(
                  mainAxisSize: MainAxisSize.min,
                  crossAxisAlignment: CrossAxisAlignment.end,
                  children: [
                    Text(
                      producto['precio_1'] == null ? 'Sin precio' : dinero(producto['precio_1']),
                      style: const TextStyle(fontWeight: FontWeight.w700, color: NexoColors.textDark),
                    ),
                    const SizedBox(height: 4),
                    Text(
                      sinStock ? 'Sin stock' : '${cantidad(disponible)} und',
                      style: TextStyle(
                        fontSize: 12,
                        fontWeight: FontWeight.w600,
                        color: sinStock ? NexoColors.danger : NexoColors.success,
                      ),
                    ),
                  ],
                ),
              );
            },
          ),
        ),
      ],
    );
  }
}
