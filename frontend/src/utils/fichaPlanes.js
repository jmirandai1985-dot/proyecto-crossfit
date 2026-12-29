/**
 * fichaPlanes — textos de "cómo se cargó cada plan" en la ficha del alumno.
 *
 * Lo usan las DOS listas de planes de la ficha:
 *   · la tarjeta "Planes activos" del Resumen (`components/FichaAlumnoTabs.jsx`);
 *   · la tabla/cards "Suscripciones registradas" de Membresías
 *     (`components/historial/PanelHistorial.jsx`).
 *
 * Los datos llegan del backend en los campos opcionales de
 * `OrigenSuscripcionOut` (`services/origen_suscripcion.py`): `cargado_por_nombre`,
 * `cargado_en`, `monto_clp`, `medio_pago`, `origen` y `en_cola`. Esos campos los
 * recibe SÓLO el staff (`incluir_privado`): si no vienen, las funciones que
 * dependen de ellos devuelven `null` y la pantalla usa su respaldo de siempre
 * (no se inventa un dato).
 *
 * Las etiquetas viven acá, en un solo lugar, para probarlas sin navegador en
 * `scripts/test-ficha-planes.mjs`. El backend manda CÓDIGOS
 * (`pago_app`, `transferencia`, `mercadopago`…): nunca se muestra un código
 * crudo ni un valor de la pasarela (`visa`, `credit_card`).
 */
import { toChileFechaStr } from './fecha.js';
import {
    ESTADO_PLAN_PROGRAMADO, etiquetaEstadoPlanFicha,
} from './fichaAlumno.js';
import { rotuloCreditos } from './rotuloCreditos.js';

// Textos que no salen de un código (y que la ficha repite tal cual).
export const SIN_DATO = 'Sin dato';
export const NO_APLICA = 'No aplica';
export const SIN_COBRO = 'Sin cobro registrado';
export const ETIQUETA_EN_COLA = 'En cola';
export const ETIQUETA_VIGENTE = 'Vigente';
export const TEXTO_ILIMITADO = 'Ilimitado';

// Códigos de `origen` -> etiqueta visible (mismo orden que la lista aprobada).
export const ORIGENES = {
    pago_app: 'Pago en la app',
    carga_manual: 'Carga manual',
    cortesia: 'Cortesía',
    traspaso_boxmagic: 'Traspaso BoxMagic',
    carga_sin_cobro: 'Carga sin cobro',
    plan_extendido: 'Plan extendido',
    sin_dato: SIN_DATO,
};

// Códigos de `medio_pago` -> etiqueta visible. La cortesía y un plan sin cobro
// no tienen medio: "No aplica".
export const MEDIOS_PAGO = {
    transferencia: 'Transferencia',
    tarjeta: 'Tarjeta',
    efectivo: 'Efectivo',
    otro: 'Otro',
    mercadopago: 'Tarjeta (Mercado Pago)',
    cortesia: NO_APLICA,
};

// Meses en minúscula y sin punto: "05 dic 2026" (formato pedido para la ficha),
// sin depender de que el ICU del navegador abrevie distinto.
const MESES_CORTOS = [
    'ene', 'feb', 'mar', 'abr', 'may', 'jun',
    'jul', 'ago', 'sep', 'oct', 'nov', 'dic',
];

const texto = (valor) => (typeof valor === 'string' ? valor.trim() : '');

/**
 * ¿La fila trae los campos de origen? (payload del staff). Una respuesta del
 * alumno o un payload viejo no tienen la clave `origen`.
 */
export const tieneDatosOrigen = (plan) =>
    Boolean(plan) && Object.prototype.hasOwnProperty.call(plan, 'origen');

/**
 * Fecha media chilena "05 dic 2026" de un instante ISO o de una fecha sola
 * ('YYYY-MM-DD', que se ancla a mediodía UTC para que la zona no la corra un
 * día). Vacío si no hay una fecha legible.
 */
export function fechaMediaChile(valor) {
    if (!valor) return '';
    const s = String(valor);
    const d = s.length === 10 ? new Date(`${s}T12:00:00Z`) : new Date(valor);
    if (Number.isNaN(d.getTime())) return '';
    const [anio, mes, dia] = toChileFechaStr(d).split('-');
    const nombre = MESES_CORTOS[Number(mes) - 1];
    return nombre && dia && anio ? `${dia} ${nombre} ${anio}` : '';
}

/** Etiqueta del origen ("Carga manual", "Pago en la app", …). Sin dato: "Sin dato". */
export const textoOrigen = (plan) => ORIGENES[texto(plan?.origen)] || SIN_DATO;

/**
 * Monto cobrado: "$51.000" (lo que cobró el `Pago` aprobado), "$0" en una
 * cortesía y "Sin cobro registrado" cuando no hay pago. `null` si la fila no
 * trae los campos nuevos (la pantalla usa su respaldo).
 */
export function textoMontoCobrado(plan) {
    if (!tieneDatosOrigen(plan)) return null;
    const monto = plan.monto_clp;
    if (monto === null || monto === undefined || monto === '') return SIN_COBRO;
    const numero = Number(monto);
    if (!Number.isFinite(numero)) return SIN_COBRO;
    return `$${numero.toLocaleString('es-CL')}`;
}

/**
 * Medio de pago legible: "Transferencia", "Tarjeta", "Efectivo", "Otro" y
 * "Tarjeta (Mercado Pago)" en los cobros de la pasarela. "No aplica" en una
 * cortesía o un plan sin cobro; "Sin dato" si hubo cobro y el medio no se sabe.
 * `null` si la fila no trae los campos nuevos.
 */
export function textoMedioPago(plan) {
    const clave = texto(plan?.medio_pago);
    if (clave) return MEDIOS_PAGO[clave] || SIN_DATO;
    if (!tieneDatosOrigen(plan)) return null;
    if (texto(plan?.origen) === 'cortesia') return NO_APLICA;
    if (plan.monto_clp === null || plan.monto_clp === undefined) return NO_APLICA;
    return SIN_DATO;
}

/**
 * "Cargado por": "<nombre> - 05 dic 2026" (la fecha es la de creación de la
 * suscripción, en hora de Chile). Sin nombre queda "Sin dato"; sin fecha, sólo
 * el nombre (no se pinta un guion colgando). `null` si la fila no trae los
 * campos nuevos.
 */
export function textoCargadoPor(plan) {
    if (!tieneDatosOrigen(plan)) return null;
    const nombre = texto(plan?.cargado_por_nombre) || SIN_DATO;
    const fecha = fechaMediaChile(plan?.cargado_en);
    return fecha ? `${nombre} - ${fecha}` : nombre;
}

/**
 * Etiqueta del plan en la tarjeta del Resumen a partir del código de
 * `estadoPlanFicha` (la regla ÚNICA de la ficha): "En cola" cuando el plan
 * todavía no parte y el rótulo de siempre en el resto ("Vigente", "Finalizado"…).
 */
export const etiquetaPlanEnFicha = (estadoPlan) => (
    estadoPlan === ESTADO_PLAN_PROGRAMADO
        ? ETIQUETA_EN_COLA
        : etiquetaEstadoPlanFicha(estadoPlan).texto
);

/** "Empieza el 05 dic 2026" con la fecha de inicio del plan; '' si no hay fecha. */
export function textoEmpiezaEl(plan) {
    const fecha = fechaMediaChile(plan?.fecha_inicio);
    return fecha ? `Empieza el ${fecha}` : '';
}

/**
 * Total mensual con clases extra: "12" o "12 + 4 extra" cuando la suscripción
 * trae `clases_extra_mes` > 0. `null`/`undefined` (sin cupo) devuelve "—".
 *
 * `creditos_totales` sigue siendo el cupo del PLAN; el extra es de ESA
 * suscripción y se muestra sumado al lado ("12 + 4 extra"). Un valor raro
 * (negativo, fracción, texto) no se pinta: se comporta como 0.
 */
export function textoTotalConExtra(totales, clasesExtraMes = 0) {
    if (totales === null || totales === undefined) return '—';
    const extra = Number(clasesExtraMes);
    const extraValido = Number.isInteger(extra) && extra > 0 ? extra : 0;
    return extraValido > 0 ? `${totales} + ${extraValido} extra` : `${totales}`;
}

/**
 * Créditos del plan: "3 de 12", "3 de 12 + 4 extra", "Ilimitado" o "—".
 *
 * `esIlimitado` (opcional) es el del catálogo de planes (`GET /planes`); sin
 * catálogo se deduce del cupo: un plan sin total ni disponibles es ilimitado.
 */
export function textoCreditosPlan(plan, esIlimitado = null) {
    if (!plan) return '—';
    const totales = plan.creditos_totales;
    const disponibles = plan.creditos_disponibles;
    const sinTotales = totales === null || totales === undefined;
    const sinDisponibles = disponibles === null || disponibles === undefined;
    const ilimitado = (esIlimitado === null || esIlimitado === undefined)
        ? (sinTotales && sinDisponibles)
        : Boolean(esIlimitado);
    if (ilimitado) return TEXTO_ILIMITADO;
    const cupo = rotuloCreditos(false, disponibles);
    return sinTotales
        ? cupo
        : `${cupo} de ${textoTotalConExtra(totales, plan.clases_extra_mes)}`;
}

// Día chileno 'YYYY-MM-DD' de una fecha sola o de un instante ISO ('' si no hay).
const diaChile = (valor) => {
    if (!valor) return '';
    const s = String(valor);
    if (s.length === 10) return s;
    return toChileFechaStr(valor);
};

/**
 * Orden de los planes en la ficha: primero los vigentes (ya partieron, en el
 * orden en que llegan) y después los que están en cola, por fecha de inicio (el
 * que parte antes, primero). `hoyStr` es el día de Chile ('YYYY-MM-DD'): se
 * inyecta para probar sin reloj; un plan sin `en_cola` se decide por su
 * `fecha_inicio`.
 */
export function ordenarPlanesFicha(planes, hoyStr) {
    const lista = Array.isArray(planes) ? [...planes] : [];
    const enCola = (plan) => {
        if (typeof plan?.en_cola === 'boolean') return plan.en_cola;
        const inicio = diaChile(plan?.fecha_inicio);
        return Boolean(inicio && hoyStr && inicio > hoyStr);
    };
    return lista.sort((a, b) => {
        const colaA = enCola(a) ? 1 : 0;
        const colaB = enCola(b) ? 1 : 0;
        if (colaA !== colaB) return colaA - colaB;
        if (colaA === 0) return 0;      // los vigentes conservan su orden
        const da = diaChile(a?.fecha_inicio);
        const db = diaChile(b?.fecha_inicio);
        if (da === db) return 0;
        if (!da) return 1;
        if (!db) return -1;
        return da < db ? -1 : 1;
    });
}
