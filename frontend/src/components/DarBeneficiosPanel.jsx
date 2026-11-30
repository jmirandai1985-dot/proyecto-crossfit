/**
 * Pestaña "Dar beneficios" de Fidelización: buscar al alumno y abrir el modal.
 *
 * Qué hace
 * --------
 * Lista alumnos REALES (rol alumno, activos, sin cuentas de prueba) con el endpoint paginado
 * `GET /api/v1/usuarios/` y ofrece dos accesos rápidos por fila: descuento o clases gratis.
 *
 * Qué NO hace (a propósito)
 * -------------------------
 * No calcula el tope del box ni los tipos de beneficio: eso lo trae el modal desde el backend
 * (`GET /beneficios/alumno/{id}`). Acá sólo se elige a QUIÉN y se abre el modal con el tipo
 * preseleccionado.
 *
 * Props:
 *   - onDar(fila, tipoId): abre el modal. `fila` = { usuario_id, alumno_nombre } y `tipoId`
 *     es 'descuento' | 'clases_gratis'.
 */
import React, { useCallback, useEffect, useState } from 'react';
import api from '../services/api';

const POR_PAGINA = 20;

const DarBeneficiosPanel = ({ onDar }) => {
    const [busqueda, setBusqueda] = useState('');
    const [buscar, setBuscar] = useState('');
    const [pagina, setPagina] = useState(1);
    const [filas, setFilas] = useState([]);
    const [total, setTotal] = useState(0);
    const [cargando, setCargando] = useState(true);
    const [error, setError] = useState('');

    const cargar = useCallback(async () => {
        setCargando(true);
        setError('');
        try {
            const { data, headers } = await api.get('/api/v1/usuarios/', {
                params: {
                    rol: 'alumno',
                    activo: true,
                    excluir_prueba: true,
                    buscar: buscar || undefined,
                    skip: (pagina - 1) * POR_PAGINA,
                    limit: POR_PAGINA,
                },
            });
            setFilas(Array.isArray(data) ? data : []);
            // El total del padrón (sin paginar) viaja en el header del endpoint.
            const delHeader = Number(headers?.['x-total-count']);
            setTotal(Number.isFinite(delHeader) ? delHeader : 0);
        } catch (e) {
            setFilas([]);
            setTotal(0);
            setError(e.response?.data?.detail || 'No se pudo cargar la lista de alumnos.');
        } finally {
            setCargando(false);
        }
    }, [buscar, pagina]);

    useEffect(() => { cargar(); }, [cargar]);

    const totalPaginas = Math.max(1, Math.ceil(total / POR_PAGINA));

    const enviarBusqueda = (e) => {
        e.preventDefault();
        setPagina(1);          // una búsqueda nueva siempre arranca en la página 1
        setBuscar(busqueda.trim());
    };

    return (
        <div className="space-y-4" data-testid="dar-beneficios">
            <div className="bg-zinc-900 border border-zinc-800 rounded-lg p-4">
                <h2 className="font-semibold text-white">🎁 Dar un beneficio</h2>
                <p className="text-xs text-zinc-500 mt-1">
                    Elegí al alumno y después el regalo en el modal (el tope y los tipos los trae el backend).
                </p>
                <form onSubmit={enviarBusqueda} className="mt-3 flex flex-wrap items-end gap-2">
                    <label htmlFor="dar-beneficios-buscar" className="flex flex-col gap-1 text-xs text-zinc-400">
                        Buscar alumno
                        <input
                            id="dar-beneficios-buscar"
                            data-testid="dar-beneficios-buscar"
                            value={busqueda}
                            onChange={(e) => setBusqueda(e.target.value)}
                            placeholder="Nombre o correo"
                            className="w-64 bg-zinc-800 border border-zinc-600 rounded px-3 py-2 text-sm text-white focus:outline-none focus:border-orange-500"
                        />
                    </label>
                    <button type="submit" data-testid="dar-beneficios-buscar-boton"
                        className="px-4 py-2 bg-zinc-800 text-zinc-200 rounded-lg text-sm font-medium hover:bg-zinc-700">
                        Buscar
                    </button>
                    <span className="text-xs text-zinc-500">
                        {total > 0 ? `${total} alumno${total === 1 ? '' : 's'}` : ''}
                    </span>
                </form>
            </div>

            {error && (
                <div className="bg-red-500/10 border-l-4 border-red-500 rounded p-3 text-sm text-red-300"
                    data-testid="dar-beneficios-error">
                    {error}
                </div>
            )}

            <div className="space-y-2" data-testid="dar-beneficios-lista">
                {cargando && (
                    <div className="bg-zinc-900 rounded-lg shadow px-4 py-8 flex justify-center">
                        <div className="animate-spin rounded-full h-8 w-8 border-b-2 border-orange-500" />
                    </div>
                )}
                {!cargando && filas.length === 0 && !error && (
                    <div className="bg-zinc-900 rounded-lg shadow px-4 py-8 text-center text-sm text-zinc-500">
                        No hay alumnos que coincidan con la búsqueda.
                    </div>
                )}
                {!cargando && filas.map((a) => {
                    const fila = { usuario_id: a.id, alumno_nombre: a.nombre };
                    return (
                        <div key={a.id} data-testid={`dar-beneficios-alumno-${a.id}`}
                            className="flex flex-wrap items-center justify-between gap-3 bg-zinc-900 border border-zinc-800 rounded-lg px-4 py-3">
                            <div className="min-w-0">
                                <p className="truncate font-medium text-zinc-100">
                                    {a.nombre || `Alumno #${a.id}`}
                                </p>
                                <p className="truncate text-xs text-zinc-500">{a.correo || 'sin correo'}</p>
                            </div>
                            <div className="flex shrink-0 gap-2">
                                <button type="button"
                                    data-testid={`dar-beneficios-descuento-${a.id}`}
                                    onClick={() => onDar?.(fila, 'descuento')}
                                    className="px-3 py-1.5 bg-orange-600 text-white rounded-lg text-xs font-bold hover:bg-orange-700">
                                    Descuento
                                </button>
                                <button type="button"
                                    data-testid={`dar-beneficios-clases-${a.id}`}
                                    onClick={() => onDar?.(fila, 'clases_gratis')}
                                    className="px-3 py-1.5 bg-sky-600 text-white rounded-lg text-xs font-bold hover:bg-sky-700">
                                    Clases gratis
                                </button>
                            </div>
                        </div>
                    );
                })}
            </div>

            <div className="flex items-center justify-end gap-3 text-sm">
                <button type="button" disabled={pagina <= 1 || cargando}
                    onClick={() => setPagina(pagina - 1)}
                    data-testid="dar-beneficios-anterior"
                    className="px-3 py-1.5 bg-zinc-800 text-zinc-200 rounded-lg text-xs font-medium hover:bg-zinc-700 disabled:opacity-40">
                    ← Anterior
                </button>
                <span className="text-xs text-zinc-500" data-testid="dar-beneficios-pagina">
                    Página {Math.min(pagina, totalPaginas)} de {totalPaginas}
                </span>
                <button type="button" disabled={pagina >= totalPaginas || cargando}
                    onClick={() => setPagina(pagina + 1)}
                    data-testid="dar-beneficios-siguiente"
                    className="px-3 py-1.5 bg-zinc-800 text-zinc-200 rounded-lg text-xs font-medium hover:bg-zinc-700 disabled:opacity-40">
                    Siguiente →
                </button>
            </div>
        </div>
    );
};

export default DarBeneficiosPanel;