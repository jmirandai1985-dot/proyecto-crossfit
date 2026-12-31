/**
 * Helpers PUROS del aviso de la mensualidad del sistema (banner del admin del box).
 *
 * La respuesta del backend (`GET /api/v1/cobro-sistema/estado`) es:
 *   { mostrar: true, estado: 'vence_hoy' | 'vencida', periodo, vence_el,
 *     dias_atraso, monto_clp: number | null,
 *     datos_pago: { banco, tipo_cuenta, numero_cuenta, titular, rut, correo } }
 * o `{ mostrar: false }` (sin aviso). Acá vive TODO lo que decide texto, color
 * y filas del modal, para poder probarlo sin navegador
 * (`scripts/test-banner-mensualidad.mjs`). El aviso es SÓLO informativo: no
 * procesa pagos ni cambia nada.
 */
import { formatCLP } from './formato.js';

// Colores del banner: naranja cuando vence HOY y rojo cuando ya está vencida.
export const COLOR_VENCE_HOY = '#f97316';
export const COLOR_VENCIDA = '#dc2626';

export const TEXTO_VENCE_HOY = 'Hoy vence la mensualidad del sistema';

export const MENSAJE_SIN_DATOS_PAGO =
    'Aún no hay datos de pago cargados. Contacta a tu proveedor del sistema.';

// Campos de `datos_pago` que se muestran en el modal, en este orden.
const CAMPOS_DATOS_PAGO = [
    ['banco', 'Banco'],
    ['tipo_cuenta', 'Tipo de cuenta'],
    ['numero_cuenta', 'Número de cuenta'],
    ['titular', 'Titular'],
    ['rut', 'RUT'],
    ['correo', 'Correo'],
];

/**
 * ¿La respuesta trae un aviso que mostrar? `mostrar: false`, sin datos, con
 * error o con un estado desconocido -> False (el banner no se dibuja).
 */
export function hayAviso(estado) {
    if (!estado || estado.mostrar !== true) return false;
    return estado.estado === 'vence_hoy' || estado.estado === 'vencida';
}

/**
 * Días de atraso de un aviso vencido: entero >= 1. Cualquier otro caso (no
 * vencida, sin aviso, dato inválido) -> 0 (y en `vencida` un dato faltante se
 * lee como 1 día: nunca se muestra "hace 0 días").
 */
export function diasDeAtraso(estado) {
    if (!hayAviso(estado) || estado.estado !== 'vencida') return 0;
    const dias = Number(estado.dias_atraso);
    if (!Number.isFinite(dias)) return 1;
    return Math.max(1, Math.trunc(dias));
}

/**
 * Titular del banner:
 *   · vence_hoy -> "Hoy vence la mensualidad del sistema"
 *   · vencida   -> "Mensualidad vencida hace N días" ("... 1 día" en singular)
 *   · sin aviso -> "" (el banner no se dibuja)
 */
export function textoAviso(estado) {
    if (!hayAviso(estado)) return '';
    if (estado.estado === 'vence_hoy') return TEXTO_VENCE_HOY;
    const dias = diasDeAtraso(estado);
    return dias === 1
        ? 'Mensualidad vencida hace 1 día'
        : `Mensualidad vencida hace ${dias} días`;
}

/** Color de fondo del banner ('#f97316' naranja / '#dc2626' rojo). '' si no hay aviso. */
export function colorAviso(estado) {
    if (!hayAviso(estado)) return '';
    return estado.estado === 'vence_hoy' ? COLOR_VENCE_HOY : COLOR_VENCIDA;
}

/** Monto en CLP listo para mostrar ('$45.000'), o '' si el monto es null/vacío. */
export function textoMonto(monto) {
    if (monto === null || monto === undefined || monto === '') return '';
    const numero = Number(monto);
    if (!Number.isFinite(numero)) return '';
    return formatCLP(numero);
}

/**
 * Filas del modal "Ver datos de pago": cada campo de `datos_pago` que tenga
 * dato (los vacíos no se muestran) y, si hay, el monto al final. Cada fila es
 * `{ clave, etiqueta, valor }`; sin ningún dato, lista vacía.
 */
export function filasDatosPago(estado) {
    if (!estado) return [];
    const datos = estado.datos_pago || {};
    const filas = [];
    for (const [clave, etiqueta] of CAMPOS_DATOS_PAGO) {
        const valor = datos[clave];
        const texto = valor === null || valor === undefined ? '' : String(valor).trim();
        if (texto) filas.push({ clave, etiqueta, valor: texto });
    }
    const monto = textoMonto(estado.monto_clp);
    if (monto) filas.push({ clave: 'monto', etiqueta: 'Monto', valor: monto });
    return filas;
}
