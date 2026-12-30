// Test aislado del check-in por QR del alumno (tarjeta + textos de la pantalla).
//   Ejecutar:  node scripts/test-checkin-qr-tarjeta.mjs   (npm run test:checkin-qr)
//
// 1. Helpers puros de `src/utils/checkinQr.js`: frase al azar con `rnd` fijo,
//    saldo de clases (singular / plural / cero / ilimitado / sin dato),
//    iniciales y "Vence 28 ene". Lista de frases de `src/utils/frasesCheckin.js`.
// 2. Contrato de `src/pages/AsistenciaQr.jsx`: la frase se elige UNA vez por
//    visita, cada fila se omite si falta su dato (nunca "undefined" ni "null"),
//    el anillo tiene UNA animacion que respeta prefers-reduced-motion, los
//    botones apuntan a rutas REALES del alumno (App.jsx) y el error habla en
//    tuteo ("Inténtalo").
import { readFileSync } from 'node:fs';
import { FRASES_CHECKIN } from '../src/utils/frasesCheckin.js';
import {
    formatearVence, fraseAlAzar, iniciales, textoClase, textoClasesRestantes,
} from '../src/utils/checkinQr.js';

const leer = (rel) => readFileSync(new URL(rel, import.meta.url), 'utf8').replace(/\r\n/g, '\n');
const PANTALLA = leer('../src/pages/AsistenciaQr.jsx');
const CSS = leer('../src/pages/asistenciaQr.css');
const APP = leer('../src/App.jsx');

let fallos = 0;
const eq = (obtenido, esperado, msg) => {
    if (obtenido === esperado) {
        console.log('  PASS  ' + msg);
    } else {
        fallos++;
        console.log(`  FAIL  ${msg}  (esperado: ${esperado} · obtenido: ${obtenido})`);
    }
};
const ok = (cond, msg) => eq(Boolean(cond), true, msg);

// ── 1. Frases: 17, sin repetidas y eleccion con rnd fijo ────────────────────
eq(FRASES_CHECKIN.length, 17, 'la lista tiene 17 frases');
eq(new Set(FRASES_CHECKIN).size, 17, 'ninguna frase repetida');
ok(FRASES_CHECKIN.every((f) => typeof f === 'string' && f.trim() && f === f.trim()),
    'todas las frases son texto no vacio y sin espacios sobrantes');
ok(FRASES_CHECKIN.includes('Tú pones el límite, y hoy lo subes'),
    'la frase con "Tú" queda en tuteo');

eq(fraseAlAzar(FRASES_CHECKIN, () => 0), FRASES_CHECKIN[0], 'rnd 0 -> primera frase');
eq(fraseAlAzar(FRASES_CHECKIN, () => 0.5), FRASES_CHECKIN[8], 'rnd 0.5 -> indice 8');
eq(fraseAlAzar(FRASES_CHECKIN, () => 0.9999), FRASES_CHECKIN[16], 'rnd casi 1 -> ultima frase');
eq(fraseAlAzar(FRASES_CHECKIN, () => 1), FRASES_CHECKIN[16], 'rnd 1 no se sale de la lista');
eq(fraseAlAzar(FRASES_CHECKIN, () => -1), FRASES_CHECKIN[0], 'rnd negativo no se sale de la lista');
eq(fraseAlAzar(FRASES_CHECKIN, () => NaN), FRASES_CHECKIN[0], 'rnd invalido cae a la primera');
eq(fraseAlAzar([], () => 0), '', 'lista vacia -> texto vacio');
eq(fraseAlAzar(null, () => 0), '', 'sin lista -> texto vacio');

// ── 2. Saldo de clases: singular / plural / cero / ilimitado ────────────────
eq(textoClasesRestantes(5, false), 'Te quedan 5 clases', 'varias clases -> plural');
eq(textoClasesRestantes(1, false), 'Te queda 1 clase', 'una clase -> singular');
eq(textoClasesRestantes(0, false), 'No te quedan clases', 'cero -> no te quedan');
eq(textoClasesRestantes(-2, false), 'No te quedan clases', 'saldo negativo -> no te quedan');
eq(textoClasesRestantes('4', false), 'Te quedan 4 clases', 'saldo como texto -> plural');
eq(textoClasesRestantes(3, true), 'Plan ilimitado', 'ilimitado manda sobre el saldo');
eq(textoClasesRestantes(null, true), 'Plan ilimitado', 'ilimitado sin saldo -> plan ilimitado');
eq(textoClasesRestantes(null, false), '', 'sin saldo ni ilimitado -> vacio (fila omitida)');
eq(textoClasesRestantes(undefined, false), '', 'saldo undefined -> vacio (fila omitida)');

// ── 3. Iniciales ────────────────────────────────────────────────────────────
eq(iniciales('Camila Soto'), 'CS', 'nombre y apellido -> 2 iniciales');
eq(iniciales('Camila'), 'C', 'un solo nombre -> 1 inicial');
eq(iniciales('  ana   maria  pérez '), 'AP', 'primer nombre y ultimo apellido, sin espacios');
eq(iniciales(''), '?', 'sin nombre -> ?');
eq(iniciales(null), '?', 'nombre null -> ?');

// ── 4. "Vence 28 ene" ───────────────────────────────────────────────────────
eq(formatearVence('2026-01-28'), 'Vence 28 ene', 'fecha ISO del backend -> 28 ene');
eq(formatearVence('2026-12-01'), 'Vence 1 dic', 'diciembre y dia 1 sin cero');
eq(formatearVence('2026-06-15T00:00:00Z'), 'Vence 15 jun', 'instante ISO -> toma el dia del string');
eq(formatearVence(null), '', 'sin fecha -> vacio (fila omitida)');
eq(formatearVence(undefined), '', 'fecha undefined -> vacio (fila omitida)');
eq(formatearVence(''), '', 'fecha vacia -> vacio (fila omitida)');
eq(formatearVence('mañana'), '', 'texto invalido -> vacio');
eq(formatearVence('2026-13-01'), '', 'mes invalido -> vacio');

// ── 5. Fila "Clase": "{disciplina}, {hora}" y omision de lo que falta ───────
eq(textoClase('CrossFit', '19:00'), 'CrossFit, 19:00', 'disciplina y hora');
eq(textoClase(null, '19:00'), '19:00', 'sin disciplina -> solo la hora');
eq(textoClase('CrossFit', null), 'CrossFit', 'sin hora -> solo la disciplina');
eq(textoClase(null, null), '', 'sin datos -> fila omitida');
eq(textoClase(undefined, undefined), '', 'undefined no se pinta en la fila');

// ── 6. Contrato de la pantalla ──────────────────────────────────────────────
ok(PANTALLA.includes("from '../utils/frasesCheckin'"), 'la pantalla usa la lista de frases');
ok(PANTALLA.includes('useMemo(() => fraseAlAzar(FRASES_CHECKIN), [])'),
    'la frase al azar se elige una vez por visita (useMemo, no en cada render)');
eq(PANTALLA.split('fraseAlAzar(').length - 1, 1, 'fraseAlAzar se llama una sola vez');
ok(PANTALLA.includes('{frase}'), 'el titular pinta la frase elegida');
ok(PANTALLA.includes('Cada entrenamiento cuenta. Viniste a ganar hoy.'), 'subtitulo fijo en gris');
ok(PANTALLA.includes('text-3xl font-bold uppercase'), 'titular grande en mayusculas');

ok(PANTALLA.includes('d.disciplina_nombre') && PANTALLA.includes('d.hora_inicio')
    && PANTALLA.includes('d.plan_vence'), 'la pantalla lee los 3 campos nuevos del backend');
ok(PANTALLA.includes('d.creditos') && PANTALLA.includes('d.ilimitado'),
    'sigue leyendo creditos e ilimitado');
ok(PANTALLA.includes('textoClase(vista.disciplina_nombre, vista.hora_inicio)'),
    'fila Clase con el helper puro');
ok(PANTALLA.includes('textoClasesRestantes(vista.creditos, vista.ilimitado)'),
    'fila Clases con el helper puro');
ok(PANTALLA.includes('formatearVence(vista.plan_vence)'),
    'fila Vigencia del plan con el helper puro');
ok(PANTALLA.includes('{clase && <FilaTarjeta') && PANTALLA.includes('{clases && <FilaTarjeta')
    && PANTALLA.includes('{vence && <FilaTarjeta'), 'cada fila se omite si falta su dato');
ok(!PANTALLA.includes('{vista.disciplina_nombre}') && !PANTALLA.includes('{vista.plan_vence}'),
    'no pinta los campos crudos (nunca "undefined" ni "null")');
ok(PANTALLA.includes('iniciales(nombre)'), 'avatar con iniciales en circulo naranja');

ok(PANTALLA.includes("'Asistencia confirmada'"), 'cabecera: pill "Asistencia confirmada" (ok)');
ok(PANTALLA.includes("'Ya estabas registrado'"), 'ya_marcado usa el mismo diseño con su mensaje');
ok(PANTALLA.includes('bg-orange-500') && PANTALLA.includes('border-zinc-800 bg-zinc-900'),
    'tarjeta zinc-900 con borde zinc-800 y boton principal naranja');
ok(PANTALLA.includes('max-w-md') && PANTALLA.includes('bg-zinc-950'),
    'columna centrada max-w-md sobre zinc-950');

ok(PANTALLA.includes("'/alumno/mis-reservas'") && PANTALLA.includes('navigate(RUTA_MIS_RESERVAS)'),
    'boton Mis reservas -> /alumno/mis-reservas');
ok(PANTALLA.includes("'/alumno/mi-historial'") && PANTALLA.includes('navigate(RUTA_MI_HISTORIAL)'),
    'boton Mi historial -> /alumno/mi-historial');
ok(PANTALLA.includes("'/alumno/dashboard'") && PANTALLA.includes('navigate(RUTA_PANEL)'),
    'boton Ir a mi panel -> /alumno/dashboard');
ok(APP.includes('path="mis-reservas"'), 'App.jsx tiene la ruta mis-reservas');
ok(APP.includes('path="mi-historial"'), 'App.jsx tiene la ruta mi-historial');
ok(APP.includes('path="dashboard"'), 'App.jsx tiene la ruta dashboard');

ok(PANTALLA.includes('Inténtalo de nuevo'), 'el error habla en tuteo (Inténtalo)');
ok(!PANTALLA.includes('Intentalo'), 'no queda "Intentalo"');
ok(PANTALLA.includes("{ tipo: 'amb'") && PANTALLA.includes('border-yellow-500/50')
    && PANTALLA.includes('border-blue-500/50') && PANTALLA.includes('border-red-500/50'),
    'estados sin tarjeta: borde amarillo (ambiguo), azul (sin reserva/info) y rojo (error)');
ok(PANTALLA.includes('animate-spin rounded-full h-12 w-12 border-b-2 border-orange-500'),
    'estado cargando: el spinner naranja de siempre');

ok(CSS.includes('@keyframes aq-dibujar') && CSS.includes('prefers-reduced-motion: reduce'),
    'el anillo se dibuja una vez y respeta prefers-reduced-motion');
eq((CSS.match(/@keyframes/g) || []).length, 1, 'solo una animacion en el CSS del anillo');
ok(PANTALLA.includes('className="aq-anillo"') && PANTALLA.includes('strokeDasharray'),
    'el anillo SVG usa la clase animada y el arco naranja');

console.log(fallos === 0 ? '\nTODO OK' : `\n${fallos} FALLOS`);
process.exit(fallos === 0 ? 0 : 1);

