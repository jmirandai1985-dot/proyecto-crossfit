// Regla de cancelación de una reserva: cuántos minutos antes de la clase vuelve
// la clase al plan.
//
// ESPEJO de `backend/shared/reglas_cancelacion.py` (los valores se comparan en
// `scripts/test-cancelar-reserva.mjs`, así no se desincronizan):
//   * hasta 30 minutos antes de la clase, cancelar DEVUELVE la clase;
//   * con menos margen la reserva se puede cancelar igual (se libera el cupo)
//     pero la clase NO se devuelve, y el modal lo avisa antes;
//   * la regla de 30 minutos rige desde el 2026-12-22 00:00 hora de Chile; lo
//     cancelado antes de esa fecha conserva la regla anterior de 6 horas.
//
// Este módulo decide SOLO lo que se le muestra al alumno: el reembolso real lo
// hace el backend (`DELETE /reservas/{id}`), con la misma regla.

export const MINUTOS_LIMITE_NUEVO = 30;
export const MINUTOS_LIMITE_ANTERIOR = 360;
// 2026-12-22 00:00 hora de Chile (en diciembre Chile está en UTC-3).
export const VIGENCIA_REGLA_NUEVA = new Date('2026-12-22T00:00:00-03:00');

// Textos EXACTOS del modal de cancelación.
export const TEXTO_DEVUELVE_CLASE = 'Si cancelas, la clase vuelve a tu plan.';
export const TEXTO_SE_LIBERA_CUPO = 'Se liberará tu cupo.';
export const TEXTO_YA_EMPEZO =
    'Esta clase ya empezó. Si cancelas, se te descontará la clase.';
export const TEXTO_FALTAN_30_MIN =
    'Faltan menos de 30 minutos para la clase. Si cancelas ahora, se te descontará la clase.';
export const TEXTO_FALTAN_6_HORAS =
    'Faltan menos de 6 horas para la clase. Si cancelas ahora, se te descontará la clase.';

/** Minutos de anticipación mínima que rigen para una cancelación de `momento`. */
export const minutosLimite = (momento) => {
    const m = momento instanceof Date ? momento : new Date(momento);
    if (Number.isNaN(m.getTime())) return MINUTOS_LIMITE_ANTERIOR;
    return m.getTime() >= VIGENCIA_REGLA_NUEVA.getTime()
        ? MINUTOS_LIMITE_NUEVO : MINUTOS_LIMITE_ANTERIOR;
};

// Offset de Chile (en minutos) para un instante: -180 en horario de verano y
// -240 en invierno. Se lee de `Intl`, no se escribe a mano, porque cambia con
// la fecha.
const FMT_OFFSET_CHILE = new Intl.DateTimeFormat('en-US', {
    timeZone: 'America/Santiago', timeZoneName: 'longOffset',
});
const offsetChile = (instante) => {
    const parte = FMT_OFFSET_CHILE.formatToParts(instante)
        .find((p) => p.type === 'timeZoneName')?.value || '';
    const m = /GMT([+-])(\d{1,2})(?::(\d{2}))?/.exec(parte);
    if (!m) return 0;
    const minutos = Number(m[2]) * 60 + Number(m[3] || 0);
    return m[1] === '-' ? -minutos : minutos;
};

/**
 * Instante real (`Date`) de una clase del box: `claseFecha` 'AAAA-MM-DD' +
 * `horaInicio` 'HH:MM' en hora de CHILE. No usa la zona del navegador: la clase
 * es a esa hora en Chile aunque el teléfono esté en otro huso.
 */
export const instanteClase = (claseFecha, horaInicio) => {
    if (!claseFecha) return null;
    const [y, m, d] = String(claseFecha).slice(0, 10).split('-').map(Number);
    const [hh = 0, mm = 0] = String(horaInicio || '00:00').split(':').map(Number);
    if (!y || !m || !d || Number.isNaN(hh) || Number.isNaN(mm)) return null;
    const local = Date.UTC(y, m - 1, d, hh, mm);
    // Dos pasadas: el offset de Chile depende de la fecha (horario de verano).
    const off1 = offsetChile(new Date(local));
    const off2 = offsetChile(new Date(local - off1 * 60000));
    return new Date(local - off2 * 60000);
};

/**
 * Situación de cancelar UNA reserva: minutos que faltan, si la clase vuelve al
 * plan y el texto del aviso. Es la ÚNICA función de cálculo: la usan
 * "Mis Reservas", el inicio del alumno y el modal.
 *
 * `esIlimitado` = el plan no tiene cupo numérico; `tokensGastados` = clases que
 * gastó la reserva (0 = presencia sin cargo). En los dos casos no hay clase que
 * devolver: se libera el cupo.
 */
export const situacionCancelacion = ({
    claseFecha, horaInicio, esIlimitado = false, tokensGastados = 1,
    ahora = new Date(),
} = {}) => {
    const inicio = instanteClase(claseFecha, horaInicio);
    const minutosRestantes = inicio
        ? (inicio.getTime() - ahora.getTime()) / 60000 : null;
    const limite = minutosLimite(ahora);
    const yaEmpezo = minutosRestantes !== null && minutosRestantes <= 0;
    const sinClaseQueDevolver = Boolean(esIlimitado)
        || Number(tokensGastados || 0) <= 0;
    const devuelve = !sinClaseQueDevolver && !yaEmpezo
        && (minutosRestantes === null || minutosRestantes >= limite);

    let texto = TEXTO_DEVUELVE_CLASE;
    if (sinClaseQueDevolver) texto = TEXTO_SE_LIBERA_CUPO;
    else if (yaEmpezo) texto = TEXTO_YA_EMPEZO;
    else if (!devuelve) {
        texto = limite === MINUTOS_LIMITE_NUEVO
            ? TEXTO_FALTAN_30_MIN : TEXTO_FALTAN_6_HORAS;
    }
    return {
        inicio, minutosRestantes, limite, yaEmpezo,
        sinClaseQueDevolver, devuelve, texto,
    };
};
