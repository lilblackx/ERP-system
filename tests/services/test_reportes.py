from datetime import date, datetime, time, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import text

from app.db.models import (
    Auditoria,
    BancoMovimiento,
    Caja,
    CategoriaCliente,
    ComisionFactura,
    Compra,
    CuentaPorCobrar,
    CuentaPorPagar,
    FacturaDetalle,
    NotaCreditoCliente,
    NotaCreditoProveedor,
)
from app.services.banco_movimientos import BancoMovimientoService
from app.services.comisiones import PagoComisionService
from app.services.compra_oc import CompraOCService
from app.services.compras import CompraService
from app.services.empresa import EmpresaService
from app.services.inventario import PrecioService
from app.services.nota_recepcion import NotaRecepcionService
from app.services.notas_credito import NotaCreditoService
from app.services.otros_movimientos import OtrosMovimientosService
from app.services.pagos import PagoService
from app.services.pagos_bcv import PagoBCVService
from app.services.permisos import PermisoDenegadoError
from app.services.reportes import ReporteService, _aplicaciones_nc_cliente
from app.services.tesoreria import CajaService
from app.services.ventas import VentaService
from tests.factories import (
    crear_banco,
    crear_caja,
    crear_caja_abierta,
    crear_categoria,
    crear_cliente,
    crear_cuenta_bancaria,
    crear_precio_producto,
    crear_producto,
    crear_proveedor,
    crear_ruta,
    crear_usuario_admin,
    crear_vendedor,
    pago_contado,
)

# --- aging_cuentas_por_cobrar ------------------------------------------------------


def _factura_a_credito(session, admin, cliente, total, fecha_vencimiento, porcentaje_bcv=None, **extra):
    vendedor = crear_vendedor(session)
    producto = crear_producto(session, cantidad_unidad=1000)
    crear_precio_producto(session, producto, total)
    return VentaService.emitir_factura(
        session,
        id_cliente=cliente.id_cliente,
        id_usuario=admin.id_usuario,
        id_vendedor=vendedor.id_vendedor,
        condicion_pago="credito",
        items=[
            {
                "id_producto": producto.id_producto,
                "cantidad": 1,
                "precio_unitario": str(total),
            }
        ],
        fecha_vencimiento=fecha_vencimiento,
        porcentaje_bcv=porcentaje_bcv,
        **extra,
    )


def _factura_contado(session, admin, cliente, vendedor, producto, cantidad, precio_unitario):
    return VentaService.emitir_factura(
        session,
        id_cliente=cliente.id_cliente,
        id_usuario=admin.id_usuario,
        id_vendedor=vendedor.id_vendedor,
        condicion_pago="contado",
        pagos=pago_contado(session),
        items=[
            {
                "id_producto": producto.id_producto,
                "cantidad": cantidad,
                "precio_unitario": precio_unitario,
            }
        ],
    )


def _pago_efectivo(id_caja, monto) -> dict:
    return {
        "metodo_pago": "efectivo",
        "moneda": "USD",
        "monto_moneda_origen": monto,
        "id_caja": id_caja,
        "id_cuenta_bancaria": None,
        "referencia": None,
    }


def _crear_comision(session, admin, vendedor, precio_lista, precio_venta, cantidad):
    """Una linea de venta con precio_venta > precio_lista genera comision (max(0,
    monto_venta - monto_base) en ComisionFactura, calculada automaticamente por
    VentaService.emitir_factura -- ver tests/services/test_comisiones.py."""
    producto = crear_producto(session, cantidad_unidad=100)
    crear_precio_producto(session, producto, precio_lista)
    cliente = crear_cliente(session)
    factura = VentaService.emitir_factura(
        session,
        id_cliente=cliente.id_cliente,
        id_usuario=admin.id_usuario,
        id_vendedor=vendedor.id_vendedor,
        condicion_pago="contado",
        items=[
            {
                "id_producto": producto.id_producto,
                "cantidad": cantidad,
                "precio_unitario": str(precio_venta),
            }
        ],
        pagos=pago_contado(session),
    )
    id_factura_detalle = (
        session.query(FacturaDetalle.id_factura_detalle).filter_by(id_factura=factura.id_factura).scalar()
    )
    return session.query(ComisionFactura).filter_by(id_factura_detalle=id_factura_detalle).one()


def _compra_a_credito(session, admin, proveedor, total, fecha_vencimiento):
    producto = crear_producto(session)
    return CompraService.registrar_compra(
        session,
        id_proveedor=proveedor.id_proveedor,
        id_usuario=admin.id_usuario,
        condicion_pago="credito",
        items=[
            {
                "id_producto": producto.id_producto,
                "cantidad": 1,
                "costo_unitario": str(total),
            }
        ],
        fecha_vencimiento=fecha_vencimiento,
    )


def _compra_contado(session, admin, proveedor, producto, cantidad, costo_unitario, caja):
    monto = Decimal(str(cantidad)) * Decimal(costo_unitario)
    return CompraService.registrar_compra(
        session,
        id_proveedor=proveedor.id_proveedor,
        id_usuario=admin.id_usuario,
        condicion_pago="contado",
        items=[
            {
                "id_producto": producto.id_producto,
                "cantidad": cantidad,
                "costo_unitario": costo_unitario,
            }
        ],
        pago=_pago_efectivo(caja.id_caja, monto),
    )


def _oc_recibida(
    session,
    admin,
    proveedor,
    producto,
    cantidad,
    precio_unitario,
    fecha_estimada_entrega=None,
):
    oc = CompraOCService.crear_oc(
        session,
        id_proveedor=proveedor.id_proveedor,
        items=[
            {
                "id_producto": producto.id_producto,
                "cantidad_solicitada": cantidad,
                "precio_unitario": precio_unitario,
            }
        ],
        id_usuario=admin.id_usuario,
        fecha_estimada_entrega=fecha_estimada_entrega,
    )
    NotaRecepcionService.crear_nota_recepcion(
        session,
        id_oc=oc.id_oc,
        items=[{"id_oc_detalle": oc.detalles[0].id_detalle, "cantidad_recibida": cantidad}],
        id_usuario=admin.id_usuario,
    )
    return oc


def test_aging_sin_usuario_autorizado_falla(db_session):
    with pytest.raises(PermisoDenegadoError):
        ReporteService.aging_cuentas_por_cobrar(db_session, id_usuario=None)


def test_aging_orden_invalido_falla(db_session):
    admin = crear_usuario_admin(db_session)
    with pytest.raises(ValueError, match="orden invalido"):
        ReporteService.aging_cuentas_por_cobrar(db_session, id_usuario=admin.id_usuario, orden="columna_inventada")


def test_aging_sin_cuentas_abiertas(db_session):
    admin = crear_usuario_admin(db_session)
    resultado = ReporteService.aging_cuentas_por_cobrar(db_session, id_usuario=admin.id_usuario)
    assert resultado["filas"] == []
    assert resultado["total_general"] == Decimal("0.00")


def test_aging_clasifica_por_bucket_segun_dias_vencidos(db_session):
    admin = crear_usuario_admin(db_session)
    cliente = crear_cliente(db_session, limite_credito=Decimal("10000.00"))
    hoy = date.today()

    _factura_a_credito(db_session, admin, cliente, "80.00", hoy + timedelta(days=5))  # vigente
    _factura_a_credito(db_session, admin, cliente, "50.00", hoy - timedelta(days=10))  # 1-30
    # El cliente ya tiene una vencida: la segunda a credito exige autorizacion de supervisor.
    _factura_a_credito(
        db_session,
        admin,
        cliente,
        "30.00",
        hoy - timedelta(days=45),  # 31-60
        motivo_facturas_vencidas="Cliente con mora",
        id_autorizador_facturas_vencidas=admin.id_usuario,
    )

    resultado = ReporteService.aging_cuentas_por_cobrar(db_session, id_usuario=admin.id_usuario, fecha_corte=hoy)

    buckets = {f["bucket"] for f in resultado["filas"]}
    assert buckets == {"vigente", "1-30", "31-60"}
    assert resultado["totales_por_bucket"]["1-30"] == Decimal("50.00")
    assert resultado["totales_por_bucket"]["31-60"] == Decimal("30.00")
    assert resultado["total_general"] == Decimal("160.00")


def test_aging_excluye_cuentas_pagadas_por_completo(db_session):
    admin = crear_usuario_admin(db_session)
    cliente = crear_cliente(db_session, limite_credito=Decimal("10000.00"))
    factura = _factura_a_credito(db_session, admin, cliente, "40.00", date.today() - timedelta(days=5))
    cxc = db_session.query(CuentaPorCobrar).filter_by(id_factura=factura.id_factura).one()

    caja = crear_caja(db_session)
    CajaService.abrir_caja(db_session, caja.id_caja, id_usuario=admin.id_usuario, saldo_apertura=0)
    PagoService.registrar_pago_cobro(
        db_session,
        id_cuenta_por_cobrar=cxc.id_cuenta_por_cobrar,
        monto="40.00",
        metodo_pago="efectivo",
        id_caja=caja.id_caja,
        id_usuario=admin.id_usuario,
    )

    resultado = ReporteService.aging_cuentas_por_cobrar(db_session, id_usuario=admin.id_usuario)
    assert resultado["filas"] == []


def test_aging_filtra_por_cliente(db_session):
    admin = crear_usuario_admin(db_session)
    cliente_a = crear_cliente(db_session, limite_credito=Decimal("10000.00"))
    cliente_b = crear_cliente(db_session, limite_credito=Decimal("10000.00"))
    _factura_a_credito(db_session, admin, cliente_a, "70.00", date.today() - timedelta(days=5))
    _factura_a_credito(db_session, admin, cliente_b, "20.00", date.today() - timedelta(days=5))

    resultado = ReporteService.aging_cuentas_por_cobrar(
        db_session, id_usuario=admin.id_usuario, id_cliente=cliente_a.id_cliente
    )

    assert len(resultado["filas"]) == 1
    assert resultado["filas"][0]["cliente"] == cliente_a.nombre_razon_social


def test_aging_orden_por_saldo_pendiente(db_session):
    admin = crear_usuario_admin(db_session)
    cliente = crear_cliente(db_session, limite_credito=Decimal("10000.00"))
    vencimiento = date.today() - timedelta(days=5)
    _factura_a_credito(db_session, admin, cliente, "90.00", vencimiento)
    _factura_a_credito(
        db_session,
        admin,
        cliente,
        "10.00",
        vencimiento,
        motivo_facturas_vencidas="Cliente con mora",
        id_autorizador_facturas_vencidas=admin.id_usuario,
    )

    resultado = ReporteService.aging_cuentas_por_cobrar(
        db_session, id_usuario=admin.id_usuario, orden="saldo_pendiente"
    )

    saldos = [f["saldo_pendiente"] for f in resultado["filas"]]
    assert saldos == sorted(saldos)


# --- ventas_por_periodo --------------------------------------------------------------


def test_ventas_por_periodo_sin_usuario_autorizado_falla(db_session):
    with pytest.raises(PermisoDenegadoError):
        ReporteService.ventas_por_periodo(
            db_session,
            id_usuario=None,
            fecha_desde=date.today(),
            fecha_hasta=date.today(),
        )


def test_ventas_por_periodo_agrupacion_invalida_falla(db_session):
    admin = crear_usuario_admin(db_session)
    with pytest.raises(ValueError, match="agrupacion invalida"):
        ReporteService.ventas_por_periodo(
            db_session,
            id_usuario=admin.id_usuario,
            fecha_desde=date.today(),
            fecha_hasta=date.today(),
            agrupacion="semana",
        )


def test_ventas_por_periodo_rango_invertido_falla(db_session):
    admin = crear_usuario_admin(db_session)
    with pytest.raises(ValueError, match="fecha_desde"):
        ReporteService.ventas_por_periodo(
            db_session,
            id_usuario=admin.id_usuario,
            fecha_desde=date.today(),
            fecha_hasta=date.today() - timedelta(days=1),
        )


def test_ventas_por_periodo_agrupa_por_dia_y_excluye_anuladas(db_session):
    admin = crear_usuario_admin(db_session)
    vendedor = crear_vendedor(db_session)
    producto = crear_producto(db_session, cantidad_unidad=100)
    crear_precio_producto(db_session, producto, "5.00")
    cliente = crear_cliente(db_session)

    _factura_contado(db_session, admin, cliente, vendedor, producto, 2, "10.00")  # 20.00
    _factura_contado(db_session, admin, cliente, vendedor, producto, 1, "5.00")  # 5.00
    # precio_unitario == precio_lista ("5.00"): monto_comision = 0, no genera ComisionFactura
    # -- si no, la comision nace 'liberada' (factura de contado) y el guard nuevo de
    # anular_factura (ventas.py) bloquea la anulacion de mas abajo.
    anulada = _factura_contado(db_session, admin, cliente, vendedor, producto, 1, "5.00")
    VentaService.anular_factura(db_session, anulada.id_factura, id_usuario=admin.id_usuario, motivo="prueba")

    resultado = ReporteService.ventas_por_periodo(
        db_session,
        id_usuario=admin.id_usuario,
        fecha_desde=date.today(),
        fecha_hasta=date.today(),
        agrupacion="dia",
    )

    assert len(resultado["filas"]) == 1
    assert resultado["filas"][0]["cantidad_facturas"] == 2
    assert resultado["filas"][0]["total"] == Decimal("25.00")
    assert resultado["total_facturas"] == 2
    assert resultado["total_general"] == Decimal("25.00")


# --- ventas_por_cliente ---------------------------------------------------------------


def test_ventas_por_cliente_sin_usuario_autorizado_falla(db_session):
    with pytest.raises(PermisoDenegadoError):
        ReporteService.ventas_por_cliente(
            db_session,
            id_usuario=None,
            fecha_desde=date.today(),
            fecha_hasta=date.today(),
        )


def test_ventas_por_cliente_arma_ranking_descendente(db_session):
    admin = crear_usuario_admin(db_session)
    vendedor = crear_vendedor(db_session)
    producto = crear_producto(db_session, cantidad_unidad=100)
    crear_precio_producto(db_session, producto, "10.00")
    cliente_a = crear_cliente(db_session, nombre_razon_social="Cliente A")
    cliente_b = crear_cliente(db_session, nombre_razon_social="Cliente B")

    _factura_contado(db_session, admin, cliente_a, vendedor, producto, 1, "10.00")
    _factura_contado(db_session, admin, cliente_b, vendedor, producto, 1, "50.00")

    resultado = ReporteService.ventas_por_cliente(
        db_session,
        id_usuario=admin.id_usuario,
        fecha_desde=date.today(),
        fecha_hasta=date.today(),
    )

    assert [f["cliente"] for f in resultado["filas"]] == ["Cliente B", "Cliente A"]
    assert resultado["total_general"] == Decimal("60.00")


# --- ventas_por_vendedor --------------------------------------------------------------


def test_ventas_por_vendedor_sin_usuario_autorizado_falla(db_session):
    with pytest.raises(PermisoDenegadoError):
        ReporteService.ventas_por_vendedor(
            db_session,
            id_usuario=None,
            fecha_desde=date.today(),
            fecha_hasta=date.today(),
        )


def test_ventas_por_vendedor_agrupa_correctamente(db_session):
    admin = crear_usuario_admin(db_session)
    vendedor_a = crear_vendedor(db_session, nombre_vendedor="Vendedor A")
    vendedor_b = crear_vendedor(db_session, nombre_vendedor="Vendedor B")
    producto = crear_producto(db_session, cantidad_unidad=100)
    crear_precio_producto(db_session, producto, "5.00")
    cliente = crear_cliente(db_session)

    _factura_contado(db_session, admin, cliente, vendedor_a, producto, 1, "10.00")
    _factura_contado(db_session, admin, cliente, vendedor_a, producto, 1, "15.00")
    _factura_contado(db_session, admin, cliente, vendedor_b, producto, 1, "5.00")

    resultado = ReporteService.ventas_por_vendedor(
        db_session,
        id_usuario=admin.id_usuario,
        fecha_desde=date.today(),
        fecha_hasta=date.today(),
    )

    por_vendedor = {f["vendedor"]: f for f in resultado["filas"]}
    assert por_vendedor["Vendedor A"]["cantidad_facturas"] == 2
    assert por_vendedor["Vendedor A"]["total"] == Decimal("25.00")
    assert por_vendedor["Vendedor B"]["total"] == Decimal("5.00")


def test_ventas_por_vendedor_calcula_ticket_promedio(db_session):
    """'drop site' pedido por el cliente (2026-09-02): total facturado en $ entre
    cantidad de facturas."""
    admin = crear_usuario_admin(db_session)
    vendedor = crear_vendedor(db_session)
    producto = crear_producto(db_session, cantidad_unidad=100)
    crear_precio_producto(db_session, producto, "10.00")
    cliente = crear_cliente(db_session)

    _factura_contado(db_session, admin, cliente, vendedor, producto, 1, "10.00")
    _factura_contado(db_session, admin, cliente, vendedor, producto, 1, "20.00")

    resultado = ReporteService.ventas_por_vendedor(
        db_session,
        id_usuario=admin.id_usuario,
        fecha_desde=date.today(),
        fecha_hasta=date.today(),
    )

    fila = resultado["filas"][0]
    assert fila["total"] == Decimal("30.00")
    assert fila["cantidad_facturas"] == 2
    assert fila["ticket_promedio"] == Decimal("15.00")


# --- ventas_por_ruta --------------------------------------------------------------------


def test_ventas_por_ruta_sin_usuario_autorizado_falla(db_session):
    with pytest.raises(PermisoDenegadoError):
        ReporteService.ventas_por_ruta(
            db_session,
            id_usuario=None,
            fecha_desde=date.today(),
            fecha_hasta=date.today(),
        )


def test_ventas_por_ruta_fecha_desde_posterior_a_hasta_falla(db_session):
    admin = crear_usuario_admin(db_session)
    with pytest.raises(ValueError, match="fecha_desde"):
        ReporteService.ventas_por_ruta(
            db_session,
            id_usuario=admin.id_usuario,
            fecha_desde=date.today(),
            fecha_hasta=date.today() - timedelta(days=1),
        )


def test_ventas_por_ruta_agrupa_por_ruta_del_vendedor_y_calcula_ticket_promedio(
    db_session,
):
    admin = crear_usuario_admin(db_session)
    ruta_norte = crear_ruta(db_session, nombre_ruta="Ruta Norte")
    ruta_sur = crear_ruta(db_session, nombre_ruta="Ruta Sur")
    vendedor_norte = crear_vendedor(db_session, nombre_vendedor="Vendedor Norte", ruta=ruta_norte)
    otro_vendedor_norte = crear_vendedor(db_session, nombre_vendedor="Otro Vendedor Norte", ruta=ruta_norte)
    vendedor_sur = crear_vendedor(db_session, nombre_vendedor="Vendedor Sur", ruta=ruta_sur)
    producto = crear_producto(db_session, cantidad_unidad=100)
    crear_precio_producto(db_session, producto, "5.00")
    cliente = crear_cliente(db_session)

    _factura_contado(db_session, admin, cliente, vendedor_norte, producto, 1, "10.00")
    _factura_contado(db_session, admin, cliente, otro_vendedor_norte, producto, 1, "20.00")
    _factura_contado(db_session, admin, cliente, vendedor_sur, producto, 1, "5.00")

    resultado = ReporteService.ventas_por_ruta(
        db_session,
        id_usuario=admin.id_usuario,
        fecha_desde=date.today(),
        fecha_hasta=date.today(),
    )

    por_ruta = {f["ruta"]: f for f in resultado["filas"]}
    assert por_ruta["Ruta Norte"]["cantidad_facturas"] == 2
    assert por_ruta["Ruta Norte"]["total"] == Decimal("30.00")
    assert por_ruta["Ruta Norte"]["ticket_promedio"] == Decimal("15.00")
    assert por_ruta["Ruta Sur"]["total"] == Decimal("5.00")
    assert por_ruta["Ruta Sur"]["ticket_promedio"] == Decimal("5.00")
    assert resultado["total_general"] == Decimal("35.00")


def test_ventas_por_ruta_excluye_anuladas(db_session):
    admin = crear_usuario_admin(db_session)
    ruta = crear_ruta(db_session)
    vendedor = crear_vendedor(db_session, ruta=ruta)
    producto = crear_producto(db_session, cantidad_unidad=100)
    crear_precio_producto(db_session, producto, "10.00")
    cliente = crear_cliente(db_session)

    _factura_contado(db_session, admin, cliente, vendedor, producto, 1, "10.00")
    # precio_unitario == precio_lista ("10.00"): monto_comision = 0, no genera
    # ComisionFactura -- si no, la comision nace 'liberada' (factura de contado) y el
    # guard nuevo de anular_factura (ventas.py) bloquea la anulacion de mas abajo.
    anulada = _factura_contado(db_session, admin, cliente, vendedor, producto, 1, "10.00")
    VentaService.anular_factura(
        db_session,
        anulada.id_factura,
        id_usuario=admin.id_usuario,
        motivo="Error de carga",
    )

    resultado = ReporteService.ventas_por_ruta(
        db_session,
        id_usuario=admin.id_usuario,
        fecha_desde=date.today(),
        fecha_hasta=date.today(),
    )

    assert resultado["filas"][0]["cantidad_facturas"] == 1
    assert resultado["filas"][0]["total"] == Decimal("10.00")


# --- activacion_clientes ----------------------------------------------------------------


def test_activacion_clientes_sin_usuario_autorizado_falla(db_session):
    with pytest.raises(PermisoDenegadoError):
        ReporteService.activacion_clientes(
            db_session,
            id_usuario=None,
            fecha_desde=date.today(),
            fecha_hasta=date.today(),
        )


def test_activacion_clientes_fecha_desde_posterior_a_hasta_falla(db_session):
    admin = crear_usuario_admin(db_session)
    with pytest.raises(ValueError, match="fecha_desde"):
        ReporteService.activacion_clientes(
            db_session,
            id_usuario=admin.id_usuario,
            fecha_desde=date.today(),
            fecha_hasta=date.today() - timedelta(days=1),
        )


def test_activacion_clientes_calcula_efectividad_contra_meta_del_vendedor(db_session):
    admin = crear_usuario_admin(db_session)
    vendedor = crear_vendedor(db_session, meta_activacion=4)
    producto = crear_producto(db_session, cantidad_unidad=100)
    crear_precio_producto(db_session, producto, "10.00")
    cliente = crear_cliente(db_session, vendedor_cliente=vendedor.id_vendedor)

    _factura_contado(db_session, admin, cliente, vendedor, producto, 1, "10.00")
    _factura_contado(db_session, admin, cliente, vendedor, producto, 1, "10.00")

    resultado = ReporteService.activacion_clientes(
        db_session,
        id_usuario=admin.id_usuario,
        fecha_desde=date.today(),
        fecha_hasta=date.today(),
    )

    fila = next(f for f in resultado["filas"] if f["cliente"] == cliente.nombre_razon_social)
    assert fila["cantidad_facturas"] == 2
    assert fila["meta_activacion"] == 4
    assert fila["efectividad_pct"] == 50.0
    assert fila["activo"] is True
    assert resultado["total_activos"] == 1
    assert resultado["efectividad_promedio"] == 50.0


def test_activacion_clientes_sin_compras_queda_inactivo(db_session):
    admin = crear_usuario_admin(db_session)
    vendedor = crear_vendedor(db_session, meta_activacion=4)
    crear_cliente(
        db_session,
        vendedor_cliente=vendedor.id_vendedor,
        nombre_razon_social="Cliente sin compras",
    )

    resultado = ReporteService.activacion_clientes(
        db_session,
        id_usuario=admin.id_usuario,
        fecha_desde=date.today(),
        fecha_hasta=date.today(),
    )

    fila = next(f for f in resultado["filas"] if f["cliente"] == "Cliente sin compras")
    assert fila["cantidad_facturas"] == 0
    assert fila["activo"] is False
    assert fila["efectividad_pct"] == 0.0


def test_activacion_clientes_sin_meta_configurada_no_calcula_efectividad(db_session):
    admin = crear_usuario_admin(db_session)
    vendedor = crear_vendedor(db_session)
    producto = crear_producto(db_session, cantidad_unidad=100)
    crear_precio_producto(db_session, producto, "10.00")
    cliente = crear_cliente(db_session, vendedor_cliente=vendedor.id_vendedor)

    _factura_contado(db_session, admin, cliente, vendedor, producto, 1, "10.00")

    resultado = ReporteService.activacion_clientes(
        db_session,
        id_usuario=admin.id_usuario,
        fecha_desde=date.today(),
        fecha_hasta=date.today(),
    )

    fila = next(f for f in resultado["filas"] if f["cliente"] == cliente.nombre_razon_social)
    assert fila["meta_activacion"] is None
    assert fila["efectividad_pct"] is None
    assert resultado["efectividad_promedio"] is None


def test_activacion_clientes_excluye_anuladas(db_session):
    admin = crear_usuario_admin(db_session)
    vendedor = crear_vendedor(db_session, meta_activacion=1)
    producto = crear_producto(db_session, cantidad_unidad=100)
    crear_precio_producto(db_session, producto, "10.00")
    cliente = crear_cliente(db_session, vendedor_cliente=vendedor.id_vendedor)

    anulada = _factura_contado(db_session, admin, cliente, vendedor, producto, 1, "10.00")
    VentaService.anular_factura(
        db_session,
        anulada.id_factura,
        id_usuario=admin.id_usuario,
        motivo="Error de carga",
    )

    resultado = ReporteService.activacion_clientes(
        db_session,
        id_usuario=admin.id_usuario,
        fecha_desde=date.today(),
        fecha_hasta=date.today(),
    )

    fila = next(f for f in resultado["filas"] if f["cliente"] == cliente.nombre_razon_social)
    assert fila["cantidad_facturas"] == 0
    assert fila["activo"] is False


def test_activacion_clientes_filtra_por_vendedor(db_session):
    admin = crear_usuario_admin(db_session)
    vendedor_a = crear_vendedor(db_session, meta_activacion=4)
    vendedor_b = crear_vendedor(db_session, meta_activacion=4)
    cliente_a = crear_cliente(
        db_session,
        vendedor_cliente=vendedor_a.id_vendedor,
        nombre_razon_social="Cliente A",
    )
    crear_cliente(
        db_session,
        vendedor_cliente=vendedor_b.id_vendedor,
        nombre_razon_social="Cliente B",
    )

    resultado = ReporteService.activacion_clientes(
        db_session,
        id_usuario=admin.id_usuario,
        fecha_desde=date.today(),
        fecha_hasta=date.today(),
        id_vendedor=vendedor_a.id_vendedor,
    )

    assert [f["cliente"] for f in resultado["filas"]] == [cliente_a.nombre_razon_social]


def test_activacion_clientes_ignora_clientes_sin_vendedor_asignado(db_session):
    admin = crear_usuario_admin(db_session)
    crear_cliente(db_session, vendedor_cliente=None, nombre_razon_social="Cliente huerfano")

    resultado = ReporteService.activacion_clientes(
        db_session,
        id_usuario=admin.id_usuario,
        fecha_desde=date.today(),
        fecha_hasta=date.today(),
    )

    assert "Cliente huerfano" not in [f["cliente"] for f in resultado["filas"]]


# --- productos_mas_vendidos ------------------------------------------------------------


def test_productos_mas_vendidos_sin_usuario_autorizado_falla(db_session):
    with pytest.raises(PermisoDenegadoError):
        ReporteService.productos_mas_vendidos(
            db_session,
            id_usuario=None,
            fecha_desde=date.today(),
            fecha_hasta=date.today(),
        )


def test_productos_mas_vendidos_orden_invalido_falla(db_session):
    admin = crear_usuario_admin(db_session)
    with pytest.raises(ValueError, match="orden invalido"):
        ReporteService.productos_mas_vendidos(
            db_session,
            id_usuario=admin.id_usuario,
            fecha_desde=date.today(),
            fecha_hasta=date.today(),
            orden="lateral",
        )


def test_productos_mas_vendidos_respeta_orden_asc_y_desc(db_session):
    admin = crear_usuario_admin(db_session)
    vendedor = crear_vendedor(db_session)
    cliente = crear_cliente(db_session)
    producto_popular = crear_producto(db_session, cantidad_unidad=100, nombre_producto="Popular")
    crear_precio_producto(db_session, producto_popular, "10.00")
    producto_lento = crear_producto(db_session, cantidad_unidad=100, nombre_producto="Lento")
    crear_precio_producto(db_session, producto_lento, "2.00")

    _factura_contado(db_session, admin, cliente, vendedor, producto_popular, 5, "10.00")  # 50.00
    _factura_contado(db_session, admin, cliente, vendedor, producto_lento, 1, "2.00")  # 2.00

    mas_vendidos = ReporteService.productos_mas_vendidos(
        db_session,
        id_usuario=admin.id_usuario,
        fecha_desde=date.today(),
        fecha_hasta=date.today(),
        orden="desc",
    )
    menos_vendidos = ReporteService.productos_mas_vendidos(
        db_session,
        id_usuario=admin.id_usuario,
        fecha_desde=date.today(),
        fecha_hasta=date.today(),
        orden="asc",
    )

    assert mas_vendidos["filas"][0]["producto"] == "Popular"
    assert menos_vendidos["filas"][0]["producto"] == "Lento"


def test_productos_mas_vendidos_separa_bultos_y_unidades(db_session):
    """Los bultos y las unidades del mismo producto no se suman en una sola cantidad."""
    admin = crear_usuario_admin(db_session)
    vendedor = crear_vendedor(db_session)
    cliente = crear_cliente(db_session)
    producto = crear_producto(db_session, cantidad_unidad=200, cantidad_caja=12, nombre_producto="Mixto")
    crear_precio_producto(db_session, producto, "24.00")

    for cantidad, tipo, precio in ((2, "bulto", "24.00"), (3, "unidad", "2.00"), (1, "bulto", "24.00")):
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
                    "cantidad": cantidad,
                    "precio_unitario": precio,
                    "tipo_venta": tipo,
                }
            ],
        )

    resultado = ReporteService.productos_mas_vendidos(
        db_session,
        id_usuario=admin.id_usuario,
        fecha_desde=date.today(),
        fecha_hasta=date.today(),
    )

    fila = resultado["filas"][0]
    assert fila["bultos"] == Decimal("3.00")
    assert fila["unidades"] == Decimal("3.00")
    assert fila["total"] == Decimal("78.00")  # 3 x 24 + 3 x 2
    assert "cantidad" not in fila


# --- facturas_anuladas -----------------------------------------------------------------


def test_facturas_anuladas_sin_usuario_autorizado_falla(db_session):
    with pytest.raises(PermisoDenegadoError):
        ReporteService.facturas_anuladas(
            db_session,
            id_usuario=None,
            fecha_desde=date.today(),
            fecha_hasta=date.today(),
        )


def test_facturas_anuladas_incluye_motivo_desde_auditoria(db_session):
    admin = crear_usuario_admin(db_session)
    vendedor = crear_vendedor(db_session)
    producto = crear_producto(db_session, cantidad_unidad=100)
    crear_precio_producto(db_session, producto, "10.00")
    cliente = crear_cliente(db_session)

    factura = _factura_contado(db_session, admin, cliente, vendedor, producto, 1, "10.00")
    VentaService.anular_factura(
        db_session,
        factura.id_factura,
        id_usuario=admin.id_usuario,
        motivo="cliente arrepentido",
    )

    resultado = ReporteService.facturas_anuladas(
        db_session,
        id_usuario=admin.id_usuario,
        fecha_desde=date.today(),
        fecha_hasta=date.today(),
    )

    assert resultado["total_facturas"] == 1
    assert resultado["filas"][0]["numero_factura"] == factura.numero_factura
    assert resultado["filas"][0]["motivo"] == "cliente arrepentido"


def test_facturas_anuladas_no_incluye_facturas_vigentes(db_session):
    admin = crear_usuario_admin(db_session)
    vendedor = crear_vendedor(db_session)
    producto = crear_producto(db_session, cantidad_unidad=100)
    crear_precio_producto(db_session, producto, "10.00")
    cliente = crear_cliente(db_session)
    _factura_contado(db_session, admin, cliente, vendedor, producto, 1, "10.00")

    resultado = ReporteService.facturas_anuladas(
        db_session,
        id_usuario=admin.id_usuario,
        fecha_desde=date.today(),
        fecha_hasta=date.today(),
    )

    assert resultado["filas"] == []


# --- notas_credito_emitidas -------------------------------------------------------------


def test_notas_credito_emitidas_sin_usuario_autorizado_falla(db_session):
    with pytest.raises(PermisoDenegadoError):
        ReporteService.notas_credito_emitidas(
            db_session,
            id_usuario=None,
            fecha_desde=date.today(),
            fecha_hasta=date.today(),
        )


def _hoy_en_la_base(session) -> date:
    """La fecha de las notas de credito la pone la base (GETDATE) y no Python: con SQL Server en un contenedor
    (UTC) y la PC en otra zona horaria, a ciertas horas del dia no coinciden y `date.today()` cae en otro dia."""
    return session.execute(text("SELECT CAST(GETDATE() AS DATE)")).scalar()


def test_notas_credito_emitidas_lista_las_generadas_al_anular_con_pago(db_session):
    """anular_factura() solo genera NotaCreditoCliente si la cuenta por cobrar ya tenia
    pagos aplicados -- una factura de contado pagada de contado en la emision siempre
    cae en ese caso."""
    admin = crear_usuario_admin(db_session)
    vendedor = crear_vendedor(db_session)
    producto = crear_producto(db_session, cantidad_unidad=100)
    crear_precio_producto(db_session, producto, "20.00")
    cliente = crear_cliente(db_session)
    caja = crear_caja(db_session)
    CajaService.abrir_caja(db_session, caja.id_caja, id_usuario=admin.id_usuario, saldo_apertura=0)

    factura = VentaService.emitir_factura(
        db_session,
        id_cliente=cliente.id_cliente,
        id_usuario=admin.id_usuario,
        id_vendedor=vendedor.id_vendedor,
        condicion_pago="contado",
        items=[
            {
                "id_producto": producto.id_producto,
                "cantidad": 1,
                "precio_unitario": "20.00",
            }
        ],
        pagos=[
            {
                "metodo_pago": "efectivo",
                "moneda": "USD",
                "monto_moneda_origen": Decimal("20.00"),
                "id_caja": caja.id_caja,
            }
        ],
    )
    VentaService.anular_factura(db_session, factura.id_factura, id_usuario=admin.id_usuario, motivo="devolucion")

    resultado = ReporteService.notas_credito_emitidas(
        db_session,
        id_usuario=admin.id_usuario,
        fecha_desde=_hoy_en_la_base(db_session),
        fecha_hasta=_hoy_en_la_base(db_session),
    )

    assert len(resultado["filas"]) == 1
    fila = resultado["filas"][0]
    assert fila["monto"] == Decimal("20.00")
    assert fila["motivo"] == "devolucion"
    assert fila["estado"] == "disponible"
    assert fila["numero_factura_origen"] == factura.numero_factura
    assert resultado["total_general"] == Decimal("20.00")


def test_notas_credito_emitidas_filtra_por_cliente(db_session):
    admin = crear_usuario_admin(db_session)
    vendedor = crear_vendedor(db_session)
    producto = crear_producto(db_session, cantidad_unidad=100)
    crear_precio_producto(db_session, producto, "10.00")
    cliente_a = crear_cliente(db_session)
    cliente_b = crear_cliente(db_session)
    caja = crear_caja(db_session)
    CajaService.abrir_caja(db_session, caja.id_caja, id_usuario=admin.id_usuario, saldo_apertura=0)

    for cliente in (cliente_a, cliente_b):
        factura = VentaService.emitir_factura(
            db_session,
            id_cliente=cliente.id_cliente,
            id_usuario=admin.id_usuario,
            id_vendedor=vendedor.id_vendedor,
            condicion_pago="contado",
            items=[
                {
                    "id_producto": producto.id_producto,
                    "cantidad": 1,
                    "precio_unitario": "10.00",
                }
            ],
            pagos=[
                {
                    "metodo_pago": "efectivo",
                    "moneda": "USD",
                    "monto_moneda_origen": Decimal("10.00"),
                    "id_caja": caja.id_caja,
                }
            ],
        )
        VentaService.anular_factura(db_session, factura.id_factura, id_usuario=admin.id_usuario, motivo="prueba")

    resultado = ReporteService.notas_credito_emitidas(
        db_session,
        id_usuario=admin.id_usuario,
        fecha_desde=_hoy_en_la_base(db_session),
        fecha_hasta=_hoy_en_la_base(db_session),
        id_cliente=cliente_a.id_cliente,
    )

    assert len(resultado["filas"]) == 1
    assert resultado["filas"][0]["cliente"] == cliente_a.nombre_razon_social


# --- ventas_contado_vs_credito -----------------------------------------------------------


def test_ventas_contado_vs_credito_sin_usuario_autorizado_falla(db_session):
    with pytest.raises(PermisoDenegadoError):
        ReporteService.ventas_contado_vs_credito(
            db_session,
            id_usuario=None,
            fecha_desde=date.today(),
            fecha_hasta=date.today(),
        )


def test_ventas_contado_vs_credito_separa_correctamente(db_session):
    admin = crear_usuario_admin(db_session)
    vendedor = crear_vendedor(db_session)
    producto = crear_producto(db_session, cantidad_unidad=100)
    crear_precio_producto(db_session, producto, "30.00")
    cliente_contado = crear_cliente(db_session)
    cliente_credito = crear_cliente(db_session, limite_credito=Decimal("10000.00"))

    _factura_contado(db_session, admin, cliente_contado, vendedor, producto, 1, "30.00")
    _factura_a_credito(db_session, admin, cliente_credito, "70.00", date.today() + timedelta(days=30))

    resultado = ReporteService.ventas_contado_vs_credito(
        db_session,
        id_usuario=admin.id_usuario,
        fecha_desde=date.today(),
        fecha_hasta=date.today(),
    )

    por_condicion = {f["condicion_pago"]: f for f in resultado["filas"]}
    assert por_condicion["contado"]["total"] == Decimal("30.00")
    assert por_condicion["credito"]["total"] == Decimal("70.00")
    assert resultado["total_general"] == Decimal("100.00")
    assert por_condicion["contado"]["porcentaje"] == Decimal("30.00")
    assert por_condicion["credito"]["porcentaje"] == Decimal("70.00")


# --- margen_utilidad_productos ------------------------------------------------------------


def test_margen_utilidad_sin_usuario_autorizado_falla(db_session):
    with pytest.raises(PermisoDenegadoError):
        ReporteService.margen_utilidad_productos(
            db_session,
            id_usuario=None,
            fecha_desde=date.today(),
            fecha_hasta=date.today(),
        )


def test_margen_utilidad_calcula_ingreso_costo_y_margen(db_session):
    admin = crear_usuario_admin(db_session)
    vendedor = crear_vendedor(db_session)
    cliente = crear_cliente(db_session)
    producto = crear_producto(db_session, cantidad_unidad=100, costo_producto=Decimal("6.00"))
    crear_precio_producto(db_session, producto, "10.00")

    _factura_contado(db_session, admin, cliente, vendedor, producto, 10, "10.00")  # ingreso 100, costo 60

    resultado = ReporteService.margen_utilidad_productos(
        db_session,
        id_usuario=admin.id_usuario,
        fecha_desde=date.today(),
        fecha_hasta=date.today(),
    )

    assert len(resultado["filas"]) == 1
    fila = resultado["filas"][0]
    assert fila["ingreso"] == Decimal("100.00")
    assert fila["costo"] == Decimal("60.00")
    assert fila["margen"] == Decimal("40.00")
    assert fila["margen_pct"] == Decimal("40.00")
    assert resultado["total_margen"] == Decimal("40.00")


def test_margen_utilidad_linea_por_bulto_costea_las_unidades_del_bulto(db_session):
    """costo_producto es el costo de UNA unidad: 2 bultos de 12 unidades a $2 la unidad cuestan $48, no $4."""
    admin = crear_usuario_admin(db_session)
    vendedor = crear_vendedor(db_session)
    cliente = crear_cliente(db_session)
    producto = crear_producto(db_session, cantidad_unidad=100, cantidad_caja=12, costo_producto=Decimal("2.00"))
    crear_precio_producto(db_session, producto, "30.00")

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
                "cantidad": 2,
                "precio_unitario": "30.00",
                "tipo_venta": "bulto",
            }
        ],
    )

    resultado = ReporteService.margen_utilidad_productos(
        db_session,
        id_usuario=admin.id_usuario,
        fecha_desde=date.today(),
        fecha_hasta=date.today(),
    )

    fila = resultado["filas"][0]
    assert fila["ingreso"] == Decimal("60.00")
    assert fila["costo"] == Decimal("48.00")
    assert fila["margen"] == Decimal("12.00")
    assert fila["bultos"] == Decimal("2.00")
    assert fila["unidades"] == Decimal("0.00")


# --- compras_por_periodo -------------------------------------------------------------


def test_compras_por_periodo_sin_usuario_autorizado_falla(db_session):
    with pytest.raises(PermisoDenegadoError):
        ReporteService.compras_por_periodo(
            db_session,
            id_usuario=None,
            fecha_desde=date.today(),
            fecha_hasta=date.today(),
        )


def test_compras_por_periodo_agrupacion_invalida_falla(db_session):
    admin = crear_usuario_admin(db_session)
    with pytest.raises(ValueError, match="agrupacion invalida"):
        ReporteService.compras_por_periodo(
            db_session,
            id_usuario=admin.id_usuario,
            fecha_desde=date.today(),
            fecha_hasta=date.today(),
            agrupacion="semana",
        )


def test_compras_por_periodo_agrupa_por_dia_y_excluye_anuladas(db_session):
    admin = crear_usuario_admin(db_session)
    proveedor = crear_proveedor(db_session)
    producto = crear_producto(db_session, cantidad_unidad=0)
    caja = crear_caja(db_session)
    CajaService.abrir_caja(
        db_session,
        caja.id_caja,
        id_usuario=admin.id_usuario,
        saldo_apertura=Decimal("1000.00"),
    )

    _compra_contado(db_session, admin, proveedor, producto, 5, "10.00", caja)  # 50.00
    compra_anulada = _compra_contado(db_session, admin, proveedor, producto, 1, "10.00", caja)
    CompraService.anular_compra(
        db_session,
        compra_anulada.id_compra,
        id_usuario=admin.id_usuario,
        motivo="Error",
    )

    resultado = ReporteService.compras_por_periodo(
        db_session,
        id_usuario=admin.id_usuario,
        fecha_desde=date.today(),
        fecha_hasta=date.today(),
        agrupacion="dia",
    )

    assert len(resultado["filas"]) == 1
    assert resultado["filas"][0]["cantidad_compras"] == 1
    assert resultado["total_general"] == Decimal("50.00")


# --- compras_por_proveedor ------------------------------------------------------------


def test_compras_por_proveedor_sin_usuario_autorizado_falla(db_session):
    with pytest.raises(PermisoDenegadoError):
        ReporteService.compras_por_proveedor(
            db_session,
            id_usuario=None,
            fecha_desde=date.today(),
            fecha_hasta=date.today(),
        )


def test_compras_por_proveedor_arma_ranking_descendente(db_session):
    admin = crear_usuario_admin(db_session)
    producto = crear_producto(db_session, cantidad_unidad=0)
    proveedor_grande = crear_proveedor(db_session)
    proveedor_chico = crear_proveedor(db_session)
    caja = crear_caja(db_session)
    CajaService.abrir_caja(
        db_session,
        caja.id_caja,
        id_usuario=admin.id_usuario,
        saldo_apertura=Decimal("1000.00"),
    )

    _compra_contado(db_session, admin, proveedor_grande, producto, 10, "10.00", caja)  # 100.00
    _compra_contado(db_session, admin, proveedor_chico, producto, 1, "5.00", caja)  # 5.00

    resultado = ReporteService.compras_por_proveedor(
        db_session,
        id_usuario=admin.id_usuario,
        fecha_desde=date.today(),
        fecha_hasta=date.today(),
    )

    assert resultado["filas"][0]["proveedor"] == proveedor_grande.nombre_razon_social
    assert resultado["filas"][0]["total"] == Decimal("100.00")
    assert resultado["total_general"] == Decimal("105.00")


# --- compras_por_producto -------------------------------------------------------------


def test_compras_por_producto_sin_usuario_autorizado_falla(db_session):
    with pytest.raises(PermisoDenegadoError):
        ReporteService.compras_por_producto(
            db_session,
            id_usuario=None,
            fecha_desde=date.today(),
            fecha_hasta=date.today(),
        )


def test_compras_por_producto_orden_invalido_falla(db_session):
    admin = crear_usuario_admin(db_session)
    with pytest.raises(ValueError, match="orden invalido"):
        ReporteService.compras_por_producto(
            db_session,
            id_usuario=admin.id_usuario,
            fecha_desde=date.today(),
            fecha_hasta=date.today(),
            orden="ZZZ",
        )


def test_compras_por_producto_respeta_orden_asc_y_desc(db_session):
    admin = crear_usuario_admin(db_session)
    proveedor = crear_proveedor(db_session)
    producto_caro = crear_producto(db_session, cantidad_unidad=0)
    producto_barato = crear_producto(db_session, cantidad_unidad=0)
    caja = crear_caja(db_session)
    CajaService.abrir_caja(
        db_session,
        caja.id_caja,
        id_usuario=admin.id_usuario,
        saldo_apertura=Decimal("1000.00"),
    )

    _compra_contado(db_session, admin, proveedor, producto_caro, 10, "10.00", caja)  # 100.00
    _compra_contado(db_session, admin, proveedor, producto_barato, 1, "5.00", caja)  # 5.00

    desc = ReporteService.compras_por_producto(
        db_session,
        id_usuario=admin.id_usuario,
        fecha_desde=date.today(),
        fecha_hasta=date.today(),
        orden="desc",
    )
    asc = ReporteService.compras_por_producto(
        db_session,
        id_usuario=admin.id_usuario,
        fecha_desde=date.today(),
        fecha_hasta=date.today(),
        orden="asc",
    )

    assert desc["filas"][0]["producto"] == producto_caro.nombre_producto
    assert asc["filas"][0]["producto"] == producto_barato.nombre_producto


# --- ordenes_compra_abiertas -----------------------------------------------------------


def test_ordenes_compra_abiertas_sin_usuario_autorizado_falla(db_session):
    with pytest.raises(PermisoDenegadoError):
        ReporteService.ordenes_compra_abiertas(db_session, id_usuario=None)


def test_ordenes_compra_abiertas_excluye_completas(db_session):
    admin = crear_usuario_admin(db_session)
    proveedor = crear_proveedor(db_session)
    producto = crear_producto(db_session, cantidad_unidad=0)

    oc_completa = _oc_recibida(db_session, admin, proveedor, producto, 5, "10.00")

    oc_parcial = CompraOCService.crear_oc(
        db_session,
        id_proveedor=proveedor.id_proveedor,
        items=[
            {
                "id_producto": producto.id_producto,
                "cantidad_solicitada": 10,
                "precio_unitario": "10.00",
            }
        ],
        id_usuario=admin.id_usuario,
    )
    NotaRecepcionService.crear_nota_recepcion(
        db_session,
        id_oc=oc_parcial.id_oc,
        items=[{"id_oc_detalle": oc_parcial.detalles[0].id_detalle, "cantidad_recibida": 4}],
        id_usuario=admin.id_usuario,
    )

    db_session.refresh(oc_completa)
    db_session.refresh(oc_parcial)
    assert oc_completa.estado == "COMPLETA"
    assert oc_parcial.estado == "PARCIAL"

    resultado = ReporteService.ordenes_compra_abiertas(db_session, id_usuario=admin.id_usuario)

    numeros = [f["numero_oc"] for f in resultado["filas"]]
    assert oc_parcial.numero_oc in numeros
    assert oc_completa.numero_oc not in numeros
    fila = next(f for f in resultado["filas"] if f["numero_oc"] == oc_parcial.numero_oc)
    assert fila["cantidad_pendiente"] == Decimal("6.0000")


def test_ordenes_compra_abiertas_marca_vencida_si_paso_fecha_estimada(db_session):
    admin = crear_usuario_admin(db_session)
    proveedor = crear_proveedor(db_session)
    producto = crear_producto(db_session, cantidad_unidad=0)

    oc = CompraOCService.crear_oc(
        db_session,
        id_proveedor=proveedor.id_proveedor,
        items=[
            {
                "id_producto": producto.id_producto,
                "cantidad_solicitada": 10,
                "precio_unitario": "10.00",
            }
        ],
        id_usuario=admin.id_usuario,
        fecha_estimada_entrega=date.today() - timedelta(days=5),
    )

    resultado = ReporteService.ordenes_compra_abiertas(db_session, id_usuario=admin.id_usuario)

    fila = next(f for f in resultado["filas"] if f["numero_oc"] == oc.numero_oc)
    assert fila["vencida"] is True
    assert resultado["total_vencidas"] == 1  # el conteo no depende de la pagina que se muestre


# --- cumplimiento_proveedores -----------------------------------------------------------


def test_cumplimiento_proveedores_sin_usuario_autorizado_falla(db_session):
    with pytest.raises(PermisoDenegadoError):
        ReporteService.cumplimiento_proveedores(
            db_session,
            id_usuario=None,
            fecha_desde=date.today(),
            fecha_hasta=date.today(),
        )


def test_cumplimiento_proveedores_rango_invertido_falla(db_session):
    admin = crear_usuario_admin(db_session)
    with pytest.raises(ValueError, match="fecha_desde"):
        ReporteService.cumplimiento_proveedores(
            db_session,
            id_usuario=admin.id_usuario,
            fecha_desde=date.today(),
            fecha_hasta=date.today() - timedelta(days=1),
        )


def test_cumplimiento_proveedores_clasifica_a_tiempo_y_tardia(db_session):
    admin = crear_usuario_admin(db_session)
    proveedor = crear_proveedor(db_session)
    producto_a = crear_producto(db_session, cantidad_unidad=0)
    producto_b = crear_producto(db_session, cantidad_unidad=0)

    # recepcion se registra "ahora" (datetime.now()) -- fecha_estimada_entrega manana = a tiempo
    _oc_recibida(
        db_session,
        admin,
        proveedor,
        producto_a,
        5,
        "10.00",
        date.today() + timedelta(days=1),
    )
    # fecha_estimada_entrega ayer = tardia
    _oc_recibida(
        db_session,
        admin,
        proveedor,
        producto_b,
        5,
        "10.00",
        date.today() - timedelta(days=1),
    )

    resultado = ReporteService.cumplimiento_proveedores(
        db_session,
        id_usuario=admin.id_usuario,
        fecha_desde=date.today() - timedelta(days=1),
        fecha_hasta=date.today() + timedelta(days=1),
    )

    assert len(resultado["filas"]) == 1
    fila = resultado["filas"][0]
    assert fila["proveedor"] == proveedor.nombre_razon_social
    assert fila["cantidad_oc"] == 2
    assert fila["a_tiempo"] == 1
    assert fila["tardias"] == 1
    assert fila["pct_a_tiempo"] == Decimal("50")


# --- devoluciones_proveedor -----------------------------------------------------------


def test_devoluciones_proveedor_sin_usuario_autorizado_falla(db_session):
    with pytest.raises(PermisoDenegadoError):
        ReporteService.devoluciones_proveedor(
            db_session,
            id_usuario=None,
            fecha_desde=date.today(),
            fecha_hasta=date.today(),
        )


def test_devoluciones_proveedor_lista_con_motivo(db_session):
    admin = crear_usuario_admin(db_session)
    proveedor = crear_proveedor(db_session)
    producto = crear_producto(db_session, cantidad_unidad=0)

    oc = CompraOCService.crear_oc(
        db_session,
        id_proveedor=proveedor.id_proveedor,
        items=[
            {
                "id_producto": producto.id_producto,
                "cantidad_solicitada": 10,
                "precio_unitario": "10.00",
            }
        ],
        id_usuario=admin.id_usuario,
    )
    nr = NotaRecepcionService.crear_nota_recepcion(
        db_session,
        id_oc=oc.id_oc,
        items=[
            {
                "id_oc_detalle": oc.detalles[0].id_detalle,
                "cantidad_recibida": 10,
                "cantidad_rechazada": 3,
            },
        ],
        id_usuario=admin.id_usuario,
    )
    devolucion = NotaRecepcionService.crear_nota_devolucion(
        db_session,
        id_nr=nr.id_nr,
        items=[{"id_producto": producto.id_producto, "cantidad_devuelta": 3}],
        motivo="Producto defectuoso",
        id_usuario=admin.id_usuario,
    )

    resultado = ReporteService.devoluciones_proveedor(
        db_session,
        id_usuario=admin.id_usuario,
        fecha_desde=date.today(),
        fecha_hasta=date.today(),
    )

    assert resultado["total_devoluciones"] == 1
    fila = resultado["filas"][0]
    assert fila["numero_nota_devolucion"] == devolucion.numero_nota_devolucion
    assert fila["proveedor"] == proveedor.nombre_razon_social
    assert fila["motivo"] == "Producto defectuoso"
    assert fila["cantidad_total"] == Decimal("3")


# --- notas_credito_proveedor -----------------------------------------------------------


def test_notas_credito_proveedor_sin_usuario_autorizado_falla(db_session):
    with pytest.raises(PermisoDenegadoError):
        ReporteService.notas_credito_proveedor(
            db_session,
            id_usuario=None,
            fecha_desde=date.today(),
            fecha_hasta=date.today(),
        )


def test_notas_credito_proveedor_lista_generada_al_anular_con_pago(db_session):
    admin = crear_usuario_admin(db_session)
    producto = crear_producto(db_session, cantidad_unidad=10)
    proveedor = crear_proveedor(db_session, limite_credito=Decimal("1000.00"))
    caja = crear_caja(db_session)
    CajaService.abrir_caja(
        db_session,
        caja.id_caja,
        id_usuario=admin.id_usuario,
        saldo_apertura=Decimal("0.00"),
    )

    compra = CompraService.registrar_compra(
        db_session,
        id_proveedor=proveedor.id_proveedor,
        id_usuario=admin.id_usuario,
        condicion_pago="credito",
        items=[
            {
                "id_producto": producto.id_producto,
                "cantidad": 4,
                "costo_unitario": "10.00",
            }
        ],
    )
    cxp = db_session.query(CuentaPorPagar).filter_by(id_compra=compra.id_compra).one()
    PagoService.registrar_pago_proveedor(
        db_session,
        id_cuenta_por_pagar=cxp.id_cuenta,
        monto=Decimal("10.00"),
        metodo_pago="efectivo",
        id_caja=caja.id_caja,
        id_usuario=admin.id_usuario,
    )
    CompraService.anular_compra(
        db_session,
        compra.id_compra,
        id_usuario=admin.id_usuario,
        motivo="Error de carga",
    )

    resultado = ReporteService.notas_credito_proveedor(
        db_session,
        id_usuario=admin.id_usuario,
        fecha_desde=_hoy_en_la_base(db_session),
        fecha_hasta=_hoy_en_la_base(db_session),
    )

    assert len(resultado["filas"]) == 1
    fila = resultado["filas"][0]
    assert fila["proveedor"] == proveedor.nombre_razon_social
    assert fila["numero_compra_origen"] == compra.numero_compra
    assert fila["monto"] == Decimal("10.00")
    assert resultado["total_general"] == Decimal("10.00")


# --- arqueo_caja --------------------------------------------------------------------


def test_arqueo_caja_sin_usuario_autorizado_falla(db_session):
    caja = crear_caja(db_session)
    with pytest.raises(PermisoDenegadoError):
        ReporteService.arqueo_caja(db_session, id_usuario=None, id_caja=caja.id_caja)


def test_arqueo_caja_inexistente(db_session):
    admin = crear_usuario_admin(db_session)
    with pytest.raises(ValueError, match="Caja no encontrada"):
        ReporteService.arqueo_caja(db_session, id_usuario=admin.id_usuario, id_caja=999999)


def test_arqueo_caja_nunca_abierta_falla(db_session):
    admin = crear_usuario_admin(db_session)
    caja = crear_caja(db_session)
    with pytest.raises(ValueError, match="nunca se ha abierto"):
        ReporteService.arqueo_caja(db_session, id_usuario=admin.id_usuario, id_caja=caja.id_caja)


def test_arqueo_caja_calcula_saldo_esperado_y_diferencia(db_session):
    admin = crear_usuario_admin(db_session)
    caja = crear_caja(db_session)
    CajaService.abrir_caja(
        db_session,
        caja.id_caja,
        id_usuario=admin.id_usuario,
        saldo_apertura=Decimal("100.00"),
    )
    CajaService.registrar_movimiento_manual(
        db_session,
        caja.id_caja,
        "entrada",
        Decimal("50.00"),
        "Venta contado",
        admin.id_usuario,
    )
    CajaService.registrar_movimiento_manual(
        db_session,
        caja.id_caja,
        "salida",
        Decimal("20.00"),
        "Compra insumos",
        admin.id_usuario,
    )
    CajaService.cerrar_caja(db_session, caja.id_caja, id_usuario_cierre=admin.id_usuario)
    # saldo_cierre lo deja el usuario/proceso de cierre real; se fuerza aca para probar
    # el calculo de diferencia contra un valor que no coincide con lo esperado (130.00).
    caja_db = db_session.get(Caja, caja.id_caja)
    caja_db.saldo_cierre = Decimal("125.00")
    db_session.commit()

    resultado = ReporteService.arqueo_caja(db_session, id_usuario=admin.id_usuario, id_caja=caja.id_caja)

    assert resultado["total_entradas"] == Decimal("50.00")
    assert resultado["total_salidas"] == Decimal("20.00")
    assert resultado["saldo_esperado"] == Decimal("130.00")
    assert resultado["diferencia"] == Decimal("-5.00")
    assert len(resultado["movimientos"]) == 2


def test_arqueo_caja_incluye_movimientos_generados_por_pagos(db_session):
    """Un cobro con id_caja no crea CajaMovimiento explicito en pagos.py -- lo hace el
    trigger trg_pagos_cobros_io (INSTEAD OF INSERT). El arqueo debe verlo igual."""
    admin = crear_usuario_admin(db_session)
    cliente = crear_cliente(db_session, limite_credito=Decimal("10000.00"))
    caja = crear_caja(db_session)
    CajaService.abrir_caja(
        db_session,
        caja.id_caja,
        id_usuario=admin.id_usuario,
        saldo_apertura=Decimal("0.00"),
    )

    factura = _factura_a_credito(db_session, admin, cliente, "60.00", date.today())
    cxc = db_session.query(CuentaPorCobrar).filter_by(id_factura=factura.id_factura).one()

    PagoService.registrar_pago_cobro(
        db_session,
        id_cuenta_por_cobrar=cxc.id_cuenta_por_cobrar,
        monto="60.00",
        metodo_pago="efectivo",
        id_caja=caja.id_caja,
        id_usuario=admin.id_usuario,
    )

    resultado = ReporteService.arqueo_caja(db_session, id_usuario=admin.id_usuario, id_caja=caja.id_caja)

    assert resultado["total_entradas"] == Decimal("60.00")
    assert resultado["saldo_esperado"] == Decimal("60.00")


# --- kardex_producto ---------------------------------------------------------------


def test_kardex_sin_usuario_autorizado_falla(db_session):
    producto = crear_producto(db_session)
    with pytest.raises(PermisoDenegadoError):
        ReporteService.kardex_producto(
            db_session,
            id_usuario=None,
            id_producto=producto.id_producto,
            fecha_desde=date.today(),
            fecha_hasta=date.today(),
        )


def test_kardex_producto_no_encontrado_falla(db_session):
    admin = crear_usuario_admin(db_session)
    with pytest.raises(ValueError, match="Producto no encontrado"):
        ReporteService.kardex_producto(
            db_session,
            id_usuario=admin.id_usuario,
            id_producto=999999,
            fecha_desde=date.today(),
            fecha_hasta=date.today(),
        )


def test_kardex_fecha_desde_posterior_a_hasta_falla(db_session):
    admin = crear_usuario_admin(db_session)
    producto = crear_producto(db_session)
    with pytest.raises(ValueError, match="fecha_desde"):
        ReporteService.kardex_producto(
            db_session,
            id_usuario=admin.id_usuario,
            id_producto=producto.id_producto,
            fecha_desde=date.today(),
            fecha_hasta=date.today() - timedelta(days=1),
        )


def test_kardex_sin_movimientos(db_session):
    admin = crear_usuario_admin(db_session)
    producto = crear_producto(db_session, cantidad_unidad=0)
    resultado = ReporteService.kardex_producto(
        db_session,
        id_usuario=admin.id_usuario,
        id_producto=producto.id_producto,
        fecha_desde=date.today(),
        fecha_hasta=date.today(),
    )
    assert resultado["filas"] == []
    assert resultado["saldo_inicial"] == Decimal("0.00")
    assert resultado["saldo_final"] == Decimal("0.00")


def test_kardex_combina_las_4_fuentes_con_saldo_corrido(db_session):
    admin = crear_usuario_admin(db_session)
    proveedor = crear_proveedor(db_session)
    cliente = crear_cliente(db_session, limite_credito=Decimal("10000.00"))
    vendedor = crear_vendedor(db_session)
    caja = crear_caja(db_session)
    CajaService.abrir_caja(
        db_session,
        caja.id_caja,
        id_usuario=admin.id_usuario,
        saldo_apertura=Decimal("1000.00"),
    )
    producto = crear_producto(db_session, cantidad_unidad=0)
    crear_precio_producto(db_session, producto, "8.00")
    hoy = date.today()

    # Entrada 1: compra directa (10 unidades)
    _compra_contado(db_session, admin, proveedor, producto, 10, "5.00", caja)

    # Entrada 2: recepcion de OC (5 unidades, de las cuales 2 se rechazan y luego se
    # devuelven -- salida via nota_devolucion)
    oc = CompraOCService.crear_oc(
        db_session,
        id_proveedor=proveedor.id_proveedor,
        items=[
            {
                "id_producto": producto.id_producto,
                "cantidad_solicitada": 5,
                "precio_unitario": "5.00",
            }
        ],
        id_usuario=admin.id_usuario,
    )
    nr = NotaRecepcionService.crear_nota_recepcion(
        db_session,
        id_oc=oc.id_oc,
        items=[
            {
                "id_oc_detalle": oc.detalles[0].id_detalle,
                "cantidad_recibida": 5,
                "cantidad_rechazada": 2,
            }
        ],
        id_usuario=admin.id_usuario,
    )
    NotaRecepcionService.crear_nota_devolucion(
        db_session,
        id_nr=nr.id_nr,
        items=[{"id_producto": producto.id_producto, "cantidad_devuelta": 2}],
        motivo="Producto defectuoso",
        id_usuario=admin.id_usuario,
    )

    # Salida: venta de contado (3 unidades)
    _factura_contado(db_session, admin, cliente, vendedor, producto, 3, "8.00")

    resultado = ReporteService.kardex_producto(
        db_session,
        id_usuario=admin.id_usuario,
        id_producto=producto.id_producto,
        fecha_desde=hoy,
        fecha_hasta=hoy,
    )

    assert resultado["saldo_inicial"] == Decimal("0.00")
    # La devolucion a proveedor ya no es un movimiento de stock: lo rechazado nunca entro.
    assert len(resultado["filas"]) == 3
    tipos = [f["tipo"] for f in resultado["filas"]]
    assert set(tipos) == {"Compra", "Recepción OC", "Venta"}
    recepcion = next(f for f in resultado["filas"] if f["tipo"] == "Recepción OC")
    assert recepcion["entrada"] == Decimal("3")  # 5 recibidas - 2 rechazadas
    # 10 (compra) + 3 (recepcion aceptada) - 3 (venta) = 10, y el saldo corrido de la
    # ultima fila (ya ordenadas por fecha) debe coincidir con el saldo final.
    assert resultado["saldo_final"] == Decimal("10")
    assert resultado["filas"][-1]["saldo"] == Decimal("10")


def test_kardex_saldo_inicial_incluye_movimientos_previos_al_rango(db_session):
    admin = crear_usuario_admin(db_session)
    proveedor = crear_proveedor(db_session)
    caja = crear_caja(db_session)
    CajaService.abrir_caja(
        db_session,
        caja.id_caja,
        id_usuario=admin.id_usuario,
        saldo_apertura=Decimal("1000.00"),
    )
    producto = crear_producto(db_session, cantidad_unidad=0)
    hoy = date.today()

    compra = _compra_contado(db_session, admin, proveedor, producto, 10, "5.00", caja)
    # Simula que la compra ocurrio hace 5 dias (fecha_emision es GETDATE() en el trigger,
    # no hay forma de pasarla al crear -- mismo patron que el test de arqueo que fuerza
    # saldo_cierre despues de crear la caja).
    compra_db = db_session.query(Compra).filter_by(id_compra=compra.id_compra).one()
    compra_db.fecha_emision = datetime.combine(hoy - timedelta(days=5), time.min)
    db_session.commit()

    resultado = ReporteService.kardex_producto(
        db_session,
        id_usuario=admin.id_usuario,
        id_producto=producto.id_producto,
        fecha_desde=hoy,
        fecha_hasta=hoy,
    )

    assert resultado["filas"] == []
    assert resultado["saldo_inicial"] == Decimal("10")
    assert resultado["saldo_final"] == Decimal("10")


# --- valorizacion_inventario ---------------------------------------------------------


def test_valorizacion_sin_usuario_autorizado_falla(db_session):
    with pytest.raises(PermisoDenegadoError):
        ReporteService.valorizacion_inventario(db_session, id_usuario=None)


def test_valorizacion_sin_productos(db_session):
    admin = crear_usuario_admin(db_session)
    resultado = ReporteService.valorizacion_inventario(db_session, id_usuario=admin.id_usuario)
    assert resultado["filas"] == []
    assert resultado["total_general"] == Decimal("0.00")


def test_valorizacion_calcula_valor_total_y_agrupa_por_categoria(db_session):
    admin = crear_usuario_admin(db_session)
    cat_a = crear_categoria(db_session, nombre="Categoría A")
    cat_b = crear_categoria(db_session, nombre="Categoría B")
    crear_producto(db_session, categoria=cat_a, cantidad_unidad=10, costo_producto=Decimal("5.00"))
    crear_producto(db_session, categoria=cat_a, cantidad_unidad=4, costo_producto=Decimal("2.50"))
    crear_producto(db_session, categoria=cat_b, cantidad_unidad=2, costo_producto=Decimal("100.00"))

    resultado = ReporteService.valorizacion_inventario(db_session, id_usuario=admin.id_usuario)

    assert len(resultado["filas"]) == 3
    assert resultado["totales_por_categoria"]["Categoría A"] == Decimal("60.00")
    assert resultado["totales_por_categoria"]["Categoría B"] == Decimal("200.00")
    assert resultado["total_general"] == Decimal("260.00")


def test_valorizacion_filtra_por_categoria(db_session):
    admin = crear_usuario_admin(db_session)
    cat_a = crear_categoria(db_session)
    cat_b = crear_categoria(db_session)
    crear_producto(db_session, categoria=cat_a, cantidad_unidad=10, costo_producto=Decimal("5.00"))
    crear_producto(db_session, categoria=cat_b, cantidad_unidad=2, costo_producto=Decimal("100.00"))

    resultado = ReporteService.valorizacion_inventario(
        db_session, id_usuario=admin.id_usuario, id_categoria=cat_a.id_categoria
    )

    assert len(resultado["filas"]) == 1
    assert resultado["total_general"] == Decimal("50.00")


def test_valorizacion_excluye_productos_inactivos(db_session):
    admin = crear_usuario_admin(db_session)
    crear_producto(
        db_session,
        cantidad_unidad=10,
        costo_producto=Decimal("5.00"),
        estado_producto="INACTIVO",
    )

    resultado = ReporteService.valorizacion_inventario(db_session, id_usuario=admin.id_usuario)

    assert resultado["filas"] == []


# --- productos_bajo_minimo ------------------------------------------------------------


def test_bajo_minimo_sin_usuario_autorizado_falla(db_session):
    with pytest.raises(PermisoDenegadoError):
        ReporteService.productos_bajo_minimo(db_session, id_usuario=None)


def test_bajo_minimo_sin_alertas(db_session):
    admin = crear_usuario_admin(db_session)
    crear_producto(db_session, cantidad_unidad=50, cantidad_minima=Decimal("10.00"))
    resultado = ReporteService.productos_bajo_minimo(db_session, id_usuario=admin.id_usuario)
    assert resultado["filas"] == []


def test_bajo_minimo_ignora_producto_sin_minimo_configurado(db_session):
    admin = crear_usuario_admin(db_session)
    crear_producto(db_session, cantidad_unidad=0, cantidad_minima=Decimal("0.00"))
    resultado = ReporteService.productos_bajo_minimo(db_session, id_usuario=admin.id_usuario)
    assert resultado["filas"] == []


def test_bajo_minimo_detecta_deficit_y_ordena_desc(db_session):
    admin = crear_usuario_admin(db_session)
    crear_producto(
        db_session,
        cod_producto="LEVE",
        cantidad_unidad=8,
        cantidad_minima=Decimal("10.00"),
    )  # deficit 2
    crear_producto(
        db_session,
        cod_producto="CRITICO",
        cantidad_unidad=1,
        cantidad_minima=Decimal("20.00"),
    )  # deficit 19

    resultado = ReporteService.productos_bajo_minimo(db_session, id_usuario=admin.id_usuario)

    assert resultado["total_productos"] == 2
    assert [f["cod_producto"] for f in resultado["filas"]] == ["CRITICO", "LEVE"]
    assert resultado["filas"][0]["deficit"] == Decimal("19.00")


def test_bajo_minimo_minimo_global_en_cajas_para_todos_los_productos(db_session):
    """minimo_cajas reemplaza el cantidad_minima de cada producto: el umbral es
    N*cantidad_caja (unidades por caja) y, sin caja configurada, N unidades."""
    admin = crear_usuario_admin(db_session)
    crear_producto(
        db_session,
        cod_producto="CAJA12",
        cantidad_unidad=Decimal("10.00"),
        cantidad_caja=Decimal("12.00"),
        cantidad_minima=Decimal("50.00"),
    )  # su propio minimo (50) ya no manda: 1 caja = 12 und, stock 10 -> alerta
    crear_producto(
        db_session,
        cod_producto="AGOTADO",
        cantidad_unidad=Decimal("0.00"),
        cantidad_caja=Decimal("0.00"),
        cantidad_minima=Decimal("0.00"),
    )  # sin caja: 1 bulto = 1 unidad, stock 0 -> agotado
    crear_producto(
        db_session,
        cod_producto="HOLGADO",
        cantidad_unidad=Decimal("20.00"),
        cantidad_caja=Decimal("12.00"),
        cantidad_minima=Decimal("0.00"),
    )  # 20 >= 12 -> no alerta

    resultado = ReporteService.productos_bajo_minimo(db_session, id_usuario=admin.id_usuario, minimo_cajas=Decimal("1"))

    assert [f["cod_producto"] for f in resultado["filas"]] == ["CAJA12", "AGOTADO"]
    por_codigo = {f["cod_producto"]: f for f in resultado["filas"]}
    assert por_codigo["CAJA12"]["cantidad_minima"] == Decimal("12.00")
    assert por_codigo["CAJA12"]["deficit"] == Decimal("2.00")
    assert por_codigo["CAJA12"]["estado"] == "Por agotarse"
    assert por_codigo["AGOTADO"]["estado"] == "Agotado"


# --- productos_sin_movimiento ----------------------------------------------------------


def test_sin_movimiento_sin_usuario_autorizado_falla(db_session):
    with pytest.raises(PermisoDenegadoError):
        ReporteService.productos_sin_movimiento(
            db_session,
            id_usuario=None,
            fecha_desde=date.today(),
            fecha_hasta=date.today(),
        )


def test_sin_movimiento_fecha_invalida_falla(db_session):
    admin = crear_usuario_admin(db_session)
    with pytest.raises(ValueError, match="fecha_desde"):
        ReporteService.productos_sin_movimiento(
            db_session,
            id_usuario=admin.id_usuario,
            fecha_desde=date.today(),
            fecha_hasta=date.today() - timedelta(days=1),
        )


def test_sin_movimiento_excluye_productos_con_venta_o_compra_en_rango(db_session):
    admin = crear_usuario_admin(db_session)
    proveedor = crear_proveedor(db_session)
    cliente = crear_cliente(db_session, limite_credito=Decimal("10000.00"))
    vendedor = crear_vendedor(db_session)
    caja = crear_caja(db_session)
    CajaService.abrir_caja(
        db_session,
        caja.id_caja,
        id_usuario=admin.id_usuario,
        saldo_apertura=Decimal("1000.00"),
    )
    hoy = date.today()

    con_venta = crear_producto(db_session, cod_producto="CON-VENTA", cantidad_unidad=100)
    crear_precio_producto(db_session, con_venta, "8.00")
    con_compra = crear_producto(db_session, cod_producto="CON-COMPRA", cantidad_unidad=100)
    sin_movimiento = crear_producto(db_session, cod_producto="SIN-MOV", cantidad_unidad=100)

    _factura_contado(db_session, admin, cliente, vendedor, con_venta, 1, "8.00")
    _compra_contado(db_session, admin, proveedor, con_compra, 1, "5.00", caja)

    resultado = ReporteService.productos_sin_movimiento(
        db_session, id_usuario=admin.id_usuario, fecha_desde=hoy, fecha_hasta=hoy
    )

    codigos = {f["cod_producto"] for f in resultado["filas"]}
    assert sin_movimiento.cod_producto in codigos
    assert con_venta.cod_producto not in codigos
    assert con_compra.cod_producto not in codigos


def test_sin_movimiento_incluye_fecha_ultimo_movimiento_fuera_de_rango(db_session):
    admin = crear_usuario_admin(db_session)
    cliente = crear_cliente(db_session, limite_credito=Decimal("10000.00"))
    vendedor = crear_vendedor(db_session)
    producto = crear_producto(db_session, cantidad_unidad=100)
    crear_precio_producto(db_session, producto, "8.00")
    hoy = date.today()

    factura = _factura_contado(db_session, admin, cliente, vendedor, producto, 1, "8.00")
    factura_db = db_session.get(type(factura), factura.id_factura)
    factura_db.fecha_emision = datetime.combine(hoy - timedelta(days=30), time.min)
    db_session.commit()

    resultado = ReporteService.productos_sin_movimiento(
        db_session,
        id_usuario=admin.id_usuario,
        fecha_desde=hoy - timedelta(days=5),
        fecha_hasta=hoy,
    )

    fila = next(f for f in resultado["filas"] if f["cod_producto"] == producto.cod_producto)
    assert fila["fecha_ultimo_movimiento"] is not None
    assert fila["fecha_ultimo_movimiento"].date() == hoy - timedelta(days=30)


# --- historico_precios -----------------------------------------------------------------


def test_historico_precios_sin_usuario_autorizado_falla(db_session):
    producto = crear_producto(db_session)
    with pytest.raises(PermisoDenegadoError):
        ReporteService.historico_precios(db_session, id_usuario=None, id_producto=producto.id_producto)


def test_historico_precios_producto_no_encontrado_falla(db_session):
    admin = crear_usuario_admin(db_session)
    with pytest.raises(ValueError, match="Producto no encontrado"):
        ReporteService.historico_precios(db_session, id_usuario=admin.id_usuario, id_producto=999999)


def test_historico_precios_sin_cambios(db_session):
    admin = crear_usuario_admin(db_session)
    producto = crear_producto(db_session)
    resultado = ReporteService.historico_precios(
        db_session, id_usuario=admin.id_usuario, id_producto=producto.id_producto
    )
    assert resultado["filas"] == []


def test_historico_precios_registra_cada_cambio_en_orden(db_session):
    admin = crear_usuario_admin(db_session)
    producto = crear_producto(db_session, costo_producto=Decimal("10.00"))

    PrecioService.establecer_precio(db_session, producto.id_producto, "15.00", id_usuario=admin.id_usuario)
    PrecioService.establecer_precio(db_session, producto.id_producto, "18.00", id_usuario=admin.id_usuario)

    resultado = ReporteService.historico_precios(
        db_session, id_usuario=admin.id_usuario, id_producto=producto.id_producto
    )

    assert len(resultado["filas"]) == 2
    assert resultado["filas"][0]["precio_venta"] == Decimal("15.00")
    assert resultado["filas"][1]["precio_venta"] == Decimal("18.00")
    assert resultado["filas"][1]["usuario"] == admin.nombre_usuario


def test_historico_precios_no_mezcla_productos(db_session):
    admin = crear_usuario_admin(db_session)
    producto_a = crear_producto(db_session, costo_producto=Decimal("10.00"))
    producto_b = crear_producto(db_session, costo_producto=Decimal("10.00"))

    PrecioService.establecer_precio(db_session, producto_a.id_producto, "15.00", id_usuario=admin.id_usuario)
    PrecioService.establecer_precio(db_session, producto_b.id_producto, "99.00", id_usuario=admin.id_usuario)

    resultado = ReporteService.historico_precios(
        db_session, id_usuario=admin.id_usuario, id_producto=producto_a.id_producto
    )

    assert len(resultado["filas"]) == 1
    assert resultado["filas"][0]["precio_venta"] == Decimal("15.00")


# --- estado_cuenta_cliente -----------------------------------------------------------


def test_estado_cuenta_cliente_sin_usuario_autorizado_falla(db_session):
    cliente = crear_cliente(db_session)
    with pytest.raises(PermisoDenegadoError):
        ReporteService.estado_cuenta_cliente(db_session, id_usuario=None, id_cliente=cliente.id_cliente)


def test_estado_cuenta_cliente_cliente_no_encontrado_falla(db_session):
    admin = crear_usuario_admin(db_session)
    with pytest.raises(ValueError, match="Cliente no encontrado"):
        ReporteService.estado_cuenta_cliente(db_session, id_usuario=admin.id_usuario, id_cliente=999999)


def test_estado_cuenta_cliente_fecha_invalida_falla(db_session):
    admin = crear_usuario_admin(db_session)
    cliente = crear_cliente(db_session)
    with pytest.raises(ValueError, match="fecha_desde"):
        ReporteService.estado_cuenta_cliente(
            db_session,
            id_usuario=admin.id_usuario,
            id_cliente=cliente.id_cliente,
            fecha_desde=date.today(),
            fecha_hasta=date.today() - timedelta(days=1),
        )


def test_estado_cuenta_cliente_sin_movimientos(db_session):
    admin = crear_usuario_admin(db_session)
    cliente = crear_cliente(db_session)
    resultado = ReporteService.estado_cuenta_cliente(
        db_session, id_usuario=admin.id_usuario, id_cliente=cliente.id_cliente
    )
    assert resultado["filas"] == []
    assert resultado["saldo_inicial"] == Decimal("0.00")
    assert resultado["saldo_final"] == Decimal("0.00")


def test_estado_cuenta_cliente_combina_cargo_y_abono_con_saldo_corrido(db_session):
    admin = crear_usuario_admin(db_session)
    cliente = crear_cliente(db_session, limite_credito=Decimal("10000.00"))
    caja = crear_caja(db_session)
    CajaService.abrir_caja(db_session, caja.id_caja, id_usuario=admin.id_usuario, saldo_apertura=0)

    factura = _factura_a_credito(db_session, admin, cliente, "80.00", date.today() + timedelta(days=10))
    cxc = db_session.query(CuentaPorCobrar).filter_by(id_factura=factura.id_factura).one()
    PagoService.registrar_pago_cobro(
        db_session,
        id_cuenta_por_cobrar=cxc.id_cuenta_por_cobrar,
        monto="30.00",
        metodo_pago="efectivo",
        id_caja=caja.id_caja,
        id_usuario=admin.id_usuario,
    )

    resultado = ReporteService.estado_cuenta_cliente(
        db_session, id_usuario=admin.id_usuario, id_cliente=cliente.id_cliente
    )

    assert len(resultado["filas"]) == 2
    assert resultado["filas"][0]["tipo"] == "Factura"
    assert resultado["filas"][0]["cargo"] == Decimal("80.00")
    assert resultado["filas"][1]["tipo"] == "Pago"
    assert resultado["filas"][1]["abono"] == Decimal("-30.00")
    assert resultado["saldo_final"] == Decimal("50.00")


def test_estado_cuenta_cliente_no_mezcla_clientes(db_session):
    admin = crear_usuario_admin(db_session)
    cliente_a = crear_cliente(db_session, limite_credito=Decimal("10000.00"))
    cliente_b = crear_cliente(db_session, limite_credito=Decimal("10000.00"))
    _factura_a_credito(db_session, admin, cliente_a, "40.00", date.today() + timedelta(days=10))
    _factura_a_credito(db_session, admin, cliente_b, "99.00", date.today() + timedelta(days=10))

    resultado = ReporteService.estado_cuenta_cliente(
        db_session, id_usuario=admin.id_usuario, id_cliente=cliente_a.id_cliente
    )

    assert len(resultado["filas"]) == 1
    assert resultado["filas"][0]["cargo"] == Decimal("40.00")


def test_estado_cuenta_cliente_abono_general_sale_como_un_solo_pago(db_session):
    """El abono general guarda un pago por factura (asignacion FIFO), pero en el
    estado de cuenta debe verse como UN solo abono con el monto total."""
    admin = crear_usuario_admin(db_session)
    cliente = crear_cliente(db_session, limite_credito=Decimal("10000.00"))
    caja = crear_caja(db_session)
    CajaService.abrir_caja(db_session, caja.id_caja, id_usuario=admin.id_usuario, saldo_apertura=0)

    _factura_a_credito(db_session, admin, cliente, "60.00", date.today() + timedelta(days=10))
    _factura_a_credito(db_session, admin, cliente, "40.00", date.today() + timedelta(days=10))

    PagoService.aplicar_abono_general_cliente(
        db_session,
        id_cliente=cliente.id_cliente,
        monto_abono=Decimal("100.00"),
        tasa_cambio=Decimal("900.00"),
        metodo_pago="efectivo",
        id_caja=caja.id_caja,
        id_usuario=admin.id_usuario,
    )

    resultado = ReporteService.estado_cuenta_cliente(
        db_session, id_usuario=admin.id_usuario, id_cliente=cliente.id_cliente
    )

    pagos = [f for f in resultado["filas"] if f["tipo"] == "Pago"]
    assert len(pagos) == 1
    assert pagos[0]["abono"] == Decimal("-100.00")
    assert pagos[0]["referencia"] == "Abono general"
    assert pagos[0]["descripcion"] == "Efectivo"
    assert resultado["saldo_final"] == Decimal("0.00")


def test_estado_cuenta_cliente_sobreabono_muestra_el_pago_exacto_y_saldo_a_favor(db_session):
    """El cliente pago $120 sobre una deuda de $100: la fila del abono muestra lo
    exacto entregado ($120, no solo lo aplicado) y el saldo corrido queda en -$20,
    que es el saldo a favor. La nota de credito del excedente no sale como fila
    aparte (su dinero ya esta dentro del pago)."""
    admin = crear_usuario_admin(db_session)
    cliente = crear_cliente(db_session, limite_credito=Decimal("10000.00"))
    caja = crear_caja(db_session)
    CajaService.abrir_caja(db_session, caja.id_caja, id_usuario=admin.id_usuario, saldo_apertura=0)

    _factura_a_credito(db_session, admin, cliente, "60.00", date.today() + timedelta(days=10))
    _factura_a_credito(db_session, admin, cliente, "40.00", date.today() + timedelta(days=10))

    PagoService.aplicar_abono_general_cliente(
        db_session,
        id_cliente=cliente.id_cliente,
        monto_abono=Decimal("120.00"),
        tasa_cambio=Decimal("900.00"),
        metodo_pago="efectivo",
        id_caja=caja.id_caja,
        id_usuario=admin.id_usuario,
    )

    resultado = ReporteService.estado_cuenta_cliente(
        db_session, id_usuario=admin.id_usuario, id_cliente=cliente.id_cliente
    )

    pagos = [f for f in resultado["filas"] if f["tipo"] == "Pago"]
    assert len(pagos) == 1
    assert pagos[0]["abono"] == Decimal("-120.00")
    assert resultado["saldo_final"] == Decimal("-20.00")
    assert resultado["saldo_a_favor"] == Decimal("20.00")
    # La NC del excedente no aparece: su monto ya esta dentro del pago exacto.
    assert [f["tipo"] for f in resultado["filas"]] == ["Factura", "Factura", "Pago"]


def test_estado_cuenta_cliente_devolucion_de_saldo_a_favor_sale_como_cargo(db_session):
    """Devolver parte del saldo a favor al cliente es una salida real de dinero:
    la relacion la muestra como un cargo 'Devolución' y la nota sigue mostrando el
    credito otorgado completo (saldo disponible + lo devuelto), no solo lo que
    queda a favor -- si no, la devolucion contaria dos veces."""
    admin = crear_usuario_admin(db_session)
    cliente = crear_cliente(db_session, limite_credito=Decimal("10000.00"))
    caja = crear_caja(db_session)
    CajaService.abrir_caja(db_session, caja.id_caja, id_usuario=admin.id_usuario, saldo_apertura=Decimal("500.00"))
    factura = _factura_a_credito(db_session, admin, cliente, "100.00", date.today() + timedelta(days=10))

    nota = NotaCreditoService.crear_nota_credito_cliente(
        db_session,
        id_cliente=cliente.id_cliente,
        id_factura_origen=factura.id_factura,
        monto=Decimal("30.00"),
        motivo="Ajuste comercial",
        id_usuario=admin.id_usuario,
    )
    NotaCreditoService.devolver_nota_credito_cliente(
        db_session,
        id_nota_credito=nota.id_nota_credito,
        monto=Decimal("10.00"),
        metodo_devolucion="efectivo",
        id_caja=caja.id_caja,
        id_autorizador=admin.id_usuario,
        id_usuario=admin.id_usuario,
    )

    resultado = ReporteService.estado_cuenta_cliente(
        db_session, id_usuario=admin.id_usuario, id_cliente=cliente.id_cliente
    )

    devoluciones = [f for f in resultado["filas"] if f["tipo"] == "Devolución"]
    assert len(devoluciones) == 1
    assert devoluciones[0]["cargo"] == Decimal("10.00")
    assert devoluciones[0]["abono"] == Decimal("0.00")
    assert devoluciones[0]["referencia"] == nota.numero_nota_credito
    notas = [f for f in resultado["filas"] if f["tipo"] == "Nota de crédito"]
    assert len(notas) == 1
    assert notas[0]["abono"] == Decimal("-30.00")
    # Factura 100 - credito 30 + devolucion 10 = 80; el favor vigente es 20.
    assert resultado["saldo_final"] == Decimal("80.00")
    assert resultado["saldo_a_favor"] == Decimal("20.00")


@pytest.mark.parametrize(
    "servicio_abono",
    [PagoService.aplicar_abono_general_cliente, PagoBCVService.aplicar_abono_general_cliente_bcv],
    ids=["general", "bcv"],
)
def test_estado_cuenta_cliente_anticipo_sin_deuda_aplicado_despues_no_deja_deuda(db_session, servicio_abono):
    """Un anticipo de un cliente sin deuda no genera lineas de pago: su dinero solo existe en la nota de credito.
    Al aplicarla a una factura posterior, la aplicacion TIENE que contar como abono; si cuenta cero, el estado de
    cuenta le cobra al cliente una factura que ya pago."""
    admin = crear_usuario_admin(db_session)
    cliente = crear_cliente(db_session, limite_credito=Decimal("10000.00"))
    caja = crear_caja(db_session)
    CajaService.abrir_caja(db_session, caja.id_caja, id_usuario=admin.id_usuario, saldo_apertura=0)
    # El anticipo solo paga facturas de su cartera: tras un abono BCV las facturas tambien son BCV.
    es_bcv = servicio_abono == PagoBCVService.aplicar_abono_general_cliente_bcv
    porcentaje = Decimal("10") if es_bcv else None

    servicio_abono(
        db_session,
        id_cliente=cliente.id_cliente,
        monto_abono=Decimal("100.00"),
        tasa_cambio=Decimal("900.00"),
        metodo_pago="efectivo",
        id_caja=caja.id_caja,
        id_usuario=admin.id_usuario,
    )
    vence = date.today() + timedelta(days=10)
    _factura_a_credito(db_session, admin, cliente, "60.00", vence, porcentaje)  # consume 60 del anticipo al emitirse

    parcial = ReporteService.estado_cuenta_cliente(db_session, admin.id_usuario, cliente.id_cliente)
    assert parcial["saldo_final"] == Decimal("-40.00")
    assert parcial["saldo_a_favor"] == Decimal("40.00")

    _factura_a_credito(db_session, admin, cliente, "40.00", vence, porcentaje)

    completo = ReporteService.estado_cuenta_cliente(db_session, admin.id_usuario, cliente.id_cliente)
    assert completo["saldo_final"] == Decimal("0.00")
    assert completo["saldo_a_favor"] == Decimal("0.00")
    assert sum(f["abono"] for f in completo["filas"]) == Decimal("-100.00")


def test_estado_cuenta_cliente_aplicar_el_excedente_de_un_sobreabono_no_lo_cuenta_dos_veces(db_session):
    """Cuando el abono SI tiene lineas de pago, el excedente ya esta en la fila del pago: aplicarlo no suma otro."""
    admin = crear_usuario_admin(db_session)
    cliente = crear_cliente(db_session, limite_credito=Decimal("10000.00"))
    caja = crear_caja(db_session)
    CajaService.abrir_caja(db_session, caja.id_caja, id_usuario=admin.id_usuario, saldo_apertura=0)
    _factura_a_credito(db_session, admin, cliente, "100.00", date.today() + timedelta(days=10))
    PagoService.aplicar_abono_general_cliente(
        db_session,
        id_cliente=cliente.id_cliente,
        monto_abono=Decimal("120.00"),
        tasa_cambio=Decimal("900.00"),
        metodo_pago="efectivo",
        id_caja=caja.id_caja,
        id_usuario=admin.id_usuario,
    )
    _factura_a_credito(db_session, admin, cliente, "20.00", date.today() + timedelta(days=10))  # usa el excedente

    resultado = ReporteService.estado_cuenta_cliente(db_session, admin.id_usuario, cliente.id_cliente)

    assert resultado["saldo_final"] == Decimal("0.00")
    assert sum(f["abono"] for f in resultado["filas"]) == Decimal("-120.00")


def test_estado_cuenta_cliente_descripcion_de_transferencia(db_session):
    """Una transferencia muestra 'Bs. <monto_bs> - <tasa> - <banco>' en Descripcion."""
    admin = crear_usuario_admin(db_session)
    cliente = crear_cliente(db_session, limite_credito=Decimal("10000.00"))
    banco = crear_banco(db_session, nombre_banco="Banesco")
    cuenta = crear_cuenta_bancaria(db_session, banco=banco)
    _factura_a_credito(db_session, admin, cliente, "100.00", date.today() + timedelta(days=10))

    PagoService.aplicar_abono_general_cliente(
        db_session,
        id_cliente=cliente.id_cliente,
        monto_abono=Decimal("50.00"),
        tasa_cambio=Decimal("900.00"),
        metodo_pago="transferencia",
        id_cuenta_bancaria=cuenta.id_cuenta,
        id_usuario=admin.id_usuario,
    )

    resultado = ReporteService.estado_cuenta_cliente(
        db_session, id_usuario=admin.id_usuario, id_cliente=cliente.id_cliente
    )

    pagos = [f for f in resultado["filas"] if f["tipo"] == "Pago"]
    assert len(pagos) == 1
    # $50.00 * 900 = 45.000,00 Bs
    assert pagos[0]["descripcion"] == "Bs. 45,000.00 - 900.00 - Banesco"


def test_estado_cuenta_cliente_abono_a_cuenta_usd_solo_muestra_el_banco(db_session):
    """Un abono a cuenta en dolares se recibio en USD: la descripcion no lleva el
    formato 'Bs. <monto> - <tasa>', solo el banco destino."""
    admin = crear_usuario_admin(db_session)
    cliente = crear_cliente(db_session, limite_credito=Decimal("10000.00"))
    banco = crear_banco(db_session, nombre_banco="Banesco USD")
    cuenta = crear_cuenta_bancaria(db_session, banco=banco, moneda="USD")
    _factura_a_credito(db_session, admin, cliente, "100.00", date.today() + timedelta(days=10))

    PagoService.aplicar_abono_general_cliente(
        db_session,
        id_cliente=cliente.id_cliente,
        monto_abono=Decimal("50.00"),
        tasa_cambio=Decimal("900.00"),
        metodo_pago="zelle",
        id_cuenta_bancaria=cuenta.id_cuenta,
        id_usuario=admin.id_usuario,
    )

    resultado = ReporteService.estado_cuenta_cliente(
        db_session, id_usuario=admin.id_usuario, id_cliente=cliente.id_cliente
    )

    pagos = [f for f in resultado["filas"] if f["tipo"] == "Pago"]
    assert len(pagos) == 1
    assert pagos[0]["descripcion"] == "Banesco USD"


def test_estado_cuenta_cliente_abono_general_bcv_sale_como_un_solo_pago(db_session):
    """Igual que el abono general normal: un pago BCV por factura en la base, UN solo movimiento en el estado de
    cuenta, con el rotulo "Abono general BCV"."""
    admin = crear_usuario_admin(db_session)
    cliente = crear_cliente(db_session, limite_credito=Decimal("100000.00"))
    caja = crear_caja(db_session)
    CajaService.abrir_caja(db_session, caja.id_caja, id_usuario=admin.id_usuario, saldo_apertura=0)
    vendedor = crear_vendedor(db_session)
    producto = crear_producto(db_session, cantidad_unidad=100)
    crear_precio_producto(db_session, producto, "100.00")
    for _ in range(2):
        VentaService.emitir_factura(
            db_session,
            id_cliente=cliente.id_cliente,
            id_usuario=admin.id_usuario,
            id_vendedor=vendedor.id_vendedor,
            condicion_pago="credito",
            items=[{"id_producto": producto.id_producto, "cantidad": 1, "precio_unitario": "100.00"}],
            porcentaje_bcv=Decimal("10"),
        )
    primera = db_session.query(CuentaPorCobrarBCV).order_by(CuentaPorCobrarBCV.id_cuenta_por_cobrar).first()
    abono = primera.saldo_pendiente + Decimal("20.00")  # desborda la primera factura: se reparte entre las dos

    PagoBCVService.aplicar_abono_general_cliente_bcv(
        db_session,
        id_cliente=cliente.id_cliente,
        monto_abono=abono,
        tasa_cambio=Decimal("40.00"),
        metodo_pago="efectivo",
        id_caja=caja.id_caja,
        id_usuario=admin.id_usuario,
    )

    resultado = ReporteService.estado_cuenta_cliente(
        db_session, id_usuario=admin.id_usuario, id_cliente=cliente.id_cliente
    )

    assert db_session.query(PagoCobroBCV).count() == 2
    pagos = [f for f in resultado["filas"] if f["tipo"] == "Pago"]
    assert len(pagos) == 1
    assert pagos[0]["abono"] == -abono
    assert pagos[0]["referencia"] == "Abono general BCV"
    assert pagos[0]["descripcion"] == "Efectivo"


def test_estado_cuenta_cliente_dos_lineas_de_pago_de_una_factura_no_son_abono_general(db_session):
    """Dos efectivos de la misma venta de contado comparten fecha y metodo, pero son UNA factura: se suman en un
    movimiento y conservan el numero de factura (no se rotulan "Abono general")."""
    admin = crear_usuario_admin(db_session)
    cliente = crear_cliente(db_session)
    vendedor = crear_vendedor(db_session)
    producto = crear_producto(db_session, cantidad_unidad=100)
    crear_precio_producto(db_session, producto, "100.00")
    caja = crear_caja(db_session)
    CajaService.abrir_caja(db_session, caja.id_caja, id_usuario=admin.id_usuario, saldo_apertura=0)
    linea = {
        "metodo_pago": "efectivo",
        "moneda": "USD",
        "monto_moneda_origen": Decimal("50.00"),
        "id_caja": caja.id_caja,
    }

    factura = VentaService.emitir_factura(
        db_session,
        id_cliente=cliente.id_cliente,
        id_usuario=admin.id_usuario,
        id_vendedor=vendedor.id_vendedor,
        condicion_pago="contado",
        pagos=[dict(linea), dict(linea)],
        items=[{"id_producto": producto.id_producto, "cantidad": 1, "precio_unitario": "100.00"}],
    )

    resultado = ReporteService.estado_cuenta_cliente(
        db_session, id_usuario=admin.id_usuario, id_cliente=cliente.id_cliente
    )

    pagos = [f for f in resultado["filas"] if f["tipo"] == "Pago"]
    assert len(pagos) == 1
    assert pagos[0]["abono"] == Decimal("-100.00")
    assert pagos[0]["referencia"] == factura.numero_factura


def _pagar(session, admin, caja, cxc, monto):
    PagoService.registrar_pago_cobro(
        session,
        id_cuenta_por_cobrar=cxc.id_cuenta_por_cobrar,
        monto=monto,
        metodo_pago="efectivo",
        id_caja=caja.id_caja,
        id_usuario=admin.id_usuario,
    )


def test_estado_cuenta_cliente_con_rango_pliega_lo_anterior_en_el_saldo_inicial(db_session):
    """Facturas de hace 10 dias ($100) y de hoy ($50), y un pago de $30 de hace 5 dias."""
    admin = crear_usuario_admin(db_session)
    cliente = crear_cliente(db_session, limite_credito=Decimal("10000.00"))
    caja = crear_caja(db_session)
    CajaService.abrir_caja(db_session, caja.id_caja, id_usuario=admin.id_usuario, saldo_apertura=0)
    vieja = _factura_a_credito(db_session, admin, cliente, "100.00", date.today() + timedelta(days=30))
    _factura_a_credito(db_session, admin, cliente, "50.00", date.today() + timedelta(days=30))
    cxc_vieja = db_session.query(CuentaPorCobrar).filter_by(id_factura=vieja.id_factura).one()
    _pagar(db_session, admin, caja, cxc_vieja, "30.00")
    ahora = datetime.now()
    db_session.query(FacturaVenta).filter_by(id_factura=vieja.id_factura).update(
        {"fecha_emision": ahora - timedelta(days=10)}
    )
    db_session.query(PagoCobro).update({"fecha_pago": ahora - timedelta(days=5)})
    db_session.commit()
    hoy = date.today()

    completo = ReporteService.estado_cuenta_cliente(
        db_session, id_usuario=admin.id_usuario, id_cliente=cliente.id_cliente
    )
    desde_hace_7 = ReporteService.estado_cuenta_cliente(
        db_session, id_usuario=admin.id_usuario, id_cliente=cliente.id_cliente, fecha_desde=hoy - timedelta(days=7)
    )
    hasta_hace_3 = ReporteService.estado_cuenta_cliente(
        db_session, id_usuario=admin.id_usuario, id_cliente=cliente.id_cliente, fecha_hasta=hoy - timedelta(days=3)
    )
    solo_el_dia_del_pago = ReporteService.estado_cuenta_cliente(
        db_session,
        id_usuario=admin.id_usuario,
        id_cliente=cliente.id_cliente,
        fecha_desde=hoy - timedelta(days=5),
        fecha_hasta=hoy - timedelta(days=5),
    )

    assert [f["tipo"] for f in completo["filas"]] == ["Factura", "Pago", "Factura"]
    assert (completo["saldo_inicial"], completo["saldo_final"]) == (Decimal("0.00"), Decimal("120.00"))
    # lo anterior al rango (la factura de $100) se pliega en el saldo inicial y no sale como fila
    assert desde_hace_7["saldo_inicial"] == Decimal("100.00")
    assert [f["tipo"] for f in desde_hace_7["filas"]] == ["Pago", "Factura"]
    assert desde_hace_7["filas"][0]["saldo"] == Decimal("70.00")
    assert desde_hace_7["saldo_final"] == Decimal("120.00")
    # lo posterior al rango no entra, ni en las filas ni en el saldo final
    assert [f["tipo"] for f in hasta_hace_3["filas"]] == ["Factura", "Pago"]
    assert hasta_hace_3["saldo_final"] == Decimal("70.00")
    # los dos extremos del rango son inclusivos: el pago de ese dia entra
    assert solo_el_dia_del_pago["saldo_inicial"] == Decimal("100.00")
    assert [f["tipo"] for f in solo_el_dia_del_pago["filas"]] == ["Pago"]


def test_estado_cuenta_cliente_factura_anulada_con_pago_se_marca_como_anulada(db_session):
    admin = crear_usuario_admin(db_session)
    cliente = crear_cliente(db_session, limite_credito=Decimal("10000.00"))
    caja = crear_caja(db_session)
    CajaService.abrir_caja(db_session, caja.id_caja, id_usuario=admin.id_usuario, saldo_apertura=0)
    factura = _factura_a_credito(db_session, admin, cliente, "100.00", date.today() + timedelta(days=10))
    cxc = db_session.query(CuentaPorCobrar).filter_by(id_factura=factura.id_factura).one()
    _pagar(db_session, admin, caja, cxc, "30.00")
    VentaService.anular_factura(db_session, factura.id_factura, id_usuario=admin.id_usuario, motivo="Prueba")

    resultado = ReporteService.estado_cuenta_cliente(
        db_session, id_usuario=admin.id_usuario, id_cliente=cliente.id_cliente
    )

    filas = resultado["filas"]
    assert [f["tipo"] for f in filas] == ["Factura", "Pago", "Nota de crédito"]
    assert filas[0]["referencia"] == f"{factura.numero_factura} (anulada)"
    assert "anulada" in filas[0]["descripcion"].lower()
    # El pago de $30 quedo como nota de credito: saldo corrido negativo = saldo a favor.
    assert filas[2]["abono"] == Decimal("-30.00")
    assert resultado["saldo_final"] == Decimal("-30.00")


def test_estado_cuenta_cliente_factura_conciliada_con_banco_muestra_el_total_y_la_conciliacion(db_session):
    """Un monto conciliado contra una transferencia sin identificar baja el saldo sin ser un pago ni una nota de
    credito: el cargo sigue siendo el total de la factura y la conciliacion sale como un movimiento propio."""
    from tests.services.test_otros_movimientos import _crear_cxc_real, _crear_partida

    admin = crear_usuario_admin(db_session)
    banco = crear_cuenta_bancaria(db_session)
    partida = _crear_partida(db_session, banco, admin, Decimal("100.00"))
    cxc, cliente, _ = _crear_cxc_real(db_session, Decimal("100.00"))
    OtrosMovimientosService.conciliar_partida(
        db_session,
        partida.id_cuenta,
        cliente.id_cliente,
        cxc.id_cuenta_por_cobrar,
        monto=Decimal("40.00"),
        id_usuario=admin.id_usuario,
    )

    resultado = ReporteService.estado_cuenta_cliente(
        db_session, id_usuario=admin.id_usuario, id_cliente=cliente.id_cliente
    )

    filas = resultado["filas"]
    assert [(f["tipo"], f["cargo"], f["abono"]) for f in filas] == [
        ("Factura", Decimal("100.00"), Decimal("0.00")),
        ("Conciliación", Decimal("0.00"), Decimal("-40.00")),
    ]
    assert resultado["saldo_final"] == Decimal("60.00")


def test_estado_cuenta_cliente_con_iva_el_cargo_es_el_total_de_la_factura(db_session):
    """El cargo reconstruido coincide con el total de la factura (subtotal - descuento + IVA)."""
    admin = crear_usuario_admin(db_session)
    cliente = crear_cliente(db_session, limite_credito=Decimal("10000.00"))
    vendedor = crear_vendedor(db_session)
    producto = crear_producto(db_session, cantidad_unidad=100)
    crear_precio_producto(db_session, producto, "100.00")
    EmpresaService.guardar_configuracion(
        db_session,
        rif=None,
        razon_social=None,
        direccion=None,
        telefono=None,
        iva_activo=True,
        iva_porcentaje="16.00",
        modificado_por=admin.id_usuario,
    )
    VentaService.emitir_factura(
        db_session,
        id_cliente=cliente.id_cliente,
        id_usuario=admin.id_usuario,
        id_vendedor=vendedor.id_vendedor,
        condicion_pago="credito",
        items=[{"id_producto": producto.id_producto, "cantidad": 1, "precio_unitario": "100.00"}],
        fecha_vencimiento=date.today() + timedelta(days=10),
    )

    resultado = ReporteService.estado_cuenta_cliente(
        db_session, id_usuario=admin.id_usuario, id_cliente=cliente.id_cliente
    )

    assert [(f["tipo"], f["cargo"]) for f in resultado["filas"]] == [("Factura", Decimal("116.00"))]
    assert resultado["saldo_final"] == Decimal("116.00")


def test_estado_cuenta_cliente_sin_contado_oculta_la_venta_y_su_pago_y_deja_los_saldos(db_session):
    admin = crear_usuario_admin(db_session)
    cliente = crear_cliente(db_session, limite_credito=Decimal("10000.00"))
    vendedor = crear_vendedor(db_session)
    producto = crear_producto(db_session, cantidad_unidad=100)
    crear_precio_producto(db_session, producto, "40.00")
    caja = crear_caja(db_session)
    CajaService.abrir_caja(db_session, caja.id_caja, id_usuario=admin.id_usuario, saldo_apertura=0)
    contado = VentaService.emitir_factura(
        db_session,
        id_cliente=cliente.id_cliente,
        id_usuario=admin.id_usuario,
        id_vendedor=vendedor.id_vendedor,
        condicion_pago="contado",
        pagos=[
            {
                "metodo_pago": "efectivo",
                "moneda": "USD",
                "monto_moneda_origen": Decimal("40.00"),
                "id_caja": caja.id_caja,
            }
        ],
        items=[{"id_producto": producto.id_producto, "cantidad": 1, "precio_unitario": "40.00"}],
    )
    credito = _factura_a_credito(db_session, admin, cliente, "70.00", date.today() + timedelta(days=10))

    con = ReporteService.estado_cuenta_cliente(db_session, id_usuario=admin.id_usuario, id_cliente=cliente.id_cliente)
    sin = ReporteService.estado_cuenta_cliente(
        db_session, id_usuario=admin.id_usuario, id_cliente=cliente.id_cliente, incluir_contado=False
    )

    assert {f["referencia"] for f in con["filas"]} == {contado.numero_factura, credito.numero_factura}
    assert [(f["tipo"], f["referencia"]) for f in sin["filas"]] == [("Factura", credito.numero_factura)]
    assert (con["saldo_final"], sin["saldo_final"]) == (Decimal("70.00"), Decimal("70.00"))
    assert con["incluir_contado"] is True and sin["incluir_contado"] is False


def _facturas_con_nc_aplicada(db, admin, cantidad, monto="5.00"):
    """`cantidad` facturas a credito de un mismo cliente, cada una con una nota de credito aplicada por `monto`.
    Devuelve (cliente, [facturas])."""
    from app.services.notas_credito import NotaCreditoService

    cliente = crear_cliente(db, limite_credito=Decimal("100000.00"))
    facturas = []
    for _ in range(cantidad):
        factura = _factura_a_credito(db, admin, cliente, "70.00", date.today() + timedelta(days=10))
        nota = NotaCreditoService.crear_nota_credito_cliente(
            db,
            id_cliente=cliente.id_cliente,
            id_factura_origen=factura.id_factura,
            monto=Decimal(monto),
            motivo="Ajuste",
            id_usuario=admin.id_usuario,
        )
        NotaCreditoService.aplicar_nota_credito_cliente(
            db, nota.id_nota_credito, factura.id_factura, Decimal(monto), admin.id_usuario
        )
        facturas.append(factura)
    return cliente, facturas


def test_las_aplicaciones_de_nc_se_filtran_por_factura_en_la_base(db_session):
    admin = crear_usuario_admin(db_session)
    _cliente, (f1, f2, f3) = _facturas_con_nc_aplicada(db_session, admin, 3)

    solo_una = _aplicaciones_nc_cliente(db_session, ids_factura=[f1.id_factura])
    varias = _aplicaciones_nc_cliente(db_session, ids_factura=[f1.id_factura, f2.id_factura])
    todas = _aplicaciones_nc_cliente(db_session)

    assert [a["id_factura"] for a in solo_una] == [f1.id_factura]
    assert sorted(a["id_factura"] for a in varias) == sorted([f1.id_factura, f2.id_factura])
    assert sorted(a["id_factura"] for a in todas) == sorted([f1.id_factura, f2.id_factura, f3.id_factura])
    assert _aplicaciones_nc_cliente(db_session, ids_factura=[]) == []
    assert _aplicaciones_nc_cliente(db_session, ids_factura=[999_999_999]) == []
    assert solo_una[0]["monto"] == Decimal("5.00") and solo_una[0]["numero_nota_credito"].startswith("NC-")


def test_las_aplicaciones_de_nc_se_piden_por_lotes_si_son_muchas_facturas(db_session, monkeypatch):
    import app.services.reportes as reportes

    monkeypatch.setattr(reportes, "_TAMANO_LOTE_IN", 2)
    admin = crear_usuario_admin(db_session)
    _cliente, facturas = _facturas_con_nc_aplicada(db_session, admin, 5)

    aplicaciones = _aplicaciones_nc_cliente(db_session, ids_factura=[f.id_factura for f in facturas])

    assert sorted(a["id_factura"] for a in aplicaciones) == sorted(f.id_factura for f in facturas)  # todos los lotes


def test_las_aplicaciones_de_nc_se_filtran_por_fecha(db_session):
    admin = crear_usuario_admin(db_session)
    _cliente, (factura,) = _facturas_con_nc_aplicada(db_session, admin, 1)
    # La fecha de la aplicacion la pone SQL Server (GETDATE()): se compara con SU reloj, no con el de Python.
    ahora = db_session.execute(text("SELECT GETDATE()")).scalar()

    assert len(_aplicaciones_nc_cliente(db_session, desde=ahora - timedelta(minutes=5))) == 1
    assert _aplicaciones_nc_cliente(db_session, desde=ahora + timedelta(minutes=5)) == []
    assert len(_aplicaciones_nc_cliente(db_session, hasta=ahora + timedelta(minutes=5))) == 1
    assert _aplicaciones_nc_cliente(db_session, hasta=ahora - timedelta(minutes=5)) == []
    assert factura is not None


def test_el_estado_de_cuenta_no_depende_de_la_bitacora_de_auditoria(db_session):
    """Antes las notas aplicadas se leian de un evento de Auditoria: borrarlo o dañarlo cambiaba el estado de cuenta.
    Ahora salen de su propia tabla."""
    admin = crear_usuario_admin(db_session)
    cliente, _facturas = _facturas_con_nc_aplicada(db_session, admin, 1, monto="30.00")
    antes = ReporteService.estado_cuenta_cliente(db_session, admin.id_usuario, cliente.id_cliente)

    db_session.query(Auditoria).filter(Auditoria.accion == "APLICACION_NOTA_CREDITO_CLIENTE").delete()
    db_session.commit()
    despues = ReporteService.estado_cuenta_cliente(db_session, admin.id_usuario, cliente.id_cliente)

    assert [f["tipo"] for f in antes["filas"]] == ["Factura", "Nota de crédito"]
    assert despues["filas"] == antes["filas"] and despues["saldo_final"] == antes["saldo_final"] == Decimal("40.00")


def test_estado_cuenta_cliente_sin_anuladas_oculta_la_factura_anulada_y_sus_pagos_y_deja_los_saldos(db_session):
    admin = crear_usuario_admin(db_session)
    cliente = crear_cliente(db_session, limite_credito=Decimal("10000.00"))
    caja = crear_caja(db_session)
    CajaService.abrir_caja(db_session, caja.id_caja, id_usuario=admin.id_usuario, saldo_apertura=0)
    viva = _factura_a_credito(db_session, admin, cliente, "70.00", date.today() + timedelta(days=10))
    anulada = _factura_a_credito(db_session, admin, cliente, "100.00", date.today() + timedelta(days=10))
    cxc = db_session.query(CuentaPorCobrar).filter_by(id_factura=anulada.id_factura).one()
    _pagar(db_session, admin, caja, cxc, "30.00")
    VentaService.anular_factura(db_session, anulada.id_factura, id_usuario=admin.id_usuario, motivo="Prueba")

    con = ReporteService.estado_cuenta_cliente(db_session, id_usuario=admin.id_usuario, id_cliente=cliente.id_cliente)
    sin = ReporteService.estado_cuenta_cliente(
        db_session, id_usuario=admin.id_usuario, id_cliente=cliente.id_cliente, incluir_anuladas=False
    )

    # La anulacion deja una nota de credito con saldo a favor: sale como fila
    # informativa en ambos reportes (no es parte de la factura anulada).
    nc = db_session.query(NotaCreditoCliente).filter_by(id_cliente=cliente.id_cliente).one()
    assert {f["referencia"] for f in con["filas"]} == {
        viva.numero_factura,
        f"{anulada.numero_factura} (anulada)",
        anulada.numero_factura,
        nc.numero_nota_credito,
    }
    assert [(f["tipo"], f["referencia"]) for f in sin["filas"]] == [
        ("Factura", viva.numero_factura),
        ("Nota de crédito", nc.numero_nota_credito),
    ]
    # 70 (factura viva) + 30 (cargo de la anulada) - 30 (su pago) - 30 (NC a favor) = 40
    assert (con["saldo_final"], sin["saldo_final"]) == (Decimal("40.00"), Decimal("40.00"))
    assert con["incluir_anuladas"] is True and sin["incluir_anuladas"] is False


def test_estado_cuenta_cliente_factura_bcv_anulada_con_pago_sale_marcada_y_sus_pagos_no_quedan_sueltos(db_session):
    """Antes la cuenta BCV anulada se omitia pero sus pagos salian: un pago sin factura y el saldo en negativo."""
    admin = crear_usuario_admin(db_session)
    cliente = crear_cliente(db_session, limite_credito=Decimal("100000.00"))
    caja = crear_caja(db_session)
    CajaService.abrir_caja(db_session, caja.id_caja, id_usuario=admin.id_usuario, saldo_apertura=0)
    vendedor = crear_vendedor(db_session)
    producto = crear_producto(db_session, cantidad_unidad=100)
    crear_precio_producto(db_session, producto, "100.00")
    factura = VentaService.emitir_factura(
        db_session,
        id_cliente=cliente.id_cliente,
        id_usuario=admin.id_usuario,
        id_vendedor=vendedor.id_vendedor,
        condicion_pago="credito",
        items=[{"id_producto": producto.id_producto, "cantidad": 1, "precio_unitario": "100.00"}],
        porcentaje_bcv=Decimal("10"),
    )
    cuenta_bcv = db_session.query(CuentaPorCobrarBCV).filter_by(id_factura=factura.id_factura).one()
    PagoBCVService.registrar_pago_cobro_bcv(
        db_session,
        id_cuenta_por_cobrar=cuenta_bcv.id_cuenta_por_cobrar,
        monto=Decimal("40.00"),
        metodo_pago="efectivo",
        id_caja=caja.id_caja,
        id_usuario=admin.id_usuario,
    )
    VentaService.anular_factura(db_session, factura.id_factura, id_usuario=admin.id_usuario, motivo="Prueba")

    con = ReporteService.estado_cuenta_cliente(db_session, id_usuario=admin.id_usuario, id_cliente=cliente.id_cliente)
    sin = ReporteService.estado_cuenta_cliente(
        db_session, id_usuario=admin.id_usuario, id_cliente=cliente.id_cliente, incluir_anuladas=False
    )

    # La anulacion deja una nota de credito con saldo a favor: fila informativa
    # incluso en el reporte "sin anuladas" (el saldo a favor es real).
    nc = db_session.query(NotaCreditoCliente).filter_by(id_cliente=cliente.id_cliente).one()
    assert [(f["tipo"], f["referencia"]) for f in con["filas"]] == [
        ("Factura", f"{factura.numero_factura} (BCV) (anulada)"),
        ("Pago", f"{factura.numero_factura} (BCV)"),
        ("Nota de crédito", nc.numero_nota_credito),
    ]
    assert con["filas"][0]["cargo"] == Decimal("40.00")
    assert con["filas"][1]["abono"] == Decimal("-40.00")
    # 40 (cargo) - 40 (pago) - 40 (NC a favor de la anulacion) = -40: saldo a favor.
    assert con["saldo_final"] == Decimal("-40.00")
    assert [(f["tipo"], f["referencia"]) for f in sin["filas"]] == [("Nota de crédito", nc.numero_nota_credito)]
    assert sin["saldo_final"] == Decimal("-40.00")


# --- cobros_del_periodo ---------------------------------------------------------------


def test_cobros_del_periodo_sin_usuario_autorizado_falla(db_session):
    with pytest.raises(PermisoDenegadoError):
        ReporteService.cobros_del_periodo(
            db_session,
            id_usuario=None,
            fecha_desde=date.today(),
            fecha_hasta=date.today(),
        )


def test_cobros_del_periodo_fecha_invalida_falla(db_session):
    admin = crear_usuario_admin(db_session)
    with pytest.raises(ValueError, match="fecha_desde"):
        ReporteService.cobros_del_periodo(
            db_session,
            id_usuario=admin.id_usuario,
            fecha_desde=date.today(),
            fecha_hasta=date.today() - timedelta(days=1),
        )


def test_cobros_del_periodo_sin_cobros(db_session):
    admin = crear_usuario_admin(db_session)
    resultado = ReporteService.cobros_del_periodo(
        db_session,
        id_usuario=admin.id_usuario,
        fecha_desde=date.today(),
        fecha_hasta=date.today(),
    )
    assert resultado["filas"] == []
    assert resultado["total_general"] == Decimal("0.00")


def test_cobros_del_periodo_agrupa_por_metodo_y_filtra_por_cliente(db_session):
    admin = crear_usuario_admin(db_session)
    cliente_a = crear_cliente(db_session, limite_credito=Decimal("10000.00"))
    cliente_b = crear_cliente(db_session, limite_credito=Decimal("10000.00"))
    caja = crear_caja(db_session)
    CajaService.abrir_caja(db_session, caja.id_caja, id_usuario=admin.id_usuario, saldo_apertura=0)
    hoy = date.today()

    factura_a = _factura_a_credito(db_session, admin, cliente_a, "50.00", hoy + timedelta(days=10))
    cxc_a = db_session.query(CuentaPorCobrar).filter_by(id_factura=factura_a.id_factura).one()
    PagoService.registrar_pago_cobro(
        db_session,
        id_cuenta_por_cobrar=cxc_a.id_cuenta_por_cobrar,
        monto="50.00",
        metodo_pago="efectivo",
        id_caja=caja.id_caja,
        id_usuario=admin.id_usuario,
    )

    factura_b = _factura_a_credito(db_session, admin, cliente_b, "20.00", hoy + timedelta(days=10))
    cxc_b = db_session.query(CuentaPorCobrar).filter_by(id_factura=factura_b.id_factura).one()
    PagoService.registrar_pago_cobro(
        db_session,
        id_cuenta_por_cobrar=cxc_b.id_cuenta_por_cobrar,
        monto="20.00",
        metodo_pago="efectivo",
        id_caja=caja.id_caja,
        id_usuario=admin.id_usuario,
    )

    resultado = ReporteService.cobros_del_periodo(
        db_session,
        id_usuario=admin.id_usuario,
        fecha_desde=hoy,
        fecha_hasta=hoy,
        id_cliente=cliente_a.id_cliente,
    )

    assert len(resultado["filas"]) == 1
    assert resultado["filas"][0]["monto"] == Decimal("50.00")
    assert resultado["totales_por_metodo"]["efectivo"] == Decimal("50.00")
    assert resultado["total_general"] == Decimal("50.00")


# --- clientes_morosos ------------------------------------------------------------------


def test_clientes_morosos_sin_usuario_autorizado_falla(db_session):
    with pytest.raises(PermisoDenegadoError):
        ReporteService.clientes_morosos(db_session, id_usuario=None)


def test_clientes_morosos_sin_morosos(db_session):
    admin = crear_usuario_admin(db_session)
    cliente = crear_cliente(db_session, limite_credito=Decimal("10000.00"))
    _factura_a_credito(db_session, admin, cliente, "40.00", date.today() + timedelta(days=10))

    resultado = ReporteService.clientes_morosos(db_session, id_usuario=admin.id_usuario)

    assert resultado["filas"] == []


def test_clientes_morosos_agrupa_por_cliente_y_excluye_vigentes(db_session):
    admin = crear_usuario_admin(db_session)
    moroso = crear_cliente(db_session, limite_credito=Decimal("10000.00"))
    al_dia = crear_cliente(db_session, limite_credito=Decimal("10000.00"))
    hoy = date.today()

    _factura_a_credito(db_session, admin, moroso, "60.00", hoy - timedelta(days=10))
    _factura_a_credito(
        db_session,
        admin,
        moroso,
        "40.00",
        hoy - timedelta(days=40),
        motivo_facturas_vencidas="Cliente con mora",
        id_autorizador_facturas_vencidas=admin.id_usuario,
    )
    _factura_a_credito(db_session, admin, al_dia, "99.00", hoy + timedelta(days=10))

    resultado = ReporteService.clientes_morosos(db_session, id_usuario=admin.id_usuario, fecha_corte=hoy)

    assert len(resultado["filas"]) == 1
    fila = resultado["filas"][0]
    assert fila["cliente"] == moroso.nombre_razon_social
    assert fila["saldo_vencido"] == Decimal("100.00")
    assert fila["dias_vencido_max"] == 40
    assert fila["facturas_vencidas"] == 2
    assert resultado["total_general"] == Decimal("100.00")


# --- cxc_otras -------------------------------------------------------------------------


def test_cxc_otras_sin_usuario_autorizado_falla(db_session):
    with pytest.raises(PermisoDenegadoError):
        ReporteService.cxc_otras(db_session, id_usuario=None)


def test_cxc_otras_estado_invalido_falla(db_session):
    admin = crear_usuario_admin(db_session)
    with pytest.raises(ValueError, match="estado invalido"):
        ReporteService.cxc_otras(db_session, id_usuario=admin.id_usuario, estado="no_existe")


def test_cxc_otras_sin_cuentas(db_session):
    admin = crear_usuario_admin(db_session)
    resultado = ReporteService.cxc_otras(db_session, id_usuario=admin.id_usuario)
    assert resultado["filas"] == []


def test_cxc_otras_filtra_por_cliente_y_estado(db_session):
    admin = crear_usuario_admin(db_session)
    cliente_a = crear_cliente(db_session)
    cliente_b = crear_cliente(db_session)
    # Un prestamo es dinero que sale de la empresa: se indica la caja de origen.
    caja = crear_caja(db_session)
    CajaService.abrir_caja(db_session, caja.id_caja, id_usuario=admin.id_usuario, saldo_apertura=Decimal("1000.00"))

    OtrosMovimientosService.crear_cuenta_cobrar_otro(
        db_session,
        id_cliente=cliente_a.id_cliente,
        monto_total=Decimal("100.00"),
        descripcion="Anticipo A",
        fecha_vencimiento=None,
        creado_por=admin.id_usuario,
        id_caja=caja.id_caja,
    )
    OtrosMovimientosService.crear_cuenta_cobrar_otro(
        db_session,
        id_cliente=cliente_b.id_cliente,
        monto_total=Decimal("50.00"),
        descripcion="Anticipo B",
        fecha_vencimiento=None,
        creado_por=admin.id_usuario,
        id_caja=caja.id_caja,
    )

    resultado = ReporteService.cxc_otras(db_session, id_usuario=admin.id_usuario, id_cliente=cliente_a.id_cliente)
    assert len(resultado["filas"]) == 1
    assert resultado["filas"][0]["cliente"] == cliente_a.nombre_razon_social

    resultado_pendientes = ReporteService.cxc_otras(db_session, id_usuario=admin.id_usuario, estado="pendiente")
    assert len(resultado_pendientes["filas"]) == 2
    assert resultado_pendientes["total_general"] == Decimal("150.00")


# --- estado_cuenta_proveedor ----------------------------------------------------------


def test_estado_cuenta_proveedor_sin_usuario_autorizado_falla(db_session):
    proveedor = crear_proveedor(db_session)
    with pytest.raises(PermisoDenegadoError):
        ReporteService.estado_cuenta_proveedor(db_session, id_usuario=None, id_proveedor=proveedor.id_proveedor)


def test_estado_cuenta_proveedor_proveedor_no_encontrado_falla(db_session):
    admin = crear_usuario_admin(db_session)
    with pytest.raises(ValueError, match="Proveedor no encontrado"):
        ReporteService.estado_cuenta_proveedor(db_session, id_usuario=admin.id_usuario, id_proveedor=999999)


def test_estado_cuenta_proveedor_sin_movimientos(db_session):
    admin = crear_usuario_admin(db_session)
    proveedor = crear_proveedor(db_session)
    resultado = ReporteService.estado_cuenta_proveedor(
        db_session, id_usuario=admin.id_usuario, id_proveedor=proveedor.id_proveedor
    )
    assert resultado["filas"] == []
    assert resultado["saldo_inicial"] == Decimal("0.00")


def test_estado_cuenta_proveedor_combina_cargo_y_abono_con_saldo_corrido(db_session):
    admin = crear_usuario_admin(db_session)
    proveedor = crear_proveedor(db_session, limite_credito=Decimal("10000.00"))
    caja = crear_caja(db_session)
    CajaService.abrir_caja(db_session, caja.id_caja, id_usuario=admin.id_usuario, saldo_apertura=0)

    compra = _compra_a_credito(db_session, admin, proveedor, "80.00", date.today() + timedelta(days=10))
    cxp = db_session.query(CuentaPorPagar).filter_by(id_compra=compra.id_compra).one()
    PagoService.registrar_pago_proveedor(
        db_session,
        id_cuenta_por_pagar=cxp.id_cuenta,
        monto="30.00",
        metodo_pago="efectivo",
        id_caja=caja.id_caja,
        id_usuario=admin.id_usuario,
    )

    resultado = ReporteService.estado_cuenta_proveedor(
        db_session, id_usuario=admin.id_usuario, id_proveedor=proveedor.id_proveedor
    )

    assert len(resultado["filas"]) == 2
    assert resultado["filas"][0]["tipo"] == "Compra"
    assert resultado["filas"][0]["cargo"] == Decimal("80.00")
    assert resultado["filas"][1]["tipo"] == "Pago"
    assert resultado["saldo_final"] == Decimal("50.00")


# --- pagos_del_periodo -----------------------------------------------------------------


def test_pagos_del_periodo_sin_usuario_autorizado_falla(db_session):
    with pytest.raises(PermisoDenegadoError):
        ReporteService.pagos_del_periodo(
            db_session,
            id_usuario=None,
            fecha_desde=date.today(),
            fecha_hasta=date.today(),
        )


def test_pagos_del_periodo_fecha_invalida_falla(db_session):
    admin = crear_usuario_admin(db_session)
    with pytest.raises(ValueError, match="fecha_desde"):
        ReporteService.pagos_del_periodo(
            db_session,
            id_usuario=admin.id_usuario,
            fecha_desde=date.today(),
            fecha_hasta=date.today() - timedelta(days=1),
        )


def test_pagos_del_periodo_sin_pagos(db_session):
    admin = crear_usuario_admin(db_session)
    resultado = ReporteService.pagos_del_periodo(
        db_session,
        id_usuario=admin.id_usuario,
        fecha_desde=date.today(),
        fecha_hasta=date.today(),
    )
    assert resultado["filas"] == []


def test_pagos_del_periodo_agrupa_por_metodo_y_filtra_por_proveedor(db_session):
    admin = crear_usuario_admin(db_session)
    proveedor_a = crear_proveedor(db_session, limite_credito=Decimal("10000.00"))
    proveedor_b = crear_proveedor(db_session, limite_credito=Decimal("10000.00"))
    caja = crear_caja(db_session)
    CajaService.abrir_caja(db_session, caja.id_caja, id_usuario=admin.id_usuario, saldo_apertura=0)
    hoy = date.today()

    compra_a = _compra_a_credito(db_session, admin, proveedor_a, "50.00", hoy + timedelta(days=10))
    cxp_a = db_session.query(CuentaPorPagar).filter_by(id_compra=compra_a.id_compra).one()
    PagoService.registrar_pago_proveedor(
        db_session,
        id_cuenta_por_pagar=cxp_a.id_cuenta,
        monto="50.00",
        metodo_pago="efectivo",
        id_caja=caja.id_caja,
        id_usuario=admin.id_usuario,
    )

    compra_b = _compra_a_credito(db_session, admin, proveedor_b, "20.00", hoy + timedelta(days=10))
    cxp_b = db_session.query(CuentaPorPagar).filter_by(id_compra=compra_b.id_compra).one()
    PagoService.registrar_pago_proveedor(
        db_session,
        id_cuenta_por_pagar=cxp_b.id_cuenta,
        monto="20.00",
        metodo_pago="efectivo",
        id_caja=caja.id_caja,
        id_usuario=admin.id_usuario,
    )

    resultado = ReporteService.pagos_del_periodo(
        db_session,
        id_usuario=admin.id_usuario,
        fecha_desde=hoy,
        fecha_hasta=hoy,
        id_proveedor=proveedor_a.id_proveedor,
    )

    assert len(resultado["filas"]) == 1
    assert resultado["filas"][0]["monto"] == Decimal("50.00")
    assert resultado["totales_por_metodo"]["efectivo"] == Decimal("50.00")


# --- proximos_vencimientos --------------------------------------------------------------


def test_proximos_vencimientos_sin_usuario_autorizado_falla(db_session):
    with pytest.raises(PermisoDenegadoError):
        ReporteService.proximos_vencimientos(db_session, id_usuario=None)


def test_proximos_vencimientos_dias_horizonte_negativo_falla(db_session):
    admin = crear_usuario_admin(db_session)
    with pytest.raises(ValueError, match="dias_horizonte"):
        ReporteService.proximos_vencimientos(db_session, id_usuario=admin.id_usuario, dias_horizonte=-1)


def test_proximos_vencimientos_sin_cuentas(db_session):
    admin = crear_usuario_admin(db_session)
    resultado = ReporteService.proximos_vencimientos(db_session, id_usuario=admin.id_usuario)
    assert resultado["filas"] == []


def test_proximos_vencimientos_respeta_el_horizonte(db_session):
    admin = crear_usuario_admin(db_session)
    proveedor = crear_proveedor(db_session, limite_credito=Decimal("10000.00"))
    hoy = date.today()

    _compra_a_credito(db_session, admin, proveedor, "40.00", hoy + timedelta(days=10))  # dentro del horizonte
    _compra_a_credito(db_session, admin, proveedor, "60.00", hoy + timedelta(days=90))  # fuera del horizonte

    resultado = ReporteService.proximos_vencimientos(db_session, id_usuario=admin.id_usuario, dias_horizonte=30)

    assert len(resultado["filas"]) == 1
    assert resultado["filas"][0]["saldo_pendiente"] == Decimal("40.00")


# --- cxp_otras -------------------------------------------------------------------------


def test_cxp_otras_sin_usuario_autorizado_falla(db_session):
    with pytest.raises(PermisoDenegadoError):
        ReporteService.cxp_otras(db_session, id_usuario=None)


def test_cxp_otras_estado_invalido_falla(db_session):
    admin = crear_usuario_admin(db_session)
    with pytest.raises(ValueError, match="estado invalido"):
        ReporteService.cxp_otras(db_session, id_usuario=admin.id_usuario, estado="no_existe")


def _partida_con_movimiento(db_session, admin, cuenta, monto):
    """Transferencia sin identificar respaldada por un abono real en la cuenta (id_movimiento es
    obligatorio desde migrations/0090)."""
    movimiento = BancoMovimiento(
        id_cuenta=cuenta.id_cuenta,
        tipo_movimiento="abono",
        monto_movimiento=monto,
        fecha_movimiento=datetime.now(),
        creado_por=admin.id_usuario,
        fecha_creacion=datetime.now(),
    )
    db_session.add(movimiento)
    db_session.commit()
    return OtrosMovimientosService.crear_partida_no_conciliada(
        db_session,
        id_cuenta_bancaria=cuenta.id_cuenta,
        monto=monto,
        id_movimiento=movimiento.id_movimiento,
        creado_por=admin.id_usuario,
    )


def test_cxp_otras_sin_cuentas(db_session):
    admin = crear_usuario_admin(db_session)
    resultado = ReporteService.cxp_otras(db_session, id_usuario=admin.id_usuario)
    assert resultado["filas"] == []


def test_cxp_otras_filtra_por_cuenta_bancaria_y_estado(db_session):
    admin = crear_usuario_admin(db_session)
    cuenta_a = crear_cuenta_bancaria(db_session)
    cuenta_b = crear_cuenta_bancaria(db_session)

    _partida_con_movimiento(db_session, admin, cuenta_a, Decimal("100.00"))
    _partida_con_movimiento(db_session, admin, cuenta_b, Decimal("50.00"))

    resultado = ReporteService.cxp_otras(db_session, id_usuario=admin.id_usuario, id_cuenta_bancaria=cuenta_a.id_cuenta)
    assert len(resultado["filas"]) == 1
    assert resultado["filas"][0]["saldo_pendiente"] == Decimal("100.00")

    resultado_pendientes = ReporteService.cxp_otras(db_session, id_usuario=admin.id_usuario, estado="pendiente")
    assert len(resultado_pendientes["filas"]) == 2
    assert resultado_pendientes["total_general"] == Decimal("150.00")


# --- movimientos_caja_periodo -----------------------------------------------------------


def test_movimientos_caja_periodo_sin_usuario_autorizado_falla(db_session):
    with pytest.raises(PermisoDenegadoError):
        ReporteService.movimientos_caja_periodo(
            db_session,
            id_usuario=None,
            fecha_desde=date.today(),
            fecha_hasta=date.today(),
        )


def test_movimientos_caja_periodo_fecha_invalida_falla(db_session):
    admin = crear_usuario_admin(db_session)
    with pytest.raises(ValueError, match="fecha_desde"):
        ReporteService.movimientos_caja_periodo(
            db_session,
            id_usuario=admin.id_usuario,
            fecha_desde=date.today(),
            fecha_hasta=date.today() - timedelta(days=1),
        )


def test_movimientos_caja_periodo_tipo_invalido_falla(db_session):
    admin = crear_usuario_admin(db_session)
    with pytest.raises(ValueError, match="tipo_movimiento invalido"):
        ReporteService.movimientos_caja_periodo(
            db_session,
            id_usuario=admin.id_usuario,
            fecha_desde=date.today(),
            fecha_hasta=date.today(),
            tipo_movimiento="invalido",
        )


def test_movimientos_caja_periodo_sin_movimientos(db_session):
    admin = crear_usuario_admin(db_session)
    resultado = ReporteService.movimientos_caja_periodo(
        db_session,
        id_usuario=admin.id_usuario,
        fecha_desde=date.today(),
        fecha_hasta=date.today(),
    )
    assert resultado["filas"] == []
    assert resultado["neto"] == Decimal("0.00")


def test_movimientos_caja_periodo_filtra_por_caja_y_tipo_con_totales(db_session):
    admin = crear_usuario_admin(db_session)
    caja_a = crear_caja(db_session)
    caja_b = crear_caja_abierta(db_session)
    CajaService.abrir_caja(db_session, caja_a.id_caja, id_usuario=admin.id_usuario, saldo_apertura=0)
    hoy = date.today()

    CajaService.registrar_movimiento_manual(
        db_session,
        caja_a.id_caja,
        "entrada",
        "100.00",
        "Ingreso manual",
        admin.id_usuario,
    )
    CajaService.registrar_movimiento_manual(
        db_session, caja_a.id_caja, "salida", "30.00", "Egreso manual", admin.id_usuario
    )
    CajaService.registrar_movimiento_manual(
        db_session, caja_b.id_caja, "entrada", "999.00", "Otra caja", admin.id_usuario
    )

    resultado = ReporteService.movimientos_caja_periodo(
        db_session,
        id_usuario=admin.id_usuario,
        fecha_desde=hoy,
        fecha_hasta=hoy,
        id_caja=caja_a.id_caja,
        tipo_movimiento="entrada",
    )

    assert len(resultado["filas"]) == 1
    assert resultado["filas"][0]["monto_movimiento"] == Decimal("100.00")
    assert resultado["filas"][0]["origen"] == "Manual"

    resultado_todos = ReporteService.movimientos_caja_periodo(
        db_session,
        id_usuario=admin.id_usuario,
        fecha_desde=hoy,
        fecha_hasta=hoy,
        id_caja=caja_a.id_caja,
    )
    assert resultado_todos["total_entradas"] == Decimal("100.00")
    assert resultado_todos["total_salidas"] == Decimal("30.00")
    assert resultado_todos["neto"] == Decimal("70.00")


# --- cierre_diario_por_cajero ------------------------------------------------------------


def test_cierre_diario_por_cajero_sin_usuario_autorizado_falla(db_session):
    with pytest.raises(PermisoDenegadoError):
        ReporteService.cierre_diario_por_cajero(
            db_session,
            id_usuario=None,
            fecha_desde=date.today(),
            fecha_hasta=date.today(),
        )


def test_cierre_diario_por_cajero_fecha_invalida_falla(db_session):
    admin = crear_usuario_admin(db_session)
    with pytest.raises(ValueError, match="fecha_desde"):
        ReporteService.cierre_diario_por_cajero(
            db_session,
            id_usuario=admin.id_usuario,
            fecha_desde=date.today(),
            fecha_hasta=date.today() - timedelta(days=1),
        )


def test_cierre_diario_por_cajero_sin_turnos(db_session):
    admin = crear_usuario_admin(db_session)
    resultado = ReporteService.cierre_diario_por_cajero(
        db_session,
        id_usuario=admin.id_usuario,
        fecha_desde=date.today(),
        fecha_hasta=date.today(),
    )
    assert resultado["filas"] == []


def test_cierre_diario_por_cajero_calcula_saldo_esperado_y_diferencia(db_session):
    admin = crear_usuario_admin(db_session)
    caja = crear_caja(db_session)
    hoy = date.today()

    CajaService.abrir_caja(
        db_session,
        caja.id_caja,
        id_usuario=admin.id_usuario,
        saldo_apertura=Decimal("100.00"),
    )
    CajaService.registrar_movimiento_manual(db_session, caja.id_caja, "entrada", "50.00", "Venta", admin.id_usuario)
    CajaService.registrar_movimiento_manual(
        db_session, caja.id_caja, "salida", "20.00", "Compra insumos", admin.id_usuario
    )
    CajaService.cerrar_caja(db_session, caja.id_caja, id_usuario_cierre=admin.id_usuario)
    # saldo_cierre real forzado distinto del esperado (130.00), igual que el test de
    # arqueo_caja existente -- para probar el calculo de diferencia.
    caja_db = db_session.get(Caja, caja.id_caja)
    caja_db.saldo_cierre = Decimal("125.00")
    db_session.commit()

    resultado = ReporteService.cierre_diario_por_cajero(
        db_session, id_usuario=admin.id_usuario, fecha_desde=hoy, fecha_hasta=hoy
    )

    assert len(resultado["filas"]) == 1
    fila = resultado["filas"][0]
    assert fila["cajero"] == admin.nombre_usuario
    assert fila["saldo_esperado"] == Decimal("130.00")
    assert fila["diferencia"] == Decimal("-5.00")


def test_cierre_diario_por_cajero_filtra_por_cajero(db_session):
    admin = crear_usuario_admin(db_session)
    otro_admin = crear_usuario_admin(db_session)
    caja_a = crear_caja(db_session)
    crear_caja_abierta(db_session, id_usuario=otro_admin.id_usuario)
    hoy = date.today()

    CajaService.abrir_caja(db_session, caja_a.id_caja, id_usuario=admin.id_usuario, saldo_apertura=0)

    resultado = ReporteService.cierre_diario_por_cajero(
        db_session,
        id_usuario=admin.id_usuario,
        fecha_desde=hoy,
        fecha_hasta=hoy,
        id_usuario_cajero=admin.id_usuario,
    )

    assert len(resultado["filas"]) == 1
    assert resultado["filas"][0]["caja"] == caja_a.nombre_caja


# --- flujo_caja_consolidado --------------------------------------------------------------


def test_flujo_caja_consolidado_sin_usuario_autorizado_falla(db_session):
    with pytest.raises(PermisoDenegadoError):
        ReporteService.flujo_caja_consolidado(
            db_session,
            id_usuario=None,
            fecha_desde=date.today(),
            fecha_hasta=date.today(),
        )


def test_flujo_caja_consolidado_agrupacion_invalida_falla(db_session):
    admin = crear_usuario_admin(db_session)
    with pytest.raises(ValueError, match="agrupacion"):
        ReporteService.flujo_caja_consolidado(
            db_session,
            id_usuario=admin.id_usuario,
            fecha_desde=date.today(),
            fecha_hasta=date.today(),
            agrupacion="semana",
        )


def test_flujo_caja_consolidado_fecha_invalida_falla(db_session):
    admin = crear_usuario_admin(db_session)
    with pytest.raises(ValueError, match="fecha_desde"):
        ReporteService.flujo_caja_consolidado(
            db_session,
            id_usuario=admin.id_usuario,
            fecha_desde=date.today(),
            fecha_hasta=date.today() - timedelta(days=1),
        )


def test_flujo_caja_consolidado_sin_movimientos(db_session):
    admin = crear_usuario_admin(db_session)
    resultado = ReporteService.flujo_caja_consolidado(
        db_session,
        id_usuario=admin.id_usuario,
        fecha_desde=date.today(),
        fecha_hasta=date.today(),
    )
    assert resultado["filas"] == []


def test_flujo_caja_consolidado_direcciones_correctas_caja_y_banco(db_session):
    admin = crear_usuario_admin(db_session)
    caja = crear_caja(db_session)
    cuenta = crear_cuenta_bancaria(db_session)
    hoy = date.today()

    CajaService.abrir_caja(db_session, caja.id_caja, id_usuario=admin.id_usuario, saldo_apertura=0)
    CajaService.registrar_movimiento_manual(db_session, caja.id_caja, "entrada", "100.00", "Venta", admin.id_usuario)
    CajaService.registrar_movimiento_manual(db_session, caja.id_caja, "salida", "40.00", "Gasto", admin.id_usuario)
    # abono/deposito = entrada, cargo/transferencia = salida (trg_banco_movimientos_saldo,
    # schema_sqlserver.sql:1273) -- confirmado, no una suposicion.
    BancoMovimientoService.crear(db_session, cuenta.id_cuenta, "abono", 200.00, id_usuario=admin.id_usuario)
    BancoMovimientoService.crear(db_session, cuenta.id_cuenta, "cargo", 75.00, id_usuario=admin.id_usuario)

    resultado = ReporteService.flujo_caja_consolidado(
        db_session, id_usuario=admin.id_usuario, fecha_desde=hoy, fecha_hasta=hoy
    )

    assert len(resultado["filas"]) == 1
    fila = resultado["filas"][0]
    assert fila["entradas_caja"] == Decimal("100.00")
    assert fila["salidas_caja"] == Decimal("40.00")
    assert fila["entradas_banco"] == Decimal("200.00")
    assert fila["salidas_banco"] == Decimal("75.00")
    assert fila["neto"] == Decimal("185.00")
    assert resultado["total_entradas"] == Decimal("300.00")
    assert resultado["total_salidas"] == Decimal("115.00")


# --- movimientos_cuenta_bancaria ---------------------------------------------------------


def test_movimientos_cuenta_bancaria_sin_usuario_autorizado_falla(db_session):
    cuenta = crear_cuenta_bancaria(db_session)
    with pytest.raises(PermisoDenegadoError):
        ReporteService.movimientos_cuenta_bancaria(
            db_session,
            id_usuario=None,
            id_cuenta_bancaria=cuenta.id_cuenta,
            fecha_desde=date.today(),
            fecha_hasta=date.today(),
        )


def test_movimientos_cuenta_bancaria_cuenta_no_encontrada_falla(db_session):
    admin = crear_usuario_admin(db_session)
    with pytest.raises(ValueError, match="Cuenta bancaria no encontrada"):
        ReporteService.movimientos_cuenta_bancaria(
            db_session,
            id_usuario=admin.id_usuario,
            id_cuenta_bancaria=999999,
            fecha_desde=date.today(),
            fecha_hasta=date.today(),
        )


def test_movimientos_cuenta_bancaria_fecha_invalida_falla(db_session):
    admin = crear_usuario_admin(db_session)
    cuenta = crear_cuenta_bancaria(db_session)
    with pytest.raises(ValueError, match="fecha_desde"):
        ReporteService.movimientos_cuenta_bancaria(
            db_session,
            id_usuario=admin.id_usuario,
            id_cuenta_bancaria=cuenta.id_cuenta,
            fecha_desde=date.today(),
            fecha_hasta=date.today() - timedelta(days=1),
        )


def test_movimientos_cuenta_bancaria_sin_movimientos(db_session):
    admin = crear_usuario_admin(db_session)
    cuenta = crear_cuenta_bancaria(db_session)
    resultado = ReporteService.movimientos_cuenta_bancaria(
        db_session,
        id_usuario=admin.id_usuario,
        id_cuenta_bancaria=cuenta.id_cuenta,
        fecha_desde=date.today(),
        fecha_hasta=date.today(),
    )
    assert resultado["filas"] == []
    assert resultado["saldo_inicial"] == Decimal("0.00")


def test_movimientos_cuenta_bancaria_calcula_saldo_corrido_con_direccion_correcta(
    db_session,
):
    admin = crear_usuario_admin(db_session)
    cuenta = crear_cuenta_bancaria(db_session)
    hoy = date.today()

    BancoMovimientoService.crear(db_session, cuenta.id_cuenta, "abono", 200.00, id_usuario=admin.id_usuario)
    BancoMovimientoService.crear(db_session, cuenta.id_cuenta, "cargo", 75.00, id_usuario=admin.id_usuario)

    resultado = ReporteService.movimientos_cuenta_bancaria(
        db_session,
        id_usuario=admin.id_usuario,
        id_cuenta_bancaria=cuenta.id_cuenta,
        fecha_desde=hoy,
        fecha_hasta=hoy,
    )

    assert len(resultado["filas"]) == 2
    assert resultado["saldo_final"] == Decimal("125.00")
    assert resultado["filas"][-1]["saldo"] == Decimal("125.00")


def test_movimientos_cuenta_bancaria_saldo_inicial_incluye_movimientos_previos(
    db_session,
):
    admin = crear_usuario_admin(db_session)
    cuenta = crear_cuenta_bancaria(db_session)
    hoy = date.today()

    movimiento = BancoMovimientoService.crear(
        db_session, cuenta.id_cuenta, "abono", 200.00, id_usuario=admin.id_usuario
    )
    movimiento_db = db_session.get(BancoMovimiento, movimiento.id_movimiento)
    movimiento_db.fecha_movimiento = datetime.combine(hoy - timedelta(days=5), time.min)
    db_session.commit()

    resultado = ReporteService.movimientos_cuenta_bancaria(
        db_session,
        id_usuario=admin.id_usuario,
        id_cuenta_bancaria=cuenta.id_cuenta,
        fecha_desde=hoy,
        fecha_hasta=hoy,
    )

    assert resultado["filas"] == []
    assert resultado["saldo_inicial"] == Decimal("200.00")


# --- conciliacion_bancaria ----------------------------------------------------------------


def test_conciliacion_bancaria_sin_usuario_autorizado_falla(db_session):
    with pytest.raises(PermisoDenegadoError):
        ReporteService.conciliacion_bancaria(db_session, id_usuario=None)


def test_conciliacion_bancaria_fecha_invalida_falla(db_session):
    admin = crear_usuario_admin(db_session)
    with pytest.raises(ValueError, match="fecha_desde"):
        ReporteService.conciliacion_bancaria(
            db_session,
            id_usuario=admin.id_usuario,
            fecha_desde=date.today(),
            fecha_hasta=date.today() - timedelta(days=1),
        )


def test_conciliacion_bancaria_sin_partidas(db_session):
    admin = crear_usuario_admin(db_session)
    resultado = ReporteService.conciliacion_bancaria(db_session, id_usuario=admin.id_usuario)
    assert resultado["filas"] == []


def test_conciliacion_bancaria_agrupa_pendiente_vs_conciliado_por_cuenta(db_session):
    admin = crear_usuario_admin(db_session)
    cuenta = crear_cuenta_bancaria(db_session)

    _partida_con_movimiento(db_session, admin, cuenta, Decimal("100.00"))
    conciliada = _partida_con_movimiento(db_session, admin, cuenta, Decimal("60.00"))
    # Forzar el estado a "conciliado" directamente: conciliar_partida() real exige una
    # factura/CxC completa del cliente, fuera del alcance de este test (que solo prueba
    # la agregacion del reporte, no las reglas de negocio de la conciliacion).
    conciliada_db = db_session.get(type(conciliada), conciliada.id_cuenta)
    conciliada_db.estado = "conciliado"
    db_session.commit()

    resultado = ReporteService.conciliacion_bancaria(db_session, id_usuario=admin.id_usuario)

    assert len(resultado["filas"]) == 1
    fila = resultado["filas"][0]
    assert fila["total_pendiente"] == Decimal("100.00")
    assert fila["cantidad_pendiente"] == 1
    assert fila["total_conciliado"] == Decimal("60.00")
    assert fila["cantidad_conciliada"] == 1
    assert resultado["total_pendiente"] == Decimal("100.00")
    assert resultado["total_conciliado"] == Decimal("60.00")


# --- saldo_consolidado --------------------------------------------------------------------


def test_saldo_consolidado_sin_usuario_autorizado_falla(db_session):
    with pytest.raises(PermisoDenegadoError):
        ReporteService.saldo_consolidado(db_session, id_usuario=None)


def test_saldo_consolidado_agrupa_por_banco_y_excluye_inactivas(db_session):
    admin = crear_usuario_admin(db_session)
    banco = crear_banco(db_session)
    crear_cuenta_bancaria(db_session, banco=banco, saldo_total_banco=Decimal("500.00"))
    crear_cuenta_bancaria(db_session, banco=banco, saldo_total_banco=Decimal("300.00"))
    crear_cuenta_bancaria(db_session, saldo_total_banco=Decimal("999.00"), estado_cuenta="INACTIVO")

    resultado = ReporteService.saldo_consolidado(db_session, id_usuario=admin.id_usuario)

    assert len(resultado["filas"]) == 2
    assert resultado["totales_por_banco"][banco.nombre_banco] == Decimal("800.00")
    assert resultado["total_general"] == Decimal("800.00")


# --- comisiones_por_vendedor_periodo ------------------------------------------------------


def test_comisiones_por_vendedor_sin_usuario_autorizado_falla(db_session):
    with pytest.raises(PermisoDenegadoError):
        ReporteService.comisiones_por_vendedor_periodo(
            db_session,
            id_usuario=None,
            fecha_desde=date.today(),
            fecha_hasta=date.today(),
        )


def test_comisiones_por_vendedor_fecha_invalida_falla(db_session):
    admin = crear_usuario_admin(db_session)
    with pytest.raises(ValueError, match="fecha_desde"):
        ReporteService.comisiones_por_vendedor_periodo(
            db_session,
            id_usuario=admin.id_usuario,
            fecha_desde=date.today(),
            fecha_hasta=date.today() - timedelta(days=1),
        )


def test_comisiones_por_vendedor_sin_comisiones(db_session):
    admin = crear_usuario_admin(db_session)
    resultado = ReporteService.comisiones_por_vendedor_periodo(
        db_session,
        id_usuario=admin.id_usuario,
        fecha_desde=date.today(),
        fecha_hasta=date.today(),
    )
    assert resultado["filas"] == []
    assert resultado["total_general"] == Decimal("0.00")


def test_comisiones_por_vendedor_agrupa_y_filtra_por_vendedor(db_session):
    admin = crear_usuario_admin(db_session)
    vendedor_a = crear_vendedor(db_session)
    vendedor_b = crear_vendedor(db_session)
    hoy = date.today()

    _crear_comision(db_session, admin, vendedor_a, Decimal("1.00"), Decimal("2.00"), Decimal("3"))
    _crear_comision(db_session, admin, vendedor_b, Decimal("1.00"), Decimal("5.00"), Decimal("1"))

    resultado_todos = ReporteService.comisiones_por_vendedor_periodo(
        db_session, id_usuario=admin.id_usuario, fecha_desde=hoy, fecha_hasta=hoy
    )
    assert len(resultado_todos["filas"]) == 2
    assert resultado_todos["total_general"] == Decimal("7.00")

    resultado_a = ReporteService.comisiones_por_vendedor_periodo(
        db_session,
        id_usuario=admin.id_usuario,
        fecha_desde=hoy,
        fecha_hasta=hoy,
        id_vendedor=vendedor_a.id_vendedor,
    )
    assert len(resultado_a["filas"]) == 1
    assert resultado_a["filas"][0]["monto_comision"] == Decimal("3.00")
    assert resultado_a["filas"][0]["cantidad_facturas"] == 1


# --- comisiones_pagadas_vs_pendientes -----------------------------------------------------


def test_comisiones_pagadas_vs_pendientes_sin_usuario_autorizado_falla(db_session):
    with pytest.raises(PermisoDenegadoError):
        ReporteService.comisiones_pagadas_vs_pendientes(db_session, id_usuario=None)


def test_comisiones_pagadas_vs_pendientes_fecha_invalida_falla(db_session):
    admin = crear_usuario_admin(db_session)
    with pytest.raises(ValueError, match="fecha_desde"):
        ReporteService.comisiones_pagadas_vs_pendientes(
            db_session,
            id_usuario=admin.id_usuario,
            fecha_desde=date.today(),
            fecha_hasta=date.today() - timedelta(days=1),
        )


def test_comisiones_pagadas_vs_pendientes_sin_comisiones(db_session):
    admin = crear_usuario_admin(db_session)
    resultado = ReporteService.comisiones_pagadas_vs_pendientes(db_session, id_usuario=admin.id_usuario)
    assert resultado["filas"] == []


def test_comisiones_pagadas_vs_pendientes_separa_pagado_de_liberada(db_session):
    admin = crear_usuario_admin(db_session)
    vendedor = crear_vendedor(db_session)

    # Contado: la comision nace 'liberada' directo (ver migrations/0045).
    _crear_comision(db_session, admin, vendedor, Decimal("1.00"), Decimal("2.00"), Decimal("3"))  # -> pagada
    _crear_comision(db_session, admin, vendedor, Decimal("1.00"), Decimal("4.00"), Decimal("2"))  # -> pagada

    caja = crear_caja(db_session)
    # Pagar comisiones en efectivo exige turno abierto y saldo suficiente.
    CajaService.abrir_caja(db_session, caja.id_caja, id_usuario=admin.id_usuario, saldo_apertura=Decimal("100.00"))
    PagoComisionService.pagar_comisiones_vendedor(
        db_session,
        id_vendedor=vendedor.id_vendedor,
        metodo_pago="efectivo",
        id_caja=caja.id_caja,
        id_usuario=admin.id_usuario,
    )
    # pagar_comisiones_vendedor liquida TODO lo liberado del vendedor de una vez (C14) --
    # asi que la segunda comision, creada ANTES del pago, tambien quedo pagada. Se agrega
    # una tercera comision DESPUES del pago para tener una fila realmente liberada (no pagada).
    _crear_comision(db_session, admin, vendedor, Decimal("1.00"), Decimal("6.00"), Decimal("1"))

    resultado = ReporteService.comisiones_pagadas_vs_pendientes(db_session, id_usuario=admin.id_usuario)

    assert len(resultado["filas"]) == 1
    fila = resultado["filas"][0]
    assert fila["pagado"] == Decimal("9.00")
    assert fila["liberada"] == Decimal("5.00")
    assert fila["pendiente"] == Decimal("0.00")
    assert resultado["total_pagado"] == Decimal("9.00")
    assert resultado["total_liberada"] == Decimal("5.00")
    assert resultado["total_pendiente"] == Decimal("0.00")


def test_comisiones_pagadas_vs_pendientes_credito_sin_cobrar_cuenta_como_pendiente(
    db_session,
):
    """Una comision sobre una venta a credito que el cliente todavia no pago cuenta en el
    bucket 'pendiente' del reporte, distinto de 'liberada' (cliente ya pago, vendedor no
    cobro) -- ver migrations/0045_comisiones_estado_liberada.sql."""
    admin = crear_usuario_admin(db_session)
    vendedor = crear_vendedor(db_session)
    producto = crear_producto(db_session, cantidad_unidad=50)
    crear_precio_producto(db_session, producto, "1.00")
    cliente = crear_cliente(db_session, limite_credito=Decimal("100.00"))

    factura = VentaService.emitir_factura(
        db_session,
        id_cliente=cliente.id_cliente,
        id_usuario=admin.id_usuario,
        id_vendedor=vendedor.id_vendedor,
        condicion_pago="credito",
        items=[
            {
                "id_producto": producto.id_producto,
                "cantidad": 2,
                "precio_unitario": "2.00",
            }
        ],
    )
    id_factura_detalle = (
        db_session.query(FacturaDetalle.id_factura_detalle).filter_by(id_factura=factura.id_factura).scalar()
    )
    comision = db_session.query(ComisionFactura).filter_by(id_factura_detalle=id_factura_detalle).one()
    assert comision.estado_pago == "pendiente"

    resultado = ReporteService.comisiones_pagadas_vs_pendientes(db_session, id_usuario=admin.id_usuario)

    assert len(resultado["filas"]) == 1
    fila = resultado["filas"][0]
    assert fila["pendiente"] == Decimal("2.00")
    assert fila["liberada"] == Decimal("0.00")
    assert fila["pagado"] == Decimal("0.00")
    assert resultado["total_pendiente"] == Decimal("2.00")


# --- ventas_productos_clientes -----------------------------------------------------


def _escenario_ventas_productos_clientes(session):
    """Aceite: 2 x 10.00 a Cliente A y 1 x 10.00 a Cliente B (monto 30.00, cantidad 3).
    Harina: 1 x 50.00 a Cliente A (monto 50.00, cantidad 1). Todo con el mismo vendedor."""
    admin = crear_usuario_admin(session)
    vendedor = crear_vendedor(session)
    aceite = crear_producto(session, nombre_producto="Aceite", cantidad_unidad=100)
    harina = crear_producto(session, nombre_producto="Harina", cantidad_unidad=100)
    crear_precio_producto(session, aceite, "10.00")
    crear_precio_producto(session, harina, "50.00")
    cliente_a = crear_cliente(session, nombre_razon_social="Cliente A")
    cliente_b = crear_cliente(session, nombre_razon_social="Cliente B")
    _factura_contado(session, admin, cliente_a, vendedor, aceite, 2, "10.00")
    _factura_contado(session, admin, cliente_b, vendedor, aceite, 1, "10.00")
    _factura_contado(session, admin, cliente_a, vendedor, harina, 1, "50.00")
    return admin, vendedor, aceite, harina, cliente_a, cliente_b


def _rango_hoy():
    hoy = date.today()
    return hoy - timedelta(days=1), hoy + timedelta(days=1)


def test_ventas_productos_clientes_agrupa_por_producto_y_cliente_ordenado_por_monto(db_session):
    admin, *_ = _escenario_ventas_productos_clientes(db_session)
    desde, hasta = _rango_hoy()

    resultado = ReporteService.ventas_productos_clientes(db_session, admin.id_usuario, desde, hasta)

    assert [f["producto"] for f in resultado["filas"]] == ["Harina", "Aceite"]
    harina, aceite = resultado["filas"]
    # El escenario vende sin tipo_venta: todo cuenta como unidades y no hay bultos.
    assert (harina["unidades"], harina["bultos"], harina["monto_total"]) == (Decimal("1"), 0, Decimal("50.00"))
    assert (aceite["unidades"], aceite["bultos"], aceite["monto_total"]) == (Decimal("3"), 0, Decimal("30.00"))
    assert [(c["cliente"], c["unidades"], c["monto_total"]) for c in aceite["clientes"]] == [
        ("Cliente A", Decimal("2"), Decimal("20.00")),
        ("Cliente B", Decimal("1"), Decimal("10.00")),
    ]
    assert resultado["total_general"] == Decimal("80.00")
    assert resultado["unidades_general"] == Decimal("4")
    assert resultado["bultos_general"] == Decimal("0")


def test_ventas_productos_clientes_separa_bultos_y_unidades(db_session):
    admin = crear_usuario_admin(db_session)
    vendedor = crear_vendedor(db_session)
    cliente = crear_cliente(db_session)
    producto = crear_producto(db_session, cantidad_unidad=200, cantidad_caja=12, nombre_producto="Mixto")
    crear_precio_producto(db_session, producto, "24.00")

    for cantidad, tipo, precio in ((2, "bulto", "24.00"), (3, "unidad", "2.00")):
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
                    "cantidad": cantidad,
                    "precio_unitario": precio,
                    "tipo_venta": tipo,
                }
            ],
        )
    desde, hasta = _rango_hoy()

    resultado = ReporteService.ventas_productos_clientes(db_session, admin.id_usuario, desde, hasta)

    fila = resultado["filas"][0]
    assert (fila["bultos"], fila["unidades"], fila["monto_total"]) == (Decimal("2"), Decimal("3"), Decimal("54.00"))
    assert (fila["clientes"][0]["bultos"], fila["clientes"][0]["unidades"]) == (Decimal("2"), Decimal("3"))
    assert (resultado["bultos_general"], resultado["unidades_general"]) == (Decimal("2"), Decimal("3"))


def test_ventas_productos_clientes_filtra_por_producto(db_session):
    admin, _vendedor, aceite, *_ = _escenario_ventas_productos_clientes(db_session)
    desde, hasta = _rango_hoy()

    resultado = ReporteService.ventas_productos_clientes(
        db_session, admin.id_usuario, desde, hasta, id_producto=aceite.id_producto
    )

    assert [f["producto"] for f in resultado["filas"]] == ["Aceite"]
    assert resultado["id_producto"] == aceite.id_producto
    assert resultado["total_general"] == Decimal("30.00")


def test_ventas_productos_clientes_sin_filtro_de_producto_devuelve_id_producto_none(db_session):
    """El panel decide entre la vista 'un producto' y la vista 'todos' mirando
    resultado['id_producto']: debe reflejar el filtro pedido, no el ultimo producto recorrido."""
    admin, *_ = _escenario_ventas_productos_clientes(db_session)
    desde, hasta = _rango_hoy()

    resultado = ReporteService.ventas_productos_clientes(db_session, admin.id_usuario, desde, hasta)

    assert resultado["id_producto"] is None
    assert len(resultado["filas"]) == 2


def test_ventas_productos_clientes_filtra_por_vendedor(db_session):
    admin, _vendedor, aceite, _harina, cliente_a, _cliente_b = _escenario_ventas_productos_clientes(db_session)
    otro_vendedor = crear_vendedor(db_session)
    _factura_contado(db_session, admin, cliente_a, otro_vendedor, aceite, 5, "10.00")
    desde, hasta = _rango_hoy()

    resultado = ReporteService.ventas_productos_clientes(
        db_session, admin.id_usuario, desde, hasta, id_vendedor=otro_vendedor.id_vendedor
    )

    assert [f["producto"] for f in resultado["filas"]] == ["Aceite"]
    assert resultado["filas"][0]["monto_total"] == Decimal("50.00")
    assert resultado["id_vendedor"] == otro_vendedor.id_vendedor


def test_ventas_productos_clientes_excluye_facturas_anuladas(db_session):
    admin, vendedor, aceite, _harina, cliente_a, _cliente_b = _escenario_ventas_productos_clientes(db_session)
    anulada = _factura_contado(db_session, admin, cliente_a, vendedor, aceite, 7, "10.00")
    VentaService.anular_factura(db_session, anulada.id_factura, admin.id_usuario, "error de carga")
    desde, hasta = _rango_hoy()

    resultado = ReporteService.ventas_productos_clientes(db_session, admin.id_usuario, desde, hasta)

    aceite_fila = next(f for f in resultado["filas"] if f["producto"] == "Aceite")
    assert aceite_fila["unidades"] == Decimal("3")


def test_ventas_productos_clientes_fuera_del_rango_no_devuelve_filas(db_session):
    admin, *_ = _escenario_ventas_productos_clientes(db_session)
    hoy = date.today()

    resultado = ReporteService.ventas_productos_clientes(
        db_session, admin.id_usuario, hoy - timedelta(days=30), hoy - timedelta(days=10)
    )

    assert resultado["filas"] == []
    assert resultado["total_general"] == Decimal("0")


def test_ventas_productos_clientes_rango_invalido_falla(db_session):
    admin = crear_usuario_admin(db_session)
    hoy = date.today()

    with pytest.raises(ValueError, match="fecha_desde"):
        ReporteService.ventas_productos_clientes(db_session, admin.id_usuario, hoy, hoy - timedelta(days=1))


def test_ventas_productos_clientes_sin_usuario_autorizado_falla(db_session):
    desde, hasta = _rango_hoy()

    with pytest.raises(PermisoDenegadoError):
        ReporteService.ventas_productos_clientes(db_session, None, desde, hasta)


# --- libro_ventas: cantidad_facturas -----------------------------------------------


def test_libro_ventas_informa_la_cantidad_de_facturas(db_session):
    admin, *_ = _escenario_ventas_productos_clientes(db_session)
    desde, hasta = _rango_hoy()

    resultado = ReporteService.libro_ventas(db_session, admin.id_usuario, desde, hasta)

    assert resultado["cantidad_facturas"] == 3


# --- auditoria de reportes (2026-11): corte historico, BCV, kardex, libro de ventas ---------------------

from app.db.models import ControlDeTasa, CuentaPorCobrarBCV, FacturaVenta, PagoCobro, PagoCobroBCV  # noqa: E402
from app.services.pagos_bcv import PagoBCVService  # noqa: E402


def _factura_bcv_a_credito(session, admin, cliente, total, fecha_vencimiento, **extra):
    vendedor = crear_vendedor(session)
    producto = crear_producto(session, cantidad_unidad=1000)
    crear_precio_producto(session, producto, total)
    return VentaService.emitir_factura(
        session,
        id_cliente=cliente.id_cliente,
        id_usuario=admin.id_usuario,
        id_vendedor=vendedor.id_vendedor,
        condicion_pago="credito",
        items=[{"id_producto": producto.id_producto, "cantidad": 1, "precio_unitario": str(total)}],
        fecha_vencimiento=fecha_vencimiento,
        porcentaje_bcv=Decimal("10"),
        **extra,
    )


def _cuenta_bcv(session, factura) -> CuentaPorCobrarBCV:
    return session.query(CuentaPorCobrarBCV).filter_by(id_factura=factura.id_factura).one()


def _caja_abierta(session, admin):
    caja = crear_caja(session)
    CajaService.abrir_caja(session, caja.id_caja, id_usuario=admin.id_usuario, saldo_apertura=0)
    return caja


def _retroceder_factura(session, factura, dias):
    """La fecha de emision es GETDATE() del trigger: se mueve a mano para simular una factura vieja."""
    fv = session.query(FacturaVenta).filter_by(id_factura=factura.id_factura).one()
    fv.fecha_emision = datetime.combine(date.today() - timedelta(days=dias), time(10, 0))
    session.commit()


def test_aging_con_corte_pasado_reconstruye_el_saldo_de_ese_dia(db_session):
    admin = crear_usuario_admin(db_session)
    cliente = crear_cliente(db_session, limite_credito=Decimal("10000.00"))
    caja = _caja_abierta(db_session, admin)
    hoy = date.today()
    factura = _factura_a_credito(db_session, admin, cliente, "100.00", hoy - timedelta(days=5))
    _retroceder_factura(db_session, factura, 20)
    cxc = db_session.query(CuentaPorCobrar).filter_by(id_factura=factura.id_factura).one()
    PagoService.registrar_pago_cobro(
        db_session,
        id_cuenta_por_cobrar=cxc.id_cuenta_por_cobrar,
        monto="40.00",
        metodo_pago="efectivo",
        id_caja=caja.id_caja,
        id_usuario=admin.id_usuario,
    )

    actual = ReporteService.aging_cuentas_por_cobrar(db_session, admin.id_usuario, fecha_corte=hoy)
    ayer = ReporteService.aging_cuentas_por_cobrar(db_session, admin.id_usuario, fecha_corte=hoy - timedelta(days=1))
    hace_10 = ReporteService.aging_cuentas_por_cobrar(
        db_session, admin.id_usuario, fecha_corte=hoy - timedelta(days=10)
    )

    assert actual["total_general"] == Decimal("60.00")
    # El pago se hizo hoy: ayer y hace 10 dias la factura todavia debia los 100.
    assert ayer["total_general"] == Decimal("100.00")
    assert hace_10["total_general"] == Decimal("100.00")


def test_aging_con_corte_pasado_excluye_facturas_emitidas_despues(db_session):
    admin = crear_usuario_admin(db_session)
    cliente = crear_cliente(db_session, limite_credito=Decimal("10000.00"))
    hoy = date.today()
    _factura_a_credito(db_session, admin, cliente, "100.00", hoy + timedelta(days=10))

    resultado = ReporteService.aging_cuentas_por_cobrar(
        db_session, admin.id_usuario, fecha_corte=hoy - timedelta(days=3)
    )

    assert resultado["filas"] == []


def test_aging_con_corte_pasado_incluye_la_cuenta_hoy_pagada_que_estaba_abierta(db_session):
    admin = crear_usuario_admin(db_session)
    cliente = crear_cliente(db_session, limite_credito=Decimal("10000.00"))
    caja = _caja_abierta(db_session, admin)
    hoy = date.today()
    factura = _factura_a_credito(db_session, admin, cliente, "70.00", hoy + timedelta(days=5))
    _retroceder_factura(db_session, factura, 15)
    cxc = db_session.query(CuentaPorCobrar).filter_by(id_factura=factura.id_factura).one()
    PagoService.registrar_pago_cobro(
        db_session,
        id_cuenta_por_cobrar=cxc.id_cuenta_por_cobrar,
        monto="70.00",
        metodo_pago="efectivo",
        id_caja=caja.id_caja,
        id_usuario=admin.id_usuario,
    )

    actual = ReporteService.aging_cuentas_por_cobrar(db_session, admin.id_usuario, fecha_corte=hoy)
    pasado = ReporteService.aging_cuentas_por_cobrar(db_session, admin.id_usuario, fecha_corte=hoy - timedelta(days=2))

    assert actual["filas"] == []
    assert [f["saldo_pendiente"] for f in pasado["filas"]] == [Decimal("70.00")]


def test_aging_con_corte_pasado_suma_la_nota_de_credito_aplicada_despues(db_session):
    admin = crear_usuario_admin(db_session)
    cliente = crear_cliente(db_session, limite_credito=Decimal("10000.00"))
    hoy = date.today()
    factura = _factura_a_credito(db_session, admin, cliente, "100.00", hoy + timedelta(days=5))
    _retroceder_factura(db_session, factura, 15)
    nota = NotaCreditoService._crear_nota_credito_cliente(
        db_session, cliente.id_cliente, None, "30.00", "Sobreabono", admin.id_usuario
    )
    db_session.commit()
    NotaCreditoService.aplicar_nota_credito_cliente(
        db_session, nota.id_nota_credito, factura.id_factura, "30.00", admin.id_usuario
    )

    actual = ReporteService.aging_cuentas_por_cobrar(db_session, admin.id_usuario, fecha_corte=hoy)
    pasado = ReporteService.aging_cuentas_por_cobrar(db_session, admin.id_usuario, fecha_corte=hoy - timedelta(days=2))

    assert actual["total_general"] == Decimal("70.00")
    assert pasado["total_general"] == Decimal("100.00")


def test_aging_cxp_con_corte_pasado_reconstruye_el_saldo(db_session):
    admin = crear_usuario_admin(db_session)
    proveedor = crear_proveedor(db_session, limite_credito=Decimal("10000.00"))
    caja = _caja_abierta(db_session, admin)
    caja_db = db_session.query(Caja).filter_by(id_caja=caja.id_caja).one()
    caja_db.saldo_apertura = Decimal("1000.00")
    db_session.commit()
    hoy = date.today()
    compra = _compra_a_credito(db_session, admin, proveedor, "200.00", hoy + timedelta(days=10))
    compra_db = db_session.query(Compra).filter_by(id_compra=compra.id_compra).one()
    compra_db.fecha_emision = datetime.combine(hoy - timedelta(days=20), time(9, 0))
    db_session.commit()
    cxp = db_session.query(CuentaPorPagar).filter_by(id_compra=compra.id_compra).one()
    PagoService.registrar_pago_proveedor(
        db_session,
        id_cuenta_por_pagar=cxp.id_cuenta,
        monto="50.00",
        metodo_pago="efectivo",
        id_caja=caja.id_caja,
        id_usuario=admin.id_usuario,
    )

    actual = ReporteService.aging_cuentas_por_pagar(db_session, admin.id_usuario, fecha_corte=hoy)
    ayer = ReporteService.aging_cuentas_por_pagar(db_session, admin.id_usuario, fecha_corte=hoy - timedelta(days=1))

    assert actual["total_general"] == Decimal("150.00")
    assert ayer["total_general"] == Decimal("200.00")  # el pago de 50 es de hoy


def test_aging_cxc_no_lista_la_cuenta_normal_en_cero_de_una_factura_bcv(db_session):
    admin = crear_usuario_admin(db_session)
    cliente = crear_cliente(db_session, limite_credito=Decimal("10000.00"))
    _factura_bcv_a_credito(db_session, admin, cliente, "100.00", date.today() + timedelta(days=10))

    normal = ReporteService.aging_cuentas_por_cobrar(db_session, admin.id_usuario)
    bcv = ReporteService.aging_cuentas_por_cobrar_bcv(db_session, admin.id_usuario)

    assert normal["filas"] == []
    assert len(bcv["filas"]) == 1


def test_clientes_morosos_incluye_la_deuda_bcv_vencida(db_session):
    admin = crear_usuario_admin(db_session)
    cliente = crear_cliente(db_session, limite_credito=Decimal("10000.00"))
    hoy = date.today()
    factura = _factura_bcv_a_credito(db_session, admin, cliente, "100.00", hoy - timedelta(days=12))
    _factura_a_credito(
        db_session,
        admin,
        cliente,
        "40.00",
        hoy - timedelta(days=3),
        motivo_facturas_vencidas="Cliente con mora",
        id_autorizador_facturas_vencidas=admin.id_usuario,
    )
    saldo_bcv = _cuenta_bcv(db_session, factura).saldo_pendiente

    resultado = ReporteService.clientes_morosos(db_session, admin.id_usuario, fecha_corte=hoy)

    assert len(resultado["filas"]) == 1
    assert resultado["filas"][0]["facturas_vencidas"] == 2
    assert resultado["filas"][0]["saldo_vencido"] == saldo_bcv + Decimal("40.00")
    assert resultado["filas"][0]["dias_vencido_max"] == 12


def test_cobros_del_periodo_incluye_los_pagos_de_la_cartera_bcv(db_session):
    admin = crear_usuario_admin(db_session)
    cliente = crear_cliente(db_session, limite_credito=Decimal("10000.00"))
    caja = _caja_abierta(db_session, admin)
    hoy = date.today()
    factura_bcv = _factura_bcv_a_credito(db_session, admin, cliente, "100.00", hoy + timedelta(days=10))
    factura = _factura_a_credito(db_session, admin, cliente, "50.00", hoy + timedelta(days=10))
    PagoBCVService.registrar_pago_cobro_bcv(
        db_session,
        id_cuenta_por_cobrar=_cuenta_bcv(db_session, factura_bcv).id_cuenta_por_cobrar,
        monto="20.00",
        metodo_pago="efectivo",
        id_caja=caja.id_caja,
        id_usuario=admin.id_usuario,
    )
    cxc = db_session.query(CuentaPorCobrar).filter_by(id_factura=factura.id_factura).one()
    PagoService.registrar_pago_cobro(
        db_session,
        id_cuenta_por_cobrar=cxc.id_cuenta_por_cobrar,
        monto="10.00",
        metodo_pago="efectivo",
        id_caja=caja.id_caja,
        id_usuario=admin.id_usuario,
    )

    resultado = ReporteService.cobros_del_periodo(db_session, admin.id_usuario, *_rango_hoy())

    assert sorted((f["cartera"], f["monto"]) for f in resultado["filas"]) == [
        ("BCV", Decimal("20.00")),
        ("Normal", Decimal("10.00")),
    ]
    assert resultado["total_general"] == Decimal("30.00")
    assert resultado["totales_por_metodo"]["efectivo"] == Decimal("30.00")


def test_estado_cuenta_cliente_incluye_facturas_y_pagos_bcv(db_session):
    admin = crear_usuario_admin(db_session)
    cliente = crear_cliente(db_session, limite_credito=Decimal("10000.00"))
    caja = _caja_abierta(db_session, admin)
    factura = _factura_bcv_a_credito(db_session, admin, cliente, "100.00", date.today() + timedelta(days=10))
    cuenta = _cuenta_bcv(db_session, factura)
    total_bcv = cuenta.saldo_pendiente
    PagoBCVService.registrar_pago_cobro_bcv(
        db_session,
        id_cuenta_por_cobrar=cuenta.id_cuenta_por_cobrar,
        monto="25.00",
        metodo_pago="efectivo",
        id_caja=caja.id_caja,
        id_usuario=admin.id_usuario,
    )

    resultado = ReporteService.estado_cuenta_cliente(db_session, admin.id_usuario, cliente.id_cliente)

    assert [f["tipo"] for f in resultado["filas"]] == ["Factura", "Pago"]
    assert resultado["filas"][0]["cargo"] == total_bcv
    assert resultado["filas"][0]["referencia"].endswith("(BCV)")
    assert resultado["filas"][1]["abono"] == Decimal("-25.00")
    assert resultado["saldo_final"] == total_bcv - Decimal("25.00")


def test_estado_cuenta_cliente_muestra_las_notas_de_credito_aplicadas(db_session):
    admin = crear_usuario_admin(db_session)
    cliente = crear_cliente(db_session, limite_credito=Decimal("10000.00"))
    factura = _factura_a_credito(db_session, admin, cliente, "100.00", date.today() + timedelta(days=10))
    nota = NotaCreditoService._crear_nota_credito_cliente(
        db_session, cliente.id_cliente, None, "30.00", "Sobreabono", admin.id_usuario
    )
    db_session.commit()
    NotaCreditoService.aplicar_nota_credito_cliente(
        db_session, nota.id_nota_credito, factura.id_factura, "30.00", admin.id_usuario
    )

    resultado = ReporteService.estado_cuenta_cliente(db_session, admin.id_usuario, cliente.id_cliente)

    assert [f["tipo"] for f in resultado["filas"]] == ["Factura", "Nota de crédito"]
    assert resultado["filas"][0]["cargo"] == Decimal("100.00")  # el monto original, no el saldo tras la nota
    assert resultado["filas"][1]["abono"] == Decimal("-30.00")
    assert resultado["filas"][1]["referencia"] == nota.numero_nota_credito
    assert resultado["saldo_final"] == Decimal("70.00")


def test_estado_cuenta_cliente_cada_fila_trae_el_id_de_su_factura(db_session):
    """La ventana del historial abre el detalle de la factura con este id: la factura, el pago de UNA factura
    y la nota de credito aplicada deben apuntar a la factura correcta."""
    admin = crear_usuario_admin(db_session)
    cliente = crear_cliente(db_session, limite_credito=Decimal("10000.00"))
    caja = crear_caja(db_session)
    CajaService.abrir_caja(db_session, caja.id_caja, id_usuario=admin.id_usuario, saldo_apertura=0)
    factura = _factura_a_credito(db_session, admin, cliente, "100.00", date.today() + timedelta(days=10))
    cxc = db_session.query(CuentaPorCobrar).filter_by(id_factura=factura.id_factura).one()
    PagoService.registrar_pago_cobro(
        db_session,
        id_cuenta_por_cobrar=cxc.id_cuenta_por_cobrar,
        monto="30.00",
        metodo_pago="efectivo",
        id_caja=caja.id_caja,
        id_usuario=admin.id_usuario,
    )
    nota = NotaCreditoService._crear_nota_credito_cliente(
        db_session, cliente.id_cliente, None, "20.00", "Sobreabono", admin.id_usuario
    )
    db_session.commit()
    NotaCreditoService.aplicar_nota_credito_cliente(
        db_session, nota.id_nota_credito, factura.id_factura, "20.00", admin.id_usuario
    )

    filas = ReporteService.estado_cuenta_cliente(db_session, admin.id_usuario, cliente.id_cliente)["filas"]

    assert {f["tipo"] for f in filas} == {"Factura", "Pago", "Nota de crédito"}
    assert all(f["id_factura"] == factura.id_factura for f in filas)


def test_estado_cuenta_cliente_abono_general_no_apunta_a_una_sola_factura(db_session):
    """Un abono general reparte el dinero entre varias facturas: no hay UNA factura que abrir."""
    admin = crear_usuario_admin(db_session)
    cliente = crear_cliente(db_session, limite_credito=Decimal("10000.00"))
    caja = crear_caja(db_session)
    CajaService.abrir_caja(db_session, caja.id_caja, id_usuario=admin.id_usuario, saldo_apertura=0)
    f1 = _factura_a_credito(db_session, admin, cliente, "60.00", date.today() + timedelta(days=10))
    f2 = _factura_a_credito(db_session, admin, cliente, "40.00", date.today() + timedelta(days=10))
    PagoService.aplicar_abono_general_cliente(
        db_session,
        id_cliente=cliente.id_cliente,
        monto_abono=Decimal("100.00"),
        tasa_cambio=Decimal("900.00"),
        metodo_pago="efectivo",
        id_caja=caja.id_caja,
        id_usuario=admin.id_usuario,
    )

    filas = ReporteService.estado_cuenta_cliente(db_session, admin.id_usuario, cliente.id_cliente)["filas"]

    (pago,) = [f for f in filas if f["tipo"] == "Pago"]
    assert pago["id_factura"] is None
    assert {f["id_factura"] for f in filas if f["tipo"] == "Factura"} == {f1.id_factura, f2.id_factura}


def test_kardex_incluye_el_stock_previo_al_primer_movimiento(db_session):
    admin = crear_usuario_admin(db_session)
    cliente = crear_cliente(db_session, limite_credito=Decimal("10000.00"))
    vendedor = crear_vendedor(db_session)
    producto = crear_producto(db_session, cantidad_unidad=50)
    crear_precio_producto(db_session, producto, "8.00")
    _factura_contado(db_session, admin, cliente, vendedor, producto, 3, "8.00")
    hoy = date.today()

    resultado = ReporteService.kardex_producto(db_session, admin.id_usuario, producto.id_producto, hoy, hoy)

    # Arranca con las 50 unidades que ya tenia, no en 0: el saldo final es el stock real (47).
    assert resultado["saldo_apertura"] == Decimal("50")
    assert resultado["saldo_inicial"] == Decimal("50")
    assert resultado["saldo_final"] == Decimal("47")
    db_session.refresh(producto)
    assert resultado["saldo_final"] == producto.cantidad_unidad


def test_facturas_anuladas_se_filtra_por_fecha_de_anulacion_no_de_emision(db_session):
    admin = crear_usuario_admin(db_session)
    cliente = crear_cliente(db_session)
    vendedor = crear_vendedor(db_session)
    producto = crear_producto(db_session, cantidad_unidad=100)
    crear_precio_producto(db_session, producto, "10.00")
    factura = _factura_contado(db_session, admin, cliente, vendedor, producto, 1, "10.00")
    VentaService.anular_factura(db_session, factura.id_factura, id_usuario=admin.id_usuario, motivo="error")
    _retroceder_factura(db_session, factura, 40)  # emitida hace 40 dias, anulada hoy
    hoy = date.today()

    este_mes = ReporteService.facturas_anuladas(db_session, admin.id_usuario, hoy, hoy)
    mes_de_emision = ReporteService.facturas_anuladas(
        db_session, admin.id_usuario, hoy - timedelta(days=45), hoy - timedelta(days=30)
    )

    assert [f["numero_factura"] for f in este_mes["filas"]] == [factura.numero_factura]
    assert este_mes["filas"][0]["fecha_anulacion"].date() == hoy
    assert este_mes["filas"][0]["fecha_emision"].date() == hoy - timedelta(days=40)
    assert mes_de_emision["filas"] == []


def test_libro_ventas_lista_las_anuladas_sin_sumarlas_a_los_totales(db_session):
    admin = crear_usuario_admin(db_session)
    cliente = crear_cliente(db_session)
    vendedor = crear_vendedor(db_session)
    producto = crear_producto(db_session, cantidad_unidad=100)
    crear_precio_producto(db_session, producto, "10.00")
    vigente = _factura_contado(db_session, admin, cliente, vendedor, producto, 2, "10.00")
    anulada = _factura_contado(db_session, admin, cliente, vendedor, producto, 1, "10.00")
    VentaService.anular_factura(db_session, anulada.id_factura, id_usuario=admin.id_usuario, motivo="error")

    resultado = ReporteService.libro_ventas(db_session, admin.id_usuario, *_rango_hoy())

    por_numero = {f["numero_factura"]: f for f in resultado["filas"]}
    assert por_numero[anulada.numero_factura]["estado"] == "ANULADA"
    assert por_numero[anulada.numero_factura]["total"] == Decimal("0.00")
    assert por_numero[vigente.numero_factura]["estado"] == "EMITIDA"
    assert resultado["cantidad_facturas"] == 1
    assert resultado["cantidad_anuladas"] == 1
    assert resultado["total_general"] == por_numero[vigente.numero_factura]["total"]


def test_libro_ventas_separa_exento_de_base_imponible_y_convierte_a_bs(db_session):
    admin = crear_usuario_admin(db_session)
    cliente = crear_cliente(db_session)
    vendedor = crear_vendedor(db_session)
    producto = crear_producto(db_session, cantidad_unidad=100)
    crear_precio_producto(db_session, producto, "100.00")
    gravada = _factura_contado(db_session, admin, cliente, vendedor, producto, 1, "100.00")
    exenta = _factura_contado(db_session, admin, cliente, vendedor, producto, 1, "100.00")
    tasa = ControlDeTasa(tasa_dolar_bcv=Decimal("40.00"), creado_por=admin.id_usuario)
    db_session.add(tasa)
    db_session.commit()
    fv = db_session.query(FacturaVenta).filter_by(id_factura=gravada.id_factura).one()
    fv.iva_aplicado = True
    fv.porcentaje_iva_aplicado = Decimal("16.00")
    fv.monto_iva = Decimal("16.00")
    fv.id_tasa_factura = tasa.id_tasa
    fe = db_session.query(FacturaVenta).filter_by(id_factura=exenta.id_factura).one()
    fe.iva_aplicado = False
    fe.monto_iva = Decimal("0.00")
    fe.id_tasa_factura = None
    db_session.commit()

    resultado = ReporteService.libro_ventas(db_session, admin.id_usuario, *_rango_hoy())

    por_numero = {f["numero_factura"]: f for f in resultado["filas"]}
    g = por_numero[gravada.numero_factura]
    e = por_numero[exenta.numero_factura]
    assert (g["base_imponible"], g["monto_exento"], g["monto_iva"], g["total"]) == (
        Decimal("100.00"),
        Decimal("0.00"),
        Decimal("16.00"),
        Decimal("116.00"),
    )
    assert g["tasa_cambio"] == Decimal("40.00") and g["total_bs"] == Decimal("4640.00")
    assert (e["base_imponible"], e["monto_exento"], e["monto_iva"]) == (
        Decimal("0.00"),
        Decimal("100.00"),
        Decimal("0.00"),
    )
    assert e["tasa_cambio"] is None and e["total_bs"] is None
    assert resultado["total_base_imponible"] == Decimal("100.00")
    assert resultado["total_exento"] == Decimal("100.00")
    assert resultado["total_iva"] == Decimal("16.00")
    assert resultado["total_general"] == Decimal("216.00")
    assert resultado["total_bs"] == Decimal("4640.00")


# --- libro_ventas paginado: la pantalla pide una pagina, la exportacion todas --------------------------------------


def _libro_con_varias_facturas(db_session, cantidad=7):
    """`cantidad` facturas (la primera anulada) con distintos totales; algunas gravadas con tasa y otras exentas."""
    admin = crear_usuario_admin(db_session)
    cliente = crear_cliente(db_session)
    vendedor = crear_vendedor(db_session)
    producto = crear_producto(db_session, cantidad_unidad=1000)
    crear_precio_producto(db_session, producto, "10.00")
    tasa = ControlDeTasa(tasa_dolar_bcv=Decimal("40.125"), creado_por=admin.id_usuario)
    db_session.add(tasa)
    db_session.commit()
    facturas = []
    for i in range(cantidad):
        factura = _factura_contado(db_session, admin, cliente, vendedor, producto, i + 1, "10.00")
        fv = db_session.query(FacturaVenta).filter_by(id_factura=factura.id_factura).one()
        if i % 2 == 0:  # gravadas, con tasa
            fv.iva_aplicado = True
            fv.porcentaje_iva_aplicado = Decimal("16.00")
            fv.monto_iva = (fv.total_venta * Decimal("0.16")).quantize(Decimal("0.01"))
            fv.id_tasa_factura = tasa.id_tasa
        else:  # exentas, sin tasa
            fv.iva_aplicado = False
            fv.monto_iva = Decimal("0.00")
            fv.id_tasa_factura = None
        db_session.commit()
        facturas.append(factura)
    VentaService.anular_factura(db_session, facturas[0].id_factura, id_usuario=admin.id_usuario, motivo="error")
    return admin, facturas


def test_libro_ventas_sin_pagina_devuelve_todas_las_filas_y_sin_paginacion(db_session):
    admin, facturas = _libro_con_varias_facturas(db_session)

    completo = ReporteService.libro_ventas(db_session, admin.id_usuario, *_rango_hoy())

    assert len(completo["filas"]) == len(facturas)
    assert completo["paginacion"] is None


def test_libro_ventas_paginado_reparte_las_filas_sin_repetir_ni_saltar(db_session):
    admin, facturas = _libro_con_varias_facturas(db_session)
    completo = ReporteService.libro_ventas(db_session, admin.id_usuario, *_rango_hoy())

    paginas = [
        ReporteService.libro_ventas(db_session, admin.id_usuario, *_rango_hoy(), pagina=n, por_pagina=3)
        for n in (1, 2, 3)
    ]

    assert [len(p["filas"]) for p in paginas] == [3, 3, 1]
    assert [f["numero_factura"] for p in paginas for f in p["filas"]] == [
        f["numero_factura"] for f in completo["filas"]
    ]
    assert paginas[0]["paginacion"]["total"] == len(facturas)
    assert paginas[0]["paginacion"]["total_paginas"] == 3 and paginas[2]["paginacion"]["pagina"] == 3


def test_libro_ventas_los_totales_son_los_de_todo_el_filtro_en_cualquier_pagina(db_session):
    admin, _facturas = _libro_con_varias_facturas(db_session)
    completo = ReporteService.libro_ventas(db_session, admin.id_usuario, *_rango_hoy())
    claves = (
        "cantidad_facturas",
        "cantidad_anuladas",
        "total_base_imponible",
        "total_exento",
        "total_iva",
        "total_general",
        "total_bs",
    )

    for numero in (1, 2, 3):
        pagina = ReporteService.libro_ventas(db_session, admin.id_usuario, *_rango_hoy(), pagina=numero, por_pagina=3)
        assert {k: pagina[k] for k in claves} == {k: completo[k] for k in claves}


def test_libro_ventas_los_totales_coinciden_con_la_suma_de_las_filas(db_session):
    """Lo que se suma en la base debe dar lo mismo que sumar fila por fila (incluido el redondeo del total en Bs)."""
    admin, _facturas = _libro_con_varias_facturas(db_session, cantidad=9)

    completo = ReporteService.libro_ventas(db_session, admin.id_usuario, *_rango_hoy())

    vigentes = [f for f in completo["filas"] if f["estado"] == "EMITIDA"]
    assert completo["cantidad_facturas"] == len(vigentes) and completo["cantidad_anuladas"] == 1
    assert completo["total_base_imponible"] == sum((f["base_imponible"] for f in vigentes), Decimal("0"))
    assert completo["total_exento"] == sum((f["monto_exento"] for f in vigentes), Decimal("0"))
    assert completo["total_iva"] == sum((f["monto_iva"] for f in vigentes), Decimal("0"))
    assert completo["total_bs"] == sum((f["total_bs"] or Decimal("0") for f in vigentes), Decimal("0"))
    assert completo["total_bs"] > 0


def test_libro_ventas_una_pagina_pasada_la_ultima_se_lleva_a_la_ultima(db_session):
    admin, _facturas = _libro_con_varias_facturas(db_session)

    pagina = ReporteService.libro_ventas(db_session, admin.id_usuario, *_rango_hoy(), pagina=99, por_pagina=3)

    assert pagina["paginacion"]["pagina"] == 3 and len(pagina["filas"]) == 1


# --- movimientos de caja y de cuenta bancaria paginados ------------------------------------------------------------


def test_movimientos_caja_paginado_reparte_las_filas_y_los_totales_son_de_todo_el_filtro(db_session):
    admin = crear_usuario_admin(db_session)
    caja = crear_caja(db_session)
    CajaService.abrir_caja(db_session, caja.id_caja, id_usuario=admin.id_usuario, saldo_apertura=0)
    hoy = date.today()
    # primero entran 10 + 20 + 30 + 40 y despues salen 5 + 6 + 7 (una salida exige saldo en la caja)
    for i, (tipo, monto) in enumerate(
        [("entrada", 10), ("entrada", 20), ("entrada", 30), ("entrada", 40)]
        + [("salida", 5), ("salida", 6), ("salida", 7)]
    ):
        CajaService.registrar_movimiento_manual(
            db_session, caja.id_caja, tipo, f"{monto}.00", f"Mov {i}", admin.id_usuario
        )
    completo = ReporteService.movimientos_caja_periodo(db_session, admin.id_usuario, hoy, hoy)

    paginas = [
        ReporteService.movimientos_caja_periodo(db_session, admin.id_usuario, hoy, hoy, pagina=n, por_pagina=3)
        for n in (1, 2, 3)
    ]

    assert completo["paginacion"] is None and len(completo["filas"]) == 7
    assert [len(p["filas"]) for p in paginas] == [3, 3, 1]
    assert [f["descripcion_movimiento"] for p in paginas for f in p["filas"]] == [
        f["descripcion_movimiento"] for f in completo["filas"]
    ]
    assert paginas[0]["paginacion"]["total"] == 7
    for p in paginas:
        assert (p["total_entradas"], p["total_salidas"], p["neto"]) == (
            Decimal("100.00"),
            Decimal("18.00"),
            Decimal("82.00"),
        )


def test_movimientos_cuenta_bancaria_paginado_mantiene_el_saldo_corrido_entre_paginas(db_session):
    admin = crear_usuario_admin(db_session)
    cuenta = crear_cuenta_bancaria(db_session)
    hoy = date.today()
    montos = [("abono", 200.00), ("cargo", 75.00), ("abono", 40.00), ("cargo", 10.00), ("abono", 5.00)]
    for tipo, monto in montos:
        BancoMovimientoService.crear(db_session, cuenta.id_cuenta, tipo, monto, id_usuario=admin.id_usuario)
    completo = ReporteService.movimientos_cuenta_bancaria(db_session, admin.id_usuario, cuenta.id_cuenta, hoy, hoy)

    paginas = [
        ReporteService.movimientos_cuenta_bancaria(
            db_session, admin.id_usuario, cuenta.id_cuenta, hoy, hoy, pagina=n, por_pagina=2
        )
        for n in (1, 2, 3)
    ]

    assert [f["saldo"] for f in completo["filas"]] == [
        Decimal(x) for x in ("200.00", "125.00", "165.00", "155.00", "160.00")
    ]
    assert [f["saldo"] for p in paginas for f in p["filas"]] == [f["saldo"] for f in completo["filas"]]
    assert [len(p["filas"]) for p in paginas] == [2, 2, 1]
    assert paginas[0]["paginacion"]["total"] == 5
    for p in paginas:
        assert p["saldo_inicial"] == Decimal("0.00") and p["saldo_final"] == Decimal("160.00")


def test_movimientos_cuenta_bancaria_el_saldo_inicial_suma_lo_anterior_al_rango(db_session):
    admin = crear_usuario_admin(db_session)
    cuenta = crear_cuenta_bancaria(db_session)
    antes = BancoMovimientoService.crear(db_session, cuenta.id_cuenta, "abono", 300.00, id_usuario=admin.id_usuario)
    antes.fecha_movimiento = datetime.combine(date.today() - timedelta(days=10), time(12, 0))
    BancoMovimientoService.crear(db_session, cuenta.id_cuenta, "cargo", 50.00, id_usuario=admin.id_usuario)
    db_session.commit()

    resultado = ReporteService.movimientos_cuenta_bancaria(
        db_session, admin.id_usuario, cuenta.id_cuenta, date.today(), date.today(), pagina=1, por_pagina=5
    )

    assert resultado["saldo_inicial"] == Decimal("300.00")
    assert [f["saldo"] for f in resultado["filas"]] == [Decimal("250.00")]
    assert resultado["saldo_final"] == Decimal("250.00")


# --- listados paginados en la base: notas de credito, devoluciones, pagos y cobros ---------------------------------


def _claves_de_filas(paginas, clave):
    return [fila[clave] for pagina in paginas for fila in pagina["filas"]]


def test_notas_credito_emitidas_paginado_reparte_las_filas_y_el_total_es_de_todo_el_filtro(db_session):
    admin = crear_usuario_admin(db_session)
    cliente = crear_cliente(db_session)
    for i in range(7):
        db_session.add(
            NotaCreditoCliente(
                numero_nota_credito=f"NC-PAG-{i:03d}",
                id_cliente=cliente.id_cliente,
                monto=Decimal(10 * (i + 1)),
                saldo_disponible=Decimal(10 * (i + 1)),
                estado="disponible",
                creado_por=admin.id_usuario,
            )
        )
    db_session.commit()
    completo = ReporteService.notas_credito_emitidas(db_session, admin.id_usuario, *_rango_hoy())

    paginas = [
        ReporteService.notas_credito_emitidas(db_session, admin.id_usuario, *_rango_hoy(), pagina=n, por_pagina=3)
        for n in (1, 2, 3)
    ]

    assert completo["paginacion"] is None and len(completo["filas"]) == 7
    assert [len(p["filas"]) for p in paginas] == [3, 3, 1] and paginas[0]["paginacion"]["total"] == 7
    assert _claves_de_filas(paginas, "numero_nota_credito") == [f["numero_nota_credito"] for f in completo["filas"]]
    assert all(p["total_general"] == Decimal("280.00") == completo["total_general"] for p in paginas)


def test_notas_credito_proveedor_paginado_reparte_las_filas_y_el_total_es_de_todo_el_filtro(db_session):
    admin = crear_usuario_admin(db_session)
    proveedor = crear_proveedor(db_session, limite_credito=Decimal("10000.00"))
    compra = _compra_a_credito(db_session, admin, proveedor, "50.00", date.today() + timedelta(days=10))
    for i in range(5):
        db_session.add(
            NotaCreditoProveedor(
                id_proveedor=proveedor.id_proveedor,
                id_compra_origen=compra.id_compra,
                monto=Decimal(5 * (i + 1)),
                saldo_disponible=Decimal(5 * (i + 1)),
                creado_por=admin.id_usuario,
            )
        )
    db_session.commit()

    paginas = [
        ReporteService.notas_credito_proveedor(db_session, admin.id_usuario, *_rango_hoy(), pagina=n, por_pagina=2)
        for n in (1, 2, 3)
    ]

    assert [len(p["filas"]) for p in paginas] == [2, 2, 1] and paginas[0]["paginacion"]["total"] == 5
    assert len(set(_claves_de_filas(paginas, "id_nota_credito"))) == 5  # ninguna se repite ni se salta
    assert all(p["total_general"] == Decimal("75.00") for p in paginas)


def test_pagos_del_periodo_paginado_reparte_las_filas_y_los_totales_son_de_todo_el_filtro(db_session):
    admin = crear_usuario_admin(db_session)
    proveedor = crear_proveedor(db_session, limite_credito=Decimal("10000.00"))
    caja = crear_caja(db_session)
    CajaService.abrir_caja(db_session, caja.id_caja, id_usuario=admin.id_usuario, saldo_apertura=0)
    hoy = date.today()
    compra = _compra_a_credito(db_session, admin, proveedor, "100.00", hoy + timedelta(days=10))
    cxp = db_session.query(CuentaPorPagar).filter_by(id_compra=compra.id_compra).one()
    for monto in ("10.00", "20.00", "30.00", "5.00", "15.00"):
        PagoService.registrar_pago_proveedor(
            db_session,
            id_cuenta_por_pagar=cxp.id_cuenta,
            monto=monto,
            metodo_pago="efectivo",
            id_caja=caja.id_caja,
            id_usuario=admin.id_usuario,
        )
    completo = ReporteService.pagos_del_periodo(db_session, admin.id_usuario, hoy, hoy)

    paginas = [
        ReporteService.pagos_del_periodo(db_session, admin.id_usuario, hoy, hoy, pagina=n, por_pagina=2)
        for n in (1, 2, 3)
    ]

    assert [len(p["filas"]) for p in paginas] == [2, 2, 1] and paginas[0]["paginacion"]["total"] == 5
    assert _claves_de_filas(paginas, "monto") == [f["monto"] for f in completo["filas"]]
    assert all(p["totales_por_metodo"] == {"efectivo": Decimal("80.00")} for p in paginas)
    assert all(p["total_general"] == Decimal("80.00") == completo["total_general"] for p in paginas)


def test_cobros_del_periodo_paginado_mezcla_las_dos_carteras_sin_repetir_ni_saltar(db_session):
    admin = crear_usuario_admin(db_session)
    cliente = crear_cliente(db_session, limite_credito=Decimal("100000.00"))
    caja = _caja_abierta(db_session, admin)
    hoy = date.today()
    factura_bcv = _factura_bcv_a_credito(db_session, admin, cliente, "100.00", hoy + timedelta(days=10))
    factura = _factura_a_credito(db_session, admin, cliente, "100.00", hoy + timedelta(days=10))
    cuenta_bcv = _cuenta_bcv(db_session, factura_bcv)
    cxc = db_session.query(CuentaPorCobrar).filter_by(id_factura=factura.id_factura).one()
    for monto in ("10.00", "20.00", "30.00"):
        PagoService.registrar_pago_cobro(
            db_session,
            id_cuenta_por_cobrar=cxc.id_cuenta_por_cobrar,
            monto=monto,
            metodo_pago="efectivo",
            id_caja=caja.id_caja,
            id_usuario=admin.id_usuario,
        )
        PagoBCVService.registrar_pago_cobro_bcv(
            db_session,
            id_cuenta_por_cobrar=cuenta_bcv.id_cuenta_por_cobrar,
            monto=monto,
            metodo_pago="efectivo",
            id_caja=caja.id_caja,
            id_usuario=admin.id_usuario,
        )
    completo = ReporteService.cobros_del_periodo(db_session, admin.id_usuario, hoy, hoy)

    paginas = [
        ReporteService.cobros_del_periodo(db_session, admin.id_usuario, hoy, hoy, pagina=n, por_pagina=4)
        for n in (1, 2)
    ]

    assert completo["paginacion"] is None and len(completo["filas"]) == 6
    assert [len(p["filas"]) for p in paginas] == [4, 2] and paginas[0]["paginacion"]["total"] == 6
    paginado = [(f["cartera"], f["monto"], f["fecha_pago"]) for p in paginas for f in p["filas"]]
    assert paginado == [(f["cartera"], f["monto"], f["fecha_pago"]) for f in completo["filas"]]
    assert sorted(c for c, _m, _f in paginado) == ["BCV"] * 3 + ["Normal"] * 3
    for p in paginas:
        assert p["totales_por_metodo"] == {"efectivo": Decimal("120.00")}
        assert p["total_general"] == Decimal("120.00")


def test_cobros_del_periodo_paginado_filtra_por_cliente(db_session):
    admin = crear_usuario_admin(db_session)
    ana = crear_cliente(db_session, limite_credito=Decimal("100000.00"))
    beto = crear_cliente(db_session, limite_credito=Decimal("100000.00"))
    caja = _caja_abierta(db_session, admin)
    hoy = date.today()
    for cliente, monto in ((ana, "10.00"), (beto, "99.00")):
        factura = _factura_a_credito(db_session, admin, cliente, "100.00", hoy + timedelta(days=10))
        cxc = db_session.query(CuentaPorCobrar).filter_by(id_factura=factura.id_factura).one()
        PagoService.registrar_pago_cobro(
            db_session,
            id_cuenta_por_cobrar=cxc.id_cuenta_por_cobrar,
            monto=monto,
            metodo_pago="efectivo",
            id_caja=caja.id_caja,
            id_usuario=admin.id_usuario,
        )

    resultado = ReporteService.cobros_del_periodo(
        db_session, admin.id_usuario, hoy, hoy, id_cliente=ana.id_cliente, pagina=1, por_pagina=10
    )

    assert [f["monto"] for f in resultado["filas"]] == [Decimal("10.00")]
    assert resultado["total_general"] == Decimal("10.00") and resultado["paginacion"]["total"] == 1


def test_devoluciones_proveedor_paginado_cuenta_y_suma_sobre_todo_el_filtro(db_session):
    admin = crear_usuario_admin(db_session)
    proveedor = crear_proveedor(db_session)
    producto = crear_producto(db_session, cantidad_unidad=0)
    oc = CompraOCService.crear_oc(
        db_session,
        id_proveedor=proveedor.id_proveedor,
        items=[{"id_producto": producto.id_producto, "cantidad_solicitada": 10, "precio_unitario": "10.00"}],
        id_usuario=admin.id_usuario,
    )
    nr = NotaRecepcionService.crear_nota_recepcion(
        db_session,
        id_oc=oc.id_oc,
        items=[{"id_oc_detalle": oc.detalles[0].id_detalle, "cantidad_recibida": 10, "cantidad_rechazada": 3}],
        id_usuario=admin.id_usuario,
    )
    NotaRecepcionService.crear_nota_devolucion(
        db_session,
        id_nr=nr.id_nr,
        items=[{"id_producto": producto.id_producto, "cantidad_devuelta": 3}],
        motivo="Defectuoso",
        id_usuario=admin.id_usuario,
    )

    pagina = ReporteService.devoluciones_proveedor(db_session, admin.id_usuario, *_rango_hoy(), pagina=1, por_pagina=1)

    assert len(pagina["filas"]) == 1 and pagina["paginacion"]["total"] == 1
    assert pagina["total_devoluciones"] == 1 and pagina["total_cantidad"] == Decimal("3")


# --- cxc_otras, cxp_otras y proximos_vencimientos paginados ----------------------------------------------------------


def test_cxc_otras_paginado_reparte_las_filas_y_el_total_es_de_todo_el_filtro(db_session):
    admin = crear_usuario_admin(db_session)
    cliente = crear_cliente(db_session)
    caja = crear_caja(db_session)
    CajaService.abrir_caja(db_session, caja.id_caja, id_usuario=admin.id_usuario, saldo_apertura=Decimal("10000.00"))
    for i in range(5):
        OtrosMovimientosService.crear_cuenta_cobrar_otro(
            db_session,
            id_cliente=cliente.id_cliente,
            monto_total=Decimal(10 * (i + 1)),
            descripcion=f"Anticipo {i}",
            fecha_vencimiento=None,
            creado_por=admin.id_usuario,
            id_caja=caja.id_caja,
        )
    completo = ReporteService.cxc_otras(db_session, id_usuario=admin.id_usuario)

    paginas = [
        ReporteService.cxc_otras(db_session, id_usuario=admin.id_usuario, pagina=n, por_pagina=2) for n in (1, 2, 3)
    ]

    assert completo["paginacion"] is None and len(completo["filas"]) == 5
    assert [len(p["filas"]) for p in paginas] == [2, 2, 1] and paginas[0]["paginacion"]["total"] == 5
    assert _claves_de_filas(paginas, "id_cuenta") == [f["id_cuenta"] for f in completo["filas"]]
    assert all(p["total_general"] == Decimal("150.00") == completo["total_general"] for p in paginas)


def test_cxp_otras_paginado_reparte_las_filas_y_el_total_es_de_todo_el_filtro(db_session):
    admin = crear_usuario_admin(db_session)
    cuenta = crear_cuenta_bancaria(db_session)
    for monto in ("10.00", "20.00", "30.00"):
        _partida_con_movimiento(db_session, admin, cuenta, Decimal(monto))
    completo = ReporteService.cxp_otras(db_session, id_usuario=admin.id_usuario)

    paginas = [
        ReporteService.cxp_otras(db_session, id_usuario=admin.id_usuario, pagina=n, por_pagina=2) for n in (1, 2)
    ]

    assert [len(p["filas"]) for p in paginas] == [2, 1] and paginas[0]["paginacion"]["total"] == 3
    assert _claves_de_filas(paginas, "id_cuenta") == [f["id_cuenta"] for f in completo["filas"]]
    assert all(p["total_general"] == Decimal("60.00") == completo["total_general"] for p in paginas)


def test_proximos_vencimientos_paginado_reparte_las_filas_y_el_total_es_de_todo_el_filtro(db_session):
    admin = crear_usuario_admin(db_session)
    proveedor = crear_proveedor(db_session, limite_credito=Decimal("10000.00"))
    otro = crear_proveedor(db_session, limite_credito=Decimal("10000.00"))
    hoy = date.today()
    for dias, monto in ((3, "10.00"), (5, "20.00"), (9, "30.00")):
        _compra_a_credito(db_session, admin, proveedor, monto, hoy + timedelta(days=dias))
    _compra_a_credito(db_session, admin, otro, "99.00", hoy + timedelta(days=4))
    _compra_a_credito(db_session, admin, proveedor, "77.00", hoy + timedelta(days=90))  # fuera del horizonte

    paginas = [
        ReporteService.proximos_vencimientos(
            db_session, admin.id_usuario, 30, proveedor.id_proveedor, pagina=n, por_pagina=2
        )
        for n in (1, 2)
    ]

    assert [len(p["filas"]) for p in paginas] == [2, 1] and paginas[0]["paginacion"]["total"] == 3
    assert [f["saldo_pendiente"] for p in paginas for f in p["filas"]] == [
        Decimal("10.00"),
        Decimal("20.00"),
        Decimal("30.00"),
    ]  # por fecha de vencimiento
    assert all(p["total_general"] == Decimal("60.00") for p in paginas)


# -- Notas de credito de proveedor y transferencias conciliadas: lo que se aplica DESPUES del corte --------------


def _compra_vieja_con_nc_aplicada(db, admin, proveedor, total="200.00", nc="50.00", dias=20):
    """Una compra a credito de hace `dias` dias con una nota de credito de proveedor aplicada HOY."""
    hoy = date.today()
    compra = _compra_a_credito(db, admin, proveedor, total, hoy + timedelta(days=10))
    compra_db = db.query(Compra).filter_by(id_compra=compra.id_compra).one()
    compra_db.fecha_emision = datetime.combine(hoy - timedelta(days=dias), time(9, 0))
    db.commit()
    nota = NotaCreditoService._crear_nota_credito_proveedor(
        db, proveedor.id_proveedor, compra.id_compra, nc, "Ajuste", admin.id_usuario
    )
    db.commit()
    cxp = db.query(CuentaPorPagar).filter_by(id_compra=compra.id_compra).one()
    NotaCreditoService.aplicar_nota_credito_proveedor(db, nota.id_nota_credito, cxp.id_cuenta, nc, admin.id_usuario)
    return compra


def test_aging_cxp_con_corte_pasado_suma_la_nota_de_credito_aplicada_despues(db_session):
    """Lo mismo que ya hace el aging de cuentas por cobrar: una nota aplicada hoy no existia hace 2 dias, asi que a
    esa fecha la compra todavia debia los 200 (antes el reporte decia 150)."""
    admin = crear_usuario_admin(db_session)
    proveedor = crear_proveedor(db_session, limite_credito=Decimal("10000.00"))
    hoy = date.today()
    _compra_vieja_con_nc_aplicada(db_session, admin, proveedor)

    actual = ReporteService.aging_cuentas_por_pagar(db_session, admin.id_usuario, fecha_corte=hoy)
    pasado = ReporteService.aging_cuentas_por_pagar(db_session, admin.id_usuario, fecha_corte=hoy - timedelta(days=2))

    assert actual["total_general"] == Decimal("150.00")
    assert pasado["total_general"] == Decimal("200.00")


def test_el_estado_de_cuenta_de_proveedor_muestra_la_nota_aplicada_como_abono(db_session):
    """El cargo de la compra es lo que se debio ($200) y la nota un abono aparte: antes la compra salia por $150 y la
    nota no aparecia en ninguna fila (el saldo final si cuadraba porque la nota ya habia bajado el saldo)."""
    admin = crear_usuario_admin(db_session)
    proveedor = crear_proveedor(db_session, limite_credito=Decimal("10000.00"))
    _compra_vieja_con_nc_aplicada(db_session, admin, proveedor)

    reporte = ReporteService.estado_cuenta_proveedor(db_session, admin.id_usuario, proveedor.id_proveedor)

    assert [(f["tipo"], f["cargo"], f["abono"], f["saldo"]) for f in reporte["filas"]] == [
        ("Compra", Decimal("200.00"), Decimal("0.00"), Decimal("200.00")),
        ("Nota de crédito", Decimal("0.00"), Decimal("50.00"), Decimal("150.00")),
    ]
    assert reporte["saldo_final"] == Decimal("150.00")


def test_aging_cxc_con_corte_pasado_suma_la_transferencia_conciliada_despues(db_session):
    """Una transferencia conciliada baja el saldo de la factura sin ser un pago ni una nota: a una fecha anterior a la
    conciliacion la factura todavia debia los $80 (antes el reporte decia $50)."""
    from app.services.otros_movimientos import OtrosMovimientosService
    from tests.factories import crear_cuenta_bancaria
    from tests.services.test_otros_movimientos import _crear_cxc_real, _crear_partida

    admin = crear_usuario_admin(db_session)
    banco = crear_cuenta_bancaria(db_session)
    partida = _crear_partida(db_session, banco, admin, Decimal("100.00"))
    cxc, cliente, _ = _crear_cxc_real(db_session, Decimal("80.00"))
    _retroceder_factura(db_session, db_session.get(FacturaVenta, cxc.id_factura), 20)
    OtrosMovimientosService.conciliar_partida(
        db_session, partida.id_cuenta, cliente.id_cliente, cxc.id_cuenta_por_cobrar, Decimal("30.00"), admin.id_usuario
    )
    hoy = date.today()

    actual = ReporteService.aging_cuentas_por_cobrar(db_session, admin.id_usuario, fecha_corte=hoy)
    pasado = ReporteService.aging_cuentas_por_cobrar(db_session, admin.id_usuario, fecha_corte=hoy - timedelta(days=2))

    assert actual["total_general"] == Decimal("50.00")
    assert pasado["total_general"] == Decimal("80.00")


# --- ventas_bajo_precio_base --------------------------------------------------------


def _factura_bajo_precio_base(session, admin, cliente, vendedor, items):
    """Una factura con lineas a precio de lista y por debajo: la venta bajo lista exige
    motivo + autorizador 'descuentos'/'crear' (igual que en test_ventas.py)."""
    return VentaService.emitir_factura(
        session,
        id_cliente=cliente.id_cliente,
        id_usuario=admin.id_usuario,
        id_vendedor=vendedor.id_vendedor,
        condicion_pago="contado",
        pagos=pago_contado(session),
        items=items,
        motivo_descuento="Cliente frecuente",
        id_autorizador_descuento=admin.id_usuario,
    )


def test_ventas_bajo_precio_base_lista_solo_lineas_bajo_el_precio_de_lista(db_session):
    admin = crear_usuario_admin(db_session)
    vendedor = crear_vendedor(db_session)
    cliente = crear_cliente(db_session)

    prod_bajo = crear_producto(db_session, cantidad_unidad=100)
    crear_precio_producto(db_session, prod_bajo, "10.00")
    prod_lista = crear_producto(db_session, cantidad_unidad=100)
    crear_precio_producto(db_session, prod_lista, "5.00")
    prod_unidad = crear_producto(db_session, cantidad_unidad=100, cantidad_caja=Decimal("10"))
    crear_precio_producto(db_session, prod_unidad, "100.00")  # precio de lista del bulto

    _factura_bajo_precio_base(
        db_session,
        admin,
        cliente,
        vendedor,
        [
            {"id_producto": prod_bajo.id_producto, "cantidad": 2, "precio_unitario": "8.00"},
            {"id_producto": prod_lista.id_producto, "cantidad": 1, "precio_unitario": "5.00"},
            {
                "id_producto": prod_unidad.id_producto,
                "cantidad": 3,
                "precio_unitario": "9.00",
                "tipo_venta": "unidad",
            },
        ],
    )

    hoy = date.today()
    reporte = ReporteService.ventas_bajo_precio_base(
        db_session, admin.id_usuario, hoy - timedelta(days=1), hoy + timedelta(days=1)
    )

    assert len(reporte["filas"]) == 2
    por_producto = {f["cod_producto"]: f for f in reporte["filas"]}

    fila_bulto = por_producto[prod_bajo.cod_producto]
    assert fila_bulto["usuario"] == admin.nombre_usuario
    assert fila_bulto["cliente"] == cliente.nombre_razon_social
    assert fila_bulto["cantidad"] == Decimal("2")
    assert fila_bulto["precio_base"] == Decimal("10.00")
    assert fila_bulto["precio_venta"] == Decimal("8.00")
    assert fila_bulto["diferencia"] == Decimal("2.00")
    assert fila_bulto["total"] == Decimal("4.00")

    # Venta por unidad: el precio base es el del bulto / unidades de la caja (100/10 = 10.00).
    fila_unidad = por_producto[prod_unidad.cod_producto]
    assert fila_unidad["precio_base"] == Decimal("10.00")
    assert fila_unidad["precio_venta"] == Decimal("9.00")
    assert fila_unidad["diferencia"] == Decimal("1.00")
    assert fila_unidad["total"] == Decimal("3.00")

    assert reporte["total_general"] == Decimal("7.00")


def test_ventas_bajo_precio_base_filtra_por_producto_y_periodo(db_session):
    admin = crear_usuario_admin(db_session)
    vendedor = crear_vendedor(db_session)
    cliente = crear_cliente(db_session)

    prod_a = crear_producto(db_session, cantidad_unidad=100)
    crear_precio_producto(db_session, prod_a, "10.00")
    prod_b = crear_producto(db_session, cantidad_unidad=100)
    crear_precio_producto(db_session, prod_b, "20.00")

    _factura_bajo_precio_base(
        db_session,
        admin,
        cliente,
        vendedor,
        [
            {"id_producto": prod_a.id_producto, "cantidad": 1, "precio_unitario": "8.00"},
            {"id_producto": prod_b.id_producto, "cantidad": 1, "precio_unitario": "15.00"},
        ],
    )

    hoy = date.today()
    solo_a = ReporteService.ventas_bajo_precio_base(
        db_session, admin.id_usuario, hoy - timedelta(days=1), hoy, id_producto=prod_a.id_producto
    )
    assert [f["cod_producto"] for f in solo_a["filas"]] == [prod_a.cod_producto]

    fuera_de_rango = ReporteService.ventas_bajo_precio_base(
        db_session, admin.id_usuario, hoy - timedelta(days=30), hoy - timedelta(days=2)
    )
    assert fuera_de_rango["filas"] == []


# --- sell_out -----------------------------------------------------------------------


def test_sell_out_acumula_cajas_y_unidades_por_cliente_vendedor_y_tipo(db_session):
    admin = crear_usuario_admin(db_session)
    vendedor = crear_vendedor(db_session, nombre_vendedor="Vendedor Uno")
    otro_vendedor = crear_vendedor(db_session, nombre_vendedor="Vendedor Dos")
    categoria = CategoriaCliente(nombre="Minorista")
    db_session.add(categoria)
    db_session.commit()
    db_session.refresh(categoria)
    cliente = crear_cliente(
        db_session,
        direccion="Av. Principal",
        id_categoria_cliente=categoria.id_categoria_cliente,
    )
    producto = crear_producto(db_session, cantidad_unidad=1000, cantidad_caja=Decimal("10"))
    crear_precio_producto(db_session, producto, "50.00")  # base por unidad: 50/10 = 5.00

    for vendedor_venta, items in (
        (
            vendedor,
            [{"id_producto": producto.id_producto, "cantidad": 2, "precio_unitario": "50.00", "tipo_venta": "bulto"}],
        ),
        (
            vendedor,
            [{"id_producto": producto.id_producto, "cantidad": 5, "precio_unitario": "5.00", "tipo_venta": "unidad"}],
        ),
        (
            otro_vendedor,
            [{"id_producto": producto.id_producto, "cantidad": 1, "precio_unitario": "50.00", "tipo_venta": "bulto"}],
        ),
    ):
        VentaService.emitir_factura(
            db_session,
            id_cliente=cliente.id_cliente,
            id_usuario=admin.id_usuario,
            id_vendedor=vendedor_venta.id_vendedor,
            condicion_pago="contado",
            pagos=pago_contado(db_session),
            items=items,
        )

    reporte = ReporteService.sell_out(db_session, admin.id_usuario)

    # Una fila por cliente+vendedor+tipo: el mismo cliente con dos vendedores sale dos veces.
    assert len(reporte["filas"]) == 2
    por_vendedor = {f["vendedor"]: f for f in reporte["filas"]}

    fila = por_vendedor[vendedor.nombre_vendedor]
    assert fila["cliente"] == cliente.nombre_razon_social
    assert fila["rif_ci"] == cliente.identificacion_cliente
    assert fila["direccion"] == "Av. Principal"
    assert fila["tipo_cliente"] == "Minorista"
    assert fila["cantidad_cajas"] == Decimal("2")
    assert fila["cantidad_unidades"] == Decimal("5")

    assert por_vendedor[otro_vendedor.nombre_vendedor]["cantidad_cajas"] == Decimal("1")
    assert por_vendedor[otro_vendedor.nombre_vendedor]["cantidad_unidades"] == Decimal("0")
    assert reporte["total_cajas"] == Decimal("3")
    assert reporte["total_unidades"] == Decimal("5")

    solo_otro = ReporteService.sell_out(db_session, admin.id_usuario, id_vendedor=otro_vendedor.id_vendedor)
    assert len(solo_otro["filas"]) == 1
    assert solo_otro["filas"][0]["vendedor"] == otro_vendedor.nombre_vendedor

    sin_coincidencia = ReporteService.sell_out(db_session, admin.id_usuario, id_producto=999999)
    assert sin_coincidencia["filas"] == []
