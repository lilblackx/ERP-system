"""Avisos de la app (informacion, advertencia y error), con estilo propio en lugar de los QMessageBox nativos de
Qt/Windows (botones en ingles, esquinas cuadradas, sin relacion visual con el resto del ERP). `MessageBox` expone
`information`, `warning` y `critical` con la misma firma `(parent, titulo, texto)` que `QMessageBox`.

Las CONFIRMACIONES no van aqui: todas usan app/ui/confirmacion.py. Ver docs/GUIA_ESTILO_UI.md antes de tocar este
archivo: el QSS y los iconos siguen sus convenciones (paleta de app/ui/styles.py, patron de dialogo de la seccion 7
y botones de la seccion 3).

Un solo caso en toda la app (`app/ui/auditoria_panel.py`) instancia `QMessageBox`
directo en vez de usar los estaticos, para forzar `textFormat=PlainText` en un detalle
que puede traer texto libre del usuario (mitigacion de HTML/link-spoofing) -- ese sitio
sigue usando `QMessageBox` nativo a proposito, no se migra a esta clase."""

import logging
import re

import qtawesome as qta
from PySide6.QtCore import QSize, Qt, QTimer
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from app.services.db_utils import mensaje_de_texto_bd
from app.ui.styles import (
    COLOR_BORDER,
    COLOR_CARD_BG,
    COLOR_CONTENT_BG,
    COLOR_DANGER,
    COLOR_FIELD_BG,
    COLOR_PRIMARY,
    COLOR_PRIMARY_DARK,
    COLOR_PRIMARY_LIGHT,
    COLOR_SUCCESS,
    COLOR_TABLE_HEADER,
    COLOR_TEXT_DARK,
    COLOR_TEXT_MEDIUM,
    COLOR_WARNING,
    COLOR_WHITE,
    FONT_FAMILY,
    aplicar_sombra,
    color_con_alpha,
)
from app.ui.toast import Toast, es_confirmacion_de_exito

logger = logging.getLogger(__name__)

# Donde empieza el error crudo dentro de un aviso ("No se pudo registrar el cobro: (pyodbc.OperationalError) ...").
_INICIO_ERROR_CRUDO = re.compile(
    r"[:\s]*\(?\s*(pyodbc|sqlalchemy)[.\w]*|\s*\[SQL:|\s*\(\s*'[0-9A-Z]{5}'", re.IGNORECASE
)


def depurar_mensaje_error(texto: str) -> str:
    """Un aviso de error nunca debe mostrar el SQL ni el texto del driver (ver `mensaje_de_texto_bd`): se conserva lo
    que el aviso decia antes del error crudo ("No se pudo registrar el cobro") y se agrega el motivo en palabras. El
    texto original queda en el log."""
    mensaje = mensaje_de_texto_bd(texto)
    if mensaje is None:
        return texto
    logger.error("Error de base de datos mostrado al usuario como mensaje legible: %s", texto)
    coincidencia = _INICIO_ERROR_CRUDO.search(texto)
    prefijo = texto[: coincidencia.start()].strip(" :\n") if coincidencia else ""
    prefijo = (
        re.sub(r"\s*Error\s*$", "", prefijo).strip().rstrip(".")
    )  # el "Error" que quedaba colgando antes del texto
    return f"{prefijo}. {mensaje}" if prefijo else mensaje


# icono + color semantico por tipo -- "information" en esta app siempre se usa para
# confirmar una operacion ya completada ("Exportación completa", "Cliente creado"), never
# un aviso neutro, asi que usa el icono/color de exito (COLOR_SUCCESS) en vez de
# COLOR_INFO (reservado para "ni exito ni error", sin un caso de uso real en los 473
# call sites auditados).
_CONFIGURACION = {
    "information": {"icono": "fa5s.check-circle", "color": COLOR_SUCCESS},
    "warning": {"icono": "fa5s.exclamation-triangle", "color": COLOR_WARNING},
    "critical": {"icono": "fa5s.times-circle", "color": COLOR_DANGER},
}

DIALOG_STYLE = f"""
QDialog {{
    background-color: {COLOR_CONTENT_BG};
    font-family: '{FONT_FAMILY}', Arial, sans-serif;
}}
QWidget#SectionCard {{
    background-color: {COLOR_CARD_BG};
    border: 1px solid {COLOR_BORDER};
    border-radius: 10px;
}}
QLabel#MensajeTexto {{
    font-size: 13px;
    color: {COLOR_TEXT_DARK};
}}
QPushButton#BtnPrimary {{
    background-color: {COLOR_PRIMARY};
    color: {COLOR_WHITE};
    border: none;
    border-radius: 6px;
    padding: 8px 22px;
    font-size: 13px;
    font-weight: bold;
}}
QPushButton#BtnPrimary:hover {{
    background-color: {COLOR_PRIMARY_LIGHT};
}}
QPushButton#BtnPrimary:pressed {{
    background-color: {COLOR_PRIMARY_DARK};
}}
QPushButton#BtnSecondary {{
    background-color: {COLOR_FIELD_BG};
    color: {COLOR_TEXT_MEDIUM};
    border: 1px solid {COLOR_BORDER};
    border-radius: 6px;
    padding: 8px 18px;
    font-size: 13px;
    font-weight: 600;
}}
QPushButton#BtnSecondary:hover {{
    background-color: {COLOR_TABLE_HEADER};
    color: {COLOR_TEXT_DARK};
}}
"""


class MessageBox(QDialog):
    """Dialogo de aviso con la identidad visual del ERP -- ver el
    docstring del modulo para la API de migracion. No instanciar directo salvo caso de
    uso nuevo que no encaje en los 4 estaticos; usar `MessageBox.information/warning/critical
    (parent, titulo, texto)`."""

    def __init__(self, parent, titulo: str, texto: str, tipo: str):
        super().__init__(parent)
        config = _CONFIGURACION[tipo]
        if tipo in ("warning", "critical"):
            texto = depurar_mensaje_error(texto)

        self.setWindowTitle(titulo)
        self.setStyleSheet(DIALOG_STYLE)
        self.setWindowFlags(self.windowFlags() & ~Qt.WindowType.WindowContextHelpButtonHint)
        self.setModal(True)
        self.setMinimumWidth(380)

        root = QVBoxLayout(self)
        root.setContentsMargins(20, 16, 20, 16)
        root.setSpacing(16)

        card = QWidget()
        card.setObjectName("SectionCard")
        aplicar_sombra(card)
        card_layout = QHBoxLayout(card)
        card_layout.setContentsMargins(16, 14, 16, 14)
        card_layout.setSpacing(14)

        icon_lbl = QLabel()
        icon_lbl.setPixmap(qta.icon(config["icono"], color=config["color"]).pixmap(QSize(22, 22)))
        icon_lbl.setStyleSheet(
            f"background-color: {color_con_alpha(config['color'], 26)};"
            f" border: 1.5px solid {color_con_alpha(config['color'], 90)};"
            " border-radius: 8px; padding: 6px;"
        )
        icon_lbl.setFixedSize(38, 38)
        icon_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)

        lbl_texto = QLabel(texto)
        lbl_texto.setObjectName("MensajeTexto")
        lbl_texto.setWordWrap(True)
        lbl_texto.setAlignment(Qt.AlignmentFlag.AlignVCenter)
        lbl_texto.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)

        card_layout.addWidget(icon_lbl, 0, Qt.AlignmentFlag.AlignTop)
        card_layout.addWidget(lbl_texto, 1)
        root.addWidget(card)

        footer = QHBoxLayout()
        footer.setContentsMargins(0, 0, 0, 0)
        footer.setSpacing(10)
        footer.addStretch()

        btn_aceptar = QPushButton("Aceptar")
        btn_aceptar.setObjectName("BtnPrimary")
        btn_aceptar.setFixedHeight(34)
        btn_aceptar.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_aceptar.setAutoDefault(False)
        btn_aceptar.setDefault(True)
        btn_aceptar.clicked.connect(self.accept)
        footer.addWidget(btn_aceptar)

        root.addLayout(footer)

    def showEvent(self, event) -> None:  # noqa: N802 (override de Qt)
        # Artefacto de primer pintado (Windows/DWM) con tarjetas con sombra -- ver
        # GUIA_ESTILO_UI.md §8.1. Se autocorrige con cualquier repintado.
        super().showEvent(event)
        QTimer.singleShot(0, self.update)

    # ── API de migracion (misma firma y valor de retorno que QMessageBox) ──────────

    @staticmethod
    def information(parent, titulo: str, texto: str) -> None:
        # "information" confirma una operacion ya hecha ("Factura emitida", "Exportación completa"): no hace
        # falta un clic para seguir, asi que va como aviso breve. Lo que si pide lectura ("Selección
        # requerida", "Sin datos") sigue siendo el dialogo modal de siempre.
        if es_confirmacion_de_exito(titulo, texto):
            Toast.mostrar(parent, titulo, texto)
            return
        MessageBox(parent, titulo, texto, tipo="information").exec()

    @staticmethod
    def warning(parent, titulo: str, texto: str) -> None:
        MessageBox(parent, titulo, texto, tipo="warning").exec()

    @staticmethod
    def critical(parent, titulo: str, texto: str) -> None:
        MessageBox(parent, titulo, texto, tipo="critical").exec()
