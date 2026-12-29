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
import { esPlanDePrueba } from './descuentoConvenio.js';
import { planEsIlimitado } from './alumnos.js';
import { formatCLP } from './formato.js';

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

/**
 * Planes que pueden ser plan base de un extendido: activos, comerciales, con
 * precio, sin periodo propio y con clases. Los ILIMITADOS también sirven: su
 * extendido hereda `es_ilimitado=True` y `creditos NULL` (sin recarga).
 */
export const planesBaseParaExtendidos = (planes) => (planes || []).filter((plan) => Boolean(plan)
    && plan.activo !== false
    && plan.es_comercial !== false
    && (Number(plan.precio_clp) || 0) > 0
    && !periodoMesesDelPlan(plan)
    && (planEsIlimitado(plan)
        || (plan.creditos !== null && plan.creditos !== undefined
            && Number(plan.creditos) > 0)));

/** Periodos (3/6/12) con un extendido ACTIVO para el plan base. */
export const periodosExtendidosActivosDeBase = (planes, baseId) => {
    if (baseId === null || baseId === undefined || baseId === '') return [];
    const id = String(baseId);
    return [...new Set((planes || [])
        .filter((plan) => Boolean(plan)
            && plan.activo !== false
            && periodoMesesDelPlan(plan)
            && String(plan.plan_referencia_id) === id)
        .map((plan) => periodoMesesDelPlan(plan)))]
        .sort((a, b) => a - b);
};

/** Periodos (3/6/12) que todavía se pueden crear para el plan base. */
export const periodosExtendidosDisponibles = (planes, baseId) => {
    const ocupados = new Set(periodosExtendidosActivosDeBase(planes, baseId));
    return PERIODOS_EXTENDIDOS.filter((p) => !ocupados.has(p.meses));
};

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
    const esIlimitado = planEsIlimitado(base);
    const clasesPorCiclo = esIlimitado ? null : clasesPorMesDelPlan(base);
    const precio = Number(precioTotal) || 0;
    const precioBase = Number(base?.precio_clp) || 0;
    const duracionDias = duracionExtendidaDias(meses);
    const recargas = esIlimitado ? 0 : recargasDelPeriodo(meses);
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
        esIlimitado,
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

// ── Selector de planes en tarjetas (pantalla del alumno + ficha del admin) ────
// Misma estructura para las dos pantallas: pestañas Femeninos / Masculinos /
// Otros planes; cada tarjeta es un plan mensual (base) con sus periodos
// (1 mes + extendidos activos que cuelgan del base por `plan_referencia_id`).
export const TABS_SELECTOR_PLANES = [
    { id: 'femenino', etiqueta: 'Femeninos' },
    { id: 'masculino', etiqueta: 'Masculinos' },
    { id: 'otros', etiqueta: 'Otros planes' },
];
export const NOTA_OTROS_PLANES =
    'Los planes nuevos con disciplina aparecen aquí automáticamente.';
export const ETIQUETA_REQUIERE_CERTIFICADO = 'requiere certificado';

/** Pestaña inicial: por sexo del alumno (M -> Masculinos); sin dato -> Femeninos. */
export const tabInicialSelectorPlanes = (sexoAlumno) => {
    const normalizado = String(sexoAlumno || '').trim().toUpperCase();
    return normalizado === 'M' || normalizado === 'MASCULINO'
        ? 'masculino' : 'femenino';
};

/**
 * Plan visible en el selector: activo, comercial (no los internos/especiales de
 * migración) y que no sea un plan de prueba (`esPlanDePrueba`, la misma regla de
 * descuentoConvenio que excluye "Prueba"/"Test"/"Trial").
 */
export const esPlanVisibleSelector = (plan) => Boolean(plan)
    && plan.activo !== false
    && plan.es_comercial !== false
    && !esPlanDePrueba(plan.nombre);

/** Plan extendido del selector: `periodo_meses` informado (regla del prompt). */
export const esPlanExtendidoSelector = (plan) => Boolean(plan)
    && Boolean(periodoMesesDelPlan(plan));

/**
 * ¿El plan normal va a "Otros planes"? Activo/comercial + sin periodo + con
 * disciplina o sin género. Ese bucket tiene prioridad sobre las pestañas de
 * género (un plan con disciplina no se duplica en Femeninos/Masculinos).
 */
export const planVaAOtros = (plan) => Boolean(plan)
    && !esPlanExtendidoSelector(plan)
    && (plan.disciplina_id !== null && plan.disciplina_id !== undefined
        || !plan.genero);

/** Grupo de un plan normal: 'femenino' | 'masculino' | 'otros'. */
export const grupoPlanNormal = (plan) => {
    if (planVaAOtros(plan)) return 'otros';
    const genero = String(plan?.genero || '').trim().toLowerCase();
    if (genero === 'femenino' || genero === 'masculino') return genero;
    // Género viejo/desconocido sin disciplina: no se pierde, cae en Otros planes.
    return 'otros';
};

/** Etiqueta del periodo: "1 mes", "3 meses", "6 meses", "12 meses". */
export const etiquetaPeriodoPlan = (meses) => {
    const n = Number(meses) || 1;
    return `${n} ${n === 1 ? 'mes' : 'meses'}`;
};

const _precioSelector = (plan, precios) => {
    const listaRaw = Number(plan?.precio_clp);
    const lista = Number.isFinite(listaRaw) ? listaRaw : 0;
    const registro = precios && typeof precios === 'object'
        ? precios[String(plan?.id)] : null;
    const listaReg = registro ? Number(registro.precio_lista_clp) : NaN;
    const finalReg = registro ? Number(registro.precio_final_clp) : NaN;
    const precioLista = Number.isFinite(listaReg) ? listaReg : lista;
    const precioFinal = Number.isFinite(finalReg) ? finalReg : lista;
    return {
        precioLista,
        precioFinal,
        tieneDescuento: Number.isFinite(finalReg) && precioFinal < precioLista,
    };
};

const _periodoSelector = (plan, base, meses, precios, { esIlimitado, clasesPorMes }) => {
    const precio = _precioSelector(plan, precios);
    const totalClases = esIlimitado ? null
        : Math.max(0, Math.round(Number(clasesPorMes) || 0) * meses);
    // El extendido hereda del base la disciplina, la marca de estudiante y su
    // grupo visual (un extendido de Open Box sigue restringido a Open Box).
    const planEfectivo = plan === base ? plan : {
        ...plan,
        genero: base.genero ?? plan.genero ?? null,
        disciplina_id: plan.disciplina_id ?? base.disciplina_id ?? null,
        requiere_certificado_estudiante:
            base.requiere_certificado_estudiante === true,
    };
    return {
        clave: `${base.id}:${meses}`,
        planId: plan.id,
        plan: planEfectivo,
        basePlan: base,
        meses,
        etiquetaPeriodo: etiquetaPeriodoPlan(meses),
        precioLista: precio.precioLista,
        precioFinal: precio.precioFinal,
        tieneDescuento: precio.tieneDescuento,
        ahorro: null,
        esIlimitado,
        clasesPorMes,
        totalClases,
        clasesTexto: esIlimitado ? 'Ilimitado'
            : `${totalClases} ${totalClases === 1 ? 'clase' : 'clases'}`,
    };
};

const _construirTarjetaPlan = (base, extendidos, precios) => {
    const esIlimitado = planEsIlimitado(base);
    const clasesPorMes = esIlimitado ? null : clasesPorMesDelPlan(base);
    const periodos = [
        _periodoSelector(base, base, 1, precios, { esIlimitado, clasesPorMes }),
    ];
    const ordenados = [...(extendidos || [])].sort((a, b) =>
        (periodoMesesDelPlan(a) || 0) - (periodoMesesDelPlan(b) || 0));
    for (const extendido of ordenados) {
        const meses = periodoMesesDelPlan(extendido);
        if (!meses || meses <= 1) continue;
        periodos.push(_periodoSelector(
            extendido, base, meses, precios, { esIlimitado, clasesPorMes }));
    }
    const finalMensual = periodos[0].precioFinal;
    for (const opcion of periodos) {
        if (opcion.meses <= 1) continue;
        const ahorro = finalMensual * opcion.meses - opcion.precioFinal;
        if (Number.isFinite(ahorro) && ahorro > 0) opcion.ahorro = ahorro;
    }
    return {
        id: base.id,
        nombre: base.nombre,
        plan: base,
        grupo: grupoPlanNormal(base),
        esEstudiante: base.requiere_certificado_estudiante === true,
        esIlimitado,
        clasesPorMes,
        disciplinaId: base.disciplina_id ?? null,
        periodos,
    };
};

// Orden de tarjetas: clases por mes ascendente y los ilimitados al final.
const _ordenTarjetas = (tarjetas) => [...(tarjetas || [])].sort((a, b) => {
    const peso = (t) => (t.esIlimitado ? Number.POSITIVE_INFINITY
        : Number(t.clasesPorMes) || 0);
    const pa = peso(a);
    const pb = peso(b);
    if (pa < pb) return -1;
    if (pa > pb) return 1;
    return 0;
});

/**
 * Agrupa los planes del selector: `{femenino: {regulares, estudiantes},
 * masculino: {...}, otros: [...]}`.
 *
 * - Una tarjeta por plan base; sus chips son el 1 mes + los extendidos activos
 *   y comerciales que cuelgan de él (`plan_referencia_id`), por meses
 *   ascendentes (3, 6, 12). Si un periodo no existe como plan activo, no hay
 *   chip. Un extendido hereda grupo, disciplina y marca de estudiante del base.
 * - Un plan ILIMITADO (Full, Musculación, Open Box) también puede tener
 *   extendidos: sus chips de 3/6/12 siguen siendo ilimitados y sin recarga.
 * - Orden de las tarjetas dentro de cada sección: por clases por mes ascendente
 *   (5, 8, 10, 12, 16) y los ILIMITADOS siempre al final.
 * - `precios` es el mapa `descuento.precios` de `/beneficios/mios` (por id de
 *   plan); en la ficha del admin se omite y todo queda a precio de lista. Los
 *   precios SIEMPRE salen del plan/BD: acá no hay ningún precio escrito.
 */
export const agruparPlanesSelector = (planes = [], { precios = null } = {}) => {
    const lista = Array.isArray(planes) ? planes : [];
    const mapa = new Map();
    for (const plan of lista) {
        if (!plan || plan.id === null || plan.id === undefined) continue;
        if (!mapa.has(String(plan.id))) mapa.set(String(plan.id), plan);
    }
    const extendidosPorBase = new Map();
    for (const plan of lista) {
        if (!esPlanExtendidoSelector(plan) || !esPlanVisibleSelector(plan)) continue;
        const meses = periodoMesesDelPlan(plan);
        if (!meses || meses <= 1) continue;
        const base = mapa.get(String(plan.plan_referencia_id));
        if (!base || !esPlanVisibleSelector(base) || esPlanExtendidoSelector(base)) {
            continue;
        }
        const clave = String(base.id);
        if (!extendidosPorBase.has(clave)) extendidosPorBase.set(clave, []);
        extendidosPorBase.get(clave).push(plan);
    }
    const resultado = {
        femenino: { regulares: [], estudiantes: [] },
        masculino: { regulares: [], estudiantes: [] },
        otros: [],
    };
    for (const base of lista) {
        if (!esPlanVisibleSelector(base) || esPlanExtendidoSelector(base)) continue;
        const grupo = grupoPlanNormal(base);
        const tarjeta = _construirTarjetaPlan(
            base, extendidosPorBase.get(String(base.id)) || [], precios);
        if (grupo === 'otros') resultado.otros.push(tarjeta);
        else if (base.requiere_certificado_estudiante === true) {
            resultado[grupo].estudiantes.push(tarjeta);
        } else resultado[grupo].regulares.push(tarjeta);
    }
    resultado.femenino.regulares = _ordenTarjetas(resultado.femenino.regulares);
    resultado.femenino.estudiantes = _ordenTarjetas(resultado.femenino.estudiantes);
    resultado.masculino.regulares = _ordenTarjetas(resultado.masculino.regulares);
    resultado.masculino.estudiantes = _ordenTarjetas(resultado.masculino.estudiantes);
    resultado.otros = _ordenTarjetas(resultado.otros);
    return resultado;
};

/**
 * Secciones para el `<select>` de planes de la ficha del admin.
 *
 * Reutiliza `agruparPlanesSelector` para clasificar y ordenar igual que las
 * tarjetas (regulares / estudiantes / otros, por clases y con ilimitados al
 * final) y aplana los periodos de cada tarjeta como opciones del select. El
 * texto de cada opción es `"<Nombre> — <N> clases"` o `"— ilimitado"`; con
 * `conPrecio` agrega el precio de lista en formato chileno (`$44.000`).
 */
export const agruparPlanesSelect = (planes = [], { conPrecio = false } = {}) => {
    const grupos = agruparPlanesSelector(planes);
    const secciones = [
        {
            id: 'regulares',
            etiqueta: 'Planes regulares',
            tarjetas: _ordenTarjetas([
                ...grupos.femenino.regulares,
                ...grupos.masculino.regulares,
            ]),
        },
        {
            id: 'estudiantes',
            etiqueta: 'Planes para estudiantes',
            tarjetas: _ordenTarjetas([
                ...grupos.femenino.estudiantes,
                ...grupos.masculino.estudiantes,
            ]),
        },
        {
            id: 'otros',
            etiqueta: 'Otros planes',
            tarjetas: grupos.otros,
        },
    ];
    const opcionesDe = (tarjetas) => tarjetas.flatMap((tarjeta) => tarjeta.periodos.map((opcion) => {
        const clases = opcion.esIlimitado
            ? 'ilimitado'
            : `${opcion.totalClases} ${opcion.totalClases === 1 ? 'clase' : 'clases'}`;
        const precio = conPrecio ? ` — ${formatCLP(opcion.precioLista)}` : '';
        return {
            planId: opcion.planId,
            plan: opcion.plan,
            texto: `${opcion.plan.nombre} — ${clases}${precio}`,
        };
    }));
    return secciones
        .map((seccion) => ({
            id: seccion.id,
            etiqueta: seccion.etiqueta,
            opciones: opcionesDe(seccion.tarjetas),
        }))
        .filter((seccion) => seccion.opciones.length > 0);
};

/** Tipos del filtro "Tipo de plan" de "Cargar plan con cobro" (ficha admin). */
export const TIPOS_PLAN_CARGA_CON_COBRO = [
    { id: 'normales', etiqueta: 'Normales' },
    { id: 'estudiantiles', etiqueta: 'Estudiantiles' },
    { id: 'extendidos', etiqueta: 'Extendidos' },
    { id: 'otros', etiqueta: 'Otros' },
];

/** Clasificación de un plan en los cuatro tipos del filtro de carga con cobro. */
const _tipoPlanCargaConCobro = (plan) => {
    if (periodoMesesDelPlan(plan) !== null) return 'extendidos';
    const grupo = grupoPlanNormal(plan);
    if (grupo === 'otros') return 'otros';
    if (plan?.requiere_certificado_estudiante === true) return 'estudiantiles';
    return 'normales';
};

/**
 * Agrupa las opciones de planes para los botones de "Tipo de plan" de la
 * carga con cobro. Reutiliza `agruparPlanesSelect` (mismo texto y orden que el
 * `<select>` actual) y separa:
 *  - normales: planes de 1 mes del grupo "Planes regulares";
 *  - estudiantiles: grupo "Planes para estudiantes";
 *  - extendidos: planes con `periodo_meses` (trimestral, semestral, anual);
 *  - otros: grupo "Otros planes" (planes con disciplina).
 * Devuelve los cuatro tipos aunque queden sin opciones; la UI oculta los vacíos.
 */
export const agruparPlanesCargaConCobro = (planes = [], { conPrecio = false } = {}) => {
    const opciones = agruparPlanesSelect(planes, { conPrecio })
        .flatMap((grupo) => grupo.opciones);
    const porTipo = {
        normales: [],
        estudiantiles: [],
        extendidos: [],
        otros: [],
    };
    for (const opcion of opciones) {
        const tipo = _tipoPlanCargaConCobro(opcion.plan);
        if (porTipo[tipo]) {
            porTipo[tipo].push({ planId: opcion.planId, texto: opcion.texto });
        }
    }
    return TIPOS_PLAN_CARGA_CON_COBRO.map((tipo) => ({
        ...tipo,
        opciones: porTipo[tipo.id],
    }));
};

// ── Pasos del selector de plan de "Cargar plan con cobro" (CELULAR) ──────────
// En pantallas chicas (< md) el `<select>` único de escritorio se reemplaza por
// una tarjeta con pasos numerados: Clases al mes → (Periodo, sólo extendidos)
// → Plan. Este helper es PURO: recibe los planes COMPLETOS del tipo activo (los
// que la ficha ya clasificó con `agruparPlanesCargaConCobro`) y las elecciones,
// y devuelve qué pasos mostrar y las opciones de cada uno. NO elige el plan: el
// plan sigue pasando por `elegirPlan` de la ficha (misma lógica de cobro).
export const CLAVE_CLASES_FULL = 'full';

/** Clave de "clases al mes" de un plan: `'full'` (ilimitado) o el número como texto. */
export const claveClasesCargaConCobro = (plan) => (planEsIlimitado(plan)
    ? CLAVE_CLASES_FULL
    : String(clasesPorMesDelPlan(plan)));

/** Opción del paso "Plan": `{ planId, nombre, precio }` (el precio es de lista). */
const _opcionPlanCargaConCobro = (plan) => ({
    planId: plan.id,
    nombre: plan.nombre,
    precio: Number(plan.precio_clp) || 0,
});

/** Cantidades de clases que existen en esos planes, ascendentes y Full al final. */
const _opcionesClasesCargaConCobro = (planes) => {
    const numeros = new Set();
    let hayIlimitado = false;
    for (const plan of planes) {
        if (planEsIlimitado(plan)) {
            hayIlimitado = true;
            continue;
        }
        const clases = clasesPorMesDelPlan(plan);
        if (clases > 0) numeros.add(clases);
    }
    const opciones = [...numeros].sort((a, b) => a - b).map((clases) => ({
        valor: String(clases),
        etiqueta: `${clases} ${clases === 1 ? 'clase' : 'clases'}`,
    }));
    if (hayIlimitado) opciones.push({ valor: CLAVE_CLASES_FULL, etiqueta: 'Full (ilimitado)' });
    return opciones;
};

/** Periodos (3/6/12) que existen en esos planes, ascendentes y con su etiqueta. */
const _opcionesPeriodoCargaConCobro = (planes) => {
    const meses = new Set();
    for (const plan of planes) {
        const periodo = periodoMesesDelPlan(plan);
        if (periodo && periodo > 1) meses.add(periodo);
    }
    return [...meses].sort((a, b) => a - b).map((periodo) => ({
        valor: String(periodo),
        etiqueta: etiquetaPeriodoPlan(periodo),
    }));
};

const _coincideClasesCargaConCobro = (plan, clases) => {
    const valor = String(clases ?? '');
    if (!valor) return false;
    if (valor === CLAVE_CLASES_FULL) return planEsIlimitado(plan);
    if (planEsIlimitado(plan)) return false;
    return String(clasesPorMesDelPlan(plan)) === valor;
};

/**
 * Pasos del selector de plan de "Cargar plan con cobro" en CELULAR (< md).
 *
 * `planes` son los objetos COMPLETOS del tipo activo. Devuelve:
 *  - `mostrarClases`: hay paso "Clases al mes" (normales, estudiantiles y extendidos);
 *  - `opcionesClases`: `[{ valor, etiqueta }]` con las cantidades de clases que
 *    existen en ESE tipo, ascendentes y "Full (ilimitado)" al final;
 *  - `mostrarPeriodo`: hay paso "Periodo" (sólo extendidos);
 *  - `opcionesPeriodo`: `[{ valor, etiqueta }]` con los periodos de esa cantidad;
 *  - `opcionesPlan`: `[{ planId, nombre, precio }]` que cumplen lo elegido.
 *
 * `otros` (Pase diario, Open Box, Musculación...) NO se ordena por clases:
 * devuelve `mostrarClases: false` y TODOS los planes del tipo, sin filtrar.
 */
export const pasosSelectorCargaConCobro = ({
    planes = [], tipo = 'normales', clases = '', periodo = '',
} = {}) => {
    const lista = (Array.isArray(planes) ? planes : []).filter(Boolean);
    const tipoActivo = String(tipo || 'normales');
    const esExtendido = tipoActivo === 'extendidos';
    const mostrarClases = esExtendido
        || tipoActivo === 'normales' || tipoActivo === 'estudiantiles';
    if (!mostrarClases) {
        return {
            mostrarClases: false,
            opcionesClases: [],
            mostrarPeriodo: false,
            opcionesPeriodo: [],
            opcionesPlan: lista.map(_opcionPlanCargaConCobro),
        };
    }
    const opcionesClases = _opcionesClasesCargaConCobro(lista);
    const clasesTexto = String(clases ?? '');
    const planesDeClases = clasesTexto === ''
        ? []
        : lista.filter((plan) => _coincideClasesCargaConCobro(plan, clasesTexto));
    if (!esExtendido) {
        return {
            mostrarClases: true,
            opcionesClases,
            mostrarPeriodo: false,
            opcionesPeriodo: [],
            opcionesPlan: planesDeClases.map(_opcionPlanCargaConCobro),
        };
    }
    const opcionesPeriodo = _opcionesPeriodoCargaConCobro(planesDeClases);
    const periodoTexto = String(periodo ?? '');
    const planesDePeriodo = periodoTexto === ''
        ? []
        : planesDeClases.filter(
            (plan) => String(periodoMesesDelPlan(plan) ?? '') === periodoTexto);
    return {
        mostrarClases: true,
        opcionesClases,
        mostrarPeriodo: true,
        opcionesPeriodo,
        opcionesPlan: planesDePeriodo.map(_opcionPlanCargaConCobro),
    };
};

/**
 * Línea bajo la tarjeta cuando hay un periodo elegido:
 *  * plan con clases:  "Recarga N clases cada 30 días. Pago único."
 *  * ilimitado:        "Clases ilimitadas. Pago único por N meses."
 */
export const textoRecargaPlan = (opcion) => {
    if (!opcion) return '';
    const meses = Number(opcion.meses) || 1;
    if (opcion.esIlimitado) {
        return `Clases ilimitadas. Pago único por ${etiquetaPeriodoPlan(meses)}.`;
    }
    const clases = Math.max(0, Math.round(Number(opcion.clasesPorMes) || 0));
    return `Recarga ${clases} ${clases === 1 ? 'clase' : 'clases'} cada 30 días. Pago único.`;
};

/** Recuadro izquierdo de la tarjeta: `{principal, secundario}`. */
export const cuadroClasesPlan = (plan) => {
    if (planEsIlimitado(plan)) return { principal: 'Full', secundario: 'ilimitado' };
    return { principal: String(clasesPorMesDelPlan(plan)), secundario: 'clases' };
};

/** Línea secundaria de la tarjeta (disciplina / ilimitado / clases al mes). */
export const textoSubtituloPlan = (plan, { disciplinas = [] } = {}) => {
    if (!plan) return '';
    const disciplinaId = plan.disciplina_id;
    if (disciplinaId !== null && disciplinaId !== undefined) {
        const disciplina = (disciplinas || []).find(
            (d) => String(d?.id) === String(disciplinaId));
        return `Solo clases de ${disciplina?.nombre || `Disciplina #${disciplinaId}`}`;
    }
    if (planEsIlimitado(plan)) return 'Clases ilimitadas';
    const clases = clasesPorMesDelPlan(plan);
    return `${clases} ${clases === 1 ? 'clase' : 'clases'} al mes`;
};

// ── Selector de planes por TIPO de periodo (modal "Editar suscripción") ───────
// La ficha del alumno edita una suscripción ya cargada (corrección de datos, no
// una compra). El selector ofrece TODOS los planes visibles del box agrupados
// por su tipo: mensual (sin `periodo_meses`), trimestral (3), semestral (6) y
// anual (12). El texto y el orden de las opciones son los MISMOS del resto de
// los selectores (`agruparPlanesSelect`): no se inventa ningún texto acá.
export const TIPOS_PLAN_EDITAR = [
    { id: 'mensual', etiqueta: 'Mensual' },
    { id: 'trimestral', etiqueta: 'Trimestral' },
    { id: 'semestral', etiqueta: 'Semestral' },
    { id: 'anual', etiqueta: 'Anual' },
];

/** Periodo de 30 días por ciclo: 3 (trimestral), 6 (semestral) o 12 (anual). */
export const esPeriodoExtendido = (plan) => PERIODOS_EXTENDIDOS
    .some((periodo) => periodo.meses === periodoMesesDelPlan(plan));

// ── "Clases extra por mes" (modal "Editar suscripción") ───────────────────────
// Mismo rango que valida el backend (migración 112): entero de 0 a 20. El extra
// es de UNA suscripción: al SUBIR de a a b se suma (b - a) a los disponibles de
// inmediato; al bajarlo/quitarlo el alumno CONSERVA las clases del ciclo actual
// (sólo la próxima recarga deja de incluirlo).
export const CLASES_EXTRA_MIN = 0;
export const CLASES_EXTRA_MAX = 20;

/** Extra normalizado a entero 0..20 (cualquier otro valor cuenta como 0). */
export const extraMesValido = (valor) => {
    const n = Number(valor);
    return Number.isInteger(n) && n >= CLASES_EXTRA_MIN && n <= CLASES_EXTRA_MAX
        ? n : 0;
};

/** Mensaje de error del extra, o '' si es válido (entero 0..20, no vacío). */
export const validarClasesExtraMes = (valor) => {
    const mensaje = `Las clases extra por mes deben ser un número entero entre ${CLASES_EXTRA_MIN} y ${CLASES_EXTRA_MAX}.`;
    if (valor === '' || valor === null || valor === undefined) return mensaje;
    const n = Number(valor);
    if (!Number.isInteger(n) || n < CLASES_EXTRA_MIN || n > CLASES_EXTRA_MAX) {
        return mensaje;
    }
    return '';
};

/** Clases que se suman a disponibles al subir el extra (b - a; nunca resta). */
export const deltaClasesExtra = (extraActual, extraNuevo) => {
    const actual = extraMesValido(extraActual);
    const nuevo = extraMesValido(extraNuevo);
    return Math.max(0, nuevo - actual);
};

/**
 * Previsualización del bloque de resumen del modal al cambiar el extra.
 * Devuelve totales del mes (plan + extra), disponibles antes y después:
 *   * subir el extra suma la diferencia a los disponibles (10 + 4 = 14);
 *   * bajarlo o quitarlo NO quita nada (después = antes).
 */
export const previsualizarExtraMes = ({
    totalesPlan, disponibles, extraActual, extraNuevo,
} = {}) => {
    const plan = totalesPlan === '' || totalesPlan === null || totalesPlan === undefined
        ? null : Number(totalesPlan);
    const totales = plan !== null && Number.isFinite(plan) ? plan : 0;
    const extra = extraNuevo === '' || extraNuevo === null || extraNuevo === undefined
        ? 0 : extraMesValido(extraNuevo);
    const actual = extraMesValido(extraActual);
    const antesNum = disponibles === '' || disponibles === null || disponibles === undefined
        ? null : Number(disponibles);
    const disponiblesAntes = antesNum !== null && Number.isFinite(antesNum) ? antesNum : null;
    const delta = Math.max(0, extra - actual);
    const disponiblesDespues = disponiblesAntes === null
        ? null : disponiblesAntes + delta;
    return {
        totalesPlan: totales,
        extra,
        totalMes: totales + extra,
        disponiblesAntes,
        disponiblesDespues,
        delta,
        cambiaDisponibles: disponiblesAntes !== null && delta > 0,
    };
};

/**
 * Tipo del plan en el selector de edición: 'mensual' | 'trimestral' |
 * 'semestral' | 'anual' y `null` si trae un `periodo_meses` desconocido (esos
 * caen al grupo "Otros" para no perder ninguno: el selector lista TODO el box).
 */
export const tipoPlanEditar = (plan) => {
    const meses = periodoMesesDelPlan(plan);
    if (meses === null) return 'mensual';
    if (meses === 3) return 'trimestral';
    if (meses === 6) return 'semestral';
    if (meses === 12) return 'anual';
    return null;
};

/**
 * Grupos del `<select>` de planes del modal "Editar suscripción":
 * `[{ id, etiqueta, opciones: [{ planId, plan, texto }] }]`, en el orden
 * Mensual → Trimestral → Semestral → Anual (y "Otros periodos" al final SÓLO si
 * hay algún plan con un periodo fuera de 3/6/12). Los grupos sin planes se
 * omiten. `conPrecio` agrega el precio de lista, igual que `agruparPlanesSelect`.
 */
export const agruparPlanesPorTipo = (planes = [], { conPrecio = false } = {}) => {
    const opciones = agruparPlanesSelect(planes, { conPrecio })
        .flatMap((grupo) => grupo.opciones);
    const porTipo = { mensual: [], trimestral: [], semestral: [], anual: [], otros: [] };
    for (const opcion of opciones) {
        const tipo = tipoPlanEditar(opcion.plan) || 'otros';
        porTipo[tipo].push({
            planId: opcion.planId,
            plan: opcion.plan,
            texto: opcion.texto,
        });
    }
    return [
        ...TIPOS_PLAN_EDITAR.map((tipo) => ({ ...tipo, opciones: porTipo[tipo.id] })),
        { id: 'otros', etiqueta: 'Otros periodos', opciones: porTipo.otros },
    ].filter((grupo) => grupo.opciones.length > 0);
};

/**
 * Lo que precarga el modal "Editar suscripción" al ELEGIR un plan:
 *  - `esIlimitado`: plan sin cupo (`es_ilimitado` o `creditos` NULL) → se
 *    ocultan los campos de clases;
 *  - `creditosTotales` / `creditosDisponibles`: `plan.creditos` como texto para
 *    los inputs ('' cuando es ilimitado);
 *  - `avisoRecargas`: trimestral / semestral / anual → se recalculan los ciclos
 *    de 30 días desde la fecha de vencimiento.
 */
export const precargaEdicionPlan = (plan) => {
    const esIlimitado = planEsIlimitado(plan);
    const clases = esIlimitado || plan?.creditos === null || plan?.creditos === undefined
        ? ''
        : String(plan.creditos);
    return {
        esIlimitado,
        creditosTotales: clases,
        creditosDisponibles: clases,
        avisoRecargas: esPeriodoExtendido(plan),
    };
};
