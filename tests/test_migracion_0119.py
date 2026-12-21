"""Migracion 0119: el rol VENDEDOR puede consultar lo que la app movil necesita (clientes, ventas y tasas)."""

import re

from app.db.migrar import MIGRATIONS_DIR
from app.db.models import Permiso, RolPermiso
from app.services.permisos import require_permiso
from tests.factories import asignar_permiso, crear_permiso, crear_rol, crear_usuario

ARCHIVO_0119 = MIGRATIONS_DIR / "0119_permisos_vendedor_app_movil.sql"


def _aplicar(session) -> None:
    conexion = session.connection()
    for lote in re.split(r"(?im)^\s*GO\s*$", ARCHIVO_0119.read_text(encoding="utf-8")):
        if lote.strip():
            conexion.exec_driver_sql(lote)
    session.commit()


def test_concede_al_vendedor_las_consultas_de_la_app_sin_repetir_las_que_ya_tenia(db_session):
    rol = crear_rol(db_session, nombre="VENDEDOR")
    catalogo = {
        recurso: crear_permiso(db_session, recurso=recurso, accion="ver") for recurso in ("clientes", "ventas", "tasas")
    }
    crear_permiso(db_session, recurso="ventas", accion="crear")
    asignar_permiso(db_session, rol, catalogo["clientes"])  # un administrador ya se lo habia dado
    usuario = crear_usuario(db_session, id_rol=rol.id_rol)

    _aplicar(db_session)
    _aplicar(db_session)

    for recurso in catalogo:
        require_permiso(db_session, usuario.id_usuario, recurso, "ver")
    concedidos = (
        db_session.query(Permiso.recurso, Permiso.accion)
        .join(RolPermiso, RolPermiso.id_permiso == Permiso.id_permiso)
        .filter(RolPermiso.id_rol == rol.id_rol)
    )
    assert sorted(tuple(fila) for fila in concedidos) == [("clientes", "ver"), ("tasas", "ver"), ("ventas", "ver")]
