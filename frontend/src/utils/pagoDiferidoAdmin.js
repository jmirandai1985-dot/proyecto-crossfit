/**
 * Presentación de "PAGOS DIFERIDOS" en el panel del ADMIN (tarjeta del inicio,
 * lista y modal del comprobante).
 *
 * POR QUÉ EXISTE: la tarjeta, la lista del escritorio, las tarjetas del celular
 * y el modal dicen lo mismo, y esa decisión (qué texto, qué color, qué filas
 * llevan botón) tiene que poder probarse SIN navegador. Todo lo que decide "qué
 * se ve" vive acá; el JSX sólo pinta lo que esta util devuelve.
 *
 * Fuente de los datos:
 *   GET /api/v1/pagos-diferidos -> [{ id, alumno_id, alumno_nombre, plan_nombre,
 *        monto_clp, fecha_pago ('YYYY-MM-DD'), estado ('pendiente' | 'en_revision'),
 *        estado_fecha ('antes' | 'hoy' | 'vencido'), dias_vencido,
 *        tiene_comprobante }]
 *   GET /api/v1/pagos-diferidos/resumen -> { cantidad, total_clp, vencidos, vence_hoy }
 * El `estado_fecha` y `dias_vencido` los CALCULA el backend con el día de Chile:
 * acá no se compara contra el reloj del navegador. Los días que FALTAN (cuando
 * todavía no vence) sí se cuentan acá, contra el `hoyISO` que pasa el panel
 * (`hoyChileStr()`), porque el backend no los manda.
 */
import { ESTADO_EN_REVISION, fechaLarga, montoCLP } from './pagoDiferido.js';
import { diferenciaDias } from './calendarioPagoDiferido.js';

// Textos de la tarjeta, la lista y el modal.
export const TITULO_TARJETA = 'Pagos diferidos';
export const TEXTO_EN_REVISION = 'Comprobante por revisar';
export const TEXTO_VER_COMPROBANTE = 'Ver comprobante';
export const AVISO_REVISAR =
    'Revisa que el monto y la fecha coincidan con tu cuenta antes de aprobar.';
export const TITULO_MODAL = 'Comprobante de pago diferido';
export const TEXTO_RECHAZO =
    'El alumno verá el motivo en su panel y podrá subir otro comprobante o pagar con tarjeta.';

/** "1 alumno" / "3 alumnos". */
export function textoAlumnos(cantidad) {
    const n = Number(cantidad) || 0;
    return n === 1 ? '1 alumno' : `${n} alumnos`;
}

/** "1 vencido" / "3 vencidos" (vacío si no hay ninguno). */
export function textoVencidos(vencidos) {
    const n = Number(vencidos) || 0;
    if (n <= 0) return '';
    return n === 1 ? '1 vencido' : `${n} vencidos`;
}

/**
 * "1 pago diferido vence hoy" / "3 pagos diferidos vencen hoy" (vacío si no
 * hay ninguno). Es el aviso ámbar de "Requiere atención": la deuda se cobra HOY
 * (día de Chile), todavía no está vencida.
 */
export function textoVencenHoy(venceHoy) {
    const n = Number(venceHoy) || 0;
    if (n <= 0) return '';
    return n === 1 ? '1 pago diferido vence hoy' : `${n} pagos diferidos vencen hoy`;
}

/** "1 pago diferido vencido" / "3 pagos diferidos vencidos" (vacío si no hay). */
export function textoPagosVencidos(vencidos) {
    const n = Number(vencidos) || 0;
    if (n <= 0) return '';
    return n === 1 ? '1 pago diferido vencido' : `${n} pagos diferidos vencidos`;
}

/**
 * Lo que muestra la TARJETA "Pagos diferidos" del inicio del admin.
 *
 * `visible: false` cuando no hay ninguna deuda abierta (cantidad 0): la tarjeta
 * no se dibuja (no es un 0 falso de "no entró plata").
 *
 * `requiereAtencion`: la fila de "Requiere atención" sale si hay vencidos O si
 * hay deudas que vencen HOY (`vence_hoy`, día de Chile). Los textos de esa fila
 * son `textoVenceHoy` (aviso) y `textoPagosVencidos` (rojo); `textoVencidos`
 * se conserva para el subtítulo corto de la tarjeta ("1 vencido").
 */
export function resumenTarjeta(resumen) {
    const cantidad = Number(resumen?.cantidad) || 0;
    const vencidos = Number(resumen?.vencidos) || 0;
    const venceHoy = Number(resumen?.vence_hoy) || 0;
    const total = montoCLP(resumen?.total_clp ?? 0);
    return {
        visible: cantidad > 0,
        cantidad,
        vencidos,
        venceHoy,
        total,
        alumnos: textoAlumnos(cantidad),
        textoVencidos: textoVencidos(vencidos),
        textoVenceHoy: textoVencenHoy(venceHoy),
        textoPagosVencidos: textoPagosVencidos(vencidos),
        requiereAtencion: venceHoy > 0 || vencidos > 0,
    };
}

/**
 * UNA fila de la lista: `{ id, alumno, plan, monto, fecha, plazo, tono,
 * enRevision, etiquetaRevision, verComprobante }`.
 *
 *   · `fecha`  -> "Paga el 7 de enero de 2027";
 *   · `plazo`  -> "Vencido hace 3 días" (tono 'vencida', rojo) o
 *                 "Faltan 12 días" / "Vence hoy" (tono 'normal', gris);
 *   · `verComprobante` -> SÓLO en las filas `en_revision` (y con comprobante).
 *     Las demás filas NO llevan botón: no hay nada que revisar todavía.
 */
export function filaPagoDiferido(deuda, hoyISO) {
    const estado = String(deuda?.estado || '').trim().toLowerCase();
    const enRevision = estado === ESTADO_EN_REVISION;
    const diasVencido = Number(deuda?.dias_vencido) || 0;
    const faltan = diferenciaDias(deuda?.fecha_pago, hoyISO);

    let plazo = '';
    let tono = 'normal';
    if (deuda?.estado_fecha === 'vencido') {
        tono = 'vencida';
        plazo = diasVencido > 0
            ? `Vencido hace ${diasVencido} ${diasVencido === 1 ? 'día' : 'días'}`
            : 'Vencido';
    } else if (deuda?.estado_fecha === 'hoy') {
        plazo = 'Vence hoy';
    } else if (faltan !== null && faltan > 0) {
        plazo = faltan === 1 ? 'Falta 1 día' : `Faltan ${faltan} días`;
    }

    return {
        id: deuda?.id ?? null,
        alumno: String(deuda?.alumno_nombre || 'Alumno'),
        plan: String(deuda?.plan_nombre || 'Plan'),
        monto: montoCLP(deuda?.monto_clp),
        fecha: deuda?.fecha_pago ? `Paga el ${fechaLarga(deuda.fecha_pago)}` : 'Sin fecha de pago',
        plazo,
        tono,
        enRevision,
        etiquetaRevision: enRevision ? TEXTO_EN_REVISION : '',
        verComprobante: enRevision && deuda?.tiene_comprobante === true,
    };
}

/** Todas las filas listas para pintar (con el mismo `hoyISO`). */
export function filasPagoDiferido(lista, hoyISO) {
    return ordenarDeudas(lista).map((deuda) => filaPagoDiferido(deuda, hoyISO));
}

/**
 * Orden de la lista: VENCIDAS PRIMERO. Dentro de cada grupo, la fecha de pago
 * más antigua primero (las vencidas hace más tiempo arriba, y las próximas a
 * vencer antes que las lejanas) y, a igual fecha, por nombre del alumno.
 *
 * El backend ya entrega las filas ordenadas; se re-ordena igual acá para que la
 * lista del escritorio y la del celular no dependan de eso.
 */
export function ordenarDeudas(lista) {
    const filas = Array.isArray(lista) ? [...lista] : [];
    return filas.sort((a, b) => {
        const vencidaA = a?.estado_fecha === 'vencido' ? 0 : 1;
        const vencidaB = b?.estado_fecha === 'vencido' ? 0 : 1;
        if (vencidaA !== vencidaB) return vencidaA - vencidaB;
        const fechaA = String(a?.fecha_pago || '');
        const fechaB = String(b?.fecha_pago || '');
        if (fechaA !== fechaB) return fechaA < fechaB ? -1 : 1;
        return String(a?.alumno_nombre || '').localeCompare(
            String(b?.alumno_nombre || ''), 'es',
        );
    });
}

// ── Marca del plan diferido DENTRO de los datos del plan (ficha del alumno) ──
// Chip de la pestaña Planes (junto a "Vigente") y estado del detalle.
export const TEXTO_CHIP_DIFERIDO = 'Plan diferido';
export const TEXTO_ESTADO_PENDIENTE = 'Pago pendiente';

/** "Paga el 5 de enero" -> "paga el 5 de enero" (para ir dentro de una frase). */
const enMinuscula = (texto) => (texto
    ? texto.charAt(0).toLowerCase() + texto.slice(1)
    : '');

/**
 * Marca del plan diferido sobre la SUSCRIPCIÓN que debe ese plan, para las tres
 * vistas de la ficha del alumno:
 *
 *   · Resumen (recuadro de la membresía activa): `resumen` + `plazo`;
 *   · pestaña Planes (fila de esa suscripción): `chip` + `estado` + `plazo`;
 *   · pestaña Membresías (detalle de esa suscripción): `estado` + `revision`.
 *
 * `null` cuando no hay deuda O cuando la deuda no está vinculada a una
 * suscripción (`suscripcion_id`): en ese caso la ficha no marca nada extra y el
 * aviso sigue siendo sólo la franja de arriba.
 *
 * Reutiliza `filaPagoDiferido` (mismos `monto`, `fecha` y `plazo` que la franja
 * y la lista): acá sólo se arman las frases, no se recalculan fechas ni montos.
 */
export function marcaPlanDiferido(deuda, hoyISO) {
    if (!deuda) return null;
    const suscripcionId = deuda.suscripcion_id;
    if (suscripcionId === null || suscripcionId === undefined || suscripcionId === '') {
        return null;
    }
    const fila = filaPagoDiferido(deuda, hoyISO);
    const pago = enMinuscula(fila.fecha);   // "paga el 5 de enero de 2027"
    return {
        id: fila.id,
        suscripcionId,
        tono: fila.tono,
        vencida: fila.tono === 'vencida',
        enRevision: fila.enRevision,
        monto: fila.monto,
        plazo: fila.plazo,
        chip: TEXTO_CHIP_DIFERIDO,
        revision: fila.etiquetaRevision,
        // "Plan diferido: paga el 5 de enero de 2027, $64.000" (Resumen)
        resumen: `${TEXTO_CHIP_DIFERIDO}: ${pago}, ${fila.monto}`,
        // "Pago pendiente, paga el 5 de enero de 2027, $64.000" (Planes y Membresías)
        estado: `${TEXTO_ESTADO_PENDIENTE}, ${pago}, ${fila.monto}`,
    };
}

/** ¿La suscripción `suscripcionId` es la que debe el plan diferido? */
export function esSuscripcionDiferida(marca, suscripcionId) {
    if (!marca) return false;
    if (suscripcionId === null || suscripcionId === undefined || suscripcionId === '') {
        return false;
    }
    return String(marca.suscripcionId) === String(suscripcionId);
}

/** Datos del modal del comprobante (alumno, plan, monto y fecha acordada). */
export function datosComprobante(deuda) {
    return {
        alumno: String(deuda?.alumno_nombre || 'Alumno'),
        plan: String(deuda?.plan_nombre || 'Plan'),
        monto: montoCLP(deuda?.monto_clp),
        fechaPago: fechaLarga(deuda?.fecha_pago) || '—',
    };
}

/** URL del endpoint AUTENTICADO del comprobante (el voucher no es público). */
export function urlVoucherDiferido(deudaId, inline = true) {
    if (deudaId === null || deudaId === undefined || deudaId === '') return '';
    return `/api/v1/pagos-diferidos/${deudaId}/voucher${inline ? '?inline=1' : ''}`;
}

/** Nombre de archivo de respaldo al abrir/descargar el comprobante. */
export function nombreArchivoVoucher(deudaId) {
    return `comprobante_diferido_${deudaId ?? ''}`;
}
