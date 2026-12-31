// Consultas y mutaciones compartidas (React Query) de los datos que más se repetían.
//
// Las CLAVES viven acá y sólo acá: invalidar un prefijo (`['solicitudes']`) refresca de
// una vez todas las pantallas que muestran lo mismo, sin que cada página tenga que saber
// quién más usa ese dato.
import { useEffect, useState } from 'react';
import { keepPreviousData, useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import api from '../services/api';
// Los params del padrón de alumnos (rol, limit, skip, buscar) se arman con la misma
// función pura que valida `scripts/test-alumnos.mjs`: el request del escritorio y el de
// la vista móvil del padrón son exactamente el mismo.
import { paramsAlumnos, paramsConteoPlan } from '../utils/alumnos';
import { nivelDesdeBackend } from '../utils/niveles';
import { cuerpoAnulacion } from '../utils/anularPlan';

// Array vacío ESTABLE: es el fallback de las listas que devuelven las consultas. Un
// `|| []` nuevo en cada render invalidaría los `useMemo` que dependen de esos datos.
export const SIN_DATOS = [];

export const claves = {
    solicitudesPendientes: ['solicitudes', 'pendientes'],
    // Solicitudes de UN alumno (padrón → modal "Voucher"). Cuelga de `['solicitudes']`
    // a propósito: aprobar/rechazar invalida esa familia y el modal abierto se refresca.
    solicitudesPlanAlumno: (alumnoId) => ['solicitudes', 'alumno', alumnoId],
    // ── Pagos online (Mercado Pago Checkout Pro) ──
    // `pagoDisponible` cuelga de `['pagos']` junto al detalle de un pago: es el
    // interruptor maestro (`MERCADOPAGO_HABILITADO`) con el que el front decide
    // si muestra el botón.
    pagoDisponible: ['pagos', 'disponible'],
    pago: (pagoId) => ['pagos', 'detalle', pagoId],
    // El cobro AUTOMÁTICO del propio alumno (`GET /pagos/mi-cobro-automatico`):
    // alimenta el bloque "Pago automático" de Solicitar plan. Cuelga de `['pagos']`
    // como el resto, así cancelar invalida una sola familia.
    miCobroAutomatico: ['pagos', 'mi-cobro-automatico'],
    // Estado del CERTIFICADO de estudiante del propio alumno
    // (`GET /pagos/mi-certificado`): decide si la pantalla de planes bloquea la
    // compra de planes de estudiante.
    miCertificado: ['pagos', 'mi-certificado'],
    // Plan diferido ("paga después"): la deuda del PROPIO alumno
    // (`GET /pagos-diferidos/mio`). Familia propia `['pagos-diferidos']`: el panel
    // del admin (otra etapa) cuelga de la misma, así aprobar/rechazar refresca
    // también la etiqueta del inicio del alumno.
    miPagoDiferido: ['pagos-diferidos', 'mio'],
    // Plan diferido: las DEUDAS ABIERTAS del box (`GET /pagos-diferidos`, la lista
    // de la tarjeta "Pagos diferidos" del admin) y el resumen de la tarjeta
    // (`GET /pagos-diferidos/resumen`). Misma familia `['pagos-diferidos']`, así
    // aprobar/rechazar o el alumno subiendo su comprobante refrescan todo junto.
    pagosDiferidosAdmin: ['pagos-diferidos', 'admin'],
    resumenPagosDiferidos: ['pagos-diferidos', 'resumen'],
    // ── Promociones por oferta (Parte A: `/ofertas-plan`) ──────────────────────
    // Familia propia `['ofertas-plan']`: ofrecer, anular o pagar una oferta
    // invalida el prefijo y se refrescan a la vez la lista del alumno en la ficha
    // (`ofertasAlumno`), la del propio alumno (`misOfertas`) y el catálogo promo
    // (`planesPromo`). Sin esto, el admin seguía viendo "Anular" en una oferta ya
    // pagada y el alumno, la oferta de otro alumno.
    planesPromo: ['ofertas-plan', 'planes-promo'],
    ofertasAlumno: (alumnoId) => ['ofertas-plan', 'alumno', alumnoId],
    // Las del PROPIO alumno (`GET /ofertas-plan/mias`): el endpoint deriva el
    // `alumno_id` del token, así que la clave no lleva id.
    misOfertas: ['ofertas-plan', 'mias'],
    // Cobros de planes del DÍA (tarjeta y pantalla "Pagos del día" del admin).
    // `dia` vacío = hoy en Chile: lo resuelve el backend.
    pagosDelDia: (dia) => ['admin', 'pagos-del-dia', dia || 'hoy'],
    // Compras del PROPIO alumno (historial + tarjeta "Pendiente de activar").
    misPagos: ['alumnos', 'mis-pagos'],
    pendientesActivacion: ['alumnos', 'pendientes-activacion'],
    stats: (tenantId) => ['reportes', tenantId],
    // ── Tarjetas "Negocio del mes" del Dashboard (todo desde `pagos`) ─────────
    // Fuente única: `GET /admin/ingreso-mes`, `/admin/membresias-mes` y
    // `/admin/mrr`. Cuelgan de `['admin']`, la familia que ya invalida el panel
    // cuando cambia un cobro o un plan, así las tres tarjetas se refrescan juntas.
    ingresoMes: ['admin', 'ingreso-mes'],
    membresiasMes: ['admin', 'membresias-mes'],
    mrr: ['admin', 'mrr'],
    // ── Desgloses de PLATA (Fase 1b): misma fuente que Kpis ────────────────
    // Las tarjetas de plata del Dashboard (y sus modales) leen los MISMOS
    // endpoints `/kpis/desglose/*` que la pestaña Kpis, así el número y su
    // desglose salen de la MISMA consulta y no pueden discrepar (§11.4).
    desgloseIngresos: (params) => ['kpis', 'desglose', 'ingresos', params],
    desgloseBazar: (params) => ['kpis', 'desglose', 'bazar', params],
    desgloseMrr: (params) => ['kpis', 'desglose', 'mrr', params],
    desgloseAlumnos: (params) => ['kpis', 'desglose', 'alumnos', params],
    desgloseIngresosMembresia: (params) => ['kpis', 'desglose', 'ingresos-membresia', params],
    // Base de "Alumnos activos" (misma que usa el riesgo) y ocupación por clase
    // (misma fórmula que la tarjeta). Cuelgan de `['admin']` para refrescarse
    // con el resto del panel.
    alumnosActivos: (limite) => ['admin', 'alumnos-activos', limite || 10],
    ocupacionMes: (anio, mes) => ['admin', 'ocupacion-mes', anio, mes],
    alumnosConvertidos: (anio, mes) => ['admin', 'alumnos-convertidos', anio, mes],
    alumnosEnRiesgo: (tenantId) => ['fidelizacion', 'tenant', tenantId, 'en-riesgo'],
    // La ventana (`diasUmbral`) va en la clave: la fila "planes vencen en los
    // próximos 7 días" pide 7 y cualquier otra pantalla que pida otra ventana
    // tiene que recibir SU número, no el de la caché de al lado.
    vencimientosInminentes: (tenantId, diasUmbral) =>
        ['fidelizacion', 'tenant', tenantId, 'vencimientos', diasUmbral],
    // La consulta de clases del día para la pantalla Asistencia (todas las clases).
    // La usan el Dashboard (contadores + alerta de coach) y /admin/asistencia.
    clasesAsistenciaHoy: ['asistencia', 'clases-hoy', 'todas'],
    // Detalle de UNA clase para marcar asistencia. Cuelga de `['asistencia']` para que
    // confirmar la asistencia refresque también la clase que está abierta.
    alumnosDeClase: (claseId) => ['asistencia', 'clase', claseId, 'alumnos'],
    // Alumnos del box que se pueden agregar SIN reserva a una clase (walk-in). Cuelga de
    // `['asistencia']` por el mismo motivo: agregar a alguien refresca la lista y la clase.
    alumnosElegibles: (claseId) => ['asistencia', 'clase', claseId, 'elegibles'],
    // Historial de asistencia de UN mes (pantalla "Historial de Asistencia", coach + admin).
    // Cuelga de `['asistencia']`: confirmar la asistencia de hoy (que invalida la familia)
    // refresca también el mes que esté abierto en pantalla, sin claves de más.
    historialAsistencia: (anio, mes) => ['asistencia', 'historial', anio, mes],
    // `soloActivos` forma parte de la clave: la lista filtrada y la completa son
    // dos respuestas distintas del MISMO endpoint y no pueden compartir caché.
    churn: (tenantId, buscar, soloActivos) =>
        ['kpis', 'churn', tenantId, buscar || '', soloActivos ? 'activos' : 'todos'],
    segmentacion: (tenantId) => ['segmentacion', tenantId],
    sugerencias: (tenantId, ids) => ['fidelizacion', 'sugerencias', tenantId, ids],
    // Alumnos con plan VENCIDO (chip "Vencidos" de Fidelización): lista propia, no sale
    // del churn ni de `solo_activos`. Cuelga de `['fidelizacion']` como las demás.
    vencidos: (tenantId) => ['fidelizacion', 'vencidos', tenantId],
    // ── Bloque ALUMNO (Fase 2): datos que comparten varias pantallas del alumno ──
    // Inicio, Bazar, Mis pedidos, Mis reservas y Mi progreso piden el MISMO catálogo
    // y los mismos datos de base: con una sola queryKey, la segunda pantalla pinta al
    // instante y no vuelve a pedirlos (antes cada una tenía su useEffect).
    publicIdBox: ['tenants', 'me', 'public-id'],
    productos: (activo) => ['productos', activo === undefined ? 'todos' : String(activo)],
    // Avisos del carrusel "Novedades del box". DOS claves porque son DOS vistas del
    // mismo dato: la lista completa del admin (con su filtro) y los vigentes que
    // pinta el Inicio del alumno. Las dos cuelgan de `['marketing']`, así que
    // publicar o borrar un aviso refresca las dos sin que nadie lo recuerde.
    avisosMarketing: (filtro) => ['marketing', 'avisos', 'admin', filtro || 'todos'],
    avisosMarketingVigentes: ['marketing', 'avisos', 'vigentes'],
    // ── Fase 4: Sistema de Referidos ─────────────────────────────────────────
    // El código propio del alumno y la configuración del box. Familia
    // `['referidos']`: la comparten el panel del admin y la pantalla del alumno.
    miCodigoReferido: ['referidos', 'mi-codigo'],
    // La invitación de OTRO alumno que trajo a este usuario (migración 054):
    // `{codigo: null}` cuando no lo invitó nadie, sin 404.
    miInvitacion: ['referidos', 'mi-invitacion'],
    configuracionReferidos: ['referidos', 'configuracion'],
    // Copy de la tarjeta FIJA del carrusel ("Invita y Gana", migración 058).
    // La misma clave la usan el Inicio del alumno y Marketing → Referidos: al
    // guardar, la invalidación de `['referidos']` refresca a los dos.
    tarjetaReferidos: ['referidos', 'tarjeta'],
    // Parte C: escalera de tramos por ciclo. La misma familia `['referidos']`
    // para que un cambio de escalera refresque también la tarjeta del carrusel.
    tramosReferidos: ['referidos', 'tramos'],
    premiosTramo: (estado) =>
        ['referidos', 'tramos', 'premios', estado || 'todas'],
    miProgreso: ['referidos', 'mi-progreso'],
    // ── Pantalla unificada "Pendientes" (Tanda 4) ────────────────────────────
    // UNA llamada (`GET /admin/pendientes/resumen`) alimenta TODOS los badges:
    // pestañas de la pantalla, menú lateral, campana del admin y Dashboard. Por eso
    // la clave cuelga de `['admin', 'pendientes']`: cualquier mutación que resuelva
    // un pendiente invalida esa familia y los cuatro números se mueven juntos.
    resumenPendientes: ['admin', 'pendientes', 'resumen'],
    // Listado del admin del Bazar (mismo endpoint que ya usa /admin/pedidos, pero
    // con SU propia clave: `['pedidos', 'admin', estado]` no se mezcla con la lista
    // paginada de la pantalla vieja ni con "Mis pedidos" del alumno).
    pedidosAdmin: (estado) => ['pedidos', 'admin', estado || 'todos'],
    configBox: (tenantId) => ['configuracion', tenantId],
    reservasAlumno: ['reservas', 'alumno'],
    miResumen: ['asistencia', 'mi-resumen'],
    misHitos: ['asistencia', 'mis-hitos'],
    misPedidos: ['pedidos', 'alumno'],
    // `['membresia']` = el plan/créditos del alumno (`/planes/membresia-activa`). Se
    // invalida al aprobarse un plan nuevo y al reservar/cancelar (los créditos bajan).
    membresia: ['membresia'],
    // Acceso del alumno (`GET /alumnos/me/acceso`): la ÚNICA fuente del menú y del
    // guard de rutas (¿tiene plan vigente hoy? ¿es del plan Prueba?). Se invalida al
    // comprar/solicitar un plan para que el menú se abra sin recargar la página.
    accesoAlumno: ['alumnos', 'me', 'acceso'],
    // ── Bloque 1 parte 2: marcas (RMs), historial y plan del alumno ──
    // `movimientos` (catálogo de ejercicios) y `rmsAlumno` los piden TRES pantallas
    // (Pizarra de RMs, Evolución y Performance Hub): con la misma clave, la segunda
    // que entra pinta al instante y no vuelve a pedirlos.
    movimientos: ['movimientos'],
    rmsAlumno: (alumnoId) => ['historial-rm', 'rms', alumnoId],
    historialRmTodos: (limite) => ['historial-rm', 'lista', limite],
    progresoDestacado: (alumnoId) => ['historial-rm', 'progreso', alumnoId],
    rmDeMovimiento: (alumnoId, movimientoId) => ['historial-rm', 'movimiento', alumnoId, movimientoId],
    nivelFuerza: (alumnoId) => ['historial-rm', 'nivel-fuerza', alumnoId],
    nivelGimnastico: (alumnoId) => ['historial-rm', 'nivel-gimnastico', alumnoId],
    // Detalle por movimiento (para el panel expandido de Evolución): trae
    // `detalle_fuerza`/`detalle_gimnastico` con el nivel de CADA movimiento.
    nivelGeneral: (alumnoId) => ['historial-rm', 'nivel-general', alumnoId],
    // Intensidad relativa (%RM) de los WODs asistidos: datos SOLO del alumno del
    // token (scoping por JWT), igual que `historialRmTodos`.
    intensidadRelativa: ['wods', 'intensidad-relativa'],
    // ── Mis WODs (Performance Hub): resultado real vs. lo prescrito ──
    // Ambas cuelgan de `['wods','resultados']`: registrar/corregir un resultado
    // invalida el prefijo y se refrescan a la vez la lista de pendientes y el
    // historial sin que la pantalla tenga que acordarse de las dos claves.
    wodsPendientes: ['wods', 'resultados', 'pendientes'],
    wodsHistorial: (limite) => ['wods', 'resultados', 'historial', limite],
    // `planes/membresia-activa` es el plan/créditos del alumno: usa la MISMA familia
    // `['membresia']` que ya invalidan reservar/cancelar y la aprobación del plan.
    clasesRango: (desde, hasta, limite) => ['clases', 'rango', desde, hasta, limite],
    // Quién reservó cada clase del rango (grilla móvil). Cuelga de `['clases']`
    // A PROPÓSITO: reservar/cancelar invalida esa familia y la lista de
    // asistentes se refresca sola, sin una invalidación extra.
    asistentesClases: (desde, hasta) => ['clases', 'asistentes', desde, hasta],
    wodHoy: ['wods', 'hoy'],
    reservasConfirmadas: ['reservas', 'confirmadas'],
    asistenciaMes: ['asistencia', 'mes'],
    asistenciaSemanal: ['asistencia', 'semanal'],
    planesActivos: ['planes', 'activos'],
    // ── Matrícula configurable del box (un valor por box, no por plan) ──
    // `matriculaConfig` es la del panel (admin: activa + monto + fecha + contador);
    // `miMatricula` la del alumno (¿me toca pagarla en ESTA compra?).
    matriculaConfig: ['matricula', 'config'],
    miMatricula: ['matricula', 'mi-estado'],
    miPerfil: ['alumnos', 'me'],
    misBeneficios: (planIds) => ['beneficios', 'mios', planIds],
    panelHistorial: (alumnoId, seccion, pagina, porPagina) =>
        ['historial-alumno', alumnoId || 'me', seccion, pagina, porPagina],
    // ── Bloque 2 (partes B y C): panel del coach ──
    // La Pizarra de WOD, el Dashboard del coach y Gestión de Clases piden LOS MISMOS
    // datos (catálogo de movimientos, clases, WODs, disciplinas y las reservas de una
    // clase). Todo `['clases']` lo mueven ampliar cupo y tomar/soltar; todo `['wods']`
    // lo mueven publicar/editar un WOD; `['reservas']` lo mueve la asistencia.
    clasesCoach: (coachId, desde, hasta) => ['clases', 'coach', coachId, desde, hasta],
    clasesDia: (fecha, limite) => ['clases', 'dia', fecha, limite],
    // Punto 5 (pestaña Clases): TODAS las clases del box en la semana, sin `coach_id`.
    // "Tomar clases" necesita ver los horarios LIBRES: si sólo se pidieran las del coach,
    // los horarios de otro coach —o de una disciplina que no dicta— no existirían para la
    // pantalla y no habría forma de saber que están ocupados.
    clasesSemanaBox: (desde, hasta) => ['clases', 'semana-box', desde, hasta],
    clasesDetalle: (claseId) => ['clases', 'detalle', claseId],
    clasesDisciplinaSemana: (disciplinaId, desde, hasta) =>
        ['clases', 'disciplina', disciplinaId, desde, hasta],
    wodsTodos: ['wods', 'todos'],
    wodsFecha: (fecha) => ['wods', 'fecha', fecha],
    wodDetalle: (wodId) => ['wods', 'detalle', wodId],
    // El backend acota las relaciones coach↔disciplina por el token e IGNORA cualquier
    // `coach_id` de la query (todos los coaches del box reciben la misma lista): por eso
    // la clave no lleva coachId y las dos pantallas comparten la MISMA entrada.
    coachDisciplinas: ['coach-disciplinas'],
    disciplinas: ['disciplinas'],
    alumnosCoach: (coachId) => ['fidelizacion', 'coach', coachId, 'alumnos'],
    alumnosCoachEnRiesgo: (coachId) => ['fidelizacion', 'coach', coachId, 'en-riesgo'],
    // Alumnos en prueba del box completo (Parte F): mismo endpoint del panel de
    // alumnos-en-prueba, SIN filtrar por coach. El toggle "Todos del box" lo combina
    // con `alumnosCoach`.
    alumnosPrueba: ['admin', 'alumnos-prueba'],
    // Los DOS modales que monta el Dashboard del coach (Bloque 6): la ficha acotada del
    // alumno (P2) y el preview del correo de inactividad (P1). Cuelgan de `['fidelizacion']`,
    // la familia de las dos listas de arriba, así que refrescar la familia las alcanza.
    fichaAlumnoCoach: (coachId, alumnoId) =>
        ['fidelizacion', 'coach', coachId, 'alumno', alumnoId, 'ficha'],
    previewContactoCoach: (coachId, alumnoId) =>
        ['fidelizacion', 'coach', coachId, 'contactar', alumnoId, 'preview'],
    progresoAlumnosCoach: (ids) => ['historial-rm', 'progreso-lote', ids],
    reservasPorClase: (claseId) => ['reservas', 'por-clase', claseId],
    // ── Bloque 3 (parte A): catálogos y CRUD del panel admin ─────────────────
    // `usuariosRol` la piden Coaches y el modal de clase (los DOS llamaban a
    // `GET /usuarios/?rol=coach`): misma clave = una sola entrada y una sola llamada.
    // El rol va en la clave porque cambia la lista; el tenant lo pone el token.
    usuariosRol: (rol) => ['usuarios', 'rol', rol],
    // Los DADOS DE BAJA del mismo rol. Es una entrada aparte (no se puede compartir la
    // de arriba): el padrón sin `estado` ya excluye las bajas, así que Coaches las pide
    // con `estado=baja` para su sección "Dados de baja". Cuelga de `['usuarios']`.
    usuariosBajaRol: (rol) => ['usuarios', 'rol', rol, 'baja'],
    // Grid semanal de horarios base: cuelga de `['horarios']` porque el CRUD de esa
    // pantalla es el único que lo mueve.
    gridSemanalHorarios: ['horarios', 'grid-semanal'],
    // Listado de clases del admin (`GET /clases/`). Cuelga de `['clases']`, el prefijo
    // que ya invalidan ampliar cupo, tomar/soltar y las acciones de clase.
    clasesAdmin: (disciplinaId) => ['clases', 'admin', disciplinaId || 'todas'],
    // TODOS los planes (activos e inactivos): los administra el admin. Comparte la
    // familia `['planes']` con `planesActivos`, así que invalidar el prefijo refresca
    // la vista del alumno y la del admin a la vez.
    planesTodos: ['planes', 'todos'],
    // Datos del box (`GET /tenants/me`): los usa "Mi QR" (public_id + nombre). Cuelga
    // de `['tenants','me']`, igual que el `public_id` que ya cachea `usePublicIdBox`.
    tenantMe: ['tenants', 'me'],
    // ── Bloque 3 (parte B): Reportes & Analytics ──────────────────────────────
    // El reporte en sí NO lleva clave nueva: `stats` (arriba) es la misma llamada
    // (`GET /reportes/?tenant_id=`) que ya comparten el Dashboard y esta pantalla.
    // Lo propio de Reportes son los movimientos de finanzas: un GET (plural) para
    // el detalle y un POST (singular) para registrar uno nuevo.
    // La clave NO lleva tenantId: el endpoint lo saca del token, igual que
    // `coachDisciplinas` y `productos` (todos los tenants reciben sólo lo suyo).
    transaccionesFinanzas: ['finanzas', 'transacciones'],
    // ── A5: padrón de alumnos (misma tabla en escritorio y en móvil) ─────────
    // El padrón paginado cuelga de `['usuarios']`, el prefijo que YA invalidan
    // `useGuardarUsuario` y `useDesactivarUsuario`: crear, editar o dar de baja un
    // alumno refresca la tabla sin que la pantalla vuelva a pedirla a mano. El rol,
    // el tamaño de página, la página y el término de búsqueda van en la clave porque
    // cambian el resultado; el tenant lo pone el token.
    alumnosPaginados: (rol, porPagina, pagina, buscar, estado, excluirPrueba, alta, plan,
        conBeneficios) =>
        ['usuarios', 'alumnos', rol, porPagina, pagina, buscar || '', estado || '',
         excluirPrueba ? 'sin-prueba' : 'con-prueba', alta || '', plan || '',
         conBeneficios ? 'con-beneficios' : 'sin-beneficios'],
    // Conteo de los chips Todos / Con plan / Sin plan del padrón: mismos filtros que
    // el listado (estado, excluir_prueba, alta) y SIN `buscar` (los chips cuentan el
    // padrón completo). Cuelga de `['usuarios']` para que las mismas invalidaciones
    // que refrescan el padrón (alta, edición, baja, cargar plan) refresquen el conteo.
    conteoPlanAlumnos: (estado, excluirPrueba, alta) =>
        ['usuarios', 'alumnos', 'conteo-plan', estado || '',
         excluirPrueba ? 'sin-prueba' : 'con-prueba', alta || ''],
    // Nombres para la pestaña "Pago recurrente" (el listado de suscripciones trae
    // `usuario_id`, no el nombre). Cuelga de `['usuarios']`, igual que el padrón.
    alumnosRecurrente: ['usuarios', 'alumnos', 'recurrente'],
    // Suscripciones ACTIVAS del box (`GET /suscripciones?estado=activo`): de acá salen
    // la columna "Plan Activo" y los créditos de cada fila. Familia propia
    // `['suscripciones']` (distinta de `['membresia']`, que es la puerta del propio
    // alumno).
    suscripcionesActivas: ['suscripciones', 'activas'],
    // Suscripciones vencidas/inactivas del box: completan "Plan activo"/"Vence"
    // de los alumnos que ya no tienen plan vigente (chip Vencidos). Cuelga de
    // `['suscripciones']`, igual que las activas.
    suscripcionesHistoricas: ['suscripciones', 'historicas'],
    // Suscripciones CON COBRO AUTOMÁTICO del box
    // (`GET /suscripciones?recurrente=true`): alimenta la pestaña "Pago recurrente".
    // NO es la misma clave que `suscripcionesActivas` porque el criterio es otro
    // (`mp_preapproval_id` cargado, sin importar el `estado`): un cobro automático
    // puede estar `pendiente` (MP todavía no autorizó) o `vencido` (se le pasó el
    // periodo) y sigue siendo recurrente. La invalidación por prefijo
    // `['suscripciones']` (cancelar, editar, alta) la refresca igual.
    suscripcionesRecurrentes: ['suscripciones', 'recurrentes'],
    // Cuántas reservas futuras tiene un plan antes de anularlo
    // (`GET /suscripciones/{id}/anulacion-previa`): alimenta el aviso naranja
    // del modal "Anular plan". Cuelga de `['suscripciones']`, igual que el resto.
    anulacionPrevia: (suscripcionId) =>
        ['suscripciones', 'anulacion-previa', suscripcionId],
    // ── Suspensión de plan (supervisión y suspensión por salud, ambas del admin) ──
    // FAMILIA del listado y del resumen de la pantalla Suspensiones: es el prefijo que
    // se invalida cuando se crea o se cancela una suspensión por salud (la fila nueva
    // tiene que aparecer sin recargar la página). OJO: `suspensionesSalud` NO cuelga de
    // acá (`suspensiones-salud` es otra rama), así que refrescar el listado no toca el
    // historial del alumno ni al revés.
    suspensionesAdminFamilia: ['admin', 'suspensiones'],
    // Listado + resumen del admin (pantalla de supervisión de suspensiones).
    // La clave repite el prefijo de `suspensionesAdminFamilia` a propósito: una query no
    // puede construir su clave leyendo el objeto que la contiene.
    suspensionesAdmin: (buscar, estado, desde, hasta) =>
        ['admin', 'suspensiones', buscar || '', estado || '', desde || '', hasta || ''],
    suspensionesAdminResumen: ['admin', 'suspensiones', 'resumen'],
    // Suspensiones por salud de UN alumno (panel "Suspensión por salud" de la ficha).
    suspensionesSalud: (alumnoId) => ['admin', 'suspensiones-salud', alumnoId],
    // Paneles de la migración BoxMagic (TEMPORALES). Cuelgan de `['migracion-boxmagic']`
    // para poder invalidar los 2 paneles juntos.
    migracionActivacion: ['migracion-boxmagic', 'activacion'],
    migracionRecuperacion: ['migracion-boxmagic', 'recuperacion'],
    // Vista previa del correo de la oferta (sólo lectura). Es el render liso de TRES
    // datos, así que los tres (y el candidato, por su nombre) van en la clave. Va por
    // `candidato_id`: no exige que el candidato tenga cuenta real.
    previewPromocionRecuperacion: (candidatoId, tipo, cantidad, venceEn) =>
        ['migracion-boxmagic', 'preview-promocion', candidatoId, tipo, cantidad, venceEn || ''],
    // ── Mensualidad del sistema (cobro del dueño) ────────────────────────────
    // Familia propia `['cobro-sistema']`: sus mutaciones invalidan el prefijo y se
    // refrescan juntos la configuración, la lista de pagos y el estado del aviso
    // (`useCobroSistemaEstado`, el banner del admin del box). `config` y `pagos`
    // responden SÓLO al dueño del sistema; al resto de los admins, 403.
    cobroSistema: ['cobro-sistema'],
    cobroSistemaConfig: ['cobro-sistema', 'config'],
    cobroSistemaPagos: ['cobro-sistema', 'pagos'],
    cobroSistemaEstado: ['cobro-sistema', 'estado'],
};

// ── Colas de revisión del admin (las miran el Dashboard Y Pendientes de revisión) ──
// `refetchInterval` NO corre con la pestaña oculta (React Query pausa el intervalo
// solo): el mismo efecto que el `setInterval` + `visibilitychange` que había a mano.
export function useSolicitudesPendientes({ autoRefrescoMs = 0, staleTime = 15_000 } = {}) {
    return useQuery({
        queryKey: claves.solicitudesPendientes,
        queryFn: async () => (await api.get('/api/v1/solicitudes/pendientes')).data || [],
        staleTime,
        refetchInterval: autoRefrescoMs || false,
    });
}

/**
 * Solicitudes de plan de UN alumno — las mira el modal "Voucher" del padrón.
 *
 * POR QUÉ EXISTE: `/solicitudes/pendientes` es la COLA del box; un alumno cuya
 * solicitud ya fue aprobada o rechazada no aparecía ahí, y el modal del padrón
 * terminaba mostrando un comprobante de mentira. Este endpoint devuelve SU historial,
 * así el admin ve el archivo real que el alumno subió (comprobante pendiente o el de
 * la última compra ya aprobada).
 *
 * `enabled` evita el request mientras el modal está cerrado (el id llega `undefined`).
 */
export function useSolicitudesPlanAlumno(alumnoId) {
    return useQuery({
        queryKey: claves.solicitudesPlanAlumno(alumnoId),
        queryFn: async () => (
            await api.get(`/api/v1/solicitudes/alumno/${alumnoId}`)
        ).data || [],
        enabled: Boolean(alumnoId),
        staleTime: 30_000,
    });
}

export function usePendientesActivacion({ autoRefrescoMs = 0, staleTime = 15_000 } = {}) {
    return useQuery({
        queryKey: claves.pendientesActivacion,
        queryFn: async () => (await api.get('/api/v1/alumnos/pendientes-activacion')).data || [],
        staleTime,
        refetchInterval: autoRefrescoMs || false,
    });
}

export function useStatsDashboard(tenantId) {
    return useQuery({
        queryKey: claves.stats(tenantId),
        queryFn: async () => (await api.get(`/api/v1/reportes/?tenant_id=${tenantId}`)).data,
        // Las tarjetas del dashboard cambian lento: 1 min de staleTime evita pedirlas
        // otra vez al ir a otra pantalla y volver.
        staleTime: 60_000,
        enabled: Boolean(tenantId),
    });
}

/**
 * Cobros APROBADOS del mes por día (`pagos`: todos los planes + Bazar).
 * Es la MISMA fuente que "Pagos del día"; NO la caja de
 * `transacciones_financieras` (esa se queda en $0 cuando el webhook no escribió
 * la transacción). `dias` trae cada día del mes con su total.
 */
export function useIngresoMes() {
    return useQuery({
        queryKey: claves.ingresoMes,
        queryFn: async () => (await api.get('/api/v1/admin/ingreso-mes')).data,
        staleTime: 60_000,
    });
}

/**
 * Membresías VENDIDAS del mes (`GET /admin/membresias-mes` → `membresias_vendidas`):
 * cobros de membresía reales (transacciones ingreso/membresía sin cuentas de
 * prueba), agrupados por plan, + `cargas_sin_cobro` (suscripciones comerciales
 * sin transacción) como línea aparte que nunca se suma al total.
 */
export function useMembresiasMes() {
    return useQuery({
        queryKey: claves.membresiasMes,
        queryFn: async () => (await api.get('/api/v1/admin/membresias-mes')).data,
        staleTime: 60_000,
    });
}

/** MRR de hoy: membresías activas agrupadas por plan (alumnos, precio y total). */
export function useMrr() {
    return useQuery({
        queryKey: claves.mrr,
        queryFn: async () => (await api.get('/api/v1/admin/mrr')).data,
        staleTime: 60_000,
    });
}

// ── Desgloses de PLATA del Dashboard (Fase 1b) ──────────────────────────────
// Mismos endpoints que Kpis; `por_pagina: 1` para traer sólo el TOTAL de
// cuadre (la tabla completa la pide `KpiDesgloseModal` al abrirse).
export function useDesgloseIngresos(params, opciones = {}) {
    return useQuery({
        queryKey: claves.desgloseIngresos(params),
        queryFn: async () => (await api.get(
            '/api/v1/kpis/desglose/ingresos',
            { params: { ...params, por_pagina: 1 } })).data,
        staleTime: 60_000,
        ...opciones,
    });
}

export function useDesgloseBazar(params, opciones = {}) {
    return useQuery({
        queryKey: claves.desgloseBazar(params),
        queryFn: async () => (await api.get(
            '/api/v1/kpis/desglose/bazar',
            { params: { ...params, por_pagina: 1 } })).data,
        staleTime: 60_000,
        ...opciones,
    });
}

export function useDesgloseMrr(params, opciones = {}) {
    return useQuery({
        queryKey: claves.desgloseMrr(params),
        queryFn: async () => (await api.get(
            '/api/v1/kpis/desglose/mrr',
            { params: { ...params, por_pagina: 1 } })).data,
        staleTime: 60_000,
        ...opciones,
    });
}

export function useDesgloseAlumnos(params, opciones = {}) {
    return useQuery({
        queryKey: claves.desgloseAlumnos(params),
        queryFn: async () => (await api.get(
            '/api/v1/kpis/desglose/alumnos',
            { params: { ...params, por_pagina: 1 } })).data,
        staleTime: 60_000,
        ...opciones,
    });
}

export function useDesgloseIngresosMembresia(params, opciones = {}) {
    return useQuery({
        queryKey: claves.desgloseIngresosMembresia(params),
        queryFn: async () => (await api.get(
            '/api/v1/kpis/desglose/ingresos-membresia',
            { params: { ...params, por_pagina: 1 } })).data,
        staleTime: 60_000,
        ...opciones,
    });
}

/**
 * Alumnos ACTIVOS hoy: total + los últimos `limite` (para el panel de la
 * tarjeta). Fuente única `dashboard_admin.ids_alumnos_activos`: rol alumno,
 * usuario activo, no es_prueba, suscripción activa vigente hoy (día Chile) de
 * cualquier plan EXCEPTO el "Pase de regreso". Es la misma base que la del
 * riesgo (`/kpis/churn`), así que el riesgo nunca puede superar a los activos.
 */
export function useAlumnosActivosResumen(limite = 10) {
    return useQuery({
        queryKey: claves.alumnosActivos(limite),
        queryFn: async () => (await api.get('/api/v1/admin/alumnos-activos', {
            params: { limite },
        })).data,
        staleTime: 60_000,
    });
}

/**
 * Ocupación del mes POR CLASE (`/admin/ocupacion-mes`). Usa la MISMA fórmula
 * que la tarjeta (`metricas_service.ocupacion_promedio`): asistencias reales /
 * cupo de las clases realizadas. Se pide sólo al abrir el panel.
 */
export function useOcupacionMes(anio, mes) {
    return useQuery({
        queryKey: claves.ocupacionMes(anio, mes),
        queryFn: async () => (await api.get('/api/v1/admin/ocupacion-mes', {
            params: { anio, mes },
        })).data,
        staleTime: 60_000,
        enabled: Number.isInteger(anio) && Number.isInteger(mes)
            && mes >= 1 && mes <= 12,
    });
}

/** Detalle de las altas de plan de UN mes (lo abre la tarjeta "Conversión"). */
export function useAlumnosConvertidos(anio, mes) {
    return useQuery({
        queryKey: claves.alumnosConvertidos(anio, mes),
        queryFn: async () => (await api.get('/api/v1/admin/alumnos-convertidos', {
            params: { anio, mes },
        })).data,
        staleTime: 60_000,
        enabled: Number.isInteger(anio) && Number.isInteger(mes)
            && mes >= 1 && mes <= 12,
    });
}

/** Alumnos activos sin asistir más de `umbral` días (mismo endpoint del Dashboard). */
export function useAlumnosEnRiesgo(tenantId) {
    return useQuery({
        queryKey: claves.alumnosEnRiesgo(tenantId),
        queryFn: async () => (await api.get(
            `/api/v1/fidelizacion/tenant/${tenantId}/en-riesgo`,
        )).data || {},
        staleTime: 60_000,
        enabled: Boolean(tenantId),
    });
}

/**
 * Planes que vencen dentro de los próximos `diasUmbral` días (7 por defecto: es
 * la ventana de la decisión 6 y la que el backend usa cuando no se manda nada).
 *
 * FUENTE ÚNICA de la fila "planes vencen en los próximos 7 días" de "Requiere
 * atención": la usan el Dashboard de escritorio y el Inicio móvil, así las dos
 * pantallas pintan el MISMO número (misma queryKey y mismos parámetros).
 */
export function useVencimientosInminentes(tenantId, diasUmbral = 7) {
    return useQuery({
        queryKey: claves.vencimientosInminentes(tenantId, diasUmbral),
        queryFn: async () => (await api.get(
            `/api/v1/fidelizacion/tenant/${tenantId}/vencimientos`,
            { params: { dias_umbral: diasUmbral } },
        )).data || {},
        staleTime: 60_000,
        enabled: Boolean(tenantId),
    });
}

// ── Asistencia del día (pestaña Asistencia: coach + admin) ───────────────────
// La MISMA consulta del backend, con la lista completa: la pestaña muestra todas las
// clases del día de sus disciplinas y el panel admin las cuenta/agrupa.
export function useClasesAsistenciaHoy({ autoRefrescoMs = 0 } = {}) {
    return useQuery({
        queryKey: claves.clasesAsistenciaHoy,
        queryFn: async () => (await api.get('/api/v1/asistencia/clases-hoy')).data || [],
        staleTime: 30_000,
        refetchInterval: autoRefrescoMs || false,
    });
}

// Detalle de una clase: sus reservas y si la asistencia ya fue marcada.
// `enabled` permite pedirlo recién al desplegar la tarjeta (pantalla Asistencia nueva).
export function useAlumnosDeClase(claseId, { enabled = true } = {}) {
    return useQuery({
        queryKey: claves.alumnosDeClase(claseId),
        queryFn: async () => (await api.get(
            `/api/v1/asistencia/clases/${claseId}/alumnos`,
        )).data || {},
        staleTime: 30_000,
        enabled: Boolean(claseId) && enabled,
    });
}

// Historial de asistencia de UN MES (pantalla "Historial de Asistencia", coach + admin).
// UNA sola llamada trae el mes entero con cada clase y sus alumnos: abrir un día del
// calendario NO vuelve a pedir nada. El backend filtra por rol (el coach ve sus clases, el
// admin el box completo). `enabled` evita el request con un mes inválido (selector a medio
// armar). El cache es largo a propósito: lo que ya pasó no cambia, y confirmar hoy invalida
// `['asistencia']`, que es la familia de esta clave.
export function useHistorialAsistencia(anio, mes) {
    const a = Number(anio);
    const m = Number(mes);
    const valido = Number.isInteger(a) && a >= 2000 && Number.isInteger(m) && m >= 1 && m <= 12;
    return useQuery({
        queryKey: claves.historialAsistencia(a, m),
        queryFn: async () => (await api.get('/api/v1/asistencia/historial', {
            params: { anio: a, mes: m },
        })).data || null,
        staleTime: 60_000,
        enabled: valido,
    });
}

// Resumen de una clase a partir de sus filas: mismos números que el backend
// (`marcados_count` / `pendientes_count`) para que el optimista no invente nada.
function _resumenAsistencia(reservas = []) {
    const marcados = reservas.filter((r) => r.asistio).length;
    const pendientes = reservas.filter((r) => !r.asistencia_marcada_at).length;
    return { marcados, pendientes, marcada: reservas.length > 0 && pendientes === 0 };
}

// Pinta el cambio en la caché del detalle y en la lista del día (contadores y badge).
// Si el detalle no está cargado no toca la lista: el refetch reconcilia.
function _aplicarCambioAsistencia(qc, { claseId, cambios, via, marcadaAt }) {
    const porId = new Map(cambios.map((c) => [Number(c.reserva_id), Boolean(c.asistio)]));
    let resumen = null;
    qc.setQueryData(claves.alumnosDeClase(claseId), (previo) => {
        if (!previo || !Array.isArray(previo.reservas)) return previo;
        const reservas = previo.reservas.map((r) => {
            const id = Number(r.reserva_id);
            if (!porId.has(id)) return r;
            const asistio = porId.get(id);
            return {
                ...r,
                asistio,
                asistencia_via: via,
                asistencia_marcada_at: marcadaAt,
                asistencia_marcada_por: asistio ? r.asistencia_marcada_por : null,
                asistencia_marcada_por_nombre: asistio ? r.asistencia_marcada_por_nombre : null,
            };
        });
        resumen = _resumenAsistencia(reservas);
        return { ...previo, marcada: resumen.marcada, reservas };
    });
    if (!resumen) return;
    qc.setQueriesData({ queryKey: ['asistencia', 'clases-hoy'] }, (lista) => {
        if (!Array.isArray(lista)) return lista;
        return lista.map((c) => (Number(c.id) === Number(claseId) ? {
            ...c,
            marcados_count: resumen.marcados,
            pendientes_count: resumen.pendientes,
            marcada: resumen.marcada,
        } : c));
    });
}

// Confirmar la asistencia de una clase: mueve la lista del día Y el detalle de la clase
// (las dos viven bajo `['asistencia']`), así que el panel del admin ve lo mismo al toque.
// Optimista: la fila y los contadores cambian antes de la respuesta; si falla, se
// restauran las dos cachés y el `onSettled` reconcilia con el servidor.
export function useConfirmarAsistenciaClase() {
    const qc = useQueryClient();
    return useMutation({
        mutationFn: ({ claseId, asistencias }) => api.post(
            `/api/v1/asistencia/clases/${claseId}/confirmar`, { asistencias },
        ).then((r) => r.data),
        onMutate: async ({ claseId, asistencias }) => {
            await qc.cancelQueries({ queryKey: ['asistencia'] });
            const previo = qc.getQueryData(claves.alumnosDeClase(claseId));
            const listas = qc.getQueriesData({ queryKey: ['asistencia', 'clases-hoy'] });
            _aplicarCambioAsistencia(qc, {
                claseId,
                cambios: asistencias,
                via: 'batch',
                marcadaAt: new Date().toISOString(),
            });
            return { previo, listas, claseId };
        },
        onError: (_error, _variables, contexto) => {
            if (contexto?.previo !== undefined) {
                qc.setQueryData(claves.alumnosDeClase(contexto.claseId), contexto.previo);
            }
            (contexto?.listas || []).forEach(([key, data]) => qc.setQueryData(key, data));
        },
        onSettled: () => qc.invalidateQueries({ queryKey: ['asistencia'] }),
    });
}

// Deshacer una marca MANUAL del staff (solo admin; el backend bloquea QR y walk-in).
// Mismo optimismo que marcar: la fila vuelve a "sin marcar" y los contadores se mueven.
export function useDesmarcarAsistenciaReserva() {
    const qc = useQueryClient();
    return useMutation({
        mutationFn: ({ reservaId }) => api.post(
            `/api/v1/asistencia/reservas/${reservaId}/desmarcar`,
        ).then((r) => r.data),
        onMutate: async ({ reservaId, claseId }) => {
            await qc.cancelQueries({ queryKey: ['asistencia'] });
            const previo = qc.getQueryData(claves.alumnosDeClase(claseId));
            const listas = qc.getQueriesData({ queryKey: ['asistencia', 'clases-hoy'] });
            _aplicarCambioAsistencia(qc, {
                claseId,
                cambios: [{ reserva_id: reservaId, asistio: false }],
                via: null,
                marcadaAt: null,
            });
            return { previo, listas, claseId };
        },
        onError: (_error, _variables, contexto) => {
            if (contexto?.previo !== undefined) {
                qc.setQueryData(claves.alumnosDeClase(contexto.claseId), contexto.previo);
            }
            (contexto?.listas || []).forEach(([key, data]) => qc.setQueryData(key, data));
        },
        onSettled: () => qc.invalidateQueries({ queryKey: ['asistencia'] }),
    });
}

// Ampliar el cupo de una clase (el backend valida permisos y el tope de +10). Cambia el
// cupo tanto en la lista de clases como en la del día que se está mostrando.
export function useAmpliarCupo() {
    const qc = useQueryClient();
    return useMutation({
        mutationFn: ({ claseId, extra }) => api.post(
            `/api/v1/clases/${claseId}/ampliar-cupo`, { cupos_extra: extra },
        ).then((r) => r.data),
        onSuccess: () => {
            qc.invalidateQueries({ queryKey: ['clases'] });
            qc.invalidateQueries({ queryKey: ['asistencia'] });
        },
    });
}

// Entregar un pedido del Bazar con el código de retiro. Lo usan el mesón del coach y el
// panel del admin (mismo modal): invalidar `['pedidos']` deja la lista del admin al día
// apenas el coach entrega.
export function useEntregarPedido() {
    const qc = useQueryClient();
    return useMutation({
        mutationFn: (codigo) => api.post('/api/v1/pedidos/entregar', { codigo }).then((r) => r.data),
        // La entrega cambia el estado del pedido (pedidos) y puede cerrar un pendiente
        // del contador de la pantalla unificada (`['admin', 'pendientes']`).
        onSuccess: () => {
            qc.invalidateQueries({ queryKey: ['pedidos'] });
            qc.invalidateQueries({ queryKey: ['admin', 'pendientes'] });
        },
    });
}

// ── Pantalla unificada "Pendientes" (Tanda 4) ────────────────────────────────
// `GET /admin/pendientes/resumen` → {solicitudes, pedidos, registros, total}.
// Lo consumen la pantalla, el menú lateral, la campana del admin y el Dashboard: con
// la MISMA queryKey, el primero que llega pinta los cuatro badges y los demás leen
// de la caché (nadie pide cuatro veces lo mismo).
//
// `enabled` existe porque la campana se monta en el Layout de LOS TRES roles: el
// alumno y el coach no pueden pegarle a un endpoint admin-only (403). El hook se
// llama siempre (reglas de hooks); el que decide es el `enabled`.
export function useResumenPendientes({ enabled = true, refetchInterval = 60_000 } = {}) {
    return useQuery({
        queryKey: claves.resumenPendientes,
        queryFn: async () => (await api.get('/api/v1/admin/pendientes/resumen')).data,
        enabled,
        // Los pendientes son de trabajo diario: 60 s basta y no satura. La pantalla
        // igual refresca al volver el foco (default de React Query).
        refetchInterval: enabled ? refetchInterval : false,
        staleTime: 15_000,
    });
}

// Pedidos del Bazar para el admin (mismo endpoint que `/admin/pedidos`, sin paginar).
// `estado` vacío = todos; la pestaña "Pedidos" pide sólo `pendiente`.
// Parte I: los `pendiente` SIN voucher (pago online, se resuelve solo) NO entran en la cola
// de "con comprobante sin validar": cuando se pide `pendiente` se filtra `solo_con_voucher`.
export function usePedidosAdmin(estado = '') {
    return useQuery({
        queryKey: claves.pedidosAdmin(estado),
        queryFn: async () => (await api.get('/api/v1/pedidos', {
            params: estado
                ? { estado, ...(estado === 'pendiente' ? { solo_con_voucher: true } : {}) }
                : undefined,
        })).data || [],
        staleTime: 15_000,
    });
}

// Avanzar el estado de un pedido (pendiente → validado → entregado). El backend
// recibe el estado nuevo como QUERY param, igual que lo hacía `/admin/pedidos`.
export function useCambiarEstadoPedido() {
    const qc = useQueryClient();
    return useMutation({
        mutationFn: ({ pedidoId, nuevoEstado }) => api.put(
            `/api/v1/pedidos/${pedidoId}/estado`, null,
            { params: { nuevo_estado: nuevoEstado } },
        ).then((r) => r.data),
        onSuccess: () => {
            qc.invalidateQueries({ queryKey: ['pedidos'] });
            qc.invalidateQueries({ queryKey: ['admin', 'pendientes'] });
        },
    });
}

// Rechazar un pedido pendiente (comprobante inválido). El backend devuelve el stock
// y avisa al alumno en su campana; el motivo es obligatorio y lo escribe el admin.
export function useRechazarPedido() {
    const qc = useQueryClient();
    return useMutation({
        mutationFn: ({ pedidoId, motivo }) => api.post(
            `/api/v1/pedidos/${pedidoId}/rechazar`, { motivo },
        ).then((r) => r.data),
        onSuccess: () => {
            qc.invalidateQueries({ queryKey: ['pedidos'] });
            qc.invalidateQueries({ queryKey: ['admin', 'pendientes'] });
        },
    });
}

// ── Fidelización: el churn lo publica un job del BI (corre de noche) ──
export function useChurn(tenantId, buscar, soloActivos = false) {
    return useQuery({
        queryKey: claves.churn(tenantId, buscar, soloActivos),
        queryFn: async () => (await api.get('/api/v1/kpis/churn', {
            params: {
                buscar: buscar || undefined,
                solo_activos: soloActivos ? true : undefined,
            },
        })).data,
        // 5 min: buscar un término y volver no cuesta otra request, y la pantalla no
        // parpadea al cambiar el filtro (`keepPreviousData` deja la tabla anterior).
        staleTime: 5 * 60_000,
        placeholderData: keepPreviousData,
        enabled: Boolean(tenantId),
    });
}

export function useSugerenciasChurn(tenantId, ids) {
    const lista = (ids || []).slice(0, 300);
    return useQuery({
        queryKey: claves.sugerencias(tenantId, lista.join(',')),
        queryFn: async () => (await api.post('/api/v1/fidelizacion/sugerencias', {
            alumno_ids: lista,
        })).data?.sugerencias || {},
        // Sin sugerencias la tabla sigue (esa columna queda en "—"): no reintentar.
        retry: 0,
        staleTime: 5 * 60_000,
        enabled: Boolean(tenantId) && lista.length > 0,
    });
}

// ── Fidelización: alumnos con plan VENCIDO (recuperación) ────────────────────
// Lista propia del backend (`GET /fidelizacion/tenant/{id}/vencidos`): NO es el churn
// recortado a activos, así que un alumno vencido aparece sin depender del snapshot ni de
// `predictions_churn`. `staleTime` corto: recuperar a alguien es una acción del día.
export function useVencidos(tenantId) {
    return useQuery({
        queryKey: claves.vencidos(tenantId),
        queryFn: async () => (await api.get(
            `/api/v1/fidelizacion/tenant/${tenantId}/vencidos`)).data,
        staleTime: 60_000,
        enabled: Boolean(tenantId),
    });
}

export function useSegmentacion(tenantId) {
    return useQuery({
        queryKey: claves.segmentacion(tenantId),
        queryFn: async () => (await api.get('/api/v1/segmentacion')).data || null,
        // Si el modelo todavía no se entrenó esto responde 0 elementos: no insistir.
        retry: 0,
        staleTime: 10 * 60_000,
        enabled: Boolean(tenantId),
    });
}

// ── Bloque ALUMNO (Fase 2): catálogo y datos compartidos ─────────────────────
// Las claves están arriba; acá van los hooks. Frescura por dato: el catálogo y los
// datos del box casi no cambian (60 s / 5 min); las reservas del alumno sí (15 s,
// y se invalidan al reservar/cancelar).
export function usePublicIdBox() {
    return useQuery({
        queryKey: claves.publicIdBox,
        queryFn: async () => (await api.get('/api/v1/tenants/me/public-id')).data?.public_id || null,
        staleTime: 5 * 60_000,
    });
}

export function useProductos({ activo } = {}) {
    return useQuery({
        queryKey: claves.productos(activo),
        queryFn: async () => (await api.get('/api/v1/productos', {
            params: activo === undefined ? undefined : { activo },
        })).data || [],
        staleTime: 60_000,
    });
}

export function useConfiguracionBancaria(tenantId) {
    return useQuery({
        queryKey: claves.configBox(tenantId),
        queryFn: async () => (await api.get('/api/v1/configuracion', {
            params: { tenant_id: tenantId },
        })).data,
        staleTime: 5 * 60_000,
        enabled: Boolean(tenantId),
    });
}

export function useReservasAlumno() {
    return useQuery({
        queryKey: claves.reservasAlumno,
        queryFn: async () => (await api.get('/api/v1/reservas')).data || [],
        staleTime: 15_000,
    });
}

export function useMiResumenAsistencia() {
    return useQuery({
        queryKey: claves.miResumen,
        queryFn: async () => (await api.get('/api/v1/asistencia/mi-resumen')).data || null,
        staleTime: 60_000,
    });
}

export function useMisHitos() {
    return useQuery({
        queryKey: claves.misHitos,
        queryFn: async () => (await api.get('/api/v1/asistencia/mis-hitos')).data || null,
        staleTime: 60_000,
    });
}

export function useMisPedidos() {
    return useQuery({
        queryKey: claves.misPedidos,
        queryFn: async () => (await api.get('/api/v1/pedidos')).data || [],
        staleTime: 30_000,
    });
}

// ── Mutaciones: mueven las DOS colas, así que invalidan por prefijo ──
function useInvalidarColas() {
    const qc = useQueryClient();
    return () => {
        // `['alumnos','pendientes-activacion']` cubre la lista y su conteo.
        qc.invalidateQueries({ queryKey: ['alumnos', 'pendientes-activacion'] });
        qc.invalidateQueries({ queryKey: ['solicitudes'] });
        qc.invalidateQueries({ queryKey: ['reportes'] });
        // Pantalla unificada "Pendientes" (Tanda 4): aprobar/rechazar un registro o
        // una solicitud mueve DOS de los cuatro contadores de los badges.
        qc.invalidateQueries({ queryKey: ['admin', 'pendientes'] });
        // Aprobar/rechazar también puede activar un plan: el padrón y sus conteos
        // Todos / Con plan / Sin plan tienen que refrescarse con la misma familia.
        qc.invalidateQueries({ queryKey: ['usuarios'] });
    };
}

export function useAprobarSolicitud() {
    const invalidar = useInvalidarColas();
    return useMutation({
        mutationFn: (id) => api.put(`/api/v1/solicitudes/${id}/aprobar`).then((r) => r.data),
        onSuccess: invalidar,
    });
}

export function useRechazarSolicitud() {
    const invalidar = useInvalidarColas();
    return useMutation({
        mutationFn: ({ id, motivo }) => api.put(
            `/api/v1/solicitudes/${id}/rechazar?motivo=${encodeURIComponent(motivo || 'Rechazado')}`,
        ).then((r) => r.data),
        onSuccess: invalidar,
    });
}

export function useAccionAlumnoPendiente() {
    const invalidar = useInvalidarColas();
    return useMutation({
        mutationFn: ({ alumnoId, accion }) =>
            api.put(`/api/v1/alumnos/${alumnoId}/${accion}`).then((r) => r.data),
        onSuccess: invalidar,
    });
}

export function useMarcarGestionChurn() {
    const qc = useQueryClient();
    return useMutation({
        mutationFn: ({ usuarioId, estado }) => api.put(
            `/api/v1/kpis/churn/${usuarioId}/estado`, { estado_gestion: estado },
        ).then((r) => r.data),
        // Cambia la fila de la tabla del churn y los contadores de gestión: se refresca
        // la familia entera de esa pantalla, no sólo el término buscado de turno.
        onSuccess: () => qc.invalidateQueries({ queryKey: ['kpis', 'churn'] }),
    });
}

// ── Mutaciones del ALUMNO ─────────────────────────────────────────────────────
// Cancelar una reserva mueve la MISMA caché que la lista de reservas (compartida
// por Inicio y Mis reservas) y los créditos del plan: se invalida por prefijo.
export function useCancelarReserva() {
    const qc = useQueryClient();
    return useMutation({
        mutationFn: (reservaId) => api.delete(`/api/v1/reservas/${reservaId}`).then((r) => r.data),
        onSuccess: () => {
            qc.invalidateQueries({ queryKey: ['reservas'] });
            // Bajar de cupo mueve el plan/créditos del alumno.
            qc.invalidateQueries({ queryKey: claves.membresia });
        },
    });
}

export function useCrearPedidoBazar() {
    const qc = useQueryClient();
    return useMutation({
        mutationFn: (payload) => api.post('/api/v1/pedidos', payload).then((r) => r.data),
        // \"Mis pedidos\" se vuelve a pintar al crear uno (misma queryKey).
        onSuccess: () => qc.invalidateQueries({ queryKey: ['pedidos'] }),
    });
}

// ══════════════════════════════════════════════════════════════════════════════
// BLOQUE 1 parte 2 — MARCAS (RMs), HISTORIAL Y PLAN DEL ALUMNO
// ══════════════════════════════════════════════════════════════════════════════
// Las pantallas de marcas (Pizarra de RMs, Evolución y Performance Hub) pedían con
// `useEffect` + `useState` los MISMOS tres datos: el catálogo de movimientos, los PRs
// del alumno y su historial. Al ser rutas `lazy`, cada navegación entre ellas volvía a
// pedir todo; acá comparten `queryKey`, así que la segunda pinta al instante.
//
// `staleTime`: el catálogo cambia cuando el box lo edita (5 min); los PRs y el
// historial los mueve el propio alumno desde la app, así que valen 30 s (y las
// mutaciones invalidan `['historial-rm']`). Los niveles/plan/beneficios cambian lento.

export function useMovimientos() {
    return useQuery({
        queryKey: claves.movimientos,
        queryFn: async () => (await api.get('/api/v1/movimientos')).data || [],
        staleTime: 300_000,
    });
}

export function useRmsAlumno(alumnoId) {
    return useQuery({
        queryKey: claves.rmsAlumno(alumnoId),
        queryFn: async () => (await api.get(`/api/v1/historial-rm/alumnos/${alumnoId}/rms`)).data || [],
        staleTime: 30_000,
        enabled: Boolean(alumnoId),
    });
}

export function useHistorialRmTodos(limite = 500) {
    return useQuery({
        // Sin filtro de alumno: el backend acota por JWT (el alumno recibe SÓLO los suyos).
        queryKey: claves.historialRmTodos(limite),
        queryFn: async () => (await api.get(`/api/v1/historial-rm?limit=${limite}`)).data || [],
        staleTime: 30_000,
    });
}

// Intensidad relativa (%RM) de los WODs a los que el alumno asistió de verdad.
// Devuelve la prescripción cruda; el cruce con el historial de RMs lo hace
// `utils/intensidadRelativa.js` en la pantalla (Performance Hub).
export function useIntensidadRelativa() {
    return useQuery({
        queryKey: claves.intensidadRelativa,
        queryFn: async () => (await api.get('/api/v1/wods/intensidad-relativa')).data || [],
        staleTime: 30_000,
    });
}

// ── Mis WODs: resultado REAL vs. lo prescrito ────────────────────────────────
// Pendientes = WODs cuya CLASE empezó en las últimas 48 horas y todavía no tiene
// resultado. El backend acota por JWT y usa fecha + hora de la clase (zona Chile).
export function useWodsPendientes() {
    return useQuery({
        queryKey: claves.wodsPendientes,
        queryFn: async () => (await api.get('/api/v1/alumnos/me/wods-pendientes')).data || [],
        staleTime: 30_000,
    });
}

// Historial de resultados ya registrados (con la prescripción del WOD para pintar
// la comparación). Se piden los últimos 20 por defecto, como el resto del Hub.
export function useWodsHistorial(limite = 20) {
    return useQuery({
        queryKey: claves.wodsHistorial(limite),
        queryFn: async () => (await api.get(
            `/api/v1/alumnos/me/wods-historial?limit=${limite}`,
        )).data || [],
        staleTime: 30_000,
    });
}

// UPSERT: el backend actualiza la MISMA fila si el alumno ya había registrado ese
// WOD. Invalida el prefijo `['wods','resultados']` para refrescar pendientes +
// historial de una vez.
export function useRegistrarResultadoWod() {
    const qc = useQueryClient();
    return useMutation({
        // Bloque 3: con `bloqueId` el resultado es de UN bloque del WOD
        // (endpoint nuevo); sin él, el comportamiento de siempre.
        mutationFn: ({ wodId, bloqueId, ...datos }) => api.post(
            bloqueId
                ? `/api/v1/alumnos/me/wods/${wodId}/bloques/${bloqueId}/resultado`
                : `/api/v1/alumnos/me/wods/${wodId}/resultado`,
            datos,
        ).then((r) => r.data),
        onSuccess: () => qc.invalidateQueries({ queryKey: ['wods', 'resultados'] }),
    });
}

export function useProgresoDestacado(alumnoId) {
    return useQuery({
        queryKey: claves.progresoDestacado(alumnoId),
        queryFn: async () => (await api.get(
            `/api/v1/historial-rm/alumnos/${alumnoId}/progreso-destacado`,
        )).data || {},
        staleTime: 60_000,
        enabled: Boolean(alumnoId),
    });
}

export function useRmDeMovimiento(alumnoId, movimientoId) {
    return useQuery({
        queryKey: claves.rmDeMovimiento(alumnoId, movimientoId),
        queryFn: async () => (await api.get(
            `/api/v1/historial-rm/alumnos/${alumnoId}/movimiento/${movimientoId}`,
        )).data || [],
        staleTime: 30_000,
        // Sin movimiento elegido no se consulta nada (misma condición que el useEffect).
        enabled: Boolean(alumnoId) && Boolean(movimientoId),
    });
}

// Nivel de atleta: las DOS consultas son del mismo bloque y la pantalla las pide
// juntas; si una falla se trata aparte (Promise.allSettled en el Dashboard).
export function useNivelFuerza(alumnoId) {
    return useQuery({
        queryKey: claves.nivelFuerza(alumnoId),
        queryFn: async () => (await api.get(
            `/api/v1/historial-rm/alumnos/${alumnoId}/nivel-fuerza`,
        )).data || null,
        staleTime: 60_000,
        enabled: Boolean(alumnoId),
    });
}

export function useNivelGimnastico(alumnoId) {
    return useQuery({
        queryKey: claves.nivelGimnastico(alumnoId),
        queryFn: async () => (await api.get(
            `/api/v1/historial-rm/alumnos/${alumnoId}/nivel-gimnastico`,
        )).data || null,
        staleTime: 60_000,
        enabled: Boolean(alumnoId),
    });
}

// Detalle por movimiento del cálculo de nivel (el MISMO `calcular_nivel_general`
// del backend): devuelve `detalle_fuerza`/`detalle_gimnastico` con, por cada
// movimiento, su nivel, cuánto falta para el siguiente y los umbrales de la barra.
export function useNivelGeneral(alumnoId) {
    return useQuery({
        queryKey: claves.nivelGeneral(alumnoId),
        queryFn: async () => (await api.get(
            `/api/v1/historial-rm/alumnos/${alumnoId}/nivel-general`,
        )).data || null,
        staleTime: 60_000,
        enabled: Boolean(alumnoId),
    });
}

// ── Clases, WOD del día y reservas del alumno ────────────────────────────────
export function useClasesRango(desde, hasta, limite = 500) {
    return useQuery({
        // Sin `solo_con_cupo`: el Dashboard del alumno muestra TODAS las clases del rango.
        queryKey: claves.clasesRango(desde, hasta, limite),
        // El backend puede envolver la lista (`{clases: [...]}`) o mandarla pelada: se
        // acepta lo mismo que aceptaba el Dashboard al leerla.
        queryFn: async () => {
            const data = (await api.get(
                `/api/v1/clases/?fecha_desde=${desde}&fecha_hasta=${hasta}&limit=${limite}`,
            )).data;
            const lista = data?.clases || data || [];
            return Array.isArray(lista) ? lista : [];
        },
        // El horario cambia poco; el cupo lo refresca la invalidación al reservar.
        staleTime: 60_000,
        enabled: Boolean(desde) && Boolean(hasta),
    });
}

// Quién reservó cada clase del rango (grilla móvil de reserva): mapa
// `{ clase_id: [{ alumno_id, nombre }] }`. Si el endpoint falla o responde algo
// raro se devuelve `{}`: la grilla nunca se rompe (solo no muestra asistentes).
// La clave cuelga de `['clases']`, así reservar/cancelar la refresca.
export function useAsistentesClases(desde, hasta) {
    return useQuery({
        queryKey: claves.asistentesClases(desde, hasta),
        queryFn: async () => {
            try {
                const data = (await api.get(
                    `/api/v1/clases/asistentes?fecha_desde=${desde}&fecha_hasta=${hasta}`,
                )).data;
                const mapa = data?.asistentes;
                return mapa && typeof mapa === 'object' ? mapa : {};
            } catch {
                return {};
            }
        },
        staleTime: 30_000,
        enabled: Boolean(desde) && Boolean(hasta),
    });
}

export function useWodHoy() {
    return useQuery({
        queryKey: claves.wodHoy,
        queryFn: async () => (await api.get('/api/v1/wods/hoy')).data || null,
        staleTime: 5 * 60_000,
    });
}

export function useReservasConfirmadas() {
    return useQuery({
        queryKey: claves.reservasConfirmadas,
        queryFn: async () => {
        const data = (await api.get('/api/v1/reservas?estado=confirmada')).data;
        // Lista pelada (como la leía el Dashboard); si el backend la envuelve, la pantalla
        // no se llena de basura.
        return Array.isArray(data) ? data : [];
    },
        staleTime: 30_000,
    });
}

// Plan/créditos del alumno. Comparte la familia `['membresia']`: aprobar un plan,
// reservar o cancelar ya la invalidan (el cupo baja), sin código extra acá.
export function useMembresiaActiva() {
    return useQuery({
        queryKey: claves.membresia,
        queryFn: async () => (await api.get('/api/v1/planes/membresia-activa')).data || null,
        staleTime: 30_000,
    });
}

// ── Asistencia (tarjetas del Dashboard del alumno y gráfico de Evolución) ────
export function useAsistenciaMes() {
    return useQuery({
        queryKey: claves.asistenciaMes,
        queryFn: async () => (await api.get('/api/v1/reservas/asistencia-mes')).data || null,
        staleTime: 60_000,
    });
}

export function useAsistenciaSemanal() {
    return useQuery({
        queryKey: claves.asistenciaSemanal,
        queryFn: async () => (await api.get('/api/v1/reservas/asistencia-semanal')).data || [],
        staleTime: 60_000,
    });
}

// ── Planes, perfil y beneficios (Solicitar plan) ─────────────────────────────
export function usePlanesActivos() {
    return useQuery({
        queryKey: claves.planesActivos,
        // El backend puede envolver la lista (`{planes: [...]}`) o mandarla pelada:
        // se acepta lo mismo que aceptaba la pantalla.
        queryFn: async () => {
            const data = (await api.get('/api/v1/planes?activo=true')).data;
            const lista = data?.planes || data || [];
            return Array.isArray(lista) ? lista : [];
        },
        staleTime: 300_000,
    });
}

// ¿La matrícula le aplica a ESTE alumno? Lo decide el backend (matrícula activa +
// alumno nuevo); el front sólo muestra lo que responde (`aplica`, `monto_a_cobrar`).
// Por eso NO se recalcula en la pantalla: un "es nuevo" calculado en el navegador
// sería otra definición de la misma regla.
export function useMiMatricula() {
    return useQuery({
        queryKey: claves.miMatricula,
        queryFn: async () => (await api.get('/api/v1/matricula/mi-estado')).data || null,
        staleTime: 30_000,
    });
}


export function useMiPerfil() {
    return useQuery({
        queryKey: claves.miPerfil,
        queryFn: async () => (await api.get('/api/v1/alumnos/me')).data || null,
        staleTime: 60_000,
    });
}

export function useMisBeneficios(planIds) {
    return useQuery({
        queryKey: claves.misBeneficios(planIds),
        queryFn: async () => (await api.get('/api/v1/beneficios/mios', {
            params: { plan_ids: planIds },
        })).data || null,
        // El descuento no cambia mientras el alumno elige plan.
        staleTime: 300_000,
        enabled: Boolean(planIds),
    });
}

// ── Pagos del día (dashboard admin) ─────────────────────────────────────────
/**
 * Cobros de PLANES del día del box (`GET /admin/pagos-del-dia`).
 *
 * `dia` vacío = hoy en hora de Chile (lo decide el backend: el navegador no
 * tiene por qué acertar con la zona del servidor). Se refresca cada 60 s porque
 * es la caja del día: el admin la mira mientras atiende el mostrador.
 */
export function usePagosDelDia({ dia = null, autoRefrescoMs = 60_000 } = {}) {
    return useQuery({
        queryKey: claves.pagosDelDia(dia),
        queryFn: async () => (await api.get('/api/v1/admin/pagos-del-dia', {
            params: dia ? { dia } : {},
        })).data,
        staleTime: 30_000,
        refetchInterval: autoRefrescoMs || false,
    });
}

// ── Compras del propio alumno ───────────────────────────────────────────────
/**
 * Historial de COMPRAS del alumno autenticado (`GET /alumnos/mis-pagos`).
 *
 * Distinto de la sección `pagos` del Historial (que lee la caja del box y sólo
 * ve planes ya activados): acá están TODAS sus compras, incluidas las que
 * quedaron pendientes de activar. `enabled` lo apaga en la ficha del box, donde
 * se está mirando a otro alumno.
 */
export function useMisPagos({ enabled = true } = {}) {
    return useQuery({
        queryKey: claves.misPagos,
        queryFn: async () => (await api.get('/api/v1/alumnos/mis-pagos')).data,
        staleTime: 60_000,
        enabled,
    });
}

// ── Historial del alumno (`PanelHistorial`) ──────────────────────────────────
// Lo montan el alumno (`/alumno/mi-historial`) y la ficha del box con `alumnoId`.
export function usePanelHistorial({
    alumnoId = null, seccion = 'resumen', pagina = 1, porPagina = 10,
    enabled = true,
} = {}) {
    // Sin `alumnoId` se usa la puerta del propio alumno (nunca trae la gestión del box).
    const url = alumnoId
        ? `/api/v1/alumnos/${alumnoId}/historial`
        : '/api/v1/alumnos/me/historial';
    return useQuery({
        queryKey: claves.panelHistorial(alumnoId, seccion, pagina, porPagina),
        queryFn: async () => (await api.get(url, {
            params: { seccion, pagina, por_pagina: porPagina },
        })).data,
        staleTime: 30_000,
        // `enabled` deja la consulta apagada hasta que la pestaña que la necesita esté
        // activa (la ficha unificada del admin usa la MISMA fuente sin pegar al backend
        // en Datos/Planes/Referidos/Suspensión).
        enabled,
        // Al cambiar de sección/página se deja el panel anterior en pantalla hasta que
        // llega el nuevo (mismo criterio que la tabla de churn): sin parpadeo en blanco.
        placeholderData: keepPreviousData,
    });
}

// ── Mutaciones del alumno (Bloque 1 parte 2) ─────────────────────────────────
// Reservar mueve la MISMA caché que las listas de reservas (Dashboard e Inicio
// móvil), el cupo de las clases y los créditos del plan.
export function useCrearReserva() {
    const qc = useQueryClient();
    return useMutation({
        mutationFn: (payload) => api.post('/api/v1/reservas', payload).then((r) => r.data),
        onSuccess: () => {
            qc.invalidateQueries({ queryKey: ['reservas'] });
            qc.invalidateQueries({ queryKey: ['clases'] });
            qc.invalidateQueries({ queryKey: claves.membresia });
            qc.invalidateQueries({ queryKey: ['asistencia'] });
        },
    });
}

// Alta/edición/borrado de un PR: todo cuelga de `['historial-rm']`, que es de donde
// salen los PRs, el historial y las series del gráfico.
export function useCrearRm() {
    const qc = useQueryClient();
    return useMutation({
        mutationFn: (payload) => api.post('/api/v1/historial-rm', payload).then((r) => r.data),
        onSuccess: () => qc.invalidateQueries({ queryKey: ['historial-rm'] }),
    });
}

export function useEditarRm() {
    const qc = useQueryClient();
    return useMutation({
        mutationFn: ({ id, ...payload }) =>
            api.put(`/api/v1/historial-rm/${id}`, payload).then((r) => r.data),
        onSuccess: () => qc.invalidateQueries({ queryKey: ['historial-rm'] }),
    });
}

export function useEliminarRm() {
    const qc = useQueryClient();
    return useMutation({
        mutationFn: (id) => api.delete(`/api/v1/historial-rm/${id}`).then((r) => r.data),
        onSuccess: () => qc.invalidateQueries({ queryKey: ['historial-rm'] }),
    });
}

// ══════════════════════════════════════════════════════════════════════════════
// ACCESO DEL ALUMNO (`GET /alumnos/me/acceso`)
// ══════════════════════════════════════════════════════════════════════════════
// Devuelve `{ tiene_plan_vigente, es_prueba, motivo }`, calculado en el BACKEND con
// el MISMO criterio que `da_acceso_hoy` (fechas en días de Chile + `inactiva`).
// Lo consumen el menú (`components/Layout`) y el guard de rutas del panel del alumno
// (`components/GuardaPlanAlumno`): UNA sola request para los dos (misma cacheKey).
// `enabled` en false (coach/admin) no dispara nada: el Layout se monta para los tres
// roles y el endpoint es de alumno.
export function useAccesoAlumno({ enabled = true } = {}) {
    return useQuery({
        queryKey: claves.accesoAlumno,
        queryFn: async () => (await api.get('/api/v1/alumnos/me/acceso')).data,
        // Corto a propósito: el plan se activa por el webhook de MP / la aprobación
        // del admin, así que conviene revalidar al volver a la pestaña.
        staleTime: 30_000,
        enabled,
    });
}

// Enviar la solicitud de plan mueve la cola del admin (`['solicitudes']`) y, cuando
// la aprueben, el plan del alumno (`['membresia']`).
export function useSolicitarPlan() {
    const qc = useQueryClient();
    return useMutation({
        mutationFn: (payload) =>
            api.post('/api/v1/solicitudes/solicitar', payload).then((r) => r.data),
        onSuccess: () => {
            qc.invalidateQueries({ queryKey: ['solicitudes'] });
            qc.invalidateQueries({ queryKey: claves.membresia });
            qc.invalidateQueries({ queryKey: claves.accesoAlumno });
        },
    });
}

// ══════════════════════════════════════════════════════════════════════════════
// PAGOS ONLINE (Mercado Pago Checkout Pro)
// ══════════════════════════════════════════════════════════════════════════════
// El backend devuelve `init_point` y el front sólo hace
// `window.location.href = init_point`: la tarjeta nunca pasa por la app y no hay
// dependencia nueva en el frontend. Los MONTOS no viajan desde acá (los calcula
// el backend: un precio en el cliente es un precio que se puede manipular).

/** ¿Se puede ofrecer "Pagar con Mercado Pago" en esta instalación? */
export function usePagoDisponible({ enabled = true } = {}) {
    return useQuery({
        queryKey: claves.pagoDisponible,
        queryFn: async () => (await api.get('/api/v1/pagos/disponibilidad')).data,
        // El interruptor cambia con un deploy, no con el uso: 5 minutos alcanzan.
        staleTime: 300_000,
        // `enabled` permite preguntarlo SÓLO cuando hace falta (la hoja de
        // ofertas lo pide al abrirse; sin esto, la campana de admin y coach
        // —que montan la hoja cerrada— lo consultarían de gusto).
        enabled,
    });
}

/** Crea la solicitud de plan (sin voucher) y devuelve `{pago_id, init_point}`. */
export function useCrearPagoMembresia() {
    const qc = useQueryClient();
    return useMutation({
        mutationFn: (payload) =>
            api.post('/api/v1/pagos/membresia', payload).then((r) => r.data),
        onSuccess: () => {
            // Nace una solicitud `iniciado` (OCULTA) + su pago: la cola del admin
            // NO cambia hasta que Mercado Pago mande el primer webhook real.
            qc.invalidateQueries({ queryKey: ['solicitudes'] });
            qc.invalidateQueries({ queryKey: claves.membresia });
            // Si el pago ya venía aprobado (o el webhook llegó rapidísimo), el acceso
            // se recalcula y el menú del alumno se abre sin recargar.
            qc.invalidateQueries({ queryKey: claves.accesoAlumno });
        },
    });
}

/**
 * Crea la suscripción RECURRENTE del plan (`POST /pagos/suscripcion`) y devuelve
 * `{suscripcion_id, init_point, monto_clp, estado}`.
 *
 * Distinta de `useCrearPagoMembresia`: acá Mercado Pago cobra solo todos los
 * meses con la autorización del checkout, así que NO nace un `pago` ni una
 * solicitud en la cola del admin. La fila de `suscripciones` nace `pendiente`
 * (sin acceso) y la abre el webhook cuando MP manda `authorized`; por eso se
 * invalidan las dos familias: la lista del alumno y la del box.
 */
export function useCrearSuscripcionMp() {
    const qc = useQueryClient();
    return useMutation({
        mutationFn: (payload) =>
            api.post('/api/v1/pagos/suscripcion', payload).then((r) => r.data),
        onSuccess: () => {
            qc.invalidateQueries({ queryKey: ['suscripciones'] });
            qc.invalidateQueries({ queryKey: ['usuarios'] });
            qc.invalidateQueries({ queryKey: claves.membresia });
            qc.invalidateQueries({ queryKey: claves.accesoAlumno });
        },
    });
}

/**
 * El cobro AUTOMÁTICO del propio alumno (`GET /pagos/mi-cobro-automatico`).
 *
 * Devuelve `{suscripcion_id, estado, plan_nombre, monto_clp, fecha_expiracion,
 * puede_cancelar}` o `null` si el alumno no tiene un cobro automático vivo. El
 * backend sólo deja entrar al rol `alumno` (403 al staff). `staleTime: 0`: el
 * estado lo mueve Mercado Pago por webhook, así que cada visita pregunta.
 */
export function useMiCobroAutomatico() {
    return useQuery({
        queryKey: claves.miCobroAutomatico,
        queryFn: async () => (await api.get('/api/v1/pagos/mi-cobro-automatico')).data,
        staleTime: 0,
    });
}

/**
 * Cancela el PROPIO cobro automático (`POST /pagos/mi-cobro-automatico/cancelar`).
 *
 * Sin `suscripcion_id` el backend cancela el cobro automático vivo del token; acá
 * se manda igual el id de lo que el alumno está viendo, para que un cambio de
 * estado entre la carga y el clic no cancele otra cosa. NO da de baja al alumno:
 * conserva el acceso hasta el fin del periodo pagado (lo escribe el webhook).
 * Invalida `['pagos']`, `['suscripciones']` (el plan del alumno) y `['membresia']`
 * (créditos/acceso), igual que la cancelación del panel del admin.
 */
export function useCancelarMiCobroAutomatico() {
    const qc = useQueryClient();
    return useMutation({
        mutationFn: (suscripcionId) => api.post(
            '/api/v1/pagos/mi-cobro-automatico/cancelar',
            null,
            { params: { suscripcion_id: suscripcionId } },
        ).then((r) => r.data),
        onSuccess: () => {
            qc.invalidateQueries({ queryKey: claves.miCobroAutomatico });
            qc.invalidateQueries({ queryKey: ['suscripciones'] });
            qc.invalidateQueries({ queryKey: ['usuarios'] });
            qc.invalidateQueries({ queryKey: claves.membresia });
            qc.invalidateQueries({ queryKey: claves.accesoAlumno });
        },
    });
}

/** Estado del certificado de estudiante del propio alumno (`GET /pagos/mi-certificado`). */
export function useMiCertificado() {
    return useQuery({
        queryKey: claves.miCertificado,
        queryFn: async () => (await api.get('/api/v1/pagos/mi-certificado')).data,
        // El estado cambia cuando el admin revisa: se pregunta al abrir la pantalla.
        staleTime: 0,
    });
}

/**
 * El ADMIN aprueba el certificado de estudiante de una solicitud
 * (`PUT /solicitudes/{id}/certificado/aprobar`). Habilita comprar planes de
 * estudiante y, con la bandera encendida, el cobro automático.
 */
export function useAprobarCertificado() {
    const qc = useQueryClient();
    return useMutation({
        mutationFn: (solicitudId) => api.put(
            `/api/v1/solicitudes/${solicitudId}/certificado/aprobar`).then((r) => r.data),
        onSuccess: () => qc.invalidateQueries({ queryKey: ['solicitudes'] }),
    });
}

/**
 * El ADMIN rechaza el certificado (`PUT /solicitudes/{id}/certificado/rechazar`).
 *
 * Además de marcar el certificado, el backend CANCELA en Mercado Pago el cobro
 * automático de estudiante del alumno (si lo tiene): por eso se invalidan también
 * `['suscripciones']` y `['usuarios']` (el padrón muestra el cobro recurrente).
 * Un fallo de MP (502) deja el certificado como estaba y el motivo llega en
 * `error.response.data.detail`.
 */
export function useRechazarCertificado() {
    const qc = useQueryClient();
    return useMutation({
        mutationFn: (solicitudId) => api.put(
            `/api/v1/solicitudes/${solicitudId}/certificado/rechazar`).then((r) => r.data),
        onSuccess: () => {
            qc.invalidateQueries({ queryKey: ['solicitudes'] });
            qc.invalidateQueries({ queryKey: ['suscripciones'] });
            qc.invalidateQueries({ queryKey: ['usuarios'] });
        },
    });
}

/** Crea el pedido del Bazar (reserva stock) y devuelve `{pago_id, init_point}`. */
export function useCrearPagoBazar() {
    const qc = useQueryClient();
    return useMutation({
        mutationFn: (payload) =>
            api.post('/api/v1/pagos/bazar', payload).then((r) => r.data),
        onSuccess: () => qc.invalidateQueries({ queryKey: ['pedidos'] }),
    });
}

/**
 * Estado de UN pago (pantalla de retorno de Checkout Pro).
 *
 * `refetchIntervalMs` sólo se usa mientras el pago no está resuelto: el webhook
 * tarda 1-30 s, así que la pantalla pregunta cada 3 s y corta cuando el backend
 * dice `aplicado` (o el pago quedó en un estado final).
 */
// Estados en los que el cobro ya no va a cambiar solo: con uno de estos la
// pantalla de retorno deja de hacer polling (el webhook ya hizo su trabajo o
// nunca lo va a hacer).
export const ESTADOS_PAGO_FINALES = [
    'aprobado', 'rechazado', 'cancelado', 'reembolsado', 'expirado',
];

export function usePago(pagoId, { refetchIntervalMs = 0 } = {}) {
    return useQuery({
        queryKey: claves.pago(pagoId),
        queryFn: async () => (await api.get(`/api/v1/pagos/${pagoId}`)).data,
        enabled: Boolean(pagoId),
        // El intervalo se corta solo cuando el pago ya se aplicó (o quedó en un
        // estado final): dejar de preguntar es parte del contrato de la pantalla.
        refetchInterval: (query) => {
            if (!refetchIntervalMs) return false;
            const datos = query.state.data;
            if (datos && (datos.aplicado || ESTADOS_PAGO_FINALES.includes(datos.estado))) {
                return false;
            }
            return refetchIntervalMs;
        },
        // Cada respuesta es un estado real del cobro: no se sirve de la caché.
        staleTime: 0,
    });
}

/**
 * Cancela un pago ABANDONADO (`POST /pagos/{id}/cancelar`).
 *
 * El checkout de Mercado Pago no genera ningún pago si el alumno se devuelve
 * sin meter la tarjeta, así que no hay webhook que rechace nada: la solicitud
 * queda `pending` y el guard "ya tienes una solicitud pendiente" le impide
 * volver a comprar. Este POST la cierra al toque (el backend la marca `rejected`
 * y el pago `cancelado`; el CAS del servicio responde 409 si ya se cobró).
 *
 * Invalida las tres familias que muestran la intención: el detalle del pago (la
 * pantalla de retorno), la cola de solicitudes del admin y el plan del alumno.
 */
export function useCancelarPago(pagoId) {
    const qc = useQueryClient();
    return useMutation({
        mutationFn: () =>
            api.post(`/api/v1/pagos/${pagoId}/cancelar`).then((r) => r.data),
        onSuccess: () => {
            qc.invalidateQueries({ queryKey: claves.pago(pagoId) });
            qc.invalidateQueries({ queryKey: ['solicitudes'] });
            qc.invalidateQueries({ queryKey: claves.membresia });
        },
    });
}

// Subir un documento del alumno (comprobante de pago, certificado de estudiante) es una
// ORDEN, no un dato cacheable: devuelve la URL privada que la solicitud manda después.
// `privado=1` => el archivo va a la carpeta privada y sólo lo sirve el endpoint
// autenticado del backend (nunca la URL pública de /static/uploads/).
export function useSubirArchivoPrivado() {
    return useMutation({
        mutationFn: (archivo) => {
            const formData = new FormData();
            formData.append('file', archivo);
            return api.post('/api/v1/upload/voucher?privado=1', formData, {
                headers: { 'Content-Type': 'multipart/form-data' },
            }).then((r) => r.data?.url || r.data?.voucher_url || '');
        },
    });
}

// ══════════════════════════════════════════════════════════════════════════════
// PLAN DIFERIDO ("paga después") — la deuda del PROPIO alumno
// ══════════════════════════════════════════════════════════════════════════════
// El backend manda el `estado` de la tabla y el `estado_fecha` CALCULADO con el
// día de Chile (`antes` | `hoy` | `vencido`), más `mostrar_aviso`. El front no
// recalcula fechas: sólo pinta lo que llega (`utils/pagoDiferido.js`).

/**
 * `GET /pagos-diferidos/mio`: la deuda abierta del alumno, o `null`.
 *
 * `staleTime: 0`: el estado lo mueven el webhook (pago con tarjeta) y el admin
 * (aprobar/rechazar el comprobante), así que se pregunta al abrir el inicio.
 */
export function useMiPagoDiferido({ enabled = true } = {}) {
    return useQuery({
        queryKey: claves.miPagoDiferido,
        queryFn: async () => (await api.get('/api/v1/pagos-diferidos/mio')).data,
        staleTime: 0,
        enabled,
    });
}

/** `POST /pagos-diferidos/mio/aviso-visto`: el pop-up ya se mostró hoy. */
export function useAvisoPagoDiferidoVisto() {
    const qc = useQueryClient();
    return useMutation({
        mutationFn: () => api.post('/api/v1/pagos-diferidos/mio/aviso-visto')
            .then((r) => r.data),
        onSuccess: () => qc.invalidateQueries({ queryKey: claves.miPagoDiferido }),
    });
}

/**
 * `POST /pagos-diferidos/mio/pagar-con-tarjeta`: abre el checkout del SALDO.
 *
 * Devuelve `{pago_id, init_point, monto_clp}` (lo mismo que el pago de
 * membresía): el front redirige a `init_point` y la confirmación real llega por
 * el webhook. El monto lo pone el backend (el body no manda plata).
 */
export function usePagarPagoDiferidoConTarjeta() {
    const qc = useQueryClient();
    return useMutation({
        mutationFn: () => api.post('/api/v1/pagos-diferidos/mio/pagar-con-tarjeta')
            .then((r) => r.data),
        onSuccess: () => qc.invalidateQueries({ queryKey: claves.miPagoDiferido }),
    });
}

/**
 * `POST /pagos-diferidos/mio/comprobante`: sube el comprobante de transferencia.
 *
 * Recibe la URL PRIVADA que devolvió `POST /upload/voucher?privado=1`
 * (`useSubirArchivoPrivado`). La deuda pasa a `en_revision`.
 */
export function useSubirComprobantePagoDiferido() {
    const qc = useQueryClient();
    return useMutation({
        mutationFn: (voucherUrl) => api.post(
            '/api/v1/pagos-diferidos/mio/comprobante',
            { voucher_url: voucherUrl },
        ).then((r) => r.data),
        onSuccess: () => qc.invalidateQueries({ queryKey: claves.miPagoDiferido }),
    });
}

// ── Plan diferido: lo que ve el ADMIN (tarjeta "Pagos diferidos") ────────────
// La lista y el resumen cuelgan de `['pagos-diferidos']`: aprobar o rechazar un
// comprobante invalida la familia entera (lista + resumen + la etiqueta del
// inicio del alumno), así que no queda ningún número viejo en pantalla.
// `autoRefrescoMs` NO corre con la pestaña oculta (React Query pausa el
// intervalo solo), igual que la cola de Solicitudes.

/**
 * `GET /pagos-diferidos`: las deudas ABIERTAS del box (vencidas primero).
 * `staleTime` corto: el alumno puede subir su comprobante en cualquier momento.
 */
export function usePagosDiferidosAdmin({ autoRefrescoMs = 0, staleTime = 15_000 } = {}) {
    return useQuery({
        queryKey: claves.pagosDiferidosAdmin,
        queryFn: async () => (await api.get('/api/v1/pagos-diferidos')).data || [],
        staleTime,
        refetchInterval: autoRefrescoMs || false,
    });
}

/**
 * `GET /pagos-diferidos/resumen`: `{cantidad, total_clp, vencidos}` para la
 * tarjeta del inicio del admin (escritorio y móvil).
 */
export function useResumenPagosDiferidos({ autoRefrescoMs = 30_000 } = {}) {
    return useQuery({
        queryKey: claves.resumenPagosDiferidos,
        queryFn: async () => (await api.get('/api/v1/pagos-diferidos/resumen')).data || {},
        staleTime: 15_000,
        refetchInterval: autoRefrescoMs || false,
    });
}

/** `PUT /pagos-diferidos/{id}/aprobar`: cierra la deuda y registra el ingreso. */
export function useAprobarPagoDiferido() {
    const qc = useQueryClient();
    return useMutation({
        mutationFn: (deudaId) => api.put(
            `/api/v1/pagos-diferidos/${deudaId}/aprobar`,
        ).then((r) => r.data),
        onSuccess: () => qc.invalidateQueries({ queryKey: ['pagos-diferidos'] }),
    });
}

/**
 * `PUT /pagos-diferidos/{id}/rechazar`: vuelve la deuda a `pendiente` con el
 * motivo (opcional) que el alumno ve en su panel. El body es `{comentario}`.
 */
export function useRechazarPagoDiferido() {
    const qc = useQueryClient();
    return useMutation({
        mutationFn: ({ deudaId, comentario }) => api.put(
            `/api/v1/pagos-diferidos/${deudaId}/rechazar`,
            { comentario: comentario || null },
        ).then((r) => r.data),
        onSuccess: () => qc.invalidateQueries({ queryKey: ['pagos-diferidos'] }),
    });
}

// ══════════════════════════════════════════════════════════════════════════════
// OFERTAS DE PLAN (promociones por oferta) — Parte B
// ══════════════════════════════════════════════════════════════════════════════
// Endpoints de la Parte A:
//   GET  /ofertas-plan/planes-promo   catálogo de planes que se pueden ofrecer
//   POST /ofertas-plan                crea la oferta de UN alumno
//   GET  /ofertas-plan?alumno_id=     ofertas de un alumno (admin)
//   POST /ofertas-plan/{id}/anular    anula una oferta pendiente
//   GET  /ofertas-plan/mias           ofertas del PROPIO alumno (token)
//
// TODAS las mutaciones invalidan la familia `['ofertas-plan']`: ofrecer o anular
// refresca la lista de la ficha y la del alumno con una sola invalidación (ver
// `claves.planesPromo`). `['usuarios']` y `['historial-alumno']` son las claves
// de la ficha del alumno (padrón + panel), así que la ficha también se refresca.

/** `GET /ofertas-plan/planes-promo`: planes que el admin puede ofrecer. */
export function usePlanesPromo({ enabled = true } = {}) {
    return useQuery({
        queryKey: claves.planesPromo,
        queryFn: async () => (await api.get('/api/v1/ofertas-plan/planes-promo')).data,
        staleTime: 60_000,
        enabled,
    });
}

/** `GET /ofertas-plan?alumno_id=`: las ofertas de UN alumno (ficha del admin). */
export function useOfertasAlumno(alumnoId, { enabled = true } = {}) {
    return useQuery({
        queryKey: claves.ofertasAlumno(alumnoId),
        queryFn: async () => (await api.get('/api/v1/ofertas-plan', {
            params: { alumno_id: alumnoId },
        })).data,
        // El estado lo mueven el pago del alumno y el admin al anular: no se
        // guarda mucho rato para no pintar "Anular" en una oferta ya pagada.
        staleTime: 10_000,
        enabled: Boolean(alumnoId) && enabled,
    });
}

/**
 * `GET /ofertas-plan/mias`: las ofertas del PROPIO alumno (hoja de la campana).
 * El backend saca el `alumno_id` del token: acá nunca viaja un id ajeno.
 */
export function useMisOfertas({ enabled = true } = {}) {
    return useQuery({
        queryKey: claves.misOfertas,
        queryFn: async () => (await api.get('/api/v1/ofertas-plan/mias')).data,
        // Si el admin anula la oferta mientras el alumno tiene la hoja abierta,
        // el siguiente abrir tiene que traer la lista real.
        staleTime: 0,
        enabled,
    });
}

/** `POST /ofertas-plan`: ofrece un plan promo a un alumno (admin). */
export function useOfrecerPromo() {
    const qc = useQueryClient();
    return useMutation({
        mutationFn: (payload) => api.post('/api/v1/ofertas-plan', payload).then((r) => r.data),
        onSuccess: () => invalidarOfertas(qc),
    });
}

/** `POST /ofertas-plan/{id}/anular`: quita el aviso de una oferta pendiente. */
export function useAnularOferta() {
    const qc = useQueryClient();
    return useMutation({
        mutationFn: (ofertaId) => api.post(
            `/api/v1/ofertas-plan/${ofertaId}/anular`,
        ).then((r) => r.data),
        onSuccess: () => invalidarOfertas(qc),
    });
}

/**
 * Invalidación compartida de las mutaciones de ofertas: la familia
 * `['ofertas-plan']` (lista del alumno, lista del admin y catálogo promo) más
 * las dos claves de las que sale la ficha del alumno.
 */
function invalidarOfertas(qc) {
    qc.invalidateQueries({ queryKey: ['ofertas-plan'] });
    qc.invalidateQueries({ queryKey: ['usuarios'] });
    qc.invalidateQueries({ queryKey: ['historial-alumno'] });
}

// ── Bloque 3 (alumno): Ajustes (perfil propio y contraseña) ───────────────────
// Los dos PUT que quedaban a mano en Ajustes. Guardar el perfil mueve
// `['alumnos','me']`, la MISMA clave que `useMiPerfil` comparte con Solicitar plan:
// al guardar, la otra pantalla deja de mostrar el dato viejo sin que nadie tenga que
// acordarse de refrescarla.
export function useGuardarMiPerfil() {
    const qc = useQueryClient();
    return useMutation({
        mutationFn: (payload) => api.put('/api/v1/alumnos/me', payload).then((r) => r.data),
        onSuccess: () => qc.invalidateQueries({ queryKey: claves.miPerfil }),
    });
}

// Cambiar la contraseña es una ORDEN (no mueve ningún dato cacheado), así que no
// invalida ninguna clave: mismo criterio que `useParsearWod`.
export function useCambiarPassword() {
    return useMutation({
        mutationFn: (payload) =>
            api.put('/api/v1/usuarios/cambiar-password', payload).then((r) => r.data),
    });
}

// ── Supervisión del admin (pantalla de sólo lectura) ────────────────────────
export function useSuspensionesAdmin({ buscar, estado, desde, hasta } = {}) {
    return useQuery({
        queryKey: claves.suspensionesAdmin(buscar, estado, desde, hasta),
        queryFn: async () => {
            const params = {};
            if (buscar) params.buscar = buscar;
            if (estado) params.estado = estado;
            if (desde) params.desde = desde;
            if (hasta) params.hasta = hasta;
            return (await api.get('/api/v1/admin/suspensiones', { params })).data || [];
        },
        staleTime: 30_000,
    });
}

export function useResumenSuspensiones() {
    return useQuery({
        queryKey: claves.suspensionesAdminResumen,
        queryFn: async () =>
            (await api.get('/api/v1/admin/suspensiones/resumen')).data || null,
        staleTime: 30_000,
    });
}

// ── Suspensión por salud (admin, desde la ficha del alumno) ──────────────────
// Historial de suspensiones por salud de UN alumno (tabla del panel).
export function useSuspensionesSalud(alumnoId) {
    return useQuery({
        queryKey: claves.suspensionesSalud(alumnoId),
        queryFn: async () =>
            (await api.get(`/api/v1/admin/alumnos/${alumnoId}/suspensiones-salud`)).data || [],
        enabled: !!alumnoId,
        staleTime: 30_000,
    });
}

// Aviso previo (días + nueva fecha + reservas) ANTES de confirmar. Es un POST con
// `?preview=true` (lleva body), así que se modela como mutación y se dispara a mano
// al abrir el modal de confirmación.
export function usePreviewSuspensionSalud() {
    return useMutation({
        mutationFn: (payload) =>
            api.post(`/api/v1/admin/alumnos/${payload.usuario_id}/suspension-salud?preview=true`,
                     { fecha_inicio: payload.fecha_inicio, fecha_fin: payload.fecha_fin,
                       motivo: payload.motivo })
                .then((r) => r.data),
    });
}

// Confirmar: ejecuta la suspensión por salud. Invalida la lista del panel, la
// membresía (cambió fecha_expiracion) y las reservas/suscripciones (quedaron
// canceladas). Además refresca la pantalla Suspensiones (listado + resumen): la
// suspensión creada desde la ficha o desde el modal "+ Nueva suspensión" tiene que
// aparecer ahí sin recargar.
//
// `MUTACION_CREAR_SUSPENSION_SALUD` es la clave de mutación: el modal que monta este
// panel (components/admin/NuevaSuspensionModal) la usa con `useMutationState` para
// enterarse de que la suspensión salió bien y cerrarse solo, sin modificar el panel.
export const MUTACION_CREAR_SUSPENSION_SALUD = ['suspension-salud', 'crear'];

export function useCrearSuspensionSalud() {
    const qc = useQueryClient();
    return useMutation({
        mutationKey: MUTACION_CREAR_SUSPENSION_SALUD,
        mutationFn: (payload) =>
            api.post(`/api/v1/admin/alumnos/${payload.usuario_id}/suspension-salud`,
                     { fecha_inicio: payload.fecha_inicio, fecha_fin: payload.fecha_fin,
                       motivo: payload.motivo })
                .then((r) => r.data),
        onSuccess: (_data, variables) => {
            qc.invalidateQueries({ queryKey: claves.suspensionesSalud(variables.usuario_id) });
            qc.invalidateQueries({ queryKey: claves.suspensionesAdminFamilia });
            qc.invalidateQueries({ queryKey: ['membresia'] });
            qc.invalidateQueries({ queryKey: ['reservas'] });
            qc.invalidateQueries({ queryKey: ['suscripciones'] });
            qc.invalidateQueries({ queryKey: ['usuarios'] });
        },
    });
}

// Cancelar una suspensión por salud (reversión exacta de fecha_expiracion). Refresca
// también el listado/resumen de Suspensiones: la fila pasa a "Cancelada".
export function useCancelarSuspensionSalud() {
    const qc = useQueryClient();
    return useMutation({
        mutationFn: ({ suspension_id }) =>
            api.post(`/api/v1/admin/suspensiones/${suspension_id}/cancelar-salud`)
                .then((r) => r.data),
        onSuccess: (_data, variables) => {
            qc.invalidateQueries({ queryKey: claves.suspensionesSalud(variables.usuario_id) });
            qc.invalidateQueries({ queryKey: claves.suspensionesAdminFamilia });
            qc.invalidateQueries({ queryKey: ['membresia'] });
            qc.invalidateQueries({ queryKey: ['suscripciones'] });
            qc.invalidateQueries({ queryKey: ['usuarios'] });
        },
    });
}


// ══════════════════════════════════════════════════════════════════════════════
// BLOQUE 2 parte B — PIZARRA DE WOD (panel del coach)
// ══════════════════════════════════════════════════════════════════════════════
// El catálogo de movimientos lo comparte con el Dashboard del coach y las pantallas de
// marcas del alumno (`useMovimientos`, arriba). Lo que faltaba eran las mutaciones:
// antes, crear un movimiento a mano RELEÍA el catálogo con otro `api.get` para
// refrescar el combo; invalidando `['movimientos']` eso lo resuelve React Query.

// Publicar/editar un WOD mueve la lista de WODs, el "WOD de hoy" del alumno y las
// clases que el backend vincula en la misma transacción: las dos familias juntas.
function invalidarWodsYClases(qc) {
    qc.invalidateQueries({ queryKey: ['wods'] });
    qc.invalidateQueries({ queryKey: ['clases'] });
}

export function useCrearMovimiento() {
    const qc = useQueryClient();
    return useMutation({
        mutationFn: (payload) => api.post('/api/v1/movimientos', payload).then((r) => r.data),
        onSuccess: () => qc.invalidateQueries({ queryKey: claves.movimientos }),
    });
}

// El parser de texto libre devuelve una PROPUESTA de movimientos (no guarda nada):
// es una orden, no un dato cacheable, así que no invalida ninguna clave.
export function useParsearWod() {
    return useMutation({
        mutationFn: (payload) => api.post('/api/v1/wods/parse', payload).then((r) => r.data),
    });
}

export function useCrearWod() {
    const qc = useQueryClient();
    return useMutation({
        mutationFn: (payload) => api.post('/api/v1/wods', payload).then((r) => r.data),
        onSuccess: () => invalidarWodsYClases(qc),
    });
}

// ══════════════════════════════════════════════════════════════════════════════
// BLOQUE 2 parte C — DASHBOARD DEL COACH + GESTIÓN DE CLASES
// ══════════════════════════════════════════════════════════════════════════════
// Las dos pantallas pedían sus datos con `useEffect` + `useState` (el Dashboard, en un
// solo `fetchAllData` de 5 GET más una consulta de RMs POR alumno). Como las rutas son
// `lazy`, cada navegación entre ellas lo volvía a pedir TODO; acá comparten queryKey.

// Clases de la semana del coach (`coach_id` = el coach logueado).
export function useClasesCoach(coachId, desde, hasta) {
    return useQuery({
        queryKey: claves.clasesCoach(coachId, desde, hasta),
        queryFn: async () => {
            const data = (await api.get('/api/v1/clases/', {
                params: { coach_id: coachId, fecha_desde: desde, fecha_hasta: hasta },
            })).data;
            const lista = data?.clases || data || [];
            return Array.isArray(lista) ? lista : [];
        },
        // El coach de una clase lo mueve tomar/soltar y el cupo, ampliar cupo (las dos
        // invalidan `['clases']`); el horario en sí cambia poco.
        staleTime: 30_000,
        enabled: Boolean(coachId) && Boolean(desde) && Boolean(hasta),
    });
}

// TODAS las clases del box en un rango de fechas (SIN `coach_id`). La usa la pestaña Clases
// del coach ("Tomar clases"): para saber qué horarios están LIBRES hay que ver también las
// clases de otro coach y las de disciplinas que el coach no dicta. `limite` alto a propósito:
// una semana del box con varias disciplinas por hora pasa el default de 100.
export function useClasesDelBox(desde, hasta, limite = 500) {
    return useQuery({
        queryKey: claves.clasesSemanaBox(desde, hasta),
        queryFn: async () => {
            const data = (await api.get('/api/v1/clases/', {
                params: { fecha_desde: desde, fecha_hasta: hasta, limit: limite },
            })).data;
            const lista = data?.clases || data || [];
            return Array.isArray(lista) ? lista : [];
        },
        staleTime: 30_000,
        enabled: Boolean(desde) && Boolean(hasta),
    });
}

// Clases de UN día (panel del coach: la vista del día y el detalle de la clase abierta).
export function useClasesDia(fecha, limite = 200) {
    return useQuery({
        queryKey: claves.clasesDia(fecha, limite),
        queryFn: async () => {
            const data = (await api.get('/api/v1/clases/', {
                params: { fecha_desde: fecha, fecha_hasta: fecha, limit: limite },
            })).data;
            const lista = data?.clases || data || [];
            return Array.isArray(lista) ? lista : [];
        },
        staleTime: 30_000,
        enabled: Boolean(fecha),
    });
}

// UNA clase por id: es la que llega en `?clase=ID` desde una tarjeta del Dashboard.
export function useClaseDetalle(claseId) {
    return useQuery({
        queryKey: claves.clasesDetalle(claseId),
        queryFn: async () => (await api.get(`/api/v1/clases/${claseId}`)).data || null,
        staleTime: 30_000,
        enabled: Boolean(claseId),
    });
}

// Clases de la semana de UNA disciplina (calendario multi-día y alcance al publicar).
// Clave propia porque el `disciplina_id` cambia la respuesta: `useClasesRango` no lo lleva.
export function useClasesDisciplinaSemana(disciplinaId, desde, hasta) {
    return useQuery({
        queryKey: claves.clasesDisciplinaSemana(disciplinaId, desde, hasta),
        queryFn: async () => {
            const data = (await api.get('/api/v1/clases/', {
                params: {
                    disciplina_id: disciplinaId,
                    fecha_desde: desde,
                    fecha_hasta: hasta,
                    limit: 500,
                },
            })).data;
            const lista = data?.clases || data || [];
            return Array.isArray(lista) ? lista : [];
        },
        staleTime: 30_000,
        enabled: Boolean(disciplinaId) && Boolean(desde) && Boolean(hasta),
    });
}

// Listado completo de WODs del box (`GET /wods/` sin fecha): el Dashboard saca de acá
// el WOD de hoy, "WODs esta semana" y el detalle que abre cada tarjeta.
export function useTodosLosWods() {
    return useQuery({
        queryKey: claves.wodsTodos,
        queryFn: async () => (await api.get('/api/v1/wods/')).data || [],
        staleTime: 60_000,
    });
}

// WODs de un día concreto (`GET /wods/?fecha=`): el calendario de la semana pide 7.
export function useWodsDeFecha(fecha) {
    return useQuery({
        queryKey: claves.wodsFecha(fecha),
        queryFn: async () => (await api.get('/api/v1/wods/', { params: { fecha } })).data || [],
        staleTime: 60_000,
        enabled: Boolean(fecha),
    });
}

// Detalle de UN WOD: lo leen el modal de solo lectura y el formulario que se pre-carga
// al entrar a Gestión de Clases con ?clase=ID.
export function useWodDetalle(wodId) {
    return useQuery({
        queryKey: claves.wodDetalle(wodId),
        queryFn: async () => (await api.get(`/api/v1/wods/${wodId}`)).data || null,
        staleTime: 60_000,
        enabled: Boolean(wodId),
    });
}

// Catálogo de disciplinas del box (admin: Clases, Horarios, Coaches; coach: Gestión de
// Clases): su propio filtro (ocultar Gap/Open Box, por ejemplo) lo pone cada pantalla.
export function useDisciplinas() {
    return useQuery({
        queryKey: claves.disciplinas,
        queryFn: async () => (await api.get('/api/v1/disciplinas/')).data || [],
        staleTime: 300_000,
    });
}

// Relaciones coach↔disciplina del box (ver la nota de la clave: el backend ignora
// `coach_id`). Cada pantalla filtra lo suyo: el Dashboard por `coach_id === usuario_id`
// y Gestión de Clases por `activo`. Antes eran DOS GET iguales con dos códigos distintos.
export function useCoachDisciplinas() {
    return useQuery({
        queryKey: claves.coachDisciplinas,
        queryFn: async () => (await api.get('/api/v1/coach-disciplinas')).data || [],
        staleTime: 300_000,
    });
}

// Alumnos del coach (scoped en el backend: 403 si se pide otro coach_id).
export function useAlumnosDeCoach(coachId) {
    return useQuery({
        queryKey: claves.alumnosCoach(coachId),
        queryFn: async () => (await api.get(
            `/api/v1/fidelizacion/coach/${coachId}/alumnos`,
        )).data?.alumnos || [],
        staleTime: 60_000,
        enabled: Boolean(coachId),
    });
}

// Alumnos en riesgo de abandono + el umbral que aplicó el backend (para el texto).
export function useAlumnosCoachEnRiesgo(coachId) {
    return useQuery({
        queryKey: claves.alumnosCoachEnRiesgo(coachId),
        queryFn: async () => (await api.get(
            `/api/v1/fidelizacion/coach/${coachId}/en-riesgo`,
        )).data || {},
        staleTime: 60_000,
        enabled: Boolean(coachId),
    });
}

// Alumnos en PRUEBA del box completo (Parte F): `GET /admin/alumnos-prueba`, el mismo
// endpoint que usa el panel de alumnos-en-prueba. NO filtra por coach; el toggle "Todos
// del box" del panel lo combina con `useAlumnosDeCoach` y deduplica por id.
export function useAlumnosEnPrueba(enabled = true) {
    return useQuery({
        queryKey: claves.alumnosPrueba,
        queryFn: async () => (await api.get(
            '/api/v1/admin/alumnos-prueba',
        )).data?.alumnos || [],
        staleTime: 60_000,
        enabled,
    });
}

// Progreso del tab Progreso: para cada alumno de la PÁGINA visible (25), sus RMs y su nivel de
// atleta. UNA sola request (`GET /historial-rm/progreso-lote`): antes eran 2 POR ALUMNO —sus RMs
// + `nivel-general`— o sea 50 requests por página. El backend resuelve el lote en 5 consultas y
// devuelve el MISMO dato que los endpoints individuales (delegan en los mismos servicios), así
// que la tabla, la ficha del alumno y su Pizarra de RMs no pueden divergir.
//
// El corte de 50 queda como tope de seguridad si alguien pide una lista más grande (el endpoint
// admite 100 y responde 400 más allá).
//
// El nivel VIVE en el perfil del alumno (`usuarios.nivel_*`, D3) y el backend lo recalcula al
// escribir un RM, al cambiar peso/género y en el job nocturno. El hook LEE `nivel_atleta` de la
// respuesta y NO lo deriva (antes hacía `nivelDeAtleta`, o sea una segunda definición en el
// cliente). D1: un eje con <2 movimientos clasificables queda "Sin datos"; `movs_*` permite
// explicar el badge vacío en el tooltip.
export function useProgresoAlumnosCoach(alumnos) {
    const lista = (alumnos || []).slice(0, 50);
    const ids = lista.map((a) => a.id).join(',');
    return useQuery({
        queryKey: claves.progresoAlumnosCoach(ids),
        queryFn: async () => {
            // Si el enriquecimiento falla, el padrón viaja igual (con los contadores en cero):
            // es la misma degradación que tenía la versión de 2 requests por alumno.
            const lote = await api.get('/api/v1/historial-rm/progreso-lote', {
                params: { alumno_ids: ids },
            }).then((r) => r.data?.alumnos || []).catch(() => []);
            const porId = new Map(lote.map((fila) => [fila.alumno_id, fila]));
            return lista.map((alumno) => {
                const fila = porId.get(alumno.id);
                const rms = fila?.rms || [];
                return {
                    id: alumno.id, nombre: alumno.nombre, correo: alumno.correo,
                    telefono: alumno.telefono,
                    total_rms: fila?.total_rms ?? rms.length,
                    rms,
                    // `null` = nivel no publicado (sin perfil, sin marcas o con <2 por eje).
                    nivel: nivelDesdeBackend(fila),
                    nivel_fuerza: fila?.nivel_fuerza || null,
                    nivel_gimnastico: fila?.nivel_gimnastico || null,
                    nivel_confianza: fila?.nivel_confianza || null,
                    movs_fuerza: fila?.movs_fuerza ?? 0,
                    movs_gimnasia: fila?.movs_gimnasia ?? 0,
                    estado: rms.length >= 5 ? 'activo' : rms.length > 0 ? 'iniciando' : 'sin_datos',
                };
            });
        },
        staleTime: 60_000,
        enabled: lista.length > 0,
    });
}

// Contadores de los chips del tab Progreso: el estado (activo/iniciando/sin_datos) de
// TODO el padrón filtrado, en lotes de 100 (tope del endpoint). Vive acá y no en la
// pantalla para que las URLs canónicas de la API estén en un solo módulo.
export function useEstadosProgresoCoach(ids, { enabled = true } = {}) {
    const lista = (ids || []).slice();
    const clave = lista.join(',');
    return useQuery({
        queryKey: ['historial-rm', 'progreso-estados', clave],
        enabled: enabled && lista.length > 0,
        staleTime: 60_000,
        queryFn: async () => {
            const lotes = [];
            for (let i = 0; i < lista.length; i += 100) {
                lotes.push(lista.slice(i, i + 100));
            }
            const filas = (await Promise.all(lotes.map((lote) => api.get(
                '/api/v1/historial-rm/progreso-lote',
                { params: { alumno_ids: lote.join(',') } },
            ).then((r) => r.data?.alumnos || []).catch(() => [])))).flat();
            const porId = new Map(filas.map((f) => [f.alumno_id, f]));
            return lista.map((id) => {
                const rms = porId.get(id)?.rms || [];
                return {
                    id,
                    estado: rms.length >= 5 ? 'activo'
                        : rms.length > 0 ? 'iniciando' : 'sin_datos',
                };
            });
        },
    });
}

// Reservas de UNA clase: la misma lista la miran las DOS pantallas del coach (la
// tarjeta expandible del Dashboard y "Tomar Asistencia" en Gestión de Clases).
export function useReservasPorClase(claseId) {
    return useQuery({
        queryKey: claves.reservasPorClase(claseId),
        queryFn: async () => (await api.get(`/api/v1/reservas/por-clase/${claseId}`)).data || [],
        // Corta: la asistencia se marca y se desmarca todo el rato desde el panel.
        staleTime: 15_000,
        enabled: Boolean(claseId),
    });
}

// Marcar/desmarcar la asistencia de UNA reserva. Mueve el detalle de la clase y los
// contadores de asistencia: se invalidan las dos familias que lo alimentan.
export function useMarcarAsistenciaReserva() {
    const qc = useQueryClient();
    return useMutation({
        mutationFn: ({ reservaId, asistio }) => api.put(
            `/api/v1/reservas/${reservaId}/asistencia`, { asistio },
        ).then((r) => r.data),
        onSuccess: () => {
            qc.invalidateQueries({ queryKey: ['reservas'] });
            qc.invalidateQueries({ queryKey: ['asistencia'] });
        },
    });
}

// Los alumnos del box que se pueden agregar a una clase SIN reserva ("+ Agregar alumno
// sin reserva" del panel del coach). Trae, por alumno, el MISMO predicado que aplica
// `POST /reservas` (`puede_reservar` = plan que da acceso hoy + créditos) y si ya está en
// la clase (`ya_presente`): eso es lo que decide si el walk-in le descuenta un crédito o
// queda sin cargo, sin que la pantalla tenga que adivinar ni leer mensajes de error.
export function useAlumnosElegiblesClase(claseId) {
    return useQuery({
        queryKey: claves.alumnosElegibles(claseId),
        queryFn: async () => (
            await api.get(`/api/v1/asistencia/clases/${claseId}/elegibles`)
        ).data?.alumnos || [],
        staleTime: 30_000,
        enabled: Boolean(claseId),
    });
}

// Walk-in SIN CARGO (`tokens_gastados = 0`): el camino del alumno con plan vigente pero SIN
// créditos (el único que deja el backend; sin plan responde 409). El camino CON créditos NO
// pasa por acá —usa `useCrearReserva` + `useMarcarAsistenciaReserva`, donde el crédito se
// descuenta y queda auditado—, así que esta mutación nunca mueve dinero.
export function usePresenteSinReserva() {
    const qc = useQueryClient();
    return useMutation({
        mutationFn: ({ claseId, alumnoId }) => api.post(
            `/api/v1/asistencia/clases/${claseId}/sin-reserva`, { alumno_id: alumnoId },
        ).then((r) => r.data),
        onSuccess: () => {
            qc.invalidateQueries({ queryKey: ['asistencia'] });
            qc.invalidateQueries({ queryKey: ['reservas'] });
            qc.invalidateQueries({ queryKey: ['clases'] });
        },
    });
}

// Editar el WOD de una clase (`PUT /wods/{id}`): mueve el WOD, su "WOD del día" y las
// clases que lo comparten.
export function useGuardarWod() {
    const qc = useQueryClient();
    return useMutation({
        mutationFn: ({ wodId, payload, params }) => api.put(
            `/api/v1/wods/${wodId}`, payload, { params },
        ).then((r) => r.data),
        onSuccess: () => invalidarWodsYClases(qc),
    });
}

// Publicar el WOD de VARIOS días en una transacción (`POST /wods/batch-create`): el
// backend crea un WOD por fecha y vincula sus clases de una sola vez.
export function useCrearWodsBatch() {
    const qc = useQueryClient();
    return useMutation({
        mutationFn: ({ body, params }) => api.post(
            '/api/v1/wods/batch-create', body, { params },
        ).then((r) => r.data),
        onSuccess: () => invalidarWodsYClases(qc),
    });
}

// La VISTA PREVIA del archivo semanal del coach (Bloque D): sube el .xlsx y el backend
// devuelve los días que SÍ se pueden programar + los errores del archivo. No escribe nada
// (el guardado es `useProgramarSemana`), así que este POST se puede repetir sin miedo
// mientras el coach corrige la planilla.
export function usePrevisualizarSemana() {
    return useMutation({
        mutationFn: (archivo) => {
            const datos = new FormData();
            datos.append('archivo', archivo);
            return api.post('/api/v1/wods/semana-archivo', datos, {
                headers: { 'Content-Type': 'multipart/form-data' },
            }).then((r) => r.data);
        },
    });
}

// "Programar semana": publica los días revisados (1 WOD por día + el aviso de cada día)
// en UNA transacción. Mueve los WODs, las clases que los llevan y el carrusel de avisos
// del alumno, así que invalida las tres familias en un solo lugar.
export function useProgramarSemana() {
    const qc = useQueryClient();
    return useMutation({
        mutationFn: ({ body, params }) => api.post(
            '/api/v1/wods/programar-semana', body, { params },
        ).then((r) => r.data),
        onSuccess: () => {
            invalidarWodsYClases(qc);
            qc.invalidateQueries({ queryKey: ['marketing'] });
        },
    });
}

// Tomar/soltar una clase (`alcance`: sólo esa clase o las futuras del mismo horario;
// `modo_emergencia` para disciplinas que el coach no dicta — queda auditado).
export function useAccionClase() {
    const qc = useQueryClient();
    return useMutation({
        mutationFn: ({ claseId, accion, params }) => api.post(
            `/api/v1/clases/${claseId}/${accion}`, null, { params },
        ).then((r) => r.data),
        onSuccess: () => qc.invalidateQueries({ queryKey: ['clases'] }),
    });
}

// ── Bloque 6: los dos modales del Dashboard del coach ────────────────────────
// Los dos pedían su dato en un `useEffect` con `api.get` a mano: cada apertura del modal
// volvía a pedirlo. Ahora viven en la caché compartida (una entrada por alumno).

// Ficha acotada del alumno (P2): UN endpoint coach-scoped con los 4 datos que el coach
// puede ver (teléfono, alta, plan y créditos). No se reusa la del admin porque aquella
// pega a endpoints admin-only: un coach recibiría 403.
export function useFichaAlumnoCoach(coachId, alumnoId) {
    return useQuery({
        queryKey: claves.fichaAlumnoCoach(coachId, alumnoId),
        queryFn: async () => (await api.get(
            `/api/v1/fidelizacion/coach/${coachId}/alumno/${alumnoId}/ficha`,
        )).data || null,
        // Igual que el useEffect que reemplaza: la ficha se pide cuando hay alumno elegido.
        // Sin `staleTime` (el default 0) cada apertura revalida, y la caché sirve para
        // pintar la última ficha al instante mientras llega la respuesta nueva.
        enabled: Boolean(alumnoId),
    });
}

// D2: el coach carga/corrige peso y género desde la ficha (los dos datos que el motor de
// niveles necesita y que el alta vieja no pedía). Invalida la FAMILIA de fidelización (la ficha
// que se está mirando) y el lote de Progreso, porque el nivel del alumno depende de estos dos
// campos: sin invalidar, la tabla seguiría mostrando el badge "Sin datos".
export function useActualizarPerfilAlumnoCoach() {
    const qc = useQueryClient();
    return useMutation({
        mutationFn: ({ coachId, alumnoId, peso_kg, genero }) => api.put(
            `/api/v1/fidelizacion/coach/${coachId}/alumno/${alumnoId}/perfil`,
            { peso_kg, genero },
        ).then((r) => r.data),
        onSuccess: () => {
            qc.invalidateQueries({ queryKey: ['fidelizacion'] });
            qc.invalidateQueries({ queryKey: ['historial-rm', 'progreso-lote'] });
        },
    });
}

// Vista previa del correo de inactividad ANTES de mandarlo: el asunto y el HTML los
// renderiza el BACKEND con la MISMA función del envío real (`render_email_fidelizacion`),
// así que es un GET sin efectos secundarios (no registra ni manda nada) y se puede cachear
// por alumno. El envío (`useContactarAlumnoCoach`) no invalida a propósito: sólo escribe en
// notificaciones_enviadas y auditoría, no mueve ninguno de los datos que estas claves miran.
export function usePreviewContactoCoach(coachId, alumnoId) {
    return useQuery({
        queryKey: claves.previewContactoCoach(coachId, alumnoId),
        queryFn: async () => (await api.get(
            `/api/v1/fidelizacion/coach/${coachId}/contactar/${alumnoId}/preview`,
        )).data || null,
        enabled: Boolean(alumnoId),
    });
}

// Correo de contacto a un alumno en riesgo: es una ORDEN (queda en
// notificaciones_enviadas y en auditoría), no un dato que se cachee.
export function useContactarAlumnoCoach() {
    return useMutation({
        mutationFn: ({ coachId, alumnoId }) => api.post(
            `/api/v1/fidelizacion/coach/${coachId}/contactar/${alumnoId}`,
        ).then((r) => r.data),
    });
}

// Invitación externa (Parte H): nombre + correo libre. El `coach_id` sale del token del
// backend (no viaja en el body); es una ORDEN, no un dato que se cachee.
export function useInvitarExterno() {
    return useMutation({
        mutationFn: ({ nombre, correo }) => api.post(
            '/api/v1/coach/invitaciones-externas',
            { nombre, correo },
        ).then((r) => r.data),
    });
}


// ── Bloque 3 (parte A): catálogos y CRUD del panel admin ─────────────────────
// Acá viven las consultas y las mutaciones del CRUD del admin (disciplinas, horarios
// base, planes, usuarios/coaches, clases, bazar y la configuración del box). Poner la
// mutación junto a su clave evita el bug de siempre: guardar en una pantalla y que la
// otra siga mostrando lo viejo (que es de dónde salían los `fetchX()` a mano).

// Padrón por rol (`GET /usuarios/?rol=`): el rol va en la clave porque cambia la lista;
// el tenant lo deriva el backend del token (el query param se ignora).
// OJO: sin `estado`, el endpoint EXCLUYE las bajas (`estado != 'baja'`).
export function useUsuariosPorRol(rol) {
    return useQuery({
        queryKey: claves.usuariosRol(rol),
        queryFn: async () => (await api.get('/api/v1/usuarios/', {
            params: { rol },
        })).data || [],
        staleTime: 60_000,
        enabled: Boolean(rol),
    });
}

// Los DADOS DE BAJA de un rol (`GET /usuarios/?rol=&estado=baja`). El padrón general ya
// no las trae por defecto, así que la sección "Dados de baja" de Coaches las pide acá.
// Cuelga de `['usuarios']`: alta/edición/baja invalidan el prefijo y esta lista se
// refresca sola (la fila pasa de activa a dada de baja sin recargar la página).
export function useUsuariosBajaPorRol(rol) {
    return useQuery({
        queryKey: claves.usuariosBajaRol(rol),
        queryFn: async () => (await api.get('/api/v1/usuarios/', {
            params: { rol, estado: 'baja' },
        })).data || [],
        staleTime: 60_000,
        enabled: Boolean(rol),
    });
}

// Grid semanal de horarios base (lunes a domingo) del box.
// Alumnos del box para RESOLVER NOMBRES en la pestaña "Pago recurrente": el listado
// de suscripciones (`GET /suscripciones`) trae `usuario_id` y `mp_preapproval_id`
// pero no el nombre. Una sola consulta al tope del backend (1000) y `enabled`
// ligado a la pestaña: el padrón no paga este request.
// Cuelga de `['usuarios']`: dar de baja o editar un alumno la refresca sola.
export function useAlumnosParaRecurrente(habilitado = true) {
    return useQuery({
        queryKey: claves.alumnosRecurrente,
        queryFn: async () => (await api.get('/api/v1/usuarios/', {
            params: { rol: 'alumno', limit: 1000 },
        })).data || [],
        staleTime: 60_000,
        enabled: Boolean(habilitado),
    });
}

// Grid semanal de horarios base (lunes a domingo) del box.
export function useGridSemanalHorarios() {
    return useQuery({
        queryKey: claves.gridSemanalHorarios,
        queryFn: async () => (await api.get('/api/v1/horarios/grid-semanal')).data || [],
        staleTime: 300_000,
    });
}

// Clases del admin (`GET /clases/`, hasta 500). El filtro por disciplina lo aplica el
// backend (va en la clave); el recorte por turno lo hace la pantalla en memoria.
export function useClasesAdmin(disciplinaId = '') {
    return useQuery({
        queryKey: claves.clasesAdmin(disciplinaId),
        queryFn: async () => (await api.get('/api/v1/clases/', {
            params: disciplinaId ? { limit: 500, disciplina_id: disciplinaId } : { limit: 500 },
        })).data || [],
        staleTime: 60_000,
    });
}

// TODOS los planes (activos e inactivos) para administrarlos.
export function usePlanes() {
    return useQuery({
        queryKey: claves.planesTodos,
        // Igual que `usePlanesActivos`: sirve envuelto (`{planes: [...]}`) o pelado.
        queryFn: async () => {
            const data = (await api.get('/api/v1/planes')).data;
            const lista = data?.planes || data || [];
            return Array.isArray(lista) ? lista : [];
        },
        staleTime: 300_000,
    });
}

// Datos del box (`GET /tenants/me`): public_id, nombre y subdominio.
export function useTenantMe() {
    return useQuery({
        queryKey: claves.tenantMe,
        queryFn: async () => (await api.get('/api/v1/tenants/me')).data || null,
        staleTime: 300_000,
    });
}

// ── Bloque 3 (parte A): mutaciones del CRUD del admin ────────────────────────
// Contrato común: `{ id, payload }` -> con `id` es PUT (editar) y sin `id` es POST
// (crear). El payload lo arma la pantalla, que es la que conoce su formulario.

// Disciplinas: las miran Clases, Horarios, Coaches y el modal de clase -> por prefijo.
export function useGuardarDisciplina() {
    const qc = useQueryClient();
    return useMutation({
        mutationFn: ({ id, payload }) => (id
            ? api.put(`/api/v1/disciplinas/${id}`, payload)
            : api.post('/api/v1/disciplinas/', payload)).then((r) => r.data),
        onSuccess: () => qc.invalidateQueries({ queryKey: claves.disciplinas }),
    });
}

export function useEliminarDisciplina() {
    const qc = useQueryClient();
    return useMutation({
        mutationFn: (id) => api.delete(`/api/v1/disciplinas/${id}`).then((r) => r.data),
        onSuccess: () => qc.invalidateQueries({ queryKey: claves.disciplinas }),
    });
}

// Horarios base: crean/borran el grid semanal del box.
export function useGuardarHorarioBase() {
    const qc = useQueryClient();
    return useMutation({
        mutationFn: ({ id, payload }) => (id
            ? api.put(`/api/v1/horarios/${id}`, payload)
            : api.post('/api/v1/horarios', payload)).then((r) => r.data),
        onSuccess: () => qc.invalidateQueries({ queryKey: ['horarios'] }),
    });
}

export function useEliminarHorarioBase() {
    const qc = useQueryClient();
    return useMutation({
        mutationFn: (id) => api.delete(`/api/v1/horarios/${id}`).then((r) => r.data),
        onSuccess: () => qc.invalidateQueries({ queryKey: ['horarios'] }),
    });
}

// Clases: crear/editar/eliminar desde el modal. `['clases']` es el prefijo que comparten
// el listado del admin, el del coach y las clases por rango: todo lo montado se refresca.
export function useGuardarClase() {
    const qc = useQueryClient();
    return useMutation({
        mutationFn: ({ id, payload }) => (id
            ? api.put(`/api/v1/clases/${id}`, payload)
            : api.post('/api/v1/clases/', payload)).then((r) => r.data),
        onSuccess: () => qc.invalidateQueries({ queryKey: ['clases'] }),
    });
}

export function useEliminarClase() {
    const qc = useQueryClient();
    return useMutation({
        mutationFn: (id) => api.delete(`/api/v1/clases/${id}`).then((r) => r.data),
        onSuccess: () => qc.invalidateQueries({ queryKey: ['clases'] }),
    });
}

// Asignar (o reasignar) el coach de UNA clase desde la pantalla Asistencia del admin.
// Envía el PUT PARCIAL `{ coach_id }`: `ClaseUpdate` acepta solo ese campo y el backend valida
// coach-disciplina (con `?modo_emergencia=true` si es cobertura, que deja auditoría) y el cruce
// de horario (`_validar_cruce_coach`, 409 con el motivo). No sirve `useGuardarClase` porque esa
// mutación invalida solo `['clases']`; acá además se invalida `['asistencia']`, que es la lista
// de clases de hoy que alimenta Asistencia, el Dashboard y el Inicio móvil (así desaparece el
// "Sin coach" y se ve el coach asignado sin recargar).
export function useAsignarCoachClase() {
    const qc = useQueryClient();
    return useMutation({
        mutationFn: ({ claseId, coachId, modoEmergencia = false }) => api.put(
            `/api/v1/clases/${claseId}`,
            { coach_id: coachId },
            modoEmergencia ? { params: { modo_emergencia: true } } : undefined,
        ).then((r) => r.data),
        onSuccess: () => {
            qc.invalidateQueries({ queryKey: ['clases'] });
            qc.invalidateQueries({ queryKey: ['asistencia'] });
        },
    });
}

// Planes: lo que guarda el admin es lo que ve el alumno al solicitar plan.
export function useGuardarPlan() {
    const qc = useQueryClient();
    return useMutation({
        mutationFn: ({ id, payload }) => (id
            ? api.put(`/api/v1/planes/${id}`, payload)
            : api.post('/api/v1/planes', payload)).then((r) => r.data),
        onSuccess: () => qc.invalidateQueries({ queryKey: ['planes'] }),
    });
}

// Planes EXTENDIDOS (trimestral/semestral/anual): crear, editar SOLO el precio
// y activar/desactivar. Invalidan `['planes']` (el prefijo compartido con
// `planesActivos`), así el alumno ve el alta/baja sin recargar.
export function useCrearPlanExtendido() {
    const qc = useQueryClient();
    return useMutation({
        mutationFn: (payload) => api.post('/api/v1/planes-extendidos', payload).then((r) => r.data),
        onSuccess: () => qc.invalidateQueries({ queryKey: ['planes'] }),
    });
}

export function useEditarPrecioPlanExtendido() {
    const qc = useQueryClient();
    return useMutation({
        mutationFn: ({ id, precio_clp }) => api.put(`/api/v1/planes-extendidos/${id}`, { precio_clp }).then((r) => r.data),
        onSuccess: () => qc.invalidateQueries({ queryKey: ['planes'] }),
    });
}

export function useActivarPlanExtendido() {
    const qc = useQueryClient();
    return useMutation({
        mutationFn: ({ id, activo }) => api.put(`/api/v1/planes-extendidos/${id}/activo`, { activo }).then((r) => r.data),
        onSuccess: () => qc.invalidateQueries({ queryKey: ['planes'] }),
    });
}

// Matrícula del box (panel de Planes): activa/inactiva + monto + "activa desde" +
// cuántas se cobraron. El PUT invalida la familia `['matricula']`, así que la
// pantalla del alumno se entera del cambio sin recargar.
export function useMatriculaConfig() {
    return useQuery({
        queryKey: claves.matriculaConfig,
        queryFn: async () => (await api.get('/api/v1/matricula')).data || null,
        staleTime: 30_000,
    });
}

export function useGuardarMatriculaConfig() {
    const qc = useQueryClient();
    return useMutation({
        mutationFn: (payload) => api.put('/api/v1/matricula', payload).then((r) => r.data),
        onSuccess: () => qc.invalidateQueries({ queryKey: ['matricula'] }),
    });
}

export function useEliminarPlan() {
    const qc = useQueryClient();
    return useMutation({
        mutationFn: (id) => api.delete(`/api/v1/planes/${id}`).then((r) => r.data),
        onSuccess: () => qc.invalidateQueries({ queryKey: ['planes'] }),
    });
}

// Usuarios del box (coaches y alumnos): un hook para crear y editar. Invalida
// `['usuarios']` entero, que es el prefijo del padrón que miran Coaches y el modal de clase.
export function useGuardarUsuario() {
    const qc = useQueryClient();
    return useMutation({
        mutationFn: ({ id, payload }) => (id
            ? api.put(`/api/v1/usuarios/${id}`, payload)
            : api.post('/api/v1/usuarios/', payload)).then((r) => r.data),
        onSuccess: () => qc.invalidateQueries({ queryKey: ['usuarios'] }),
    });
}

// Baja de un usuario (soft delete en el backend: queda con `estado = baja`).
export function useDesactivarUsuario() {
    const qc = useQueryClient();
    return useMutation({
        mutationFn: (id) => api.delete(`/api/v1/usuarios/${id}`).then((r) => r.data),
        onSuccess: () => qc.invalidateQueries({ queryKey: ['usuarios'] }),
    });
}

// Borrado DEFINITIVO (hard delete) de un coach YA dado de baja. Es un endpoint
// aparte a propósito (`/permanente`): `DELETE /usuarios/{id}` sigue siendo baja
// lógica. El backend responde 409 si el coach está activo o si tiene historial
// (notificaciones/solicitudes) que impide el borrado; ese detalle se muestra tal
// cual en el modal (`error.response.data.detail`).
// Invalida `['usuarios']` (la fila desaparece del padrón) y `['coach-disciplinas']`
// (sus asignaciones se borran con él, y esa caché la lee el Dashboard del coach).
export function useBorrarUsuarioDefinitivo() {
    const qc = useQueryClient();
    return useMutation({
        mutationFn: (id) => api.delete(`/api/v1/usuarios/${id}/permanente`).then((r) => r.data),
        onSuccess: () => {
            qc.invalidateQueries({ queryKey: ['usuarios'] });
            qc.invalidateQueries({ queryKey: claves.coachDisciplinas });
        },
    });
}

// Disciplinas asignadas a un coach: reemplaza el set completo (no es un alta suelta), por
// eso es un único PUT con la lista entera.
export function useReemplazarCoachDisciplinas() {
    const qc = useQueryClient();
    return useMutation({
        mutationFn: (payload) => api.put(
            '/api/v1/coach-disciplinas/reemplazar', payload,
        ).then((r) => r.data),
        onSuccess: () => qc.invalidateQueries({ queryKey: claves.coachDisciplinas }),
    });
}

// Configuración bancaria del box: la ESCRIBE esta pantalla y la LEEN el Bazar del alumno y
// Solicitar plan (bloquean la transferencia si el box no tiene datos de pago cargados), así
// que se invalida por prefijo y no por la clave exacta del tenant.
export function useGuardarConfiguracion() {
    const qc = useQueryClient();
    return useMutation({
        mutationFn: (payload) => api.put('/api/v1/configuracion', payload).then((r) => r.data),
        onSuccess: () => qc.invalidateQueries({ queryKey: ['configuracion'] }),
    });
}

// Productos del bazar. OJO: crear y editar NO son simétricos:
//  - crear  -> POST /productos con FormData (multipart: 0..5 fotos en `files`,
//              la primera es la portada). Producto y galería se crean juntos.
//  - editar -> PUT /productos/{id} en JSON y la galería se toca con llamadas aparte
//              (un PUT JSON no puede llevar archivo).
//
// `galeria` es OPCIONAL y mantiene el flujo viejo de una sola foto:
//   { eliminar: [id...], archivos: [File...], orden: [{ id } | { nueva: indice }] }
// Antes de tocar nada se valida el tope FINAL (existentes - eliminadas + nuevas).
// Después se suben las fotos nuevas; si la galería está llena se libera primero
// una de las marcadas (nunca la última) para no chocar con el tope del backend,
// así reemplazar las 5 fotos por otras 5 funciona. Al final se borran las que
// sobraban y se manda el orden COMPLETO. `orden` mezcla ids existentes con
// posiciones `nueva`; el hook traduce esas posiciones a los ids que devolvió el
// POST, en el mismo orden en que viajaron los archivos.
export function useGuardarProducto() {
    const qc = useQueryClient();
    return useMutation({
        mutationFn: async ({ id, payload, imagen, galeria }) => {
            if (id) {
                // El tope se valida ANTES del PUT: si se excede, el producto no debe
                // quedar con los otros campos guardados y la galería sin cambios.
                const MAX_FOTOS = 5;
                if (galeria) {
                    const eliminadas = (galeria.eliminar || []).length;
                    const nuevas = (galeria.archivos || []).length;
                    const existentes = galeria.totalExistentes
                        ?? ((galeria.orden || []).filter((item) => item?.id).length
                            + eliminadas);
                    if (existentes - eliminadas + nuevas > MAX_FOTOS) {
                        throw new Error(`Máximo ${MAX_FOTOS} fotos por producto.`);
                    }
                }

                const res = await api.put(`/api/v1/productos/${id}`, payload);

                // Compatibilidad con el flujo de una sola foto (reemplaza la portada).
                if (imagen) {
                    const dataImagen = new FormData();
                    dataImagen.append('file', imagen);
                    await api.post(`/api/v1/productos/${id}/imagen`, dataImagen, {
                        headers: { 'Content-Type': 'multipart/form-data' },
                    });
                }

                if (galeria) {
                    const pendientesEliminar = [...(galeria.eliminar || [])];
                    const pendientesSubir = [...(galeria.archivos || [])];
                    const orden = (galeria.orden || []).filter(Boolean);
                    // Todos los ids que YA existían (conservados + eliminados) sirven
                    // para distinguir las fotos nuevas en la respuesta del POST.
                    const idsExistentes = new Set([
                        ...orden.filter((item) => item.id).map((item) => item.id),
                        ...pendientesEliminar,
                    ]);
                    let total = galeria.totalExistentes ?? idsExistentes.size;
                    const respuestas = [];

                    const subir = async (archivos) => {
                        if (!archivos.length) return;
                        const dataImagenes = new FormData();
                        archivos.forEach((archivo) => dataImagenes.append('files', archivo));
                        respuestas.push((await api.post(
                            `/api/v1/productos/${id}/imagenes`, dataImagenes,
                            { headers: { 'Content-Type': 'multipart/form-data' } },
                        )).data || []);
                        total += archivos.length;
                    };
                    const borrar = async (imagenId) => {
                        await api.delete(`/api/v1/productos/${id}/imagenes/${imagenId}`);
                        total -= 1;
                    };

                    // El backend limita a 5 EN TOTAL. Si el resultado ya no cabe, se
                    // corta ANTES de tocar nada (el modal también lo impide).
                    if (total - pendientesEliminar.length + pendientesSubir.length > MAX_FOTOS) {
                        throw new Error(`Máximo ${MAX_FOTOS} fotos por producto.`);
                    }

                    // Se sube de a tandas: si la galería está llena, primero se libera
                    // UNA foto marcada (nunca la última existente) y se sube el
                    // reemplazo. Así reemplazar las 5 fotos por otras 5 funciona sin
                    // chocar con el tope del backend en ningún momento.
                    while (pendientesSubir.length) {
                        while (total >= MAX_FOTOS && pendientesEliminar.length && total > 1) {
                            await borrar(pendientesEliminar.shift());
                        }
                        const cupo = MAX_FOTOS - total;
                        if (cupo <= 0) {
                            throw new Error(`Máximo ${MAX_FOTOS} fotos por producto.`);
                        }
                        await subir(pendientesSubir.splice(0, cupo));
                    }
                    // Ya están todas las nuevas: se borran las viejas que sobraban.
                    while (pendientesEliminar.length) {
                        await borrar(pendientesEliminar.shift());
                    }

                    if (orden.length) {
                        // Los POST devuelven la galería completa y pueden venir repetidos
                        // entre tandas: se deduplica por id y se ordena por `orden`.
                        const porId = new Map();
                        respuestas.flat().forEach((foto) => porId.set(foto.id, foto));
                        const idsNuevos = [...porId.values()]
                            .filter((foto) => !idsExistentes.has(foto.id))
                            .sort((a, b) => ((a.orden ?? 0) - (b.orden ?? 0)) || (a.id - b.id))
                            .map((foto) => foto.id);
                        let siguienteNuevo = 0;
                        const imagenIds = orden
                            .map((item) => item.id ?? idsNuevos[siguienteNuevo++])
                            .filter(Boolean);
                        if (imagenIds.length !== orden.length) {
                            throw new Error(
                                'No se pudo restaurar el orden de las fotos. Vuelve a intentarlo.',
                            );
                        }
                        await api.put(`/api/v1/productos/${id}/imagenes/orden`, {
                            imagen_ids: imagenIds,
                        });
                    }
                }
                return res.data;
            }

            // El alta manda TODAS las fotos en el FormData (`files`) junto con los
            // datos: el backend crea producto + galería de forma atómica. El bloque
            // `galeria` queda como compatibilidad para un llamador viejo que suba
            // las fotos restantes después del POST.
            const creado = (await api.post('/api/v1/productos', payload, {
                headers: { 'Content-Type': 'multipart/form-data' },
            })).data;

            // Compatibilidad: un llamador viejo puede mandar los datos sin fotos y
            // dejar los archivos en `galeria.archivos`; se suben después del POST.
            if (galeria?.archivos?.length && creado?.id) {
                const dataImagenes = new FormData();
                galeria.archivos.forEach((archivo) => dataImagenes.append('files', archivo));
                await api.post(`/api/v1/productos/${creado.id}/imagenes`, dataImagenes, {
                    headers: { 'Content-Type': 'multipart/form-data' },
                });
            }
            return creado;
        },
        onSuccess: () => qc.invalidateQueries({ queryKey: ['productos'] }),
    });
}

// Baja de producto: el DELETE lo deja en `activo=false` (el registro no se borra). Lo ven el
// inventario del admin y el Bazar del alumno, que comparten el prefijo `['productos']`.
export function useEliminarProducto() {
    const qc = useQueryClient();
    return useMutation({
        mutationFn: (id) => api.delete(`/api/v1/productos/${id}`).then((r) => r.data),
        onSuccess: () => qc.invalidateQueries({ queryKey: ['productos'] }),
    });
}

// ── Bloque 3 (parte B): Reportes & Analytics ─────────────────────────────────
// Movimientos de finanzas que muestra el detalle de Reportes. Se pide UNA vez y se
// invalida al registrar un movimiento (abajo), así que sirve también si otra pantalla
// empieza a mostrar la misma lista.
export function useTransaccionesFinanzas() {
    return useQuery({
        queryKey: claves.transaccionesFinanzas,
        queryFn: async () => (await api.get('/api/v1/finanzas/transacciones')).data || [],
        // 1 min: el detalle cambia sólo cuando alguien registra un movimiento (y eso
        // invalida la clave), así que volver a la pantalla no cuesta otra request.
        staleTime: 60_000,
    });
}

// Alta de un movimiento (ingreso/egreso). El payload lo arma la pantalla tal cual lo
// mandaba antes (`...movForm`, `monto` numérico y `tenant_id`).
// Invalida DOS prefijos: `['finanzas']` (la lista del detalle) y `['reportes']` (un
// movimiento mueve el ingreso neto del mes, el MRR y el ARPU del reporte, y esos
// mismos números son las tarjetas del Dashboard). Antes la pantalla volvía a pedir
// `/reportes/` a mano después de guardar; ahora basta con invalidar el prefijo.
export function useCrearTransaccionFinanzas() {
    const qc = useQueryClient();
    return useMutation({
        mutationFn: (payload) => api.post('/api/v1/finanzas/transaccion', payload).then((r) => r.data),
        onSuccess: () => {
            qc.invalidateQueries({ queryKey: ['finanzas'] });
            qc.invalidateQueries({ queryKey: ['reportes'] });
        },
    });
}

// Descarga del Excel de ventas del mes (`GET /reportes/monthly-sales`). NO es una
// consulta cacheable: la respuesta es un Blob y, cuando el backend falla, un JSON de
// error con el MISMO content-type de blob — quien llama decide (mira el content-type)
// y muestra el `detail`. Por eso va como mutación y no invalida nada.
export function useDescargarReporteVentas() {
    return useMutation({
        mutationFn: ({ tenantId, mes, anio }) => api({
            method: 'GET',
            url: '/api/v1/reportes/monthly-sales',
            params: { tenant_id: tenantId, mes, anio },
            responseType: 'blob',
            headers: {
                Accept: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
            },
        }),
    });
}

// ── A5: padrón de alumnos (tabla del admin, escritorio y móvil) ──────────────
// Devuelve `{ lista, total }`: el total sin paginar viene en el header X-Total-Count y
// es el que alimentan el pie ("Mostrando A-B de N") y el cálculo de páginas.
export function useAlumnosPaginados({
    rol = 'alumno', porPagina = 25, pagina = 1, buscar = '', estado = '',
    excluirPrueba = false, alta = '', plan = '', conBeneficios = false,
} = {}) {
    return useQuery({
        queryKey: claves.alumnosPaginados(
            rol, porPagina, pagina, buscar, estado, excluirPrueba, alta, plan,
            conBeneficios),
        queryFn: async () => {
            const resp = await api.get('/api/v1/usuarios/', {
                params: paramsAlumnos({
                    rol, porPagina, pagina, buscar, estado, excluirPrueba, alta, plan,
                    conBeneficios,
                }),
            });
            return {
                lista: resp.data || [],
                total: Number(resp.headers?.['x-total-count'] ?? 0),
            };
        },
        staleTime: 30_000,
        // Al cambiar de página o al buscar, la tabla anterior se queda en pantalla hasta
        // que llega la nueva (mismo criterio que el historial del alumno y el churn).
        placeholderData: keepPreviousData,
    });
}

// Conteo de los chips Todos / Con plan / Sin plan del padrón
// (`GET /usuarios/conteo-plan`). Respeta estado, excluir_prueba y alta; NO manda
// `buscar` a propósito. Sin `placeholderData`: mientras llega el conteo el hook
// devuelve `undefined` y los chips se muestran sin número (nunca un 0 inventado).
export function useConteoPlanAlumnos({
    estado = '', excluirPrueba = false, alta = '',
} = {}) {
    return useQuery({
        queryKey: claves.conteoPlanAlumnos(estado, excluirPrueba, alta),
        queryFn: async () => (await api.get('/api/v1/usuarios/conteo-plan', {
            params: paramsConteoPlan({ estado, excluirPrueba, alta }),
        })).data || null,
        staleTime: 30_000,
    });
}

// Suscripciones ACTIVAS del box (`GET /suscripciones?estado=activo`).
export function useSuscripcionesActivas() {
    return useQuery({
        queryKey: claves.suscripcionesActivas,
        queryFn: async () => (await api.get('/api/v1/suscripciones', {
            params: { estado: 'activo' },
        })).data || [],
        staleTime: 60_000,
    });
}

// Suscripciones VENCIDAS/INACTIVAS del box: se combinan con las activas para que
// las columnas "Plan activo" y "Vence" muestren el ÚLTIMO plan de un alumno
// vencido (no "Sin plan"/"-"). El servidor filtra por estado.
export function useSuscripcionesHistoricas() {
    return useQuery({
        queryKey: claves.suscripcionesHistoricas,
        queryFn: async () => {
            const [vencidas, inactivas] = await Promise.all([
                api.get('/api/v1/suscripciones', { params: { estado: 'vencido' } }),
                api.get('/api/v1/suscripciones', { params: { estado: 'inactiva' } }),
            ]);
            return [...(vencidas.data || []), ...(inactivas.data || [])];
        },
        staleTime: 60_000,
    });
}

// Suscripciones CON COBRO AUTOMÁTICO del box (`GET /suscripciones?recurrente=true`).
// El criterio lo aplica el SERVIDOR (`mp_preapproval_id IS NOT NULL`): antes la
// pestaña "Pago recurrente" pedía la lista de ACTIVAS (`?estado=activo`) y volvía a
// filtrar en el navegador, así que dejaba afuera los cobros que MP todavía no
// autorizó (`pendiente`) y los que ya pasaron su periodo (`vencido`) — los dos son
// igual de recurrentes y son justo los que el admin necesita ver para cancelarlos.
export function useSuscripcionesRecurrentes() {
    return useQuery({
        queryKey: claves.suscripcionesRecurrentes,
        queryFn: async () => (await api.get('/api/v1/suscripciones', {
            params: { recurrente: true },
        })).data || [],
        staleTime: 60_000,
    });
}

// "Cargar plan existente": da de alta un plan que el alumno YA tenia en BoxMagic
// (la plata ya se cobro alla). NO registra ningun cobro ni ingreso. Solo funciona
// si el alumno NO tiene un plan vigente (el backend responde 409 si lo tiene).
// Invalida TODO lo que muestra el plan del alumno para que la ficha, el padron y
// el panel de Activacion (['migracion-boxmagic']) se actualicen de una vez:
// `['suscripciones']` (ficha + "Plan Activo"), `['usuarios']` (padron),
// `['membresia']` (creditos del alumno), `['reportes']` (el plan mueve tarjetas del
// Dashboard) y `['migracion-boxmagic']` (el alumno activado sale del embudo).
export function useCargarPlanExistente() {
    const qc = useQueryClient();
    return useMutation({
        mutationFn: (payload) => api.post(
            '/api/v1/suscripciones/cargar-existente', payload,
        ).then((r) => r.data),
        onSuccess: () => {
            qc.invalidateQueries({ queryKey: ['suscripciones'] });
            qc.invalidateQueries({ queryKey: ['usuarios'] });
            qc.invalidateQueries({ queryKey: claves.membresia });
            qc.invalidateQueries({ queryKey: ['reportes'] });
            qc.invalidateQueries({ queryKey: ['migracion-boxmagic'] });
        },
    });
}

// Carga manual de un plan EXTENDIDO (alumno migrado, sin cobro): el backend
// reutiliza o crea OCULTO el plan extendido de (plan base + periodo), así que
// se invalida también `['planes']` para refrescar el panel del admin.
export function useCargarPlanExtendido() {
    const qc = useQueryClient();
    return useMutation({
        mutationFn: (payload) => api.post(
            '/api/v1/suscripciones/cargar-extendido', payload,
        ).then((r) => r.data),
        onSuccess: () => {
            qc.invalidateQueries({ queryKey: ['suscripciones'] });
            qc.invalidateQueries({ queryKey: ['usuarios'] });
            qc.invalidateQueries({ queryKey: claves.membresia });
            qc.invalidateQueries({ queryKey: ['reportes'] });
            qc.invalidateQueries({ queryKey: ['migracion-boxmagic'] });
            qc.invalidateQueries({ queryKey: ['planes'] });
        },
    });
}

// "Cargar plan con cobro" (ficha del alumno): alta manual CON cobro. El backend
// calcula el inicio (hoy o al vencer el plan actual), valida el precio, crea la
// suscripción + pago aprobado + transacción y guarda el descuento si se pidió.
// Invalida lo mismo que las otras cargas MÁS los desgloses de plata (la caja,
// el MRR y los pagos del día cambian con este alta).
export function useCargarPlanConCobro() {
    const qc = useQueryClient();
    return useMutation({
        mutationFn: (payload) => api.post(
            '/api/v1/suscripciones/cargar-con-cobro', payload,
        ).then((r) => r.data),
        onSuccess: () => {
            qc.invalidateQueries({ queryKey: ['suscripciones'] });
            qc.invalidateQueries({ queryKey: ['usuarios'] });
            qc.invalidateQueries({ queryKey: claves.membresia });
            qc.invalidateQueries({ queryKey: ['reportes'] });
            qc.invalidateQueries({ queryKey: ['kpis'] });
            qc.invalidateQueries({ queryKey: ['historial-alumno'] });
            qc.invalidateQueries({ queryKey: ['migracion-boxmagic'] });
            // "Paga después": nace una deuda -> refresca la tarjeta y la lista
            // "Pagos diferidos" del panel del admin.
            qc.invalidateQueries({ queryKey: ['pagos-diferidos'] });
        },
    });
}

// Descuento por convenio del alumno (`PUT /usuarios/{id}/descuento-convenio`).
// `pct = null` (o 0) lo quita. La ficha actualiza su estado local con la
// respuesta; se invalida `['usuarios']` para que el padrón no quede viejo.
export function useActualizarDescuentoConvenio() {
    const qc = useQueryClient();
    return useMutation({
        mutationFn: ({ alumnoId, pct }) => api.put(
            `/api/v1/usuarios/${alumnoId}/descuento-convenio`, { pct },
        ).then((r) => r.data),
        onSuccess: () => {
            qc.invalidateQueries({ queryKey: ['usuarios'] });
            qc.invalidateQueries({ queryKey: ['beneficios'] });
        },
    });
}

// CANCELAR el COBRO AUTOMÁTICO de una suscripción
// (`POST /suscripciones/{id}/cancelar-recurrente`). Sólo le pide a Mercado Pago que
// deje de cobrar: NO da de baja al alumno ni le quita el acceso (conserva el periodo
// que ya pagó). El `estado` de la suscripción lo escribe el webhook de MP
// (`procesar_preapproval`), así que se invalidan las DOS familias: `['suscripciones']`
// (la pestaña "Pago recurrente" y "Plan Activo") y `['usuarios']` (el padrón).
// El motivo del rechazo viaja en `error.response.data.detail` (409 sin cobro
// automático, 502 si MP no confirma).
export function useCancelarPagoRecurrente() {
    const qc = useQueryClient();
    return useMutation({
        mutationFn: (suscripcionId) => api.post(
            `/api/v1/suscripciones/${suscripcionId}/cancelar-recurrente`,
        ).then((r) => r.data),
        onSuccess: () => {
            qc.invalidateQueries({ queryKey: ['suscripciones'] });
            qc.invalidateQueries({ queryKey: ['usuarios'] });
        },
    });
}

// EDITAR una suscripción ya cargada (`PUT /suscripciones/{id}`): corrección de
// datos del admin (plan, vencimiento y clases), NO una compra. El backend NO
// crea pagos ni toca `transacciones_financieras`:
// por eso no se invalida nada de caja, pero SÍ lo que lee la membresía del
// alumno (ficha, padrón, historial y los tableros que la resumen), porque el
// plan y el vencimiento corregidos mueven esas cifras.
export function useEditarSuscripcion() {
    const qc = useQueryClient();
    return useMutation({
        mutationFn: ({ suscripcionId, payload }) => api.put(
            `/api/v1/suscripciones/${suscripcionId}`, payload,
        ).then((r) => r.data),
        onSuccess: () => {
            qc.invalidateQueries({ queryKey: ['suscripciones'] });
            qc.invalidateQueries({ queryKey: ['usuarios'] });
            qc.invalidateQueries({ queryKey: claves.membresia });
            qc.invalidateQueries({ queryKey: ['reportes'] });
            qc.invalidateQueries({ queryKey: ['historial-alumno'] });
            qc.invalidateQueries({ queryKey: ['migracion-boxmagic'] });
        },
    });
}

// PREVIA de "Anular plan" (`GET /suscripciones/{id}/anulacion-previa`):
// `{reservas_futuras: N}` para el aviso naranja del modal. Se pide recién al
// abrir el modal (`habilitado`); si falla devuelve 0 (el aviso no se pinta y el
// POST igual valida todo en el backend).
export function useAnulacionPrevia(suscripcionId, habilitado = true) {
    return useQuery({
        queryKey: claves.anulacionPrevia(suscripcionId),
        queryFn: async () => {
            if (!suscripcionId) return { reservas_futuras: 0 };
            try {
                const data = (await api.get(
                    `/api/v1/suscripciones/${suscripcionId}/anulacion-previa`,
                )).data;
                return { reservas_futuras: Number(data?.reservas_futuras) || 0 };
            } catch {
                return { reservas_futuras: 0 };
            }
        },
        staleTime: 0,
        enabled: Boolean(habilitado && suscripcionId),
    });
}

// ANULAR un plan desde la ficha (`POST /suscripciones/{id}/anular`): anulación
// DEFINITIVA. NO toca el dinero (pago, ingreso y `precio_pagado_clp` intactos)
// y no avisa a la alumna; sí cancela las reservas futuras de ESE plan. Se
// invalida lo mismo que `useEditarSuscripcion` MÁS `['reservas']` y
// `['clases']` (se cancelaron reservas y bajó el aforo) y `['kpis']`.
export function useAnularSuscripcion() {
    const qc = useQueryClient();
    return useMutation({
        mutationFn: ({ suscripcionId, motivo, motivoTexto }) => api.post(
            `/api/v1/suscripciones/${suscripcionId}/anular`,
            cuerpoAnulacion(motivo, motivoTexto),
        ).then((r) => r.data),
        onSuccess: () => {
            qc.invalidateQueries({ queryKey: ['suscripciones'] });
            qc.invalidateQueries({ queryKey: ['usuarios'] });
            qc.invalidateQueries({ queryKey: claves.membresia });
            qc.invalidateQueries({ queryKey: ['reportes'] });
            qc.invalidateQueries({ queryKey: ['historial-alumno'] });
            qc.invalidateQueries({ queryKey: ['migracion-boxmagic'] });
            qc.invalidateQueries({ queryKey: ['reservas'] });
            qc.invalidateQueries({ queryKey: ['clases'] });
            qc.invalidateQueries({ queryKey: ['kpis'] });
        },
    });
}

// ══════════════════════════════════════════════════════════════════════════════
// BLOQUE 2 (MARKETING) — los avisos del carrusel "Novedades del box"
// ══════════════════════════════════════════════════════════════════════════════
// Un aviso se publica UNA vez y lo miran DOS pantallas muy distintas: la tabla del
// panel Marketing del admin (con su filtro) y el carrusel del Inicio del alumno.
// Por eso toda mutación invalida el prefijo `['marketing']` completo: no hay que
// acordarse de refrescar ninguna de las dos.
//
// Los helpers de payload (FormData del POST, JSON del PUT, validación espejo del
// backend) viven en `utils/avisosMarketing.js`: es JS puro y `scripts/test-marketing.mjs`
// los prueba sin navegador.

export function useAvisosMarketing(filtro = 'todos') {
    return useQuery({
        queryKey: claves.avisosMarketing(filtro),
        queryFn: async () => (await api.get('/api/v1/marketing', {
            params: { filtro },
        })).data || [],
        staleTime: 30_000,
    });
}

// Lo que pinta el carrusel del Inicio del alumno: SÓLO los vigentes hoy, ya
// ordenados por el backend (fijados primero). Sin avisos, la sección no se dibuja.
export function useAvisosMarketingVigentes({ enabled = true } = {}) {
    return useQuery({
        queryKey: claves.avisosMarketingVigentes,
        queryFn: async () => (await api.get('/api/v1/marketing/vigentes')).data || [],
        staleTime: 5 * 60_000,
        enabled,
    });
}

// Crear y editar NO son simétricos (mismo criterio que los productos del Bazar):
//  - crear  -> POST /marketing multipart (el flyer viaja en `file`).
//  - editar -> PUT /marketing/{id} en JSON y, si hay flyer NUEVO, un POST aparte a
//              /marketing/{id}/imagen (un PUT JSON no puede llevar archivo).
export function useGuardarAvisoMarketing() {
    const qc = useQueryClient();
    return useMutation({
        mutationFn: async ({ id, formData, payload, imagen }) => {
            if (id) {
                const res = await api.put(`/api/v1/marketing/${id}`, payload);
                if (imagen) {
                    const dataImagen = new FormData();
                    dataImagen.append('file', imagen);
                    await api.post(`/api/v1/marketing/${id}/imagen`, dataImagen, {
                        headers: { 'Content-Type': 'multipart/form-data' },
                    });
                }
                return res.data;
            }
            return (await api.post('/api/v1/marketing', formData, {
                headers: { 'Content-Type': 'multipart/form-data' },
            })).data;
        },
        onSuccess: () => qc.invalidateQueries({ queryKey: ['marketing'] }),
    });
}

// Quitar el flyer (la tarjeta vuelve a pintarse con el color de su tipo).
export function useQuitarFlyerAviso() {
    const qc = useQueryClient();
    return useMutation({
        mutationFn: (id) => api.delete(`/api/v1/marketing/${id}/imagen`).then((r) => r.data),
        onSuccess: () => qc.invalidateQueries({ queryKey: ['marketing'] }),
    });
}

// Eliminar el aviso: sale del carrusel al instante (y el backend borra su flyer).
export function useEliminarAviso() {
    const qc = useQueryClient();
    return useMutation({
        mutationFn: (id) => api.delete(`/api/v1/marketing/${id}`).then((r) => r.data),
        onSuccess: () => qc.invalidateQueries({ queryKey: ['marketing'] }),
    });
}

// El aviso rápido del COACH (publicar desde la Gestión de Clases): la única mutación
// de avisos que NO nace en el panel del admin. Va por JSON y con un payload de un solo
// campo (`{ texto }`): el tipo, la ventana de HOY y el título los fija el backend
// (`app/services/avisos_marketing.py: payload_aviso_rapido`). Invalida el MISMO
// prefijo `['marketing']` que el resto: con eso el carrusel del alumno y la tabla del
// admin se refrescan solos.
export function usePublicarAvisoRapido() {
    const qc = useQueryClient();
    return useMutation({
        mutationFn: (payload) => api.post('/api/v1/marketing/aviso-rapido', payload)
            .then((r) => r.data),
        onSuccess: () => qc.invalidateQueries({ queryKey: ['marketing'] }),
    });
}


// ── Fase 4: Sistema de Referidos ─────────────────────────────────────────────
// El código propio lo genera el backend al activar un plan. Un 404 es un estado
// de negocio ("todavía no tienes código"), no un fallo de red: no se reintenta
// ni se pinta como error rojo. El 403/500 sí se reintenta como el resto.
export function useMiCodigoReferido({ enabled = true } = {}) {
    return useQuery({
        queryKey: claves.miCodigoReferido,
        queryFn: async () => (await api.get('/api/v1/referidos/mi-codigo')).data,
        staleTime: 5 * 60_000,
        enabled,
        retry: (intentos, error) => error?.response?.status !== 404 && intentos < 2,
    });
}

// Métricas del programa de referidos del box (Marketing → Referidos): aplicados /
// pendientes / convertidos, alumnos que más traen y tabla por canal/campaña.
// Aislado por tenant en el backend. Cuelga de `['referidos']` para refrescarse
// junto con la configuración y la tarjeta.
export function useMetricasReferidos() {
    return useQuery({
        queryKey: ['referidos', 'metricas'],
        queryFn: async () => (await api.get('/api/v1/referidos/metricas')).data,
        staleTime: 60_000,
    });
}

// Configuración del box (sólo admin). Sin fila, el backend devuelve los
// defaults con `configurada=false`; leerla NO crea nada en la BD.
export function useConfiguracionReferidos() {
    return useQuery({
        queryKey: claves.configuracionReferidos,
        queryFn: async () => (await api.get('/api/v1/referidos/configuracion')).data,
        staleTime: 60_000,
    });
}

export function useGuardarConfiguracionReferidos() {
    const qc = useQueryClient();
    return useMutation({
        mutationFn: (payload) => api.put('/api/v1/referidos/configuracion', payload)
            .then((r) => r.data),
        onSuccess: () => qc.invalidateQueries({ queryKey: ['referidos'] }),
    });
}

// La tarjeta FIJA del carrusel "Novedades del box" (migración 058). El backend
// devuelve el copy EFECTIVO (defaults resueltos), así que una fila inexistente
// no es un error. La lee el alumno en su Inicio y el admin en Marketing →
// Referidos: misma clave, misma request. `staleTime` alto porque este texto
// cambia poquísimo; guardar invalida `['referidos']` y refresca a los dos.
export function useTarjetaReferidos({ enabled = true } = {}) {
    return useQuery({
        queryKey: claves.tarjetaReferidos,
        queryFn: async () => (await api.get('/api/v1/referidos/tarjeta')).data,
        staleTime: 5 * 60_000,
        enabled,
    });
}

export function useGuardarTarjetaReferidos() {
    const qc = useQueryClient();
    return useMutation({
        mutationFn: (payload) => api.put('/api/v1/referidos/tarjeta', payload)
            .then((r) => r.data),
        onSuccess: () => qc.invalidateQueries({ queryKey: ['referidos'] }),
    });
}

// Aplicar el código de OTRA persona (el invitado). No invalida `mi-codigo`
// porque el código propio no cambia: el resultado se guarda en el componente.
export function useValidarCodigoReferido() {
    return useMutation({
        mutationFn: (codigo) => api.post('/api/v1/referidos/validar-codigo', { codigo })
            .then((r) => r.data),
    });
}

// La invitación de OTRO alumno que trajo a este usuario. El backend responde
// SIEMPRE 200 (`{codigo: null}` si no lo invitó nadie): es un estado normal, no
// un error, así que no hace falta `retry` especial ni pintar nada en rojo.
export function useMiInvitacion({ enabled = true } = {}) {
    return useQuery({
        queryKey: claves.miInvitacion,
        queryFn: async () => (await api.get('/api/v1/referidos/mi-invitacion')).data,
        staleTime: 5 * 60_000,
        enabled,
    });
}

// Invitar a un amigo por correo (migración 054). El token y el enlace los arma
// el backend; acá sólo viaja el correo. Invalidar `['referidos']` refresca la
// familia entera (incluida `mi-invitacion` si el alumno invitado ya se registró).
export function useInvitarAlumno() {
    const qc = useQueryClient();
    return useMutation({
        mutationFn: (correo) => api.post('/api/v1/referidos/invitaciones', { correo })
            .then((r) => r.data),
        onSuccess: () => qc.invalidateQueries({ queryKey: ['referidos'] }),
    });
}

// ── Parte C: tramos del invitador (escalera por ciclo) ──────────────────────
// Un cambio en la escalera invalida `['referidos']`: la pantalla del admin, la
// tarjeta publicada y el bloque "Tu ciclo" del alumno se pintan del mismo backend.
export function useTramosReferidos() {
    return useQuery({
        queryKey: claves.tramosReferidos,
        queryFn: async () => (await api.get('/api/v1/referidos/tramos')).data,
        staleTime: 30_000,
    });
}

export function useGuardarTramoReferido() {
    const qc = useQueryClient();
    return useMutation({
        mutationFn: ({ id, payload }) => (id
            ? api.put(`/api/v1/referidos/tramos/${id}`, payload)
            : api.post('/api/v1/referidos/tramos', payload)).then((r) => r.data),
        onSuccess: () => qc.invalidateQueries({ queryKey: ['referidos'] }),
    });
}

export function useEliminarTramoReferido() {
    const qc = useQueryClient();
    return useMutation({
        mutationFn: (id) => api.delete(`/api/v1/referidos/tramos/${id}`)
            .then((r) => r.data),
        onSuccess: () => qc.invalidateQueries({ queryKey: ['referidos'] }),
    });
}

// REGISTRO de premios por ciclo (solo lectura). `estado='todas'` = el registro
// completo; los premios se aplican solos al cerrar el ciclo, así que no hay
// mutaciones de confirmar/rechazar desde la UI.
export function usePremiosTramo(estado = 'todas') {
    return useQuery({
        queryKey: claves.premiosTramo(estado),
        queryFn: async () => (await api.get('/api/v1/referidos/tramos/premios', {
            params: { estado },
        })).data,
        staleTime: 15_000,
    });
}

// "Tu ciclo" de Invita y Gana: ciclo en curso, escalón alcanzado y cuánto falta.
export function useMiProgresoReferidos({ enabled = true } = {}) {
    return useQuery({
        queryKey: claves.miProgreso,
        queryFn: async () => (await api.get('/api/v1/referidos/mi-progreso')).data,
        enabled,
        staleTime: 30_000,
    });
}

// Panel de ACTIVACIÓN de la migración BoxMagic (TEMPORAL): el embudo completo en UNA
// respuesta (`GET /api/v1/migracion-boxmagic/activacion` devuelve `alumnos` + `resumen`,
// ya calculados en el backend). Mismo patrón que `useAvisosMarketing`; `staleTime` de 30 s
// porque el dato se mueve mientras el admin va activando alumnos a mano.
// Las reglas de conteo/filtrado/badges viven en `utils/migracionActivacion.js` (JS puro,
// probado por `scripts/test-migracion-activacion.mjs`), no en el componente.
export function useMigracionActivacion() {
    return useQuery({
        queryKey: claves.migracionActivacion,
        queryFn: async () => (await api.get('/api/v1/migracion-boxmagic/activacion')).data
            || { alumnos: [], resumen: {} },
        staleTime: 30_000,
    });
}

// Alta MANUAL en el padrón de Activación ("+ Agregar alumno"): nombre + correo,
// origen 'manual' y etapa 'sin_invitar' (no manda correos). El backend responde
// 409 con el motivo (correo ya en el padrón / ya es cuenta de la app) y ese texto
// se muestra tal cual en el modal; al crear se invalida la lista del panel.
export function useCrearCandidatoManual() {
    const qc = useQueryClient();
    return useMutation({
        mutationFn: async (payload) => (
            await api.post('/api/v1/migracion-boxmagic/activacion', payload)
        ).data,
        onSuccess: () => qc.invalidateQueries({ queryKey: claves.migracionActivacion }),
    });
}

// Panel de RECUPERACIÓN de la migración BoxMagic (TEMPORAL): los alumnos inactivos del
// box y el estado de la oferta que se les mandó (`GET .../recuperacion` devuelve
// `alumnos` + `resumen`, ya calculados en el backend). Mismo patrón que
// `useMigracionActivacion`; `staleTime` de 30 s porque el dato se mueve mientras el
// admin va configurando ofertas y marcando recuperados.
// Las reglas de conteo/filtrado/badges viven en `utils/migracionRecuperacion.js` (JS
// puro, probado por `scripts/test-migracion-recuperacion.mjs`), no en el componente.
export function useMigracionRecuperacion() {
    return useQuery({
        queryKey: claves.migracionRecuperacion,
        queryFn: async () => (await api.get('/api/v1/migracion-boxmagic/recuperacion')).data
            || { alumnos: [], resumen: {} },
        staleTime: 30_000,
    });
}

// Corrección del PADRÓN de BoxMagic (nombre/correo) desde cualquiera de los dos
// paneles. El backend valida el correo, el UNIQUE por box y bloquea cambiarlo si el
// candidato ya tiene cuenta real.
//
// `onSuccess` parchea la fila en la caché de AMBOS paneles al instante (no se recarga
// la página) y después invalida la familia para reconciliar datos derivados del correo
// (por ejemplo, si el correo nuevo ahora cruza con una cuenta real, cambia el `id`, la
// asistencia o el estado de recuperación).
export function useEditarCandidatoBoxmagic() {
    const qc = useQueryClient();
    return useMutation({
        mutationFn: ({ candidatoId, nombre, correo }) => api.put(
            `/api/v1/migracion-boxmagic/candidatos/${candidatoId}`,
            { nombre, correo },
        ).then((r) => r.data),
        onSuccess: (data) => {
            [claves.migracionActivacion, claves.migracionRecuperacion].forEach((queryKey) => {
                qc.setQueriesData({ queryKey }, (previo) => {
                    if (!previo || !Array.isArray(previo.alumnos)) return previo;
                    return {
                        ...previo,
                        alumnos: previo.alumnos.map((alumno) => (
                            alumno.candidato_id === data.candidato_id
                                ? { ...alumno, nombre: data.nombre, correo: data.correo }
                                : alumno
                        )),
                    };
                });
            });
            qc.invalidateQueries({ queryKey: ['migracion-boxmagic'] });
        },
    });
}

// Completa el correo de UN candidato que llegó sin email (sección "Faltan
// correos" del panel de Activación). Es un PATCH puntual: no toca el nombre ni la
// cuenta real, sólo el correo del padrón. El backend valida el formato y el UNIQUE
// por box (409 si ese correo ya es de otro candidato).
//
// `onSuccess` parchea la fila en la caché de los dos paneles al instante y después
// invalida la familia: al quedar con correo, la fila desaparece de "Faltan correos"
// sin recargar la página.
export function useGuardarCorreoCandidato() {
    const qc = useQueryClient();
    return useMutation({
        mutationFn: ({ candidatoId, correo }) => api.patch(
            `/api/v1/migracion-boxmagic/candidato/${candidatoId}/correo`,
            { correo },
        ).then((r) => r.data),
        onSuccess: (data) => {
            [claves.migracionActivacion, claves.migracionRecuperacion].forEach((queryKey) => {
                qc.setQueriesData({ queryKey }, (previo) => {
                    if (!previo || !Array.isArray(previo.alumnos)) return previo;
                    return {
                        ...previo,
                        alumnos: previo.alumnos.map((alumno) => (
                            alumno.candidato_id === data.candidato_id
                                ? { ...alumno, correo: data.correo }
                                : alumno
                        )),
                    };
                });
            });
            qc.invalidateQueries({ queryKey: ['migracion-boxmagic'] });
        },
    });
}

// Envío del correo de activación a los candidatos SELECCIONADOS (o a todos los
// 'Activo' si no se manda body). `payload` = { candidato_ids: number[], reenviar }.
// Sin argumentos: el backend invita a todos los Activos pendientes (compat).
export function useEnviarActivacionMasiva() {
    const qc = useQueryClient();
    return useMutation({
        mutationFn: (payload = {}) => api.post(
            '/api/v1/migracion-boxmagic/activacion/enviar',
            payload,
        ).then((r) => r.data),
        onSuccess: () => qc.invalidateQueries({ queryKey: ['migracion-boxmagic'] }),
    });
}

// Configurar la oferta de UN candidato inactivo del padrón y mandarle el correo dedicado.
//
// Operan por `candidato_id` (migración 080), no por `usuario_id`: los desertores de
// BoxMagic todavía no tienen cuenta real y la oferta se cuelga igual.
//
// La promoción se guarda ANTES de mandar el correo: `correo_enviado: false` en la
// respuesta NO es un error de la mutación (la oferta existe y el panel la muestra), así
// que la pantalla tiene que avisarlo a mano en vez de tragárselo. Cualquier 4xx/5xx real
// (candidato de otro box, tipo inválido, vencimiento en el pasado) sí rechaza la promesa.
export function useConfigurarPromocion() {
    const qc = useQueryClient();
    return useMutation({
        mutationFn: async ({ candidatoId, payload }) => (
            await api.post(
                `/api/v1/migracion-boxmagic/recuperacion/${candidatoId}/promocion`, payload,
            )
        ).data,
        onSuccess: () => qc.invalidateQueries({ queryKey: claves.migracionRecuperacion }),
    });
}

// El alumno volvió: marcar 'recuperado' la oferta VIGENTE (el backend responde 404 si no
// la hay, y ese mensaje se muestra tal cual en el panel).
export function useMarcarRecuperado() {
    const qc = useQueryClient();
    return useMutation({
        mutationFn: (candidatoId) => api.put(
            `/api/v1/migracion-boxmagic/recuperacion/${candidatoId}/marcar-recuperado`,
        ).then((r) => r.data),
        onSuccess: () => qc.invalidateQueries({ queryKey: claves.migracionRecuperacion }),
    });
}

// Vista previa del correo de la oferta ANTES de guardarla (formulario "Configurar
// promoción"). Es un GET sin efectos secundarios: NO crea la promoción, no registra el
// envío ni manda nada, y el asunto/HTML los renderiza el BACKEND con la MISMA función del
// envío real (`email_service.render_email_promocion_recuperacion`), así que lo que el
// admin lee es exactamente el correo que recibiría el alumno. Funciona por
// `candidato_id`: no exige que el candidato tenga cuenta.
//
// Debounce (400 ms por defecto): la cantidad es un input libre y sin esto cada tecla
// pediría un render al servidor. El endpoint sólo se pide cuando están los TRES datos
// (misma regla que `promocionCompleta` en `utils/migracionRecuperacion.js`, que es la que
// decide si se muestra el placeholder); `venceEn` llega ya en ISO 8601, anclado al
// mediodía UTC igual que el payload del POST.
//
// La clave NO cuelga de `claves.migracionRecuperacion`: guardar la oferta invalida esa
// familia y el preview no depende de la oferta guardada, sólo del nombre del candidato y
// de los tres datos elegidos.
export function usePreviewPromocionRecuperacion(
    { candidatoId = null, tipo = '', cantidad = '', venceEn = '' } = {},
    { debounceMs = 400 } = {},
) {
    const completo = Boolean(candidatoId) && Boolean(tipo) && Boolean(venceEn)
        && Number.isInteger(Number(cantidad)) && Number(cantidad) >= 1;
    // Lo que se pide de verdad, ya "asentado": cambia recién `debounceMs` después de la
    // última tecla. `null` = no hay nada que pedir (el panel muestra el placeholder).
    const [pedido, setPedido] = useState(null);

    useEffect(() => {
        if (!completo) {
            setPedido(null);
            return undefined;
        }
        const temporizador = setTimeout(() => setPedido({
            candidatoId, tipo, cantidad: Number(cantidad), venceEn,
        }), debounceMs);
        return () => clearTimeout(temporizador);
    }, [completo, candidatoId, tipo, cantidad, venceEn, debounceMs]);

    return useQuery({
        queryKey: claves.previewPromocionRecuperacion(
            pedido?.candidatoId, pedido?.tipo, pedido?.cantidad, pedido?.venceEn),
        queryFn: async () => (await api.get(
            `/api/v1/migracion-boxmagic/recuperacion/${pedido.candidatoId}/promocion/preview`,
            {
                params: {
                    tipo_beneficio: pedido.tipo,
                    cantidad: pedido.cantidad,
                    vence_en: pedido.venceEn,
                },
            },
        )).data || null,
        enabled: Boolean(pedido),
        // El correo de una oferta no cambia mientras el formulario está abierto.
        staleTime: 60_000,
    });
}

// ── Mensualidad del sistema (cobro del dueño) ────────────────────────────────
// `/api/v1/cobro-sistema`: `GET /config` y `GET /pagos` responden SÓLO al dueño
// del sistema (403 al resto de los admins) y `GET /estado` al admin del box.
// `retry: false` en las tres: reintentar un 403 no lo arregla y sólo demora el
// "No tienes acceso" de la pantalla (o que la entrada de Configuración no
// aparezca ni parpadee para los demás admins).
export function useCobroSistemaConfig() {
    return useQuery({
        queryKey: claves.cobroSistemaConfig,
        queryFn: async () => (await api.get('/api/v1/cobro-sistema/config')).data,
        retry: false,
        staleTime: 60_000,
    });
}

export function useCobroSistemaEstado() {
    return useQuery({
        queryKey: claves.cobroSistemaEstado,
        queryFn: async () => (await api.get('/api/v1/cobro-sistema/estado')).data,
        retry: false,
        staleTime: 60_000,
    });
}

export function useCobroSistemaPagos({ enabled = true } = {}) {
    return useQuery({
        queryKey: claves.cobroSistemaPagos,
        queryFn: async () => {
            const data = (await api.get('/api/v1/cobro-sistema/pagos')).data;
            return { pagos: Array.isArray(data?.pagos) ? data.pagos : [] };
        },
        retry: false,
        staleTime: 30_000,
        enabled,
    });
}

// Guardar la config (PUT), registrar un pago (POST) y anularlo (DELETE) invalidan
// TODA la familia `['cobro-sistema']`: config, lista de pagos y el estado del
// aviso (`useCobroSistemaEstado`) se refrescan juntos, sin claves sueltas.
export function useGuardarCobroSistema() {
    const qc = useQueryClient();
    return useMutation({
        mutationFn: (payload) => api.put(
            '/api/v1/cobro-sistema/config', payload,
        ).then((r) => r.data),
        onSuccess: () => qc.invalidateQueries({ queryKey: claves.cobroSistema }),
    });
}

export function useRegistrarPagoSistema() {
    const qc = useQueryClient();
    return useMutation({
        // Cuerpo exacto de `POST /pagos` (PagoRegistro): { periodo, monto_clp? }.
        mutationFn: ({ periodo, monto_clp = null }) => api.post(
            '/api/v1/cobro-sistema/pagos', { periodo, monto_clp },
        ).then((r) => r.data),
        onSuccess: () => qc.invalidateQueries({ queryKey: claves.cobroSistema }),
    });
}

export function useAnularPagoSistema() {
    const qc = useQueryClient();
    return useMutation({
        mutationFn: (periodo) => api.delete(
            `/api/v1/cobro-sistema/pagos/${encodeURIComponent(periodo)}`,
        ).then((r) => r.data),
        onSuccess: () => qc.invalidateQueries({ queryKey: claves.cobroSistema }),
    });
}
