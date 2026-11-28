"""LA ventana de confirmacion de la app: toda pregunta de "¿seguro?" pasa por aqui, sin excepciones
(tests/ui/test_confirmacion_unica.py lo exige). Asi todas se ven y se comportan igual.

Cada pantalla arma un `Resumen` y llama a `confirmar_operacion`. La ventana muestra, de arriba abajo: que se va a
hacer y a quien afecta, la pregunta o explicacion, la tabla de productos, el monto o el cambio de saldo (cuanto habia,
cuanto se mueve y cuanto quedara), los datos, las consecuencias y la advertencia. Solo hay que llenar lo que aplique.
"Cancelar" es el boton por defecto, para que un Enter de mas no confirme."""

from dataclasses import dataclass, field
from decimal import Decimal

import qtawesome as qta
from PySide6.QtCore import QSize, Qt, QTimer
from PySide6.QtWidgets import QDialog, QFrame, QGridLayout, QHBoxLayout, QLabel, QPushButton, QVBoxLayout

from app.ui.pantalla import ajustar_tamano, hacer_desplazable
from app.ui.styles import (
    BUTTON_DANGER_QSS,
    BUTTON_PRIMARY_QSS,
    BUTTON_SECONDARY_QSS,
    COLOR_BLUE_LIGHTER,
    COLOR_BORDER,
    COLOR_CARD_BG,
    COLOR_CONTENT_BG,
    COLOR_DANGER,
    COLOR_DANGER_BG,
    COLOR_INFO_BG,
    COLOR_PRIMARY,
    COLOR_SUCCESS,
    COLOR_TABLE_ALT_ROW,
    COLOR_TABLE_HEADER,
    COLOR_TEXT_DARK,
    COLOR_TEXT_DARK_SLATE,
    COLOR_TEXT_LIGHT,
    COLOR_TEXT_MEDIUM,
    COLOR_TEXT_MUTED,
    COLOR_WARNING,
    FONT_FAMILY,
    SCROLLBAR_QSS,
    color_con_alpha,
)

MAXIMO_LINEAS = 8  # una tabla mas larga no cabe en la pantalla
ANCHO = 480
ANCHO_CON_TABLA = 580
SALDO_QUE_QUEDARA = "Saldo que quedará"
QUEDARA_A_FAVOR = "Quedará a favor"


@dataclass(frozen=True)
class CambioDeSaldo:
    """Cuanto se debe (o hay disponible), cuanto mueve esta operacion y cuanto quedara."""

    etiqueta_antes: str
    antes: Decimal
    etiqueta_monto: str
    monto: Decimal
    # True si lo que pase del saldo se acepta y queda como saldo a favor (abonos generales).
    excedente_a_favor: bool = False

    def resultado(self) -> tuple[str, Decimal]:
        despues = Decimal(str(self.antes)) - Decimal(str(self.monto))
        if despues >= 0:
            return SALDO_QUE_QUEDARA, despues
        return (QUEDARA_A_FAVOR if self.excedente_a_favor else "Excede el saldo en"), -despues


@dataclass(frozen=True)
class Tabla:
    """La primera columna es el nombre (ocupa lo que sobre); las demas van alineadas a la derecha."""

    columnas: tuple[str, ...]
    filas: list[tuple[str, ...]]
    que: str = "productos"  # para "y 3 productos más"


@dataclass
class Resumen:
    titulo: str
    accion: str  # texto del boton que confirma: dice lo que va a pasar ("Registrar cobro")
    subtitulo: str = ""  # a quien o a que afecta
    icono: str = "fa5s.clipboard-check"
    datos: list[tuple[str, object]] = field(default_factory=list)  # (etiqueta, valor); los vacios no se muestran
    monto: tuple[str, str] | None = None  # (etiqueta, monto ya formateado), cuando no hay un saldo que cambie
    saldo: CambioDeSaldo | None = None
    tabla: Tabla | None = None
    efectos: list[tuple[str, str]] = field(default_factory=list)  # (icono, frase): lo que pasara al confirmar
    aviso: str = ""  # lo que hay que saber antes de aceptar; queda siempre a la vista
    peligro: bool = False  # anulaciones y borrados: en rojo
    mensaje: str = ""  # la pregunta o explicacion, para las confirmaciones sin cifras
    cancelar: str = "Cancelar"  # texto del otro boton ("Después", "Descartar")
    # Solo cuando aceptar es lo seguro (ej. conservar un pedido): Enter confirma en vez de cancelar.
    enter_confirma: bool = False


def resumen_cambio_de_estado(entidad: str, nombre: str, nuevo_estado: str) -> Resumen:
    """Activar o desactivar un registro de un catalogo."""
    verbo = "Activar" if nuevo_estado == "ACTIVO" else "Desactivar"
    return Resumen(
        f"{verbo} {entidad}",
        verbo,
        subtitulo=nombre or "",
        icono="fa5s.toggle-on" if nuevo_estado == "ACTIVO" else "fa5s.toggle-off",
        mensaje=f"El estado pasará a {nuevo_estado}.",
    )


def monto_usd(monto) -> str:
    return "—" if monto is None else f"${float(monto):,.2f}"


def formatear_cantidad(valor) -> str:
    """Con los decimales que tenga (hasta 4) y al menos 2: no se redondea lo que se va a registrar."""
    entero, decimales = f"{valor:,.4f}".split(".")
    return f"{entero}.{decimales.rstrip('0').ljust(2, '0')}"


def _texto(valor, px=13, color=COLOR_TEXT_DARK, peso=400, alinear=None, ajustar=False, extra="") -> QLabel:
    etiqueta = QLabel()
    # El resumen lleva nombres y motivos escritos por el usuario: nunca interpretarlos como HTML.
    etiqueta.setTextFormat(Qt.TextFormat.PlainText)
    etiqueta.setText(str(valor))
    etiqueta.setStyleSheet(
        f"QLabel {{ font-size: {px}px; color: {color}; font-weight: {peso}; background: transparent;"
        f" border: none; {extra} }}"
    )
    if alinear is not None:
        etiqueta.setAlignment(alinear)
    etiqueta.setWordWrap(ajustar)
    return etiqueta


def _icono(nombre: str, color: str, lado: int) -> QLabel:
    etiqueta = QLabel()
    etiqueta.setPixmap(qta.icon(nombre, color=color).pixmap(QSize(lado, lado)))
    etiqueta.setStyleSheet("background: transparent; border: none;")
    return etiqueta


def _marco(nombre: str, fondo: str = COLOR_CARD_BG, borde: str = COLOR_BORDER) -> QFrame:
    marco = QFrame()
    marco.setObjectName(nombre)
    marco.setStyleSheet(f"QFrame#{nombre} {{ background: {fondo}; border: 1px solid {borde}; border-radius: 10px; }}")
    return marco


class DialogoConfirmacion(QDialog):
    def __init__(self, resumen: Resumen, parent=None):
        super().__init__(parent)
        self.resumen = resumen
        self.setWindowTitle(resumen.titulo)
        self.setModal(True)
        # Con la barra de desplazamiento de la app (la misma del estilo global), para que nunca salga la de Windows.
        self.setStyleSheet(
            f"QDialog {{ background: {COLOR_CONTENT_BG}; font-family: '{FONT_FAMILY}', Arial; }}" + SCROLLBAR_QSS
        )
        self.setWindowFlags(self.windowFlags() & ~Qt.WindowType.WindowContextHelpButtonHint)

        raiz = QVBoxLayout(self)
        raiz.setContentsMargins(20, 16, 20, 16)
        raiz.setSpacing(12)
        raiz.addLayout(self._encabezado())
        if resumen.mensaje:
            raiz.addWidget(self._mensaje(resumen.mensaje))
        if resumen.tabla is not None:
            raiz.addWidget(self._tabla(resumen.tabla))
        if resumen.saldo is not None:
            raiz.addWidget(self._cambio_de_saldo(resumen.saldo))
        elif resumen.monto is not None:
            raiz.addWidget(self._franja_monto(*resumen.monto))
        datos = [(etiqueta, valor) for etiqueta, valor in resumen.datos if valor not in (None, "")]
        if datos:
            raiz.addWidget(self._filas(datos))
        if resumen.efectos:
            raiz.addWidget(self._efectos(resumen.efectos))
        raiz.addStretch()  # el alto que sobre queda aqui y no estira los bloques
        if resumen.aviso:
            raiz.addWidget(self._aviso())
        raiz.addLayout(self._pie())

        self._ancho = ANCHO_CON_TABLA if resumen.tabla is not None else ANCHO
        # En pantallas chicas se desplaza el contenido; la advertencia y los botones quedan siempre a la vista.
        hacer_desplazable(self, fijos_al_final=2 if resumen.aviso else 1)
        ajustar_tamano(self, self._ancho, raiz.totalSizeHint().height())
        (self.btn_confirmar if resumen.enter_confirma else self.btn_cancelar).setFocus()

    def showEvent(self, event) -> None:  # noqa: N802 (override de Qt)
        # Artefacto de primer pintado de Windows (GUIA_ESTILO_UI.md §8.1): se corrige con un repintado.
        super().showEvent(event)
        self._ajustar_alto()
        QTimer.singleShot(0, self.update)

    def _ajustar_alto(self) -> None:
        """El alto real de los textos en varias lineas solo se sabe con la ventana ya dibujada: antes quedaba corta
        y la advertencia se veia cortada."""
        self.layout().activate()  # sin esto el area visible todavia tiene el tamaño anterior
        cuerpo = self.cuerpo_desplazable
        contenido = cuerpo.widget().layout()
        contenido.activate()
        if contenido.hasHeightForWidth():
            # Con el ancho SIN barra: es el que tendra el contenido si todo cabe.
            necesario = contenido.totalHeightForWidth(cuerpo.width())
        else:
            necesario = contenido.totalSizeHint().height()
        deseado = self.height() + necesario - cuerpo.height()
        ajustar_tamano(self, self._ancho, deseado)
        # Si cabe, sin barra: una vez visible, la propia barra angostaba el texto, lo hacia mas alto y se quedaba.
        politica = Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        if self.height() < deseado:
            politica = Qt.ScrollBarPolicy.ScrollBarAsNeeded
        cuerpo.setVerticalScrollBarPolicy(politica)

    def _encabezado(self) -> QHBoxLayout:
        peligro = self.resumen.peligro
        fila = QHBoxLayout()
        fila.setSpacing(12)
        insignia = _icono(self.resumen.icono, COLOR_DANGER if peligro else COLOR_PRIMARY, 18)
        fondo = COLOR_DANGER_BG if peligro else COLOR_INFO_BG
        borde = color_con_alpha(COLOR_DANGER, 90) if peligro else COLOR_BLUE_LIGHTER
        insignia.setStyleSheet(f"background: {fondo}; border: 1.5px solid {borde}; border-radius: 8px;")
        insignia.setFixedSize(38, 38)
        insignia.setAlignment(Qt.AlignmentFlag.AlignCenter)
        fila.addWidget(insignia, 0, Qt.AlignmentFlag.AlignTop)
        columna = QVBoxLayout()
        columna.setSpacing(0)
        columna.addWidget(_texto(self.resumen.titulo, 17, peso=700, ajustar=True))
        if self.resumen.subtitulo:
            columna.addWidget(_texto(self.resumen.subtitulo, 12, COLOR_TEXT_MUTED, ajustar=True))
        fila.addLayout(columna, 1)
        return fila

    def _mensaje(self, mensaje: str) -> QFrame:
        marco = _marco("ConfirmacionMensaje")
        caja = QVBoxLayout(marco)
        caja.setContentsMargins(16, 12, 16, 12)
        caja.addWidget(_texto(mensaje, 13, ajustar=True))
        return marco

    def _tabla(self, tabla: Tabla) -> QFrame:
        marco = _marco("ConfirmacionTabla")
        rejilla = QGridLayout(marco)
        rejilla.setContentsMargins(1, 1, 1, 6)
        rejilla.setSpacing(0)
        derecha = Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        izquierda = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
        encabezado = f"background: {COLOR_TABLE_HEADER}; padding: 8px 10px;"
        for columna, titulo in enumerate(tabla.columnas):
            alinear = derecha if columna else izquierda
            celda = _texto(titulo.upper(), 11, COLOR_TEXT_DARK_SLATE, 700, alinear, extra=encabezado)
            rejilla.addWidget(celda, 0, columna)
        for numero, fila in enumerate(tabla.filas[:MAXIMO_LINEAS], start=1):
            fondo = COLOR_TABLE_ALT_ROW if numero % 2 == 0 else COLOR_CARD_BG
            for columna, valor in enumerate(fila):
                ultima = columna > 0 and columna == len(fila) - 1
                celda = _texto(
                    valor,
                    12,
                    peso=600 if ultima else 400,
                    alinear=derecha if columna else izquierda,
                    ajustar=columna == 0,
                    extra=f"background: {fondo}; padding: 7px 10px;",
                )
                rejilla.addWidget(celda, numero, columna)
        restantes = len(tabla.filas) - MAXIMO_LINEAS
        if restantes > 0:
            resto = _texto(f"y {restantes} {tabla.que} más", 12, COLOR_TEXT_MUTED, 600, extra="padding: 7px 10px;")
            rejilla.addWidget(resto, MAXIMO_LINEAS + 1, 0, 1, len(tabla.columnas))
        rejilla.setColumnStretch(0, 1)
        return marco

    def _franja_monto(self, etiqueta: str, monto: str) -> QFrame:
        marco = _marco("ConfirmacionMonto", COLOR_INFO_BG, COLOR_BLUE_LIGHTER)
        fila = QHBoxLayout(marco)
        fila.setContentsMargins(16, 10, 16, 10)
        fila.addWidget(_texto(etiqueta, 13, COLOR_TEXT_DARK_SLATE, 600))
        fila.addStretch()
        fila.addWidget(_texto(monto, 24, COLOR_PRIMARY, 700))
        return marco

    def _cambio_de_saldo(self, saldo: CambioDeSaldo) -> QFrame:
        marco = _marco("ConfirmacionSaldo")
        rejilla = QGridLayout(marco)
        rejilla.setContentsMargins(12, 12, 12, 12)
        rejilla.setVerticalSpacing(2)
        etiqueta_despues, despues = saldo.resultado()
        color_despues = {SALDO_QUE_QUEDARA: COLOR_TEXT_DARK, QUEDARA_A_FAVOR: COLOR_SUCCESS}.get(
            etiqueta_despues, COLOR_DANGER
        )
        centro = Qt.AlignmentFlag.AlignCenter
        columnas = (
            (0, saldo.etiqueta_antes, saldo.antes, COLOR_TEXT_DARK, 18),
            (2, saldo.etiqueta_monto, saldo.monto, COLOR_PRIMARY, 24),
            (4, etiqueta_despues, despues, color_despues, 18),
        )
        for columna, etiqueta, valor, color, px in columnas:
            rejilla.addWidget(_texto(etiqueta, 11, COLOR_TEXT_MUTED, 600, centro), 0, columna)
            rejilla.addWidget(_texto(monto_usd(valor), px, color, 700, centro), 1, columna)
            rejilla.setColumnStretch(columna, 1)
        rejilla.addWidget(_texto("−", 22, COLOR_TEXT_LIGHT, 700, centro), 1, 1)
        rejilla.addWidget(_texto("=", 22, COLOR_TEXT_LIGHT, 700, centro), 1, 3)
        return marco

    def _filas(self, datos: list[tuple[str, object]]) -> QFrame:
        marco = _marco("ConfirmacionDatos")
        caja = QVBoxLayout(marco)
        caja.setContentsMargins(16, 4, 16, 4)
        caja.setSpacing(0)
        for numero, (etiqueta, valor) in enumerate(datos):
            if numero:
                linea = QFrame()
                linea.setFixedHeight(1)
                linea.setStyleSheet(f"background: {COLOR_TABLE_HEADER}; border: none;")
                caja.addWidget(linea)
            fila = QHBoxLayout()
            fila.setContentsMargins(0, 8, 0, 8)
            fila.setSpacing(16)
            fila.addWidget(_texto(etiqueta, 12, COLOR_TEXT_MUTED), 0, Qt.AlignmentFlag.AlignTop)
            derecha = Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
            fila.addWidget(_texto(valor, 13, peso=600, alinear=derecha, ajustar=True), 1)
            caja.addLayout(fila)
        return marco

    def _efectos(self, efectos: list[tuple[str, str]]) -> QFrame:
        marco = _marco("ConfirmacionEfectos")
        caja = QVBoxLayout(marco)
        caja.setContentsMargins(16, 12, 16, 12)
        caja.setSpacing(10)
        caja.addWidget(_texto("Al confirmar:", 12, COLOR_TEXT_MUTED, 700))
        for icono, frase in efectos:
            fila = QHBoxLayout()
            fila.setSpacing(10)
            marca = _icono(icono, COLOR_TEXT_MEDIUM, 14)
            marca.setFixedWidth(18)
            fila.addWidget(marca, 0, Qt.AlignmentFlag.AlignTop)
            fila.addWidget(_texto(frase, 13, ajustar=True), 1)
            caja.addLayout(fila)
        return marco

    def _aviso(self) -> QFrame:
        color = COLOR_DANGER if self.resumen.peligro else COLOR_WARNING
        marco = _marco("ConfirmacionAviso", color_con_alpha(color, 22), color_con_alpha(color, 90))
        fila = QHBoxLayout(marco)
        fila.setContentsMargins(12, 9, 12, 9)
        fila.setSpacing(10)
        fila.addWidget(_icono("fa5s.exclamation-triangle", color, 15), 0, Qt.AlignmentFlag.AlignTop)
        fila.addWidget(_texto(self.resumen.aviso, 12, COLOR_TEXT_DARK, 600, ajustar=True), 1)
        return marco

    def _pie(self) -> QHBoxLayout:
        pie = QHBoxLayout()
        pie.setSpacing(10)
        pie.addStretch()
        self.btn_cancelar = QPushButton(self.resumen.cancelar)
        # El borde azul deja ver que Enter cancela.
        borde = "" if self.resumen.enter_confirma else f"QPushButton {{ border: 2px solid {COLOR_PRIMARY}; }}"
        self.btn_cancelar.setStyleSheet(BUTTON_SECONDARY_QSS + borde)
        self.btn_cancelar.clicked.connect(self.reject)
        self.btn_confirmar = QPushButton(f" {self.resumen.accion}")
        self.btn_confirmar.setIcon(qta.icon("fa5s.ban" if self.resumen.peligro else "fa5s.check", color="#FFFFFF"))
        self.btn_confirmar.setStyleSheet(BUTTON_DANGER_QSS if self.resumen.peligro else BUTTON_PRIMARY_QSS)
        self.btn_confirmar.clicked.connect(self.accept)
        for boton in (self.btn_cancelar, self.btn_confirmar):
            boton.setFixedHeight(36)
            boton.setCursor(Qt.CursorShape.PointingHandCursor)
            boton.setAutoDefault(False)
            pie.addWidget(boton)
        (self.btn_confirmar if self.resumen.enter_confirma else self.btn_cancelar).setDefault(True)
        return pie


def _preguntar(parent, resumen: Resumen) -> bool:
    return DialogoConfirmacion(resumen, parent).exec() == QDialog.DialogCode.Accepted


def confirmar_operacion(parent, resumen: Resumen) -> bool:
    """True si quien opera confirma."""
    return _preguntar(parent, resumen)
