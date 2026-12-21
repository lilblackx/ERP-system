"""Reportes de un vendedor sobre lo suyo: sus ventas y sus comisiones (app movil de vendedores).

Los reportes gerenciales (ReporteService) piden 'reportes'/'ver', que el rol VENDEDOR no tiene. Estos piden los permisos
de autoservicio que si tiene: 'reportes_ventas'/'ver' y 'reportes_comisiones'/'ver'. Siempre se acotan al vendedor
vinculado al usuario (Usuario.id_vendedor_usuario); un usuario sin vendedor no puede pedirlos.

Mismos criterios que ReporteService: total de una factura = base - descuento + IVA, y las ANULADA no cuentan.
"""

from datetime import date, datetime, time, timedelta
from decimal import Decimal

from sqlalchemy import case, func
from sqlalchemy.orm import Session

from app.db.models import Cliente, ComisionFactura, FacturaDetalle, FacturaVenta, Inventario
from app.services.alcance_vendedor import vendedor_propio
from app.services.permisos import require_permiso
from app.services.reportes import _TOTAL_FACTURA_SQL, _periodo_sql
from app.utils.decimal_utils import to_decimal

# Un rango de hasta este largo se grafica por dia; uno mas largo, por mes.
DIAS_MAXIMOS_POR_DIA = 62
TOP = 5
COMISIONES_LISTADAS = 100

_CERO = Decimal("0.00")


def _vendedor_del_usuario(session: Session, id_usuario: int | None) -> int:
    id_vendedor = vendedor_propio(session, id_usuario)
    if id_vendedor is None:
        raise ValueError("Este usuario no tiene un vendedor vinculado")
    return id_vendedor


def _validar_rango(fecha_desde: date, fecha_hasta: date) -> tuple[datetime, datetime]:
    if fecha_desde > fecha_hasta:
        raise ValueError("La fecha inicial no puede ser posterior a la final")
    return datetime.combine(fecha_desde, time.min), datetime.combine(fecha_hasta, time.max)


class ReporteVendedorService:
    @staticmethod
    def ventas(session: Session, id_usuario: int | None, fecha_desde: date, fecha_hasta: date) -> dict:
        """Resumen de lo que facturo el vendedor en el rango: totales, contado contra credito, la evolucion por dia o
        por mes, sus mejores clientes y productos, y el total del periodo anterior de igual largo para comparar."""
        require_permiso(session, id_usuario, "reportes_ventas", "ver")
        id_vendedor = _vendedor_del_usuario(session, id_usuario)
        desde_dt, hasta_dt = _validar_rango(fecha_desde, fecha_hasta)

        def del_vendedor(consulta, desde=desde_dt, hasta=hasta_dt):
            return consulta.filter(
                FacturaVenta.id_vendedor == id_vendedor,
                FacturaVenta.estado_factura != "ANULADA",
                FacturaVenta.fecha_emision >= desde,
                FacturaVenta.fecha_emision <= hasta,
            )

        total_sql = func.sum(_TOTAL_FACTURA_SQL)
        es_contado = FacturaVenta.condicion_pago == "contado"
        cantidad, total, contado, credito = del_vendedor(
            session.query(
                func.count(FacturaVenta.id_factura),
                total_sql,
                func.sum(case((es_contado, _TOTAL_FACTURA_SQL), else_=0)),
                func.sum(case((es_contado, 0), else_=_TOTAL_FACTURA_SQL)),
            )
        ).one()
        total = to_decimal(total)

        anuladas = (
            session.query(func.count(FacturaVenta.id_factura))
            .filter(
                FacturaVenta.id_vendedor == id_vendedor,
                FacturaVenta.estado_factura == "ANULADA",
                FacturaVenta.fecha_emision >= desde_dt,
                FacturaVenta.fecha_emision <= hasta_dt,
            )
            .scalar()
        )

        dias = (fecha_hasta - fecha_desde).days + 1
        anterior_hasta = fecha_desde - timedelta(days=1)
        anterior_desde = anterior_hasta - timedelta(days=dias - 1)
        total_anterior = del_vendedor(
            session.query(total_sql),
            datetime.combine(anterior_desde, time.min),
            datetime.combine(anterior_hasta, time.max),
        ).scalar()

        agrupacion = "dia" if dias <= DIAS_MAXIMOS_POR_DIA else "mes"
        periodo_sql = _periodo_sql(FacturaVenta.fecha_emision, agrupacion)
        serie = (
            del_vendedor(session.query(periodo_sql, func.count(FacturaVenta.id_factura), total_sql))
            .group_by(periodo_sql)
            .order_by(periodo_sql)
            .all()
        )

        clientes = (
            del_vendedor(
                session.query(Cliente.nombre_razon_social, func.count(FacturaVenta.id_factura), total_sql)
                .select_from(FacturaVenta)
                .join(Cliente, Cliente.id_cliente == FacturaVenta.id_cliente_factura)
            )
            .group_by(Cliente.id_cliente, Cliente.nombre_razon_social)
            .order_by(total_sql.desc(), Cliente.id_cliente)
            .limit(TOP)
            .all()
        )

        monto_linea = func.sum(FacturaDetalle.cantidad_producto * FacturaDetalle.precio_unitario)
        productos = (
            del_vendedor(
                session.query(
                    Inventario.nombre_producto,
                    func.count(func.distinct(FacturaVenta.id_factura)),
                    monto_linea,
                )
                .select_from(FacturaDetalle)
                .join(FacturaVenta, FacturaVenta.id_factura == FacturaDetalle.id_factura)
                .join(Inventario, Inventario.id_producto == FacturaDetalle.id_producto_factura)
            )
            .group_by(Inventario.id_producto, Inventario.nombre_producto)
            .order_by(monto_linea.desc(), Inventario.id_producto)
            .limit(TOP)
            .all()
        )

        return {
            "fecha_desde": fecha_desde,
            "fecha_hasta": fecha_hasta,
            "agrupacion": agrupacion,
            "total": total,
            "facturas": int(cantidad or 0),
            "ticket_promedio": (total / cantidad).quantize(Decimal("0.01")) if cantidad else _CERO,
            "contado": to_decimal(contado),
            "credito": to_decimal(credito),
            "anuladas": int(anuladas or 0),
            "total_periodo_anterior": to_decimal(total_anterior),
            "serie": [
                {"periodo": periodo, "facturas": facturas, "total": to_decimal(monto)}
                for periodo, facturas, monto in serie
            ],
            "clientes": [
                {"cliente": nombre, "facturas": facturas, "total": to_decimal(monto)}
                for nombre, facturas, monto in clientes
            ],
            "productos": [
                {"producto": nombre, "facturas": facturas, "total": to_decimal(monto)}
                for nombre, facturas, monto in productos
            ],
        }

    @staticmethod
    def comisiones(session: Session, id_usuario: int | None, fecha_desde: date, fecha_hasta: date) -> dict:
        """Comisiones del vendedor generadas en el rango, por estado, y su detalle por factura. Ademas, el saldo de hoy
        sin importar el rango: lo liberado que aun no le pagan y lo que espera a que el cliente pague.

        Estados (ver migrations/0045): 'pendiente' = el cliente aun no paga la factura; 'liberada' = el cliente pago y
        la comision esta por pagarse al vendedor; 'pagada' = ya se le pago."""
        require_permiso(session, id_usuario, "reportes_comisiones", "ver")
        id_vendedor = _vendedor_del_usuario(session, id_usuario)
        desde_dt, hasta_dt = _validar_rango(fecha_desde, fecha_hasta)

        monto = func.coalesce(ComisionFactura.monto_comision, 0)

        def por_estado(consulta):
            return consulta.with_entities(
                func.sum(case((ComisionFactura.estado_pago == "pendiente", monto), else_=0)),
                func.sum(case((ComisionFactura.estado_pago == "liberada", monto), else_=0)),
                func.sum(case((ComisionFactura.estado_pago == "pagada", monto), else_=0)),
            ).one()

        propias = session.query(ComisionFactura).filter(
            ComisionFactura.id_vendedor == id_vendedor,
            ComisionFactura.monto_comision > 0,
        )
        del_rango = propias.filter(
            ComisionFactura.fecha_calculo >= desde_dt,
            ComisionFactura.fecha_calculo <= hasta_dt,
        )
        pendiente, liberada, pagada = (to_decimal(valor) for valor in por_estado(del_rango))
        saldo_pendiente, saldo_liberada, _ = (to_decimal(valor) for valor in por_estado(propias))

        suma_factura = func.sum(monto)
        facturas = (
            del_rango.join(FacturaDetalle, FacturaDetalle.id_factura_detalle == ComisionFactura.id_factura_detalle)
            .join(FacturaVenta, FacturaVenta.id_factura == FacturaDetalle.id_factura)
            .join(Cliente, Cliente.id_cliente == FacturaVenta.id_cliente_factura)
            .with_entities(
                FacturaVenta.id_factura,
                FacturaVenta.numero_factura,
                FacturaVenta.fecha_emision,
                Cliente.nombre_razon_social,
                ComisionFactura.estado_pago,
                suma_factura,
            )
            .group_by(
                FacturaVenta.id_factura,
                FacturaVenta.numero_factura,
                FacturaVenta.fecha_emision,
                Cliente.nombre_razon_social,
                ComisionFactura.estado_pago,
            )
            .order_by(FacturaVenta.fecha_emision.desc(), FacturaVenta.id_factura.desc())
            .limit(COMISIONES_LISTADAS)
            .all()
        )

        return {
            "fecha_desde": fecha_desde,
            "fecha_hasta": fecha_hasta,
            "total": pendiente + liberada + pagada,
            "pendiente": pendiente,
            "liberada": liberada,
            "pagada": pagada,
            "saldo_por_cobrar": saldo_liberada,
            "saldo_en_espera": saldo_pendiente,
            "facturas": [
                {
                    "id_factura": id_factura,
                    "numero": numero,
                    "fecha": fecha,
                    "cliente": cliente,
                    "estado": estado,
                    "monto": to_decimal(suma),
                }
                for id_factura, numero, fecha, cliente, estado, suma in facturas
            ],
        }
