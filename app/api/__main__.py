"""Corre la API movil en la consola (diagnostico): python -m app.api

En produccion la corre el servicio de Windows (python -m app.servicio_api_movil instalar).
"""

import sys

from app.api.servidor import HOST, crear_servidor, preparar, puerto
from app.logging_config import setup_logging


def main() -> None:
    setup_logging()
    try:
        preparar()
    except Exception as exc:
        sys.exit(f"No se pudo iniciar la API movil: {exc}")
    print(f"API movil en http://{HOST}:{puerto()} (solo este equipo; publicar con HTTPS, ver docs)")
    crear_servidor().run()


if __name__ == "__main__":
    main()
