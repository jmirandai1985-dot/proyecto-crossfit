// ─── FUENTE ÚNICA de menús por rol ──────────────────────────────────────────
// Cada ítem: { label, path, icon } donde `icon` es una CLAVE del registro de
// íconos (`config/menuIcons.jsx`). Los encabezados de sección usan
// { type: 'section', label } (no clickeables, sin ruta).
//
// Lo consumen: Layout.jsx (sidebar de los 3 roles) y, más adelante, la barra
// inferior del alumno. NO se duplican listas en ningún componente.
//
// Este módulo es JS PURO (sin JSX) a propósito: así los tests de rutas/roles
// (`scripts/test-menu.mjs`) lo pueden importar directamente con Node.

// Sub-pestañas del Dashboard del coach (dentro de /coach/dashboard?tab=...).
export const COACH_SUBTABS = [
    { key: 'resumen', label: 'Resumen', path: '/coach/dashboard?tab=resumen' },
    { key: 'clases', label: 'Clases', path: '/coach/dashboard?tab=clases' },
    // "Mis clases" es su PROPIA sub-pestaña (2026-11): antes era el paso 2 dentro de la
    // tarjeta Clases, pero en el flujo real el coach quiere lo que ya tomó sin pasar por
    // tomar/publicar. Mismo nivel que Clases, justo después, con su propio query.
    { key: 'mis-clases', label: 'Mis clases', path: '/coach/dashboard?tab=mis-clases' },
    { key: 'alumnos', label: 'Alumnos & RMs', path: '/coach/dashboard?tab=alumnos' },
    { key: 'asistencia', label: 'Asistencia', path: '/coach/dashboard?tab=asistencia' },
    // Historial (sólo lectura): el mes entero del mismo día que se marca en 'asistencia'. Va
    // pegado a esa pestaña porque es su "después": primero se marca, después se mira lo que
    // quedó (quién vino, quién no y el detalle de cada bloque).
    { key: 'historial', label: 'Historial', path: '/coach/dashboard?tab=historial' },
    { key: 'progreso', label: 'Progreso', path: '/coach/dashboard?tab=progreso' },
    // La sub-pestaña 'riesgo' se retiró del panel del coach (2026-11): la función de
    // fidelización sigue en la pantalla Fidelización del admin —no se tocó su backend
    // (`fidelizacion.py`)— y el coach ya no la ve acá.
];

// Menú completo por rol.
export const MENU_BY_ROL = {
    alumno: [
        { label: 'Inicio', path: '/alumno/dashboard', icon: 'home' },
        { label: 'Planes', path: '/alumno/solicitar-plan', icon: 'settings' },
        { label: 'Agendar Reserva', path: '/alumno/agendar-reserva', icon: 'calendarClock' },
        { label: 'Historial de Reservas', path: '/alumno/mis-reservas', icon: 'calendar' },
        { label: 'Pizarra de RMs', path: '/alumno/rms', icon: 'dumbbell' },
        { label: 'Evolución', path: '/alumno/evolucion', icon: 'home' },
        { label: 'Performance Hub', path: '/alumno/performance-hub', icon: 'dumbbell' },
        { label: 'Mi Progreso', path: '/alumno/mi-progreso', icon: 'chart' },
        { label: 'Bazar', path: '/alumno/bazar', icon: 'shoppingCart' },
        { label: 'Mis Pedidos', path: '/alumno/mis-pedidos', icon: 'calendar' },
        { label: 'Invita y Gana', path: '/alumno/invita-y-gana', icon: 'gift' },
        { label: 'Mi Historial', path: '/alumno/mi-historial', icon: 'chart' },
        { label: 'Ajustes', path: '/alumno/ajustes', icon: 'settings' },
    ],
    coach: [
        { label: 'Dashboard', path: '/coach/dashboard', icon: 'home' },
        // NO hay ítem "Gestión de Clases": era la configuración antigua y, al tocar una clase
        // en "Mis clases de hoy", el coach caía ahí y tardaba en cargar. Su vista semanal
        // (grilla Lun→Dom + filtro "Ver todas / Ver solo con WOD publicado") vive DENTRO del
        // Dashboard, en la sub-pestaña `?tab=clases` (`COACH_SUBTABS`, más abajo), y publicar
        // o editar un WOD abre el modal unificado en la MISMA pantalla.
        // La pantalla se retiró POR COMPLETO (menú, ruta y archivo `GestionClases.jsx`):
        // editar un WOD publicado es un modo del mismo `ModalPublicarWod` (`PUT /wods/{id}`),
        // la carga masiva por Excel y el aviso rápido del día son botones de la pestaña
        // Clases, y tomar/soltar/cubrir suplencia vive en `AccionesClaseCoach`.
        // Mesón del Bazar: entregar un pedido con el código de retiro del alumno
        // (mismo modal que el admin; sin listados ni montos).
        { label: 'Entregar pedido', path: '/coach/entregar-pedido', icon: 'qr' },
    ],
    administrador: [
        { label: 'Dashboard', path: '/admin/dashboard', icon: 'adminDashboard' },
        { label: 'Alumnos', path: '/admin/alumnos', icon: 'users' },
        // Pantalla unificada "Pendientes" (Tanda 4): solicitudes de plan, pedidos del
        // Bazar, registros de alumnos y premios de referidos en UNA sola pantalla con
        // cuatro pestañas (`?tab=`). `/admin/alumnos-pendientes` sigue existiendo como
        // redirect para no romper enlaces viejos, pero el menú apunta a la nueva.
        { label: 'Pendientes', path: '/admin/pendientes', icon: 'clock' },
        { label: 'Coaches', path: '/admin/coaches', icon: 'users' },
        { label: 'Gestión de Cupos', path: '/admin/supervision-clases', icon: 'eye' },
        { label: 'Asistencia', path: '/admin/asistencia', icon: 'squareCheck' },
        // Historial de Asistencia (sólo lectura): el mes entero del box. Va como pestaña
        // propia —igual que la sub-pestaña `?tab=historial` del coach—: en el teléfono,
        // apilado debajo de Asistencia quedaba al final de una pantalla larga.
        { label: 'Historial', path: '/admin/historial', icon: 'calendar' },
        { label: 'Mi QR', path: '/admin/mi-qr', icon: 'qrcode' },

        // ── CATÁLOGO ──
        { type: 'section', label: 'CATÁLOGO' },
        { label: 'Planes', path: '/admin/planes', icon: 'creditCard' },
        { label: 'Disciplinas', path: '/admin/disciplinas', icon: 'dumbbellLc' },
        // Grid semanal de horarios base por disciplina (swap de disciplina).
        { label: 'Horarios', path: '/admin/horarios', icon: 'calendarClock' },
        // Suspensiones de plan: supervisión (sólo lectura) de la suspensión
        // self-service del alumno. Va en CATÁLOGO junto a Planes/Disciplinas por
        // ser la vista que acompaña la gestión de membresías.
        { label: 'Suspensiones', path: '/admin/suspensiones', icon: 'calendar' },
        { label: 'Bazar', path: '/admin/bazar', icon: 'shoppingCart' },
        { label: 'Pedidos', path: '/admin/pedidos', icon: 'shoppingBag' },
        // Marketing: los avisos del carrusel "Novedades del box" del Inicio del
        // alumno (promociones, colaboraciones, avisos del box y eventos). Las
        // tarjetas de producto nuevo las genera el Bazar solo (días de anuncio).
        { label: 'Marketing', path: '/admin/marketing', icon: 'megaphone' },

        // ── ANÁLISIS ──
        { type: 'section', label: 'ANÁLISIS' },
        { label: 'Fidelización', path: '/admin/fidelizacion', icon: 'heart' },
        // `tag` = marca para el menú MÓVIL (<768px): la pantalla se ve mejor en PC.
        // No bloquea el acceso, solo avisa (y en ≥768px la barra lateral queda igual).
        { label: 'KPIs', path: '/admin/kpis', icon: 'trendingUp', tag: 'mejor en PC' },
        { label: 'Reportes', path: '/admin/reportes', icon: 'fileText', tag: 'mejor en PC' },

        // ── SISTEMA ──
        { type: 'section', label: 'SISTEMA' },
        { label: 'Notificaciones', path: '/admin/notificaciones', icon: 'bell' },
        { label: 'Configuración', path: '/admin/configuracion', icon: 'gear' },

        // ── MIGRACIÓN BOXMAGIC (TEMPORAL) ──
        // ⚠️ TEMPORAL, NO ES UNA SECCIÓN DEL PRODUCTO: son los 2 paneles de control
        // de la migración de los ~712 alumnos reales desde BoxMagic (diciembre 2026).
        // Una vez que la migración termine se borra COMPLETA: esta sección del menú,
        // las 2 rutas de App.jsx y los 2 componentes (`pages/admin/MigracionActivacion.jsx`
        // y `pages/admin/MigracionRecuperacion.jsx`). Por eso va al final y separada:
        // que se note que se va.
        { type: 'section', label: 'MIGRACIÓN (TEMPORAL)' },
        // Activación: en qué etapa del alta está cada alumno migrado
        // (`GET /api/v1/migracion-boxmagic/activacion`). Ícono: `squareCheck` (tilde),
        // el más cercano a "quedó activado".
        { label: 'Activación', path: '/admin/migracion/activacion', icon: 'squareCheck' },
        // Recuperación: los alumnos inactivos y la oferta que se les mandó
        // (`GET /api/v1/migracion-boxmagic/recuperacion`). El registro de íconos no
        // tiene uno de "reciclar/volver", así que se reusa `heart` — el mismo criterio
        // de "alumno que dejó de venir" que ya usa Fidelización.
        { label: 'Recuperación', path: '/admin/migracion/recuperacion', icon: 'heart' },
    ],
};

// Alias defensivo: 'admin' es la variante corta usada en algunos contextos.
MENU_BY_ROL.admin = MENU_BY_ROL.administrador;

// Ítems que SÍ ve un alumno sin plan vigente: Planes (comprar/renovar) y Ajustes
// (sus datos y la sesión). El resto del panel es para quien tiene un plan que DA
// ACCESO hoy — lo decide el backend en `GET /alumnos/me/acceso`.
const ITEMS_SIN_PLAN = new Set(['Planes', 'Ajustes']);

/**
 * ¿El alumno está SIN plan vigente? `true` sólo cuando el backend ya dijo que NO da
 * acceso hoy y NO es del plan "Prueba". Es la MISMA regla del menú y del guard de
 * rutas (`components/GuardaPlanAlumno`): una sola definición para los dos.
 * Sin dato (`undefined`) devuelve `false`: mientras carga no se restringe ni se
 * redirige (el menú ya arranca restringido por la rama de Prueba, ver abajo).
 */
export const esAlumnoSinPlan = ({ esPrueba, tienePlanVigente } = {}) =>
    esPrueba === false && tienePlanVigente === false;

// Devuelve el menú de un rol. Para el alumno hay dos recortes:
//   1. plan de Prueba → Clases (Inicio) + Planes. N-6 (fail-closed): mientras no se
//      confirme que NO es de prueba (`esPrueba === false`), el menú queda restringido;
//   2. sin plan vigente (`tienePlanVigente === false`, dato de `GET /me/acceso`) →
//      Planes + Ajustes.
export function getMenuItems(rol, { esPrueba, tienePlanVigente } = {}) {
    if (rol === 'alumno') {
        const items = MENU_BY_ROL.alumno;
        if (esPrueba !== false) {
            return items.filter((i) => i.label === 'Inicio' || i.label === 'Planes');
        }
        if (tienePlanVigente === false) {
            return items.filter((i) => ITEMS_SIN_PLAN.has(i.label));
        }
        return items;
    }
    return MENU_BY_ROL[rol] || [];
}
