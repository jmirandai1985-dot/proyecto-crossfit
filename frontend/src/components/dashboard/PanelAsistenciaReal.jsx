/**
 * Panel de "Asistencia real" del mes en curso (Dashboard escritorio y móvil).
 *
 * Muestra el mismo valor que la tarjeta (o "Sin datos" solo si no hay ninguna clase
 * con asistencia marcada), la base con sus conteos (reservas confirmadas de esas
 * mismas clases), la definición en lenguaje simple y la nota de cálculo
 * ("Calculado con las N clases con asistencia marcada de M realizadas").
 */
import React from 'react';
import { PanelDetalle } from './PanelesNegocio';
import { formatPorcentaje, textoOcupacion } from '../../utils/formato';

export const DEFINICION_ASISTENCIA_REAL =
    'Mide cuántos de los que reservaron realmente asistieron, solo en las clases ya realizadas con asistencia marcada del mes. No es la ocupación.';

const numero = (valor) => {
    const n = Number(valor);
    return Number.isFinite(n) ? n : 0;
};

export function PanelAsistenciaReal({ valor = null, detalle = null, onCerrar }) {
    const sinDatos = valor === null || valor === undefined
        || !Number.isFinite(Number(valor));
    const clasesConAsistencia = numero(detalle?.clases_con_asistencia);
    const clasesRealizadas = numero(detalle?.clases_realizadas);
    const asistentes = numero(detalle?.asistentes);
    const reservasConfirmadas = numero(
        detalle?.reservas_marcadas ?? detalle?.reservas_confirmadas);

    return (
        <PanelDetalle
            id="dashboard-asistencia-real"
            titulo="Asistencia real"
            subtitulo="Mes en curso"
            onCerrar={onCerrar}>
            <div className="rounded-lg border border-zinc-800 bg-zinc-950/40 px-3 py-2">
                <p className="text-[10px] uppercase tracking-wide text-zinc-500">
                    Asistencia real del mes
                </p>
                <p className="text-lg font-bold text-zinc-100"
                    data-testid="panel-asistencia-real-valor">
                    {formatPorcentaje(sinDatos ? null : valor)}
                </p>
                <p className="text-[11px] text-zinc-500"
                    data-testid="panel-asistencia-real-base">
                    Asistencia marcada en {clasesConAsistencia} de {clasesRealizadas} clases;
                    {' '}{asistentes} asistencias marcadas de {reservasConfirmadas} reservas confirmadas
                </p>
            </div>
            <p className="text-sm text-zinc-300"
                data-testid="panel-asistencia-real-definicion">
                {DEFINICION_ASISTENCIA_REAL}
            </p>
            <p className="text-[11px] text-zinc-500"
                data-testid="panel-asistencia-real-nota">
                {textoOcupacion(sinDatos ? null : valor, clasesConAsistencia,
                    clasesRealizadas, { incluirPorcentaje: false })}
            </p>
        </PanelDetalle>
    );
}

export default PanelAsistenciaReal;
