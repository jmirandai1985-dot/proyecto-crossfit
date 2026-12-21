/**
 * Textos y ejecución del botón "Generar segmentación ahora" de Fidelización.
 *
 * La llamada real se inyecta (`post`) para poder probar el flujo con mocks sin
 * tocar el endpoint. Los errores se traducen SIEMPRE a mensajes simples: nunca
 * se muestra el detalle crudo del servidor.
 */
export const TEXTO_SEGMENTACION_GENERADA = 'Segmentación generada.';

/**
 * Endpoint de admin que genera la segmentación con la sesión del administrador
 * (tenant del JWT). No es la ruta interna de los cron (`/reentrenar`), que
 * exige `X-N8N-API-Key` y no acepta sesión.
 */
export const URL_GENERAR_SEGMENTACION = '/api/v1/segmentacion/generar';

export const MENSAJE_SEGMENTACION_409 =
    'Aún no hay datos suficientes para segmentar. Se necesitan más alumnos con historial de asistencia.';
export const MENSAJE_SEGMENTACION_503 =
    'El servicio de segmentación no está disponible por ahora.';
export const MENSAJE_SEGMENTACION_GENERICO =
    'No se pudo generar la segmentación. Intenta de nuevo más tarde.';

/** Traduce un error del POST a un texto simple según su status HTTP. */
export const mensajeErrorSegmentacion = (error) => {
    const status = Number(error?.response?.status ?? error?.status);
    if (status === 409) return MENSAJE_SEGMENTACION_409;
    if (status === 503) return MENSAJE_SEGMENTACION_503;
    return MENSAJE_SEGMENTACION_GENERICO;
};

/**
 * Ejecuta la generación: `post` (llamada al endpoint) y, solo si sale bien,
 * `invalidar` (recarga la consulta de segmentación). Devuelve `{ ok, mensaje }`.
 */
export const ejecutarGenerarSegmentacion = async ({ post, invalidar }) => {
    try {
        await post();
    } catch (error) {
        return { ok: false, mensaje: mensajeErrorSegmentacion(error) };
    }
    try {
        await invalidar?.();
    } catch {
        // La segmentación ya se generó; un fallo al recargar no cambia el éxito.
    }
    return { ok: true, mensaje: TEXTO_SEGMENTACION_GENERADA };
};
