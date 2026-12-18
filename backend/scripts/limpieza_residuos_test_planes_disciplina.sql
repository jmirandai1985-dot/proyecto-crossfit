-- SOLO LECTURA (SELECT): revisar antes de limpiar la rama TEST de Neon.
-- No modifica datos. Lista:
--   1) tenants creados por los helpers de integración de planes/cobro que
--      quedaron sin borrar (nombre/subdomain con sufijo hexadecimal),
--   2) pagos con preference_id que empieza con 'pref-test',
--   3) filas que bloquean el DELETE del tenant por FKs sin CASCADE.
-- Revisar los ids/nombres y recién después ejecutar la limpieza en TEST.

-- 1) Tenants de prueba (patrón de los helpers de integración)
SELECT t.id,
       t.nombre,
       t.subdomain,
       t.created_at,
       (SELECT count(*) FROM usuarios u
         WHERE u.tenant_id = t.id) AS usuarios,
       (SELECT count(*) FROM planes p
         WHERE p.tenant_id = t.id) AS planes,
       (SELECT count(*) FROM suscripciones s
         WHERE s.tenant_id = t.id) AS suscripciones,
       (SELECT count(*) FROM pagos p
         WHERE p.tenant_id = t.id) AS pagos,
       (SELECT count(*) FROM pagos p
         WHERE p.tenant_id = t.id
           AND p.preference_id LIKE 'pref-test%') AS pagos_pref_test,
       (SELECT count(*) FROM solicitudes_planes sp
         WHERE sp.tenant_id = t.id) AS solicitudes_planes,
       (SELECT count(*) FROM notificaciones_enviadas ne
         WHERE ne.tenant_id = t.id) AS notificaciones_enviadas,
       (SELECT count(*) FROM configuracion_negocio c
         WHERE c.tenant_id = t.id) AS configuracion_negocio
FROM tenants t
WHERE t.subdomain ~ '^box-[a-z0-9_]+-[0-9a-f]{10,12}$'
   OR t.nombre ~ '^Box .+ [0-9a-f]{10,12}$'
ORDER BY t.created_at, t.id;

-- 2) Pagos con preference_id de prueba 'pref-test...'
SELECT p.id,
       p.tenant_id,
       t.nombre AS tenant_nombre,
       t.subdomain AS tenant_subdomain,
       p.usuario_id,
       u.nombre AS usuario_nombre,
       p.concepto,
       p.estado,
       p.monto_clp,
       p.preference_id,
       p.external_reference,
       p.created_at
FROM pagos p
LEFT JOIN tenants t ON t.id = p.tenant_id
LEFT JOIN usuarios u ON u.id = p.usuario_id
WHERE p.preference_id LIKE 'pref-test%'
ORDER BY p.created_at, p.id;

-- 3) Resumen de filas que bloquean el DELETE del tenant (FK sin CASCADE)
SELECT 'solicitudes_planes' AS tabla,
       count(*) AS filas
FROM solicitudes_planes sp
JOIN tenants t ON t.id = sp.tenant_id
WHERE t.subdomain ~ '^box-[a-z0-9_]+-[0-9a-f]{10,12}$'
   OR t.nombre ~ '^Box .+ [0-9a-f]{10,12}$'
UNION ALL
SELECT 'notificaciones_enviadas', count(*)
FROM notificaciones_enviadas ne
JOIN tenants t ON t.id = ne.tenant_id
WHERE t.subdomain ~ '^box-[a-z0-9_]+-[0-9a-f]{10,12}$'
   OR t.nombre ~ '^Box .+ [0-9a-f]{10,12}$'
UNION ALL
SELECT 'configuracion_negocio', count(*)
FROM configuracion_negocio c
JOIN tenants t ON t.id = c.tenant_id
WHERE t.subdomain ~ '^box-[a-z0-9_]+-[0-9a-f]{10,12}$'
   OR t.nombre ~ '^Box .+ [0-9a-f]{10,12}$'
UNION ALL
SELECT 'notificaciones', count(*)
FROM notificaciones n
JOIN usuarios u ON u.id = n.alumno_id
JOIN tenants t ON t.id = u.tenant_id
WHERE t.subdomain ~ '^box-[a-z0-9_]+-[0-9a-f]{10,12}$'
   OR t.nombre ~ '^Box .+ [0-9a-f]{10,12}$';
