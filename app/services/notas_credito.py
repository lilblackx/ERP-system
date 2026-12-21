import logging
from collections.abc import Iterable
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session, aliased, joinedload

from app.db.models import (
    AplicacionNotaCreditoCliente,
    AplicacionNotaCreditoProveedor,
    Caja,
    Cliente,
    Compra,
    CuentaBancaria,
    CuentaPorCobrar,
    CuentaPorCobrarBCV,
    CuentaPorPagar,
    DevolucionNotaCredito,
    FacturaVenta,
    NotaCreditoCliente,
    NotaCreditoProveedor,
    Proveedor,
    Usuario,
)
from app.services.auditoria import AuditoriaService
from app.services.correlativos import siguiente_numero
from app.services.paginacion import paginar
from app.services.permisos import require_permiso
from app.services.tesoreria import BancoService, CajaService

logger = logging.getLogger(__name__)

_TAMANO_LOTE_IN = 1000  # SQL Server limita los parametros de una consulta


def _dia(fecha) -> str:
    return fecha.strftime("%d/%m/%Y") if fecha else "sin fecha"


def describir_origen_nota(fecha_pago_origen, numero_factura_origen: str | None, motivo: str | None) -> str:
    """De donde salio el saldo a favor de una nota, en palabras que entienda el cliente."""
    if fecha_pago_origen is not None:
        return f"pago por encima de la deuda del {_dia(fecha_pago_origen)}"
    if numero_factura_origen:
        return f"de la factura {numero_factura_origen}"
    return (motivo or "").strip() or "saldo a favor"


def describir_nota(numero: str, fecha_nota, fecha_pago_origen, numero_factura_origen, motivo) -> str:
    """'NC-000077 del 24/11/2026 (pago por encima de la deuda del 24/11/2026)'."""
    origen = describir_origen_nota(fecha_pago_origen, numero_factura_origen, motivo)
    return f"{numero} del {_dia(fecha_nota)} ({origen})"


def describir_aplicacion(aplicacion: dict, ya_en_abono: bool = False) -> str:
    """Texto unico de una aplicacion (relacion, historial, detalle de factura): de que nota salio y desde cuando,
    a que factura fue, cuanto, y si fue automatica. `aplicacion` es una fila de `consultar_aplicaciones_cliente`.
    `ya_en_abono`: la fila del pago que origino la nota ya trae ese dinero, asi que esta linea no resta de nuevo."""
    nota = describir_nota(
        aplicacion["numero_nota_credito"],
        aplicacion["fecha_nota"],
        aplicacion["fecha_pago_origen"],
        aplicacion["numero_factura_origen"],
        aplicacion["motivo"],
    )
    modo = "automática al facturar" if aplicacion["automatica"] else "manual"
    factura = aplicacion["numero_factura"] + (" (BCV)" if aplicacion.get("id_cuenta_bcv") else "")
    texto = f"Saldo a favor {nota} aplicado a {factura}: ${aplicacion['monto']:,.2f} ({modo})."
    if aplicacion["fecha_reversion"] is not None:
        return f"{texto} Devuelto a la nota el {_dia(aplicacion['fecha_reversion'])} por anulación: no cambia el saldo."
    if ya_en_abono:
        return f"{texto} Ya restado en ese pago."
    return texto


def descripcion_abono_saldo_favor(
    metodo_pago: str | None,
    cuenta_bancaria: CuentaBancaria | None,
    monto_bolivares: Decimal | None,
    tasa_cambio: Decimal | None,
) -> str:
    """Como entro el dinero del abono que dejo saldo a favor (cliente con saldo 0 o
    sobreabono): es el motivo de la nota de credito y aparece en la descripcion del
    estado de cuenta y en el historial. Transferencia y afines: 'Bs. <monto> - <tasa>
    - <banco>'; Zelle: 'Zelle <banco>'; Binance: 'USDT'; efectivo: 'Efectivo'. Si la
    cuenta destino es en dolares no hay equivalente en Bs que mostrar (mismo criterio
    que _descripcion_abono de reportes.py)."""
    metodo = (metodo_pago or "").strip().lower()
    if metodo == "binance":
        return "USDT"
    if metodo == "zelle":
        banco = _nombre_banco_cuenta(cuenta_bancaria)
        return f"Zelle {banco}" if banco else "Zelle"
    if metodo == "efectivo":
        return "Efectivo"
    banco = _nombre_banco_cuenta(cuenta_bancaria)
    moneda_cuenta = cuenta_bancaria.moneda if cuenta_bancaria is not None else None
    partes = []
    if moneda_cuenta != "USD":
        if monto_bolivares:
            partes.append(f"Bs. {float(monto_bolivares):,.2f}")
        if tasa_cambio is not None:
            partes.append(f"{float(tasa_cambio):,.2f}")
    if banco:
        partes.append(banco)
    if partes:
        return " - ".join(partes)
    return (metodo_pago or "pago").replace("_", " ").capitalize()


def _nombre_banco_cuenta(cuenta_bancaria: CuentaBancaria | None) -> str | None:
    if cuenta_bancaria is None:
        return None
    if cuenta_bancaria.banco is not None and cuenta_bancaria.banco.nombre_banco:
        return cuenta_bancaria.banco.nombre_banco
    return cuenta_bancaria.numero_cuenta


def consultar_aplicaciones_cliente(
    session: Session,
    desde: datetime | None = None,
    hasta: datetime | None = None,
    ids_factura: Iterable[int] | None = None,
    incluir_revertidas: bool = False,
) -> list[dict]:
    """Aplicaciones de notas de credito de cliente a facturas, de la tabla `aplicaciones_nota_credito_cliente`
    (migrations/0100 y 0109): aplicar una nota baja el saldo de la cuenta por cobrar sin crear un pago, y la fila es su
    constancia, escrita en la misma transaccion. De la mas antigua a la mas reciente.

    Con `ids_factura` solo se traen las dirigidas a esas facturas, por lotes. Las revertidas (factura anulada) no mueven
    saldos: solo se piden, con `incluir_revertidas`, para mostrarlas como constancia."""
    factura_destino = aliased(FacturaVenta)
    factura_origen = aliased(FacturaVenta)
    consulta = (
        session.query(
            AplicacionNotaCreditoCliente.id_aplicacion,
            AplicacionNotaCreditoCliente.fecha_aplicacion,
            AplicacionNotaCreditoCliente.monto,
            AplicacionNotaCreditoCliente.automatica,
            AplicacionNotaCreditoCliente.fecha_reversion,
            AplicacionNotaCreditoCliente.id_cuenta_por_cobrar_bcv,
            Usuario.nombre_usuario,
            NotaCreditoCliente.id_nota_credito,
            NotaCreditoCliente.numero_nota_credito,
            NotaCreditoCliente.fecha_creacion,
            NotaCreditoCliente.fecha_pago_origen,
            NotaCreditoCliente.motivo,
            factura_origen.numero_factura.label("numero_factura_origen"),
            CuentaPorCobrar.id_factura,
            factura_destino.numero_factura,
        )
        .join(NotaCreditoCliente, NotaCreditoCliente.id_nota_credito == AplicacionNotaCreditoCliente.id_nota_credito)
        .join(
            CuentaPorCobrar,
            CuentaPorCobrar.id_cuenta_por_cobrar == AplicacionNotaCreditoCliente.id_cuenta_por_cobrar,
        )
        .join(factura_destino, factura_destino.id_factura == CuentaPorCobrar.id_factura)
        .outerjoin(factura_origen, factura_origen.id_factura == NotaCreditoCliente.id_factura_origen)
        .outerjoin(Usuario, Usuario.id_usuario == AplicacionNotaCreditoCliente.aplicado_por)
    )
    if not incluir_revertidas:
        consulta = consulta.filter(AplicacionNotaCreditoCliente.fecha_reversion.is_(None))
    if desde is not None:
        consulta = consulta.filter(AplicacionNotaCreditoCliente.fecha_aplicacion >= desde)
    if hasta is not None:
        consulta = consulta.filter(AplicacionNotaCreditoCliente.fecha_aplicacion <= hasta)

    if ids_factura is None:
        filas = consulta.all()
    else:
        ids = sorted(set(ids_factura))
        filas = []
        for inicio in range(0, len(ids), _TAMANO_LOTE_IN):
            filas.extend(consulta.filter(CuentaPorCobrar.id_factura.in_(ids[inicio : inicio + _TAMANO_LOTE_IN])).all())

    filas.sort(key=lambda fila: (fila.fecha_aplicacion, fila.id_aplicacion))
    return [
        {
            "fecha": fila.fecha_aplicacion,
            "monto": fila.monto,
            "automatica": bool(fila.automatica),
            "fecha_reversion": fila.fecha_reversion,
            # La cuenta BCV cuya deuda bajo (None: bajo la cuenta normal de la factura).
            "id_cuenta_bcv": fila.id_cuenta_por_cobrar_bcv,
            "usuario": fila.nombre_usuario,
            "id_nota_credito": fila.id_nota_credito,
            "numero_nota_credito": fila.numero_nota_credito,
            "fecha_nota": fila.fecha_creacion,
            # fecha_pago del abono que dejo la nota como excedente (None en las demas).
            "fecha_pago_origen": fila.fecha_pago_origen,
            "motivo": fila.motivo,
            "numero_factura_origen": fila.numero_factura_origen,
            "id_factura": fila.id_factura,
            "numero_factura": fila.numero_factura,
        }
        for fila in filas
    ]


class NotaCreditoService:
    """Saldo a favor de un cliente/proveedor generado cuando se anula una factura/compra
    que ya tenia pagos aplicados. Ver la nota en VentaService.anular_factura() y
    CompraService.anular_compra() para por que existe: no revierte el pago original (ese
    dinero, y el movimiento de caja/banco que lo trajo, quedan intactos), solo deja
    constancia de que se le debe. Del lado cliente ya existen las dos formas de
    consumirla (2026-08-27): aplicar_nota_credito_cliente() (abono a otra factura del
    mismo cliente, transferencia contable interna, sin mover caja/banco) y
    devolver_nota_credito_cliente() (egreso real de efectivo/banco, SIEMPRE con
    autorizacion de supervisor). Del lado proveedor, simetrico:
    aplicar_nota_credito_proveedor() (descuenta de otra cuenta por pagar del mismo
    proveedor, sin mover caja/banco) y reembolsar_nota_credito_proveedor() (el proveedor
    nos devuelve el dinero: ingreso real a caja/banco).

    NotaCreditoCliente es un documento fiscal que la empresa emite (reduce lo que el
    cliente le debe): tiene numero_nota_credito correlativo, igual que numero_factura,
    para poder reportarlo al SENIAT cuando se solicite -- ver listar_notas_credito_clientes().

    NotaCreditoProveedor NO es un documento fiscal nuestro: si anulamos una compra ya
    pagada, quien debe emitir la nota de credito es el proveedor hacia nosotros, no al
    reves. Por eso no tiene correlativo -- es solo un registro interno de que se nos debe.
    """

    @staticmethod
    def _crear_nota_credito_cliente(
        session: Session,
        id_cliente: int,
        id_factura_origen: int | None,
        monto,
        motivo: str,
        id_usuario: int | None,
        fecha_pago_origen=None,
        es_bcv: bool | None = None,
    ) -> NotaCreditoCliente:
        """Nucleo sin commit propio -- para que VentaService.anular_factura() pueda crear
        la nota de credito en la MISMA transaccion atomica que la anulacion (antes cada una
        comiteaba por separado: si esta insercion fallaba -- p. ej. por la carrera de
        numero_nota_credito que esto tambien corrige -- la anulacion ya habia quedado
        comprometida sin su compensacion, y el dinero que el cliente ya pago desaparecia
        contablemente sin dejar rastro ni forma de revertir)."""
        monto = Decimal(str(monto))
        if monto <= 0:
            raise ValueError("monto debe ser mayor a cero")
        if es_bcv is None:  # sin indicarlo, la cartera la define la factura de la que sale
            es_bcv = (
                id_factura_origen is not None
                and session.query(CuentaPorCobrarBCV.id_cuenta_por_cobrar)
                .filter(CuentaPorCobrarBCV.id_factura == id_factura_origen)
                .first()
                is not None
            )

        nota = NotaCreditoCliente(
            # Del correlativo (migrations/0107) y no del IDENTITY: es un documento fiscal y el IDENTITY salta de
            # bloque cuando SQL Server se apaga de golpe. Va en esta misma transaccion: si revierte, no se quema.
            numero_nota_credito=f"NC-{siguiente_numero(session, 'nota_credito_cliente'):06d}",
            id_cliente=id_cliente,
            id_factura_origen=id_factura_origen,
            monto=monto,
            saldo_disponible=monto,
            motivo=motivo,
            estado="disponible",
            fecha_pago_origen=fecha_pago_origen,
            es_bcv=es_bcv,
            creado_por=id_usuario,
        )
        session.add(nota)
        session.flush()
        return nota

    @staticmethod
    def notas_con_saldo(
        session: Session, id_cliente: int, *, es_bcv: bool, bloquear: bool = False
    ) -> list[NotaCreditoCliente]:
        """Notas de esa cartera (BCV o normal) con saldo sin usar, la mas antigua primero (orden en que se consumen).
        Con `bloquear` toma UPDLOCK, igual que aplicar/devolver: nadie mas puede gastar esas notas hasta el commit."""
        consulta = (
            select(NotaCreditoCliente)
            .where(
                NotaCreditoCliente.id_cliente == id_cliente,
                NotaCreditoCliente.es_bcv == es_bcv,
                NotaCreditoCliente.estado == "disponible",
                NotaCreditoCliente.saldo_disponible > 0,
            )
            .order_by(NotaCreditoCliente.fecha_creacion, NotaCreditoCliente.id_nota_credito)
        )
        if bloquear:
            consulta = consulta.with_hint(NotaCreditoCliente, "WITH (UPDLOCK, ROWLOCK)", dialect_name="mssql")
        return list(session.execute(consulta.execution_options(populate_existing=True)).scalars())

    @staticmethod
    def saldos_a_favor_por_cliente(
        session: Session, ids_cliente: Iterable[int] | None = None, *, es_bcv: bool
    ) -> dict[int, Decimal]:
        """Saldo a favor vigente de esa cartera (BCV o normal) por cliente, sumado de sus notas: la unica fuente. Las
        columnas `saldo_favor` de las cuentas son copias que no cubren a un cliente sin cuentas (anticipo) ni a una
        cuenta creada despues de la nota, y los paneles mostraban $0 a quien tenia dinero a favor."""
        consulta = (
            select(NotaCreditoCliente.id_cliente, func.sum(NotaCreditoCliente.saldo_disponible))
            .where(
                NotaCreditoCliente.es_bcv == es_bcv,
                NotaCreditoCliente.estado == "disponible",
                NotaCreditoCliente.saldo_disponible > 0,
            )
            .group_by(NotaCreditoCliente.id_cliente)
        )
        if ids_cliente is None:
            return dict(session.execute(consulta).all())
        ids = sorted(set(ids_cliente))
        saldos: dict[int, Decimal] = {}
        for inicio in range(0, len(ids), _TAMANO_LOTE_IN):
            lote = ids[inicio : inicio + _TAMANO_LOTE_IN]
            saldos.update(session.execute(consulta.where(NotaCreditoCliente.id_cliente.in_(lote))).all())
        return saldos

    @staticmethod
    def resumen_saldo_a_favor(session: Session, notas: list[NotaCreditoCliente]) -> list[dict]:
        """Numero, fecha, origen y saldo de cada nota, para mostrar ANTES de facturar de donde saldra el dinero."""
        resumen = []
        for nota in notas:
            origen = session.get(FacturaVenta, nota.id_factura_origen) if nota.id_factura_origen else None
            resumen.append(
                {
                    "numero_nota_credito": nota.numero_nota_credito,
                    "fecha_nota": nota.fecha_creacion,
                    "saldo": nota.saldo_disponible,
                    "descripcion": describir_nota(
                        nota.numero_nota_credito,
                        nota.fecha_creacion,
                        nota.fecha_pago_origen,
                        origen.numero_factura if origen else None,
                        nota.motivo,
                    ),
                }
            )
        return resumen

    @staticmethod
    def _aplicar_saldo_a_favor(
        session: Session,
        notas: list[NotaCreditoCliente],
        cxc: CuentaPorCobrar,
        id_usuario: int | None,
        fecha: datetime,
        cuenta_bcv: CuentaPorCobrarBCV | None = None,
    ) -> list[dict]:
        """Consume `notas` (bloqueadas, ver notas_con_saldo) contra la deuda de una factura recien emitida, hasta
        cubrirla o agotarlas. La deuda es la de `cuenta_bcv` en una factura BCV (en dolares, 1 a 1, como sus cobros) y
        la de `cxc` en las demas. Sin commit ni permiso propios: es parte de la emision, ya autorizada, y va en su
        misma transaccion. Devuelve lo aplicado, nota por nota."""
        # Los datos para describir cada nota se leen antes de consumirla.
        resumen = NotaCreditoService.resumen_saldo_a_favor(session, notas)
        deuda = cuenta_bcv if cuenta_bcv is not None else cxc
        aplicado = []
        for nota, datos in zip(notas, resumen, strict=True):
            if deuda.saldo_pendiente <= 0:
                break
            monto = min(nota.saldo_disponible, deuda.saldo_pendiente)
            nota.saldo_disponible -= monto
            if nota.saldo_disponible == 0:
                nota.estado = "aplicada"
            deuda.saldo_pendiente -= monto
            deuda.estado = "pagada" if deuda.saldo_pendiente == 0 else "parcial"
            session.add(
                AplicacionNotaCreditoCliente(
                    id_nota_credito=nota.id_nota_credito,
                    id_cuenta_por_cobrar=cxc.id_cuenta_por_cobrar,
                    id_cuenta_por_cobrar_bcv=cuenta_bcv.id_cuenta_por_cobrar if cuenta_bcv is not None else None,
                    monto=monto,
                    # La hora de la factura y no GETDATE(): con el reloj de SQL Server atrasado la aplicacion
                    # saldria en la relacion ANTES de la factura a la que se aplico.
                    fecha_aplicacion=fecha,
                    aplicado_por=id_usuario,
                    automatica=True,
                )
            )
            aplicado.append(
                {
                    "numero_nota_credito": nota.numero_nota_credito,
                    "fecha_nota": datos["fecha_nota"],
                    "descripcion": datos["descripcion"],
                    "monto": monto,
                    "saldo_restante_nota": nota.saldo_disponible,
                }
            )
        session.flush()
        return aplicado

    @staticmethod
    def _revertir_aplicaciones(session: Session, id_cuenta_por_cobrar: int, id_usuario: int | None) -> list[dict]:
        """Al anular una factura, cada monto aplicado VUELVE a la nota de la que salio: conserva su numero y su fecha,
        y no se emite otro documento. La aplicacion queda marcada como revertida (no se borra). Sin commit propio."""
        aplicaciones = (
            session.query(AplicacionNotaCreditoCliente)
            .filter(
                AplicacionNotaCreditoCliente.id_cuenta_por_cobrar == id_cuenta_por_cobrar,
                AplicacionNotaCreditoCliente.fecha_reversion.is_(None),
            )
            .order_by(AplicacionNotaCreditoCliente.id_aplicacion)
            .all()
        )
        ahora = datetime.now()
        repuesto = []
        for aplicacion in aplicaciones:
            nota = session.execute(
                select(NotaCreditoCliente)
                .where(NotaCreditoCliente.id_nota_credito == aplicacion.id_nota_credito)
                .with_hint(NotaCreditoCliente, "WITH (UPDLOCK, ROWLOCK)", dialect_name="mssql")
                .execution_options(populate_existing=True)
            ).scalar_one()
            nota.saldo_disponible += aplicacion.monto
            nota.estado = "disponible"
            aplicacion.fecha_reversion = ahora
            aplicacion.revertida_por = id_usuario
            repuesto.append({"numero_nota_credito": nota.numero_nota_credito, "monto": aplicacion.monto})
            # Dentro del bucle y no al final: la sesion no hace autoflush, y si la siguiente aplicacion es de la
            # MISMA nota, releerla pisaria en memoria lo recien repuesto (se perdia dinero).
            session.flush()
        return repuesto

    @staticmethod
    def _revertir_aplicaciones_proveedor(
        session: Session, id_cuenta_por_pagar: int, id_usuario: int | None
    ) -> list[dict]:
        """Espejo de _revertir_aplicaciones del lado de compras: al anular la compra, cada monto aplicado vuelve a la
        nota de proveedor de la que salio. Sin commit propio."""
        aplicaciones = (
            session.query(AplicacionNotaCreditoProveedor)
            .filter(
                AplicacionNotaCreditoProveedor.id_cuenta_por_pagar == id_cuenta_por_pagar,
                AplicacionNotaCreditoProveedor.fecha_reversion.is_(None),
            )
            .order_by(AplicacionNotaCreditoProveedor.id_aplicacion)
            .all()
        )
        ahora = datetime.now()
        repuesto = []
        for aplicacion in aplicaciones:
            nota = session.execute(
                select(NotaCreditoProveedor)
                .where(NotaCreditoProveedor.id_nota_credito == aplicacion.id_nota_credito)
                .with_hint(NotaCreditoProveedor, "WITH (UPDLOCK, ROWLOCK)", dialect_name="mssql")
                .execution_options(populate_existing=True)
            ).scalar_one()
            nota.saldo_disponible += aplicacion.monto
            nota.estado = "disponible"
            aplicacion.fecha_reversion = ahora
            aplicacion.revertida_por = id_usuario
            repuesto.append({"id_nota_credito": nota.id_nota_credito, "monto": aplicacion.monto})
            # Dentro del bucle y no al final: la sesion no hace autoflush, y si la siguiente aplicacion es de la
            # MISMA nota, releerla pisaria en memoria lo recien repuesto (se perdia dinero).
            session.flush()
        return repuesto

    @staticmethod
    def crear_nota_credito_cliente(
        session: Session,
        id_cliente: int,
        id_factura_origen: int,
        monto,
        motivo: str,
        id_usuario: int | None,
    ) -> NotaCreditoCliente:
        # El nucleo _crear_nota_credito_cliente() sigue sin su propio require_permiso --
        # es un efecto secundario interno de una accion ya autorizada, y
        # VentaService.anular_factura() lo llama directo (no pasa por aca) bajo su propio
        # require_permiso("ventas", "eliminar"). Este metodo PUBLICO si lo exige (migracion
        # 0048): es el punto de entrada que quedaria expuesto sin permiso si algun dia se
        # agrega un callsite de UI que lo llame directo, en vez de via anulacion.
        require_permiso(session, id_usuario, "notas_credito", "eliminar")
        nota = NotaCreditoService._crear_nota_credito_cliente(
            session,
            id_cliente=id_cliente,
            id_factura_origen=id_factura_origen,
            monto=monto,
            motivo=motivo,
            id_usuario=id_usuario,
        )
        session.commit()
        session.refresh(nota)

        logger.info(
            "Nota de credito %s generada: cliente=%s factura_origen=%s monto=%s usuario=%s",
            nota.numero_nota_credito,
            id_cliente,
            id_factura_origen,
            monto,
            id_usuario,
        )

        AuditoriaService.registrar_evento(
            session,
            id_usuario=id_usuario,
            accion="NOTA_CREDITO_CLIENTE",
            modulo="NOTAS_CREDITO",
            detalle={
                "numero_nota_credito": nota.numero_nota_credito,
                "id_cliente": id_cliente,
                "id_factura_origen": id_factura_origen,
                "monto": str(monto),
            },
        )
        return nota

    @staticmethod
    def aplicar_nota_credito_cliente(
        session: Session,
        id_nota_credito: int,
        id_factura_destino: int,
        monto,
        id_usuario: int | None,
    ) -> NotaCreditoCliente:
        """Aplica (total o parcialmente) una nota de credito disponible como abono a OTRA
        factura del MISMO cliente que todavia tenga saldo pendiente. Es una transferencia
        contable interna, no un pago real -- el dinero ya entro fisicamente cuando se
        cobro la factura que origino la nota (ver anular_factura), asi que esto NO crea un
        PagoCobro ni ningun movimiento de caja/banco nuevo. Por eso decrementa
        saldo_pendiente/estado de la CuentaPorCobrar destino a mano en vez de reusar
        PagoService._aplicar_pago_cobro (que exige exactamente un origen caja/cuenta y
        dispara trg_pagos_cobros_io, pensado para dinero que efectivamente se mueve)."""
        require_permiso(session, id_usuario, "notas_credito", "crear")

        monto = Decimal(str(monto))
        if monto <= 0:
            raise ValueError("El monto a aplicar debe ser mayor a cero")

        # WITH (UPDLOCK, ROWLOCK): mismo patron que C1/C18/C22/C24 -- evita que dos
        # aplicaciones concurrentes de la MISMA nota (o contra la MISMA factura destino)
        # pasen ambas la validacion de saldo antes de que ninguna haya comiteado.
        nota = session.execute(
            select(NotaCreditoCliente)
            .where(NotaCreditoCliente.id_nota_credito == id_nota_credito)
            .with_hint(NotaCreditoCliente, "WITH (UPDLOCK, ROWLOCK)", dialect_name="mssql")
        ).scalar_one_or_none()
        if nota is None:
            raise ValueError("Nota de credito no encontrada")
        if nota.estado != "disponible":
            raise ValueError(
                f"La nota de credito '{nota.numero_nota_credito}' no esta disponible (estado: {nota.estado})"
            )
        if monto > nota.saldo_disponible:
            raise ValueError(f"El monto {monto} excede el saldo disponible {nota.saldo_disponible} de la nota")

        factura_destino = session.get(FacturaVenta, id_factura_destino)
        if factura_destino is None:
            raise ValueError("Factura destino no encontrada")
        if factura_destino.id_cliente_factura != nota.id_cliente:
            raise ValueError("La nota de credito pertenece a otro cliente")
        if factura_destino.estado_factura == "ANULADA":
            raise ValueError("No se puede aplicar una nota de credito a una factura anulada")

        cxc = session.execute(
            select(CuentaPorCobrar)
            .where(CuentaPorCobrar.id_factura == id_factura_destino)
            .with_hint(CuentaPorCobrar, "WITH (UPDLOCK, ROWLOCK)", dialect_name="mssql")
        ).scalar_one_or_none()
        # En una factura BCV la deuda vive en su cuenta BCV (la normal queda en cero): se descuenta de ahi.
        cuenta_bcv = (
            session.execute(
                select(CuentaPorCobrarBCV)
                .where(CuentaPorCobrarBCV.id_factura == id_factura_destino)
                .with_hint(CuentaPorCobrarBCV, "WITH (UPDLOCK, ROWLOCK)", dialect_name="mssql")
            )
            .scalars()
            .first()
        )
        if nota.es_bcv != (cuenta_bcv is not None):
            cartera = "BCV" if nota.es_bcv else "normal"
            raise ValueError(
                f"La nota de credito '{nota.numero_nota_credito}' es saldo a favor {cartera}: "
                f"solo se puede aplicar a facturas {'BCV' if nota.es_bcv else 'normales'}"
            )
        deuda = cuenta_bcv if cuenta_bcv is not None else cxc
        if cxc is None or deuda.estado not in ("pendiente", "parcial", "vencida") or deuda.saldo_pendiente <= 0:
            raise ValueError("La factura destino no tiene saldo pendiente")
        if monto > deuda.saldo_pendiente:
            raise ValueError(
                f"El monto {monto} excede el saldo pendiente {deuda.saldo_pendiente} de la factura destino"
            )

        nota.saldo_disponible -= monto
        if nota.saldo_disponible == 0:
            nota.estado = "aplicada"

        deuda.saldo_pendiente -= monto
        deuda.estado = "pagada" if deuda.saldo_pendiente == 0 else "parcial"

        # La constancia de la aplicacion va en la MISMA transaccion que baja los saldos: o quedan las dos cosas o
        # ninguna. El estado de cuenta y el historial del cliente leen de esta tabla (antes, de un evento de Auditoria).
        session.add(
            AplicacionNotaCreditoCliente(
                id_nota_credito=nota.id_nota_credito,
                id_cuenta_por_cobrar=cxc.id_cuenta_por_cobrar,
                id_cuenta_por_cobrar_bcv=cuenta_bcv.id_cuenta_por_cobrar if cuenta_bcv is not None else None,
                monto=monto,
                aplicado_por=id_usuario,
            )
        )
        session.commit()
        session.refresh(nota)

        logger.info(
            "Nota de credito %s aplicada: monto=%s factura_destino=%s saldo_restante_nota=%s usuario=%s",
            nota.numero_nota_credito,
            monto,
            factura_destino.numero_factura,
            nota.saldo_disponible,
            id_usuario,
        )

        AuditoriaService.registrar_evento(
            session,
            id_usuario=id_usuario,
            accion="APLICACION_NOTA_CREDITO_CLIENTE",
            modulo="NOTAS_CREDITO",
            detalle={
                "numero_nota_credito": nota.numero_nota_credito,
                "id_factura_destino": id_factura_destino,
                "numero_factura_destino": factura_destino.numero_factura,
                "monto": str(monto),
                "saldo_restante_nota": str(nota.saldo_disponible),
            },
        )
        return nota

    @staticmethod
    def devolver_nota_credito_cliente(
        session: Session,
        id_nota_credito: int,
        monto,
        metodo_devolucion: str,
        id_autorizador: int | None,
        id_usuario: int | None,
        id_caja: int | None = None,
        id_cuenta_bancaria: int | None = None,
        referencia: str | None = None,
    ) -> NotaCreditoCliente:
        """Devuelve en efectivo/banco (total o parcialmente) el saldo disponible de una
        nota de credito -- a diferencia de aplicar_nota_credito_cliente() (transferencia
        contable interna), esto SI mueve dinero real: un egreso fechado HOY, no
        retroactivo al momento en que se genero la nota (ver docstring de la clase).

        A diferencia del vuelto de una venta (VentaService.emitir_factura), donde el
        efectivo es libre porque forma parte de la MISMA transaccion que ya se esta
        autorizando, una devolucion de nota de credito SIEMPRE exige autorizacion de un
        supervisor sin importar el metodo: es plata saliendo sin ninguna venta en curso
        que la explique, el escenario con mas riesgo de abuso de los dos. Por eso el
        autorizador necesita el permiso 'notas_credito'/'editar' -- distinto de
        'notas_credito'/'crear' (que ya tiene cualquiera que pueda iniciar la devolucion o
        aplicar una nota) -- para que autorizar sea realmente una segunda persona con un
        permiso que el cajero comun no tiene, mismo criterio que 'vueltos_bancarios'/
        'crear' es distinto de 'ventas'/'crear'.

        Reusa CajaService/BancoService._registrar_egreso_vuelto() tal cual (mismo
        movimiento real de caja/banco que el vuelto, solo cambia la descripcion) en vez de
        duplicar esa logica aca."""
        require_permiso(session, id_usuario, "notas_credito", "crear")

        monto = Decimal(str(monto))
        if monto <= 0:
            raise ValueError("El monto a devolver debe ser mayor a cero")
        if metodo_devolucion not in ("efectivo", "pago_movil", "transferencia"):
            raise ValueError("metodo_devolucion debe ser 'efectivo', 'pago_movil' o 'transferencia'")
        if id_autorizador is None:
            raise ValueError("La devolucion de una nota de credito requiere autorizacion de un supervisor")
        require_permiso(session, id_autorizador, "notas_credito", "editar")

        # WITH (UPDLOCK, ROWLOCK): mismo patron que aplicar_nota_credito_cliente() -- evita
        # que dos devoluciones concurrentes de la MISMA nota pasen ambas la validacion de
        # saldo antes de que ninguna haya comiteado.
        nota = session.execute(
            select(NotaCreditoCliente)
            .where(NotaCreditoCliente.id_nota_credito == id_nota_credito)
            .with_hint(NotaCreditoCliente, "WITH (UPDLOCK, ROWLOCK)", dialect_name="mssql")
        ).scalar_one_or_none()
        if nota is None:
            raise ValueError("Nota de credito no encontrada")
        if nota.estado != "disponible":
            raise ValueError(
                f"La nota de credito '{nota.numero_nota_credito}' no esta disponible (estado: {nota.estado})"
            )
        if monto > nota.saldo_disponible:
            raise ValueError(f"El monto {monto} excede el saldo disponible {nota.saldo_disponible} de la nota")

        fecha = datetime.now()
        # Obtener nombre del cliente para la descripción
        cliente = session.get(Cliente, nota.id_cliente)
        nombre_cliente = cliente.nombre_razon_social if cliente else "Desconocido"
        descripcion = f"Devolucion nota de credito {nota.numero_nota_credito} - {nombre_cliente}"

        if metodo_devolucion == "efectivo":
            if id_caja is None:
                raise ValueError("La devolucion en efectivo requiere indicar la caja de origen")
            caja = session.execute(
                select(Caja)
                .where(Caja.id_caja == id_caja)
                .with_hint(Caja, "WITH (UPDLOCK, ROWLOCK)", dialect_name="mssql")
            ).scalar_one_or_none()
            if caja is None:
                raise ValueError("Caja no encontrada")
            if caja.fecha_apertura is None or caja.fecha_cierre is not None:
                raise ValueError(f"La caja '{caja.nombre_caja}' no tiene un turno abierto")
            saldo_actual = CajaService.calcular_saldo_actual(session, id_caja)
            if saldo_actual < monto:
                raise ValueError(
                    f"La caja '{caja.nombre_caja}' no tiene saldo suficiente para la devolucion: "
                    f"disponible ${saldo_actual}, requerido ${monto}"
                )
            CajaService._registrar_egreso_vuelto(
                session,
                id_caja=id_caja,
                monto=monto,
                descripcion=descripcion,
                id_usuario=id_usuario,
                fecha=fecha,
            )
        else:
            if id_cuenta_bancaria is None:
                raise ValueError("La devolucion por pago movil/transferencia requiere una cuenta bancaria de origen")
            cuenta = session.get(CuentaBancaria, id_cuenta_bancaria)
            if cuenta is None:
                raise ValueError("Cuenta bancaria no encontrada")
            if cuenta.estado_cuenta != "ACTIVO":
                raise ValueError(f"La cuenta bancaria '{cuenta.numero_cuenta}' esta inactiva")
            BancoService.validar_cuenta_para_pago(session, id_cuenta_bancaria, metodo_devolucion)
            referencia = (referencia or "").strip()
            if len(referencia) < 4:
                raise ValueError(
                    "La devolucion por pago movil/transferencia requiere una referencia bancaria "
                    "de al menos 4 caracteres"
                )
            if len(referencia) > 50:
                raise ValueError("La referencia bancaria no puede superar 50 caracteres")
            BancoService._registrar_egreso_vuelto(
                session,
                id_cuenta=id_cuenta_bancaria,
                monto=monto,
                descripcion=descripcion,
                referencia=referencia,
                id_usuario=id_usuario,
                fecha=fecha,
            )

        nota.saldo_disponible -= monto
        if nota.saldo_disponible == 0:
            nota.estado = "devuelta"

        # La constancia de la devolucion va en la MISMA transaccion que baja el saldo y
        # registra el egreso en caja/banco: el estado de cuenta la lee de aqui como cargo.
        session.add(
            DevolucionNotaCredito(
                id_nota_credito=nota.id_nota_credito,
                monto=monto,
                metodo_devolucion=metodo_devolucion,
                devuelto_por=id_usuario,
                autorizado_por=id_autorizador,
            )
        )
        session.commit()
        session.refresh(nota)

        logger.info(
            "Nota de credito %s devuelta: monto=%s metodo=%s saldo_restante=%s autorizador=%s usuario=%s",
            nota.numero_nota_credito,
            monto,
            metodo_devolucion,
            nota.saldo_disponible,
            id_autorizador,
            id_usuario,
        )

        AuditoriaService.registrar_evento(
            session,
            id_usuario=id_usuario,
            accion="DEVOLUCION_NOTA_CREDITO_CLIENTE",
            modulo="NOTAS_CREDITO",
            detalle={
                "numero_nota_credito": nota.numero_nota_credito,
                "metodo_devolucion": metodo_devolucion,
                "monto": str(monto),
                "saldo_restante_nota": str(nota.saldo_disponible),
                "autorizado_por": id_autorizador,
            },
        )
        return nota

    @staticmethod
    def _crear_nota_credito_proveedor(
        session: Session,
        id_proveedor: int,
        id_compra_origen: int,
        monto,
        motivo: str,
        id_usuario: int | None,
    ) -> NotaCreditoProveedor:
        """Nucleo sin commit propio -- ver _crear_nota_credito_cliente(): mismo motivo,
        usado por CompraService.anular_compra() para la misma atomicidad. No tiene
        numero_nota_credito (ver docstring de la clase), asi que no hereda la carrera de
        correlativo que si tenia el lado cliente."""
        monto = Decimal(str(monto))
        if monto <= 0:
            raise ValueError("monto debe ser mayor a cero")

        nota = NotaCreditoProveedor(
            id_proveedor=id_proveedor,
            id_compra_origen=id_compra_origen,
            monto=monto,
            saldo_disponible=monto,
            motivo=motivo,
            estado="disponible",
            creado_por=id_usuario,
        )
        session.add(nota)
        session.flush()
        return nota

    @staticmethod
    def crear_nota_credito_proveedor(
        session: Session,
        id_proveedor: int,
        id_compra_origen: int,
        monto,
        motivo: str,
        id_usuario: int | None,
    ) -> NotaCreditoProveedor:
        # Mismo criterio que crear_nota_credito_cliente() (ver su comentario): el nucleo
        # privado no exige permiso (CompraService.anular_compra() ya lo hizo con
        # "compras"/"eliminar"), pero este metodo publico si (migracion 0048).
        require_permiso(session, id_usuario, "notas_credito", "eliminar")
        nota = NotaCreditoService._crear_nota_credito_proveedor(
            session,
            id_proveedor=id_proveedor,
            id_compra_origen=id_compra_origen,
            monto=monto,
            motivo=motivo,
            id_usuario=id_usuario,
        )
        session.commit()
        session.refresh(nota)

        logger.info(
            "Nota de credito de proveedor generada: proveedor=%s compra_origen=%s monto=%s usuario=%s",
            id_proveedor,
            id_compra_origen,
            monto,
            id_usuario,
        )

        AuditoriaService.registrar_evento(
            session,
            id_usuario=id_usuario,
            accion="NOTA_CREDITO_PROVEEDOR",
            modulo="NOTAS_CREDITO",
            detalle={
                "id_proveedor": id_proveedor,
                "id_compra_origen": id_compra_origen,
                "monto": str(monto),
            },
        )
        return nota

    @staticmethod
    def _bloquear_nota_proveedor_disponible(session: Session, id_nota_credito: int, monto: Decimal):
        """WITH (UPDLOCK, ROWLOCK): mismo patron que aplicar_nota_credito_cliente() --
        evita que dos consumos concurrentes de la MISMA nota pasen ambos la validacion de
        saldo antes de que ninguno haya comiteado."""
        nota = session.execute(
            select(NotaCreditoProveedor)
            .where(NotaCreditoProveedor.id_nota_credito == id_nota_credito)
            .with_hint(NotaCreditoProveedor, "WITH (UPDLOCK, ROWLOCK)", dialect_name="mssql")
        ).scalar_one_or_none()
        if nota is None:
            raise ValueError("Nota de credito de proveedor no encontrada")
        if nota.estado != "disponible":
            raise ValueError(f"La nota de credito no esta disponible (estado: {nota.estado})")
        if monto > nota.saldo_disponible:
            raise ValueError(f"El monto {monto} excede el saldo disponible {nota.saldo_disponible} de la nota")
        return nota

    @staticmethod
    def aplicar_nota_credito_proveedor(
        session: Session,
        id_nota_credito: int,
        id_cuenta_por_pagar: int,
        monto,
        id_usuario: int | None,
    ) -> NotaCreditoProveedor:
        """Descuenta (total o parcialmente) el saldo a favor de una nota de credito de
        proveedor de OTRA cuenta por pagar abierta del MISMO proveedor -- el caso tipico:
        el proveedor compensa lo que nos debe en su proxima factura. Igual que
        aplicar_nota_credito_cliente(), es una compensacion contable: no crea un
        PagoProveedor ni mueve caja/banco (el dinero ya salio cuando se pago la compra
        anulada que origino la nota), asi que decrementa saldo_pendiente/estado de la
        cuenta por pagar a mano en vez de pasar por trg_pagos_proveedores_io."""
        require_permiso(session, id_usuario, "notas_credito", "crear")

        monto = Decimal(str(monto))
        if monto <= 0:
            raise ValueError("El monto a aplicar debe ser mayor a cero")

        nota = NotaCreditoService._bloquear_nota_proveedor_disponible(session, id_nota_credito, monto)

        cxp = session.execute(
            select(CuentaPorPagar)
            .where(CuentaPorPagar.id_cuenta == id_cuenta_por_pagar)
            .with_hint(CuentaPorPagar, "WITH (UPDLOCK, ROWLOCK)", dialect_name="mssql")
        ).scalar_one_or_none()
        if cxp is None:
            raise ValueError("Cuenta por pagar no encontrada")
        compra_destino = session.get(Compra, cxp.id_compra)
        if compra_destino is None or compra_destino.id_proveedor != nota.id_proveedor:
            raise ValueError("La nota de credito pertenece a otro proveedor")
        if cxp.estado not in ("pendiente", "parcial", "vencida"):
            raise ValueError("La cuenta por pagar destino no tiene saldo pendiente")
        if monto > cxp.saldo_pendiente:
            raise ValueError(f"El monto {monto} excede el saldo pendiente {cxp.saldo_pendiente} de la cuenta por pagar")

        nota.saldo_disponible -= monto
        if nota.saldo_disponible == 0:
            nota.estado = "aplicada"

        cxp.saldo_pendiente -= monto
        cxp.estado = "pagada" if cxp.saldo_pendiente == 0 else "parcial"

        # La constancia va en la MISMA transaccion que baja los saldos (ver aplicar_nota_credito_cliente).
        session.add(
            AplicacionNotaCreditoProveedor(
                id_nota_credito=nota.id_nota_credito,
                id_cuenta_por_pagar=cxp.id_cuenta,
                monto=monto,
                aplicado_por=id_usuario,
            )
        )
        session.commit()
        session.refresh(nota)

        logger.info(
            "Nota de credito de proveedor %s aplicada: monto=%s compra_destino=%s saldo_restante=%s usuario=%s",
            nota.id_nota_credito,
            monto,
            compra_destino.numero_compra,
            nota.saldo_disponible,
            id_usuario,
        )
        AuditoriaService.registrar_evento(
            session,
            id_usuario=id_usuario,
            accion="APLICACION_NOTA_CREDITO_PROVEEDOR",
            modulo="NOTAS_CREDITO",
            detalle={
                "id_nota_credito": nota.id_nota_credito,
                "id_cuenta_por_pagar": id_cuenta_por_pagar,
                "numero_compra_destino": compra_destino.numero_compra,
                "monto": str(monto),
                "saldo_restante_nota": str(nota.saldo_disponible),
            },
        )
        return nota

    @staticmethod
    def reembolsar_nota_credito_proveedor(
        session: Session,
        id_nota_credito: int,
        monto,
        metodo_reembolso: str,
        id_usuario: int | None,
        id_caja: int | None = None,
        id_cuenta_bancaria: int | None = None,
        referencia: str | None = None,
    ) -> NotaCreditoProveedor:
        """Registra que el proveedor nos devolvio (total o parcialmente) el dinero de una
        nota de credito: ingreso real, fechado HOY, a la caja (efectivo, con turno
        abierto) o a la cuenta bancaria (pago movil/transferencia, con referencia). A
        diferencia de devolver_nota_credito_cliente() no exige supervisor: aca el dinero
        ENTRA, no sale, y no hay riesgo de que alguien se lo lleve."""
        require_permiso(session, id_usuario, "notas_credito", "crear")

        monto = Decimal(str(monto))
        if monto <= 0:
            raise ValueError("El monto del reembolso debe ser mayor a cero")
        if metodo_reembolso not in ("efectivo", "pago_movil", "transferencia"):
            raise ValueError("metodo_reembolso debe ser 'efectivo', 'pago_movil' o 'transferencia'")

        nota = NotaCreditoService._bloquear_nota_proveedor_disponible(session, id_nota_credito, monto)

        fecha = datetime.now()
        proveedor = session.get(Proveedor, nota.id_proveedor)
        nombre_proveedor = proveedor.nombre_razon_social if proveedor else "Desconocido"
        compra_origen = session.get(Compra, nota.id_compra_origen)
        numero_compra = compra_origen.numero_compra if compra_origen else str(nota.id_compra_origen)
        descripcion = f"Reembolso de proveedor {nombre_proveedor} - compra anulada {numero_compra}"

        if metodo_reembolso == "efectivo":
            if id_caja is None:
                raise ValueError("El reembolso en efectivo requiere indicar la caja de destino")
            caja = session.get(Caja, id_caja)
            if caja is None:
                raise ValueError("Caja no encontrada")
            if caja.fecha_apertura is None or caja.fecha_cierre is not None:
                raise ValueError(f"La caja '{caja.nombre_caja}' no tiene un turno abierto")
            CajaService._registrar_ingreso_excedente(
                session,
                id_caja=id_caja,
                monto=monto,
                descripcion=descripcion,
                id_usuario=id_usuario,
                fecha=fecha,
            )
        else:
            if id_cuenta_bancaria is None:
                raise ValueError("El reembolso por pago movil/transferencia requiere una cuenta bancaria de destino")
            cuenta = session.get(CuentaBancaria, id_cuenta_bancaria)
            if cuenta is None:
                raise ValueError("Cuenta bancaria no encontrada")
            if cuenta.estado_cuenta != "ACTIVO":
                raise ValueError(f"La cuenta bancaria '{cuenta.numero_cuenta}' esta inactiva")
            referencia = (referencia or "").strip()
            if len(referencia) < 4:
                raise ValueError(
                    "El reembolso por pago movil/transferencia requiere una referencia bancaria "
                    "de al menos 4 caracteres"
                )
            if len(referencia) > 50:
                raise ValueError("La referencia bancaria no puede superar 50 caracteres")
            BancoService._registrar_ingreso_excedente(
                session,
                id_cuenta=id_cuenta_bancaria,
                monto=monto,
                descripcion=descripcion,
                id_usuario=id_usuario,
                fecha=fecha,
                referencia=referencia,
            )

        nota.saldo_disponible -= monto
        if nota.saldo_disponible == 0:
            nota.estado = "devuelta"

        session.commit()
        session.refresh(nota)

        logger.info(
            "Nota de credito de proveedor %s reembolsada: monto=%s metodo=%s saldo_restante=%s usuario=%s",
            nota.id_nota_credito,
            monto,
            metodo_reembolso,
            nota.saldo_disponible,
            id_usuario,
        )
        AuditoriaService.registrar_evento(
            session,
            id_usuario=id_usuario,
            accion="REEMBOLSO_NOTA_CREDITO_PROVEEDOR",
            modulo="NOTAS_CREDITO",
            detalle={
                "id_nota_credito": nota.id_nota_credito,
                "metodo_reembolso": metodo_reembolso,
                "monto": str(monto),
                "saldo_restante_nota": str(nota.saldo_disponible),
            },
        )
        return nota

    @staticmethod
    def listar_notas_credito_proveedor_disponibles(
        session: Session, id_proveedor: int | None = None, id_usuario: int | None = None
    ) -> list[NotaCreditoProveedor]:
        """Notas de credito de proveedor con saldo por usar (para Cuentas por Pagar), con
        proveedor y compra de origen ya cargados."""
        require_permiso(session, id_usuario, "notas_credito", "ver")
        query = (
            session.query(NotaCreditoProveedor)
            .options(joinedload(NotaCreditoProveedor.proveedor), joinedload(NotaCreditoProveedor.compra_origen))
            .filter(NotaCreditoProveedor.estado == "disponible", NotaCreditoProveedor.saldo_disponible > 0)
        )
        if id_proveedor is not None:
            query = query.filter(NotaCreditoProveedor.id_proveedor == id_proveedor)
        return query.order_by(NotaCreditoProveedor.fecha_creacion).all()

    @staticmethod
    def listar_notas_credito_cliente(
        session: Session, id_cliente: int, id_usuario: int | None = None
    ) -> list[NotaCreditoCliente]:
        require_permiso(session, id_usuario, "notas_credito", "ver")
        return (
            session.query(NotaCreditoCliente)
            .filter(NotaCreditoCliente.id_cliente == id_cliente)
            .order_by(NotaCreditoCliente.fecha_creacion.desc())
            .all()
        )

    @staticmethod
    def listar_notas_credito_clientes(
        session: Session,
        fecha_desde: date | datetime | None = None,
        fecha_hasta: date | datetime | None = None,
        id_cliente: int | None = None,
        estado: str | None = None,
        pagina: int = 1,
        por_pagina: int = 20,
        id_usuario: int | None = None,
    ) -> dict:
        """Reporte paginado con filtros -- pensado para armar lo que pida el SENIAT
        (rango de fechas, o todas las de un cliente) sin tener que consultar la tabla
        directamente. Ver listar_notas_credito_cliente() para el caso simple de listar
        las notas disponibles de un cliente puntual."""
        require_permiso(session, id_usuario, "notas_credito", "ver")
        query = session.query(NotaCreditoCliente)
        if fecha_desde:
            query = query.filter(NotaCreditoCliente.fecha_creacion >= fecha_desde)
        if fecha_hasta:
            query = query.filter(NotaCreditoCliente.fecha_creacion <= fecha_hasta)
        if id_cliente:
            query = query.filter(NotaCreditoCliente.id_cliente == id_cliente)
        if estado:
            query = query.filter(NotaCreditoCliente.estado == estado)

        return paginar(
            query,
            pagina,
            por_pagina,
            NotaCreditoCliente.numero_nota_credito.desc(),
            NotaCreditoCliente.id_nota_credito.desc(),
        )

    @staticmethod
    def listar_notas_credito_proveedor(
        session: Session, id_proveedor: int, id_usuario: int | None = None
    ) -> list[NotaCreditoProveedor]:
        require_permiso(session, id_usuario, "notas_credito", "ver")
        return (
            session.query(NotaCreditoProveedor)
            .filter(NotaCreditoProveedor.id_proveedor == id_proveedor)
            .order_by(NotaCreditoProveedor.fecha_creacion.desc())
            .all()
        )
