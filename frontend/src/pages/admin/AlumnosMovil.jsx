import React from 'react';
import { ChevronRight } from 'lucide-react';
import { resumenTarjeta } from '../../utils/alumnosMovil';
// Estilos de las tarjetas. Van scopeados bajo `.ub-alu`, así que NO tocan la tabla de
// escritorio (>=768px): esa pantalla no cambia.
import './alumnosMovil.css';

/**
 * El padrón de alumnos como TARJETAS (móvil <768px).
 *
 * POR QUÉ EXISTE: la tabla de 8 columnas no entra en un teléfono (scroll horizontal y las
 * acciones quedaban fuera de la pantalla). La tarjeta muestra lo que decide —nombre,
 * estado, plan, créditos y vencimiento— y al tocarla abre DIRECTAMENTE la ficha completa
 * del alumno, igual que en el PC (`onVerFicha(alumno)` -> `FichaAlumnoCard`).
 *
 * Ya no hay panel desplegable ni botones propios: Voucher, Editar y Dar de baja viven en
 * la ficha completa, que reutiliza los mismos manejadores de `pages/admin/Alumnos.jsx`.
 * El chevron apunta a la derecha para indicar "ir a la ficha".
 *
 * La pantalla de ESCRITORIO (>=768px) no monta este componente: sigue con su tabla.
 */
const AlumnosMovil = ({
    alumnos, suscripciones, planes, onVerFicha,
}) => {
    if (!alumnos?.length) {
        return (
            <div className="ub-alu">
                <p className="ub-alu-vacio" data-testid="alumnos-movil-vacio">
                    No se encontraron alumnos
                </p>
            </div>
        );
    }

    return (
        <div className="ub-alu">
        <ul className="ub-alu-lista" data-testid="lista-alumnos-movil">
            {alumnos.map((alumno) => {
                const resumen = resumenTarjeta({ alumno, suscripciones, planes });
                return (
                    <li key={alumno.id}
                        className="ub-alu-card"
                        data-estado={resumen.estado.key}
                        data-testid={`alumno-movil-${alumno.id}`}>
                        {/* Toda la tarjeta es un <button>: al tocarla abre la ficha
                            completa, igual que en el PC. */}
                        <button
                            type="button"
                            className="ub-alu-cabecera"
                            onClick={() => onVerFicha(alumno)}
                            aria-label={`Ver ficha de ${resumen.nombre}`}
                            data-testid={`tarjeta-alumno-movil-${alumno.id}`}
                        >
                            <div className="ub-alu-titulo">
                                <div className="ub-alu-fila">
                                    <span className="ub-alu-nombre">{resumen.nombre}</span>
                                    <span className={`ub-alu-badge ${resumen.estado.clase}`}
                                        data-testid={`estado-alumno-movil-${alumno.id}`}>
                                        {resumen.estado.texto}
                                    </span>
                                </div>
                                <div className="ub-alu-fila ub-alu-plan">
                                    <span className="ub-alu-dato">
                                        <span className="ub-alu-etiqueta">Plan</span>
                                        <span className="ub-alu-valor"
                                            data-testid={`plan-alumno-movil-${alumno.id}`}>
                                            {resumen.plan.texto}
                                        </span>
                                    </span>
                                    <span className="ub-alu-dato">
                                        <span className="ub-alu-etiqueta">Créditos</span>
                                        <span className="ub-alu-valor"
                                            data-testid={`creditos-alumno-movil-${alumno.id}`}>
                                            {resumen.creditos.texto}
                                        </span>
                                    </span>
                                </div>
                                {resumen.vence.hay && (
                                    <p
                                        className={`ub-alu-vence${resumen.vence.tono === 'aviso' ? ' aviso' : ''}`}
                                        data-testid={`vence-alumno-movil-${alumno.id}`}
                                    >
                                        {resumen.vence.texto}
                                    </p>
                                )}
                            </div>
                            <ChevronRight
                                aria-hidden="true"
                                className="ub-alu-chevron"
                            />
                        </button>
                    </li>
                );
            })}
        </ul>
        </div>
    );
};

export default AlumnosMovil;

