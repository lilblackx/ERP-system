"""Paso 1 y parte del 3 del flujo OC -> NR -> Compra -> Pago: crear la orden de compra y
gestionar enmiendas (cambios autorizados a una OC ya emitida). Ver migrations/0032 para el
schema y los triggers (trg_compra_oc_enmienda_autorizar, migrations/0088, aplica el efecto
de una enmienda recien cuando queda AUTORIZADA)."""

import logging
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from app.db.models import (
    CompraOC,
    CompraOCDetalle,
    CompraOCEnmienda,
    Inventario,
    ProductoPrecio,
    Proveedor,
)
from app.services.auditoria import AuditoriaService
from app.services.busqueda_sql import contiene, patron_contiene
from app.services.correlativos import siguiente_numero
from app.services.inventario import TIPO_PRECIO_UNICO, PrecioService
from app.services.paginacion import paginar
from app.services.permisos import require_permiso
from app.utils.decimal_utils import to_decimal

logger = logging.getLogger(__name__)

TIPOS_CAMBIO_ENMIENDA = {"CANTIDAD", "PRECIO", "FECHA"}


def _generar_numero_oc(session: Session) -> str:
    # Prefijo "ODC-" (no "OC-") a pedido del usuario -- mas facil de identificar que el
    # numero_compra del flujo directo (compras.py), que ya usaba "OC-" desde antes.
    return f"ODC-{siguiente_numero(session, 'orden_compra'):06d}"


def _generar_numero_enmienda(session: Session) -> str:
    return f"ENM-{siguiente_numero(session, 'enmienda_oc'):06d}"


def _aplicar_costo_y_precios_desde_oc(session: Session, item: dict) -> dict | None:
    """Vuelca a la ficha del producto lo capturado en la OC: el precio_unitario de la
    linea ES el costo (inventario.costo_producto, se refleja en el modulo Productos) y,
    si la linea trae 'precios_venta' ({precio_1, precio_2, precio_3}; None = conservar
    el valor actual de la fila), actualiza producto_precios (tipo UNICO, el unico que
    queda tras migrations/0011). Corre dentro de la transaccion de crear_oc -- si algo
    falla, la OC no queda creada. No exige 'inventario'/'editar': capturar costo y
    precio al comprar es parte del propio 'compras'/'crear_oc' (a diferencia de
    PrecioService.establecer_precio, que edita la ficha desde el modulo Productos).
    Devuelve un resumen de los cambios para la auditoria, o None si no hubo ninguno."""
    producto = session.get(Inventario, item["id_producto"])
    costo = Decimal(str(item["precio_unitario"])).quantize(Decimal("0.01"))
    precios = item.get("precios_venta")
    if precios is not None and not any(v is not None for v in precios.values()):
        precios = None
    cambios: dict = {}

    costo_anterior = producto.costo_producto
    if costo_anterior != costo:
        cambios["costo"] = {"anterior": str(costo_anterior), "nuevo": str(costo)}
        producto.costo_producto = costo

    if precios:
        fila = session.execute(
            select(ProductoPrecio)
            .where(ProductoPrecio.id_producto == producto.id_producto)
            .with_hint(ProductoPrecio, "WITH (UPDLOCK, ROWLOCK)", dialect_name="mssql")
        ).scalar_one_or_none()

        capturados = {
            campo: (None if precios.get(campo) is None else to_decimal(precios.get(campo)))
            for campo in ("precio_1", "precio_2", "precio_3")
        }
        if fila is None:
            precio_1 = capturados["precio_1"]
            if precio_1 is None or precio_1 <= 0:
                raise ValueError(
                    f"El producto '{producto.nombre_producto}' necesita Precio 1 para registrar sus precios de venta"
                )
            fila = ProductoPrecio(
                id_producto=producto.id_producto,
                tipo_precio=TIPO_PRECIO_UNICO,
                precio_1=precio_1,
                precio_2=capturados["precio_2"] or Decimal("0.00"),
                precio_3=capturados["precio_3"] or Decimal("0.00"),
                porcentaje_ganancia=PrecioService._calcular_margen(costo, precio_1),
            )
            session.add(fila)
            cambios["precios"] = {"anterior": None, "nuevo": {k: str(v) for k, v in capturados.items()}}
        else:
            anteriores = {campo: to_decimal(getattr(fila, campo)) for campo in ("precio_1", "precio_2", "precio_3")}
            nuevos = {
                campo: (capturados[campo] if capturados[campo] is not None else anteriores[campo])
                for campo in ("precio_1", "precio_2", "precio_3")
            }
            if any(nuevos[campo] != anteriores[campo] for campo in nuevos):
                for campo, valor in nuevos.items():
                    setattr(fila, campo, valor)
                fila.porcentaje_ganancia = PrecioService._calcular_margen(costo, nuevos["precio_1"])
                cambios["precios"] = {
                    "anterior": {campo: str(valor) for campo, valor in anteriores.items()},
                    "nuevo": {campo: str(valor) for campo, valor in nuevos.items()},
                }

    if not cambios:
        return None
    return {"id_producto": producto.id_producto, "cod_producto": producto.cod_producto, "cambios": cambios}


def _validar_items_oc(items: list[dict]) -> None:
    if not items:
        raise ValueError("La orden de compra debe tener al menos un item")
    for item in items:
        if not item.get("id_producto"):
            raise ValueError("Cada item requiere id_producto")
        if not item.get("cantidad_solicitada") or Decimal(str(item["cantidad_solicitada"])) <= 0:
            raise ValueError("Cada item requiere una cantidad_solicitada mayor a cero")
        if not item.get("precio_unitario") or Decimal(str(item["precio_unitario"])) <= 0:
            raise ValueError("Cada item requiere un precio_unitario mayor a cero")


class CompraOCService:
    @staticmethod
    def crear_oc(
        session: Session,
        id_proveedor: int,
        items: list[dict],
        fecha_estimada_entrega: date | None = None,
        observaciones: str | None = None,
        id_usuario: int | None = None,
    ) -> CompraOC:
        require_permiso(session, id_usuario, "compras", "crear_oc")
        _validar_items_oc(items)

        proveedor = session.get(Proveedor, id_proveedor)
        if proveedor is None:
            raise ValueError("Proveedor no encontrado")
        if proveedor.estado_proveedor != "ACTIVO":
            raise ValueError(f"El proveedor '{proveedor.nombre_razon_social}' esta inactivo")

        for id_producto in {item["id_producto"] for item in items}:
            producto = session.get(Inventario, id_producto)
            if producto is None:
                raise ValueError(f"Producto {id_producto} no encontrado")
            if producto.estado_producto != "ACTIVO":
                raise ValueError(f"El producto '{producto.nombre_producto}' esta inactivo")

        cantidad_total = sum(Decimal(str(item["cantidad_solicitada"])) for item in items)
        total_oc = sum(
            (Decimal(str(item["cantidad_solicitada"])) * Decimal(str(item["precio_unitario"])) for item in items),
            Decimal("0.00"),
        )

        oc = CompraOC(
            numero_oc=_generar_numero_oc(session),
            id_proveedor=id_proveedor,
            fecha_oc=datetime.now(),
            fecha_estimada_entrega=fecha_estimada_entrega,
            cantidad_solicitada=cantidad_total,
            total_oc=total_oc,
            observaciones=observaciones,
            id_usuario_creador=id_usuario,
        )
        session.add(oc)
        session.flush()

        for item in items:
            cantidad = Decimal(str(item["cantidad_solicitada"]))
            precio = Decimal(str(item["precio_unitario"]))
            session.add(
                CompraOCDetalle(
                    id_oc=oc.id_oc,
                    id_producto=item["id_producto"],
                    cantidad_solicitada=cantidad,
                    # cantidad_pendiente arranca igual a lo solicitado -- nada recibido
                    # todavia. trg_nota_recepcion_detalle_ins la recalcula desde la primera
                    # NR en adelante (ver migrations/0032); esta fila nunca la toca de nuevo.
                    cantidad_pendiente=cantidad,
                    precio_unitario=precio,
                    total_linea=cantidad * precio,
                )
            )

        # Costo (precio_unitario de la linea) y precios de venta capturados en la OC se
        # vuelcan a la ficha del producto en la MISMA transaccion -- si falla, la OC no
        # queda creada a medias.
        actualizaciones_productos = []
        for item in items:
            resumen = _aplicar_costo_y_precios_desde_oc(session, item)
            if resumen is not None:
                actualizaciones_productos.append(resumen)

        session.commit()
        session.refresh(oc)

        logger.info(
            "OC %s creada: proveedor=%s total=%s usuario=%s",
            oc.numero_oc,
            id_proveedor,
            oc.total_oc,
            id_usuario,
        )
        AuditoriaService.registrar_evento(
            session,
            id_usuario=id_usuario,
            accion="CREAR_OC",
            modulo="COMPRAS",
            detalle={
                "numero_oc": oc.numero_oc,
                "id_proveedor": id_proveedor,
                "total_oc": str(oc.total_oc),
            },
        )
        if actualizaciones_productos:
            AuditoriaService.registrar_evento(
                session,
                id_usuario=id_usuario,
                accion="ACTUALIZAR_PRODUCTOS_DESDE_OC",
                modulo="COMPRAS",
                detalle={"numero_oc": oc.numero_oc, "productos": actualizaciones_productos},
            )
        return oc

    @staticmethod
    def crear_enmienda(
        session: Session,
        id_oc: int,
        tipo_cambio: str,
        motivo: str,
        cantidad_nueva=None,
        precio_nuevo=None,
        fecha_entrega_nueva: date | None = None,
        observaciones: str | None = None,
        id_usuario: int | None = None,
        id_oc_detalle: int | None = None,
    ) -> CompraOCEnmienda:
        """Registra el CAMBIO PROPUESTO -- no tiene efecto hasta que autorizar_enmienda()
        la apruebe. Al autorizar, trg_compra_oc_enmienda_autorizar (migrations/0088) lo
        aplica: CANTIDAD y PRECIO sobre la LINEA indicada por id_oc_detalle (recalculando
        la cabecera de la OC: cantidad, total y estado), FECHA sobre
        compra_oc.fecha_estimada_entrega (campo unico de cabecera, no lleva linea).

        CANTIDAD no puede quedar por debajo de lo ya recibido de esa linea. PRECIO afecta
        solo lo que todavia se facture: las facturas ya hechas guardan su propio costo."""
        require_permiso(session, id_usuario, "compras", "crear_enmienda_oc")
        if tipo_cambio not in TIPOS_CAMBIO_ENMIENDA:
            raise ValueError(f"tipo_cambio debe ser uno de {TIPOS_CAMBIO_ENMIENDA}")
        if not motivo:
            raise ValueError("motivo es requerido para una enmienda")

        oc = session.get(CompraOC, id_oc)
        if oc is None:
            raise ValueError("Orden de compra no encontrada")
        if oc.estado == "ANULADA":
            raise ValueError("No se puede enmendar una orden de compra anulada")

        if tipo_cambio == "CANTIDAD" and cantidad_nueva is None:
            raise ValueError("cantidad_nueva es requerida para una enmienda de tipo CANTIDAD")
        if tipo_cambio == "PRECIO" and precio_nuevo is None:
            raise ValueError("precio_nuevo es requerido para una enmienda de tipo PRECIO")
        if tipo_cambio == "FECHA" and fecha_entrega_nueva is None:
            raise ValueError("fecha_entrega_nueva es requerida para una enmienda de tipo FECHA")

        detalle = None
        if tipo_cambio in ("CANTIDAD", "PRECIO"):
            if id_oc_detalle is None:
                raise ValueError(f"id_oc_detalle es requerido para una enmienda de tipo {tipo_cambio}")
            detalle = session.get(CompraOCDetalle, id_oc_detalle)
            if detalle is None or detalle.id_oc != id_oc:
                raise ValueError(f"La linea de OC {id_oc_detalle} no pertenece a la orden de compra {id_oc}")
            if tipo_cambio == "CANTIDAD":
                nueva = Decimal(str(cantidad_nueva))
                if nueva <= 0:
                    raise ValueError("cantidad_nueva debe ser mayor a cero")
                if nueva < detalle.cantidad_recibida:
                    raise ValueError(
                        f"La cantidad no puede quedar por debajo de lo ya recibido de esta linea "
                        f"({detalle.cantidad_recibida})"
                    )
            elif Decimal(str(precio_nuevo)) <= 0:
                raise ValueError("precio_nuevo debe ser mayor a cero")
        elif id_oc_detalle is not None:
            raise ValueError("id_oc_detalle solo aplica a enmiendas de tipo CANTIDAD o PRECIO")

        enmienda = CompraOCEnmienda(
            id_oc=id_oc,
            id_oc_detalle=id_oc_detalle,
            numero_enmienda=_generar_numero_enmienda(session),
            tipo_cambio=tipo_cambio,
            cantidad_anterior=(detalle.cantidad_solicitada if tipo_cambio == "CANTIDAD" and detalle else None),
            cantidad_nueva=(Decimal(str(cantidad_nueva)) if cantidad_nueva is not None else None),
            precio_anterior=(detalle.precio_unitario if tipo_cambio == "PRECIO" and detalle else None),
            precio_nuevo=(Decimal(str(precio_nuevo)) if precio_nuevo is not None else None),
            fecha_entrega_anterior=(oc.fecha_estimada_entrega if tipo_cambio == "FECHA" else None),
            fecha_entrega_nueva=fecha_entrega_nueva,
            motivo=motivo,
            observaciones=observaciones,
            id_usuario_solicitante=id_usuario,
        )
        session.add(enmienda)
        session.commit()
        session.refresh(enmienda)

        logger.info(
            "Enmienda %s creada para OC %s: tipo=%s usuario=%s",
            enmienda.numero_enmienda,
            oc.numero_oc,
            tipo_cambio,
            id_usuario,
        )
        AuditoriaService.registrar_evento(
            session,
            id_usuario=id_usuario,
            accion="CREAR_ENMIENDA_OC",
            modulo="COMPRAS",
            detalle={
                "numero_enmienda": enmienda.numero_enmienda,
                "id_oc": id_oc,
                "tipo_cambio": tipo_cambio,
            },
        )
        return enmienda

    @staticmethod
    def autorizar_enmienda(
        session: Session, id_enmienda: int, aprobar: bool, id_usuario: int | None = None
    ) -> CompraOCEnmienda:
        """'compras'/'autorizar_enmienda_oc' (migrations/0033) no se le otorga a ningun rol
        a proposito -- solo ADMIN (que bypassa la matriz, ver require_permiso()) puede
        autorizar enmiendas hoy. Sigue sin distinguir solicitante/autorizador a nivel de
        permisos (como si hacen descuentos/creditos/vueltos_bancarios via
        AutorizacionDialog) -- se deja para cuando este flujo tenga su propia pantalla.
        """
        require_permiso(session, id_usuario, "compras", "autorizar_enmienda_oc")
        # WITH (UPDLOCK, ROWLOCK): sin esto, dos autorizaciones concurrentes de la MISMA
        # enmienda pueden ambas leer estado_enmienda='PENDIENTE' antes de que la primera
        # comitee -- si tipo_cambio='CANTIDAD', trg_compra_oc_enmienda_autorizar
        # (migrations/0032) se dispara en ambos UPDATE y ajusta compra_oc.cantidad_solicitada
        # dos veces. Mismo patron que CajaService.abrir_caja/cerrar_caja.
        enmienda = session.execute(
            select(CompraOCEnmienda)
            .where(CompraOCEnmienda.id_enmienda == id_enmienda)
            .with_hint(CompraOCEnmienda, "WITH (UPDLOCK, ROWLOCK)", dialect_name="mssql")
        ).scalar_one_or_none()
        if enmienda is None:
            raise ValueError("Enmienda no encontrada")
        if enmienda.estado_enmienda != "PENDIENTE":
            raise ValueError(f"La enmienda ya fue {enmienda.estado_enmienda.lower()}")

        if aprobar and enmienda.tipo_cambio == "CANTIDAD" and enmienda.id_oc_detalle is not None:
            # Desde que se propuso pudo haberse recibido mas: la cantidad de la linea no
            # puede quedar por debajo de lo recibido (el trigger lo ignoraria en silencio).
            detalle = session.execute(
                select(CompraOCDetalle)
                .where(CompraOCDetalle.id_detalle == enmienda.id_oc_detalle)
                .with_hint(CompraOCDetalle, "WITH (UPDLOCK, ROWLOCK)", dialect_name="mssql")
            ).scalar_one()
            if enmienda.cantidad_nueva is not None and enmienda.cantidad_nueva < detalle.cantidad_recibida:
                raise ValueError(
                    f"No se puede autorizar: ya se recibieron {detalle.cantidad_recibida} de esta linea, "
                    f"mas que la cantidad propuesta ({enmienda.cantidad_nueva})"
                )

        enmienda.estado_enmienda = "AUTORIZADA" if aprobar else "RECHAZADA"
        enmienda.id_usuario_autorizador = id_usuario
        enmienda.fecha_autorizacion = datetime.now()
        # Si queda AUTORIZADA, trg_compra_oc_enmienda_autorizar (migrations/0088) ajusta la
        # linea (CANTIDAD/PRECIO) y la cabecera de la OC en este mismo UPDATE -- no hace
        # falta nada mas en Python.
        session.commit()
        session.refresh(enmienda)

        logger.info(
            "Enmienda %s %s por usuario=%s",
            enmienda.numero_enmienda,
            enmienda.estado_enmienda,
            id_usuario,
        )
        AuditoriaService.registrar_evento(
            session,
            id_usuario=id_usuario,
            accion="AUTORIZAR_ENMIENDA_OC",
            modulo="COMPRAS",
            detalle={
                "numero_enmienda": enmienda.numero_enmienda,
                "estado_enmienda": enmienda.estado_enmienda,
            },
        )
        return enmienda

    @staticmethod
    def listar_ocs(
        session: Session,
        texto_busqueda: str | None = None,
        estado: str | None = None,
        pagina: int = 1,
        por_pagina: int = 20,
        id_usuario: int | None = None,
        estados: tuple[str, ...] | None = None,
    ) -> dict:
        """Necesario para la pestana 'Ordenes de Compra' de app/ui/compras.py -- ningun
        paso anterior agrego un metodo de lectura (paso 3 solo tenia escritura).

        estados: filtra por varios estados a la vez. Lo usan los selectores de OC de
        "Nueva Recepcion"/"Nueva Factura" para traer solo las candidatas -- antes traian
        las 200 OC mas recientes y filtraban en Python, y una OC pendiente mas vieja no
        aparecia."""
        require_permiso(session, id_usuario, "compras", "ver")
        query = (
            session.query(CompraOC)
            .join(Proveedor, Proveedor.id_proveedor == CompraOC.id_proveedor)
            .options(joinedload(CompraOC.proveedor))
        )
        if texto_busqueda:
            like = patron_contiene(texto_busqueda)
            query = query.filter(
                contiene(session, CompraOC.numero_oc, like) | contiene(session, Proveedor.nombre_razon_social, like)
            )
        if estado:
            query = query.filter(CompraOC.estado == estado)
        if estados:
            query = query.filter(CompraOC.estado.in_(estados))

        return paginar(query, pagina, por_pagina, CompraOC.fecha_oc.desc(), CompraOC.id_oc.desc())

    @staticmethod
    def obtener_oc(session: Session, id_oc: int, id_usuario: int | None = None) -> dict:
        require_permiso(session, id_usuario, "compras", "ver")
        oc = session.get(CompraOC, id_oc)
        if oc is None:
            raise ValueError("Orden de compra no encontrada")
        detalles = session.query(CompraOCDetalle).filter(CompraOCDetalle.id_oc == id_oc).all()
        return {"oc": oc, "detalles": detalles}
