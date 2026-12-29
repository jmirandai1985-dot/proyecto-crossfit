/**
 * Helpers puros de las FILAS del desglose (`KpiDesgloseModal`).
 *
 * Los usa el modal y se prueban sin navegador en
 * `scripts/test-desglose-ingresos-columnas.mjs`:
 *   - `armarColumnasFila`: qué columnas van en la línea CERRADA (alumno, monto,
 *     plan/estado y hora) y cuáles quedan en el detalle ABIERTO (lista
 *     etiqueta/valor). Lee las columnas de `columnasDesglose.js` (`principal`,
 *     `tipo: 'clp'`): sólo nombra claves para elegir la línea cerrada.
 *   - `diaDeFila` / `etiquetaDia`: día de Chile de una fila y su rótulo
 *     ("Lun 28 dic").
 *   - `agruparFilasPorDia`: agrupa las filas de la PÁGINA cargada por día
 *     (más reciente primero) y suma el total del día con el mismo dato
 *     cargado. Si una página corta un día a la mitad, cuenta sólo lo cargado.
 */
import { toChileFechaStr } from '../../utils/fecha.js';

const DIAS_CORTOS = ['Dom', 'Lun', 'Mar', 'Mié', 'Jue', 'Vie', 'Sáb'];
const MESES_CORTOS = ['ene', 'feb', 'mar', 'abr', 'may', 'jun',
    'jul', 'ago', 'sep', 'oct', 'nov', 'dic'];

const esFechaISO = (valor) => typeof valor === 'string' && /^\d{4}-\d{2}-\d{2}$/.test(valor);

/**
 * Columnas de una fila expandible:
 *   - `cerrada`: columnas de la línea compacta (principal/alumno, monto CLP,
 *     plan o estado y hora), sin repetir claves.
 *   - `detalle`: el resto de las columnas para la lista etiqueta/valor.
 *     Se excluyen `principal` y `monto` (y `plan`/`estado`, que ya están en la
 *     línea cerrada); la hora sí queda en el detalle (fecha completa + hora).
 *   - `principal`, `monto`, `contexto` (plan/estado), `hora`: referencias útiles.
 */
export function armarColumnasFila(columnas = []) {
    const lista = Array.isArray(columnas) ? columnas.filter(Boolean) : [];
    const porClave = (clave) => lista.find((c) => c.key === clave) || null;
    const principal = lista.find((c) => c.principal)
        || porClave('alumno')
        || lista[0]
        || null;
    const monto = porClave('monto')
        || lista.find((c) => c.tipo === 'clp')
        || null;
    const contexto = porClave('plan') || porClave('estado') || null;
    const hora = porClave('hora')
        || lista.find((c) => c.tipo === 'hora')
        || null;
    const cerrada = [principal, monto, contexto, hora]
        .filter(Boolean)
        .filter((c, i, arr) => arr.findIndex((x) => x.key === c.key) === i);
    const clavesResumen = new Set([principal, monto, contexto]
        .filter(Boolean)
        .map((c) => c.key));
    const detalle = lista.filter((c) => !clavesResumen.has(c.key));
    return { cerrada, detalle, principal, monto, contexto, hora };
}

/** 'YYYY-MM-DD' del día de Chile de la fila (campo fecha; si no, la hora). */
export function diaDeFila(fila, columnas = []) {
    const lista = Array.isArray(columnas) ? columnas.filter(Boolean) : [];
    const colFecha = lista.find((c) => c.tipo === 'fecha')
        || lista.find((c) => c.key === 'fecha')
        || null;
    const valorFecha = colFecha ? fila?.[colFecha.key] : null;
    if (valorFecha !== null && valorFecha !== undefined && valorFecha !== '') {
        if (esFechaISO(valorFecha)) return valorFecha;
        const dia = toChileFechaStr(valorFecha);
        if (dia) return dia;
    }
    const colHora = lista.find((c) => c.tipo === 'hora')
        || lista.find((c) => c.key === 'hora')
        || null;
    const valorHora = colHora ? fila?.[colHora.key] : null;
    if (valorHora) return toChileFechaStr(valorHora);
    return '';
}

/** "Lun 28 dic" de un 'YYYY-MM-DD' ('' si no es una fecha legible). */
export function etiquetaDia(iso) {
    if (!esFechaISO(iso)) return '';
    const [anio, mes, dia] = iso.split('-').map(Number);
    if (!anio || !mes || !dia) return '';
    const fecha = new Date(Date.UTC(anio, mes - 1, dia, 12));
    if (Number.isNaN(fecha.getTime())) return '';
    const nombreDia = DIAS_CORTOS[fecha.getUTCDay()];
    const nombreMes = MESES_CORTOS[mes - 1];
    if (!nombreDia || !nombreMes) return '';
    return `${nombreDia} ${String(dia).padStart(2, '0')} ${nombreMes}`;
}

/**
 * Agrupa las filas por día (más reciente primero) y calcula el total del día
 * con la columna `tipo: 'clp'` sobre las filas cargadas. Devuelve:
 *   [{ dia, tituloDia, cantidad, textoCantidad, total, textoTotal,
 *      encabezado: "Lun 28 dic · 2 pagos · $119.000", filas }]
 * `formatearMonto` lo inyecta el modal (fmtCLP) para no duplicar el formato.
 */
export function agruparFilasPorDia(filas = [], columnas = [], formatearMonto = (v) => String(v)) {
    const lista = Array.isArray(filas) ? filas : [];
    const colMonto = (Array.isArray(columnas) ? columnas : [])
        .find((c) => c && c.tipo === 'clp') || null;
    const grupos = new Map();
    for (const fila of lista) {
        const dia = diaDeFila(fila, columnas);
        const clave = dia || 'sin-fecha';
        if (!grupos.has(clave)) {
            grupos.set(clave, { dia: clave, filas: [], cantidad: 0, total: 0 });
        }
        const grupo = grupos.get(clave);
        grupo.filas.push(fila);
        grupo.cantidad += 1;
        const valor = colMonto ? Number(fila?.[colMonto.key]) : 0;
        if (Number.isFinite(valor)) grupo.total += valor;
    }
    return [...grupos.values()]
        .sort((a, b) => {
            if (a.dia === 'sin-fecha') return 1;
            if (b.dia === 'sin-fecha') return -1;
            if (a.dia === b.dia) return 0;
            return a.dia < b.dia ? 1 : -1;      // día más reciente primero
        })
        .map((grupo) => {
            const tituloDia = etiquetaDia(grupo.dia);
            const textoCantidad = `${grupo.cantidad} ${grupo.cantidad === 1 ? 'pago' : 'pagos'}`;
            const textoTotal = formatearMonto(grupo.total);
            return {
                ...grupo,
                tituloDia,
                textoCantidad,
                textoTotal,
                encabezado: [tituloDia, textoCantidad, textoTotal]
                    .filter(Boolean)
                    .join(' · '),
            };
        });
}
