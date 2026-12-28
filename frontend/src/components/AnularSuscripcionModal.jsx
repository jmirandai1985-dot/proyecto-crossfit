import React, { useState } from 'react';
import ModalBase from './ModalBase';
import { useAnulacionPrevia, useAnularSuscripcion } from '../hooks/queries';
import { fmtFechaChile } from '../utils/fecha';
import {
    MOTIVOS_ANULACION, MOTIVO_OTRO, mensajeValidacionAnulacion,
    textoAvisoReservas,
} from '../utils/anularPlan';

const CLASE_INPUT = 'w-full px-3 py-2 border border-zinc-700 bg-zinc-800 text-zinc-100 rounded-lg focus:outline-none focus:ring-2 focus:ring-orange-500';
const CLASE_BOTON_SECUNDARIO = 'flex-1 px-4 py-2 border border-zinc-700 text-zinc-300 rounded-lg hover:bg-zinc-800/50 transition-colors font-medium disabled:opacity-50';
const CLASE_BOTON_ROJO = 'flex-1 px-4 py-2 bg-red-600 text-white rounded-lg hover:bg-red-700 transition-colors font-medium disabled:opacity-50 disabled:cursor-not-allowed';

/**
 * Modal "Anular plan" (pestaña Planes de la ficha del alumno, solo admin).
 *
 * Anulación DEFINITIVA de un plan activo: no existe "restaurar". La
 * confirmación deja claro que el pago y el ingreso NO se modifican; el modal
 * sólo manda motivo (lista fija) y, con "Otro", el texto libre.
 *
 * Reglas de la UI:
 *  - aviso naranja con la cantidad de reservas futuras (sólo si N > 0);
 *  - recuadro verde: "El pago y el ingreso no se modifican.";
 *  - motivo en 4 botones (grilla de 2 columnas); el texto aparece sólo con "Otro";
 *  - validación inline con `aria-live`; mientras guarda, todo deshabilitado;
 *  - el error del servidor (409/404/422) se muestra TAL CUAL llega.
 */
const AnularSuscripcionModal = ({ suscripcion, planes = [], onCerrar, onAnulado }) => {
    const planActual = planes.find(
        (p) => String(p.id) === String(suscripcion?.plan_id)) || null;
    const nombrePlan = planActual?.nombre || `Plan ID ${suscripcion?.plan_id}`;

    const [motivo, setMotivo] = useState('');
    const [motivoTexto, setMotivoTexto] = useState('');
    const [errorValidacion, setErrorValidacion] = useState('');
    const [errorServidor, setErrorServidor] = useState('');

    const previaQ = useAnulacionPrevia(suscripcion?.id, true);
    const reservasFuturas = Number(previaQ.data?.reservas_futuras) || 0;
    const avisoReservas = textoAvisoReservas(reservasFuturas);
    const anular = useAnularSuscripcion();

    const elegirMotivo = (valor) => {
        setMotivo(valor);
        setErrorValidacion('');
        setErrorServidor('');
    };

    const confirmar = async () => {
        setErrorServidor('');
        const problema = mensajeValidacionAnulacion(motivo, motivoTexto);
        setErrorValidacion(problema);
        if (problema) return;
        try {
            const data = await anular.mutateAsync({
                suscripcionId: suscripcion.id,
                motivo,
                motivoTexto,
            });
            onAnulado?.(data);
            onCerrar?.();
        } catch (e) {
            // El mensaje del servidor (409/404/422) se muestra TAL CUAL llega.
            const detalle = e?.response?.data?.detail;
            setErrorServidor(typeof detalle === 'string'
                ? detalle : 'No se pudo anular el plan.');
        }
    };

    const fechas = `${fmtFechaChile(suscripcion?.fecha_inicio) || '—'} → `
        + `${fmtFechaChile(suscripcion?.fecha_expiracion) || '—'}`;

    return (
        <ModalBase
            onClose={onCerrar}
            labelledBy="titulo-anular-suscripcion"
            bloquearCierre={anular.isPending}
            overlayClassName="p-4"
            testId="modal-anular-suscripcion"
            cardClassName="bg-zinc-900 rounded-xl border border-zinc-700 shadow-2xl w-full max-w-md max-h-[90vh] overflow-y-auto p-5"
        >
            <h2 id="titulo-anular-suscripcion" className="text-lg font-bold text-zinc-100">
                Anular plan
            </h2>
            <p className="mt-1 text-sm font-medium text-zinc-200 truncate"
                data-testid="anular-plan-nombre">
                {nombrePlan}
            </p>
            <p className="text-xs text-zinc-500" data-testid="anular-plan-fechas">
                {fechas}
            </p>

            <div className="mt-4 space-y-3">
                {avisoReservas && (
                    <p
                        className="rounded-lg border-l-4 border-orange-500 bg-orange-500/10 px-3 py-2 text-sm text-orange-200"
                        data-testid="anular-aviso-reservas"
                    >
                        {avisoReservas}
                    </p>
                )}
                <p
                    className="rounded-lg border-l-4 border-emerald-500 bg-emerald-500/10 px-3 py-2 text-sm text-emerald-200"
                    data-testid="anular-aviso-pago"
                >
                    El pago y el ingreso no se modifican.
                </p>

                <div>
                    <p className="block text-xs font-bold text-zinc-400 uppercase tracking-wide mb-1">
                        Motivo
                    </p>
                    <div
                        className="grid grid-cols-2 gap-2"
                        role="group"
                        aria-label="Motivo de la anulación"
                    >
                        {MOTIVOS_ANULACION.map((opcion) => {
                            const activo = motivo === opcion.valor;
                            return (
                                <button
                                    key={opcion.valor}
                                    type="button"
                                    onClick={() => elegirMotivo(opcion.valor)}
                                    aria-pressed={activo}
                                    disabled={anular.isPending}
                                    data-testid={`anular-motivo-${opcion.valor}`}
                                    className={`min-h-[44px] rounded-lg border px-3 py-2 text-sm font-medium transition-colors disabled:opacity-50 disabled:cursor-not-allowed ${activo
                                        ? 'border-orange-500 bg-orange-500/15 text-orange-200'
                                        : 'border-zinc-700 text-zinc-300 hover:border-zinc-500'}`}
                                >
                                    {opcion.etiqueta}
                                </button>
                            );
                        })}
                    </div>
                </div>

                {motivo === MOTIVO_OTRO && (
                    <div>
                        <label
                            htmlFor="anular-motivo-texto"
                            className="block text-xs font-bold text-zinc-400 uppercase tracking-wide mb-1"
                        >
                            Describe el motivo
                        </label>
                        <textarea
                            id="anular-motivo-texto"
                            rows={3}
                            maxLength={300}
                            value={motivoTexto}
                            disabled={anular.isPending}
                            onChange={(e) => {
                                setMotivoTexto(e.target.value);
                                setErrorValidacion('');
                                setErrorServidor('');
                            }}
                            placeholder="Escribe el motivo de la anulación"
                            data-testid="anular-motivo-texto"
                            className={CLASE_INPUT}
                        />
                    </div>
                )}

                <p
                    role="status"
                    aria-live="polite"
                    className={`text-sm text-amber-300 ${errorValidacion ? '' : 'sr-only'}`}
                    data-testid="anular-validacion"
                >
                    {errorValidacion}
                </p>

                {errorServidor && (
                    <p className="text-sm text-red-400" data-testid="anular-error">
                        {errorServidor}
                    </p>
                )}

                <div className="flex gap-3 pt-2">
                    <button
                        type="button"
                        onClick={onCerrar}
                        disabled={anular.isPending}
                        data-testid="anular-cancelar"
                        className={CLASE_BOTON_SECUNDARIO}
                    >
                        Cancelar
                    </button>
                    <button
                        type="button"
                        onClick={confirmar}
                        disabled={anular.isPending}
                        data-testid="anular-confirmar"
                        className={CLASE_BOTON_ROJO}
                    >
                        {anular.isPending ? 'Anulando...' : 'Anular plan'}
                    </button>
                </div>
            </div>
        </ModalBase>
    );
};

export default AnularSuscripcionModal;


