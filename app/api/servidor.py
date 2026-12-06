"""Arranque de la API movil: prepara la base y la licencia y crea el servidor uvicorn.

Escucha SOLO en 127.0.0.1: la API no abre ningun puerto a la red. Quien la publica (Tailscale Serve, que pone el
HTTPS con certificado valido) habla con ella desde el mismo equipo. Por eso el instalador no necesita regla de firewall
para esta API, y por eso no hay una opcion para escuchar en otra direccion: el token y la clave viajarian sin cifrar.
"""

import logging
import os
import secrets

import uvicorn

from app import config
from app.api.app import _secret, app
from app.db.migrar import verificar_migraciones_al_dia
from app.db.session import engine
from app.rutas import ARCHIVO_CONFIG, EMPAQUETADA
from app.services.licencia import MODO_SERVIDOR, LicenciaService, instalar_gate

logger = logging.getLogger(__name__)

HOST = "127.0.0.1"
PUERTO_POR_DEFECTO = 8000


def puerto() -> int:
    try:
        valor = int(os.getenv("API_MOVIL_PUERTO", str(PUERTO_POR_DEFECTO)))
    except ValueError:
        raise RuntimeError("API_MOVIL_PUERTO debe ser un numero de puerto") from None
    if not 1024 <= valor <= 65535:
        raise RuntimeError("API_MOVIL_PUERTO debe estar entre 1024 y 65535")
    return valor


def asegurar_secreto() -> None:
    """La primera vez que arranca la API instalada genera el secreto de los tokens y lo guarda protegido con DPAPI en
    config.env (`APP_MOVIL_SECRET_DPAPI`): el instalador no tiene que conocerlo. En desarrollo no se escribe nada:
    hay que ponerlo en el .env (ver .env.example)."""
    if os.getenv("APP_MOVIL_SECRET") or os.getenv("APP_MOVIL_SECRET_DPAPI"):
        return
    if not EMPAQUETADA:
        return  # preparar() avisa que falta
    protegido = config.proteger_clave(secrets.token_urlsafe(48))
    with open(ARCHIVO_CONFIG, "a", encoding="utf-8") as archivo:
        archivo.write(f"\nAPP_MOVIL_SECRET_DPAPI={protegido}\n")
    os.environ["APP_MOVIL_SECRET_DPAPI"] = protegido
    logger.info("Se genero el secreto de la API movil en %s", ARCHIVO_CONFIG)


def preparar() -> None:
    """Falla rapido, con un mensaje claro, si el equipo no puede servir la API."""
    config.validar_configuracion()
    if config.MODO_INSTALACION != MODO_SERVIDOR:
        raise RuntimeError("La API movil solo corre en el SERVIDOR (MODO_INSTALACION=SERVIDOR)")
    asegurar_secreto()
    _secret()  # APP_MOVIL_SECRET con 32+ caracteres
    verificar_migraciones_al_dia()
    # Sin licencia vigente la API queda en solo lectura, igual que la app de escritorio.
    if LicenciaService.habilitada():
        instalar_gate(engine)


def crear_servidor() -> uvicorn.Server:
    # Un solo proceso: los limites de solicitudes (app/api/limite.py) viven en memoria.
    servidor = uvicorn.Server(uvicorn.Config(app, host=HOST, port=puerto(), workers=1, log_config=None))
    return servidor
