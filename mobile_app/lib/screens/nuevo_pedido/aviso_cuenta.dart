import 'package:material_ui/material_ui.dart';

import '../../precios.dart';
import '../../theme.dart';
import '../../widgets/comunes.dart';
import 'tarjeta_item.dart';

/// Lo que la oficina va a encontrar al facturar: facturas vencidas del cliente y, a credito, si el pedido supera su
/// limite. Solo avisa: quien decide es el servidor al facturar.
class AvisoCuenta extends StatelessWidget {
  const AvisoCuenta({super.key, required this.cuenta, required this.total, required this.aCredito});

  /// Respuesta de `GET /api/movil/clientes/{id}`; null mientras no llega (o sin senal).
  final Map<String, dynamic>? cuenta;
  final double total;
  final bool aCredito;

  @override
  Widget build(BuildContext context) {
    final datos = cuenta;
    if (datos == null) return const SizedBox.shrink();
    final vencidas = (datos['vencidas'] as num?)?.toInt() ?? 0;
    final disponible = numero(datos['disponible']);
    final excede = aCredito && disponible != null && total > disponible;
    if (vencidas == 0 && !excede) return const SizedBox.shrink();
    return Card(
      margin: const EdgeInsets.only(top: 8),
      child: Padding(
        padding: const EdgeInsets.all(12),
        child: Column(
          children: [
            if (vencidas > 0)
              AvisoPrecio(
                icono: Icons.event_busy_outlined,
                texto: 'El cliente tiene $vencidas ${vencidas == 1 ? 'factura vencida' : 'facturas vencidas'}: a '
                    'crédito, la oficina necesita autorización.',
                color: NexoColors.danger,
              ),
            if (excede)
              AvisoPrecio(
                icono: Icons.credit_card_off_outlined,
                texto: 'El pedido supera el crédito disponible del cliente (${dinero(disponible)}).',
                color: NexoColors.warning,
              ),
          ],
        ),
      ),
    );
  }
}
