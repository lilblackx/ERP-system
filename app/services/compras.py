import logging
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session, joinedload

from app.db.models import (
    AplicacionNotaCreditoProveedor,
    Caja,
    Compra,
    CompraDetalle,
    CompraOC,
    CompraOCDetalle,
    ControlDeTasa,
    CuentaPorPagar,
    Inventario,
    NotaRecepcionDetalle,
    PagoProveedor,
    Proveedor,
)
from app.services.auditoria import AuditoriaService
from app.services.busqueda_sql import contiene, patron_contiene
from app.services.correlativos import siguiente_numero
from app.services.db_utils import (
    _es_deadlock,
    _es_lock_timeout,
    aplicar_lock_timeout,
    traducir_error_trigger,
)
from app.services.notas_credito import NotaCreditoService
from app.services.paginacion import paginar
from app.services.permisos import require_permiso
from app.services.tesoreria import BancoService, CajaService
from app.services.ventas import _convertir_a_usd

logger = logging.getLogger(__name__)

METODOS_QUE_REQUIEREN_CAJA = {"efectivo"}
TOLERANCIA_CENTAVO = Decimal("0.01")


def _generar_numero_compra(session: Session) -> str:
    return f"OC-{siguiente_numero(session, 'compra'):06d}"


def _validar_items(items: list[dict]) -> None:
    if not items:
        raise ValueError("La compra debe tener al menos un item")
    for item in items:
        if not item.get("id_producto"):
            raise ValueError("Cada item requiere id_producto")
        if not item.get("cantidad") or Decimal(str(item["cantidad"])) <= 0:
            raise ValueError("Cada item requiere una cantidad mayor a cero")
        if item.get("costo_unitario") is None or Decimal(str(item["costo_unitario"])) <= 0:
            raise ValueError("Cada item requiere un costo_unitario mayor a cero")


def cantidades_por_facturar(session: Session, detalles_oc: list[CompraOCDetalle]) -> dict[int, Decimal]:
    """Lo que todavia se puede facturar de cada linea de OC: recibido - rechazado -
    facturado. compra_oc_detalle.cantidad_recibida es la cantidad BRUTA recibida
    (trg_nota_recepcion_detalle_ins suma tambien lo rechazado), asi que sin restar
    cantidad_rechazada se le terminaba pagando al proveedor mercancia devuelta. Lo usan
    crear_compra_desde_oc y CompraDesdeOCFormDialog, para que la UI ofrezca exactamente
    lo que el servicio acepta."""
    ids = [d.id_detalle for d in detalles_oc]
    rechazado_por_linea: dict[int, Decimal] = {}
    if ids:
        rechazado_por_linea = {
            id_oc_detalle: Decimal(str(total))
            for id_oc_detalle, total in session.query(
                NotaRecepcionDetalle.id_oc_detalle,
                func.coalesce(func.sum(NotaRecepcionDetalle.cantidad_rechazada), 0),
            )
            .filter(NotaRecepcionDetalle.id_oc_detalle.in_(ids))
            .group_by(NotaRecepcionDetalle.id_oc_detalle)
        }
    return {
        d.id_detalle: d.cantidad_recibida - rechazado_por_linea.get(d.id_detalle, Decimal("0")) - d.cantidad_facturada
        for d in detalles_oc
    }


def _exigir_credito_habilitado(proveedor: Proveedor) -> None:
    """Comprar a credito exige que el proveedor tenga dias_credito configurados (>0): 0 es
    'proveedor de contado', tal como lo dice el tooltip de Dias de Credito en
    proveedor_form_dialog.py. Mismo gate de elegibilidad que VentaService.emitir_factura hace
    con Cliente.dias_credito (ver docs/ESTADO_DEL_PROYECTO.md); antes el campo se guardaba pero
    nada lo consultaba."""
    if (proveedor.dias_credito or 0) <= 0:
        raise ValueError(
            f"El proveedor '{proveedor.nombre_razon_social}' no tiene dias de credito configurados "
            "y no se le puede comprar a credito (configurelos en Proveedores > Editar, o compre de contado)"
        )


class CompraService:
    @staticmethod
    def registrar_compra(
        session: Session,
        id_proveedor: int,
        id_usuario: int | None,
        condicion_pago: str,
        items: list[dict],
        fecha_vencimiento: date | None = None,
        id_tasa: int | None = None,
        observaciones: str | None = None,
        pago: dict | None = None,
    ) -> Compra:
        """`pago` (solo para condicion_pago='contado'): mismo shape que
        PagoLineaDialog.get_data() -- metodo_pago, moneda, monto_moneda_origen, id_caja,
        id_cuenta_bancaria, referencia. A diferencia de VentaService.emitir_factura, una
        compra de contado no admite vuelto ni pago parcial: el monto convertido a USD debe
        coincidir con el total de la compra (tolerancia de un centavo), porque quien paga
        aca es la propia empresa, no hay "excedente que devolver". El egreso de caja/banco
        se inserta DENTRO de esta misma transaccion atomica, reusando tal cual los helpers
        que ya existen para el vuelto bancario de facturacion (CajaService/BancoService.
        _registrar_egreso_vuelto) -- son genericos, no especificos de vuelto."""
        require_permiso(session, id_usuario, "compras", "crear")
        aplicar_lock_timeout(session)
        _validar_items(items)

        proveedor = session.get(Proveedor, id_proveedor)
        if proveedor is None:
            raise ValueError("Proveedor no encontrado")
        if proveedor.estado_proveedor != "ACTIVO":
            raise ValueError(f"El proveedor '{proveedor.nombre_razon_social}' esta inactivo")

        if condicion_pago not in ("contado", "credito"):
            raise ValueError("condicion_pago debe ser 'contado' o 'credito'")

        # Mismo criterio que VentaService.emitir_factura: si el caller pasa un id_tasa
        # explicito, se valida su existencia de una vez aca -- antes, una compra a
        # credito con un id_tasa invalido lo dejaba pasar sin chequeo (el bloque de mas
        # abajo solo lo resuelve/valida para condicion_pago='contado', que es el unico
        # caso que necesita convertir un monto), y terminaba insertandose como FK
        # colgante en Compra.id_tasa_compra, para recien fallar con un error crudo de SQL
        # en el INSERT en vez de este ValueError legible.
        if id_tasa is not None and session.get(ControlDeTasa, id_tasa) is None:
            raise ValueError("Tasa de cambio no encontrada")

        # --- Validar que los productos existan y esten activos (agrupando repetidos) ---
        for id_producto in {item["id_producto"] for item in items}:
            producto = session.get(Inventario, id_producto)
            if producto is None:
                raise ValueError(f"Producto {id_producto} no encontrado")
            if producto.estado_producto != "ACTIVO":
                raise ValueError(f"El producto '{producto.nombre_producto}' esta inactivo")

        total_compra = sum(
            (Decimal(str(item["cantidad"])) * Decimal(str(item["costo_unitario"])) for item in items),
            Decimal("0.00"),
        )

        if condicion_pago == "credito":
            if pago is not None:
                raise ValueError("Una compra a credito no admite pago -- se paga despues contra la cuenta por pagar")
            _exigir_credito_habilitado(proveedor)
            # WITH (UPDLOCK, ROWLOCK): mismo patron que VentaService.emitir_factura con
            # Cliente -- sin esto, dos compras a credito concurrentes al MISMO proveedor
            # pueden ambas leer la misma deuda_actual antes de que ninguna haya
            # commiteado su propia CuentaPorPagar, pasar la validacion cada una por
            # separado, y juntas superar limite_credito.
            session.execute(
                select(Proveedor)
                .where(Proveedor.id_proveedor == id_proveedor)
                .with_hint(Proveedor, "WITH (UPDLOCK, ROWLOCK)", dialect_name="mssql")
            ).scalar_one()
            deuda_actual = (
                session.query(func.coalesce(func.sum(CuentaPorPagar.saldo_pendiente), 0))
                .join(Compra, Compra.id_compra == CuentaPorPagar.id_compra)
                .filter(
                    Compra.id_proveedor == id_proveedor,
                    CuentaPorPagar.estado.in_(("pendiente", "parcial", "vencida")),
                )
                .scalar()
            )
            if deuda_actual + total_compra > proveedor.limite_credito:
                raise ValueError(
                    f"Se excede el limite de credito otorgado por el proveedor: deuda actual {deuda_actual} + "
                    f"nueva compra {total_compra} > limite {proveedor.limite_credito}"
                )

        # id_tasa: mismo criterio que VentaService.emitir_factura -- si no se paso
        # explicitamente, se toma un snapshot de la tasa vigente (necesaria para convertir
        # el pago si viene en VES/COP). Se resuelve ANTES de validar el pago de contado.
        tasa_vigente = None
        if id_tasa is None:
            tasa_vigente = (
                session.query(ControlDeTasa)
                .order_by(ControlDeTasa.fecha_tasa.desc(), ControlDeTasa.id_tasa.desc())
                .first()
            )
            if tasa_vigente is not None:
                id_tasa = tasa_vigente.id_tasa
        elif condicion_pago == "contado":
            tasa_vigente = session.get(ControlDeTasa, id_tasa)

        caja_para_egreso = None
        id_cuenta_bancaria = None
        monto_usd = Decimal("0.00")
        if condicion_pago == "contado":
            if pago is None:
                raise ValueError("pago es requerido para una compra de contado")

            monto_origen = Decimal(str(pago["monto_moneda_origen"]))
            if monto_origen <= 0:
                raise ValueError("El monto del pago debe ser mayor a cero")
            monto_usd = _convertir_a_usd(monto_origen, pago["moneda"], tasa_vigente)
            if abs(monto_usd - total_compra) > TOLERANCIA_CENTAVO:
                raise ValueError(
                    f"El pago (${monto_usd}) no coincide con el total de la compra (${total_compra}); "
                    "una compra de contado se paga por el total exacto, sin vuelto"
                )

            id_caja = pago.get("id_caja")
            id_cuenta_bancaria = pago.get("id_cuenta_bancaria")
            if (id_caja is None) == (id_cuenta_bancaria is None):
                raise ValueError("El pago debe indicar exactamente un origen: id_caja o id_cuenta_bancaria")

            if pago["metodo_pago"] in METODOS_QUE_REQUIEREN_CAJA:
                if id_caja is None:
                    raise ValueError("Este metodo de pago requiere una caja")
                # Mismo lock que CajaService.abrir_caja/el vuelto bancario -- serializa dos
                # compras de contado concurrentes contra la misma caja.
                caja_para_egreso = session.execute(
                    select(Caja)
                    .where(Caja.id_caja == id_caja)
                    .with_hint(Caja, "WITH (UPDLOCK, ROWLOCK)", dialect_name="mssql")
                ).scalar_one_or_none()
                if caja_para_egreso is None:
                    raise ValueError("Caja no encontrada")
                saldo_actual = CajaService.calcular_saldo_actual(session, id_caja)
                if saldo_actual < monto_usd:
                    raise ValueError(
                        f"La caja '{caja_para_egreso.nombre_caja}' no tiene saldo suficiente: "
                        f"disponible ${saldo_actual}, requerido ${monto_usd}"
                    )

        # total_compra se inserta en 0.00 (la columna es NOT NULL sin DEFAULT) y se deja
        # que trg_compra_total_ins lo recalcule tras insertar las lineas. Si se insertara
        # ya con el total correcto, esa actualizacion del trigger no cambiaria el valor y
        # trg_compras_cxp (que solo abre la cuenta por pagar cuando total_compra SI cambia)
        # nunca se dispararia para compras a credito.
        compra = Compra(
            numero_compra=_generar_numero_compra(session),
            id_proveedor=id_proveedor,
            id_usuario_compra=id_usuario,
            fecha_emision=datetime.now(),
            total_compra=Decimal("0.00"),
            estado_compra="EMITIDA",
            condicion_pago=condicion_pago,
            fecha_vencimiento=fecha_vencimiento,
            id_tasa_compra=id_tasa,
            observaciones_compra=observaciones,
        )
        session.add(compra)
        session.flush()

        for item in items:
            session.add(
                CompraDetalle(
                    id_compra=compra.id_compra,
                    id_producto_compra=item["id_producto"],
                    descripcion=item.get("descripcion"),
                    cantidad_producto=item["cantidad"],
                    costo_unitario=item["costo_unitario"],
                    observaciones_item=item.get("observaciones"),
                )
            )

        # Egreso de contado: se inserta DESPUES de las lineas (ya paso por
        # trg_compra_total_ins) pero ANTES del commit, en la misma transaccion atomica --
        # si algo de esto falla, nada se persiste (mismo criterio que el vuelto bancario en
        # VentaService.emitir_factura). No se revierte en anular_compra: dinero ya movido no
        # se toca, mismo criterio que pagos ya aplicados a una compra a credito.
        if condicion_pago == "contado":
            descripcion = f"Pago de contado a proveedor por compra {compra.numero_compra}"
            if caja_para_egreso is not None:
                CajaService._registrar_egreso_vuelto(
                    session,
                    id_caja=caja_para_egreso.id_caja,
                    monto=monto_usd,
                    descripcion=descripcion,
                    id_usuario=id_usuario,
                    fecha=compra.fecha_emision,
                )
            else:
                BancoService._registrar_egreso_vuelto(
                    session,
                    id_cuenta=id_cuenta_bancaria,
                    monto=monto_usd,
                    descripcion=descripcion,
                    referencia=pago.get("referencia") or "",
                    id_usuario=id_usuario,
                    fecha=compra.fecha_emision,
                )

        try:
            session.commit()
        except Exception as e:
            session.rollback()
            if _es_deadlock(e):
                raise
            if _es_lock_timeout(e):
                raise ValueError(
                    "La operación tardó demasiado esperando acceso a un registro. Intente de nuevo."
                ) from e
            raise ValueError(traducir_error_trigger(e)) from e
        session.refresh(compra)

        logger.info(
            "Compra %s registrada: proveedor=%s condicion_pago=%s total=%s usuario=%s",
            compra.numero_compra,
            id_proveedor,
            condicion_pago,
            compra.total_compra,
            id_usuario,
        )

        AuditoriaService.registrar_evento(
            session,
            id_usuario=id_usuario,
            accion="REGISTRO_COMPRA",
            modulo="COMPRAS",
            detalle={
                "numero_compra": compra.numero_compra,
                "id_proveedor": id_proveedor,
                "condicion_pago": condicion_pago,
                "total_compra": str(compra.total_compra),
                "pago": ({"metodo_pago": pago["metodo_pago"], "moneda": pago["moneda"]} if pago else None),
            },
        )
        return compra

    @staticmethod
    def obtener_compra(session: Session, id_compra: int, id_usuario: int | None = None) -> dict:
        require_permiso(session, id_usuario, "compras", "ver")
        compra = session.get(Compra, id_compra)
        if compra is None:
            raise ValueError("Compra no encontrada")
        detalles = session.query(CompraDetalle).filter(CompraDetalle.id_compra == id_compra).all()
        return {"compra": compra, "detalles": detalles}

    @staticmethod
    def _devolver_facturado_a_oc(session: Session, compra: Compra) -> None:
        """Resta de compra_oc_detalle.cantidad_facturada lo que esta compra facturo, y
        recalcula compra_oc.cantidad_facturada. La linea de OC de origen la dice
        compra_detalle.id_oc_detalle (migrations/0087); las lineas anteriores a esa
        migracion con vinculo ambiguo (NULL) se reparten entre las lineas de la OC del
        mismo producto que tengan algo facturado, en orden de id. El estado de las NR lo
        recalcula trg_compra_oc_detalle_estado_nr (migrations/0085)."""
        lineas_compra = (
            session.query(
                CompraDetalle.id_oc_detalle, CompraDetalle.id_producto_compra, CompraDetalle.cantidad_producto
            )
            .filter(CompraDetalle.id_compra == compra.id_compra)
            .all()
        )
        # Mismo lock y orden por id_detalle que crear_compra_desde_oc/crear_nota_recepcion.
        detalles_oc = {
            d.id_detalle: d
            for d in session.execute(
                select(CompraOCDetalle)
                .where(CompraOCDetalle.id_oc == compra.id_oc)
                .order_by(CompraOCDetalle.id_detalle)
                .with_hint(CompraOCDetalle, "WITH (UPDLOCK, ROWLOCK)", dialect_name="mssql")
            ).scalars()
        }
        for id_oc_detalle, id_producto, cantidad in lineas_compra:
            restante = Decimal(str(cantidad))
            if id_oc_detalle is not None and id_oc_detalle in detalles_oc:
                candidatas = [detalles_oc[id_oc_detalle]]
            else:
                candidatas = [d for d in detalles_oc.values() if d.id_producto == id_producto]
            for detalle_oc in candidatas:
                a_devolver = min(restante, detalle_oc.cantidad_facturada)
                if a_devolver > 0:
                    detalle_oc.cantidad_facturada -= a_devolver
                    restante -= a_devolver
                if restante <= 0:
                    break

        oc = session.get(CompraOC, compra.id_oc)
        if oc is not None:
            oc.cantidad_facturada = sum((d.cantidad_facturada for d in detalles_oc.values()), Decimal("0"))

    @staticmethod
    def anular_compra(session: Session, id_compra: int, id_usuario: int | None, motivo: str) -> Compra:
        """Anula la compra: revierte el stock que sumo (solo compra directa; la de OC ya lo
        habia sumado la recepcion y la mercancia sigue en el deposito) y cierra la cuenta
        por pagar (si la hubiera). Lo ya pagado al proveedor -- pagos a una compra a
        credito, o el pago completo de una compra de contado -- no se revierte: queda como
        NotaCreditoProveedor a favor de la empresa, sin tocar pagos_proveedores ni sus
        banco_movimientos/caja_movimientos (ver la misma nota en VentaService.anular_factura
        y migrations/0002_notas_credito_anulacion.sql). Esa nota se consume en Cuentas por
        Pagar: NotaCreditoService.aplicar_nota_credito_proveedor/
        reembolsar_nota_credito_proveedor.

        El stock se repone eliminando las lineas de compra_detalle: dispara
        trg_compra_detalle_stock_del y trg_compra_total_del, que a su vez dispara
        trg_compras_cxp -- por eso las lineas se borran ANTES de tocar la cuenta por
        pagar, para no reabrirla.
        """
        require_permiso(session, id_usuario, "compras", "eliminar")
        if not motivo:
            raise ValueError("motivo es requerido para anular una compra")

        aplicar_lock_timeout(session)

        # Ver el comentario equivalente en VentaService.anular_factura() -- mismo patron
        # de C1/C18/C22, aca resolviendo C24.
        compra = session.execute(
            select(Compra)
            .where(Compra.id_compra == id_compra)
            .with_hint(Compra, "WITH (UPDLOCK, ROWLOCK)", dialect_name="mssql")
        ).scalar_one_or_none()
        if compra is None:
            raise ValueError("Compra no encontrada")
        if compra.estado_compra == "ANULADA":
            raise ValueError("La compra ya esta anulada")

        # Bloqueada antes de sumar lo abonado: un pago o una nota aplicada a la vez tiene que esperar, o quedaria
        # fuera de lo que el proveedor nos debe.
        cxp = (
            session.execute(
                select(CuentaPorPagar)
                .where(CuentaPorPagar.id_compra == id_compra)
                .with_hint(CuentaPorPagar, "WITH (UPDLOCK, ROWLOCK)", dialect_name="mssql")
                .execution_options(populate_existing=True)
            )
            .scalars()
            .first()
        )
        monto_pagado = Decimal("0.00")
        notas_repuestas: list[dict] = []
        tiene_aplicaciones = False  # hay constancias que referencian la cuenta: no se borra
        if cxp is not None:
            tiene_aplicaciones = (
                session.query(AplicacionNotaCreditoProveedor.id_aplicacion)
                .filter(AplicacionNotaCreditoProveedor.id_cuenta_por_pagar == cxp.id_cuenta)
                .first()
                is not None
            )
            # El saldo a favor aplicado NO genera otra nota: vuelve a la nota de la que salio.
            notas_repuestas = NotaCreditoService._revertir_aplicaciones_proveedor(session, cxp.id_cuenta, id_usuario)
            monto_pagado = (
                session.query(func.coalesce(func.sum(PagoProveedor.monto), 0))
                .filter(PagoProveedor.id_cuenta_por_pagar == cxp.id_cuenta)
                .scalar()
            )
            monto_pagado = Decimal(str(monto_pagado))
        elif compra.condicion_pago == "contado":
            # Una compra de contado no abre cuenta por pagar (trg_compras_cxp es solo para
            # credito): se pago completa al registrarla, con un egreso de caja/banco por el
            # total (registrar_compra/crear_compra_desde_oc exigen pago == total, tolerancia
            # de un centavo). Sin esto, anularla no dejaba constancia de que el proveedor
            # nos debe ese dinero. Se lee ANTES de borrar las lineas: trg_compra_total_del
            # deja total_compra en 0.
            monto_pagado = Decimal(str(compra.total_compra or 0))

        # Compra hecha desde una OC: lo facturado vuelve a quedar disponible en la OC, si no
        # esa mercancia no se podria volver a facturar (ver _devolver_facturado_a_oc). Antes
        # de borrar las lineas, que son las que dicen que se devuelve y a donde.
        if compra.id_oc is not None:
            CompraService._devolver_facturado_a_oc(session, compra)

        session.query(CompraDetalle).filter(CompraDetalle.id_compra == id_compra).delete(synchronize_session=False)
        if cxp is not None:
            if monto_pagado > 0 or tiene_aplicaciones:
                cxp.estado = "anulada"
                cxp.saldo_pendiente = Decimal("0.00")
            else:
                session.delete(cxp)

        compra.estado_compra = "ANULADA"
        compra.modificado_por = id_usuario

        # Mismo fix que VentaService.anular_factura(): la nota de credito se crea AHORA,
        # con el nucleo interno sin commit propio, en la MISMA transaccion que la
        # anulacion -- antes comiteaban por separado y una falla en la segunda insercion
        # dejaba la anulacion comprometida sin su compensacion.
        if monto_pagado > 0:
            NotaCreditoService._crear_nota_credito_proveedor(
                session,
                id_proveedor=compra.id_proveedor,
                id_compra_origen=id_compra,
                monto=monto_pagado,
                motivo=motivo,
                id_usuario=id_usuario,
            )

        try:
            session.commit()
        except Exception as e:
            session.rollback()
            if _es_deadlock(e):
                raise
            if _es_lock_timeout(e):
                raise ValueError(
                    "La operación tardó demasiado esperando acceso a un registro. Intente de nuevo."
                ) from e
            raise
        session.refresh(compra)

        logger.info(
            "Compra %s anulada: motivo=%s monto_revertido_a_nota_credito=%s usuario=%s",
            compra.numero_compra,
            motivo,
            monto_pagado,
            id_usuario,
        )

        AuditoriaService.registrar_evento(
            session,
            id_usuario=id_usuario,
            accion="ANULACION_COMPRA",
            modulo="COMPRAS",
            detalle={
                "numero_compra": compra.numero_compra,
                "motivo": motivo,
                "nota_credito_generada": (str(monto_pagado) if monto_pagado > 0 else None),
                "saldo_a_favor_repuesto": (
                    [{"id_nota_credito": r["id_nota_credito"], "monto": str(r["monto"])} for r in notas_repuestas]
                    or None
                ),
            },
        )
        return compra

    @staticmethod
    def listar_compras(
        session: Session,
        id_proveedor: int | None = None,
        estado: str | None = None,
        fecha_desde: date | datetime | None = None,
        fecha_hasta: date | datetime | None = None,
        solo_desde_oc: bool = False,
        pagina: int = 1,
        por_pagina: int = 20,
        id_usuario: int | None = None,
        texto_busqueda: str | None = None,
    ) -> dict:
        require_permiso(session, id_usuario, "compras", "ver")
        # joinedload: la pestana Facturas muestra proveedor y OC de cada compra; sin esto cada fila disparaba
        # sus propias consultas al pintarse.
        query = session.query(Compra).options(joinedload(Compra.proveedor), joinedload(Compra.oc))
        # Numero de compra, numero de OC o proveedor -- filtrado antes de paginar (la UI
        # lo hacia en Python sobre la pagina ya cortada).
        if texto_busqueda:
            like = patron_contiene(texto_busqueda)
            subq_proveedor = session.query(Proveedor.id_proveedor).filter(
                contiene(session, Proveedor.nombre_razon_social, like)
            )
            subq_oc = session.query(CompraOC.id_oc).filter(contiene(session, CompraOC.numero_oc, like))
            query = query.filter(
                contiene(session, Compra.numero_compra, like)
                | Compra.id_proveedor.in_(subq_proveedor)
                | Compra.id_oc.in_(subq_oc)
            )
        if id_proveedor:
            query = query.filter(Compra.id_proveedor == id_proveedor)
        if estado:
            query = query.filter(Compra.estado_compra == estado)
        if fecha_desde:
            query = query.filter(Compra.fecha_emision >= fecha_desde)
        if fecha_hasta:
            query = query.filter(Compra.fecha_emision <= fecha_hasta)
        # solo_desde_oc: la pestana "Facturas" del flujo OC (app/ui/compras.py) solo
        # muestra compras creadas via crear_compra_desde_oc -- registrar_compra() (compra
        # directa, sin OC) sigue existiendo aca mismo, aunque hoy ninguna UI la llame.
        if solo_desde_oc:
            query = query.filter(Compra.id_oc.isnot(None))

        return paginar(query, pagina, por_pagina, Compra.fecha_emision.desc(), Compra.id_compra.desc())

    @staticmethod
    def crear_compra_desde_oc(
        session: Session,
        id_oc: int,
        id_usuario: int | None,
        items: list[dict],
        condicion_pago: str,
        fecha_vencimiento: date | None = None,
        id_tasa: int | None = None,
        observaciones: str | None = None,
        pago: dict | None = None,
    ) -> Compra:
        """Paso 3 del flujo OC -> NR -> Compra -> Pago: factura contra una OC ya
        (parcialmente) recibida. A diferencia de registrar_compra() (compra directa, sin
        OC), el stock de estas lineas YA se sumo al recibir la mercancia (ver
        trg_nota_recepcion_detalle_ins, migrations/0032) -- cada CompraDetalle se inserta
        con stock_ya_contabilizado=True para que trg_compra_detalle_stock_ins no lo vuelva
        a sumar.

        items: [{"id_oc_detalle": int, "cantidad": Decimal}]. id_producto/costo_unitario se
        toman de CompraOCDetalle, no del caller, para no divergir de lo realmente recibido.
        La regla cantidad_facturada acumulada <= cantidad_recibida se valida ACA en Python
        -- no hay trigger ni CHECK que la proteja, es una invariante entre dos tablas
        (compra_detalle y compra_oc_detalle) que ningun trigger de esta migracion cubre.
        """
        require_permiso(session, id_usuario, "compras", "crear")
        aplicar_lock_timeout(session)
        if not items:
            raise ValueError("La compra debe tener al menos un item")
        if condicion_pago not in ("contado", "credito"):
            raise ValueError("condicion_pago debe ser 'contado' o 'credito'")
        if id_tasa is not None and session.get(ControlDeTasa, id_tasa) is None:
            raise ValueError("Tasa de cambio no encontrada")

        oc = session.get(CompraOC, id_oc)
        if oc is None:
            raise ValueError("Orden de compra no encontrada")
        if oc.estado == "ANULADA":
            raise ValueError("No se puede facturar una orden de compra anulada")

        proveedor = session.get(Proveedor, oc.id_proveedor)
        if proveedor is None:
            raise ValueError("Proveedor no encontrado")
        if proveedor.estado_proveedor != "ACTIVO":
            raise ValueError(f"El proveedor '{proveedor.nombre_razon_social}' esta inactivo")

        # WITH (UPDLOCK, ROWLOCK): sin esto, dos facturas concurrentes contra la misma OC
        # leen el mismo cantidad_facturada, ambas pasan la validacion y la segunda pisa el
        # += de la primera -- se factura mas de lo recibido y cantidad_facturada queda
        # por debajo de lo realmente facturado. Mismo patron (y orden por id_detalle) que
        # NotaRecepcionService.crear_nota_recepcion.
        detalles_oc = {
            d.id_detalle: d
            for d in session.execute(
                select(CompraOCDetalle)
                .where(CompraOCDetalle.id_oc == id_oc)
                .order_by(CompraOCDetalle.id_detalle)
                .with_hint(CompraOCDetalle, "WITH (UPDLOCK, ROWLOCK)", dialect_name="mssql")
            ).scalars()
        }
        disponibles = cantidades_por_facturar(session, list(detalles_oc.values()))

        lineas_validadas = []
        total_compra = Decimal("0.00")
        for item in items:
            id_oc_detalle = item["id_oc_detalle"]
            detalle_oc = detalles_oc.get(id_oc_detalle)
            if detalle_oc is None:
                raise ValueError(f"La linea de OC {id_oc_detalle} no pertenece a la orden de compra {id_oc}")

            cantidad = Decimal(str(item["cantidad"]))
            if cantidad <= 0:
                raise ValueError("Cada item requiere una cantidad mayor a cero")

            disponible_para_facturar = disponibles[id_oc_detalle]
            if cantidad > disponible_para_facturar:
                raise ValueError(
                    f"Se intenta facturar {cantidad} del producto {detalle_oc.id_producto}, pero solo hay "
                    f"{disponible_para_facturar} recibidas (sin rechazos) y sin facturar en la orden de compra "
                    f"{oc.numero_oc}"
                )
            # Una OC con la misma linea repetida en items: lo ya pedido en este mismo
            # llamado cuenta contra el disponible de la siguiente repeticion.
            disponibles[id_oc_detalle] -= cantidad

            lineas_validadas.append((detalle_oc, cantidad))
            total_compra += cantidad * detalle_oc.precio_unitario

        if condicion_pago == "credito":
            if pago is not None:
                raise ValueError("Una compra a credito no admite pago -- se paga despues contra la cuenta por pagar")
            _exigir_credito_habilitado(proveedor)
            # Mismo lock que registrar_compra(): serializa dos compras a credito
            # concurrentes al mismo proveedor para que no superen juntas limite_credito.
            session.execute(
                select(Proveedor)
                .where(Proveedor.id_proveedor == oc.id_proveedor)
                .with_hint(Proveedor, "WITH (UPDLOCK, ROWLOCK)", dialect_name="mssql")
            ).scalar_one()
            deuda_actual = (
                session.query(func.coalesce(func.sum(CuentaPorPagar.saldo_pendiente), 0))
                .join(Compra, Compra.id_compra == CuentaPorPagar.id_compra)
                .filter(
                    Compra.id_proveedor == oc.id_proveedor,
                    CuentaPorPagar.estado.in_(("pendiente", "parcial", "vencida")),
                )
                .scalar()
            )
            if deuda_actual + total_compra > proveedor.limite_credito:
                raise ValueError(
                    f"Se excede el limite de credito otorgado por el proveedor: deuda actual {deuda_actual} + "
                    f"nueva compra {total_compra} > limite {proveedor.limite_credito}"
                )

        # id_tasa: mismo criterio que registrar_compra().
        tasa_vigente = None
        if id_tasa is None:
            tasa_vigente = (
                session.query(ControlDeTasa)
                .order_by(ControlDeTasa.fecha_tasa.desc(), ControlDeTasa.id_tasa.desc())
                .first()
            )
            if tasa_vigente is not None:
                id_tasa = tasa_vigente.id_tasa
        elif condicion_pago == "contado":
            tasa_vigente = session.get(ControlDeTasa, id_tasa)

        caja_para_egreso = None
        id_cuenta_bancaria = None
        monto_usd = Decimal("0.00")
        if condicion_pago == "contado":
            if pago is None:
                raise ValueError("pago es requerido para una compra de contado")

            monto_origen = Decimal(str(pago["monto_moneda_origen"]))
            if monto_origen <= 0:
                raise ValueError("El monto del pago debe ser mayor a cero")
            monto_usd = _convertir_a_usd(monto_origen, pago["moneda"], tasa_vigente)
            if abs(monto_usd - total_compra) > TOLERANCIA_CENTAVO:
                raise ValueError(
                    f"El pago (${monto_usd}) no coincide con el total de la compra (${total_compra}); "
                    "una compra de contado se paga por el total exacto, sin vuelto"
                )

            id_caja = pago.get("id_caja")
            id_cuenta_bancaria = pago.get("id_cuenta_bancaria")
            if (id_caja is None) == (id_cuenta_bancaria is None):
                raise ValueError("El pago debe indicar exactamente un origen: id_caja o id_cuenta_bancaria")

            if pago["metodo_pago"] in METODOS_QUE_REQUIEREN_CAJA:
                if id_caja is None:
                    raise ValueError("Este metodo de pago requiere una caja")
                caja_para_egreso = session.execute(
                    select(Caja)
                    .where(Caja.id_caja == id_caja)
                    .with_hint(Caja, "WITH (UPDLOCK, ROWLOCK)", dialect_name="mssql")
                ).scalar_one_or_none()
                if caja_para_egreso is None:
                    raise ValueError("Caja no encontrada")
                saldo_actual = CajaService.calcular_saldo_actual(session, id_caja)
                if saldo_actual < monto_usd:
                    raise ValueError(
                        f"La caja '{caja_para_egreso.nombre_caja}' no tiene saldo suficiente: "
                        f"disponible ${saldo_actual}, requerido ${monto_usd}"
                    )

        compra = Compra(
            numero_compra=_generar_numero_compra(session),
            id_proveedor=oc.id_proveedor,
            id_usuario_compra=id_usuario,
            id_oc=id_oc,
            fecha_emision=datetime.now(),
            total_compra=Decimal("0.00"),
            estado_compra="EMITIDA",
            condicion_pago=condicion_pago,
            fecha_vencimiento=fecha_vencimiento,
            id_tasa_compra=id_tasa,
            observaciones_compra=observaciones,
        )
        session.add(compra)
        session.flush()

        for detalle_oc, cantidad in lineas_validadas:
            session.add(
                CompraDetalle(
                    id_compra=compra.id_compra,
                    id_producto_compra=detalle_oc.id_producto,
                    cantidad_producto=cantidad,
                    costo_unitario=detalle_oc.precio_unitario,
                    stock_ya_contabilizado=True,
                    # Linea de OC de origen: anular_compra() le devuelve la cantidad.
                    id_oc_detalle=detalle_oc.id_detalle,
                )
            )
            detalle_oc.cantidad_facturada += cantidad

        # cantidad_facturada de cabecera, derivada de sus lineas -- a diferencia de
        # cantidad_recibida (que trg_nota_recepcion_detalle_ins mantiene sola), ningun
        # trigger de esta migracion actualiza cantidad_facturada.
        oc.cantidad_facturada = sum((d.cantidad_facturada for d in detalles_oc.values()), Decimal("0"))

        if condicion_pago == "contado":
            descripcion = f"Pago de contado a proveedor por compra {compra.numero_compra}"
            if caja_para_egreso is not None:
                CajaService._registrar_egreso_vuelto(
                    session,
                    id_caja=caja_para_egreso.id_caja,
                    monto=monto_usd,
                    descripcion=descripcion,
                    id_usuario=id_usuario,
                    fecha=compra.fecha_emision,
                )
            else:
                BancoService._registrar_egreso_vuelto(
                    session,
                    id_cuenta=id_cuenta_bancaria,
                    monto=monto_usd,
                    descripcion=descripcion,
                    referencia=pago.get("referencia") or "",
                    id_usuario=id_usuario,
                    fecha=compra.fecha_emision,
                )

        try:
            session.commit()
        except Exception as e:
            session.rollback()
            if _es_deadlock(e):
                raise
            if _es_lock_timeout(e):
                raise ValueError(
                    "La operación tardó demasiado esperando acceso a un registro. Intente de nuevo."
                ) from e
            raise ValueError(traducir_error_trigger(e)) from e
        session.refresh(compra)

        logger.info(
            "Compra %s creada desde OC %s: proveedor=%s condicion_pago=%s total=%s usuario=%s",
            compra.numero_compra,
            oc.numero_oc,
            oc.id_proveedor,
            condicion_pago,
            compra.total_compra,
            id_usuario,
        )
        AuditoriaService.registrar_evento(
            session,
            id_usuario=id_usuario,
            accion="REGISTRO_COMPRA_DESDE_OC",
            modulo="COMPRAS",
            detalle={
                "numero_compra": compra.numero_compra,
                "id_oc": id_oc,
                "condicion_pago": condicion_pago,
                "total_compra": str(compra.total_compra),
            },
        )
        return compra
