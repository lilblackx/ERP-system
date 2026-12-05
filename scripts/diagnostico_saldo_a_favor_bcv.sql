-- SOLO LECTURA: no modifica nada. Se puede correr en produccion antes de actualizar.
-- Requiere la base en la version 1.2.0 o posterior (columna fecha_pago_origen, migrations/0105).
--
-- Lista cada saldo a favor de cliente que hoy tiene dinero disponible y dice como quedaria
-- clasificado (BCV o NORMAL) al separar las dos carteras, y con que evidencia. Las filas
-- "SIN EVIDENCIA" hay que revisarlas a mano.
--
-- Evidencia, de la mas fuerte a la mas debil:
--   1. La nota salio de anular (o devolver) una factura BCV.
--   2. La auditoria del abono general que la creo (guarda el id de la nota).
--   3. Hay pagos del cliente con la misma fecha y hora que el abono que dejo el excedente.
--   4. La nota salio de una factura que no es BCV.

WITH abonos AS (
	SELECT
		a.[accion],
		TRY_CAST(JSON_VALUE(CASE WHEN ISJSON(a.[detalle]) = 1 THEN a.[detalle] END, '$.nota_credito_id') AS BIGINT)
			AS [id_nota_credito]
	FROM dbo.auditoria a
	WHERE a.[accion] IN ('ABONO_GENERAL_CLIENTE', 'ABONO_GENERAL_CLIENTE_BCV')
),
evidencia AS (
	SELECT
		n.[id_nota_credito],
		CASE
			WHEN EXISTS (SELECT 1 FROM dbo.cuentas_por_cobrar_bcv b WHERE b.[id_factura] = n.[id_factura_origen])
				THEN 1
			WHEN EXISTS (SELECT 1 FROM abonos a WHERE a.[id_nota_credito] = n.[id_nota_credito]
				AND a.[accion] = 'ABONO_GENERAL_CLIENTE_BCV')
				THEN 2
			WHEN EXISTS (SELECT 1 FROM abonos a WHERE a.[id_nota_credito] = n.[id_nota_credito]
				AND a.[accion] = 'ABONO_GENERAL_CLIENTE')
				THEN 3
			WHEN EXISTS (
				SELECT 1 FROM dbo.pagos_cobros_bcv p
				JOIN dbo.cuentas_por_cobrar_bcv c ON c.[id_cuenta_por_cobrar] = p.[id_cuenta_por_cobrar]
				JOIN dbo.factura_venta f ON f.[id_factura] = c.[id_factura]
				WHERE p.[fecha_pago] = n.[fecha_pago_origen] AND f.[id_cliente_factura] = n.[id_cliente])
				THEN 4
			WHEN EXISTS (
				SELECT 1 FROM dbo.pagos_cobros p
				JOIN dbo.cuentas_por_cobrar c ON c.[id_cuenta_por_cobrar] = p.[id_cuenta_por_cobrar]
				JOIN dbo.factura_venta f ON f.[id_factura] = c.[id_factura]
				WHERE p.[fecha_pago] = n.[fecha_pago_origen] AND f.[id_cliente_factura] = n.[id_cliente])
				THEN 5
			WHEN n.[id_factura_origen] IS NOT NULL
				THEN 6
			ELSE 7
		END AS [regla]
	FROM dbo.notas_credito_clientes n
	WHERE n.[estado] = 'disponible' AND n.[saldo_disponible] > 0
)
SELECT
	cl.[nombre_razon_social] AS [cliente],
	n.[numero_nota_credito] AS [nota],
	n.[fecha_creacion] AS [fecha],
	n.[monto] AS [monto_original],
	n.[saldo_disponible] AS [saldo_hoy],
	CASE WHEN e.[regla] IN (1, 2, 4) THEN 'BCV' ELSE 'NORMAL' END AS [quedaria_como],
	CASE e.[regla]
		WHEN 1 THEN 'Factura de origen BCV'
		WHEN 2 THEN 'Abono general BCV (auditoria)'
		WHEN 3 THEN 'Abono general normal (auditoria)'
		WHEN 4 THEN 'Pagos BCV del mismo abono'
		WHEN 5 THEN 'Pagos normales del mismo abono'
		WHEN 6 THEN 'Factura de origen normal'
		ELSE 'SIN EVIDENCIA: revisar a mano'
	END AS [evidencia],
	fo.[numero_factura] AS [factura_origen],
	n.[motivo]
FROM evidencia e
JOIN dbo.notas_credito_clientes n ON n.[id_nota_credito] = e.[id_nota_credito]
JOIN dbo.clientes cl ON cl.[id_cliente] = n.[id_cliente]
LEFT JOIN dbo.factura_venta fo ON fo.[id_factura] = n.[id_factura_origen]
ORDER BY CASE WHEN e.[regla] = 7 THEN 0 ELSE 1 END, cl.[nombre_razon_social], n.[fecha_creacion];
