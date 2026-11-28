-- Trazabilidad del saldo a favor aplicado a facturas.
--
-- Desde esta version el saldo a favor del cliente se aplica solo al facturar a
-- credito (VentaService.emitir_factura). Cada aplicacion ya quedaba como una fila
-- de aplicaciones_nota_credito_cliente (0100); se agrega:
--
--   automatica       1 si la hizo el sistema al facturar; 0 si alguien la aplico
--                    a mano (todas las anteriores a esta migracion).
--   fecha_reversion  cuando se anulo la factura y el monto VOLVIO a la misma nota.
--   revertida_por    quien anulo.
--
-- Una aplicacion revertida no se borra (la tabla tiene DENY DELETE, ver 0100):
-- queda como constancia y deja de contar en los saldos. Antes anular una factura
-- con una nota aplicada fallaba con un error de clave foranea o, si ademas tenia
-- un pago, el saldo aplicado se perdia.
--
-- El trigger de cambios de 0100 serializa la fila completa, asi que la reversion
-- queda tambien en auditoria_cambios_db.

ALTER TABLE dbo.aplicaciones_nota_credito_cliente ADD
	[automatica] BIT NOT NULL CONSTRAINT DF_aplicaciones_nc_cliente_automatica DEFAULT 0,
	[fecha_reversion] DATETIME NULL,
	[revertida_por] BIGINT NULL
		CONSTRAINT FK_aplicaciones_nc_cliente_revertida_por REFERENCES dbo.usuarios([id_usuario]);
GO
