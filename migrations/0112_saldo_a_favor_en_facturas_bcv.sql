-- El saldo a favor tambien se aplica a las facturas a credito BCV.
--
-- La deuda de una factura BCV (con porcentaje o con articulos BCV) vive en cuentas_por_cobrar_bcv; su cuenta normal
-- queda en cero. Cada aplicacion sigue colgando de la cuenta normal de la factura (asi todo lo que busca por factura
-- la encuentra) y ademas dice de que cuenta BCV bajo el saldo:
--
--   id_cuenta_por_cobrar_bcv  NULL = bajo la cuenta normal; con valor = bajo esa cuenta BCV.
--
-- Sin distinguirlo, la relacion y la antiguedad de saldos contarian el abono en la cuenta equivocada.
--
-- Cambia reglas de datos (una computadora con la 1.2.0 armaria mal la relacion), asi que sube el nivel exigido.

ALTER TABLE dbo.aplicaciones_nota_credito_cliente ADD
	[id_cuenta_por_cobrar_bcv] BIGINT NULL
		CONSTRAINT FK_aplicaciones_nc_cliente_bcv REFERENCES dbo.cuentas_por_cobrar_bcv([id_cuenta_por_cobrar]);
GO

UPDATE dbo.version_minima_app SET [nivel] = 3, [actualizado_en] = GETDATE() WHERE [id] = 1;
GO
