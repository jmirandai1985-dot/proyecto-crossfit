import React, { useCallback, useEffect, useState } from 'react';
import { ChevronRight } from 'lucide-react';
import api from '../../services/api';
import { DetalleModal } from './DetalleModal';
import { COLS_INGRESOS_MES } from './columnasDesglose';
import { agruparFilasPorDia, armarColumnasFila } from './filasDesglose';

/**
 * Modal de DESGLOSE de una tarjeta de plata (Fase 1 §11): la lista paginada de las
 * filas que componen la cifra + su TOTAL de cuadre. La suma de las filas del
 * backend ES el número de la tarjeta (misma consulta base, regla §11.4). Se monta
 * sobre `DetalleModal` (mismo marco que el resto de los detalles).
 *
 * MOBILE FIRST: en el celular (<768 px) cada fila es una fila EXPANDIBLE compacta
 * (cerrada: alumno, monto en CLP en negrita, plan/estado y hora; abierta: el resto
 * de las columnas en lista etiqueta/valor, una por línea). Varias filas pueden
 * quedar abiertas a la vez. En el desglose del MES (`COLS_INGRESOS_MES`) las filas
 * se agrupan por día con encabezado sticky ("Lun 28 dic · 2 pagos · $119.000"); el
 * resto de los desgloses (día, membresía, Bazar…) va sin encabezados por día.
 * Desde 768 px se mantiene la tabla con todas las columnas (y en el mes, con la
 * misma agrupación por día). Sirve a TODOS los desgloses: los que no traen
 * `principal` usan el alumno o la primera columna como título.
 *
 * Props: titulo, subtitulo, nota, endpoint (GET), params (query fijos),
 * columnas [{ key, label, tipo: 'texto'|'clp'|'fecha'|'hora', principal?, testid? }],
 * totalEtiqueta, onCerrar. La paginación la maneja el componente.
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

/**
 * Una fila EXPANDIBLE (celular, <768 px). Cerrada: UNA línea compacta con el
 * campo principal (alumno), el monto en CLP en negrita, plan/estado y la hora.
 * Toda la fila es un botón (`aria-expanded`) con una flecha chica que gira al
 * abrir. Abierta: el resto de las columnas en lista etiqueta/valor, una por
 * línea (sin grilla de 2 columnas en celular).
 */
const FilaDesglose = ({ fila, layout, abierta, onToggle }) => {
    const { detalle, principal, monto, contexto, hora } = layout;
    return (
        <div className="rounded-lg border border-zinc-700 bg-zinc-800/40"
            data-testid="desglose-tarjeta">
            <button
                type="button"
                onClick={onToggle}
                aria-expanded={abierta}
                data-testid="desglose-fila-toggle"
                className="flex w-full items-center gap-2 px-3 py-2 text-left"
            >
                <ChevronRight
                    aria-hidden="true"
                    className={`h-4 w-4 shrink-0 text-zinc-400 transition-transform ${abierta ? 'rotate-90' : ''}`}
                />
                <span className="flex min-w-0 flex-1 flex-wrap items-baseline gap-x-2 gap-y-0.5">
                    <span className="min-w-0 break-words text-sm font-semibold text-zinc-100">
                        {principal ? celda(fila[principal.key], principal.tipo) : '—'}
                    </span>
                    {monto && (
                        <span
                            className="shrink-0 text-sm font-bold text-zinc-100"
                            {...(monto.testid ? { 'data-testid': monto.testid } : {})}
                        >
                            {celda(fila[monto.key], monto.tipo)}
                        </span>
                    )}
                    {contexto && (
                        <span className="min-w-0 break-words text-xs text-zinc-400">
                            {celda(fila[contexto.key], contexto.tipo)}
                        </span>
                    )}
                    {hora && (
                        <span className="shrink-0 text-xs text-zinc-400">
                            {celda(fila[hora.key], hora.tipo)}
                        </span>
                    )}
                </span>
            </button>
            {abierta && (
                <dl className="space-y-1.5 border-t border-zinc-700/70 px-3 py-2"
                    data-testid="desglose-fila-abierta">
                    {detalle.map((c) => (
                        <div key={c.key} className="min-w-0">
                            <dt className="text-xs font-semibold text-zinc-400">{c.label}</dt>
                            <dd className={c.tipo === 'clp'
                                ? 'text-base font-bold text-zinc-100 break-words'
                                : 'text-sm text-zinc-200 break-words'}
                                {...(c.testid ? { 'data-testid': c.testid } : {})}>
                                {celda(fila[c.key], c.tipo)}
                            </dd>
                        </div>
                    ))}
                </dl>
            )}
        </div>
    );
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
    // Filas abiertas (acordeón libre: varias pueden quedar abiertas a la vez).
    const [abiertas, setAbiertas] = useState(() => new Set());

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

    // Columnas de la línea cerrada y del detalle abierto (desde `columnasDesglose`).
    const layout = armarColumnasFila(columnas);
    // Sólo el desglose del MES agrupa por día; día, membresía y Bazar van planos.
    const agruparPorDia = columnas === COLS_INGRESOS_MES
        || (Array.isArray(columnas) && Array.isArray(COLS_INGRESOS_MES)
            && columnas.length === COLS_INGRESOS_MES.length
            && columnas.every((c, i) => c?.key === COLS_INGRESOS_MES[i].key));
    // Total del día calculado en el frontend con las filas de la PÁGINA cargada.
    const gruposDia = agruparPorDia ? agruparFilasPorDia(filas, columnas, fmtCLP) : [];
    const claveFila = (fila, indice) => String(
        fila?.pedido_id ?? fila?.id ?? `${fila?.fecha || ''}|${fila?.hora || ''}|${indice}`);
    const alternarFila = (clave) => setAbiertas((prev) => {
        const siguiente = new Set(prev);
        if (siguiente.has(clave)) siguiente.delete(clave);
        else siguiente.add(clave);
        return siguiente;
    });
    const cambiarPagina = (nueva) => {
        setAbiertas(new Set());
        setPagina(nueva);
    };
    const filaTabla = (fila, clave) => (
        <tr key={clave}
            data-testid="desglose-fila"
            className="border-t border-zinc-800 text-zinc-300">
            {columnas.map((c) => (
                <td key={c.key} className="px-3 py-1.5 align-top text-sm"
                    {...(c.testid ? { 'data-testid': `${c.testid}-tabla` } : {})}>
                    {celda(fila[c.key], c.tipo)}
                </td>
            ))}
        </tr>
    );
    const contenido = (
        <div className="space-y-3">
            <div className="rounded-lg border border-zinc-700 bg-zinc-800/60 p-4">
                <p className="text-xs font-semibold uppercase tracking-wide text-zinc-400">
                    {totalEtiqueta}
                </p>
                <p className="mt-1 text-2xl font-bold text-zinc-100" data-testid="desglose-total">
                    {u.esDinero
                        ? fmtCLP(data?.total_cuadre)
                        : `${fmtNum(data?.total_cuadre)}${data?.total_cuadre == null ? '' : u.sufijo}`}
                </p>
                <p className="mt-1 text-sm text-zinc-400">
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
                    {/* CELULAR (<768 px): filas expandibles. En el desglose del MES se
                        agrupan por día con encabezado sticky (total de la página cargada);
                        día, membresía y Bazar van sin encabezados por día. */}
                    <div className="space-y-3 md:hidden" data-testid="desglose-tarjetas">
                        {filas.length === 0 ? (
                            <p className="rounded-lg border border-zinc-700 px-3 py-6 text-center text-sm text-zinc-500">
                                {textoVacio}
                            </p>
                        ) : agruparPorDia ? (
                            gruposDia.map((grupo) => (
                                <section key={grupo.dia} className="space-y-2"
                                    data-testid="desglose-grupo-dia">
                                    <h3
                                        className="sticky top-0 z-10 rounded-md bg-zinc-900/95 px-1 py-1.5 text-xs font-semibold text-zinc-300 backdrop-blur"
                                        data-testid="desglose-dia-header"
                                    >
                                        {grupo.encabezado}
                                    </h3>
                                    {grupo.filas.map((fila, i) => {
                                        const clave = `${grupo.dia}|${claveFila(fila, i)}`;
                                        return (
                                            <FilaDesglose key={clave} fila={fila} layout={layout}
                                                abierta={abiertas.has(clave)}
                                                onToggle={() => alternarFila(clave)} />
                                        );
                                    })}
                                </section>
                            ))
                        ) : (
                            filas.map((fila, i) => {
                                const clave = claveFila(fila, i);
                                return (
                                    <FilaDesglose key={clave} fila={fila} layout={layout}
                                        abierta={abiertas.has(clave)}
                                        onToggle={() => alternarFila(clave)} />
                                );
                            })
                        )}
                    </div>
                    {/* ESCRITORIO (>=768 px): la tabla con TODAS las columnas. Las celdas
                        pueden quebrar línea (sin `whitespace-nowrap`), así las 9 columnas de
                        "Ingresos" entran sin scroll lateral. */}
                    <div className="hidden overflow-x-auto rounded-lg border border-zinc-700 md:block">
                        <table className="w-full text-sm">
                            <thead className="bg-zinc-800">
                                <tr className="text-left text-sm font-semibold text-zinc-200">
                                    {columnas.map((c) => (
                                        <th key={c.key} scope="col" className="px-3 py-2 align-bottom">
                                            {c.label}
                                        </th>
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
                                ) : agruparPorDia ? (
                                    gruposDia.map((grupo) => (
                                        <React.Fragment key={grupo.dia}>
                                            <tr data-testid="desglose-dia-fila"
                                                className="border-t border-zinc-700 bg-zinc-800/80">
                                                <th scope="colgroup" colSpan={columnas.length}
                                                    className="sticky top-0 z-10 bg-zinc-800 px-3 py-1.5 text-left text-xs font-semibold text-zinc-300">
                                                    {grupo.encabezado}
                                                </th>
                                            </tr>
                                            {grupo.filas.map((fila, i) => filaTabla(fila, `${grupo.dia}-${i}`))}
                                        </React.Fragment>
                                    ))
                                ) : filas.map((fila, i) => filaTabla(fila, claveFila(fila, i)))}
                            </tbody>
                        </table>
                    </div>

                    <div className="flex items-center justify-between text-xs text-zinc-400">
                        <span>Página {pagina} de {totalPaginas}</span>
                        <div className="flex gap-2">
                            <button type="button" disabled={pagina <= 1}
                                onClick={() => cambiarPagina(Math.max(1, pagina - 1))}
                                className="rounded border border-zinc-700 px-3 py-1 disabled:opacity-40 hover:bg-zinc-800">
                                Anterior
                            </button>
                            <button type="button" disabled={pagina >= totalPaginas}
                                onClick={() => cambiarPagina(Math.min(totalPaginas, pagina + 1))}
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
