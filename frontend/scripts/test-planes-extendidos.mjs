// Test aislado de "Planes extendidos" (trimestral / semestral / anual):
//   Ejecutar:  node scripts/test-planes-extendidos.mjs
//
//   1. Reglas PURAS de src/utils/planes.js: clases por mes, base elegible,
//      visibilidad (activo/inactivo), resumen del formulario (recargas, duración,
//      equivalente mensual, ahorro) y nombre autogenerado.
//   2. Contrato de FUENTE de Planes.jsx y SolicitarPlan.jsx.
//   3. Hooks de queries.js: endpoints /api/v1/planes-extendidos.
import { readFileSync } from 'node:fs';
import {
    ahorroDelPlan, clasesPorMesDelPlan, duracionExtendidaDias,
    equivalentePorMes, esPlanExtendido, esPlanExtendidoBase, esPlanLargo,
    nombrePlanExtendido, periodoMesesDelPlan, planesBaseParaExtendidos,
    recargasDelPeriodo, resumenPlanExtendido,
} from '../src/utils/planes.js';

const leer = (rel) => readFileSync(new URL(rel, import.meta.url), 'utf8');
const planesSrc = leer('../src/pages/admin/Planes.jsx');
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

const base = {
    id: 10, nombre: 'Plan Mensual', genero: 'masculino', es_comercial: true,
    activo: true, es_ilimitado: false, creditos: 12, precio_clp: 60000,
    duracion_dias: 30, periodo_meses: null,
};
const extendido = {
    id: 20, nombre: 'Plan Mensual trimestral', genero: null, es_comercial: true,
    activo: true, es_ilimitado: false, creditos: 12, precio_clp: 150000,
    duracion_dias: 90, periodo_meses: 3, plan_referencia_id: 10,
};

console.log('== 1. Reglas puras ==');
eq(clasesPorMesDelPlan(base), 12, 'mensual de 30 días: créditos = clases por mes');
eq(clasesPorMesDelPlan({ ...base, creditos: 30, duracion_dias: 90 }), 10,
    'plan base de 90 días con 30 créditos = 10 clases por mes');
eq(clasesPorMesDelPlan(extendido), 12, 'extendido: creditos ya son clases por ciclo');
eq(clasesPorMesDelPlan({ ...base, es_ilimitado: true }), 0, 'ilimitado -> 0');
eq(periodoMesesDelPlan(extendido), 3, 'periodo_meses = 3');
eq(periodoMesesDelPlan(base), null, 'plan normal sin periodo');
eq(duracionExtendidaDias(6), 180, 'semestral = 180 días');
eq(recargasDelPeriodo(3), 2, 'trimestral = 2 recargas');
eq(recargasDelPeriodo(12), 11, 'anual = 11 recargas');
eq(equivalentePorMes(150000, 3), 50000, '150.000 / 3 = 50.000 por mes');
eq(nombrePlanExtendido('Plan Mensual', 12), 'Plan Mensual anual',
    'nombre autogenerado <base> anual');

console.log('\n== 2. Base elegible y visibilidad ==');
eq(planesBaseParaExtendidos([
    base, extendido, { ...base, id: 11, es_ilimitado: true },
    { ...base, id: 12, creditos: 0 }, { ...base, id: 13, activo: false },
    { ...base, id: 14, precio_clp: 0 },
]).map((p) => p.id), [10], 'sólo planes activos, con clases, precio y sin periodo');
ok(esPlanExtendido(extendido), 'extendido activo -> visible para el alumno');
ok(!esPlanExtendido({ ...extendido, activo: false }), 'desactivado -> invisible');
ok(esPlanExtendidoBase({ ...extendido, activo: false }),
    'el admin sí lista el extendido desactivado');
ok(!esPlanExtendido({ ...extendido, genero: 'femenino' }), 'con género -> no');
ok(!esPlanExtendido({ ...extendido, periodo_meses: null }),
    'plan legado sin periodo_meses -> no es extendido nuevo');
ok(esPlanLargo === esPlanExtendido, 'esPlanLargo es el alias de esPlanExtendido');

console.log('\n== 3. Resumen en vivo y ahorro ==');
const resumen = resumenPlanExtendido({ base, periodoMeses: 3, precioTotal: '150000' });
eq(resumen.clasesPorCiclo, 12, 'clases por ciclo = plan base');
eq(resumen.recargas, 2, 'recargas = 2');
eq(resumen.duracionDias, 90, 'duración = 90 días');
eq(resumen.porMes, 50000, 'equivalente mensual');
eq(resumen.ahorro.ahorro, 30000, 'ahorro vs 3 meses sueltos (180.000 - 150.000)');
eq(resumen.ahorro.pct, 17, 'porcentaje de ahorro');
const sinPrecio = resumenPlanExtendido({ base, periodoMeses: 12, precioTotal: '' });
eq(sinPrecio.precioTotal, null, 'sin precio: no inventa precio');
eq(sinPrecio.porMes, null, 'sin precio: sin equivalente mensual');
eq(sinPrecio.ahorro, null, 'sin precio: sin ahorro');
eq(ahorroDelPlan({ ...extendido, precio_clp: 180000 }, base), null,
    'ahorro 0 -> null');
eq(ahorroDelPlan({ ...extendido, precio_clp: 190000 }, base), null,
    'sobreprecio -> null');

console.log('\n== 4. Planes.jsx: formulario nuevo y lista ==');
coincide(planesSrc, /Crear planes extendidos/, 'botón "Crear planes extendidos"');
coincide(planesSrc, /data-testid="ext-plan-base"/, 'selector Plan base');
coincide(planesSrc, /planesBase\.map\(\(b\) =>[\s\S]{0,200}?clases por mes/,
    'opción del plan base muestra "Nombre - N clases por mes"');
coincide(planesSrc, /PERIODOS_EXTENDIDOS\.map/, 'selector de Periodo 3/6/12');
coincide(planesSrc, /Precio total del periodo \(CLP\)/, 'campo precio total');
coincide(planesSrc, /resumenExtendido\.clasesPorCiclo/, 'resumen usa clases por ciclo');
coincide(planesSrc, /resumenExtendido\.recargas/, 'resumen usa cantidad de recargas');
coincide(planesSrc, /resumenExtendido\.duracionDias/, 'resumen usa duración en días');
coincide(planesSrc, /resumenExtendido\.porMes/, 'resumen usa equivalente mensual');
coincide(planesSrc, /resumenExtendido\.ahorro/, 'resumen usa ahorro informativo');
coincide(planesSrc, /useCrearPlanExtendido/, 'usa la mutación de creación');
coincide(planesSrc, /useEditarPrecioPlanExtendido/, 'usa la mutación de editar precio');
coincide(planesSrc, /useActivarPlanExtendido/, 'usa la mutación de activar/desactivar');
coincide(planesSrc, /Editar precio/, 'lista: acción "Editar precio"');
coincide(planesSrc, /Desactivar/, 'lista: acción "Desactivar"');
coincide(planesSrc, /'Activar'/, 'lista: acción "Activar"');
coincide(planesSrc, /max-h-\[90vh\] overflow-y-auto/, 'modal scrolleable en teléfono');
coincide(planesSrc, /flex-col[\s\S]{0,120}sm:flex-row/, 'filas apiladas en móvil');
ok(!/TARJETA_LARGA/.test(planesSrc), 'sin la tarjeta vieja "Larga duración"');
ok(!/<option value="">Unisex \(sin género\)<\/option>/.test(planesSrc),
    'sin la opción unisex del formulario viejo');
ok(!/planReferenciaId|comparables/.test(planesSrc),
    'sin el selector viejo de comparación manual');
ok(!/[\u{1F300}-\u{1FAFF}]/u.test(planesSrc), 'sin emojis agregados al panel');

console.log('\n== 5. SolicitarPlan.jsx: sección automática ==');
coincide(solicitarSrc, /planes\.filter\(esPlanLargo\)/,
    'los extendidos activos salen automáticamente');
coincide(solicitarSrc, /\)\.filter\(\(p\) => !esPlanLargo\(p\) && Boolean\(p\.genero\)\)/,
    'no se mezclan con regulares/estudiantes (y los legados unisex no se filtran)');
coincide(solicitarSrc, /data-testid="planes-extendidos"/, 'sección propia');
coincide(solicitarSrc, /clases por mes durante[\s\S]{0,80}?meses - pago único/,
    'detalle "N clases por mes durante M meses - pago único"');
coincide(solicitarSrc, /badge-ahorro-extendido-\$\{plan\.id\}/, 'badge de ahorro');
coincide(solicitarSrc, /ahorroDelPlan\(plan, baseExtendido\)/,
    'ahorro calculado contra el plan base');
coincide(solicitarSrc, /Recarga automática cada 30 días/, 'texto de recarga');

console.log('\n== 6. queries.js: hooks de planes extendidos ==');
coincide(queriesSrc, /export function useCrearPlanExtendido\(\)/, 'hook de creación');
coincide(queriesSrc, /api\.post\('\/api\/v1\/planes-extendidos'/, 'POST /api/v1/planes-extendidos');
coincide(queriesSrc, /export function useEditarPrecioPlanExtendido\(\)/, 'hook de editar precio');
coincide(queriesSrc, /api\.put\(`\/api\/v1\/planes-extendidos\/\$\{id\}`, \{ precio_clp \}\)/,
    'PUT solo precio');
coincide(queriesSrc, /export function useActivarPlanExtendido\(\)/, 'hook de activar/desactivar');
coincide(queriesSrc, /api\.put\(`\/api\/v1\/planes-extendidos\/\$\{id\}\/activo`/,
    'PUT activar/desactivar');

console.log('\n' + (fallos === 0 ? 'TODO OK' : `${fallos} FALLO(S)`));
process.exit(fallos === 0 ? 0 : 1);

