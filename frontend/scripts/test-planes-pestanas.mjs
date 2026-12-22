// Test aislado de las pestañas del panel de Planes (Propuesta B):
//   Ejecutar: node scripts/test-planes-pestanas.mjs
//
//   1. Reglas PURAS de `src/utils/planesAdmin.js`: clasificación de cada plan en
//      UNA sola pestaña (Mensuales / Extendidos / Otros planes / Ocultos),
//      orden de las 4 secciones mensuales, sección de cada extendido según su
//      plan base, filas por base con columnas 3/6/12 y conteos.
//   2. Cobertura total: la suma de las cuatro pestañas (más los extendidos
//      inactivos, que viven en Extendidos) contiene todos los planes EXACTAMENTE
//      una vez.
//   3. Contrato de fuente de `pages/admin/Planes.jsx`: barra de pestañas con
//      role tablist/tab, aria-selected, teclado, colores, encabezado de columnas
//      repetido por sección, indicadores de Ocultos y data-testid conservados.
import { readFileSync } from 'node:fs';
import {
    PESTANAS_PLANES, SECCIONES_EXTENDIDOS, TARJETAS_MENSUALES,
    agruparPlanesAdmin, conteosPestanasAdmin,
    esPlanExtendidoConBase, filasExtendidosPorBase, seccionExtendidoDePlan,
} from '../src/utils/planesAdmin.js';
import { esPlanEspecialMigracion } from '../src/utils/planes.js';

const leer = (rel) => readFileSync(new URL(rel, import.meta.url), 'utf8');
const planesSrc = leer('../src/pages/admin/Planes.jsx');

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

const plan = (extra = {}) => ({
    genero: null, es_comercial: true, activo: true, es_ilimitado: false,
    creditos: 12, precio_clp: 50000, duracion_dias: 30, periodo_meses: null,
    plan_referencia_id: null, requiere_certificado_estudiante: false,
    disciplina_id: null, ...extra,
});
const extendido = (base, meses, extra = {}) => plan({
    nombre: `${base.nombre} ${meses}m`, genero: null, creditos: base.creditos,
    duracion_dias: meses * 30, periodo_meses: meses,
    plan_referencia_id: base.id, precio_clp: base.precio_clp * meses, ...extra,
});

// Catálogo de prueba con todos los casos reales del box.
const baseF = plan({ id: 1, nombre: 'Femenino Regular', genero: 'femenino' });
const baseM = plan({ id: 2, nombre: 'Masculino Regular', genero: 'masculino' });
const baseEstF = plan({
    id: 3, nombre: 'Estudiante Femenino', genero: 'femenino',
    requiere_certificado_estudiante: true,
});
const baseEstM = plan({
    id: 4, nombre: 'Estudiante Masculino', genero: 'masculino',
    requiere_certificado_estudiante: true,
});
const baseOpen = plan({ id: 5, nombre: 'Open Box', genero: null });
const baseMusc = plan({
    id: 6, nombre: 'Musculacion', genero: null, disciplina_id: 3,
});
const baseInactivo = plan({
    id: 7, nombre: 'Femenino Apagado', genero: 'femenino', activo: false,
});
const baseNoComercial = plan({
    id: 8, nombre: 'Masculino Interno', genero: 'masculino', es_comercial: false,
});
const planPrueba = plan({
    id: 9, nombre: 'Prueba', genero: null, precio_clp: 0, duracion_dias: 7,
});
const extF3 = extendido(baseF, 3, { id: 10, activo: true });
const extF6 = extendido(baseF, 6, { id: 11, activo: false });
const extF12 = extendido(baseF, 12, { id: 12, activo: true });
const extM3 = extendido(baseM, 3, { id: 13 });
const extEstF6 = extendido(baseEstF, 6, { id: 14 });
const extEstM3 = extendido(baseEstM, 3, { id: 15 });
const extOpen3 = extendido(baseOpen, 3, { id: 16 });
const extMusc6 = extendido(baseMusc, 6, { id: 17 });
const extHuerfano = extendido(plan({ id: 999, nombre: 'Fantasma' }), 3, { id: 18 });
const especialMigracion = plan({
    id: 19, nombre: 'Especial 4 clases trimestral', periodo_meses: 3,
    plan_referencia_id: null, es_comercial: false, precio_clp: 0, creditos: 4,
    duracion_dias: 90, activo: true,
});
const staff = plan({
    id: 20, nombre: 'Staff ilimitado (interno)', es_comercial: false,
    es_ilimitado: true, creditos: null, precio_clp: 0,
});
const paseRegreso = plan({
    id: 21, nombre: 'Pase de regreso', es_comercial: false, activo: false,
    precio_clp: 0, creditos: 1, duracion_dias: 15,
});
const mensualApagado = plan({
    id: 22, nombre: 'Mensual viejo', genero: 'femenino', activo: false,
});
const planes = [
    baseF, baseM, baseEstF, baseEstM, baseOpen, baseMusc,
    baseInactivo, baseNoComercial, planPrueba,
    extF3, extF6, extF12, extM3, extEstF6, extEstM3, extOpen3, extMusc6, extHuerfano,
    especialMigracion, staff, paseRegreso, mensualApagado,
];
const ids = (lista) => lista.map((p) => p.id);
const g = agruparPlanesAdmin(planes);
const conteos = conteosPestanasAdmin(g);

console.log('== 1. Pestañas, conteos y orden de secciones ==');
eq(PESTANAS_PLANES.map((p) => p.id),
    ['mensuales', 'extendidos', 'otros', 'ocultos'], 'cuatro pestañas en orden');
eq(PESTANAS_PLANES.map((p) => p.etiqueta),
    ['Mensuales', 'Extendidos', 'Otros planes', 'Ocultos'], 'etiquetas de las pestañas');
eq(TARJETAS_MENSUALES.map((t) => t.label),
    ['Femenino', 'Masculino', 'Estudiante femenino', 'Estudiante masculino'],
    'orden de las 4 secciones mensuales');
eq(SECCIONES_EXTENDIDOS.map((s) => s.id),
    ['femenino', 'masculino', 'estudiante', 'otros'], 'orden de las 4 secciones extendidas');
eq(conteos, { mensuales: 4, extendidos: 9, otros: 2, ocultos: 7 },
    'conteos por pestaña con el catálogo de prueba');
eq(ids(g.mensuales.femenino), [1], 'Mensuales > Femenino');
eq(ids(g.mensuales.masculino), [2], 'Mensuales > Masculino');
eq(ids(g.mensuales.estudiante_femenino), [3], 'Mensuales > Estudiante femenino');
eq(ids(g.mensuales.estudiante_masculino), [4], 'Mensuales > Estudiante masculino');
eq(ids(g.otros), [5, 6], 'Otros planes: sin género, visibles, no extendidos');
eq(ids(g.ocultos), [7, 8, 9, 19, 20, 21, 22],
    'Ocultos: apagados, internos, Prueba y especiales');

console.log('\n== 2. Extendidos por plan base ==');
eq(ids(g.extendidos.femenino), [10, 11, 12], 'Femenino: extendidos de base femenina');
eq(ids(g.extendidos.masculino), [13], 'Masculino: extendidos de base masculina');
eq(ids(g.extendidos.estudiante), [14, 15], 'Estudiante: bases de estudiante (F y M juntos)');
eq(ids(g.extendidos.otros), [16, 17, 18], 'Otros planes: bases sin género (y huérfano)');
ok(g.extendidos.femenino.some((p) => p.id === 11 && p.activo === false),
    'el extendido INACTIVO sigue listado en Extendidos');
eq(seccionExtendidoDePlan({ plan_referencia_id: 3 }, planes), 'estudiante',
    'estudiante femenino va a Estudiante');
eq(seccionExtendidoDePlan({ plan_referencia_id: 4 }, planes), 'estudiante',
    'estudiante masculino va a Estudiante');
eq(seccionExtendidoDePlan({ plan_referencia_id: 5 }, planes), 'otros',
    'base sin género va a Otros planes');
ok(esPlanExtendidoConBase(extF3), 'periodo con plan base = extendido');
ok(!esPlanExtendidoConBase(especialMigracion),
    'el especial de migración (sin base) NO es extendido con base');

const filasF = filasExtendidosPorBase(g.extendidos.femenino, planes);
eq(filasF.length, 1, 'una fila por plan base');
eq(filasF[0].nombre, 'Femenino Regular', 'la fila muestra el plan base');
eq(filasF[0].periodos[3].map((p) => p.id), [10], 'columna 3 meses');
eq(filasF[0].periodos[6].map((p) => p.id), [11], 'columna 6 meses (inactivo incluido)');
eq(filasF[0].periodos[12].map((p) => p.id), [12], 'columna 12 meses');
const filasM = filasExtendidosPorBase(g.extendidos.masculino, planes);
eq(filasM[0].periodos[3].map((p) => p.id), [13], 'masculino: 3 meses presente');
eq(filasM[0].periodos[6], [], 'masculino: 6 meses vacío se pinta con "-"');
eq(filasM[0].periodos[12], [], 'masculino: 12 meses vacío se pinta con "-"');

console.log('\n== 3. Reglas de Ocultos ==');
const ocultos = g.ocultos;
ok(ocultos.some((p) => p.id === 19) && esPlanEspecialMigracion(especialMigracion),
    'especial de migración cae en Ocultos y conserva su marca');
ok(ocultos.some((p) => p.id === 20 && p.es_comercial === false),
    'Staff ilimitado (interno, no comercial) cae en Ocultos');
ok(ocultos.some((p) => p.id === 9 && p.nombre === 'Prueba'),
    'Prueba (nunca visible para el alumno) cae en Ocultos');
ok(ocultos.some((p) => p.id === 21 && p.es_comercial === false),
    'Pase de regreso cae en Ocultos');
ok(ocultos.some((p) => p.id === 22 && p.activo === false),
    'mensual inactivo cae en Ocultos');
ok(ocultos.some((p) => p.id === 7) && ocultos.some((p) => p.id === 8),
    'mensual apagado o no comercial cae en Ocultos');
ok(!ocultos.some((p) => p.periodo_meses && p.plan_referencia_id != null),
    'ningún extendido con plan base queda en Ocultos');
ok(ocultos.every((p) => p.activo === false || p.es_comercial === false
    || p.nombre === 'Prueba' || esPlanEspecialMigracion(p)),
'Ocultos solo tiene planes que el alumno no ve o que están apagados');
ok(!g.otros.some((p) => [7, 8, 9, 19, 20, 21, 22].includes(p.id)),
    'Otros planes excluye apagados, internos, Prueba y especiales');

console.log('\n== 4. Cobertura total sin duplicados ==');
const planesEnPestanas = [
    ...Object.values(g.mensuales).flat(),
    ...Object.values(g.extendidos).flat(),
    ...g.otros,
    ...g.ocultos,
];
eq(planesEnPestanas.length, planes.length,
    'las cuatro pestañas suman exactamente todos los planes');
eq(new Set(ids(planesEnPestanas)).size, planes.length,
    'ningún plan aparece en dos pestañas');
const faltantes = ids(planes).filter(
    (id) => !planesEnPestanas.some((p) => p.id === id));
eq(faltantes, [], 'ningún plan queda fuera de las cuatro pestañas');
const inactivosExtendidos = g.extendidos.femenino
    .concat(g.extendidos.masculino, g.extendidos.estudiante, g.extendidos.otros)
    .filter((p) => p.activo === false);
eq(ids(inactivosExtendidos), [11],
    'los extendidos inactivos se cuentan dentro de Extendidos');
eq(conteos.mensuales + conteos.extendidos + conteos.otros + conteos.ocultos,
    planes.length, 'los conteos de las pestañas suman el total de planes');

console.log('\n== 5. Planes.jsx: pestañas, secciones y contrato ==');
coincide(planesSrc, /useState\('mensuales'\)/, 'arranca en la pestaña Mensuales');
ok(!/openCategories|toggleCategory/.test(planesSrc),
    'ya no quedan los acordeones (openCategories/toggleCategory)');
coincide(planesSrc, /role="tablist"/, 'barra con role="tablist"');
coincide(planesSrc, /role="tab"/, 'cada pestaña con role="tab"');
coincide(planesSrc, /aria-selected=\{activa\}/, 'aria-selected en la pestaña activa');
coincide(planesSrc, /onKeyDown=\{\(event\) => handleTabKeyDown\(event, index\)\}/,
    'navegación de teclado en las pestañas');
coincide(planesSrc, /event\.key === 'ArrowRight'[\s\S]{0,200}?event\.key === 'ArrowLeft'[\s\S]{0,160}?'Home'[\s\S]{0,120}?'End'/,
    'flechas izquierda/derecha, Home y End');
coincide(planesSrc, /bg-\[#c2410c\] text-white/, 'pestaña activa naranja oscuro #c2410c con texto blanco');
coincide(planesSrc, /bg-\[#18181b\] text-zinc-200/, 'pestaña inactiva fondo #18181b y texto claro');
coincide(planesSrc, /\{PESTANAS_PLANES\.map\(\(pestana, index\) => \{[\s\S]{0,1400}?\(\{conteosPestanas\[pestana\.id\]\}\)/,
    'las pestañas muestran el conteo de cada una');
coincide(planesSrc, /\{TARJETAS_MENSUALES\.map\(tarjeta => \{/,
    'Mensuales pinta las 4 secciones en el orden de TARJETAS_MENSUALES');
coincide(planesSrc, /planesPorPestana\.mensuales\[tarjeta\.key\]/,
    'cada sección mensual usa los planes ya clasificados');
coincide(planesSrc, /seccion-mensual-\$\{tarjeta\.key\}/, 'testid por sección mensual');
coincide(planesSrc, /onClick=\{\(\) => openNew\(tarjeta\)\}/,
    'el botón + Añadir reutiliza openNew con su tarjeta');
coincide(planesSrc, /onClick=\{\(\) => openNew\(\{ key: 'otros', genero: null, soloEstudiante: false \}\)\}/,
    'Otros planes reutiliza openNew sin género');
coincide(planesSrc, /\{SECCIONES_EXTENDIDOS\.map\(\(seccion\) => \{/,
    'Extendidos pinta sus 4 secciones');
coincide(planesSrc, /\{SECCIONES_EXTENDIDOS\.map\(\(seccion\) => \{[\s\S]{0,2600}?data-testid=\{`encabezado-extendidos-\$\{seccion\.id\}`\}[\s\S]{0,400}?\{PERIODOS_EXTENDIDOS\.map\(\(periodo\) => \([\s\S]{0,160}?\{periodo\.meses\} meses/,
    'cada sección de Extendidos repite su encabezado Plan base / 3 / 6 / 12 meses');
coincide(planesSrc, /<span>Plan base<\/span>/, 'encabezado de columnas: Plan base');
coincide(planesSrc, /<span className="text-zinc-500">-<\/span>/,
    'periodo inexistente se muestra con "-"');
coincide(planesSrc, /filasExtendidosPorBase\(extendidosSeccion, planes\)/,
    'cada fila de Extendidos agrupa los periodos por plan base');
coincide(planesSrc, /shadow-lg shadow-black\/30/,
    'las secciones de Extendidos llevan relieve sutil (sombra y borde)');
coincide(planesSrc, /'Interno' : 'Oculto'/, 'Ocultos etiqueta Interno / Oculto');
coincide(planesSrc, /Especial de migración/, 'Ocultos conserva el indicador Especial de migración');
coincide(planesSrc, /\{pestanaActiva === 'ocultos' &&/, 'pestaña Ocultos condicionada a su estado');
coincide(planesSrc, /data-testid="panel-planes-ocultos"/, 'panel de Ocultos con testid');
coincide(planesSrc, /data-testid="seccion-planes-extendidos"/, 'panel de Extendidos conserva su testid');
coincide(planesSrc, /data-testid="seccion-otros-planes"/, 'panel de Otros planes conserva su testid');
for (const testid of [
    'panel-matricula', 'toggle-matricula', 'monto-matricula', 'guardar-matricula',
    'btn-crear-planes-extendidos', 'btn-crear-otro-plan', 'plan-disciplina',
    'ext-plan-base', 'ext-periodo', 'ext-precio',
]) {
    coincide(planesSrc, new RegExp(`data-testid="${testid}"`), `conserva data-testid="${testid}"`);
}
for (const plantilla of [
    'btn-editar-precio-${p.id}', 'btn-toggle-extendido-${p.id}',
    'badge-especial-${p.id}', 'badge-sin-publicar-${p.id}',
    'fila-plan-extendido-${p.id}', 'fila-otro-plan-${p.id}',
]) {
    coincide(planesSrc, new RegExp(plantilla.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')),
        `conserva data-testid=\`${plantilla}\``);
}
ok(!/[\u{1F300}-\u{1FAFF}]/u.test(planesSrc), 'sin emojis agregados al panel');

console.log('\n' + (fallos === 0 ? 'TODO OK' : `${fallos} FALLO(S)`));
process.exit(fallos === 0 ? 0 : 1);

