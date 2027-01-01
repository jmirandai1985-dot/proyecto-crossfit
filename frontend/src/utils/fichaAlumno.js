/**
 * fichaAlumno — reglas PURAS de la ficha con pestañas del admin (FUENTE ÚNICA).
 *
 * Por qué existe: la pestaña "Planes" de la ficha etiqueta cada suscripción del
 * historial como "Vigente", "Programado" o "Finalizado", y la de Membresías
 * repite el rótulo en la columna "Cuenta como vigente". Esa regla es pura (sin
 * React ni red) y vive acá para poder probarla aislado, igual que
 * `utils/alumnos.js`.
 *
 * OJO: esto es SÓLO el rótulo de la ficha. La definición de "vigente" que usan
 * el Dashboard, el MRR y "alumnos activos" es la del backend y NO se toca desde
 * acá.
 *
 * Las fechas se comparan por DÍA CHILENO (reusa `utils/fecha.js`), mismo
 * criterio que el resto del panel: el día de vencimiento vale COMPLETO.
 */
import { fmtFechaChile, hoyChileStr, toChileFechaStr } from './fecha.js';
import { planEsIlimitado } from './alumnos.js';
// Formato de la fecha de vigencia del convenio informativo (una sola regla).
import { formatearFechaVigencia } from './lineaDescuento.js';

/**
 * ¿La suscripción está vigente HOY? `hoyStr` se inyecta (default: Chile) para
 * poder probar sin depender del reloj. Una fecha nula no acota ese borde.
 *
 * Se conserva por compatibilidad: la ficha ya no arma sus rótulos con esta
 * función sino con `estadoPlanFicha` (que además distingue "Programado").
 */
export function esSuscripcionVigente(s, hoyStr = hoyChileStr()) {
    if (!s) return false;
    if (String(s.estado || '').toLowerCase() !== 'activo') return false;

    const desde = s.fecha_inicio ? toChileFechaStr(s.fecha_inicio) : null;
    const hasta = s.fecha_expiracion ? toChileFechaStr(s.fecha_expiracion) : null;
    if (desde && desde > hoyStr) return false;
    if (hasta && hasta < hoyStr) return false;
    return true;
}

// ── Estado de un plan en la ficha: Programado / Vigente / Finalizado ─────────
// Códigos que devuelve `estadoPlanFicha`. Los tres primeros son los rótulos de
// siempre + el nuevo; los otros tres son estados del enum que NO dan acceso.
export const ESTADO_PLAN_PROGRAMADO = 'programado';
export const ESTADO_PLAN_VIGENTE = 'vigente';
export const ESTADO_PLAN_FINALIZADO = 'finalizado';
export const ESTADO_PLAN_PENDIENTE = 'pendiente';
export const ESTADO_PLAN_RECHAZADO = 'rechazado';
export const ESTADO_PLAN_INACTIVA = 'inactiva';
export const ESTADO_PLAN_ANULADA = 'anulada';

// Estados del enum `estado_suscripcion` que NO dan acceso (mismo criterio que
// `shared/estados.py`: `pendiente`/`rechazado` nunca existieron, `inactiva` es
// la baja del box y `anulada` la anulación del plan —migración 110—).
// `activo` y `vencido` sí dejan pasar: el acceso lo decide la fecha de
// vencimiento (el día de vencimiento vale completo).
const ESTADOS_PLAN_SIN_ACCESO = {
    pendiente: ESTADO_PLAN_PENDIENTE,
    rechazado: ESTADO_PLAN_RECHAZADO,
    inactiva: ESTADO_PLAN_INACTIVA,
    anulada: ESTADO_PLAN_ANULADA,
};

/**
 * ¿La suscripción está ANULADA? (anulación del plan desde la ficha, migración
 * 110). Mira el estado y también `anulada_en` por robustez. Una anulada es
 * definitiva: no se edita, no da acceso y no cuenta como plan vigente/en cola.
 */
export function esSuscripcionAnulada(s) {
    if (!s) return false;
    const estado = String(s.estado ?? '').toLowerCase();
    return estado === 'anulada' || Boolean(s.anulada_en);
}

/**
 * ¿El plan contratado ya no tiene clases? SÓLO cuenta cuando el cupo es FINITO:
 * `creditos_totales` con valor y el plan no ilimitado (`es_ilimitado`, o
 * `creditos` NULL en el catálogo). Un plan ilimitado o con créditos nulos se
 * cierra únicamente por fecha. Sin `creditos_disponibles` informado no se
 * asume agotado (no se cierra un plan por un dato que falta).
 */
export function creditosAgotados(s, plan = null) {
    if (!s) return false;
    if (plan && planEsIlimitado(plan)) return false;
    const totales = s.creditos_totales;
    if (totales === null || totales === undefined) return false;
    const disponibles = s.creditos_disponibles;
    if (disponibles === null || disponibles === undefined) return false;
    return Number(disponibles) <= 0;
}

/**
 * ¿Quedan recargas mensuales por aplicar? En los planes extendidos
 * (`creditos_totales`, `proxima_recarga` y `recargas_pendientes` con valor) el
 * saldo se repone cada 30 días: un plan con el saldo en 0 pero recargas
 * pendientes NO está cerrado, todavía le queda cupo por recibir.
 */
export function tieneRecargasPendientes(s) {
    if (!s) return false;
    return (Number(s.recargas_pendientes) || 0) > 0;
}

/**
 * ¿El plan está CERRADO en la ficha? (decide si se ofrece el botón "Editar" de
 * la pestaña Planes y si se rotula "Finalizado").
 *
 * Cerrado = la `fecha_expiracion` (día Chile) ya pasó, O las clases
 * contratadas se agotaron. Las clases agotadas cuentan sólo con créditos
 * finitos y SIN recargas pendientes (ver `creditosAgotados` /
 * `tieneRecargasPendientes`). Un plan Programado (todavía no parte) NO está
 * cerrado: se puede editar. Sin suscripción no hay nada editable (cerrado).
 */
export function planCerradoFicha(s, hoyStr = hoyChileStr(), plan = null) {
    if (!s) return true;
    // Una ANULADA es definitiva: no se edita ni se reabre (siempre "cerrada").
    if (esSuscripcionAnulada(s)) return true;
    const desde = s.fecha_inicio ? toChileFechaStr(s.fecha_inicio) : null;
    const hasta = s.fecha_expiracion ? toChileFechaStr(s.fecha_expiracion) : null;
    if (hasta && hasta < hoyStr) return true;
    if (desde && desde > hoyStr) return false;
    if (!creditosAgotados(s, plan)) return false;
    if (tieneRecargasPendientes(s)) return false;
    return true;
}

/**
 * Clasificación ÚNICA de una suscripción para la ficha del alumno.
 *
 * Devuelve un código:
 *   · `programado` — estado que da acceso y `fecha_inicio` (día Chile) > hoy:
 *     el plan todavía no parte (antes se rotulaba "Finalizado").
 *   · `vigente`    — estado que da acceso, hoy dentro de [inicio, expiración]
 *     (ambos bordes inclusivos) y no está cerrado por clases agotadas.
 *   · `finalizado` — `fecha_expiracion` ya pasó, o está cerrado (clases
 *     agotadas, ver `planCerradoFicha`), o el estado no da acceso por una vía
 *     desconocida.
 *   · `pendiente` | `rechazado` | `inactiva` | `anulada` — estados del enum que
 *     NO dan acceso: nunca se rotulan "Vigente" ni "Programado".
 *
 * `plan` (OPCIONAL) es la fila del catálogo (`GET /planes`): sirve para saber
 * si el plan es ilimitado. Sin catálogo decide `creditos_totales`.
 */
export function estadoPlanFicha(s, hoyStr = hoyChileStr(), plan = null) {
    if (!s) return ESTADO_PLAN_FINALIZADO;
    const estado = String(s.estado || '').toLowerCase();
    if (ESTADOS_PLAN_SIN_ACCESO[estado]) return ESTADOS_PLAN_SIN_ACCESO[estado];
    if (estado !== 'activo' && estado !== 'vencido') return ESTADO_PLAN_FINALIZADO;

    const desde = s.fecha_inicio ? toChileFechaStr(s.fecha_inicio) : null;
    const hasta = s.fecha_expiracion ? toChileFechaStr(s.fecha_expiracion) : null;
    if (desde && desde > hoyStr) return ESTADO_PLAN_PROGRAMADO;
    if (hasta && hasta < hoyStr) return ESTADO_PLAN_FINALIZADO;
    if (planCerradoFicha(s, hoyStr, plan)) return ESTADO_PLAN_FINALIZADO;
    return ESTADO_PLAN_VIGENTE;
}

// Rótulo visible y color de cada código (el chip de Planes y el texto de
// Membresías salen de acá: una sola definición).
const ETIQUETAS_ESTADO_PLAN = {
    [ESTADO_PLAN_PROGRAMADO]: { texto: 'Programado', clase: 'bg-sky-500/15 text-sky-300' },
    [ESTADO_PLAN_VIGENTE]: { texto: 'Vigente', clase: 'bg-emerald-500/15 text-emerald-300' },
    [ESTADO_PLAN_FINALIZADO]: { texto: 'Finalizado', clase: 'bg-zinc-700 text-zinc-300' },
    [ESTADO_PLAN_PENDIENTE]: { texto: 'Pendiente', clase: 'bg-amber-500/15 text-amber-300' },
    [ESTADO_PLAN_RECHAZADO]: { texto: 'Rechazado', clase: 'bg-red-500/15 text-red-300' },
    [ESTADO_PLAN_INACTIVA]: { texto: 'Inactiva', clase: 'bg-red-500/15 text-red-300' },
    [ESTADO_PLAN_ANULADA]: { texto: 'Anulado', clase: 'bg-zinc-700 text-zinc-400' },
};

/** Texto y clase del chip de estado para un código de `estadoPlanFicha`. */
export function etiquetaEstadoPlanFicha(estado) {
    return ETIQUETAS_ESTADO_PLAN[estado] || ETIQUETAS_ESTADO_PLAN[ESTADO_PLAN_FINALIZADO];
}

/**
 * Línea "Parte el DD-MM-AAAA" (día Chile) de un plan Programado. Vacía si la
 * suscripción no trae `fecha_inicio` (no se inventa una fecha).
 */
export function textoParteEl(s) {
    const fecha = fmtFechaChile(s?.fecha_inicio);
    return fecha ? `Parte el ${fecha}` : '';
}

// ── Resumen de la ficha: aviso "Plan en cola" y recuadro "Beneficios vigentes" ─
// Reglas PURAS de presentación sobre lo que devuelve el Resumen del historial
// (`/alumnos/{id}/historial?seccion=resumen` → `datos.plan_en_cola` y
// `datos.beneficios_vigentes`). Los números y qué cuenta como vigente los decide
// el backend (mismas reglas que la pantalla Beneficios); acá sólo se arma el copy.
const MEDIO_PAGO_TEXTO = {
    mercadopago: 'Mercado Pago',
    voucher: 'transferencia',
    efectivo: 'efectivo',
};

/** Línea de detalle del aviso: activación, medio de pago y fecha de aprobación. */
export function detallePlanEnCola(plan) {
    if (!plan) return '';
    const partes = ['Se activa cuando termine el plan actual'];
    const medio = MEDIO_PAGO_TEXTO[String(plan.medio_pago || '').toLowerCase()];
    if (medio) partes.push(`Pago con ${medio}`);
    const fecha = fmtFechaChile(plan.fecha_aprobacion);
    if (fecha) partes.push(`Aprobado el ${fecha}`);
    return partes.join(' · ');
}

/** Qué es un beneficio de fidelización sin usar ("1 clase gratis", "20% de descuento..."). */
export function textoBeneficioFidelizacion(beneficio) {
    if (!beneficio) return '';
    const valor = Number(beneficio.valor) || 0;
    if (beneficio.unidad === 'pct') {
        return `${valor}% de descuento en el próximo plan`;
    }
    return `${valor} ${valor === 1 ? 'clase gratis' : 'clases gratis'}`;
}

/**
 * Filas del recuadro "Beneficios vigentes": sólo las categorías que aplican.
 * * Convenio: "17% de descuento" (usa `descuento_pct_mostrado`) y, si el backend
 *   manda `vigente_hasta`, el detalle "Vigente hasta el DD/MM/AAAA". Es SOLO
 *   INFORMATIVO: el backend ya no lo manda cuando el plan en curso venció y no
 *   cambia el precio de ninguna compra.
 * * Fidelización: cantidad de beneficios sin usar y qué son.
 * * Referidos: cantidad de descuentos disponibles.
 */
export function filasBeneficiosVigentes(beneficios) {
    const filas = [];
    if (!beneficios || typeof beneficios !== 'object') return filas;

    const convenio = beneficios.convenio;
    const pct = convenio?.descuento_pct_mostrado;
    if (convenio && pct !== null && pct !== undefined && pct !== '') {
        const hasta = formatearFechaVigencia(convenio.vigente_hasta);
        filas.push({
            clave: 'convenio',
            etiqueta: 'Convenio',
            valor: `${pct}% de descuento`,
            detalle: hasta ? `Vigente hasta el ${hasta}` : '',
        });
    }

    const fidelizacion = Array.isArray(beneficios.fidelizacion)
        ? beneficios.fidelizacion : [];
    if (fidelizacion.length > 0) {
        filas.push({
            clave: 'fidelizacion',
            etiqueta: 'Fidelización',
            valor: `${fidelizacion.length} ${fidelizacion.length === 1 ? 'beneficio sin usar' : 'beneficios sin usar'}`,
            detalle: fidelizacion.map(textoBeneficioFidelizacion).filter(Boolean).join(' · '),
        });
    }

    const referidos = Number(beneficios.referidos?.descuentos_disponibles) || 0;
    if (referidos > 0) {
        filas.push({
            clave: 'referidos',
            etiqueta: 'Referidos',
            valor: `${referidos} ${referidos === 1 ? 'descuento disponible' : 'descuentos disponibles'}`,
            detalle: '',
        });
    }
    return filas;
}

// ── "Creado por" de la ficha (pestaña Datos) ─────────────────────────────────
/**
 * Texto de la fila "Creado por": "<nombre> el <fecha corta>".
 *
 * SOLO cuando el backend expone `creado_por_nombre` (migración 109: lo recibe
 * únicamente el personal del box; al alumno le llega vacío). La fecha usa
 * `creado_en` si viene y, si no, la fecha de alta que ya trae la ficha
 * (`created_at`), formateada con el MISMO formateador de la ficha (se le pasa
 * `fmtFecha`). Sin nombre devuelve `null`: la fila NO se pinta (nada de
 * "Sin dato").
 */
export function textoCreadoPor(usuario, formatearFecha = fmtFechaChile) {
    const nombre = String(usuario?.creado_por_nombre || '').trim();
    if (!nombre) return null;
    const fecha = usuario?.creado_en || usuario?.created_at;
    const fechaCorta = fecha && formatearFecha ? formatearFecha(fecha) : '';
    if (!fechaCorta || fechaCorta === '—') return nombre;
    return `${nombre} el ${fechaCorta}`;
}
