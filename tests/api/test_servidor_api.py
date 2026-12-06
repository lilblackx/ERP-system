"""Arranque de la API movil (app/api/servidor.py): solo escucha en el propio equipo y solo en el SERVIDOR."""

import pytest

from app import config
from app.api import servidor


def test_escucha_solo_en_el_propio_equipo(monkeypatch):
    monkeypatch.delenv("API_MOVIL_PUERTO", raising=False)

    instancia = servidor.crear_servidor()

    assert instancia.config.host == "127.0.0.1"
    assert instancia.config.port == 8000
    assert instancia.config.workers == 1  # los limites de solicitudes viven en la memoria de un solo proceso


def test_no_hay_forma_de_cambiar_la_direccion_de_escucha(monkeypatch):
    monkeypatch.setenv("API_MOVIL_HOST", "0.0.0.0")

    assert servidor.crear_servidor().config.host == "127.0.0.1"


def test_el_puerto_se_puede_cambiar(monkeypatch):
    monkeypatch.setenv("API_MOVIL_PUERTO", "8443")

    assert servidor.crear_servidor().config.port == 8443


@pytest.mark.parametrize("valor", ["abc", "80", "70000", ""])
def test_un_puerto_invalido_se_rechaza(monkeypatch, valor):
    monkeypatch.setenv("API_MOVIL_PUERTO", valor)

    with pytest.raises(RuntimeError, match="API_MOVIL_PUERTO"):
        servidor.puerto()


def test_una_estacion_no_arranca_la_api(monkeypatch):
    monkeypatch.setattr(config, "validar_configuracion", lambda: None)
    monkeypatch.setattr(config, "MODO_INSTALACION", "ESTACION")

    with pytest.raises(RuntimeError, match="SERVIDOR"):
        servidor.preparar()


def test_sin_secreto_valido_no_arranca(monkeypatch):
    from fastapi import HTTPException

    monkeypatch.setattr(config, "validar_configuracion", lambda: None)
    monkeypatch.setattr(config, "MODO_INSTALACION", "SERVIDOR")
    monkeypatch.setenv("APP_MOVIL_SECRET", "corto")

    with pytest.raises(HTTPException):
        servidor.preparar()


# --- secreto de los tokens -----------------------------------------------------------


@pytest.fixture
def instalada(monkeypatch, tmp_path):
    """Simula el equipo instalado: config.env en una carpeta temporal y sin secreto configurado."""
    archivo = tmp_path / "config.env"
    archivo.write_text("MODO_INSTALACION=SERVIDOR\n", encoding="utf-8")
    monkeypatch.setattr(servidor, "EMPAQUETADA", True)
    monkeypatch.setattr(servidor, "ARCHIVO_CONFIG", archivo)
    monkeypatch.delenv("APP_MOVIL_SECRET", raising=False)
    monkeypatch.delenv("APP_MOVIL_SECRET_DPAPI", raising=False)
    return archivo


def test_la_primera_vez_instalada_genera_y_guarda_un_secreto(instalada):
    servidor.asegurar_secreto()

    guardado = instalada.read_text(encoding="utf-8")
    assert "MODO_INSTALACION=SERVIDOR" in guardado  # no pisa lo que ya habia
    linea = next(x for x in guardado.splitlines() if x.startswith("APP_MOVIL_SECRET_DPAPI="))
    assert len(servidor._secret()) >= 32
    assert config.desproteger_clave(linea.split("=", 1)[1]) == servidor._secret()


def test_el_secreto_ya_generado_se_conserva_en_el_siguiente_arranque(instalada):
    servidor.asegurar_secreto()
    primero = servidor._secret()
    contenido = instalada.read_text(encoding="utf-8")

    servidor.asegurar_secreto()

    assert servidor._secret() == primero
    assert instalada.read_text(encoding="utf-8") == contenido


def test_un_secreto_puesto_por_el_administrador_no_se_reemplaza(instalada, monkeypatch):
    monkeypatch.setenv("APP_MOVIL_SECRET", "m" * 40)

    servidor.asegurar_secreto()

    assert servidor._secret() == "m" * 40
    assert "APP_MOVIL_SECRET_DPAPI" not in instalada.read_text(encoding="utf-8")


def test_en_desarrollo_no_se_escribe_ningun_archivo(instalada, monkeypatch):
    monkeypatch.setattr(servidor, "EMPAQUETADA", False)

    servidor.asegurar_secreto()

    assert "APP_MOVIL_SECRET" not in instalada.read_text(encoding="utf-8")
