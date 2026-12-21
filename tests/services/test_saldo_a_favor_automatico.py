"""El saldo a favor del cliente se aplica solo al facturar a credito, con constancia de que nota salio cada dolar y
desde cuando; y anular la factura se lo devuelve. Es dinero del cliente: cada caso comprueba tambien que la relacion
(estado de cuenta), el historial y las notas cuadran.

Precio fijo de $20 por unidad (ver `_escenario`): 5 unidades = $100, 10 = $200.
"""

import threading
from datetime import date, datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import text
from sqlalchemy.orm import sessionmaker

from app.db.models import (
    AplicacionNotaCreditoCliente,
    Auditoria,
    CajaMovimiento,
    CuentaPorCobrar,
    CuentaPorCobrarBCV,
    FacturaVenta,
    NotaCreditoCliente,
)
from app.services.empresa import EmpresaService
from app.services.historial_cliente import obtener_historial_cliente
from app.services.notas_credito import NotaCreditoService, consultar_aplicaciones_cliente
from app.services.otros_movimientos import OtrosMovimientosService
from app.services.pagos import PagoService
from app.services.pagos_bcv import PagoBCVService
from app.services.reportes import ReporteService
from app.services.ventas import VentaService
from app.ui.historial_cliente_window import _ordenar_historial
from tests.factories import crear_caja_abierta, crear_cliente, crear_cuenta_bancaria, crear_usuario_admin
from tests.services.test_historial_vs_estado_cuenta import _afirmar_que_cuadra, _contado, _credito, _escenario
from tests.services.test_otros_movimientos import _crear_partida


class Caso:
    def __init__(self, db, limite="100000.00"):
        self.db = db
        self.admin, self.vendedor, self.producto, self.cliente = _escenario(db)
        self.cliente.limite_credito = Decimal(limite)
        db.commit()
        self.caja = crear_caja_abierta(db)

    def facturar(self, unidades):
        return _credito(self.db, self.admin, self.vendedor, self.producto, self.cliente, unidades)

    def abonar(self, monto):
        return PagoService.aplicar_abono_general_cliente(
            self.db,
            self.cliente.id_cliente,
            Decimal(monto),
            Decimal("40"),
            "efectivo",
            id_caja=self.caja.id_caja,
            id_usuario=self.admin.id_usuario,
        )

    def abonar_bcv(self, monto):
        return PagoBCVService.aplicar_abono_general_cliente_bcv(
            self.db,
            self.cliente.id_cliente,
            Decimal(monto),
            Decimal("40"),
            "efectivo",
            id_caja=self.caja.id_caja,
            id_usuario=self.admin.id_usuario,
        )

    def anular(self, factura):
        return VentaService.anular_factura(self.db, factura.id_factura, self.admin.id_usuario, "prueba")

    def nota_suelta(self, monto, origen=None):
        """Una nota que no viene de un pago (como la de una devolucion de mercancia sobre otra factura). La cartera
        (BCV o normal) es la de la factura de origen."""
        origen = origen or _contado(self.db, self.admin, self.vendedor, self.producto, self.cliente, 1)
        return NotaCreditoService.crear_nota_credito_cliente(
            self.db, self.cliente.id_cliente, origen.id_factura, Decimal(monto), "devolucion", self.admin.id_usuario
        )

    def cuenta(self, factura):
        self.db.expire_all()
        return self.db.query(CuentaPorCobrar).filter_by(id_factura=factura.id_factura).one()

    def notas(self):
        self.db.expire_all()
        return [
            (n.monto, n.saldo_disponible, n.estado)
            for n in self.db.query(NotaCreditoCliente)
            .filter_by(id_cliente=self.cliente.id_cliente)
            .order_by(NotaCreditoCliente.id_nota_credito)
        ]

    def relacion(self, **filtros):
        self.db.expire_all()
        return ReporteService.estado_cuenta_cliente(self.db, self.admin.id_usuario, self.cliente.id_cliente, **filtros)

    def saldos_corridos(self):
        return [f["saldo"] for f in self.relacion()["filas"]]

    def panel(self):
        self.db.expire_all()
        items = PagoService.listar_cuentas_por_cobrar_por_cliente(
            self.db, id_cliente=self.cliente.id_cliente, id_usuario=self.admin.id_usuario
        )["items"]
        return (items[0]["saldo_total"], items[0]["saldo_favor"]) if items else (Decimal("0"), Decimal("0"))

    def cuadra(self):
        self.db.expire_all()
        _afirmar_que_cuadra(self.db, self.admin, self.cliente.id_cliente)


def D(valor):
    return Decimal(valor)


# --- aplicar al facturar ---------------------------------------------------------------------


def test_debe_100_paga_200_y_al_facturar_200_debe_100_en_todas_las_pantallas(db_session):
    caso = Caso(db_session)
    caso.facturar(5)
    caso.abonar("200")

    factura = caso.facturar(10)

    assert factura.saldo_por_cobrar_al_emitir == D("100.00")
    cxc = caso.cuenta(factura)
    assert (cxc.saldo_pendiente, cxc.estado) == (D("100.00"), "parcial")
    assert caso.notas() == [(D("100.00"), D("0.00"), "aplicada")]
    assert caso.saldos_corridos() == [D("100.00"), D("-100.00"), D("100.00")]
    assert caso.panel() == (D("100.00"), D("0.00"))
    caso.cuadra()


def test_queda_constancia_de_que_nota_de_cuando_quien_y_que_fue_automatica(db_session):
    caso = Caso(db_session)
    caso.facturar(5)
    caso.abonar("200")
    factura = caso.facturar(10)
    nota = db_session.query(NotaCreditoCliente).one()
    fecha_nota = f"{nota.fecha_creacion:%d/%m/%Y}"

    (fila,) = db_session.query(AplicacionNotaCreditoCliente).all()
    assert (fila.monto, fila.automatica, fila.aplicado_por) == (D("100.00"), True, caso.admin.id_usuario)
    assert fila.fecha_aplicacion == db_session.get(FacturaVenta, factura.id_factura).fecha_emision
    assert fila.fecha_reversion is None

    # La aplicacion ya esta contada dentro de la fila del abono (fecha_pago_origen
    # coincide): en la relacion no sale una segunda fila de nota solo informativa.
    assert not [f for f in caso.relacion()["filas"] if f["tipo"] == "Nota de crédito"]

    historial = obtener_historial_cliente(db_session, caso.cliente.id_cliente, caso.admin.id_usuario)
    (en_historial,) = [i for i in historial if i["tipo_transaccion"] == "aplicacion_nota_credito"]
    assert nota.numero_nota_credito in en_historial["observaciones"] and fecha_nota in en_historial["observaciones"]

    eventos = db_session.query(Auditoria).filter_by(accion="APLICACION_NOTA_CREDITO_CLIENTE").all()
    assert len(eventos) == 1 and factura.numero_factura in eventos[0].detalle

    (uso,) = factura.saldo_a_favor_aplicado
    assert (uso["monto"], uso["saldo_restante_nota"]) == (D("100.00"), D("0.00"))
    assert fecha_nota in uso["descripcion"]

    detalle = VentaService.obtener_factura(db_session, factura.id_factura, id_usuario=caso.admin.id_usuario)
    assert detalle["saldo_pendiente"] == D("100.00")
    assert [a["numero_nota_credito"] for a in detalle["saldo_a_favor_aplicado"]] == [nota.numero_nota_credito]


def test_si_el_saldo_a_favor_alcanza_la_factura_nace_pagada_y_el_resto_sigue_a_favor(db_session):
    caso = Caso(db_session)
    caso.abonar("100")  # anticipo sin deuda

    factura = caso.facturar(2)  # $40

    assert (caso.cuenta(factura).saldo_pendiente, caso.cuenta(factura).estado) == (D("0.00"), "pagada")
    assert caso.notas() == [(D("100.00"), D("60.00"), "disponible")]
    assert caso.relacion()["saldo_final"] == D("-60.00")
    assert caso.panel() == (D("0.00"), D("60.00"))
    caso.cuadra()


def test_un_anticipo_usado_en_parte_sale_en_un_solo_renglon_por_lo_que_se_pago(db_session):
    """El cliente pago una vez: aunque despues se gaste una parte en una factura, la relacion no parte ese pago."""
    caso = Caso(db_session)
    caso.abonar("200")  # anticipo sin deuda

    factura = caso.facturar(5)  # $100

    anticipo, cargo = caso.relacion()["filas"]
    assert (anticipo["tipo"], anticipo["descripcion"]) == ("Abono", "Efectivo")
    assert (anticipo["abono"], anticipo["saldo"]) == (D("-200.00"), D("-200.00"))
    assert (cargo["id_factura"], cargo["cargo"], cargo["saldo"]) == (factura.id_factura, D("100.00"), D("-100.00"))
    caso.cuadra()

    caso.facturar(5)  # gasta el resto: la nota queda en cero y el renglon del pago sigue entero
    assert [f["abono"] for f in caso.relacion()["filas"]] == [D("-200.00"), D("0.00"), D("0.00")]
    assert caso.relacion()["saldo_final"] == D("0.00")
    caso.cuadra()


def test_se_gasta_primero_la_nota_mas_antigua(db_session):
    caso = Caso(db_session)
    caso.nota_suelta("30.00")
    caso.nota_suelta("50.00")
    caso.nota_suelta("40.00")

    factura = caso.facturar(5)  # $100: 30 + 50 + 20 de la tercera

    assert [n[1:] for n in caso.notas()] == [
        (D("0.00"), "aplicada"),
        (D("0.00"), "aplicada"),
        (D("20.00"), "disponible"),
    ]
    assert [u["monto"] for u in factura.saldo_a_favor_aplicado] == [D("30.00"), D("50.00"), D("20.00")]
    assert caso.cuenta(factura).saldo_pendiente == D("0.00")
    caso.cuadra()


def test_con_iva_se_aplica_sobre_el_total_con_iva(db_session):
    caso = Caso(db_session)
    EmpresaService.guardar_configuracion(
        db_session,
        rif=None,
        razon_social=None,
        direccion=None,
        telefono=None,
        iva_activo=True,
        iva_porcentaje="16.00",
        modificado_por=caso.admin.id_usuario,
    )
    caso.abonar("150")

    factura = caso.facturar(10)  # $200 + 16% = $232

    assert caso.cuenta(factura).saldo_pendiente == D("82.00")
    assert caso.relacion()["saldo_final"] == D("82.00")
    caso.cuadra()


def test_una_venta_de_contado_no_toca_el_saldo_a_favor(db_session):
    caso = Caso(db_session)
    caso.abonar("100")

    factura = _contado(db_session, caso.admin, caso.vendedor, caso.producto, caso.cliente, 5)

    assert factura.saldo_a_favor_aplicado == []
    assert caso.notas() == [(D("100.00"), D("100.00"), "disponible")]


# --- facturas BCV: la deuda vive en la cuenta BCV; el saldo a favor la baja en dolares, 1 a 1 ------


def _facturar_bcv(caso, unidades=10, porcentaje="10"):
    factura = VentaService.emitir_factura(
        caso.db,
        id_cliente=caso.cliente.id_cliente,
        id_usuario=caso.admin.id_usuario,
        id_vendedor=caso.vendedor.id_vendedor,
        condicion_pago="credito",
        items=[{"id_producto": caso.producto.id_producto, "cantidad": unidades, "precio_unitario": "20.00"}],
        porcentaje_bcv=Decimal(porcentaje) if porcentaje is not None else None,
    )
    return factura


def _cuenta_bcv(caso, factura):
    caso.db.expire_all()
    return caso.db.query(CuentaPorCobrarBCV).filter_by(id_factura=factura.id_factura).one()


def test_una_factura_bcv_tambien_usa_el_saldo_a_favor_en_su_cuenta_bcv(db_session):
    caso = Caso(db_session)
    _facturar_bcv(caso, 5)
    caso.abonar_bcv("200")

    factura = _facturar_bcv(caso)  # $200

    cuenta_bcv = _cuenta_bcv(caso, factura)
    assert (cuenta_bcv.saldo_pendiente, cuenta_bcv.estado) == (D("100.00"), "parcial")
    normal = caso.cuenta(factura)
    assert (normal.saldo_pendiente, normal.estado) == (D("0.00"), "pendiente")  # no libera comisiones antes de tiempo
    assert factura.saldo_por_cobrar_al_emitir == D("100.00")
    assert caso.notas() == [(D("100.00"), D("0.00"), "aplicada")]
    (fila,) = db_session.query(AplicacionNotaCreditoCliente).all()
    assert fila.id_cuenta_por_cobrar_bcv == cuenta_bcv.id_cuenta_por_cobrar and fila.automatica

    assert caso.saldos_corridos() == [D("100.00"), D("-100.00"), D("100.00")]
    (cargo,) = [f for f in caso.relacion()["filas"] if f["referencia"] == f"{factura.numero_factura} (BCV)"]
    assert cargo["cargo"] == D("200.00")  # el cargo completo, en la fila de la cuenta BCV
    # La aplicacion ya esta dentro de la fila del abono que la origino: no hay fila de nota.
    assert not [f for f in caso.relacion()["filas"] if f["tipo"] == "Nota de crédito"]
    detalle = VentaService.obtener_factura(db_session, factura.id_factura, id_usuario=caso.admin.id_usuario)
    assert detalle["saldo_pendiente"] == D("100.00")
    caso.cuadra()


def test_una_factura_de_articulos_bcv_sin_porcentaje_tambien_lo_usa(db_session):
    caso = Caso(db_session)
    caso.producto.articulo_bcv = True
    db_session.commit()
    caso.abonar_bcv("100")

    factura = _facturar_bcv(caso, porcentaje=None)

    assert _cuenta_bcv(caso, factura).saldo_pendiente == D("100.00")
    detalle = VentaService.obtener_factura(db_session, factura.id_factura, id_usuario=caso.admin.id_usuario)
    assert detalle["saldo_pendiente"] == D("100.00")
    caso.cuadra()


def test_si_cubre_toda_la_factura_bcv_su_cuenta_bcv_nace_pagada(db_session):
    caso = Caso(db_session)
    caso.abonar_bcv("300")

    factura = _facturar_bcv(caso)

    cuenta_bcv = _cuenta_bcv(caso, factura)
    assert (cuenta_bcv.saldo_pendiente, cuenta_bcv.estado) == (D("0.00"), "pagada")
    assert caso.relacion()["saldo_final"] == D("-100.00")
    caso.cuadra()


def test_el_limite_de_credito_tambien_descuenta_el_saldo_a_favor_en_bcv(db_session):
    caso = Caso(db_session, limite="100.00")
    caso.abonar_bcv("100")

    factura = _facturar_bcv(caso)

    assert _cuenta_bcv(caso, factura).saldo_pendiente == D("100.00")


def test_anular_una_factura_bcv_devuelve_el_saldo_a_la_nota(db_session):
    caso = Caso(db_session)
    _facturar_bcv(caso, 5)
    caso.abonar_bcv("200")
    factura = _facturar_bcv(caso)

    caso.anular(factura)

    assert caso.notas() == [(D("100.00"), D("100.00"), "disponible")]
    _sin_anuladas_da_lo_mismo(caso, "-100.00")


def test_se_puede_aplicar_a_mano_a_una_factura_bcv(db_session):
    """Antes fallaba con "no tiene saldo pendiente": miraba la cuenta normal, que en una BCV queda en cero."""
    caso = Caso(db_session)
    factura = _facturar_bcv(caso)
    nota = caso.nota_suelta("80.00", origen=factura)

    NotaCreditoService.aplicar_nota_credito_cliente(
        db_session, nota.id_nota_credito, factura.id_factura, D("80.00"), caso.admin.id_usuario
    )

    assert _cuenta_bcv(caso, factura).saldo_pendiente == D("120.00")
    caso.cuadra()
    with pytest.raises(ValueError, match="no esta disponible"):
        NotaCreditoService.aplicar_nota_credito_cliente(
            db_session, nota.id_nota_credito, factura.id_factura, D("1.00"), caso.admin.id_usuario
        )


def test_la_antiguedad_con_corte_pasado_suma_lo_aplicado_despues_en_la_cartera_correcta(db_session):
    caso = Caso(db_session)
    factura = _facturar_bcv(caso)
    emitida = datetime.now() - timedelta(days=3)
    db_session.execute(
        text("UPDATE dbo.factura_venta SET fecha_emision = :f WHERE id_factura = :i"),
        {"f": emitida, "i": factura.id_factura},
    )
    db_session.commit()
    nota = caso.nota_suelta("80.00", origen=factura)
    NotaCreditoService.aplicar_nota_credito_cliente(
        db_session, nota.id_nota_credito, factura.id_factura, D("80.00"), caso.admin.id_usuario
    )
    ayer = date.today() - timedelta(days=1)
    db_session.expire_all()

    bcv = ReporteService.aging_cuentas_por_cobrar_bcv(db_session, caso.admin.id_usuario, fecha_corte=ayer)
    normal = ReporteService.aging_cuentas_por_cobrar(db_session, caso.admin.id_usuario, fecha_corte=ayer)
    hoy = ReporteService.aging_cuentas_por_cobrar_bcv(db_session, caso.admin.id_usuario)

    assert [f["saldo_pendiente"] for f in bcv["filas"]] == [D("200.00")]  # ayer todavia debia todo
    assert normal["filas"] == []  # la cuenta normal de una BCV no debe nada: no se duplica la deuda
    assert [f["saldo_pendiente"] for f in hoy["filas"]] == [D("120.00")]


def test_el_saldo_a_favor_de_un_cliente_no_se_usa_en_la_factura_de_otro(db_session):
    caso = Caso(db_session)
    caso.abonar("100")
    otro = crear_cliente(db_session, limite_credito=D("100000.00"), dias_credito=30)

    factura = _credito(db_session, caso.admin, caso.vendedor, caso.producto, otro, 5)

    assert caso.cuenta(factura).saldo_pendiente == D("100.00")
    assert caso.notas() == [(D("100.00"), D("100.00"), "disponible")]


# --- limite de credito -----------------------------------------------------------------------


def test_el_limite_de_credito_solo_cuenta_lo_que_de_verdad_queda_debiendo(db_session):
    caso = Caso(db_session, limite="100.00")
    caso.abonar("100")

    factura = caso.facturar(10)  # $200 con $100 a favor: queda debiendo $100, justo el limite

    assert caso.cuenta(factura).saldo_pendiente == D("100.00")


def test_si_aun_asi_excede_el_limite_se_rechaza_y_el_saldo_a_favor_queda_intacto(db_session):
    caso = Caso(db_session, limite="99.00")
    caso.abonar("100")

    with pytest.raises(ValueError, match="ya descontado su saldo a favor"):
        caso.facturar(10)
    db_session.rollback()

    assert caso.notas() == [(D("100.00"), D("100.00"), "disponible")]
    assert db_session.query(AplicacionNotaCreditoCliente).count() == 0
    assert db_session.query(FacturaVenta).count() == 0


def test_si_falla_el_commit_no_queda_factura_ni_se_gasta_el_saldo(db_session, monkeypatch):
    caso = Caso(db_session)
    caso.abonar("100")
    original = db_session.commit

    def commit_roto():
        raise RuntimeError("se fue la luz")

    monkeypatch.setattr(db_session, "commit", commit_roto)
    with pytest.raises(ValueError):
        caso.facturar(10)
    monkeypatch.setattr(db_session, "commit", original)
    db_session.rollback()

    assert caso.notas() == [(D("100.00"), D("100.00"), "disponible")]
    assert db_session.query(AplicacionNotaCreditoCliente).count() == 0
    assert db_session.query(FacturaVenta).count() == 0


def test_la_consulta_del_limite_informa_el_saldo_a_favor_y_de_que_notas(db_session):
    caso = Caso(db_session)
    caso.abonar("100")

    info = VentaService.consultar_limite_disponible(db_session, caso.cliente.id_cliente, caso.admin.id_usuario)

    assert info["saldo_a_favor"] == D("100.00")
    (nota,) = info["notas_a_favor"]
    assert nota["saldo"] == D("100.00") and nota["numero_nota_credito"] in nota["descripcion"]


def test_dos_facturas_a_la_vez_no_gastan_dos_veces_el_mismo_saldo(db_session, test_engine):
    caso = Caso(db_session)
    caso.abonar("100")
    datos = {
        "id_cliente": caso.cliente.id_cliente,
        "id_usuario": caso.admin.id_usuario,
        "id_vendedor": caso.vendedor.id_vendedor,
        "condicion_pago": "credito",
    }
    id_producto = caso.producto.id_producto
    db_session.commit()
    fabrica = sessionmaker(bind=test_engine, autoflush=False, autocommit=False)

    for ronda in range(1, 4):
        barrera = threading.Barrier(2)
        errores: list = []

        def facturar(barrera=barrera, errores=errores):
            sesion = fabrica()
            try:
                barrera.wait(timeout=20)
                items = [{"id_producto": id_producto, "cantidad": 5, "precio_unitario": "20.00"}]
                VentaService.emitir_factura(sesion, items=items, **datos)
            except Exception as e:
                errores.append(e)
            finally:
                sesion.close()

        hilos = [threading.Thread(target=facturar) for _ in range(2)]
        [h.start() for h in hilos]
        [h.join(timeout=90) for h in hilos]

        assert errores == []
        db_session.expire_all()
        aplicado = sum(a.monto for a in db_session.query(AplicacionNotaCreditoCliente))
        pendiente = sum(c.saldo_pendiente for c in db_session.query(CuentaPorCobrar))
        assert aplicado == D("100.00")  # el anticipo se gasto una sola vez
        assert pendiente == D(200 * ronda - 100)
    caso.cuadra()


# --- anular ----------------------------------------------------------------------------------


def _sin_anuladas_da_lo_mismo(caso, saldo):
    assert caso.relacion()["saldo_final"] == D(saldo)
    assert caso.relacion(incluir_anuladas=False)["saldo_final"] == D(saldo)
    caso.cuadra()


def test_anular_devuelve_el_saldo_a_la_misma_nota_sin_crear_otra(db_session):
    caso = Caso(db_session)
    caso.facturar(5)
    caso.abonar("200")
    factura = caso.facturar(10)
    numero = db_session.query(NotaCreditoCliente).one().numero_nota_credito

    caso.anular(factura)

    assert caso.notas() == [(D("100.00"), D("100.00"), "disponible")]
    assert db_session.query(NotaCreditoCliente).one().numero_nota_credito == numero
    assert (caso.cuenta(factura).estado, caso.cuenta(factura).saldo_pendiente) == ("anulada", D("0.00"))
    (fila,) = db_session.query(AplicacionNotaCreditoCliente).all()
    assert fila.fecha_reversion is not None and fila.revertida_por == caso.admin.id_usuario
    assert caso.panel() == (D("0.00"), D("100.00"))
    _sin_anuladas_da_lo_mismo(caso, "-100.00")

    # La aplicacion revertida tampoco es fila: no mueve el saldo, era solo constancia.
    assert not [f for f in caso.relacion()["filas"] if "Devuelto a la nota" in (f["descripcion"] or "")]
    historial = obtener_historial_cliente(db_session, caso.cliente.id_cliente, caso.admin.id_usuario)
    (en_historial,) = [i for i in historial if i["tipo_transaccion"] == "aplicacion_nota_credito"]
    assert en_historial["monto"] == D("0.00") and "Devuelto a la nota" in en_historial["observaciones"]


def test_anular_con_nota_y_pago_devuelve_las_dos_cosas(db_session):
    """Antes: la anulacion pasaba y el cliente recuperaba solo el pago; lo aplicado de la nota se perdia."""
    caso = Caso(db_session)
    caso.facturar(5)
    caso.abonar("200")
    factura = caso.facturar(10)
    caso.abonar("30")

    caso.anular(factura)

    assert caso.notas() == [(D("100.00"), D("100.00"), "disponible"), (D("30.00"), D("30.00"), "disponible")]
    _sin_anuladas_da_lo_mismo(caso, "-130.00")  # pago 230 y solo compro 100


@pytest.mark.parametrize("pago", [None, "30"], ids=["sin-pago", "con-pago"])
def test_anular_con_una_nota_que_no_viene_de_un_pago(db_session, pago):
    caso = Caso(db_session)
    caso.nota_suelta("100.00")
    antes = caso.relacion()["saldo_final"]
    factura = caso.facturar(10)
    if pago:
        caso.abonar(pago)

    caso.anular(factura)

    assert sum(n[1] for n in caso.notas()) == D("100.00") + D(pago or "0")
    _sin_anuladas_da_lo_mismo(caso, antes - D(pago or "0"))


def test_anular_una_factura_con_nota_aplicada_a_mano_tambien_la_devuelve(db_session):
    """Antes fallaba con un error de clave foranea y la factura no se podia anular."""
    caso = Caso(db_session)
    factura = caso.facturar(10)
    nota = caso.nota_suelta("100.00")
    NotaCreditoService.aplicar_nota_credito_cliente(
        db_session, nota.id_nota_credito, factura.id_factura, D("60.00"), caso.admin.id_usuario
    )
    assert db_session.query(AplicacionNotaCreditoCliente).one().automatica is False

    caso.anular(factura)

    assert caso.notas() == [(D("100.00"), D("100.00"), "disponible")]
    caso.cuadra()


def test_lo_repuesto_se_vuelve_a_aplicar_en_la_siguiente_factura(db_session):
    caso = Caso(db_session)
    caso.facturar(5)
    caso.abonar("200")
    caso.anular(caso.facturar(10))

    factura = caso.facturar(10)

    assert caso.cuenta(factura).saldo_pendiente == D("100.00")
    assert caso.notas() == [(D("100.00"), D("0.00"), "aplicada")]
    assert db_session.query(AplicacionNotaCreditoCliente).count() == 2
    assert len(consultar_aplicaciones_cliente(db_session)) == 1  # la revertida ya no cuenta
    _sin_anuladas_da_lo_mismo(caso, "100.00")


def test_anular_dos_veces_no_repone_dos_veces(db_session):
    caso = Caso(db_session)
    caso.abonar("100")
    factura = caso.facturar(10)
    caso.anular(factura)

    with pytest.raises(ValueError, match="ya esta anulada"):
        caso.anular(factura)
    db_session.rollback()

    assert caso.notas() == [(D("100.00"), D("100.00"), "disponible")]


def test_anular_con_transferencia_conciliada_le_devuelve_ese_dinero(db_session):
    """Antes: sin pagos fallaba con un error de clave foranea; con pagos, lo conciliado se perdia."""
    caso = Caso(db_session)
    factura = caso.facturar(5)
    cuenta_banco = crear_cuenta_bancaria(db_session)
    partida = _crear_partida(db_session, cuenta_banco, caso.admin, D("70.00"))
    OtrosMovimientosService.conciliar_partida(
        db_session,
        partida.id_cuenta,
        caso.cliente.id_cliente,
        caso.cuenta(factura).id_cuenta_por_cobrar,
        D("70.00"),
        caso.admin.id_usuario,
    )

    caso.anular(factura)

    assert caso.notas() == [(D("70.00"), D("70.00"), "disponible")]
    _sin_anuladas_da_lo_mismo(caso, "-70.00")


def test_una_devolucion_parcial_sigue_en_el_historial_aunque_a_la_nota_le_vuelva_saldo(db_session):
    caso = Caso(db_session)
    caso.abonar("100")
    factura = caso.facturar(3)  # usa 60
    nota = db_session.query(NotaCreditoCliente).one()
    supervisor = crear_usuario_admin(db_session)
    NotaCreditoService.devolver_nota_credito_cliente(
        db_session,
        nota.id_nota_credito,
        D("40.00"),
        "efectivo",
        supervisor.id_usuario,
        caso.admin.id_usuario,
        id_caja=caso.caja.id_caja,
    )

    caso.anular(factura)

    assert caso.notas() == [(D("100.00"), D("60.00"), "disponible")]
    historial = obtener_historial_cliente(db_session, caso.cliente.id_cliente, caso.admin.id_usuario)
    (devolucion,) = [i for i in historial if i["tipo_transaccion"] == "devolucion_nota_credito"]
    assert devolucion["monto"] == D("40.00")
    # Sin el comparador historial/relacion: la devolucion es un cargo de la relacion que no es una factura.
    assert caso.relacion()["saldo_final"] == D("-60.00")
    assert caso.relacion(incluir_anuladas=False)["saldo_final"] == D("-60.00")


def test_el_corte_de_antiguedad_no_cuenta_aplicaciones_revertidas(db_session):
    caso = Caso(db_session)
    caso.abonar("100")
    caso.anular(caso.facturar(10))

    assert consultar_aplicaciones_cliente(db_session, desde=datetime.combine(date.today(), datetime.min.time())) == []


@pytest.mark.parametrize("con_deuda", [True, False])
def test_la_descripcion_del_abono_general_queda_en_el_movimiento_del_excedente(db_session, con_deuda):
    caso = Caso(db_session)
    if con_deuda:
        caso.facturar(5)

    PagoService.aplicar_abono_general_cliente(
        db_session,
        caso.cliente.id_cliente,
        D("150"),
        D("40"),
        "efectivo",
        id_caja=caso.caja.id_caja,
        descripcion="ANTICIPO PEDIDO 77",
        id_usuario=caso.admin.id_usuario,
    )

    descripciones = [m.descripcion_movimiento for m in db_session.query(CajaMovimiento)]
    (excedente,) = [d for d in descripciones if d.startswith("Sobreabono (saldo a favor)")]
    assert excedente.endswith(" - ANTICIPO PEDIDO 77")


def test_devolver_el_excedente_de_un_abono_deja_el_estado_de_cuenta_en_cero(db_session):
    caso = Caso(db_session)
    caso.facturar(5)
    caso.abonar("200")  # debia 100: quedan 100 a favor
    nota = db_session.query(NotaCreditoCliente).one()
    assert caso.relacion()["saldo_final"] == D("-100.00")

    NotaCreditoService.devolver_nota_credito_cliente(
        db_session,
        nota.id_nota_credito,
        D("100"),
        "efectivo",
        caso.admin.id_usuario,
        caso.admin.id_usuario,
        id_caja=caso.caja.id_caja,
    )

    relacion = caso.relacion()
    assert (relacion["saldo_final"], relacion["saldo_a_favor"]) == (D("0.00"), D("0.00"))


def _linea_de_tiempo(caso):
    """ "Todos los movimientos" tal como lo ordena la ventana del historial."""
    historial = obtener_historial_cliente(caso.db, caso.cliente.id_cliente, caso.admin.id_usuario)
    return _ordenar_historial(historial, ocultar_pagadas=False, por_fecha=True)


def test_el_historial_muestra_en_orden_cuando_quedo_el_saldo_a_favor_y_cuando_se_aplico(db_session):
    caso = Caso(db_session)
    caso.abonar("30")  # sin deuda: todo queda a favor
    primera = caso.facturar(5)  # $100, usa los $30
    segunda = caso.facturar(1)

    filas = _linea_de_tiempo(caso)

    assert [(f["tipo_transaccion"], f["monto"]) for f in filas] == [
        ("nota_credito", D("30.00")),
        ("factura", D("100.00")),
        ("aplicacion_nota_credito", D("-30.00")),
        ("factura", D("20.00")),
    ]
    assert [f["id_factura"] for f in filas[1:]] == [primera.id_factura, primera.id_factura, segunda.id_factura]
    assert filas[0]["observaciones"].startswith("Pago por encima de la deuda")
    assert filas[2]["observaciones"].startswith(f"En {primera.numero_factura}")


def test_cada_devolucion_sale_en_el_historial_el_dia_que_se_hizo(db_session):
    caso = Caso(db_session)
    caso.abonar("100")
    nota = db_session.query(NotaCreditoCliente).one()
    caso.facturar(1)  # usa $20
    for monto in ("30", "10"):
        NotaCreditoService.devolver_nota_credito_cliente(
            db_session,
            nota.id_nota_credito,
            D(monto),
            "efectivo",
            caso.admin.id_usuario,
            caso.admin.id_usuario,
            id_caja=caso.caja.id_caja,
        )

    filas = _linea_de_tiempo(caso)

    assert [(f["tipo_transaccion"], f["monto"]) for f in filas] == [
        ("nota_credito", D("100.00")),
        ("factura", D("20.00")),
        ("aplicacion_nota_credito", D("-20.00")),
        ("devolucion_nota_credito", D("30.00")),
        ("devolucion_nota_credito", D("10.00")),
    ]
