/**
 * Reglas PURAS de "Anular plan" (pestaña Planes de la ficha del alumno).
 *
 * Espejo de `backend/app/services/anulacion_suscripcion.py`: motivos de la
 * lista fija, validación inline del motivo/texto, aviso de reservas futuras y
 * los textos de la tarjeta de una suscripción anulada. Se prueba aislado en
 * `scripts/test-anular-plan.mjs` (el repo no usa React Testing Library).
 */
import { formatCLP } from './formato.js';

// Los 4 motivos del modal, en el orden de la grilla de 2 columnas.
export const MOTIVOS_ANULACION = [
    { valor: 'plan_equivocado', etiqueta: 'Plan equivocado' },
    { valor: 'alumno_equivocado', etiqueta: 'Alumno equivocado' },
    { valor: 'fecha_equivocada', etiqueta: 'Fecha equivocada' },
    { valor: 'otro', etiqueta: 'Otro' },
];
export const MOTIVO_OTRO = 'otro';
const MOTIVOS_VALIDOS = new Set(MOTIVOS_ANULACION.map((m) => m.valor));

/**
 * Mensaje de validación inline del modal (`''` = se puede enviar).
 *  - sin motivo (o fuera de la lista) -> "Elige un motivo primero."
 *  - con "Otro" y texto vacío -> "Escribe el motivo."
 */
export function mensajeValidacionAnulacion(motivo, motivoTexto) {
    if (!motivo || !MOTIVOS_VALIDOS.has(motivo)) return 'Elige un motivo primero.';
    if (motivo === MOTIVO_OTRO && !String(motivoTexto || '').trim()) {
        return 'Escribe el motivo.';
    }
    return '';
}

/**
 * Cuerpo de `POST /suscripciones/{id}/anular`: con los motivos fijos el texto
 * libre se IGNORA (no se manda); con "Otro" va recortado.
 */
export function cuerpoAnulacion(motivo, motivoTexto) {
    const cuerpo = { motivo };
    if (motivo === MOTIVO_OTRO) {
        cuerpo.motivo_texto = String(motivoTexto || '').trim();
    }
    return cuerpo;
}

/**
 * Aviso naranja del modal: solo cuando hay reservas futuras (N > 0).
 * `''` si N es 0 / inválido (no se pinta el recuadro).
 */
export function textoAvisoReservas(reservasFuturas) {
    const n = Number(reservasFuturas);
    if (!Number.isFinite(n) || n <= 0) return '';
    return `Este plan tiene ${n} ${n === 1 ? 'reserva futura' : 'reservas futuras'}. `
        + 'Se cancelarán al anular.';
}

/** Motivo legible de una suscripción anulada ("Otro" muestra el texto libre). */
export function etiquetaMotivoAnulacion(motivo, motivoTexto) {
    const valor = String(motivo || '').trim().toLowerCase();
    if (valor === MOTIVO_OTRO) {
        const texto = String(motivoTexto || '').trim();
        return texto || 'Otro';
    }
    const encontrado = MOTIVOS_ANULACION.find((m) => m.valor === valor);
    return encontrado ? encontrado.etiqueta : '';
}

/** "Anulado por <nombre> el <fecha>"; sin nombre -> "Anulado el <fecha>". */
export function textoAnuladoPor(nombre, fechaTexto) {
    const fecha = String(fechaTexto || '').trim();
    if (!fecha) return '';
    const quien = String(nombre || '').trim();
    return quien ? `Anulado por ${quien} el ${fecha}` : `Anulado el ${fecha}`;
}

/**
 * Monto del pago que se mantiene: `precio_pagado_clp` de la suscripción o, si
 * falta (filas históricas), el precio de lista del plan. `null` si no hay monto.
 */
export function montoPagoQueSeMantiene(suscripcion, plan = null) {
    const pagado = suscripcion?.precio_pagado_clp;
    const monto = (pagado === null || pagado === undefined)
        ? plan?.precio_clp : pagado;
    const numero = Number(monto);
    if (!Number.isFinite(numero) || numero <= 0) return null;
    return numero;
}

/** "El pago de $30.000 se mantiene" (`''` si no hay monto). */
export function textoPagoSeMantiene(monto) {
    const numero = Number(monto);
    if (!Number.isFinite(numero) || numero <= 0) return '';
    return `El pago de ${formatCLP(numero)} se mantiene`;
}
