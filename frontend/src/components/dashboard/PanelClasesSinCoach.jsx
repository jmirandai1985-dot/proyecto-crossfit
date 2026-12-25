/**
 * Panel "Clases de hoy sin coach" (hoja inferior en celular, modal centrado en escritorio).
 *
 * POR QUÉ EXISTE: el aviso "N clases de hoy sin coach" del Dashboard y del Inicio móvil
 * llevaba a `/admin/asistencia`, que sólo lista clases CON reservas: esas clases quedan
 * vacías y el admin no tenía dónde asignar coach. Ahora el aviso abre este panel con las
 * clases sin coach de HOY y, por clase, los coaches que están LIBRES a esa hora; un toque
 * en un coach pide una confirmación corta y asigna.
 *
 * MISMAS REGLAS QUE EL RESTO DEL PANEL (no hay definiciones nuevas):
 *   · las filas son `clasesSinCoach(clases)`, que usa `sinCoachPorCubrir` (exige coach, no
 *     lo tiene y NO está terminada) — la MISMA regla del contador del aviso, así el número
 *     y la cantidad de filas siempre coinciden. Una clase ya terminada sin coach no cuenta
 *     acá (en la pantalla Asistencia sí se le puede asignar coach, con `sinCoach`);
 *   · "libre" lo decide `coachesLibresParaClase` (utils/asistenciaDia.js): coaches activos
 *     sin otra clase de hoy cuyo horario se solape. Los de la disciplina de la clase van
 *     primero y el resto bajo "Otros coaches";
 *   · elegir uno de otra disciplina avisa antes y viaja con `modo_emergencia=true`
 *     (cobertura), igual que `ModalAsignarCoach`;
 *   · el PUT es `useAsignarCoachClase` (`{ coach_id }`), que invalida `['clases']` y
 *     `['asistencia']`: al asignar, la fila sale de la lista, baja el contador del aviso y
 *     el panel se actualiza solo (las dos pantallas leen `useClasesAsistenciaHoy`, que
 *     cuelga de `['asistencia']`);
 *   · si la API rechaza (409 cruce de horario, 403 coach/disciplina, ...) se muestra su
 *     `detail` dentro del panel, sin cerrarlo.
 *
 * Accesibilidad: `role="dialog"`, nombre accesible, foco inicial en "Cerrar", Escape cierra
 * y todos los controles tienen 44 px de alto (`min-h-11`). Sin emojis ni voseo.
 */
import React, { useEffect, useMemo, useRef, useState } from 'react';
import { Clock } from 'lucide-react';
import { useAsignarCoachClase, useCoachDisciplinas, useUsuariosPorRol } from '../../hooks/queries';
import {
    clasesSinCoach, coachesDeDisciplina, coachesLibresParaClase, horaInicioCorta,
    rangoHorario,
} from '../../utils/asistenciaDia';
// Mismo botón de coach que la hoja "Asignar coach" de Asistencia (acá con `variante="suave"`,
// más chico y con el borde más tenue, para que los coaches se lean como opciones de la clase).
import OpcionCoach from '../asistencia/OpcionCoach';

/** Estado vacío: ya no queda ninguna clase de hoy esperando coach. */
export const MENSAJE_TODAS_CON_COACH = 'Todas las clases de hoy tienen coach';
/** Fila sin nadie disponible: ningún coach activo está libre a esa hora. */
export const MENSAJE_SIN_LIBRES = 'Sin coaches libres a esta hora';
/** Separador de los coaches que no son de la disciplina de la clase. */
export const TITULO_OTROS = 'Otros coaches';

/**
 * Una clase sin coach: disciplina y horario, sus coaches LIBRES y la confirmación corta.
 * `libres` ya viene con los de la disciplina primero (`coachesLibresParaClase`).
 */
const FilaClaseSinCoach = ({
    clase, libres, idsDisciplina, confirmar, asignando, onElegir, onConfirmar, onCancelar,
}) => {
    const deLaDisciplina = libres.filter((coach) => idsDisciplina.has(String(coach.id)));
    const otros = libres.filter((coach) => !idsDisciplina.has(String(coach.id)));
    const enConfirmacion = confirmar
        ? libres.find((coach) => String(coach.id) === String(confirmar.coachId)) || null
        : null;
    const cobertura = Boolean(enConfirmacion) && !idsDisciplina.has(String(enConfirmacion.id));
    const opcion = (coach) => (
        <li key={coach.id}>
            <OpcionCoach
                coach={coach}
                testid={`sin-coach-${clase.id}-coach-${coach.id}`}
                variante="suave"
                elegido={Boolean(enConfirmacion) && String(enConfirmacion.id) === String(coach.id)}
                deshabilitado={asignando}
                onElegir={onElegir}
            />
        </li>
    );
    return (
        <li data-testid={`sin-coach-clase-${clase.id}`}
            className="overflow-hidden rounded-xl border border-zinc-800 bg-zinc-950">
            {/* ENCABEZADO: disciplina (etiqueta naranja) y horario (pastilla con reloj). Es la
                zona que se escanea primero para ubicar la clase; el padding de la tarjeta
                vive acá y en el cuerpo, no en el <li>. El nombre de la disciplina NO se corta
                con "..." (break-words): si no cabe baja a dos líneas y la etiqueta crece en
                alto; la pastilla de la hora (shrink-0) queda centrada al lado. */}
            <div className="flex items-center justify-between gap-2 border-l-4 border-orange-500 bg-zinc-900 p-3">
                <span className="min-w-0 break-words rounded-lg bg-orange-600 px-2.5 py-1.5 text-base font-bold leading-tight text-white">
                    {clase.disciplina_nombre || 'Clase'}
                </span>
                <span className="flex shrink-0 items-center gap-1.5 rounded-lg border border-zinc-500 bg-zinc-950 px-2.5 py-1.5 text-[15px] font-semibold tabular-nums text-zinc-100">
                    <Clock className="h-[18px] w-[18px] text-orange-400" aria-hidden="true" />
                    {rangoHorario(clase)}
                </span>
            </div>
            {/* CUERPO: los coaches quedan como OPCIONES de esta clase (sangría a la izquierda). */}
            <div className="space-y-2 p-3 pl-6">
                {libres.length === 0 ? (
                    <p className="text-[13px] text-zinc-400"
                        data-testid={`sin-coach-sin-libres-${clase.id}`}>
                        {MENSAJE_SIN_LIBRES}
                    </p>
                ) : (
                    <div className="space-y-2">
                        {deLaDisciplina.length > 0 && (
                            <ul className="space-y-2">{deLaDisciplina.map(opcion)}</ul>
                        )}
                        {otros.length > 0 && (
                            <div>
                                <p className="text-[11px] font-bold uppercase tracking-wide text-zinc-500">
                                    {TITULO_OTROS}
                                </p>
                                <ul className="mt-1 space-y-2">{otros.map(opcion)}</ul>
                            </div>
                        )}
                    </div>
                )}
                {enConfirmacion && (
                    <div className="space-y-2 rounded-xl border border-orange-500/40 bg-orange-500/10 p-3"
                        data-testid={`sin-coach-confirmar-${clase.id}`}>
                        <p className="text-[13px] font-semibold text-orange-100">
                            {`Asignar a ${enConfirmacion.nombre} en ${clase.disciplina_nombre || 'Clase'} ${horaInicioCorta(clase)}`}
                        </p>
                        {cobertura && (
                            <p className="rounded-lg border border-amber-500/40 bg-amber-500/10 px-2 py-1.5 text-[12px] font-medium text-amber-200"
                                data-testid={`sin-coach-cobertura-${clase.id}`}>
                                Este coach no es de esta disciplina. Quedará registrado como cobertura.
                            </p>
                        )}
                        <div className="flex gap-2">
                            <button type="button" onClick={onCancelar} disabled={asignando}
                                data-testid={`sin-coach-cancelar-${clase.id}`}
                                className="min-h-11 flex-1 rounded-xl border border-zinc-700 bg-zinc-900 text-sm font-semibold text-zinc-200">
                                Cancelar
                            </button>
                            <button type="button" onClick={() => onConfirmar(enConfirmacion, cobertura)}
                                disabled={asignando}
                                data-testid={`sin-coach-asignar-${clase.id}`}
                                className="min-h-11 flex-1 rounded-xl bg-orange-500 text-sm font-bold text-white disabled:opacity-40">
                                {asignando ? 'Asignando…' : 'Asignar'}
                            </button>
                        </div>
                    </div>
                )}
            </div>
        </li>
    );
};

/** Ids (texto) de los coaches de la disciplina de la clase: separa "Otros coaches". */
const idsDisciplinaDeClase = (clase, coaches, relaciones) => new Set(
    coachesDeDisciplina(coaches, relaciones, clase?.disciplina_id)
        .map((coach) => String(coach.id)),
);

const PanelClasesSinCoach = ({ clases = [], onCerrar }) => {
    const coachesQ = useUsuariosPorRol('coach');
    const relacionesQ = useCoachDisciplinas();
    const asignar = useAsignarCoachClase();

    // Coach elegido a la espera de confirmar: `{ claseId, coachId }` (uno a la vez).
    const [confirmar, setConfirmar] = useState(null);
    const [error, setError] = useState('');
    const [aviso, setAviso] = useState('');
    const cerrarRef = useRef(null);
    // `onCerrar` llega como función nueva en cada render de la pantalla; el listener de
    // Escape se registra UNA vez y lee la última por ref (si no, el foco saltaría solo).
    const onCerrarRef = useRef(onCerrar);
    useEffect(() => {
        onCerrarRef.current = onCerrar;
    }, [onCerrar]);

    const coaches = useMemo(() => coachesQ.data || [], [coachesQ.data]);
    const relaciones = useMemo(() => relacionesQ.data || [], [relacionesQ.data]);
    // Las MISMAS filas que cuenta el aviso: `sinCoach`, ordenadas por hora de inicio.
    const pendientes = useMemo(() => clasesSinCoach(clases), [clases]);
    const cargando = coachesQ.isPending || relacionesQ.isPending;
    const errorCarga = (coachesQ.isError || relacionesQ.isError)
        ? 'No pudimos cargar los coaches. Intenta de nuevo.'
        : '';

    // Foco inicial en "Cerrar" (a un toque/tecla) y cierre con Escape.
    useEffect(() => {
        cerrarRef.current?.focus();
        const onKey = (evento) => {
            if (evento.key === 'Escape') onCerrarRef.current?.();
        };
        window.addEventListener('keydown', onKey);
        return () => window.removeEventListener('keydown', onKey);
    }, []);

    const elegir = (clase, coach) => {
        setError('');
        setAviso('');
        setConfirmar({ claseId: clase.id, coachId: coach.id });
    };

    /** Confirma y asigna. `cobertura` = el coach no es de la disciplina (modo_emergencia). */
    const asignarElegido = async (clase, coach, cobertura) => {
        setError('');
        setAviso('');
        try {
            await asignar.mutateAsync({
                claseId: clase.id,
                coachId: Number(coach.id),
                modoEmergencia: cobertura,
            });
            setConfirmar(null);
            setAviso(`Coach asignado: ${coach.nombre} en ${clase.disciplina_nombre || 'Clase'} ${horaInicioCorta(clase)}.`);
        } catch (e) {
            // 409 cruce de horario, 403 coach/disciplina, etc.: se muestra el texto de la API.
            setError(e?.response?.data?.detail || 'No se pudo asignar el coach.');
        }
    };

    return (
        <div
            className="fixed inset-0 z-50 flex items-end justify-center bg-black/60 p-0 sm:items-center sm:p-4"
            role="dialog"
            aria-modal="true"
            aria-label="Clases de hoy sin coach"
            data-testid="panel-clases-sin-coach"
            onClick={onCerrar}
        >
            <div
                className="max-h-[85vh] w-full overflow-y-auto rounded-t-2xl border border-zinc-800 bg-zinc-900 p-5 sm:max-w-lg sm:rounded-2xl"
                onClick={(evento) => evento.stopPropagation()}
            >
                <div className="flex items-start justify-between gap-3">
                    <div className="min-w-0">
                        <h2 className="text-base font-extrabold text-zinc-100">
                            Clases de hoy sin coach
                        </h2>
                        <p className="mt-0.5 text-[12.5px] text-zinc-400">
                            {pendientes.length === 0
                                ? 'No queda ninguna por asignar'
                                : `${pendientes.length} ${pendientes.length === 1 ? 'clase' : 'clases'} esperando coach`}
                        </p>
                    </div>
                    <button
                        type="button"
                        ref={cerrarRef}
                        onClick={onCerrar}
                        data-testid="panel-sin-coach-cerrar"
                        className="min-h-11 shrink-0 rounded-lg px-3 text-[12.5px] font-bold text-zinc-300 hover:bg-zinc-800"
                    >
                        Cerrar
                    </button>
                </div>

                {error && (
                    <p
                        className="mt-3 rounded-xl border border-red-500/40 bg-red-500/10 px-3 py-2 text-[12.5px] font-medium text-red-200"
                        role="alert"
                        data-testid="panel-sin-coach-error"
                    >
                        {error}
                    </p>
                )}
                {aviso && (
                    <p
                        className="mt-3 rounded-xl border border-emerald-500/40 bg-emerald-500/10 px-3 py-2 text-[12.5px] font-medium text-emerald-200"
                        data-testid="panel-sin-coach-ok"
                    >
                        {aviso}
                    </p>
                )}

                {pendientes.length === 0 ? (
                    <p
                        className="mt-4 text-[13px] font-semibold text-zinc-200"
                        data-testid="panel-sin-coach-vacio"
                    >
                        {MENSAJE_TODAS_CON_COACH}
                    </p>
                ) : cargando ? (
                    <div className="flex justify-center py-10">
                        <div className="h-8 w-8 animate-spin rounded-full border-4 border-orange-500 border-t-transparent" />
                    </div>
                ) : errorCarga ? (
                    <p
                        className="mt-4 text-[13px] text-red-300"
                        role="alert"
                        data-testid="panel-sin-coach-error-carga"
                    >
                        {errorCarga}
                    </p>
                ) : (
                    <ul className="mt-4 space-y-3" data-testid="panel-sin-coach-lista">
                        {pendientes.map((clase) => (
                            <FilaClaseSinCoach
                                key={clase.id}
                                clase={clase}
                                // Coaches LIBRES a la hora de la clase (los de su disciplina, primero).
                                libres={coachesLibresParaClase(clase, clases, coaches, relaciones)}
                                idsDisciplina={idsDisciplinaDeClase(clase, coaches, relaciones)}
                                confirmar={String(confirmar?.claseId) === String(clase.id)
                                    ? confirmar : null}
                                asignando={asignar.isPending}
                                onElegir={(coach) => elegir(clase, coach)}
                                onConfirmar={(coach, cobertura) => asignarElegido(clase, coach, cobertura)}
                                onCancelar={() => setConfirmar(null)}
                            />
                        ))}
                    </ul>
                )}
            </div>
        </div>
    );
};

export default PanelClasesSinCoach;

