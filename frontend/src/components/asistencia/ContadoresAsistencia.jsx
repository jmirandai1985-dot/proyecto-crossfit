import React from 'react';

/**
 * Los tres contadores de la pantalla Asistencia. Se recalculan con el filtro de
 * disciplina en `contadoresDeClases` (lógica pura, con test propio).
 *
 * Rediseño: etiqueta a 13 px y número a 30 px (antes 11 px / 24 px). "Reservaron" es
 * pinchable (`onIrACercana`): baja hasta la clase más cercana y la abre. "Asistieron"
 * y "Sin marcar" quedan como datos, sin acción. Todo mide al menos 44 px de alto para
 * el celular; "Sin marcar" sigue siendo el único resaltado (la cola de trabajo).
 */
const ETIQUETA = 'text-[13px] font-semibold uppercase tracking-wide';
const NUMERO = 'mt-1 text-[30px] leading-none font-extrabold tabular-nums';

const ContadoresAsistencia = ({
    reservaron = 0, asistieron = 0, sinMarcar = 0, onIrACercana = null,
}) => {
    const puedeIr = typeof onIrACercana === 'function';
    return (
        <div className="grid grid-cols-3 gap-2" data-testid="contadores-asistencia">
            {puedeIr ? (
                <button
                    type="button"
                    onClick={onIrACercana}
                    data-testid="contador-reservaron"
                    aria-label={`Reservaron: ${reservaron}. Ir a la clase más cercana`}
                    className="min-h-11 rounded-xl border border-zinc-800 bg-zinc-900 px-3 py-3 text-left transition-colors hover:border-orange-500/50 hover:bg-zinc-800/60 focus:outline-none focus-visible:ring-2 focus-visible:ring-orange-500"
                >
                    <p className={`${ETIQUETA} text-zinc-400`}>Reservaron</p>
                    <p className={`${NUMERO} text-zinc-100`}>{reservaron}</p>
                </button>
            ) : (
                <div className="min-h-11 rounded-xl border border-zinc-800 bg-zinc-900 px-3 py-3">
                    <p className={`${ETIQUETA} text-zinc-400`}>Reservaron</p>
                    <p className={`${NUMERO} text-zinc-100`}>{reservaron}</p>
                </div>
            )}
            <div className="min-h-11 rounded-xl border border-zinc-800 bg-zinc-900 px-3 py-3">
                <p className={`${ETIQUETA} text-zinc-400`}>Asistieron</p>
                <p className={`${NUMERO} text-zinc-100`}>{asistieron}</p>
            </div>
            <div className="min-h-11 rounded-xl border border-orange-500/40 bg-orange-500/10 px-3 py-3">
                <p className={`${ETIQUETA} text-orange-300/80`}>Sin marcar</p>
                <p className={`${NUMERO} text-orange-300`}>{sinMarcar}</p>
            </div>
        </div>
    );
};

export default ContadoresAsistencia;
