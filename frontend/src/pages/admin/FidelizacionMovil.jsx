import React, { useRef, useState } from 'react';
import { ChevronRight, Eye, Gift, Mail, UserRound } from 'lucide-react';
import { RiskBadge } from '../../components/kpis/RiskBadge';
import { ArquetipoBadge } from '../../components/kpis/ArquetipoBadge';
import {
    AYUDA_DAR_BENEFICIO, AYUDA_ENVIAR_CORREO,
    alternarTarjeta, estaAbierta, resumenCerrado, detalleAbierto,
} from '../../utils/fidelizacionMovil';
// Chip "Vencidos": sólo los textos y el resumen de la fila (la definición la calcula el
// backend); los mismos literales que usa la tabla de escritorio y el script de test.
import {
    MARCA_CONSIDERAR_BENEFICIO, TEXTO_VACIO_VENCIDOS, resumenVencido,
} from '../../utils/fidelizacionVencidos';
// Estilos de la tarjeta (reutiliza el lenguaje visual de las KPI del dashboard móvil).
// Va scopeado bajo `.ub-fid`, así que NO toca la tabla de escritorio (>=768px).
import './fidelizacionMovil.css';
// Scroll inicial hasta la lista cuando se entra con `?filtro=` / `?arquetipo=` en la URL.
// Acá va la versión MÓVIL (su propio ref y su propio guard); la de escritorio vive en
// `Fidelizacion.jsx`. La regla de "una sola vez" está en el hook.
import { useScrollUnaVezAlFiltro } from '../../hooks/useScrollUnaVezAlFiltro';
import { MARGEN_LISTA_PX } from '../../utils/scrollAlFiltro';

/**
 * Lista de alumnos de Fidelización como TARJETAS COMPACTAS con acordeón (móvil <768px).
 *
 * POR QUÉ EXISTE: la tabla de 7 columnas no entra en un teléfono (scroll horizontal) y
 * cada alumno ocupaba media pantalla; con cientos de alumnos en riesgo, el admin no
 * llegaba a ver a quién tenía que contactar. Acá la fila cerrada muestra sólo lo que
 * decide: nombre, riesgo (color + %) y una línea del motivo. Al tocar la fila se abre EN
 * EL LUGAR (sin navegar) el arquetipo, el motivo completo, la recomendación y los dos
 * botones de siempre.
 *
 * Sólo UNA tarjeta abierta a la vez: el id vive acá (no en cada tarjeta), así que abrir
 * otra cierra la anterior por construcción (`utils/fidelizacionMovil.alternarTarjeta`).
 *
 * Los modales NO se montan acá: se avisa por callback y los sigue abriendo
 * `pages/admin/Fidelizacion.jsx`, que es donde ya viven y donde está el único manejador
 * de cada acción (enviar correo, dar beneficio, ver recomendación, ver ficha). Así el
 * rediseño móvil no agrega una segunda copia de ninguna llamada al backend.
 *
 * La pantalla de ESCRITORIO (>=768px) no monta este componente: sigue con su tabla.
 */
/**
 * Clase de tinte de la tarjeta según el riesgo que ya trae el dato (CRITICO/ALTO/MEDIO).
 * Sólo elige el color de la luz radial (`fidelizacionMovil.css`): no decide nada del dato.
 */
const nivelClase = (nivel) => String(nivel || '').toLowerCase().replace(/[^a-z]/g, '') || 'sin-dato';

const FidelizacionMovil = ({
    alumnos, sugerencias, haySegmentacion = true,
    vencidos = false,
    // La pantalla avisa si se ENTRÓ con `?filtro=` / `?arquetipo=` en la URL (lo congela
    // al montar). Con eso la lista baja una sola vez hasta acá; sin filtro, no se mueve.
    scrollAlEntrar = false,
    onVerFicha, onVerRecomendacion, onEnviarCorreo, onDarBeneficio,
}) => {
    const [abierta, setAbierta] = useState(null);
    // Scroll inicial de la LISTA MÓVIL (su ref; el hook trae su propio guard de una vez).
    // `listo` exige filas: con la lista vacía no hay nada que mostrar más abajo.
    const listaRef = useRef(null);
    useScrollUnaVezAlFiltro(listaRef, {
        activo: scrollAlEntrar,
        listo: Boolean(alumnos?.length),
    });

    // ── Chip "Vencidos" (móvil) ───────────────────────────────────────────────
    // La tarjeta muestra el plan que venció, "Vencido hace N días", la última asistencia y
    // la marca de beneficio. Tocar la tarjeta abre el MISMO modal de correo del panel
    // (callback `onEnviarCorreo`); "Dar beneficio" vive en el pie, FUERA del botón (no se
    // anidan botones) y sigue abriendo el panel de beneficios de siempre.
    if (vencidos) {
        if (!alumnos?.length) {
            return (
                <p className="px-4 py-8 text-center text-sm text-zinc-500"
                    data-testid="fidelizacion-vencidos-vacia">
                    {TEXTO_VACIO_VENCIDOS}
                </p>
            );
        }
        return (
            <div className="ub-fid">
                <ul className="ub-fid-lista" data-testid="lista-vencidos-movil"
                    ref={listaRef} style={{ scrollMarginTop: MARGEN_LISTA_PX }}>
                    {alumnos.map((v) => {
                        const resumen = resumenVencido(v);
                        return (
                            <li key={v.usuario_id}
                                className="ub-fid-card ub-fid-card-vencido"
                                data-testid={`fila-vencido-movil-${v.usuario_id}`}>
                                <button
                                    type="button"
                                    onClick={() => onEnviarCorreo(v)}
                                    aria-label={`Enviar correo de recuperación a ${resumen.nombre}`}
                                    data-testid={`vencido-movil-${v.usuario_id}`}
                                    className="ub-fid-cabecera"
                                >
                                    <div className="ub-fid-titulo">
                                        <div className="ub-fid-badges">
                                            <span className="truncate text-sm font-bold text-zinc-100">
                                                {resumen.nombre}
                                            </span>
                                            {resumen.considerarBeneficio && (
                                                <span
                                                    className="shrink-0 rounded-full bg-amber-500/15 px-2 py-0.5 text-[10.5px] font-semibold text-amber-300"
                                                    data-testid={`vencido-beneficio-movil-${v.usuario_id}`}>
                                                    {MARCA_CONSIDERAR_BENEFICIO}
                                                </span>
                                            )}
                                        </div>
                                        <p className="mt-1 truncate text-xs text-zinc-300"
                                            data-testid={`vencido-plan-movil-${v.usuario_id}`}>
                                            {resumen.plan}
                                        </p>
                                        <p className="mt-0.5 text-xs font-semibold text-orange-300"
                                            data-testid={`vencido-dias-movil-${v.usuario_id}`}>
                                            {resumen.vencimiento}
                                        </p>
                                        <p className="mt-0.5 truncate text-[11px] text-zinc-500"
                                            data-testid={`vencido-asistencia-movil-${v.usuario_id}`}>
                                            {resumen.ultimaAsistencia}
                                        </p>
                                    </div>
                                    <Mail className="ub-fid-chevron h-4 w-4 shrink-0 text-zinc-500" />
                                </button>
                                <div className="ub-fid-pie">
                                    <button
                                        type="button"
                                        onClick={() => onDarBeneficio(v)}
                                        data-testid={`dar-beneficio-vencido-movil-${v.usuario_id}`}
                                        className="inline-flex items-center gap-1 rounded-lg bg-emerald-600 px-3 py-1.5 text-xs font-bold text-white hover:bg-emerald-700"
                                    >
                                        <Gift className="h-3.5 w-3.5" /> Dar beneficio
                                    </button>
                                    <span className="text-[10.5px] leading-snug text-zinc-400">
                                        {AYUDA_DAR_BENEFICIO}
                                    </span>
                                </div>
                            </li>
                        );
                    })}
                </ul>
            </div>
        );
    }

    if (!alumnos?.length) {
        return (
            <p className="px-4 py-8 text-center text-sm text-zinc-500"
                data-testid="fidelizacion-movil-vacia">
                No hay alumnos que cumplan este filtro.
            </p>
        );
    }

    return (
        <div className="ub-fid">
        <ul className="ub-fid-lista" data-testid="lista-fidelizacion-movil"
            ref={listaRef} style={{ scrollMarginTop: MARGEN_LISTA_PX }}>
            {alumnos.map((p) => {
                const cerrado = resumenCerrado(p);
                const abierto = estaAbierta(abierta, p.usuario_id);
                const detalle = detalleAbierto(p, sugerencias?.[String(p.usuario_id)]);
                return (
                    <li key={p.usuario_id}
                        className={`ub-fid-card fila-alumno riesgo-${nivelClase(cerrado.riesgo_nivel)}`}
                        data-abierta={abierto}
                        data-testid={`fila-alumno-${p.usuario_id}`}>
                        {/* Fila CERRADA. Es un <button> (no un div con onClick) para que
                            el teclado y los lectores de pantalla vean el acordeón: el
                            panel de abajo queda FUERA del botón (no se anidan botones). */}
                        <button
                            type="button"
                            onClick={() => setAbierta((prev) => alternarTarjeta(prev, p.usuario_id))}
                            aria-expanded={abierto}
                            aria-controls={`ficha-movil-${p.usuario_id}`}
                            data-testid={`tarjeta-movil-${p.usuario_id}`}
                            className="ub-fid-cabecera"
                        >
                            <div className="ub-fid-titulo">
                                <div className="ub-fid-badges">
                                    <span className="truncate text-sm font-bold text-zinc-100">
                                        {cerrado.nombre}
                                    </span>
                                    <RiskBadge nivel={cerrado.riesgo_nivel} />
                                    <span className="shrink-0 text-xs font-semibold text-zinc-400">
                                        {cerrado.probabilidad}
                                    </span>
                                </div>
                                <p className="mt-1 truncate text-xs text-zinc-400"
                                    data-testid={`motivo-cerrado-${p.usuario_id}`}>
                                    {cerrado.motivoCorto}
                                </p>
                            </div>
                            <ChevronRight
                                className={`ub-fid-chevron h-4 w-4 shrink-0 text-zinc-500 transition-transform ${abierto ? 'rotate-90' : ''}`}
                            />
                        </button>
                        {/* PANEL (abierto). Va FUERA del <button>: adentro no se
                            pueden anidar los botones de acción. */}
                        {abierto && (
                            <div
                                id={`ficha-movil-${p.usuario_id}`}
                                data-testid={`detalle-movil-${p.usuario_id}`}
                                className="ub-fid-panel"
                            >
                                <div className="flex flex-wrap items-center gap-2">
                                    {haySegmentacion
                                        ? <ArquetipoBadge arquetipo={detalle.arquetipo} enPrueba={Boolean(detalle.enPrueba)} />
                                        : <span className="text-xs text-zinc-500">—</span>}
                                    <span className="rounded-full bg-zinc-800 px-2 py-0.5 text-[11px] text-zinc-300">
                                        {detalle.gestion}
                                    </span>
                                    <button
                                        type="button"
                                        onClick={() => onVerFicha(p.usuario_id)}
                                        data-testid={`ver-ficha-movil-${p.usuario_id}`}
                                        className="inline-flex items-center gap-1 text-[11px] text-zinc-300 underline decoration-dotted hover:text-orange-300"
                                    >
                                        <UserRound className="h-3 w-3" /> Ver ficha
                                    </button>
                                </div>
                                <div>
                                    <p className="text-[10px] font-semibold uppercase tracking-wide text-zinc-500">Motivo</p>
                                    <p className="text-xs leading-snug text-zinc-300"
                                        data-testid={`motivo-abierto-${p.usuario_id}`}>
                                        {detalle.motivo}
                                    </p>
                                </div>
                                <div className="border-l-2 border-orange-500 pl-2">
                                    <div className="flex items-start justify-between gap-2">
                                        <span className="text-[10px] font-semibold uppercase tracking-wide text-orange-300">
                                            {detalle.recomendacion.encabezado}
                                        </span>
                                        <button
                                            type="button"
                                            onClick={() => onVerRecomendacion(p)}
                                            aria-label={`Ver el detalle para ${cerrado.nombre}`}
                                            data-testid={`ver-recomendacion-movil-${p.usuario_id}`}
                                            className="shrink-0 rounded p-0.5 text-zinc-400 hover:bg-zinc-700/60 hover:text-orange-400"
                                        >
                                            <Eye className="h-3.5 w-3.5" />
                                        </button>
                                    </div>
                                    <p className="text-xs leading-snug text-zinc-300"
                                        data-testid={`recomendacion-movil-${p.usuario_id}`}>
                                        {detalle.recomendacion.principal}
                                    </p>
                                    {detalle.recomendacion.motivo && (
                                        <p className="text-[11px] leading-snug text-zinc-500">
                                            {detalle.recomendacion.motivo}
                                        </p>
                                    )}
                                </div>
                                {/* A5.3: cada acción con su explicación SIEMPRE visible. En un
                                    teléfono no hay hover, así que lo que antes vivía en el
                                    `title=` (y no se leía nunca) ahora va como texto debajo
                                    del botón; la copia sale del util para no repetirla. El
                                    contenedor (y su `flex-wrap`) queda igual que antes. */}
                                <div className="flex flex-wrap gap-2">
                                    <div className="flex min-w-0 flex-1 basis-[140px] flex-col items-start gap-1">
                                        <button
                                            type="button"
                                            onClick={() => onEnviarCorreo(p)}
                                            data-testid={`enviar-correo-movil-${p.usuario_id}`}
                                            className="inline-flex items-center gap-1 rounded-lg bg-blue-600 px-3 py-1.5 text-xs font-bold text-white hover:bg-blue-700"
                                        >
                                            <Mail className="h-3.5 w-3.5" /> Enviar correo
                                        </button>
                                        <span className="text-[10.5px] leading-snug text-zinc-400"
                                            data-testid={`ayuda-enviar-correo-movil-${p.usuario_id}`}>
                                            {AYUDA_ENVIAR_CORREO}
                                        </span>
                                    </div>
                                    <div className="flex min-w-0 flex-1 basis-[140px] flex-col items-start gap-1">
                                        <button
                                            type="button"
                                            onClick={() => onDarBeneficio(p)}
                                            data-testid={`dar-beneficio-movil-${p.usuario_id}`}
                                            className="inline-flex items-center gap-1 rounded-lg bg-emerald-600 px-3 py-1.5 text-xs font-bold text-white hover:bg-emerald-700"
                                        >
                                            <Gift className="h-3.5 w-3.5" /> Dar beneficio
                                        </button>
                                        <span className="text-[10.5px] leading-snug text-zinc-400"
                                            data-testid={`ayuda-dar-beneficio-movil-${p.usuario_id}`}>
                                            {AYUDA_DAR_BENEFICIO}
                                        </span>
                                    </div>
                                </div>
                            </div>
                        )}
                    </li>
                );
            })}
        </ul>
        </div>
    );
};

export default FidelizacionMovil;
