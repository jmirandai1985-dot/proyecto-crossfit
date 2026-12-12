/**
 * Lógica PURA de la pantalla "Asistencia de hoy" (admin).
 *
 * Acá viven las decisiones que se ven en pantalla y que no dependen de React ni de
 * la red: qué disciplinas hay hoy, cómo se cuentan reservaron/asistieron/sin
 * marcar, cómo se rotula el estado de la clase y qué chip lleva cada alumno según
 * la vía de su marca. Se prueban aisladas en `scripts/test-asistencia-dia.mjs`.
 *
 * Las claves del backend (`estado`, `asistencia_via`, `reservas_count`,
 * `marcados_count`, `pendientes_count`) son la ÚNICA fuente: el front no inventa
 * un segundo criterio de "clase realizada" ni de "sin marcar".
 */
import { horaChileStr } from './fecha.js';

export const TODAS = 'todas';

export const VIA_QR = 'qr_alumno';
export const VIAS_MANUALES = new Set(['admin', 'coach', 'batch']);

export const ETIQUETA_ESTADO = {
    realizada: 'Terminada',
    en_curso: 'En curso',
    proxima: 'Por venir',
    cancelada: 'Cancelada',
};

const numero = (valor) => {
    const n = Number(valor);
    return Number.isFinite(n) && n > 0 ? n : 0;
};

export const reservaronDe = (clase) => numero(clase?.reservas_count);
export const asistieronDe = (clase) => numero(clase?.marcados_count);
export const sinMarcarDe = (clase) => numero(clase?.pendientes_count);

/** ¿Se puede marcar/deshacer en esta clase? Sólo terminada o en curso (nunca futura). */
export const sePuedeMarcar = (clase) => {
    const estado = clase?.estado;
    return estado === 'realizada' || estado === 'en_curso';
};

/** Etiqueta legible del estado (Terminada / En curso / Por venir). */
export const etiquetaEstado = (clase) => ETIQUETA_ESTADO[clase?.estado] || '';

/**
 * Subtítulo de la tarjeta:
 *   Terminada · 11 de 14 asistieron
 *   En curso · 6 de 9
 *   Por venir · 12 reservas
 * El "%" de asistencia no se muestra: en una clase futura sería 0 de N.
 */
export const resumenClase = (clase) => {
    const asistieron = asistieronDe(clase);
    const reservaron = reservaronDe(clase);
    const estado = clase?.estado;
    if (estado === 'realizada') {
        return `Terminada · ${asistieron} de ${reservaron} asistieron`;
    }
    if (estado === 'en_curso') {
        return `En curso · ${asistieron} de ${reservaron}`;
    }
    if (estado === 'cancelada') return 'Cancelada';
    return `Por venir · ${reservaron} ${reservaron === 1 ? 'reserva' : 'reservas'}`;
};

/** Chip "N sin marcar" (null si no hay pendientes). */
export const textoSinMarcar = (clase) => {
    const n = sinMarcarDe(clase);
    if (n <= 0) return null;
    return `${n} sin marcar`;
};

/** Una clase exige coach y no lo tiene asignado. */
export const sinCoach = (clase) => Boolean(clase?.requiere_coach) && !clase?.coach;

/** Disciplinas REALES con clases hoy, en el orden en que llegan (sin hardcodear). */
export const disciplinasDeClases = (clases = []) => {
    const vistas = new Map();
    for (const clase of clases) {
        const id = clase?.disciplina_id ?? clase?.disciplina_nombre;
        if (id === null || id === undefined || id === '') continue;
        if (!vistas.has(id)) {
            vistas.set(id, {
                id,
                nombre: clase.disciplina_nombre || 'Clase',
            });
        }
    }
    return [...vistas.values()];
};

/** Filtra por id de disciplina (`TODAS` = todas). */
export const filtrarPorDisciplina = (clases = [], disciplinaId = TODAS) => {
    if (disciplinaId === TODAS) return clases;
    return clases.filter((c) => (c?.disciplina_id ?? c?.disciplina_nombre) === disciplinaId);
};

/**
 * Contadores de la fila superior, recalculados según el filtro:
 * reservaron = reservas vigentes; asistieron = reservas con asistio=True;
 * sinMarcar = reservas sin `asistencia_marcada_at`.
 */
export const contadoresDeClases = (clases = []) => clases.reduce((acc, clase) => ({
    reservaron: acc.reservaron + reservaronDe(clase),
    asistieron: acc.asistieron + asistieronDe(clase),
    sinMarcar: acc.sinMarcar + sinMarcarDe(clase),
}), { reservaron: 0, asistieron: 0, sinMarcar: 0 });

/**
 * Estado visual de la fila de un alumno.
 *
 *   qr        -> chip azul "QR HH:MM" (no editable)
 *   manual    -> chip gris "Marcado por admin/coach · deshacer"
 *   ausente   -> marcada como ausente (marcada_at), se puede corregir con "Marcar"
 *   sin_marcar-> botón naranja "Marcar" (clase terminada o en curso)
 *   reservo   -> chip "Reservó" (clase por venir)
 */
export const estadoFila = (reserva, { esFutura = false } = {}) => {
    const via = reserva?.asistencia_via;
    const marcadaAt = reserva?.asistencia_marcada_at;
    if (esFutura) return 'reservo';
    if (reserva?.asistio && via === VIA_QR) return 'qr';
    if (reserva?.asistio) return 'manual';
    if (marcadaAt) return 'ausente';
    return 'sin_marcar';
};

/** Espejo de `services/asistencia_reglas.py`: qué marcas puede deshacer el admin. */
export const puedeDeshacer = (via) => VIAS_MANUALES.has(via);

/** Texto del chip manual: "Marcado por admin" / "Marcado por coach" / "Marcado". */
export const etiquetaMarcaManual = (via) => {
    if (via === 'coach') return 'Marcado por coach';
    if (via === 'admin' || via === 'batch') return 'Marcado por admin';
    return 'Marcado';
};

/** "QR 09:42" en hora de Chile a partir del ISO del backend. */
export const horaDeMarca = (iso) => (iso ? horaChileStr(iso) : '');

/** "sábado 12 de diciembre" (día chileno; primera letra en mayúscula). */
export const tituloFecha = (fecha = new Date()) => {
    const texto = new Intl.DateTimeFormat('es-CL', {
        timeZone: 'America/Santiago',
        weekday: 'long', day: 'numeric', month: 'long',
    }).format(fecha).replace(',', '');
    return texto.charAt(0).toUpperCase() + texto.slice(1);
};
