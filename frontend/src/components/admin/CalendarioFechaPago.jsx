import React, { useMemo, useState } from 'react';
// Reglas y cuentas del calendario en una util pura (se prueba aislada en
// `scripts/test-pago-diferido-admin.mjs`): acá sólo se pinta.
import {
    LETRAS_DIA,
    desplazarMes,
    etiquetaMes,
    fechaPagoMaxima,
    mesDe,
    mesTieneFechasValidas,
    semanasDelMes,
    textoFechaPago,
} from '../../utils/calendarioPagoDiferido';

/**
 * Calendario para elegir la FECHA DE PAGO de un plan cargado con "Paga después".
 *
 * Mobile first: celdas de 44 px de alto mínimo, mes con flechas anterior y
 * siguiente, y sin permitir días pasados ni más de 90 días adelante (los días
 * fuera de la ventana salen deshabilitados; la regla la valida igual el backend).
 *
 * Debajo muestra la fecha elegida tal como la lee el admin: "jueves 7 de enero
 * de 2027, en 15 días".
 *
 * `hoyISO` lo pasa el padre (día de Chile, `hoyChileStr()`): así el componente
 * no depende del reloj del navegador.
 */
const CalendarioFechaPago = ({ fecha, onCambiar, hoyISO, disabled = false }) => {
    // Mes que se está mirando: arranca en el de la fecha elegida (o en el del
    // último día permitido si todavía no hay ninguna).
    const [mesVisible, setMesVisible] = useState(
        () => mesDe(fecha) || mesDe(fechaPagoMaxima(hoyISO)) || { anio: 2026, mes: 1 },
    );

    const semanas = useMemo(
        () => semanasDelMes(mesVisible, { hoyISO, seleccionada: fecha }),
        [mesVisible, hoyISO, fecha],
    );
    const mesAnterior = desplazarMes(mesVisible, -1);
    const mesSiguiente = desplazarMes(mesVisible, 1);
    const puedeAnterior = mesTieneFechasValidas(mesAnterior, hoyISO);
    const puedeSiguiente = mesTieneFechasValidas(mesSiguiente, hoyISO);
    const nombreMes = etiquetaMes(mesVisible.anio, mesVisible.mes);
    const textoFecha = textoFechaPago(fecha, hoyISO);

    const claseDia = (celda) => {
        if (!celda.habilitada) {
            return 'bg-zinc-900/40 text-zinc-600 border border-zinc-800 cursor-not-allowed';
        }
        if (celda.esElegida) {
            return 'bg-orange-500 text-white border border-orange-400 font-bold';
        }
        const base = 'bg-zinc-800 text-zinc-100 border border-zinc-700 hover:bg-zinc-700 font-medium';
        return celda.esHoy ? `${base} ring-1 ring-orange-300` : base;
    };

    return (
        <div className="rounded-lg border border-zinc-700 bg-zinc-800/60 p-3"
            data-testid="calendario-fecha-pago">
            <div className="flex items-center justify-between gap-2">
                <button
                    type="button"
                    onClick={() => setMesVisible(mesAnterior)}
                    disabled={disabled || !puedeAnterior}
                    aria-label="Mes anterior"
                    data-testid="calendario-mes-anterior"
                    className="min-h-[44px] min-w-[44px] px-3 rounded-lg border border-zinc-700 text-zinc-200 hover:bg-zinc-700 disabled:opacity-40 disabled:cursor-not-allowed"
                >
                    ‹
                </button>
                <p className="text-sm font-bold text-zinc-100" data-testid="calendario-mes">
                    {nombreMes}
                </p>
                <button
                    type="button"
                    onClick={() => setMesVisible(mesSiguiente)}
                    disabled={disabled || !puedeSiguiente}
                    aria-label="Mes siguiente"
                    data-testid="calendario-mes-siguiente"
                    className="min-h-[44px] min-w-[44px] px-3 rounded-lg border border-zinc-700 text-zinc-200 hover:bg-zinc-700 disabled:opacity-40 disabled:cursor-not-allowed"
                >
                    ›
                </button>
            </div>

            <div className="mt-2 grid grid-cols-7 gap-1 text-center text-[11px] font-semibold text-zinc-500"
                aria-hidden="true">
                {LETRAS_DIA.map((letra) => (
                    <span key={letra}>{letra}</span>
                ))}
            </div>

            <div className="mt-1 grid grid-cols-7 gap-1" role="group"
                aria-label={`Días de ${nombreMes}`}>
                {semanas.flat().map((celda, indice) => (celda === null ? (
                    <span key={`vacio-${indice}`} aria-hidden="true" />
                ) : (
                    <button
                        key={celda.iso}
                        type="button"
                        onClick={() => onCambiar(celda.iso)}
                        disabled={disabled || !celda.habilitada}
                        aria-pressed={celda.esElegida}
                        aria-current={celda.esHoy ? 'date' : undefined}
                        aria-label={`${celda.dia} de ${nombreMes}`}
                        data-testid={`calendario-dia-${celda.iso}`}
                        className={`min-h-[44px] rounded-lg text-sm transition-colors ${claseDia(celda)}`}
                    >
                        {celda.dia}
                    </button>
                )))}
            </div>

            <p className="mt-2 text-sm text-zinc-200" data-testid="calendario-fecha-texto">
                {textoFecha}
            </p>
        </div>
    );
};

export default CalendarioFechaPago;
