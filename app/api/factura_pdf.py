"""PDF de una factura para la app movil: el mismo documento que exporta e imprime la caja (app/ui/factura_pdf.py).

Ese documento se arma con Qt (QTextDocument + QPrinter), que necesita una QGuiApplication viva y no admite que dos
hilos lo usen a la vez. FastAPI atiende cada solicitud en un hilo del pool, asi que todo el trabajo de Qt se manda a
UN solo hilo dedicado: ahi se crea la QGuiApplication la primera vez y ahi se genera cada PDF, uno detras de otro.
QPainter sobre un QPrinter fuera del hilo principal esta permitido por Qt; lo que no se puede es compartirlo.

Usar el mismo generador que el escritorio evita dos disenos de factura que se desalinean con el tiempo. El servicio
empaquetado (Nexo-ApiMovil.exe) comparte carpeta y librerias con la app de escritorio, asi que PySide6 ya esta.
"""

import os
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from sqlalchemy.orm import Session

from app.services.empresa import EmpresaService
from app.services.ventas import VentaService


def _iniciar_com() -> None:
    """En Windows, QPrinter consulta el spooler de impresion por COM. El hilo principal de Qt ya tiene COM iniciado;
    un hilo del pool no, y la llamada falla con 0x80040155 (Qt la absorbe, pero ensucia el log). Se inicia COM como
    apartamento de un solo hilo, igual que lo hace Qt en su hilo principal."""
    if sys.platform == "win32":
        import ctypes

        ctypes.windll.ole32.CoInitializeEx(None, 0x2)  # COINIT_APARTMENTTHREADED


_hilo_qt = ThreadPoolExecutor(max_workers=1, thread_name_prefix="pdf-factura", initializer=_iniciar_com)
_app_qt = None  # la QGuiApplication, creada y usada solo en _hilo_qt


def _asegurar_qt() -> None:
    global _app_qt
    from PySide6.QtGui import QGuiApplication

    if QGuiApplication.instance() is None:
        _app_qt = QGuiApplication([sys.argv[0] if sys.argv else "nexo-api", "-platform", _plataforma()])


def _plataforma() -> str:
    """La que pida QT_QPA_PLATFORM (los tests usan offscreen); si no, la nativa de Windows, que no abre ventanas para
    dibujar a un PDF y si tiene las fuentes del sistema. En otro sistema, offscreen."""
    return os.getenv("QT_QPA_PLATFORM") or ("windows" if sys.platform == "win32" else "offscreen")


def _generar_en_hilo_qt(datos: dict, config_empresa) -> bytes:
    from app.ui.factura_pdf import generar_pdf_factura

    _asegurar_qt()
    descriptor, ruta = tempfile.mkstemp(prefix="factura-", suffix=".pdf")
    os.close(descriptor)
    try:
        generar_pdf_factura(datos, config_empresa, ruta)
        return Path(ruta).read_bytes()
    finally:
        Path(ruta).unlink(missing_ok=True)


def pdf_factura(session: Session, id_factura: int, id_usuario: int) -> tuple[str, bytes]:
    """(numero de factura, bytes del PDF). VentaService.obtener_factura aplica el permiso y el alcance por vendedor:
    un vendedor solo obtiene el PDF de sus propias facturas.

    La sesion pasa al hilo de Qt mientras este hilo espera (el PDF lee relaciones perezosas de la factura): se usa de
    a un hilo por vez, nunca en paralelo."""
    datos = VentaService.obtener_factura(session, id_factura, id_usuario=id_usuario)
    config_empresa = EmpresaService.obtener_datos_documento(session)
    contenido = _hilo_qt.submit(_generar_en_hilo_qt, datos, config_empresa).result(timeout=60)
    return datos["factura"].numero_factura, contenido
