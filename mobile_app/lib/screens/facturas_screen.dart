import 'package:material_ui/material_ui.dart';
import 'package:shadcn_ui/shadcn_ui.dart';
import 'package:provider/provider.dart';

import '../services/session.dart';
import '../theme.dart';
import '../widgets/comunes.dart';
import 'factura_detalle_screen.dart';

class FacturasScreen extends StatefulWidget {
  const FacturasScreen({super.key});

  @override
  State<FacturasScreen> createState() => _FacturasScreenState();
}

class _FacturasScreenState extends State<FacturasScreen> {
  final _listaKey = GlobalKey<ListaPaginadaState>();
  String _buscar = '';

  @override
  Widget build(BuildContext context) {
    final api = context.read<Session>().api;
    return Column(
      children: [
        Padding(
          padding: const EdgeInsets.fromLTRB(12, 12, 12, 8),
          child: CampoBusqueda(
            hint: 'Buscar por número o cliente',
            onBuscar: (texto) => setState(() => _buscar = texto),
          ),
        ),
        Expanded(
          child: ListaPaginada(
            key: _listaKey,
            filtro: _buscar,
            vacio: _buscar.isEmpty ? 'No hay facturas' : 'Ninguna factura coincide con "$_buscar"',
            iconoVacio: LucideIcons.fileText,
            cargar: (pagina) => api.facturas(buscar: _buscar, pagina: pagina),
            itemBuilder: (context, factura) => TarjetaLista(
              icono: const IconoTarjeta(LucideIcons.fileText),
              titulo: factura['cliente']?.toString() ?? '',
              subtitulo: Text('${factura['numero'] ?? ''} · ${fecha(factura['fecha_emision'])}'),
              trailing: Column(
                mainAxisSize: MainAxisSize.min,
                crossAxisAlignment: CrossAxisAlignment.end,
                children: [
                  Text(
                    dinero(factura['total']),
                    style: const TextStyle(fontWeight: FontWeight.w700, color: NexoColors.textDark),
                  ),
                  const SizedBox(height: 4),
                  EstadoChip(factura['estado']?.toString()),
                ],
              ),
              onTap: () async {
                await Navigator.of(context).push(
                  MaterialPageRoute(builder: (_) => FacturaDetalleScreen(idFactura: factura['id'] as int)),
                );
                _listaKey.currentState?.recargar();
              },
            ),
          ),
        ),
      ],
    );
  }
}
