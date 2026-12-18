// Test aislado de "Cargar plan extendido" (carga manual de un alumno migrado):
//   Ejecutar:  node scripts/test-cargar-plan-extendido.mjs
//
//   1. Regla PURA `calcularCargaManualExtendida` (paridad con
//      backend/app/utils/planes.py: mismos casos y números).
//   2. Contrato de FUENTE de FichaAlumnoTabs.jsx: opción aparte "Cargar plan
//      extendido", campos (plan base, periodo, fecha de término), SIN campo de
//      clases, textos fijos y vista previa.
//   3. Planes.jsx: los extendidos ocultos se ven como "Sin publicar".
//   4. queries.js: hook useCargarPlanExtendido -> POST cargar-extendido.
import { readFileSync } from 'node:fs';
import {
    OPCIONES_ESPECIALES_MIGRACION, calcularCargaManualExtendida,
    clasesEspecialesDeSeleccion, esPlanEspecialMigracion,
    esSeleccionEspecial, nombrePlanEspecialMigracion, normalizarClasesEspeciales,
} from '../src/utils/planes.js';

const leer = (rel) => readFileSync(new URL(rel, import.meta.url), 'utf8');
const fichaSrc = leer('../src/components/FichaAlumnoTabs.jsx');
const planesSrc = leer('../src/pages/admin/Planes.jsx');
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

console.log('== 1. Regla pura: ciclos hacia atrás desde el término ==');
eq(calcularCargaManualExtendida({
    periodoMeses: 3, fechaTermino: '2027-03-01', hoy: '2026-12-16',
}), {
    ok: true, inicioCalculado: '2026-12-01', proximaRecarga: '2026-12-31',
    recargasPendientes: 2,
}, 'caso de referencia (3 meses, término 01/03/2027, hoy 16/12/2026)');

eq(calcularCargaManualExtendida({
    periodoMeses: 3, fechaTermino: '2027-03-01', hoy: '2027-02-01',
}), {
    ok: true, inicioCalculado: '2026-12-01', proximaRecarga: null,
    recargasPendientes: 0,
}, 'último ciclo: sin próxima recarga ni pendientes');

eq(calcularCargaManualExtendida({
    periodoMeses: 3, fechaTermino: '2027-03-01', hoy: '2026-12-31',
}), {
    ok: true, inicioCalculado: '2026-12-01', proximaRecarga: '2027-01-30',
    recargasPendientes: 1,
}, 'hoy exactamente en un límite: salta al siguiente');

eq(calcularCargaManualExtendida({
    periodoMeses: 3, fechaTermino: '2026-12-16', hoy: '2026-12-16',
}), {
    ok: true, inicioCalculado: '2026-09-17', proximaRecarga: null,
    recargasPendientes: 0,
}, 'término hoy: válido y último ciclo');

eq(calcularCargaManualExtendida({
    periodoMeses: 3, fechaTermino: '2027-03-16', hoy: '2026-12-16',
}), {
    ok: true, inicioCalculado: '2026-12-16', proximaRecarga: '2027-01-15',
    recargasPendientes: 2,
}, '90 días exactos (máximo del trimestral) es válido');

eq(calcularCargaManualExtendida({
    periodoMeses: 3, fechaTermino: '2026-12-15', hoy: '2026-12-16',
}), { ok: false, error: 'fecha_pasada' }, 'término anterior a hoy -> error');

eq(calcularCargaManualExtendida({
    periodoMeses: 3, fechaTermino: '2027-03-17', hoy: '2026-12-16',
}), { ok: false, error: 'fecha_lejana' }, 'término a más de 90 días -> error');

eq(calcularCargaManualExtendida({
    periodoMeses: 6, fechaTermino: '2026-07-15', hoy: '2026-01-20',
}), {
    ok: true, inicioCalculado: '2026-01-16', proximaRecarga: '2026-02-15',
    recargasPendientes: 5,
}, 'semestral: 6 meses -> 5 recargas');

eq(calcularCargaManualExtendida({
    periodoMeses: 6, fechaTermino: '2026-07-15', hoy: '2026-03-20',
}), {
    ok: true, inicioCalculado: '2026-01-16', proximaRecarga: '2026-04-16',
    recargasPendientes: 3,
}, 'semestral cruzando cambio de horario de Chile (mismas fechas)');

eq(calcularCargaManualExtendida({
    periodoMeses: 12, fechaTermino: '2027-12-11', hoy: '2026-12-16',
}), {
    ok: true, inicioCalculado: '2026-12-16', proximaRecarga: '2027-01-15',
    recargasPendientes: 11,
}, 'anual: 12 meses -> 11 recargas (360 días exactos)');

eq(calcularCargaManualExtendida({
    periodoMeses: 2, fechaTermino: '2027-03-01', hoy: '2026-12-16',
}), { ok: false, error: 'periodo_invalido' }, 'periodo inválido -> error');

console.log('\n== 2. FichaAlumnoTabs.jsx: opción aparte y campos ==');
coincide(fichaSrc, /modo-cargar-extendido/, 'selector de modo con "Cargar plan extendido"');
coincide(fichaSrc, /Cargar plan extendido/, 'texto de la opción aparte');
coincide(fichaSrc, /data-testid="cargar-extendido-plan-base"/, 'selector de plan base');
coincide(fichaSrc, /planesBaseParaExtendidos\(planes\)/,
    'plan base: activos, comerciales, con precio, con clases o ilimitados');
coincide(fichaSrc, /planEsIlimitado\(baseElegida\)/,
    'Cargar plan extendido acepta un plan base ILIMITADO');
coincide(fichaSrc, /baseEsIlimitada/, 'marca la base elegida como ilimitada');
coincide(fichaSrc, /esFull = \(esEspecial && seleccionEspecialFull\(planBaseId\)\)[\s\S]{0,120}?baseEsIlimitada/,
    'un base ilimitado se trata como Full (sin recargas)');
coincide(fichaSrc, /'clases ilimitadas'/, 'opción del base ilimitado dice "clases ilimitadas"');
coincide(fichaSrc, /sinRecargas: esFull/, 'preview de un base ilimitado sin recargas');
coincide(fichaSrc, /data-testid="cargar-extendido-periodo"/, 'selector de periodo');
coincide(fichaSrc, /PERIODOS_EXTENDIDOS\.map/, 'periodos trimestral/semestral/anual');
coincide(fichaSrc, /data-testid="cargar-extendido-fecha"/, 'fecha de término obligatoria');
coincide(fichaSrc, /Clases por ciclo: \$\{clasesPorCiclo\} \(ciclo completo\)/,
    'texto fijo "Clases por ciclo: N (ciclo completo)"');
coincide(fichaSrc, /Recarga cada 30 días/, 'texto fijo "Recarga cada 30 días"');
coincide(fichaSrc, /Próxima recarga: \$\{proximaTxt\} - recargas pendientes: \$\{preview\.recargasPendientes\}/,
    'vista previa "Próxima recarga: dd/mm/aaaa - recargas pendientes: n"');
coincide(fichaSrc, /useCargarPlanExtendido/, 'usa la mutación useCargarPlanExtendido');
coincide(fichaSrc, /CargarPlanPanel/, 'la pestaña usa el selector de modo (normal/extendido)');
coincide(fichaSrc, /No se pudo cargar el plan extendido/, 'muestra errores del backend de forma clara');
const inicioExt = fichaSrc.indexOf('const CargarPlanExtendidoForm');
const finExt = fichaSrc.indexOf('const CargarPlanPanel');
const bloqueExt = (inicioExt >= 0 && finExt > inicioExt) ? fichaSrc.slice(inicioExt, finExt) : '';
ok(!/cargar-plan-clases/.test(bloqueExt), 'el formulario extendido NO tiene campo de clases');
ok(!/Clases que le quedan/.test(bloqueExt), 'el formulario extendido NO pide "clases que le quedan"');
ok(inicioExt >= 0 && finExt > inicioExt, 'se encuentra el componente CargarPlanExtendidoForm');
// El formulario normal sigue intacto.
coincide(fichaSrc, /data-testid="form-cargar-plan"/, 'el formulario de planes normales sigue igual');
coincide(fichaSrc, /data-testid="cargar-plan-clases"/, 'el formulario normal conserva "clases"');

console.log('\n== 3. Planes.jsx: extendidos ocultos = "Sin publicar" ==');
coincide(planesSrc, /Sin publicar/, 'etiqueta "Sin publicar" para activo=false');
coincide(planesSrc, /badge-sin-publicar-\$\{p\.id\}/, 'badge en la fila del extendido oculto');
coincide(planesSrc, /Editar precio/, 'sigue pudiendo editarse el precio');
coincide(planesSrc, /'Activar'/, 'sigue pudiendo activarse con el botón existente');

console.log('\n== 4. queries.js: hook de carga manual ==');
coincide(queriesSrc, /export function useCargarPlanExtendido\(\)/, 'hook useCargarPlanExtendido');
coincide(queriesSrc, /\/api\/v1\/suscripciones\/cargar-extendido/, 'POST /api/v1/suscripciones/cargar-extendido');
coincide(queriesSrc, /invalidateQueries\(\{ queryKey: \['planes'\] \}\)/,
    'invalida los planes (el plan oculto puede haberse creado/reutilizado)');

console.log('\n== 5. Especiales de migración: grupo, opciones y preview ==');
eq(OPCIONES_ESPECIALES_MIGRACION.map((o) => o.valor),
    ['especial:3', 'especial:4', 'especial:5', 'especial:otro', 'especial:full'],
    'opciones: 3, 4, 5, otro y Full');
eq(OPCIONES_ESPECIALES_MIGRACION.map((o) => o.etiqueta),
    ['3 clases por ciclo', '4 clases por ciclo', '5 clases por ciclo',
     'Otro número de clases...', 'Full (ilimitado)'],
    'etiquetas del grupo especial');
ok(esSeleccionEspecial('especial:3') && !esSeleccionEspecial('12'),
    'reconoce la selección especial vs un plan base');
eq(clasesEspecialesDeSeleccion('especial:3'), 3, '3 clases');
eq(clasesEspecialesDeSeleccion('especial:4'), 4, '4 clases');
eq(clasesEspecialesDeSeleccion('especial:5'), 5, '5 clases');
eq(clasesEspecialesDeSeleccion('especial:otro', '7'), 7, 'otro: entero válido');
eq(clasesEspecialesDeSeleccion('especial:otro', '0'), null, 'otro: 0 inválido');
eq(clasesEspecialesDeSeleccion('especial:otro', '31'), null, 'otro: 31 inválido');
eq(clasesEspecialesDeSeleccion('especial:otro', '2.5'), null, 'otro: fracción inválida');
eq(clasesEspecialesDeSeleccion('especial:full'), null, 'Full no lleva número de clases');
eq([normalizarClasesEspeciales(1), normalizarClasesEspeciales(30)],
    [1, 30], 'límites 1 y 30 válidos');
eq(nombrePlanEspecialMigracion({ clasesPorCiclo: 4, periodoMeses: 3 }),
    'Especial 4 clases trimestral', 'nombre especial con cupo');
eq(nombrePlanEspecialMigracion({ periodoMeses: 6, esIlimitado: true }),
    'Especial full semestral', 'nombre especial Full');

eq(calcularCargaManualExtendida({
    periodoMeses: 3, fechaTermino: '2027-03-01', hoy: '2026-12-16', sinRecargas: true,
}), { ok: true, inicioCalculado: '2026-12-01', proximaRecarga: null, recargasPendientes: null },
'preview Full: sin próxima recarga ni pendientes');
eq(calcularCargaManualExtendida({
    periodoMeses: 3, fechaTermino: '2027-03-01', hoy: '2026-12-16',
}), { ok: true, inicioCalculado: '2026-12-01', proximaRecarga: '2026-12-31', recargasPendientes: 2 },
'preview con cupo se mantiene igual');

const especialPlan = {
    id: 50, nombre: 'Especial 3 clases trimestral', periodo_meses: 3,
    plan_referencia_id: null, es_comercial: false, precio_clp: 0, genero: null,
};
ok(esPlanEspecialMigracion(especialPlan), 'clasifica el plan especial de migración');
ok(!esPlanEspecialMigracion({ ...especialPlan, es_comercial: true }),
    'un plan comercial no es especial de migración');

coincide(fichaSrc, /Especiales de migración, sin precio/, 'grupo separado en el selector');
coincide(fichaSrc, /OPCIONES_ESPECIALES_MIGRACION\.map/,
    'opciones especiales del grupo');
coincide(fichaSrc, /data-testid="cargar-extendido-clases-especial"/,
    'input de "Otro número de clases"');
coincide(fichaSrc, /min="1"[\s\S]{0,80}?max="30"/, 'input entero 1 a 30');
coincide(fichaSrc, /payload\.es_ilimitado = true/, 'Full manda es_ilimitado=true');
coincide(fichaSrc, /payload\.clases_por_ciclo = clasesPorCiclo/,
    'especial con cupo manda clases_por_ciclo');
coincide(fichaSrc, /Clases ilimitadas \(plan Full\)/, 'info de Full');
coincide(fichaSrc, /Sin recargas - vencimiento: \$\{fechaTxt\}/, 'preview de Full con vencimiento');
coincide(planesSrc, /esPlanEspecialMigracion/, 'Planes.jsx reconoce el especial');
coincide(planesSrc, /Especial de migración/, 'indicador claro en el listado del admin');
coincide(planesSrc, /badge-especial-\$\{p\.id\}/, 'badge del plan especial');
ok(!/[\u{1F300}-\u{1FAFF}]/u.test(
    fichaSrc.slice(fichaSrc.indexOf('const CargarPlanExtendidoForm'),
                   fichaSrc.indexOf('const CargarPlanPanel'))),
'sin emojis en el flujo de carga extendida');

if (fallos > 0) {
    console.log(`\n${fallos} chequeo(s) fallido(s)`);
    process.exit(1);
}
console.log('\nTODO OK');
