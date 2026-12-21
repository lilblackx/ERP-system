import 'package:material_ui/material_ui.dart';

import '../../services/api_client.dart';
import '../../widgets/comunes.dart';

/// Hoja inferior con buscador y lista: devuelve el elemento tocado.
class SelectorBusqueda extends StatefulWidget {
  const SelectorBusqueda({
    super.key,
    required this.titulo,
    required this.hint,
    required this.cargar,
    required this.itemBuilder,
  });

  final String titulo;
  final String hint;
  final Future<Map<String, dynamic>> Function(String buscar) cargar;
  final (String, String, Widget?) Function(Map<String, dynamic> item) itemBuilder;

  @override
  State<SelectorBusqueda> createState() => _SelectorBusquedaState();
}

class _SelectorBusquedaState extends State<SelectorBusqueda> {
  List<Map<String, dynamic>> _items = [];
  bool _cargando = true;
  String? _error;
  int _generacion = 0;

  @override
  void initState() {
    super.initState();
    _buscar('');
  }

  Future<void> _buscar(String texto) async {
    final generacion = ++_generacion;
    setState(() {
      _cargando = true;
      _error = null;
    });
    try {
      final data = await widget.cargar(texto);
      if (!mounted || generacion != _generacion) return;
      setState(() => _items = (data['items'] as List<dynamic>? ?? []).cast<Map<String, dynamic>>());
    } on ApiException catch (error) {
      if (mounted && generacion == _generacion) setState(() => _error = error.message);
    } catch (error) {
      if (mounted && generacion == _generacion) setState(() => _error = error.toString());
    } finally {
      if (mounted && generacion == _generacion) setState(() => _cargando = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final alto = MediaQuery.of(context).size.height * 0.85;
    return Padding(
      padding: EdgeInsets.only(bottom: MediaQuery.of(context).viewInsets.bottom),
      child: SizedBox(
        height: alto,
        child: Column(
          children: [
            Padding(
              padding: const EdgeInsets.fromLTRB(16, 0, 16, 12),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: [
                  Text(widget.titulo, style: Theme.of(context).textTheme.titleLarge),
                  const SizedBox(height: 12),
                  CampoBusqueda(hint: widget.hint, onBuscar: _buscar),
                ],
              ),
            ),
            if (_cargando) const LinearProgressIndicator(minHeight: 2) else const SizedBox(height: 2),
            Expanded(
              child: _error != null
                  ? MensajeLista(icono: Icons.cloud_off_outlined, texto: _error!, error: true)
                  : !_cargando && _items.isEmpty
                      ? const MensajeLista(icono: Icons.search_off, texto: 'Sin resultados')
                      : ListView.separated(
                          padding: const EdgeInsets.only(bottom: 24),
                          itemCount: _items.length,
                          separatorBuilder: (_, __) => const Divider(indent: 16, endIndent: 16),
                          itemBuilder: (context, index) {
                            final item = _items[index];
                            final (titulo, subtitulo, trailing) = widget.itemBuilder(item);
                            return ListTile(
                              title: Text(titulo, style: const TextStyle(fontWeight: FontWeight.w500)),
                              subtitle: Text(subtitulo),
                              trailing: trailing,
                              onTap: () => Navigator.of(context).pop(item),
                            );
                          },
                        ),
            ),
          ],
        ),
      ),
    );
  }
}
