import 'package:material_ui/material_ui.dart';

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
    return Card(
      child: Padding(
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
                IconButton(
                  tooltip: 'Quitar',
                  icon: const Icon(Icons.delete_outline, color: NexoColors.textMuted),
                  onPressed: onQuitar,
                ),
              ],
            ),
            Padding(
              padding: const EdgeInsets.only(right: 8),
              child: Row(
                children: [
                  BotonCantidad(
                    icono: Icons.remove,
                    etiqueta: 'Quitar una',
                    onPressed: item.cantidadNumero > 1 ? onMenos : null,
                  ),
                  SizedBox(
                    width: 64,
                    child: TextField(
                      controller: item.cantidad,
                      textAlign: TextAlign.center,
                      keyboardType: const TextInputType.numberWithOptions(decimal: true),
                      style: const TextStyle(fontWeight: FontWeight.w600, fontSize: 16),
                      decoration: const InputDecoration(contentPadding: EdgeInsets.symmetric(vertical: 10)),
                      onChanged: (_) => onCambio(),
                    ),
                  ),
                  BotonCantidad(icono: Icons.add, etiqueta: 'Agregar una', onPressed: onMas),
                  const Spacer(),
                  SegmentedButton<String>(
                    showSelectedIcon: false,
                    segments: [
                      const ButtonSegment(value: 'unidad', label: Text('Und')),
                      ButtonSegment(value: 'bulto', label: const Text('Caja'), enabled: porCaja != null),
                    ],
                    selected: {item.tipoVenta},
                    onSelectionChanged: (valor) => onTipo(valor.first),
                  ),
                ],
              ),
            ),
            const SizedBox(height: 10),
            Wrap(
              spacing: 6,
              runSpacing: 6,
              children: [
                for (final nivel in nivelesDeLista)
                  if (precioDeNivel(item.producto, nivel, item.tipoVenta) case final precioNivel?)
                    ChoiceChip(
                      label: Text('P${nivel.substring(7)} · ${dinero(precioNivel)}'),
                      selected: item.nivelPrecio == nivel,
                      onSelected: (_) => onNivel(nivel),
                    ),
                ChoiceChip(
                  avatar: item.esLibre ? null : const Icon(Icons.edit_outlined, size: 16),
                  label: const Text('Otro'),
                  selected: item.esLibre,
                  onSelected: (_) => onNivel(nivelLibre),
                ),
              ],
            ),
            if (item.esLibre)
              Padding(
                padding: const EdgeInsets.only(top: 10, right: 8),
                child: TextField(
                  controller: item.precioLibre,
                  keyboardType: const TextInputType.numberWithOptions(decimal: true),
                  decoration: InputDecoration(
                    labelText: 'Precio por ${item.tipoVenta == 'bulto' ? 'caja' : 'unidad'}',
                    prefixText: r'$ ',
                    isDense: true,
                  ),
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
                  icono: Icons.trending_up,
                  texto: 'Comisión estimada ${dinero(item.comision)}',
                  color: NexoColors.success,
                ),
              )
            else if (item.bajoLista)
              const Padding(
                padding: EdgeInsets.only(top: 6, right: 8),
                child: AvisoPrecio(
                  icono: Icons.verified_user_outlined,
                  texto: 'Bajo el precio 1: requiere autorización al facturar y no genera comisión',
                  color: NexoColors.warning,
                ),
              ),
            if (item.excedeDisponible)
              Padding(
                padding: const EdgeInsets.only(top: 8, right: 8),
                child: Row(
                  children: [
                    const Icon(Icons.warning_amber_rounded, size: 18, color: NexoColors.warning),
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
    return IconButton.filledTonal(
      onPressed: onPressed,
      tooltip: etiqueta,
      icon: Icon(icono, size: 20),
      style: IconButton.styleFrom(
        backgroundColor: NexoColors.blueLight,
        foregroundColor: NexoColors.primary,
      ),
    );
  }
}
