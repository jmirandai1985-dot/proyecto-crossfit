import React, { useRef, useState } from 'react';
// Panel inferior COMPARTIDO de la app (misma hoja que el gráfico de RM): trae
// la X, el cierre con Escape, el clic en el fondo y el botón atrás.
import BottomSheet from '../BottomSheet';
import {
    usePagarPagoDiferidoConTarjeta,
    useSubirArchivoPrivado,
    useSubirComprobantePagoDiferido,
} from '../../hooks/queries';
import {
    ESTADO_EN_REVISION,
    MENSAJE_EN_REVISION,
    NOTA_METODOS,
    detallePanel,
    motivoRechazo,
    saldoPanel,
} from '../../utils/pagoDiferido';

/**
 * Panel inferior del PLAN DIFERIDO ("paga después") del alumno.
 *
 * Se abre al tocar la etiqueta "Plan diferido" del inicio. Muestra el saldo y la
 * fecha acordada y ofrece los DOS caminos de pago:
 *
 *   · "Pagar con tarjeta": `POST /pagos-diferidos/mio/pagar-con-tarjeta` devuelve
 *     `init_point` y se redirige a Mercado Pago (igual que en Solicitar plan). El
 *     monto lo pone el backend; acá no viaja plata.
 *   · "Subir comprobante de transferencia": el archivo va al almacenamiento
 *     PRIVADO (`useSubirArchivoPrivado`, `?privado=1`) y su URL se manda a
 *     `POST /pagos-diferidos/mio/comprobante`; la deuda queda `en_revision`.
 *
 * Con el comprobante en revisión NO se ofrecen botones de pago (mensaje propio).
 * Si el admin rechazó el comprobante, se muestra el motivo (`comentario_admin`)
 * con tono cordial y vuelven los botones.
 *
 * Los estilos viven en `pages/alumno/inicioMobile.css` bajo `.ub-inicio .pd-*`
 * (misma paleta del inicio); este panel sólo se usa desde el Inicio móvil.
 */
const PanelPagoDiferido = ({ deuda, isOpen, onCerrar }) => {
    const pagarTarjeta = usePagarPagoDiferidoConTarjeta();
    const subirArchivo = useSubirArchivoPrivado();
    const subirComprobante = useSubirComprobantePagoDiferido();
    const inputRef = useRef(null);
    // "Yendo a pagar": queda en true al redirigir para que no se pueda tocar dos
    // veces el botón principal mientras sale el checkout.
    const [yendoAPagar, setYendoAPagar] = useState(false);
    const [subiendo, setSubiendo] = useState(false);
    const [error, setError] = useState('');

    const cerrar = () => {
        setError('');
        onCerrar();
    };

    if (!isOpen || !deuda) return null;

    const enRevision = String(deuda.estado || '').toLowerCase() === ESTADO_EN_REVISION;
    const motivo = motivoRechazo(deuda);
    const ocupado = yendoAPagar || subiendo
        || pagarTarjeta.isPending || subirArchivo.isPending || subirComprobante.isPending;

    const pagarConTarjeta = async () => {
        if (ocupado) return;
        setError('');
        setYendoAPagar(true);
        try {
            const pago = await pagarTarjeta.mutateAsync();
            if (!pago?.init_point) {
                throw new Error('Mercado Pago no devolvió el link de pago');
            }
            // Checkout Pro: se sale a Mercado Pago y se vuelve a
            // /alumno/pago/resultado/<pago_id>. Nada de esto cierra la deuda: eso
            // lo hace el webhook, no el navegador.
            window.location.href = pago.init_point;
        } catch (err) {
            setError(
                err?.response?.data?.detail
                || 'No se pudo iniciar el pago con tarjeta. Intenta de nuevo o sube tu comprobante.',
            );
            setYendoAPagar(false);
        }
    };

    const elegirArchivo = () => {
        if (ocupado) return;
        setError('');
        inputRef.current?.click();
    };

    const subirComprobanteDeArchivo = async (evento) => {
        const archivo = evento.target.files?.[0] || null;
        // Se limpia el input para poder volver a elegir el MISMO archivo.
        evento.target.value = '';
        if (!archivo || ocupado) return;
        setError('');
        setSubiendo(true);
        try {
            const url = await subirArchivo.mutateAsync(archivo);
            if (!url) throw new Error('El archivo no se subió');
            await subirComprobante.mutateAsync(url);
        } catch (err) {
            setError(
                err?.response?.data?.detail
                || 'No se pudo subir el comprobante. Intenta de nuevo.',
            );
        } finally {
            setSubiendo(false);
        }
    };

    return (
        <BottomSheet isOpen={isOpen} onClose={cerrar} title="Plan diferido">
            {/* `.pd-raiz` = paleta y estilos del plan diferido (sirven igual
                dentro del Inicio y en "Solicitar plan"). */}
            <div className="pd-raiz">
                <div className="pd-panel" data-testid="panel-pago-diferido">
                    <p className="pd-saldo" data-testid="pd-saldo">{saldoPanel(deuda)}</p>
                    <p className="pd-detalle">{detallePanel(deuda)}</p>

                    {enRevision ? (
                        <p className="pd-revision" role="status" data-testid="pd-en-revision">
                            {MENSAJE_EN_REVISION}
                        </p>
                    ) : (
                        <>
                            {motivo && (
                                <p className="pd-rechazo" role="status" data-testid="pd-motivo-rechazo">
                                    {motivo}
                                </p>
                            )}

                            <button
                                type="button"
                                className="pd-btn pd-btn-primario"
                                onClick={pagarConTarjeta}
                                disabled={ocupado}
                                data-testid="pd-pagar-tarjeta"
                            >
                                {yendoAPagar || pagarTarjeta.isPending
                                    ? 'Abriendo Mercado Pago...'
                                    : 'Pagar con tarjeta'}
                            </button>

                            <button
                                type="button"
                                className="pd-btn pd-btn-secundario"
                                onClick={elegirArchivo}
                                disabled={ocupado}
                                data-testid="pd-subir-comprobante"
                            >
                                {subiendo
                                    ? 'Subiendo comprobante...'
                                    : 'Subir comprobante de transferencia'}
                            </button>

                            <input
                                ref={inputRef}
                                type="file"
                                accept="image/*,application/pdf"
                                className="pd-input"
                                onChange={subirComprobanteDeArchivo}
                                aria-label="Comprobante de transferencia"
                                tabIndex={-1}
                                data-testid="pd-input-comprobante"
                            />

                            {error && (
                                <p className="pd-error" role="alert" data-testid="pd-error">
                                    {error}
                                </p>
                            )}

                            <p className="pd-nota">{NOTA_METODOS}</p>
                        </>
                    )}
                </div>
            </div>
        </BottomSheet>
    );
};

export default PanelPagoDiferido;
