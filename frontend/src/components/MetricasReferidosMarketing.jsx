import React from 'react';
import { useMetricasReferidos } from '../hooks/queries';

const Tarjeta = ({ label, valor }) => (
    <div className="bg-zinc-900 border border-zinc-800 rounded-2xl p-4">
        <p className="text-xs font-semibold uppercase tracking-wide text-zinc-500">{label}</p>
        <p className="mt-1 text-2xl font-bold text-white">{valor ?? 0}</p>
    </div>
);

const Tabla = ({ titulo, columna, filas, clave }) => (
    <div>
        <h3 className="text-sm font-semibold text-zinc-200">{titulo}</h3>
        <table className="mt-2 w-full text-sm">
            <thead>
                <tr className="text-left text-zinc-500">
                    <th className="py-1">{columna}</th>
                    <th>Alumnos</th>
                    <th>Compraron</th>
                </tr>
            </thead>
            <tbody>
                {filas.length === 0 ? (
                    <tr><td colSpan={3} className="py-2 text-zinc-500">Sin datos.</td></tr>
                ) : filas.map((f) => (
                    <tr key={f[clave]} className="border-t border-zinc-800 text-zinc-300">
                        <td className="py-1 capitalize">{f[clave]}</td>
                        <td>{f.alumnos}</td>
                        <td>{f.compraron}</td>
                    </tr>
                ))}
            </tbody>
        </table>
    </div>
);

/**
 * Métricas del programa de referidos del box (Marketing → Referidos).
 *
 * Sólo lectura: referidos aplicados / pendientes / convertidos, los alumnos que
 * más traen y dos tablas (por canal de entrada y por campaña) con alumnos NUEVOS
 * y cuántos compraron, para comparar publicaciones. Todo lo calcula el backend,
 * aislado por tenant (`GET /referidos/metricas`).
 */
const MetricasReferidosMarketing = () => {
    const { data, isPending, isError } = useMetricasReferidos();
    if (isPending) return null;
    if (isError) {
        return (
            <div className="rounded-2xl border border-red-500/40 bg-red-500/10 px-4 py-3 text-sm text-red-200">
                No pudimos cargar las métricas de referidos.
            </div>
        );
    }
    const ref = data?.referidos || {};
    const top = Array.isArray(data?.top_invitadores) ? data.top_invitadores : [];
    const porCanal = Array.isArray(data?.por_canal) ? data.por_canal : [];
    const porCampana = Array.isArray(data?.por_campana) ? data.por_campana : [];

    return (
        <section className="space-y-5" data-testid="metricas-referidos">
            <div className="grid grid-cols-3 gap-3">
                <Tarjeta label="Referidos aplicados" valor={ref.aplicados} />
                <Tarjeta label="Pendientes" valor={ref.pendientes} />
                <Tarjeta label="Convertidos" valor={ref.convertidos} />
            </div>

            <div>
                <h3 className="text-sm font-semibold text-zinc-200">Alumnos que más traen</h3>
                {top.length === 0 ? (
                    <p className="mt-1 text-sm text-zinc-500">Todavía no hay referidos aplicados.</p>
                ) : (
                    <ul className="mt-2 space-y-1.5">
                        {top.map((t) => (
                            <li key={t.usuario_id}
                                className="flex items-center justify-between rounded-lg border border-zinc-800 bg-zinc-900 px-3 py-2 text-sm">
                                <span className="truncate text-zinc-200">{t.nombre}</span>
                                <span className="font-bold text-emerald-400">{t.referidos}</span>
                            </li>
                        ))}
                    </ul>
                )}
            </div>

            <div className="grid grid-cols-1 lg:grid-cols-2 gap-5">
                <Tabla titulo="Alumnos nuevos por canal" columna="Canal" filas={porCanal} clave="canal_entrada" />
                <Tabla titulo="Alumnos nuevos por campaña" columna="Campaña" filas={porCampana} clave="campana" />
            </div>
        </section>
    );
};

export default MetricasReferidosMarketing;
