// Test aislado del nombre del plan en Admin -> Alumnos.
//   Ejecutar:  node scripts/test-alumnos-plan-nombre.mjs
//
// Fija dos cosas:
//   1. `nombrePlan` resuelve el nombre aunque el plan esté inactivo
//      (`activo=false`); el fallback "Plan ID N" aparece solo si el plan no
//      existe en absoluto en el catálogo recibido.
//   2. `pages/admin/Alumnos.jsx` pide el catálogo COMPLETO con `usePlanes()`
//      (GET /api/v1/planes), no solo los activos.
import { readFileSync } from 'node:fs';
import { nombrePlan } from '../src/utils/alumnos.js';

const leer = (rel) => readFileSync(new URL(rel, import.meta.url), 'utf8');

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

console.log('== 1. nombrePlan con planes activos e inactivos ==');
const catalogo = [
    { id: 26, nombre: 'Plan Mensual', activo: false },
    { id: 31, nombre: 'Plan Libre', activo: false },
    { id: 40, nombre: 'Plan Vigente', activo: true },
];
eq(nombrePlan(catalogo, 31), 'Plan Libre',
    'un plan con activo=false igual resuelve su nombre');
eq(nombrePlan(catalogo, 26), 'Plan Mensual',
    'otro plan inactivo también resuelve su nombre');
eq(nombrePlan(catalogo, 40), 'Plan Vigente',
    'un plan activo sigue resolviendo su nombre');
eq(nombrePlan(catalogo, 999), 'Plan ID 999',
    'solo si el plan no existe en absoluto se usa el fallback');
eq(nombrePlan([], 999), 'Plan ID 999',
    'catálogo vacío cae al fallback');
eq(nombrePlan(undefined, 999), 'Plan ID 999',
    'catálogo ausente cae al fallback sin romper');

console.log('== 2. Guard de fuente de Alumnos.jsx ==');
const alumnos = leer('../src/pages/admin/Alumnos.jsx');
ok(/usePlanes\s*\(/.test(alumnos), 'Alumnos.jsx usa usePlanes()');
ok(!/usePlanesActivos/.test(alumnos),
    'Alumnos.jsx ya no usa usePlanesActivos (perdería los planes inactivos)');
ok(/const \{ data: planesData \} = usePlanes\(\);/.test(alumnos),
    'el catálogo de planes se pide con usePlanes()');
ok(/nombrePlan\(planes,\s*sus\.plan_id\)/.test(alumnos),
    'la columna Plan Activo resuelve el nombre con nombrePlan');

console.log('== 3. Guard de fuente de AlumnoFichaModal.jsx ==');
const fichaModal = leer('../src/components/AlumnoFichaModal.jsx');
ok(/api\.get\('\/api\/v1\/planes'\)/.test(fichaModal),
    'AlumnoFichaModal pide el catálogo completo de planes (sin filtro activo)');
ok(!/params:\s*\{\s*activo:\s*true\s*\}/.test(fichaModal),
    'AlumnoFichaModal ya no filtra /planes por activo=true');
ok(fichaModal.includes('planActivo ? planActivo.nombre : `Plan ID ${suscripcion.plan_id}`'),
    'AlumnoFichaModal usa el nombre del catálogo y el ID solo si no existe');
ok(!/planesActivos|p\.activo|activo !== false/.test(fichaModal),
    'AlumnoFichaModal no tiene selector de plan nuevo que filtre activos');

console.log('== 4. Guard de fuente de PagoRecurrentePanel.jsx ==');
const pagoRecurrente = leer('../src/components/PagoRecurrentePanel.jsx');
ok(/usePlanes\s*\(/.test(pagoRecurrente) && !/usePlanesActivos/.test(pagoRecurrente),
    'PagoRecurrentePanel usa usePlanes() y no usePlanesActivos');
ok(/const \{ data: planesData \} = usePlanes\(\);/.test(pagoRecurrente),
    'PagoRecurrentePanel pide el catálogo completo con usePlanes()');
ok(pagoRecurrente.includes('plan ? plan.nombre : `Plan ID ${s.plan_id}`'),
    'PagoRecurrentePanel usa el nombre del catálogo y el ID solo si no existe');
ok(!/planesActivos|p\.activo|activo !== false/.test(pagoRecurrente),
    'PagoRecurrentePanel no tiene selector de plan nuevo que filtre activos');

console.log('\n' + (fallos === 0 ? 'TODO OK' : `${fallos} FALLO(S)`));
process.exit(fallos === 0 ? 0 : 1);
