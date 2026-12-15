// Test aislado de los comparadores de disciplinas (sin BD ni navegador).
//   Ejecutar:  node scripts/test-disciplinas.mjs
//
// 1. normalizarDisciplina / esInsignia funcionan con los nombres reales de
//    produccion aunque cambien capitalizacion, espacios o tildes.
// 2. Guard de fuente: el dashboard ya no compara 'CrossFit' exacto en SQL
//    (usa LOWER(TRIM(d.nombre))).
import { readFileSync } from 'node:fs';
import { esInsignia, normalizarDisciplina } from '../src/utils/disciplinas.js';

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

console.log('== 1. normalizarDisciplina ==');
eq(normalizarDisciplina('crossfit'), 'crossfit', 'crossfit -> crossfit');
eq(normalizarDisciplina('CrossFit'), 'crossfit', 'CrossFit -> crossfit');
eq(normalizarDisciplina(' CROSSFIT '), 'crossfit', '" CROSSFIT " -> crossfit (trim + minusculas)');
eq(normalizarDisciplina('Levantamiento Olimpico'), 'levantamiento olimpico',
    'Levantamiento Olimpico -> levantamiento olimpico');
eq(normalizarDisciplina('Levantamiento Olímpico'), 'levantamiento olimpico',
    'Levantamiento Olímpico -> levantamiento olimpico (sin tilde)');
eq(normalizarDisciplina('  Open   Box '), 'open box', 'espacios multiples se colapsan');
eq(normalizarDisciplina(null), '', 'null -> cadena vacia');
eq(normalizarDisciplina(undefined), '', 'undefined -> cadena vacia');

console.log('== 2. esInsignia ==');
ok(esInsignia('crossfit'), 'crossfit es insignia');
ok(esInsignia('CrossFit'), 'CrossFit es insignia');
ok(esInsignia(' CROSSFIT '), '" CROSSFIT " es insignia');
ok(!esInsignia('Clase Intensiva Sabado'), 'Clase Intensiva Sabado NO es insignia');
ok(!esInsignia('Crossfit Extendido'), 'Crossfit Extendido NO es insignia');
ok(!esInsignia('Levantamiento Olimpico'), 'Levantamiento no es insignia');
ok(!esInsignia(''), 'vacio no es insignia');
ok(!esInsignia(null), 'null no es insignia');

console.log('== 3. Guard de fuente: dashboard.py compara normalizado ==');
const DASHBOARD = readFileSync(
    new URL('../../backend/app/api/v1/dashboard.py', import.meta.url), 'utf8');
ok(!DASHBOARD.includes("d.nombre = 'CrossFit'"),
    'dashboard.py ya no compara d.nombre = \'CrossFit\' exacto');
ok(!DASHBOARD.includes("d.nombre LIKE 'Levantamiento%'"),
    'dashboard.py ya no compara el LIKE sin normalizar');
ok(DASHBOARD.includes("LOWER(TRIM(d.nombre)) = 'crossfit'"),
    'dashboard.py compara LOWER(TRIM(d.nombre)) = \'crossfit\'');
ok(DASHBOARD.includes("LOWER(TRIM(d.nombre)) LIKE 'levantamiento%'"),
    'dashboard.py compara LOWER(TRIM(d.nombre)) LIKE \'levantamiento%\'');

if (fallos > 0) {
    console.log(`\n${fallos} chequeo(s) fallido(s)`);
    process.exit(1);
}
console.log('\nTodos los chequeos pasaron.');
