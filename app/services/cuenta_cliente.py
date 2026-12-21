"""Cuentas por cobrar abiertas de un cliente, para el vendedor que le toma el pedido (app movil).

Las mismas cuentas que miran los controles de `emitir_factura` (limite de credito y facturas vencidas): normales y BCV.
Una factura BCV deja su cuenta normal en saldo 0, asi que filtrar por saldo > 0 evita contarla dos veces. Un usuario
vendedor solo ve a sus clientes.
"""

from datetime import date
from decimal import Decimal

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.db.models import Cliente, CuentaPorCobrar, CuentaPorCobrarBCV, FacturaVenta
from app.services.alcance_vendedor import vendedor_propio
from app.services.permisos import PermisoDenegadoError, require_permiso

_ABIERTAS = ("pendiente", "parcial", "vencida")
_CERO = Decimal("0.00")


def cuenta_de_cliente(session: Session, id_cliente: int, id_usuario: int | None) -> dict:
    """{cliente, deuda, limite, disponible, vencidas, cuentas}. `disponible` es lo que queda del limite de credito."""
    require_permiso(session, id_usuario, "clientes", "ver")
    require_permiso(session, id_usuario, "ventas", "ver")
    cliente = session.get(Cliente, id_cliente)
    if cliente is None:
        raise ValueError("Cliente no encontrado")
    propio = vendedor_propio(session, id_usuario)
    if propio is not None and cliente.vendedor_cliente != propio:
        raise PermisoDenegadoError("Este cliente es de otro vendedor.")

    hoy = date.today()
    cuentas = []
    for modelo in (CuentaPorCobrar, CuentaPorCobrarBCV):
        filas = (
            session.query(modelo, FacturaVenta)
            .join(FacturaVenta, FacturaVenta.id_factura == modelo.id_factura)
            .filter(
                FacturaVenta.id_cliente_factura == id_cliente,
                modelo.estado.in_(_ABIERTAS),
                modelo.saldo_pendiente > 0,
            )
            .all()
        )
        cuentas.extend(
            {
                "id_factura": factura.id_factura,
                "numero": factura.numero_factura,
                "fecha_emision": factura.fecha_emision,
                "fecha_vencimiento": cuenta.fecha_vencimiento,
                "saldo": cuenta.saldo_pendiente,
                "vencida": cuenta.fecha_vencimiento is not None and cuenta.fecha_vencimiento < hoy,
            }
            for cuenta, factura in filas
        )
    cuentas.sort(key=lambda c: (c["fecha_vencimiento"] or date.max, c["id_factura"]))

    deuda = sum((c["saldo"] for c in cuentas), _CERO)
    limite = cliente.limite_credito or _CERO
    return {
        "cliente": cliente,
        "deuda": deuda,
        "limite": limite,
        "disponible": max(limite - deuda, _CERO),
        "vencidas": sum(1 for c in cuentas if c["vencida"]),
        "cuentas": cuentas,
    }


def cartera_vencida(session: Session, id_vendedor: int) -> tuple[int, Decimal]:
    """(cuantas facturas vencidas, cuanto suman) entre los clientes asignados al vendedor."""
    cuantas, total = 0, _CERO
    for modelo in (CuentaPorCobrar, CuentaPorCobrarBCV):
        n, saldo = (
            session.query(func.count(), func.coalesce(func.sum(modelo.saldo_pendiente), 0))
            .select_from(modelo)
            .join(FacturaVenta, FacturaVenta.id_factura == modelo.id_factura)
            .join(Cliente, Cliente.id_cliente == FacturaVenta.id_cliente_factura)
            .filter(
                Cliente.vendedor_cliente == id_vendedor,
                modelo.estado.in_(_ABIERTAS),
                modelo.saldo_pendiente > 0,
                modelo.fecha_vencimiento < date.today(),
            )
            .one()
        )
        cuantas += n
        total += Decimal(str(saldo))
    return cuantas, total
