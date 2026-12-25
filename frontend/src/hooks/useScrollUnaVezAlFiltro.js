/**
 * useScrollUnaVezAlFiltro — baja UNA sola vez hasta la lista de Fidelización cuando la
 * pantalla entra con un filtro en la URL (`?filtro=vencidos`, `?filtro=plan_urgente`,
 * `?arquetipo=...`).
 *
 * Uso (cada vista pone su propio ref y tiene su propio guard):
 *   const listaRef = useRef(null);
 *   useScrollUnaVezAlFiltro(listaRef, { activo: scrollAlEntrar, listo: !loading });
 *   ...
 *   <div ref={listaRef} style={{ scrollMarginTop: MARGEN_LISTA_PX }}>
 *
 * `activo` lo congela la pantalla al montar (con `hayFiltroEnUrl`): así tocar un chip, una
 * tarjeta o "Limpiar filtros" NO vuelve a scrollear, y entrar sin filtro nunca scrollea.
 * `listo` espera a que la lista esté montada CON sus datos (las consultas cargan async).
 *
 * La vista que no se ve en el breakpoint actual (`md:hidden` en móvil, `hidden md:block` en
 * escritorio) no tiene caja en el DOM: ahí el hook NO gasta el guard y la otra vista hace su
 * propio scroll con su propio ref. La lógica pura (cuándo scrollear y con qué `behavior`)
 * vive en `utils/scrollAlFiltro.js`, cubierta por `scripts/test-fidelizacion-scroll-filtro.mjs`.
 */
import { useEffect, useRef } from 'react';
import { comportamientoScroll } from '../utils/scrollAlFiltro';

export function useScrollUnaVezAlFiltro(refLista, { activo = false, listo = false } = {}) {
    // Guard: el scroll ocurre UNA vez por pantalla, aunque el efecto se repita o los datos
    // se refresquen después (refetch, cambio de filtro, búsqueda).
    const yaHecho = useRef(false);

    useEffect(() => {
        if (!activo || !listo || yaHecho.current) return;
        const lista = refLista.current;
        // Sin caja = esta vista está oculta en el breakpoint actual (la otra se encarga).
        if (!lista || lista.getClientRects().length === 0) return;
        yaHecho.current = true;
        lista.scrollIntoView({ behavior: comportamientoScroll(), block: 'start' });
    }, [activo, listo, refLista]);
}

export default useScrollUnaVezAlFiltro;
