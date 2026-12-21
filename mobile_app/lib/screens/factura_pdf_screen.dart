import 'dart:typed_data';

import 'package:file_picker/file_picker.dart';
import 'package:material_ui/material_ui.dart';
import 'package:printing/printing.dart';
import 'package:provider/provider.dart';

import '../services/session.dart';
import '../theme.dart';
import '../widgets/comunes.dart';

/// Vista previa del PDF de una factura, con botones para compartirlo o guardarlo en el teléfono.
class FacturaPdfScreen extends StatefulWidget {
  const FacturaPdfScreen({super.key, required this.idFactura, this.numero});

  final int idFactura;
  final String? numero;

  @override
  State<FacturaPdfScreen> createState() => _FacturaPdfScreenState();
}

class _FacturaPdfScreenState extends State<FacturaPdfScreen> {
  Uint8List? _pdf;
  String? _error;
  bool _ocupado = false;

  String get _nombreArchivo {
    final numero = (widget.numero ?? '${widget.idFactura}').replaceAll(RegExp(r'[^A-Za-z0-9_-]'), '_');
    return 'Factura_$numero.pdf';
  }

  @override
  void initState() {
    super.initState();
    _cargar();
  }

  Future<void> _cargar() async {
    setState(() {
      _pdf = null;
      _error = null;
    });
    try {
      final bytes = await context.read<Session>().api.facturaPdf(widget.idFactura);
      if (mounted) setState(() => _pdf = bytes);
    } catch (error) {
      if (mounted) setState(() => _error = error.toString());
    }
  }

  Future<void> _compartir() async {
    final pdf = _pdf;
    if (pdf == null || _ocupado) return;
    setState(() => _ocupado = true);
    try {
      await Printing.sharePdf(bytes: pdf, filename: _nombreArchivo, subject: 'Factura ${widget.numero ?? ''}'.trim());
    } catch (error) {
      _avisar('No se pudo compartir: $error');
    } finally {
      if (mounted) setState(() => _ocupado = false);
    }
  }

  Future<void> _descargar() async {
    final pdf = _pdf;
    if (pdf == null || _ocupado) return;
    setState(() => _ocupado = true);
    try {
      final destino = await FilePicker.saveFile(
        fileName: _nombreArchivo,
        bytes: pdf,
        mimeType: 'application/pdf',
        dialogTitle: 'Guardar factura',
      );
      if (destino != null) _avisar('Factura guardada como $_nombreArchivo');
    } catch (error) {
      _avisar('No se pudo guardar: $error');
    } finally {
      if (mounted) setState(() => _ocupado = false);
    }
  }

  void _avisar(String mensaje) {
    if (!mounted) return;
    ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(mensaje)));
  }

  @override
  Widget build(BuildContext context) {
    final pdf = _pdf;

    Widget cuerpo;
    if (_error != null) {
      cuerpo = MensajeLista(icono: Icons.cloud_off_outlined, texto: _error!, error: true, onReintentar: _cargar);
    } else if (pdf == null) {
      cuerpo = const Center(child: CircularProgressIndicator());
    } else {
      cuerpo = PdfPreview(
        build: (_) => pdf,
        useActions: false,
        canChangePageFormat: false,
        canChangeOrientation: false,
        canDebug: false,
        pdfFileName: _nombreArchivo,
        scrollViewDecoration: const BoxDecoration(color: NexoColors.contentBg),
        loadingWidget: const Center(child: CircularProgressIndicator()),
        onError: (context, error) => MensajeLista(
          icono: Icons.picture_as_pdf_outlined,
          texto: 'No se pudo mostrar el PDF: $error',
          error: true,
        ),
      );
    }

    return Scaffold(
      appBar: AppBar(title: Text(widget.numero != null ? 'Factura ${widget.numero}' : 'Factura')),
      body: cuerpo,
      bottomNavigationBar: pdf == null
          ? null
          : SafeArea(
              child: Padding(
                padding: const EdgeInsets.fromLTRB(12, 8, 12, 12),
                child: Row(
                  children: [
                    Expanded(
                      child: OutlinedButton.icon(
                        onPressed: _ocupado ? null : _descargar,
                        icon: const Icon(Icons.download_outlined),
                        label: const Text('Descargar'),
                      ),
                    ),
                    const SizedBox(width: 12),
                    Expanded(
                      child: FilledButton.icon(
                        onPressed: _ocupado ? null : _compartir,
                        icon: const Icon(Icons.share_outlined),
                        label: const Text('Compartir'),
                      ),
                    ),
                  ],
                ),
              ),
            ),
    );
  }
}
