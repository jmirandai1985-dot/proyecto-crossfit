/**
 * Rutas del panel del alumno que se pueden abrir SIN plan vigente.
 *
 * Vive acá (JS puro, sin React) por dos motivos:
 *   1. `components/GuardaPlanAlumno` sólo puede exportar el componente (fast refresh);
 *   2. `scripts/test-menu.mjs` puede validar la lista con Node, sin navegador.
 *
 * El alumno sin plan vigente tiene que poder COMPRAR/RENOVAR (solicitar-plan), ver el
 * resultado del pago y entrar a sus Ajustes (sus datos y cerrar sesión). Todo lo demás
 * del panel exige un plan que dé acceso HOY.
 */
export const RUTAS_SIN_PLAN = [
    '/alumno/solicitar-plan',
    '/alumno/pago/resultado',
    '/alumno/ajustes',
];

/** ¿Esta ruta se puede abrir sin plan vigente? (`/alumno/ajustes/algo` también). */
export const rutaPermitidaSinPlan = (pathname) =>
    RUTAS_SIN_PLAN.some(
        (ruta) => pathname === ruta || String(pathname).startsWith(`${ruta}/`));
