/**
 * Tabla de ESCRITORIO (>=768px) del chip "Vencidos" de Fidelización.
 *
 * POR QUÉ ES UN COMPONENTE APARTE: la pantalla `Fidelizacion.jsx` tiene UNA sola tabla
 * (la del churn, con sus 7 columnas) y un guard de fuente lo exige. Esta tabla es la rama
 * de vencidos: mismas filas que la lista de `useVencidos` (plan vencido, "Vencido hace N
 * días", última asistencia y la marca "Considerar beneficio"), sin tocar la de siempre.
 *
 * Tocar el nombre abre el MISMO modal de correo del panel (`ModalEnviarCorreo`, vía
 * `onEnviarCorreo`); el botón "Dar beneficio" abre el panel de beneficios de siempre.
 * Los textos salen de `utils/fidelizacionVencidos.js` (una sola definición para móvil,
 * escritorio y los scripts de test). En >=768px el mouse existe, así que los `title=`
 * explicativos son válidos (la vista móvil no los usa).
 */
import React from 'react';
import { Mail, Gift } from 'lucide-react';
import {
    MARCA_CONSIDERAR_BENEFICIO, TEXTO_VACIO_VENCIDOS,
    mostrarMarcaBeneficio, textoDiasVencido, textoUltimaAsistencia,
} from '../utils/fidelizacionVencidos';
// Margen superior de la lista (scroll-margin-top): el mismo que la tabla del churn, para
// que el encabezado del Layout no tape el inicio cuando la pantalla baja sola al entrar
// con `?filtro=vencidos`. El `refLista` lo pone `Fidelizacion.jsx` (su ref de la lista de
// escritorio; el scroll de una sola vez lo hace el hook de la pantalla).
import { MARGEN_LISTA_PX } from '../utils/scrollAlFiltro';

const FidelizacionVencidosTabla = ({
    alumnos, onEnviarCorreo, onDarBeneficio, refLista = null,
}) => (
    <div data-testid="panel-vencidos-escritorio"
        ref={refLista}
        style={{ scrollMarginTop: MARGEN_LISTA_PX }}
        className="hidden md:block bg-zinc-900 rounded-lg shadow overflow-hidden">
        <div className="px-6 py-4 border-b border-zinc-800">
            <h2 className="text-lg font-bold text-zinc-100">
                Alumnos con plan vencido ({alumnos.length})
            </h2>
            <p className="mt-0.5 text-[11px] text-zinc-500">
                Toca un alumno para enviarle el correo de recuperación.
            </p>
        </div>
        <div className="overflow-x-auto">
            <table className="w-full">
                <thead className="bg-amber-800 text-white">
                    <tr>
                        <th className="px-6 py-3 text-left text-sm font-medium">Alumno</th>
                        <th className="px-6 py-3 text-left text-sm font-medium">Plan vencido</th>
                        <th className="px-6 py-3 text-left text-sm font-medium">Vencimiento</th>
                        <th className="px-6 py-3 text-left text-sm font-medium">Última asistencia</th>
                        <th className="px-6 py-3 text-left text-sm font-medium">Acción</th>
                    </tr>
                </thead>
                <tbody className="divide-y divide-zinc-800">
                    {alumnos.length === 0 && (
                        <tr>
                            <td colSpan={5} className="px-6 py-8 text-center text-sm text-zinc-500">
                                {TEXTO_VACIO_VENCIDOS}
                            </td>
                        </tr>
                    )}
                    {alumnos.map((v, idx) => (
                        <tr key={v.usuario_id}
                            data-testid={`fila-vencido-${v.usuario_id}`}
                            className={idx % 2 === 0 ? 'bg-zinc-900' : 'bg-zinc-800/50'}>
                            <td className="px-6 py-4">
                                <button
                                    type="button"
                                    onClick={() => onEnviarCorreo(v)}
                                    title="Elegir plantilla y ver el correo exacto antes de mandarlo"
                                    aria-label={`Enviar correo de recuperación a ${v.alumno_nombre || `alumno #${v.usuario_id}`}`}
                                    data-testid={`alumno-vencido-${v.usuario_id}`}
                                    className="text-sm font-bold text-zinc-100 hover:text-orange-300 underline decoration-dotted"
                                >
                                    {v.alumno_nombre || `Alumno #${v.usuario_id}`}
                                </button>
                                <p className="text-xs text-zinc-500">
                                    #{v.usuario_id}{v.alumno_correo ? ` · ${v.alumno_correo}` : ''}
                                </p>
                                {mostrarMarcaBeneficio(v) && (
                                    <p className="mt-1 text-[11px] font-semibold text-amber-300"
                                        data-testid={`vencido-beneficio-${v.usuario_id}`}>
                                        {MARCA_CONSIDERAR_BENEFICIO}
                                    </p>
                                )}
                            </td>
                            <td className="px-6 py-4 text-sm text-zinc-300"
                                data-testid={`vencido-plan-${v.usuario_id}`}>
                                {v.plan_vencido || '—'}
                            </td>
                            <td className="px-6 py-4 text-sm font-semibold text-orange-300"
                                data-testid={`vencido-dias-${v.usuario_id}`}>
                                {textoDiasVencido(v.dias_vencido)}
                            </td>
                            <td className="px-6 py-4 text-sm text-zinc-400"
                                data-testid={`vencido-asistencia-${v.usuario_id}`}>
                                {textoUltimaAsistencia(v)}
                            </td>
                            <td className="px-6 py-4">
                                <div className="flex flex-wrap gap-2">
                                    <button
                                        type="button"
                                        onClick={() => onEnviarCorreo(v)}
                                        title="Elegir plantilla y ver el correo exacto antes de mandarlo"
                                        data-testid={`enviar-correo-vencido-${v.usuario_id}`}
                                        className="inline-flex items-center gap-1 px-3 py-1.5 bg-blue-600 text-white rounded-lg text-xs font-bold hover:bg-blue-700"
                                    >
                                        <Mail className="h-3.5 w-3.5" /> Enviar correo
                                    </button>
                                    <button
                                        type="button"
                                        onClick={() => onDarBeneficio(v)}
                                        title="Regalar clases o un descuento (y avisarle por correo si quieres)"
                                        data-testid={`dar-beneficio-vencido-${v.usuario_id}`}
                                        className="inline-flex items-center gap-1 px-3 py-1.5 bg-emerald-600 text-white rounded-lg text-xs font-bold hover:bg-emerald-700"
                                    >
                                        <Gift className="h-3.5 w-3.5" /> Dar beneficio
                                    </button>
                                </div>
                            </td>
                        </tr>
                    ))}
                </tbody>
            </table>
        </div>
    </div>
);

export default FidelizacionVencidosTabla;
