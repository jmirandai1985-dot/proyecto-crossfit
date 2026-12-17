// Reglas puras de los planes EXTENDIDOS (panel de Planes + Solicitar plan).
//
// Un plan extendido (trimestral 3m / semestral 6m / anual 12m) se crea desde un
// plan base de la grilla: `periodo_meses` en {3,6,12}, `duracion_dias` = meses*30,
// `creditos` = clases POR CICLO (las clases/mes del plan base), `precio_clp` =
// precio TOTAL del periodo y `plan_referencia_id` = plan base.
//
// El ahorro NO se guarda: se recalcula con los precios VIGENTES del plan
// extendido y de su plan base. Viven acá (y no dentro del JSX) para poder
// probarlas sin navegador: `scripts/test-planes-extendidos.mjs` y
// `scripts/test-planes-larga-duracion.mjs`.

export const DIAS_CICLO = 30;

export const PERIODOS_EXTENDIDOS = [
    { meses: 3, nombre: 'Trimestral', etiqueta: 'Trimestral (3 meses)' },
    { meses: 6, nombre: 'Semestral', etiqueta: 'Semestral (6 meses)' },
    { meses: 12, nombre: 'Anual', etiqueta: 'Anual (12 meses)' },
];

// Planes ESPECIALES de migración (sin precio, ocultos): 1..30 clases por ciclo
// o Full ilimitado. Se eligen dentro del selector "Plan base" como grupo aparte.
export const CLASES_ESPECIAL_MIN = 1;
export const CLASES_ESPECIAL_MAX = 30;
export const OPCIONES_ESPECIALES_MIGRACION = [
    { valor: 'especial:3', etiqueta: '3 clases por ciclo', clases: 3 },
    { valor: 'especial:4', etiqueta: '4 clases por ciclo', clases: 4 },
    { valor: 'especial:5', etiqueta: '5 clases por ciclo', clases: 5 },
    { valor: 'especial:otro', etiqueta: 'Otro número de clases...', clases: null },
    { valor: 'especial:full', etiqueta: 'Full (ilimitado)', clases: null, ilimitado: true },
];

export const esSeleccionEspecial = (valor) => String(valor || '').startsWith('especial:');
export const seleccionEspecialFull = (valor) => String(valor || '') === 'especial:full';
export const seleccionEspecialOtro = (valor) => String(valor || '') === 'especial:otro';

/** Entero 1..30 o `null` si el valor no sirve (vacío, fracción, fuera de rango). */
export const normalizarClasesEspeciales = (valor) => {
    if (valor === '' || valor === null || valor === undefined) return null;
    const n = Number(valor);
    return Number.isInteger(n) && n >= CLASES_ESPECIAL_MIN && n <= CLASES_ESPECIAL_MAX
        ? n : null;
};

/** Clases por ciclo de una selección especial; `null` en Full o si es inválida. */
export const clasesEspecialesDeSeleccion = (valor, otro = '') => {
    const sel = String(valor || '');
    if (!esSeleccionEspecial(sel) || seleccionEspecialFull(sel)) return null;
    if (seleccionEspecialOtro(sel)) return normalizarClasesEspeciales(otro);
    const opcion = OPCIONES_ESPECIALES_MIGRACION.find((o) => o.valor === sel);
    if (opcion && Number.isInteger(opcion.clases)) return opcion.clases;
    return normalizarClasesEspeciales(sel.split(':')[1]);
};

/** Nombre determinista del plan especial (mismo que el backend). */
export const nombrePlanEspecialMigracion = ({
    clasesPorCiclo, periodoMeses, esIlimitado = false,
} = {}) => {
    const periodo = PERIODOS_EXTENDIDOS.find((p) => p.meses === Number(periodoMeses));
    const sufijo = (periodo?.nombre || '').toLowerCase();
    if (!sufijo) return '';
    return esIlimitado
        ? `Especial full ${sufijo}`
        : `Especial ${Number(clasesPorCiclo)} clases ${sufijo}`;
};

/** Plan especial de migración: extendido, SIN precio, no comercial, sin base (oculto). */
export const esPlanEspecialMigracion = (plan) => Boolean(plan)
    && Boolean(periodoMesesDelPlan(plan))
    && (plan.plan_referencia_id === null || plan.plan_referencia_id === undefined)
    && plan.es_comercial === false
    && (Number(plan.precio_clp) || 0) === 0
    && !plan.genero;

/** Cuántos meses de 30 días representa la duración del plan (mínimo 1). */
export const mesesDelPlan = (duracionDias) =>
    Math.max(1, Math.round((Number(duracionDias) || 30) / 30));

/** Tamaño del periodo (3, 6 o 12) o `null` si no es un periodo válido. */
export const periodoMesesDelPlan = (plan) => {
    const meses = Number(plan?.periodo_meses);
    return Number.isInteger(meses) && meses > 0 ? meses : null;
};

/** Clases por mes (por ciclo) de un plan: en un extendido `creditos` ya es por ciclo. */
export const clasesPorMesDelPlan = (plan) => {
    if (!plan || plan.es_ilimitado) return 0;
    const creditos = Number(plan.creditos) || 0;
    if (creditos <= 0) return 0;
    if (periodoMesesDelPlan(plan)) return Math.round(creditos);
    return Math.round(creditos / mesesDelPlan(plan.duracion_dias));
};

/**
 * Plan extendido (sin mirar `activo`): `periodo_meses` informado, unisex
 * (`genero = NULL`), comercial y con precio total. Lo usan el panel del admin
 * (para listar también los desactivados) y la regla de visibilidad del alumno.
 */
export const esPlanExtendidoBase = (plan) => Boolean(plan)
    && Boolean(periodoMesesDelPlan(plan))
    && !plan.genero
    && plan.es_comercial !== false
    && (Number(plan.precio_clp) || 0) > 0;

/** Plan extendido VISIBLE para el alumno (activo). Si el admin lo desactiva, desaparece. */
export const esPlanExtendido = (plan) => esPlanExtendidoBase(plan)
    && plan.activo !== false;

// Alias histórico: la sección "Planes extendidos" del alumno usa la misma regla.
export const esPlanLargo = esPlanExtendido;

/** Planes que pueden ser plan base de un extendido: activos, con clases y precio. */
export const planesBaseParaExtendidos = (planes) => (planes || []).filter((plan) => Boolean(plan)
    && plan.activo !== false
    && plan.es_comercial !== false
    && !plan.es_ilimitado
    && plan.creditos !== null && plan.creditos !== undefined
    && Number(plan.creditos) > 0
    && (Number(plan.precio_clp) || 0) > 0
    && !periodoMesesDelPlan(plan));

/** Planes mensuales de referencia (se mantiene para compatibilidad de tests). */
export const planesComparables = (planes) => (planes || []).filter((plan) => Boolean(plan)
    && Boolean(plan.genero)
    && plan.activo !== false
    && plan.es_comercial !== false
    && (Number(plan.precio_clp) || 0) > 0
    && Math.abs((Number(plan.duracion_dias) || 30) - 30) <= 3);

/** Duración total del plan extendido en días (periodo * 30). */
export const duracionExtendidaDias = (periodoMeses) => {
    const meses = Number(periodoMeses);
    return Number.isFinite(meses) && meses > 0 ? Math.round(meses) * DIAS_CICLO : 0;
};

/** Cantidad de recargas que tendrá el periodo (meses - 1). */
export const recargasDelPeriodo = (periodoMeses) => {
    const meses = Number(periodoMeses);
    return Number.isFinite(meses) && meses > 1 ? Math.round(meses) - 1 : 0;
};

/** Equivalente mensual del precio total (entero CLP) o `null`. */
export const equivalentePorMes = (precioTotal, periodoMeses) => {
    const precio = Number(precioTotal) || 0;
    const meses = Number(periodoMeses) || 0;
    if (precio <= 0 || meses <= 0) return null;
    return Math.round(precio / meses);
};

/** `<Nombre base> trimestral|semestral|anual` (lo mismo que genera el backend). */
export const nombrePlanExtendido = (nombreBase, periodoMeses) => {
    const periodo = PERIODOS_EXTENDIDOS.find((p) => p.meses === Number(periodoMeses));
    if (!periodo) return String(nombreBase || '').trim();
    return `${String(nombreBase || '').trim()} ${periodo.nombre.toLowerCase()}`;
};

/**
 * Ahorro del plan largo/extendido contra N meses del plan de referencia.
 *
 * `null` = no mostrar nada: sin referencia, sin precios, o **ahorro negativo**
 * (no se anuncia un "ahorro" que en realidad es un sobreprecio).
 */
export const ahorroDelPlan = (plan, referencia) => {
    if (!plan || !referencia) return null;
    const meses = mesesDelPlan(plan.duracion_dias);
    const contra = (Number(referencia.precio_clp) || 0) * meses;
    const precio = Number(plan.precio_clp) || 0;
    if (contra <= 0 || precio <= 0) return null;
    const ahorro = contra - precio;
    if (ahorro <= 0) return null;
    return { meses, contra, ahorro, pct: Math.round((ahorro / contra) * 100) };
};

/**
 * Resumen en vivo del formulario "Crear planes extendidos" (y de la tarjeta del
 * alumno): clases por ciclo, recargas, duración, equivalente mensual y ahorro vs
 * pagar los meses sueltos. NO autocompleta el precio: `precioTotal` es el que
 * escribe el admin. Sin base o sin periodo devuelve ceros/nullables seguros.
 */
export const resumenPlanExtendido = ({ base, periodoMeses, precioTotal } = {}) => {
    const meses = Number(periodoMeses) || 0;
    const clasesPorCiclo = clasesPorMesDelPlan(base);
    const precio = Number(precioTotal) || 0;
    const precioBase = Number(base?.precio_clp) || 0;
    const duracionDias = duracionExtendidaDias(meses);
    const recargas = recargasDelPeriodo(meses);
    const porMes = equivalentePorMes(precio, meses);
    const contra = precioBase > 0 && meses > 0 ? precioBase * meses : 0;
    const ahorroMonto = precio > 0 && contra > 0 ? contra - precio : 0;
    const ahorro = ahorroMonto > 0
        ? {
            meses,
            contra,
            ahorro: ahorroMonto,
            pct: Math.round((ahorroMonto / contra) * 100),
        }
        : null;
    return {
        nombreBase: base?.nombre || '',
        clasesPorCiclo,
        meses,
        duracionDias,
        recargas,
        porMes,
        precioTotal: precio > 0 ? precio : null,
        precioBase,
        ahorro,
    };
};

// ── Carga manual de un plan extendido (alumno migrado) ────────────────────────
// Espejo puro de `backend/app/utils/planes.calcular_carga_manual_extendida`:
// los ciclos se cuentan HACIA ATRÁS desde la fecha de término en bloques de 30
// días. Fechas 'YYYY-MM-DD' (día de Chile), aritmética en UTC para no depender
// de la zona del navegador. Devuelve `{ ok: true, inicioCalculado,
// proximaRecarga, recargasPendientes }` o `{ ok: false, error }` con el código
// `periodo_invalido | fecha_invalida | fecha_pasada | fecha_lejana`.
const _parseFechaISO = (valor) => {
    if (typeof valor !== 'string' || !/^\d{4}-\d{2}-\d{2}$/.test(valor)) return null;
    const [y, m, d] = valor.split('-').map(Number);
    const fecha = new Date(Date.UTC(y, m - 1, d));
    if (fecha.getUTCFullYear() !== y || fecha.getUTCMonth() !== m - 1 || fecha.getUTCDate() !== d) {
        return null;
    }
    return fecha;
};
const _isoDesdeUTC = (fecha) => fecha.toISOString().slice(0, 10);
const _sumarDiasISO = (iso, dias) => {
    const fecha = _parseFechaISO(iso);
    if (!fecha) return null;
    fecha.setUTCDate(fecha.getUTCDate() + dias);
    return _isoDesdeUTC(fecha);
};

export const calcularCargaManualExtendida = ({
    periodoMeses, fechaTermino, hoy, sinRecargas = false,
} = {}) => {
    const periodo = Number(periodoMeses);
    if (!PERIODOS_EXTENDIDOS.some((p) => p.meses === periodo)) {
        return { ok: false, error: 'periodo_invalido' };
    }
    const fin = _parseFechaISO(fechaTermino);
    const hoyDt = _parseFechaISO(hoy);
    if (!fin || !hoyDt) return { ok: false, error: 'fecha_invalida' };

    const finISO = _isoDesdeUTC(fin);
    const hoyISO = _isoDesdeUTC(hoyDt);
    const maxDias = periodo * DIAS_CICLO;
    const diffDias = Math.round((fin.getTime() - hoyDt.getTime()) / 86400000);
    if (diffDias < 0) return { ok: false, error: 'fecha_pasada' };
    if (diffDias > maxDias) return { ok: false, error: 'fecha_lejana' };

    const inicioCalculado = _sumarDiasISO(finISO, -maxDias);
    // Full (ilimitado): mismas fechas, sin recargas programadas.
    if (sinRecargas) {
        return { ok: true, inicioCalculado, proximaRecarga: null, recargasPendientes: null };
    }
    let proximaRecarga = null;
    let recargasPendientes = 0;
    for (let k = 1; k < periodo; k += 1) {
        const limite = _sumarDiasISO(inicioCalculado, DIAS_CICLO * k);
        if (limite > hoyISO) {
            proximaRecarga = limite;
            recargasPendientes = periodo - k;
            break;
        }
    }
    return { ok: true, inicioCalculado, proximaRecarga, recargasPendientes };
};

/** Créditos totales del plan a partir de "clases por mes" (`null` si vacío/inválido). */
export const creditosDesdeClasesPorMes = (clasesPorMes, duracionDias) => {
    if (clasesPorMes === '' || clasesPorMes === null || clasesPorMes === undefined) {
        return null;
    }
    const clases = Number(clasesPorMes);
    if (!Number.isFinite(clases) || clases < 0) return null;
    return Math.round(clases) * mesesDelPlan(duracionDias);
};
