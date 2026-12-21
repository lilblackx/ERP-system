"""Servicio de Windows de la API movil (app/servicio_api_movil.py): que arranca tarde en vez de rendirse, y que no
queda "en ejecucion" sin atender."""

import threading

import pyodbc
import pytest
from sqlalchemy.exc import OperationalError

from app import servicio_api_movil as servicio
from app.api import servidor


def _base_sin_responder():
    original = pyodbc.OperationalError("08001", "[08001] [Microsoft][ODBC Driver 18] TCP Provider: rechazada (10061)")
    return OperationalError("SELECT 1", None, original)


class _Servidor:
    def __init__(self, se_cae=False):
        self.should_exit = False
        self.se_cae = se_cae
        self.corriendo = threading.Event()

    def run(self):
        self.corriendo.set()
        while not self.se_cae and not self.should_exit:
            threading.Event().wait(0.01)


@pytest.fixture(autouse=True)
def _sin_esperas(monkeypatch):
    monkeypatch.setattr(servicio, "REINTENTO_BASE_SEG", 0)


def test_espera_a_que_la_base_responda_y_se_detiene_cuando_se_lo_piden(monkeypatch):
    intentos = []

    def preparar():
        intentos.append(1)
        if len(intentos) < 3:
            raise _base_sin_responder()

    falso = _Servidor()
    monkeypatch.setattr(servidor, "preparar", preparar)
    monkeypatch.setattr(servidor, "crear_servidor", lambda: falso)
    detener = threading.Event()
    threading.Thread(target=lambda: (falso.corriendo.wait(5), detener.set()), daemon=True).start()

    assert servicio.correr_api(detener) is True
    assert len(intentos) == 3
    assert falso.should_exit


def test_un_error_de_configuracion_no_se_reintenta(monkeypatch):
    intentos = []

    def preparar():
        intentos.append(1)
        raise RuntimeError("Hay migraciones sin aplicar")

    monkeypatch.setattr(servidor, "preparar", preparar)

    assert servicio.correr_api(threading.Event()) is False
    assert len(intentos) == 1


def test_si_el_servidor_se_cae_solo_se_informa_el_fallo(monkeypatch):
    monkeypatch.setattr(servidor, "preparar", lambda: None)
    monkeypatch.setattr(servidor, "crear_servidor", lambda: _Servidor(se_cae=True))

    assert servicio.correr_api(threading.Event()) is False


def test_detener_mientras_espera_la_base_no_arranca_el_servidor(monkeypatch):
    detener = threading.Event()

    def preparar():
        detener.set()
        raise _base_sin_responder()

    monkeypatch.setattr(servidor, "preparar", preparar)
    monkeypatch.setattr(servidor, "crear_servidor", lambda: pytest.fail("no debia crearse"))

    assert servicio.correr_api(detener) is True
