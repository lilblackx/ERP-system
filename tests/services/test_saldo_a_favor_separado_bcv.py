"""El saldo a favor BCV y el normal son dos bolsas distintas (migrations/0115): lo que sobra de un abono BCV solo
paga facturas BCV, lo que sobra de un abono normal solo paga facturas normales, y cada panel muestra el suyo.
"""

import re
from pathlib import Path

import pytest
from sqlalchemy import text

from app.db.models import CuentaPorCobrar, CuentaPorCobrarBCV, NotaCreditoCliente
from app.services.historial_cliente import obtener_historial_cliente
from app.services.notas_credito import NotaCreditoService
from app.services.pagos import PagoService
from app.services.pagos_bcv import PagoBCVService
from app.services.ventas import VentaService
from tests.services.test_saldo_a_favor_automatico import Caso, D, _cuenta_bcv, _facturar_bcv

MIGRACION = Path(__file__).resolve().parents[2] / "migrations" / "0115_separar_saldo_a_favor_bcv.sql"


def _bolsas(caso):
    """(es_bcv, saldo disponible) de cada nota, en el orden en que se crearon."""
    caso.db.expire_all()
    notas = caso.db.query(NotaCreditoCliente).order_by(NotaCreditoCliente.id_nota_credito)
    return [(n.es_bcv, n.saldo_disponible) for n in notas]


def test_cada_abono_deja_su_saldo_en_su_bolsa(db_session):
    caso = Caso(db_session)

    caso.abonar("100")
    caso.abonar_bcv("50")

    assert _bolsas(caso) == [(False, D("100.00")), (True, D("50.00"))]


def test_una_factura_normal_no_gasta_el_saldo_bcv(db_session):
    caso = Caso(db_session)
    caso.abonar_bcv("200")

    factura = caso.facturar(5)  # $100

    assert caso.cuenta(factura).saldo_pendiente == D("100.00")
    assert _bolsas(caso) == [(True, D("200.00"))]


def test_una_factura_bcv_no_gasta_el_saldo_normal(db_session):
    caso = Caso(db_session)
    caso.abonar("300")

    factura = _facturar_bcv(caso)  # $200

    assert _cuenta_bcv(caso, factura).saldo_pendiente == D("200.00")
    assert _bolsas(caso) == [(False, D("300.00"))]


def test_cada_factura_gasta_la_bolsa_de_su_tipo(db_session):
    caso = Caso(db_session)
    caso.abonar("300")
    caso.abonar_bcv("300")

    normal = caso.facturar(5)  # $100
    bcv = _facturar_bcv(caso)  # $200

    assert caso.cuenta(normal).saldo_pendiente == D("0.00")
    assert _cuenta_bcv(caso, bcv).saldo_pendiente == D("0.00")
    assert _bolsas(caso) == [(False, D("200.00")), (True, D("100.00"))]
    caso.cuadra()


def test_el_limite_de_credito_solo_descuenta_la_bolsa_del_tipo_de_factura(db_session):
    caso = Caso(db_session, limite="100.00")
    caso.abonar("200")

    with pytest.raises(ValueError, match="excede su limite de credito"):
        _facturar_bcv(caso)  # $200: el saldo normal no cuenta
    db_session.rollback()

    consulta = VentaService.consultar_limite_disponible
    id_cliente, id_usuario = caso.cliente.id_cliente, caso.admin.id_usuario
    assert consulta(db_session, id_cliente, id_usuario)["saldo_a_favor"] == D("200.00")
    assert consulta(db_session, id_cliente, id_usuario, es_bcv=True)["saldo_a_favor"] == D("0.00")


@pytest.mark.parametrize("nota_bcv", [True, False])
def test_no_se_puede_aplicar_a_mano_una_nota_a_la_otra_cartera(db_session, nota_bcv):
    caso = Caso(db_session)
    factura = caso.facturar(5) if nota_bcv else _facturar_bcv(caso)
    caso.abonar_bcv("50") if nota_bcv else caso.abonar("50")
    # La factura ya debia antes del abono, que la habria amortizado: se usa el abono de la OTRA cartera.
    nota = db_session.query(NotaCreditoCliente).one()

    with pytest.raises(ValueError, match="solo se puede aplicar a facturas"):
        NotaCreditoService.aplicar_nota_credito_cliente(
            db_session, nota.id_nota_credito, factura.id_factura, D("10.00"), caso.admin.id_usuario
        )


def test_anular_deja_la_nota_en_la_bolsa_de_la_factura(db_session):
    caso = Caso(db_session)
    normal = caso.facturar(5)
    bcv = _facturar_bcv(caso)
    caso.abonar("100")
    caso.abonar_bcv("200")

    caso.anular(normal)
    caso.anular(bcv)

    assert _bolsas(caso) == [(False, D("100.00")), (True, D("200.00"))]


def test_cada_panel_muestra_solo_su_saldo_a_favor(db_session):
    caso = Caso(db_session)
    caso.abonar("100")
    caso.abonar_bcv("50")  # sin ninguna deuda BCV: igual tiene que verse en su panel

    normal = PagoService.listar_cuentas_por_cobrar_por_cliente(db_session, id_usuario=caso.admin.id_usuario)
    bcv = PagoBCVService.listar_cuentas_por_cobrar_bcv_agrupadas(db_session, id_usuario=caso.admin.id_usuario)

    assert (normal["saldo_favor_general"], normal["clientes_con_saldo_favor"]) == (D("100.00"), 1)
    assert (bcv["saldo_favor_general"], bcv["clientes_con_saldo_favor"]) == (D("50.00"), 1)
    (fila,) = bcv["items"]
    assert (fila.id_cliente, fila.saldo_pendiente, fila.saldo_favor) == (caso.cliente.id_cliente, D("0.00"), D("50.00"))
    assert bcv["total"] == 1


def test_el_historial_dice_de_que_cartera_es_cada_factura(db_session):
    caso = Caso(db_session)
    normal = caso.facturar(5)
    bcv = _facturar_bcv(caso)

    historial = obtener_historial_cliente(db_session, caso.cliente.id_cliente, caso.admin.id_usuario)

    carteras = {i["id_factura"]: i["es_bcv"] for i in historial if i["tipo_transaccion"] == "factura"}
    assert carteras == {normal.id_factura: False, bcv.id_factura: True}
    assert db_session.query(CuentaPorCobrar).count() == 2 and db_session.query(CuentaPorCobrarBCV).count() == 1


def test_la_migracion_clasifica_las_notas_que_ya_existian(db_session):
    """Las notas anteriores a la separacion se reparten segun de donde salio el dinero."""
    caso = Caso(db_session)
    factura_bcv = _facturar_bcv(caso)
    caso.abonar_bcv("250")  # paga la factura BCV ($200) y deja $50
    caso.anular(factura_bcv)  # lo cobrado vuelve como nota de una factura BCV
    caso.abonar_bcv("30")  # anticipo BCV: solo lo dice la auditoria del abono
    caso.abonar("20")  # anticipo normal
    caso.nota_suelta("10.00")  # de una factura normal
    esperado = [True, True, True, False, False]
    assert [es_bcv for es_bcv, _ in _bolsas(caso)] == esperado

    db_session.execute(text("UPDATE dbo.notas_credito_clientes SET es_bcv = 0"))
    lotes = re.split(r"(?im)^\s*GO\s*$", MIGRACION.read_text(encoding="utf-8"))
    (clasificar,) = [lote for lote in lotes if "SET es_bcv = 1" in lote]
    db_session.execute(text(clasificar))
    db_session.commit()

    assert [es_bcv for es_bcv, _ in _bolsas(caso)] == esperado
