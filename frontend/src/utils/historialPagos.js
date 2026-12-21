/**
 * historialPagos — cómo se leen los datos del cobro en la tabla "Detalle de pagos" del
 * Historial del alumno (`components/historial/PanelHistorial.jsx`).
 *
 * POR QUÉ EXISTE: cuando el admin carga un plan CON COBRO desde la ficha, el backend guarda
 * la nota en `pagos.detalle_json->>'nota'` y el medio en `pagos.metodo_pago`, pero ninguna
 * pantalla los leía. El historial ahora los manda en la sección Pagos (`nota` y `medio_pago`
 * de cada membresía) SÓLO al staff: con `incluir_privado=False` (el propio alumno) esas
 * claves NO EXISTEN en el item, así que acá no hay nada que ocultar ni que decidir.
 *
 * La regla de presentación vive acá, pura, para probarla sin navegador en
 * `scripts/test-historial-alumno.mjs`.
 */

// Etiqueta legible de los medios de la carga manual (los tres valores que valida
// `backend/app/services/carga_con_cobro.py`). Cualquier otro valor (por ejemplo el medio
// de la pasarela, `visa`) se muestra tal cual.
export const MEDIOS_PAGO = {
    transferencia: 'Transferencia',
    efectivo: 'Efectivo',
    otro: 'Otro',
};

/**
 * Texto del medio de pago, o `null` si el item no trae `medio_pago` o viene vacío: en ese
 * caso la línea "Medio: ..." no se pinta.
 */
export const etiquetaMedioPago = (valor) => {
    if (typeof valor !== 'string') return null;
    const texto = valor.trim();
    if (!texto) return null;
    return MEDIOS_PAGO[texto.toLowerCase()] || texto;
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
