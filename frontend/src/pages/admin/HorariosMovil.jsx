import React, { useMemo, useState } from 'react';
import { ChevronRight } from 'lucide-react';
import {
    DIAS_CORTOS, alternarFranja, claveCelda, disciplinasDisponibles, esFijo, estiloChip,
    franjaAbierta, franjasDelDia, indiceDiaHoy, textoCupo,
} from '../../utils/horariosGrid';
// Estilos de las tarjetas. Van scopeados bajo `.ub-hor`, así que NO tocan el grid de
// escritorio (>=768px): esa pantalla no cambia.
import './horariosMovil.css';

/**
 * Los horarios del box en el TELÉFONO (<768px), sin scroll lateral.
 *
 * POR QUÉ EXISTE: el grid de escritorio tiene 7 columnas y un mínimo de 800px; en un
 * teléfono obligaba a arrastrar de lado y los botones del detalle quedaban diminutos.
 * Acá se elige el día en una fila de botones (Lun a Dom, con HOY preseleccionado y
 * marcado) y debajo aparecen las franjas de ese día como tarjetas: hora, turno, chips
 * de disciplina con los MISMOS colores del escritorio y el cupo. Tocar una tarjeta la
 * abre EN EL LUGAR (una sola abierta a la vez) con Editar y Eliminar por disciplina y
 * el "+ Agregar disciplina a este horario" si queda alguna libre.
 *
 * El componente es SÓLO presentación: recibe por props los MISMOS datos que ya carga
 * `pages/admin/Horarios.jsx` (no hay una segunda llamada a la API) y avisa por callback
 * qué modal abrir. La confirmación de borrado y el mensaje de error también viven en la
 * pantalla, así que las dos vistas comparten un solo camino de guardado.
 *
 * Nada de `title`: en un teléfono no hay hover, todo lo que explica la pantalla es texto
 * visible (regla del rediseño móvil).
 */
const HorariosMovil = ({
    grid, disciplinas, getAvailableDisciplinas,
    onCrear, onEditar, onEliminar, onNuevo,
    hoy,
}) => {
    // Día elegido: arranca en HOY (calendario chileno, `utils/fecha.hoyChileStr`).
    const [dia, setDia] = useState(() => indiceDiaHoy(hoy));
    // Clave de la franja abierta ('HH:MM-HH:MM-día'): una sola a la vez.
    const [abierta, setAbierta] = useState(null);
    const hoyIdx = indiceDiaHoy(hoy);
    const franjas = useMemo(() => franjasDelDia(grid, dia), [grid, dia]);

    const elegirDia = (indice) => {
        setDia(indice);
        setAbierta(null);
    };

    return (
        <div className="ub-hor">
            {/* Fila de días. Sólo esta fila hace scroll horizontal si no cabe. */}
            <div className="ub-hor-dias" role="group" aria-label="Día de la semana">
                {DIAS_CORTOS.map((label, i) => {
                    const activo = dia === i;
                    const esHoy = hoyIdx === i;
                    return (
                        <button
                            key={label}
                            type="button"
                            aria-pressed={activo}
                            aria-current={esHoy ? 'date' : undefined}
                            onClick={() => elegirDia(i)}
                            data-testid={`horario-dia-${i}`}
                            className={`ub-hor-dia${activo ? ' activo' : ''}`}
                        >
                            {label}
                            {esHoy && <span className="ub-hor-hoy">Hoy</span>}
                        </button>
                    );
                })}
            </div>


            {franjas.length === 0 ? (
                <p className="ub-hor-vacio" data-testid="horarios-movil-vacio">
                    No hay horarios este día.
                </p>
            ) : (
                <ul className="ub-hor-lista" data-testid="lista-franjas-movil">
                    {franjas.map((f) => {
                        const clave = claveCelda(f.horaKey, dia);
                        const esAbierta = franjaAbierta(abierta, clave);
                        const disponibles = getAvailableDisciplinas
                            ? getAvailableDisciplinas(f.horaKey, dia)
                            : disciplinasDisponibles(disciplinas, f);
                        return (
                            <li
                                key={clave}
                                className="ub-hor-card"
                                data-abierta={esAbierta}
                                data-testid={`franja-movil-${f.horaKey}-${dia}`}
                            >
                                {/* Fila cerrada. Es un <button> para que el teclado y el
                                    lector de pantalla vean el acordeón; el panel de abajo
                                    queda FUERA del botón (no se anidan botones). */}
                                <button
                                    type="button"
                                    className="ub-hor-cabecera"
                                    onClick={() => setAbierta((prev) => alternarFranja(prev, clave))}
                                    aria-expanded={esAbierta}
                                    aria-controls={`detalle-franja-${clave}`}
                                    data-testid={`btn-franja-movil-${f.horaKey}-${dia}`}
                                >
                                    <span className="ub-hor-linea">
                                        <span className="ub-hor-hora">
                                            {f.horaInicio}–{f.horaFin}
                                        </span>
                                        {f.turno && (
                                            <span className="ub-hor-turno">{f.turno.label}</span>
                                        )}
                                        <ChevronRight aria-hidden="true" className="ub-hor-chevron" />
                                    </span>
                                    <span className="ub-hor-chips">
                                        {f.disciplinas.map((d) => (
                                            <span
                                                key={d.id}
                                                className={`ub-hor-chip ${estiloChip(d.disciplina_nombre)}`}
                                            >
                                                {d.disciplina_nombre}
                                            </span>
                                        ))}
                                    </span>
                                    <span className="ub-hor-cupo">{textoCupo(f.cupo_maximo)}</span>
                                </button>

                                {esAbierta && (
                                    <div
                                        id={`detalle-franja-${clave}`}
                                        className="ub-hor-panel"
                                        data-testid={`detalle-franja-movil-${f.horaKey}-${dia}`}
                                    >
                                        {f.disciplinas.map((d) => (
                                            <div key={d.id} className="ub-hor-disc">
                                                <span className="ub-hor-nombre">
                                                    {d.disciplina_nombre}
                                                    {esFijo(d.disciplina_nombre) && (
                                                        <span className="ub-hor-fijo">FIJO</span>
                                                    )}
                                                </span>
                                                <div className="ub-hor-acciones">
                                                    <button
                                                        type="button"
                                                        className="ub-hor-btn editar"
                                                        onClick={() => onEditar({
                                                            ...d,
                                                            dia_semana: dia,
                                                            hora_inicio: f.horaInicio,
                                                            hora_fin: f.horaFin,
                                                            cupo_maximo: f.cupo_maximo,
                                                        })}
                                                        aria-label={`Editar ${d.disciplina_nombre} del ${f.horaKey}`}
                                                        data-testid={`btn-editar-horario-movil-${d.id}`}
                                                    >
                                                        Editar
                                                    </button>
                                                    <button
                                                        type="button"
                                                        className="ub-hor-btn eliminar"
                                                        onClick={() => onEliminar({
                                                            id: d.id,
                                                            nombre: d.disciplina_nombre,
                                                            dia,
                                                            horaKey: f.horaKey,
                                                        })}
                                                        aria-label={`Eliminar ${d.disciplina_nombre} del ${f.horaKey}`}
                                                        data-testid={`btn-eliminar-horario-movil-${d.id}`}
                                                    >
                                                        Eliminar
                                                    </button>
                                                </div>
                                            </div>
                                        ))}

                                        {disponibles.length > 0 && (
                                            <button
                                                type="button"
                                                className="ub-hor-agregar"
                                                onClick={() => onCrear(dia, f.horaKey)}
                                                data-testid={`btn-agregar-disciplina-movil-${f.horaKey}-${dia}`}
                                            >
                                                + Agregar disciplina a este horario
                                            </button>
                                        )}
                                    </div>
                                )}
                            </li>
                        );
                    })}
                </ul>
            )}

            {/* Botón fijo abajo: crea con el día elegido ya cargado. */}
            <div className="ub-hor-pie">
                <button
                    type="button"
                    className="ub-hor-nuevo"
                    onClick={() => onNuevo(dia)}
                    data-testid="btn-nuevo-horario-movil"
                >
                    Nuevo horario
                </button>
            </div>
        </div>
    );
};

export default HorariosMovil;

