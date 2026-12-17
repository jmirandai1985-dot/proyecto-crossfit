/**
 * ciclosPlan — reglas PURAS de las etapas (ciclos) de un plan EXTENDIDO en el Inicio
 * del alumno.
 *
 * Un plan extendido (trimestral 3 / semestral 6 / anual 12) se recarga mes a mes:
 * `periodo_meses` es el total de ciclos, `recargas_pendientes` los ciclos que faltan
 * recargar y `proxima_recarga` el inicio (00:00 hora de Chile) del próximo ciclo.
 * Ciclo actual = periodo_meses - recargas_pendientes; p. ej. trimestral con 1 recarga
 * pendiente = "Ciclo 2 de 3".
 *
 * Los planes normales e ilimitados NO tienen etapas: `esPlanExtendido` devuelve false
 * y `etapasDelPlan` devuelve []. Todo es puro (sin React ni red) y se prueba en
 * `scripts/test-ciclos-plan.mjs`.
 *
 * Las fechas se leen en el calendario de CHILE reutilizando los helpers existentes:
 * `toChileFechaStr` / `fechaSolaAInstante` / `hoyChileStr` (utils/fecha.js) y
 * `diasEntre` (utils/evolucionRM.js, anclado a mediodía UTC).
 */
import { diasEntre } from './evolucionRM.js';
import { fechaSolaAInstante, hoyChileStr, toChileFechaStr } from './fecha.js';

/** Periodo válido de un plan extendido (total de ciclos); 0 si no aplica. */
const periodoValido = (periodoMeses) => {
    const n = Number(periodoMeses);
    return Number.isInteger(n) && n > 1 ? n : 0;
};

/** Total de ciclos del plan extendido (= periodo_meses); 0 en planes normales. */
export const totalCiclos = (membresia) => periodoValido(membresia?.periodo_meses);

/**
 * ¿La membresía es de un plan extendido activo? Un plan normal (periodo_meses NULL),
 * un ilimitado o una membresía sin suscripción devuelven false.
 */
export const esPlanExtendido = (membresia) => Boolean(
    membresia
    && membresia.activa !== false
    && !membresia.es_ilimitado
    && totalCiclos(membresia) > 0
);

/**
 * ¿La membresía es un plan FULL especial de migración (periodo extendido +
 * ilimitado)? En Full la tarjeta de etapas muestra SÓLO el vencimiento, sin
 * ciclos de recarga (no tiene `recargas_pendientes` ni `proxima_recarga`).
 */
export const esPlanFull = (membresia) => Boolean(
    membresia
    && membresia.activa !== false
    && membresia.es_ilimitado === true
    && totalCiclos(membresia) > 0
);

/** Recargas pendientes como entero >= 0, o null si el dato no vino. */
const pendientesDe = (membresia) => {
    const bruto = membresia?.recargas_pendientes;
    if (bruto === null || bruto === undefined || bruto === '') return null;
    const n = Number(bruto);
    return Number.isFinite(n) ? Math.max(0, Math.trunc(n)) : null;
};

/**
 * Ciclo actual (1..total): `periodo_meses - recargas_pendientes`. Si falta
 * `recargas_pendientes` se asume 0 (no se inventan recargas) y queda en el último.
 * 0 si no es un plan extendido.
 */
export const cicloActual = (membresia) => {
    const total = totalCiclos(membresia);
    if (total <= 0) return 0;
    const pendientes = pendientesDe(membresia) ?? 0;
    return Math.min(total, Math.max(1, total - pendientes));
};

/** Día de CHILE ('YYYY-MM-DD') de un instante ISO o de una fecha sola. */
const diaChileDe = (valor) => {
    if (!valor) return '';
    const texto = String(valor);
    if (texto.length === 10) return toChileFechaStr(fechaSolaAInstante(texto));
    return toChileFechaStr(valor);
};

/**
 * Días de calendario de Chile entre `hoy` ('YYYY-MM-DD', por defecto el día chileno
 * actual) y `iso` (instante o fecha). 0 si la fecha es hoy o ya pasó; null si alguna
 * fecha es ilegible o falta.
 */
export const diasHastaFechaChile = (hoy, iso) => {
    const objetivo = diaChileDe(iso);
    if (!objetivo) return null;
    const desde = hoy ? String(hoy) : hoyChileStr();
    return diasEntre(desde, objetivo);
};

/** Fecha legible corta de Chile: "20 de dic". */
const fechaCortaChile = (valor) => {
    const texto = String(valor || '');
    if (!texto) return '';
    const d = texto.length === 10 ? new Date(`${texto}T12:00:00Z`) : new Date(valor);
    if (Number.isNaN(d.getTime())) return '';
    const partes = new Intl.DateTimeFormat('es-CL', {
        timeZone: 'America/Santiago', day: 'numeric', month: 'short',
    }).formatToParts(d);
    const dia = partes.find((p) => p.type === 'day')?.value || '';
    const mes = (partes.find((p) => p.type === 'month')?.value || '').replace('.', '');
    return dia && mes ? `${dia} de ${mes}` : '';
};

/** Fecha legible de Chile con mes completo: "19 de enero". */
export const fechaLargaChile = (valor) => {
    const texto = String(valor || '');
    if (!texto) return '';
    const d = texto.length === 10 ? new Date(`${texto}T12:00:00Z`) : new Date(valor);
    if (Number.isNaN(d.getTime())) return '';
    return new Intl.DateTimeFormat('es-CL', {
        timeZone: 'America/Santiago', day: 'numeric', month: 'long',
    }).format(d);
};

/** Nombre del tipo de plan según el periodo: "Plan trimestral" / "semestral" / "anual". */
export const nombreTipoPlan = (periodoMeses) => {
    const n = Number(periodoMeses);
    if (n === 3) return 'Plan trimestral';
    if (n === 6) return 'Plan semestral';
    if (n === 12) return 'Plan anual';
    return Number.isInteger(n) && n > 1 ? `Plan de ${n} meses` : '';
};

const numeroClases = (valor) => {
    if (valor === null || valor === undefined || valor === '') return null;
    const n = Number(valor);
    return Number.isFinite(n) && n >= 0 ? Math.trunc(n) : null;
};

const textoClases = (n) => (n === null ? '' : `${n} ${n === 1 ? 'clase' : 'clases'}`);

/**
 * Etapas a pintar para un plan extendido. Devuelve un arreglo (máximo 3 elementos):
 *   anterior  — sólo si ciclo actual > 1: { tipo, numero, clases: null, texto: 'Completado' }
 *   actual    — siempre: clases = clases_disponibles, texto "Vence en X días"
 *               (días hasta `proxima_recarga`; en el ÚLTIMO ciclo, hasta `fecha_vencimiento`)
 *   siguiente — sólo si quedan recargas y hay `proxima_recarga`:
 *               clases = clases_totales (por ciclo), texto "Empieza el 20 de dic"
 * Cada etapa trae `ariaLabel` ("Ciclo 2, 12 clases, vence en 4 días").
 *
 * Datos faltantes: si `recargas_pendientes` es null, o si hay ciclo siguiente pero falta
 * `proxima_recarga`, se devuelve SÓLO la etapa actual y sin texto de fecha (no se
 * inventan fechas).
 */
export const etapasDelPlan = (membresia, hoy = hoyChileStr()) => {
    if (!esPlanExtendido(membresia)) return [];
    const actual = cicloActual(membresia);
    const pendientes = pendientesDe(membresia);
    const proxima = membresia.proxima_recarga || null;
    const clasesActual = numeroClases(membresia.clases_disponibles);
    const clasesCiclo = numeroClases(membresia.clases_totales);

    const etapaActual = (dias, texto) => ({
        tipo: 'actual',
        numero: actual,
        clases: clasesActual,
        texto,
        dias,
        ariaLabel: [
            `Ciclo ${actual}`,
            textoClases(clasesActual),
            texto ? texto.toLowerCase() : '',
        ].filter(Boolean).join(', '),
    });

    // Datos incompletos: sin recargas_pendientes, o sin proxima_recarga cuando hace
    // falta para el ciclo siguiente => sólo la etapa actual y sin fechas.
    if (pendientes === null || (pendientes > 0 && !proxima)) {
        return [etapaActual(null, '')];
    }

    const etapas = [];
    if (actual > 1) {
        etapas.push({
            tipo: 'anterior',
            numero: actual - 1,
            clases: null,
            texto: 'Completado',
            ariaLabel: `Ciclo ${actual - 1}, completado`,
        });
    }

    // Etapa actual: vence al empezar el próximo ciclo; en el último ciclo, al vencer el plan.
    const objetivo = pendientes > 0
        ? proxima
        : (membresia.fecha_vencimiento || null);
    const dias = diasHastaFechaChile(hoy, objetivo);
    const textoActual = dias === null
        ? ''
        : dias <= 0
            ? 'Vence hoy'
            : `Vence en ${dias} ${dias === 1 ? 'día' : 'días'}`;
    etapas.push(etapaActual(dias, textoActual));

    if (pendientes > 0) {
        const inicio = fechaCortaChile(proxima);
        const textoInicio = inicio ? `Empieza el ${inicio}` : '';
        etapas.push({
            tipo: 'siguiente',
            numero: actual + 1,
            clases: clasesCiclo,
            texto: textoInicio,
            ariaLabel: [
                `Ciclo ${actual + 1}`,
                textoClases(clasesCiclo),
                textoInicio ? textoInicio.toLowerCase() : '',
            ].filter(Boolean).join(', '),
        });
    }
    return etapas;
};

