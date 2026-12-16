// Test aislado del RUT de usuario/alumno en el frontend (tolerante a NULL).
//   Ejecutar:  node scripts/test-rut.mjs   (npm run test:rut)
//
// Contexto: los alumnos que activan su cuenta desde el link de migración pueden
// quedar con `rut = NULL`. Ninguna pantalla debe reventar ni pintar un hueco:
// `formatearRut` devuelve `—` para null/undefined/vacío y el RUT tal cual cuando
// hay valor. Además, guard de FUENTE: la ficha, el modal y la cola de registros
// usan el formateador y no llaman métodos de string sobre el RUT crudo.
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import path from 'node:path';
import { SIN_RUT, formatearRut } from '../src/utils/rut.js';

let fallos = 0;
const eq = (obtenido, esperado, msg) => {
    if (obtenido === esperado) {
        console.log('  PASS  ' + msg);
    } else {
        fallos++;
        console.log(`  FAIL  ${msg}  (esperado: ${esperado} · obtenido: ${obtenido})`);
    }
};

// ── 1. Formateador tolerante a null/undefined ───────────────────────────────
console.log('1. formatearRut: null / undefined / vacío / RUT válido');
eq(formatearRut(null), SIN_RUT, 'null -> —');
eq(formatearRut(undefined), SIN_RUT, 'undefined -> —');
eq(formatearRut(''), SIN_RUT, 'string vacío -> —');
eq(formatearRut('   '), SIN_RUT, 'sólo espacios -> —');
eq(formatearRut('12345678-5'), '12345678-5', 'RUT válido se muestra tal cual');
eq(formatearRut(' 12345678-5 '), '12345678-5', 'RUT con espacios se recorta (sin .trim sobre null)');
eq(SIN_RUT, '—', 'constante de hueco es el guión largo del panel');

// ── 2. Guard de fuente: las pantallas usan formatearRut ─────────────────────
console.log('2. Guard de fuente: pantallas que muestran el RUT del alumno');
const AQUI = path.dirname(fileURLToPath(import.meta.url));
const leer = (rel) => readFileSync(path.join(AQUI, rel), 'utf8');

const ficha = leer('../src/components/FichaAlumnoTabs.jsx');
eq(ficha.includes("import { formatearRut } from '../utils/rut'"), true,
    'FichaAlumnoTabs importa formatearRut');
eq(ficha.includes("['RUT', formatearRut(data.rut)]"), true,
    'FichaAlumnoTabs pinta el RUT con formatearRut');
eq(/data\.rut\s*\.(trim|toUpperCase|replace|toLowerCase|slice)/.test(ficha), false,
    'FichaAlumnoTabs no llama métodos de string sobre data.rut');

const modal = leer('../src/components/AlumnoFichaModal.jsx');
eq(modal.includes("import { formatearRut } from '../utils/rut'"), true,
    'AlumnoFichaModal importa formatearRut');
eq(modal.includes('{formatearRut(data.rut)}'), true,
    'AlumnoFichaModal pinta el RUT con formatearRut');
eq(/data\.rut\s*\.(trim|toUpperCase|replace|toLowerCase|slice)/.test(modal), false,
    'AlumnoFichaModal no llama métodos de string sobre data.rut');

const registros = leer('../src/components/pendientes/PanelRegistros.jsx');
eq(registros.includes("import { formatearRut } from '../../utils/rut'"), true,
    'PanelRegistros importa formatearRut');
eq(registros.includes('{formatearRut(p.rut)}'), true,
    'PanelRegistros pinta el RUT con formatearRut');
eq(/p\.rut\s*\.(trim|toUpperCase|replace|toLowerCase|slice)/.test(registros), false,
    'PanelRegistros no llama métodos de string sobre p.rut');

if (fallos > 0) {
    console.log(`\n${fallos} chequeo(s) fallido(s)`);
    process.exit(1);
}
console.log('\nTodos los chequeos pasaron.');
