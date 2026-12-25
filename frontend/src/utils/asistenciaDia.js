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

// ── Clases con reservas y filtros por contador ────────────────────────────────
// La lista de la pantalla muestra SOLO clases con al menos una reserva activa (las de
// "0 de 0" no aparecen). Los tres contadores son filtros pinchables que se combinan
// con el filtro de disciplina; sus NÚMEROS no cambian de significado (siguen saliendo
// de `contadoresDeClases` sobre el filtro de disciplina).
export const CONTADOR_RESERVARON = 'reservaron';
export const CONTADOR_ASISTIERON = 'asistieron';
export const CONTADOR_SIN_MARCAR = 'sin_marcar';
export const FILTROS_CONTADOR = [
    CONTADOR_RESERVARON, CONTADOR_ASISTIERON, CONTADOR_SIN_MARCAR,
];
export const MENSAJE_SIN_RESERVAS = 'Aún no hay reservas para hoy.';

/** ¿La clase tiene al menos una reserva activa? */
export const tieneReservas = (clase) => reservaronDe(clase) > 0;

/** Clases del día que se listan por defecto: sólo las que tienen reservas. */
export const clasesConReservas = (clases = []) =>
    (clases || []).filter(tieneReservas);

/** Normaliza el filtro de contador: cualquier valor raro cae en "Reservaron". */
export const normalizarFiltroContador = (valor) => (
    FILTROS_CONTADOR.includes(valor) ? valor : CONTADOR_RESERVARON
);

/**
 * Tocar la tarjeta que YA está activa vuelve al filtro por defecto ("Reservaron");
 * tocar otra cambia a esa. (Para "Reservaron" activa el resultado es el mismo.)
 */
export const alternarFiltroContador = (actual, tocado) => {
    const siguiente = normalizarFiltroContador(tocado);
    return normalizarFiltroContador(actual) === siguiente
        ? CONTADOR_RESERVARON
        : siguiente;
};

/**
 * Filtra la lista del día según el contador elegido:
 *   reservaron -> clases con reservas (estado por defecto)
 *   asistieron -> clases donde ya asistió al menos un alumno
 *   sin_marcar -> clases con alumnos pendientes de marcar
 * Las clases sin reservas NUNCA entran, sea cual sea el filtro.
 */
export const filtrarPorContador = (clases = [], filtro = CONTADOR_RESERVARON) => {
    const base = clasesConReservas(clases);
    switch (normalizarFiltroContador(filtro)) {
        case CONTADOR_ASISTIERON:
            return base.filter((clase) => asistieronDe(clase) > 0);
        case CONTADOR_SIN_MARCAR:
            return base.filter((clase) => sinMarcarDe(clase) > 0);
        default:
            return base;
    }
};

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

// ── Asignar coach desde la tarjeta (solo admin) ───────────────────────────────
// La lista del modal sale de dos consultas que ya existen:
//   · `GET /usuarios/?rol=coach` (padrón de coaches del box: id, nombre, estado, activo)
//   · `GET /coach-disciplinas` (relaciones coach↔disciplina, con `activo`)
// El filtro por disciplina de la clase es puro y se prueba en `scripts/test-asistencia-dia.mjs`.

/** Un coach está activo si su registro lo está (`estado='activo'` o, sin estado, `activo=true`). */
export const coachActivo = (coach) => (
    coach?.estado ? coach.estado === 'activo' : coach?.activo === true
);

/** Relaciones coach↔disciplina ACTIVAS: `{ coach_id (texto): [disciplina_id (texto), ...] }`. */
export const disciplinasPorCoach = (relaciones = []) => {
    const mapa = {};
    (relaciones || []).forEach((relacion) => {
        if (!relacion || !relacion.activo) return;
        const coachId = String(relacion.coach_id);
        if (!mapa[coachId]) mapa[coachId] = [];
        mapa[coachId].push(String(relacion.disciplina_id));
    });
    return mapa;
};

/** Coaches activos del box (con nombre), sin bajas ni cuentas sin estado activo. */
export const coachesActivos = (coaches = []) => (coaches || []).filter(
    (coach) => coach && coach.id !== null && coach.id !== undefined && coach.nombre
        && coachActivo(coach),
);

/** Coaches activos con relación ACTIVA a la disciplina de la clase (lista por defecto). */
export const coachesDeDisciplina = (coaches = [], relaciones = [], disciplinaId) => {
    if (disciplinaId === null || disciplinaId === undefined || disciplinaId === '') return [];
    const mapa = disciplinasPorCoach(relaciones);
    const objetivo = String(disciplinaId);
    return coachesActivos(coaches).filter(
        (coach) => (mapa[String(coach.id)] || []).includes(objetivo),
    );
};

/** Resto de los coaches activos del box ("Ver otros coaches"). */
export const otrosCoaches = (coaches = [], relaciones = [], disciplinaId) => {
    const deLaDisciplina = new Set(
        coachesDeDisciplina(coaches, relaciones, disciplinaId).map((coach) => String(coach.id)),
    );
    return coachesActivos(coaches).filter(
        (coach) => !deLaDisciplina.has(String(coach.id)),
    );
};

/** ¿Ese coach es cobertura? (no pertenece a la disciplina de la clase -> modo emergencia). */
export const esCoberturaCoach = (coachId, coaches = [], relaciones = [], disciplinaId) => {
    if (coachId === null || coachId === undefined || coachId === '') return false;
    const deLaDisciplina = new Set(
        coachesDeDisciplina(coaches, relaciones, disciplinaId).map((coach) => String(coach.id)),
    );
    return !deLaDisciplina.has(String(coachId));
};

/** Disciplinas REALES con clases hoy, en el orden en que llegan (sin hardcodear). */
export const disciplinasDeClases = (clases = []) => {
    // (El llamador pasa `clasesConReservas(clases)` para que los chips muestren sólo
    // disciplinas con al menos una clase con reservas.)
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

// ── Orden del día, clase más cercana y próximas clases ────────────────────────
// El endpoint `GET /asistencia/clases-hoy` manda las clases por hora ascendente; la
// pantalla necesita ver PRIMERO lo que está en curso o viene, y las terminadas al
// final (plegadas). Todo es puro y sin reloj del navegador: el estado (`en_curso`,
// `proxima`, `realizada`) lo decide el backend con la hora de Chile.

const minutosDeHora = (valor) => {
    if (valor === null || valor === undefined || valor === '') return Number.POSITIVE_INFINITY;
    const partes = String(valor).split(':');
    const horas = Number(partes[0]);
    const minutos = partes.length > 1 ? Number(partes[1]) : 0;
    if (!Number.isFinite(horas) || horas < 0) return Number.POSITIVE_INFINITY;
    return horas * 60 + (Number.isFinite(minutos) ? minutos : 0);
};

const compararPorHora = (a, b) => {
    const horaA = minutosDeHora(a?.hora_inicio);
    const horaB = minutosDeHora(b?.hora_inicio);
    if (horaA !== horaB) return horaA - horaB;
    return (Number(a?.id) || 0) - (Number(b?.id) || 0);
};

/** ¿La clase ya terminó? El backend la marca `realizada` (en curso sigue viva). */
export const esClaseTerminada = (clase) => clase?.estado === 'realizada';

/** Clases que todavía no terminan: en curso primero y luego las próximas por hora. */
export const clasesActivas = (clases = []) => [...(clases || [])]
    .filter((clase) => !esClaseTerminada(clase))
    .sort((a, b) => (
        (a?.estado === 'en_curso' ? 0 : 1) - (b?.estado === 'en_curso' ? 0 : 1)
        || compararPorHora(a, b)
    ));

/** Clases terminadas, en orden horario (van al final de la pantalla, plegadas). */
export const clasesTerminadas = (clases = []) => [...(clases || [])]
    .filter(esClaseTerminada)
    .sort(compararPorHora);

/**
 * Reparto del día en el orden que muestra la pantalla:
 *   activas    — en curso o por venir (la más cercana primero, luego por hora);
 *   terminadas — al final, por hora.
 * No muta la lista recibida.
 */
export const ordenarClasesDia = (clases = []) => ({
    activas: clasesActivas(clases),
    terminadas: clasesTerminadas(clases),
});

/** La clase más cercana: la que está en curso o, si no hay, la próxima más temprana. */
export const claseMasCercana = (clases = []) => clasesActivas(clases)[0] || null;

/**
 * Próximas `max` clases NO terminadas (para la tarjeta del Dashboard): en curso primero
 * y luego por hora. Si hay menos que `max`, devuelve las que haya; nunca las terminadas.
 */
export const proximasClases = (clases = [], max = 3) => {
    const n = Number(max);
    const limite = Number.isFinite(n) ? Math.max(0, Math.trunc(n)) : 0;
    if (limite === 0) return [];
    return clasesActivas(clases).slice(0, limite);
};

// ── Clases de hoy SIN COACH: quién está libre a esa hora ──────────────────────
// El aviso "N clases de hoy sin coach" del Dashboard y del Inicio móvil abre un panel con
// ESAS clases (misma regla: `sinCoach`) y, por clase, los coaches que pueden tomarla.
// "Libre" = coach activo del box que no tiene otra clase de HOY cuyo horario se solape con
// la de esta clase. Todo se calcula con las clases del día que la pantalla ya cargó
// (`GET /asistencia/clases-hoy`): no hay endpoint nuevo ni consulta extra.
// Probado en `scripts/test-clases-sin-coach.mjs`.

/** Minutos desde las 00:00 de una hora 'HH:MM' (o 'HH:MM:SS'); NaN si no sirve. */
const minutosDeTramo = (valor) => {
    if (valor === null || valor === undefined || valor === '') return Number.NaN;
    const partes = String(valor).split(':');
    const horas = Number(partes[0]);
    const minutos = partes.length > 1 ? Number(partes[1]) : 0;
    if (!Number.isFinite(horas)) return Number.NaN;
    return horas * 60 + (Number.isFinite(minutos) ? minutos : 0);
};

/** Tramo [inicio, fin) en minutos. Sin `hora_fin` válida se toma 1 minuto de ocupación. */
const tramoDeClase = (clase) => {
    const inicio = minutosDeTramo(clase?.hora_inicio);
    if (!Number.isFinite(inicio)) return null;
    const fin = minutosDeTramo(clase?.hora_fin);
    return { inicio, fin: Number.isFinite(fin) && fin > inicio ? fin : inicio + 1 };
};

/**
 * ¿Los horarios de las dos clases se solapan? Las CONTIGUAS no: una clase de 09:00 a 10:00
 * y la siguiente de 10:00 a 11:00 las puede dictar el mismo coach.
 */
export const horariosSeSolapan = (claseA, claseB) => {
    const a = tramoDeClase(claseA);
    const b = tramoDeClase(claseB);
    if (!a || !b) return false;
    return a.inicio < b.fin && b.inicio < a.fin;
};

/**
 * Identidad del coach que la clase ya tiene asignado. La fuente es `coach_id` (que
 * `GET /asistencia/clases-hoy` manda desde que se agregó, junto al nombre `coach`). El
 * respaldo por NOMBRE queda sólo para cuando `coach_id` no viene (un backend viejo durante
 * el despliegue): ahí se busca ese nombre en el padrón de coaches y, si no está (coach dado
 * de baja), se compara por nombre igual, así esa clase sigue ocupando a quien corresponda.
 */
const identidadCoachDeClase = (clase, coaches = []) => {
    const id = clase?.coach_id;
    if (id !== null && id !== undefined && id !== '') return `id:${id}`;
    const nombre = String(clase?.coach || '').trim().toLowerCase();
    if (!nombre) return null;
    const enPadron = (coaches || []).find(
        (coach) => String(coach?.nombre || '').trim().toLowerCase() === nombre,
    );
    return enPadron ? `id:${enPadron.id}` : `nombre:${nombre}`;
};

/** ¿El coach ya tiene otra clase de hoy que se solapa con esta? La propia clase no cuenta. */
export const coachOcupadoEnClase = (clase, coach, clasesDelDia = [], coaches = []) => {
    if (!clase || !coach) return false;
    const suya = `id:${coach.id}`;
    const suNombre = `nombre:${String(coach.nombre || '').trim().toLowerCase()}`;
    return (clasesDelDia || []).some((otra) => {
        if (!otra || String(otra.id) === String(clase.id)) return false;
        const deOtra = identidadCoachDeClase(otra, coaches);
        if (deOtra === null) return false;
        return (deOtra === suya || deOtra === suNombre) && horariosSeSolapan(clase, otra);
    });
};

/**
 * Clase sin coach que TODAVÍA se puede cubrir: exige coach, no lo tiene y no está terminada
 * (`realizada`). Es la regla del aviso "N clases de hoy sin coach" (Dashboard e Inicio
 * móvil) y de las filas de su panel: las dos cosas leen esto, así el número del aviso y la
 * cantidad de filas coinciden siempre. Una clase que ya terminó sin coach no es trabajo
 * pendiente de hoy.
 *
 * DIFERENCIA con `sinCoach`: esa NO mira el estado y es la que usa la tarjeta de la pantalla
 * Asistencia (`TarjetaClaseAsistencia.jsx`), donde sí se puede asignar coach a una clase
 * terminada (el admin corrige el registro después). Por eso son dos funciones y no una.
 */
export const sinCoachPorCubrir = (clase) => sinCoach(clase) && !esClaseTerminada(clase);

/**
 * Clases del día sin coach que todavía se pueden cubrir (misma regla: `sinCoachPorCubrir`),
 * por hora de inicio. Es EXACTAMENTE el número del aviso del Dashboard y del Inicio móvil,
 * así la cantidad de filas del panel no puede discrepar del contador.
 */
export const clasesSinCoach = (clases = []) => [...(clases || [])]
    .filter(sinCoachPorCubrir)
    .sort(compararPorHora);

/**
 * Coaches que pueden tomar la clase: activos, LIBRES a su hora y con los de la disciplina
 * de la clase PRIMERO (`relaciones` = coach↔disciplina, la misma consulta del modal de
 * Asignar coach). Los demás quedan al final: el panel los muestra bajo "Otros coaches" y
 * se asignan como cobertura (`modo_emergencia`), igual que ese modal.
 */
export const coachesLibresParaClase = (
    clase, clasesDelDia = [], coaches = [], relaciones = [],
) => {
    if (!clase) return [];
    const libres = coachesActivos(coaches).filter(
        (coach) => !coachOcupadoEnClase(clase, coach, clasesDelDia, coaches),
    );
    const deLaDisciplina = new Set(
        coachesDeDisciplina(coaches, relaciones, clase?.disciplina_id)
            .map((coach) => String(coach.id)),
    );
    return [
        ...libres.filter((coach) => deLaDisciplina.has(String(coach.id))),
        ...libres.filter((coach) => !deLaDisciplina.has(String(coach.id))),
    ];
};

/** "09:00 – 10:00" (inicio a fin tal como los manda el backend); vacío si no hay hora. */
export const rangoHorario = (clase) => {
    const inicio = String(clase?.hora_inicio || '').slice(0, 5);
    const fin = String(clase?.hora_fin || '').slice(0, 5);
    if (!inicio) return '';
    return fin ? `${inicio} – ${fin}` : inicio;
};

/** "09:00" (hora de inicio, para el texto de confirmación). */
export const horaInicioCorta = (clase) => String(clase?.hora_inicio || '').slice(0, 5);

/**
 * Para el filtro "Sin marcar": deja PRIMERO los alumnos pendientes (sin asistencia) y
 * después los que ya tienen asistencia. No muta la lista original.
 */
export const pendientesPrimero = (reservas = []) => {
    const lista = Array.isArray(reservas) ? reservas : [];
    return [
        ...lista.filter((reserva) => !reserva?.asistio),
        ...lista.filter((reserva) => reserva?.asistio),
    ];
};

/** Insignia de la clase destacada: "En curso" si ya empezó; si no, "Próxima". */
export const insigniaCercana = (clase) => {
    if (!clase) return '';
    return clase.estado === 'en_curso' ? 'En curso' : 'Próxima';
};

/**
 * Cupo máximo de la clase. `cupo_maximo` NULL/0 = acceso libre / sin tope
 * (Musculación / Open Box): no hay denominador para la barra.
 */
export const cupoDe = (clase) => {
    const cupo = Number(clase?.cupo_maximo);
    return Number.isFinite(cupo) && cupo > 0 ? cupo : 0;
};

/**
 * Datos de la barra de reservas de la clase:
 *   · con cupo -> { reservas, cupo, pct (0..100 acotado), hayCupo: true, texto: "14 de 20" }
 *   · sin cupo -> { reservas, cupo: 0, pct: 0, hayCupo: false, texto: "14 reservas" }
 * El relleno no pasa del 100% aunque las reservas superen el cupo; el texto muestra
 * los números reales.
 */
export const barraReservas = (clase) => {
    const reservas = reservaronDe(clase);
    const cupo = cupoDe(clase);
    if (cupo <= 0) {
        return {
            reservas,
            cupo: 0,
            pct: 0,
            hayCupo: false,
            texto: `${reservas} ${reservas === 1 ? 'reserva' : 'reservas'}`,
        };
    }
    const pct = Math.min(100, Math.round((reservas / cupo) * 100));
    return { reservas, cupo, pct, hayCupo: true, texto: `${reservas} de ${cupo}` };
};
