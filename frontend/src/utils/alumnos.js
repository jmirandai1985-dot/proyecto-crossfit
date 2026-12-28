/**
 * alumnos — reglas PURAS del padrón de alumnos del box (FUENTE ÚNICA).
 *
 * Por qué existe: estas reglas vivían dentro de `pages/admin/Alumnos.jsx` (componente
 * de 690 líneas). El rediseño móvil del padrón (A5) monta una SEGUNDA vista sobre los
 * MISMOS datos, así que "¿la suscripción está vigente hoy?", "¿qué plan es?" y "¿qué
 * tramo está mostrando la tabla?" tienen que responder lo mismo en las dos. Acá se
 * copian TAL CUAL estaban (mismos textos, mismas clases y mismas fórmulas): el
 * escritorio no cambia de comportamiento, y el móvil no puede divergir.
 *
 * Todo es puro (sin React ni fetch), así que se valida sin navegador:
 * `node scripts/test-alumnos.mjs` (`npm run test:alumnos`).
 */
import { hoyChileStr, horaChileStr, toChileFechaStr } from './fecha.js';

/**
 * ¿La suscripción sigue vigente HOY? Se compara por DÍA CHILENO (el día de
 * vencimiento vale completo) y con el MISMO criterio que el backend
 * (`vigente_el_dia`): no depende de la hora del navegador ni de su zona.
 * Una fecha de vencimiento vacía nunca está vigente.
 */
export const suscripcionVigenteHoy = (fechaExpiracion) =>
    Boolean(fechaExpiracion) && toChileFechaStr(fechaExpiracion) >= hoyChileStr();

/**
 * De una lista de suscripciones, la que está VIGENTE con el vencimiento más
 * lejano (la que "manda" hoy), o `null` si ninguna lo está. Mismo criterio que
 * el listado del backend (`/alumnos?con_membresia`): vencimiento desc y la
 * primera vigente.
 */
export const suscripcionVigente = (lista = []) => {
    const vigentes = (lista || []).filter((s) => suscripcionVigenteHoy(s?.fecha_expiracion));
    if (vigentes.length === 0) return null;
    // Valor inicial explícito = la primera vigente: es el mismo acumulador que `reduce`
    // elegía de forma implícita, así no depende de que la lista venga con datos (el guard
    // de arriba ya devolvió `null` si no había ninguna).
    return vigentes.reduce((a, b) =>
        new Date(b.fecha_expiracion) > new Date(a.fecha_expiracion) ? b : a, vigentes[0]);
};

/**
 * La suscripción de UN alumno dentro de la lista de activas del box, o `null`.
 * Se busca por `usuario_id` (no por `id`, que es el de la suscripción).
 */
export const suscripcionDeAlumno = (lista = [], alumnoId) =>
    (lista || []).find((s) => s.usuario_id === alumnoId) || null;

const fechaExpiracionMs = (suscripcion) => {
    const t = new Date(suscripcion?.fecha_expiracion || 0).getTime();
    return Number.isFinite(t) ? t : 0;
};

/**
 * Elige UNA suscripción por alumno para las columnas "Plan activo" y "Vence"
 * del padrón, combinando las activas del box con las históricas (vencidas e
 * inactivas). Manda la de fecha_expiracion más reciente; en empate, la activa.
 * Así un alumno vencido muestra el nombre y la fecha de su ÚLTIMO plan (y un
 * alumno con plan vigente sigue mostrando el vigente). Devuelve una lista con
 * una sola entrada por alumno; `suscripcionDeAlumno` la encuentra por usuario_id.
 */
export const suscripcionesParaMostrar = (activas = [], historicas = []) => {
    const porAlumno = new Map();
    // Solo planes que existieron de verdad: `activo`, `vencido` e `inactiva`.
    // `pendiente`, `rechazado` y `anulada` (migración 110) quedan fuera igual
    // que `rechazado`: no son un plan para las columnas "Plan activo"/"Vence".
    const estadosReales = new Set(['activo', 'vencido', 'inactiva']);
    for (const sus of [...(activas || []), ...(historicas || [])]) {
        if (!sus || sus.usuario_id === null || sus.usuario_id === undefined) continue;
        if (sus.estado && !estadosReales.has(sus.estado)) continue;
        const previa = porAlumno.get(sus.usuario_id);
        if (!previa) {
            porAlumno.set(sus.usuario_id, sus);
            continue;
        }
        const nuevaMs = fechaExpiracionMs(sus);
        const previaMs = fechaExpiracionMs(previa);
        if (nuevaMs > previaMs
            || (nuevaMs === previaMs && sus.estado === 'activo' && previa.estado !== 'activo')) {
            porAlumno.set(sus.usuario_id, sus);
        }
    }
    return [...porAlumno.values()];
};

/**
 * Nombre del plan de una suscripción. Si el plan no está en el catálogo (borrado,
 * inactivo o todavía sin cargar) se muestra el id en vez de un hueco vacío: es lo
 * que ya hacían la columna "Plan Activo" y el aviso del comprobante.
 */
export const nombrePlan = (planes = [], planId) => {
    const plan = (planes || []).find((p) => p.id === planId);
    return plan ? plan.nombre : `Plan ID ${planId}`;
};

/**
 * Fecha de vencimiento de la columna "Vence" del padrón: `DD-MM-AAAA` del día
 * de CHILE, o `-` cuando la fila no tiene plan/fecha. Las fechas "solas"
 * (`YYYY-MM-DD`) se anclan a mediodía UTC para que la zona horaria no las corra
 * un día (misma regla que `fmtFechaChile`).
 */
export const fechaVenceTexto = (fechaExpiracion) => {
    if (!fechaExpiracion) return '-';
    let d;
    if (fechaExpiracion instanceof Date) {
        d = fechaExpiracion;
    } else {
        const s = String(fechaExpiracion);
        d = s.length === 10 ? new Date(`${s}T12:00:00Z`) : new Date(fechaExpiracion);
    }
    if (isNaN(d.getTime())) return '-';
    const [anio, mes, dia] = toChileFechaStr(d).split('-');
    if (!anio || !mes || !dia) return '-';
    return `${dia}-${mes}-${anio}`;
};

/**
 * ¿Un plan del catálogo es ilimitado? Misma regla que el backend (`Plan`):
 * `es_ilimitado` o `creditos` NULL. Un plan ausente no es ilimitado.
 */
export const planEsIlimitado = (plan) => Boolean(
    plan && (plan.es_ilimitado === true || plan.creditos === null || plan.creditos === undefined)
);

/**
 * ¿La suscripción de la fila pertenece a un plan ilimitado? Manda el catálogo
 * de planes; si el plan no está en el catálogo se conserva la regla histórica
 * del padrón (cupo NULL = ilimitado).
 */
export const suscripcionEsIlimitada = (suscripcion, planes = []) => {
    if (!suscripcion) return false;
    const plan = (planes || []).find((p) => p.id === suscripcion.plan_id);
    if (plan) return planEsIlimitado(plan);
    return suscripcion.creditos_disponibles === null
        || suscripcion.creditos_disponibles === undefined;
};

/** Texto de la columna "Créditos" del padrón: "ilimitado", el número o "—". */
export const textoCreditos = (suscripcion, planes = []) => {
    if (!suscripcion) return '—';
    if (suscripcionEsIlimitada(suscripcion, planes)) return 'ilimitado';
    const cupo = suscripcion.creditos_disponibles;
    return cupo === null || cupo === undefined ? '—' : String(cupo);
};

/**
 * Clave del estado REAL del registro: `estado` es la fuente de verdad (el flag
 * `activo` es derivado y el backend garantiza que no se desincronicen). La usa la
 * vista móvil para elegir el tinte de la tarjeta, sin volver a decidir nada.
 */
export const estadoDe = (usuario) =>
    usuario?.estado || (usuario?.activo ? 'activo' : 'baja');

/**
 * Badge del estado: las clases son las que pinta el panel desde siempre y el texto
 * es el que ve el admin (`baja` se rotula "dado de baja": es la baja lógica, el
 * alumno sigue existiendo). Es la misma píldora en la tabla de escritorio y en las
 * tarjetas del teléfono.
 */
export const badgeEstado = (usuario) => {
    const est = estadoDe(usuario);
    // Baja DIFERIDA (migración 097): el alumno sigue `activo` y conserva el acceso
    // hasta su último día pagado. Se rotula "baja programada" (amarillo); la fecha
    // va al lado del badge (`fechaBajaProgramada`).
    if (est === 'activo' && usuario?.baja_programada_en) {
        return { texto: 'baja programada', clase: 'bg-amber-100 text-amber-800' };
    }
    return {
        texto: est === 'pendiente_activacion' ? 'pendiente'
            : est === 'baja' ? 'dado de baja'
                : est,
        clase: est === 'activo' ? 'bg-green-100 text-green-800'
            : est === 'pendiente_activacion' ? 'bg-amber-100 text-amber-800'
                : est === 'rechazado' ? 'bg-red-100 text-red-800'
                    : 'bg-zinc-700 text-zinc-300',
    };
};

/**
 * Badge de la columna Estado de la TABLA de escritorio del padrón.
 *
 * Diferencia con `badgeEstado` (que usan la vista móvil y los avisos de filtro):
 * si el alumno está `activo` pero tiene el PLAN VENCIDO (`plan_vencido`, la MISMA
 * bandera del chip "Vencidos" / filtro `plan=vencido`), se muestra "plan vencido"
 * con color de aviso en lugar de "activo". Las bajas siguen mostrando su badge y
 * una baja programada conserva la prioridad que ya tenía.
 */
export const badgeEstadoTabla = (usuario) => {
    const est = estadoDe(usuario);
    if (est === 'activo' && usuario?.plan_vencido && !usuario?.baja_programada_en) {
        return { texto: 'plan vencido', clase: 'bg-amber-100 text-amber-800' };
    }
    return badgeEstado(usuario);
};

/**
 * Fecha de la baja programada en `DD/MM/YYYY` (día de CHILE), o `''` si no hay.
 * La fila del padrón la muestra al lado del badge "baja programada".
 */
export const fechaBajaProgramada = (usuario) => {
    const iso = usuario?.baja_programada_en;
    if (!iso) return '';
    const [anio, mes, dia] = toChileFechaStr(iso).split('-');
    return `${dia}/${mes}/${anio}`;
};

// ── Invitación manual de prueba (columna "Correo" con el filtro En prueba) ────
// Dos correos posibles (los decide el backend con `estado_prueba`): recordatorio
// de la clase de prueba (`prueba_clase_manual`) o invitación a contratar plan
// (`prueba_plan_manual`). El padrón pide la vista previa al endpoint solo-admin
// `.../invitacion/vista-previa` (mismo armado que el envío real).
export const ETIQUETAS_INVITACION_PRUEBA = {
    prueba_clase_manual: 'Recordatorio de clase de prueba',
    prueba_plan_manual: 'Invitación a contratar plan',
};

export const etiquetaInvitacionPrueba = (tipo) =>
    ETIQUETAS_INVITACION_PRUEBA[tipo] || 'Invitación de prueba';

/** ¿La tabla de Alumnos muestra la columna final "Correo" (botón de invitación)? */
export const columnaInvitacionVisible = (planFiltro) => planFiltro === 'en_prueba';

/**
 * Estado del botón de invitación de una fila a partir del último envío manual
 * (`ultimo_envio_invitacion`, instante ISO o null). El día se compara en
 * America/Santiago (día chileno), igual que la dedupe diaria del backend:
 *   * enviado HOY (Chile)  -> { enviadoHoy: true, deshabilitado: true,
 *                               texto: 'Enviado hoy HH:MM', nota: '' }
 *   * enviado otro día     -> { enviadoHoy: false, deshabilitado: false,
 *                               texto: 'Enviar', nota: 'Último envío: dd/mm' }
 *   * sin envío / ilegible -> { enviadoHoy: false, deshabilitado: false,
 *                               texto: 'Enviar', nota: '' }
 */
export const estadoBotonInvitacion = (ultimoEnvio, { ahora = new Date() } = {}) => {
    const sinEnvio = { enviadoHoy: false, deshabilitado: false, texto: 'Enviar', nota: '' };
    if (!ultimoEnvio) return sinEnvio;
    const fecha = ultimoEnvio instanceof Date ? ultimoEnvio : new Date(ultimoEnvio);
    if (isNaN(fecha.getTime())) return sinEnvio;
    const diaEnvio = toChileFechaStr(fecha);
    if (!diaEnvio) return sinEnvio;
    if (diaEnvio === toChileFechaStr(ahora)) {
        const hora = horaChileStr(fecha);
        return {
            enviadoHoy: true,
            deshabilitado: true,
            texto: hora ? `Enviado hoy ${hora}` : 'Enviado hoy',
            nota: '',
        };
    }
    const [, mes, dia] = diaEnvio.split('-');
    return { ...sinEnvio, nota: `Último envío: ${dia}/${mes}` };
};

// ── Filtros rápidos (chips Todos / Con plan / Vencidos / Sin plan / En prueba + beneficios) ─
// El filtro y los conteos son SERVER-SIDE: con paginación, filtrar en el cliente
// sólo alcanzaría la página actual. `plan` viaja a `GET /usuarios/` y los chips se
// alimentan de `GET /usuarios/conteo-plan` (mismos filtros que el padrón, sin buscar).
// "En prueba" = suscripción activa del plan "Prueba" no vencida (NO es
// `usuarios.es_prueba`, que marca cuentas de prueba del equipo); sigue contando
// en "Con plan". Los chips "Con beneficio" y "En cola" van separados por una
// línea divisoria (`grupo: 'beneficio'`) y comparten la misma selección única.
export const OPCIONES_PLAN_ALUMNOS = [
    { valor: '', clave: 'todos', etiqueta: 'Todos', grupo: 'plan' },
    { valor: 'con', clave: 'con_plan', etiqueta: 'Con plan', grupo: 'plan' },
    { valor: 'vencido', clave: 'vencidos', etiqueta: 'Vencidos', grupo: 'plan' },
    { valor: 'sin', clave: 'sin_plan', etiqueta: 'Sin plan', grupo: 'plan' },
    { valor: 'en_prueba', clave: 'en_prueba', etiqueta: 'En prueba', grupo: 'plan' },
    { valor: 'beneficio', clave: 'con_beneficio', etiqueta: 'Con beneficio', grupo: 'beneficio' },
    { valor: 'en_cola', clave: 'en_cola', etiqueta: 'En cola', grupo: 'beneficio' },
];

/**
 * Normaliza `?plan=` de la URL: 'con' | 'vencido' | 'sin' | 'en_prueba' |
 * 'beneficio' | 'en_cola' válidos; cualquier otro valor = Todos (''). "Vencidos"
 * es un filtro extra: "Sin plan" NO cambia y sigue incluyendo a los vencidos (los
 * chips no suman). "Con beneficio" = convenio activo o beneficio de fidelización
 * sin usar.
 */
export const normalizarFiltroPlan = (valor) => (
    valor === 'con' || valor === 'vencido' || valor === 'sin'
        || valor === 'en_prueba' || valor === 'beneficio' || valor === 'en_cola'
        ? valor : ''
);

/** Etiqueta legible del filtro activo ("Todos" / "Con plan" / "Con beneficio"...). */
export const etiquetaFiltroPlan = (valor) => {
    const opcion = OPCIONES_PLAN_ALUMNOS.find((o) => o.valor === normalizarFiltroPlan(valor));
    return opcion ? opcion.etiqueta : 'Todos';
};

// ── Íconos de beneficios / plan en cola en la fila del padrón ─────────────────
// Regla PURA: devuelve los íconos que le corresponden a un alumno según las
// banderas que entrega `GET /usuarios/?con_beneficios=true`. El mismo texto es
// `title` (tooltip) y `aria-label`. Sin banderas -> lista vacía (la fila queda
// exactamente igual que antes).
export const ICONOS_BENEFICIO_ALUMNO = {
    convenio: 'descuento',
    beneficio: 'regalo',
    cola: 'reloj',
};

export const iconosBeneficiosAlumno = (alumno = {}) => {
    const iconos = [];
    if (alumno?.tiene_convenio) {
        const mostrado = alumno?.descuento_pct_mostrado;
        const exacto = Number(alumno?.descuento_convenio_pct);
        const pct = mostrado !== null && mostrado !== undefined && mostrado !== ''
            ? Number(mostrado)
            : (Number.isFinite(exacto) ? Math.round(exacto) : null);
        iconos.push({
            clave: 'convenio',
            icono: ICONOS_BENEFICIO_ALUMNO.convenio,
            etiqueta: pct === null ? 'Convenio activo' : `Convenio ${pct}%`,
        });
    }
    if (alumno?.tiene_beneficio) {
        iconos.push({
            clave: 'beneficio',
            icono: ICONOS_BENEFICIO_ALUMNO.beneficio,
            etiqueta: 'Beneficio de fidelización sin usar',
        });
    }
    if (alumno?.en_cola) {
        iconos.push({
            clave: 'cola',
            icono: ICONOS_BENEFICIO_ALUMNO.cola,
            etiqueta: 'Plan en cola',
        });
    }
    return iconos;
};

/** Conteo de una clave de `conteo-plan` como entero >= 0, o null si aún no llegó. */
export const conteoPlanDe = (conteo, clave) => {
    if (!conteo || typeof conteo !== 'object') return null;
    const bruto = conteo[clave];
    if (bruto === null || bruto === undefined || bruto === '') return null;
    const n = Number(bruto);
    return Number.isFinite(n) && n >= 0 ? Math.trunc(n) : null;
};

/**
 * Chips del filtro rápido con su texto: "Todos (34)" / "Con plan (25)" /
 * "Vencidos (7)" / "Sin plan (9)" / "En prueba (4)". Mientras el conteo no llega
 * (o falló) el texto queda sin número ("Todos"), nunca "0": el 0 real se muestra
 * como "(0)".
 */
export const etiquetasPlanAlumnos = (conteo = null) => OPCIONES_PLAN_ALUMNOS.map((opcion) => {
    const n = conteoPlanDe(conteo, opcion.clave);
    return {
        ...opcion,
        conteo: n,
        texto: n === null ? opcion.etiqueta : `${opcion.etiqueta} (${n})`,
    };
});

/** URL actual con `plan` normalizado (`?plan=con|sin`; sin parámetro = Todos). */
export const actualizarPlanEnUrl = (searchParams, valor) => {
    const params = new URLSearchParams(searchParams);
    const limpio = normalizarFiltroPlan(valor);
    if (limpio) params.set('plan', limpio);
    else params.delete('plan');
    return params;
};

/**
 * Cambio de filtro rápido por plan: deja la URL al día y devuelve la página a la
 * que hay que volver (siempre 1: un filtro nuevo no puede caer en una página vacía).
 */
export const cambioFiltroPlan = (searchParams, valor) => ({
    params: actualizarPlanEnUrl(searchParams, valor),
    pagina: 1,
});

// ── Filtro de alta (URL `?alta=`) ────────────────────────────────────────────
// Valores que acepta `GET /usuarios/` (Literal del backend):
//   * `mes` = creados en el mes en curso (Chile), todos los orígenes.
//   * `mes_sin_migracion` = igual, pero SIN los traspasos del sistema viejo
//     (`origen_adquisicion='migracion'`); es el enlace de la tarjeta "Nuevos del
//     mes" del Dashboard para que la lista coincida con la tarjeta y su desglose.
// Cualquier otro texto (o vacío) no viaja y la tabla queda como siempre.
export const normalizarAlta = (valor) => {
    const limpio = String(valor || '').trim();
    return limpio === 'mes' || limpio === 'mes_sin_migracion' ? limpio : '';
};

/**
 * Parámetros de `GET /usuarios/conteo-plan`: los MISMOS filtros que el padrón
 * (`estado`, `excluir_prueba`, `alta`) y SIN `buscar` (los chips cuentan el padrón
 * completo; la búsqueda se aplica dentro del filtro elegido).
 */
export const paramsConteoPlan = ({ estado = '', excluirPrueba = false, alta = '' } = {}) => ({
    estado: String(estado || '').trim() || undefined,
    alta: normalizarAlta(alta) || undefined,
    excluir_prueba: excluirPrueba ? true : undefined,
});

/**
 * Parámetros del padrón paginado (`GET /usuarios/`): la búsqueda es SERVER-SIDE
 * (`buscar`) porque con paginación filtrar en el cliente sólo alcanzaría la página
 * actual. Sin término, `buscar` viaja `undefined` para que axios no mande el param
 * (mismo request que hacía la pantalla).
 */
export const paramsAlumnos = ({
    rol = 'alumno', porPagina = 25, pagina = 1, buscar = '', estado = '',
    excluirPrueba = false, alta = '', plan = '', conBeneficios = false,
} = {}) => ({
    rol,
    limit: porPagina,
    skip: (Math.max(1, pagina) - 1) * porPagina,
    buscar: String(buscar || '').trim() || undefined,
    // `estado` es el filtro server-side del padrón (`GET /usuarios/?estado=`).
    // Sin filtro viaja `undefined` para no cambiar el request de siempre.
    estado: String(estado || '').trim() || undefined,
    // `alta=mes` (creados en el mes en curso, Chile) o `alta=mes_sin_migracion`
    // (sin traspasos del sistema viejo; lo abre la tarjeta "Nuevos del mes" del
    // Dashboard). Sólo se manda el valor que el backend valida
    // (`Literal["mes", "mes_sin_migracion"]`): un valor raro no viaja.
    alta: normalizarAlta(alta) || undefined,
    // `plan=con|sin|vencido|en_prueba|beneficio|en_cola` = filtro rápido del padrón.
    // Sin filtro (o valor raro) no viaja.
    plan: normalizarFiltroPlan(plan) || undefined,
    // Opt-in: no altera los listados que ya consumen este helper.
    excluir_prueba: excluirPrueba ? true : undefined,
    // Opt-in del padrón: pide a cada fila las banderas de beneficios/cola
    // (`tiene_convenio`, `descuento_pct_mostrado`, `tiene_beneficio`, `en_cola`).
    // Sin el flag el backend no paga las consultas extra.
    con_beneficios: conBeneficios ? true : undefined,
});

/** Cuántas páginas tiene el padrón (el total viene del header X-Total-Count). */
export const totalPaginas = (total, porPagina) =>
    Math.max(1, Math.ceil((Number(total) || 0) / porPagina));

/**
 * ¿La página pedida quedó FUERA DE RANGO? (p. ej. se borró el último de la última, o
 * el patrón de búsqueda encogió el total): en ese caso la pantalla retrocede al
 * último tramo válido en vez de mostrar una tabla vacía.
 */
export const paginaFueraDeRango = (pagina, total, porPagina) =>
    pagina > totalPaginas(total, porPagina);

/** La página pedida acotada al rango válido (1..totalPaginas). Dentro de rango no cambia. */
export const paginaValida = (pagina, total, porPagina) =>
    Math.min(Math.max(1, pagina), totalPaginas(total, porPagina));

/**
 * Tramo que está mostrando la tabla: `A-B de total`. Misma fórmula que tenía la
 * pantalla (`enPagina` = filas realmente pintadas, que pueden ser menos que
 * `porPagina` en la última página). Con el padrón vacío devuelve `0-0`.
 */
export const rangoMostrado = ({ total = 0, porPagina = 25, pagina = 1, enPagina = 0 } = {}) => {
    const t = Number(total) || 0;
    return {
        totalPaginas: totalPaginas(t, porPagina),
        desde: t === 0 ? 0 : (pagina - 1) * porPagina + 1,
        hasta: (pagina - 1) * porPagina + enPagina,
    };
};

// ── Comprobante del padrón (el modal "Voucher" de cada fila) ─────────────────────
// El modal pintaba un comprobante INVENTADO (TXN y monto fijos) y un selector de plan;
// lo que tiene que mostrar es el ARCHIVO que el alumno subió. Estas dos funciones
// deciden CUÁL solicitud se muestra y con qué rótulo, y son puras para poder probarlas
// sin navegador (`scripts/test-alumnos.mjs`, sección 9).

/** Milisegundos de una fecha ISO; `0` si viene vacía o inválida (nunca `NaN`). */
const fechaMs = (iso) => {
    const t = new Date(iso || 0).getTime();
    return Number.isFinite(t) ? t : 0;
};

/**
 * La solicitud cuyo comprobante abre el modal "Voucher" del padrón.
 *
 * Reglas, en orden:
 *   1. sólo cuentan las que tienen `voucher_url` (sin archivo no hay nada que mostrar y
 *      el endpoint autenticado responde 404);
 *   2. manda una PENDIENTE: es la que el admin tiene que revisar para aprobar;
 *   3. si no hay pendientes, la más NUEVA (una compra ya aprobada sigue siendo la prueba
 *      del pago que el box cobró).
 *
 * Devuelve `null` cuando el alumno nunca subió un comprobante: el modal lo dice con
 * todas las letras en vez de inventar un monto.
 */
export const solicitudConComprobante = (solicitudes = []) => {
    const conArchivo = (Array.isArray(solicitudes) ? solicitudes : [])
        .filter((s) => Boolean(s?.voucher_url));
    if (conArchivo.length === 0) return null;
    const pendiente = conArchivo.find((s) => s.estado === 'pending');
    if (pendiente) return pendiente;
    // Mismo criterio: el guard de arriba ya descartó la lista vacía; el inicial es la
    // primera CON archivo (lo que `reduce` elegía implícitamente).
    return conArchivo.reduce((mejor, s) => (
        fechaMs(s.created_at) > fechaMs(mejor.created_at) ? s : mejor
    ), conArchivo[0]);
};

/** Rótulo y color del estado de una solicitud de plan (`NULL`/desconocido no rompe). */
const ESTADOS_SOLICITUD_PLAN = {
    pending: { texto: 'Pendiente de revisión', clase: 'text-amber-300' },
    approved: { texto: 'Aprobada', clase: 'text-emerald-300' },
    rejected: { texto: 'Rechazada', clase: 'text-red-300' },
    // Migración 067: vence sola si el pago online nunca se confirmó en 24 h.
    expirada: { texto: 'Expirada', clase: 'text-zinc-400' },
};

export const estadoSolicitudPlan = (estado) =>
    ESTADOS_SOLICITUD_PLAN[estado] || { texto: estado || 'Sin estado', clase: 'text-zinc-400' };

