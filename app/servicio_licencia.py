"""
Servicio de Windows del SERVIDOR: mantiene viva la licencia de TODA la red aunque nadie tenga
la app abierta. Cada pocos minutos valida contra el servidor de licencias, le informa las
estaciones registradas y guarda el token renovado en SQL Server, de donde lo leen las
estaciones. Si este servicio se detiene o la licencia se revoca, el token vence en <= 7 dias
y todas las PCs quedan en solo lectura.

Ademas despacha el CORREO de la red: las estaciones no pueden enviar (no conocen la contrasena
SMTP), dejan los correos en la tabla cola_correos y este servicio los manda cada pocos segundos
(app/services/cola_correos.py). Los codigos de desbloqueo vencen a los 15 min, por eso la cola
se revisa mucho mas seguido que la licencia.

Uso (en una consola de PowerShell **como Administrador**, desde la carpeta del proyecto):

    python -m app.servicio_licencia instalar     # instala (inicio automatico) y arranca
    python -m app.servicio_licencia estado
    python -m app.servicio_licencia detener
    python -m app.servicio_licencia iniciar
    python -m app.servicio_licencia desinstalar
    python -m app.servicio_licencia ciclo        # una pasada en la consola, sin servicio (diagnostico)

Requiere pywin32 y, la primera vez en un entorno virtual:  python -m pywin32_postinstall -install
"""

import logging
import os
import subprocess
import sys
import time
from pathlib import Path

# pythonservice.exe carga este archivo por ruta, sin la raiz del proyecto en sys.path.
RAIZ_PROYECTO = Path(__file__).resolve().parent.parent
if not getattr(sys, "frozen", False) and str(RAIZ_PROYECTO) not in sys.path:
    sys.path.insert(0, str(RAIZ_PROYECTO))

from app import config  # noqa: E402
from app.rutas import DIR_DATOS  # noqa: E402
from app.services.db_utils import es_base_no_disponible, resumen_error_bd  # noqa: E402
from app.services.licencia import (  # noqa: E402
    MODO_SERVIDOR,
    EstadoLicencia,
    LicenciaRedError,
    LicenciaService,
)

logger = logging.getLogger("servicio_licencia")

NOMBRE_SERVICIO = "NexoERPLicencia"
NOMBRE_VISIBLE = "Nexo ERP - Licencia"
DESCRIPCION = (
    "Mantiene validada la licencia de Nexo ERP para el servidor y todas sus estaciones. "
    "Si se detiene, las estaciones pasan a solo lectura al agotarse el periodo de gracia."
)
# Cada cuanto valida. La revocacion de una licencia llega a las estaciones en <= este intervalo
# (mas el refresco de ~30 s de su cache).
INTERVALO_SEG = max(60, int(os.getenv("LICENCIA_SERVICIO_INTERVALO_SEG", "600")))
# Cada cuanto revisa la cola de correos (los codigos de desbloqueo viven 15 min).
INTERVALO_CORREOS_SEG = max(5, int(os.getenv("CORREOS_SERVICIO_INTERVALO_SEG", "15")))
# Cada cuanto pasa a VENCIDO los pedidos cuya reserva ya paso. Solo cambia el estado visible: el stock ya se
# solto solo (ver app/services/reservas_stock.py), asi que no corre prisa.
INTERVALO_PEDIDOS_SEG = max(60, int(os.getenv("PEDIDOS_SERVICIO_INTERVALO_SEG", "300")))

# La base sin responder durante este tiempo ya no es un arranque: se registra el error completo, y despues cada hora.
ESPERA_ERROR_BASE_SEG = 300
REPETIR_ERROR_BASE_SEG = 3600

_base_caida_desde: float | None = None
_proximo_detalle_base = 0.0
_licencia_aplazada = False  # la ultima validacion no se pudo hacer porque la base no respondia


def _registrar_fallo(mensaje: str, exc: Exception) -> None:
    """Registra el fallo de un ciclo. El servicio arranca con Windows, a menudo antes de que SQL Server pueda abrir
    la base: eso se anota en una sola linea (antes eran varios tracebacks en cada encendido, y con la base caida uno
    cada pocos segundos, que sacaban del log lo importante). Cualquier otro error va completo."""
    global _base_caida_desde, _proximo_detalle_base
    if not es_base_no_disponible(exc):
        logger.error(mensaje, exc_info=exc)
        return
    ahora = time.monotonic()
    if _base_caida_desde is None:
        _base_caida_desde = ahora
        _proximo_detalle_base = ahora + ESPERA_ERROR_BASE_SEG
        logger.warning("La base de datos no responde todavia; se reintenta solo. %s", resumen_error_bd(exc))
    elif ahora >= _proximo_detalle_base:
        _proximo_detalle_base = ahora + REPETIR_ERROR_BASE_SEG
        logger.error(
            "La base de datos sigue sin responder desde hace %d minutos",
            (ahora - _base_caida_desde) // 60,
            exc_info=exc,
        )


def _base_respondio() -> None:
    global _base_caida_desde
    if _base_caida_desde is not None:
        logger.info("La base de datos volvio a responder (%d s sin respuesta)", time.monotonic() - _base_caida_desde)
        _base_caida_desde = None


def reintentar_licencia_ya(correos: dict[str, int] | None) -> bool:
    """True si la validacion quedo aplazada por la base y el ciclo de correos (que corre cada pocos segundos) acaba
    de comprobar que ya responde: no se espera al siguiente intervalo de licencia."""
    return _licencia_aplazada and correos is not None


def ciclo() -> EstadoLicencia | None:
    """Una pasada: renueva el token y reporta estaciones. Nunca lanza (el servicio no debe
    caerse por un fallo de red o de base de datos; reintenta en el siguiente ciclo)."""
    global _licencia_aplazada
    _licencia_aplazada = False
    if not LicenciaService.habilitada():
        logger.info("Licenciamiento no habilitado (faltan LICENCIA_URL / LICENCIA_PUBLIC_KEY)")
        return None
    if config.MODO_INSTALACION != MODO_SERVIDOR:
        logger.warning("Este equipo no esta instalado como SERVIDOR; el servicio no hace nada")
        return None
    try:
        estado = LicenciaService.validar_en_linea()
    except LicenciaRedError as exc:
        logger.warning("Sin conexion con el servidor de licencias: %s", exc)
        return LicenciaService.estado_actual()
    except Exception as exc:
        _licencia_aplazada = es_base_no_disponible(exc)
        _registrar_fallo("Fallo inesperado validando la licencia", exc)
        return None
    logger.info("Licencia: %s (%s)", estado.estado, estado.mensaje)
    return estado


def ciclo_correos() -> dict[str, int] | None:
    """Una pasada de correo: prepara el cifrado de la contrasena SMTP (llave del servidor,
    migracion del texto plano viejo) y despacha la cola. Nunca lanza."""
    if config.MODO_INSTALACION != MODO_SERVIDOR:
        return None
    # datos_estaciones.txt (trae la clave SQL de la app) se borra solo a las 24 h de creado.
    from app.services import datos_estaciones

    datos_estaciones.borrar_si_vencido()
    try:
        from app.db.session import SessionLocal
        from app.services import cifrado_servidor
        from app.services.cola_correos import CorreoService
        from app.services.smtp_config import SmtpConfigService

        session = SessionLocal()
        try:
            cifrado_servidor.asegurar_clave(session)
            SmtpConfigService.migrar_password(session)
            resultado = CorreoService.procesar_pendientes(session)
        finally:
            session.close()
    except Exception as exc:
        _registrar_fallo("Fallo inesperado despachando la cola de correos", exc)
        return None
    _base_respondio()
    return resultado


def ciclo_pedidos() -> int | None:
    """Una pasada de pedidos: marca VENCIDO los ENVIADOS cuya reserva de 48 h ya paso
    (`PedidoService.vencer_pendientes`). Devuelve cuantos marco. Nunca lanza."""
    if config.MODO_INSTALACION != MODO_SERVIDOR:
        return None
    try:
        from app.db.session import SessionLocal
        from app.services.pedidos import PedidoService

        session = SessionLocal()
        try:
            return PedidoService.vencer_pendientes(session)
        finally:
            session.close()
    except Exception as exc:
        _registrar_fallo("Fallo inesperado venciendo los pedidos", exc)
        return None


try:
    import servicemanager
    import win32event
    import win32service
    import win32serviceutil

    _HAY_PYWIN32 = True
except ImportError:  # no-Windows o pywin32 sin instalar: el resto del modulo sigue sirviendo
    _HAY_PYWIN32 = False

if _HAY_PYWIN32:

    class ServicioLicencia(win32serviceutil.ServiceFramework):
        _svc_name_ = NOMBRE_SERVICIO
        _svc_display_name_ = NOMBRE_VISIBLE
        _svc_description_ = DESCRIPCION

        def __init__(self, args):
            super().__init__(args)
            self._detener = win32event.CreateEvent(None, 0, 0, None)

        def SvcStop(self):
            self.ReportServiceStatus(win32service.SERVICE_STOP_PENDING)
            win32event.SetEvent(self._detener)

        def SvcDoRun(self):
            # El SCM arranca los servicios con cwd=System32: se pasa a la carpeta de datos de la app.
            os.chdir(DIR_DATOS)
            from app.logging_config import setup_logging

            setup_logging()
            servicemanager.LogMsg(
                servicemanager.EVENTLOG_INFORMATION_TYPE, servicemanager.PYS_SERVICE_STARTED, (self._svc_name_, "")
            )
            logger.info(
                "Servicio iniciado (licencia cada %s s, correos cada %s s)", INTERVALO_SEG, INTERVALO_CORREOS_SEG
            )
            proxima_licencia = 0.0
            proxima_pedidos = 0.0
            while True:
                if time.monotonic() >= proxima_licencia:
                    ciclo()
                    proxima_licencia = time.monotonic() + INTERVALO_SEG
                if time.monotonic() >= proxima_pedidos:
                    ciclo_pedidos()
                    proxima_pedidos = time.monotonic() + INTERVALO_PEDIDOS_SEG
                if reintentar_licencia_ya(ciclo_correos()):
                    proxima_licencia = 0.0
                if (
                    win32event.WaitForSingleObject(self._detener, INTERVALO_CORREOS_SEG * 1000)
                    == win32event.WAIT_OBJECT_0
                ):
                    break
            logger.info("Servicio detenido")


def _requiere_pywin32() -> None:
    if not _HAY_PYWIN32:
        sys.exit("Falta pywin32: pip install pywin32  (y luego: python -m pywin32_postinstall -install)")


def _sc(*args: str) -> None:
    subprocess.run(["sc.exe", *args], check=False)


def _instalar() -> None:
    _requiere_pywin32()
    win32serviceutil.HandleCommandLine(ServicioLicencia, argv=[sys.argv[0], "--startup", "auto", "install"])
    # Si el proceso se cae, Windows lo reinicia (a los 60 s, hasta 3 veces; el contador se limpia a las 24 h).
    _sc("failure", NOMBRE_SERVICIO, "reset=", "86400", "actions=", "restart/60000/restart/60000/restart/60000")
    win32serviceutil.StartService(NOMBRE_SERVICIO)
    print(f"Servicio '{NOMBRE_VISIBLE}' instalado e iniciado (inicio automatico).")


def main(argv: list[str]) -> None:
    orden = argv[1] if len(argv) > 1 else ""
    if orden == "ciclo":
        logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
        inicio = time.time()
        estado = ciclo()
        print(f"{estado.estado if estado else 'sin cambios'}  ({time.time() - inicio:.1f} s)")
        print(f"correos: {ciclo_correos() or 'sin cambios'}")
        print(f"pedidos vencidos: {ciclo_pedidos() or 'ninguno'}")
        return
    if orden == "instalar":
        _instalar()
        return
    traduccion = {"iniciar": "start", "detener": "stop", "desinstalar": "remove", "estado": "query"}
    if orden in traduccion:
        _requiere_pywin32()
        if orden == "estado":
            _sc("query", NOMBRE_SERVICIO)
            return
        win32serviceutil.HandleCommandLine(ServicioLicencia, argv=[argv[0], traduccion[orden]])
        return
    sys.exit(__doc__)


if __name__ == "__main__":
    main(sys.argv)
