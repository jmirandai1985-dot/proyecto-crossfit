/**
 * Barra olímpica de discos de la tarjeta "Tu plan" del Inicio móvil.
 *
 * UN DISCO = UNA CLASE (o un grupo de clases cuando el plan supera MAX_DISCOS):
 *   · plan con clases: `discosPlan(total, restantes)` dice cuántos discos hay, cuántos
 *     están usados y cada cuántas clases se agrupa cada disco;
 *   · plan ilimitado: `discosIlimitado(asistidas)` carga una barra fija de 16 discos
 *     (cada clase suma un disco) y `levantamientosCompletos` / `paraElProximo` dan los hitos;
 *   · `discosBarra` resume qué disco (lado/índice) está presente y en qué paso sale;
 *   · aviso de renovación: sólo con pocas clases (plan con clases) o pocos días.
 */
export const MAX_DISCOS = 24;
export const CLASES_POR_BARRA_ILIMITADO = 16;
export const UMBRAL_CLASES_RENOVAR = 3;
export const UMBRAL_DIAS_RENOVAR = 5;

const numero = (valor) => {
    const n = Number(valor);
    return Number.isFinite(n) ? n : 0;
};

export const discosPlan = (totales, restantes) => {
    const quedan = Math.max(0, Math.floor(numero(restantes)));
    const totalesNum = numero(totales);
    // Sin total confiable (NULL o <= 0): el cupo que queda ES el total -> nada usado.
    const N = totalesNum > 0 ? Math.floor(totalesNum) : quedan;
    if (N <= 0) return { total: 0, usados: 0, agrupa: 1 };
    const agrupa = Math.max(1, Math.ceil(N / MAX_DISCOS));
    const acotadas = Math.min(N, quedan);
    const total = Math.ceil(N / agrupa);
    let presentes = Math.ceil(acotadas / agrupa);
    if (acotadas > 0 && presentes === 0) presentes = 1; // con restantes>0 nunca 0 presentes
    return { total, usados: Math.max(0, total - presentes), agrupa };
};

export const discosIlimitado = (asistidas) => {
    const n = Math.max(0, Math.floor(numero(asistidas)));
    let llenos = 0;
    if (n > 0) {
        const ciclo = n % CLASES_POR_BARRA_ILIMITADO;
        llenos = ciclo === 0 ? CLASES_POR_BARRA_ILIMITADO : ciclo;
    }
    return {
        total: CLASES_POR_BARRA_ILIMITADO,
        usados: CLASES_POR_BARRA_ILIMITADO - llenos,
        agrupa: 1,
    };
};

export const levantamientosCompletos = (asistidas) => {
    const n = Math.max(0, Math.floor(numero(asistidas)));
    return Math.floor(n / CLASES_POR_BARRA_ILIMITADO);
};

export const paraElProximo = (asistidas) => {
    const n = Math.max(0, Math.floor(numero(asistidas)));
    if (n > 0 && n % CLASES_POR_BARRA_ILIMITADO === 0) return 0;
    return CLASES_POR_BARRA_ILIMITADO - (n % CLASES_POR_BARRA_ILIMITADO);
};

// Discos de la barra con su orden de salida: de afuera hacia adentro, alternando lados y
// empezando por el DERECHO. La secuencia se arma SÓLO con los discos que existen: externo
// derecho, externo izquierdo, 2º derecho, 2º izquierdo... Si el total es impar, el externo
// derecho no existe y se omite (el primero en salir pasa a ser el externo izquierdo).
// `paso` es la posición (1-based) en esa secuencia y un disco está presente si `paso > usados`.
// Invariante: la cantidad de discos ausentes SIEMPRE es igual a `usados` (acotado a [0, total]).
export const discosBarra = (totalDiscos, usados = 0) => {
    const total = Math.max(0, Math.floor(numero(totalDiscos)));
    const fuera = Math.max(0, Math.min(total, Math.floor(numero(usados))));
    const porLado = Math.ceil(total / 2);
    const porDerecha = total - porLado; // floor(total/2): en total impar falta el externo derecho
    const discos = [];
    let paso = 0;
    for (let r = 0; r < porLado; r += 1) {
        const i = porLado - 1 - r; // r=0 es el más externo; i=0 es el más interno
        if (i < porDerecha) {
            paso += 1;
            discos.push({ lado: 'der', i, r, paso, presente: paso > fuera });
        }
        paso += 1;
        discos.push({ lado: 'izq', i, r, paso, presente: paso > fuera });
    }
    return discos;
};

export const debeMostrarRenovar = ({ ilimitado = false, clases = 0, dias = 0 } = {}) => {
    const disponibles = numero(clases);
    const restantesDias = numero(dias);
    return (!ilimitado && disponibles <= UMBRAL_CLASES_RENOVAR)
        || restantesDias <= UMBRAL_DIAS_RENOVAR;
};
