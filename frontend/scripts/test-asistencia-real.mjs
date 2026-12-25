// Test aislado de "Asistencia real" con "Sin datos" y clicable (Dashboard admin):
//   Ejecutar: node scripts/test-asistencia-real.mjs
//
// Fija:
//   1. Textos puros (`utils/formato`): null -> "Sin datos" y la nota
//      "Calculado con las N clases con asistencia marcada de M realizadas".
//   2. `useResumenAdmin`: asistenciaReal null-able y la base que expone.
//   3. Tarjeta clicable en escritorio (Dashboard + TarjetaConPanel +
//      alternarPanel) y en celular (InicioMobileAdmin + TarjetaMovilConPanel).
//   4. Panel único `PanelAsistenciaReal.jsx`: valor o "Sin datos", base,
//      definición simple y nota de cálculo (sin aviso de umbral de cobertura).
//   5. Kpis.jsx: las tarjetas "Asistencia real" muestran "Sin datos" con null.
import { readFileSync, existsSync } from 'node:fs';
import { formatPorcentaje, textoOcupacion } from '../src/utils/formato.js';

const leer = (rel) => readFileSync(new URL(rel, import.meta.url), 'utf8');

let fallos = 0;
const eq = (obtenido, esperado, msg) => {
    const a = JSON.stringify(obtenido);
    const b = JSON.stringify(esperado);
    if (a === b) console.log('  PASS  ' + msg);
    else {
        fallos++;
        console.log(`  FAIL  ${msg}  (esperado: ${b} · obtenido: ${a})`);
    }
};
const ok = (cond, msg) => eq(Boolean(cond), true, msg);
const coincide = (fuente, patron, msg) => ok(patron.test(fuente), msg);

const resumenSrc = leer('../src/components/dashboard/useResumenAdmin.js');
const dashboardSrc = leer('../src/pages/admin/Dashboard.jsx');
const movilSrc = leer('../src/pages/admin/InicioMobileAdmin.jsx');
const kpisSrc = leer('../src/pages/admin/Kpis.jsx');
const panelRel = '../src/components/dashboard/PanelAsistenciaReal.jsx';

console.log('== 1. Formato: Sin datos y base ==');
eq(formatPorcentaje(null), 'Sin datos', 'formatPorcentaje(null) = "Sin datos"');
eq(textoOcupacion(null, 5, 20),
    'Calculado con las 5 clases con asistencia marcada de 20 realizadas',
    'sin datos: nota de cálculo (sin aviso de umbral)');
eq(textoOcupacion(60, 5, 20),
    '60% · Calculado con las 5 clases con asistencia marcada de 20 realizadas',
    'con datos: porcentaje y nota de cálculo');

console.log('\n== 2. useResumenAdmin: null y base ==');
coincide(resumenSrc, /const asistenciaReal = numOrNull\(datos\.mesCurso\?\.asistencia_promedio\)/,
    'asistenciaReal pasa a null cuando el backend manda None');
for (const campo of ['asistentes', 'reservas_confirmadas', 'reservas_marcadas',
    'clases_realizadas', 'clases_con_asistencia']) {
    coincide(resumenSrc, new RegExp(`datos\\.mesCurso\\.${campo}`),
        `expone la base: ${campo}`);
}
coincide(resumenSrc, /const asistenciaDetalle = datos\.mesCurso \? \{/,
    'agrupa la base en asistenciaDetalle');
coincide(resumenSrc, /\n\s*asistenciaDetalle,/, 'devuelve asistenciaDetalle en el hook');

console.log('\n== 3. Tarjeta clicable en escritorio y celular ==');
ok(existsSync(new URL(panelRel, import.meta.url)), 'existe PanelAsistenciaReal.jsx');
coincide(dashboardSrc, /import \{ PanelAsistenciaReal \} from '\.\.\/\.\.\/components\/dashboard\/PanelAsistenciaReal'/,
    'Dashboard importa el panel compartido');
coincide(dashboardSrc, /abierto=\{panelActivo === 'asistencia'\}/,
    'Dashboard abre el panel con panelActivo');
coincide(dashboardSrc, /<PanelAsistenciaReal[\s\S]{0,220}?valor=\{resumenAdmin\.asistenciaReal\}[\s\S]{0,160}?detalle=\{resumenAdmin\.asistenciaDetalle\}/,
    'Dashboard pasa valor y base al panel');
coincide(dashboardSrc, /onClick=\{\(\) => alternarPanel\('asistencia'\)\}[\s\S]{0,160}?data-testid="cifra-asistencia-real"/,
    'la cifra de asistencia real es tocable y abre su panel');
coincide(dashboardSrc, /data-testid="cifra-asistencia-real"[\s\S]{0,700}?\{formatPorcentaje\(resumenAdmin\.asistenciaReal\)\}/,
    'la cifra de asistencia real pinta el porcentaje (o "Sin datos")');
coincide(dashboardSrc, /textoOcupacion\(\s*resumenAdmin\.asistenciaReal,\s*resumenAdmin\.asistenciaDetalle\?\.clases_con_asistencia,\s*resumenAdmin\.asistenciaDetalle\?\.clases_realizadas,?\s*\)/,
    'subtexto de escritorio con la base (textoOcupacion)');
ok(!/asistencias marcadas ÷ reservas confirmadas/.test(dashboardSrc),
    'ya no muestra el texto técnico viejo en la tarjeta');

coincide(movilSrc, /import \{ PanelAsistenciaReal \} from '\.\.\/\.\.\/components\/dashboard\/PanelAsistenciaReal'/,
    'InicioMobileAdmin importa el panel compartido');
coincide(movilSrc, /const \[mostrarAsistencia, setMostrarAsistencia\] = useState\(false\)/,
    'estado propio para abrir el panel en celular');
coincide(movilSrc, /<TarjetaMovilConPanel[\s\S]{0,160}?abierto=\{mostrarAsistencia\}[\s\S]{0,260}?<PanelAsistenciaReal[\s\S]{0,200}?valor=\{resumenAdmin\.asistenciaReal\}/,
    'celular usa TarjetaMovilConPanel con PanelAsistenciaReal');
coincide(movilSrc, /data-testid="cifra-asistencia-real"[\s\S]{0,260}?onClick=\{\(\) => setMostrarAsistencia\(\(v\) => !v\)\}/,
    'la cifra de asistencia real del celular es tocable y abre su hoja');
coincide(movilSrc, /data-testid="cifra-asistencia-real"[\s\S]{0,600}?cifraMes\(resumenAdmin\.errores\.mensual, resumenAdmin\.cargando, resumenAdmin\.asistenciaReal\)/,
    'la cifra del celular usa la misma regla de error/carga que el resto de las tarjetas');
coincide(movilSrc, /textoOcupacion\(\s*resumenAdmin\.asistenciaReal,\s*resumenAdmin\.asistenciaDetalle\?\.clases_con_asistencia,\s*resumenAdmin\.asistenciaDetalle\?\.clases_realizadas,?\s*\)/,
    'subtexto de celular con la base (textoOcupacion)');
ok(dashboardSrc.includes('asistencia real sobre cupo de las clases con asistencia marcada'),
    'subtítulo de escritorio: asistencia real sobre cupo de las clases con asistencia marcada');
ok(movilSrc.includes('Asistencia real sobre cupo de las clases con asistencia marcada (mes en curso)'),
    'subtítulo de celular: mismo texto que escritorio');

console.log('\n== 4. PanelAsistenciaReal: con datos y sin datos ==');
const panelSrc = leer(panelRel);
coincide(panelSrc, /import \{ PanelDetalle \} from '\.\/PanelesNegocio'/,
    'reutiliza el envoltorio PanelDetalle de los paneles del Dashboard');
coincide(panelSrc, /const sinDatos = valor === null \|\| valor === undefined/,
    'detecta "Sin datos" cuando el valor es null');
coincide(panelSrc, /\{formatPorcentaje\(sinDatos \? null : valor\)\}/,
    'muestra el porcentaje o "Sin datos" con formatPorcentaje');
coincide(panelSrc, /Asistencia marcada en \{clasesConAsistencia\} de \{clasesRealizadas\} clases;[\s\S]{0,120}?\{asistentes\} asistencias marcadas de \{reservasConfirmadas\} reservas confirmadas/,
    'base: "Asistencia marcada en X de Y clases; Z asistencias marcadas de W reservas confirmadas"');
coincide(panelSrc, /Mide cuántos de los que reservaron realmente asistieron, solo en las clases ya realizadas con asistencia marcada del mes\. No es la ocupación\./,
    'definición en lenguaje simple (no es la ocupación)');
coincide(panelSrc, /data-testid="panel-asistencia-real-nota"[\s\S]{0,220}?textoOcupacion\(/,
    'nota de cálculo visible (Calculado con las N clases...)');
ok(!panelSrc.includes('TEXTO_UMBRAL_ASISTENCIA_REAL') && !panelSrc.includes('mitad de las clases'),
    'se fue el aviso de umbral de cobertura');
coincide(panelSrc, /detalle\?\.reservas_marcadas \?\? detalle\?\.reservas_confirmadas/,
    'la base usa las reservas confirmadas de las clases marcadas');
ok(!/\/api\/|asistencia_promedio|endpoint/i.test(panelSrc),
    'el panel no muestra endpoints ni nombres técnicos');
ok(!/[\u{1F300}-\u{1FAFF}]/u.test(panelSrc), 'sin emojis en el panel');

console.log('\n== 5. Kpis.jsx: Asistencia real con "Sin datos" ==');
coincide(kpisSrc, /<KpiCard label="Asistencia real"[\s\S]{0,260}?numOrNull\(mes\.asistencia_promedio\) === null \? 'Sin datos' : numOrNull\(mes\.asistencia_promedio\)[\s\S]{0,500}?verKpiMensual\('mensual:asistencia_promedio'/,
    'pestaña Mensual: muestra "Sin datos" con null y conserva su detalle');
coincide(kpisSrc, /value=\{asistenciaBi === null \? 'Sin datos' : asistenciaBi\}/,
    'BI: muestra "Sin datos" cuando asistencia_promedio es null');
coincide(kpisSrc, /label="Asistencia promedio"[\s\S]{0,220}?numOrNull\(mesEnCurso\.asistencia_promedio\) === null \? 'Sin datos'/,
    'mes en curso: muestra "Sin datos" cuando el valor es null');

console.log('\n' + (fallos === 0 ? 'TODO OK' : `${fallos} FALLO(S)`));
process.exit(fallos === 0 ? 0 : 1);
