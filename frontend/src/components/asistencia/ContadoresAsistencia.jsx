import React from 'react';

/**
 * Los tres contadores de la pantalla Asistencia. Se recalculan con el filtro de
 * disciplina en `contadoresDeClases` (lógica pura, con test propio).
 * "Sin marcar" es el único resaltado: es la cola de trabajo del admin.
 */
const ContadoresAsistencia = ({ reservaron = 0, asistieron = 0, sinMarcar = 0 }) => (
    <div className="grid grid-cols-3 gap-2" data-testid="contadores-asistencia">
        <div className="rounded-xl border border-zinc-800 bg-zinc-900 px-3 py-3">
            <p className="text-[11px] font-semibold uppercase tracking-wide text-zinc-500">
                Reservaron
            </p>
            <p className="mt-1 text-2xl font-extrabold tabular-nums text-zinc-100">{reservaron}</p>
        </div>
        <div className="rounded-xl border border-zinc-800 bg-zinc-900 px-3 py-3">
            <p className="text-[11px] font-semibold uppercase tracking-wide text-zinc-500">
                Asistieron
            </p>
            <p className="mt-1 text-2xl font-extrabold tabular-nums text-zinc-100">{asistieron}</p>
        </div>
        <div className="rounded-xl border border-orange-500/40 bg-orange-500/10 px-3 py-3">
            <p className="text-[11px] font-semibold uppercase tracking-wide text-orange-300/80">
                Sin marcar
            </p>
            <p className="mt-1 text-2xl font-extrabold tabular-nums text-orange-300">{sinMarcar}</p>
        </div>
    </div>
);

export default ContadoresAsistencia;
