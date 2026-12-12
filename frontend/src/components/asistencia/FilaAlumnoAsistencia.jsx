import React from 'react';
import {
    estadoFila, etiquetaMarcaManual, horaDeMarca, puedeDeshacer,
} from '../../utils/asistenciaDia';

const BOTON_44 = 'min-h-11 rounded-lg px-3.5 text-[12px] font-bold transition-colors disabled:opacity-50 disabled:cursor-not-allowed';

/**
 * Una fila de alumno con reserva (mínimo 56 px de alto).
 *
 * El chip de la derecha depende de la marca, no de un toggle local:
 *   QR -> chip azul no editable (la vía del alumno manda);
 *   admin/coach -> chip gris con "deshacer" (solo marcas manuales);
 *   sin marcar (o marcada como ausente) -> botón naranja "Marcar";
 *   clase por venir -> chip "Reservó".
 * Los botones son reales y miden 44 px para el celular.
 */
const FilaAlumnoAsistencia = ({
    reserva, esFutura = false, ocupado = false, onMarcar, onDeshacer,
}) => {
    const estado = estadoFila(reserva, { esFutura });
    const nombre = reserva?.nombre || 'Alumno';
    return (
        <li className="flex min-h-14 items-center gap-3 border-t border-zinc-800 px-4 py-2"
            data-testid={`alumno-${reserva?.reserva_id}`}>
            <span className="min-w-0 flex-1 truncate text-[14px] font-semibold text-zinc-100">
                {nombre}
            </span>

            <div className="flex shrink-0 flex-wrap items-center justify-end gap-1.5">
                {estado === 'qr' && (
                    <span className="whitespace-nowrap rounded-full border border-sky-500/40 bg-sky-500/10 px-2.5 py-1 text-[11px] font-bold text-sky-300"
                        title="Asistencia registrada por el alumno con el QR del box">
                        QR {horaDeMarca(reserva.asistencia_marcada_at)}
                    </span>
                )}

                {estado === 'manual' && (
                    <>
                        <span className="whitespace-nowrap rounded-full border border-zinc-700 bg-zinc-800 px-2.5 py-1 text-[11px] font-bold text-zinc-300">
                            {etiquetaMarcaManual(reserva.asistencia_via)}
                        </span>
                        {puedeDeshacer(reserva.asistencia_via) && (
                            <button
                                type="button"
                                onClick={() => onDeshacer(reserva)}
                                disabled={ocupado}
                                data-testid={`deshacer-${reserva.reserva_id}`}
                                aria-label={`Deshacer la asistencia de ${nombre}`}
                                className={`${BOTON_44} border border-zinc-700 bg-zinc-900 text-zinc-300 hover:border-red-500/60 hover:text-red-300`}
                            >
                                deshacer
                            </button>
                        )}
                    </>
                )}

                {estado === 'ausente' && (
                    <>
                        <span className="whitespace-nowrap rounded-full border border-zinc-700 bg-zinc-800 px-2.5 py-1 text-[11px] font-bold text-zinc-400">
                            No asistió
                        </span>
                        <button
                            type="button"
                            onClick={() => onMarcar(reserva)}
                            disabled={ocupado}
                            data-testid={`marcar-${reserva.reserva_id}`}
                            aria-label={`Marcar como presente a ${nombre}`}
                            className={`${BOTON_44} bg-orange-500 text-white hover:bg-orange-600`}
                        >
                            Marcar
                        </button>
                    </>
                )}

                {estado === 'sin_marcar' && (
                    <button
                        type="button"
                        onClick={() => onMarcar(reserva)}
                        disabled={ocupado}
                        data-testid={`marcar-${reserva.reserva_id}`}
                        aria-label={`Marcar como presente a ${nombre}`}
                        className={`${BOTON_44} bg-orange-500 text-white hover:bg-orange-600`}
                    >
                        Marcar
                    </button>
                )}

                {estado === 'reservo' && (
                    <span className="whitespace-nowrap rounded-full border border-zinc-700 bg-zinc-900 px-2.5 py-1 text-[11px] font-bold text-zinc-400">
                        Reservó
                    </span>
                )}
            </div>
        </li>
    );
};

export default FilaAlumnoAsistencia;
