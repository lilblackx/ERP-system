"""Modulo unico de Compras: flujo OC -> NR -> Compra (el Pago vive aparte, ver mas abajo).
El modulo anterior de "compra directa" (compras_panel.py/compra_form_dialog.py/
compra_detalle_dialog.py) se elimino para no tener dos entradas de Compras en el menu --
el backend que usaba (CompraService.registrar_compra/anular_compra/obtener_compra/
listar_compras) sigue existiendo intacto en app/services/compras.py (con sus tests), solo
que hoy ninguna UI lo llama; CompraService.crear_compra_desde_oc (usado aca) es una
funcion aparte.

ComprasView agrupa 3 pestanas (Ordenes de Compra, Recepciones, Facturas) que cubren el
ciclo de compra: crear OC -> recibir mercancia (parcial, con rechazo) -> facturar contra
lo recibido. La pestana de CxP/pago (que vivio aca en un momento) se movio a su propio
modulo -- ver app/ui/cuentas_por_pagar_panel.py (CuentasPorPagarPanel), pedido explicito
del usuario de no mezclar "pagar" con "comprar" en la misma pantalla. Mismo patron visual
que el resto de la app (paleta/tipografia de app/ui/styles.py), heredando de QWidget igual
que todos los paneles existentes -- no hay una clase base propia en este proyecto (ver
ClientesPanel/FacturacionPanel, todos QWidget directo)."""

import logging
from collections.abc import Callable
from decimal import Decimal

import qtawesome as qta
from PySide6.QtCore import QDate, QSize, Qt, QTimer
from PySide6.QtGui import QShowEvent
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QComboBox,
    QDateEdit,
    QDialog,
    QFileDialog,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QPushButton,
    QSizePolicy,
    QSpacerItem,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)
from sqlalchemy.orm import Session

from app.db.models import Compra, CompraOC, NotaDevolucionDetalle, NotaRecepcion, Usuario
from app.services.compra_oc import CompraOCService
from app.services.compras import CompraService, cantidades_por_facturar
from app.services.empresa import EmpresaService
from app.services.exportacion import exportar_excel, exportar_pdf, valor_para_exportar
from app.services.inventario import PrecioService, ProductoService
from app.services.nota_recepcion import NotaRecepcionService
from app.services.permisos import PermisoDenegadoError
from app.services.proveedores import ProveedorService
from app.services.usuarios import UsuarioService
from app.ui.auto_refresco import AutoRefresco
from app.ui.calendario import preparar_campo_fecha
from app.ui.carga_asincrona import CargaAsincronaMixin
from app.ui.compra_detalle_dialog import CompraDetalleDialog
from app.ui.confirmacion import Resumen, Tabla, confirmar_operacion, formatear_cantidad, monto_usd
from app.ui.exportacion_completa import POR_PAGINA_EXPORTACION, ExportacionCompletaMixin
from app.ui.message_box import MessageBox
from app.ui.nota_recepcion_detalle_dialog import NotaRecepcionDetalleDialog
from app.ui.numeric_inputs import NumericFieldType, NumericLineEdit, _as_decimal
from app.ui.orden_compra_detalle_dialog import OrdenCompraDetalleDialog
from app.ui.paginacion import ControlPaginacion, PaginasPorClave
from app.ui.pago_linea_dialog import METODOS_PAGO, PagoLineaDialog
from app.ui.pantalla import ajustar_tamano, hacer_desplazable
from app.ui.permisos_ui import MixinPermisos
from app.ui.styles import (
    ASTERISCO_REQUERIDO,
    BUTTON_PRIMARY_QSS,
    BUTTON_SECONDARY_QSS,
    COLOR_BLUE_LIGHTER,
    COLOR_BORDER,
    COLOR_CARD_BG,
    COLOR_CONTENT_BG,
    COLOR_DANGER,
    COLOR_FIELD_BG,
    COLOR_INFO_BG,
    COLOR_PRIMARY,
    COLOR_PRIMARY_DARK,
    COLOR_PRIMARY_LIGHT,
    COLOR_SUCCESS,
    COLOR_TABLE_HEADER,
    COLOR_TEXT_DARK,
    COLOR_TEXT_DARK_SLATE,
    COLOR_TEXT_MEDIUM,
    COLOR_TEXT_MUTED,
    COLOR_WARNING,
    COLOR_WHITE,
    FONT_FAMILY,
    ICON_CHEVRON_DOWN_URL,
    SEARCH_QSS,
    TABLE_QSS,
    TABS_QSS,
    EstadoBadge,
    alinear_encabezados,
    aplicar_fondo_panel,
    aplicar_sombra,
    dar_ancho_a_texto,
    estilizar_tarjeta,
)
from app.ui.toolbar_popups import BotonExportar, BotonFiltros

logger = logging.getLogger(__name__)

_ETIQUETAS_METODO = {valor: etiqueta for etiqueta, valor in METODOS_PAGO}
LIMITE_CATALOGO = 50  # mismo criterio D-01 que factura_form_dialog.py
DEBOUNCE_BUSQUEDA_MS = 300
POR_PAGINA = 20
# Tope de OC candidatas en los selectores de "Nueva Recepcion"/"Nueva Factura" (ya
# filtradas por estado en la consulta, ver CompraOCService.listar_ocs(estados=...)).
POR_PAGINA_SELECTOR_OC = 5_000

MOTIVOS_DEVOLUCION = [
    "Unidades Defectuosas",
    "No Cumple Especificación",
    "Daño en Tránsito",
]

COLORES_ESTADO_OC = {
    "PENDIENTE": COLOR_WARNING,
    "PARCIAL": COLOR_PRIMARY,
    "COMPLETA": COLOR_SUCCESS,
    "ANULADA": COLOR_DANGER,
}
COLORES_ESTADO_NR = {
    "RECIBIDA": COLOR_SUCCESS,
    "PARCIAL": COLOR_PRIMARY,
    "FACTURADA": COLOR_TEXT_MUTED,
    "ANULADA": COLOR_DANGER,
}
COLORES_ESTADO_COMPRA = {"EMITIDA": COLOR_SUCCESS, "ANULADA": COLOR_DANGER}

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
QLabel.SectionTitle {{
    font-size: 11px;
    font-weight: bold;
    color: {COLOR_PRIMARY};
    letter-spacing: 0.8px;
    padding-bottom: 2px;
}}
QLineEdit, QComboBox, QDateEdit {{
    background-color: {COLOR_WHITE};
    border: 1px solid {COLOR_BORDER};
    border-radius: 6px;
    padding: 5px 10px;
    font-size: 13px;
    color: {COLOR_TEXT_DARK};
    min-height: 20px;
}}
QLineEdit:focus, QComboBox:focus, QDateEdit:focus {{
    border: 1.5px solid {COLOR_PRIMARY};
    background-color: {COLOR_WHITE};
}}
QComboBox::drop-down, QDateEdit::drop-down {{
    border: none;
    width: 22px;
}}
QComboBox::down-arrow, QDateEdit::down-arrow {{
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
QPushButton#BtnAgregar {{
    background-color: {COLOR_INFO_BG};
    color: {COLOR_PRIMARY};
    border: 1px solid {COLOR_BLUE_LIGHTER};
    border-radius: 6px;
    padding: 5px 14px;
    font-size: 13px;
    font-weight: bold;
}}
QPushButton#BtnAgregar:hover {{
    background-color: #DBEAFE;
}}
QPushButton#BtnQuitarIcono {{
    background-color: transparent;
    border: none;
    padding: 2px;
}}
QPushButton#BtnQuitarIcono:hover {{
    background-color: #FEE2E2;
    border-radius: 4px;
}}
"""


def _tabla_lecturas(columnas: list[str]) -> QTableWidget:
    """Tabla de solo lectura (no editable, sin seleccion multiple) -- helper compartido
    por los dialogos de esta pantalla que muestran lineas de una OC/NR con una celda
    editable (spinbox) por fila, mismo estilo que TABLE_QSS del resto de la app."""
    tabla = QTableWidget(0, len(columnas))
    tabla.setHorizontalHeaderLabels(columnas)
    tabla.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
    tabla.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    tabla.setAlternatingRowColors(True)
    tabla.setShowGrid(False)
    tabla.verticalHeader().setVisible(False)
    tabla.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    dar_ancho_a_texto(tabla)
    tabla.setStyleSheet(TABLE_QSS)
    aplicar_sombra(tabla)
    return tabla


# =============================================================================
# Dialogo: Nueva Orden de Compra
# =============================================================================


class OrdenCompraFormDialog(QDialog):
    """Cabecera (proveedor + fecha estimada) + carrito de productos, mismo patron que
    FacturaFormDialog (factura_form_dialog.py) pero sin pago -- una OC es solo la
    solicitud, el pago llega recien en el paso Compra."""

    def __init__(self, session: Session, id_usuario: int | None, parent=None):
        super().__init__(parent)
        self.session = session
        self.id_usuario = id_usuario
        self.items: list[dict] = []
        self.oc_creada: CompraOC | None = None
        self._proveedores: list = []
        self._productos: list = []

        self.setWindowTitle("Nueva Orden de Compra")
        ajustar_tamano(self, 820, 620, 760, 560)
        self.setStyleSheet(DIALOG_STYLE)
        self.setWindowFlags(self.windowFlags() & ~Qt.WindowType.WindowContextHelpButtonHint)

        self._build_ui()
        hacer_desplazable(self)
        self._cargar_proveedores()
        self._cargar_productos()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(20, 16, 20, 16)
        root.setSpacing(12)

        header = QHBoxLayout()
        icon_lbl = QLabel()
        icon_lbl.setPixmap(qta.icon("fa5s.file-signature", color=COLOR_PRIMARY).pixmap(QSize(22, 22)))
        icon_lbl.setStyleSheet(
            f"background-color: {COLOR_INFO_BG}; border: 1.5px solid "
            f"{COLOR_BLUE_LIGHTER}; border-radius: 8px; padding: 6px;"
        )
        icon_lbl.setFixedSize(38, 38)
        icon_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        titulos = QVBoxLayout()
        titulos.setSpacing(1)
        lbl_titulo = QLabel("Nueva Orden de Compra")
        lbl_titulo.setStyleSheet(f"font-size: 17px; font-weight: bold; color: {COLOR_TEXT_DARK};")
        lbl_subtitulo = QLabel("Seleccione el proveedor y agregue los productos solicitados.")
        lbl_subtitulo.setStyleSheet(f"font-size: 12px; color: {COLOR_TEXT_MUTED};")
        titulos.addWidget(lbl_titulo)
        titulos.addWidget(lbl_subtitulo)
        header.addWidget(icon_lbl)
        header.addLayout(titulos)
        header.addStretch()
        root.addLayout(header)

        root.addWidget(self._make_card_cabecera())
        root.addWidget(self._make_card_carrito(), stretch=1)
        root.addLayout(self._make_footer())

    def _make_card_cabecera(self) -> QWidget:
        card = QWidget()
        card.setObjectName("SectionCard")
        aplicar_sombra(card)
        layout = QVBoxLayout(card)
        layout.setContentsMargins(16, 12, 16, 14)
        layout.setSpacing(8)

        titulo = QLabel("DATOS DE LA ORDEN")
        titulo.setProperty("class", "SectionTitle")
        layout.addWidget(titulo)

        grid = QGridLayout()
        grid.setSpacing(8)
        for col in range(2):
            grid.setColumnStretch(col, 1)

        lbl_proveedor = QLabel(f"Proveedor {ASTERISCO_REQUERIDO}")
        lbl_proveedor.setProperty("class", "FormLabel")
        self.proveedor_buscar_input = QLineEdit()
        self.proveedor_buscar_input.setPlaceholderText("Buscar proveedor…")
        self.proveedor_buscar_input.setFixedHeight(30)
        self.proveedor_buscar_input.textChanged.connect(self._filtrar_proveedores)
        self.proveedor_combo = QComboBox()
        self.proveedor_combo.setFixedHeight(32)
        grid.addWidget(lbl_proveedor, 0, 0, 1, 2)
        grid.addWidget(self.proveedor_buscar_input, 1, 0, 1, 2)
        grid.addWidget(self.proveedor_combo, 2, 0, 1, 2)

        lbl_fecha = QLabel("Fecha Estimada de Entrega")
        lbl_fecha.setProperty("class", "FormLabel")
        self.fecha_entrega_input = QDateEdit()
        preparar_campo_fecha(self.fecha_entrega_input)
        self.fecha_entrega_input.setDisplayFormat("dd/MM/yyyy")
        self.fecha_entrega_input.setMinimumDate(QDate.currentDate())
        self.fecha_entrega_input.setDate(QDate.currentDate().addDays(7))
        self.fecha_entrega_input.setFixedHeight(32)
        grid.addWidget(lbl_fecha, 3, 0)
        grid.addWidget(self.fecha_entrega_input, 4, 0)

        lbl_obs = QLabel("Observaciones")
        lbl_obs.setProperty("class", "FormLabel")
        self.observaciones_input = QLineEdit()
        self.observaciones_input.setPlaceholderText("Opcional")
        self.observaciones_input.setMaxLength(255)
        self.observaciones_input.setFixedHeight(32)
        grid.addWidget(lbl_obs, 3, 1)
        grid.addWidget(self.observaciones_input, 4, 1)

        layout.addLayout(grid)
        return card

    def _make_card_carrito(self) -> QWidget:
        card = QWidget()
        card.setObjectName("SectionCard")
        aplicar_sombra(card)
        layout = QVBoxLayout(card)
        layout.setContentsMargins(16, 12, 16, 14)
        layout.setSpacing(8)

        titulo = QLabel("PRODUCTOS SOLICITADOS")
        titulo.setProperty("class", "SectionTitle")
        layout.addWidget(titulo)

        fila_agregar = QHBoxLayout()
        fila_agregar.setSpacing(6)
        self.producto_buscar_input = QLineEdit()
        self.producto_buscar_input.setPlaceholderText("Buscar producto…")
        self.producto_buscar_input.setFixedHeight(32)
        self.producto_buscar_input.textChanged.connect(self._filtrar_productos)
        self.producto_combo = QComboBox()
        self.producto_combo.setFixedHeight(32)
        self.producto_combo.setMinimumWidth(220)
        self.producto_combo.currentIndexChanged.connect(self._on_producto_cambiado)
        # cantidad_solicitada/precio_unitario de compra_oc_detalle son Numeric(18,4) --
        # decimals=4, no el default de 2 (ver app/db/models.py CompraOCDetalle).
        self.cantidad_input = NumericLineEdit(NumericFieldType.QUANTITY, decimals=4, min_value=Decimal("0.01"))
        self.cantidad_input.set_value(1)
        self.cantidad_input.setFixedHeight(32)
        self.cantidad_input.setFixedWidth(100)
        self.precio_input = NumericLineEdit(NumericFieldType.AMOUNT, decimals=4, min_value=Decimal("0.01"), prefix="$ ")
        self.precio_input.setFixedHeight(32)
        self.precio_input.setFixedWidth(130)
        btn_agregar = QPushButton(" Agregar")
        btn_agregar.setObjectName("BtnAgregar")
        btn_agregar.setIcon(qta.icon("fa5s.cart-plus", color=COLOR_PRIMARY))
        btn_agregar.setFixedHeight(32)
        btn_agregar.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_agregar.setAutoDefault(False)
        btn_agregar.clicked.connect(self._agregar_item)
        fila_agregar.addWidget(self.producto_buscar_input, stretch=1)
        fila_agregar.addWidget(self.producto_combo, stretch=2)
        fila_agregar.addWidget(self.cantidad_input)
        fila_agregar.addWidget(self.precio_input)
        fila_agregar.addWidget(btn_agregar)
        layout.addLayout(fila_agregar)

        # Precios de venta del producto (Precio 1/2/3 de producto_precios): al crear la
        # OC se vuelcan a la ficha del producto junto con el costo (precio_unitario de
        # la linea). Vacio = conservar el precio que ya tiene el producto.
        fila_precios = QHBoxLayout()
        fila_precios.setSpacing(6)
        lbl_precios = QLabel("Precios de venta:")
        lbl_precios.setStyleSheet(f"font-size: 12px; color: {COLOR_TEXT_MUTED};")
        fila_precios.addWidget(lbl_precios)
        self.precio_venta_inputs = []
        for i in range(1, 4):
            lbl_num = QLabel(f"P{i}")
            lbl_num.setStyleSheet(f"font-size: 12px; color: {COLOR_TEXT_MUTED};")
            fila_precios.addWidget(lbl_num)
            inp = NumericLineEdit(NumericFieldType.AMOUNT, decimals=2, min_value=Decimal("0"))
            inp.setFixedHeight(32)
            inp.setFixedWidth(90)
            self.precio_venta_inputs.append(inp)
            fila_precios.addWidget(inp)
        fila_precios.addStretch()
        layout.addLayout(fila_precios)

        self.tabla_items = _tabla_lecturas(["Producto", "Cantidad", "Precio Unit.", "Subtotal", "Precios Venta", ""])
        self.tabla_items.horizontalHeader().setSectionResizeMode(5, QHeaderView.ResizeMode.Fixed)
        self.tabla_items.setColumnWidth(5, 70)
        alinear_encabezados(
            self.tabla_items,
            {
                0: Qt.AlignmentFlag.AlignLeft,
                1: Qt.AlignmentFlag.AlignRight,
                2: Qt.AlignmentFlag.AlignRight,
                3: Qt.AlignmentFlag.AlignRight,
                4: Qt.AlignmentFlag.AlignLeft,
            },
        )
        self.tabla_items.setMinimumHeight(140)
        layout.addWidget(self.tabla_items, stretch=1)

        fila_total = QHBoxLayout()
        fila_total.addStretch()
        self.lbl_total = QLabel("Total: $0.00")
        self.lbl_total.setStyleSheet(f"font-size: 16px; font-weight: bold; color: {COLOR_TEXT_DARK};")
        fila_total.addWidget(self.lbl_total)
        layout.addLayout(fila_total)
        return card

    def _make_footer(self) -> QHBoxLayout:
        footer = QHBoxLayout()
        footer.addStretch()
        btn_cancelar = QPushButton("Cancelar")
        btn_cancelar.setObjectName("BtnSecondary")
        btn_cancelar.setFixedHeight(36)
        btn_cancelar.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_cancelar.setAutoDefault(False)
        btn_cancelar.clicked.connect(self.reject)
        self.btn_crear = QPushButton("Crear Orden de Compra")
        self.btn_crear.setIcon(qta.icon("fa5s.check", color="#FFFFFF"))
        self.btn_crear.setObjectName("BtnPrimary")
        self.btn_crear.setFixedHeight(36)
        self.btn_crear.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_crear.setAutoDefault(False)
        self.btn_crear.clicked.connect(self._validar_y_aceptar)
        footer.addWidget(btn_cancelar)
        footer.addWidget(self.btn_crear)
        return footer

    # ── Proveedor / producto (busqueda server-side, D-01) ───────────────────

    def _cargar_proveedores(self) -> None:
        self._buscar_proveedores(None)

    def _buscar_proveedores(self, texto: str | None) -> None:
        try:
            resultado = ProveedorService.listar(
                self.session,
                texto_busqueda=texto,
                estado_proveedor="ACTIVO",
                id_usuario=self.id_usuario,
                por_pagina=LIMITE_CATALOGO,
            )
            self._proveedores = resultado["items"]
        except PermisoDenegadoError:
            self._proveedores = []
        self.proveedor_combo.blockSignals(True)
        self.proveedor_combo.clear()
        if not self._proveedores:
            self.proveedor_combo.addItem("Sin resultados")
        for p in self._proveedores:
            self.proveedor_combo.addItem(p.nombre_razon_social, p.id_proveedor)
        self.proveedor_combo.blockSignals(False)
        self.proveedor_combo.setEnabled(bool(self._proveedores))

    def _filtrar_proveedores(self, texto: str) -> None:
        if not hasattr(self, "_timer_prov"):
            self._timer_prov = QTimer(self)
            self._timer_prov.setSingleShot(True)
            self._timer_prov.timeout.connect(
                lambda: self._buscar_proveedores(self.proveedor_buscar_input.text().strip() or None)
            )
        self._timer_prov.start(DEBOUNCE_BUSQUEDA_MS)

    def _cargar_productos(self) -> None:
        self._buscar_productos(None)

    def _buscar_productos(self, texto: str | None) -> None:
        resultado = ProductoService.buscar(
            self.session,
            texto=texto,
            por_pagina=LIMITE_CATALOGO,
            id_usuario=self.id_usuario,
        )
        self._productos = [p for p in resultado["items"] if (p.estado_producto or "ACTIVO") == "ACTIVO"]
        self.producto_combo.blockSignals(True)
        self.producto_combo.clear()
        if not self._productos:
            self.producto_combo.addItem("Sin resultados")
        for p in self._productos:
            self.producto_combo.addItem(f"{p.cod_producto} - {p.nombre_producto}", p.id_producto)
        self.producto_combo.blockSignals(False)
        self.producto_combo.setEnabled(bool(self._productos))
        self._on_producto_cambiado()

    def _filtrar_productos(self, texto: str) -> None:
        if not hasattr(self, "_timer_prod"):
            self._timer_prod = QTimer(self)
            self._timer_prod.setSingleShot(True)
            self._timer_prod.timeout.connect(
                lambda: self._buscar_productos(self.producto_buscar_input.text().strip() or None)
            )
        self._timer_prod.start(DEBOUNCE_BUSQUEDA_MS)

    def _on_producto_cambiado(self) -> None:
        id_producto = self.producto_combo.currentData()
        self.cantidad_input.set_value(1)
        for inp in self.precio_venta_inputs:
            inp.set_value(None)
        if id_producto is None:
            self.precio_input.set_value(0)
            return
        producto = next((p for p in self._productos if p.id_producto == id_producto), None)
        self.precio_input.set_value(producto.costo_producto if producto and producto.costo_producto else 0)
        # Precargar los precios de venta actuales del producto: lo que el usuario no
        # toque se conserva al crear la OC. Sin permiso de lectura quedan vacios.
        try:
            precio = PrecioService.obtener_precio(self.session, id_producto, id_usuario=self.id_usuario)
        except PermisoDenegadoError:
            precio = None
        if precio is not None:
            for inp, valor in zip(
                self.precio_venta_inputs, (precio.precio_1, precio.precio_2, precio.precio_3), strict=True
            ):
                if valor:
                    inp.set_value(valor)

    # ── Carrito ────────────────────────────────────────────────────────────

    def _agregar_item(self) -> None:
        id_producto = self.producto_combo.currentData()
        if id_producto is None:
            MessageBox.warning(self, "Producto requerido", "Seleccione un producto para agregar.")
            return
        # Se conservan como Decimal (no float) de aca en adelante: cantidad_solicitada/
        # precio_unitario de compra_oc_detalle son Numeric(18,4) y CompraOCService.crear_oc
        # los usa con precision completa -- pasar por float perderia esos 4 decimales.
        cantidad = self.cantidad_input.get_value()
        precio = self.precio_input.get_value()
        if cantidad is None or cantidad <= 0 or precio is None or precio <= 0:
            MessageBox.warning(self, "Datos inválidos", "Cantidad y precio deben ser mayores a cero.")
            return
        # 0/vacio en un precio de venta = "conservar el actual" (None), no ponerlo en 0.
        precios_venta = {
            f"precio_{i}": (valor if (valor := inp.get_value()) is not None and valor > 0 else None)
            for i, inp in enumerate(self.precio_venta_inputs, start=1)
        }
        if not any(precios_venta.values()):
            precios_venta = None
        nombre = self.producto_combo.currentText()
        existente = next((it for it in self.items if it["id_producto"] == id_producto), None)
        if existente is not None:
            existente["cantidad"] += cantidad
            if precios_venta is not None:
                existente["precios_venta"] = precios_venta
        else:
            self.items.append(
                {
                    "id_producto": id_producto,
                    "nombre_producto": nombre,
                    "cantidad": cantidad,
                    "precio": precio,
                    "precios_venta": precios_venta,
                }
            )
        self._refrescar_tabla()
        self.producto_buscar_input.clear()

    def _quitar_item(self, indice: int) -> None:
        del self.items[indice]
        self._refrescar_tabla()

    def _refrescar_tabla(self) -> None:
        self.tabla_items.setRowCount(len(self.items))
        total = Decimal("0")
        for fila, item in enumerate(self.items):
            subtotal = item["cantidad"] * item["precio"]
            total += subtotal
            self.tabla_items.setItem(fila, 0, QTableWidgetItem(item["nombre_producto"]))

            cantidad = _as_decimal(item["cantidad"])
            item_cantidad = QTableWidgetItem(f"{float(cantidad):,.2f}")
            item_cantidad.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            self.tabla_items.setItem(fila, 1, item_cantidad)

            precio = _as_decimal(item["precio"])
            item_precio = QTableWidgetItem(f"${float(precio):,.2f}")
            item_precio.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            self.tabla_items.setItem(fila, 2, item_precio)

            item_subtotal = QTableWidgetItem(f"${float(subtotal):,.2f}")
            item_subtotal.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            self.tabla_items.setItem(fila, 3, item_subtotal)

            precios = item.get("precios_venta")
            if precios:
                valores = (precios["precio_1"], precios["precio_2"], precios["precio_3"])
                partes = [f"P{i}: ${float(v):,.2f}" for i, v in enumerate(valores, start=1) if v]
                texto_precios = "  ".join(partes) if partes else "—"
            else:
                texto_precios = "—"
            item_precios = QTableWidgetItem(texto_precios)
            item_precios.setTextAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
            self.tabla_items.setItem(fila, 4, item_precios)

            btn_quitar = QPushButton()
            btn_quitar.setObjectName("BtnQuitarIcono")
            btn_quitar.setIcon(qta.icon("fa5s.trash-alt", color=COLOR_DANGER))
            btn_quitar.setIconSize(QSize(14, 14))
            btn_quitar.setFixedSize(26, 26)
            btn_quitar.setCursor(Qt.CursorShape.PointingHandCursor)
            btn_quitar.clicked.connect(lambda checked, i=fila: self._quitar_item(i))
            self.tabla_items.setCellWidget(fila, 5, btn_quitar)

        # setCellWidget() no ajusta la altura de fila sola (a diferencia de un
        # QTableWidgetItem de texto, cuyo sizeHint si participa del calculo automatico) --
        # sin este resize, un widget mas alto que la fila calculada a partir de las demas
        # columnas queda recortado. Reportado por el usuario en factura_form_dialog.py: el
        # icono de papelera se veia cortado a la mitad tras sacarle el borde/fondo al
        # boton (2026-09-09) -- mismo patron aca.
        self.tabla_items.resizeRowsToContents()
        self.lbl_total.setText(f"Total: ${float(total):,.2f}")

    # ── Validacion / datos ────────────────────────────────────────────────

    def _validar_y_aceptar(self) -> None:
        if self.proveedor_combo.currentData() is None:
            MessageBox.warning(self, "Proveedor requerido", "Seleccione un proveedor.")
            return
        if not self.items:
            MessageBox.warning(self, "Orden vacía", "Agregue al menos un producto.")
            return

        self.btn_crear.setEnabled(False)
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            self.oc_creada = CompraOCService.crear_oc(
                self.session,
                id_proveedor=self.proveedor_combo.currentData(),
                items=[
                    {
                        "id_producto": it["id_producto"],
                        "cantidad_solicitada": it["cantidad"],
                        "precio_unitario": it["precio"],
                        "precios_venta": it.get("precios_venta"),
                    }
                    for it in self.items
                ],
                fecha_estimada_entrega=self.fecha_entrega_input.date().toPython(),
                observaciones=self.observaciones_input.text().strip() or None,
                id_usuario=self.id_usuario,
            )
        except ValueError as exc:
            self.session.rollback()
            MessageBox.warning(self, "No se pudo crear la orden", str(exc))
            return
        except PermisoDenegadoError:
            self.session.rollback()
            MessageBox.warning(self, "Sin permiso", "No tienes permiso para crear órdenes de compra.")
            return
        except Exception:
            self.session.rollback()
            logger.exception("Fallo al crear orden de compra")
            MessageBox.critical(self, "Error", "No se pudo crear la orden de compra.")
            return
        finally:
            QApplication.restoreOverrideCursor()
            self.btn_crear.setEnabled(True)

        self.accept()


# =============================================================================
# Dialogo: Enmienda a una OC
# =============================================================================


class EnmiendaOCDialog(QDialog):
    """Propone un cambio a una OC (crear_enmienda_oc) y, si quien esta logueado tiene
    'compras'/'autorizar_enmienda_oc' (solo ADMIN, ver migrations/0033), ofrece
    autorizarla en el momento -- mismo criterio que _ofrecer_devolver_nota_credito en
    facturacion_panel.py (seguimiento inmediato en vez de obligar a navegar aparte)."""

    def __init__(self, session: Session, id_usuario: int | None, oc: CompraOC, parent=None):
        super().__init__(parent)
        self.session = session
        self.id_usuario = id_usuario
        self.oc = oc
        self.enmienda_creada = None
        # Cantidad y precio se enmiendan POR LINEA (migrations/0088).
        self.detalles_oc = CompraOCService.obtener_oc(session, oc.id_oc, id_usuario=id_usuario)["detalles"]

        self.setWindowTitle(f"Enmendar ODC {oc.numero_oc}")
        ajustar_tamano(self, 480, 560)
        self.setStyleSheet(DIALOG_STYLE)
        self.setWindowFlags(self.windowFlags() & ~Qt.WindowType.WindowContextHelpButtonHint)
        self._build_ui()
        hacer_desplazable(self)

    def _make_card_info_tipos(self) -> QWidget:
        """Documentacion fija de que efecto tiene autorizar cada tipo de enmienda -- ver
        trg_compra_oc_enmienda_autorizar (migrations/0032 y 0034). Se muestra siempre,
        no solo para el tipo seleccionado, para que quede claro antes de elegir uno."""
        card = QWidget()
        card.setObjectName("SectionCard")
        aplicar_sombra(card)
        layout = QVBoxLayout(card)
        layout.setContentsMargins(16, 12, 16, 12)
        layout.setSpacing(6)

        titulo = QLabel("EFECTO DE CADA TIPO AL AUTORIZAR")
        titulo.setProperty("class", "SectionTitle")
        layout.addWidget(titulo)

        filas = [
            (
                "Cantidad:",
                "cambia la cantidad de la línea elegida y recalcula el total y el estado de la ODC.",
                COLOR_SUCCESS,
            ),
            (
                "Precio:",
                "cambia el precio de la línea elegida; solo afecta lo que todavía no se ha facturado.",
                COLOR_SUCCESS,
            ),
            ("Fecha:", "cambia la fecha estimada de entrega de la ODC.", COLOR_SUCCESS),
        ]
        for etiqueta, texto, color in filas:
            fila = QHBoxLayout()
            fila.setSpacing(6)
            lbl_etiqueta = QLabel(etiqueta)
            lbl_etiqueta.setStyleSheet(f"font-size: 12px; font-weight: bold; color: {color};")
            lbl_etiqueta.setFixedWidth(55)
            lbl_texto = QLabel(texto)
            lbl_texto.setWordWrap(True)
            lbl_texto.setStyleSheet(f"font-size: 12px; color: {COLOR_TEXT_DARK};")
            fila.addWidget(lbl_etiqueta)
            fila.addWidget(lbl_texto, stretch=1)
            layout.addLayout(fila)

        lbl_razon = QLabel(
            "Todos se aplican automáticamente cuando la enmienda queda autorizada. La cantidad "
            "no puede quedar por debajo de lo ya recibido de esa línea."
        )
        lbl_razon.setWordWrap(True)
        lbl_razon.setStyleSheet(f"font-size: 11px; font-style: italic; color: {COLOR_TEXT_MUTED}; padding-top: 2px;")
        layout.addWidget(lbl_razon)

        return card

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(20, 16, 20, 16)
        root.setSpacing(12)

        lbl_titulo = QLabel(f"Enmendar ODC {self.oc.numero_oc}")
        lbl_titulo.setStyleSheet(f"font-size: 16px; font-weight: bold; color: {COLOR_TEXT_DARK};")
        root.addWidget(lbl_titulo)

        root.addWidget(self._make_card_info_tipos())

        card = QWidget()
        card.setObjectName("SectionCard")
        aplicar_sombra(card)
        layout = QVBoxLayout(card)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(8)

        lbl_tipo = QLabel(f"Tipo de Cambio {ASTERISCO_REQUERIDO}")
        lbl_tipo.setProperty("class", "FormLabel")
        self.tipo_combo = QComboBox()
        self.tipo_combo.addItem("Cantidad", "CANTIDAD")
        self.tipo_combo.addItem("Precio", "PRECIO")
        self.tipo_combo.addItem("Fecha de entrega", "FECHA")
        self.tipo_combo.setFixedHeight(32)
        self.tipo_combo.currentIndexChanged.connect(self._toggle_campos)
        layout.addWidget(lbl_tipo)
        layout.addWidget(self.tipo_combo)

        self.lbl_linea = QLabel(f"Línea de la ODC {ASTERISCO_REQUERIDO}")
        self.lbl_linea.setProperty("class", "FormLabel")
        self.linea_combo = QComboBox()
        for detalle in self.detalles_oc:
            nombre = detalle.producto.nombre_producto if detalle.producto else "—"
            self.linea_combo.addItem(
                f"{nombre} — pedido {float(detalle.cantidad_solicitada):,.2f} · "
                f"recibido {float(detalle.cantidad_recibida):,.2f} · ${float(detalle.precio_unitario):,.2f}",
                detalle,
            )
        self.linea_combo.setFixedHeight(32)
        self.linea_combo.currentIndexChanged.connect(self._on_linea_cambiada)
        layout.addWidget(self.lbl_linea)
        layout.addWidget(self.linea_combo)

        self.lbl_cantidad = QLabel("Nueva Cantidad Solicitada (de la línea)")
        self.lbl_cantidad.setProperty("class", "FormLabel")
        # compra_oc_detalle.cantidad_solicitada es Numeric(18,4) -- decimals=4 (ver app/db/models.py).
        self.cantidad_nueva_input = NumericLineEdit(NumericFieldType.QUANTITY, decimals=4, min_value=Decimal("0.01"))
        self.cantidad_nueva_input.setFixedHeight(32)
        layout.addWidget(self.lbl_cantidad)
        layout.addWidget(self.cantidad_nueva_input)

        self.lbl_precio = QLabel("Nuevo Precio Unitario (de la línea)")
        self.lbl_precio.setProperty("class", "FormLabel")
        # CompraOCEnmienda.precio_nuevo tambien es Numeric(18,4).
        self.precio_nuevo_input = NumericLineEdit(
            NumericFieldType.AMOUNT, decimals=4, min_value=Decimal("0.01"), prefix="$ "
        )
        self.precio_nuevo_input.setFixedHeight(32)
        layout.addWidget(self.lbl_precio)
        layout.addWidget(self.precio_nuevo_input)

        self.lbl_fecha = QLabel("Nueva Fecha de Entrega")
        self.lbl_fecha.setProperty("class", "FormLabel")
        self.fecha_nueva_input = QDateEdit()
        preparar_campo_fecha(self.fecha_nueva_input)
        self.fecha_nueva_input.setDisplayFormat("dd/MM/yyyy")
        self.fecha_nueva_input.setMinimumDate(QDate.currentDate())
        self.fecha_nueva_input.setDate(QDate.currentDate().addDays(7))
        self.fecha_nueva_input.setFixedHeight(32)
        layout.addWidget(self.lbl_fecha)
        layout.addWidget(self.fecha_nueva_input)

        lbl_motivo = QLabel(f"Motivo {ASTERISCO_REQUERIDO}")
        lbl_motivo.setProperty("class", "FormLabel")
        self.motivo_input = QLineEdit()
        self.motivo_input.setPlaceholderText("Ej: acuerdo con el proveedor por retraso de despacho")
        self.motivo_input.setFixedHeight(32)
        layout.addWidget(lbl_motivo)
        layout.addWidget(self.motivo_input)

        root.addWidget(card, stretch=1)

        footer = QHBoxLayout()
        footer.addStretch()
        btn_cancelar = QPushButton("Cancelar")
        btn_cancelar.setObjectName("BtnSecondary")
        btn_cancelar.setFixedHeight(34)
        btn_cancelar.setAutoDefault(False)
        btn_cancelar.clicked.connect(self.reject)
        self.btn_proponer = QPushButton("Proponer Enmienda")
        self.btn_proponer.setObjectName("BtnPrimary")
        self.btn_proponer.setFixedHeight(34)
        self.btn_proponer.setAutoDefault(False)
        self.btn_proponer.clicked.connect(self._validar_y_aceptar)
        footer.addWidget(btn_cancelar)
        footer.addWidget(self.btn_proponer)
        root.addLayout(footer)

        self._toggle_campos()
        self._on_linea_cambiada()

    def _linea_elegida(self):
        return self.linea_combo.currentData()

    def _on_linea_cambiada(self) -> None:
        detalle = self._linea_elegida()
        if detalle is None:
            return
        # No se puede bajar de lo ya recibido de la linea (ver CompraOCService.crear_enmienda).
        self.cantidad_nueva_input.min_value = max(Decimal("0.01"), _as_decimal(detalle.cantidad_recibida))
        self.cantidad_nueva_input.set_value(detalle.cantidad_solicitada)

    def _toggle_campos(self) -> None:
        tipo = self.tipo_combo.currentData()
        con_linea = tipo in ("CANTIDAD", "PRECIO")
        self.lbl_linea.setVisible(con_linea)
        self.linea_combo.setVisible(con_linea)
        self.lbl_cantidad.setVisible(bool(tipo == "CANTIDAD"))
        self.cantidad_nueva_input.setVisible(bool(tipo == "CANTIDAD"))
        self.lbl_precio.setVisible(bool(tipo == "PRECIO"))
        self.precio_nuevo_input.setVisible(bool(tipo == "PRECIO"))
        self.lbl_fecha.setVisible(bool(tipo == "FECHA"))
        self.fecha_nueva_input.setVisible(bool(tipo == "FECHA"))

    def _validar_y_aceptar(self) -> None:
        motivo = self.motivo_input.text().strip()
        if not motivo:
            MessageBox.warning(self, "Motivo requerido", "Indique el motivo de la enmienda.")
            return
        tipo = self.tipo_combo.currentData()
        detalle = self._linea_elegida() if tipo in ("CANTIDAD", "PRECIO") else None
        if tipo in ("CANTIDAD", "PRECIO") and detalle is None:
            MessageBox.warning(self, "Línea requerida", "Esta orden de compra no tiene líneas para enmendar.")
            return

        self.btn_proponer.setEnabled(False)
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            self.enmienda_creada = CompraOCService.crear_enmienda(
                self.session,
                id_oc=self.oc.id_oc,
                id_oc_detalle=(detalle.id_detalle if detalle is not None else None),
                tipo_cambio=tipo,
                motivo=motivo,
                cantidad_nueva=(self.cantidad_nueva_input.get_value() if tipo == "CANTIDAD" else None),
                precio_nuevo=(self.precio_nuevo_input.get_value() if tipo == "PRECIO" else None),
                fecha_entrega_nueva=(self.fecha_nueva_input.date().toPython() if tipo == "FECHA" else None),
                id_usuario=self.id_usuario,
            )
        except ValueError as exc:
            self.session.rollback()
            MessageBox.warning(self, "No se pudo crear la enmienda", str(exc))
            return
        except PermisoDenegadoError:
            self.session.rollback()
            MessageBox.warning(self, "Sin permiso", "No tienes permiso para proponer enmiendas.")
            return
        except Exception:
            self.session.rollback()
            logger.exception("Fallo al crear enmienda de OC")
            MessageBox.critical(self, "Error", "No se pudo crear la enmienda.")
            return
        finally:
            QApplication.restoreOverrideCursor()
            self.btn_proponer.setEnabled(True)

        # Seguimiento inmediato: solo tiene sentido ofrecerlo si quien esta logueado
        # puede autorizar (hoy, solo ADMIN -- ver migrations/0033). Si no puede, el
        # PermisoDenegadoError de autorizar_enmienda() se evita consultando antes.
        puede_autorizar = UsuarioService.verificar_permiso(
            self.session, self.id_usuario, "compras", "autorizar_enmienda_oc"
        )
        if puede_autorizar:
            if confirmar_operacion(
                self,
                Resumen(
                    "Enmienda propuesta",
                    "Autorizar ahora",
                    subtitulo=f"Orden de compra {self.oc.numero_oc}",
                    icono="fa5s.clipboard-check",
                    mensaje="¿Autorizar esta enmienda ahora mismo?",
                    cancelar="Después",
                ),
            ):
                try:
                    CompraOCService.autorizar_enmienda(
                        self.session,
                        id_enmienda=self.enmienda_creada.id_enmienda,
                        aprobar=True,
                        id_usuario=self.id_usuario,
                    )
                except Exception:
                    self.session.rollback()
                    logger.exception("Fallo al autorizar enmienda recien creada")
                    MessageBox.warning(
                        self,
                        "No se pudo autorizar",
                        "La enmienda quedó pendiente, autorícela luego.",
                    )

        self.accept()


# =============================================================================
# Dialogo: Nueva Recepcion (NR) contra una OC
# =============================================================================


class NotaRecepcionFormDialog(QDialog):
    """Tabla FIJA de las lineas pendientes de la OC (no un carrito de busqueda libre --
    solo se puede recibir lo que la OC realmente solicito). Cada fila tiene dos spinbox:
    cantidad a recibir (tope: lo pendiente) y cantidad rechazada (tope: lo que se va a
    recibir en esta misma linea)."""

    def __init__(self, session: Session, id_usuario: int | None, oc: CompraOC, parent=None):
        super().__init__(parent)
        self.session = session
        self.id_usuario = id_usuario
        self.oc = oc
        self.nota_creada = None
        datos = CompraOCService.obtener_oc(session, oc.id_oc, id_usuario=id_usuario)
        self.detalles_pendientes = [d for d in datos["detalles"] if d.cantidad_pendiente > 0]

        self.setWindowTitle(f"Nueva Recepción — ODC {oc.numero_oc}")
        ajustar_tamano(self, 720, 560)
        self.setStyleSheet(DIALOG_STYLE)
        self.setWindowFlags(self.windowFlags() & ~Qt.WindowType.WindowContextHelpButtonHint)
        self._build_ui()
        hacer_desplazable(self)

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(20, 16, 20, 16)
        root.setSpacing(12)

        lbl_titulo = QLabel(f"Nueva Recepción — ODC {self.oc.numero_oc}")
        lbl_titulo.setStyleSheet(f"font-size: 16px; font-weight: bold; color: {COLOR_TEXT_DARK};")
        root.addWidget(lbl_titulo)

        if not self.detalles_pendientes:
            root.addWidget(QLabel("Esta orden de compra no tiene lineas pendientes de recibir."))
        else:
            self.tabla = _tabla_lecturas(["Producto", "Pendiente", "Cant. a Recibir", "Cant. Rechazada"])
            alinear_encabezados(
                self.tabla,
                {
                    0: Qt.AlignmentFlag.AlignLeft,
                    1: Qt.AlignmentFlag.AlignRight,
                    2: Qt.AlignmentFlag.AlignLeft,
                    3: Qt.AlignmentFlag.AlignLeft,
                },
            )
            self.tabla.setRowCount(len(self.detalles_pendientes))
            self._spins_recibida: list[NumericLineEdit] = []
            self._spins_rechazada: list[NumericLineEdit] = []
            for fila, detalle in enumerate(self.detalles_pendientes):
                nombre = detalle.producto.nombre_producto if detalle.producto else "—"
                self.tabla.setItem(fila, 0, QTableWidgetItem(nombre))
                cantidad_pendiente = _as_decimal(detalle.cantidad_pendiente)
                item_pendiente = QTableWidgetItem(f"{float(cantidad_pendiente):,.2f}")
                item_pendiente.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                self.tabla.setItem(fila, 1, item_pendiente)

                # cantidad_recibida/cantidad_rechazada de nota_recepcion_detalle son
                # Numeric(18,4) -- decimals=4 (ver app/db/models.py).
                spin_recibida = NumericLineEdit(
                    NumericFieldType.QUANTITY,
                    decimals=4,
                    max_value=detalle.cantidad_pendiente,
                )
                spin_recibida.set_value(0)
                spin_recibida.valueChanged.connect(lambda v, i=fila: self._on_recibida_cambiada(i, v))
                self.tabla.setCellWidget(fila, 2, spin_recibida)
                self._spins_recibida.append(spin_recibida)

                # Tope inicial 0 (nada recibido todavia) -- _on_recibida_cambiada lo va
                # subiendo a medida que se carga la cantidad a recibir de la misma fila.
                spin_rechazada = NumericLineEdit(NumericFieldType.QUANTITY, decimals=4, max_value=Decimal("0"))
                self.tabla.setCellWidget(fila, 3, spin_rechazada)
                self._spins_rechazada.append(spin_rechazada)

            root.addWidget(self.tabla, stretch=1)

        lbl_obs = QLabel("Observaciones")
        lbl_obs.setProperty("class", "FormLabel")
        self.observaciones_input = QLineEdit()
        self.observaciones_input.setPlaceholderText("Opcional")
        self.observaciones_input.setFixedHeight(30)
        root.addWidget(lbl_obs)
        root.addWidget(self.observaciones_input)

        footer = QHBoxLayout()
        footer.addStretch()
        btn_cancelar = QPushButton("Cancelar")
        btn_cancelar.setObjectName("BtnSecondary")
        btn_cancelar.setFixedHeight(34)
        btn_cancelar.setAutoDefault(False)
        btn_cancelar.clicked.connect(self.reject)
        self.btn_registrar = QPushButton("Registrar Recepción")
        self.btn_registrar.setObjectName("BtnPrimary")
        self.btn_registrar.setFixedHeight(34)
        self.btn_registrar.setAutoDefault(False)
        self.btn_registrar.setEnabled(bool(self.detalles_pendientes))
        self.btn_registrar.clicked.connect(self._validar_y_aceptar)
        footer.addWidget(btn_cancelar)
        footer.addWidget(self.btn_registrar)
        root.addLayout(footer)

    def _confirmar_recepcion(self, items: list[dict]) -> bool:
        productos = {d.id_detalle: d.producto for d in self.detalles_pendientes}
        filas = []
        for item in items:
            producto = productos[item["id_oc_detalle"]]
            filas.append(
                (
                    producto.nombre_producto if producto else "Producto",
                    formatear_cantidad(item["cantidad_recibida"]),
                    formatear_cantidad(item["cantidad_rechazada"] or 0),
                )
            )
        return confirmar_operacion(
            self,
            Resumen(
                "Confirmar recepción",
                "Registrar recepción",
                subtitulo=f"Orden de compra {self.oc.numero_oc}",
                icono="fa5s.boxes",
                tabla=Tabla(("Producto", "Recibido", "Rechazado"), filas),
                datos=[("Observaciones", self.observaciones_input.text().strip())],
                aviso="La recepción actualiza el inventario y no se puede anular desde el sistema.",
            ),
        )

    def _on_recibida_cambiada(self, fila: int, valor: Decimal | None) -> None:
        # NumericLineEdit no tiene un equivalente a QDoubleSpinBox.setRange() que reclame
        # automaticamente el valor actual si queda fuera del nuevo tope -- se hace a mano
        # aca, igual que hacia Qt por debajo.
        nuevo_max = valor if valor is not None else Decimal("0")
        spin_rechazada = self._spins_rechazada[fila]
        spin_rechazada.max_value = nuevo_max
        if spin_rechazada.get_value() > nuevo_max:
            spin_rechazada.set_value(nuevo_max)

    def _validar_y_aceptar(self) -> None:
        items = []
        for fila, detalle in enumerate(self.detalles_pendientes):
            cantidad_recibida = self._spins_recibida[fila].get_value()
            if cantidad_recibida <= 0:
                continue
            items.append(
                {
                    "id_oc_detalle": detalle.id_detalle,
                    "cantidad_recibida": cantidad_recibida,
                    "cantidad_rechazada": self._spins_rechazada[fila].get_value(),
                }
            )
        if not items:
            MessageBox.warning(
                self,
                "Nada que recibir",
                "Ingrese al menos una cantidad recibida mayor a cero.",
            )
            return

        if not self._confirmar_recepcion(items):
            return

        self.btn_registrar.setEnabled(False)
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            self.nota_creada = NotaRecepcionService.crear_nota_recepcion(
                self.session,
                id_oc=self.oc.id_oc,
                items=items,
                observaciones=self.observaciones_input.text().strip() or None,
                id_usuario=self.id_usuario,
            )
        except ValueError as exc:
            self.session.rollback()
            MessageBox.warning(self, "No se pudo registrar la recepción", str(exc))
            return
        except PermisoDenegadoError:
            self.session.rollback()
            MessageBox.warning(self, "Sin permiso", "No tienes permiso para recibir mercancía.")
            return
        except Exception:
            self.session.rollback()
            logger.exception("Fallo al crear nota de recepcion")
            MessageBox.critical(self, "Error", "No se pudo registrar la recepción.")
            return
        finally:
            QApplication.restoreOverrideCursor()
            self.btn_registrar.setEnabled(True)

        self.accept()


# =============================================================================
# Dialogo: Nota de Devolucion (rechazo) contra una NR
# =============================================================================


class NotaDevolucionFormDialog(QDialog):
    """Tabla fija de las lineas de la NR con saldo rechazado disponible para devolver
    (cantidad_rechazada de la linea, menos lo ya devuelto en notas anteriores de esa
    misma NR -- ver NotaRecepcionService.crear_nota_devolucion)."""

    def __init__(self, session: Session, id_usuario: int | None, nr, parent=None):
        super().__init__(parent)
        self.session = session
        self.id_usuario = id_usuario
        self.nr = nr
        self.devolucion_creada = None
        datos = NotaRecepcionService.obtener_nota_recepcion(session, nr.id_nr, id_usuario=id_usuario)
        self.lineas_disponibles = []
        for detalle in datos["detalles"]:
            ya_devuelto = (
                session.query(NotaDevolucionDetalle)
                .join(NotaDevolucionDetalle.devolucion)
                .filter(
                    NotaDevolucionDetalle.devolucion.has(id_nr=nr.id_nr),
                    NotaDevolucionDetalle.id_producto == detalle.id_producto,
                )
                .all()
            )
            devuelto = sum((d.cantidad_devuelta for d in ya_devuelto), Decimal("0"))
            disponible = detalle.cantidad_rechazada - devuelto
            if disponible > 0:
                self.lineas_disponibles.append((detalle, disponible))

        self.setWindowTitle(f"Nota de Devolución — NR {nr.numero_nr}")
        ajustar_tamano(self, 680, 520)
        self.setStyleSheet(DIALOG_STYLE)
        self.setWindowFlags(self.windowFlags() & ~Qt.WindowType.WindowContextHelpButtonHint)
        self._build_ui()
        hacer_desplazable(self)

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(20, 16, 20, 16)
        root.setSpacing(12)

        lbl_titulo = QLabel(f"Nota de Devolución — NR {self.nr.numero_nr}")
        lbl_titulo.setStyleSheet(f"font-size: 16px; font-weight: bold; color: {COLOR_TEXT_DARK};")
        root.addWidget(lbl_titulo)

        if not self.lineas_disponibles:
            root.addWidget(QLabel("Esta recepción no tiene unidades rechazadas pendientes de devolver."))
        else:
            self.tabla = _tabla_lecturas(["Producto", "Disponible para Devolver", "Cantidad a Devolver"])
            alinear_encabezados(
                self.tabla,
                {
                    0: Qt.AlignmentFlag.AlignLeft,
                    1: Qt.AlignmentFlag.AlignRight,
                    2: Qt.AlignmentFlag.AlignLeft,
                },
            )
            self.tabla.setRowCount(len(self.lineas_disponibles))
            self._spins: list[NumericLineEdit] = []
            for fila, (detalle, disponible) in enumerate(self.lineas_disponibles):
                nombre = detalle.producto.nombre_producto if detalle.producto else "—"
                self.tabla.setItem(fila, 0, QTableWidgetItem(nombre))
                disponible_decimal = _as_decimal(disponible)
                item_disponible = QTableWidgetItem(f"{float(disponible_decimal):,.2f}")
                item_disponible.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                self.tabla.setItem(fila, 1, item_disponible)
                # NotaDevolucionDetalle.cantidad_devuelta es Numeric(18,4).
                spin = NumericLineEdit(NumericFieldType.QUANTITY, decimals=4, max_value=disponible)
                self.tabla.setCellWidget(fila, 2, spin)
                self._spins.append(spin)
            root.addWidget(self.tabla, stretch=1)

        lbl_motivo = QLabel(f"Motivo {ASTERISCO_REQUERIDO}")
        lbl_motivo.setProperty("class", "FormLabel")
        self.motivo_combo = QComboBox()
        for motivo in MOTIVOS_DEVOLUCION:
            self.motivo_combo.addItem(motivo)
        self.motivo_combo.setFixedHeight(32)
        root.addWidget(lbl_motivo)
        root.addWidget(self.motivo_combo)

        footer = QHBoxLayout()
        footer.addStretch()
        btn_cancelar = QPushButton("Cancelar")
        btn_cancelar.setObjectName("BtnSecondary")
        btn_cancelar.setFixedHeight(34)
        btn_cancelar.setAutoDefault(False)
        btn_cancelar.clicked.connect(self.reject)
        self.btn_registrar = QPushButton("Registrar Devolución")
        self.btn_registrar.setObjectName("BtnPrimary")
        self.btn_registrar.setFixedHeight(34)
        self.btn_registrar.setAutoDefault(False)
        self.btn_registrar.setEnabled(bool(self.lineas_disponibles))
        self.btn_registrar.clicked.connect(self._validar_y_aceptar)
        footer.addWidget(btn_cancelar)
        footer.addWidget(self.btn_registrar)
        root.addLayout(footer)

    def _validar_y_aceptar(self) -> None:
        items = []
        for fila, (detalle, _disponible) in enumerate(self.lineas_disponibles):
            cantidad = self._spins[fila].get_value()
            if cantidad <= 0:
                continue
            items.append({"id_producto": detalle.id_producto, "cantidad_devuelta": cantidad})
        if not items:
            MessageBox.warning(
                self,
                "Nada que devolver",
                "Ingrese al menos una cantidad a devolver mayor a cero.",
            )
            return

        filas = [
            (
                detalle.producto.nombre_producto if detalle.producto else "Producto",
                formatear_cantidad(spin.get_value()),
            )
            for spin, (detalle, _disponible) in zip(self._spins, self.lineas_disponibles, strict=True)
            if spin.get_value() > 0
        ]
        if not confirmar_operacion(
            self,
            Resumen(
                "Confirmar devolución a proveedor",
                "Registrar devolución",
                subtitulo=f"Recepción {self.nr.numero_nr}",
                icono="fa5s.undo",
                tabla=Tabla(("Producto", "A devolver"), filas),
                datos=[("Motivo", self.motivo_combo.currentText())],
                aviso="Una vez registrada, la devolución no se puede anular desde el sistema.",
            ),
        ):
            return

        self.btn_registrar.setEnabled(False)
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            self.devolucion_creada = NotaRecepcionService.crear_nota_devolucion(
                self.session,
                id_nr=self.nr.id_nr,
                items=items,
                motivo=self.motivo_combo.currentText(),
                id_usuario=self.id_usuario,
            )
        except ValueError as exc:
            self.session.rollback()
            MessageBox.warning(self, "No se pudo registrar la devolución", str(exc))
            return
        except PermisoDenegadoError:
            self.session.rollback()
            MessageBox.warning(self, "Sin permiso", "No tienes permiso para registrar devoluciones.")
            return
        except Exception:
            self.session.rollback()
            logger.exception("Fallo al crear nota de devolucion")
            MessageBox.critical(self, "Error", "No se pudo registrar la devolución.")
            return
        finally:
            QApplication.restoreOverrideCursor()
            self.btn_registrar.setEnabled(True)

        self.accept()


# =============================================================================
# Dialogo: Facturar (crear Compra) contra una OC
# =============================================================================


class CompraDesdeOCFormDialog(QDialog):
    """Tabla fija de las lineas de la OC con saldo recibido y sin facturar (ver
    CompraService.crear_compra_desde_oc) + condicion de pago. Contado reusa
    PagoLineaDialog igual que CompraService.registrar_compra (compras.py): un unico pago
    que debe cubrir el total exacto, sin vuelto."""

    def __init__(self, session: Session, id_usuario: int | None, oc: CompraOC, parent=None):
        super().__init__(parent)
        self.session = session
        self.id_usuario = id_usuario
        self.oc = oc
        self.pago: dict | None = None
        self.origen_del_pago = ""  # nombre de la caja o cuenta elegida, para el resumen de la confirmacion
        self.compra_creada = None
        datos = CompraOCService.obtener_oc(session, oc.id_oc, id_usuario=id_usuario)
        # Mismo calculo que valida el servicio (recibido - rechazado - facturado): antes
        # la tabla ofrecia tambien lo rechazado y el servicio lo aceptaba.
        disponibles = cantidades_por_facturar(session, datos["detalles"])
        self.lineas_disponibles = [
            (d, disponibles[d.id_detalle]) for d in datos["detalles"] if disponibles[d.id_detalle] > 0
        ]

        self.setWindowTitle(f"Nueva Factura — ODC {oc.numero_oc}")
        ajustar_tamano(self, 720, 640)
        self.setStyleSheet(DIALOG_STYLE)
        self.setWindowFlags(self.windowFlags() & ~Qt.WindowType.WindowContextHelpButtonHint)
        self._build_ui()
        hacer_desplazable(self)

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(20, 16, 20, 16)
        root.setSpacing(12)

        lbl_titulo = QLabel(f"Nueva Factura — ODC {self.oc.numero_oc}")
        lbl_titulo.setStyleSheet(f"font-size: 16px; font-weight: bold; color: {COLOR_TEXT_DARK};")
        root.addWidget(lbl_titulo)

        if not self.lineas_disponibles:
            root.addWidget(QLabel("Esta orden de compra no tiene mercancía recibida pendiente de facturar."))
        else:
            self.tabla = _tabla_lecturas(["Producto", "Disponible", "Costo Unit.", "Cant. a Facturar"])
            alinear_encabezados(
                self.tabla,
                {
                    0: Qt.AlignmentFlag.AlignLeft,
                    1: Qt.AlignmentFlag.AlignRight,
                    2: Qt.AlignmentFlag.AlignRight,
                    3: Qt.AlignmentFlag.AlignLeft,
                },
            )
            self.tabla.setRowCount(len(self.lineas_disponibles))
            self._spins: list[NumericLineEdit] = []
            for fila, (detalle, disponible) in enumerate(self.lineas_disponibles):
                nombre = detalle.producto.nombre_producto if detalle.producto else "—"
                self.tabla.setItem(fila, 0, QTableWidgetItem(nombre))
                disponible_decimal = _as_decimal(disponible)
                item_disponible = QTableWidgetItem(f"{float(disponible_decimal):,.2f}")
                item_disponible.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                self.tabla.setItem(fila, 1, item_disponible)
                precio_unitario = _as_decimal(detalle.precio_unitario)
                item_costo = QTableWidgetItem(f"${float(precio_unitario):,.2f}")
                item_costo.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                self.tabla.setItem(fila, 2, item_costo)
                # Termina en CompraDetalle.cantidad_producto, que es Numeric(12,2) (no el
                # Numeric(18,4) de compra_oc_detalle) -- decimals=2, el default de QUANTITY.
                spin = NumericLineEdit(NumericFieldType.QUANTITY, max_value=disponible)
                spin.set_value(disponible)
                spin.valueChanged.connect(self._refrescar_total)
                self.tabla.setCellWidget(fila, 3, spin)
                self._spins.append(spin)
            root.addWidget(self.tabla, stretch=1)

        fila_condicion = QHBoxLayout()
        col_condicion = QVBoxLayout()
        lbl_condicion = QLabel("Condición de Pago")
        lbl_condicion.setProperty("class", "FormLabel")
        self.condicion_combo = QComboBox()
        self.condicion_combo.addItem("Contado", "contado")
        self.condicion_combo.addItem("Crédito", "credito")
        self.condicion_combo.setFixedHeight(32)
        self.condicion_combo.currentIndexChanged.connect(self._toggle_credito)
        col_condicion.addWidget(lbl_condicion)
        col_condicion.addWidget(self.condicion_combo)
        fila_condicion.addLayout(col_condicion, stretch=1)

        col_total = QVBoxLayout()
        col_total.addWidget(QLabel(""))
        self.lbl_total = QLabel("Total: $0.00")
        self.lbl_total.setStyleSheet(f"font-size: 16px; font-weight: bold; color: {COLOR_TEXT_DARK};")
        col_total.addWidget(self.lbl_total)
        fila_condicion.addLayout(col_total, stretch=1)
        root.addLayout(fila_condicion)

        self.card_pago = QWidget()
        self.card_pago.setObjectName("SectionCard")
        aplicar_sombra(self.card_pago)
        pago_layout = QHBoxLayout(self.card_pago)
        pago_layout.setContentsMargins(16, 12, 16, 12)
        self.lbl_pago_resumen = QLabel("Sin pago configurado.")
        self.lbl_pago_resumen.setStyleSheet(f"font-size: 13px; color: {COLOR_TEXT_MUTED};")
        pago_layout.addWidget(self.lbl_pago_resumen, stretch=1)
        btn_configurar_pago = QPushButton("Configurar pago")
        btn_configurar_pago.setObjectName("BtnAgregar")
        btn_configurar_pago.setAutoDefault(False)
        btn_configurar_pago.clicked.connect(self._configurar_pago)
        pago_layout.addWidget(btn_configurar_pago)
        root.addWidget(self.card_pago)

        footer = QHBoxLayout()
        footer.addStretch()
        btn_cancelar = QPushButton("Cancelar")
        btn_cancelar.setObjectName("BtnSecondary")
        btn_cancelar.setFixedHeight(34)
        btn_cancelar.setAutoDefault(False)
        btn_cancelar.clicked.connect(self.reject)
        self.btn_registrar = QPushButton("Registrar Factura")
        self.btn_registrar.setObjectName("BtnPrimary")
        self.btn_registrar.setFixedHeight(34)
        self.btn_registrar.setAutoDefault(False)
        self.btn_registrar.setEnabled(bool(self.lineas_disponibles))
        self.btn_registrar.clicked.connect(self._validar_y_aceptar)
        footer.addWidget(btn_cancelar)
        footer.addWidget(self.btn_registrar)
        root.addLayout(footer)

        self._refrescar_total()
        self._toggle_credito()

    def _total_actual(self) -> float:
        if not self.lineas_disponibles:
            return 0.0
        return sum(
            float(spin.get_value()) * float(detalle.precio_unitario)
            for spin, (detalle, _) in zip(self._spins, self.lineas_disponibles, strict=True)
        )

    def _confirmar_factura(self, es_contado: bool) -> bool:
        filas = [
            (
                detalle.producto.nombre_producto if detalle.producto else "Producto",
                formatear_cantidad(spin.get_value()),
                monto_usd(detalle.precio_unitario),
                monto_usd(float(spin.get_value()) * float(detalle.precio_unitario)),
            )
            for spin, (detalle, _) in zip(self._spins, self.lineas_disponibles, strict=True)
            if spin.get_value() > 0
        ]
        proveedor = getattr(self.oc, "proveedor", None)
        resumen = Resumen(
            "Confirmar factura de contado" if es_contado else "Confirmar factura a crédito",
            "Registrar y pagar" if es_contado else "Registrar factura",
            subtitulo=" · ".join(
                filter(None, [proveedor.nombre_razon_social if proveedor else None, self.oc.numero_oc])
            ),
            icono="fa5s.file-invoice-dollar",
            tabla=Tabla(("Producto", "Cant.", "Costo", "Subtotal"), filas),
            monto=("Total a pagar ahora" if es_contado else "Total a crédito", monto_usd(self._total_actual())),
            aviso="Se creará la deuda con el proveedor.",
        )
        if es_contado:
            metodo = _ETIQUETAS_METODO.get(self.pago["metodo_pago"], self.pago["metodo_pago"])
            monto = _as_decimal(self.pago["monto_moneda_origen"])
            resumen.datos = [
                ("Pago", f"{metodo} · {self.pago['moneda']} {float(monto):,.2f}"),
                ("Sale de", self.origen_del_pago),
                ("Referencia", self.pago.get("referencia")),
            ]
            resumen.aviso = (
                "Se paga al proveedor ahora. Si después anula la factura, lo pagado queda como nota de crédito a favor."
            )
        return confirmar_operacion(self, resumen)

    def _refrescar_total(self) -> None:
        total_actual = self._total_actual()
        self.lbl_total.setText(f"Total: ${float(total_actual):,.2f}")

    def _toggle_credito(self) -> None:
        es_credito = self.condicion_combo.currentData() == "credito"
        self.card_pago.setVisible(not es_credito)
        if es_credito:
            self.pago = None
            self.lbl_pago_resumen.setText("Sin pago configurado.")

    def _configurar_pago(self) -> None:
        dialogo = PagoLineaDialog(
            self.session,
            self.id_usuario,
            monto_sugerido=self._total_actual(),
            parent=self,
        )
        if dialogo.exec() == QDialog.DialogCode.Accepted:
            self.pago = dialogo.get_data()
            self.origen_del_pago = dialogo.origen_combo.currentText()
            metodo = _ETIQUETAS_METODO.get(self.pago["metodo_pago"], self.pago["metodo_pago"])
            monto_origen = _as_decimal(self.pago["monto_moneda_origen"])
            self.lbl_pago_resumen.setText(f"{metodo} · {self.pago['moneda']} {float(monto_origen):,.2f}")
            self.lbl_pago_resumen.setStyleSheet(f"font-size: 13px; font-weight: 600; color: {COLOR_SUCCESS};")

    def _validar_y_aceptar(self) -> None:
        items = []
        for spin, (detalle, _disponible) in zip(self._spins, self.lineas_disponibles, strict=True):
            if spin.get_value() <= 0:
                continue
            items.append({"id_oc_detalle": detalle.id_detalle, "cantidad": spin.get_value()})
        if not items:
            MessageBox.warning(
                self,
                "Nada que facturar",
                "Ingrese al menos una cantidad a facturar mayor a cero.",
            )
            return
        es_contado = self.condicion_combo.currentData() == "contado"
        if es_contado and self.pago is None:
            MessageBox.warning(
                self,
                "Pago requerido",
                "Configure el pago de contado antes de registrar la factura.",
            )
            return

        if not self._confirmar_factura(es_contado):
            return

        self.btn_registrar.setEnabled(False)
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            self.compra_creada = CompraService.crear_compra_desde_oc(
                self.session,
                id_oc=self.oc.id_oc,
                id_usuario=self.id_usuario,
                items=items,
                condicion_pago=self.condicion_combo.currentData(),
                pago=self.pago if es_contado else None,
            )
        except ValueError as exc:
            self.session.rollback()
            MessageBox.warning(self, "No se pudo registrar la factura", str(exc))
            return
        except PermisoDenegadoError:
            self.session.rollback()
            MessageBox.warning(self, "Sin permiso", "No tienes permiso para registrar compras.")
            return
        except Exception:
            self.session.rollback()
            logger.exception("Fallo al crear compra desde OC")
            MessageBox.critical(self, "Error", "No se pudo registrar la factura.")
            return
        finally:
            QApplication.restoreOverrideCursor()
            self.btn_registrar.setEnabled(True)

        self.accept()


# =============================================================================
# Vista principal: 3 pestanas (CxP se movio a app/ui/cuentas_por_pagar_panel.py,
# modulo aparte -- ver CuentasPorPagarPanel/PagoProveedorDialog en ese archivo)
# =============================================================================


def _resumen_anular_compra(session_factory, id_compra: int, motivo: str) -> Resumen:
    subtitulo, total = "", None
    session = session_factory()
    try:
        compra = session.get(Compra, id_compra)
        if compra is not None:
            proveedor = compra.proveedor.nombre_razon_social if compra.proveedor else None
            subtitulo = " · ".join(filter(None, [compra.numero_compra, proveedor]))
            total = monto_usd(compra.total_compra)
    except Exception:  # sin estos datos igual se puede confirmar: la anulacion valida por su cuenta
        logger.warning("No se pudo leer la compra %s para el resumen de anulacion", id_compra, exc_info=True)
    finally:
        session.close()
    return Resumen(
        "Anular factura de compra",
        "Anular compra",
        subtitulo=subtitulo,
        icono="fa5s.ban",
        datos=[("Total de la factura", total), ("Motivo", motivo)],
        efectos=[
            ("fa5s.boxes", "La mercancía sigue recibida en el inventario."),
            ("fa5s.clipboard-list", "Podrá volver a facturarse desde la orden de compra."),
            (
                "fa5s.file-invoice-dollar",
                "Lo pagado al proveedor queda como nota de crédito a favor (Cuentas por Pagar > Notas de crédito).",
            ),
        ],
        aviso="La anulación no se puede deshacer.",
        peligro=True,
    )


def _tarea_listar_ocs(session, **filtros):
    """Corren en un hilo aparte (ver carga_asincrona.py): solo consultan, sin tocar widgets."""
    return CompraOCService.listar_ocs(session, **filtros)


def _tarea_listar_nrs(session, **filtros):
    return NotaRecepcionService.listar_notas_recepcion(session, **filtros)


def _tarea_listar_compras(session, **filtros):
    return CompraService.listar_compras(session, **filtros)


def filas_exportacion_ocs(ocs: list) -> list[list]:
    """Las filas del archivo: las mismas celdas que la tabla de ordenes de compra (columnas 1 a 7)."""
    filas = []
    for oc in ocs:
        textos = [
            oc.numero_oc,
            oc.proveedor.nombre_razon_social if oc.proveedor else "",
            oc.fecha_oc.strftime("%d/%m/%Y") if oc.fecha_oc else "",
            f"{float(_as_decimal(oc.cantidad_solicitada)):,.2f}",
            f"{float(_as_decimal(oc.cantidad_recibida)):,.2f}",
            f"${float(_as_decimal(oc.total_oc)):,.2f}",
            oc.estado.capitalize(),
        ]
        filas.append([valor_para_exportar(texto) for texto in textos])
    return filas


def filas_exportacion_nrs(nrs: list) -> list[list]:
    """Las filas del archivo: las mismas celdas que la tabla de recepciones (columnas 1 a 6)."""
    filas = []
    for nr in nrs:
        oc = nr.oc
        usuario = nr.usuario_recepcion
        textos = [
            nr.numero_nr,
            oc.numero_oc if oc else "",
            oc.proveedor.nombre_razon_social if oc and oc.proveedor else "",
            nr.fecha_recepcion.strftime("%d/%m/%Y") if nr.fecha_recepcion else "",
            usuario.nombre if usuario else "",
            nr.estado.capitalize(),
        ]
        filas.append([valor_para_exportar(texto) for texto in textos])
    return filas


def filas_exportacion_compras(compras: list) -> list[list]:
    """Las filas del archivo: las mismas celdas que la tabla de facturas de compra (columnas 1 a 7)."""
    filas = []
    for c in compras:
        textos = [
            c.numero_compra,
            c.oc.numero_oc if c.oc else "",
            c.proveedor.nombre_razon_social if c.proveedor else "",
            c.fecha_emision.strftime("%d/%m/%Y") if c.fecha_emision else "",
            "Contado" if c.condicion_pago == "contado" else "Crédito",
            f"${float(_as_decimal(c.total_compra)):,.2f}",
            (c.estado_compra or "EMITIDA").capitalize(),
        ]
        filas.append([valor_para_exportar(texto) for texto in textos])
    return filas


EXPORTACIONES_COMPRAS = {
    "oc": {
        "titulo": "Órdenes de Compra",
        "dialogo": "Exportar Órdenes de Compra",
        "archivo": "ordenes_compra",
        "filas": "órdenes de compra",
        "encabezados": ["N° ODC", "Proveedor", "Fecha", "Total Productos", "Cant. Rec.", "Total", "Estado"],
        "anchos": [1.5, 2.5, 1.2, 1.5, 1.2, 1.5, 1.0],
        "listar": lambda session, **kw: CompraOCService.listar_ocs(session, **kw),
        "armar": filas_exportacion_ocs,
    },
    "nr": {
        "titulo": "Recepciones",
        "dialogo": "Exportar Recepciones",
        "archivo": "recepciones",
        "filas": "recepciones",
        "encabezados": ["N° NR", "ODC", "Proveedor", "Fecha", "Usuario", "Estado"],
        "anchos": [1.5, 1.5, 2.5, 1.2, 1.5, 1.0],
        "listar": lambda session, **kw: NotaRecepcionService.listar_notas_recepcion(session, **kw),
        "armar": filas_exportacion_nrs,
    },
    "compra": {
        "titulo": "Facturas de Compra",
        "dialogo": "Exportar Facturas",
        "archivo": "facturas_compra",
        "filas": "facturas de compra",
        "encabezados": ["N° Compra", "ODC", "Proveedor", "Fecha", "Condición", "Total", "Estado"],
        "anchos": [1.5, 1.5, 2.5, 1.2, 1.2, 1.5, 1.0],
        "listar": lambda session, **kw: CompraService.listar_compras(session, **kw),
        "armar": filas_exportacion_compras,
    },
}


def _tarea_exportar_compras(
    session, ruta: str, tipo: str, formato: str, id_usuario: int, filtros_servicio: dict, filtros_pdf: dict
) -> tuple[str, int]:
    """Corre en un hilo aparte (ver exportacion_completa.py): vuelve a pedir TODAS las filas de la pestana con los
    filtros de la pantalla -- la tabla solo tiene la pagina visible -- y escribe el archivo."""
    definicion = EXPORTACIONES_COMPRAS[tipo]
    resultado = definicion["listar"](
        session, id_usuario=id_usuario, pagina=1, por_pagina=POR_PAGINA_EXPORTACION, **filtros_servicio
    )
    filas = definicion["armar"](resultado["items"])
    config_empresa = EmpresaService.obtener_datos_documento(session)
    if formato == "excel":
        exportar_excel(
            ruta, definicion["encabezados"], filas, titulo=definicion["titulo"], config_empresa=config_empresa
        )
    else:
        exportar_pdf(
            ruta,
            definicion["titulo"],
            definicion["encabezados"],
            filas,
            filtros=filtros_pdf,
            col_widths=definicion["anchos"],
            config_empresa=config_empresa,
        )
    return ruta, len(filas)


class ComprasView(CargaAsincronaMixin, ExportacionCompletaMixin, MixinPermisos, QWidget):
    """Modulo unico de Compras: cubre el flujo OC -> NR -> Compra -> Pago completo en 4
    pestanas. Cada pestana mantiene su propia paginacion, igual que un panel independiente
    -- son 4 listados distintos, no una sola tabla con filtros."""

    recurso_permisos = "compras"

    def __init__(self, session_factory, usuario: Usuario, parent=None):
        super().__init__(parent)
        self.session_factory = session_factory
        self.usuario = usuario
        # Un ControlPaginacion por pestaña (control central, app/ui/paginacion.py). `paginas[clave]` y
        # `total_paginas[clave]` siguen funcionando como antes, pero leen/escriben en el control.
        self.paginacion = {clave: ControlPaginacion() for clave in ("oc", "nr", "compra")}
        self.paginas = PaginasPorClave(self.paginacion)
        self.total_paginas = PaginasPorClave(self.paginacion, total=True)
        # Guard anti-reentrancia para ver_detalle_oc() -- ver bancos_panel.py para el
        # motivo (hallazgo 3.3, auditoria 2026-09-05).
        self._abriendo_dialogo = False
        self.setObjectName("ContentArea")
        self._setup_ui()
        QTimer.singleShot(100, self._cargar_tab_actual)
        # OC/recepciones/facturas registradas en otras estaciones (ver
        # app/ui/auto_refresco.py) -- recarga solo la pestana visible.
        self._auto_refresco = AutoRefresco(
            self,
            self._refresco_periodico,
            lambda: [self.tabla_oc, self.tabla_nr, self.tabla_compra][self.tabs.currentIndex()],
            asincrono=True,
        )

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        self._cargar_tab_actual()

    # ── Construccion de la UI ────────────────────────────────────────────

    def _setup_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(24, 20, 24, 20)
        root.setSpacing(16)

        lbl = QLabel("Compras")
        lbl.setStyleSheet(f"font-size: 22px; font-weight: bold; color: {COLOR_TEXT_DARK};")
        root.addWidget(lbl)

        self.tabs = QTabWidget()
        self.tabs.setStyleSheet(TABS_QSS)
        self.tabs.addTab(self._make_tab_oc(), "Órdenes de Compra")
        self.tabs.addTab(self._make_tab_nr(), "Recepciones")
        self.tabs.addTab(self._make_tab_compras(), "Facturas")
        self.tabs.currentChanged.connect(lambda _i: self._cargar_tab_actual())
        root.addWidget(self.tabs, stretch=1)

        aplicar_fondo_panel(self)

    def _make_toolbar(self, estados: list[tuple], on_filtro_cambiado, on_nuevo=None, texto_nuevo="") -> tuple:
        w = QWidget()
        estilizar_tarjeta(w, padding=4, radio=8)
        h = QHBoxLayout(w)
        h.setContentsMargins(12, 8, 12, 8)
        h.setSpacing(10)

        buscar_input = QLineEdit()
        buscar_input.setPlaceholderText("Buscar…")
        buscar_input.setObjectName("SearchInput")
        buscar_input.setStyleSheet(SEARCH_QSS)
        buscar_input.setFixedWidth(280)
        buscar_input.returnPressed.connect(on_filtro_cambiado)

        estado_combo = QComboBox()
        for etiqueta, valor in estados:
            estado_combo.addItem(etiqueta, valor)
        estado_combo.currentIndexChanged.connect(on_filtro_cambiado)
        btn_filtrar = BotonFiltros([("Estado", estado_combo)])

        h.addWidget(buscar_input)
        h.addSpacerItem(QSpacerItem(1, 1, QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum))
        btn_nuevo = None
        if on_nuevo is not None:
            btn_nuevo = QPushButton(texto_nuevo)
            btn_nuevo.setIcon(qta.icon("fa5s.plus", color="white"))
            btn_nuevo.setStyleSheet(BUTTON_PRIMARY_QSS)
            btn_nuevo.clicked.connect(on_nuevo)
            h.addWidget(btn_nuevo)
        h.addWidget(btn_filtrar)
        return w, buscar_input, estado_combo

    def _make_tabla(self, columnas: list[str]) -> QTableWidget:
        tabla = QTableWidget(0, len(columnas))
        tabla.setHorizontalHeaderLabels(columnas)
        tabla.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        tabla.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        tabla.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        tabla.setAlternatingRowColors(True)
        tabla.setShowGrid(False)
        tabla.verticalHeader().setVisible(False)
        tabla.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        dar_ancho_a_texto(tabla)
        tabla.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        tabla.setStyleSheet(TABLE_QSS)
        aplicar_sombra(tabla)
        tabla.setColumnHidden(0, True)
        tabla.verticalHeader().setDefaultSectionSize(42)
        return tabla

    def _make_footer(self, clave: str, cargar, botones_secundarios: list[QPushButton]) -> QWidget:
        w = QWidget()
        w.setStyleSheet("background: transparent;")
        h = QHBoxLayout(w)
        h.setContentsMargins(0, 0, 0, 0)
        control = self.paginacion[clave]
        control.pagina_cambiada.connect(lambda _pagina: cargar())
        h.addWidget(control)
        h.addStretch()
        for btn in botones_secundarios:
            h.addWidget(btn)
        return w

    def _fila_seleccionada_id(self, tabla: QTableWidget) -> int | None:
        filas = tabla.selectionModel().selectedRows()
        if not filas:
            MessageBox.information(self, "Selección requerida", "Selecciona una fila de la lista.")
            return None
        item = tabla.item(filas[0].row(), 0)
        return int(item.text()) if item is not None else None

    def _cargar_tab_actual(self, sincrono: bool = False, al_terminar: Callable[[], None] | None = None) -> None:
        indice = self.tabs.currentIndex()
        [self.cargar_ocs, self.cargar_nrs, self.cargar_compras][indice](sincrono=sincrono, al_terminar=al_terminar)

    def _refresco_periodico(self, al_terminar: Callable[[], None]) -> None:
        # En un hilo aparte: AutoRefresco vuelve a seleccionar la fila (por id) cuando la tabla ya esta repoblada.
        self._cargar_tab_actual(al_terminar=al_terminar)

    # ── Pestana: Ordenes de Compra ───────────────────────────────────────

    def _make_tab_oc(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(4, 12, 4, 4)
        layout.setSpacing(12)

        estados = [
            ("Todos los estados", None),
            ("Pendiente", "PENDIENTE"),
            ("Parcial", "PARCIAL"),
            ("Completa", "COMPLETA"),
            ("Anulada", "ANULADA"),
        ]
        toolbar, self.oc_buscar_input, self.oc_estado_combo = self._make_toolbar(
            estados, self._buscar_ocs_desde_inicio, self.nueva_oc if self._puede("crear_oc") else None, "Nueva ODC"
        )

        # Agregar botón de exportación a la toolbar
        self.btn_exportar_oc = BotonExportar(on_excel=self._exportar_ocs_excel, on_pdf=self._exportar_ocs_pdf)
        toolbar.layout().addWidget(self.btn_exportar_oc)

        layout.addWidget(toolbar)

        self.tabla_oc = self._make_tabla(
            [
                "ID",
                "N° ODC",
                "Proveedor",
                "Fecha",
                "Total Productos",
                "Cant. Rec.",
                "Total",
                "Estado",
            ]
        )
        alinear_encabezados(
            self.tabla_oc,
            {
                1: Qt.AlignmentFlag.AlignLeft,
                2: Qt.AlignmentFlag.AlignLeft,
                3: Qt.AlignmentFlag.AlignLeft,
                4: Qt.AlignmentFlag.AlignRight,
                5: Qt.AlignmentFlag.AlignRight,
                6: Qt.AlignmentFlag.AlignRight,
                7: Qt.AlignmentFlag.AlignCenter,
            },
        )
        self.tabla_oc.doubleClicked.connect(self.ver_detalle_oc)
        layout.addWidget(self.tabla_oc, stretch=1)

        btn_ver_detalle = QPushButton("Ver Detalle")
        btn_ver_detalle.setIcon(qta.icon("fa5s.eye", color=COLOR_TEXT_DARK))
        btn_ver_detalle.setStyleSheet(BUTTON_SECONDARY_QSS)
        btn_ver_detalle.clicked.connect(self.ver_detalle_oc_seleccionada)
        btn_enmendar = QPushButton("Enmendar")
        btn_enmendar.setIcon(qta.icon("fa5s.edit", color=COLOR_TEXT_DARK))
        btn_enmendar.setStyleSheet(BUTTON_SECONDARY_QSS)
        btn_enmendar.clicked.connect(self.enmendar_oc_seleccionada)
        footer = self._make_footer(
            "oc",
            self.cargar_ocs,
            [btn_ver_detalle, *([btn_enmendar] if self._puede("crear_enmienda_oc") else [])],
        )
        layout.addWidget(footer)
        return page

    def _buscar_ocs_desde_inicio(self) -> None:
        self.paginas["oc"] = 1
        self.cargar_ocs()

    def cargar_ocs(self, sincrono: bool = False, al_terminar: Callable[[], None] | None = None) -> None:
        self.cargar_async(
            "oc",
            _tarea_listar_ocs,
            self._mostrar_ocs,
            texto_error="No se pudo cargar el listado de órdenes de compra.",
            texto_sin_permiso="No tienes permiso para consultar órdenes de compra.",
            sincrono=sincrono,
            al_terminar=al_terminar,
            texto_busqueda=self.oc_buscar_input.text().strip() or None,
            estado=self.oc_estado_combo.currentData(),
            pagina=self.paginas["oc"],
            por_pagina=POR_PAGINA,
            id_usuario=self.usuario.id_usuario,
        )

    def _mostrar_ocs(self, resultado: dict) -> None:
        ocs = resultado["items"]
        self.tabla_oc.setRowCount(len(ocs))
        for fila, oc in enumerate(ocs):
            self.tabla_oc.setItem(fila, 0, QTableWidgetItem(str(oc.id_oc)))
            self.tabla_oc.setItem(fila, 1, QTableWidgetItem(oc.numero_oc))
            self.tabla_oc.setItem(
                fila,
                2,
                QTableWidgetItem(oc.proveedor.nombre_razon_social if oc.proveedor else ""),
            )
            self.tabla_oc.setItem(
                fila,
                3,
                QTableWidgetItem(oc.fecha_oc.strftime("%d/%m/%Y") if oc.fecha_oc else ""),
            )
            cantidad_solicitada = _as_decimal(oc.cantidad_solicitada)
            item_solicitada = QTableWidgetItem(f"{float(cantidad_solicitada):,.2f}")
            item_solicitada.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            self.tabla_oc.setItem(fila, 4, item_solicitada)

            cantidad_recibida = _as_decimal(oc.cantidad_recibida)
            item_recibida = QTableWidgetItem(f"{float(cantidad_recibida):,.2f}")
            item_recibida.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            self.tabla_oc.setItem(fila, 5, item_recibida)

            total_oc = _as_decimal(oc.total_oc)
            item_total = QTableWidgetItem(f"${float(total_oc):,.2f}")
            item_total.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            self.tabla_oc.setItem(fila, 6, item_total)
            color = COLORES_ESTADO_OC.get(oc.estado, COLOR_TEXT_MUTED)
            self.tabla_oc.setCellWidget(fila, 7, EstadoBadge(oc.estado.capitalize(), color))
        self.paginacion["oc"].actualizar_desde(resultado, mostrar_total=True)

    def nueva_oc(self) -> None:
        if not self._exigir_permiso("crear_oc", "No tienes permiso para crear órdenes de compra."):
            return
        session = self.session_factory()
        try:
            dialogo = OrdenCompraFormDialog(session, self.usuario.id_usuario, parent=self)
            if dialogo.exec() and dialogo.oc_creada is not None:
                self.cargar_ocs()
                MessageBox.information(
                    self,
                    "Orden creada",
                    f"ODC {dialogo.oc_creada.numero_oc} creada con éxito.",
                )
        except PermisoDenegadoError:
            MessageBox.warning(self, "Sin permiso", "No tienes permiso para crear órdenes de compra.")
        finally:
            session.close()

    def enmendar_oc_seleccionada(self) -> None:
        if not self._exigir_permiso("crear_enmienda_oc", "No tienes permiso para enmendar órdenes de compra."):
            return
        id_oc = self._fila_seleccionada_id(self.tabla_oc)
        if id_oc is None:
            return
        session = self.session_factory()
        try:
            oc = session.get(CompraOC, id_oc)
            if oc is None:
                return
            dialogo = EnmiendaOCDialog(session, self.usuario.id_usuario, oc, parent=self)
            if dialogo.exec():
                self.cargar_ocs()
        finally:
            session.close()

    def ver_detalle_oc_seleccionada(self) -> None:
        id_oc = self._fila_seleccionada_id(self.tabla_oc)
        if id_oc is None:
            return
        self._abrir_detalle_oc(id_oc)

    def ver_detalle_oc(self) -> None:
        id_oc = self._fila_seleccionada_id(self.tabla_oc)
        if id_oc is not None:
            self._abrir_detalle_oc(id_oc)

    def _abrir_detalle_oc(self, id_oc: int) -> None:
        if self._abriendo_dialogo:
            return
        self._abriendo_dialogo = True
        session = self.session_factory()
        try:
            datos = CompraOCService.obtener_oc(session, id_oc, id_usuario=self.usuario.id_usuario)
            dialogo = OrdenCompraDetalleDialog(datos, parent=self)
            dialogo.exec()
        except ValueError as exc:
            MessageBox.warning(self, "Orden no encontrada", str(exc))
        except PermisoDenegadoError:
            MessageBox.warning(
                self,
                "Sin permiso",
                "No tienes permiso para consultar esta orden de compra.",
            )
        except Exception as exc:
            logger.exception("Fallo al abrir el detalle de la OC %s", id_oc)
            MessageBox.critical(
                self,
                "Error",
                f"No se pudo abrir el detalle de la orden de compra: {exc}",
            )
        finally:
            self._abriendo_dialogo = False
            session.close()

    # ── Pestana: Recepciones ─────────────────────────────────────────────

    def _make_tab_nr(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(4, 12, 4, 4)
        layout.setSpacing(12)

        toolbar, self.nr_buscar_input, self.nr_estado_combo = self._make_toolbar(
            [
                ("Todos los estados", None),
                ("Recibida", "RECIBIDA"),
                ("Parcial", "PARCIAL"),
                ("Facturada", "FACTURADA"),
                ("Anulada", "ANULADA"),
            ],
            self._buscar_nrs_desde_inicio,
            self.nueva_recepcion,
            "Nueva Recepción",
        )

        # Agregar botón de exportación a la toolbar
        self.btn_exportar_nr = BotonExportar(on_excel=self._exportar_nrs_excel, on_pdf=self._exportar_nrs_pdf)
        toolbar.layout().addWidget(self.btn_exportar_nr)

        layout.addWidget(toolbar)

        self.tabla_nr = self._make_tabla(["ID", "N° NR", "ODC", "Proveedor", "Fecha", "Usuario", "Estado"])
        alinear_encabezados(
            self.tabla_nr,
            {
                1: Qt.AlignmentFlag.AlignLeft,
                2: Qt.AlignmentFlag.AlignLeft,
                3: Qt.AlignmentFlag.AlignLeft,
                4: Qt.AlignmentFlag.AlignLeft,
                5: Qt.AlignmentFlag.AlignLeft,
                6: Qt.AlignmentFlag.AlignCenter,
            },
        )
        layout.addWidget(self.tabla_nr, stretch=1)

        btn_detalle_nr = QPushButton("Ver Detalle")
        btn_detalle_nr.setIcon(qta.icon("fa5s.eye", color=COLOR_TEXT_DARK))
        btn_detalle_nr.setStyleSheet(BUTTON_SECONDARY_QSS)
        btn_detalle_nr.clicked.connect(self.ver_detalle_nr)

        btn_rechazar = QPushButton("Rechazar (Devolución)")
        btn_rechazar.setIcon(qta.icon("fa5s.undo", color=COLOR_TEXT_DARK))
        btn_rechazar.setStyleSheet(BUTTON_SECONDARY_QSS)
        btn_rechazar.clicked.connect(self.rechazar_nr_seleccionada)
        footer = self._make_footer(
            "nr",
            self.cargar_nrs,
            [btn_detalle_nr, *([btn_rechazar] if self._puede("crear_nota_devolucion") else [])],
        )
        layout.addWidget(footer)
        return page

    def _buscar_nrs_desde_inicio(self) -> None:
        self.paginas["nr"] = 1
        self.cargar_nrs()

    def cargar_nrs(self, sincrono: bool = False, al_terminar: Callable[[], None] | None = None) -> None:
        # Estado y texto (numero de NR, OC o proveedor) se filtran en la consulta, antes de paginar -- ver
        # NotaRecepcionService.listar_notas_recepcion.
        self.cargar_async(
            "nr",
            _tarea_listar_nrs,
            self._mostrar_nrs,
            texto_error="No se pudo cargar el listado de recepciones.",
            texto_sin_permiso="No tienes permiso para consultar recepciones.",
            sincrono=sincrono,
            al_terminar=al_terminar,
            pagina=self.paginas["nr"],
            por_pagina=POR_PAGINA,
            id_usuario=self.usuario.id_usuario,
            texto_busqueda=self.nr_buscar_input.text().strip() or None,
            estado=self.nr_estado_combo.currentData(),
        )

    def _mostrar_nrs(self, resultado: dict) -> None:
        nrs = resultado["items"]

        self.tabla_nr.setRowCount(len(nrs))
        for fila, nr in enumerate(nrs):
            oc = nr.oc
            self.tabla_nr.setItem(fila, 0, QTableWidgetItem(str(nr.id_nr)))
            self.tabla_nr.setItem(fila, 1, QTableWidgetItem(nr.numero_nr))
            self.tabla_nr.setItem(fila, 2, QTableWidgetItem(oc.numero_oc if oc else ""))
            self.tabla_nr.setItem(
                fila,
                3,
                QTableWidgetItem(oc.proveedor.nombre_razon_social if oc and oc.proveedor else ""),
            )
            self.tabla_nr.setItem(
                fila,
                4,
                QTableWidgetItem(nr.fecha_recepcion.strftime("%d/%m/%Y") if nr.fecha_recepcion else ""),
            )
            # Usuario que realizó la recepción
            usuario = nr.usuario_recepcion if nr.usuario_recepcion else None
            self.tabla_nr.setItem(fila, 5, QTableWidgetItem(usuario.nombre if usuario else ""))
            color = COLORES_ESTADO_NR.get(nr.estado, COLOR_TEXT_MUTED)
            self.tabla_nr.setCellWidget(fila, 6, EstadoBadge(nr.estado.capitalize(), color))
        self.paginacion["nr"].actualizar_desde(resultado, mostrar_total=True)

    def nueva_recepcion(self) -> None:
        if not self._exigir_permiso("recibir_mercancia", "No tienes permiso para registrar recepciones de mercancía."):
            return
        session = self.session_factory()
        try:
            resultado = CompraOCService.listar_ocs(
                session,
                estados=("PENDIENTE", "PARCIAL"),
                por_pagina=POR_PAGINA_SELECTOR_OC,
                id_usuario=self.usuario.id_usuario,
            )
            candidatas = resultado["items"]
            if not candidatas:
                MessageBox.information(
                    self,
                    "Sin órdenes pendientes",
                    "No hay órdenes de compra con mercancía pendiente de recibir.",
                )
                return
            etiquetas = [
                f"{oc.numero_oc} — {oc.proveedor.nombre_razon_social if oc.proveedor else ''}" for oc in candidatas
            ]
            etiqueta, ok = QInputDialog.getItem(
                self,
                "Nueva Recepción",
                "Seleccione la orden de compra:",
                etiquetas,
                editable=False,
            )
            if not ok:
                return
            oc = candidatas[etiquetas.index(etiqueta)]

            dialogo = NotaRecepcionFormDialog(session, self.usuario.id_usuario, oc, parent=self)
            if dialogo.exec() and dialogo.nota_creada is not None:
                self.cargar_nrs()
                self.cargar_ocs()
                MessageBox.information(
                    self,
                    "Recepción registrada",
                    f"NR {dialogo.nota_creada.numero_nr} registrada con éxito.",
                )
        except PermisoDenegadoError:
            MessageBox.warning(self, "Sin permiso", "No tienes permiso para recibir mercancía.")
        finally:
            session.close()

    def rechazar_nr_seleccionada(self) -> None:
        if not self._exigir_permiso("crear_nota_devolucion", "No tienes permiso para registrar devoluciones."):
            return
        id_nr = self._fila_seleccionada_id(self.tabla_nr)
        if id_nr is None:
            return
        session = self.session_factory()
        try:
            nr = session.get(NotaRecepcion, id_nr)
            if nr is None:
                return
            dialogo = NotaDevolucionFormDialog(session, self.usuario.id_usuario, nr, parent=self)
            if dialogo.exec() and dialogo.devolucion_creada is not None:
                MessageBox.information(
                    self,
                    "Devolución registrada",
                    f"Nota de devolución {dialogo.devolucion_creada.numero_nota_devolucion} registrada con éxito.",
                )
        finally:
            session.close()

    def ver_detalle_nr(self) -> None:
        """Muestra el detalle de la nota de recepción seleccionada."""
        id_nr = self._fila_seleccionada_id(self.tabla_nr)
        if id_nr is None:
            return
        session = self.session_factory()
        try:
            dialogo = NotaRecepcionDetalleDialog(session, id_nr, id_usuario=self.usuario.id_usuario, parent=self)
            dialogo.exec()
        except Exception:
            logger.exception("Fallo al mostrar detalle de recepcion")
            MessageBox.critical(self, "Error", "No se pudo mostrar el detalle de la recepción.")
        finally:
            session.close()

    def ver_detalle_compra(self) -> None:
        """Muestra el detalle de la factura de compra seleccionada."""
        id_compra = self._fila_seleccionada_id(self.tabla_compra)
        if id_compra is None:
            return
        session = self.session_factory()
        try:
            dialogo = CompraDetalleDialog(session, id_compra, id_usuario=self.usuario.id_usuario, parent=self)
            dialogo.exec()
        except Exception:
            logger.exception("Fallo al mostrar detalle de compra")
            MessageBox.critical(self, "Error", "No se pudo mostrar el detalle de la factura.")
        finally:
            session.close()

    # ── Pestana: Facturas ────────────────────────────────────────────────

    def _make_tab_compras(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(4, 12, 4, 4)
        layout.setSpacing(12)

        toolbar, self.compra_buscar_input, self.compra_estado_combo = self._make_toolbar(
            [
                ("Todos los estados", None),
                ("Emitida", "EMITIDA"),
                ("Anulada", "ANULADA"),
            ],
            self._buscar_compras_desde_inicio,
            self.nueva_factura_desde_oc if self._puede("crear") else None,
            "Nueva Factura",
        )

        # Agregar botón de exportación a la toolbar
        self.btn_exportar_compra = BotonExportar(
            on_excel=self._exportar_compras_excel, on_pdf=self._exportar_compras_pdf
        )
        toolbar.layout().addWidget(self.btn_exportar_compra)

        layout.addWidget(toolbar)

        self.tabla_compra = self._make_tabla(
            [
                "ID",
                "N° Compra",
                "ODC",
                "Proveedor",
                "Fecha",
                "Condición",
                "Total",
                "Estado",
            ]
        )
        alinear_encabezados(
            self.tabla_compra,
            {
                1: Qt.AlignmentFlag.AlignLeft,
                2: Qt.AlignmentFlag.AlignLeft,
                3: Qt.AlignmentFlag.AlignLeft,
                4: Qt.AlignmentFlag.AlignLeft,
                5: Qt.AlignmentFlag.AlignLeft,
                6: Qt.AlignmentFlag.AlignRight,
                7: Qt.AlignmentFlag.AlignCenter,
            },
        )
        layout.addWidget(self.tabla_compra, stretch=1)

        btn_detalle_compra = QPushButton("Ver Detalle")
        btn_detalle_compra.setIcon(qta.icon("fa5s.eye", color=COLOR_TEXT_DARK))
        btn_detalle_compra.setStyleSheet(BUTTON_SECONDARY_QSS)
        btn_detalle_compra.clicked.connect(self.ver_detalle_compra)

        btn_anular_compra = QPushButton("Anular factura")
        btn_anular_compra.setIcon(qta.icon("fa5s.ban", color=COLOR_TEXT_DARK))
        btn_anular_compra.setStyleSheet(BUTTON_SECONDARY_QSS)
        btn_anular_compra.clicked.connect(self.anular_compra_seleccionada)

        footer = self._make_footer(
            "compra",
            self.cargar_compras,
            [btn_detalle_compra, *([btn_anular_compra] if self._puede("eliminar") else [])],
        )
        layout.addWidget(footer)
        return page

    def _buscar_compras_desde_inicio(self) -> None:
        self.paginas["compra"] = 1
        self.cargar_compras()

    def cargar_compras(self, sincrono: bool = False, al_terminar: Callable[[], None] | None = None) -> None:
        self.cargar_async(
            "compra",
            _tarea_listar_compras,
            self._mostrar_compras,
            texto_error="No se pudo cargar el listado de facturas.",
            texto_sin_permiso="No tienes permiso para consultar compras.",
            sincrono=sincrono,
            al_terminar=al_terminar,
            estado=self.compra_estado_combo.currentData(),
            solo_desde_oc=True,
            pagina=self.paginas["compra"],
            por_pagina=POR_PAGINA,
            id_usuario=self.usuario.id_usuario,
            # Numero de compra, OC o proveedor, filtrado antes de paginar.
            texto_busqueda=self.compra_buscar_input.text().strip() or None,
        )

    def _mostrar_compras(self, resultado: dict) -> None:
        compras = resultado["items"]

        self.tabla_compra.setRowCount(len(compras))
        for fila, c in enumerate(compras):
            self.tabla_compra.setItem(fila, 0, QTableWidgetItem(str(c.id_compra)))
            self.tabla_compra.setItem(fila, 1, QTableWidgetItem(c.numero_compra))
            oc = c.oc
            self.tabla_compra.setItem(fila, 2, QTableWidgetItem(oc.numero_oc if oc else ""))
            self.tabla_compra.setItem(
                fila,
                3,
                QTableWidgetItem(c.proveedor.nombre_razon_social if c.proveedor else ""),
            )
            self.tabla_compra.setItem(
                fila,
                4,
                QTableWidgetItem(c.fecha_emision.strftime("%d/%m/%Y") if c.fecha_emision else ""),
            )
            self.tabla_compra.setItem(
                fila,
                5,
                QTableWidgetItem("Contado" if c.condicion_pago == "contado" else "Crédito"),
            )
            total_compra = _as_decimal(c.total_compra)
            item_total = QTableWidgetItem(f"${float(total_compra):,.2f}")
            item_total.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            self.tabla_compra.setItem(fila, 6, item_total)
            estado = c.estado_compra or "EMITIDA"
            color = COLORES_ESTADO_COMPRA.get(estado, COLOR_TEXT_MUTED)
            self.tabla_compra.setCellWidget(fila, 7, EstadoBadge(estado.capitalize(), color))
        self.paginacion["compra"].actualizar_desde(resultado, mostrar_total=True)

    def nueva_factura_desde_oc(self) -> None:
        if not self._exigir_permiso("crear", "No tienes permiso para registrar facturas de compra."):
            return
        session = self.session_factory()
        try:
            # Solo OC con algo recibido (PARCIAL/COMPLETA) y, de esas, las que tengan alguna
            # linea con saldo por facturar segun el mismo calculo que valida el servicio
            # (descuenta lo rechazado).
            resultado = CompraOCService.listar_ocs(
                session,
                estados=("PARCIAL", "COMPLETA"),
                por_pagina=POR_PAGINA_SELECTOR_OC,
                id_usuario=self.usuario.id_usuario,
            )
            candidatas = [
                oc
                for oc in resultado["items"]
                if oc.cantidad_recibida > oc.cantidad_facturada
                and any(disponible > 0 for disponible in cantidades_por_facturar(session, oc.detalles).values())
            ]
            if not candidatas:
                MessageBox.information(
                    self,
                    "Nada que facturar",
                    "No hay órdenes de compra con mercancía recibida pendiente de facturar.",
                )
                return
            etiquetas = [
                f"{oc.numero_oc} — {oc.proveedor.nombre_razon_social if oc.proveedor else ''}" for oc in candidatas
            ]
            etiqueta, ok = QInputDialog.getItem(
                self,
                "Nueva Factura",
                "Seleccione la orden de compra:",
                etiquetas,
                editable=False,
            )
            if not ok:
                return
            oc = candidatas[etiquetas.index(etiqueta)]

            dialogo = CompraDesdeOCFormDialog(session, self.usuario.id_usuario, oc, parent=self)
            if dialogo.exec() and dialogo.compra_creada is not None:
                self.cargar_compras()
                self.cargar_ocs()
                MessageBox.information(
                    self,
                    "Factura registrada",
                    f"Compra {dialogo.compra_creada.numero_compra} registrada con éxito.",
                )
        except PermisoDenegadoError:
            MessageBox.warning(self, "Sin permiso", "No tienes permiso para registrar compras.")
        finally:
            session.close()

    def anular_compra_seleccionada(self) -> None:
        """Anula una factura de compra hecha desde una ODC: lo facturado vuelve a quedar
        disponible en la ODC (se puede volver a facturar) y el stock no cambia -- la
        mercancia sigue recibida en el deposito. Lo ya pagado al proveedor (contado, o pagos
        a una factura a credito) queda como nota de credito a favor, que se usa desde
        Cuentas por Pagar."""
        if not self._exigir_permiso("eliminar", "No tienes permiso para anular facturas de compra."):
            return
        id_compra = self._fila_seleccionada_id(self.tabla_compra)
        if id_compra is None:
            return

        motivo, ok = QInputDialog.getText(self, "Anular factura de compra", "Motivo de la anulación:")
        motivo = motivo.strip()
        if not ok or not motivo:
            return
        if not confirmar_operacion(self, _resumen_anular_compra(self.session_factory, id_compra, motivo)):
            return

        session = self.session_factory()
        try:
            compra = CompraService.anular_compra(session, id_compra, id_usuario=self.usuario.id_usuario, motivo=motivo)
            numero_compra = compra.numero_compra
            self.cargar_compras()
            self.cargar_ocs()
            MessageBox.information(self, "Factura anulada", f"Factura {numero_compra} anulada con éxito.")
        except ValueError as exc:
            session.rollback()
            MessageBox.warning(self, "No se pudo anular la factura", str(exc))
        except PermisoDenegadoError:
            session.rollback()
            MessageBox.warning(self, "Sin permiso", "No tienes permiso para anular facturas de compra.")
        except Exception:
            session.rollback()
            logger.exception("Fallo al anular la compra %s", id_compra)
            MessageBox.critical(self, "Error", "No se pudo anular la factura de compra.")
        finally:
            session.close()

    # ── Exportación ───────────────────────────────────────────────────────

    def _exportar_ocs_excel(self) -> None:
        self._exportar_pestana("oc", "excel")

    def _exportar_ocs_pdf(self) -> None:
        self._exportar_pestana("oc", "pdf")

    def _exportar_nrs_excel(self) -> None:
        self._exportar_pestana("nr", "excel")

    def _exportar_nrs_pdf(self) -> None:
        self._exportar_pestana("nr", "pdf")

    def _exportar_compras_excel(self) -> None:
        self._exportar_pestana("compra", "excel")

    def _exportar_compras_pdf(self) -> None:
        self._exportar_pestana("compra", "pdf")

    def _exportar_pestana(self, tipo: str, formato: str) -> None:
        """Exporta TODAS las filas de la pestana con sus filtros actuales (no solo la pagina visible)."""
        definicion = EXPORTACIONES_COMPRAS[tipo]
        tabla = {"oc": self.tabla_oc, "nr": self.tabla_nr, "compra": self.tabla_compra}[tipo]
        if tabla.rowCount() == 0:
            MessageBox.information(self, "Sin datos", "No hay datos para exportar.")
            return
        extension = "xlsx" if formato == "excel" else "pdf"
        filtro_archivo = "Excel (*.xlsx)" if formato == "excel" else "PDF (*.pdf)"
        ruta, _ = QFileDialog.getSaveFileName(
            self, definicion["dialogo"], f"{definicion['archivo']}.{extension}", filtro_archivo
        )
        if not ruta:
            return
        if tipo == "oc":
            filtros_servicio = {
                "texto_busqueda": self.oc_buscar_input.text().strip() or None,
                "estado": self.oc_estado_combo.currentData(),
            }
            filtros_pdf = self._obtener_filtros_oc_para_exportar()
            boton = self.btn_exportar_oc
        elif tipo == "nr":
            filtros_servicio = {
                "texto_busqueda": self.nr_buscar_input.text().strip() or None,
                "estado": self.nr_estado_combo.currentData(),
            }
            filtros_pdf = self._obtener_filtros_nr_para_exportar()
            boton = self.btn_exportar_nr
        else:
            filtros_servicio = {
                "texto_busqueda": self.compra_buscar_input.text().strip() or None,
                "estado": self.compra_estado_combo.currentData(),
                "solo_desde_oc": True,
            }
            filtros_pdf = self._obtener_filtros_compras_para_exportar()
            boton = self.btn_exportar_compra
        self._exportar_listado_completo(
            _tarea_exportar_compras,
            ruta,
            boton,
            nombre_filas=definicion["filas"],
            tipo=tipo,
            formato=formato,
            id_usuario=self.usuario.id_usuario,
            filtros_servicio=filtros_servicio,
            filtros_pdf=filtros_pdf,
        )

    def _obtener_filtros_oc_para_exportar(self) -> dict[str, str]:
        """Genera un diccionario con los filtros aplicados para las OC."""
        filtros = {}
        if self.oc_buscar_input.text().strip():
            filtros["Búsqueda"] = self.oc_buscar_input.text().strip()
        if self.oc_estado_combo.currentData():
            filtros["Estado"] = self.oc_estado_combo.currentText()
        return filtros

    def _obtener_filtros_nr_para_exportar(self) -> dict[str, str]:
        """Genera un diccionario con los filtros aplicados para las NR."""
        filtros = {}
        if self.nr_buscar_input.text().strip():
            filtros["Búsqueda"] = self.nr_buscar_input.text().strip()
        if self.nr_estado_combo.currentData():
            filtros["Estado"] = self.nr_estado_combo.currentText()
        return filtros

    def _obtener_filtros_compras_para_exportar(self) -> dict[str, str]:
        """Genera un diccionario con los filtros aplicados para las compras."""
        filtros = {}
        if self.compra_buscar_input.text().strip():
            filtros["Búsqueda"] = self.compra_buscar_input.text().strip()
        if self.compra_estado_combo.currentData():
            filtros["Estado"] = self.compra_estado_combo.currentText()
        return filtros
