"""Las operaciones criticas (cobros, pagos, notas de credito, movimientos manuales, devoluciones y permisos) muestran
un resumen y piden confirmacion: si se cancela, no se registra nada."""

from datetime import datetime
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from PySide6.QtCore import QRect, Qt
from PySide6.QtWidgets import QDialog, QFrame, QLabel

import app.ui.aplicar_nota_credito_dialog as nc_cliente
import app.ui.cajas_panel as cajas
import app.ui.comisiones_panel as comisiones
import app.ui.cuentas_por_cobrar_bcv_panel as bcv
import app.ui.cuentas_por_cobrar_panel as cxc
import app.ui.cuentas_por_pagar_panel as cxp
import app.ui.facturacion_panel as facturacion
import app.ui.notas_credito_proveedor_dialog as nc_proveedor
import app.ui.roles_permisos_panel as rpp
from app.ui import confirmacion, pantalla, referencia_duplicada
from app.ui.confirmacion import CambioDeSaldo, DialogoConfirmacion, Resumen, Tabla
from app.ui.styles import SCROLLBAR_QSS
from tests.ui.test_abono_general_tasa import (  # noqa: F401 (fixtures)
    _con_deuda,
    _elegir_metodo,
    dialogo,
    pago_unico,
)
from tests.ui.test_aplicar_nota_credito_dialog import _factura, _nota
from tests.ui.test_compras_ui import (
    _crear_compra_desde_oc_dialogo,
    _crear_devolucion_dialogo,
    _crear_recepcion_dialogo,
    _escribir_y_perder_foco,
    compras_mod,
)
from tests.ui.test_cuentas_por_pagar_panel import _crear_cuenta as _cuenta_por_pagar
from tests.ui.test_notas_credito_proveedor_dialog import _nota as _nota_proveedor


@pytest.fixture()
def cancelar(monkeypatch, qtbot):
    """Quien opera cancela la confirmacion. Devuelve lo que se le mostro: el texto de cada ventana."""
    mostrado = []

    def responder(parent, resumen):
        mostrado.append(_texto_en_pantalla(qtbot, resumen))
        return False

    monkeypatch.setattr(confirmacion, "_preguntar", responder)
    return mostrado


def _texto_en_pantalla(qtbot, resumen) -> str:
    """Todo lo que se lee en la ventana, una etiqueta por linea."""
    ventana = DialogoConfirmacion(resumen)
    qtbot.addWidget(ventana)
    return "\n".join(etiqueta.text() for etiqueta in ventana.findChildren(QLabel) if etiqueta.text())


def _espia(monkeypatch, objetivo, nombre):
    servicio = MagicMock()
    monkeypatch.setattr(objetivo, nombre, servicio)
    return servicio


def _resumen(**extra) -> Resumen:
    return Resumen("Confirmar cobro", "Registrar cobro", **extra)


def test_se_ve_a_quien_afecta_y_se_omiten_los_datos_vacios(qtbot):
    resumen = _resumen(subtitulo="Ana", datos=[("Referencia", ""), ("Caja", None), ("Movimientos", 0)])

    texto = _texto_en_pantalla(qtbot, resumen)

    assert "Confirmar cobro\nAna" in texto and "Movimientos\n0" in texto
    assert "Referencia" not in texto and "Caja" not in texto


@pytest.mark.parametrize("aviso", ["", "No se puede deshacer."])
def test_la_advertencia_solo_aparece_si_la_pantalla_la_define(qtbot, aviso):
    ventana = DialogoConfirmacion(_resumen(aviso=aviso))
    qtbot.addWidget(ventana)

    assert (ventana.findChild(QFrame, "ConfirmacionAviso") is not None) is bool(aviso)
    assert aviso in _texto_en_pantalla(qtbot, _resumen(aviso=aviso))


def test_cancelar_es_el_boton_por_defecto_y_el_otro_dice_lo_que_va_a_pasar(qtbot):
    ventana = DialogoConfirmacion(_resumen())
    qtbot.addWidget(ventana)

    assert ventana.btn_cancelar.isDefault() and not ventana.btn_confirmar.isDefault()
    assert ventana.btn_confirmar.text().strip() == "Registrar cobro"


def test_enter_no_confirma_una_operacion_critica(qtbot):
    ventana = DialogoConfirmacion(_resumen())
    qtbot.addWidget(ventana)
    ventana.show()
    qtbot.waitExposed(ventana)

    qtbot.keyClick(ventana, Qt.Key.Key_Return)

    assert ventana.result() == QDialog.DialogCode.Rejected and not ventana.isVisible()


def test_el_boton_de_la_accion_confirma(qtbot):
    ventana = DialogoConfirmacion(_resumen())
    qtbot.addWidget(ventana)

    ventana.btn_confirmar.click()

    assert ventana.result() == QDialog.DialogCode.Accepted


@pytest.mark.parametrize("aviso", ["", "No se puede deshacer."])
def test_la_ventana_crece_hasta_mostrar_todo_sin_barra_de_desplazamiento(qtbot, monkeypatch, aviso):
    # La pantalla virtual de los tests es de 800x600: aqui se prueba una donde todo cabe.
    monkeypatch.setattr(pantalla, "geometria_disponible", lambda widget=None: QRect(0, 0, 1920, 1080))
    frase = "Lo que el cliente haya pagado queda como nota de credito a su favor y puede usarlo despues. " * 2
    ventana = DialogoConfirmacion(
        _resumen(
            datos=[("Total", "$800.00"), ("Motivo", "Error de carga")],
            efectos=[("fa5s.undo", frase)] * 3,
            aviso=aviso,
        )
    )
    qtbot.addWidget(ventana)

    ventana.show()
    qtbot.waitExposed(ventana)

    cuerpo = ventana.cuerpo_desplazable
    qtbot.waitUntil(lambda: cuerpo.verticalScrollBar().maximum() == 0, timeout=3000)
    # Y tampoco sobra: el contenido no queda estirado.
    assert cuerpo.viewport().height() - cuerpo.widget().layout().totalHeightForWidth(cuerpo.viewport().width()) <= 4


def test_en_una_pantalla_baja_se_desplaza_con_la_barra_de_la_app_sin_esconder_aviso_ni_botones(qtbot, monkeypatch):
    monkeypatch.setattr(pantalla, "geometria_disponible", lambda widget=None: QRect(0, 0, 1366, 420))
    datos = [(f"Dato {n}", n) for n in range(1, 15)]
    ventana = DialogoConfirmacion(_resumen(datos=datos, aviso="No se puede deshacer."))
    qtbot.addWidget(ventana)

    ventana.show()
    qtbot.waitExposed(ventana)

    qtbot.waitUntil(lambda: ventana.cuerpo_desplazable.verticalScrollBar().maximum() > 0, timeout=3000)
    assert SCROLLBAR_QSS in ventana.styleSheet()
    assert ventana.height() <= 420
    assert ventana.rect().contains(ventana.btn_confirmar.geometry())
    aviso = ventana.findChild(QFrame, "ConfirmacionAviso")
    assert not ventana.cuerpo_desplazable.isAncestorOf(aviso) and ventana.rect().contains(aviso.geometry())


def test_solo_cuando_aceptar_es_lo_seguro_enter_confirma(qtbot):
    ventana = DialogoConfirmacion(_resumen(cancelar="Descartar", enter_confirma=True))
    qtbot.addWidget(ventana)

    assert ventana.btn_confirmar.isDefault() and ventana.btn_cancelar.text() == "Descartar"


def test_un_nombre_con_etiquetas_se_muestra_tal_cual(qtbot):
    ventana = DialogoConfirmacion(_resumen(subtitulo="<b>Ana</b>", datos=[("Motivo", "<i>x</i>")]))
    qtbot.addWidget(ventana)

    assert all(e.textFormat() == Qt.TextFormat.PlainText for e in ventana.findChildren(QLabel) if e.text())


@pytest.mark.parametrize(
    "monto,excedente_a_favor,esperado",
    [
        ("500", False, ("Saldo que quedará", Decimal("300"))),
        ("800", False, ("Saldo que quedará", Decimal("0"))),
        ("900", True, ("Quedará a favor", Decimal("100"))),
        ("900", False, ("Excede el saldo en", Decimal("100"))),
    ],
)
def test_la_fila_de_saldo_dice_cuanto_quedara(monto, excedente_a_favor, esperado):
    saldo = CambioDeSaldo("Saldo", Decimal("800"), "Este cobro", Decimal(monto), excedente_a_favor)

    assert saldo.resultado() == esperado


def test_una_tabla_larga_se_recorta_y_dice_cuantas_lineas_faltan(qtbot):
    filas = [(f"Producto {n}", "1.00") for n in range(11)]

    texto = _texto_en_pantalla(qtbot, _resumen(tabla=Tabla(("Producto", "Cant."), filas)))

    assert "Producto 7" in texto and "Producto 8" not in texto and "y 3 productos más" in texto


def test_cancelar_el_cobro_no_registra_nada(pago_unico, cancelar, monkeypatch):  # noqa: F811
    es_bcv = isinstance(pago_unico, bcv.PagoCobroBCVDialog)
    modulo, servicio, metodo = (
        (bcv, bcv.PagoBCVService, "registrar_pago_cobro_bcv")
        if es_bcv
        else (cxc, cxc.PagoService, "registrar_pago_cobro")
    )
    registrar = _espia(monkeypatch, servicio, metodo)
    monkeypatch.setattr(modulo.MessageBox, "warning", lambda *a, **k: pytest.fail(f"aviso inesperado: {a[1:]}"))
    _elegir_metodo(pago_unico, "zelle")
    pago_unico.monto_input.set_value(Decimal("500.00"))

    pago_unico._validar_y_aceptar()

    registrar.assert_not_called()
    for dato in ("Cliente Demo · FV-1", "Saldo de la factura", "Este cobro", "Saldo que quedará\n"):
        assert dato in cancelar[0]
    assert "$500.00" in cancelar[0] and "$0.00" in cancelar[0]
    assert "moneda local" not in cancelar[0]  # Zelle se paga en dolares
    assert not pago_unico.result() and pago_unico.btn_cobrar.isEnabled()


def test_cancelar_el_abono_no_registra_nada(dialogo, cancelar, monkeypatch):  # noqa: F811
    normal = _espia(monkeypatch, cxc.PagoService, "aplicar_abono_general_cliente")
    en_bcv = _espia(monkeypatch, bcv.PagoBCVService, "aplicar_abono_general_cliente_bcv")
    _elegir_metodo(dialogo, "zelle")
    _con_deuda(dialogo, "10.00")

    dialogo._validar_y_aceptar()

    normal.assert_not_called()
    en_bcv.assert_not_called()
    # La sesion simulada no deja consultar la deuda: se muestra el monto y no se inventa un saldo.
    assert "Monto del abono\n$10.00" in cancelar[0] and "Saldo que quedará" not in cancelar[0]
    assert not dialogo.result() and dialogo.btn_abonar.isEnabled()


@pytest.mark.parametrize("deuda,esperado", [("25.00", "Saldo que quedará"), ("4.00", "Quedará a favor")])
def test_el_abono_muestra_la_deuda_y_como_quedara(dialogo, cancelar, monkeypatch, deuda, esperado):  # noqa: F811
    _espia(monkeypatch, cxc.PagoService, "aplicar_abono_general_cliente")
    _espia(monkeypatch, bcv.PagoBCVService, "aplicar_abono_general_cliente_bcv")
    _elegir_metodo(dialogo, "zelle")
    _con_deuda(dialogo, "10.00")
    dialogo.deuda_total = Decimal(deuda)

    dialogo._validar_y_aceptar()

    assert "Deuda" in cancelar[0] and "Este abono\n" in cancelar[0] and esperado in cancelar[0]
    assert ("$15.00" if esperado == "Saldo que quedará" else "$6.00") in cancelar[0]


def test_cancelar_el_pago_a_proveedor_no_registra_nada(qtbot, cancelar, monkeypatch):
    dlg = cxp.PagoProveedorDialog(MagicMock(), 1, _cuenta_por_pagar(Decimal("500.00")))
    qtbot.addWidget(dlg)
    dlg._cajas_abiertas = [SimpleNamespace(id_caja=1, nombre_caja="Caja 1", fecha_apertura=1, fecha_cierre=None)]
    dlg._toggle_origen()
    dlg.origen_combo.setCurrentIndex(0)
    registrar = _espia(monkeypatch, cxp.PagoService, "registrar_pago_proveedor")

    dlg._validar_y_aceptar()

    registrar.assert_not_called()
    assert "Proveedor Uno · OC-000001" in cancelar[0] and "Deuda de la compra" in cancelar[0]
    assert not dlg.result() and dlg.btn_pagar.isEnabled()


def test_cancelar_la_nota_de_credito_de_cliente_no_la_aplica(qtbot, cancelar, monkeypatch):
    dlg = nc_cliente.AplicarNotaCreditoDialog(
        MagicMock(), id_usuario=1, notas_disponibles=[_nota()], facturas_pendientes=[_factura()]
    )
    qtbot.addWidget(dlg)
    aplicar = _espia(monkeypatch, nc_cliente.NotaCreditoService, "aplicar_nota_credito_cliente")

    dlg._confirmar()

    aplicar.assert_not_called()
    assert "NC-001 sobre F-001" in cancelar[0] and "Saldo que quedará" in cancelar[0]
    assert "Quedará en la nota\n$200.00" in cancelar[0] and not dlg.result()


def test_cancelar_la_nota_de_proveedor_no_la_aplica(qtbot, cancelar, monkeypatch):
    cuenta = SimpleNamespace(
        id_cuenta=8, estado="pendiente", saldo_pendiente=Decimal("25.00"), compra=SimpleNamespace(numero_compra="OC-1")
    )
    monkeypatch.setattr(
        nc_proveedor.PagoService, "listar_cuentas_por_pagar", staticmethod(lambda *a, **k: {"items": [cuenta]})
    )
    dlg = nc_proveedor.AplicarNotaCreditoProveedorDialog(MagicMock(), id_usuario=1, nota=_nota_proveedor())
    qtbot.addWidget(dlg)
    aplicar = _espia(monkeypatch, nc_proveedor.NotaCreditoService, "aplicar_nota_credito_proveedor")

    dlg._validar_y_aceptar()

    aplicar.assert_not_called()
    assert "Nota aplicada" in cancelar[0] and "Quedará en la nota\n$15.00" in cancelar[0]
    assert not dlg.aplicada


def test_cancelar_el_reembolso_del_proveedor_no_lo_registra(qtbot, cancelar, monkeypatch):
    caja = SimpleNamespace(id_caja=5, nombre_caja="Caja 1", fecha_apertura=1, fecha_cierre=None)
    monkeypatch.setattr(nc_proveedor.CajaService, "listar_cajas", staticmethod(lambda *a, **k: [caja]))
    monkeypatch.setattr(nc_proveedor.BancoService, "listar_cuentas", staticmethod(lambda *a, **k: []))
    dlg = nc_proveedor.ReembolsoNotaCreditoProveedorDialog(MagicMock(), id_usuario=1, nota=_nota_proveedor())
    qtbot.addWidget(dlg)
    reembolsar = _espia(monkeypatch, nc_proveedor.NotaCreditoService, "reembolsar_nota_credito_proveedor")

    dlg._validar_y_aceptar()

    reembolsar.assert_not_called()
    assert "Entra en\nCaja 1" in cancelar[0] and "Monto recibido\n$40.00" in cancelar[0]
    assert not dlg.registrado


def test_cancelar_la_devolucion_a_proveedor_no_mueve_inventario(qtbot, cancelar, monkeypatch):
    dlg = _crear_devolucion_dialogo(qtbot, monkeypatch, disponible=Decimal("50"))
    _escribir_y_perder_foco(qtbot, dlg._spins[0], "12")
    devolver = _espia(monkeypatch, compras_mod.NotaRecepcionService, "crear_nota_devolucion")

    dlg._validar_y_aceptar()

    devolver.assert_not_called()
    assert "Producto Uno\n12.00" in cancelar[0] and dlg.btn_registrar.isEnabled()


def test_cancelar_la_recepcion_no_mueve_inventario(qtbot, cancelar, monkeypatch):
    dlg = _crear_recepcion_dialogo(qtbot, monkeypatch)
    dlg._spins_recibida[0].set_value(Decimal("20.5"))
    dlg._on_recibida_cambiada(0, Decimal("20.5"))
    dlg._spins_rechazada[0].set_value(Decimal("1.2345"))
    recibir = _espia(monkeypatch, compras_mod.NotaRecepcionService, "crear_nota_recepcion")

    dlg._validar_y_aceptar()

    recibir.assert_not_called()
    assert "20.50\n1.2345" in cancelar[0] and "inventario" in cancelar[0]
    assert not dlg.result() and dlg.btn_registrar.isEnabled()


@pytest.mark.parametrize("condicion", ["contado", "credito"])
def test_cancelar_la_factura_de_compra_no_la_registra(qtbot, cancelar, monkeypatch, condicion):
    dlg = _crear_compra_desde_oc_dialogo(qtbot, monkeypatch, disponible=Decimal("10.50"))
    dlg.condicion_combo.setCurrentIndex(dlg.condicion_combo.findData(condicion))
    es_contado = condicion == "contado"
    if es_contado:
        dlg.pago = {"metodo_pago": "efectivo", "moneda": "USD", "monto_moneda_origen": Decimal("52.50")}
        dlg.origen_del_pago = "Caja Principal"
    registrar = _espia(monkeypatch, compras_mod.CompraService, "crear_compra_desde_oc")

    dlg._validar_y_aceptar()

    registrar.assert_not_called()
    texto = cancelar[0]
    assert "Producto Uno\n10.50\n$5.00\n$52.50" in texto
    assert ("Total a pagar ahora" if es_contado else "Total a crédito") in texto
    assert ("Sale de\nCaja Principal" in texto) is es_contado
    assert ("Se paga al proveedor ahora" in texto) is es_contado
    assert not dlg.result() and dlg.btn_registrar.isEnabled()


def test_cancelar_el_pago_de_comisiones_no_paga(qtbot, cancelar, monkeypatch):
    monkeypatch.setattr(comisiones.CajaService, "listar_cajas", staticmethod(lambda *a, **k: []))
    monkeypatch.setattr(comisiones.BancoService, "listar_cuentas", staticmethod(lambda *a, **k: []))
    dlg = comisiones.PagarComisionesDialog(MagicMock(), 1, 7, Decimal("186.40"), "María Pérez", ids_comision=[10, 11])
    qtbot.addWidget(dlg)
    dlg._cajas_abiertas = [SimpleNamespace(id_caja=1, nombre_caja="Caja 1", fecha_apertura=1, fecha_cierre=None)]
    dlg._toggle_origen()
    dlg.origen_combo.setCurrentIndex(0)
    pagar = _espia(monkeypatch, comisiones.PagoComisionService, "pagar_comisiones_vendedor")

    dlg._validar_y_aceptar()

    pagar.assert_not_called()
    for dato in ("María Pérez", "Total a pagar\n$186.40", "Comisiones incluidas\n2", "Sale de\nCaja 1"):
        assert dato in cancelar[0]
    assert not dlg.result() and dlg.btn_pagar.isEnabled()


def test_cancelar_el_movimiento_de_caja_no_lo_registra(qtbot, cancelar, monkeypatch):
    monkeypatch.setattr(cajas.CajasPanel, "cargar_cajas", lambda self: None)
    sesion = MagicMock()
    sesion.get.return_value = SimpleNamespace(nombre_caja="Caja 1", fecha_apertura=1, fecha_cierre=None)
    panel = cajas.CajasPanel(lambda: sesion, SimpleNamespace(id_usuario=1))
    qtbot.addWidget(panel)
    monkeypatch.setattr(panel, "_exigir_permiso", lambda *a, **k: True)
    monkeypatch.setattr(panel, "_fila_seleccionada_id", lambda *a, **k: 1)
    monkeypatch.setattr(cajas.MovimientoManualDialog, "exec", lambda self: 1)
    datos = {"tipo": "salida", "monto": Decimal("15.00"), "descripcion": "Hielo"}
    monkeypatch.setattr(cajas.MovimientoManualDialog, "get_data", lambda self: datos)
    registrar = _espia(monkeypatch, cajas.CajaService, "registrar_movimiento_manual")

    panel.registrar_movimiento_manual()

    registrar.assert_not_called()
    assert "Caja 1" in cancelar[0] and "Sale de la caja\n$15.00" in cancelar[0]
    assert panel.btn_movimiento.isEnabled()


def test_cancelar_el_cambio_de_permisos_no_lo_guarda(qtbot, cancelar, monkeypatch):
    panel = rpp.RolesPermisosPanel(MagicMock(), SimpleNamespace(id_usuario=1))
    qtbot.addWidget(panel)
    panel._rol_seleccionado_id = 1
    panel._render_matriz(
        [
            {"id_permiso": 1, "recurso": "clientes", "accion": "ver", "descripcion": "", "asignado": True},
            {"id_permiso": 2, "recurso": "clientes", "accion": "crear", "descripcion": "", "asignado": False},
        ],
        "CAJERO",
    )
    panel._checkboxes[1].setChecked(False)
    panel._checkboxes[2].setChecked(True)
    guardar = _espia(monkeypatch, rpp.PermisoService, "establecer_permisos_rol")

    panel.guardar_matriz()

    guardar.assert_not_called()
    for dato in ("Rol CAJERO", "Permisos que se activan\n1", "Permisos que se quitan\n1"):
        assert dato in cancelar[0]


@pytest.mark.parametrize(
    "modulo,clase,metodo,servicio,nombre_servicio",
    [
        (facturacion, "FacturacionPanel", "anular_factura_seleccionada", "VentaService", "anular_factura"),
        (compras_mod, "ComprasView", "anular_compra_seleccionada", "CompraService", "anular_compra"),
    ],
)
def test_cancelar_una_anulacion_no_anula_nada(cancelar, monkeypatch, modulo, clase, metodo, servicio, nombre_servicio):
    monkeypatch.setattr(modulo.QInputDialog, "getText", staticmethod(lambda *a, **k: ("Error de carga", True)))
    anular = _espia(monkeypatch, getattr(modulo, servicio), nombre_servicio)
    documento = SimpleNamespace(
        numero_factura="FV-9",
        numero_compra="OC-9",
        cliente=SimpleNamespace(nombre_razon_social="Ana"),
        proveedor=SimpleNamespace(nombre_razon_social="Ana"),
        total_venta=Decimal("800"),
        monto_descuento=Decimal("0"),
        monto_iva=Decimal("0"),
        total_compra=Decimal("800"),
    )
    panel = MagicMock()
    panel.session_factory.return_value.get.return_value = documento

    getattr(getattr(modulo, clase), metodo)(panel)

    anular.assert_not_called()
    for dato in ("· Ana", "Total de la factura\n$800.00", "Motivo\nError de carga", "no se puede deshacer"):
        assert dato in cancelar[0]


_PAGO_ANTERIOR = {
    "monto": Decimal("30.00"),
    "moneda": "VES",
    "monto_moneda_origen": Decimal("1200.00"),
    "monto_bolivares": Decimal("1200.00"),
    "fecha": datetime(2026, 11, 27, 10, 15),
    "cliente": "Comercial Ana",
    "banco": "Banco de prueba",
    "metodo": "transferencia",
    "cartera": "BCV",
}


def test_el_aviso_de_referencia_repetida_muestra_el_pago_anterior(cancelar, monkeypatch):
    monkeypatch.setattr(
        referencia_duplicada.PagoService, "buscar_pagos_por_referencia", staticmethod(lambda *a: [_PAGO_ANTERIOR])
    )

    assert not referencia_duplicada.advertir_referencia_duplicada(None, MagicMock(), "REF-1")

    for dato in ('Referencia "REF-1"', "Comercial Ana", "Banco de prueba · Transferencia (BCV)", "Bs 1,200.00"):
        assert dato in cancelar[0]


def test_cancelar_en_la_referencia_repetida_no_registra_el_cobro(pago_unico, monkeypatch):  # noqa: F811
    """Se confirma el resumen del cobro y despues se cancela en el aviso de la referencia."""
    es_bcv = isinstance(pago_unico, bcv.PagoCobroBCVDialog)
    servicio, metodo = (
        (bcv.PagoBCVService, "registrar_pago_cobro_bcv") if es_bcv else (cxc.PagoService, "registrar_pago_cobro")
    )
    registrar = _espia(monkeypatch, servicio, metodo)
    monkeypatch.setattr(
        referencia_duplicada.PagoService, "buscar_pagos_por_referencia", staticmethod(lambda *a: [_PAGO_ANTERIOR])
    )
    mostradas = []

    def responder(parent, resumen):
        mostradas.append(resumen.titulo)
        return resumen.titulo != "Referencia ya registrada"

    monkeypatch.setattr(confirmacion, "_preguntar", responder)
    _elegir_metodo(pago_unico, "zelle")
    pago_unico.monto_input.set_value(Decimal("500.00"))
    pago_unico.referencia_input.setText("REF-1")

    pago_unico._validar_y_aceptar()

    registrar.assert_not_called()
    assert mostradas[-1] == "Referencia ya registrada" and len(mostradas) == 2
    assert not pago_unico.result()
