// Test aislado de la pantalla "Asistencia de hoy" del admin.
//   Ejecutar:  node scripts/test-asistencia-dia.mjs
//
// `src/utils/asistenciaDia.js` decide lo que se ve y NO depende de React ni de la red:
// disciplinas del día, contadores por filtro, resumen/estado de cada clase y el chip de
// cada alumno (QR no editable, marca manual con deshacer, sin marcar, reservó).
import {
    TODAS, contadoresDeClases, disciplinasDeClases, estadoFila, etiquetaMarcaManual,
    filtrarPorDisciplina, horaDeMarca, puedeDeshacer, resumenClase, sePuedeMarcar,
    sinCoach, textoSinMarcar, tituloFecha,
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

console.log('\n' + (fallos === 0 ? 'TODO OK' : `${fallos} FALLO(S)`));
process.exit(fallos === 0 ? 0 : 1);
