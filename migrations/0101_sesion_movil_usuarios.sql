-- App movil: "Cerrar sesion" debe invalidar el token en el servidor (antes duraba 12 h aunque el vendedor cerrara
-- sesion, o perdiera el telefono, y solo cambiar la clave lo anulaba).
-- Contador por usuario: cada token lo lleva en el dato "sv" y la API lo compara con este valor. Cerrar sesion lo
-- incrementa y todos los tokens emitidos antes dejan de servir. Se eligio un contador y no una lista de tokens
-- revocados para no tener una tabla que crece y hay que limpiar. Alcance: cerrar sesion en un telefono cierra la
-- del mismo usuario en los demas (cada vendedor usa un solo telefono).

ALTER TABLE dbo.usuarios ADD [sesion_movil] INT NOT NULL CONSTRAINT DF_usuarios_sesion_movil DEFAULT 0;
GO
