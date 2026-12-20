import React, { useCallback, useEffect, useState } from 'react';
import api from '../../services/api';
import { DetalleModal } from './DetalleModal';

/**
 * Modal de DESGLOSE de una tarjeta de plata (Fase 1 §11): tabla paginada con las
 * filas que componen la cifra + su TOTAL de cuadre. La suma de las filas del
 * backend ES el número de la tarjeta (misma consulta base, regla §11.4). Se monta
 * sobre `DetalleModal` (mismo marco que el resto de los detalles).
 *
 * Props: titulo, subtitulo, nota, endpoint (GET), params (query fijos),
 * columnas [{ key, label, tipo: 'texto'|'clp'|'fecha'|'hora' }], totalEtiqueta,
 * onCerrar. La paginación la maneja el componente.
 */
const fmtCLP = (n) => (n === null || n === undefined || Number.isNaN(Number(n))
    ? '—' : `$${Number(n).toLocaleString('es-CL')}`);
const fmtFecha = (iso) => {
    if (!iso) return '—';
    const [y, m, d] = String(iso).slice(0, 10).split('-');
    return (y && m && d) ? `${d}/${m}/${y}` : String(iso).slice(0, 10);
};
const fmtHora = (iso) => {
    if (!iso) return '—';
    const fecha = new Date(iso);
    if (Number.isNaN(fecha.getTime())) return '—';
    return fecha.toLocaleTimeString('es-CL', { hour: '2-digit', minute: '2-digit' });
};
// Celdas de NÚMERO y PORCENTAJE para las columnas de conteo.
const fmtNum = (n) => (n === null || n === undefined || Number.isNaN(Number(n))
    ? '—' : Number(n).toLocaleString('es-CL'));
const celda = (valor, tipo) => {
    if (tipo === 'clp') return fmtCLP(valor);
    if (tipo === 'num') return fmtNum(valor);
    if (tipo === 'pct') {
        return (valor === null || valor === undefined) ? '—' : `${fmtNum(valor)}%`;
    }
    if (tipo === 'fecha') return fmtFecha(valor);
    if (tipo === 'hora') return fmtHora(valor);
    return (valor === null || valor === undefined || valor === '') ? '—' : String(valor);
};

// Estado vacío por tipo de desglose (texto exacto de §11). Las cuentas de prueba
// NO se cuentan en ningún desglose de movimiento.
const textoVacioPara = (endpoint) => {
    const ep = String(endpoint || '');
    if (ep.includes('/desglose/mrr')) return 'Sin suscripciones vigentes al cierre del mes.';
    if (ep.includes('/desglose/bazar')) {
        return 'Sin ventas del Bazar para este período. Las cuentas de prueba no se cuentan.';
    }
    if (ep.includes('/desglose/alumnos')) {
        return 'Sin alumnos nuevos para este período. Las cuentas de prueba no se cuentan.';
    }
    if (ep.includes('/desglose/ingresos')) {
        return 'Sin movimientos para este período. Las cuentas de prueba no se cuentan.';
    }
    return 'Sin movimientos para este período.';
};

// Unidad que declara el BACKEND en cada desglose (`unidad`). El modal NUNCA
// asume dinero por defecto: si no hay unidad conocida, muestra sólo el número.
const UNIDADES = {
    plata: { esDinero: true, singular: 'movimiento', plural: 'movimientos', sufijo: '' },
    alumnos: { esDinero: false, singular: 'alumno', plural: 'alumnos', sufijo: '' },
    clases: { esDinero: false, singular: 'clase', plural: 'clases', sufijo: '' },
    reservas: { esDinero: false, singular: 'reserva', plural: 'reservas', sufijo: '' },
    asistencias: { esDinero: false, singular: 'asistencia', plural: 'asistencias', sufijo: '' },
    cancelaciones: { esDinero: false, singular: 'cancelación', plural: 'cancelaciones', sufijo: '' },
    porcentaje: { esDinero: false, singular: 'clase', plural: 'clases', sufijo: '%' },
};
const UNIDAD_DESCONOCIDA = { esDinero: false, singular: 'registro', plural: 'registros', sufijo: '' };

const POR_PAGINA = 25;

export const KpiDesgloseModal = ({
    titulo, subtitulo, nota, endpoint, params = {}, columnas = [],
    totalEtiqueta = 'Total que cuadra',
    textoVacio: textoVacioOverride, onCerrar,
    // En el Dashboard móvil el contenido se monta dentro de una hoja inferior
    // (TarjetaMovilConPanel); ahí no se usa el overlay centrado de DetalleModal.
    enHojaInferior = false,
}) => {
    const [pagina, setPagina] = useState(1);
    const [cargando, setCargando] = useState(true);
    const [error, setError] = useState(null);
    const [data, setData] = useState(null);

    const paramsClave = JSON.stringify(params);
    const textoVacio = textoVacioOverride || textoVacioPara(endpoint);

    const cargar = useCallback(async () => {
        setCargando(true); setError(null);
        try {
            const r = await api.get(endpoint, {
                params: { ...params, pagina, por_pagina: POR_PAGINA },
            });
            setData(r.data);
        } catch (e) {
            setError(e?.response?.data?.detail || e.message || 'No se pudo cargar el desglose.');
            setData(null);
        } finally {
            setCargando(false);
        }
        // eslint-disable-next-line react-hooks/exhaustive-deps
    }, [endpoint, paramsClave, pagina]);

    useEffect(() => { cargar(); }, [cargar]);

    const filas = data?.filas || [];
    const totalFilas = data?.total_filas ?? 0;
    const totalPaginas = Math.max(1, Math.ceil(totalFilas / POR_PAGINA));
    const u = UNIDADES[data?.unidad] || UNIDAD_DESCONOCIDA;
    const contenido = (
        <div className="space-y-3">
            <div className="rounded-lg border border-zinc-700 bg-zinc-800/60 p-4">
                <p className="text-[10px] font-semibold uppercase tracking-wide text-zinc-400">
                    {totalEtiqueta}
                </p>
                <p className="mt-1 text-2xl font-bold text-zinc-100" data-testid="desglose-total">
                    {u.esDinero
                        ? fmtCLP(data?.total_cuadre)
                        : `${fmtNum(data?.total_cuadre)}${data?.total_cuadre == null ? '' : u.sufijo}`}
                </p>
                <p className="mt-1 text-[11px] text-zinc-500">
                    {totalFilas} {totalFilas === 1 ? u.singular : u.plural}
                    {data?.desde ? ` · ${fmtFecha(data.desde)} a ${fmtFecha(data.hasta)}` : ''}
                    {data?.modo ? ` · ${data.modo}` : ''}
                </p>
            </div>

            {cargando && <p className="text-sm text-zinc-400">Cargando el desglose…</p>}
            {error && (
                <div className="rounded-lg border border-red-500/40 bg-red-500/10 px-4 py-3 text-sm text-red-200">
                    {error}
                    <button type="button" onClick={cargar} className="ml-2 font-semibold underline">
                        Reintentar
                    </button>
                </div>
            )}

            {!cargando && !error && (
                <>
                    <div className="overflow-x-auto rounded-lg border border-zinc-700">
                        <table className="min-w-full text-sm">
                            <thead className="bg-zinc-800">
                                <tr className="text-left text-[11px] uppercase tracking-wide text-zinc-400">
                                    {columnas.map((c) => (
                                        <th key={c.key} className="whitespace-nowrap px-3 py-2">{c.label}</th>
                                    ))}
                                </tr>
                            </thead>
                            <tbody>
                                {filas.length === 0 ? (
                                    <tr>
                                        <td colSpan={columnas.length} className="px-3 py-6 text-center text-zinc-500">
                                            {textoVacio}
                                        </td>
                                    </tr>
                                ) : filas.map((f, i) => (
                                    <tr key={f.pedido_id || `${f.fecha}-${i}`}
                                        className="border-t border-zinc-800 text-zinc-300">
                                        {columnas.map((c) => (
                                            <td key={c.key} className="whitespace-nowrap px-3 py-1.5">
                                                {celda(f[c.key], c.tipo)}
                                            </td>
                                        ))}
                                    </tr>
                                ))}
                            </tbody>
                        </table>
                    </div>

                    <div className="flex items-center justify-between text-xs text-zinc-400">
                        <span>Página {pagina} de {totalPaginas}</span>
                        <div className="flex gap-2">
                            <button type="button" disabled={pagina <= 1}
                                onClick={() => setPagina((p) => Math.max(1, p - 1))}
                                className="rounded border border-zinc-700 px-3 py-1 disabled:opacity-40 hover:bg-zinc-800">
                                Anterior
                            </button>
                            <button type="button" disabled={pagina >= totalPaginas}
                                onClick={() => setPagina((p) => Math.min(totalPaginas, p + 1))}
                                className="rounded border border-zinc-700 px-3 py-1 disabled:opacity-40 hover:bg-zinc-800">
                                Siguiente
                            </button>
                        </div>
                    </div>
                </>
            )}
        </div>
    );

    if (enHojaInferior) {
        return (
            <div className="space-y-3" data-testid="desglose-hoja-inferior">
                {contenido}
                {nota && (
                    <p className="rounded-lg border-l-4 border-sky-500 bg-zinc-800/40 p-3 text-xs leading-relaxed text-zinc-300">
                        {nota}
                    </p>
                )}
            </div>
        );
    }

    return (
        <DetalleModal titulo={titulo} subtitulo={subtitulo} explicacion={nota} onCerrar={onCerrar}>
            {contenido}
        </DetalleModal>
    );
};

export default KpiDesgloseModal;
