"""Punto de entrada de Nexo-ApiMovil.exe: el servicio de Windows de la API de la app movil (solo en el servidor).

Igual que Nexo-Servicio.exe (packaging/entradas/servicio.py): sin argumentos lo arranca el Administrador de servicios
de Windows; con `debug` corre en primer plano para diagnosticar. El instalador lo registra con `sc.exe create`.
"""

import multiprocessing
import sys

import servicemanager
import win32serviceutil

from app.servicio_api_movil import ServicioApiMovil
from app.servicio_api_movil import main as cli

if __name__ == "__main__":
    multiprocessing.freeze_support()
    if len(sys.argv) == 1:
        servicemanager.Initialize()
        servicemanager.PrepareToHostSingle(ServicioApiMovil)
        servicemanager.StartServiceCtrlDispatcher()
    elif sys.argv[1] == "debug":
        win32serviceutil.HandleCommandLine(ServicioApiMovil, argv=[sys.argv[0], "debug"])
    else:
        cli(sys.argv)
