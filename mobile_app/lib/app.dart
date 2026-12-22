import 'package:material_ui/material_ui.dart';
import 'package:shadcn_ui/shadcn_ui.dart';

import 'app_gate.dart';
import 'theme.dart';

/// La aplicacion con su tema. Las pruebas la reutilizan pasando otra pantalla en [home].
///
/// shadcn_ui pone los componentes; debajo queda un MaterialApp para lo que shadcn no trae (Scaffold, barra superior e
/// inferior, rutas) y para que ambos compartan colores y tipografia.
class NexoApp extends StatelessWidget {
  const NexoApp({super.key, this.home = const AppGate()});

  final Widget home;

  @override
  Widget build(BuildContext context) {
    return ShadApp.custom(
      theme: buildShadTheme(),
      appBuilder: (context) => MaterialApp(
        title: 'NexoERP Vendedores',
        debugShowCheckedModeBanner: false,
        theme: ajustarMaterial(context, Theme.of(context)),
        localizationsDelegates: const [
          GlobalShadLocalizations.delegate,
          ...GlobalMaterialLocalizations.delegates,
        ],
        builder: (context, child) => ShadAppBuilder(child: child!),
        home: home,
      ),
    );
  }
}
