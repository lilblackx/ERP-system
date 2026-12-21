-- Nexo ERP: comprobar ANTES de instalar la actualizacion. SOLO LECTURA. Ejecutar en SSMS sobre la base de la
-- aplicacion. NO debe devolver filas: cada fila es algo que detendria la actualizacion a mitad (migracion 0108).
SET NOCOUNT ON;

SELECT N'modulo' AS [problema], CAST(OBJECT_NAME(object_id) AS NVARCHAR(200)) AS [nombre]
FROM sys.sql_modules
WHERE uses_quoted_identifier = 0 OR uses_ansi_nulls = 0
UNION ALL
SELECT N'caja repetida', nombre_caja FROM dbo.cajas
WHERE nombre_caja IS NOT NULL GROUP BY nombre_caja HAVING COUNT(*) > 1
UNION ALL
SELECT N'categoria repetida', nombre FROM dbo.categorias
GROUP BY nombre HAVING COUNT(*) > 1
UNION ALL
SELECT N'cuenta bancaria repetida', numero_cuenta FROM dbo.cuentas_bancarias
WHERE numero_cuenta IS NOT NULL GROUP BY numero_cuenta HAVING COUNT(*) > 1;
