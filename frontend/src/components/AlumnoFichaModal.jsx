import React, { useState, useEffect } from 'react';
import api from '../services/api';
import { formatearRut } from '../utils/rut';

/**
 * Modal de ficha completa de un alumno (reutilizable).
 * Carga el detalle real del usuario + suscripción activa + plan.
 *
 * Props:
 *   - alumnoId: ID del alumno a mostrar
 *   - tenantId: ID del tenant (box)
 *   - onClose: callback al cerrar el modal
 *   - onVerHistorial: (opcional) abre la FICHA del alumno en el padrón de Alumnos
 *     (`/admin/alumnos?alumno_id=<id>`), que ya incluye todas las pestañas del
 *     historial (`FichaAlumnoTabs`). Se ofrece desde Fidelización para que el
 *     admin no tenga que salir del flujo en el que está. Sin esta prop no se
 *     dibuja el botón (el modal sigue sirviendo donde no haya ficha).
 */
const AlumnoFichaModal = ({ alumnoId, tenantId, onClose, onVerHistorial }) => {
    const [data, setData] = useState(null);
    const [suscripcion, setSuscripcion] = useState(null);
    const [planes, setPlanes] = useState([]);
    // Código de referido del alumno (ficha admin): se carga junto al resto de la
    // ficha; `null` = sin código asignado o el dato no se pudo traer.
    const [codigoReferido, setCodigoReferido] = useState(null);
    const [loading, setLoading] = useState(true);
    // Error POR BLOQUE: antes un Promise.all hacia que el fallo de UN fetch (p. ej.
    // /planes) dejara la ficha entera en blanco con un unico mensaje. Ahora cada
    // bloque se resuelve por separado (Promise.allSettled) y muestra su propio error.
    const [errores, setErrores] = useState({ usuario: '', suscripcion: '', planes: '' });

    useEffect(() => {
        if (!alumnoId) return;
        setLoading(true);
        setErrores({ usuario: '', suscripcion: '', planes: '' });
        const carga = async () => {
            const [usrRes, susRes, planesRes, codigoRes] = await Promise.allSettled([
                api.get(`/api/v1/usuarios/${alumnoId}`),
                api.get('/api/v1/suscripciones', {
                    params: { usuario_id: alumnoId, estado: 'activo' }
                }),
                // Catálogo COMPLETO de planes (incluye inactivos): el nombre de la
                // suscripción debe resolverse aunque el plan esté desactivado.
                api.get('/api/v1/planes'),
                api.get(`/api/v1/admin/alumnos/${alumnoId}/codigo-referido`)
            ]);
            const detalle = (r) => r.reason?.response?.data?.detail
                || r.reason?.message || 'No se pudo cargar';

            if (usrRes.status === 'fulfilled') {
                setData(usrRes.value.data || {});
            } else {
                console.error('Ficha alumno: fallo /usuarios', usrRes.reason);
                setData(null);
                setErrores(prev => ({ ...prev, usuario: detalle(usrRes) }));
            }
            if (susRes.status === 'fulfilled') {
                setSuscripcion((susRes.value.data || [])[0] || null);
            } else {
                console.error('Ficha alumno: fallo /suscripciones', susRes.reason);
                setSuscripcion(null);
                setErrores(prev => ({ ...prev, suscripcion: detalle(susRes) }));
            }
            if (planesRes.status === 'fulfilled') {
                setPlanes(Array.isArray(planesRes.value.data) ? planesRes.value.data : []);
            } else {
                console.error('Ficha alumno: fallo /planes', planesRes.reason);
                setPlanes([]);
                setErrores(prev => ({ ...prev, planes: detalle(planesRes) }));
            }
            if (codigoRes.status === 'fulfilled') {
                setCodigoReferido(codigoRes.value.data || null);
            } else {
                console.error('Ficha alumno: fallo /codigo-referido', codigoRes.reason);
                setCodigoReferido(null);
            }
            setLoading(false);
        };
        void carga();  // fire-and-forget: usa Promise.allSettled y pinta el error de cada bloque
    }, [alumnoId, tenantId]);

    if (!alumnoId) return null;

    const fmtFecha = (valor) => {
        if (!valor) return '—';
        const d = new Date(valor);
        if (isNaN(d.getTime())) return valor;
        return d.toLocaleDateString('es-CL');
    };

    // Estado del registro: la fuente de verdad es usuarios.estado
    // ('pendiente_activacion' | 'activo' | 'rechazado'); `activo` es el flag
    // heredado. Si se contradicen se muestra el conflicto, no un badge verde.
    const etiquetaEstado = (d) => {
        const est = String(d.estado || '').toLowerCase();
        if (est === 'pendiente_activacion') {
            return { texto: 'Pendiente de activación', clase: 'bg-amber-100 text-amber-800' };
        }
        if (est === 'rechazado') {
            return { texto: 'Rechazado', clase: 'bg-red-100 text-red-800' };
        }
        if (est === 'activo' && !d.activo) {
            return { texto: 'Inactivo (estado: activo)', clase: 'bg-red-100 text-red-800' };
        }
        if (est === 'activo' || d.activo) {
            return { texto: 'Activo', clase: 'bg-green-100 text-green-800' };
        }
        return { texto: 'Inactivo', clase: 'bg-red-100 text-red-800' };
    };

    const planActivo = planes.find(p => p.id === suscripcion?.plan_id);
    const estadoBadge = data ? etiquetaEstado(data) : null;

    return (
        <div className="fixed inset-0 bg-black/60 flex items-center justify-center z-50 p-4"
            onClick={onClose}>
            <div className="bg-zinc-900 rounded-xl max-w-lg w-full max-h-[90vh] overflow-auto shadow-2xl border border-zinc-700"
                onClick={e => e.stopPropagation()}>
                {/* Header */}
                <div className="p-4 border-b border-zinc-700 flex justify-between items-center">
                    <h3 className="font-bold text-zinc-100">👤 Ficha del Alumno</h3>
                    <button onClick={onClose}
                        className="text-zinc-400 hover:text-zinc-200 text-xl font-bold">✕</button>
                </div>

                <div className="p-5 space-y-5">
                    {loading ? (
                        <div className="flex justify-center py-10">
                            <div className="animate-spin rounded-full h-8 w-8 border-b-2 border-orange-500" />
                        </div>
                    ) : errores.usuario && !data ? (
                        <div className="py-6 text-center space-y-2">
                            <p className="text-red-400 text-sm">⚠️ {errores.usuario}</p>
                            {/* Los otros dos bloques se resolvieron por separado: si
                                alguno también falló, se dice acá en vez de esconderlo. */}
                            {errores.suscripcion && (
                                <p className="text-red-400 text-xs">⚠️ Membresía: {errores.suscripcion}</p>
                            )}
                            {errores.planes && (
                                <p className="text-red-400 text-xs">⚠️ Catálogo de planes: {errores.planes}</p>
                            )}
                        </div>
                    ) : data ? (
                        <>
                            {/* Nombre + estado */}
                            <div className="flex items-center justify-between">
                                <div>
                                    <p className="text-xl font-bold text-zinc-100">{data.nombre || '—'}</p>
                                    <p className="text-sm text-zinc-400">{data.correo || '—'}</p>
                                </div>
                                <span className={`px-3 py-1 rounded-full text-xs font-bold ${estadoBadge?.clase}`}>
                                    {estadoBadge?.texto}
                                </span>
                            </div>

                            {/* Datos personales */}
                            <div className="bg-zinc-800/50 rounded-lg p-4 space-y-2">
                                <p className="text-xs font-bold text-zinc-400 uppercase tracking-wide">Datos personales</p>
                                <div className="grid grid-cols-2 gap-3 text-sm">
                                    <div>
                                        <p className="text-xs text-zinc-500">RUT</p>
                                        <p className="text-zinc-200">{formatearRut(data.rut)}</p>
                                    </div>
                                    <div>
                                        <p className="text-xs text-zinc-500">Teléfono</p>
                                        <p className="text-zinc-200">{data.telefono || '—'}</p>
                                    </div>
                                    <div>
                                        <p className="text-xs text-zinc-500">Fecha de nacimiento</p>
                                        <p className="text-zinc-200">{data.fecha_nacimiento ? fmtFecha(data.fecha_nacimiento) : '—'}</p>
                                    </div>
                                    <div>
                                        <p className="text-xs text-zinc-500">Género</p>
                                        <p className="text-zinc-200">{data.genero || '—'}</p>
                                    </div>
                                    <div>
                                        <p className="text-xs text-zinc-500">Peso</p>
                                        <p className="text-zinc-200">{data.peso_kg ? `${data.peso_kg} kg` : '—'}</p>
                                    </div>
                                    <div>
                                        <p className="text-xs text-zinc-500">Estatura</p>
                                        <p className="text-zinc-200">{data.estatura_cm ? `${data.estatura_cm} cm` : '—'}</p>
                                    </div>
                                    <div>
                                        <p className="text-xs text-zinc-500">Fecha de registro</p>
                                        <p className="text-zinc-200">{data.created_at ? fmtFecha(data.created_at) : '—'}</p>
                                    </div>
                                    <div>
                                        <p className="text-xs text-zinc-500">Rol</p>
                                        <p className="text-zinc-200 capitalize">{data.rol || '—'}</p>
                                    </div>
                                    <div className="col-span-2">
                                        <p className="text-xs text-zinc-500">Código de referido</p>
                                        <p className="text-zinc-200">{codigoReferido?.codigo || 'Sin código asignado'}</p>
                                    </div>
                                </div>
                            </div>

                            {/* Membresía activa */}
                            <div className="bg-zinc-800/50 rounded-lg p-4 space-y-2">
                                <p className="text-xs font-bold text-zinc-400 uppercase tracking-wide">Membresía activa</p>
                                {errores.suscripcion ? (
                                    <p className="text-sm text-red-400">⚠️ {errores.suscripcion}</p>
                                ) : !suscripcion ? (
                                    <p className="text-sm text-zinc-500">Sin plan activo</p>
                                ) : (
                                    <div className="grid grid-cols-2 gap-3 text-sm">
                                        <div>
                                            <p className="text-xs text-zinc-500">Plan</p>
                                            <p className="text-zinc-200 font-medium">{planActivo ? planActivo.nombre : `Plan ID ${suscripcion.plan_id}`}</p>
                                        </div>
                                        <div>
                                            <p className="text-xs text-zinc-500">Créditos disponibles</p>
                                            <p className="text-zinc-200 font-medium">
                                                {suscripcion.creditos_disponibles === null || suscripcion.creditos_disponibles === undefined
                                                    ? <span className="text-orange-500">∞</span>
                                                    : suscripcion.creditos_disponibles}
                                            </p>
                                        </div>
                                        <div>
                                            <p className="text-xs text-zinc-500">Vence el</p>
                                            <p className="text-zinc-200">{suscripcion.fecha_expiracion ? fmtFecha(suscripcion.fecha_expiracion) : '—'}</p>
                                        </div>
                                        <div>
                                            <p className="text-xs text-zinc-500">Estado</p>
                                            <p className="text-zinc-200 capitalize">{suscripcion.estado || '—'}</p>
                                        </div>
                                    </div>
                                )}
                                {/* El nombre del plan sale del catálogo (`/planes`): si
                                    esa request falló, el bloque lo DICE en vez de mostrar
                                    el "Plan ID 7" como si fuera lo normal. */}
                                {errores.planes && (
                                    <p className="text-[11px] text-red-400">
                                        ⚠️ No se pudo cargar el catálogo de planes ({errores.planes}):
                                        el plan se muestra por su ID.
                                    </p>
                                )}
                            </div>
                        </>
                    ) : (
                        <p className="text-center text-zinc-500 py-6 text-sm">Alumno no encontrado</p>
                    )}
                </div>

                {/* Footer. "Ver historial" sólo aparece si el contenedor lo habilita
                    (Fidelización): abre la ficha del alumno en el padrón de Alumnos,
                    que ya trae todas las pestañas del historial. */}
                <div className="p-4 border-t border-zinc-700 flex justify-between gap-2">
                    {onVerHistorial ? (
                        <button onClick={onVerHistorial} data-testid="ficha-ver-historial"
                            className="px-4 py-2 bg-orange-500 text-white rounded-lg hover:bg-orange-600 text-sm font-bold">
                            📜 Ver historial
                        </button>
                    ) : (
                        <span />
                    )}
                    <button onClick={onClose}
                        className="px-4 py-2 bg-zinc-700 text-zinc-300 rounded-lg hover:bg-zinc-600 text-sm font-bold">
                        Cerrar
                    </button>
                </div>
            </div>
        </div>
    );
};

export default AlumnoFichaModal;

