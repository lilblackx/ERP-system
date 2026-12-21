from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db.models import Categoria, Inventario
from app.services.auditoria import AuditoriaService
from app.services.db_utils import es_duplicado
from app.services.permisos import require_permiso


class CategoriaService:
    @staticmethod
    def listar(session: Session, id_usuario: int | None = None) -> list[Categoria]:
        require_permiso(session, id_usuario, "categorias", "ver")
        return session.query(Categoria).order_by(Categoria.nombre).all()

    @staticmethod
    def listar_para_filtro(session: Session, id_usuario: int | None = None) -> list[tuple[int, str]]:
        """(id, nombre) de las categorias para el filtro del catalogo de productos. Exige 'inventario'/'ver', no
        'categorias'/'ver': quien puede ver los productos (CAJERO, VENDEDOR) ya ve la categoria de cada uno, y sin
        esto su filtro quedaba vacio y cada apertura dejaba un error en el log."""
        require_permiso(session, id_usuario, "inventario", "ver")
        filas = session.query(Categoria.id_categoria, Categoria.nombre).order_by(Categoria.nombre).all()
        return [(id_categoria, nombre) for id_categoria, nombre in filas]

    @staticmethod
    def listar_con_conteo(session: Session, id_usuario: int | None = None) -> list[dict]:
        require_permiso(session, id_usuario, "categorias", "ver")
        filas = (
            session.query(Categoria, func.count(Inventario.id_producto).label("total_productos"))
            .outerjoin(Inventario, Inventario.id_categoria == Categoria.id_categoria)
            .group_by(
                Categoria.id_categoria,
                Categoria.nombre,
                Categoria.creado_por,
                Categoria.fecha_creacion,
            )
            .order_by(Categoria.nombre)
            .all()
        )
        return [{"categoria": categoria, "total_productos": total} for categoria, total in filas]

    @staticmethod
    def obtener(session: Session, id_categoria: int, id_usuario: int | None = None) -> Categoria | None:
        require_permiso(session, id_usuario, "categorias", "ver")
        return session.get(Categoria, id_categoria)

    @staticmethod
    def contar_productos(session: Session, id_categoria: int) -> int:
        return session.query(Inventario).filter(Inventario.id_categoria == id_categoria).count()

    @staticmethod
    def _confirmar(session: Session, nombre: str | None) -> None:
        try:
            session.commit()
        except IntegrityError as e:
            session.rollback()
            if es_duplicado(e, "UQ_categorias_nombre"):
                raise ValueError(f"Ya existe una categoría llamada '{nombre}'") from e
            raise

    @staticmethod
    def crear(session: Session, **datos) -> Categoria:
        require_permiso(session, datos.get("creado_por"), "categorias", "crear")
        if datos.get("nombre"):
            datos["nombre"] = datos["nombre"].strip()
        categoria = Categoria(**datos)
        session.add(categoria)
        CategoriaService._confirmar(session, datos.get("nombre"))
        session.refresh(categoria)

        AuditoriaService.registrar_evento(
            session,
            id_usuario=categoria.creado_por,
            accion="CREAR_CATEGORIA",
            modulo="INVENTARIO",
            detalle={
                "id_categoria": categoria.id_categoria,
                "nombre": categoria.nombre,
            },
        )
        return categoria

    @staticmethod
    def actualizar(session: Session, id_categoria: int, id_usuario: int | None = None, **datos) -> Categoria:
        require_permiso(session, id_usuario, "categorias", "editar")
        categoria = session.get(Categoria, id_categoria)
        if categoria is None:
            raise ValueError("Categoria no encontrada")
        if datos.get("nombre"):
            datos["nombre"] = datos["nombre"].strip()
        for campo, valor in datos.items():
            setattr(categoria, campo, valor)
        CategoriaService._confirmar(session, datos.get("nombre"))
        session.refresh(categoria)

        AuditoriaService.registrar_evento(
            session,
            id_usuario=id_usuario,
            accion="ACTUALIZAR_CATEGORIA",
            modulo="INVENTARIO",
            detalle={
                "id_categoria": categoria.id_categoria,
                "campos": list(datos.keys()),
            },
        )
        return categoria

    @staticmethod
    def eliminar(session: Session, id_categoria: int, id_usuario: int | None = None) -> None:
        require_permiso(session, id_usuario, "categorias", "eliminar")
        categoria = session.get(Categoria, id_categoria)
        if categoria is None:
            return
        if CategoriaService.contar_productos(session, id_categoria) > 0:
            raise ValueError("No se puede eliminar: existen productos asociados a la categoria")
        detalle = {"id_categoria": categoria.id_categoria, "nombre": categoria.nombre}
        session.delete(categoria)
        session.commit()

        AuditoriaService.registrar_evento(
            session,
            id_usuario=id_usuario,
            accion="ELIMINAR_CATEGORIA",
            modulo="INVENTARIO",
            detalle=detalle,
        )
