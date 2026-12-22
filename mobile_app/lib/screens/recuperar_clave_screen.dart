import 'package:material_ui/material_ui.dart';
import 'package:shadcn_ui/shadcn_ui.dart';
import 'package:provider/provider.dart';

import '../services/api_client.dart';
import '../services/session.dart';
import '../theme.dart';
import '../widgets/comunes.dart';

class RecuperarClaveScreen extends StatefulWidget {
  const RecuperarClaveScreen({super.key, this.usuarioInicial = ''});

  final String usuarioInicial;

  @override
  State<RecuperarClaveScreen> createState() => _RecuperarClaveScreenState();
}

class _RecuperarClaveScreenState extends State<RecuperarClaveScreen> {
  final _usuarioController = TextEditingController();
  final _codigoController = TextEditingController();
  final _claveController = TextEditingController();
  final _confirmarController = TextEditingController();

  int _paso = 0;
  bool _ocultarClave = true;
  bool _cargando = false;
  String? _error;
  String? _mensaje;

  @override
  void initState() {
    super.initState();
    _usuarioController.text = widget.usuarioInicial;
  }

  @override
  void dispose() {
    _usuarioController.dispose();
    _codigoController.dispose();
    _claveController.dispose();
    _confirmarController.dispose();
    super.dispose();
  }

  ApiClient get _api => context.read<Session>().api;

  Future<void> _enviarCodigo() async {
    final usuario = _usuarioController.text.trim();
    if (usuario.isEmpty) {
      setState(() => _error = 'Ingrese el nombre de usuario.');
      return;
    }
    setState(() {
      _cargando = true;
      _error = null;
    });
    try {
      final response = await _api.solicitarRecuperarClave(usuario);
      if (!mounted) return;
      setState(() {
        _paso = 1;
        _mensaje = response['mensaje']?.toString();
      });
    } on ApiException catch (error) {
      setState(() => _error = error.message);
    } catch (_) {
      setState(() => _error = 'No se pudo enviar el código. Intente nuevamente más tarde.');
    } finally {
      if (mounted) setState(() => _cargando = false);
    }
  }

  Future<void> _cambiarClave() async {
    final codigo = _codigoController.text.trim();
    final clave = _claveController.text;
    if (codigo.isEmpty) {
      setState(() => _error = 'Ingrese el código recibido.');
      return;
    }
    if (clave != _confirmarController.text) {
      setState(() => _error = 'Las claves no coinciden.');
      return;
    }
    setState(() {
      _cargando = true;
      _error = null;
    });
    try {
      await _api.verificarRecuperarClave(
        _usuarioController.text.trim(),
        codigo,
        clave,
      );
      if (!mounted) return;
      avisar(context, 'Clave actualizada. Ya puede iniciar sesión.');
      Navigator.of(context).pop();
    } on ApiException catch (error) {
      setState(() => _error = error.message);
    } catch (_) {
      setState(() => _error = 'Ocurrió un error inesperado. Intente nuevamente.');
    } finally {
      if (mounted) setState(() => _cargando = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(title: const Text('Recuperar clave')),
      body: SafeArea(
        child: Center(
          child: SingleChildScrollView(
            padding: const EdgeInsets.all(24),
            child: ConstrainedBox(
              constraints: const BoxConstraints(maxWidth: 420),
              child: ShadCard(
                padding: const EdgeInsets.all(24),
                child: _paso == 0 ? _buildPasoSolicitud() : _buildPasoVerificacion(),
              ),
            ),
          ),
        ),
      ),
    );
  }

  Widget _girando() => const SizedBox(
        width: 18,
        height: 18,
        child: CircularProgressIndicator(strokeWidth: 2, color: Colors.white),
      );

  Widget _buildPasoSolicitud() {
    return Column(
      mainAxisSize: MainAxisSize.min,
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        const Icon(LucideIcons.key, size: 48, color: NexoColors.primary),
        const SizedBox(height: 12),
        Text(
          'Recuperar clave',
          textAlign: TextAlign.center,
          style: ShadTheme.of(context).textTheme.h4,
        ),
        const SizedBox(height: 8),
        const Text(
          'Ingrese su usuario y le enviaremos un código a su correo registrado para restablecer su clave.',
          textAlign: TextAlign.center,
        ),
        const SizedBox(height: 20),
        ShadInputFormField(
          id: 'usuario',
          controller: _usuarioController,
          readOnly: _cargando,
          label: const Text('Usuario'),
          leading: const Icon(LucideIcons.user),
          textInputAction: TextInputAction.done,
          autocorrect: false,
          enableSuggestions: false,
          onSubmitted: (_) => _enviarCodigo(),
        ),
        if (_error != null) ...[
          const SizedBox(height: 12),
          ShadAlert.destructive(icon: const Icon(LucideIcons.circleAlert), description: Text(_error!)),
        ],
        const SizedBox(height: 20),
        ShadButton(
          onPressed: _cargando ? null : _enviarCodigo,
          leading: _cargando ? _girando() : const Icon(LucideIcons.send, size: 18),
          child: Text(_cargando ? 'Enviando...' : 'Enviar código al correo'),
        ),
      ],
    );
  }

  Widget _buildPasoVerificacion() {
    return Column(
      mainAxisSize: MainAxisSize.min,
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        const Icon(LucideIcons.mailCheck, size: 48, color: NexoColors.primary),
        const SizedBox(height: 12),
        Text(
          'Ingrese el código',
          textAlign: TextAlign.center,
          style: ShadTheme.of(context).textTheme.h4,
        ),
        const SizedBox(height: 8),
        Text(
          _mensaje ?? 'Revise su correo y escriba el código recibido.',
          textAlign: TextAlign.center,
        ),
        const SizedBox(height: 20),
        ShadInputFormField(
          id: 'codigo',
          controller: _codigoController,
          readOnly: _cargando,
          label: const Text('Código recibido'),
          leading: const Icon(LucideIcons.hash),
          keyboardType: TextInputType.number,
          maxLength: 6,
          autocorrect: false,
          enableSuggestions: false,
        ),
        const SizedBox(height: 12),
        const SizedBox(height: 12),
        ShadInputFormField(
          id: 'clave_nueva',
          controller: _claveController,
          readOnly: _cargando,
          label: const Text('Clave nueva'),
          leading: const Icon(LucideIcons.lock),
          obscureText: _ocultarClave,
          trailing: BotonOjo(oculta: _ocultarClave, onPressed: () => setState(() => _ocultarClave = !_ocultarClave)),
        ),
        ListenableBuilder(
          listenable: _claveController,
          builder: (context, _) => _ReglasClave(clave: _claveController.text),
        ),
        const SizedBox(height: 12),
        ShadInputFormField(
          id: 'confirmar',
          controller: _confirmarController,
          readOnly: _cargando,
          label: const Text('Confirmar clave'),
          leading: const Icon(LucideIcons.lock),
          obscureText: _ocultarClave,
          textInputAction: TextInputAction.done,
          onSubmitted: (_) => _cambiarClave(),
        ),
        if (_error != null) ...[
          const SizedBox(height: 12),
          ShadAlert.destructive(icon: const Icon(LucideIcons.circleAlert), description: Text(_error!)),
        ],
        const SizedBox(height: 20),
        ShadButton(
          onPressed: _cargando ? null : _cambiarClave,
          leading: _cargando ? _girando() : const Icon(LucideIcons.check, size: 18),
          child: Text(_cargando ? 'Verificando...' : 'Cambiar clave'),
        ),
        const SizedBox(height: 4),
        ShadButton.ghost(
          onPressed: _cargando
              ? null
              : () => setState(() {
                    _paso = 0;
                    _error = null;
                    _mensaje = null;
                  }),
          child: const Text('Atrás'),
        ),
      ],
    );
  }
}

/// Las reglas de la clave nueva, que se marcan solas mientras se escribe: el servidor las rechaza al final y no dice
/// cual faltaba de la manera en que se ve aqui.
class _ReglasClave extends StatelessWidget {
  const _ReglasClave({required this.clave});

  final String clave;

  @override
  Widget build(BuildContext context) {
    // Las mismas reglas que valida el servidor (auth.validar_password_policy); una letra con tilde no es especial.
    final reglas = [
      ('Mínimo 8 caracteres', clave.length >= 8),
      ('Una mayúscula', RegExp(r'[A-Z]').hasMatch(clave)),
      ('Una minúscula', RegExp(r'[a-z]').hasMatch(clave)),
      ('Un número', RegExp(r'\d').hasMatch(clave)),
      ('Un carácter especial', RegExp(r'[^\w\sÁÉÍÓÚÜÑáéíóúüñ]').hasMatch(clave)),
    ];
    return Padding(
      padding: const EdgeInsets.only(top: 10),
      child: Semantics(
        label: 'Reglas de la clave: ${reglas.where((r) => r.$2).length} de ${reglas.length} cumplidas',
        child: Wrap(
          spacing: 16,
          runSpacing: 4,
          children: [
            for (final (texto, cumple) in reglas)
              Row(
                mainAxisSize: MainAxisSize.min,
                children: [
                  Icon(
                    cumple ? LucideIcons.circleCheck : LucideIcons.circle,
                    size: 14,
                    color: cumple ? NexoColors.success : NexoColors.textMuted,
                  ),
                  const SizedBox(width: 4),
                  Text(
                    texto,
                    style: TextStyle(fontSize: 12, color: cumple ? NexoColors.success : NexoColors.textMuted),
                  ),
                ],
              ),
          ],
        ),
      ),
    );
  }
}
