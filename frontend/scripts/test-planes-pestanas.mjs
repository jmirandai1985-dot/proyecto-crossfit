// Test aislado de las pestañas del panel de Planes (rediseño en acordeón):
//   Ejecutar: node scripts/test-planes-pestanas.mjs
//
//   1. Reglas PURAS de `src/utils/planesAdmin.js`: cada plan comercial cae en
//      UNA sola de las 3 pestañas visibles (Mensuales / Extendidos / Otros
//      planes). Los internos (es_comercial false: Staff, Pase de regreso,
//      especiales de migración), el plan Prueba y los periodos sin plan base
//      NO se muestran en ninguna pestaña (se gestionan por SQL).
//   2. Cobertura total: ningún plan comercial queda fuera de las 3 pestañas ni
//      en dos; los internos no aparecen en ninguna.
//   3. Un plan comercial DESACTIVADO sigue en su pestaña (para poder
//      reactivarlo desde la grilla): `activo` no decide la pestaña, `es_comercial` si.
//   4. Contrato de fuente de `pages/admin/Planes.jsx`: 3 pestañas con ARIA de
//      tabs, acordeón por sección, grilla <table> con bordes marcados y los
//      data-testid conservados. La pestaña "Ocultos" ya no existe.
import { readFileSync } from 'node:fs';
import {
    PESTANAS_PLANES, SECCIONES_EXTENDIDOS, TARJETAS_MENSUALES,
    agruparPlanesAdmin, clasificarPlanAdmin, conteosPestanasAdmin,
    esPlanComercialAdmin, esPlanExtendidoConBase, filasExtendidosPorBase,
    planesOcultosAdmin, seccionExtendidoDePlan,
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

// Catálogo de prueba con todos los casos reales del box (ids ficticios, sin
// datos de usuarios).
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
const estudianteApagado = plan({
    id: 23, nombre: 'Estudiante femenino viejo', genero: 'femenino',
    requiere_certificado_estudiante: true, activo: false,
});
const otroApagado = plan({
    id: 24, nombre: 'Open Box viejo', genero: null, activo: false,
});
const especial37 = plan({
    id: 37, nombre: 'Especial 3 clases trimestral', periodo_meses: 3,
    plan_referencia_id: null, es_comercial: false, precio_clp: 0, creditos: 3,
    duracion_dias: 90, activo: true,
});
const especial39 = plan({
    id: 39, nombre: 'Especial full semestral', periodo_meses: 6,
    plan_referencia_id: null, es_comercial: false, precio_clp: 0,
    es_ilimitado: true, creditos: null, duracion_dias: 180, activo: true,
});
const planes = [
    baseF, baseM, baseEstF, baseEstM, baseOpen, baseMusc,
    baseInactivo, baseNoComercial, planPrueba,
    extF3, extF6, extF12, extM3, extEstF6, extEstM3, extOpen3, extMusc6, extHuerfano,
    especialMigracion, staff, paseRegreso, mensualApagado, estudianteApagado,
    otroApagado, especial37, especial39,
];
const ids = (lista) => lista.map((p) => p.id);
const g = agruparPlanesAdmin(planes);
const conteos = conteosPestanasAdmin(g);
const ocultos = planesOcultosAdmin(planes);
const planesVisibles = [
    ...Object.values(g.mensuales).flat(),
    ...Object.values(g.extendidos).flat(),
    ...g.otros,
];

console.log('== 1. Tres pestañas visibles, conteos y orden de secciones ==');
eq(PESTANAS_PLANES.map((p) => p.id), ['mensuales', 'extendidos', 'otros'],
    'tres pestañas visibles en orden (ya no existe Ocultos)');
eq(PESTANAS_PLANES.map((p) => p.etiqueta),
    ['Mensuales', 'Extendidos', 'Otros planes'], 'etiquetas de las pestañas');
eq(TARJETAS_MENSUALES.map((t) => t.label),
    ['Femenino', 'Masculino', 'Estudiante femenino', 'Estudiante masculino'],
    'orden de las 4 secciones mensuales');
eq(SECCIONES_EXTENDIDOS.map((s) => s.id),
    ['femenino', 'masculino', 'estudiante', 'otros'], 'orden de las 4 secciones extendidas');
eq(conteos, { mensuales: 7, extendidos: 9, otros: 3 },
    'conteos por pestaña con el catálogo de prueba');
ok(!('ocultos' in g), 'el agrupador de la UI ya no devuelve la clave ocultos');

console.log('\n== 2. Contenido de cada pestaña ==');
eq(ids(g.mensuales.femenino), [1, 7, 22],
    'Mensuales > Femenino (incluye los comerciales apagados)');
eq(ids(g.mensuales.masculino), [2], 'Mensuales > Masculino');
eq(ids(g.mensuales.estudiante_femenino), [3, 23],
    'Mensuales > Estudiante femenino (incluye el apagado)');
eq(ids(g.mensuales.estudiante_masculino), [4], 'Mensuales > Estudiante masculino');
eq(ids(g.otros), [5, 6, 24],
    'Otros planes: comerciales sin género y sin periodo (incluye el apagado)');

console.log('\n== 3. Planes internos: fuera de las 3 pestañas ==');
eq(ids(ocultos).slice().sort((a, b) => a - b), [8, 9, 19, 20, 21, 37, 39],
    'fuera de la pantalla: no comercial, Prueba, especiales (19, 37, 39) y Pase de regreso');
ok(ocultos.every((p) => !planesVisibles.some((v) => v.id === p.id)),
    'ningún interno aparece en una pestaña visible');
ok(ocultos.every((p) => clasificarPlanAdmin(p) === 'ocultos'),
    'clasificarPlanAdmin manda los internos a ocultos (la UI no los pinta)');
ok(ocultos.some((p) => p.id === 20 && p.es_comercial === false),
    'Staff ilimitado (interno) queda fuera de la pantalla');
ok(ocultos.some((p) => p.id === 21 && p.es_comercial === false),
    'Pase de regreso queda fuera de la pantalla');
ok(ocultos.some((p) => p.id === 9 && p.nombre === 'Prueba'),
    'Prueba queda fuera de la pantalla aunque tenga es_comercial true');
ok(ocultos.some((p) => p.id === 8),
    'otro plan no comercial con género tampoco se muestra');
ok([especialMigracion, especial37, especial39]
    .every((p) => esPlanEspecialMigracion(p) && ocultos.some((o) => o.id === p.id)),
    'los especiales de migración (periodo sin plan base) no se muestran');
eq(ocultos.filter((p) => p.periodo_meses && p.plan_referencia_id == null).map((p) => p.id),
    [19, 37, 39], 'todo periodo sin plan_referencia_id queda fuera de la pantalla');
ok(!ocultos.some((p) => p.periodo_meses && p.plan_referencia_id != null),
    'ningún extendido con plan base queda fuera de Extendidos');

console.log('\n== 4. Planes comerciales desactivados: siguen en su pestaña ==');
const inactivoFemenino = g.mensuales.femenino.find((p) => p.id === 22) || null;
ok(inactivoFemenino && inactivoFemenino.activo === false,
    'el mensual comercial inactivo (22) sigue en Mensuales > Femenino');
ok(inactivoFemenino && clasificarPlanAdmin(inactivoFemenino) === 'mensuales',
    'se clasifica en mensuales aunque esté inactivo');
eq(clasificarPlanAdmin(baseInactivo), 'mensuales', 'otro mensual apagado (7) también');
eq(clasificarPlanAdmin(estudianteApagado), 'mensuales', 'el de estudiante apagado (23) también');
eq(clasificarPlanAdmin(otroApagado), 'otros',
    'un comercial sin género apagado (24) va a Otros planes');
eq(clasificarPlanAdmin(baseNoComercial), 'ocultos',
    'lo no comercial (8) no se muestra aunque esté activo');
ok(esPlanComercialAdmin({ nombre: 'X', es_comercial: true, activo: false }),
    'el criterio que separa normal de interno es es_comercial, no activo');
ok(!ocultos.some((p) => p.id === 7 || p.id === 22),
    'ningún comercial apagado cae en ocultos');
eq(conteos.mensuales,
    ids(g.mensuales.femenino).length + ids(g.mensuales.masculino).length
    + ids(g.mensuales.estudiante_femenino).length + ids(g.mensuales.estudiante_masculino).length,
    'Mensuales (N) cuenta lo que se ve, incluidos los inactivos');

console.log('\n== 5. Extendidos por plan base ==');
eq(ids(g.extendidos.femenino), [10, 11, 12], 'Femenino: extendidos de base femenina');
eq(ids(g.extendidos.masculino), [13], 'Masculino: extendidos de base masculina');
eq(ids(g.extendidos.estudiante), [14, 15], 'Estudiante: bases de estudiante (F y M juntos)');
eq(ids(g.extendidos.otros), [16, 17, 18], 'Otros planes: bases sin género (y huérfano)');
ok(g.extendidos.femenino.some((p) => p.id === 11 && p.activo === false),
    'el extendido INACTIVO sigue listado en Extendidos (se reactiva desde la celda)');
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

console.log('\n== 6. Cobertura: ni fuera ni en dos ==');
const comercialesNormales = planes.filter(
    (p) => p.es_comercial !== false && !p.periodo_meses && !/prueba/i.test(p.nombre));
const faltantes = ids(comercialesNormales)
    .filter((id) => !planesVisibles.some((p) => p.id === id));
eq(faltantes, [], 'ningún plan comercial queda fuera de las 3 pestañas');
const faltanExtendidos = ids(planes.filter(esPlanExtendidoConBase))
    .filter((id) => !planesVisibles.some((p) => p.id === id));
eq(faltanExtendidos, [], 'ningún extendido con plan base queda fuera de Extendidos');
eq(planesVisibles.length + ocultos.length, planes.length,
    'las 3 pestañas más los internos suman todos los planes');
eq(new Set(ids(planesVisibles)).size, planesVisibles.length,
    'ningún plan aparece en dos pestañas');
eq(conteos.mensuales + conteos.extendidos + conteos.otros, planesVisibles.length,
    'los conteos de las pestañas suman exactamente lo mostrado');
const inactivosExtendidos = g.extendidos.femenino
    .concat(g.extendidos.masculino, g.extendidos.estudiante, g.extendidos.otros)
    .filter((p) => p.activo === false);
eq(ids(inactivosExtendidos), [11],
    'los extendidos inactivos se cuentan dentro de Extendidos');

console.log('\n== 7. Planes.jsx: pestañas, acordeón y grilla ==');
coincide(planesSrc, /useState\('mensuales'\)/, 'la pantalla arranca en la pestaña Mensuales');
ok(!/localStorage/.test(planesSrc), 'el estado de las secciones no usa localStorage');
coincide(planesSrc, /const \[seccionesAbiertas, setSeccionesAbiertas\] = useState\(\{\}\)/,
    'abierto/cerrado de las secciones vive en useState');
coincide(planesSrc, /secciones\.find\(\(seccion\) => seccion\.cantidad > 0\)/,
    'arranca abierta la PRIMERA sección que tenga planes');
coincide(planesSrc, /role="tablist"/, 'barra con role="tablist"');
coincide(planesSrc, /role="tab"/, 'cada pestaña con role="tab"');
coincide(planesSrc, /aria-selected=\{activa\}/, 'aria-selected en la pestaña activa');
coincide(planesSrc, /onKeyDown=\{\(event\) => handleTabKeyDown\(event, index\)\}/,
    'navegación de teclado en las pestañas');
coincide(planesSrc, /event\.key === 'ArrowRight'[\s\S]{0,200}?event\.key === 'ArrowLeft'[\s\S]{0,160}?'Home'[\s\S]{0,120}?'End'/,
    'flechas izquierda/derecha, Home y End');
coincide(planesSrc, /bg-\[#c2410c\] text-white/,
    'pestaña activa naranja oscuro #c2410c con texto blanco');
coincide(planesSrc, /bg-\[#18181b\] text-zinc-200/, 'pestaña inactiva fondo #18181b y texto claro');
coincide(planesSrc, /\{PESTANAS_PLANES\.map\(\(pestana, index\) => \{[\s\S]{0,1400}?\(\{conteosPestanas\[pestana\.id\]\}\)/,
    'las pestañas muestran el conteo de cada una');
ok(!/pestanaActiva === 'ocultos'/.test(planesSrc), 'ya no existe el panel de Ocultos');
ok(!/panel-planes-ocultos/.test(planesSrc), 'sin panel-planes-ocultos en la pantalla');
ok(!/ocultos/i.test(planesSrc), 'la pantalla no habla de planes ocultos');

coincide(planesSrc, /aria-expanded=\{abierta\}/, 'encabezado de sección con aria-expanded');
coincide(planesSrc, /aria-controls=\{idPanel\}/, 'encabezado de sección con aria-controls');
coincide(planesSrc, /<svg[\s\S]{0,500}?<path d="M6 9l6 6 6-6" \/>/, 'chevron SVG inline');
coincide(planesSrc, /\{abierta \? 'rotate-180' : ''\}/, 'el chevron rota 180° al abrir');
coincide(planesSrc, /event\.stopPropagation\(\);\s*\n\s*accion\.onClick\(\);/,
    'el botón "+ Añadir" no abre ni cierra la sección');
coincide(planesSrc, /aria-controls=\{idPanel\}[\s\S]{0,1200}?<\/button>\s*\n\s*\{accion && \(/,
    'el botón "+ Añadir" es hermano del botón de plegar (no queda anidado)');
coincide(planesSrc, /etiqueta: '\+ Añadir'/, 'botón "+ Añadir" en el encabezado de cada sección');
coincide(planesSrc, /data-testid=\{accion\.testId\}/, 'el botón "+ Añadir" usa el testid de su sección');
coincide(planesSrc, /data-testid=\{testId\}/, 'la sección usa el testid recibido');
coincide(planesSrc, /data-testid=\{testIdFila\(p\)\}/, 'cada fila de la grilla usa su testid');
coincide(planesSrc, /border-l-4 \$\{barColor\}/, 'barra lateral de color en el encabezado');
coincide(planesSrc, /text-base font-bold \$\{textColor\}/, 'título con el color de la sección');

coincide(planesSrc, /\{TARJETAS_MENSUALES\.map\(\(tarjeta\) => \{/,
    'Mensuales pinta las 4 secciones en el orden de TARJETAS_MENSUALES');
coincide(planesSrc, /planesPorPestana\.mensuales\[tarjeta\.key\]/,
    'cada sección mensual usa los planes ya clasificados');
coincide(planesSrc, /testId=\{`seccion-mensual-\$\{tarjeta\.key\}`\}/, 'testid por sección mensual');
coincide(planesSrc, /\{SECCIONES_EXTENDIDOS\.map\(\(seccion\) => \{/, 'Extendidos pinta sus 4 secciones');
coincide(planesSrc, /testId=\{`seccion-extendidos-\$\{seccion\.id\}`\}/, 'testid por sección extendida');
coincide(planesSrc, /testId="seccion-otros-planes"/, 'Otros planes: una sola sección en acordeón');
coincide(planesSrc, /etiqueta: '\+ Añadir',\s*\n\s*onClick: \(\) => openNew\(tarjeta\)/,
    'el botón "+ Añadir" de Mensuales reutiliza openNew(tarjeta)');
coincide(planesSrc, /testId: 'btn-crear-otro-plan'/, 'Otros planes conserva btn-crear-otro-plan');
coincide(planesSrc, /onClick: \(\) => openNew\(\{ key: 'otros', genero: null, soloEstudiante: false \}\)/,
    'Otros planes reutiliza openNew sin género');
coincide(planesSrc, /\{SECCIONES_EXTENDIDOS\.map\(\(seccion\) => \{[\s\S]{0,2400}?data-testid=\{`encabezado-extendidos-\$\{seccion\.id\}`\}/,
    'cada sección de Extendidos repite su encabezado Plan base / 3 / 6 / 12 meses');

console.log('\n== 8. Grilla con bordes marcados (tabla accesible) ==');
coincide(planesSrc, /<table className=\{CLASE_TABLA\}>/,
    'grilla con <table> (no divs con roles inventados)');
coincide(planesSrc, /<thead>/, 'grilla con <thead>');
coincide(planesSrc, /<th scope="col" className=\{CLASE_CABECERA\}>Plan<\/th>/,
    'encabezado PLAN en Mensuales y Otros planes');
coincide(planesSrc, /<th scope="col" className=\{CLASE_CABECERA\}>Plan base<\/th>/,
    'encabezado PLAN BASE en Extendidos');
coincide(planesSrc, />Clases<\/th>[\s\S]{0,400}?>Precio<\/th>[\s\S]{0,400}?>Duración<\/th>[\s\S]{0,400}?>Estado<\/th>[\s\S]{0,400}?>Acciones<\/th>/,
    'columnas PLAN | CLASES | PRECIO | DURACIÓN | ESTADO | ACCIONES');
coincide(planesSrc, /\{PERIODOS_EXTENDIDOS\.map\(\(periodo, indice\) => \([\s\S]{0,700}?\{periodo\.meses\} meses/,
    'columnas 3 / 6 / 12 meses en Extendidos');
coincide(planesSrc, /filasExtendidosPorBase\(extendidosSeccion, planes\)/,
    'cada fila de Extendidos agrupa los periodos por plan base');
coincide(planesSrc, /<span className="text-zinc-500">-<\/span>/,
    'periodo sin plan se muestra con "-"');
coincide(planesSrc, /clases por mes/, 'cada celda de Extendidos muestra "N clases por mes"');
coincide(planesSrc, /'Ilimitado'/, 'un plan ilimitado se muestra como "Ilimitado"');
coincide(planesSrc, /No hay planes en esta sección/,
    'una sección con 0 planes muestra "No hay planes en esta sección"');
coincide(planesSrc, /min-w-\[720px\]/, 'ancho mínimo de 720px para la grilla');
coincide(planesSrc, /overflow-x-auto/, 'scroll horizontal en celular');
coincide(planesSrc, /border border-slate-700/, 'contenedor de la grilla con borde de 1px');
coincide(planesSrc, /bg-slate-800\/60/, 'fila de encabezado con fondo más claro');
coincide(planesSrc, /px-3\.5 py-3/, 'celdas con padding cómodo (py-3 px-3.5)');
coincide(planesSrc, /rounded-lg border border-slate-700/, 'esquinas redondeadas del contenedor');
ok(!/Ahorra /.test(planesSrc) && !/vs\. /.test(planesSrc),
    'sin la etiqueta AHORRA ni "vs. N meses sueltos" en las celdas');
ok(!/badge-ahorro|ahorro-detalle|badge-especial|fila-plan-oculto/.test(planesSrc),
    'sin badges de ahorro ni de planes internos');
ok(!/ahorroDeFila/.test(planesSrc), 'sin código muerto del ahorro en este archivo');

console.log('\n== 9. Planes inactivos en la grilla ==');
coincide(planesSrc, /\{activo \? 'Activo' : 'Inactivo'\}/,
    'ESTADO muestra "Activo" o "Inactivo" junto al punto');
coincide(planesSrc, /'bg-green-500' : 'bg-zinc-500'/, 'punto verde para activo y gris para inactivo');
coincide(planesSrc, /opacity-60/, 'la fila de un plan inactivo se ve atenuada');
coincide(planesSrc, /data-testid=\{`btn-activar-plan-\$\{p\.id\}`\}/,
    'ACCIONES ofrece "Activar" con data-testid btn-activar-plan-<id>');
coincide(planesSrc, /await guardar\.mutateAsync\(\{ id: p\.id, payload: \{ activo: true \} \}\)/,
    'Activar reutiliza useGuardarPlan (PUT /planes/{id}) enviando solo activo=true');
coincide(planesSrc, /\{p\.activo !== false \? 'Desactivar' : 'Activar'\}/,
    'Extendidos conserva Desactivar / Activar en la celda');

console.log('\n== 10. data-testid conservados ==');
for (const testid of [
    'panel-matricula', 'toggle-matricula', 'monto-matricula', 'guardar-matricula',
    'btn-crear-planes-extendidos', 'plan-disciplina',
    'ext-plan-base', 'ext-periodo', 'ext-precio',
    'seccion-planes-extendidos', 'panel-planes-mensuales', 'panel-planes-otros',
]) {
    coincide(planesSrc, new RegExp(`data-testid="${testid}"`), `conserva data-testid="${testid}"`);
}
for (const plantilla of [
    'btn-editar-precio-${p.id}', 'btn-toggle-extendido-${p.id}',
    'btn-activar-plan-${p.id}', 'badge-sin-publicar-${p.id}',
    'fila-plan-extendido-${p.id}', 'fila-extendido-base-${fila.clave}',
    'celda-extendido-${fila.clave}-${periodo.meses}',
    'encabezado-extendidos-${seccion.id}',
    'fila-otro-plan-${p.id}', 'fila-plan-mensual-${p.id}',
    'seccion-mensual-${tarjeta.key}', 'seccion-extendidos-${seccion.id}',
]) {
    coincide(planesSrc, new RegExp(plantilla.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')),
        `conserva data-testid \`${plantilla}\``);
}
ok(!/[\u{1F300}-\u{1FAFF}]/u.test(planesSrc), 'sin emojis agregados al panel');

console.log('\n' + (fallos === 0 ? 'TODO OK' : `${fallos} FALLO(S)`));
process.exit(fallos === 0 ? 0 : 1);
