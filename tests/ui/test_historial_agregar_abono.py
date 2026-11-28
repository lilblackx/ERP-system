"""Boton "Agregar abono" del historial del cliente: para registrar el pago de un cliente que no debe nada."""

from decimal import Decimal

import pytest
from sqlalchemy.orm import sessionmaker

import app.ui.cuentas_por_cobrar_panel as cxc
import app.ui.historial_cliente_window as hw
from app.db.models import CajaMovimiento, NotaCreditoCliente
from tests.services.test_historial_cliente_permisos import _usuario_con
from tests.services.test_saldo_a_favor_automatico import Caso


def _ventana(qtbot, db, caso, id_usuario=None):
    fabrica = sessionmaker(bind=db.get_bind(), autoflush=False, autocommit=False)
    ventana = hw.HistorialClienteWindow(
        fabrica, caso.cliente.id_cliente, caso.cliente, id_usuario=id_usuario or caso.admin.id_usuario
    )
    qtbot.addWidget(ventana)
    ventana.show()
    qtbot.waitUntil(lambda: "Cargando" not in ventana.lbl_saldo_pendiente.text(), timeout=15000)
    return ventana


def test_sin_deuda_el_boton_registra_el_abono_y_queda_a_favor(qtbot, db_session, monkeypatch):
    caso = Caso(db_session)
    caso.facturar(5)
    caso.abonar("100")  # pago lo que debia: queda en cero
    ventana = _ventana(qtbot, db_session, caso)
    assert ventana.btn_agregar_abono.isVisible() and ventana.btn_agregar_abono.isEnabled()
    resumenes = []
    monkeypatch.setattr(cxc.MessageBox, "information", lambda *a, **k: resumenes.append(a[2]))
    monkeypatch.setattr(cxc.MessageBox, "warning", lambda *a, **k: pytest.fail(f"aviso inesperado: {a[2]}"))

    def llenar_y_aceptar(dialogo):  # lo que haria quien cobra: efectivo a la caja abierta, $150
        dialogo.metodo_combo.setCurrentIndex(dialogo.metodo_combo.findData("efectivo"))
        dialogo.monto_input.set_value(Decimal("150"))
        dialogo._validar_y_aceptar()
        return 1

    monkeypatch.setattr(cxc.AbonoGeneralDialog, "exec", llenar_y_aceptar)

    ventana.btn_agregar_abono.click()

    db_session.expire_all()
    nota = db_session.query(NotaCreditoCliente).one()
    assert (nota.monto, nota.saldo_disponible, nota.estado) == (Decimal("150.00"), Decimal("150.00"), "disponible")
    assert db_session.query(CajaMovimiento).filter(CajaMovimiento.monto_movimiento == Decimal("150.00")).count() == 1
    (resumen,) = resumenes
    assert "$150.00 quedan como saldo a favor" in resumen and "próxima factura a crédito" in resumen
    assert "$0.00" not in resumen
    qtbot.waitUntil(lambda: "150.00" in ventana.lbl_saldo_positivo.text(), timeout=15000)
    caso.cuadra()


def test_con_deuda_el_boton_queda_apagado_y_dice_donde_cobrar(qtbot, db_session):
    caso = Caso(db_session)
    caso.facturar(5)

    ventana = _ventana(qtbot, db_session, caso)

    assert not ventana.btn_agregar_abono.isEnabled()
    assert "Cuentas por Cobrar" in ventana.btn_agregar_abono.toolTip()


def test_sin_permiso_de_cobrar_no_aparece_el_boton(qtbot, db_session):
    caso = Caso(db_session)
    usuario = _usuario_con(db_session, ("clientes", "ver"))

    ventana = _ventana(qtbot, db_session, caso, id_usuario=usuario.id_usuario)

    assert not ventana.btn_agregar_abono.isVisible()


def test_la_deuda_del_abono_suma_todas_las_facturas_y_no_solo_las_primeras_veinte(qtbot, db_session):
    """Sumaba la primera pagina del listado (20 cuentas, pagadas incluidas): con historia, la deuda salia mal."""
    caso = Caso(db_session)
    for _ in range(25):
        caso.facturar(1)  # 25 facturas de $20

    dlg = cxc.AbonoGeneralDialog(db_session, caso.cliente, caso.admin.id_usuario)
    qtbot.addWidget(dlg)

    assert dlg.deuda_total == Decimal("500.00")
    assert dlg.monto_input.get_value() == Decimal("500.00")
