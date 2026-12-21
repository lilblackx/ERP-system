"""Una computadora con la app sin actualizar no puede entrar ni escribir (migrations/0111), y toda version desde esta
lo dice con un mensaje claro: al abrir, al iniciar sesion y al guardar.

La version anterior se reconoce porque se conecta como "NexoERP" a secas; la actual como "NexoERP/<NIVEL_BASE>".
"""

import shutil
import socket
import urllib.parse
from contextlib import contextmanager
from datetime import datetime
from decimal import Decimal

import pyodbc
import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import sessionmaker

from app import config, instalacion
from app.db import migrar, models
from app.db.migrar import MIGRATIONS_DIR, VersionAnteriorError, verificar_migraciones_al_dia
from app.db.session import SesionResiliente
from app.services.auth import authenticate, hash_password
from app.services.db_utils import (
    MENSAJE_ACTUALIZAR,
    es_version_anterior,
    mensaje_de_error_bd,
    mensaje_de_texto_bd,
    traducir_error_trigger,
)
from app.services.pagos import PagoService
from app.services.ventas import VentaService
from app.version import NIVEL_BASE
from tests.conftest import TEST_DB_NAME, _odbc_connect_str
from tests.factories import crear_caja_abierta, crear_usuario_admin
from tests.services.test_historial_vs_estado_cuenta import _credito, _escenario
from tests.test_blindaje_base import usuario_limitado  # noqa: F401  (fixture: el usuario SQL de la app)

CLAVE = "Clave-de-prueba-1"


def _cadena(programa: str) -> str:
    return _odbc_connect_str(TEST_DB_NAME).replace("APP=NexoERP-Tests;", f"APP={programa};")


@contextmanager
def _como(programa: str):
    """Una sesion como la abre la app, identificandose ante SQL Server como `programa`."""
    motor = create_engine("mssql+pyodbc:///?odbc_connect=" + urllib.parse.quote_plus(_cadena(programa)))
    sesion = sessionmaker(bind=motor, class_=SesionResiliente, autoflush=False, autocommit=False)()
    try:
        yield sesion
    finally:
        sesion.close()
        motor.dispose()


def _tocar_stock(programa: str, id_producto: int) -> None:
    conexion = pyodbc.connect(_cadena(programa), autocommit=True)
    try:
        conexion.cursor().execute(
            "UPDATE dbo.inventario SET cantidad_unidad = cantidad_unidad + 1 WHERE id_producto = ?", id_producto
        )
    finally:
        conexion.close()


@contextmanager
def _nivel_exigido(db, nivel: int):
    def poner(valor):
        db.execute(text("UPDATE dbo.version_minima_app SET nivel = :n WHERE id = 1"), {"n": valor})
        db.commit()

    original = db.execute(text("SELECT nivel FROM dbo.version_minima_app WHERE id = 1")).scalar()
    db.commit()
    poner(nivel)
    try:
        yield
    finally:
        db.rollback()
        poner(original)  # la base de pruebas es compartida: se deja como estaba


FOTO = (
    "SELECT (SELECT COUNT(*) FROM dbo.factura_venta), (SELECT COUNT(*) FROM dbo.pagos_cobros), "
    "(SELECT COUNT(*) FROM dbo.auditoria), (SELECT COALESCE(SUM(saldo_pendiente), 0) FROM dbo.cuentas_por_cobrar), "
    "(SELECT COALESCE(SUM(cantidad_unidad), 0) FROM dbo.inventario), "
    "(SELECT COALESCE(MAX(ultimo_numero), 0) FROM dbo.correlativos)"
)


# --- la version anterior, frenada en la base ---------------------------------------------------


def test_la_version_anterior_no_puede_iniciar_sesion(db_session):
    admin = crear_usuario_admin(db_session, clave=hash_password(CLAVE))
    nombre = admin.nombre_usuario
    antes = db_session.execute(text(FOTO)).one()
    db_session.commit()

    with _como("NexoERP") as vieja, pytest.raises(DBAPIError) as error:
        authenticate(vieja, nombre, CLAVE)

    assert es_version_anterior(error.value)
    db_session.expire_all()
    assert db_session.execute(text(FOTO)).one() == antes
    # La misma clave entra con la version actual.
    with _como(f"NexoERP/{NIVEL_BASE}") as actual:
        assert authenticate(actual, nombre, CLAVE) is not None


def test_una_sesion_vieja_ya_abierta_no_puede_facturar_cobrar_ni_anular(db_session):
    """La estacion que quedo abierta durante la actualizacion: no escribe nada, ni a medias, ni gasta numeracion."""
    admin, vendedor, producto, cliente = _escenario(db_session)
    caja = crear_caja_abierta(db_session)
    factura = _credito(db_session, admin, vendedor, producto, cliente, 5)
    id_admin, id_cliente, id_caja, id_factura = admin.id_usuario, cliente.id_cliente, caja.id_caja, factura.id_factura
    id_vendedor, id_producto = vendedor.id_vendedor, producto.id_producto
    antes = db_session.execute(text(FOTO)).one()
    db_session.commit()

    operaciones = {
        "facturar": lambda s: VentaService.emitir_factura(
            s,
            id_cliente=id_cliente,
            id_usuario=id_admin,
            id_vendedor=id_vendedor,
            condicion_pago="credito",
            items=[{"id_producto": id_producto, "cantidad": 1, "precio_unitario": "20.00"}],
        ),
        "cobrar": lambda s: PagoService.aplicar_abono_general_cliente(
            s, id_cliente, Decimal("10"), Decimal("40"), "efectivo", id_caja=id_caja, id_usuario=id_admin
        ),
        "anular": lambda s: VentaService.anular_factura(s, id_factura, id_admin, "prueba"),
    }
    for nombre, operar in operaciones.items():
        with _como("NexoERP") as vieja:
            with pytest.raises(Exception) as error:
                operar(vieja)
            vieja.rollback()
        causa = error.value if es_version_anterior(error.value) else error.value.__cause__
        assert causa is not None and es_version_anterior(causa) or MENSAJE_ACTUALIZAR in str(error.value), nombre
        db_session.expire_all()
        assert db_session.execute(text(FOTO)).one() == antes, nombre
        db_session.commit()


@pytest.mark.parametrize("programa", ["NexoERP", "NexoERP/1", "NexoERP/2", "NexoERP/basura"])
def test_se_rechaza_a_las_versiones_por_debajo_del_nivel(db_session, programa):
    _, _, producto, _ = _escenario(db_session)

    with pytest.raises(pyodbc.Error, match="NEXO_VERSION_ANTERIOR"):
        _tocar_stock(programa, producto.id_producto)


@pytest.mark.parametrize(
    "programa",
    [f"NexoERP/{NIVEL_BASE}", f"NexoERP/{NIVEL_BASE + 5}", "Microsoft SQL Server Management Studio", "SQLAgent"],
)
def test_la_version_actual_las_futuras_y_los_demas_programas_pasan(db_session, programa):
    """SSMS y el Agent no se frenan (lo hecho desde fuera de la app ya queda marcado por la auditoria, 0092)."""
    _, _, producto, _ = _escenario(db_session)

    _tocar_stock(programa, producto.id_producto)


def test_una_version_futura_puede_dejar_atras_a_esta(db_session):
    _, _, producto, _ = _escenario(db_session)

    with _nivel_exigido(db_session, NIVEL_BASE + 1):
        with pytest.raises(pyodbc.Error, match="NEXO_VERSION_ANTERIOR"):
            _tocar_stock(f"NexoERP/{NIVEL_BASE}", producto.id_producto)
        _tocar_stock(f"NexoERP/{NIVEL_BASE + 1}", producto.id_producto)


def test_la_app_declara_su_nivel_y_la_base_exige_el_mismo(db_session):
    """Subir NIVEL_BASE sin la migracion que actualice la base (o al reves) dejaria el freno sin efecto, o a toda la
    red sin poder trabajar."""
    assert urllib.parse.quote_plus(f"APP=NexoERP/{NIVEL_BASE};") in config.get_database_url()
    assert db_session.execute(text("SELECT nivel FROM dbo.version_minima_app WHERE id = 1")).scalar() == NIVEL_BASE


def test_el_usuario_de_la_app_no_puede_bajar_el_nivel(usuario_limitado):  # noqa: F811
    cursor = usuario_limitado.cursor()
    cursor.execute("SELECT nivel FROM dbo.version_minima_app")  # leerlo si, para avisar al abrir
    for sql in ("UPDATE dbo.version_minima_app SET nivel = 1", "DELETE FROM dbo.version_minima_app"):
        with pytest.raises(pyodbc.Error, match="permission was denied|permiso"):
            cursor.execute(sql)


def test_todo_lo_que_mueve_dinero_o_stock_esta_protegido(db_session):
    """Toda tabla con bitacora de cambios (0092 en adelante: dinero y stock) tiene el freno. Una tabla nueva de dinero
    necesita su trigger de version."""
    protegidas = _tablas_con_trigger(db_session, "trg[_]version[_]%")
    con_bitacora = _tablas_con_trigger(db_session, "trg[_]cambios[_]%")

    assert con_bitacora <= protegidas, con_bitacora - protegidas
    assert {"auditoria", "factura_venta", "pagos_cobros", "inventario", "conciliaciones_partida"} <= protegidas
    # Un trigger en estas romperia la facturacion y la cola de correos: se actualizan con OUTPUT sin INTO.
    assert not protegidas & {"correlativos", "cola_correos"}


def test_los_modelos_de_las_tablas_protegidas_no_usan_output(db_session):
    """Con un trigger en la tabla, un modelo que inserte con OUTPUT falla en producción."""
    modelos = {m.local_table.name: m.local_table for m in models.Base.registry.mappers}
    # Sin excepciones: un trigger previo de otra operacion (p. ej. solo UPDATE) no prueba que el INSERT funcione.
    con_output = {
        tabla
        for tabla in _tablas_con_trigger(db_session, "trg[_]version[_]%")
        if tabla in modelos and modelos[tabla].implicit_returning
    }

    assert not con_output


def _tablas_con_trigger(db, patron: str) -> set[str]:
    return {
        fila[0]
        for fila in db.execute(
            text("SELECT OBJECT_NAME(parent_id) FROM sys.triggers WHERE name LIKE :p"), {"p": patron}
        )
    }


# --- el mensaje claro --------------------------------------------------------------------------


def _error_de_la_base() -> Exception:
    return DBAPIError(
        "INSERT",
        None,
        pyodbc.ProgrammingError("42000", "[Microsoft][ODBC Driver 18 for SQL Server] NEXO_VERSION_ANTERIOR: ..."),
    )


def test_el_mensaje_dice_que_hacer_y_que_no_es_la_red():
    for dato in ("versión anterior", "instale en esta computadora la misma versión", "No es un problema de red"):
        assert dato in MENSAJE_ACTUALIZAR


def test_cualquier_via_de_error_llega_al_mismo_mensaje():
    error = _error_de_la_base()

    assert mensaje_de_error_bd(error) == MENSAJE_ACTUALIZAR
    assert traducir_error_trigger(error) == MENSAJE_ACTUALIZAR
    assert mensaje_de_texto_bd(f"No se pudo guardar: {error}") == MENSAJE_ACTUALIZAR


@pytest.fixture()
def carpeta_de_migraciones(tmp_path):
    def copiar(sin=()):
        destino = tmp_path / "migraciones"
        shutil.rmtree(destino, ignore_errors=True)
        destino.mkdir()
        for archivo in MIGRATIONS_DIR.glob("*.sql"):
            if archivo.name not in sin:
                shutil.copy(archivo, destino / archivo.name)
        return destino

    return copiar


def _ultima() -> str:
    return max(p.name for p in MIGRATIONS_DIR.glob("*.sql"))


def test_al_abrir_con_la_base_al_dia_no_hay_aviso(test_engine, carpeta_de_migraciones):
    verificar_migraciones_al_dia(test_engine, carpeta_de_migraciones())


def test_al_abrir_con_una_base_mas_nueva_pide_actualizar_esta_computadora(test_engine, carpeta_de_migraciones):
    with pytest.raises(VersionAnteriorError) as error:
        verificar_migraciones_al_dia(test_engine, carpeta_de_migraciones(sin={_ultima()}))

    assert str(error.value) == MENSAJE_ACTUALIZAR


def test_al_abrir_tambien_se_mira_el_nivel_que_exige_la_base(db_session, test_engine, carpeta_de_migraciones):
    with _nivel_exigido(db_session, NIVEL_BASE + 1), pytest.raises(VersionAnteriorError):
        verificar_migraciones_al_dia(test_engine, carpeta_de_migraciones())


def test_una_migracion_vieja_que_ya_no_esta_en_la_carpeta_no_es_una_version_nueva(
    db_session, test_engine, carpeta_de_migraciones
):
    """La 0051 se borro del proyecto: una base que la tenga registrada no puede dejar a todos sin abrir."""
    nombre = "0051_corregir_trigger_pagos_cobros_bolivares.sql"
    db_session.execute(text("INSERT INTO dbo.schema_migrations ([version]) VALUES (:v)"), {"v": nombre})
    db_session.commit()
    try:
        verificar_migraciones_al_dia(test_engine, carpeta_de_migraciones())
    finally:
        db_session.execute(text("DELETE FROM dbo.schema_migrations WHERE [version] = :v"), {"v": nombre})
        db_session.commit()


@pytest.mark.parametrize(
    ("modo", "esperado"), [("ESTACION", "Actualice primero el servidor"), ("SERVIDOR", "python -m app.db.migrar")]
)
def test_con_la_computadora_mas_nueva_que_el_servidor_dice_a_quien_le_falta(
    test_engine, carpeta_de_migraciones, monkeypatch, modo, esperado
):
    carpeta = carpeta_de_migraciones()
    (carpeta / "9999_de_una_version_futura.sql").write_text("SELECT 1", encoding="utf-8")
    monkeypatch.setattr(migrar.config, "MODO_INSTALACION", modo)

    with pytest.raises(RuntimeError, match=esperado):
        verificar_migraciones_al_dia(test_engine, carpeta)


def test_el_aviso_al_arrancar_no_lleva_rutas_ni_detalles_tecnicos(qtbot, monkeypatch):
    import app.main as principal

    avisos = []
    monkeypatch.setattr(principal.QMessageBox, "critical", lambda *a: avisos.append(a[1:]))

    principal._error_de_arranque(VersionAnteriorError(MENSAJE_ACTUALIZAR))

    assert avisos == [("Actualice esta computadora", MENSAJE_ACTUALIZAR)]


def test_al_iniciar_sesion_no_culpa_a_la_red(qtbot, monkeypatch):
    import app.ui.login_window as login

    def rechazar(*_a, **_k):
        raise _error_de_la_base()

    avisos = []
    monkeypatch.setattr(login, "authenticate", rechazar)
    monkeypatch.setattr(login.MessageBox, "critical", lambda *a: avisos.append(a[1:]))
    ventana = login.LoginWindow()
    qtbot.addWidget(ventana)
    ventana.usuario_input.setText("ana")
    ventana.clave_input.setText("x")

    ventana.intentar_login()

    assert avisos == [("Actualice esta computadora", MENSAJE_ACTUALIZAR)]


# --- el instalador, al actualizar el servidor ---------------------------------------------------


def test_al_subir_el_nivel_el_instalador_avisa_que_veran_las_otras_computadoras(db_session, test_engine):
    for numero, nombre in enumerate(("CAJA-2", "CAJA-1", socket.gethostname()[:60])):
        db_session.execute(
            text(
                "INSERT INTO dbo.licencia_estaciones (hw_id, nombre, primera_vez, ultima_vez) VALUES (:h, :n, :f, :f)"
            ),
            {"h": f"{numero:064d}", "n": nombre, "f": datetime.now()},
        )
    db_session.commit()
    try:
        (aviso,) = instalacion._aviso_de_estaciones_bloqueadas(test_engine, nivel_antes=1)
        assert instalacion._aviso_de_estaciones_bloqueadas(test_engine, nivel_antes=NIVEL_BASE) == []
        (desde_la_1_2_0,) = instalacion._aviso_de_estaciones_bloqueadas(test_engine, nivel_antes=2)
        assert "aunque ya digan 1.2.0" in desde_la_1_2_0
        assert "No se pudo conectar" not in desde_la_1_2_0  # esas ya saben decir que estan atrasadas
    finally:
        db_session.execute(text("DELETE FROM dbo.licencia_estaciones"))
        db_session.commit()

    assert aviso.startswith("AVISO:")  # el asistente solo abre una ventana si el mensaje trae un aviso
    for dato in ("No se pudo conectar con el servidor", "NO es la red", "CAJA-1, CAJA-2."):
        assert dato in aviso
    assert socket.gethostname() not in aviso
