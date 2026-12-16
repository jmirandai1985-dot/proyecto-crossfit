import React from 'react';
import { barraReservas } from '../../utils/asistenciaDia';

const ALTURA = { md: 'h-2.5', sm: 'h-2' };

/**
 * Barra horizontal de reservas de una clase: reservas sobre el cupo máximo
 * (`cupo_maximo` de `GET /asistencia/clases-hoy`), con el texto "14 de 20" a la
 * derecha. Relleno naranja (#f97316, el acento de la app) sobre fondo neutro.
 *
 * La usa la pantalla Asistencia de hoy (`tamano="md"`) y la tarjeta del Dashboard
 * (`tamano="sm"`). Si la clase no tiene cupo (acceso libre), no inventa una barra:
 * muestra el conteo real de reservas con "sin cupo".
 */
const BarraReservas = ({ clase, tamano = 'md', testid }) => {
    const datos = barraReservas(clase);
    const chico = tamano === 'sm';
    if (!datos.hayCupo) {
        return (
            <p
                data-testid={testid}
                className={`${chico ? 'text-[11px]' : 'text-[13px]'} font-medium text-zinc-400`}
            >
                {`${datos.texto} · sin cupo`}
            </p>
        );
    }
    return (
        <div
            className="flex min-w-0 items-center gap-2"
            data-testid={testid}
            aria-label={`${datos.reservas} de ${datos.cupo} reservas`}
        >
            <span
                aria-hidden="true"
                className={`${ALTURA[tamano] || ALTURA.md} min-w-0 flex-1 overflow-hidden rounded-full bg-zinc-800`}
            >
                <i
                    className="block h-full rounded-full bg-orange-500"
                    style={{ width: `${datos.pct}%` }}
                />
            </span>
            <span
                className={`shrink-0 font-bold tabular-nums text-zinc-200 ${chico ? 'text-[11px]' : 'text-[13px]'}`}
            >
                {datos.texto}
            </span>
        </div>
    );
};

export default BarraReservas;
