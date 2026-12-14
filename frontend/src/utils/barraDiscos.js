/**
 * Barra olímpica de discos de la tarjeta "Clases restantes" del Inicio móvil.
 *
 * Reglas puras (sin React) y umbrales en UN solo lugar:
 *   · plan con clases: se SACAN discos (pares proporcionales a las clases que quedan);
 *   · plan ilimitado: se AGREGAN discos (cada 2 clases asistidas suma un par; a las 16
 *     clases la barra está llena y cuenta un "levantamiento completo");
 *   · aviso de renovación: sólo con pocas clases (plan con clases) o pocos días.
 */
export const PARES = 8;
export const CLASES_POR_BARRA_ILIMITADO = 16;
export const UMBRAL_CLASES_RENOVAR = 3;
export const UMBRAL_DIAS_RENOVAR = 5;

export const paresConClases = (totales, restantes) => {
    const quedan = Number(restantes) || 0;
    if (quedan <= 0) return 0;
    const total = Number(totales) || 0;
    // Sin total confiable (NULL o <= 0): el cupo que queda ES el total -> barra llena.
    if (total <= 0) return PARES;
    return Math.min(PARES, Math.max(0, Math.ceil(quedan / (total / PARES))));
};

export const paresIlimitado = (asistidas) => {
    const n = Number(asistidas) || 0;
    if (n <= 0) return 0;
    const ciclo = n % CLASES_POR_BARRA_ILIMITADO;
    if (ciclo === 0) return PARES;
    return Math.ceil(ciclo / 2);
};

export const levantamientosCompletos = (asistidas) => {
    const n = Number(asistidas) || 0;
    if (n <= 0) return 0;
    return Math.floor(n / CLASES_POR_BARRA_ILIMITADO);
};

export const debeMostrarRenovar = ({ ilimitado = false, clases = 0, dias = 0 } = {}) => {
    const disponibles = Number(clases) || 0;
    const restantesDias = Number(dias) || 0;
    return (!ilimitado && disponibles <= UMBRAL_CLASES_RENOVAR)
        || restantesDias <= UMBRAL_DIAS_RENOVAR;
};
