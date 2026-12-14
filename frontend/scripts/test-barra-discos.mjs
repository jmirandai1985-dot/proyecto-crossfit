// Test aislado de la barra olímpica de discos de la tarjeta "Tu plan" (Inicio móvil).
//   Ejecutar:  node scripts/test-barra-discos.mjs
//
// Sin navegador ni framework: valida la lógica pura de `utils/barraDiscos.js`
// (un disco = una clase, barra del ilimitado, levantamientos, para el próximo y orden
// de salida de los discos) y que la tarjeta use los recuadros y textos del diseño.
import { readFileSync } from 'node:fs';

import * as barra from '../src/utils/barraDiscos.js';
import {
    MAX_DISCOS, CLASES_POR_BARRA_ILIMITADO, UMBRAL_CLASES_RENOVAR, UMBRAL_DIAS_RENOVAR,
    discosPlan, discosIlimitado, levantamientosCompletos, paraElProximo, discosBarra,
    debeMostrarRenovar,
} from '../src/utils/barraDiscos.js';

const leer = (rel) => readFileSync(new URL(rel, import.meta.url), 'utf8');

let fallos = 0;
const eq = (obtenido, esperado, msg) => {
    if (JSON.stringify(obtenido) === JSON.stringify(esperado)) {
        console.log('  PASS  ' + msg);
    } else {
        fallos++;
        console.log(`  FAIL  ${msg}  (esperado: ${JSON.stringify(esperado)} · obtenido: ${JSON.stringify(obtenido)})`);
    }
};
const ok = (cond, msg) => eq(Boolean(cond), true, msg);

console.log('== Constantes y exports ==');
eq(MAX_DISCOS, 24, 'MAX_DISCOS = 24');
eq(CLASES_POR_BARRA_ILIMITADO, 16, 'CLASES_POR_BARRA_ILIMITADO = 16');
eq(UMBRAL_CLASES_RENOVAR, 3, 'UMBRAL_CLASES_RENOVAR = 3');
eq(UMBRAL_DIAS_RENOVAR, 5, 'UMBRAL_DIAS_RENOVAR = 5');
ok(!('PARES' in barra) && !('paresConClases' in barra) && !('paresIlimitado' in barra),
    'se eliminaron PARES, paresConClases y paresIlimitado');

console.log('== discosPlan: UN DISCO = UNA CLASE ==');
eq(discosPlan(16, 13), { total: 16, usados: 3, agrupa: 1 }, '16 clases con 13 restantes -> 16 discos, 3 usados');
eq(discosPlan(16, 16), { total: 16, usados: 0, agrupa: 1 }, '16 de 16 -> 0 usados');
eq(discosPlan(16, 0), { total: 16, usados: 16, agrupa: 1 }, '0 restantes -> 16 usados');
eq(discosPlan(8, 8), { total: 8, usados: 0, agrupa: 1 }, 'plan de 8 lleno -> 8 discos, 0 usados');
eq(discosPlan(12, 5), { total: 12, usados: 7, agrupa: 1 }, 'plan de 12 con 5 restantes -> 7 usados');
eq(discosPlan(null, 5), { total: 5, usados: 0, agrupa: 1 }, 'totales null con 5 restantes -> total 5, 0 usados');
eq(discosPlan(30, 21), { total: 15, usados: 4, agrupa: 2 }, '30 clases con 21 restantes -> agrupa 2, 15 discos, 4 usados');
eq(discosPlan(30, 21).total - discosPlan(30, 21).usados, 11, 'con 30/21 quedan 11 discos presentes');
for (const [tot, rest] of [[16, 1], [24, 1], [30, 1], [12, 1]]) {
    const d = discosPlan(tot, rest);
    ok(d.total - d.usados > 0, `${tot}/${rest}: con restantes>0 nunca deja 0 presentes`);
}

console.log('== discosIlimitado: barra fija de 16 que se carga ==');
eq(discosIlimitado(7), { total: 16, usados: 9, agrupa: 1 }, '7 asistidas -> 7 llenos, 9 por cargar');
for (const [asistidas, llenos] of [[0, 0], [1, 1], [7, 7], [16, 16], [17, 1], [32, 16]]) {
    const d = discosIlimitado(asistidas);
    eq([d.total, d.total - d.usados, d.agrupa], [16, llenos, 1],
        `${asistidas} asistidas -> ${llenos} discos llenos de 16`);
}

console.log('== levantamientosCompletos y paraElProximo ==');
eq(levantamientosCompletos(15), 0, '15 -> 0 levantamientos');
eq(levantamientosCompletos(16), 1, '16 -> 1 levantamiento');
eq(levantamientosCompletos(33), 2, '33 -> 2 levantamientos');
eq(paraElProximo(0), 16, '0 asistidas -> faltan 16');
eq(paraElProximo(3), 13, '3 asistidas -> faltan 13');
eq(paraElProximo(16), 0, '16 asistidas -> barra llena (0)');
eq(paraElProximo(17), 15, '17 asistidas -> faltan 15');

console.log('== Orden de salida de los discos ==');
const salen3 = discosBarra(16, 3).filter((d) => !d.presente).sort((a, b) => a.paso - b.paso);
eq(salen3.map((d) => `${d.lado}${d.i}`), ['der7', 'izq7', 'der6'],
    'con 3 usados salen: externo derecho, externo izquierdo, 2º derecho');
eq(discosBarra(16, 3).filter((d) => d.presente).length, 13, 'con 3 usados quedan 13 discos presentes');
const impar = discosBarra(15, 0);
eq(impar.length, 15, 'total impar 15 -> 15 discos (no 16)');
ok(!impar.some((d) => d.lado === 'der' && d.r === 0), 'con total impar no existe el disco externo derecho');
ok(impar.some((d) => d.lado === 'izq' && d.r === 0), 'el externo izquierdo sí existe');

// Total impar: la secuencia omite el externo derecho inexistente, así que el primero en
// salir es el externo izquierdo y la cuenta de ausentes coincide con usados.
const salenImpar1 = discosBarra(15, 1).filter((d) => !d.presente);
eq(salenImpar1.map((d) => `${d.lado}${d.i}`), ['izq7'],
    'total 15, usados 1 -> sale solo el externo izquierdo');
eq(discosBarra(15, 1).filter((d) => d.presente).length, 14,
    'total 15, usados 1 -> quedan 14 discos presentes');
const uno0 = discosBarra(1, 0);
const uno1 = discosBarra(1, 1);
eq(uno0.length, 1, 'total 1 -> un solo disco');
eq(uno0.filter((d) => d.lado === 'izq' && d.r === 0).length, 1,
    'total 1: el disco es el externo izquierdo');
eq(uno0.filter((d) => !d.presente).length, 0, 'total 1, usados 0 -> 0 ausentes');
eq(uno1.filter((d) => !d.presente).length, 1, 'total 1, usados 1 -> 1 ausente');

// Invariante: la cantidad de discos ausentes SIEMPRE es igual a usados (acotado a [0, total]).
let invarianteOk = true;
let fallaInvariante = '';
for (let total = 1; total <= 24 && invarianteOk; total += 1) {
    for (let usados = 0; usados <= total; usados += 1) {
        const fila = discosBarra(total, usados);
        const ausentes = fila.filter((d) => !d.presente).length;
        if (fila.length !== total || ausentes !== usados) {
            invarianteOk = false;
            fallaInvariante = `total=${total} usados=${usados} discos=${fila.length} ausentes=${ausentes}`;
            break;
        }
    }
}
ok(invarianteOk,
    `invariante: total 1..24 y usados 0..total -> ausentes === usados${invarianteOk ? '' : ` (${fallaInvariante})`}`);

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

console.log('== Componente SVG y tarjeta "Tu plan" ==');
const COMPONENTE = leer('../src/components/BarraDiscos.jsx');
const CSS_BD = leer('../src/components/barraDiscos.css');
const INICIO = leer('../src/pages/alumno/InicioMobile.jsx');
const CSS_INICIO = leer('../src/pages/alumno/inicioMobile.css');

ok(COMPONENTE.includes('viewBox="0 0 320 90"'), 'el SVG mide 320x90');
ok(COMPONENTE.includes('width="100%"'), 'el SVG usa ancho 100%');
ok(COMPONENTE.includes('role="img"') && COMPONENTE.includes('aria-label={ariaLabel}'),
    'el SVG es accesible (role img + aria-label por prop)');
ok(COMPONENTE.includes('totalDiscos') && COMPONENTE.includes('usados'),
    'recibe totalDiscos y usados');
ok(COMPONENTE.includes('strokeDasharray="3 2.5"'), 'el disco usado es un contorno punteado (3 2.5)');
ok(COMPONENTE.includes('Math.min(9.2, 92 / porLado - 1.4)'), 'ancho de disco: min(9.2, 92/porLado - 1.4)');
ok(COMPONENTE.includes('Math.max(40, 76 - disco.i * 5)'), 'altura de disco: max(40, 76 - i*5)');
ok(COMPONENTE.includes('x + 0.75') && COMPONENTE.includes('wd - 1.5'),
    'el rect del disco usado va inset .75px');
ok(CSS_BD.includes('transition: opacity .45s') && CSS_BD.includes('prefers-reduced-motion: reduce'),
    'transición .45s y respeto por prefers-reduced-motion');
ok(CSS_BD.includes('#7a7e8c') && CSS_BD.includes('#9a9eab') && CSS_BD.includes('#c3c7d2')
    && CSS_BD.includes('#101116') && CSS_BD.includes('#ea7a2f')
    && CSS_BD.includes('#0d0e12') && CSS_BD.includes('#aab0bf'),
    'barra, manguitos, topes, disco presente y usado con los colores del diseño');

ok(INICIO.includes('<BarraDiscos') && INICIO.includes('totalDiscos={discos.total}')
    && INICIO.includes('usados={discos.usados}'), 'la tarjeta monta <BarraDiscos> con totalDiscos/usados');
ok(INICIO.includes('discosPlan(') && INICIO.includes('discosIlimitado(')
    && INICIO.includes('paraElProximo(') && INICIO.includes('levantamientosCompletos('),
    'la tarjeta usa las funciones nuevas de barraDiscos');
ok(!INICIO.includes('paresConClases') && !INICIO.includes('paresIlimitado')
    && !INICIO.includes('dotsN') && !INICIO.includes('className="dots"'),
    'ya no quedan los pares viejos ni los puntos (.dots / dotsN)');
for (const texto of ['Tu plan', 'Asististe a', 'Te quedan', 'Del plan', 'Vence el', 'Quedan',
    'clases', 'Disponible', 'Usada', 'Cargado', 'Por cargar', 'Barra llena',
    'Levantamientos', 'Para el próximo']) {
    ok(INICIO.includes(texto), `la tarjeta muestra "${texto}"`);
}
ok(INICIO.includes('Barra cargada con') && INICIO.includes('discos llenos y'),
    'aria-label de la barra: cargada en ilimitado / llenos y usados con clases');
ok(!INICIO.includes('className="pace"') && !INICIO.includes('Para usarlos todos')
    && !INICIO.includes('Levantamientos completos:'),
    'ya no está el texto .pace ni la línea suelta de levantamientos completos');
ok(!CSS_INICIO.includes('.ub-inicio .pace') && !CSS_INICIO.includes('.ub-inicio .dots'),
    'se eliminaron del CSS .pace y .dots');
ok(CSS_INICIO.includes('repeat(3, minmax(0, 1fr))')
    && CSS_INICIO.includes('repeat(2, minmax(0, 1fr))')
    && CSS_INICIO.includes('#101116') && CSS_INICIO.includes('#16171d'),
    'la tarjeta tiene los recuadros de 3 y 2 columnas con sus fondos');

console.log('\n' + (fallos === 0 ? 'TODO OK' : `${fallos} FALLO(S)`));
process.exit(fallos === 0 ? 0 : 1);

