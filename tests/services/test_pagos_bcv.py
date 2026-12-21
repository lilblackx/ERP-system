"""Pagos de cuentas por cobrar BCV: deben dejar fila de pago, ingreso en la caja/cuenta de
destino y aparecer en el historial del cliente (antes solo bajaban el saldo de la cuenta)."""

from datetime import date, datetime, timedelta
from decimal import Decimal

import pytest

from app.db.models import BancoMovimiento, Caja, CajaMovimiento, CuentaPorCobrarBCV, PagoCobroBCV
from app.services.historial_cliente import obtener_historial_cliente
from app.services.pagos_bcv import PagoBCVService
from app.services.tesoreria import CajaService
from app.services.ventas import VentaService
from tests.factories import (
    crear_caja,
    crear_cliente,
    crear_cuenta_bancaria,
    crear_precio_producto,
    crear_producto,
    crear_usuario_admin,
    crear_vendedor,
)


def _emitir_credito_bcv(session, admin, cliente=None, precio="100.00", porcentaje="10"):
    vendedor = crear_vendedor(session)
    producto = crear_producto(session, cantidad_unidad=100)
    crear_precio_producto(session, producto, precio)
    cliente = cliente or crear_cliente(session, limite_credito=Decimal("100000.00"))
    factura = VentaService.emitir_factura(
        session,
        id_cliente=cliente.id_cliente,
        id_usuario=admin.id_usuario,
        id_vendedor=vendedor.id_vendedor,
        condicion_pago="credito",
        items=[{"id_producto": producto.id_producto, "cantidad": 1, "precio_unitario": precio}],
        porcentaje_bcv=Decimal(porcentaje),
    )
    cuenta = session.query(CuentaPorCobrarBCV).filter_by(id_factura=factura.id_factura).one()
    return factura, cuenta, cliente


def _caja_abierta(session, admin):
    caja = crear_caja(session)
    CajaService.abrir_caja(session, caja.id_caja, id_usuario=admin.id_usuario, saldo_apertura=0)
    return caja


# ── Cobro individual ────────────────────────────────────────────────────────


def test_cobro_bcv_por_banco_registra_pago_y_abono_en_la_cuenta(db_session):
    admin = crear_usuario_admin(db_session)
    _, cuenta, _ = _emitir_credito_bcv(db_session, admin)
    banco = crear_cuenta_bancaria(db_session, saldo_total_banco=Decimal("500.00"))
    saldo_inicial = cuenta.saldo_pendiente

    PagoBCVService.registrar_pago_cobro_bcv(
        db_session,
        id_cuenta_por_cobrar=cuenta.id_cuenta_por_cobrar,
        monto=Decimal("30.00"),
        metodo_pago="transferencia",
        monto_moneda_origen=Decimal("1200.00"),
        monto_bolivares=Decimal("1200.00"),
        tasa_cambio=Decimal("40.00"),
        id_cuenta_bancaria=banco.id_cuenta,
        referencia="REF-1",
        id_usuario=admin.id_usuario,
    )

    db_session.refresh(cuenta)
    assert cuenta.saldo_pendiente == saldo_inicial - Decimal("30.00")
    assert cuenta.estado == "parcial"

    pago = db_session.query(PagoCobroBCV).one()
    assert pago.id_cuenta_por_cobrar == cuenta.id_cuenta_por_cobrar
    assert pago.monto == Decimal("30.00")
    assert pago.monto_bolivares == Decimal("1200.00")
    assert pago.tasa_cambio == Decimal("40.00")
    assert pago.id_cuenta_bancaria == banco.id_cuenta

    movimiento = db_session.query(BancoMovimiento).filter_by(id_cuenta=banco.id_cuenta).one()
    assert movimiento.tipo_movimiento == "abono"
    assert movimiento.monto_movimiento == Decimal("30.00")
    assert movimiento.monto_bolivares == Decimal("1200.00")
    assert movimiento.referencia_movimiento == "REF-1"
    assert movimiento.id_pago_cobro_bcv == pago.id_pago_cobro_bcv
    assert "Cobro a cliente BCV" in movimiento.descripcion_movimiento

    db_session.refresh(banco)
    assert banco.saldo_total_banco == Decimal("530.00")  # lo suma trg_banco_movimientos_saldo


def test_cobro_bcv_por_caja_registra_entrada(db_session):
    admin = crear_usuario_admin(db_session)
    _, cuenta, _ = _emitir_credito_bcv(db_session, admin)
    caja = _caja_abierta(db_session, admin)

    PagoBCVService.registrar_pago_cobro_bcv(
        db_session,
        id_cuenta_por_cobrar=cuenta.id_cuenta_por_cobrar,
        monto=Decimal("25.00"),
        metodo_pago="efectivo",
        id_caja=caja.id_caja,
        id_usuario=admin.id_usuario,
    )

    pago = db_session.query(PagoCobroBCV).one()
    movimiento = (
        db_session.query(CajaMovimiento).filter_by(id_caja=caja.id_caja, id_pago_cobro_bcv=pago.id_pago_cobro_bcv).one()
    )
    assert movimiento.tipo_movimiento == "entrada"
    assert movimiento.monto_movimiento == Decimal("25.00")


def test_cobro_bcv_total_deja_la_cuenta_pagada(db_session):
    admin = crear_usuario_admin(db_session)
    _, cuenta, _ = _emitir_credito_bcv(db_session, admin)
    caja = _caja_abierta(db_session, admin)

    PagoBCVService.registrar_pago_cobro_bcv(
        db_session,
        id_cuenta_por_cobrar=cuenta.id_cuenta_por_cobrar,
        monto=cuenta.saldo_pendiente,
        metodo_pago="efectivo",
        id_caja=caja.id_caja,
        id_usuario=admin.id_usuario,
    )

    db_session.refresh(cuenta)
    assert cuenta.saldo_pendiente == Decimal("0.00")
    assert cuenta.estado == "pagada"


def test_cobro_bcv_a_caja_sin_turno_abierto_falla_y_no_toca_nada(db_session):
    admin = crear_usuario_admin(db_session)
    _, cuenta, _ = _emitir_credito_bcv(db_session, admin)
    caja_cerrada = crear_caja(db_session)  # nunca se abrio
    saldo_inicial = cuenta.saldo_pendiente

    with pytest.raises(ValueError, match="turno abierto"):
        PagoBCVService.registrar_pago_cobro_bcv(
            db_session,
            id_cuenta_por_cobrar=cuenta.id_cuenta_por_cobrar,
            monto=Decimal("10.00"),
            metodo_pago="efectivo",
            id_caja=caja_cerrada.id_caja,
            id_usuario=admin.id_usuario,
        )

    db_session.refresh(cuenta)
    assert cuenta.saldo_pendiente == saldo_inicial
    assert db_session.query(PagoCobroBCV).count() == 0
    assert db_session.query(CajaMovimiento).filter_by(id_caja=caja_cerrada.id_caja).count() == 0


def test_cobro_bcv_excedido_falla(db_session):
    admin = crear_usuario_admin(db_session)
    _, cuenta, _ = _emitir_credito_bcv(db_session, admin)
    caja = _caja_abierta(db_session, admin)

    with pytest.raises(ValueError, match="excede el saldo"):
        PagoBCVService.registrar_pago_cobro_bcv(
            db_session,
            id_cuenta_por_cobrar=cuenta.id_cuenta_por_cobrar,
            monto=cuenta.saldo_pendiente + Decimal("1.00"),
            metodo_pago="efectivo",
            id_caja=caja.id_caja,
            id_usuario=admin.id_usuario,
        )
    assert db_session.query(PagoCobroBCV).count() == 0


# ── Abono general ───────────────────────────────────────────────────────────


def test_abono_general_bcv_registra_un_pago_por_factura_y_el_ingreso_total(db_session):
    admin = crear_usuario_admin(db_session)
    cliente = crear_cliente(db_session, limite_credito=Decimal("100000.00"))
    _, cuenta1, _ = _emitir_credito_bcv(db_session, admin, cliente=cliente, precio="100.00")
    _, cuenta2, _ = _emitir_credito_bcv(db_session, admin, cliente=cliente, precio="100.00")
    banco = crear_cuenta_bancaria(db_session, saldo_total_banco=Decimal("0.00"))
    # Mas que la primera factura, para que reparta (FIFO) entre las dos.
    abono = cuenta1.saldo_pendiente + Decimal("20.00")

    resultado = PagoBCVService.aplicar_abono_general_cliente_bcv(
        db_session,
        id_cliente=cliente.id_cliente,
        monto_abono=abono,
        tasa_cambio=Decimal("40.00"),
        metodo_pago="transferencia",
        id_cuenta_bancaria=banco.id_cuenta,
        id_usuario=admin.id_usuario,
    )

    assert resultado["monto_total_aplicado"] == abono
    pagos = db_session.query(PagoCobroBCV).order_by(PagoCobroBCV.id_pago_cobro_bcv).all()
    assert len(pagos) == 2
    assert sum((p.monto for p in pagos), Decimal("0")) == abono
    assert all(p.tasa_cambio == Decimal("40.00") for p in pagos)
    assert pagos[0].monto_bolivares == (pagos[0].monto * Decimal("40")).quantize(Decimal("0.01"))

    movimientos = db_session.query(BancoMovimiento).filter_by(id_cuenta=banco.id_cuenta).all()
    assert sum((m.monto_movimiento for m in movimientos), Decimal("0")) == abono
    db_session.refresh(banco)
    assert banco.saldo_total_banco == abono


def test_abono_general_bcv_usa_la_misma_fecha_en_todos_los_pagos(db_session):
    """El estado de cuenta reconoce un abono por la fecha compartida de sus pagos: si cada pago tuviera la suya, el
    abono saldria como varios pagos sueltos."""
    admin = crear_usuario_admin(db_session)
    cliente = crear_cliente(db_session, limite_credito=Decimal("100000.00"))
    _, cuenta1, _ = _emitir_credito_bcv(db_session, admin, cliente=cliente, precio="100.00")
    _emitir_credito_bcv(db_session, admin, cliente=cliente, precio="100.00")
    banco = crear_cuenta_bancaria(db_session, saldo_total_banco=Decimal("0.00"))

    PagoBCVService.aplicar_abono_general_cliente_bcv(
        db_session,
        id_cliente=cliente.id_cliente,
        monto_abono=cuenta1.saldo_pendiente + Decimal("20.00"),
        tasa_cambio=Decimal("40.00"),
        metodo_pago="transferencia",
        id_cuenta_bancaria=banco.id_cuenta,
        id_usuario=admin.id_usuario,
    )

    pagos = db_session.query(PagoCobroBCV).all()
    assert len(pagos) == 2
    assert len({p.fecha_pago for p in pagos}) == 1


def test_abono_general_bcv_sobreabono_tambien_ingresa_el_excedente(db_session):
    admin = crear_usuario_admin(db_session)
    _, cuenta, cliente = _emitir_credito_bcv(db_session, admin)
    banco = crear_cuenta_bancaria(db_session, saldo_total_banco=Decimal("0.00"))
    deuda = cuenta.saldo_pendiente
    abono = deuda + Decimal("15.00")

    resultado = PagoBCVService.aplicar_abono_general_cliente_bcv(
        db_session,
        id_cliente=cliente.id_cliente,
        monto_abono=abono,
        tasa_cambio=Decimal("40.00"),
        metodo_pago="transferencia",
        id_cuenta_bancaria=banco.id_cuenta,
        id_usuario=admin.id_usuario,
    )

    assert resultado["es_sobreabono"] is True
    assert resultado["saldo_restante"] == Decimal("15.00")
    db_session.refresh(banco)
    # Entro todo el dinero: la deuda cobrada + el excedente que quedo como saldo a favor.
    assert banco.saldo_total_banco == abono
    descripciones = [m.descripcion_movimiento for m in db_session.query(BancoMovimiento).all()]
    assert any("Sobreabono BCV" in d for d in descripciones)


# ── Factura de contado con porcentaje BCV ───────────────────────────────────


def test_factura_de_contado_con_bcv_ingresa_el_dinero_a_la_caja(db_session):
    admin = crear_usuario_admin(db_session)
    vendedor = crear_vendedor(db_session)
    producto = crear_producto(db_session, cantidad_unidad=100)
    crear_precio_producto(db_session, producto, "100.00")
    cliente = crear_cliente(db_session)
    caja = Caja(
        nombre_caja="Caja contado BCV",
        estado_caja="ABIERTA",
        saldo_apertura=Decimal("0.00"),
        fecha_apertura=datetime.now(),
    )
    db_session.add(caja)
    db_session.commit()
    db_session.refresh(caja)

    factura = VentaService.emitir_factura(
        db_session,
        id_cliente=cliente.id_cliente,
        id_usuario=admin.id_usuario,
        id_vendedor=vendedor.id_vendedor,
        condicion_pago="contado",
        items=[{"id_producto": producto.id_producto, "cantidad": 1, "precio_unitario": "100.00"}],
        pagos=[
            {
                "metodo_pago": "efectivo",
                "moneda": "USD",
                "monto_moneda_origen": Decimal("500.00"),
                "id_caja": caja.id_caja,
            }
        ],
        porcentaje_bcv=Decimal("10"),
    )

    cuenta = db_session.query(CuentaPorCobrarBCV).filter_by(id_factura=factura.id_factura).one()
    assert cuenta.estado == "pagada"
    pago = db_session.query(PagoCobroBCV).one()
    assert pago.id_cuenta_por_cobrar == cuenta.id_cuenta_por_cobrar
    # El pago aplicado es lo que cubria la cuenta BCV; el resto fue vuelto.
    assert 0 < pago.monto <= Decimal("500.00")

    entradas = (
        db_session.query(CajaMovimiento)
        .filter_by(id_caja=caja.id_caja, id_pago_cobro_bcv=pago.id_pago_cobro_bcv, tipo_movimiento="entrada")
        .all()
    )
    assert len(entradas) == 1
    assert entradas[0].monto_movimiento == pago.monto


def test_venta_de_contado_con_articulo_bcv_sin_porcentaje_ingresa_el_dinero_una_sola_vez(db_session):
    """Con un articulo BCV (sin porcentaje) los pagos se aplican a la cuenta BCV. El bloque de contado de la cuenta
    original no debe volver a registrar ese mismo dinero como "excedente (vuelto pendiente)"."""
    admin = crear_usuario_admin(db_session)
    vendedor = crear_vendedor(db_session)
    producto = crear_producto(db_session, cantidad_unidad=100, articulo_bcv=True)
    crear_precio_producto(db_session, producto, "100.00")
    cliente = crear_cliente(db_session)
    caja = _caja_abierta(db_session, admin)

    factura = VentaService.emitir_factura(
        db_session,
        id_cliente=cliente.id_cliente,
        id_usuario=admin.id_usuario,
        id_vendedor=vendedor.id_vendedor,
        condicion_pago="contado",
        items=[{"id_producto": producto.id_producto, "cantidad": 1, "precio_unitario": "100.00"}],
        pagos=[
            {
                "metodo_pago": "efectivo",
                "moneda": "USD",
                "monto_moneda_origen": Decimal("100.00"),
                "id_caja": caja.id_caja,
            }
        ],
    )

    cuenta = db_session.query(CuentaPorCobrarBCV).filter_by(id_factura=factura.id_factura).one()
    entradas = db_session.query(CajaMovimiento).filter_by(id_caja=caja.id_caja, tipo_movimiento="entrada").all()
    assert cuenta.estado == "pagada"
    assert [m.monto_movimiento for m in entradas] == [Decimal("100.00")]
    assert not any("Excedente" in (m.descripcion_movimiento or "") for m in entradas)


# ── Historial del cliente ───────────────────────────────────────────────────


def test_historial_muestra_el_pago_bcv_y_el_saldo_real_de_la_factura(db_session):
    admin = crear_usuario_admin(db_session)
    factura, cuenta, cliente = _emitir_credito_bcv(db_session, admin)
    caja = _caja_abierta(db_session, admin)
    PagoBCVService.registrar_pago_cobro_bcv(
        db_session,
        id_cuenta_por_cobrar=cuenta.id_cuenta_por_cobrar,
        monto=Decimal("40.00"),
        metodo_pago="efectivo",
        id_caja=caja.id_caja,
        id_usuario=admin.id_usuario,
    )
    db_session.refresh(cuenta)

    historial = obtener_historial_cliente(db_session, cliente.id_cliente, admin.id_usuario)

    facturas = [h for h in historial if h["tipo_transaccion"] == "factura"]
    pagos = [h for h in historial if h["tipo_transaccion"] == "pago"]
    assert len(pagos) == 1
    assert pagos[0]["monto"] == Decimal("-40.00")
    assert pagos[0]["numero_factura"] == factura.numero_factura
    assert pagos[0]["metodo_pago"] == "efectivo"
    # La cuenta normal queda en 0 a proposito: el saldo de la factura es el de la cuenta BCV.
    assert facturas[0]["saldo_corrido"] == cuenta.saldo_pendiente
    assert cuenta.saldo_pendiente > 0


# ── Saldo vencido en el listado agrupado por cliente ──────────────────────────────────


def _agrupado(session, admin):
    return PagoBCVService.listar_cuentas_por_cobrar_bcv_agrupadas(session, id_usuario=admin.id_usuario)["items"]


def test_agrupado_bcv_saldo_vencido_suma_solo_las_cuentas_vencidas(db_session):
    admin = crear_usuario_admin(db_session)
    _, vencida, cliente = _emitir_credito_bcv(db_session, admin, precio="100.00")
    _, vigente, _ = _emitir_credito_bcv(db_session, admin, cliente=cliente, precio="60.00")
    vencida.fecha_vencimiento = date.today() - timedelta(days=3)
    vigente.fecha_vencimiento = date.today() + timedelta(days=10)
    db_session.commit()

    fila = next(f for f in _agrupado(db_session, admin) if f.id_cliente == cliente.id_cliente)

    assert fila.saldo_pendiente == vencida.saldo_pendiente + vigente.saldo_pendiente
    assert fila.saldo_vencido_bcv == vencida.saldo_pendiente


def test_agrupado_bcv_sin_cuentas_vencidas_saldo_vencido_es_cero(db_session):
    admin = crear_usuario_admin(db_session)
    _, cuenta, cliente = _emitir_credito_bcv(db_session, admin)
    cuenta.fecha_vencimiento = date.today() + timedelta(days=5)
    db_session.commit()

    fila = next(f for f in _agrupado(db_session, admin) if f.id_cliente == cliente.id_cliente)

    assert fila.saldo_vencido_bcv == Decimal("0.00")


def test_agrupado_bcv_el_vencimiento_hoy_no_cuenta_como_vencido(db_session):
    admin = crear_usuario_admin(db_session)
    _, cuenta, cliente = _emitir_credito_bcv(db_session, admin)
    cuenta.fecha_vencimiento = date.today()
    db_session.commit()

    fila = next(f for f in _agrupado(db_session, admin) if f.id_cliente == cliente.id_cliente)

    assert fila.saldo_vencido_bcv == Decimal("0.00")


def test_agrupado_bcv_cobro_parcial_reduce_el_saldo_vencido(db_session):
    admin = crear_usuario_admin(db_session)
    _, cuenta, cliente = _emitir_credito_bcv(db_session, admin)
    cuenta.fecha_vencimiento = date.today() - timedelta(days=1)
    db_session.commit()
    saldo_inicial = cuenta.saldo_pendiente
    caja = _caja_abierta(db_session, admin)

    PagoBCVService.registrar_pago_cobro_bcv(
        db_session,
        id_cuenta_por_cobrar=cuenta.id_cuenta_por_cobrar,
        monto=Decimal("4.00"),
        metodo_pago="efectivo",
        id_caja=caja.id_caja,
        id_usuario=admin.id_usuario,
    )

    fila = next(f for f in _agrupado(db_session, admin) if f.id_cliente == cliente.id_cliente)
    assert fila.saldo_vencido_bcv == saldo_inicial - Decimal("4.00")


def test_agrupado_bcv_cuenta_pagada_no_aporta_saldo_vencido(db_session):
    admin = crear_usuario_admin(db_session)
    _, cuenta, cliente = _emitir_credito_bcv(db_session, admin)
    _, otra, _ = _emitir_credito_bcv(db_session, admin, cliente=cliente, precio="50.00")
    cuenta.fecha_vencimiento = date.today() - timedelta(days=2)
    otra.fecha_vencimiento = date.today() - timedelta(days=2)
    db_session.commit()
    caja = _caja_abierta(db_session, admin)
    PagoBCVService.registrar_pago_cobro_bcv(
        db_session,
        id_cuenta_por_cobrar=cuenta.id_cuenta_por_cobrar,
        monto=cuenta.saldo_pendiente,
        metodo_pago="efectivo",
        id_caja=caja.id_caja,
        id_usuario=admin.id_usuario,
    )
    db_session.refresh(otra)

    fila = next(f for f in _agrupado(db_session, admin) if f.id_cliente == cliente.id_cliente)

    assert fila.saldo_vencido_bcv == otra.saldo_pendiente


# ── Estado, total y anulacion de facturas BCV ──────────────────────────────


def _cobrar_bcv(session, admin, cuenta, monto):
    caja = _caja_abierta(session, admin)
    PagoBCVService.registrar_pago_cobro_bcv(
        session,
        id_cuenta_por_cobrar=cuenta.id_cuenta_por_cobrar,
        monto=Decimal(monto),
        metodo_pago="efectivo",
        monto_moneda_origen=Decimal(monto),
        id_caja=caja.id_caja,
        id_usuario=admin.id_usuario,
    )


def test_factura_bcv_credito_cobrada_se_lista_como_pagada(db_session):
    admin = crear_usuario_admin(db_session)
    factura, cuenta, _ = _emitir_credito_bcv(db_session, admin)
    _cobrar_bcv(db_session, admin, cuenta, cuenta.saldo_pendiente)

    listado = VentaService.listar_facturas(db_session, id_usuario=admin.id_usuario)
    (fila,) = [f for f in listado["items"] if f.id_factura == factura.id_factura]
    detalle = VentaService.obtener_factura(db_session, factura.id_factura, id_usuario=admin.id_usuario)

    assert fila.estado_visual == "PAGADA"
    assert detalle["factura"].estado_visual == "PAGADA"


def test_anular_factura_bcv_cierra_la_cuenta_bcv_y_devuelve_lo_cobrado_como_nota_de_credito(db_session):
    from app.db.models import NotaCreditoCliente

    admin = crear_usuario_admin(db_session)
    factura, cuenta, cliente = _emitir_credito_bcv(db_session, admin)
    _cobrar_bcv(db_session, admin, cuenta, "40.00")

    VentaService.anular_factura(db_session, factura.id_factura, id_usuario=admin.id_usuario, motivo="Error de carga")

    db_session.refresh(cuenta)
    assert cuenta.estado == "anulada"
    assert cuenta.saldo_pendiente == Decimal("0.00")
    nota = db_session.query(NotaCreditoCliente).filter_by(id_factura_origen=factura.id_factura).one()
    assert nota.monto == Decimal("40.00")
    assert nota.id_cliente == cliente.id_cliente


def test_anular_factura_bcv_sin_cobros_no_deja_deuda(db_session):
    admin = crear_usuario_admin(db_session)
    factura, cuenta, _ = _emitir_credito_bcv(db_session, admin)

    VentaService.anular_factura(db_session, factura.id_factura, id_usuario=admin.id_usuario, motivo="Error de carga")

    db_session.refresh(cuenta)
    assert cuenta.estado == "anulada"
    assert cuenta.saldo_pendiente == Decimal("0.00")


def test_abono_general_bcv_por_zelle_sin_tasa_aplica_en_dolares_sin_equivalente_en_bolivares(db_session):
    admin = crear_usuario_admin(db_session)
    cliente = crear_cliente(db_session, limite_credito=Decimal("100000.00"))
    _emitir_credito_bcv(db_session, admin, cliente=cliente, precio="100.00")
    cuenta = crear_cuenta_bancaria(db_session, saldo_total_banco=Decimal("0.00"), moneda="USD")

    resultado = PagoBCVService.aplicar_abono_general_cliente_bcv(
        db_session,
        id_cliente=cliente.id_cliente,
        monto_abono=Decimal("20.00"),
        tasa_cambio=None,
        metodo_pago="zelle",
        id_cuenta_bancaria=cuenta.id_cuenta,
        id_usuario=admin.id_usuario,
    )

    assert resultado["monto_total_aplicado"] == Decimal("20.00")
    pago = db_session.query(PagoCobroBCV).one()
    assert pago.monto_bolivares is None and pago.tasa_cambio is None
    db_session.refresh(cuenta)
    assert cuenta.saldo_total_banco == Decimal("20.00") and cuenta.saldo_total_banco_bs == Decimal("0.00")


def test_abono_general_bcv_sin_tasa_sigue_siendo_obligatorio_con_transferencia(db_session):
    admin = crear_usuario_admin(db_session)
    cliente = crear_cliente(db_session, limite_credito=Decimal("100000.00"))
    _emitir_credito_bcv(db_session, admin, cliente=cliente, precio="100.00")
    cuenta = crear_cuenta_bancaria(db_session, saldo_total_banco=Decimal("0.00"))

    with pytest.raises(ValueError, match="tasa de cambio debe ser mayor a cero"):
        PagoBCVService.aplicar_abono_general_cliente_bcv(
            db_session,
            id_cliente=cliente.id_cliente,
            monto_abono=Decimal("20.00"),
            tasa_cambio=None,
            metodo_pago="transferencia",
            id_cuenta_bancaria=cuenta.id_cuenta,
            id_usuario=admin.id_usuario,
        )


# ── Filtro por vendedor del listado agrupado de CxC BCV ───────────────────────────────────────────────────────


def _clientes_de_dos_vendedores_con_deuda_bcv(db_session, admin):
    vendedor_a = crear_vendedor(db_session, nombre_vendedor="Vendedor A")
    vendedor_b = crear_vendedor(db_session, nombre_vendedor="Vendedor B")
    cliente_a = crear_cliente(
        db_session,
        limite_credito=Decimal("100000.00"),
        vendedor_cliente=vendedor_a.id_vendedor,
        nombre_razon_social="Cliente A",
    )
    cliente_b = crear_cliente(
        db_session,
        limite_credito=Decimal("100000.00"),
        vendedor_cliente=vendedor_b.id_vendedor,
        nombre_razon_social="Cliente B",
    )
    _emitir_credito_bcv(db_session, admin, cliente=cliente_a, precio="100.00")
    _emitir_credito_bcv(db_session, admin, cliente=cliente_b, precio="50.00")
    return vendedor_a, vendedor_b, cliente_a, cliente_b


def test_listado_bcv_agrupado_filtra_por_el_vendedor_del_cliente(db_session):
    admin = crear_usuario_admin(db_session)
    vendedor_a, vendedor_b, cliente_a, cliente_b = _clientes_de_dos_vendedores_con_deuda_bcv(db_session, admin)

    de_a = PagoBCVService.listar_cuentas_por_cobrar_bcv_agrupadas(
        db_session, id_usuario=admin.id_usuario, id_vendedor=vendedor_a.id_vendedor
    )
    de_b = PagoBCVService.listar_cuentas_por_cobrar_bcv_agrupadas(
        db_session, id_usuario=admin.id_usuario, id_vendedor=vendedor_b.id_vendedor
    )
    todos = PagoBCVService.listar_cuentas_por_cobrar_bcv_agrupadas(db_session, id_usuario=admin.id_usuario)

    assert [i.id_cliente for i in de_a["items"]] == [cliente_a.id_cliente] and de_a["total"] == 1
    assert [i.id_cliente for i in de_b["items"]] == [cliente_b.id_cliente]
    assert {i.id_cliente for i in todos["items"]} == {cliente_a.id_cliente, cliente_b.id_cliente}


def test_listado_bcv_agrupado_sin_vendedor_o_con_vendedor_cero_no_filtra(db_session):
    admin = crear_usuario_admin(db_session)
    _clientes_de_dos_vendedores_con_deuda_bcv(db_session, admin)

    sin_filtro = PagoBCVService.listar_cuentas_por_cobrar_bcv_agrupadas(
        db_session, id_usuario=admin.id_usuario, id_vendedor=None
    )
    cero = PagoBCVService.listar_cuentas_por_cobrar_bcv_agrupadas(
        db_session, id_usuario=admin.id_usuario, id_vendedor=0
    )

    assert sin_filtro["total"] == cero["total"] == 2  # el "Todos los vendedores" del combo manda None


def test_listado_bcv_agrupado_vendedor_sin_clientes_con_deuda_queda_vacio(db_session):
    admin = crear_usuario_admin(db_session)
    _clientes_de_dos_vendedores_con_deuda_bcv(db_session, admin)
    otro = crear_vendedor(db_session, nombre_vendedor="Sin cartera")

    resultado = PagoBCVService.listar_cuentas_por_cobrar_bcv_agrupadas(
        db_session, id_usuario=admin.id_usuario, id_vendedor=otro.id_vendedor
    )

    assert resultado["items"] == [] and resultado["total"] == 0


def test_listado_bcv_agrupado_combina_vendedor_busqueda_y_totales(db_session):
    admin = crear_usuario_admin(db_session)
    vendedor_a, _vb, cliente_a, _cb = _clientes_de_dos_vendedores_con_deuda_bcv(db_session, admin)

    acierta = PagoBCVService.listar_cuentas_por_cobrar_bcv_agrupadas(
        db_session, id_usuario=admin.id_usuario, id_vendedor=vendedor_a.id_vendedor, busqueda="Cliente A"
    )
    no_acierta = PagoBCVService.listar_cuentas_por_cobrar_bcv_agrupadas(
        db_session, id_usuario=admin.id_usuario, id_vendedor=vendedor_a.id_vendedor, busqueda="Cliente B"
    )

    assert [i.id_cliente for i in acierta["items"]] == [cliente_a.id_cliente]
    assert acierta["items"][0].saldo_pendiente > 0
    assert no_acierta["items"] == []


def test_listar_agrupadas_bcv_el_saldo_total_suma_todas_las_paginas_y_respeta_el_filtro(db_session):
    """El rotulo del panel muestra la deuda de TODOS los clientes filtrados, no solo la de la pagina visible."""
    admin = crear_usuario_admin(db_session)
    for nombre, precio in (("Andes", "100.00"), ("Barinas", "200.00"), ("Coro", "300.00")):
        cliente = crear_cliente(db_session, limite_credito=Decimal("100000.00"), nombre_razon_social=nombre)
        _emitir_credito_bcv(db_session, admin, cliente=cliente, precio=precio)

    def listar(**filtros):
        return PagoBCVService.listar_cuentas_por_cobrar_bcv_agrupadas(
            db_session, id_usuario=admin.id_usuario, **filtros
        )

    todos = listar()
    primera = listar(pagina=1, por_pagina=2)
    segunda = listar(pagina=2, por_pagina=2)
    filtrado = listar(busqueda="Coro", por_pagina=2)

    total = sum(i.saldo_pendiente for i in todos["items"])
    assert total > 0
    assert len(primera["items"]) == 2
    assert primera["saldo_total_general"] == total
    assert segunda["saldo_total_general"] == total
    assert filtrado["saldo_total_general"] == filtrado["items"][0].saldo_pendiente
    assert listar(busqueda="no existe")["saldo_total_general"] == Decimal("0.00")


@pytest.mark.parametrize("con_deuda", [True, False])
def test_la_descripcion_del_abono_general_bcv_queda_en_el_movimiento_del_excedente(db_session, con_deuda):
    admin = crear_usuario_admin(db_session)
    if con_deuda:
        _, cuenta, cliente = _emitir_credito_bcv(db_session, admin)
        monto = cuenta.saldo_pendiente + Decimal("15.00")
    else:
        cliente = crear_cliente(db_session)
        monto = Decimal("15.00")
    caja = _caja_abierta(db_session, admin)

    PagoBCVService.aplicar_abono_general_cliente_bcv(
        db_session,
        id_cliente=cliente.id_cliente,
        monto_abono=monto,
        tasa_cambio=Decimal("40.00"),
        metodo_pago="efectivo",
        id_caja=caja.id_caja,
        descripcion="ANTICIPO PEDIDO 77",
        id_usuario=admin.id_usuario,
    )

    descripciones = [m.descripcion_movimiento for m in db_session.query(CajaMovimiento)]
    (excedente,) = [d for d in descripciones if d.startswith("Sobreabono BCV")]
    assert excedente.endswith(" - ANTICIPO PEDIDO 77")
