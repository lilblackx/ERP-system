"""Conservacion del dinero: ninguna combinacion de operaciones puede crear ni desaparecer un centavo.

Cada prueba ejecuta operaciones al azar (con semilla fija, para poder repetir un fallo) y lleva aparte su propia
cuenta, hecha SOLO con lo que se compro, lo que entro y lo que salio:

    deuda neta = facturas vigentes - dinero recibido + dinero devuelto

Despues de CADA paso la aplicacion tiene que dar lo mismo en las cuentas, las notas, la relacion (con y sin anuladas),
el historial y el panel. Anular, aplicar saldo a favor, conciliar o devolver no pueden mover esa igualdad.

Aqui aparecen los huecos que ningun caso suelto busca (asi se perdia lo aplicado de una nota al anular una factura que
ademas tenia un pago).
"""

import random
import threading
from decimal import Decimal

import pytest
from sqlalchemy import text
from sqlalchemy.orm import sessionmaker

from app.db.models import (
    AplicacionNotaCreditoCliente,
    AplicacionNotaCreditoProveedor,
    ConciliacionPartida,
    CuentaPorCobrar,
    CuentaPorCobrarBCV,
    CuentaPorPagar,
    DevolucionNotaCredito,
    FacturaVenta,
    NotaCreditoCliente,
    NotaCreditoProveedor,
    PagoCobro,
    PagoCobroBCV,
)
from app.services.compras import CompraService
from app.services.empresa import EmpresaService
from app.services.historial_cliente import obtener_saldo_total_pendiente, obtener_saldo_total_positivo
from app.services.notas_credito import NotaCreditoService
from app.services.otros_movimientos import OtrosMovimientosService
from app.services.pagos import PagoService
from app.services.pagos_bcv import PagoBCVService
from app.services.reportes import ReporteService
from app.services.ventas import VentaService
from tests.factories import crear_cuenta_bancaria, crear_proveedor, crear_usuario_admin
from tests.services.test_notas_credito_proveedor import _caja_abierta, _compra
from tests.services.test_otros_movimientos import _crear_partida
from tests.services.test_saldo_a_favor_automatico import Caso

CERO = Decimal("0.00")
PASOS = 45


def _suma(valores):
    return sum(valores, CERO)


def _monto(azar, tope: Decimal) -> Decimal:
    """Un monto al azar entre 0.01 y `tope`; a menudo el tope exacto (saldar todo es el caso que mas se da)."""
    if azar.random() < 0.3:
        return tope
    return (Decimal(azar.randint(1, int(tope * 100))) / 100).quantize(Decimal("0.01"))


def _esperado_estado_cuenta(db, id_cliente, incluir_contado=True, incluir_anuladas=True):
    """Saldo final esperado del estado de cuenta = cargos - abonos de las filas
    visibles, replicando la agregacion de `ReporteService.estado_cuenta_cliente`:
    las notas de credito no son filas; el excedente de un abono va dentro de la fila
    del pago y las aplicaciones de notas cuyo dinero no esta en una fila netean el
    cargo de la factura. Con `incluir_anuladas=False` se ocultan la factura anulada
    Y sus pagos (el excedente que iban dentro tambien), asi que el saldo final de
    ese filtro no es el mismo que el completo."""
    from app.services.notas_credito import consultar_aplicaciones_cliente

    facturas = {
        f.id_factura: f for f in db.query(FacturaVenta).filter(FacturaVenta.id_cliente_factura == id_cliente)
    }

    def visible(id_factura):
        f = facturas.get(id_factura)
        if f is None:
            return False
        if not incluir_contado and f.condicion_pago == "contado":
            return False
        if not incluir_anuladas and f.estado_factura == "ANULADA":
            return False
        return True

    ids_facturas = set(facturas) or {0}
    cuentas = [
        c
        for c in db.query(CuentaPorCobrar).filter(CuentaPorCobrar.id_factura.in_(ids_facturas))
        if visible(c.id_factura)
    ]
    cuentas_bcv = [
        c
        for c in db.query(CuentaPorCobrarBCV).filter(CuentaPorCobrarBCV.id_factura.in_(ids_facturas))
        if visible(c.id_factura)
    ]

    pagos_rows = (
        db.query(PagoCobro, CuentaPorCobrar.id_factura)
        .join(CuentaPorCobrar, PagoCobro.id_cuenta_por_cobrar == CuentaPorCobrar.id_cuenta_por_cobrar)
        .join(FacturaVenta, CuentaPorCobrar.id_factura == FacturaVenta.id_factura)
        .filter(FacturaVenta.id_cliente_factura == id_cliente)
        .all()
    )
    pagos = [p for p, id_factura in pagos_rows if visible(id_factura)]
    pagos_bcv_rows = (
        db.query(PagoCobroBCV, CuentaPorCobrarBCV.id_factura)
        .join(CuentaPorCobrarBCV, PagoCobroBCV.id_cuenta_por_cobrar == CuentaPorCobrarBCV.id_cuenta_por_cobrar)
        .join(FacturaVenta, CuentaPorCobrarBCV.id_factura == FacturaVenta.id_factura)
        .filter(FacturaVenta.id_cliente_factura == id_cliente)
        .all()
    )
    pagos_bcv = [p for p, id_factura in pagos_bcv_rows if visible(id_factura)]
    conciliaciones_rows = (
        db.query(ConciliacionPartida, CuentaPorCobrar.id_factura)
        .join(
            CuentaPorCobrar,
            ConciliacionPartida.id_cuenta_por_cobrar == CuentaPorCobrar.id_cuenta_por_cobrar,
        )
        .join(FacturaVenta, CuentaPorCobrar.id_factura == FacturaVenta.id_factura)
        .filter(FacturaVenta.id_cliente_factura == id_cliente)
        .all()
    )
    conciliaciones = [c for c, id_factura in conciliaciones_rows if visible(id_factura)]

    fechas_pago = {p.fecha_pago for p in pagos} | {p.fecha_pago for p in pagos_bcv}
    # Excedente de cada abono: notas cuyo dinero ya esta dentro de la fila del pago.
    excedentes: dict = {}
    for nota in db.query(NotaCreditoCliente).filter_by(id_cliente=id_cliente):
        if nota.fecha_pago_origen in fechas_pago:
            excedentes[nota.fecha_pago_origen] = (
                excedentes.get(nota.fecha_pago_origen, Decimal("0.00")) + nota.monto
            )
    # Aplicaciones de notas de credito que si se re-suman al cargo (las del excedente).
    nc_por_factura: dict[int, Decimal] = {}
    nc_por_cuenta_bcv: dict[int, Decimal] = {}
    for aplicacion in consultar_aplicaciones_cliente(
        db,
        ids_factura={c.id_factura for c in cuentas},
        incluir_revertidas=True,
    ):
        if aplicacion["fecha_reversion"] is not None or aplicacion["fecha_pago_origen"] not in fechas_pago:
            continue
        if aplicacion["id_cuenta_bcv"] is None:
            clave = (nc_por_factura, aplicacion["id_factura"])
        else:
            clave = (nc_por_cuenta_bcv, aplicacion["id_cuenta_bcv"])
        clave[0][clave[1]] = clave[0].get(clave[1], Decimal("0.00")) + aplicacion["monto"]

    pagos_por_cuenta: dict[int, Decimal] = {}
    for p in pagos:
        pagos_por_cuenta[p.id_cuenta_por_cobrar] = (
            pagos_por_cuenta.get(p.id_cuenta_por_cobrar, Decimal("0.00")) + p.monto
        )
    pagos_bcv_por_cuenta: dict[int, Decimal] = {}
    for p in pagos_bcv:
        pagos_bcv_por_cuenta[p.id_cuenta_por_cobrar] = (
            pagos_bcv_por_cuenta.get(p.id_cuenta_por_cobrar, Decimal("0.00")) + p.monto
        )
    conciliado_por_cuenta: dict[int, Decimal] = {}
    for c in conciliaciones:
        conciliado_por_cuenta[c.id_cuenta_por_cobrar] = (
            conciliado_por_cuenta.get(c.id_cuenta_por_cobrar, Decimal("0.00")) + c.monto
        )

    cargo = _suma(
        c.saldo_pendiente
        + pagos_por_cuenta.get(c.id_cuenta_por_cobrar, Decimal("0.00"))
        + conciliado_por_cuenta.get(c.id_cuenta_por_cobrar, Decimal("0.00"))
        + nc_por_factura.get(c.id_factura, Decimal("0.00"))
        for c in cuentas
    ) + _suma(
        c.saldo_pendiente
        + pagos_bcv_por_cuenta.get(c.id_cuenta_por_cobrar, Decimal("0.00"))
        + nc_por_cuenta_bcv.get(c.id_cuenta_por_cobrar, Decimal("0.00"))
        for c in cuentas_bcv
    )

    def abonos_visibles(lista_pagos):
        # Como _abonos_cliente: un evento por grupo de abono, con el excedente de
        # su fecha sumado dentro (una vez por grupo).
        grupos: dict[tuple, Decimal] = {}
        for p in lista_pagos:
            clave = (
                p.fecha_pago,
                p.metodo_pago,
                p.referencia,
                p.id_cuenta_bancaria,
                p.id_caja,
                p.creado_por,
            )
            grupos[clave] = grupos.get(clave, Decimal("0.00")) + p.monto
        return _suma(
            monto + excedentes.get(clave[0], Decimal("0.00")) for clave, monto in grupos.items()
        )

    abono = abonos_visibles(pagos) + abonos_visibles(pagos_bcv) + _suma(c.monto for c in conciliaciones)
    return cargo - abono


# --- clientes ---------------------------------------------------------------------------------


class Cartera(Caso):
    def __init__(self, db, azar, iva="0"):
        super().__init__(db)
        self.azar = azar
        self.iva = Decimal(iva)
        if self.iva:
            EmpresaService.guardar_configuracion(
                db,
                rif=None,
                razon_social=None,
                direccion=None,
                telefono=None,
                iva_activo=True,
                iva_porcentaje=str(self.iva),
                modificado_por=self.admin.id_usuario,
            )
        self.banco = crear_cuenta_bancaria(db)
        self.facturas: dict[int, Decimal] = {}  # vigentes: id -> total
        self.recibido = CERO
        self.devuelto = CERO
        self.hechos: list[str] = []

    def _total(self, factura) -> Decimal:
        """Lo que se le cobra por la factura (con IVA si esta activo), calculado sin mirar sus cuentas."""
        self.db.refresh(factura)
        return factura.total_venta - factura.monto_descuento + factura.monto_iva

    # cada operacion devuelve su descripcion, o None si ahora no se puede

    def credito(self):
        unidades = self.azar.randint(1, 12)
        factura = self.facturar(unidades)
        total = self._total(factura)
        self.facturas[factura.id_factura] = total
        return f"credito {total}"

    def bcv(self):
        unidades = self.azar.randint(1, 6)
        factura = VentaService.emitir_factura(
            self.db,
            id_cliente=self.cliente.id_cliente,
            id_usuario=self.admin.id_usuario,
            id_vendedor=self.vendedor.id_vendedor,
            condicion_pago="credito",
            items=[{"id_producto": self.producto.id_producto, "cantidad": unidades, "precio_unitario": "20.00"}],
            porcentaje_bcv=Decimal("10"),
        )
        total = self._total(factura)  # no el saldo de su cuenta: el saldo a favor ya pudo descontarse
        self.facturas[factura.id_factura] = total
        return f"credito BCV {total}"

    def contado(self):
        unidades = self.azar.randint(1, 5)
        total = (Decimal(20 * unidades) * (1 + self.iva / 100)).quantize(Decimal("0.01"))
        entregado = total + (Decimal("7.50") if self.azar.random() < 0.4 else CERO)  # a veces con vuelto
        factura = VentaService.emitir_factura(
            self.db,
            id_cliente=self.cliente.id_cliente,
            id_usuario=self.admin.id_usuario,
            id_vendedor=self.vendedor.id_vendedor,
            condicion_pago="contado",
            pagos=[
                {
                    "metodo_pago": "efectivo",
                    "moneda": "USD",
                    "monto_moneda_origen": entregado,
                    "id_caja": self.caja.id_caja,
                }
            ],
            items=[{"id_producto": self.producto.id_producto, "cantidad": unidades, "precio_unitario": "20.00"}],
        )
        self.facturas[factura.id_factura] = total
        self.recibido += total
        return f"contado {total}"

    def abono(self):
        monto = Decimal(self.azar.randint(1, 30000)) / 100
        self.abonar(str(monto))
        self.recibido += monto
        return f"abono {monto}"

    def cobro_bcv(self):
        abiertas = (
            self.db.query(CuentaPorCobrarBCV)
            .filter(CuentaPorCobrarBCV.estado.in_(("pendiente", "parcial")), CuentaPorCobrarBCV.saldo_pendiente > 0)
            .all()
        )
        if not abiertas:
            return None
        cuenta = self.azar.choice(abiertas)
        monto = _monto(self.azar, cuenta.saldo_pendiente)
        PagoBCVService.registrar_pago_cobro_bcv(
            self.db,
            cuenta.id_cuenta_por_cobrar,
            monto,
            "efectivo",
            id_caja=self.caja.id_caja,
            tasa_cambio=Decimal("40"),
            id_usuario=self.admin.id_usuario,
        )
        self.recibido += monto
        return f"cobro BCV {monto}"

    def _abiertas(self):
        return (
            self.db.query(CuentaPorCobrar)
            .filter(CuentaPorCobrar.estado.in_(("pendiente", "parcial")), CuentaPorCobrar.saldo_pendiente > 0)
            .all()
        )

    def conciliar(self):
        abiertas = self._abiertas()
        if not abiertas:
            return None
        cuenta = self.azar.choice(abiertas)
        monto = _monto(self.azar, cuenta.saldo_pendiente)
        id_cuenta = cuenta.id_cuenta_por_cobrar
        partida = _crear_partida(self.db, self.banco, self.admin, monto)
        OtrosMovimientosService.conciliar_partida(
            self.db, partida.id_cuenta, self.cliente.id_cliente, id_cuenta, monto, self.admin.id_usuario
        )
        self.recibido += monto
        return f"conciliar {monto}"

    def _abiertas_bcv(self):
        return (
            self.db.query(CuentaPorCobrarBCV)
            .filter(CuentaPorCobrarBCV.estado.in_(("pendiente", "parcial")), CuentaPorCobrarBCV.saldo_pendiente > 0)
            .all()
        )

    def nota_a_mano(self):
        abiertas = self._abiertas() + self._abiertas_bcv()
        notas = NotaCreditoService.notas_con_saldo(self.db, self.cliente.id_cliente)
        if not abiertas or not notas:
            return None
        cuenta, nota = self.azar.choice(abiertas), self.azar.choice(notas)
        monto = _monto(self.azar, min(cuenta.saldo_pendiente, nota.saldo_disponible))
        NotaCreditoService.aplicar_nota_credito_cliente(
            self.db, nota.id_nota_credito, cuenta.id_factura, monto, self.admin.id_usuario
        )
        return f"nota a mano {monto}"

    def devolver(self):
        notas = NotaCreditoService.notas_con_saldo(self.db, self.cliente.id_cliente)
        if not notas:
            return None
        nota = self.azar.choice(notas)
        monto = _monto(self.azar, nota.saldo_disponible)
        NotaCreditoService.devolver_nota_credito_cliente(
            self.db,
            nota.id_nota_credito,
            monto,
            "efectivo",
            self.admin.id_usuario,
            self.admin.id_usuario,
            id_caja=self.caja.id_caja,
        )
        self.devuelto += monto
        return f"devolver {monto}"

    def anular_alguna(self):
        if not self.facturas:
            return None
        id_factura = self.azar.choice(sorted(self.facturas))
        VentaService.anular_factura(self.db, id_factura, self.admin.id_usuario, "prueba")
        return f"anular factura de {self.facturas.pop(id_factura)}"

    def paso(self):
        operaciones = [
            (self.credito, 22),
            (self.bcv, 7),
            (self.contado, 8),
            (self.abono, 18),
            (self.cobro_bcv, 6),
            (self.conciliar, 7),
            (self.nota_a_mano, 6),
            (self.devolver, 7),
            (self.anular_alguna, 19),
        ]
        while True:
            funciones, pesos = zip(*operaciones, strict=True)
            hecho = self.azar.choices(funciones, weights=pesos)[0]()
            if hecho:
                self.hechos.append(hecho)
                return

    def comprobar(self):
        db, id_cliente, id_admin = self.db, self.cliente.id_cliente, self.admin.id_usuario
        db.expire_all()
        deuda = _suma(self.facturas.values()) - self.recibido + self.devuelto
        rastro = " | ".join(self.hechos)

        pendiente = _suma(c.saldo_pendiente for c in db.query(CuentaPorCobrar) if c.estado != "anulada")
        pendiente_bcv = _suma(c.saldo_pendiente for c in db.query(CuentaPorCobrarBCV) if c.estado != "anulada")
        notas = db.query(NotaCreditoCliente).all()
        a_favor = _suma(n.saldo_disponible for n in notas)
        assert pendiente + pendiente_bcv - a_favor == deuda, f"cuentas y notas: {rastro}"

        for nota in notas:  # cada dolar de cada nota esta en un solo sitio: sin usar, aplicado o devuelto
            aplicado = _suma(
                a.monto
                for a in db.query(AplicacionNotaCreditoCliente).filter_by(
                    id_nota_credito=nota.id_nota_credito, fecha_reversion=None
                )
            )
            devuelto = _suma(
                d.monto for d in db.query(DevolucionNotaCredito).filter_by(id_nota_credito=nota.id_nota_credito)
            )
            assert nota.saldo_disponible + aplicado + devuelto == nota.monto, f"{nota.numero_nota_credito}: {rastro}"
            assert (nota.estado == "disponible") == (nota.saldo_disponible > 0), f"estado de la nota: {rastro}"

        # Las notas de credito ya no son filas del estado de cuenta: el saldo final
        # es el de las transacciones visibles y el resto del saldo a favor es solo
        # el contador saldo_a_favor. El esperado se calcula por filtro porque ocultar
        # las anuladas tambien oculta sus pagos (y el excedente que iban dentro).
        for filtros in ({}, {"incluir_anuladas": False}, {"incluir_contado": False}):
            relacion = ReporteService.estado_cuenta_cliente(db, id_admin, id_cliente, **filtros)
            esperado = _esperado_estado_cuenta(db, id_cliente, **filtros)
            assert relacion["saldo_final"] == esperado, f"relacion {filtros}: {rastro}"
            assert relacion["saldo_a_favor"] == a_favor, f"saldo a favor de la relacion: {rastro}"

        cabecera = obtener_saldo_total_pendiente(db, id_cliente, id_admin) - obtener_saldo_total_positivo(
            db, id_cliente, id_admin
        )
        assert cabecera == deuda, f"historial: {rastro}"
        assert self.panel() == (pendiente, a_favor), f"panel: {rastro}"


@pytest.mark.parametrize("semilla", range(8))
def test_ninguna_secuencia_de_ventas_cobros_y_anulaciones_crea_ni_pierde_dinero(db_session, semilla):
    cartera = Cartera(db_session, random.Random(semilla), iva="16.00" if semilla % 2 else "0")
    cartera.db.execute(text("UPDATE dbo.cajas SET saldo_apertura = 1000000"))
    cartera.db.commit()

    for _ in range(PASOS):
        cartera.paso()
        cartera.comprobar()


# --- proveedores ------------------------------------------------------------------------------


@pytest.mark.parametrize("semilla", range(5))
def test_ninguna_secuencia_de_compras_pagos_y_anulaciones_crea_ni_pierde_dinero(db_session, semilla):
    """Espejo del lado de compras: deuda neta con el proveedor = compras vigentes - pagado + lo que nos devolvio."""
    db, azar = db_session, random.Random(semilla)
    admin = crear_usuario_admin(db)
    proveedor = crear_proveedor(db, limite_credito=Decimal("10000000.00"))
    caja = _caja_abierta(db, admin, saldo=Decimal("1000000.00"))
    compras: dict[int, Decimal] = {}
    pagado = reembolsado = CERO
    hechos: list[str] = []

    def abiertas():
        return (
            db.query(CuentaPorPagar)
            .filter(CuentaPorPagar.estado.in_(("pendiente", "parcial")), CuentaPorPagar.saldo_pendiente > 0)
            .all()
        )

    def con_saldo():
        return db.query(NotaCreditoProveedor).filter(NotaCreditoProveedor.saldo_disponible > 0).all()

    for _ in range(PASOS):
        db.expire_all()
        operacion = azar.choices(["credito", "contado", "pago", "nota", "reembolso", "anular"], [22, 10, 20, 20, 8, 20])
        operacion = operacion[0]
        if operacion in ("credito", "contado"):
            total = Decimal(azar.randint(5, 300))
            compra = _compra(db, admin, proveedor, operacion, total=f"{total}.00", caja=caja)
            compras[compra.id_compra] = total
            pagado += total if operacion == "contado" else 0
            hechos.append(f"{operacion} {total}")
        elif operacion == "pago" and abiertas():
            cuenta = azar.choice(abiertas())
            monto = _monto(azar, cuenta.saldo_pendiente)
            PagoService.registrar_pago_proveedor(
                db, cuenta.id_cuenta, monto, "efectivo", id_caja=caja.id_caja, id_usuario=admin.id_usuario
            )
            pagado += monto
            hechos.append(f"pago {monto}")
        elif operacion == "nota" and abiertas() and con_saldo():
            cuenta, nota = azar.choice(abiertas()), azar.choice(con_saldo())
            monto = _monto(azar, min(cuenta.saldo_pendiente, nota.saldo_disponible))
            NotaCreditoService.aplicar_nota_credito_proveedor(
                db, nota.id_nota_credito, cuenta.id_cuenta, monto, admin.id_usuario
            )
            hechos.append(f"nota {monto}")
        elif operacion == "reembolso" and con_saldo():
            nota = azar.choice(con_saldo())
            monto = _monto(azar, nota.saldo_disponible)
            NotaCreditoService.reembolsar_nota_credito_proveedor(
                db, nota.id_nota_credito, monto, "efectivo", admin.id_usuario, id_caja=caja.id_caja
            )
            reembolsado += monto
            hechos.append(f"reembolso {monto}")
        elif operacion == "anular" and compras:
            id_compra = azar.choice(sorted(compras))
            CompraService.anular_compra(db, id_compra, admin.id_usuario, "prueba")
            hechos.append(f"anular {compras.pop(id_compra)}")
        else:
            continue

        db.expire_all()
        rastro = " | ".join(hechos)
        deuda = _suma(compras.values()) - pagado + reembolsado
        pendiente = _suma(c.saldo_pendiente for c in db.query(CuentaPorPagar) if c.estado != "anulada")
        notas = db.query(NotaCreditoProveedor).all()
        assert pendiente - _suma(n.saldo_disponible for n in notas) == deuda, f"cuentas y notas: {rastro}"
        for nota in notas:
            aplicado = _suma(
                a.monto
                for a in db.query(AplicacionNotaCreditoProveedor).filter_by(
                    id_nota_credito=nota.id_nota_credito, fecha_reversion=None
                )
            )
            assert nota.saldo_disponible + aplicado <= nota.monto, f"nota de proveedor usada de mas: {rastro}"
        relacion = ReporteService.estado_cuenta_proveedor(db, admin.id_usuario, proveedor.id_proveedor)
        assert relacion["saldo_final"] == pendiente, f"relacion del proveedor: {rastro}"


# --- anular a la vez que alguien cobra --------------------------------------------------------


@pytest.mark.parametrize("cartera_bcv", [False, True], ids=["normal", "bcv"])
def test_cobrar_y_anular_a_la_vez_no_pierde_el_cobro(db_session, test_engine, cartera_bcv):
    """O el cobro se rechaza, o la anulacion lo ve y se lo devuelve al cliente. Nunca un cobro aceptado que no quede
    a favor."""
    caso = Cartera(db_session, random.Random(0))
    fabrica = sessionmaker(bind=test_engine, autoflush=False, autocommit=False)
    id_admin, id_caja = caso.admin.id_usuario, caso.caja.id_caja
    cobrado = CERO

    for _ in range(6):
        caso.facturas.clear()
        (caso.bcv if cartera_bcv else caso.credito)()
        (id_factura,) = caso.facturas
        modelo = CuentaPorCobrarBCV if cartera_bcv else CuentaPorCobrar
        id_cuenta = db_session.query(modelo).filter_by(id_factura=id_factura).one().id_cuenta_por_cobrar
        db_session.commit()
        barrera = threading.Barrier(2)
        cobro: list = []

        def cobrar(barrera=barrera, cobro=cobro, id_cuenta=id_cuenta):
            sesion = fabrica()
            try:
                barrera.wait(timeout=20)
                if cartera_bcv:
                    PagoBCVService.registrar_pago_cobro_bcv(
                        sesion,
                        id_cuenta,
                        Decimal("5.00"),
                        "efectivo",
                        id_caja=id_caja,
                        tasa_cambio=Decimal("40"),
                        id_usuario=id_admin,
                    )
                else:
                    PagoService.registrar_pago_cobro(
                        sesion, id_cuenta, Decimal("5.00"), "efectivo", id_caja=id_caja, id_usuario=id_admin
                    )
                cobro.append(Decimal("5.00"))
            except Exception:
                sesion.rollback()
            finally:
                sesion.close()

        def anular(barrera=barrera, id_factura=id_factura):
            sesion = fabrica()
            try:
                barrera.wait(timeout=20)
                VentaService.anular_factura(sesion, id_factura, id_admin, "prueba")
            except Exception:
                sesion.rollback()
            finally:
                sesion.close()

        hilos = [threading.Thread(target=cobrar), threading.Thread(target=anular)]
        [h.start() for h in hilos]
        [h.join(timeout=90) for h in hilos]

        db_session.expire_all()
        cobrado += _suma(cobro)
        a_favor = _suma(n.saldo_disponible for n in db_session.query(NotaCreditoCliente))
        # El saldo a favor puede haber cubierto la factura entera: lo que dice si la anulacion paso es su estado.
        if db_session.get(FacturaVenta, id_factura).estado_factura != "ANULADA":
            # perdio la anulacion (deadlock): se repite como haria el usuario, y el cobro tiene que volver
            VentaService.anular_factura(db_session, id_factura, id_admin, "prueba")
            a_favor = _suma(n.saldo_disponible for n in db_session.query(NotaCreditoCliente))
        assert a_favor == cobrado, f"cobros aceptados {cobrado}, a favor del cliente {a_favor}"


# --- nada nuevo puede colgar de lo que una anulacion cierra sin que la anulacion lo sepa ------

# Todo lo que apunta a una cuenta o a una linea que se borra/cierra al anular, y que hace la anulacion con ello.
REFERENCIAS_ATENDIDAS = {
    ("pagos_cobros", "cuentas_por_cobrar"),  # se devuelve como nota de credito
    ("conciliaciones_partida", "cuentas_por_cobrar"),  # idem: es dinero que entro
    ("aplicaciones_nota_credito_cliente", "cuentas_por_cobrar"),  # vuelve a la nota de la que salio
    ("aplicaciones_nota_credito_cliente", "cuentas_por_cobrar_bcv"),  # idem, en una factura BCV
    ("pagos_cobros_bcv", "cuentas_por_cobrar_bcv"),  # se devuelve como nota de credito
    ("pagos_proveedores", "cuentas_por_pagar"),  # queda como nota de proveedor
    ("aplicaciones_nota_credito_proveedor", "cuentas_por_pagar"),  # vuelve a la nota de la que salio
    ("comisiones_factura", "factura_detalle"),  # pendientes se borran; liberadas o pagadas impiden anular
}


def test_no_hay_referencias_nuevas_que_las_anulaciones_no_atiendan(db_session):
    """Si esto falla, una tabla nueva guarda algo sobre una cuenta o una linea: antes de agregarla a la lista hay que
    decidir que hace `anular_factura`/`anular_compra` con ese dinero y sumarla a las secuencias de arriba."""
    filas = db_session.execute(
        text(
            "SELECT OBJECT_NAME(parent_object_id), OBJECT_NAME(referenced_object_id) FROM sys.foreign_keys "
            "WHERE OBJECT_NAME(referenced_object_id) IN ('cuentas_por_cobrar', 'cuentas_por_cobrar_bcv', "
            "'cuentas_por_pagar', 'factura_detalle', 'compra_detalle')"
        )
    ).all()

    assert {tuple(fila) for fila in filas} == REFERENCIAS_ATENDIDAS


# --- la misma nota aplicada dos veces a la misma cuenta ----------------------------------------


def test_anular_repone_todo_cuando_la_misma_nota_se_aplico_dos_veces(db_session):
    """Lo encontro la secuencia al azar: la sesion no hace autoflush, y releer la nota para la segunda reversion
    borraba de memoria la primera. El cliente recuperaba solo lo ultimo."""
    caso = Caso(db_session)
    factura = caso.facturar(10)
    nota = caso.nota_suelta("100.00")
    for monto in ("30.00", "20.00", "5.00"):
        NotaCreditoService.aplicar_nota_credito_cliente(
            db_session, nota.id_nota_credito, factura.id_factura, Decimal(monto), caso.admin.id_usuario
        )

    caso.anular(factura)

    assert caso.notas() == [(Decimal("100.00"), Decimal("100.00"), "disponible")]
    caso.cuadra()


def test_anular_compra_repone_todo_cuando_la_misma_nota_se_aplico_dos_veces(db_session):
    admin = crear_usuario_admin(db_session)
    proveedor = crear_proveedor(db_session, limite_credito=Decimal("1000.00"))
    caja = _caja_abierta(db_session, admin)
    origen = _compra(db_session, admin, proveedor, "contado", total="40.00", caja=caja)
    CompraService.anular_compra(db_session, origen.id_compra, admin.id_usuario, "error")
    nota = db_session.query(NotaCreditoProveedor).one()
    deuda = _compra(db_session, admin, proveedor, "credito", total="100.00")
    id_cuenta = db_session.query(CuentaPorPagar).filter_by(id_compra=deuda.id_compra).one().id_cuenta
    for monto in ("25.00", "15.00"):
        NotaCreditoService.aplicar_nota_credito_proveedor(
            db_session, nota.id_nota_credito, id_cuenta, Decimal(monto), admin.id_usuario
        )

    CompraService.anular_compra(db_session, deuda.id_compra, admin.id_usuario, "error")

    db_session.expire_all()
    repuesta = db_session.query(NotaCreditoProveedor).one()
    assert (repuesta.saldo_disponible, repuesta.estado) == (Decimal("40.00"), "disponible")
