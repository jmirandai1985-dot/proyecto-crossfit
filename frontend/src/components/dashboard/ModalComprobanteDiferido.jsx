import React, { useEffect, useState } from 'react';
import { createPortal } from 'react-dom';
// El comprobante se pide al endpoint AUTENTICADO (blob): la URL de
// /static/uploads/... se sirve sin token, así que el voucher NO se abre por URL
// pública. Es el MISMO hook que usa el comprobante de "Solicitudes" (plazo,
// revoke del blob y detalle del error incluidos).
import { useDocumentoAutenticado } from '../../hooks/useDocumentoAutenticado';
import {
    AVISO_REVISAR,
    TEXTO_RECHAZO,
    TITULO_MODAL,
    datosComprobante,
    nombreArchivoVoucher,
    urlVoucherDiferido,
} from '../../utils/pagoDiferidoAdmin';
import './pagosDiferidosAdmin.css';

/**
 * Modal "Ver comprobante" de un pago diferido (deuda en revisión).
 *
 * Muestra alumno, plan, monto y fecha acordada, el comprobante (imagen o PDF) y
 * el aviso de revisar el monto y la fecha. Abajo: "Rechazar" (el motivo es
 * OPCIONAL: el backend lo acepta vacío) y "Aprobar pago".
 *
 * Se monta por PORTAL a <body> para quedar sobre las hojas inferiores del
 * inicio móvil y sobre el menú del Dashboard.
 *
 * `enviando` lo maneja el panel: mientras hay una petición en vuelo los dos
 * botones quedan deshabilitados (no se puede tocar dos veces) y el modal no se
 * cierra (ni con Escape ni con clic afuera).
 */
const ModalComprobanteDiferido = ({
    deuda, enviando = false, error = '', onAprobar, onRechazar, onCerrar,
}) => {
    // 'ver' = botones Rechazar / Aprobar pago; 'rechazar' = motivo + confirmar.
    const [paso, setPaso] = useState('ver');
    const [motivo, setMotivo] = useState('');
    const [errorDescarga, setErrorDescarga] = useState('');
    const datos = datosComprobante(deuda);
    const { preview, descargando, descargar, reintentar } = useDocumentoAutenticado({
        previewUrl: urlVoucherDiferido(deuda?.id),
        nombreFallback: nombreArchivoVoucher(deuda?.id),
    });

    // Escape cierra sólo si no hay nada en vuelo.
    useEffect(() => {
        const alTeclear = (e) => {
            if (e.key === 'Escape' && !enviando) onCerrar?.();
        };
        document.addEventListener('keydown', alTeclear);
        return () => document.removeEventListener('keydown', alTeclear);
    }, [enviando, onCerrar]);

    if (!deuda) return null;

    const bajarComprobante = async () => {
        setErrorDescarga('');
        const res = await descargar();
        if (!res?.ok) {
            setErrorDescarga(res?.error || 'No se pudo descargar el comprobante.');
        }
    };

    return createPortal(
        <div
            className="pgd-raiz pgd-capa"
            data-testid="modal-comprobante-diferido"
            onClick={() => { if (!enviando) onCerrar?.(); }}
            role="presentation"
        >
            <div
                className="pgd-modal"
                role="dialog"
                aria-modal="true"
                aria-labelledby="pgd-modal-titulo"
                onClick={(e) => e.stopPropagation()}
            >
                <div className="pgd-modal-head">
                    <h3 id="pgd-modal-titulo" className="pgd-modal-titulo">
                        {TITULO_MODAL}
                    </h3>
                    <button
                        type="button"
                        className="pgd-cerrar-x"
                        onClick={onCerrar}
                        disabled={enviando}
                        aria-label="Cerrar"
                        data-testid="diferido-cerrar-x"
                    >
                        ×
                    </button>
                </div>

                <div className="pgd-modal-body">
                    <div className="pgd-datos">
                        <div className="pgd-datos-fila">
                            <span>Alumno</span>
                            <span data-testid="diferido-alumno">{datos.alumno}</span>
                        </div>
                        <div className="pgd-datos-fila">
                            <span>Plan</span>
                            <span data-testid="diferido-plan">{datos.plan}</span>
                        </div>
                        <div className="pgd-datos-fila">
                            <span>Monto</span>
                            <span data-testid="diferido-monto">{datos.monto}</span>
                        </div>
                        <div className="pgd-datos-fila">
                            <span>Fecha de pago acordada</span>
                            <span data-testid="diferido-fecha">{datos.fechaPago}</span>
                        </div>
                    </div>

                    <p className="pgd-aviso" data-testid="diferido-aviso">{AVISO_REVISAR}</p>

                    {preview.loading ? (
                        <div className="pgd-preview">
                            <div className="pgd-spinner" aria-label="Cargando el comprobante" />
                        </div>
                    ) : preview.error ? (
                        <div className="pgd-preview">
                            <div>
                                <p className="pgd-preview-error" data-testid="diferido-preview-error">
                                    {preview.error}
                                </p>
                                <button
                                    type="button"
                                    className="pgd-btn pgd-btn-cerrar"
                                    onClick={reintentar}
                                    data-testid="diferido-preview-reintentar"
                                >
                                    Reintentar
                                </button>
                            </div>
                        </div>
                    ) : preview.blobUrl ? (
                        <div className="pgd-preview">
                            <div style={{ width: '100%' }}>
                                <div className="pgd-preview-acciones">
                                    <a
                                        className="pgd-enlace"
                                        href={preview.blobUrl}
                                        target="_blank"
                                        rel="noreferrer"
                                    >
                                        Abrir en pestaña nueva
                                    </a>
                                    <button
                                        type="button"
                                        className="pgd-enlace"
                                        onClick={bajarComprobante}
                                        disabled={descargando}
                                        data-testid="diferido-descargar"
                                    >
                                        {descargando ? 'Descargando…' : 'Descargar'}
                                    </button>
                                </div>
                                {String(preview.mime).includes('pdf') ? (
                                    <iframe
                                        src={preview.blobUrl}
                                        title="Comprobante en PDF"
                                        data-testid="diferido-preview-pdf"
                                    />
                                ) : (
                                    <img
                                        src={preview.blobUrl}
                                        alt={`Comprobante de ${datos.alumno}`}
                                        data-testid="diferido-preview-imagen"
                                    />
                                )}
                                {errorDescarga && <p className="pgd-error">{errorDescarga}</p>}
                            </div>
                        </div>
                    ) : (
                        <div className="pgd-preview">
                            <p className="pgd-preview-error">Sin vista previa del comprobante.</p>
                        </div>
                    )}

                    {paso === 'rechazar' && (
                        <div className="pgd-rechazo-caja">
                            <label htmlFor="pgd-motivo-rechazo" className="pgd-nota">
                                Motivo del rechazo (opcional; el alumno lo ve en su panel)
                            </label>
                            <textarea
                                id="pgd-motivo-rechazo"
                                className="pgd-textarea"
                                maxLength={500}
                                value={motivo}
                                disabled={enviando}
                                onChange={(e) => setMotivo(e.target.value)}
                                placeholder="Ej: el monto no coincide con el saldo acordado"
                                data-testid="diferido-motivo"
                            />
                            <p className="pgd-nota">{TEXTO_RECHAZO}</p>
                        </div>
                    )}

                    {error && (
                        <p className="pgd-error" data-testid="diferido-error">{error}</p>
                    )}
                </div>

                <div className="pgd-modal-foot">
                    {paso === 'rechazar' ? (
                        <>
                            <button
                                type="button"
                                className="pgd-btn pgd-btn-cerrar"
                                onClick={() => setPaso('ver')}
                                disabled={enviando}
                                data-testid="diferido-rechazo-volver"
                            >
                                Volver
                            </button>
                            <button
                                type="button"
                                className="pgd-btn pgd-btn-rechazar"
                                onClick={() => onRechazar?.(motivo.trim())}
                                disabled={enviando}
                                data-testid="diferido-rechazo-confirmar"
                            >
                                {enviando ? 'Rechazando…' : 'Confirmar rechazo'}
                            </button>
                        </>
                    ) : (
                        <>
                            <button
                                type="button"
                                className="pgd-btn pgd-btn-rechazar"
                                onClick={() => setPaso('rechazar')}
                                disabled={enviando}
                                data-testid="diferido-rechazar"
                            >
                                Rechazar
                            </button>
                            <button
                                type="button"
                                className="pgd-btn pgd-btn-aprobar"
                                onClick={() => onAprobar?.()}
                                disabled={enviando}
                                data-testid="diferido-aprobar"
                            >
                                {enviando ? 'Aprobando…' : 'Aprobar pago'}
                            </button>
                        </>
                    )}
                </div>
            </div>
        </div>,
        document.body,
    );
};

export default ModalComprobanteDiferido;
