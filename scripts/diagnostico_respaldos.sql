-- Nexo ERP: estado de los respaldos. SOLO LECTURA. Ejecutar en SSMS en el servidor, con un usuario sysadmin.
-- Resultados en cuadricula, en este orden: 1 base, 2 completos, 3 resumen de la cadena, 4 cortes de la cadena,
-- 5 archivos que faltan en disco, 6 trabajos, 7 correo (cola, envios y errores).
SET NOCOUNT ON;
DECLARE @base SYSNAME = N'distribuidora_dj';

SELECT N'1 base' AS [seccion], name, recovery_model_desc FROM sys.databases WHERE name = @base;

SELECT N'2 completos (45 dias)' AS [seccion], s.backup_start_date, s.user_name, s.is_copy_only,
	s.has_backup_checksums, CAST(s.compressed_backup_size / 1048576.0 AS DECIMAL(10, 2)) AS [mb],
	m.physical_device_name
FROM msdb.dbo.backupset s
JOIN msdb.dbo.backupmediafamily m ON m.media_set_id = s.media_set_id
WHERE s.database_name = @base AND s.type = 'D' AND s.backup_start_date >= DATEADD(DAY, -45, GETDATE())
ORDER BY s.backup_start_date DESC;

-- Cadena de logs de los ultimos 10 dias: cada log debe empezar donde termino el anterior.
SELECT s.backup_set_id, s.backup_start_date, s.first_lsn, s.last_lsn, m.physical_device_name,
	LAG(s.last_lsn) OVER (ORDER BY s.first_lsn, s.backup_set_id) AS [fin_anterior]
INTO #logs
FROM msdb.dbo.backupset s
JOIN msdb.dbo.backupmediafamily m ON m.media_set_id = s.media_set_id
WHERE s.database_name = @base AND s.type = 'L' AND s.backup_start_date >= DATEADD(DAY, -10, GETDATE());

SELECT N'3 cadena de logs (10 dias)' AS [seccion], COUNT(*) AS [logs], MIN(backup_start_date) AS [desde],
	MAX(backup_start_date) AS [hasta],
	SUM(CASE WHEN fin_anterior IS NOT NULL AND first_lsn <> fin_anterior THEN 1 ELSE 0 END) AS [cortes]
FROM #logs;

SELECT N'4 cortes de la cadena' AS [seccion], backup_start_date, physical_device_name, fin_anterior, first_lsn
FROM #logs WHERE fin_anterior IS NOT NULL AND first_lsn <> fin_anterior ORDER BY first_lsn;

-- Que los archivos que SQL Server dice haber escrito sigan en el disco (10 dias de completos y logs).
CREATE TABLE #faltan (backup_start_date DATETIME, tipo CHAR(1), ruta NVARCHAR(260));
CREATE TABLE #existe (archivo INT, es_carpeta INT, carpeta_padre INT);
DECLARE @fecha DATETIME, @tipo CHAR(1), @ruta NVARCHAR(260);
DECLARE archivos CURSOR LOCAL FAST_FORWARD FOR
	SELECT s.backup_start_date, s.type, m.physical_device_name
	FROM msdb.dbo.backupset s
	JOIN msdb.dbo.backupmediafamily m ON m.media_set_id = s.media_set_id
	WHERE s.database_name = @base AND s.type IN ('D', 'L') AND s.backup_start_date >= DATEADD(DAY, -10, GETDATE());
OPEN archivos;
FETCH NEXT FROM archivos INTO @fecha, @tipo, @ruta;
WHILE @@FETCH_STATUS = 0
BEGIN
	DELETE FROM #existe;
	INSERT INTO #existe EXEC master.dbo.xp_fileexist @ruta;
	IF NOT EXISTS (SELECT 1 FROM #existe WHERE archivo = 1)
		INSERT INTO #faltan VALUES (@fecha, @tipo, @ruta);
	FETCH NEXT FROM archivos INTO @fecha, @tipo, @ruta;
END
CLOSE archivos;
DEALLOCATE archivos;
SELECT N'5 archivos que ya no estan' AS [seccion], * FROM #faltan ORDER BY backup_start_date;

SELECT N'6 trabajos' AS [seccion], j.name, j.enabled, t.step_id, t.step_name, h.freq_type, h.freq_interval,
	h.freq_subday_type, h.freq_subday_interval, h.active_start_time, t.command
FROM msdb.dbo.sysjobs j
JOIN msdb.dbo.sysjobsteps t ON t.job_id = j.job_id
LEFT JOIN msdb.dbo.sysjobschedules js ON js.job_id = j.job_id
LEFT JOIN msdb.dbo.sysschedules h ON h.schedule_id = js.schedule_id
WHERE j.name LIKE N'Nexo ERP -%'
ORDER BY j.name, t.step_id;

SELECT N'7a Service Broker de msdb (lo necesita Database Mail)' AS [seccion], is_broker_enabled
FROM sys.databases WHERE name = N'msdb';
SELECT TOP 10 N'7b ultimos correos' AS [seccion], send_request_date, sent_status, sent_date, subject
FROM msdb.dbo.sysmail_allitems ORDER BY send_request_date DESC;
SELECT TOP 10 N'7c registro de Database Mail' AS [seccion], log_date, event_type, description
FROM msdb.dbo.sysmail_event_log ORDER BY log_date DESC;

DROP TABLE #logs;
DROP TABLE #faltan;
DROP TABLE #existe;
