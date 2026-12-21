-- Espejo de 0109 del lado de compras.
--
-- Anular una compra que tenia una nota de credito de proveedor aplicada fallaba
-- con un error de clave foranea o, si ademas tenia un pago, la anulacion pasaba y
-- lo aplicado de la nota se perdia: el proveedor dejaba de debernos ese dinero.
-- Ahora el monto VUELVE a la nota de la que salio y la aplicacion queda como
-- constancia (la tabla tiene DENY DELETE, ver 0101), sin contar en los saldos.
--
--   fecha_reversion  cuando se anulo la compra y el monto volvio a la nota.
--   revertida_por    quien anulo.

ALTER TABLE dbo.aplicaciones_nota_credito_proveedor ADD
	[fecha_reversion] DATETIME NULL,
	[revertida_por] BIGINT NULL
		CONSTRAINT FK_aplicaciones_nc_proveedor_revertida_por REFERENCES dbo.usuarios([id_usuario]);
GO
