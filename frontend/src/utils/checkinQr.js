/**
 * Helpers PUROS de la tarjeta del check-in por QR (`pages/AsistenciaQr.jsx`).
 *
 * Todo lo que decide texto vive acá para poder probarlo sin navegador
 * (`scripts/test-checkin-qr-tarjeta.mjs`). Regla común: un dato que falta
 * devuelve `''` (o `null` donde se indica) y la pantalla OMITE la fila —
 * nunca se pinta "undefined" ni "null".
 */
import { iniciales } from './iniciales.js';

export { iniciales };

/**
 * Una frase al azar de `lista`. `rnd` es inyectable (default `Math.random`)
 * para fijar el resultado en los tests. Lista vacía -> `''`.
 */
export function fraseAlAzar(lista, rnd = Math.random) {
    if (!Array.isArray(lista) || !lista.length) return '';
    const azar = typeof rnd === 'function' ? Number(rnd()) : Math.random();
    const valor = Number.isFinite(azar) ? azar : 0;
    const indice = Math.min(lista.length - 1, Math.max(0, Math.floor(valor * lista.length)));
    return lista[indice];
}

/**
 * Texto de la fila "Clases" con el saldo que devuelve el check-in
 * (`creditos` + `ilimitado`):
 *   · ilimitado            -> "Plan ilimitado"
 *   · 0 (o menos)          -> "No te quedan clases"
 *   · 1                    -> "Te queda 1 clase"
 *   · N                    -> "Te quedan N clases"
 *   · sin dato (null)      -> "" (el llamador omite la fila)
 */
export function textoClasesRestantes(creditos, ilimitado = false) {
    if (ilimitado) return 'Plan ilimitado';
    if (creditos === null || creditos === undefined || creditos === '') return '';
    const numero = Number(creditos);
    if (!Number.isFinite(numero)) return '';
    if (numero <= 0) return 'No te quedan clases';
    if (numero === 1) return 'Te queda 1 clase';
    return `Te quedan ${numero} clases`;
}

/**
 * Fila "Clase": "{disciplina_nombre}, {hora_inicio}". Si falta uno de los dos
 * se muestra sólo el que hay; si faltan los dos, `''` (fila omitida).
 */
export function textoClase(disciplinaNombre, horaInicio) {
    const partes = [disciplinaNombre, horaInicio]
        .map((valor) => (valor === null || valor === undefined ? '' : String(valor).trim()))
        .filter(Boolean);
    return partes.join(', ');
}

const MESES_CORTOS = [
    'ene', 'feb', 'mar', 'abr', 'may', 'jun',
    'jul', 'ago', 'sep', 'oct', 'nov', 'dic',
];

/**
 * "Vence 28 ene" a partir de `plan_vence` del backend ('YYYY-MM-DD').
 *
 * Se leen los componentes del string tal cual (sin `new Date`): la fecha ya
 * viene como día de Chile y convertida a instante se correría un día según la
 * zona del navegador. Sin dato o con un valor inválido -> `''` (fila omitida).
 */
export function formatearVence(planVence) {
    const partes = /^(\d{4})-(\d{2})-(\d{2})/.exec(String(planVence || '').trim());
    if (!partes) return '';
    const dia = Number(partes[3]);
    const mes = MESES_CORTOS[Number(partes[2]) - 1];
    if (!dia || !mes) return '';
    return `Vence ${dia} ${mes}`;
}
