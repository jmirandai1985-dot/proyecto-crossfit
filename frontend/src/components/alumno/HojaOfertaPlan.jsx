import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { createPortal } from 'react-dom';
import { useNavigate } from 'react-router-dom';
import { useQueryClient } from '@tanstack/react-query';
import { X } from 'lucide-react';
import { useMisOfertas, usePagoDisponible } from '../../hooks/queries';
import { CLASES_CAPA } from '../../utils/capas';
import {
    FRASE_ACTIVACION, MENSAJE_OFERTA_NO_DISPONIBLE,
    normalizarOfertas, ofertaPendiente, ordenarOfertas,
    textoClasesOferta, textoDuracionOferta, textoPrecioOferta,
} from '../../utils/ofertasPlan';

/**
 * Hoja "Ofertas" del ALUMNO: se abre al tocar el aviso de oferta de la campana.
 *
 * MOBILE FIRST: en el celular es una HOJA INFERIOR (se ancla al borde de abajo,
 * con su manilla `md:hidden`); desde 768 px es un MODAL CENTRADO. Es la misma
 * hoja en los dos casos: el contenido se pinta una sola vez.
 *
 * El botón "Pagar" NO cobra acá: reutiliza el flujo de compra que ya existe
 * (`/alumno/solicitar-plan`, con su bloque de Mercado Pago y su transferencia
 * con comprobante) llevándole el `plan_id` de la oferta. No hay endpoint de pago
 * nuevo ni lógica de cobro duplicada; los montos los sigue calculando el backend.
 *
 * Antes de salir a pagar se REVISA que la oferta siga pendiente (el admin pudo
 * anularla o el pago pudo confirmarse en otra pestaña). Si ya no existe, se
 * muestra el mensaje claro y la hoja se cierra: el aviso tampoco está en la
 * campana porque el backend lo borra al pagar o al anular.
 *
 * POR QUÉ UN PORTAL: la hoja se abre desde la CAMPANA, que vive en el
 * `<header className="relative z-30">` de Layout.jsx. Ese header es un contexto
 * de apilamiento: un `z-[60]` adentro queda atrapado en el nivel 30 y la barra
 * inferior del alumno (`.ub-nav`, `position: fixed; z-index: 40`) se pintaba
 * ENCIMA y tapaba el botón "Pagar". Montándola en `document.body` (igual que
 * `dashboard/ModalComprobanteDiferido.jsx`) la capa `modalAviso` compite en la
 * raíz y queda arriba de todo, sin tocar el header ni la barra.
 */
const HojaOfertaPlan = ({ isOpen, onCerrar }) => {
    const navigate = useNavigate();
    const qc = useQueryClient();
    const ofertasQ = useMisOfertas({ enabled: isOpen });
    const pagoDisponibleQ = usePagoDisponible({ enabled: isOpen });
    // Mismo interruptor que usa "Solicitar plan": con la pasarela apagada no se
    // ofrece la tarjeta, sólo la transferencia.
    const pagoDisponible = Boolean(pagoDisponibleQ.data?.habilitado);
    // Oferta con el selector de medio de pago desplegado.
    const [ofertaAbierta, setOfertaAbierta] = useState(null);
    const [error, setError] = useState('');
    const [verificando, setVerificando] = useState(null);

    // Cierre: se limpia el estado interno para que la próxima apertura arranque
    // sin un selector de medio abierto de la vez anterior. El `mensaje` viaja al
    // contenedor (la campana) para que se lea aunque la hoja ya esté cerrada.
    const cerrar = useCallback((mensaje) => {
        setOfertaAbierta(null);
        setError('');
        setVerificando(null);
        onCerrar(mensaje || '');
    }, [onCerrar]);

    // Escape + scroll del fondo bloqueado mientras la hoja está abierta (mismo
    // comportamiento del modal base compartido).
    useEffect(() => {
        if (!isOpen) return undefined;
        const alTeclear = (e) => { if (e.key === 'Escape') cerrar(); };
        document.addEventListener('keydown', alTeclear);
        const previo = document.body.style.overflow;
        document.body.style.overflow = 'hidden';
        return () => {
            document.removeEventListener('keydown', alTeclear);
            document.body.style.overflow = previo;
        };
    }, [isOpen, cerrar]);

    // Sólo las pendientes se pueden pagar (las pagadas/anuladas las borra el
    // backend del aviso, así que normalmente no llegan acá).
    const ofertas = useMemo(
        () => ordenarOfertas(normalizarOfertas(ofertasQ.data)).filter(ofertaPendiente),
        [ofertasQ.data],
    );

    if (!isOpen) return null;

    const cargando = ofertasQ.isPending || ofertasQ.isFetching;
    const errorCarga = ofertasQ.isError;

    /**
     * Ir a pagar con el flujo de siempre. `medio` sólo decide qué bloque de la
     * pantalla de compra arranca desplegado (`tarjeta` | `transferencia`).
     */
    const irAPagar = async (oferta, medio) => {
        if (verificando) return;
        setError('');
        setVerificando(oferta.id ?? oferta.planId ?? 'verificando');
        try {
            // ¿La oferta sigue pendiente? Se pregunta al backend, no a la caché.
            const res = await ofertasQ.refetch();
            const vivas = normalizarOfertas(res?.data).filter(ofertaPendiente);
            const actual = vivas.find((o) => String(o.id) === String(oferta.id));
            if (!actual || !actual.planId) {
                // Mensaje claro en la pantalla del alumno y la hoja se cierra.
                cerrar(MENSAJE_OFERTA_NO_DISPONIBLE);
                return;
            }
            setOfertaAbierta(null);
            cerrar();
            // El catálogo de planes de ESTE alumno cambió: el plan `solo_oferta`
            // aparece en `GET /planes` sólo mientras tenga la oferta pendiente
            // (regla de la Parte A). La lista se cachea 5 minutos en la clave
            // `['planes', 'activos']`, así que se invalida para que la pantalla
            // de compra lo traiga y la preselección por `?plan_id=` lo encuentre.
            qc.invalidateQueries({ queryKey: ['planes'] });
            navigate(`/alumno/solicitar-plan?plan_id=${actual.planId}&medio=${medio}`);
        } catch (e) {
            console.error('No se pudo verificar la oferta:', e);
            setError('No se pudo verificar tu oferta. Revisa tu conexión e intenta de nuevo.');
        } finally {
            setVerificando(null);
        }
    };

    return createPortal(
        <div
            className={`fixed inset-0 flex items-end justify-center bg-black/70 md:items-center md:p-4 ${CLASES_CAPA.modalAviso}`}
            data-testid="oferta-hoja"
            role="presentation"
            onClick={(e) => { if (e.target === e.currentTarget) cerrar(); }}
        >
            <div
                role="dialog"
                aria-modal="true"
                aria-labelledby="titulo-oferta-hoja"
                className="max-h-[92dvh] w-full max-w-lg overflow-y-auto overscroll-contain rounded-t-2xl border border-zinc-700 bg-zinc-900 p-4 pb-[max(1rem,env(safe-area-inset-bottom))] shadow-2xl md:rounded-2xl md:p-5 md:pb-5"
            >
                {/* Manilla de la hoja inferior: sólo en el celular. */}
                <div className="mx-auto mb-3 h-1.5 w-10 rounded-full bg-zinc-700 md:hidden"
                    aria-hidden="true" />

                <div className="flex items-start justify-between gap-3">
                    <div className="min-w-0">
                        <h2 id="titulo-oferta-hoja" className="text-lg font-bold text-zinc-100">
                            Ofertas para ti
                        </h2>
                        <p className="mt-0.5 text-sm text-zinc-400">
                            Toca Pagar y elige cómo quieres pagar.
                        </p>
                    </div>
                    <button
                        type="button"
                        onClick={() => cerrar()}
                        aria-label="Cerrar ofertas"
                        data-testid="oferta-hoja-cerrar"
                        className="shrink-0 rounded-lg p-2 text-zinc-400 transition hover:bg-zinc-800 hover:text-zinc-100"
                    >
                        <X className="h-5 w-5" />
                    </button>
                </div>

                {error && (
                    <p className="mt-3 rounded-lg border-l-4 border-red-500 bg-red-500/10 px-3 py-2 text-sm text-red-200"
                        role="alert" data-testid="oferta-hoja-error">
                        {error}
                    </p>
                )}

                {errorCarga ? (
                    <div className="mt-4 rounded-lg border border-zinc-700 bg-zinc-800/60 p-4">
                        <p className="text-sm text-zinc-200">
                            No se pudieron cargar tus ofertas.
                        </p>
                        <button
                            type="button"
                            onClick={() => ofertasQ.refetch()}
                            data-testid="oferta-hoja-reintentar"
                            className="mt-2 rounded-lg border border-zinc-600 px-3 py-2 text-sm font-semibold text-zinc-100 hover:bg-zinc-800"
                        >
                            Reintentar
                        </button>
                    </div>
                ) : (cargando && ofertas.length === 0) ? (
                    <p className="mt-4 text-sm text-zinc-400">Cargando ofertas…</p>
                ) : ofertas.length === 0 ? (
                    <p className="mt-4 text-sm text-zinc-300" data-testid="oferta-hoja-vacia">
                        No tienes ofertas pendientes. Cuando el box te ofrezca una promo,
                        la verás acá.
                    </p>
                ) : (
                    <ul className="mt-4 space-y-3">
                        {ofertas.map((oferta) => {
                            // `clave` = id de la oferta (o el del plan si el backend no
                            // manda id): identifica la tarjeta y el selector abierto.
                            const clave = oferta.id ?? oferta.planId;
                            const abierta = ofertaAbierta !== null
                                && String(ofertaAbierta) === String(clave);
                            const ocupado = verificando !== null;
                            return (
                                <li key={clave}
                                    className="rounded-xl border border-zinc-700 bg-zinc-800/50 p-4"
                                    data-testid={`oferta-tarjeta-${clave}`}>
                                    <p className="text-base font-bold text-zinc-100 break-words"
                                        data-testid="oferta-nombre">
                                        {oferta.nombrePlan}
                                    </p>
                                    <p className="mt-1 text-xl font-bold text-[#ff8c00]"
                                        data-testid="oferta-precio">
                                        {textoPrecioOferta(oferta)}
                                    </p>
                                    <dl className="mt-3 grid grid-cols-2 gap-3">
                                        <div className="min-w-0">
                                            <dt className="text-sm text-zinc-400">Clases por mes</dt>
                                            <dd className="text-sm text-zinc-100"
                                                data-testid="oferta-clases">
                                                {textoClasesOferta(oferta)}
                                            </dd>
                                        </div>
                                        <div className="min-w-0">
                                            <dt className="text-sm text-zinc-400">Duración</dt>
                                            <dd className="text-sm text-zinc-100"
                                                data-testid="oferta-duracion">
                                                {textoDuracionOferta(oferta)}
                                            </dd>
                                        </div>
                                    </dl>
                                    <p className="mt-3 text-sm text-amber-200">
                                        {FRASE_ACTIVACION}
                                    </p>

                                    {abierta ? (
                                        <div className="mt-3 space-y-2" data-testid="oferta-medios">
                                            <p className="text-sm font-semibold text-zinc-200">
                                                ¿Cómo quieres pagar?
                                            </p>
                                            {pagoDisponible && (
                                                <button
                                                    type="button"
                                                    disabled={ocupado}
                                                    onClick={() => irAPagar(oferta, 'tarjeta')}
                                                    data-testid="oferta-pagar-tarjeta"
                                                    className="min-h-[44px] w-full rounded-lg bg-[#3B5BDB] px-4 text-sm font-bold text-white transition-colors hover:bg-[#4F6BE3] disabled:opacity-50"
                                                >
                                                    {ocupado ? 'Revisando tu oferta…' : 'Tarjeta (Mercado Pago)'}
                                                </button>
                                            )}
                                            <button
                                                type="button"
                                                disabled={ocupado}
                                                onClick={() => irAPagar(oferta, 'transferencia')}
                                                data-testid="oferta-pagar-transferencia"
                                                className="min-h-[44px] w-full rounded-lg border border-zinc-600 px-4 text-sm font-bold text-zinc-100 transition-colors hover:bg-zinc-800 disabled:opacity-50"
                                            >
                                                {ocupado ? 'Revisando tu oferta…' : 'Transferencia'}
                                            </button>
                                            <button
                                                type="button"
                                                disabled={ocupado}
                                                onClick={() => setOfertaAbierta(null)}
                                                className="min-h-[44px] w-full rounded-lg px-4 text-sm font-semibold text-zinc-400 hover:text-zinc-200"
                                            >
                                                Cancelar
                                            </button>
                                        </div>
                                    ) : (
                                        <button
                                            type="button"
                                            disabled={ocupado}
                                            onClick={() => {
                                                setError('');
                                                setOfertaAbierta(clave);
                                            }}
                                            data-testid="oferta-pagar"
                                            className="mt-3 min-h-[44px] w-full rounded-lg bg-[#ff8c00] px-4 text-sm font-bold text-[#1a0f00] transition-colors hover:bg-[#ff9e2e] disabled:opacity-50"
                                        >
                                            Pagar
                                        </button>
                                    )}
                                </li>
                            );
                        })}
                    </ul>
                )}
            </div>
        </div>,
        document.body,
    );
};

export default HojaOfertaPlan;
