"""Cajas, categorias y cuentas bancarias no admiten duplicados (migrations/0108): ni una tras otra ni creadas a la
vez desde dos estaciones. El perdedor recibe un mensaje claro, no el error crudo de SQL Server."""

import threading

import pyodbc
import pytest
from sqlalchemy import text
from sqlalchemy.orm import sessionmaker

from app.db.migrar import MIGRATIONS_DIR, _ejecutar_batches
from app.db.models import Caja, Categoria, CuentaBancaria
from app.services.categorias import CategoriaService
from app.services.cuentas_bancarias import CuentaBancariaService
from app.services.tesoreria import BancoService, CajaService
from tests.factories import crear_banco, crear_usuario_admin

MIGRACION = next(MIGRATIONS_DIR.glob("0108_*.sql"))


def _datos_cuenta(id_banco, id_usuario, numero):
    return {
        "id_banco": id_banco,
        "numero_cuenta": numero,
        "tipo_cuenta_banco": "CORRIENTE",
        "nombre_titular": "Distribuidora DJ",
        "identificacion_titular": "J-123456789",
        "creado_por": id_usuario,
    }


def _contar(db_session, modelo, columna, valor):
    db_session.expire_all()
    return db_session.query(modelo).filter(columna == valor).count()


def test_no_se_crean_dos_cajas_con_el_mismo_nombre(db_session):
    admin = crear_usuario_admin(db_session)
    CajaService.crear_caja(db_session, "Mostrador", id_usuario=admin.id_usuario)

    with pytest.raises(ValueError, match="Ya existe una caja llamada 'MOSTRADOR'"):
        CajaService.crear_caja(db_session, "  MOSTRADOR ", id_usuario=admin.id_usuario)

    assert _contar(db_session, Caja, Caja.nombre_caja, "Mostrador") == 1


def test_no_se_crean_dos_categorias_con_el_mismo_nombre(db_session):
    admin = crear_usuario_admin(db_session)
    CategoriaService.crear(db_session, nombre="Lácteos", creado_por=admin.id_usuario)

    with pytest.raises(ValueError, match="Ya existe una categoría llamada"):
        CategoriaService.crear(db_session, nombre="  lácteos ", creado_por=admin.id_usuario)

    assert _contar(db_session, Categoria, Categoria.nombre, "Lácteos") == 1


def test_no_se_renombra_una_categoria_con_el_nombre_de_otra(db_session):
    admin = crear_usuario_admin(db_session)
    CategoriaService.crear(db_session, nombre="Bebidas", creado_por=admin.id_usuario)
    otra = CategoriaService.crear(db_session, nombre="Snacks", creado_por=admin.id_usuario)

    with pytest.raises(ValueError, match="Ya existe una categoría llamada"):
        CategoriaService.actualizar(db_session, otra.id_categoria, id_usuario=admin.id_usuario, nombre="Bebidas")

    assert _contar(db_session, Categoria, Categoria.nombre, "Bebidas") == 1
    assert db_session.get(Categoria, otra.id_categoria).nombre == "Snacks"


def test_la_sesion_sigue_usable_despues_de_un_duplicado(db_session):
    admin = crear_usuario_admin(db_session)
    id_admin = admin.id_usuario
    CategoriaService.crear(db_session, nombre="Granos", creado_por=id_admin)
    with pytest.raises(ValueError):
        CategoriaService.crear(db_session, nombre="Granos", creado_por=id_admin)

    assert CategoriaService.crear(db_session, nombre="Aceites", creado_por=id_admin).id_categoria


def test_el_alta_de_cuenta_por_tesoreria_tampoco_repite_el_numero(db_session):
    """BancoService.crear_cuenta no consulta antes: lo detiene la base."""
    admin = crear_usuario_admin(db_session)
    banco = crear_banco(db_session)
    datos = _datos_cuenta(banco.id_banco, admin.id_usuario, "0134-0001")
    BancoService.crear_cuenta(db_session, **datos)

    with pytest.raises(ValueError, match="Ya existe una cuenta bancaria"):
        BancoService.crear_cuenta(db_session, **datos)

    assert _contar(db_session, CuentaBancaria, CuentaBancaria.numero_cuenta, "0134-0001") == 1


def _a_la_vez(test_engine, operacion):
    """Dos "estaciones" (sesion propia cada una) que ya pasaron cualquier consulta previa y confirman a la vez."""
    fabrica = sessionmaker(bind=test_engine, autoflush=False, autocommit=False)
    barrera = threading.Barrier(2)
    resultados: list = [None, None]

    def correr(i):
        sesion = fabrica()
        commit_real = sesion.commit

        def commit_a_la_vez():
            sesion.commit = commit_real
            barrera.wait(timeout=20)
            commit_real()

        sesion.commit = commit_a_la_vez
        try:
            operacion(sesion)
            resultados[i] = "ok"
        except Exception as e:
            resultados[i] = e
        finally:
            sesion.close()

    hilos = [threading.Thread(target=correr, args=(i,)) for i in range(2)]
    [h.start() for h in hilos]
    [h.join(timeout=60) for h in hilos]
    return resultados


@pytest.mark.parametrize("catalogo", ["caja", "categoria", "cuenta"])
def test_dos_estaciones_creando_lo_mismo_a_la_vez_dejan_uno_solo(db_session, test_engine, catalogo):
    admin = crear_usuario_admin(db_session)
    id_admin, id_banco = admin.id_usuario, crear_banco(db_session).id_banco
    db_session.commit()
    operacion, modelo, columna, valor = {
        "caja": (lambda s: CajaService.crear_caja(s, "Doble", id_usuario=id_admin), Caja, Caja.nombre_caja, "Doble"),
        "categoria": (
            lambda s: CategoriaService.crear(s, nombre="Doble", creado_por=id_admin),
            Categoria,
            Categoria.nombre,
            "Doble",
        ),
        "cuenta": (
            lambda s: CuentaBancariaService.crear(s, **_datos_cuenta(id_banco, id_admin, "0102-DOBLE")),
            CuentaBancaria,
            CuentaBancaria.numero_cuenta,
            "0102-DOBLE",
        ),
    }[catalogo]

    resultados = _a_la_vez(test_engine, operacion)

    assert resultados.count("ok") == 1, resultados
    (perdedor,) = [r for r in resultados if r != "ok"]
    assert isinstance(perdedor, ValueError), repr(perdedor)
    assert "Ya existe" in str(perdedor)
    assert _contar(db_session, modelo, columna, valor) == 1


def test_la_migracion_se_detiene_y_nombra_los_duplicados_que_ya_existan(db_session, test_engine):
    """Una base con duplicados heredados no puede quedar a medias: la migracion dice cuales corregir y no crea nada."""
    indices = {
        "UQ_cajas_nombre_caja": "cajas",
        "UQ_categorias_nombre": "categorias",
        "UQ_cuentas_bancarias_numero_cuenta": "cuentas_bancarias",
    }
    sql = MIGRACION.read_text(encoding="utf-8")

    def indices_presentes(conexion):
        return {
            n for n in indices if conexion.execute(text("SELECT 1 FROM sys.indexes WHERE name = :n"), {"n": n}).scalar()
        }

    try:
        with test_engine.begin() as conexion:
            for indice, tabla in indices.items():
                conexion.execute(text(f"DROP INDEX {indice} ON dbo.{tabla}"))
        db_session.add_all([Categoria(nombre="Repetida"), Categoria(nombre="repetida")])
        db_session.commit()

        with test_engine.connect() as conexion:
            with pytest.raises(pyodbc.Error, match="(?i)duplicados.*categoria 'repetida'"):
                _ejecutar_batches(conexion, sql)
            conexion.rollback()
            assert indices_presentes(conexion) == set()
    finally:
        db_session.rollback()
        db_session.query(Categoria).filter(Categoria.nombre == "Repetida").delete()
        db_session.commit()
        with test_engine.connect() as conexion:
            _ejecutar_batches(conexion, sql)
            conexion.commit()

    with test_engine.connect() as conexion:
        assert indices_presentes(conexion) == set(indices)
        _ejecutar_batches(conexion, sql)  # aplicarla otra vez no falla
        conexion.commit()
