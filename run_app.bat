@echo off
REM Levanta la app: contenedor de SQL Server (Docker Desktop), migraciones pendientes y la UI.
cd /d "%~dp0"
set "PATH=%ProgramFiles%\Docker\Docker\resources\bin;%PATH%"

echo Levantando SQL Server...
docker desktop start
docker compose up -d --wait
if errorlevel 1 (
    echo No se pudo levantar SQL Server, no se abre la app.
    pause
    exit /b 1
)

echo Aplicando migraciones pendientes...
".venv\Scripts\python.exe" -m app.db.migrar
if errorlevel 1 (
    echo Fallo la migracion, no se abre la app.
    pause
    exit /b 1
)

echo Abriendo la app...
".venv\Scripts\python.exe" -m app.main
