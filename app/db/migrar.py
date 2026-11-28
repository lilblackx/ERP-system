"""Aplica migraciones de schema pendientes (archivos .sql en migrations/) contra la base
configurada en .env. Ver migrations/README.md para la convención.

Uso: python -m app.db.migrar
"""

import re
from pathlib import Path

from sqlalchemy import text

from app import config
from app.db.session import engine
from app.services.db_utils import MENSAJE_ACTUALIZAR
from app.version import NIVEL_BASE

MIGRATIONS_DIR = Path(__file__).resolve().parent.parent.parent / "migrations"

_CREATE_SCHEMA_MIGRATIONS = """
IF OBJECT_ID(N'dbo.schema_migrations', N'U') IS NULL
BEGIN
CREATE TABLE dbo.schema_migrations (
	[version] VARCHAR(255) NOT NULL,
	[aplicada_en] DATETIME NOT NULL DEFAULT GETDATE(),
	CONSTRAINT PK_schema_migrations PRIMARY KEY ([version])
);
END
"""


_ALTER_DATABASE_RE = re.compile(r"(?im)^\s*ALTER\s+DATABASE\b")


def _contiene_alter_database(contenido_sql: str) -> bool:
    return bool(_ALTER_DATABASE_RE.search(contenido_sql))


def _ejecutar_batches(connection, contenido_sql: str) -> None:
    """Corre cada batch (separados por GO) por el cursor del driver y lo recorre completo.

    No se usa connection.execute(text(batch)): cuando un batch emite un PRINT (o cualquier
    resultado) antes de fallar, pyodbc solo levanta el error del statement que fallo al avanzar
    de result set, cosa que SQLAlchemy no hace -- el error se perdia sin excepcion, la migracion
    se registraba como aplicada y el schema quedaba a medias (asi paso con la 0073). Aca se
    avanza con nextset() hasta el final para que cualquier error del batch llegue como excepcion.
    text() ademas convertia la secuencia barra-invertida + ':' de los archivos en un ':' literal
    (para no confundirlo con un parametro); se replica eso para no cambiar el SQL que llega al
    servidor."""
    if not connection.in_transaction():
        connection.begin()
    for batch in re.split(r"(?im)^\s*GO\s*$", contenido_sql):
        batch = batch.strip()
        if not batch:
            continue
        cursor = connection.connection.cursor()
        try:
            cursor.execute(batch.replace("\\:", ":"))
            while cursor.nextset():
                pass
        finally:
            cursor.close()


def _ejecutar_archivo_alter_database(motor, contenido_sql: str):
    """ALTER DATABASE (ej. migrations/0015) exige acceso exclusivo a la base -- ninguna
    otra conexion del engine puede seguir viva mientras corre, ni siquiera esta misma en
    estado ocioso (con WITH ROLLBACK IMMEDIATE, SQL Server desconecta cualquier otra
    sesion, incluida la del propio runner si sigue abierta). Ademas SQL Server rechaza
    ALTER DATABASE dentro de una transaccion abierta (Msg 226) -- la conexion normal del
    runner esta en modo manual-commit (autobegin de SQLAlchemy).
    Por eso el archivo se ejecuta solo, en su propia conexion autocommit descartable, con
    el resto del pool cerrado antes y despues. Convencion: un archivo que use ALTER
    DATABASE debe ser el UNICO statement de ese archivo (ver migrations/README.md).
    Devuelve una conexion nueva para que el caller siga con el resto del proceso."""
    motor.dispose()
    with motor.connect().execution_options(isolation_level="AUTOCOMMIT") as autocommit_connection:
        _ejecutar_batches(autocommit_connection, contenido_sql)
    motor.dispose()
    return motor.connect()


def aplicar_migraciones(motor=None, migrations_dir: Path | None = None) -> None:
    motor = motor if motor is not None else engine
    migrations_dir = migrations_dir if migrations_dir is not None else MIGRATIONS_DIR

    connection = motor.connect()
    try:
        existe_schema_base = connection.execute(text("SELECT OBJECT_ID(N'dbo.usuarios', N'U')")).scalar()
        if existe_schema_base is None:
            raise RuntimeError(
                "No se encontro el schema base (dbo.usuarios). Corre schema_sqlserver.sql "
                "primero -- ver README.md, seccion 'Crear la base de datos y el schema'."
            )

        connection.execute(text(_CREATE_SCHEMA_MIGRATIONS))
        connection.commit()

        aplicadas = {fila[0] for fila in connection.execute(text("SELECT [version] FROM dbo.schema_migrations"))}
        if not aplicadas:
            connection.execute(text("INSERT INTO dbo.schema_migrations ([version]) VALUES ('0000_baseline')"))
            connection.commit()
            aplicadas = {"0000_baseline"}

        archivos = sorted(p for p in migrations_dir.glob("*.sql"))
        pendientes = [archivo for archivo in archivos if archivo.name not in aplicadas]

        if not pendientes:
            print("No hay migraciones pendientes.")
            return

        for archivo in pendientes:
            print(f"Aplicando {archivo.name}...")
            contenido = archivo.read_text(encoding="utf-8")

            if _contiene_alter_database(contenido):
                connection.close()
                connection = _ejecutar_archivo_alter_database(motor, contenido)
            else:
                _ejecutar_batches(connection, contenido)

            connection.execute(
                text("INSERT INTO dbo.schema_migrations ([version]) VALUES (:version)"),
                {"version": archivo.name},
            )
            connection.commit()

        print(f"{len(pendientes)} migracion(es) aplicada(s).")
    finally:
        connection.close()


class VersionAnteriorError(RuntimeError):
    """La base ya la actualizo una version mas nueva que la de esta computadora."""


MENSAJE_SERVIDOR_SIN_ACTUALIZAR = (
    "El servidor todavía no se ha actualizado y esta computadora ya tiene la versión nueva.\n\n"
    "Actualice primero el servidor y después vuelva a abrir Nexo ERP. No se perdió ninguna información."
)


def _numero(nombre: str) -> int:
    inicio = re.match(r"\d+", nombre)
    return int(inicio.group()) if inicio else 0


def _la_base_es_mas_nueva(connection, aplicadas: set[str], archivos: list[str]) -> bool:
    """La base exige un nivel mayor que el de esta app, o tiene migraciones posteriores a la ultima que esta app
    conoce. Solo cuentan las de numero MAYOR: una migracion antigua que ya no esta en la carpeta (la 0051 se borro)
    no es una version nueva, y tomarla como tal dejaria a todas las computadoras sin abrir."""
    ultima_conocida = max((_numero(nombre) for nombre in archivos), default=0)
    if ultima_conocida and any(_numero(version) > ultima_conocida for version in aplicadas):
        return True
    if connection.execute(text("SELECT OBJECT_ID(N'dbo.version_minima_app', N'U')")).scalar() is None:
        return False
    exigido = connection.execute(text("SELECT [nivel] FROM dbo.version_minima_app WHERE [id] = 1")).scalar()
    return exigido is not None and exigido > NIVEL_BASE


def verificar_migraciones_al_dia(motor=None, migrations_dir: Path | None = None) -> None:
    """Falla rapido con un mensaje claro si hay migraciones sin aplicar, en vez de dejar
    que el primer servicio que toque una columna/tabla nueva falle mas tarde de forma
    confusa (C25, llamada desde app/main.py al arrancar). A proposito solo lee, no aplica
    ni crea nada -- auto-aplicar migraciones de schema al arrancar la app de cualquier
    empleado seria peligroso en una app multi-usuario de LAN (dos instancias arrancando a
    la vez podrian competir por aplicar lo mismo, sin ningun lock entre ellas)."""
    motor = motor if motor is not None else engine
    migrations_dir = migrations_dir if migrations_dir is not None else MIGRATIONS_DIR

    with motor.connect() as connection:
        existe_schema_base = connection.execute(text("SELECT OBJECT_ID(N'dbo.usuarios', N'U')")).scalar()
        if existe_schema_base is None:
            raise RuntimeError(
                "No se encontro el schema base (dbo.usuarios). Corre schema_sqlserver.sql "
                "primero -- ver README.md, seccion 'Crear la base de datos y el schema'."
            )

        existe_tabla_migraciones = connection.execute(text("SELECT OBJECT_ID(N'dbo.schema_migrations', N'U')")).scalar()
        aplicadas: set[str] = set()
        if existe_tabla_migraciones is not None:
            aplicadas = {fila[0] for fila in connection.execute(text("SELECT [version] FROM dbo.schema_migrations"))}
        if not aplicadas:
            aplicadas = {"0000_baseline"}

        archivos = [archivo.name for archivo in sorted(migrations_dir.glob("*.sql"))]
        if _la_base_es_mas_nueva(connection, aplicadas, archivos):
            raise VersionAnteriorError(MENSAJE_ACTUALIZAR)

    pendientes = [nombre for nombre in archivos if nombre not in aplicadas]
    if pendientes:
        if config.MODO_INSTALACION == "ESTACION":  # la estacion no migra: el que falta actualizar es el servidor
            raise RuntimeError(MENSAJE_SERVIDOR_SIN_ACTUALIZAR)
        raise RuntimeError(
            "Hay migraciones de schema sin aplicar: "
            + ", ".join(pendientes)
            + ". Corre 'python -m app.db.migrar' antes de iniciar la app."
        )


if __name__ == "__main__":
    aplicar_migraciones()
