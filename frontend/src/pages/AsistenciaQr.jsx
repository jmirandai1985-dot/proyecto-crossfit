import React, { useEffect, useMemo, useState } from 'react';
import { useNavigate, useParams } from 'react-router-dom';
import { AlertCircle, AlertTriangle, CalendarX, Check, Info } from 'lucide-react';
import { useAuth } from '../context/AuthContext';
import api from '../services/api';
import { FRASES_CHECKIN } from '../utils/frasesCheckin';
import {
    formatearVence, fraseAlAzar, iniciales, textoClase, textoClasesRestantes,
} from '../utils/checkinQr';
import './asistenciaQr.css';

/**
 * Página que se abre al escanear el QR del box (ruta /asistencia/qr/:publicId).
 *
 * Flujo (sin cambios):
 *  - Sin sesión → redirige a /login guardando `state.from` para volver acá
 *    tras loguear (Login.jsx ya respeta ese state).
 *  - Sesión con rol alumno → llama a POST /api/v1/asistencia/qr/{publicId}/check-in
 *    y muestra el resultado (marcado OK / ya estaba / sin reserva / ambiguo).
 *  - Sesión con rol coach/admin → mensaje informativo (el check-in por QR es
 *    de alumnos; ellos marcan desde su panel).
 *
 * Presentación (mobile first, naranja sobre zinc-950):
 *  - ok / ya_marcado → cabecera con logo + confirmación, anillo con check,
 *    titular con una frase al azar (UNA por visita) y la tarjeta del alumno.
 *  - sin reserva / ambiguo / info / error → misma cáscara, sin la tarjeta.
 */

// Rutas reales del alumno (App.jsx, bloque `/alumno/*`).
const RUTA_PANEL = '/alumno/dashboard';
const RUTA_MIS_RESERVAS = '/alumno/mis-reservas';
const RUTA_MI_HISTORIAL = '/alumno/mi-historial';

// Anillo del check-in (~170 px): círculo gris zinc-800 + arco naranja-500
// casi completo. La animación (el arco se dibuja) vive en `asistenciaQr.css`.
const RADIO_ANILLO = 52;
const CIRCUNFERENCIA_ANILLO = 2 * Math.PI * RADIO_ANILLO;
const ARCO_NARANJA = CIRCUNFERENCIA_ANILLO * 0.92;

const AnilloCheckin = () => (
    <div className="relative h-[170px] w-[170px]" role="img" aria-label="Check-in registrado">
        <svg className="h-full w-full" viewBox="0 0 120 120" aria-hidden="true">
            <circle cx="60" cy="60" r={RADIO_ANILLO} fill="none" stroke="#27272a" strokeWidth="8" />
            <circle
                className="aq-anillo"
                cx="60"
                cy="60"
                r={RADIO_ANILLO}
                fill="none"
                stroke="#f97316"
                strokeWidth="8"
                strokeLinecap="round"
                transform="rotate(-90 60 60)"
                style={{
                    strokeDasharray: `${ARCO_NARANJA} ${CIRCUNFERENCIA_ANILLO}`,
                    '--aq-arco': ARCO_NARANJA,
                }}
            />
        </svg>
        <div className="absolute inset-0 flex flex-col items-center justify-center">
            <Check className="h-9 w-9 text-orange-500" strokeWidth={3} aria-hidden="true" />
            <span className="mt-1 text-[11px] font-semibold uppercase tracking-[0.2em] text-zinc-400">
                CHECK-IN
            </span>
        </div>
    </div>
);

const FilaTarjeta = ({ etiqueta, valor }) => (
    <div className="flex items-start justify-between gap-4 py-2.5">
        <dt className="text-sm text-zinc-400">{etiqueta}</dt>
        <dd className="text-right text-sm font-medium text-white">{valor}</dd>
    </div>
);

// Estados sin tarjeta: borde amarillo (ambiguo), azul (sin reserva / info) o rojo (error).
const ESTADOS_SIMPLES = {
    amb: {
        Icono: AlertTriangle,
        caja: 'border-yellow-500/50',
        icono: 'bg-yellow-500/10 text-yellow-400',
    },
    sin: {
        Icono: CalendarX,
        caja: 'border-blue-500/50',
        icono: 'bg-blue-500/10 text-blue-400',
    },
    info: {
        Icono: Info,
        caja: 'border-blue-500/50',
        icono: 'bg-blue-500/10 text-blue-400',
    },
    error: {
        Icono: AlertCircle,
        caja: 'border-red-500/50',
        icono: 'bg-red-500/10 text-red-400',
    },
};

const AsistenciaQr = () => {
    const { publicId } = useParams();
    const navigate = useNavigate();
    const { isAuthenticated, rol, loading, usuario } = useAuth();
    const [vista, setVista] = useState({ tipo: 'cargando', titulo: '', mensaje: '' });
    // Frase del titular: se elige UNA al azar por visita (no en cada render).
    const frase = useMemo(() => fraseAlAzar(FRASES_CHECKIN), []);

    useEffect(() => {
        if (loading) return;

        if (!isAuthenticated) {
            navigate('/login', {
                state: { from: `/asistencia/qr/${publicId || ''}` },
                replace: true,
            });
            return;
        }

        if (rol !== 'alumno') {
            setVista({
                tipo: 'info',
                titulo: 'Este QR es para alumnos',
                mensaje: 'Si eres coach o administrador, marca la asistencia de tus clases desde tu panel. Para autoescanearte necesitas una cuenta de alumno.',
            });
            return;
        }

        const hacerCheckin = async () => {
            try {
                const r = await api.post(`/api/v1/asistencia/qr/${publicId || ''}/check-in`);
                const d = r.data || {};
                const datosTarjeta = {
                    creditos: d.creditos,
                    ilimitado: d.ilimitado,
                    disciplina_nombre: d.disciplina_nombre,
                    hora_inicio: d.hora_inicio,
                    plan_vence: d.plan_vence,
                };
                if (d.estado === 'ok') {
                    setVista({ tipo: 'ok', titulo: 'Asistencia confirmada', mensaje: d.mensaje || 'Buen entrenamiento.', ...datosTarjeta });
                } else if (d.estado === 'ya_marcado') {
                    setVista({ tipo: 'ya', titulo: 'Ya estabas registrado', mensaje: d.mensaje || 'Tu asistencia a esta clase ya estaba marcada.', ...datosTarjeta });
                } else if (d.estado === 'ambiguo') {
                    setVista({ tipo: 'amb', titulo: 'Más de una reserva en tu ventana de check-in', mensaje: d.mensaje || 'Habla con tu coach para registrar la reserva correcta.' });
                } else {
                    setVista({ tipo: 'sin', titulo: 'No tienes reserva en este horario', mensaje: d.mensaje || 'Habla con tu coach.' });
                }
            } catch (e) {
                const det = e.response?.data?.detail
                    || (e.response?.status === 403 ? 'Este QR no corresponde a tu box.' : 'No pudimos registrar tu asistencia. Inténtalo de nuevo.');
                setVista({ tipo: 'error', titulo: 'Error', mensaje: det });
            }
        };

        void hacerCheckin();  // fire-and-forget: el catch de `hacerCheckin` pinta el error en `vista`
    }, [loading, isAuthenticated, rol, publicId, navigate]);

    // Nombre (y foto, si el contexto de auth la trae) para la tarjeta del alumno.
    const nombre = typeof usuario === 'string' ? usuario : (usuario?.nombre || '');
    const foto = usuario && typeof usuario === 'object'
        ? (usuario.foto_url || usuario.foto || '')
        : '';

    if (vista.tipo === 'cargando') {
        return (
            <div className="min-h-screen bg-zinc-950 flex items-center justify-center p-4">
                <div className="flex flex-col items-center">
                    <img src="/imgs/logo.png" alt="Urban Box" className="h-12 w-auto object-contain mb-6" />
                    <div className="animate-spin rounded-full h-12 w-12 border-b-2 border-orange-500 mx-auto" />
                    <p className="mt-4 text-sm text-zinc-400">Registrando tu asistencia…</p>
                </div>
            </div>
        );
    }

    if (vista.tipo === 'ok' || vista.tipo === 'ya') {
        const clase = textoClase(vista.disciplina_nombre, vista.hora_inicio);
        const clases = textoClasesRestantes(vista.creditos, vista.ilimitado);
        const vence = formatearVence(vista.plan_vence);
        const tieneFilas = Boolean(clase || clases || vence);
        return (
            <div className="min-h-screen bg-zinc-950 text-white">
                <div className="mx-auto flex min-h-screen w-full max-w-md flex-col px-5 py-6">
                    <header className="flex items-center justify-between gap-3">
                        <img src="/imgs/logo.png" alt="Urban Box" className="h-9 w-auto object-contain" />
                        <span className="inline-flex items-center gap-1.5 rounded-full border border-orange-500/30 bg-orange-500/10 px-3 py-1.5 text-xs font-semibold text-orange-400">
                            <Check className="h-3.5 w-3.5" strokeWidth={3} aria-hidden="true" />
                            {vista.titulo}
                        </span>
                    </header>

                    <div className="mt-8 flex justify-center">
                        <AnilloCheckin />
                    </div>

                    <h1 className="mt-6 text-center text-3xl font-bold uppercase leading-tight text-white">
                        {frase}
                    </h1>
                    <p className="mt-2 text-center text-sm text-zinc-400">
                        Cada entrenamiento cuenta. Viniste a ganar hoy.
                    </p>

                    <section className="mt-6 rounded-2xl border border-zinc-800 bg-zinc-900 p-5">
                        <div className="flex items-center gap-3">
                            {foto ? (
                                <img src={foto} alt="" className="h-12 w-12 shrink-0 rounded-full object-cover" />
                            ) : (
                                <span
                                    className="flex h-12 w-12 shrink-0 items-center justify-center rounded-full bg-orange-500 text-base font-bold text-zinc-950"
                                    aria-hidden="true"
                                >
                                    {iniciales(nombre)}
                                </span>
                            )}
                            <div className="min-w-0">
                                <p className="text-[11px] font-semibold uppercase tracking-widest text-zinc-500">
                                    Alumno
                                </p>
                                <p className="truncate text-base font-semibold text-white">
                                    {nombre || 'Alumno'}
                                </p>
                            </div>
                        </div>
                        {tieneFilas && (
                            <dl className="mt-4 divide-y divide-zinc-800 border-t border-zinc-800">
                                {clase && <FilaTarjeta etiqueta="Clase" valor={clase} />}
                                {clases && <FilaTarjeta etiqueta="Clases" valor={clases} />}
                                {vence && <FilaTarjeta etiqueta="Vigencia del plan" valor={vence} />}
                            </dl>
                        )}
                    </section>

                    <div className="mt-6 flex flex-col gap-3 pb-2">
                        <button
                            type="button"
                            onClick={() => navigate(RUTA_MIS_RESERVAS)}
                            className="w-full rounded-xl bg-orange-500 px-6 py-3 text-sm font-bold text-white transition-colors hover:bg-orange-600"
                        >
                            Mis reservas
                        </button>
                        <button
                            type="button"
                            onClick={() => navigate(RUTA_MI_HISTORIAL)}
                            className="w-full rounded-xl border border-zinc-700 px-6 py-3 text-sm font-semibold text-zinc-200 transition-colors hover:border-zinc-600 hover:text-white"
                        >
                            Mi historial
                        </button>
                    </div>
                </div>
            </div>
        );
    }

    const estilo = ESTADOS_SIMPLES[vista.tipo] || ESTADOS_SIMPLES.error;
    const Icono = estilo.Icono;

    return (
        <div className="min-h-screen bg-zinc-950 text-white">
            <div className="mx-auto flex min-h-screen w-full max-w-md flex-col px-5 py-6">
                <header className="flex items-center">
                    <img src="/imgs/logo.png" alt="Urban Box" className="h-9 w-auto object-contain" />
                </header>
                <div className="flex flex-1 items-center justify-center py-8">
                    <div className={`w-full rounded-2xl border bg-zinc-900 p-6 text-center ${estilo.caja}`}>
                        <span className={`mx-auto flex h-14 w-14 items-center justify-center rounded-full ${estilo.icono}`}>
                            <Icono className="h-7 w-7" strokeWidth={2} aria-hidden="true" />
                        </span>
                        <h1 className="mt-4 text-xl font-bold text-white">{vista.titulo}</h1>
                        {vista.mensaje && (
                            <p className="mt-2 text-sm text-zinc-400">{vista.mensaje}</p>
                        )}
                        <button
                            type="button"
                            onClick={() => navigate(RUTA_PANEL)}
                            className="mt-6 w-full rounded-xl bg-orange-500 px-6 py-3 text-sm font-bold text-white transition-colors hover:bg-orange-600"
                        >
                            Ir a mi panel
                        </button>
                    </div>
                </div>
            </div>
        </div>
    );
};

export default AsistenciaQr;
