// Test aislado de la pantalla "Asistencia de hoy" del admin.
//   Ejecutar:  node scripts/test-asistencia-dia.mjs
//
// `src/utils/asistenciaDia.js` decide lo que se ve y NO depende de React ni de la red:
// disciplinas del día, contadores por filtro, resumen/estado de cada clase y el chip de
// cada alumno (QR no editable, marca manual con deshacer, sin marcar, reservó).
import { readFileSync } from 'node:fs';
import {
    TODAS, barraReservas, claseMasCercana, clasesActivas, clasesTerminadas, contadoresDeClases,
    cupoDe, disciplinasDeClases, esClaseTerminada, estadoFila, etiquetaMarcaManual,
    filtrarPorDisciplina, horaDeMarca, insigniaCercana, ordenarClasesDia, proximasClases,
    puedeDeshacer, resumenClase, sePuedeMarcar, sinCoach, textoSinMarcar, tituloFecha,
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
ok(PANTALLA.includes('onIrACercana={cercana ? irACercana : null}'),
    'el contador "Reservaron" recibe la acción de ir a la clase cercana');
ok(PANTALLA.includes("scrollIntoView({ behavior: 'smooth', block: 'center' })"),
    '"Reservaron" hace scroll hasta la clase más cercana');
ok(PANTALLA.includes('Object.prototype.hasOwnProperty.call(abiertas, claseId)')
    && PANTALLA.includes('Boolean(cercana && cercana.id === claseId)'),
    'la clase más cercana nace abierta y el toggle del usuario se respeta');
ok(TARJETA.includes('border-2 border-orange-500')
    && TARJETA.includes('insigniaCercana(clase)') && TARJETA.includes('BarraReservas'),
    'la tarjeta destacada usa borde naranja, insignia y barra de reservas');
ok(TARJETA.includes('!terminada &&') && TARJETA.includes('data-destacada={destacada}'),
    'la barra se muestra sólo en clases no terminadas');
ok(CONTADORES.includes('text-[13px]') && CONTADORES.includes('text-[30px]'),
    'contadores: etiqueta >= 13 px y número >= 28 px');
ok(CONTADORES.includes('<button') && CONTADORES.includes('data-testid="contador-reservaron"')
    && CONTADORES.includes('min-h-11'),
    '"Reservaron" es pinchable y todos los contadores miden al menos 44 px');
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
