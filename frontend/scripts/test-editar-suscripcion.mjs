// Test aislado del botón "Editar" por suscripción de la ficha del alumno
// (pestaña Planes) y del modal que corrige una suscripción ya cargada.
//   Ejecutar:  node scripts/test-editar-suscripcion.mjs
//
// Cubre las reglas PURAS nuevas de `src/utils/planes.js` (agrupación de planes
// por tipo y precarga al elegir un plan) y el contrato de fuente del modal y de
// la ficha (el repo no usa React Testing Library: el comportamiento de UI se
// fija por helpers puros + contrato de fuente, como el resto de
// `scripts/test-*.mjs`):
//   * el botón "Editar" es SÓLO para el admin del box;
//   * un plan CERRADO (fecha pasada o clases agotadas, ver
//     `planCerradoFicha` en utils/fichaAlumno.js) NO muestra el botón; un plan
//     Programado (todavía no parte) sí se puede editar;
//   * queda deshabilitado, con tooltip, si la suscripción tiene cobro
//     automático de Mercado Pago (`mp_preapproval_id`);
//   * al elegir un plan se precargan las clases con `plan.creditos` (NULL =
//     ilimitado: se ocultan los campos de clases);
//   * en planes extendidos (trimestral / semestral / anual) se avisa que se
//     recalculan las recargas;
//   * el modal NO manda `precio_pagado_clp` (no es una compra) y muestra tal
//     cual el error del servidor.
import { readFileSync } from 'node:fs';
import {
    TIPOS_PLAN_EDITAR, agruparPlanesPorTipo, esPeriodoExtendido,
    precargaEdicionPlan, tipoPlanEditar,
} from '../src/utils/planes.js';

const leer = (rel) => readFileSync(new URL(rel, import.meta.url), 'utf8');
const modalSrc = leer('../src/components/EditarSuscripcionModal.jsx');
const fichaSrc = leer('../src/components/FichaAlumnoTabs.jsx');

let fallos = 0;
const eq = (obtenido, esperado, msg) => {
    const a = JSON.stringify(obtenido);
    const b = JSON.stringify(esperado);
    if (a === b) console.log('  PASS  ' + msg);
    else {
        fallos++;
        console.log(`  FAIL  ${msg}  (esperado: ${b} - obtenido: ${a})`);
    }
};
const ok = (cond, msg) => eq(Boolean(cond), true, msg);
const coincide = (fuente, patron, msg) => ok(patron.test(fuente), msg);
const noCoincide = (fuente, patron, msg) => ok(!patron.test(fuente), msg);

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

console.log('== 1. Grupos del selector por tipo ==');
eq(TIPOS_PLAN_EDITAR.map((t) => t.id),
    ['mensual', 'trimestral', 'semestral', 'anual'],
    'tipos en orden: mensual, trimestral, semestral, anual');
const baseF = plan({ id: 7, nombre: 'Plan Femenino', genero: 'femenino' });
const tri = extendido(baseF, 3, { id: 73, precio_clp: 120000 });
const sem = extendido(baseF, 6, { id: 76, precio_clp: 220000 });
const anual = extendido(baseF, 12, { id: 82, precio_clp: 400000 });
const ilim = plan({ id: 9, nombre: 'Full', es_ilimitado: true, creditos: null });
const grupos = agruparPlanesPorTipo([baseF, tri, sem, anual, ilim]);
eq(grupos.map((g) => g.id), ['mensual', 'trimestral', 'semestral', 'anual'],
    'cada plan queda en el grupo de su periodo');
eq(grupos[0].opciones.map((o) => o.planId).sort(), [7, 9],
    'Mensual lleva los planes sin periodo (incluido el ilimitado)');
eq(grupos[1].opciones.map((o) => o.planId), [73], 'trimestral en su grupo');
eq(grupos[2].opciones.map((o) => o.planId), [76], 'semestral en su grupo');
eq(grupos[3].opciones.map((o) => o.planId), [82], 'anual en su grupo');
eq(grupos[0].etiqueta, 'Mensual', 'etiqueta del grupo Mensual');
const conPrecio = agruparPlanesPorTipo([baseF], { conPrecio: true });
coincide(conPrecio[0].opciones[0].texto, /— \$/, 'conPrecio agrega el precio de lista');
// Un plan con un periodo fuera de 3/6/12 no se pierde: cae a "Otros periodos".
const raro = plan({ id: 55, nombre: 'Raro', periodo_meses: 2, duracion_dias: 60,
    plan_referencia_id: baseF.id });
const conRaro = agruparPlanesPorTipo([baseF, raro]);
ok(conRaro.some((g) => g.id === 'otros' && g.opciones.some((o) => o.planId === 55)),
    'un periodo desconocido cae al grupo Otros periodos');
eq(tipoPlanEditar(baseF), 'mensual', 'tipoPlanEditar: sin periodo = mensual');
eq(tipoPlanEditar(tri), 'trimestral', 'tipoPlanEditar: 3 = trimestral');
eq(tipoPlanEditar(sem), 'semestral', 'tipoPlanEditar: 6 = semestral');
eq(tipoPlanEditar(anual), 'anual', 'tipoPlanEditar: 12 = anual');
eq(tipoPlanEditar(raro), null, 'tipoPlanEditar: periodo raro = null');

console.log('\n== 2. Precarga al elegir un plan ==');
const preMensual = precargaEdicionPlan(baseF);
eq(preMensual.esIlimitado, false, 'plan con clases: no es ilimitado');
eq(preMensual.creditosTotales, '16', 'precarga clases totales = plan.creditos');
eq(preMensual.creditosDisponibles, '16', 'precarga clases disponibles = plan.creditos');
eq(preMensual.avisoRecargas, false, 'plan mensual: sin aviso de recargas');
const preIlim = precargaEdicionPlan(ilim);
eq(preIlim.esIlimitado, true, 'plan con creditos NULL: ilimitado');
eq(preIlim.creditosTotales, '', 'ilimitado: clases vacias (se ocultan los campos)');
eq(preIlim.avisoRecargas, false, 'ilimitado sin periodo: sin aviso de recargas');
for (const [nombre, ext] of [['trimestral', tri], ['semestral', sem], ['anual', anual]]) {
    const pre = precargaEdicionPlan(ext);
    eq(pre.avisoRecargas, true, `${nombre}: avisa que se recalculan las recargas`);
    eq(pre.creditosTotales, '16', `${nombre}: precarga las clases por ciclo`);
    eq(esPeriodoExtendido(ext), true, `${nombre}: es periodo extendido`);
}
eq(esPeriodoExtendido(baseF), false, 'mensual no es periodo extendido');
eq(precargaEdicionPlan(null),
    { esIlimitado: false, creditosTotales: '', creditosDisponibles: '', avisoRecargas: false },
    'sin plan elegido devuelve valores seguros (no inventa cupo ni aviso)');

console.log('\n== 3. Modal "Editar suscripción": contrato de fuente ==');
coincide(modalSrc,
    /TEXTO_COBRO_AUTOMATICO =\s*\n?\s*'Tiene cobro automático de Mercado Pago; no se edita a mano'/,
    'tooltip de cobro automático con el texto pedido');
coincide(modalSrc,
    /AVISO_RECARGAS_EXTENDIDO =\s*\n?\s*'Se recalculan las recargas mensuales desde la fecha de vencimiento\.'/,
    'aviso de planes extendidos con el texto pedido');
coincide(modalSrc, /agruparPlanesPorTipo\(planes\)/,
    'agrupa los planes del box por tipo con utils/planes.js');
coincide(modalSrc, /precargaEdicionPlan\(plan\)/,
    'precarga clases al elegir un plan');
coincide(modalSrc, /setClasesTotales\(datos\.creditosTotales\)/,
    'al elegir plan se precargan las clases totales');
coincide(modalSrc, /!esIlimitado && \(/,
    'los campos de clases se ocultan en un plan ilimitado');
coincide(modalSrc, /\{precarga\.avisoRecargas && \(/,
    'el aviso de recargas sólo se pinta en planes extendidos');
coincide(modalSrc, /useEditarSuscripcion\(\)/,
    'usa el hook de React Query del proyecto');
coincide(modalSrc, /<ModalBase/,
    'usa el ModalBase compartido');
coincide(modalSrc, /data-testid="editar-suscripcion-confirmar"/,
    'muestra una confirmación corta antes de guardar');
coincide(modalSrc, /campo: 'Plan'/,
    'la confirmación muestra el antes/después del plan');
coincide(modalSrc, /campo: 'Vencimiento'/,
    'la confirmación muestra el antes/después de la fecha');
coincide(modalSrc, /\{linea\.campo\}: \{linea\.antes\} → \{linea\.despues\}/,
    'la confirmación pinta "antes → después"');
coincide(modalSrc, /typeof detalle === 'string'\s*\n?\s*\? detalle/,
    'muestra tal cual el mensaje de error del servidor (400/409)');
noCoincide(modalSrc, /precio_pagado_clp/,
    'el modal NO manda precio_pagado_clp (no es una compra)');

console.log('\n== 4. Botón "Editar" en la pestaña Planes de la ficha ==');
coincide(fichaSrc, /import \{ useAuth \} from '\.\.\/context\/AuthContext'/,
    'la ficha lee el rol de la sesión con useAuth');
coincide(fichaSrc, /const esAdmin = rol === 'administrador' \|\| rol === 'admin'/,
    'esAdmin cubre los roles admin y administrador');
coincide(fichaSrc, /\{esAdmin && !planCerrado && \(/,
    'el botón "Editar" se pinta sólo para el admin y NO en un plan cerrado');
// Plan CERRADO (fecha pasada o clases agotadas) = no se edita; un plan
// Programado (todavía no parte) sí. La regla es pura y vive en fichaAlumno.js.
coincide(fichaSrc, /const planCerrado = planCerradoFicha\(s, hoyISO, plan\);/,
    'la ficha consulta planCerradoFicha con la suscripción, el día de Chile y el plan');
coincide(fichaSrc, /import \{[\s\S]{0,200}?planCerradoFicha,[\s\S]{0,200}?\} from '\.\.\/utils\/fichaAlumno';/,
    'planCerradoFicha viene de utils/fichaAlumno (fuente única)');
coincide(fichaSrc, /const cobroAutomatico = Boolean\(s\.mp_preapproval_id\)/,
    'detecta el cobro automático de Mercado Pago por mp_preapproval_id');
coincide(fichaSrc, /disabled=\{cobroAutomatico\}/,
    'el botón queda deshabilitado con cobro automático');
coincide(fichaSrc, /title=\{cobroAutomatico \? TEXTO_COBRO_AUTOMATICO : undefined\}/,
    'tooltip del botón deshabilitado');
coincide(fichaSrc, /data-testid=\{`btn-editar-suscripcion-\$\{s\.id\}`\}/,
    'testid del botón por suscripción');
coincide(fichaSrc, />\s*\n?\s*Editar\s*\n?\s*<\/button>/,
    'el botón dice "Editar" (texto, sin icono)');
coincide(fichaSrc, /import EditarSuscripcionModal/,
    'la ficha usa el modal nuevo (no infla el archivo)');
coincide(fichaSrc, /<EditarSuscripcionModal/,
    'el modal se monta desde la ficha');
coincide(fichaSrc, /onGuardado=\{onSuscripcionEditada\}/,
    'tras guardar se refresca la lista local de suscripciones');

console.log(`\n${fallos === 0 ? 'OK' : 'FALLAS'}: ${fallos} fallo(s)`);
process.exit(fallos === 0 ? 0 : 1);
