/**
 * horariosGrid — reglas PURAS del grid semanal de Horarios (escritorio y celular).
 *
 * POR QUÉ EXISTE: la pantalla de Horarios tiene dos vistas de los MISMOS datos (el grid
 * Lun-Dom de escritorio y las tarjetas del teléfono). Antes las reglas —días, turnos,
 * colores de los chips, agrupación por franja— vivían dentro del JSX, así que la vista
 * móvil habría tenido que copiarlas y las dos podrían decir cosas distintas de la misma
 * celda. Acá viven una sola vez, son puras (sin React ni fetch) y se prueban en
 * `scripts/test-horarios.mjs`.
 *
 * `grid` es lo que devuelve `GET /api/v1/horarios/grid-semanal`: una fila por
 * (dia_semana, hora_inicio, hora_fin) con la lista de `disciplinas` de esa celda y el
 * `cupo_maximo` (NULL = acceso libre, migración 066).
 */
import { esInsignia, normalizarDisciplina } from './disciplinas.js';
import { hoyChileStr } from './fecha.js';

/** Días de la semana en el orden del backend y de la UI (0=Lunes … 6=Domingo). */
export const DIAS = ['Lunes', 'Martes', 'Miércoles', 'Jueves', 'Viernes', 'Sábado', 'Domingo'];

/** Abreviatura de cada día para la fila de botones del teléfono. */
export const DIAS_CORTOS = ['Lun', 'Mar', 'Mié', 'Jue', 'Vie', 'Sáb', 'Dom'];

/** Turnos del día: mismo rango de horas que pinta la columna izquierda del grid. */
export const TURNOS = [
    { id: 'am', label: 'AM', desde: 7, hasta: 11 },
    { id: 'md', label: 'MD', desde: 12, hasta: 17 },
    { id: 'pm', label: 'PM', desde: 18, hasta: 23 },
];

/** Texto de una celda sin tope (Musculación / Open Box, migración 066). */
export const SIN_CUPO_TEXTO = 'sin cupo (acceso libre)';

// Colores por disciplina para los chips del grid (los nombres vienen de la BD,
// `d.disciplina_nombre`; ver seed `run_setup_test_db.py`: crossfit, Open Box,
// Musculacion, Levantamiento Olimpico y Gap). Las claves se comparan
// NORMALIZADAS (sin tildes, minusculas) para no depender de la capitalizacion
// real del nombre. Disciplinas no listadas caen al color por defecto, que deja
// de parecer un link suelto.
const ESTILO_DISCIPLINA = {
    'musculacion': 'bg-[rgba(59,90,170,0.35)] text-[#f4f6fb] border-[rgba(99,130,220,0.5)]',
    'open box': 'bg-[rgba(34,197,94,0.15)] text-[#86efac] border-[rgba(34,197,94,0.35)]',
    'crossfit': 'bg-[rgba(255,140,0,0.15)] text-[#ffb559] border-[rgba(255,140,0,0.4)]',
    'levantamiento olimpico': 'bg-[rgba(168,85,247,0.15)] text-[#d8b4fe] border-[rgba(168,85,247,0.4)]',
    'gap': 'bg-[rgba(20,184,166,0.15)] text-[#5eead4] border-[rgba(20,184,166,0.35)]',
};
const ESTILO_DEFAULT = 'bg-zinc-800/50 text-zinc-300 border-zinc-600';

/** Clases Tailwind del chip de una disciplina (las comparten escritorio y celular). */
export const estiloChip = (nombre) => ESTILO_DISCIPLINA[normalizarDisciplina(nombre)] || ESTILO_DEFAULT;

/**
 * La disciplina lleva la etiqueta FIJO: la insignia del box (CrossFit) y Levantamiento
 * Olímpico. Es la MISMA regla que ya usaba el detalle de la celda en el escritorio.
 */
export const esFijo = (nombre) => (
    esInsignia(nombre) || normalizarDisciplina(nombre) === 'levantamiento olimpico'
);

/** 'HH:MM' de un 'HH:MM:SS' del backend (o del mismo string ya corto). */
export const horaCorta = (valor) => String(valor || '').slice(0, 5);

/** Clave de la fila del grid: 'HH:MM-HH:MM'. */
export const horaKeyDe = (fila) => `${horaCorta(fila?.hora_inicio)}-${horaCorta(fila?.hora_fin)}`;

/** Clave única de una celda (franja + día): la usan el acordeón y los data-testid. */
export const claveCelda = (horaKey, dia) => `${horaKey}-${dia}`;

/** Turno (AM / MD / PM) de una franja; `null` si la hora no cae en ninguno. */
export const turnoDeHora = (horaKey) => {
    const horaNum = parseInt(String(horaKey || '').slice(0, 2), 10);
    if (!Number.isFinite(horaNum)) return null;
    return TURNOS.find((t) => horaNum >= t.desde && horaNum <= t.hasta) || null;
};

/** ¿La celda es de acceso libre? (`cupo_maximo` NULL o ausente, migración 066). */
export const sinCupo = (cupo) => cupo === null || cupo === undefined;

/**
 * El cupo como se lee en la tarjeta del teléfono: "Cupo: 20" o "sin cupo (acceso libre)".
 * El número 0 no se confunde con NULL: 0 es un cupo válido, NULL es acceso libre.
 */
export const textoCupo = (cupo) => (sinCupo(cupo) ? SIN_CUPO_TEXTO : `Cupo: ${cupo}`);

/** El mayor cupo con tope de una lista; NULL si NINGUNA fila tiene tope. */
const cupoMayor = (valores) => {
    const numeros = valores.filter((v) => !sinCupo(v)).map(Number).filter(Number.isFinite);
    return numeros.length ? Math.max(...numeros) : null;
};

/**
 * Une dos filas de la MISMA celda (mismo día y misma franja): las disciplinas se suman
 * sin repetir y el cupo queda en el mayor con tope (mismo criterio que el
 * `MAX(h.cupo_maximo)` del backend; una sala de acceso libre no le pone tope a la otra).
 */
const fusionarFilas = (previa, nueva) => {
    const disciplinas = [...(previa?.disciplinas || [])];
    for (const d of (nueva?.disciplinas || [])) {
        if (!disciplinas.some((x) => String(x.id) === String(d.id))) disciplinas.push(d);
    }
    return {
        ...previa,
        ...nueva,
        disciplinas,
        cupo_maximo: cupoMayor([previa?.cupo_maximo, nueva?.cupo_maximo]),
    };
};

/**
 * El grid agrupado como lo pinta el escritorio:
 *   · `filas` — las franjas horarias ('HH:MM-HH:MM') presentes en algún día, ordenadas;
 *   · `celdasMap[ franja ][ dia ]` — la celda (con su lista de `disciplinas` y su cupo).
 * Un grid vacío devuelve `{ filas: [], celdasMap: {} }` (la pantalla no revienta y el
 * teléfono muestra "No hay horarios este día.").
 */
export const agruparGrilla = (gridData = []) => {
    const lista = Array.isArray(gridData) ? gridData : [];
    const filas = [...new Set(lista.map(horaKeyDe))].sort((a, b) => a.localeCompare(b));
    const celdasMap = {};
    for (const fila of lista) {
        const horaKey = horaKeyDe(fila);
        if (!celdasMap[horaKey]) celdasMap[horaKey] = {};
        const dia = fila?.dia_semana;
        const previa = celdasMap[horaKey][dia];
        celdasMap[horaKey][dia] = previa ? fusionarFilas(previa, fila) : fila;
    }
    return { filas, celdasMap };
};

/**
 * Las franjas de UN día, ordenadas por hora de inicio: es la lista que dibuja la vista
 * móvil. Si el grid trae dos filas de la misma franja (dos disciplinas en el mismo
 * horario), salen como UNA sola tarjeta con las dos disciplinas, igual que la celda del
 * escritorio. Un día sin horarios devuelve [].
 */
export const franjasDelDia = (gridData, dia) => {
    const { filas, celdasMap } = agruparGrilla(gridData);
    return filas
        .map((horaKey) => {
            const cell = celdasMap[horaKey]?.[dia];
            if (!cell) return null;
            const [horaInicio, horaFin] = horaKey.split('-');
            return {
                clave: claveCelda(horaKey, dia),
                horaKey,
                horaInicio,
                horaFin,
                turno: turnoDeHora(horaKey),
                disciplinas: cell.disciplinas || [],
                cupo_maximo: sinCupo(cell.cupo_maximo) ? null : cell.cupo_maximo,
            };
        })
        .filter(Boolean);
};

/**
 * Día de HOY en el calendario chileno, como índice del grid (0=Lunes … 6=Domingo).
 * Se usa `hoyChileStr` (`utils/fecha`) para que la vista móvil no arranque en el día
 * equivocado entre las 20:00 y las 23:59 CLT (el reloj del proceso está en UTC).
 * Una fecha ilegible cae a Lunes (0): el selector siempre queda con un día marcado.
 */
export const indiceDiaHoy = (hoy = hoyChileStr()) => {
    const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(String(hoy || ''));
    if (!m) return 0;
    const js = new Date(Date.UTC(Number(m[1]), Number(m[2]) - 1, Number(m[3]))).getUTCDay();
    return (js + 6) % 7;
};

/** ¿La franja tocada es la abierta? (acordeón de la vista móvil, una a la vez). */
export const franjaAbierta = (abierta, clave) => (
    abierta != null && String(abierta) === String(clave)
);

/** Regla del acordeón: tocar la abierta la cierra; tocar otra deja sólo esa abierta. */
export const alternarFranja = (abierta, clave) => (
    franjaAbierta(abierta, clave) ? null : clave
);

/** Nombre accesible de una celda vacía del grid: "Agregar horario el {Día} a las {hora}". */
export const etiquetaCeldaVacia = (dia, horaKey) => {
    const [horaInicio] = String(horaKey || '').split('-');
    return `Agregar horario el ${DIAS[dia] || 'día'} a las ${horaInicio || ''}`;
};

/**
 * Disciplinas que AÚN no están en una celda: las que ya están se ocultan del
 * "+ Agregar disciplina a este horario" y las inactivas no se ofrecen. Es la misma
 * regla que usaba el detalle de la celda de escritorio.
 */
export const disciplinasDisponibles = (disciplinas, cell) => {
    const usadas = (cell?.disciplinas || []).map((d) => d.disciplina_id);
    return (disciplinas || []).filter((d) => !usadas.includes(d.id) && d.activo !== false);
};

/** Primera disciplina ACTIVA del catálogo (la que viene elegida en "Nuevo horario"). */
export const primeraDisciplinaActiva = (disciplinas) => (
    (disciplinas || []).find((d) => d && d.activo !== false)?.id ?? ''
);

/**
 * Valores iniciales del modal "Nuevo horario": primera disciplina activa, el día y la
 * franja pedidos (por defecto Lunes 10:00-11:00) y cupo 20. El modal es el MISMO para
 * las dos vistas y para el botón "+ Agregar disciplina a este horario".
 */
export const datosFormularioNuevo = ({
    disciplinaId = '', dia = 0, horaKey = '10:00-11:00',
} = {}) => {
    const [horaInicio, horaFin] = String(horaKey || '').split('-');
    return {
        disciplina_id: disciplinaId,
        dia_semana: dia,
        hora_inicio: horaInicio || '10:00',
        hora_fin: horaFin || '11:00',
        cupo_maximo: 20,
    };
};
