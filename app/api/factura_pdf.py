"""PDF de una factura para la app movil: el mismo documento que exporta e imprime la caja (app/ui/factura_pdf.py).

Ese documento se arma con Qt (QTextDocument + QPrinter), que necesita una QGuiApplication viva y no admite que dos
hilos lo usen a la vez. FastAPI atiende cada solicitud en un hilo del pool, asi que todo el trabajo de Qt se manda a
UN solo hilo dedicado: ahi se crea la QGuiApplication la primera vez y ahi se genera cada PDF, uno detras de otro.
QPainter sobre un QPrinter fuera del hilo principal esta permitido por Qt; lo que no se puede es compartirlo.

A ese hilo solo le llega el HTML ya armado: la sesion de base de datos no sale del hilo de la solicitud. La cola tiene
un maximo y quien espera demasiado cancela su trabajo, para que un PDF atascado no acumule solicitudes detras.

Usar el mismo generador que el escritorio evita dos disenos de factura que se desalinean con el tiempo. El servicio
empaquetado (Nexo-ApiMovil.exe) comparte carpeta y librerias con la app de escritorio, asi que PySide6 ya esta.
"""

import os
import sys
import tempfile
import threading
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
_ESPERA_MAXIMA_S = 60
_cupos = threading.BoundedSemaphore(5)  # PDF en curso mas los que esperan turno


class PdfNoDisponibleError(Exception):
    """El hilo de PDF esta saturado o atascado; la solicitud se puede reintentar mas tarde."""


def _asegurar_qt() -> None:
    global _app_qt
    from PySide6.QtGui import QGuiApplication

    if QGuiApplication.instance() is None:
        _app_qt = QGuiApplication([sys.argv[0] if sys.argv else "nexo-api", "-platform", _plataforma()])


def _plataforma() -> str:
    """La que pida QT_QPA_PLATFORM (los tests usan offscreen); si no, la nativa de Windows, que no abre ventanas para
    dibujar a un PDF y si tiene las fuentes del sistema. En otro sistema, offscreen."""
    return os.getenv("QT_QPA_PLATFORM") or ("windows" if sys.platform == "win32" else "offscreen")


def _generar_en_hilo_qt(html_documento: str) -> bytes:
    from app.ui.factura_pdf import escribir_pdf

    _asegurar_qt()
    descriptor, ruta = tempfile.mkstemp(prefix="factura-", suffix=".pdf")
    os.close(descriptor)
    try:
        escribir_pdf(html_documento, ruta)
        return Path(ruta).read_bytes()
    finally:
        Path(ruta).unlink(missing_ok=True)


def _dibujar(html_documento: str) -> bytes:
    """Manda el documento al hilo de Qt y espera el PDF."""
    cupos = _cupos
    if not cupos.acquire(blocking=False):
        raise PdfNoDisponibleError("El servidor esta generando otros PDF. Intente de nuevo en un momento.")
    try:
        trabajo = _hilo_qt.submit(_generar_en_hilo_qt, html_documento)
    except BaseException:
        cupos.release()
        raise
    # El cupo vuelve cuando el trabajo termina o se cancela, no cuando la solicitud deja de esperar.
    trabajo.add_done_callback(lambda _: cupos.release())
    try:
        return trabajo.result(timeout=_ESPERA_MAXIMA_S)
    except TimeoutError as exc:
        trabajo.cancel()  # si aun no empezo, ya no se dibuja
        raise PdfNoDisponibleError("El PDF esta tardando demasiado. Intente de nuevo en un momento.") from exc


def pdf_factura(session: Session, id_factura: int, id_usuario: int) -> tuple[str, bytes]:
    """(numero de factura, bytes del PDF). VentaService.obtener_factura aplica el permiso y el alcance por vendedor:
    un vendedor solo obtiene el PDF de sus propias facturas."""
    from app.ui.factura_pdf import html_factura

    datos = VentaService.obtener_factura(session, id_factura, id_usuario=id_usuario)
    config_empresa = EmpresaService.obtener_datos_documento(session)
    contenido = _dibujar(html_factura(datos, config_empresa))
    return datos["factura"].numero_factura, contenido
