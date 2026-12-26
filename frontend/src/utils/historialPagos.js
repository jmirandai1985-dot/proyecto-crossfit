/**
 * historialPagos — cómo se leen los datos del cobro en el Historial del alumno
 * (`components/historial/PanelHistorial.jsx`, pestañas Pagos y Membresías).
 *
 * POR QUÉ EXISTE: la ficha tiene que decir con qué se pagó y quién cargó el cobro. El
 * backend manda `medio_pago_etiqueta` y `cargado_por` SÓLO al staff (`incluir_privado`):
 * con `incluir_privado=False` (el propio alumno) esas claves NO EXISTEN en el item, así que
 * acá no hay nada que ocultar ni que decidir.
 *
 * La FUENTE del medio de pago es la etiqueta del backend, que sale del ÚNICO resolvedor del
 * sistema (`pagos_del_dia.medio_y_cargado_por`): "Tarjeta de crédito", "Transferencia",
 * "Efectivo"… `MEDIOS_PAGO` queda SÓLO como respaldo para un payload viejo, y aun así nunca
 * se muestra un valor crudo como "visa" o "bank_transfer".
 *
 * La regla de presentación vive acá, pura, para probarla sin navegador en
 * `scripts/test-historial-alumno.mjs`.
 */

// Lo que se pinta cuando el dato no existe (nunca un texto inventado).
export const SIN_DATO = '—';

// Etiqueta legible de los medios de la carga manual (los tres valores que valida
// `backend/app/services/carga_con_cobro.py`).
export const MEDIOS_PAGO = {
    transferencia: 'Transferencia',
    efectivo: 'Efectivo',
    otro: 'Otro',
};

/**
 * Texto del medio de pago, o `null` si el item no trae `medio_pago` o viene vacío.
 *
 * Respaldo histórico: la pantalla ya NO usa esta función para pintar el campo "Medio de
 * pago" (ver `medioPagoHistorial`), porque devuelve el valor crudo cuando no lo conoce
 * (`etiquetaMedioPago('visa') === 'visa'`) y ese valor no se muestra nunca al admin.
 */
export const etiquetaMedioPago = (valor) => {
    if (typeof valor !== 'string') return null;
    const texto = valor.trim();
    if (!texto) return null;
    return MEDIOS_PAGO[texto.toLowerCase()] || texto;
};

/**
 * Texto del campo "Medio de pago": la etiqueta que manda el backend
 * (`medio_pago_etiqueta`). Sin etiqueta se cae al respaldo `MEDIOS_PAGO` —sólo los tres
 * medios conocidos— y, si tampoco, a "—": un valor crudo ("visa", "credit_card") no se
 * pinta jamás.
 */
export const medioPagoHistorial = (item) => {
    const etiqueta = item?.medio_pago_etiqueta;
    if (typeof etiqueta === 'string' && etiqueta.trim()) return etiqueta.trim();
    const crudo = typeof item?.medio_pago === 'string' ? item.medio_pago.trim().toLowerCase() : '';
    return MEDIOS_PAGO[crudo] || SIN_DATO;
};

/**
 * Texto del campo "Cargado por": el nombre del administrador en los cobros manuales o
 * "Pagó el alumno" en los de Mercado Pago (lo decide el backend). Sin dato, "—".
 */
export const cargadoPorHistorial = (item) => {
    const valor = item?.cargado_por;
    if (typeof valor !== 'string') return SIN_DATO;
    return valor.trim() || SIN_DATO;
};

/**
 * La nota del cobro como TEXTO PLANO, o `''` si no viene (la línea no se pinta). Se recorta
 * el espacio sobrante; se renderiza como texto de React, nunca como HTML.
 */
export const notaPago = (item) => {
    const valor = item?.nota;
    if (typeof valor !== 'string') return '';
    return valor.trim();
};
