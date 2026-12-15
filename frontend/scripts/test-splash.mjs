// Test aislado del splash del gorila (sin navegador ni framework).
//   Ejecutar:  node scripts/test-splash.mjs
//
// Lee las constantes del componente y la transicion del CSS:
//   1. Duracion total <= 1800 ms con 5 frames.
//   2. La transicion CSS coincide con FADE_MS.
//   3. Con prefers-reduced-motion se acortan tambien los timers de JS (~700 ms).
import { readFileSync } from 'node:fs';

const leer = (rel) => readFileSync(new URL(rel, import.meta.url), 'utf8');
const JSX = leer('../src/components/SplashGorila.jsx');
const CSS = leer('../src/styles/splashGorila.css');

let fallos = 0;
const ok = (cond, msg) => {
    if (cond) {
        console.log('  PASS  ' + msg);
    } else {
        fallos++;
        console.log('  FAIL  ' + msg);
    }
};
const numero = (nombre) => {
    const m = JSX.match(new RegExp(`const ${nombre} = (\\d+);`));
    return m ? Number(m[1]) : NaN;
};

console.log('== 1. Constantes y duracion total ==');
const FRAMES = JSX.match(/const FRAMES = \[([^\]]+)\];/);
const cantidadFrames = FRAMES ? FRAMES[1].split(',').map((x) => x.trim()).filter(Boolean).length : 0;
const duracionFrame = numero('DURACION_FRAME_MS');
const holdFinal = numero('HOLD_FINAL_MS');
const fade = numero('FADE_MS');
ok(cantidadFrames === 5, 'el splash tiene 5 frames');
ok(duracionFrame === 250, 'DURACION_FRAME_MS = 250');
ok(holdFinal === 500, 'HOLD_FINAL_MS = 500');
ok(fade === 300, 'FADE_MS = 300');
const total = (cantidadFrames - 1) * duracionFrame + holdFinal + fade;
ok(total <= 1800, `duracion total <= 1800 ms (calculada: ${total} ms)`);
ok(total === 1800, 'la duracion total es 1800 ms');

console.log('== 2. La transicion CSS coincide con FADE_MS ==');
const transicion = CSS.match(/transition:\s*opacity\s+(\d+)ms/);
ok(Boolean(transicion), 'el CSS declara transition: opacity <ms>');
ok(Boolean(transicion) && Number(transicion[1]) === fade,
    `la transicion CSS (${transicion ? transicion[1] : '?'} ms) coincide con FADE_MS (${fade} ms)`);

console.log('== 3. prefers-reduced-motion acorta los timers de JS ==');
const holdReducido = numero('REDUCED_HOLD_MS');
const totalReducido = numero('REDUCED_TOTAL_MS');
ok(JSX.includes('prefers-reduced-motion: reduce') && JSX.includes('matchMedia'),
    'el componente detecta prefers-reduced-motion con matchMedia');
ok(totalReducido > 0 && totalReducido <= 700,
    `con reduced-motion el total es ~700 ms (constante: ${totalReducido} ms)`);
ok(totalReducido === holdReducido + fade,
    'el fade reducido dura lo mismo que FADE_MS');
ok(JSX.includes('setFrameActual(FRAMES.length - 1)'),
    'con reduced-motion salta directo al frame final');

console.log('\n' + (fallos === 0 ? 'TODO OK' : `${fallos} FALLO(S)`));
process.exit(fallos === 0 ? 0 : 1);
