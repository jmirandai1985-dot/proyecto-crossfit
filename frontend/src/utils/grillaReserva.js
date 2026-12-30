// ─── Grilla de reserva del alumno ────────────────────────────────────────────
// Fuente ÚNICA de (a) los próximos 7 días anclados al calendario chileno y
// (b) los dos agrupados que pinta la grilla de reserva. La consumen el Inicio
// (Dashboard ≥768px) y la pestaña "Agendar Reserva", para que las dos
// pantallas muestren exactamente los mismos días, clases y franjas.
//
// Antes vivía dentro de `pages/alumno/Dashboard.jsx`; al extraer la grilla a
// `components/GrillaReservaClases.jsx` se movió acá para no duplicar la regla
// de zona horaria ni el agrupado.
import { fechaSolaAInstante, hoyChileStr } from './fecha';

const NOMBRES_DIA = ['DOMINGO', 'LUNES', 'MARTES', 'MIÉRCOLES', 'JUEVES', 'VIERNES', 'SÁBADO'];

// Próximos 7 días (HOY + 6) sobre la fecha chilena, anclada a mediodía UTC
// para que sumar días no se corra por la zona horaria del navegador.
export const getProximosDias = (hoy = hoyChileStr()) => {
    const dias = [];
    const base = fechaSolaAInstante(hoy);
    for (let i = 0; i < 7; i++) {
        const fecha = new Date(base.getTime() + i * 24 * 60 * 60 * 1000);
        const fechaStr = fecha.toISOString().slice(0, 10);
        dias.push({
            fecha: fechaStr,
            nombreDia: NOMBRES_DIA[fecha.getUTCDay()],
            diaNum: fecha.getUTCDate(),
            mes: fecha.getUTCMonth() + 1,
        });
    }
    return dias;
};

// Clases agrupadas por día de clase (`fecha` o `fecha_clase`). El Inicio las
// usa además para el Inicio móvil, así que conserva TODAS las clases del día.
export const agruparClasesPorDia = (clases) => {
    const agrupadas = {};
    (clases || []).forEach((clase) => {
        const fechaClase = clase.fecha || clase.fecha_clase;
        if (!fechaClase) return;
        if (!agrupadas[fechaClase]) agrupadas[fechaClase] = [];
        agrupadas[fechaClase].push(clase);
    });
    return agrupadas;
};

// Hora "HH:MM" desde el valor del backend ("HH:MM:SS" o "HH:MM"). La comparten
// la grilla móvil (`GrillaReservaClasesMobile`) y el hero del Inicio móvil.
export const horaCorta = (h) => {
    if (!h) return '';
    const partes = String(h).split(':');
    return partes.length >= 2 ? `${partes[0]}:${partes[1]}` : String(h);
};

// Texto del coach de la tarjeta de reserva móvil:
//   sala libre (Open Box / Musculación, `sala_libre` true) -> "Sala libre"
//   con coach -> "Con <nombre>"
//   sin coach -> "Sin coach asignado"
export const textoCoachClase = (clase) => {
    if (clase?.sala_libre === true) return 'Sala libre';
    return clase?.coach_nombre ? `Con ${clase.coach_nombre}` : 'Sin coach asignado';
};

// Helper: una fila por (disciplina, hora_inicio, hora_fin) — la grilla muestra
// el representante de cada grupo, no una fila por clase dictada. También lo usa
// la grilla móvil para deduplicar las clases del día elegido.
export const agruparClasesRepetidas = (clases) => {
    const grupos = {};
    // Mismo (disciplina, hora_inicio, hora_fin) puede tener VARIAS clases —una por
    // coach—. La grilla pinta UN representante y la reserva usa SU `id`, así que gana
    // el que trae el WOD (1º), si no el que trae coach (2º) y si no el primero. Se
    // elige UN registro completo: nunca se combinan campos de dos clases distintas.
    const prioridad = (c) => (c.wod_id != null ? 2 : (c.coach_nombre ? 1 : 0));
    (clases || []).forEach((c) => {
        const key = `${c.disciplina_nombre || ''}|${c.hora_inicio || ''}|${c.hora_fin || ''}`;
        const actual = grupos[key];
        if (!actual || prioridad(c) > prioridad(actual)) grupos[key] = c;
    });
    // Copia: la grilla no puede mutar los datos que vienen de la API.
    return Object.values(grupos).map((c) => ({ ...c }));
};

// ── Asistentes (quién reservó) por grupo de clases repetidas ────────────────
// La grilla pinta UNA clase por (disciplina, hora_inicio, hora_fin), pero las
// reservas pueden estar repartidas entre las clases del grupo (una por coach).
// `asistentesDeGrupo` une los asistentes de TODAS las clases del grupo sin
// duplicar por `alumno_id`. Clave de grupo: la MISMA que usa
// `agruparClasesRepetidas` (si cambia una, cambia la otra).
const claveDeGrupo = (clase) =>
    `${clase?.disciplina_nombre || ''}|${clase?.hora_inicio || ''}|${clase?.hora_fin || ''}`;

const esUsuarioPropio = (asistente, usuarioId) =>
    usuarioId != null && asistente != null
    && String(asistente.alumno_id) === String(usuarioId);

export const asistentesDeGrupo = (clasesDelDiaSinAgrupar = [], representante = null,
    asistentesPorClase = {}, usuarioId = null) => {
    if (!representante) return [];
    const clave = claveDeGrupo(representante);
    const delGrupo = (clasesDelDiaSinAgrupar || [])
        .filter((clase) => clase && claveDeGrupo(clase) === clave);
    const clases = delGrupo.length > 0 ? delGrupo : [representante];
    const mapa = asistentesPorClase || {};
    const vistos = new Set();
    const propios = [];
    const resto = [];
    clases.forEach((clase) => {
        const lista = mapa[clase.id];
        (Array.isArray(lista) ? lista : []).forEach((asistente) => {
            if (!asistente) return;
            const id = String(asistente.alumno_id);
            if (vistos.has(id)) return;
            vistos.add(id);
            const copia = { ...asistente };
            if (esUsuarioPropio(copia, usuarioId)) propios.push(copia);
            else resto.push(copia);
        });
    });
    // "Tú" primero; el resto queda en el orden de llegada que trae la API.
    return [...propios, ...resto];
};

// Frase corta de la fila de asistentes bajo la barra de ocupación:
//   0 -> "Sé el primero en reservar"
//   1 -> "Camila Rojas va"  | si es el propio usuario: "Tú vas"
//   2 -> "Camila Rojas y Diego Soto"
//   3+ -> "Camila Rojas, Diego Soto y N más"
// Si el usuario está en la lista, la frase empieza con "Tú".
export const fraseAsistentes = (lista = [], usuarioId = null) => {
    const asistentes = (Array.isArray(lista) ? lista : []).filter(Boolean);
    if (asistentes.length === 0) return 'Sé el primero en reservar';
    const propios = asistentes.filter((a) => esUsuarioPropio(a, usuarioId));
    const resto = asistentes.filter((a) => !esUsuarioPropio(a, usuarioId));
    const nombres = [...propios, ...resto].map((a) => {
        if (esUsuarioPropio(a, usuarioId)) return 'Tú';
        const nombre = String(a?.nombre || '').trim();
        return nombre || 'Alumno';
    });
    const total = nombres.length;
    if (total === 1) return propios.length > 0 ? 'Tú vas' : `${nombres[0]} va`;
    if (total === 2) return `${nombres[0]} y ${nombres[1]}`;
    return `${nombres[0]}, ${nombres[1]} y ${total - 2} más`;
};

// Iniciales para el avatar circular de la lista de asistentes
// ("Camila Rojas" -> "CR"; con un solo nombre, su primera letra).
export const inicialesNombre = (nombre = '') => {
    const palabras = String(nombre || '').trim().split(/\s+/).filter(Boolean);
    if (palabras.length === 0) return '?';
    return palabras.slice(0, 2).map((p) => p.charAt(0).toUpperCase()).join('');
};

// ── Contador de cupos de la tarjeta de reserva móvil ─────────────────────────
// Texto pegado a la barra de ocupación: "5 de 20 reservados" a la izquierda y
// los cupos libres a la derecha ("15 cupos", "1 cupo" o "Sin cupos").
// Devuelve null cuando NO hay un cupo total real: cupo NULL (acceso libre de
// Open Box / Musculación) o cupo 0. Así la tarjeta no pinta "0 de 0" ni NaN.
export const contadorCupos = (clase) => {
    const bruto = clase?.cupo_maximo;
    if (bruto === null || bruto === undefined) return null;
    const total = Math.floor(Number(bruto));
    if (!Number.isFinite(total) || total <= 0) return null;
    const asistentes = Number(clase?.asistentes_confirmados);
    const reservados = Number.isFinite(asistentes) && asistentes > 0 ? Math.floor(asistentes) : 0;
    const libres = Math.max(0, total - reservados);
    return {
        reservados,
        total,
        libres,
        llena: libres === 0,
        textoIzquierda: `${reservados} de ${total} reservados`,
        textoDerecha: libres === 0 ? 'Sin cupos' : `${libres} ${libres === 1 ? 'cupo' : 'cupos'}`,
    };
};

// Helper: separa las clases del día en Mañana (<14:00) / Tarde (>=14:00),
// aplicado DESPUÉS de agrupar las filas repetidas.
export const separarClasesPorFranja = (clases) => {
    const manana = [];
    const tarde = [];
    agruparClasesRepetidas(clases).forEach((c) => {
        const fallback = c.hora_inicio || '00:00';
        const hora = parseInt(fallback.split(':')[0], 10);
        if (hora < 14) {
            manana.push(c);
        } else {
            tarde.push(c);
        }
    });
    return { manana, tarde };
};
