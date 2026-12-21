// Test aislado de la pestaña "Historial de Asistencia" (coach + admin) y de los DOS arreglos de
// la tarjeta grande del Resumen del coach.
//   Ejecutar:  node scripts/test-historial-asistencia.mjs   (npm run test:historial)
//
// POR QUÉ EXISTE: el Historial es la pantalla de SÓLO LECTURA del mes —pide un rango y dibuja
// anillos, calendario y detalle— y su aritmética vive afuera, en `utils/historialAsistencia.js`.
// Sin navegador ni framework se puede romper en silencio:
//   1. el BACKEND: que `/historial` deje de ser un GET puro, que se le cuele una escritura, que
//      pierda el alcance por rol o que se lleve su propia copia de los contadores (dos
//      definiciones del mismo número entre la pestaña Asistencia y el Historial);
//   2. el FRONT: que la pantalla vuelva a pedir el mes clase por clase, que se invente cuentas
//      propias en vez de usar el util puro, que le cuele un hook de escritura o que no quede
//      montada en ninguna de sus dos entradas (el menú del coach y la página del admin);
//   3. los DOS bugs de la tarjeta grande del Resumen: "Marcar asistencia" abría la pestaña sin
//      desplegar ESA clase, y "Faltan" se medía contra las reservas y no contra el CUPO.
// La matemática del util se corre DE VERDAD (es puro y no importa nada).
import { readFileSync } from 'node:fs';

import { COACH_SUBTABS, MENU_BY_ROL } from '../src/config/menu.js';
import {
    DIAS_SEMANA, MESES, aniosDisponibles, calendarioDelMes, clasesConReservas, clasesOcurridas,
    filtrarPorHorario, horariosDe, mesesDelAnio, porcentaje, presentesDe,
    presentesMarcadosDe, reservasDe, resumenDia, resumenPorDiaSemana, tieneAsistenciaMarcada,
    totalesDe, totalesTarjetaMes,
} from '../src/utils/historialAsistencia.js';
import { disciplinasDe } from '../src/utils/filtroDisciplina.js';

const leer = (rel) => readFileSync(new URL(rel, import.meta.url), 'utf8').replace(/\r\n/g, '\n');
// Sin comentarios: un patrón que sólo vive en un comentario no es una guarda (mismo criterio que
// los otros tests de pantalla). El texto VISIBLE de la pantalla sí se busca sobre el original.
const sinComentarios = (src) => src
    .replace(/\{\/\*[\s\S]*?\*\/\}/g, '')
    .replace(/\/\*[\s\S]*?\*\//g, '')
    .replace(/^\s*\/\/.*$/gm, '');

const API = leer('../../backend/app/api/v1/asistencia.py');
const UTIL = leer('../src/utils/historialAsistencia.js');
const PANTALLA = leer('../src/components/HistorialAsistencia.jsx');
const QUERIES = leer('../src/hooks/queries.js');
const DASH = leer('../src/pages/coach/DashboardCoach.jsx');
const ADMIN = leer('../src/pages/admin/Asistencia.jsx');
// Pestaña propia del admin (Parte A): el historial ya no se apila debajo de Asistencia.
const ADMIN_HISTORIAL = leer('../src/pages/admin/HistorialAsistencia.jsx');
const CLASES = leer('../src/components/AsistenciaClases.jsx');
const RESUMEN = leer('../src/components/ResumenCoach.jsx');
const APP = leer('../src/App.jsx');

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


console.log('== 1. El util del historial es PURO (toda la matemática vive ahí) ==');
eq((UTIL.match(/^import /gm) || []).length, 0, 'el util no importa nada: se puede correr con Node tal cual');
ok(!/\b(document|window|fetch|localStorage)\b/.test(UTIL), 'no toca el DOM ni la red');
ok(/export const porcentaje = \(parte, base\)/.test(UTIL), 'exporta el % (la única definición)');
ok(/export const calendarioDelMes = \(anio, mes, clases, hoy = fechaSola\(\)\)/.test(UTIL),
    '`hoy` entra por parámetro: la grilla es pura y testeable');

console.log('== 2. El backend: un GET del mes, sin escribir nada ==');
// Los cortes se hacen sobre el archivo real, para mirar cada endpoint por separado.
const pyHist = API.slice(API.indexOf('def historial_mes('),
    API.indexOf('@router.get("/clases/{clase_id}/alumnos"', API.indexOf('def historial_mes(')));
const pyHoy = API.slice(API.indexOf('def clases_hoy('), API.indexOf('def historial_mes('));
const pyHelper = API.slice(API.indexOf('def _contadores_de_clases('), API.indexOf('def clases_hoy('));
ok(pyHist.length > 0 && pyHoy.length > 0 && pyHelper.length > 0,
    'los tres pedazos de asistencia.py se ubicaron (historial / clases-hoy / helper)');
ok(API.includes('@router.get("/historial")\ndef historial_mes('), 'GET /historial es el endpoint del mes');
for (const metodo of ['post', 'put', 'patch', 'delete']) {
    ok(!API.includes(`@router.${metodo}("/historial")`), `no hay @router.${metodo}("/historial")`);
}
for (const marca of ['db.commit(', 'db.flush(', 'db.add(', 'db.delete(', 'db.execute(',
    'update(', 'registrar_auditoria(']) {
    ok(!pyHist.includes(marca), `el endpoint no llama a ${marca}`);
}
ok(!/BackgroundTasks/.test(pyHist), 'no agenda trabajo de fondo (leer no encola nada)');
ok(/Depends\(get_current_coach\)/.test(pyHist), 'lo sirve el guard del coach (coach + admin, no el alumno)');
ok(/anio: int = Query\(\.\.\., ge=2000, le=2100/.test(pyHist)
    && /mes: int = Query\(\.\.\., ge=1, le=12/.test(pyHist),
    'anio/mes los valida FastAPI: un mes con basura da 422, no una consulta rara');
ok(/Clase\.cancelada == False/.test(pyHist), 'las clases canceladas quedan fuera (no bajan el % del día)');
ok(/"alcance": "coach" if rol == "coach" else "box"/.test(pyHist), 'el alcance por rol viaja en la respuesta');
ok(/condicion_mis_clases\(current_user\["usuario_id"\]\)/.test(pyHist),
    'el coach ve lo suyo con la MISMA definición de "mis clases" que /clases-hoy');
ok(/GET  \/historial/.test(API), 'el router lo documenta en su docstring (como el resto)');

console.log('== 2b. Los contadores del mes son los MISMOS del día ==');
eq((API.match(/def _contadores_de_clases\(/g) || []).length, 1, 'el helper está definido UNA sola vez');
ok(/_contadores_de_clases\(db, ids\)/.test(pyHist), 'el mes lo usa');
ok(/_contadores_de_clases\(db, ids\)/.test(pyHoy), 'y la pestaña Asistencia (el día) también');
ok(/no_cancelada\(Reserva\.estado\)/.test(pyHelper), 'una reserva cancelada no es un cupo ocupado');
ok(/Reserva\.asistio\.is_\(True\)/.test(pyHelper), '`marcados_count` sale de `asistio`, como el Resumen');
ok(/Reserva\.asistencia_marcada_at\.is_\(None\)/.test(pyHelper),
    'una clase con reservas sin marcar NO es "marcada" (es la que está pendiente)');
ok(!/"faltan"/.test(pyHelper), 'al backend no le toca calcular "faltan" (es aritmética de presentación)');

console.log('== 2c. La respuesta lleva HECHOS y ningún porcentaje ==');
for (const hecho of ['"cupo_maximo":', '"reservas_count":', '"marcados_count":', '"marcada":',
    '"asistieron_count":', '"alumnos":', '"estado":', '"disciplina_nombre":']) {
    ok(pyHist.includes(hecho), `la respuesta del mes trae ${hecho}`);
}
// El campo nuevo es SÓLO del mes: la pestaña del día y el helper compartido no cambian.
ok(!/asistieron_count/.test(pyHoy), '/clases-hoy NO trae `asistieron_count` (los vigentes no cambian)');
ok(!/asistieron_count/.test(pyHelper), '`_contadores_de_clases` tampoco: marcados_count/reservas_count intactos');
ok(/"asistio": bool\(r\.asistio\)/.test(pyHist), 'cada alumno viaja con su `asistio` (el ✓/✗ del detalle)');
for (const prohibido of ['"pct"', '"porcentaje"', '* 100']) {
    ok(!pyHist.includes(prohibido), `${prohibido} no viaja: el % se calcula UNA vez, en el front`);
}
ok(/estado_clase\(/.test(pyHist), 'el estado de cada clase lo decide el helper compartido de `clases_service`');
eq((pyHist.match(/ahora_santiago\(\)/g) || []).length, 1,
    'una sola lectura del reloj para todo el mes (dos clases del mismo día no pueden discrepar)');
ok(/primer_dia = date\(anio, mes, 1\)/.test(pyHist)
    && /date\(anio, 12, 31\) if mes == 12/.test(pyHist)
    && /date\(anio, mes \+ 1, 1\) - timedelta\(days=1\)/.test(pyHist),
    'el rango del mes es inclusivo de punta a punta (diciembre corta el 31, no pide el mes 13)');

console.log('== 3. El mes se pide UNA vez (y el detalle de un día no vuelve a la API) ==');
ok(/historialAsistencia: \(anio, mes\) => \['asistencia', 'historial', anio, mes\]/.test(QUERIES),
    'la clave del mes cuelga de [\'asistencia\'] (confirmar hoy refresca el mes abierto)');
ok(/export function useHistorialAsistencia\(anio, mes\)/.test(QUERIES), 'el hook del mes existe');
ok(QUERIES.includes("api.get('/api/v1/asistencia/historial'") && /params: \{ anio: a, mes: m \}/.test(QUERIES),
    'pega al endpoint del mes con `anio` y `mes`');
ok(/enabled: valido/.test(QUERIES), 'con un mes a medio armar no dispara el request (`enabled`)');

const pantallaCodigo = sinComentarios(PANTALLA);
ok(!/services\/api/.test(PANTALLA), 'la pantalla no importa `services/api` (todo pasa por el hook)');
ok(!/api\./.test(pantallaCodigo) && !/fetch\(/.test(pantallaCodigo), 'y no hace requests propias');
const hooksUsados = [...pantallaCodigo.matchAll(/\b(use[A-Z][A-Za-z0-9]*)\s*\(/g)].map((m) => m[1]);
const buscarDatos = hooksUsados.filter((h) => !['useState', 'useMemo', 'useEffect', 'useRef',
    'useCallback', 'useContext'].includes(h));
eq(JSON.stringify([...new Set(buscarDatos)]), JSON.stringify(['useHistorialAsistencia']),
    'una sola consulta para todo el mes: abrir un día NO vuelve a la API');

console.log('== 4. La pantalla es de SÓLO LECTURA ==');
for (const escritura of ['useMutation', 'useConfirmarAsistencia', 'useAmpliarCupo',
    'ModalAgregarSinReserva', 'AsistenciaClases']) {
    ok(!pantallaCodigo.includes(escritura), `no monta ${escritura} (marcar sigue en la pestaña Asistencia)`);
}
ok(/useHistorialAsistencia\(anio, mes\)/.test(pantallaCodigo), 'lee el mes con el hook del historial');
ok(PANTALLA.includes('sólo lectura: acá no se marca asistencia'),
    'y lo dice en pantalla (el usuario no tiene que adivinar por qué no hay botones)');
const importados = (PANTALLA.match(/\{([^}]+)\}\s*from '\.\.\/utils\/historialAsistencia'/) || [null, ''])[1]
    .split(',').map((s) => s.trim()).filter(Boolean);
eq(importados.length, 13, `la pantalla importa sus ${importados.length} helpers del util COMPARTIDO`);
for (const nombre of importados) {
    ok(new RegExp(`export const ${nombre} =`).test(UTIL), `el util exporta ${nombre} (lo que usa existe)`);
}
for (const marca of ['historial-selector-mes', 'historial-selector-anio', 'historial-anillo-',
    'historial-dia-', 'historial-detalle-dia', 'historial-bloque-']) {
    ok(PANTALLA.includes(marca), `la pantalla tiene ${marca} (los tres niveles del mes)`);
}

console.log('== 5. Está montada en sus DOS entradas (coach y admin) ==');
const sub = COACH_SUBTABS.find((s) => s.key === 'historial');
ok(sub, 'COACH_SUBTABS declara la sub-pestaña `historial`');
eq(sub?.path, '/coach/dashboard?tab=historial', 'y navega a su propio query');
eq(COACH_SUBTABS.length, 7, 'el menú del coach tiene 7 pestañas (se retiró `riesgo` y se sumó `mis-clases`)');
ok(DASH.includes('activeTab === \'historial\''), 'DashboardCoach tiene su rama de contenido');
ok(/import HistorialAsistencia from '\.\.\/\.\.\/components\/HistorialAsistencia'/.test(DASH)
    && DASH.includes('<HistorialAsistencia />'), 'y monta el componente (import + render)');
ok(DASH.includes("activeTab === 'resumen' || activeTab === 'historial'"),
    'el Historial va sobre el fondo oscuro del Layout (como el Resumen, sin panel claro)');
ok(/import HistorialAsistencia from '\.\.\/\.\.\/components\/HistorialAsistencia'/.test(ADMIN_HISTORIAL)
    && ADMIN_HISTORIAL.includes('<HistorialAsistencia permitirFiltros />'),
    'la pestaña Historial del admin monta el MISMO componente con los filtros habilitados');
ok(ADMIN_HISTORIAL.includes('<Layout>'),
    'y vive dentro del Layout del panel (pestaña propia, no apilada)');
ok(!/import\s+HistorialAsistencia/.test(ADMIN) && !/<HistorialAsistencia\s*\/>/.test(ADMIN),
    'la página Asistencia ya NO apila el historial (se separó en su pestaña)');
// 29e51827 reescribió la Asistencia del admin como pantalla única: ya no monta
// `AsistenciaClases`; usa `FiltroDisciplinas`, su botón de walk-in y el modal compartido.
ok(/import FiltroDisciplinas from '\.\.\/\.\.\/components\/asistencia\/FiltroDisciplinas'/.test(ADMIN)
    && /<FiltroDisciplinas[\s\S]{0,200}disciplinas=\{disciplinas\}[\s\S]{0,200}valor=\{disciplinaEfectiva\}[\s\S]{0,200}onChange=\{setDisciplina\}/.test(ADMIN)
    && ADMIN.includes('+ Agregar alumno sin reserva')
    && ADMIN.includes('<ModalAgregarSinReserva'),
    'el admin monta Asistencia con el filtro por disciplina y "+ Agregar alumno sin reserva"');
const itemHistorialAdmin = MENU_BY_ROL.administrador.find((i) => i.path === '/admin/historial');
ok(itemHistorialAdmin && itemHistorialAdmin.label === 'Historial',
    'el menú del admin tiene la entrada "Historial" -> /admin/historial');
eq((APP.match(/path="historial"/g) || []).length, 1,
    'la ruta del admin existe (una sola: el coach navega por query)');
ok(APP.includes("import('./pages/admin/HistorialAsistencia')"),
    'y la ruta carga la página propia del admin (chunk lazy)');

console.log('== 6. La matemática del util, corrida de verdad ==');
eq(porcentaje(0, 0), 0, 'sin cupos (base 0) el porcentaje es 0, no NaN');
eq(porcentaje(3, 16), 19, '3 presentes de 16 cupos = 19%');
eq(porcentaje(99, 10), 100, 'más presentes que cupos no pasa de 100%');

// Una clase real del mes: 16 cupos, 4 reservas y 4 alumnos (3 vinieron, 1 no). 2026-10-05 = lunes.
const CLASE = {
    id: 7, fecha: '2026-10-05', hora_inicio: '19:00', hora_fin: '20:00', disciplina_nombre: 'WOD',
    coach: 'Seba', cupo_maximo: 16, reservas_count: 4, marcados_count: 3, marcada: false,
    estado: 'realizada',
    alumnos: [
        { alumno_id: 1, nombre: 'Ana', asistio: true },
        { alumno_id: 2, nombre: 'Beto', asistio: true },
        { alumno_id: 3, nombre: 'Cami', asistio: true },
        { alumno_id: 4, nombre: 'Dani', asistio: false },
    ],
};
eq(presentesDe(CLASE), 3, '"presente" sale de `marcados_count` (el MISMO dato del Resumen del coach)');
eq(presentesDe({ ...CLASE, marcados_count: undefined }), 3,
    'sin el contador (backend viejo) se cuenta con la lista de alumnos');
eq(presentesDe({}), 0, 'una clase vacía no devuelve NaN');

const tot = totalesDe([CLASE]);
eq(tot.clases, 1, 'el mes cuenta sus clases');
eq(tot.presentes, 3, 'los presentes del mes suman los de cada clase');
eq(tot.ausentes, 1, 'ausente = reservó y no llegó (el coach tiene que verlo)');
eq(tot.reservas, 4, 'las reservas vigentes del mes');
eq(tot.cupos, 16, 'los cupos del mes (el denominador del %)');
eq(tot.libres, 12, 'los cupos que quedaron libres');
eq(tot.pct, 19, 'el % del mes es contra los CUPOS: la misma cuenta del anillo del Resumen');
eq(tot.cerradas, 0, 'una clase con reservas sin marcar NO cuenta como cerrada');
eq(totalesDe([]).pct, 0, 'un mes sin clases no divide por cero');
eq(totalesDe([CLASE, { ...CLASE, id: 8, marcados_count: 16, marcada: true }]).pct, 59,
    'dos clases se suman antes de sacar el % (no se promedian porcentajes)');

// Corte de asistencia: los anillos/totales miran SÓLO clases ya ocurridas (fecha <= hoy).
const FUTURA = { ...CLASE, id: 11, fecha: '2026-10-26', marcados_count: 16 };
const PASADA = { ...CLASE, id: 12, fecha: '2026-10-19' };
eq(clasesOcurridas([CLASE, PASADA, FUTURA], '2026-10-20').map((c) => c.id).join(','), '7,12',
    'el corte deja las clases pasadas y excluye la futura');
eq(clasesOcurridas([{ ...CLASE, fecha: '2026-10-20' }], '2026-10-20').length, 1,
    'la clase de HOY sí cuenta como ocurrida (fecha <= hoy)');
eq(clasesOcurridas([{ ...CLASE, fecha: 'sin-fecha' }], '2026-10-20').length, 0,
    'una fila sin fecha válida no se cuenta como ocurrida');
eq(totalesDe(clasesOcurridas([CLASE, FUTURA], '2026-10-05')).cupos, 16,
    'los totales de asistencia no suman los cupos de una clase futura');
const anillosCorte = resumenPorDiaSemana(clasesOcurridas([CLASE, PASADA, FUTURA], '2026-10-20'));
eq(anillosCorte[0].totales.clases, 2, 'el anillo del lunes cuenta sólo los lunes ya ocurridos');
eq(anillosCorte[0].totales.cupos, 32, 'y su denominador tampoco incluye la clase futura');
// ── Denominador: SÓLO clases con asistencia cerrada o marcada ───────────────
// 7 presentes + 8 no shows en una clase de 15 cupos; 8 clases futuras con 292
// cupos cada una (2336 cupos por venir). Las futuras no pueden hundir el %.
const MEDIDA = {
    ...CLASE, id: 21, fecha: '2026-10-05', cupo_maximo: 15, reservas_count: 15,
    marcados_count: 7, marcada: true, estado: 'realizada',
    alumnos: [
        ...Array.from({ length: 7 }, (_, i) => ({ alumno_id: 100 + i, nombre: `P${i}`, asistio: true })),
        ...Array.from({ length: 8 }, (_, i) => ({ alumno_id: 200 + i, nombre: `A${i}`, asistio: false })),
    ],
};
const FECHAS_FUTURAS = [
    '2026-10-26', '2026-11-02', '2026-11-09', '2026-11-16',
    '2026-11-23', '2026-11-30', '2026-12-07', '2026-12-14',
];
const FUTURAS = FECHAS_FUTURAS.map((fecha, i) => ({
    ...CLASE, id: 100 + i, fecha, cupo_maximo: 292, reservas_count: 5,
    marcados_count: 0, marcada: false, alumnos: [], estado: 'proxima',
}));
eq(FUTURAS.reduce((a, c) => a + c.cupo_maximo, 0), 2336,
    'el escenario tiene 2336 cupos futuros');
eq(tieneAsistenciaMarcada(FUTURAS[0]), false,
    'una futura CON reservas y SIN marcar no tiene asistencia que medir');
eq(tieneAsistenciaMarcada({ ...FUTURAS[0], marcada: true }), true,
    'una clase cerrada sí entra aunque no tenga presentes');
eq(tieneAsistenciaMarcada(MEDIDA), true, 'una clase con marcas entra');

const mezcla = totalesDe([MEDIDA, ...FUTURAS]);
eq(mezcla.clasesConAsistencia, 1, 'de 9 clases, sólo 1 tiene asistencia');
eq(mezcla.cupos, 15, 'los 2336 cupos futuros NO inflan el denominador');
eq(mezcla.presentes, 7, 'los presentes son los de la clase medida');
eq(mezcla.ausentes, 8, 'los 8 no shows de la clase medida');
eq(mezcla.pct, 47, '7 de 15 cupos = 47% (no 0%)');
eq(totalesDe(FUTURAS).cupos, 0, 'un conjunto sólo de futuras no aporta cupos');
eq(totalesDe(FUTURAS).pct, 0, '... y no divide por cero');
eq(clasesOcurridas([MEDIDA, ...FUTURAS], '2026-10-20').length, 1,
    'el corte por fecha del encabezado deja fuera las futuras');
const anilloMedido = resumenPorDiaSemana([MEDIDA, ...FUTURAS])[0];
eq(anilloMedido.totales.cupos, 15, 'el anillo del día tampoco suma cupos futuros');
eq(anilloMedido.pct, 47, 'y su % es 47%');

const diasCorte = calendarioDelMes(2026, 10, [CLASE, PASADA, FUTURA], '2026-10-20').flat().filter(Boolean);
eq(diasCorte.find((c) => c.dia === 26).totales.clases, 1,
    'el calendario SÍ sigue mostrando las clases futuras del mes');
eq(resumenDia([CLASE, PASADA, FUTURA], '2026-10-26').fichas.length, 1,
    'y el detalle del día futuro también (no se vació el mes)');
ok(/const ocurridas = useMemo\(\(\) => clasesOcurridas\(visibles, hoy\)/.test(PANTALLA),
    'la pantalla aplica el corte de "ya ocurridas" sobre el recorte de filtros');
ok(/const totalMes = useMemo\(\(\) => totalesTarjetaMes\(ocurridas\)/.test(PANTALLA),
    'los totales de la tarjeta del mes salen de las clases ocurridas (incluye los presentes marcados)');
ok(/const semana = useMemo\(\(\) => resumenPorDiaSemana\(ocurridas\)/.test(PANTALLA),
    'los anillos también');
ok(/const semanas = useMemo\(\s*\(\) => calendarioDelMes\(anio, mes, visibles, hoy\)/.test(PANTALLA),
    'el calendario conserva TODO el mes (también los días por venir)');
ok(/const detalle = useMemo\(\(\) => \(fecha \? resumenDia\(visibles, fecha\) : null\)/.test(PANTALLA),
    'y el detalle del día no aplica el corte (se puede abrir un día futuro)');
ok(PANTALLA.includes('Asistencia del mes por día de la semana'),
    'el título aclara que los anillos agrupan el MES por día de la semana');

const anillos = resumenPorDiaSemana([CLASE]);
eq(anillos.length, 7, 'los 7 anillos se dibujan siempre (aunque el día esté vacío)');
eq(anillos[0].clave, 'lun', 'la semana empieza el lunes (misma regla que la grilla del coach)');
eq(anillos[0].totales.clases, 1, 'la clase del lunes cae en el anillo del lunes');
eq(anillos[1].totales.clases, 0, 'y los demás días quedan en cero, sin esconderse');
eq(anillos[0].pct, 19, 'cada anillo trae el % que dibuja el arco');
eq(anillos[0].alumnosPresentes.length, 3, 'el anillo abre la lista de quiénes vinieron');
eq(anillos[0].alumnosAusentes.length, 1, 'y la de quiénes no');

const semanas = calendarioDelMes(2026, 10, [CLASE], '2026-10-16');
eq(semanas.length, 5, 'octubre 2026 entra en 5 semanas (lunes primero)');
ok(semanas.every((s) => s.length === 7), 'todas las filas del calendario tienen 7 celdas');
eq(semanas[0][0], null, 'el hueco previo al día 1 es una celda VACÍA (no un día de otro mes)');
const dias = semanas.flat().filter(Boolean);
eq(dias.length, 31, 'octubre tiene 31 días (el último día sale del calendario, no de una lista)');
eq(dias.find((c) => c.hoy).dia, 16, 'el día de hoy queda marcado con `hoy`');
ok(dias.find((c) => c.dia === 17).esFuturo,
    'un día que todavía no ocurrió queda `esFuturo` (sin asistencia que mirar)');
ok(!dias.find((c) => c.dia === 15).esFuturo, 'y uno que ya pasó, no');
eq(dias.find((c) => c.dia === 5).totales.pct, 19, 'cada celda trae el % del día (la misma cuenta que los anillos)');
eq(dias.find((c) => c.dia === 6).totales.clases, 0, 'y los días sin clases quedan en cero');
eq(calendarioDelMes(2026, 11, [], '2026-11-10').flat().filter(Boolean).length, 30, 'noviembre tiene 30 días');
eq(calendarioDelMes(2026, 13, [], '2026-10-16').length, 0, 'un mes inválido no arma grilla (no revienta)');
eq(calendarioDelMes('2026', '10', [], '2026-10-16').length, 5,
    'el mes que llega del <select> como string también sirve');

const detalle = resumenDia([CLASE], '2026-10-05');
eq(detalle.fichas.length, 1, 'el detalle del día trae una ficha por bloque horario');
eq(detalle.fichas[0].hora, '19:00', 'la ficha muestra la hora del backend recortada a HH:MM');
eq(detalle.fichas[0].disciplina, 'WOD', 'y la disciplina de la clase');
eq(detalle.fichas[0].pct, 19, 'la ficha del bloque cuenta igual que el resto de la pantalla');
eq(detalle.titulo, 'Lunes 5 de octubre', 'el día se titula en castellano, sin `Date` (no lo corre la zona horaria)');
eq(resumenDia([CLASE], '2026-10-06').fichas.length, 0, 'un día sin clases no tiene fichas');
eq(mesesDelAnio().length, 12, 'el selector de meses tiene los 12');
eq(JSON.stringify(aniosDisponibles(2026)), JSON.stringify([2026, 2025, 2024]),
    'el selector de años ofrece el actual y los 2 anteriores');
eq(JSON.stringify(DIAS_SEMANA.map((d) => d.clave)),
    JSON.stringify(['lun', 'mar', 'mie', 'jue', 'vie', 'sab', 'dom']), 'los 7 días van de lunes a domingo');
eq(MESES.length, 12, 'los meses están completos (sin huecos en el arreglo)');

console.log('== 6b. Filtros del admin (disciplina + horario) ==');
// El util sigue puro: las opciones salen de las clases que ya trajo el mes.
const CLASE_7 = { ...CLASE, id: 9, hora_inicio: '07:00:00' };
eq(JSON.stringify(horariosDe([CLASE, CLASE_7, { ...CLASE, id: 10 }])),
    JSON.stringify(['07:00', '19:00']), 'los horarios salen únicos y ordenados (HH:MM)');
eq(filtrarPorHorario([CLASE, CLASE_7], '19:00').length, 1,
    'el filtro por horario deja sólo las clases de ese inicio');
eq(filtrarPorHorario([CLASE, CLASE_7], '').length, 2,
    'sin horario (opción "Todos") no recorta nada');
ok(PANTALLA.includes('historial-filtro-disciplina') && PANTALLA.includes('historial-filtro-horario'),
    'el Historial del admin tiene los dos selectores');
ok(/const visibles = useMemo/.test(PANTALLA)
    && /filtrarPorDisciplina\(clases, disciplinaEfectiva\)/.test(PANTALLA)
    && /filtrarPorHorario\(/.test(PANTALLA),
    'anillos, calendario, totales y detalle salen del MISMO recorte (`visibles`)');
ok(CLASES.includes('admin-asistencia-filtro-disciplina'),
    'la pestaña Asistencia del admin tiene el selector de disciplina');
ok(/const visibles = useMemo/.test(CLASES)
    && /filtrarPorDisciplina\(clases, disciplinaEfectiva\)/.test(CLASES),
    'y el acordeón/franjas se dibujan desde ese recorte (sin request nuevo)');

console.log('== 7. "Marcar asistencia" abre ESA clase (bug de la tarjeta grande) ==');
ok(/onClick=\{\(\) => onAbrirAsistencia && onAbrirAsistencia\(proximaClase\)\}/.test(RESUMEN),
    'la tarjeta grande le pasa la clase al callback');
ok(!/onClick=\{onAbrirAsistencia\}/.test(RESUMEN),
    'ya no está el onClick sin argumento (abría la pestaña sin desplegar ninguna clase)');
ok(/`onAbrirAsistencia\(clase\)`/.test(RESUMEN), 'y la prop se documenta como `onAbrirAsistencia(clase)`');
ok(/const irAMarcarAsistencia = \(clase\) => \{/.test(DASH),
    'DashboardCoach arma el destino con la clase pedida');
ok(DASH.includes('`/coach/dashboard?tab=asistencia&clase=${id}`'), 'el id viaja en el query (`?clase=`)');
ok(DASH.includes(": '/coach/dashboard?tab=asistencia');"),
    'sin id cae a la pestaña a secas (no navega a una URL rota)');
ok(/onAbrirAsistencia=\{irAMarcarAsistencia\}/.test(DASH), 'y es lo que recibe el Resumen');
ok(/import \{ useLocation \} from 'react-router-dom'/.test(CLASES),
    'AsistenciaClases lo lee del router (sin props nuevas)');
ok(/new URLSearchParams\(location\.search\)\.get\('clase'\)/.test(CLASES), 'lee el `?clase=` del query');
ok(/const encontrada = clases\.find\(\(c\) => String\(c\.id\) === clasePedida\)/.test(CLASES),
    'busca ESA clase en la lista del día');
ok(/pedidoAbiertoRef\.current === location\.key/.test(CLASES),
    'un refetch no reabre el modal que el usuario cerró (guardia por `location.key`)');
ok(/if \(!clasePedida \|\| cargando\) return;/.test(CLASES),
    'espera a que llegue la lista del día antes de abrir (si no, no encuentra nada)');
ok(/const AsistenciaClases = \(\{\s*variant = 'light', franjas = false, permitirSinReserva = false,\s*permitirFiltroDisciplina = false,\s*\} = \{\}\)/
    .test(CLASES), 'la firma suma el filtro del admin sin tocar las props del coach');

console.log('== 8. "Faltan" se mide contra el CUPO (bug de la tarjeta grande) ==');
const filaCupo = RESUMEN.indexOf('const cupo = Number(proximaClase?.cupo_maximo) || 0;');
const filaYa = RESUMEN.indexOf('const yaMarcaron = reservasProxima.filter((r) => r.asistio).length;');
const filaFaltan = RESUMEN.indexOf('const faltan = Math.max((cupo || conReserva) - yaMarcaron, 0);');
ok(filaCupo > -1, 'la tarjeta grande lee el CUPO de la clase');
ok(filaYa > -1, '"ya marcaron" sale de las reservas de ESA clase (no de un contador aparte)');
ok(filaFaltan > filaCupo && filaFaltan > filaYa,
    'las tres cuentas están y en orden (cupo → ya marcaron → faltan)');
ok(!/const faltan = Math\.max\(conReserva - yaMarcaron, 0\)/.test(RESUMEN),
    'se fue la cuenta vieja: medía contra las reservas y una clase de 16 cupos con 3 marcas decía "faltan 1"');
ok(/textoProgreso\(proximaClase, cupo \|\| undefined\)/.test(RESUMEN),
    'el pie de la tarjeta usa ese MISMO cupo: el texto y el número no pueden contar distinto');
ok(/aria-label=\{`\$\{marcados\} de \$\{cupo\} cupos`\}/.test(RESUMEN),
    'y el donut también (los tres comparten el cupo de la clase)');

console.log('== 9. Ocupación y contadores con ASISTENCIA MARCADA (no reservas) ==');
const RESUMEN_CODIGO = sinComentarios(RESUMEN);
const DASH_CODIGO = sinComentarios(DASH);
ok(/const marcados = presentesDe\(clase\)/.test(RESUMEN_CODIGO),
    'la ocupación por horario cuenta asistencias marcadas');
ok(!/ocupacion\(reservasDe\(clase\)/.test(RESUMEN_CODIGO),
    'ya no mide la ocupación con las reservas');
ok(RESUMEN_CODIGO.includes("'Sin marcar'"),
    'sin asistencia marcada muestra "Sin marcar" en vez de un % de reservas');
ok(/inscriptos/.test(RESUMEN_CODIGO) && /asistencias marcadas/.test(RESUMEN_CODIGO),
    'separar inscriptos de asistencias marcadas (sin "confirmados")');
ok(!/confirmados/.test(RESUMEN_CODIGO),
    'la fila de hoy ya no usa la palabra "confirmados" para inscriptos');
ok(/cuentaProgreso\(op\.key\)/.test(DASH_CODIGO),
    'los chips de Progreso cuentan con la función del padrón completo');
ok(/alumnosProgresoBuscados\.length/.test(DASH_CODIGO),
    'el contador "Todos" es el mismo Z del paginador');
ok(/asistencias marcadas/.test(DASH_CODIGO) && /inscriptos/.test(DASH_CODIGO),
    'Mis clases muestra inscriptos y asistencias marcadas por separado');

console.log('== 10. La tarjeta del mes cuenta PERSONAS, no clases ==');
// Mismo escenario de arriba: 7 presentes + 8 no show en el mes (y 8 clases futuras).
eq(mezcla.personasMarcadas, 15, '7 asistieron + 8 no show = 15 personas con asistencia marcada');
eq(mezcla.pctMarcadas, 47, 'el % de la tarjeta es asistieron / personas marcadas: 7 de 15 = 47%');
eq(mezcla.presentes, 7, 'la primera cifra de abajo sigue siendo los presentes');
eq(mezcla.ausentes, 8, 'y la segunda, los no show');
// La misma clase: 3 de 4 personas marcadas asistieron, aunque el cupo sea de 16.
const totClase = totalesDe([CLASE]);
eq(totClase.personasMarcadas, 4, 'una clase con 4 reservas marcadas aporta 4 personas');
eq(totClase.pct, 19, 'el % del CUPO no cambia (lo siguen usando anillos y calendario)');
eq(totClase.pctMarcadas, 75, 'la tarjeta mide 3 de 4 personas = 75%, no 3 de 16 cupos = 19%');
eq(totalesDe([]).personasMarcadas, 0, 'un mes sin asistencias marcadas muestra 0 personas');
eq(totalesDe([]).pctMarcadas, null, 'y el % queda en null: la pantalla pone "—", no un 0%');
eq(totalesDe(FUTURAS).personasMarcadas, 0,
    'un mes con sólo clases por venir no tiene personas marcadas');
eq(totalesDe(FUTURAS).pctMarcadas, null, '... ni un % que mostrar');

// La tarjeta en el código: cifra principal de personas y las clases sólo como texto.
const tarjetaMes = PANTALLA.slice(
    PANTALLA.indexOf('Personas con asistencia marcada en el mes'),
    PANTALLA.indexOf('{visibles.length === 0 && ('),
);
ok(tarjetaMes.length > 0, 'la tarjeta del mes se ubicó en el código');
ok(tarjetaMes.includes('data-testid="historial-total-personas"'),
    'la cifra principal tiene su marca (historial-total-personas)');
ok(/\{totalMes\.personasMarcadas\}/.test(tarjetaMes),
    'la cifra principal son las personas con asistencia marcada (15 en el ejemplo)');
ok(!/<Contador/.test(tarjetaMes) && !/valor=\{totalMes\.clases\}/.test(tarjetaMes),
    'la cantidad de clases ya no es una cifra grande');
ok(/\{totalMes\.presentes\} asistieron/.test(tarjetaMes), 'debajo se lee "7 asistieron"');
ok(/\{totalMes\.ausentes\} no show/.test(tarjetaMes), 'y "8 no show"');
ok(/textoPctMarcadas\(totalMes\)/.test(tarjetaMes),
    'el porcentaje de la tarjeta es asistieron / personas marcadas');
ok(PANTALLA.includes("totales?.pctMarcadas === null ? '—'"),
    'sin personas marcadas el porcentaje es "—", no 0%');
ok(/en \{totalMes\.clases\} clase/.test(tarjetaMes),
    'la cantidad de clases queda como texto secundario ("en N clases")');
ok(!/Totales del mes \(clases ya ocurridas\)/.test(PANTALLA),
    'el encabezado de la tarjeta ya no dice "clases ya ocurridas"');

console.log('== 10b. La reserva que asistió y DESPUÉS se canceló cuenta como presente ==');
// 5 reservas: 3 vigentes que asistieron, 1 vigente que no llegó y 1 que hizo check-in y se
// canceló después (`asistio = true`). `marcados_count`/`reservas_count` filtran `no_cancelada`,
// así que esa persona desaparecía: el backend del mes manda `asistieron_count` para verla.
const CON_CANCELADA = {
    id: 21, fecha: '2026-10-07', hora_inicio: '18:00', hora_fin: '19:00',
    disciplina_nombre: 'WOD', coach: 'Seba', cupo_maximo: 10, reservas_count: 4,
    marcados_count: 3, asistieron_count: 4, marcada: true, estado: 'realizada',
};
eq(presentesDe(CON_CANCELADA), 3,
    'presentesDe (anillos, calendario, detalle) sigue mirando SÓLO reservas vigentes');
const antes = totalesDe([CON_CANCELADA]);
eq(antes.personasMarcadas, 4, 'totalesDe tampoco cambia: 3 asistieron + 1 no show = 4 personas');
eq(antes.pctMarcadas, 75, '... y su % sigue siendo 3 de 4 = 75 %');

eq(presentesMarcadosDe(CON_CANCELADA), 4,
    'presentesMarcadosDe usa `asistieron_count` (cuenta al que canceló después de asistir)');
const tarjetaCancelada = totalesTarjetaMes([CON_CANCELADA]);
eq(tarjetaCancelada.presentes, 4, 'la tarjeta del mes: 4 asistieron');
eq(tarjetaCancelada.ausentes, 1, '... y el no show NO se resta: sigue 1');
eq(tarjetaCancelada.personasMarcadas, 5, '... 5 personas con asistencia marcada');
eq(tarjetaCancelada.pctMarcadas, 80, '... 4 de 5 = 80 %');
eq(tarjetaCancelada.pct, antes.pct, 'el % contra CUPOS (anillos) no se toca');
eq(tarjetaCancelada.cupos, antes.cupos, 'los cupos ofrecidos salen de la misma cuenta');
eq(tarjetaCancelada.clases, 1, 'la clase se sigue contando una vez');

// Compatibilidad con un backend viejo (sin `asistieron_count`): mismo número de antes.
const sinCampoNuevo = { ...CON_CANCELADA, asistieron_count: undefined };
eq(presentesMarcadosDe(sinCampoNuevo), 3, 'sin el campo nuevo cae a presentesDe');
eq(totalesTarjetaMes([sinCampoNuevo]).pctMarcadas, 75, '... y la tarjeta no inventa presentes');
eq(totalesTarjetaMes([]).pctMarcadas, null, 'sin clases la tarjeta muestra "—", no 0 %');

// Si sus ÚNICAS reservas se cancelaron después de marcar, la clase no desaparece del mes.
const SOLO_CANCELADA_MARCADA = {
    id: 22, fecha: '2026-10-08', hora_inicio: '08:00', hora_fin: '09:00',
    disciplina_nombre: 'WOD', cupo_maximo: 10, reservas_count: 0,
    marcados_count: 0, asistieron_count: 1, marcada: false, estado: 'realizada',
};
eq(totalesDe([SOLO_CANCELADA_MARCADA]).personasMarcadas, 0,
    'totalesDe la deja fuera (no tiene reservas vigentes ni cierre)');
eq(totalesTarjetaMes([SOLO_CANCELADA_MARCADA]).presentes, 1,
    'la tarjeta sí cuenta a la persona que quedó marcada');

// Clase PASADA, sin cerrar y sin marcas: sus reservas vigentes igual son no show en la
// tarjeta (Σ de `ausentesDe` sobre TODAS las clases ocurridas, no sólo las medibles).
const SIN_MARCAR = {
    id: 23, fecha: '2026-10-09', hora_inicio: '07:00', hora_fin: '08:00',
    disciplina_nombre: 'WOD', cupo_maximo: 12, reservas_count: 3,
    marcados_count: 0, asistieron_count: 0, marcada: false, estado: 'realizada',
};
const tarjetaSinMarcar = totalesTarjetaMes([SIN_MARCAR]);
eq(tarjetaSinMarcar.ausentes, 3,
    'una clase pasada sin cerrar y sin marcas aporta sus 3 no show (no 0)');
eq(tarjetaSinMarcar.presentes, 0, '... y ningún presente');
eq(tarjetaSinMarcar.personasMarcadas, 3, '... 3 personas con asistencia marcada (las 3 no show)');
eq(tarjetaSinMarcar.pctMarcadas, 0, '0 de 3 = 0 %, no "—"');

console.log('== 11. Sólo clases CON reservas (el mismo filtro para el admin y el coach) ==');
// La clase VACÍA no tiene reservas vigentes: es la que ensuciaba el detalle del día, las
// listas de filtro de disciplina y horario, el calendario y el conteo de "clases".
// `marcada: false` es lo que manda el backend: `_contadores_de_clases` exige al menos una
// reserva vigente para marcar una clase.
const VACIA = {
    id: 31, fecha: '2026-10-13', hora_inicio: '06:00', hora_fin: '07:00', disciplina_nombre: 'GAP',
    coach: 'Seba', cupo_maximo: 20, reservas_count: 0, marcados_count: 0, asistieron_count: 0,
    marcada: false, estado: 'realizada', alumnos: [],
};
// El que entró SIN reserva (walk-in): el backend le crea una reserva real con
// `tokens_gastados = 0`, así que cuenta como reserva vigente y NO se excluye.
const WALKIN = {
    id: 32, fecha: '2026-10-05', hora_inicio: '08:00', hora_fin: '09:00', disciplina_nombre: 'WOD',
    coach: 'Seba', cupo_maximo: 10, reservas_count: 1, marcados_count: 1, asistieron_count: 1,
    marcada: true, estado: 'realizada',
    alumnos: [{ alumno_id: 9, nombre: 'Ema', asistio: true, tokens_gastados: 0 }],
};
const MES = [CLASE, VACIA, WALKIN];
const visiblesMes = clasesConReservas(MES);
eq(visiblesMes.map((c) => c.id).join(','), '7,32', 'las clases con 0 reservas quedan fuera');
eq(clasesConReservas([VACIA]).length, 0, 'un mes con sólo clases vacías no muestra ninguna');
eq(clasesConReservas([]).length, 0, 'sin clases no revienta');
eq(clasesConReservas(null).length, 0, 'sin datos tampoco');
eq(clasesConReservas([WALKIN]).length, 1, 'el que entró sin reserva (sin cargo) SÍ aparece');
eq(clasesConReservas([{ ...WALKIN, reservas_count: undefined }]).length, 1,
    'sin `reservas_count` (backend viejo) se cuenta la lista de alumnos');
eq(reservasDe(VACIA), 0, '`reservasDe` es la única definición de "tiene reservas"');

eq(JSON.stringify(disciplinasDe(visiblesMes)), JSON.stringify(['WOD']),
    'la disciplina de la clase vacía (GAP) no aparece en el filtro de disciplina');
eq(JSON.stringify(horariosDe(visiblesMes)), JSON.stringify(['08:00', '19:00']),
    'el horario de la clase vacía (06:00) no aparece en el filtro de horario');
eq(resumenDia(visiblesMes, '2026-10-05').fichas.map((f) => f.id).join(','), '32,7',
    'el detalle del día trae las dos clases con reservas, ordenadas por hora');
eq(resumenDia(MES, '2026-10-13').fichas.length, 1, 'antes el detalle del día mostraba la clase vacía');
eq(resumenDia(visiblesMes, '2026-10-13').fichas.length, 0,
    'después el día que sólo tenía una clase vacía queda sin fichas');
const dia13 = (lista) => calendarioDelMes(2026, 10, lista, '2026-10-16').flat().filter(Boolean)
    .find((c) => c.dia === 13);
eq(dia13(MES).totales.clases, 1, 'antes el 13 se abría en el calendario por su clase vacía');
eq(dia13(visiblesMes).totales.clases, 0, 'después el 13 queda como un día sin clases');

// El % de asistencia NO cambia de significado: presentes ÷ cupos de las clases CON
// asistencia. La clase vacía no sumaba cupos (no tiene asistencia que medir), así que
// sacarla deja el mismo número.
const antesFiltro = totalesDe(MES);
const despuesFiltro = totalesDe(visiblesMes);
eq(antesFiltro.clases, 3, 'antes el mes contaba 3 clases (la vacía incluida)');
eq(despuesFiltro.clases, 2, 'después cuenta 2: la clase vacía ya no se cuenta');
eq(despuesFiltro.cupos, antesFiltro.cupos, 'el denominador (cupos de clases con asistencia) NO cambia');
eq(despuesFiltro.presentes, antesFiltro.presentes, 'los presentes NO cambian');
eq(despuesFiltro.ausentes, antesFiltro.ausentes, 'los no show tampoco');
eq(despuesFiltro.pct, antesFiltro.pct, 'el % de asistencia (presentes ÷ cupos) es el MISMO');
eq(despuesFiltro.pct, 15, 'y vale 4 de 26 cupos = 15% en el ejemplo');
const tarjetaAntes = totalesTarjetaMes(MES);
const tarjetaDespues = totalesTarjetaMes(visiblesMes);
eq(tarjetaDespues.pctMarcadas, tarjetaAntes.pctMarcadas,
    'el % de la tarjeta del mes (asistieron ÷ personas marcadas) tampoco cambia');
eq(tarjetaDespues.personasMarcadas, tarjetaAntes.personasMarcadas, 'ni las personas marcadas');
eq(tarjetaDespues.personasMarcadas, tarjetaDespues.presentes + tarjetaDespues.ausentes,
    'personas marcadas siguen siendo asistieron + no show');

// Guardas de FUENTE: el filtro vive en UNA sola línea (el memo `clases`) y los textos
// vacíos dicen lo que corresponde.
ok(/export const clasesConReservas = \(clases\) => \(clases \|\| \[\]\)\.filter\(\(c\) => reservasDe\(c\) > 0\)/.test(UTIL),
    'el filtro usa `reservasDe > 0`: la misma cuenta de los totales, sin una segunda definición');
ok(PANTALLA.includes('clasesConReservas(historialQ.data?.clases)'),
    'la pantalla filtra en el ÚNICO punto: el memo `clases`');
const pantallaSinComentarios = sinComentarios(PANTALLA);
eq(pantallaSinComentarios.replace('clasesConReservas(historialQ.data?.clases)', '')
    .includes('historialQ.data?.clases'), false,
    'no queda ninguna otra lectura directa de las clases del mes');
ok(/const disciplinasDisponibles = useMemo\(\(\) => disciplinasDe\(clases\)/.test(PANTALLA)
    && /const horariosDisponibles = useMemo\(\(\) => horariosDe\(clases\)/.test(PANTALLA),
    'las opciones de los filtros salen del conjunto filtrado');
ok(/const clases = useMemo\(/.test(PANTALLA)
    && /const visibles = useMemo\(/.test(PANTALLA)
    && /const totalMes = useMemo\(/.test(PANTALLA),
    'anillos, totales, calendario y detalle cuelgan del mismo conjunto filtrado');
ok(PANTALLA.includes('No hay clases con reservas este mes.'),
    'mes sin clases con reservas: se dice tal cual');
ok(PANTALLA.includes('Ese día no hubo clases con reservas.'),
    'día sin clases con reservas: se dice tal cual');
ok(!PANTALLA.includes('no tiene clases cargadas'), 'se fue el texto viejo del mes vacío');
ok(!PANTALLA.includes('Ese día no hubo clases.'), 'y el texto viejo del día vacío');

console.log('\n' + (fallos === 0 ? 'TODO OK' : `${fallos} FALLO(S)`));
process.exit(fallos === 0 ? 0 : 1);

