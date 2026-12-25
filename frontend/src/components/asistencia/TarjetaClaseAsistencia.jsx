import React from 'react';
import { ChevronDown, ChevronUp } from 'lucide-react';
import { useAlumnosDeClase } from '../../hooks/queries';
import {
    esClaseTerminada, insigniaCercana, pendientesPrimero, resumenClase, sePuedeMarcar, sinCoach,
    textoSinMarcar,
} from '../../utils/asistenciaDia';
import BarraReservas from './BarraReservas';
import FilaAlumnoAsistencia from './FilaAlumnoAsistencia';

const hora = (clase) => String(clase?.hora_inicio || '').slice(0, 5);

/**
 * Tarjeta colapsable de UNA clase del día (pantalla Asistencia del admin).
 *
 * El detalle (alumnos) se pide SOLO al desplegarla (`enabled`): el día puede tener
 * varias clases y no tiene sentido bajar todas las listas de entrada. La lista del
 * día y sus contadores vienen de `GET /asistencia/clases-hoy`; las filas, de
 * `GET /asistencia/clases/{id}/alumnos` (que ahora trae vía y hora de la marca).
 *
 * Rediseño: `destacada` marca la clase más cercana (en curso o próxima) con borde
 * naranja (#f97316) e insignia "En curso" / "Próxima". Las clases NO terminadas
 * muestran la barra de reservas sobre el cupo (`cupo_maximo`) con el texto "14 de 20".
 *
 * "Sin coach": para el ADMIN es un botón tocable (alto mínimo 44 px) que abre "Asignar coach"
 * (`onAsignarCoach(clase)`) sin desplegar la tarjeta (`stopPropagation`). Para el coach u otro
 * rol sigue siendo la etiqueta de siempre. Cuando la clase ya tiene coach se muestra su nombre
 * (`clase.coach`, que viene de `GET /asistencia/clases-hoy`).
 */
const TarjetaClaseAsistencia = ({
    clase, abierta, onToggle, onMarcar, onDeshacer, onTodos,
    ocupadoReservaId = null, marcandoTodos = false, destacada = false,
    priorizarPendientes = false, puedeAsignarCoach = false, onAsignarCoach = null,
}) => {
    const detalleQ = useAlumnosDeClase(clase?.id, { enabled: Boolean(abierta) });
    const reservas = detalleQ.data?.reservas || [];
    // Con el filtro "Sin marcar" activo, los pendientes van primero en la lista.
    const reservasVisibles = priorizarPendientes ? pendientesPrimero(reservas) : reservas;
    const sePuede = sePuedeMarcar(clase);
    const pendientes = reservas.filter((r) => !r.asistio);
    const etiquetaPendientes = textoSinMarcar(clase);
    const terminada = esClaseTerminada(clase);
    const idDetalle = `clase-detalle-${clase.id}`;
    const asignarCoach = puedeAsignarCoach && Boolean(onAsignarCoach);
    // El encabezado es un `div role="button"` (no un <button>) para poder anidar el botón
    // "Sin coach" cuando el admin puede asignar: un <button> dentro de otro es HTML inválido.
    const alTeclearEncabezado = (evento) => {
        if (evento.target !== evento.currentTarget) return;
        if (evento.key === 'Enter' || evento.key === ' ') {
            evento.preventDefault();
            onToggle?.();
        }
    };

    return (
        <article
            className={`overflow-hidden rounded-2xl bg-zinc-900 ${destacada
                ? 'border-2 border-orange-500'
                : 'border border-zinc-800'}`}
            data-testid={`tarjeta-clase-${clase.id}`}
            data-destacada={destacada}
        >
            <div
                role="button"
                tabIndex={0}
                onClick={onToggle}
                onKeyDown={alTeclearEncabezado}
                aria-expanded={abierta}
                aria-controls={idDetalle}
                data-testid={`toggle-clase-${clase.id}`}
                className="flex min-h-14 w-full cursor-pointer items-start gap-3 px-4 py-3 text-left transition-colors hover:bg-zinc-800/40"
            >
                <div className="min-w-0 flex-1">
                    <p className="text-[15px] font-extrabold text-zinc-100">
                        <span className="tabular-nums">{hora(clase) || '--:--'}</span>
                        <span className="mx-1.5 text-zinc-600">·</span>
                        <span>{clase.disciplina_nombre || 'Clase'}</span>
                    </p>
                    <p className="mt-0.5 text-[12px] text-zinc-400">{resumenClase(clase)}</p>
                    {clase.coach && (
                        <p className="mt-0.5 text-[12px] text-zinc-400"
                            data-testid={`coach-clase-${clase.id}`}>
                            Coach: {clase.coach}
                        </p>
                    )}
                    {!terminada && (
                        <div className="mt-2 pr-1">
                            <BarraReservas clase={clase} testid={`barra-reservas-${clase.id}`} />
                        </div>
                    )}
                    <div className="mt-1.5 flex flex-wrap items-center gap-1.5">
                        {destacada && (
                            <span
                                data-testid={`insignia-cercana-${clase.id}`}
                                className="rounded-full border border-orange-500/60 bg-orange-500/15 px-2 py-0.5 text-[11px] font-bold text-orange-300"
                            >
                                {insigniaCercana(clase)}
                            </span>
                        )}
                        {etiquetaPendientes && (
                            <span className="rounded-full border border-orange-500/40 bg-orange-500/10 px-2 py-0.5 text-[10.5px] font-bold text-orange-300">
                                {etiquetaPendientes}
                            </span>
                        )}
                        {sinCoach(clase) && (asignarCoach ? (
                            <button
                                type="button"
                                data-testid={`sin-coach-${clase.id}`}
                                onClick={(evento) => {
                                    evento.stopPropagation();
                                    onAsignarCoach(clase);
                                }}
                                aria-label="Sin coach: asignar coach"
                                className="inline-flex min-h-11 items-center rounded-full border border-amber-500/60 bg-amber-500/15 px-3 text-[11px] font-bold text-amber-200 transition-colors hover:bg-amber-500/25"
                            >
                                Sin coach
                            </button>
                        ) : (
                            <span data-testid={`sin-coach-${clase.id}`}
                                className="rounded-full border border-amber-500/40 bg-amber-500/10 px-2 py-0.5 text-[10.5px] font-bold text-amber-300">
                                Sin coach
                            </span>
                        ))}
                    </div>
                </div>
                <span className="flex min-h-11 shrink-0 items-center gap-1 text-[12px] font-bold text-orange-300">
                    {abierta ? 'Ocultar' : 'Ver lista'}
                    {abierta ? <ChevronUp className="h-4 w-4" /> : <ChevronDown className="h-4 w-4" />}
                </span>
            </div>

            {abierta && (
                <div id={idDetalle} className="border-t border-zinc-800">
                    <div className="flex items-center justify-between gap-3 px-4 py-2.5">
                        <p className="text-[12px] font-semibold text-zinc-400">
                            {reservas.length > 0
                                ? `${reservas.length} ${reservas.length === 1 ? 'reserva' : 'reservas'}`
                                : 'Lista de alumnos'}
                        </p>
                        {sePuede && (
                            <button
                                type="button"
                                onClick={() => onTodos(pendientes.map((r) => r.reserva_id))}
                                disabled={marcandoTodos || pendientes.length === 0}
                                data-testid={`todos-asistieron-${clase.id}`}
                                className="min-h-11 rounded-lg border border-emerald-500/40 bg-emerald-500/10 px-3 text-[12px] font-bold text-emerald-300 transition-colors hover:bg-emerald-500/20 disabled:cursor-not-allowed disabled:opacity-50"
                            >
                                {marcandoTodos ? 'Marcando…' : 'Todos asistieron'}
                            </button>
                        )}
                    </div>

                    {detalleQ.isPending ? (
                        <div className="flex justify-center py-8">
                            <div className="h-7 w-7 animate-spin rounded-full border-4 border-orange-500 border-t-transparent" />
                        </div>
                    ) : detalleQ.isError ? (
                        <p className="px-4 py-5 text-[12.5px] text-red-300">
                            {detalleQ.error?.response?.data?.detail
                                || 'No pudimos cargar los alumnos de la clase.'}
                        </p>
                    ) : reservas.length === 0 ? (
                        <p className="px-4 py-5 text-[12.5px] text-zinc-500">
                            Esta clase no tiene reservas activas.
                        </p>
                    ) : (
                        <ul>
                            {reservasVisibles.map((reserva) => (
                                <FilaAlumnoAsistencia
                                    key={reserva.reserva_id}
                                    reserva={reserva}
                                    esFutura={!sePuede}
                                    ocupado={ocupadoReservaId === reserva.reserva_id}
                                    onMarcar={(r) => onMarcar(r, clase)}
                                    onDeshacer={(r) => onDeshacer(r, clase)}
                                />
                            ))}
                        </ul>
                    )}
                </div>
            )}
        </article>
    );
};

export default TarjetaClaseAsistencia;

