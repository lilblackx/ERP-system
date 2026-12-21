"""
Servicio de Windows del SERVIDOR que corre la API de la app movil de vendedores (app/api).

La API escucha solo en 127.0.0.1 (ver app/api/servidor.py): el HTTPS lo pone Tailscale Serve u otro proxy del mismo
equipo. Si el servicio se cae, Windows lo reinicia. Si arranca antes de que SQL Server pueda abrir la base (lo
normal al encender el servidor), espera y reintenta.

Uso (en una consola de PowerShell **como Administrador**, desde la carpeta del proyecto):

    python -m app.servicio_api_movil instalar     # instala (inicio automatico) y arranca
    python -m app.servicio_api_movil estado
    python -m app.servicio_api_movil detener
    python -m app.servicio_api_movil iniciar
    python -m app.servicio_api_movil desinstalar

Requiere pywin32 (igual que app/servicio_licencia.py) y APP_MOVIL_SECRET en el .env del servidor.
"""

import logging
import os
import subprocess
import sys
import threading
from pathlib import Path

# pythonservice.exe carga este archivo por ruta, sin la raiz del proyecto en sys.path.
RAIZ_PROYECTO = Path(__file__).resolve().parent.parent
if not getattr(sys, "frozen", False) and str(RAIZ_PROYECTO) not in sys.path:
    sys.path.insert(0, str(RAIZ_PROYECTO))

from app.rutas import DIR_DATOS  # noqa: E402
from app.services.db_utils import es_base_no_disponible, resumen_error_bd  # noqa: E402

logger = logging.getLogger("servicio_api_movil")

NOMBRE_SERVICIO = "NexoERPApiMovil"
NOMBRE_VISIBLE = "Nexo ERP - API movil"
DESCRIPCION = "Sirve la API de la app movil de vendedores de Nexo ERP (solo en este equipo, detras de HTTPS)."

REINTENTO_BASE_SEG = 15
_AVISOS_CADA = 20  # con la base caida, un aviso cada 5 minutos y no uno por intento


def correr_api(detener: threading.Event) -> bool:
    """Prepara y sirve la API hasta que se active `detener`. True si termino porque se lo pidieron; False si no
    puede servir (configuracion mala, puerto ocupado, servidor caido): quien llama debe salir con error para que
    Windows reinicie el servicio. La base sin responder no es un fallo: se espera."""
    try:
        from app.api.servidor import crear_servidor, preparar

        intento = 0
        while not detener.is_set():
            try:
                preparar()
                break
            except Exception as exc:
                if not es_base_no_disponible(exc):
                    raise
                if intento % _AVISOS_CADA == 0:
                    logger.warning("La base de datos no responde todavia; se reintenta. %s", resumen_error_bd(exc))
                intento += 1
                detener.wait(REINTENTO_BASE_SEG)
        if detener.is_set():
            return True

        servidor = crear_servidor()
    except Exception:
        logger.exception("No se pudo iniciar la API movil")
        return False

    # uvicorn corre en otro hilo: si no puede abrir el puerto ese hilo termina solo, sin avisar a nadie, y el
    # servicio quedaria "en ejecucion" sin atender. Por eso se vigila.
    hilo = threading.Thread(target=servidor.run, name="uvicorn", daemon=True)
    hilo.start()
    logger.info("Servicio de la API movil iniciado")
    while not detener.wait(1):
        if not hilo.is_alive():
            logger.error("El servidor de la API movil se detuvo solo (revise si el puerto esta ocupado)")
            return False
    servidor.should_exit = True
    hilo.join(timeout=15)
    logger.info("Servicio de la API movil detenido")
    return True


try:
    import servicemanager
    import win32service
    import win32serviceutil

    _HAY_PYWIN32 = True
except ImportError:  # no-Windows o pywin32 sin instalar: el resto del modulo sigue sirviendo
    _HAY_PYWIN32 = False

if _HAY_PYWIN32:

    class ServicioApiMovil(win32serviceutil.ServiceFramework):
        _svc_name_ = NOMBRE_SERVICIO
        _svc_display_name_ = NOMBRE_VISIBLE
        _svc_description_ = DESCRIPCION

        def __init__(self, args):
            super().__init__(args)
            self._detener = threading.Event()

        def SvcStop(self):
            self.ReportServiceStatus(win32service.SERVICE_STOP_PENDING)
            self._detener.set()

        def SvcDoRun(self):
            # El SCM arranca los servicios con cwd=System32: se pasa a la carpeta de datos de la app.
            os.chdir(DIR_DATOS)
            from app.logging_config import setup_logging

            setup_logging()
            servicemanager.LogMsg(
                servicemanager.EVENTLOG_INFORMATION_TYPE, servicemanager.PYS_SERVICE_STARTED, (self._svc_name_, "")
            )
            if not correr_api(self._detener):
                servicemanager.LogErrorMsg("La API movil se detuvo por un error: revise los logs de la aplicacion")
                # Salir sin reportar SERVICE_STOPPED es lo que Windows toma como fallo: aplica `sc failure`
                # (reinicia el servicio). Volver con normalidad lo dejaria detenido.
                logging.shutdown()
                os._exit(1)


def _requiere_pywin32() -> None:
    if not _HAY_PYWIN32:
        sys.exit("Falta pywin32: pip install pywin32  (y luego: python -m pywin32_postinstall -install)")


def _sc(*args: str) -> None:
    subprocess.run(["sc.exe", *args], check=False)


def _instalar() -> None:
    _requiere_pywin32()
    win32serviceutil.HandleCommandLine(ServicioApiMovil, argv=[sys.argv[0], "--startup", "auto", "install"])
    # Si el proceso se cae, Windows lo reinicia (a los 60 s, hasta 3 veces; el contador se limpia a las 24 h).
    _sc("failure", NOMBRE_SERVICIO, "reset=", "86400", "actions=", "restart/60000/restart/60000/restart/60000")
    win32serviceutil.StartService(NOMBRE_SERVICIO)
    print(f"Servicio '{NOMBRE_VISIBLE}' instalado e iniciado (inicio automatico).")


def main(argv: list[str]) -> None:
    orden = argv[1] if len(argv) > 1 else ""
    if orden == "instalar":
        _instalar()
        return
    traduccion = {"iniciar": "start", "detener": "stop", "desinstalar": "remove", "estado": "query"}
    if orden in traduccion:
        _requiere_pywin32()
        if orden == "estado":
            _sc("query", NOMBRE_SERVICIO)
            return
        win32serviceutil.HandleCommandLine(ServicioApiMovil, argv=[argv[0], traduccion[orden]])
        return
    sys.exit(__doc__)


if __name__ == "__main__":
    main(sys.argv)
