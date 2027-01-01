/**
 * Reglas PURAS de la carga "Con cobro" (previsualizacion del valor a cobrar).
 *
 * 2026-12: el descuento de un cobro manual vale SOLO para ese cobro y queda en
 * el `Pago` (el backend ya NO lo guarda en la ficha del alumno y el porcentaje
 * de la ficha es solo informativo, sin efecto en los precios). Este modulo se
 * mantiene para previsualizar el descuento/valor a cobrar en el formulario de
 * la ficha; NO persiste nada. La aritmetica espeja
 * `backend/app/services/descuento_convenio.py` (`porcentaje_desde_precios`) para
 * que el formulario muestre el mismo numero que registra el backend.
 * Se prueba sin navegador en `scripts/test-carga-con-cobro.mjs`.
 *
 * * El porcentaje exacto lleva 4 decimales (60.000 -> 50.000 = 16,6667 %).
 * * En pantalla se redondea al entero (17 %).
 * * El precio final se redondea a peso entero con HALF_UP.
 */
import { hoyChileStr, toChileFechaStr } from './fecha.js';

// Espejo de `shared/estados.ESTADOS_SUSCRIPCION_NUNCA_VIGENTES`: la 110 sumó
// `anulada` (una anulación es definitiva y nunca cuenta como plan real/futuro).
export const ESTADOS_SUSCRIPCION_NUNCA_VIGENTES = ['pendiente', 'rechazado', 'anulada'];
export const ESTADOS_SUSCRIPCION_SIN_ACCESO = ['inactiva'];

const numero = (valor) => {
    if (valor === null || valor === undefined || valor === '') return null;
    const n = Number(valor);
    return Number.isFinite(n) ? n : null;
};

/** Porcentaje redondeado al entero para mostrar (16,6667 -> 17). */
export const porcentajeMostrado = (pct) => {
    const n = numero(pct);
    return n === null ? 0 : Math.round(n);
};

/** Porcentaje con 4 decimales (mismo NUMERIC(7,4) del backend). */
export const porcentajeExacto = (pct) => {
    const n = numero(pct);
    if (n === null) return null;
    return Math.round(n * 10000) / 10000;
};

/** `ROUND(precioLista * (100 - pct) / 100)` a peso entero (HALF_UP). */
export const precioConDescuento = (precioLista, pct) => {
    const lista = numero(precioLista);
    const p = numero(pct);
    if (lista === null || lista < 0) return null;
    if (p === null || p <= 0) return Math.round(lista);
    if (p > 100) return 0;
    const valor = (lista * (100 - p)) / 100;
    return Math.max(0, Math.floor(valor + 0.5));
};

/**
 * Desglose en vivo del formulario "Carga con cobro".
 * Devuelve `{ok, error, descuentoClp, porcentajeExacto, porcentajeMostrado,
 * precioFinalClp}` o `{ok:false, error}` si el cobrado supera la lista.
 */
export const calcularDescuento = ({ precioLista, valorCobrado } = {}) => {
    const lista = numero(precioLista);
    const cobrado = numero(valorCobrado);
    if (lista === null || lista <= 0) {
        return { ok: false, error: 'plan_sin_precio' };
    }
    if (cobrado === null || cobrado < 0 || !Number.isInteger(cobrado)) {
        return { ok: false, error: 'valor_invalido' };
    }
    if (cobrado > lista) {
        return { ok: false, error: 'cobrado_mayor_que_lista' };
    }
    const pct = porcentajeExacto(((lista - cobrado) / lista) * 100);
    return {
        ok: true,
        error: null,
        precioListaClp: lista,
        valorCobradoClp: cobrado,
        descuentoClp: lista - cobrado,
        porcentajeExacto: pct,
        porcentajeMostrado: porcentajeMostrado(pct),
        precioFinalClp: cobrado,
    };
};

export const esPlanDePrueba = (nombre) => {
    const texto = String(nombre || '').toLowerCase();
    return ['prueba', 'test', 'trial'].some((f) => texto.includes(f));
};

/** Plan comercial con precio que se puede cobrar (incluye ocultos comerciales). */
export const esPlanParaCargaConCobro = (plan) => {
    if (!plan || plan.es_comercial === false) return false;
    const precio = plan.precio_clp;
    if (typeof precio !== 'number' || !Number.isInteger(precio) || precio <= 0) return false;
    return !esPlanDePrueba(plan.nombre);
};

export const planesParaCargaConCobro = (planes = []) =>
    (planes || []).filter(esPlanParaCargaConCobro);

const estadoTexto = (s) => String(s?.estado ?? '').toLowerCase();

/** ¿El alumno ya tuvo alguna vez una suscripcion real? (misma regla que "Vencidos") */
export const tuvoSuscripcionReal = (suscripciones = []) =>
    (suscripciones || []).some((s) => !ESTADOS_SUSCRIPCION_NUNCA_VIGENTES.includes(estadoTexto(s)));

const fechaISOChile = (valor) => {
    if (!valor) return null;
    const texto = String(valor);
    if (/^\d{4}-\d{2}-\d{2}$/.test(texto)) return texto;
    return toChileFechaStr(valor) || null;
};

const parseISO = (iso) => {
    if (!/^\d{4}-\d{2}-\d{2}$/.test(String(iso || ''))) return null;
    const [y, m, d] = iso.split('-').map(Number);
    const fecha = new Date(Date.UTC(y, m - 1, d));
    if (fecha.getUTCFullYear() !== y || fecha.getUTCMonth() !== m - 1
        || fecha.getUTCDate() !== d) return null;
    return fecha;
};

const sumarDiasISO = (iso, dias) => {
    const fecha = parseISO(iso);
    if (!fecha) return null;
    fecha.setUTCDate(fecha.getUTCDate() + dias);
    return fecha.toISOString().slice(0, 10);
};

/** Suscripciones reales futuras (inicio > hoy y aun no vencidas). */
export const suscripcionesFuturas = (suscripciones = [], hoy = hoyChileStr()) => {
    const lista = [];
    for (const s of (suscripciones || [])) {
        if (ESTADOS_SUSCRIPCION_NUNCA_VIGENTES.includes(estadoTexto(s))) continue;
        const inicio = fechaISOChile(s?.fecha_inicio);
        const expiracion = fechaISOChile(s?.fecha_expiracion);
        if (inicio && expiracion && inicio > hoy && expiracion >= hoy) {
            lista.push(s);
        }
    }
    return lista;
};

/** Suscripciones con acceso hoy (misma regla `da_acceso_hoy`). */
export const suscripcionesVigentes = (suscripciones = [], hoy = hoyChileStr()) => {
    const vigentes = [];
    for (const s of (suscripciones || [])) {
        const estado = estadoTexto(s);
        if (ESTADOS_SUSCRIPCION_NUNCA_VIGENTES.includes(estado)
            || ESTADOS_SUSCRIPCION_SIN_ACCESO.includes(estado)) continue;
        const inicio = fechaISOChile(s?.fecha_inicio);
        const expiracion = fechaISOChile(s?.fecha_expiracion);
        if (inicio && expiracion && inicio <= hoy && hoy <= expiracion) {
            vigentes.push({ suscripcion: s, inicio, expiracion });
        }
    }
    return vigentes;
};

/**
 * Inicio del nuevo plan: si hay plan vigente, el dia siguiente a su
 * vencimiento; si no, hoy. Devuelve tambien cualquier futura existente para
 * avisar/bloquear en el formulario.
 *
 * Con disciplina (`plan.disciplina_id` o `disciplinaPlan`): solo encola detras
 * de los planes vigentes de ESA MISMA disciplina. Si el alumno solo tiene un
 * plan de otra disciplina (p. ej. CrossFit) y se carga Musculacion, empieza hoy;
 * si ya tiene una de la misma disciplina, empieza al dia siguiente de su
 * vencimiento. `planes` (o `disciplinaPorPlan`) permite resolver la disciplina
 * de cada suscripcion por su `plan_id`.
 */
export const calcularInicioPlan = ({
    suscripciones = [],
    hoy = hoyChileStr(),
    plan = null,
    planes = [],
    disciplinaPlan = undefined,
    disciplinaPorPlan = undefined,
} = {}) => {
    const futuras = suscripcionesFuturas(suscripciones, hoy);
    if (futuras.length > 0) {
        return {
            futura: true,
            fechaFutura: fechaISOChile(futuras[0]?.fecha_inicio),
            vigenteHasta: null,
            fechaInicio: null,
        };
    }
    const discPlan = disciplinaPlan !== undefined
        ? disciplinaPlan
        : (plan?.disciplina_id ?? null);
    let vigentes = suscripcionesVigentes(suscripciones, hoy);
    if (discPlan !== null && discPlan !== undefined) {
        const mapa = disciplinaPorPlan || Object.fromEntries(
            (planes || []).map((p) => [p.id, p.disciplina_id ?? null]),
        );
        vigentes = vigentes.filter((v) => {
            const planId = v.suscripcion?.plan_id;
            return mapa[planId] != null && Number(mapa[planId]) === Number(discPlan);
        });
    }
    if (vigentes.length === 0) {
        return { futura: false, fechaFutura: null, vigenteHasta: null, fechaInicio: hoy };
    }
    const hasta = vigentes.map((v) => v.expiracion).sort().at(-1);
    return {
        futura: false,
        fechaFutura: null,
        vigenteHasta: hasta,
        fechaInicio: sumarDiasISO(hasta, 1),
    };
};

/** Fecha 'YYYY-MM-DD' -> 'DD-MM-YYYY' para mostrar. */
export const fechaCortaISO = (iso) => {
    if (!iso) return '';
    const [y, m, d] = String(iso).split('-');
    return y && m && d ? `${d}-${m}-${y}` : String(iso);
};
