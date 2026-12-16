import React, { useRef } from 'react';
import ModalBase from './ModalBase';
import { CLASES_CAPA } from '../utils/capas';

/**
 * Confirmación de baja del padrón de Alumnos (antes era `window.confirm`).
 *
 * POR QUÉ EXISTE: la baja retira el acceso del alumno y no se deshace desde el panel;
 * un modal propio muestra el NOMBRE del alumno, permite cancelar y bloquea el cierre
 * mientras la petición está en vuelo (como `ModalMotivoRechazo`). Se monta condicional
 * (`{bajaPendiente && <ModalConfirmarBaja … />}`), así que arranca limpio en cada apertura.
 *
 * Va en la capa `confirmacion` para quedar SIEMPRE por encima de la ficha (que es de
 * donde suele pedirse la baja) y de los modales z-50 abiertos desde ella.
 */
const ModalConfirmarBaja = ({ alumno, enviando = false, onConfirmar, onCancelar }) => {
    const cancelarRef = useRef(null);
    if (!alumno) return null;
    const nombre = alumno.nombre || 'este alumno';
    return (
        <ModalBase
            onClose={onCancelar}
            labelledBy="titulo-confirmar-baja"
            capa={CLASES_CAPA.confirmacion}
            testId="modal-confirmar-baja"
            bloquearCierre={enviando}
            focoInicialRef={cancelarRef}
            overlayClassName="p-4"
            cardClassName="bg-zinc-900 rounded-xl border border-red-500/40 shadow-2xl w-full max-w-md p-5"
        >
            <h2 id="titulo-confirmar-baja" className="text-lg font-bold text-zinc-100">
                Dar de baja al alumno
            </h2>
            <p className="mt-2 text-sm text-zinc-300">
                ¿Dar de baja a <span className="font-semibold text-zinc-100">{nombre}</span>?
                Perderá el acceso. Su historial se conserva.
            </p>
            <div className="mt-5 flex gap-3">
                <button
                    type="button"
                    ref={cancelarRef}
                    onClick={onCancelar}
                    disabled={enviando}
                    data-testid="cancelar-baja"
                    className="flex-1 px-4 py-2 border border-zinc-700 text-zinc-300 rounded-lg hover:bg-zinc-800/50 transition-colors font-medium disabled:opacity-50"
                >
                    Cancelar
                </button>
                <button
                    type="button"
                    onClick={onConfirmar}
                    disabled={enviando}
                    data-testid="confirmar-baja"
                    className="flex-1 px-4 py-2 bg-red-600 hover:bg-red-700 text-white rounded-lg transition-colors font-semibold disabled:opacity-50"
                >
                    {enviando ? 'Dando de baja...' : 'Dar de baja'}
                </button>
            </div>
        </ModalBase>
    );
};

export default ModalConfirmarBaja;
