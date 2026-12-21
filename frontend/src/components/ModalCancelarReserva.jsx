import React, { useMemo, useRef } from 'react';
import ModalBase from './ModalBase';
import { situacionCancelacion } from '../utils/reglaCancelacion';

/**
 * Confirmación de cancelar una reserva (alumno).
 *
 * Reemplaza el `window.confirm` de "Mis Reservas" y es el MISMO modal del botón
 * "Cancelar reserva" del inicio (hero "Tu clase de hoy"). El aviso sale de
 * `situacionCancelacion` (`utils/reglaCancelacion.js`), la única función que
 * calcula el margen, así que las dos pantallas no pueden decir cosas distintas:
 *
 *   * con margen suficiente: "Si cancelas, la clase vuelve a tu plan."
 *   * con menos de 30 minutos: "Faltan menos de 30 minutos para la clase. Si
 *     cancelas ahora, se te descontará la clase."
 *   * si la clase ya empezó: "Esta clase ya empezó. Si cancelas, se te
 *     descontará la clase."
 *   * plan ilimitado (o reserva sin cargo): "Se liberará tu cupo."
 *
 * Accesible: `ModalBase` pone `role="dialog"`, `aria-modal`, foco inicial en
 * "Mantener reserva", cierre con Escape y con clic en el fondo (salvo que haya
 * una cancelación en vuelo). Cancelar la reserva es una acción destructiva: el
 * foco arranca en la opción segura y el error del backend se muestra tal cual.
 */
const ModalCancelarReserva = ({
    reserva,
    esIlimitado = false,
    enviando = false,
    error = '',
    onConfirmar,
    onCancelar,
}) => {
    const mantenerRef = useRef(null);

    const situacion = useMemo(() => situacionCancelacion({
        claseFecha: reserva?.clase_fecha || reserva?.fecha,
        horaInicio: reserva?.hora_inicio,
        esIlimitado,
        tokensGastados: reserva?.tokens_gastados ?? 1,
    }), [reserva, esIlimitado]);

    if (!reserva) return null;

    const disciplina = reserva.disciplina_nombre || 'Clase';
    const hora = reserva.hora_inicio || '';

    return (
        <ModalBase
            onClose={onCancelar}
            labelledBy="titulo-cancelar-reserva"
            bloquearCierre={enviando}
            focoInicialRef={mantenerRef}
            overlayClassName="p-4"
            testId="modal-cancelar-reserva"
            cardClassName="bg-white rounded-xl shadow-xl w-full max-w-md overflow-hidden"
        >
            <div className="bg-red-600 text-white px-6 py-4">
                <h2 id="titulo-cancelar-reserva" className="text-lg font-bold">
                    Cancelar reserva
                </h2>
                <p className="text-red-100 text-sm">Esta acción libera tu cupo en la clase.</p>
            </div>

            <div className="p-6 space-y-4">
                <div className="bg-gray-50 rounded-xl p-4">
                    <p className="font-bold text-gray-900" data-testid="cancelar-reserva-clase">
                        {disciplina}{hora ? ` · ${hora}` : ''}
                    </p>
                    <p
                        className="mt-1 text-sm text-gray-700"
                        data-testid="cancelar-reserva-aviso"
                    >
                        {situacion.texto}
                    </p>
                </div>

                {error && (
                    <p
                        role="alert"
                        className="p-3 bg-red-50 border border-red-200 rounded-lg text-sm text-red-700"
                        data-testid="cancelar-reserva-error"
                    >
                        {error}
                    </p>
                )}

                <div className="flex gap-3 pt-1">
                    <button
                        type="button"
                        ref={mantenerRef}
                        onClick={onCancelar}
                        disabled={enviando}
                        data-testid="cancelar-reserva-mantener"
                        className="flex-1 px-4 py-3 border border-gray-300 text-gray-700 rounded-xl hover:bg-gray-50 font-medium text-sm transition-colors disabled:opacity-50"
                    >
                        Mantener reserva
                    </button>
                    <button
                        type="button"
                        onClick={onConfirmar}
                        disabled={enviando}
                        data-testid="cancelar-reserva-confirmar"
                        className="flex-1 px-4 py-3 bg-red-600 text-white rounded-xl hover:bg-red-700 font-bold text-sm transition-colors disabled:opacity-50 disabled:cursor-not-allowed"
                    >
                        {enviando ? 'Cancelando...' : 'Cancelar reserva'}
                    </button>
                </div>
            </div>
        </ModalBase>
    );
};

export default ModalCancelarReserva;
