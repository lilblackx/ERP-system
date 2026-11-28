-- Cajas, categorias y cuentas bancarias sin duplicados. Hasta ahora nada en la base lo impedia: la caja y la
-- categoria no se comprobaban, y la cuenta bancaria solo con una consulta previa en Python, que dos estaciones
-- simultaneas pasan a la vez.
--
-- La comparacion es la de la base (sin distinguir mayusculas; los espacios finales no cuentan). No renombra ni borra
-- nada: si ya hay duplicados, se detiene, dice cuales y no crea ningun indice. Idempotente.

-- Un indice filtrado impide escribir en la tabla desde modulos creados con QUOTED_IDENTIFIER OFF (p. ej. un trigger
-- cargado con sqlcmd sin -I). Mejor detener la actualizacion que dejar cajas y cuentas sin poder moverse.
IF EXISTS (SELECT 1 FROM sys.sql_modules WHERE uses_quoted_identifier = 0 OR uses_ansi_nulls = 0)
	THROW 51080, 'Hay triggers o procedimientos creados con QUOTED_IDENTIFIER o ANSI_NULLS OFF. Recreelos antes de aplicar la 0108.', 1;
GO

DECLARE @repetidos NVARCHAR(MAX) = N'';

SELECT @repetidos += N' caja ''' + [nombre_caja] + N''';'
FROM (SELECT [nombre_caja] FROM dbo.cajas WHERE [nombre_caja] IS NOT NULL GROUP BY [nombre_caja] HAVING COUNT(*) > 1) AS c;

SELECT @repetidos += N' categoria ''' + [nombre] + N''';'
FROM (SELECT [nombre] FROM dbo.categorias GROUP BY [nombre] HAVING COUNT(*) > 1) AS k;

SELECT @repetidos += N' cuenta bancaria ''' + [numero_cuenta] + N''';'
FROM (
	SELECT [numero_cuenta] FROM dbo.cuentas_bancarias WHERE [numero_cuenta] IS NOT NULL
	GROUP BY [numero_cuenta] HAVING COUNT(*) > 1
) AS b;

IF @repetidos <> N''
BEGIN
	DECLARE @mensaje NVARCHAR(2048) = LEFT(N'Hay registros duplicados, corrijalos antes de actualizar:' + @repetidos, 2048);
	THROW 51081, @mensaje, 1;
END
GO

IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = N'UQ_cajas_nombre_caja' AND object_id = OBJECT_ID(N'dbo.cajas'))
	CREATE UNIQUE INDEX UQ_cajas_nombre_caja ON dbo.cajas ([nombre_caja]) WHERE [nombre_caja] IS NOT NULL;
GO

IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = N'UQ_categorias_nombre' AND object_id = OBJECT_ID(N'dbo.categorias'))
	CREATE UNIQUE INDEX UQ_categorias_nombre ON dbo.categorias ([nombre]);
GO

IF NOT EXISTS (
	SELECT 1 FROM sys.indexes
	WHERE name = N'UQ_cuentas_bancarias_numero_cuenta' AND object_id = OBJECT_ID(N'dbo.cuentas_bancarias')
)
	CREATE UNIQUE INDEX UQ_cuentas_bancarias_numero_cuenta ON dbo.cuentas_bancarias ([numero_cuenta])
	WHERE [numero_cuenta] IS NOT NULL;
GO
