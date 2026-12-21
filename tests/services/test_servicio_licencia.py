"""Tests del ciclo del servicio de Windows (app/servicio_licencia.py). El servicio en si
(pywin32 / SCM) no se prueba aqui: solo la logica de un ciclo, que es lo que importa y no
requiere privilegios de administrador."""

import logging

import pyodbc
import pytest
from sqlalchemy.exc import InterfaceError, OperationalError, ProgrammingError

from app import config, servicio_licencia
from app.services.licencia import (
    ESTADO_ACTIVA,
    EstadoLicencia,
    LicenciaRedError,
    LicenciaService,
)


@pytest.fixture()
def como_servidor(monkeypatch):
    monkeypatch.setattr(config, "LICENCIA_URL", "https://licencias.test")
    monkeypatch.setattr(config, "LICENCIA_PUBLIC_KEY_B64", "x")
    monkeypatch.setattr(config, "MODO_INSTALACION", "SERVIDOR")


def test_ciclo_valida_y_devuelve_el_estado(como_servidor, monkeypatch):
    activa = EstadoLicencia(ESTADO_ACTIVA, "ok")
    monkeypatch.setattr(LicenciaService, "validar_en_linea", staticmethod(lambda: activa))
    assert servicio_licencia.ciclo() is activa


def test_ciclo_no_hace_nada_si_el_licenciamiento_esta_apagado(monkeypatch):
    monkeypatch.setattr(config, "LICENCIA_URL", "")
    llamado = []
    monkeypatch.setattr(LicenciaService, "validar_en_linea", staticmethod(lambda: llamado.append(1)))
    assert servicio_licencia.ciclo() is None
    assert llamado == []


def test_ciclo_no_hace_nada_en_una_estacion(como_servidor, monkeypatch):
    monkeypatch.setattr(config, "MODO_INSTALACION", "ESTACION")
    llamado = []
    monkeypatch.setattr(LicenciaService, "validar_en_linea", staticmethod(lambda: llamado.append(1)))
    assert servicio_licencia.ciclo() is None
    assert llamado == []


def test_ciclo_sin_internet_no_lanza_y_devuelve_el_estado_guardado(como_servidor, monkeypatch):
    guardado = EstadoLicencia(ESTADO_ACTIVA, "token guardado")

    def sin_red():
        raise LicenciaRedError("sin internet")

    monkeypatch.setattr(LicenciaService, "validar_en_linea", staticmethod(sin_red))
    monkeypatch.setattr(LicenciaService, "estado_actual", staticmethod(lambda ahora=None: guardado))
    assert servicio_licencia.ciclo() is guardado


def test_ciclo_ante_un_error_inesperado_no_tumba_el_servicio(como_servidor, monkeypatch):
    def roto():
        raise RuntimeError("SQL Server caido")

    monkeypatch.setattr(LicenciaService, "validar_en_linea", staticmethod(roto))
    assert servicio_licencia.ciclo() is None


def test_intervalo_minimo_de_un_minuto():
    assert servicio_licencia.INTERVALO_SEG >= 60


# -- Pedidos vencidos (app/services/pedidos.py) ----------------------------------------------------------------


class _SesionFalsa:
    cerrada = False

    def close(self):
        self.cerrada = True


@pytest.fixture()
def sesion_falsa(monkeypatch):
    from app.db import session as modulo_session

    sesion = _SesionFalsa()
    monkeypatch.setattr(modulo_session, "SessionLocal", lambda: sesion)
    return sesion


def test_ciclo_pedidos_marca_los_vencidos_y_cierra_la_sesion(como_servidor, sesion_falsa, monkeypatch):
    from app.services.pedidos import PedidoService

    recibidas = []
    monkeypatch.setattr(PedidoService, "vencer_pendientes", staticmethod(lambda s: recibidas.append(s) or 3))

    assert servicio_licencia.ciclo_pedidos() == 3
    assert recibidas == [sesion_falsa]
    assert sesion_falsa.cerrada


def test_ciclo_pedidos_no_hace_nada_en_una_estacion(como_servidor, sesion_falsa, monkeypatch):
    from app.services.pedidos import PedidoService

    monkeypatch.setattr(config, "MODO_INSTALACION", "ESTACION")
    llamado = []
    monkeypatch.setattr(PedidoService, "vencer_pendientes", staticmethod(lambda s: llamado.append(1)))

    assert servicio_licencia.ciclo_pedidos() is None
    assert llamado == []


def test_ciclo_pedidos_ante_un_error_no_tumba_el_servicio_y_cierra_la_sesion(como_servidor, sesion_falsa, monkeypatch):
    from app.services.pedidos import PedidoService

    def roto(sesion):
        raise RuntimeError("SQL Server caido")

    monkeypatch.setattr(PedidoService, "vencer_pendientes", staticmethod(roto))

    assert servicio_licencia.ciclo_pedidos() is None
    assert sesion_falsa.cerrada


def test_intervalo_de_pedidos_minimo_de_un_minuto():
    assert servicio_licencia.INTERVALO_PEDIDOS_SEG >= 60


# --- la base todavia no responde (el servidor recien encendido, SQL Server reiniciandose) ---


def _error(clase_sqlalchemy, clase_pyodbc, estado, texto):
    return clase_sqlalchemy("SELECT 1", None, clase_pyodbc(estado, f"[{estado}] [Microsoft][ODBC Driver 18] {texto}"))


def _base_recuperandose():
    texto = "Login failed for user 'dj_app'. (18456); Cannot open database \"distribuidora_dj\" requested. (4060)"
    return _error(InterfaceError, pyodbc.InterfaceError, "28000", texto)


def _conexion_rechazada():
    return _error(OperationalError, pyodbc.OperationalError, "08001", "TCP Provider: rechazada (10061)")


@pytest.fixture()
def reloj(monkeypatch):
    ahora = [1000.0]
    monkeypatch.setattr(servicio_licencia.time, "monotonic", lambda: ahora[0])
    monkeypatch.setattr(servicio_licencia, "_base_caida_desde", None)
    monkeypatch.setattr(servicio_licencia, "_proximo_detalle_base", 0.0)
    monkeypatch.setattr(servicio_licencia, "_licencia_aplazada", False)
    return ahora


def _validar_que_falla(monkeypatch, exc):
    def falla():
        raise exc

    monkeypatch.setattr(LicenciaService, "validar_en_linea", staticmethod(falla))


@pytest.mark.parametrize("error", [_base_recuperandose, _conexion_rechazada])
def test_base_sin_responder_se_anota_en_una_linea(como_servidor, reloj, monkeypatch, caplog, error):
    _validar_que_falla(monkeypatch, error())

    with caplog.at_level(logging.INFO, logger="servicio_licencia"):
        assert servicio_licencia.ciclo() is None
        servicio_licencia.ciclo()  # el siguiente intento no repite el aviso

    (registro,) = caplog.records
    assert registro.levelno == logging.WARNING
    assert registro.exc_info is None
    assert "\n" not in registro.getMessage()


def test_base_caida_mucho_rato_deja_el_error_completo_y_no_uno_por_ciclo(reloj, caplog):
    with caplog.at_level(logging.INFO, logger="servicio_licencia"):
        for _ in range(2 * 3600 // 15):  # dos horas fallando cada 15 s
            servicio_licencia._registrar_fallo("fallo", _conexion_rechazada())
            reloj[0] += 15
        servicio_licencia._base_respondio()

    errores = [r for r in caplog.records if r.levelno == logging.ERROR]
    assert len(errores) == 2  # a los 5 minutos y una hora despues
    assert all(r.exc_info for r in errores)
    assert len(caplog.records) == 4  # aviso inicial, dos errores y la recuperacion
    assert "volvio a responder" in caplog.records[-1].getMessage()


@pytest.mark.parametrize(
    "error",
    [
        RuntimeError("otra cosa"),
        _error(ProgrammingError, pyodbc.ProgrammingError, "42000", "Invalid column name 'x'. (207)"),
        _error(InterfaceError, pyodbc.InterfaceError, "28000", "Login failed for user 'dj_app'. (18456)"),
    ],
    ids=["no-es-de-la-base", "consulta-mala", "clave-mala"],
)
def test_un_error_que_no_es_de_arranque_siempre_va_completo(como_servidor, reloj, monkeypatch, caplog, error):
    _validar_que_falla(monkeypatch, error)

    with caplog.at_level(logging.INFO, logger="servicio_licencia"):
        servicio_licencia.ciclo()
        servicio_licencia.ciclo()

    assert [r.levelno for r in caplog.records] == [logging.ERROR, logging.ERROR]
    assert all(r.exc_info for r in caplog.records)
    assert not servicio_licencia.reintentar_licencia_ya({"enviados": 0})


def test_la_licencia_se_reintenta_apenas_la_base_responde(como_servidor, reloj, monkeypatch):
    _validar_que_falla(monkeypatch, _base_recuperandose())
    servicio_licencia.ciclo()

    assert not servicio_licencia.reintentar_licencia_ya(None)  # el correo tambien fallo: no hay base todavia
    assert servicio_licencia.reintentar_licencia_ya({"enviados": 0})

    activa = EstadoLicencia(ESTADO_ACTIVA, "ok")
    monkeypatch.setattr(LicenciaService, "validar_en_linea", staticmethod(lambda: activa))
    assert servicio_licencia.ciclo() is activa
    assert not servicio_licencia.reintentar_licencia_ya({"enviados": 0})  # ya validada: vuelve al intervalo normal
