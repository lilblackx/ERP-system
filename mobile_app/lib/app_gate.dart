import 'package:material_ui/material_ui.dart';
import 'package:provider/provider.dart';

import 'screens/home_screen.dart';
import 'screens/login_screen.dart';
import 'services/session.dart';
import 'theme.dart';
import 'widgets/comunes.dart';

class AppGate extends StatefulWidget {
  const AppGate({super.key});

  @override
  State<AppGate> createState() => _AppGateState();
}

class _AppGateState extends State<AppGate> {
  bool _estabaDentro = false;

  @override
  Widget build(BuildContext context) {
    final session = context.watch<Session>();
    final Widget pantalla;
    if (session.loading) {
      pantalla = const Scaffold(
        key: ValueKey('cargando'),
        backgroundColor: NexoColors.primary,
        body: Center(child: NexoLogo(size: 88)),
      );
    } else if (session.isAuthenticated) {
      pantalla = const HomeScreen(key: ValueKey('home'));
    } else {
      pantalla = const LoginScreen(key: ValueKey('login'));
    }

    // Esta pantalla es la base: las demas (nuevo pedido, detalles, PDF) se apilan encima. Si la sesion se cierra con
    // alguna abierta (el token vencio al enviar un pedido) el login quedaria tapado y el vendedor atrapado en una
    // pantalla que ya no puede guardar nada. Se descartan todas para que se vea el login.
    if (_estabaDentro && !session.isAuthenticated) {
      WidgetsBinding.instance.addPostFrameCallback((_) {
        if (mounted) Navigator.of(context).popUntil((ruta) => ruta.isFirst);
      });
    }
    _estabaDentro = session.isAuthenticated;

    return AnimatedSwitcher(duration: const Duration(milliseconds: 250), child: pantalla);
  }
}
