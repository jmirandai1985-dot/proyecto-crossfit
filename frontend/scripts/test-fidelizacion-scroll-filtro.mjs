// Test aislado del scroll inicial al filtro de Fidelización (?filtro= / ?arquetipo=).
//   Ejecutar:  node scripts/test-fidelizacion-scroll-filtro.mjs
//
// Sin navegador ni red. Cubre:
//   1. La lógica pura (`utils/scrollAlFiltro`): con qué URLs hay que scrollear (todos los
//      filtros y el arquetipo), cuáles NO (sin filtro, `?tab=`, `?alumno_id=`, vacíos) y
//      el `behavior` según `prefers-reduced-motion`.
//   2. El hook compartido (`hooks/useScrollUnaVezAlFiltro`): ref, `useEffect`, guard de una
//      sola vez (`useRef`), `scrollIntoView({ behavior, block: 'start' })` y el chequeo de
//      la vista oculta por CSS (la otra vista hace su propio scroll).
//   3. Guardas de fuente: cada vista con su ref (escritorio en Fidelizacion.jsx + la tabla
//      de vencidos; móvil en FidelizacionMovil.jsx), el `scroll-margin-top` en las tres,
//      el valor congelado al montar (no scrollea al cambiar filtros), que sin filtro en la
//      URL no se dispare, que no se agregue otra <table> y que no haya emojis ni voseo.
import { readFileSync } from 'node:fs';
import {
    MARGEN_LISTA_PX, PARAMS_FILTRO, comportamientoScroll, hayFiltroEnUrl,
} from '../src/utils/scrollAlFiltro.js';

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
const util = leer('../src/utils/scrollAlFiltro.js');
const hook = leer('../src/hooks/useScrollUnaVezAlFiltro.js');
const fid = leer('../src/pages/admin/Fidelizacion.jsx');
const movil = leer('../src/pages/admin/FidelizacionMovil.jsx');
const tabla = leer('../src/components/FidelizacionVencidosTabla.jsx');
const EMOJI = /[\u{1F300}-\u{1FAFF}\u{2600}-\u{27BF}]/u;
const VARIATION_SELECTOR = /\u{FE0F}/u;
const VOSEO = /\b(querés|podés|tenés|sabés|preferís|elegí|vení|hacé|andá|mirá|fijate|acordate|contame|decime|vos)\b/i;

// Trozo de fuente entre dos marcas: se revisa SÓLO lo nuevo.
const entre = (fuente, desde, hasta) => {
    const a = fuente.indexOf(desde);
    const b = fuente.indexOf(hasta, a + 1);
    return a >= 0 && b > a ? fuente.slice(a, b) : '';
};

console.log('1. ¿La URL de entrada trae filtro?');
eq(PARAMS_FILTRO, ['filtro', 'arquetipo'], 'se aceptan los dos params del panel');
for (const filtro of ['vencidos', 'plan_urgente', 'critico', 'alto', 'total',
    'riesgo_activos', 'sin_actividad']) {
    ok(hayFiltroEnUrl(`?filtro=${filtro}`), `?filtro=${filtro} -> hay scroll`);
}
ok(hayFiltroEnUrl('?arquetipo=CONSTANTE'), '?arquetipo=... -> hay scroll');
ok(hayFiltroEnUrl('filtro=alto'), 'query sin el "?" también cuenta');
ok(hayFiltroEnUrl('?filtro=critico&arquetipo=SOCIAL'), 'filtro + arquetipo juntos');
eq(hayFiltroEnUrl(''), false, 'sin query -> NO hay scroll');
eq(hayFiltroEnUrl('?'), false, 'sólo "?" -> NO hay scroll');
eq(hayFiltroEnUrl('?tab=beneficios'), false, 'otra pestaña sin filtro -> NO hay scroll');
eq(hayFiltroEnUrl('?tab=dar&alumno_id=7'), false, 'deep-link a la ficha -> NO hay scroll');
eq(hayFiltroEnUrl('?filtro='), false, 'filtro vacío -> NO hay scroll');
eq(hayFiltroEnUrl('?filtro=%20'), false, 'filtro con sólo espacios -> NO hay scroll');
eq(hayFiltroEnUrl(undefined), false, 'sin cadena -> NO hay scroll');

console.log('\n2. behavior según prefers-reduced-motion');
eq(comportamientoScroll(), 'smooth', 'sin ventana (o con movimiento normal) -> smooth');
const ventanaPrevia = globalThis.window;
globalThis.window = { matchMedia: () => ({ matches: true }) };
eq(comportamientoScroll(), 'auto', 'prefers-reduced-motion: reduce -> auto (sin animación)');
globalThis.window = { matchMedia: () => ({ matches: false }) };
eq(comportamientoScroll(), 'smooth', 'sin reducción de movimiento -> smooth');
if (ventanaPrevia === undefined) delete globalThis.window;
else globalThis.window = ventanaPrevia;
eq(MARGEN_LISTA_PX > 0, true, 'hay un margen superior para la lista (scroll-margin-top)');
ok(!EMOJI.test(util) && !VARIATION_SELECTOR.test(util), 'el util no tiene emojis');
ok(!VOSEO.test(util), 'el util no usa voseo');

console.log('\n3. El hook: ref + useEffect + guard de una sola vez + scrollIntoView');
ok(hook.includes("import { useEffect, useRef } from 'react';"), 'usa useEffect y useRef');
ok(hook.includes("import { comportamientoScroll } from '../utils/scrollAlFiltro';"),
    'el behavior sale del util (respeta prefers-reduced-motion)');
ok(hook.includes('const yaHecho = useRef(false);'), 'guard de una sola vez con useRef');
ok(hook.includes('if (!activo || !listo || yaHecho.current) return;'),
    'no scrollea sin filtro en la URL ni antes de que la lista tenga datos, y no repite');
ok(hook.includes('yaHecho.current = true;'), 'marca el guard ANTES de scrollear');
ok(hook.includes("lista.scrollIntoView({ behavior: comportamientoScroll(), block: 'start' })"),
    'usa scrollIntoView con smooth/auto y block start');
ok(hook.includes('lista.getClientRects().length === 0'),
    'si la vista está oculta (otro breakpoint) no gasta el guard');
ok(!hook.includes('serviceWorker') && !hook.includes('registerSW'),
    'no agrega aviso de versión nueva ni registro de service worker');
ok(!EMOJI.test(hook) && !VARIATION_SELECTOR.test(hook), 'el hook no tiene emojis');
ok(!VOSEO.test(hook), 'el hook no usa voseo');

console.log('\n4. Escritorio: la lista de Fidelizacion.jsx tiene su ref');
ok(fid.includes("import { MARGEN_LISTA_PX, hayFiltroEnUrl } from '../../utils/scrollAlFiltro';"),
    'importa el util del scroll');
ok(fid.includes("import { useScrollUnaVezAlFiltro } from '../../hooks/useScrollUnaVezAlFiltro';"),
    'importa el hook compartido');
ok(fid.includes('const listaEscritorioRef = useRef(null);'),
    'la lista de ESCRITORIO tiene su propio ref');
ok(fid.includes('useScrollUnaVezAlFiltro(listaEscritorioRef, { activo: scrollAlEntrar, listo: !loading });'),
    'el scroll se dispara cuando ya no está cargando (la lista está montada con datos)');
ok(fid.includes('ref={listaEscritorioRef}'),
    'el ref va en la tabla del churn (panel de escritorio)');
ok(fid.includes('refLista={listaEscritorioRef}'),
    'y en la tabla de vencidos (el otro panel de escritorio)');
ok(tabla.includes('refLista') && tabla.includes('ref={refLista}'),
    'la tabla de vencidos recibe el ref y lo pone en su raíz');
ok(fid.includes('style={{ scrollMarginTop: MARGEN_LISTA_PX }}')
    && tabla.includes('style={{ scrollMarginTop: MARGEN_LISTA_PX }}'),
'el margen superior (scroll-margin-top) está en los dos paneles de escritorio');

console.log('\n5. Se decide UNA vez, al montar, y sólo con filtro en la URL');
ok(fid.includes('const [scrollAlEntrar] = useState(() => hayFiltroEnUrl(searchParams.toString()));'),
    'el valor se congela al montar con la URL de entrada');
eq(fid.split('hayFiltroEnUrl(').length - 1, 1,
    'hayFiltroEnUrl se usa una sola vez en la pantalla (no se recalcula al cambiar filtros)');
eq(fid.split('useScrollUnaVezAlFiltro(').length - 1, 1,
    'la pantalla llama al hook una sola vez (un solo guard para su lista)');
ok(fid.includes('activo: scrollAlEntrar'), 'el hook recibe el valor congelado como `activo`');
ok(!fid.includes('scrollIntoView'), 'la pantalla no llama scrollIntoView por su cuenta (lo hace el hook)');
ok(!movil.includes('scrollIntoView') && !tabla.includes('scrollIntoView'),
    'ni la vista móvil ni la tabla de vencidos tampoco');
eq(fid.split('<table').length - 1, 1,
    'Fidelizacion.jsx sigue teniendo UNA sola <table> (no se agregó otra)');
ok(!fid.includes('serviceWorker') && !fid.includes('registerSW')
    && !movil.includes('serviceWorker') && !movil.includes('registerSW'),
'no se agregó el aviso de versión nueva del service worker');

console.log('\n6. Móvil: la lista de FidelizacionMovil.jsx tiene su propio ref');
ok(movil.includes("import { useScrollUnaVezAlFiltro } from '../../hooks/useScrollUnaVezAlFiltro';")
    && movil.includes("import { MARGEN_LISTA_PX } from '../../utils/scrollAlFiltro';"),
'importa el hook y el margen');
ok(movil.includes('const listaRef = useRef(null);'), 'la lista MÓVIL tiene su propio ref');
ok(movil.includes('useScrollUnaVezAlFiltro(listaRef, {')
    && movil.includes('activo: scrollAlEntrar,')
    && movil.includes('listo: Boolean(alumnos?.length),'),
'espera a que haya filas y usa la bandera que congela la pantalla');
eq(movil.split('ref={listaRef}').length - 1, 2,
    'el ref va en las DOS listas móviles (vencidos y churn)');
eq(movil.split('style={{ scrollMarginTop: MARGEN_LISTA_PX }}').length - 1, 2,
    'las dos listas móviles llevan el margen superior');
eq(movil.split('useState(').length - 1, 1,
    'FidelizacionMovil sigue con un solo useState (el estado del acordeón)');
ok(fid.split('scrollAlEntrar={scrollAlEntrar}').length - 1 === 2,
    'la pantalla le pasa la bandera a las DOS instancias de FidelizacionMovil');
ok(movil.includes('scrollAlEntrar = false,')
    && movil.includes('const [abierta, setAbierta] = useState(null);'),
'la bandera tiene default false y el acordeón no cambia');

console.log('\n7. Sin emojis ni voseo en lo nuevo, y sin tocar textos/estilos de tarjetas');
const bloqueMovil = entre(movil, 'import { useScrollUnaVezAlFiltro }',
    '// ── Chip "Vencidos" (móvil)');
ok(!EMOJI.test(bloqueMovil) && !VARIATION_SELECTOR.test(bloqueMovil),
    'lo nuevo de la vista móvil no tiene emojis');
ok(!VOSEO.test(bloqueMovil), 'lo nuevo de la vista móvil no usa voseo');
const bloqueEscritorio = entre(fid, 'const [scrollAlEntrar] = useState', 'const soloActivos = true;');
ok(!EMOJI.test(bloqueEscritorio) && !VARIATION_SELECTOR.test(bloqueEscritorio),
    'lo nuevo de la pantalla no tiene emojis');
ok(!VOSEO.test(bloqueEscritorio), 'lo nuevo de la pantalla no usa voseo');
ok(fid.includes('className="hidden md:block bg-zinc-900 rounded-lg shadow overflow-hidden"')
    && fid.includes('className="md:hidden rounded-lg bg-zinc-900 shadow overflow-hidden"'),
'los className de los paneles (guardados por el test de móvil) quedaron intactos');
ok(movil.includes('className="ub-fid-lista"'), 'el className de la lista móvil quedó intacto');

console.log('\n' + (fallos === 0 ? 'TODO OK' : `${fallos} FALLO(S)`));
process.exit(fallos === 0 ? 0 : 1);
