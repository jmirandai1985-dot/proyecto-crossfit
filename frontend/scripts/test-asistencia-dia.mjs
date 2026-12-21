// Test aislado de la pantalla "Asistencia de hoy" del admin.
//   Ejecutar:  node scripts/test-asistencia-dia.mjs
//
// `src/utils/asistenciaDia.js` decide lo que se ve y NO depende de React ni de la red:
// disciplinas del día, contadores por filtro, resumen/estado de cada clase y el chip de
// cada alumno (QR no editable, marca manual con deshacer, sin marcar, reservó).
import { readFileSync } from 'node:fs';
import {
    CONTADOR_ASISTIERON, CONTADOR_RESERVARON, CONTADOR_SIN_MARCAR, MENSAJE_SIN_RESERVAS, TODAS,
    alternarFiltroContador, barraReservas, claseMasCercana, clasesActivas, clasesConReservas,
    clasesTerminadas, contadoresDeClases, cupoDe, disciplinasDeClases, esClaseTerminada,
    estadoFila, etiquetaMarcaManual, filtrarPorContador, filtrarPorDisciplina, horaDeMarca,
    insigniaCercana, ordenarClasesDia, pendientesPrimero, proximasClases, puedeDeshacer,
    resumenClase, sePuedeMarcar, sinCoach, textoSinMarcar, tieneReservas, tituloFecha,
} from '../src/utils/asistenciaDia.js';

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

const clase = (extra = {}) => ({
    id: 1,
    disciplina_id: 10,
    disciplina_nombre: 'CrossFit',
    estado: 'realizada',
    reservas_count: 14,
    marcados_count: 11,
    pendientes_count: 2,
    requiere_coach: true,
    coach: 'Ana',
    ...extra,
});

// ── 1. Disciplinas reales del día (sin hardcodear) ──────────────────────────
const hoy = [
    clase(),
    clase({ id: 2, disciplina_id: 20, disciplina_nombre: 'Levantamiento' }),
    clase({ id: 3, disciplina_id: 10, disciplina_nombre: 'CrossFit' }),
];
const disciplinas = disciplinasDeClases(hoy);
eq(disciplinas.length, 2, 'dos disciplinas reales con clases hoy');
eq(disciplinas.map((d) => d.nombre).join(' | '), 'CrossFit | Levantamiento',
    'cada disciplina aparece una sola vez y en el orden del backend');

// ── 2. Filtro y contadores recalculados ─────────────────────────────────────
eq(filtrarPorDisciplina(hoy, TODAS).length, 3, 'Todas muestra las 3 clases');
eq(filtrarPorDisciplina(hoy, 10).length, 2, 'la disciplina 10 deja sus 2 clases');
const total = contadoresDeClases(hoy);
eq(total.reservaron, 42, 'Reservaron suma las reservas del día (14 x 3)');
eq(total.asistieron, 33, 'Asistieron suma los presentes (11 x 3)');
eq(total.sinMarcar, 6, 'Sin marcar suma los pendientes (2 x 3)');
const soloCrossFit = contadoresDeClases(filtrarPorDisciplina(hoy, 10));
eq(soloCrossFit.reservaron, 28, 'el filtro recalcula Reservaron');
eq(soloCrossFit.asistieron, 22, 'el filtro recalcula Asistieron');
eq(soloCrossFit.sinMarcar, 4, 'el filtro recalcula Sin marcar');

// ── 3. Estado y subtítulo de la clase ───────────────────────────────────────
eq(resumenClase(clase()), 'Terminada · 11 de 14 asistieron', 'clase terminada');
eq(resumenClase(clase({ estado: 'en_curso', reservas_count: 9, marcados_count: 6 })),
    'En curso · 6 de 9', 'clase en curso');
eq(resumenClase(clase({ estado: 'proxima', reservas_count: 12, marcados_count: 0 })),
    'Por venir · 12 reservas', 'clase por venir');
eq(textoSinMarcar(clase()), '2 sin marcar', 'etiqueta de pendientes');
eq(textoSinMarcar(clase({ pendientes_count: 0 })), null, 'sin pendientes no hay etiqueta');
eq(sePuedeMarcar(clase({ estado: 'realizada' })), true, 'terminada: se puede marcar');
eq(sePuedeMarcar(clase({ estado: 'en_curso' })), true, 'en curso: se puede marcar');
eq(sePuedeMarcar(clase({ estado: 'proxima' })), false, 'por venir: no se marca');
ok(sinCoach(clase({ coach: null })), 'exige coach y no lo tiene -> Sin coach');
eq(sinCoach(clase({ coach: null, requiere_coach: false })), false,
    'sin coach pero sin requisito -> no es alerta');

// ── 4. Chip de cada alumno ──────────────────────────────────────────────────
const qr = { asistio: true, asistencia_via: 'qr_alumno', asistencia_marcada_at: '2026-12-12T12:42:00Z' };
const manual = { asistio: true, asistencia_via: 'batch', asistencia_marcada_at: '2026-12-12T12:42:00Z' };
const coach = { asistio: true, asistencia_via: 'coach', asistencia_marcada_at: '2026-12-12T12:42:00Z' };
const ausente = { asistio: false, asistencia_via: 'batch', asistencia_marcada_at: '2026-12-12T12:42:00Z' };
const pendiente = { asistio: false, asistencia_via: null, asistencia_marcada_at: null };

eq(estadoFila(qr), 'qr', 'QR: chip azul no editable');
eq(estadoFila(manual), 'manual', 'marca del panel: chip con deshacer');
eq(estadoFila(coach), 'manual', 'marca del coach: chip con deshacer');
eq(estadoFila(ausente), 'ausente', 'marcada como ausente: se puede corregir');
eq(estadoFila(pendiente), 'sin_marcar', 'sin marcar: boton Marcar');
eq(estadoFila(pendiente, { esFutura: true }), 'reservo', 'clase futura: chip Reservo');
eq(puedeDeshacer('admin'), true, 'admin se deshace');
eq(puedeDeshacer('batch'), true, 'batch (Confirmar del panel) se deshace');
eq(puedeDeshacer('qr_alumno'), false, 'QR NO se deshace');
eq(puedeDeshacer('sin_cargo'), false, 'walk-in no se deshace por aca');
eq(etiquetaMarcaManual('batch'), 'Marcado por admin', 'texto del chip manual');
eq(etiquetaMarcaManual('coach'), 'Marcado por coach', 'texto cuando marco el coach');
eq(etiquetaMarcaManual(null), 'Marcado', 'una marca legacy queda sin boton de deshacer');
eq(puedeDeshacer(null), false, 'sin via conocida no se ofrece deshacer');
eq(horaDeMarca('2026-12-12T12:42:00Z'), '09:42', 'hora de la marca en horario de Chile');

// ── 5. Fecha del encabezado ────────────────────────────────────────────────
eq(tituloFecha(new Date('2026-12-12T15:00:00Z')), 'Sábado 12 de diciembre',
    'titulo con dia de la semana, numero y mes');

// ── 6. Orden del día y clase más cercana ─────────────────────────────────────
console.log('\n6. Orden del día: activas primero, terminadas al final');
const T1 = clase({ id: 1, estado: 'realizada', hora_inicio: '07:00:00' });
const P9 = clase({ id: 2, estado: 'proxima', hora_inicio: '09:00:00' });
const P18 = clase({ id: 3, estado: 'proxima', hora_inicio: '18:00:00' });
const C13 = clase({ id: 4, estado: 'en_curso', hora_inicio: '13:00:00' });
const T20 = clase({ id: 5, estado: 'realizada', hora_inicio: '20:00:00' });
const desorden = [T20, P18, C13, T1, P9];
const dia = ordenarClasesDia(desorden);
eq(dia.activas.map((c) => c.id).join(','), '4,2,3',
    'en curso primero y luego las próximas por hora');
eq(dia.terminadas.map((c) => c.id).join(','), '1,5', 'terminadas al final, por hora');
eq(desorden.map((c) => c.id).join(','), '5,3,4,1,2', 'no muta la lista original');
eq(clasesActivas([P18, P9]).map((c) => c.id).join(','), '2,3',
    'sin clase en curso, las próximas por hora');
eq(clasesTerminadas([T20, T1]).map((c) => c.id).join(','), '1,5', 'sólo terminadas, por hora');
eq(claseMasCercana(desorden).id, 4, 'clase más cercana = la que está en curso');
eq(claseMasCercana([P18, P9]).id, 2, 'sin en curso, la próxima más temprana');
eq(claseMasCercana([T1, T20]), null, 'si todas terminaron no hay clase cercana');
eq(claseMasCercana([]), null, 'lista vacía -> null');
eq(claseMasCercana(null), null, 'lista nula -> null');
ok(esClaseTerminada(T1), 'realizada = terminada');
eq(esClaseTerminada(C13), false, 'en curso no es terminada');

const mixto = [
    clase({ id: 11, disciplina_id: 10, estado: 'realizada', hora_inicio: '07:00:00' }),
    clase({ id: 12, disciplina_id: 20, estado: 'proxima', hora_inicio: '09:00:00' }),
    clase({ id: 13, disciplina_id: 10, estado: 'proxima', hora_inicio: '18:00:00' }),
];
const solo10 = ordenarClasesDia(filtrarPorDisciplina(mixto, 10));
eq(solo10.activas.map((c) => c.id).join(','), '13', 'con filtro, las activas se ordenan igual');
eq(solo10.terminadas.map((c) => c.id).join(','), '11', 'con filtro, las terminadas quedan al final');

console.log('\n7. Próximas clases (tarjeta del Dashboard) e insignia');
eq(proximasClases(desorden, 3).map((c) => c.id).join(','), '4,2,3',
    'próximas 3: no terminadas, en curso primero y luego por hora');
eq(proximasClases([P18, P9], 3).map((c) => c.id).join(','), '2,3',
    'si hay menos de 3 devuelve las que haya');
eq(proximasClases([T1, T20], 3).length, 0, 'no incluye clases terminadas');
eq(proximasClases(desorden, 0).length, 0, 'max 0 -> lista vacía');
eq(proximasClases(null, 3).length, 0, 'lista nula no rompe');
eq(insigniaCercana(C13), 'En curso', 'insignia de la clase en curso');
eq(insigniaCercana(P9), 'Próxima', 'insignia de la clase próxima');
eq(insigniaCercana(null), '', 'sin clase no hay insignia');

console.log('\n8. Barra de reservas sobre el cupo (cupo_maximo)');
eq(cupoDe(clase({ cupo_maximo: 20 })), 20, 'cupo_maximo positivo');
eq(cupoDe(clase({ cupo_maximo: null })), 0, 'cupo_maximo NULL (acceso libre) -> 0');
eq(cupoDe(clase({ cupo_maximo: 0 })), 0, 'cupo 0 -> 0');
eq(cupoDe(clase({})), 0, 'sin cupo -> 0');
eq(JSON.stringify(barraReservas(clase({ reservas_count: 14, cupo_maximo: 20 }))),
    JSON.stringify({ reservas: 14, cupo: 20, pct: 70, hayCupo: true, texto: '14 de 20' }),
    '14 reservas de 20 -> texto "14 de 20" y relleno 70%');
const lleno = barraReservas(clase({ reservas_count: 21, cupo_maximo: 20 }));
eq(lleno.pct, 100, 'el relleno se acota a 100%');
eq(lleno.texto, '21 de 20', 'el texto mantiene los números reales');
eq(barraReservas(clase({ reservas_count: 0, cupo_maximo: 20 })).pct, 0, '0 reservas -> 0%');
eq(JSON.stringify(barraReservas(clase({ reservas_count: 8, cupo_maximo: null }))),
    JSON.stringify({ reservas: 8, cupo: 0, pct: 0, hayCupo: false, texto: '8 reservas' }),
    'sin cupo: no dibuja barra y muestra las reservas');
eq(barraReservas(clase({ reservas_count: 1, cupo_maximo: null })).texto, '1 reserva',
    'texto en singular');
eq(JSON.stringify(barraReservas(null)),
    JSON.stringify({ reservas: 0, cupo: 0, pct: 0, hayCupo: false, texto: '0 reservas' }),
    'clase nula no rompe');

console.log('\n8b. Clases con reservas, filtros por contador y combinación con disciplina');
const VACIA = clase({ id: 30, disciplina_id: 30, disciplina_nombre: 'Open Box', reservas_count: 0, marcados_count: 0, pendientes_count: 0 });
const SOLO_RESERVAS = clase({ id: 31, disciplina_id: 10, disciplina_nombre: 'CrossFit', estado: 'proxima', reservas_count: 5, marcados_count: 0, pendientes_count: 0 });
const CON_ASISTENCIA = clase({ id: 32, disciplina_id: 10, disciplina_nombre: 'CrossFit', estado: 'realizada', reservas_count: 10, marcados_count: 8, pendientes_count: 2 });
const CON_PENDIENTES = clase({ id: 33, disciplina_id: 20, disciplina_nombre: 'Levantamiento', estado: 'en_curso', reservas_count: 6, marcados_count: 1, pendientes_count: 5 });
const TODOS_PRESENTES = clase({ id: 34, disciplina_id: 10, disciplina_nombre: 'CrossFit', estado: 'realizada', reservas_count: 4, marcados_count: 4, pendientes_count: 0 });
const DIA = [VACIA, SOLO_RESERVAS, CON_ASISTENCIA, CON_PENDIENTES];

eq(tieneReservas(VACIA), false, 'clase de 0 reservas -> no se lista');
eq(tieneReservas(SOLO_RESERVAS), true, 'clase con reservas -> se lista');
eq(clasesConReservas(DIA).map((c) => c.id).join(','), '31,32,33',
    'las clases de 0 reservas (Gap/Musculación/Open Box) quedan ocultas');
eq(clasesConReservas(null).length, 0, 'lista nula no rompe');

eq(filtrarPorContador(DIA).map((c) => c.id).join(','), '31,32,33',
    'Reservaron (estado por defecto) = clases con reservas');
eq(filtrarPorContador(DIA, CONTADOR_RESERVARON).map((c) => c.id).join(','), '31,32,33',
    'filtro Reservaron explícito');
eq(filtrarPorContador(DIA, CONTADOR_ASISTIERON).map((c) => c.id).join(','), '32,33',
    'Asistieron = sólo clases donde ya asistió al menos un alumno');
eq(filtrarPorContador([...DIA, TODOS_PRESENTES], CONTADOR_ASISTIERON).map((c) => c.id).join(','), '32,33,34',
    'Asistieron incluye clases con todos presentes');
eq(filtrarPorContador([...DIA, TODOS_PRESENTES], CONTADOR_SIN_MARCAR).map((c) => c.id).join(','), '32,33',
    'Sin marcar = sólo clases con alumnos pendientes');
eq(filtrarPorContador([...DIA, TODOS_PRESENTES], CONTADOR_ASISTIERON)
    .filter((c) => c.reservas_count === 0).length, 0,
    'ningún filtro deja entrar clases de 0 reservas');
eq(filtrarPorContador(DIA, 'raro').map((c) => c.id).join(','), '31,32,33',
    'filtro desconocido cae al estado por defecto');

// Combinación con disciplina: primero disciplina, después contador (mismos números de
// los contadores, que salen de `contadoresDeClases` sobre el filtro de disciplina).
const solo20 = filtrarPorDisciplina(clasesConReservas(DIA), 20);
eq(contadoresDeClases(solo20).reservaron, 6, 'los números del contador salen del filtro de disciplina');
eq(filtrarPorContador(solo20, CONTADOR_SIN_MARCAR).map((c) => c.id).join(','), '33',
    'contador Sin marcar combinado con disciplina Levantamiento');
eq(filtrarPorContador(solo20, CONTADOR_ASISTIERON).map((c) => c.id).join(','), '33',
    'contador Asistieron combinado con disciplina Levantamiento');
eq(filtrarPorContador(solo20, CONTADOR_RESERVARON).map((c) => c.id).join(','), '33',
    'contador Reservaron combinado con disciplina Levantamiento');
const soloDisciplina10 = filtrarPorDisciplina(clasesConReservas(DIA), 10);
eq(filtrarPorContador(soloDisciplina10, CONTADOR_SIN_MARCAR).map((c) => c.id).join(','), '32',
    'contador Sin marcar combinado con disciplina CrossFit');

// Chips de disciplina: sólo las que tienen al menos una clase con reservas ese día.
eq(disciplinasDeClases(clasesConReservas([VACIA, ...DIA])).map((d) => d.id).join(','), '10,20',
    'chips de disciplina solo con clases que tienen reservas (Open Box de 0 no aparece)');

// Día sin ninguna reserva: mensaje propio.
const DIA_SIN_RESERVAS = [
    VACIA,
    clase({ id: 35, disciplina_id: 40, disciplina_nombre: 'Gap', reservas_count: 0, marcados_count: 0, pendientes_count: 0 }),
];
eq(clasesConReservas(DIA_SIN_RESERVAS).length, 0, 'día sin reservas: no hay clases listables');
eq(MENSAJE_SIN_RESERVAS, 'Aún no hay reservas para hoy.', 'mensaje del día sin reservas');

// Tocar el contador activo vuelve al filtro por defecto.
eq(alternarFiltroContador(CONTADOR_RESERVARON, CONTADOR_ASISTIERON), CONTADOR_ASISTIERON,
    'tocar Asistieron con Reservaron activo -> filtra Asistieron');
eq(alternarFiltroContador(CONTADOR_ASISTIERON, CONTADOR_ASISTIERON), CONTADOR_RESERVARON,
    'tocar Asistieron activo -> vuelve a Reservaron (default)');
eq(alternarFiltroContador(CONTADOR_SIN_MARCAR, CONTADOR_SIN_MARCAR), CONTADOR_RESERVARON,
    'tocar Sin marcar activo -> vuelve a Reservaron (default)');
eq(alternarFiltroContador(CONTADOR_ASISTIERON, CONTADOR_SIN_MARCAR), CONTADOR_SIN_MARCAR,
    'de Asistieron a Sin marcar');
eq(alternarFiltroContador(CONTADOR_RESERVARON, CONTADOR_RESERVARON), CONTADOR_RESERVARON,
    'Reservaron es el estado por defecto');

// Con "Sin marcar", dentro de la clase los pendientes van primero (sin mutar la lista).
const reservasClase = [
    { reserva_id: 1, asistio: true },
    { reserva_id: 2, asistio: false },
    { reserva_id: 3, asistio: true },
    { reserva_id: 4, asistio: false },
];
eq(pendientesPrimero(reservasClase).map((r) => r.reserva_id).join(','), '2,4,1,3',
    'pendientes primero y luego los presentes (orden estable)');
eq(reservasClase.map((r) => r.reserva_id).join(','), '1,2,3,4', 'no muta la lista original');
eq(pendientesPrimero(null).length, 0, 'lista nula no rompe');

console.log('\n9. Fuente: pantalla rediseñada y tarjeta del Dashboard');
const leer = (rel) => readFileSync(new URL(rel, import.meta.url), 'utf8');
const PANTALLA = leer('../src/pages/admin/Asistencia.jsx');
const TARJETA = leer('../src/components/asistencia/TarjetaClaseAsistencia.jsx');
const CONTADORES = leer('../src/components/asistencia/ContadoresAsistencia.jsx');
const BARRA = leer('../src/components/asistencia/BarraReservas.jsx');
const DASH_CARD = leer('../src/components/dashboard/TarjetaAsistenciaHoy.jsx');
ok(PANTALLA.includes('ordenarClasesDia(visibles)') && PANTALLA.includes('claseMasCercana(visibles)'),
    'la pantalla ordena y elige la clase cercana con las funciones puras');
ok(PANTALLA.includes('Terminadas hoy (') && PANTALLA.includes('terminadas.length'),
    'las terminadas van bajo el título "Terminadas hoy (N)"');
ok(PANTALLA.includes('data-testid="toggle-terminadas"')
    && PANTALLA.includes('aria-expanded={terminadasAbierta}'),
    'el bloque de terminadas es un botón plegable accesible');
ok(PANTALLA.includes('destacada={Boolean(cercana && cercana.id === clase.id)}'),
    'la clase más cercana se marca como destacada');
ok(PANTALLA.includes('clasesConReservas(clases)')
    && PANTALLA.includes('filtrarPorContador(porDisciplina, filtroContador)'),
    'la pantalla oculta las clases sin reservas y filtra la lista por contador');
ok(PANTALLA.includes('disciplinasDeClases(conReservas)'),
    'los chips de disciplina salen sólo de las clases con reservas');
ok(PANTALLA.includes('contadoresDeClases(porDisciplina)'),
    'los números de los contadores se calculan sobre el filtro de disciplina');
ok(PANTALLA.includes('filtro={filtroContador}')
    && PANTALLA.includes('onFiltrar={alternarFiltroDeContador}'),
    'los contadores reciben el filtro activo y el handler de filtro');
ok(PANTALLA.includes('MENSAJE_SIN_RESERVAS') && PANTALLA.includes('data-testid="asistencia-sin-reservas"'),
    'el día sin reservas muestra "Aún no hay reservas para hoy."');
ok(PANTALLA.includes('priorizarPendientes={filtroContador === CONTADOR_SIN_MARCAR}'),
    'con el filtro Sin marcar, la tarjeta prioriza los pendientes');
ok(!PANTALLA.includes('scrollIntoView') && !PANTALLA.includes('onIrACercana'),
    '"Reservaron" ya no hace scroll: los tres contadores son filtros (decisión C.4)');
ok(PANTALLA.includes('const clases = useMemo(() => clasesQ.data || [], [clasesQ.data])')
    && PANTALLA.includes('{clases.map((clase) => (')
    && PANTALLA.includes('disabled={clases.length === 0}'),
    'el selector de "Agregar alumno sin reserva" sigue usando TODAS las clases del día');
ok(PANTALLA.includes('Object.prototype.hasOwnProperty.call(abiertas, claseId)')
    && PANTALLA.includes('Boolean(cercana && cercana.id === claseId)'),
    'la clase más cercana nace abierta y el toggle del usuario se respeta');
ok(TARJETA.includes('border-2 border-orange-500')
    && TARJETA.includes('insigniaCercana(clase)') && TARJETA.includes('BarraReservas'),
    'la tarjeta destacada usa borde naranja, insignia y barra de reservas');
ok(TARJETA.includes('!terminada &&') && TARJETA.includes('data-destacada={destacada}'),
    'la barra se muestra sólo en clases no terminadas');
ok(TARJETA.includes('pendientesPrimero(reservas)') && TARJETA.includes('priorizarPendientes')
    && TARJETA.includes('reservasVisibles.map('),
    'con Sin marcar la lista de la clase pinta primero los pendientes');
ok(CONTADORES.includes('text-[13px]') && CONTADORES.includes('text-[30px]'),
    'contadores: etiqueta >= 13 px y número >= 28 px');
ok(CONTADORES.includes('<button') && CONTADORES.includes('data-testid={tarjeta.testid}')
    && CONTADORES.includes("testid: 'contador-reservaron'")
    && CONTADORES.includes("testid: 'contador-asistieron'")
    && CONTADORES.includes("testid: 'contador-sin-marcar'")
    && CONTADORES.includes('min-h-11'),
    'los tres contadores son botones con su data-testid y miden al menos 44 px');
ok(CONTADORES.includes('aria-pressed={activa}')
    && CONTADORES.includes("'border-orange-500 bg-orange-500/10'"),
    'cada contador declara aria-pressed y la tarjeta activa se resalta con borde naranja');
ok(BARRA.includes('barraReservas(clase)') && BARRA.includes('bg-orange-500')
    && BARRA.includes('bg-zinc-800'),
    'la barra usa la regla pura y relleno naranja sobre fondo neutro');
ok(DASH_CARD.includes('proximasClases(clases, 3)'), 'la tarjeta del Dashboard pide las próximas 3');
ok(DASH_CARD.includes('No quedan clases hoy.'), 'estado vacío de la tarjeta del Dashboard');
ok(DASH_CARD.includes('asistencias marcadas') && DASH_CARD.includes('asistencia marcada'),
    'la tarjeta conserva la línea de asistencias marcadas hoy');
ok(DASH_CARD.includes('<BarraReservas') && DASH_CARD.includes('tamano="sm"'),
    'cada próxima clase lleva su barra chica de reservas');

console.log('\n' + (fallos === 0 ? 'TODO OK' : `${fallos} FALLO(S)`));
process.exit(fallos === 0 ? 0 : 1);
