// Test aislado de la JERARQUÍA VISUAL del Dashboard del admin (escritorio y celular).
//   Ejecutar:  node scripts/test-dashboard-orden.mjs
//
// No prueba datos ni endpoints: fija el ORDEN NUEVO de los bloques (el mismo en las
// dos pantallas), que no queden bloques repetidos y que cada tarjeta se pueda tocar.
// El repo no usa jsdom para estos tests; se valida el contrato sobre el componente
// real, como test-membresias-modal.
import { readFileSync } from 'node:fs';

let fallos = 0;
const ok = (valor, msg) => {
    if (valor) {
        console.log('  PASS  ' + msg);
    } else {
        fallos++;
        console.log('  FAIL  ' + msg);
    }
};

const leer = (rel) => readFileSync(new URL(rel, import.meta.url), 'utf8');
const dashboard = leer('../src/pages/admin/Dashboard.jsx');
const movil = leer('../src/pages/admin/InicioMobileAdmin.jsx');
const queries = leer('../src/hooks/queries.js');

const pos = (texto) => dashboard.indexOf(texto);
const posMovil = (texto) => movil.indexOf(texto);
const entre = (desde, hasta) => {
    const a = pos(desde);
    const b = pos(hasta);
    return a >= 0 && b > a ? dashboard.slice(a, b) : '';
};
const entreMovil = (desde, hasta) => {
    const a = posMovil(desde);
    const b = posMovil(hasta);
    return a >= 0 && b > a ? movil.slice(a, b) : '';
};

// ── 1. El orden nuevo, igual en celular y escritorio ─────────────────────────
console.log('1. Orden de los bloques (escritorio)');
const atencion = pos('aria-labelledby="dashboard-requiere-atencion"');
const hoy = pos('aria-labelledby="dashboard-hoy"');
const plata = pos('aria-labelledby="dashboard-negocio-mes"');
const alumnos = pos('aria-labelledby="dashboard-alumnos"');
const operacion = pos('aria-labelledby="dashboard-operacion"');
const prueba = pos('aria-labelledby="dashboard-conversion"');
const solicitudes = pos('id="solicitudes-pendientes"');

ok(atencion >= 0, 'existe el bloque "Requiere atención"');
ok(hoy > atencion, 'Hoy va después de Requiere atención');
ok(plata > hoy, 'Plata del mes va después de Hoy');
ok(alumnos > plata, 'Alumnos va después de Plata del mes');
ok(operacion > alumnos, 'Operación del mes va después de Alumnos');
ok(prueba > operacion, 'Alumnos de prueba de hoy va al final de los bloques');
ok(solicitudes > prueba, 'la cola de solicitudes (detalle operativo) queda abajo');

console.log('2. Orden de los bloques (celular)');
const atencionM = posMovil('data-testid="admin-atencion"');
const hoyM = posMovil('aria-label="Resumen de hoy"');
const plataM = posMovil('data-testid="admin-negocio"');
const alumnosM = posMovil('data-testid="admin-alumnos-mock"');
const operacionM = posMovil('data-testid="admin-ocupacion-mock"');
const pruebaM = posMovil('data-testid="admin-prueba-movil"');
ok(atencionM >= 0, 'celular: existe el bloque "Requiere atención"');
ok(hoyM > atencionM, 'celular: Hoy va después de Requiere atención');
ok(plataM > hoyM, 'celular: Plata del mes va después de Hoy');
ok(alumnosM > plataM, 'celular: Alumnos va después de Plata del mes');
ok(operacionM > alumnosM, 'celular: Operación del mes va después de Alumnos');
ok(pruebaM > operacionM, 'celular: Alumnos de prueba va al final de los bloques');
ok(posMovil('data-testid="admin-revision"') > pruebaM,
    'celular: la cola "En revisión" queda al final');

// ── 3. "Requiere atención": sólo filas con algo que hacer ────────────────────
console.log('3. Requiere atención');
const bloqueAtencion = entre(
    '{hayAtencion && (', 'aria-labelledby="dashboard-hoy"');
ok(bloqueAtencion.includes('aria-labelledby="dashboard-requiere-atencion"'),
    'el bloque entero se oculta si no hay nada pendiente ({hayAtencion && ...})');
// La fila del aviso, recortada de su testid a su `</FilaAtencion>`: así se exige su
// testid, su etiqueta y que ABRA el panel (ya no navega a /admin/asistencia).
const desdeAvisoSinCoach = dashboard.indexOf('testid="aviso-clases-sin-coach"');
const finAvisoSinCoach = dashboard.indexOf('</FilaAtencion>', desdeAvisoSinCoach);
const filaSinCoach = desdeAvisoSinCoach >= 0 && finAvisoSinCoach > desdeAvisoSinCoach
    ? dashboard.slice(desdeAvisoSinCoach, finAvisoSinCoach) : '';
ok(bloqueAtencion.includes('testid="aviso-clases-sin-coach"')
    && filaSinCoach.includes('etiqueta={`${clasesDiaSinCoach}')
    && filaSinCoach.includes('de hoy sin coach'),
    'fila "N clases de hoy sin coach": testid, etiqueta y texto de siempre');
ok(filaSinCoach.includes('onClick={() => setPanelSinCoach(true)}')
    && !filaSinCoach.includes('/admin/asistencia'),
    'fila "N clases de hoy sin coach": abre el panel de clases sin coach (ya no navega a Asistencia)');
ok(bloqueAtencion.includes('testid="aviso-vencimientos"')
    && bloqueAtencion.includes("navigate('/admin/fidelizacion?filtro=plan_urgente')"),
    'fila "planes vencen en los próximos 7 días" con su destino');
ok(bloqueAtencion.includes('Próximos 7 días'),
    'el texto "Próximos 7 días" sigue existiendo en Dashboard.jsx (lo exige la auditoría)');
ok(!dashboard.includes('aviso-alumnos-en-riesgo')
    && !dashboard.includes('riesgo_activos'),
    'la fila "alumnos en riesgo" ya no está en el dashboard (el riesgo se revisa en Fidelización)');
ok(bloqueAtencion.includes('testid="aviso-solicitudes-pendientes"')
    && bloqueAtencion.includes("navigate('/admin/pendientes')"),
    'fila de solicitudes pendientes con destino /admin/pendientes');
ok(bloqueAtencion.includes('testid="aviso-diferidos-vencidos"')
    && bloqueAtencion.includes('diferidos.textoVenceHoy')
    && bloqueAtencion.includes('diferidos.textoPagosVencidos'),
    'fila de pagos diferidos: vencen hoy (aviso) y vencidos (rojo)');
ok(bloqueAtencion.includes('desglosePendientes'),
    'el desglose de pendientes sale del mismo resumen que las pestañas');
ok(bloqueAtencion.includes('testid="aviso-fidelizacion"')
    && bloqueAtencion.includes('onReintentar={cargarFidelizacion}'),
    'el aviso de error de vencimientos conserva su AvisoCarga y su Reintentar');
const bloqueAtencionM = entreMovil('{hayAtencion && (', 'aria-label="Resumen de hoy"');
ok(bloqueAtencionM.includes('data-testid="admin-atencion"'),
    'celular: el bloque entero se oculta si no hay nada pendiente');
for (const testid of ['aviso-clases-sin-coach-movil', 'aviso-vencimientos-movil',
    'aviso-solicitudes-pendientes-movil', 'aviso-diferidos-vencidos-movil']) {
    ok(bloqueAtencionM.includes(`data-testid="${testid}"`), `celular: fila ${testid}`);
}
ok(!movil.includes('aviso-alumnos-en-riesgo') && !movil.includes('riesgo_activos'),
    'celular: sin la fila "alumnos en riesgo" (el riesgo se revisa en Fidelización)');
ok(bloqueAtencionM.includes('{totalRevision}')
    && movil.includes('const totalRevision = vouchers.length + pedidosPendientes.length'),
    'celular: la fila de pendientes cuenta lo MISMO que "En revisión"');

// ── 4. Los bloques repetidos se fueron ──────────────────────────────────────
console.log('4. Sin bloques repetidos');
ok(!dashboard.includes('aria-labelledby="dashboard-negocio"'),
    'ya no existe el bloque "Finanzas y negocio"');
ok(!dashboard.includes('aria-labelledby="dashboard-retencion"'),
    'ya no existe el bloque "Retención y fidelización"');
ok(!dashboard.includes('aria-labelledby="dashboard-operativa"'),
    'ya no existe la tarjeta "Operativa de hoy" (vive en Requiere atención)');
ok(!dashboard.includes('aria-labelledby="dashboard-ocupacion"'),
    'las dos cifras de ocupación/asistencia son UNA sola tarjeta');
ok(!dashboard.includes('Alumnos, membresías e ingresos del mes'),
    'sin el título ni el subtítulo de "Finanzas y negocio"');
ok(!dashboard.includes('Membresías Mensuales'), 'sin la tarjeta "Membresías Mensuales"');
ok(!dashboard.includes('Vencimientos Inminentes'), 'sin la tarjeta "Vencimientos Inminentes"');
ok(!dashboard.includes('Alumnos nuevos de este mes'),
    'sin la tarjeta "Alumnos nuevos de este mes" (se borró)');
ok(!dashboard.includes('>Convertidos<'), 'sin la tarjeta "Convertidos"');
ok(!dashboard.includes('label="Alumnos en riesgo"'),
    'la cifra de riesgo no está en el dashboard: se revisa en Fidelización');
ok(!dashboard.includes('fidelizacionModal'), 'sin el modal "Membresías del Mes"');
ok(dashboard.includes('alumnos-convertidos?anio=${resumenAdmin.periodoAnio}&mes=${resumenAdmin.periodoMes}'),
    'la tarjeta de Conversión conserva su destino a convertidos');
ok(!dashboard.includes('xl:grid-cols-6'),
    'ya no existe el grid único de 6 columnas que mezclaba operativa con finanzas');
ok(!dashboard.includes('Clic para ver'), 'se fueron los textos "Clic para ver..."');
ok(!dashboard.includes('— Clic'), 'se fueron los "— Clic" de los hints');


// ── 5. Hoy: Asistencia de hoy + Ingresos del día ─────────────────────────────
console.log('5. Hoy');
const bloqueHoy = entre('aria-labelledby="dashboard-hoy"', 'aria-labelledby="dashboard-negocio-mes"');
ok(bloqueHoy.includes('<TarjetaAsistenciaHoy'), 'Hoy conserva la tarjeta "Asistencia de hoy"');
ok(bloqueHoy.includes('label="Ingresos del día (bruto)"'), 'Hoy tiene "Ingresos del día (bruto)"');
ok(bloqueHoy.includes('grid grid-cols-1 sm:grid-cols-2 gap-4'),
    'la fila Hoy queda en dos columnas equilibradas (Asistencia + Ingresos)');
ok(!bloqueHoy.includes('Pagos diferidos'),
    'Pagos diferidos ya no vive en Hoy (se mudó a Plata del mes)');
const tarjetaAsistencia = leer('../src/components/dashboard/TarjetaAsistenciaHoy.jsx');
ok(tarjetaAsistencia.includes('proximasClases(clases, 3)'),
    'muestra las próximas 3 clases no terminadas (regla pura)');
ok(tarjetaAsistencia.includes('No quedan clases hoy.'),
    'si no quedan clases por hoy muestra "No quedan clases hoy."');
ok(tarjetaAsistencia.includes('<BarraReservas') && tarjetaAsistencia.includes('tamano="sm"'),
    'cada clase lleva su barra chica de reservas sobre el cupo');

// ── 6. Plata del mes: orden de las tarjetas ──────────────────────────────────
console.log('6. Plata del mes');
const bloquePlata = entre('aria-labelledby="dashboard-negocio-mes"', 'aria-labelledby="dashboard-alumnos"');
const etiquetasPlata = ['label="Ingreso neto del mes"',
    'label="Membresías vendidas"', 'label="Ventas Bazar"', 'label="Pagos diferidos por cobrar"'];
const idxPlata = etiquetasPlata.map((t) => bloquePlata.indexOf(t));
ok(idxPlata.every((i) => i >= 0), 'están las cuatro tarjetas de Plata del mes');
ok(idxPlata.every((i, n) => n === 0 || i > idxPlata[n - 1]),
    'Ingreso neto → Membresías vendidas → Ventas Bazar → Pagos diferidos por cobrar');
ok(!bloquePlata.includes('MRR') && !bloquePlata.includes('mrr'),
    'la tarjeta "MRR de hoy (mensualizado)" se fue de Plata del mes');
ok(!movil.includes('MRR de hoy') && !movil.includes('COLS_MRR'),
    'celular: sin la tarjeta "MRR de hoy (mensualizado)"');
ok(!dashboard.includes('COLS_MRR'), 'escritorio: sin la constante COLS_MRR importada');
ok(!dashboard.includes('/api/v1/kpis/desglose/mrr') && !movil.includes('/api/v1/kpis/desglose/mrr'),
    'el dashboard ya no pide el desglose de MRR (el endpoint queda para Kpis)');
ok(bloquePlata.includes('cargas sin cobro'), 'Membresías vendidas conserva la línea de cargas sin cobro');
ok(/\{diferidos\.visible && \([\s\S]{0,600}?label="Pagos diferidos por cobrar"/.test(bloquePlata),
    'Pagos diferidos por cobrar se oculta con cantidad 0 (diferidos.visible)');
ok(bloquePlata.includes('grid grid-cols-1 sm:grid-cols-2 xl:grid-cols-4 gap-4'),
    'Plata del mes usa el grid de tarjetas del dashboard');

// ── 7. Alumnos: activos, nuevos y conversión ─────────────────────────────────
console.log('7. Alumnos');
const bloqueAlumnos = entre('aria-labelledby="dashboard-alumnos"', 'aria-labelledby="dashboard-operacion"');
ok(bloqueAlumnos.includes('label="Alumnos activos"')
    && bloqueAlumnos.includes('label="Nuevos del mes"')
    && bloqueAlumnos.includes('label="Conversión prueba→plan"'),
    'el bloque Alumnos tiene las tres tarjetas: activos, nuevos y conversión');
ok(bloqueAlumnos.includes('navigate(\n                                `/admin/alumnos-convertidos?anio=${resumenAdmin.periodoAnio}&mes=${resumenAdmin.periodoMes}`)')
    || bloqueAlumnos.includes('alumnos-convertidos?anio=${resumenAdmin.periodoAnio}&mes=${resumenAdmin.periodoMes}'),
    'Conversión prueba→plan abre los convertidos');
ok(bloqueAlumnos.includes('subtituloNuevosMes'),
    'el subtítulo de Nuevos del mes sale de pagaron / en_prueba');
ok(dashboard.includes('${nuevosDelMes.pagaron ?? 0} pagaron plan · ${nuevosDelMes.en_prueba ?? 0} en prueba'),
    'escritorio: subtítulo "{pagaron} pagaron plan · {enPrueba} en prueba"');
ok(movil.includes('${nuevosDelMes.pagaron ?? 0} pagaron plan · ${nuevosDelMes.en_prueba ?? 0} en prueba'),
    'celular: el MISMO subtítulo');
ok(!bloqueAlumnos.includes('migrados de BoxMagic'),
    'la tarjeta de Nuevos del mes ya no suma una segunda línea de contexto');

// ── 8. Operación del mes: UNA tarjeta con DOS cifras tocables ───────────────
console.log('8. Operación del mes');
const bloqueOperacion = entre('aria-labelledby="dashboard-operacion"', 'aria-labelledby="dashboard-conversion"');
ok(bloqueOperacion.includes('Asistencia y ocupación'), 'el título de la tarjeta es "Asistencia y ocupación"');
ok(bloqueOperacion.includes('data-testid="cifra-ocupacion"')
    && bloqueOperacion.includes("alternarPanel('ocupacion')"),
    'la cifra de ocupación abre su panel');
ok(bloqueOperacion.includes('data-testid="cifra-asistencia-real"')
    && bloqueOperacion.includes("alternarPanel('asistencia')"),
    'la cifra de asistencia real abre SU panel (tocable por separado)');
ok(bloqueOperacion.includes('<PanelOcupacionConDatos')
    && bloqueOperacion.includes('<PanelAsistenciaReal'),
    'cada cifra conserva su panel actual');
ok(bloqueOperacion.includes('formatPorcentaje(resumenAdmin.ocupacionReal)')
    && bloqueOperacion.includes('formatPorcentaje(resumenAdmin.asistenciaReal)'),
    'las dos cifras se formatean con formatPorcentaje');
ok(bloqueOperacion.includes('textoOcupacion('),
    'el contexto sale de textoOcupacion (misma definición del panel)');

ok(bloqueOperacion.includes('textoOcupacion('),
    'el contexto sale de textoOcupacion (misma definición del panel)');

// ── 9. Una sola fuente para las dos pantallas y sin peticiones muertas ───────
console.log('9. Misma fuente y sin peticiones muertas');
ok(dashboard.includes('useVencimientosInminentes(tenant_id, 7)'),
    'escritorio: vencimientos con el hook compartido (7 días)');
ok(movil.includes('useVencimientosInminentes(tenant_id, 7)'),
    'celular: la MISMA consulta de vencimientos (mismo número en las dos)');
ok(!/fidelizacion\/tenant\/\$\{tenant_id\}\/vencimientos/.test(dashboard)
    && !/fidelizacion\/tenant\/\$\{tenant_id\}\/vencimientos/.test(movil),
    'ninguna pantalla pide los vencimientos por su cuenta');
ok(!movil.includes("api.get('/api/v1/reportes/'"),
    'celular: se fue la petición de /reportes/ (nadie leía su resultado)');
ok(!movil.includes("api.get('/api/v1/finanzas/resumen-hoy')"),
    'celular: se fue la petición de /finanzas/resumen-hoy (nadie leía su resultado)');
ok(movil.includes("api.get('/api/v1/solicitudes/pendientes', { params: { solo_con_voucher: true } })"),
    'celular: se mantiene la cola de comprobantes ("En revisión")');
ok(movil.includes("api.get('/api/v1/pedidos', { params: { estado: 'validado' } })"),
    'celular: se mantiene el indicador de pedidos del Bazar');
ok(!dashboard.includes('useStatsDashboard') && !dashboard.includes('useAlumnosNuevosMes'),
    'escritorio: sin los hooks que solo alimentaban las tarjetas borradas');
ok(!queries.includes('useAlumnosNuevosMes') && !queries.includes('alumnosNuevosMes'),
    'el hook de altas del mes quedó sin uso y se borró de la caché compartida');
ok(!dashboard.includes('useCountPendientesActivacion'),
    'escritorio: sin el conteo de registros (no es un pendiente)');
ok(!queries.includes('useCountPendientesActivacion'),
    'el hook del conteo de registros quedó sin uso y se borró');
ok(dashboard.includes('<div className="md:hidden">')
    && dashboard.includes('<InicioMobileAdmin'),
    'la vista móvil (<768px) sigue montando InicioMobileAdmin');
ok(dashboard.includes('useResumenAdmin('), 'el resumen compartido sigue en el escritorio');

console.log('\n' + (fallos === 0 ? 'TODO OK' : `${fallos} FALLO(S)`));
process.exit(fallos === 0 ? 0 : 1);

