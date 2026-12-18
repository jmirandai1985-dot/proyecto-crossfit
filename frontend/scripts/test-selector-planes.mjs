// Test aislado del selector de planes en tarjetas (SolicitarPlan + ficha admin):
//   Ejecutar:  node scripts/test-selector-planes.mjs
//
// Cubre las reglas PURAS de `src/utils/planes.js` (pestañas, agrupación por
// género/estudiante/otros, herencia de extendidos, ahorro con y sin convenio,
// clases totales, ilimitados, exclusión de internos) y el contrato de fuente del
// componente compartido y de las dos pantallas. El repo no usa React Testing
// Library (ni vitest/jsdom), así que el comportamiento de UI se fija por helpers
// puros + contrato de fuente, como el resto de `scripts/test-*.mjs`.
import { readFileSync } from 'node:fs';
import {
    ETIQUETA_REQUIERE_CERTIFICADO, NOTA_OTROS_PLANES, TABS_SELECTOR_PLANES,
    agruparPlanesSelector, cuadroClasesPlan,
    esPlanVisibleSelector, etiquetaPeriodoPlan, grupoPlanNormal,
    planVaAOtros, tabInicialSelectorPlanes, textoSubtituloPlan,
} from '../src/utils/planes.js';
import { esPlanDePrueba } from '../src/utils/descuentoConvenio.js';

const leer = (rel) => readFileSync(new URL(rel, import.meta.url), 'utf8');
const selectorSrc = leer('../src/components/planes/SelectorPlanes.jsx');
const solicitarSrc = leer('../src/pages/alumno/SolicitarPlan.jsx');
const fichaSrc = leer('../src/components/FichaAlumnoTabs.jsx');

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
const coincide = (fuente, patron, msg) => ok(patron.test(fuente), msg);

const plan = (extra = {}) => ({
    id: 1, nombre: 'Plan', genero: null, disciplina_id: null,
    activo: true, es_comercial: true, es_ilimitado: false,
    creditos: 16, precio_clp: 44000, duracion_dias: 30, periodo_meses: null,
    plan_referencia_id: null, requiere_certificado_estudiante: false,
    ...extra,
});
const extendido = (base, meses, extra = {}) => plan({
    id: 100 + meses + (extra.id_offset || 0), nombre: `${base.nombre} ${meses}m`,
    genero: null, creditos: base.creditos, duracion_dias: meses * 30,
    periodo_meses: meses, plan_referencia_id: base.id,
    precio_clp: base.precio_clp * meses, ...extra,
});

console.log('== 1. Pestañas e inicial ==');
eq(TABS_SELECTOR_PLANES.map((t) => [t.id, t.etiqueta]), [
    ['femenino', 'Femeninos'], ['masculino', 'Masculinos'], ['otros', 'Otros planes'],
], 'pestañas Femeninos / Masculinos / Otros planes (sin "Todos")');
eq(tabInicialSelectorPlanes('F'), 'femenino', 'alumna F -> Femeninos');
eq(tabInicialSelectorPlanes('M'), 'masculino', 'alumno M -> Masculinos');
eq(tabInicialSelectorPlanes(null), 'femenino', 'sin dato -> Femeninos');
eq(tabInicialSelectorPlanes(undefined), 'femenino', 'sin perfil -> Femeninos');
eq(tabInicialSelectorPlanes(''), 'femenino', 'vacío -> Femeninos');

console.log('\n== 2. Agrupación por género y estudiante ==');
const baseF = plan({ id: 1, nombre: 'F Regular', genero: 'femenino' });
const baseFest = plan({ id: 2, nombre: 'F Estudiante', genero: 'femenino', requiere_certificado_estudiante: true });
const baseM = plan({ id: 3, nombre: 'M Regular', genero: 'masculino' });
const baseMest = plan({ id: 4, nombre: 'M Estudiante', genero: 'masculino', requiere_certificado_estudiante: true });
const grupos = agruparPlanesSelector([baseF, baseFest, baseM, baseMest]);
eq(grupos.femenino.regulares.map((t) => t.id), [1], 'Femeninos regulares');
eq(grupos.femenino.estudiantes.map((t) => t.id), [2], 'Femeninos estudiantes');
eq(grupos.masculino.regulares.map((t) => t.id), [3], 'Masculinos regulares');
eq(grupos.masculino.estudiantes.map((t) => t.id), [4], 'Masculinos estudiantes');
eq(grupos.otros, [], 'sin planes para Otros');
eq(grupos.femenino.estudiantes[0].esEstudiante, true, 'tarjeta marcada como estudiante');

console.log('\n== 3. Extendidos: herencia, orden y ocultamiento ==');
const tri = extendido(baseF, 3, { precio_clp: 120000, id: 103 });
const sem = extendido(baseF, 6, { precio_clp: 220000, id: 106 });
const anual = extendido(baseF, 12, { precio_clp: 400000, id: 112 });
const festSem = extendido(baseFest, 6, {
    id: 206, precio_clp: 240000, requiere_certificado_estudiante: false,
});
const conExt = agruparPlanesSelector([baseF, baseFest, anual, tri, sem, festSem]);
const tarjetaF = conExt.femenino.regulares[0];
eq(tarjetaF.periodos.map((p) => p.meses), [1, 3, 6, 12],
    'periodos ordenados 1, 3, 6, 12 (solo los que existen)');
eq(tarjetaF.periodos.map((p) => p.etiquetaPeriodo),
    ['1 mes', '3 meses', '6 meses', '12 meses'], 'etiquetas de periodo');
eq(tarjetaF.periodos.map((p) => p.clasesTexto),
    ['16 clases', '48 clases', '96 clases', '192 clases'],
    'total de clases del periodo = clases por mes x meses');
eq(tarjetaF.periodos[3].plan.id, 112, 'el extendido apunta a su plan real');
eq(tarjetaF.periodos[3].plan.genero, 'femenino', 'el extendido hereda el grupo del base');
const tarjetaFest = conExt.femenino.estudiantes[0];
eq(tarjetaFest.esEstudiante, true, 'extendido de base estudiante queda en Estudiantes');
eq(tarjetaFest.periodos[1].plan.requiere_certificado_estudiante, true,
    'extendido hereda la marca de estudiante del base');

const huerfano = extendido(plan({ id: 999, nombre: 'Fantasma' }), 3, { id: 301 });
const baseInactiva = plan({ id: 20, nombre: 'Base inactiva', genero: 'femenino', activo: false });
const extDeInactiva = extendido(baseInactiva, 3, { id: 302 });
const extInactivo = extendido(baseF, 3, { id: 303, activo: false });
const extNoComercial = extendido(baseF, 3, { id: 304, es_comercial: false });
const gOcultos = agruparPlanesSelector([baseF, huerfano, baseInactiva, extDeInactiva, extInactivo, extNoComercial]);
eq(gOcultos.femenino.regulares.length, 1, 'solo la base visible');
eq(gOcultos.femenino.regulares[0].periodos.map((p) => p.meses), [1],
    'huerfano / base inactiva / extendido inactivo o no comercial NO se muestran');
eq(gOcultos.otros, [], 'ni aparecen en Otros planes');

console.log('\n== 4. Ilimitados: un solo botón ==');
const full = plan({ id: 30, nombre: 'Full', genero: 'femenino', es_ilimitado: true, creditos: 0, precio_clp: 64000 });
const fullTri = extendido(full, 3, { id: 331, precio_clp: 180000 });
const gFull = agruparPlanesSelector([full, fullTri]);
const tarjetaFull = gFull.femenino.regulares[0];
eq(tarjetaFull.periodos.map((p) => p.meses), [1], 'un ilimitado solo tiene "1 mes"');
eq(tarjetaFull.periodos[0].clasesTexto, 'Ilimitado', 'clases del botón: Ilimitado');
eq(cuadroClasesPlan(full), { principal: 'Full', secundario: 'ilimitado' },
    'recuadro del ilimitado: Full / ilimitado');
eq(textoSubtituloPlan(full), 'Todas las clases del box', 'subtítulo del ilimitado');

console.log('\n== 5. Otros planes, disciplina e internos ==');
const open = plan({ id: 40, nombre: 'Open', genero: 'masculino', precio_clp: 39000 });
const musc = plan({ id: 41, nombre: 'Musculacion', genero: null, disciplina_id: 3, precio_clp: 39000, creditos: 8 });
const muscM = plan({ id: 42, nombre: 'Musculacion M', genero: 'masculino', disciplina_id: 3, precio_clp: 39000, creditos: 8 });
const unisexViejo = plan({ id: 43, nombre: 'Plan legado unisex', genero: null, precio_clp: 30000 });
const prueba = plan({ id: 44, nombre: 'Prueba', genero: null, precio_clp: 0, creditos: 1 });
const pase = plan({ id: 45, nombre: 'Pase de regreso', genero: null, es_comercial: false, precio_clp: 0 });
const staff = plan({ id: 46, nombre: 'Staff ilimitado (interno)', genero: null, es_comercial: false, es_ilimitado: true });
const inactivo = plan({ id: 47, nombre: 'Plan inactivo', genero: 'femenino', activo: false });
const gOtros = agruparPlanesSelector([open, musc, muscM, unisexViejo, prueba, pase, staff, inactivo]);
eq(gOtros.masculino.regulares.map((t) => t.id), [40],
    '"Open" masculino sin disciplina cae en Masculinos');
eq(gOtros.femenino.regulares, [],
    'Femeninos no recibe planes con disciplina ni unisex');
eq(gOtros.otros.map((t) => t.id), [41, 42, 43],
    'Otros planes: con disciplina o sin género, en orden de llegada');
ok(!gOtros.masculino.regulares.concat(gOtros.masculino.estudiantes).some((t) => t.id === 42),
    'un plan masculino con disciplina no aparece también en Masculinos');
ok(!gOtros.otros.some((t) => [44, 45, 46, 47].includes(t.id)),
    'excluye Prueba, no comerciales (Pase/Staff) e inactivos');
ok(esPlanDePrueba('Plan de prueba mensual') && esPlanDePrueba('TEST plan'),
    'esPlanDePrueba reutilizada excluye Prueba/Test/Trial');
ok(!esPlanVisibleSelector(pase) && !esPlanVisibleSelector(inactivo),
    'esPlanVisibleSelector excluye no comercial e inactivo');
ok(planVaAOtros(musc) && grupoPlanNormal(musc) === 'otros', 'con disciplina -> otros');
eq(textoSubtituloPlan(musc, { disciplinas: [{ id: 3, nombre: 'Musculación' }] }),
    'Solo clases de Musculación', 'subtítulo con nombre de disciplina');
eq(textoSubtituloPlan(musc, { disciplinas: [] }), 'Solo clases de Disciplina #3',
    'sin nombre de disciplina: fallback visible');

console.log('\n== 6. Precios, ahorro y convenio ==');
const preciosLista = agruparPlanesSelector([baseF, tri, sem, anual]);
const ops = preciosLista.femenino.regulares[0].periodos;
eq(ops.map((p) => p.precioLista), [44000, 120000, 220000, 400000], 'precios de lista');
eq(ops.map((p) => p.ahorro), [null, 12000, 44000, 128000],
    'ahorro = precio mensual x meses - precio del periodo (solo si > 0)');
eq(ops[0].ahorro, null, 'el periodo de 1 mes no lleva ahorro');
const conAhorroCero = agruparPlanesSelector([baseF, extendido(baseF, 3, { id: 140, precio_clp: 132000 })]);
eq(conAhorroCero.femenino.regulares[0].periodos[1].ahorro, null,
    'ahorro 0 -> no se muestra');
const conSobreprecio = agruparPlanesSelector([baseF, extendido(baseF, 3, { id: 141, precio_clp: 150000 })]);
eq(conSobreprecio.femenino.regulares[0].periodos[1].ahorro, null,
    'sobreprecio -> no se muestra ahorro');

const preciosConvenio = {
    1: { precio_lista_clp: 44000, precio_final_clp: 36520 },
    103: { precio_lista_clp: 120000, precio_final_clp: 99600 },
    106: { precio_lista_clp: 220000, precio_final_clp: 182600 },
    112: { precio_lista_clp: 400000, precio_final_clp: 332000 },
};
const conConvenio = agruparPlanesSelector([baseF, tri, sem, anual], { precios: preciosConvenio });
const opsConv = conConvenio.femenino.regulares[0].periodos;
eq(opsConv[0].precioLista, 44000, 'convenio: el botón conserva el precio de lista');
eq(opsConv[0].precioFinal, 36520, 'convenio: precio final en el botón');
eq(opsConv[0].tieneDescuento, true, 'convenio: marca el precio tachado');
eq(opsConv[3].ahorro, 36520 * 12 - 332000,
    'convenio: el ahorro se calcula SOBRE LOS PRECIOS FINALES');
ok(opsConv[3].ahorro !== 44000 * 12 - 332000,
    'convenio: NO se calcula sobre el precio de lista');

console.log('\n== 7. Helpers de presentación ==');
eq(etiquetaPeriodoPlan(1), '1 mes', 'etiqueta 1 mes');
eq(etiquetaPeriodoPlan(3), '3 meses', 'etiqueta 3 meses');
eq(etiquetaPeriodoPlan(12), '12 meses', 'etiqueta 12 meses');
eq(cuadroClasesPlan(baseF), { principal: '16', secundario: 'clases' },
    'recuadro: número de clases por mes');
eq(textoSubtituloPlan(baseF), '16 clases al mes', 'subtítulo: clases al mes');
eq(ETIQUETA_REQUIERE_CERTIFICADO, 'requiere certificado', 'etiqueta de estudiante admin');
ok(NOTA_OTROS_PLANES.includes('automáticamente'), 'nota al pie de Otros planes');

console.log('\n== 8. Contrato de pantalla y componente ==');
coincide(selectorSrc, /TABS_SELECTOR_PLANES\.map/, 'el selector pinta las tres pestañas');
coincide(selectorSrc, /bg-orange-500 text-zinc-950/, 'pestaña activa naranja con texto oscuro');
coincide(selectorSrc, /aria-pressed=\{elegido\}/, 'botón de periodo con aria-pressed');
coincide(selectorSrc, /periodo-plan-\$\{opcion\.planId\}/, 'testid por periodo');
coincide(selectorSrc, /String\(opcion\.planId\) === String\(seleccionado\)/,
    'solo un plan/periodo elegido a la vez');
coincide(selectorSrc, /border-orange-500/, 'tarjeta elegida con borde naranja');
coincide(selectorSrc, /h-\[52px\] w-\[52px\]/, 'recuadro de clases de 52 px');
coincide(selectorSrc, /flex-wrap/, 'botones de periodo con flex-wrap en móvil');
coincide(selectorSrc, /text-green-400/, 'ahorro en green-400');
coincide(selectorSrc, /useDisciplinas/, 'nombres de disciplina desde el hook useDisciplinas');
coincide(selectorSrc, /Por disciplina/, 'sección "Por disciplina"');
coincide(selectorSrc, /text-\[11px\].*requiere|ETIQUETA_REQUIERE_CERTIFICADO/,
    'etiqueta "requiere certificado" en la ficha');
ok(!/[\u{1F300}-\u{1FAFF}]/u.test(selectorSrc), 'selector sin emojis');
ok(!/créditos/.test(selectorSrc), 'el selector habla de clases, no de créditos');
ok(!/services\/api|axios|fetch\(/.test(selectorSrc), 'el selector no llama a la API a mano');

coincide(solicitarSrc, /import SelectorPlanes/, 'SolicitarPlan importa el selector compartido');
coincide(solicitarSrc, /<SelectorPlanes/, 'SolicitarPlan monta SelectorPlanes');
coincide(solicitarSrc, /generoAlumno=\{sexoAlumno\}/, 'pestaña inicial según sexo del alumno');
coincide(solicitarSrc, /precios=\{descuento\?\.precios \|\| null\}/,
    'pasa los precios con descuento del backend');
coincide(solicitarSrc, /data-testid="barra-plan-elegido"/, 'barra fija "Plan elegido"');
coincide(solicitarSrc, /Plan elegido/, 'rótulo "Plan elegido"');
coincide(solicitarSrc, /opcionElegida\.basePlan\?\.nombre \|\| opcionElegida\.plan\.nombre\}, \{opcionElegida\.etiquetaPeriodo\}/,
    'barra: nombre, periodo');
coincide(solicitarSrc, /data-testid="plan-elegido-precio"/, 'barra: precio final');
coincide(solicitarSrc, /data-testid="btn-seleccionar-plan"/, 'barra: botón Seleccionar');
coincide(solicitarSrc, /handleSeleccionarPlan\(opcionElegida\.plan\)/,
    'Seleccionar ejecuta el mismo flujo de pago de antes');
ok(!/♀|♂/.test(solicitarSrc), 'toggle viejo sin emojis de género');
ok(!/setCategoriaElegida|mostrarTodos|planesExtendidos/.test(solicitarSrc),
    'sin el toggle/lista vieja');
ok(!/créditos/.test(solicitarSrc), 'SolicitarPlan ya no dice "créditos" en la lista');

const fichasSelector = fichaSrc.match(/<SelectorPlanes/g) || [];
eq(fichasSelector.length, 2, 'la ficha usa SelectorPlanes en Cargar plan y Con cobro');
coincide(fichaSrc, /contexto="admin"/, 'la ficha usa el contexto admin (títulos y etiqueta)');
ok(!/<optgroup label="Otros planes">/.test(fichaSrc),
    'ya no hay <select> con optgroup Otros planes');
coincide(fichaSrc, /const CargarPlanExtendidoForm/, 'Cargar plan extendido sigue existiendo');
coincide(fichaSrc, /etiquetaPeriodoPlan/, 'resumen muestra el periodo elegido');
coincide(fichaSrc, /cargar-cobro-precio-lista/, 'resumen mantiene el testid del precio de lista');
coincide(fichaSrc, /cargar-plan-select/, 'selector de Cargar plan conserva testid');
coincide(fichaSrc, /cargar-cobro-plan/, 'selector de Con cobro conserva testid');

// A) "Cargar plan" sin cobro: SOLO planes no extendidos (1 mes), nota de ayuda y
// máximo de clases = plan.creditos (como valida el backend).
const inicioCargarPlan = fichaSrc.indexOf('const CargarPlanForm');
const inicioExtendido = fichaSrc.indexOf('const CargarPlanExtendidoForm');
const inicioConCobro = fichaSrc.indexOf('const CargarPlanConCobroForm');
const inicioPanel = fichaSrc.indexOf('const CargarPlanPanel');
const bloqueCargarPlan = fichaSrc.slice(inicioCargarPlan, inicioExtendido);
const bloqueConCobro = fichaSrc.slice(inicioConCobro, inicioPanel);
ok(inicioCargarPlan >= 0 && inicioExtendido > inicioCargarPlan
    && inicioConCobro > inicioExtendido && inicioPanel > inicioConCobro,
    'se ubican los tres formularios de la ficha');
coincide(bloqueCargarPlan, /const planesSinExtendidos = useMemo\([\s\S]{0,120}?filter\(\(p\) => periodoMesesDelPlan\(p\) === null\)/,
    '(a) Cargar plan filtra los extendidos (periodo_meses nulo)');
coincide(bloqueCargarPlan, /planes=\{planesSinExtendidos\}/,
    '(a) el selector de Cargar plan recibe solo planes sin extendidos');
coincide(bloqueCargarPlan, /data-testid="cargar-plan-nota-extendidos"/,
    '(c) la nota de ayuda existe en Cargar plan');
coincide(bloqueCargarPlan, /Para trimestrales, semestrales y anuales usa Cargar plan extendido\./,
    '(c) texto exacto de la nota de ayuda');
coincide(bloqueCargarPlan, /maxClases = planElegido && !esIlimitado \? Number\(planElegido\.creditos\) : null/,
    'máximo de clases sin cobro = plan.creditos (consistente con el backend)');
ok(!/clasesMaximasPlan/.test(fichaSrc),
    'sin la fórmula vieja creditos x periodo_meses en la ficha');
coincide(bloqueConCobro, /planes=\{planesCobrables\}/,
    '(b) Con cobro sigue recibiendo los planes cobrables (incluye extendidos)');
ok(!/planesSinExtendidos/.test(bloqueConCobro),
    '(b) Con cobro NO filtra extendidos');
ok(!/cargar-plan-nota-extendidos/.test(bloqueConCobro),
    'la nota de extendidos es solo del formulario sin cobro');

console.log('\n' + (fallos === 0 ? 'TODO OK' : `${fallos} FALLO(S)`));
process.exit(fallos === 0 ? 0 : 1);

