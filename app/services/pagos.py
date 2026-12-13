import logging
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import or_, select
from sqlalchemy.orm import Session, contains_eager, joinedload

from app.db.models import (
    BancoMovimiento,
    Caja,
    CajaMovimiento,
    Cliente,
    Compra,
    CuentaBancaria,
    CuentaPorCobrar,
    CuentaPorCobrarBCV,
    CuentaPorPagar,
    FacturaVenta,
    PagoCobro,
    PagoCobroBCV,
    PagoProveedor,
    Proveedor,
)
from app.services.alcance_vendedor import vendedor_efectivo
from app.services.auditoria import AuditoriaService
from app.services.busqueda_sql import contiene, contiene_rif, patron_contiene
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

# trg_pagos_cobros_io / trg_pagos_proveedores_io (INSTEAD OF INSERT) ya validan
# "exactamente un origen" y "monto <= saldo_pendiente" en la base de datos, pero lo
# hacen con RAISERROR: dejarlo pasar hasta ahi obligaria al caller a interpretar un
# pyodbc.ProgrammingError crudo. Se valida antes en Python para dar el mismo estilo de
# error (ValueError) que el resto de los servicios.


def _fila_cliente_cxc(cliente: Cliente) -> dict:
    return {
        "id_cliente": cliente.id_cliente,
        "cliente": cliente,
        "saldo_total": Decimal("0.00"),
        "saldo_favor": Decimal("0.00"),
        "saldo_vencido": Decimal("0.00"),
        "cuentas": [],
        "fecha_vencimiento_mas_antigua": None,
        "fecha_emision_mas_antigua_pendiente": None,
    }


class PagoService:
    @staticmethod
    def _aplicar_pago_cobro(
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
    ) -> PagoCobro:
        """Nucleo de registrar_pago_cobro() sin el require_permiso ni el commit/refresh --
        extraido para que VentaService.emitir_factura() pueda aplicar varios pagos de
        contado en la MISMA transaccion atomica que la factura (flush, no commit), igual
        que ya hace ComisionService.calcular_comisiones_factura ahi mismo. Los callers
        directos (registrar_pago_cobro) siguen viendo el mismo commit-por-llamada de
        siempre."""
        if (id_cuenta_bancaria is None) == (id_caja is None):
            raise ValueError("Indique exactamente un origen del pago: cuenta bancaria o caja")

        monto = to_decimal(monto)
        if monto <= 0:
            raise ValueError("El monto debe ser mayor a cero")

        aplicar_lock_timeout(session)

        # WITH (UPDLOCK, ROWLOCK): sin esto, dos pagos concurrentes contra la MISMA cuenta
        # por cobrar (ej. dos cajeros cobrando la misma factura por error, o un doble clic)
        # pueden ambos leer el mismo saldo_pendiente antes de que ninguno commitee, pasar
        # el guard de abajo por separado y sobregirar la cuenta -- trg_pagos_cobros_io
        # arreglaria el segundo con un RAISERROR crudo (CK_saldo_pendiente_no_negativo,
        # migrations/0010) en vez de este ValueError legible, pero de igual forma dejaria
        # al segundo cajero viendo un error de SQL sin sentido. Mismo patron que Inventario/
        # Cliente en VentaService.emitir_factura (C1/C18).
        cuenta = session.execute(
            select(CuentaPorCobrar)
            .where(CuentaPorCobrar.id_cuenta_por_cobrar == id_cuenta_por_cobrar)
            .with_hint(CuentaPorCobrar, "WITH (UPDLOCK, ROWLOCK)", dialect_name="mssql")
        ).scalar_one_or_none()
        if cuenta is None:
            raise ValueError("Cuenta por cobrar no encontrada")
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
            # Mismo criterio que CajaService.registrar_movimiento_manual: un pago en
            # efectivo/via caja necesita un turno abierto, si no queda sin arqueo posible.
            caja = session.get(Caja, id_caja)
            if caja is None:
                raise ValueError("Caja no encontrada")
            if caja.fecha_apertura is None or caja.fecha_cierre is not None:
                raise ValueError(f"La caja '{caja.nombre_caja}' no tiene un turno abierto")

        # Reloj de la app (Python), no el del trigger (GETDATE()): CajaService.abrir_caja/
        # cerrar_caja tambien usan datetime.now() para fecha_apertura/fecha_cierre, y
        # trg_cajas_cierre compara fecha_registro de caja_movimientos contra ese rango. Si
        # se dejara que el trigger use GETDATE(), un desfase entre el reloj de la app y el
        # del SQL Server podria dejar un pago fuera del rango del turno (C12).
        if fecha_pago is None:
            fecha_pago = datetime.now()

        if monto_bolivares is None and moneda == "COP" and monto_moneda_origen is not None:
            # El monto "local" del movimiento (el que lleva el saldo de la cuenta) en un pago en pesos son los pesos.
            monto_bolivares = monto_moneda_origen

        pago = PagoCobro(
            id_cuenta_por_cobrar=id_cuenta_por_cobrar,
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
        try:
            session.flush()
        except Exception as e:
            session.rollback()
            if _es_deadlock(e):
                raise
            if _es_lock_timeout(e):
                raise ValueError("La operación tardó demasiado esperando acceso a la cuenta. Intente de nuevo.") from e
            raise ValueError(traducir_error_trigger(e)) from e
        return pago

    @staticmethod
    def registrar_pago_cobro(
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
    ) -> PagoCobro:
        require_permiso(session, id_usuario, "pagos", "crear")
        pago = PagoService._aplicar_pago_cobro(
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
        cuenta = session.get(CuentaPorCobrar, id_cuenta_por_cobrar)
        assert cuenta is not None  # ya validada por _aplicar_pago_cobro, no puede ser None aca
        try:
            session.commit()
        except Exception as e:
            session.rollback()
            if _es_deadlock(e):
                raise
            raise ValueError(f"Error al registrar pago de cobro: {str(e)}") from e
        session.refresh(pago)
        session.refresh(cuenta)

        logger.info(
            "Pago de cobro registrado: cuenta_por_cobrar=%s monto=%s moneda=%s metodo_pago=%s "
            "estado_resultante=%s usuario=%s",
            id_cuenta_por_cobrar,
            pago.monto,
            pago.moneda,
            pago.metodo_pago,
            cuenta.estado,
            id_usuario,
        )

        AuditoriaService.registrar_evento(
            session,
            id_usuario=id_usuario,
            accion="PAGO_COBRO",
            modulo="TESORERIA",
            detalle={
                "id_cuenta_por_cobrar": id_cuenta_por_cobrar,
                "monto": str(pago.monto),
                "estado_resultante": cuenta.estado,
            },
        )
        return pago

    @staticmethod
    def registrar_pago_proveedor(
        session: Session,
        id_cuenta_por_pagar: int,
        monto,
        metodo_pago: str,
        id_cuenta_bancaria: int | None = None,
        id_caja: int | None = None,
        id_tasa: int | None = None,
        referencia: str | None = None,
        fecha_pago: date | datetime | None = None,
        id_usuario: int | None = None,
        monto_bolivares=None,
        tasa_cambio=None,
    ) -> PagoProveedor:
        require_permiso(session, id_usuario, "pagos", "crear")
        if (id_cuenta_bancaria is None) == (id_caja is None):
            raise ValueError("Indique exactamente un origen del pago: cuenta bancaria o caja")

        monto = to_decimal(monto)
        if monto <= 0:
            raise ValueError("El monto debe ser mayor a cero")

        aplicar_lock_timeout(session)

        # WITH (UPDLOCK, ROWLOCK): evita race condition -- dos pagos concurrentes contra
        # la misma cuenta por pagar podrían ambos leer el mismo saldo_pendiente antes de
        # que ninguno commitee, pasar la validación cada uno por separado y sobreguirar
        # la cuenta. El lock serializa la segunda transacción hasta que la primera commitee.
        cuenta = session.execute(
            select(CuentaPorPagar)
            .where(CuentaPorPagar.id_cuenta == id_cuenta_por_pagar)
            .with_hint(CuentaPorPagar, "WITH (UPDLOCK, ROWLOCK)", dialect_name="mssql")
        ).scalar_one_or_none()
        if cuenta is None:
            raise ValueError("Cuenta por pagar no encontrada")
        if monto > cuenta.saldo_pendiente:
            raise ValueError(f"El monto {monto} excede el saldo pendiente {cuenta.saldo_pendiente}")

        if id_cuenta_bancaria is not None:
            cuenta_bancaria = session.get(CuentaBancaria, id_cuenta_bancaria)
            if cuenta_bancaria is None:
                raise ValueError("Cuenta bancaria no encontrada")
            if cuenta_bancaria.estado_cuenta != "ACTIVO":
                raise ValueError(f"La cuenta bancaria '{cuenta_bancaria.numero_cuenta}' esta inactiva")
            BancoService.validar_cuenta_para_pago(session, id_cuenta_bancaria, metodo_pago)

        if id_caja is not None:
            # Mismo lock que registrar_compra -- serializa dos pagos concurrentes contra
            # la misma caja: si dos usuarios pagan en paralelo, un pago queda bloqueado
            # hasta que el otro commit y libera la fila.
            caja = session.execute(
                select(Caja)
                .where(Caja.id_caja == id_caja)
                .with_hint(Caja, "WITH (UPDLOCK, ROWLOCK)", dialect_name="mssql")
            ).scalar_one_or_none()
            if caja is None:
                raise ValueError("Caja no encontrada")
            if caja.fecha_apertura is None or caja.fecha_cierre is not None:
                raise ValueError(f"La caja '{caja.nombre_caja}' no tiene un turno abierto")

        # Ver el comentario equivalente en registrar_pago_cobro (C12).
        if fecha_pago is None:
            fecha_pago = datetime.now()

        pago = PagoProveedor(
            id_cuenta_por_pagar=id_cuenta_por_pagar,
            id_cuenta_bancaria=id_cuenta_bancaria,
            id_caja=id_caja,
            id_tasa=id_tasa,
            metodo_pago=metodo_pago,
            monto=monto,
            monto_bolivares=(to_decimal(monto_bolivares) if monto_bolivares is not None else None),
            tasa_cambio=to_decimal(tasa_cambio) if tasa_cambio is not None else None,
            referencia=referencia,
            fecha_pago=fecha_pago,
            creado_por=id_usuario,
        )
        session.add(pago)
        try:
            session.commit()
        except Exception as e:
            session.rollback()
            if _es_deadlock(e):
                raise
            if _es_lock_timeout(e):
                raise ValueError("La operación tardó demasiado esperando acceso a la cuenta. Intente de nuevo.") from e
            raise ValueError(traducir_error_trigger(e)) from e
        session.refresh(pago)
        session.refresh(cuenta)

        logger.info(
            "Pago a proveedor registrado: cuenta_por_pagar=%s monto=%s metodo_pago=%s estado_resultante=%s usuario=%s",
            id_cuenta_por_pagar,
            pago.monto,
            pago.metodo_pago,
            cuenta.estado,
            id_usuario,
        )

        AuditoriaService.registrar_evento(
            session,
            id_usuario=id_usuario,
            accion="PAGO_PROVEEDOR",
            modulo="TESORERIA",
            detalle={
                "id_cuenta_por_pagar": id_cuenta_por_pagar,
                "monto": str(pago.monto),
                "estado_resultante": cuenta.estado,
            },
        )
        return pago

    @staticmethod
    def listar_pagos_cobro(
        session: Session, id_cuenta_por_cobrar: int, id_usuario: int | None = None
    ) -> list[PagoCobro]:
        require_permiso(session, id_usuario, "pagos", "ver")
        return (
            session.query(PagoCobro)
            .filter(PagoCobro.id_cuenta_por_cobrar == id_cuenta_por_cobrar)
            .order_by(PagoCobro.fecha_pago.desc())
            .all()
        )

    @staticmethod
    def listar_pagos_proveedor(
        session: Session, id_cuenta_por_pagar: int, id_usuario: int | None = None
    ) -> list[PagoProveedor]:
        require_permiso(session, id_usuario, "pagos", "ver")
        return (
            session.query(PagoProveedor)
            .options(
                joinedload(PagoProveedor.caja),
                joinedload(PagoProveedor.cuenta_bancaria).joinedload(CuentaBancaria.banco),
            )
            .filter(PagoProveedor.id_cuenta_por_pagar == id_cuenta_por_pagar)
            .order_by(PagoProveedor.fecha_pago.desc())
            .all()
        )

    @staticmethod
    def listar_cuentas_por_pagar(
        session: Session,
        id_proveedor: int | None = None,
        estado: str | None = None,
        pagina: int = 1,
        por_pagina: int = 20,
        id_usuario: int | None = None,
        texto_busqueda: str | None = None,
    ) -> dict:
        """Necesario para la pestana 'CxP' de app/ui/compras.py -- no existia ningun
        metodo de lectura sobre cuentas_por_pagar hasta ahora (el flujo OC->NR->Compra->Pago
        es el primero en necesitar mostrarlas en una pantalla, ver auditoria de Compras/
        Proveedores previa a este trabajo)."""
        require_permiso(session, id_usuario, "pagos", "ver")
        # joinedload: las pantallas muestran compra, proveedor y OC de cada cuenta; sin esto cada fila disparaba
        # sus propias consultas al pintarse.
        query = (
            session.query(CuentaPorPagar)
            .join(Compra, Compra.id_compra == CuentaPorPagar.id_compra)
            .options(joinedload(CuentaPorPagar.compra).joinedload(Compra.proveedor))
            .options(joinedload(CuentaPorPagar.compra).joinedload(Compra.oc))
        )
        if id_proveedor:
            query = query.filter(Compra.id_proveedor == id_proveedor)
        if estado:
            query = query.filter(CuentaPorPagar.estado == estado)
        if texto_busqueda:
            # La busqueda se resuelve ANTES de paginar: filtrar las filas ya paginadas dejaba el total y las
            # paginas inconsistentes y solo encontraba coincidencias de la pagina actual.
            like = patron_contiene(texto_busqueda)
            query = query.join(Proveedor, Proveedor.id_proveedor == Compra.id_proveedor).filter(
                or_(
                    contiene(session, Proveedor.nombre_razon_social, like),
                    contiene(session, Proveedor.identificacion_proveedor, like),
                    contiene(session, Proveedor.id_legal, like),
                    contiene_rif(session, Proveedor.id_legal, Proveedor.identificacion_proveedor, like),
                )
            )

        return paginar(query, pagina, por_pagina, CuentaPorPagar.fecha_vencimiento, CuentaPorPagar.id_cuenta)

    @staticmethod
    def listar_cuentas_por_cobrar(
        session: Session,
        id_cliente: int | None = None,
        estado: str | None = None,
        pagina: int = 1,
        por_pagina: int = 20,
        id_usuario: int | None = None,
    ) -> dict:
        """Analogo a listar_cuentas_por_pagar, para la pestana de consulta+cobro del modulo
        Cuentas por Cobrar (app/ui/cuentas_por_cobrar_panel.py) -- antes de esto no existia
        ningun metodo de lectura publico sobre cuentas_por_cobrar, la unica UI que tocaba
        el modulo era FacturacionPanel mostrando el estado derivado por factura.

        'vencida' nunca se persiste en cuentas_por_cobrar.estado (el CHECK la admite pero
        ningun trigger la asigna) -- se deriva con el mismo criterio que
        VentaService._calcular_estado_visual/listar_facturas: pendiente o parcial con
        fecha_vencimiento ya pasada. Filtrar por estado='pendiente'/'parcial' excluye las
        que ya vencieron (van aparte, bajo 'vencida') para que los 4 filtros sean
        mutuamente excluyentes en la UI, igual que el combo de FacturacionPanel.
        """
        require_permiso(session, id_usuario, "pagos", "ver")
        hoy = date.today()
        # Query base para obtener todas las cuentas por cobrar
        # Las cuentas por cobrar se generan tanto para facturas de crédito como de contado
        query = session.query(CuentaPorCobrar).join(FacturaVenta, FacturaVenta.id_factura == CuentaPorCobrar.id_factura)
        # Excluir facturas de contado (solo mostrar las de crédito)
        query = query.filter(FacturaVenta.condicion_pago == "credito")
        if id_cliente:
            query = query.filter(FacturaVenta.id_cliente_factura == id_cliente)
        if estado == "vencida":
            query = query.filter(
                CuentaPorCobrar.estado.in_(("pendiente", "parcial")),
                CuentaPorCobrar.fecha_vencimiento < hoy,
            )
        elif estado in ("pendiente", "parcial"):
            query = query.filter(
                CuentaPorCobrar.estado == estado,
                or_(
                    CuentaPorCobrar.fecha_vencimiento.is_(None),
                    CuentaPorCobrar.fecha_vencimiento >= hoy,
                ),
            )
        elif estado:
            query = query.filter(CuentaPorCobrar.estado == estado)

        resultado = paginar(
            query, pagina, por_pagina, CuentaPorCobrar.fecha_vencimiento, CuentaPorCobrar.id_cuenta_por_cobrar
        )
        cuentas = resultado["items"]

        # estado_visual: atributo Python plano (no mapeado), mismo criterio que
        # VentaService._calcular_estado_visual -- 'vencida' es una etiqueta de UI, no un
        # valor que exista realmente en la columna.
        for cuenta in cuentas:
            cuenta.estado_visual = (
                "vencida"
                if cuenta.estado in ("pendiente", "parcial")
                and cuenta.fecha_vencimiento is not None
                and cuenta.fecha_vencimiento < hoy
                else cuenta.estado
            )

        return resultado

    @staticmethod
    def buscar_pagos_por_referencia(session: Session, referencia: str | None) -> list[dict]:
        """Pagos de clientes (cartera normal y BCV) que ya registraron esta referencia
        bancaria. La comparacion es sobre el texto tal cual (el COLLATION de la base
        decide mayusculas/minusculas) y NO filtra por banco: una referencia repetida en
        otro banco igual puede ser un cobro duplicado o un error de digitacion. Cada
        fila trae lo que el aviso necesita: monto recibido, cliente, fecha y banco."""
        ref = (referencia or "").strip()
        if not ref:
            return []

        def _fila(pago, cliente):
            cuenta_bancaria = pago.cuenta_bancaria
            banco = cuenta_bancaria.banco if cuenta_bancaria is not None else None
            if banco is not None and banco.nombre_banco:
                destino = banco.nombre_banco
            elif cuenta_bancaria is not None and cuenta_bancaria.numero_cuenta:
                destino = cuenta_bancaria.numero_cuenta
            else:
                destino = "Efectivo"
            return {
                "monto": pago.monto,
                "moneda": pago.moneda,
                "monto_moneda_origen": pago.monto_moneda_origen,
                "monto_bolivares": pago.monto_bolivares,
                "fecha": pago.fecha_pago,
                "cliente": cliente.nombre_razon_social if cliente else "",
                "banco": destino,
                "metodo": pago.metodo_pago,
                "cartera": "BCV" if isinstance(pago, PagoCobroBCV) else "Normal",
            }

        filas = []
        for pago, cliente in (
            session.query(PagoCobro, Cliente)
            .join(CuentaPorCobrar, CuentaPorCobrar.id_cuenta_por_cobrar == PagoCobro.id_cuenta_por_cobrar)
            .join(FacturaVenta, FacturaVenta.id_factura == CuentaPorCobrar.id_factura)
            .join(Cliente, Cliente.id_cliente == FacturaVenta.id_cliente_factura)
            .filter(PagoCobro.referencia == ref)
            .all()
        ):
            filas.append(_fila(pago, cliente))
        for pago, cliente in (
            session.query(PagoCobroBCV, Cliente)
            .join(
                CuentaPorCobrarBCV,
                CuentaPorCobrarBCV.id_cuenta_por_cobrar == PagoCobroBCV.id_cuenta_por_cobrar,
            )
            .join(FacturaVenta, FacturaVenta.id_factura == CuentaPorCobrarBCV.id_factura)
            .join(Cliente, Cliente.id_cliente == FacturaVenta.id_cliente_factura)
            .filter(PagoCobroBCV.referencia == ref)
            .all()
        ):
            filas.append(_fila(pago, cliente))
        return filas

    @staticmethod
    def aplicar_abono_general_cliente(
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
        """Aplica un abono general a un cliente usando el método FIFO (First In, First Out).

        Distribuye el monto del abono entre las facturas pendientes del cliente,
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
            moneda_pago: 'COP' si se paga en pesos (la cuenta destino debe ser en pesos); en otro caso la
                moneda de la cuenta se deduce del metodo (ver moneda_cuentas.py)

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

        # Obtener todas las cuentas por cobrar pendientes del cliente
        # Ordenadas por fecha de emisión de la factura (FIFO)
        try:
            cuentas_pendientes = (
                session.query(CuentaPorCobrar)
                .join(FacturaVenta, FacturaVenta.id_factura == CuentaPorCobrar.id_factura)
                .filter(
                    FacturaVenta.id_cliente_factura == id_cliente,
                    FacturaVenta.condicion_pago == "credito",
                    CuentaPorCobrar.estado.in_(("pendiente", "parcial")),
                    CuentaPorCobrar.saldo_pendiente > 0,
                )
                .order_by(FacturaVenta.fecha_emision.asc())
                # WITH (UPDLOCK, ROWLOCK): dos abonos concurrentes al mismo cliente leerian
                # los mismos saldos y repartirian el dinero dos veces sobre las mismas
                # facturas. Mismo patron que _aplicar_pago_cobro.
                .with_hint(CuentaPorCobrar, "WITH (UPDLOCK, ROWLOCK)", dialect_name="mssql")
                .all()
            )
            logger.info(f"Cuentas pendientes encontradas para cliente {id_cliente}: {len(cuentas_pendientes)}")
        except Exception as e:
            logger.error(f"Error al obtener cuentas pendientes: {e}")
            raise ValueError(f"Error al obtener cuentas pendientes: {str(e)}") from e

        # Sin facturas pendientes el abono igual se acepta: no hay nada que amortizar,
        # asi que el 100% queda como saldo a favor (nota de credito) mas abajo -- mismo
        # camino que el sobreabono. La caja/banco si recibe el dinero completo.
        sin_deuda = not cuentas_pendientes
        if sin_deuda:
            logger.info(f"Abono general a cliente {id_cliente} sin facturas pendientes: todo queda como saldo a favor")

        # Calcular total de deuda
        try:
            total_deuda = sum(cuenta.saldo_pendiente for cuenta in cuentas_pendientes)
            logger.info(f"Total deuda calculada: {total_deuda}")
        except Exception as e:
            logger.error(f"Error al calcular total deuda: {e}")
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
                        f"Abono general aplicado: ${monto_aplicar:.2f} / "
                        f"{monto_aplicado_bs:.2f} Bs. "
                        f"Tasa: {tasa_cambio:.2f} | "
                        f"$ Restante por asignar a otras facturas: ${restante_despues:.2f} / {restante_bs:.2f} Bs"
                    )
                else:  # pago en dolares sin tasa: no hay equivalente en bolivares
                    descripcion_auditoria = (
                        f"Abono general aplicado: ${monto_aplicar:.2f} | "
                        f"$ Restante por asignar a otras facturas: ${restante_despues:.2f}"
                    )

                # Crear registro de pago
                pago = PagoCobro(
                    id_cuenta_por_cobrar=cuenta.id_cuenta_por_cobrar,
                    id_cuenta_bancaria=id_cuenta_bancaria,
                    id_caja=id_caja,
                    id_tasa=id_tasa,
                    metodo_pago=metodo_pago,
                    moneda="USD",
                    monto=monto_aplicar,
                    monto_bolivares=monto_aplicado_bs,
                    tasa_cambio=tasa_cambio.quantize(Decimal("0.01")) if tasa_cambio else None,
                    referencia=referencia,
                    descripcion=descripcion,
                    fecha_pago=fecha_pago_abono,
                    creado_por=id_usuario,
                )
                session.add(pago)
                session.flush()  # Flush para obtener el ID del pago
                pagos_creados.append(pago)

                # Actualizar saldo de la cuenta por cobrar
                cuenta.saldo_pendiente -= monto_aplicar

                # Actualizar estado según el saldo restante
                if cuenta.saldo_pendiente <= 0:
                    cuenta.estado = "pagada"
                    cuenta.saldo_pendiente = Decimal("0.00")
                else:
                    cuenta.estado = "parcial"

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

            # La caja y el banco registran UN solo ingreso por el abono: el trigger crea
            # un movimiento por cada pagos_cobros (uno por cuenta amortizada) y aqui se
            # fusionan -- el dinero entro una sola vez, no por factura.
            if id_caja is not None:
                PagoService._consolidar_movimientos_caja_abono(session, pagos_creados)
            if id_cuenta_bancaria is not None:
                PagoService._consolidar_movimientos_banco_abono(session, pagos_creados)

            # Sobreabono: el excedente queda como nota de credito (saldo a favor del cliente)
            # Y entra a la caja/cuenta, porque el dinero si se recibio completo. Antes solo se
            # creaba la nota: la caja/banco quedaba corta por el excedente, y si despues se
            # devolvia la nota, el egreso restaba un dinero que nunca habia entrado. Mismo
            # criterio que PagoBCVService.aplicar_abono_general_cliente_bcv. Si algo de esto
            # falla, falla todo el abono (antes se tragaba el error y el excedente quedaba sin
            # registrar en ningun lado).
            nota_credito_id = None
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
                    es_bcv=False,
                )
                nota_credito_id = nota_credito.id_nota_credito
                descripcion_sobreabono = f"Sobreabono (saldo a favor) de {cliente.nombre_razon_social}"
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
                        referencia=referencia,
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
                    "Nota de crédito creada por sobreabono: cliente=%s monto=%s metodo=%s nota_id=%s",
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
                accion="ABONO_GENERAL_CLIENTE",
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
                "Abono general aplicado: cliente=%s monto_abono=%s tasa_cambio=%s "
                "monto_aplicado=%s facturas_actualizadas=%s es_sobreabono=%s nota_credito=%s",
                id_cliente,
                monto_abono,
                tasa_cambio,
                monto_a_aplicar,
                len(facturas_actualizadas),
                es_sobreabono,
                nota_credito_id,
            )

            return {
                "facturas_actualizadas": facturas_actualizadas,
                "monto_total_aplicado": monto_a_aplicar,
                "saldo_restante": saldo_restante,
                "es_sobreabono": es_sobreabono,
                "tasa_cambio_utilizada": tasa_cambio,
                "nota_credito_id": nota_credito_id,
            }

        except Exception as e:
            session.rollback()
            if _es_deadlock(e):
                raise
            if _es_lock_timeout(e):
                raise ValueError(
                    "La operación tardó demasiado esperando acceso a las cuentas. Intente de nuevo."
                ) from e
            raise ValueError(f"Error al aplicar abono general: {str(e)}") from e

    @staticmethod
    def listar_cuentas_por_cobrar_por_cliente(
        session: Session,
        id_cliente: int | None = None,
        id_vendedor: int | None = None,
        estado: str | None = None,
        pagina: int = 1,
        por_pagina: int = 20,
        id_usuario: int | None = None,
        texto_busqueda: str | None = None,
    ) -> dict:
        """Lista cuentas por cobrar agrupadas por cliente con el saldo total pendiente.
        Retorna una fila por cliente con la suma de todos los saldos pendientes de sus facturas.
        También incluye clientes que solo tienen saldo a favor (notas de crédito disponibles).
        """
        require_permiso(session, id_usuario, "pagos", "ver")
        id_vendedor = vendedor_efectivo(session, id_usuario, id_vendedor)  # un vendedor solo ve su cartera
        hoy = date.today()

        # Query base para obtener todas las cuentas relevantes. Solo credito: las facturas de
        # contado tambien abren una CuentaPorCobrar (vehiculo tecnico para sus PagoCobro, nace
        # con saldo 0 / 'pagada'), pero no tienen nada pendiente de cobrar.
        query = (
            session.query(CuentaPorCobrar)
            .join(FacturaVenta, FacturaVenta.id_factura == CuentaPorCobrar.id_factura)
            .join(Cliente, Cliente.id_cliente == FacturaVenta.id_cliente_factura)
            .filter(FacturaVenta.condicion_pago == "credito")
        )

        if id_cliente:
            query = query.filter(FacturaVenta.id_cliente_factura == id_cliente)
        if id_vendedor:
            query = query.filter(Cliente.vendedor_cliente == id_vendedor)
        texto = (texto_busqueda or "").strip()
        if texto:
            # El nombre se filtra en la base, ANTES de agrupar: antes se traian las cuentas de todos los clientes con
            # deuda y se descartaban en Python los que no coincidian.
            query = query.filter(contiene(session, Cliente.nombre_razon_social, patron_contiene(texto)))
        if estado == "vencida":
            query = query.filter(
                CuentaPorCobrar.estado.in_(("pendiente", "parcial")),
                CuentaPorCobrar.fecha_vencimiento < hoy,
            )
        elif estado in ("pendiente", "parcial"):
            query = query.filter(
                CuentaPorCobrar.estado == estado,
                or_(
                    CuentaPorCobrar.fecha_vencimiento.is_(None),
                    CuentaPorCobrar.fecha_vencimiento >= hoy,
                ),
            )
        elif estado:
            query = query.filter(CuentaPorCobrar.estado == estado)
        elif not id_cliente:
            # Sin filtro de estado, las cuentas ya pagadas no aportan nada al listado: no suman al saldo ni cambian el
            # estado del cliente, y quien solo tiene saldo a favor entra mas abajo por sus notas. Son la mayor parte
            # del historial, asi que dejarlas fuera evita traer decenas de miles de filas en cada carga.
            query = query.filter(CuentaPorCobrar.estado != "pagada")

        # Una sola consulta con la factura y el cliente (ya estan unidos arriba): sin esto cada cuenta pedia su
        # factura y su cliente por separado (2 consultas por cuenta).
        query = query.options(contains_eager(CuentaPorCobrar.factura).contains_eager(FacturaVenta.cliente))

        # Obtener todas las cuentas (sin paginación para agrupar correctamente)
        todas_las_cuentas = query.all()

        # Agrupar por cliente
        clientes_deuda = {}
        for cuenta in todas_las_cuentas:
            if cuenta.factura and cuenta.factura.cliente:
                cliente = cuenta.factura.cliente
                id_cliente_key = cliente.id_cliente

                if id_cliente_key not in clientes_deuda:
                    clientes_deuda[id_cliente_key] = _fila_cliente_cxc(cliente)

                clientes_deuda[id_cliente_key]["saldo_total"] += cuenta.saldo_pendiente
                clientes_deuda[id_cliente_key]["cuentas"].append(cuenta)

                # Calcular saldo vencido (solo cuentas vencidas)
                if (
                    cuenta.fecha_vencimiento
                    and cuenta.fecha_vencimiento < hoy
                    and cuenta.estado in ("pendiente", "parcial")
                ):
                    clientes_deuda[id_cliente_key]["saldo_vencido"] += cuenta.saldo_pendiente

                # Calcular fecha de vencimiento más antigua
                if cuenta.fecha_vencimiento:
                    if clientes_deuda[id_cliente_key]["fecha_vencimiento_mas_antigua"] is None:
                        clientes_deuda[id_cliente_key]["fecha_vencimiento_mas_antigua"] = cuenta.fecha_vencimiento
                    else:
                        clientes_deuda[id_cliente_key]["fecha_vencimiento_mas_antigua"] = min(
                            clientes_deuda[id_cliente_key]["fecha_vencimiento_mas_antigua"],
                            cuenta.fecha_vencimiento,
                        )

                # Calcular fecha de emisión más antigua para facturas pendientes
                if cuenta.estado in ("pendiente", "parcial") and cuenta.factura and cuenta.factura.fecha_emision:
                    fecha_emision = cuenta.factura.fecha_emision.date()
                    if clientes_deuda[id_cliente_key]["fecha_emision_mas_antigua_pendiente"] is None:
                        clientes_deuda[id_cliente_key]["fecha_emision_mas_antigua_pendiente"] = fecha_emision
                    else:
                        clientes_deuda[id_cliente_key]["fecha_emision_mas_antigua_pendiente"] = min(
                            clientes_deuda[id_cliente_key]["fecha_emision_mas_antigua_pendiente"],
                            fecha_emision,
                        )

        saldos_a_favor = NotaCreditoService.saldos_a_favor_por_cliente(
            session, [id_cliente] if id_cliente else None, es_bcv=False
        )
        # Sin filtro de estado entran tambien los que no tienen ninguna cuenta a credito abierta y si dinero a favor
        # (un anticipo, una factura anulada, ventas de contado o BCV): antes no aparecian.
        sin_cuenta = [] if estado else [c for c in saldos_a_favor if c not in clientes_deuda]
        for inicio in range(0, len(sin_cuenta), 1000):
            consulta = session.query(Cliente).filter(Cliente.id_cliente.in_(sin_cuenta[inicio : inicio + 1000]))
            if id_vendedor:
                consulta = consulta.filter(Cliente.vendedor_cliente == id_vendedor)
            if texto:
                consulta = consulta.filter(contiene(session, Cliente.nombre_razon_social, patron_contiene(texto)))
            for cliente in consulta.all():
                clientes_deuda[cliente.id_cliente] = _fila_cliente_cxc(cliente)
        for clave, datos in clientes_deuda.items():
            datos["saldo_favor"] = saldos_a_favor.get(clave, Decimal("0.00"))

        # Solo clientes con deuda o con saldo a favor, y (opcional) cuyo nombre contenga el texto buscado. Se filtra
        # ANTES de paginar para que `total`, `total_paginas` y las filas de cada pagina coincidan.
        clientes_deuda = {
            clave: datos
            for clave, datos in clientes_deuda.items()
            if datos["saldo_total"] > 0 or (datos["saldo_favor"] or Decimal("0.00")) > 0
        }

        # Convertir a lista y ordenar por saldo total (de mayor a menor)
        # Mayor saldo primero; el id_cliente desempata para que el orden (y las paginas) sea estable.
        clientes_lista = sorted(
            clientes_deuda.values(),
            key=lambda x: (-x["saldo_total"], x["id_cliente"]),
        )

        resultado = paginar_lista(clientes_lista, pagina, por_pagina)
        # Suma del saldo de TODOS los clientes filtrados (todas las paginas), para el
        # rotulo superior del panel -- `items` solo trae la pagina pedida.
        resultado["saldo_total_general"] = sum((datos["saldo_total"] for datos in clientes_lista), Decimal("0"))
        # Igual para el saldo a favor: cada cliente ya trae el suyo (notas vigentes).
        resultado["saldo_favor_general"] = sum(
            (datos["saldo_favor"] or Decimal("0.00") for datos in clientes_lista), Decimal("0")
        )
        resultado["clientes_con_saldo_favor"] = sum(
            1 for datos in clientes_lista if (datos["saldo_favor"] or Decimal("0.00")) > 0
        )
        clientes_paginados = resultado["items"]

        # Calcular días transcurridos para cada cliente
        for cliente_data in clientes_paginados:
            fecha_emision = cliente_data["fecha_emision_mas_antigua_pendiente"]
            if fecha_emision:
                dias_transcurridos = (hoy - fecha_emision).days
                cliente_data["dias_transcurridos"] = dias_transcurridos
            else:
                cliente_data["dias_transcurridos"] = 0

        return resultado

    @staticmethod
    def _consolidar_movimientos_caja_abono(session: Session, pagos: list[PagoCobro]) -> None:
        """Un abono general genera un pagos_cobros por cada cuenta amortizada y el trigger
        trg_pagos_cobros_io crea un caja_movimientos por cada uno. La caja debe mostrar UN
        solo ingreso por el dinero recibido: se conserva el primer movimiento con la suma
        de todos y se eliminan los demas (mismo cliente, fecha, referencia y descripcion,
        asi que el texto queda identico)."""
        if len(pagos) < 2:
            return
        movimientos = (
            session.query(CajaMovimiento)
            .filter(CajaMovimiento.id_pago_cobro.in_([p.id_pago_cobro for p in pagos]))
            .order_by(CajaMovimiento.id_movimiento)
            .all()
        )
        if len(movimientos) < 2:
            return
        primero = movimientos[0]
        primero.monto_movimiento = sum((m.monto_movimiento or Decimal("0")) for m in movimientos)
        for movimiento in movimientos[1:]:
            session.delete(movimiento)
        session.flush()

    @staticmethod
    def _consolidar_movimientos_banco_abono(session: Session, pagos: list[PagoCobro]) -> None:
        """Igual que _consolidar_movimientos_caja_abono pero para banco_movimientos:
        un solo 'abono' por el monto total del abono, no uno por cuenta amortizada."""
        if len(pagos) < 2:
            return
        movimientos = (
            session.query(BancoMovimiento)
            .filter(BancoMovimiento.id_pago_cobro.in_([p.id_pago_cobro for p in pagos]))
            .order_by(BancoMovimiento.id_movimiento)
            .all()
        )
        if len(movimientos) < 2:
            return
        primero = movimientos[0]
        primero.monto_movimiento = sum((m.monto_movimiento or Decimal("0")) for m in movimientos)
        if any(m.monto_bolivares is not None for m in movimientos):
            primero.monto_bolivares = sum((m.monto_bolivares or Decimal("0")) for m in movimientos)
        for movimiento in movimientos[1:]:
            session.delete(movimiento)
        session.flush()
