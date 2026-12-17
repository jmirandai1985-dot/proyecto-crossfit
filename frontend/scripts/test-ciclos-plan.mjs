// Test aislado de las etapas (ciclos) de un plan EXTENDIDO en el Inicio del alumno.
//   Ejecutar:  node scripts/test-ciclos-plan.mjs   (npm run test:ciclos-plan)
//
// `src/utils/ciclosPlan.js` decide, sin React ni red:
//   · si la membresía es de un plan extendido (trimestral 3 / semestral 6 / anual 12);
//   · el ciclo actual = periodo_meses - recargas_pendientes;
//   · los días de calendario de CHILE hasta proxima_recarga (o fecha_vencimiento en el
//     último ciclo);
//   · las etapas a pintar (anterior / actual / siguiente) y su aria-label.
// Cubre trimestral ciclo 1, 2 y 3, semestral/anual, plan normal, ilimitado, sin
// suscripción y datos faltantes (no inventa fechas).
import { readFileSync } from 'node:fs';
import {
    cicloActual, diasHastaFechaChile, esPlanExtendido, esPlanFull, etapasDelPlan,
    fechaLargaChile, nombreTipoPlan, totalCiclos,
} from '../src/utils/ciclosPlan.js';

let fallos = 0;
const eq = (obtenido, esperado, msg) => {
    const a = JSON.stringify(obtenido);
    const b = JSON.stringify(esperado);
    if (a === b) {
        console.log('  PASS  ' + msg);
    } else {
        fallos++;
        console.log(`  FAIL  ${msg}  (esperado: ${b} · obtenido: ${a})`);
    }
};
const ok = (cond, msg) => eq(Boolean(cond), true, msg);

const HOY = '2026-12-16';
const FECHA_VENCE = '2027-02-18T23:59:59-03:00';
const PLAN_TRIMESTRAL = {
    activa: true,
    es_ilimitado: false,
    periodo_meses: 3,
    plan_nombre: 'Plan Mensual trimestral',
    clases_disponibles: 12,
    clases_totales: 12,
    fecha_vencimiento: FECHA_VENCE,
};
const trimestral = (extra = {}) => ({
    ...PLAN_TRIMESTRAL,
    recargas_pendientes: 2,
    proxima_recarga: '2027-01-15T00:00:00-03:00',
    ...extra,
});

console.log('== 1. Plan extendido, total de ciclos y ciclo actual ==');
ok(esPlanExtendido(trimestral()), 'trimestral activo es plan extendido');
ok(!esPlanExtendido({ ...PLAN_TRIMESTRAL, periodo_meses: null, recargas_pendientes: null }), 'plan normal no es extendido');
ok(!esPlanExtendido({ ...PLAN_TRIMESTRAL, es_ilimitado: true }), 'plan ilimitado no es extendido');
ok(!esPlanExtendido({ ...PLAN_TRIMESTRAL, activa: false }), 'sin suscripción activa no es extendido');
ok(!esPlanExtendido(null), 'membresía nula no es extendida');
eq(totalCiclos(trimestral()), 3, 'trimestral -> 3 ciclos');
eq(totalCiclos(trimestral({ periodo_meses: 6 })), 6, 'semestral -> 6 ciclos');
eq(totalCiclos(trimestral({ periodo_meses: 12 })), 12, 'anual -> 12 ciclos');
eq(totalCiclos({ periodo_meses: null }), 0, 'plan normal -> 0 ciclos');
eq(totalCiclos(null), 0, 'sin datos -> 0 ciclos');
eq(cicloActual(trimestral({ recargas_pendientes: 2 })), 1, 'trimestral con 2 pendientes -> ciclo 1');
eq(cicloActual(trimestral({ recargas_pendientes: 1 })), 2, 'trimestral con 1 pendiente -> ciclo 2');
eq(cicloActual(trimestral({ recargas_pendientes: 0 })), 3, 'trimestral sin pendientes -> ciclo 3');
eq(cicloActual(trimestral({ recargas_pendientes: null })), 3,
    'sin recargas_pendientes se asume 0 -> último ciclo');
eq(cicloActual(trimestral({ recargas_pendientes: 9 })), 1, 'pendientes de más -> acotado a ciclo 1');
eq(cicloActual({ periodo_meses: null }), 0, 'plan normal -> ciclo 0');
eq(nombreTipoPlan(3), 'Plan trimestral', 'tipo trimestral');
eq(nombreTipoPlan(6), 'Plan semestral', 'tipo semestral');
eq(nombreTipoPlan(12), 'Plan anual', 'tipo anual');
eq(nombreTipoPlan(null), '', 'sin periodo -> sin nombre');

console.log('\n== 2. Días de calendario de Chile hasta una fecha ==');
eq(diasHastaFechaChile('2026-12-16', '2026-12-20T00:00:00-03:00'), 4,
    '16 dic -> 20 dic (00:00 Chile) = 4 días (ejemplo aprobado)');
eq(diasHastaFechaChile('2026-12-16', '2026-12-20T03:00:00Z'), 4,
    '20 dic 00:00 Chile (03:00Z) = 4 días');
eq(diasHastaFechaChile('2026-12-16', '2026-12-17T02:00:00Z'), 0,
    '17 dic 02:00Z es 16 dic 23:00 en Chile -> 0 días (manda el día chileno)');
eq(diasHastaFechaChile('2026-12-16', '2026-12-20'), 4,
    'fecha sola (YYYY-MM-DD) se ancla a mediodía y no se corre');
eq(diasHastaFechaChile('2026-12-16', '2027-01-15T00:00:00-03:00'), 30,
    '16 dic -> 15 ene = 30 días');
eq(diasHastaFechaChile('2026-12-16', '2026-12-16T23:59:59-03:00'), 0,
    'vence hoy -> 0 días');
eq(diasHastaFechaChile('2026-12-16', null), null, 'sin fecha -> null');
eq(diasHastaFechaChile('2026-12-16', 'no-es-fecha'), null, 'fecha inválida -> null');

console.log('\n== 3. Trimestral: ciclo 1, 2 (ejemplo) y 3 ==');
const e1 = etapasDelPlan(trimestral(), HOY);
eq(e1.map((e) => e.tipo), ['actual', 'siguiente'], 'ciclo 1: sin anterior, actual y siguiente');
eq(e1[0], {
    tipo: 'actual', numero: 1, clases: 12, texto: 'Vence en 30 días', dias: 30,
    ariaLabel: 'Ciclo 1, 12 clases, vence en 30 días',
}, 'ciclo 1: 12 clases y vence en 30 días (hasta la próxima recarga)');
eq(e1[1], {
    tipo: 'siguiente', numero: 2, clases: 12, texto: 'Empieza el 15 de ene',
    ariaLabel: 'Ciclo 2, 12 clases, empieza el 15 de ene',
}, 'ciclo siguiente: +12 clases y empieza el 15 de ene');

const e2 = etapasDelPlan(trimestral({
    recargas_pendientes: 1, proxima_recarga: '2026-12-20T00:00:00-03:00',
}), HOY);
eq(e2.map((e) => e.tipo), ['anterior', 'actual', 'siguiente'],
    'ciclo 2: anterior, actual y siguiente');
eq(e2[0], {
    tipo: 'anterior', numero: 1, clases: null, texto: 'Completado',
    ariaLabel: 'Ciclo 1, completado',
}, 'ciclo anterior: "Ciclo 1" y "Completado"');
eq(e2[1], {
    tipo: 'actual', numero: 2, clases: 12, texto: 'Vence en 4 días', dias: 4,
    ariaLabel: 'Ciclo 2, 12 clases, vence en 4 días',
}, 'ejemplo aprobado: ciclo 2 de 3, vence en 4 días');
eq(e2[2], {
    tipo: 'siguiente', numero: 3, clases: 12, texto: 'Empieza el 20 de dic',
    ariaLabel: 'Ciclo 3, 12 clases, empieza el 20 de dic',
}, 'ciclo siguiente: empieza el 20 de dic');

const e3 = etapasDelPlan(trimestral({
    recargas_pendientes: 0,
    proxima_recarga: null,
    fecha_vencimiento: '2027-01-19T23:59:59-03:00',
}), HOY);
eq(e3.map((e) => e.tipo), ['anterior', 'actual'], 'ciclo 3 (último): anterior y actual, sin siguiente');
eq(e3[0].numero, 2, 'último ciclo: el anterior es el ciclo 2');
eq(e3[1], {
    tipo: 'actual', numero: 3, clases: 12, texto: 'Vence en 34 días', dias: 34,
    ariaLabel: 'Ciclo 3, 12 clases, vence en 34 días',
}, 'último ciclo: usa los días hasta fecha_vencimiento');

console.log('\n== 4. Semestral y anual (más de 3 ciclos: sólo anterior, actual y siguiente) ==');
const semestral = {
    ...PLAN_TRIMESTRAL, periodo_meses: 6, recargas_pendientes: 3,
    proxima_recarga: '2026-12-20T00:00:00-03:00',
};
eq(totalCiclos(semestral), 6, 'semestral -> 6 ciclos');
eq(cicloActual(semestral), 3, 'semestral con 3 pendientes -> ciclo 3');
const esem = etapasDelPlan(semestral, HOY);
eq(esem.map((e) => e.tipo), ['anterior', 'actual', 'siguiente'], 'semestral: 3 etapas como máximo');
eq(esem.map((e) => e.numero), [2, 3, 4], 'semestral: ciclos 2, 3 y 4');
const anual = {
    ...PLAN_TRIMESTRAL, periodo_meses: 12, recargas_pendientes: 5,
    proxima_recarga: '2026-12-20T00:00:00-03:00',
};
eq(cicloActual(anual), 7, 'anual con 5 pendientes -> ciclo 7 de 12');
eq(etapasDelPlan(anual, HOY).map((e) => e.numero), [6, 7, 8],
    'anual: anterior, actual y siguiente (sólo 3)');

console.log('\n== 5. Plan normal, ilimitado y sin suscripción: sin etapas ==');
const normal = {
    ...PLAN_TRIMESTRAL, periodo_meses: null, recargas_pendientes: null, proxima_recarga: null,
};
ok(!esPlanExtendido(normal), 'plan normal no es extendido');
eq(etapasDelPlan(normal, HOY), [], 'plan normal -> sin etapas');
eq(etapasDelPlan({ ...PLAN_TRIMESTRAL, es_ilimitado: true }, HOY), [],
    'plan ilimitado -> sin etapas');
eq(etapasDelPlan({ ...PLAN_TRIMESTRAL, activa: false }, HOY), [],
    'sin suscripción -> sin etapas');
eq(etapasDelPlan(null, HOY), [], 'membresía nula -> sin etapas');

console.log('\n== 6. Datos faltantes: sólo la etapa actual y sin inventar fechas ==');
const sinPendientes = trimestral({ recargas_pendientes: null, proxima_recarga: null });
ok(esPlanExtendido(sinPendientes), 'periodo_meses presente igual es extendido');
const eSinPend = etapasDelPlan(sinPendientes, HOY);
eq(eSinPend.length, 1, 'recargas_pendientes null -> sólo la etapa actual');
eq(eSinPend[0].tipo, 'actual', 'la única etapa es la actual');
eq(eSinPend[0].numero, 3, 'ciclo actual asumido (sin pendientes) = 3');
eq(eSinPend[0].texto, '', 'sin recargas_pendientes no inventa fecha');
eq(eSinPend[0].ariaLabel, 'Ciclo 3, 12 clases', 'aria-label sin fecha inventada');

const sinProxima = trimestral({ recargas_pendientes: 1, proxima_recarga: null });
const eSinProx = etapasDelPlan(sinProxima, HOY);
eq(eSinProx.length, 1, 'proxima_recarga null con recarga pendiente -> sólo la actual');
eq(eSinProx[0].numero, 2, 'el ciclo actual se mantiene (2)');
eq(eSinProx[0].texto, '', 'no inventa "Vence en"');
eq(eSinProx[0].ariaLabel, 'Ciclo 2, 12 clases', 'aria-label sin fecha');

const sinVence = trimestral({
    recargas_pendientes: 0, proxima_recarga: null, fecha_vencimiento: null,
});
const eSinVence = etapasDelPlan(sinVence, HOY);
eq(eSinVence.map((e) => e.tipo), ['anterior', 'actual'],
    'último ciclo sin fecha_vencimiento conserva anterior y actual');
eq(eSinVence[1].texto, '', 'último ciclo sin fecha -> sin texto de vencimiento');
eq(eSinVence[1].dias, null, 'sin fecha -> dias null');

const sinClases = trimestral({ clases_disponibles: null, clases_totales: null });
const eSinClases = etapasDelPlan(sinClases, HOY);
eq(eSinClases.find((e) => e.tipo === 'actual').clases, null, 'clases_disponibles null -> clases null');
eq(eSinClases.find((e) => e.tipo === 'actual').ariaLabel, 'Ciclo 1, vence en 30 días',
    'sin clases el aria-label no inventa un número');
eq(eSinClases.find((e) => e.tipo === 'siguiente').clases, null,
    'clases_totales null -> siguiente sin número');

console.log('\n== 6b. Especiales con 3/4/5 clases y Full (solo vencimiento) ==');
for (const clases of [3, 4, 5]) {
    const m = trimestral({ clases_totales: clases, clases_disponibles: clases });
    const etapas = etapasDelPlan(m, HOY);
    eq(etapas.find((e) => e.tipo === 'actual').clases, clases,
        `plan especial: ciclo actual con ${clases} clases`);
    eq(etapas.find((e) => e.tipo === 'siguiente').clases, clases,
        `plan especial: ciclo siguiente con ${clases} clases`);
    ok(esPlanExtendido(m), `plan especial con ${clases} clases es extendido`);
}
const full = {
    ...PLAN_TRIMESTRAL, es_ilimitado: true, clases_disponibles: null,
    clases_totales: null, recargas_pendientes: null, proxima_recarga: null,
};
ok(esPlanFull(full), 'Full (periodo extendido + ilimitado) es plan Full');
ok(!esPlanFull(trimestral()), 'un extendido con cupo no es Full');
ok(!esPlanExtendido(full), 'Full no entra en las etapas con recargas');
eq(etapasDelPlan(full, HOY), [], 'Full no muestra etapas de recarga');
const ETAPAS_FULL = readFileSync(
    new URL('../src/components/alumno/EtapasPlan.jsx', import.meta.url), 'utf8');
ok(ETAPAS_FULL.includes('esPlanFull(membresia)') && ETAPAS_FULL.includes('{!full && ('),
    'EtapasPlan reconoce Full y no pinta etapas de recarga');
ok(ETAPAS_FULL.includes('Clases ilimitadas, sin recargas') === false
    && !ETAPAS_FULL.includes('ciclos-full'),
    'en Full no hay bloques extra: sólo el encabezado con el vencimiento');

console.log('\n== 7. Fechas legibles de Chile ==');
eq(fechaLargaChile('2027-01-19T23:59:59-03:00'), '19 de enero', '"19 de enero" (encabezado)');
eq(fechaLargaChile('2027-01-19'), '19 de enero', 'fecha sola anclada a mediodía');
eq(fechaLargaChile(null), '', 'sin fecha -> vacío');

console.log('\n== 8. Fuente: tarjeta, pantalla y estilos ==');
const leer = (rel) => readFileSync(new URL(rel, import.meta.url), 'utf8');
const UTIL = leer('../src/utils/ciclosPlan.js');
const ETAPAS = leer('../src/components/alumno/EtapasPlan.jsx');
const INICIO = leer('../src/pages/alumno/InicioMobile.jsx');
const CSS = leer('../src/pages/alumno/inicioMobile.css');
ok(UTIL.includes('diasEntre(') && UTIL.includes('toChileFechaStr('),
    'el util reutiliza los helpers de fecha existentes (Chile)');
ok(ETAPAS.includes('esPlanExtendido(membresia)') && ETAPAS.includes('etapasDelPlan(membresia, hoy)'),
    'EtapasPlan usa las reglas puras');
ok(ETAPAS.includes('aria-label={etapa.ariaLabel}'), 'cada etapa lleva su aria-label');
ok(ETAPAS.includes('nombreTipoPlan(membresia.periodo_meses)')
    && ETAPAS.includes('fechaLargaChile(membresia.fecha_vencimiento)'),
    'el encabezado muestra el tipo de plan y "Vence el ..."');
ok(ETAPAS.includes('total > 3') && ETAPAS.includes('Ciclo ${actual} de ${total}'),
    'semestral/anual muestran "Ciclo N de M" en el encabezado');
ok(ETAPAS.includes('ciclo-check') && ETAPAS.includes('CHECK_PATH'), 'ciclo anterior usa el check');
ok(INICIO.includes("import EtapasPlan from '../../components/alumno/EtapasPlan'")
    && INICIO.includes('const planExtendido = activa && esPlanExtendido(membresia)'),
    'InicioMobile monta la tarjeta sólo con plan extendido activo');
ok(INICIO.includes('{planExtendido && <EtapasPlan membresia={membresia} hoy={hoy} />}'),
    'la tarjeta se renderiza con la membresía y el día chileno');
ok(INICIO.includes('const planFull = activa && esPlanFull(membresia)')
    && INICIO.includes('{planFull && <EtapasPlan membresia={membresia} hoy={hoy} />}'),
    'InicioMobile monta la tarjeta también para Full (sólo vencimiento)');
ok(INICIO.indexOf('className="plan-discos"') < INICIO.indexOf('<EtapasPlan')
    && INICIO.indexOf('<EtapasPlan') < INICIO.indexOf('plan-grid ${planExtendido'),
    'EtapasPlan va entre la barra de discos y la fila de cuadros');
ok(INICIO.includes('{!planExtendido && (') && INICIO.includes('Del plan'),
    'el cuadro "Del plan" se oculta en extendidos y sigue en planes normales');
ok(INICIO.includes("planExtendido ? 'plan-grid-2 plan-grid-top' : 'plan-grid-3'"),
    'en extendidos la fila superior queda con dos cuadros');
ok(CSS.includes('.ub-inicio .ciclo-actual') && /\.ub-inicio \.ciclo-actual\s*\{[^}]*solid #f97316/.test(CSS),
    'ciclo actual con borde naranja #f97316 sólido');
ok(/\.ub-inicio \.ciclo-siguiente\s*\{[^}]*dashed #f97316/.test(CSS),
    'ciclo siguiente con borde naranja #f97316 punteado');
ok(/\.ub-inicio \.ciclo-vence\s*\{[^}]*color:\s*#f97316/.test(CSS),
    '"Vence en X días" en naranja');
ok(!/[\u{1F300}-\u{1FAFF}]/u.test(ETAPAS), 'sin emojis en la tarjeta');

console.log('\n' + (fallos === 0 ? 'TODO OK' : `${fallos} FALLO(S)`));
process.exit(fallos === 0 ? 0 : 1);


