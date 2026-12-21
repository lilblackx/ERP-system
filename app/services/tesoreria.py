import logging
import socket
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import func, or_, select, text
from sqlalchemy.orm import Session, joinedload

from app.db.models import (
    Banco,
    BancoMovimiento,
    Caja,
    CajaMovimiento,
    CuentaBancaria,
    Rol,
    Usuario,
)
from app.services.auditoria import AuditoriaService
from app.services.bloqueo import esta_bloqueado
from app.services.db_utils import (
    LOCK_TIMEOUT_MS,
    _es_deadlock,
    _es_lock_timeout,
    aplicar_lock_timeout,
    es_duplicado,
    traducir_error_trigger,
)
from app.services.moneda_cuentas import MONEDA_BS, moneda_para_metodo, nombre_moneda
from app.services.permisos import PermisoDenegadoError, require_permiso

logger = logging.getLogger(__name__)

TIPOS_MOVIMIENTO_BANCO = {"abono", "cargo", "transferencia", "deposito"}
TIPOS_MOVIMIENTO_CAJA = {"entrada", "salida"}
ESTADOS_VALIDOS = {"ACTIVO", "INACTIVO"}


def _require_rol(session: Session, id_usuario: int | None, roles: set[str], accion: str) -> Usuario:
    """Valida que el usuario sea de uno de los roles indicados. Repite las mismas
    validaciones de estado/bloqueo que require_permiso() (ver app/services/permisos.py)
    porque aca no hay bypass de la matriz de permisos que reusar -- el permiso se decide
    por el NOMBRE del rol, no por rol_permisos."""
    if id_usuario is None:
        raise PermisoDenegadoError("Esta operación requiere un usuario autenticado")
    usuario = session.get(Usuario, id_usuario)
    if usuario is None:
        raise PermisoDenegadoError(f"Usuario {id_usuario} no encontrado")
    if usuario.estado != "ACTIVO":
        raise PermisoDenegadoError(f"El usuario '{usuario.nombre_usuario}' esta inactivo")
    if esta_bloqueado(usuario):
        raise PermisoDenegadoError(f"El usuario '{usuario.nombre_usuario}' esta bloqueado")
    rol = session.get(Rol, usuario.id_rol) if usuario.id_rol is not None else None
    if rol is None or rol.nombre not in roles:
        if roles == {"ADMIN"}:
            quien = "un administrador"
        elif roles == {"ADMIN", "CAJERO"}:
            quien = "un administrador o cajero"
        else:
            quien = f"un usuario con rol {' o '.join(sorted(roles))}"
        raise PermisoDenegadoError(f"Solo {quien} puede {accion}")
    return usuario


def _require_admin(
    session: Session,
    id_usuario: int | None,
    accion: str = "gestionar cajas (crear, abrir o cerrar turnos)",
) -> Usuario:
    """Crear una caja fija el saldo inicial del turno -- mas sensible que "editar" un
    registro cualquiera, asi que se restringe especificamente a ADMIN en vez del RBAC
    generico de 'cajas'/'editar' (un rol podria tener ese permiso para otras operaciones
    de caja sin que eso deba habilitar crear cajas fisicas)."""
    return _require_rol(session, id_usuario, {"ADMIN"}, accion)


def _require_admin_o_cajero(
    session: Session,
    id_usuario: int | None,
    accion: str = "abrir o cerrar turnos de caja",
) -> Usuario:
    """Abrir/cerrar turno lo hace a diario el cajero que factura (y el ADMIN); un rol con
    'cajas'/'editar' en la matriz no alcanza porque el saldo inicial/final del turno se
    fija aca, no con el RBAC generico."""
    return _require_rol(session, id_usuario, {"ADMIN", "CAJERO"}, accion)


def _equipo_actual() -> str:
    """Nombre de esta PC, tal como queda en cajas.equipo al abrir un turno."""
    return socket.gethostname()[:128]


def _describir_turno(caja: Caja) -> str:
    usuario = caja.usuario.nombre_usuario if caja.usuario is not None else "un usuario no registrado"
    equipo = f"en el equipo {caja.equipo}" if caja.equipo else "en un equipo no registrado"
    desde = f"{caja.fecha_apertura:%d/%m/%Y %H:%M}" if caja.fecha_apertura else "fecha no registrada"
    return f"por '{usuario}' {equipo} desde el {desde}"


def _motivo_turno_ya_abierto(session: Session, id_usuario: int) -> str | None:
    """Por que `id_usuario` no puede abrir otro turno desde esta PC, o None si puede. Regla: un solo turno
    abierto por equipo y uno solo por usuario. Si fallan las dos, manda la del equipo: es lo que quien esta
    sentado frente a la PC puede resolver."""
    equipo = _equipo_actual()
    abiertas = (
        session.query(Caja)
        .options(joinedload(Caja.usuario))
        .filter(Caja.fecha_apertura.isnot(None), Caja.fecha_cierre.is_(None))
        .filter(or_(Caja.equipo == equipo, Caja.id_usuario == id_usuario))
        .order_by(Caja.fecha_apertura, Caja.id_caja)
        .all()
    )
    # casefold: la base compara sin distinguir mayusculas, y aca hay que decidir igual.
    del_equipo = next((c for c in abiertas if (c.equipo or "").casefold() == equipo.casefold()), None)
    if del_equipo is not None:
        return (
            f"En este equipo ({equipo}) ya hay una caja abierta: '{del_equipo.nombre_caja}', abierta "
            f"{_describir_turno(del_equipo)}. Cierre ese turno antes de abrir otra caja."
        )
    del_usuario = next((c for c in abiertas if c.id_usuario == id_usuario), None)
    if del_usuario is not None:
        nombre = del_usuario.usuario.nombre_usuario if del_usuario.usuario is not None else str(id_usuario)
        donde = f"en el equipo {del_usuario.equipo}" if del_usuario.equipo else "en un equipo no registrado"
        return (
            f"El usuario '{nombre}' ya tiene una caja abierta: '{del_usuario.nombre_caja}' {donde}, desde el "
            f"{del_usuario.fecha_apertura:%d/%m/%Y %H:%M}. Cierre ese turno antes de abrir otra caja."
        )
    return None


def _bloquear_aperturas_de_caja(session: Session) -> None:
    """Serializa las aperturas de turno hasta el commit/rollback. La regla "un turno por equipo y por usuario"
    involucra varias filas de cajas: bloquear solo la que se abre dejaba que dos aperturas simultaneas de cajas
    distintas no se vieran entre si y pasaran las dos."""
    resultado = session.execute(
        text(
            "SET NOCOUNT ON; DECLARE @r INT; "
            "EXEC @r = sp_getapplock @Resource = 'nexo_apertura_caja', @LockMode = 'Exclusive', "
            "@LockOwner = 'Transaction', @LockTimeout = :espera; SELECT @r;"
        ),
        {"espera": LOCK_TIMEOUT_MS},
    ).scalar()
    if resultado is None or resultado < 0:
        raise ValueError("Otra estacion esta abriendo una caja. Intente de nuevo en unos segundos.")


def _enmascarar_numero_cuenta(numero_cuenta: str | None) -> str | None:
    if not numero_cuenta:
        return numero_cuenta
    visibles = numero_cuenta[-4:]
    return "*" * (len(numero_cuenta) - len(visibles)) + visibles


class BancoService:
    @staticmethod
    def listar_bancos(session: Session, id_usuario: int | None = None) -> list[Banco]:
        require_permiso(session, id_usuario, "bancos", "ver")
        return session.query(Banco).order_by(Banco.nombre_banco).all()

    @staticmethod
    def crear_banco(session: Session, **datos) -> Banco:
        require_permiso(session, datos.get("creado_por"), "bancos", "crear")
        banco = Banco(**datos)
        session.add(banco)
        try:
            session.commit()
        except Exception as e:
            session.rollback()
            if _es_deadlock(e):
                raise
            if _es_lock_timeout(e):
                raise ValueError("La operación tardó demasiado esperando acceso a la cuenta. Intente de nuevo.") from e
            raise ValueError(traducir_error_trigger(e)) from e
        session.refresh(banco)

        AuditoriaService.registrar_evento(
            session,
            id_usuario=banco.creado_por,
            accion="CREAR_BANCO",
            modulo="BANCOS",
            detalle={"id_banco": banco.id_banco, "nombre_banco": banco.nombre_banco},
        )
        return banco

    @staticmethod
    def actualizar_banco(session: Session, id_banco: int, id_usuario: int | None = None, **datos) -> Banco:
        require_permiso(session, id_usuario, "bancos", "editar")
        banco = session.get(Banco, id_banco)
        if banco is None:
            raise ValueError("Banco no encontrado")
        for campo, valor in datos.items():
            setattr(banco, campo, valor)
        try:
            session.commit()
        except Exception as e:
            session.rollback()
            if _es_deadlock(e):
                raise
            if _es_lock_timeout(e):
                raise ValueError("La operación tardó demasiado esperando acceso a la cuenta. Intente de nuevo.") from e
            raise ValueError(traducir_error_trigger(e)) from e
        session.refresh(banco)

        AuditoriaService.registrar_evento(
            session,
            id_usuario=id_usuario,
            accion="ACTUALIZAR_BANCO",
            modulo="BANCOS",
            detalle={"id_banco": banco.id_banco, "campos": list(datos.keys())},
        )
        return banco

    # Un banco nunca se borra fisicamente: FK_cuentas_bancarias_id_banco es ON DELETE NO
    # ACTION, asi que borrar uno con cuentas bancarias asociadas revienta con un
    # IntegrityError crudo de pyodbc -- y aunque no tenga ninguna todavia, podria
    # tenerlas despues, asi que la politica es no permitir el DELETE nunca. Usar
    # cambiar_estado_banco(..., "INACTIVO") para retirarlo de circulacion preservando el
    # historial. Decision de producto 2026-08-22 (hallazgo de auditoria del mismo dia).
    @staticmethod
    def eliminar_banco(session: Session, id_banco: int, id_usuario: int | None = None) -> None:
        require_permiso(session, id_usuario, "bancos", "eliminar")
        raise ValueError(
            "No se puede eliminar un banco para proteger la integridad de los datos. "
            "Use BancoService.cambiar_estado_banco() para desactivarlo."
        )

    @staticmethod
    def cambiar_estado_banco(
        session: Session,
        id_banco: int,
        nuevo_estado: str,
        id_usuario: int | None = None,
    ) -> Banco:
        require_permiso(session, id_usuario, "bancos", "eliminar")
        if nuevo_estado not in ESTADOS_VALIDOS:
            raise ValueError(f"nuevo_estado debe ser uno de {ESTADOS_VALIDOS}")
        banco = session.get(Banco, id_banco)
        if banco is None:
            raise ValueError("Banco no encontrado")

        banco.estado_banco = nuevo_estado
        try:
            session.commit()
        except Exception as e:
            session.rollback()
            if _es_deadlock(e):
                raise
            if _es_lock_timeout(e):
                raise ValueError("La operación tardó demasiado esperando acceso a la cuenta. Intente de nuevo.") from e
            raise ValueError(traducir_error_trigger(e)) from e
        session.refresh(banco)

        AuditoriaService.registrar_evento(
            session,
            id_usuario=id_usuario,
            accion="CAMBIAR_ESTADO_BANCO",
            modulo="BANCOS",
            detalle={"id_banco": banco.id_banco, "nuevo_estado": nuevo_estado},
        )
        return banco

    @staticmethod
    def listar_cuentas(
        session: Session,
        id_banco: int | None = None,
        id_usuario: int | None = None,
        moneda: str | None = None,
    ) -> list[CuentaBancaria]:
        require_permiso(session, id_usuario, "bancos", "ver")
        query = session.query(CuentaBancaria).options(joinedload(CuentaBancaria.banco))
        if id_banco:
            query = query.filter(CuentaBancaria.id_banco == id_banco)
        if moneda:
            query = query.filter(CuentaBancaria.moneda == moneda)
        return query.order_by(CuentaBancaria.id_cuenta).all()

    @staticmethod
    def validar_cuenta_para_pago(
        session: Session, id_cuenta: int | None, metodo_pago: str | None, moneda_pago: str | None = None
    ) -> None:
        """Una cuenta bancaria solo recibe pagos en su moneda: Zelle/Binance a una cuenta en dolares, un pago en
        pesos a una en pesos y el resto de los metodos bancarios a una en bolivares (ver moneda_cuentas.py).
        Sin cuenta (efectivo/caja) no valida nada."""
        if id_cuenta is None:
            return
        cuenta = session.get(CuentaBancaria, id_cuenta)
        if cuenta is None:
            return  # el servicio que llama ya valida que la cuenta exista
        esperada = moneda_para_metodo(metodo_pago, moneda_pago)
        actual = cuenta.moneda or MONEDA_BS
        if actual != esperada:
            raise ValueError(
                f"Un pago por '{metodo_pago}' en {nombre_moneda(esperada)} no puede ir a la cuenta "
                f"{_enmascarar_numero_cuenta(cuenta.numero_cuenta)}, que es en {nombre_moneda(actual)}. "
                "Elija una cuenta en la moneda del pago."
            )

    @staticmethod
    def crear_cuenta(session: Session, **datos) -> CuentaBancaria:
        require_permiso(session, datos.get("creado_por"), "bancos", "crear")
        banco = session.get(Banco, datos.get("id_banco"))
        if banco is None:
            raise ValueError("Banco no encontrado")
        if banco.estado_banco != "ACTIVO":
            raise ValueError(f"El banco '{banco.nombre_banco}' esta inactivo")
        cuenta = CuentaBancaria(**datos)
        session.add(cuenta)
        try:
            session.commit()
        except Exception as e:
            session.rollback()
            if _es_deadlock(e):
                raise
            if es_duplicado(e, "UQ_cuentas_bancarias_numero_cuenta"):
                raise ValueError(
                    f"Ya existe una cuenta bancaria con numero_cuenta='{datos.get('numero_cuenta')}'"
                ) from e
            if _es_lock_timeout(e):
                raise ValueError("La operación tardó demasiado esperando acceso a la cuenta. Intente de nuevo.") from e
            raise ValueError(traducir_error_trigger(e)) from e
        session.refresh(cuenta)

        AuditoriaService.registrar_evento(
            session,
            id_usuario=cuenta.creado_por,
            accion="CREAR_CUENTA_BANCARIA",
            modulo="BANCOS",
            detalle={
                "id_cuenta": cuenta.id_cuenta,
                "numero_cuenta": _enmascarar_numero_cuenta(cuenta.numero_cuenta),
            },
        )
        return cuenta

    @staticmethod
    def actualizar_cuenta(session: Session, id_cuenta: int, id_usuario: int | None = None, **datos) -> CuentaBancaria:
        require_permiso(session, id_usuario, "bancos", "editar")
        cuenta = session.get(CuentaBancaria, id_cuenta)
        if cuenta is None:
            raise ValueError("Cuenta bancaria no encontrada")
        campos_saldo = {"saldo_total_banco", "saldo_total_banco_bs", "saldo_total_banco_cop"} & datos.keys()
        if campos_saldo:
            # El saldo solo se mueve con movimientos bancarios (BancoMovimientoService.crear,
            # pagos, cobros): editarlo directo no deja ningun movimiento que explique la
            # diferencia. Antes esto solo lo impedia la UI (campo deshabilitado).
            raise ValueError("El saldo de una cuenta bancaria no se edita: registre un movimiento bancario")
        for campo, valor in datos.items():
            setattr(cuenta, campo, valor)
        try:
            session.commit()
        except Exception as e:
            session.rollback()
            if _es_deadlock(e):
                raise
            if _es_lock_timeout(e):
                raise ValueError("La operación tardó demasiado esperando acceso a la cuenta. Intente de nuevo.") from e
            raise ValueError(traducir_error_trigger(e)) from e
        session.refresh(cuenta)

        AuditoriaService.registrar_evento(
            session,
            id_usuario=id_usuario,
            accion="ACTUALIZAR_CUENTA_BANCARIA",
            modulo="BANCOS",
            detalle={"id_cuenta": cuenta.id_cuenta, "campos": list(datos.keys())},
        )
        return cuenta

    # Una cuenta bancaria nunca se borra fisicamente: FK_banco_movimientos_id_cuenta,
    # FK_pagos_cobros_id_cuenta_bancaria, FK_pagos_proveedores_id_cuenta_bancaria y
    # FK_cxp_otros_id_cuenta_bancaria (todas ON DELETE NO ACTION) hacen que borrar una
    # con movimientos o pagos ya registrados reviente con un IntegrityError crudo de
    # pyodbc -- y aunque no tenga ninguno todavia, podria tenerlos despues, asi que la
    # politica es no permitir el DELETE nunca. Usar cambiar_estado_cuenta(...,
    # "INACTIVO") para retirarla de circulacion preservando el historial. Decision de
    # producto 2026-08-22 (hallazgo de auditoria del mismo dia).
    @staticmethod
    def eliminar_cuenta(session: Session, id_cuenta: int, id_usuario: int | None = None) -> None:
        require_permiso(session, id_usuario, "bancos", "eliminar")
        raise ValueError(
            "No se puede eliminar una cuenta bancaria para proteger la integridad de los datos. "
            "Use BancoService.cambiar_estado_cuenta() para desactivarla."
        )

    @staticmethod
    def cambiar_estado_cuenta(
        session: Session,
        id_cuenta: int,
        nuevo_estado: str,
        id_usuario: int | None = None,
    ) -> CuentaBancaria:
        require_permiso(session, id_usuario, "bancos", "eliminar")
        if nuevo_estado not in ESTADOS_VALIDOS:
            raise ValueError(f"nuevo_estado debe ser uno de {ESTADOS_VALIDOS}")
        cuenta = session.get(CuentaBancaria, id_cuenta)
        if cuenta is None:
            raise ValueError("Cuenta bancaria no encontrada")

        cuenta.estado_cuenta = nuevo_estado
        try:
            session.commit()
        except Exception as e:
            session.rollback()
            if _es_deadlock(e):
                raise
            if _es_lock_timeout(e):
                raise ValueError("La operación tardó demasiado esperando acceso a la cuenta. Intente de nuevo.") from e
            raise ValueError(traducir_error_trigger(e)) from e
        session.refresh(cuenta)

        AuditoriaService.registrar_evento(
            session,
            id_usuario=id_usuario,
            accion="CAMBIAR_ESTADO_CUENTA_BANCARIA",
            modulo="BANCOS",
            detalle={"id_cuenta": cuenta.id_cuenta, "nuevo_estado": nuevo_estado},
        )
        return cuenta

    @staticmethod
    def obtener_resumen_cuentas(session: Session, id_usuario: int | None = None) -> list[dict]:
        require_permiso(session, id_usuario, "bancos", "ver")
        cuentas = (
            session.query(CuentaBancaria)
            .options(joinedload(CuentaBancaria.banco))
            .order_by(CuentaBancaria.id_cuenta)
            .all()
        )
        return [
            {
                "id_cuenta": cuenta.id_cuenta,
                "banco": cuenta.banco.nombre_banco if cuenta.banco else None,
                "numero_cuenta": _enmascarar_numero_cuenta(cuenta.numero_cuenta),
                "tipo_cuenta": cuenta.tipo_cuenta_banco,
                "nombre_titular": cuenta.nombre_titular,
                "saldo_actual": cuenta.saldo_total_banco,
            }
            for cuenta in cuentas
        ]

    @staticmethod
    def obtener_movimientos(
        session: Session,
        id_cuenta: int | None = None,
        fecha_desde: date | datetime | None = None,
        fecha_hasta: date | datetime | None = None,
        tipo_movimiento: str | None = None,
        id_usuario: int | None = None,
    ) -> list[BancoMovimiento]:
        require_permiso(session, id_usuario, "bancos", "ver")
        if tipo_movimiento and tipo_movimiento not in TIPOS_MOVIMIENTO_BANCO:
            raise ValueError(f"tipo_movimiento invalido: {tipo_movimiento}")

        query = session.query(BancoMovimiento)
        if id_cuenta:
            query = query.filter(BancoMovimiento.id_cuenta == id_cuenta)
        if fecha_desde:
            query = query.filter(BancoMovimiento.fecha_movimiento >= fecha_desde)
        if fecha_hasta:
            query = query.filter(BancoMovimiento.fecha_movimiento <= fecha_hasta)
        if tipo_movimiento:
            query = query.filter(BancoMovimiento.tipo_movimiento == tipo_movimiento)

        return query.order_by(BancoMovimiento.fecha_movimiento.desc()).all()

    @staticmethod
    def _registrar_egreso_vuelto(
        session: Session,
        id_cuenta: int,
        monto: Decimal,
        descripcion: str,
        referencia: str,
        id_usuario: int | None,
        fecha: datetime,
        monto_bolivares: Decimal | None = None,
        tasa_cambio: Decimal | None = None,
    ) -> BancoMovimiento:
        """Inserta el BancoMovimiento tipo 'cargo' del vuelto bancario (pago movil o
        transferencia) de una factura de contado -- SIN commit ni require_permiso propio: el
        permiso/autorizacion de vuelto ya se resuelve en VentaService.emitir_factura, este
        helper vive DENTRO de esa misma transaccion atomica, igual que
        PagoService._aplicar_pago_cobro. tipo_movimiento='cargo' es el mismo valor que ya usa
        trg_pagos_proveedores_io para egresos a proveedores -- trg_banco_movimientos_saldo ya
        resta saldo_total_banco para 'cargo' automaticamente."""
        movimiento = BancoMovimiento(
            id_cuenta=id_cuenta,
            tipo_movimiento="cargo",
            monto_movimiento=monto,
            monto_bolivares=monto_bolivares,
            tasa_cambio=tasa_cambio,
            fecha_movimiento=fecha,
            referencia_movimiento=referencia,
            descripcion_movimiento=descripcion,
            creado_por=id_usuario,
            fecha_creacion=datetime.now(),
        )
        session.add(movimiento)
        session.flush()
        return movimiento

    @staticmethod
    def _registrar_ingreso_excedente(
        session: Session,
        id_cuenta: int,
        monto: Decimal,
        descripcion: str,
        id_usuario: int | None,
        fecha: datetime,
        monto_bolivares: Decimal | None = None,
        tasa_cambio: Decimal | None = None,
        referencia: str | None = None,
    ) -> BancoMovimiento:
        """Cuando una forma de pago bancaria tiende mas de lo que _aplicar_pago_cobro
        aplica a la cuenta por cobrar (capado a su saldo_pendiente -- ver VentaService.
        emitir_factura), el 'abono' que crea trg_pagos_cobros_io solo cubre el monto
        aplicado, no el monto realmente recibido en la cuenta. Sin este ingreso adicional
        por la diferencia, el egreso del vuelto (_registrar_egreso_vuelto) restaria dos
        veces ese excedente: una vez porque nunca se abono, y otra al registrarse como
        salida. tipo_movimiento='abono' -- mismo valor que ya usa trg_pagos_cobros_io para
        cobros a cliente; trg_banco_movimientos_saldo lo suma automaticamente. Tambien lo
        usa NotaCreditoService.reembolsar_nota_credito_proveedor (con referencia)."""
        movimiento = BancoMovimiento(
            id_cuenta=id_cuenta,
            tipo_movimiento="abono",
            monto_movimiento=monto,
            monto_bolivares=monto_bolivares,
            tasa_cambio=tasa_cambio,
            fecha_movimiento=fecha,
            referencia_movimiento=referencia,
            descripcion_movimiento=descripcion,
            creado_por=id_usuario,
            fecha_creacion=datetime.now(),
        )
        session.add(movimiento)
        session.flush()
        return movimiento


class CajaService:
    @staticmethod
    def listar_cajas(session: Session, id_usuario: int | None = None) -> list[Caja]:
        require_permiso(session, id_usuario, "cajas", "ver")
        return session.query(Caja).options(joinedload(Caja.usuario)).order_by(Caja.nombre_caja).all()

    @staticmethod
    def crear_caja(session: Session, nombre_caja: str, id_usuario: int | None) -> Caja:
        """Da de alta una caja nueva (turno todavia no abierto, id_usuario/fecha_apertura
        quedan NULL hasta que alguien la abra con abrir_caja()). Restringido a ADMIN:
        crear una caja fisica es un acto de configuracion del negocio, no una operacion
        diaria -- a diferencia de abrir/cerrar turno, que tambien puede hacer un CAJERO
        (_require_admin_o_cajero)."""
        _require_admin(session, id_usuario)
        nombre_caja = (nombre_caja or "").strip()
        if not nombre_caja:
            raise ValueError("El nombre de la caja es obligatorio")

        caja = Caja(nombre_caja=nombre_caja, estado_caja="CERRADA")
        session.add(caja)
        try:
            session.commit()
        except Exception as e:
            session.rollback()
            if _es_deadlock(e):
                raise
            if es_duplicado(e, "UQ_cajas_nombre_caja"):
                raise ValueError(f"Ya existe una caja llamada '{nombre_caja}'") from e
            if _es_lock_timeout(e):
                raise ValueError("La operación tardó demasiado esperando acceso a la cuenta. Intente de nuevo.") from e
            raise ValueError(traducir_error_trigger(e)) from e
        session.refresh(caja)

        logger.info("Caja creada: nombre=%s usuario=%s", caja.nombre_caja, id_usuario)

        AuditoriaService.registrar_evento(
            session,
            id_usuario=id_usuario,
            accion="CREAR_CAJA",
            modulo="CAJAS",
            detalle={"id_caja": caja.id_caja, "nombre_caja": caja.nombre_caja},
        )
        return caja

    @staticmethod
    def actualizar_nombre_caja(session: Session, id_caja: int, nombre_caja: str, id_usuario: int | None) -> Caja:
        """Renombra una caja (solo el nombre -- su turno y configuracion no se editan aca).
        Pasa por la matriz RBAC ('cajas'/'editar'): ADMIN la tiene por bypass y ningun
        seed se la da a otro rol, asi que por defecto solo ADMIN renombra; un ADMIN
        puede otorgarla a otro rol desde Roles de Usuario. Distinto de crear_caja()
        (_require_admin, rol literal) y de abrir/cerrar turno (_require_admin_o_cajero):
        renombrar no mueve dinero ni abre turnos."""
        require_permiso(session, id_usuario, "cajas", "editar")
        nombre_caja = (nombre_caja or "").strip()
        if not nombre_caja:
            raise ValueError("El nombre de la caja es obligatorio")
        caja = session.get(Caja, id_caja)
        if caja is None:
            raise ValueError("Caja no encontrada")
        nombre_anterior = caja.nombre_caja
        if nombre_anterior == nombre_caja:
            return caja
        caja.nombre_caja = nombre_caja
        try:
            session.commit()
        except Exception as e:
            session.rollback()
            if _es_deadlock(e):
                raise
            if es_duplicado(e, "UQ_cajas_nombre_caja"):
                raise ValueError(f"Ya existe una caja llamada '{nombre_caja}'") from e
            if _es_lock_timeout(e):
                raise ValueError("La operación tardó demasiado esperando acceso a la cuenta. Intente de nuevo.") from e
            raise ValueError(traducir_error_trigger(e)) from e
        session.refresh(caja)

        logger.info(
            "Caja renombrada: id=%s '%s' -> '%s' usuario=%s",
            caja.id_caja,
            nombre_anterior,
            caja.nombre_caja,
            id_usuario,
        )

        AuditoriaService.registrar_evento(
            session,
            id_usuario=id_usuario,
            accion="EDITAR_CAJA",
            modulo="CAJAS",
            detalle={
                "id_caja": caja.id_caja,
                "nombre_anterior": nombre_anterior,
                "nombre_caja": caja.nombre_caja,
            },
        )
        return caja

    @staticmethod
    def motivo_que_impide_abrir(session: Session, id_usuario: int) -> str | None:
        """Para avisar ANTES de que el cajero elija caja y saldo. Es informativo: abrir_caja() vuelve a
        comprobarlo bajo bloqueo."""
        _require_admin_o_cajero(session, id_usuario)
        return _motivo_turno_ya_abierto(session, id_usuario)

    @staticmethod
    def abrir_caja(session: Session, id_caja: int, id_usuario: int, saldo_apertura) -> Caja:
        _require_admin_o_cajero(session, id_usuario)
        aplicar_lock_timeout(session)
        try:
            # Primero el bloqueo global de aperturas y despues la fila: siempre en ese orden.
            _bloquear_aperturas_de_caja(session)
            # WITH (UPDLOCK, ROWLOCK): mismo patron que C1/C18 -- bloquea la fila hasta el
            # commit para que una segunda apertura/cierre concurrente sobre la misma caja
            # espere en vez de leer el mismo estado stale y pisar el saldo_apertura ya fijado
            # (C22).
            caja = session.execute(
                select(Caja)
                .where(Caja.id_caja == id_caja)
                .with_hint(Caja, "WITH (UPDLOCK, ROWLOCK)", dialect_name="mssql")
            ).scalar_one_or_none()
            if caja is None:
                raise ValueError("Caja no encontrada")
            if caja.fecha_apertura is not None and caja.fecha_cierre is None:
                raise ValueError(f"La caja '{caja.nombre_caja}' ya esta abierta {_describir_turno(caja)}")
            motivo = _motivo_turno_ya_abierto(session, id_usuario)
            if motivo is not None:
                raise ValueError(motivo)
        except ValueError:
            # El rollback suelta los bloqueos ya: quien llama muestra el aviso con la sesion abierta.
            session.rollback()
            raise

        caja.fecha_apertura = datetime.now()
        caja.fecha_cierre = None
        caja.saldo_apertura = saldo_apertura
        caja.saldo_cierre = None
        caja.estado_caja = "ABIERTA"
        caja.id_usuario = id_usuario
        caja.equipo = _equipo_actual()

        try:
            session.commit()
        except Exception as e:
            session.rollback()
            if _es_deadlock(e):
                raise
            if _es_lock_timeout(e):
                raise ValueError("La operación tardó demasiado esperando acceso a la cuenta. Intente de nuevo.") from e
            raise ValueError(traducir_error_trigger(e)) from e
        session.refresh(caja)

        logger.info(
            "Caja %s (id=%s) abierta: saldo_apertura=%s usuario=%s",
            caja.nombre_caja,
            caja.id_caja,
            saldo_apertura,
            id_usuario,
        )

        AuditoriaService.registrar_evento(
            session,
            id_usuario=id_usuario,
            accion="APERTURA_CAJA",
            modulo="CAJAS",
            detalle=f"Caja '{caja.nombre_caja}' (id={caja.id_caja}) abierta con saldo {saldo_apertura}",
        )
        return caja

    @staticmethod
    def cerrar_caja(session: Session, id_caja: int, id_usuario_cierre: int) -> Caja:
        _require_admin_o_cajero(session, id_usuario_cierre)
        aplicar_lock_timeout(session)
        # Ver el comentario de abrir_caja() -- mismo patron.
        caja = session.execute(
            select(Caja).where(Caja.id_caja == id_caja).with_hint(Caja, "WITH (UPDLOCK, ROWLOCK)", dialect_name="mssql")
        ).scalar_one_or_none()
        if caja is None:
            raise ValueError("Caja no encontrada")
        if caja.fecha_apertura is None or caja.fecha_cierre is not None:
            raise ValueError(f"La caja '{caja.nombre_caja}' no tiene un turno abierto")

        caja.fecha_cierre = datetime.now()
        caja.estado_caja = "CERRADA"
        caja.modificado_por = id_usuario_cierre

        try:
            session.commit()
        except Exception as e:
            session.rollback()
            if _es_deadlock(e):
                raise
            if _es_lock_timeout(e):
                raise ValueError("La operación tardó demasiado esperando acceso a la cuenta. Intente de nuevo.") from e
            raise ValueError(traducir_error_trigger(e)) from e
        session.refresh(caja)

        logger.info(
            "Caja %s (id=%s) cerrada: saldo_cierre=%s usuario=%s",
            caja.nombre_caja,
            caja.id_caja,
            caja.saldo_cierre,
            id_usuario_cierre,
        )

        AuditoriaService.registrar_evento(
            session,
            id_usuario=id_usuario_cierre,
            accion="CIERRE_CAJA",
            modulo="CAJAS",
            detalle=f"Caja '{caja.nombre_caja}' (id={caja.id_caja}) cerrada con saldo_cierre {caja.saldo_cierre}",
        )
        return caja

    @staticmethod
    def obtener_estado_cajas(session: Session, id_usuario: int | None = None) -> list[dict]:
        cajas = CajaService.listar_cajas(session, id_usuario=id_usuario)
        resultado = []
        for caja in cajas:
            esta_abierta = caja.fecha_apertura is not None and caja.fecha_cierre is None

            query_movimientos = session.query(func.count(CajaMovimiento.id_movimiento)).filter(
                CajaMovimiento.id_caja == caja.id_caja
            )
            if caja.fecha_apertura is not None:
                query_movimientos = query_movimientos.filter(CajaMovimiento.fecha_registro >= caja.fecha_apertura)
            if caja.fecha_cierre is not None:
                query_movimientos = query_movimientos.filter(CajaMovimiento.fecha_registro <= caja.fecha_cierre)
            cantidad_movimientos = query_movimientos.scalar()

            resultado.append(
                {
                    "id_caja": caja.id_caja,
                    "nombre_caja": caja.nombre_caja,
                    "cajero": caja.usuario.nombre_usuario if caja.usuario else None,
                    "estado": "ABIERTA" if esta_abierta else "CERRADA",
                    "fecha_apertura": caja.fecha_apertura,
                    "saldo_apertura": caja.saldo_apertura,
                    "saldo_cierre": caja.saldo_cierre,
                    "cantidad_movimientos": cantidad_movimientos,
                    "equipo": caja.equipo,
                }
            )
        return resultado

    @staticmethod
    def registrar_movimiento_manual(
        session: Session,
        id_caja: int,
        tipo: str,
        monto,
        descripcion: str | None,
        id_usuario: int | None,
    ) -> CajaMovimiento:
        require_permiso(session, id_usuario, "cajas", "crear")
        if tipo not in TIPOS_MOVIMIENTO_CAJA:
            raise ValueError(f"tipo invalido: {tipo}, debe ser uno de {TIPOS_MOVIMIENTO_CAJA}")
        if Decimal(str(monto)) <= 0:
            raise ValueError("El monto debe ser mayor a cero")
        aplicar_lock_timeout(session)
        # WITH (UPDLOCK, ROWLOCK): mismo patron que los demas egresos de caja -- serializa
        # dos salidas concurrentes para que no lean el mismo saldo.
        caja = session.execute(
            select(Caja).where(Caja.id_caja == id_caja).with_hint(Caja, "WITH (UPDLOCK, ROWLOCK)", dialect_name="mssql")
        ).scalar_one_or_none()
        if caja is None:
            raise ValueError("Caja no encontrada")
        if caja.fecha_apertura is None or caja.fecha_cierre is not None:
            raise ValueError(f"La caja '{caja.nombre_caja}' no tiene un turno abierto")
        # Un movimiento manual es dinero que entra o sale sin ninguna venta/compra que lo
        # explique: sin descripcion, en un arqueo no hay forma de saber que fue.
        descripcion = (descripcion or "").strip()
        if not descripcion:
            raise ValueError("Indique el motivo del movimiento de caja")
        if tipo == "salida":
            saldo_actual = CajaService.calcular_saldo_actual(session, id_caja)
            if saldo_actual < Decimal(str(monto)):
                raise ValueError(
                    f"La caja '{caja.nombre_caja}' no tiene saldo suficiente: disponible ${saldo_actual}, "
                    f"requerido ${Decimal(str(monto))}"
                )

        movimiento = CajaMovimiento(
            id_caja=id_caja,
            tipo_movimiento=tipo,
            descripcion_movimiento=descripcion,
            monto_movimiento=monto,
            fecha_registro=datetime.now(),
            creado_por=id_usuario,
        )
        session.add(movimiento)
        try:
            session.commit()
        except Exception as e:
            session.rollback()
            if _es_deadlock(e):
                raise
            if _es_lock_timeout(e):
                raise ValueError("La operación tardó demasiado esperando acceso a la cuenta. Intente de nuevo.") from e
            raise ValueError(traducir_error_trigger(e)) from e
        session.refresh(movimiento)

        logger.info(
            "Movimiento manual de caja %s: tipo=%s monto=%s usuario=%s",
            id_caja,
            tipo,
            movimiento.monto_movimiento,
            id_usuario,
        )

        AuditoriaService.registrar_evento(
            session,
            id_usuario=id_usuario,
            accion="MOVIMIENTO_MANUAL_CAJA",
            modulo="CAJAS",
            detalle={
                "id_caja": id_caja,
                "tipo": tipo,
                "monto": str(movimiento.monto_movimiento),
                "descripcion": descripcion,
            },
        )
        return movimiento

    @staticmethod
    def calcular_saldo_actual(session: Session, id_caja: int) -> Decimal:
        """Saldo EN VIVO (antes del cierre) de una caja con turno abierto -- equivalente
        Python de trg_cajas_cierre (schema_sqlserver.sql): saldo_apertura + SUM(entrada) -
        SUM(salida) de caja_movimientos con fecha_registro >= fecha_apertura, sin esperar a
        un UPDATE de cierre. No toma su propio lock: si el caller necesita evitar una carrera
        sobre el saldo (ej. VentaService.emitir_factura al validar un vuelto en efectivo),
        debe tomar su propio WITH (UPDLOCK, ROWLOCK) sobre Caja ANTES de llamar a este
        helper, igual que ya hacen abrir_caja/cerrar_caja."""
        caja = session.get(Caja, id_caja)
        if caja is None:
            raise ValueError("Caja no encontrada")
        if caja.fecha_apertura is None or caja.fecha_cierre is not None:
            raise ValueError(f"La caja '{caja.nombre_caja}' no tiene un turno abierto")

        entradas = (
            session.query(func.coalesce(func.sum(CajaMovimiento.monto_movimiento), 0))
            .filter(
                CajaMovimiento.id_caja == id_caja,
                CajaMovimiento.tipo_movimiento == "entrada",
                CajaMovimiento.fecha_registro >= caja.fecha_apertura,
            )
            .scalar()
        )
        salidas = (
            session.query(func.coalesce(func.sum(CajaMovimiento.monto_movimiento), 0))
            .filter(
                CajaMovimiento.id_caja == id_caja,
                CajaMovimiento.tipo_movimiento == "salida",
                CajaMovimiento.fecha_registro >= caja.fecha_apertura,
            )
            .scalar()
        )
        saldo_apertura = caja.saldo_apertura if caja.saldo_apertura is not None else Decimal("0.00")
        return saldo_apertura + Decimal(str(entradas)) - Decimal(str(salidas))

    @staticmethod
    def listar_movimientos_turno(session: Session, id_caja: int, id_usuario: int | None = None) -> list[CajaMovimiento]:
        """Movimientos del turno EN CURSO (o del ultimo turno si ya se cerro) -- mismo
        filtro de rango de fecha que calcular_saldo_actual(), para que el detalle mostrado
        antes de cerrar coincida exactamente con lo que compone el saldo calculado."""
        require_permiso(session, id_usuario, "cajas", "ver")
        caja = session.get(Caja, id_caja)
        if caja is None:
            raise ValueError("Caja no encontrada")
        if caja.fecha_apertura is None:
            return []

        query = session.query(CajaMovimiento).filter(
            CajaMovimiento.id_caja == id_caja,
            CajaMovimiento.fecha_registro >= caja.fecha_apertura,
        )
        if caja.fecha_cierre is not None:
            query = query.filter(CajaMovimiento.fecha_registro <= caja.fecha_cierre)
        return query.order_by(CajaMovimiento.fecha_registro.desc()).all()

    @staticmethod
    def _registrar_egreso_vuelto(
        session: Session,
        id_caja: int,
        monto: Decimal,
        descripcion: str,
        id_usuario: int | None,
        fecha: datetime,
    ) -> CajaMovimiento:
        """Inserta el CajaMovimiento tipo 'salida' del vuelto en efectivo de una factura de
        contado -- SIN commit ni require_permiso propio (el permiso/autorizacion de vuelto ya
        se resuelve en VentaService.emitir_factura; este helper vive DENTRO de esa misma
        transaccion atomica, igual que PagoService._aplicar_pago_cobro). No hay trigger sobre
        caja_movimientos: el saldo_cierre se refleja solo en el proximo cierre de turno
        (trg_cajas_cierre) o en caliente via calcular_saldo_actual()."""
        movimiento = CajaMovimiento(
            id_caja=id_caja,
            tipo_movimiento="salida",
            descripcion_movimiento=descripcion,
            monto_movimiento=monto,
            fecha_registro=fecha,
            creado_por=id_usuario,
        )
        session.add(movimiento)
        session.flush()
        return movimiento

    @staticmethod
    def _registrar_ingreso_excedente(
        session: Session,
        id_caja: int,
        monto: Decimal,
        descripcion: str,
        id_usuario: int | None,
        fecha: datetime,
    ) -> CajaMovimiento:
        """Ver BancoService._registrar_ingreso_excedente: mismo motivo, version caja. Una
        forma de pago en efectivo que tiende mas de lo que _aplicar_pago_cobro aplica a la
        cuenta por cobrar (capado a su saldo_pendiente) solo deja una 'entrada' por el monto
        aplicado -- el resto del efectivo SI entro fisicamente a esta caja, y sin esta
        entrada adicional por la diferencia, _registrar_egreso_vuelto restaria ese mismo
        excedente una segunda vez al dar el vuelto."""
        movimiento = CajaMovimiento(
            id_caja=id_caja,
            tipo_movimiento="entrada",
            descripcion_movimiento=descripcion,
            monto_movimiento=monto,
            fecha_registro=fecha,
            creado_por=id_usuario,
        )
        session.add(movimiento)
        session.flush()
        return movimiento
