import React, { useMemo, useState } from 'react';
import { useAsignarCoachClase, useCoachDisciplinas, useUsuariosPorRol } from '../../hooks/queries';
import {
    coachesDeDisciplina, esCoberturaCoach, otrosCoaches,
} from '../../utils/asistenciaDia';

const hora = (clase) => String(clase?.hora_inicio || '').slice(0, 5);

/**
 * Hoja inferior (celular) / modal centrado (escritorio) para asignar coach a UNA clase.
 *
 * Reutiliza las consultas que ya existen: `GET /usuarios/?rol=coach` (padrón de coaches del
 * box) y `GET /coach-disciplinas` (relaciones coach↔disciplina). Por defecto lista SOLO los
 * coaches activos de la disciplina de la clase; "Ver otros coaches" muestra el resto de los
 * coaches activos. Si el admin elige uno de otra disciplina se envía con `modo_emergencia=true`
 * (la API lo permite y deja auditoría en `cobertura_emergencia`), avisando antes de confirmar.
 *
 * El PUT es parcial (`{ coach_id }` sobre `PUT /api/v1/clases/{id}`). Si el backend rechaza
 * (cruce de horario 409, coach/disciplina 403, etc.) se muestra el `detail` que devuelve la API.
 */
const OpcionCoach = ({ coach, elegido, deshabilitado, onElegir }) => (
    <button
        type="button"
        data-testid={`coach-opcion-${coach.id}`}
        aria-pressed={elegido}
        onClick={() => onElegir(coach)}
        disabled={deshabilitado}
        className={`flex min-h-11 w-full items-center justify-between gap-3 rounded-xl border px-3 text-left text-sm font-semibold transition-colors disabled:opacity-50 ${
            elegido
                ? 'border-orange-500 bg-orange-500/10 text-orange-200'
                : 'border-zinc-700 bg-zinc-950 text-zinc-200 hover:border-zinc-500'
        }`}
    >
        <span>{coach.nombre}</span>
        {elegido && <span className="text-[11px] font-bold text-orange-300">Elegido</span>}
    </button>
);

const ModalAsignarCoach = ({ clase, onCerrar, onAsignado }) => {
    const coachesQ = useUsuariosPorRol('coach');
    const relacionesQ = useCoachDisciplinas();
    const asignar = useAsignarCoachClase();

    const [seleccionado, setSeleccionado] = useState(null);
    const [verOtros, setVerOtros] = useState(false);
    const [error, setError] = useState('');

    const coaches = useMemo(() => coachesQ.data || [], [coachesQ.data]);
    const relaciones = useMemo(() => relacionesQ.data || [], [relacionesQ.data]);
    const disciplinaId = clase?.disciplina_id;
    const deLaDisciplina = useMemo(
        () => coachesDeDisciplina(coaches, relaciones, disciplinaId),
        [coaches, relaciones, disciplinaId],
    );
    const otros = useMemo(
        () => otrosCoaches(coaches, relaciones, disciplinaId),
        [coaches, relaciones, disciplinaId],
    );
    const cargando = coachesQ.isPending || relacionesQ.isPending;
    const errorCarga = (coachesQ.isError || relacionesQ.isError)
        ? 'No pudimos cargar los coaches. Intenta de nuevo.'
        : '';
    const cobertura = esCoberturaCoach(seleccionado, coaches, relaciones, disciplinaId);
    const elegido = coaches.find((c) => String(c.id) === String(seleccionado)) || null;

    const elegir = (coach) => {
        setSeleccionado(coach.id);
        setError('');
    };

    const confirmar = async () => {
        if (seleccionado === null) return;
        setError('');
        try {
            await asignar.mutateAsync({
                claseId: clase.id,
                coachId: Number(seleccionado),
                modoEmergencia: cobertura,
            });
            onAsignado?.(elegido);
        } catch (e) {
            setError(e?.response?.data?.detail || 'No se pudo asignar el coach.');
        }
    };

    return (
        <div
            className="fixed inset-0 z-50 flex items-end justify-center bg-black/60 p-0 sm:items-center sm:p-4"
            role="dialog"
            aria-modal="true"
            aria-labelledby="asignar-coach-titulo"
            data-testid="modal-asignar-coach"
            onClick={onCerrar}
        >
            <div
                className="max-h-[85vh] w-full overflow-y-auto rounded-t-2xl border border-zinc-800 bg-zinc-900 p-5 sm:max-w-md sm:rounded-2xl"
                onClick={(evento) => evento.stopPropagation()}
            >
                <div className="flex items-start justify-between gap-3">
                    <div className="min-w-0">
                        <h2 id="asignar-coach-titulo" className="text-base font-extrabold text-zinc-100">
                            Asignar coach
                        </h2>
                        <p className="mt-0.5 truncate text-[12.5px] text-zinc-400">
                            <span className="tabular-nums">{hora(clase) || '--:--'}</span>
                            <span className="mx-1.5 text-zinc-600">·</span>
                            <span>{clase?.disciplina_nombre || 'Clase'}</span>
                        </p>
                    </div>
                    <button
                        type="button"
                        onClick={onCerrar}
                        data-testid="asignar-coach-cerrar"
                        className="min-h-11 shrink-0 rounded-lg px-3 text-[12.5px] font-bold text-zinc-300 hover:bg-zinc-800"
                    >
                        Cerrar
                    </button>
                </div>

                {cargando ? (
                    <div className="flex justify-center py-10">
                        <div className="h-8 w-8 animate-spin rounded-full border-4 border-orange-500 border-t-transparent" />
                    </div>
                ) : errorCarga ? (
                    <p className="mt-4 text-[13px] text-red-300" role="alert">{errorCarga}</p>
                ) : (
                    <div className="mt-4 space-y-4">
                        <section>
                            <p className="text-[11px] font-bold uppercase tracking-wide text-zinc-500">
                                Coaches de esta disciplina
                            </p>
                            {deLaDisciplina.length === 0 ? (
                                <p className="mt-2 text-[13px] text-zinc-400"
                                    data-testid="sin-coaches-disciplina">
                                    Esta disciplina no tiene coaches asignados
                                </p>
                            ) : (
                                <ul className="mt-2 space-y-2">
                                    {deLaDisciplina.map((coach) => (
                                        <li key={coach.id}>
                                            <OpcionCoach
                                                coach={coach}
                                                elegido={String(seleccionado) === String(coach.id)}
                                                deshabilitado={asignar.isPending}
                                                onElegir={elegir}
                                            />
                                        </li>
                                    ))}
                                </ul>
                            )}
                        </section>

                        <section>
                            {!verOtros ? (
                                <button
                                    type="button"
                                    onClick={() => setVerOtros(true)}
                                    data-testid="ver-otros-coaches"
                                    className="min-h-11 text-[13px] font-bold text-orange-300 hover:text-orange-200"
                                >
                                    Ver otros coaches
                                </button>
                            ) : (
                                <>
                                    <div className="flex items-center justify-between gap-2">
                                        <p className="text-[11px] font-bold uppercase tracking-wide text-zinc-500">
                                            Otros coaches del box
                                        </p>
                                        <button
                                            type="button"
                                            onClick={() => setVerOtros(false)}
                                            data-testid="ocultar-otros-coaches"
                                            className="min-h-11 shrink-0 px-2 text-[12px] font-semibold text-zinc-400 hover:text-zinc-200"
                                        >
                                            Ocultar
                                        </button>
                                    </div>
                                    {otros.length === 0 ? (
                                        <p className="mt-1 text-[13px] text-zinc-500">
                                            No hay otros coaches activos.
                                        </p>
                                    ) : (
                                        <ul className="mt-1 space-y-2">
                                            {otros.map((coach) => (
                                                <li key={coach.id}>
                                                    <OpcionCoach
                                                        coach={coach}
                                                        elegido={String(seleccionado) === String(coach.id)}
                                                        deshabilitado={asignar.isPending}
                                                        onElegir={elegir}
                                                    />
                                                </li>
                                            ))}
                                        </ul>
                                    )}
                                </>
                            )}
                        </section>

                        {cobertura && (
                            <p
                                className="rounded-xl border border-amber-500/40 bg-amber-500/10 px-3 py-2 text-[12.5px] font-medium text-amber-200"
                                data-testid="aviso-cobertura"
                            >
                                Este coach no es de esta disciplina. Quedará registrado como cobertura.
                            </p>
                        )}

                        {error && (
                            <p
                                className="rounded-xl border border-red-500/40 bg-red-500/10 px-3 py-2 text-[12.5px] font-medium text-red-200"
                                role="alert"
                                data-testid="asignar-coach-error"
                            >
                                {error}
                            </p>
                        )}

                        <div className="flex gap-2 pt-1">
                            <button
                                type="button"
                                onClick={onCerrar}
                                data-testid="asignar-coach-cancelar"
                                className="min-h-11 flex-1 rounded-xl border border-zinc-700 bg-zinc-900 text-sm font-semibold text-zinc-200"
                            >
                                Cancelar
                            </button>
                            <button
                                type="button"
                                onClick={confirmar}
                                disabled={seleccionado === null || asignar.isPending}
                                data-testid="asignar-coach-confirmar"
                                className="min-h-11 flex-1 rounded-xl bg-orange-500 text-sm font-bold text-white disabled:opacity-40"
                            >
                                {asignar.isPending ? 'Asignando…' : 'Asignar'}
                            </button>
                        </div>
                    </div>
                )}
            </div>
        </div>
    );
};

export default ModalAsignarCoach;
