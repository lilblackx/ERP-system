-- El saldo a favor BCV y el normal son dos bolsas distintas.
--
-- Hasta ahora era una sola por cliente: el excedente de un abono normal podia pagar una factura BCV y al reves.
-- Cada nota de credito dice ahora a que cartera pertenece (es_bcv) y solo paga facturas de esa cartera.
--
-- Las notas que ya existen se clasifican por de donde salio el dinero; las que no dejan rastro quedan como
-- normales. Lo ya gastado no se mueve. scripts/diagnostico_saldo_a_favor_bcv.sql muestra, sin modificar nada,
-- como quedara cada saldo disponible.
--
-- Cambia reglas de datos (una computadora sin actualizar volveria a mezclar las dos bolsas), asi que sube el
-- nivel exigido.

IF COL_LENGTH('dbo.notas_credito_clientes', 'es_bcv') IS NULL
BEGIN
	ALTER TABLE dbo.notas_credito_clientes ADD
		[es_bcv] BIT NOT NULL CONSTRAINT DF_notas_credito_clientes_es_bcv DEFAULT 0;
END
GO

-- La copia cuentas_por_cobrar.saldo_favor es de la cartera normal. Se redefine ANTES de clasificar para que la
-- propia clasificacion la recalcule en los clientes afectados.
ALTER TRIGGER dbo.trg_actualizar_saldo_favor_cxc ON dbo.notas_credito_clientes
AFTER INSERT, UPDATE, DELETE AS
BEGIN
	SET NOCOUNT ON;

	UPDATE cxc
	SET cxc.saldo_favor = ISNULL((
		SELECT SUM(nc.saldo_disponible)
		FROM dbo.notas_credito_clientes nc
		WHERE nc.id_cliente = fv.id_cliente_factura
		AND nc.estado = 'disponible'
		AND nc.es_bcv = 0
	), 0.00)
	FROM dbo.cuentas_por_cobrar cxc
	JOIN dbo.factura_venta fv ON cxc.id_factura = fv.id_factura
	WHERE fv.id_cliente_factura IN (SELECT id_cliente FROM inserted UNION SELECT id_cliente FROM deleted);
END
GO

-- Es BCV si: (1) salio de una factura BCV; (2) la auditoria del abono que la creo es del abono BCV; o (3) sin
-- auditoria de un abono normal, hay pagos BCV del cliente con la misma fecha y hora del abono.
UPDATE n SET es_bcv = 1
FROM dbo.notas_credito_clientes n
WHERE EXISTS (SELECT 1 FROM dbo.cuentas_por_cobrar_bcv b WHERE b.id_factura = n.id_factura_origen)
	OR EXISTS (
		SELECT 1 FROM dbo.auditoria a
		WHERE a.accion = 'ABONO_GENERAL_CLIENTE_BCV'
			AND TRY_CAST(JSON_VALUE(CASE WHEN ISJSON(a.detalle) = 1 THEN a.detalle END, '$.nota_credito_id') AS BIGINT)
				= n.id_nota_credito
	)
	OR (
		NOT EXISTS (
			SELECT 1 FROM dbo.auditoria a
			WHERE a.accion = 'ABONO_GENERAL_CLIENTE'
				AND TRY_CAST(JSON_VALUE(CASE WHEN ISJSON(a.detalle) = 1 THEN a.detalle END, '$.nota_credito_id') AS BIGINT)
					= n.id_nota_credito
		)
		AND EXISTS (
			SELECT 1 FROM dbo.pagos_cobros_bcv p
			JOIN dbo.cuentas_por_cobrar_bcv c ON c.id_cuenta_por_cobrar = p.id_cuenta_por_cobrar
			JOIN dbo.factura_venta f ON f.id_factura = c.id_factura
			WHERE p.fecha_pago = n.fecha_pago_origen AND f.id_cliente_factura = n.id_cliente
		)
	);
GO

UPDATE dbo.version_minima_app SET [nivel] = 4, [actualizado_en] = GETDATE() WHERE [id] = 1;
GO
