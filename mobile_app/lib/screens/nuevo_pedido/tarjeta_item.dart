import 'package:material_ui/material_ui.dart';
import 'package:shadcn_ui/shadcn_ui.dart';

import '../../precios.dart';
import '../../theme.dart';
import '../../widgets/comunes.dart';
import 'item_pedido.dart';

class TarjetaItem extends StatelessWidget {
  const TarjetaItem({
    super.key,
    required this.item,
    required this.onMenos,
    required this.onMas,
    required this.onCambio,
    required this.onTipo,
    required this.onNivel,
    required this.onQuitar,
  });

  final ItemPedido item;
  final VoidCallback onMenos;
  final VoidCallback onMas;
  final VoidCallback onCambio;
  final ValueChanged<String> onTipo;
  final ValueChanged<String> onNivel;
  final VoidCallback onQuitar;

  @override
  Widget build(BuildContext context) {
    final porCaja = unidadesPorCaja(item.producto);
    return ShadCard(
      padding: const EdgeInsets.fromLTRB(14, 8, 6, 12),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            children: [
              Expanded(
                child: Text(
                  item.producto['nombre']?.toString() ?? '',
                  style: const TextStyle(fontWeight: FontWeight.w600, fontSize: 15),
                ),
              ),
              BotonIcono(icono: LucideIcons.trash2, etiqueta: 'Quitar', onPressed: onQuitar),
            ],
          ),
          Padding(
            padding: const EdgeInsets.only(right: 8),
            // Con letra grande no caben todos en una linea: Und/Caja bajan en vez de desbordar.
            child: SizedBox(
              width: double.infinity,
              child: Wrap(
                alignment: WrapAlignment.spaceBetween,
                crossAxisAlignment: WrapCrossAlignment.center,
                runSpacing: 8,
                children: [
                  Row(
                    mainAxisSize: MainAxisSize.min,
                    children: [
                      BotonCantidad(
                        icono: LucideIcons.minus,
                        etiqueta: 'Quitar una',
                        onPressed: item.cantidadNumero > 1 ? onMenos : null,
                      ),
                      SizedBox(
                        width: 64,
                        child: ShadInput(
                          controller: item.cantidad,
                          textAlign: TextAlign.center,
                          keyboardType: const TextInputType.numberWithOptions(decimal: true),
                          style: const TextStyle(fontWeight: FontWeight.w600, fontSize: 16),
                          onChanged: (_) => onCambio(),
                        ),
                      ),
                      BotonCantidad(icono: LucideIcons.plus, etiqueta: 'Agregar una', onPressed: onMas),
                    ],
                  ),
                  Row(
                    mainAxisSize: MainAxisSize.min,
                    children: [
                      OpcionFiltro(
                        etiqueta: 'Und',
                        elegida: item.tipoVenta == 'unidad',
                        onTap: () => onTipo('unidad'),
                      ),
                      const SizedBox(width: 6),
                      OpcionFiltro(
                        etiqueta: 'Caja',
                        elegida: item.tipoVenta == 'bulto',
                        habilitada: porCaja != null,
                        onTap: () => onTipo('bulto'),
                      ),
                    ],
                  ),
                ],
              ),
            ),
          ),
          const SizedBox(height: 10),
          Wrap(
            spacing: 6,
            runSpacing: 6,
            children: [
              for (final nivel in nivelesDeLista)
                if (precioDeNivel(item.producto, nivel, item.tipoVenta) case final precioNivel?)
                  OpcionFiltro(
                    etiqueta: 'P${nivel.substring(7)} · ${dinero(precioNivel)}',
                    elegida: item.nivelPrecio == nivel,
                    onTap: () => onNivel(nivel),
                  ),
              OpcionFiltro(
                etiqueta: 'Otro',
                icono: item.esLibre ? null : LucideIcons.pencil,
                elegida: item.esLibre,
                onTap: () => onNivel(nivelLibre),
              ),
            ],
          ),
          if (item.esLibre)
            Padding(
              padding: const EdgeInsets.only(top: 10, right: 8),
              child: ShadInputFormField(
                id: 'precio_libre',
                controller: item.precioLibre,
                label: Text('Precio por ${item.tipoVenta == 'bulto' ? 'caja' : 'unidad'}'),
                leading: const Text(r'$'),
                keyboardType: const TextInputType.numberWithOptions(decimal: true),
                onChanged: (_) => onCambio(),
              ),
            ),
          const SizedBox(height: 10),
          Padding(
            padding: const EdgeInsets.only(right: 8),
            child: Row(
              children: [
                Expanded(
                  child: Text(
                    '${dinero(item.precio)} por ${item.tipoVenta == 'bulto' ? 'caja de ${cantidad(porCaja)}' : 'unidad'}',
                    style: const TextStyle(color: NexoColors.textMuted, fontSize: 13),
                  ),
                ),
                Text(dinero(item.total), style: const TextStyle(fontWeight: FontWeight.w700, fontSize: 15)),
              ],
            ),
          ),
          if (item.comision > 0)
            Padding(
              padding: const EdgeInsets.only(top: 6, right: 8),
              child: AvisoPrecio(
                icono: LucideIcons.trendingUp,
                texto: 'Comisión estimada ${dinero(item.comision)}',
                color: NexoColors.success,
              ),
            )
          else if (item.bajoLista)
            const Padding(
              padding: EdgeInsets.only(top: 6, right: 8),
              child: AvisoPrecio(
                icono: LucideIcons.shieldCheck,
                texto: 'Bajo el precio 1: requiere autorización al facturar y no genera comisión',
                color: NexoColors.warning,
              ),
            ),
          if (item.excedeDisponible)
            Padding(
              padding: const EdgeInsets.only(top: 8, right: 8),
              child: Row(
                children: [
                  const Icon(LucideIcons.triangleAlert, size: 18, color: NexoColors.warning),
                  const SizedBox(width: 6),
                  Expanded(
                    child: Text(
                      'Pide ${cantidad(item.unidadesPedidas)} und y hay '
                      '${cantidad(item.producto['disponible_unidades'])} disponibles',
                      style: const TextStyle(color: NexoColors.warning, fontSize: 13),
                    ),
                  ),
                ],
              ),
            ),
        ],
      ),
    );
  }
}

/// Linea de aviso con icono: comision estimada o precio bajo lista.
class AvisoPrecio extends StatelessWidget {
  const AvisoPrecio({super.key, required this.icono, required this.texto, required this.color});

  final IconData icono;
  final String texto;
  final Color color;

  @override
  Widget build(BuildContext context) {
    return Padding(
      padding: const EdgeInsets.only(top: 4),
      child: Row(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Icon(icono, size: 18, color: color),
          const SizedBox(width: 6),
          Expanded(child: Text(texto, style: TextStyle(color: color, fontSize: 13))),
        ],
      ),
    );
  }
}

class BotonCantidad extends StatelessWidget {
  const BotonCantidad({super.key, required this.icono, required this.etiqueta, required this.onPressed});

  final IconData icono;

  /// Lo que lee TalkBack (y lo que aparece al mantener pulsado).
  final String etiqueta;
  final VoidCallback? onPressed;

  @override
  Widget build(BuildContext context) {
    return BotonIcono(icono: icono, etiqueta: etiqueta, onPressed: onPressed, secundario: true);
  }
}
