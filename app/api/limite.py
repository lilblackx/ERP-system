"""Limite de solicitudes de la API movil, en memoria.

Frena que alguien dispare el envio de correos de recuperacion (o pruebe claves) sin parar. Vive en el proceso: la API
corre con un solo proceso uvicorn, asi que no hace falta compartirlo. Al reiniciar la API se reinicia la cuenta, que es
aceptable: lo que frena de verdad un ataque lento son el bloqueo de cuenta y el limite de intentos por codigo del
servicio.
"""

import threading
import time
from collections import defaultdict, deque
from collections.abc import Callable


class LimiteDeSolicitudes:
    """Ventana deslizante: como mucho `maximo` solicitudes por clave en los ultimos `ventana_seg` segundos."""

    def __init__(self, maximo: int, ventana_seg: float, reloj: Callable[[], float] = time.monotonic):
        self.maximo = maximo
        self.ventana_seg = ventana_seg
        self._reloj = reloj
        self._por_clave: dict[str, deque[float]] = defaultdict(deque)
        self._cerrojo = threading.Lock()

    def permitir(self, clave: str) -> bool:
        """Registra la solicitud y dice si cabe en la ventana. Una solicitud rechazada no cuenta."""
        ahora = self._reloj()
        with self._cerrojo:
            marcas = self._por_clave[clave]
            while marcas and ahora - marcas[0] >= self.ventana_seg:
                marcas.popleft()
            if len(marcas) >= self.maximo:
                return False
            marcas.append(ahora)
            self._limpiar(ahora)
            return True

    def _limpiar(self, ahora: float) -> None:
        """Tira las claves vacias para que un atacante que prueba nombres sin fin no haga crecer la memoria."""
        if len(self._por_clave) < 1024:
            return
        for clave in [c for c, m in self._por_clave.items() if not m or ahora - m[-1] >= self.ventana_seg]:
            del self._por_clave[clave]

    def reiniciar(self) -> None:
        with self._cerrojo:
            self._por_clave.clear()
