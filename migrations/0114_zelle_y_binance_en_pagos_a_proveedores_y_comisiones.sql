-- Pagar a un proveedor o una comision por Zelle/Binance fallaba siempre.
--
-- La 0024 admitio 'zelle' y 'binance' solo en los cobros a clientes (pagos_cobros): el
-- CHECK de metodo de pagos_proveedores y pagos_comisiones se quedo con la lista original,
-- pero las pantallas de Cuentas por pagar y Comisiones ofrecen los mismos metodos que las
-- de cobro. La base rechazaba el pago y el usuario veia un error generico.

IF EXISTS (SELECT 1 FROM sys.check_constraints WHERE name = N'CK_pagos_proveedores_metodo' AND parent_object_id = OBJECT_ID(N'dbo.pagos_proveedores'))
BEGIN
	ALTER TABLE dbo.pagos_proveedores DROP CONSTRAINT CK_pagos_proveedores_metodo;
END
GO

ALTER TABLE dbo.pagos_proveedores
ADD CONSTRAINT CK_pagos_proveedores_metodo CHECK ([metodo_pago] IN ('efectivo','transferencia','cheque','tarjeta','punto_de_venta','zelle','binance'));
GO

IF EXISTS (SELECT 1 FROM sys.check_constraints WHERE name = N'CK_pagos_comisiones_metodo' AND parent_object_id = OBJECT_ID(N'dbo.pagos_comisiones'))
BEGIN
	ALTER TABLE dbo.pagos_comisiones DROP CONSTRAINT CK_pagos_comisiones_metodo;
END
GO

ALTER TABLE dbo.pagos_comisiones
ADD CONSTRAINT CK_pagos_comisiones_metodo CHECK ([metodo_pago] IN ('efectivo','transferencia','cheque','tarjeta','punto_de_venta','zelle','binance'));
GO
