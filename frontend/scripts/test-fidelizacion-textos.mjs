// Test aislado de textos, formatos y botón "Generar segmentación ahora" de Fidelización.
//   Ejecutar:  node scripts/test-fidelizacion-textos.mjs
//
// Sin navegador ni red: el POST del botón se prueba con mocks (`post`/`invalidar`).
import { readFileSync } from 'node:fs';
import { formatPorcentaje } from '../src/utils/formato.js';
import { fmtFechaChile } from '../src/utils/fecha.js';
import {
    MENSAJE_SEGMENTACION_409, MENSAJE_SEGMENTACION_503,
    MENSAJE_SEGMENTACION_GENERICO, TEXTO_SEGMENTACION_GENERADA,
    URL_GENERAR_SEGMENTACION,
    ejecutarGenerarSegmentacion, mensajeErrorSegmentacion,
} from '../src/utils/fidelizacionSegmentacion.js';
import { probabilidadTexto } from '../src/utils/fidelizacionMovil.js';

let fallos = 0;
const eq = (obtenido, esperado, msg) => {
    const a = JSON.stringify(obtenido);
    const b = JSON.stringify(esperado);
    if (a === b) console.log('  PASS  ' + msg);
    else {
        fallos++;
        console.log(`  FAIL  ${msg}  (esperado: ${b} · obtenido: ${a})`);
    }
};
const ok = (cond, msg) => eq(Boolean(cond), true, msg);
const leer = (rel) => readFileSync(new URL(rel, import.meta.url), 'utf8');

const fid = leer('../src/pages/admin/Fidelizacion.jsx');
const movil = leer('../src/pages/admin/FidelizacionMovil.jsx');
const EMOJI = /[\u{1F300}-\u{1FAFF}\u{2600}-\u{27BF}]/u;
const VARIATION_SELECTOR = /\u{FE0F}/u;

console.log('== 1. Sin emojis y textos simples ==');
ok(!EMOJI.test(fid) && !VARIATION_SELECTOR.test(fid), 'Fidelizacion.jsx sin emojis');
ok(!EMOJI.test(movil) && !VARIATION_SELECTOR.test(movil),
    'FidelizacionMovil.jsx sin emojis');
ok(fid.includes('Fidelización</h1>'), 'título Fidelización sin emoji');
ok((fid.match(/Panel de Acción y Fidelización/g) || []).length >= 2,
    'encabezado del panel en escritorio y móvil sin emoji');
ok(fid.includes('La segmentación de alumnos aún no está disponible.'),
    'título del aviso sin segmentación');
ok(fid.includes('Se calcula con el historial de asistencia de tus alumnos.'),
    'ayuda del aviso sin segmentación');
ok(fid.includes('Puedes generarla ahora con el botón de abajo.'),
    'invitación al botón en el aviso');
ok(!fid.includes('Todavía no hay segmentación generada'), 'mensaje viejo eliminado');
ok(!fid.includes('reentrenamiento del modelo') && !fid.includes('recargar esta'),
    'mensaje sin nombres técnicos ni rutas');

console.log('\n== 2. Botón Generar segmentación ahora ==');
ok(fid.includes('data-testid="fidelizacion-segmentacion-mensaje"'),
    'testid del mensaje de segmentación');
ok(fid.includes('data-testid="fidelizacion-generar-segmentacion"'),
    'testid del botón generar segmentación');
ok(fid.includes('Generar segmentación ahora'), 'texto del botón principal');
ok(fid.includes('Generando…'), 'texto mientras corre');
ok(fid.includes('Se calculará la segmentación con los datos actuales. ¿Continuar?'),
    'confirmación in-app');
ok(fid.includes('Cancelar') && fid.includes("? 'Generando…' : 'Generar'"),
    'botones Cancelar / Generar de la confirmación');
ok(!fid.includes('window.confirm'), 'no usa window.confirm');
ok(fid.includes('!segError && segmentacion && segmentacion.total === 0 && ('),
    'bloque visible solo cuando no hay segmentación');
ok(fid.includes("const esAdmin = rol === 'administrador'") && fid.includes('{esAdmin && ('),
    'botón visible solo para admin');
ok(URL_GENERAR_SEGMENTACION === '/api/v1/segmentacion/generar',
    'el botón usa la ruta de admin /api/v1/segmentacion/generar');
ok(fid.includes('post: () => api.post(URL_GENERAR_SEGMENTACION)'),
    'el botón llama al POST de generar con el cliente api');
ok(!fid.includes('/api/v1/segmentacion/reentrenar'),
    'el botón no llama a la ruta interna de los cron');
ok(fid.includes("queryKey: ['segmentacion', tenant_id]") && fid.includes('invalidateQueries'),
    'al terminar invalida la consulta de segmentación');
ok(fid.includes('if (generandoSegmentacion) return;'), 'bloquea doble clic mientras corre');

console.log('\n== 3. Mapeo de errores con mocks ==');
eq(mensajeErrorSegmentacion({ response: { status: 409 } }), MENSAJE_SEGMENTACION_409,
    '409 -> datos insuficientes');
eq(mensajeErrorSegmentacion({ response: { status: 503 } }), MENSAJE_SEGMENTACION_503,
    '503 -> servicio no disponible');
eq(mensajeErrorSegmentacion({ response: { status: 500 } }), MENSAJE_SEGMENTACION_GENERICO,
    'otro status -> mensaje genérico');
eq(mensajeErrorSegmentacion({}), MENSAJE_SEGMENTACION_GENERICO,
    'sin response -> mensaje genérico');
eq(MENSAJE_SEGMENTACION_409,
    'Aún no hay datos suficientes para segmentar. Se necesitan más alumnos con historial de asistencia.',
    'texto 409 exacto');
eq(MENSAJE_SEGMENTACION_503,
    'El servicio de segmentación no está disponible por ahora.',
    'texto 503 exacto');
eq(MENSAJE_SEGMENTACION_GENERICO,
    'No se pudo generar la segmentación. Intenta de nuevo más tarde.',
    'texto genérico exacto');

const llamadas = { post: 0, invalidar: 0 };
const resOk = await ejecutarGenerarSegmentacion({
    post: async () => { llamadas.post += 1; },
    invalidar: async () => { llamadas.invalidar += 1; },
});
eq(resOk, { ok: true, mensaje: TEXTO_SEGMENTACION_GENERADA }, 'éxito devuelve aviso corto');
eq(llamadas, { post: 1, invalidar: 1 }, 'éxito hace POST y luego invalida la consulta');

let invalidoEnError = 0;
const res409 = await ejecutarGenerarSegmentacion({
    post: async () => {
        const error = new Error('ValueError: muy pocos alumnos');
        error.response = {
            status: 409,
            data: { detail: 'ValueError: muy pocos alumnos' },
        };
        throw error;
    },
    invalidar: async () => { invalidoEnError += 1; },
});
eq(res409, { ok: false, mensaje: MENSAJE_SEGMENTACION_409 },
    'el 409 nunca muestra el texto crudo del servidor');
eq(invalidoEnError, 0, 'si falla no invalida la consulta');

console.log('\n== 4. Porcentajes con coma chilena ==');
eq(formatPorcentaje(5.8), '5,8%', 'formatPorcentaje usa coma');
eq(probabilidadTexto(5.8), '5,8%', 'probabilidad móvil usa coma');
eq(probabilidadTexto(50.333), '50,33%', 'probabilidad conserva hasta 2 decimales con coma');
ok(fid.includes('formatPorcentaje(p.probabilidad_churn || 0)'),
    'columna Riesgo usa formatPorcentaje');
ok(fid.includes('{formatPorcentaje(pct)} del total'),
    'porcentaje de arquetipos usa formatPorcentaje');
ok(!fid.includes('toFixed(1)}%'), 'sin porcentajes crudos con punto');

console.log('\n== 5. Fechas dd-mm-aaaa en Chile ==');
eq(fmtFechaChile('2026-12-20T03:00:00Z'), '20-12-2026',
    'instante del modelo -> 20-12-2026 en America/Santiago');
eq(fmtFechaChile('2026-12-23'), '23-12-2026', 'fecha ISO -> 23-12-2026');
eq(fmtFechaChile('2026-01-10'), '10-01-2026', '10/01 -> 10-01-2026');
ok(fid.includes('Calculado el {fmtFechaChile(p.riesgo_calculado_en)}'),
    'columna Riesgo: Calculado el dd-mm-aaaa');
ok(fid.includes('Calculado el {fmtFechaChile(p.arquetipo_calculado_en)}'),
    'columna Arquetipo: Calculado el dd-mm-aaaa');
ok(fid.includes('fmtFechaChile(a.fecha_expiracion)'),
    'vencimientos: fecha con helper chileno');
ok(fid.includes('fmtFechaChile(segmentacion.modelo_fecha)'),
    'fecha del modelo de segmentación con helper chileno');
ok(!fid.includes('fmtFechaHora'), 'sin formateador local viejo de fecha/hora');

console.log('\n== 6. Buscador y filtro Arquetipo ==');
ok(fid.includes('placeholder="Buscar alumno"'), 'placeholder Buscar alumno');
ok(!fid.includes('Buscar por nombre o correo…'), 'placeholder viejo eliminado');
ok(fid.includes('const haySegmentacion = Number(segmentacion?.total || 0) > 0;'),
    'haySegmentacion se deriva del total');
ok(fid.includes('{haySegmentacion && (')
    && /<label[^>]*>\s*Arquetipo/.test(fid),
    'selector Arquetipo oculto sin segmentación');
ok(fid.includes('? <ArquetipoBadge arquetipo={p.arquetipo} enPrueba={Boolean(p.en_prueba)} />')
    && fid.includes(': <span className="text-zinc-500">—</span>}'),
    'columna Arquetipo muestra — en gris sin segmentación (y pasa en_prueba al badge)');
ok(movil.includes('haySegmentacion') && movil.includes('—'),
    'tarjeta móvil también muestra — sin segmentación');

console.log('\n' + (fallos === 0 ? 'TODO OK' : `${fallos} FALLO(S)`));
process.exit(fallos === 0 ? 0 : 1);

