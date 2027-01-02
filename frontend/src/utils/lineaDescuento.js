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
 * Ademas arma la lista "Descuentos aplicados" de la ficha
 * (`filasDescuentosAplicados`): una fila por plan con descuento REAL (excluye
 * `origen = 'ninguno'` y `sin_cobro`), mas reciente primero y con la marca
 * Vigente / Vencido segun la fecha de vencimiento del plan (dia de Chile).
 *
 * Se prueba aislado en `scripts/test-linea-descuento.mjs` (sin React ni red).
 */
import { hoyChileStr, toChileFechaStr } from './fecha.js';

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

// ── "Descuentos aplicados" (pestaña Beneficios de la ficha) ───────────────────

const textoPlano = (valor) => (typeof valor === 'string' ? valor.trim() : '');

/** Día 'YYYY-MM-DD' en Chile de una fecha sola o de un instante ISO. "" si no hay. */
const diaChile = (valor) => {
    const texto = String(valor ?? '').trim();
    if (!texto) return '';
    // Una fecha SOLA ya es un día: convertirla como instante la correría un día
    // en Chile (00:00 UTC todavía es el día anterior).
    if (/^\d{4}-\d{2}-\d{2}$/.test(texto)) return texto;
    if (/^\d{4}-\d{2}-\d{2}T/.test(texto)) return toChileFechaStr(texto);
    return '';
};

/** Instante en ms para ordenar (0 si no hay fecha válida). */
const instante = (valor) => {
    if (!valor) return 0;
    const ms = Date.parse(String(valor));
    return Number.isFinite(ms) ? ms : 0;
};

/**
 * ¿El objeto de descuento de un plan es un descuento REAL que se aplicó?
 *
 * Sólo si trae descuento (`descuento_clp > 0`) o es una cortesía, y NUNCA con
 * `origen = 'ninguno'` ni `sin_cobro = true` (plan sin pago registrado).
 */
export function esDescuentoAplicado(descuento) {
    if (!descuento || typeof descuento !== 'object') return false;
    if (descuento.sin_cobro === true) return false;
    const origen = String(descuento.origen ?? '').trim().toLowerCase();
    if (!origen || origen === 'ninguno') return false;
    const descuentoClp = numero(descuento.descuento_clp) || 0;
    return descuentoClp > 0 || origen === 'cortesia';
}

/**
 * Filas de "Descuentos aplicados": una por plan con descuento real, de la más
 * reciente a la más antigua.
 *
 * `suscripciones` es la lista que ya carga la ficha (`GET /suscripciones`, o las
 * `suscripciones[]` del historial): cada fila trae `descuento` (objeto uniforme),
 * `plan_id`, `plan_nombre` y `fecha_expiracion`. `planes` (catálogo de la ficha)
 * es el respaldo del nombre si el payload no lo trae. `hoy` se inyecta (día de
 * Chile) para la marca Vigente / Vencido, igual que `vigente_el_dia`.
 *
 * El orden es por cuándo se cargó el plan (`cargado_en`, la fecha del cobro que
 * manda el staff) y, si no viene, por `fecha_inicio`. Devuelve
 * `[{ id, plan, descuento, vence, vigente }]`:
 *   - `vence`: 'DD/MM/AAAA' o '' si el plan no tiene fecha de vencimiento;
 *   - `vigente`: true/false por la fecha, o null si no hay fecha.
 */
export function filasDescuentosAplicados(suscripciones, { planes = [], hoy = hoyChileStr() } = {}) {
    const catalogo = Array.isArray(planes) ? planes : [];
    const porId = new Map(
        catalogo
            .filter((p) => p && p.id !== null && p.id !== undefined)
            .map((p) => [String(p.id), p]),
    );
    const filas = [];
    for (const s of (Array.isArray(suscripciones) ? suscripciones : [])) {
        if (!s || typeof s !== 'object' || !esDescuentoAplicado(s.descuento)) continue;
        const plan = porId.get(String(s.plan_id));
        const nombre = textoPlano(s.plan_nombre) || textoPlano(s.plan)
            || textoPlano(plan?.nombre)
            || (s.plan_id !== null && s.plan_id !== undefined ? `Plan ${s.plan_id}` : 'Plan');
        const dia = diaChile(s.fecha_expiracion);
        filas.push({
            id: s.id ?? null,
            plan: nombre,
            descuento: s.descuento,
            vence: formatearFechaVigencia(s.fecha_expiracion),
            vigente: dia ? dia >= hoy : null,
            orden: instante(s.cargado_en) || instante(s.fecha_inicio)
                || instante(s.fecha_expiracion) || instante(s.created_at),
        });
    }
    return filas
        .sort((a, b) => b.orden - a.orden)
        .map(({ orden: _orden, ...fila }) => fila);
}
