import React from 'react';
import { Users } from 'lucide-react';
import { proximasClases } from '../../utils/asistenciaDia';
import BarraReservas from '../asistencia/BarraReservas';

/**
 * Tarjeta "Asistencia de hoy" del Dashboard (escritorio).
 *
 * Rediseño: ya no muestra un número grande; muestra las próximas 3 clases NO
 * terminadas (en curso primero y luego por hora), cada una con hora, disciplina, barra
 * chica de reservas sobre el cupo y el texto "14 de 20". Debajo queda la línea de
 * apoyo con las clases realizadas del día y las asistencias marcadas hoy:
 *   "18 de 26 clases realizadas · 1 asistencia marcada hoy".
 * `realizadas` y `total` son opcionales: si no vienen (o mientras carga) se omite esa
 * parte sin inventar números ni ceros; `marcadas` se muestra si es un número.
 *
 * La selección/orden sale de `proximasClases` (utils/asistenciaDia, pura y testeada).
 * Toda la tarjeta mantiene el destino de siempre: `/admin/asistencia`.
 */
const numeroDeApoyo = (valor) => {
    if (valor === null || valor === undefined || valor === '') return null;
    const n = Number(valor);
    return Number.isFinite(n) && n >= 0 ? Math.trunc(n) : null;
};

const TarjetaAsistenciaHoy = ({
    clases = [], cargando = false, error = '', marcadas = null,
    realizadas = null, total = null, onDetalle,
}) => {
    const proximas = proximasClases(clases, 3);
    const nRealizadas = numeroDeApoyo(realizadas);
    const nTotal = numeroDeApoyo(total);
    const nMarcadas = numeroDeApoyo(marcadas);
    const partesApoyo = [];
    if (!cargando && nRealizadas !== null && nTotal !== null) {
        partesApoyo.push(`${nRealizadas} de ${nTotal} ${nTotal === 1 ? 'clase realizada' : 'clases realizadas'}`);
    }
    if (nMarcadas !== null) {
        partesApoyo.push(`${nMarcadas} ${nMarcadas === 1 ? 'asistencia marcada' : 'asistencias marcadas'} hoy`);
    }
    const apoyo = partesApoyo.join(' · ');
    const interactiva = typeof onDetalle === 'function';
    const propsInteraccion = interactiva
        ? {
            role: 'button',
            tabIndex: 0,
            onClick: onDetalle,
            onKeyDown: (evento) => {
                if (evento.key === 'Enter' || evento.key === ' ') {
                    evento.preventDefault();
                    onDetalle();
                }
            },
            'aria-label': 'Asistencia de hoy: ver las clases y marcar la asistencia',
        }
        : {};

    return (
        <div
            {...propsInteraccion}
            data-testid="tarjeta-asistencia-hoy"
            className={`bg-zinc-900 rounded-lg shadow p-4 border-l-4 border-purple-500${interactiva
                ? ' cursor-pointer transition hover:ring-2 hover:ring-zinc-600 focus:outline-none focus:ring-2 focus:ring-sky-500'
                : ''}`}
        >
            <div className="flex items-start justify-between gap-2">
                <p className="text-xs text-gray-400 uppercase tracking-wide">Asistencia de hoy</p>
                <div className="flex items-center gap-1">
                    <Users className="w-6 h-6 text-gray-600" />
                    <span className="text-lg leading-none text-gray-500" aria-hidden="true">›</span>
                </div>
            </div>

            {cargando ? (
                <p className="mt-2 text-2xl font-bold text-zinc-600">…</p>
            ) : error ? (
                <p className="mt-2 text-sm font-bold text-amber-400">{error}</p>
            ) : proximas.length === 0 ? (
                <p className="mt-2 text-sm text-zinc-400" data-testid="asistencia-sin-clases">
                    No quedan clases hoy.
                </p>
            ) : (
                <ul className="mt-2 space-y-2" data-testid="asistencia-proximas-clases">
                    {proximas.map((clase) => {
                        const hora = String(clase.hora_inicio || '').slice(0, 5) || '--:--';
                        const disciplina = clase.disciplina_nombre || 'Clase';
                        return (
                            <li
                                key={clase.id}
                                data-testid={`asistencia-proxima-${clase.id}`}
                                className="flex min-h-11 items-center gap-2"
                            >
                                <span className="w-11 shrink-0 text-[12px] font-bold tabular-nums text-zinc-200">
                                    {hora}
                                </span>
                                <span className="w-20 shrink-0 truncate text-[12px] font-semibold text-zinc-300">
                                    {disciplina}
                                </span>
                                <span className="min-w-0 flex-1">
                                    <BarraReservas
                                        clase={clase}
                                        tamano="sm"
                                        testid={`barra-proxima-${clase.id}`}
                                    />
                                </span>
                            </li>
                        );
                    })}
                </ul>
            )}

            <p className="mt-2 text-[11px] text-zinc-500" data-testid="asistencia-marcadas-hoy">
                {apoyo || (cargando ? '…' : '')}
            </p>
        </div>
    );
};

export default TarjetaAsistenciaHoy;
