/**
 * Scroll inicial hasta la LISTA de Fidelización cuando se entra con un filtro en la URL.
 *
 * POR QUÉ EXISTE: los enlaces al panel (`/admin/fidelizacion?filtro=vencidos`,
 * `?filtro=plan_urgente`, `?filtro=critico`, ... y `?arquetipo=CODIGO`) abrían la pantalla
 * arriba del todo: primero las tarjetas y la segmentación, y la lista filtrada quedaba más
 * abajo, fuera de la vista. El admin tenía que scrollear para ver lo que el enlace prometía.
 *
 * Reglas (una sola definición para la pantalla, el hook y el script de test):
 *   · sólo si la URL YA traía `?filtro=` o `?arquetipo=` al ENTRAR (se lee una vez, al
 *     montar: cambiar filtros dentro de la pantalla no vuelve a scrollear);
 *   · una sola vez (`useRef` como guard, ver `hooks/useScrollUnaVezAlFiltro`);
 *   · con `prefers-reduced-motion: reduce` el salto es instantáneo ('auto'), no suave.
 */

/** Parámetros de la URL que significan "la pantalla abre con un filtro puesto". */
export const PARAMS_FILTRO = ['filtro', 'arquetipo'];

/**
 * Margen superior (px) de la lista, para que el encabezado del Layout no tape su inicio.
 * Se aplica como `scroll-margin-top` en los dos contenedores de la lista (móvil y escritorio).
 */
export const MARGEN_LISTA_PX = 16;

/**
 * ¿La URL (query string o `URLSearchParams` ya armado) trae un filtro puesto? Es `true`
 * con cualquiera de los filtros del panel (`vencidos`, `plan_urgente`, `critico`, `alto`,
 * `total`, `riesgo_activos`, `sin_actividad`) y con `arquetipo`. Un valor vacío o sólo
 * espacios no cuenta; el resto de los params (`?tab=beneficios`, `?alumno_id=`) tampoco.
 */
export function hayFiltroEnUrl(search) {
    const params = new URLSearchParams(search || '');
    return PARAMS_FILTRO.some((clave) => String(params.get(clave) || '').trim() !== '');
}

/**
 * `behavior` del `scrollIntoView`: 'auto' (salto instantáneo) si el usuario pidió menos
 * movimiento, 'smooth' en el resto. Mismo chequeo que `components/CarruselMarketing.jsx`.
 */
export function comportamientoScroll() {
    const reducido = typeof window !== 'undefined'
        && typeof window.matchMedia === 'function'
        && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    return reducido ? 'auto' : 'smooth';
}
