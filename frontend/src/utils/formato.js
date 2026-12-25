/**
 * Formato chileno centralizado (decisión 7 de la auditoría de cifras).
 *
 * - Montos SIEMPRE completos con punto de miles: `$1.234.567`.
 * - El compacto (`$1,2 M` / `$108K`) queda sólo para ejes de gráficos angostos
 *   donde no cabe el monto completo.
 * - Fechas y cortes "hoy/mes" se calculan en America/Santiago (`utils/fecha`).
 */
export const formatCLP = (value) => {
    if (value === null || value === undefined || value === '') return '—';
    const numero = Number(value);
    if (!Number.isFinite(numero)) return '—';
    return `$${Math.round(numero).toLocaleString('es-CL')}`;
};

export const formatNumero = (value) => {
    if (value === null || value === undefined || value === '') return '—';
    const numero = Number(value);
    if (!Number.isFinite(numero)) return '—';
    return numero.toLocaleString('es-CL');
};

/** Compacto SOLO para ejes de gráficos angostos (coma decimal chilena). */
export const formatCompactCLP = (value) => {
    const numero = Number(value);
    if (!Number.isFinite(numero)) return '$0';
    if (Math.abs(numero) >= 1000000) {
        const m = (numero / 1000000).toLocaleString('es-CL', {
            minimumFractionDigits: 0, maximumFractionDigits: 1,
        });
        return `$${m} M`;
    }
    if (Math.abs(numero) >= 1000) {
        const k = (numero / 1000).toLocaleString('es-CL', {
            maximumFractionDigits: 0,
        });
        return `$${k}K`;
    }
    return `$${numero.toLocaleString('es-CL')}`;
};

/** Porcentaje con coma decimal chilena: "50%" o "62,5%". Sin dato -> "Sin datos". */
export const formatPorcentaje = (value) => {
    if (value === null || value === undefined || value === '') return 'Sin datos';
    const numero = Number(value);
    if (!Number.isFinite(numero)) return 'Sin datos';
    return `${numero.toLocaleString('es-CL', { maximumFractionDigits: 2 })}%`;
};

/** "62% (en 4 de 9 clases)" o "Sin datos". */
export const porcentajeConBase = (pct, conDato, total) => {
    if (pct === null || pct === undefined) return 'Sin datos';
    const numero = Number(pct);
    if (!Number.isFinite(numero)) return 'Sin datos';
    const texto = formatPorcentaje(numero);
    if (conDato === null || conDato === undefined
        || total === null || total === undefined) return texto;
    return `${texto} (en ${conDato} de ${total} clases)`;
};

/**
 * Nota informativa del cálculo de ocupación / asistencia real:
 * "Calculado con las 5 clases con asistencia marcada de 20 realizadas".
 * No es un aviso de umbral: el porcentaje se calcula desde la primera clase marcada.
 */
export const notaOcupacion = (conAsistencia, totalClases) => {
    const con = Number(conAsistencia || 0);
    const total = Number(totalClases || 0);
    return `Calculado con las ${con} clases con asistencia marcada de ${total} realizadas`;
};

/**
 * Texto de ocupación con su nota de cálculo:
 *  - con datos: "62% · Calculado con las 5 clases con asistencia marcada de 20 realizadas"
 *  - sin datos (None = no hay ninguna clase con asistencia marcada): solo la nota
 *  - `incluirPorcentaje: false` devuelve solo la nota.
 */
export const textoOcupacion = (pct, conAsistencia, totalClases,
    { incluirPorcentaje = true } = {}) => {
    const nota = notaOcupacion(conAsistencia, totalClases);
    if (!incluirPorcentaje || pct === null || pct === undefined
        || !Number.isFinite(Number(pct))) {
        return nota;
    }
    return `${formatPorcentaje(pct)} · ${nota}`;
};
