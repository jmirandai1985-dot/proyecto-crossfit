/**
 * Dónde se ancla el panel de una tarjeta en el Dashboard de ESCRITORIO
 * (`TarjetaConPanel` en `pages/admin/Dashboard.jsx`).
 *
 * POR QUÉ EXISTE (bug del recuadro cortado): el panel mide hasta 44rem y antes se
 * anclaba con un `align` fijo (`right-0` / `left-0`). Un panel a la DERECHA de una
 * tarjeta de la PRIMERA columna crece hacia la izquierda: se mete debajo del menú
 * lateral y se sale del área de contenido ("Pagos diferidos por cobrar", que quedó
 * sola al inicio de la segunda fila de "Plata del mes"). La grilla cambia de
 * columnas en cada breakpoint, así que el lado no se puede escribir a mano: se MIDE
 * la tarjeta contra el área visible de contenido (`<main>` del Layout, que además
 * tiene `overflow-x-hidden` y recorta lo que se salga) y se corre el panel lo justo
 * para quedar adentro. La decisión vive acá, pura, para poder probarla sin navegador.
 */

/** Ancho máximo del panel: 44rem (el mismo tope del `w-[min(44rem,calc(100vw-2rem))]`). */
export const ANCHO_PANEL_MAX = 44 * 16;

/** Ancho mínimo utilizable: si el área de contenido es más angosta, se deja este piso. */
export const ANCHO_PANEL_MIN = 240;

/**
 * `{ left, width }` en px del panel, con `left` relativo al borde izquierdo de la
 * tarjeta (el panel va `absolute` dentro de un envoltorio `relative`).
 *
 *   · `caja`   -> `{ left, right }` de la tarjeta (`getBoundingClientRect()`).
 *   · `limite` -> `{ left, right }` del área visible de contenido (`<main>`).
 *   · `ancho`  -> ancho medido del panel (`offsetWidth`), o 0 si aún no se pudo medir.
 *   · `align`  -> lado PREFERIDO ('right' = pegado al borde derecho de la tarjeta).
 *
 * Nunca devuelve un panel fuera de `[limite.left, limite.right]`: primero intenta el
 * lado preferido y, si no cabe, lo corre lo mínimo (y lo angosta si hace falta).
 */
export function anclarPanel({ caja, limite, ancho, align = 'left' }) {
    const disponible = Math.max(0, limite.right - limite.left);
    const anchoMax = Math.max(ANCHO_PANEL_MIN, Math.min(ANCHO_PANEL_MAX, disponible));
    const medido = Number(ancho);
    const anchoFinal = Math.min(medido > 0 ? medido : anchoMax, anchoMax);
    // Lado preferido por la tarjeta… desplazado lo mínimo para quedar dentro.
    const preferida = align === 'right' ? caja.right - anchoFinal : caja.left;
    const izquierda = Math.min(
        Math.max(preferida, limite.left),
        Math.max(limite.left, limite.right - anchoFinal),
    );
    return {
        left: Math.round(izquierda - caja.left),
        width: Math.round(anchoFinal),
    };
}
