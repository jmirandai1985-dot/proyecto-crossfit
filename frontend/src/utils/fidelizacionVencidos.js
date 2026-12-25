/**
 * Reglas y textos del chip "Vencidos" de Fidelización.
 *
 * POR QUÉ EXISTE: la lista de vencidos no sale del churn (`predictions_churn` recortado a los
 * activos) sino de `GET /fidelizacion/tenant/{id}/vencidos`, y cada fila muestra datos que la
 * fila de riesgo no tiene (plan vencido, días desde el vencimiento, última asistencia y la
 * marca "Considerar beneficio"). Las reglas viven acá para que la pantalla (móvil y escritorio)
 * y el script `scripts/test-vencidos-fidelizacion.mjs` lean EXACTAMENTE los mismos literales:
 * nada de copias sueltas en el JSX.
 *
 * La definición de "vencido", los días y el umbral (30 = no, 31 = sí) los calcula el backend
 * (`app/services/alumnos_vencidos.py`); acá sólo se presentan:
 *   · "Venció hoy" cuando `dias_vencido` es 0 y "Vencido hace 1 día" (singular) cuando es 1.
 *   · "Sin asistencias registradas" cuando `ultima_asistencia` es null (igual que el resto de
 *     la pantalla de Fidelización).
 *   · "Considerar beneficio" es TEXTO (sin emoji ni icono): sólo avisa que ya pasó el umbral.
 */
import { fmtFechaChile } from './fecha.js';

/** Valor del query param `?filtro=` que cambia la tabla por la lista de vencidos. */
export const FILTRO_VENCIDOS = 'vencidos';

/** Estado vacío del chip (y de la búsqueda sin resultados dentro de la lista de vencidos). */
export const TEXTO_VACIO_VENCIDOS = 'No hay alumnos con plan vencido.';

/** Marca de texto para quien ya pasó el umbral de días vencido (sin emoji). */
export const MARCA_CONSIDERAR_BENEFICIO = 'Considerar beneficio';

/**
 * Umbral de días vencido con el que el backend marca `considerar_beneficio`
 * (`UMBRAL_BENEFICIO_DIAS` de `app/services/alumnos_vencidos.py`: 30 días = no,
 * 31 días = sí). Acá NO se recalcula la regla: el front sólo lee la marca que ya
 * trae cada fila y usa este número para REDACTAR el texto ("más de 30 días").
 */
export const UMBRAL_BENEFICIO_DIAS = 30;

/** Título de la tarjeta KPI "Planes vencidos" (Dashboard, celular y Fidelización). */
export const TITULO_TARJETA_VENCIDOS = 'Planes vencidos';

/** Texto secundario de la tarjeta cuando hay alumnos vencidos. */
export const TEXTO_RECUPERAR = 'Sin plan vigente, para recuperar';

/** Texto secundario cuando no hay ninguno (la tarjeta de Fidelización no se oculta). */
export const TEXTO_NINGUNO_RECUPERAR = 'Ninguno por recuperar';

/** "3 con más de 30 días" (vacío si no hay ninguno: no se agrega nada al texto). */
export const textoConBeneficio = (cantidad) => {
    const n = Number(cantidad) || 0;
    if (n <= 0) return '';
    return `${n} con más de ${UMBRAL_BENEFICIO_DIAS} días`;
};

/**
 * Lo que muestra la tarjeta KPI "Planes vencidos" (Dashboard, celular y
 * Fidelización): el `total` del endpoint de vencidos —el MISMO número del chip
 * "Vencidos (N)", sin recalcular— más la marca de los que ya pasaron el umbral.
 *
 * `visible: false` cuando no hay ninguno: el Dashboard y el celular ocultan la
 * tarjeta (igual que "Pagos diferidos por cobrar"); Fidelización la pinta igual
 * con 0 y el texto "Ninguno por recuperar".
 */
export const resumenPlanesVencidos = (data) => {
    const total = Number(data?.total);
    const hayVencidos = Number.isFinite(total) && total > 0;
    const conBeneficio = contarConBeneficio(data?.alumnos);
    return {
        total: hayVencidos ? total : 0,
        conBeneficio,
        visible: hayVencidos,
        subtexto: hayVencidos
            ? [TEXTO_RECUPERAR, textoConBeneficio(conBeneficio)].filter(Boolean).join(' · ')
            : TEXTO_NINGUNO_RECUPERAR,
    };
};

/** Última asistencia cuando el alumno nunca registró una. */
export const TEXTO_SIN_ASISTENCIAS = 'Sin asistencias registradas';

/**
 * "Venció hoy" (0) / "Vencido hace 1 día" (singular) / "Vencido hace N días".
 * Vacío si no hay número: la fila no inventa días.
 */
export const textoDiasVencido = (dias) => {
    if (dias === null || dias === undefined || dias === '') return '';
    const numero = Number(dias);
    if (!Number.isFinite(numero)) return '';
    if (numero <= 0) return 'Venció hoy';
    return `Vencido hace ${numero} ${numero === 1 ? 'día' : 'días'}`;
};

/** "Plan <nombre>" (o '—' si el backend no trajo nombre). */
export const textoPlanVencido = (fila) => (
    fila?.plan_vencido ? `Plan ${fila.plan_vencido}` : '—');

/** "Última asistencia: dd-mm-aaaa" o "Sin asistencias registradas". */
export const textoUltimaAsistencia = (fila) => (
    fila?.ultima_asistencia
        ? `Última asistencia: ${fmtFechaChile(fila.ultima_asistencia)}`
        : TEXTO_SIN_ASISTENCIAS);

/** La marca se pinta sólo si el backend la marcó (`considerar_beneficio === true`). */
export const mostrarMarcaBeneficio = (fila) => fila?.considerar_beneficio === true;

/**
 * Cuántos vencidos ya pasaron el umbral: se CUENTA la marca del backend
 * (`considerar_beneficio`), no se comparan días en el navegador.
 */
export const contarConBeneficio = (filas) => (Array.isArray(filas) ? filas : [])
    .filter(mostrarMarcaBeneficio).length;

/** Todo lo que muestra la tarjeta móvil de un vencido, derivado de la fila del backend. */
export const resumenVencido = (fila) => ({
    nombre: fila?.alumno_nombre || `Alumno #${fila?.usuario_id ?? ''}`,
    plan: textoPlanVencido(fila),
    vencimiento: textoDiasVencido(fila?.dias_vencido),
    ultimaAsistencia: textoUltimaAsistencia(fila),
    considerarBeneficio: mostrarMarcaBeneficio(fila),
});

const normalizar = (valor) => String(valor ?? '')
    .normalize('NFD')
    .replace(/[\u0300-\u036f]/g, '')
    .trim()
    .toLowerCase();

/**
 * Búsqueda por nombre o correo dentro de la lista YA cargada de vencidos (sin tildes ni
 * mayúsculas, igual que el buscador del backend). Sin término, todas las filas.
 */
export const coincideVencido = (fila, termino) => {
    const buscado = normalizar(termino);
    if (!buscado) return true;
    return normalizar(fila?.alumno_nombre).includes(buscado)
        || normalizar(fila?.alumno_correo).includes(buscado);
};
