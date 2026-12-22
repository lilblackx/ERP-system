import 'package:material_ui/material_ui.dart';
import 'package:shadcn_ui/shadcn_ui.dart';
import 'package:provider/provider.dart';

import '../services/session.dart';
import '../theme.dart';
import '../widgets/comunes.dart';
import 'factura_detalle_screen.dart';

/// Lo que debe un cliente: deuda, credito disponible y sus facturas abiertas, las que vencen antes primero.
class CuentaClienteScreen extends StatefulWidget {
  const CuentaClienteScreen({super.key, required this.idCliente, required this.nombre});

  final int idCliente;
  final String nombre;

  @override
  State<CuentaClienteScreen> createState() => _CuentaClienteScreenState();
}

class _CuentaClienteScreenState extends State<CuentaClienteScreen> {
  Map<String, dynamic>? _cuenta;
  String? _error;

  @override
  void initState() {
    super.initState();
    _cargar();
  }

  Future<void> _cargar() async {
    try {
      final data = await context.read<Session>().api.cuentaCliente(widget.idCliente);
      if (!mounted) return;
      setState(() {
        _cuenta = data;
        _error = null;
      });
    } catch (error) {
      if (mounted) setState(() => _error = error.toString());
    }
  }

  @override
  Widget build(BuildContext context) {
    final cuenta = _cuenta;
    final Widget cuerpo;
    if (_error != null) {
      cuerpo = MensajeLista(icono: LucideIcons.cloudOff, texto: _error!, error: true, onReintentar: _cargar);
    } else if (cuenta == null) {
      cuerpo = const Center(child: CircularProgressIndicator());
    } else {
      final abiertas = (cuenta['cuentas'] as List<dynamic>? ?? []).cast<Map<String, dynamic>>();
      cuerpo = RefreshIndicator(
        onRefresh: _cargar,
        child: ListView(
          physics: const AlwaysScrollableScrollPhysics(),
          padding: const EdgeInsets.fromLTRB(12, 12, 12, 24),
          children: [
            ShadCard(padding: EdgeInsets.zero, 
              child: Padding(
                padding: const EdgeInsets.all(16),
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.stretch,
                  children: [
                    Text(widget.nombre, style: ShadTheme.of(context).textTheme.large),
                    const SizedBox(height: 8),
                    FilaDato.texto('Límite de crédito', dinero(cuenta['limite'])),
                    FilaDato.texto('Disponible', dinero(cuenta['disponible'])),
                    FilaDato.texto('Facturas vencidas', '${cuenta['vencidas'] ?? 0}'),
                    const ShadSeparator.horizontal(margin: EdgeInsets.symmetric(vertical: 6)),
                    FilaDato.texto('Deuda total', dinero(cuenta['deuda']), destacado: true),
                  ],
                ),
              ),
            ),
            TituloSeccion('Facturas por cobrar (${abiertas.length})'),
            if (abiertas.isEmpty)
              const ShadCard(padding: EdgeInsets.zero, child: Padding(padding: EdgeInsets.all(16), child: Text('No debe ninguna factura.'))),
            for (final factura in abiertas) ...[
              TarjetaLista(
                icono: IconoTarjeta(
                  factura['vencida'] == true ? LucideIcons.calendarX : LucideIcons.clock,
                  color: factura['vencida'] == true ? NexoColors.danger : NexoColors.primary,
                  fondo: factura['vencida'] == true ? NexoColors.dangerBg : NexoColors.blueLight,
                ),
                titulo: factura['numero']?.toString() ?? '',
                subtitulo: Text(
                  '${factura['vencida'] == true ? 'Venció' : 'Vence'} el ${fecha(factura['fecha_vencimiento'])}',
                ),
                trailing: Text(
                  dinero(factura['saldo']),
                  style: const TextStyle(fontWeight: FontWeight.w700, color: NexoColors.textDark),
                ),
                onTap: () => Navigator.of(context).push(
                  MaterialPageRoute<void>(
                    builder: (_) => FacturaDetalleScreen(idFactura: factura['id_factura'] as int),
                  ),
                ),
              ),
              const SizedBox(height: 8),
            ],
          ],
        ),
      );
    }
    return Scaffold(appBar: AppBar(title: const Text('Cuenta del cliente')), body: cuerpo);
  }
}
