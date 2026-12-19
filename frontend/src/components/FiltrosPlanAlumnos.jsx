import React from 'react';
import { etiquetasPlanAlumnos } from '../utils/alumnos';

/**
 * Chips de filtro rápido del padrón de alumnos: Todos / Con plan / Vencidos / Sin plan,
 * y separados por una línea divisoria sutil "Con beneficio" / "En cola".
 *
 * Presentacional: recibe el valor normalizado (`'' | 'con' | 'vencido' | 'sin' |
 * 'en_prueba' | 'beneficio' | 'en_cola'`), el conteo del endpoint
 * `GET /usuarios/conteo-plan` y avisa el cambio por `onChange`.
 * Mientras el conteo no llega (o falló) los chips se pintan SIN número (`conteo` es
 * null): nunca un "0" inventado. El conteo 0 real se muestra como "(0)".
 * El estado activo se resalta en naranja (#f97316) con texto oscuro y negrita; los
 * inactivos llevan borde gris como la tabla. Estilos en `pages/admin/alumnosTabla.css`
 * (prefijo propio `.ub-planfiltros`, sin tocar `index.css`).
 */
const FiltrosPlanAlumnos = ({ valor = '', conteo = null, onChange }) => {
    const chips = etiquetasPlanAlumnos(conteo);
    return (
        <div
            className="ub-planfiltros"
            role="group"
            aria-label="Filtrar alumnos por plan"
            data-testid="filtros-plan-alumnos"
        >
            {chips.map((chip, indice) => {
                const activo = String(valor || '') === chip.valor;
                const iniciaGrupoBeneficio = chip.grupo === 'beneficio'
                    && (indice === 0 || chips[indice - 1].grupo !== 'beneficio');
                return (
                    <React.Fragment key={chip.clave}>
                        {iniciaGrupoBeneficio && (
                            <span
                                className="ub-planfiltros-sep"
                                aria-hidden="true"
                                data-testid="filtros-plan-alumnos-sep"
                            />
                        )}
                        <button
                            type="button"
                            onClick={() => onChange && onChange(chip.valor)}
                            aria-pressed={activo}
                            data-testid={`filtro-plan-${chip.clave}`}
                            className={`ub-planfiltro${activo ? ' activo' : ''}`}
                        >
                            {chip.texto}
                        </button>
                    </React.Fragment>
                );
            })}
        </div>
    );
};

export default FiltrosPlanAlumnos;
