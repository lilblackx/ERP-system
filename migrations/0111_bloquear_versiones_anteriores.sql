-- Las computadoras con una version anterior de la app no pueden seguir escribiendo.
--
-- Una estacion vieja contra una base actualizada no aplica el saldo a favor, al anular pierde dinero (lo corregido en
-- 0109/0110) y arma mal las relaciones. La app anterior no comprueba nada que la detenga (solo si FALTAN migraciones),
-- asi que el freno tiene que estar en la base.
--
-- Como se reconoce: la app se identifica ante SQL Server como "NexoERP/<nivel>" (APP_NAME(), app/config.py). Las
-- versiones anteriores dicen "NexoERP" a secas (nivel 1). Un trigger por tabla de dinero, stock y auditoria rechaza
-- la escritura si el nivel es menor que version_minima_app.nivel. Otros programas (SSMS, trabajos del Agent, el
-- instalador) no se tocan: lo hecho desde fuera de la app ya queda marcado por 0092.
--
-- La auditoria esta entre las tablas porque iniciar sesion escribe en ella: la version anterior no llega a entrar.
-- No se pone trigger en correlativos ni en cola_correos: la app los actualiza con OUTPUT sin INTO, que SQL Server
-- rechaza en una tabla con triggers (dejaria de facturar).
--
-- Una version futura que cambie reglas de datos sube NIVEL_BASE (app/version.py) y agrega una migracion que
-- actualice el nivel. Emergencia (volver a admitir la version anterior), con un usuario administrador de SQL:
--   UPDATE dbo.version_minima_app SET nivel = 1;

IF OBJECT_ID(N'dbo.version_minima_app', N'U') IS NULL
BEGIN
CREATE TABLE dbo.version_minima_app (
	[id] TINYINT NOT NULL CONSTRAINT PK_version_minima_app PRIMARY KEY
		CONSTRAINT CK_version_minima_app_unica CHECK ([id] = 1),
	[nivel] INT NOT NULL,
	[actualizado_en] DATETIME NOT NULL CONSTRAINT DF_version_minima_app_fecha DEFAULT GETDATE()
);
INSERT INTO dbo.version_minima_app ([id], [nivel]) VALUES (1, 2);
END
GO

-- La aplicacion solo la lee: nadie puede bajar el nivel con su usuario.
DENY INSERT, UPDATE, DELETE ON dbo.version_minima_app TO [nexo_app_sin_borrado];
GO

CREATE FUNCTION dbo.fn_version_de_app_anterior() RETURNS BIT AS
BEGIN
	DECLARE @app NVARCHAR(128) = APP_NAME();
	IF NOT (@app = N'NexoERP' OR @app LIKE N'NexoERP/%')
		RETURN 0;
	DECLARE @nivel INT = CASE WHEN @app = N'NexoERP' THEN 1 ELSE ISNULL(TRY_CAST(SUBSTRING(@app, 9, 10) AS INT), 1) END;
	IF @nivel < (SELECT [nivel] FROM dbo.version_minima_app WHERE [id] = 1)
		RETURN 1;
	RETURN 0;
END
GO

DECLARE @tabla SYSNAME, @sql NVARCHAR(MAX);
DECLARE tablas CURSOR LOCAL FAST_FORWARD FOR
	SELECT t.[nombre] FROM (VALUES
		(N'aplicaciones_nota_credito_cliente'), (N'aplicaciones_nota_credito_proveedor'), (N'auditoria'),
		(N'banco_movimientos'), (N'caja_movimientos'), (N'cajas'), (N'comisiones_factura'), (N'compra_detalle'),
		(N'compra_oc'), (N'compra_oc_detalle'), (N'compra_oc_enmienda'), (N'compras'), (N'conciliaciones_partida'),
		(N'cuentas_bancarias'), (N'cuentas_por_cobrar'), (N'cuentas_por_cobrar_bcv'), (N'cuentas_por_cobrar_otros'),
		(N'cuentas_por_pagar'), (N'cuentas_por_pagar_otros'), (N'devoluciones_nota_credito'), (N'factura_detalle'),
		(N'factura_venta'), (N'inventario'), (N'nota_devolucion'), (N'nota_devolucion_detalle'), (N'nota_recepcion'),
		(N'nota_recepcion_detalle'), (N'notas_credito_clientes'), (N'notas_credito_proveedores'), (N'pagos_cobros'),
		(N'pagos_cobros_bcv'), (N'pagos_comisiones'), (N'pagos_proveedores')
	) t([nombre]);
OPEN tablas;
FETCH NEXT FROM tablas INTO @tabla;
WHILE @@FETCH_STATUS = 0
BEGIN
	SET @sql = N'CREATE TRIGGER dbo.' + QUOTENAME(N'trg_version_' + @tabla) + N' ON dbo.' + QUOTENAME(@tabla)
		+ N' AFTER INSERT, UPDATE, DELETE AS
BEGIN
	SET NOCOUNT ON;
	IF dbo.fn_version_de_app_anterior() = 1 AND (EXISTS (SELECT 1 FROM inserted) OR EXISTS (SELECT 1 FROM deleted))
		THROW 51090, N''NEXO_VERSION_ANTERIOR: esta computadora tiene una version anterior de Nexo ERP y el servidor ya se actualizo. Instale en ella la misma version que tiene el servidor.'', 1;
END';
	EXEC sys.sp_executesql @sql;
	FETCH NEXT FROM tablas INTO @tabla;
END
CLOSE tablas;
DEALLOCATE tablas;
GO
