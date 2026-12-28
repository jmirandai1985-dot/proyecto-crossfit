// Test aislado de los asistentes de la grilla móvil de reserva.
//   Ejecutar:  node scripts/test-asistentes-reserva.mjs
//
// Valida `asistentesDeGrupo`, `fraseAsistentes` e `inicialesNombre` de
// `src/utils/grillaReserva.js`, SIN navegador ni framework:
//   1. une los asistentes de TODAS las clases del grupo (una por coach) sin
//      duplicar por `alumno_id`;
//   2. "Tú" (el usuario conectado) queda primero; el resto en orden de llegada;
//   3. la frase de 0 / 1 / 2 / 3+ personas, con "Tú" cuando corresponde;
//   4. no muta el mapa ni las listas que vienen de la API.
import { register } from 'node:module';

// `src/utils/grillaReserva.js` importa `./fecha` SIN extensión (lo resuelve Vite, no
// Node ESM). Se registra un hook de resolución mínimo para poder cargar el util REAL
// desde este script: no se toca el código de producción ni se duplica la función.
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

const { asistentesDeGrupo, fraseAsistentes, inicialesNombre } =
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

// Clases mínimas: los campos que usa el agrupado (disciplina + horario).
const clase = (extra) => ({
    id: 1,
    disciplina_nombre: 'CrossFit',
    hora_inicio: '18:00:00',
    hora_fin: '19:00:00',
    ...extra,
});

// Grupo de DOS clases repetidas (una por coach) + una clase de otra hora.
const representante = clase({ id: 10, coach_nombre: 'Carla' });
const mismaHora = clase({ id: 11, coach_nombre: 'Diego' });
const otraHora = clase({ id: 12, hora_inicio: '19:00:00', hora_fin: '20:00:00' });
const dia = [representante, mismaHora, otraHora];
const mapa = {
    10: [
        { alumno_id: 2, nombre: 'Diego Soto' },
        { alumno_id: 3, nombre: 'Ana Pérez' },
    ],
    11: [
        { alumno_id: 4, nombre: 'Camila Rojas' },
        { alumno_id: 2, nombre: 'Diego Soto' },   // repetido entre las dos clases
    ],
    12: [{ alumno_id: 5, nombre: 'Otro Grupo' }],
};

// ── 1. Unión de TODO el grupo, sin duplicados y en orden de llegada ─────────
{
    const lista = asistentesDeGrupo(dia, representante, mapa, null);
    eq(lista.map((a) => a.alumno_id).join(','), '2,3,4',
        'une las dos clases del grupo sin duplicar por alumno_id');
    eq(lista.map((a) => a.nombre).join(' | '), 'Diego Soto | Ana Pérez | Camila Rojas',
        'conserva el orden de llegada (fecha_reserva)');
    ok(!lista.some((a) => a.alumno_id === 5),
        'no trae asistentes de una clase de otra hora');
}

// ── 2. "Tú" primero, resto en orden de llegada ──────────────────────────────
{
    const lista = asistentesDeGrupo(dia, representante, mapa, 4);
    eq(lista.map((a) => a.alumno_id).join(','), '4,2,3',
        'el propio usuario (Tú) queda primero aunque haya reservado después');
    const porIdTexto = asistentesDeGrupo(dia, representante, mapa, '4');
    eq(porIdTexto.map((a) => a.alumno_id).join(','), '4,2,3',
        'acepta el id como texto (viene del JSON/localStorage)');
}

// ── 3. No muta el mapa ni las listas de la API ──────────────────────────────
{
    const copiaMapa = JSON.stringify(mapa);
    const lista10 = mapa[10];
    const lista11 = mapa[11];
    const resultado = asistentesDeGrupo(dia, representante, mapa, 4);

    eq(JSON.stringify(mapa), copiaMapa, 'el mapa original queda intacto');
    ok(mapa[10] === lista10 && mapa[11] === lista11,
        'las listas originales no se reemplazan');
    ok(resultado[0] !== mapa[11][0], 'los asistentes devueltos son copias');
}

// ── 4. Casos borde del grupo ────────────────────────────────────────────────
{
    eq(asistentesDeGrupo(dia, representante, {}, null).length, 0,
        'sin asistentes en el mapa -> lista vacía');
    eq(asistentesDeGrupo(dia, null, mapa, null).length, 0,
        'sin clase representante -> lista vacía (no rompe)');
    eq(asistentesDeGrupo([], representante, mapa, null).map((a) => a.alumno_id).join(','),
        '2,3', 'si la lista del día no lo trae, usa el representante');
}

// ── 5. Frase de la fila: 0 / 1 / 2 / 3+ personas ───────────────────────────
{
    const camila = { alumno_id: 1, nombre: 'Camila Rojas' };
    const diego = { alumno_id: 2, nombre: 'Diego Soto' };
    const sofia = { alumno_id: 3, nombre: 'Sofía Paz' };

    eq(fraseAsistentes([], null), 'Sé el primero en reservar',
        'sin asistentes invita a reservar');
    eq(fraseAsistentes([camila], null), 'Camila Rojas va',
        'una persona: "Nombre va"');
    eq(fraseAsistentes([camila], 1), 'Tú vas',
        'una persona y es el propio usuario: "Tú vas"');
    eq(fraseAsistentes([camila, diego], null), 'Camila Rojas y Diego Soto',
        'dos personas: "Nombre y Nombre"');
    eq(fraseAsistentes([camila, diego], 2), 'Tú y Camila Rojas',
        'dos personas con el propio usuario: empieza con "Tú"');
    eq(fraseAsistentes([camila, diego, sofia], null),
        'Camila Rojas, Diego Soto y 1 más',
        'tres personas: nombres y cuántos más');
    eq(fraseAsistentes([camila, diego, sofia, { alumno_id: 4, nombre: 'Luis Vera' }], null),
        'Camila Rojas, Diego Soto y 2 más',
        'cuatro personas: N más = total - 2');
    eq(fraseAsistentes([camila, diego, sofia], 3),
        'Tú, Camila Rojas y 1 más',
        'tres o más con el propio usuario: la frase empieza con "Tú"');
    eq(fraseAsistentes([{ alumno_id: 9, nombre: '  ' }], null), 'Alumno va',
        'nombre vacío cae a "Alumno"');

    // No muta la lista recibida (la API la entrega ordenada).
    const original = [camila, diego];
    fraseAsistentes(original, 2);
    eq(original.map((a) => a.alumno_id).join(','), '1,2',
        'fraseAsistentes no reordena la lista original');
}

// ── 6. Iniciales del avatar circular ────────────────────────────────────────
{
    eq(inicialesNombre('Camila Rojas'), 'CR', 'nombre y apellido -> dos iniciales');
    eq(inicialesNombre('camila rojas soto'), 'CR', 'solo las dos primeras palabras');
    eq(inicialesNombre('Camila'), 'C', 'un solo nombre -> una inicial');
    eq(inicialesNombre(''), '?', 'sin nombre -> "?"');
    eq(inicialesNombre(null), '?', 'null no rompe');
}

console.log('\n' + (fallos === 0 ? 'TODO OK' : `${fallos} FALLO(S)`));
process.exit(fallos === 0 ? 0 : 1);
