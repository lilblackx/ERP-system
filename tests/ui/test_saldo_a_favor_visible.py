"""El saldo a favor tiene que verse: antes de facturar y al terminar (en el detalle de la factura y en el papel que
recibe el cliente no se imprimen las notas aplicadas ni el saldo, solo lo facturado). Se aplica solo,
asi que nadie debe tener que adivinar de donde salio."""

from datetime import datetime
from decimal import Decimal
from unittest.mock import MagicMock

from PySide6.QtWidgets import QLabel

import app.ui.factura_form_dialog as ffd
from app.services.ventas import VentaService
from app.ui.cuentas_por_cobrar_panel import estado_general_cliente
from app.ui.factura_detalle_dialog import FacturaDetalleDialog
from app.ui.factura_pdf import _armar_html
from tests.services.test_saldo_a_favor_automatico import Caso
from tests.ui.test_factura_form_dialog import _cliente_fake, _mock_servicios
from tests.ui.test_factura_pdf import _datos

NOTA = "NC-000077 del 24/11/2026 (pago por encima de la deuda del 24/11/2026)"


def _formulario(qtbot, monkeypatch, disponible="100.00", saldo="100.00", total=200.0):
    _mock_servicios(monkeypatch)
    cliente = _cliente_fake(1, "Cliente Prueba")
    cliente.dias_credito = 30
    monkeypatch.setattr(ffd, "list_clientes", lambda *a, **k: {"items": [cliente]})
    notas = [{"descripcion": NOTA, "saldo": Decimal(saldo)}] if Decimal(saldo) else []
    monkeypatch.setattr(
        ffd.VentaService,
        "consultar_limite_disponible",
        staticmethod(
            lambda *a, **k: {"disponible": Decimal(disponible), "saldo_a_favor": Decimal(saldo), "notas_a_favor": notas}
        ),
    )
    session = MagicMock()
    session.get.return_value = None
    dialogo = ffd.FacturaFormDialog(session, id_usuario=1)
    qtbot.addWidget(dialogo)
    dialogo.show()
    dialogo.cliente_combo.setCurrentIndex(dialogo.cliente_combo.findData(1))
    monkeypatch.setattr(dialogo, "_total_factura_actual", lambda: total)
    dialogo.condicion_combo.setCurrentIndex(dialogo.condicion_combo.findData("credito"))
    dialogo._actualizar_alerta_credito()
    return dialogo


def test_antes_de_facturar_se_ve_de_que_nota_saldra_y_cuanto_quedara_por_pagar(qtbot, monkeypatch):
    dialogo = _formulario(qtbot, monkeypatch)

    texto = dialogo.lbl_saldo_favor.text()
    assert dialogo.lbl_saldo_favor.isVisible()
    for dato in (NOTA, "se aplicará automáticamente $100.00", "Quedará por pagar $100.00"):
        assert dato in texto
    # $200 con $100 a favor caben en los $100 de credito disponibles.
    assert dialogo.btn_emitir.isEnabled() and not dialogo.lbl_alerta_credito.isVisible()

    dialogo.condicion_combo.setCurrentIndex(dialogo.condicion_combo.findData("contado"))
    assert not dialogo.lbl_saldo_favor.isVisible()


def test_si_ni_con_el_saldo_a_favor_alcanza_el_limite_se_avisa_y_no_deja_emitir(qtbot, monkeypatch):
    dialogo = _formulario(qtbot, monkeypatch, disponible="99.00")

    assert not dialogo.btn_emitir.isEnabled()
    assert "después de su saldo a favor" in dialogo.lbl_alerta_credito.text()


def test_sin_saldo_a_favor_no_aparece_el_aviso(qtbot, monkeypatch):
    dialogo = _formulario(qtbot, monkeypatch, disponible="500.00", saldo="0.00")

    assert not dialogo.lbl_saldo_favor.isVisible()


def test_el_aviso_al_terminar_dice_que_nota_cuanto_y_que_queda():
    texto = ffd.texto_saldo_a_favor_aplicado(
        [
            {"descripcion": NOTA, "monto": Decimal("60.00"), "saldo_restante_nota": Decimal("0.00")},
            {"descripcion": "NC-000078 del 25/11/2026", "monto": Decimal("40.00"), "saldo_restante_nota": Decimal("5")},
        ],
        Decimal("100.00"),
    )

    for dato in (
        f"{NOTA}: $60.00 (quedó agotada)",
        "$40.00 (le quedan $5.00)",
        "Queda por cobrar de esta factura: $100.00",
    ):
        assert dato in texto
    assert ffd.texto_saldo_a_favor_aplicado([], None) == ""


def _aplicacion(monto):
    return {
        "numero_nota_credito": "NC-000077",
        "fecha_nota": datetime(2026, 11, 24, 9, 0),
        "fecha": datetime(2026, 11, 27, 9, 0),
        "monto": Decimal(monto),
        "automatica": True,
        "fecha_reversion": None,
    }


def test_el_papel_no_muestra_el_saldo_a_favor(qtbot):
    datos = {**_datos("bulto"), "saldo_a_favor_aplicado": [_aplicacion("4.00")]}

    html = _armar_html(datos, None)

    assert "Total a pagar" in html
    assert "Saldo a favor" not in html and "NC-000077" not in html and "Neto a pagar" not in html


def test_el_detalle_de_la_factura_muestra_lo_facturado_y_su_saldo_sin_las_notas(qtbot, db_session):
    caso = Caso(db_session)
    caso.facturar(5)
    caso.abonar("200")
    factura = caso.facturar(10)
    id_admin = caso.admin.id_usuario
    datos = VentaService.obtener_factura(db_session, factura.id_factura, id_usuario=id_admin)

    dialogo = FacturaDetalleDialog(datos, db_session, id_admin)
    qtbot.addWidget(dialogo)

    textos = " ".join(lbl.text() for lbl in dialogo.findChildren(QLabel))
    numero = datos["saldo_a_favor_aplicado"][0]["numero_nota_credito"]
    for dato in ("Subtotal", "Total a pagar"):
        assert dato in textos
    for dato in (numero, "automática al facturar", caso.admin.nombre_usuario, "Saldo pendiente"):
        assert dato not in textos


def test_un_cliente_que_solo_tiene_saldo_a_favor_no_se_muestra_como_pendiente():
    assert estado_general_cliente([]) == "a favor"
