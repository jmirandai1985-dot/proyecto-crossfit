import React from 'react';
import { hoyChileStr } from '../../utils/fecha';
import {
    cicloActual, esPlanExtendido, esPlanFull, etapasDelPlan, fechaLargaChile,
    nombreTipoPlan, totalCiclos,
} from '../../utils/ciclosPlan';

// Mismo glifo de check que el set de iconos del Inicio del alumno (`ICONOS.check`).
const CHECK_PATH = 'm5 12.5 4.5 4.5L19 7.5';

/**
 * Tarjeta "Plan trimestral / semestral / anual" con las etapas (ciclos) del plan
 * extendido. Se monta en el Inicio del alumno SOLO para planes extendidos activos
 * (con cupo o Full de migración) y normales no.
 *
 * Full (ilimitado): muestra SÓLO el vencimiento, SIN etapas de recarga (no tiene
 * recargas_pendientes ni proxima_recarga).
 *
 * Presentacional: toda la decisión (qué etapas, el ciclo actual, los días hasta la
 * próxima recarga/vencimiento y los textos) vive en `utils/ciclosPlan.js`.
 * Cada etapa lleva su `aria-label` ("Ciclo 2, 12 clases, vence en 4 días").
 */
const EtapasPlan = ({ membresia, hoy = hoyChileStr() }) => {
    const full = esPlanFull(membresia);
    if (!full && !esPlanExtendido(membresia)) return null;
    const etapas = full ? [] : etapasDelPlan(membresia, hoy);
    if (!full && etapas.length === 0) return null;

    const total = totalCiclos(membresia);
    const actual = cicloActual(membresia);
    const tipo = nombreTipoPlan(membresia.periodo_meses);
    const tipoMostrado = full ? `${tipo} Full` : tipo;
    const vence = fechaLargaChile(membresia.fecha_vencimiento);

    return (
        <section
            className="ciclos-card"
            data-testid="etapas-plan"
            aria-label={tipoMostrado || 'Ciclos del plan'}
        >
            <div className="ciclos-head">
                <div>
                    <h3 className="ciclos-tipo">{tipoMostrado}</h3>
                    {/* En semestral/anual (>3 ciclos) se dice en qué ciclo va dentro del total. */}
                    {!full && total > 3 && (
                        <span className="ciclos-de" data-testid="ciclos-contador">
                            {`Ciclo ${actual} de ${total}`}
                        </span>
                    )}
                </div>
                {vence && (
                    <span className="ciclos-vence" data-testid="ciclos-vence">
                        {`Vence el ${vence}`}
                    </span>
                )}
            </div>

            {!full && (
                <ul className="ciclos-etapas">
                    {etapas.map((etapa) => (
                        <li
                            key={`${etapa.tipo}-${etapa.numero}`}
                            className={`ciclo ciclo-${etapa.tipo}`}
                            data-testid={`ciclo-${etapa.tipo}`}
                            aria-label={etapa.ariaLabel}
                        >
                            {etapa.tipo === 'anterior' ? (
                                <>
                                    <svg className="i ciclo-check" viewBox="0 0 24 24" aria-hidden="true">
                                        <path d={CHECK_PATH} />
                                    </svg>
                                    <span className="ciclo-rot">{`Ciclo ${etapa.numero}`}</span>
                                    <span className="ciclo-texto">{etapa.texto}</span>
                                </>
                            ) : etapa.tipo === 'actual' ? (
                                <>
                                    <span className="ciclo-rot">{`Ciclo ${etapa.numero}`}</span>
                                    <b className="ciclo-num">{etapa.clases === null ? '—' : etapa.clases}</b>
                                    <span className="ciclo-unidad">clases</span>
                                    {etapa.texto && <span className="ciclo-vence">{etapa.texto}</span>}
                                </>
                            ) : (
                                <>
                                    <span className="ciclo-rot">{`Ciclo ${etapa.numero}`}</span>
                                    <b className="ciclo-num">
                                        {`+${etapa.clases === null ? '—' : etapa.clases}`}
                                    </b>
                                    <span className="ciclo-unidad">clases</span>
                                    {etapa.texto && <span className="ciclo-texto">{etapa.texto}</span>}
                                </>
                            )}
                        </li>
                    ))}
                </ul>
            )}
        </section>
    );
};

export default EtapasPlan;
