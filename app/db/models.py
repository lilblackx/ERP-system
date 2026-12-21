import datetime
import decimal
from typing import ClassVar

from sqlalchemy import (
    BigInteger,
    Boolean,
    Date,
    DateTime,
    FetchedValue,
    Float,
    ForeignKey,
    Integer,
    LargeBinary,
    Numeric,
    String,
    Text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.sql import func

from app.db.session import Base


class Rol(Base):
    __tablename__ = "roles"
    __table_args__ = {"extend_existing": True}

    id_rol: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    nombre: Mapped[str] = mapped_column(String(30), nullable=False, unique=True)
    descripcion: Mapped[str | None] = mapped_column(String(255))


class Usuario(Base):
    __tablename__ = "usuarios"

    id_usuario: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    nombre_usuario: Mapped[str] = mapped_column(String(50), nullable=False, unique=True)
    nombre: Mapped[str | None] = mapped_column(String(100))
    apellido: Mapped[str | None] = mapped_column(String(100))
    email: Mapped[str | None] = mapped_column(String(150))
    clave: Mapped[str | None] = mapped_column(String(255))
    id_rol: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("roles.id_rol"))
    fecha_registro: Mapped[datetime.datetime | None] = mapped_column(DateTime, server_default=func.getdate())
    estado: Mapped[str | None] = mapped_column(String(20), server_default="ACTIVO")
    id_vendedor_usuario: Mapped[int | None] = mapped_column(BigInteger)
    intentos_fallidos: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    # NULL = no bloqueado; solo un codigo (o un ADMIN) lo limpia, no expira solo.
    bloqueado_desde: Mapped[datetime.datetime | None] = mapped_column(DateTime)
    # App movil (migrations/0101): se suma 1 al cerrar sesion y los tokens emitidos antes dejan de servir.
    sesion_movil: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")

    rol = relationship("Rol")


class Ruta(Base):
    __tablename__ = "rutas"

    id_ruta: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    nombre_ruta: Mapped[str] = mapped_column(String(100), nullable=False, unique=True)
    descripcion_ruta: Mapped[str | None] = mapped_column(String(255))
    estado_ruta: Mapped[str | None] = mapped_column(String(20), server_default="ACTIVO")
    fecha_creacion: Mapped[datetime.datetime | None] = mapped_column(DateTime, server_default=func.getdate())
    creado_por: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("usuarios.id_usuario"))
    # Zona de cobertura de la ruta (migrations/0043, reemplaza el modelo anterior de
    # origen->destino de migrations/0039/0040): poligono de vertices, JSON como lista
    # plana [[lat,lng], ...] -- no un objeto GeoJSON real, misma convencion que ya tenia
    # el extinto trazado_geojson. Los clientes dentro de esta zona son atendidos por el/
    # los vendedor(es) de la ruta (decision de negocio, 2026-09-03). Obligatorio (al menos
    # 3 vertices) por decision de producto, pero NULLABLE en BD -- mismo criterio que
    # Vendedor.id_ruta mas abajo: RutaService.crear() es quien garantiza que toda ruta
    # NUEVA siempre traiga una zona valida, sin forzar un backfill sobre datos existentes.
    zona_geojson: Mapped[str | None] = mapped_column(String)


class Vendedor(Base):
    __tablename__ = "vendedores"

    id_vendedor: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    codigo_vendedor: Mapped[str | None] = mapped_column(String(20), unique=True)
    identificacion_vendedor: Mapped[str | None] = mapped_column(String(20), unique=True)
    nombre_vendedor: Mapped[str] = mapped_column(String(150), nullable=False)
    direccion_vendedor: Mapped[str | None] = mapped_column(String(255))
    telefono_vendedor: Mapped[str | None] = mapped_column(String(20))
    email_vendedor: Mapped[str | None] = mapped_column(String(150))
    fecha_creacion: Mapped[datetime.datetime | None] = mapped_column(DateTime, server_default=func.getdate())
    estado_vendedor: Mapped[str | None] = mapped_column(String(20), server_default="ACTIVO")
    creado_por: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("usuarios.id_usuario"))
    # Nullable en BD a proposito, igual que codigo_vendedor/identificacion_vendedor: un
    # entorno con vendedores ya cargados no puede satisfacer un NOT NULL sin inventar una
    # ruta generica sobre datos reales. VendedorService.crear() es quien garantiza que todo
    # vendedor NUEVO siempre traiga una ruta (migrations/0038).
    id_ruta: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("rutas.id_ruta"))
    # Cuota de activacion (frecuencia de venta esperada por cliente, ej. 4 ventas/mes) --
    # migrations/0042. NULL = sin meta configurada, ReporteService.activacion_clientes()
    # no calcula efectividad para los clientes de ese vendedor en ese caso.
    meta_activacion: Mapped[int | None] = mapped_column(Integer)

    ruta = relationship("Ruta")


class CategoriaCliente(Base):
    __tablename__ = "categorias_cliente"

    id_categoria_cliente: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    nombre: Mapped[str] = mapped_column(String(50), nullable=False, unique=True)
    dias_credito_default: Mapped[int | None] = mapped_column(Integer, server_default="0")


class Cliente(Base):
    __tablename__ = "clientes"

    id_cliente: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    id_legal: Mapped[str | None] = mapped_column(String(20))
    # Autoincremental en SQL con formato CLI-000123 (migrations/0093 y 0094): DEFAULT sobre la secuencia
    # dbo.seq_codigo_cliente.
    # Si no se asigna, el INSERT lo omite y lo llena el motor; hacer refresh() tras el commit.
    codigo_cliente: Mapped[str | None] = mapped_column(String(20), unique=True, server_default=FetchedValue())
    identificacion_cliente: Mapped[str | None] = mapped_column(String(20), unique=True)
    nombre_razon_social: Mapped[str] = mapped_column(String(200), nullable=False)
    telefono: Mapped[str | None] = mapped_column(String(20))
    email: Mapped[str | None] = mapped_column(String(150))
    direccion: Mapped[str | None] = mapped_column(String(255))
    limite_credito: Mapped[decimal.Decimal | None] = mapped_column(Numeric(18, 2), server_default="0.00")
    dias_credito: Mapped[int | None] = mapped_column(Integer, server_default="0")
    vendedor_cliente: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("vendedores.id_vendedor"))
    creado_por: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("usuarios.id_usuario"))
    fecha_creacion: Mapped[datetime.datetime | None] = mapped_column(DateTime, server_default=func.getdate())
    id_categoria_cliente: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("categorias_cliente.id_categoria_cliente")
    )
    estado_cliente: Mapped[str | None] = mapped_column(String(20), server_default="ACTIVO")
    # Punto de referencia para pintar el cliente en el mapa (migrations/0039). Obligatorio
    # por decision de producto (2026-09-01), pero NULLABLE en BD -- mismo criterio que
    # codigo_cliente/identificacion_cliente: create_cliente() es quien garantiza que todo
    # cliente NUEVO siempre traiga coordenadas, sin forzar un backfill sobre datos
    # existentes.
    latitud: Mapped[decimal.Decimal | None] = mapped_column(Numeric(10, 7))
    longitud: Mapped[decimal.Decimal | None] = mapped_column(Numeric(10, 7))

    vendedor = relationship("Vendedor")
    categoria = relationship("CategoriaCliente")


class Permiso(Base):
    __tablename__ = "permisos"

    id_permiso: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    recurso: Mapped[str] = mapped_column(String(50), nullable=False)
    # VARCHAR(30) desde migrations/0033 (era VARCHAR(10) -- las acciones granulares del
    # flujo OC, ej. 'autorizar_enmienda_oc', no entraban en 10 caracteres). CK_permisos_accion
    # sigue siendo un enum compartido por todos los recursos, no por fila -- ver esa migracion.
    accion: Mapped[str] = mapped_column(String(30), nullable=False)
    descripcion: Mapped[str | None] = mapped_column(String(255))


class RolPermiso(Base):
    __tablename__ = "rol_permisos"

    id_rol: Mapped[int] = mapped_column(BigInteger, ForeignKey("roles.id_rol"), primary_key=True)
    id_permiso: Mapped[int] = mapped_column(BigInteger, ForeignKey("permisos.id_permiso"), primary_key=True)

    rol = relationship("Rol")
    permiso = relationship("Permiso")


class ConfiguracionEmpresa(Base):
    __tablename__ = "configuracion_empresa"

    id_config: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    logotipo_empresa: Mapped[bytes | None] = mapped_column(LargeBinary)
    modificado_por: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("usuarios.id_usuario"))
    rif_empresa: Mapped[str | None] = mapped_column(String(20))
    razon_social_empresa: Mapped[str | None] = mapped_column(String(255))
    direccion_empresa: Mapped[str | None] = mapped_column(String(255))
    telefono_empresa: Mapped[str | None] = mapped_column(String(255))
    pie_pagina_empresa: Mapped[str | None] = mapped_column(String(500))
    # IVA activable por empresa (algunas operan bajo regimenes/rubros exentos) y con
    # porcentaje ajustable -- VentaService snapshotea ambos en cada factura al emitirla
    # (FacturaVenta.iva_aplicado/porcentaje_iva_aplicado) para que un cambio posterior de
    # este porcentaje no altere retroactivamente el IVA ya facturado.
    iva_activo: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="0")
    iva_porcentaje: Mapped[decimal.Decimal] = mapped_column(Numeric(5, 2), nullable=False, server_default="16.00")
    # Nombre de impresora tal como lo reporta QPrinterInfo -- ver
    # app/ui/factura_pdf.py::imprimir_factura y migrations/0023.
    impresora_predeterminada: Mapped[str | None] = mapped_column(String(255))

    modificador = relationship("Usuario")


class ConfiguracionSmtp(Base):
    """Servidor SMTP para el envio de correos (codigos de desbloqueo/recuperacion de clave),
    editable desde Configuracion > Correo. Una sola fila; sin ella email_service cae a las
    variables SMTP_* del .env -- ver app/services/smtp_config.py y migrations/0077."""

    __tablename__ = "configuracion_smtp"

    id_config: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    host: Mapped[str] = mapped_column(String(255), nullable=False)
    puerto: Mapped[int] = mapped_column(Integer, nullable=False, server_default="587")
    usuario: Mapped[str | None] = mapped_column(String(255))
    # Legado en texto plano: se vacia al migrar (migrations/0089). Lo vigente es password_cifrada,
    # que solo el servidor puede descifrar (app/services/cifrado_servidor.py).
    password: Mapped[str | None] = mapped_column(String(255))
    password_cifrada: Mapped[str | None] = mapped_column(Text)
    remitente: Mapped[str | None] = mapped_column(String(255))
    usar_tls: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="1")
    modificado_por: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("usuarios.id_usuario"))
    fecha_modificacion: Mapped[datetime.datetime] = mapped_column(DateTime, server_default=func.getdate())

    modificador = relationship("Usuario")


class ClaveCifradoServidor(Base):
    """Llave publica del servidor (una sola fila, id=1): las estaciones cifran con ella la
    contrasena SMTP; la privada vive solo en el servidor (migrations/0089)."""

    __tablename__ = "clave_cifrado_servidor"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=False)
    clave_publica: Mapped[str] = mapped_column(Text, nullable=False)
    fecha_creacion: Mapped[datetime.datetime] = mapped_column(DateTime, server_default=func.getdate())


class ColaCorreo(Base):
    """Correo pendiente de enviar por el servidor (migrations/0089). Las estaciones no
    envian: dejan la solicitud aca y el servidor la despacha."""

    __tablename__ = "cola_correos"

    id_correo: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    tipo: Mapped[str] = mapped_column(String(30), nullable=False)
    referencia: Mapped[str | None] = mapped_column(String(50))
    destinatario: Mapped[str] = mapped_column(String(255), nullable=False)
    asunto: Mapped[str] = mapped_column(String(255), nullable=False)
    cuerpo: Mapped[str] = mapped_column(Text, nullable=False)
    cuerpo_html: Mapped[str | None] = mapped_column(Text)
    estado: Mapped[str] = mapped_column(String(12), nullable=False, server_default="PENDIENTE")
    intentos: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    error: Mapped[str | None] = mapped_column(String(500))
    fecha_creacion: Mapped[datetime.datetime] = mapped_column(DateTime, server_default=func.getdate())
    fecha_actualizacion: Mapped[datetime.datetime] = mapped_column(DateTime, server_default=func.getdate())
    fecha_vencimiento: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False)
    fecha_envio: Mapped[datetime.datetime | None] = mapped_column(DateTime)
    creado_por: Mapped[int | None] = mapped_column(BigInteger)


class Auditoria(Base):
    __tablename__ = "auditoria"
    # Tiene trigger de version (migrations/0111): SQL Server no admite OUTPUT sin INTO.
    __table_args__ = {"implicit_returning": False}

    id_auditoria: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    id_usuario: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("usuarios.id_usuario"))
    accion: Mapped[str] = mapped_column(String(50), nullable=False)
    modulo: Mapped[str] = mapped_column(String(50), nullable=False)
    detalle: Mapped[str | None] = mapped_column(String)
    fecha_evento: Mapped[datetime.datetime] = mapped_column(DateTime, server_default=func.getdate())

    usuario = relationship("Usuario")


class AuditoriaCambioDB(Base):
    """Historial automatico de cambios a dinero y stock (triggers de migrations/0092): valor
    anterior y nuevo, usuario SQL, PC y programa. `fuera_de_la_app` marca lo hecho desde Excel,
    SSMS u otro programa (la app se identifica como "NexoERP"). Solo lectura desde Python."""

    __tablename__ = "auditoria_cambios_db"

    id_cambio: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    fecha: Mapped[datetime.datetime] = mapped_column(DateTime)
    tabla: Mapped[str] = mapped_column(String(128))
    operacion: Mapped[str] = mapped_column(String(1))
    clave: Mapped[str] = mapped_column(String(100))
    anterior: Mapped[str | None] = mapped_column(Text)
    nuevo: Mapped[str | None] = mapped_column(Text)
    usuario_sql: Mapped[str] = mapped_column(String(128))
    equipo: Mapped[str | None] = mapped_column(String(128))
    aplicacion: Mapped[str | None] = mapped_column(String(128))
    fuera_de_la_app: Mapped[bool] = mapped_column(Boolean)


class CodigoVerificacion(Base):
    __tablename__ = "codigos_verificacion"

    id_codigo: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    id_usuario: Mapped[int] = mapped_column(BigInteger, ForeignKey("usuarios.id_usuario"), nullable=False)
    tipo: Mapped[str] = mapped_column(String(20), nullable=False)
    codigo_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    fecha_creacion: Mapped[datetime.datetime] = mapped_column(DateTime, server_default=func.getdate())
    fecha_expiracion: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False)
    usado: Mapped[bool] = mapped_column(nullable=False, server_default="0")
    intentos_verificacion: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")

    usuario = relationship("Usuario")


class Categoria(Base):
    __tablename__ = "categorias"

    id_categoria: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    nombre: Mapped[str] = mapped_column(String(100), nullable=False)
    creado_por: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("usuarios.id_usuario"))
    fecha_creacion: Mapped[datetime.datetime] = mapped_column(DateTime, server_default=func.getdate())

    creador = relationship("Usuario")


class Inventario(Base):
    __tablename__ = "inventario"
    __table_args__ = {"implicit_returning": False}

    id_producto: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    id_categoria: Mapped[int] = mapped_column(BigInteger, ForeignKey("categorias.id_categoria"), nullable=False)
    cod_producto: Mapped[str] = mapped_column(String(20), nullable=False, unique=True)
    nombre_producto: Mapped[str] = mapped_column(String(200), nullable=False)
    descripcion_producto: Mapped[str | None] = mapped_column(String)
    cantidad_caja: Mapped[decimal.Decimal] = mapped_column(
        Numeric(12, 2), server_default="0.000"
    )  # Unidades por caja (configuración)
    cantidad_caja_unidad: Mapped[decimal.Decimal] = mapped_column(
        Numeric(12, 2), server_default="0.000"
    )  # Unidades sueltas (residuo)
    cantidad_caja_total: Mapped[decimal.Decimal] = mapped_column(
        Numeric(12, 2), server_default="0.000"
    )  # Cajas completas (calculado)
    cantidad_unidad: Mapped[decimal.Decimal] = mapped_column(
        Numeric(12, 2), server_default="0.000"
    )  # Stock total en unidades
    # Umbral de "stock bajo minimo" para el reporte del mismo nombre (migrations/0037).
    # 0.00 = sin minimo configurado para ese producto (no aparece en el reporte).
    cantidad_minima: Mapped[decimal.Decimal] = mapped_column(Numeric(12, 2), server_default="0.00")
    costo_producto: Mapped[decimal.Decimal] = mapped_column(Numeric(18, 2), server_default="0.00")
    # Articulo BCV (migrations/0079): al facturar con porcentaje BCV este producto mantiene su precio
    # guardado, sin el porcentaje. False = el porcentaje BCV de la factura le aplica como a los demas.
    articulo_bcv: Mapped[bool] = mapped_column(Boolean, server_default="0", default=False)
    fecha_registro: Mapped[datetime.datetime] = mapped_column(DateTime, server_default=func.getdate())
    fecha_vencimiento: Mapped[datetime.date | None] = mapped_column(Date)
    creado_por: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("usuarios.id_usuario"))
    estado_producto: Mapped[str] = mapped_column(String(20), server_default="ACTIVO")

    categoria = relationship("Categoria")
    creador = relationship("Usuario")


class ProductoPrecio(Base):
    __tablename__ = "producto_precios"

    id_producto_precio: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    id_producto: Mapped[int] = mapped_column(BigInteger, ForeignKey("inventario.id_producto"), nullable=False)
    tipo_precio: Mapped[str] = mapped_column(String(10), nullable=False)
    porcentaje_ganancia: Mapped[decimal.Decimal] = mapped_column(Numeric(10, 2), server_default="0.00")
    precio_1: Mapped[float] = mapped_column(Float, nullable=False)
    precio_2: Mapped[float | None] = mapped_column(Float, nullable=True)
    precio_3: Mapped[float | None] = mapped_column(Float, nullable=True)

    producto = relationship("Inventario")

    def __init__(self, *args, precio_venta=None, **kwargs):
        # Aceptar precio_venta como alias para precio_1 para compatibilidad
        if precio_venta is not None:
            kwargs.setdefault("precio_1", precio_venta)
        super().__init__(*args, **kwargs)

    # Propiedad para compatibilidad con código existente que usa precio_venta
    @property
    def precio_venta(self) -> float:
        return self.precio_1

    @precio_venta.setter
    def precio_venta(self, value: float):
        self.precio_1 = value


class ControlDeTasa(Base):
    __tablename__ = "control_de_tasas"

    id_tasa: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    fecha_tasa: Mapped[datetime.datetime] = mapped_column(DateTime, server_default=func.getdate())
    tasa_dolar_bcv: Mapped[decimal.Decimal] = mapped_column(Numeric(10, 2), nullable=False)
    tasa_dolar_paralelo: Mapped[decimal.Decimal | None] = mapped_column(Numeric(10, 2))
    tasa_cop: Mapped[decimal.Decimal | None] = mapped_column(Numeric(10, 2))
    modificado_por: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("usuarios.id_usuario"))
    creado_por: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("usuarios.id_usuario"))

    modificador = relationship("Usuario", foreign_keys=[modificado_por])
    creador = relationship("Usuario", foreign_keys=[creado_por])


class Proveedor(Base):
    __tablename__ = "proveedores"

    id_proveedor: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    id_legal: Mapped[str | None] = mapped_column(String(20))
    codigo_proveedor: Mapped[str | None] = mapped_column(String(20), unique=True)
    identificacion_proveedor: Mapped[str | None] = mapped_column(String(20), unique=True)
    nombre_razon_social: Mapped[str] = mapped_column(String(200), nullable=False)
    telefono: Mapped[str | None] = mapped_column(String(20))
    email: Mapped[str | None] = mapped_column(String(150))
    direccion: Mapped[str | None] = mapped_column(String(255))
    limite_credito: Mapped[decimal.Decimal] = mapped_column(Numeric(18, 2), server_default="0.00")
    dias_credito: Mapped[int] = mapped_column(Integer, server_default="0")
    creado_por: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("usuarios.id_usuario"))
    fecha_creacion: Mapped[datetime.datetime] = mapped_column(DateTime, server_default=func.getdate())
    estado_proveedor: Mapped[str] = mapped_column(String(20), server_default="ACTIVO")

    creador = relationship("Usuario")


class FacturaVenta(Base):
    __tablename__ = "factura_venta"
    __table_args__ = {"implicit_returning": False}

    id_factura: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    numero_factura: Mapped[str] = mapped_column(String(20), nullable=False, unique=True)
    # Numero de control fiscal (factura digital, sin impresora fiscal certificada):
    # distinto de numero_factura (referencia de negocio) -- ver
    # migrations/0019_factura_numero_control_iva.sql. Mismo patron placeholder+flush+
    # update que numero_factura, ver _numero_control_temporal() en ventas.py.
    numero_control: Mapped[str] = mapped_column(String(20), nullable=False, unique=True)
    id_cliente_factura: Mapped[int] = mapped_column(BigInteger, ForeignKey("clientes.id_cliente"), nullable=False)
    id_usuario_factura: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("usuarios.id_usuario"))
    fecha_emision: Mapped[datetime.datetime] = mapped_column(DateTime, server_default=func.getdate())
    total_venta: Mapped[decimal.Decimal] = mapped_column(Numeric(18, 2), server_default="0.00")
    # IVA snapshoteado al emitir (no recalculado si config_empresa cambia despues -- ver
    # ConfiguracionEmpresa.iva_activo/iva_porcentaje). total_venta sigue siendo el
    # subtotal puro de las lineas (lo que recalculan los triggers existentes,
    # trg_factura_total_*); monto_iva es lo que se le suma para el total a cobrar.
    iva_aplicado: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="0")
    porcentaje_iva_aplicado: Mapped[decimal.Decimal] = mapped_column(
        Numeric(5, 2), nullable=False, server_default="0.00"
    )
    monto_iva: Mapped[decimal.Decimal] = mapped_column(Numeric(18, 2), nullable=False, server_default="0.00")
    estado_factura: Mapped[str] = mapped_column(String(20), server_default="EMITIDA")
    estado_pago: Mapped[str | None] = mapped_column(String(20))
    id_tasa_factura: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("control_de_tasas.id_tasa"))
    condicion_pago: Mapped[str] = mapped_column(String(10), nullable=False)
    fecha_vencimiento: Mapped[datetime.date | None] = mapped_column(Date)
    observaciones_factura: Mapped[str | None] = mapped_column(String(255))
    id_vendedor: Mapped[int] = mapped_column(BigInteger, ForeignKey("vendedores.id_vendedor"), nullable=False)
    # Descuento manual de factura completa (no por linea -- el descuento por item se
    # maneja directamente bajando precio_unitario, ver ComisionService/VentaService).
    # Igual que precio_unitario < precio de lista, requiere autorizacion de un usuario
    # con permiso 'descuentos'/'crear' -- ver migrations/0020_descuentos_autorizacion.sql,
    # migrations/0021_permiso_autorizar_descuento.sql y VentaService.emitir_factura().
    monto_descuento: Mapped[decimal.Decimal] = mapped_column(Numeric(18, 2), nullable=False, server_default="0.00")
    motivo_descuento: Mapped[str | None] = mapped_column(String(255))
    autorizado_por_descuento: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("usuarios.id_usuario"))
    # Dias de credito efectivamente aplicados a esta factura (configurados en el cliente, o
    # personalizados con autorizacion) -- ver migrations/0025_autorizacion_dias_credito.sql
    # y VentaService.emitir_factura(). NULL en facturas de contado. motivo_dias_credito/
    # autorizado_por_dias_credito solo se pueblan cuando el valor difiere del configurado en
    # Cliente.dias_credito (requiere permiso 'creditos'/'crear').
    dias_credito_aplicados: Mapped[int | None] = mapped_column(Integer)
    motivo_dias_credito: Mapped[str | None] = mapped_column(String(255))
    autorizado_por_dias_credito: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("usuarios.id_usuario"))
    # Venta a credito con el cliente ya moroso (>=1 factura vencida con saldo): exige
    # autorizacion de supervisor con permiso 'facturas_vencidas'/'crear' -- ver
    # migrations/0116_facturas_vencidas_autorizacion.sql y VentaService.emitir_factura().
    motivo_facturas_vencidas: Mapped[str | None] = mapped_column(String(255))
    autorizado_por_facturas_vencidas: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("usuarios.id_usuario"))
    # Snapshot JSON de las lineas al anular (ver migrations/0118): anular_factura()
    # borra factura_detalle para reponer stock, y obtener_factura() reconstruye el
    # detalle informativo desde aqui.
    detalle_anulado: Mapped[str | None] = mapped_column(Text)
    modificado_por: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("usuarios.id_usuario"))
    # Vuelto (cambio) de una factura de contado cuando las formas de pago exceden
    # total_a_cobrar -- el excedente siempre se entrega al cliente (no hay "saldo a
    # favor" como metodo de vuelto). monto_vuelto=0.00 en toda factura sin vuelto
    # (incluidas todas las de credito). Efectivo es libre (metodo_vuelto/
    # referencia_vuelto/autorizado_por_vuelto quedan NULL); pago_movil/transferencia
    # exigen referencia_vuelto + autorizado_por_vuelto (permiso 'vueltos_bancarios'/
    # 'crear', mismo mecanismo que 'descuentos'/'creditos') -- ver
    # migrations/0027_vuelto_factura.sql y VentaService.emitir_factura().
    monto_vuelto: Mapped[decimal.Decimal] = mapped_column(Numeric(18, 2), nullable=False, server_default="0.00")
    metodo_vuelto: Mapped[str | None] = mapped_column(String(20))
    referencia_vuelto: Mapped[str | None] = mapped_column(String(50))
    autorizado_por_vuelto: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("usuarios.id_usuario"))
    fecha_autorizacion_vuelto: Mapped[datetime.datetime | None] = mapped_column(DateTime)

    # Dynamic attributes (not mapped, set by service layer for UI display)
    estado_visual: ClassVar[str] = "EMITIDA"  # Calculated by VentaService for UI display
    metodo_pago: ClassVar[str | None] = None  # Set by VentaService for cash sales
    # Set by VentaService: total_venta - monto_descuento + monto_iva (lo que paga el cliente)
    total_a_cobrar: ClassVar[decimal.Decimal] = decimal.Decimal("0.00")

    cliente = relationship("Cliente")
    usuario = relationship("Usuario", foreign_keys=[id_usuario_factura])
    tasa = relationship("ControlDeTasa")
    vendedor = relationship("Vendedor")
    modificador = relationship("Usuario", foreign_keys=[modificado_por])
    autorizador_descuento = relationship("Usuario", foreign_keys=[autorizado_por_descuento])
    autorizador_dias_credito = relationship("Usuario", foreign_keys=[autorizado_por_dias_credito])
    autorizador_facturas_vencidas = relationship("Usuario", foreign_keys=[autorizado_por_facturas_vencidas])
    autorizador_vuelto = relationship("Usuario", foreign_keys=[autorizado_por_vuelto])


class FacturaDetalle(Base):
    __tablename__ = "factura_detalle"
    __table_args__ = {"implicit_returning": False}

    id_factura_detalle: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    id_factura: Mapped[int] = mapped_column(BigInteger, ForeignKey("factura_venta.id_factura"), nullable=False)
    id_producto_factura: Mapped[int] = mapped_column(BigInteger, ForeignKey("inventario.id_producto"), nullable=False)
    descripcion: Mapped[str | None] = mapped_column(String(255))
    cantidad_producto: Mapped[decimal.Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    observaciones_item: Mapped[str | None] = mapped_column(String(255))
    precio_unitario: Mapped[decimal.Decimal] = mapped_column(Numeric(18, 2), nullable=False)
    tipo_venta: Mapped[str | None] = mapped_column(String(10))

    factura = relationship("FacturaVenta")
    producto = relationship("Inventario")


class Pedido(Base):
    """Pedido tomado por un vendedor (migrations/0100). No mueve stock ni abre cuentas: aparta unidades
    (ver `app/services/reservas_stock.py`) hasta que se factura, rechaza, anula o vence."""

    __tablename__ = "pedidos"

    id_pedido: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    # Lo asigna SQL Server (SEQUENCE en el DEFAULT): se lee de vuelta con un refresh tras el commit.
    numero_pedido: Mapped[str] = mapped_column(String(20), unique=True, server_default=FetchedValue())
    id_cliente: Mapped[int] = mapped_column(BigInteger, ForeignKey("clientes.id_cliente"), nullable=False)
    id_vendedor: Mapped[int] = mapped_column(BigInteger, ForeignKey("vendedores.id_vendedor"), nullable=False)
    condicion_pago: Mapped[str] = mapped_column(String(10), nullable=False)
    estado: Mapped[str] = mapped_column(String(20), server_default="ENVIADO")
    observaciones: Mapped[str | None] = mapped_column(String(255))
    motivo: Mapped[str | None] = mapped_column(String(255))  # por que se rechazo o se anulo
    id_cliente_local: Mapped[str | None] = mapped_column(String(64))
    fecha_creacion: Mapped[datetime.datetime] = mapped_column(DateTime, server_default=func.getdate())
    fecha_vencimiento_reserva: Mapped[datetime.datetime | None] = mapped_column(DateTime)
    id_usuario_creador: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("usuarios.id_usuario"))
    id_usuario_revisor: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("usuarios.id_usuario"))
    fecha_revision: Mapped[datetime.datetime | None] = mapped_column(DateTime)
    id_factura: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("factura_venta.id_factura"))
    fecha_modificacion: Mapped[datetime.datetime | None] = mapped_column(DateTime)

    cliente = relationship("Cliente")
    vendedor = relationship("Vendedor")
    detalles = relationship("PedidoDetalle", back_populates="pedido", order_by="PedidoDetalle.id_pedido_detalle")

    @property
    def total(self) -> decimal.Decimal:
        """Suma de cantidad x precio de las lineas (sin IVA ni descuento: eso lo define la factura). Lee `detalles`:
        quien lista pedidos debe cargarlas (selectinload) para no hacer una consulta por pedido."""
        return sum((d.cantidad * d.precio_unitario for d in self.detalles), decimal.Decimal("0"))


class PedidoDetalle(Base):
    __tablename__ = "pedido_detalle"

    id_pedido_detalle: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    id_pedido: Mapped[int] = mapped_column(BigInteger, ForeignKey("pedidos.id_pedido"), nullable=False)
    id_producto: Mapped[int] = mapped_column(BigInteger, ForeignKey("inventario.id_producto"), nullable=False)
    descripcion: Mapped[str | None] = mapped_column(String(255))
    cantidad: Mapped[decimal.Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    tipo_venta: Mapped[str] = mapped_column(String(10), nullable=False)
    unidades_reservadas: Mapped[decimal.Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    precio_unitario: Mapped[decimal.Decimal] = mapped_column(Numeric(18, 2), nullable=False)

    pedido = relationship("Pedido", back_populates="detalles")
    producto = relationship("Inventario")


class ComisionFactura(Base):
    # implicit_returning=False: esta tabla tiene trigger de auditoria (migrations/0092) y SQL Server
    # no admite OUTPUT sin INTO sobre una tabla con triggers (error 334).
    __tablename__ = "comisiones_factura"
    __table_args__ = {"implicit_returning": False}

    id_comision: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    monto_base_comision: Mapped[decimal.Decimal | None] = mapped_column(Numeric(18, 2))
    monto_venta_comision: Mapped[decimal.Decimal | None] = mapped_column(Numeric(18, 2))
    estado_pago: Mapped[str] = mapped_column(String(10), server_default="pendiente")
    fecha_calculo: Mapped[datetime.datetime | None] = mapped_column(DateTime)
    modificador_por: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("usuarios.id_usuario"))
    id_factura_detalle: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("factura_detalle.id_factura_detalle"),
        nullable=False,
        unique=True,
    )
    creado_por: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("usuarios.id_usuario"))
    # id_vendedor denormalizado desde factura_venta.id_vendedor al calcular (C14): evita un
    # join de 2 saltos (comisiones_factura -> factura_detalle -> factura_venta) en cada
    # consulta de "comisiones pendientes de vendedor X".
    id_vendedor: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("vendedores.id_vendedor"))
    # Monto ya calculado y piso-en-cero (max(0, monto_venta_comision - monto_base_comision))
    # -- lo que realmente se le debe al vendedor por esta linea.
    monto_comision: Mapped[decimal.Decimal] = mapped_column(Numeric(18, 2), server_default="0.00")
    id_pago_comision: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("pagos_comisiones.id_pago_comision"))

    modificador = relationship("Usuario", foreign_keys=[modificador_por])
    detalle = relationship("FacturaDetalle")
    creador = relationship("Usuario", foreign_keys=[creado_por])
    vendedor = relationship("Vendedor")
    pago_comision = relationship("PagoComision")


class Compra(Base):
    __tablename__ = "compras"
    __table_args__ = {"implicit_returning": False}

    id_compra: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    numero_compra: Mapped[str] = mapped_column(String(20), nullable=False, unique=True)
    id_proveedor: Mapped[int] = mapped_column(BigInteger, ForeignKey("proveedores.id_proveedor"), nullable=False)
    id_usuario_compra: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("usuarios.id_usuario"))
    fecha_emision: Mapped[datetime.datetime | None] = mapped_column(DateTime)
    total_compra: Mapped[decimal.Decimal] = mapped_column(Numeric(18, 2), nullable=False)
    estado_compra: Mapped[str | None] = mapped_column(String(20))
    id_tasa_compra: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("control_de_tasas.id_tasa"))
    condicion_pago: Mapped[str] = mapped_column(String(10), nullable=False)
    fecha_vencimiento: Mapped[datetime.date | None] = mapped_column(Date)
    observaciones_compra: Mapped[str | None] = mapped_column(String(255))
    modificado_por: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("usuarios.id_usuario"))
    # NULL para una compra directa (flujo viejo, sin OC); poblada por
    # CompraService.crear_compra_desde_oc() (migrations/0032, ver app/services/compras.py).
    id_oc: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("compra_oc.id_oc"))

    proveedor = relationship("Proveedor")
    usuario = relationship("Usuario", foreign_keys=[id_usuario_compra])
    tasa = relationship("ControlDeTasa")
    modificador = relationship("Usuario", foreign_keys=[modificado_por])
    detalles = relationship("CompraDetalle")
    oc = relationship("CompraOC", foreign_keys=[id_oc])


class CompraDetalle(Base):
    __tablename__ = "compra_detalle"
    __table_args__ = {"implicit_returning": False}

    id_compra_detalle: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    id_compra: Mapped[int] = mapped_column(BigInteger, ForeignKey("compras.id_compra"), nullable=False)
    id_producto_compra: Mapped[int] = mapped_column(BigInteger, ForeignKey("inventario.id_producto"), nullable=False)
    descripcion: Mapped[str | None] = mapped_column(String(255))
    cantidad_producto: Mapped[decimal.Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    costo_unitario: Mapped[decimal.Decimal] = mapped_column(Numeric(18, 2), nullable=False)
    observaciones_item: Mapped[str | None] = mapped_column(String(255))
    # True cuando esta linea viene de CompraService.crear_compra_desde_oc(): el stock ya
    # se sumo al recibir la mercancia (trg_nota_recepcion_detalle_ins), asi que
    # trg_compra_detalle_stock_ins la ignora en vez de sumarla de nuevo (migrations/0032).
    # DEFAULT False preserva el flujo viejo (compra directa) sin cambios.
    stock_ya_contabilizado: Mapped[bool] = mapped_column(Boolean, server_default="0")
    # Linea de la OC de la que salio esta linea de factura (migrations/0087); NULL en compras
    # directas y en facturas anteriores a esa migracion donde el vinculo era ambiguo.
    # CompraService.anular_compra lo usa para devolverle la cantidad a esa linea.
    id_oc_detalle: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("compra_oc_detalle.id_detalle"))

    compra = relationship("Compra", overlaps="detalles")
    producto = relationship("Inventario")


# ── Flujo OC -> NR -> Compra -> Pago (migrations/0032) ──────────────────────────────
# Compra/CompraDetalle arriba quedan sin tocar a proposito -- el vinculo compras.id_oc
# (agregado en 0032) todavia no se mapea aca, se agrega en el paso que conecte los
# servicios de Compra con este flujo nuevo.


class CompraOC(Base):
    __tablename__ = "compra_oc"
    # Tiene trigger de correlativo (migrations/0107): SQL Server no admite OUTPUT sin INTO.
    __table_args__ = {"implicit_returning": False}

    id_oc: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    id_proveedor: Mapped[int] = mapped_column(BigInteger, ForeignKey("proveedores.id_proveedor"), nullable=False)
    numero_oc: Mapped[str] = mapped_column(String(20), nullable=False, unique=True)
    fecha_oc: Mapped[datetime.datetime] = mapped_column(DateTime, server_default=func.getdate())
    # DATE (no DATETIME) -- migrations/0035: es una fecha limite, mismo criterio que
    # Compra.fecha_vencimiento/CuentaPorPagar.fecha_vencimiento en este mismo archivo.
    fecha_estimada_entrega: Mapped[datetime.date | None] = mapped_column(Date)
    cantidad_solicitada: Mapped[decimal.Decimal] = mapped_column(Numeric(18, 4), server_default="0")
    cantidad_recibida: Mapped[decimal.Decimal] = mapped_column(Numeric(18, 4), server_default="0")
    cantidad_facturada: Mapped[decimal.Decimal] = mapped_column(Numeric(18, 4), server_default="0")
    estado: Mapped[str] = mapped_column(String(20), server_default="PENDIENTE")
    motivo_cierre: Mapped[str | None] = mapped_column(String(500))
    total_oc: Mapped[decimal.Decimal] = mapped_column(Numeric(18, 2), server_default="0")
    observaciones: Mapped[str | None] = mapped_column(String(500))
    id_usuario_creador: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("usuarios.id_usuario"))
    fecha_creacion: Mapped[datetime.datetime] = mapped_column(DateTime, server_default=func.getdate())
    id_usuario_modificador: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("usuarios.id_usuario"))
    fecha_modificacion: Mapped[datetime.datetime | None] = mapped_column(DateTime)

    proveedor = relationship("Proveedor")
    usuario_creador = relationship("Usuario", foreign_keys=[id_usuario_creador])
    usuario_modificador = relationship("Usuario", foreign_keys=[id_usuario_modificador])
    detalles = relationship("CompraOCDetalle", back_populates="oc")
    enmiendas = relationship("CompraOCEnmienda", back_populates="oc")
    recepciones = relationship("NotaRecepcion", back_populates="oc")


class CompraOCDetalle(Base):
    __tablename__ = "compra_oc_detalle"
    # Tiene trigger de version en INSERT (migrations/0111): SQL Server no admite OUTPUT sin INTO.
    __table_args__ = {"implicit_returning": False}

    id_detalle: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    id_oc: Mapped[int] = mapped_column(BigInteger, ForeignKey("compra_oc.id_oc"), nullable=False)
    id_producto: Mapped[int] = mapped_column(BigInteger, ForeignKey("inventario.id_producto"), nullable=False)
    cantidad_solicitada: Mapped[decimal.Decimal] = mapped_column(Numeric(18, 4), nullable=False)
    cantidad_recibida: Mapped[decimal.Decimal] = mapped_column(Numeric(18, 4), server_default="0")
    cantidad_facturada: Mapped[decimal.Decimal] = mapped_column(Numeric(18, 4), server_default="0")
    cantidad_pendiente: Mapped[decimal.Decimal] = mapped_column(Numeric(18, 4), server_default="0")
    precio_unitario: Mapped[decimal.Decimal] = mapped_column(Numeric(18, 4), nullable=False)
    total_linea: Mapped[decimal.Decimal] = mapped_column(Numeric(18, 2), nullable=False)

    oc = relationship("CompraOC", back_populates="detalles")
    producto = relationship("Inventario")
    recepciones = relationship("NotaRecepcionDetalle", back_populates="oc_detalle")


class CompraOCEnmienda(Base):
    # implicit_returning=False: trg_compra_oc_enmienda_autorizar (AFTER UPDATE, ver
    # migrations/0032) esta definido sobre esta tabla -- mismo motivo que compras/
    # compra_detalle (ver docs/ESTADO_DEL_PROYECTO.md seccion 3).
    __tablename__ = "compra_oc_enmienda"
    __table_args__ = {"implicit_returning": False}

    id_enmienda: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    id_oc: Mapped[int] = mapped_column(BigInteger, ForeignKey("compra_oc.id_oc"), nullable=False)
    # Linea de la OC que se enmienda (migrations/0088): obligatoria para CANTIDAD y PRECIO,
    # NULL para FECHA (campo unico de cabecera).
    id_oc_detalle: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("compra_oc_detalle.id_detalle"))
    numero_enmienda: Mapped[str] = mapped_column(String(20), nullable=False, unique=True)
    fecha_enmienda: Mapped[datetime.datetime] = mapped_column(DateTime, server_default=func.getdate())
    tipo_cambio: Mapped[str] = mapped_column(String(20), nullable=False)
    cantidad_anterior: Mapped[decimal.Decimal | None] = mapped_column(Numeric(18, 4))
    cantidad_nueva: Mapped[decimal.Decimal | None] = mapped_column(Numeric(18, 4))
    precio_anterior: Mapped[decimal.Decimal | None] = mapped_column(Numeric(18, 4))
    precio_nuevo: Mapped[decimal.Decimal | None] = mapped_column(Numeric(18, 4))
    # DATE (no DATETIME) -- migrations/0035, mismo motivo que CompraOC.fecha_estimada_entrega.
    fecha_entrega_anterior: Mapped[datetime.date | None] = mapped_column(Date)
    fecha_entrega_nueva: Mapped[datetime.date | None] = mapped_column(Date)
    motivo: Mapped[str] = mapped_column(String(500), nullable=False)
    observaciones: Mapped[str | None] = mapped_column(String(500))
    id_usuario_solicitante: Mapped[int] = mapped_column(BigInteger, ForeignKey("usuarios.id_usuario"), nullable=False)
    id_usuario_autorizador: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("usuarios.id_usuario"))
    fecha_autorizacion: Mapped[datetime.datetime | None] = mapped_column(DateTime)
    estado_enmienda: Mapped[str] = mapped_column(String(20), server_default="PENDIENTE")

    oc = relationship("CompraOC", back_populates="enmiendas")
    solicitante = relationship("Usuario", foreign_keys=[id_usuario_solicitante])
    autorizador = relationship("Usuario", foreign_keys=[id_usuario_autorizador])


class NotaRecepcion(Base):
    __tablename__ = "nota_recepcion"
    # Tiene trigger de correlativo (migrations/0107): SQL Server no admite OUTPUT sin INTO.
    __table_args__ = {"implicit_returning": False}

    id_nr: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    id_oc: Mapped[int] = mapped_column(BigInteger, ForeignKey("compra_oc.id_oc"), nullable=False)
    numero_nr: Mapped[str] = mapped_column(String(20), nullable=False, unique=True)
    fecha_recepcion: Mapped[datetime.datetime] = mapped_column(DateTime, server_default=func.getdate())
    estado: Mapped[str] = mapped_column(String(20), server_default="RECIBIDA")
    observaciones: Mapped[str | None] = mapped_column(String(500))
    id_usuario_recepcion: Mapped[int] = mapped_column(BigInteger, ForeignKey("usuarios.id_usuario"), nullable=False)
    fecha_creacion: Mapped[datetime.datetime] = mapped_column(DateTime, server_default=func.getdate())

    oc = relationship("CompraOC", back_populates="recepciones")
    usuario_recepcion = relationship("Usuario")
    detalles = relationship("NotaRecepcionDetalle", back_populates="nota_recepcion")
    devoluciones = relationship("NotaDevolucion", back_populates="nota_recepcion")


class NotaRecepcionDetalle(Base):
    # implicit_returning=False: trg_nota_recepcion_detalle_ins (AFTER INSERT, ver
    # migrations/0032) esta definido sobre esta tabla.
    __tablename__ = "nota_recepcion_detalle"
    __table_args__ = {"implicit_returning": False}

    id_detalle: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    id_nr: Mapped[int] = mapped_column(BigInteger, ForeignKey("nota_recepcion.id_nr"), nullable=False)
    id_oc_detalle: Mapped[int] = mapped_column(BigInteger, ForeignKey("compra_oc_detalle.id_detalle"), nullable=False)
    id_producto: Mapped[int] = mapped_column(BigInteger, ForeignKey("inventario.id_producto"), nullable=False)
    cantidad_recibida: Mapped[decimal.Decimal] = mapped_column(Numeric(18, 4), nullable=False)
    cantidad_rechazada: Mapped[decimal.Decimal] = mapped_column(Numeric(18, 4), server_default="0")
    precio_unitario: Mapped[decimal.Decimal] = mapped_column(Numeric(18, 4), nullable=False)
    total_linea: Mapped[decimal.Decimal] = mapped_column(Numeric(18, 2), nullable=False)

    nota_recepcion = relationship("NotaRecepcion", back_populates="detalles")
    oc_detalle = relationship("CompraOCDetalle", back_populates="recepciones")
    producto = relationship("Inventario")


class NotaDevolucion(Base):
    __tablename__ = "nota_devolucion"
    # Tiene trigger de correlativo (migrations/0107): SQL Server no admite OUTPUT sin INTO.
    __table_args__ = {"implicit_returning": False}

    id_devolucion: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    id_nr: Mapped[int] = mapped_column(BigInteger, ForeignKey("nota_recepcion.id_nr"), nullable=False)
    numero_nota_devolucion: Mapped[str] = mapped_column(String(20), nullable=False, unique=True)
    fecha_devolucion: Mapped[datetime.datetime] = mapped_column(DateTime, server_default=func.getdate())
    motivo: Mapped[str] = mapped_column(String(50), nullable=False)
    cantidad_total: Mapped[decimal.Decimal] = mapped_column(Numeric(18, 4), server_default="0")
    estado: Mapped[str] = mapped_column(String(20), server_default="PENDIENTE")
    observaciones: Mapped[str | None] = mapped_column(String(500))
    id_usuario_creador: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("usuarios.id_usuario"))
    fecha_creacion: Mapped[datetime.datetime] = mapped_column(DateTime, server_default=func.getdate())

    nota_recepcion = relationship("NotaRecepcion", back_populates="devoluciones")
    usuario_creador = relationship("Usuario")
    detalles = relationship("NotaDevolucionDetalle", back_populates="devolucion")


class NotaDevolucionDetalle(Base):
    # La devolucion es solo el documento que respalda lo rechazado al recibir (migrations/
    # 0086): ya no mueve stock. implicit_returning=False se conserva por seguridad (esta
    # tabla tuvo trigger hasta esa migracion).
    __tablename__ = "nota_devolucion_detalle"
    __table_args__ = {"implicit_returning": False}

    id_detalle: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    id_devolucion: Mapped[int] = mapped_column(BigInteger, ForeignKey("nota_devolucion.id_devolucion"), nullable=False)
    id_producto: Mapped[int] = mapped_column(BigInteger, ForeignKey("inventario.id_producto"), nullable=False)
    cantidad_devuelta: Mapped[decimal.Decimal] = mapped_column(Numeric(18, 4), nullable=False)
    precio_unitario: Mapped[decimal.Decimal] = mapped_column(Numeric(18, 4), nullable=False)
    total_linea: Mapped[decimal.Decimal] = mapped_column(Numeric(18, 2), nullable=False)

    devolucion = relationship("NotaDevolucion", back_populates="detalles")
    producto = relationship("Inventario")


class CuentaPorCobrar(Base):
    __tablename__ = "cuentas_por_cobrar"
    # trg_cxc_libera_comisiones (migrations/0045_comisiones_estado_liberada.sql) es un
    # AFTER UPDATE sobre esta tabla -- SQL Server no permite OUTPUT inserted.* en un UPDATE
    # sobre una tabla con triggers.
    __table_args__ = {"implicit_returning": False}

    id_cuenta_por_cobrar: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    id_factura: Mapped[int] = mapped_column(BigInteger, ForeignKey("factura_venta.id_factura"), nullable=False)
    saldo_pendiente: Mapped[decimal.Decimal] = mapped_column(Numeric(18, 2), nullable=False)
    saldo_favor: Mapped[decimal.Decimal] = mapped_column(Numeric(18, 2), server_default="0.00")
    fecha_vencimiento: Mapped[datetime.date | None] = mapped_column(Date)
    estado: Mapped[str] = mapped_column(String(10), server_default="pendiente")
    creado_por: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("usuarios.id_usuario"))
    fecha_creacion: Mapped[datetime.datetime | None] = mapped_column(DateTime)

    factura = relationship("FacturaVenta")
    creador = relationship("Usuario")


class CuentaPorCobrarBCV(Base):
    """Cuentas por cobrar con precios incrementados por porcentaje BCV.

    Se generan automáticamente cuando se factura con un porcentaje de incremento BCV.
    Los precios de los productos (precio_1, precio_2, precio_3) se incrementan por
    el porcentaje especificado y se almacenan en esta cuenta separada del cliente.
    """

    __tablename__ = "cuentas_por_cobrar_bcv"
    __table_args__ = {"implicit_returning": False}

    id_cuenta_por_cobrar: Mapped[int] = mapped_column(
        "id_cuenta_por_cobrar", BigInteger, primary_key=True, autoincrement=True
    )
    id_factura: Mapped[int] = mapped_column(BigInteger, ForeignKey("factura_venta.id_factura"), nullable=False)
    saldo_pendiente: Mapped[decimal.Decimal] = mapped_column(Numeric(18, 2), nullable=False, server_default="0.00")
    fecha_vencimiento: Mapped[datetime.date | None] = mapped_column(Date)
    estado: Mapped[str] = mapped_column(String(50), nullable=False)
    creado_por: Mapped[int] = mapped_column(BigInteger, ForeignKey("usuarios.id_usuario"), nullable=False)
    fecha_creacion: Mapped[datetime.datetime] = mapped_column(DateTime, server_default=func.getdate())
    saldo_favor: Mapped[decimal.Decimal | None] = mapped_column(Numeric(18, 2))
    porcentaje: Mapped[decimal.Decimal | None] = mapped_column(Numeric(5, 2))
    dias_credito: Mapped[int | None] = mapped_column(Integer)
    fecha_emision: Mapped[datetime.date | None] = mapped_column(Date)

    factura = relationship("FacturaVenta")
    creador = relationship("Usuario")


class CuentaPorPagar(Base):
    __tablename__ = "cuentas_por_pagar"
    # implicit_returning=False por simetria con CuentaPorCobrar (arriba): hoy no hay
    # ningun trigger AFTER UPDATE sobre cuentas_por_pagar (trg_compras_cxp esta sobre
    # dbo.compras, no aca), asi que esto no cambia comportamiento actual -- pero si el
    # dia de manana se agrega un equivalente a trg_cxc_libera_comisiones del lado de
    # compras, este modelo ya no quedaria como el unico desalineado con el resto de las
    # tablas con trigger (hallazgo 4.4, auditoria 2026-09-05).
    __table_args__ = {"implicit_returning": False}

    id_cuenta: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    saldo_pendiente: Mapped[decimal.Decimal] = mapped_column(Numeric(18, 2), nullable=False)
    fecha_emision: Mapped[datetime.date | None] = mapped_column(Date)
    fecha_vencimiento: Mapped[datetime.date | None] = mapped_column(Date)
    estado: Mapped[str] = mapped_column(String(10), server_default="pendiente")
    id_compra: Mapped[int] = mapped_column(BigInteger, ForeignKey("compras.id_compra"), nullable=False)
    creado_por: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("usuarios.id_usuario"))
    fecha_creacion: Mapped[datetime.datetime | None] = mapped_column(DateTime)

    compra = relationship("Compra")
    creador = relationship("Usuario")


class CuentaPorCobrarOtro(Base):
    __tablename__ = "cuentas_por_cobrar_otros"
    # Tiene trigger de version (migrations/0111): SQL Server no admite OUTPUT sin INTO.
    __table_args__ = {"implicit_returning": False}

    id_cuenta: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    monto_total: Mapped[decimal.Decimal] = mapped_column(Numeric(18, 2), nullable=False)
    fecha_emision: Mapped[datetime.datetime | None] = mapped_column(DateTime)
    descripcion: Mapped[str | None] = mapped_column(String(255))
    id_cliente: Mapped[int] = mapped_column(BigInteger, ForeignKey("clientes.id_cliente"), nullable=False)
    saldo_pendiente: Mapped[decimal.Decimal] = mapped_column(Numeric(18, 2), nullable=False)
    fecha_vencimiento: Mapped[datetime.date | None] = mapped_column(Date)
    estado: Mapped[str] = mapped_column(String(10), nullable=False)
    creado_por: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("usuarios.id_usuario"))

    cliente = relationship("Cliente")
    creador = relationship("Usuario")


class ConciliacionPartida(Base):
    """Cada aplicacion de una partida no conciliada (transferencia sin identificar) a una
    factura del cliente. Deja constancia (monto, quien, cuando) para el historial del cliente;
    no mueve caja/banco: el dinero ya entro con la transferencia (migrations/0090)."""

    __tablename__ = "conciliaciones_partida"
    # Tiene trigger de version (migrations/0111): SQL Server no admite OUTPUT sin INTO.
    __table_args__ = {"implicit_returning": False}

    id_conciliacion: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    id_partida: Mapped[int] = mapped_column(BigInteger, ForeignKey("cuentas_por_pagar_otros.id_cuenta"), nullable=False)
    id_cuenta_por_cobrar: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("cuentas_por_cobrar.id_cuenta_por_cobrar"), nullable=False
    )
    monto: Mapped[decimal.Decimal] = mapped_column(Numeric(18, 2), nullable=False)
    fecha_conciliacion: Mapped[datetime.datetime] = mapped_column(DateTime, server_default=func.getdate())
    conciliado_por: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("usuarios.id_usuario"))

    partida = relationship("CuentaPorPagarOtro")
    cuenta_por_cobrar = relationship("CuentaPorCobrar")


class CuentaPorPagarOtro(Base):
    """Pese al nombre, NO son pasivos comerciales: registran dinero ya recibido en una
    cuenta bancaria de la empresa (transferencia de un cliente sin comprobante) que aun
    no se ha podido identificar/conciliar. La conciliacion aplica el monto contra la
    cuenta_por_cobrar del cliente identificado sin generar un nuevo banco_movimientos,
    ya que el ingreso del dinero ya quedo contabilizado cuando llego la transferencia.
    """

    __tablename__ = "cuentas_por_pagar_otros"
    # Tiene trigger de version (migrations/0111): SQL Server no admite OUTPUT sin INTO.
    __table_args__ = {"implicit_returning": False}

    id_cuenta: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    id_cuenta_bancaria: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("cuentas_bancarias.id_cuenta"), nullable=False
    )
    id_movimiento: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("banco_movimientos.id_movimiento"))
    monto_total: Mapped[decimal.Decimal] = mapped_column(Numeric(18, 2), nullable=False)
    saldo_pendiente: Mapped[decimal.Decimal] = mapped_column(Numeric(18, 2), nullable=False)
    fecha_recepcion: Mapped[datetime.datetime] = mapped_column(DateTime, server_default=func.getdate())
    referencia_bancaria: Mapped[str | None] = mapped_column(String(100))
    descripcion: Mapped[str | None] = mapped_column(String(255))
    estado: Mapped[str] = mapped_column(String(10), server_default="pendiente")
    id_cliente_identificado: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("clientes.id_cliente"))
    conciliado_por: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("usuarios.id_usuario"))
    fecha_conciliacion: Mapped[datetime.datetime | None] = mapped_column(DateTime)
    creado_por: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("usuarios.id_usuario"))
    fecha_creacion: Mapped[datetime.datetime] = mapped_column(DateTime, server_default=func.getdate())

    cuenta_bancaria = relationship("CuentaBancaria")
    movimiento = relationship("BancoMovimiento")
    cliente_identificado = relationship("Cliente", foreign_keys=[id_cliente_identificado])
    conciliador = relationship("Usuario", foreign_keys=[conciliado_por])
    creador = relationship("Usuario", foreign_keys=[creado_por])


class NotaCreditoCliente(Base):
    """Saldo a favor del cliente generado al anular una factura que ya tenia pagos
    aplicados: en vez de revertir el pago (borrar/editar caja_movimientos o
    banco_movimientos ya registrados, potencialmente de un turno ya cerrado o
    conciliado), el dinero ya cobrado queda como credito disponible para aplicar a una
    compra futura o devolver luego como una operacion nueva, real y fechada -- ver
    NotaCreditoService y la nota en VentaService.anular_factura.

    Es un documento fiscal que la empresa emite (reduce lo que el cliente le debe), por
    eso numero_nota_credito es correlativo y unico, igual que factura_venta.numero_factura
    -- reportable al SENIAT cuando se solicite."""

    __tablename__ = "notas_credito_clientes"
    __table_args__ = {"implicit_returning": False}

    id_nota_credito: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    numero_nota_credito: Mapped[str] = mapped_column(String(20), nullable=False, unique=True)
    id_cliente: Mapped[int] = mapped_column(BigInteger, ForeignKey("clientes.id_cliente"), nullable=False)
    id_factura_origen: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("factura_venta.id_factura"), nullable=True
    )
    monto: Mapped[decimal.Decimal] = mapped_column(Numeric(18, 2), nullable=False)
    saldo_disponible: Mapped[decimal.Decimal] = mapped_column(Numeric(18, 2), nullable=False)
    motivo: Mapped[str | None] = mapped_column(String(255))
    estado: Mapped[str] = mapped_column(String(15), server_default="disponible")
    # Fecha_pago compartida por los pagos_cobros del abono que dejo esta nota como
    # excedente (migrations/0105): el estado de cuenta la suma a la fila del abono
    # para mostrar el pago exacto. NULL en notas de anulacion/otros origenes.
    fecha_pago_origen: Mapped[datetime.datetime | None] = mapped_column(DateTime, nullable=True)
    # La bolsa a la que pertenece (migrations/0115): el saldo BCV solo paga facturas BCV y el normal solo normales.
    es_bcv: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="0")
    creado_por: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("usuarios.id_usuario"))
    fecha_creacion: Mapped[datetime.datetime] = mapped_column(DateTime, server_default=func.getdate())

    cliente = relationship("Cliente")
    factura_origen = relationship("FacturaVenta")
    creador = relationship("Usuario")


class AplicacionNotaCreditoCliente(Base):
    """Cada vez que una nota de credito se aplica a una factura del cliente (migrations/0100). Aplicar una nota baja
    el saldo de la cuenta por cobrar sin crear un pago, y esta fila es la constancia: nota, cuenta destino, monto,
    fecha y quien. Se escribe en la misma transaccion que baja el saldo. El estado de cuenta del reporte y el
    historial del cliente leen de aqui (antes parseaban un evento de Auditoria)."""

    __tablename__ = "aplicaciones_nota_credito_cliente"
    # Tiene trigger de auditoria (migrations/0100): SQL Server no admite OUTPUT sin INTO sobre una tabla con triggers.
    __table_args__ = {"implicit_returning": False}

    id_aplicacion: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    id_nota_credito: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("notas_credito_clientes.id_nota_credito"), nullable=False
    )
    id_cuenta_por_cobrar: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("cuentas_por_cobrar.id_cuenta_por_cobrar"), nullable=False
    )
    monto: Mapped[decimal.Decimal] = mapped_column(Numeric(18, 2), nullable=False)
    fecha_aplicacion: Mapped[datetime.datetime] = mapped_column(DateTime, server_default=func.getdate())
    aplicado_por: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("usuarios.id_usuario"))
    # migrations/0112: si bajo la deuda de una factura BCV, de que cuenta BCV. NULL = de la cuenta normal.
    id_cuenta_por_cobrar_bcv: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("cuentas_por_cobrar_bcv.id_cuenta_por_cobrar"), nullable=True
    )
    # migrations/0109: aplicada sola al facturar a credito, o a mano.
    automatica: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")
    # Anulada la factura, el monto vuelve a la misma nota y la fila queda como constancia: ya no cuenta en los saldos.
    fecha_reversion: Mapped[datetime.datetime | None] = mapped_column(DateTime, nullable=True)
    revertida_por: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("usuarios.id_usuario"))

    nota = relationship("NotaCreditoCliente")
    cuenta_por_cobrar = relationship("CuentaPorCobrar")


class DevolucionNotaCredito(Base):
    """Cada devolucion en efectivo/banco del saldo a favor de una nota de credito de
    cliente (NotaCreditoService.devolver_nota_credito_cliente, migrations/0106).
    Es un egreso real de dinero -- a diferencia de aplicar_nota_credito_cliente, que
    es una transferencia contable interna -- y esta fila es su constancia en la misma
    transaccion que baja saldo_disponible y registra el egreso en caja/banco. El
    estado de cuenta del reporte la muestra como un cargo (salida) del cliente."""

    __tablename__ = "devoluciones_nota_credito"
    # Tiene trigger de auditoria (migrations/0106): SQL Server no admite OUTPUT sin INTO.
    __table_args__ = {"implicit_returning": False}

    id_devolucion: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    id_nota_credito: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("notas_credito_clientes.id_nota_credito"), nullable=False
    )
    monto: Mapped[decimal.Decimal] = mapped_column(Numeric(18, 2), nullable=False)
    metodo_devolucion: Mapped[str | None] = mapped_column(String(20))
    fecha_devolucion: Mapped[datetime.datetime] = mapped_column(DateTime, server_default=func.getdate())
    devuelto_por: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("usuarios.id_usuario"))
    autorizado_por: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("usuarios.id_usuario"))

    nota = relationship("NotaCreditoCliente")


class NotaCreditoProveedor(Base):
    """Simetrico a NotaCreditoCliente, para el lado de compras: saldo a favor de la
    empresa cuando se anula una compra que ya tenia pagos aplicados al proveedor."""

    __tablename__ = "notas_credito_proveedores"
    __table_args__ = {"implicit_returning": False}

    id_nota_credito: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    id_proveedor: Mapped[int] = mapped_column(BigInteger, ForeignKey("proveedores.id_proveedor"), nullable=False)
    id_compra_origen: Mapped[int] = mapped_column(BigInteger, ForeignKey("compras.id_compra"), nullable=False)
    monto: Mapped[decimal.Decimal] = mapped_column(Numeric(18, 2), nullable=False)
    saldo_disponible: Mapped[decimal.Decimal] = mapped_column(Numeric(18, 2), nullable=False)
    motivo: Mapped[str | None] = mapped_column(String(255))
    estado: Mapped[str] = mapped_column(String(15), server_default="disponible")
    creado_por: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("usuarios.id_usuario"))
    fecha_creacion: Mapped[datetime.datetime] = mapped_column(DateTime, server_default=func.getdate())

    proveedor = relationship("Proveedor")
    compra_origen = relationship("Compra")
    creador = relationship("Usuario")


class AplicacionNotaCreditoProveedor(Base):
    """Cada vez que una nota de credito de proveedor se aplica a una cuenta por pagar (migrations/0101): espejo de
    AplicacionNotaCreditoCliente. Aplicar una nota baja el saldo de la cuenta por pagar sin crear un pago, y esta fila
    es la constancia, escrita en la misma transaccion que baja el saldo. El estado de cuenta de proveedor y la
    antiguedad de cuentas por pagar leen de aqui."""

    __tablename__ = "aplicaciones_nota_credito_proveedor"
    # Tiene trigger de auditoria (migrations/0101): SQL Server no admite OUTPUT sin INTO sobre una tabla con triggers.
    __table_args__ = {"implicit_returning": False}

    id_aplicacion: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    id_nota_credito: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("notas_credito_proveedores.id_nota_credito"), nullable=False
    )
    id_cuenta_por_pagar: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("cuentas_por_pagar.id_cuenta"), nullable=False
    )
    monto: Mapped[decimal.Decimal] = mapped_column(Numeric(18, 2), nullable=False)
    fecha_aplicacion: Mapped[datetime.datetime] = mapped_column(DateTime, server_default=func.getdate())
    aplicado_por: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("usuarios.id_usuario"))
    # migrations/0110: anulada la compra, el monto vuelve a la nota y la fila queda como constancia.
    fecha_reversion: Mapped[datetime.datetime | None] = mapped_column(DateTime, nullable=True)
    revertida_por: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("usuarios.id_usuario"))

    nota = relationship("NotaCreditoProveedor")
    cuenta_por_pagar = relationship("CuentaPorPagar")


class Banco(Base):
    __tablename__ = "bancos"

    id_banco: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    codigo_banco: Mapped[str | None] = mapped_column(String(4))
    nombre_banco: Mapped[str | None] = mapped_column(String(100))
    tipo_banco: Mapped[str | None] = mapped_column(String(30))
    identificacion_banco: Mapped[str | None] = mapped_column(String(20), unique=True)
    correo_banco: Mapped[str | None] = mapped_column(String(150))
    numero_telefono_banco: Mapped[str | None] = mapped_column(String(20))
    modificado_por: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("usuarios.id_usuario"))
    creado_por: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("usuarios.id_usuario"))
    fecha_creacion: Mapped[datetime.datetime | None] = mapped_column(DateTime)
    estado_banco: Mapped[str] = mapped_column(String(20), server_default="ACTIVO")

    modificador = relationship("Usuario", foreign_keys=[modificado_por])
    creador = relationship("Usuario", foreign_keys=[creado_por])


class CuentaBancaria(Base):
    # implicit_returning=False: esta tabla tiene trigger de auditoria (migrations/0092) y SQL Server
    # no admite OUTPUT sin INTO sobre una tabla con triggers (error 334).
    __tablename__ = "cuentas_bancarias"
    __table_args__ = {"implicit_returning": False}

    id_cuenta: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    id_banco: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("bancos.id_banco"))
    numero_cuenta: Mapped[str | None] = mapped_column(String(30))
    tipo_cuenta_banco: Mapped[str | None] = mapped_column(String(10))
    nombre_titular: Mapped[str | None] = mapped_column(String(150))
    identificacion_titular: Mapped[str | None] = mapped_column(String(20))
    saldo_total_banco: Mapped[decimal.Decimal] = mapped_column(Numeric(18, 2), server_default="0.00")
    saldo_total_banco_bs: Mapped[decimal.Decimal] = mapped_column(Numeric(18, 2), server_default="0.00")
    # Saldo en pesos de las cuentas COP (migracion 0098): el monto "local" de cada movimiento
    # (banco_movimientos.monto_bolivares) va a este saldo si la cuenta es COP y a saldo_total_banco_bs si no.
    saldo_total_banco_cop: Mapped[decimal.Decimal] = mapped_column(Numeric(20, 2), server_default="0.00")
    creado_por: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("usuarios.id_usuario"))
    fecha_creacion: Mapped[datetime.datetime | None] = mapped_column(DateTime)
    estado_cuenta: Mapped[str] = mapped_column(String(20), server_default="ACTIVO")
    # 'VES' (bolivares) o 'USD' (dolares), migracion 0096: decide que metodos de pago pueden usar la cuenta.
    moneda: Mapped[str] = mapped_column(String(3), server_default="VES")

    banco = relationship("Banco")
    creador = relationship("Usuario")


class Caja(Base):
    __tablename__ = "cajas"
    __table_args__ = {"implicit_returning": False}

    id_caja: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    nombre_caja: Mapped[str | None] = mapped_column(String(50))
    estado_caja: Mapped[str | None] = mapped_column(String(20))
    saldo_apertura: Mapped[decimal.Decimal] = mapped_column(Numeric(18, 2), server_default="0.00")
    saldo_cierre: Mapped[decimal.Decimal | None] = mapped_column(Numeric(18, 2))
    fecha_apertura: Mapped[datetime.datetime | None] = mapped_column(DateTime)
    fecha_cierre: Mapped[datetime.datetime | None] = mapped_column(DateTime)
    id_usuario: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("usuarios.id_usuario"))
    modificado_por: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("usuarios.id_usuario"))
    equipo: Mapped[str | None] = mapped_column(String(128))

    usuario = relationship("Usuario", foreign_keys=[id_usuario])
    modificador = relationship("Usuario", foreign_keys=[modificado_por])


class PagoCobro(Base):
    __tablename__ = "pagos_cobros"
    __table_args__ = {"implicit_returning": False}

    id_pago_cobro: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    id_cuenta_por_cobrar: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("cuentas_por_cobrar.id_cuenta_por_cobrar"),
        nullable=False,
    )
    id_cuenta_bancaria: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("cuentas_bancarias.id_cuenta"))
    id_caja: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("cajas.id_caja"))
    id_tasa: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("control_de_tasas.id_tasa"))
    metodo_pago: Mapped[str] = mapped_column(String(20), nullable=False)
    # Moneda del monto tal como se recibio (ver monto_moneda_origen); "monto" (abajo) queda
    # siempre en USD -- el equivalente que efectivamente se aplica contra saldo_pendiente,
    # ver migrations/0024_pagos_contado_multimetodo.sql.
    moneda: Mapped[str] = mapped_column(String(10), nullable=False, server_default="USD")
    monto: Mapped[decimal.Decimal] = mapped_column(Numeric(18, 2), nullable=False)
    monto_moneda_origen: Mapped[decimal.Decimal | None] = mapped_column(Numeric(18, 2))
    monto_bolivares: Mapped[decimal.Decimal | None] = mapped_column(Numeric(20, 2))
    tasa_cambio: Mapped[decimal.Decimal | None] = mapped_column(Numeric(18, 2))
    referencia: Mapped[str | None] = mapped_column(String(100))
    descripcion: Mapped[str | None] = mapped_column(String(255))
    fecha_pago: Mapped[datetime.datetime] = mapped_column(DateTime, server_default=func.getdate())
    creado_por: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("usuarios.id_usuario"))

    cuenta_por_cobrar = relationship("CuentaPorCobrar")
    cuenta_bancaria = relationship("CuentaBancaria")
    caja = relationship("Caja")
    tasa = relationship("ControlDeTasa")
    creador = relationship("Usuario")


class PagoCobroBCV(Base):
    """Pago aplicado a una CuentaPorCobrarBCV. A diferencia de PagoCobro no hay trigger: el
    saldo de la cuenta BCV y el ingreso en caja/banco los resuelve PagoBCVService (ver
    app/services/pagos_bcv.py y migrations/0078). Mismo significado de columnas que
    PagoCobro: `monto` siempre en USD (lo que se descuenta del saldo), `moneda`/
    `monto_moneda_origen` lo recibido tal cual, `monto_bolivares`/`tasa_cambio` el detalle en Bs."""

    # implicit_returning=False: esta tabla tiene trigger de auditoria (migrations/0092) y SQL Server
    # no admite OUTPUT sin INTO sobre una tabla con triggers (error 334).
    __tablename__ = "pagos_cobros_bcv"
    __table_args__ = {"implicit_returning": False}

    id_pago_cobro_bcv: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    id_cuenta_por_cobrar: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("cuentas_por_cobrar_bcv.id_cuenta_por_cobrar"), nullable=False
    )
    id_cuenta_bancaria: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("cuentas_bancarias.id_cuenta"))
    id_caja: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("cajas.id_caja"))
    id_tasa: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("control_de_tasas.id_tasa"))
    metodo_pago: Mapped[str] = mapped_column(String(20), nullable=False)
    moneda: Mapped[str] = mapped_column(String(10), nullable=False, server_default="USD")
    monto: Mapped[decimal.Decimal] = mapped_column(Numeric(18, 2), nullable=False)
    monto_moneda_origen: Mapped[decimal.Decimal | None] = mapped_column(Numeric(18, 2))
    monto_bolivares: Mapped[decimal.Decimal | None] = mapped_column(Numeric(20, 2))
    tasa_cambio: Mapped[decimal.Decimal | None] = mapped_column(Numeric(18, 2))
    referencia: Mapped[str | None] = mapped_column(String(100))
    descripcion: Mapped[str | None] = mapped_column(String(255))
    fecha_pago: Mapped[datetime.datetime] = mapped_column(DateTime, server_default=func.getdate())
    creado_por: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("usuarios.id_usuario"))

    cuenta_por_cobrar = relationship("CuentaPorCobrarBCV")
    cuenta_bancaria = relationship("CuentaBancaria")
    caja = relationship("Caja")
    tasa = relationship("ControlDeTasa")


class PagoProveedor(Base):
    __tablename__ = "pagos_proveedores"
    __table_args__ = {"implicit_returning": False}

    id_pago_proveedor: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    id_cuenta_por_pagar: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("cuentas_por_pagar.id_cuenta"), nullable=False
    )
    id_cuenta_bancaria: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("cuentas_bancarias.id_cuenta"))
    id_caja: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("cajas.id_caja"))
    id_tasa: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("control_de_tasas.id_tasa"))
    metodo_pago: Mapped[str] = mapped_column(String(20), nullable=False)
    monto: Mapped[decimal.Decimal] = mapped_column(Numeric(18, 2), nullable=False)
    monto_bolivares: Mapped[decimal.Decimal | None] = mapped_column(Numeric(20, 2))
    tasa_cambio: Mapped[decimal.Decimal | None] = mapped_column(Numeric(18, 2))
    referencia: Mapped[str | None] = mapped_column(String(100))
    fecha_pago: Mapped[datetime.datetime] = mapped_column(DateTime, server_default=func.getdate())
    creado_por: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("usuarios.id_usuario"))

    cuenta_por_pagar = relationship("CuentaPorPagar")
    cuenta_bancaria = relationship("CuentaBancaria")
    caja = relationship("Caja")
    tasa = relationship("ControlDeTasa")
    creador = relationship("Usuario")


class PagoComision(Base):
    """Pago real (caja/banco) de un batch de ComisionFactura pendientes de un vendedor
    (C14). A diferencia de PagoCobro/PagoProveedor no tiene trigger INSTEAD OF INSERT: no
    hay saldo_pendiente parcial que proteger, un pago de comision liquida todo lo
    pendiente de una vez -- ver PagoComisionService.pagar_comisiones_vendedor()."""

    __tablename__ = "pagos_comisiones"
    __table_args__ = {"implicit_returning": False}

    id_pago_comision: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    id_vendedor: Mapped[int] = mapped_column(BigInteger, ForeignKey("vendedores.id_vendedor"), nullable=False)
    id_cuenta_bancaria: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("cuentas_bancarias.id_cuenta"))
    id_caja: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("cajas.id_caja"))
    metodo_pago: Mapped[str] = mapped_column(String(20), nullable=False)
    monto: Mapped[decimal.Decimal] = mapped_column(Numeric(18, 2), nullable=False)
    referencia: Mapped[str | None] = mapped_column(String(100))
    fecha_pago: Mapped[datetime.datetime] = mapped_column(DateTime, server_default=func.getdate())
    creado_por: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("usuarios.id_usuario"))

    vendedor = relationship("Vendedor")
    cuenta_bancaria = relationship("CuentaBancaria")
    caja = relationship("Caja")
    creador = relationship("Usuario")


class BancoMovimiento(Base):
    __tablename__ = "banco_movimientos"
    __table_args__ = {"implicit_returning": False}

    id_movimiento: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    id_cuenta: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("cuentas_bancarias.id_cuenta"))
    tipo_movimiento: Mapped[str | None] = mapped_column(String(15))
    monto_movimiento: Mapped[decimal.Decimal | None] = mapped_column(Numeric(18, 2))
    monto_bolivares: Mapped[decimal.Decimal | None] = mapped_column(Numeric(20, 2))
    tasa_cambio: Mapped[decimal.Decimal | None] = mapped_column(Numeric(18, 2))
    id_tasa: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("control_de_tasas.id_tasa"))
    fecha_movimiento: Mapped[datetime.datetime | None] = mapped_column(DateTime)
    referencia_movimiento: Mapped[str | None] = mapped_column(String(100))
    descripcion_movimiento: Mapped[str | None] = mapped_column(String(255))
    creado_por: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("usuarios.id_usuario"))
    fecha_creacion: Mapped[datetime.datetime | None] = mapped_column(DateTime)
    id_pago_cobro: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("pagos_cobros.id_pago_cobro"))
    id_pago_proveedor: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("pagos_proveedores.id_pago_proveedor"))
    id_pago_comision: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("pagos_comisiones.id_pago_comision"))
    id_pago_cobro_bcv: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("pagos_cobros_bcv.id_pago_cobro_bcv"))

    cuenta = relationship("CuentaBancaria")
    creador = relationship("Usuario")
    tasa = relationship("ControlDeTasa")
    pago_cobro = relationship("PagoCobro")
    pago_proveedor = relationship("PagoProveedor")
    pago_comision = relationship("PagoComision")
    pago_cobro_bcv = relationship("PagoCobroBCV")


class CajaMovimiento(Base):
    __tablename__ = "caja_movimientos"
    __table_args__ = {"implicit_returning": False}

    id_movimiento: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    id_caja: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("cajas.id_caja"))
    tipo_movimiento: Mapped[str | None] = mapped_column(String(10))
    descripcion_movimiento: Mapped[str | None] = mapped_column(String(255))
    monto_movimiento: Mapped[decimal.Decimal | None] = mapped_column(Numeric(18, 2))
    fecha_registro: Mapped[datetime.datetime | None] = mapped_column(DateTime)
    id_pago_cobro: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("pagos_cobros.id_pago_cobro"))
    id_pago_proveedor: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("pagos_proveedores.id_pago_proveedor"))
    id_pago_comision: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("pagos_comisiones.id_pago_comision"))
    id_pago_cobro_bcv: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("pagos_cobros_bcv.id_pago_cobro_bcv"))
    creado_por: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("usuarios.id_usuario"))

    caja = relationship("Caja")
    pago_cobro = relationship("PagoCobro")
    pago_proveedor = relationship("PagoProveedor")
    pago_comision = relationship("PagoComision")
    creador = relationship("Usuario")
