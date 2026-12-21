"""Panel del modulo Cajas: listado de cajas con su estado de turno (abierta/cerrada),
cierre de turno (arqueo + confirmacion, CajaCierreDialog) y movimiento manual de caja
(entrada/salida durante un turno abierto). CajaService.cerrar_caja()/abrir_caja() existen
desde antes sin ninguna pantalla que los use (ver docs/ESTADO_DEL_PROYECTO.md, hallazgo
"Sin UI para cerrar un turno de caja" -- diferido a proposito hasta ahora); la apertura
sigue viviendo en app/ui/caja_apertura_dialog.py (gate de entrada a Facturacion), este
panel no la duplica.

Abrir/cerrar turno esta restringido a ADMIN y CAJERO en el servicio
(_require_admin_o_cajero en tesoreria.py, no el RBAC generico de 'cajas'/'editar') -- un
usuario con otro rol ve el listado (con 'cajas'/'ver') pero el boton de cierre le devuelve
PermisoDenegadoError. Crear cajas sigue siendo solo ADMIN (_require_admin). Renombrar
una caja pasa por la matriz ('cajas'/'editar'): por defecto solo ADMIN la tiene, y un
ADMIN puede otorgarla a otro rol desde Roles de Usuario."""

import logging
from datetime import date, datetime
from decimal import Decimal

import qtawesome as qta
from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QShowEvent
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)
from sqlalchemy import case, func

from app.db.models import Caja, CajaMovimiento, Rol, Usuario
from app.services.paginacion import paginar
from app.services.permisos import PermisoDenegadoError
from app.services.tesoreria import CajaService
from app.ui.caja_cierre_dialog import CajaCierreDialog
from app.ui.carga_asincrona import CargaAsincronaMixin
from app.ui.confirmacion import Resumen, confirmar_operacion, monto_usd
from app.ui.message_box import MessageBox
from app.ui.numeric_inputs import NumericFieldType, NumericLineEdit
from app.ui.paginacion import ControlPaginacion
from app.ui.pantalla import ajustar_tamano
from app.ui.permisos_ui import MixinPermisos
from app.ui.styles import (
    BUTTON_PRIMARY_QSS,
    BUTTON_SECONDARY_QSS,
    COLOR_BORDER,
    COLOR_CARD_BG,
    COLOR_CONTENT_BG,
    COLOR_DANGER,
    COLOR_PRIMARY,
    COLOR_SUCCESS,
    COLOR_TABLE_HEADER,
    COLOR_TEXT_DARK,
    COLOR_TEXT_MUTED,
    COLOR_WHITE,
    FONT_FAMILY,
    TABLE_QSS,
    EstadoBadge,
    alinear_encabezados,
    aplicar_fondo_panel,
    aplicar_sombra,
    dar_ancho_a_texto,
)
from app.utils.caja_local import obtener_caja_local

logger = logging.getLogger(__name__)

COLS_VISIBLES = [
    "ID",
    "CAJA",
    "ESTADO",
    "CAJERO",
    "APERTURA",
    "SALDO APERTURA",
    "SALDO CIERRE",
    "MOVIMIENTOS",
    "NOMBRE DEL EQUIPO",
]

DIALOG_STYLE_MOVIMIENTO = f"""
QDialog {{
    background-color: {COLOR_CONTENT_BG};
    font-family: '{FONT_FAMILY}', Arial, sans-serif;
}}
QLineEdit, QComboBox {{
    background-color: {COLOR_WHITE};
    border: 1px solid {COLOR_BORDER};
    border-radius: 6px;
    padding: 5px 10px;
    font-size: 13px;
    color: {COLOR_TEXT_DARK};
    min-height: 20px;
}}
"""

DIALOG_STYLE_HISTORIAL = f"""
QDialog {{
    background-color: {COLOR_CONTENT_BG};
    font-family: '{FONT_FAMILY}', Arial, sans-serif;
}}
QWidget#SectionCard {{
    background-color: {COLOR_CARD_BG};
    border: 1px solid {COLOR_BORDER};
    border-radius: 10px;
}}
"""


class CajaFormDialog(QDialog):
    """Formulario minimo para crear una caja nueva (turno todavia no abierto) --
    CajaService.crear_caja() existia sin ningun caller de UI: no habia forma de dar de
    alta una caja fisica desde la app, solo de abrir/cerrar el turno de una ya existente.
    """

    def __init__(self, parent=None, nombre_actual: str | None = None):
        super().__init__(parent)
        self._editando = nombre_actual is not None
        self.setWindowTitle("Editar Caja" if self._editando else "Nueva Caja")
        self.setMinimumWidth(360)
        self.setStyleSheet(DIALOG_STYLE_MOVIMIENTO)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 16, 20, 16)
        layout.setSpacing(10)

        layout.addWidget(QLabel("Nombre de la Caja"))
        self.nombre_input = QLineEdit()
        self.nombre_input.setPlaceholderText("Ej. Caja Principal")
        self.nombre_input.setMaxLength(50)
        if nombre_actual is not None:
            self.nombre_input.setText(nombre_actual)
        layout.addWidget(self.nombre_input)

        botones = QHBoxLayout()
        btn_cancelar = QPushButton("Cancelar")
        btn_cancelar.setStyleSheet(BUTTON_SECONDARY_QSS)
        btn_cancelar.clicked.connect(self.reject)
        btn_guardar = QPushButton("Guardar" if self._editando else "Crear")
        btn_guardar.setStyleSheet(BUTTON_PRIMARY_QSS)
        btn_guardar.clicked.connect(self.accept)
        botones.addStretch()
        botones.addWidget(btn_cancelar)
        botones.addWidget(btn_guardar)
        layout.addLayout(botones)

    def get_nombre(self) -> str:
        return self.nombre_input.text().strip()


class MovimientoManualDialog(QDialog):
    """Formulario minimo para registrar un ingreso/egreso manual de caja durante un turno
    abierto (ej. compra menor de insumos, un retiro parcial) -- CajaService.
    registrar_movimiento_manual() existia sin ningun caller de UI."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Movimiento Manual de Caja")
        self.setMinimumWidth(360)
        self.setStyleSheet(DIALOG_STYLE_MOVIMIENTO)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 16, 20, 16)
        layout.setSpacing(10)

        layout.addWidget(QLabel("Tipo de movimiento"))
        self.tipo_combo = QComboBox()
        self.tipo_combo.addItem("Entrada", "entrada")
        self.tipo_combo.addItem("Salida", "salida")
        layout.addWidget(self.tipo_combo)

        layout.addWidget(QLabel("Monto"))
        self.monto_input = NumericLineEdit(NumericFieldType.AMOUNT, min_value=Decimal("0.01"), prefix="$ ")
        layout.addWidget(self.monto_input)

        layout.addWidget(QLabel("Descripción"))
        self.descripcion_input = QLineEdit()
        self.descripcion_input.setPlaceholderText("Motivo del movimiento (opcional)")
        self.descripcion_input.setMaxLength(255)
        layout.addWidget(self.descripcion_input)

        botones = QHBoxLayout()
        btn_cancelar = QPushButton("Cancelar")
        btn_cancelar.setStyleSheet(BUTTON_SECONDARY_QSS)
        btn_cancelar.clicked.connect(self.reject)
        btn_guardar = QPushButton("Registrar")
        btn_guardar.setStyleSheet(BUTTON_PRIMARY_QSS)
        btn_guardar.clicked.connect(self.accept)
        botones.addStretch()
        botones.addWidget(btn_cancelar)
        botones.addWidget(btn_guardar)
        layout.addLayout(botones)

    def get_data(self) -> dict:
        return {
            "tipo": self.tipo_combo.currentData(),
            "monto": self.monto_input.get_value(),
            "descripcion": self.descripcion_input.text().strip() or None,
        }


POR_PAGINA_HISTORIAL = 50


def _tarea_historial_caja(session, id_caja: int, desde, hasta, pagina: int) -> dict:
    """Corre en un hilo aparte (ver carga_asincrona.py): una pagina de movimientos de la caja en el rango y los
    totales de TODO el rango sumados en la base. Antes se traian todos los movimientos del rango y se sumaban (y se
    ajustaba la altura de cada fila) en el hilo de la ventana."""
    filtros = [CajaMovimiento.id_caja == id_caja]
    if desde:
        filtros.append(CajaMovimiento.fecha_registro >= datetime.combine(desde, datetime.min.time()))
    if hasta:
        filtros.append(CajaMovimiento.fecha_registro <= datetime.combine(hasta, datetime.max.time()))
    resultado = paginar(
        session.query(CajaMovimiento).filter(*filtros),
        pagina,
        POR_PAGINA_HISTORIAL,
        CajaMovimiento.fecha_registro.desc(),
        CajaMovimiento.id_movimiento.desc(),
    )
    entradas, salidas = (
        session.query(
            func.coalesce(
                func.sum(case((CajaMovimiento.tipo_movimiento == "entrada", CajaMovimiento.monto_movimiento), else_=0)),
                0,
            ),
            func.coalesce(
                func.sum(case((CajaMovimiento.tipo_movimiento != "entrada", CajaMovimiento.monto_movimiento), else_=0)),
                0,
            ),
        )
        .filter(*filtros)
        .one()
    )
    resultado["total_entradas"] = Decimal(str(entradas))
    resultado["total_salidas"] = Decimal(str(salidas))
    # El nombre del usuario va resuelto desde aca: al volver al hilo de la ventana la
    # sesion ya se cerro y mov.creador (relacion) no se puede cargar lazy.
    for mov in resultado["items"]:
        creador = mov.creador
        mov.usuario_nombre = creador.nombre_usuario if creador is not None else None
    return resultado


class HistorialMovimientosDialog(CargaAsincronaMixin, QDialog):
    """Dialogo para ver el historial de movimientos de una caja filtrado por fecha."""

    def __init__(
        self,
        session_factory,
        id_caja: int,
        nombre_caja: str,
        usuario: Usuario,
        parent=None,
    ):
        super().__init__(parent)
        self.session_factory = session_factory
        self.id_caja = id_caja
        self.nombre_caja = nombre_caja
        self.usuario = usuario
        self.paginacion = ControlPaginacion()
        self.paginacion.pagina_cambiada.connect(lambda _pagina: self._cargar_historial())

        self.setWindowTitle(f"Historial de Movimientos - {nombre_caja}")
        ajustar_tamano(self, 700, 500, 700)
        self.setStyleSheet(DIALOG_STYLE_HISTORIAL)
        self.setWindowFlags(self.windowFlags() & ~Qt.WindowType.WindowContextHelpButtonHint)

        self._build_ui()
        # Cargar historial directamente
        self._cargar_historial()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(20, 16, 20, 16)
        root.setSpacing(12)

        # Header con filtros de fecha
        header = QHBoxLayout()
        header.setSpacing(12)

        header.addWidget(QLabel("Desde:"))
        self.fecha_desde = QLineEdit()
        self.fecha_desde.setPlaceholderText("DD/MM/YYYY")
        self.fecha_desde.setFixedWidth(120)
        header.addWidget(self.fecha_desde)

        header.addWidget(QLabel("Hasta:"))
        self.fecha_hasta = QLineEdit()
        self.fecha_hasta.setPlaceholderText("DD/MM/YYYY")
        self.fecha_hasta.setFixedWidth(120)
        header.addWidget(self.fecha_hasta)

        btn_filtrar = QPushButton("Filtrar")
        btn_filtrar.setStyleSheet(BUTTON_PRIMARY_QSS)
        btn_filtrar.clicked.connect(self._aplicar_filtro)
        header.addWidget(btn_filtrar)

        btn_hoy = QPushButton("Hoy")
        btn_hoy.setStyleSheet(BUTTON_SECONDARY_QSS)
        btn_hoy.clicked.connect(self._filtrar_hoy)
        header.addWidget(btn_hoy)

        header.addStretch()
        root.addLayout(header)

        # Tabla de movimientos
        self.tabla = QTableWidget(0, 6)
        self.tabla.setHorizontalHeaderLabels(["Fecha", "Tipo", "Descripción", "Monto", "Origen", "Usuario"])
        self.tabla.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.tabla.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.tabla.setAlternatingRowColors(True)
        self.tabla.setShowGrid(False)
        self.tabla.verticalHeader().setVisible(False)
        self.tabla.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        dar_ancho_a_texto(self.tabla)
        self.tabla.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self.tabla.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self.tabla.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        self.tabla.horizontalHeader().setSectionResizeMode(4, QHeaderView.ResizeMode.ResizeToContents)
        self.tabla.horizontalHeader().setSectionResizeMode(5, QHeaderView.ResizeMode.ResizeToContents)
        self.tabla.setWordWrap(True)  # Permitir ajuste de texto
        self.tabla.setStyleSheet(TABLE_QSS)
        aplicar_sombra(self.tabla)
        alinear_encabezados(
            self.tabla,
            {
                0: Qt.AlignmentFlag.AlignLeft,
                1: Qt.AlignmentFlag.AlignLeft,
                2: Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop,
                3: Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignTop,
                4: Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop,
                5: Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop,
            },
        )
        root.addWidget(self.tabla, stretch=1)

        # Footer con resumen
        footer = QHBoxLayout()
        footer.setContentsMargins(0, 8, 0, 0)
        footer.setSpacing(24)

        self.lbl_total_entradas = QLabel("Total Entradas: $0.00")
        self.lbl_total_entradas.setStyleSheet(f"font-size: 13px; font-weight: bold; color: {COLOR_SUCCESS};")

        self.lbl_total_salidas = QLabel("Total Salidas: $0.00")
        self.lbl_total_salidas.setStyleSheet(f"font-size: 13px; font-weight: bold; color: {COLOR_DANGER};")

        self.lbl_saldo = QLabel("Saldo Neto: $0.00")
        self.lbl_saldo.setStyleSheet(f"font-size: 13px; font-weight: bold; color: {COLOR_PRIMARY};")

        footer.addWidget(self.lbl_total_entradas)
        footer.addWidget(self.lbl_total_salidas)
        footer.addStretch()
        footer.addWidget(self.lbl_saldo)
        footer.addWidget(self.paginacion)

        btn_cerrar = QPushButton("Cerrar")
        btn_cerrar.setStyleSheet(BUTTON_SECONDARY_QSS)
        btn_cerrar.clicked.connect(self.accept)
        footer.addWidget(btn_cerrar)

        root.addLayout(footer)

    def _filtrar_hoy(self) -> None:
        hoy = date.today()
        self.fecha_desde.setText(hoy.strftime("%d/%m/%Y"))
        self.fecha_hasta.setText(hoy.strftime("%d/%m/%Y"))
        self._aplicar_filtro()

    def _cargar_historial(self, silencioso: bool = False) -> None:
        # Parsear fechas
        fecha_desde = None
        fecha_hasta = None

        if self.fecha_desde.text().strip():
            try:
                fecha_desde = datetime.strptime(self.fecha_desde.text().strip(), "%d/%m/%Y").date()
            except ValueError:
                MessageBox.warning(self, "Fecha inválida", "El formato de 'Desde' debe ser DD/MM/YYYY")
                return

        if self.fecha_hasta.text().strip():
            try:
                fecha_hasta = datetime.strptime(self.fecha_hasta.text().strip(), "%d/%m/%Y").date()
            except ValueError:
                MessageBox.warning(self, "Fecha inválida", "El formato de 'Hasta' debe ser DD/MM/YYYY")
                return

        # Si no hay fechas, mostrar movimientos de hoy
        if not fecha_desde and not fecha_hasta:
            hoy = date.today()
            fecha_desde = hoy
            fecha_hasta = hoy
            self.fecha_desde.setText(hoy.strftime("%d/%m/%Y"))
            self.fecha_hasta.setText(hoy.strftime("%d/%m/%Y"))

        self.cargar_async(
            "historial",
            _tarea_historial_caja,
            self._mostrar_historial,
            texto_error="No se pudo cargar el historial.",
            silencioso=silencioso,
            id_caja=self.id_caja,
            desde=fecha_desde,
            hasta=fecha_hasta,
            pagina=self.paginacion.pagina,
        )

    def _aplicar_filtro(self) -> None:
        """Botones Filtrar/Hoy: un rango nuevo vuelve a la primera pagina."""
        self.paginacion.reiniciar()
        self._cargar_historial()

    def _mostrar_historial(self, resultado: dict) -> None:
        movimientos = resultado["items"]
        self.paginacion.actualizar_desde(resultado, mostrar_total=True)
        self.tabla.setRowCount(len(movimientos))

        for fila, mov in enumerate(movimientos):
            fecha_str = mov.fecha_registro.strftime("%d/%m/%Y %H:%M")
            self.tabla.setItem(fila, 0, QTableWidgetItem(fecha_str))

            es_entrada = mov.tipo_movimiento == "entrada"
            tipo_item = QTableWidgetItem("Entrada" if es_entrada else "Salida")
            tipo_item.setForeground(Qt.GlobalColor.darkGreen if es_entrada else Qt.GlobalColor.red)
            self.tabla.setItem(fila, 1, tipo_item)

            self.tabla.setItem(fila, 2, QTableWidgetItem(mov.descripcion_movimiento or ""))

            monto = mov.monto_movimiento or Decimal("0.00")
            item_monto = QTableWidgetItem(f"$ {monto:,.2f}")
            item_monto.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            self.tabla.setItem(fila, 3, item_monto)

            # Determinar origen
            origen = "Manual"
            if mov.id_pago_cobro or mov.id_pago_cobro_bcv:
                origen = "Cobro"
            elif mov.id_pago_proveedor:
                origen = "Pago Proveedor"
            elif mov.id_pago_comision:
                origen = "Pago Comisión"
            self.tabla.setItem(fila, 4, QTableWidgetItem(origen))

            self.tabla.setItem(fila, 5, QTableWidgetItem(getattr(mov, "usuario_nombre", None) or "—"))

            # Ajustar altura de la fila para mostrar toda la descripción
            self.tabla.resizeRowToContents(fila)

        total_entradas = resultado["total_entradas"]
        total_salidas = resultado["total_salidas"]
        self.lbl_total_entradas.setText(f"Total Entradas: ${total_entradas:,.2f}")
        self.lbl_total_salidas.setText(f"Total Salidas: ${total_salidas:,.2f}")
        self.lbl_saldo.setText(f"Saldo Neto: ${total_entradas - total_salidas:,.2f}")


def _tarea_estado_cajas(session, id_usuario: int):
    """Corre en un hilo aparte (ver carga_asincrona.py): el estado de cada caja, ya como diccionarios simples.
    El CAJERO solo ve la caja anclada a esta estacion (ver app/utils/caja_local.py); el ADMIN ve todas."""
    estados = CajaService.obtener_estado_cajas(session, id_usuario=id_usuario)
    usuario = session.get(Usuario, id_usuario)
    rol = session.get(Rol, usuario.id_rol) if usuario is not None and usuario.id_rol is not None else None
    if rol is not None and rol.nombre == "CAJERO":
        id_local = obtener_caja_local()
        estados = [e for e in estados if e["id_caja"] == id_local]
    return estados


class CajasPanel(CargaAsincronaMixin, MixinPermisos, QWidget):
    recurso_permisos = "cajas"

    def __init__(self, session_factory, usuario: Usuario, parent=None):
        super().__init__(parent)
        self.session_factory = session_factory
        self.usuario = usuario
        self.setObjectName("ContentArea")
        self._setup_ui()
        QTimer.singleShot(100, self.cargar_cajas)

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        self.cargar_cajas()

    def _setup_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(24, 20, 24, 20)
        root.setSpacing(16)

        root.addWidget(self._make_header())
        root.addWidget(self._make_table())
        root.addWidget(self._make_footer())

        aplicar_fondo_panel(self)

    def _make_header(self) -> QWidget:
        w = QWidget()
        w.setStyleSheet("background: transparent;")
        h = QHBoxLayout(w)
        h.setContentsMargins(0, 0, 0, 0)

        lbl = QLabel("Cajas")
        lbl.setStyleSheet(f"font-size: 22px; font-weight: bold; color: {COLOR_TEXT_DARK};")

        self.lbl_total = QLabel("Cargando…")
        self.lbl_total.setStyleSheet(
            f"color: {COLOR_TEXT_MUTED}; font-size: 13px;"
            f" background-color: {COLOR_TABLE_HEADER}; border-radius: 10px;"
            " padding: 3px 10px;"
        )

        h.addWidget(lbl)
        h.addWidget(self.lbl_total)
        h.addStretch()

        btn_nueva_caja = QPushButton("Nueva Caja")
        btn_nueva_caja.setIcon(qta.icon("fa5s.plus", color="white"))
        btn_nueva_caja.setStyleSheet(BUTTON_PRIMARY_QSS)
        btn_nueva_caja.clicked.connect(self.crear_caja)
        if self._es_admin():
            h.addWidget(btn_nueva_caja)

        btn_refrescar = QPushButton("Actualizar")
        btn_refrescar.setIcon(qta.icon("fa5s.sync-alt", color="white"))
        btn_refrescar.setStyleSheet(BUTTON_PRIMARY_QSS)
        btn_refrescar.clicked.connect(lambda: self.cargar_cajas())
        h.addWidget(btn_refrescar)
        return w

    def _make_table(self) -> QTableWidget:
        self.tabla = QTableWidget(0, len(COLS_VISIBLES))
        self.tabla.setHorizontalHeaderLabels(COLS_VISIBLES)
        alinear_encabezados(
            self.tabla,
            {
                0: Qt.AlignmentFlag.AlignLeft,
                1: Qt.AlignmentFlag.AlignLeft,
                2: Qt.AlignmentFlag.AlignCenter,
                3: Qt.AlignmentFlag.AlignLeft,
                4: Qt.AlignmentFlag.AlignLeft,
                5: Qt.AlignmentFlag.AlignRight,
                6: Qt.AlignmentFlag.AlignRight,
                7: Qt.AlignmentFlag.AlignRight,
                8: Qt.AlignmentFlag.AlignLeft,
            },
        )
        self.tabla.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.tabla.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.tabla.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.tabla.setAlternatingRowColors(True)
        self.tabla.setShowGrid(False)
        self.tabla.verticalHeader().setVisible(False)
        self.tabla.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        dar_ancho_a_texto(self.tabla)
        self.tabla.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self.tabla.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.Fixed)
        self.tabla.setColumnWidth(2, 100)
        self.tabla.setStyleSheet(TABLE_QSS)
        aplicar_sombra(self.tabla)
        self.tabla.verticalHeader().setDefaultSectionSize(45)
        return self.tabla

    def _make_footer(self) -> QWidget:
        w = QWidget()
        w.setStyleSheet("background: transparent;")
        h = QHBoxLayout(w)
        h.setContentsMargins(0, 0, 0, 0)
        h.addStretch()

        self.btn_movimiento = QPushButton("Movimiento Manual")
        self.btn_movimiento.setIcon(qta.icon("fa5s.exchange-alt", color=COLOR_TEXT_DARK))
        self.btn_movimiento.setStyleSheet(BUTTON_SECONDARY_QSS)
        self.btn_movimiento.clicked.connect(self.registrar_movimiento_manual)

        btn_historial = QPushButton("Ver Historial")
        btn_historial.setIcon(qta.icon("fa5s.history", color=COLOR_TEXT_DARK))
        btn_historial.setStyleSheet(BUTTON_SECONDARY_QSS)
        btn_historial.clicked.connect(self.ver_historial_movimientos)

        btn_editar = QPushButton("Editar")
        btn_editar.setIcon(qta.icon("fa5s.edit", color=COLOR_TEXT_DARK))
        btn_editar.setStyleSheet(BUTTON_SECONDARY_QSS)
        btn_editar.clicked.connect(self.editar_caja_seleccionada)

        btn_cerrar = QPushButton("Cerrar Turno")
        btn_cerrar.setIcon(qta.icon("fa5s.lock", color="white"))
        btn_cerrar.setStyleSheet(BUTTON_PRIMARY_QSS)
        btn_cerrar.clicked.connect(self.cerrar_turno_seleccionado)

        if self._puede("crear"):
            h.addWidget(self.btn_movimiento)
        h.addWidget(btn_historial)
        if self._puede("editar"):
            h.addWidget(btn_editar)
        if self._es_admin_o_cajero():
            h.addWidget(btn_cerrar)
        return w

    def crear_caja(self) -> None:
        if not self._exigir_admin("Solo un administrador puede crear cajas."):
            return
        dialogo = CajaFormDialog(parent=self)
        if not dialogo.exec():
            return
        nombre = dialogo.get_nombre()

        session = self.session_factory()
        try:
            caja = CajaService.crear_caja(session, nombre, id_usuario=self.usuario.id_usuario)
            self.cargar_cajas()
            MessageBox.information(
                self,
                "Caja creada",
                f"La caja '{caja.nombre_caja}' fue creada correctamente.",
            )
        except ValueError as exc:
            session.rollback()
            MessageBox.warning(self, "Dato inválido", str(exc))
        except PermisoDenegadoError as exc:
            session.rollback()
            MessageBox.warning(self, "Sin permiso", str(exc))
        except Exception:
            session.rollback()
            logger.exception("Fallo al crear la caja")
            MessageBox.critical(self, "Error", "No se pudo crear la caja.")
        finally:
            session.close()

    def editar_caja_seleccionada(self) -> None:
        if not self._exigir_permiso("editar", "No tienes permiso para editar cajas."):
            return
        id_caja = self._fila_seleccionada_id()
        if id_caja is None:
            return

        session = self.session_factory()
        try:
            caja = session.get(Caja, id_caja)
            if caja is None:
                MessageBox.warning(self, "Error", "Caja no encontrada.")
                return
            dialogo = CajaFormDialog(parent=self, nombre_actual=caja.nombre_caja or "")
            if not dialogo.exec():
                return
            nombre = dialogo.get_nombre()
            CajaService.actualizar_nombre_caja(
                session,
                id_caja=id_caja,
                nombre_caja=nombre,
                id_usuario=self.usuario.id_usuario,
            )
            self.cargar_cajas()
            MessageBox.information(self, "Caja actualizada", f"La caja fue renombrada a '{nombre}'.")
        except ValueError as exc:
            session.rollback()
            MessageBox.warning(self, "Dato inválido", str(exc))
        except PermisoDenegadoError as exc:
            session.rollback()
            MessageBox.warning(self, "Sin permiso", str(exc))
        except Exception:
            session.rollback()
            logger.exception("Fallo al editar la caja %s", id_caja)
            MessageBox.critical(self, "Error", "No se pudo editar la caja.")
        finally:
            session.close()

    def cargar_cajas(self, silencioso: bool = False, sincrono: bool = False) -> None:
        self.cargar_async(
            "cajas",
            _tarea_estado_cajas,
            self._poblar_tabla,
            texto_error="No se pudo cargar el estado de las cajas.",
            texto_sin_permiso="No tienes permiso para consultar cajas.",
            silencioso=silencioso,
            sincrono=sincrono,
            id_usuario=self.usuario.id_usuario,
        )

    def _poblar_tabla(self, estados: list[dict]) -> None:
        self.tabla.setRowCount(len(estados))
        for fila, est in enumerate(estados):
            item_id = QTableWidgetItem(str(est["id_caja"]))
            item_id.setTextAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
            self.tabla.setItem(fila, 0, item_id)

            item_nombre = QTableWidgetItem(est["nombre_caja"] or "")
            item_nombre.setTextAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
            self.tabla.setItem(fila, 1, item_nombre)

            color = COLOR_SUCCESS if est["estado"] == "ABIERTA" else COLOR_DANGER
            badge = EstadoBadge(est["estado"].capitalize(), color)
            self.tabla.setCellWidget(fila, 2, badge)

            item_cajero = QTableWidgetItem(est["cajero"] or "—")
            item_cajero.setTextAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
            self.tabla.setItem(fila, 3, item_cajero)

            apertura = est.get("fecha_apertura")
            item_apertura = QTableWidgetItem(apertura.strftime("%d/%m/%Y %H:%M") if apertura else "—")
            item_apertura.setTextAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
            self.tabla.setItem(fila, 4, item_apertura)

            saldo_apertura = est["saldo_apertura"]
            item_saldo_apertura = QTableWidgetItem(f"$ {saldo_apertura:,.2f}" if saldo_apertura is not None else "—")
            item_saldo_apertura.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            self.tabla.setItem(fila, 5, item_saldo_apertura)

            saldo_cierre = est["saldo_cierre"]
            item_saldo_cierre = QTableWidgetItem(f"$ {saldo_cierre:,.2f}" if saldo_cierre is not None else "—")
            item_saldo_cierre.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            self.tabla.setItem(fila, 6, item_saldo_cierre)

            item_movimientos = QTableWidgetItem(str(est["cantidad_movimientos"]))
            item_movimientos.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            self.tabla.setItem(fila, 7, item_movimientos)

            item_equipo = QTableWidgetItem(est.get("equipo") or "—")
            item_equipo.setTextAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
            self.tabla.setItem(fila, 8, item_equipo)

        self.lbl_total.setText(f"{len(estados)} caja{'s' if len(estados) != 1 else ''}")

    def _fila_seleccionada_id(self) -> int | None:
        filas = self.tabla.selectionModel().selectedRows()
        if not filas:
            MessageBox.information(self, "Selección requerida", "Selecciona una caja de la lista.")
            return None
        item = self.tabla.item(filas[0].row(), 0)
        if item is None:
            return None
        return int(item.text())

    def cerrar_turno_seleccionado(self) -> None:
        if not self._exigir_admin_o_cajero("Solo un administrador o cajero puede cerrar el turno de una caja."):
            return
        id_caja = self._fila_seleccionada_id()
        if id_caja is None:
            return

        session = self.session_factory()
        try:
            print(f"DEBUG: Cerrando turno para caja id={id_caja}")
            caja = session.get(Caja, id_caja)
            if caja is None:
                MessageBox.warning(self, "Error", "Caja no encontrada.")
                return
            if caja.fecha_apertura is None or caja.fecha_cierre is not None:
                MessageBox.information(
                    self,
                    "Sin turno abierto",
                    f"La caja '{caja.nombre_caja}' no tiene un turno abierto.",
                )
                return

            print(f"DEBUG: Abriendo diálogo de cierre para caja {caja.nombre_caja}")
            dialogo = CajaCierreDialog(session, caja, self.usuario.id_usuario, parent=self)
            print(f"DEBUG: Diálogo ejecutado, cerrada={dialogo.cerrada}")
            if dialogo.exec() and dialogo.cerrada:
                MessageBox.information(
                    self,
                    "Turno cerrado",
                    f"El turno de '{caja.nombre_caja}' se cerró correctamente.",
                )
                self.cargar_cajas()
        except PermisoDenegadoError as exc:
            print(f"DEBUG: PermisoDenegadoError: {str(exc)}")
            MessageBox.warning(self, "Sin permiso", str(exc))
        except Exception as exc:
            import traceback

            print(f"DEBUG: Exception al cerrar turno: {str(exc)}")
            print(traceback.format_exc())
            logger.exception("Fallo al cerrar el turno de la caja %s", id_caja)
            MessageBox.critical(self, "Error", f"No se pudo cerrar el turno de caja: {str(exc)}")
        finally:
            session.close()

    def registrar_movimiento_manual(self) -> None:
        if not self._exigir_permiso("crear", "No tienes permiso para registrar movimientos de caja."):
            return
        id_caja = self._fila_seleccionada_id()
        if id_caja is None:
            return

        self.btn_movimiento.setEnabled(False)
        session = self.session_factory()
        try:
            caja = session.get(Caja, id_caja)
            if caja is None:
                MessageBox.warning(self, "Error", "Caja no encontrada.")
                return
            if caja.fecha_apertura is None or caja.fecha_cierre is not None:
                MessageBox.warning(
                    self,
                    "Sin turno abierto",
                    f"La caja '{caja.nombre_caja}' no tiene un turno abierto.",
                )
                return

            dialogo = MovimientoManualDialog(parent=self)
            if not dialogo.exec():
                return
            datos = dialogo.get_data()

            es_salida = datos["tipo"] == "salida"
            if not confirmar_operacion(
                self,
                Resumen(
                    "Confirmar movimiento de caja",
                    "Registrar movimiento",
                    subtitulo=caja.nombre_caja,
                    icono="fa5s.cash-register",
                    monto=("Sale de la caja" if es_salida else "Entra a la caja", monto_usd(datos["monto"])),
                    datos=[("Tipo", dialogo.tipo_combo.currentText()), ("Descripción", datos["descripcion"])],
                    aviso="Una vez registrado, el movimiento no se puede anular desde el sistema.",
                ),
            ):
                return

            CajaService.registrar_movimiento_manual(
                session,
                id_caja=id_caja,
                tipo=datos["tipo"],
                monto=datos["monto"],
                descripcion=datos["descripcion"],
                id_usuario=self.usuario.id_usuario,
            )
            self.cargar_cajas()
        except ValueError as exc:
            session.rollback()
            MessageBox.warning(self, "Dato inválido", str(exc))
        except PermisoDenegadoError:
            session.rollback()
            MessageBox.warning(
                self,
                "Sin permiso",
                "No tienes permiso para registrar movimientos de caja.",
            )
        except Exception:
            session.rollback()
            logger.exception("Fallo al registrar movimiento manual de caja %s", id_caja)
            MessageBox.critical(self, "Error", "No se pudo registrar el movimiento de caja.")
        finally:
            self.btn_movimiento.setEnabled(True)
            session.close()

    def ver_historial_movimientos(self) -> None:
        id_caja = self._fila_seleccionada_id()
        if id_caja is None:
            return

        try:
            session = self.session_factory()
            try:
                caja = session.get(Caja, id_caja)
                if caja is None:
                    MessageBox.warning(self, "Error", "Caja no encontrada.")
                    return

                nombre_caja = caja.nombre_caja or f"Caja {id_caja}"
                print(f"Abriendo historial para caja: {nombre_caja} (id: {id_caja})")
                dialogo = HistorialMovimientosDialog(
                    self.session_factory,
                    id_caja,
                    nombre_caja,
                    self.usuario,
                    parent=self,
                )
                dialogo.exec()
            finally:
                session.close()
        except Exception as e:
            import traceback

            logger.exception("Fallo al abrir historial de movimientos para caja %s", id_caja)
            print(f"Error al abrir historial: {str(e)}")
            print(traceback.format_exc())
            MessageBox.critical(self, "Error", f"No se pudo abrir el historial de movimientos: {str(e)}")
