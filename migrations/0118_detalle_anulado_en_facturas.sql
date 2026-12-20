-- Snapshot JSON de las lineas de factura_detalle al anular una factura.
--
-- anular_factura() borra las lineas de factura_detalle porque el DELETE dispara
-- trg_factura_detalle_stock_del (repone el stock) y trg_factura_total_del. Sin las
-- lineas, el detalle de una factura anulada quedaba vacio. Con este snapshot,
-- VentaService.obtener_factura() reconstruye las lineas (solo informativas, con los
-- nombres de producto capturados al momento de anular) para que el detalle y el PDF
-- sigan mostrando que se vendio y luego se anulo.

IF COL_LENGTH('dbo.factura_venta', 'detalle_anulado') IS NULL
BEGIN
	ALTER TABLE dbo.factura_venta ADD [detalle_anulado] NVARCHAR(MAX) NULL;
END
GO
