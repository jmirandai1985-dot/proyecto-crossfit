/**
 * Calendario de la FECHA DE PAGO del plan diferido ("Paga después").
 *
 * Reglas (las MISMAS del backend, `services/pagos_diferidos.validar_fecha_pago`):
 * la fecha es obligatoria, desde HOY (día de Chile) y hasta 90 días adelante. El
 * calendario del panel sólo evita el viaje: el backend valida igual.
 *
 * Todas las cuentas se hacen con fechas "solas" ('YYYY-MM-DD') ancladas a
 * mediodía UTC (misma regla que `utils/fecha.js`): así el día no se corre por la
 * zona horaria del navegador.
 */
export const DIAS_MAXIMOS_FECHA_PAGO = 90;
export const DIAS_POR_DEFECTO_FECHA_PAGO = 15;

// Cabecera del calendario: lunes primero (calendario chileno).
export const LETRAS_DIA = ['L', 'M', 'X', 'J', 'V', 'S', 'D'];

export const MESES_LARGOS = [
    'enero', 'febrero', 'marzo', 'abril', 'mayo', 'junio',
    'julio', 'agosto', 'septiembre', 'octubre', 'noviembre', 'diciembre',
];

/** Instante de mediodía UTC de una fecha 'YYYY-MM-DD' (no la corre la TZ). */
const instante = (iso) => {
    const s = String(iso || '').slice(0, 10);
    const [y, m, d] = s.split('-').map(Number);
    if (!y || !m || !d) return null;
    const fecha = new Date(Date.UTC(y, m - 1, d, 12, 0, 0));
    return Number.isNaN(fecha.getTime()) ? null : fecha;
};

const aISO = (fecha) => fecha.toISOString().slice(0, 10);

/** 'YYYY-MM-DD' + N días (o -N). `null` si la fecha no sirve. */
export function sumarDiasISO(iso, dias) {
    const fecha = instante(iso);
    if (!fecha) return null;
    fecha.setUTCDate(fecha.getUTCDate() + (Number(dias) || 0));
    return aISO(fecha);
}

/** Días de `isoA` menos `isoB` (positivo si A es posterior). `null` si falta una. */
export function diferenciaDias(isoA, isoB) {
    const a = instante(isoA);
    const b = instante(isoB);
    if (!a || !b) return null;
    return Math.round((a.getTime() - b.getTime()) / 86400000);
}

/** Fecha propuesta al abrir el calendario: hoy + 15 días (Chile). */
export function fechaPagoPorDefecto(hoyISO) {
    return sumarDiasISO(hoyISO, DIAS_POR_DEFECTO_FECHA_PAGO);
}

/** Última fecha que se puede elegir: hoy + 90 días. */
export function fechaPagoMaxima(hoyISO) {
    return sumarDiasISO(hoyISO, DIAS_MAXIMOS_FECHA_PAGO);
}

/** ¿La fecha está entre hoy y hoy + 90 días (ambos incluidos)? */
export function esFechaPagoValida(iso, hoyISO) {
    const dias = diferenciaDias(iso, hoyISO);
    if (dias === null) return false;
    return dias >= 0 && dias <= DIAS_MAXIMOS_FECHA_PAGO;
}

/** Días que faltan para la fecha (0 = hoy, negativo = ya pasó). */
export function diasHastaFecha(iso, hoyISO) {
    const dias = diferenciaDias(iso, hoyISO);
    return dias === null ? null : dias;
}

/**
 * Texto bajo el calendario: "jueves 7 de enero de 2027, en 15 días".
 *
 * El día de la semana y la fecha salen del calendario chileno; el "en N días"
 * se cuenta contra `hoyISO` (0 = "es hoy").
 */
export function textoFechaPago(iso, hoyISO) {
    const fecha = instante(iso);
    if (!fecha) return '';
    const larga = new Intl.DateTimeFormat('es-CL', {
        timeZone: 'UTC', weekday: 'long', day: 'numeric', month: 'long', year: 'numeric',
    }).format(fecha).replace(/,/g, '');
    const dias = diferenciaDias(iso, hoyISO);
    if (dias === null) return larga;
    if (dias < 0) return `${larga}, ya pasó`;
    if (dias === 0) return `${larga}, es hoy`;
    if (dias === 1) return `${larga}, en 1 día`;
    return `${larga}, en ${dias} días`;
}

/** "enero 2027" para la cabecera del calendario. */
export function etiquetaMes(anio, mes) {
    const nombre = MESES_LARGOS[Number(mes) - 1];
    return nombre ? `${nombre} ${anio}` : '';
}

/** `{ anio, mes }` de una fecha 'YYYY-MM-DD'. */
export function mesDe(iso) {
    const [anio, mes] = String(iso || '').slice(0, 10).split('-').map(Number);
    if (!anio || !mes) return null;
    return { anio, mes };
}

/** Suma `delta` meses (positivo o negativo) y devuelve `{ anio, mes }`. */
export function desplazarMes({ anio, mes }, delta) {
    const total = (Number(anio) * 12 + (Number(mes) - 1)) + (Number(delta) || 0);
    return { anio: Math.floor(total / 12), mes: (total % 12 + 12) % 12 + 1 };
}

/** ¿Ese mes tiene al menos un día elegible (entre hoy y hoy + 90 días)? */
export function mesTieneFechasValidas({ anio, mes }, hoyISO) {
    const maxISO = fechaPagoMaxima(hoyISO);
    if (!maxISO) return false;
    const desde = mesDe(hoyISO);
    const hasta = mesDe(maxISO);
    const indice = (m) => Number(m.anio) * 12 + (Number(m.mes) - 1);
    const i = indice({ anio, mes });
    return i >= indice(desde) && i <= indice(hasta);
}

/**
 * El mes como SEMANAS de lunes a domingo (para pintar con grid de 7 columnas).
 *
 * Cada celda es `null` (relleno antes del día 1 o después del último) o
 * `{ iso, dia, habilitada, esHoy, esElegida }`. `habilitada` = el día está en
 * la ventana hoy .. hoy + 90 (la MISMA regla que valida el backend).
 */
export function semanasDelMes({ anio, mes }, { hoyISO, seleccionada } = {}) {
    if (!anio || !mes) return [];
    const primero = new Date(Date.UTC(anio, mes - 1, 1, 12, 0, 0));
    const ultimoDia = new Date(Date.UTC(anio, mes, 0, 12, 0, 0)).getUTCDate();
    // 0 = lunes ... 6 = domingo (las fechas de JS arrancan en domingo = 0).
    const relleno = (primero.getUTCDay() + 6) % 7;
    const celdas = Array.from({ length: relleno }, () => null);
    for (let dia = 1; dia <= ultimoDia; dia += 1) {
        const fecha = new Date(Date.UTC(anio, mes - 1, dia, 12, 0, 0));
        const iso = aISO(fecha);
        celdas.push({
            iso,
            dia,
            habilitada: esFechaPagoValida(iso, hoyISO),
            esHoy: iso === hoyISO,
            esElegida: iso === seleccionada,
        });
    }
    while (celdas.length % 7 !== 0) celdas.push(null);
    const semanas = [];
    for (let i = 0; i < celdas.length; i += 7) semanas.push(celdas.slice(i, i + 7));
    return semanas;
}
