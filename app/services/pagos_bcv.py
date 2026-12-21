import logging
import re
from datetime import date, datetime
from decimal import Decimal
from types import SimpleNamespace

from sqlalchemy import case, func, or_, select
from sqlalchemy.orm import Session, joinedload

from app.db.models import (
    BancoMovimiento,
    Caja,
    CajaMovimiento,
    Cliente,
    CuentaBancaria,
    CuentaPorCobrarBCV,
    FacturaVenta,
    PagoCobroBCV,
)
from app.services.alcance_vendedor import vendedor_efectivo
from app.services.auditoria import AuditoriaService
from app.services.busqueda_sql import contiene, patron_contiene
from app.services.db_utils import (
    _es_deadlock,
    _es_lock_timeout,
    aplicar_lock_timeout,
    traducir_error_trigger,
)
from app.services.moneda_cuentas import tasa_del_abono
from app.services.notas_credito import NotaCreditoService, descripcion_abono_saldo_favor
from app.services.paginacion import paginar, paginar_lista
from app.services.permisos import require_permiso
from app.services.tesoreria import BancoService, CajaService
from app.utils.decimal_utils import to_decimal

logger = logging.getLogger(__name__)


class PagoBCVService:
    """Servicio para gestionar pagos de cuentas por cobrar BCV.

    Similar a PagoService pero operando sobre cuentas_por_cobrar_bcv
    en lugar de cuentas_por_cobrar regulares.
    """

    @staticmethod
    def _aplicar_pago_cobro_bcv(
        session: Session,
        id_cuenta_por_cobrar: int,
        monto,
        metodo_pago: str,
        moneda: str = "USD",
        monto_moneda_origen=None,
        monto_bolivares=None,
        tasa_cambio=None,
        id_cuenta_bancaria: int | None = None,
        id_caja: int | None = None,
        id_tasa: int | None = None,
        referencia: str | None = None,
        descripcion: str | None = None,
        fecha_pago: date | datetime | None = None,
        id_usuario: int | None = None,
    ):
        """Núcleo de registrar_pago_cobro_bcv() sin el require_permiso ni el commit/refresh."""
        if (id_cuenta_bancaria is None) == (id_caja is None):
            raise ValueError("Indique exactamente un origen del pago: cuenta bancaria o caja")

        monto = to_decimal(monto)
        if monto <= 0:
            raise ValueError("El monto debe ser mayor a cero")

        aplicar_lock_timeout(session)

        # WITH (UPDLOCK, ROWLOCK): previene race condition similar a PagoService
        cuenta = session.execute(
            select(CuentaPorCobrarBCV)
            .where(CuentaPorCobrarBCV.id_cuenta_por_cobrar == id_cuenta_por_cobrar)
            .with_hint(CuentaPorCobrarBCV, "WITH (UPDLOCK, ROWLOCK)", dialect_name="mssql")
        ).scalar_one_or_none()
        if cuenta is None:
            raise ValueError("Cuenta por cobrar BCV no encontrada")
        if monto > cuenta.saldo_pendiente:
            raise ValueError(f"El monto {monto} excede el saldo pendiente {cuenta.saldo_pendiente}")

        if id_cuenta_bancaria is not None:
            cuenta_bancaria = session.get(CuentaBancaria, id_cuenta_bancaria)
            if cuenta_bancaria is None:
                raise ValueError("Cuenta bancaria no encontrada")
            if cuenta_bancaria.estado_cuenta != "ACTIVO":
                raise ValueError(f"La cuenta bancaria '{cuenta_bancaria.numero_cuenta}' esta inactiva")
            BancoService.validar_cuenta_para_pago(session, id_cuenta_bancaria, metodo_pago, moneda)

        if id_caja is not None:
            caja = session.get(Caja, id_caja)
            if caja is None:
                raise ValueError("Caja no encontrada")
            if caja.fecha_apertura is None or caja.fecha_cierre is not None:
                raise ValueError(f"La caja '{caja.nombre_caja}' no tiene un turno abierto")

        if fecha_pago is None:
            fecha_pago = datetime.now()

        # Actualizar saldo pendiente
        cuenta.saldo_pendiente = cuenta.saldo_pendiente - monto

        # Determinar nuevo estado
        if cuenta.saldo_pendiente <= 0:
            cuenta.estado = "pagada"
            cuenta.saldo_pendiente = Decimal("0.00")
        elif cuenta.saldo_pendiente < (cuenta.factura.total_venta if cuenta.factura else Decimal("0.00")):
            cuenta.estado = "parcial"

        session.add(cuenta)
        try:
            session.flush()
            # Constancia del pago + ingreso en la caja/cuenta bancaria. Sin esto el saldo
            # bajaba pero el dinero no aparecia en ningun lado (ni en bancos/caja ni en el
            # historial del cliente) -- ver PagoBCVService._registrar_pago_bcv.
            PagoBCVService._registrar_pago_bcv(
                session,
                cuenta,
                monto,
                metodo_pago=metodo_pago,
                moneda=moneda,
                monto_moneda_origen=monto_moneda_origen,
                monto_bolivares=monto_bolivares,
                tasa_cambio=tasa_cambio,
                id_cuenta_bancaria=id_cuenta_bancaria,
                id_caja=id_caja,
                id_tasa=id_tasa,
                referencia=referencia,
                descripcion=descripcion,
                fecha_pago=fecha_pago,
                id_usuario=id_usuario,
            )
        except Exception as e:
            session.rollback()
            if _es_deadlock(e):
                raise
            if _es_lock_timeout(e):
                raise ValueError("La operación tardó demasiado esperando acceso a la cuenta. Intente de nuevo.") from e
            raise ValueError(traducir_error_trigger(e)) from e
        return cuenta

    @staticmethod
    def _registrar_pago_bcv(
        session: Session,
        cuenta: CuentaPorCobrarBCV,
        monto,
        metodo_pago: str,
        moneda: str = "USD",
        monto_moneda_origen=None,
        monto_bolivares=None,
        tasa_cambio=None,
        id_cuenta_bancaria: int | None = None,
        id_caja: int | None = None,
        id_tasa: int | None = None,
        referencia: str | None = None,
        descripcion: str | None = None,
        fecha_pago: date | datetime | None = None,
        id_usuario: int | None = None,
    ) -> PagoCobroBCV:
        """Deja constancia de un pago YA descontado del saldo de `cuenta`: la fila en
        pagos_cobros_bcv y el ingreso en la caja ('entrada') o cuenta bancaria ('abono') de
        destino. Hace flush, no commit -- queda en la transaccion de quien la llama (cobro
        individual, abono general o factura de contado con porcentaje BCV).

        `monto` es siempre USD, lo que se descuenta del saldo; el detalle en Bs va aparte
        (monto_bolivares/tasa_cambio), igual que en PagoCobro. No hay trigger sobre las
        tablas BCV: el saldo de la cuenta lo mueve el caller, y el saldo de la cuenta bancaria
        lo sigue moviendo trg_banco_movimientos_saldo al insertar el movimiento."""
        if (id_cuenta_bancaria is None) == (id_caja is None):
            raise ValueError("Indique exactamente un origen del pago: cuenta bancaria o caja")
        if id_cuenta_bancaria is not None:
            cuenta_bancaria = session.get(CuentaBancaria, id_cuenta_bancaria)
            if cuenta_bancaria is None:
                raise ValueError("Cuenta bancaria no encontrada")
            if cuenta_bancaria.estado_cuenta != "ACTIVO":
                raise ValueError(f"La cuenta bancaria '{cuenta_bancaria.numero_cuenta}' esta inactiva")
            BancoService.validar_cuenta_para_pago(session, id_cuenta_bancaria, metodo_pago, moneda)
        else:
            caja = session.get(Caja, id_caja)
            if caja is None:
                raise ValueError("Caja no encontrada")
            if caja.fecha_apertura is None or caja.fecha_cierre is not None:
                raise ValueError(f"La caja '{caja.nombre_caja}' no tiene un turno abierto")

        monto = to_decimal(monto)
        fecha_pago = fecha_pago or datetime.now()
        if monto_bolivares is None and moneda == "COP" and monto_moneda_origen is not None:
            # El monto "local" del movimiento (el que lleva el saldo de la cuenta) en un pago en pesos son los pesos.
            monto_bolivares = monto_moneda_origen
        pago = PagoCobroBCV(
            id_cuenta_por_cobrar=cuenta.id_cuenta_por_cobrar,
            id_cuenta_bancaria=id_cuenta_bancaria,
            id_caja=id_caja,
            id_tasa=id_tasa,
            metodo_pago=metodo_pago,
            moneda=moneda,
            monto=monto,
            monto_moneda_origen=(to_decimal(monto_moneda_origen) if monto_moneda_origen is not None else None),
            monto_bolivares=(to_decimal(monto_bolivares) if monto_bolivares is not None else None),
            tasa_cambio=to_decimal(tasa_cambio) if tasa_cambio is not None else None,
            referencia=referencia,
            descripcion=descripcion,
            fecha_pago=fecha_pago,
            creado_por=id_usuario,
        )
        session.add(pago)
        session.flush()  # necesito el id para enlazar el movimiento

        factura = cuenta.factura
        cliente = factura.cliente if factura else None
        descripcion_mov = f"Cobro a cliente BCV: {cliente.nombre_razon_social if cliente else 'Desconocido'}"
        if factura is not None and factura.numero_factura:
            descripcion_mov += f" - Fact. {factura.numero_factura}"
        if descripcion:
            descripcion_mov += f" - {descripcion}"
        descripcion_mov = descripcion_mov[:255]

        if id_cuenta_bancaria is not None:
            session.add(
                BancoMovimiento(
                    id_cuenta=id_cuenta_bancaria,
                    tipo_movimiento="abono",
                    monto_movimiento=monto,
                    monto_bolivares=pago.monto_bolivares,
                    tasa_cambio=pago.tasa_cambio,
                    id_tasa=id_tasa,
                    fecha_movimiento=fecha_pago,
                    referencia_movimiento=referencia,
                    descripcion_movimiento=descripcion_mov,
                    creado_por=id_usuario,
                    fecha_creacion=datetime.now(),
                    id_pago_cobro_bcv=pago.id_pago_cobro_bcv,
                )
            )
        else:
            session.add(
                CajaMovimiento(
                    id_caja=id_caja,
                    tipo_movimiento="entrada",
                    descripcion_movimiento=descripcion_mov,
                    monto_movimiento=monto,
                    fecha_registro=fecha_pago,
                    creado_por=id_usuario,
                    id_pago_cobro_bcv=pago.id_pago_cobro_bcv,
                )
            )
        session.flush()
        return pago

    @staticmethod
    def registrar_pago_cobro_bcv(
        session: Session,
        id_cuenta_por_cobrar: int,
        monto,
        metodo_pago: str,
        moneda: str = "USD",
        monto_moneda_origen=None,
        monto_bolivares=None,
        tasa_cambio=None,
        id_cuenta_bancaria: int | None = None,
        id_caja: int | None = None,
        id_tasa: int | None = None,
        referencia: str | None = None,
        descripcion: str | None = None,
        fecha_pago: date | datetime | None = None,
        id_usuario: int | None = None,
    ):
        require_permiso(session, id_usuario, "pagos", "crear")
        cuenta = PagoBCVService._aplicar_pago_cobro_bcv(
            session,
            id_cuenta_por_cobrar=id_cuenta_por_cobrar,
            monto=monto,
            metodo_pago=metodo_pago,
            moneda=moneda,
            monto_moneda_origen=monto_moneda_origen,
            monto_bolivares=monto_bolivares,
            tasa_cambio=tasa_cambio,
            id_cuenta_bancaria=id_cuenta_bancaria,
            id_caja=id_caja,
            id_tasa=id_tasa,
            referencia=referencia,
            descripcion=descripcion,
            fecha_pago=fecha_pago,
            id_usuario=id_usuario,
        )
        try:
            session.commit()
        except Exception as e:
            session.rollback()
            if _es_deadlock(e):
                raise
            raise ValueError(f"Error al registrar pago de cobro BCV: {str(e)}") from e
        session.refresh(cuenta)

        logger.info(
            "Pago de cobro BCV registrado: cuenta_por_cobrar_bcv=%s monto=%s moneda=%s metodo_pago=%s "
            "estado_resultante=%s usuario=%s",
            id_cuenta_por_cobrar,
            monto,
            moneda,
            metodo_pago,
            cuenta.estado,
            id_usuario,
        )

        AuditoriaService.registrar_evento(
            session,
            id_usuario=id_usuario,
            accion="PAGO_COBRO_BCV",
            modulo="TESORERIA",
            detalle={
                "id_cuenta_por_cobrar": id_cuenta_por_cobrar,
                "monto": str(monto),
                "estado_resultante": cuenta.estado,
            },
        )
        return cuenta

    @staticmethod
    def listar_cuentas_por_cobrar_bcv(
        session: Session,
        id_cliente: int | None = None,
        estado: str | None = None,
        pagina: int = 1,
        por_pagina: int = 20,
        id_usuario: int | None = None,
        busqueda: str | None = None,
    ) -> dict:
        """Análogo a listar_cuentas_por_cobrar pero para cuentas BCV."""
        require_permiso(session, id_usuario, "pagos", "ver")
        hoy = date.today()
        query = (
            session.query(CuentaPorCobrarBCV)
            .join(FacturaVenta, FacturaVenta.id_factura == CuentaPorCobrarBCV.id_factura)
            .join(Cliente, Cliente.id_cliente == FacturaVenta.id_cliente_factura)
        )
        if id_cliente:
            query = query.filter(FacturaVenta.id_cliente_factura == id_cliente)
        if busqueda:
            query = query.filter(contiene(session, Cliente.nombre_razon_social, patron_contiene(busqueda)))
        if estado == "vencida":
            query = query.filter(
                CuentaPorCobrarBCV.estado.in_(("pendiente", "parcial")),
                CuentaPorCobrarBCV.fecha_vencimiento < hoy,
            )
        elif estado in ("pendiente", "parcial"):
            query = query.filter(
                CuentaPorCobrarBCV.estado == estado,
                or_(
                    CuentaPorCobrarBCV.fecha_vencimiento.is_(None),
                    CuentaPorCobrarBCV.fecha_vencimiento >= hoy,
                ),
            )
        elif estado:
            query = query.filter(CuentaPorCobrarBCV.estado == estado)

        resultado = paginar(
            query.options(joinedload(CuentaPorCobrarBCV.factura).joinedload(FacturaVenta.cliente)),
            pagina,
            por_pagina,
            CuentaPorCobrarBCV.fecha_vencimiento.desc(),
            CuentaPorCobrarBCV.id_cuenta_por_cobrar.desc(),
        )
        total = resultado["total"]
        cuentas = resultado["items"]
        logger.info(f"BCV - Listar cuentas: estado filtro={estado}, busqueda={busqueda}, total encontrado={total}")

        logger.info(f"BCV - Cuentas recuperadas: {len(cuentas)}")

        # estado_visual: atributo Python plano (no mapeado)
        for cuenta in cuentas:
            cuenta.estado_visual = (
                "vencida"
                if cuenta.estado in ("pendiente", "parcial")
                and cuenta.fecha_vencimiento is not None
                and cuenta.fecha_vencimiento < hoy
                else cuenta.estado
            )
            logger.info(
                f"BCV - Cuenta: ID={cuenta.id_cuenta_por_cobrar}, estado={cuenta.estado}, "
                f"estado_visual={cuenta.estado_visual}, saldo={cuenta.saldo_pendiente}"
            )

        return resultado

    @staticmethod
    def listar_cuentas_por_cobrar_bcv_agrupadas(
        session: Session,
        id_cliente: int | None = None,
        estado: str | None = None,
        pagina: int = 1,
        por_pagina: int = 20,
        id_usuario: int | None = None,
        busqueda: str | None = None,
        id_vendedor: int | None = None,
    ) -> dict:
        """Lista cuentas por cobrar BCV agrupadas por cliente con saldo pendiente acumulado."""
        require_permiso(session, id_usuario, "pagos", "ver")
        id_vendedor = vendedor_efectivo(session, id_usuario, id_vendedor)  # un vendedor solo ve su cartera
        hoy = date.today()

        # Query base con joins
        query = (
            session.query(
                Cliente.id_cliente,
                Cliente.nombre_razon_social,
                func.sum(CuentaPorCobrarBCV.saldo_pendiente).label("saldo_pendiente_total"),
                func.count(CuentaPorCobrarBCV.id_cuenta_por_cobrar).label("cantidad_cuentas"),
                func.min(CuentaPorCobrarBCV.fecha_vencimiento).label("fecha_vencimiento_min"),
                func.min(CuentaPorCobrarBCV.fecha_emision).label("fecha_emision_min"),
                func.min(CuentaPorCobrarBCV.dias_credito).label("dias_credito_min"),
                # Suma de saldos vencidos (solo cuentas vencidas)
                func.sum(
                    case(
                        (CuentaPorCobrarBCV.fecha_vencimiento < hoy, CuentaPorCobrarBCV.saldo_pendiente),
                        else_=0,
                    )
                ).label("saldo_vencido_bcv"),
            )
            .join(FacturaVenta, FacturaVenta.id_factura == CuentaPorCobrarBCV.id_factura)
            .join(Cliente, Cliente.id_cliente == FacturaVenta.id_cliente_factura)
            .group_by(Cliente.id_cliente, Cliente.nombre_razon_social)
        )

        # Filtros
        if id_cliente:
            query = query.filter(FacturaVenta.id_cliente_factura == id_cliente)
        if id_vendedor:
            query = query.filter(Cliente.vendedor_cliente == id_vendedor)
        if busqueda:
            query = query.filter(contiene(session, Cliente.nombre_razon_social, patron_contiene(busqueda)))

        # Filtro por estado
        if estado == "vencida":
            query = query.filter(
                CuentaPorCobrarBCV.estado.in_(("pendiente", "parcial")),
                CuentaPorCobrarBCV.fecha_vencimiento < hoy,
            )
        elif estado in ("pendiente", "parcial"):
            query = query.filter(
                CuentaPorCobrarBCV.estado == estado,
                or_(
                    CuentaPorCobrarBCV.fecha_vencimiento.is_(None),
                    CuentaPorCobrarBCV.fecha_vencimiento >= hoy,
                ),
            )
        elif estado:
            query = query.filter(CuentaPorCobrarBCV.estado == estado)
        else:
            # Por defecto, solo mostrar cuentas pendientes/parciales
            query = query.filter(CuentaPorCobrarBCV.estado.in_(("pendiente", "parcial")))

        # Solo mostrar clientes con saldo pendiente > 0
        query = query.having(func.sum(CuentaPorCobrarBCV.saldo_pendiente) > 0)

        # Deuda de TODOS los clientes filtrados (todas las paginas), para el rotulo superior del panel -- `items`
        # solo trae la pagina pedida. Se suma en la base sobre la misma consulta, antes de paginarla.
        clientes_filtrados = query.subquery()
        saldo_total_general = session.query(
            func.coalesce(func.sum(clientes_filtrados.c.saldo_pendiente_total), 0)
        ).scalar()
        # Saldo a favor BCV (sale de las notas; la columna saldo_favor de las cuentas BCV no la escribe nadie). Sin
        # filtro de estado cuenta tambien a quien no debe nada en BCV, y sale en el listado: igual que el panel normal.
        saldos_a_favor = NotaCreditoService.saldos_a_favor_por_cliente(
            session, [id_cliente] if id_cliente else None, es_bcv=True
        )
        con_deuda = query.order_by(Cliente.nombre_razon_social, Cliente.id_cliente).all()
        ids_con_deuda = {fila.id_cliente for fila in con_deuda}
        solo_favor = []
        sin_deuda = [] if estado else sorted(set(saldos_a_favor) - ids_con_deuda)
        for inicio in range(0, len(sin_deuda), 1000):
            consulta = session.query(Cliente).filter(Cliente.id_cliente.in_(sin_deuda[inicio : inicio + 1000]))
            if id_vendedor:
                consulta = consulta.filter(Cliente.vendedor_cliente == id_vendedor)
            if busqueda:
                consulta = consulta.filter(contiene(session, Cliente.nombre_razon_social, patron_contiene(busqueda)))
            solo_favor.extend(
                SimpleNamespace(
                    id_cliente=cliente.id_cliente,
                    nombre_razon_social=cliente.nombre_razon_social,
                    saldo_pendiente_total=None,
                    cantidad_cuentas=0,
                    fecha_vencimiento_min=None,
                    fecha_emision_min=None,
                    dias_credito_min=None,
                    saldo_vencido_bcv=None,
                )
                for cliente in consulta.all()
            )
        saldos_filtrados = [
            saldos_a_favor[i] for i in [*ids_con_deuda, *(f.id_cliente for f in solo_favor)] if i in saldos_a_favor
        ]
        # Primero quienes deben (en el orden de la base) y despues quienes solo tienen dinero a favor, por nombre.
        solo_favor.sort(key=lambda fila: (fila.nombre_razon_social.casefold(), fila.id_cliente))

        resultado = paginar_lista([*con_deuda, *solo_favor], pagina, por_pagina)
        total = resultado["total"]
        logger.info(
            f"BCV - Listar cuentas agrupadas: estado filtro={estado}, busqueda={busqueda}, total clientes={total}"
        )

        resultados = resultado["items"]

        # Construir lista de objetos agrupados
        items = []
        for row in resultados:
            # Determinar estado visual basado en la fecha de vencimiento más antigua
            fecha_venc_min = row.fecha_vencimiento_min
            estado_visual = "pendiente"
            if not row.cantidad_cuentas:
                estado_visual = "a favor"  # no debe nada: esta en el listado por su saldo a favor
            elif fecha_venc_min and fecha_venc_min < hoy:
                estado_visual = "vencida"

            # Crear objeto simple con los datos agrupados
            saldo_pendiente = Decimal(str(row.saldo_pendiente_total)) if row.saldo_pendiente_total else Decimal("0.00")
            saldo_favor = saldos_a_favor.get(row.id_cliente, Decimal("0.00"))
            saldo_vencido = Decimal(str(row.saldo_vencido_bcv)) if row.saldo_vencido_bcv else Decimal("0.00")

            item = type(
                "obj",
                (object,),
                {
                    "id_cliente": row.id_cliente,
                    "nombre_cliente": row.nombre_razon_social,
                    "saldo_pendiente": saldo_pendiente,
                    "saldo_favor": saldo_favor,
                    "saldo_vencido_bcv": saldo_vencido,
                    "cantidad_cuentas": row.cantidad_cuentas,
                    "fecha_vencimiento": fecha_venc_min,
                    "fecha_emision": row.fecha_emision_min,
                    "dias_credito": row.dias_credito_min,
                    "estado": estado_visual,
                    "estado_visual": estado_visual,
                },
            )()
            items.append(item)

        logger.info(f"BCV - Clientes agrupados recuperados: {len(items)}")

        return {
            **resultado,
            "items": items,
            "saldo_total_general": Decimal(str(saldo_total_general)).quantize(Decimal("0.01")),
            "clientes_con_deuda": len(con_deuda),
            "saldo_favor_general": sum(saldos_filtrados, Decimal("0.00")),
            "clientes_con_saldo_favor": len(saldos_filtrados),
        }

    @staticmethod
    def aplicar_abono_general_cliente_bcv(
        session: Session,
        id_cliente: int,
        monto_abono: Decimal,
        tasa_cambio: Decimal | None,
        metodo_pago: str,
        id_cuenta_bancaria: int | None = None,
        id_caja: int | None = None,
        id_tasa: int | None = None,
        referencia: str | None = None,
        descripcion: str | None = None,
        id_usuario: int | None = None,
        moneda_pago: str | None = None,
    ) -> dict:
        """Aplica un abono general a un cliente usando el método FIFO (First In, First Out) para cuentas BCV.

        Distribuye el monto del abono entre las facturas pendientes del cliente (cuentas BCV),
        ordenadas por fecha de emisión (más antiguas primero), usando la tasa de cambio
        proporcionada para calcular equivalentes en bolívares.

        Args:
            session: Sesión de base de datos
            id_cliente: ID del cliente
            monto_abono: Monto total del abono en USD
            tasa_cambio: Tasa de cambio USD a Bs. Opcional solo con Zelle/Binance (pagos en dolares): sin ella el
                pago no guarda equivalente en bolivares
            metodo_pago: Método de pago (efectivo, transferencia, etc.)
            id_cuenta_bancaria: ID de cuenta bancaria (opcional)
            id_caja: ID de caja (opcional)
            id_tasa: ID del registro de tasa (opcional)
            referencia: Referencia del pago (opcional)
            descripcion: Descripcion libre del abono, queda en cada pago creado (opcional)
            id_usuario: ID del usuario que realiza la operación

        Returns:
            dict con información del proceso:
            - facturas_actualizadas: lista de facturas afectadas
            - monto_total_aplicado: monto total aplicado
            - saldo_restante: saldo no aplicado (si hay sobreabono)
            - es_sobreabono: True si el abono excedió todas las deudas

        Raises:
            ValueError: Si hay errores de validación
        """
        require_permiso(session, id_usuario, "pagos", "crear")

        # Validaciones básicas
        monto_abono = to_decimal(monto_abono)
        if monto_abono <= 0:
            raise ValueError("El monto del abono debe ser mayor a cero")

        tasa_cambio = tasa_del_abono(metodo_pago, tasa_cambio)

        if (id_cuenta_bancaria is None) == (id_caja is None):
            raise ValueError("Indique exactamente un origen del pago: cuenta bancaria o caja")

        # Validar origen del pago
        if id_cuenta_bancaria is not None:
            cuenta_bancaria = session.get(CuentaBancaria, id_cuenta_bancaria)
            if cuenta_bancaria is None:
                raise ValueError("Cuenta bancaria no encontrada")
            if cuenta_bancaria.estado_cuenta != "ACTIVO":
                raise ValueError(f"La cuenta bancaria '{cuenta_bancaria.numero_cuenta}' está inactiva")
            BancoService.validar_cuenta_para_pago(session, id_cuenta_bancaria, metodo_pago, moneda_pago)

        if id_caja is not None:
            caja = session.get(Caja, id_caja)
            if caja is None:
                raise ValueError("Caja no encontrada")
            if caja.fecha_apertura is None or caja.fecha_cierre is not None:
                raise ValueError(f"La caja '{caja.nombre_caja}' no tiene un turno abierto")

        # Obtener todas las cuentas por cobrar BCV pendientes del cliente
        # Ordenadas por fecha de emisión de la factura (FIFO)
        try:
            cuentas_pendientes = (
                session.query(CuentaPorCobrarBCV)
                .join(
                    FacturaVenta,
                    FacturaVenta.id_factura == CuentaPorCobrarBCV.id_factura,
                )
                .filter(
                    FacturaVenta.id_cliente_factura == id_cliente,
                    CuentaPorCobrarBCV.estado.in_(("pendiente", "parcial")),
                    CuentaPorCobrarBCV.saldo_pendiente > 0,
                )
                .order_by(CuentaPorCobrarBCV.fecha_emision.asc())
                # WITH (UPDLOCK, ROWLOCK): no hay trigger que valide el saldo en las tablas
                # BCV -- sin el lock, dos abonos concurrentes al mismo cliente leen el mismo
                # saldo, ambos registran su pago e ingreso, y el segundo UPDATE pisa al
                # primero: entra el dinero dos veces pero la deuda baja una sola.
                .with_hint(CuentaPorCobrarBCV, "WITH (UPDLOCK, ROWLOCK)", dialect_name="mssql")
                .all()
            )
            logger.info(f"BCV - Cuentas pendientes encontradas para cliente {id_cliente}: {len(cuentas_pendientes)}")
        except Exception as e:
            logger.error(f"BCV - Error al obtener cuentas pendientes: {e}")
            raise ValueError(f"Error al obtener cuentas pendientes: {str(e)}") from e

        # Sin facturas BCV pendientes el abono igual se acepta: no hay nada que amortizar,
        # asi que el 100% queda como saldo a favor (nota de credito) mas abajo -- mismo
        # camino que el sobreabono. La caja/banco si recibe el dinero completo.
        sin_deuda = not cuentas_pendientes
        if sin_deuda:
            logger.info(
                f"BCV - Abono general a cliente {id_cliente} sin facturas pendientes: todo queda como saldo a favor"
            )

        # Calcular total de deuda
        try:
            total_deuda = sum(cuenta.saldo_pendiente for cuenta in cuentas_pendientes)
            logger.info(f"BCV - Total deuda calculada: {total_deuda}")
        except Exception as e:
            logger.error(f"BCV - Error al calcular total deuda: {e}")
            raise ValueError(f"Error al calcular total deuda: {str(e)}") from e

        # Verificar si es sobreabono o pago sin facturas
        es_sobreabono = monto_abono > total_deuda
        monto_a_aplicar = min(monto_abono, total_deuda)
        saldo_restante = monto_abono - monto_a_aplicar

        # Iniciar transacción
        try:
            facturas_actualizadas = []
            pagos_creados = []
            monto_restante = monto_a_aplicar
            # Misma fecha para todos los pagos del abono: es lo que permite al estado de
            # cuenta reconocer que las filas son UN solo abono y no varios pagos sueltos.
            fecha_pago_abono = datetime.now()

            # Aplicar pagos usando FIFO
            for cuenta in cuentas_pendientes:
                if monto_restante <= 0:
                    break

                # Calcular monto a aplicar a esta factura
                saldo_pendiente = cuenta.saldo_pendiente
                monto_aplicar = min(monto_restante, saldo_pendiente)

                # Calcular equivalentes en Bs
                restante_despues = (monto_restante - monto_aplicar).quantize(Decimal("0.01"))
                monto_aplicado_bs = (monto_aplicar * tasa_cambio).quantize(Decimal("0.01")) if tasa_cambio else None
                restante_bs = (restante_despues * tasa_cambio).quantize(Decimal("0.01")) if tasa_cambio else None

                # Generar descripción de auditoría con formato exacto esperado por tests
                if tasa_cambio:
                    descripcion_auditoria = (
                        f"Abono general BCV aplicado: ${monto_aplicar:.2f} / "
                        f"{monto_aplicado_bs:.2f} Bs. "
                        f"Tasa: {tasa_cambio:.2f} | "
                        f"$ Restante por asignar a otras facturas: ${restante_despues:.2f} / {restante_bs:.2f} Bs"
                    )
                else:  # pago en dolares sin tasa: no hay equivalente en bolivares
                    descripcion_auditoria = (
                        f"Abono general BCV aplicado: ${monto_aplicar:.2f} | "
                        f"$ Restante por asignar a otras facturas: ${restante_despues:.2f}"
                    )

                # Actualizar saldo de la cuenta por cobrar BCV
                cuenta.saldo_pendiente -= monto_aplicar

                # Actualizar estado según el saldo restante
                if cuenta.saldo_pendiente <= 0:
                    cuenta.estado = "pagada"
                    cuenta.saldo_pendiente = Decimal("0.00")
                else:
                    cuenta.estado = "parcial"

                # Un pago por cada factura afectada, con su ingreso en caja/banco: sin esto el
                # abono bajaba los saldos pero el dinero no quedaba registrado en ningun lado.
                pagos_creados.append(
                    PagoBCVService._registrar_pago_bcv(
                        session,
                        cuenta,
                        monto_aplicar,
                        metodo_pago=metodo_pago,
                        moneda="USD",
                        monto_bolivares=monto_aplicado_bs,
                        tasa_cambio=tasa_cambio.quantize(Decimal("0.01")) if tasa_cambio else None,
                        id_cuenta_bancaria=id_cuenta_bancaria,
                        id_caja=id_caja,
                        id_tasa=id_tasa,
                        referencia=referencia,
                        descripcion=descripcion,
                        fecha_pago=fecha_pago_abono,
                        id_usuario=id_usuario,
                    )
                )

                # Actualizar observaciones de la factura si existe (truncando si es necesario)
                if cuenta.factura:
                    observaciones_actuales = cuenta.factura.observaciones_factura or ""
                    separador = " | " if observaciones_actuales else ""
                    nueva_observacion = f"{observaciones_actuales}{separador}{descripcion_auditoria}"

                    # Truncar a 255 caracteres si es necesario
                    if len(nueva_observacion) > 255:
                        nueva_observacion = nueva_observacion[:252] + "..."
                    cuenta.factura.observaciones_factura = nueva_observacion

                facturas_actualizadas.append(
                    {
                        "id_cuenta_por_cobrar": cuenta.id_cuenta_por_cobrar,
                        "id_factura": cuenta.id_factura,
                        "numero_factura": (cuenta.factura.numero_factura if cuenta.factura else "N/A"),
                        "monto_aplicado": monto_aplicar,
                        "monto_aplicado_bs": monto_aplicado_bs,
                        "saldo_restante_factura": cuenta.saldo_pendiente,
                        "estado_resultante": cuenta.estado,
                        "descripcion_auditoria": descripcion_auditoria,
                    }
                )

                # Actualizar monto restante
                monto_restante -= monto_aplicar

            # La caja y el banco registran UN solo ingreso por el abono: _registrar_pago_bcv
            # crea un movimiento por cada cuenta amortizada y aqui se fusionan -- el dinero
            # entro una sola vez, no por factura.
            if id_caja is not None:
                PagoBCVService._consolidar_movimientos_caja_abono(session, pagos_creados)
            if id_cuenta_bancaria is not None:
                PagoBCVService._consolidar_movimientos_banco_abono(session, pagos_creados)

            # Si hay sobreabono, crear nota de crédito como saldo a favor del cliente
            nota_credito_id = None
            # Si algo de esto falla, falla todo el abono: antes se tragaba el error y el
            # excedente quedaba sin nota y sin ingreso. Numeracion NC-xxxxxx via
            # _crear_nota_credito_cliente: el "ABV-<segundo actual>" anterior chocaba si dos
            # sobreabonos caian en el mismo segundo.
            if es_sobreabono and saldo_restante > 0:
                cliente = session.get(Cliente, id_cliente)
                if cliente is None:
                    raise ValueError("Cliente no encontrado")
                cuenta_destino = cuenta_bancaria if id_cuenta_bancaria is not None else None
                nota_credito = NotaCreditoService._crear_nota_credito_cliente(
                    session,
                    id_cliente=id_cliente,
                    id_factura_origen=None,
                    monto=saldo_restante,
                    # El motivo es la descripcion del saldo a favor: como entro el
                    # dinero (Bs./tasa/banco, Zelle, USDT), no un texto generico.
                    motivo=descripcion_abono_saldo_favor(
                        metodo_pago,
                        cuenta_destino,
                        (saldo_restante * tasa_cambio).quantize(Decimal("0.01")) if tasa_cambio else None,
                        tasa_cambio,
                    ),
                    id_usuario=id_usuario,
                    # Vinculo con el abono: el estado de cuenta suma este monto a la
                    # fila del pago para mostrar lo exacto que el cliente entrego.
                    fecha_pago_origen=fecha_pago_abono,
                    es_bcv=True,
                )
                nota_credito_id = nota_credito.id_nota_credito

                # El excedente tambien entro a la caja/cuenta (queda como saldo a favor
                # del cliente en la nota de credito) -- si no se registra, la caja/banco
                # quedaria corta por esa diferencia.
                descripcion_sobreabono = f"Sobreabono BCV (saldo a favor) de {cliente.nombre_razon_social}"
                if descripcion:
                    descripcion_sobreabono += f" - {descripcion}"
                descripcion_sobreabono = descripcion_sobreabono[:255]
                if id_cuenta_bancaria is not None:
                    BancoService._registrar_ingreso_excedente(
                        session,
                        id_cuenta=id_cuenta_bancaria,
                        monto=saldo_restante,
                        descripcion=descripcion_sobreabono,
                        id_usuario=id_usuario,
                        fecha=datetime.now(),
                        monto_bolivares=(saldo_restante * tasa_cambio).quantize(Decimal("0.01"))
                        if tasa_cambio
                        else None,
                        tasa_cambio=tasa_cambio.quantize(Decimal("0.01")) if tasa_cambio else None,
                    )
                else:
                    CajaService._registrar_ingreso_excedente(
                        session,
                        id_caja=id_caja,
                        monto=saldo_restante,
                        descripcion=descripcion_sobreabono,
                        id_usuario=id_usuario,
                        fecha=datetime.now(),
                    )

                logger.info(
                    "BCV - Nota de crédito creada por sobreabono: cliente=%s monto=%s metodo=%s nota_id=%s",
                    id_cliente,
                    saldo_restante,
                    metodo_pago,
                    nota_credito_id,
                )

            # Commit de la transacción
            session.commit()

            # Registrar evento de auditoría general
            AuditoriaService.registrar_evento(
                session,
                id_usuario=id_usuario,
                accion="ABONO_GENERAL_CLIENTE_BCV",
                modulo="TESORERIA",
                detalle={
                    "id_cliente": id_cliente,
                    "monto_abono": str(monto_abono),
                    "tasa_cambio": str(tasa_cambio) if tasa_cambio is not None else None,
                    "monto_total_aplicado": str(monto_a_aplicar),
                    "saldo_restante": str(saldo_restante),
                    "es_sobreabono": es_sobreabono,
                    "facturas_actualizadas": len(facturas_actualizadas),
                    "nota_credito_id": nota_credito_id,
                },
            )

            logger.info(
                "BCV - Abono general aplicado exitosamente: cliente=%s monto=%s tasas=%s facturas=%s",
                id_cliente,
                monto_abono,
                tasa_cambio,
                len(facturas_actualizadas),
            )

            return {
                "facturas_actualizadas": facturas_actualizadas,
                "monto_total_aplicado": monto_a_aplicar,
                "saldo_restante": saldo_restante,
                "es_sobreabono": es_sobreabono,
                "nota_credito_id": nota_credito_id,
            }

        except Exception as e:
            session.rollback()
            if _es_deadlock(e):
                raise  # la UI lo reintenta (reintentar_en_deadlock); envuelto en ValueError nunca lo veia
            logger.error(f"BCV - Error al aplicar abono general: {e}")
            raise ValueError(f"Error al aplicar abono general BCV: {str(e)}") from e

    @staticmethod
    def _consolidar_movimientos_caja_abono(session: Session, pagos: list[PagoCobroBCV]) -> None:
        """Un abono general genera un pagos_cobros_bcv por cada cuenta amortizada y
        _registrar_pago_bcv crea un caja_movimientos por cada uno. La caja debe mostrar UN
        solo ingreso por el dinero recibido: se conserva el primer movimiento con la suma
        de todos y se eliminan los demas (mismo cliente, fecha, referencia y descripcion,
        asi que el texto queda identico)."""
        if len(pagos) < 2:
            return
        movimientos = (
            session.query(CajaMovimiento)
            .filter(CajaMovimiento.id_pago_cobro_bcv.in_([p.id_pago_cobro_bcv for p in pagos]))
            .order_by(CajaMovimiento.id_movimiento)
            .all()
        )
        if len(movimientos) < 2:
            return
        primero = movimientos[0]
        primero.monto_movimiento = sum((m.monto_movimiento or Decimal("0")) for m in movimientos)
        # El texto de cada movimiento nombra su factura (" - Fact. FV-..."); el consolidado
        # cubre varias, asi que se quita ese segmento y queda cliente + descripcion del abono.
        primero.descripcion_movimiento = re.sub(
            r"\s+-\s+Fact\.\s+.+?(?=\s+-\s|$)", "", primero.descripcion_movimiento or ""
        )[:255]
        for movimiento in movimientos[1:]:
            session.delete(movimiento)
        session.flush()

    @staticmethod
    def _consolidar_movimientos_banco_abono(session: Session, pagos: list[PagoCobroBCV]) -> None:
        """Igual que _consolidar_movimientos_caja_abono pero para banco_movimientos:
        un solo 'abono' por el monto total del abono, no uno por cuenta amortizada."""
        if len(pagos) < 2:
            return
        movimientos = (
            session.query(BancoMovimiento)
            .filter(BancoMovimiento.id_pago_cobro_bcv.in_([p.id_pago_cobro_bcv for p in pagos]))
            .order_by(BancoMovimiento.id_movimiento)
            .all()
        )
        if len(movimientos) < 2:
            return
        primero = movimientos[0]
        primero.monto_movimiento = sum((m.monto_movimiento or Decimal("0")) for m in movimientos)
        if any(m.monto_bolivares is not None for m in movimientos):
            primero.monto_bolivares = sum((m.monto_bolivares or Decimal("0")) for m in movimientos)
        # Mismo motivo que en caja: el consolidado cubre varias facturas, no se nombra una.
        primero.descripcion_movimiento = re.sub(
            r"\s+-\s+Fact\.\s+.+?(?=\s+-\s|$)", "", primero.descripcion_movimiento or ""
        )[:255]
        for movimiento in movimientos[1:]:
            session.delete(movimiento)
        session.flush()
