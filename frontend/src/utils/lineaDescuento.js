/**
 * lineaDescuento — reglas PURAS de formato del objeto de descuento de un plan/cobro.
 *
 * El backend manda en cada plan/cobro el MISMO objeto (`item.descuento`):
 *   { precio_lista_clp, descuento_clp, descuento_pct, cobrado_clp, origen, sin_cobro }
 * con `origen` = manual | cortesia | promo | porcentaje_vigente | ninguno.
 * Este modulo lo convierte en las lineas que se pintan (siempre iguales en
 * Resumen, Membresias, Beneficios, Detalle de pagos y la lista de suscripciones):
 *
 *   Lista $51.000
 *   Descuento -$11.000 (21,6 %)
 *   Cobrado $40.000
 *   Descuento manual
 *
 * Reglas (2026-12):
 *  - `sin_cobro = true` (plan SIN pago registrado): SOLO "Sin cobro registrado",
 *    sin montos inventados.
 *  - `descuento_clp = 0` (o `origen = 'ninguno'`): sin lineas de descuento,
 *    solo "Cobrado $X".
 *  - `origen = 'ninguno'` nunca muestra etiqueta de origen.
 *  - Tolera campos null/ausentes: sin nada que mostrar devuelve `mostrar: false`.
 *
 * Se prueba aislado en `scripts/test-linea-descuento.mjs` (sin React ni red).
 */
import { toChileFechaStr } from './fecha.js';

export const TEXTO_SIN_COBRO = 'Sin cobro registrado';

// Etiqueta visible de cada `origen` del descuento. `ninguno` no lleva etiqueta.
export const ORIGENES_DESCUENTO = {
    manual: 'Descuento manual',
    cortesia: 'Cortesía',
    promo: 'Promoción',
    porcentaje_vigente: 'Convenio',
};

const numero = (valor) => {
    if (valor === null || valor === undefined || valor === '' || typeof valor === 'boolean') {
        return null;
    }
    const n = Number(valor);
    return Number.isFinite(n) ? n : null;
};

/** Monto en pesos chilenos: 51000 -> "$51.000". Sin valor -> null. */
export function formatearClp(valor) {
    const n = numero(valor);
    if (n === null) return null;
    return `$${Math.round(n).toLocaleString('es-CL')}`;
}

/** Porcentaje con coma y UN decimal: 21.5686 -> "21,6 %". Sin valor -> null. */
export function formatearPorcentajeDescuento(pct) {
    const n = numero(pct);
    if (n === null) return null;
    return `${n.toFixed(1).replace('.', ',')} %`;
}

/**
 * Fecha de vigencia 'YYYY-MM-DD' -> '15/02/2027'. Un instante ISO completo se
 * lleva al DIA DE CHILE antes de formatear. Sin fecha valida -> "".
 */
export function formatearFechaVigencia(valor) {
    const texto = String(valor ?? '').trim();
    if (!texto) return '';
    let iso = null;
    if (/^\d{4}-\d{2}-\d{2}$/.test(texto)) iso = texto;
    else if (/^\d{4}-\d{2}-\d{2}T/.test(texto)) iso = toChileFechaStr(texto);
    if (!iso) return '';
    const [anio, mes, dia] = iso.split('-');
    return dia && mes && anio ? `${dia}/${mes}/${anio}` : '';
}

/** Etiqueta legible del origen del descuento; "" si es `ninguno` o desconocido. */
export function etiquetaOrigenDescuento(origen) {
    const clave = String(origen ?? '').trim().toLowerCase();
    return ORIGENES_DESCUENTO[clave] || '';
}

/**
 * Convierte el objeto uniforme del backend en las lineas a pintar.
 *
 * Devuelve:
 *   { mostrar, sinCobro, texto, lista, descuento, porcentaje, cobrado, origen,
 *     hayDescuento }
 * donde `lista`/`descuento`/`porcentaje`/`cobrado` ya vienen formateados (o null).
 */
export function vistaDescuento(descuento) {
    const vacio = {
        mostrar: false,
        sinCobro: false,
        texto: '',
        lista: null,
        descuento: null,
        porcentaje: null,
        cobrado: null,
        origen: null,
        hayDescuento: false,
    };
    if (!descuento || typeof descuento !== 'object') return vacio;

    if (descuento.sin_cobro === true) {
        return { ...vacio, mostrar: true, sinCobro: true, texto: TEXTO_SIN_COBRO };
    }

    const cobrado = formatearClp(descuento.cobrado_clp);
    const descuentoClp = numero(descuento.descuento_clp) || 0;
    const origenTexto = etiquetaOrigenDescuento(descuento.origen);
    const hayDescuento = descuentoClp > 0 && origenTexto !== '';

    // Sin descuento (0 o `ninguno`): solo "Cobrado $X", sin lineas ni etiqueta
    // de descuento.
    if (!hayDescuento) {
        return {
            ...vacio,
            mostrar: cobrado !== null,
            cobrado,
        };
    }

    return {
        mostrar: true,
        sinCobro: false,
        texto: '',
        lista: formatearClp(descuento.precio_lista_clp),
        descuento: `-${formatearClp(descuentoClp)}`,
        porcentaje: formatearPorcentajeDescuento(descuento.descuento_pct),
        cobrado,
        origen: origenTexto,
        hayDescuento: true,
    };
}

/**
 * Texto del convenio INFORMATIVO (no es un cobro: no lleva montos).
 *
 * Acepta las dos formas que manda el backend:
 *   * `GET /usuarios/{id}`: { descuento_convenio_vigente_pct, descuento_convenio_vigente_hasta }
 *   * historial (Resumen/Beneficios): { descuento_pct_mostrado, vigente_hasta }
 * y tambien la forma corta { pct, hasta }.
 *
 * Devuelve "" si no hay porcentaje vigente (no se pinta la linea).
 */
export function textoConvenioInformativo(convenio) {
    if (!convenio || typeof convenio !== 'object') return '';
    const pct = numero(convenio.pct)
        ?? numero(convenio.descuento_convenio_vigente_pct)
        ?? numero(convenio.descuento_pct_mostrado);
    if (pct === null) return '';
    const hasta = formatearFechaVigencia(
        convenio.hasta ?? convenio.descuento_convenio_vigente_hasta ?? convenio.vigente_hasta,
    );
    const redondeado = Math.round(pct);
    return hasta
        ? `Convenio vigente: ${redondeado} % hasta ${hasta}`
        : `Convenio vigente: ${redondeado} %`;
}
