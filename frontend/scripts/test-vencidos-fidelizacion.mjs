// Test aislado del chip "Vencidos" de Fidelización (móvil + escritorio).
//   Ejecutar:  node scripts/test-vencidos-fidelizacion.mjs
//
// Sin navegador ni red. Cubre:
//   1. Los textos de la fila de vencido ("Venció hoy", "Vencido hace 1 día" en singular,
//      "Última asistencia: dd-mm-aaaa" o "Sin asistencias registradas", la marca
//      "Considerar beneficio" y el plan vencido).
//   2. La búsqueda por nombre/correo sin tildes ni mayúsculas dentro de la lista.
//   3. Guardas de fuente: el chip "Vencidos" en Fidelizacion.jsx, la tarjeta móvil en
//      FidelizacionMovil.jsx, la tabla de escritorio en FidelizacionVencidosTabla.jsx, el
//      estado vacío, que la fila abra el modal de correo de siempre y que no haya voseo ni
//      emojis en los textos nuevos.
//   4. La TARJETA "Planes vencidos" (junto a "Vencimientos Inminentes"): mismo patrón
//      (`alternarFiltro` + `aria-pressed`), el MISMO número del chip y la grilla ajustada
//      para cinco tarjetas (ya no fija en 4 columnas).
import { readFileSync } from 'node:fs';
import {
    FILTRO_VENCIDOS, MARCA_CONSIDERAR_BENEFICIO, TEXTO_SIN_ASISTENCIAS,
    TEXTO_VACIO_VENCIDOS, TITULO_TARJETA_VENCIDOS, coincideVencido, mostrarMarcaBeneficio,
    resumenPlanesVencidos, resumenVencido,
    textoDiasVencido, textoPlanVencido, textoUltimaAsistencia,
} from '../src/utils/fidelizacionVencidos.js';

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
const tabla = leer('../src/components/FidelizacionVencidosTabla.jsx');
const util = leer('../src/utils/fidelizacionVencidos.js');
const queries = leer('../src/hooks/queries.js');
// Los comentarios no llegan al DOM: para el chequeo de `title=` se sacan (igual que
// `test-admin-sin-title.mjs`), así un comentario que menciona un `title=` viejo no cuenta.
const sinComentarios = (src) => src
    .replace(/\/\*[\s\S]*?\*\//g, (c) => c.replace(/[^\n]/g, ' '))
    .replace(/(^|[^:])\/\/[^\n]*/g, '$1');
const EMOJI = /[\u{1F300}-\u{1FAFF}\u{2600}-\u{27BF}]/u;
const VARIATION_SELECTOR = /\u{FE0F}/u;
const VOSEO = /\b(querés|podés|tenés|sabés|preferís|elegí|vení|hacé|andá|mirá|fijate|acordate|contame|decime|vos)\b/i;

console.log('1. Filtro y textos de la fila');
eq(FILTRO_VENCIDOS, 'vencidos', 'el chip viaja en ?filtro=vencidos');
eq(TEXTO_VACIO_VENCIDOS, 'No hay alumnos con plan vencido.', 'texto del estado vacío');
eq(MARCA_CONSIDERAR_BENEFICIO, 'Considerar beneficio', 'marca de beneficio sin emoji');
ok(!EMOJI.test(MARCA_CONSIDERAR_BENEFICIO) && !VARIATION_SELECTOR.test(MARCA_CONSIDERAR_BENEFICIO),
    'la marca no tiene emojis');
eq(textoDiasVencido(0), 'Venció hoy', '0 días -> Venció hoy');
eq(textoDiasVencido(1), 'Vencido hace 1 día', '1 día en singular');
eq(textoDiasVencido(6), 'Vencido hace 6 días', '6 días en plural');
eq(textoDiasVencido(31), 'Vencido hace 31 días', '31 días en plural');
eq(textoDiasVencido(null), '', 'sin días no inventa texto');
eq(textoDiasVencido(undefined), '', 'sin dato no inventa texto');
eq(textoPlanVencido({ plan_vencido: 'Mensual Full' }), 'Plan Mensual Full',
    'plan vencido con su nombre');
eq(textoPlanVencido({}), '—', 'sin plan cae a — (como el resto de la pantalla)');
eq(textoUltimaAsistencia({ ultima_asistencia: null }), TEXTO_SIN_ASISTENCIAS,
    'sin asistencia usa el texto de siempre');
eq(textoUltimaAsistencia({}), TEXTO_SIN_ASISTENCIAS, 'sin campo también');
eq(textoUltimaAsistencia({ ultima_asistencia: '2026-12-01' }),
    'Última asistencia: 01-12-2026', 'última asistencia en dd-mm-aaaa');
eq(mostrarMarcaBeneficio({ considerar_beneficio: true }), true, 'la marca se muestra si viene true');
eq(mostrarMarcaBeneficio({ considerar_beneficio: false }), false, 'no se muestra si viene false');
eq(mostrarMarcaBeneficio({}), false, 'no se muestra si no viene');

console.log('\n2. Resumen de la tarjeta móvil y búsqueda');
const FILA = {
    usuario_id: 42,
    alumno_nombre: 'Camila Rojas',
    alumno_correo: 'camila@demo.cl',
    plan_vencido: 'Trimestral',
    dias_vencido: 6,
    considerar_beneficio: false,
    ultima_asistencia: '2026-12-10',
};
eq(resumenVencido(FILA), {
    nombre: 'Camila Rojas',
    plan: 'Plan Trimestral',
    vencimiento: 'Vencido hace 6 días',
    ultimaAsistencia: 'Última asistencia: 10-12-2026',
    considerarBeneficio: false,
}, 'resumen completo de la fila');
eq(resumenVencido({ usuario_id: 7 }).nombre, 'Alumno #7', 'sin nombre cae al id');
eq(resumenVencido({ usuario_id: 7, ultima_asistencia: null }).ultimaAsistencia,
    TEXTO_SIN_ASISTENCIAS, 'sin asistencia en el resumen');
ok(coincideVencido(FILA, 'camila'), 'busca por nombre sin distinguir mayúsculas');
ok(coincideVencido(FILA, 'ROJAS'), 'busca por apellido en mayúsculas');
ok(coincideVencido(FILA, 'demo.cl'), 'busca por correo');
ok(!coincideVencido(FILA, 'pedro'), 'no coincide con otro nombre');
ok(coincideVencido(FILA, ''), 'sin término muestra todos');
ok(coincideVencido({ alumno_nombre: 'José Núñez' }, 'nunez'),
    'busca sin tildes (nunez encuentra a Núñez)');

console.log('\n3. Guardas de fuente del chip y las vistas');
ok(fid.includes('useVencidos'), 'la pantalla usa la consulta propia de vencidos');
ok(fid.includes('FILTRO_VENCIDOS'), 'la pantalla usa el valor del chip del util');
ok(fid.includes('data-testid="chip-vencidos"'), 'el chip Vencidos tiene testid');
ok(fid.includes('Vencidos{'), 'el chip muestra el texto Vencidos');
ok(fid.includes('alumnos={vencidosFiltrados}'), 'la lista de vencidos es la que se pinta');
ok(/vencidos\s+alumnos=\{vencidosFiltrados\}/.test(fid),
    'la vista móvil recibe la bandera vencidos');
ok(fid.includes('<FidelizacionVencidosTabla'), 'la vista de escritorio usa la tabla de vencidos');
ok(fid.includes('onEnviarCorreo={enviarCorreoManual}')
    && fid.includes('onDarBeneficio={darBeneficio}'),
    'las acciones de vencidos reusan los mismos manejadores (y modales) del panel');
ok(queries.includes('/api/v1/fidelizacion/tenant/${tenantId}/vencidos'),
    'el hook de vencidos pega en el endpoint propio (no en /kpis/churn)');
ok(queries.includes('export function useVencidos(tenantId)'),
    'existe el hook useVencidos');
ok(movil.includes('resumenVencido(v)'), 'la tarjeta móvil usa el resumen compartido');
ok(movil.includes('data-testid="fidelizacion-vencidos-vacia"'),
    'estado vacío en móvil');
ok(movil.includes('{TEXTO_VACIO_VENCIDOS}'), 'el estado vacío sale del util');
ok(movil.includes('{MARCA_CONSIDERAR_BENEFICIO}'), 'la marca de beneficio sale del util');
ok(movil.includes('onClick={() => onEnviarCorreo(v)}'),
    'tocar la tarjeta abre el modal de correo existente');
ok(movil.includes('onClick={() => onDarBeneficio(v)}'),
    'el panel de beneficios sigue disponible');
ok(!/title\s*=/.test(sinComentarios(movil)), 'la tarjeta móvil no usa tooltips');
ok(!/\bmd:(hidden|block|flex|grid|w-|p-|gap-)/.test(movil),
    'la tarjeta móvil no usa breakpoints md:');
ok(tabla.includes('{TEXTO_VACIO_VENCIDOS}'), 'estado vacío en escritorio');
ok(tabla.includes('{MARCA_CONSIDERAR_BENEFICIO}'), 'marca de beneficio en escritorio');
ok(tabla.includes('textoDiasVencido(v.dias_vencido)'), 'días vencido con el util');
ok(tabla.includes('textoUltimaAsistencia(v)'), 'última asistencia con el util');
ok(tabla.includes('onClick={() => onEnviarCorreo(v)}'),
    'tocar la fila de escritorio abre el modal de correo existente');
ok(tabla.includes('onClick={() => onDarBeneficio(v)}'),
    'Dar beneficio disponible en escritorio');
ok(!movil.includes('ModalEnviarCorreo') && !movil.includes('BeneficioModal'),
    'la tarjeta móvil no monta los modales (viven en la pantalla)');

console.log('\n4. Sin emojis ni voseo en los textos nuevos');
for (const [nombre, fuente] of [['util', util], ['Fidelizacion.jsx', fid],
    ['FidelizacionMovil.jsx', movil], ['FidelizacionVencidosTabla.jsx', tabla]]) {
    ok(!EMOJI.test(fuente) && !VARIATION_SELECTOR.test(fuente), `${nombre} sin emojis`);
    ok(!VOSEO.test(fuente), `${nombre} sin voseo`);
}

console.log('\n5. Tarjeta "Planes vencidos" junto a "Vencimientos Inminentes"');
// El botón de la tarjeta, recortado de su `<button ...>` a su `</button>`: se revisa
// SÓLO la tarjeta (el archivo tiene otros botones con su propio aria/title).
const iTarjeta = fid.indexOf('data-testid="tarjeta-vencidos"');
const iBoton = fid.lastIndexOf('<button', iTarjeta);
const fBoton = fid.indexOf('</button>', iTarjeta) + '</button>'.length;
const tarjetaVencidos = iTarjeta >= 0 && iBoton >= 0 && fBoton > iBoton
    ? fid.slice(iBoton, fBoton) : '';
ok(tarjetaVencidos.length > 0, 'existe la tarjeta con data-testid="tarjeta-vencidos"');
eq(TITULO_TARJETA_VENCIDOS, 'Planes vencidos', 'el título es "Planes vencidos"');
ok(tarjetaVencidos.includes('{TITULO_TARJETA_VENCIDOS}'),
    'el título sale del util compartido (el mismo del Dashboard)');
ok(tarjetaVencidos.includes('alternarFiltro(FILTRO_VENCIDOS)'),
    'llama a alternarFiltro con el MISMO filtro del chip (vencidos)');
ok(tarjetaVencidos.includes('aria-pressed={verVencidos}'),
    'usa aria-pressed, igual que el chip "Vencidos"');
ok(tarjetaVencidos.includes('aria-label="Filtrar la tabla por planes vencidos"'),
    'aria-label propio de la tarjeta');
ok(tarjetaVencidos.includes('title={verVencidos'),
    'title para activar/quitar el filtro (como las otras tarjetas)');
ok(tarjetaVencidos.includes('{planesVencidos.total}'),
    'el número grande es el total de useVencidos (el mismo del chip)');
ok(tarjetaVencidos.includes('{planesVencidos.subtexto}'),
    'el texto secundario sale del util ("Sin plan vigente, para recuperar" · "N con más de 30 días")');
ok(tarjetaVencidos.includes('border-l-4 border-amber-500'),
    'borde izquierdo propio (ámbar, distinto del naranja de Vencimientos Inminentes)');
ok(!tarjetaVencidos.includes('planesVencidos.visible'),
    'en esta pantalla la tarjeta NO se oculta con 0 (las demás tampoco)');
ok(fid.includes('const planesVencidos = resumenPlanesVencidos(vencidosQ.data);'),
    'el número sale del MISMO hook/consulta de vencidos');
eq(resumenPlanesVencidos({ total: 6, alumnos: [] }).total, 6,
    'la tarjeta y el chip pintan el mismo `total` (no se recalcula)');
ok(fid.includes('Vencidos{vencidosQ.data?.total != null')
    && fid.includes('(${vencidosQ.data.total})'),
'el chip sigue mostrando el total de useVencidos');
ok(fid.indexOf('data-testid="tarjeta-vencimientos"') < iTarjeta,
    'la tarjeta va junto a "Vencimientos Inminentes" (después, en la misma grilla)');
ok(!fid.includes('lg:grid-cols-4'),
    'la grilla de tarjetas ya no está fija en 4 columnas');
ok(fid.includes('grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 xl:grid-cols-5 gap-4'),
    'la grilla acomoda las 5 tarjetas (3 columnas en lg, 5 en xl)');
ok(!EMOJI.test(tarjetaVencidos) && !VARIATION_SELECTOR.test(tarjetaVencidos),
    'la tarjeta nueva no tiene emojis');
ok(!VOSEO.test(tarjetaVencidos), 'la tarjeta nueva no usa voseo');

console.log('\n' + (fallos === 0 ? 'TODO OK' : `${fallos} FALLO(S)`));
process.exit(fallos === 0 ? 0 : 1);
