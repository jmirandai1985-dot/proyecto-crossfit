/**
 * Lógica PURA de la tarjeta "Tu ciclo de referidos" (Invita y gana).
 *
 * Regla vigente del invitador: UN premio por ciclo, evaluado al cerrar el ciclo
 * y aplicado AUTOMÁTICAMENTE (sin confirmación del box) en el siguiente:
 *   - si alcanza algún tramo, gana el premio del escalón más alto alcanzado;
 *   - si trae 1 o más referidos y no alcanza ningún tramo, gana el % de
 *     descuento configurado para quien invita (consuelo);
 *   - con 0 referidos, nada.
 *
 * Acá sólo se decide qué mostrar: la meta (`M`) del contador, cuánto falta,
 * cuántos segmentos van llenos y qué estado tiene el recuadro de lo asegurado.
 * Los porcentajes y los tramos vienen SIEMPRE de la API: no se escriben fijos.
 * Se prueba aislada en `scripts/test-ciclo-referidos.mjs`.
 */

/** Tope de segmentos de la barra: sobre esto se dibuja una barra continua. */
export const MAX_SEGMENTOS = 6;

const enteroNoNegativo = (valor) => {
    const numero = Number(valor);
    return Number.isFinite(numero) && numero > 0 ? Math.floor(numero) : 0;
};

/** Escalera normalizada: sólo tramos con umbral > 0, ordenados de menor a mayor. */
export function tramosDeEscalera(escalera) {
    return (Array.isArray(escalera) ? escalera : [])
        .filter((tramo) => tramo && enteroNoNegativo(tramo.umbral_referidos) > 0)
        .map((tramo) => ({
            ...tramo,
            umbral_referidos: enteroNoNegativo(tramo.umbral_referidos),
        }))
        .sort((a, b) => a.umbral_referidos - b.umbral_referidos);
}

/** El escalón MÁS ALTO alcanzado con `referidos`, o `null` si no llegó a ninguno. */
export function escalonAlcanzado(referidos, escalera) {
    const alcanzados = tramosDeEscalera(escalera)
        .filter((tramo) => tramo.umbral_referidos <= enteroNoNegativo(referidos));
    return alcanzados.length ? alcanzados[alcanzados.length - 1] : null;
}

/**
 * `M` del contador: umbral del SÍGUENTE escalón por alcanzar (el más bajo que el
 * alumno todavía no alcanzó). Si ya alcanzó todos, el más alto de la escalera.
 * Sin escalera configurada devuelve 0 (la tarjeta muestra un aviso).
 */
export function metaDelCiclo(referidos, escalera) {
    const tramos = tramosDeEscalera(escalera);
    if (tramos.length === 0) return 0;
    const siguiente = tramos.find(
        (tramo) => tramo.umbral_referidos > enteroNoNegativo(referidos));
    return (siguiente || tramos[tramos.length - 1]).umbral_referidos;
}

/** Verbo y sustantivo de "Te falta 1 referido" / "Te faltan 2 referidos". */
export function partesFaltan(faltan) {
    const cantidad = enteroNoNegativo(faltan);
    return {
        cantidad,
        verbo: cantidad === 1 ? 'falta' : 'faltan',
        sustantivo: cantidad === 1 ? 'referido' : 'referidos',
    };
}

/** "de 1 referido" / "de 3 referidos" (denominador del contador). */
export function textoMeta(meta) {
    const cantidad = enteroNoNegativo(meta);
    return `de ${cantidad} ${cantidad === 1 ? 'referido' : 'referidos'}`;
}

/** La línea completa, en texto plano (la pantalla la pinta con el número en negrita). */
export function textoFaltan(faltan, premioTexto = '') {
    const { cantidad, verbo, sustantivo } = partesFaltan(faltan);
    if (cantidad <= 0) return '';
    const premio = String(premioTexto || '').trim();
    const base = `Te ${verbo} ${cantidad} ${sustantivo} para ganar`;
    return premio ? `${base}: ${premio}.` : `${base}.`;
}

/**
 * Paso 4 de "Cómo funciona": la meta y el premio salen SIEMPRE de la API
 * (`resumen.meta` y el `premio_texto` de la escalera). Sin escalera (meta 0)
 * devuelve una versión genérica, sin números.
 */
export function textoPaso4(resumen) {
    const meta = enteroNoNegativo(resumen?.meta);
    const premio = String(
        resumen?.siguiente?.premio_texto || resumen?.premio?.premio_texto || '',
    ).trim();
    const cierre = 'Con al menos 1 referido, recibes igual un descuento en tu siguiente ciclo.';
    if (meta > 0 && premio) {
        return `Al cerrar tu ciclo, si llegaste a ${meta} referidos convertidos, ganas ${premio}. ${cierre}`;
    }
    return `Al cerrar tu ciclo recibes automáticamente un solo premio, según los referidos que sumes. ${cierre}`;
}

/**
 * Todo lo que la tarjeta necesita, calculado en un solo lugar.
 *
 * `estado` del recuadro de lo asegurado:
 *   - `oculto`    : programa apagado o % del invitador en 0 (no hay consuelo);
 *   - `neutro`    : 0 referidos (invita a traer el primero);
 *   - `asegurado` : 1+ referidos sin alcanzar ningún tramo (ya asegura el %);
 *   - `premio`    : alcanzó al menos un tramo (se aplica solo al cerrar el ciclo).
 */
export function resumenCicloReferidos({ referidos, escalera,
    porcentajeInvitador, programaActivo }) {
    const n = enteroNoNegativo(referidos);
    const tramos = tramosDeEscalera(escalera);
    const meta = metaDelCiclo(n, tramos);
    const premio = escalonAlcanzado(n, tramos);
    const premioAlcanzado = Boolean(premio);
    const siguiente = tramos.find((tramo) => tramo.umbral_referidos > n) || null;
    const faltan = premioAlcanzado || meta === 0 ? 0 : Math.max(meta - n, 0);
    const llenos = meta > 0 ? Math.min(n, meta) : 0;
    // Contador VISIBLE: nunca supera la meta (5 referidos con meta 3 se ven
    // "3 de 3"). El valor real `referidos` se conserva para los cálculos.
    const referidosMostrados = meta > 0 ? Math.min(n, meta) : n;
    const porcentaje = Number(porcentajeInvitador) > 0
        ? Number(porcentajeInvitador) : 0;

    let estado = 'oculto';
    if (meta > 0 && programaActivo && porcentaje > 0) {
        if (premioAlcanzado) estado = 'premio';
        else estado = n === 0 ? 'neutro' : 'asegurado';
    }

    return {
        referidos: n,
        referidosMostrados,
        meta,
        llenos,
        premio,
        premioAlcanzado,
        siguiente,
        faltan,
        porcentaje,
        estado,
        segmentos: meta > 0 ? Math.min(meta, MAX_SEGMENTOS) : 0,
        segmentada: meta > 0 && meta <= MAX_SEGMENTOS,
    };
}
