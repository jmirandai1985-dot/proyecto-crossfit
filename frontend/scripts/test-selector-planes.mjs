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
    CLAVE_CLASES_FULL, ETIQUETA_REQUIERE_CERTIFICADO, NOTA_OTROS_PLANES,
    TABS_SELECTOR_PLANES, agruparPlanesCargaConCobro, agruparPlanesSelect,
    agruparPlanesSelector, claveClasesCargaConCobro, cuadroClasesPlan,
    esPlanVisibleSelector, etiquetaPeriodoPlan, grupoPlanNormal,
    pasosSelectorCargaConCobro, planVaAOtros, tabInicialSelectorPlanes,
    textoRecargaPlan, textoSubtituloPlan,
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

console.log('\n== 4. Ilimitados con extendidos (3, 6 y 12) ==');
const full = plan({ id: 30, nombre: 'Full', genero: 'femenino', es_ilimitado: true, creditos: 0, precio_clp: 64000 });
const fullTri = extendido(full, 3, { id: 331, precio_clp: 180000, es_ilimitado: true, creditos: null });
const fullSem = extendido(full, 6, { id: 332, precio_clp: 340000, es_ilimitado: true, creditos: null });
const fullAnual = extendido(full, 12, { id: 333, precio_clp: 640000, es_ilimitado: true, creditos: null });
const gFull = agruparPlanesSelector([full, fullTri, fullSem, fullAnual]);
const tarjetaFull = gFull.femenino.regulares[0];
eq(tarjetaFull.periodos.map((p) => p.meses), [1, 3, 6, 12],
    '(a) ilimitado con extendidos 3, 6 y 12 muestra 1 mes + 3, 6 y 12');
eq(tarjetaFull.periodos.map((p) => p.plan.id), [30, 331, 332, 333],
    '(a) cada chip apunta a su plan real');
eq(tarjetaFull.periodos.map((p) => p.clasesTexto),
    ['Ilimitado', 'Ilimitado', 'Ilimitado', 'Ilimitado'],
    '(a) todos los chips de un ilimitado dicen Ilimitado');
eq(tarjetaFull.periodos.map((p) => p.totalClases), [null, null, null, null],
    'un ilimitado no tiene total de clases');
eq(textoRecargaPlan(tarjetaFull.periodos[2]),
    'Clases ilimitadas. Pago único por 6 meses.',
    'extendido ilimitado: Clases ilimitadas. Pago único por N meses.');
eq(textoRecargaPlan(tarjetaFull.periodos[0]),
    'Clases ilimitadas. Pago único por 1 mes.',
    'ilimitado de 1 mes: Pago único por 1 mes.');
eq(cuadroClasesPlan(full), { principal: 'Full', secundario: 'ilimitado' },
    'recuadro del ilimitado: Full / ilimitado');
eq(textoSubtituloPlan(full), 'Clases ilimitadas', 'subtítulo del ilimitado');

console.log('\n== 4b. Solo se muestran los periodos existentes ==');
const soloSem = extendido(baseF, 6, { id: 500, precio_clp: 220000 });
const gParcial = agruparPlanesSelector([baseF, soloSem]);
eq(gParcial.femenino.regulares[0].periodos.map((p) => p.meses), [1, 6],
    '(b) sin extendido de 3/12 no hay chips de 3/12');
const extInactivoP = extendido(baseF, 3, { id: 501, activo: false });
const extNoComercialP = extendido(baseF, 12, { id: 502, es_comercial: false });
const gParcial2 = agruparPlanesSelector([baseF, soloSem, extInactivoP, extNoComercialP]);
eq(gParcial2.femenino.regulares[0].periodos.map((p) => p.meses), [1, 6],
    '(b) un extendido inactivo o no comercial no agrega chip');
eq(textoRecargaPlan(gParcial.femenino.regulares[0].periodos[1]),
    'Recarga 16 clases cada 30 días. Pago único.',
    'plan con clases: Recarga N clases cada 30 días. Pago único.');

console.log('\n== 4c. Orden por clases y Full al final ==');
const plan12 = plan({ id: 60, nombre: 'Bichota', genero: 'femenino', creditos: 12, precio_clp: 50000 });
const plan8 = plan({ id: 61, nombre: 'Baby Mini', genero: 'femenino', creditos: 8, precio_clp: 36000 });
const plan16 = plan({ id: 62, nombre: 'Gorila', genero: 'femenino', creditos: 16, precio_clp: 60000 });
const plan5 = plan({ id: 63, nombre: 'Baby Chimp', genero: 'femenino', creditos: 5, precio_clp: 26000 });
const gOrden = agruparPlanesSelector([plan12, full, plan16, plan8, plan5]);
eq(gOrden.femenino.regulares.map((t) => t.nombre),
    ['Baby Chimp', 'Baby Mini', 'Bichota', 'Gorila', 'Full'],
    '(c) orden por clases por mes (5, 8, 12, 16) e ilimitado (Full) al final');
const muscOrd = plan({ id: 64, nombre: 'Musculación', genero: null, disciplina_id: 7, creditos: 8, precio_clp: 30000 });
const fullOtro = plan({ id: 65, nombre: 'Open Box Full', genero: null, disciplina_id: 7, es_ilimitado: true, creditos: 0, precio_clp: 40000 });
const gOrdenOtros = agruparPlanesSelector([fullOtro, muscOrd]);
eq(gOrdenOtros.otros.map((t) => t.nombre), ['Musculación', 'Open Box Full'],
    '(c) Otros planes también ordena por clases con el ilimitado al final');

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
    'Otros planes: con disciplina o sin género, ordenados por clases (mismo tramo estable)');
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

console.log('\n== 6b. Ningún precio hardcodeado ==');
const tarjetaP1 = agruparPlanesSelector([{ ...baseF, precio_clp: 12345 }]).femenino.regulares[0];
const tarjetaP2 = agruparPlanesSelector([{ ...baseF, precio_clp: 98765 }]).femenino.regulares[0];
eq(tarjetaP1.periodos[0].precioFinal, 12345, '(d) el precio sale del plan (1)');
eq(tarjetaP2.periodos[0].precioFinal, 98765, '(d) el precio sale del plan (2)');
const planesOtrosPrecios = [baseF, tri, sem, anual].map(
    (p) => ({ ...p, precio_clp: (Number(p.precio_clp) || 0) + 7777 }));
const opsOtros = agruparPlanesSelector(planesOtrosPrecios).femenino.regulares[0].periodos;
eq(opsOtros.map((p) => p.precioFinal),
    [44000 + 7777, 120000 + 7777, 220000 + 7777, 400000 + 7777],
    '(d) ningún chip usa precio fijo: todos vienen del plan');
const planesUtilSrc = leer('../src/utils/planes.js');
ok(!/precio_clp:\s*\d{4,}/.test(planesUtilSrc),
    '(d) utils/planes.js no escribe precios en el código');
ok(!/fmtCLP\(\d/.test(selectorSrc), '(d) el selector no formatea montos literales');
ok(!/\$\s?\d{1,3}(\.\d{3})+/.test(selectorSrc), '(d) el selector no trae montos CLP escritos');

console.log('\n== 7. Helpers de presentación ==');
eq(etiquetaPeriodoPlan(1), '1 mes', 'etiqueta 1 mes');
eq(etiquetaPeriodoPlan(3), '3 meses', 'etiqueta 3 meses');
eq(etiquetaPeriodoPlan(12), '12 meses', 'etiqueta 12 meses');
eq(cuadroClasesPlan(baseF), { principal: '16', secundario: 'clases' },
    'recuadro: número de clases por mes');
eq(textoSubtituloPlan(baseF), '16 clases al mes', 'subtítulo: clases al mes');
eq(ETIQUETA_REQUIERE_CERTIFICADO, 'requiere certificado', 'etiqueta de estudiante admin');
ok(NOTA_OTROS_PLANES.includes('automáticamente'), 'nota al pie de Otros planes');

console.log('\n== 7b. Select de planes de la ficha: grupos, orden y textos ==');
const selRegF = plan({ id: 701, nombre: 'Regular F', genero: 'femenino', creditos: 12, precio_clp: 50000 });
const selRegM = plan({ id: 702, nombre: 'Regular M', genero: 'masculino', creditos: 8, precio_clp: 36000 });
const selEst = plan({
    id: 703, nombre: 'Estudiante', genero: 'femenino',
    requiere_certificado_estudiante: true, creditos: 10, precio_clp: 40000,
});
const selFull = plan({
    id: 704, nombre: 'Full', genero: 'masculino',
    es_ilimitado: true, creditos: 0, precio_clp: 64000,
});
const selOtro = plan({
    id: 705, nombre: 'Musculacion', genero: null,
    disciplina_id: 7, creditos: 6, precio_clp: 30000,
});
const selTri = extendido(selRegF, 3, { id: 706, precio_clp: 120000 });
const selGrupos = agruparPlanesSelect([selRegF, selRegM, selEst, selFull, selOtro, selTri]);
eq(selGrupos.map((g) => g.id), ['regulares', 'estudiantes', 'otros'],
    'select agrupado en regulares / estudiantes / otros');
eq(selGrupos.map((g) => g.etiqueta),
    ['Planes regulares', 'Planes para estudiantes', 'Otros planes'],
    'etiquetas de los optgroup');
eq(selGrupos[0].opciones.map((o) => o.planId), [702, 701, 706, 704],
    'regulares ordenados por clases (8, 12), su extendido y el ilimitado al final');
eq(selGrupos[0].opciones.map((o) => o.texto), [
    'Regular M — 8 clases',
    'Regular F — 12 clases',
    'Regular F 3m — 36 clases',
    'Full — ilimitado',
], 'texto de cada opción: nombre, clases (o ilimitado) y total del periodo');
eq(selGrupos[1].opciones.map((o) => o.texto), ['Estudiante — 10 clases'],
    'estudiantes usa la misma clasificación de SelectorPlanes');
eq(selGrupos[2].opciones.map((o) => o.texto), ['Musculacion — 6 clases'],
    'Otros planes incluye planes con disciplina');
const selGruposPrecio = agruparPlanesSelect([selRegF, selFull, selOtro], { conPrecio: true });
eq(selGruposPrecio[0].opciones.map((o) => o.texto), [
    'Regular F — 12 clases — $50.000',
    'Full — ilimitado — $64.000',
], 'conPrecio agrega el precio en formato chileno con puntos');
eq(selGruposPrecio[1].opciones.map((o) => o.texto),
    ['Musculacion — 6 clases — $30.000'], 'precio también en Otros planes');
const planesUtilSelectSrc = leer('../src/utils/planes.js');
coincide(planesUtilSelectSrc, /export const agruparPlanesSelect = [\s\S]{0,120}?agruparPlanesSelector\(planes\)/,
    'agruparPlanesSelect reutiliza agruparPlanesSelector (sin duplicar clasificación)');

const selEstTri = extendido(selEst, 6, { id: 707, precio_clp: 240000 });
const selTipos = agruparPlanesCargaConCobro(
    [selRegF, selRegM, selEst, selFull, selOtro, selTri, selEstTri],
    { conPrecio: true });
eq(selTipos.map((t) => t.id),
    ['normales', 'estudiantiles', 'extendidos', 'otros'],
    'clasifica los cuatro tipos del filtro de Con cobro');
eq(selTipos.map((t) => t.etiqueta),
    ['Normales', 'Estudiantiles', 'Extendidos', 'Otros'],
    'etiquetas de los cuatro tipos');
eq(selTipos[0].opciones.map((o) => o.planId), [702, 701, 704],
    'Normales: planes de 1 mes regulares (sin extendidos ni estudiantes)');
eq(selTipos[1].opciones.map((o) => o.planId), [703],
    'Estudiantiles: solo planes de 1 mes del grupo estudiantes');
eq(selTipos[2].opciones.map((o) => o.planId), [706, 707],
    'Extendidos: planes con periodo_meses aunque su base sea regular o estudiante');
eq(selTipos[2].opciones.map((o) => o.texto), [
    'Regular F 3m — 36 clases — $120.000',
    'Estudiante 6m — 60 clases — $240.000',
], 'Extendidos conserva el texto actual con precio');
eq(selTipos[3].opciones.map((o) => o.planId), [705],
    'Otros: planes del grupo Otros planes (disciplina)');
coincide(planesUtilSelectSrc, /export const agruparPlanesCargaConCobro = [\s\S]{0,200}?agruparPlanesSelect\(planes/,
    'agruparPlanesCargaConCobro reutiliza agruparPlanesSelect (sin duplicar textos/orden)');

console.log('\n== 8. Contrato de pantalla y componente ==');
coincide(selectorSrc, /TABS_SELECTOR_PLANES\.map/, 'el selector pinta las tres pestañas');
coincide(selectorSrc, /bg-\[#ff8c00\] text-\[#1a0f00\]/, 'pestaña/chip activo naranja #ff8c00 con texto oscuro #1a0f00');
coincide(selectorSrc, /aria-pressed=\{elegido\}/, 'botón de periodo con aria-pressed');
coincide(selectorSrc, /periodo-plan-\$\{opcion\.planId\}/, 'testid por periodo');
coincide(selectorSrc, /String\(opcion\.planId\) === String\(seleccionado\)/,
    'solo un plan/periodo elegido a la vez');
coincide(selectorSrc, /border-\[#ff8c00\]/, 'tarjeta elegida con borde naranja #ff8c00');
coincide(selectorSrc, /rounded-\[14px\] border bg-zinc-900 p-\[14px\]/,
    'tarjeta con borde fino, esquinas 14px y padding 14px');
coincide(selectorSrc, /space-y-\[10px\]/, 'separación de 10px entre tarjetas');
coincide(selectorSrc, /min-h-\[54px\]/, 'chips de periodo con alto mínimo 54px');
coincide(selectorSrc, /rounded-\[10px\]/, 'chips con bordes redondeados 10px');
coincide(selectorSrc, /flex gap-2/, 'chips en una fila');
coincide(selectorSrc, /min-w-0 flex-1/, 'chips repartidos a partes iguales');
coincide(selectorSrc, /text-\[24px\] font-bold leading-none text-\[#ff8c00\]/,
    'nombre del plan en Barlow Condensed 700 grande (24px) naranja');
coincide(selectorSrc, /Barlow Condensed/, 'reutiliza Barlow Condensed (ya cargada en index.html)');
coincide(selectorSrc, /text-\[14px\] text-zinc-300/, 'subtítulo en Barlow 14px gris claro');
coincide(selectorSrc, /text-\[18px\] font-semibold/, 'títulos de sección 18px peso 600');
coincide(selectorSrc, /Planes regulares/, 'sección "Planes regulares"');
coincide(selectorSrc, /Planes para estudiantes/, 'sección "Planes para estudiantes"');
coincide(selectorSrc, /Otras disciplinas/, 'sección "Otras disciplinas" en Otros planes');
coincide(selectorSrc, /textoRecargaPlan\(opcionElegida\)/,
    'línea bajo la tarjeta con el texto de recarga/pago único');
coincide(selectorSrc, /text-green-400/, 'ahorro en green-400');
coincide(selectorSrc, /useDisciplinas/, 'nombres de disciplina desde el hook useDisciplinas');
coincide(selectorSrc, /ETIQUETA_REQUIERE_CERTIFICADO/,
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
coincide(solicitarSrc, /text-\[22px\] font-bold leading-tight text-\[#ff8c00\]/,
    'barra: nombre del plan en Barlow Condensed 700 22px naranja');
coincide(solicitarSrc, /Barlow Condensed/, 'barra: reutiliza Barlow Condensed');
coincide(solicitarSrc, /data-testid="plan-elegido-periodo"/, 'barra: periodo debajo del nombre');
coincide(solicitarSrc, /data-testid="plan-elegido-precio"/, 'barra: precio final');
coincide(solicitarSrc, /data-testid="btn-seleccionar-plan"/, 'barra: botón de pago');
coincide(solicitarSrc, /Continuar con el pago/, 'barra: texto "Continuar con el pago"');
coincide(solicitarSrc, /h-12 w-full[\s\S]{0,160}?bg-\[#ff8c00\]/,
    'barra: botón naranja de ancho completo y alto 48px');
coincide(solicitarSrc, /handleSeleccionarPlan\(opcionElegida\.plan\)/,
    'Continuar ejecuta el mismo flujo de pago de antes');
ok(!/♀|♂/.test(solicitarSrc), 'toggle viejo sin emojis de género');
ok(!/setCategoriaElegida|mostrarTodos|planesExtendidos/.test(solicitarSrc),
    'sin el toggle/lista vieja');
ok(!/créditos/.test(solicitarSrc), 'SolicitarPlan ya no dice "créditos" en la lista');

const fichasSelector = fichaSrc.match(/<SelectorPlanes/g) || [];
eq(fichasSelector.length, 0, 'la ficha del admin ya no usa SelectorPlanes (solo <select>)');
coincide(fichaSrc, /import \{[^}]*agruparPlanesSelect[^}]*\} from '\.\.\/utils\/planes'/,
    'la ficha reutiliza agruparPlanesSelect');
coincide(fichaSrc, /data-testid="cargar-plan-select"[\s\S]{0,180}?className="w-full px-3 py-2 border border-zinc-700 bg-zinc-800/,
    'Cargar plan usa <select> con la clase visual común');
coincide(fichaSrc, /data-testid="cargar-cobro-plan"[\s\S]{0,180}?className="w-full px-3 py-2 border border-zinc-700 bg-zinc-800/,
    'Con cobro usa <select> con la clase visual común');
coincide(fichaSrc, /<option value="">-- Elige un plan --<\/option>/,
    'opción inicial -- Elige un plan --');
coincide(fichaSrc, /<optgroup key=\{grupo\.id\} label=\{grupo\.etiqueta\}>/,
    'opciones agrupadas con <optgroup> según el helper');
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
coincide(bloqueCargarPlan, /agruparPlanesSelect\(planesSinExtendidos\)/,
    '(a) el selector de Cargar plan recibe solo planes sin extendidos');
coincide(bloqueCargarPlan, /data-testid="cargar-plan-nota-extendidos"/,
    '(c) la nota de ayuda existe en Cargar plan');
coincide(bloqueCargarPlan, /Para trimestrales, semestrales y anuales usa Cargar plan extendido\./,
    '(c) texto exacto de la nota de ayuda');
coincide(bloqueCargarPlan, /maxClases = planElegido && !esIlimitado \? Number\(planElegido\.creditos\) : null/,
    'máximo de clases sin cobro = plan.creditos (consistente con el backend)');
ok(!/clasesMaximasPlan/.test(fichaSrc),
    'sin la fórmula vieja creditos x periodo_meses en la ficha');
coincide(bloqueConCobro, /agruparPlanesCargaConCobro\(planesCobrables, \{ conPrecio: true \}\)/,
    '(b) Con cobro sigue recibiendo los planes cobrables (incluye extendidos) y muestra el precio');
coincide(bloqueConCobro, /Tipo de plan/, '(b) Con cobro muestra el filtro Tipo de plan');
coincide(bloqueConCobro, /tiposDisponibles\.map\(\(tipo\) =>/, '(b) botones de filtro por tipo');
coincide(bloqueConCobro, /opcionesPlan\.map\(\(opcion\) =>/, '(b) select filtrado por tipo activo');
ok(!/planesSinExtendidos/.test(bloqueConCobro),
    '(b) Con cobro NO filtra extendidos');
ok(!/cargar-plan-nota-extendidos/.test(bloqueConCobro),
    'la nota de extendidos es solo del formulario sin cobro');

console.log('\n== 9. "Con cobro" en celular: pasos del selector (helper puro) ==');
const cobro5 = plan({ id: 811, nombre: 'Plan 5', genero: 'femenino', creditos: 5, precio_clp: 28000 });
const cobro8 = plan({ id: 812, nombre: 'Plan 8', genero: 'masculino', creditos: 8, precio_clp: 36000 });
const cobro10 = plan({ id: 813, nombre: 'Plan 10', genero: 'femenino', creditos: 10, precio_clp: 42000 });
const cobroFull = plan({
    id: 814, nombre: 'Full', genero: 'masculino', es_ilimitado: true, creditos: 0, precio_clp: 64000,
});
const cobroEst = plan({
    id: 815, nombre: 'Estudiante 8', genero: 'femenino',
    requiere_certificado_estudiante: true, creditos: 8, precio_clp: 32000,
});

// Normales: paso de clases y luego el plan de ESA cantidad (Full al final).
const normalesCobro = [cobro10, cobroFull, cobro5, cobro8];   // desordenados a proposito
const pasosNormales = pasosSelectorCargaConCobro({ planes: normalesCobro, tipo: 'normales' });
eq(pasosNormales.mostrarClases, true, 'normales: muestra el paso "Clases al mes"');
eq(pasosNormales.mostrarPeriodo, false, 'normales: no muestra el paso "Periodo"');
eq(pasosNormales.opcionesClases, [
    { valor: '5', etiqueta: '5 clases' },
    { valor: '8', etiqueta: '8 clases' },
    { valor: '10', etiqueta: '10 clases' },
    { valor: 'full', etiqueta: 'Full (ilimitado)' },
], 'normales: clases ascendentes (5, 8, 10) y Full (ilimitado) al final');
eq(pasosNormales.opcionesPeriodo, [], 'normales: sin paso de periodo no hay opciones de periodo');
eq(pasosNormales.opcionesPlan, [], 'normales: sin clases elegidas todavia no hay planes');
eq(pasosSelectorCargaConCobro({ planes: normalesCobro, tipo: 'normales', clases: '8' }).opcionesPlan,
    [{ planId: 812, nombre: 'Plan 8', precio: 36000 }],
    'normales: elegidas 8 clases, el paso Plan solo ofrece los planes de 8 clases');
eq(pasosSelectorCargaConCobro({ planes: normalesCobro, tipo: 'normales', clases: '5' }).opcionesPlan,
    [{ planId: 811, nombre: 'Plan 5', precio: 28000 }],
    'normales: elegidas 5 clases, solo el plan de 5 clases');
eq(pasosSelectorCargaConCobro({ planes: normalesCobro, tipo: 'normales', clases: '10' }).opcionesPlan,
    [{ planId: 813, nombre: 'Plan 10', precio: 42000 }],
    'normales: elegidas 10 clases, solo el plan de 10 clases');
eq(pasosSelectorCargaConCobro({ planes: normalesCobro, tipo: 'normales', clases: 'full' }).opcionesPlan,
    [{ planId: 814, nombre: 'Full', precio: 64000 }],
    'normales: elegido Full, el paso Plan ofrece el ilimitado');
eq(pasosSelectorCargaConCobro({ planes: normalesCobro, tipo: 'normales', clases: '7' }).opcionesPlan,
    [], 'normales: una cantidad de clases que no existe no inventa planes');

// Estudiantiles: misma mecanica de clases, con los planes de ese tipo.
const pasosEst = pasosSelectorCargaConCobro({ planes: [cobroEst], tipo: 'estudiantiles' });
eq(pasosEst.mostrarClases, true, 'estudiantiles: muestra el paso "Clases al mes"');
eq(pasosEst.opcionesClases, [{ valor: '8', etiqueta: '8 clases' }],
    'estudiantiles: clases que existen en ese tipo');
eq(pasosSelectorCargaConCobro({ planes: [cobroEst], tipo: 'estudiantiles', clases: '8' }).opcionesPlan,
    [{ planId: 815, nombre: 'Estudiante 8', precio: 32000 }],
    'estudiantiles: filtrado por clases');

// Extendidos: clases -> periodo -> plan.
const tri8 = extendido(cobro8, 3, { id: 821, nombre: 'Plan 8 trimestral', precio_clp: 100000 });
const sem8 = extendido(cobro8, 6, { id: 822, nombre: 'Plan 8 semestral', precio_clp: 190000 });
const anual8 = extendido(cobro8, 12, { id: 823, nombre: 'Plan 8 anual', precio_clp: 360000 });
const tri5 = extendido(cobro5, 3, { id: 824, nombre: 'Plan 5 trimestral', precio_clp: 80000 });
const extendidosCobro = [anual8, tri8, sem8, tri5];
const pasosExt = pasosSelectorCargaConCobro({ planes: extendidosCobro, tipo: 'extendidos' });
eq(pasosExt.mostrarClases, true, 'extendidos: muestra el paso "Clases al mes"');
eq(pasosExt.mostrarPeriodo, true, 'extendidos: muestra el paso "Periodo"');
eq(pasosExt.opcionesClases, [
    { valor: '5', etiqueta: '5 clases' }, { valor: '8', etiqueta: '8 clases' },
], 'extendidos: clases por ciclo que existen (5 y 8)');
eq(pasosExt.opcionesPeriodo, [], 'extendidos: sin clases elegidas no hay periodos');
eq(pasosExt.opcionesPlan, [], 'extendidos: sin clases ni periodo no hay planes');
const pasosExt8 = pasosSelectorCargaConCobro({ planes: extendidosCobro, tipo: 'extendidos', clases: '8' });
eq(pasosExt8.opcionesPeriodo, [
    { valor: '3', etiqueta: '3 meses' },
    { valor: '6', etiqueta: '6 meses' },
    { valor: '12', etiqueta: '12 meses' },
], 'extendidos: periodos de 8 clases, ascendentes (3, 6, 12) y con etiquetaPeriodoPlan');
eq(pasosExt8.opcionesPlan, [], 'extendidos: elegidas las clases, todavia falta el periodo');
eq(pasosSelectorCargaConCobro({
    planes: extendidosCobro, tipo: 'extendidos', clases: '8', periodo: '3',
}).opcionesPlan, [{ planId: 821, nombre: 'Plan 8 trimestral', precio: 100000 }],
'extendidos: 8 clases + 3 meses -> solo el trimestral');
eq(pasosSelectorCargaConCobro({
    planes: extendidosCobro, tipo: 'extendidos', clases: '8', periodo: '6',
}).opcionesPlan, [{ planId: 822, nombre: 'Plan 8 semestral', precio: 190000 }],
'extendidos: 8 clases + 6 meses -> solo el semestral');
eq(pasosSelectorCargaConCobro({
    planes: extendidosCobro, tipo: 'extendidos', clases: '8', periodo: '12',
}).opcionesPlan, [{ planId: 823, nombre: 'Plan 8 anual', precio: 360000 }],
'extendidos: 8 clases + 12 meses -> solo el anual');
eq(pasosSelectorCargaConCobro({
    planes: extendidosCobro, tipo: 'extendidos', clases: '5', periodo: '3',
}).opcionesPlan, [{ planId: 824, nombre: 'Plan 5 trimestral', precio: 80000 }],
'extendidos: 5 clases + 3 meses -> el trimestral de 5 clases');

// Otros (Pase diario, Open Box, Musculacion...): sin paso de clases.
const paseDiario = plan({
    id: 831, nombre: 'Pase diario', genero: null, disciplina_id: 9, creditos: 1, precio_clp: 8000,
});
const openBox = plan({
    id: 832, nombre: 'Open Box', genero: null, disciplina_id: 4,
    es_ilimitado: true, creditos: 0, precio_clp: 20000,
});
const musculacion = plan({
    id: 833, nombre: 'Musculación', genero: null, disciplina_id: 5, creditos: 12, precio_clp: 30000,
});
const otrosCobro = [paseDiario, openBox, musculacion];
const pasosOtros = pasosSelectorCargaConCobro({ planes: otrosCobro, tipo: 'otros' });
eq(pasosOtros.mostrarClases, false, 'otros: NO muestra el paso "Clases al mes"');
eq(pasosOtros.mostrarPeriodo, false, 'otros: no muestra el paso "Periodo"');
eq(pasosOtros.opcionesClases, [], 'otros: sin opciones de clases');
eq(pasosOtros.opcionesPeriodo, [], 'otros: sin opciones de periodo');
eq(pasosOtros.opcionesPlan, [
    { planId: 831, nombre: 'Pase diario', precio: 8000 },
    { planId: 832, nombre: 'Open Box', precio: 20000 },
    { planId: 833, nombre: 'Musculación', precio: 30000 },
], 'otros: el paso Plan lista TODOS los planes del tipo');
eq(pasosSelectorCargaConCobro({
    planes: otrosCobro, tipo: 'otros', clases: '8', periodo: '3',
}).opcionesPlan.map((p) => p.planId), [831, 832, 833],
'otros: ni clases ni periodo filtran sus planes');

// Clave de clases por plan (la usa la ficha para precargar los pasos).
eq(CLAVE_CLASES_FULL, 'full', 'clave de Full');
eq(claveClasesCargaConCobro(cobro8), '8', 'clave de clases de un plan de 8');
eq(claveClasesCargaConCobro(cobroFull), 'full', 'clave de clases de un plan ilimitado');
eq(claveClasesCargaConCobro(null), '0', 'sin plan no hay clases');
eq(pasosSelectorCargaConCobro(), {
    mostrarClases: true, opcionesClases: [], mostrarPeriodo: false,
    opcionesPeriodo: [], opcionesPlan: [],
}, 'sin planes devuelve pasos vacios y seguros');

console.log('\n== 10. "Con cobro" en celular: contrato de fuente de la ficha ==');
const iSelectPlan = fichaSrc.indexOf('data-testid="cargar-cobro-plan"');
const tagSelectPlan = fichaSrc.slice(
    fichaSrc.lastIndexOf('<select', iSelectPlan),
    fichaSrc.indexOf('>', iSelectPlan));
ok(iSelectPlan > 0 && tagSelectPlan.includes('data-testid="cargar-cobro-plan"'),
    'el <select> original de Con cobro conserva data-testid="cargar-cobro-plan"');
ok(tagSelectPlan.includes('max-md:hidden'),
    'el <select> original se oculta en celular (max-md:hidden)');
coincide(tagSelectPlan, /className="w-full px-3 py-2 border border-zinc-700 bg-zinc-800/,
    'el <select> original conserva su clase visual de escritorio');
const iResumenElegido = fichaSrc.indexOf('data-testid="cargar-cobro-resumen-elegido"');
const tagResumenElegido = fichaSrc.slice(
    fichaSrc.lastIndexOf('<div', iResumenElegido),
    fichaSrc.indexOf('>', iResumenElegido));
ok(tagResumenElegido.includes('max-md:hidden'),
    'el resumen original del plan elegido se oculta en celular (max-md:hidden)');
for (const testid of [
    'cargar-cobro-movil', 'cargar-cobro-paso-clases', 'cargar-cobro-paso-periodo',
    'cargar-cobro-paso-plan', 'cargar-cobro-resultado',
]) {
    ok(fichaSrc.includes(`data-testid="${testid}"`), `esta el testid "${testid}" de la tarjeta movil`);
}
const iMovil = fichaSrc.indexOf('data-testid="cargar-cobro-movil"');
const tagMovil = fichaSrc.slice(fichaSrc.lastIndexOf('<div', iMovil), fichaSrc.indexOf('>', iMovil));
ok(tagMovil.includes('md:hidden'), 'la tarjeta movil se muestra solo en celular (md:hidden)');
ok(tagMovil.includes('rounded-2xl border border-zinc-700 bg-zinc-900 p-4'),
    'tarjeta elevada: rounded-2xl border border-zinc-700 bg-zinc-900 p-4');
coincide(fichaSrc, /flex flex-wrap gap-2 max-md:grid max-md:grid-cols-2/,
    'los chips de Tipo de plan siguen en fila en escritorio y pasan a grilla de 2 columnas en celular');
coincide(fichaSrc, /max-md:min-h-\[44px\]/, 'cada chip de tipo mide al menos 44px en celular');
coincide(fichaSrc,
    /const SELECT_PASO_MOVIL = 'h-\[52px\] w-full rounded-xl border border-zinc-700 bg-zinc-800 px-3 text-base/,
    'los pasos usan selects de 52px, rounded-xl, bg-zinc-800, border-zinc-700 y text-base');
eq((fichaSrc.match(/className=\{SELECT_PASO_MOVIL\}/g) || []).length, 3,
    'los tres pasos (clases, periodo y plan) comparten el <select> de 52px');
coincide(fichaSrc, /import \{[\s\S]{0,400}?CheckCircle2[\s\S]{0,400}?\} from 'lucide-react';/,
    'el resultado usa el icono CheckCircle2 de lucide-react');

const bloqueMovil = fichaSrc.slice(iMovil, fichaSrc.indexOf('Valor cobrado (CLP)', iMovil));
ok(bloqueMovil.includes('Cargar plan con cobro'), 'la tarjeta movil tiene titulo "Cargar plan con cobro"');
coincide(bloqueMovil, /text-\[15px\] font-medium/, 'titulo de la tarjeta en text-[15px] font-medium');
for (const rotulo of ['Clases al mes', 'Periodo', 'Plan']) {
    ok(bloqueMovil.includes(rotulo), `paso con etiqueta "${rotulo}"`);
}
for (const id of [
    'cargar-cobro-movil-clases', 'cargar-cobro-movil-periodo', 'cargar-cobro-movil-plan',
]) {
    ok(bloqueMovil.includes(`id="${id}"`) && bloqueMovil.includes(`htmlFor="${id}"`),
        `el <select> #${id} tiene su <label htmlFor> y su id`);
}
eq((bloqueMovil.match(/disabled=\{confirmando\}/g) || []).length, 3,
    'los tres <select> se deshabilitan solo mientras se confirma');
ok(bloqueMovil.includes("onChange={(e) => elegirPlan(e.target.value)}"),
    'el plan elegido en celular pasa por elegirPlan (misma logica de cobro)');
ok(bloqueMovil.includes('Aún no eliges un plan.'), 'estado sin plan: "Aún no eliges un plan."');
ok(bloqueMovil.includes('border-dashed border-zinc-700'), 'sin plan: recuadro punteado');
ok(bloqueMovil.includes('rounded-xl border border-orange-500 bg-orange-500/10'),
    'con plan: recuadro naranja del resultado');
coincide(bloqueMovil, /`\$\{opcion\.nombre\} - \$ \$\{opcion\.precio\.toLocaleString\('es-CL'\)\}`/,
    'opcion del paso Plan: "Nombre - $precio" con formato chileno');
coincide(fichaSrc, /const \[clasesSel, setClasesSel\] = useState\(''\)/,
    'estado local de interfaz: clasesSel');
coincide(fichaSrc, /const \[periodoSel, setPeriodoSel\] = useState\(''\)/,
    'estado local de interfaz: periodoSel');
coincide(fichaSrc, /const elegirClasesMovil = \(valor\) => \{[\s\S]{0,160}?elegirPlan\(''\)[\s\S]{0,120}?setPeriodoSel\(''\)/,
    'al elegir clases se limpian el plan y el periodo');
coincide(fichaSrc, /const elegirPeriodoMovil = \(valor\) => \{[\s\S]{0,160}?elegirPlan\(''\)/,
    'al elegir periodo se limpia el plan');
coincide(fichaSrc, /const cambiarTipoPlan = \(siguienteTipo\) => \{[\s\S]{0,500}?setClasesSel\(''\)[\s\S]{0,120}?setPeriodoSel\(''\)/,
    'al cambiar de tipo se limpian las clases y el periodo de los pasos');

console.log('\n' + (fallos === 0 ? 'TODO OK' : `${fallos} FALLO(S)`));
process.exit(fallos === 0 ? 0 : 1);

