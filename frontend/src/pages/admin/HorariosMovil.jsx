import React, { useMemo, useState } from 'react';
import { ArrowLeft, ChevronRight, LayoutGrid } from 'lucide-react';
import {
    DIAS, DIAS_CORTOS, TEXTO_CELDA, abreviaturasDisciplinas, agruparGrilla, alternarFranja,
    claveCelda, colorCelda, diasVisibles, disciplinasDisponibles, esFijo, estiloChip,
    etiquetaCeldaGrilla, franjaAbierta, franjasDelDia, indiceDiaHoy, textoCupo,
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
 * Además tiene la vista de CONSULTA "Grilla completa" (estado local `vista`, sin rutas
 * nuevas): toda la semana en un cuadro compacto sin scroll lateral, con abreviaturas
 * por disciplina y un panel de detalle de solo lectura. Se abre con el botón "Ver
 * grilla completa" y se vuelve con la flecha; al volver se conserva el día elegido.
 *
 * El componente es SÓLO presentación: recibe por props los MISMOS datos que ya carga
 * `pages/admin/Horarios.jsx` (no hay una segunda llamada a la API) y avisa por callback
 * qué modal abrir. La confirmación de borrado y el mensaje de error también viven en la
 * pantalla, así que las dos vistas comparten un solo camino de guardado.
 *
 * Nada de `title`: en un teléfono no hay hover, todo lo que explica la pantalla es texto
 * visible (regla del rediseño móvil).
 */
const VistaGrillaCompleta = ({ grid, dias, onVolver }) => {
    const { filas, celdasMap } = useMemo(() => agruparGrilla(grid), [grid]);
    // Disciplinas que aparecen en la grilla visible: las abreviaturas se calculan UNA
    // vez sobre todas (si dos empiezan con la misma letra, ambas usan 2 letras).
    const disciplinasGrilla = useMemo(() => {
        const vistas = new Map();
        for (const horaKey of filas) {
            for (const d of dias) {
                const cell = celdasMap[horaKey]?.[d];
                for (const disc of (cell?.disciplinas || [])) {
                    const nombre = disc?.disciplina_nombre;
                    if (nombre && !vistas.has(nombre)) vistas.set(nombre, disc);
                }
            }
        }
        return [...vistas.values()];
    }, [filas, celdasMap, dias]);
    const abreviaturas = useMemo(
        () => abreviaturasDisciplinas(disciplinasGrilla),
        [disciplinasGrilla],
    );
    const abreviaturaDe = (nombre) => (
        abreviaturas.find((a) => a.nombre === nombre)?.abreviatura || '?'
    );
    // Celda elegida: { horaKey, dia }. Es solo consulta: nada se guarda en la API.
    const [seleccion, setSeleccion] = useState(null);
    const cellSel = seleccion ? (celdasMap[seleccion.horaKey]?.[seleccion.dia] || null) : null;
    const disciplinasSel = cellSel?.disciplinas || [];
    const [horaIniSel, horaFinSel] = (seleccion?.horaKey || '').split('-');

    return (
        <div className="ub-hor ub-hor-grilla-vista" data-testid="vista-grilla-completa">
            <div className="ub-hor-grilla-head">
                <button
                    type="button"
                    onClick={onVolver}
                    aria-label="Volver a Horarios"
                    data-testid="btn-volver-grilla"
                    className="ub-hor-volver"
                >
                    <ArrowLeft aria-hidden="true" className="ub-hor-volver-icono" />
                </button>
                <div>
                    <h2 className="ub-hor-grilla-titulo">Grilla completa</h2>
                    <p className="ub-hor-grilla-sub">Toca un cuadro para ver las clases</p>
                </div>
            </div>

            {/* Cuadro: columna de hora (44px) + una columna por día visible, sin scroll lateral. */}
            <div
                className="ub-hor-grilla"
                role="group"
                aria-label="Grilla semanal completa"
                style={{ gridTemplateColumns: `44px repeat(${dias.length}, minmax(0, 1fr))` }}
            >
                <div className="ub-hor-grilla-esquina" aria-hidden="true">Hora</div>
                {dias.map((d) => (
                    <div key={`cab-${d}`} className="ub-hor-grilla-dia">{DIAS_CORTOS[d]}</div>
                ))}
                {filas.map((horaKey) => {
                    const [horaInicio, horaFin] = horaKey.split('-');
                    return (
                        <React.Fragment key={horaKey}>
                            <div className="ub-hor-grilla-hora">
                                <span>{horaInicio}</span>
                                <span className="ub-hor-grilla-hora-fin">{horaFin}</span>
                            </div>
                            {dias.map((d) => {
                                const cell = celdasMap[horaKey]?.[d] || null;
                                const disciplinas = cell?.disciplinas || [];
                                const clave = claveCelda(horaKey, d);
                                const activa = seleccion != null
                                    && claveCelda(seleccion.horaKey, seleccion.dia) === clave;
                                const color = disciplinas.length
                                    ? colorCelda(disciplinas[0].disciplina_nombre)
                                    : null;
                                const texto = disciplinas.length
                                    ? disciplinas.map((disc) => abreviaturaDe(disc.disciplina_nombre)).join(' ')
                                    : '—';
                                return (
                                    <button
                                        key={clave}
                                        type="button"
                                        className={`ub-hor-celda${disciplinas.length ? '' : ' libre'}${activa ? ' seleccionada' : ''}`}
                                        onClick={() => setSeleccion({ horaKey, dia: d })}
                                        aria-pressed={activa}
                                        aria-label={etiquetaCeldaGrilla(d, horaKey, disciplinas)}
                                        data-testid={`celda-grilla-${horaKey}-${d}`}
                                        style={color ? { backgroundColor: color, color: TEXTO_CELDA } : undefined}
                                    >
                                        {texto}
                                    </button>
                                );
                            })}
                        </React.Fragment>
                    );
                })}
            </div>
            {/* Leyenda: abreviatura + nombre por disciplina que aparece, y "Libre". */}
            <div className="ub-hor-leyenda" aria-label="Leyenda de disciplinas">
                {abreviaturas.map((a) => (
                    <span key={a.nombre} className="ub-hor-leyenda-item">
                        <span
                            className="ub-hor-muestra"
                            aria-hidden="true"
                            style={{ backgroundColor: colorCelda(a.nombre) }}
                        />
                        <span className="ub-hor-leyenda-abrev">{a.abreviatura}</span>
                        <span>{a.nombre}</span>
                    </span>
                ))}
                <span className="ub-hor-leyenda-item">
                    <span
                        className="ub-hor-muestra"
                        aria-hidden="true"
                        style={{ backgroundColor: colorCelda('') }}
                    />
                    <span>Libre</span>
                </span>
            </div>

            {/* Panel de detalle: solo lectura. */}
            <div className="ub-hor-detalle" data-testid="detalle-grilla">
                {!seleccion ? (
                    <p className="ub-hor-detalle-vacio">Toca un cuadro</p>
                ) : (
                    <>
                        <p className="ub-hor-detalle-titulo">
                            {DIAS[seleccion.dia]}, {horaIniSel} a {horaFinSel}
                        </p>
                        {disciplinasSel.length === 0 ? (
                            <p className="ub-hor-detalle-vacio">Horario libre, sin clases.</p>
                        ) : (
                            disciplinasSel.map((disc) => (
                                <div key={disc.id} className="ub-hor-detalle-disc">
                                    <span
                                        className="ub-hor-muestra"
                                        aria-hidden="true"
                                        style={{ backgroundColor: colorCelda(disc.disciplina_nombre) }}
                                    />
                                    <span>{disc.disciplina_nombre}</span>
                                    <span className="ub-hor-detalle-cupo">
                                        {textoCupo(disc.cupo_maximo ?? cellSel.cupo_maximo)}
                                    </span>
                                </div>
                            ))
                        )}
                    </>
                )}
            </div>

            <p className="ub-hor-grilla-pie">
                Vista de consulta. Para crear o editar un horario, vuelve a la vista por día.
            </p>
        </div>
    );
};

const HorariosMovil = ({
    grid, disciplinas, getAvailableDisciplinas,
    onCrear, onEditar, onEliminar, onNuevo,
    hoy,
}) => {
    // Vista local: 'dia' (tarjetas por día) o 'grilla' (consulta de toda la semana).
    const [vista, setVista] = useState('dia');
    // Día elegido: arranca en HOY (calendario chileno, `utils/fecha.hoyChileStr`).
    const [dia, setDia] = useState(() => indiceDiaHoy(hoy));
    // Clave de la franja abierta ('HH:MM-HH:MM-día'): una sola a la vez.
    const [abierta, setAbierta] = useState(null);
    const hoyIdx = indiceDiaHoy(hoy);
    const dias = useMemo(() => diasVisibles(grid, hoyIdx), [grid, hoyIdx]);
    const franjas = useMemo(() => franjasDelDia(grid, dia), [grid, dia]);

    const elegirDia = (indice) => {
        setDia(indice);
        setAbierta(null);
    };

    const abrirGrilla = () => {
        setAbierta(null);
        setVista('grilla');
    };

    // Al volver se conserva el día elegido y se cierra cualquier franja abierta.
    const volverAlDia = () => {
        setAbierta(null);
        setVista('dia');
    };

    if (vista === 'grilla') {
        return <VistaGrillaCompleta grid={grid} dias={dias} onVolver={volverAlDia} />;
    }

    return (
        <div className="ub-hor">
            {/* Fila de días: Lun a Sáb (Dom solo si tiene horarios, o si HOY es domingo).
                Sólo esta fila hace scroll horizontal si no cabe. */}
            <div className="ub-hor-dias" role="group" aria-label="Día de la semana">
                {dias.map((i) => {
                    const label = DIAS_CORTOS[i];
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

            {/* Consulta de toda la semana (solo lectura), sin scroll lateral. */}
            <button
                type="button"
                className="ub-hor-ver-grilla"
                onClick={abrirGrilla}
                data-testid="btn-ver-grilla-completa"
            >
                <LayoutGrid aria-hidden="true" className="ub-hor-ver-grilla-icono" />
                Ver grilla completa
            </button>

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

