"""
Panel del modulo Cuentas por Cobrar BCV: analogo a cuentas_por_cobrar_panel.py,
pero para las cuentas con precios incrementados por porcentaje BCV.
"""

import logging
from datetime import date
from decimal import Decimal

import qtawesome as qta
from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QShowEvent
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QDialog,
    QFileDialog,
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
from sqlalchemy.orm import joinedload, object_session

from app.db.models import Cliente, CuentaPorCobrarBCV, FacturaVenta, Usuario
from app.services.db_utils import reintentar_en_deadlock
from app.services.empresa import EmpresaService
from app.services.exportacion import exportar_excel, exportar_pdf
from app.services.moneda_cuentas import (
    METODOS_EN_DOLARES,
    filtrar_cuentas_por_metodo,
    moneda_pago_por_tasa,
    moneda_para_metodo,
    nombre_moneda,
)
from app.services.notas_credito import NotaCreditoService
from app.services.pagos_bcv import PagoBCVService
from app.services.permisos import PermisoDenegadoError
from app.services.tasas import TasaService
from app.services.tesoreria import BancoService, CajaService
from app.ui.animaciones import liberar_boton, ocupar_boton
from app.ui.carga_asincrona import CargaAsincronaMixin, sesion_para_dialogo
from app.ui.confirmacion import CambioDeSaldo, Resumen, confirmar_operacion, monto_usd
from app.ui.conversion_bolivares import ConversionBolivaresMixin
from app.ui.factura_detalle_dialog import VerFacturaDesdeFilaMixin
from app.ui.filtros_catalogo import llenar_combo_vendedores, tarea_vendedores_para_filtro
from app.ui.historial_cliente_window import VISTA_ESTADO_CUENTA, HistorialClienteWindow
from app.ui.message_box import MessageBox
from app.ui.numeric_inputs import NumericFieldType, NumericLineEdit, _as_decimal
from app.ui.paginacion import ControlPaginacion, MixinPaginacion
from app.ui.pago_linea_dialog import METODOS_PAGO, METODOS_QUE_REQUIEREN_CAJA
from app.ui.pantalla import ajustar_tamano, hacer_desplazable
from app.ui.permisos_ui import MixinPermisos, tiene_permiso
from app.ui.referencia_duplicada import advertir_referencia_duplicada
from app.ui.seleccionar_cliente_dialog import SeleccionarClienteDialog
from app.ui.styles import (
    ASTERISCO_REQUERIDO,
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
    COLOR_TEXT_DARK_SLATE,
    COLOR_TEXT_LIGHT,
    COLOR_TEXT_MEDIUM,
    COLOR_TEXT_MUTED,
    COLOR_WARNING,
    COLOR_WHITE,
    FONT_FAMILY,
    ICON_CHEVRON_DOWN_URL,
    SEARCH_QSS,
    TABLE_QSS,
    EstadoBadge,
    alinear_encabezados,
    aplicar_fondo_panel,
    aplicar_sombra,
    dar_ancho_a_texto,
    estilizar_tarjeta,
    fijar_columna_estado,
)
from app.ui.toolbar_popups import BotonExportar, BotonFiltros

logger = logging.getLogger(__name__)

POR_PAGINA = 20

COLORES_ESTADO_CXC_BCV = {
    "pendiente": COLOR_WARNING,
    "parcial": COLOR_PRIMARY,
    "pagada": COLOR_SUCCESS,
    "vencida": COLOR_DANGER,
    "a favor": COLOR_SUCCESS,
}

ESTADOS_FILTRO = [
    ("Todos los estados", None),
    ("Pendiente", "pendiente"),
    ("Parcial", "parcial"),
    ("Vencida", "vencida"),
    ("Pagada", "pagada"),
]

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
QLabel.FormLabel {{
    font-size: 12px;
    font-weight: 600;
    color: {COLOR_TEXT_DARK_SLATE};
    margin-bottom: 2px;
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
QLineEdit:focus, QComboBox:focus {{
    border: 1.5px solid {COLOR_PRIMARY};
}}
QLineEdit:disabled, QComboBox:disabled {{
    background-color: {COLOR_CONTENT_BG};
    color: {COLOR_TEXT_LIGHT};
}}
QComboBox::drop-down {{
    border: none;
    width: 22px;
}}
QComboBox::down-arrow {{
    image: url({ICON_CHEVRON_DOWN_URL});
    width: 12px;
    height: 12px;
    margin-right: 6px;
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


class PagoCobroBCVDialog(ConversionBolivaresMixin, QDialog):
    """Un unico pago en USD contra el saldo_pendiente de una CuentaPorCobrarBCV."""

    def __init__(
        self,
        session_factory,
        id_usuario: int | None,
        cuenta: CuentaPorCobrarBCV,
        tasa_bcv: float | None = None,
        parent=None,
    ):
        super().__init__(parent)
        self.session_factory = session_factory
        self.id_usuario = id_usuario
        self.cuenta = cuenta
        self.tasa_bcv = tasa_bcv
        self.pago_creado = None
        self._cajas_abiertas: list = []
        self._cuentas_activas: list = []
        self._tasas_disponibles: list = []
        self._id_tasa_seleccionada: int | None = None

        self.setWindowTitle("Registrar Cobro BCV")
        ajustar_tamano(self, 420, 550)
        self.setStyleSheet(DIALOG_STYLE)
        self.setWindowFlags(self.windowFlags() & ~Qt.WindowType.WindowContextHelpButtonHint)
        self._build_ui()
        hacer_desplazable(self)
        self._cargar_origenes()
        self._cargar_tasas()
        self._toggle_origen()
        self._toggle_campos_bolivares()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(20, 16, 20, 16)
        root.setSpacing(12)

        cliente = self.cuenta.factura.cliente if self.cuenta.factura else None
        lbl_titulo = QLabel(f"Cobrar BCV a {cliente.nombre_razon_social if cliente else 'cliente'}")
        lbl_titulo.setStyleSheet(f"font-size: 16px; font-weight: bold; color: {COLOR_TEXT_DARK};")
        root.addWidget(lbl_titulo)

        card = QWidget()
        card.setObjectName("SectionCard")
        aplicar_sombra(card)
        layout = QVBoxLayout(card)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(8)

        numero_factura = self.cuenta.factura.numero_factura if self.cuenta.factura else ""
        porcentaje = f"{float(self.cuenta.porcentaje):.2f}%" if self.cuenta.porcentaje else "N/A"
        total_factura = self.cuenta.factura.total_venta if self.cuenta.factura else Decimal("0.00")
        total_text = f"Factura: {numero_factura} | Porcentaje BCV: {porcentaje} | Total: ${float(total_factura):,.2f}"
        lbl_factura = QLabel(total_text)
        lbl_factura.setStyleSheet(f"font-size: 12px; color: {COLOR_TEXT_MUTED};")
        layout.addWidget(lbl_factura)

        saldo_pendiente = _as_decimal(self.cuenta.saldo_pendiente)
        texto_saldo = f"Saldo pendiente BCV: ${float(saldo_pendiente):,.2f}"
        if self.tasa_bcv:
            tasa_decimal = Decimal(str(self.tasa_bcv)) if not isinstance(self.tasa_bcv, Decimal) else self.tasa_bcv
            monto_bs = saldo_pendiente * tasa_decimal
            texto_saldo += f"  (Bs {float(monto_bs):,.2f})"
        lbl_saldo = QLabel(texto_saldo)
        lbl_saldo.setStyleSheet(f"font-size: 13px; font-weight: 600; color: {COLOR_TEXT_MUTED};")
        layout.addWidget(lbl_saldo)

        lbl_metodo = QLabel(f"Método de Pago {ASTERISCO_REQUERIDO}")
        lbl_metodo.setProperty("class", "FormLabel")
        self.metodo_combo = QComboBox()
        for etiqueta, valor in METODOS_PAGO:
            self.metodo_combo.addItem(etiqueta, valor)
        self.metodo_combo.setFixedHeight(32)
        self.metodo_combo.currentIndexChanged.connect(self._on_metodo_cambiado)
        layout.addWidget(lbl_metodo)
        layout.addWidget(self.metodo_combo)

        lbl_monto = QLabel(f"Monto (USD) {ASTERISCO_REQUERIDO}")
        lbl_monto.setProperty("class", "FormLabel")
        self.monto_input = NumericLineEdit(NumericFieldType.AMOUNT, min_value=Decimal("0.01"), prefix="$ ")
        self.monto_input.set_value(saldo_pendiente)
        self.monto_input.setFixedHeight(32)
        self.monto_input.valueChanged.connect(self._calcular_bolivares_desde_usd)
        layout.addWidget(lbl_monto)
        layout.addWidget(self.monto_input)

        # Campos para cálculo en bolivares (visible para todos los pagos bancarios)
        self.campos_bolivares_widget = QWidget()
        self.campos_bolivares_widget.setVisible(False)
        campos_bolivares_layout = QVBoxLayout(self.campos_bolivares_widget)
        campos_bolivares_layout.setContentsMargins(0, 0, 0, 0)
        campos_bolivares_layout.setSpacing(8)

        fila_bolivares = QHBoxLayout()
        fila_bolivares.setSpacing(8)

        col_bolivares = QVBoxLayout()
        self.lbl_bolivares = QLabel("Monto (Bs)")
        self.lbl_bolivares.setProperty("class", "FormLabel")
        self.bolivares_input = NumericLineEdit(NumericFieldType.AMOUNT, max_value=Decimal("999999999999"))
        self.bolivares_input.setFixedHeight(32)
        self.bolivares_input.valueChanged.connect(self._calcular_monto_usd)
        col_bolivares.addWidget(self.lbl_bolivares)
        col_bolivares.addWidget(self.bolivares_input)

        col_tasa = QVBoxLayout()
        self.lbl_tasa_campo = QLabel("Tasa del día (Bs/USD)")
        self.lbl_tasa_campo.setProperty("class", "FormLabel")
        self.tasa_input = NumericLineEdit(NumericFieldType.RATE)
        self.tasa_input.setFixedHeight(32)
        self.tasa_input.valueChanged.connect(self._calcular_monto_usd)
        col_tasa.addWidget(self.lbl_tasa_campo)
        col_tasa.addWidget(self.tasa_input)

        fila_bolivares.addLayout(col_bolivares, stretch=1)
        fila_bolivares.addLayout(col_tasa, stretch=1)
        campos_bolivares_layout.addLayout(fila_bolivares)

        # Selector de tasas disponibles
        fila_tasa_selector = QHBoxLayout()
        fila_tasa_selector.setSpacing(8)
        lbl_usar_tasa = QLabel("Usar tasa:")
        lbl_usar_tasa.setStyleSheet("font-size: 12px; color: #64748B;")
        self.tasa_combo = QComboBox()
        self.tasa_combo.setFixedHeight(32)
        self.tasa_combo.addItem("-- Seleccionar --")
        self.tasa_combo.currentIndexChanged.connect(self._on_tasa_seleccionada)
        fila_tasa_selector.addWidget(lbl_usar_tasa)
        fila_tasa_selector.addWidget(self.tasa_combo)
        fila_tasa_selector.addStretch()
        campos_bolivares_layout.addLayout(fila_tasa_selector)

        layout.addWidget(self.campos_bolivares_widget)

        lbl_origen = QLabel(f"Origen {ASTERISCO_REQUERIDO}")
        lbl_origen.setProperty("class", "FormLabel")
        self.origen_combo = QComboBox()
        self.origen_combo.setFixedHeight(32)
        self.origen_combo.currentIndexChanged.connect(self._toggle_campos_bolivares)
        layout.addWidget(lbl_origen)
        layout.addWidget(self.origen_combo)

        lbl_ref = QLabel("Referencia")
        lbl_ref.setProperty("class", "FormLabel")
        self.referencia_input = QLineEdit()
        self.referencia_input.setPlaceholderText("Opcional")
        self.referencia_input.setFixedHeight(32)
        self.referencia_input.setMaxLength(100)
        layout.addWidget(lbl_ref)
        layout.addWidget(self.referencia_input)

        lbl_desc = QLabel("Descripción")
        lbl_desc.setProperty("class", "FormLabel")
        self.descripcion_input = QLineEdit()
        self.descripcion_input.setPlaceholderText("Opcional")
        self.descripcion_input.setFixedHeight(32)
        self.descripcion_input.setMaxLength(255)  # columna descripcion VARCHAR(255)
        layout.addWidget(lbl_desc)
        layout.addWidget(self.descripcion_input)

        root.addWidget(card, stretch=1)

        footer = QHBoxLayout()
        footer.addStretch()
        btn_cancelar = QPushButton("Cancelar")
        btn_cancelar.setObjectName("BtnSecondary")
        btn_cancelar.setFixedHeight(34)
        btn_cancelar.setAutoDefault(False)
        btn_cancelar.clicked.connect(self.reject)
        self.btn_cobrar = QPushButton("Registrar Cobro BCV")
        self.btn_cobrar.setObjectName("BtnPrimary")
        self.btn_cobrar.setFixedHeight(34)
        self.btn_cobrar.setAutoDefault(False)
        self.btn_cobrar.clicked.connect(self._validar_y_aceptar)
        footer.addWidget(btn_cancelar)
        footer.addWidget(self.btn_cobrar)
        root.addLayout(footer)

    def _cargar_origenes(self) -> None:
        try:
            session = self.session_factory()
            try:
                cajas = CajaService.listar_cajas(session, id_usuario=self.id_usuario)
            finally:
                session.close()
        except PermisoDenegadoError:
            cajas = []
        self._cajas_abiertas = [c for c in cajas if c.fecha_apertura is not None and c.fecha_cierre is None]
        try:
            session = self.session_factory()
            try:
                cuentas = BancoService.listar_cuentas(session, id_usuario=self.id_usuario)
            finally:
                session.close()
        except PermisoDenegadoError:
            cuentas = []
        self._cuentas_activas = [c for c in cuentas if (c.estado_cuenta or "ACTIVO") == "ACTIVO"]

    def _cargar_tasas(self) -> None:
        """Carga las tasas actuales (BCV, paralelo y COP) en el combo."""
        try:
            session = self.session_factory()
            try:
                from app.db.models import ControlDeTasa

                # Obtener la tasa más reciente
                tasa_registro = (
                    session.query(ControlDeTasa)
                    .order_by(ControlDeTasa.fecha_tasa.desc(), ControlDeTasa.id_tasa.desc())
                    .first()
                )
            finally:
                session.close()
        except Exception:
            tasa_registro = None

        self.tasa_combo.blockSignals(True)
        self.tasa_combo.clear()
        self.tasa_combo.addItem("-- Seleccionar --")

        if tasa_registro:
            # Agregar tasa BCV
            if tasa_registro.tasa_dolar_bcv:
                tasa_bcv = _as_decimal(tasa_registro.tasa_dolar_bcv)
                etiqueta_bcv = f"BCV: {float(tasa_bcv):,.2f}"
                self.tasa_combo.addItem(etiqueta_bcv, (tasa_registro.id_tasa, float(tasa_bcv)))
            # Agregar tasa paralelo
            if tasa_registro.tasa_dolar_paralelo:
                tasa_paralelo = _as_decimal(tasa_registro.tasa_dolar_paralelo)
                etiqueta_paralelo = f"Paralelo: {float(tasa_paralelo):,.2f}"
                self.tasa_combo.addItem(
                    etiqueta_paralelo,
                    (tasa_registro.id_tasa, float(tasa_paralelo)),
                )
            # Agregar tasa COP
            if tasa_registro.tasa_cop:
                tasa_cop = _as_decimal(tasa_registro.tasa_cop)
                etiqueta_cop = f"COP: {float(tasa_cop):,.2f}"
                self.tasa_combo.addItem(etiqueta_cop, (tasa_registro.id_tasa, float(tasa_cop)))

        self.tasa_combo.blockSignals(False)

        # Pre-seleccionar la tasa BCV si está disponible
        if self.tasa_bcv:
            self.tasa_input.set_value(self.tasa_bcv)

    def _on_metodo_cambiado(self) -> None:
        self._toggle_origen()
        self._toggle_campos_bolivares()

    def _toggle_origen(self) -> None:
        metodo = self.metodo_combo.currentData()
        requiere_caja = metodo in METODOS_QUE_REQUIEREN_CAJA
        self.origen_combo.blockSignals(True)
        self.origen_combo.clear()
        if requiere_caja:
            if not self._cajas_abiertas:
                self.origen_combo.addItem("Sin cajas abiertas")
                self.origen_combo.setEnabled(False)
            else:
                self.origen_combo.setEnabled(True)
                for caja in self._cajas_abiertas:
                    self.origen_combo.addItem(
                        caja.nombre_caja or f"Caja {caja.id_caja}",
                        ("caja", caja.id_caja),
                    )
        else:
            moneda_requerida = moneda_para_metodo(metodo, moneda_pago_por_tasa(self.tasa_combo.currentText()))
            cuentas = filtrar_cuentas_por_metodo(
                self._cuentas_activas, metodo, moneda_pago_por_tasa(self.tasa_combo.currentText())
            )
            if not cuentas:
                self.origen_combo.addItem(f"Sin cuentas bancarias en {nombre_moneda(moneda_requerida)}")
                self.origen_combo.setEnabled(False)
            else:
                self.origen_combo.setEnabled(True)
                for cuenta in cuentas:
                    nombre_banco = cuenta.banco.nombre_banco if cuenta.banco else "Banco"
                    self.origen_combo.addItem(
                        f"{nombre_banco} - ...{cuenta.numero_cuenta[-4:]}",
                        ("banco", cuenta.id_cuenta),
                    )
        self.origen_combo.blockSignals(False)
        # Actualizar campos de bolivares cuando cambia el origen
        self._toggle_campos_bolivares()

    def _toggle_campos_bolivares(self) -> None:
        """Muestra/oculta los campos de bolivares según el método de pago y origen."""
        metodo = self.metodo_combo.currentData()
        origen = self.origen_combo.currentData()

        # Mostrar campos de bolivares para todos los métodos bancarios (no efectivo)
        # Esto incluye: transferencia, zelle, binance, punto_de_venta
        es_banco = origen is not None and origen[0] == "banco"
        es_efectivo = metodo == "efectivo"

        mostrar_bolivares = es_banco and not es_efectivo
        self.campos_bolivares_widget.setVisible(bool(mostrar_bolivares))

        self._aplicar_modo_conversion(mostrar_bolivares)
        if mostrar_bolivares and self._id_tasa_seleccionada is None and self.tasa_combo.count() > 1:
            self.tasa_combo.setCurrentIndex(1)  # el indice 0 es "-- Seleccionar --"; dispara _on_tasa_seleccionada

    def _on_tasa_seleccionada(self) -> None:
        """Carga la tasa seleccionada del combo al campo de tasa y calcula bolivares."""
        tasa_data = self.tasa_combo.currentData()
        if tasa_data is not None:
            id_tasa, valor_tasa = tasa_data
            self._id_tasa_seleccionada = id_tasa
            if self._cambio_la_moneda_de_la_tasa():
                self._toggle_origen()
            self.tasa_input.set_value(valor_tasa)
            # Calcular automáticamente el monto en bolivares
            monto_usd = self.monto_input.get_value() or Decimal("0")
            if valor_tasa > 0 and monto_usd > 0:
                bolivares = monto_usd * Decimal(str(valor_tasa))
                self.bolivares_input.set_value(bolivares)
            self._calcular_monto_usd()

    def _validar_y_aceptar(self) -> None:
        origen = self.origen_combo.currentData()
        if origen is None:
            MessageBox.warning(self, "Campo requerido", "Seleccione el origen del pago.")
            return

        monto = self.monto_input.get_value()
        if monto is None or monto <= 0:
            MessageBox.warning(self, "Monto inválido", "El monto debe ser mayor a cero.")
            return

        tipo_origen, id_origen = origen
        id_cuenta_bancaria = id_origen if tipo_origen == "banco" else None
        id_caja = id_origen if tipo_origen == "caja" else None

        metodo_pago = self.metodo_combo.currentData()
        referencia = self.referencia_input.text().strip() or None

        # Variables para guardar datos de conversión
        monto_moneda_origen = None
        monto_bolivares = None
        tasa_cambio = None
        id_tasa = None

        # Si es pago bancario (no efectivo), guardar bolivares y tasa seleccionada
        # Esto incluye: transferencia, zelle, binance, punto_de_venta
        if metodo_pago != "efectivo" and tipo_origen == "banco":
            bolivares = self.bolivares_input.get_value() or Decimal("0")
            tasa = self.tasa_input.get_value() or Decimal("0")

            # Si no hay tasa manual, usar la tasa seleccionada del combo
            if tasa == 0 and self._id_tasa_seleccionada:
                tasa_data = self.tasa_combo.currentData()
                if tasa_data:
                    _, valor_tasa = tasa_data
                    tasa = Decimal(str(valor_tasa))

            # Calcular bolivares si no se ingresaron pero hay tasa
            if bolivares == 0 and tasa > 0:
                bolivares = (self.monto_input.get_value() or Decimal("0")) * tasa

            # Siempre guardar los valores para pagos bancarios
            # Esto asegura que el trigger tenga los datos para crear el movimiento bancario
            if bolivares > 0:
                # moneda se manda como VES mas abajo: monto_moneda_origen va en la misma moneda
                monto_moneda_origen = bolivares
                monto_bolivares = bolivares
            if tasa > 0:
                tasa_cambio = tasa
            # Siempre guardar el ID de la tasa si está seleccionada
            id_tasa = self._id_tasa_seleccionada

        # Zelle y Binance se pagan en dolares: ahi no se muestra un equivalente en otra moneda.
        equivalente = None
        if monto_bolivares and metodo_pago not in METODOS_EN_DOLARES:
            equivalente = f"{monto_bolivares:,.2f}"
        factura = self.cuenta.factura
        cliente = factura.cliente.nombre_razon_social if factura and factura.cliente else None
        if not confirmar_operacion(
            self,
            Resumen(
                "Confirmar cobro BCV",
                "Registrar cobro",
                subtitulo=" · ".join(filter(None, [cliente, factura.numero_factura if factura else None])),
                icono="fa5s.hand-holding-usd",
                saldo=CambioDeSaldo("Saldo de la factura", self.cuenta.saldo_pendiente, "Este cobro", monto or 0),
                datos=[
                    ("Método", self.metodo_combo.currentText()),
                    ("Entra en", self.origen_combo.currentText()),
                    ("Monto en moneda local", equivalente),
                    ("Referencia", referencia),
                ],
                aviso="Una vez registrado, el cobro no se puede anular desde el sistema.",
            ),
        ):
            return

        try:
            session = self.session_factory()
            try:
                if referencia and not advertir_referencia_duplicada(self, session, referencia):
                    return
                reintentar_en_deadlock(
                    lambda: PagoBCVService.registrar_pago_cobro_bcv(
                        session=session,
                        id_cuenta_por_cobrar=self.cuenta.id_cuenta_por_cobrar,
                        monto=monto,
                        metodo_pago=metodo_pago,
                        moneda=(moneda_pago_por_tasa(self.tasa_combo.currentText()) or "VES")
                        if monto_moneda_origen is not None
                        else "USD",
                        monto_moneda_origen=monto_moneda_origen,
                        monto_bolivares=monto_bolivares,
                        tasa_cambio=tasa_cambio,
                        id_cuenta_bancaria=id_cuenta_bancaria,
                        id_caja=id_caja,
                        id_tasa=id_tasa,
                        referencia=referencia,
                        descripcion=self.descripcion_input.text().strip() or None,
                        id_usuario=self.id_usuario,
                    ),
                    session=session,
                )
                self.pago_creado = True
                MessageBox.information(self, "Cobro registrado", "El cobro BCV se registró correctamente.")
                self.accept()
            finally:
                session.close()
        except ValueError as e:
            MessageBox.warning(self, "Error", str(e))
        except Exception as e:
            logger.exception("Error al registrar cobro BCV")
            MessageBox.critical(self, "Error", f"No se pudo registrar el cobro: {str(e)}")


class SeleccionarCuentaBCVDialog(QDialog):
    """Diálogo para seleccionar una cuenta individual de un cliente."""

    def __init__(self, cuentas: list, tasa_bcv: float | None = None, parent=None):
        super().__init__(parent)
        self.cuentas = cuentas
        self.tasa_bcv = tasa_bcv
        self.cuenta_seleccionada = None

        self.setWindowTitle("Seleccionar Cuenta BCV")
        ajustar_tamano(self, 700, 500)
        self.setStyleSheet(DIALOG_STYLE)
        self.setWindowFlags(self.windowFlags() & ~Qt.WindowType.WindowContextHelpButtonHint)
        self._build_ui()
        hacer_desplazable(self)

    def _saldo_a_favor_del_cliente(self) -> Decimal:
        cuenta = self.cuentas[0] if self.cuentas else None
        sesion = object_session(cuenta) if cuenta is not None else None
        if sesion is None or cuenta.factura is None:
            return Decimal("0.00")
        id_cliente = cuenta.factura.id_cliente_factura
        return NotaCreditoService.saldos_a_favor_por_cliente(sesion, [id_cliente], es_bcv=True).get(
            id_cliente, Decimal("0.00")
        )

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(20, 16, 20, 16)
        root.setSpacing(12)

        lbl_titulo = QLabel("Seleccione una cuenta para cobrar")
        lbl_titulo.setStyleSheet(f"font-size: 16px; font-weight: bold; color: {COLOR_TEXT_DARK};")
        root.addWidget(lbl_titulo)

        # Tabla de cuentas
        self.tabla = QTableWidget(0, 6)
        headers = [
            "Factura",
            "Porcentaje BCV",
            "Saldo Pendiente",
            "Saldo a Favor",
            "Días",
            "Fecha Emisión",
        ]
        self.tabla.setHorizontalHeaderLabels(headers)
        self.tabla.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.tabla.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.tabla.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.tabla.setAlternatingRowColors(True)
        self.tabla.setShowGrid(False)
        self.tabla.verticalHeader().setVisible(False)
        dar_ancho_a_texto(self.tabla)
        # Encabezados alineados como sus celdas (texto a la izquierda); antes quedaban centrados sobre ellas.
        alinear_encabezados(self.tabla, {i: Qt.AlignmentFlag.AlignLeft for i in range(len(headers))})
        self.tabla.setStyleSheet(TABLE_QSS)
        self.tabla.verticalHeader().setDefaultSectionSize(40)

        # El saldo a favor es del cliente (no de cada factura) y sale de sus notas: la columna de la cuenta BCV no la
        # escribe nadie y aqui se mostraba siempre $0.
        saldo_favor_cliente = self._saldo_a_favor_del_cliente()

        for cuenta in self.cuentas:
            fila = self.tabla.rowCount()
            self.tabla.insertRow(fila)

            factura = cuenta.factura

            # Factura
            self.tabla.setItem(fila, 0, QTableWidgetItem(factura.numero_factura if factura else "N/A"))

            # Porcentaje BCV
            porcentaje_text = f"{float(cuenta.porcentaje):.2f}%" if cuenta.porcentaje else "N/A"
            self.tabla.setItem(fila, 1, QTableWidgetItem(porcentaje_text))

            # Saldo Pendiente
            saldo = _as_decimal(cuenta.saldo_pendiente)
            saldo_text = f"${float(saldo):,.2f}"
            if self.tasa_bcv:
                tasa_bcv = float(self.tasa_bcv) if not isinstance(self.tasa_bcv, float) else self.tasa_bcv
                saldo_text = f"${float(saldo):,.2f} / Bs {float(saldo * Decimal(str(tasa_bcv))):,.2f}"
            self.tabla.setItem(fila, 2, QTableWidgetItem(saldo_text))

            # Saldo a Favor
            saldo_favor = saldo_favor_cliente
            saldo_favor_text = f"${float(saldo_favor):,.2f}"
            if self.tasa_bcv:
                tasa_bcv = float(self.tasa_bcv) if not isinstance(self.tasa_bcv, float) else self.tasa_bcv
                saldo_favor_text = f"${float(saldo_favor):,.2f} / Bs {float(saldo_favor * Decimal(str(tasa_bcv))):,.2f}"
            self.tabla.setItem(fila, 3, QTableWidgetItem(saldo_favor_text))

            # Días de crédito
            dias_text = str(cuenta.dias_credito) if cuenta.dias_credito is not None else "N/A"
            self.tabla.setItem(fila, 4, QTableWidgetItem(dias_text))

            # Fecha de Emisión
            fecha_emision_text = cuenta.fecha_emision.strftime("%d/%m/%Y") if cuenta.fecha_emision else "N/A"
            self.tabla.setItem(fila, 5, QTableWidgetItem(fecha_emision_text))

        root.addWidget(self.tabla, stretch=1)

        footer = QHBoxLayout()
        footer.addStretch()
        btn_cancelar = QPushButton("Cancelar")
        btn_cancelar.setObjectName("BtnSecondary")
        btn_cancelar.setFixedHeight(34)
        btn_cancelar.setAutoDefault(False)
        btn_cancelar.clicked.connect(self.reject)
        btn_seleccionar = QPushButton("Seleccionar")
        btn_seleccionar.setObjectName("BtnPrimary")
        btn_seleccionar.setFixedHeight(34)
        btn_seleccionar.setAutoDefault(False)
        btn_seleccionar.clicked.connect(self._seleccionar)
        footer.addWidget(btn_cancelar)
        footer.addWidget(btn_seleccionar)
        root.addLayout(footer)

    def _seleccionar(self) -> None:
        fila_actual = self.tabla.currentRow()
        if fila_actual < 0 or fila_actual >= len(self.cuentas):
            MessageBox.warning(self, "Selección requerida", "Seleccione una cuenta de la lista.")
            return

        self.cuenta_seleccionada = self.cuentas[fila_actual]
        self.accept()


# La deuda de un cliente se suma sobre TODAS sus cuentas: el listado pagina de a 20 e incluye las ya pagadas.
TODAS_LAS_CUENTAS = 1_000_000


def _deuda_abierta(cuentas) -> Decimal:
    """Lo mismo que amortiza el abono general: cuentas pendientes o parciales."""
    return sum((c.saldo_pendiente for c in cuentas if c.estado in ("pendiente", "parcial")), Decimal("0.00"))


class AbonoGeneralBCVDialog(ConversionBolivaresMixin, QDialog):
    """Diálogo para aplicar un abono general a un cliente usando el método FIFO para cuentas BCV."""

    def __init__(
        self,
        session_factory,
        cliente,
        id_usuario: int | None,
        tasa_bcv: float | None = None,
        parent=None,
    ):
        super().__init__(parent)
        self.session_factory = session_factory
        self.cliente = cliente
        self.id_usuario = id_usuario
        self.tasa_bcv = tasa_bcv
        self.abono_aplicado = None
        self._cajas_abiertas: list = []
        self._cuentas_activas: list = []
        self._id_tasa_seleccionada: int | None = None

        self.setWindowTitle("Abono General BCV")
        ajustar_tamano(self, 450, 500)
        self.setStyleSheet(DIALOG_STYLE)
        self.setWindowFlags(self.windowFlags() & ~Qt.WindowType.WindowContextHelpButtonHint)
        self._build_ui()
        hacer_desplazable(self)
        self._cargar_origenes()
        self._cargar_tasas()
        self._toggle_origen()
        self._toggle_campos_bolivares()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(20, 16, 20, 16)
        root.setSpacing(12)

        lbl_titulo = QLabel(f"Abono General BCV - {self.cliente.nombre_razon_social if self.cliente else 'Cliente'}")
        lbl_titulo.setStyleSheet(f"font-size: 16px; font-weight: bold; color: {COLOR_TEXT_DARK};")
        lbl_titulo.setWordWrap(True)  # razones sociales largas: pasan a otra linea en vez de cortarse
        root.addWidget(lbl_titulo)

        card = QWidget()
        card.setObjectName("SectionCard")
        aplicar_sombra(card)
        layout = QVBoxLayout(card)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(8)

        # Calcular deuda total del cliente BCV
        try:
            session = self.session_factory()
            try:
                resultado = PagoBCVService.listar_cuentas_por_cobrar_bcv(
                    session,
                    id_cliente=self.cliente.id_cliente if self.cliente else None,
                    id_usuario=self.id_usuario,
                    por_pagina=TODAS_LAS_CUENTAS,
                )
                deuda_total = _deuda_abierta(resultado["items"])
                self.deuda_total: Decimal | None = deuda_total
            finally:
                session.close()
        except Exception:
            logger.warning("No se pudo calcular la deuda BCV del cliente", exc_info=True)
            deuda_total = Decimal("0.00")
            self.deuda_total = None

        lbl_deuda = QLabel(f"Deuda total BCV: ${float(deuda_total):,.2f}")
        if self.tasa_bcv:
            tasa_bcv = float(self.tasa_bcv) if not isinstance(self.tasa_bcv, float) else self.tasa_bcv
            lbl_deuda.setText(
                f"Deuda total BCV: ${float(deuda_total):,.2f} (Bs {float(deuda_total * Decimal(str(tasa_bcv))):,.2f})"
            )
        lbl_deuda.setStyleSheet(f"font-size: 13px; font-weight: 600; color: {COLOR_TEXT_MUTED};")
        layout.addWidget(lbl_deuda)

        # Saldo a favor del cliente = suma de saldo_disponible de sus notas de credito
        # vigentes. Es la fuente real: cuentas_por_cobrar_bcv.saldo_favor no la escribe
        # ningun trigger/servicio, y un cliente sin facturas BCV (pago que queda todo
        # como saldo a favor) no tiene cuenta donde reflejarla.
        saldo_favor = Decimal("0.00")
        if self.cliente:
            try:
                session = self.session_factory()
                try:
                    from sqlalchemy import func

                    from app.db.models import NotaCreditoCliente

                    saldo_favor = (
                        session.query(func.coalesce(func.sum(NotaCreditoCliente.saldo_disponible), 0))
                        .filter(
                            NotaCreditoCliente.id_cliente == self.cliente.id_cliente,
                            NotaCreditoCliente.es_bcv == 1,
                            NotaCreditoCliente.estado == "disponible",
                        )
                        .scalar()
                    )
                    # Sesiones mockeadas en tests devuelven MagicMock: solo un Decimal real cuenta.
                    saldo_favor = saldo_favor if isinstance(saldo_favor, Decimal) else Decimal("0.00")
                finally:
                    session.close()
            except Exception as e:
                logger.warning(f"Error al obtener saldo a favor BCV: {e}")
                saldo_favor = Decimal("0.00")

        if saldo_favor > 0:
            lbl_saldo_favor = QLabel(f"Saldo a favor: ${float(saldo_favor):,.2f}")
            lbl_saldo_favor.setStyleSheet(f"font-size: 13px; font-weight: 600; color: {COLOR_SUCCESS};")
            layout.addWidget(lbl_saldo_favor)

        lbl_info = QLabel("El abono se aplicará automáticamente a las facturas más antiguas (FIFO)")
        lbl_info.setStyleSheet(f"font-size: 11px; color: {COLOR_TEXT_MUTED}; font-style: italic;")
        layout.addWidget(lbl_info)

        lbl_metodo = QLabel(f"Método de Pago {ASTERISCO_REQUERIDO}")
        lbl_metodo.setProperty("class", "FormLabel")
        self.metodo_combo = QComboBox()
        for etiqueta, valor in METODOS_PAGO:
            self.metodo_combo.addItem(etiqueta, valor)
        self.metodo_combo.setFixedHeight(32)
        self.metodo_combo.currentIndexChanged.connect(self._on_metodo_cambiado)
        layout.addWidget(lbl_metodo)
        layout.addWidget(self.metodo_combo)

        lbl_monto = QLabel(f"Monto del Abono (USD) {ASTERISCO_REQUERIDO}")
        lbl_monto.setProperty("class", "FormLabel")
        self.monto_input = NumericLineEdit(NumericFieldType.AMOUNT, min_value=Decimal("0.01"), prefix="$ ")
        self.monto_input.set_value(deuda_total)  # Sugerir deuda total
        self.monto_input.setFixedHeight(32)
        self.monto_input.valueChanged.connect(self._calcular_bolivares_desde_usd)
        layout.addWidget(lbl_monto)
        layout.addWidget(self.monto_input)

        # Campos para cálculo en bolivares
        self.campos_bolivares_widget = QWidget()
        self.campos_bolivares_widget.setVisible(False)
        campos_bolivares_layout = QVBoxLayout(self.campos_bolivares_widget)
        campos_bolivares_layout.setContentsMargins(0, 0, 0, 0)
        campos_bolivares_layout.setSpacing(8)

        fila_bolivares = QHBoxLayout()
        fila_bolivares.setSpacing(8)

        col_bolivares = QVBoxLayout()
        self.lbl_bolivares = QLabel("Monto (Bs)")
        self.lbl_bolivares.setProperty("class", "FormLabel")
        self.bolivares_input = NumericLineEdit(NumericFieldType.AMOUNT, max_value=Decimal("999999999999"))
        self.bolivares_input.setFixedHeight(32)
        self.bolivares_input.valueChanged.connect(self._calcular_monto_usd)
        col_bolivares.addWidget(self.lbl_bolivares)
        col_bolivares.addWidget(self.bolivares_input)

        col_tasa = QVBoxLayout()
        self.lbl_tasa_campo = QLabel("Tasa del día (Bs/USD)")
        self.lbl_tasa_campo.setProperty("class", "FormLabel")
        self.tasa_input = NumericLineEdit(NumericFieldType.RATE)
        self.tasa_input.setFixedHeight(32)
        self.tasa_input.valueChanged.connect(self._calcular_monto_usd)
        col_tasa.addWidget(self.lbl_tasa_campo)
        col_tasa.addWidget(self.tasa_input)

        fila_bolivares.addLayout(col_bolivares, stretch=1)
        fila_bolivares.addLayout(col_tasa, stretch=1)
        campos_bolivares_layout.addLayout(fila_bolivares)

        # Selector de tasas disponibles
        fila_tasa_selector = QHBoxLayout()
        fila_tasa_selector.setSpacing(8)
        lbl_usar_tasa = QLabel("Usar tasa:")
        lbl_usar_tasa.setStyleSheet("font-size: 12px; color: #64748B;")
        self.tasa_combo = QComboBox()
        self.tasa_combo.setFixedHeight(32)
        self.tasa_combo.addItem("-- Seleccionar --")
        self.tasa_combo.currentIndexChanged.connect(self._on_tasa_seleccionada)
        fila_tasa_selector.addWidget(lbl_usar_tasa)
        fila_tasa_selector.addWidget(self.tasa_combo)
        fila_tasa_selector.addStretch()
        campos_bolivares_layout.addLayout(fila_tasa_selector)

        layout.addWidget(self.campos_bolivares_widget)

        lbl_origen = QLabel(f"Origen {ASTERISCO_REQUERIDO}")
        lbl_origen.setProperty("class", "FormLabel")
        self.origen_combo = QComboBox()
        self.origen_combo.setFixedHeight(32)
        self.origen_combo.currentIndexChanged.connect(self._toggle_campos_bolivares)
        layout.addWidget(lbl_origen)
        layout.addWidget(self.origen_combo)

        lbl_ref = QLabel("Referencia")
        lbl_ref.setProperty("class", "FormLabel")
        self.referencia_input = QLineEdit()
        self.referencia_input.setPlaceholderText("Opcional")
        self.referencia_input.setFixedHeight(32)
        self.referencia_input.setMaxLength(100)
        layout.addWidget(lbl_ref)
        layout.addWidget(self.referencia_input)

        lbl_desc = QLabel("Descripción")
        lbl_desc.setProperty("class", "FormLabel")
        self.descripcion_input = QLineEdit()
        self.descripcion_input.setPlaceholderText("Opcional")
        self.descripcion_input.setFixedHeight(32)
        self.descripcion_input.setMaxLength(255)  # columna descripcion VARCHAR(255)
        layout.addWidget(lbl_desc)
        layout.addWidget(self.descripcion_input)

        root.addWidget(card, stretch=1)

        footer = QHBoxLayout()
        footer.addStretch()
        btn_cancelar = QPushButton("Cancelar")
        btn_cancelar.setObjectName("BtnSecondary")
        btn_cancelar.setFixedHeight(34)
        btn_cancelar.setAutoDefault(False)
        btn_cancelar.clicked.connect(self.reject)
        self.btn_abonar = QPushButton("Aplicar Abono BCV")
        self.btn_abonar.setObjectName("BtnPrimary")
        self.btn_abonar.setFixedHeight(34)
        self.btn_abonar.setAutoDefault(False)
        self.btn_abonar.clicked.connect(self._validar_y_aceptar)
        footer.addWidget(btn_cancelar)
        footer.addWidget(self.btn_abonar)
        root.addLayout(footer)

    def _cargar_origenes(self) -> None:
        try:
            session = self.session_factory()
            try:
                cajas = CajaService.listar_cajas(session, id_usuario=self.id_usuario)
            finally:
                session.close()
        except PermisoDenegadoError:
            cajas = []
        self._cajas_abiertas = [c for c in cajas if c.fecha_apertura is not None and c.fecha_cierre is None]
        try:
            session = self.session_factory()
            try:
                cuentas = BancoService.listar_cuentas(session, id_usuario=self.id_usuario)
            finally:
                session.close()
        except PermisoDenegadoError:
            cuentas = []
        self._cuentas_activas = [c for c in cuentas if (c.estado_cuenta or "ACTIVO") == "ACTIVO"]

    def _cargar_tasas(self) -> None:
        """Carga las tasas actuales (BCV, paralelo y COP) en el combo."""
        try:
            session = self.session_factory()
            try:
                from app.db.models import ControlDeTasa

                tasa_registro = (
                    session.query(ControlDeTasa)
                    .order_by(ControlDeTasa.fecha_tasa.desc(), ControlDeTasa.id_tasa.desc())
                    .first()
                )
            finally:
                session.close()
        except Exception:
            tasa_registro = None

        self.tasa_combo.blockSignals(True)
        self.tasa_combo.clear()
        self.tasa_combo.addItem("-- Seleccionar --")

        if tasa_registro:
            if tasa_registro.tasa_dolar_bcv:
                tasa_bcv = _as_decimal(tasa_registro.tasa_dolar_bcv)
                etiqueta_bcv = f"BCV: {float(tasa_bcv):,.2f}"
                self.tasa_combo.addItem(etiqueta_bcv, (tasa_registro.id_tasa, float(tasa_bcv)))
            if tasa_registro.tasa_dolar_paralelo:
                tasa_paralelo = _as_decimal(tasa_registro.tasa_dolar_paralelo)
                etiqueta_paralelo = f"Paralelo: {float(tasa_paralelo):,.2f}"
                self.tasa_combo.addItem(
                    etiqueta_paralelo,
                    (tasa_registro.id_tasa, float(tasa_paralelo)),
                )
            if tasa_registro.tasa_cop:
                tasa_cop = _as_decimal(tasa_registro.tasa_cop)
                etiqueta_cop = f"COP: {float(tasa_cop):,.2f}"
                self.tasa_combo.addItem(etiqueta_cop, (tasa_registro.id_tasa, float(tasa_cop)))

        self.tasa_combo.blockSignals(False)

        if self.tasa_bcv:
            self.tasa_input.set_value(self.tasa_bcv)

    def _on_metodo_cambiado(self) -> None:
        self._toggle_origen()
        self._toggle_campos_bolivares()

    def _toggle_origen(self) -> None:
        metodo = self.metodo_combo.currentData()
        requiere_caja = metodo in METODOS_QUE_REQUIEREN_CAJA
        self.origen_combo.blockSignals(True)
        self.origen_combo.clear()
        if requiere_caja:
            if not self._cajas_abiertas:
                self.origen_combo.addItem("Sin cajas abiertas")
                self.origen_combo.setEnabled(False)
            else:
                self.origen_combo.setEnabled(True)
                for caja in self._cajas_abiertas:
                    self.origen_combo.addItem(
                        caja.nombre_caja or f"Caja {caja.id_caja}",
                        ("caja", caja.id_caja),
                    )
        else:
            moneda_requerida = moneda_para_metodo(metodo, moneda_pago_por_tasa(self.tasa_combo.currentText()))
            cuentas = filtrar_cuentas_por_metodo(
                self._cuentas_activas, metodo, moneda_pago_por_tasa(self.tasa_combo.currentText())
            )
            if not cuentas:
                self.origen_combo.addItem(f"Sin cuentas bancarias en {nombre_moneda(moneda_requerida)}")
                self.origen_combo.setEnabled(False)
            else:
                self.origen_combo.setEnabled(True)
                for cuenta in cuentas:
                    nombre_banco = cuenta.banco.nombre_banco if cuenta.banco else "Banco"
                    self.origen_combo.addItem(
                        f"{nombre_banco} - ...{cuenta.numero_cuenta[-4:]}",
                        ("banco", cuenta.id_cuenta),
                    )
        self.origen_combo.blockSignals(False)
        self._toggle_campos_bolivares()

    def _toggle_campos_bolivares(self) -> None:
        """Muestra/oculta los campos de bolivares según el método de pago y origen."""
        metodo = self.metodo_combo.currentData()
        origen = self.origen_combo.currentData()
        es_banco = origen is not None and origen[0] == "banco"
        es_efectivo = metodo == "efectivo"

        # Mostrar campos de bolivares solo para pagos bancarios (no efectivo)
        mostrar_bolivares = es_banco and not es_efectivo
        self.campos_bolivares_widget.setVisible(bool(mostrar_bolivares))

        # Efectivo no usa tasa; cualquier otro metodo la vuelve a habilitar (antes quedaba bloqueada para
        # siempre porque el dialogo abre en "Efectivo" y nada la re-habilitaba al cambiar de metodo).
        self.tasa_input.setEnabled(not es_efectivo)
        if es_efectivo:
            self.tasa_input.set_value(None)
            # Sin tasa elegida: al volver a un metodo bancario se vuelve a cargar la del combo.
            self.tasa_combo.blockSignals(True)
            self.tasa_combo.setCurrentIndex(0)
            self.tasa_combo.blockSignals(False)
            self._id_tasa_seleccionada = None

        self._aplicar_modo_conversion(mostrar_bolivares)
        if mostrar_bolivares and self._id_tasa_seleccionada is None and self.tasa_combo.count() > 1:
            self.tasa_combo.setCurrentIndex(1)  # el indice 0 es "-- Seleccionar --"; dispara _on_tasa_seleccionada

    def _on_tasa_seleccionada(self) -> None:
        """Carga la tasa seleccionada del combo al campo de tasa y calcula bolivares."""
        tasa_data = self.tasa_combo.currentData()
        if tasa_data is not None:
            id_tasa, valor_tasa = tasa_data
            self._id_tasa_seleccionada = id_tasa
            if self._cambio_la_moneda_de_la_tasa():
                self._toggle_origen()
            self.tasa_input.set_value(valor_tasa)
            monto_usd = self.monto_input.get_value() or Decimal("0")
            if valor_tasa > 0 and monto_usd > 0:
                bolivares = monto_usd * Decimal(str(valor_tasa))
                self.bolivares_input.set_value(bolivares)
            self._calcular_monto_usd()

    def _validar_y_aceptar(self) -> None:
        origen = self.origen_combo.currentData()
        if origen is None:
            MessageBox.warning(
                self,
                "Origen requerido",
                "No hay ninguna caja/cuenta disponible para este método.",
            )
            return
        tipo_origen, id_origen = origen

        ocupar_boton(self.btn_abonar)
        try:
            metodo = self.metodo_combo.currentData()
            tasa_cambio = None
            id_tasa = None

            # Obtener monto del abono primero
            monto_abono = self.monto_input.get_value()
            if not monto_abono or monto_abono <= 0:
                MessageBox.warning(self, "Monto requerido", "El monto del abono debe ser mayor a cero.")
                return

            # Obtener tasa de cambio según el método de pago
            if metodo != "efectivo" and tipo_origen == "banco":
                # Para pagos bancarios, usar la tasa ingresada o seleccionada
                tasa = self.tasa_input.get_value() or Decimal("0")
                if tasa == 0 and self._id_tasa_seleccionada:
                    tasa_data = self.tasa_combo.currentData()
                    if tasa_data:
                        _, valor_tasa = tasa_data
                        tasa = Decimal(str(valor_tasa))

                if tasa > 0:
                    tasa_cambio = tasa
                id_tasa = self._id_tasa_seleccionada

                if not tasa_cambio or tasa_cambio <= 0:
                    if metodo not in METODOS_EN_DOLARES:
                        MessageBox.warning(
                            self,
                            "Tasa requerida",
                            "Para pagos bancarios debe indicar una tasa de cambio válida.",
                        )
                        return
                    # Zelle y Binance se pagan en dolares, como la deuda: la tasa solo da el equivalente en Bs y es
                    # opcional. Sin ella el pago se registra igual, sin equivalente en bolivares.
                    tasa_cambio = None
                    id_tasa = None
            else:
                # Para efectivo, usar tasa BCV solo para cálculos internos (no se muestra al usuario)
                if self.tasa_bcv and self.tasa_bcv > 0:
                    tasa_cambio = Decimal(str(self.tasa_bcv))
                else:
                    # Si no hay tasa BCV, usar 1.0 como tasa por defecto para efectivo
                    tasa_cambio = Decimal("1.00")

            datos = [
                ("Método", self.metodo_combo.currentText()),
                ("Entra en", self.origen_combo.currentText()),
                ("Referencia", self.referencia_input.text().strip()),
            ]
            saldo = None
            if self.deuda_total is not None:  # si no se pudo consultar la deuda, no se inventa un saldo
                saldo = CambioDeSaldo(
                    "Deuda BCV del cliente", self.deuda_total, "Este abono", monto_abono, excedente_a_favor=True
                )
            if not confirmar_operacion(
                self,
                Resumen(
                    "Confirmar abono BCV",
                    "Registrar abono",
                    subtitulo=self.cliente.nombre_razon_social if self.cliente else "",
                    icono="fa5s.hand-holding-usd",
                    saldo=saldo,
                    monto=None if saldo else ("Monto del abono", monto_usd(monto_abono)),
                    datos=datos,
                    aviso="Una vez registrado, el abono no se puede anular desde el sistema.",
                ),
            ):
                return

            # Aplicar abono general usando el servicio BCV
            session = self.session_factory()
            try:
                referencia = self.referencia_input.text().strip() or None
                if referencia and not advertir_referencia_duplicada(self, session, referencia):
                    return
                self.abono_aplicado = reintentar_en_deadlock(
                    lambda: PagoBCVService.aplicar_abono_general_cliente_bcv(
                        session=session,
                        id_cliente=self.cliente.id_cliente if self.cliente else None,
                        monto_abono=monto_abono,
                        tasa_cambio=tasa_cambio,
                        metodo_pago=metodo,
                        id_cuenta_bancaria=(id_origen if tipo_origen == "banco" else None),
                        id_caja=id_origen if tipo_origen == "caja" else None,
                        id_tasa=id_tasa,
                        moneda_pago=moneda_pago_por_tasa(self.tasa_combo.currentText())
                        if tipo_origen == "banco"
                        else None,
                        referencia=referencia,
                        descripcion=self.descripcion_input.text().strip() or None,
                        id_usuario=self.id_usuario,
                    ),
                    session=session,
                )
                MessageBox.information(
                    self,
                    "Abono aplicado",
                    "Abono general BCV aplicado exitosamente.\n"
                    f"Monto aplicado: ${float(self.abono_aplicado['monto_total_aplicado']):,.2f}",
                )
                self.accept()
            finally:
                session.close()
        except ValueError as exc:
            MessageBox.warning(self, "No se pudo aplicar el abono", str(exc))
            return
        except PermisoDenegadoError:
            MessageBox.warning(self, "Sin permiso", "No tienes permiso para aplicar abonos.")
            return
        except Exception as e:
            logger.exception(f"Fallo al aplicar abono general BCV: {e}")
            MessageBox.critical(self, "Error", f"No se pudo aplicar el abono: {str(e)}")
            return
        finally:
            liberar_boton(self.btn_abonar)


class DetalleCuentasBCVDialog(VerFacturaDesdeFilaMixin, MixinPermisos, QDialog):
    """Diálogo para mostrar las cuentas individuales BCV de un cliente."""

    recurso_permisos = "pagos"

    def __init__(
        self,
        session_factory,
        cliente,
        cuentas: list,
        tasa_bcv: float | None,
        id_usuario: int | None,
        parent=None,
    ):
        super().__init__(parent)
        self.session_factory = session_factory
        self.cliente = cliente
        self.cuentas = cuentas
        self.tasa_bcv = tasa_bcv
        self.id_usuario = id_usuario
        self.se_realizo_cobro = False

        self.setWindowTitle(f"Detalle de Cuentas BCV - {cliente.nombre_razon_social if cliente else 'Cliente'}")
        ajustar_tamano(self, 900, 600)
        self.setStyleSheet(DIALOG_STYLE)
        self.setWindowFlags(self.windowFlags() & ~Qt.WindowType.WindowContextHelpButtonHint)
        self._build_ui()
        hacer_desplazable(self)
        self._poblar_tabla_detalle()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(20, 16, 20, 16)
        root.setSpacing(12)

        # Header con información del cliente
        header = QWidget()
        header.setStyleSheet("background: transparent;")
        header_layout = QHBoxLayout(header)
        header_layout.setContentsMargins(0, 0, 0, 0)

        lbl_titulo = QLabel("Facturas Pendientes BCV")
        lbl_titulo.setStyleSheet(f"font-size: 16px; font-weight: bold; color: {COLOR_TEXT_DARK};")
        header_layout.addWidget(lbl_titulo)
        header_layout.addStretch()

        lbl_cliente = QLabel(self.cliente.nombre_razon_social if self.cliente else "Cliente")
        lbl_cliente.setStyleSheet(f"font-size: 14px; color: {COLOR_TEXT_MEDIUM};")
        header_layout.addWidget(lbl_cliente)

        # Saldo a favor del cliente
        self.lbl_saldo_favor = QLabel("")
        self.lbl_saldo_favor.setStyleSheet(f"font-size: 13px; font-weight: 600; color: {COLOR_SUCCESS};")
        header_layout.addWidget(self.lbl_saldo_favor)

        # Monto total a cobrar
        self.lbl_monto_total = QLabel("")
        self.lbl_monto_total.setStyleSheet(f"font-size: 13px; font-weight: 600; color: {COLOR_PRIMARY};")
        header_layout.addWidget(self.lbl_monto_total)

        root.addWidget(header)

        # Tabla de facturas
        self.tabla = self._crear_tabla_detalle()
        root.addWidget(self.tabla)

        # Footer con botones
        footer = QHBoxLayout()
        footer.addStretch()

        btn_abono_general = QPushButton("Abono General BCV")
        btn_abono_general.setIcon(qta.icon("fa5s.money-bill-wave", color=COLOR_TEXT_DARK))
        btn_abono_general.setObjectName("BtnPrimary")
        btn_abono_general.setFixedHeight(34)
        btn_abono_general.setAutoDefault(False)
        btn_abono_general.clicked.connect(self._aplicar_abono_general)

        btn_cerrar = QPushButton("Cerrar")
        btn_cerrar.setObjectName("BtnSecondary")
        btn_cerrar.setFixedHeight(34)
        btn_cerrar.setAutoDefault(False)
        btn_cerrar.clicked.connect(self.accept)

        if self._puede("crear"):
            footer.addWidget(btn_abono_general)
        footer.addWidget(btn_cerrar)

        root.addLayout(footer)

    def _crear_tabla_detalle(self) -> QTableWidget:
        columnas = [
            "ID",
            "Factura",
            "Porcentaje BCV",
            "Saldo Pendiente",
            "Días",
            "Fecha Factura",
            "Estado",
            "",
        ]
        tabla = QTableWidget(0, len(columnas))
        tabla.setHorizontalHeaderLabels(columnas)
        tabla.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        tabla.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        tabla.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        tabla.setAlternatingRowColors(True)
        tabla.setShowGrid(False)
        tabla.verticalHeader().setVisible(False)
        tabla.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        # Ajustar columnas para que los datos sean visibles
        dar_ancho_a_texto(tabla, 1)  # el nombre toma el ancho que sobra; el resto se ajusta a su contenido
        tabla.setStyleSheet(TABLE_QSS)
        aplicar_sombra(tabla)
        tabla.setColumnHidden(0, True)
        tabla.setColumnWidth(7, 44)
        tabla.horizontalHeader().setSectionResizeMode(7, QHeaderView.ResizeMode.Fixed)
        tabla.verticalHeader().setDefaultSectionSize(40)
        tabla.doubleClicked.connect(self._on_double_click_cuenta)
        # Establecer anchos mínimos para columnas que muestran datos largos
        tabla.setColumnWidth(2, 100)  # Porcentaje BCV - mínimo 100px
        tabla.setColumnWidth(3, 150)  # Saldo Pendiente - mínimo 150px
        fijar_columna_estado(tabla, 6)  # Estado: el badge es un widget, ResizeToContents no lo mide

        alinear_encabezados(
            tabla,
            {
                1: Qt.AlignmentFlag.AlignLeft,
                2: Qt.AlignmentFlag.AlignCenter,
                3: Qt.AlignmentFlag.AlignRight,
                4: Qt.AlignmentFlag.AlignRight,
                5: Qt.AlignmentFlag.AlignLeft,
                6: Qt.AlignmentFlag.AlignCenter,
                7: Qt.AlignmentFlag.AlignCenter,
            },
        )

        return tabla

    def _poblar_tabla_detalle(self) -> None:
        self.tabla.setRowCount(len(self.cuentas))

        hoy = date.today()
        monto_total = Decimal("0.00")
        for fila, cuenta in enumerate(self.cuentas):
            factura = cuenta.factura
            self.tabla.setItem(fila, 0, QTableWidgetItem(str(cuenta.id_cuenta_por_cobrar)))
            self.tabla.setItem(fila, 1, QTableWidgetItem(factura.numero_factura if factura else ""))

            # Porcentaje BCV
            porcentaje_text = f"{float(cuenta.porcentaje):.2f}%" if cuenta.porcentaje else "N/A"
            item_porcentaje = QTableWidgetItem(porcentaje_text)
            item_porcentaje.setTextAlignment(Qt.AlignmentFlag.AlignCenter | Qt.AlignmentFlag.AlignVCenter)
            self.tabla.setItem(fila, 2, item_porcentaje)

            saldo_pendiente = _as_decimal(cuenta.saldo_pendiente)
            monto_total += saldo_pendiente
            item_saldo = QTableWidgetItem(f"${float(saldo_pendiente):,.2f}")
            item_saldo.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            self.tabla.setItem(fila, 3, item_saldo)

            # Calcular días transcurridos desde la emisión de la factura
            dias_transcurridos = 0
            if cuenta.fecha_emision:
                dias_transcurridos = (hoy - cuenta.fecha_emision).days
            item_dias = QTableWidgetItem(str(dias_transcurridos))
            item_dias.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            self.tabla.setItem(fila, 4, item_dias)

            fecha_emision = cuenta.fecha_emision.strftime("%d/%m/%Y") if cuenta.fecha_emision else "Sin definir"
            self.tabla.setItem(fila, 5, QTableWidgetItem(fecha_emision))

            # Calcular estado visual
            estado_visual = (
                "vencida"
                if cuenta.estado in ("pendiente", "parcial")
                and cuenta.fecha_vencimiento is not None
                and cuenta.fecha_vencimiento < hoy
                else cuenta.estado
            )

            estado_widget = EstadoBadge(
                estado_visual,
                COLORES_ESTADO_CXC_BCV.get(estado_visual, COLOR_TEXT_MUTED),
            )
            self.tabla.setCellWidget(fila, 6, estado_widget)
            self.tabla.setCellWidget(fila, 7, self._boton_ver_factura(cuenta))

        # Saldo a favor del cliente = suma de saldo_disponible de sus notas de credito
        # vigentes. Es la fuente real: cuentas_por_cobrar_bcv.saldo_favor no la escribe
        # ningun trigger/servicio, y un cliente sin facturas BCV (pago que queda todo
        # como saldo a favor) no tiene cuenta donde reflejarla.
        saldo_favor_total = Decimal("0.00")
        if self.cliente:
            try:
                session = self.session_factory()
                try:
                    from sqlalchemy import func

                    from app.db.models import NotaCreditoCliente

                    saldo_favor_total = (
                        session.query(func.coalesce(func.sum(NotaCreditoCliente.saldo_disponible), 0))
                        .filter(
                            NotaCreditoCliente.id_cliente == self.cliente.id_cliente,
                            NotaCreditoCliente.es_bcv == 1,
                            NotaCreditoCliente.estado == "disponible",
                        )
                        .scalar()
                    )
                    saldo_favor_total = saldo_favor_total if isinstance(saldo_favor_total, Decimal) else Decimal("0.00")
                finally:
                    session.close()
            except Exception as e:
                logger.warning(f"Error al obtener saldo a favor BCV: {e}")
                saldo_favor_total = Decimal("0.00")
        if saldo_favor_total > 0:
            self.lbl_saldo_favor.setText(f"Saldo a favor: ${float(saldo_favor_total):,.2f}")
        else:
            self.lbl_saldo_favor.setText("")

        # Mostrar monto total a cobrar
        if self.tasa_bcv:
            tasa_bcv = float(self.tasa_bcv) if not isinstance(self.tasa_bcv, float) else self.tasa_bcv
            self.lbl_monto_total.setText(
                f"Total a cobrar: ${float(monto_total):,.2f} (Bs {float(monto_total * Decimal(str(tasa_bcv))):,.2f})"
            )
        else:
            self.lbl_monto_total.setText(f"Total a cobrar: ${float(monto_total):,.2f}")

    def _on_double_click_cuenta(self) -> None:
        """Maneja el doble clic en una cuenta para abrir el diálogo de cobro."""
        filas = self.tabla.selectionModel().selectedRows()
        if not filas:
            return

        row = filas[0].row()
        item = self.tabla.item(row, 0)
        if item is None:
            return

        id_cuenta = int(item.text())
        self._cobrar_cuenta(id_cuenta)

    def _cobrar_cuenta(self, id_cuenta: int) -> None:
        """Abre el diálogo de cobro para una cuenta específica."""
        if not self._exigir_permiso("crear", "No tienes permiso para registrar cobros."):
            return
        try:
            session = self.session_factory()
            try:
                cuenta = session.get(CuentaPorCobrarBCV, id_cuenta)
                if cuenta is None:
                    return
                if cuenta.estado == "pagada":
                    MessageBox.information(self, "Ya pagada", "Esta cuenta por cobrar BCV ya está saldada.")
                    return

                dialogo = PagoCobroBCVDialog(self.session_factory, self.id_usuario, cuenta, self.tasa_bcv, self)
                if dialogo.exec() and dialogo.pago_creado is not None:
                    self.se_realizo_cobro = True
                    MessageBox.information(self, "Cobro registrado", "El cobro BCV se registró con éxito.")
                    # Recargar la tabla de detalle
                    self._recargar_cuentas()
                    self._mostrar_historial_cliente()
            finally:
                session.close()
        except PermisoDenegadoError:
            MessageBox.warning(self, "Sin permiso", "No tienes permiso para aplicar cobros.")
        except Exception:
            logger.exception("Fallo al registrar cobro BCV de cliente")
            MessageBox.critical(self, "Error", "No se pudo registrar el cobro.")

    def _recargar_cuentas(self) -> None:
        """Recarga las cuentas del cliente después de un cobro."""
        try:
            session = self.session_factory()
            try:
                resultado = PagoBCVService.listar_cuentas_por_cobrar_bcv(
                    session,
                    id_cliente=self.cliente.id_cliente if self.cliente else None,
                    id_usuario=self.id_usuario,
                )
                self.cuentas = resultado["items"]
                self._poblar_tabla_detalle()
            finally:
                session.close()
        except Exception:
            logger.exception("Fallo al recargar cuentas BCV del cliente")

    def _mostrar_historial_cliente(self) -> None:
        """Tras un cobro/abono exitoso muestra el historial del cliente directo en la
        vista Estado de cuenta, para ver el pago ya reflejado en la relacion."""
        if self.cliente is None:
            return
        HistorialClienteWindow(
            self.session_factory,
            self.cliente.id_cliente,
            self.cliente,
            id_usuario=self.id_usuario,
            parent=self,
            vista_inicial=VISTA_ESTADO_CUENTA,
        ).exec()

    def _aplicar_abono_general(self) -> None:
        """Abre el diálogo de abono general BCV para el cliente."""
        if not self._exigir_permiso("crear", "No tienes permiso para registrar cobros."):
            return
        try:
            dialogo = AbonoGeneralBCVDialog(
                self.session_factory,
                self.cliente,
                self.id_usuario,
                tasa_bcv=self.tasa_bcv,
                parent=self,
            )
            if dialogo.exec() and dialogo.abono_aplicado is not None:
                self.se_realizo_cobro = True
                MessageBox.information(self, "Abono aplicado", "El abono general BCV se aplicó con éxito.")
                # Recargar la tabla de detalle
                self._recargar_cuentas()
                self._mostrar_historial_cliente()
        except PermisoDenegadoError:
            MessageBox.warning(self, "Sin permiso", "No tienes permiso para aplicar abonos.")
        except Exception:
            logger.exception("Fallo al aplicar abono general BCV")
            MessageBox.critical(self, "Error", "No se pudo aplicar el abono general BCV.")


def _tarea_cargar_cuentas_bcv(session, id_usuario: int, **filtros) -> dict:
    """Corre en un hilo aparte (ver carga_asincrona.py): la pagina de clientes y el resumen general (total
    pendiente, saldo a favor y clientes con saldo), en una sola consulta."""
    resultado = reintentar_en_deadlock(
        lambda: PagoBCVService.listar_cuentas_por_cobrar_bcv_agrupadas(
            session=session, id_usuario=id_usuario, **filtros
        ),
        session=session,
    )
    try:
        tasa = TasaService.obtener_tasa_actual(session, id_usuario=id_usuario)
    except Exception:  # informativa: sin permiso o sin tasa, el panel sigue sin el equivalente en Bs
        tasa = None
    return {"resultado": resultado, "tasa": tasa}


def _tarea_cuentas_cliente_bcv(session, session_factory, id_cliente: int) -> dict:
    """Corre en un hilo aparte (ver carga_asincrona.py): las cuentas BCV pendientes del cliente y el cliente.
    Devuelve la sesion usada, que el dialogo de detalle cierra al salir."""
    sesion = sesion_para_dialogo(session_factory)
    try:
        cuentas = (
            sesion.query(CuentaPorCobrarBCV)
            .join(FacturaVenta, FacturaVenta.id_factura == CuentaPorCobrarBCV.id_factura)
            .filter(
                FacturaVenta.id_cliente_factura == id_cliente,
                CuentaPorCobrarBCV.estado.in_(("pendiente", "parcial")),
                CuentaPorCobrarBCV.saldo_pendiente > 0,
            )
            .options(joinedload(CuentaPorCobrarBCV.factura).joinedload(FacturaVenta.cliente))
            .order_by(CuentaPorCobrarBCV.fecha_vencimiento.desc())
            .all()
        )
        return {"session": sesion, "cuentas": cuentas, "cliente": sesion.get(Cliente, id_cliente)}
    except BaseException:
        sesion.close()
        raise


def _dias_desde_emision(fecha_emision) -> str:
    """Dias transcurridos desde la emision de la factura mas antigua pendiente del cliente (la misma fecha
    que muestra la columna FECHA FACTURA), no los dias de credito configurados."""
    if fecha_emision is None:
        return "N/A"
    return str(max((date.today() - fecha_emision).days, 0))


class CuentasPorCobrarBCVPanel(CargaAsincronaMixin, MixinPaginacion, QWidget):
    """Panel principal del modulo Cuentas por Cobrar BCV."""

    def __init__(self, session_factory, usuario: Usuario, parent=None):
        super().__init__(parent)
        self.session_factory = session_factory
        self.usuario = usuario
        self.id_usuario = usuario.id_usuario
        self.texto_busqueda = ""
        self._estado_filtro = None
        self.filtro_vendedor = None
        self._tasa_bcv = None
        self._cuentas_cargadas = []

        self.setObjectName("ContentArea")
        self._setup_ui()
        self._cargar_vendedores()
        QTimer.singleShot(100, self.cargar_cuentas)

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        self.cargar_cuentas()

    def _setup_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(24, 20, 24, 20)
        root.setSpacing(16)

        root.addWidget(self._make_header())
        root.addWidget(self._make_toolbar())
        root.addWidget(self._make_table())
        root.addWidget(self._make_footer())

        aplicar_fondo_panel(self)

    def _make_header(self) -> QWidget:
        w = QWidget()
        w.setStyleSheet("background: transparent;")
        h = QHBoxLayout(w)
        h.setContentsMargins(0, 0, 0, 0)

        lbl = QLabel("Cuentas por Cobrar BCV")
        lbl.setStyleSheet(f"font-size: 22px; font-weight: bold; color: {COLOR_TEXT_DARK};")

        self.lbl_total = QLabel("Cargando…")
        self.lbl_total.setStyleSheet(
            f"color: {COLOR_TEXT_MUTED}; font-size: 13px;"
            f" background-color: {COLOR_TABLE_HEADER}; border-radius: 10px;"
            " padding: 3px 10px;"
        )

        self.lbl_saldo_total = QLabel("$0.00")
        self.lbl_saldo_total.setStyleSheet(
            f"color: {COLOR_SUCCESS}; font-size: 13px; font-weight: bold;"
            f" background-color: {COLOR_TABLE_HEADER}; border-radius: 10px;"
            " padding: 3px 10px;"
        )

        # Saldo a favor TOTAL de todos los clientes filtrados (suma de sus notas de
        # credito vigentes), junto a la deuda total.
        self.lbl_saldo_favor = QLabel("Saldo a favor: $0.00")
        self.lbl_saldo_favor.setStyleSheet(
            f"color: {COLOR_PRIMARY}; font-size: 13px; font-weight: bold;"
            f" background-color: {COLOR_TABLE_HEADER}; border-radius: 10px;"
            " padding: 3px 10px;"
        )

        # Tasa BCV vigente
        self.lbl_tasa = QLabel()
        self.lbl_tasa.setStyleSheet(
            f"color: {COLOR_TEXT_MUTED}; font-size: 13px;"
            f" background-color: {COLOR_TABLE_HEADER}; border-radius: 10px;"
            " padding: 3px 10px;"
        )
        self.lbl_tasa.setVisible(False)

        h.addWidget(lbl)
        h.addWidget(self.lbl_total)
        h.addWidget(self.lbl_saldo_total)
        h.addWidget(self.lbl_saldo_favor)
        h.addWidget(self.lbl_tasa)
        h.addStretch()
        return w

    def _make_toolbar(self) -> QWidget:
        w = QWidget()
        estilizar_tarjeta(w, padding=4, radio=8)
        h = QHBoxLayout(w)
        h.setContentsMargins(12, 8, 12, 8)
        h.setSpacing(10)

        # Barra de búsqueda
        self.buscar_input = QLineEdit()
        self.buscar_input.setPlaceholderText("Buscar por cliente…")
        self.buscar_input.addAction(
            qta.icon("fa5s.search", color=COLOR_TEXT_LIGHT),
            QLineEdit.ActionPosition.LeadingPosition,
        )
        self.buscar_input.setObjectName("SearchInput")
        self.buscar_input.setStyleSheet(SEARCH_QSS)
        self.buscar_input.setFixedWidth(320)
        self.buscar_input.textChanged.connect(self._busqueda_dinamica)

        self.estado_combo = QComboBox()
        for etiqueta, valor in ESTADOS_FILTRO:
            self.estado_combo.addItem(etiqueta, valor)
        self.estado_combo.currentIndexChanged.connect(self._buscar_desde_inicio)

        self.vendedor_combo = QComboBox()
        self.vendedor_combo.addItem("Todos los vendedores")
        self.vendedor_combo.currentIndexChanged.connect(self._buscar_desde_inicio)

        self.btn_filtrar = BotonFiltros([("Estado", self.estado_combo), ("Vendedor", self.vendedor_combo)])

        self.btn_exportar = BotonExportar(
            on_excel=self._exportar_excel_cuentas_bcv,
            on_pdf=self._exportar_pdf_cuentas_bcv,
        )

        h.addWidget(self.buscar_input)
        h.addStretch()
        h.addWidget(self.btn_filtrar)
        h.addWidget(self.btn_exportar)
        return w

    def _make_table(self) -> QWidget:
        headers = [
            "ID Cliente",
            "CLIENTE",
            "SALDO PENDIENTE",
            "SALDO A FAVOR",
            "SALDO VENCIDO BCV",
            "DÍAS",
            "FECHA FACTURA",
            "ESTADO",
        ]
        self.tabla = self._crear_tabla(headers)
        alinear_encabezados(
            self.tabla,
            {
                1: Qt.AlignmentFlag.AlignLeft,  # CLIENTE
                2: Qt.AlignmentFlag.AlignRight,  # SALDO PENDIENTE
                3: Qt.AlignmentFlag.AlignRight,  # SALDO A FAVOR
                4: Qt.AlignmentFlag.AlignRight,  # SALDO VENCIDO BCV
                5: Qt.AlignmentFlag.AlignCenter,  # DÍAS
                6: Qt.AlignmentFlag.AlignCenter,  # FECHA FACTURA
                7: Qt.AlignmentFlag.AlignCenter,  # ESTADO
            },
        )
        return self.tabla

    def _crear_tabla(self, columnas: list[str]):
        tabla = QTableWidget(0, len(columnas))
        tabla.setHorizontalHeaderLabels(columnas)
        tabla.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        tabla.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        tabla.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        tabla.setAlternatingRowColors(True)
        tabla.setShowGrid(False)
        tabla.verticalHeader().setVisible(False)
        tabla.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        # Ajustar columnas para que los datos sean visibles
        dar_ancho_a_texto(tabla, 1)  # el nombre toma el ancho que sobra; el resto se ajusta a su contenido
        tabla.setStyleSheet(TABLE_QSS)
        aplicar_sombra(tabla)
        tabla.setColumnHidden(0, True)
        tabla.verticalHeader().setDefaultSectionSize(45)
        tabla.doubleClicked.connect(self._on_fila_doble_click)
        # Establecer anchos mínimos para columnas que muestran datos largos
        tabla.setColumnWidth(2, 150)  # SALDO PENDIENTE - mínimo 150px
        tabla.setColumnWidth(3, 150)  # SALDO A FAVOR - mínimo 150px
        tabla.setColumnWidth(4, 150)  # SALDO VENCIDO BCV - mínimo 150px
        fijar_columna_estado(tabla, 7)  # ESTADO: el badge es un widget, ResizeToContents no lo mide
        return tabla

    def _make_footer(self) -> QWidget:
        w = QWidget()
        w.setStyleSheet("background: transparent;")
        h = QHBoxLayout(w)
        h.setContentsMargins(0, 0, 0, 0)

        # Antes solo habia la etiqueta "Página 1 de N": los metodos de pagina anterior/siguiente existian pero
        # ningun boton los llamaba, asi que no se podia pasar de la primera pagina.
        self.paginacion = ControlPaginacion()
        self.paginacion.pagina_cambiada.connect(lambda _pagina: self.cargar_cuentas())
        h.addWidget(self.paginacion)
        h.addStretch()

        # Abono a cualquier cliente aunque no tenga facturas BCV pendientes: el pago
        # queda como saldo a favor (nota de credito) -- el listado solo muestra clientes
        # con deuda o saldo a favor, asi que el cliente se elige en un dialogo aparte.
        btn_abono_cliente = QPushButton("Abono a Cliente")
        btn_abono_cliente.setIcon(qta.icon("fa5s.hand-holding-usd", color=COLOR_TEXT_DARK))
        btn_abono_cliente.setObjectName("BtnPrimary")
        btn_abono_cliente.setFixedHeight(32)
        btn_abono_cliente.setAutoDefault(False)
        btn_abono_cliente.clicked.connect(self._abono_a_cliente)
        h.addWidget(btn_abono_cliente)

        btn_ver_detalle = QPushButton("Ver Detalle")
        btn_ver_detalle.setIcon(qta.icon("fa5s.list", color=COLOR_TEXT_DARK))
        btn_ver_detalle.setObjectName("BtnSecondary")
        btn_ver_detalle.setFixedHeight(32)
        btn_ver_detalle.clicked.connect(self._ver_detalle_factura)
        h.addWidget(btn_ver_detalle)

        return w

    def _mostrar_tasa(self, tasa: dict | None) -> None:
        if tasa and tasa.get("tasa_bcv"):
            self._tasa_bcv = float(tasa["tasa_bcv"])
            self.lbl_tasa.setText(f"Tasa BCV: {self._tasa_bcv:,.2f} Bs/USD")
            self.lbl_tasa.setVisible(True)
        else:
            self._tasa_bcv = None
            self.lbl_tasa.setVisible(False)

    def cargar_cuentas(self, silencioso: bool = False, sincrono: bool = False) -> None:
        self.cargar_async(
            "cuentas",
            _tarea_cargar_cuentas_bcv,
            self._mostrar_cuentas,
            texto_error="No se pudieron cargar las cuentas por cobrar BCV.",
            texto_sin_permiso="No tienes permiso para ver cuentas por cobrar BCV.",
            silencioso=silencioso,
            sincrono=sincrono,
            id_usuario=self.id_usuario,
            estado=self._estado_filtro,
            id_vendedor=self.vendedor_combo.currentData(),
            pagina=self.pagina_actual,
            por_pagina=POR_PAGINA,
            busqueda=self.texto_busqueda or None,
        )

    def _mostrar_cuentas(self, datos: dict) -> None:
        self._mostrar_tasa(datos["tasa"])
        self._mostrar_datos(datos["resultado"])

    @staticmethod
    def _item_numerico(texto: str, alineacion: Qt.AlignmentFlag = Qt.AlignmentFlag.AlignRight) -> QTableWidgetItem:
        """Celda alineada como su encabezado (importes a la derecha, dias y fecha al centro)."""
        item = QTableWidgetItem(texto)
        item.setTextAlignment(int(alineacion | Qt.AlignmentFlag.AlignVCenter))
        return item

    def _mostrar_datos(self, resultado: dict) -> None:
        self.tabla.setRowCount(0)
        items = resultado.get("items", [])
        self._cuentas_cargadas = items
        total = resultado.get("total", 0)
        pagina = resultado.get("pagina", 1)

        for item in items:
            fila = self.tabla.rowCount()
            self.tabla.insertRow(fila)

            # ID Cliente (oculto)
            self.tabla.setItem(fila, 0, QTableWidgetItem(str(item.id_cliente)))

            # CLIENTE
            self.tabla.setItem(fila, 1, QTableWidgetItem(item.nombre_cliente))

            # SALDO PENDIENTE (acumulado)
            saldo = _as_decimal(item.saldo_pendiente)
            saldo_text = f"${float(saldo):,.2f}"
            if self._tasa_bcv:
                tasa_bcv = float(self._tasa_bcv) if not isinstance(self._tasa_bcv, float) else self._tasa_bcv
                saldo_text = f"${float(saldo):,.2f} / Bs {float(saldo * Decimal(str(tasa_bcv))):,.2f}"
            self.tabla.setItem(fila, 2, self._item_numerico(saldo_text))

            # SALDO A FAVOR (acumulado)
            saldo_favor = _as_decimal(item.saldo_favor)
            saldo_favor_text = f"${float(saldo_favor):,.2f}"
            if self._tasa_bcv:
                tasa_bcv = float(self._tasa_bcv) if not isinstance(self._tasa_bcv, float) else self._tasa_bcv
                saldo_favor_text = f"${float(saldo_favor):,.2f} / Bs {float(saldo_favor * Decimal(str(tasa_bcv))):,.2f}"
            self.tabla.setItem(fila, 3, self._item_numerico(saldo_favor_text))

            # SALDO VENCIDO BCV (acumulado de facturas vencidas)
            saldo_vencido = _as_decimal(getattr(item, "saldo_vencido_bcv", Decimal("0.00")))
            saldo_vencido_text = f"${float(saldo_vencido):,.2f}"
            if self._tasa_bcv:
                tasa_bcv = float(self._tasa_bcv) if not isinstance(self._tasa_bcv, float) else self._tasa_bcv
                saldo_vencido_text = (
                    f"${float(saldo_vencido):,.2f} / Bs {float(saldo_vencido * Decimal(str(tasa_bcv))):,.2f}"
                )
            self.tabla.setItem(fila, 4, self._item_numerico(saldo_vencido_text))

            # DÍAS (transcurridos desde la factura pendiente mas antigua)
            dias_text = _dias_desde_emision(item.fecha_emision)
            self.tabla.setItem(fila, 5, self._item_numerico(dias_text, Qt.AlignmentFlag.AlignCenter))

            # FECHA FACTURA (fecha de emisión más antigua)
            fecha_factura_text = item.fecha_emision.strftime("%d/%m/%Y") if item.fecha_emision else "N/A"
            self.tabla.setItem(fila, 6, self._item_numerico(fecha_factura_text, Qt.AlignmentFlag.AlignCenter))

            # ESTADO
            estado = getattr(item, "estado_visual", item.estado)
            badge = EstadoBadge(estado, COLORES_ESTADO_CXC_BCV.get(estado, COLOR_TEXT_MEDIUM))
            self.tabla.setCellWidget(fila, 7, badge)

        # Pagina y total_paginas vienen ya corregidos por el servicio (paginar()).
        self.paginacion.actualizar_desde(resultado)

        self.lbl_total.setText(f"{resultado.get('clientes_con_deuda', total)} clientes con saldo pendiente")
        # Todas las paginas de los clientes filtrados (lo suma el servicio), igual que el conteo de arriba.
        saldo_total = _as_decimal(resultado.get("saldo_total_general", Decimal("0.00")))
        self.lbl_saldo_total.setText(f"${float(saldo_total):,.2f}")
        saldo_favor_total = _as_decimal(resultado.get("saldo_favor_general", Decimal("0.00")))
        clientes_favor = int(resultado.get("clientes_con_saldo_favor") or 0)
        texto_favor = f"Saldo a favor: ${float(saldo_favor_total):,.2f}"
        if clientes_favor:
            texto_favor += f" ({clientes_favor} cliente{'s' if clientes_favor != 1 else ''})"
        self.lbl_saldo_favor.setText(texto_favor)

        logger.info(f"Mostrando {len(items)} clientes agrupados de {total} total, página {pagina}")

    def _cargar_vendedores(self) -> None:
        """Pide en un hilo aparte la lista de vendedores del combo de filtro (la ventana no espera a la base)."""
        self.cargar_async(
            "vendedores",
            tarea_vendedores_para_filtro,
            self._llenar_vendedores,
            texto_error="No se pudo cargar la lista de vendedores.",
            silencioso=True,
        )

    def _llenar_vendedores(self, vendedores: list) -> None:
        llenar_combo_vendedores(self.vendedor_combo, vendedores, self.usuario)

    def _on_filtro_cambiado(self) -> None:
        self._estado_filtro = self.estado_combo.currentData()
        self.pagina_actual = 1
        self.cargar_cuentas()

    def _busqueda_dinamica(self) -> None:
        self.buscar_con_pausa(self._buscar_tecleando)

    def _buscar_tecleando(self) -> None:
        self.texto_busqueda = self.buscar_input.text().strip()
        self.pagina_actual = 1
        self.cargar_cuentas(silencioso=True)  # no enciende la barra de carga

    def _buscar_desde_inicio(self) -> None:
        self._on_filtro_cambiado()

    def _on_fila_doble_click(self) -> None:
        """Maneja el doble clic en una fila para mostrar las cuentas individuales del cliente."""
        filas = self.tabla.selectionModel().selectedRows()
        if not filas:
            return

        row = filas[0].row()
        if row >= 0 and row < self.tabla.rowCount() and row < len(self._cuentas_cargadas):
            item = self._cuentas_cargadas[row]
            self._mostrar_cuentas_cliente(item)

    def _mostrar_cuentas_cliente(self, item) -> None:
        """Pide en un hilo aparte las cuentas individuales del cliente y abre el dialogo al llegar."""
        self._cliente_del_detalle = item
        self.cargar_async(
            "detalle_cliente",
            _tarea_cuentas_cliente_bcv,
            self._abrir_cuentas_cliente,
            texto_error="No se pudieron cargar las cuentas.",
            texto_sin_permiso="No tienes permiso para ver cuentas por cobrar BCV.",
            session_factory=self.session_factory,
            id_cliente=item.id_cliente,
        )

    def _abrir_cuentas_cliente(self, datos: dict) -> None:
        session = datos["session"]
        item = self._cliente_del_detalle
        try:
            cuentas = datos["cuentas"]
            if not cuentas:
                mensaje = f"El cliente {item.nombre_cliente} no tiene cuentas pendientes."
                MessageBox.information(self, "Sin cuentas", mensaje)
                return

            tasa_bcv_float = float(self._tasa_bcv) if self._tasa_bcv else None
            dialog = DetalleCuentasBCVDialog(
                self.session_factory,
                datos["cliente"],
                cuentas,
                tasa_bcv_float,
                self.id_usuario,
                self,
            )
            if dialog.exec() == QDialog.DialogCode.Accepted and dialog.se_realizo_cobro:
                self.cargar_cuentas()
        except Exception as e:
            logger.exception("Error al mostrar cuentas del cliente")
            MessageBox.critical(self, "Error", f"No se pudieron cargar las cuentas: {str(e)}")
        finally:
            session.close()

    def _cobrar(self, cuenta: CuentaPorCobrarBCV) -> None:
        tasa_bcv_float = float(self._tasa_bcv) if self._tasa_bcv else None
        dialog = PagoCobroBCVDialog(self.session_factory, self.id_usuario, cuenta, tasa_bcv_float, self)
        if dialog.exec() == QDialog.DialogCode.Accepted and dialog.pago_creado:
            self.cargar_cuentas()

    def _ver_detalle_factura(self) -> None:
        """Muestra las cuentas individuales del cliente seleccionado."""
        fila_actual = self.tabla.currentRow()
        if fila_actual < 0 or fila_actual >= len(self._cuentas_cargadas):
            MessageBox.warning(
                self,
                "Selección requerida",
                "Seleccione un cliente para ver sus cuentas por cobrar BCV.",
            )
            return

        item = self._cuentas_cargadas[fila_actual]
        self._mostrar_cuentas_cliente(item)

    def _abono_a_cliente(self) -> None:
        """Abono BCV a cualquier cliente, tenga o no facturas BCV pendientes: si no
        debe nada, el pago completo queda como saldo a favor (nota de credito). El
        listado solo muestra clientes con deuda o saldo a favor, asi que el cliente se
        elige en un dialogo de busqueda aparte."""
        if not tiene_permiso(self.session_factory, self.id_usuario, "pagos", "crear"):
            MessageBox.warning(self, "Sin permiso", "No tienes permiso para registrar cobros.")
            return
        dialogo = SeleccionarClienteDialog(self.session_factory, self.id_usuario, parent=self)
        if not dialogo.exec() or dialogo.cliente_seleccionado is None:
            return
        try:
            abono = AbonoGeneralBCVDialog(
                self.session_factory,
                dialogo.cliente_seleccionado,
                self.id_usuario,
                tasa_bcv=self._tasa_bcv,
                parent=self,
            )
            if abono.exec() and abono.abono_aplicado is not None:
                MessageBox.information(self, "Abono aplicado", "El abono general BCV se aplicó con éxito.")
                self.cargar_cuentas()
        except PermisoDenegadoError:
            MessageBox.warning(self, "Sin permiso", "No tienes permiso para aplicar abonos.")
        except Exception:
            logger.exception("Fallo al aplicar abono BCV a cliente sin deuda")
            MessageBox.critical(self, "Error", "No se pudo aplicar el abono general BCV.")

    def _filtros_exportacion_cuentas_bcv(self) -> dict:
        """Estado y vendedor activos, para el encabezado del reporte exportado."""
        filtros = {}
        if self._estado_filtro:
            filtros["Estado"] = next(
                (etiqueta for etiqueta, valor in ESTADOS_FILTRO if valor == self._estado_filtro),
                self._estado_filtro,
            )
        if self.vendedor_combo.currentData():
            filtros["Vendedor"] = self.vendedor_combo.currentText()
        return filtros

    @staticmethod
    def _fila_totales_cuentas_bcv(items: list, cantidad_columnas: int) -> list:
        """Fila de totales del reporte: suma Saldo Pendiente, Saldo a Favor y Saldo Vencido BCV."""
        fila = [""] * cantidad_columnas
        for columna, atributo in ((1, "saldo_pendiente"), (2, "saldo_favor"), (3, "saldo_vencido_bcv")):
            fila[columna] = float(sum(_as_decimal(getattr(item, atributo, Decimal("0.00"))) for item in items))
        return fila

    def _exportar_excel_cuentas_bcv(self) -> None:
        try:
            session = self.session_factory()
            try:
                resultado = reintentar_en_deadlock(
                    lambda: PagoBCVService.listar_cuentas_por_cobrar_bcv_agrupadas(
                        session=session,
                        estado=self._estado_filtro,
                        id_vendedor=self.vendedor_combo.currentData(),
                        pagina=1,
                        por_pagina=10000,  # Exportar todo
                        id_usuario=self.id_usuario,
                    ),
                    session=session,
                )
                items = resultado.get("items", [])
                encabezados = [
                    "CLIENTE",
                    "SALDO PENDIENTE",
                    "SALDO A FAVOR",
                    "SALDO VENCIDO BCV",
                    "DÍAS",
                    "FECHA FACTURA",
                    "ESTADO",
                ]
                filas = []
                for item in items:
                    fila = [
                        item.nombre_cliente,
                        float(item.saldo_pendiente),
                        float(item.saldo_favor),
                        float(getattr(item, "saldo_vencido_bcv", Decimal("0.00"))),
                        _dias_desde_emision(item.fecha_emision),
                        (item.fecha_emision.strftime("%d/%m/%Y") if item.fecha_emision else "N/A"),
                        item.estado,
                    ]
                    filas.append(fila)

                ruta, _ = QFileDialog.getSaveFileName(
                    self,
                    "Exportar cuentas por cobrar BCV",
                    "cuentas_por_cobrar_bcv.xlsx",
                    "Excel (*.xlsx)",
                )
                if ruta:
                    config_empresa = EmpresaService.obtener_datos_documento(session)
                    exportar_excel(
                        ruta,
                        encabezados,
                        filas,
                        titulo="Cuentas por Cobrar BCV (Agrupadas por Cliente)",
                        config_empresa=config_empresa,
                        filtros=self._filtros_exportacion_cuentas_bcv(),
                        total_row=self._fila_totales_cuentas_bcv(items, len(encabezados)),
                        total_label="TOTALES",
                    )
            finally:
                session.close()
        except Exception as e:
            logger.exception("Error al exportar cuentas por cobrar BCV a Excel")
            MessageBox.critical(self, "Error", f"No se pudo exportar a Excel: {str(e)}")

    def _exportar_pdf_cuentas_bcv(self) -> None:
        try:
            session = self.session_factory()
            try:
                resultado = reintentar_en_deadlock(
                    lambda: PagoBCVService.listar_cuentas_por_cobrar_bcv_agrupadas(
                        session=session,
                        estado=self._estado_filtro,
                        id_vendedor=self.vendedor_combo.currentData(),
                        pagina=1,
                        por_pagina=10000,  # Exportar todo
                        id_usuario=self.id_usuario,
                    ),
                    session=session,
                )
                items = resultado.get("items", [])
                encabezados = [
                    "CLIENTE",
                    "SALDO PENDIENTE",
                    "SALDO A FAVOR",
                    "SALDO VENCIDO BCV",
                    "DÍAS",
                    "FECHA FACTURA",
                    "ESTADO",
                ]
                filas = []
                for item in items:
                    fila = [
                        item.nombre_cliente,
                        float(item.saldo_pendiente),
                        float(item.saldo_favor),
                        float(getattr(item, "saldo_vencido_bcv", Decimal("0.00"))),
                        _dias_desde_emision(item.fecha_emision),
                        (item.fecha_emision.strftime("%d/%m/%Y") if item.fecha_emision else "N/A"),
                        item.estado,
                    ]
                    filas.append(fila)

                ruta, _ = QFileDialog.getSaveFileName(
                    self,
                    "Exportar cuentas por cobrar BCV",
                    "cuentas_por_cobrar_bcv.pdf",
                    "PDF (*.pdf)",
                )
                if ruta:
                    config_empresa = EmpresaService.obtener_datos_documento(session)
                    exportar_pdf(
                        ruta,
                        "Cuentas por Cobrar BCV (Agrupadas por Cliente)",
                        encabezados,
                        filas,
                        filtros=self._filtros_exportacion_cuentas_bcv(),
                        col_widths=[1.6, 1.2, 1.2, 1.4, 0.7, 1.1, 1.0],
                        config_empresa=config_empresa,
                        total_row=self._fila_totales_cuentas_bcv(items, len(encabezados)),
                        total_label="TOTALES",
                    )
            finally:
                session.close()
        except Exception as e:
            logger.exception("Error al exportar cuentas por cobrar BCV a PDF")
            MessageBox.critical(self, "Error", f"No se pudo exportar a PDF: {str(e)}")
