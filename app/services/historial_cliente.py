"""Servicio para obtener el historial de facturas y pagos de un cliente."""

from datetime import datetime
from decimal import Decimal
from typing import Literal, NotRequired, TypedDict

from sqlalchemy.orm import Session, joinedload

from app.db.models import (
    Cliente,
    ConciliacionPartida,
    CuentaBancaria,
    CuentaPorCobrar,
    CuentaPorCobrarBCV,
    DevolucionNotaCredito,
    FacturaVenta,
    NotaCreditoCliente,
    PagoCobro,
    PagoCobroBCV,
)
from app.services.alcance_vendedor import vendedor_propio
from app.services.notas_credito import consultar_aplicaciones_cliente, describir_aplicacion
from app.services.permisos import PermisoDenegadoError, require_permiso


class HistorialItem(TypedDict):
    """Representa un item del historial del cliente.

    Las cifras salen de la misma cuenta que el estado de cuenta del reporte (`ReporteService.estado_cuenta_cliente`),
    que es la fuente de la verdad: lo cargado y lo abonado de cada factura, y por lo tanto el saldo, son los mismos.
    `aplicacion_nota_credito` es una nota de credito ya aplicada a una factura: un abono que resta del saldo como un
    pago, pero que no es dinero cobrado (no cuenta en el total pagado)."""

    tipo_transaccion: Literal["factura", "pago", "nota_credito", "devolucion_nota_credito", "aplicacion_nota_credito"]
    id_cuenta: int | None
    id_factura: int | None
    id_pago: int | None
    id_nota_credito: int | None
    numero_factura: str
    fecha: str
    fecha_vencimiento: str | None
    monto: Decimal
    estado_factura: str | None
    condicion_pago: str | None
    dias_credito: int | None
    observaciones: str | None
    metodo_pago: str | None
    monto_vuelto: Decimal
    metodo_vuelto: str | None
    saldo_corrido: Decimal
    # Solo en las filas de factura: lo abonado a esa factura (pagos, transferencias conciliadas y notas de credito
    # aplicadas) y lo que queda (monto - abonado, la misma cuenta del saldo corrido). Las demas filas llevan 0: el
    # historial puede mostrarse SIN las filas de abono y asi se sigue viendo cuanto se pago de cada factura.
    monto_pagado: Decimal
    saldo_factura: Decimal
    # Solo en las filas de factura: si su deuda va en la cartera BCV (define que saldo a favor se le puede aplicar).
    es_bcv: NotRequired[bool]
    # Solo en las filas de pago: clave que identifica el abono completo (las filas de un
    # pago general comparten estos datos) y el detalle en Bs/tasa/banco para poder
    # mostrar el pago agrupado como un solo monto en la vista "Solo pagos".
    grupo_abono: NotRequired[tuple | None]
    # Instante exacto del movimiento: con el se arma la linea de tiempo de "Todos los movimientos".
    momento: NotRequired[datetime | None]
    monto_bolivares: NotRequired[Decimal | None]
    tasa_cambio: NotRequired[Decimal | None]
    banco: NotRequired[str | None]
    moneda_cuenta: NotRequired[str | None]


# Vistas del historial: que filas se muestran (y se exportan). Por defecto se ocultan los abonos: el
# detalle de cada pago esta en "Solo pagos" o en "Todos los movimientos".
VISTA_FACTURAS = "facturas"
VISTA_TODOS = "todos"
VISTA_PAGOS = "pagos"
ETIQUETAS_VISTA = {
    VISTA_FACTURAS: "Facturas y notas de crédito",
    VISTA_TODOS: "Todos los movimientos",
    VISTA_PAGOS: "Solo pagos",
}


def filtrar_historial(historial: list[HistorialItem], vista: str) -> list[HistorialItem]:
    """Filas del historial que corresponden a `vista`. No toca los datos ni los saldos: el saldo corrido de
    cada factura ya incluye sus abonos, se vean o no."""
    if vista == VISTA_TODOS:
        return list(historial)
    if vista == VISTA_FACTURAS:
        return [item for item in historial if item["tipo_transaccion"] != "pago"]
    if vista == VISTA_PAGOS:
        return [item for item in historial if item["tipo_transaccion"] == "pago"]
    raise ValueError(f"Vista de historial desconocida: {vista!r}")


def monto_para_vista(item: HistorialItem, vista: str) -> Decimal:
    """Monto tal como se muestra: los abonos se guardan en negativo (restan del saldo), pero en la vista
    "Solo pagos" son pagos y se muestran en positivo. En el resto de vistas se conserva el signo."""
    if vista == VISTA_PAGOS and item["tipo_transaccion"] == "pago":
        return -item["monto"]
    return item["monto"]


def total_pagado(historial: list[HistorialItem]) -> Decimal:
    """Suma de todos los abonos del historial (en positivo)."""
    return sum((-item["monto"] for item in historial if item["tipo_transaccion"] == "pago"), Decimal("0.00"))


def agrupar_pagos_solidos(items: list[HistorialItem]) -> list[HistorialItem]:
    """Fusiona en una sola fila los pagos que pertenecen al mismo abono.

    Un abono general crea un PagoCobro/PagoCobroBCV por cada factura afectada (el saldo
    de cada una se descuenta por separado), pero para el usuario es UN solo pago: las
    filas comparten `grupo_abono` (fecha, metodo, moneda, cuenta destino, tasa y
    referencia). La fila fusionada suma los montos y recompone la observacion con el
    total en Bs; las filas sin grupo (pagos individuales, transferencias conciliadas)
    quedan igual."""
    grupos: dict[tuple, list[int]] = {}
    for idx, item in enumerate(items):
        clave = item.get("grupo_abono")
        if item["tipo_transaccion"] == "pago" and clave is not None:
            grupos.setdefault(clave, []).append(idx)
    # Solo se fusionan los grupos con mas de una fila: un pago a una sola factura se
    # muestra como siempre (con su numero de factura y su detalle).
    fusionar = {idx for indices in grupos.values() if len(indices) > 1 for idx in indices}
    if not fusionar:
        return list(items)

    resultado: list[HistorialItem] = []
    idx_grupo: dict[int, HistorialItem] = {}
    for idx, item in enumerate(items):
        if idx not in fusionar:
            resultado.append(item)
            continue
        clave = item["grupo_abono"]
        if clave not in idx_grupo:
            fusionado = dict(item)
            fusionado["id_pago"] = None
            # Igual que el estado de cuenta del reporte: solo es "Varios" si el abono reparte el dinero entre
            # facturas distintas; varias lineas de pago de UNA misma factura conservan su numero.
            facturas_del_grupo = {items[i]["id_factura"] for i in grupos[clave]}
            if len(facturas_del_grupo) > 1:
                fusionado["numero_factura"] = "Varios"
                fusionado["id_factura"] = None  # abarca varias facturas: el detalle es por abono
                fusionado["id_cuenta"] = None
            idx_grupo[clave] = fusionado
            resultado.append(fusionado)
            continue
        grupo = idx_grupo[clave]
        grupo["monto"] += item["monto"]  # ambos negativos: la suma agranda el abono
        bs_previos = grupo.get("monto_bolivares")
        bs_nuevos = item.get("monto_bolivares")
        if bs_previos is not None or bs_nuevos is not None:
            grupo["monto_bolivares"] = (bs_previos or Decimal("0")) + (bs_nuevos or Decimal("0"))
        observaciones = []
        # En una cuenta en dolares el pago ya se recibio en USD: no hay equivalente en
        # Bs que mostrar, solo el banco destino.
        if grupo.get("moneda_cuenta") != "USD":
            monto_bs = grupo.get("monto_bolivares")
            if monto_bs:
                observaciones.append(f"Bs. {monto_bs:,.2f}")
            tasa = grupo.get("tasa_cambio")
            if tasa:
                observaciones.append(f"{tasa:,.2f}")
        if grupo.get("banco"):
            observaciones.append(grupo["banco"])
        grupo["observaciones"] = " - ".join(observaciones) if observaciones else grupo.get("observaciones")
    return resultado


def _exigir_acceso_al_cliente(session: Session, id_cliente: int, id_usuario: int | None) -> None:
    """Quien puede ver el historial de un cliente: `clientes:ver` (lo mismo que hace falta para llegar al boton desde
    el panel de Clientes) y, si es un usuario vendedor, solo el de los clientes que tiene asignados. Se exige AQUI, en
    el servicio, no solo en la pantalla: el historial trae facturas, pagos y saldos, y antes cualquier llamada directa
    lo devolvia sin pedir nada (el estado de cuenta del reporte si pide permiso y bloquea a los vendedores)."""
    require_permiso(session, id_usuario, "clientes", "ver")
    propio = vendedor_propio(session, id_usuario)
    if propio is None:
        return
    asignado = session.query(Cliente.vendedor_cliente).filter(Cliente.id_cliente == id_cliente).scalar()
    if asignado != propio:
        raise PermisoDenegadoError("Ese cliente no esta asignado a tu usuario: solo ves el historial de los tuyos.")


def _cargo_de_la_factura(
    factura: FacturaVenta,
    cuenta: CuentaPorCobrar | None,
    cuenta_bcv: CuentaPorCobrarBCV | None,
    pagos: Decimal,
    pagos_bcv: Decimal,
    conciliado: Decimal,
    nc_aplicado: Decimal,
) -> Decimal:
    """Cargo original de la factura, calculado como el estado de cuenta del reporte.

    La cuenta por cobrar no guarda el monto original, solo el saldo que va quedando: el cargo es ese saldo mas todo lo
    ya abonado (pagos, transferencias conciliadas y notas de credito aplicadas). Asi una factura anulada, que queda con
    el total en cero al borrarse sus lineas, conserva lo que ya se habia cobrado y su cargo cuadra con sus abonos. Una
    factura con cuenta BCV carga su monto por esa cuenta y su cuenta normal queda en cero. Sin ninguna cuenta (no
    deberia ocurrir) se usa el total de la factura."""
    if cuenta is None and cuenta_bcv is None:
        return factura.total_venta - (factura.monto_descuento or 0) + (factura.monto_iva or 0)
    cargo = Decimal("0.00")
    if cuenta is not None:
        cargo += cuenta.saldo_pendiente + pagos + conciliado + nc_aplicado
    if cuenta_bcv is not None:
        cargo += cuenta_bcv.saldo_pendiente + pagos_bcv
    return cargo


def _describir_saldo_a_favor(nota: NotaCreditoCliente, numero_por_factura: dict) -> str:
    """De donde salio el dinero que quedo a favor y cuanto queda sin usar."""
    if nota.fecha_pago_origen is not None:
        origen = "Pago por encima de la deuda"
    elif nota.id_factura_origen in numero_por_factura:
        origen = f"De la factura {numero_por_factura[nota.id_factura_origen]}"
    else:
        origen = "Nota de crédito"
    motivo = (nota.motivo or "").strip()
    partes = [origen, motivo, f"Disponible ${nota.saldo_disponible:,.2f}"]
    return " - ".join(parte for parte in partes if parte)


def obtener_historial_cliente(session: Session, id_cliente: int, id_usuario: int | None) -> list[HistorialItem]:
    """
    Obtiene el historial de facturas, pagos y notas de crédito de un cliente.

    Las transacciones se agrupan por factura: cada factura se muestra con sus
    pagos asociados. El saldo corrido se calcula acumulativamente por factura.
    Las notas de crédito disponibles se muestran como saldo a favor.

    Args:
        session: Sesión de SQLAlchemy
        id_cliente: ID del cliente
        id_usuario: quien lo pide: necesita `clientes:ver` y, si es vendedor, el cliente debe ser suyo

    Returns:
        Lista de items del historial con transacciones agrupadas por factura
    """
    _exigir_acceso_al_cliente(session, id_cliente, id_usuario)
    # Obtener facturas del cliente con sus cuentas por cobrar
    facturas = (
        session.query(FacturaVenta)
        .options(joinedload(FacturaVenta.cliente))
        .filter(FacturaVenta.id_cliente_factura == id_cliente)
        .order_by(FacturaVenta.fecha_emision.desc())
        .all()
    )

    # Obtener todos los pagos del cliente a través de sus cuentas por cobrar
    pagos = (
        session.query(PagoCobro)
        .join(
            CuentaPorCobrar,
            PagoCobro.id_cuenta_por_cobrar == CuentaPorCobrar.id_cuenta_por_cobrar,
        )
        .join(FacturaVenta, CuentaPorCobrar.id_factura == FacturaVenta.id_factura)
        .filter(FacturaVenta.id_cliente_factura == id_cliente)
        .options(
            joinedload(PagoCobro.cuenta_bancaria).joinedload(CuentaBancaria.banco),
            joinedload(PagoCobro.caja),
            joinedload(PagoCobro.cuenta_por_cobrar).joinedload(CuentaPorCobrar.factura),
            joinedload(PagoCobro.tasa),
        )
        .order_by(PagoCobro.fecha_pago.desc())
        .all()
    )

    # Pagos de las cuentas por cobrar BCV (tabla aparte, ver migrations/0078): sin esto, un
    # abono a una factura con porcentaje BCV no aparecia en el historial.
    pagos_bcv = (
        session.query(PagoCobroBCV)
        .join(
            CuentaPorCobrarBCV,
            PagoCobroBCV.id_cuenta_por_cobrar == CuentaPorCobrarBCV.id_cuenta_por_cobrar,
        )
        .join(FacturaVenta, CuentaPorCobrarBCV.id_factura == FacturaVenta.id_factura)
        .filter(FacturaVenta.id_cliente_factura == id_cliente)
        .options(
            joinedload(PagoCobroBCV.cuenta_bancaria).joinedload(CuentaBancaria.banco),
            joinedload(PagoCobroBCV.cuenta_por_cobrar),
        )
        .all()
    )

    # Transferencias sin identificar que se aplicaron a facturas de este cliente (migrations/
    # 0090): son abonos reales y, sin esto, no aparecian en el historial -- la factura bajaba
    # de saldo sin ningun movimiento que lo explicara.
    conciliaciones = (
        session.query(ConciliacionPartida)
        .join(CuentaPorCobrar, ConciliacionPartida.id_cuenta_por_cobrar == CuentaPorCobrar.id_cuenta_por_cobrar)
        .join(FacturaVenta, CuentaPorCobrar.id_factura == FacturaVenta.id_factura)
        .filter(FacturaVenta.id_cliente_factura == id_cliente)
        .options(joinedload(ConciliacionPartida.partida), joinedload(ConciliacionPartida.cuenta_por_cobrar))
        .all()
    )
    conciliaciones_por_factura: dict[int, list[ConciliacionPartida]] = {}
    for conciliacion in conciliaciones:
        conciliaciones_por_factura.setdefault(conciliacion.cuenta_por_cobrar.id_factura, []).append(conciliacion)

    # Notas de credito YA aplicadas a facturas de este cliente (el estado de cuenta las muestra como abono): aplicar una
    # nota no crea un pago, solo baja el saldo de la cuenta y deja constancia en Auditoria, de donde se leen.
    nc_aplicadas_por_factura: dict[int, list[dict]] = {}
    for aplicacion in consultar_aplicaciones_cliente(
        session, ids_factura={f.id_factura for f in facturas}, incluir_revertidas=True
    ):
        nc_aplicadas_por_factura.setdefault(aplicacion["id_factura"], []).append(aplicacion)

    # Todas las notas de credito del cliente, tambien las ya usadas: cada una marca el momento en que ese dinero
    # quedo a favor.
    notas_credito = (
        session.query(NotaCreditoCliente)
        .filter(NotaCreditoCliente.id_cliente == id_cliente)
        .order_by(NotaCreditoCliente.fecha_creacion.desc())
        .all()
    )
    numero_por_factura = {f.id_factura: f.numero_factura for f in facturas}

    # Lo devuelto en dinero de cada nota (migrations/0106). No se deduce de monto - saldo: ahi tambien entra lo
    # aplicado a facturas. Y una nota devuelta a la que le vuelve saldo (factura anulada) sigue teniendo su devolucion.
    devoluciones_por_nota: dict[int, list[DevolucionNotaCredito]] = {}
    for devolucion in (
        session.query(DevolucionNotaCredito)
        .join(NotaCreditoCliente, NotaCreditoCliente.id_nota_credito == DevolucionNotaCredito.id_nota_credito)
        .filter(NotaCreditoCliente.id_cliente == id_cliente)
        .order_by(DevolucionNotaCredito.id_devolucion)
        .all()
    ):
        devoluciones_por_nota.setdefault(devolucion.id_nota_credito, []).append(devolucion)

    # Obtener notas de crédito devueltas del cliente
    notas_devueltas = (
        session.query(NotaCreditoCliente)
        .filter(NotaCreditoCliente.id_cliente == id_cliente)
        .filter(
            (NotaCreditoCliente.estado == "devuelta")
            | NotaCreditoCliente.id_nota_credito.in_(
                session.query(DevolucionNotaCredito.id_nota_credito).scalar_subquery()
            )
        )
        .order_by(NotaCreditoCliente.fecha_creacion.desc())
        .all()
    )

    # Agrupar pagos por factura (normales y BCV juntos, el más reciente primero)
    pagos_por_factura: dict[int, list] = {}
    for pago in [*pagos, *pagos_bcv]:
        cxc = pago.cuenta_por_cobrar
        if cxc and cxc.id_factura:
            pagos_por_factura.setdefault(cxc.id_factura, []).append(pago)
    for lista in pagos_por_factura.values():
        lista.sort(key=lambda p: p.fecha_pago, reverse=True)

    # Construir historial agrupado por factura
    historial: list[HistorialItem] = []

    # Calcular saldo corrido acumulativo
    saldo_corrido_acumulado = Decimal("0.00")

    # Ordenar facturas por fecha de emisión ascendente para calcular saldo corrido
    facturas_ordenadas = sorted(facturas, key=lambda f: f.fecha_emision or datetime.min)

    # La cuenta por cobrar de cada factura, todas en UNA consulta (antes se consultaba dentro del bucle, una por
    # factura: un cliente con 3 000 facturas hacia 3 000 consultas y el historial tardaba segundos). Si una factura
    # tuviera mas de una cuenta se usa la primera, igual que antes.
    cxc_por_factura: dict[int, CuentaPorCobrar] = {}
    for cuenta in (
        session.query(CuentaPorCobrar)
        .join(FacturaVenta, CuentaPorCobrar.id_factura == FacturaVenta.id_factura)
        .filter(FacturaVenta.id_cliente_factura == id_cliente)
        .order_by(CuentaPorCobrar.id_cuenta_por_cobrar)
        .all()
    ):
        cxc_por_factura.setdefault(cuenta.id_factura, cuenta)
    # Lo mismo con la cuenta BCV de cada factura (la deuda de una factura con porcentaje BCV vive ahi).
    cxc_bcv_por_factura: dict[int, CuentaPorCobrarBCV] = {}
    for cuenta_bcv in (
        session.query(CuentaPorCobrarBCV)
        .join(FacturaVenta, CuentaPorCobrarBCV.id_factura == FacturaVenta.id_factura)
        .filter(FacturaVenta.id_cliente_factura == id_cliente)
        .order_by(CuentaPorCobrarBCV.id_cuenta_por_cobrar)
        .all()
    ):
        cxc_bcv_por_factura.setdefault(cuenta_bcv.id_factura, cuenta_bcv)

    for factura in facturas_ordenadas:
        cxc = cxc_por_factura.get(factura.id_factura)
        fecha_emision_str = factura.fecha_emision.strftime("%Y-%m-%d %H:%M") if factura.fecha_emision else ""
        fecha_vencimiento_str = factura.fecha_vencimiento.strftime("%Y-%m-%d") if factura.fecha_vencimiento else None

        # Lo cargado y lo abonado salen igual que en el estado de cuenta del reporte (ver _cargo_de_la_factura): el
        # saldo de la factura es lo que de verdad le queda a su cuenta, con todos sus abonos.
        pagos_de_factura = pagos_por_factura.get(factura.id_factura, [])
        pagos_normales = sum((p.monto for p in pagos_de_factura if isinstance(p, PagoCobro)), Decimal("0.00"))
        pagos_bcv_factura = sum((p.monto for p in pagos_de_factura if isinstance(p, PagoCobroBCV)), Decimal("0.00"))
        conciliado = sum((c.monto for c in conciliaciones_por_factura.get(factura.id_factura, [])), Decimal("0.00"))
        notas_aplicadas = nc_aplicadas_por_factura.get(factura.id_factura, [])
        # Las revertidas (factura anulada) se listan como constancia, pero ya no abonan nada.
        nc_aplicado = sum((a["monto"] for a in notas_aplicadas if a["fecha_reversion"] is None), Decimal("0.00"))

        monto_factura = _cargo_de_la_factura(
            factura,
            cxc,
            cxc_bcv_por_factura.get(factura.id_factura),
            pagos_normales,
            pagos_bcv_factura,
            conciliado,
            nc_aplicado,
        )
        pagos_aplicados = pagos_normales + pagos_bcv_factura + conciliado + nc_aplicado  # todo lo abonado

        # Saldo corrido: lo que queda por cobrar de las facturas hasta esta, la mas antigua primero.
        saldo_corrido = saldo_corrido_acumulado + monto_factura - pagos_aplicados
        saldo_corrido_acumulado = saldo_corrido

        # Agregar la factura
        item_factura: HistorialItem = {
            "tipo_transaccion": "factura",
            "es_bcv": factura.id_factura in cxc_bcv_por_factura,
            "id_cuenta": cxc.id_cuenta_por_cobrar if cxc else None,
            "id_factura": factura.id_factura,
            "id_pago": None,
            "id_nota_credito": None,
            "numero_factura": factura.numero_factura or "",
            "fecha": fecha_emision_str,
            "fecha_vencimiento": fecha_vencimiento_str,
            # Lo que paga el cliente (subtotal - descuento + IVA), igual que el saldo de la cuenta
            # por cobrar. total_venta es solo el subtotal de las lineas: con IVA o descuento el
            # monto de la fila no cuadraba con su saldo (ni con el listado de Facturacion).
            "monto": monto_factura,
            "estado_factura": factura.estado_factura or "EMITIDA",
            "condicion_pago": factura.condicion_pago or "",
            "dias_credito": factura.dias_credito_aplicados,
            "observaciones": factura.observaciones_factura,
            "metodo_pago": None,
            "monto_vuelto": factura.monto_vuelto,
            "metodo_vuelto": factura.metodo_vuelto,
            "saldo_corrido": saldo_corrido,
            "monto_pagado": pagos_aplicados,
            "saldo_factura": monto_factura - pagos_aplicados,
            "momento": factura.fecha_emision,
        }
        historial.append(item_factura)

        # Agregar los pagos de esta factura
        if factura.id_factura in pagos_por_factura:
            for pago in pagos_por_factura[factura.id_factura]:
                fecha_pago_str = pago.fecha_pago.strftime("%Y-%m-%d %H:%M") if pago.fecha_pago else ""
                cxc_pago = pago.cuenta_por_cobrar

                # Construir observaciones con bolivares, tasa y banco
                observaciones = ""

                # Usar campos directos monto_bolivares y tasa_cambio
                monto_bs = pago.monto_bolivares or pago.monto_moneda_origen
                tasa = pago.tasa_cambio

                # Agregar banco si existe
                nombre_banco = ""
                moneda_cuenta = None
                if pago.cuenta_bancaria:
                    banco = pago.cuenta_bancaria.banco
                    nombre_banco = banco.nombre_banco if banco else ""
                    moneda_cuenta = pago.cuenta_bancaria.moneda

                if moneda_cuenta == "USD":
                    # Pago a cuenta en dolares: se recibio en USD, no hay equivalente
                    # en Bs -- la descripcion lleva solo el banco destino.
                    observaciones = nombre_banco
                else:
                    if monto_bs and tasa:
                        observaciones = f"Bs. {monto_bs:,.2f} - {tasa:,.2f}"
                    elif monto_bs:
                        observaciones = f"Bs. {monto_bs:,.2f}"
                    if nombre_banco:
                        observaciones = f"{observaciones} - {nombre_banco}" if observaciones else nombre_banco

                id_pago = pago.id_pago_cobro_bcv if isinstance(pago, PagoCobroBCV) else pago.id_pago_cobro
                item_pago: HistorialItem = {
                    "tipo_transaccion": "pago",
                    "id_cuenta": cxc_pago.id_cuenta_por_cobrar if cxc_pago else None,
                    "id_factura": factura.id_factura,
                    "id_pago": id_pago,
                    "id_nota_credito": None,
                    "numero_factura": factura.numero_factura or "",
                    "fecha": fecha_pago_str,
                    "fecha_vencimiento": None,
                    "monto": -pago.monto,  # Negativo para restar del saldo
                    "estado_factura": None,
                    "condicion_pago": None,
                    "dias_credito": None,
                    "observaciones": observaciones,
                    "metodo_pago": pago.metodo_pago,
                    "monto_vuelto": Decimal("0.00"),
                    "metodo_vuelto": None,
                    "saldo_corrido": Decimal("0.00"),  # No aplica para pagos individuales
                    "monto_pagado": Decimal("0.00"),
                    "saldo_factura": Decimal("0.00"),
                    # Clave del abono completo: misma que usa el estado de cuenta del
                    # reporte (_abonos_cliente en reportes.py) -- las filas de un pago
                    # general comparten estos datos; ver agrupar_pagos_solidos().
                    "grupo_abono": (
                        pago.fecha_pago,
                        pago.metodo_pago,
                        pago.referencia,
                        pago.id_cuenta_bancaria,
                        pago.id_caja,
                        pago.creado_por,
                    ),
                    "momento": pago.fecha_pago,
                    "monto_bolivares": monto_bs,
                    "tasa_cambio": tasa,
                    "banco": nombre_banco or None,
                    "moneda_cuenta": moneda_cuenta,
                }
                historial.append(item_pago)

        for conciliacion in conciliaciones_por_factura.get(factura.id_factura, []):
            referencia = conciliacion.partida.referencia_bancaria if conciliacion.partida else None
            historial.append(
                {
                    "tipo_transaccion": "pago",
                    "id_cuenta": conciliacion.id_cuenta_por_cobrar,
                    "id_factura": factura.id_factura,
                    "id_pago": None,
                    "id_nota_credito": None,
                    "numero_factura": factura.numero_factura or "",
                    "fecha": (
                        conciliacion.fecha_conciliacion.strftime("%Y-%m-%d %H:%M")
                        if conciliacion.fecha_conciliacion
                        else ""
                    ),
                    "fecha_vencimiento": None,
                    "monto": -conciliacion.monto,
                    "estado_factura": None,
                    "condicion_pago": None,
                    "dias_credito": None,
                    "observaciones": "Transferencia sin identificar conciliada"
                    + (f" - Ref. {referencia}" if referencia else ""),
                    "momento": conciliacion.fecha_conciliacion,
                    "metodo_pago": "transferencia",
                    "monto_vuelto": Decimal("0.00"),
                    "metodo_vuelto": None,
                    "saldo_corrido": Decimal("0.00"),
                    "monto_pagado": Decimal("0.00"),
                    "saldo_factura": Decimal("0.00"),
                }
            )

        # Notas de credito aplicadas a esta factura: abonos que restan del saldo, igual que en el estado de cuenta.
        for aplicacion in notas_aplicadas:
            historial.append(
                {
                    "tipo_transaccion": "aplicacion_nota_credito",
                    "id_cuenta": cxc.id_cuenta_por_cobrar if cxc else None,
                    "id_factura": factura.id_factura,
                    "id_pago": None,
                    "id_nota_credito": None,
                    "numero_factura": aplicacion["numero_nota_credito"] or "",
                    "fecha": aplicacion["fecha"].strftime("%Y-%m-%d %H:%M") if aplicacion["fecha"] else "",
                    "fecha_vencimiento": None,
                    # Negativo: resta del saldo, como un pago. Revertida: en cero, ya volvio a la nota.
                    "monto": -aplicacion["monto"] if aplicacion["fecha_reversion"] is None else Decimal("0.00"),
                    "estado_factura": None,
                    "condicion_pago": None,
                    "dias_credito": None,
                    "observaciones": f"En {factura.numero_factura} - {describir_aplicacion(aplicacion)}",
                    # La automatica ocurre al emitir la factura: se usa esa hora (la de la aplicacion la pone el
                    # servidor y su reloj puede no coincidir con el de la estacion que facturo).
                    "momento": factura.fecha_emision if aplicacion["automatica"] else aplicacion["fecha"],
                    "metodo_pago": None,
                    "monto_vuelto": Decimal("0.00"),
                    "metodo_vuelto": None,
                    "saldo_corrido": Decimal("0.00"),
                    "monto_pagado": Decimal("0.00"),
                    "saldo_factura": Decimal("0.00"),
                }
            )

    # Invertir el orden del historial para mostrar de más reciente a más antiguo
    historial.reverse()

    # El momento en que cada nota dejo dinero a favor, por su monto original.
    for nota in notas_credito:
        momento = nota.fecha_pago_origen or nota.fecha_creacion
        fecha_creacion_str = momento.strftime("%Y-%m-%d %H:%M") if momento else ""

        item_nota: HistorialItem = {
            "tipo_transaccion": "nota_credito",
            "id_cuenta": None,
            "id_factura": nota.id_factura_origen,
            "id_pago": None,
            "id_nota_credito": nota.id_nota_credito,
            "numero_factura": nota.numero_nota_credito or "",
            "fecha": fecha_creacion_str,
            "fecha_vencimiento": None,
            "monto": nota.monto,  # Positivo (lo que quedo a favor)
            "estado_factura": nota.estado,
            "condicion_pago": None,
            "dias_credito": None,
            "observaciones": _describir_saldo_a_favor(nota, numero_por_factura),
            "momento": momento,
            "metodo_pago": None,
            "monto_vuelto": Decimal("0.00"),
            "metodo_vuelto": None,
            "saldo_corrido": nota.saldo_disponible,  # lo que aun queda por usar
            "monto_pagado": Decimal("0.00"),
            "saldo_factura": Decimal("0.00"),
        }
        historial.append(item_nota)

    # Cada devolucion del saldo a favor, el dia en que se hizo.
    for nota in notas_devueltas:
        devoluciones = [
            (d.monto, d.fecha_devolucion, d.metodo_devolucion)
            for d in devoluciones_por_nota.get(nota.id_nota_credito, [])
        ] or [(nota.monto - nota.saldo_disponible, nota.fecha_creacion, None)]  # anteriores a migrations/0106
        for monto, momento, metodo in devoluciones:
            item_devolucion: HistorialItem = {
                "tipo_transaccion": "devolucion_nota_credito",
                "id_cuenta": None,
                "id_factura": nota.id_factura_origen,
                "id_pago": None,
                "id_nota_credito": nota.id_nota_credito,
                "numero_factura": nota.numero_nota_credito or "",
                "fecha": momento.strftime("%Y-%m-%d %H:%M") if momento else "",
                "fecha_vencimiento": None,
                "monto": monto,
                "estado_factura": nota.estado,
                "condicion_pago": None,
                "dias_credito": None,
                "observaciones": "Devolución de saldo a favor"
                + (f" - {metodo.replace('_', ' ').capitalize()}" if metodo else ""),
                "momento": momento,
                "metodo_pago": None,
                "monto_vuelto": Decimal("0.00"),
                "metodo_vuelto": None,
                "saldo_corrido": Decimal("0.00"),
                "monto_pagado": Decimal("0.00"),
                "saldo_factura": Decimal("0.00"),
            }
            historial.append(item_devolucion)

    return historial


def obtener_saldo_total_pendiente(session: Session, id_cliente: int, id_usuario: int | None) -> Decimal:
    """
    Calcula el saldo total pendiente de un cliente sumando todas sus cuentas por cobrar.

    Args:
        session: Sesión de SQLAlchemy
        id_cliente: ID del cliente
        id_usuario: quien lo pide (mismo permiso y alcance que `obtener_historial_cliente`)

    Returns:
        Saldo total pendiente
    """
    _exigir_acceso_al_cliente(session, id_cliente, id_usuario)
    # Sumar saldos pendientes de cuentas por cobrar del cliente
    total = (
        session.query(CuentaPorCobrar)
        .join(FacturaVenta, CuentaPorCobrar.id_factura == FacturaVenta.id_factura)
        .filter(FacturaVenta.id_cliente_factura == id_cliente)
        .filter(CuentaPorCobrar.estado.in_(["pendiente", "parcial", "vencida"]))
        .with_entities(CuentaPorCobrar.saldo_pendiente)
        .all()
    )
    # Mas las cuentas BCV: una factura con porcentaje BCV deja su cuenta normal en saldo 0 y la
    # deuda real en cuentas_por_cobrar_bcv. Sin sumarlas, el "SALDO PENDIENTE" del historial
    # ignoraba toda esa deuda y no coincidia con las filas de la tabla.
    total_bcv = (
        session.query(CuentaPorCobrarBCV)
        .join(FacturaVenta, CuentaPorCobrarBCV.id_factura == FacturaVenta.id_factura)
        .filter(FacturaVenta.id_cliente_factura == id_cliente)
        .filter(CuentaPorCobrarBCV.estado.in_(["pendiente", "parcial", "vencida"]))
        .with_entities(CuentaPorCobrarBCV.saldo_pendiente)
        .all()
    )

    return sum((saldo[0] for saldo in [*total, *total_bcv]), Decimal("0.00"))


def obtener_saldo_total_positivo(session: Session, id_cliente: int, id_usuario: int | None) -> Decimal:
    """
    Calcula el saldo total positivo (a favor) de un cliente sumando sus notas de crédito disponibles.

    Args:
        session: Sesión de SQLAlchemy
        id_cliente: ID del cliente
        id_usuario: quien lo pide (mismo permiso y alcance que `obtener_historial_cliente`)

    Returns:
        Saldo total positivo (notas de crédito disponibles)
    """
    _exigir_acceso_al_cliente(session, id_cliente, id_usuario)
    # Sumar saldos disponibles de notas de crédito del cliente
    total = (
        session.query(NotaCreditoCliente)
        .filter(NotaCreditoCliente.id_cliente == id_cliente)
        .filter(NotaCreditoCliente.estado == "disponible")
        .with_entities(NotaCreditoCliente.saldo_disponible)
        .all()
    )

    return sum((saldo[0] for saldo in total), Decimal("0")) if total else Decimal("0.00")
