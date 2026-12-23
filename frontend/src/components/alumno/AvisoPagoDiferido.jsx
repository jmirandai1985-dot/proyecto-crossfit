import React, { useRef } from 'react';
// Modal base COMPARTIDO (overlay, Escape, scroll del fondo bloqueado, foco
// inicial y `role="dialog"`): el mismo que usa la confirmación de cancelar la
// reserva en el inicio del alumno.
import ModalBase from '../ModalBase';
import { CLASES_CAPA } from '../../utils/capas';
import { textoAviso } from '../../utils/pagoDiferido';

/**
 * Pop-up de aviso del PLAN DIFERIDO ("paga después").
 *
 * Sale el día de pago acordado y, pasada la fecha, UNA vez al día (lo decide el
 * backend con `mostrar_aviso`; no se recalcula nada acá). El texto y los dos
 * botones son los mismos para los dos casos:
 *
 *   · "Pagar ahora": cierra el aviso y abre el panel inferior de pago;
 *   · "Lo hago más tarde": sólo cierra (el aviso vuelve mañana si sigue impago).
 *
 * Cerrar por cualquier vía (botón, X, Escape o clic en el fondo) llama
 * `onCerrar`, que registra el aviso como visto. Usa la capa `modalAviso` para
 * quedar SIEMPRE por encima de la campana de notificaciones.
 *
 * Los estilos viven en `pages/alumno/inicioMobile.css` bajo `.ub-inicio .pd-*`.
 */
const AvisoPagoDiferido = ({ deuda, nombre, onPagarAhora, onCerrar }) => {
    const pagarRef = useRef(null);

    if (!deuda) return null;

    const { titulo, cuerpo, nota } = textoAviso(deuda, nombre);

    return (
        <ModalBase
            onClose={onCerrar}
            labelledBy="titulo-aviso-pago-diferido"
            capa={CLASES_CAPA.modalAviso}
            focoInicialRef={pagarRef}
            overlayClassName="p-4"
            testId="aviso-pago-diferido"
            cardClassName="pd-raiz pd-pop w-full max-w-md overflow-hidden"
        >
            <div className="pd-pop-cuerpo">
                <h2 id="titulo-aviso-pago-diferido" className="pd-pop-titulo">
                    {titulo}
                </h2>
                <p className="pd-pop-texto" data-testid="aviso-pago-diferido-cuerpo">
                    {cuerpo}
                </p>
                <p className="pd-pop-nota">{nota}</p>

                <div className="pd-pop-acciones">
                    <button
                        type="button"
                        ref={pagarRef}
                        className="pd-btn pd-btn-primario"
                        onClick={onPagarAhora}
                        data-testid="pd-pagar-ahora"
                    >
                        Pagar ahora
                    </button>
                    <button
                        type="button"
                        className="pd-btn pd-btn-secundario"
                        onClick={onCerrar}
                        data-testid="pd-mas-tarde"
                    >
                        Lo hago más tarde
                    </button>
                </div>
            </div>
        </ModalBase>
    );
};

export default AvisoPagoDiferido;
