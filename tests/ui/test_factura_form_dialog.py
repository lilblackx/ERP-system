"""Tests de FacturaFormDialog tras migrar los QDoubleSpinBox/QSpinBox de la tarjeta de
carrito a NumericLineEdit: cantidad_input (QUANTITY, min_value=0.01 -- cantidad_producto
de factura_detalle es Numeric(12,2)), precio_input (AMOUNT, min_value=0.01 -- precio_unitario
es Numeric(18,2)), descuento_input (AMOUNT, sin overrides) y dias_credito_custom_input
(COUNT, min_value=1, max_value=365, suffix " dias"). Ver app/ui/factura_form_dialog.py.

A diferencia de compras.py, este dialogo NO arma la tabla del carrito con un
NumericLineEdit por fila -- cantidad/precio son campos unicos por encima de la tabla
("Agregar" los empuja a self.items, una lista de dicts) y la tabla en si solo pinta
QTableWidgetItem de solo lectura. El __init__ hace bastantes consultas de catalogo
(clientes/vendedores/productos/tasa/IVA/origenes de vuelto) -- se parchean todas a
resultados vacios/neutros via monkeypatch en vez de armar cadenas de mock de
session.query(), que no son el objeto de este test (los widgets numericos)."""

from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock

from PySide6.QtWidgets import QDialog, QMessageBox, QSizePolicy

import app.ui.factura_form_dialog as ffd
from app.ui import confirmacion
from tests.factories import (
    crear_cliente,
    crear_precio_producto,
    crear_producto,
    crear_usuario_admin,
    crear_vendedor,
    pago_contado,
)


def _mock_servicios(monkeypatch, productos=None):
    monkeypatch.setattr(ffd, "list_clientes", lambda *a, **k: {"items": []})
    monkeypatch.setattr(ffd.VendedorService, "listar", staticmethod(lambda *a, **k: {"items": []}))
    monkeypatch.setattr(
        ffd.ProductoService,
        "buscar",
        staticmethod(lambda *a, **k: {"items": productos or []}),
    )
    monkeypatch.setattr(ffd.PrecioService, "obtener_precio", staticmethod(lambda *a, **k: None))
    monkeypatch.setattr(ffd.TasaService, "obtener_tasa_actual", staticmethod(lambda *a, **k: None))
    monkeypatch.setattr(
        ffd.EmpresaService,
        "obtener_iva_vigente",
        staticmethod(lambda *a: (False, Decimal("0"))),
    )
    monkeypatch.setattr(ffd.CajaService, "listar_cajas", staticmethod(lambda *a, **k: []))
    monkeypatch.setattr(ffd.BancoService, "listar_cuentas", staticmethod(lambda *a, **k: []))


def _crear_dialogo(qtbot, monkeypatch, productos=None):
    _mock_servicios(monkeypatch, productos=productos)
    session = MagicMock()
    session.get.return_value = None
    dialogo = ffd.FacturaFormDialog(session, id_usuario=1)
    qtbot.addWidget(dialogo)
    return dialogo


def _dar_foco(qtbot, campo):
    campo.window().show()
    qtbot.waitExposed(campo.window())
    campo.setFocus()
    qtbot.waitUntil(campo.hasFocus)


def _escribir_y_perder_foco(qtbot, campo, texto):
    _dar_foco(qtbot, campo)
    qtbot.keyClicks(campo, texto)
    campo.clearFocus()


# --- cantidad_input / precio_input (fila "Agregar" del carrito) ------------------------


def test_cantidad_input_arranca_vacia(qtbot, monkeypatch):
    dialogo = _crear_dialogo(qtbot, monkeypatch)
    assert dialogo.cantidad_input.get_value() is None


def test_cantidad_input_no_admite_cero_ni_negativos(qtbot, monkeypatch):
    dialogo = _crear_dialogo(qtbot, monkeypatch)
    _escribir_y_perder_foco(qtbot, dialogo.cantidad_input, "0")
    assert dialogo.cantidad_input.get_value() == Decimal("0.01")


def test_precio_input_formatea_con_prefijo_y_miles(qtbot, monkeypatch):
    dialogo = _crear_dialogo(qtbot, monkeypatch)
    _escribir_y_perder_foco(qtbot, dialogo.precio_input, "1500,5")
    assert dialogo.precio_input.get_value() == Decimal("1500.50")
    assert dialogo.precio_input.text() == "$ 1.500,50"


def test_precio_input_no_admite_cero(qtbot, monkeypatch):
    dialogo = _crear_dialogo(qtbot, monkeypatch)
    _escribir_y_perder_foco(qtbot, dialogo.precio_input, "0")
    assert dialogo.precio_input.get_value() == Decimal("0.01")


# --- descuento_input ---------------------------------------------------------------------


def test_descuento_input_arranca_en_cero_formateado(qtbot, monkeypatch):
    dialogo = _crear_dialogo(qtbot, monkeypatch)
    assert dialogo.descuento_input.text() == "$ 0,00"
    assert dialogo.descuento_input.get_value() == Decimal("0")


def test_descuento_input_admite_valores_grandes(qtbot, monkeypatch):
    dialogo = _crear_dialogo(qtbot, monkeypatch)
    _escribir_y_perder_foco(qtbot, dialogo.descuento_input, "2500")
    assert dialogo.descuento_input.get_value() == Decimal("2500.00")


# --- dias_credito_custom_input -----------------------------------------------------------


def test_dias_credito_custom_input_rango_1_a_365(qtbot, monkeypatch):
    dialogo = _crear_dialogo(qtbot, monkeypatch)
    dialogo.dias_credito_custom_input.set_value(400)
    assert dialogo.dias_credito_custom_input.get_value() == Decimal("365")
    dialogo.dias_credito_custom_input.set_value(0)
    assert dialogo.dias_credito_custom_input.get_value() == Decimal("1")


def test_dias_credito_custom_input_muestra_sufijo(qtbot, monkeypatch):
    dialogo = _crear_dialogo(qtbot, monkeypatch)
    dialogo.dias_credito_custom_input.set_value(45)
    assert dialogo.dias_credito_custom_input.text() == "45 días"


# --- Carrito: _agregar_item usa cantidad_input.get_value()/precio_input.get_value() -------


def test_agregar_item_usa_cantidad_y_precio_tecleados(qtbot, monkeypatch):
    producto = SimpleNamespace(
        id_producto=1,
        cod_producto="PROD-1",
        nombre_producto="Producto Uno",
        cantidad_unidad=Decimal("1000.00"),
        cantidad_caja=Decimal("1.00"),
        estado_producto="ACTIVO",
        articulo_bcv=False,
    )
    dialogo = _crear_dialogo(qtbot, monkeypatch, productos=[producto])
    indice = dialogo.producto_combo.findData(1)
    assert indice >= 0
    dialogo.producto_combo.setCurrentIndex(indice)

    _escribir_y_perder_foco(qtbot, dialogo.cantidad_input, "3,5")
    _escribir_y_perder_foco(qtbot, dialogo.precio_input, "10,25")
    dialogo._agregar_item()

    assert len(dialogo.items) == 1
    item = dialogo.items[0]
    assert item["cantidad"] == 3.5
    assert item["precio_unitario"] == 10.25
    assert isinstance(item["cantidad"], float)
    assert isinstance(item["precio_unitario"], float)


def test_stock_solo_en_el_selector_no_en_el_carrito(qtbot, monkeypatch):
    producto = SimpleNamespace(
        id_producto=1,
        cod_producto="PROD-1",
        nombre_producto="Producto Uno",
        cantidad_unidad=Decimal("37.00"),
        cantidad_caja=Decimal("1.00"),
        estado_producto="ACTIVO",
        articulo_bcv=False,
    )
    dialogo = _crear_dialogo(qtbot, monkeypatch, productos=[producto])
    assert dialogo.producto_combo.itemText(0) == "PROD-1 - Producto Uno (stock: 37.00 Und)"

    dialogo.producto_combo.setCurrentIndex(dialogo.producto_combo.findData(1))
    dialogo.precio_input.set_value(Decimal("10.00"))  # sin precio, _agregar_item abre un aviso modal
    dialogo.cantidad_input.set_value(1)
    dialogo._agregar_item()

    assert dialogo.items[0]["nombre_producto"] == "PROD-1 - Producto Uno"
    assert dialogo.tabla_items.item(0, 0).text() == "PROD-1 - Producto Uno"


def test_agregar_el_mismo_producto_dos_veces_suma_en_la_misma_linea(qtbot, monkeypatch):
    """Regresion: tras agregar, se vaciaba el selector de precio; la segunda linea llevaba
    tipo_precio_seleccionado=None contra el 1 de la primera, no coincidian y se duplicaba la fila."""
    producto = SimpleNamespace(
        id_producto=1,
        cod_producto="PROD-1",
        nombre_producto="Producto Uno",
        cantidad_unidad=Decimal("1000.00"),
        cantidad_caja=Decimal("1.00"),
        estado_producto="ACTIVO",
        articulo_bcv=False,
    )
    dialogo = _crear_dialogo(qtbot, monkeypatch, productos=[producto])
    precio = SimpleNamespace(
        precio_venta=Decimal("1.50"), precio_1=Decimal("1.50"), precio_2=Decimal("1.40"), precio_3=None
    )
    monkeypatch.setattr(ffd.PrecioService, "obtener_precio", staticmethod(lambda *a, **k: precio))
    dialogo.producto_combo.setCurrentIndex(dialogo.producto_combo.findData(1))
    dialogo._on_producto_cambiado()
    dialogo.cantidad_input.set_value(1)

    dialogo._agregar_item()
    dialogo.cantidad_input.set_value(1)
    dialogo._agregar_item()
    dialogo.cantidad_input.set_value(1)
    dialogo._agregar_item()

    assert len(dialogo.items) == 1
    assert dialogo.items[0]["cantidad"] == 3
    assert dialogo.items[0]["tipo_precio_seleccionado"] == 1
    assert dialogo.precio_seleccion_combo.currentData() == 1


# --- get_data(): dias_credito_personalizados debe ser int, monto_descuento Decimal --------


def test_get_data_dias_credito_personalizados_es_int(qtbot, monkeypatch):
    dialogo = _crear_dialogo(qtbot, monkeypatch)
    indice_credito = dialogo.condicion_combo.findData("credito")
    dialogo.condicion_combo.setCurrentIndex(indice_credito)
    dialogo.chk_dias_configurados.setChecked(False)
    dialogo.dias_credito_custom_input.set_value(60)

    datos = dialogo.get_data()

    assert datos["dias_credito_personalizados"] == 60
    assert isinstance(datos["dias_credito_personalizados"], int)


def test_get_data_monto_descuento_es_decimal(qtbot, monkeypatch):
    dialogo = _crear_dialogo(qtbot, monkeypatch)
    _escribir_y_perder_foco(qtbot, dialogo.descuento_input, "99,99")

    datos = dialogo.get_data()

    assert datos["monto_descuento"] == Decimal("99.99")


# --- pagos: PagoLineaDialog.get_data() devuelve monto_moneda_origen como Decimal ----------
# desde la migracion a NumericLineEdit -- _convertir_pago_a_usd/_refrescar_tabla_pagos
# siguen siendo float de punta a punta (se suman con otros totales float), asi que deben
# aceptar un pago con monto Decimal sin romper. Bug real reportado por el usuario: agregar
# una forma de pago lanzaba "TypeError: unsupported operand type(s) for +=: 'float' and
# 'decimal.Decimal'" en _refrescar_tabla_pagos.


def _pago_usd(monto: str) -> dict:
    """Misma forma que PagoLineaDialog.get_data() para un pago en USD en efectivo."""
    return {
        "metodo_pago": "efectivo",
        "moneda": "USD",
        "monto_moneda_origen": Decimal(monto),
        "id_caja": 1,
        "id_cuenta_bancaria": None,
        "referencia": None,
    }


def test_convertir_pago_a_usd_acepta_decimal(qtbot, monkeypatch):
    dialogo = _crear_dialogo(qtbot, monkeypatch)

    resultado = dialogo._convertir_pago_a_usd(_pago_usd("50.00"))

    assert resultado == 50.0
    assert isinstance(resultado, float)


def test_refrescar_tabla_pagos_con_monto_decimal_no_lanza(qtbot, monkeypatch):
    dialogo = _crear_dialogo(qtbot, monkeypatch)
    dialogo.pagos.append(_pago_usd("125.50"))

    dialogo._refrescar_tabla_pagos()  # no debe lanzar TypeError

    assert dialogo.tabla_pagos.rowCount() == 1
    assert "125.50" in dialogo.tabla_pagos.item(0, 2).text()


# --- cliente_combo: nunca preseleccionado, boton "+" crea sin salir de la factura --------
# Pedido del usuario 2026-09-09: un cliente equivocado quedando preseleccionado sin que el
# cajero lo haya elegido a proposito es un riesgo real de facturar a quien no es.


def _cliente_fake(id_cliente: int, nombre: str) -> SimpleNamespace:
    return SimpleNamespace(
        id_cliente=id_cliente,
        nombre_razon_social=nombre,
        id_legal="J",
        identificacion_cliente="07000750",
        estado_cliente="ACTIVO",
        dias_credito=0,
    )


def test_cliente_combo_no_preselecciona_ningun_cliente(qtbot, monkeypatch):
    _mock_servicios(monkeypatch)
    monkeypatch.setattr(
        ffd,
        "list_clientes",
        lambda *a, **k: {"items": [_cliente_fake(1, "Cliente Prueba")]},
    )
    session = MagicMock()
    session.get.return_value = None
    dialogo = ffd.FacturaFormDialog(session, id_usuario=1)
    qtbot.addWidget(dialogo)

    assert dialogo.cliente_combo.itemText(0) == "Seleccione un cliente…"
    assert dialogo.cliente_combo.currentIndex() == 0
    assert dialogo.cliente_combo.currentData() is None


def test_abrir_nuevo_cliente_lo_deja_seleccionado_sin_perder_la_factura(qtbot, monkeypatch):
    _mock_servicios(monkeypatch)
    monkeypatch.setattr(ffd, "list_clientes", lambda *a, **k: {"items": []})
    session = MagicMock()
    session.get.return_value = None
    dialogo = ffd.FacturaFormDialog(session, id_usuario=1)
    qtbot.addWidget(dialogo)

    # Simula que el cajero ya venia escribiendo algo en la busqueda de cliente cuando
    # decide crear uno nuevo -- no debe sobrevivir a la seleccion final.
    dialogo.cliente_buscar_input.setText("algo que no matchea")

    nuevo = _cliente_fake(555, "Cliente Nuevo, C.A.")

    dialogo_cliente_mock = MagicMock()
    dialogo_cliente_mock.exec.return_value = ffd.QDialog.DialogCode.Accepted
    dialogo_cliente_mock.get_data.return_value = {
        "codigo_cliente": "CLI-099",
        "nombre_razon_social": nuevo.nombre_razon_social,
        "id_legal": "J",
        "identificacion_cliente": "07000750",
    }
    monkeypatch.setattr(ffd, "ClienteFormDialog", lambda *a, **k: dialogo_cliente_mock)
    monkeypatch.setattr(ffd, "create_cliente", lambda session, **datos: nuevo)
    monkeypatch.setattr(
        ffd,
        "list_clientes",
        lambda session, texto, **k: {"items": [nuevo]} if texto == nuevo.nombre_razon_social else {"items": []},
    )

    dialogo._abrir_nuevo_cliente()

    assert dialogo.cliente_buscar_input.text() == nuevo.nombre_razon_social
    assert dialogo.cliente_combo.currentData() == nuevo.id_cliente


def test_filtrar_clientes_abre_el_desplegable_con_resultados(qtbot, monkeypatch):
    """Sacar la preseleccion automatica (test de arriba) dejo el combo siempre mostrando
    "Seleccione un cliente…" cerrado, sin ninguna senal de que la busqueda encontro algo
    -- reportado por el usuario: "la barra de busqueda parece que no funciona, no me
    muestra ninguna sugerencia cuando escribo". Fix: abrir el desplegable con las
    coincidencias (sin seleccionar ninguna) cuando el debounce de tipeo repuebla el
    combo."""
    _mock_servicios(monkeypatch)
    monkeypatch.setattr(
        ffd,
        "list_clientes",
        lambda *a, **k: {"items": [_cliente_fake(1, "Cliente Prueba")]},
    )
    session = MagicMock()
    session.get.return_value = None
    dialogo = ffd.FacturaFormDialog(session, id_usuario=1)
    qtbot.addWidget(dialogo)

    llamadas = []
    monkeypatch.setattr(type(dialogo.cliente_combo), "showPopup", lambda self: llamadas.append(True))

    dialogo.cliente_buscar_input.setText("prueba")
    qtbot.wait(ffd.DEBOUNCE_BUSQUEDA_MS + 50)

    assert llamadas == [True]
    assert dialogo.cliente_combo.currentData() is None


def test_enter_con_un_solo_resultado_lo_selecciona_y_avanza_foco(qtbot, monkeypatch):
    """Enter sigue siendo una accion explicita e inequivoca del cajero (a diferencia de
    tipear, que solo abre sugerencias) -- con un unico resultado, seleccionarlo y saltar
    a la busqueda de producto restaura el flujo rapido sin mouse documentado en
    _on_cliente_buscar_return_pressed."""
    _mock_servicios(monkeypatch)
    monkeypatch.setattr(
        ffd,
        "list_clientes",
        lambda *a, **k: {"items": [_cliente_fake(7, "Unico Cliente")]},
    )
    session = MagicMock()
    session.get.return_value = None
    dialogo = ffd.FacturaFormDialog(session, id_usuario=1)
    qtbot.addWidget(dialogo)

    dialogo.show()
    qtbot.waitExposed(dialogo)
    dialogo.cliente_buscar_input.setText("Unico")
    dialogo._on_cliente_buscar_return_pressed()
    qtbot.waitUntil(dialogo.producto_buscar_input.hasFocus)

    assert dialogo.cliente_combo.currentData() == 7


def test_enter_con_varios_resultados_abre_desplegable_sin_seleccionar(qtbot, monkeypatch):
    _mock_servicios(monkeypatch)
    monkeypatch.setattr(
        ffd,
        "list_clientes",
        lambda *a, **k: {"items": [_cliente_fake(1, "Cliente Uno"), _cliente_fake(2, "Cliente Dos")]},
    )
    session = MagicMock()
    session.get.return_value = None
    dialogo = ffd.FacturaFormDialog(session, id_usuario=1)
    qtbot.addWidget(dialogo)

    llamadas = []
    monkeypatch.setattr(type(dialogo.cliente_combo), "showPopup", lambda self: llamadas.append(True))

    dialogo.cliente_buscar_input.setText("Cliente")
    dialogo._on_cliente_buscar_return_pressed()

    assert dialogo.cliente_combo.currentData() is None
    assert llamadas == [True]


def test_abrir_nuevo_cliente_cancelado_no_cambia_nada(qtbot, monkeypatch):
    _mock_servicios(monkeypatch)
    monkeypatch.setattr(ffd, "list_clientes", lambda *a, **k: {"items": []})
    session = MagicMock()
    session.get.return_value = None
    dialogo = ffd.FacturaFormDialog(session, id_usuario=1)
    qtbot.addWidget(dialogo)

    dialogo_cliente_mock = MagicMock()
    dialogo_cliente_mock.exec.return_value = ffd.QDialog.DialogCode.Rejected
    monkeypatch.setattr(ffd, "ClienteFormDialog", lambda *a, **k: dialogo_cliente_mock)
    creado = MagicMock()
    monkeypatch.setattr(ffd, "create_cliente", creado)

    dialogo._abrir_nuevo_cliente()

    creado.assert_not_called()
    assert dialogo.cliente_combo.currentData() is None


# --- _tarea_emitir_factura: corre en el QThread de QueryWorker (hallazgo 2.5/#7 de la ---
# auditoria -- emitir_factura() ya no bloquea el hilo de UI). Es una funcion de modulo sin
# dependencias de Qt (solo session + datos primitivos), asi que se prueba igual que un
# metodo de servicio, contra la base de datos real de test (no MagicMock).


def test_tarea_emitir_factura_ok_devuelve_factura(db_session):
    admin = crear_usuario_admin(db_session)
    vendedor = crear_vendedor(db_session)
    producto = crear_producto(db_session, cantidad_unidad=50)
    crear_precio_producto(db_session, producto, "20.00")
    cliente = crear_cliente(db_session)

    resultado = ffd._tarea_emitir_factura(
        db_session,
        id_usuario=admin.id_usuario,
        id_cliente=cliente.id_cliente,
        id_vendedor=vendedor.id_vendedor,
        condicion_pago="contado",
        pagos=pago_contado(db_session),
        items=[
            {
                "id_producto": producto.id_producto,
                "cantidad": 5,
                "precio_unitario": "20.00",
            }
        ],
        fecha_vencimiento=None,
        observaciones=None,
        monto_descuento=Decimal("0.00"),
        motivo_descuento=None,
        id_autorizador_descuento=None,
        dias_credito_personalizados=None,
        motivo_dias_credito=None,
        id_autorizador_dias_credito=None,
        metodo_vuelto=None,
        id_caja_vuelto=None,
        id_cuenta_bancaria_vuelto=None,
        referencia_vuelto=None,
        id_autorizador_vuelto=None,
    )

    assert resultado["ok"] is True
    assert resultado["factura"].total_venta == Decimal("100.00")
    # id/numero llegan como valores simples: el caller no puede leer `factura` (la sesion del hilo
    # ya esta cerrada y el objeto expirado) sin DetachedInstanceError.
    assert resultado["id_factura"] == resultado["factura"].id_factura
    assert resultado["numero_factura"] == resultado["factura"].numero_factura


def test_tarea_emitir_factura_value_error_devuelve_mensaje_sin_lanzar(db_session):
    admin = crear_usuario_admin(db_session)
    vendedor = crear_vendedor(db_session)
    producto = crear_producto(db_session)
    cliente = crear_cliente(db_session)

    resultado = ffd._tarea_emitir_factura(
        db_session,
        id_usuario=admin.id_usuario,
        id_cliente=cliente.id_cliente,
        id_vendedor=vendedor.id_vendedor,
        condicion_pago="otra",
        items=[
            {
                "id_producto": producto.id_producto,
                "cantidad": 1,
                "precio_unitario": "20.00",
            }
        ],
    )

    assert resultado == {
        "ok": False,
        "titulo": "No se pudo emitir la factura",
        "mensaje": "condicion_pago debe ser 'contado' o 'credito'",
    }


def test_tarea_emitir_factura_sin_permiso_devuelve_mensaje_sin_lanzar(db_session):
    producto = crear_producto(db_session)
    cliente = crear_cliente(db_session)

    resultado = ffd._tarea_emitir_factura(
        db_session,
        id_usuario=None,
        id_cliente=cliente.id_cliente,
        id_vendedor=None,
        condicion_pago="contado",
        pagos=pago_contado(db_session),
        items=[
            {
                "id_producto": producto.id_producto,
                "cantidad": 1,
                "precio_unitario": "20.00",
            }
        ],
    )

    assert resultado == {
        "ok": False,
        "titulo": "Sin permiso",
        "mensaje": "No tienes permiso para emitir facturas.",
    }


# --- _validar_y_aceptar: manejo async del resultado del worker (mismo hallazgo 2.5) -----
# Se prueban los handlers/guardas directo (sin levantar un QThread real ni pegarle a la
# base de datos) -- lo que importa aca es el cableado de señales/estado de UI, no
# VentaService.emitir_factura en si (ya cubierto arriba y en test_ventas.py).


def test_iniciar_y_finalizar_emision_ui_alternan_estado(qtbot, monkeypatch):
    dialogo = _crear_dialogo(qtbot, monkeypatch)

    dialogo._iniciar_emision_ui()
    assert dialogo._emitiendo_factura is True
    assert dialogo.btn_emitir.isEnabled() is False
    assert dialogo.btn_cancelar.isEnabled() is False
    assert ffd.QApplication.overrideCursor() is not None

    dialogo._finalizar_emision_ui()
    assert dialogo._emitiendo_factura is False
    assert dialogo.btn_emitir.isEnabled() is True
    assert dialogo.btn_cancelar.isEnabled() is True
    assert ffd.QApplication.overrideCursor() is None


def test_reject_bloqueado_mientras_emite_factura(qtbot, monkeypatch):
    dialogo = _crear_dialogo(qtbot, monkeypatch)
    llamadas = []
    monkeypatch.setattr(ffd.QDialog, "reject", lambda self: llamadas.append(True))

    dialogo._emitiendo_factura = True
    dialogo.reject()
    assert llamadas == []

    dialogo._emitiendo_factura = False
    dialogo.reject()
    assert llamadas == [True]


def test_close_event_bloqueado_mientras_emite_factura(qtbot, monkeypatch):
    dialogo = _crear_dialogo(qtbot, monkeypatch)
    llamadas = []
    monkeypatch.setattr(ffd.QDialog, "closeEvent", lambda self, event: llamadas.append(event))
    evento = MagicMock()

    dialogo._emitiendo_factura = True
    dialogo.closeEvent(evento)
    evento.ignore.assert_called_once()
    assert llamadas == []

    dialogo._emitiendo_factura = False
    dialogo.closeEvent(evento)
    assert llamadas == [evento]


def test_on_resultado_emitir_factura_ok_acepta_dialogo(qtbot, monkeypatch):
    dialogo = _crear_dialogo(qtbot, monkeypatch)
    dialogo._iniciar_emision_ui()
    aceptado = []
    monkeypatch.setattr(dialogo, "accept", lambda: aceptado.append(True))
    factura_fake = SimpleNamespace(id_factura=1, numero_factura="F-000001")

    dialogo._on_resultado_emitir_factura({"ok": True, "factura": factura_fake})

    assert dialogo.factura_emitida is factura_fake
    assert aceptado == [True]
    assert dialogo._emitiendo_factura is False
    assert dialogo.btn_emitir.isEnabled() is True


def test_on_resultado_emitir_factura_guarda_id_y_numero_como_valores_simples(qtbot, monkeypatch):
    dialogo = _crear_dialogo(qtbot, monkeypatch)
    dialogo._iniciar_emision_ui()
    monkeypatch.setattr(dialogo, "accept", lambda: None)

    dialogo._on_resultado_emitir_factura(
        {"ok": True, "factura": object(), "id_factura": 7, "numero_factura": "FV-000007"}
    )

    assert dialogo.id_factura_emitida == 7
    assert dialogo.numero_factura_emitida == "FV-000007"


def test_on_resultado_emitir_factura_fallo_muestra_mensaje_y_no_cierra(qtbot, monkeypatch):
    dialogo = _crear_dialogo(qtbot, monkeypatch)
    dialogo._iniciar_emision_ui()
    avisos = []
    monkeypatch.setattr(ffd.MessageBox, "warning", lambda *a, **k: avisos.append((a, k)))
    aceptado = []
    monkeypatch.setattr(dialogo, "accept", lambda: aceptado.append(True))

    dialogo._on_resultado_emitir_factura(
        {
            "ok": False,
            "titulo": "Sin permiso",
            "mensaje": "No tienes permiso para emitir facturas.",
        }
    )

    assert dialogo.factura_emitida is None
    assert aceptado == []
    assert dialogo._emitiendo_factura is False
    assert dialogo.btn_emitir.isEnabled() is True
    assert len(avisos) == 1
    assert avisos[0][0][1:] == (
        "Sin permiso",
        "No tienes permiso para emitir facturas.",
    )


def test_on_error_emitir_factura_muestra_mensaje_generico(qtbot, monkeypatch):
    dialogo = _crear_dialogo(qtbot, monkeypatch)
    dialogo._iniciar_emision_ui()
    avisos = []
    monkeypatch.setattr(ffd.MessageBox, "critical", lambda *a, **k: avisos.append((a, k)))

    dialogo._on_error_emitir_factura("TCP Provider: conexion perdida")

    assert dialogo._emitiendo_factura is False
    assert dialogo.btn_emitir.isEnabled() is True
    assert avisos[0][0][1:] == ("Error", "No se pudo emitir la factura.")


def test_falta_muestra_tambien_el_equivalente_en_bs(qtbot, monkeypatch):
    dialogo = _crear_dialogo(qtbot, monkeypatch)
    dialogo._tasa_vigente = {"tasa_bcv": Decimal("36.50"), "tasa_cop": None}
    monkeypatch.setattr(dialogo, "_total_factura_actual", lambda: 1.50)
    dialogo.pagos.append(_pago_usd("1.00"))

    dialogo._refrescar_tabla_pagos()

    assert dialogo.lbl_total_pagos.text().endswith("Falta: $0.50 · Bs 18,25")


def test_falta_sin_tasa_vigente_muestra_solo_usd(qtbot, monkeypatch):
    dialogo = _crear_dialogo(qtbot, monkeypatch)
    dialogo._tasa_vigente = None
    monkeypatch.setattr(dialogo, "_total_factura_actual", lambda: 1.50)
    dialogo.pagos.append(_pago_usd("1.00"))

    dialogo._refrescar_tabla_pagos()

    assert dialogo.lbl_total_pagos.text().endswith("Falta: $0.50")


def test_resumen_de_pagos_solo_visible_en_la_pestana_de_pagos(qtbot, monkeypatch):
    dialogo = _crear_dialogo(qtbot, monkeypatch)
    dialogo.show()

    assert not dialogo.resumen_pagos.isVisible()
    dialogo.tabs.setCurrentIndex(dialogo._idx_tab_pagos)
    assert dialogo.resumen_pagos.isVisible()
    dialogo.tabs.setCurrentIndex(0)
    assert not dialogo.resumen_pagos.isVisible()


def test_pestana_oculta_no_impone_su_alto_minimo(qtbot, monkeypatch):
    """Sin esto la pestana de pagos heredaba el alto minimo de la de Factura y el dialogo
    mostraba scroll en pantallas chicas aunque los pagos cupieran."""
    dialogo = _crear_dialogo(qtbot, monkeypatch)
    ignorada = QSizePolicy.Policy.Ignored

    assert dialogo.tabs.widget(dialogo._idx_tab_pagos).sizePolicy().verticalPolicy() == ignorada
    dialogo.tabs.setCurrentIndex(dialogo._idx_tab_pagos)
    assert dialogo.tabs.widget(0).sizePolicy().verticalPolicy() == ignorada
    assert dialogo.tabs.widget(dialogo._idx_tab_pagos).sizePolicy().verticalPolicy() != ignorada


def test_volver_a_contado_quita_la_alerta_de_cliente_sin_credito_y_habilita_el_boton(qtbot, monkeypatch):
    """Regresion: _toggle_credito no re-evaluaba _actualizar_alerta_credito, asi que el aviso
    "no tiene dias de credito" y el boton deshabilitado quedaban pegados al volver a Contado."""
    _mock_servicios(monkeypatch)
    monkeypatch.setattr(
        ffd,
        "list_clientes",
        lambda *a, **k: {"items": [_cliente_fake(1, "Cliente Prueba")]},
    )
    session = MagicMock()
    session.get.return_value = None
    dialogo = ffd.FacturaFormDialog(session, id_usuario=1)
    qtbot.addWidget(dialogo)
    dialogo.show()
    dialogo.cliente_combo.setCurrentIndex(dialogo.cliente_combo.findData(1))

    dialogo.condicion_combo.setCurrentIndex(dialogo.condicion_combo.findData("credito"))
    assert dialogo.lbl_alerta_credito.isVisible()
    assert not dialogo.btn_emitir.isEnabled()

    dialogo.condicion_combo.setCurrentIndex(dialogo.condicion_combo.findData("contado"))
    assert not dialogo.lbl_alerta_credito.isVisible()
    assert dialogo.btn_emitir.isEnabled()


# ── Vendedor autoasignado desde el cliente ───────────────────────────────────


def _dialogo_con_clientes_y_vendedores(qtbot, monkeypatch, clientes):
    dialogo = _crear_dialogo(qtbot, monkeypatch)
    dialogo._clientes = clientes
    dialogo.cliente_combo.blockSignals(True)
    dialogo.cliente_combo.clear()
    dialogo.cliente_combo.addItem("Seleccione un cliente", None)
    for cliente in clientes:
        dialogo.cliente_combo.addItem(cliente.nombre_razon_social, cliente.id_cliente)
    dialogo.cliente_combo.blockSignals(False)
    dialogo.vendedor_combo.clear()
    dialogo.vendedor_combo.addItem("Vendedor A", 10)
    dialogo.vendedor_combo.addItem("Vendedor B", 20)
    dialogo.vendedor_combo.setCurrentIndex(0)
    dialogo.vendedor_combo.setEnabled(True)
    return dialogo


def _cliente_con_vendedor(id_cliente, nombre, vendedor_cliente):
    return SimpleNamespace(
        id_cliente=id_cliente,
        nombre_razon_social=nombre,
        dias_credito=0,
        vendedor_cliente=vendedor_cliente,
        limite_credito=Decimal("0"),
    )


def test_al_elegir_un_cliente_se_selecciona_su_vendedor_y_se_bloquea_el_combo(qtbot, monkeypatch):
    dialogo = _dialogo_con_clientes_y_vendedores(
        qtbot, monkeypatch, [_cliente_con_vendedor(1, "Cliente Uno", vendedor_cliente=20)]
    )

    dialogo.cliente_combo.setCurrentIndex(dialogo.cliente_combo.findData(1))

    assert dialogo.vendedor_combo.currentData() == 20
    assert not dialogo.vendedor_combo.isEnabled()


def test_al_volver_a_sin_cliente_el_combo_de_vendedor_se_habilita(qtbot, monkeypatch):
    dialogo = _dialogo_con_clientes_y_vendedores(
        qtbot, monkeypatch, [_cliente_con_vendedor(1, "Cliente Uno", vendedor_cliente=20)]
    )
    dialogo.cliente_combo.setCurrentIndex(dialogo.cliente_combo.findData(1))

    dialogo.cliente_combo.setCurrentIndex(0)

    assert dialogo.vendedor_combo.isEnabled()


def test_cambiar_de_cliente_cambia_el_vendedor_asignado(qtbot, monkeypatch):
    dialogo = _dialogo_con_clientes_y_vendedores(
        qtbot,
        monkeypatch,
        [
            _cliente_con_vendedor(1, "Cliente Uno", vendedor_cliente=20),
            _cliente_con_vendedor(2, "Cliente Dos", vendedor_cliente=10),
        ],
    )

    dialogo.cliente_combo.setCurrentIndex(dialogo.cliente_combo.findData(1))
    assert dialogo.vendedor_combo.currentData() == 20

    dialogo.cliente_combo.setCurrentIndex(dialogo.cliente_combo.findData(2))
    assert dialogo.vendedor_combo.currentData() == 10


def test_cliente_con_vendedor_que_no_esta_en_el_combo_conserva_la_seleccion_previa(qtbot, monkeypatch):
    """Vendedor inactivo / no listado: findData devuelve -1 y no debe romper ni dejar el
    combo en blanco."""
    dialogo = _dialogo_con_clientes_y_vendedores(
        qtbot, monkeypatch, [_cliente_con_vendedor(1, "Cliente Uno", vendedor_cliente=999)]
    )

    dialogo.cliente_combo.setCurrentIndex(dialogo.cliente_combo.findData(1))

    assert dialogo.vendedor_combo.currentData() == 10


def test_cliente_sin_vendedor_asignado_no_cambia_la_seleccion_ni_revienta(qtbot, monkeypatch):
    dialogo = _dialogo_con_clientes_y_vendedores(
        qtbot, monkeypatch, [_cliente_con_vendedor(1, "Cliente Uno", vendedor_cliente=None)]
    )
    dialogo.vendedor_combo.setCurrentIndex(1)

    dialogo.cliente_combo.setCurrentIndex(dialogo.cliente_combo.findData(1))

    assert dialogo.vendedor_combo.currentData() == 20


# --- Articulo BCV: el porcentaje BCV de la factura no le aplica (migrations/0079) -----


def _producto_catalogo(id_producto, articulo_bcv):
    return SimpleNamespace(
        id_producto=id_producto,
        cod_producto=f"P-{id_producto}",
        nombre_producto=f"Producto {id_producto}",
        cantidad_unidad=Decimal("100"),
        cantidad_caja=Decimal("0"),
        cantidad_caja_total=Decimal("0"),
        estado_producto="ACTIVO",
        articulo_bcv=articulo_bcv,
    )


def _dialogo_con_articulos(qtbot, monkeypatch):
    """Catalogo con un articulo normal (id 1) y un Articulo BCV (id 2), ambos con Precio 1 = 10.00."""
    productos = [_producto_catalogo(1, False), _producto_catalogo(2, True)]
    dialogo = _crear_dialogo(qtbot, monkeypatch, productos=productos)
    precio = SimpleNamespace(precio_1=10.0, precio_2=None, precio_3=None, precio_venta=10.0)
    monkeypatch.setattr(ffd.PrecioService, "obtener_precio", staticmethod(lambda *a, **k: precio))
    return dialogo


def _activar_porcentaje_bcv(dialogo, porcentaje):
    dialogo.chk_porcentaje_bcv.setChecked(True)
    _cambiar_porcentaje_bcv(dialogo, porcentaje)


def _cambiar_porcentaje_bcv(dialogo, porcentaje):
    dialogo.porcentaje_bcv_input.set_value(porcentaje)
    dialogo._on_porcentaje_bcv_cambiado()  # lo dispara el campo al terminar de editarse


def _seleccionar(dialogo, id_producto):
    dialogo.producto_combo.setCurrentIndex(dialogo.producto_combo.findData(id_producto))
    dialogo._on_producto_cambiado()
    # El campo arranca vacio (ver test_cantidad_input_arranca_vacia): para agregar hay
    # que fijar la cantidad explicitamente, igual que haria el cajero.
    dialogo.cantidad_input.set_value(1)


def test_articulo_normal_lleva_el_porcentaje_bcv(qtbot, monkeypatch):
    dialogo = _dialogo_con_articulos(qtbot, monkeypatch)
    _activar_porcentaje_bcv(dialogo, 10)
    _seleccionar(dialogo, 1)
    assert float(dialogo.precio_input.get_value()) == 11.0
    assert dialogo.precio_seleccion_combo.itemText(0) == "Precio 1: $11.00"


def test_articulo_bcv_queda_con_su_precio_guardado(qtbot, monkeypatch):
    dialogo = _dialogo_con_articulos(qtbot, monkeypatch)
    _activar_porcentaje_bcv(dialogo, 10)
    _seleccionar(dialogo, 2)
    assert float(dialogo.precio_input.get_value()) == 10.0
    assert dialogo.precio_seleccion_combo.itemText(0) == "Precio 1: $10.00"


def test_el_combo_marca_los_articulos_bcv(qtbot, monkeypatch):
    dialogo = _dialogo_con_articulos(qtbot, monkeypatch)
    assert "Artículo BCV" not in dialogo.producto_combo.itemText(dialogo.producto_combo.findData(1))
    assert dialogo.producto_combo.itemText(dialogo.producto_combo.findData(2)).endswith("· Artículo BCV")


def test_carrito_mixto_reprecia_solo_los_articulos_normales(qtbot, monkeypatch):
    dialogo = _dialogo_con_articulos(qtbot, monkeypatch)
    for id_producto in (1, 2):
        _seleccionar(dialogo, id_producto)
        dialogo._agregar_item()
    assert [i["precio_unitario"] for i in dialogo.items] == [10.0, 10.0]

    _activar_porcentaje_bcv(dialogo, 10)
    assert [round(i["precio_unitario"], 2) for i in dialogo.items] == [11.0, 10.0]

    _cambiar_porcentaje_bcv(dialogo, 20)
    assert [round(i["precio_unitario"], 2) for i in dialogo.items] == [12.0, 10.0]

    dialogo.chk_porcentaje_bcv.setChecked(False)
    dialogo._on_porcentaje_bcv_cambiado()
    assert [round(i["precio_unitario"], 2) for i in dialogo.items] == [10.0, 10.0]


def test_articulo_bcv_agregado_con_porcentaje_conserva_su_precio_base(qtbot, monkeypatch):
    dialogo = _dialogo_con_articulos(qtbot, monkeypatch)
    _activar_porcentaje_bcv(dialogo, 10)
    for id_producto in (1, 2):
        _seleccionar(dialogo, id_producto)
        dialogo._agregar_item()
    normal, articulo_bcv = dialogo.items
    assert (round(normal["precio_unitario"], 2), round(normal["precio_base"], 2)) == (11.0, 10.0)
    assert (articulo_bcv["precio_unitario"], articulo_bcv["precio_base"]) == (10.0, 10.0)


def test_producto_fuera_del_catalogo_busca_la_marca_en_la_base(qtbot, monkeypatch):
    dialogo = _dialogo_con_articulos(qtbot, monkeypatch)
    dialogo.session.get.return_value = SimpleNamespace(articulo_bcv=True)
    assert dialogo._es_articulo_bcv(999) is True
    assert dialogo._es_articulo_bcv(None) is False


# --- "¿Desea mantener el pedido?" al cerrar con items en el carrito --------------------


def _con_un_item(qtbot, monkeypatch, id_usuario=1):
    """Dialogo (del usuario `id_usuario`) con un articulo normal ya en el carrito."""
    dialogo = _dialogo_con_articulos(qtbot, monkeypatch)
    dialogo.id_usuario = id_usuario
    _seleccionar(dialogo, 1)
    dialogo._agregar_item()
    assert len(dialogo.items) == 1
    return dialogo


def _responder_pregunta(monkeypatch, boton):
    preguntas = []

    def _preguntar(parent, resumen):
        preguntas.append((parent, resumen.titulo, resumen.mensaje))
        return boton == QMessageBox.StandardButton.Yes

    monkeypatch.setattr(confirmacion, "_preguntar", _preguntar)
    return preguntas


def _precio_lista(monkeypatch, precio_venta):
    """Fija el precio de lista vigente que devuelve PrecioService (None = producto sin precio)."""
    precio = SimpleNamespace(precio_1=precio_venta, precio_2=None, precio_3=None, precio_venta=precio_venta)
    monkeypatch.setattr(
        ffd.PrecioService, "obtener_precio", staticmethod(lambda *a, **k: precio if precio_venta else None)
    )


def _abrir_otro(qtbot, monkeypatch, id_usuario, precio_venta=10.0):
    """Un dialogo nuevo, como el que crea el panel en cada apertura de Nueva Factura."""
    _mock_servicios(monkeypatch, productos=[_producto_catalogo(1, False)])
    _precio_lista(monkeypatch, precio_venta)
    session = MagicMock()
    session.get.return_value = None
    dialogo = ffd.FacturaFormDialog(session, id_usuario=id_usuario)
    qtbot.addWidget(dialogo)
    return dialogo


def test_cerrar_sin_items_no_pregunta_por_el_pedido(qtbot, monkeypatch):
    preguntas = _responder_pregunta(monkeypatch, QMessageBox.StandardButton.Yes)
    dialogo = _crear_dialogo(qtbot, monkeypatch)
    dialogo.reject()
    assert preguntas == []
    assert ffd.FacturaFormDialog._pedido_guardado is None


def test_cerrar_con_items_pregunta_y_si_guarda_el_pedido(qtbot, monkeypatch):
    dialogo = _con_un_item(qtbot, monkeypatch)
    preguntas = _responder_pregunta(monkeypatch, QMessageBox.StandardButton.Yes)
    dialogo.reject()
    assert len(preguntas) == 1
    assert dialogo.result() == QDialog.DialogCode.Rejected

    reabierto = _abrir_otro(qtbot, monkeypatch, id_usuario=1)
    assert [i["cantidad"] for i in reabierto.items] == [1]
    assert reabierto.items == dialogo.items
    assert reabierto.items[0] is not dialogo.items[0]  # copia: editar uno no toca el otro
    assert reabierto.tabla_items.rowCount() == 1


def test_el_pedido_restaurado_se_consume_una_sola_vez(qtbot, monkeypatch):
    dialogo = _con_un_item(qtbot, monkeypatch)
    _responder_pregunta(monkeypatch, QMessageBox.StandardButton.Yes)
    dialogo.reject()

    assert _abrir_otro(qtbot, monkeypatch, id_usuario=1).items
    assert _abrir_otro(qtbot, monkeypatch, id_usuario=1).items == []


def test_cerrar_con_items_y_responder_no_descarta_el_pedido(qtbot, monkeypatch):
    dialogo = _con_un_item(qtbot, monkeypatch)
    _responder_pregunta(monkeypatch, QMessageBox.StandardButton.No)
    dialogo.reject()
    assert dialogo.result() == QDialog.DialogCode.Rejected  # el dialogo se cierra igual
    assert _abrir_otro(qtbot, monkeypatch, id_usuario=1).items == []


def test_otro_usuario_no_hereda_el_pedido_guardado(qtbot, monkeypatch):
    dialogo = _con_un_item(qtbot, monkeypatch, id_usuario=1)
    _responder_pregunta(monkeypatch, QMessageBox.StandardButton.Yes)
    dialogo.reject()

    otro_cajero = _abrir_otro(qtbot, monkeypatch, id_usuario=2)
    assert otro_cajero.items == []


def test_el_pedido_de_un_usuario_sigue_esperandolo_si_otro_abre_primero(qtbot, monkeypatch):
    dialogo = _con_un_item(qtbot, monkeypatch, id_usuario=1)
    _responder_pregunta(monkeypatch, QMessageBox.StandardButton.Yes)
    dialogo.reject()

    _abrir_otro(qtbot, monkeypatch, id_usuario=2)  # no lo toca ni lo consume
    de_vuelta = _abrir_otro(qtbot, monkeypatch, id_usuario=1)
    assert len(de_vuelta.items) == 1


def test_aceptar_la_factura_descarta_el_pedido_guardado(qtbot, monkeypatch):
    dialogo = _crear_dialogo(qtbot, monkeypatch)
    ffd.FacturaFormDialog._pedido_guardado = (2, [{"cantidad": 1}])  # de otro usuario: no se restaura aqui
    dialogo.accept()
    assert ffd.FacturaFormDialog._pedido_guardado is None


def test_cerrar_mientras_se_emite_no_pregunta_por_el_pedido(qtbot, monkeypatch):
    dialogo = _con_un_item(qtbot, monkeypatch)
    preguntas = _responder_pregunta(monkeypatch, QMessageBox.StandardButton.Yes)
    dialogo._emitiendo_factura = True
    dialogo.reject()  # reject() ya esta bloqueado mientras emite
    dialogo.done(QDialog.DialogCode.Rejected)
    assert preguntas == []


def _guardar_pedido(qtbot, monkeypatch, id_usuario=1):
    dialogo = _con_un_item(qtbot, monkeypatch, id_usuario=id_usuario)
    _responder_pregunta(monkeypatch, QMessageBox.StandardButton.Yes)
    dialogo.reject()
    return dialogo


def _capturar_avisos(monkeypatch):
    avisos = []
    monkeypatch.setattr(ffd.MessageBox, "warning", staticmethod(lambda *a, **k: avisos.append(a)))
    return avisos


def test_pedido_restaurado_con_la_lista_cambiada_descarta_la_linea_y_avisa(qtbot, monkeypatch):
    _guardar_pedido(qtbot, monkeypatch)
    avisos = _capturar_avisos(monkeypatch)

    reabierto = _abrir_otro(qtbot, monkeypatch, id_usuario=1, precio_venta=12.0)  # subio de 10 a 12
    assert reabierto.items == []
    assert reabierto.tabla_items.rowCount() == 0

    reabierto.show()
    qtbot.waitUntil(lambda: len(avisos) == 1)
    assert "P-1 - Producto 1" in avisos[0][2] and "cambió" in avisos[0][2]


def test_pedido_con_la_lista_igual_se_restaura_sin_avisos(qtbot, monkeypatch):
    _guardar_pedido(qtbot, monkeypatch)
    avisos = _capturar_avisos(monkeypatch)

    reabierto = _abrir_otro(qtbot, monkeypatch, id_usuario=1, precio_venta=10.0)
    reabierto.show()
    qtbot.waitExposed(reabierto)
    qtbot.wait(50)
    assert len(reabierto.items) == 1
    assert avisos == []


def test_precio_editado_a_mano_se_respeta_si_la_lista_no_cambio(qtbot, monkeypatch):
    dialogo = _con_un_item(qtbot, monkeypatch)
    dialogo.items[0]["precio_unitario"] = 8.0  # descuento puesto por el cajero (la lista sigue en 10)
    _responder_pregunta(monkeypatch, QMessageBox.StandardButton.Yes)
    dialogo.reject()

    reabierto = _abrir_otro(qtbot, monkeypatch, id_usuario=1, precio_venta=10.0)
    assert [i["precio_unitario"] for i in reabierto.items] == [8.0]


def test_producto_que_ya_no_tiene_precio_no_se_restaura(qtbot, monkeypatch):
    _guardar_pedido(qtbot, monkeypatch)
    _capturar_avisos(monkeypatch)
    assert _abrir_otro(qtbot, monkeypatch, id_usuario=1, precio_venta=None).items == []


def test_error_al_validar_el_precio_no_impide_abrir_ni_restaura_la_linea(qtbot, monkeypatch):
    _guardar_pedido(qtbot, monkeypatch)
    _capturar_avisos(monkeypatch)

    def _falla(*a, **k):
        raise RuntimeError("base caida")

    reabierto = _abrir_otro(qtbot, monkeypatch, id_usuario=1)
    monkeypatch.setattr(ffd.PrecioService, "obtener_precio", staticmethod(_falla))
    assert reabierto._precio_de_lista_vigente({"id_producto": 1, "precio_lista": 10.0}) is False


def test_restaura_solo_las_lineas_vigentes_de_un_pedido_mixto(qtbot, monkeypatch):
    dialogo = _con_un_item(qtbot, monkeypatch)
    viejo = dict(dialogo.items[0], id_producto=2, nombre_producto="PROD-2 - Cambiado", precio_lista=7.0)
    dialogo.items.append(viejo)
    _responder_pregunta(monkeypatch, QMessageBox.StandardButton.Yes)
    dialogo.reject()
    _capturar_avisos(monkeypatch)

    reabierto = _abrir_otro(qtbot, monkeypatch, id_usuario=1, precio_venta=10.0)  # el 2 estaba en 7
    assert [i["id_producto"] for i in reabierto.items] == [1]
