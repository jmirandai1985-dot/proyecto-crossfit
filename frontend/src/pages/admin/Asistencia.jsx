import React, { useMemo, useState } from 'react';
import Layout from '../../components/Layout';
import ModalAgregarSinReserva from '../../components/ModalAgregarSinReserva';
import Toast from '../../components/Toast';
import FiltroDisciplinas from '../../components/asistencia/FiltroDisciplinas';
import ContadoresAsistencia from '../../components/asistencia/ContadoresAsistencia';
import ModalAsignarCoach from '../../components/asistencia/ModalAsignarCoach';
import TarjetaClaseAsistencia from '../../components/asistencia/TarjetaClaseAsistencia';
import { useAuth } from '../../context/AuthContext';
import {
    useClasesAsistenciaHoy, useConfirmarAsistenciaClase, useDesmarcarAsistenciaReserva,
} from '../../hooks/queries';
import {
    CONTADOR_RESERVARON, CONTADOR_SIN_MARCAR, MENSAJE_SIN_RESERVAS, TODAS,
    alternarFiltroContador, claseMasCercana, clasesConReservas, contadoresDeClases,
    disciplinasDeClases, filtrarPorContador, filtrarPorDisciplina, ordenarClasesDia,
    tituloFecha,
} from '../../utils/asistenciaDia';

const AVISO_MS = 3200;

const mensajeDeError = (error, porDefecto) => (
    error?.response?.data?.detail || porDefecto
);

/**
 * Pantalla única de Asistencia del día (admin).
 *
 * Reemplaza la mezcla anterior: acá se ve quién reservó, quién llegó (QR o marca
 * manual) y quién sigue sin marcar, por disciplina y por clase, sin abrir modales
 * para marcar. "Todos asistieron" y "deshacer" usan los endpoints existentes
 * (`POST /asistencia/clases/{id}/confirmar` y `POST /asistencia/reservas/{id}/desmarcar`).
 *
 * Refresco: 45 s solo con la pestaña visible (React Query pausa el intervalo cuando
 * la ventana queda en segundo plano). Marcar/deshacer es optimista en `queries.js`.
 *
 * Rediseño: las clases activas (en curso o próximas) van primero, con la más cercana
 * ABIERTA por defecto, borde naranja e insignia; las terminadas van al final plegadas
 * bajo "Terminadas hoy (N)". El orden y la selección salen de `utils/asistenciaDia`.
 *
 * Asignar coach: sólo el ADMIN ve la insignia "Sin coach" como botón; al tocarla se abre
 * `ModalAsignarCoach` (hoja inferior en celular) y se asigna con el PUT parcial de la clase.
 * El hook invalida `['clases']` y `['asistencia']`: la tarjeta muestra al coach y desaparece la
 * insignia, igual que el aviso "clases de hoy sin coach" del Dashboard y del Inicio móvil.
 */
const AdminAsistencia = () => {
    const { rol } = useAuth();
    const esAdmin = rol === 'administrador' || rol === 'admin';
    const clasesQ = useClasesAsistenciaHoy({ autoRefrescoMs: 45_000 });
    const confirmar = useConfirmarAsistenciaClase();
    const desmarcar = useDesmarcarAsistenciaReserva();

    const [disciplina, setDisciplina] = useState(TODAS);
    // Filtro por contador: "Reservaron" (por defecto = clases con reservas),
    // "Asistieron" (al menos un presente) o "Sin marcar" (alumnos pendientes).
    // Se combina con el filtro de disciplina.
    const [filtroContador, setFiltroContador] = useState(CONTADOR_RESERVARON);
    // Despliegues por clase, guardados POR FILTRO: al cambiar de disciplina o de
    // contador el día se reordena y la clase más cercana vuelve a abrirse por defecto
    // (sin arrastrar el estado del filtro anterior). `abiertas` = overrides explícitos.
    const [abiertasPorFiltro, setAbiertasPorFiltro] = useState({});
    // "Terminadas hoy (N)" arranca plegado en cada filtro.
    const [terminadasPorFiltro, setTerminadasPorFiltro] = useState({});
    // { tipo: 'reserva'|'todos', claseId, reservaId? } de la acción en vuelo.
    const [ocupado, setOcupado] = useState(null);
    const [toast, setToast] = useState(null);
    const [selectorAbierto, setSelectorAbierto] = useState(false);
    const [claseSinReservaId, setClaseSinReservaId] = useState('');
    const [modalSinReserva, setModalSinReserva] = useState(false);
    // Clase a la que se le está asignando coach (null = hoja "Asignar coach" cerrada).
    const [claseAsignarCoach, setClaseAsignarCoach] = useState(null);

    const clases = useMemo(() => clasesQ.data || [], [clasesQ.data]);
    // La lista muestra SÓLO clases con al menos una reserva activa; las de 0 reservas
    // no aparecen (pero siguen disponibles en "Agregar alumno sin reserva", que usa
    // la lista completa `clases`).
    const conReservas = useMemo(() => clasesConReservas(clases), [clases]);
    // Los chips de disciplina salen SOLO de las clases con reservas de hoy.
    const disciplinas = useMemo(() => disciplinasDeClases(conReservas), [conReservas]);
    // Se deriva en el render (sin efecto): si la disciplina elegida ya no tiene clases
    // con reservas hoy, se muestra "Todas" y no queda un filtro fantasma.
    const disciplinaEfectiva = useMemo(() => (
        disciplina === TODAS || disciplinas.some((d) => String(d.id) === String(disciplina))
            ? disciplina : TODAS
    ), [disciplina, disciplinas]);
    const porDisciplina = useMemo(
        () => filtrarPorDisciplina(conReservas, disciplinaEfectiva),
        [conReservas, disciplinaEfectiva],
    );
    // Los NÚMEROS de los contadores se recalcular sobre el filtro de disciplina
    // (mismo significado de siempre); el filtro por contador sólo acota la lista.
    const contadores = useMemo(() => contadoresDeClases(porDisciplina), [porDisciplina]);
    const visibles = useMemo(
        () => filtrarPorContador(porDisciplina, filtroContador),
        [porDisciplina, filtroContador],
    );
    // Orden del día (también con filtro): activas primero (en curso / próximas) y
    // terminadas al final. `cercana` es la que se muestra abierta por defecto.
    const { activas, terminadas } = useMemo(() => ordenarClasesDia(visibles), [visibles]);
    const cercana = useMemo(() => claseMasCercana(visibles), [visibles]);

    const claveFiltro = `${disciplinaEfectiva}:${filtroContador}`;
    const abiertas = abiertasPorFiltro[claveFiltro] || {};
    const terminadasAbierta = Boolean(terminadasPorFiltro[claveFiltro]);

    const avisar = (texto) => {
        setToast(texto);
        window.setTimeout(() => setToast(null), AVISO_MS);
    };

    // Abierta = el override del usuario si existe; si no, la clase más cercana nace abierta.
    const estaAbierta = (claseId) => (
        Object.prototype.hasOwnProperty.call(abiertas, claseId)
            ? Boolean(abiertas[claseId])
            : Boolean(cercana && cercana.id === claseId)
    );

    const alternarClase = (claseId) => setAbiertasPorFiltro((previo) => {
        const actuales = previo[claveFiltro] || {};
        const actual = Object.prototype.hasOwnProperty.call(actuales, claseId)
            ? Boolean(actuales[claseId])
            : Boolean(cercana && cercana.id === claseId);
        return { ...previo, [claveFiltro]: { ...actuales, [claseId]: !actual } };
    });

    // Contador pinchable: cambia el filtro de la lista; tocar el activo vuelve a
    // "Reservaron" (estado por defecto). Se combina con la disciplina elegida.
    const alternarFiltroDeContador = (tocado) => {
        setFiltroContador((actual) => alternarFiltroContador(actual, tocado));
    };

    const alternarTerminadas = () => setTerminadasPorFiltro((previo) => ({
        ...previo, [claveFiltro]: !previo[claveFiltro],
    }));

    // Props comunes de las tarjetas (marcar / deshacer / todos): un solo lugar.
    const propsTarjeta = (clase) => ({
        clase,
        onToggle: () => alternarClase(clase.id),
        onMarcar: marcar,
        onDeshacer: deshacer,
        onTodos: (ids) => todosAsistieron(ids, clase),
        ocupadoReservaId: ocupado?.tipo === 'reserva' && ocupado?.claseId === clase.id
            ? ocupado?.reservaId : null,
        marcandoTodos: ocupado?.tipo === 'todos' && ocupado?.claseId === clase.id,
        puedeAsignarCoach: esAdmin,
        onAsignarCoach: esAdmin ? setClaseAsignarCoach : null,
    });

    const marcar = async (reserva, clase) => {
        setOcupado({ tipo: 'reserva', claseId: clase.id, reservaId: reserva.reserva_id });
        try {
            await confirmar.mutateAsync({
                claseId: clase.id,
                asistencias: [{ reserva_id: Number(reserva.reserva_id), asistio: true }],
            });
            avisar(`${reserva.nombre} quedó como presente.`);
        } catch (error) {
            avisar(mensajeDeError(error, 'No pudimos marcar la asistencia.'));
        } finally {
            setOcupado(null);
        }
    };

    const deshacer = async (reserva, clase) => {
        if (!window.confirm(`¿Deshacer la asistencia de ${reserva.nombre}?`)) return;
        setOcupado({ tipo: 'reserva', claseId: clase.id, reservaId: reserva.reserva_id });
        try {
            await desmarcar.mutateAsync({ reservaId: reserva.reserva_id, claseId: clase.id });
            avisar(`Se deshizo la asistencia de ${reserva.nombre}.`);
        } catch (error) {
            avisar(mensajeDeError(error, 'No pudimos deshacer la asistencia.'));
        } finally {
            setOcupado(null);
        }
    };

    const todosAsistieron = async (reservaIds, clase) => {
        if (!reservaIds.length) return;
        setOcupado({ tipo: 'todos', claseId: clase.id });
        try {
            await confirmar.mutateAsync({
                claseId: clase.id,
                asistencias: reservaIds.map((id) => ({ reserva_id: Number(id), asistio: true })),
            });
            avisar(`${reservaIds.length} alumno(s) marcados como presentes.`);
        } catch (error) {
            avisar(mensajeDeError(error, 'No pudimos marcar a todos los alumnos.'));
        } finally {
            setOcupado(null);
        }
    };

    const abrirSinReserva = () => {
        if (clases.length === 0) return;
        if (clases.length === 1) {
            setClaseSinReservaId(String(clases[0].id));
            setModalSinReserva(true);
            return;
        }
        setClaseSinReservaId(String(clases[0].id));
        setSelectorAbierto(true);
    };

    const claseSinReserva = clases.find((c) => String(c.id) === String(claseSinReservaId)) || null;
    const cargando = clasesQ.isPending;
    const error = clasesQ.isError
        ? mensajeDeError(clasesQ.error, 'No pudimos cargar las clases de hoy.')
        : null;

    return (
        <Layout>
            <div className="mx-auto max-w-3xl space-y-4 px-4 py-5 sm:px-6" data-testid="asistencia-hoy">
                <header>
                    <h1 className="text-2xl font-extrabold text-zinc-100">Asistencia de hoy</h1>
                    <p className="mt-0.5 text-[13px] capitalize text-zinc-400">{tituloFecha()}</p>
                </header>

                {error && (
                    <div className="rounded-2xl border border-red-500/40 bg-red-500/10 px-4 py-3 text-sm text-red-200">
                        {error}
                    </div>
                )}

                {cargando ? (
                    <div className="flex justify-center py-16">
                        <div className="h-9 w-9 animate-spin rounded-full border-4 border-orange-500 border-t-transparent" />
                    </div>
                ) : (
                    <>
                        <FiltroDisciplinas
                            disciplinas={disciplinas}
                            valor={disciplinaEfectiva}
                            onChange={setDisciplina}
                        />
                        <ContadoresAsistencia
                            {...contadores}
                            filtro={filtroContador}
                            onFiltrar={alternarFiltroDeContador}
                        />

                        {clases.length === 0 ? (
                            <p className="rounded-2xl border border-zinc-800 bg-zinc-900 px-4 py-10 text-center text-sm text-zinc-400">
                                No hay clases hoy.
                            </p>
                        ) : conReservas.length === 0 ? (
                            <p
                                className="rounded-2xl border border-zinc-800 bg-zinc-900 px-4 py-10 text-center text-sm text-zinc-400"
                                data-testid="asistencia-sin-reservas"
                            >
                                {MENSAJE_SIN_RESERVAS}
                            </p>
                        ) : visibles.length === 0 ? (
                            <p className="rounded-2xl border border-zinc-800 bg-zinc-900 px-4 py-10 text-center text-sm text-zinc-400">
                                No hay clases para este filtro.
                            </p>
                        ) : (
                            <div className="space-y-3">
                                {/* Clases en curso o próximas: la más cercana primero y ABIERTA
                                    por defecto (borde naranja + insignia). */}
                                {activas.map((clase) => (
                                    <TarjetaClaseAsistencia
                                        key={clase.id}
                                        {...propsTarjeta(clase)}
                                        abierta={estaAbierta(clase.id)}
                                        destacada={Boolean(cercana && cercana.id === clase.id)}
                                        priorizarPendientes={filtroContador === CONTADOR_SIN_MARCAR}
                                    />
                                ))}

                                {/* Terminadas: al final, plegadas y cerradas por defecto. */}
                                {terminadas.length > 0 && (
                                    <section className="space-y-3" data-testid="terminadas-hoy">
                                        <button
                                            type="button"
                                            onClick={alternarTerminadas}
                                            aria-expanded={terminadasAbierta}
                                            aria-controls="terminadas-hoy-lista"
                                            data-testid="toggle-terminadas"
                                            className="flex min-h-12 w-full items-center justify-between gap-3 rounded-2xl border border-zinc-800 bg-zinc-900 px-4 text-left transition-colors hover:border-zinc-700 hover:bg-zinc-800/40"
                                        >
                                            <span className="text-[14px] font-bold text-zinc-200">
                                                {`Terminadas hoy (${terminadas.length})`}
                                            </span>
                                            <span className="text-[12px] font-bold text-orange-300">
                                                {terminadasAbierta ? 'Ocultar' : 'Ver'}
                                            </span>
                                        </button>
                                        {terminadasAbierta && (
                                            <div id="terminadas-hoy-lista" className="space-y-3">
                                                {terminadas.map((clase) => (
                                                    <TarjetaClaseAsistencia
                                                        key={clase.id}
                                                        {...propsTarjeta(clase)}
                                                        abierta={estaAbierta(clase.id)}
                                                        priorizarPendientes={filtroContador === CONTADOR_SIN_MARCAR}
                                                    />
                                                ))}
                                            </div>
                                        )}
                                    </section>
                                )}
                            </div>
                        )}

                        <button
                            type="button"
                            onClick={abrirSinReserva}
                            disabled={clases.length === 0}
                            data-testid="agregar-sin-reserva"
                            className="flex min-h-12 w-full items-center justify-center rounded-2xl border-2 border-dashed border-zinc-700 px-4 text-sm font-bold text-amber-200 transition-colors hover:border-amber-500/60 disabled:cursor-not-allowed disabled:opacity-40"
                        >
                            + Agregar alumno sin reserva
                        </button>
                    </>
                )}
            </div>


            {selectorAbierto && (
                <div className="fixed inset-0 z-50 flex items-end justify-center bg-black/60 p-0 sm:items-center sm:p-4"
                    role="dialog" aria-modal="true" aria-label="Elegir clase"
                    onClick={() => setSelectorAbierto(false)}>
                    <div className="w-full rounded-t-2xl border border-zinc-800 bg-zinc-900 p-5 sm:max-w-md sm:rounded-2xl"
                        onClick={(evento) => evento.stopPropagation()}>
                        <h2 className="text-base font-extrabold text-zinc-100">¿A qué clase lo agregas?</h2>
                        <label className="mt-4 block text-[12px] text-zinc-400" htmlFor="clase-sin-reserva">
                            Clase de hoy
                        </label>
                        <select
                            id="clase-sin-reserva"
                            value={claseSinReservaId}
                            onChange={(evento) => setClaseSinReservaId(evento.target.value)}
                            className="mt-1.5 min-h-11 w-full rounded-xl border border-zinc-700 bg-zinc-950 px-3 text-sm text-zinc-100 focus:border-orange-500 focus:outline-none"
                        >
                            {clases.map((clase) => (
                                <option key={clase.id} value={clase.id}>
                                    {String(clase.hora_inicio || '').slice(0, 5)} · {clase.disciplina_nombre}
                                </option>
                            ))}
                        </select>
                        <div className="mt-5 flex gap-2">
                            <button type="button" onClick={() => setSelectorAbierto(false)}
                                className="min-h-11 flex-1 rounded-xl border border-zinc-700 bg-zinc-900 text-sm font-semibold text-zinc-200">
                                Cancelar
                            </button>
                            <button type="button"
                                onClick={() => { setSelectorAbierto(false); setModalSinReserva(true); }}
                                disabled={!claseSinReserva}
                                className="min-h-11 flex-1 rounded-xl bg-orange-500 text-sm font-bold text-white disabled:opacity-40">
                                Continuar
                            </button>
                        </div>
                    </div>
                </div>
            )}

            {modalSinReserva && claseSinReserva && (
                <ModalAgregarSinReserva
                    clase={claseSinReserva}
                    onCerrar={() => setModalSinReserva(false)}
                    onAgregado={(alumno) => {
                        setModalSinReserva(false);
                        avisar(alumno.mensaje || 'Alumno agregado a la clase.');
                    }}
                />
            )}

            {claseAsignarCoach && (
                <ModalAsignarCoach
                    clase={claseAsignarCoach}
                    onCerrar={() => setClaseAsignarCoach(null)}
                    onAsignado={() => {
                        setClaseAsignarCoach(null);
                        avisar('Coach asignado');
                    }}
                />
            )}

            <Toast texto={toast} />
        </Layout>
    );
};

export default AdminAsistencia;

