import React, { useMemo, useState } from 'react';
import { useDisciplinas } from '../../hooks/queries';
import {
    ETIQUETA_REQUIERE_CERTIFICADO, NOTA_OTROS_PLANES, TABS_SELECTOR_PLANES,
    agruparPlanesSelector, cuadroClasesPlan, tabInicialSelectorPlanes,
    textoSubtituloPlan,
} from '../../utils/planes';

const fmtCLP = (valor) => {
    const numero = Number(valor);
    if (!Number.isFinite(numero)) return '—';
    return `$${Math.round(numero).toLocaleString('es-CL')}`;
};

/**
 * Selector compartido de planes en tarjetas (SolicitarPlan y ficha del admin).
 *
 * - Pestañas: Femeninos / Masculinos / Otros planes (control segmentado; la
 *   activa va naranja con texto oscuro). Pestaña inicial: sexo del alumno; sin
 *   dato (o en la ficha del admin) Femeninos.
 * - Una tarjeta por plan mensual: recuadro de clases (~52 px), nombre, línea
 *   secundaria y, a la derecha, los periodos (1 mes + extendidos activos).
 * - `precios` es el mapa `descuento.precios` del alumno; sin él (admin) todo
 *   queda a precio de lista. El ahorro se calcula con los precios FINALES.
 * - Los nombres de disciplina salen del hook `useDisciplinas` (mismo endpoint
 *   que ya usa el admin); si el plan no trae `disciplina_nombre`, se cruza por
 *   `disciplina_id` y si no aparece queda "Disciplina #id".
 */
const SelectorPlanes = ({
    planes = [],
    contexto = 'alumno',
    generoAlumno = null,
    seleccionado = null,
    onSeleccionar,
    precios = null,
    deshabilitado = false,
    dataTestId = 'selector-planes',
}) => {
    const disciplinasQ = useDisciplinas();
    const disciplinas = Array.isArray(disciplinasQ.data) ? disciplinasQ.data : [];
    const tabInicial = tabInicialSelectorPlanes(
        contexto === 'admin' ? null : generoAlumno);
    const [tabElegida, setTabElegida] = useState(null);
    const tab = tabElegida || tabInicial;
    const grupos = useMemo(
        () => agruparPlanesSelector(planes, { precios }),
        [planes, precios],
    );

    const esOpcionElegida = (opcion) => seleccionado !== null
        && seleccionado !== undefined
        && String(opcion.planId) === String(seleccionado);
    const tarjetaElegida = (tarjeta) => tarjeta.periodos.some(esOpcionElegida);

    const renderTarjeta = (tarjeta) => {
        const cuadro = cuadroClasesPlan(tarjeta.plan);
        const subtitulo = textoSubtituloPlan(tarjeta.plan, { disciplinas });
        const elegida = tarjetaElegida(tarjeta);
        return (
            <div
                key={tarjeta.id}
                data-testid={`tarjeta-plan-${tarjeta.id}`}
                className={`flex flex-wrap items-center gap-3 rounded-xl border bg-zinc-900 p-3 transition-colors ${elegida ? 'border-orange-500' : 'border-zinc-800'}`}
            >
                <div className="flex min-w-0 flex-1 items-center gap-3">
                    <div className="flex h-[52px] w-[52px] shrink-0 flex-col items-center justify-center rounded-xl border border-orange-500/60 bg-zinc-950 leading-none">
                        <span className="text-base font-bold text-orange-400">{cuadro.principal}</span>
                        <span className="mt-0.5 text-[10px] text-zinc-400">{cuadro.secundario}</span>
                    </div>
                    <div className="min-w-0">
                        <p className="truncate text-sm font-bold text-zinc-100">{tarjeta.nombre}</p>
                        <p className="truncate text-xs text-zinc-400">{subtitulo}</p>
                    </div>
                </div>
                <div className="flex w-full flex-wrap gap-2 sm:w-auto sm:justify-end">
                    {tarjeta.periodos.map((opcion) => {
                        const elegido = esOpcionElegida(opcion);
                        return (
                            <button
                                key={opcion.clave}
                                type="button"
                                disabled={deshabilitado}
                                aria-pressed={elegido}
                                onClick={() => { if (!deshabilitado && onSeleccionar) onSeleccionar(opcion); }}
                                data-testid={`periodo-plan-${opcion.planId}`}
                                className={`min-w-[88px] rounded-lg border px-2.5 py-1.5 text-left transition-colors ${elegido
                                    ? 'border-orange-500 bg-orange-500 text-zinc-950'
                                    : 'border-zinc-700 bg-zinc-950/60 text-zinc-200 hover:border-zinc-500'} ${deshabilitado ? 'cursor-not-allowed opacity-50' : ''}`}
                            >
                                <span className={`block text-[11px] font-semibold ${elegido ? 'text-zinc-900' : 'text-zinc-400'}`}>
                                    {opcion.etiquetaPeriodo}
                                </span>
                                {opcion.tieneDescuento && (
                                    <span
                                        data-testid={`precio-lista-${opcion.planId}`}
                                        className={`block text-[10px] line-through ${elegido ? 'text-zinc-800' : 'text-zinc-500'}`}
                                    >
                                        {fmtCLP(opcion.precioLista)}
                                    </span>
                                )}
                                <span
                                    data-testid={`precio-plan-${opcion.planId}`}
                                    className={`block text-sm font-bold ${elegido ? 'text-zinc-950' : 'text-orange-400'}`}
                                >
                                    {fmtCLP(opcion.precioFinal)}
                                </span>
                                <span className={`block text-[11px] ${elegido ? 'text-zinc-900' : 'text-zinc-500'}`}>
                                    {opcion.clasesTexto}
                                </span>
                                {opcion.ahorro > 0 && (
                                    <span
                                        data-testid={`ahorro-plan-${opcion.planId}`}
                                        className={`block text-[10px] font-semibold ${elegido ? 'text-zinc-950' : 'text-green-400'}`}
                                    >
                                        {`Ahorras ${fmtCLP(opcion.ahorro)}`}
                                    </span>
                                )}
                            </button>
                        );
                    })}
                </div>
            </div>
        );
    };

    const seccionesGenero = tab === 'otros' ? [] : [
        {
            clave: 'regulares',
            titulo: contexto === 'admin' ? 'Planes' : 'PLANES REGULARES',
            etiqueta: null,
            tarjetas: grupos[tab]?.regulares || [],
        },
        {
            clave: 'estudiantes',
            titulo: contexto === 'admin' ? 'Estudiantes' : 'PLANES PARA ESTUDIANTES',
            etiqueta: contexto === 'admin' ? ETIQUETA_REQUIERE_CERTIFICADO : null,
            tarjetas: grupos[tab]?.estudiantes || [],
        },
    ];
    const hayGenero = seccionesGenero.some((s) => s.tarjetas.length > 0);
    const hayOtros = (grupos.otros || []).length > 0;

    return (
        <div className="space-y-3" data-testid={dataTestId}>
            <div
                role="tablist"
                aria-label="Filtrar planes por categoría"
                className="inline-flex max-w-full flex-wrap gap-1 rounded-xl border border-zinc-800 bg-zinc-900 p-1"
            >
                {TABS_SELECTOR_PLANES.map((t) => {
                    const activa = tab === t.id;
                    return (
                        <button
                            key={t.id}
                            type="button"
                            role="tab"
                            aria-selected={activa}
                            data-testid={`tab-planes-${t.id}`}
                            onClick={() => setTabElegida(t.id)}
                            className={`rounded-lg px-3 py-1.5 text-sm font-semibold transition-colors ${activa
                                ? 'bg-orange-500 text-zinc-950'
                                : 'text-zinc-400 hover:text-zinc-200'}`}
                        >
                            {t.etiqueta}
                        </button>
                    );
                })}
            </div>

            {tab === 'otros' ? (
                <section data-testid="seccion-otros-planes">
                    <h3 className="mb-1.5 text-xs font-bold tracking-wide text-zinc-400">Por disciplina</h3>
                    {hayOtros ? (
                        <div className="space-y-2">{grupos.otros.map(renderTarjeta)}</div>
                    ) : (
                        <p className="py-6 text-center text-sm text-zinc-500">
                            No hay planes disponibles en esta categoría.
                        </p>
                    )}
                    <p className="mt-2 text-[11px] text-zinc-500">{NOTA_OTROS_PLANES}</p>
                </section>
            ) : (
                seccionesGenero.map((seccion) => seccion.tarjetas.length > 0 && (
                    <section key={seccion.clave} data-testid={`seccion-${seccion.clave}`}>
                        <div className="mb-1.5 flex flex-wrap items-baseline gap-2">
                            <h3 className="text-xs font-bold tracking-wide text-zinc-400">{seccion.titulo}</h3>
                            {seccion.etiqueta && (
                                <span className="text-[11px] text-zinc-500">{seccion.etiqueta}</span>
                            )}
                        </div>
                        <div className="space-y-2">{seccion.tarjetas.map(renderTarjeta)}</div>
                    </section>
                ))
            )}

            {tab !== 'otros' && !hayGenero && (
                <p className="py-6 text-center text-sm text-zinc-500">
                    No hay planes disponibles en esta categoría.
                </p>
            )}
        </div>
    );
};

export default SelectorPlanes;

