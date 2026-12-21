import 'package:material_ui/material_ui.dart';
import 'package:provider/provider.dart';
import 'package:uuid/uuid.dart';

import '../precios.dart';
import '../services/almacen_local.dart';
import '../services/api_client.dart';
import '../services/cola_pedidos.dart';
import '../services/session.dart';
import '../theme.dart';
import '../widgets/comunes.dart';
import 'nuevo_pedido/aviso_cuenta.dart';
import 'nuevo_pedido/borrador_pedido.dart';
import 'nuevo_pedido/indicador_pasos.dart';
import 'nuevo_pedido/item_pedido.dart';
import 'nuevo_pedido/repetir_pedido.dart';
import 'nuevo_pedido/selector_busqueda.dart';
import 'nuevo_pedido/tarjeta_item.dart';

class NuevoPedidoScreen extends StatefulWidget {
  const NuevoPedidoScreen({super.key, this.cliente, this.repetir});

  /// Empezar el pedido para este cliente.
  final Map<String, dynamic>? cliente;

  /// Pedido anterior (como lo devuelve la API) cuyas lineas se copian.
  final Map<String, dynamic>? repetir;

  @override
  State<NuevoPedidoScreen> createState() => _NuevoPedidoScreenState();
}

class _NuevoPedidoScreenState extends State<NuevoPedidoScreen> {
  String _idClienteLocal = const Uuid().v4();
  final _observacionesController = TextEditingController();

  Map<String, dynamic>? _cliente;
  String _condicionPago = 'contado';
  final List<ItemPedido> _items = [];
  bool _enviando = false;
  String? _error;

  late final AlmacenLocal _borradores;
  late final String _claveBorrador;
  bool _restaurando = true;
  bool _preguntando = false; // con el aviso abierto no gira nada detras
  bool _recuperado = false;
  bool _terminado = false; // enviado o descartado: ya no se guarda nada
  Future<void> _guardado = Future.value(); // las escrituras van en orden
  final List<ItemPedido> _descartados = [];
  Map<String, dynamic>? _cuenta; // deuda y vencidas del cliente elegido
  double? _tasa; // BCV

  @override
  void initState() {
    super.initState();
    final session = context.read<Session>();
    _borradores = session.almacen;
    _claveBorrador = session.claveBorrador;
    _observacionesController.addListener(_guardarBorrador);
    _restaurar();
    _cargarTasa();
  }

  @override
  void dispose() {
    _observacionesController.dispose();
    for (final item in [..._items, ..._descartados]) {
      item.dispose();
    }
    super.dispose();
  }

  Future<void> _restaurar() async {
    var borrador = BorradorPedido.decodificar(await _borradores.leer(_claveBorrador));
    if (!mounted) return;
    final repetir = widget.repetir;
    final trae = widget.cliente != null || repetir != null;
    if (borrador != null && trae) {
      setState(() => _preguntando = true);
      if (await _reemplazarBorrador()) borrador = null;
      if (!mounted) return;
      setState(() => _preguntando = false);
    }

    if (borrador != null) {
      final guardado = borrador;
      setState(() {
        _idClienteLocal = guardado.idClienteLocal;
        _cliente = guardado.cliente;
        _condicionPago = guardado.condicionPago;
        _observacionesController.text = guardado.observaciones;
        _items.addAll(guardado.items);
        _paso = _cliente == null ? 0 : 1;
        _recuperado = true;
        _restaurando = false;
      });
      _cargarCuenta();
      await _refrescarProductos();
    } else if (repetir != null) {
      await _copiar(repetir);
    } else {
      setState(() {
        if (widget.cliente != null) {
          _cliente = widget.cliente;
          _paso = 1;
        }
        _restaurando = false;
      });
      _guardarBorrador();
      _cargarCuenta();
    }
  }

  Future<bool> _reemplazarBorrador() async {
    final reemplazar = await showDialog<bool>(
      context: context,
      barrierDismissible: false,
      builder: (context) => AlertDialog(
        title: const Text('Tiene un pedido sin enviar'),
        content: const Text('Puede seguir con ese o descartarlo y empezar el nuevo.'),
        actions: [
          TextButton(onPressed: () => Navigator.pop(context, false), child: const Text('Seguir con ese')),
          TextButton(
            style: TextButton.styleFrom(foregroundColor: NexoColors.danger),
            onPressed: () => Navigator.pop(context, true),
            child: const Text('Descartarlo'),
          ),
        ],
      ),
    );
    return reemplazar == true;
  }

  Future<void> _copiar(Map<String, dynamic> pedido) async {
    final session = context.read<Session>();
    final idCliente = pedido['cliente']?['id'] as int;
    Map<String, dynamic>? cuenta;
    Map<String, dynamic>? cliente = widget.cliente;
    try {
      cuenta = await session.api.cuentaCliente(idCliente);
      cliente = cuenta['cliente'] as Map<String, dynamic>?;
    } on ApiException {
      // sin senal: el cliente se busca en la copia del telefono
      try {
        final data = await session.catalogo.clientes(buscar: pedido['cliente']?['nombre']?.toString() ?? '');
        for (final otro in (data['items'] as List<dynamic>).cast<Map<String, dynamic>>()) {
          if (otro['id_cliente'] == idCliente) cliente = otro;
        }
      } on ApiException {
        cliente = null;
      }
    }
    final lineas = await lineasDe(pedido, session.catalogo);
    if (!mounted) {
      for (final item in lineas.items) {
        item.dispose();
      }
      return;
    }
    setState(() {
      _cliente = cliente;
      _cuenta = cuenta;
      _condicionPago = 'contado';
      _items.addAll(lineas.items);
      _paso = cliente == null ? 0 : 1;
      _restaurando = false;
    });
    _guardarBorrador();
    if (lineas.omitidos > 0) {
      _aviso('${lineas.omitidos} producto(s) del pedido anterior ya no se pueden pedir');
    }
  }

  Future<void> _cargarCuenta() async {
    final id = _cliente?['id_cliente'] as int?;
    if (id == null) return;
    try {
      final cuenta = await context.read<Session>().api.cuentaCliente(id);
      if (mounted && _cliente?['id_cliente'] == id) setState(() => _cuenta = cuenta);
    } on ApiException {
      // es solo un aviso: sin el, el pedido se toma igual
    }
  }

  Future<void> _cargarTasa() async {
    try {
      final tasa = await context.read<Session>().catalogo.tasa();
      final bcv = numero(tasa['bcv']);
      if (mounted && bcv != null && bcv > 0) setState(() => _tasa = bcv);
    } on ApiException {
      // sin tasa no se muestran los bolivares
    }
  }

  /// Sin red se queda lo guardado: el servidor valida precios y stock al enviar.
  Future<void> _refrescarProductos() async {
    final catalogo = context.read<Session>().catalogo;
    for (final item in List.of(_items)) {
      try {
        final actual = await catalogo.producto(item.producto['id_producto'] as int);
        if (!mounted) return;
        if (_items.contains(item)) _actualizar(() => item.producto = actual);
      } on ApiException {
        continue;
      }
    }
  }

  void _guardarBorrador() {
    if (_restaurando || _terminado) return;
    final texto = _cliente == null && _items.isEmpty
        ? null
        : BorradorPedido(
            idClienteLocal: _idClienteLocal,
            cliente: _cliente,
            condicionPago: _condicionPago,
            observaciones: _observacionesController.text,
            items: _items,
          ).codificar();
    _guardado = _guardado.then(
      (_) => texto == null ? _borradores.borrar(_claveBorrador) : _borradores.guardar(_claveBorrador, texto),
    );
  }

  /// setState para lo que forma parte del pedido: ademas lo guarda.
  void _actualizar(VoidCallback cambio) {
    setState(cambio);
    _guardarBorrador();
  }

  Future<void> _olvidarBorrador() {
    _terminado = true;
    return _guardado = _guardado.then((_) => _borradores.borrar(_claveBorrador));
  }

  Future<void> _empezarDeNuevo() async {
    if (!await _confirmarSalida() || !mounted) return;
    _actualizar(() {
      _descartados.addAll(_items);
      _items.clear();
      _cliente = null;
      _cuenta = null;
      _condicionPago = 'contado';
      _observacionesController.clear();
      _idClienteLocal = const Uuid().v4();
      _recuperado = false;
      _error = null;
      _paso = 0;
    });
  }

  void _aviso(String texto) {
    ScaffoldMessenger.of(context)
      ..hideCurrentSnackBar()
      ..showSnackBar(SnackBar(content: Text(texto)));
  }

  Future<void> _agregarProductos() async {
    final catalogo = context.read<Session>().catalogo;
    await showModalBottomSheet<void>(
      context: context,
      isScrollControlled: true,
      builder: (_) => SelectorBusqueda(
        titulo: 'Agregar productos',
        hint: 'Código o nombre del producto',
        cargar: (buscar, pagina) => catalogo.inventario(buscar: buscar, pagina: pagina),
        onElegir: _agregarProducto,
        cuantos: () => _items.length,
        itemBuilder: (producto) {
          final disponible = numero(producto['disponible_unidades']) ?? 0;
          final yaEsta = _items.any((item) => item.producto['id_producto'] == producto['id_producto']);
          return (
            producto['nombre']?.toString() ?? '',
            '${producto['codigo'] ?? '-'} · ${disponible <= 0 ? 'Sin stock' : '${cantidad(disponible)} und disponibles'}',
            yaEsta
                ? const Icon(Icons.check_circle, color: NexoColors.success)
                : Text(
                    producto['precio_1'] == null ? 'Sin precio' : dinero(producto['precio_1']),
                    style: const TextStyle(fontWeight: FontWeight.w600),
                  ),
          );
        },
      ),
    );
  }

  /// Devuelve el motivo si el producto no se puede agregar.
  String? _agregarProducto(Map<String, dynamic> producto) {
    if (_items.any((item) => item.producto['id_producto'] == producto['id_producto'])) {
      return 'Ese producto ya está en el pedido';
    }
    if (precioDeLista(producto, 'unidad') == null) {
      return 'Ese producto no tiene precio de venta configurado';
    }
    _actualizar(() => _items.add(ItemPedido(producto)));
    return null;
  }

  void _cambiarCantidad(ItemPedido item, double delta) {
    final nueva = (item.cantidadNumero + delta).clamp(1, 99999).toDouble();
    _actualizar(() => item.cantidad.text = cantidad(nueva));
  }

  double get _total => _items.fold(0, (total, item) => total + item.total);

  double get _comision => _items.fold(0, (total, item) => total + item.comision);

  /// Mensaje si alguna linea no se puede enviar todavia (cantidad o precio libre invalidos); null si todas sirven.
  String? _problemaEnLineas() {
    for (final item in _items) {
      if (item.cantidadNumero <= 0) return 'Revise las cantidades: deben ser mayores a cero';
      if (item.esLibre && item.precio <= 0) return 'Escriba el precio de ${item.producto['nombre']}';
    }
    return null;
  }

  Future<void> _enviar() async {
    if (_cliente == null) {
      _aviso('Seleccione un cliente');
      return;
    }
    if (_items.isEmpty) {
      _aviso('Agregue al menos un producto');
      return;
    }
    final problema = _problemaEnLineas();
    if (problema != null) {
      _aviso(problema);
      return;
    }
    for (final item in _items) {
      if (item.tipoVenta == 'bulto' && unidadesPorCaja(item.producto) == null) {
        _aviso('${item.producto['nombre']} no tiene caja configurada: pídalo por unidad');
        return;
      }
    }

    setState(() {
      _enviando = true;
      _error = null;
    });
    final api = context.read<Session>().api;
    final body = _cuerpo();
    try {
      await _guardado;
      await api.crearPedido(body);
      await _olvidarBorrador();
      if (!mounted) return;
      _aviso('Pedido enviado correctamente');
      Navigator.of(context).pop(true);
    } on ApiException catch (error) {
      if (error.statusCode == 409) {
        await _avisarYaEnviado(error.message);
      } else if (error.statusCode == null && mounted) {
        await _ofrecerGuardar(body, error.message);
      } else if (mounted) {
        setState(() => _error = error.message);
      }
    } catch (error) {
      if (mounted) setState(() => _error = error.toString());
    } finally {
      if (mounted) setState(() => _enviando = false);
    }
  }

  Map<String, dynamic> _cuerpo() => {
        'id_cliente': _cliente!['id_cliente'],
        'condicion_pago': _condicionPago,
        'observaciones':
            _observacionesController.text.trim().isEmpty ? null : _observacionesController.text.trim(),
        'id_cliente_local': _idClienteLocal,
        'items': _items
            .map(
              (item) => {
                'id_producto': item.producto['id_producto'],
                'cantidad': item.cantidad.text.replaceAll(',', '.'),
                'tipo_venta': item.tipoVenta,
                // Con un nivel de la lista el servidor pone el precio; solo el libre viaja.
                'nivel_precio': item.nivelPrecio,
                if (item.esLibre) 'precio_unitario': item.precio.toStringAsFixed(2),
              },
            )
            .toList(),
      };

  /// Sin conexion: el pedido puede quedar en el telefono y enviarse solo cuando vuelva la senal.
  Future<void> _ofrecerGuardar(Map<String, dynamic> body, String mensaje) async {
    setState(() => _enviando = false);
    final guardar = await showDialog<bool>(
      context: context,
      builder: (context) => AlertDialog(
        title: const Text('No se pudo enviar'),
        content: Text(
          '$mensaje\n\nPuede guardarlo para que se envíe cuando haya señal. El precio y el stock se confirman al '
          'enviarlo.',
        ),
        actions: [
          TextButton(onPressed: () => Navigator.pop(context, false), child: const Text('Seguir aquí')),
          TextButton(onPressed: () => Navigator.pop(context, true), child: const Text('Guardar y enviar luego')),
        ],
      ),
    );
    if (guardar != true || !mounted) {
      if (mounted) setState(() => _error = mensaje);
      return;
    }
    await context.read<Session>().pendientes.agregar(
          PedidoPendiente(cuerpo: body, cliente: _cliente!['nombre']?.toString() ?? '', total: _total),
        );
    await _olvidarBorrador();
    if (!mounted) return;
    _aviso('Pedido guardado: se enviará cuando haya señal');
    Navigator.of(context).pop(true);
  }

  /// El servidor ya tenia este pedido y lo que se envio ahora es distinto: nada de lo nuevo se guardo.
  Future<void> _avisarYaEnviado(String mensaje) async {
    await _olvidarBorrador();
    if (!mounted) return;
    setState(() => _enviando = false); // detras del aviso el boton no debe seguir girando
    await showDialog<void>(
      context: context,
      barrierDismissible: false,
      builder: (context) => AlertDialog(
        title: const Text('Ese pedido ya había llegado'),
        content: Text(mensaje),
        actions: [
          TextButton(onPressed: () => Navigator.pop(context), child: const Text('Ver mis pedidos')),
        ],
      ),
    );
    if (mounted) Navigator.of(context).pop(true);
  }

  static const _pasos = ['Cliente', 'Productos', 'Confirmar'];

  int _paso = 0;
  String _buscarCliente = '';

  void _irA(int paso) {
    FocusScope.of(context).unfocus();
    if (paso >= 1 && _cliente == null) {
      _aviso('Seleccione un cliente');
      return;
    }
    if (paso >= 2) {
      if (_items.isEmpty) {
        _aviso('Agregue al menos un producto');
        return;
      }
      final problema = _problemaEnLineas();
      if (problema != null) {
        _aviso(problema);
        return;
      }
    }
    setState(() => _paso = paso);
  }

  Future<bool> _confirmarSalida() async {
    if (_cliente == null && _items.isEmpty) return true;
    final salir = await showDialog<bool>(
      context: context,
      builder: (context) => AlertDialog(
        title: const Text('¿Descartar el pedido?'),
        content: const Text('Se pierde el cliente y los productos que eligió.'),
        actions: [
          TextButton(onPressed: () => Navigator.pop(context, false), child: const Text('Seguir editando')),
          TextButton(
            style: TextButton.styleFrom(foregroundColor: NexoColors.danger),
            onPressed: () => Navigator.pop(context, true),
            child: const Text('Descartar'),
          ),
        ],
      ),
    );
    return salir == true;
  }

  @override
  Widget build(BuildContext context) {
    final Widget contenido = switch (_paso) {
      0 => _pasoCliente(),
      1 => _pasoProductos(),
      _ => _pasoConfirmar(),
    };
    return PopScope(
      canPop: _paso == 0 && _cliente == null && _items.isEmpty,
      onPopInvokedWithResult: (didPop, _) async {
        if (didPop) return;
        if (_paso > 0) {
          setState(() => _paso -= 1);
          return;
        }
        if (await _confirmarSalida() && context.mounted) {
          await _olvidarBorrador();
          if (context.mounted) Navigator.of(context).pop();
        }
      },
      child: Scaffold(
        appBar: AppBar(title: const Text('Nuevo pedido')),
        body: _restaurando
            ? Center(child: _preguntando ? const SizedBox.shrink() : const CircularProgressIndicator())
            : Column(
          children: [
            if (_recuperado) _avisoRecuperado(),
            IndicadorPasos(pasos: _pasos, actual: _paso, onTap: (paso) => paso < _paso ? _irA(paso) : null),
            Expanded(
              child: AnimatedSwitcher(
                duration: const Duration(milliseconds: 220),
                transitionBuilder: (child, animacion) => FadeTransition(
                  opacity: animacion,
                  child: SlideTransition(
                    position: Tween(begin: const Offset(0.04, 0), end: Offset.zero).animate(animacion),
                    child: child,
                  ),
                ),
                child: KeyedSubtree(key: ValueKey(_paso), child: contenido),
              ),
            ),
          ],
        ),
        bottomNavigationBar: _paso == 0 ? null : _barraInferior(),
      ),
    );
  }

  Widget _avisoRecuperado() {
    return Container(
      color: NexoColors.blueLight,
      padding: const EdgeInsets.fromLTRB(16, 4, 8, 4),
      child: Row(
        children: [
          const Icon(Icons.restore, size: 20, color: NexoColors.primary),
          const SizedBox(width: 8),
          const Expanded(child: Text('Se recuperó el pedido sin enviar', style: TextStyle(fontSize: 13))),
          TextButton(onPressed: _enviando ? null : _empezarDeNuevo, child: const Text('Empezar de nuevo')),
        ],
      ),
    );
  }

  Widget _pasoCliente() {
    final catalogo = context.read<Session>().catalogo;
    return Column(
      children: [
        Padding(
          padding: const EdgeInsets.fromLTRB(12, 4, 12, 8),
          child: CampoBusqueda(
            hint: 'Buscar cliente por nombre, código o RIF',
            onBuscar: (texto) => setState(() => _buscarCliente = texto),
          ),
        ),
        Expanded(
          child: ListaPaginada(
            filtro: _buscarCliente,
            vacio: 'Ningún cliente coincide',
            iconoVacio: Icons.people_outline,
            padding: const EdgeInsets.fromLTRB(12, 4, 12, 24),
            cargar: (pagina) => catalogo.clientes(buscar: _buscarCliente, pagina: pagina),
            itemBuilder: (context, cliente) {
              final elegido = _cliente?['id_cliente'] == cliente['id_cliente'];
              return TarjetaLista(
                icono: IconoTarjeta(
                  elegido ? Icons.check : Icons.storefront_outlined,
                  color: elegido ? Colors.white : NexoColors.primary,
                  fondo: elegido ? NexoColors.primary : NexoColors.blueLight,
                ),
                titulo: cliente['nombre']?.toString() ?? '',
                subtitulo: Text('${cliente['identificacion'] ?? '-'} · ${cliente['telefono'] ?? 'Sin teléfono'}'),
                trailing: const Icon(Icons.chevron_right, color: NexoColors.textLight),
                onTap: () {
                  _actualizar(() {
                    if (_cliente?['id_cliente'] != cliente['id_cliente']) _cuenta = null;
                    _cliente = cliente;
                    if ((cliente['condicion_credito'] ?? 0) == 0) _condicionPago = 'contado';
                  });
                  _cargarCuenta();
                  _irA(1);
                },
              );
            },
          ),
        ),
      ],
    );
  }

  Widget _tarjetaCliente() {
    final cliente = _cliente!;
    return Card(
      clipBehavior: Clip.antiAlias,
      child: InkWell(
        onTap: () => _irA(0),
        child: Padding(
          padding: const EdgeInsets.all(14),
          child: Row(
            children: [
              const IconoTarjeta(Icons.storefront_outlined),
              const SizedBox(width: 12),
              Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Text(
                      cliente['nombre']?.toString() ?? '',
                      style: const TextStyle(fontWeight: FontWeight.w600, fontSize: 15),
                    ),
                    const SizedBox(height: 2),
                    Text(
                      '${cliente['identificacion'] ?? '-'} · ${cliente['telefono'] ?? 'Sin teléfono'}',
                      style: const TextStyle(color: NexoColors.textMuted, fontSize: 13),
                    ),
                  ],
                ),
              ),
              const Text('Cambiar', style: TextStyle(color: NexoColors.primaryLight, fontWeight: FontWeight.w600)),
            ],
          ),
        ),
      ),
    );
  }

  Widget _pasoProductos() {
    return ListView(
      padding: const EdgeInsets.fromLTRB(12, 0, 12, 24),
      children: [
        AvisoCuenta(cuenta: _cuenta, total: _total, aCredito: _condicionPago == 'credito'),
        TituloSeccion(
            'Productos${_items.isEmpty ? '' : ' (${_items.length})'}',
            trailing: TextButton.icon(
              onPressed: _agregarProductos,
              icon: const Icon(Icons.add, size: 18),
              label: const Text('Agregar'),
            ),
          ),
          if (_items.isEmpty)
            Card(
              clipBehavior: Clip.antiAlias,
              child: InkWell(
                onTap: _agregarProductos,
                child: const Padding(
                  padding: EdgeInsets.symmetric(vertical: 28),
                  child: Column(
                    children: [
                      Icon(Icons.add_shopping_cart, size: 36, color: NexoColors.textLight),
                      SizedBox(height: 8),
                      Text('Toque para agregar productos', style: TextStyle(color: NexoColors.textMuted)),
                    ],
                  ),
                ),
              ),
            )
          else
            for (final item in _items) ...[
              TarjetaItem(
                item: item,
                onMenos: () => _cambiarCantidad(item, -1),
                onMas: () => _cambiarCantidad(item, 1),
                onCambio: () => _actualizar(() {}),
                onTipo: (tipo) => _actualizar(() {
                  item.tipoVenta = tipo;
                  // Un libre escrito por caja no vale por unidad (ni al reves): se vuelve a partir del precio 1.
                  if (item.esLibre) item.precargarLibre();
                }),
                onNivel: (nivel) => _actualizar(() {
                  if (nivel == nivelLibre && !item.esLibre) item.precargarLibre();
                  item.nivelPrecio = nivel;
                }),
                onQuitar: () {
                  _actualizar(() => _items.remove(item));
                  WidgetsBinding.instance.addPostFrameCallback((_) => item.dispose());
                },
              ),
              const SizedBox(height: 8),
            ],
      ],
    );
  }

  Widget _pasoConfirmar() {
    final aCredito = ((_cliente?['condicion_credito'] ?? 0) as num) > 0;
    return ListView(
      padding: const EdgeInsets.fromLTRB(12, 0, 12, 24),
      children: [
        const TituloSeccion('Cliente'),
        _tarjetaCliente(),
        TituloSeccion(
          'Productos (${_items.length})',
          trailing: TextButton(onPressed: () => _irA(1), child: const Text('Editar')),
        ),
        Card(
          child: Column(
            children: [
              for (var i = 0; i < _items.length; i++) ...[
                if (i > 0) const Divider(indent: 16, endIndent: 16),
                ListTile(
                  dense: true,
                  title: Text(
                    _items[i].producto['nombre']?.toString() ?? '',
                    style: const TextStyle(fontWeight: FontWeight.w500, fontSize: 14),
                  ),
                  subtitle: Text(
                    '${cantidad(_items[i].cantidadNumero)} ${_items[i].tipoVenta == 'bulto' ? 'caja(s)' : 'und'}'
                    ' × ${dinero(_items[i].precio)} · ${_items[i].etiquetaPrecio}',
                  ),
                  trailing: Text(dinero(_items[i].total), style: const TextStyle(fontWeight: FontWeight.w600)),
                ),
              ],
            ],
          ),
        ),
        if (_comision > 0 || _items.any((item) => item.bajoLista))
          Card(
            margin: const EdgeInsets.only(top: 8),
            child: Padding(
              padding: const EdgeInsets.all(14),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: [
                  if (_comision > 0) FilaDato.texto('Comisión estimada', dinero(_comision), destacado: true),
                  if (_items.any((item) => item.bajoLista))
                    const AvisoPrecio(
                      icono: Icons.verified_user_outlined,
                      texto: 'Hay productos bajo el precio 1: al facturar, la oficina necesita autorización '
                          'de un supervisor y esas líneas no generan comisión.',
                      color: NexoColors.warning,
                    ),
                ],
              ),
            ),
          ),
        const TituloSeccion('Condición de pago'),
        SegmentedButton<String>(
          segments: [
            const ButtonSegment(value: 'contado', label: Text('Contado'), icon: Icon(Icons.payments_outlined)),
            ButtonSegment(
              value: 'credito',
              label: const Text('Crédito'),
              icon: const Icon(Icons.schedule),
              enabled: aCredito,
            ),
          ],
          selected: {_condicionPago},
          onSelectionChanged: (valor) => _actualizar(() => _condicionPago = valor.first),
        ),
        if (!aCredito)
          const Padding(
            padding: EdgeInsets.fromLTRB(4, 6, 4, 0),
            child: Text(
              'Este cliente no tiene días de crédito: solo contado.',
              style: TextStyle(color: NexoColors.textMuted, fontSize: 12),
            ),
          ),
        AvisoCuenta(cuenta: _cuenta, total: _total, aCredito: _condicionPago == 'credito'),
        const TituloSeccion('Observaciones'),
        TextField(
          controller: _observacionesController,
          maxLines: 3,
          maxLength: 255,
          decoration: const InputDecoration(hintText: 'Opcional'),
        ),
        if (_error != null)
          Container(
            margin: const EdgeInsets.only(top: 8),
            padding: const EdgeInsets.all(12),
            decoration: BoxDecoration(color: NexoColors.dangerBg, borderRadius: BorderRadius.circular(10)),
            child: Row(
              children: [
                const Icon(Icons.error_outline, color: NexoColors.danger),
                const SizedBox(width: 8),
                Expanded(child: Text(_error!, style: const TextStyle(color: NexoColors.danger))),
              ],
            ),
          ),
      ],
    );
  }

  Widget _barraInferior() {
    final ultimo = _paso == _pasos.length - 1;
    return SafeArea(
      child: Container(
        padding: const EdgeInsets.fromLTRB(16, 10, 16, 12),
        decoration: const BoxDecoration(
          color: NexoColors.cardBg,
          border: Border(top: BorderSide(color: NexoColors.borderSoft)),
        ),
        child: Row(
          children: [
            Column(
              mainAxisSize: MainAxisSize.min,
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                const Text('Total estimado', style: TextStyle(color: NexoColors.textMuted, fontSize: 12)),
                Text(
                  dinero(_total),
                  style: const TextStyle(fontSize: 20, fontWeight: FontWeight.w700, color: NexoColors.textDark),
                ),
                if (_tasa != null)
                  Text(
                    '${bolivares(_total * _tasa!)} a BCV',
                    style: const TextStyle(color: NexoColors.textMuted, fontSize: 12),
                  ),
              ],
            ),
            const SizedBox(width: 16),
            Expanded(
              child: ultimo
                  ? FilledButton.icon(
                      onPressed: _enviando ? null : _enviar,
                      icon: _enviando
                          ? const SizedBox(
                              width: 18,
                              height: 18,
                              child: CircularProgressIndicator(strokeWidth: 2, color: Colors.white),
                            )
                          : const Icon(Icons.send),
                      label: Text(_enviando ? 'Enviando...' : 'Enviar pedido'),
                    )
                  : FilledButton.icon(
                      onPressed: () => _irA(_paso + 1),
                      iconAlignment: IconAlignment.end,
                      icon: const Icon(Icons.arrow_forward),
                      label: const Text('Continuar'),
                    ),
            ),
          ],
        ),
      ),
    );
  }
}
