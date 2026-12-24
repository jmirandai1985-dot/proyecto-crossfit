/**
 * Modal "Enviar correo" de Fidelización (F1): elegir plantilla → VER el correo exacto → enviar.
 *
 * Antes la Acción Rápida mandaba el correo a ciegas. Acá el mensaje lo renderiza el BACKEND
 * (`POST /fidelizacion/preview`, el mismo render que usa el envío), así que lo que el admin
 * aprueba es literalmente lo que recibe el alumno.
 *
 * Al abrir se pide `POST /fidelizacion/aplicables`: el backend devuelve SÓLO las plantillas que
 * HOY se le pueden mandar a ese alumno (las demás se rechazarían) y la sugerida. El modal dibuja
 * esas como chips y nunca el catálogo completo. Si no hay ninguna aplicable, lo dice y deshabilita
 * el envío. El grupo `beneficios` (Fase 2) no viaja porque los grupos reservados no se anuncian.
 *
 * Props:
 *   - alumno:           fila del BI (usa `usuario_id`, `alumno_nombre` y `alumno_correo`).
 *   - sugerencia:       la sugerencia que YA trajo la tabla (opcional): si viene, se usa ESA
 *                       (columna "Recomendación" y esta propuesta son la MISMA regla).
 *   - onClose():        cerrar.
 *   - onEnviado(resultado): el correo SALIÓ de verdad (no en modo prueba) y quedó registrado.
 *
 * La sugerencia y la lista de aplicables las define el backend: la pantalla no tiene su propia
 * heurística. El modal muestra la regla y el motivo para que el admin sepa POR QUÉ se sugirió esa.
 */
import React, { useCallback, useEffect, useState } from 'react';
import api from '../services/api';

const ETIQUETA_ESTADO = {
    enviado: 'Correo enviado',
    simulado: 'Modo prueba: el correo NO se envió (quedó registrado como simulado)',
    fallido: 'No se pudo enviar el correo',
};

const ModalEnviarCorreo = ({ alumno, sugerencia: sugerenciaPrevia = null, onClose, onEnviado }) => {
    const [aplicables, setAplicables] = useState(null);
    const [modoEnvio, setModoEnvio] = useState(null);
    const [sugerencia, setSugerencia] = useState(null);
    const [plantilla, setPlantilla] = useState(null);
    const [preview, setPreview] = useState(null);
    const [cargando, setCargando] = useState(true);
    const [previewando, setPreviewando] = useState(false);
    const [enviando, setEnviando] = useState(false);
    const [error, setError] = useState('');
    const [resultado, setResultado] = useState(null);

    const alumnoId = alumno?.usuario_id;

    // ── Aplicables + sugerencia ──
    const cargarAplicables = useCallback(async () => {
        setCargando(true);
        setError('');
        try {
            const { data } = await api.post(
                '/api/v1/fidelizacion/aplicables', { alumno_id: alumnoId });
            const lista = data?.aplicables || [];
            setAplicables(lista);
            // La sugerencia la define el backend. Si la pantalla YA la trajo (columna
            // "Recomendación"), se usa ESA; si no, la `sugerida` de la respuesta.
            let propuesta = sugerenciaPrevia;
            if (!propuesta?.plantilla && data?.sugerida) {
                const encontrada = lista.find((p) => p.id === data.sugerida) || null;
                propuesta = {
                    plantilla: data.sugerida,
                    label: encontrada?.label || null,
                    motivo: '',
                };
            }
            setSugerencia(propuesta || null);
            // La sugerencia manda sólo si está entre las aplicables: si no, la primera aplicable.
            const ids = lista.map((p) => p.id);
            const inicial = propuesta?.plantilla;
            setPlantilla(inicial && ids.includes(inicial) ? inicial : (lista[0]?.id || null));
            // El aviso de modo prueba sale de `/plantillas` (sólo `modo_envio`; las opciones ya
            // no se dibujan). Si falla, el modal sigue sirviendo sin el aviso.
            try {
                const { data: catalogo } = await api.get('/api/v1/fidelizacion/plantillas');
                setModoEnvio(catalogo?.modo_envio || null);
            } catch {
                setModoEnvio(null);
            }
        } catch (e) {
            setAplicables(null);
            setError(e.response?.data?.detail || 'No se pudieron cargar las plantillas aplicables.');
        } finally {
            setCargando(false);
        }
    }, [alumnoId, sugerenciaPrevia]);

    useEffect(() => { cargarAplicables(); }, [cargarAplicables]);

    // ── Preview (se rehace al cambiar de plantilla: el texto usa datos reales) ──
    const verPreview = useCallback(async () => {
        if (!plantilla || !alumnoId) {
            setPreview(null);
            return;
        }
        setPreviewando(true);
        setError('');
        setResultado(null);
        try {
            const { data } = await api.post('/api/v1/fidelizacion/preview', {
                plantilla,
                alumno_id: alumnoId,
            });
            setPreview(data);
        } catch (e) {
            setPreview(null);
            setError(e.response?.data?.detail
                || 'No se pudo generar la vista previa de este correo.');
        } finally {
            setPreviewando(false);
        }
    }, [plantilla, alumnoId]);

    useEffect(() => { verPreview(); }, [verPreview]);

    // ── Envío ──
    const enviar = async () => {
        setEnviando(true);
        setError('');
        try {
            const { data } = await api.post('/api/v1/fidelizacion/enviar', {
                plantilla,
                alumno_id: alumnoId,
            });
            setResultado(data);
            // En modo prueba NO se avisa como enviado: la gestión no se marca.
            if (data?.ok && data?.estado === 'enviado') onEnviado?.(data);
        } catch (e) {
            setError(e.response?.data?.detail || 'No se pudo enviar el correo.');
        } finally {
            setEnviando(false);
        }
    };

    const listaAplicables = aplicables || [];
    const hayAplicables = listaAplicables.length > 0;
    const seleccionada = listaAplicables.find((p) => p.id === plantilla) || null;
    const motivoSinPlantilla = sugerencia && !sugerencia.plantilla ? sugerencia.motivo : '';
    const enModoPrueba = modoEnvio === 'noop';
    const yaEnviado = resultado?.ok === true;


    return (
        <div className="fixed inset-0 bg-black/60 flex items-center justify-center z-50 p-4"
            role="dialog" aria-modal="true" data-testid="modal-enviar-correo">
            <div className="bg-zinc-900 border border-zinc-800 rounded-xl shadow-xl w-full max-w-3xl max-h-[92vh] flex flex-col">
                <div className="flex items-start justify-between p-5 border-b border-zinc-800">
                    <div>
                        <h3 className="text-lg font-bold text-zinc-100">Enviar correo</h3>
                        <p className="text-sm text-zinc-400">
                            Para <span className="text-zinc-100 font-medium">
                                {alumno?.alumno_nombre || `alumno #${alumnoId}`}
                            </span>
                            {alumno?.alumno_correo && ` · ${alumno.alumno_correo}`}
                        </p>
                    </div>
                    <button onClick={onClose} aria-label="Cerrar"
                        data-testid="modal-correo-cerrar"
                        className="text-zinc-400 hover:text-zinc-100 text-xl leading-none">×</button>
                </div>

                <div className="p-5 space-y-4 overflow-y-auto">
                    {cargando && (
                        <div className="flex justify-center py-16">
                            <div className="animate-spin rounded-full h-10 w-10 border-b-2 border-orange-500" />
                        </div>
                    )}

                    {!cargando && error && (
                        <div className="bg-red-500/10 border-l-4 border-red-500 rounded p-3 text-sm text-red-300"
                            data-testid="modal-correo-error">
                            <p className="font-medium">{error}</p>
                            <button type="button"
                                onClick={() => (aplicables === null ? cargarAplicables() : verPreview())}
                                className="mt-2 px-3 py-1 bg-red-600 text-white rounded text-xs font-bold hover:bg-red-700">
                                Reintentar
                            </button>
                        </div>
                    )}

                    {!cargando && enModoPrueba && (
                        <p className="text-xs text-amber-300 bg-amber-500/10 border-l-4 border-amber-500 rounded p-3"
                            data-testid="modal-correo-modo-prueba">
                            Modo prueba (<code>EMAIL_MODO=noop</code>): el correo se registra pero NO sale.
                        </p>
                    )}

                    {!cargando && !error && (
                        <>
                            {!hayAplicables ? (
                                <p className="text-sm text-zinc-300"
                                    data-testid="modal-correo-sin-plantillas">
                                    Hoy no le corresponde ninguna plantilla
                                    {motivoSinPlantilla ? `: ${motivoSinPlantilla}` : '.'}
                                </p>
                            ) : (
                                <div>
                                    <p className="text-xs font-bold uppercase tracking-wide text-zinc-400 mb-2">
                                        Plantilla
                                    </p>
                                    <div className="flex flex-wrap gap-2" data-testid="modal-correo-plantillas">
                                        {listaAplicables.map((p) => (
                                            <button
                                                key={p.id}
                                                type="button"
                                                data-testid={`plantilla-${p.id}`}
                                                onClick={() => setPlantilla(p.id)}
                                                disabled={enviando}
                                                title={p.descripcion}
                                                className={`px-3 py-1.5 rounded-lg text-sm font-medium transition ${
                                                    plantilla === p.id
                                                        ? 'bg-orange-500/20 text-orange-300 ring-1 ring-orange-500/40'
                                                        : 'text-zinc-300 hover:bg-zinc-800'
                                                } disabled:opacity-50`}
                                            >
                                                {p.label}
                                            </button>
                                        ))}
                                    </div>
                                    {/* Por qué esta plantilla: la eligió el backend con los datos
                                        del alumno. */}
                                    {sugerencia?.plantilla && (
                                        <p className="text-xs mt-2" data-testid="modal-correo-sugerencia">
                                            <span className="text-zinc-500">Sugerida por el sistema:</span>{' '}
                                            <span className="text-orange-300 font-medium">
                                                {sugerencia.label}
                                            </span>
                                            {sugerencia.motivo && (
                                                <span className="text-zinc-500"> · {sugerencia.motivo}</span>
                                            )}
                                        </p>
                                    )}
                                    {seleccionada && (
                                        <p className="text-xs text-zinc-500 mt-2">
                                            {seleccionada.descripcion} <em>{seleccionada.requiere}</em>
                                        </p>
                                    )}
                                </div>
                            )}

                            {previewando && (
                                <div className="flex justify-center py-10">
                                    <div className="animate-spin rounded-full h-8 w-8 border-b-2 border-orange-500" />
                                </div>
                            )}

                            {!previewando && preview && (
                                <>
                                    <div className="bg-zinc-800/60 rounded-lg p-3 text-sm">
                                        <p className="text-zinc-400">
                                            <span className="text-zinc-500">Para:</span>{' '}
                                            <span className="text-zinc-100 font-medium"
                                                data-testid="preview-destinatario">
                                                {preview.destinatario}
                                            </span>
                                        </p>
                                        <p className="text-zinc-400 mt-1">
                                            <span className="text-zinc-500">Asunto:</span>{' '}
                                            <span className="text-zinc-100 font-medium"
                                                data-testid="preview-asunto">
                                                {preview.asunto}
                                            </span>
                                        </p>
                                    </div>
                                    <iframe
                                        title="Vista previa del correo"
                                        srcDoc={preview.html}
                                        sandbox=""
                                        data-testid="preview-html"
                                        className="w-full h-72 bg-white rounded-lg border border-zinc-700"
                                    />
                                </>
                            )}

                            {resultado && (
                                <p className={`text-sm rounded p-3 border-l-4 ${
                                    resultado.estado === 'fallido'
                                        ? 'bg-red-500/10 border-red-500 text-red-300'
                                        : 'bg-emerald-500/10 border-emerald-500 text-emerald-300'
                                }`}
                                    data-testid="modal-correo-resultado">
                                    {ETIQUETA_ESTADO[resultado.estado] || resultado.estado}
                                    {resultado.detalle_error && ` · ${resultado.detalle_error}`}
                                </p>
                            )}
                        </>
                    )}
                </div>

                <div className="p-5 border-t border-zinc-800 flex justify-end gap-2">
                    <button onClick={onClose} data-testid="modal-correo-cancelar"
                        className="px-4 py-2 bg-zinc-800 text-zinc-200 rounded-lg text-sm font-medium hover:bg-zinc-700">
                        {yaEnviado ? 'Cerrar' : 'Cancelar'}
                    </button>
                    <button
                        onClick={enviar}
                        disabled={cargando || enviando || yaEnviado || !plantilla || !preview}
                        data-testid="modal-correo-enviar"
                        className="px-4 py-2 bg-orange-600 text-white rounded-lg text-sm font-bold hover:bg-orange-700 disabled:opacity-50 disabled:cursor-not-allowed"
                    >
                        {enviando ? 'Enviando...' : (yaEnviado ? 'Enviado' : 'Enviar correo')}
                    </button>
                </div>
            </div>
        </div>
    );
};

export default ModalEnviarCorreo;
