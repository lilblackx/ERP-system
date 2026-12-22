import 'package:material_ui/material_ui.dart';
import 'package:shadcn_ui/shadcn_ui.dart';
import 'package:provider/provider.dart';

import '../services/session.dart';
import '../theme.dart';
import '../version.dart';
import '../widgets/comunes.dart';
import 'recuperar_clave_screen.dart';

class LoginScreen extends StatefulWidget {
  const LoginScreen({super.key});

  @override
  State<LoginScreen> createState() => _LoginScreenState();
}

class _LoginScreenState extends State<LoginScreen> {
  static const _margen = 24.0;

  final _usuarioController = TextEditingController();
  final _claveController = TextEditingController();
  bool _cargando = false;
  bool _ocultarClave = true;
  String? _error;

  @override
  void dispose() {
    _usuarioController.dispose();
    _claveController.dispose();
    super.dispose();
  }

  Future<void> _entrar() async {
    // El teclado tambien envia con "Listo": sin esto un segundo toque repetiria el inicio de sesion en curso.
    if (_cargando) return;
    final usuario = _usuarioController.text.trim();
    final clave = _claveController.text;
    if (usuario.isEmpty || clave.isEmpty) {
      setState(() => _error = 'Escriba su usuario y su clave.');
      return;
    }
    setState(() {
      _cargando = true;
      _error = null;
    });
    try {
      await context.read<Session>().login(usuario, clave);
    } catch (error) {
      if (mounted) setState(() => _error = error.toString());
    } finally {
      if (mounted) setState(() => _cargando = false);
    }
  }

  /// Corregir un campo ya es la respuesta al error: el aviso viejo deja de estorbar.
  void _alEditar(String _) {
    if (_error != null) setState(() => _error = null);
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      backgroundColor: NexoColors.primary,
      body: SafeArea(
        child: LayoutBuilder(
          builder: (context, area) => SingleChildScrollView(
            padding: const EdgeInsets.all(_margen),
            // La marca ocupa el espacio de arriba y el formulario queda abajo, donde llega el pulgar. Con el teclado
            // abierto no sobra espacio y la pantalla simplemente se desplaza.
            child: Center(
              child: ConstrainedBox(
                constraints: BoxConstraints(maxWidth: 420, minHeight: area.maxHeight - _margen * 2),
                child: IntrinsicHeight(
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.stretch,
                    children: [
                      const Spacer(),
                      const _Marca(),
                      const Spacer(),
                      const SizedBox(height: 28),
                      _formulario(context),
                      const SizedBox(height: 16),
                      const Text(
                        'Versión $versionApp',
                        textAlign: TextAlign.center,
                        style: TextStyle(color: _azulSuave, fontSize: 12),
                      ),
                    ],
                  ),
                ),
              ),
            ),
          ),
        ),
      ),
    );
  }

  Widget _formulario(BuildContext context) {
    return ShadCard(
      title: const Text('Iniciar sesión'),
      description: const Text('Use su usuario y clave del ERP'),
      child: AutofillGroup(
        child: Column(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            const SizedBox(height: 20),
            ShadInputFormField(
              id: 'usuario',
              controller: _usuarioController,
              readOnly: _cargando,
              label: const Text('Usuario'),
              leading: const Icon(LucideIcons.user),
              onChanged: _alEditar,
              textInputAction: TextInputAction.next,
              autofillHints: const [AutofillHints.username],
              // Un usuario no es una palabra del diccionario: el corrector lo cambiaba al escribir.
              autocorrect: false,
              enableSuggestions: false,
            ),
            const SizedBox(height: 14),
            ShadInputFormField(
              id: 'clave',
              controller: _claveController,
              readOnly: _cargando,
              label: const Text('Clave'),
              obscureText: _ocultarClave,
              leading: const Icon(LucideIcons.lock),
              trailing: SizedBox.square(
                dimension: 24,
                child: OverflowBox(
                  maxWidth: 32,
                  maxHeight: 32,
                  child: ShadIconButton.ghost(
                    iconSize: 18,
                    padding: const EdgeInsets.all(2),
                    icon: Icon(_ocultarClave ? LucideIcons.eye : LucideIcons.eyeOff),
                    onPressed: () => setState(() => _ocultarClave = !_ocultarClave),
                  ),
                ),
              ),
              onChanged: _alEditar,
              textInputAction: TextInputAction.done,
              autofillHints: const [AutofillHints.password],
              onSubmitted: (_) => _entrar(),
            ),
            _avisoDeError(),
            const SizedBox(height: 20),
            ShadButton(
              onPressed: _cargando ? null : _entrar,
              leading: _cargando
                  ? SizedBox.square(
                      dimension: 16,
                      child: CircularProgressIndicator(
                        strokeWidth: 2,
                        color: ShadTheme.of(context).colorScheme.primaryForeground,
                      ),
                    )
                  : null,
              child: Text(_cargando ? 'Ingresando…' : 'Ingresar'),
            ),
            const SizedBox(height: 4),
            ShadButton.link(
              onPressed: _cargando
                  ? null
                  : () => Navigator.of(context).push(
                        MaterialPageRoute(
                          builder: (_) => RecuperarClaveScreen(
                            usuarioInicial: _usuarioController.text.trim(),
                          ),
                        ),
                      ),
              child: const Text('¿Olvidaste tu clave?'),
            ),
          ],
        ),
      ),
    );
  }

  /// Los lectores de pantalla lo anuncian al aparecer.
  Widget _avisoDeError() {
    final error = _error;
    if (error == null) return const SizedBox.shrink();
    return Padding(
      padding: const EdgeInsets.only(top: 12),
      child: Semantics(
        liveRegion: true,
        container: true,
        child: ShadAlert.destructive(
          icon: const Icon(LucideIcons.circleAlert),
          title: const Text('No se pudo ingresar'),
          description: Text(error),
        ),
      ),
    );
  }
}

const _azulSuave = Color(0xFFBFDBFE);

class _Marca extends StatelessWidget {
  const _Marca();

  @override
  Widget build(BuildContext context) {
    return const Column(
      mainAxisSize: MainAxisSize.min,
      children: [
        NexoLogo(size: 84),
        SizedBox(height: 16),
        Text(
          'NexoERP',
          textAlign: TextAlign.center,
          style: TextStyle(color: Colors.white, fontSize: 28, fontWeight: FontWeight.w700),
        ),
        Text(
          'Vendedores',
          textAlign: TextAlign.center,
          style: TextStyle(color: _azulSuave, fontSize: 16, letterSpacing: 1.2),
        ),
      ],
    );
  }
}
