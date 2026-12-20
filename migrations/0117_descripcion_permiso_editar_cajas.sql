-- La descripcion de 'cajas'/'editar' decia solo "Abrir y cerrar turnos de caja", pero
-- abrir/cerrar turno NO usa la matriz (esta restringido por rol literal en
-- CajaService._require_admin_o_cajero). Desde esta version el permiso cubre renombrar
-- la caja (CajaService.actualizar_nombre_caja). Se actualiza la descripcion para que
-- Roles de Usuario muestre el alcance real. No se otorga el permiso a ningun rol:
-- por defecto solo ADMIN (bypass de la matriz) renombra cajas, y un ADMIN puede
-- darselo a otro rol explicitamente.

UPDATE dbo.permisos
SET [descripcion] = N'Renombrar cajas (abrir/cerrar turnos sigue restringido a ADMIN/CAJERO)'
WHERE [recurso] = 'cajas' AND [accion] = 'editar';
GO
