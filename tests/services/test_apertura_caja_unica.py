"""Un solo turno de caja abierto por estacion (equipo) y uno solo por usuario, tambien cuando dos aperturas llegan
a la vez. El rechazo dice que caja esta abierta, quien la abrio, en que equipo y que hacer."""

import socket
import threading
from datetime import datetime

import pytest
from sqlalchemy.orm import sessionmaker

from app.db.models import Caja
from app.services.permisos import PermisoDenegadoError
from app.services.tesoreria import CajaService
from tests.factories import crear_caja, crear_usuario, crear_usuario_admin


@pytest.fixture
def equipo(monkeypatch):
    """Permite decidir desde que PC se abre. Cada hilo puede ser una PC distinta."""
    local = threading.local()
    global_ = {"nombre": "CAJA-PC-01"}
    monkeypatch.setattr(socket, "gethostname", lambda: getattr(local, "nombre", None) or global_["nombre"])

    def cambiar(nombre, solo_este_hilo=False):
        if solo_este_hilo:
            local.nombre = nombre
        else:
            global_["nombre"] = nombre

    return cambiar


def _abiertas(db_session):
    db_session.expire_all()
    return db_session.query(Caja).filter(Caja.fecha_apertura.isnot(None), Caja.fecha_cierre.is_(None)).count()


def test_la_misma_estacion_no_abre_una_segunda_caja_aunque_sea_otro_usuario(db_session, equipo):
    ana = crear_usuario_admin(db_session, nombre_usuario="ana")
    beto = crear_usuario_admin(db_session, nombre_usuario="beto")
    primera = crear_caja(db_session, nombre_caja="Mostrador")
    segunda = crear_caja(db_session, nombre_caja="Deposito")
    CajaService.abrir_caja(db_session, primera.id_caja, id_usuario=ana.id_usuario, saldo_apertura=0)

    with pytest.raises(ValueError) as error:
        CajaService.abrir_caja(db_session, segunda.id_caja, id_usuario=beto.id_usuario, saldo_apertura=0)

    mensaje = str(error.value)
    assert mensaje.startswith("En este equipo (CAJA-PC-01) ya hay una caja abierta: 'Mostrador'")
    assert "'ana'" in mensaje and "Cierre ese turno" in mensaje
    assert _abiertas(db_session) == 1


def test_el_nombre_del_equipo_no_distingue_mayusculas(db_session, equipo):
    ana = crear_usuario_admin(db_session)
    beto = crear_usuario_admin(db_session)
    primera, segunda = crear_caja(db_session), crear_caja(db_session)
    CajaService.abrir_caja(db_session, primera.id_caja, id_usuario=ana.id_usuario, saldo_apertura=0)
    equipo("caja-pc-01")

    with pytest.raises(ValueError, match="En este equipo"):
        CajaService.abrir_caja(db_session, segunda.id_caja, id_usuario=beto.id_usuario, saldo_apertura=0)


def test_un_usuario_no_abre_una_segunda_caja_desde_otra_estacion(db_session, equipo):
    ana = crear_usuario_admin(db_session, nombre_usuario="ana")
    primera = crear_caja(db_session, nombre_caja="Mostrador")
    segunda = crear_caja(db_session, nombre_caja="Deposito")
    CajaService.abrir_caja(db_session, primera.id_caja, id_usuario=ana.id_usuario, saldo_apertura=0)
    equipo("CAJA-PC-02")

    with pytest.raises(ValueError) as error:
        CajaService.abrir_caja(db_session, segunda.id_caja, id_usuario=ana.id_usuario, saldo_apertura=0)

    mensaje = str(error.value)
    assert mensaje.startswith("El usuario 'ana' ya tiene una caja abierta: 'Mostrador' en el equipo CAJA-PC-01")
    assert "Cierre ese turno" in mensaje
    assert _abiertas(db_session) == 1


def test_un_turno_anterior_sin_equipo_registrado_tambien_cuenta_para_el_usuario(db_session, equipo):
    """Los turnos abiertos antes de la migracion 0103 no tienen equipo: el limite por usuario los ve igual."""
    ana = crear_usuario_admin(db_session)
    crear_caja(db_session, nombre_caja="Vieja", id_usuario=ana.id_usuario, fecha_apertura=datetime(2026, 1, 1))
    nueva = crear_caja(db_session)

    with pytest.raises(ValueError, match="ya tiene una caja abierta: 'Vieja' en un equipo no registrado"):
        CajaService.abrir_caja(db_session, nueva.id_caja, id_usuario=ana.id_usuario, saldo_apertura=0)


def test_abrir_la_caja_que_ya_esta_abierta_dice_quien_la_tiene(db_session, equipo):
    ana = crear_usuario_admin(db_session, nombre_usuario="ana")
    beto = crear_usuario_admin(db_session)
    caja = crear_caja(db_session, nombre_caja="Mostrador")
    CajaService.abrir_caja(db_session, caja.id_caja, id_usuario=ana.id_usuario, saldo_apertura=0)
    equipo("CAJA-PC-02")

    with pytest.raises(ValueError, match="La caja 'Mostrador' ya esta abierta por 'ana' en el equipo CAJA-PC-01"):
        CajaService.abrir_caja(db_session, caja.id_caja, id_usuario=beto.id_usuario, saldo_apertura=0)


def test_despues_de_cerrar_el_turno_se_puede_abrir_otra_caja(db_session, equipo):
    ana = crear_usuario_admin(db_session)
    primera, segunda = crear_caja(db_session), crear_caja(db_session)
    CajaService.abrir_caja(db_session, primera.id_caja, id_usuario=ana.id_usuario, saldo_apertura=0)
    CajaService.cerrar_caja(db_session, primera.id_caja, id_usuario_cierre=ana.id_usuario)

    CajaService.abrir_caja(db_session, segunda.id_caja, id_usuario=ana.id_usuario, saldo_apertura=0)

    assert _abiertas(db_session) == 1


def test_estaciones_y_usuarios_distintos_trabajan_a_la_vez(db_session, equipo):
    ana, beto = crear_usuario_admin(db_session), crear_usuario_admin(db_session)
    primera, segunda = crear_caja(db_session), crear_caja(db_session)
    CajaService.abrir_caja(db_session, primera.id_caja, id_usuario=ana.id_usuario, saldo_apertura=0)
    equipo("CAJA-PC-02")

    CajaService.abrir_caja(db_session, segunda.id_caja, id_usuario=beto.id_usuario, saldo_apertura=0)

    assert _abiertas(db_session) == 2


def test_el_motivo_se_puede_consultar_antes_de_elegir_caja(db_session, equipo):
    ana, beto = crear_usuario_admin(db_session), crear_usuario_admin(db_session)
    caja = crear_caja(db_session)
    assert CajaService.motivo_que_impide_abrir(db_session, ana.id_usuario) is None
    CajaService.abrir_caja(db_session, caja.id_caja, id_usuario=ana.id_usuario, saldo_apertura=0)

    assert "En este equipo" in CajaService.motivo_que_impide_abrir(db_session, beto.id_usuario)
    equipo("CAJA-PC-02")
    assert "ya tiene una caja abierta" in CajaService.motivo_que_impide_abrir(db_session, ana.id_usuario)
    assert CajaService.motivo_que_impide_abrir(db_session, beto.id_usuario) is None


def test_el_motivo_exige_permiso_de_caja(db_session):
    sin_rol = crear_usuario(db_session)
    with pytest.raises(PermisoDenegadoError):
        CajaService.motivo_que_impide_abrir(db_session, sin_rol.id_usuario)


@pytest.mark.parametrize("caso", ["misma_estacion", "mismo_usuario"])
def test_dos_aperturas_a_la_vez_solo_dejan_un_turno(db_session, test_engine, equipo, caso):
    ana, beto = crear_usuario_admin(db_session), crear_usuario_admin(db_session)
    cajas = [crear_caja(db_session).id_caja, crear_caja(db_session).id_caja]
    if caso == "misma_estacion":
        pedidos = [(cajas[0], ana.id_usuario, "PC-UNICA"), (cajas[1], beto.id_usuario, "PC-UNICA")]
    else:
        pedidos = [(cajas[0], ana.id_usuario, "PC-A"), (cajas[1], ana.id_usuario, "PC-B")]
    db_session.commit()
    fabrica = sessionmaker(bind=test_engine, autoflush=False, autocommit=False)

    for _ in range(5):
        barrera = threading.Barrier(2)
        resultados: list = [None, None]

        def abrir(i, barrera=barrera, resultados=resultados):
            id_caja, id_usuario, pc = pedidos[i]
            equipo(pc, solo_este_hilo=True)
            sesion = fabrica()
            try:
                barrera.wait(timeout=20)
                CajaService.abrir_caja(sesion, id_caja, id_usuario=id_usuario, saldo_apertura=0)
                resultados[i] = "ok"
            except Exception as e:
                resultados[i] = e
            finally:
                sesion.close()

        hilos = [threading.Thread(target=abrir, args=(i,)) for i in range(2)]
        [h.start() for h in hilos]
        [h.join(timeout=60) for h in hilos]

        assert resultados.count("ok") == 1, resultados
        assert isinstance(next(r for r in resultados if r != "ok"), ValueError)
        assert _abiertas(db_session) == 1
        db_session.query(Caja).update({"fecha_apertura": None, "fecha_cierre": None, "estado_caja": "CERRADA"})
        db_session.commit()


def test_un_rechazo_libera_el_bloqueo_de_inmediato(db_session, test_engine, equipo):
    """El dialogo muestra el aviso sin cerrar la sesion: si el rechazo dejara el bloqueo tomado, las demas
    estaciones no podrian abrir caja mientras el aviso sigue en pantalla."""
    ana, beto = crear_usuario_admin(db_session), crear_usuario_admin(db_session)
    primera, segunda = crear_caja(db_session).id_caja, crear_caja(db_session).id_caja
    id_ana, id_beto = ana.id_usuario, beto.id_usuario
    CajaService.abrir_caja(db_session, primera, id_usuario=id_ana, saldo_apertura=0)
    with pytest.raises(ValueError):
        CajaService.abrir_caja(db_session, segunda, id_usuario=id_beto, saldo_apertura=0)

    equipo("CAJA-PC-02")
    otra = sessionmaker(bind=test_engine)()
    try:
        otra.connection().exec_driver_sql("SELECT 1")
        inicio = datetime.now()
        CajaService.abrir_caja(otra, segunda, id_usuario=id_beto, saldo_apertura=0)
        assert (datetime.now() - inicio).total_seconds() < 10
    finally:
        otra.close()
