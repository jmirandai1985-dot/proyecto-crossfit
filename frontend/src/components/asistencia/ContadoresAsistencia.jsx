import React from 'react';
import {
    CONTADOR_ASISTIERON, CONTADOR_RESERVARON, CONTADOR_SIN_MARCAR,
} from '../../utils/asistenciaDia';

/**
 * Los tres contadores de la pantalla Asistencia. Los NÚMEROS se recalculan con el
 * filtro de disciplina en `contadoresDeClases` (lógica pura, con test propio).
 *
 * Ahora los tres son filtros pinchables (`aria-pressed`): "Reservaron" (clases con
 * reservas, estado por defecto), "Asistieron" (clases con al menos un presente) y
 * "Sin marcar" (clases con alumnos pendientes). La tarjeta activa se resalta con
 * borde naranja; volver a tocarla vuelve al filtro por defecto ("Reservaron").
 * Etiqueta a 13 px, número a 30 px y alto mínimo de 44 px (target táctil).
 */
const ETIQUETA = 'text-[13px] font-semibold uppercase tracking-wide';
const NUMERO = 'mt-1 text-[30px] leading-none font-extrabold tabular-nums';

const ContadoresAsistencia = ({
    reservaron = 0, asistieron = 0, sinMarcar = 0,
    filtro = CONTADOR_RESERVARON, onFiltrar = null,
}) => {
    const tarjetas = [
        {
            clave: CONTADOR_RESERVARON,
            etiqueta: 'Reservaron',
            valor: reservaron,
            testid: 'contador-reservaron',
            ariaLabel: `Reservaron: ${reservaron}. Filtrar clases con reservas`,
        },
        {
            clave: CONTADOR_ASISTIERON,
            etiqueta: 'Asistieron',
            valor: asistieron,
            testid: 'contador-asistieron',
            ariaLabel: `Asistieron: ${asistieron}. Filtrar clases con al menos un alumno presente`,
        },
        {
            clave: CONTADOR_SIN_MARCAR,
            etiqueta: 'Sin marcar',
            valor: sinMarcar,
            testid: 'contador-sin-marcar',
            ariaLabel: `Sin marcar: ${sinMarcar}. Filtrar clases con alumnos pendientes de marcar`,
        },
    ];
    return (
        <div className="grid grid-cols-3 gap-2" data-testid="contadores-asistencia">
            {tarjetas.map((tarjeta) => {
                const activa = filtro === tarjeta.clave;
                return (
                    <button
                        key={tarjeta.clave}
                        type="button"
                        onClick={() => onFiltrar?.(tarjeta.clave)}
                        aria-pressed={activa}
                        aria-label={tarjeta.ariaLabel}
                        data-testid={tarjeta.testid}
                        className={`min-h-11 rounded-xl border px-3 py-3 text-left transition-colors focus:outline-none focus-visible:ring-2 focus-visible:ring-orange-500 ${activa
                            ? 'border-orange-500 bg-orange-500/10'
                            : 'border-zinc-800 bg-zinc-900 hover:border-orange-500/50 hover:bg-zinc-800/60'}`}
                    >
                        <p className={`${ETIQUETA} ${activa ? 'text-orange-300/80' : 'text-zinc-400'}`}>
                            {tarjeta.etiqueta}
                        </p>
                        <p className={`${NUMERO} ${activa ? 'text-orange-300' : 'text-zinc-100'}`}>
                            {tarjeta.valor}
                        </p>
                    </button>
                );
            })}
        </div>
    );
};

export default ContadoresAsistencia;
