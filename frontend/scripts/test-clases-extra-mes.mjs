// Test aislado de "Clases extra por mes" por suscripción (sin navegador).
//   Ejecutar:  node scripts/test-clases-extra-mes.mjs
//   (o: npm run test:clases-extra)
//
// Cubre las reglas PURAS y el contrato de fuente:
//   * helpers de texto de la ficha (`utils/fichaPlanes.js`):
//     "12 + 4 extra" cuando `clases_extra_mes` > 0, y "3 de 12 + 4 extra";
//   * previsualización del modal (`utils/planes.js`): al SUBIR el extra se
//     suman las clases a los disponibles (10 → 14); al bajarlo/quitarlo no se
//     quita nada (14 → 14) y el total del mes baja;
//   * validación de rango 0..20 y delta;
//   * el modal tiene el campo "Clases extra por mes", el resumen de 4 líneas
//     (Clases del plan, Extra por mes, Total por mes, Disponibles ahora), lo
//     oculta en planes ilimitados y manda `clases_extra_mes` sólo si cambió;
//   * la ficha (Resumen y Membresías) reusa los helpers.
import { readFileSync } from 'node:fs';
import {
    textoCreditosPlan, textoTotalConExtra,
} from '../src/utils/fichaPlanes.js';
import {
    CLASES_EXTRA_MAX, CLASES_EXTRA_MIN, deltaClasesExtra,
    previsualizarExtraMes, validarClasesExtraMes,
} from '../src/utils/planes.js';

const leer = (rel) => readFileSync(new URL(rel, import.meta.url), 'utf8').replace(/\r\n/g, '\n');
const MODAL = leer('../src/components/EditarSuscripcionModal.jsx');
const RESUMEN = leer('../src/components/FichaAlumnoTabs.jsx');
const PANEL = leer('../src/components/historial/PanelHistorial.jsx');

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
const noCoincide = (fuente, patron, msg) => ok(!patron.test(fuente), msg);

console.log('\n== 1. Textos de la ficha: "12 + 4 extra" ==');
eq(textoTotalConExtra(12, 0), '12', 'sin extra: "12"');
eq(textoTotalConExtra(12, 4), '12 + 4 extra', 'con extra: "12 + 4 extra"');
eq(textoTotalConExtra(12, undefined), '12', 'payload viejo (undefined): "12"');
eq(textoTotalConExtra(12, 4.5), '12', 'extra inválido (fracción): se ignora');
eq(textoTotalConExtra(12, -2), '12', 'extra inválido (negativo): se ignora');
eq(textoTotalConExtra(null, 4), '—', 'sin cupo (ilimitado): "—"');
eq(textoCreditosPlan({ creditos_totales: 12, creditos_disponibles: 10, clases_extra_mes: 4 }),
    '10 de 12 + 4 extra', 'créditos del plan con extra');
eq(textoCreditosPlan({ creditos_totales: 12, creditos_disponibles: 10 }),
    '10 de 12', 'créditos del plan sin extra (igual que antes)');
eq(textoCreditosPlan({ creditos_totales: null, creditos_disponibles: null }, true),
    'Ilimitado', 'plan ilimitado: no muestra extra');

console.log('\n== 2. Previsualización del modal (disponibles antes/después) ==');
const sube = previsualizarExtraMes({
    totalesPlan: 12, disponibles: 10, extraActual: 0, extraNuevo: 4,
});
eq(sube.totalesPlan, 12, 'clases del plan = 12');
eq(sube.extra, 4, 'extra por mes = 4');
eq(sube.totalMes, 16, 'total por mes = 12 + 4 = 16');
eq([sube.disponiblesAntes, sube.disponiblesDespues], [10, 14],
    'subir el extra: disponibles 10 → 14');
eq([sube.delta, sube.cambiaDisponibles], [4, true],
    'delta 4 y hay cambio que previsualizar');

const baja = previsualizarExtraMes({
    totalesPlan: 12, disponibles: 14, extraActual: 4, extraNuevo: 0,
});
eq(baja.totalMes, 12, 'al quitar el extra el total del mes vuelve a 12');
eq([baja.disponiblesAntes, baja.disponiblesDespues], [14, 14],
    'bajar el extra NO quita clases del ciclo actual (14 → 14)');
eq([baja.delta, baja.cambiaDisponibles], [0, false],
    'bajar el extra no suma ni previsualiza resta');

const subeMas = previsualizarExtraMes({
    totalesPlan: 12, disponibles: 14, extraActual: 4, extraNuevo: 6,
});
eq([subeMas.totalMes, subeMas.disponiblesDespues], [18, 16],
    'subir de 4 a 6 suma sólo la diferencia (+2 → 16)');

console.log('\n== 3. Rango 0..20 y delta ==');
eq([CLASES_EXTRA_MIN, CLASES_EXTRA_MAX], [0, 20], 'rango 0..20');
for (const valido of ['0', '4', '20']) {
    eq(validarClasesExtraMes(valido), '', `"${valido}" es válido`);
}
for (const invalido of ['-1', '21', '1.5', 'abc', '']) {
    ok(validarClasesExtraMes(invalido) !== '', `"${invalido}" es inválido`);
}
eq(deltaClasesExtra(0, 4), 4, 'delta al subir 0 → 4 = 4');
eq(deltaClasesExtra(4, 6), 2, 'delta al subir 4 → 6 = 2');
eq(deltaClasesExtra(4, 0), 0, 'delta al quitar 4 → 0 = 0');
eq(deltaClasesExtra(4, 2), 0, 'delta al bajar 4 → 2 = 0');

console.log('\n== 4. Modal "Editar suscripción": contrato de fuente ==');
coincide(MODAL, /Clases extra por mes/, 'campo "Clases extra por mes"');
coincide(MODAL, /data-testid="editar-suscripcion-clases-extra"/, 'testid del campo extra');
coincide(MODAL, /min=\{CLASES_EXTRA_MIN\}/, 'min del input = 0');
coincide(MODAL, /max=\{CLASES_EXTRA_MAX\}/, 'max del input = 20');
coincide(MODAL, /previsualizarExtraMes\(/, 'usa la previsualización pura');
coincide(MODAL, /Clases del plan/, 'resumen: línea Clases del plan');
coincide(MODAL, /Extra por mes/, 'resumen: línea Extra por mes');
coincide(MODAL, /Total por mes/, 'resumen: línea Total por mes');
coincide(MODAL, /Disponibles ahora/, 'resumen: línea Disponibles ahora');
coincide(MODAL, /payload\.clases_extra_mes = extraNum/, 'manda clases_extra_mes cuando cambia');
coincide(MODAL, /validarClasesExtraMes\(/, 'valida el rango en el modal');
coincide(MODAL, /\{!esIlimitado && \(/, 'el campo/resumen se oculta en plan ilimitado');

console.log('\n== 5. Ficha (Resumen y Membresías) reusa los helpers ==');
coincide(RESUMEN, /textoCreditosPlan\(sus,/, 'Resumen usa textoCreditosPlan');
coincide(PANEL, /textoTotalConExtra\(/, 'Membresías usa textoTotalConExtra');
noCoincide(PANEL, /\$\{disponibles\} de \$\{totales\}/,
    'Membresías ya no arma "x de y" a mano');

console.log(`\n${fallos === 0 ? 'OK' : 'FALLAS'}: ${fallos} fallo(s)`);
process.exit(fallos === 0 ? 0 : 1);
