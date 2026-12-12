import React from 'react';
import { TODAS } from '../../utils/asistenciaDia';

/**
 * Chips de disciplina de la pantalla Asistencia (mobile primero).
 *
 * Las opciones son las disciplinas REALES de las clases de hoy (las entrega
 * `disciplinasDeClases`), no un catálogo hardcodeado. La fila scrollea en horizontal
 * dentro de su propio contenedor: la página no gana scroll horizontal.
 * Cada chip mide al menos 44 px de alto (target táctil).
 */
const FiltroDisciplinas = ({ disciplinas = [], valor = TODAS, onChange }) => {
    const opciones = [{ id: TODAS, nombre: 'Todas' }, ...disciplinas];
    return (
        <nav aria-label="Filtrar por disciplina"
            className="-mx-1 overflow-x-auto pb-1">
            <div className="flex w-max gap-2 px-1">
                {opciones.map((disciplina) => {
                    const activa = String(valor) === String(disciplina.id);
                    return (
                        <button
                            key={disciplina.id}
                            type="button"
                            onClick={() => onChange(disciplina.id)}
                            aria-pressed={activa}
                            data-testid={`filtro-disciplina-${disciplina.id}`}
                            className={`min-h-11 shrink-0 rounded-full border px-4 text-[13px] font-bold transition-colors ${activa
                                ? 'border-orange-500/60 bg-orange-500/10 text-orange-300'
                                : 'border-zinc-800 bg-zinc-900 text-zinc-400 hover:border-zinc-700 hover:text-zinc-200'}`}
                        >
                            {disciplina.nombre}
                        </button>
                    );
                })}
            </div>
        </nav>
    );
};

export default FiltroDisciplinas;
