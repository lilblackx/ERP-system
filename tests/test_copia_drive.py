"""Copia de respaldos a Google Drive: se ejecuta de verdad el script de PowerShell que genera el instalador, con
carpetas temporales. La regla que no se puede romper: Drive nunca se queda sin el ultimo respaldo completo ni sin los
logs posteriores a el, por viejos que sean. La version anterior borraba todo lo de mas de N dias, y con el servidor
apagado a la hora del respaldo completo dejaba en Drive solo logs, inservibles para restaurar."""

import os
import shutil
import subprocess
import time
from pathlib import Path

import pytest

from app import instalacion

pytestmark = pytest.mark.skipif(shutil.which("powershell.exe") is None, reason="requiere Windows PowerShell")

_ejecutar_real = subprocess.run


def _archivo(carpeta: Path, nombre: str, dias: float, contenido: str = "x") -> Path:
    ruta = carpeta / nombre
    ruta.write_text(contenido, encoding="utf-8")
    cuando = time.time() - dias * 86400 - 600
    os.utime(ruta, (cuando, cuando))
    return ruta


def _generar(monkeypatch, origen: Path, destino: Path, datos: Path, dias: int = 3) -> Path:
    with monkeypatch.context() as m:
        m.setattr(subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, 0, "", ""))  # sin tarea programada
        assert instalacion._programar_copia_drive(str(origen), str(destino), dias, datos) == ""
    return datos / "copiar_respaldos_drive.ps1"


def _powershell(*argumentos: str):
    r = _ejecutar_real(
        ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", *argumentos], capture_output=True, text=True
    )
    assert r.returncode == 0, r.stdout + r.stderr
    return r


@pytest.fixture
def carpetas(tmp_path):
    origen, destino = tmp_path / "local", tmp_path / "drive"
    origen.mkdir()
    destino.mkdir()
    return origen, destino, tmp_path / "datos"


def _nombres(carpeta: Path) -> set[str]:
    return {p.name for p in carpeta.iterdir()}


def test_un_completo_viejo_y_sus_logs_no_se_borran_si_no_hay_otro_mas_nuevo(carpetas, monkeypatch):
    origen, destino, datos = carpetas
    _archivo(origen, "db_FULL_viejo.bak", 6)
    for dias in (5, 4, 2, 0):
        _archivo(origen, f"db_LOG_{dias}.trn", dias)
    script = _generar(monkeypatch, origen, destino, datos)

    _powershell("-File", str(script))
    _powershell("-File", str(script))  # la tarea se repite cada 30 minutos

    assert _nombres(destino) == _nombres(origen)


def test_con_un_completo_nuevo_se_limpia_lo_viejo(carpetas, monkeypatch):
    origen, destino, datos = carpetas
    _archivo(destino, "db_FULL_viejo.bak", 8)
    _archivo(destino, "db_LOG_viejo.trn", 7)
    _archivo(origen, "db_FULL_viejo.bak", 8)
    _archivo(origen, "db_LOG_viejo.trn", 7)
    _archivo(origen, "db_FULL_nuevo.bak", 1)
    _archivo(origen, "db_LOG_hoy.trn", 0)

    _powershell("-File", str(_generar(monkeypatch, origen, destino, datos)))

    assert _nombres(destino) == {"db_FULL_nuevo.bak", "db_LOG_hoy.trn"}  # lo caducado ni se vuelve a copiar


def test_sin_ningun_completo_no_se_borra_nada(carpetas, monkeypatch):
    origen, destino, datos = carpetas
    _archivo(destino, "db_LOG_muy_viejo.trn", 20)
    _archivo(destino, "otro.bak", 20)  # no es un respaldo completo de Nexo

    _powershell("-File", str(_generar(monkeypatch, origen, destino, datos)))

    assert _nombres(destino) == {"db_LOG_muy_viejo.trn", "otro.bak"}


def test_una_copia_a_medias_se_vuelve_a_copiar(carpetas, monkeypatch):
    origen, destino, datos = carpetas
    _archivo(origen, "db_FULL_hoy.bak", 0, contenido="respaldo completo entero")
    _archivo(destino, "db_FULL_hoy.bak", 0, contenido="resp")

    _powershell("-File", str(_generar(monkeypatch, origen, destino, datos)))

    assert (destino / "db_FULL_hoy.bak").read_text(encoding="utf-8") == "respaldo completo entero"
