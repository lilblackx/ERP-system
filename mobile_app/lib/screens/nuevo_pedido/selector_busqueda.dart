import 'package:material_ui/material_ui.dart';
import 'package:shadcn_ui/shadcn_ui.dart';

import '../../theme.dart';
import '../../widgets/comunes.dart';

/// Hoja inferior con buscador y lista paginada para agregar varias cosas seguidas: cada toque llama a [onElegir] y la
/// hoja sigue abierta hasta que se pulsa "Listo".
class SelectorBusqueda extends StatefulWidget {
  const SelectorBusqueda({
    super.key,
    required this.titulo,
    required this.hint,
    required this.cargar,
    required this.itemBuilder,
    required this.onElegir,
    required this.cuantos,
  });

  final String titulo;
  final String hint;
  final Future<Map<String, dynamic>> Function(String buscar, int pagina) cargar;
  final (String, String, Widget?) Function(Map<String, dynamic> item) itemBuilder;

  /// Agrega el elemento. Devuelve el motivo si no se pudo (se muestra en la hoja), o null.
  final String? Function(Map<String, dynamic> item) onElegir;

  /// Cuantos van agregados, para el boton de cierre.
  final int Function() cuantos;

  @override
  State<SelectorBusqueda> createState() => _SelectorBusquedaState();
}

class _SelectorBusquedaState extends State<SelectorBusqueda> {
  String _buscar = '';
  String? _aviso;

  @override
  Widget build(BuildContext context) {
    final alto = MediaQuery.of(context).size.height * 0.85;
    final agregados = widget.cuantos();
    return Padding(
      padding: EdgeInsets.only(bottom: MediaQuery.of(context).viewInsets.bottom),
      child: SizedBox(
        height: alto,
        child: Column(
          children: [
            Padding(
              padding: const EdgeInsets.fromLTRB(16, 20, 16, 12),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: [
                  Text(widget.titulo, style: ShadTheme.of(context).textTheme.h4.copyWith(color: NexoColors.textDark)),
                  const SizedBox(height: 12),
                  CampoBusqueda(hint: widget.hint, onBuscar: (texto) => setState(() => _buscar = texto)),
                ],
              ),
            ),
            Expanded(
              child: ListaPaginada(
                filtro: _buscar,
                vacio: 'Sin resultados',
                iconoVacio: LucideIcons.searchX,
                padding: const EdgeInsets.fromLTRB(12, 4, 12, 12),
                cargar: (pagina) => widget.cargar(_buscar, pagina),
                itemBuilder: (context, item) {
                  final (titulo, subtitulo, trailing) = widget.itemBuilder(item);
                  return ShadCard(
                    padding: EdgeInsets.zero,
                    clipBehavior: Clip.antiAlias,
                    child: FilaLista(
                      title: Text(titulo, style: const TextStyle(fontWeight: FontWeight.w500)),
                      subtitle: Text(subtitulo),
                      trailing: trailing,
                      onTap: () => setState(() => _aviso = widget.onElegir(item)),
                    ),
                  );
                },
              ),
            ),
            if (_aviso != null)
              Padding(
                padding: const EdgeInsets.fromLTRB(16, 8, 16, 0),
                child: Text(_aviso!, style: const TextStyle(color: NexoColors.warning)),
              ),
            SafeArea(
              child: Padding(
                padding: const EdgeInsets.fromLTRB(16, 8, 16, 12),
                child: ShadButton(
                  width: double.infinity,
                  onPressed: () => Navigator.of(context).pop(),
                  child: Text(agregados == 0 ? 'Cerrar' : 'Listo ($agregados)'),
                ),
              ),
            ),
          ],
        ),
      ),
    );
  }
}
