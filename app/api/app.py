"""API de la app movil de vendedores: una capa fina sobre los servicios de `app/services`.

IMPORTANTE: los endpoints y sus dependencias son `def`, NO `async def`. Los servicios usan SQLAlchemy y pyodbc
sincronos: FastAPI corre un `def` en un pool de hilos, pero un `async def` corre en el hilo del bucle de eventos, y
una sola consulta lenta (o un lock de SQL Server) congelaria la API entera para todos los vendedores.
`tests/api/test_api_movil.py` falla si algun endpoint se vuelve `async def`.
"""

import hashlib
import os
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Annotated

import jwt
from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, ConfigDict, Field

from app.api.limite import LimiteDeSolicitudes
from app.config import desproteger_clave
from app.db.models import Cliente, FacturaVenta, Inventario, ProductoPrecio, Usuario, Vendedor
from app.db.session import SessionLocal
from app.services.auth import CuentaBloqueadaError, authenticate
from app.services.pedidos import PedidoService
from app.services.permisos import PermisoDenegadoError, require_permiso
from app.services.recuperacion_acceso import RecuperacionAccesoService
from app.services.reservas_stock import reservado_por_producto
from app.services.ventas import VentaService

app = FastAPI(title="NexoERP - App móvil", version="1.0.0")
security = HTTPBearer(auto_error=False)
TOKEN_TTL = timedelta(hours=12)

# Limites por cliente (IP) y, en recuperar clave, por usuario. Detras de un proxy (Tailscale Serve) todas las
# solicitudes llegan desde 127.0.0.1: por eso los topes por IP son holgados y el que protege a cada usuario es el
# de `usuario`. Se pueden ajustar con la variable de entorno sin tocar el codigo.
_VENTANA_SEG = 15 * 60
_limite_login = LimiteDeSolicitudes(int(os.getenv("API_MOVIL_MAX_LOGIN", "60")), _VENTANA_SEG)
_limite_recuperar_ip = LimiteDeSolicitudes(int(os.getenv("API_MOVIL_MAX_RECUPERAR_IP", "30")), _VENTANA_SEG)
_limite_recuperar_usuario = LimiteDeSolicitudes(int(os.getenv("API_MOVIL_MAX_RECUPERAR_USUARIO", "5")), _VENTANA_SEG)


class ItemPedido(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id_producto: int = Field(gt=0)
    cantidad: Decimal = Field(gt=0)
    # Se ignora: el precio de un vendedor lo fija el servidor con la lista (PedidoService.crear_pedido). Se sigue
    # aceptando para no romper las versiones de la app que aun lo mandan.
    precio_unitario: Decimal | None = Field(default=None, gt=0)
    tipo_venta: str = "unidad"
    descripcion: str | None = Field(default=None, max_length=255)


class PedidoCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id_cliente: int = Field(gt=0)
    id_vendedor: int | None = None
    condicion_pago: str = "contado"
    observaciones: str | None = Field(default=None, max_length=255)
    id_cliente_local: str = Field(min_length=1, max_length=64)
    items: list[ItemPedido] = Field(min_length=1)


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
            options={"require": ["exp", "iat", "sub", "pv"]},
        )
        user_id = int(payload["sub"])
        huella = str(payload["pv"])
    except (jwt.PyJWTError, KeyError, ValueError):
        raise HTTPException(401, "Sesión inválida o expirada") from None
    with _session() as session:
        usuario = session.get(Usuario, user_id)
        if usuario is None or usuario.estado != "ACTIVO" or usuario.bloqueado_desde is not None:
            raise HTTPException(401, "Usuario inactivo o bloqueado")
        if huella != _huella_de_clave(usuario.clave):
            raise HTTPException(401, "Sesión inválida o expirada")
    return user_id


def _error(exc: Exception) -> HTTPException:
    if isinstance(exc, PermisoDenegadoError):
        return HTTPException(403, str(exc))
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
                item["disponible_unidades"] = str((producto.cantidad_unidad or Decimal("0")) - reservado_unidades)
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
            data["disponible_unidades"] = str((producto.cantidad_unidad or Decimal("0")) - reservado)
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
            items = []
            for pedido in resultado["items"]:
                try:
                    items.append(
                        _serializar_pedido(PedidoService.detalle_pedido(session, pedido.id_pedido, usuario_id))
                    )
                except (PermisoDenegadoError, ValueError):
                    continue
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
            return {
                **base,
                "detalles": [
                    {
                        "id_producto": detalle.id_producto_factura,
                        "nombre": detalle.producto.nombre_producto if detalle.producto else detalle.descripcion,
                        "cantidad": _decimal(detalle.cantidad_producto),
                        "tipo_venta": detalle.tipo_venta,
                        "precio_unitario": _decimal(detalle.precio_unitario),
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


@app.exception_handler(Exception)
def unexpected_error(_, exc: Exception):
    import logging

    logging.getLogger(__name__).exception("Error en API móvil", exc_info=exc)
    return JSONResponse(status_code=500, content={"detail": "Error interno del servidor"})
