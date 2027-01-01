// Test aislado de "Cargar plan con cobro", descuento por convenio y SolicitarPlan.
//   Ejecutar: node scripts/test-carga-con-cobro.mjs
import { readFileSync } from 'node:fs';
import {
    calcularDescuento, calcularInicioPlan, fechaCortaISO,
    porcentajeExacto, porcentajeMostrado, precioConDescuento,
    planesParaCargaConCobro, suscripcionesFuturas, tuvoSuscripcionReal,
} from '../src/utils/descuentoConvenio.js';

const leer = (rel) => readFileSync(new URL(rel, import.meta.url), 'utf8');
const fichaSrc = leer('../src/components/FichaAlumnoTabs.jsx');
const solicitarSrc = leer('../src/pages/alumno/SolicitarPlan.jsx');
const queriesSrc = leer('../src/hooks/queries.js');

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

console.log('== 1. Descuento y redondeo (60.000 con 50.000 cobrado) ==');
const d = calcularDescuento({ precioLista: 60000, valorCobrado: 50000 });
eq(d.ok, true, 'cobrado <= lista es valido');
eq(d.descuentoClp, 10000, 'descuento en pesos = 10.000');
eq(d.porcentajeExacto, 16.6667, 'porcentaje exacto guardado = 16,6667');
eq(d.porcentajeMostrado, 17, 'porcentaje mostrado redondeado = 17 %');
eq(precioConDescuento(60000, d.porcentajeExacto), 50000, '60.000 con 16,6667 % vuelve a 50.000');
eq(porcentajeExacto(16.66666), 16.6667, 'porcentaje exacto a 4 decimales');
eq(porcentajeMostrado(16.6667), 17, 'mostrar 17 %');
eq(precioConDescuento(999, 50), 500, 'redondeo HALF_UP al peso');
eq(calcularDescuento({ precioLista: 60000, valorCobrado: 70000 }),
    { ok: false, error: 'cobrado_mayor_que_lista' }, 'cobrado > lista se rechaza');
eq(calcularDescuento({ precioLista: 60000, valorCobrado: 0 }).porcentajeMostrado,
    100, 'cortesia (0) = 100 %');

console.log('\n== 2. Planes y suscripciones ==');
const planes = [
    { id: 1, nombre: 'Plan Full', precio_clp: 60000, es_comercial: true, activo: true },
    { id: 2, nombre: 'Plan Full', precio_clp: 60000, es_comercial: true, activo: false },
    { id: 3, nombre: 'Pase de regreso', precio_clp: 20000, es_comercial: false, activo: true },
    { id: 4, nombre: 'Prueba', precio_clp: 1500, es_comercial: true, activo: true },
    { id: 5, nombre: 'Gratis', precio_clp: 0, es_comercial: true, activo: true },
    {
        id: 6, nombre: 'Plan Full semestral', precio_clp: 300000, es_comercial: true,
        activo: true, es_ilimitado: true, creditos: null, periodo_meses: 6,
        plan_referencia_id: 1,
    },
];
eq(planesParaCargaConCobro(planes).map((p) => p.id), [1, 2, 6],
    'incluye comerciales (tambien ocultos y extendidos ilimitados) y excluye no comerciales, Prueba y gratis');
ok(tuvoSuscripcionReal([{ estado: 'pendiente' }, { estado: 'rechazado' }]) === false,
    'pendiente/rechazado no cuentan como plan real');
ok(tuvoSuscripcionReal([{ estado: 'vencido' }]) === true,
    'una suscripcion real (vencida) bloquea las opciones sin cobro');

const HOY = '2026-12-16';
eq(calcularInicioPlan({ suscripciones: [], hoy: HOY }),
    { futura: false, fechaFutura: null, vigenteHasta: null, fechaInicio: HOY },
    'sin plan vigente empieza hoy');
eq(calcularInicioPlan({
    suscripciones: [{
        estado: 'activo', fecha_inicio: '2026-12-01',
        fecha_expiracion: '2026-12-20',
    }],
    hoy: HOY,
}), {
    futura: false, fechaFutura: null, vigenteHasta: '2026-12-20',
    fechaInicio: '2026-12-21',
}, 'con plan vigente empieza el dia siguiente al vencimiento');
eq(calcularInicioPlan({
    suscripciones: [{
        estado: 'activo', fecha_inicio: '2026-12-20',
        fecha_expiracion: '2027-01-20',
    }],
    hoy: HOY,
}).futura, true, 'suscripcion futura existente se reporta');
ok(suscripcionesFuturas([{ estado: 'pendiente', fecha_inicio: '2027-01-01', fecha_expiracion: '2027-02-01' }], HOY).length === 0,
    'una pendiente futura no cuenta como suscripcion futura real');
eq(fechaCortaISO('2026-12-20'), '20-12-2026', 'fecha corta para mostrar');

console.log('\n== 3. FichaAlumnoTabs: pestaña visible y formulario Con cobro ==');
coincide(fichaSrc, /const tabsVisibles = \[\.\.\.TABS, \{ key: 'cargar', label: 'Cargar plan' \}\];/,
    'la pestaña Cargar plan está siempre visible');
coincide(fichaSrc, /modo-cargar-con-cobro/, 'tercera opción Con cobro');
coincide(fichaSrc, /tuvoSuscripcionReal\(props\.suscripciones/,
    'las opciones sin cobro se ocultan si ya tuvo plan real');
coincide(fichaSrc, /if \(tuvoPlanReal\) return <CargarPlanConCobroForm \{\.\.\.props\} \/>;/,
    'alumno con plan previo ve solo Con cobro, sin pestañas internas');
ok(!/modoReal/.test(fichaSrc), 'sin estado modoReal en la ficha');
ok(!/hayPlanConDisciplina/.test(fichaSrc),
    'sin rama de Cargar plan sin cobro para alumno con plan previo');
eq((fichaSrc.match(/data-testid="modo-cargar-normal"/g) || []).length, 1,
    'alumno sin plan previo mantiene la opción Cargar plan');
eq((fichaSrc.match(/data-testid="modo-cargar-extendido"/g) || []).length, 1,
    'alumno sin plan previo mantiene la opción Cargar plan extendido');
eq((fichaSrc.match(/data-testid="modo-cargar-con-cobro"/g) || []).length, 1,
    'alumno sin plan previo mantiene la opción Con cobro');
const inicioPanel = fichaSrc.indexOf('const CargarPlanPanel');
const finPanel = fichaSrc.indexOf('// ── Descuento por convenio', inicioPanel);
const bloquePanel = fichaSrc.slice(inicioPanel, finPanel);
coincide(bloquePanel, /modo === 'normal'[\s\S]{0,300}CargarPlanForm[\s\S]{0,300}modo === 'extendido'[\s\S]{0,300}CargarPlanExtendidoForm[\s\S]{0,300}CargarPlanConCobroForm/,
    'alumno sin plan previo sigue viendo las tres opciones');
coincide(fichaSrc, /data-testid="form-cargar-plan-con-cobro"/, 'formulario Con cobro');
coincide(fichaSrc, /<select[\s\S]{0,250}?data-testid="cargar-cobro-plan"/,
    'selector de plan es un <select>');
coincide(fichaSrc, /precioLista\.toLocaleString/, 'muestra el precio de lista');
coincide(fichaSrc, /data-testid="cargar-cobro-valor"/, 'input valor cobrado');
coincide(fichaSrc, /Descuento: \$\{calc\.descuentoClp\.toLocaleString\('es-CL'\)\} \(\{calc\.porcentajeMostrado\} %\)/,
    'descuento en vivo: Descuento: $X (Y %)');
coincide(fichaSrc, /El descuento vale solo para este cobro\./,
    'el descuento de la carga con cobro vale SOLO para ese cobro');
coincide(fichaSrc, /cargar-cobro-descuento-nota/, 'la nota del descuento tiene testid');
ok(!/cargar-cobro-guardar-descuento/.test(fichaSrc),
    'ya no existe la casilla "Guardar este descuento"');
ok(!/guardar_descuento|guardarDescuento/.test(fichaSrc),
    'la carga con cobro ya no envia guardar_descuento al backend');
coincide(fichaSrc, /data-testid="cargar-cobro-medio"/, 'selector medio de pago');
coincide(fichaSrc, />Transferencia</, 'medio Transferencia');
coincide(fichaSrc, />Efectivo</, 'medio Efectivo');
coincide(fichaSrc, />Otro</, 'medio Otro');
coincide(fichaSrc, /Empieza el \$\{fechaCortaISO\(inicioPlan\.fechaInicio\)\}, al vencer su plan actual/,
    'muestra inicio al vencer el plan actual');
coincide(fichaSrc, /Cargar plan y registrar cobro/, 'botón Cargar plan y registrar cobro');
coincide(fichaSrc, /idempotencia: clave/, 'envía idempotencia al backend');
coincide(fichaSrc, /cargar-cobro-confirmar/, 'confirmación de resumen');
coincide(fichaSrc, /cargar-cobro-resumen/, 'resumen con alumno, plan, cobrado, medio y fechas');
coincide(fichaSrc, /useCargarPlanConCobro/, 'usa la mutación useCargarPlanConCobro');

console.log('\n== 3b. Con cobro: tipos de plan y cortesía ==');
coincide(fichaSrc, /const \[tipoPlan, setTipoPlan\] = useState\('normales'\)/,
    'tipo activo por defecto: Normales');
coincide(fichaSrc, /const tiposDisponibles = gruposPlan\.filter\(\(grupo\) => grupo\.opciones\.length > 0\)/,
    'oculta los tipos sin planes');
for (const tipo of ['normales', 'estudiantiles', 'extendidos', 'otros']) {
    coincide(fichaSrc, new RegExp(`cargar-cobro-tipo-${tipo}`),
        `testid del filtro de tipo ${tipo}`);
}
coincide(fichaSrc, /Tipo de plan/, 'label Tipo de plan');
coincide(fichaSrc, /tiposDisponibles\.map\(\(tipo\) =>/,
    'botones de filtro por tipo sobre el desplegable');
coincide(fichaSrc, /opcionesPlan\.map\(\(opcion\) =>/,
    'el select muestra solo las opciones del tipo activo');
coincide(fichaSrc, /const cambiarTipoPlan = \(siguienteTipo\) => \{[\s\S]{0,450}?setPlanId\(''\)[\s\S]{0,180}?setValorCobrado\(''\)[\s\S]{0,180}?setCortesia\(false\)/,
    'al cambiar de tipo limpia plan, valor y casilla de cortesía');
coincide(fichaSrc, /data-testid="cargar-cobro-cortesia"/, 'casilla Cortesía');
coincide(fichaSrc, /Cortesía \(no se cobra\)/, 'texto de la casilla de cortesía');
coincide(fichaSrc, /El plan se carga con valor \$0 y no se registra ingreso\./,
    'ayuda de la casilla de cortesía');
coincide(fichaSrc, /const descuentoVisible = calc\.ok && calc\.descuentoClp > 0;/,
    'el descuento en vivo se calcula con `calcularDescuento`');
coincide(fichaSrc, /disabled=\{confirmando \|\| cortesia\}/,
    'cortesía deshabilita valor cobrado y medio de pago');
coincide(fichaSrc, /setValorCobrado\('0'\);/, 'cortesía fija el valor cobrado en 0');
coincide(fichaSrc, /cortesía, sin cobro/, 'resumen indica cortesía sin cobro');
coincide(fichaSrc, /Cargar plan como cortesía/, 'botón principal de cortesía');
coincide(fichaSrc, /const alternarCortesia = \(marcada\) => \{[\s\S]{0,320}?setValorCobrado\(planElegido[\s\S]{0,120}?precio_clp/,
    'al desmarcar cortesía vuelve el precio de lista del plan elegido');

console.log('\n== 4. Beneficios: sección Descuento por convenio ==');
coincide(fichaSrc, /DescuentoConvenioSection/, 'componente DescuentoConvenioSection');
coincide(fichaSrc, /Descuento por convenio/, 'título de la sección');
coincide(fichaSrc, /data-testid="descuento-convenio-guardar"/, 'botón Guardar');
coincide(fichaSrc, /data-testid="descuento-convenio-quitar"/, 'botón Quitar');
coincide(fichaSrc, /useActualizarDescuentoConvenio/, 'usa la mutación de convenio');
// 2026-12: el % es solo informativo y se muestra con su vigencia (backend).
coincide(fichaSrc, /Porcentaje informativo/, 'la sección dice que el porcentaje es informativo');
coincide(fichaSrc, /no cambia el precio de las compras/,
    'la sección aclara que no cambia el precio de las compras');
coincide(fichaSrc, /descuento_convenio_vigente_pct/,
    'la línea de vigencia sale de descuento_convenio_vigente_pct');
coincide(fichaSrc, /descuento_convenio_vigente_hasta/,
    'la línea de vigencia muestra hasta cuándo vale');
ok(!/Descuento vigente:/.test(fichaSrc),
    'se fue la línea vieja "Descuento vigente" con el % guardado crudo');
const idxConv = fichaSrc.indexOf('DescuentoConvenioSection');
const idxBenef = fichaSrc.slice(idxConv).search(/<SeccionBeneficios\s+datos=\{panel\?\.datos/);
ok(idxConv >= 0 && idxBenef > 0, 'la sección de convenio va ARRIBA de los regalos');

console.log('\n== 4b. Planes con disciplina: inicio y selectores ==');
const planesDisciplina = [
    { id: 1, nombre: 'CrossFit', genero: 'masculino', disciplina_id: null, activo: true },
    { id: 2, nombre: 'Musculación', genero: null, disciplina_id: 5, activo: true, es_comercial: true, precio_clp: 39000 },
];
const crossfitVigente = [{
    estado: 'activo', plan_id: 1, fecha_inicio: '2026-12-01', fecha_expiracion: '2026-12-20',
}];
eq(calcularInicioPlan({
    suscripciones: crossfitVigente, hoy: HOY,
    plan: planesDisciplina[1], planes: planesDisciplina,
}), {
    futura: false, fechaFutura: null, vigenteHasta: null, fechaInicio: HOY,
}, 'Musculación empieza hoy aunque CrossFit siga vigente');
eq(calcularInicioPlan({
    suscripciones: [{ ...crossfitVigente[0], plan_id: 2 }], hoy: HOY,
    plan: planesDisciplina[1], planes: planesDisciplina,
}), {
    futura: false, fechaFutura: null, vigenteHasta: '2026-12-20', fechaInicio: '2026-12-21',
}, 'misma disciplina sí se encola al día siguiente');
ok(!/<SelectorPlanes/.test(fichaSrc), 'la ficha ya no usa el selector de tarjetas');
coincide(fichaSrc, /agruparPlanesCargaConCobro\(planesCobrables, \{ conPrecio: true \}\)/,
    'Con cobro lista los planes cobrables (incluye extendidos) con precio en el <select>');
coincide(fichaSrc, /planesParaCargaConCobro\(planes\)/,
    'Con cobro mantiene la regla planesParaCargaConCobro');
coincide(fichaSrc, /setValorCobrado\(plan \? String\(Number\(plan\.precio_clp\) \|\| 0\) : ''\)/,
    'elegir plan autocompleta el valor cobrado con el precio de lista');
const planesSrc = leer('../src/pages/admin/Planes.jsx');
coincide(planesSrc, /seccion-otros-planes/, 'Planes.jsx tiene la sección Otros planes');
coincide(planesSrc, /data-testid="plan-disciplina"/, 'Otros planes permite elegir disciplina');

console.log('\n== 5. SolicitarPlan y hooks ==');
coincide(solicitarSrc, /descuento\.descuento_origen === 'convenio'/, 'SolicitarPlan distingue convenio');
coincide(solicitarSrc, /`Descuento \$\{descuento\.descuento_pct\} %`/, 'etiqueta Descuento 17 %');
coincide(solicitarSrc, /line-through/, 'precio de lista tachado');
coincide(solicitarSrc, /precio_final_clp/, 'usa el precio final calculado en backend');
coincide(queriesSrc, /export function useCargarPlanConCobro\(\)/, 'hook useCargarPlanConCobro');
coincide(queriesSrc, /\/api\/v1\/suscripciones\/cargar-con-cobro/, 'POST cargar-con-cobro');
coincide(queriesSrc, /export function useActualizarDescuentoConvenio\(\)/,
    'hook useActualizarDescuentoConvenio');
coincide(queriesSrc, /\/descuento-convenio/, 'PUT descuento-convenio');

if (fallos > 0) {
    console.log(`\n${fallos} fallo(s)`);
    process.exit(1);
}
console.log('\nOK: todo en verde');

