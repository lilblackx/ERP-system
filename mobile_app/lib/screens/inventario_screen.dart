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

  /// Ficha del producto: los niveles de precio (por caja y por unidad) y el stock, que en la lista no caben.
  void _verDetalle(Map<String, dynamic> producto) {
    final disponible = numero(producto['disponible_unidades']) ?? 0;
    final porCaja = unidadesPorCaja(producto);
    final categoria = producto['categoria']?.toString();
    final descripcion = producto['descripcion']?.toString().trim() ?? '';

    Widget precio(String nivel, String etiqueta) {
      final unidad = precioDeNivel(producto, nivel, 'unidad');
      if (unidad == null) return FilaDato.texto(etiqueta, 'Sin precio');
      final caja = precioDeNivel(producto, nivel, 'bulto');
      return FilaDato(
        etiqueta,
        porCaja == null
            ? Text(dinero(unidad))
            : Column(
                crossAxisAlignment: CrossAxisAlignment.end,
                children: [
                  Text('${dinero(caja)} por caja'),
                  Text(
                    '${dinero(unidad)} por unidad',
                    style: const TextStyle(color: NexoColors.textMuted, fontSize: 12, fontWeight: FontWeight.w400),
                  ),
                ],
              ),
      );
    }

    showShadSheet<void>(
      context: context,
      side: ShadSheetSide.bottom,
      builder: (_) => ShadSheet(
        title: Text(producto['nombre']?.toString() ?? ''),
        description: Text('${producto['codigo'] ?? '-'}${categoria != null ? ' · $categoria' : ''}'),
        scrollable: true,
        child: Padding(
          padding: const EdgeInsets.only(top: 8),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              if (descripcion.isNotEmpty)
                Padding(
                  padding: const EdgeInsets.only(bottom: 8),
                  child: Text(descripcion, style: const TextStyle(color: NexoColors.textMuted)),
                ),
              precio('precio_1', 'Precio 1'),
              precio('precio_2', 'Precio 2'),
              precio('precio_3', 'Precio 3'),
              const ShadSeparator.horizontal(margin: EdgeInsets.symmetric(vertical: 6)),
              FilaDato.texto('Disponible', disponible <= 0 ? 'Sin stock' : '${cantidad(disponible)} und'),
              if (porCaja != null) FilaDato.texto('Presentación', 'Caja de ${cantidad(porCaja)}'),
              if (numero(producto['cajas']) != null && porCaja != null)
                FilaDato.texto('Cajas en bodega', cantidad(producto['cajas'])),
              if ((numero(producto['reservado_unidades']) ?? 0) > 0)
                FilaDato.texto('Apartado en pedidos', '${cantidad(producto['reservado_unidades'])} und'),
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
                    // El estado va con icono y texto: el color solo no lo distingue quien no ve bien el verde y el rojo.
                    Row(
                      mainAxisSize: MainAxisSize.min,
                      children: [
                        Icon(
                          sinStock ? LucideIcons.circleX : LucideIcons.circleCheck,
                          size: 14,
                          color: sinStock ? NexoColors.danger : NexoColors.success,
                        ),
                        const SizedBox(width: 4),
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
                  ],
                ),
                onTap: () => _verDetalle(producto),
              );
            },
          ),
        ),
      ],
    );
  }
}
