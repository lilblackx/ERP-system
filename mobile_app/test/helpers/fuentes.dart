import 'package:flutter/services.dart';

/// En las pruebas las fuentes de los paquetes no se cargan solas y el texto se mide con una fuente de cuadrados
/// anchos. Con esto Geist (la de shadcn_ui) y los iconos Lucide se ven y miden como en el telefono.
Future<void> cargarFuentes() async {
  final geist = FontLoader('packages/shadcn_ui/Geist')
    ..addFont(rootBundle.load('packages/shadcn_ui/fonts/Geist[wght].ttf'));
  await geist.load();
  final iconos = FontLoader('packages/lucide_icons_flutter/Lucide')
    ..addFont(rootBundle.load('packages/lucide_icons_flutter/assets/lucide.ttf'));
  await iconos.load();
}
