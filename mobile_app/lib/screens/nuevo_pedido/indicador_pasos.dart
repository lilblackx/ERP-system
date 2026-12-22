import 'package:material_ui/material_ui.dart';
import 'package:shadcn_ui/shadcn_ui.dart';

import '../../theme.dart';

/// Indicador de pasos: circulo numerado (o tilde si ya paso) con su nombre, unidos por una linea.
class IndicadorPasos extends StatelessWidget {
  const IndicadorPasos({super.key, required this.pasos, required this.actual, required this.onTap});

  final List<String> pasos;
  final int actual;
  final ValueChanged<int> onTap;

  @override
  Widget build(BuildContext context) {
    final hijos = <Widget>[];
    for (var i = 0; i < pasos.length; i++) {
      if (i > 0) {
        hijos.add(
          Expanded(
            child: AnimatedContainer(
              duration: const Duration(milliseconds: 250),
              height: 2,
              margin: const EdgeInsets.only(bottom: 18),
              color: i <= actual ? NexoColors.primaryLight : NexoColors.border,
            ),
          ),
        );
      }
      final hecho = i < actual;
      final activo = i == actual;
      hijos.add(
        Semantics(
          button: true,
          selected: activo,
          label: 'Paso ${i + 1} de ${pasos.length}: ${pasos[i]}${hecho ? ', completado' : ''}',
          excludeSemantics: true,
          onTap: () => onTap(i),
          child: InkWell(
            borderRadius: BorderRadius.circular(20),
            onTap: () => onTap(i),
            child: Padding(
              padding: const EdgeInsets.symmetric(horizontal: 6, vertical: 2),
              child: Column(
                mainAxisSize: MainAxisSize.min,
                children: [
                  AnimatedContainer(
                    duration: const Duration(milliseconds: 250),
                    width: 28,
                    height: 28,
                    alignment: Alignment.center,
                    decoration: BoxDecoration(
                      shape: BoxShape.circle,
                      color: hecho || activo ? NexoColors.primary : NexoColors.cardBg,
                      border: Border.all(color: hecho || activo ? NexoColors.primary : NexoColors.border, width: 1.5),
                    ),
                    child: hecho
                        ? const Icon(LucideIcons.check, size: 16, color: Colors.white)
                        : Text(
                            '${i + 1}',
                            style: TextStyle(
                              fontWeight: FontWeight.w700,
                              fontSize: 13,
                              color: activo ? Colors.white : NexoColors.textMuted,
                            ),
                          ),
                  ),
                  const SizedBox(height: 4),
                  Text(
                    pasos[i],
                    style: TextStyle(
                      fontSize: 12,
                      fontWeight: activo ? FontWeight.w700 : FontWeight.w500,
                      color: activo ? NexoColors.primary : NexoColors.textMuted,
                    ),
                  ),
                ],
              ),
            ),
          ),
        ),
      );
    }
    return Container(
      color: NexoColors.cardBg,
      padding: const EdgeInsets.fromLTRB(12, 12, 12, 10),
      child: Row(crossAxisAlignment: CrossAxisAlignment.end, children: hijos),
    );
  }
}
