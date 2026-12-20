import React, { useCallback, useEffect, useState } from 'react';
import api from '../services/api';
import {
    estadoBotonInvitacion, etiquetaInvitacionPrueba,
} from '../utils/alumnos';

/**
 * Modal de invitación manual para un alumno EN PRUEBA (columna "Correo" del padrón
 * cuando el filtro `plan=en_prueba` está activo).
 *
 * 1. Abre con la VISTA PREVIA del backend (GET `.../invitacion/vista-previa`,
 *    solo admin, sin efectos): el backend elige el correo según `estado_prueba`
 *    (recordatorio de clase de prueba o invitación a contratar plan) y lo arma con
 *    las MISMAS funciones que el envío real.
 * 2. Muestra asunto + HTML en un iframe `sandbox=""` + `srcDoc` (sin scripts y
 *    sin inyectar HTML crudo en el DOM de la página).
 * 3. "Enviar" hace el POST real (`.../invitacion`, dedupe diaria en el backend).
 *    Si falla, el error queda a la vista y el botón NO se marca como enviado; si
 *    sale bien, avisa al padre (`onEnviado`) y el botón queda deshabilitado con
 *    "Enviado hoy HH:MM" (hora de Chile).
 */
const ModalInvitacionPrueba = ({ alumno, onClose, onEnviado = null }) => {
    const [cargando, setCargando] = useState(true);
    const [preview, setPreview] = useState(null);
    const [errorPreview, setErrorPreview] = useState('');
    const [enviando, setEnviando] = useState(false);
    const [enviadoEn, setEnviadoEn] = useState(null);
    const [mensaje, setMensaje] = useState('');
    const [errorEnvio, setErrorEnvio] = useState('');

    const cargarPreview = useCallback(async () => {
        if (!alumno?.id) return;
        setCargando(true);
        setErrorPreview('');
        try {
            const { data } = await api.get(
                `/api/v1/admin/alumnos-prueba/${alumno.id}/invitacion/vista-previa`);
            setPreview(data || null);
        } catch (err) {
            setPreview(null);
            setErrorPreview(err.response?.data?.detail || 'No se pudo armar el correo');
        } finally {
            setCargando(false);
        }
    }, [alumno?.id]);

    useEffect(() => {
        setEnviadoEn(null);
        setMensaje('');
        setErrorEnvio('');
        cargarPreview();
    }, [cargarPreview]);

    const enviar = async () => {
        if (!alumno?.id || enviando) return;
        setEnviando(true);
        setErrorEnvio('');
        setMensaje('');
        try {
            const { data } = await api.post(
                `/api/v1/admin/alumnos-prueba/${alumno.id}/invitacion`);
            if (data?.exito) {
                const momento = data.enviado_en || new Date().toISOString();
                setEnviadoEn(momento);
                setMensaje(data.ya_enviado
                    ? 'Este correo ya se había enviado hoy.'
                    : 'Correo enviado.');
                onEnviado?.(momento);
            } else {
                // Fallo de SMTP u otro: el botón NO queda marcado como enviado.
                setErrorEnvio(data?.detalle_error
                    || 'No se pudo enviar el correo (revisar SMTP y el correo del alumno).');
            }
        } catch (err) {
            setErrorEnvio(err.response?.data?.detail || 'No se pudo enviar el correo');
        } finally {
            setEnviando(false);
        }
    };

    if (!alumno) return null;

    const ultimoEnvio = enviadoEn || preview?.ultimo_envio || null;
    const estadoBoton = estadoBotonInvitacion(ultimoEnvio);
    const deshabilitado = cargando || Boolean(errorPreview) || !preview
        || enviando || estadoBoton.deshabilitado;

    return (
        <div
            className="fixed inset-0 bg-black bg-opacity-50 flex items-center justify-center z-50 p-4"
            role="dialog"
            aria-modal="true"
            aria-label="Vista previa del correo"
            data-testid="modal-invitacion-prueba"
        >
            <div className="bg-zinc-900 rounded-lg shadow-xl max-w-3xl w-full max-h-[90vh] flex flex-col">
                <div className="bg-blue-900 text-white px-6 py-4 rounded-t-lg flex items-center justify-between shrink-0">
                    <div>
                        <h2 className="text-xl font-bold">Vista previa del correo</h2>
                        <p className="text-xs text-blue-100 mt-0.5">
                            {alumno.nombre}
                            {preview?.destinatario ? ` · ${preview.destinatario}` : ''}
                        </p>
                    </div>
                    <button
                        type="button"
                        onClick={onClose}
                        className="text-white hover:text-gray-200 text-sm font-medium"
                        aria-label="Cerrar"
                    >
                        Cerrar
                    </button>
                </div>

                <div className="p-6 space-y-4 overflow-y-auto">
                    {cargando ? (
                        <div className="p-8 flex items-center justify-center">
                            <div className="animate-spin rounded-full h-8 w-8 border-b-2 border-blue-500" />
                        </div>
                    ) : errorPreview ? (
                        <p className="text-sm text-red-400" role="alert" data-testid="error-invitacion-preview">
                            {errorPreview}
                        </p>
                    ) : preview ? (
                        <>
                            <div className="flex flex-wrap items-center justify-between gap-2">
                                <span
                                    className="inline-flex items-center rounded-full border border-blue-400/50 bg-blue-500/20 px-2.5 py-0.5 text-xs font-medium text-blue-300"
                                    data-testid="tipo-invitacion"
                                >
                                    {etiquetaInvitacionPrueba(preview.tipo)}
                                </span>
                                {estadoBoton.nota && (
                                    <span className="text-xs text-zinc-400" data-testid="nota-ultimo-envio">
                                        {estadoBoton.nota}
                                    </span>
                                )}
                            </div>
                            <div className="bg-zinc-800/50 rounded-lg px-4 py-3">
                                <p className="text-xs text-zinc-400">Asunto</p>
                                <p className="text-sm font-semibold text-zinc-100" data-testid="asunto-invitacion">
                                    {preview.asunto}
                                </p>
                            </div>
                            <iframe
                                className="w-full h-80 rounded border border-zinc-700 bg-white"
                                title="Vista previa del correo"
                                sandbox=""
                                srcDoc={preview.html || ''}
                                data-testid="preview-invitacion-iframe"
                            />
                        </>
                    ) : null}

                    {mensaje && (
                        <p
                            className="rounded-lg border border-emerald-500/40 bg-emerald-500/10 px-4 py-2 text-sm text-emerald-300"
                            role="status"
                            data-testid="mensaje-envio-invitacion"
                        >
                            {mensaje}
                        </p>
                    )}
                    {errorEnvio && (
                        <p
                            className="rounded-lg border border-red-500/40 bg-red-500/10 px-4 py-2 text-sm text-red-300"
                            role="alert"
                            data-testid="error-envio-invitacion"
                        >
                            {errorEnvio}
                        </p>
                    )}
                </div>

                <div className="px-6 py-4 border-t border-zinc-800 flex justify-end gap-3 shrink-0">
                    <button
                        type="button"
                        onClick={onClose}
                        className="px-4 py-2 rounded-lg border border-zinc-700 text-zinc-300 hover:bg-zinc-800 text-sm font-medium"
                    >
                        Cerrar
                    </button>
                    <button
                        type="button"
                        onClick={enviar}
                        disabled={deshabilitado}
                        data-testid="btn-enviar-invitacion"
                        className="px-4 py-2 rounded-lg bg-orange-500 hover:bg-orange-600 disabled:opacity-50 disabled:cursor-not-allowed text-white text-sm font-semibold"
                    >
                        {enviando ? 'Enviando...' : estadoBoton.texto}
                    </button>
                </div>
            </div>
        </div>
    );
};

export default ModalInvitacionPrueba;
