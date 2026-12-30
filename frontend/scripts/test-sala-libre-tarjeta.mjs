// Test aislado del texto del coach en la tarjeta de reserva movil ("Sala libre").
//   Ejecutar:  node scripts/test-sala-libre-tarjeta.mjs
//
// Valida `textoCoachClase` de `src/utils/grillaReserva.js` (logica pura), que
// `agruparClasesRepetidas` conserva el `sala_libre` del representante y que la
// tarjeta (`GrillaReservaClasesMobile.jsx`) usa el helper y no agrega
// "acceso libre" cuando la clase es sala libre.
import { register } from 'node:module';
import { readFileSync } from 'node:fs';

// `src/utils/grillaReserva.js` importa `./fecha` SIN extension (lo resuelve Vite, no
// Node ESM). Se registra un hook de resolucion minimo para cargar el util REAL.
register('data:text/javascript,' + encodeURIComponent([
    'export async function resolve(specifier, context, nextResolve) {',
    '    try {',
    '        return await nextResolve(specifier, context);',
    '    } catch (error) {',
    "        const relativo = specifier.startsWith('.');",
    '        const conExtension = /\\.[cm]?js$/.test(specifier);',
    '        if (!relativo || conExtension) throw error;',
    "        return nextResolve(specifier + '.js', context);",
    '    }',
    '}',
].join('\n')));

const { textoCoachClase, agruparClasesRepetidas } =
    await import('../src/utils/grillaReserva.js');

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

// ── 1. Texto del coach ───────────────────────────────────────────────────────
eq(textoCoachClase({ sala_libre: true, coach_nombre: 'Pepe Coach' }), 'Sala libre',
    'sala libre con nombre de respaldo -> "Sala libre"');
eq(textoCoachClase({ sala_libre: true, coach_nombre: null }), 'Sala libre',
    'sala libre sin coach -> "Sala libre"');
eq(textoCoachClase({ sala_libre: false, coach_nombre: 'Pepe Coach' }), 'Con Pepe Coach',
    'con coach -> "Con X"');
eq(textoCoachClase({ sala_libre: false, coach_nombre: null }), 'Sin coach asignado',
    'sin coach -> "Sin coach asignado"');
eq(textoCoachClase({ coach_nombre: 'Pepe Coach' }), 'Con Pepe Coach',
    'sin la bandera sala_libre se comporta como hoy');
eq(textoCoachClase({}), 'Sin coach asignado', 'objeto sin datos -> "Sin coach asignado"');
eq(textoCoachClase(null), 'Sin coach asignado', 'clase nula -> "Sin coach asignado"');

// ── 2. Grilla agrupada: manda el sala_libre del representante ───────────────
const base = {
    disciplina_nombre: 'Open Box', hora_inicio: '19:00:00', hora_fin: '20:00:00',
    coach_nombre: null, wod_id: null,
};
const grupo = agruparClasesRepetidas([
    { ...base, id: 1, sala_libre: true },
    { ...base, id: 2, sala_libre: false },
]);
eq(grupo.length, 1, 'mismo horario -> una sola tarjeta');
eq(grupo[0].sala_libre, true, 'sala_libre del representante manda');
eq(textoCoachClase(grupo[0]), 'Sala libre', 'la tarjeta agrupada muestra "Sala libre"');

// ── 3. Contrato de la tarjeta movil ─────────────────────────────────────────
const TARJETA = readFileSync(
    new URL('../src/components/GrillaReservaClasesMobile.jsx', import.meta.url), 'utf8');
ok(TARJETA.includes('textoCoachClase(clase)'),
    'la tarjeta arma coachTexto con textoCoachClase(clase)');
ok(!TARJETA.includes('const coachTexto = clase.coach_nombre'),
    'ya no arma el texto del coach a mano');
ok(TARJETA.includes('sinTope && clase.sala_libre !== true'),
    'sala libre sin cupo maximo no agrega "acceso libre"');
ok(TARJETA.includes('contadorCupos(clase)') && TARJETA.includes('asistentesDeGrupo('),
    'el contador de cupos y la lista de asistentes siguen igual');

console.log(fallos === 0 ? '\nTODO OK' : `\n${fallos} FALLOS`);
process.exit(fallos === 0 ? 0 : 1);
