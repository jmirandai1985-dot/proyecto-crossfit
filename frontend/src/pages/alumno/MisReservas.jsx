import React, { useState } from 'react';
import { QrCode } from 'lucide-react';
import Layout from '../../components/Layout';
import { useCancelarReserva, useMembresiaActiva, usePublicIdBox, useReservasAlumno } from '../../hooks/queries';
// Confirmación de cancelar una reserva: el MISMO modal que usa el inicio del
// alumno (hero "Tu clase de hoy"). Reemplaza al `window.confirm` y avisa si la
// clase se devuelve o se descuenta (`utils/reglaCancelacion.js`).
import ModalCancelarReserva from '../../components/ModalCancelarReserva';
import { getEstadoColor, getEstadoDisplay, esActiva, filtrarPorEstado } from '../../utils/estadoReserva';
// Filtro por estado del HISTORIAL (chips fijos, mismo estilo "claro" que el filtro
// de disciplina). Sólo aplica al historial: las activas son pocas y no se tocan.
import FiltroEstadoHistorial from '../../components/FiltroEstadoHistorial';
// Filtro por MES del historial (chips "Todos" + un chip por mes): comparte la piel
// del filtro de estado y se combina con disciplina/estado (AND).
import FiltroMesHistorial from '../../components/FiltroMesHistorial';
import BotonVolver from '../../components/BotonVolver';
import EscanerQR from '../../components/EscanerQR';
import FiltroDisciplina from '../../components/FiltroDisciplina';
import { useFiltroDisciplina } from '../../hooks/useFiltroDisciplina';
import {
    CLAVE_FILTRO_RESERVAS, filtrarPorDisciplina,
} from '../../utils/filtroDisciplina';
// Estadísticas (clases del mes, % asistencia, racha) + agrupación por mes del historial.
import {
    agruparReservasPorMes, calcularEstadisticasReservas, filtrarGruposPorMes, TODOS_LOS_MESES,
} from '../../utils/reservasEstadisticas';
// TZ Chile: el "mes actual" se ancla al día chileno, igual que el resto de la app.
import { hoyChileStr } from '../../utils/fecha';

const DIAS_NOMBRES = ['Domingo', 'Lunes', 'Martes', 'Miércoles', 'Jueves', 'Viernes', 'Sábado'];
const MESES = ['Enero', 'Febrero', 'Marzo', 'Abril', 'Mayo', 'Junio', 'Julio', 'Agosto', 'Septiembre', 'Octubre', 'Noviembre', 'Diciembre'];

const formatearFecha = (fechaStr) => {
    if (!fechaStr) return '—';
    const d = new Date(fechaStr + 'T12:00:00');
    return `${DIAS_NOMBRES[d.getDay()]} ${d.getDate()} de ${MESES[d.getMonth()]}`;
};

// El estado VISIBLE de cada reserva lo calcula el backend (`estado_visible`, el
// MISMO criterio que el Historial del alumno) y se traduce en
// `utils/estadoReserva.js`: un único origen, sin el hack de las 24 h ("Descontada").

const MisReservas = () => {
    const [cancelando, setCancelando] = useState(null);
    const [mensaje, setMensaje] = useState(null);
    // Overlay del lector QR (abre la cámara de inmediato al tocar "Escanear QR").
    const [escanerAbierto, setEscanerAbierto] = useState(false);
    // Reserva que se está por cancelar (null = modal cerrado) y su error.
    const [reservaACancelar, setReservaACancelar] = useState(null);
    const [errorCancelar, setErrorCancelar] = useState('');

    // public_id del box para el botón "Escanear QR": queryKey compartida con el
    // Inicio móvil (endpoint accesible a cualquier usuario logueado).
    const { data: boxPublicId = null } = usePublicIdBox();
    // Plan vigente: sólo para saber si es ILIMITADO (no hay clase que devolver).
    const { data: membresia = null } = useMembresiaActiva();
    const esIlimitado = Boolean(membresia?.es_ilimitado);

    // Reservas del alumno en la caché de React Query (Fase 2). La MISMA queryKey
    // que usa el Inicio móvil; al cancelar, la mutación invalida ['reservas'] y la
    // lista se refresca sola (antes había que llamar a fetchReservas() a mano).
    const reservasQ = useReservasAlumno();
    const loading = reservasQ.isLoading;
    const error = reservasQ.isError ? 'No se pudieron cargar tus reservas.' : '';
    // Se ordena una COPIA: no se muta el arreglo que vive en la caché.
    const reservas = [...(reservasQ.data || [])].sort((a, b) => {
        // Ordenar: primero las activas (futuras, `reservada`), luego el historial.
        const ordenA = esActiva(a) ? 0 : 1;
        const ordenB = esActiva(b) ? 0 : 1;
        if (ordenA !== ordenB) return ordenA - ordenB;
        // Si mismo grupo, ordenar por fecha descendente (más reciente primero)
        return (b.clase_fecha || '').localeCompare(a.clase_fecha || '');
    });
    const cancelarReserva = useCancelarReserva();

    // Abre el LECTOR con la cámara de inmediato (sin pantalla intermedia).
    // El `public_id` del box ya no es requisito: el QR escaneado lo trae.
    const irAEscanearQr = () => setEscanerAbierto(true);

    // Abre el modal de confirmación: el aviso (la clase vuelve o se descuenta)
    // lo calcula `ModalCancelarReserva` con `utils/reglaCancelacion.js`.
    const pedirCancelacion = (reserva) => {
        setErrorCancelar('');
        setReservaACancelar(reserva);
    };

    // Confirmado en el modal recién acá se llama al backend.
    const confirmarCancelacion = async () => {
        if (!reservaACancelar) return;
        const reservaId = reservaACancelar.id;
        setCancelando(reservaId);
        setMensaje(null);
        setErrorCancelar('');
        try {
            // P0-3: el backend responde si hubo o no reembolso (antes devolvía
            // 204 sin body y el front siempre decía "cancelada exitosamente",
            // incluso cuando el crédito NO volvía).
            const d = (await cancelarReserva.mutateAsync(reservaId)) || {};
            setMensaje({
                tipo: 'exito',
                texto: d.mensaje || 'Reserva cancelada.',
            });
            setReservaACancelar(null);
        } catch (err) {
            setErrorCancelar(err.response?.data?.detail || 'Error al cancelar reserva');
        } finally {
            setCancelando(null);
        }
    };

    // ── Filtro por disciplina (MÓVIL) ───────────────────────────────────
    // El filtro se pinta sólo en <768px (regla de oro: ≥768px igual que hoy).
    // El estado, el recordado de la sesión y el criterio viven en el MISMO módulo
    // que usa el Inicio móvil (`hooks/useFiltroDisciplina` + `utils/filtroDisciplina`),
    // así que las dos pantallas no pueden divergir. No duplica nada del backend:
    // se agrupa por `disciplina_nombre` y el estado sigue saliendo de `estado_visible`.
    const {
        disponibles: disciplinas,
        filtro: filtroEfectivo,
        cambiar: cambiarFiltro,
    } = useFiltroDisciplina(reservas, CLAVE_FILTRO_RESERVAS);

    const reservasActivas = filtrarPorDisciplina(reservas, filtroEfectivo).filter((r) => esActiva(r));
    const reservasHistorial = filtrarPorDisciplina(reservas, filtroEfectivo).filter((r) => !esActiva(r));

    // ── Filtro por estado del HISTORIAL ──────────────────────────────────
    // Sólo filtra el historial (las activas ya son pocas). Arranca en "Todas" y
    // el alumno lo cambia libremente; no se persiste (criterio simple a pedido).
    const [filtroEstado, setFiltroEstado] = useState('Todas');
    const reservasHistorialFiltradas = filtrarPorEstado(reservasHistorial, filtroEstado);

    // Estadísticas de la cabecera (clases del mes, % asistencia, racha) — calculadas
    // en cliente a partir de `reservas`, sin red.
    const stats = calcularEstadisticasReservas(reservas, hoyChileStr());
    // Historial agrupado por mes (más reciente primero), ya filtrado por estado.
    const gruposHistorial = agruparReservasPorMes(reservasHistorialFiltradas);

    // ── Filtro por mes del HISTORIAL ─────────────────────────────────────
    // Los meses disponibles salen de los MISMOS grupos (`agruparReservasPorMes`):
    // no se recalcula nada, sólo se reutilizan { clave: 'YYYY-MM', label }.
    // Arranca en "Todos" y NO se persiste entre visitas (igual que el filtro de
    // estado; a diferencia del de disciplina, que sí se recuerda en la sesión).
    const [filtroMes, setFiltroMes] = useState(TODOS_LOS_MESES);
    const mesesHistorial = gruposHistorial.map(({ clave, label }) => ({ clave, label }));
    // Si el mes elegido deja de existir (p. ej. al cambiar el filtro de estado o de
    // disciplina), la vista cae a "Todos" en vez de quedar filtrada por un mes que
    // ya no tiene chip visible.
    const mesEfectivo = mesesHistorial.some((mes) => mes.clave === filtroMes) ? filtroMes : TODOS_LOS_MESES;
    // Los 3 filtros se combinan (AND): disciplina y estado ya vienen aplicados en
    // `gruposHistorial`; acá sólo se recorta al mes elegido.
    const gruposVisibles = filtrarGruposPorMes(gruposHistorial, mesEfectivo);

    return (
        <Layout>
            <div className="max-w-4xl mx-auto space-y-6">
                {/* Encabezado (zinc oscuro, igual que el resto del panel del alumno) */}
                <div className="rounded-2xl bg-[#12161f] border border-[#1f2430] p-5">
                    <div className="flex items-start gap-2">
                        <BotonVolver />
                        <div>
                            <h1 className="text-2xl font-bold text-zinc-100">📋 Historial de Reservas</h1>
                            <p className="text-zinc-400 mt-1">Consulta y administra tus clases reservadas</p>
                        </div>
                    </div>
                </div>

                {/* Tarjeta destacada: escanear QR para marcar asistencia.
                    Mismo lenguaje oscuro que el encabezado (fondo #12161f / zinc,
                    borde zinc-800): la tarjeta clara naranja sobre el tema oscuro
                    dejaba el texto gris con muy poco contraste. El ícono y el botón
                    naranjas se mantienen tal cual (ya contrastan bien). */}
                <div className="rounded-xl border border-zinc-800 bg-[#12161f] p-5 flex flex-col sm:flex-row items-start sm:items-center justify-between gap-4" data-testid="tarjeta-qr">
                    <div className="flex items-start gap-3">
                        <div className="shrink-0 w-11 h-11 rounded-lg bg-orange-500 text-white flex items-center justify-center">
                            <QrCode size={24} />
                        </div>
                        <div>
                            <p className="font-bold text-zinc-100">Marca tu asistencia con el QR del box</p>
                            <p className="text-sm text-zinc-400 mt-0.5">
                                Escanea el código en recepción para registrar tu ingreso a tu clase; puedes hacerlo antes del inicio y hasta que termine.
                            </p>
                        </div>
                    </div>
                    <button
                        type="button"
                        onClick={irAEscanearQr}
                        title="Abrir el escáner de asistencia"
                        className="w-full sm:w-auto shrink-0 inline-flex items-center justify-center gap-2 px-5 py-3 rounded-lg bg-orange-500 hover:bg-orange-600 text-white font-bold text-sm shadow-md hover:shadow-lg transition-all"
                    >
                        <QrCode size={18} />
                        Escanear QR para Marcar Asistencia
                    </button>
                </div>

                {/* Mensajes */}
                {mensaje && (
                    <div className={`p-4 rounded-xl text-sm font-medium ${mensaje.tipo === 'exito'
                        ? 'bg-green-50 border border-green-200 text-green-700'
                        : 'bg-red-50 border border-red-200 text-red-700'
                        }`}>
                        {mensaje.tipo === 'exito' ? '✅ ' : '❌ '}{mensaje.texto}
                    </div>
                )}

                {error && (
                    <div className="p-4 rounded-xl bg-red-50 border border-red-200 text-red-700 text-sm font-medium">
                        ❌ {error}
                    </div>
                )}

                {/* 3 tarjetas de estadísticas */}
                {!loading && (
                    <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
                        <div className="rounded-xl bg-white border border-gray-200 p-4">
                            <p className="text-xs font-semibold uppercase tracking-wide text-gray-500">Clases este mes</p>
                            <p className="mt-1 text-2xl font-bold text-gray-900">
                                {stats.clasesEsteMes} <span className="text-sm font-normal text-gray-400">reservadas</span>
                            </p>
                            <p className="text-xs text-gray-500 mt-0.5">{stats.asistidasEsteMes} asistidas</p>
                        </div>
                        <div className="rounded-xl bg-white border border-gray-200 p-4">
                            <p className="text-xs font-semibold uppercase tracking-wide text-gray-500">% Asistencia</p>
                            <p className="mt-1 text-2xl font-bold text-gray-900">{stats.pctAsistencia}%</p>
                        </div>
                        <div className="rounded-xl bg-white border border-gray-200 p-4">
                            <p className="text-xs font-semibold uppercase tracking-wide text-gray-500">Racha actual</p>
                            <p className="mt-1 text-2xl font-bold text-gray-900">
                                {stats.rachaActual} 🔥 <span className="text-sm font-medium text-gray-500">semana{stats.rachaActual === 1 ? '' : 's'}</span>
                            </p>
                        </div>
                    </div>
                )}

                {/* Filtros (disciplina + estado del historial) en una barra compacta */}
                {!loading && (
                    <div className="space-y-3">
                        <FiltroDisciplina
                            variante="claro"
                            disciplinas={disciplinas}
                            valor={filtroEfectivo}
                            onCambiar={cambiarFiltro}
                            testid="filtro-disciplina"
                        />
                        {reservasHistorial.length > 0 && (
                            <FiltroEstadoHistorial
                                valor={filtroEstado}
                                onCambiar={setFiltroEstado}
                                testid="filtro-estado-historial"
                            />
                        )}
                        {/* Mes: sólo si hay historial (mismo criterio que el estado).
                            Si hay un solo mes, el chip "Todos" + ese mes igual ayudan
                            a confirmar qué se está viendo, así que se muestran. */}
                        {reservasHistorial.length > 0 && (
                            <FiltroMesHistorial
                                valor={mesEfectivo}
                                meses={mesesHistorial}
                                onCambiar={setFiltroMes}
                                testid="filtro-mes-historial"
                            />
                        )}
                    </div>
                )}

                {/* Lista de reservas */}
                <div className="bg-white rounded-xl shadow-sm border border-gray-200 overflow-hidden">
                    {loading ? (
                        <div className="flex items-center justify-center py-16">
                            <div className="animate-spin rounded-full h-10 w-10 border-b-2 border-emerald-500"></div>
                        </div>
                    ) : (reservasActivas.length === 0 && reservasHistorial.length === 0) ? (
                        <div className="text-center py-16 px-4">
                            <p className="text-5xl mb-4">📅</p>
                            {reservas.length === 0 ? (
                                <>
                                    <p className="text-lg font-medium text-gray-700">No tienes reservas activas</p>
                                    <p className="text-sm text-gray-500 mt-1">
                                        Reserva una clase desde el Dashboard para empezar
                                    </p>
                                    <a
                                        href="/alumno/dashboard"
                                        className="inline-block mt-4 px-6 py-2.5 bg-emerald-500 text-white rounded-xl font-medium text-sm hover:bg-emerald-600 transition-colors"
                                    >
                                        📋 Ver clases disponibles
                                    </a>
                                </>
                            ) : (
                                <>
                                    <p className="text-lg font-medium text-gray-700">
                                        No hay reservas de “{filtroEfectivo}”.
                                    </p>
                                    <button
                                        type="button"
                                        onClick={() => cambiarFiltro('Todas')}
                                        className="inline-block mt-4 px-6 py-2.5 bg-emerald-500 text-white rounded-xl font-medium text-sm hover:bg-emerald-600 transition-colors"
                                    >
                                        Ver todas
                                    </button>
                                </>
                            )}
                        </div>
                    ) : (
                        <div className="divide-y divide-gray-100">
                            {/* Activas primero */}
                            {reservasActivas.map((reserva) => {
                                return (
                                    <div key={reserva.id} className="p-5 hover:bg-green-50 transition-colors border-l-4 border-l-green-500">
                                        <div className="flex items-start justify-between">
                                            <div className="space-y-1.5 flex-1">
                                                <div className="flex items-center gap-2 flex-wrap">
                                                    <h3 className="font-bold text-gray-900">
                                                        🏋️ {reserva.disciplina_nombre || 'Clase'}
                                                    </h3>
                                                    <span className={`px-2.5 py-0.5 rounded-full text-xs font-medium border ${getEstadoColor(reserva.estado_visible)}`}>
                                                        {getEstadoDisplay(reserva.estado_visible)}
                                                    </span>
                                                </div>
                                                <div className="flex flex-wrap gap-x-4 gap-y-1 text-sm text-gray-600">
                                                    {reserva.clase_fecha && (
                                                        <span className="flex items-center gap-1">
                                                            📅 {formatearFecha(reserva.clase_fecha)}
                                                        </span>
                                                    )}
                                                    {reserva.hora_inicio && (
                                                        <span className="flex items-center gap-1">
                                                            🕐 {reserva.hora_inicio} - {reserva.hora_fin || '—'}
                                                        </span>
                                                    )}
                                                </div>
                                            </div>

                                            <button
                                                onClick={() => pedirCancelacion(reserva)}
                                                disabled={cancelando === reserva.id}
                                                className="ml-4 px-4 py-2 text-sm font-medium text-red-600 bg-red-50 rounded-lg hover:bg-red-100 transition-colors disabled:opacity-50 disabled:cursor-not-allowed whitespace-nowrap"
                                            >
                                                {cancelando === reserva.id ? 'Cancelando...' : 'Cancelar'}
                                            </button>
                                        </div>
                                    </div>
                                );
                            })}

                            {/* Historial agrupado por mes (más reciente primero) */}
                            {reservasHistorial.length > 0 && reservasActivas.length > 0 && (
                                <div className="px-5 py-3 bg-gray-50 border-b border-gray-200">
                                    <p className="text-xs font-bold text-gray-500 uppercase tracking-wider">Historial</p>
                                </div>
                            )}
                            {gruposVisibles.length === 0 ? (
                                <div className="p-5 text-center text-sm text-gray-400">
                                    No hay reservas con esos filtros.
                                </div>
                            ) : (
                                gruposVisibles.map((grupo) => (
                                    <div key={grupo.clave} data-testid="grupo-mes" data-clave={grupo.clave}>
                                        <div className="px-5 py-2 bg-gray-50 border-b border-gray-200">
                                            <p className="text-xs font-bold text-gray-500 uppercase tracking-wider">{grupo.label}</p>
                                        </div>
                                        {grupo.reservas.map((reserva) => (
                                            <div key={reserva.id} className="p-5 hover:bg-gray-50 transition-colors opacity-80">
                                                <div className="flex items-start justify-between">
                                                    <div className="space-y-1.5 flex-1">
                                                        <div className="flex items-center gap-2 flex-wrap">
                                                            <h3 className="font-bold text-gray-800">
                                                                🏋️ {reserva.disciplina_nombre || 'Clase'}
                                                            </h3>
                                                            <span className={`px-2.5 py-0.5 rounded-full text-xs font-medium border ${getEstadoColor(reserva.estado_visible)}`}>
                                                                {getEstadoDisplay(reserva.estado_visible)}
                                                            </span>
                                                        </div>
                                                        <div className="flex flex-wrap gap-x-4 gap-y-1 text-sm text-gray-500">
                                                            {reserva.clase_fecha && (
                                                                <span className="flex items-center gap-1">
                                                                    📅 {formatearFecha(reserva.clase_fecha)}
                                                                </span>
                                                            )}
                                                            {reserva.hora_inicio && (
                                                                <span className="flex items-center gap-1">
                                                                    🕐 {reserva.hora_inicio} - {reserva.hora_fin || '—'}
                                                                </span>
                                                            )}
                                                        </div>
                                                    </div>
                                                </div>
                                            </div>
                                        ))}
                                    </div>
                                ))
                            )}
                        </div>
                    )}
                </div>

                {/* Resumen */}
                {!loading && reservas.length > 0 && (
                    <div className="bg-emerald-50 rounded-xl p-4 border border-emerald-200">
                        <p className="text-sm text-emerald-800">
                            📊 Tienes <strong>{reservasActivas.length}</strong> reserva(s) activa(s)
                            {reservasHistorial.length > 0 && (
                                <> y <strong>{reservasHistorial.length}</strong> en historial</>
                            )}
                        </p>
                    </div>
                )}
            </div>

            {/* Confirmación de cancelar la reserva (el MISMO modal del inicio). */}
            {reservaACancelar && (
                <ModalCancelarReserva
                    reserva={reservaACancelar}
                    esIlimitado={esIlimitado}
                    enviando={cancelando === reservaACancelar.id}
                    error={errorCancelar}
                    onConfirmar={confirmarCancelacion}
                    onCancelar={() => { setReservaACancelar(null); setErrorCancelar(''); }}
                />
            )}

            {/* Lector QR: overlay con la cámara (abre al tocar "Escanear QR"). */}
            {escanerAbierto && (
                <EscanerQR
                    onCerrar={() => setEscanerAbierto(false)}
                    publicIdFallback={boxPublicId}
                />
            )}
        </Layout>
    );
};

export default MisReservas;