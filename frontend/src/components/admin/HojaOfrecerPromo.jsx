import React, { useMemo, useState } from 'react';
import ModalBase from '../ModalBase';
import { useOfrecerPromo, usePlanesPromo } from '../../hooks/queries';
import { CLASES_CAPA } from '../../utils/capas';
import {
    mensajeError, normalizarOfertas, ordenarPlanesPromo, textoClasesOferta,
    textoDuracionOferta, textoFilaPlanPromo, textoPeriodoPromo, textoPrecioOferta,
} from '../../utils/ofertasPlan';

/**
 * Hoja "Ofrecer promo" (admin, ficha del alumno).
 *
 * Los planes promo salen de `GET /ofertas-plan/planes-promo`.
 *
 * MOBILE FIRST, en DOS PASOS:
 *   1. ELEGIR: una fila compacta por plan promo (nombre y clases por mes a la
 *      izquierda, precio en el color de acento a la derecha y la duración en
 *      letra chica debajo). Toda la fila es tocable (56 px de alto) y las seis
 *      filas caben en una pantalla de celular sin scroll. Un toque pasa al
 *      paso 2.
 *   2. CONFIRMAR: la lista se REEMPLAZA por una sola tarjeta de resumen (plan,
 *      precio, clases por mes, duración y el aviso de lo que va a pasar). Los
 *      botones "Sí, ofrecer la promo" y "Elegir otro" quedan FIJOS al pie de la
 *      hoja, fuera del área que hace scroll: la confirmación nunca queda
 *      escondida debajo de la lista.
 *
 * Son dos toques (elegir y confirmar): nada se crea con un solo toque por error.
 * Si el backend rechaza (deuda abierta, oferta duplicada...), se muestra SU
 * mensaje tal cual (`detail`), sin reemplazarlo por un texto genérico.
 *
 * ESCRITORIO: mismo comportamiento, centrado y con ancho máximo `max-w-lg`.
 * Usa el modal base compartido (Escape, clic en el fondo, scroll del fondo
 * bloqueado y foco).
 */
const HojaOfrecerPromo = ({ alumnoId, alumnoNombre, onCerrar, onOfrecida }) => {
    const planesQ = usePlanesPromo();
    const ofrecer = useOfrecerPromo();
    // Plan del paso 2 (`null` = paso 1, la lista de planes promo).
    const [planElegido, setPlanElegido] = useState(null);
    const [error, setError] = useState('');

    const planes = useMemo(
        () => ordenarPlanesPromo(
            normalizarOfertas(planesQ.data)
                .filter((p) => p.planId !== null && p.planId !== undefined),
        ),
        [planesQ.data],
    );
    const nombreAlumno = String(alumnoNombre || '').trim() || 'este alumno';

    // Un toque en la fila pasa directo al paso 2 (confirmar).
    const elegir = (plan) => {
        setError('');
        setPlanElegido(plan);
    };

    // "Elegir otro": vuelve al paso 1. La lista y la confirmación son ramas
    // opuestas: nunca se apilan una debajo de la otra.
    const volver = () => {
        setPlanElegido(null);
    };

    const confirmar = async () => {
        if (!planElegido || ofrecer.isPending) return;
        setError('');
        try {
            const data = await ofrecer.mutateAsync({
                alumno_id: alumnoId,
                plan_id: planElegido.planId,
            });
            onOfrecida?.(data, planElegido);
        } catch (err) {
            console.error('No se pudo ofrecer la promo:', err);
            setError(mensajeError(err, 'No se pudo ofrecer la promo. Intenta de nuevo.'));
        }
    };

    return (
        <ModalBase
            onClose={() => { if (!ofrecer.isPending) onCerrar?.(); }}
            labelledBy="titulo-ofrecer-promo"
            capa={CLASES_CAPA.notificaciones}
            bloquearCierre={ofrecer.isPending}
            overlayClassName="p-3 md:p-4"
            cardClassName="flex max-h-[92dvh] w-full max-w-lg flex-col overflow-hidden rounded-2xl border border-zinc-700 bg-zinc-900"
            testId="oferta-ofrecer-hoja"
        >
            <div className="flex shrink-0 items-start justify-between gap-3 border-b border-zinc-800 px-4 py-3">
                <div className="min-w-0">
                    <h2 id="titulo-ofrecer-promo" className="text-lg font-bold text-zinc-100">
                        Ofrecer promo
                    </h2>
                    <p className="mt-0.5 text-sm text-zinc-400 break-words">
                        {planElegido
                            ? `Confirma la promo para ${nombreAlumno}.`
                            : `Elige el plan para ${nombreAlumno}.`}
                    </p>
                </div>
                <button
                    type="button"
                    onClick={() => onCerrar?.()}
                    disabled={ofrecer.isPending}
                    aria-label="Cerrar"
                    data-testid="oferta-ofrecer-cerrar"
                    className="shrink-0 rounded-lg px-2 py-1 text-lg leading-none text-zinc-400 hover:bg-zinc-800 hover:text-zinc-100 disabled:opacity-40"
                >
                    ×
                </button>
            </div>

            {/* Área que hace scroll: sólo el contenido. Los botones del paso 2
                viven afuera (al pie de la hoja), siempre visibles. */}
            <div className="min-h-0 flex-1 space-y-3 overflow-y-auto overscroll-contain px-4 py-4">
                {error && (
                    <p role="alert" data-testid="oferta-ofrecer-error"
                        className="rounded-lg border-l-4 border-red-500 bg-red-500/10 px-3 py-2 text-sm text-red-200">
                        {error}
                    </p>
                )}

                {planesQ.isPending ? (
                    <p className="text-sm text-zinc-400">Cargando planes promo…</p>
                ) : planesQ.isError ? (
                    <div className="space-y-2">
                        <p className="text-sm text-zinc-200">
                            No se pudieron cargar los planes promo.
                        </p>
                        <button
                            type="button"
                            onClick={() => planesQ.refetch()}
                            className="rounded-lg border border-zinc-600 px-3 py-2 text-sm font-semibold text-zinc-100 hover:bg-zinc-800"
                        >
                            Reintentar
                        </button>
                    </div>
                ) : planes.length === 0 ? (
                    <p className="text-sm text-zinc-300" data-testid="oferta-promo-vacia">
                        No hay planes promo disponibles para ofrecer.
                    </p>
                ) : planElegido ? (
                    /* PASO 2 (confirmar): la lista se REEMPLAZA por el resumen de
                       la promo elegida; la lista no se pinta debajo. */
                    <div className="rounded-xl border border-amber-500/40 bg-amber-500/10 p-4"
                        data-testid="oferta-ofrecer-confirmacion">
                        <p className="text-base font-bold text-zinc-100 break-words">
                            {planElegido.nombrePlan}
                        </p>
                        <p className="mt-1 text-2xl font-bold text-[#ff8c00]">
                            {textoPrecioOferta(planElegido)}
                        </p>
                        <dl className="mt-3 grid grid-cols-2 gap-3">
                            <div className="min-w-0">
                                <dt className="text-xs text-zinc-400">Clases por mes</dt>
                                <dd className="text-sm font-semibold text-zinc-100">
                                    {textoClasesOferta(planElegido)}
                                </dd>
                            </div>
                            <div className="min-w-0">
                                <dt className="text-xs text-zinc-400">Duración</dt>
                                <dd className="text-sm font-semibold text-zinc-100">
                                    {textoDuracionOferta(planElegido)}
                                </dd>
                            </div>
                        </dl>
                        <p className="mt-3 text-sm text-amber-100">
                            Se creará la oferta de <strong>{planElegido.nombrePlan}</strong> y el
                            alumno verá el aviso en su campana. El plan se activa cuando se
                            confirme el pago.
                        </p>
                    </div>
                ) : (
                    /* PASO 1 (elegir): una fila compacta por plan promo. Toda la
                       fila es tocable (56 px) y un toque pasa a la confirmación. */
                    <ul className="space-y-2" data-testid="oferta-promo-lista">
                        {planes.map((plan) => (
                            <li key={plan.planId}>
                                <button
                                    type="button"
                                    onClick={() => elegir(plan)}
                                    disabled={ofrecer.isPending}
                                    data-testid={`oferta-promo-${plan.planId}`}
                                    className="flex min-h-[56px] w-full items-center justify-between gap-3 rounded-xl border border-zinc-700 bg-zinc-800/50 px-3 py-2 text-left transition-colors hover:border-zinc-500 disabled:opacity-60"
                                >
                                    <span className="min-w-0">
                                        <span className="block text-sm font-bold leading-tight text-zinc-100 break-words">
                                            {textoFilaPlanPromo(plan)}
                                        </span>
                                        <span className="mt-0.5 block text-xs text-zinc-400">
                                            {textoPeriodoPromo(plan)}
                                        </span>
                                    </span>
                                    <span className="shrink-0 text-base font-bold text-[#ff8c00]">
                                        {textoPrecioOferta(plan)}
                                    </span>
                                </button>
                            </li>
                        ))}
                    </ul>
                )}
            </div>

            {/* PASO 2: los botones quedan FIJOS al pie de la hoja, fuera del área
                que hace scroll, con el aire de la safe-area del celular. */}
            {planElegido && (
                <div
                    data-testid="oferta-ofrecer-pie"
                    className="sticky bottom-0 shrink-0 space-y-2 border-t border-zinc-800 bg-zinc-900 px-4 pt-3 pb-[max(1rem,env(safe-area-inset-bottom))]"
                >
                    <button
                        type="button"
                        onClick={confirmar}
                        disabled={ofrecer.isPending}
                        data-testid="oferta-ofrecer-confirmar-si"
                        className="min-h-[48px] w-full rounded-lg bg-[#ff8c00] px-4 text-sm font-bold text-[#1a0f00] transition-colors hover:bg-[#ff9e2e] disabled:opacity-50"
                    >
                        {ofrecer.isPending ? 'Ofreciendo…' : 'Sí, ofrecer la promo'}
                    </button>
                    <button
                        type="button"
                        onClick={volver}
                        disabled={ofrecer.isPending}
                        data-testid="oferta-ofrecer-elegir-otro"
                        className="min-h-[48px] w-full rounded-lg border border-zinc-600 px-4 text-sm font-semibold text-zinc-200 hover:bg-zinc-800 disabled:opacity-50"
                    >
                        Elegir otro
                    </button>
                </div>
            )}
        </ModalBase>
    );
};

export default HojaOfrecerPromo;

