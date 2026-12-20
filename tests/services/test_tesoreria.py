import socket
from decimal import Decimal

import pytest

from app.db.models import Caja, Rol, Usuario
from app.services.permisos import PermisoDenegadoError, PermisoService
from app.services.tesoreria import BancoService, CajaService
from tests.factories import (
    crear_banco,
    crear_caja,
    crear_cuenta_bancaria,
    crear_permiso,
    crear_rol,
    crear_usuario,
    crear_usuario_admin,
)

# --- BancoService ---------------------------------------------------------


def test_crear_banco_y_listar(db_session):
    admin = crear_usuario_admin(db_session)
    crear_banco(db_session, nombre_banco="Banco Z")
    crear_banco(db_session, nombre_banco="Banco A")

    bancos = BancoService.listar_bancos(db_session, id_usuario=admin.id_usuario)

    assert [b.nombre_banco for b in bancos if b.nombre_banco in ("Banco A", "Banco Z")] == ["Banco A", "Banco Z"]


def test_listar_bancos_sin_usuario_autorizado_falla(db_session):
    with pytest.raises(PermisoDenegadoError):
        BancoService.listar_bancos(db_session)


def test_crear_banco_sin_usuario_autorizado_falla(db_session):
    with pytest.raises(PermisoDenegadoError):
        BancoService.crear_banco(db_session, nombre_banco="Banco Z")


def test_actualizar_banco_inexistente(db_session):
    admin = crear_usuario_admin(db_session)
    with pytest.raises(ValueError, match="Banco no encontrado"):
        BancoService.actualizar_banco(db_session, 999999, id_usuario=admin.id_usuario, nombre_banco="X")


def test_eliminar_banco_siempre_falla_para_proteger_integridad(db_session):
    admin = crear_usuario_admin(db_session)
    banco = crear_banco(db_session)
    with pytest.raises(ValueError, match="No se puede eliminar"):
        BancoService.eliminar_banco(db_session, banco.id_banco, id_usuario=admin.id_usuario)
    assert len(BancoService.listar_bancos(db_session, id_usuario=admin.id_usuario)) == 1


def test_cambiar_estado_banco_desactiva(db_session):
    admin = crear_usuario_admin(db_session)
    banco = crear_banco(db_session)

    actualizado = BancoService.cambiar_estado_banco(db_session, banco.id_banco, "INACTIVO", id_usuario=admin.id_usuario)

    assert actualizado.estado_banco == "INACTIVO"


def test_cambiar_estado_banco_estado_invalido(db_session):
    admin = crear_usuario_admin(db_session)
    banco = crear_banco(db_session)

    with pytest.raises(ValueError, match="nuevo_estado"):
        BancoService.cambiar_estado_banco(db_session, banco.id_banco, "BLOQUEADO", id_usuario=admin.id_usuario)


def test_cambiar_estado_banco_inexistente(db_session):
    admin = crear_usuario_admin(db_session)
    with pytest.raises(ValueError, match="Banco no encontrado"):
        BancoService.cambiar_estado_banco(db_session, 999999, "INACTIVO", id_usuario=admin.id_usuario)


def test_cambiar_estado_banco_sin_usuario_autorizado_falla(db_session):
    banco = crear_banco(db_session)
    with pytest.raises(PermisoDenegadoError):
        BancoService.cambiar_estado_banco(db_session, banco.id_banco, "INACTIVO")


def test_crear_cuenta_banco_inexistente(db_session):
    admin = crear_usuario_admin(db_session)
    with pytest.raises(ValueError, match="Banco no encontrado"):
        BancoService.crear_cuenta(
            db_session,
            id_banco=999999,
            numero_cuenta="123",
            creado_por=admin.id_usuario,
        )


def test_crear_cuenta_ok(db_session):
    admin = crear_usuario_admin(db_session)
    banco = crear_banco(db_session)
    cuenta = BancoService.crear_cuenta(
        db_session,
        id_banco=banco.id_banco,
        numero_cuenta="0123456789",
        creado_por=admin.id_usuario,
    )
    assert cuenta.id_cuenta is not None
    assert cuenta.saldo_total_banco == Decimal("0.00")


def test_crear_cuenta_banco_inactivo_falla(db_session):
    admin = crear_usuario_admin(db_session)
    banco = crear_banco(db_session, estado_banco="INACTIVO")
    with pytest.raises(ValueError, match="inactivo"):
        BancoService.crear_cuenta(
            db_session,
            id_banco=banco.id_banco,
            numero_cuenta="0123456789",
            creado_por=admin.id_usuario,
        )


def test_actualizar_cuenta_inexistente(db_session):
    admin = crear_usuario_admin(db_session)
    with pytest.raises(ValueError, match="Cuenta bancaria no encontrada"):
        BancoService.actualizar_cuenta(db_session, 999999, id_usuario=admin.id_usuario, nombre_titular="X")


def test_eliminar_cuenta_siempre_falla_para_proteger_integridad(db_session):
    admin = crear_usuario_admin(db_session)
    cuenta = crear_cuenta_bancaria(db_session)
    with pytest.raises(ValueError, match="No se puede eliminar"):
        BancoService.eliminar_cuenta(db_session, cuenta.id_cuenta, id_usuario=admin.id_usuario)
    assert len(BancoService.listar_cuentas(db_session, id_usuario=admin.id_usuario)) == 1


def test_cambiar_estado_cuenta_desactiva(db_session):
    admin = crear_usuario_admin(db_session)
    cuenta = crear_cuenta_bancaria(db_session)

    actualizada = BancoService.cambiar_estado_cuenta(
        db_session, cuenta.id_cuenta, "INACTIVO", id_usuario=admin.id_usuario
    )

    assert actualizada.estado_cuenta == "INACTIVO"


def test_cambiar_estado_cuenta_estado_invalido(db_session):
    admin = crear_usuario_admin(db_session)
    cuenta = crear_cuenta_bancaria(db_session)

    with pytest.raises(ValueError, match="nuevo_estado"):
        BancoService.cambiar_estado_cuenta(db_session, cuenta.id_cuenta, "BLOQUEADO", id_usuario=admin.id_usuario)


def test_cambiar_estado_cuenta_inexistente(db_session):
    admin = crear_usuario_admin(db_session)
    with pytest.raises(ValueError, match="Cuenta bancaria no encontrada"):
        BancoService.cambiar_estado_cuenta(db_session, 999999, "INACTIVO", id_usuario=admin.id_usuario)


def test_cambiar_estado_cuenta_sin_usuario_autorizado_falla(db_session):
    cuenta = crear_cuenta_bancaria(db_session)
    with pytest.raises(PermisoDenegadoError):
        BancoService.cambiar_estado_cuenta(db_session, cuenta.id_cuenta, "INACTIVO")


def test_obtener_resumen_cuentas_enmascara_numero(db_session):
    admin = crear_usuario_admin(db_session)
    crear_cuenta_bancaria(db_session, numero_cuenta="01021234567890123456")

    resumen = BancoService.obtener_resumen_cuentas(db_session, id_usuario=admin.id_usuario)

    assert len(resumen) == 1
    numero_enmascarado = resumen[0]["numero_cuenta"]
    assert numero_enmascarado.endswith("3456")
    assert numero_enmascarado.startswith("*")
    assert "0102" not in numero_enmascarado


def test_obtener_movimientos_tipo_invalido(db_session):
    admin = crear_usuario_admin(db_session)
    with pytest.raises(ValueError, match="tipo_movimiento invalido"):
        BancoService.obtener_movimientos(db_session, tipo_movimiento="no_existe", id_usuario=admin.id_usuario)


def test_obtener_movimientos_sin_usuario_autorizado_falla(db_session):
    with pytest.raises(PermisoDenegadoError):
        BancoService.obtener_movimientos(db_session)


# --- CajaService ------------------------------------------------------------


def test_listar_cajas(db_session):
    admin = crear_usuario_admin(db_session)
    crear_caja(db_session, nombre_caja="Caja Z")
    crear_caja(db_session, nombre_caja="Caja A")

    cajas = CajaService.listar_cajas(db_session, id_usuario=admin.id_usuario)

    assert [c.nombre_caja for c in cajas if c.nombre_caja in ("Caja A", "Caja Z")] == [
        "Caja A",
        "Caja Z",
    ]


def test_listar_cajas_sin_usuario_autorizado_falla(db_session):
    with pytest.raises(PermisoDenegadoError):
        CajaService.listar_cajas(db_session)


def test_crear_caja(db_session):
    admin = crear_usuario_admin(db_session)
    caja = CajaService.crear_caja(db_session, "Caja Principal", id_usuario=admin.id_usuario)

    assert caja.id_caja is not None
    assert caja.nombre_caja == "Caja Principal"
    assert caja.estado_caja == "CERRADA"
    assert caja.fecha_apertura is None


def test_crear_caja_sin_nombre_falla(db_session):
    admin = crear_usuario_admin(db_session)
    with pytest.raises(ValueError, match="nombre de la caja"):
        CajaService.crear_caja(db_session, "   ", id_usuario=admin.id_usuario)


def test_crear_caja_usuario_no_admin_falla(db_session):
    """Crear una caja se restringe a ADMIN, mismo criterio que abrir/cerrar turno (ver
    _require_admin en app/services/tesoreria.py) -- ni siquiera un rol con el permiso
    'cajas'/'crear' explicitamente otorgado alcanza."""
    admin = crear_usuario_admin(db_session)
    rol = crear_rol(db_session)
    permiso = crear_permiso(db_session, recurso="cajas", accion="crear")
    PermisoService.asignar_permiso(db_session, rol.id_rol, permiso.id_permiso, id_usuario=admin.id_usuario)
    usuario = crear_usuario(db_session, id_rol=rol.id_rol)

    with pytest.raises(PermisoDenegadoError):
        CajaService.crear_caja(db_session, "Caja Z", id_usuario=usuario.id_usuario)


def test_actualizar_nombre_caja(db_session):
    """Renombrar usa la matriz RBAC ('cajas'/'editar'), no el rol literal: ADMIN
    bypassa y pasa; un rol con el permiso otorgado explicitamente tambien."""
    admin = crear_usuario_admin(db_session)
    caja = crear_caja(db_session, nombre_caja="Caja Vieja")

    actualizada = CajaService.actualizar_nombre_caja(
        db_session, caja.id_caja, "Caja Nueva", id_usuario=admin.id_usuario
    )
    assert actualizada.nombre_caja == "Caja Nueva"

    # Rol custom con 'cajas'/'editar' asignado: la matriz lo habilita (configurable
    # desde Roles de Usuario).
    rol = crear_rol(db_session)
    permiso = crear_permiso(db_session, recurso="cajas", accion="editar")
    PermisoService.asignar_permiso(db_session, rol.id_rol, permiso.id_permiso, id_usuario=admin.id_usuario)
    usuario = crear_usuario(db_session, id_rol=rol.id_rol)

    otra = CajaService.actualizar_nombre_caja(
        db_session, caja.id_caja, "Caja Renombrada", id_usuario=usuario.id_usuario
    )
    assert otra.nombre_caja == "Caja Renombrada"


def test_actualizar_nombre_caja_sin_permiso_falla(db_session):
    """Un rol sin 'cajas'/'editar' no renombra -- ni siquiera con 'cajas'/'crear'
    (que es lo que tiene el CAJERO)."""
    admin = crear_usuario_admin(db_session)
    rol = crear_rol(db_session)
    for accion in ("ver", "crear"):
        permiso = crear_permiso(db_session, recurso="cajas", accion=accion)
        PermisoService.asignar_permiso(db_session, rol.id_rol, permiso.id_permiso, id_usuario=admin.id_usuario)
    usuario = crear_usuario(db_session, id_rol=rol.id_rol)
    caja = crear_caja(db_session, nombre_caja="Caja Fija")

    with pytest.raises(PermisoDenegadoError):
        CajaService.actualizar_nombre_caja(db_session, caja.id_caja, "Otro Nombre", id_usuario=usuario.id_usuario)

    assert db_session.get(Caja, caja.id_caja).nombre_caja == "Caja Fija"


def test_actualizar_nombre_caja_validaciones(db_session):
    admin = crear_usuario_admin(db_session)
    caja = crear_caja(db_session, nombre_caja="Caja A")
    crear_caja(db_session, nombre_caja="Caja B")

    with pytest.raises(ValueError, match="obligatorio"):
        CajaService.actualizar_nombre_caja(db_session, caja.id_caja, "   ", id_usuario=admin.id_usuario)
    with pytest.raises(ValueError, match="no encontrada"):
        CajaService.actualizar_nombre_caja(db_session, 999999, "X", id_usuario=admin.id_usuario)
    with pytest.raises(ValueError, match="Ya existe"):
        CajaService.actualizar_nombre_caja(db_session, caja.id_caja, "Caja B", id_usuario=admin.id_usuario)


def test_abrir_caja(db_session):
    admin = crear_usuario_admin(db_session)
    caja = crear_caja(db_session)
    abierta = CajaService.abrir_caja(
        db_session,
        caja.id_caja,
        id_usuario=admin.id_usuario,
        saldo_apertura=Decimal("100.00"),
    )

    assert abierta.estado_caja == "ABIERTA"
    assert abierta.saldo_apertura == Decimal("100.00")
    assert abierta.fecha_apertura is not None
    assert abierta.fecha_cierre is None
    assert abierta.equipo == socket.gethostname()[:128]

    estado = CajaService.obtener_estado_cajas(db_session, id_usuario=admin.id_usuario)
    assert next(e for e in estado if e["id_caja"] == caja.id_caja)["equipo"] == abierta.equipo


def _crear_usuario_cajero(session) -> Usuario:
    rol = session.query(Rol).filter_by(nombre="CAJERO").first()
    if rol is None:
        rol = crear_rol(session, nombre="CAJERO")
    return crear_usuario(session, id_rol=rol.id_rol)


def test_abrir_caja_cajero_puede_abrir(db_session):
    """El cajero abre el turno al facturar (ver _require_admin_o_cajero en tesoreria.py)."""
    cajero = _crear_usuario_cajero(db_session)
    caja = crear_caja(db_session)

    abierta = CajaService.abrir_caja(
        db_session,
        caja.id_caja,
        id_usuario=cajero.id_usuario,
        saldo_apertura=Decimal("50.00"),
    )

    assert abierta.estado_caja == "ABIERTA"
    assert abierta.id_usuario == cajero.id_usuario


def test_cerrar_caja_cajero_puede_cerrar(db_session):
    admin = crear_usuario_admin(db_session)
    cajero = _crear_usuario_cajero(db_session)
    caja = crear_caja(db_session)
    CajaService.abrir_caja(db_session, caja.id_caja, id_usuario=admin.id_usuario, saldo_apertura=0)

    cerrada = CajaService.cerrar_caja(db_session, caja.id_caja, id_usuario_cierre=cajero.id_usuario)

    assert cerrada.estado_caja == "CERRADA"
    assert cerrada.modificado_por == cajero.id_usuario


def test_abrir_caja_sin_usuario_autorizado_falla(db_session):
    caja = crear_caja(db_session)
    with pytest.raises(PermisoDenegadoError):
        CajaService.abrir_caja(db_session, caja.id_caja, id_usuario=None, saldo_apertura=Decimal("100.00"))


def test_abrir_caja_inexistente(db_session):
    admin = crear_usuario_admin(db_session)
    with pytest.raises(ValueError, match="Caja no encontrada"):
        CajaService.abrir_caja(db_session, 999999, id_usuario=admin.id_usuario, saldo_apertura=0)


def test_abrir_caja_ya_abierta(db_session):
    admin = crear_usuario_admin(db_session)
    caja = crear_caja(db_session)
    CajaService.abrir_caja(db_session, caja.id_caja, id_usuario=admin.id_usuario, saldo_apertura=0)

    with pytest.raises(ValueError, match="ya esta abierta"):
        CajaService.abrir_caja(db_session, caja.id_caja, id_usuario=admin.id_usuario, saldo_apertura=0)


def test_abrir_caja_usuario_no_admin_falla(db_session):
    """Abrir/cerrar turno se restringe a ADMIN especificamente -- ni siquiera un rol con
    el permiso 'cajas'/'editar' explicitamente otorgado alcanza (ver _require_admin en
    app/services/tesoreria.py). Es justamente el caso que demuestra que ya no basta con
    el RBAC generico."""
    admin = crear_usuario_admin(db_session)
    rol = crear_rol(db_session)
    permiso = crear_permiso(db_session, recurso="cajas", accion="editar")
    PermisoService.asignar_permiso(db_session, rol.id_rol, permiso.id_permiso, id_usuario=admin.id_usuario)
    usuario = crear_usuario(db_session, id_rol=rol.id_rol)
    caja = crear_caja(db_session)

    with pytest.raises(PermisoDenegadoError, match="administrador o cajero"):
        CajaService.abrir_caja(db_session, caja.id_caja, id_usuario=usuario.id_usuario, saldo_apertura=0)


def test_cerrar_caja_usuario_no_admin_falla(db_session):
    admin = crear_usuario_admin(db_session)
    rol = crear_rol(db_session)
    permiso = crear_permiso(db_session, recurso="cajas", accion="editar")
    PermisoService.asignar_permiso(db_session, rol.id_rol, permiso.id_permiso, id_usuario=admin.id_usuario)
    usuario = crear_usuario(db_session, id_rol=rol.id_rol)
    caja = crear_caja(db_session)
    CajaService.abrir_caja(db_session, caja.id_caja, id_usuario=admin.id_usuario, saldo_apertura=0)

    with pytest.raises(PermisoDenegadoError, match="administrador o cajero"):
        CajaService.cerrar_caja(db_session, caja.id_caja, id_usuario_cierre=usuario.id_usuario)


def test_cerrar_caja_sin_turno_abierto(db_session):
    admin = crear_usuario_admin(db_session)
    caja = crear_caja(db_session)
    with pytest.raises(ValueError, match="no tiene un turno abierto"):
        CajaService.cerrar_caja(db_session, caja.id_caja, id_usuario_cierre=admin.id_usuario)


def test_cerrar_caja_sin_usuario_autorizado_falla(db_session):
    admin = crear_usuario_admin(db_session)
    caja = crear_caja(db_session)
    CajaService.abrir_caja(db_session, caja.id_caja, id_usuario=admin.id_usuario, saldo_apertura=0)

    with pytest.raises(PermisoDenegadoError):
        CajaService.cerrar_caja(db_session, caja.id_caja, id_usuario_cierre=None)


def test_cerrar_caja_calcula_saldo_con_movimientos(db_session):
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
        tipo="entrada",
        monto=Decimal("50.00"),
        descripcion="Ingreso",
        id_usuario=admin.id_usuario,
    )
    CajaService.registrar_movimiento_manual(
        db_session,
        caja.id_caja,
        tipo="salida",
        monto=Decimal("20.00"),
        descripcion="Egreso",
        id_usuario=admin.id_usuario,
    )

    cerrada = CajaService.cerrar_caja(db_session, caja.id_caja, id_usuario_cierre=admin.id_usuario)

    assert cerrada.estado_caja == "CERRADA"
    assert cerrada.saldo_cierre == Decimal("130.00")  # 100 + 50 - 20


def test_registrar_movimiento_manual_sin_usuario_autorizado_falla(db_session):
    admin = crear_usuario_admin(db_session)
    caja = crear_caja(db_session)
    CajaService.abrir_caja(db_session, caja.id_caja, id_usuario=admin.id_usuario, saldo_apertura=0)

    with pytest.raises(PermisoDenegadoError):
        CajaService.registrar_movimiento_manual(
            db_session,
            caja.id_caja,
            tipo="entrada",
            monto=10,
            descripcion=None,
            id_usuario=None,
        )


def test_registrar_movimiento_manual_tipo_invalido(db_session):
    admin = crear_usuario_admin(db_session)
    caja = crear_caja(db_session)
    CajaService.abrir_caja(db_session, caja.id_caja, id_usuario=admin.id_usuario, saldo_apertura=0)

    with pytest.raises(ValueError, match="tipo invalido"):
        CajaService.registrar_movimiento_manual(
            db_session,
            caja.id_caja,
            tipo="otro",
            monto=10,
            descripcion=None,
            id_usuario=admin.id_usuario,
        )


def test_registrar_movimiento_manual_monto_invalido(db_session):
    admin = crear_usuario_admin(db_session)
    caja = crear_caja(db_session)
    CajaService.abrir_caja(db_session, caja.id_caja, id_usuario=admin.id_usuario, saldo_apertura=0)

    with pytest.raises(ValueError, match="mayor a cero"):
        CajaService.registrar_movimiento_manual(
            db_session,
            caja.id_caja,
            tipo="entrada",
            monto=0,
            descripcion=None,
            id_usuario=admin.id_usuario,
        )


def test_registrar_movimiento_manual_caja_sin_turno(db_session):
    admin = crear_usuario_admin(db_session)
    caja = crear_caja(db_session)
    with pytest.raises(ValueError, match="no tiene un turno abierto"):
        CajaService.registrar_movimiento_manual(
            db_session,
            caja.id_caja,
            tipo="entrada",
            monto=10,
            descripcion=None,
            id_usuario=admin.id_usuario,
        )


def test_obtener_estado_cajas(db_session):
    admin = crear_usuario_admin(db_session)
    caja = crear_caja(db_session, nombre_caja="Caja 1")
    CajaService.abrir_caja(
        db_session,
        caja.id_caja,
        id_usuario=admin.id_usuario,
        saldo_apertura=Decimal("50.00"),
    )

    estado = CajaService.obtener_estado_cajas(db_session, id_usuario=admin.id_usuario)

    fila = next(e for e in estado if e["id_caja"] == caja.id_caja)
    assert fila["estado"] == "ABIERTA"
    assert fila["saldo_apertura"] == Decimal("50.00")


def test_obtener_estado_cajas_sin_usuario_autorizado_falla(db_session):
    with pytest.raises(PermisoDenegadoError):
        CajaService.obtener_estado_cajas(db_session)
