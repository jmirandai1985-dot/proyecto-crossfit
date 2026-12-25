// Test aislado de la pastilla "En prueba" en la columna Arquetipo de Fidelización.
//   Ejecutar:  node scripts/test-arquetipo-en-prueba.mjs
//
// POR QUÉ EXISTE: los alumnos que el modelo no clasificó decían "Sin segmentar" aunque
// estuvieran en prueba. La regla nueva: sin arquetipo + plan de prueba vigente (`en_prueba`
// de `GET /kpis/churn`) -> "En prueba"; con arquetipo gana el arquetipo; sin ninguno de los
// dos sigue "Sin segmentar". "En prueba" NO es un arquetipo: no va en el dropdown ni en el
// resumen por arquetipos.
//
// Sin navegador ni red. Cubre:
//   1. La decisión pura (`pastillaArquetipo` de components/kpis/arquetipoEstilo.js).
//   2. Que "En prueba" no esté en ARQUETIPOS_UI ni en ARQUETIPO_ESTILO.
//   3. Guardas de fuente: el badge acepta `enPrueba`, escritorio y móvil lo pasan, y el
//      util del detalle móvil lo deriva de `en_prueba`.
import { readFileSync } from 'node:fs';
import {
    ARQUETIPO_EN_PRUEBA, ARQUETIPO_ESTILO, ARQUETIPO_ESTILO_DEFAULT, ARQUETIPOS_UI,
    estiloArquetipo, pastillaArquetipo,
} from '../src/components/kpis/arquetipoEstilo.js';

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
const badge = leer('../src/components/kpis/ArquetipoBadge.jsx');
const estilos = leer('../src/components/kpis/arquetipoEstilo.js');
const fid = leer('../src/pages/admin/Fidelizacion.jsx');
const movil = leer('../src/pages/admin/FidelizacionMovil.jsx');
const utilMovil = leer('../src/utils/fidelizacionMovil.js');
const EMOJI = /[\u{1F300}-\u{1FAFF}\u{2600}-\u{27BF}]/u;
const VARIATION_SELECTOR = /\u{FE0F}/u;
const VOSEO = /\b(querés|podés|tenés|sabés|preferís|elegí|vení|hacé|andá|mirá|fijate|acordate|contame|decime|vos)\b/i;

console.log('1. La etiqueta "En prueba" y su estilo');
eq(ARQUETIPO_EN_PRUEBA.label, 'En prueba', 'el texto exacto es "En prueba"');
ok(ARQUETIPO_EN_PRUEBA.badge.includes('bg-blue-900')
    && ARQUETIPO_EN_PRUEBA.badge.includes('text-blue-200'),
'un color azul suave (mismo lenguaje que las otras pastillas)');
ok(!EMOJI.test(ARQUETIPO_EN_PRUEBA.label) && !VARIATION_SELECTOR.test(ARQUETIPO_EN_PRUEBA.label),
    'sin emojis');
eq(ARQUETIPO_ESTILO_DEFAULT.label, 'Sin segmentar', 'el texto de siempre sigue siendo "Sin segmentar"');

console.log('\n2. La decisión de la columna (función pura)');
eq(pastillaArquetipo(null, true), ARQUETIPO_EN_PRUEBA,
    'sin arquetipo + en prueba -> pastilla "En prueba"');
eq(pastillaArquetipo({ arquetipo: null }, true).label, 'En prueba',
    'objeto sin arquetipo + en prueba -> "En prueba"');
eq(pastillaArquetipo(undefined, true).label, 'En prueba',
    'sin dato de arquetipo + en prueba -> "En prueba"');
eq(pastillaArquetipo('NUEVO', true).label, 'Nuevo',
    'con arquetipo GANA el arquetipo aunque esté en prueba');
eq(pastillaArquetipo({ arquetipo: 'ACTIVO_FIEL' }, true), estiloArquetipo('ACTIVO_FIEL'),
    'objeto con arquetipo + en prueba -> la pastilla del arquetipo');
eq(pastillaArquetipo(null, false), null,
    'sin arquetipo y sin prueba -> sin pastilla (texto plano "Sin segmentar")');
eq(pastillaArquetipo({ arquetipo: null }, false), null, 'objeto sin arquetipo y sin prueba -> null');
eq(pastillaArquetipo({ arquetipo: null }, undefined), null, 'enPrueba ausente cuenta como false');
eq(pastillaArquetipo('ABANDONADO_PERDIDO', false).label, 'Abandonado (perdido)',
    'los arquetipos conocidos no cambian');
eq(pastillaArquetipo('CODIGO_DESCONOCIDO', false), ARQUETIPO_ESTILO_DEFAULT,
    'un código desconocido sigue cayendo al fallback');

console.log('\n3. "En prueba" NO es un arquetipo (fuera del dropdown y del resumen)');
eq(ARQUETIPOS_UI.includes('EN_PRUEBA'), false, 'EN_PRUEBA no está en la lista del dropdown');
eq(ARQUETIPOS_UI.some((codigo) => estiloArquetipo(codigo).label === 'En prueba'), false,
    'ningún arquetipo del dropdown se llama "En prueba"');
eq(Object.keys(ARQUETIPO_ESTILO).some((codigo) => estiloArquetipo(codigo).label === 'En prueba'),
    false, 'ARQUETIPO_ESTILO no tiene una entrada "En prueba"');
eq('EN_PRUEBA' in ARQUETIPO_ESTILO, false, 'ARQUETIPO_EN_PRUEBA vive aparte de ARQUETIPO_ESTILO');
eq(ARQUETIPOS_UI.length, 6, 'la lista del dropdown sigue con los 6 arquetipos del modelo');
ok(fid.includes('{ARQUETIPOS_UI.map((codigo) => (')
    && fid.includes('const arquetiposSegmentacion = ARQUETIPOS_UI.map((codigo) => {'),
'el dropdown y el resumen por arquetipos siguen saliendo de ARQUETIPOS_UI');

console.log('\n4. El badge acepta enPrueba');
ok(badge.includes('export const ArquetipoBadge = ({ arquetipo, enPrueba = false }) => {'),
    'ArquetipoBadge recibe enPrueba (default false)');
ok(badge.includes('const pastilla = pastillaArquetipo(arquetipo, enPrueba);'),
    'la decisión sale de la función pura (una sola definición)');
ok(badge.includes('return <span className="text-zinc-500">Sin segmentar</span>;'),
    'sin pastilla sigue mostrando "Sin segmentar" como hoy');
ok(badge.includes('px-3 py-1 rounded-full text-xs font-bold whitespace-nowrap'),
    'la pastilla de "En prueba" tiene el mismo tamaño y forma que las otras');
ok(estilos.includes('export const ARQUETIPO_EN_PRUEBA = {'),
    'el estilo vive en arquetipoEstilo.js (fuente única)');
ok(!estilos.includes('EN_PRUEBA:') || estilos.includes('// EN_PRUEBA'),
    'ARQUETIPO_EN_PRUEBA no se agregó al mapa de arquetipos');

console.log('\n5. Escritorio y móvil pasan el dato');
ok(fid.includes('<ArquetipoBadge arquetipo={p.arquetipo} enPrueba={Boolean(p.en_prueba)} />'),
    'Fidelizacion.jsx (escritorio) pasa en_prueba de la fila del churn');
ok(movil.includes('<ArquetipoBadge arquetipo={detalle.arquetipo} enPrueba={Boolean(detalle.enPrueba)} />'),
    'FidelizacionMovil.jsx (celular) pasa el en_prueba del detalle');
ok(utilMovil.includes('enPrueba: alumno?.en_prueba === true,'),
    'detalleAbierto deriva enPrueba de en_prueba (sin recalcular la regla)');
ok(!fid.includes('plan_es_prueba') && !fid.includes('suscripcion_prueba'),
    'la pantalla no recalcula la regla en el front: usa el flag del backend');

console.log('\n6. Sin emojis ni voseo en lo nuevo');
// arquetipoEstilo.js ya traía un ⚠️ en su cabecera de antes: se revisa sólo el bloque nuevo.
const bloqueNuevoEstilos = estilos.slice(estilos.indexOf('export const ARQUETIPO_EN_PRUEBA'));
for (const [nombre, fuente] of [['bloque nuevo de arquetipoEstilo.js', bloqueNuevoEstilos],
    ['ArquetipoBadge.jsx', badge], ['pantalla', fid], ['móvil', movil],
    ['util móvil', utilMovil]]) {
    ok(!EMOJI.test(fuente) && !VARIATION_SELECTOR.test(fuente), `${nombre} sin emojis`);
    ok(!VOSEO.test(fuente), `${nombre} sin voseo`);
}

console.log('\n' + (fallos === 0 ? 'TODO OK' : `${fallos} FALLO(S)`));
process.exit(fallos === 0 ? 0 : 1);
