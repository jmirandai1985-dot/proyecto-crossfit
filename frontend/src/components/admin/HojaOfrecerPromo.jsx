import React, { useMemo, useState } from 'react';
import ModalBase from '../ModalBase';
import { useOfrecerPromo, usePlanesPromo } from '../../hooks/queries';
import { CLASES_CAPA } from '../../utils/capas';
import {
    mensajeError, normalizarOfertas, textoClasesOferta, textoConfirmarOferta,
    textoDuracionOferta, textoPrecioOferta,
} from '../../utils/ofertasPlan';

/**
 * Hoja "Ofrecer promo" (admin, ficha del alumno).
 *
 * Los planes promo salen de `GET /ofertas-plan/planes-promo` y se muestran como
 * TARJETAS GRANDES con nombre y precio: un toque elige. Antes de crear la oferta
 * hay una confirmación EXPLÍCITA con el nombre del plan y el del alumno
 * ("Ofrecer <plan> a <alumno>"): nada se crea con un solo toque por error.
 *
 * Si el backend rechaza (deuda abierta, oferta duplicada...), se muestra SU
 * mensaje tal cual (`detail`), sin reemplazarlo por un texto genérico.
 *
 * Mobile first: en el celular los botones ocupan el ancho completo con 44 px de
 * alto; desde 768 px van en fila. Usa el modal base compartido (Escape, clic en
 * el fondo, scroll del fondo bloqueado y foco).
 */
const HojaOfrecerPromo = ({ alumnoId, alumnoNombre, onCerrar, onOfrecida }) => {
    const planesQ = usePlanesPromo();
    const ofrecer = useOfrecerPromo();
    const [planElegido, setPlanElegido] = useState(null);
    const [confirmando, setConfirmando] = useState(false);
    const [error, setError] = useState('');

    const planes = useMemo(
        () => normalizarOfertas(planesQ.data)
            .filter((p) => p.planId !== null && p.planId !== undefined),
        [planesQ.data],
    );
    const nombreAlumno = String(alumnoNombre || '').trim() || 'este alumno';

    const elegir = (plan) => {
        setError('');
        setPlanElegido(plan);
        setConfirmando(false);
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
            setConfirmando(false);
        }
    };

    return (
        <ModalBase
            onClose={() => { if (!ofrecer.isPending) onCerrar?.(); }}
            labelledBy="titulo-ofrecer-promo"
            capa={CLASES_CAPA.notificaciones}
            bloquearCierre={ofrecer.isPending}
            overlayClassName="p-3 md:p-4"
            cardClassName="w-full max-w-lg max-h-[92dvh] overflow-y-auto rounded-2xl border border-zinc-700 bg-zinc-900"
            testId="oferta-ofrecer-hoja"
        >
            <div className="flex items-start justify-between gap-3 border-b border-zinc-800 px-4 py-3">
                <div className="min-w-0">
                    <h2 id="titulo-ofrecer-promo" className="text-lg font-bold text-zinc-100">
                        Ofrecer promo
                    </h2>
                    <p className="mt-0.5 text-sm text-zinc-400 break-words">
                        Elige el plan para {nombreAlumno}.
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

            <div className="space-y-3 px-4 py-4">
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
                ) : (
                    <ul className="space-y-3">
                        {planes.map((plan) => {
                            const elegido = String(planElegido?.planId) === String(plan.planId);
                            return (
                                <li key={plan.planId}>
                                    <button
                                        type="button"
                                        onClick={() => elegir(plan)}
                                        disabled={ofrecer.isPending}
                                        aria-pressed={elegido}
                                        data-testid={`oferta-promo-${plan.planId}`}
                                        className={`w-full rounded-xl border p-4 text-left transition-colors disabled:opacity-60 ${elegido ? 'border-orange-500 bg-orange-500/10' : 'border-zinc-700 bg-zinc-800/50 hover:border-zinc-500'}`}
                                    >
                                        <span className="block text-base font-bold text-zinc-100 break-words">
                                            {plan.nombrePlan}
                                        </span>
                                        <span className="mt-1 block text-xl font-bold text-[#ff8c00]">
                                            {textoPrecioOferta(plan)}
                                        </span>
                                        <span className="mt-1 block text-sm text-zinc-300">
                                            {textoClasesOferta(plan)} clases por mes
                                            {' · '}
                                            {textoDuracionOferta(plan)}
                                        </span>
                                    </button>
                                </li>
                            );
                        })}
                    </ul>
                )}

                {planElegido && (
                    <div className="rounded-xl border border-amber-500/40 bg-amber-500/10 p-4"
                        data-testid="oferta-ofrecer-confirmacion">
                        <p className="text-sm text-amber-100">
                            Se creará la oferta de <strong>{planElegido.nombrePlan}</strong> y el
                            alumno verá el aviso en su campana. El plan se activa cuando se
                            confirme el pago.
                        </p>
                        <div className="mt-3 flex flex-col gap-2 md:flex-row">
                            <button
                                type="button"
                                onClick={() => setConfirmando(true)}
                                disabled={ofrecer.isPending || confirmando}
                                data-testid="oferta-ofrecer-confirmar"
                                className="min-h-[44px] flex-1 rounded-lg bg-[#ff8c00] px-4 text-sm font-bold text-[#1a0f00] transition-colors hover:bg-[#ff9e2e] disabled:opacity-50"
                            >
                                {textoConfirmarOferta(planElegido.nombrePlan, nombreAlumno)}
                            </button>
                            <button
                                type="button"
                                onClick={() => { setPlanElegido(null); setConfirmando(false); }}
                                disabled={ofrecer.isPending}
                                className="min-h-[44px] rounded-lg border border-zinc-600 px-4 text-sm font-semibold text-zinc-200 hover:bg-zinc-800 disabled:opacity-50"
                            >
                                Elegir otro
                            </button>
                        </div>
                        {confirmando && (
                            <div className="mt-3 flex flex-col gap-2 md:flex-row">
                                <button
                                    type="button"
                                    onClick={confirmar}
                                    disabled={ofrecer.isPending}
                                    data-testid="oferta-ofrecer-confirmar-si"
                                    className="min-h-[44px] flex-1 rounded-lg bg-emerald-600 px-4 text-sm font-bold text-white transition-colors hover:bg-emerald-500 disabled:opacity-50"
                                >
                                    {ofrecer.isPending ? 'Ofreciendo…' : 'Sí, ofrecer la promo'}
                                </button>
                                <button
                                    type="button"
                                    onClick={() => setConfirmando(false)}
                                    disabled={ofrecer.isPending}
                                    data-testid="oferta-ofrecer-confirmar-no"
                                    className="min-h-[44px] rounded-lg border border-zinc-600 px-4 text-sm font-semibold text-zinc-200 hover:bg-zinc-800 disabled:opacity-50"
                                >
                                    Volver
                                </button>
                            </div>
                        )}
                    </div>
                )}
            </div>
        </ModalBase>
    );
};

export default HojaOfrecerPromo;

