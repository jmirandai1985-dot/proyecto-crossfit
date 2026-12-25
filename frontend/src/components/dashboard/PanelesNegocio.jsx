/**
 * Paneles de las tarjetas de NEGOCIO del Dashboard admin.
 *
 * Cada tarjeta abre su panel DEBAJO de la fila de KPIs (no navega a Reportes ni
 * a otra pantalla). Los datos llegan ya calculados por el backend:
 *
 *  - Membresías mes   → `GET /admin/membresias-mes` (membresías vendidas del mes
 *                       + `cargas_sin_cobro` como línea aparte).
 *  - Ocupación        → `GET /admin/ocupacion-mes` (una fila por clase, misma
 *                       fórmula que la tarjeta: asistencias reales / cupo).
 *
 * Estilo: el mismo `section` con borde y "Cerrar" que los paneles de "Clases de
 * hoy" y "Pagos del día" del Dashboard. Los componentes son de presentación:
 * no piden datos ni deciden reglas de negocio.
 */
import React, { useState } from 'react';
import { useOcupacionMes } from '../../hooks/queries';
import { mensajeError } from '../../services/queryClient';
import { fmtFechaCortaChile } from '../../utils/fecha';
import { formatPorcentaje, textoOcupacion } from '../../utils/formato';

/** "$40.000" (o "—" si no hay número: nunca "$NaN"). */
export const clp = (valor) => {
    const n = Number(valor);
    if (!Number.isFinite(n)) return '—';
    return `$${n.toLocaleString('es-CL')}`;
};

/** Envoltorio común: título, subtítulo y botón Cerrar (mismo look del panel). */
export function PanelDetalle({ id, titulo, subtitulo, onCerrar, children }) {
    return (
        <section aria-labelledby={id}
            className="space-y-3 rounded-lg border border-zinc-800 bg-zinc-900 p-4">
            <div className="flex items-start justify-between gap-3">
                <div>
                    <h2 id={id} className="text-lg font-bold text-zinc-100">{titulo}</h2>
                    <p className="text-xs text-zinc-500">{subtitulo}</p>
                </div>
                <button type="button" onClick={onCerrar}
                    className="shrink-0 px-3 py-1.5 rounded-lg bg-zinc-800 hover:bg-zinc-700 text-zinc-300 text-xs font-semibold transition-colors"
                    aria-label={`Cerrar ${titulo}`}>
                    Cerrar
                </button>
            </div>
            {children}
        </section>
    );
}

const EstadoCarga = ({ cargando, error, children }) => {
    if (cargando) return <p className="text-sm text-zinc-500">Cargando…</p>;
    if (error) {
        return (
            <p className="text-sm font-semibold text-amber-400" role="alert" title={error}>
                ⚠️ No se pudo cargar: {error}
            </p>
        );
    }
    return children;
};

const KpiResumen = ({ label, valor, detalle }) => (
    <div className="rounded-lg border border-zinc-800 bg-zinc-950/40 px-3 py-2">
        <p className="text-[10px] uppercase tracking-wide text-zinc-500">{label}</p>
        <p className="text-lg font-bold text-zinc-100">{valor}</p>
        {detalle && <p className="text-[11px] text-zinc-500">{detalle}</p>}
    </div>
);

/** Enlace secundario "Ver todo" del pie de un panel (mantiene la pantalla completa). */
const VerTodo = ({ onClick, texto = 'Ver todo' }) => (
    <button type="button" onClick={onClick}
        className="w-full rounded-lg border border-zinc-700 bg-zinc-800/60 px-3 py-2 text-xs font-semibold text-zinc-200 hover:bg-zinc-700 transition-colors">
        {texto} →
    </button>
);

// ── Membresías del mes (ranking de membresías vendidas) ─────────────────────
export function PanelMembresiasMes({ ranking, cargando, error, onCerrar }) {
    const planes = Array.isArray(ranking?.planes) ? ranking.planes : [];
    return (
        <PanelDetalle
            id="dashboard-membresias-mes"
            titulo="Membresías del mes · planes vendidos"
            subtitulo="Ventas de membresía del mes (cobros de membresía reales, sin cuentas de prueba). El plan sale de la referencia del cobro (suscripción o solicitud)."
            onCerrar={onCerrar}>
            <EstadoCarga cargando={cargando} error={error}>
                <KpiResumen label="Membresías vendidas"
                    valor={ranking?.total_altas ?? 0}
                    detalle="Cobros de membresía reales del mes" />
                <p className="text-xs text-zinc-500" data-testid="panel-cargas-sin-cobro">
                    Cargas sin cobro: {ranking?.cargas_sin_cobro ?? 0}
                </p>
                {planes.length === 0 ? (
                    <p className="text-sm text-zinc-500">
                        Sin membresías vendidas este mes. Las cargas sin cobro se
                        informan aparte y no se suman al total.
                    </p>
                ) : (
                    <div className="rounded-lg border border-zinc-800 overflow-hidden">
                        <table className="w-full text-sm">
                            <thead className="bg-zinc-900">
                                <tr className="text-left text-[11px] uppercase tracking-wide text-zinc-500">
                                    <th className="px-3 py-2">Plan</th>
                                    <th className="px-3 py-2 text-right">Altas</th>
                                    <th className="px-3 py-2 text-right">% del mes</th>
                                    <th className="px-3 py-2 text-right">Cobrado</th>
                                </tr>
                            </thead>
                            <tbody>
                                {planes.map((plan) => (
                                    <tr key={plan.plan_id}
                                        className="border-t border-zinc-800/70">
                                        <td className="px-3 py-2 text-zinc-200">{plan.plan_nombre}</td>
                                        <td className="px-3 py-2 text-right text-zinc-300">{plan.altas}</td>
                                        <td className="px-3 py-2 text-right text-zinc-400">{plan.porcentaje}%</td>
                                        <td className="px-3 py-2 text-right font-semibold text-zinc-100">
                                            {clp(plan.total_clp)}
                                        </td>
                                    </tr>
                                ))}
                            </tbody>
                        </table>
                    </div>
                )}
            </EstadoCarga>
        </PanelDetalle>
    );
}


// ── Ocupación del mes por clase ────────────────────────────────────────────
/**
 * `data` = respuesta de `GET /admin/ocupacion-mes`: total + una fila por clase
 * realizada CON cupo (`cuenta` = tiene asistencia marcada). El backend usa la MISMA
 * fórmula de la tarjeta (`metricas_service.ocupacion_promedio`): asistentes marcados
 * (sin cuentas `es_prueba`) / cupo de las clases con asistencia marcada, sin umbral
 * de cobertura. Las clases sin tope se informan aparte.
 */
const CLASES_VISIBLES = 10;

export function PanelOcupacionMes({ data, cargando, error, onCerrar }) {
    const [verTodas, setVerTodas] = useState(false);
    const clases = Array.isArray(data?.clases) ? data.clases : [];
    const clasesAtendidas = clases
        .filter((clase) => Number(clase?.asistentes || 0) > 0)
        .sort((a, b) => `${b?.fecha || ''}T${b?.hora_inicio || ''}`
            .localeCompare(`${a?.fecha || ''}T${a?.hora_inicio || ''}`));
    const totalPct = data?.total_pct ?? null;
    const asistentes = data?.asistentes ?? 0;
    const cupo = data?.cupo ?? 0;
    const sinTope = data?.clases_sin_cupo ?? 0;
    const totalClases = data?.clases_realizadas ?? clases.length;
    const clasesConAsistencia = data?.clases_con_asistencia
        ?? clases.filter((c) => (c.asistentes || 0) > 0).length;
    const hayMas = clasesAtendidas.length > CLASES_VISIBLES;
    const visibles = verTodas
        ? clasesAtendidas
        : clasesAtendidas.slice(0, CLASES_VISIBLES);

    return (
        <PanelDetalle
            id="dashboard-ocupacion-mes"
            titulo="Ocupación del mes · por clase"
            subtitulo="Asistencias marcadas (sin cuentas de prueba) sobre el cupo de las clases con asistencia marcada. Se calcula desde la primera clase marcada. Las clases sin tope no tienen porcentaje."
            onCerrar={onCerrar}>
            <EstadoCarga cargando={cargando} error={error}>
                <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
                    <KpiResumen label="Ocupación del mes"
                        valor={formatPorcentaje(totalPct)}
                        detalle={textoOcupacion(totalPct, clasesConAsistencia,
                            totalClases, { incluirPorcentaje: false })} />
                    <KpiResumen label="Asistencias / cupo"
                        valor={`${asistentes} / ${cupo}`}
                        detalle="Total del período" />
                    <KpiResumen label="Clases realizadas" valor={totalClases} />
                    {sinTope > 0 && (
                        <KpiResumen label="Clases sin tope" valor={sinTope}
                            detalle="Musculación / Open Box" />
                    )}
                </div>
                {clasesAtendidas.length === 0 ? (
                    <p className="text-sm text-zinc-500" data-testid="ocupacion-sin-clases">
                        Aun no hay clases con asistencia marcada este mes.
                    </p>
                ) : (
                    <>
                        <div className="rounded-lg border border-zinc-800">
                            <table className="w-full text-sm" data-testid="ocupacion-clases">
                                <thead className="bg-zinc-900">
                                    <tr className="text-left text-[11px] uppercase tracking-wide text-zinc-500">
                                        <th className="px-3 py-2">Clase</th>
                                        <th className="px-3 py-2 text-right">Asistencias / cupo</th>
                                        <th className="px-3 py-2 text-right">Ocupación</th>
                                    </tr>
                                </thead>
                                <tbody>
                                    {visibles.map((clase) => (
                                        <tr key={clase.id} className="border-t border-zinc-800/70">
                                            <td className="px-3 py-2 text-zinc-200">
                                                <span className="text-zinc-400">
                                                    {fmtFechaCortaChile(clase.fecha)} · {clase.hora_inicio}
                                                </span>
                                                <br />
                                                {clase.disciplina}
                                            </td>
                                            <td className="px-3 py-2 text-right text-zinc-300">
                                                {clase.asistentes} / {clase.cupo}
                                            </td>
                                            <td className={`px-3 py-2 text-right font-semibold ${clase.pct >= 80 ? 'text-emerald-300' : clase.pct >= 50 ? 'text-amber-300' : 'text-zinc-300'}`}>
                                                {formatPorcentaje(clase.pct)}
                                            </td>
                                        </tr>
                                    ))}
                                </tbody>
                            </table>
                        </div>
                        {hayMas && !verTodas && (
                            <button type="button" onClick={() => setVerTodas(true)}
                                data-testid="ocupacion-ver-mas"
                                className="w-full rounded-lg border border-zinc-700 bg-zinc-800/60 px-3 py-2 text-xs font-semibold text-zinc-200 hover:bg-zinc-700 transition-colors">
                                Ver más
                            </button>
                        )}
                    </>
                )}
            </EstadoCarga>
        </PanelDetalle>
    );
}


/**
 * Panel de Ocupación CON su propia consulta. Se monta SÓLO al abrir el panel:
 * así el Dashboard no arrastra el mes completo de asistencia en cada carga.
 * Lo comparten la vista de escritorio y la móvil.
 */
export function PanelOcupacionConDatos({ anio, mes, onCerrar }) {
    const ocupacionQ = useOcupacionMes(anio, mes);
    const error = ocupacionQ.error
        ? mensajeError(ocupacionQ.error, 'No se pudo cargar la ocupación del mes')
        : '';
    return (
        <PanelOcupacionMes
            data={ocupacionQ.data}
            cargando={ocupacionQ.isPending}
            error={error}
            onCerrar={onCerrar}
        />
    );
}



// ── Alumnos activos (lista resumida) ────────────────────────────────────────
export function PanelAlumnosActivos({ resumen, cargando, error, onCerrar, onVerTodo }) {
    const alumnos = Array.isArray(resumen?.alumnos) ? resumen.alumnos : [];
    return (
        <PanelDetalle
            id="dashboard-alumnos-activos"
            titulo="Alumnos activos"
            subtitulo="Alumnos con una suscripción vigente hoy (día de Chile), de cualquier plan excepto el Pase de regreso. El total es la base de la tarjeta y del riesgo."
            onCerrar={onCerrar}>
            <EstadoCarga cargando={cargando} error={error}>
                <KpiResumen label="Alumnos activos" valor={resumen?.total ?? 0}
                    detalle="Suscripción vigente hoy" />
                {alumnos.length === 0 ? (
                    <p className="text-sm text-zinc-500">
                        No hay alumnos con una suscripción vigente hoy.
                    </p>
                ) : (
                    <ul className="max-h-72 space-y-1 overflow-auto">
                        {alumnos.map((alumno) => (
                            <li key={alumno.id}
                                className="flex items-center justify-between gap-2 rounded border border-zinc-800 px-3 py-2 text-sm">
                                <div className="min-w-0">
                                    <p className="truncate text-zinc-200">{alumno.nombre}</p>
                                    <p className="truncate text-[11px] text-zinc-500">
                                        {alumno.plan_nombre || 'Sin plan'}
                                        {alumno.correo ? ` · ${alumno.correo}` : ''}
                                    </p>
                                </div>
                                <span className="shrink-0 text-[11px] text-zinc-400">
                                    {alumno.fecha_expiracion
                                        ? `vence ${fmtFechaCortaChile(alumno.fecha_expiracion)}`
                                        : 'sin vencimiento'}
                                </span>
                            </li>
                        ))}
                    </ul>
                )}
                <VerTodo onClick={onVerTodo} texto="Ver el padrón activo" />
            </EstadoCarga>
        </PanelDetalle>
    );
}
