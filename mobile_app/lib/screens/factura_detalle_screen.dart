import 'package:material_ui/material_ui.dart';
import 'package:shadcn_ui/shadcn_ui.dart';
import 'package:provider/provider.dart';

import '../precios.dart';
import '../services/session.dart';
import '../theme.dart';
import '../widgets/comunes.dart';
import 'factura_pdf_screen.dart';

double _monto(Object? valor) => numero(valor) ?? 0;

class FacturaDetalleScreen extends StatefulWidget {
  const FacturaDetalleScreen({super.key, required this.idFactura});

  final int idFactura;

  @override
  State<FacturaDetalleScreen> createState() => _FacturaDetalleScreenState();
}

class _FacturaDetalleScreenState extends State<FacturaDetalleScreen> {
  Map<String, dynamic>? _factura;
  String? _error;

  @override
  void initState() {
    super.initState();
    _cargar();
  }

  Future<void> _cargar() async {
    try {
      final data = await context.read<Session>().api.factura(widget.idFactura);
      if (!mounted) return;
      setState(() {
        _factura = data;
        _error = null;
      });
    } catch (error) {
      if (mounted) setState(() => _error = error.toString());
    }
  }

  @override
  Widget build(BuildContext context) {
    final factura = _factura;
    final detalles = (factura?['detalles'] as List<dynamic>? ?? []).cast<Map<String, dynamic>>();
    final pagos = (factura?['pagos'] as List<dynamic>? ?? []).cast<Map<String, dynamic>>();

    Widget cuerpo;
    if (_error != null) {
      cuerpo = MensajeLista(icono: LucideIcons.cloudOff, texto: _error!, error: true, onReintentar: _cargar);
    } else if (factura == null) {
      cuerpo = const Center(child: CircularProgressIndicator());
    } else {
      cuerpo = RefreshIndicator(
        onRefresh: _cargar,
        child: ListView(
          physics: const AlwaysScrollableScrollPhysics(),
          padding: const EdgeInsets.fromLTRB(12, 12, 12, 24),
          children: [
            ShadCard(
              padding: EdgeInsets.zero,
              child: Padding(
                padding: const EdgeInsets.all(16),
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.stretch,
                  children: [
                    Row(
                      children: [
                        Expanded(
                          child: Text(
                            factura['cliente']?.toString() ?? '',
                            style: ShadTheme.of(context).textTheme.large,
                          ),
                        ),
                        EstadoChip(factura['estado']?.toString()),
                      ],
                    ),
                    const SizedBox(height: 8),
                    FilaDato.texto('Fecha de emisión', fecha(factura['fecha_emision'])),
                    FilaDato.texto('Vendedor', factura['vendedor'] ?? '-'),
                    FilaDato.texto('Condición de pago', condicionDePago(factura['condicion_pago'])),
                    const ShadSeparator.horizontal(margin: EdgeInsets.symmetric(vertical: 6)),
                    if (factura['estado']?.toString().toUpperCase() != 'ANULADA' && factura['subtotal'] != null) ...[
                      FilaDato.texto('Subtotal', dinero(factura['subtotal'])),
                      if (_monto(factura['descuento']) > 0)
                        FilaDato.texto('Descuento', '- ${dinero(factura['descuento'])}'),
                      if (_monto(factura['iva']) > 0) FilaDato.texto('IVA', dinero(factura['iva'])),
                    ],
                    FilaDato.texto('Total', dinero(factura['total']), destacado: true),
                    if (_monto(factura['tasa_bcv']) > 0)
                      FilaDato.texto(
                          'En bolívares (BCV)', bolivares(_monto(factura['total']) * _monto(factura['tasa_bcv']))),
                    if (factura['saldo_pendiente'] != null && _monto(factura['saldo_pendiente']) > 0)
                      FilaDato.texto('Saldo pendiente', dinero(factura['saldo_pendiente'])),
                  ],
                ),
              ),
            ),
            TituloSeccion('Productos (${detalles.length})'),
            ShadCard(
              padding: EdgeInsets.zero,
              child: Column(
                children: [
                  for (var i = 0; i < detalles.length; i++) ...[
                    if (i > 0) const ShadSeparator.horizontal(margin: EdgeInsets.symmetric(horizontal: 16)),
                    FilaLista(
                      title: Text(
                        detalles[i]['nombre']?.toString() ?? '',
                        style: const TextStyle(fontWeight: FontWeight.w500),
                      ),
                      subtitle: Text(
                        '${cantidadConUnidad(detalles[i]['cantidad'], detalles[i]['tipo_venta'])}'
                        ' × ${dinero(detalles[i]['precio_unitario'])}',
                      ),
                      trailing: detalles[i]['subtotal'] == null
                          ? null
                          : Text(
                              dinero(detalles[i]['subtotal']),
                              style: const TextStyle(fontWeight: FontWeight.w600, color: NexoColors.textDark),
                            ),
                    ),
                  ],
                ],
              ),
            ),
            if (pagos.isNotEmpty) ...[
              const TituloSeccion('Pagos'),
              ShadCard(
                padding: EdgeInsets.zero,
                child: Column(
                  children: [
                    for (var i = 0; i < pagos.length; i++) ...[
                      if (i > 0) const ShadSeparator.horizontal(margin: EdgeInsets.symmetric(horizontal: 16)),
                      FilaLista(
                        leading: const IconoTarjeta(
                          LucideIcons.banknote,
                          color: NexoColors.success,
                          fondo: NexoColors.successBg,
                        ),
                        title: Text(pagos[i]['metodo']?.toString() ?? ''),
                        subtitle: pagos[i]['referencia'] == null ? null : Text(pagos[i]['referencia'].toString()),
                        trailing: Text(
                          dinero(pagos[i]['monto']),
                          style: const TextStyle(fontWeight: FontWeight.w600, color: NexoColors.success),
                        ),
                      ),
                    ],
                  ],
                ),
              ),
            ],
          ],
        ),
      );
    }

    final numero = factura?['numero']?.toString();
    return Scaffold(
      appBar: AppBar(title: Text(numero != null ? 'Factura $numero' : 'Factura')),
      body: cuerpo,
      bottomNavigationBar: factura == null
          ? null
          : SafeArea(
              child: Padding(
                padding: const EdgeInsets.fromLTRB(12, 8, 12, 12),
                child: ShadButton(
                  onPressed: () => _abrirPdf(numero),
                  leading: const Icon(LucideIcons.fileText, size: 18),
                  child: const Text('Ver PDF · compartir o descargar'),
                ),
              ),
            ),
    );
  }

  void _abrirPdf(String? numero) {
    Navigator.of(context).push(
      MaterialPageRoute<void>(
        builder: (_) => FacturaPdfScreen(idFactura: widget.idFactura, numero: numero),
      ),
    );
  }
}
