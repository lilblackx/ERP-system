-- La app movil de vendedores lee sus clientes, sus facturas y la tasa del dia. El rol VENDEDOR solo traia del
-- schema inventario y sus reportes (mas 'pedidos' desde 0100), asi que en una instalacion limpia la API respondia
-- 403 y no se podia ni elegir el cliente de un pedido. Los tres permisos son de solo consulta; el alcance a "solo
-- lo suyo" (clientes asignados, facturas propias) lo siguen aplicando los servicios. NOT EXISTS: un administrador
-- pudo haberlos concedido a mano.
INSERT INTO dbo.rol_permisos ([id_rol], [id_permiso])
SELECT r.[id_rol], p.[id_permiso]
FROM dbo.roles r
JOIN dbo.permisos p ON p.[recurso] IN ('clientes', 'ventas', 'tasas') AND p.[accion] = 'ver'
WHERE r.[nombre] = 'VENDEDOR'
  AND NOT EXISTS (
      SELECT 1 FROM dbo.rol_permisos rp WHERE rp.[id_rol] = r.[id_rol] AND rp.[id_permiso] = p.[id_permiso]
  );
GO
