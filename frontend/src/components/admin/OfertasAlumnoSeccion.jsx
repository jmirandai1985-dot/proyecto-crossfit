import React, { useMemo, useState } from 'react';
import { useAnularOferta, useOfertasAlumno } from '../../hooks/queries';
import HojaOfrecerPromo from './HojaOfrecerPromo';
import {
    TEXTO_CONFIRMAR_ANULACION, etiquetaEstadoOferta, mensajeError,
    normalizarOfertas, ofertaPendiente, ordenarOfertas,
    textoFechaOferta, textoPrecioOferta,
} from '../../utils/ofertasPlan';

// Tono de la etiqueta de estado (mismo lenguaje del resto de la ficha).
const CLASE_ESTADO = {
    pendiente: 'border-amber-500/60 bg-amber-500/10 text-amber-200',
    pagada: 'border-emerald-500/60 bg-emerald-500/10 text-emerald-200',
    anulada: 'border-zinc-600 bg-zinc-800 text-zinc-300',
};

/**
 * Sección "Ofertas" de la ficha del alumno (admin), en la pestaña Promociones.
 *
 * Lista las ofertas del alumno (`GET /ofertas-plan?alumno_id=`) con plan,
 * precio, estado (Pendiente / Pagada / Anulada) y fecha, y ofrece el botón
 * "Ofrecer promo" (`GET /ofertas-plan/planes-promo` -> `POST /ofertas-plan`).
 *
 * Sólo las PENDIENTES tienen botón "Anular", con confirmación explícita: anular
 * quita el aviso de la campana del alumno. Una pagada o anulada es historial.
 *
 * MOBILE FIRST: en el celular (hasta md) cada oferta es una TARJETA COMPACTA
 * apilada — plan y precio arriba, estado y fecha en una línea y el botón Anular
 * al pie, sin tabla ni scroll lateral —; desde 768 px es una tabla con las
 * mismas columnas.
 */
const OfertasAlumnoSeccion = ({ alumnoId, alumnoNombre }) => {
    const ofertasQ = useOfertasAlumno(alumnoId);
    const anular = useAnularOferta();
    const [hojaAbierta, setHojaAbierta] = useState(false);
    // Id de la oferta cuya anulación se está confirmando.
    const [confirmando, setConfirmando] = useState(null);
    const [error, setError] = useState('');
    const [mensaje, setMensaje] = useState('');

    const ofertas = useMemo(
        () => ordenarOfertas(normalizarOfertas(ofertasQ.data)),
        [ofertasQ.data],
    );

    const anularOferta = async (oferta) => {
        if (anular.isPending) return;
        setError('');
        setMensaje('');
        try {
            await anular.mutateAsync(oferta.id);
            setMensaje('Oferta anulada. Se quitó el aviso de la campana del alumno.');
        } catch (err) {
            console.error('No se pudo anular la oferta:', err);
            setError(mensajeError(err, 'No se pudo anular la oferta. Intenta de nuevo.'));
        } finally {
            setConfirmando(null);
        }
    };

    const onOfrecida = () => {
        setHojaAbierta(false);
        setError('');
        setMensaje('Oferta creada. El alumno verá el aviso en su campana.');
    };

    const cargando = ofertasQ.isPending;

    return (
        <section className="rounded-xl border border-zinc-700 bg-zinc-800/40 p-4"
            data-testid="ofertas-alumno">
            <div className="flex flex-col gap-3 md:flex-row md:items-center md:justify-between">
                <div className="min-w-0">
                    <h3 className="text-base font-bold text-zinc-100">Ofertas</h3>
                    <p className="mt-0.5 text-sm text-zinc-400">
                        Promociones de plan enviadas a este alumno.
                    </p>
                </div>
                <button
                    type="button"
                    onClick={() => { setError(''); setMensaje(''); setHojaAbierta(true); }}
                    data-testid="oferta-ofrecer"
                    className="min-h-[44px] w-full shrink-0 rounded-lg bg-[#ff8c00] px-4 text-sm font-bold text-[#1a0f00] transition-colors hover:bg-[#ff9e2e] md:w-auto"
                >
                    Ofrecer promo
                </button>
            </div>

            {mensaje && (
                <p className="mt-3 rounded-lg border-l-4 border-emerald-500 bg-emerald-500/10 px-3 py-2 text-sm text-emerald-200"
                    data-testid="oferta-mensaje">
                    {mensaje}
                </p>
            )}
            {error && (
                <p role="alert" data-testid="oferta-error"
                    className="mt-3 rounded-lg border-l-4 border-red-500 bg-red-500/10 px-3 py-2 text-sm text-red-200">
                    {error}
                </p>
            )}

            {cargando ? (
                <p className="mt-4 text-sm text-zinc-400">Cargando ofertas…</p>
            ) : ofertasQ.isError ? (
                <div className="mt-4 space-y-2">
                    <p className="text-sm text-zinc-200">No se pudieron cargar las ofertas.</p>
                    <button
                        type="button"
                        onClick={() => ofertasQ.refetch()}
                        className="rounded-lg border border-zinc-600 px-3 py-2 text-sm font-semibold text-zinc-100 hover:bg-zinc-800"
                    >
                        Reintentar
                    </button>
                </div>
            ) : ofertas.length === 0 ? (
                <p className="mt-4 text-sm text-zinc-300" data-testid="ofertas-alumno-vacia">
                    Este alumno no tiene promociones.
                </p>
            ) : (
                <>
                    {/* CELULAR (hasta md): una tarjeta COMPACTA por oferta, apilada —
                        plan y precio arriba, estado y fecha en una línea y el botón
                        Anular al pie. Nada de tabla ni scroll lateral. */}
                    <ul className="mt-4 space-y-3 md:hidden">
                        {ofertas.map((o) => {
                            // `clave` = id de la oferta (o el del plan si el backend no
                            // manda id): identifica la fila y la anulación en confirmación.
                            const clave = o.id ?? o.planId;
                            const pendiente = ofertaPendiente(o);
                            const confirmandoEsta = confirmando !== null
                                && String(confirmando) === String(clave);
                            return (
                                <li key={clave}
                                    className="rounded-xl border border-zinc-700 bg-zinc-900/60 p-3"
                                    data-testid={`oferta-fila-${clave}`}>
                                    <div className="flex items-start justify-between gap-2">
                                        <p className="min-w-0 text-base font-bold text-zinc-100 break-words">
                                            {o.nombrePlan}
                                        </p>
                                        <p className="shrink-0 text-base font-bold text-zinc-100">
                                            {textoPrecioOferta(o)}
                                        </p>
                                    </div>
                                    <div className="mt-1.5 flex flex-wrap items-center gap-2">
                                        <span className={`shrink-0 rounded-full border px-2 py-0.5 text-sm font-semibold ${CLASE_ESTADO[o.estado]}`}
                                            data-testid="oferta-estado">
                                            {etiquetaEstadoOferta(o.estado)}
                                        </span>
                                        <span className="text-sm text-zinc-300">
                                            {textoFechaOferta(o)}
                                        </span>
                                    </div>
                                    {pendiente && (confirmandoEsta ? (
                                        <div className="mt-3 rounded-lg border border-amber-500/40 bg-amber-500/10 p-3"
                                            data-testid="oferta-anular-confirmacion">
                                            <p className="text-sm text-amber-100">
                                                ¿Anular la oferta de {o.nombrePlan}?{' '}
                                                {TEXTO_CONFIRMAR_ANULACION}.
                                            </p>
                                            <div className="mt-2 flex flex-col gap-2">
                                                <button
                                                    type="button"
                                                    onClick={() => anularOferta(o)}
                                                    disabled={anular.isPending}
                                                    data-testid="oferta-anular-si"
                                                    className="min-h-[44px] w-full rounded-lg bg-red-600 px-4 text-sm font-bold text-white hover:bg-red-500 disabled:opacity-50"
                                                >
                                                    {anular.isPending ? 'Anulando…' : 'Sí, anular'}
                                                </button>
                                                <button
                                                    type="button"
                                                    onClick={() => setConfirmando(null)}
                                                    disabled={anular.isPending}
                                                    data-testid="oferta-anular-no"
                                                    className="min-h-[44px] w-full rounded-lg border border-zinc-600 px-4 text-sm font-semibold text-zinc-200 hover:bg-zinc-800 disabled:opacity-50"
                                                >
                                                    Volver
                                                </button>
                                            </div>
                                        </div>
                                    ) : (
                                        <button
                                            type="button"
                                            onClick={() => {
                                                setError('');
                                                setMensaje('');
                                                setConfirmando(clave);
                                            }}
                                            data-testid="oferta-anular"
                                            className="mt-3 min-h-[44px] w-full rounded-lg border border-red-500/60 px-4 text-sm font-semibold text-red-300 transition-colors hover:bg-red-500/10"
                                        >
                                            Anular
                                        </button>
                                    ))}
                                </li>
                            );
                        })}
                    </ul>

                    {/* ESCRITORIO: tabla con las mismas columnas y sin scroll lateral. */}
                    <div className="mt-4 hidden md:block" data-testid="ofertas-alumno-tabla">
                        <table className="w-full">
                            <thead className="border-b border-zinc-700">
                                <tr className="text-left text-sm text-zinc-200">
                                    <th scope="col" className="px-3 py-2 font-semibold">Plan</th>
                                    <th scope="col" className="px-3 py-2 font-semibold">Precio</th>
                                    <th scope="col" className="px-3 py-2 font-semibold">Estado</th>
                                    <th scope="col" className="px-3 py-2 font-semibold">Fecha</th>
                                    <th scope="col" className="px-3 py-2 font-semibold">Acciones</th>
                                </tr>
                            </thead>
                            <tbody>
                                {ofertas.map((o) => {
                                    const clave = o.id ?? o.planId;
                                    const pendiente = ofertaPendiente(o);
                                    const confirmandoEsta = confirmando !== null
                                        && String(confirmando) === String(clave);
                                    return (
                                        <tr key={clave}
                                            className="border-b border-zinc-800"
                                            data-testid={`oferta-tabla-fila-${clave}`}>
                                            <td className="px-3 py-2 text-sm font-semibold text-zinc-100 break-words">
                                                {o.nombrePlan}
                                            </td>
                                            <td className="px-3 py-2 text-sm text-zinc-100">
                                                {textoPrecioOferta(o)}
                                            </td>
                                            <td className="px-3 py-2">
                                                <span className={`inline-block rounded-full border px-2 py-0.5 text-sm font-semibold ${CLASE_ESTADO[o.estado]}`}
                                                    data-testid="oferta-tabla-estado">
                                                    {etiquetaEstadoOferta(o.estado)}
                                                </span>
                                            </td>
                                            <td className="px-3 py-2 text-sm text-zinc-100">
                                                {textoFechaOferta(o)}
                                            </td>
                                            <td className="px-3 py-2 text-sm">
                                                {pendiente ? (confirmandoEsta ? (
                                                    <span className="flex flex-col gap-1">
                                                        <span className="text-sm text-amber-100">
                                                            {TEXTO_CONFIRMAR_ANULACION}
                                                        </span>
                                                        <span className="flex gap-2">
                                                            <button
                                                                type="button"
                                                                onClick={() => anularOferta(o)}
                                                                disabled={anular.isPending}
                                                                data-testid="oferta-tabla-anular-si"
                                                                className="rounded-lg bg-red-600 px-3 py-2 text-sm font-bold text-white hover:bg-red-500 disabled:opacity-50"
                                                            >
                                                                {anular.isPending ? 'Anulando…' : 'Sí, anular'}
                                                            </button>
                                                            <button
                                                                type="button"
                                                                onClick={() => setConfirmando(null)}
                                                                disabled={anular.isPending}
                                                                data-testid="oferta-tabla-anular-no"
                                                                className="rounded-lg border border-zinc-600 px-3 py-2 text-sm font-semibold text-zinc-200 hover:bg-zinc-800 disabled:opacity-50"
                                                            >
                                                                Volver
                                                            </button>
                                                        </span>
                                                    </span>
                                                ) : (
                                                    <button
                                                        type="button"
                                                        onClick={() => {
                                                            setError('');
                                                            setMensaje('');
                                                            setConfirmando(clave);
                                                        }}
                                                        data-testid="oferta-tabla-anular"
                                                        className="rounded-lg border border-red-500/60 px-3 py-2 text-sm font-semibold text-red-300 transition-colors hover:bg-red-500/10"
                                                    >
                                                        Anular
                                                    </button>
                                                )) : (
                                                    <span className="text-zinc-500">—</span>
                                                )}
                                            </td>
                                        </tr>
                                    );
                                })}
                            </tbody>
                        </table>
                    </div>
                </>
            )}

            {hojaAbierta && (
                <HojaOfrecerPromo
                    alumnoId={alumnoId}
                    alumnoNombre={alumnoNombre}
                    onCerrar={() => setHojaAbierta(false)}
                    onOfrecida={onOfrecida}
                />
            )}
        </section>
    );
};

export default OfertasAlumnoSeccion;
