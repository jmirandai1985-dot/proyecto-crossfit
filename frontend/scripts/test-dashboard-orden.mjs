// Test aislado de la JERARQUÍA VISUAL del Dashboard del admin.
//   Ejecutar:  node scripts/test-dashboard-orden.mjs
//
// No prueba datos ni endpoints: fija el orden de los cuatro bloques y que cada
// tarjeta siga existiendo una sola vez. El repo no usa jsdom para estos tests;
// se valida el contrato sobre el componente real, como test-membresias-modal.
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

const pos = (texto) => dashboard.indexOf(texto);
const entre = (desde, hasta) => {
    const a = pos(desde);
    const b = pos(hasta);
    return a >= 0 && b > a ? dashboard.slice(a, b) : '';
};

// ── 1. Los cuatro bloques, en el orden de prioridad pedido ────────────────────
console.log('1. Orden de los bloques');
const operativa = pos('aria-labelledby="dashboard-operativa"');
// La tarjeta vieja "Clases de hoy" se retiró: queda "Asistencia de hoy" en la fila
// Hoy, que enlaza a la pantalla única /admin/asistencia (donde se marca y se deshace).
const tarjetaHoy = pos('<TarjetaAsistenciaHoy');
const solicitudes = pos('id="solicitudes-pendientes"');
const negocio = pos('aria-labelledby="dashboard-negocio"');
const retencion = pos('aria-labelledby="dashboard-retencion"');
const conversion = pos('aria-labelledby="dashboard-conversion"');

ok(operativa >= 0, 'existe el bloque Operativa de hoy');
ok(negocio > operativa, 'Finanzas y negocio va después de Operativa');
ok(retencion > negocio, 'Retención y fidelización va después de Finanzas');
ok(conversion > retencion, 'Conversión y prospectos va al final');
ok(tarjetaHoy >= 0 && tarjetaHoy < negocio,
    'la tarjeta Asistencia de hoy vive en Hoy (antes de Finanzas) y el detalle va a Asistencia');
ok(dashboard.slice(Math.max(0, tarjetaHoy - 200), tarjetaHoy + 1200).includes("navigate('/admin/asistencia')"),
    'la tarjeta Asistencia de hoy abre la pantalla única de Asistencia');
ok(!dashboard.includes('data-testid="kpi-grafico-clases-escritorio"'),
    'la tarjeta vieja "Clases de hoy" ya no está en el Dashboard');
ok(!dashboard.includes('<ResumenClasesHoy') && !dashboard.includes('ResumenClasesHoy'),
    'el Dashboard ya no importa ni monta ResumenClasesHoy');
ok(!dashboard.includes('Clases de hoy</p>'),
    'no queda el título de la tarjeta eliminada');
ok(!dashboard.includes('id="clases-hoy"'),
    'la sección duplicada de Clases de hoy ya no está en el Dashboard');
ok(solicitudes > tarjetaHoy && solicitudes < negocio,
    'la cola de Solicitudes queda después de Hoy y antes de Finanzas');

// ── 2. Operativa: la cola de Solicitudes (única tarjeta del bloque) ──────────
console.log('2. Bloque Operativa');
const bloqueOperativa = entre('aria-labelledby="dashboard-operativa"', 'aria-labelledby="dashboard-negocio"');
const enOperativa = (texto) => bloqueOperativa.indexOf(texto);
ok(enOperativa('Solicitudes Pendientes') >= 0,
    'Operativa conserva la cola de Solicitudes Pendientes');
ok(enOperativa('Clases de Hoy') < 0,
    'Operativa ya no repite Clases de Hoy (vive en la tarjeta de Hoy / pantalla de Asistencia)');
ok(bloqueOperativa.includes('grid grid-cols-1 gap-4')
    && !bloqueOperativa.includes('grid grid-cols-1 sm:grid-cols-2 gap-4'),
    'Operativa quedó en una sola columna (sin la fila Clases + Solicitudes)');

// ── 3. Finanzas: Alumnos → Membresías → Ingreso → Bazar ──────────────────────
console.log('3. Bloque Finanzas y negocio');
const bloqueNegocio = entre('aria-labelledby="dashboard-negocio"', 'aria-labelledby="dashboard-retencion"');
const ordenNegocio = ['Alumnos Activos', 'Membresías Mensuales', 'Ingreso Mensual', 'Ventas Bazar (mes)'];
const indicesNegocio = ordenNegocio.map((t) => bloqueNegocio.indexOf(t));
ok(indicesNegocio.every((i) => i >= 0), 'están las cuatro tarjetas financieras');
ok(indicesNegocio.every((i, n) => n === 0 || i > indicesNegocio[n - 1]),
    'Alumnos activos → Membresías → Ingreso → Ventas Bazar');
ok(bloqueNegocio.includes('grid grid-cols-1 sm:grid-cols-2 xl:grid-cols-4 gap-4'),
    'el grid financiero usa 4 columnas en pantallas anchas');

// ── 4. Retención: Riesgo → Vencimientos ──────────────────────────────────────
console.log('4. Bloque Retención');
const bloqueRetencion = entre('aria-labelledby="dashboard-retencion"', 'aria-labelledby="dashboard-conversion"');
ok(bloqueRetencion.indexOf('Alumnos en Riesgo') >= 0
    && bloqueRetencion.indexOf('Vencimientos Inminentes') > bloqueRetencion.indexOf('Alumnos en Riesgo'),
    'Alumnos en Riesgo aparece antes que Vencimientos Inminentes');
ok(bloqueRetencion.includes('grid grid-cols-1 md:grid-cols-2 gap-4'),
    'las dos alertas se mantienen en una fila de dos columnas');

// ── 5. Conversión: prueba hoy → altas → convertidos ──────────────────────────
console.log('5. Bloque Conversión');
const bloqueConversion = dashboard.slice(conversion);
const enConversion = (texto) => bloqueConversion.indexOf(texto);
ok(enConversion('<AdminTarjetaAlumnosPrueba />') >= 0,
    'Alumnos de prueba hoy vuelve a estar montado');
ok((dashboard.match(/<AdminTarjetaAlumnosPrueba \/>/g) || []).length === 1,
    'Alumnos de prueba hoy se monta UNA sola vez (no quedó duplicado al moverlo)');
ok(enConversion('Alumnos nuevos de este mes') > enConversion('<AdminTarjetaAlumnosPrueba />'),
    'las altas del mes van después de la tarjeta de prueba');
ok(enConversion('Convertidos') > enConversion('Alumnos nuevos de este mes'),
    'Convertidos cierra el embudo');
ok(bloqueConversion.includes('grid grid-cols-1 sm:grid-cols-2 gap-4'),
    'las dos métricas de conversión comparten una fila de dos columnas');

// ── 6. Lo que NO debe volver ─────────────────────────────────────────────────
console.log('6. Regresiones');
ok(!dashboard.includes('xl:grid-cols-6'),
    'ya no existe el grid único de 6 columnas que mezclaba operativa con finanzas');
ok(dashboard.indexOf('aria-labelledby="dashboard-conversion"')
    < dashboard.indexOf('<AdminTarjetaAlumnosPrueba />'),
    'la tarjeta de prueba ya no abre el Dashboard antes de la operativa');
ok(dashboard.includes('<div className="md:hidden">')
    && dashboard.includes('<InicioMobileAdmin'),
    'la vista móvil (<768px) sigue montando InicioMobileAdmin');

// ── 7. "Asistencia de hoy" rediseñada: próximas 3 clases ────────────────────
console.log('7. Tarjeta "Asistencia de hoy"');
const posAsistencia = pos('<TarjetaAsistenciaHoy');
const bloqueAsistencia = posAsistencia >= 0 ? dashboard.slice(posAsistencia, posAsistencia + 600) : '';
ok(posAsistencia >= 0, 'la tarjeta "Asistencia de hoy" usa el componente propio');
ok(bloqueAsistencia.includes('clases={clasesDia}') && bloqueAsistencia.includes('marcadas={asistenciaHoy}'),
    'le pasa las clases del día y las asistencias marcadas reales');
ok(bloqueAsistencia.includes('realizadas={clasesDiaRealizadas}')
    && bloqueAsistencia.includes('total={clasesDiaTotal}'),
    'le pasa las clases realizadas y el total del día');
ok(bloqueAsistencia.includes("onDetalle={() => navigate('/admin/asistencia')}"),
    'mantiene el destino /admin/asistencia al pincharla');
const bloqueHoy = entre('aria-labelledby="dashboard-hoy"', 'aria-labelledby="dashboard-negocio-mes"');
ok(bloqueHoy.includes('grid grid-cols-1 sm:grid-cols-2 gap-4'),
    'la fila Hoy queda en dos columnas equilibradas (Asistencia + Ingresos)');
ok(!bloqueHoy.includes('xl:grid-cols-3'),
    'la grilla vieja de 3 columnas ya no deja un hueco');
ok(bloqueHoy.includes('clasesDiaSinCoach') && bloqueHoy.includes('aviso-clases-sin-coach'),
    'la alerta "N clases de hoy sin coach" sigue intacta');
const cardAsistencia = leer('../src/components/dashboard/TarjetaAsistenciaHoy.jsx');
ok(cardAsistencia.includes('proximasClases(clases, 3)'),
    'muestra las próximas 3 clases no terminadas (regla pura)');
ok(cardAsistencia.includes('Asistencia de hoy'), 'conserva el título de la tarjeta');
ok(cardAsistencia.includes('No quedan clases hoy.'),
    'si no quedan clases por hoy muestra "No quedan clases hoy."');
ok(cardAsistencia.includes('<BarraReservas') && cardAsistencia.includes('tamano="sm"'),
    'cada clase lleva su barra chica de reservas sobre el cupo');
ok(cardAsistencia.includes('realizadas = null') && cardAsistencia.includes('total = null'),
    'realizadas y total son props opcionales');
ok(cardAsistencia.includes('clase realizada') && cardAsistencia.includes('clases realizadas'),
    'la línea de apoyo usa singular/plural en las clases realizadas');
ok(cardAsistencia.includes('asistencia marcada') && cardAsistencia.includes('asistencias marcadas'),
    'conserva los números reales de asistencia marcada en una línea de apoyo');
ok(cardAsistencia.includes("partesApoyo.join(' · ')"),
    'la línea de apoyo une las dos partes con " · "');
ok(cardAsistencia.includes('!cargando && nRealizadas !== null && nTotal !== null'),
    'mientras carga o faltan datos no inventa "0 de 0"');

console.log(`\n${fallos === 0 ? 'TODO OK' : `${fallos} FALLO(S)`}`);
process.exit(fallos === 0 ? 0 : 1);
