"""API de la app movil de vendedores: una capa fina sobre los servicios de `app/services`.

IMPORTANTE: los endpoints y sus dependencias son `def`, NO `async def`. Los servicios usan SQLAlchemy y pyodbc
sincronos: FastAPI corre un `def` en un pool de hilos, pero un `async def` corre en el hilo del bucle de eventos, y
una sola consulta lenta (o un lock de SQL Server) congelaria la API entera para todos los vendedores.
`tests/api/test_api_movil.py` falla si algun endpoint se vuelve `async def`.
"""

import hashlib
import os
import re
from contextlib import contextmanager
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Annotated, Literal

import jwt
from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import text, update

from app.api.factura_pdf import PdfNoDisponibleError, pdf_factura
from app.api.limite import LimiteDeSolicitudes
from app.config import desproteger_clave
from app.db.models import Cliente, FacturaVenta, Inventario, ProductoPrecio, Usuario, Vendedor
from app.db.session import SessionLocal
from app.services.alcance_vendedor import vendedor_propio
from app.services.auditoria import AuditoriaService
from app.services.auth import CuentaBloqueadaError, authenticate
from app.services.cuenta_cliente import cartera_vencida, cuenta_de_cliente
from app.services.licencia import LicenciaSoloLecturaError
from app.services.pedidos import PedidoService, PedidoYaEnviadoError
from app.services.permisos import PermisoDenegadoError, require_permiso
from app.services.recuperacion_acceso import CodigoInvalidoError, RecuperacionAccesoService
from app.services.reportes_vendedor import ReporteVendedorService
from app.services.reservas_stock import reservado_por_producto
from app.services.ventas import VentaService


def _version(texto: str | None) -> tuple[int, ...]:
    partes = [int(parte) for parte in re.findall(r"\d+", texto or "")[:3]]
    return tuple(partes + [0] * (3 - len(partes)))


def _version_soportada(request: Request, x_app_version: Annotated[str | None, Header()] = None) -> None:
    """Con `API_MOVIL_VERSION_MINIMA` puesta, las apps anteriores (o que no dicen su version) reciben un 426 con el
    motivo, que todas muestran tal cual. Sin ella no se exige nada."""
    minima = os.getenv("API_MOVIL_VERSION_MINIMA", "").strip()
    if minima and request.url.path != "/api/movil/estado" and _version(x_app_version) < _version(minima):
        raise HTTPException(426, f"Actualice la aplicación: esta versión ya no es compatible (mínima {minima}).")


# La documentacion interactiva describe toda la API a quien llegue a ella: solo se publica pidiendolo (desarrollo).
_DOCS = os.getenv("API_MOVIL_DOCS") == "1"
app = FastAPI(
    title="NexoERP - App móvil",
    version="1.0.0",
    docs_url="/docs" if _DOCS else None,
    redoc_url=None,
    openapi_url="/openapi.json" if _DOCS else None,
    dependencies=[Depends(_version_soportada)],
)
security = HTTPBearer(auto_error=False)
TOKEN_TTL = timedelta(hours=12)

# Limites por cliente (IP) y, en recuperar clave, por usuario. Detras de un proxy (Tailscale Serve) todas las
# solicitudes llegan desde 127.0.0.1: por eso los topes por IP son holgados y el que protege a cada usuario es el
# de `usuario`. Se pueden ajustar con la variable de entorno sin tocar el codigo.
_VENTANA_SEG = 15 * 60
_limite_login = LimiteDeSolicitudes(int(os.getenv("API_MOVIL_MAX_LOGIN", "60")), _VENTANA_SEG)
_limite_recuperar_ip = LimiteDeSolicitudes(int(os.getenv("API_MOVIL_MAX_RECUPERAR_IP", "30")), _VENTANA_SEG)
_limite_recuperar_usuario = LimiteDeSolicitudes(int(os.getenv("API_MOVIL_MAX_RECUPERAR_USUARIO", "5")), _VENTANA_SEG)


MAX_LINEAS_PEDIDO = 200


class ItemPedido(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id_producto: int = Field(gt=0)
    cantidad: Decimal = Field(gt=0)
    # Que precio quiere el vendedor (PedidoService.NIVELES_PRECIO). Con uno de la lista el servidor pone el precio y
    # `precio_unitario` se ignora; con "libre" es obligatorio. Sin el campo (versiones viejas de la app): precio_1.
    nivel_precio: Literal["precio_1", "precio_2", "precio_3", "libre"] = "precio_1"
    precio_unitario: Decimal | None = Field(default=None, gt=0)
    tipo_venta: str = "unidad"

    @model_validator(mode="after")
    def _precio_libre_con_monto(self):
        if self.nivel_precio == "libre" and self.precio_unitario is None:
            raise ValueError("Un precio libre requiere precio_unitario")
        return self

    descripcion: str | None = Field(default=None, max_length=255)


class PedidoCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id_cliente: int = Field(gt=0)
    id_vendedor: int | None = None
    condicion_pago: str = "contado"
    observaciones: str | None = Field(default=None, max_length=255)
    id_cliente_local: str = Field(min_length=1, max_length=64)
    items: list[ItemPedido] = Field(min_length=1, max_length=MAX_LINEAS_PEDIDO)


class LoginRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    usuario: str = Field(min_length=1, max_length=50)
    clave: str = Field(min_length=1, max_length=72)


class PedidoAnular(BaseModel):
    model_config = ConfigDict(extra="forbid")

    motivo: str | None = Field(default=None, max_length=255)


class RecuperarClaveSolicitar(BaseModel):
    model_config = ConfigDict(extra="forbid")

    usuario: str = Field(min_length=1, max_length=50)


class RecuperarClaveVerificar(BaseModel):
    model_config = ConfigDict(extra="forbid")

    usuario: str = Field(min_length=1, max_length=50)
    codigo: str = Field(min_length=1, max_length=10)
    nueva_clave: str = Field(min_length=1, max_length=72)


def _secret() -> str:
    secret = os.getenv("APP_MOVIL_SECRET", "") or desproteger_clave(os.getenv("APP_MOVIL_SECRET_DPAPI", ""))
    if len(secret) < 32:
        raise HTTPException(500, "APP_MOVIL_SECRET debe configurarse con al menos 32 caracteres")
    return secret


def _huella_de_clave(clave: str | None) -> str:
    """Resumen corto de la clave guardada (su hash bcrypt, no la clave). Va dentro del token: al cambiar la clave el
    resumen cambia y los tokens ya emitidos dejan de servir."""
    return hashlib.sha256((clave or "").encode("utf-8")).hexdigest()[:16]


def _token(usuario: Usuario) -> str:
    now = datetime.now(UTC)
    claims = {
        "sub": str(usuario.id_usuario),
        "pv": _huella_de_clave(usuario.clave),
        "sv": usuario.sesion_movil,
        "iat": now,
        "exp": now + TOKEN_TTL,
    }
    return jwt.encode(claims, _secret(), algorithm="HS256")


def _ip(request: Request) -> str:
    return request.client.host if request.client else "desconocida"


def _limitar(limite: LimiteDeSolicitudes, clave: str) -> None:
    if not limite.permitir(clave):
        raise HTTPException(429, "Demasiadas solicitudes. Intente de nuevo en unos minutos.")


def _decimal(value) -> str | None:
    return str(value) if value is not None else None


def _datetime(value) -> str | None:
    return value.isoformat() if value is not None else None


@contextmanager
def _session():
    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()


def _current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(security),
) -> int:
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise HTTPException(401, "Autenticación requerida")
    try:
        payload = jwt.decode(
            credentials.credentials,
            _secret(),
            algorithms=["HS256"],
            options={"require": ["exp", "iat", "sub", "pv", "sv"]},
        )
        user_id = int(payload["sub"])
        huella = str(payload["pv"])
        sesion = int(payload["sv"])
    except (jwt.PyJWTError, KeyError, ValueError, TypeError):
        raise HTTPException(401, "Sesión inválida o expirada") from None
    with _session() as session:
        usuario = session.get(Usuario, user_id)
        if usuario is None or usuario.estado != "ACTIVO" or usuario.bloqueado_desde is not None:
            raise HTTPException(401, "Usuario inactivo o bloqueado")
        if huella != _huella_de_clave(usuario.clave) or sesion != usuario.sesion_movil:
            raise HTTPException(401, "Sesión inválida o expirada")
    return user_id


def _error(exc: Exception) -> HTTPException:
    if isinstance(exc, PermisoDenegadoError):
        return HTTPException(403, str(exc))
    if isinstance(exc, PedidoYaEnviadoError):
        return HTTPException(409, str(exc))
    if isinstance(exc, ValueError | KeyError):
        return HTTPException(400, str(exc))
    return HTTPException(500, "No se pudo completar la operación")


def _serializar_cliente(cliente: Cliente) -> dict:
    return {
        "id_cliente": cliente.id_cliente,
        "codigo": cliente.codigo_cliente,
        "nombre": cliente.nombre_razon_social,
        "identificacion": cliente.identificacion_cliente,
        "telefono": cliente.telefono,
        "direccion": cliente.direccion,
        "condicion_credito": cliente.dias_credito or 0,
        "limite_credito": _decimal(cliente.limite_credito),
    }


def _serializar_producto(producto: Inventario, precios: dict[int, ProductoPrecio]) -> dict:
    precio = precios.get(producto.id_producto)
    return {
        "id_producto": producto.id_producto,
        "codigo": producto.cod_producto,
        "nombre": producto.nombre_producto,
        "descripcion": producto.descripcion_producto,
        "categoria": producto.categoria.nombre if producto.categoria else None,
        "stock_unidades": _decimal(producto.cantidad_unidad),
        "cajas": _decimal(producto.cantidad_caja_total),
        "unidades_por_caja": _decimal(producto.cantidad_caja),
        "precio_1": _decimal(precio.precio_1) if precio else None,
        "precio_2": _decimal(precio.precio_2) if precio else None,
        "precio_3": _decimal(precio.precio_3) if precio else None,
    }


def _serializar_pedido(datos: dict) -> dict:
    return {
        "id": datos["id_pedido"],
        "numero": datos["numero_pedido"],
        "estado": datos["estado"],
        "cliente": {"id": datos["id_cliente"], "nombre": datos["cliente"]},
        "vendedor": {"id": datos["id_vendedor"], "nombre": datos["vendedor"]},
        "condicion_pago": datos["condicion_pago"],
        "observaciones": datos["observaciones"],
        "motivo": datos["motivo"],
        "fecha_creacion": _datetime(datos["fecha_creacion"]),
        "total": _decimal(datos["total"]),
        "id_factura": datos["id_factura"],
        "lineas": [
            {
                "id_producto": linea["id_producto"],
                "nombre": linea["nombre"],
                "cantidad": _decimal(linea["cantidad"]),
                "tipo_venta": linea["tipo_venta"],
                "precio_unitario": _decimal(linea["precio_unitario"]),
                "subtotal": _decimal(linea["subtotal"]),
            }
            for linea in datos["lineas"]
        ],
    }


def _serializar_factura(factura: FacturaVenta) -> dict:
    return {
        "id": factura.id_factura,
        "numero": factura.numero_factura,
        "numero_control": factura.numero_control,
        "estado": getattr(factura, "estado_visual", factura.estado_factura),
        "cliente": factura.cliente.nombre_razon_social if factura.cliente else None,
        "vendedor": factura.vendedor.nombre_vendedor if factura.vendedor else None,
        "fecha_emision": _datetime(factura.fecha_emision),
        "condicion_pago": factura.condicion_pago,
        "total": _decimal(factura.total_a_cobrar if hasattr(factura, "total_a_cobrar") else factura.total_venta),
        "observaciones": factura.observaciones_factura,
    }


def _disponible(producto: Inventario, reservado: Decimal) -> str:
    """Unidades que de verdad se pueden pedir: ni las apartadas por otros pedidos ni las del stock minimo (crear el
    pedido las rechaza, ver PedidoService.crear_pedido)."""
    libre = (producto.cantidad_unidad or Decimal("0")) - reservado - (producto.cantidad_minima or Decimal("0"))
    return str(max(libre, Decimal("0")))


@app.get("/api/movil/estado")
def estado():
    """Para vigilar la API: responde sin sesion, y 503 si no puede abrir la base."""
    try:
        with _session() as session:
            session.execute(text("SELECT 1"))
    except Exception as exc:
        raise HTTPException(503, "El servidor no puede abrir la base de datos") from exc
    return {"estado": "ok", "version_minima": os.getenv("API_MOVIL_VERSION_MINIMA", "").strip() or None}


@app.post("/api/movil/login")
def login(datos: LoginRequest, request: Request):
    _limitar(_limite_login, _ip(request))
    with _session() as session:
        try:
            usuario = authenticate(session, datos.usuario, datos.clave, "LOGIN_MOVIL", "LOGIN_MOVIL_FALLIDO")
        except CuentaBloqueadaError as exc:
            raise HTTPException(423, str(exc)) from exc
        if usuario is None:
            raise HTTPException(401, "Usuario o clave incorrectos")
        rol = usuario.rol.nombre if usuario.rol else None
        vendedor = session.get(Vendedor, usuario.id_vendedor_usuario) if usuario.id_vendedor_usuario else None
        return {
            "token": _token(usuario),
            "usuario": {
                "id": usuario.id_usuario,
                "nombre": " ".join(filter(None, [usuario.nombre, usuario.apellido])) or usuario.nombre_usuario,
                "usuario": usuario.nombre_usuario,
                "rol": rol,
                "vendedor": {"id": vendedor.id_vendedor, "nombre": vendedor.nombre_vendedor} if vendedor else None,
            },
        }


@app.post("/api/movil/logout", status_code=204)
def logout(usuario_id: Annotated[int, Depends(_current_user)]):
    """Cierra la sesion en el servidor: el token que hizo la llamada y los demas emitidos antes dejan de servir."""
    with _session() as session:
        session.execute(
            update(Usuario).where(Usuario.id_usuario == usuario_id).values(sesion_movil=Usuario.sesion_movil + 1)
        )
        session.commit()
        AuditoriaService.registrar_evento(
            session, id_usuario=usuario_id, accion="LOGOUT_MOVIL", modulo="AUTH", detalle="Cierre de sesion movil"
        )
    return Response(status_code=204)


@app.get("/api/movil/perfil")
def perfil(usuario_id: Annotated[int, Depends(_current_user)]):
    with _session() as session:
        usuario = session.get(Usuario, usuario_id)
        rol = usuario.rol.nombre if usuario and usuario.rol else None
        vendedor = (
            session.get(Vendedor, usuario.id_vendedor_usuario) if usuario and usuario.id_vendedor_usuario else None
        )
        return {
            "id": usuario_id,
            "nombre": " ".join(filter(None, [usuario.nombre, usuario.apellido])) if usuario else "",
            "usuario": usuario.nombre_usuario if usuario else "",
            "rol": rol,
            "vendedor": {"id": vendedor.id_vendedor, "nombre": vendedor.nombre_vendedor} if vendedor else None,
        }


@app.get("/api/movil/clientes")
def clientes(
    usuario_id: Annotated[int, Depends(_current_user)],
    buscar: str | None = Query(default=None, max_length=100),
    pagina: int = Query(default=1, ge=1),
    por_pagina: int = Query(default=30, ge=1, le=100),
):
    from app.services.clientes import list_clientes

    with _session() as session:
        try:
            resultado = list_clientes(
                session,
                texto_busqueda=buscar,
                estado_cliente="ACTIVO",
                pagina=pagina,
                por_pagina=por_pagina,
                id_usuario=usuario_id,
            )
        except (PermisoDenegadoError, ValueError) as exc:
            raise _error(exc) from exc
        return {
            "items": [_serializar_cliente(cliente) for cliente in resultado["items"]],
            "total": resultado["total"],
            "pagina": resultado["pagina"],
            "total_paginas": resultado["total_paginas"],
        }


@app.get("/api/movil/clientes/{id_cliente}")
def cuenta_cliente(id_cliente: int, usuario_id: Annotated[int, Depends(_current_user)]):
    """Ficha del cliente con sus facturas abiertas: lo que la oficina va a mirar al facturarle."""
    with _session() as session:
        try:
            datos = cuenta_de_cliente(session, id_cliente, usuario_id)
        except (PermisoDenegadoError, ValueError) as exc:
            raise _error(exc) from exc
        cliente = _serializar_cliente(datos.pop("cliente"))
        return {"cliente": cliente, **_json_reporte(datos)}


@app.get("/api/movil/resumen")
def resumen(usuario_id: Annotated[int, Depends(_current_user)]):
    """Como va el mes del vendedor, para la primera pantalla."""
    hoy = date.today()
    desde = hoy.replace(day=1)
    with _session() as session:
        try:
            ventas = ReporteVendedorService.ventas(session, usuario_id, desde, hoy)
            comisiones = ReporteVendedorService.comisiones(session, usuario_id, desde, hoy)
        except (PermisoDenegadoError, ValueError) as exc:
            raise _error(exc) from exc
        vencidas, total_vencido = cartera_vencida(session, vendedor_propio(session, usuario_id))
        return _json_reporte(
            {
                "ventas_mes": ventas["total"],
                "facturas_mes": ventas["facturas"],
                "comision_mes": comisiones["total"],
                "comision_por_cobrar": comisiones["saldo_por_cobrar"],
                "vencidas_cantidad": vencidas,
                "vencidas_total": total_vencido,
            }
        )


@app.get("/api/movil/inventario")
def inventario(
    usuario_id: Annotated[int, Depends(_current_user)],
    buscar: str | None = Query(default=None, max_length=100),
    solo_con_stock: bool = False,
    pagina: int = Query(default=1, ge=1),
    por_pagina: int = Query(default=30, ge=1, le=100),
):
    from app.services.inventario import ProductoService

    with _session() as session:
        try:
            require_permiso(session, usuario_id, "inventario", "ver")
            resultado = ProductoService.buscar(
                session,
                texto=buscar,
                solo_con_stock=solo_con_stock,
                solo_activos=True,
                pagina=pagina,
                por_pagina=por_pagina,
                id_usuario=usuario_id,
            )
            ids = [producto.id_producto for producto in resultado["items"]]
            precios = {
                precio.id_producto: precio
                for precio in session.query(ProductoPrecio).filter(ProductoPrecio.id_producto.in_(ids)).all()
            }
            reservado = reservado_por_producto(session, ids)
            items = []
            for producto in resultado["items"]:
                item = _serializar_producto(producto, precios)
                reservado_unidades = reservado.get(producto.id_producto, Decimal("0"))
                item["reservado_unidades"] = str(reservado_unidades)
                item["disponible_unidades"] = _disponible(producto, reservado_unidades)
                items.append(item)
            return {
                "items": items,
                "total": resultado["total"],
                "pagina": resultado["pagina"],
                "total_paginas": resultado["total_paginas"],
            }
        except (PermisoDenegadoError, ValueError) as exc:
            raise _error(exc) from exc


@app.get("/api/movil/inventario/{id_producto}")
def producto(id_producto: int, usuario_id: Annotated[int, Depends(_current_user)]):
    from app.services.inventario import PrecioService, ProductoService

    with _session() as session:
        try:
            producto = ProductoService.obtener(session, id_producto, usuario_id)
            if producto is None:
                raise HTTPException(404, "Producto no encontrado")
            precio = PrecioService.obtener_precio(session, id_producto, usuario_id)
            data = _serializar_producto(producto, {id_producto: precio} if precio else {})
            reservado = reservado_por_producto(session, [id_producto])[id_producto]
            data["reservado_unidades"] = str(reservado)
            data["disponible_unidades"] = _disponible(producto, reservado)
            return data
        except (PermisoDenegadoError, ValueError) as exc:
            raise _error(exc) from exc


@app.get("/api/movil/tasa")
def tasa(usuario_id: Annotated[int, Depends(_current_user)]):
    from app.services.tasas import TasaService

    with _session() as session:
        try:
            actual = TasaService.obtener_tasa_actual(session, usuario_id)
        except (PermisoDenegadoError, ValueError) as exc:
            raise _error(exc) from exc
        if actual is None:
            raise HTTPException(404, "Aún no hay una tasa registrada")
        return {
            "fecha": _datetime(actual["fecha_tasa"]),
            "bcv": _decimal(actual["tasa_bcv"]),
            "paralelo": _decimal(actual["tasa_paralelo"]),
        }


@app.get("/api/movil/pedidos")
def pedidos(
    usuario_id: Annotated[int, Depends(_current_user)],
    estado: str | None = None,
    pagina: int = Query(default=1, ge=1),
    por_pagina: int = Query(default=20, ge=1, le=100),
):
    with _session() as session:
        try:
            resultado = PedidoService.listar_pedidos(
                session,
                id_usuario=usuario_id,
                estado=estado,
                pagina=pagina,
                por_pagina=por_pagina,
            )
            # `listar_pedidos` ya filtro por permiso y por vendedor, y trajo lineas, cliente y vendedor: se arma todo
            # con una consulta de productos para la pagina entera, no dos consultas por pedido.
            items = [_serializar_pedido(datos) for datos in PedidoService.detalles_de(session, resultado["items"])]
            return {
                "items": items,
                "total": resultado["total"],
                "pagina": resultado["pagina"],
                "total_paginas": resultado["total_paginas"],
            }
        except (PermisoDenegadoError, ValueError) as exc:
            raise _error(exc) from exc


@app.get("/api/movil/pedidos/{id_pedido}")
def pedido(id_pedido: int, usuario_id: Annotated[int, Depends(_current_user)]):
    with _session() as session:
        try:
            return _serializar_pedido(PedidoService.detalle_pedido(session, id_pedido, usuario_id))
        except (PermisoDenegadoError, ValueError) as exc:
            raise _error(exc) from exc


@app.post("/api/movil/pedidos", status_code=201)
def crear_pedido(datos: PedidoCreate, usuario_id: Annotated[int, Depends(_current_user)]):
    with _session() as session:
        try:
            pedido = PedidoService.crear_pedido(
                session,
                id_usuario=usuario_id,
                id_cliente=datos.id_cliente,
                id_vendedor=datos.id_vendedor,
                condicion_pago=datos.condicion_pago,
                observaciones=datos.observaciones,
                id_cliente_local=datos.id_cliente_local,
                items=[item.model_dump() for item in datos.items],
            )
            return _serializar_pedido(PedidoService.detalle_pedido(session, pedido.id_pedido, usuario_id))
        except (PermisoDenegadoError, ValueError) as exc:
            session.rollback()
            raise _error(exc) from exc


@app.post("/api/movil/pedidos/{id_pedido}/anular")
def anular_pedido(
    id_pedido: int,
    datos: PedidoAnular,
    usuario_id: Annotated[int, Depends(_current_user)],
):
    with _session() as session:
        try:
            PedidoService.anular_pedido(session, id_pedido, usuario_id, motivo=datos.motivo)
            return _serializar_pedido(PedidoService.detalle_pedido(session, id_pedido, usuario_id))
        except (PermisoDenegadoError, ValueError) as exc:
            session.rollback()
            raise _error(exc) from exc


@app.post("/api/movil/recuperar-clave/solicitar")
def solicitar_recuperar_clave(datos: RecuperarClaveSolicitar, request: Request):
    _limitar(_limite_recuperar_ip, _ip(request))
    _limitar(_limite_recuperar_usuario, f"solicitar:{datos.usuario.strip().lower()}")
    with _session() as session:
        try:
            mensaje = RecuperacionAccesoService.solicitar_codigo_recuperacion(session, datos.usuario)
            return {"mensaje": mensaje}
        except Exception as exc:
            raise HTTPException(500, "No se pudo enviar el código. Intente nuevamente más tarde.") from exc


@app.post("/api/movil/recuperar-clave/verificar")
def verificar_recuperar_clave(datos: RecuperarClaveVerificar, request: Request):
    _limitar(_limite_recuperar_ip, _ip(request))
    with _session() as session:
        try:
            RecuperacionAccesoService.verificar_codigo_y_cambiar_clave(
                session, datos.usuario, datos.codigo, datos.nueva_clave
            )
            return {"mensaje": "Clave actualizada. Ya puede iniciar sesión con la nueva clave."}
        except CodigoInvalidoError as exc:
            # Un solo mensaje: los detalles ("no hay codigo pendiente", "se agotaron los intentos") solo existen para
            # un usuario real y revelarian cuales lo son.
            raise HTTPException(400, "El código es incorrecto o venció. Solicite uno nuevo si no le sirve.") from exc
        except ValueError as exc:
            raise _error(exc) from exc
        except Exception as exc:
            raise HTTPException(500, "No se pudo completar la operación") from exc


@app.get("/api/movil/facturas")
def facturas(
    usuario_id: Annotated[int, Depends(_current_user)],
    buscar: str | None = Query(default=None, max_length=100),
    pagina: int = Query(default=1, ge=1),
    por_pagina: int = Query(default=20, ge=1, le=100),
):
    with _session() as session:
        try:
            resultado = VentaService.listar_facturas(
                session,
                texto_busqueda=buscar,
                pagina=pagina,
                por_pagina=por_pagina,
                id_usuario=usuario_id,
            )
            return {
                "items": [_serializar_factura(factura) for factura in resultado["items"]],
                "total": resultado["total"],
                "pagina": resultado["pagina"],
                "total_paginas": resultado["total_paginas"],
            }
        except (PermisoDenegadoError, ValueError) as exc:
            raise _error(exc) from exc


@app.get("/api/movil/facturas/{id_factura}")
def factura(id_factura: int, usuario_id: Annotated[int, Depends(_current_user)]):
    with _session() as session:
        try:
            datos = VentaService.obtener_factura(session, id_factura, usuario_id)
            factura_obj = datos["factura"]
            base = _serializar_factura(factura_obj)
            base["total"] = _decimal(factura_obj.total_a_cobrar)
            anulada = factura_obj.estado_factura == "ANULADA"
            return {
                **base,
                "subtotal": _decimal(factura_obj.total_venta),
                "descuento": _decimal(factura_obj.monto_descuento),
                "iva": _decimal(factura_obj.monto_iva),
                "saldo_pendiente": "0.00" if anulada else _decimal(datos["saldo_pendiente"]),
                "tasa_bcv": _decimal(factura_obj.tasa.tasa_bcv) if factura_obj.tasa else None,
                "detalles": [
                    {
                        "id_producto": detalle.id_producto_factura,
                        "nombre": detalle.producto.nombre_producto if detalle.producto else detalle.descripcion,
                        "cantidad": _decimal(detalle.cantidad_producto),
                        "tipo_venta": detalle.tipo_venta,
                        "precio_unitario": _decimal(detalle.precio_unitario),
                        "subtotal": str(
                            (Decimal(detalle.cantidad_producto) * Decimal(detalle.precio_unitario)).quantize(
                                Decimal("0.01")
                            )
                        ),
                    }
                    for detalle in datos["detalles"]
                ],
                "pagos": [
                    {
                        "metodo": pago.metodo_pago,
                        "monto": _decimal(pago.monto),
                        "referencia": pago.referencia,
                    }
                    for pago in datos["pagos"]
                ],
            }
        except (PermisoDenegadoError, ValueError) as exc:
            raise _error(exc) from exc


@app.get("/api/movil/facturas/{id_factura}/pdf")
def factura_pdf(id_factura: int, usuario_id: Annotated[int, Depends(_current_user)]):
    """La factura en PDF, el mismo documento que exporta la caja. El vendedor la ve, la comparte o la guarda."""
    with _session() as session:
        try:
            numero, contenido = pdf_factura(session, id_factura, usuario_id)
        except PdfNoDisponibleError as exc:
            raise HTTPException(503, str(exc)) from exc
        except (PermisoDenegadoError, ValueError) as exc:
            raise _error(exc) from exc
    nombre = re.sub(r"[^A-Za-z0-9_-]", "_", numero or f"factura-{id_factura}")
    return Response(
        content=contenido,
        media_type="application/pdf",
        headers={"Content-Disposition": f'inline; filename="{nombre}.pdf"', "Cache-Control": "no-store"},
    )


def _json_reporte(valor):
    """Decimales como texto (igual que el resto de la API, sin perder centavos) y fechas en ISO."""
    if isinstance(valor, dict):
        return {clave: _json_reporte(dato) for clave, dato in valor.items()}
    if isinstance(valor, list):
        return [_json_reporte(dato) for dato in valor]
    if isinstance(valor, Decimal):
        return str(valor)
    if isinstance(valor, date | datetime):
        return valor.isoformat()
    return valor


def _rango_reporte(desde: date | None, hasta: date | None) -> tuple[date, date]:
    """Por omision, el mes en curso hasta hoy. Un rango de mas de un año se rechaza: el celular no lo necesita y
    acota el costo de la consulta."""
    hoy = date.today()
    hasta = hasta or hoy
    desde = desde or hasta.replace(day=1)
    if (hasta - desde).days > 366:
        raise HTTPException(400, "El rango no puede superar un año")
    return desde, hasta


@app.get("/api/movil/reportes/ventas")
def reporte_ventas(
    usuario_id: Annotated[int, Depends(_current_user)],
    desde: date | None = None,
    hasta: date | None = None,
):
    desde, hasta = _rango_reporte(desde, hasta)
    with _session() as session:
        try:
            return _json_reporte(ReporteVendedorService.ventas(session, usuario_id, desde, hasta))
        except (PermisoDenegadoError, ValueError) as exc:
            raise _error(exc) from exc


@app.get("/api/movil/reportes/comisiones")
def reporte_comisiones(
    usuario_id: Annotated[int, Depends(_current_user)],
    desde: date | None = None,
    hasta: date | None = None,
):
    desde, hasta = _rango_reporte(desde, hasta)
    with _session() as session:
        try:
            return _json_reporte(ReporteVendedorService.comisiones(session, usuario_id, desde, hasta))
        except (PermisoDenegadoError, ValueError) as exc:
            raise _error(exc) from exc


@app.exception_handler(LicenciaSoloLecturaError)
def licencia_solo_lectura(_, exc: LicenciaSoloLecturaError):
    """Sin licencia vigente la base queda en solo lectura (instalar_gate): el celular puede consultar, pero un pedido
    o una anulacion se rechazan. Se devuelve el motivo para que el vendedor no vea un 'error interno' sin
    explicacion."""
    motivo = str(exc).rstrip(". ")
    return JSONResponse(
        status_code=403,
        content={"detail": f"El ERP está en modo solo lectura: {motivo}. Avise a la oficina."},
    )


_NOMBRES_CAMPO = {"items": "productos", "precio_unitario": "precio", "clave": "clave", "id_cliente": "cliente"}


def _campo_invalido(error: dict) -> str:
    """("body", "items", 0, "cantidad") -> "producto 1: cantidad"."""
    ruta = [parte for parte in error.get("loc", ()) if parte not in ("body", "query", "path", "header")]
    if ruta[:1] == ["items"] and len(ruta) > 2:
        return f"producto {ruta[1] + 1}: {_NOMBRES_CAMPO.get(ruta[2], ruta[2])}"
    return _NOMBRES_CAMPO.get(ruta[-1], str(ruta[-1])) if ruta else "formato de la solicitud"


@app.exception_handler(RequestValidationError)
def datos_no_validos(_, exc: RequestValidationError):
    """La app muestra `detail` tal cual: tiene que ser una frase, no la lista de errores de pydantic."""
    errores = exc.errors()
    if any(e.get("type") == "too_long" and e.get("loc", ())[-1] == "items" for e in errores):
        mensaje = f"Un pedido admite hasta {MAX_LINEAS_PEDIDO} productos."
    else:
        mensaje = f"Revise estos datos: {', '.join(dict.fromkeys(_campo_invalido(e) for e in errores))}."
    return JSONResponse(status_code=422, content={"detail": mensaje})


@app.exception_handler(Exception)
def unexpected_error(_, exc: Exception):
    import logging

    logging.getLogger(__name__).exception("Error en API móvil", exc_info=exc)
    return JSONResponse(status_code=500, content={"detail": "Error interno del servidor"})
