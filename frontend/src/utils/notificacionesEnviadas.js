/**
 * Reglas puras del visor de contenido de un correo enviado (/admin/notificaciones).
 *
 * Desde la migración 104 cada fila de `notificaciones_enviadas` guarda `asunto` y
 * `cuerpo_html`. Las filas anteriores quedaron en NULL: la ventana muestra
 * `MENSAJE_CONTENIDO_NO_DISPONIBLE` en vez de un correo vacío.
 *
 * Los correos con credenciales o tokens (contraseña provisional, reset, activación,
 * invitaciones con token) son "sensibles": el backend guarda solo el asunto y, como
 * defensa en profundidad, responde `motivo: 'sensible'` sin cuerpo. En ese caso la
 * ventana muestra el asunto + `MENSAJE_CONTENIDO_SENSIBLE`, distinto del aviso de
 * filas anteriores sin contenido.
 * Se validan sin navegador: `node scripts/test-notificaciones-contenido.mjs`.
 */
export const MENSAJE_CONTENIDO_NO_DISPONIBLE =
    'Contenido no disponible: este correo se envió antes de que el sistema guardara su contenido.';

export const MENSAJE_CONTENIDO_SENSIBLE =
    'Este correo contiene datos de acceso y no se guarda su contenido.';

/** ¿El backend marcó el correo como sensible (credenciales/token)? */
export const esContenidoSensible = (data) => Boolean(data && data.motivo === 'sensible');

/** ¿La respuesta de `/notificaciones-enviadas/{id}/contenido` trae cuerpo para mostrar? */
export const tieneContenidoNotificacion = (data) => Boolean(
    data
    && data.contenido_disponible
    && typeof data.cuerpo_html === 'string'
    && data.cuerpo_html.trim()
);

/** Rótulo del estado con el que quedó registrado el envío. */
export const etiquetaEstadoNotificacion = (estado) => {
    if (estado === 'enviado') return 'Enviado';
    if (estado === 'fallido') return 'Fallido';
    if (estado === 'simulado') return 'Simulado (modo prueba)';
    return estado || 'Sin estado';
};
