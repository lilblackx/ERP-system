"""API movil (app/api/app.py): autenticacion JWT, alcance por vendedor, pedidos, facturas y recuperacion de clave.

Contra SQL Server real, por TestClient: la API es una capa fina sobre los servicios, asi que estos tests fijan lo que
la capa HTTP agrega (token, codigos de estado, serializacion) y comprueban que el alcance por vendedor de los
servicios llega intacto al celular.
"""

import inspect
import threading
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace
from typing import Annotated

import jwt
import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker

from app.api import app as api
from app.api import factura_pdf as factura_pdf_api
from app.db.models import CodigoVerificacion, ComisionFactura, FacturaDetalle, Pedido, Permiso, ProductoPrecio
from app.services import recuperacion_acceso as ra
from app.services.auth import MAX_INTENTOS_FALLIDOS, hash_password
from app.services.licencia import LicenciaSoloLecturaError
from app.services.pedidos import PedidoService
from app.services.recuperacion_acceso import MAX_INTENTOS_VERIFICACION
from app.services.tasas import TasaService
from app.services.ventas import VentaService
from tests.factories import (
    asignar_permiso,
    crear_cliente,
    crear_permiso,
    crear_precio_producto,
    crear_producto,
    crear_rol,
    crear_usuario,
    crear_usuario_admin,
    crear_vendedor,
    pago_contado,
)

SECRETO = "s" * 48
CLAVE = "Secreta123!"
PERMISOS_VENDEDOR = (
    ("pedidos", "ver"),
    ("pedidos", "crear"),
    ("clientes", "ver"),
    ("inventario", "ver"),
    ("ventas", "ver"),
)


@pytest.fixture(autouse=True)
def _limites_en_cero():
    """Los limites de solicitudes viven en memoria del modulo: sin esto un test heredaria la cuenta del anterior."""
    for limite in (api._limite_login, api._limite_recuperar_ip, api._limite_recuperar_usuario):
        limite.reiniciar()


@pytest.fixture
def http(db_session, test_engine, monkeypatch):
    """Cliente HTTP de la API apuntando a la base de pruebas (la API abre su propia sesion por request)."""
    monkeypatch.setenv("APP_MOVIL_SECRET", SECRETO)
    monkeypatch.setattr(api, "SessionLocal", sessionmaker(bind=test_engine, autoflush=False, autocommit=False))
    return TestClient(api.app, raise_server_exceptions=False)


def _permiso(db, recurso, accion):
    """Cada (recurso, accion) es unico en el catalogo: se reutiliza si otro usuario del test ya lo creo."""
    existente = db.query(Permiso).filter_by(recurso=recurso, accion=accion).first()
    return existente or crear_permiso(db, recurso=recurso, accion=accion)


def _usuario_vendedor(db, vendedor, permisos=PERMISOS_VENDEDOR, **overrides):
    rol = crear_rol(db)
    for recurso, accion in permisos:
        asignar_permiso(db, rol, _permiso(db, recurso, accion))
    datos = {
        "nombre_usuario": f"vend{vendedor.id_vendedor}",
        "clave": hash_password(CLAVE),
        "estado": "ACTIVO",
        "id_rol": rol.id_rol,
        "id_vendedor_usuario": vendedor.id_vendedor,
    }
    datos.update(overrides)
    return crear_usuario(db, **datos)


def _escenario(db, stock=50, precio="20.00", **producto):
    admin = crear_usuario_admin(db)
    vendedor = crear_vendedor(db)
    usuario = _usuario_vendedor(db, vendedor)
    cliente = crear_cliente(db, vendedor_cliente=vendedor.id_vendedor)
    prod = crear_producto(db, cantidad_unidad=stock, **producto)
    crear_precio_producto(db, prod, precio)
    return SimpleNamespace(admin=admin, vendedor=vendedor, usuario=usuario, cliente=cliente, producto=prod)


def _token(usuario, secreto=SECRETO, expira=timedelta(hours=1)):
    ahora = datetime.now(UTC)
    claims = {
        "sub": str(usuario.id_usuario),
        "pv": api._huella_de_clave(getattr(usuario, "clave", None)),
        "sv": getattr(usuario, "sesion_movil", 0),
        "iat": ahora,
        "exp": ahora + expira,
    }
    return jwt.encode(claims, secreto, algorithm="HS256")


def _auth(usuario, **kw):
    return {"Authorization": f"Bearer {_token(usuario, **kw)}"}


def _cuerpo_pedido(esc, cantidad=5, precio="20.00", **extra):
    cuerpo = {
        "id_cliente": esc.cliente.id_cliente,
        "id_cliente_local": "local-1",
        "items": [
            {
                "id_producto": esc.producto.id_producto,
                "cantidad": cantidad,
                "precio_unitario": precio,
                "tipo_venta": "unidad",
            }
        ],
    }
    cuerpo.update(extra)
    return cuerpo


# --- login ---------------------------------------------------------------------------


def test_login_correcto_devuelve_token_y_vendedor(http, db_session):
    esc = _escenario(db_session)

    r = http.post("/api/movil/login", json={"usuario": esc.usuario.nombre_usuario, "clave": CLAVE})

    assert r.status_code == 200
    cuerpo = r.json()
    assert cuerpo["usuario"]["vendedor"] == {"id": esc.vendedor.id_vendedor, "nombre": esc.vendedor.nombre_vendedor}
    payload = jwt.decode(cuerpo["token"], SECRETO, algorithms=["HS256"])
    assert payload["sub"] == str(esc.usuario.id_usuario)
    assert "clave" not in str(cuerpo)


def test_login_con_clave_incorrecta_o_usuario_inexistente_responde_lo_mismo(http, db_session):
    esc = _escenario(db_session)

    mala_clave = http.post("/api/movil/login", json={"usuario": esc.usuario.nombre_usuario, "clave": "Otra123!"})
    sin_usuario = http.post("/api/movil/login", json={"usuario": "nadie", "clave": CLAVE})

    assert mala_clave.status_code == sin_usuario.status_code == 401
    assert mala_clave.json() == sin_usuario.json()


def test_login_bloquea_la_cuenta_tras_demasiados_intentos(http, db_session):
    esc = _escenario(db_session)

    for _ in range(MAX_INTENTOS_FALLIDOS):
        http.post("/api/movil/login", json={"usuario": esc.usuario.nombre_usuario, "clave": "Mala123!"})
    r = http.post("/api/movil/login", json={"usuario": esc.usuario.nombre_usuario, "clave": CLAVE})

    assert r.status_code == 423
    assert "bloqueada" in r.json()["detail"]


def test_login_rechaza_campos_de_mas_y_clave_demasiado_larga(http):
    assert http.post("/api/movil/login", json={"usuario": "a", "clave": "b", "rol": "ADMIN"}).status_code == 422
    assert http.post("/api/movil/login", json={"usuario": "a", "clave": "x" * 73}).status_code == 422


@pytest.mark.parametrize("secreto", ["", "corto"])
def test_sin_secreto_configurado_la_api_no_emite_ni_acepta_tokens(http, db_session, monkeypatch, secreto):
    esc = _escenario(db_session)
    monkeypatch.setenv("APP_MOVIL_SECRET", secreto)

    login = http.post("/api/movil/login", json={"usuario": esc.usuario.nombre_usuario, "clave": CLAVE})
    perfil = http.get("/api/movil/perfil", headers=_auth(esc.usuario, secreto=SECRETO))

    assert login.status_code == 500
    assert perfil.status_code == 500


# --- token ---------------------------------------------------------------------------


def test_un_endpoint_protegido_exige_token(http):
    assert http.get("/api/movil/perfil").status_code == 401
    assert http.get("/api/movil/perfil", headers={"Authorization": "Basic abc"}).status_code == 401
    assert http.get("/api/movil/perfil", headers={"Authorization": "Bearer basura"}).status_code == 401


def test_token_vencido_o_firmado_con_otro_secreto_se_rechaza(http, db_session):
    esc = _escenario(db_session)

    vencido = http.get("/api/movil/perfil", headers=_auth(esc.usuario, expira=timedelta(seconds=-5)))
    ajeno = http.get("/api/movil/perfil", headers=_auth(esc.usuario, secreto="x" * 48))

    assert vencido.status_code == 401
    assert ajeno.status_code == 401


@pytest.mark.parametrize("falta", ["exp", "iat", "pv", "sv", "sub"])
def test_token_al_que_le_falta_un_dato_obligatorio_se_rechaza(http, db_session, falta):
    esc = _escenario(db_session)
    ahora = datetime.now(UTC)
    claims = {
        "sub": str(esc.usuario.id_usuario),
        "pv": api._huella_de_clave(esc.usuario.clave),
        "sv": esc.usuario.sesion_movil,
        "iat": ahora,
        "exp": ahora + timedelta(hours=1),
    }
    del claims[falta]
    token = jwt.encode(claims, SECRETO, algorithm="HS256")

    assert http.get("/api/movil/perfil", headers={"Authorization": f"Bearer {token}"}).status_code == 401


def test_token_sin_firma_se_rechaza(http, db_session):
    esc = _escenario(db_session)
    sin_firma = jwt.encode({"sub": str(esc.usuario.id_usuario)}, "", algorithm="none")

    assert http.get("/api/movil/perfil", headers={"Authorization": f"Bearer {sin_firma}"}).status_code == 401


def test_cambiar_la_clave_invalida_los_tokens_ya_emitidos(http, db_session):
    esc = _escenario(db_session)
    token = http.post("/api/movil/login", json={"usuario": esc.usuario.nombre_usuario, "clave": CLAVE}).json()["token"]
    headers = {"Authorization": f"Bearer {token}"}
    assert http.get("/api/movil/perfil", headers=headers).status_code == 200

    esc.usuario.clave = hash_password("Otra456!xyz")
    db_session.commit()

    assert http.get("/api/movil/perfil", headers=headers).status_code == 401
    nuevo = http.post("/api/movil/login", json={"usuario": esc.usuario.nombre_usuario, "clave": "Otra456!xyz"})
    assert (
        http.get("/api/movil/perfil", headers={"Authorization": f"Bearer {nuevo.json()['token']}"}).status_code == 200
    )


def _entrar(http, usuario) -> dict:
    respuesta = http.post("/api/movil/login", json={"usuario": usuario.nombre_usuario, "clave": CLAVE})
    return {"Authorization": f"Bearer {respuesta.json()['token']}"}


def test_cerrar_sesion_invalida_el_token_en_el_servidor(http, db_session):
    esc = _escenario(db_session)
    headers = _entrar(http, esc.usuario)
    assert http.get("/api/movil/perfil", headers=headers).status_code == 200

    cierre = http.post("/api/movil/logout", headers=headers)

    assert cierre.status_code == 204
    assert http.get("/api/movil/perfil", headers=headers).status_code == 401


def test_despues_de_cerrar_sesion_se_puede_volver_a_entrar(http, db_session):
    esc = _escenario(db_session)
    viejo = _entrar(http, esc.usuario)
    http.post("/api/movil/logout", headers=viejo)

    nuevo = _entrar(http, esc.usuario)

    assert http.get("/api/movil/perfil", headers=nuevo).status_code == 200
    assert http.get("/api/movil/perfil", headers=viejo).status_code == 401


def test_cerrar_sesion_tambien_invalida_los_otros_tokens_del_mismo_usuario(http, db_session):
    esc = _escenario(db_session)
    telefono = _entrar(http, esc.usuario)
    otro = _entrar(http, esc.usuario)

    http.post("/api/movil/logout", headers=telefono)

    assert http.get("/api/movil/perfil", headers=otro).status_code == 401


def test_cerrar_sesion_no_afecta_a_otro_usuario(http, db_session):
    esc = _escenario(db_session)
    otro_vendedor = crear_vendedor(db_session)
    otro_usuario = _usuario_vendedor(db_session, otro_vendedor)
    mio = _entrar(http, esc.usuario)
    ajeno = _entrar(http, otro_usuario)

    http.post("/api/movil/logout", headers=mio)

    assert http.get("/api/movil/perfil", headers=ajeno).status_code == 200


def test_cerrar_sesion_con_un_token_ya_invalido_responde_401_y_no_toca_nada(http, db_session):
    esc = _escenario(db_session)
    headers = _entrar(http, esc.usuario)
    http.post("/api/movil/logout", headers=headers)
    db_session.refresh(esc.usuario)
    contador = esc.usuario.sesion_movil

    segundo = http.post("/api/movil/logout", headers=headers)

    assert segundo.status_code == 401
    db_session.refresh(esc.usuario)
    assert esc.usuario.sesion_movil == contador
    assert http.post("/api/movil/logout").status_code == 401


def test_token_con_la_sesion_de_otro_contador_se_rechaza(http, db_session):
    esc = _escenario(db_session)
    viejo = SimpleNamespace(id_usuario=esc.usuario.id_usuario, clave=esc.usuario.clave, sesion_movil=5)

    assert http.get("/api/movil/perfil", headers=_auth(viejo)).status_code == 401


def test_token_con_sv_que_no_es_un_numero_se_rechaza(http, db_session):
    esc = _escenario(db_session)
    ahora = datetime.now(UTC)
    claims = {
        "sub": str(esc.usuario.id_usuario),
        "pv": api._huella_de_clave(esc.usuario.clave),
        "sv": [1],
        "iat": ahora,
        "exp": ahora + timedelta(hours=1),
    }
    token = jwt.encode(claims, SECRETO, algorithm="HS256")

    assert http.get("/api/movil/perfil", headers={"Authorization": f"Bearer {token}"}).status_code == 401


def test_token_con_sub_que_no_es_un_numero_se_rechaza(http):
    token = jwt.encode({"sub": "abc", "exp": datetime.now(UTC) + timedelta(hours=1)}, SECRETO, algorithm="HS256")

    assert http.get("/api/movil/perfil", headers={"Authorization": f"Bearer {token}"}).status_code == 401


def test_token_de_un_usuario_inactivo_bloqueado_o_borrado_deja_de_servir(http, db_session):
    esc = _escenario(db_session)
    headers = _auth(esc.usuario)
    assert http.get("/api/movil/perfil", headers=headers).status_code == 200

    esc.usuario.bloqueado_desde = datetime.now()
    db_session.commit()
    assert http.get("/api/movil/perfil", headers=headers).status_code == 401

    esc.usuario.bloqueado_desde = None
    esc.usuario.estado = "INACTIVO"
    db_session.commit()
    assert http.get("/api/movil/perfil", headers=headers).status_code == 401

    fantasma = SimpleNamespace(id_usuario=999_999)
    assert http.get("/api/movil/perfil", headers=_auth(fantasma)).status_code == 401


def test_perfil_devuelve_el_usuario_del_token(http, db_session):
    esc = _escenario(db_session)

    r = http.get("/api/movil/perfil", headers=_auth(esc.usuario))

    assert r.status_code == 200
    assert r.json()["id"] == esc.usuario.id_usuario
    assert r.json()["vendedor"]["id"] == esc.vendedor.id_vendedor


# --- clientes ------------------------------------------------------------------------


def test_un_vendedor_solo_ve_sus_clientes(http, db_session):
    esc = _escenario(db_session)
    otro = crear_vendedor(db_session)
    crear_cliente(db_session, vendedor_cliente=otro.id_vendedor, nombre_razon_social="Cliente ajeno")

    r = http.get("/api/movil/clientes", headers=_auth(esc.usuario))

    assert r.status_code == 200
    assert [c["id_cliente"] for c in r.json()["items"]] == [esc.cliente.id_cliente]
    assert r.json()["total"] == 1


def test_clientes_sin_permiso_responde_403(http, db_session):
    vendedor = crear_vendedor(db_session)
    usuario = _usuario_vendedor(db_session, vendedor, permisos=(("pedidos", "ver"),))

    assert http.get("/api/movil/clientes", headers=_auth(usuario)).status_code == 403


@pytest.mark.parametrize("query", ["por_pagina=101", "por_pagina=0", "pagina=0", "buscar=" + "x" * 101])
def test_los_parametros_de_paginacion_y_busqueda_tienen_tope(http, db_session, query):
    esc = _escenario(db_session)

    assert http.get(f"/api/movil/clientes?{query}", headers=_auth(esc.usuario)).status_code == 422


# --- inventario ----------------------------------------------------------------------


def test_inventario_informa_stock_reservado_y_disponible(http, db_session):
    esc = _escenario(db_session, stock=50)
    PedidoService.crear_pedido(
        db_session,
        id_usuario=esc.usuario.id_usuario,
        id_cliente=esc.cliente.id_cliente,
        items=[
            {
                "id_producto": esc.producto.id_producto,
                "cantidad": 8,
                "precio_unitario": "20.00",
                "tipo_venta": "unidad",
            }
        ],
    )

    lista = http.get("/api/movil/inventario", headers=_auth(esc.usuario)).json()["items"]
    detalle = http.get(f"/api/movil/inventario/{esc.producto.id_producto}", headers=_auth(esc.usuario)).json()

    for producto in (lista[0], detalle):
        assert Decimal(producto["reservado_unidades"]) == Decimal("8")
        assert Decimal(producto["disponible_unidades"]) == Decimal("42")
        assert Decimal(producto["precio_1"]) == Decimal("20.00")


def test_inventario_sin_permiso_responde_403(http, db_session):
    vendedor = crear_vendedor(db_session)
    usuario = _usuario_vendedor(db_session, vendedor, permisos=(("pedidos", "ver"),))
    producto = crear_producto(db_session)

    assert http.get("/api/movil/inventario", headers=_auth(usuario)).status_code == 403
    assert http.get(f"/api/movil/inventario/{producto.id_producto}", headers=_auth(usuario)).status_code == 403


def test_producto_inexistente_responde_404(http, db_session):
    esc = _escenario(db_session)

    r = http.get("/api/movil/inventario/999999", headers=_auth(esc.usuario))

    assert r.status_code == 404
    assert r.json()["detail"] == "Producto no encontrado"


# --- pedidos -------------------------------------------------------------------------


def test_crear_pedido_sin_licencia_explica_el_solo_lectura(http, db_session, monkeypatch):
    """Sin licencia la base queda en solo lectura: el celular recibe el motivo, no un 'error interno'."""
    esc = _escenario(db_session, stock=50)

    def sin_licencia(*_args, **_kwargs):
        raise LicenciaSoloLecturaError("Esta instalacion no tiene una licencia activada.")

    monkeypatch.setattr(PedidoService, "crear_pedido", sin_licencia)

    r = http.post("/api/movil/pedidos", json=_cuerpo_pedido(esc), headers=_auth(esc.usuario))

    assert r.status_code == 403
    assert "solo lectura" in r.json()["detail"]
    assert "licencia activada. Avise" in r.json()["detail"]


def test_crear_pedido_responde_201_y_aparta_el_stock(http, db_session):
    esc = _escenario(db_session, stock=50)

    r = http.post("/api/movil/pedidos", json=_cuerpo_pedido(esc, cantidad=5), headers=_auth(esc.usuario))

    assert r.status_code == 201
    pedido = r.json()
    assert pedido["estado"] == "ENVIADO"
    assert pedido["vendedor"]["id"] == esc.vendedor.id_vendedor
    assert Decimal(pedido["total"]) == Decimal("100.00")
    assert pedido["lineas"][0]["id_producto"] == esc.producto.id_producto
    disponible = http.get(f"/api/movil/inventario/{esc.producto.id_producto}", headers=_auth(esc.usuario)).json()
    assert Decimal(disponible["disponible_unidades"]) == Decimal("45")


def test_reenviar_el_mismo_pedido_no_lo_duplica(http, db_session):
    """El celular reintenta cuando se corta la senal: el mismo id_cliente_local devuelve el pedido ya creado."""
    esc = _escenario(db_session)
    headers = _auth(esc.usuario)

    primero = http.post("/api/movil/pedidos", json=_cuerpo_pedido(esc), headers=headers)
    segundo = http.post("/api/movil/pedidos", json=_cuerpo_pedido(esc), headers=headers)

    assert primero.status_code == segundo.status_code == 201
    assert primero.json()["id"] == segundo.json()["id"]
    assert db_session.query(Pedido).count() == 1


def test_reenviar_un_pedido_cambiado_responde_409_con_el_numero_del_que_llego(http, db_session):
    esc = _escenario(db_session)
    headers = _auth(esc.usuario)
    primero = http.post("/api/movil/pedidos", json=_cuerpo_pedido(esc), headers=headers)

    segundo = http.post("/api/movil/pedidos", json=_cuerpo_pedido(esc, cantidad=9), headers=headers)

    assert segundo.status_code == 409
    assert primero.json()["numero"] in segundo.json()["detail"]
    assert db_session.query(Pedido).count() == 1


def test_el_detalle_de_una_factura_anulada_se_puede_consultar(http, db_session):
    esc = _escenario(db_session)
    factura = VentaService.emitir_factura(
        db_session,
        id_cliente=esc.cliente.id_cliente,
        id_usuario=esc.admin.id_usuario,
        id_vendedor=esc.vendedor.id_vendedor,
        condicion_pago="contado",
        pagos=pago_contado(db_session),
        items=[
            {"id_producto": esc.producto.id_producto, "cantidad": 2, "precio_unitario": "20.00", "tipo_venta": "unidad"}
        ],
    )
    VentaService.anular_factura(db_session, factura.id_factura, id_usuario=esc.admin.id_usuario, motivo="Error")

    respuesta = http.get(f"/api/movil/facturas/{factura.id_factura}", headers=_auth(esc.usuario))

    assert respuesta.status_code == 200
    (linea,) = respuesta.json()["detalles"]
    assert linea["id_producto"] == esc.producto.id_producto
    assert linea["nombre"] == esc.producto.nombre_producto
    assert Decimal(linea["cantidad"]) == Decimal("2")


def test_el_vendedor_no_puede_crear_pedidos_a_nombre_de_otro(http, db_session):
    esc = _escenario(db_session)
    otro = crear_vendedor(db_session)

    r = http.post(
        "/api/movil/pedidos",
        json=_cuerpo_pedido(esc, id_vendedor=otro.id_vendedor),
        headers=_auth(esc.usuario),
    )

    assert r.status_code == 201
    assert r.json()["vendedor"]["id"] == esc.vendedor.id_vendedor


def test_no_se_puede_pedir_para_un_cliente_de_otro_vendedor(http, db_session):
    esc = _escenario(db_session)
    otro = crear_vendedor(db_session)
    ajeno = crear_cliente(db_session, vendedor_cliente=otro.id_vendedor)

    r = http.post(
        "/api/movil/pedidos",
        json=_cuerpo_pedido(esc, id_cliente=ajeno.id_cliente),
        headers=_auth(esc.usuario),
    )

    assert r.status_code == 403
    assert db_session.query(Pedido).count() == 0


def test_pedido_con_mas_stock_del_disponible_responde_400_y_no_aparta_nada(http, db_session):
    esc = _escenario(db_session, stock=10)

    r = http.post("/api/movil/pedidos", json=_cuerpo_pedido(esc, cantidad=11), headers=_auth(esc.usuario))

    assert r.status_code == 400
    assert "Stock insuficiente" in r.json()["detail"]
    assert db_session.query(Pedido).count() == 0


@pytest.mark.parametrize(
    "cambio",
    [
        {"items": []},
        {"id_cliente": 0},
        {"id_cliente_local": ""},
        {"observaciones": "x" * 256},
        {"campo_extra": 1},
    ],
)
def test_pedido_con_cuerpo_invalido_responde_422(http, db_session, cambio):
    esc = _escenario(db_session)

    r = http.post("/api/movil/pedidos", json=_cuerpo_pedido(esc, **cambio), headers=_auth(esc.usuario))

    assert r.status_code == 422


@pytest.mark.parametrize(
    "campo, valor", [("cantidad", 0), ("cantidad", -1), ("precio_unitario", 0), ("precio_unitario", "-3")]
)
def test_linea_con_cantidad_o_precio_no_positivos_responde_422(http, db_session, campo, valor):
    esc = _escenario(db_session)
    cuerpo = _cuerpo_pedido(esc)
    cuerpo["items"][0][campo] = valor

    assert http.post("/api/movil/pedidos", json=cuerpo, headers=_auth(esc.usuario)).status_code == 422


def test_linea_con_tipo_de_venta_desconocido_responde_400(http, db_session):
    esc = _escenario(db_session)
    cuerpo = _cuerpo_pedido(esc)
    cuerpo["items"][0]["tipo_venta"] = "paquete"

    r = http.post("/api/movil/pedidos", json=cuerpo, headers=_auth(esc.usuario))

    assert r.status_code == 400


def test_pedido_sin_permiso_de_crear_responde_403(http, db_session):
    esc = _escenario(db_session)
    solo_ver = _usuario_vendedor(
        db_session, crear_vendedor(db_session), permisos=(("pedidos", "ver"),), nombre_usuario="soloverpedidos"
    )

    r = http.post("/api/movil/pedidos", json=_cuerpo_pedido(esc), headers=_auth(solo_ver))

    assert r.status_code == 403


def test_un_vendedor_solo_lista_y_abre_sus_pedidos(http, db_session):
    esc = _escenario(db_session)
    otro_vendedor = crear_vendedor(db_session)
    otro_usuario = _usuario_vendedor(db_session, otro_vendedor)
    otro_cliente = crear_cliente(db_session, vendedor_cliente=otro_vendedor.id_vendedor)
    ajeno = PedidoService.crear_pedido(
        db_session,
        id_usuario=otro_usuario.id_usuario,
        id_cliente=otro_cliente.id_cliente,
        items=[
            {
                "id_producto": esc.producto.id_producto,
                "cantidad": 1,
                "precio_unitario": "20.00",
                "tipo_venta": "unidad",
            }
        ],
    )
    propio = http.post("/api/movil/pedidos", json=_cuerpo_pedido(esc), headers=_auth(esc.usuario)).json()

    lista = http.get("/api/movil/pedidos", headers=_auth(esc.usuario)).json()
    abrir_propio = http.get(f"/api/movil/pedidos/{propio['id']}", headers=_auth(esc.usuario))
    abrir_ajeno = http.get(f"/api/movil/pedidos/{ajeno.id_pedido}", headers=_auth(esc.usuario))

    assert [p["id"] for p in lista["items"]] == [propio["id"]]
    assert abrir_propio.status_code == 200
    assert abrir_ajeno.status_code in (400, 403)


def test_anular_un_pedido_propio_libera_el_stock(http, db_session):
    esc = _escenario(db_session, stock=50)
    headers = _auth(esc.usuario)
    pedido = http.post("/api/movil/pedidos", json=_cuerpo_pedido(esc, cantidad=5), headers=headers).json()

    r = http.post(f"/api/movil/pedidos/{pedido['id']}/anular", json={"motivo": "Cliente cancelo"}, headers=headers)

    assert r.status_code == 200
    assert r.json()["estado"] == "ANULADO"
    disponible = http.get(f"/api/movil/inventario/{esc.producto.id_producto}", headers=headers).json()
    assert Decimal(disponible["disponible_unidades"]) == Decimal("50")


def test_no_se_puede_anular_el_pedido_de_otro_vendedor(http, db_session):
    esc = _escenario(db_session)
    otro_vendedor = crear_vendedor(db_session)
    otro_usuario = _usuario_vendedor(db_session, otro_vendedor)
    pedido = http.post("/api/movil/pedidos", json=_cuerpo_pedido(esc), headers=_auth(esc.usuario)).json()

    r = http.post(f"/api/movil/pedidos/{pedido['id']}/anular", json={}, headers=_auth(otro_usuario))

    assert r.status_code in (400, 403)
    assert db_session.get(Pedido, pedido["id"]).estado == "ENVIADO"


# --- facturas ------------------------------------------------------------------------


def _factura(db, esc, vendedor=None, cliente=None, cantidad=2):
    return VentaService.emitir_factura(
        db,
        id_cliente=(cliente or esc.cliente).id_cliente,
        id_usuario=esc.admin.id_usuario,
        id_vendedor=(vendedor or esc.vendedor).id_vendedor,
        condicion_pago="contado",
        pagos=pago_contado(db),
        items=[
            {
                "id_producto": esc.producto.id_producto,
                "cantidad": cantidad,
                "precio_unitario": "20.00",
                "tipo_venta": "unidad",
            }
        ],
    )


def test_un_vendedor_solo_ve_sus_facturas_con_detalle_y_pagos(http, db_session):
    esc = _escenario(db_session, stock=100)
    otro = crear_vendedor(db_session)
    otro_cliente = crear_cliente(db_session, vendedor_cliente=otro.id_vendedor)
    propia = _factura(db_session, esc)
    ajena = _factura(db_session, esc, vendedor=otro, cliente=otro_cliente)
    headers = _auth(esc.usuario)

    lista = http.get("/api/movil/facturas", headers=headers).json()
    detalle = http.get(f"/api/movil/facturas/{propia.id_factura}", headers=headers)
    abrir_ajena = http.get(f"/api/movil/facturas/{ajena.id_factura}", headers=headers)

    assert [f["id"] for f in lista["items"]] == [propia.id_factura]
    assert detalle.status_code == 200
    cuerpo = detalle.json()
    assert cuerpo["detalles"][0]["id_producto"] == esc.producto.id_producto
    assert Decimal(cuerpo["detalles"][0]["cantidad"]) == Decimal("2")
    assert cuerpo["pagos"][0]["metodo"] == "efectivo"
    assert abrir_ajena.status_code == 403


@pytest.fixture
def pdf_falso(monkeypatch):
    """Reemplaza el dibujo con Qt (se prueba aparte, en tests/ui/test_factura_pdf_api.py, donde ya hay una
    QApplication): aca importa que llegue la factura correcta, con el permiso y el alcance del vendedor."""
    generadas = []

    def _generar(*recibido):
        generadas.append(recibido)
        return b"%PDF-1.4 falso"

    monkeypatch.setattr(factura_pdf_api, "_generar_en_hilo_qt", _generar)
    return generadas


def test_el_vendedor_descarga_el_pdf_de_su_factura(http, db_session, pdf_falso):
    esc = _escenario(db_session, stock=100)
    propia = _factura(db_session, esc)

    r = http.get(f"/api/movil/facturas/{propia.id_factura}/pdf", headers=_auth(esc.usuario))

    assert r.status_code == 200
    assert r.headers["content-type"] == "application/pdf"
    assert f'filename="{propia.numero_factura}.pdf"' in r.headers["content-disposition"]
    assert r.headers["cache-control"] == "no-store"
    assert r.content == b"%PDF-1.4 falso"
    # Al hilo del PDF solo llega texto ya armado: nada que lo ate a la sesion de base de datos de la solicitud.
    [(documento,)] = pdf_falso
    assert isinstance(documento, str) and propia.numero_factura in documento


def test_el_pdf_de_una_factura_ajena_responde_403_sin_generarlo(http, db_session, pdf_falso):
    esc = _escenario(db_session, stock=100)
    otro = crear_vendedor(db_session)
    ajena = _factura(
        db_session, esc, vendedor=otro, cliente=crear_cliente(db_session, vendedor_cliente=otro.id_vendedor)
    )

    r = http.get(f"/api/movil/facturas/{ajena.id_factura}/pdf", headers=_auth(esc.usuario))

    assert r.status_code == 403
    assert pdf_falso == []


def test_el_pdf_exige_sesion(http, db_session, pdf_falso):
    esc = _escenario(db_session, stock=100)
    factura = _factura(db_session, esc)

    assert http.get(f"/api/movil/facturas/{factura.id_factura}/pdf").status_code == 401
    assert pdf_falso == []


def _vaciar_hilo_pdf():
    factura_pdf_api._hilo_qt.submit(lambda: None).result(timeout=15)


@pytest.fixture
def pdf_atascado(monkeypatch):
    """El dibujo se queda bloqueado hasta que el test activa `seguir`: un PDF atascado en el hilo de Qt."""
    seguir = threading.Event()
    dibujados = []

    def _generar(*recibido):
        dibujados.append(recibido)
        seguir.wait(timeout=10)
        return b"%PDF-1.4 falso"

    monkeypatch.setattr(factura_pdf_api, "_generar_en_hilo_qt", _generar)
    yield SimpleNamespace(seguir=seguir, dibujados=dibujados)
    seguir.set()
    _vaciar_hilo_pdf()


def test_un_pdf_atascado_responde_503_y_el_que_esperaba_no_llega_a_dibujarse(
    http, db_session, pdf_atascado, monkeypatch
):
    monkeypatch.setattr(factura_pdf_api, "_ESPERA_MAXIMA_S", 0.2)
    monkeypatch.setattr(factura_pdf_api, "_cupos", threading.BoundedSemaphore(2))
    esc = _escenario(db_session, stock=100)
    url = f"/api/movil/facturas/{_factura(db_session, esc).id_factura}/pdf"

    atascado = http.get(url, headers=_auth(esc.usuario))
    en_espera = http.get(url, headers=_auth(esc.usuario))
    pdf_atascado.seguir.set()
    _vaciar_hilo_pdf()

    assert (atascado.status_code, en_espera.status_code) == (503, 503)
    assert len(pdf_atascado.dibujados) == 1
    # El trabajo terminado y el cancelado devolvieron su cupo: con solo 2, el siguiente entra.
    assert http.get(url, headers=_auth(esc.usuario)).status_code == 200


def test_con_la_cola_de_pdf_llena_responde_503_sin_encolar(http, db_session, pdf_atascado, monkeypatch):
    cupos = threading.BoundedSemaphore(1)
    cupos.acquire()
    monkeypatch.setattr(factura_pdf_api, "_cupos", cupos)
    pdf_atascado.seguir.set()
    esc = _escenario(db_session, stock=100)
    url = f"/api/movil/facturas/{_factura(db_session, esc).id_factura}/pdf"

    lleno = http.get(url, headers=_auth(esc.usuario))

    assert lleno.status_code == 503
    assert pdf_atascado.dibujados == []
    cupos.release()
    assert http.get(url, headers=_auth(esc.usuario)).status_code == 200


def test_facturas_sin_permiso_de_ver_ventas_responde_403(http, db_session):
    vendedor = crear_vendedor(db_session)
    usuario = _usuario_vendedor(db_session, vendedor, permisos=(("pedidos", "ver"),))

    assert http.get("/api/movil/facturas", headers=_auth(usuario)).status_code == 403


# --- recuperar clave -----------------------------------------------------------------


@pytest.fixture
def correos(monkeypatch):
    enviados = []

    def _fake_enviar(destinatario, asunto, cuerpo, cuerpo_html=None, ajustes=None):
        enviados.append({"destinatario": destinatario, "cuerpo": cuerpo})

    monkeypatch.setattr(ra, "enviar_correo", _fake_enviar)
    return enviados


def _codigo(correos) -> str:
    return correos[-1]["cuerpo"].splitlines()[0].split(":")[-1].strip()


def _usuario_con_correo(db):
    return crear_usuario(
        db, nombre_usuario="jperez", clave=hash_password(CLAVE), email="jperez@example.com", estado="ACTIVO"
    )


def test_solicitar_codigo_responde_igual_exista_o_no_el_usuario(http, db_session, correos):
    _usuario_con_correo(db_session)

    existe = http.post("/api/movil/recuperar-clave/solicitar", json={"usuario": "jperez"})
    no_existe = http.post("/api/movil/recuperar-clave/solicitar", json={"usuario": "fantasma"})

    assert existe.status_code == no_existe.status_code == 200
    assert existe.json() == no_existe.json()
    assert [c["destinatario"] for c in correos] == ["jperez@example.com"]


def test_recuperar_clave_con_el_codigo_enviado_permite_entrar_con_la_nueva(http, db_session, correos):
    _usuario_con_correo(db_session)
    http.post("/api/movil/recuperar-clave/solicitar", json={"usuario": "jperez"})

    r = http.post(
        "/api/movil/recuperar-clave/verificar",
        json={"usuario": "jperez", "codigo": _codigo(correos), "nueva_clave": "Nueva456!x"},
    )

    assert r.status_code == 200
    assert http.post("/api/movil/login", json={"usuario": "jperez", "clave": "Nueva456!x"}).status_code == 200
    assert http.post("/api/movil/login", json={"usuario": "jperez", "clave": CLAVE}).status_code == 401


def test_recuperar_clave_con_codigo_incorrecto_responde_400_y_no_cambia_la_clave(http, db_session, correos):
    _usuario_con_correo(db_session)
    http.post("/api/movil/recuperar-clave/solicitar", json={"usuario": "jperez"})
    incorrecto = "000000" if _codigo(correos) != "000000" else "111111"

    r = http.post(
        "/api/movil/recuperar-clave/verificar",
        json={"usuario": "jperez", "codigo": incorrecto, "nueva_clave": "Nueva456!x"},
    )

    assert r.status_code == 400
    assert http.post("/api/movil/login", json={"usuario": "jperez", "clave": CLAVE}).status_code == 200


def test_el_codigo_se_agota_tras_los_intentos_maximos_aunque_luego_sea_el_correcto(http, db_session, correos):
    _usuario_con_correo(db_session)
    http.post("/api/movil/recuperar-clave/solicitar", json={"usuario": "jperez"})
    correcto = _codigo(correos)
    incorrecto = "000000" if correcto != "000000" else "111111"
    cuerpo = {"usuario": "jperez", "codigo": incorrecto, "nueva_clave": "Nueva456!x"}

    for _ in range(MAX_INTENTOS_VERIFICACION):
        assert http.post("/api/movil/recuperar-clave/verificar", json=cuerpo).status_code == 400
    r = http.post("/api/movil/recuperar-clave/verificar", json={**cuerpo, "codigo": correcto})

    assert r.status_code == 400
    assert "Solicite uno nuevo" in r.json()["detail"]


def test_el_codigo_vencido_no_sirve(http, db_session, correos):
    _usuario_con_correo(db_session)
    http.post("/api/movil/recuperar-clave/solicitar", json={"usuario": "jperez"})
    registro = db_session.query(CodigoVerificacion).one()
    registro.fecha_expiracion = datetime.now() - timedelta(minutes=1)
    db_session.commit()

    r = http.post(
        "/api/movil/recuperar-clave/verificar",
        json={"usuario": "jperez", "codigo": _codigo(correos), "nueva_clave": "Nueva456!x"},
    )

    assert r.status_code == 400
    assert "venció" in r.json()["detail"]


def test_una_clave_nueva_debil_se_rechaza_sin_quemar_el_codigo(http, db_session, correos):
    _usuario_con_correo(db_session)
    http.post("/api/movil/recuperar-clave/solicitar", json={"usuario": "jperez"})
    codigo = _codigo(correos)

    debil = http.post(
        "/api/movil/recuperar-clave/verificar",
        json={"usuario": "jperez", "codigo": codigo, "nueva_clave": "abc"},
    )
    fuerte = http.post(
        "/api/movil/recuperar-clave/verificar",
        json={"usuario": "jperez", "codigo": codigo, "nueva_clave": "Nueva456!x"},
    )

    assert debil.status_code == 400
    assert fuerte.status_code == 200


def test_recuperar_clave_no_acepta_campos_de_mas_ni_codigo_largo(http):
    cuerpo = {"usuario": "jperez", "codigo": "123456", "nueva_clave": "Nueva456!x"}

    assert http.post("/api/movil/recuperar-clave/verificar", json={**cuerpo, "rol": "ADMIN"}).status_code == 422
    assert http.post("/api/movil/recuperar-clave/verificar", json={**cuerpo, "codigo": "1" * 11}).status_code == 422
    assert http.post("/api/movil/recuperar-clave/solicitar", json={"usuario": ""}).status_code == 422


# --- precio fijado por el servidor ---------------------------------------------------


@pytest.mark.parametrize("precio_enviado", ["0.01", "20.00", "999.99", None])
def test_el_precio_de_un_vendedor_lo_fija_el_servidor_con_la_lista(http, db_session, precio_enviado):
    """Uno mayor inflaria la comision (venta - lista) y uno menor eludiria la autorizacion de descuentos."""
    esc = _escenario(db_session, precio="20.00")
    cuerpo = _cuerpo_pedido(esc, cantidad=3)
    if precio_enviado is None:
        del cuerpo["items"][0]["precio_unitario"]
    else:
        cuerpo["items"][0]["precio_unitario"] = precio_enviado

    r = http.post("/api/movil/pedidos", json=cuerpo, headers=_auth(esc.usuario))

    assert r.status_code == 201
    assert Decimal(r.json()["lineas"][0]["precio_unitario"]) == Decimal("20.00")
    assert Decimal(r.json()["total"]) == Decimal("60.00")


def test_por_unidad_el_precio_es_el_de_la_caja_entre_sus_unidades(http, db_session):
    esc = _escenario(db_session, stock=100, precio="24.00", cantidad_caja=12)
    por_unidad = _cuerpo_pedido(esc, cantidad=6, precio="50", id_cliente_local="u")
    por_bulto = _cuerpo_pedido(esc, cantidad=1, precio="1", id_cliente_local="b")
    por_bulto["items"][0]["tipo_venta"] = "bulto"

    unidad = http.post("/api/movil/pedidos", json=por_unidad, headers=_auth(esc.usuario)).json()
    bulto = http.post("/api/movil/pedidos", json=por_bulto, headers=_auth(esc.usuario)).json()

    assert Decimal(unidad["lineas"][0]["precio_unitario"]) == Decimal("2.00")
    assert Decimal(unidad["total"]) == Decimal("12.00")
    assert Decimal(bulto["lineas"][0]["precio_unitario"]) == Decimal("24.00")


def test_un_producto_sin_precio_de_lista_no_se_puede_pedir(http, db_session):
    esc = _escenario(db_session)
    sin_precio = crear_producto(db_session, cantidad_unidad=50)
    cuerpo = _cuerpo_pedido(esc)
    cuerpo["items"][0]["id_producto"] = sin_precio.id_producto

    r = http.post("/api/movil/pedidos", json=cuerpo, headers=_auth(esc.usuario))

    assert r.status_code == 400
    assert "precio" in r.json()["detail"]
    assert db_session.query(Pedido).count() == 0


def test_el_vendedor_elige_el_precio_2_de_la_lista(http, db_session):
    esc = _escenario(db_session, precio="20.00")
    precio = db_session.query(ProductoPrecio).filter_by(id_producto=esc.producto.id_producto).one()
    precio.precio_2 = Decimal("18.00")
    db_session.commit()
    cuerpo = _cuerpo_pedido(esc, cantidad=2, precio="99.00")
    cuerpo["items"][0]["nivel_precio"] = "precio_2"

    r = http.post("/api/movil/pedidos", json=cuerpo, headers=_auth(esc.usuario))

    assert r.status_code == 201
    assert Decimal(r.json()["lineas"][0]["precio_unitario"]) == Decimal("18.00")


def test_un_precio_libre_sobre_la_lista_genera_comision_al_facturar(http, db_session):
    esc = _escenario(db_session, precio="20.00")
    cuerpo = _cuerpo_pedido(esc, cantidad=2, precio="23.50")
    cuerpo["items"][0]["nivel_precio"] = "libre"

    r = http.post("/api/movil/pedidos", json=cuerpo, headers=_auth(esc.usuario))
    assert r.status_code == 201
    assert Decimal(r.json()["lineas"][0]["precio_unitario"]) == Decimal("23.50")
    id_pedido = r.json()["id"]
    PedidoService.aprobar_pedido(db_session, id_pedido, esc.admin.id_usuario)
    factura = PedidoService.convertir_a_factura(
        db_session, id_pedido, esc.admin.id_usuario, pagos=pago_contado(db_session)
    )

    comision = (
        db_session.query(ComisionFactura)
        .join(FacturaDetalle, FacturaDetalle.id_factura_detalle == ComisionFactura.id_factura_detalle)
        .filter(FacturaDetalle.id_factura == factura.id_factura)
        .one()
    )
    assert comision.monto_comision == Decimal("7.00")


def test_un_precio_libre_sin_monto_responde_422(http, db_session):
    esc = _escenario(db_session)
    cuerpo = _cuerpo_pedido(esc)
    cuerpo["items"][0]["nivel_precio"] = "libre"
    del cuerpo["items"][0]["precio_unitario"]

    r = http.post("/api/movil/pedidos", json=cuerpo, headers=_auth(esc.usuario))

    assert r.status_code == 422
    assert db_session.query(Pedido).count() == 0


def test_caja_o_admin_si_pueden_fijar_el_precio_de_un_pedido(db_session):
    esc = _escenario(db_session, precio="20.00")

    pedido = PedidoService.crear_pedido(
        db_session,
        id_usuario=esc.admin.id_usuario,
        id_vendedor=esc.vendedor.id_vendedor,
        id_cliente=esc.cliente.id_cliente,
        items=[
            {
                "id_producto": esc.producto.id_producto,
                "cantidad": 2,
                "precio_unitario": "18.50",
                "tipo_venta": "unidad",
            }
        ],
    )

    assert pedido.detalles[0].precio_unitario == Decimal("18.50")


# --- limites de solicitudes ----------------------------------------------------------


def test_solicitar_codigo_tiene_tope_por_usuario(http, db_session, correos):
    _usuario_con_correo(db_session)
    solicitud = {"usuario": "jperez"}

    respuestas = [http.post("/api/movil/recuperar-clave/solicitar", json=solicitud) for _ in range(7)]

    assert [r.status_code for r in respuestas] == [200] * 5 + [429] * 2
    # Otro usuario no queda afectado por el tope del primero.
    assert http.post("/api/movil/recuperar-clave/solicitar", json={"usuario": "otro"}).status_code == 200


def test_el_tope_por_usuario_ignora_mayusculas_y_espacios(http, db_session, correos):
    _usuario_con_correo(db_session)

    for variante in ["jperez", "JPEREZ", " jperez ", "JPerez", "jperez"]:
        assert http.post("/api/movil/recuperar-clave/solicitar", json={"usuario": variante}).status_code == 200

    assert http.post("/api/movil/recuperar-clave/solicitar", json={"usuario": "JPEREZ"}).status_code == 429


def test_login_y_verificar_tienen_tope_por_ip(http, db_session, monkeypatch):
    monkeypatch.setattr(api, "_limite_login", api.LimiteDeSolicitudes(3, 60))
    monkeypatch.setattr(api, "_limite_recuperar_ip", api.LimiteDeSolicitudes(2, 60))
    cuerpo = {"usuario": "nadie", "clave": "x"}
    verificar = {"usuario": "nadie", "codigo": "123456", "nueva_clave": "Nueva456!x"}

    login = [http.post("/api/movil/login", json=cuerpo).status_code for _ in range(5)]
    recuperar = [http.post("/api/movil/recuperar-clave/verificar", json=verificar).status_code for _ in range(4)]

    assert login == [401, 401, 401, 429, 429]
    assert recuperar == [400, 400, 429, 429]


# --- los endpoints no pueden ser async -----------------------------------------------


def _funciones_de_la_ruta(ruta):
    """El endpoint y todas sus dependencias, a cualquier profundidad."""
    pendientes = [ruta.dependant]
    while pendientes:
        dependiente = pendientes.pop()
        if dependiente.call is not None:
            yield dependiente.call
        pendientes.extend(dependiente.dependencies)


def test_ningun_endpoint_ni_dependencia_es_async():
    """Los servicios usan SQLAlchemy/pyodbc sincronos. Un `async def` correria en el hilo del bucle de eventos y una
    consulta lenta (o un lock de SQL Server) congelaria la API entera; un `def` corre en el pool de hilos."""
    rutas = [r for r in api.app.routes if getattr(r, "dependant", None) is not None and r.path.startswith("/api/")]
    assert len(rutas) >= 12  # si baja, este test dejo de mirar los endpoints

    for ruta in rutas:
        for funcion in _funciones_de_la_ruta(ruta):
            assert not inspect.iscoroutinefunction(funcion), f"{ruta.path}: {funcion.__name__} es async"
    # Los manejadores que trae FastAPI son async pero no tocan la base; solo se vigilan los de este proyecto.
    for manejador in api.app.exception_handlers.values():
        if manejador.__module__ == api.__name__:
            assert not inspect.iscoroutinefunction(manejador), f"el manejador {manejador.__name__} es async"


def test_el_guardia_detecta_un_endpoint_async_y_una_dependencia_async():
    """Comprueba el guardia mismo: si dejara de ver estas rutas, el test de arriba pasaria sin vigilar nada."""
    prueba = FastAPI()

    async def dependencia_async():
        return 1

    @prueba.get("/a")
    async def endpoint_async():
        return {}

    @prueba.get("/b")
    def endpoint_con_dependencia_async(valor: Annotated[int, Depends(dependencia_async)]):
        return {}

    @prueba.get("/c")
    def endpoint_sync():
        return {}

    rutas = [ruta for ruta in prueba.routes if hasattr(ruta, "dependant")]
    async_por_ruta = {
        ruta.path: any(inspect.iscoroutinefunction(f) for f in _funciones_de_la_ruta(ruta)) for ruta in rutas
    }
    assert async_por_ruta["/a"] and async_por_ruta["/b"] and not async_por_ruta["/c"]


# --- tasa ----------------------------------------------------------------------------


def test_tasa_devuelve_la_ultima_registrada(http, db_session):
    esc = _escenario(db_session)
    usuario = _usuario_vendedor(
        db_session, crear_vendedor(db_session), permisos=(("tasas", "ver"),), nombre_usuario="vertasa"
    )
    TasaService.registrar_tasa(
        db_session, tasa_bcv=Decimal("40.10"), tasa_paralelo=Decimal("45.50"), creado_por=esc.admin.id_usuario
    )
    TasaService.registrar_tasa(db_session, tasa_bcv=Decimal("41.25"), creado_por=esc.admin.id_usuario)

    r = http.get("/api/movil/tasa", headers=_auth(usuario))

    assert r.status_code == 200
    assert Decimal(r.json()["bcv"]) == Decimal("41.25")
    assert r.json()["paralelo"] is None
    assert r.json()["fecha"]


def test_tasa_sin_ninguna_registrada_responde_404(http, db_session):
    usuario = _usuario_vendedor(
        db_session, crear_vendedor(db_session), permisos=(("tasas", "ver"),), nombre_usuario="vertasa"
    )

    assert http.get("/api/movil/tasa", headers=_auth(usuario)).status_code == 404


def test_tasa_sin_permiso_responde_403(http, db_session):
    esc = _escenario(db_session)
    TasaService.registrar_tasa(db_session, tasa_bcv=Decimal("41.25"), creado_por=esc.admin.id_usuario)

    assert http.get("/api/movil/tasa", headers=_auth(esc.usuario)).status_code == 403


# --- reportes del vendedor ----------------------------------------------------------

PERMISOS_REPORTES = PERMISOS_VENDEDOR + (("reportes_ventas", "ver"), ("reportes_comisiones", "ver"))


def _vendedor_con_reportes(db, esc):
    return _usuario_vendedor(db, esc.vendedor, permisos=PERMISOS_REPORTES, nombre_usuario="vendreportes")


def _venta(db, esc, precio, cantidad=2, vendedor=None, cliente=None):
    """Factura de contado a `precio` por caja; sobre el precio de lista (20.00) genera comision 'liberada'."""
    return VentaService.emitir_factura(
        db,
        id_cliente=(cliente or esc.cliente).id_cliente,
        id_usuario=esc.admin.id_usuario,
        id_vendedor=(vendedor or esc.vendedor).id_vendedor,
        condicion_pago="contado",
        pagos=pago_contado(db),
        items=[
            {
                "id_producto": esc.producto.id_producto,
                "cantidad": cantidad,
                "precio_unitario": precio,
                "tipo_venta": "bulto",
            }
        ],
    )


def test_reporte_de_ventas_suma_solo_las_facturas_del_vendedor(http, db_session):
    esc = _escenario(db_session, stock=100)
    usuario = _vendedor_con_reportes(db_session, esc)
    otro = crear_vendedor(db_session)
    otro_cliente = crear_cliente(db_session, vendedor_cliente=otro.id_vendedor)
    _venta(db_session, esc, "20.00", cantidad=2)
    _venta(db_session, esc, "20.00", cantidad=3)
    _venta(db_session, esc, "20.00", cantidad=10, vendedor=otro, cliente=otro_cliente)

    r = http.get("/api/movil/reportes/ventas", headers=_auth(usuario))

    assert r.status_code == 200
    cuerpo = r.json()
    assert cuerpo["facturas"] == 2
    assert Decimal(cuerpo["total"]) == Decimal("100.00")
    assert Decimal(cuerpo["contado"]) == Decimal("100.00")
    assert Decimal(cuerpo["credito"]) == Decimal("0")
    assert Decimal(cuerpo["ticket_promedio"]) == Decimal("50.00")
    assert cuerpo["agrupacion"] == "dia"
    assert sum(Decimal(fila["total"]) for fila in cuerpo["serie"]) == Decimal("100.00")
    assert [fila["cliente"] for fila in cuerpo["clientes"]] == [esc.cliente.nombre_razon_social]
    assert Decimal(cuerpo["productos"][0]["total"]) == Decimal("100.00")


def test_reporte_de_ventas_por_mes_en_un_rango_largo(http, db_session):
    esc = _escenario(db_session)
    usuario = _vendedor_con_reportes(db_session, esc)
    hoy = datetime.now().date()

    r = http.get(
        "/api/movil/reportes/ventas",
        params={"desde": (hoy - timedelta(days=200)).isoformat(), "hasta": hoy.isoformat()},
        headers=_auth(usuario),
    )

    assert r.status_code == 200
    assert r.json()["agrupacion"] == "mes"
    assert r.json()["facturas"] == 0


def test_reportes_rechazan_rangos_invalidos(http, db_session):
    esc = _escenario(db_session)
    headers = _auth(_vendedor_con_reportes(db_session, esc))

    invertido = http.get(
        "/api/movil/reportes/ventas", params={"desde": "2026-05-10", "hasta": "2026-05-01"}, headers=headers
    )
    muy_largo = http.get(
        "/api/movil/reportes/comisiones", params={"desde": "2024-01-01", "hasta": "2026-01-01"}, headers=headers
    )

    assert invertido.status_code == 400
    assert muy_largo.status_code == 400


def test_reportes_exigen_su_permiso(http, db_session):
    esc = _escenario(db_session)

    assert http.get("/api/movil/reportes/ventas", headers=_auth(esc.usuario)).status_code == 403
    assert http.get("/api/movil/reportes/comisiones", headers=_auth(esc.usuario)).status_code == 403


def test_reportes_de_un_usuario_sin_vendedor_responden_400(http, db_session):
    esc = _escenario(db_session)

    r = http.get("/api/movil/reportes/comisiones", headers=_auth(esc.admin))

    assert r.status_code == 400
    assert "vendedor" in r.json()["detail"]


def test_reporte_de_comisiones_por_estado_y_saldo(http, db_session):
    esc = _escenario(db_session, stock=100)
    usuario = _vendedor_con_reportes(db_session, esc)
    otro = crear_vendedor(db_session)
    otro_cliente = crear_cliente(db_session, vendedor_cliente=otro.id_vendedor)
    liberada = _venta(db_session, esc, "26.00", cantidad=2)  # 2 cajas x 6.00 sobre lista
    pagada = _venta(db_session, esc, "25.00", cantidad=1)
    _venta(db_session, esc, "30.00", cantidad=5, vendedor=otro, cliente=otro_cliente)
    _venta(db_session, esc, "20.00", cantidad=1)  # a precio de lista: sin comision
    comision_pagada = (
        db_session.query(ComisionFactura)
        .join(FacturaDetalle, FacturaDetalle.id_factura_detalle == ComisionFactura.id_factura_detalle)
        .filter(FacturaDetalle.id_factura == pagada.id_factura)
        .one()
    )
    comision_pagada.estado_pago = "pagada"
    db_session.commit()

    r = http.get("/api/movil/reportes/comisiones", headers=_auth(usuario))

    assert r.status_code == 200
    cuerpo = r.json()
    assert Decimal(cuerpo["liberada"]) == Decimal("12.00")
    assert Decimal(cuerpo["pagada"]) == Decimal("5.00")
    assert Decimal(cuerpo["pendiente"]) == Decimal("0")
    assert Decimal(cuerpo["total"]) == Decimal("17.00")
    assert Decimal(cuerpo["saldo_por_cobrar"]) == Decimal("12.00")
    assert {(f["id_factura"], f["estado"]) for f in cuerpo["facturas"]} == {
        (liberada.id_factura, "liberada"),
        (pagada.id_factura, "pagada"),
    }


# --- cuenta del cliente, resumen y endurecimiento --------------------------------------


def _facturar_a_credito(db, esc, cantidad=2):
    return VentaService.emitir_factura(
        db,
        id_cliente=esc.cliente.id_cliente,
        id_usuario=esc.admin.id_usuario,
        id_vendedor=esc.vendedor.id_vendedor,
        condicion_pago="credito",
        items=[
            {
                "id_producto": esc.producto.id_producto,
                "cantidad": cantidad,
                "precio_unitario": "20.00",
                "tipo_venta": "unidad",
            }
        ],
    )


def _con_credito(db, esc):
    esc.cliente.limite_credito = Decimal("100.00")
    db.commit()
    return esc


def test_la_cuenta_del_cliente_muestra_deuda_disponible_y_facturas_abiertas(http, db_session):
    esc = _con_credito(db_session, _escenario(db_session))
    factura = _facturar_a_credito(db_session, esc)

    datos = http.get(f"/api/movil/clientes/{esc.cliente.id_cliente}", headers=_auth(esc.usuario)).json()

    assert datos["cliente"]["id_cliente"] == esc.cliente.id_cliente
    assert Decimal(datos["deuda"]) == Decimal("40.00")
    assert Decimal(datos["disponible"]) == Decimal("60.00")
    assert datos["vencidas"] == 0
    assert [c["id_factura"] for c in datos["cuentas"]] == [factura.id_factura]


def test_un_vendedor_no_ve_la_cuenta_de_un_cliente_de_otro(http, db_session):
    esc = _escenario(db_session)
    ajeno = crear_cliente(db_session, vendedor_cliente=crear_vendedor(db_session).id_vendedor)

    respuesta = http.get(f"/api/movil/clientes/{ajeno.id_cliente}", headers=_auth(esc.usuario))

    assert respuesta.status_code == 403


def test_el_detalle_de_factura_trae_subtotales_y_saldo(http, db_session):
    esc = _con_credito(db_session, _escenario(db_session))
    factura = _facturar_a_credito(db_session, esc, cantidad=3)

    datos = http.get(f"/api/movil/facturas/{factura.id_factura}", headers=_auth(esc.usuario)).json()

    assert Decimal(datos["subtotal"]) == Decimal("60.00")
    assert Decimal(datos["saldo_pendiente"]) == Decimal("60.00")
    assert Decimal(datos["detalles"][0]["subtotal"]) == Decimal("60.00")


def test_el_resumen_del_mes_cuenta_las_ventas_del_vendedor(http, db_session):
    esc = _con_credito(db_session, _escenario(db_session))
    _facturar_a_credito(db_session, esc)
    for recurso in ("reportes_ventas", "reportes_comisiones"):
        asignar_permiso(db_session, esc.usuario.rol, _permiso(db_session, recurso, "ver"))

    datos = http.get("/api/movil/resumen", headers=_auth(esc.usuario)).json()

    assert Decimal(datos["ventas_mes"]) == Decimal("40.00")
    assert datos["facturas_mes"] == 1
    assert datos["vencidas_cantidad"] == 0


def test_lo_disponible_descuenta_el_stock_minimo(http, db_session):
    esc = _escenario(db_session, stock=50, cantidad_minima=8)

    (item,) = http.get("/api/movil/inventario", headers=_auth(esc.usuario)).json()["items"]

    assert Decimal(item["disponible_unidades"]) == Decimal("42")
    assert Decimal(item["stock_unidades"]) == Decimal("50")


def test_estado_responde_sin_sesion(http):
    respuesta = http.get("/api/movil/estado")

    assert respuesta.status_code == 200
    assert respuesta.json()["estado"] == "ok"


def test_la_documentacion_interactiva_no_se_publica(http):
    assert http.get("/docs").status_code == 404
    assert http.get("/openapi.json").status_code == 404


def test_una_version_vieja_recibe_426_cuando_se_exige_una_minima(http, db_session, monkeypatch):
    esc = _escenario(db_session)
    monkeypatch.setenv("API_MOVIL_VERSION_MINIMA", "1.2.0")

    vieja = http.get("/api/movil/clientes", headers={**_auth(esc.usuario), "X-App-Version": "1.1.9"})
    sin_version = http.get("/api/movil/clientes", headers=_auth(esc.usuario))
    nueva = http.get("/api/movil/clientes", headers={**_auth(esc.usuario), "X-App-Version": "1.10.0"})

    assert (vieja.status_code, sin_version.status_code, nueva.status_code) == (426, 426, 200)
    assert "Actualice" in vieja.json()["detail"]
    assert http.get("/api/movil/estado").status_code == 200


def test_los_errores_de_validacion_son_una_frase(http, db_session):
    esc = _escenario(db_session)

    respuesta = http.post("/api/movil/pedidos", json=_cuerpo_pedido(esc, cantidad=0), headers=_auth(esc.usuario))

    assert respuesta.status_code == 422
    assert respuesta.json()["detail"] == "Revise estos datos: producto 1: cantidad."


def test_un_pedido_tiene_un_maximo_de_productos(http, db_session):
    esc = _escenario(db_session)
    cuerpo = _cuerpo_pedido(esc)
    cuerpo["items"] = cuerpo["items"] * 201

    respuesta = http.post("/api/movil/pedidos", json=cuerpo, headers=_auth(esc.usuario))

    assert respuesta.status_code == 422
    assert "hasta 200" in respuesta.json()["detail"]


def test_verificar_el_codigo_responde_igual_exista_o_no_el_usuario(http, db_session):
    crear_usuario(db_session, nombre_usuario="jperez")
    cuerpo = {"codigo": "000000", "nueva_clave": "NuevaClave123!"}

    existe = http.post("/api/movil/recuperar-clave/verificar", json={**cuerpo, "usuario": "jperez"})
    no_existe = http.post("/api/movil/recuperar-clave/verificar", json={**cuerpo, "usuario": "fantasma"})
    debil = {"codigo": "000000", "nueva_clave": "x"}
    existe_debil = http.post("/api/movil/recuperar-clave/verificar", json={**debil, "usuario": "jperez"})
    no_existe_debil = http.post("/api/movil/recuperar-clave/verificar", json={**debil, "usuario": "fantasma"})

    assert (existe.status_code, existe.json()) == (no_existe.status_code, no_existe.json())
    assert (existe_debil.status_code, existe_debil.json()) == (no_existe_debil.status_code, no_existe_debil.json())
