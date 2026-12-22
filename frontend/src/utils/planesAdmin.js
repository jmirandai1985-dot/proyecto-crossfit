// Reglas puras de las pestañas del panel de Planes (presentación, no negocio).
//
// Cada plan del box cae en UNA sola de las tres pestañas visibles:
//   - mensuales: planes comerciales normales con género y sin periodo;
//   - extendidos: periodos (3/6/12) que cuelgan de un plan base;
//   - otros: planes comerciales normales sin género y sin periodo (Open Box,
//     Musculación...).
// Los planes INTERNOS (es_comercial false: Staff, Pase de regreso, especiales
// de migración), el plan Prueba y los periodos sin plan base NO se muestran en
// ninguna pestaña: se gestionan por SQL y `planesOcultosAdmin` los devuelve
// aparte solo para las pruebas. Un plan comercial desactivado (activo=false)
// sigue en su pestaña: la pantalla lo atenúa y ofrece "Activar".
//
// La clasificación vive acá (y no dentro del JSX) para poder probar sin
// navegador que ningún plan quede en dos pestañas ni fuera de todas:
// `scripts/test-planes-pestanas.mjs`.
import { esPlanDePrueba } from './descuentoConvenio.js';
import { periodoMesesDelPlan } from './planes.js';

export const PESTANAS_PLANES = [
    { id: 'mensuales', etiqueta: 'Mensuales' },
    { id: 'extendidos', etiqueta: 'Extendidos' },
    { id: 'otros', etiqueta: 'Otros planes' },
];

// Orden de las 4 secciones de la pestaña Mensuales.
export const TARJETAS_MENSUALES = [
    {
        key: 'femenino', label: 'Femenino', genero: 'femenino',
        soloEstudiante: false, barColor: 'border-l-pink-500', textColor: 'text-pink-400',
    },
    {
        key: 'masculino', label: 'Masculino', genero: 'masculino',
        soloEstudiante: false, barColor: 'border-l-blue-500', textColor: 'text-blue-400',
    },
    {
        key: 'estudiante_femenino', label: 'Estudiante femenino', genero: 'femenino',
        soloEstudiante: true, barColor: 'border-l-pink-500', textColor: 'text-pink-400',
    },
    {
        key: 'estudiante_masculino', label: 'Estudiante masculino', genero: 'masculino',
        soloEstudiante: true, barColor: 'border-l-blue-500', textColor: 'text-blue-400',
    },
];

// Secciones de la pestaña Extendidos. La sección de cada extendido sale de su
// plan base (`plan_referencia_id`), no del extendido (que va sin género).
export const SECCIONES_EXTENDIDOS = [
    {
        id: 'femenino', label: 'Femenino',
        barColor: 'border-l-pink-500', textColor: 'text-pink-400',
    },
    {
        id: 'masculino', label: 'Masculino',
        barColor: 'border-l-blue-500', textColor: 'text-blue-400',
    },
    {
        id: 'estudiante', label: 'Estudiante',
        barColor: 'border-l-amber-500', textColor: 'text-amber-400',
    },
    {
        id: 'otros', label: 'Otros planes',
        barColor: 'border-l-emerald-500', textColor: 'text-emerald-400',
    },
];

/** Extendido con plan base: tiene periodo (3/6/12) y apunta a un plan base. */
export const esPlanExtendidoConBase = (plan) => Boolean(plan)
    && Boolean(periodoMesesDelPlan(plan))
    && plan.plan_referencia_id !== null
    && plan.plan_referencia_id !== undefined;

/** ¿Es un plan de estudiante? (misma regla del panel: requiere certificado). */
export const esPlanEstudianteAdmin = (plan) =>
    (plan?.requiere_certificado_estudiante || false) === true;

/**
 * Plan comercial normal (lo que el admin sí administra en las pestañas):
 * `es_comercial` distinto de false y que no sea el plan Prueba. NO mira
 * `activo`: un plan comercial apagado sigue siendo comercial y tiene que poder
 * reactivarse desde la pantalla.
 */
export const esPlanComercialAdmin = (plan) => Boolean(plan)
    && plan.es_comercial !== false
    && !esPlanDePrueba(plan.nombre);

/**
 * Pestaña única de un plan:
 * 'mensuales' | 'extendidos' | 'otros' | 'ocultos'.
 *
 * `ocultos` = interno (es_comercial false), Prueba, periodo sin plan base o
 * género desconocido: la pantalla NO los muestra (se gestionan por SQL).
 */
export const clasificarPlanAdmin = (plan) => {
    if (!plan) return 'ocultos';
    if (esPlanExtendidoConBase(plan)) return 'extendidos';
    const sinPeriodo = periodoMesesDelPlan(plan) === null;
    if (esPlanComercialAdmin(plan) && sinPeriodo) {
        const genero = String(plan.genero || '').trim().toLowerCase();
        if (genero === 'femenino' || genero === 'masculino') return 'mensuales';
        if (!genero) return 'otros';
    }
    return 'ocultos';
};

/** Tarjeta (de las 4 de Mensuales) que le corresponde a un plan mensual. */
export const tarjetaMensualDePlan = (plan) => TARJETAS_MENSUALES.find((tarjeta) => (
    String(plan?.genero || '').trim().toLowerCase() === tarjeta.genero
    && esPlanEstudianteAdmin(plan) === tarjeta.soloEstudiante
)) || null;

/** Sección de Extendidos según su plan base (género / estudiante / sin género). */
export const seccionExtendidoDePlan = (plan, planes = []) => {
    const base = (planes || []).find(
        (posible) => String(posible?.id) === String(plan?.plan_referencia_id));
    if (!base || !base.genero) return 'otros';
    if (esPlanEstudianteAdmin(base)) return 'estudiante';
    const genero = String(base.genero).trim().toLowerCase();
    if (genero === 'femenino') return 'femenino';
    if (genero === 'masculino') return 'masculino';
    return 'otros';
};

/**
 * Agrupa los planes en las TRES pestañas visibles (sin duplicar ninguno):
 * `{ mensuales: {femenino, masculino, estudiante_femenino, estudiante_masculino},
 *    extendidos: {femenino, masculino, estudiante, otros},
 *    otros: [] }`.
 * Los planes internos (es_comercial false), Prueba y periodos sin base NO
 * entran acá: los devuelve `planesOcultosAdmin` para las pruebas.
 */
export const agruparPlanesAdmin = (planes = []) => {
    const lista = Array.isArray(planes) ? planes : [];
    const mensuales = Object.fromEntries(TARJETAS_MENSUALES.map((t) => [t.key, []]));
    const extendidos = Object.fromEntries(SECCIONES_EXTENDIDOS.map((s) => [s.id, []]));
    const otros = [];
    for (const plan of lista) {
        const pestana = clasificarPlanAdmin(plan);
        if (pestana === 'mensuales') {
            const tarjeta = tarjetaMensualDePlan(plan);
            if (tarjeta) mensuales[tarjeta.key].push(plan);
        } else if (pestana === 'extendidos') {
            extendidos[seccionExtendidoDePlan(plan, lista)].push(plan);
        } else if (pestana === 'otros') {
            otros.push(plan);
        }
    }
    return { mensuales, extendidos, otros };
};

/**
 * Planes que la pantalla NO muestra en ninguna pestaña (internos, Prueba,
 * especiales de migración, periodos sin plan base). Solo para las pruebas.
 */
export const planesOcultosAdmin = (planes = []) => (Array.isArray(planes) ? planes : [])
    .filter((plan) => clasificarPlanAdmin(plan) === 'ocultos');

/** Conteo por pestaña para las etiquetas "Mensuales (N)", etc. */
export const conteosPestanasAdmin = (agrupados) => {
    const mensuales = TARJETAS_MENSUALES.reduce(
        (total, tarjeta) => total + (agrupados?.mensuales?.[tarjeta.key]?.length || 0), 0);
    const extendidos = SECCIONES_EXTENDIDOS.reduce(
        (total, seccion) => total + (agrupados?.extendidos?.[seccion.id]?.length || 0), 0);
    return {
        mensuales,
        extendidos,
        otros: agrupados?.otros?.length || 0,
    };
};

/**
 * Filas de la pestaña Extendidos: una fila por plan base con sus tres periodos
 * (`3`, `6`, `12`; arreglo vacío si ese periodo no existe). Un plan base puede
 * tener más de un extendido en un periodo si hay uno inactivo viejo: se listan
 * todos para no esconder ninguno.
 */
export const filasExtendidosPorBase = (extendidos = [], planes = []) => {
    const lista = Array.isArray(extendidos) ? extendidos : [];
    const porBase = new Map();
    for (const plan of lista) {
        const sinBase = plan?.plan_referencia_id === null
            || plan?.plan_referencia_id === undefined;
        const clave = sinBase ? 'sin-base' : String(plan.plan_referencia_id);
        if (!porBase.has(clave)) {
            const base = sinBase ? null : (planes || []).find(
                (posible) => String(posible?.id) === clave) || null;
            porBase.set(clave, {
                clave,
                baseId: base?.id ?? null,
                nombre: base?.nombre || 'Sin plan base',
                base,
                periodos: { 3: [], 6: [], 12: [] },
                otrosPeriodos: [],
            });
        }
        const fila = porBase.get(clave);
        const meses = periodoMesesDelPlan(plan);
        if (meses && fila.periodos[meses]) fila.periodos[meses].push(plan);
        else fila.otrosPeriodos.push(plan);
    }
    return [...porBase.values()].sort((a, b) => {
        const porNombre = String(a.nombre).localeCompare(String(b.nombre), 'es');
        if (porNombre !== 0) return porNombre;
        return (a.baseId ?? 0) - (b.baseId ?? 0);
    });
};
