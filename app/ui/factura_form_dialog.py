"""Dialogo de emision de una nueva factura de venta (estilo carrito): cabecera
(cliente, vendedor, condicion de pago) + lineas de productos agregadas una a una.
Mismo patron visual que cliente_form_dialog.py/producto_form_dialog.py (paleta y
tipografia de app/ui/styles.py); a diferencia de esos dos, permite redimensionar
porque la tabla del carrito se beneficia de espacio vertical extra."""

import logging
from decimal import ROUND_HALF_UP, Decimal
from functools import partial

import qtawesome as qta
from PySide6 import Shiboken
from PySide6.QtCore import QDate, QEvent, QObject, QSize, Qt, QTimer
from PySide6.QtGui import QShortcut, QShowEvent
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QComboBox,
    QDateEdit,
    QDialog,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPushButton,
    QSizePolicy,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db.models import Cliente, FacturaVenta, Inventario, Usuario
from app.db.session import SessionLocal
from app.services.clientes import create_cliente, list_clientes
from app.services.db_utils import reintentar_en_deadlock
from app.services.empresa import EmpresaService
from app.services.inventario import PrecioService, ProductoService
from app.services.moneda_cuentas import filtrar_cuentas_por_metodo, moneda_para_metodo, nombre_moneda
from app.services.permisos import PermisoDenegadoError
from app.services.reservas_stock import anotar_reservado
from app.services.tasas import TasaService
from app.services.tesoreria import BancoService, CajaService
from app.services.vendedores import VendedorService
from app.services.ventas import VentaService
from app.ui.animaciones import destello, destello_fila, liberar_boton, ocupar_boton
from app.ui.autorizacion_dialog import AutorizacionDialog
from app.ui.calendario import preparar_campo_fecha
from app.ui.carga_asincrona import CargaAsincronaMixin
from app.ui.cliente_form_dialog import ClienteFormDialog
from app.ui.confirmacion import Resumen, confirmar_operacion
from app.ui.message_box import MessageBox
from app.ui.numeric_inputs import NumericFieldType, NumericLineEdit, formatear_monto
from app.ui.pago_linea_dialog import METODOS_PAGO, MONEDAS, PagoLineaDialog
from app.ui.pantalla import ajustar_tamano, hacer_desplazable
from app.ui.styles import (
    ASTERISCO_REQUERIDO,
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
    COLOR_TEXT_LIGHT,
    COLOR_TEXT_MEDIUM,
    COLOR_TEXT_MUTED,
    COLOR_WHITE,
    FONT_FAMILY,
    ICON_CHEVRON_DOWN_URL,
    TABLE_QSS,
    TABS_QSS,
    ComboBoxSinScroll,
    alinear_encabezados,
    aplicar_sombra,
    dar_ancho_a_texto,
)
from app.ui.workers import QueryWorker
from app.utils.caja_local import cajas_de_esta_estacion
from app.utils.rif import formatear_identificacion

logger = logging.getLogger(__name__)

_ETIQUETAS_METODO = {valor: etiqueta for etiqueta, valor in METODOS_PAGO}


def texto_saldo_a_favor_aplicado(aplicado: list[dict] | None, saldo_por_cobrar) -> str:
    """Lo que se le dice a quien facturó: de qué notas (y desde cuándo) salió el dinero y qué queda por cobrar."""
    if not aplicado:
        return ""
    lineas = ["Se aplicó saldo a favor del cliente:"]
    for uso in aplicado:
        resto = uso["saldo_restante_nota"]
        queda = f"le quedan ${resto:,.2f}" if resto > 0 else "quedó agotada"
        lineas.append(f"• {uso['descripcion']}: ${uso['monto']:,.2f} ({queda})")
    if saldo_por_cobrar is not None:
        lineas.append(f"Queda por cobrar de esta factura: ${saldo_por_cobrar:,.2f}")
    return "\n".join(lineas)


def _tarea_emitir_factura(session: Session, id_usuario: int | None, **datos) -> dict:
    """Corre en el QThread de QueryWorker (ver app/ui/workers.py), con su PROPIA sesion
    (nunca self.session del dialogo -- las sesiones de SQLAlchemy no son thread-safe).
    `datos` viene de FacturaFormDialog.get_data(), que solo devuelve tipos primitivos
    (int/str/Decimal/dict), asi que es seguro pasarlo a traves del limite de hilos.

    ValueError y PermisoDenegadoError son resultados de negocio esperables (stock
    insuficiente, limite de credito, permiso faltante) -- se devuelven como parte del
    resultado normal en vez de dejarlos propagar como excepcion de la tarea, para que el
    dialogo pueda mostrar el mensaje especifico de cada uno (ver
    _on_resultado_emitir_factura). Cualquier OTRA excepcion (conexion perdida, bug) si se
    deja propagar: QueryWorker.run() ya la loguea y la reporta via la señal `error`."""
    try:
        factura = reintentar_en_deadlock(
            lambda: VentaService.emitir_factura(session, id_usuario=id_usuario, **datos), session=session
        )
    except ValueError as exc:
        return {
            "ok": False,
            "titulo": "No se pudo emitir la factura",
            "mensaje": str(exc),
        }
    except PermisoDenegadoError:
        return {
            "ok": False,
            "titulo": "Sin permiso",
            "mensaje": "No tienes permiso para emitir facturas.",
        }
    # id y numero se leen ACA, con la sesion del hilo todavia abierta: QueryWorker.run() la
    # cierra al terminar, y despues cualquier atributo expirado de `factura` lanza
    # DetachedInstanceError (eso tumbaba la impresion automatica, que corre en el hilo de GUI).
    return {
        "ok": True,
        "factura": factura,
        "id_factura": factura.id_factura,
        "numero_factura": factura.numero_factura,
        "aviso_saldo_favor": texto_saldo_a_favor_aplicado(
            getattr(factura, "saldo_a_favor_aplicado", None), getattr(factura, "saldo_por_cobrar_al_emitir", None)
        ),
    }


_ETIQUETAS_MONEDA = {valor: etiqueta for etiqueta, valor in MONEDAS}

# Metodo de vuelto (cambio) de una factura de contado: distinto de METODOS_PAGO (formas de
# pago del cliente) -- efectivo es libre, pago_movil/transferencia exigen referencia
# bancaria + autorizacion de supervisor (recurso 'vueltos_bancarios', ver
# VentaService.emitir_factura y migrations/0027_vuelto_factura.sql).
METODOS_VUELTO = [
    ("Efectivo", "efectivo"),
    ("Pago Móvil", "pago_movil"),
    ("Transferencia", "transferencia"),
]


def _enmascarar(numero: str | None) -> str:
    if not numero:
        return "s/n"
    visibles = numero[-4:]
    return "*" * max(len(numero) - len(visibles), 0) + visibles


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
QLineEdit::placeholder {{
    color: {COLOR_TEXT_LIGHT};
    font-size: 12px;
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
QPushButton#BtnQuitar {{
    background-color: #FEF2F2;
    color: {COLOR_DANGER};
    border: 1px solid #FECACA;
    border-radius: 5px;
    padding: 3px 8px;
    font-size: 11px;
    font-weight: bold;
}}
QPushButton#BtnQuitar:hover {{
    background-color: #FEE2E2;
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
QPushButton#BtnNuevoCliente {{
    background-color: {COLOR_INFO_BG};
    border: 1px solid {COLOR_BLUE_LIGHTER};
    border-radius: 6px;
}}
QPushButton#BtnNuevoCliente:hover {{
    background-color: #DBEAFE;
}}
{TABS_QSS}
"""


LIMITE_CATALOGO = 50  # tope de resultados por busqueda (D-01): evita cargar el catalogo
# completo de clientes/productos a memoria en cada tecla.
DEBOUNCE_BUSQUEDA_MS = 300


def _tarea_buscar_clientes(session, texto: str | None, id_usuario: int | None) -> list:
    """Corre en un hilo aparte (ver carga_asincrona.py): clientes activos que coinciden con el texto."""
    resultado = list_clientes(session, texto, id_usuario=id_usuario, por_pagina=LIMITE_CATALOGO)
    return [c for c in resultado["items"] if (c.estado_cliente or "ACTIVO") == "ACTIVO"]


def _tarea_buscar_productos(session, texto: str | None, id_usuario: int | None) -> list:
    """Corre en un hilo aparte: productos activos con stock que coinciden con el texto, con lo que los pedidos
    tienen apartado de cada uno (`cantidad_reservada`)."""
    productos = ProductoService.buscar(
        session,
        texto=texto,
        solo_con_stock=True,
        solo_activos=True,
        por_pagina=LIMITE_CATALOGO,
        id_usuario=id_usuario,
    )["items"]
    anotar_reservado(session, productos)
    return productos


class FacturaFormDialog(CargaAsincronaMixin, QDialog):
    """Dialogo de nueva factura: cabecera + carrito de productos.

    Cliente y producto se buscan contra la base con cada tecla (debounce de
    DEBOUNCE_BUSQUEDA_MS), acotado a LIMITE_CATALOGO resultados -- ya no se carga el
    catalogo completo a memoria (D-01, ver Cliente/Producto: carga + filtro server-side
    mas abajo).
    """

    def __init__(
        self, session: Session, id_usuario: int | None, parent=None, session_factory=None, pedido: dict | None = None
    ):
        super().__init__(parent)
        self.session = session
        # Un pedido APROBADO (PedidoService.datos_para_facturar) que se factura aqui: el formulario sale con su
        # cliente, vendedor, condicion y lineas, que no se pueden cambiar (la factura es ese pedido); caja solo
        # agrega las formas de pago, descuento, etc. Al emitir, la factura cierra el pedido (id_pedido).
        self.pedido = pedido
        self.id_pedido: int | None = pedido["id_pedido"] if pedido else None
        self._carrito_bloqueado = pedido is not None
        # Con `session_factory` la busqueda mientras se escribe corre en un hilo aparte (con su propia sesion: la
        # del dialogo no se puede compartir con otro hilo); sin ella (otros usos, tests) todo sigue en el hilo de
        # la ventana.
        self.session_factory = session_factory
        self.id_usuario = id_usuario
        self.items: list[dict] = []
        self.pagos: list[dict] = []
        # Poblado por _validar_y_aceptar() al emitir con exito -- VentaService.
        # emitir_factura() se llama desde ADENTRO del dialogo (no despues, en el
        # caller) justo para que un fallo server-side (stock que cambio, limite de
        # credito, etc.) pueda mostrar el error y dejar el dialogo abierto con el
        # carrito/formas de pago intactos, en vez de cerrarse y perder todo lo cargado
        # (hallazgo #3 de la auditoria de facturacion).
        self.factura_emitida: FacturaVenta | None = None
        # Valores simples de la factura emitida: `factura_emitida` queda desligada de su sesion
        # (se cerro con el hilo de emision) y no se puede leer de forma segura desde el caller.
        self.id_factura_emitida: int | None = None
        self.numero_factura_emitida: str | None = None
        self.aviso_saldo_favor = ""
        # Guarda la referencia mientras corre -- si se pierde, Python puede recolectar
        # el QThread a mitad de ejecucion (ver docstring de QueryWorker). El flag bloquea
        # reject()/closeEvent() mientras tanto: sin el, Esc o la X de la ventana podrian
        # cerrar el dialogo (y liberar self.session) con la emision todavia en vuelo.
        self._worker_emitir: QueryWorker | None = None
        self._emitiendo_factura = False
        self._precio_lista_actual: float | None = None
        self._id_autorizador_descuento: int | None = None
        self._motivo_descuento: str | None = None
        self._id_autorizador_dias_credito: int | None = None
        self._motivo_dias_credito: str | None = None
        self._id_autorizador_facturas_vencidas: int | None = None
        self._motivo_facturas_vencidas: str | None = None
        self._id_autorizador_vuelto: int | None = None
        self._referencia_vuelto: str | None = None
        self._cajas_abiertas_vuelto: list = []
        self._cuentas_activas_vuelto: list = []
        self._tasa_vigente: dict | None = None
        self._iva_activo: bool = False
        self._iva_porcentaje: Decimal = Decimal("0")
        self._precios_originales: dict = {}

        self.setWindowTitle("Nueva Factura")
        ajustar_tamano(self, 920, 740, 820, 640)
        self.setStyleSheet(DIALOG_STYLE)
        self.setWindowFlags(
            (self.windowFlags() & ~Qt.WindowType.WindowContextHelpButtonHint) | Qt.WindowType.WindowMaximizeButtonHint
        )
        # Abre maximizada (pedido del usuario): es el dialogo mas denso de la app y el
        # cajero necesita ver carrito/pagos completos. Al restaurar vuelve al tamano de
        # ajustar_tamano de arriba.
        self.setWindowState(self.windowState() | Qt.WindowState.WindowMaximized)

        self._clientes: list = []
        self._productos: list = []

        self._build_ui()
        # 2 fijos al final: resumen de pagos + pie de botones (ver _make_resumen_pagos).
        hacer_desplazable(self, fijos_al_final=2)
        self._cargar_clientes()
        self._cargar_vendedores()
        self._cargar_productos()
        self._cargar_tasa_vigente()
        self._cargar_iva_config()
        self._cargar_origenes_vuelto()
        self._toggle_origen_vuelto()
        # condicion_combo ya tiene sus items al construir el grid, antes de conectar la
        # senal (ver _make_card_cabecera) -- se llama una vez a mano para que el estado
        # inicial (Contado, la primera opcion) muestre la tarjeta de formas de pago.
        self._toggle_credito()
        if self.pedido is not None:
            self._precargar_pedido(self.pedido)
        else:
            self._restaurar_pedido_guardado()

    # Carrito guardado al cerrar el dialogo con items y responder "Si" a "¿Desea
    # mantener el pedido?" -- la proxima vez que se abra Nueva Factura se restauran
    # tal cual (el dialogo se crea nuevo en cada apertura, ver facturacion_panel).
    # Es estado de clase (vive lo que la app), asi que se guarda junto al id del usuario
    # que lo armo: otro cajero que abra la factura en la misma sesion no debe heredar
    # el carrito del anterior.
    _pedido_guardado: tuple[int | None, list] | None = None
    _aviso_pedido_restaurado: str | None = None

    def _restaurar_pedido_guardado(self) -> None:
        guardado = FacturaFormDialog._pedido_guardado
        if not guardado:
            return
        id_usuario_dueno, items = guardado
        if id_usuario_dueno != self.id_usuario:
            # Pedido de otro usuario: se deja intacto para cuando ese usuario vuelva.
            return
        FacturaFormDialog._pedido_guardado = None
        vigentes, descartados = [], []
        for item in items or []:
            (vigentes if self._precio_de_lista_vigente(item) else descartados).append(item)
        if descartados:
            # Se avisa al mostrarse el dialogo (showEvent), no desde el constructor: un aviso modal
            # aqui saldria antes de que la ventana exista.
            nombres = "\n".join(f"• {it['nombre_producto']}" for it in descartados)
            self._aviso_pedido_restaurado = (
                "El precio de estos productos cambió desde que se guardó el pedido, así que no se "
                f"restauraron. Agrégalos de nuevo para tomar el precio vigente:\n\n{nombres}"
            )
        if not vigentes:
            return
        self.items = [dict(it) for it in vigentes]
        self._refrescar_tabla_items()

    def _precio_de_lista_vigente(self, item: dict) -> bool:
        """True si el precio de lista del producto sigue siendo el que tenia cuando la linea entro al
        carrito. El precio de la linea puede ser uno editado a mano (se respeta, igual que antes de
        guardar: la autorizacion de precio bajo lista se pide al emitir), pero si la lista cambio, un
        precio viejo restaurado a ciegas facturaria a un valor que ya no existe. Ante la duda (producto
        sin precio, error al consultarlo) la linea no se restaura: volver a agregarla es barato."""
        try:
            precio = PrecioService.obtener_precio(self.session, item["id_producto"], id_usuario=self.id_usuario)
        except Exception:
            logger.warning("No se pudo validar el precio del producto %s al restaurar el pedido", item["id_producto"])
            return False
        actual = float(precio.precio_venta) if precio else None
        guardado = item.get("precio_lista")
        if actual is None or guardado is None:
            return actual is None and guardado is None
        return abs(actual - float(guardado)) < 0.0001

    def showEvent(self, event: QShowEvent) -> None:
        # El primer pintado de este dialogo (el mas denso de la app: 4 tarjetas con
        # sombra + 2 tablas) a veces queda con artefactos de tearing en Windows/DWM antes
        # de que QGraphicsDropShadowEffect termine de componer su cache -- se autocorrige
        # con cualquier repintado (mover/redimensionar la ventana), asi que se fuerza uno
        # diferido apenas se muestra, sin esperar a que el usuario lo note.
        super().showEvent(event)
        QTimer.singleShot(0, self.update)
        if self._aviso_pedido_restaurado:
            aviso, self._aviso_pedido_restaurado = self._aviso_pedido_restaurado, None
            QTimer.singleShot(0, partial(self._mostrar_aviso_pedido, aviso))

    def _mostrar_aviso_pedido(self, aviso: str) -> None:
        if Shiboken.isValid(self):
            MessageBox.warning(self, "Pedido restaurado", aviso)

    # ── Construcción de la UI ─────────────────────────────────────────────

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(20, 16, 20, 16)
        root.setSpacing(12)

        root.addWidget(self._make_header())

        self.tabs = QTabWidget()
        self.tabs.addTab(self._make_tab_factura(), "Factura")
        self._idx_tab_pagos = self.tabs.addTab(self._make_tab_pagos(), "Formas de Pago")
        self.tabs.currentChanged.connect(self._on_tab_cambiada)
        self._ajustar_alto_a_pestana_activa(self.tabs.currentIndex())
        root.addWidget(self.tabs, stretch=1)

        root.addWidget(self._make_resumen_pagos())
        root.addLayout(self._make_footer())

    def _make_tab_factura(self) -> QWidget:
        """Cliente/vendedor/condicion + carrito de productos -- se ve el total ANTES de
        pasar a la pestana de formas de pago, que solo tiene sentido conociendolo."""
        page = QWidget()
        layout = QVBoxLayout(page)
        # Margen chico pero no-cero: con 0 las tarjetas (con aplicar_sombra) quedaban
        # pegadas al borde de la pestana, sin lugar para pintar su sombra/borde redondeado
        # (mismo bug encontrado en RolesPermisosPanel, reportado por el usuario 2026-08-27).
        layout.setContentsMargins(4, 12, 4, 4)
        layout.setSpacing(12)
        layout.addWidget(self._make_card_cabecera())
        layout.addWidget(self._make_card_carrito(), stretch=1)
        return page

    def _make_tab_pagos(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(4, 12, 4, 4)
        layout.setSpacing(12)
        layout.addWidget(self._make_card_pagos(), stretch=1)
        return page

    def _make_header(self) -> QWidget:
        w = QWidget()
        h = QHBoxLayout(w)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(12)

        icon_lbl = QLabel()
        icon_lbl.setPixmap(qta.icon("fa5s.file-invoice-dollar", color=COLOR_PRIMARY).pixmap(QSize(22, 22)))
        icon_lbl.setStyleSheet(
            f"background-color: {COLOR_INFO_BG}; border: 1.5px solid "
            f"{COLOR_BLUE_LIGHTER}; border-radius: 8px; padding: 6px;"
        )
        icon_lbl.setFixedSize(38, 38)
        icon_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)

        titulos = QVBoxLayout()
        titulos.setSpacing(1)
        titulos.setContentsMargins(0, 0, 0, 0)
        self.lbl_titulo = QLabel("Nueva Factura")
        self.lbl_titulo.setStyleSheet(f"font-size: 17px; font-weight: bold; color: {COLOR_TEXT_DARK};")
        self.lbl_subtitulo = QLabel("Seleccione el cliente, agregue productos y emita la factura.")
        self.lbl_subtitulo.setStyleSheet(f"font-size: 12px; color: {COLOR_TEXT_MUTED};")
        titulos.addWidget(self.lbl_titulo)
        titulos.addWidget(self.lbl_subtitulo)

        h.addWidget(icon_lbl)
        h.addLayout(titulos)
        h.addStretch()

        self.lbl_tasa = QLabel()
        self.lbl_tasa.setStyleSheet(
            f"color: {COLOR_TEXT_MUTED}; font-size: 12px; background-color: {COLOR_FIELD_BG};"
            " border-radius: 10px; padding: 4px 12px;"
        )
        h.addWidget(self.lbl_tasa)
        return w

    def _cargar_tasa_vigente(self) -> None:
        # Meramente informativo (el snapshot real lo hace VentaService.emitir_factura al
        # emitir) -- si el usuario no tiene permiso 'tasas'/'ver' o no hay ninguna tasa
        # registrada, no bloquea el formulario, solo oculta el indicador.
        try:
            tasa = TasaService.obtener_tasa_actual(self.session, id_usuario=self.id_usuario)
        except PermisoDenegadoError:
            self.lbl_tasa.hide()
            return
        if tasa is None:
            # A diferencia de "sin permiso" (se oculta, no es asunto del usuario), esto si
            # es accionable: no hay ninguna tasa registrada en el sistema todavia. Se
            # muestra en vez de ocultar para que no parezca un glitch de la UI.
            self.lbl_tasa.setText("Tasa BCV: no configurada")
            self.lbl_tasa.show()
            return
        self._tasa_vigente = tasa
        fecha = tasa["fecha_tasa"].strftime("%d/%m/%Y")
        self.lbl_tasa.setText(f"Tasa BCV: {tasa['tasa_bcv']:,.2f} Bs/USD ({fecha})")

    def _cargar_iva_config(self) -> None:
        """El total que este dialogo muestra/valida (ver _total_factura_actual) debe
        coincidir con lo que VentaService.emitir_factura() realmente exige (subtotal -
        descuento + IVA) -- antes este dialogo no conocia el IVA en absoluto, el total
        mostrado quedaba por debajo del real, y una factura de contado con IVA activo
        podia parecer "Cubierta" en Formas de Pago y ser rechazada igual al Facturar
        (hallazgo #1 de la auditoria de facturacion).

        EmpresaService.obtener_iva_vigente() no exige permiso 'empresa'/'ver' a proposito
        (ver su docstring): el IVA es una regla de negocio global que necesita cualquier
        usuario que pueda facturar, no solo quien administra el resto de la configuracion
        de la empresa."""
        self._iva_activo, self._iva_porcentaje = EmpresaService.obtener_iva_vigente(self.session)

    def _calcular_iva(self, subtotal_con_descuento: float) -> float:
        """Misma formula que VentaService.emitir_factura(): IVA sobre el subtotal YA
        descontado, redondeado a 2 decimales."""
        if not self._iva_activo:
            return 0.0
        return round(subtotal_con_descuento * float(self._iva_porcentaje) / 100, 2)

    def _cargar_origenes_vuelto(self) -> None:
        """Mismo patron que PagoLineaDialog._cargar_origenes: cajas con turno abierto (para
        vuelto en efectivo) y cuentas bancarias activas (para vuelto por pago movil/
        transferencia) -- ver _make_card_pagos/_toggle_origen_vuelto."""
        try:
            cajas = CajaService.listar_cajas(self.session, id_usuario=self.id_usuario)
        except PermisoDenegadoError:
            cajas = []
        self._cajas_abiertas_vuelto = cajas_de_esta_estacion(
            [c for c in cajas if c.fecha_apertura is not None and c.fecha_cierre is None]
        )

        try:
            cuentas = BancoService.listar_cuentas(self.session, id_usuario=self.id_usuario)
        except PermisoDenegadoError:
            cuentas = []
        self._cuentas_activas_vuelto = [c for c in cuentas if (c.estado_cuenta or "ACTIVO") == "ACTIVO"]

    def _make_card_cabecera(self) -> QWidget:
        card = QWidget()
        card.setObjectName("SectionCard")
        aplicar_sombra(card)
        layout = QVBoxLayout(card)
        layout.setContentsMargins(16, 12, 16, 14)
        layout.setSpacing(8)

        titulo = QLabel("DATOS DE LA FACTURA")
        titulo.setProperty("class", "SectionTitle")
        layout.addWidget(titulo)

        grid = QGridLayout()
        grid.setSpacing(8)
        for col in range(3):
            grid.setColumnStretch(col, 1)

        # Cliente (busqueda + combo)
        lbl_cliente = QLabel(f"Cliente {ASTERISCO_REQUERIDO}")
        lbl_cliente.setProperty("class", "FormLabel")
        self.cliente_buscar_input = QLineEdit()
        self.cliente_buscar_input.setPlaceholderText("Buscar cliente por nombre o identificación…")
        self.cliente_buscar_input.setFixedHeight(30)
        self.cliente_buscar_input.textChanged.connect(self._filtrar_clientes)
        # Mismo criterio que producto_buscar_input: Enter fuerza la busqueda (sin
        # esperar el debounce) y salta a Buscar producto para seguir sin mouse
        # (auditoria UX de facturacion, cajero).
        self.cliente_buscar_input.returnPressed.connect(self._on_cliente_buscar_return_pressed)

        self.btn_nuevo_cliente = QPushButton()
        self.btn_nuevo_cliente.setIcon(qta.icon("fa5s.plus", color=COLOR_PRIMARY))
        self.btn_nuevo_cliente.setFixedSize(30, 30)
        self.btn_nuevo_cliente.setCursor(Qt.CursorShape.PointingHandCursor)
        # Sin esto el boton queda como "default" del dialogo (autoDefault) y cualquier
        # Enter en cualquier campo lo activa, abriendo el dialogo de nuevo cliente.
        self.btn_nuevo_cliente.setAutoDefault(False)
        self.btn_nuevo_cliente.setToolTip("Crear nuevo cliente (F1)")
        self.btn_nuevo_cliente.setObjectName("BtnNuevoCliente")
        self.btn_nuevo_cliente.clicked.connect(self._abrir_nuevo_cliente)
        # F1 abre el mismo dialogo de nuevo cliente desde cualquier campo de la factura
        # (atajo pedido por el usuario: no hay que buscar el boton "+").
        QShortcut(Qt.Key.Key_F1, self, activated=self._abrir_nuevo_cliente)

        cliente_buscar_hbox = QHBoxLayout()
        cliente_buscar_hbox.setSpacing(6)
        cliente_buscar_hbox.setContentsMargins(0, 0, 0, 0)
        cliente_buscar_hbox.addWidget(self.cliente_buscar_input, 1)
        cliente_buscar_hbox.addWidget(self.btn_nuevo_cliente)

        self.cliente_combo = QComboBox()
        self.cliente_combo.setFixedHeight(32)
        self.cliente_combo.currentIndexChanged.connect(self._on_cliente_cambiado)

        grid.addWidget(lbl_cliente, 0, 0, 1, 2)
        grid.addLayout(cliente_buscar_hbox, 1, 0, 1, 2)
        grid.addWidget(self.cliente_combo, 2, 0, 1, 2)

        # Vendedor
        lbl_vendedor = QLabel(f"Vendedor {ASTERISCO_REQUERIDO}")
        lbl_vendedor.setProperty("class", "FormLabel")
        self.vendedor_combo = QComboBox()
        self.vendedor_combo.setFixedHeight(32)
        grid.addWidget(lbl_vendedor, 0, 2)
        grid.addWidget(self.vendedor_combo, 1, 2, 2, 1)

        # Condicion de pago
        lbl_condicion = QLabel(f"Condición de Pago {ASTERISCO_REQUERIDO}")
        lbl_condicion.setProperty("class", "FormLabel")
        self.condicion_combo = QComboBox()
        self.condicion_combo.setFixedHeight(32)
        self.condicion_combo.addItem("Contado", "contado")
        self.condicion_combo.addItem("Crédito", "credito")
        self.condicion_combo.currentIndexChanged.connect(self._toggle_credito)
        grid.addWidget(lbl_condicion, 3, 0)
        grid.addWidget(self.condicion_combo, 4, 0)

        # Porcentaje BCV (opcional)
        lbl_porcentaje_bcv = QLabel("Porcentaje BCV")
        lbl_porcentaje_bcv.setProperty("class", "FormLabel")
        self.chk_porcentaje_bcv = QCheckBox("Aplicar porcentaje BCV")
        self.chk_porcentaje_bcv.setStyleSheet(f"color: {COLOR_TEXT_DARK}; font-size: 13px;")
        self.chk_porcentaje_bcv.toggled.connect(self._toggle_porcentaje_bcv)
        self.porcentaje_bcv_input = NumericLineEdit(
            NumericFieldType.PERCENTAGE,
            min_value=Decimal("0"),
            max_value=Decimal("100"),
        )
        self.porcentaje_bcv_input.setFixedHeight(32)
        self.porcentaje_bcv_input.hide()
        self.porcentaje_bcv_input.valueChanged.connect(self._on_porcentaje_bcv_cambiado)
        grid.addWidget(lbl_porcentaje_bcv, 3, 1)
        grid.addWidget(self.chk_porcentaje_bcv, 4, 1)
        grid.addWidget(self.porcentaje_bcv_input, 4, 2)

        # Fecha de vencimiento (solo credito)
        lbl_vencimiento = QLabel("Fecha de Vencimiento")
        lbl_vencimiento.setProperty("class", "FormLabel")
        self.vencimiento_input = QDateEdit()
        preparar_campo_fecha(self.vencimiento_input)
        self.vencimiento_input.setDisplayFormat("dd/MM/yyyy")
        self.vencimiento_input.setMinimumDate(QDate.currentDate())
        self.vencimiento_input.setDate(QDate.currentDate().addDays(30))
        self.vencimiento_input.setFixedHeight(32)
        self.vencimiento_input.setEnabled(False)
        grid.addWidget(lbl_vencimiento, 5, 0)
        grid.addWidget(self.vencimiento_input, 6, 0)

        # Observaciones
        lbl_obs = QLabel("Observaciones")
        lbl_obs.setProperty("class", "FormLabel")
        self.observaciones_input = QLineEdit()
        self.observaciones_input.setPlaceholderText("Opcional")
        self.observaciones_input.setMaxLength(255)
        self.observaciones_input.setFixedHeight(32)
        grid.addWidget(lbl_obs, 5, 1)
        grid.addWidget(self.observaciones_input, 6, 1)

        # Dias de credito (solo credito): por defecto usa los configurados en el cliente
        # (self.chk_dias_configurados marcado); desmarcarlo revela un spinbox para dar
        # otros dias a esta factura puntual, lo que exige autorizacion de un supervisor
        # al aceptar (ver _validar_y_aceptar) -- vencimiento_input es siempre un valor
        # derivado de esto, nunca editado a mano.
        self.dias_credito_widget = QWidget()
        fila_dias = QHBoxLayout(self.dias_credito_widget)
        fila_dias.setContentsMargins(0, 4, 0, 0)
        fila_dias.setSpacing(8)
        self.chk_dias_configurados = QCheckBox("Usar días de crédito configurados del cliente")
        # Estilo inline explicito -- el texto no pintaba (aunque .text()/.isVisible()
        # eran correctos) al depender del cascade de DIALOG_STYLE, mismo sintoma que el
        # boton "Cerrar" de historial_cliente_window.py resuelto antes en esta sesion.
        self.chk_dias_configurados.setStyleSheet(f"color: {COLOR_TEXT_DARK}; font-size: 13px;")
        self.chk_dias_configurados.setChecked(True)
        self.chk_dias_configurados.toggled.connect(self._on_toggle_dias_configurados)
        self.lbl_dias_configurados = QLabel()
        self.lbl_dias_configurados.setStyleSheet(f"color: {COLOR_TEXT_MUTED}; font-size: 12px;")
        self.dias_credito_custom_input = NumericLineEdit(
            NumericFieldType.COUNT,
            min_value=Decimal(1),
            max_value=Decimal(365),
            suffix=" días",
        )
        self.dias_credito_custom_input.setFixedHeight(32)
        self.dias_credito_custom_input.valueChanged.connect(self._actualizar_vencimiento_calculado)
        self.dias_credito_custom_input.hide()
        self.lbl_autorizacion_dias = QLabel("Requiere autorización de un supervisor")
        self.lbl_autorizacion_dias.setStyleSheet(f"color: {COLOR_DANGER}; font-size: 11px; font-style: italic;")
        self.lbl_autorizacion_dias.hide()
        fila_dias.addWidget(self.chk_dias_configurados)
        fila_dias.addWidget(self.lbl_dias_configurados)
        fila_dias.addWidget(self.dias_credito_custom_input)
        fila_dias.addWidget(self.lbl_autorizacion_dias)
        fila_dias.addStretch()
        self.dias_credito_widget.hide()
        grid.addWidget(self.dias_credito_widget, 5, 0, 1, 3)

        layout.addLayout(grid)

        self.lbl_alerta_credito = QLabel()
        self.lbl_alerta_credito.setWordWrap(True)
        self.lbl_alerta_credito.setStyleSheet(
            "background-color: #FEF2F2; color: #DC2626; border: 1px solid #FECACA;"
            " border-radius: 6px; padding: 6px 10px; font-size: 12px; font-weight: 600;"
        )
        self.lbl_alerta_credito.hide()
        layout.addWidget(self.lbl_alerta_credito)

        # Saldo a favor del cliente: antes de facturar se ve de que notas saldra y cuanto quedara por pagar.
        self.lbl_saldo_favor = QLabel()
        self.lbl_saldo_favor.setWordWrap(True)
        self.lbl_saldo_favor.setStyleSheet(
            "background-color: #EFF6FF; color: #1D4ED8; border: 1px solid #BFDBFE;"
            " border-radius: 6px; padding: 6px 10px; font-size: 12px; font-weight: 600;"
        )
        self.lbl_saldo_favor.hide()
        layout.addWidget(self.lbl_saldo_favor)

        return card

    def _make_card_pagos(self) -> QWidget:
        """Contenido de la pestana "Formas de Pago" -- solo interactuable cuando la
        condicion es 'contado' (ver _toggle_credito, que deshabilita la pestana entera
        para credito). Una factura de contado exige registrar aca la(s) forma(s) de pago
        ANTES de poder emitirla (VentaService.emitir_factura(pagos=[...])); por eso esta
        pestana va DESPUES de "Factura" en el orden de tabs -- recien ahi se conoce el
        total contra el cual tienen que alcanzar los pagos."""
        self.card_pagos = QWidget()
        self.card_pagos.setObjectName("SectionCard")
        aplicar_sombra(self.card_pagos)
        layout = QVBoxLayout(self.card_pagos)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(8)

        fila_titulo = QHBoxLayout()
        lbl_ayuda = QLabel("Registre una o más formas de pago que cubran el total de la factura.")
        lbl_ayuda.setStyleSheet(f"font-size: 12px; color: {COLOR_TEXT_MUTED};")
        fila_titulo.addWidget(lbl_ayuda)
        fila_titulo.addStretch()

        btn_agregar_pago = QPushButton(" Agregar forma de pago")
        btn_agregar_pago.setObjectName("BtnAgregar")
        btn_agregar_pago.setIcon(qta.icon("fa5s.plus-circle", color=COLOR_PRIMARY))
        btn_agregar_pago.setFixedHeight(30)
        btn_agregar_pago.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_agregar_pago.setAutoDefault(False)
        btn_agregar_pago.clicked.connect(self._agregar_pago)
        fila_titulo.addWidget(btn_agregar_pago)
        layout.addLayout(fila_titulo)

        self.tabla_pagos = QTableWidget(0, 5)
        self.tabla_pagos.setHorizontalHeaderLabels(["Método", "Moneda", "Monto", "Origen / Referencia", ""])
        alinear_encabezados(
            self.tabla_pagos,
            {
                0: Qt.AlignmentFlag.AlignLeft,
                1: Qt.AlignmentFlag.AlignLeft,
                2: Qt.AlignmentFlag.AlignRight,
                3: Qt.AlignmentFlag.AlignLeft,
            },
        )
        self.tabla_pagos.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.tabla_pagos.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.tabla_pagos.setAlternatingRowColors(True)
        self.tabla_pagos.setShowGrid(False)
        self.tabla_pagos.verticalHeader().setVisible(False)
        self.tabla_pagos.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        dar_ancho_a_texto(self.tabla_pagos)
        self.tabla_pagos.horizontalHeader().setSectionResizeMode(4, QHeaderView.ResizeMode.Fixed)
        self.tabla_pagos.setColumnWidth(4, 70)
        self.tabla_pagos.setStyleSheet(TABLE_QSS)
        aplicar_sombra(self.tabla_pagos)
        layout.addWidget(self.tabla_pagos, stretch=1)

        return self.card_pagos

    def _make_resumen_pagos(self) -> QWidget:
        """Total/pagado/falta y vuelto de la pestana Formas de Pago, FUERA del cuerpo con
        scroll (ver hacer_desplazable en __init__): el alto minimo de las pestanas lo pone
        la de Factura (cabecera + carrito), y en pantallas chicas el pie de la pestana de
        pagos quedaba debajo del borde de la ventana -- el cajero no veia cuanto faltaba
        sin hacer scroll. Solo visible con la pestana de pagos activa (_on_tab_cambiada)."""
        self.resumen_pagos = QWidget()
        layout = QVBoxLayout(self.resumen_pagos)
        layout.setContentsMargins(4, 0, 4, 0)
        layout.setSpacing(0)

        self.lbl_total_pagos = QLabel()
        self.lbl_total_pagos.setStyleSheet("font-size: 13px; font-weight: 600;")
        layout.addWidget(self.lbl_total_pagos)

        # Vuelto (cambio): solo visible cuando las formas de pago cargadas exceden el
        # total (ver _refrescar_tabla_pagos) -- efectivo es libre, pago movil/
        # transferencia exigen referencia bancaria + autorizacion de supervisor al
        # aceptar (ver _validar_y_aceptar, reusa AutorizacionDialog).
        self.vuelto_widget = QWidget()
        vuelto_layout = QVBoxLayout(self.vuelto_widget)
        vuelto_layout.setContentsMargins(0, 8, 0, 0)
        vuelto_layout.setSpacing(6)

        self.lbl_vuelto_monto = QLabel()
        self.lbl_vuelto_monto.setStyleSheet(f"font-size: 13px; font-weight: 600; color: {COLOR_PRIMARY};")
        vuelto_layout.addWidget(self.lbl_vuelto_monto)

        fila_vuelto = QHBoxLayout()
        fila_vuelto.setSpacing(8)

        col_metodo_vuelto = QVBoxLayout()
        lbl_metodo_vuelto = QLabel("Método de vuelto")
        lbl_metodo_vuelto.setProperty("class", "FormLabel")
        self.metodo_vuelto_combo = ComboBoxSinScroll()
        self.metodo_vuelto_combo.setFixedHeight(32)
        for etiqueta, valor in METODOS_VUELTO:
            self.metodo_vuelto_combo.addItem(etiqueta, valor)
        self.metodo_vuelto_combo.currentIndexChanged.connect(self._toggle_origen_vuelto)
        col_metodo_vuelto.addWidget(lbl_metodo_vuelto)
        col_metodo_vuelto.addWidget(self.metodo_vuelto_combo)

        col_origen_vuelto = QVBoxLayout()
        lbl_origen_vuelto = QLabel("Origen del vuelto")
        lbl_origen_vuelto.setProperty("class", "FormLabel")
        self.origen_vuelto_combo = ComboBoxSinScroll()
        self.origen_vuelto_combo.setFixedHeight(32)
        col_origen_vuelto.addWidget(lbl_origen_vuelto)
        col_origen_vuelto.addWidget(self.origen_vuelto_combo)

        fila_vuelto.addLayout(col_metodo_vuelto, stretch=1)
        fila_vuelto.addLayout(col_origen_vuelto, stretch=1)
        vuelto_layout.addLayout(fila_vuelto)

        self.lbl_aviso_vuelto_bancario = QLabel(
            "Requiere referencia bancaria y autorización de un supervisor al facturar"
        )
        self.lbl_aviso_vuelto_bancario.setStyleSheet(f"color: {COLOR_DANGER}; font-size: 11px; font-style: italic;")
        self.lbl_aviso_vuelto_bancario.hide()
        vuelto_layout.addWidget(self.lbl_aviso_vuelto_bancario)

        self.vuelto_widget.hide()
        layout.addWidget(self.vuelto_widget)

        self.resumen_pagos.hide()
        return self.resumen_pagos

    def _toggle_origen_vuelto(self) -> None:
        metodo = self.metodo_vuelto_combo.currentData()
        es_efectivo = metodo == "efectivo"
        self.origen_vuelto_combo.blockSignals(True)
        self.origen_vuelto_combo.clear()
        if es_efectivo:
            if not self._cajas_abiertas_vuelto:
                self.origen_vuelto_combo.addItem("Sin cajas abiertas")
                self.origen_vuelto_combo.setEnabled(False)
            else:
                self.origen_vuelto_combo.setEnabled(True)
                for caja in self._cajas_abiertas_vuelto:
                    self.origen_vuelto_combo.addItem(
                        caja.nombre_caja or f"Caja {caja.id_caja}",
                        ("caja", caja.id_caja),
                    )
        else:
            # El vuelto por pago movil/transferencia sale de una cuenta en bolivares.
            cuentas_vuelto = filtrar_cuentas_por_metodo(self._cuentas_activas_vuelto, metodo)
            if not cuentas_vuelto:
                self.origen_vuelto_combo.addItem(
                    f"Sin cuentas bancarias en {nombre_moneda(moneda_para_metodo(metodo))}"
                )
                self.origen_vuelto_combo.setEnabled(False)
            else:
                self.origen_vuelto_combo.setEnabled(True)
                for cuenta in cuentas_vuelto:
                    nombre_banco = cuenta.banco.nombre_banco if cuenta.banco else "Banco"
                    etiqueta = f"{nombre_banco} - {_enmascarar(cuenta.numero_cuenta)}"
                    self.origen_vuelto_combo.addItem(etiqueta, ("banco", cuenta.id_cuenta))
        self.origen_vuelto_combo.blockSignals(False)
        self.lbl_aviso_vuelto_bancario.setVisible(not es_efectivo)

    def _agregar_pago(self) -> None:
        total_pagado = sum(self._convertir_pago_a_usd(pago) for pago in self.pagos)
        saldo_pendiente = max(self._total_factura_actual() - total_pagado, 0.0)
        dialogo = PagoLineaDialog(
            self.session, self.id_usuario, monto_sugerido=saldo_pendiente, parent=self, solo_caja_estacion=True
        )
        if dialogo.exec() == QDialog.DialogCode.Accepted:
            self.pagos.append(dialogo.get_data())
            self._refrescar_tabla_pagos()

    def _quitar_pago(self, indice: int) -> None:
        del self.pagos[indice]
        self._refrescar_tabla_pagos()

    def _convertir_pago_a_usd(self, pago: dict) -> float:
        moneda = pago["moneda"]
        # monto_moneda_origen es Decimal desde que PagoLineaDialog.get_data() lo lee de
        # NumericLineEdit.get_value() -- esta funcion sigue siendo float de punta a punta
        # (se suma con otros totales float en _refrescar_tabla_pagos/_agregar_pago), asi
        # que se castea una sola vez aca en vez de en cada branch. Bug real reportado por
        # el usuario: "TypeError: unsupported operand type(s) for +=: 'float' and
        # 'decimal.Decimal'" al agregar una forma de pago en USD.
        monto = float(pago["monto_moneda_origen"])
        if moneda in ("USD", "USDT"):
            return monto
        if self._tasa_vigente is None:
            return 0.0
        if moneda == "VES":
            return monto / float(self._tasa_vigente["tasa_bcv"])
        if moneda == "COP":
            tasa_cop = self._tasa_vigente.get("tasa_cop")
            return monto / float(tasa_cop) if tasa_cop else 0.0
        return 0.0

    def _refrescar_tabla_pagos(self) -> None:
        self.tabla_pagos.setRowCount(len(self.pagos))
        total_usd = 0.0
        for fila, pago in enumerate(self.pagos):
            monto_usd = self._convertir_pago_a_usd(pago)
            total_usd += monto_usd

            item_metodo = QTableWidgetItem(_ETIQUETAS_METODO.get(pago["metodo_pago"]) or pago["metodo_pago"] or "—")
            self.tabla_pagos.setItem(fila, 0, item_metodo)
            item_moneda = QTableWidgetItem(_ETIQUETAS_MONEDA.get(pago["moneda"]) or pago["moneda"] or "—")
            self.tabla_pagos.setItem(fila, 1, item_moneda)
            texto_monto = f"{pago['monto_moneda_origen']:,.2f}"
            if pago["moneda"] not in ("USD", "USDT"):
                texto_monto += f" (${monto_usd:,.2f})"
            item_monto = QTableWidgetItem(texto_monto)
            item_monto.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            self.tabla_pagos.setItem(fila, 2, item_monto)
            origen = pago.get("referencia") or ""
            item_origen = QTableWidgetItem(origen)
            self.tabla_pagos.setItem(fila, 3, item_origen)

            btn_quitar = QPushButton()
            btn_quitar.setObjectName("BtnQuitar")
            btn_quitar.setIcon(qta.icon("fa5s.trash-alt", color=COLOR_DANGER))
            btn_quitar.setCursor(Qt.CursorShape.PointingHandCursor)
            btn_quitar.setToolTip("Quitar esta forma de pago")
            btn_quitar.clicked.connect(lambda checked, i=fila: self._quitar_pago(i))
            self.tabla_pagos.setCellWidget(fila, 4, btn_quitar)

        # Ver comentario equivalente en _refrescar_tabla_items(): setCellWidget() no
        # ajusta la altura de fila por si solo.
        self.tabla_pagos.resizeRowsToContents()

        total_factura = self._total_factura_actual()
        falta = total_factura - total_usd
        if falta > 0.005:
            # Faltante tambien en Bs (tasa BCV, la misma con que VentaService convierte
            # los pagos en VES) para que el cajero sepa cuanto pedir si el resto se paga
            # en bolivares.
            texto_falta_bs = ""
            if self._tasa_vigente is not None and self._tasa_vigente.get("tasa_bcv"):
                # Mismo calculo que PagoLineaDialog._aplicar_monto_sugerido, para que el
                # monto mostrado aca sea exactamente el que el dialogo sugiere en VES.
                falta_bs = (Decimal(f"{falta:.2f}") * Decimal(str(self._tasa_vigente["tasa_bcv"]))).quantize(
                    Decimal("0.01"), rounding=ROUND_HALF_UP
                )
                texto_falta_bs = f" · Bs {formatear_monto(falta_bs)}"
            self.lbl_total_pagos.setStyleSheet(f"font-size: 12px; font-weight: 600; color: {COLOR_DANGER};")
            self.lbl_total_pagos.setText(
                f"Total factura: ${total_factura:,.2f}  ·  Pagado: ${total_usd:,.2f}  ·  "
                f"Falta: ${falta:,.2f}{texto_falta_bs}"
            )
        else:
            self.lbl_total_pagos.setStyleSheet(f"font-size: 12px; font-weight: 600; color: {COLOR_SUCCESS};")
            self.lbl_total_pagos.setText(
                f"Total factura: ${total_factura:,.2f}  ·  Pagado: ${total_usd:,.2f}  ·  Cubierto"
            )

        monto_vuelto = max(total_usd - total_factura, 0.0)
        self.vuelto_widget.setVisible(monto_vuelto > 0.005)
        if monto_vuelto > 0.005:
            self.lbl_vuelto_monto.setText(f"Vuelto a entregar: ${monto_vuelto:,.2f}")

        self._actualizar_alerta_credito()

    def _total_factura_actual(self) -> float:
        total = sum(it["cantidad"] * it["precio_unitario"] for it in self.items)
        descuento = float(self.descuento_input.get_value() or 0)
        subtotal_con_descuento = max(total - descuento, 0.0)
        return subtotal_con_descuento + self._calcular_iva(subtotal_con_descuento)

    def _make_card_carrito(self) -> QWidget:
        card = QWidget()
        card.setObjectName("SectionCard")
        aplicar_sombra(card)
        layout = QVBoxLayout(card)
        layout.setContentsMargins(16, 12, 16, 14)
        layout.setSpacing(8)

        titulo = QLabel("PRODUCTOS")
        titulo.setProperty("class", "SectionTitle")
        layout.addWidget(titulo)

        fila_agregar = QHBoxLayout()
        fila_agregar.setSpacing(6)

        self.producto_buscar_input = QLineEdit()
        self.producto_buscar_input.setPlaceholderText("Buscar producto…")
        self.producto_buscar_input.setFixedHeight(32)
        self.producto_buscar_input.textChanged.connect(self._filtrar_productos)
        # Enter (ej. un lector de codigo de barras, que escanea + manda Enter solo) fuerza
        # la busqueda de una vez -- sin esto el Enter no hacia nada y quedaba a merced del
        # debounce -- y salta directo a Cantidad en vez de necesitar el mouse (auditoria
        # UX de facturacion, cajero).
        self.producto_buscar_input.returnPressed.connect(self._on_producto_buscar_return_pressed)

        self.producto_combo = QComboBox()
        self.producto_combo.setFixedHeight(32)
        self.producto_combo.setMinimumWidth(220)
        self.producto_combo.currentIndexChanged.connect(self._on_producto_cambiado)

        # allow_empty: el campo arranca vacio (equivale a 0 -- _agregar_item lo valida
        # como cantidad invalida si se intenta agregar sin tipear). Antes arrancaba en 1.
        self.cantidad_input = NumericLineEdit(NumericFieldType.QUANTITY, min_value=Decimal("0.01"), allow_empty=True)
        self.cantidad_input.setFixedHeight(32)
        self.cantidad_input.setFixedWidth(100)
        # Enter en Cantidad o Precio agrega el item al carrito y devuelve el foco a la
        # barra de busqueda -- ya se vio/confirmo el producto en el combo antes de llegar
        # aca, cerrando el ciclo escaneo/tipeo -> agregar -> escaneo/tipeo sin tocar el
        # mouse (auditoria UX de facturacion, cajero).
        self.cantidad_input.returnPressed.connect(self._agregar_item)

        self.precio_input = NumericLineEdit(NumericFieldType.AMOUNT, min_value=Decimal("0.01"), prefix="$ ")
        self.precio_input.setFixedHeight(32)
        self.precio_input.setFixedWidth(130)
        self.precio_input.returnPressed.connect(self._agregar_item)

        self.btn_agregar_item = QPushButton(" Agregar")
        self.btn_agregar_item.setObjectName("BtnAgregar")
        self.btn_agregar_item.setIcon(qta.icon("fa5s.cart-plus", color=COLOR_PRIMARY))
        self.btn_agregar_item.setFixedHeight(32)
        self.btn_agregar_item.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_agregar_item.setAutoDefault(False)
        self.btn_agregar_item.clicked.connect(self._agregar_item)
        # QPushButton solo responde a Enter/Return cuando es el boton por defecto del
        # dialogo (y setAutoDefault(False) lo excluye a proposito para no robar el Enter
        # de los demas campos). Con el foco en el propio boton, Enter debe agregar el
        # item igual que los campos cantidad/precio/nota -- se intercepta aqui.
        self.btn_agregar_item.installEventFilter(self)

        fila_agregar.addWidget(self.producto_buscar_input, stretch=1)
        fila_agregar.addWidget(self.producto_combo, stretch=2)
        fila_agregar.addWidget(self.cantidad_input)
        fila_agregar.addWidget(self.precio_input)

        # Selector de tipo de venta: Unidad vs Bulto
        self.tipo_venta_combo = QComboBox()
        self.tipo_venta_combo.setFixedHeight(32)
        self.tipo_venta_combo.setFixedWidth(110)
        self.tipo_venta_combo.addItem("Bulto", "bulto")
        self.tipo_venta_combo.addItem("Unidad", "unidad")
        self.tipo_venta_combo.currentIndexChanged.connect(self._on_tipo_venta_cambiado)

        fila_agregar.addWidget(self.tipo_venta_combo)
        fila_agregar.addWidget(self.btn_agregar_item)
        layout.addLayout(fila_agregar)

        # Fila para seleccionar el precio a facturar y mostrar la comisión
        fila_precio_seleccion = QHBoxLayout()
        fila_precio_seleccion.setSpacing(8)

        lbl_seleccion_precio = QLabel("Precio a facturar:")
        lbl_seleccion_precio.setStyleSheet(f"font-size: 12px; color: {COLOR_TEXT_MEDIUM}; font-weight: 600;")

        self.precio_seleccion_combo = QComboBox()
        self.precio_seleccion_combo.setFixedHeight(32)
        self.precio_seleccion_combo.setMinimumWidth(150)
        self.precio_seleccion_combo.currentIndexChanged.connect(self._on_precio_seleccion_cambiado)

        self.lbl_comision = QLabel("Comisión: $0.00")
        self.lbl_comision.setStyleSheet(f"font-size: 12px; color: {COLOR_SUCCESS}; font-weight: 600;")
        self.lbl_comision.setVisible(False)

        self.lbl_tipo_precio = QLabel("(por bulto)")
        self.lbl_tipo_precio.setStyleSheet(f"font-size: 11px; color: {COLOR_TEXT_MUTED}; font-style: italic;")

        fila_precio_seleccion.addWidget(lbl_seleccion_precio)
        fila_precio_seleccion.addWidget(self.precio_seleccion_combo)
        fila_precio_seleccion.addWidget(self.lbl_comision)
        fila_precio_seleccion.addWidget(self.lbl_tipo_precio)
        fila_precio_seleccion.addStretch()
        layout.addLayout(fila_precio_seleccion)

        self.nota_item_input = QLineEdit()
        self.nota_item_input.setPlaceholderText("Nota para este item (opcional)…")
        self.nota_item_input.setMaxLength(255)
        self.nota_item_input.setFixedHeight(28)
        self.nota_item_input.returnPressed.connect(self._agregar_item)
        layout.addWidget(self.nota_item_input)

        self.tabla_items = QTableWidget(0, 5)
        self.tabla_items.setHorizontalHeaderLabels(["Producto", "Cantidad", "Precio Unit.", "Subtotal", ""])
        alinear_encabezados(
            self.tabla_items,
            {
                0: Qt.AlignmentFlag.AlignLeft,
                1: Qt.AlignmentFlag.AlignRight,
                2: Qt.AlignmentFlag.AlignRight,
                3: Qt.AlignmentFlag.AlignRight,
            },
        )
        self.tabla_items.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.tabla_items.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.tabla_items.setAlternatingRowColors(True)
        self.tabla_items.setShowGrid(False)
        self.tabla_items.verticalHeader().setVisible(False)
        self.tabla_items.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        dar_ancho_a_texto(self.tabla_items)
        self.tabla_items.horizontalHeader().setSectionResizeMode(4, QHeaderView.ResizeMode.Fixed)
        self.tabla_items.setColumnWidth(4, 70)
        self.tabla_items.setStyleSheet(TABLE_QSS)
        # La fila de dias de credito (card cabecera) puede aparecer/desaparecer segun el
        # cliente/condicion -- sin este minimo, esta tabla (stretch=1) es la que absorbe
        # esa diferencia de alto y sus filas quedan aplastadas/ilegibles cuando la fila de
        # arriba se muestra.
        self.tabla_items.setMinimumHeight(110)
        aplicar_sombra(self.tabla_items)
        layout.addWidget(self.tabla_items, stretch=1)

        fila_total = QHBoxLayout()
        fila_total.setSpacing(8)

        lbl_descuento = QLabel("Descuento de factura:")
        lbl_descuento.setStyleSheet(f"font-size: 12px; color: {COLOR_TEXT_MUTED}; background: transparent;")
        self.descuento_input = NumericLineEdit(NumericFieldType.AMOUNT, prefix="$ ")
        self.descuento_input.setFixedWidth(130)
        self.descuento_input.setFixedHeight(30)
        self.descuento_input.valueChanged.connect(self._refrescar_tabla_items)

        fila_total.addWidget(lbl_descuento)
        fila_total.addWidget(self.descuento_input)
        fila_total.addStretch()
        self.lbl_total = QLabel("Total: $0.00")
        self.lbl_total.setStyleSheet(
            f"font-size: 16px; font-weight: bold; color: {COLOR_TEXT_DARK}; background: transparent;"
        )
        fila_total.addWidget(self.lbl_total)
        layout.addLayout(fila_total)

        return card

    def _make_footer(self) -> QHBoxLayout:
        footer = QHBoxLayout()
        footer.setContentsMargins(0, 4, 0, 0)
        footer.setSpacing(10)
        footer.addStretch()

        self.btn_cancelar = QPushButton("Cancelar")
        self.btn_cancelar.setIcon(qta.icon("fa5s.times", color="#475569"))
        self.btn_cancelar.setObjectName("BtnSecondary")
        self.btn_cancelar.setFixedHeight(36)
        self.btn_cancelar.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_cancelar.setAutoDefault(False)
        self.btn_cancelar.clicked.connect(self.reject)

        self.btn_emitir = QPushButton("Facturar")
        self.btn_emitir.setIcon(qta.icon("fa5s.check", color="#FFFFFF"))
        self.btn_emitir.setObjectName("BtnPrimary")
        self.btn_emitir.setFixedHeight(36)
        self.btn_emitir.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_emitir.setAutoDefault(False)
        self.btn_emitir.clicked.connect(self._on_click_boton_principal)

        footer.addWidget(self.btn_cancelar)
        footer.addWidget(self.btn_emitir)
        return footer

    # ── Cliente: busqueda server-side con debounce ──────────────────────────

    def _cargar_clientes(self) -> None:
        self._buscar_clientes(None)

    def _buscar_clientes(self, texto: str | None, *, abrir_dropdown: bool = False) -> None:
        self._cancelar_busqueda_pendiente("clientes")
        resultado = list_clientes(self.session, texto, id_usuario=self.id_usuario, por_pagina=LIMITE_CATALOGO)
        self._clientes = [c for c in resultado["items"] if (c.estado_cliente or "ACTIVO") == "ACTIVO"]
        self._poblar_combo_clientes(self._clientes, abrir_dropdown=abrir_dropdown)

    def _poblar_combo_clientes(self, clientes: list, *, abrir_dropdown: bool = False) -> None:
        self.cliente_combo.blockSignals(True)
        self.cliente_combo.clear()
        # Placeholder SIEMPRE primero, con data=None -- nunca se preselecciona un cliente
        # real de la lista solo por ser el primero en llegar. Pedido explicito del
        # usuario 2026-09-09: un cliente equivocado quedando preseleccionado sin que el
        # cajero lo haya elegido a proposito es un riesgo real de facturar a quien no es.
        self.cliente_combo.addItem("Seleccione un cliente…")
        if not clientes:
            self.cliente_combo.addItem("Sin resultados")
        for cliente in clientes:
            identificacion = formatear_identificacion(cliente.id_legal, cliente.identificacion_cliente) or "s/i"
            etiqueta = f"{cliente.nombre_razon_social} ({identificacion})"
            self.cliente_combo.addItem(etiqueta, cliente.id_cliente)
        self.cliente_combo.blockSignals(False)
        self.cliente_combo.setEnabled(True)
        self._on_cliente_cambiado()
        # Sacar la preseleccion automatica (arriba) dejo al cajero sin ninguna senal
        # visible de que la busqueda encontro algo -- el combo se queda mostrando
        # "Seleccione un cliente…" cerrado, igual este con 0 o 10 resultados. Abrir el
        # desplegable con las coincidencias mientras tipea restaura esa retroalimentacion
        # sin volver a autoseleccionar nada (abrir la lista no es lo mismo que elegir un
        # item). Reportado por el usuario 2026-09-09: "la barra de busqueda parece que no
        # funciona, no me muestra ninguna sugerencia cuando escribo".
        if abrir_dropdown and clientes:
            self.cliente_combo.showPopup()

    def _abrir_nuevo_cliente(self) -> None:
        """Boton "+" junto a la busqueda de cliente -- crea un cliente sin salir de la
        factura en curso (pedido del usuario 2026-09-09): abre ClienteFormDialog modal
        sobre este mismo dialogo y, si se guarda, recarga el combo y deja el cliente
        recien creado ya seleccionado -- el cajero no pierde ni el carrito ni el resto de
        los datos que ya habia cargado."""
        dialogo = ClienteFormDialog(self.session, cliente=None, id_usuario=self.id_usuario, parent=self)
        if dialogo.exec() != QDialog.DialogCode.Accepted:
            return
        datos = dialogo.get_data()
        datos["creado_por"] = self.id_usuario
        try:
            nuevo_cliente = create_cliente(self.session, **datos)
        except IntegrityError:
            self.session.rollback()
            MessageBox.warning(
                self,
                "Dato duplicado",
                "El código o la identificación ya están registrados en otro cliente.",
            )
            return
        except ValueError as exc:
            self.session.rollback()
            MessageBox.warning(self, "Dato inválido", str(exc))
            return
        except PermisoDenegadoError:
            self.session.rollback()
            MessageBox.warning(self, "Sin permiso", "No tienes permiso para crear clientes.")
            return
        except Exception:
            self.session.rollback()
            logger.exception("Fallo al crear cliente desde Nueva Factura")
            MessageBox.critical(self, "Error", "No se pudo crear el cliente.")
            return

        # Si ya habia una busqueda tipeada con el debounce pendiente, cancelarla tambien
        # -- mismo motivo que el blockSignals de abajo.
        if hasattr(self, "_timer_busqueda_cliente"):
            self._timer_busqueda_cliente.stop()
        # blockSignals: setText() dispara textChanged -> _filtrar_clientes, que arranca
        # el debounce de 300ms -- sin bloquear, esa busqueda diferida repoblaria el combo
        # (con el placeholder siempre primero) DESPUES de esta seleccion manual y
        # desharia justo lo que se acaba de elegir.
        self.cliente_buscar_input.blockSignals(True)
        self.cliente_buscar_input.setText(nuevo_cliente.nombre_razon_social)
        self.cliente_buscar_input.blockSignals(False)
        self._buscar_clientes(nuevo_cliente.nombre_razon_social)
        indice = self.cliente_combo.findData(nuevo_cliente.id_cliente)
        if indice >= 0:
            self.cliente_combo.setCurrentIndex(indice)

    def _filtrar_clientes(self, texto: str) -> None:
        if not hasattr(self, "_timer_busqueda_cliente"):
            self._timer_busqueda_cliente = QTimer(self)
            self._timer_busqueda_cliente.setSingleShot(True)
            self._timer_busqueda_cliente.timeout.connect(self._buscar_clientes_tras_debounce)
        self._timer_busqueda_cliente.start(DEBOUNCE_BUSQUEDA_MS)

    def _buscar_clientes_tras_debounce(self) -> None:
        texto = self.cliente_buscar_input.text().strip() or None
        # abrir_dropdown solo mientras hay texto tipeado -- abrirlo tambien al borrar el
        # campo de vuelta a vacio (volviendo a la lista completa) seria una sorpresa poco
        # pedida, no una sugerencia util.
        if self.session_factory is None:
            self._buscar_clientes(texto, abrir_dropdown=bool(texto))
            return
        self.cargar_async(
            "clientes",
            _tarea_buscar_clientes,
            partial(self._aplicar_clientes, abrir_dropdown=bool(texto)),
            texto_error="No se pudo buscar clientes.",
            texto_sin_permiso="No tienes permiso para consultar clientes.",
            silencioso=True,  # busqueda mientras se escribe: no enciende la barra de carga
            texto=texto,
            id_usuario=self.id_usuario,
        )

    def _aplicar_clientes(self, clientes: list, abrir_dropdown: bool = False) -> None:
        self._clientes = clientes
        self._poblar_combo_clientes(clientes, abrir_dropdown=abrir_dropdown)

    def _cancelar_busqueda_pendiente(self, clave: str) -> None:
        """Una busqueda sincrona (Enter, cliente nuevo) manda sobre la que iba en vuelo: si esta llegara despues,
        repoblaria el combo y desharia lo que se acaba de elegir."""
        self._estado_carga()["cargas"].pop(clave, None)

    def _on_cliente_buscar_return_pressed(self) -> None:
        if hasattr(self, "_timer_busqueda_cliente"):
            self._timer_busqueda_cliente.stop()
        self._buscar_clientes(self.cliente_buscar_input.text().strip() or None)
        if len(self._clientes) == 1:
            # Enter es una accion explicita e inequivoca del cajero -- a diferencia de
            # tipear (que solo abre sugerencias, ver _filtrar_clientes), un unico
            # resultado tras Enter es seguro de autoseleccionar sin volver a caer en el
            # riesgo de "cliente equivocado" que motivo sacar la preseleccion en
            # _poblar_combo_clientes.
            indice = self.cliente_combo.findData(self._clientes[0].id_cliente)
            if indice >= 0:
                self.cliente_combo.setCurrentIndex(indice)
            self.producto_buscar_input.setFocus()
        elif len(self._clientes) > 1:
            self.cliente_combo.showPopup()

    def _cliente_seleccionado(self):
        id_cliente = self.cliente_combo.currentData()
        return next((c for c in self._clientes if c.id_cliente == id_cliente), None)

    def _on_cliente_cambiado(self) -> None:
        es_credito = self.condicion_combo.currentData() == "credito"
        cliente = self._cliente_seleccionado()
        cliente_tiene_credito = cliente is not None and (cliente.dias_credito or 0) > 0
        self.dias_credito_widget.setVisible(bool(es_credito and cliente_tiene_credito))
        if es_credito and cliente_tiene_credito and cliente is not None:
            # Cada vez que cambia el cliente se vuelve a partir de "usar los
            # configurados" -- no se arrastra un override de un cliente anterior.
            self.lbl_dias_configurados.setText(f"({cliente.dias_credito} días)")
            self.chk_dias_configurados.blockSignals(True)
            self.chk_dias_configurados.setChecked(True)
            self.chk_dias_configurados.blockSignals(False)
            self.dias_credito_custom_input.hide()
            self.lbl_autorizacion_dias.hide()
            self._actualizar_vencimiento_calculado()
        # Asignar automáticamente el vendedor del cliente seleccionado
        cliente_vendedor = getattr(cliente, "vendedor_cliente", None)
        if cliente is not None and cliente_vendedor is not None:
            self.vendedor_combo.blockSignals(True)
            indice = self.vendedor_combo.findData(cliente_vendedor)
            if indice >= 0:
                self.vendedor_combo.setCurrentIndex(indice)
            self.vendedor_combo.blockSignals(False)
        # Deshabilitar el campo de vendedor cuando se selecciona un cliente
        self.vendedor_combo.setEnabled(cliente is None)
        self._actualizar_alerta_credito()

    def _on_toggle_dias_configurados(self, checked: bool) -> None:
        self.dias_credito_custom_input.setVisible(not checked)
        self.lbl_autorizacion_dias.setVisible(not checked)
        if not checked:
            cliente = self._cliente_seleccionado()
            self.dias_credito_custom_input.blockSignals(True)
            self.dias_credito_custom_input.set_value(cliente.dias_credito if cliente else 30)
            self.dias_credito_custom_input.blockSignals(False)
        self._actualizar_vencimiento_calculado()

    def _actualizar_vencimiento_calculado(self) -> None:
        """`vencimiento_input` es siempre un valor derivado (nunca editado a mano, ver
        `_make_card_cabecera`) -- refleja lo que `VentaService.emitir_factura` calculará
        server-side a partir de `cliente.dias_credito` o del override del spinbox."""
        if self.chk_dias_configurados.isChecked():
            cliente = self._cliente_seleccionado()
            dias = cliente.dias_credito if cliente else 0
        else:
            dias = int(self.dias_credito_custom_input.get_value() or 30)
        self.vencimiento_input.setDate(QDate.currentDate().addDays(dias))

    def _actualizar_alerta_credito(self) -> None:
        """Bloqueo visual proactivo (hallazgo #12 del audit de facturacion): antes de que
        el usuario arme todo el carrito y recien se entere del limite de credito al dar
        "Emitir", se avisa apenas el total supera lo disponible. Solo informativo -- el
        backend (VentaService.emitir_factura) vuelve a validar todo de nuevo, pero el
        total usado aca ya incluye IVA (via _total_factura_actual/_calcular_iva, ver
        _cargar_iva_config) para no subestimar cuanto le queda disponible al cliente.

        Tambien es el punto central que habilita/deshabilita btn_emitir: para contado, en
        la pestana "Formas de Pago" (paso final, boton "Facturar") se exige que las
        formas de pago cubran el total -- ver _refrescar_tabla_pagos, que llama esta
        misma funcion. En la pestana "Factura" (paso "Siguiente") no aplica: ese paso
        solo valida cliente/vendedor/items al hacer click, ver _ir_a_formas_de_pago."""
        es_credito = self.condicion_combo.currentData() == "credito"
        es_contado = self.condicion_combo.currentData() == "contado"
        id_cliente = self.cliente_combo.currentData()
        self.lbl_saldo_favor.hide()
        if not es_credito or id_cliente is None:
            self.lbl_alerta_credito.hide()
            if es_contado and self.tabs.currentIndex() == self._idx_tab_pagos:
                self.btn_emitir.setEnabled(self._pagos_cubren_total())
            else:
                self.btn_emitir.setEnabled(True)
            return

        cliente = self._cliente_seleccionado()
        if cliente is not None and (cliente.dias_credito or 0) <= 0:
            self.lbl_alerta_credito.setText(
                f"'{cliente.nombre_razon_social}' no tiene días de crédito configurados: "
                "solo puede facturarse de contado."
            )
            self.lbl_alerta_credito.show()
            self.btn_emitir.setEnabled(False)
            return

        try:
            info = VentaService.consultar_limite_disponible(
                self.session, id_cliente, id_usuario=self.id_usuario, es_bcv=self._factura_es_bcv()
            )
        except (ValueError, PermisoDenegadoError):
            self.lbl_alerta_credito.hide()
            self.btn_emitir.setEnabled(True)
            return

        total_carrito = self._total_factura_actual()
        saldo_aplicable = self._mostrar_saldo_a_favor(info, total_carrito)
        if total_carrito - saldo_aplicable > float(info["disponible"]) + 0.005:
            con_saldo = (
                f" (${total_carrito - saldo_aplicable:,.2f} después de su saldo a favor)" if saldo_aplicable else ""
            )
            self.lbl_alerta_credito.setText(
                f"Este cliente tiene ${float(info['disponible']):,.2f} disponibles de crédito y la "
                f"factura suma ${total_carrito:,.2f}{con_saldo}. No se podrá emitir a crédito."
            )
            self.lbl_alerta_credito.show()
            self.btn_emitir.setEnabled(False)
        else:
            self.lbl_alerta_credito.hide()
            self.btn_emitir.setEnabled(True)

    def _mostrar_saldo_a_favor(self, info: dict, total_carrito: float) -> float:
        """Avisa del saldo a favor que se aplicará al emitir y devuelve cuánto de esta factura quedará cubierto."""
        saldo = float(info.get("saldo_a_favor") or 0)
        if saldo <= 0:
            return 0.0
        notas = "\n".join(f"• {nota['descripcion']}: ${float(nota['saldo']):,.2f}" for nota in info["notas_a_favor"])
        aplicable = min(saldo, total_carrito)
        if total_carrito > 0:
            efecto = (
                f"Al emitir se aplicará automáticamente ${aplicable:,.2f}, empezando por la nota más antigua. "
                f"Quedará por pagar ${total_carrito - aplicable:,.2f}."
            )
        else:
            efecto = "Se aplicará automáticamente al emitir, empezando por la nota más antigua."
        cartera = " BCV" if self._factura_es_bcv() else ""
        self.lbl_saldo_favor.setText(f"Saldo a favor{cartera} del cliente: ${saldo:,.2f}. {efecto}\n{notas}")
        self.lbl_saldo_favor.show()
        return aplicable

    def _pagos_cubren_total(self) -> bool:
        total_pagado = sum(self._convertir_pago_a_usd(pago) for pago in self.pagos)
        return total_pagado + 0.005 >= self._total_factura_actual()

    # ── Vendedor ───────────────────────────────────────────────────────────

    def _cargar_vendedores(self) -> None:
        vendedores = VendedorService.listar(
            self.session,
            id_usuario=self.id_usuario,
            estado_vendedor="ACTIVO",
            por_pagina=LIMITE_CATALOGO,
        )["items"]
        if not vendedores:
            self.vendedor_combo.addItem("Sin vendedores activos")
        for vendedor in vendedores:
            self.vendedor_combo.addItem(vendedor.nombre_vendedor, vendedor.id_vendedor)

        # Precarga el vendedor si quien esta logueado tiene un vinculo directo con uno
        # (Usuario.id_vendedor_usuario, solo se asigna para usuarios con rol VENDEDOR --
        # ver UsuarioService._resolver_vinculo_vendedor): el caso mas comun es que quien
        # factura sea el propio vendedor, y antes tenia que elegirse a mano en cada
        # factura (auditoria UX de facturacion, cajero). No pisa la seleccion si ese
        # vendedor no esta en la lista (inactivo, o el usuario no tiene vinculo).
        usuario_actual = self.session.get(Usuario, self.id_usuario) if self.id_usuario is not None else None
        if usuario_actual is not None and usuario_actual.id_vendedor_usuario is not None:
            indice = self.vendedor_combo.findData(usuario_actual.id_vendedor_usuario)
            if indice >= 0:
                self.vendedor_combo.setCurrentIndex(indice)

    # ── Factura de un pedido ───────────────────────────────────────────────

    def _precargar_pedido(self, pedido: dict) -> None:
        """Deja el formulario con lo del pedido APROBADO que se factura (datos de `PedidoService.datos_para_facturar`)
        y lo bloquea: la factura ES ese pedido, asi que cliente, vendedor, condicion y lineas no se cambian (si el
        cliente quiere otra cosa se rechaza o anula el pedido y se toma uno nuevo). Caja solo completa lo de la
        factura: formas de pago, descuento, vuelto, porcentaje BCV."""
        titulo = f"Facturar pedido {pedido['numero_pedido']}"
        self.setWindowTitle(titulo)
        self.lbl_titulo.setText(titulo)
        self.lbl_subtitulo.setText(
            "Cliente, vendedor y productos son los del pedido: agregue las formas de pago y emita la factura."
        )

        cliente = self.session.get(Cliente, pedido["id_cliente"])
        if cliente is not None:
            self._clientes = [cliente]
            self._poblar_combo_clientes(self._clientes)
            self.cliente_combo.setCurrentIndex(max(self.cliente_combo.findData(cliente.id_cliente), 0))
        # El vendedor del PEDIDO (no el del cliente, que pudo reasignarse): despues del cliente, porque elegirlo
        # reasigna el vendedor del combo. Si hoy esta inactivo no esta en la lista de activos: se agrega para que
        # la factura salga a su nombre y emitir_factura decida.
        indice = self.vendedor_combo.findData(pedido["id_vendedor"])
        if indice < 0:
            self.vendedor_combo.addItem(pedido["vendedor"], pedido["id_vendedor"])
            indice = self.vendedor_combo.findData(pedido["id_vendedor"])
        self.vendedor_combo.setCurrentIndex(indice)
        self.condicion_combo.setCurrentIndex(max(self.condicion_combo.findData(pedido["condicion_pago"]), 0))
        self.observaciones_input.setText(pedido["observaciones"] or "")

        self.items = [self._item_de_pedido(linea) for linea in pedido["lineas"]]
        self._refrescar_tabla_items()

        for campo in (
            self.cliente_combo,
            self.cliente_buscar_input,
            self.btn_nuevo_cliente,
            self.vendedor_combo,
            self.condicion_combo,
            self.producto_buscar_input,
            self.producto_combo,
            self.cantidad_input,
            self.precio_input,
            self.tipo_venta_combo,
            self.btn_agregar_item,
            self.precio_seleccion_combo,
            self.nota_item_input,
        ):
            campo.setEnabled(False)

    def _item_de_pedido(self, linea: dict) -> dict:
        """Una linea del pedido como item del carrito (misma forma que arma `_agregar_item`)."""
        precio = float(linea["precio_unitario"])
        try:
            precio_info = PrecioService.obtener_precio(self.session, linea["id_producto"], id_usuario=self.id_usuario)
        except PermisoDenegadoError:
            precio_info = None
        precio_lista = float(precio_info.precio_1) if precio_info is not None else None
        if precio_lista is not None and linea["tipo_venta"] == "unidad":
            # Mismo criterio que VentaService.emitir_factura: el precio de lista es por caja; por unidad se divide.
            producto = self.session.get(Inventario, linea["id_producto"])
            por_caja = float(producto.cantidad_caja) if producto is not None and producto.cantidad_caja else 0.0
            if por_caja > 1:
                precio_lista /= por_caja
        nombre = f"{linea['codigo']} - {linea['nombre']}" if linea["codigo"] else linea["nombre"]
        return {
            "id_producto": linea["id_producto"],
            "nombre_producto": nombre,
            "cantidad": float(linea["cantidad"]),
            "precio_unitario": precio,
            "precio_base": precio,
            "observaciones_item": linea["descripcion"],
            "precio_lista": precio_lista,
            "tipo_precio_seleccionado": 1,
            "comision": 0.0,
            "tipo_venta": linea["tipo_venta"],
        }

    # ── Condicion de pago ──────────────────────────────────────────────────

    def _toggle_credito(self) -> None:
        es_credito = self.condicion_combo.currentData() == "credito"
        if es_credito and self.pagos:
            # credito no admite pagos al emitir (VentaService.emitir_factura los rechaza) --
            # se descartan las formas de pago que se hayan cargado mientras era contado.
            self.pagos = []
        if es_credito:
            self._id_autorizador_vuelto = None
            self._referencia_vuelto = None
            self.metodo_vuelto_combo.setCurrentIndex(0)
        self.tabs.setTabEnabled(self._idx_tab_pagos, not es_credito)
        # Re-evalua alerta de credito, boton principal y bloque de dias de credito segun la
        # nueva condicion: sin esto, el aviso "no tiene dias de credito" (y el boton
        # deshabilitado) quedaban pegados al volver a Contado.
        self._on_cliente_cambiado()

    def _es_articulo_bcv(self, id_producto: int | None) -> bool:
        """True si el producto esta marcado como Articulo BCV (Inventario, migrations/0079)."""
        if id_producto is None:
            return False
        producto = next((p for p in self._productos if p.id_producto == id_producto), None)
        if producto is None:
            producto = self.session.get(Inventario, id_producto)
        return bool(producto is not None and producto.articulo_bcv)

    def _factura_es_bcv(self) -> bool:
        """Mismo criterio que VentaService.emitir_factura: con porcentaje BCV o con algun articulo BCV, la deuda va
        en la cartera BCV (y solo puede usar saldo a favor BCV)."""
        porcentaje = self.porcentaje_bcv_input.get_value() if self.chk_porcentaje_bcv.isChecked() else None
        return bool(porcentaje and porcentaje > 0) or any(self._es_articulo_bcv(it["id_producto"]) for it in self.items)

    def _porcentaje_bcv_para(self, id_producto: int | None) -> float:
        """Porcentaje BCV que se le aplica a este producto: 0 si no hay porcentaje activo en la factura o si
        es un Articulo BCV, que se factura siempre a su precio guardado."""
        if not self.chk_porcentaje_bcv.isChecked():
            return 0.0
        porcentaje = self.porcentaje_bcv_input.get_value()
        if porcentaje is None or porcentaje <= 0 or self._es_articulo_bcv(id_producto):
            return 0.0
        return float(porcentaje)

    def _toggle_porcentaje_bcv(self) -> None:
        """Muestra/oculta el campo de porcentaje BCV según el checkbox."""
        if self.chk_porcentaje_bcv.isChecked():
            self.porcentaje_bcv_input.show()
            self.porcentaje_bcv_input.setFocus()
        else:
            self.porcentaje_bcv_input.hide()
            self.porcentaje_bcv_input.set_value(None)

        # Actualizar el combo de precios del producto actual
        id_producto = self.producto_combo.currentData()
        if id_producto is not None:
            self._on_producto_cambiado()

        # Recalcular el total de la factura cuando cambia el porcentaje
        self._actualizar_boton_footer()
        self._refrescar_tabla_items()

    def _on_porcentaje_bcv_cambiado(self) -> None:
        """Actualiza los precios en el carrito y en el combo de selección cuando cambia el porcentaje BCV."""
        # Actualizar los precios en el combo de selección de precio
        id_producto = self.producto_combo.currentData()
        if id_producto is not None:
            precio = PrecioService.obtener_precio(self.session, id_producto, id_usuario=self.id_usuario)
            if precio:
                # Actualizar los precios originales
                self._precios_originales = {
                    1: precio.precio_1,
                    2: precio.precio_2,
                    3: precio.precio_3,
                }

                # Actualizar el combo con los nuevos precios con porcentaje
                self.precio_seleccion_combo.blockSignals(True)
                self.precio_seleccion_combo.clear()

                porcentaje_bcv = self._porcentaje_bcv_para(id_producto)
                if porcentaje_bcv > 0:
                    precio_1_mostrar = precio.precio_1 * (1 + porcentaje_bcv / 100)
                    self.precio_seleccion_combo.addItem(f"Precio 1: ${precio_1_mostrar:,.2f}", 1)

                    if precio.precio_2 is not None:
                        precio_2_mostrar = precio.precio_2 * (1 + porcentaje_bcv / 100)
                        self.precio_seleccion_combo.addItem(f"Precio 2: ${precio_2_mostrar:,.2f}", 2)

                    if precio.precio_3 is not None:
                        precio_3_mostrar = precio.precio_3 * (1 + porcentaje_bcv / 100)
                        self.precio_seleccion_combo.addItem(f"Precio 3: ${precio_3_mostrar:,.2f}", 3)
                else:
                    self.precio_seleccion_combo.addItem(f"Precio 1: ${precio.precio_1:,.2f}", 1)

                    if precio.precio_2 is not None:
                        self.precio_seleccion_combo.addItem(f"Precio 2: ${precio.precio_2:,.2f}", 2)

                    if precio.precio_3 is not None:
                        self.precio_seleccion_combo.addItem(f"Precio 3: ${precio.precio_3:,.2f}", 3)

                # Restaurar la selección anterior
                if self.precio_seleccion_combo.count() > 0:
                    self.precio_seleccion_combo.setCurrentIndex(0)

                self.precio_seleccion_combo.blockSignals(False)

                # Recalcular el precio actual basado en la selección
                self._on_precio_seleccion_cambiado()

        # Actualizar los precios de los items en el carrito
        if not self.items:
            return

        # Cada linea con el porcentaje que le corresponde: sin porcentaje activo, o si es un Articulo BCV,
        # vuelve a su precio base original (el guardado).
        for item in self.items:
            precio_base = item.get("precio_base", item["precio_unitario"])
            porcentaje_bcv = self._porcentaje_bcv_para(item["id_producto"])
            item["precio_unitario"] = precio_base * (1 + porcentaje_bcv / 100) if porcentaje_bcv > 0 else precio_base

        self._refrescar_tabla_items()
        self._actualizar_boton_footer()

    # ── Producto: busqueda server-side con debounce ─────────────────────────

    def _cargar_productos(self) -> None:
        self._buscar_productos(None)

    def _buscar_productos(self, texto: str | None) -> None:
        self._cancelar_busqueda_pendiente("productos")
        resultado = ProductoService.buscar(
            self.session,
            texto=texto,
            solo_con_stock=True,
            solo_activos=True,
            por_pagina=LIMITE_CATALOGO,
            id_usuario=self.id_usuario,
        )
        self._productos = resultado["items"]
        anotar_reservado(self.session, self._productos)
        self._poblar_combo_productos(self._productos)

    @staticmethod
    def _unidades_apartadas(producto) -> float:
        """Unidades que pedidos de vendedores tienen apartadas de este producto (0 si no se consulto)."""
        return float(getattr(producto, "cantidad_reservada", 0) or 0)

    def _poblar_combo_productos(self, productos: list) -> None:
        self.producto_combo.blockSignals(True)
        self.producto_combo.clear()
        if not productos:
            self.producto_combo.addItem("Sin resultados")
        for producto in productos:
            apartadas = self._unidades_apartadas(producto)
            # Lo que se puede vender es el stock real MENOS lo apartado por pedidos pendientes (migrations/0100).
            total_unidades = producto.cantidad_unidad
            if apartadas:
                total_unidades = Decimal(str(producto.cantidad_unidad)) - Decimal(str(apartadas))

            # Si tiene los nuevos campos, mostrar información adicional
            stock_info = f"{total_unidades:g} Und"
            if hasattr(producto, "cantidad_caja_total") and producto.cantidad_caja_total:
                cajas = producto.cantidad_caja_total
                if apartadas and producto.cantidad_caja:
                    cajas = int(total_unidades // Decimal(str(producto.cantidad_caja)))
                if cajas > 0:
                    stock_info += f" | {cajas:g} cajas"
            if apartadas:
                stock_info += f" | {apartadas:g} apartadas"

            etiqueta = f"{producto.cod_producto} - {producto.nombre_producto} (stock: {stock_info})"
            if producto.articulo_bcv:
                etiqueta += " · Artículo BCV"
            self.producto_combo.addItem(etiqueta, producto.id_producto)
        self.producto_combo.blockSignals(False)
        self.producto_combo.setEnabled(bool(productos))
        self._on_producto_cambiado()

    def _filtrar_productos(self, texto: str) -> None:
        if not hasattr(self, "_timer_busqueda_producto"):
            self._timer_busqueda_producto = QTimer(self)
            self._timer_busqueda_producto.setSingleShot(True)
            self._timer_busqueda_producto.timeout.connect(self._buscar_productos_tras_debounce)
        self._timer_busqueda_producto.start(DEBOUNCE_BUSQUEDA_MS)

    def _buscar_productos_tras_debounce(self) -> None:
        texto = self.producto_buscar_input.text().strip() or None
        if self.session_factory is None:
            self._buscar_productos(texto)
            return
        self.cargar_async(
            "productos",
            _tarea_buscar_productos,
            self._aplicar_productos,
            texto_error="No se pudo buscar productos.",
            texto_sin_permiso="No tienes permiso para consultar productos.",
            silencioso=True,
            texto=texto,
            id_usuario=self.id_usuario,
        )

    def _aplicar_productos(self, productos: list) -> None:
        self._productos = productos
        self._poblar_combo_productos(productos)

    def _on_producto_buscar_return_pressed(self) -> None:
        if hasattr(self, "_timer_busqueda_producto"):
            self._timer_busqueda_producto.stop()
        self._buscar_productos(self.producto_buscar_input.text().strip() or None)
        if self.producto_combo.currentData() is not None:
            self.cantidad_input.setFocus()
            self.cantidad_input.selectAll()

    def _on_producto_cambiado(self) -> None:
        id_producto = self.producto_combo.currentData()
        self.cantidad_input.set_value(None)
        if id_producto is None:
            self.precio_input.set_value(0)
            self._precio_lista_actual = None
            self.precio_seleccion_combo.blockSignals(True)
            self.precio_seleccion_combo.clear()
            self.precio_seleccion_combo.setEnabled(False)
            self.precio_seleccion_combo.blockSignals(False)
            self.lbl_comision.setVisible(False)
            return
        precio = PrecioService.obtener_precio(self.session, id_producto, id_usuario=self.id_usuario)
        self._precio_lista_actual = float(precio.precio_venta) if precio else None

        # Guardar los precios originales sin porcentaje BCV
        if precio:
            self._precios_originales = {
                1: precio.precio_1,
                2: precio.precio_2,
                3: precio.precio_3,
            }
        else:
            self._precios_originales = {}

        # Poblar el combo de selección de precio
        self.precio_seleccion_combo.blockSignals(True)
        self.precio_seleccion_combo.clear()

        if precio:
            self.precio_seleccion_combo.setEnabled(True)

            # Aplicar porcentaje BCV a los precios si está activo (un Articulo BCV queda con su precio guardado)
            porcentaje_bcv = self._porcentaje_bcv_para(id_producto)

            if porcentaje_bcv > 0:
                precio_1_mostrar = precio.precio_1 * (1 + porcentaje_bcv / 100)
                self.precio_seleccion_combo.addItem(f"Precio 1: ${precio_1_mostrar:,.2f}", 1)

                if precio.precio_2 is not None:
                    precio_2_mostrar = precio.precio_2 * (1 + porcentaje_bcv / 100)
                    self.precio_seleccion_combo.addItem(f"Precio 2: ${precio_2_mostrar:,.2f}", 2)

                if precio.precio_3 is not None:
                    precio_3_mostrar = precio.precio_3 * (1 + porcentaje_bcv / 100)
                    self.precio_seleccion_combo.addItem(f"Precio 3: ${precio_3_mostrar:,.2f}", 3)
            else:
                self.precio_seleccion_combo.addItem(f"Precio 1: ${precio.precio_1:,.2f}", 1)

                if precio.precio_2 is not None:
                    self.precio_seleccion_combo.addItem(f"Precio 2: ${precio.precio_2:,.2f}", 2)

                if precio.precio_3 is not None:
                    self.precio_seleccion_combo.addItem(f"Precio 3: ${precio.precio_3:,.2f}", 3)

            # Por defecto seleccionar Precio 1
            self.precio_seleccion_combo.setCurrentIndex(0)
            self.lbl_comision.setVisible(False)
        else:
            self.precio_seleccion_combo.setEnabled(False)
            self.lbl_comision.setVisible(False)

        self.precio_seleccion_combo.blockSignals(False)

        # Verificar si el producto tiene configuración de caja para habilitar/deshabilitar venta por unidad
        producto_seleccionado = next((p for p in self._productos if p.id_producto == id_producto), None)
        if producto_seleccionado and producto_seleccionado.cantidad_caja and producto_seleccionado.cantidad_caja > 0:
            # Habilitar venta por unidad
            self.tipo_venta_combo.setEnabled(True)
        else:
            # Deshabilitar venta por unidad y forzar bulto
            self.tipo_venta_combo.blockSignals(True)
            self.tipo_venta_combo.setCurrentIndex(0)  # "Bulto"
            self.tipo_venta_combo.setEnabled(False)
            self.tipo_venta_combo.blockSignals(False)

        # Calcular el precio según el tipo de venta actual
        self._on_precio_seleccion_cambiado()

    def _on_precio_seleccion_cambiado(self) -> None:
        """Maneja el cambio de selección de precio y calcula la comisión.

        Considera el tipo de venta actual (unidad o bulto) para calcular el precio
        correcto. Si está en modo unidad, divide el precio del bulto por la cantidad
        de unidades por caja (cantidad_caja).
        """
        id_producto = self.producto_combo.currentData()
        if id_producto is None:
            self.lbl_comision.setVisible(False)
            return

        precio = PrecioService.obtener_precio(self.session, id_producto, id_usuario=self.id_usuario)
        if not precio:
            self.lbl_comision.setVisible(False)
            return

        precio_seleccionado = self.precio_seleccion_combo.currentData()

        # Usar los precios originales (sin porcentaje BCV) para el cálculo
        if precio_seleccionado == 1:
            precio_bulto = self._precios_originales.get(1, precio.precio_1)
        elif precio_seleccionado == 2 and self._precios_originales.get(2) is not None:
            precio_bulto = self._precios_originales.get(2)
        elif precio_seleccionado == 3 and self._precios_originales.get(3) is not None:
            precio_bulto = self._precios_originales.get(3)
        else:
            precio_bulto = self._precios_originales.get(1, precio.precio_1)

        # Obtener el tipo de venta actual
        tipo_venta = self.tipo_venta_combo.currentData()
        producto_seleccionado = next((p for p in self._productos if p.id_producto == id_producto), None)

        # Calcular el precio de facturación según el tipo de venta
        if (
            tipo_venta == "unidad"
            and producto_seleccionado
            and producto_seleccionado.cantidad_caja
            and producto_seleccionado.cantidad_caja > 0
        ):
            # Calcular precio por unidad: precio del bulto / unidades por caja
            cantidad_caja_float = float(producto_seleccionado.cantidad_caja)
            precio_facturar = precio_bulto / cantidad_caja_float
            self.lbl_tipo_precio.setText("(por unidad)")
        else:
            # Precio de bulto (sin división)
            precio_facturar = precio_bulto
            self.lbl_tipo_precio.setText("(por bulto)")

        # Aplicar porcentaje BCV al precio de facturación si está activo (no a un Articulo BCV)
        porcentaje_bcv = self._porcentaje_bcv_para(id_producto)
        if porcentaje_bcv > 0:
            precio_facturar = precio_facturar * (1 + porcentaje_bcv / 100)

        # Actualizar el precio de facturación en el input
        self.precio_input.set_value(precio_facturar)

        # Calcular comisión: Precio 1 - Precio seleccionado (siempre basado en precio de bulto)
        if precio_seleccionado in (2, 3):
            comision = precio.precio_1 - precio_bulto
            if comision > 0:
                self.lbl_comision.setText(f"Comisión: ${comision:,.2f}")
                self.lbl_comision.setVisible(True)
            else:
                self.lbl_comision.setVisible(False)
        else:
            self.lbl_comision.setVisible(False)

    def _on_tipo_venta_cambiado(self) -> None:
        """Maneja el cambio entre venta por bulto y venta por unidad.

        Cuando se selecciona 'unidad', divide el precio seleccionado por la cantidad
        de unidades que contiene la caja para obtener el precio unitario.
        Cuando se selecciona 'bulto', restaura el precio original del bulto.
        """
        tipo_venta = self.tipo_venta_combo.currentData()
        id_producto = self.producto_combo.currentData()

        if id_producto is None:
            return

        producto_seleccionado = next((p for p in self._productos if p.id_producto == id_producto), None)
        if producto_seleccionado is None:
            return

        # Actualizar etiqueta del tipo de precio
        if tipo_venta == "unidad":
            self.lbl_tipo_precio.setText("(por unidad)")
        else:
            self.lbl_tipo_precio.setText("(por bulto)")

        if tipo_venta == "unidad":
            if producto_seleccionado.cantidad_caja and producto_seleccionado.cantidad_caja > 0:
                # Calcular precio por unidad dividiendo el precio seleccionado por las unidades por caja
                precio_info = PrecioService.obtener_precio(self.session, id_producto, id_usuario=self.id_usuario)
                if precio_info:
                    # Obtener el precio actualmente seleccionado del combo
                    precio_seleccionado = self.precio_seleccion_combo.currentData()
                    if precio_seleccionado == 1:
                        precio_bulto = precio_info.precio_1
                    elif precio_seleccionado == 2 and precio_info.precio_2 is not None:
                        precio_bulto = precio_info.precio_2
                    elif precio_seleccionado == 3 and precio_info.precio_3 is not None:
                        precio_bulto = precio_info.precio_3
                    else:
                        precio_bulto = precio_info.precio_1

                    if precio_bulto > 0:
                        # Convertir ambos valores al mismo tipo para la división
                        cantidad_caja_float = float(producto_seleccionado.cantidad_caja)
                        precio_por_unidad = precio_bulto / cantidad_caja_float
                        self.precio_input.set_value(precio_por_unidad)
            else:
                # Si el producto no tiene cantidad_caja configurada, no se puede vender por unidad
                MessageBox.warning(
                    self,
                    "Producto sin configuración de caja",
                    "Este producto no tiene configurada la cantidad de unidades por caja. "
                    "Solo se puede vender por bulto.",
                )
                # Volver a selección por bulto
                self.tipo_venta_combo.blockSignals(True)
                self.tipo_venta_combo.setCurrentIndex(0)  # "Bulto"
                self.tipo_venta_combo.blockSignals(False)
                self.lbl_tipo_precio.setText("(por bulto)")
        elif tipo_venta == "bulto":
            # Restaurar el precio original del bulto según la selección actual
            self._on_precio_seleccion_cambiado()

    # ── Carrito ────────────────────────────────────────────────────────────

    def _agregar_item(self) -> None:
        if self._carrito_bloqueado:  # factura de un pedido: las lineas son las del pedido
            return
        id_producto = self.producto_combo.currentData()
        if id_producto is None:
            MessageBox.warning(self, "Producto requerido", "Seleccione un producto para agregar.")
            return
        cantidad = float(self.cantidad_input.get_value() or 0)
        precio_unitario = float(self.precio_input.get_value() or 0)
        if cantidad <= 0:
            MessageBox.warning(self, "Cantidad inválida", "La cantidad debe ser mayor a cero.")
            return
        if precio_unitario <= 0:
            MessageBox.warning(self, "Precio inválido", "El precio unitario debe ser mayor a cero.")
            return

        # Bloqueo proactivo de stock (hallazgo #5 de la auditoria de facturacion): el
        # stock ya se mostraba en el combo pero no se validaba hasta el submit final --
        # ahora se avisa apenas se intenta agregar mas de lo disponible, sumando lo que
        # ya este en el carrito para el mismo producto (varias lineas del mismo item
        # cuentan juntas). Solo informativo si el producto no esta en self._productos
        # (busqueda vieja/stale) -- el backend (VentaService.emitir_factura) vuelve a
        # validar todo con lock real, esto no lo reemplaza.
        producto_seleccionado = next((p for p in self._productos if p.id_producto == id_producto), None)
        if producto_seleccionado is not None:
            # Obtener el tipo de venta actual
            tipo_venta = self.tipo_venta_combo.currentData()

            # Calcular la cantidad en unidades reales según el tipo de venta
            if (
                tipo_venta == "bulto"
                and producto_seleccionado.cantidad_caja
                and producto_seleccionado.cantidad_caja > 0
            ):
                cantidad_unidades_reales = cantidad * float(producto_seleccionado.cantidad_caja)
            else:
                cantidad_unidades_reales = cantidad

            # Calcular el total de unidades ya en el carrito (considerando tipo de venta de cada item)
            cantidad_en_carrito_unidades = 0.0
            for it in self.items:
                if it["id_producto"] == id_producto:
                    tipo_venta_item = it.get("tipo_venta", "bulto")
                    if (
                        tipo_venta_item == "bulto"
                        and producto_seleccionado.cantidad_caja
                        and producto_seleccionado.cantidad_caja > 0
                    ):
                        cantidad_en_carrito_unidades += it["cantidad"] * float(producto_seleccionado.cantidad_caja)
                    else:
                        cantidad_en_carrito_unidades += it["cantidad"]

            # Disponible = stock real menos lo que pedidos de vendedores tienen apartado (migrations/0100).
            apartadas = self._unidades_apartadas(producto_seleccionado)
            stock_disponible = float(producto_seleccionado.cantidad_unidad) - apartadas
            if cantidad_en_carrito_unidades + cantidad_unidades_reales > stock_disponible:
                MessageBox.warning(
                    self,
                    "Stock insuficiente",
                    f"Stock disponible de '{producto_seleccionado.nombre_producto}': {stock_disponible:,.2f} unidades."
                    + (f" ({apartadas:,.2f} están apartadas por pedidos pendientes.)" if apartadas else "")
                    + (
                        f" Ya tiene {cantidad_en_carrito_unidades:,.2f} unidades en el carrito."
                        if cantidad_en_carrito_unidades > 0
                        else ""
                    )
                    + f" Intenta agregar {cantidad_unidades_reales:,.2f} unidades ({cantidad:,.2f} {tipo_venta}).",
                )
                return

        # El texto del combo incluye el stock ("... (stock: 37 Und)"): el carrito solo lleva
        # codigo y nombre, el stock disponible se ve unicamente al elegir el producto.
        nombre_producto = (
            f"{producto_seleccionado.cod_producto} - {producto_seleccionado.nombre_producto}"
            if producto_seleccionado is not None
            else self.producto_combo.currentText().split(" (stock:")[0]
        )
        nota = self.nota_item_input.text().strip() or None
        precio_lista = self._precio_lista_actual
        precio_unitario = float(self.precio_input.get_value() or 0)

        # Calcular el precio base original (sin porcentaje BCV)
        # Si hay porcentaje BCV aplicado a este producto, dividir para obtener el precio base
        porcentaje_bcv = self._porcentaje_bcv_para(id_producto)
        precio_base = precio_unitario / (1 + porcentaje_bcv / 100) if porcentaje_bcv > 0 else precio_unitario

        # Calcular comisión si se seleccionó Precio 2 o 3
        precio_info = PrecioService.obtener_precio(self.session, id_producto, id_usuario=self.id_usuario)
        tipo_precio_seleccionado = self.precio_seleccion_combo.currentData()
        comision = 0.0

        if precio_info and tipo_precio_seleccionado in (2, 3):
            if tipo_precio_seleccionado == 2 and precio_info.precio_2 is not None:
                comision = precio_info.precio_1 - precio_info.precio_2
            elif tipo_precio_seleccionado == 3 and precio_info.precio_3 is not None:
                comision = precio_info.precio_1 - precio_info.precio_3

        # Obtener el tipo de venta actual
        tipo_venta = self.tipo_venta_combo.currentData()

        # Misma linea que una ya agregada (mismo producto, precio, nota y tipo de venta): suma cantidad en
        # vez de crear una fila duplicada. Si el precio, la nota o el tipo de venta difieren, se agrega como
        # linea separada -- puede ser una venta legitima del mismo producto a dos precios/tipos distintos
        # en la misma factura (ej. promo + regular, bulto + unidad).
        existente = next(
            (
                it
                for it in self.items
                if it["id_producto"] == id_producto
                and abs(it["precio_unitario"] - precio_unitario) < 0.0001
                and it["observaciones_item"] == nota
                and it.get("tipo_precio_seleccionado") == tipo_precio_seleccionado
                and it.get("tipo_venta") == tipo_venta
            ),
            None,
        )
        if existente is not None:
            existente["cantidad"] += cantidad
            existente["comision"] += comision
            fila_afectada = self.items.index(existente)
        else:
            fila_afectada = len(self.items)
            self.items.append(
                {
                    "id_producto": id_producto,
                    "nombre_producto": nombre_producto,
                    "cantidad": cantidad,
                    "precio_unitario": precio_unitario,
                    "precio_base": precio_base,
                    "observaciones_item": nota,
                    "precio_lista": precio_lista,
                    "tipo_precio_seleccionado": tipo_precio_seleccionado,
                    "comision": comision,
                    "tipo_venta": tipo_venta,
                }
            )
        self._refrescar_tabla_items()
        # Confirma sin ventanas que la linea entro (o que se sumo a una existente) y que el total cambio.
        destello_fila(self.tabla_items, fila_afectada)
        destello(self.lbl_total)
        self.producto_buscar_input.clear()
        self.nota_item_input.clear()
        # Reinicia cantidad, precio y selector de precio (Precio 1 por defecto) para el producto
        # que sigue seleccionado. Antes se vaciaba el selector: si se volvia a agregar el MISMO
        # producto, la nueva linea llevaba tipo_precio_seleccionado=None contra el 1 de la ya
        # agregada, no coincidian y se creaba una fila duplicada en vez de sumar cantidad.
        self._on_producto_cambiado()
        # Vuelve el foco a la busqueda para el siguiente item sin tocar el mouse --
        # cierra el ciclo escaneo/tipeo -> agregar -> escaneo/tipeo (auditoria UX de
        # facturacion, cajero). Se difiere un tick porque cuando el alta viene de Enter
        # en cantidad/precio, NumericLineEdit.keyPressEvent mueve el foco al siguiente
        # widget del tab-order DESPUES de emitir returnPressed -- sin el singleShot ese
        # avance automatico pisaria el enfoque en la busqueda. Va por metodo propio y no
        # por el bound method del widget: si el dialogo ya se destruyo cuando el tick
        # dispara (teardown de un test procesando eventos), setFocus sobre un objeto C++
        # muerto es fatal -- aqui se sale limpio.
        QTimer.singleShot(0, self._enfocar_busqueda_diferido)

    def _enfocar_busqueda_diferido(self) -> None:
        try:
            busqueda = self.producto_buscar_input
        except RuntimeError:
            return
        if Shiboken.isValid(busqueda):
            busqueda.setFocus()

    def eventFilter(self, obj: QObject, event: QEvent) -> bool:
        # Enter con el foco en el boton "Agregar": agrega el item seleccionado en los
        # campos (mismo efecto que returnPressed en cantidad/precio/nota) y el foco
        # vuelve solo a la barra de busqueda via _agregar_item.
        if (
            obj is self.btn_agregar_item
            and event.type() == QEvent.Type.KeyPress
            and event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter)
        ):
            self._agregar_item()
            return True
        return super().eventFilter(obj, event)

    def _quitar_item(self, indice: int) -> None:
        if self._carrito_bloqueado:
            return
        del self.items[indice]
        self._refrescar_tabla_items()

    def _refrescar_tabla_items(self) -> None:
        self.tabla_items.setRowCount(len(self.items))
        total = 0.0
        for fila, item in enumerate(self.items):
            subtotal = item["cantidad"] * item["precio_unitario"]
            total += subtotal

            item_nombre = QTableWidgetItem(item["nombre_producto"])
            if item["observaciones_item"]:
                item_nombre.setToolTip(item["observaciones_item"])
            self.tabla_items.setItem(fila, 0, item_nombre)

            # Mostrar cantidad con indicador de tipo de venta
            tipo_venta = item.get("tipo_venta", "bulto")
            tipo_venta_label = "u" if tipo_venta == "unidad" else "bulto"
            item_cant = QTableWidgetItem(f"{item['cantidad']:,.2f} {tipo_venta_label}")
            item_cant.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            self.tabla_items.setItem(fila, 1, item_cant)
            item_precio = QTableWidgetItem(f"${item['precio_unitario']:,.2f}")
            item_precio.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            precio_lista = self._precio_lista_del_item(item)
            if precio_lista is not None and item["precio_unitario"] < precio_lista:
                item_precio.setForeground(Qt.GlobalColor.red)
                item_precio.setToolTip(f"Precio de lista: ${precio_lista:,.2f} -- requiere autorizacion")
            self.tabla_items.setItem(fila, 2, item_precio)
            item_subtotal = QTableWidgetItem(f"${subtotal:,.2f}")
            item_subtotal.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            self.tabla_items.setItem(fila, 3, item_subtotal)

            if self._carrito_bloqueado:
                continue  # factura de un pedido: las lineas no se quitan
            btn_quitar = QPushButton()
            btn_quitar.setObjectName("BtnQuitarIcono")
            btn_quitar.setIcon(qta.icon("fa5s.trash-alt", color=COLOR_DANGER))
            btn_quitar.setIconSize(QSize(14, 14))
            btn_quitar.setFixedSize(26, 26)
            btn_quitar.setCursor(Qt.CursorShape.PointingHandCursor)
            btn_quitar.setToolTip("Quitar de la factura")
            btn_quitar.clicked.connect(lambda checked, i=fila: self._quitar_item(i))
            self.tabla_items.setCellWidget(fila, 4, btn_quitar)

        # setCellWidget() no ajusta la altura de fila sola (a diferencia de un
        # QTableWidgetItem de texto, cuyo sizeHint si participa del calculo automatico) --
        # sin este resize, un widget mas alto que la fila calculada a partir de las demas
        # columnas queda recortado. Reportado por el usuario: el icono de papelera se veia
        # cortado a la mitad tras sacarle el borde/fondo al boton (2026-09-09).
        self.tabla_items.resizeRowsToContents()

        descuento = float(self.descuento_input.get_value() or 0)
        subtotal_con_descuento = max(total - descuento, 0.0)
        monto_iva = self._calcular_iva(subtotal_con_descuento)
        if descuento > 0 or monto_iva > 0:
            partes = [f"Total: ${total:,.2f}"]
            if descuento > 0:
                partes.append(f"− ${descuento:,.2f}")
            if monto_iva > 0:
                partes.append(f"+ ${monto_iva:,.2f} IVA")
            self.lbl_total.setText(" ".join(partes) + f" = ${subtotal_con_descuento + monto_iva:,.2f}")
        else:
            self.lbl_total.setText(f"Total: ${total:,.2f}")

        # El total de la factura (carrito - descuento + IVA) es justo lo que la pestana de
        # Formas de Pago necesita mostrar como "Total factura" -- sin este refresco
        # quedaba congelado en $0.00 (el valor al construir el dialogo, antes de agregar
        # ningun producto).
        self._refrescar_tabla_pagos()

    # ── Validación / datos ────────────────────────────────────────────────

    def _precio_lista_del_item(self, item: dict) -> float | None:
        """Precio de lista del item en la misma unidad en que se vende: por unidad es el
        precio del bulto dividido entre las unidades de la caja -- el mismo calculo que
        hace el servicio al validar precio bajo lista (ventas.py) y el que usa la UI al
        elegir "Unidad". `item["precio_lista"]` guarda siempre el precio de lista del
        bulto (lo necesita _precio_de_lista_vigente al restaurar un pedido)."""
        precio_lista = item.get("precio_lista")
        if precio_lista is None:
            return None
        if item.get("tipo_venta") == "unidad":
            producto = next((p for p in self._productos if p.id_producto == item["id_producto"]), None)
            unidades = float(producto.cantidad_caja or 0) if producto is not None else 0.0
            if unidades > 1:
                precio_lista = precio_lista / unidades
        return precio_lista

    def _requiere_autorizacion_descuento(self) -> bool:
        hay_precio_bajo_lista = any(
            self._precio_lista_del_item(it) is not None and it["precio_unitario"] < self._precio_lista_del_item(it)
            for it in self.items
        )
        return hay_precio_bajo_lista or (self.descuento_input.get_value() or 0) > 0

    def _validar_datos_basicos(self) -> bool:
        """Cliente/vendedor/carrito -- lo mismo que valida el paso "Siguiente" antes de
        pasar a formas de pago, y lo primero que vuelve a validar "Facturar" (el carrito
        pudo cambiar mientras el usuario estaba en la otra pestana)."""
        if self.cliente_combo.currentData() is None:
            MessageBox.warning(self, "Cliente requerido", "Seleccione un cliente para la factura.")
            return False
        if self.vendedor_combo.currentData() is None:
            MessageBox.warning(self, "Vendedor requerido", "Seleccione el vendedor de esta factura.")
            return False
        if not self.items:
            MessageBox.warning(self, "Factura vacía", "Agregue al menos un producto a la factura.")
            return False
        return True

    def _en_paso_siguiente(self) -> bool:
        """Contado tiene dos pasos (Factura -> Formas de Pago); credito emite directo
        desde la unica pestana habilitada. Determina si el boton principal debe decir
        "Siguiente" (solo avanza de pestana) o "Facturar" (emite de verdad)."""
        es_contado = self.condicion_combo.currentData() == "contado"
        return es_contado and self.tabs.currentIndex() != self._idx_tab_pagos

    def _actualizar_boton_footer(self) -> None:
        if self._en_paso_siguiente():
            self.btn_emitir.setText("Siguiente")
            self.btn_emitir.setIcon(qta.icon("fa5s.arrow-right", color="#FFFFFF"))
        else:
            self.btn_emitir.setText("Facturar")
            self.btn_emitir.setIcon(qta.icon("fa5s.check", color="#FFFFFF"))

    def _ajustar_alto_a_pestana_activa(self, index: int) -> None:
        """QTabWidget toma como alto minimo el de su pestana MAS alta (Factura: cabecera +
        carrito), asi que en pantallas chicas la pestana de pagos -- que cabe de sobra --
        heredaba ese alto y el dialogo mostraba scroll igual. Las pestanas ocultas pasan a
        QSizePolicy.Ignored para que solo cuente la activa; con muchas formas de pago el
        que hace scroll es tabla_pagos, no el dialogo."""
        for i in range(self.tabs.count()):
            politica = QSizePolicy.Policy.Preferred if i == index else QSizePolicy.Policy.Ignored
            self.tabs.widget(i).setSizePolicy(politica, politica)
        self.tabs.updateGeometry()

    def _on_tab_cambiada(self, index: int) -> None:
        self._ajustar_alto_a_pestana_activa(index)
        self.resumen_pagos.setVisible(index == self._idx_tab_pagos)
        self._actualizar_boton_footer()
        self._actualizar_alerta_credito()

    def _on_click_boton_principal(self) -> None:
        if self._en_paso_siguiente():
            self._ir_a_formas_de_pago()
        else:
            self._validar_y_aceptar()

    def _ir_a_formas_de_pago(self) -> None:
        if not self._validar_datos_basicos():
            return
        self.tabs.setCurrentIndex(self._idx_tab_pagos)

    def _validar_y_aceptar(self) -> None:
        if not self._validar_datos_basicos():
            return
        es_contado = self.condicion_combo.currentData() == "contado"
        es_credito = self.condicion_combo.currentData() == "credito"
        if es_contado and not self.pagos:
            self.tabs.setCurrentIndex(self._idx_tab_pagos)
            MessageBox.warning(
                self,
                "Forma de pago requerida",
                "Agregue al menos una forma de pago para facturar de contado.",
            )
            return
        if es_contado and not self._pagos_cubren_total():
            self.tabs.setCurrentIndex(self._idx_tab_pagos)
            MessageBox.warning(
                self,
                "Pago incompleto",
                "Las formas de pago agregadas no cubren el total de la factura.",
            )
            return

        self._id_autorizador_descuento = None
        self._motivo_descuento = None
        if self._requiere_autorizacion_descuento():
            mensaje = (
                "Esta factura tiene un item por debajo del precio de lista y/o un "
                "descuento manual. Un supervisor debe autorizarla."
            )
            dialogo = AutorizacionDialog(
                self.session,
                recurso="descuentos",
                accion="crear",
                mensaje=mensaje,
                titulo="Autorización de descuento requerida",
                motivo_label="Motivo del descuento",
                motivo_max_length=255,
                parent=self,
            )
            if dialogo.exec() != QDialog.DialogCode.Accepted or dialogo.usuario_autorizador is None:
                return
            self._id_autorizador_descuento = dialogo.usuario_autorizador.id_usuario
            self._motivo_descuento = dialogo.motivo

        self._id_autorizador_dias_credito = None
        self._motivo_dias_credito = None
        if es_credito and not self.chk_dias_configurados.isChecked():
            mensaje = (
                "Esta factura usa días de crédito distintos a los configurados para el "
                "cliente. Un supervisor debe autorizarla."
            )
            dialogo = AutorizacionDialog(
                self.session,
                recurso="creditos",
                accion="crear",
                mensaje=mensaje,
                titulo="Autorización de días de crédito requerida",
                motivo_label="Motivo del cambio de días de crédito",
                motivo_max_length=255,
                parent=self,
            )
            if dialogo.exec() != QDialog.DialogCode.Accepted or dialogo.usuario_autorizador is None:
                return
            self._id_autorizador_dias_credito = dialogo.usuario_autorizador.id_usuario
            self._motivo_dias_credito = dialogo.motivo

        self._id_autorizador_facturas_vencidas = None
        self._motivo_facturas_vencidas = None
        if es_credito:
            id_cliente = self.cliente_combo.currentData()
            facturas_vencidas = (
                VentaService.facturas_vencidas_cliente(self.session, id_cliente) if id_cliente is not None else 0
            )
            if facturas_vencidas > 0:
                mensaje = (
                    f"Este cliente tiene {facturas_vencidas} factura"
                    f"{'s' if facturas_vencidas != 1 else ''} vencida"
                    f"{'s' if facturas_vencidas != 1 else ''} con saldo pendiente. "
                    "Un supervisor debe autorizar la venta a crédito."
                )
                dialogo = AutorizacionDialog(
                    self.session,
                    recurso="facturas_vencidas",
                    accion="crear",
                    mensaje=mensaje,
                    titulo="Autorización por facturas vencidas requerida",
                    motivo_label="Motivo de la autorización",
                    motivo_max_length=255,
                    parent=self,
                )
                if dialogo.exec() != QDialog.DialogCode.Accepted or dialogo.usuario_autorizador is None:
                    return
                self._id_autorizador_facturas_vencidas = dialogo.usuario_autorizador.id_usuario
                self._motivo_facturas_vencidas = dialogo.motivo

        self._id_autorizador_vuelto = None
        self._referencia_vuelto = None
        if es_contado:
            monto_vuelto = max(
                sum(self._convertir_pago_a_usd(p) for p in self.pagos) - self._total_factura_actual(),
                0.0,
            )
            if monto_vuelto > 0.005:
                metodo_vuelto = self.metodo_vuelto_combo.currentData()
                origen_vuelto = self.origen_vuelto_combo.currentData()
                if origen_vuelto is None:
                    self.tabs.setCurrentIndex(self._idx_tab_pagos)
                    MessageBox.warning(
                        self,
                        "Origen de vuelto requerido",
                        "No hay caja abierta ni cuenta bancaria activa disponible para el vuelto.",
                    )
                    return
                if metodo_vuelto != "efectivo":
                    mensaje = (
                        f"Esta factura tiene un vuelto de ${monto_vuelto:,.2f} por "
                        f"{'pago móvil' if metodo_vuelto == 'pago_movil' else 'transferencia'}. "
                        "Un supervisor debe autorizarlo e indicar la referencia bancaria."
                    )
                    dialogo = AutorizacionDialog(
                        self.session,
                        recurso="vueltos_bancarios",
                        accion="crear",
                        mensaje=mensaje,
                        titulo="Autorización de vuelto bancario requerida",
                        motivo_label="Número de referencia bancaria",
                        motivo_min_length=4,
                        motivo_max_length=50,
                        parent=self,
                    )
                    if dialogo.exec() != QDialog.DialogCode.Accepted or dialogo.usuario_autorizador is None:
                        return
                    self._id_autorizador_vuelto = dialogo.usuario_autorizador.id_usuario
                    self._referencia_vuelto = dialogo.motivo

        # Se emite ACA, no en el caller (ver self.factura_emitida) -- si emitir_factura
        # falla (una condicion cambio mientras se armaba la factura: stock consumido por
        # otra venta, limite de credito ya copado, etc.) el dialogo se queda abierto con
        # todo lo cargado intacto en vez de perderse. Corre en un QThread real
        # (_tarea_emitir_factura, con su propia sesion via SessionLocal) para no
        # bloquear el resto de la ventana (hallazgo 2.5/#7 de la auditoria de
        # facturacion) -- antes solo se deshabilitaba el boton y se ponia un
        # WaitCursor, que evitaba el doble-click pero no el freeze real.
        self._iniciar_emision_ui()
        self._worker_emitir = QueryWorker(
            SessionLocal,
            _tarea_emitir_factura,
            id_usuario=self.id_usuario,
            **self.get_data(),
        )
        self._worker_emitir.resultado.connect(self._on_resultado_emitir_factura)
        self._worker_emitir.error.connect(self._on_error_emitir_factura)
        self._worker_emitir.start()

    def _iniciar_emision_ui(self) -> None:
        self._emitiendo_factura = True
        ocupar_boton(self.btn_emitir, color="#FFFFFF")
        self.btn_cancelar.setEnabled(False)
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)

    def _finalizar_emision_ui(self) -> None:
        self._emitiendo_factura = False
        QApplication.restoreOverrideCursor()
        liberar_boton(self.btn_emitir)
        self.btn_cancelar.setEnabled(True)

    def _on_resultado_emitir_factura(self, resultado: dict) -> None:
        self._finalizar_emision_ui()
        if resultado["ok"]:
            self.factura_emitida = resultado["factura"]
            self.id_factura_emitida = resultado.get("id_factura")
            self.numero_factura_emitida = resultado.get("numero_factura")
            self.aviso_saldo_favor = resultado.get("aviso_saldo_favor", "")
            self.accept()
        else:
            MessageBox.warning(self, resultado["titulo"], resultado["mensaje"])

    def _on_error_emitir_factura(self, _mensaje: str) -> None:
        # QueryWorker.run() ya logueo la excepcion completa (logger.exception) antes de
        # emitir esta señal -- aca solo queda avisarle al usuario, sin exponerle detalle
        # tecnico crudo (mismo criterio que el except Exception generico de antes).
        self._finalizar_emision_ui()
        MessageBox.critical(self, "Error", "No se pudo emitir la factura.")

    def done(self, result: int) -> None:
        # QDialog.done() es el funnel comun de accept()/reject()/closeEvent() -- tanto el
        # boton Cancelar, Esc como la X de la ventana terminan aqui. Si se sale con
        # productos en el carrito (y no es una emision exitosa en curso), se pregunta si
        # se mantiene el pedido: Si lo guarda para restaurarlo en la proxima apertura;
        # No lo descarta. En ambos casos el dialogo se cierra.
        # La factura de un pedido no toca el carrito guardado: sus lineas son las del pedido.
        if self.pedido is not None:
            super().done(result)
            return
        if (
            result == QDialog.DialogCode.Rejected
            and not getattr(self, "_emitiendo_factura", False)
            and self.factura_emitida is None
            and self.items
        ):
            if confirmar_operacion(
                self,
                Resumen(
                    "Pedido en curso",
                    "Mantener pedido",
                    icono="fa5s.shopping-cart",
                    mensaje="¿Desea mantener el pedido?",
                    cancelar="Descartar",
                    enter_confirma=True,  # lo seguro es conservar lo que ya se cargo
                ),
            ):
                FacturaFormDialog._pedido_guardado = (self.id_usuario, [dict(it) for it in self.items])
            else:
                FacturaFormDialog._pedido_guardado = None
        elif result == QDialog.DialogCode.Accepted:
            # Factura emitida: el carrito ya no es un "pedido en curso" -- no debe
            # restaurarse en la proxima apertura.
            FacturaFormDialog._pedido_guardado = None
        super().done(result)

    def reject(self) -> None:
        if getattr(self, "_emitiendo_factura", False):
            return
        super().reject()

    def closeEvent(self, event) -> None:
        if getattr(self, "_emitiendo_factura", False):
            event.ignore()
            return
        super().closeEvent(event)

    def get_data(self) -> dict:
        es_credito = self.condicion_combo.currentData() == "credito"
        usar_dias_configurados = self.chk_dias_configurados.isChecked()
        # El vuelto solo aplica a contado y solo cuando efectivamente sobra algo --
        # VentaService.emitir_factura() rechaza metodo_vuelto si monto_vuelto es 0 (ver
        # migrations/0026_vuelto_factura.sql / _validar_y_aceptar), asi que estas claves
        # deben quedar todas en None para el caso comun (pago exacto, sin vuelto).
        monto_vuelto = (
            max(
                sum(self._convertir_pago_a_usd(p) for p in self.pagos) - self._total_factura_actual(),
                0.0,
            )
            if not es_credito
            else 0.0
        )
        hay_vuelto = monto_vuelto > 0.005
        metodo_vuelto = self.metodo_vuelto_combo.currentData() if hay_vuelto else None
        origen_vuelto = self.origen_vuelto_combo.currentData() if hay_vuelto else None

        # Porcentaje BCV
        porcentaje_bcv = self.porcentaje_bcv_input.get_value() if self.chk_porcentaje_bcv.isChecked() else None

        datos = {
            "id_cliente": self.cliente_combo.currentData(),
            "id_vendedor": self.vendedor_combo.currentData(),
            "condicion_pago": self.condicion_combo.currentData(),
            # fecha_vencimiento queda en None: VentaService.emitir_factura() la calcula a
            # partir de dias_credito_personalizados/cliente.dias_credito -- es la unica
            # fuente de verdad, evita divergencias de fecha entre UI y servidor.
            "fecha_vencimiento": None,
            "observaciones": self.observaciones_input.text().strip() or None,
            "monto_descuento": self.descuento_input.get_value(),
            "motivo_descuento": self._motivo_descuento,
            "id_autorizador_descuento": self._id_autorizador_descuento,
            "dias_credito_personalizados": (
                int(self.dias_credito_custom_input.get_value() or 30)
                if es_credito and not usar_dias_configurados
                else None
            ),
            "motivo_dias_credito": self._motivo_dias_credito,
            "id_autorizador_dias_credito": self._id_autorizador_dias_credito,
            "motivo_facturas_vencidas": self._motivo_facturas_vencidas,
            "id_autorizador_facturas_vencidas": self._id_autorizador_facturas_vencidas,
            "metodo_vuelto": metodo_vuelto,
            "id_caja_vuelto": (origen_vuelto[1] if origen_vuelto and metodo_vuelto == "efectivo" else None),
            "id_cuenta_bancaria_vuelto": (origen_vuelto[1] if origen_vuelto and metodo_vuelto != "efectivo" else None),
            "referencia_vuelto": self._referencia_vuelto if hay_vuelto else None,
            "id_autorizador_vuelto": (self._id_autorizador_vuelto if hay_vuelto else None),
            "pagos": self.pagos if not es_credito else [],
            "porcentaje_bcv": porcentaje_bcv,
            "items": [
                {
                    "id_producto": it["id_producto"],
                    "cantidad": it["cantidad"],
                    "precio_unitario": it["precio_unitario"],
                    "precio_base": it.get("precio_base", it["precio_unitario"]),
                    "observaciones": it["observaciones_item"],
                    "tipo_venta": it.get("tipo_venta"),
                }
                for it in self.items
            ],
        }
        if self.id_pedido is not None:
            # La factura cierra el pedido en su misma transaccion (VentaService.emitir_factura(id_pedido=...)).
            datos["id_pedido"] = self.id_pedido
        return datos
