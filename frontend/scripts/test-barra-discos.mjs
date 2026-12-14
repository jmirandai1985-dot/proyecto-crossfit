// Test aislado de la barra olímpica de discos del Inicio móvil del alumno.
//   Ejecutar:  node scripts/test-barra-discos.mjs
//
// Sin navegador ni framework: valida la lógica pura de `utils/barraDiscos.js`
// (pares con clases, pares del ilimitado, levantamientos completos y umbral de
// renovación) y que la tarjeta use el componente y haya soltado los puntos viejos.
import { readFileSync } from 'node:fs';

import {
    PARES, CLASES_POR_BARRA_ILIMITADO, UMBRAL_CLASES_RENOVAR, UMBRAL_DIAS_RENOVAR,
    paresConClases, paresIlimitado, levantamientosCompletos, debeMostrarRenovar,
} from '../src/utils/barraDiscos.js';

const leer = (rel) => readFileSync(new URL(rel, import.meta.url), 'utf8');

let fallos = 0;
const eq = (obtenido, esperado, msg) => {
    if (obtenido === esperado) {
        console.log('  PASS  ' + msg);
    } else {
        fallos++;
        console.log(`  FAIL  ${msg}  (esperado: ${JSON.stringify(esperado)} · obtenido: ${JSON.stringify(obtenido)})`);
    }
};
const ok = (cond, msg) => eq(Boolean(cond), true, msg);

console.log('== Constantes visibles ==');
eq(PARES, 8, 'PARES = 8');
eq(CLASES_POR_BARRA_ILIMITADO, 16, 'CLASES_POR_BARRA_ILIMITADO = 16');
eq(UMBRAL_CLASES_RENOVAR, 3, 'UMBRAL_CLASES_RENOVAR = 3');
eq(UMBRAL_DIAS_RENOVAR, 5, 'UMBRAL_DIAS_RENOVAR = 5');

console.log('== paresConClases: se SACAN discos ==');
eq(paresConClases(16, 13), 7, '13 de 16 -> 7 pares');
eq(paresConClases(16, 16), 8, '16 de 16 -> 8 pares (barra llena)');
eq(paresConClases(16, 1), 1, '1 de 16 -> 1 par (nunca 0 con clases restantes)');
eq(paresConClases(16, 0), 0, '0 clases restantes -> 0 pares');
eq(paresConClases(null, 13), 8, 'totales NULL -> usa restantes como total (barra llena)');
eq(paresConClases(null, 0), 0, 'totales NULL y 0 restantes -> 0 pares');
eq(paresConClases(0, 5), 8, 'totales 0 -> barra llena');
eq(paresConClases(8, 8), 8, 'plan de 8 clases lleno -> 8 pares');
eq(paresConClases(8, 4), 4, 'plan de 8 clases con 4 restantes -> 4 pares');
eq(paresConClases(8, 1), 1, 'plan de 8 clases con 1 restante -> 1 par');
eq(paresConClases(12, 12), 8, 'plan de 12 clases lleno -> 8 pares');
eq(paresConClases(12, 6), 4, 'plan de 12 clases con 6 restantes -> 4 pares');
eq(paresConClases(12, 3), 2, 'plan de 12 clases con 3 restantes -> 2 pares');
eq(paresConClases(12, 1), 1, 'plan de 12 clases con 1 restante -> 1 par');

console.log('== paresIlimitado: se AGREGAN discos ==');
eq(paresIlimitado(0), 0, '0 asistidas -> 0 pares');
eq(paresIlimitado(1), 1, '1 asistida -> 1 par');
eq(paresIlimitado(2), 1, '2 asistidas -> 1 par');
eq(paresIlimitado(7), 4, '7 asistidas -> 4 pares');
eq(paresIlimitado(16), 8, '16 asistidas -> 8 pares (barra llena)');
eq(paresIlimitado(17), 1, '17 asistidas -> vuelve a 1 par');
eq(paresIlimitado(32), 8, '32 asistidas -> 8 pares (segunda barra llena)');

console.log('== levantamientosCompletos ==');
eq(levantamientosCompletos(15), 0, '15 asistidas -> 0 levantamientos');
eq(levantamientosCompletos(16), 1, '16 asistidas -> 1 levantamiento');
eq(levantamientosCompletos(33), 2, '33 asistidas -> 2 levantamientos');

console.log('== debeMostrarRenovar ==');
eq(debeMostrarRenovar({ ilimitado: false, clases: 13, dias: 24 }), false,
    '13 clases y 24 días -> NO muestra renovar');
eq(debeMostrarRenovar({ ilimitado: false, clases: 3, dias: 24 }), true,
    '3 clases -> muestra renovar');
eq(debeMostrarRenovar({ ilimitado: false, clases: 4, dias: 5 }), true,
    '4 clases y 5 días -> muestra renovar');
eq(debeMostrarRenovar({ ilimitado: false, clases: 4, dias: 24 }), false,
    '4 clases y 24 días -> NO muestra renovar');
eq(debeMostrarRenovar({ ilimitado: false, clases: 13, dias: 4 }), true,
    '13 clases y 4 días -> muestra renovar');
eq(debeMostrarRenovar({ ilimitado: true, clases: 0, dias: 24 }), false,
    'ilimitado y 24 días -> NO muestra renovar');
eq(debeMostrarRenovar({ ilimitado: true, clases: 0, dias: 5 }), true,
    'ilimitado y 5 días -> muestra renovar');

console.log('== Componente y tarjeta ==');
const COMPONENTE = leer('../src/components/BarraDiscos.jsx');
const CSS_BD = leer('../src/components/barraDiscos.css');
const INICIO = leer('../src/pages/alumno/InicioMobile.jsx');
const CSS_INICIO = leer('../src/pages/alumno/inicioMobile.css');

ok(COMPONENTE.includes('viewBox="0 0 320 70"'), 'el SVG mide 320x70');
ok(COMPONENTE.includes('width="100%"'), 'el SVG usa ancho 100%');
ok(COMPONENTE.includes('role="img"') && COMPONENTE.includes('aria-label={ariaLabel}'),
    'el SVG es accesible (role img + aria-label por prop)');
ok(COMPONENTE.includes('strokeDasharray="3 3"'), 'el disco ausente es un contorno punteado');
ok(CSS_BD.includes('transition: opacity .45s'), 'transición de opacidad de .45s');
ok(CSS_BD.includes('prefers-reduced-motion: reduce'), 'respeta prefers-reduced-motion');
ok(CSS_BD.includes('#6b6f7c') && CSS_BD.includes('#8a8e9b') && CSS_BD.includes('#a9adb9'),
    'barra, manguitos y topes con los colores del mockup');
ok(INICIO.includes('<BarraDiscos'), 'la tarjeta monta <BarraDiscos>');
ok(!INICIO.includes('dotsN') && !INICIO.includes('className="dots"'),
    'ya no quedan los puntos naranjos (.dots / dotsN)');
ok(!CSS_INICIO.includes('.ub-inicio .dots'), 'se eliminó el CSS .dots sin uso');
ok(INICIO.includes("'Clases tomadas'") && INICIO.includes("'Clases restantes'"),
    'etiqueta "Clases restantes" / "Clases tomadas" según el plan');
ok(INICIO.includes('Levantamientos completos:'), 'el ilimitado muestra los levantamientos completos');
ok(INICIO.includes('debeMostrarRenovar({ ilimitado, clases: creditos, dias: diasRestantes })'),
    'el banner de renovación usa el umbral compartido');

console.log('\n' + (fallos === 0 ? 'TODO OK' : `${fallos} FALLO(S)`));
process.exit(fallos === 0 ? 0 : 1);
