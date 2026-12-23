/**
 * Presentación del PLAN DIFERIDO ("paga después") en el inicio del alumno.
 *
 * POR QUÉ EXISTE: la etiqueta del inicio, el panel inferior y el pop-up de aviso
 * dicen y muestran lo mismo, y esa decisión (qué texto, qué variante, si sale el
 * pop-up) tiene que poder probarse SIN navegador. Todo lo que decide "qué se ve"
 * vive acá; el JSX sólo pinta lo que esta util devuelve.
 *
 * Fuente de los datos: `GET /api/v1/pagos-diferidos/mio` -> `{ id, plan_nombre,
 * monto_clp, fecha_pago ('YYYY-MM-DD'), estado ('pendiente' | 'en_revision'),
 * estado_fecha ('antes' | 'hoy' | 'vencido'), dias_vencido, comentario_admin,
 * mostrar_aviso }`. El `estado_fecha` y `mostrar_aviso` los CALCULA el backend con
 * el día de Chile: acá no se inventa una fecha ni se compara con el reloj del
 * teléfono.
 */
import { fechaSolaAInstante } from './fecha.js';

// Estados de la deuda (tabla `pagos_diferidos`). Sólo los abiertos se dibujan.
export const ESTADO_PENDIENTE = 'pendiente';
export const ESTADO_EN_REVISION = 'en_revision';

// Variantes visuales de la etiqueta del inicio.
export const VARIANTE_QUIETA = 'quieta';     // naranja, sin animación
export const VARIANTE_VENCIDA = 'vencida';   // roja, con latido suave

export const TEXTO_ETIQUETA = 'Plan diferido';
export const TEXTO_EN_REVISION = 'Comprobante en revisión';

// Copy del panel inferior.
export const MENSAJE_EN_REVISION =
    'Recibimos tu comprobante. Lo estamos revisando y te avisamos apenas esté aprobado.';
export const NOTA_METODOS =
    'Con tarjeta el pago queda al día al instante. Con transferencia, lo revisamos y te avisamos.';

// Copy del pop-up de aviso (la misma línea de la manada en los dos casos).
export const NOTA_MANADA =
    'Eres parte de la manada Urban y aquí te vamos a apoyar siempre. Cuando puedas, lo dejamos al día.';

/** Monto en CLP chileno: 55000 -> "$55.000". */
export function montoCLP(monto) {
    const n = Number(monto);
    if (!Number.isFinite(n)) return '$0';
    return new Intl.NumberFormat('es-CL', {
        style: 'currency', currency: 'CLP', maximumFractionDigits: 0,
    }).format(n);
}

/**
 * Fecha larga en el calendario de Chile: '2027-01-07' -> "7 de enero de 2027".
 *
 * Una fecha SOLA ('YYYY-MM-DD') se ancla a mediodía UTC antes de leerla en
 * America/Santiago (misma regla que `utils/fecha.js`): sin eso, a las 00:00 UTC
 * en Chile todavía es el día anterior y el alumno leería una fecha corrida.
 */
export function fechaLarga(iso) {
    if (!iso) return '';
    const d = fechaSolaAInstante(String(iso).slice(0, 10));
    if (Number.isNaN(d.getTime())) return '';
    return new Intl.DateTimeFormat('es-CL', {
        timeZone: 'America/Santiago', day: 'numeric', month: 'long', year: 'numeric',
    }).format(d).replace(/,/g, '');
}

/** ¿Es una deuda todavía viva (pendiente o con el comprobante en revisión)? */
export function deudaAbierta(deuda) {
    const estado = String(deuda?.estado || '').trim().toLowerCase();
    return estado === ESTADO_PENDIENTE || estado === ESTADO_EN_REVISION;
}

/**
 * La etiqueta chica "Plan diferido" del inicio: `{ texto, variante, ariaLabel }`
 * o `null` si no corresponde dibujarla (sin deuda abierta, o ya pagada/anulada).
 *
 *   · `antes` / `hoy`  -> naranja y quieta;
 *   · `vencido`        -> roja, con latido suave (respeta prefers-reduced-motion);
 *   · `en_revision`    -> quieta y dice "Comprobante en revisión".
 */
export function etiquetaPagoDiferido(deuda) {
    if (!deudaAbierta(deuda)) return null;
    const estado = String(deuda.estado).toLowerCase();
    if (estado === ESTADO_EN_REVISION) {
        return {
            texto: TEXTO_EN_REVISION,
            variante: VARIANTE_QUIETA,
            ariaLabel: 'Plan diferido: comprobante en revisión',
        };
    }
    if (deuda.estado_fecha === 'vencido') {
        const dias = Number(deuda.dias_vencido) || 0;
        return {
            texto: TEXTO_ETIQUETA,
            variante: VARIANTE_VENCIDA,
            ariaLabel: dias > 0
                ? `Plan diferido: pago vencido hace ${dias} ${dias === 1 ? 'día' : 'días'}`
                : 'Plan diferido: pago vencido',
        };
    }
    if (deuda.estado_fecha === 'hoy') {
        return {
            texto: TEXTO_ETIQUETA,
            variante: VARIANTE_QUIETA,
            ariaLabel: 'Plan diferido: hoy es la fecha de pago',
        };
    }
    const fecha = fechaLarga(deuda.fecha_pago);
    return {
        texto: TEXTO_ETIQUETA,
        variante: VARIANTE_QUIETA,
        ariaLabel: fecha
            ? `Plan diferido: fecha de pago el ${fecha}`
            : 'Plan diferido: ver detalle',
    };
}

/** ¿Corresponde abrir el pop-up de aviso? (lo decide el backend, una vez al día) */
export function debeMostrarAviso(deuda) {
    return Boolean(deuda && deuda.mostrar_aviso === true);
}

/**
 * Texto del pop-up de aviso: `{ titulo, cuerpo, nota }`.
 *
 * El día de pago y ya vencida comparten tono y botones; cambia el cuerpo (el de
 * vencida nombra la fecha acordada).
 */
export function textoAviso(deuda, nombreCompleto) {
    const nombre = String(nombreCompleto || '').trim() || 'Atleta';
    const plan = deuda?.plan_nombre || 'tu plan';
    const monto = montoCLP(deuda?.monto_clp);
    const titulo = `Hola, ${nombre}`;
    const cuerpo = deuda?.estado_fecha === 'vencido'
        ? (`Tu plan ${plan} tenía fecha de pago el ${fechaLarga(deuda?.fecha_pago)}, `
            + `con un saldo de ${monto}. Sabemos que a veces el mes aprieta. Cuando `
            + 'puedas, lo dejamos al día, sin ningún costo adicional.')
        : (`Hoy es el día que acordamos para tu plan ${plan}, con un saldo de ${monto}. `
            + 'Sabemos que a veces el mes aprieta, y por eso existe el pago diferido, '
            + 'sin ningún costo adicional.');
    return { titulo, cuerpo, nota: NOTA_MANADA };
}

/** Línea del panel inferior: el plan y la fecha acordada. */
export function detallePanel(deuda) {
    const plan = deuda?.plan_nombre || 'tu plan';
    const fecha = fechaLarga(deuda?.fecha_pago);
    return `Tu plan ${plan}, que pediste pagar después. Fecha de pago: ${fecha || '—'}.`;
}

/**
 * Motivo del rechazo del comprobante, con tono cordial, o `''`.
 *
 * Sólo se muestra con la deuda `pendiente` y un `comentario_admin` cargado (el
 * admin lo pide al rechazar). Con el comprobante en revisión no se muestra: ya
 * hay un mensaje propio para ese estado.
 */
export function motivoRechazo(deuda) {
    if (!deudaAbierta(deuda)) return '';
    if (String(deuda.estado).toLowerCase() !== ESTADO_PENDIENTE) return '';
    const motivo = String(deuda.comentario_admin || '').trim();
    if (!motivo) return '';
    return `No pudimos aprobar tu comprobante: "${motivo}". Puedes volver a `
        + 'intentarlo con otro comprobante, o pagar con tarjeta.';
}

/** Saldo a pagar en grande (el mismo número que se cobra en el checkout). */
export function saldoPanel(deuda) {
    return montoCLP(deuda?.monto_clp);
}

// ── Aviso al intentar pedir/comprar OTRO plan con una deuda abierta ───────────
export const TITULO_BLOQUEO_PLAN = 'Un paso antes de tu próximo plan';

/**
 * Cuerpo del aviso cordial de "Solicitar plan" cuando el alumno debe un plan
 * diferido (el backend responde 409 `pago_diferido_pendiente`):
 * "Para tomar un plan nuevo, primero dejemos al día tu plan X ($N). Sigue
 * entrenando con total normalidad, tus clases no se tocan. Somos la manada Urban
 * y te vamos a apoyar siempre."
 *
 * Sin el nombre/monto (la consulta de la deuda todavía no llegó) el texto sigue
 * siendo cierto: no se inventan datos.
 */
export function textoBloqueoPlan(deuda) {
    const plan = deuda?.plan_nombre || 'diferido';
    const monto = deuda && deuda.monto_clp != null
        ? ` (${montoCLP(deuda.monto_clp)})` : '';
    return `Para tomar un plan nuevo, primero dejemos al día tu plan ${plan}${monto}. `
        + 'Sigue entrenando con total normalidad, tus clases no se tocan. '
        + 'Somos la manada Urban y te vamos a apoyar siempre.';
}
