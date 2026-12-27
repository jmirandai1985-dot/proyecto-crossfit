/**
 * Ofertas de plan (promociones por oferta) — reglas puras compartidas.
 *
 * Las usan las tres superficies de la Parte B:
 *   - el aviso de la CAMPANA del alumno (`components/CampanaNotificaciones.jsx`),
 *   - la HOJA "Ofertas" del alumno (`components/alumno/HojaOfertaPlan.jsx`),
 *   - la sección "Ofertas" y la hoja "Ofrecer promo" del admin en la ficha
 *     (`components/admin/OfertasAlumnoSeccion.jsx` y `HojaOfrecerPromo.jsx`).
 *
 * El backend (Parte A) es la fuente de verdad: acá no se recalcula ningún monto
 * ni se decide si una oferta sigue viva. Lo único que se hace es NORMALIZAR la
 * forma del objeto y traducir el `estado` a la etiqueta que se pinta.
 *
 * Viven acá (y no dentro del JSX) para poder probarlas sin navegador:
 * `scripts/test-ofertas-plan.mjs`.
 */
import { formatCLP } from './formato.js';
import { clasesPorMesDelPlan, mesesDelPlan } from './planes.js';

/**
 * Tipo de aviso de la campana que avisa de una oferta.
 * CONTRATO (adenda de la Parte A): `'oferta_plan'` — 11 caracteres, dentro del
 * VARCHAR(20) de `notificaciones.tipo`.
 */
export const TIPO_AVISO_OFERTA = 'oferta_plan';
// Se aceptan variantes por si el slug cambia de forma (nunca más de 20
// caracteres): el aviso se abre igual en vez de quedar como texto muerto.
const TIPOS_AVISO_OFERTA = [
    TIPO_AVISO_OFERTA, 'oferta', 'oferta_promo', 'oferta_plan_promo', 'promo_plan',
];

/** ¿El aviso de la campana es una oferta de plan? */
export const esAvisoOferta = (tipo) => TIPOS_AVISO_OFERTA
    .includes(String(tipo || '').trim().toLowerCase());

/** Frase fija de la hoja del alumno: nada se activa hasta que el pago se confirme. */
export const FRASE_ACTIVACION = 'Se activa cuando se confirme tu pago';

/** Aviso cuando la oferta que el alumno iba a pagar ya no está disponible. */
export const MENSAJE_OFERTA_NO_DISPONIBLE =
    'Esta oferta ya no está disponible: se anuló o ya fue pagada. '
    + 'Tu aviso se actualizará en la campana.';

/** Estado de la oferta traducido a lo que se pinta (Pendiente / Pagada / Anulada). */
export const ESTADOS_OFERTA = {
    pendiente: 'Pendiente',
    pagada: 'Pagada',
    anulada: 'Anulada',
};

const primerValor = (...valores) => valores
    .find((v) => v !== undefined && v !== null && v !== '');

const aNumero = (valor) => {
    const n = Number(valor);
    return Number.isFinite(n) ? n : null;
};

/** Estado normalizado de la oferta (`pendiente` por defecto: lo más prudente). */
export const estadoOferta = (oferta) => {
    const crudo = String(
        primerValor(oferta?.estado, oferta?.estado_oferta, oferta?.situacion) || 'pendiente',
    ).trim().toLowerCase();
    if (crudo === 'pagada' || crudo === 'pagado') return 'pagada';
    if (crudo === 'anulada' || crudo === 'anulado' || crudo === 'cancelada') return 'anulada';
    return 'pendiente';
};

/** Etiqueta visible del estado. */
export const etiquetaEstadoOferta = (estado) => ESTADOS_OFERTA[estado] || ESTADOS_OFERTA.pendiente;

/** ¿La oferta sigue esperando el pago del alumno? (sólo ésas se pueden pagar o anular) */
export const ofertaPendiente = (oferta) => estadoOferta(oferta) === 'pendiente';

/**
 * Normaliza una oferta (o un plan del catálogo promo: la misma forma, sin
 * `estado`) a un objeto plano con nombres estables.
 *
 * CONTRATO DE LA PARTE A (adenda):
 *   oferta       = { id, estado, created_at, plan: { id, nombre, precio_clp,
 *                    creditos, es_ilimitado, periodo_meses, duracion_dias } }
 *   plan promo   = { id, nombre, precio_clp, creditos, es_ilimitado,
 *                    periodo_meses, duracion_dias }   (el PLAN pelado)
 *
 * Por eso el plan puede venir ANIDADO (`oferta.plan`) o SER el objeto mismo
 * (catálogo promo). Se resuelve una sola vez en `plan` y todos los campos leen
 * de ahí. Si algún nombre de campo de la Parte A cambiara, se agrega un alias
 * acá y ninguna pantalla se toca.
 */
export const normalizarOferta = (oferta) => {
    const plan = oferta?.plan || oferta?.planes || oferta || {};
    const duracionDias = aNumero(primerValor(
        plan?.duracion_dias, oferta?.duracion_dias, oferta?.dias, plan?.dias,
    ));
    const duracionMeses = aNumero(primerValor(
        oferta?.duracion_meses, plan?.periodo_meses, plan?.duracion_meses, oferta?.meses,
    ));
    const esIlimitado = Boolean(primerValor(
        oferta?.es_ilimitado, plan?.es_ilimitado, oferta?.ilimitado, plan?.ilimitado,
    ));
    const creditos = aNumero(primerValor(plan?.creditos, oferta?.creditos));
    const clasesExplicitas = aNumero(primerValor(
        oferta?.clases_por_mes, plan?.clases_por_mes, oferta?.clases,
    ));
    // Clases por mes: si el backend manda el número, se usa; si no, sale de la
    // MISMA regla que el resto de la app (`clasesPorMesDelPlan`): en un plan
    // extendido `creditos` ya es por ciclo y en un plan base se reparte por la
    // duración. Un plan ilimitado no tiene número: se pinta "ilimitado".
    const clasesCalculadas = esIlimitado ? 0 : clasesPorMesDelPlan({
        creditos,
        periodo_meses: plan?.periodo_meses,
        duracion_dias: duracionDias,
        es_ilimitado: false,
    });
    return {
        id: primerValor(oferta?.id, oferta?.oferta_id) ?? null,
        alumnoId: primerValor(oferta?.alumno_id, oferta?.usuario_id, plan?.alumno_id) ?? null,
        // El plan del catálogo promo ES el objeto: su propio `id` hace de plan_id.
        planId: primerValor(oferta?.plan_id, oferta?.planId, plan?.id, oferta?.id) ?? null,
        nombrePlan: String(primerValor(
            oferta?.plan_nombre, oferta?.nombre_plan, plan?.nombre, oferta?.nombre,
        ) ?? 'Plan'),
        precioClp: aNumero(primerValor(
            oferta?.precio_clp, oferta?.precio, oferta?.precio_oferta_clp,
            plan?.precio_clp, oferta?.precio_promo_clp,
        )) ?? 0,
        esIlimitado,
        clasesPorMes: clasesExplicitas ?? (clasesCalculadas > 0 ? clasesCalculadas : null),
        duracionMeses: duracionMeses
            ?? (duracionDias !== null ? mesesDelPlan(duracionDias) : null),
        estado: estadoOferta(oferta),
        fecha: primerValor(
            oferta?.created_at, oferta?.fecha_oferta, oferta?.fecha_creacion,
            oferta?.fecha, oferta?.creada_en,
        ) ?? null,
    };
};

/** Lista normalizada; acepta `[]`, `{ofertas: []}` o `{items: []}`. */
export const normalizarOfertas = (respuesta) => {
    const lista = Array.isArray(respuesta)
        ? respuesta
        : (respuesta?.ofertas || respuesta?.items || respuesta?.resultados || []);
    return (Array.isArray(lista) ? lista : []).map(normalizarOferta);
};

/** Las pendientes primero y, dentro de cada grupo, la más nueva arriba. */
export const ordenarOfertas = (ofertas) => {
    const lista = Array.isArray(ofertas) ? [...ofertas] : [];
    const peso = (o) => (ofertaPendiente(o) ? 0 : 1);
    return lista.sort((a, b) => {
        const porEstado = peso(a) - peso(b);
        if (porEstado !== 0) return porEstado;
        return new Date(b.fecha || 0).getTime() - new Date(a.fecha || 0).getTime();
    });
};

/**
 * Orden de la LISTA de planes promo de la hoja "Ofrecer promo" (ficha admin):
 *   1. los planes con clases (no ilimitados), de menor a mayor cantidad
 *      (5, 8, 10, 12, 16...);
 *   2. los ilimitados (Full);
 *   3. los que no traen clases informadas (`clasesPorMes` null).
 * Dentro de cada grupo se desempata por precio ascendente y, si siguen
 * empatados, por `nombrePlan` (`localeCompare('es')`).
 *
 * Es OTRO orden que `ordenarOfertas` (ese es el de las ofertas ya hechas:
 * pendientes primero y la más nueva arriba). Acá sólo se ordena la lista que se
 * ofrece en la hoja: no decide precios, clases ni si el plan existe.
 *
 * Puro: NO muta el arreglo recibido (copia con `[...planes]`). `[]`, null y
 * undefined devuelven [].
 */
export const ordenarPlanesPromo = (planes) => {
    const lista = Array.isArray(planes) ? [...planes] : [];
    // Cantidad de clases para ordenar: sólo un número > 0 y no ilimitado; si no, null.
    const clases = (plan) => {
        if (plan?.esIlimitado) return null;
        const n = aNumero(plan?.clasesPorMes);
        return n !== null && n > 0 ? n : null;
    };
    // 0 = con clases, 1 = ilimitado (Full), 2 = sin clases informadas.
    const grupo = (plan) => {
        if (plan?.esIlimitado) return 1;
        return clases(plan) === null ? 2 : 0;
    };
    const precio = (plan) => aNumero(
        primerValor(plan?.precioClp, plan?.precio, plan?.precio_clp),
    ) ?? 0;
    return lista.sort((a, b) => {
        const porGrupo = grupo(a) - grupo(b);
        if (porGrupo !== 0) return porGrupo;
        const porClases = (clases(a) ?? 0) - (clases(b) ?? 0);
        if (porClases !== 0) return porClases;
        const porPrecio = precio(a) - precio(b);
        if (porPrecio !== 0) return porPrecio;
        return String(a?.nombrePlan || '').localeCompare(String(b?.nombrePlan || ''), 'es');
    });
};

/** Texto de "Clases por mes": el número o la palabra "ilimitado". */
export const textoClasesOferta = (oferta) => {
    if (oferta?.esIlimitado) return 'ilimitado';
    const clases = aNumero(oferta?.clasesPorMes);
    if (clases === null || clases <= 0) return '—';
    return String(clases);
};

/** Texto de la duración: "1 mes" / "3 meses" (o "—" si el backend no la manda). */
export const textoDuracionOferta = (oferta) => {
    const meses = aNumero(oferta?.duracionMeses);
    if (meses === null || meses <= 0) return '—';
    const redondeado = Math.max(1, Math.round(meses));
    return `${redondeado} ${redondeado === 1 ? 'mes' : 'meses'}`;
};

/** Precio con formato chileno ($48.000). */
export const textoPrecioOferta = (oferta) => formatCLP(oferta?.precioClp);

/**
 * Clases por mes de la FILA COMPACTA de la hoja "Ofrecer promo": "5 clases por
 * mes" y, en un plan ilimitado, sólo "Full" (ahí no tiene sentido "ilimitado
 * clases por mes"). Vacío si el plan no trae clases.
 */
export const textoClasesPromo = (oferta) => {
    if (oferta?.esIlimitado) return 'Full';
    const clases = aNumero(oferta?.clasesPorMes);
    if (clases === null || clases <= 0) return '';
    return `${clases} ${clases === 1 ? 'clase' : 'clases'} por mes`;
};

/**
 * Título de la fila de un plan promo: "Promo 3x2 · 5 clases por mes" (o
 * "Promo 3x2 · Full" si es ilimitado). El nombre sale SIEMPRE del plan.
 */
export const textoFilaPlanPromo = (oferta) => {
    const nombre = String(oferta?.nombrePlan || 'Plan');
    const clases = textoClasesPromo(oferta);
    return clases ? `${nombre} · ${clases}` : nombre;
};

/**
 * Duración en una palabra para la fila: 3 meses es "Trimestral"; cualquier otra
 * duración se muestra como "N meses" (o "1 mes"). Vacío si no viene duración.
 */
export const textoPeriodoPromo = (oferta) => {
    const meses = aNumero(oferta?.duracionMeses);
    if (meses === null || meses <= 0) return '';
    const redondeado = Math.max(1, Math.round(meses));
    if (redondeado === 3) return 'Trimestral';
    return `${redondeado} ${redondeado === 1 ? 'mes' : 'meses'}`;
};

/** Fecha de la oferta (dd-mm-aaaa) o "—". */
export const textoFechaOferta = (oferta) => {
    if (!oferta?.fecha) return '—';
    const d = new Date(oferta.fecha);
    if (Number.isNaN(d.getTime())) return '—';
    return d.toLocaleDateString('es-CL', { day: '2-digit', month: '2-digit', year: 'numeric' });
};

/** Confirmación explícita del admin antes de crear la oferta. */
export const textoConfirmarOferta = (nombrePlan, nombreAlumno) =>
    `Ofrecer ${nombrePlan} a ${nombreAlumno}`;

/** Confirmación explícita antes de anular: el alumno pierde el aviso. */
export const TEXTO_CONFIRMAR_ANULACION = 'Se quitará el aviso al alumno';

/** Mensaje del backend (400/409) tal cual, o el texto por defecto. */
export const mensajeError = (err, porDefecto) => {
    const detalle = err?.response?.data?.detail;
    if (typeof detalle === 'string' && detalle.trim()) return detalle;
    if (detalle && typeof detalle === 'object' && typeof detalle.mensaje === 'string') {
        return detalle.mensaje;
    }
    return porDefecto;
};
