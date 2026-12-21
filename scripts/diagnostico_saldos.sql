-- Nexo ERP: a cada anulacion y a cada nota de credito, ¿le cuadra el dinero? SOLO LECTURA.
-- Sirve antes y despues de actualizar. Ejecutar en SSMS sobre la base de la aplicacion.
-- Las secciones 1 a 5 deben salir SIN FILAS. Cada fila es un caso para revisar a mano (puede ser historia anterior a
-- que existiera la tabla correspondiente, no necesariamente dinero perdido). La 6 es informativa.
SET NOCOUNT ON;

-- 1: facturas anuladas cuyo dinero recibido (pagos, pagos BCV y transferencias conciliadas) no coincide con las notas
--    de credito que genero la anulacion.
WITH recibido AS (
	SELECT c.id_factura, p.monto FROM dbo.pagos_cobros p
		JOIN dbo.cuentas_por_cobrar c ON c.id_cuenta_por_cobrar = p.id_cuenta_por_cobrar
	UNION ALL
	SELECT c.id_factura, p.monto FROM dbo.pagos_cobros_bcv p
		JOIN dbo.cuentas_por_cobrar_bcv c ON c.id_cuenta_por_cobrar = p.id_cuenta_por_cobrar
	UNION ALL
	SELECT c.id_factura, p.monto FROM dbo.conciliaciones_partida p
		JOIN dbo.cuentas_por_cobrar c ON c.id_cuenta_por_cobrar = p.id_cuenta_por_cobrar
)
SELECT N'1 factura anulada que no cuadra' AS [seccion], f.numero_factura, f.id_cliente_factura,
	ISNULL(r.monto, 0) AS [recibido], ISNULL(n.monto, 0) AS [en_notas],
	ISNULL(r.monto, 0) - ISNULL(n.monto, 0) AS [diferencia]
FROM dbo.factura_venta f
LEFT JOIN (SELECT id_factura, SUM(monto) AS monto FROM recibido GROUP BY id_factura) r ON r.id_factura = f.id_factura
LEFT JOIN (SELECT id_factura_origen, SUM(monto) AS monto FROM dbo.notas_credito_clientes
	GROUP BY id_factura_origen) n ON n.id_factura_origen = f.id_factura
WHERE f.estado_factura = 'ANULADA' AND ISNULL(r.monto, 0) <> ISNULL(n.monto, 0);

-- 2: saldo a favor aplicado a una factura anulada y que no se devolvio a la nota. La columna fecha_reversion llega con
--    la migracion 0109: antes de actualizar, toda fila es un saldo aplicado que la anulacion no repuso.
DECLARE @sin_reponer NVARCHAR(MAX) = N'
SELECT N''2 saldo aplicado a factura anulada, sin reponer'' AS [seccion], f.numero_factura, nc.numero_nota_credito,
	a.monto, a.fecha_aplicacion
FROM dbo.aplicaciones_nota_credito_cliente a
JOIN dbo.cuentas_por_cobrar c ON c.id_cuenta_por_cobrar = a.id_cuenta_por_cobrar
JOIN dbo.factura_venta f ON f.id_factura = c.id_factura
JOIN dbo.notas_credito_clientes nc ON nc.id_nota_credito = a.id_nota_credito
WHERE f.estado_factura = ''ANULADA''';
IF COL_LENGTH('dbo.aplicaciones_nota_credito_cliente', 'fecha_reversion') IS NOT NULL
	SET @sin_reponer += N' AND a.fecha_reversion IS NULL';
EXEC sp_executesql @sin_reponer;

-- 3: notas de cliente en las que monto <> sin usar + aplicado + devuelto en dinero.
DECLARE @vigentes_cliente NVARCHAR(100) = N'', @vigentes_proveedor NVARCHAR(100) = N'';
IF COL_LENGTH('dbo.aplicaciones_nota_credito_cliente', 'fecha_reversion') IS NOT NULL
	SET @vigentes_cliente = N' WHERE fecha_reversion IS NULL';
IF COL_LENGTH('dbo.aplicaciones_nota_credito_proveedor', 'fecha_reversion') IS NOT NULL
	SET @vigentes_proveedor = N' WHERE fecha_reversion IS NULL';

-- Lo devuelto en dinero tiene tabla desde la migracion 0106: antes, una nota devuelta aparece como "sin explicar".
DECLARE @devuelto NVARCHAR(200) = N'(SELECT CAST(NULL AS BIGINT) AS id_nota_credito, CAST(0 AS DECIMAL(18,2)) AS monto)';
IF OBJECT_ID(N'dbo.devoluciones_nota_credito', N'U') IS NOT NULL
	SET @devuelto = N'(SELECT id_nota_credito, SUM(monto) AS monto FROM dbo.devoluciones_nota_credito GROUP BY id_nota_credito)';

DECLARE @notas NVARCHAR(MAX) = N'
SELECT N''3 nota de cliente que no cuadra'' AS [seccion], n.numero_nota_credito, n.id_cliente, n.estado, n.monto,
	n.saldo_disponible AS [sin_usar], ISNULL(a.monto, 0) AS [aplicado], ISNULL(d.monto, 0) AS [devuelto],
	n.monto - n.saldo_disponible - ISNULL(a.monto, 0) - ISNULL(d.monto, 0) AS [sin_explicar]
FROM dbo.notas_credito_clientes n
LEFT JOIN (SELECT id_nota_credito, SUM(monto) AS monto FROM dbo.aplicaciones_nota_credito_cliente'
	+ @vigentes_cliente + N' GROUP BY id_nota_credito) a ON a.id_nota_credito = n.id_nota_credito
LEFT JOIN ' + @devuelto + N' d ON d.id_nota_credito = n.id_nota_credito
WHERE n.monto <> n.saldo_disponible + ISNULL(a.monto, 0) + ISNULL(d.monto, 0)';
EXEC sp_executesql @notas;

-- 4: compras anuladas A CREDITO cuyo pago al proveedor no coincide con la nota que genero la anulacion.
SELECT N'4 compra anulada que no cuadra' AS [seccion], co.numero_compra, co.id_proveedor,
	ISNULL(p.monto, 0) AS [pagado], ISNULL(n.monto, 0) AS [en_notas],
	ISNULL(p.monto, 0) - ISNULL(n.monto, 0) AS [diferencia]
FROM dbo.compras co
LEFT JOIN (SELECT c.id_compra, SUM(pp.monto) AS monto FROM dbo.pagos_proveedores pp
	JOIN dbo.cuentas_por_pagar c ON c.id_cuenta = pp.id_cuenta_por_pagar GROUP BY c.id_compra) p
	ON p.id_compra = co.id_compra
LEFT JOIN (SELECT id_compra_origen, SUM(monto) AS monto FROM dbo.notas_credito_proveedores
	GROUP BY id_compra_origen) n ON n.id_compra_origen = co.id_compra
WHERE co.estado_compra = 'ANULADA' AND co.condicion_pago = 'credito' AND ISNULL(p.monto, 0) <> ISNULL(n.monto, 0);

-- 5: saldo de proveedor aplicado a una compra anulada y que no se devolvio a la nota (columna de la migracion 0110).
DECLARE @sin_reponer_proveedor NVARCHAR(MAX) = N'
SELECT N''5 saldo de proveedor aplicado a compra anulada, sin reponer'' AS [seccion], co.numero_compra,
	a.id_nota_credito, a.monto, a.fecha_aplicacion
FROM dbo.aplicaciones_nota_credito_proveedor a
JOIN dbo.cuentas_por_pagar c ON c.id_cuenta = a.id_cuenta_por_pagar
JOIN dbo.compras co ON co.id_compra = c.id_compra
WHERE co.estado_compra = ''ANULADA''';
IF COL_LENGTH('dbo.aplicaciones_nota_credito_proveedor', 'fecha_reversion') IS NOT NULL
	SET @sin_reponer_proveedor += N' AND a.fecha_reversion IS NULL';
EXEC sp_executesql @sin_reponer_proveedor;

-- 6 (informativa): clientes con saldo a favor y facturas a credito abiertas a la vez. El saldo a favor se aplica solo
--   a las facturas NUEVAS: estos casos se resuelven con "Aplicar Nota de Credito" en el historial del cliente.
WITH favor AS (
	SELECT id_cliente, SUM(saldo_disponible) AS favor FROM dbo.notas_credito_clientes
	WHERE estado = 'disponible' AND saldo_disponible > 0 GROUP BY id_cliente
), abiertas AS (
	SELECT id_factura, saldo_pendiente FROM dbo.cuentas_por_cobrar
	WHERE estado IN ('pendiente', 'parcial') AND saldo_pendiente > 0
	UNION ALL
	SELECT id_factura, saldo_pendiente FROM dbo.cuentas_por_cobrar_bcv
	WHERE estado IN ('pendiente', 'parcial', 'vencida') AND saldo_pendiente > 0
), deuda AS (
	SELECT f.id_cliente_factura AS id_cliente, SUM(c.saldo_pendiente) AS deuda, COUNT(*) AS facturas
	FROM abiertas c
	JOIN dbo.factura_venta f ON f.id_factura = c.id_factura
	WHERE f.condicion_pago = 'credito'
	GROUP BY f.id_cliente_factura
)
SELECT N'6 con saldo a favor y facturas abiertas' AS [seccion], cl.codigo_cliente, cl.nombre_razon_social,
	favor.favor AS [saldo_a_favor], deuda.deuda, deuda.facturas AS [facturas_abiertas]
FROM favor
JOIN deuda ON deuda.id_cliente = favor.id_cliente
JOIN dbo.clientes cl ON cl.id_cliente = favor.id_cliente
ORDER BY favor.favor DESC;
