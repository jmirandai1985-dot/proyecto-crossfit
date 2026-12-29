// Test aislado del contador de cupos de la tarjeta de reserva móvil.
//   Ejecutar:  node scripts/test-contador-cupos.mjs
//
// Valida `contadorCupos` de `src/utils/grillaReserva.js`, SIN navegador ni
// framework:
//   1. "5 de 20 reservados" a la izquierda y "15 cupos" a la derecha;
//   2. singular "1 cupo" y "Sin cupos" cuando no quedan libres (llena);
//   3. nunca 0/0 ni NaN: cupo NULL (acceso libre), 0 o ausente -> null;
//   4. asistentes ausentes cuentan como 0 y un sobrecupo no da libres negativos.
import { register } from 'node:module';
import { readFileSync } from 'node:fs';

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

const { contadorCupos } = await import('../src/utils/grillaReserva.js');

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

// ── 1. Caso normal: 5 de 20 reservados, quedan 15 ───────────────────────────
{
    const c = contadorCupos({ cupo_maximo: 20, asistentes_confirmados: 5 });
    eq(c.textoIzquierda, '5 de 20 reservados', 'izquierda: "5 de 20 reservados"');
    eq(c.textoDerecha, '15 cupos', 'derecha: "15 cupos"');
    eq(c.libres, 15, 'libres = 15');
    eq(c.llena, false, 'con libres no está llena');
}

// ── 2. Singular ──────────────────────────────────────────────────────────────
{
    const c = contadorCupos({ cupo_maximo: 20, asistentes_confirmados: 19 });
    eq(c.textoDerecha, '1 cupo', 'con 1 libre se dice "1 cupo"');
}

// ── 3. Llena: "Sin cupos" ────────────────────────────────────────────────────
{
    const c = contadorCupos({ cupo_maximo: 20, asistentes_confirmados: 20 });
    eq(c.textoIzquierda, '20 de 20 reservados', 'izquierda sigue mostrando el total');
    eq(c.textoDerecha, 'Sin cupos', 'sin libres: "Sin cupos"');
    eq(c.llena, true, 'la barra queda en estado lleno');
    eq(c.libres, 0, 'libres = 0');
}

// ── 4. Nunca 0/0 ni NaN ──────────────────────────────────────────────────────
eq(contadorCupos({ cupo_maximo: null }), null, 'cupo NULL (acceso libre) -> sin contador');
eq(contadorCupos({ cupo_maximo: undefined }), null, 'cupo ausente -> sin contador');
eq(contadorCupos({ cupo_maximo: 0, asistentes_confirmados: 0 }), null, 'cupo 0 -> sin contador (no "0 de 0")');
eq(contadorCupos({}), null, 'clase sin datos -> sin contador');
eq(contadorCupos(null), null, 'clase nula -> sin contador');
eq(contadorCupos({ cupo_maximo: 'abc' }), null, 'cupo no numérico -> sin contador (no NaN)');

{
    const c = contadorCupos({ cupo_maximo: 12 });
    eq(c.textoIzquierda, '0 de 12 reservados', 'sin asistentes: "0 de 12 reservados"');
    eq(c.textoDerecha, '12 cupos', 'sin asistentes: libres = cupo total');
    ok(Number.isFinite(c.reservados) && Number.isFinite(c.libres), 'sin NaN');
}

// ── 5. Sobrecupo: libres no bajan de 0 ───────────────────────────────────────
{
    const c = contadorCupos({ cupo_maximo: 10, asistentes_confirmados: 13 });
    eq(c.libres, 0, 'sobrecupo: libres = 0 (no negativo)');
    eq(c.textoDerecha, 'Sin cupos', 'sobrecupo: "Sin cupos"');
    eq(c.llena, true, 'sobrecupo: barra llena');
}

// ── 6. La tarjeta móvil usa el contador junto a la barra ─────────────────────
const TARJETA = readFileSync(new URL('../src/components/GrillaReservaClasesMobile.jsx', import.meta.url), 'utf8');
ok(TARJETA.includes('contadorCupos(clase)'), 'la tarjeta calcula el contador con el util');
ok(TARJETA.includes('className="ocup-bloque"'), 'contador pegado a la barra en el mismo bloque');
ok(TARJETA.includes('{contador.textoIzquierda}') && TARJETA.includes('{contador.textoDerecha}'),
    'pinta el texto izquierdo y el de cupos libres');
ok(TARJETA.includes('asistentesDeGrupo(') && TARJETA.includes('fraseAsistentes('),
    'la lógica de quién reservó (nombres) sigue igual');
ok(TARJETA.includes('filtrarPorFranja(clasesFiltradas, franjaFiltro)'),
    'el filtro de franja sigue igual');

console.log(fallos === 0 ? '\nTODO OK' : `\n${fallos} FALLOS`);
process.exit(fallos === 0 ? 0 : 1);
