"""Aviso de referencia bancaria repetida al registrar un cobro de cliente.

Cuando el usuario digita en el campo Referencia un valor que ya tiene un pago
registrado (cartera normal o BCV, cualquier banco), se le muestra una ventana con
los datos de ese pago anterior -- monto, cliente, fecha y banco -- para que pueda
detectar un cobro duplicado o un error de digitacion antes de confirmar. No bloquea:
el usuario decide si registra igual (referencias reutilizadas legitimamente existen,
p. ej. una misma transferencia que cubre varias facturas en abonos distintos).
"""

import logging
from decimal import Decimal

from app.services.pagos import PagoService
from app.ui.confirmacion import Resumen, Tabla, confirmar_operacion

logger = logging.getLogger(__name__)

_METODOS = {
    "efectivo": "Efectivo",
    "transferencia": "Transferencia",
    "zelle": "Zelle",
    "usdt": "USDT",
    "binance": "Binance",
    "pago_movil": "Pago móvil",
    "punto_de_venta": "Punto de venta",
}


def _formatear_monto(fila: dict) -> str:
    """El monto como se recibio: en la moneda original si la hubo (Bs en pagos VES,
    USD en Zelle/USDT), si no el equivalente en dolares."""
    moneda = fila.get("moneda") or "USD"
    origen = fila.get("monto_moneda_origen")
    if moneda != "USD" and origen is not None:
        if moneda in ("VES", "BS", "BOLIVARES"):
            return f"Bs {Decimal(origen):,.2f}"
        return f"{moneda} {Decimal(origen):,.2f}"
    return f"${Decimal(fila['monto']):,.2f}"


def advertir_referencia_duplicada(parent, session, referencia) -> bool:
    """True si se puede seguir con el registro (sin coincidencias o el usuario
    confirmo); False si el usuario cancelo tras ver el aviso."""
    try:
        pagos = PagoService.buscar_pagos_por_referencia(session, referencia)
    except Exception:
        # El aviso es una ayuda, no una validacion: si la busqueda falla no se
        # bloquea el cobro por ella.
        logger.exception("No se pudo verificar la referencia duplicada")
        return True
    if not pagos:
        return True

    filas = []
    for pago in pagos:
        fecha = pago["fecha"].strftime("%d/%m/%Y %H:%M") if pago["fecha"] else ""
        metodo = _METODOS.get(pago["metodo"] or "", pago["metodo"] or "")
        detalle = f"{pago['banco']} · {metodo} ({pago['cartera']})"
        filas.append((f"{pago['cliente']}\n{detalle}", fecha, _formatear_monto(pago)))
    return confirmar_operacion(
        parent,
        Resumen(
            "Referencia ya registrada",
            "Registrar de todos modos",
            subtitulo=f'Referencia "{(referencia or "").strip()}" · ya está en {len(pagos)} pago(s)',
            icono="fa5s.copy",
            mensaje="¿Desea registrar el pago de todos modos?",
            tabla=Tabla(("Pago anterior", "Fecha", "Monto"), filas, que="pagos"),
            aviso="Revise que no sea un cobro duplicado o un error al escribir la referencia.",
        ),
    )
