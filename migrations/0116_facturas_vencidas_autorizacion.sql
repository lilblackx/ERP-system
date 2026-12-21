-- Venta a CREDITO a un cliente que ya tiene >=1 factura vencida (cuenta por cobrar
-- abierta: estado pendiente/parcial, saldo_pendiente>0, fecha_vencimiento pasada -- en
-- cuentas_por_cobrar y en cuentas_por_cobrar_bcv) exige autorizacion de un supervisor
-- con el permiso nuevo 'facturas_vencidas'/'crear' -- mismo patron que
-- 'descuentos'/'creditos'/'vueltos_bancarios' (migrations/0020-0029): no se crea un rol
-- nuevo, ADMIN bypassa la matriz y cualquier otro rol necesita que un ADMIN se lo
-- otorgue explicitamente via PermisoService.establecer_permisos_rol().
--
-- motivo_facturas_vencidas/autorizado_por_facturas_vencidas guardan quien autorio y
-- por que, igual que motivo_dias_credito/autorizado_por_dias_credito (0025). Solo se
-- pueblan cuando la venta a credito se hizo con el cliente moroso.

ALTER TABLE dbo.factura_venta ADD [motivo_facturas_vencidas] VARCHAR(255) NULL;
GO

ALTER TABLE dbo.factura_venta ADD [autorizado_por_facturas_vencidas] BIGINT NULL;
GO

ALTER TABLE dbo.factura_venta
ADD CONSTRAINT FK_factura_venta_autorizado_por_facturas_vencidas FOREIGN KEY([autorizado_por_facturas_vencidas]) REFERENCES dbo.usuarios([id_usuario])
ON UPDATE NO ACTION ON DELETE NO ACTION;
GO

INSERT INTO dbo.permisos ([recurso], [accion], [descripcion]) VALUES
('facturas_vencidas', 'crear', 'Autorizar una venta a credito a un cliente con facturas vencidas');
GO
