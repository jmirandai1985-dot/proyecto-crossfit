import React, { useState, useMemo } from 'react';
import Layout from '../../components/Layout';
import { useAuth } from '../../context/AuthContext';
import { useDisciplinas, useGridSemanalHorarios, useGuardarHorarioBase, useEliminarHorarioBase, SIN_DATOS } from '../../hooks/queries';
// Reglas PURAS del grid (días, turnos, colores de los chips, agrupación por franja): las
// comparten el grid de escritorio y la vista móvil (`HorariosMovil`), así que las dos no
// pueden decir cosas distintas de la misma celda.
import {
    DIAS, agruparGrilla, datosFormularioNuevo, disciplinasDisponibles, esFijo, estiloChip,
    etiquetaCeldaVacia, primeraDisciplinaActiva, turnoDeHora,
} from '../../utils/horariosGrid';
// Confirmación de borrado con el MISMO modal base del padrón (antes `window.confirm`) y
// aviso de error en pantalla (antes `alert`).
import ModalBase from '../../components/ModalBase';
import { CLASES_CAPA } from '../../utils/capas';
// Vista MÓVIL (<768px): tarjetas por franja horaria. No tiene hooks ni llamadas propias:
// recibe los MISMOS datos y los MISMOS manejadores que el grid de escritorio.
import HorariosMovil from './HorariosMovil';

// ── Celda del grid (memoizada) ──
// La celda VACÍA también se toca: es un <button> que abre "Nuevo horario" con ese día y
// esa franja ya cargados (antes era un <div> rayado y no había forma de crear ahí).
const GridCell = React.memo(({ horaKey, dia, cell, onCellClick, onEmptyClick }) => {
    if (!cell) {
        return (
            <button
                type="button"
                onClick={() => onEmptyClick(horaKey, dia)}
                aria-label={etiquetaCeldaVacia(dia, horaKey)}
                data-testid={`celda-vacia-${horaKey}-${dia}`}
                className="group h-16 w-full bg-zinc-800/30 rounded border border-dashed border-zinc-700 flex items-center justify-center text-zinc-500 hover:border-orange-400 hover:text-orange-300 transition-colors"
                style={{ backgroundImage: 'repeating-linear-gradient(45deg, rgba(255,255,255,0.02) 0px, rgba(255,255,255,0.02) 6px, transparent 6px, transparent 12px)' }}
            >
                <span aria-hidden="true" className="text-lg leading-none opacity-0 group-hover:opacity-100">+</span>
            </button>
        );
    }
    return (
        <button onClick={() => onCellClick(horaKey, dia, cell)}
            className="h-16 bg-zinc-900 rounded border border-zinc-700 hover:shadow-md hover:border-orange-400 transition-all p-1 text-left overflow-hidden">
            <div className="flex flex-wrap gap-0.5">
                {cell.disciplinas.map(d => (
                    <span key={d.id} className={`badge-disciplina text-xs font-semibold leading-tight px-1.5 py-0.5 rounded-full border ${estiloChip(d.disciplina_nombre)}`}>
                        {d.disciplina_nombre}
                    </span>
                ))}
            </div>
        </button>
    );
});

export default function Horarios() {
    const { tenant_id } = useAuth();
    // Bloque 3 (parte A): el grid y el catálogo salen de la caché compartida
    // (`useDisciplinas` la usan también Clases, Disciplinas, Coaches y el modal de clase).
    // Crear/editar/eliminar una franja invalida `['horarios']`: el grid se rearma solo.
    const { data: grid, isPending: cargandoGrid } = useGridSemanalHorarios();
    const { data: disc, isPending: cargandoDisciplinas } = useDisciplinas();
    const gridData = grid || SIN_DATOS;
    const disciplinas = disc || SIN_DATOS;
    const guardar = useGuardarHorarioBase();
    const eliminar = useEliminarHorarioBase();
    const [expandedCell, setExpandedCell] = useState(null);
    const loading = cargandoGrid || cargandoDisciplinas;
    const [showForm, setShowForm] = useState(false);
    const [formData, setFormData] = useState({ disciplina_id: '', dia_semana: 0, hora_inicio: '10:00', hora_fin: '11:00', cupo_maximo: 20 });
    const [editingId, setEditingId] = useState(null);
    // Avisos EN PANTALLA (antes `alert` y `window.confirm`): el error del alta/edición se
    // muestra DENTRO del modal —si no, quedaría tapado por el overlay— y el del borrado en
    // la franja de arriba. El borrado se confirma en un modal propio.
    const [errorForm, setErrorForm] = useState('');
    const [errorHorario, setErrorHorario] = useState('');
    const [horarioAEliminar, setHorarioAEliminar] = useState(null);

    // Agrupar por franja horaria para las filas del grid (regla pura de utils/horariosGrid).
    const { filas, celdasMap } = useMemo(() => agruparGrilla(gridData), [gridData]);

    const handleCellClick = (horaKey, dia, _cell) => {
        const key = `${horaKey}-${dia}`;
        setExpandedCell(prev => prev === key ? null : key);
    };

    // "Nuevo horario" (botón del encabezado, celda vacía del grid, "+ Agregar disciplina a
    // este horario" y botón del móvil): el mismo modal con la primera disciplina ACTIVA y
    // el día y la franja pedidos. Sin datos: Lunes de 10:00 a 11:00 y cupo 20.
    const openNew = (horaKey = '10:00-11:00', dia = 0) => {
        setEditingId(null);
        setErrorForm('');
        setFormData(datosFormularioNuevo({
            disciplinaId: primeraDisciplinaActiva(disciplinas), dia, horaKey,
        }));
        setShowForm(true);
    };

    const openEdit = (disc) => {
        setEditingId(disc.id);
        setErrorForm('');
        const hKey = `${disc.hora_inicio?.slice(0, 5) || '10:00'}-${disc.hora_fin?.slice(0, 5) || '11:00'}`;
        // Migración 066: `?? ''` conserva el "sin cupo" (NULL) de una disciplina de
        // acceso libre; con `|| 20` se volvía a inventar el techo al editar.
        setFormData({ disciplina_id: disc.disciplina_id, dia_semana: disc.dia_semana ?? 0, hora_inicio: hKey.split('-')[0], hora_fin: hKey.split('-')[1], cupo_maximo: disc.cupo_maximo ?? '' });
        setShowForm(true);
    };

    // Migración 066: ¿la disciplina elegida es de acceso libre (Musculación / Open Box)?
    // Su horario no lleva cupo: el backend lo fuerza a NULL.
    const disciplinaForm = (disciplinas || []).find(
        (d) => String(d.id) === String(formData.disciplina_id));
    const esOpenBoxForm = Boolean(disciplinaForm?.es_open_box);

    const handleSubmit = async (e) => {
        e.preventDefault();
        setErrorForm('');
        try {
            // Sin cupo no se manda el parámetro (mandar `null`/'' daría 422 y mandar
            // un número re-caparía una sala libre). El resto del formulario va igual.
            const { cupo_maximo, ...resto } = formData;
            const payload = { ...resto, tenant_id };
            if (!esOpenBoxForm && cupo_maximo) payload.cupo_maximo = cupo_maximo;
            await guardar.mutateAsync({ id: editingId, payload });
            setShowForm(false);
        } catch (error) {
            setErrorForm('No se pudo guardar el horario: ' + (error.response?.data?.detail || error.message));
        }
    };

    // Eliminar pide confirmación en el modal propio (antes `window.confirm`); el borrado
    // sigue siendo `useEliminarHorarioBase`, sin cambios en el hook.
    const handleDelete = (objetivo) => {
        setErrorHorario('');
        setHorarioAEliminar(objetivo);
    };

    const confirmarEliminar = async () => {
        const objetivo = horarioAEliminar;
        if (!objetivo) return;
        setErrorHorario('');
        try {
            await eliminar.mutateAsync(objetivo.id);
            setExpandedCell(null);
        } catch (e) {
            setErrorHorario('No se pudo eliminar el horario: ' + (e.response?.data?.detail || e.message));
        } finally {
            setHorarioAEliminar(null);
        }
    };

    // Disciplinas que AUN NO estan en una celda (para prevenir duplicados): la regla vive
    // en `utils/horariosGrid.disciplinasDisponibles` y la comparte la vista móvil.
    const getAvailableDisciplinas = (horaKey, dia) => (
        disciplinasDisponibles(disciplinas, celdasMap[horaKey]?.[dia])
    );

    if (loading) {
        return (<Layout><div className="flex items-center justify-center h-96"><div className="animate-spin rounded-full h-12 w-12 border-b-2 border-blue-900"></div></div></Layout>);
    }

    return (
        <Layout>
            <div className="p-3 md:p-6">
                <div className="flex items-start justify-between gap-3 mb-4 md:mb-6">
                    <div><h1 className="text-3xl font-bold text-zinc-100">Horarios</h1><p className="text-zinc-400 mt-1">Grid semanal de horarios base por disciplina</p></div>
                    {/* Crear sin depender de expandir una celda que ya existe. En el celular
                        el botón vive fijo abajo, dentro de la vista móvil (`md:hidden`). */}
                    <button
                        type="button"
                        onClick={() => openNew()}
                        data-testid="btn-nuevo-horario"
                        className="hidden md:inline-flex items-center px-4 py-2 bg-orange-500 text-white rounded-lg hover:bg-orange-600 font-medium text-sm shrink-0"
                    >
                        Nuevo horario
                    </button>
                </div>

                {/* Error del borrado EN PANTALLA (antes `alert`): queda a la vista en las
                    dos vistas, sin ventanas del navegador. */}
                {errorHorario && (
                    <div role="alert" data-testid="horarios-error" className="mb-4 bg-red-500/10 border-l-4 border-red-500 rounded-lg p-4 flex items-start justify-between gap-3">
                        <p className="text-sm text-red-300">{errorHorario}</p>
                        <button type="button" onClick={() => setErrorHorario('')} className="text-red-300 hover:text-red-100 text-sm font-bold shrink-0">Cerrar</button>
                    </div>
                )}

                {/* Vista MÓVIL (<768px): las mismas franjas como tarjetas, sin scroll
                    lateral. En >=768px no se muestra; los modales y los manejadores NO se
                    duplican (son los mismos de abajo). */}
                <div data-testid="horarios-movil" className="md:hidden">
                    <HorariosMovil
                        grid={gridData}
                        disciplinas={disciplinas}
                        getAvailableDisciplinas={getAvailableDisciplinas}
                        onCrear={(dia, horaKey) => openNew(horaKey, dia)}
                        onNuevo={(dia) => openNew('10:00-11:00', dia)}
                        onEditar={openEdit}
                        onEliminar={handleDelete}
                    />
                </div>

                {/* Grid Lun-Dom (escritorio, >=768px) */}
                <div className="hidden md:block bg-zinc-900 rounded-xl border border-zinc-800 shadow-sm overflow-x-auto">
                    <div className="min-w-[800px]">
                        {/* Cabecera: días */}
                        <div className="grid grid-cols-[120px_repeat(7,1fr)] bg-zinc-800/50 border-b border-zinc-800">
                            <div className="px-3 py-3 text-xs font-semibold text-zinc-400 uppercase tracking-wider">Horario</div>
                            {DIAS.map((d, i) => (
                                <div key={i} className="px-3 py-3 text-sm font-bold text-zinc-300 text-center border-l border-zinc-800">{d}</div>
                            ))}
                        </div>

                        {/* Filas: cada hora */}
                        {filas.map(horaKey => {
                            const [h_ini, h_fin] = horaKey.split('-');
                            const turno = turnoDeHora(horaKey);
                            const isExpanded = expandedCell?.startsWith(horaKey);
                            return (
                                <div key={horaKey}>
                                    <div className="grid grid-cols-[120px_repeat(7,1fr)] border-b border-zinc-800 hover:bg-zinc-800/30">
                                        <div className="px-3 py-4 text-sm border-r border-zinc-800 flex flex-col items-start gap-1">
                                            <span className="inline-block bg-zinc-700 text-zinc-100 text-[10px] font-bold px-1.5 py-0.5 rounded">
                                                {turno?.label}
                                            </span>
                                            <span className="text-zinc-400 text-xs">{horaKey}</span>
                                        </div>
                                        {[0, 1, 2, 3, 4, 5, 6].map(dia => {
                                            const cell = celdasMap[horaKey]?.[dia] || null;
                                            const celKey = `${horaKey}-${dia}`;
                                            return (
                                                <GridCell
                                                    key={celKey}
                                                    horaKey={horaKey}
                                                    dia={dia}
                                                    cell={cell}
                                                    onCellClick={handleCellClick}
                                                    onEmptyClick={openNew}
                                                />
                                            );
                                        })}
                                    </div>

                                    {/* Expandido: detalle de la celda clickeada */}
                                    {isExpanded && [0, 1, 2, 3, 4, 5, 6].map(dia => {
                                        const celKey = `${horaKey}-${dia}`;
                                        if (expandedCell !== celKey) return null;
                                        const cell = celdasMap[horaKey]?.[dia];
                                        if (!cell) return null;
                                        const available = getAvailableDisciplinas(horaKey, dia);
                                        return (
                                            <div key={`exp-${celKey}`} className="bg-zinc-900 border border-zinc-700 rounded-lg mx-3 my-2 px-4 py-3 shadow-sm">
                                                <div className="text-sm font-semibold text-zinc-300 mb-2">{DIAS[dia]} · {horaKey} · Cupo: {cell.cupo_maximo === null || cell.cupo_maximo === undefined ? 'sin cupo (acceso libre)' : cell.cupo_maximo}</div>
                                                <div className="space-y-1 mb-3">
                                                    {cell.disciplinas.map(d => (
                                                        <div key={d.id} className="flex items-center justify-between bg-zinc-900 rounded px-3 py-1.5 border border-zinc-800">
                                                            <span className="text-sm">
                                                                {d.disciplina_nombre}
                                                                {esFijo(d.disciplina_nombre) && (
                                                                    <span className="ml-2 text-[10px] font-bold uppercase tracking-wide text-zinc-500">FIJO</span>
                                                                )}
                                                            </span>
                                                            <div className="flex gap-2">
                                                                <button onClick={() => openEdit({ ...d, dia_semana: dia, hora_inicio: h_ini, hora_fin: h_fin, cupo_maximo: cell.cupo_maximo })}
                                                                    className="px-2 py-0.5 text-blue-400 hover:bg-zinc-800 rounded text-xs">Editar</button>
                                                                <button onClick={() => handleDelete({ id: d.id, nombre: d.disciplina_nombre, dia, horaKey })}
                                                                    className="px-2 py-0.5 text-red-600 hover:bg-red-50 rounded text-xs">Eliminar</button>
                                                            </div>
                                                        </div>
                                                    ))}
                                                </div>
                                                {available.length > 0 && (
                                                    <div>
                                                        <button onClick={() => openNew(horaKey, dia)}
                                                            className="text-xs text-blue-400 hover:text-blue-300 font-medium">+ Agregar disciplina a este horario</button>
                                                    </div>
                                                )}
                                            </div>
                                        );
                                    })}
                                </div>
                            );
                        })}
                    </div>
                </div>

                {showForm && (
                    <div className="fixed inset-0 bg-black/60 flex items-center justify-center p-3 sm:p-4 z-50">
                        {/* El MISMO modal en las dos vistas con clases responsivas: en el
                            celular ocupa el ancho (máximo 95vw), los campos son legibles
                            (16px evita el zoom del navegador) y los botones miden 44px. */}
                        <div
                            role="dialog"
                            aria-modal="true"
                            aria-labelledby="titulo-formulario-horario"
                            data-testid="modal-formulario-horario"
                            className="bg-zinc-900 rounded-lg p-4 sm:p-6 w-full max-w-[95vw] sm:max-w-md max-h-[90vh] overflow-y-auto overflow-x-hidden border border-zinc-800"
                        >
                            <h2 id="titulo-formulario-horario" className="text-xl font-bold mb-4">{editingId ? 'Editar Horario' : 'Nuevo Horario'}</h2>
                            <form onSubmit={handleSubmit} className="space-y-4">
                                <div><label className="block text-sm font-medium text-zinc-300 mb-1">Disciplina</label>
                                    <select value={formData.disciplina_id} onChange={e => setFormData({ ...formData, disciplina_id: parseInt(e.target.value) })} required className="w-full border border-zinc-700 bg-zinc-800 text-zinc-100 rounded px-3 py-2 text-base sm:text-sm">
                                        <option value="">Seleccionar...</option>
                                        {disciplinas.filter(d => d.activo !== false).map(d => <option key={d.id} value={d.id}>{d.nombre}</option>)}
                                    </select></div>
                                <div><label className="block text-sm font-medium text-zinc-300 mb-1">Día</label>
                                    <select value={formData.dia_semana} onChange={e => setFormData({ ...formData, dia_semana: parseInt(e.target.value) })} className="w-full border border-zinc-700 bg-zinc-800 text-zinc-100 rounded px-3 py-2 text-base sm:text-sm">
                                        {DIAS.map((d, i) => <option key={i} value={i}>{d}</option>)}
                                    </select></div>
                                <div className="grid grid-cols-2 gap-3">
                                    <div><label className="block text-sm font-medium text-zinc-300 mb-1">Desde</label>
                                        <input type="time" value={formData.hora_inicio} onChange={e => setFormData({ ...formData, hora_inicio: e.target.value })} className="w-full min-w-0 border border-zinc-700 bg-zinc-800 text-zinc-100 rounded px-3 py-2 text-base sm:text-sm" /></div>
                                    <div><label className="block text-sm font-medium text-zinc-300 mb-1">Hasta</label>
                                        <input type="time" value={formData.hora_fin} onChange={e => setFormData({ ...formData, hora_fin: e.target.value })} className="w-full min-w-0 border border-zinc-700 bg-zinc-800 text-zinc-100 rounded px-3 py-2 text-base sm:text-sm" /></div>
                                </div>
                                <div><label className="block text-sm font-medium text-zinc-300 mb-1">Cupo Máximo</label>
                                    <input type="number" value={esOpenBoxForm ? '' : formData.cupo_maximo}
                                        onChange={e => setFormData({ ...formData, cupo_maximo: parseInt(e.target.value) || 20 })}
                                        disabled={esOpenBoxForm}
                                        placeholder={esOpenBoxForm ? 'Sin cupo (acceso libre)' : ''}
                                        className="w-full border border-zinc-700 bg-zinc-800 text-zinc-100 rounded px-3 py-2 text-base sm:text-sm disabled:bg-zinc-800 disabled:text-zinc-400" />
                                    {esOpenBoxForm && (
                                        <p className="text-xs text-sky-400 mt-1">Acceso libre: esta disciplina no tiene cupo máximo.</p>
                                    )}
                                </div>
                                {/* Error de la API EN PANTALLA (antes `alert`): el detalle lo
                                    manda el backend (solapamiento, duplicado, cupo, etc.). */}
                                {errorForm && (
                                    <p role="alert" data-testid="horarios-error-formulario" className="rounded-lg border-l-4 border-red-500 bg-red-500/10 px-3 py-2 text-sm text-red-300">
                                        {errorForm}
                                    </p>
                                )}
                                <div className="flex gap-3 justify-end pt-2">
                                    <button type="button" onClick={() => setShowForm(false)} className="flex-1 sm:flex-none px-4 py-2 min-h-[44px] text-zinc-400 hover:bg-zinc-800 rounded">Cancelar</button>
                                    <button type="submit" disabled={guardar.isPending} className="flex-1 sm:flex-none px-4 py-2 min-h-[44px] bg-orange-500 text-white rounded hover:bg-orange-600 disabled:opacity-50">{editingId ? 'Guardar' : 'Crear'}</button>
                                </div>
                            </form>
                        </div>
                    </div>
                )}

                {/* Confirmación de borrado (antes `window.confirm`): el modal propio del
                    proyecto (`ModalBase`, el mismo del padrón) en la capa de
                    confirmaciones, para quedar por encima de cualquier otro modal. */}
                {horarioAEliminar && (
                    <ModalBase
                        onClose={() => setHorarioAEliminar(null)}
                        labelledBy="titulo-eliminar-horario"
                        capa={CLASES_CAPA.confirmacion}
                        testId="modal-eliminar-horario"
                        bloquearCierre={eliminar.isPending}
                        overlayClassName="p-4"
                        cardClassName="bg-zinc-900 rounded-xl border border-red-500/40 shadow-2xl w-full max-w-[95vw] sm:max-w-md p-5"
                    >
                        <h2 id="titulo-eliminar-horario" className="text-lg font-bold text-zinc-100">¿Eliminar este horario?</h2>
                        <p className="mt-2 text-sm text-zinc-300">
                            Se quitará {horarioAEliminar.nombre || 'la disciplina'}
                            {horarioAEliminar.horaKey ? ` del ${DIAS[horarioAEliminar.dia] || 'día'} ${horarioAEliminar.horaKey}` : ''}
                            {' '}de los horarios del box.
                        </p>
                        <div className="mt-5 flex gap-3">
                            <button
                                type="button"
                                onClick={() => setHorarioAEliminar(null)}
                                disabled={eliminar.isPending}
                                data-testid="cancelar-eliminar-horario"
                                className="flex-1 px-4 py-2 min-h-[44px] border border-zinc-700 text-zinc-300 rounded-lg hover:bg-zinc-800/50 transition-colors font-medium disabled:opacity-50"
                            >
                                Cancelar
                            </button>
                            <button
                                type="button"
                                onClick={confirmarEliminar}
                                disabled={eliminar.isPending}
                                data-testid="confirmar-eliminar-horario"
                                className="flex-1 px-4 py-2 min-h-[44px] bg-red-600 hover:bg-red-700 text-white rounded-lg transition-colors font-semibold disabled:opacity-50"
                            >
                                {eliminar.isPending ? 'Eliminando...' : 'Eliminar'}
                            </button>
                        </div>
                    </ModalBase>
                )}
            </div>
        </Layout>
    );
}