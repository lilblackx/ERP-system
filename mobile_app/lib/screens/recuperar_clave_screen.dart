import 'package:material_ui/material_ui.dart';
import 'package:provider/provider.dart';

import '../services/api_client.dart';
import '../services/session.dart';
import '../theme.dart';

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
      setState(() => _error =
          'No se pudo enviar el código. Intente nuevamente más tarde.');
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
      ScaffoldMessenger.of(context).showSnackBar(
        const SnackBar(
            content: Text('Clave actualizada. Ya puede iniciar sesión.')),
      );
      Navigator.of(context).pop();
    } on ApiException catch (error) {
      setState(() => _error = error.message);
    } catch (_) {
      setState(
          () => _error = 'Ocurrió un error inesperado. Intente nuevamente.');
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
              child: Card(
                child: Padding(
                  padding: const EdgeInsets.all(24),
                  child: _paso == 0
                      ? _buildPasoSolicitud()
                      : _buildPasoVerificacion(),
                ),
              ),
            ),
          ),
        ),
      ),
    );
  }

  Widget _buildPasoSolicitud() {
    return Column(
      mainAxisSize: MainAxisSize.min,
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        const Icon(Icons.vpn_key_outlined, size: 48, color: NexoColors.primary),
        const SizedBox(height: 12),
        Text(
          'Recuperar clave',
          textAlign: TextAlign.center,
          style: Theme.of(context).textTheme.titleLarge,
        ),
        const SizedBox(height: 8),
        const Text(
          'Ingrese su usuario y le enviaremos un código a su correo registrado para restablecer su clave.',
          textAlign: TextAlign.center,
        ),
        const SizedBox(height: 20),
        TextField(
          controller: _usuarioController,
          textInputAction: TextInputAction.done,
          onSubmitted: (_) => _enviarCodigo(),
          decoration: const InputDecoration(
            labelText: 'Usuario',
            prefixIcon: Icon(Icons.person_outline),
          ),
        ),
        if (_error != null) ...[
          const SizedBox(height: 12),
          Text(_error!,
              style: TextStyle(color: Theme.of(context).colorScheme.error)),
        ],
        const SizedBox(height: 20),
        FilledButton.icon(
          onPressed: _cargando ? null : _enviarCodigo,
          icon: _cargando
              ? const SizedBox(
                  width: 18,
                  height: 18,
                  child: CircularProgressIndicator(strokeWidth: 2))
              : const Icon(Icons.send_outlined),
          label: Text(_cargando ? 'Enviando...' : 'Enviar código al correo'),
        ),
      ],
    );
  }

  Widget _buildPasoVerificacion() {
    return Column(
      mainAxisSize: MainAxisSize.min,
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        const Icon(Icons.mark_email_read_outlined,
            size: 48, color: NexoColors.primary),
        const SizedBox(height: 12),
        Text(
          'Ingrese el código',
          textAlign: TextAlign.center,
          style: Theme.of(context).textTheme.titleLarge,
        ),
        const SizedBox(height: 8),
        Text(
          _mensaje ?? 'Revise su correo y escriba el código recibido.',
          textAlign: TextAlign.center,
        ),
        const SizedBox(height: 20),
        TextField(
          controller: _codigoController,
          keyboardType: TextInputType.number,
          maxLength: 6,
          decoration: const InputDecoration(
            labelText: 'Código recibido',
            prefixIcon: Icon(Icons.pin_outlined),
            counterText: '',
          ),
        ),
        const SizedBox(height: 12),
        const Text(
          'La clave nueva debe tener mínimo 8 caracteres, con al menos una mayúscula, una minúscula, un número y un carácter especial.',
          style: TextStyle(fontSize: 12),
        ),
        const SizedBox(height: 12),
        TextField(
          controller: _claveController,
          obscureText: true,
          decoration: const InputDecoration(
            labelText: 'Clave nueva',
            prefixIcon: Icon(Icons.lock_outline),
          ),
        ),
        const SizedBox(height: 12),
        TextField(
          controller: _confirmarController,
          obscureText: true,
          textInputAction: TextInputAction.done,
          onSubmitted: (_) => _cambiarClave(),
          decoration: const InputDecoration(
            labelText: 'Confirmar clave',
            prefixIcon: Icon(Icons.lock_outline),
          ),
        ),
        if (_error != null) ...[
          const SizedBox(height: 12),
          Text(_error!,
              style: TextStyle(color: Theme.of(context).colorScheme.error)),
        ],
        const SizedBox(height: 20),
        FilledButton.icon(
          onPressed: _cargando ? null : _cambiarClave,
          icon: _cargando
              ? const SizedBox(
                  width: 18,
                  height: 18,
                  child: CircularProgressIndicator(strokeWidth: 2))
              : const Icon(Icons.check),
          label: Text(_cargando ? 'Verificando...' : 'Cambiar clave'),
        ),
        TextButton(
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
