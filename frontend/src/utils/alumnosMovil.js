/**
 * alumnosMovil — reglas PURAS de las tarjetas del padrón de alumnos en el teléfono
 * (<768px).
 *
 * POR QUÉ EXISTE: la tabla de 8 columnas no entra en un móvil (scroll horizontal y cada
 * alumno ocupaba media pantalla). Acá viven las dos reglas de esa vista (A5.2), para que
 * el JSX y los tests no repitan literales:
 *
 *  1. UNA sola tarjeta abierta a la vez (`alternarTarjeta`): abrir otra cierra la
 *     anterior y volver a tocar la abierta la cierra. Es la misma regla del panel de
 *     Fidelización móvil (`utils/fidelizacionMovil.js`), por la misma razón: con cientos
 *     de alumnos, dos paneles abiertos a la vez hacen perder el hilo de a quién se mira.
 *  2. La fila CERRADA muestra sólo lo que decide (nombre, estado, plan y créditos). El
 *     resto —el contacto y las 5 acciones— NO se pierde: se calcula de los MISMOS datos
 *     del alumno cuando la tarjeta se abre (`detalleTarjeta`), sin estado propio que
 *     pueda quedar viejo ni copia mutada.
 *
 * Nada de esto decide datos: el estado, el plan y los créditos salen de `utils/alumnos`
 * (la fuente única que ya usaba la tabla), así que el teléfono no puede decir algo
 * distinto del escritorio. Todo es puro (sin React ni fetch): `npm run test:alumnos-movil`.
 */
import {
    badgeEstadoTabla, estadoDe, fechaVenceTexto, nombrePlan,
    suscripcionDeAlumno, suscripcionVigenteHoy,
} from './alumnos.js';
import { fmtFechaChile, hoyChileStr, toChileFechaStr } from './fecha.js';

/** Lo que se muestra cuando la fila no tiene suscripción (igual que la tabla). */
export const SIN_PLAN = 'Sin plan';
/** Hueco de un dato faltante: nunca se deja en blanco (una fila vacía se ve rota). */
export const SIN_DATO = '—';
/** Cupo de un plan ilimitado: el MISMO rótulo de la columna "Créditos". */
export const CREDITOS_ILIMITADOS = '∞';

/**
 * La regla del acordeón. Devuelve el id que debe quedar abierto:
 *  · el id tocado si estaba cerrada o si la abierta era OTRA (cierra la anterior),
 *  · `null` si se tocó la que ya estaba abierta (toggle).
 * Compara como texto para no depender de si el id llega como número o string.
 */
export const alternarTarjeta = (abierta, id) => (
    abierta != null && String(abierta) === String(id) ? null : id
);

/** ¿Esta tarjeta es la (única) abierta? */
export const estaAbierta = (abierta, id) => (
    abierta != null && String(abierta) === String(id)
);

/**
 * Rótulo de los créditos de una suscripción: sin suscripción `—`, cupo NULL (o ausente)
 * `∞` y cupo real el número tal cual (el 0 incluido).
 *
 * OJO: reproduce A PROPÓSITO la regla de la celda "Créditos" de la tabla de escritorio,
 * que NO usa `utils/rotuloCreditos` (ese devolvería `—` para el cupo NULL de un plan que
 * no es ilimitado). Las dos vistas del padrón tienen que seguir diciendo lo mismo, y
 * alinear el padrón con `rotuloCreditos` es un cambio de comportamiento que se decide en
 * sesión aparte porque toca el escritorio.
 */
export const creditosResumen = (suscripcion) => {
    if (!suscripcion) return { hay: false, ilimitado: false, texto: SIN_DATO };
    const valor = suscripcion.creditos_disponibles;
    if (valor === null || valor === undefined) {
        return { hay: true, ilimitado: true, texto: CREDITOS_ILIMITADOS };
    }
    return { hay: true, ilimitado: false, texto: String(valor) };
};

/** Fecha de registro en horario CHILENO (el mismo `fmtFecha` de la tabla). */
export const fechaRegistroTexto = (createdAt) => fmtFechaChile(createdAt) || SIN_DATO;

/**
 * Instante de una fecha de vencimiento con la MISMA normalización de `fechaVenceTexto`:
 * una fecha sola (`YYYY-MM-DD`) se ancla a mediodía UTC para que la zona horaria no la
 * corra un día. Devuelve `null` si no es legible.
 */
const instanteDeVencimiento = (fechaExpiracion) => {
    if (!fechaExpiracion) return null;
    let fecha;
    if (fechaExpiracion instanceof Date) {
        fecha = fechaExpiracion;
    } else {
        const texto = String(fechaExpiracion);
        fecha = texto.length === 10 ? new Date(`${texto}T12:00:00Z`) : new Date(fechaExpiracion);
    }
    return isNaN(fecha.getTime()) ? null : fecha;
};

/** Día chileno (`YYYY-MM-DD`) de una fecha de vencimiento, o `''` si no es legible. */
const diaChileDeVencimiento = (fechaExpiracion) => {
    const fecha = instanteDeVencimiento(fechaExpiracion);
    return fecha ? toChileFechaStr(fecha) : '';
};

/** Diferencia en días de calendario entre dos días `YYYY-MM-DD` (sin zona ni DST). */
const diasEntre = (desde, hasta) => {
    const [a1, m1, d1] = desde.split('-').map(Number);
    const [a2, m2, d2] = hasta.split('-').map(Number);
    return Math.round((Date.UTC(a2, m2 - 1, d2) - Date.UTC(a1, m1 - 1, d1)) / 86400000);
};

/**
 * Línea de vencimiento de la tarjeta móvil. Reutiliza la MISMA regla de vigencia y el
 * MISMO formateador de la columna "Vence" del escritorio (`suscripcionVigenteHoy` y
 * `fechaVenceTexto`): el día de vencimiento vale completo en Chile, así que "Vence hoy"
 * sigue vigente y "Venció" recién aparece desde el día siguiente.
 *
 *   plan vigente (más de 3 días) -> { tono: 'normal', texto: 'Vence 25-12-2026' }
 *   vence hoy / en 1 a 3 días     -> { tono: 'aviso',  texto: 'Vence hoy' | 'Vence en N días' }
 *   plan ya vencido               -> { tono: 'aviso',  texto: 'Venció 20-12-2026' }
 *   sin suscripción               -> { hay: false, texto: null, tono: null }
 */
export const vencimientoDe = (suscripcion) => {
    const sinVencimiento = { hay: false, texto: null, tono: null };
    if (!suscripcion || !suscripcion.fecha_expiracion) return sinVencimiento;
    const diaVence = diaChileDeVencimiento(suscripcion.fecha_expiracion);
    const fecha = fechaVenceTexto(suscripcion.fecha_expiracion);
    if (!diaVence || fecha === '-') return sinVencimiento;
    const hoy = hoyChileStr();
    const dias = diasEntre(hoy, diaVence);
    if (suscripcionVigenteHoy(instanteDeVencimiento(suscripcion.fecha_expiracion))) {
        if (dias === 0) return { hay: true, texto: 'Vence hoy', tono: 'aviso' };
        if (dias >= 1 && dias <= 3) {
            return {
                hay: true,
                texto: `Vence en ${dias} ${dias === 1 ? 'día' : 'días'}`,
                tono: 'aviso',
            };
        }
        return { hay: true, texto: `Vence ${fecha}`, tono: 'normal' };
    }
    return { hay: true, texto: `Venció ${fecha}`, tono: 'aviso' };
};

/**
 * La fila CERRADA: nombre, estado, plan, créditos y vencimiento de la suscripción del
 * alumno en `suscripciones` (activas + históricas ya combinadas por
 * `suscripcionesParaMostrar`, la misma lista que usa la tabla de escritorio).
 *
 * El badge usa `badgeEstadoTabla`: la MISMA regla del escritorio y del chip "Vencidos"
 * ("plan vencido" en ámbar si la cuenta está activa pero el plan venció; una baja
 * programada conserva su prioridad).
 */
export const resumenTarjeta = ({ alumno, suscripciones = [], planes = [] } = {}) => {
    const sus = suscripcionDeAlumno(suscripciones, alumno?.id);
    return {
        nombre: alumno?.nombre || `Alumno #${alumno?.id ?? ''}`,
        estado: { key: estadoDe(alumno), ...badgeEstadoTabla(alumno) },
        plan: { hay: Boolean(sus), texto: sus ? nombrePlan(planes, sus.plan_id) : SIN_PLAN },
        creditos: creditosResumen(sus),
        vence: vencimientoDe(sus),
    };
};

/**
 * Lo que aparece al ABRIR la tarjeta: el contacto de la fila de escritorio (Correo,
 * Teléfono y Fecha Registro). Las 5 acciones no están acá: siguen viviendo en
 * `pages/admin/Alumnos.jsx` y el componente las avisa por callback.
 *
 * Un dato que falta se muestra como `—` y no en blanco: en el teléfono una fila vacía se
 * ve rota (el escritorio deja la celda en blanco y NO se toca).
 */
export const detalleTarjeta = (alumno) => ({
    correo: alumno?.correo || SIN_DATO,
    telefono: alumno?.telefono || SIN_DATO,
    registro: fechaRegistroTexto(alumno?.created_at),
});
