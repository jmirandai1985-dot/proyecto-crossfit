// Test aislado del agrupado de la grilla de reserva del alumno.
//   Ejecutar:  node scripts/test-agrupar-clases.mjs
//
// POR QUÉ EXISTE: un mismo (disciplina, hora_inicio, hora_fin) puede tener VARIAS
// clases —una por coach—. La grilla pinta UN representante y la reserva usa SU `id`,
// así que el representante tiene que ser el registro que trae el WOD (y el coach):
// si se quedaba el primero, la tarjeta decía "Coach por confirmar" y no mostraba WOD.
// Se valida acá:
//   1. la prioridad (WOD > coach > primero) dentro del grupo;
//   2. que el representante conserve SUS campos (no se mezclen dos registros);
//   3. que la clave de agrupación siga siendo disciplina + hora inicio + hora fin;
//   4. que devuelva copias y no mute la lista original;
//   5. que `separarClasesPorFranja` siga usando ese representante.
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

const { agruparClasesRepetidas, separarClasesPorFranja } =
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

// Clase mínima: los campos que usa la grilla y el agrupado.
const clase = (extra) => ({
    id: 1,
    disciplina_nombre: 'CrossFit',
    hora_inicio: '18:00:00',
    hora_fin: '19:00:00',
    coach_nombre: null,
    wod_id: null,
    wod_titulo: '',
    ...extra,
});

// ── 1. Sin WOD ni coach en la primera: gana la segunda, que tiene todo ──────
{
    const primera = clase({ id: 11 });
    const segunda = clase({
        id: 12, coach_nombre: 'Carla', wod_id: 99, wod_titulo: 'Fuerza A',
    });

    const grupo = agruparClasesRepetidas([primera, segunda]);

    eq(grupo.length, 1, 'mismo horario => UNA fila');
    eq(grupo[0].id, 12, 'el representante es la clase que tiene WOD y coach');
    eq(grupo[0].wod_id, 99, 'y el WOD es el SUYO (no una mezcla de registros)');
    eq(grupo[0].coach_nombre, 'Carla', 'y el coach también es el suyo');
    eq(grupo[0].wod_titulo, 'Fuerza A', 'la grilla puede mostrar el título del WOD');
}

// ── 2. Sin WOD ni coach en ninguna: se conserva la primera ─────────────────
{
    const grupo = agruparClasesRepetidas([clase({ id: 21 }), clase({ id: 22 })]);

    eq(grupo.length, 1, 'sin WOD ni coach también es una sola fila');
    eq(grupo[0].id, 21, 'sin WOD ni coach se queda la PRIMERA (comportamiento actual)');
}

// ── 3. Ninguna tiene WOD pero una tiene coach: gana la del coach ───────────
{
    const grupo = agruparClasesRepetidas(
        [clase({ id: 31 }), clase({ id: 32, coach_nombre: 'Diego' })]);

    eq(grupo[0].id, 32, 'sin WOD, gana la que tiene coach');
}

// ── 4. Un grupo de UNA sola clase no cambia (y se devuelve copiada) ────────
{
    const solo = clase({
        id: 41, coach_nombre: 'Eva', wod_id: 7, wod_titulo: 'WOD del día',
    });

    const grupo = agruparClasesRepetidas([solo]);

    eq(grupo.length, 1, 'una sola clase => una fila');
    eq(grupo[0].id, 41, 'conserva su id (la reserva apunta ahí)');
    eq(grupo[0].hora_inicio, '18:00:00', 'y su horario');
    eq(grupo[0].coach_nombre, 'Eva', 'y su coach');
    ok(grupo[0] !== solo, 'devuelve una COPIA del objeto');
}

// ── 5. No muta la entrada ─────────────────────────────────────────────────
{
    const primera = clase({ id: 51 });
    const segunda = clase({ id: 52, coach_nombre: 'Fede', wod_id: 8 });
    const entrada = [primera, segunda];

    agruparClasesRepetidas(entrada);

    eq(entrada.length, 2, 'la lista original sigue con sus dos clases');
    eq(primera.wod_id, null, 'el primer objeto original no se toca');
    eq(segunda.coach_nombre, 'Fede', 'el segundo objeto original tampoco');
}

// ── 6. La clave de agrupación NO cambió ───────────────────────────────────
{
    const mismoHorario = clase({ id: 61 });
    const otraHora = clase({ id: 62, hora_inicio: '19:00:00' });
    const otraDisciplina = clase({ id: 63, disciplina_nombre: 'Gymnastics' });

    eq(agruparClasesRepetidas([mismoHorario, otraHora, otraDisciplina]).length, 3,
        'disciplina + hora_inicio + hora_fin siguen definiendo el grupo');
}

// ── 7. `separarClasesPorFranja` recibe el representante correcto ──────────
{
    const { manana, tarde } = separarClasesPorFranja([
        clase({ id: 71, hora_inicio: '09:00:00', hora_fin: '10:00:00' }),
        clase({
            id: 72, hora_inicio: '09:00:00', hora_fin: '10:00:00',
            coach_nombre: 'Gabi', wod_id: 5,
        }),
        clase({ id: 73, hora_inicio: '18:00:00', hora_fin: '19:00:00' }),
    ]);

    eq(manana.length, 1, 'mañana: una sola fila');
    eq(manana[0].id, 72, 'y es la clase con WOD/coach');
    eq(tarde.length, 1, 'tarde: una sola fila');
}


console.log('\n' + (fallos === 0 ? 'TODO OK' : `${fallos} FALLO(S)`));
process.exit(fallos === 0 ? 0 : 1);
