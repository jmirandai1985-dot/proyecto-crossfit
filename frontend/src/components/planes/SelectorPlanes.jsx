import React, { useMemo, useState } from 'react';
import { useDisciplinas } from '../../hooks/queries';
import {
    ETIQUETA_REQUIERE_CERTIFICADO, NOTA_OTROS_PLANES, TABS_SELECTOR_PLANES,
    agruparPlanesSelector, tabInicialSelectorPlanes, textoRecargaPlan,
    textoSubtituloPlan,
} from '../../utils/planes';

const fmtCLP = (valor) => {
    const numero = Number(valor);
    if (!Number.isFinite(numero)) return '—';
    return `$${Math.round(numero).toLocaleString('es-CL')}`;
};

// Mockup aprobado: Barlow / Barlow Condensed ya cargadas en index.html y el
// naranja de marca de la plataforma (#ff8c00). No se agregan fuentes nuevas.
const FUENTE_TITULO = "'Barlow Condensed', 'Roboto Condensed', 'Arial Narrow', sans-serif";
const FUENTE_CUERPO = "'Barlow', 'Roboto', system-ui, sans-serif";
const NARANJA = '#ff8c00';
const TEXTO_SOBRE_NARANJA = '#1a0f00';

/**
 * Selector compartido de planes en tarjetas (SolicitarPlan y ficha del admin).
 *
 * - Pestañas: Femeninos / Masculinos / Otros planes (la activa va naranja con
 *   texto oscuro). Pestaña inicial: sexo del alumno; sin dato (o en la ficha
 *   del admin) Femeninos.
 * - Una tarjeta por plan base: nombre en Barlow Condensed 700 naranja, línea
 *   secundaria y los chips de periodo (1 mes + extendidos activos y comerciales
 *   que existan). El orden y los textos salen de `utils/planes.js`.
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
        const subtitulo = textoSubtituloPlan(tarjeta.plan, { disciplinas });
        const elegida = tarjetaElegida(tarjeta);
        const opcionElegida = tarjeta.periodos.find(esOpcionElegida) || null;
        return (
            <div
                key={tarjeta.id}
                data-testid={`tarjeta-plan-${tarjeta.id}`}
                className={`rounded-[14px] border bg-zinc-900 p-[14px] transition-colors ${elegida ? 'border-[#ff8c00]' : 'border-zinc-800'}`}
            >
                <div className="min-w-0">
                    <p
                        className="truncate text-[24px] font-bold leading-none text-[#ff8c00]"
                        style={{ fontFamily: FUENTE_TITULO, fontWeight: 700, color: NARANJA }}
                    >
                        {tarjeta.nombre}
                    </p>
                    <p
                        className="mt-1 truncate text-[14px] text-zinc-300"
                        style={{ fontFamily: FUENTE_CUERPO }}
                    >
                        {subtitulo}
                    </p>
                </div>
                <div className="mt-[10px] flex gap-2">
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
                                style={elegido
                                    ? { backgroundColor: NARANJA, color: TEXTO_SOBRE_NARANJA, borderColor: NARANJA }
                                    : undefined}
                                className={`flex min-h-[54px] min-w-0 flex-1 flex-col items-center justify-center rounded-[10px] border px-1.5 py-1.5 text-center transition-colors ${elegido
                                    ? 'border-[#ff8c00] bg-[#ff8c00] text-[#1a0f00]'
                                    : 'border-zinc-700 bg-zinc-950/60 text-zinc-200 hover:border-zinc-500'} ${deshabilitado ? 'cursor-not-allowed opacity-50' : ''}`}
                            >
                                <span className={`block text-[11px] font-semibold leading-tight ${elegido ? 'text-[#1a0f00]' : 'text-zinc-400'}`}>
                                    {opcion.etiquetaPeriodo}
                                </span>
                                {opcion.tieneDescuento && (
                                    <span
                                        data-testid={`precio-lista-${opcion.planId}`}
                                        className={`block text-[10px] leading-tight line-through ${elegido ? 'text-[#1a0f00]/70' : 'text-zinc-500'}`}
                                    >
                                        {fmtCLP(opcion.precioLista)}
                                    </span>
                                )}
                                <span
                                    data-testid={`precio-plan-${opcion.planId}`}
                                    className={`block text-[13px] font-bold leading-tight ${elegido ? 'text-[#1a0f00]' : 'text-zinc-100'}`}
                                >
                                    {fmtCLP(opcion.precioFinal)}
                                </span>
                                <span className={`block text-[10px] leading-tight ${elegido ? 'text-[#1a0f00]/80' : 'text-zinc-400'}`}>
                                    {opcion.clasesTexto}
                                </span>
                                {opcion.ahorro > 0 && (
                                    <span
                                        data-testid={`ahorro-plan-${opcion.planId}`}
                                        className={`block text-[10px] font-semibold leading-tight ${elegido ? 'text-[#1a0f00]' : 'text-green-400'}`}
                                    >
                                        {`Ahorras ${fmtCLP(opcion.ahorro)}`}
                                    </span>
                                )}
                            </button>
                        );
                    })}
                </div>
                {opcionElegida && (
                    <p
                        className="mt-[10px] text-[12px] text-zinc-300"
                        data-testid={`texto-elegido-${tarjeta.id}`}
                        style={{ fontFamily: FUENTE_CUERPO }}
                    >
                        {textoRecargaPlan(opcionElegida)}
                    </p>
                )}
            </div>
        );
    };

    const seccionesGenero = tab === 'otros' ? [] : [
        {
            clave: 'regulares',
            titulo: 'Planes regulares',
            etiqueta: null,
            tarjetas: grupos[tab]?.regulares || [],
        },
        {
            clave: 'estudiantes',
            titulo: 'Planes para estudiantes',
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
                            style={activa
                                ? { backgroundColor: NARANJA, color: TEXTO_SOBRE_NARANJA }
                                : undefined}
                            className={`rounded-lg px-3 py-1.5 text-sm font-semibold transition-colors ${activa
                                ? 'bg-[#ff8c00] text-[#1a0f00]'
                                : 'text-zinc-400 hover:text-zinc-200'}`}
                        >
                            {t.etiqueta}
                        </button>
                    );
                })}
            </div>

            {tab === 'otros' ? (
                <section data-testid="seccion-otros-planes">
                    <h3 className="mb-1.5 text-[18px] font-semibold text-zinc-200">Otras disciplinas</h3>
                    {hayOtros ? (
                        <div className="space-y-[10px]">{grupos.otros.map(renderTarjeta)}</div>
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
                            <h3 className="text-[18px] font-semibold text-zinc-200">{seccion.titulo}</h3>
                            {seccion.etiqueta && (
                                <span className="text-[11px] text-zinc-500">{seccion.etiqueta}</span>
                            )}
                        </div>
                        <div className="space-y-[10px]">{seccion.tarjetas.map(renderTarjeta)}</div>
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

