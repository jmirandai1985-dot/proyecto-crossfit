import React from 'react';

/**
 * Botón de un coach en las hojas de "Asignar coach" (pantalla Asistencia y panel de
 * "Clases de hoy sin coach" del Dashboard).
 *
 * POR QUÉ ES UN COMPONENTE APARTE: las dos hojas listan coaches con el mismo botón
 * (objetivo táctil de 44 px con `min-h-11`, marca "Elegido" y el mismo estilo); tenerlo
 * en un solo lugar evita dos copias que se separen con el tiempo.
 *
 * `testid` es opcional: sin él usa `coach-opcion-<id>` (lo de siempre en Asistencia); el
 * panel del Dashboard manda uno con la clase, porque el mismo coach aparece en varias filas.
 *
 * `variante` es opcional y por defecto NO cambia nada: sin la prop el botón se ve igual que
 * siempre (Asistencia). `variante="suave"` lo hace más discreto (letra más chica y normal,
 * borde más tenue) para el panel del Dashboard, donde los coaches son las OPCIONES de una
 * clase y no deben competir con el nombre de la disciplina ni con el horario. Mantiene
 * `min-h-11` y el estado "Elegido".
 */
const OpcionCoach = ({ coach, elegido, deshabilitado, onElegir, testid, variante }) => {
    const suave = variante === 'suave';
    return (
        <button
            type="button"
            data-testid={testid || `coach-opcion-${coach.id}`}
            aria-pressed={elegido}
            onClick={() => onElegir(coach)}
            disabled={deshabilitado}
            className={`flex min-h-11 w-full items-center justify-between gap-3 rounded-xl border px-3 text-left ${suave
                ? 'text-[13px] font-medium'
                : 'text-sm font-semibold'} transition-colors disabled:opacity-50 ${elegido
                ? 'border-orange-500 bg-orange-500/10 text-orange-200'
                : suave
                    ? 'border-zinc-800 bg-zinc-950 text-zinc-200 hover:border-zinc-600'
                    : 'border-zinc-700 bg-zinc-950 text-zinc-200 hover:border-zinc-500'}`}
        >
            <span>{coach.nombre}</span>
            {elegido && <span className="text-[11px] font-bold text-orange-300">Elegido</span>}
        </button>
    );
};

export default OpcionCoach;
