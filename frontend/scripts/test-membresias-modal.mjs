// Test aislado de las membresías del mes del Dashboard del admin y del detalle
// equivalente en Reportes.
//   Ejecutar:  node scripts/test-membresias-modal.mjs
//
// HISTORIA (por qué cambió): el Dashboard tenía un MODAL propio "Membresías del Mes"
// que abría la tarjeta "Membresías Mensuales" del bloque "Finanzas y negocio" y
// pintaba el listado crudo de `/reportes/` con filtros en el cliente. Ese commit
// borró el bloque repetido (Alumnos activos, Membresías, Ingreso neto, Ventas Bazar)
// y con él la tarjeta y su modal: la cifra única del mes es "Membresías vendidas"
// (Plata del mes), que abre su DESGLOSE (`/kpis/desglose/ingresos-membresia`), la
// misma fuente que Kpis. Las reglas puras de filtrado (`utils/membresiasMes.js`)
// siguen vivas porque las usa la tarjeta "Membresías del mes" de Reportes.
// El repo no tiene jsdom: se fija el CONTRATO de la pantalla real.
import { readFileSync } from 'node:fs';
// Reglas puras de los filtros (buscador, tipo de plan y orden por fecha).
import {
    FILTRO_PLAN_SIN_PRUEBA, FILTRO_PLAN_TODOS, esPlanPrueba, filtrarMembresias,
    ordenarMembresias, planesDe,
} from '../src/utils/membresiasMes.js';

let fallos = 0;
const ok = (valor, msg) => {
    if (valor) {
        console.log('  PASS  ' + msg);
    } else {
        fallos++;
        console.log('  FAIL  ' + msg);
    }
};
const eq = (obtenido, esperado, msg) => {
    const a = JSON.stringify(obtenido);
    const b = JSON.stringify(esperado);
    if (a === b) {
        console.log('  PASS  ' + msg);
    } else {
        fallos++;
        console.log(`  FAIL  ${msg}  (esperado: ${b} · obtenido: ${a})`);
    }
};

const leer = (rel) => readFileSync(new URL(rel, import.meta.url), 'utf8');
const dashboard = leer('../src/pages/admin/Dashboard.jsx');

// ── 1. El modal viejo y su tarjeta ya no están ──────────────────────────────
console.log('1. El modal viejo "Membresías del Mes" se retiró del Dashboard');
ok(!dashboard.includes('MODAL MEMBRESÍAS DEL MES'), 'no queda el modal en el Dashboard');
ok(!dashboard.includes('fidelizacionModal'), 'no quedan los estados del modal');
ok(!dashboard.includes('busquedaMembresias') && !dashboard.includes('planMembresias')
    && !dashboard.includes('ordenMembresias'), 'no quedan los filtros del listado crudo');
ok(!dashboard.includes("from '../../utils/membresiasMes'"),
    'el Dashboard ya no importa las reglas del listado (las usa Reportes)');
ok(!dashboard.includes('Membresías Mensuales'),
    'se fue la tarjeta "Membresías Mensuales" que abría ese modal');

// ── 2. La cifra única del mes es una tarjeta KpiCard con su desglose ─────────
console.log('2. "Membresías vendidas" con su desglose');
ok(dashboard.includes('label="Membresías vendidas"'),
    'el Dashboard tiene la tarjeta "Membresías vendidas"');
ok(dashboard.includes('titulo="Membresías vendidas"')
    && dashboard.includes('endpoint="/api/v1/kpis/desglose/ingresos-membresia"'),
    'abre el desglose de membresías (misma fuente que Kpis)');
ok(/abierto=\{panelActivo === 'membresias'\}[\s\S]{0,420}?<KpiDesgloseModal/.test(dashboard),
    'el desglose se ancla a su tarjeta (panelActivo === membresias)');
ok(dashboard.includes('cargas sin cobro'),
    'la línea de cargas sin cobro sigue a la vista (no se suma al total)');
ok(/role: 'button'/.test(leer('../src/components/kpis/KpiCard.jsx')),
    'la tarjeta es un botón accesible (role + teclado)');

// ── 3. Filtros del listado (reglas puras) ───────────────────────────────────
// El mes trae cientos de suscripciones: sin buscador no se encuentra a un alumno y
// las cuentas de "Prueba" (que no son ventas) se mezclan con las que sí lo son.
console.log('3. Filtros del listado');
const nombres = (filas) => filas.map((f) => f.alumno_nombre);
const FILAS = [
    { alumno_nombre: 'María González', plan_nombre: 'Mensual', fecha_inicio: '2026-10-05' },
    { alumno_nombre: 'ANA PÉREZ', plan_nombre: 'Prueba', fecha_inicio: '2026-10-21' },
    { alumno_nombre: 'Pedro Soto', plan_nombre: 'Trimestral', fecha_inicio: '2026-10-12' },
    { alumno_nombre: 'ana muñoz', plan_nombre: 'Plan de prueba gratis', fecha_inicio: '2026-10-02' },
    { alumno_nombre: 'Luis Rojas', plan_nombre: 'Mensual', fecha_inicio: '2026-10-18' },
    { alumno_nombre: 'Sin Fecha', plan_nombre: 'Mensual', fecha_inicio: null },
];

ok(esPlanPrueba('Prueba') && esPlanPrueba('Plan de prueba gratis') && esPlanPrueba('Clase de prueba'),
    '"Prueba" se reconoce sola o dentro de una frase');
ok(!esPlanPrueba('Mensual') && !esPlanPrueba('Pruebita') && !esPlanPrueba(null),
    'un plan normal (o "Pruebita") no es de prueba, y null no explota');
eq(nombres(filtrarMembresias(FILAS, { busqueda: 'ana' })).length, 2,
    'el buscador no distingue mayúsculas');
eq(nombres(filtrarMembresias(FILAS, { busqueda: 'maria' })), ['María González'],
    'el buscador ignora acentos');
eq(nombres(filtrarMembresias(FILAS, { busqueda: '  perez ' })), ['ANA PÉREZ'],
    'tolera espacios de sobra');
eq(nombres(filtrarMembresias(FILAS, { busqueda: 'zzz' })), [], 'sin coincidencias -> lista vacía');
eq(filtrarMembresias(FILAS, { busqueda: '   ' }).length, FILAS.length, 'sólo espacios no filtra');
eq(filtrarMembresias(FILAS, { plan: FILTRO_PLAN_TODOS }).length, FILAS.length,
    '"Todos los planes" no filtra');
eq(filtrarMembresias(FILAS, { plan: FILTRO_PLAN_SIN_PRUEBA }).length, 4,
    '"Sin pruebas" saca las dos cuentas de prueba');
ok(!filtrarMembresias(FILAS, { plan: FILTRO_PLAN_SIN_PRUEBA }).some((f) => esPlanPrueba(f.plan_nombre)),
    'ninguna fila que queda es de prueba');
eq(filtrarMembresias(FILAS, { plan: 'mensual' }).length, 3,
    'elegir un plan filtra por ese plan (sin distinguir mayúsculas)');
eq(nombres(filtrarMembresias(FILAS, { plan: 'Anual' })), [], 'un plan inexistente -> lista vacía');
eq(nombres(ordenarMembresias(FILAS)),
    ['ANA PÉREZ', 'Luis Rojas', 'Pedro Soto', 'María González', 'ana muñoz', 'Sin Fecha'],
    'por defecto: la más nueva arriba y la fila sin fecha al final');
eq(nombres(ordenarMembresias(FILAS, 'antigua')).at(0), 'ana muñoz',
    'el orden se puede invertir (más antigua arriba)');
eq(nombres(ordenarMembresias(FILAS, 'antigua')).at(-1), 'Sin Fecha',
    'la fila sin fecha queda al final en los dos órdenes');
const copia = ordenarMembresias(FILAS);
ok(copia !== FILAS && nombres(FILAS)[0] === 'María González',
    'ordenar devuelve otra lista y NO muta la del Dashboard');
eq(nombres(filtrarMembresias(FILAS, { busqueda: 'ana', orden: 'antigua' })),
    ['ana muñoz', 'ANA PÉREZ'], 'buscador + orden inverso se combinan');
eq(filtrarMembresias(FILAS, { busqueda: 'ana', plan: FILTRO_PLAN_SIN_PRUEBA }), [],
    'buscar + "Sin pruebas" puede quedar vacío (la UI muestra el aviso)');
eq(filtrarMembresias(FILAS, { plan: null }).length, FILAS.length, 'plan null equivale a "todos"');
eq(filtrarMembresias(null), [], 'sin datos -> lista vacía (no rompe)');
eq(filtrarMembresias([null, undefined]), [], 'filas nulas se descartan');
eq(planesDe(FILAS), ['Mensual', 'Plan de prueba gratis', 'Prueba', 'Trimestral'],
    'el select de planes sale de los datos, único y ordenado');
eq(planesDe([{ plan_nombre: 'Mensual' }, { plan_nombre: 'mensual' }, { plan_nombre: '  ' }]),
    ['Mensual'], 'planesDe no repite por mayúsculas ni devuelve vacíos');


// ── 4. El detalle "Membresías del mes" de Reportes sigue igual ───────────────
// El Dashboard y Reportes pintaban la MISMA lista (`suscripcionesMes` de `/reportes/`):
// el modal del Dashboard se fue, pero la tarjeta de Reportes conserva su tabla y sus
// filtros (es el único lugar donde queda el listado filtrable).
console.log('4. Detalle "Membresías del mes" en Reportes');
const reportes = leer('../src/pages/admin/Reportes.jsx');
const iniRep = reportes.indexOf('id="membresias-mes"');
const finRep = reportes.indexOf('{/* Resumen de Disciplinas */}', iniRep);
ok(iniRep >= 0 && finRep > iniRep, 'se encuentra la tarjeta "Membresías del mes" en Reportes');
const tarjeta = iniRep >= 0 && finRep > iniRep ? reportes.slice(iniRep, finRep) : '';
ok(/from '\.\.\/\.\.\/utils\/membresiasMes'/.test(reportes),
    'Reportes usa las reglas compartidas (no reimplementa el filtro)');
ok(/useMemo\(\(\) => filtrarMembresias\(/.test(reportes),
    'el filtrado está memoizado también en Reportes');
ok(/useMemo\(\(\) => planesDe\(/.test(reportes),
    'el select de planes sale de los datos del mes');
ok(tarjeta.includes('placeholder="Buscar alumno…"'), 'la tarjeta tiene buscador por alumno');
ok(tarjeta.includes('aria-label="Buscar alumno en las membresías del mes"'),
    'el buscador tiene nombre accesible');
ok(/<option value=\{FILTRO_PLAN_SIN_PRUEBA\}>Sin pruebas<\/option>/.test(tarjeta),
    'el select de plan ofrece "Sin pruebas"');
ok(/setOrdenMembresias\(\(o\) => \(o === 'reciente' \? 'antigua' : 'reciente'\)\)/.test(tarjeta),
    'el botón de orden alterna reciente/antigua');
ok(/membresiasVisibles\.map\(/.test(tarjeta), 'la tabla pinta la lista FILTRADA');
ok(!/suscripcionesMes\.map\(/.test(tarjeta),
    'la tarjeta ya no pinta el listado crudo del backend');
ok(/membresiasVisibles\.length !== totalMembresiasMes/.test(tarjeta),
    'la cabecera avisa cuántas quedan con los filtros');
ok(/Ninguna membresía coincide con los filtros\./.test(tarjeta)
    && /Limpiar filtros/.test(tarjeta), 'si no queda nada ofrece limpiar los filtros');
// 4c913583 alineó Reportes a "membresía pagada" (misma definición que KPIs/Dashboard).
ok(/totalMembresiasMes === 0 \?/.test(tarjeta) && /No hay membresías pagadas este mes\./.test(tarjeta),
    'un mes sin ventas tiene su propio mensaje (no "no coincide")');
ok(/membresias: 'membresias-mes'/.test(reportes),
    'la sección se puede enlazar con ?seccion=membresias');

if (fallos > 0) {
    console.log(`\n${fallos} chequeo(s) fallido(s)`);
    process.exit(1);
}
console.log('\nTodos los chequeos pasaron.');

