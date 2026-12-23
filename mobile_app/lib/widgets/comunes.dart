import 'dart:async';

import 'package:material_ui/material_ui.dart';
import 'package:shadcn_ui/shadcn_ui.dart';

import '../precios.dart';
import '../theme.dart';

/// Monto con dos decimales y separador de miles: 1234.5 -> "$1,234.50".
String dinero(Object? valor) {
  final n = numero(valor) ?? 0;
  final partes = n.abs().toStringAsFixed(2).split('.');
  final entero = partes[0].replaceAllMapped(RegExp(r'\B(?=(\d{3})+(?!\d))'), (_) => ',');
  return '${n < 0 ? '-' : ''}\$$entero.${partes[1]}';
}

/// Bolivares con el mismo formato: 1234.5 -> "Bs 1,234.50".
String bolivares(Object? valor) => 'Bs ${dinero(valor).replaceFirst(r'$', '')}';

/// Cantidad sin decimales sobrantes: 12.00 -> "12", 2.50 -> "2.5".
String cantidad(Object? valor) {
  final n = numero(valor) ?? 0;
  if (n == n.roundToDouble()) return n.toStringAsFixed(0);
  return n.toStringAsFixed(2).replaceFirst(RegExp(r'0+$'), '');
}

/// "5 unidades", "1 caja": la cantidad de una linea con su unidad en singular o plural. El API manda `unidad` o `bulto`.
String cantidadConUnidad(Object? valor, Object? tipoVenta) {
  final uno = (numero(valor) ?? 0) == 1;
  final nombre = tipoVenta == 'bulto' ? (uno ? 'caja' : 'cajas') : (uno ? 'unidad' : 'unidades');
  return '${cantidad(valor)} $nombre';
}

/// Condicion de pago del API (`contado`, `credito`) para mostrarla: "Contado", "Crédito".
String condicionDePago(Object? valor) => switch (valor?.toString().toLowerCase()) {
      'contado' => 'Contado',
      'credito' => 'Crédito',
      final otro? when otro.isNotEmpty => otro[0].toUpperCase() + otro.substring(1),
      _ => '-',
    };

/// Fecha ISO del API ("2026-12-07T14:35:00") a "07/12/2026 14:35".
String fecha(Object? valor) {
  final d = DateTime.tryParse(valor?.toString() ?? '');
  if (d == null) return valor?.toString() ?? '-';
  String dos(int v) => v.toString().padLeft(2, '0');
  final hora = (d.hour == 0 && d.minute == 0) ? '' : ' ${dos(d.hour)}:${dos(d.minute)}';
  return '${dos(d.day)}/${dos(d.month)}/${d.year}$hora';
}

/// Logo de Nexo (el mismo PNG de la app de escritorio).
class NexoLogo extends StatelessWidget {
  const NexoLogo({super.key, this.size = 72});

  final double size;

  @override
  Widget build(BuildContext context) {
    return ClipRRect(
      borderRadius: BorderRadius.circular(size * 0.22),
      child: Image.asset('assets/logo.png', width: size, height: size, filterQuality: FilterQuality.medium),
    );
  }
}

/// Chip de estado con los colores de la app de escritorio.
class EstadoChip extends StatelessWidget {
  const EstadoChip(this.estado, {super.key});

  final String? estado;

  static (Color, Color) colores(String estado) {
    final e = estado.toUpperCase();
    if (e.contains('ANUL') || e.contains('RECHAZ')) return (NexoColors.danger, NexoColors.dangerBg);
    if (e.contains('VENC') || e.contains('PENDIENTE') || e.contains('PARCIAL')) {
      return (NexoColors.warning, NexoColors.warningBg);
    }
    if (e.contains('PAGAD') || e.contains('FACTURAD') || e.contains('APROBAD') || e.contains('COBRAD')) {
      return (NexoColors.success, NexoColors.successBg);
    }
    if (e.contains('ENVIAD') || e.contains('EMITID')) return (NexoColors.info, NexoColors.infoBg);
    return (NexoColors.textMedium, NexoColors.fieldBg);
  }

  @override
  Widget build(BuildContext context) {
    final texto = (estado ?? '-').trim();
    final (fg, bg) = colores(texto);
    final etiqueta = texto.isEmpty ? '-' : texto[0].toUpperCase() + texto.substring(1).toLowerCase();
    return ShadBadge.secondary(
      backgroundColor: bg,
      hoverBackgroundColor: bg,
      foregroundColor: fg,
      child: Text(etiqueta),
    );
  }
}

/// Fila "etiqueta ........ valor" para tarjetas de detalle.
class FilaDato extends StatelessWidget {
  const FilaDato(this.etiqueta, this.valor, {super.key, this.destacado = false});

  final String etiqueta;
  final Widget valor;
  final bool destacado;

  FilaDato.texto(String etiqueta, Object? texto, {Key? key, bool destacado = false})
      : this(etiqueta, Text(texto?.toString() ?? '-', textAlign: TextAlign.end), key: key, destacado: destacado);

  @override
  Widget build(BuildContext context) {
    return Padding(
      padding: const EdgeInsets.symmetric(vertical: 6),
      child: Row(
        crossAxisAlignment: CrossAxisAlignment.center,
        children: [
          Text(etiqueta, style: const TextStyle(color: NexoColors.textMuted)),
          const SizedBox(width: 16),
          Expanded(
            child: Align(
              alignment: Alignment.centerRight,
              child: DefaultTextStyle.merge(
                style: TextStyle(
                  color: NexoColors.textDark,
                  fontWeight: destacado ? FontWeight.w700 : FontWeight.w500,
                  fontSize: destacado ? 18 : 14,
                ),
                child: valor,
              ),
            ),
          ),
        ],
      ),
    );
  }
}

/// Titulo de seccion en mayusculas pequenas, como los encabezados de grupo del escritorio.
class TituloSeccion extends StatelessWidget {
  const TituloSeccion(this.texto, {super.key, this.trailing});

  final String texto;
  final Widget? trailing;

  @override
  Widget build(BuildContext context) {
    return Padding(
      padding: const EdgeInsets.fromLTRB(4, 20, 4, 8),
      child: Row(
        children: [
          Expanded(
            child: Text(
              texto.toUpperCase(),
              style: const TextStyle(
                fontSize: 12,
                letterSpacing: 0.8,
                fontWeight: FontWeight.w700,
                color: NexoColors.textMuted,
              ),
            ),
          ),
          if (trailing != null) trailing!,
        ],
      ),
    );
  }
}

/// Icono redondeado de color suave para el inicio de una tarjeta de lista.
class IconoTarjeta extends StatelessWidget {
  const IconoTarjeta(this.icono, {super.key, this.color = NexoColors.primary, this.fondo = NexoColors.blueLight});

  final IconData icono;
  final Color color;
  final Color fondo;

  @override
  Widget build(BuildContext context) {
    return Container(
      width: 42,
      height: 42,
      decoration: BoxDecoration(color: fondo, borderRadius: BorderRadius.circular(10)),
      child: Icon(icono, color: color, size: 22),
    );
  }
}

/// Fila de una lista dentro de una tarjeta: icono, titulo, detalle y un valor a la derecha.
class FilaLista extends StatelessWidget {
  const FilaLista({super.key, this.leading, required this.title, this.subtitle, this.trailing, this.onTap});

  final Widget? leading;
  final Widget title;
  final Widget? subtitle;
  final Widget? trailing;
  final VoidCallback? onTap;

  @override
  Widget build(BuildContext context) {
    return ShadItem(
      media: leading,
      title: title,
      description: subtitle,
      actions: trailing,
      onPressed: onTap,
    );
  }
}

/// Circulo con la inicial de un nombre, para clientes y usuarios.
class AvatarInicial extends StatelessWidget {
  const AvatarInicial(this.nombre,
      {super.key, this.tamano = 42, this.fondo = NexoColors.blueLight, this.color = NexoColors.primary});

  final String nombre;
  final double tamano;
  final Color fondo;
  final Color color;

  @override
  Widget build(BuildContext context) {
    final texto = nombre.trim();
    return ShadAvatar(
      null,
      size: Size.square(tamano),
      backgroundColor: fondo,
      placeholder: Text(
        texto.isNotEmpty ? texto[0].toUpperCase() : '?',
        style: TextStyle(color: color, fontWeight: FontWeight.w700),
      ),
    );
  }
}

/// Mensaje centrado para listas vacias o con error. Se puede arrastrar (para el pull-to-refresh).
class MensajeLista extends StatelessWidget {
  const MensajeLista({super.key, required this.icono, required this.texto, this.error = false, this.onReintentar});

  final IconData icono;
  final String texto;
  final bool error;
  final VoidCallback? onReintentar;

  @override
  Widget build(BuildContext context) {
    return ListView(
      physics: const AlwaysScrollableScrollPhysics(),
      padding: const EdgeInsets.fromLTRB(32, 80, 32, 32),
      children: [
        Icon(icono, size: 56, color: error ? NexoColors.danger : NexoColors.textLight),
        const SizedBox(height: 12),
        Text(
          texto,
          textAlign: TextAlign.center,
          style: TextStyle(color: error ? NexoColors.danger : NexoColors.textMuted, fontSize: 15),
        ),
        if (onReintentar != null) ...[
          const SizedBox(height: 16),
          Center(
            child: ShadButton.outline(
              onPressed: onReintentar,
              leading: const Icon(LucideIcons.refreshCw),
              child: const Text('Reintentar'),
            ),
          ),
        ],
      ],
    );
  }
}

/// Campo de busqueda que dispara [onBuscar] al dejar de escribir (sin tener que pulsar "buscar").
class CampoBusqueda extends StatefulWidget {
  const CampoBusqueda({super.key, required this.hint, required this.onBuscar});

  final String hint;
  final ValueChanged<String> onBuscar;

  @override
  State<CampoBusqueda> createState() => _CampoBusquedaState();
}

class _CampoBusquedaState extends State<CampoBusqueda> {
  final _controller = TextEditingController();
  Timer? _espera;

  @override
  void dispose() {
    _espera?.cancel();
    _controller.dispose();
    super.dispose();
  }

  void _cambio(String texto) {
    setState(() {});
    _espera?.cancel();
    _espera = Timer(const Duration(milliseconds: 400), () => widget.onBuscar(texto.trim()));
  }

  @override
  Widget build(BuildContext context) {
    return ShadInput(
      controller: _controller,
      textInputAction: TextInputAction.search,
      placeholder: Text(widget.hint),
      leading: const Icon(LucideIcons.search),
      onChanged: _cambio,
      onSubmitted: (texto) {
        _espera?.cancel();
        widget.onBuscar(texto.trim());
      },
      trailing: _controller.text.isEmpty
          ? null
          : ShadIconButton.ghost(
              iconSize: 18,
              icon: const Icon(LucideIcons.x),
              onPressed: () {
                _controller.clear();
                _cambio('');
              },
            ),
    );
  }
}

typedef CargarPagina = Future<Map<String, dynamic>> Function(int pagina);

/// Lista con scroll infinito y pull-to-refresh sobre un endpoint paginado del API (`items` + `total_paginas`).
///
/// Mientras recarga deja visibles los datos anteriores con una barra fina arriba, en vez de vaciar la pantalla.
/// Cambiar [filtro] reinicia la lista desde la pagina 1.
class ListaPaginada extends StatefulWidget {
  const ListaPaginada({
    super.key,
    required this.cargar,
    required this.itemBuilder,
    required this.filtro,
    required this.vacio,
    this.iconoVacio = LucideIcons.inbox,
    this.padding = const EdgeInsets.fromLTRB(12, 4, 12, 96),
  });

  final CargarPagina cargar;
  final Widget Function(BuildContext context, Map<String, dynamic> item) itemBuilder;
  final Object? filtro;
  final String vacio;
  final IconData iconoVacio;
  final EdgeInsets padding;

  @override
  State<ListaPaginada> createState() => ListaPaginadaState();
}

class ListaPaginadaState extends State<ListaPaginada> {
  final _scroll = ScrollController();
  final List<Map<String, dynamic>> _items = [];
  int _pagina = 0;
  int _totalPaginas = 1;
  bool _cargando = false;
  bool _primeraCarga = true;
  String? _error;
  int _generacion = 0;

  @override
  void initState() {
    super.initState();
    _scroll.addListener(_alHacerScroll);
    recargar();
  }

  @override
  void didUpdateWidget(covariant ListaPaginada oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (oldWidget.filtro != widget.filtro) recargar();
  }

  @override
  void dispose() {
    _scroll.dispose();
    super.dispose();
  }

  void _alHacerScroll() {
    if (_scroll.position.pixels > _scroll.position.maxScrollExtent - 300) _siguiente();
  }

  /// Vuelve a la pagina 1 conservando en pantalla lo que ya se veia hasta que llegue la respuesta.
  Future<void> recargar() async {
    final generacion = ++_generacion;
    setState(() {
      _cargando = true;
      _error = null;
    });
    try {
      final data = await widget.cargar(1);
      if (!mounted || generacion != _generacion) return;
      setState(() {
        _items
          ..clear()
          ..addAll((data['items'] as List<dynamic>? ?? []).cast<Map<String, dynamic>>());
        _pagina = 1;
        _totalPaginas = (data['total_paginas'] as num?)?.toInt() ?? 1;
      });
    } catch (error) {
      if (mounted && generacion == _generacion) setState(() => _error = error.toString());
    } finally {
      if (mounted && generacion == _generacion) {
        setState(() {
          _cargando = false;
          _primeraCarga = false;
        });
      }
    }
  }

  Future<void> _siguiente() async {
    if (_cargando || _error != null || _pagina >= _totalPaginas) return;
    final generacion = _generacion;
    setState(() => _cargando = true);
    try {
      final data = await widget.cargar(_pagina + 1);
      if (!mounted || generacion != _generacion) return;
      setState(() {
        _items.addAll((data['items'] as List<dynamic>? ?? []).cast<Map<String, dynamic>>());
        _pagina += 1;
        _totalPaginas = (data['total_paginas'] as num?)?.toInt() ?? _totalPaginas;
      });
    } catch (error) {
      if (mounted && generacion == _generacion) {
        avisar(context, error.toString(), error: true);
      }
    } finally {
      if (mounted && generacion == _generacion) setState(() => _cargando = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    Widget contenido;
    if (_primeraCarga) {
      contenido = const _EsqueletoLista();
    } else if (_error != null && _items.isEmpty) {
      contenido = MensajeLista(icono: LucideIcons.cloudOff, texto: _error!, error: true, onReintentar: recargar);
    } else if (_items.isEmpty) {
      contenido = MensajeLista(icono: widget.iconoVacio, texto: widget.vacio);
    } else {
      final hayMas = _pagina < _totalPaginas;
      contenido = ListView.separated(
        controller: _scroll,
        physics: const AlwaysScrollableScrollPhysics(),
        padding: widget.padding,
        itemCount: _items.length + (hayMas ? 1 : 0),
        separatorBuilder: (_, __) => const SizedBox(height: 8),
        itemBuilder: (context, index) {
          if (index >= _items.length) {
            return const Padding(
              padding: EdgeInsets.all(16),
              child: Center(child: SizedBox(width: 22, height: 22, child: CircularProgressIndicator(strokeWidth: 2.4))),
            );
          }
          return widget.itemBuilder(context, _items[index]);
        },
      );
    }

    return Stack(
      children: [
        RefreshIndicator(onRefresh: recargar, child: contenido),
        if (_cargando && !_primeraCarga && _pagina <= 1)
          const Positioned(top: 0, left: 0, right: 0, child: ShadProgress(minHeight: 3)),
      ],
    );
  }
}

/// Tarjetas grises mientras llega la primera pagina: la pantalla no salta de vacio a lleno.
class _EsqueletoLista extends StatelessWidget {
  const _EsqueletoLista();

  @override
  Widget build(BuildContext context) {
    Widget barra(double ancho, double alto) => Container(
          width: ancho,
          height: alto,
          decoration: BoxDecoration(color: NexoColors.borderSoft, borderRadius: BorderRadius.circular(6)),
        );
    return ListView.separated(
      physics: const NeverScrollableScrollPhysics(),
      padding: const EdgeInsets.fromLTRB(12, 4, 12, 12),
      itemCount: 6,
      separatorBuilder: (_, __) => const SizedBox(height: 8),
      itemBuilder: (_, __) => ShadCard(
        padding: const EdgeInsets.all(14),
        child: Row(
          children: [
            barra(42, 42),
            const SizedBox(width: 12),
            Expanded(
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [barra(160, 14), const SizedBox(height: 8), barra(110, 12)],
              ),
            ),
            barra(56, 14),
          ],
        ),
      ),
    );
  }
}

/// Tarjeta tocable de lista: icono, titulo, subtitulo y un bloque a la derecha.
class TarjetaLista extends StatelessWidget {
  const TarjetaLista({
    super.key,
    required this.icono,
    required this.titulo,
    this.subtitulo,
    this.trailing,
    this.onTap,
  });

  final Widget icono;
  final String titulo;
  final Widget? subtitulo;
  final Widget? trailing;
  final VoidCallback? onTap;

  @override
  Widget build(BuildContext context) {
    return ShadCard(
      padding: EdgeInsets.zero,
      clipBehavior: Clip.antiAlias,
      child: Material(
        color: Colors.transparent,
        child: InkWell(
          onTap: onTap,
          child: Padding(
            padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 12),
            child: Row(
              children: [
                icono,
                const SizedBox(width: 12),
                Expanded(
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Text(
                        titulo,
                        maxLines: 1,
                        overflow: TextOverflow.ellipsis,
                        style: const TextStyle(fontWeight: FontWeight.w600, fontSize: 15, color: NexoColors.textDark),
                      ),
                      if (subtitulo != null) ...[
                        const SizedBox(height: 3),
                        DefaultTextStyle.merge(
                          style: const TextStyle(color: NexoColors.textMuted, fontSize: 13),
                          child: subtitulo!,
                        ),
                      ],
                    ],
                  ),
                ),
                if (trailing != null) ...[const SizedBox(width: 8), trailing!],
              ],
            ),
          ),
        ),
      ),
    );
  }
}

/// Aviso breve al pie de la pantalla (toast de shadcn). Con [error] sale en rojo.
void avisar(BuildContext context, String texto, {bool error = false}) {
  final aviso = error ? ShadToast.destructive(description: Text(texto)) : ShadToast(description: Text(texto));
  ShadToaster.of(context).show(aviso);
}

/// Pregunta de si/no en un dialogo de shadcn. Devuelve true al aceptar y false (o null) al cancelar.
/// Con [cancelar] nulo es solo un aviso con un boton; [descartable] false obliga a elegir un boton.
Future<bool?> confirmar(
  BuildContext context, {
  required String titulo,
  required String mensaje,
  required String aceptar,
  String? cancelar = 'Cancelar',
  bool peligro = false,
  bool descartable = true,
}) {
  return showShadDialog<bool>(
    context: context,
    barrierDismissible: descartable,
    builder: (context) => ShadDialog.alert(
      title: Text(titulo),
      description: Text(mensaje),
      actions: [
        if (cancelar != null) ShadButton.outline(onPressed: () => Navigator.pop(context, false), child: Text(cancelar)),
        peligro
            ? ShadButton.destructive(onPressed: () => Navigator.pop(context, true), child: Text(aceptar))
            : ShadButton(onPressed: () => Navigator.pop(context, true), child: Text(aceptar)),
      ],
    ),
  );
}

/// Con la letra del sistema muy grande los botones necesitan todo el ancho para recortar con puntos suspensivos.
bool letraGrande(BuildContext context) => MediaQuery.textScalerOf(context).scale(16) > 18.4;

/// Opcion de un grupo de filtros: la elegida se rellena y las demas quedan con borde.
class OpcionFiltro extends StatelessWidget {
  const OpcionFiltro({
    super.key,
    required this.etiqueta,
    required this.elegida,
    required this.onTap,
    this.icono,
    this.habilitada = true,
    this.expande = false,
  });

  final String etiqueta;
  final bool elegida;
  final VoidCallback onTap;
  final IconData? icono;
  final bool habilitada;

  /// Dentro de un `Expanded`: el texto se recorta con puntos suspensivos en vez de desbordar con letra grande.
  final bool expande;

  @override
  Widget build(BuildContext context) {
    final texto = Text(etiqueta, maxLines: 1, overflow: TextOverflow.ellipsis);
    final grande = letraGrande(context);
    final alTocar = habilitada ? onTap : null;
    final leading = icono == null ? null : Icon(icono, size: 16);
    final esquema = ShadTheme.of(context).colorScheme;
    return Semantics(
      selected: elegida,
      enabled: habilitada,
      button: true,
      excludeSemantics: true,
      label: etiqueta,
      onTap: alTocar,
      // Las dos versiones llevan borde para que la elegida no cambie de tamano al tocarla.
      child: Opacity(
        opacity: habilitada ? 1 : 0.4,
        child: elegida
            ? ShadButton.outline(
                size: ShadButtonSize.sm,
                expands: expande && grande,
                onPressed: alTocar,
                leading: leading,
                backgroundColor: esquema.secondary,
                hoverBackgroundColor: esquema.secondary,
                foregroundColor: esquema.secondaryForeground,
                decoration: ShadDecoration(border: ShadBorder.all(color: esquema.primary)),
                child: texto,
              )
            : ShadButton.outline(
                size: ShadButtonSize.sm,
                expands: expande && grande,
                onPressed: alTocar,
                leading: leading,
                child: texto,
              ),
      ),
    );
  }
}

/// Boton de solo icono con su descripcion: la lee TalkBack y aparece al mantener pulsado.
class BotonIcono extends StatelessWidget {
  const BotonIcono({
    super.key,
    required this.icono,
    required this.etiqueta,
    required this.onPressed,
    this.secundario = false,
    this.tamano = 48,
  });

  final IconData icono;
  final String etiqueta;
  final VoidCallback? onPressed;
  final bool secundario;
  final double tamano;

  @override
  Widget build(BuildContext context) {
    final icon = Icon(icono, size: 20);
    return Tooltip(
      message: etiqueta,
      child: secundario
          ? ShadIconButton.secondary(width: tamano, height: tamano, icon: icon, onPressed: onPressed)
          : ShadIconButton.ghost(width: tamano, height: tamano, icon: icon, onPressed: onPressed),
    );
  }
}

/// Fila de opciones con scroll horizontal. Mientras quede contenido a la derecha el borde se desvanece: sin eso nada
/// avisa de que hay mas chips escondidos.
class FilaDesplazable extends StatefulWidget {
  const FilaDesplazable({super.key, required this.children, this.padding = EdgeInsets.zero, this.separacion = 8});

  final List<Widget> children;
  final EdgeInsets padding;
  final double separacion;

  @override
  State<FilaDesplazable> createState() => _FilaDesplazableState();
}

class _FilaDesplazableState extends State<FilaDesplazable> {
  final _controller = ScrollController();
  bool _hayMas = false;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addPostFrameCallback((_) => _medir());
  }

  @override
  void dispose() {
    _controller.dispose();
    super.dispose();
  }

  void _medir() {
    if (!mounted || !_controller.hasClients) return;
    final posicion = _controller.position;
    final hayMas = posicion.maxScrollExtent - posicion.pixels > 4;
    if (hayMas != _hayMas) setState(() => _hayMas = hayMas);
  }

  @override
  Widget build(BuildContext context) {
    final hijos = <Widget>[];
    for (var i = 0; i < widget.children.length; i++) {
      if (i > 0) hijos.add(SizedBox(width: widget.separacion));
      hijos.add(widget.children[i]);
    }
    return NotificationListener<ScrollMetricsNotification>(
      onNotification: (_) {
        WidgetsBinding.instance.addPostFrameCallback((_) => _medir());
        return false;
      },
      child: NotificationListener<ScrollNotification>(
        onNotification: (_) {
          _medir();
          return false;
        },
        child: ShaderMask(
          blendMode: BlendMode.dstIn,
          shaderCallback: (rect) => LinearGradient(
            colors: [Colors.white, Colors.white, _hayMas ? Colors.transparent : Colors.white],
            stops: const [0, 0.9, 1],
          ).createShader(rect),
          child: SingleChildScrollView(
            controller: _controller,
            scrollDirection: Axis.horizontal,
            padding: widget.padding,
            child: Row(children: hijos),
          ),
        ),
      ),
    );
  }
}

/// Ojo para mostrar u ocultar una clave, del tamano justo para caber dentro de un campo de shadcn.
class BotonOjo extends StatelessWidget {
  const BotonOjo({super.key, required this.oculta, required this.onPressed});

  final bool oculta;
  final VoidCallback onPressed;

  @override
  Widget build(BuildContext context) {
    return SizedBox.square(
      dimension: 24,
      child: OverflowBox(
        maxWidth: 32,
        maxHeight: 32,
        child: Semantics(
          button: true,
          label: oculta ? 'Mostrar la clave' : 'Ocultar la clave',
          excludeSemantics: true,
          onTap: onPressed,
          child: ShadIconButton.ghost(
            iconSize: 18,
            padding: const EdgeInsets.all(2),
            icon: Icon(oculta ? LucideIcons.eye : LucideIcons.eyeOff),
            onPressed: onPressed,
          ),
        ),
      ),
    );
  }
}
