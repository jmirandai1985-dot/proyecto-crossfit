import React from 'react';
import { formatCLP } from '../../utils/formato';

/**
 * Tarjeta de KPI numérico.
 * @param {string}   label     Rótulo (ej. "Alumnos activos")
 * @param {number}   value     Valor principal
 * @param {string}   unit      Sufijo opcional (ej. "%", "CLP")
 * @param {number}   delta     Variación % (opcional). >=0 verde, <0 rojo.
 * @param {string}   color     Clase Tailwind del borde izquierdo
 * @param {Element}  icon      Componente de icono (lucide-react)
 * @param {Function} onDetalle Abre el detalle del KPI (opcional). Con esto la tarjeta se puede
 *                             clickear (y con Enter/Espacio) y muestra el aviso "Ver detalle":
 *                             es el MISMO patrón de las otras tarjetas del BI.
 * @param {React.ReactNode} hint Período o contexto corto debajo del valor (ej. "Hoy · ..."). Admite
 *                             un nodo para resaltar una parte (ej. los vencidos en rojo de "Pagos diferidos").
 * @param {string}   nota      Línea secundaria opcional debajo del hint (ej. "Cargas sin cobro: 2").
 * @param {boolean}  chevron   Muestra el chevron "›" de las tarjetas que abren un panel/pantalla
 *                             (mismo indicador que el Inicio móvil del admin).
 * @param {boolean}  mostrarVerDetalle Muestra la línea "Ver detalle →" de abajo. El Dashboard del
 *                             admin la apaga: sus tarjetas muestran sólo título, cifra y una
 *                             línea de contexto (siguen siendo tocables de cuerpo entero).
 *                             El resto de las pantallas (Kpis) la conserva tal cual.
 */
export const KpiCard = ({
    label,
    value,
    unit = '',
    delta = null,
    color = 'border-blue-500',
    icon: Icon = null,
    onDetalle = null,
    hint = null,
    nota = null,
    chevron = false,
    mostrarVerDetalle = true,
}) => {
    const isPositive = delta !== null ? delta >= 0 : null;
    const esMontoCLP = unit === 'CLP';
    const display = typeof value === 'number'
        ? (esMontoCLP ? formatCLP(value) : value.toLocaleString('es-CL'))
        : (value ?? 'n/d');
    const unidadVisible = esMontoCLP ? '' : unit;
    const interactiva = typeof onDetalle === 'function';

    return (
        <div
            {...(interactiva
                ? {
                    role: 'button',
                    tabIndex: 0,
                    onClick: onDetalle,
                    onKeyDown: (e) => {
                        if (e.key === 'Enter' || e.key === ' ') {
                            e.preventDefault();
                            onDetalle();
                        }
                    },
                    'aria-label': `Ver detalle: ${label}`,
                    title: 'Ver qué mide, cómo se calcula y qué hacer',
                }
                : {})}
            className={`bg-zinc-900 rounded-lg shadow p-4 border-l-4 ${color}${interactiva
                ? ' cursor-zoom-in transition hover:ring-2 hover:ring-zinc-600 focus:outline-none focus:ring-2 focus:ring-sky-500'
                : ''}`}
        >
            <div className="flex justify-between items-start">
                <div>
                    <p className="text-xs text-gray-400 uppercase tracking-wide">{label}</p>
                    <p className="text-2xl font-bold text-white mt-1">
                        {display}
                        {unidadVisible && <span className="text-sm ml-1 text-gray-500">{unidadVisible}</span>}
                    </p>
                    {delta !== null && (
                        <p className={`text-xs mt-1 ${isPositive ? 'text-green-400' : 'text-red-400'}`}>
                            {isPositive ? '↑' : '↓'} {Math.abs(delta)}%
                        </p>
                    )}
                    {hint && (
                        <p className="text-[11px] text-zinc-500 mt-1">{hint}</p>
                    )}
                    {nota && (
                        <p className="text-[11px] text-zinc-500 mt-0.5" data-testid="kpi-nota">{nota}</p>
                    )}
                </div>
                <div className="flex items-center gap-1">
                    {Icon && <Icon className="w-6 h-6 text-gray-600" />}
                    {interactiva && chevron && (
                        <span className="text-lg leading-none text-gray-500" aria-hidden="true">›</span>
                    )}
                </div>
            </div>
            {interactiva && mostrarVerDetalle && (
                <p className="mt-2 text-[10px] font-semibold uppercase tracking-wide text-zinc-500">
                    Ver detalle →
                </p>
            )}
        </div>
    );
};

export default KpiCard;
