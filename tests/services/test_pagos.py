"""Pruebas de PagoService, que aplica pagos_cobros/pagos_proveedores contra sus
cuentas por cobrar/pagar. Ver la nota en trg_pagos_cobros_io (schema_sqlserver.sql)
sobre por que estos triggers necesitan un SELECT final para que SQLAlchemy pueda
leer el id autogenerado con session.add(...) + commit() como cualquier otro modelo.
"""

from datetime import date, datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy.exc import ProgrammingError

from app.db.models import BancoMovimiento, CajaMovimiento, PagoCobro, PagoProveedor
from app.services.compras import CompraService
from app.services.notas_credito import NotaCreditoService
from app.services.pagos import PagoService
from app.services.permisos import PermisoDenegadoError
from app.services.tesoreria import CajaService
from app.services.ventas import VentaService
from tests.factories import (
    crear_caja,
    crear_cliente,
    crear_cuenta_bancaria,
    crear_precio_producto,
    crear_producto,
    crear_proveedor,
    crear_usuario_admin,
    crear_vendedor,
    pago_contado,
)


def _crear_cxc(session, saldo: Decimal):
    """Devuelve (cxc, admin): admin es un actor autorizado listo para usar en
    abrir_caja/registrar_pago_cobro en el test que llama esto."""
    admin = crear_usuario_admin(session)
    vendedor = crear_vendedor(session)
    producto = crear_producto(session, cantidad_unidad=100)
    crear_precio_producto(session, producto, str(saldo))
    cliente = crear_cliente(session, limite_credito=saldo * 2)
    factura = VentaService.emitir_factura(
        session,
        id_cliente=cliente.id_cliente,
        id_usuario=admin.id_usuario,
        id_vendedor=vendedor.id_vendedor,
        condicion_pago="credito",
        items=[
            {
                "id_producto": producto.id_producto,
                "cantidad": 1,
                "precio_unitario": str(saldo),
            }
        ],
    )
    from app.db.models import CuentaPorCobrar

    return (
        session.query(CuentaPorCobrar).filter_by(id_factura=factura.id_factura).one(),
        admin,
    )


def _crear_cxp(session, saldo: Decimal):
    """Devuelve (cxp, admin), igual que _crear_cxc."""
    admin = crear_usuario_admin(session)
    producto = crear_producto(session, cantidad_unidad=100)
    proveedor = crear_proveedor(session, limite_credito=saldo * 2)
    compra = CompraService.registrar_compra(
        session,
        id_proveedor=proveedor.id_proveedor,
        id_usuario=admin.id_usuario,
        condicion_pago="credito",
        items=[
            {
                "id_producto": producto.id_producto,
                "cantidad": 1,
                "costo_unitario": str(saldo),
            }
        ],
    )
    from app.db.models import CuentaPorPagar

    return (
        session.query(CuentaPorPagar).filter_by(id_compra=compra.id_compra).one(),
        admin,
    )


# --- registrar_pago_cobro -----------------------------------------------------


def test_registrar_pago_cobro_por_caja(db_session):
    cxc, admin = _crear_cxc(db_session, Decimal("100.00"))
    caja = crear_caja(db_session)
    CajaService.abrir_caja(db_session, caja.id_caja, id_usuario=admin.id_usuario, saldo_apertura=0)

    pago = PagoService.registrar_pago_cobro(
        db_session,
        id_cuenta_por_cobrar=cxc.id_cuenta_por_cobrar,
        monto=Decimal("40.00"),
        metodo_pago="efectivo",
        id_caja=caja.id_caja,
        id_usuario=admin.id_usuario,
    )

    assert pago.id_pago_cobro is not None

    db_session.refresh(cxc)
    assert cxc.saldo_pendiente == Decimal("60.00")
    assert cxc.estado == "parcial"

    movimiento = db_session.query(CajaMovimiento).filter_by(id_caja=caja.id_caja).one()
    assert movimiento.tipo_movimiento == "entrada"
    assert movimiento.monto_movimiento == Decimal("40.00")
    assert movimiento.id_pago_cobro == pago.id_pago_cobro


def test_registrar_pago_cobro_sin_usuario_autorizado_falla(db_session):
    cxc, admin = _crear_cxc(db_session, Decimal("100.00"))
    caja = crear_caja(db_session)
    CajaService.abrir_caja(db_session, caja.id_caja, id_usuario=admin.id_usuario, saldo_apertura=0)

    with pytest.raises(PermisoDenegadoError):
        PagoService.registrar_pago_cobro(
            db_session,
            id_cuenta_por_cobrar=cxc.id_cuenta_por_cobrar,
            monto=Decimal("40.00"),
            metodo_pago="efectivo",
            id_caja=caja.id_caja,
        )


def test_registrar_pago_cobro_completo_marca_pagada(db_session):
    cxc, admin = _crear_cxc(db_session, Decimal("100.00"))
    caja = crear_caja(db_session)
    CajaService.abrir_caja(db_session, caja.id_caja, id_usuario=admin.id_usuario, saldo_apertura=0)

    PagoService.registrar_pago_cobro(
        db_session,
        id_cuenta_por_cobrar=cxc.id_cuenta_por_cobrar,
        monto=Decimal("100.00"),
        metodo_pago="efectivo",
        id_caja=caja.id_caja,
        id_usuario=admin.id_usuario,
    )

    db_session.refresh(cxc)
    assert cxc.saldo_pendiente == Decimal("0.00")
    assert cxc.estado == "pagada"


def test_registrar_pago_cobro_por_banco_actualiza_saldo(db_session):
    cxc, admin = _crear_cxc(db_session, Decimal("100.00"))
    cuenta = crear_cuenta_bancaria(db_session, saldo_total_banco=Decimal("500.00"))

    PagoService.registrar_pago_cobro(
        db_session,
        id_cuenta_por_cobrar=cxc.id_cuenta_por_cobrar,
        monto=Decimal("30.00"),
        metodo_pago="transferencia",
        id_cuenta_bancaria=cuenta.id_cuenta,
        id_usuario=admin.id_usuario,
    )

    db_session.refresh(cuenta)
    assert cuenta.saldo_total_banco == Decimal("530.00")

    movimiento = db_session.query(BancoMovimiento).filter_by(id_cuenta=cuenta.id_cuenta).one()
    assert movimiento.tipo_movimiento == "abono"
    assert movimiento.monto_movimiento == Decimal("30.00")


def test_registrar_pago_cobro_por_banco_con_tasa_y_bolivares(db_session):
    """Verifica que el pago bancario con tasa y bolivares se registre correctamente en el movimiento bancario."""
    cxc, admin = _crear_cxc(db_session, Decimal("100.00"))
    cuenta = crear_cuenta_bancaria(db_session, saldo_total_banco=Decimal("500.00"), moneda="USD")  # Zelle: cuenta USD

    # Registrar pago con tasa y bolivares
    pago = PagoService.registrar_pago_cobro(
        db_session,
        id_cuenta_por_cobrar=cxc.id_cuenta_por_cobrar,
        monto=Decimal("10.00"),
        metodo_pago="zelle",
        moneda="USD",
        monto_bolivares=Decimal("9000.00"),
        tasa_cambio=Decimal("900.00"),
        id_cuenta_bancaria=cuenta.id_cuenta,
        id_usuario=admin.id_usuario,
    )

    # Verificar que el pago se registró
    assert pago.id_pago_cobro is not None
    db_session.refresh(pago)
    assert pago.monto_bolivares == Decimal("9000.00")
    assert pago.tasa_cambio == Decimal("900.00")

    # Verificar que el movimiento bancario tiene los valores de tasa y bolivares
    movimiento = db_session.query(BancoMovimiento).filter_by(id_pago_cobro=pago.id_pago_cobro).one()
    assert movimiento.monto_bolivares == Decimal("9000.00")
    assert movimiento.tasa_cambio == Decimal("900.00")
    assert movimiento.monto_movimiento == Decimal("10.00")
    assert movimiento.tipo_movimiento == "abono"
    assert movimiento.id_pago_cobro == pago.id_pago_cobro


def test_buscar_pagos_por_referencia_cubre_ambas_carteras(db_session):
    """La busqueda para el aviso de referencia duplicada encuentra el pago en la
    cartera normal Y en la BCV (aunque el banco sea otro), con monto/cliente/fecha/
    banco; vacia o sin coincidencias devuelve []."""
    from app.db.models import CuentaPorCobrarBCV
    from app.services.pagos_bcv import PagoBCVService

    cxc, admin = _crear_cxc(db_session, Decimal("100.00"))
    cuenta = crear_cuenta_bancaria(db_session, saldo_total_banco=Decimal("500.00"))
    PagoService.registrar_pago_cobro(
        db_session,
        id_cuenta_por_cobrar=cxc.id_cuenta_por_cobrar,
        monto=Decimal("30.00"),
        metodo_pago="transferencia",
        id_cuenta_bancaria=cuenta.id_cuenta,
        referencia="REF-DUP-1",
        id_usuario=admin.id_usuario,
    )

    # Un pago BCV con la MISMA referencia (otro banco): tambien debe aparecer.
    vendedor = crear_vendedor(db_session)
    producto = crear_producto(db_session, cantidad_unidad=100)
    crear_precio_producto(db_session, producto, "100.00")
    cliente_bcv = crear_cliente(db_session, limite_credito=Decimal("100000.00"))
    factura_bcv = VentaService.emitir_factura(
        db_session,
        id_cliente=cliente_bcv.id_cliente,
        id_usuario=admin.id_usuario,
        id_vendedor=vendedor.id_vendedor,
        condicion_pago="credito",
        items=[{"id_producto": producto.id_producto, "cantidad": 1, "precio_unitario": "100.00"}],
        porcentaje_bcv=Decimal("10"),
    )
    cuenta_bcv = db_session.query(CuentaPorCobrarBCV).filter_by(id_factura=factura_bcv.id_factura).one()
    cuenta_bcv_banco = crear_cuenta_bancaria(db_session, saldo_total_banco=Decimal("0.00"))
    PagoBCVService.registrar_pago_cobro_bcv(
        db_session,
        id_cuenta_por_cobrar=cuenta_bcv.id_cuenta_por_cobrar,
        monto=Decimal("20.00"),
        metodo_pago="transferencia",
        monto_moneda_origen=Decimal("800.00"),
        monto_bolivares=Decimal("800.00"),
        tasa_cambio=Decimal("40.00"),
        id_cuenta_bancaria=cuenta_bcv_banco.id_cuenta,
        referencia="REF-DUP-1",
        id_usuario=admin.id_usuario,
    )

    resultados = PagoService.buscar_pagos_por_referencia(db_session, "REF-DUP-1")
    assert len(resultados) == 2
    por_cartera = {r["cartera"]: r for r in resultados}
    normal = por_cartera["Normal"]
    assert normal["monto"] == Decimal("30.00")
    assert normal["banco"] == cuenta.banco.nombre_banco
    assert normal["fecha"] is not None
    assert normal["cliente"]
    bcv = por_cartera["BCV"]
    assert bcv["monto"] == Decimal("20.00")
    assert bcv["banco"] == cuenta_bcv_banco.banco.nombre_banco

    assert PagoService.buscar_pagos_por_referencia(db_session, "OTRA-REF") == []
    assert PagoService.buscar_pagos_por_referencia(db_session, "") == []
    assert PagoService.buscar_pagos_por_referencia(db_session, None) == []


def test_registrar_pago_cobro_por_banco_cuenta_inactiva_falla(db_session):
    cxc, admin = _crear_cxc(db_session, Decimal("100.00"))
    cuenta = crear_cuenta_bancaria(db_session, estado_cuenta="INACTIVO")

    with pytest.raises(ValueError, match="inactiva"):
        PagoService.registrar_pago_cobro(
            db_session,
            id_cuenta_por_cobrar=cxc.id_cuenta_por_cobrar,
            monto=Decimal("30.00"),
            metodo_pago="transferencia",
            id_cuenta_bancaria=cuenta.id_cuenta,
            id_usuario=admin.id_usuario,
        )


def test_registrar_pago_cobro_por_banco_cuenta_inexistente_falla(db_session):
    cxc, admin = _crear_cxc(db_session, Decimal("100.00"))

    with pytest.raises(ValueError, match="Cuenta bancaria no encontrada"):
        PagoService.registrar_pago_cobro(
            db_session,
            id_cuenta_por_cobrar=cxc.id_cuenta_por_cobrar,
            monto=Decimal("30.00"),
            metodo_pago="transferencia",
            id_cuenta_bancaria=999999,
            id_usuario=admin.id_usuario,
        )


def test_registrar_pago_cobro_sin_origen(db_session):
    cxc, admin = _crear_cxc(db_session, Decimal("100.00"))
    with pytest.raises(ValueError, match="exactamente un origen"):
        PagoService.registrar_pago_cobro(
            db_session,
            id_cuenta_por_cobrar=cxc.id_cuenta_por_cobrar,
            monto=Decimal("10.00"),
            metodo_pago="efectivo",
            id_usuario=admin.id_usuario,
        )


def test_registrar_pago_cobro_con_dos_origenes(db_session):
    cxc, admin = _crear_cxc(db_session, Decimal("100.00"))
    caja = crear_caja(db_session)
    CajaService.abrir_caja(db_session, caja.id_caja, id_usuario=admin.id_usuario, saldo_apertura=0)
    cuenta = crear_cuenta_bancaria(db_session)

    with pytest.raises(ValueError, match="exactamente un origen"):
        PagoService.registrar_pago_cobro(
            db_session,
            id_cuenta_por_cobrar=cxc.id_cuenta_por_cobrar,
            monto=Decimal("10.00"),
            metodo_pago="efectivo",
            id_caja=caja.id_caja,
            id_cuenta_bancaria=cuenta.id_cuenta,
            id_usuario=admin.id_usuario,
        )


def test_registrar_pago_cobro_excede_saldo(db_session):
    cxc, admin = _crear_cxc(db_session, Decimal("100.00"))
    caja = crear_caja(db_session)
    CajaService.abrir_caja(db_session, caja.id_caja, id_usuario=admin.id_usuario, saldo_apertura=0)

    with pytest.raises(ValueError, match="excede el saldo pendiente"):
        PagoService.registrar_pago_cobro(
            db_session,
            id_cuenta_por_cobrar=cxc.id_cuenta_por_cobrar,
            monto=Decimal("999.00"),
            metodo_pago="efectivo",
            id_caja=caja.id_caja,
            id_usuario=admin.id_usuario,
        )


def test_registrar_pago_cobro_monto_invalido(db_session):
    cxc, admin = _crear_cxc(db_session, Decimal("100.00"))
    caja = crear_caja(db_session)
    CajaService.abrir_caja(db_session, caja.id_caja, id_usuario=admin.id_usuario, saldo_apertura=0)

    with pytest.raises(ValueError, match="mayor a cero"):
        PagoService.registrar_pago_cobro(
            db_session,
            id_cuenta_por_cobrar=cxc.id_cuenta_por_cobrar,
            monto=Decimal("0.00"),
            metodo_pago="efectivo",
            id_caja=caja.id_caja,
            id_usuario=admin.id_usuario,
        )


def test_registrar_pago_cobro_cuenta_inexistente(db_session):
    admin = crear_usuario_admin(db_session)
    caja = crear_caja(db_session)
    CajaService.abrir_caja(db_session, caja.id_caja, id_usuario=admin.id_usuario, saldo_apertura=0)

    with pytest.raises(ValueError, match="Cuenta por cobrar no encontrada"):
        PagoService.registrar_pago_cobro(
            db_session,
            id_cuenta_por_cobrar=999999,
            monto=Decimal("10.00"),
            metodo_pago="efectivo",
            id_caja=caja.id_caja,
            id_usuario=admin.id_usuario,
        )


def test_registrar_pago_cobro_caja_sin_turno_abierto_falla(db_session):
    cxc, admin = _crear_cxc(db_session, Decimal("100.00"))
    caja = crear_caja(db_session)  # nunca se abrio

    with pytest.raises(ValueError, match="no tiene un turno abierto"):
        PagoService.registrar_pago_cobro(
            db_session,
            id_cuenta_por_cobrar=cxc.id_cuenta_por_cobrar,
            monto=Decimal("40.00"),
            metodo_pago="efectivo",
            id_caja=caja.id_caja,
            id_usuario=admin.id_usuario,
        )


def test_registrar_pago_cobro_caja_con_turno_ya_cerrado_falla(db_session):
    cxc, admin = _crear_cxc(db_session, Decimal("100.00"))
    caja = crear_caja(db_session)
    CajaService.abrir_caja(db_session, caja.id_caja, id_usuario=admin.id_usuario, saldo_apertura=0)
    CajaService.cerrar_caja(db_session, caja.id_caja, id_usuario_cierre=admin.id_usuario)

    with pytest.raises(ValueError, match="no tiene un turno abierto"):
        PagoService.registrar_pago_cobro(
            db_session,
            id_cuenta_por_cobrar=cxc.id_cuenta_por_cobrar,
            monto=Decimal("40.00"),
            metodo_pago="efectivo",
            id_caja=caja.id_caja,
            id_usuario=admin.id_usuario,
        )


def test_registrar_pago_cobro_guarda_moneda_y_monto_moneda_origen(db_session):
    cxc, admin = _crear_cxc(db_session, Decimal("100.00"))
    cuenta = crear_cuenta_bancaria(db_session, moneda="USD")

    pago = PagoService.registrar_pago_cobro(
        db_session,
        id_cuenta_por_cobrar=cxc.id_cuenta_por_cobrar,
        monto=Decimal("40.00"),  # equivalente ya convertido a USD
        metodo_pago="zelle",
        moneda="USD",
        monto_moneda_origen=Decimal("40.00"),
        id_cuenta_bancaria=cuenta.id_cuenta,
        id_usuario=admin.id_usuario,
    )

    assert pago.moneda == "USD"
    assert pago.monto_moneda_origen == Decimal("40.00")
    assert pago.metodo_pago == "zelle"


def test_registrar_pago_cobro_moneda_por_defecto_es_usd(db_session):
    cxc, admin = _crear_cxc(db_session, Decimal("100.00"))
    caja = crear_caja(db_session)
    CajaService.abrir_caja(db_session, caja.id_caja, id_usuario=admin.id_usuario, saldo_apertura=0)

    pago = PagoService.registrar_pago_cobro(
        db_session,
        id_cuenta_por_cobrar=cxc.id_cuenta_por_cobrar,
        monto=Decimal("40.00"),
        metodo_pago="efectivo",
        id_caja=caja.id_caja,
        id_usuario=admin.id_usuario,
    )

    assert pago.moneda == "USD"
    assert pago.monto_moneda_origen is None


def test_listar_pagos_cobro(db_session):
    cxc, admin = _crear_cxc(db_session, Decimal("100.00"))
    caja = crear_caja(db_session)
    CajaService.abrir_caja(db_session, caja.id_caja, id_usuario=admin.id_usuario, saldo_apertura=0)

    PagoService.registrar_pago_cobro(
        db_session,
        id_cuenta_por_cobrar=cxc.id_cuenta_por_cobrar,
        monto=Decimal("20.00"),
        metodo_pago="efectivo",
        id_caja=caja.id_caja,
        id_usuario=admin.id_usuario,
    )
    PagoService.registrar_pago_cobro(
        db_session,
        id_cuenta_por_cobrar=cxc.id_cuenta_por_cobrar,
        monto=Decimal("30.00"),
        metodo_pago="efectivo",
        id_caja=caja.id_caja,
        id_usuario=admin.id_usuario,
    )

    pagos = PagoService.listar_pagos_cobro(db_session, cxc.id_cuenta_por_cobrar, id_usuario=admin.id_usuario)
    assert len(pagos) == 2


def test_listar_pagos_cobro_sin_usuario_autorizado_falla(db_session):
    cxc, _admin = _crear_cxc(db_session, Decimal("100.00"))
    with pytest.raises(PermisoDenegadoError):
        PagoService.listar_pagos_cobro(db_session, cxc.id_cuenta_por_cobrar)


# --- registrar_pago_proveedor --------------------------------------------------


def test_registrar_pago_proveedor_por_caja(db_session):
    cxp, admin = _crear_cxp(db_session, Decimal("80.00"))
    caja = crear_caja(db_session)
    CajaService.abrir_caja(db_session, caja.id_caja, id_usuario=admin.id_usuario, saldo_apertura=0)

    pago = PagoService.registrar_pago_proveedor(
        db_session,
        id_cuenta_por_pagar=cxp.id_cuenta,
        monto=Decimal("30.00"),
        metodo_pago="efectivo",
        id_caja=caja.id_caja,
        id_usuario=admin.id_usuario,
    )

    assert pago.id_pago_proveedor is not None
    db_session.refresh(cxp)
    assert cxp.saldo_pendiente == Decimal("50.00")
    assert cxp.estado == "parcial"

    movimiento = db_session.query(CajaMovimiento).filter_by(id_caja=caja.id_caja).one()
    assert movimiento.tipo_movimiento == "salida"


def test_registrar_pago_proveedor_sin_usuario_autorizado_falla(db_session):
    cxp, admin = _crear_cxp(db_session, Decimal("80.00"))
    caja = crear_caja(db_session)
    CajaService.abrir_caja(db_session, caja.id_caja, id_usuario=admin.id_usuario, saldo_apertura=0)

    with pytest.raises(PermisoDenegadoError):
        PagoService.registrar_pago_proveedor(
            db_session,
            id_cuenta_por_pagar=cxp.id_cuenta,
            monto=Decimal("30.00"),
            metodo_pago="efectivo",
            id_caja=caja.id_caja,
        )


def test_registrar_pago_proveedor_por_banco_completo(db_session):
    cxp, admin = _crear_cxp(db_session, Decimal("80.00"))
    cuenta = crear_cuenta_bancaria(db_session, saldo_total_banco=Decimal("500.00"))

    pago = PagoService.registrar_pago_proveedor(
        db_session,
        id_cuenta_por_pagar=cxp.id_cuenta,
        monto=Decimal("80.00"),
        metodo_pago="transferencia",
        id_cuenta_bancaria=cuenta.id_cuenta,
        id_usuario=admin.id_usuario,
    )

    assert pago.id_pago_proveedor is not None
    db_session.refresh(cuenta)
    assert cuenta.saldo_total_banco == Decimal("420.00")

    db_session.refresh(cxp)
    assert cxp.estado == "pagada"

    movimiento = db_session.query(BancoMovimiento).filter_by(id_cuenta=cuenta.id_cuenta).one()
    assert movimiento.tipo_movimiento == "cargo"
    assert movimiento.monto_movimiento == Decimal("80.00")


def test_registrar_pago_proveedor_excede_saldo(db_session):
    cxp, admin = _crear_cxp(db_session, Decimal("80.00"))
    caja = crear_caja(db_session)
    CajaService.abrir_caja(db_session, caja.id_caja, id_usuario=admin.id_usuario, saldo_apertura=0)

    with pytest.raises(ValueError, match="excede el saldo pendiente"):
        PagoService.registrar_pago_proveedor(
            db_session,
            id_cuenta_por_pagar=cxp.id_cuenta,
            monto=Decimal("999.00"),
            metodo_pago="efectivo",
            id_caja=caja.id_caja,
            id_usuario=admin.id_usuario,
        )


def test_registrar_pago_proveedor_por_banco_cuenta_inactiva_falla(db_session):
    cxp, admin = _crear_cxp(db_session, Decimal("80.00"))
    cuenta = crear_cuenta_bancaria(db_session, estado_cuenta="INACTIVO")

    with pytest.raises(ValueError, match="inactiva"):
        PagoService.registrar_pago_proveedor(
            db_session,
            id_cuenta_por_pagar=cxp.id_cuenta,
            monto=Decimal("30.00"),
            metodo_pago="transferencia",
            id_cuenta_bancaria=cuenta.id_cuenta,
            id_usuario=admin.id_usuario,
        )


def test_registrar_pago_proveedor_cuenta_inexistente(db_session):
    admin = crear_usuario_admin(db_session)
    caja = crear_caja(db_session)
    CajaService.abrir_caja(db_session, caja.id_caja, id_usuario=admin.id_usuario, saldo_apertura=0)

    with pytest.raises(ValueError, match="Cuenta por pagar no encontrada"):
        PagoService.registrar_pago_proveedor(
            db_session,
            id_cuenta_por_pagar=999999,
            monto=Decimal("10.00"),
            metodo_pago="efectivo",
            id_caja=caja.id_caja,
            id_usuario=admin.id_usuario,
        )


def test_listar_pagos_proveedor(db_session):
    cxp, admin = _crear_cxp(db_session, Decimal("80.00"))
    caja = crear_caja(db_session)
    CajaService.abrir_caja(db_session, caja.id_caja, id_usuario=admin.id_usuario, saldo_apertura=0)

    PagoService.registrar_pago_proveedor(
        db_session,
        id_cuenta_por_pagar=cxp.id_cuenta,
        monto=Decimal("20.00"),
        metodo_pago="efectivo",
        id_caja=caja.id_caja,
        id_usuario=admin.id_usuario,
    )
    PagoService.registrar_pago_proveedor(
        db_session,
        id_cuenta_por_pagar=cxp.id_cuenta,
        monto=Decimal("30.00"),
        metodo_pago="efectivo",
        id_caja=caja.id_caja,
        id_usuario=admin.id_usuario,
    )

    pagos = PagoService.listar_pagos_proveedor(db_session, cxp.id_cuenta, id_usuario=admin.id_usuario)
    assert len(pagos) == 2


def test_listar_pagos_proveedor_sin_usuario_autorizado_falla(db_session):
    cxp, _admin = _crear_cxp(db_session, Decimal("80.00"))
    with pytest.raises(PermisoDenegadoError):
        PagoService.listar_pagos_proveedor(db_session, cxp.id_cuenta)


# --- aplicar_abono_general_cliente (FIFO con tasa de cambio) ------------------


def _crear_facturas_cliente_cxc(session, cliente, admin, montos_facturas):
    """Crea múltiples facturas para un cliente con montos específicos."""
    vendedor = crear_vendedor(session)
    facturas = []
    for _i, monto in enumerate(montos_facturas):
        producto = crear_producto(session, cantidad_unidad=100)
        crear_precio_producto(session, producto, str(monto))

        factura = VentaService.emitir_factura(
            session,
            id_cliente=cliente.id_cliente,
            id_usuario=admin.id_usuario,
            id_vendedor=vendedor.id_vendedor,
            condicion_pago="credito",
            items=[
                {
                    "id_producto": producto.id_producto,
                    "cantidad": 1,
                    "precio_unitario": str(monto),
                }
            ],
        )
        facturas.append(factura)

    return facturas


def test_aplicar_abono_general_fifo_distribuye_correctamente(db_session):
    """Verifica que el abono general se distribuye usando FIFO (facturas más antiguas primero)."""
    admin = crear_usuario_admin(db_session)
    cliente = crear_cliente(db_session, limite_credito=Decimal("1000.00"))

    # Crear 3 facturas con montos diferentes y fechas diferentes
    facturas = _crear_facturas_cliente_cxc(
        db_session,
        cliente,
        admin,
        [Decimal("100.00"), Decimal("200.00"), Decimal("300.00")],
    )

    # Esperar un momento para asegurar diferencias en fechas de emisión
    import time

    time.sleep(0.1)

    caja = crear_caja(db_session)
    CajaService.abrir_caja(db_session, caja.id_caja, id_usuario=admin.id_usuario, saldo_apertura=0)

    # Aplicar abono general de $250 con tasa de cambio 900
    resultado = PagoService.aplicar_abono_general_cliente(
        db_session,
        id_cliente=cliente.id_cliente,
        monto_abono=Decimal("250.00"),
        tasa_cambio=Decimal("900.00"),
        metodo_pago="efectivo",
        id_caja=caja.id_caja,
        id_usuario=admin.id_usuario,
    )

    # Verificar resultado general
    assert resultado["monto_total_aplicado"] == Decimal("250.00")
    assert resultado["saldo_restante"] == Decimal("0.00")
    assert resultado["es_sobreabono"] is False
    assert len(resultado["facturas_actualizadas"]) == 2  # Debe afectar 2 facturas

    # Verificar distribución FIFO:
    # - Primera factura ($100): pagada completamente
    # - Segunda factura ($200): recibe $150 restantes, queda $50 pendiente
    # - Tercera factura ($300): no recibe nada

    from app.db.models import CuentaPorCobrar

    cuentas = (
        db_session.query(CuentaPorCobrar)
        .filter(CuentaPorCobrar.id_factura.in_([f.id_factura for f in facturas]))
        .order_by(CuentaPorCobrar.id_cuenta_por_cobrar)
        .all()
    )

    assert cuentas[0].saldo_pendiente == Decimal("0.00")  # Primera factura pagada
    assert cuentas[0].estado == "pagada"
    assert cuentas[1].saldo_pendiente == Decimal("50.00")  # Segunda factura parcial
    assert cuentas[1].estado == "parcial"
    assert cuentas[2].saldo_pendiente == Decimal("300.00")  # Tercera factura sin cambios
    assert cuentas[2].estado == "pendiente"


def test_aplicar_abono_general_con_tasa_cambio_calcula_bolivares_correctamente(
    db_session,
):
    """Verifica que la conversión USD a Bs se realice correctamente."""
    admin = crear_usuario_admin(db_session)
    cliente = crear_cliente(db_session, limite_credito=Decimal("500.00"))

    _crear_facturas_cliente_cxc(db_session, cliente, admin, [Decimal("100.00")])

    caja = crear_caja(db_session)
    CajaService.abrir_caja(db_session, caja.id_caja, id_usuario=admin.id_usuario, saldo_apertura=0)

    tasa_cambio = Decimal("950.50")
    resultado = PagoService.aplicar_abono_general_cliente(
        db_session,
        id_cliente=cliente.id_cliente,
        monto_abono=Decimal("50.00"),
        tasa_cambio=tasa_cambio,
        metodo_pago="efectivo",
        id_caja=caja.id_caja,
        id_usuario=admin.id_usuario,
    )

    # Verificar cálculo de bolívares: $50.00 * 950.50 = 47,525.00 Bs
    assert len(resultado["facturas_actualizadas"]) == 1
    factura_actualizada = resultado["facturas_actualizadas"][0]

    assert factura_actualizada["monto_aplicado"] == Decimal("50.00")
    assert factura_actualizada["monto_aplicado_bs"] == Decimal("47525.00")  # 50 * 950.50

    # Verificar que el pago registrado tenga los valores correctos
    pagos = db_session.query(PagoCobro).all()
    assert len(pagos) == 1
    assert pagos[0].monto_bolivares == Decimal("47525.00")
    assert pagos[0].tasa_cambio == tasa_cambio


def test_aplicar_abono_general_sobreabono_maneja_exceso_correctamente(db_session):
    """Verifica que el sobreabono se maneje correctamente registrando el exceso."""
    admin = crear_usuario_admin(db_session)
    cliente = crear_cliente(db_session, limite_credito=Decimal("500.00"))

    facturas = _crear_facturas_cliente_cxc(db_session, cliente, admin, [Decimal("100.00"), Decimal("50.00")])

    caja = crear_caja(db_session)
    CajaService.abrir_caja(db_session, caja.id_caja, id_usuario=admin.id_usuario, saldo_apertura=0)

    # Abono de $200 cuando la deuda total es $150 (sobreabono de $50)
    resultado = PagoService.aplicar_abono_general_cliente(
        db_session,
        id_cliente=cliente.id_cliente,
        monto_abono=Decimal("200.00"),
        tasa_cambio=Decimal("900.00"),
        metodo_pago="efectivo",
        id_caja=caja.id_caja,
        id_usuario=admin.id_usuario,
    )

    # Verificar resultado
    assert resultado["monto_total_aplicado"] == Decimal("150.00")  # Solo se aplicó la deuda total
    assert resultado["saldo_restante"] == Decimal("50.00")  # Exceso no aplicado
    assert resultado["es_sobreabono"] is True
    assert len(resultado["facturas_actualizadas"]) == 2  # Ambas facturas pagadas

    # Verificar que todas las facturas estén pagadas
    from app.db.models import CuentaPorCobrar

    cuentas = (
        db_session.query(CuentaPorCobrar).filter(CuentaPorCobrar.id_factura.in_([f.id_factura for f in facturas])).all()
    )

    for cuenta in cuentas:
        assert cuenta.saldo_pendiente == Decimal("0.00")
        assert cuenta.estado == "pagada"


def test_aplicar_abono_general_descripcion_auditoria_formato_correcto(db_session):
    """Verifica que la descripción de auditoría tenga el formato correcto."""
    admin = crear_usuario_admin(db_session)
    cliente = crear_cliente(db_session, limite_credito=Decimal("500.00"))

    facturas = _crear_facturas_cliente_cxc(db_session, cliente, admin, [Decimal("100.00"), Decimal("200.00")])

    caja = crear_caja(db_session)
    CajaService.abrir_caja(db_session, caja.id_caja, id_usuario=admin.id_usuario, saldo_apertura=0)

    resultado = PagoService.aplicar_abono_general_cliente(
        db_session,
        id_cliente=cliente.id_cliente,
        monto_abono=Decimal("150.00"),
        tasa_cambio=Decimal("900.00"),
        metodo_pago="efectivo",
        id_caja=caja.id_caja,
        id_usuario=admin.id_usuario,
    )

    # Verificar formato de descripción de auditoría
    assert len(resultado["facturas_actualizadas"]) == 2

    # Primera factura: recibe $100 completos
    desc1 = resultado["facturas_actualizadas"][0]["descripcion_auditoria"]
    assert "Abono general aplicado: $100.00" in desc1
    assert "90000.00 Bs" in desc1  # 100 * 900
    assert "Tasa: 900.00" in desc1
    assert "$ Restante por asignar a otras facturas: $50.00" in desc1
    assert "45000.00 Bs" in desc1  # 50 * 900

    # Verificar que la descripción se agregó a las observaciones de la factura
    from app.db.models import FacturaVenta

    factura1 = db_session.get(FacturaVenta, facturas[0].id_factura)
    assert desc1 in factura1.observaciones_factura


def test_aplicar_abono_general_validaciones_basicas(db_session):
    """Verifica las validaciones básicas del abono general."""
    admin = crear_usuario_admin(db_session)
    cliente = crear_cliente(db_session, limite_credito=Decimal("500.00"))

    caja = crear_caja(db_session)
    CajaService.abrir_caja(db_session, caja.id_caja, id_usuario=admin.id_usuario, saldo_apertura=0)

    # Test monto <= 0
    with pytest.raises(ValueError, match="mayor a cero"):
        PagoService.aplicar_abono_general_cliente(
            db_session,
            id_cliente=cliente.id_cliente,
            monto_abono=Decimal("0.00"),
            tasa_cambio=Decimal("900.00"),
            metodo_pago="efectivo",
            id_caja=caja.id_caja,
            id_usuario=admin.id_usuario,
        )

    # Test tasa_cambio <= 0
    with pytest.raises(ValueError, match="mayor a cero"):
        PagoService.aplicar_abono_general_cliente(
            db_session,
            id_cliente=cliente.id_cliente,
            monto_abono=Decimal("100.00"),
            tasa_cambio=Decimal("0.00"),
            metodo_pago="efectivo",
            id_caja=caja.id_caja,
            id_usuario=admin.id_usuario,
        )

    # Test sin origen de pago
    with pytest.raises(ValueError, match="exactamente un origen"):
        PagoService.aplicar_abono_general_cliente(
            db_session,
            id_cliente=cliente.id_cliente,
            monto_abono=Decimal("100.00"),
            tasa_cambio=Decimal("900.00"),
            metodo_pago="efectivo",
            id_usuario=admin.id_usuario,
        )

    # Test cliente sin facturas pendientes: el abono completo queda como
    # saldo a favor (nota de crédito) en vez de rechazarse.
    res = PagoService.aplicar_abono_general_cliente(
        db_session,
        id_cliente=cliente.id_cliente,
        monto_abono=Decimal("100.00"),
        tasa_cambio=Decimal("900.00"),
        metodo_pago="efectivo",
        id_caja=caja.id_caja,
        id_usuario=admin.id_usuario,
    )
    assert res["monto_total_aplicado"] == 0
    assert res["saldo_restante"] == Decimal("100.00")
    assert res["es_sobreabono"] is True
    assert res["nota_credito_id"] is not None


def test_aplicar_abono_general_transaccion_atomica(db_session):
    """Verifica que la operación sea atómica (todo o nada)."""
    admin = crear_usuario_admin(db_session)
    cliente = crear_cliente(db_session, limite_credito=Decimal("500.00"))

    facturas = _crear_facturas_cliente_cxc(db_session, cliente, admin, [Decimal("100.00"), Decimal("200.00")])

    caja = crear_caja(db_session)
    CajaService.abrir_caja(db_session, caja.id_caja, id_usuario=admin.id_usuario, saldo_apertura=0)

    # Contar pagos antes
    pagos_antes = db_session.query(PagoCobro).count()

    # Intentar aplicar abono con origen inválido (debe fallar y no dejar registros parciales)
    try:
        PagoService.aplicar_abono_general_cliente(
            db_session,
            id_cliente=cliente.id_cliente,
            monto_abono=Decimal("150.00"),
            tasa_cambio=Decimal("900.00"),
            metodo_pago="efectivo",
            id_caja=999999,  # Caja inexistente
            id_usuario=admin.id_usuario,
        )
        raise AssertionError("Debería haber fallado")
    except ValueError:
        pass

    # Verificar que no se crearon pagos parciales
    pagos_despues = db_session.query(PagoCobro).count()
    assert pagos_antes == pagos_despues

    # Verificar que las cuentas por cobrar no fueron modificadas
    from app.db.models import CuentaPorCobrar

    cuentas = (
        db_session.query(CuentaPorCobrar).filter(CuentaPorCobrar.id_factura.in_([f.id_factura for f in facturas])).all()
    )

    assert cuentas[0].saldo_pendiente == Decimal("100.00")
    assert cuentas[1].saldo_pendiente == Decimal("200.00")


def test_aplicar_abono_general_por_banco(db_session):
    """Verifica que el abono general funcione con origen bancario."""
    admin = crear_usuario_admin(db_session)
    cliente = crear_cliente(db_session, limite_credito=Decimal("500.00"))

    _crear_facturas_cliente_cxc(db_session, cliente, admin, [Decimal("100.00")])

    cuenta = crear_cuenta_bancaria(db_session, saldo_total_banco=Decimal("1000.00"))

    resultado = PagoService.aplicar_abono_general_cliente(
        db_session,
        id_cliente=cliente.id_cliente,
        monto_abono=Decimal("50.00"),
        tasa_cambio=Decimal("900.00"),
        metodo_pago="transferencia",
        id_cuenta_bancaria=cuenta.id_cuenta,
        id_usuario=admin.id_usuario,
    )

    # Verificar que se actualizó el saldo bancario
    db_session.refresh(cuenta)
    assert cuenta.saldo_total_banco == Decimal("1050.00")

    # Verificar resultado del abono
    assert resultado["monto_total_aplicado"] == Decimal("50.00")
    assert len(resultado["facturas_actualizadas"]) == 1


def test_aplicar_abono_general_permisos(db_session):
    """Verifica que se requieran permisos adecuados."""
    admin = crear_usuario_admin(db_session)
    cliente = crear_cliente(db_session, limite_credito=Decimal("500.00"))

    _crear_facturas_cliente_cxc(db_session, cliente, admin, [Decimal("100.00")])

    caja = crear_caja(db_session)
    CajaService.abrir_caja(db_session, caja.id_caja, id_usuario=admin.id_usuario, saldo_apertura=0)

    # Intentar sin usuario (sin permisos)
    with pytest.raises(PermisoDenegadoError):
        PagoService.aplicar_abono_general_cliente(
            db_session,
            id_cliente=cliente.id_cliente,
            monto_abono=Decimal("50.00"),
            tasa_cambio=Decimal("900.00"),
            metodo_pago="efectivo",
            id_caja=caja.id_caja,
        )


# --- el trigger sigue siendo una red de seguridad a nivel BD ------------------


def test_trigger_rechaza_pago_sin_origen_si_se_inserta_sin_pasar_por_el_service(
    db_session,
):
    """PagoService valida en Python, pero si algo inserta el modelo directamente
    (saltandose el servicio), trg_pagos_cobros_io debe seguir rechazando el insert."""
    cxc, _admin = _crear_cxc(db_session, Decimal("100.00"))

    with pytest.raises(ProgrammingError, match="indique exactamente un origen"):
        db_session.add(
            PagoCobro(
                id_cuenta_por_cobrar=cxc.id_cuenta_por_cobrar,
                metodo_pago="efectivo",
                monto=Decimal("10.00"),
            )
        )
        db_session.commit()


# --- reversion automatica al borrar un pago (migrations/0001_reversion_automatica_pagos.sql) ---


def test_borrar_pago_cobro_por_caja_revierte_saldo_y_borra_movimiento(db_session):
    cxc, admin = _crear_cxc(db_session, Decimal("100.00"))
    caja = crear_caja(db_session)
    CajaService.abrir_caja(db_session, caja.id_caja, id_usuario=admin.id_usuario, saldo_apertura=0)

    pago = PagoService.registrar_pago_cobro(
        db_session,
        id_cuenta_por_cobrar=cxc.id_cuenta_por_cobrar,
        monto=Decimal("40.00"),
        metodo_pago="efectivo",
        id_caja=caja.id_caja,
        id_usuario=admin.id_usuario,
    )
    id_pago = pago.id_pago_cobro

    db_session.query(PagoCobro).filter_by(id_pago_cobro=id_pago).delete(synchronize_session=False)
    db_session.commit()

    db_session.refresh(cxc)
    assert cxc.saldo_pendiente == Decimal("100.00")
    assert cxc.estado == "pendiente"
    assert db_session.query(CajaMovimiento).filter_by(id_pago_cobro=id_pago).first() is None


def test_borrar_pago_cobro_por_banco_revierte_saldo_bancario_y_borra_movimiento(
    db_session,
):
    cxc, admin = _crear_cxc(db_session, Decimal("100.00"))
    cuenta = crear_cuenta_bancaria(db_session, saldo_total_banco=Decimal("500.00"))

    pago = PagoService.registrar_pago_cobro(
        db_session,
        id_cuenta_por_cobrar=cxc.id_cuenta_por_cobrar,
        monto=Decimal("30.00"),
        metodo_pago="transferencia",
        id_cuenta_bancaria=cuenta.id_cuenta,
        id_usuario=admin.id_usuario,
    )
    id_pago = pago.id_pago_cobro

    db_session.query(PagoCobro).filter_by(id_pago_cobro=id_pago).delete(synchronize_session=False)
    db_session.commit()

    db_session.refresh(cuenta)
    assert cuenta.saldo_total_banco == Decimal("500.00")
    assert db_session.query(BancoMovimiento).filter_by(id_pago_cobro=id_pago).first() is None


def test_borrar_pago_cobro_con_turno_de_caja_ya_cerrado_recalcula_saldo_cierre(
    db_session,
):
    """Caso limite: el pago se revierte despues de que el turno de caja donde se
    registro ya cerro. saldo_cierre se calculo una sola vez al cerrar (trg_cajas_cierre)
    y no se recalcula solo -- trg_caja_movimientos_cierre_recalc_del debe encargarse de
    eso cuando el caja_movimiento del pago se borra en cascada."""
    cxc, admin = _crear_cxc(db_session, Decimal("100.00"))
    caja = crear_caja(db_session)
    CajaService.abrir_caja(
        db_session,
        caja.id_caja,
        id_usuario=admin.id_usuario,
        saldo_apertura=Decimal("50.00"),
    )

    # fecha_pago explicita (reloj de Python, igual que fecha_apertura/fecha_cierre): si
    # se deja en None, trg_pagos_cobros_io usa GETDATE() (reloj del servidor SQL), y un
    # desfase de reloj entre app y SQL Server podria dejar el movimiento fuera del rango
    # [fecha_apertura, fecha_cierre] que usa trg_cajas_cierre para sumar el turno.
    pago = PagoService.registrar_pago_cobro(
        db_session,
        id_cuenta_por_cobrar=cxc.id_cuenta_por_cobrar,
        monto=Decimal("40.00"),
        metodo_pago="efectivo",
        id_caja=caja.id_caja,
        fecha_pago=datetime.now(),
        id_usuario=admin.id_usuario,
    )
    id_pago = pago.id_pago_cobro

    CajaService.cerrar_caja(db_session, caja.id_caja, id_usuario_cierre=admin.id_usuario)
    db_session.refresh(caja)
    assert caja.saldo_cierre == Decimal("90.00")  # 50 de apertura + 40 de entrada

    db_session.query(PagoCobro).filter_by(id_pago_cobro=id_pago).delete(synchronize_session=False)
    db_session.commit()

    db_session.refresh(caja)
    assert caja.saldo_cierre == Decimal("50.00")  # el pago revertido ya no cuenta


def test_borrar_pago_proveedor_por_banco_revierte_saldo_bancario(db_session):
    cxp, admin = _crear_cxp(db_session, Decimal("80.00"))
    cuenta = crear_cuenta_bancaria(db_session, saldo_total_banco=Decimal("500.00"))

    pago = PagoService.registrar_pago_proveedor(
        db_session,
        id_cuenta_por_pagar=cxp.id_cuenta,
        monto=Decimal("80.00"),
        metodo_pago="transferencia",
        id_cuenta_bancaria=cuenta.id_cuenta,
        id_usuario=admin.id_usuario,
    )
    id_pago = pago.id_pago_proveedor

    db_session.query(PagoProveedor).filter_by(id_pago_proveedor=id_pago).delete(synchronize_session=False)
    db_session.commit()

    db_session.refresh(cuenta)
    assert cuenta.saldo_total_banco == Decimal("500.00")
    db_session.refresh(cxp)
    assert cxp.saldo_pendiente == Decimal("80.00")
    assert cxp.estado == "pendiente"


def test_registrar_pago_proveedor_por_caja_valida_turno_abierto(db_session):
    """Fix: PagoService.registrar_pago_proveedor debe validar que la caja tenga turno
    abierto, no solo la UI. El lock WITH (UPDLOCK, ROWLOCK) serializa pagos concurrentes
    contra la misma caja, previniendo race conditions en saldo_actual."""
    cxp, admin = _crear_cxp(db_session, Decimal("100.00"))
    caja = crear_caja(db_session)
    CajaService.abrir_caja(
        db_session,
        caja.id_caja,
        id_usuario=admin.id_usuario,
        saldo_apertura=Decimal("200.00"),
    )

    # Pagar parte
    PagoService.registrar_pago_proveedor(
        db_session,
        id_cuenta_por_pagar=cxp.id_cuenta,
        monto=Decimal("40.00"),
        metodo_pago="efectivo",
        id_caja=caja.id_caja,
        id_usuario=admin.id_usuario,
    )

    # Verificar que saldo se descuento correctamente
    saldo_actual = CajaService.calcular_saldo_actual(db_session, caja.id_caja)
    assert saldo_actual == Decimal("160.00")

    # Cerrar caja
    CajaService.cerrar_caja(db_session, caja.id_caja, id_usuario_cierre=admin.id_usuario)

    # Intentar pagar contra caja cerrada - debe fallar
    with pytest.raises(ValueError, match="no tiene un turno abierto"):
        PagoService.registrar_pago_proveedor(
            db_session,
            id_cuenta_por_pagar=cxp.id_cuenta,
            monto=Decimal("30.00"),
            metodo_pago="efectivo",
            id_caja=caja.id_caja,
            id_usuario=admin.id_usuario,
        )


def test_registrar_pago_cobro_bloquea_con_updlock_rowlock_concurrente(db_session, test_engine):
    """Auditoria de CxC (2026-08-28), hallazgo H2: _aplicar_pago_cobro leia la
    CuentaPorCobrar con session.get() sin lock -- dos cobros concurrentes contra la MISMA
    cuenta podian ambos leer el mismo saldo_pendiente antes de que ninguno commitee, pasar
    el guard "monto > saldo_pendiente" cada uno por separado y sobregirar la cuenta (el
    segundo terminaria en un RAISERROR crudo de trg_pagos_cobros_io en vez de un ValueError
    legible). Este test abre una segunda sesion real sobre test_engine (db_session no sirve
    para esto, no es segura para compartir entre threads) que sostiene el lock manualmente
    y comprueba que un registrar_pago_cobro() concurrente sobre esa MISMA cuenta se queda
    bloqueado esperando el lock, mismo patron que
    test_emitir_factura_bloquea_stock_con_updlock_rowlock_concurrente."""
    import threading

    from sqlalchemy import select
    from sqlalchemy.orm import sessionmaker

    from app.db.models import CuentaPorCobrar

    cxc, admin = _crear_cxc(db_session, Decimal("100.00"))
    caja = crear_caja(db_session)
    CajaService.abrir_caja(db_session, caja.id_caja, id_usuario=admin.id_usuario, saldo_apertura=0)
    id_cxc, id_caja, id_usuario = (
        cxc.id_cuenta_por_cobrar,
        caja.id_caja,
        admin.id_usuario,
    )

    session_factory = sessionmaker(bind=test_engine, autoflush=False, autocommit=False)
    sesion_bloqueadora = session_factory()
    resultado: dict = {}

    try:
        sesion_bloqueadora.execute(
            select(CuentaPorCobrar)
            .where(CuentaPorCobrar.id_cuenta_por_cobrar == id_cxc)
            .with_hint(CuentaPorCobrar, "WITH (UPDLOCK, ROWLOCK)", dialect_name="mssql")
        ).scalar_one()

        def _pagar_en_thread():
            sesion_hilo = session_factory()
            try:
                pago = PagoService.registrar_pago_cobro(
                    sesion_hilo,
                    id_cuenta_por_cobrar=id_cxc,
                    monto=Decimal("40.00"),
                    metodo_pago="efectivo",
                    id_caja=id_caja,
                    id_usuario=id_usuario,
                )
                resultado["id_pago_cobro"] = pago.id_pago_cobro
            finally:
                sesion_hilo.close()

        hilo = threading.Thread(target=_pagar_en_thread)
        hilo.start()

        # El lock sigue sostenido: registrar_pago_cobro debe seguir esperando, no adelantarse.
        hilo.join(timeout=1.5)
        assert hilo.is_alive(), "registrar_pago_cobro no se bloqueo por el UPDLOCK/ROWLOCK esperado sobre la CxC"

        # Libera el lock (rollback: esta sesion solo leyo, no debe dejar nada escrito).
        sesion_bloqueadora.rollback()

        hilo.join(timeout=10)
        assert not hilo.is_alive(), "registrar_pago_cobro no continuo tras liberarse el lock"
        assert "id_pago_cobro" in resultado
    finally:
        sesion_bloqueadora.close()

    db_session.refresh(cxc)
    assert cxc.saldo_pendiente == Decimal("60.00")


# --- listar_cuentas_por_cobrar --------------------------------------------------


def test_listar_cuentas_por_cobrar_sin_filtro(db_session):
    cxc1, admin = _crear_cxc(db_session, Decimal("100.00"))
    cxc2, _ = _crear_cxc(db_session, Decimal("50.00"))

    resultado = PagoService.listar_cuentas_por_cobrar(db_session, id_usuario=admin.id_usuario)

    assert resultado["total"] == 2
    assert {c.id_cuenta_por_cobrar for c in resultado["items"]} == {
        cxc1.id_cuenta_por_cobrar,
        cxc2.id_cuenta_por_cobrar,
    }


def test_listar_cuentas_por_cobrar_filtra_por_cliente(db_session):
    cxc1, admin = _crear_cxc(db_session, Decimal("100.00"))
    _crear_cxc(db_session, Decimal("50.00"))
    id_cliente = cxc1.factura.id_cliente_factura

    resultado = PagoService.listar_cuentas_por_cobrar(db_session, id_cliente=id_cliente, id_usuario=admin.id_usuario)

    assert resultado["total"] == 1
    assert resultado["items"][0].id_cuenta_por_cobrar == cxc1.id_cuenta_por_cobrar


def test_listar_cuentas_por_cobrar_filtra_por_estado_vencida(db_session):
    from datetime import date, timedelta

    cxc, admin = _crear_cxc(db_session, Decimal("100.00"))
    cxc.fecha_vencimiento = date.today() - timedelta(days=5)
    db_session.commit()

    resultado_vencida = PagoService.listar_cuentas_por_cobrar(db_session, estado="vencida", id_usuario=admin.id_usuario)
    assert resultado_vencida["total"] == 1
    assert resultado_vencida["items"][0].estado_visual == "vencida"

    resultado_pendiente = PagoService.listar_cuentas_por_cobrar(
        db_session, estado="pendiente", id_usuario=admin.id_usuario
    )
    assert resultado_pendiente["total"] == 0


def test_listar_cuentas_por_cobrar_filtra_por_estado_pagada(db_session):
    cxc, admin = _crear_cxc(db_session, Decimal("100.00"))
    caja = crear_caja(db_session)
    CajaService.abrir_caja(db_session, caja.id_caja, id_usuario=admin.id_usuario, saldo_apertura=0)
    PagoService.registrar_pago_cobro(
        db_session,
        id_cuenta_por_cobrar=cxc.id_cuenta_por_cobrar,
        monto=Decimal("100.00"),
        metodo_pago="efectivo",
        id_caja=caja.id_caja,
        id_usuario=admin.id_usuario,
    )

    resultado = PagoService.listar_cuentas_por_cobrar(db_session, estado="pagada", id_usuario=admin.id_usuario)

    assert resultado["total"] == 1
    assert resultado["items"][0].estado_visual == "pagada"


def test_listar_cuentas_por_cobrar_excluye_facturas_de_contado(db_session):
    """Bug real (2026-09): desde migrations/0024_pagos_contado_multimetodo.sql,
    trg_factura_venta_cxc abre una CuentaPorCobrar tambien para facturas de CONTADO --
    nace en 'pagada'/saldo=0 en la misma transaccion, como vehiculo tecnico para poder
    registrar los PagoCobro de esa venta (requieren un id_cuenta_por_cobrar), no porque
    haya algo pendiente de cobrar. Sin este filtro aparecia en el modulo de gestion de
    cobros una factura de contado ya saldada, confundiendo al usuario ("no debe aparecer,
    no hay nada que cobrar")."""
    admin = crear_usuario_admin(db_session)
    vendedor = crear_vendedor(db_session)
    producto = crear_producto(db_session, cantidad_unidad=10)
    crear_precio_producto(db_session, producto, "50.00")
    cliente = crear_cliente(db_session)
    VentaService.emitir_factura(
        db_session,
        id_cliente=cliente.id_cliente,
        id_usuario=admin.id_usuario,
        id_vendedor=vendedor.id_vendedor,
        condicion_pago="contado",
        pagos=pago_contado(db_session),
        items=[
            {
                "id_producto": producto.id_producto,
                "cantidad": 1,
                "precio_unitario": "50.00",
            }
        ],
    )

    resultado = PagoService.listar_cuentas_por_cobrar(db_session, id_usuario=admin.id_usuario)

    assert resultado["total"] == 0
    assert resultado["items"] == []


def test_listar_cuentas_por_cobrar_por_cliente_excluye_contado_y_calcula_saldo_vencido(db_session):
    """El listado agrupado por cliente tampoco debe mostrar a un cliente que solo tiene
    ventas de contado (CuentaPorCobrar tecnica con saldo 0), y debe sumar en saldo_vencido
    solo las cuentas de credito ya vencidas."""
    cxc, admin = _crear_cxc(db_session, Decimal("100.00"))
    cxc.fecha_vencimiento = date.today() - timedelta(days=5)
    db_session.commit()

    vendedor = crear_vendedor(db_session)
    producto = crear_producto(db_session, cantidad_unidad=10)
    crear_precio_producto(db_session, producto, "50.00")
    cliente_contado = crear_cliente(db_session)
    VentaService.emitir_factura(
        db_session,
        id_cliente=cliente_contado.id_cliente,
        id_usuario=admin.id_usuario,
        id_vendedor=vendedor.id_vendedor,
        condicion_pago="contado",
        pagos=pago_contado(db_session),
        items=[{"id_producto": producto.id_producto, "cantidad": 1, "precio_unitario": "50.00"}],
    )

    resultado = PagoService.listar_cuentas_por_cobrar_por_cliente(db_session, id_usuario=admin.id_usuario)

    assert resultado["total"] == 1
    fila = resultado["items"][0]
    assert fila["saldo_total"] == Decimal("100.00")
    assert fila["saldo_vencido"] == Decimal("100.00")


def test_listar_cuentas_por_cobrar_sin_usuario_autorizado_falla(db_session):
    _crear_cxc(db_session, Decimal("100.00"))
    with pytest.raises(PermisoDenegadoError):
        PagoService.listar_cuentas_por_cobrar(db_session)


def test_listar_cuentas_por_cobrar_por_cliente_no_trae_las_ya_pagadas_y_usa_pocas_consultas(db_session):
    """El listado por defecto no carga el historial de cuentas ya pagadas (la mayor parte de la tabla) y trae la
    factura y el cliente de todas las cuentas en la misma consulta, sin pedir cada uno por separado."""
    from sqlalchemy import event

    cxc_pagada, admin = _crear_cxc(db_session, Decimal("80.00"))
    cxc_pagada.estado = "pagada"
    cxc_pagada.saldo_pendiente = Decimal("0.00")
    db_session.commit()
    _crear_cxc(db_session, Decimal("100.00"))
    _crear_cxc(db_session, Decimal("120.00"))
    db_session.expire_all()

    consultas = []
    motor = db_session.get_bind()

    def _contar(conn, cursor, statement, parameters, context, executemany):
        consultas.append(statement)

    event.listen(motor, "before_cursor_execute", _contar)
    try:
        resultado = PagoService.listar_cuentas_por_cobrar_por_cliente(db_session, id_usuario=admin.id_usuario)
        for fila in resultado["items"]:  # el panel toca la factura y el cliente de cada cuenta
            for cuenta in fila["cuentas"]:
                _ = cuenta.factura.cliente.nombre_razon_social
    finally:
        event.remove(motor, "before_cursor_execute", _contar)

    assert sorted(f["saldo_total"] for f in resultado["items"]) == [Decimal("100.00"), Decimal("120.00")]
    # permiso (2) + listado (1) + saldos a favor de las notas (1): fijas, ninguna extra por cuenta
    assert len(consultas) <= 4, consultas


# --- Zelle / Binance: la tasa del abono general es opcional -------------------


def test_abono_general_por_zelle_sin_tasa_aplica_en_dolares_sin_equivalente_en_bolivares(db_session):
    from app.db.models import BancoMovimiento, PagoCobro

    admin = crear_usuario_admin(db_session)
    cliente = crear_cliente(db_session, limite_credito=Decimal("500.00"))
    _crear_facturas_cliente_cxc(db_session, cliente, admin, [Decimal("100.00")])
    cuenta = crear_cuenta_bancaria(db_session, saldo_total_banco=Decimal("0.00"), moneda="USD")

    resultado = PagoService.aplicar_abono_general_cliente(
        db_session,
        id_cliente=cliente.id_cliente,
        monto_abono=Decimal("60.00"),
        tasa_cambio=None,
        metodo_pago="zelle",
        id_cuenta_bancaria=cuenta.id_cuenta,
        id_usuario=admin.id_usuario,
    )

    assert resultado["monto_total_aplicado"] == Decimal("60.00")
    assert resultado["tasa_cambio_utilizada"] is None
    assert resultado["facturas_actualizadas"][0]["monto_aplicado_bs"] is None
    assert "Bs" not in resultado["facturas_actualizadas"][0]["descripcion_auditoria"]
    pago = db_session.query(PagoCobro).one()
    assert pago.monto == Decimal("60.00") and pago.monto_bolivares is None and pago.tasa_cambio is None
    movimiento = db_session.query(BancoMovimiento).filter_by(id_cuenta=cuenta.id_cuenta).one()
    assert movimiento.monto_movimiento == Decimal("60.00") and movimiento.monto_bolivares is None
    db_session.refresh(cuenta)
    assert cuenta.saldo_total_banco == Decimal("60.00")
    assert cuenta.saldo_total_banco_bs == Decimal("0.00")


def test_abono_general_por_zelle_con_tasa_sigue_guardando_el_equivalente_en_bolivares(db_session):
    from app.db.models import PagoCobro

    admin = crear_usuario_admin(db_session)
    cliente = crear_cliente(db_session, limite_credito=Decimal("500.00"))
    _crear_facturas_cliente_cxc(db_session, cliente, admin, [Decimal("100.00")])
    cuenta = crear_cuenta_bancaria(db_session, saldo_total_banco=Decimal("0.00"), moneda="USD")

    PagoService.aplicar_abono_general_cliente(
        db_session,
        id_cliente=cliente.id_cliente,
        monto_abono=Decimal("50.00"),
        tasa_cambio=Decimal("40.00"),
        metodo_pago="zelle",
        id_cuenta_bancaria=cuenta.id_cuenta,
        id_usuario=admin.id_usuario,
    )

    pago = db_session.query(PagoCobro).one()
    assert pago.monto_bolivares == Decimal("2000.00") and pago.tasa_cambio == Decimal("40.00")


def test_abono_general_con_sobreabono_por_binance_sin_tasa_ingresa_el_excedente(db_session):
    from app.db.models import BancoMovimiento

    admin = crear_usuario_admin(db_session)
    cliente = crear_cliente(db_session, limite_credito=Decimal("500.00"))
    _crear_facturas_cliente_cxc(db_session, cliente, admin, [Decimal("100.00")])
    cuenta = crear_cuenta_bancaria(db_session, saldo_total_banco=Decimal("0.00"), moneda="USD")

    resultado = PagoService.aplicar_abono_general_cliente(
        db_session,
        id_cliente=cliente.id_cliente,
        monto_abono=Decimal("130.00"),
        tasa_cambio=None,
        metodo_pago="binance",
        id_cuenta_bancaria=cuenta.id_cuenta,
        id_usuario=admin.id_usuario,
    )

    assert resultado["es_sobreabono"] is True and resultado["saldo_restante"] == Decimal("30.00")
    db_session.refresh(cuenta)
    assert cuenta.saldo_total_banco == Decimal("130.00")  # el dinero entro completo, aunque sobre
    assert all(m.monto_bolivares is None for m in db_session.query(BancoMovimiento).all())


@pytest.mark.parametrize("metodo", ["transferencia", "punto_de_venta", "efectivo"])
def test_abono_general_sin_tasa_sigue_siendo_obligatorio_fuera_de_zelle_y_binance(db_session, metodo):
    admin = crear_usuario_admin(db_session)
    cliente = crear_cliente(db_session, limite_credito=Decimal("500.00"))
    _crear_facturas_cliente_cxc(db_session, cliente, admin, [Decimal("100.00")])
    cuenta = crear_cuenta_bancaria(db_session, saldo_total_banco=Decimal("0.00"))

    with pytest.raises(ValueError, match="tasa de cambio debe ser mayor a cero"):
        PagoService.aplicar_abono_general_cliente(
            db_session,
            id_cliente=cliente.id_cliente,
            monto_abono=Decimal("10.00"),
            tasa_cambio=None,
            metodo_pago=metodo,
            id_cuenta_bancaria=cuenta.id_cuenta,
            id_usuario=admin.id_usuario,
        )


def test_abono_general_por_zelle_con_tasa_cero_o_negativa_se_rechaza(db_session):
    admin = crear_usuario_admin(db_session)
    cliente = crear_cliente(db_session, limite_credito=Decimal("500.00"))
    _crear_facturas_cliente_cxc(db_session, cliente, admin, [Decimal("100.00")])
    cuenta = crear_cuenta_bancaria(db_session, saldo_total_banco=Decimal("0.00"), moneda="USD")

    for tasa in (Decimal("0"), Decimal("-5")):
        with pytest.raises(ValueError, match="tasa de cambio debe ser mayor a cero"):
            PagoService.aplicar_abono_general_cliente(
                db_session,
                id_cliente=cliente.id_cliente,
                monto_abono=Decimal("10.00"),
                tasa_cambio=tasa,
                metodo_pago="zelle",
                id_cuenta_bancaria=cuenta.id_cuenta,
                id_usuario=admin.id_usuario,
            )


def test_cartera_por_cliente_muestra_el_saldo_a_favor_de_sus_notas_y_no_la_copia_de_las_cuentas(db_session):
    from app.db.models import CuentaPorCobrar

    admin = crear_usuario_admin(db_session)
    vendedor = crear_vendedor(db_session)
    producto = crear_producto(db_session, cantidad_unidad=50)
    crear_precio_producto(db_session, producto, "10.00")
    cliente = crear_cliente(db_session, limite_credito=Decimal("1000.00"))
    for _ in range(2):
        VentaService.emitir_factura(
            db_session,
            id_cliente=cliente.id_cliente,
            id_usuario=admin.id_usuario,
            id_vendedor=vendedor.id_vendedor,
            condicion_pago="credito",
            items=[{"id_producto": producto.id_producto, "cantidad": 1, "precio_unitario": "10.00"}],
        )
    primera = db_session.query(CuentaPorCobrar).order_by(CuentaPorCobrar.id_cuenta_por_cobrar).first()
    # Dos notas posteriores a las facturas (no se aplican solas) y una copia desactualizada en una cuenta.
    for monto in ("3.00", "4.50"):
        NotaCreditoService.crear_nota_credito_cliente(
            db_session, cliente.id_cliente, primera.id_factura, Decimal(monto), "devolucion", admin.id_usuario
        )
    primera.saldo_favor = Decimal("99.00")
    db_session.commit()

    filas = PagoService.listar_cuentas_por_cobrar_por_cliente(db_session, id_usuario=admin.id_usuario)["items"]

    fila = next(f for f in filas if f["id_cliente"] == cliente.id_cliente)
    assert fila["saldo_total"] == Decimal("20.00")
    assert fila["saldo_favor"] == Decimal("7.50")


@pytest.mark.parametrize("metodo", ["zelle", "binance"])
def test_registrar_pago_proveedor_desde_cuenta_en_dolares(db_session, metodo):
    cxp, admin = _crear_cxp(db_session, Decimal("80.00"))
    cuenta = crear_cuenta_bancaria(db_session, saldo_total_banco=Decimal("500.00"), moneda="USD")

    pago = PagoService.registrar_pago_proveedor(
        db_session,
        id_cuenta_por_pagar=cxp.id_cuenta,
        monto=Decimal("30.00"),
        metodo_pago=metodo,
        id_cuenta_bancaria=cuenta.id_cuenta,
        id_usuario=admin.id_usuario,
    )

    assert pago.id_pago_proveedor is not None
    db_session.refresh(cxp)
    db_session.refresh(cuenta)
    assert (cxp.saldo_pendiente, cxp.estado) == (Decimal("50.00"), "parcial")
    assert (cuenta.saldo_total_banco, cuenta.saldo_total_banco_bs) == (Decimal("470.00"), Decimal("0.00"))
