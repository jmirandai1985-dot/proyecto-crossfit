import React, { useEffect, useMemo, useRef, useState } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import Layout from '../../components/Layout';
import { useAuth } from '../../context/AuthContext';
import { useNavigate, useSearchParams } from 'react-router-dom';
// Ficha unificada del alumno (11 pestañas, buscador rápido, arriba de la tabla): es el
// ÚNICO punto de entrada a la ficha desde el padrón. El modal `AlumnoFichaModal` quedó
// sólo para Fidelización.
import FichaAlumnoTabs from '../../components/FichaAlumnoTabs';
// Vista MÓVIL del padrón (<768px): tarjetas con acordeón. La tabla de escritorio no
// cambia; las dos vistas comparten los datos y las reglas (`utils/alumnos*`).
import AlumnosMovil from './AlumnosMovil';
// Pestaña "Pago recurrente": cancela SÓLO el cobro automático en Mercado Pago (el
// alumno conserva su acceso). Vive en su propio componente para no seguir inflando
// esta pantalla.
import PagoRecurrentePanel from '../../components/PagoRecurrentePanel';
import { fmtFechaChile, sumarDiasInstante, toChileFechaStr } from '../../utils/fecha';
// El comprobante del alumno se pide al endpoint AUTENTICADO (blob): /static/uploads/...
// se sirve sin token, así que no se puede abrir por URL pública.
import { useDocumentoAutenticado } from '../../hooks/useDocumentoAutenticado';
import {
    SIN_DATOS, useAlumnosPaginados, useBeneficiosAlumno, useCrearSuscripcion,
    useDesactivarUsuario, useEditarSuscripcion, useGuardarUsuario, usePlanesActivos,
    useSolicitudesPlanAlumno, useSuscripcionesActivas, useSuscripcionesAlumno,
} from '../../hooks/queries';
// Las reglas del padrón (¿la suscripción está vigente HOY?, badge del estado, params del
// listado paginado, tramos de la paginación) viven en `utils/alumnos`: las comparte la
// tabla de escritorio con la vista móvil del padrón (A5) y no pueden divergir.
import {
    badgeEstado, estadoSolicitudPlan, fechaBajaProgramada, nombrePlan, paginaFueraDeRango,
    paginaValida, rangoMostrado, solicitudConComprobante, suscripcionDeAlumno,
    suscripcionVigente,
} from '../../utils/alumnos';
// Flag compartido: el cobro recurrente está en standby (ver `config/features.js`).
import { COBRO_RECURRENTE_ACTIVO } from '../../config/features';


// `?estado=` que acepta `GET /usuarios/`. La tarjeta "Alumnos Activos" del
// Dashboard llega con `?estado=activo`, así la tabla abre YA filtrada en el
// servidor (no filtra la página actual en el cliente).
const ESTADOS_PADRON = new Set(['activo', 'pendiente_activacion', 'rechazado', 'baja']);

// Mensaje de éxito de la edición de suscripción. La clase (verde/rojo) se elige por
// este texto: los errores llegan del backend (`detail`) y nunca coinciden.
const MSG_EDICION_OK = 'Suscripción actualizada.';

// Feedback de la BAJA (soft delete). El texto de error NO afirma que falló: la baja
// se commitea antes de la auditoría, así que un 500 puede llegar con la baja YA
// aplicada (ver `handleDelete`).
const MSG_BAJA_OK = 'Alumno dado de baja';
const MSG_BAJA_DUDOSA = 'Revisa la lista: la baja pudo aplicarse';

// Pestañas superiores de la pantalla. La baja de un alumno NO tiene pestaña propia:
// se hace desde "Alumnos" → Eliminar. (La pestaña "Dar de baja alumno" era un
// placeholder vacío y se retiró.)
const PESTANAS_TODAS = [
    { id: 'alumnos', texto: 'Alumnos' },
    { id: 'recurrente', texto: 'Pago recurrente' },
];
// Con el cobro recurrente en standby (COBRO_RECURRENTE_ACTIVO=false) la pestaña
// "Pago recurrente" no se muestra; al reactivarlo vuelve sola.
const PESTANAS = PESTANAS_TODAS.filter(
    (p) => COBRO_RECURRENTE_ACTIVO || p.id !== 'recurrente',
);

const Alumnos = () => {
    const { tenant_id } = useAuth();
    // Refresco manual del padrón cuando la respuesta de la baja es dudosa (error).
    const qc = useQueryClient();
    const [searchTerm, setSearchTerm] = useState('');
    // Filtro opcional del padrón: las cuentas `es_prueba` dejan de listarse.
    const [excluirPrueba, setExcluirPrueba] = useState(false);
    // Lo que viaja al backend es ESTE término (debounce de 350 ms): una request por
    // tecla haría parpadear la tabla y contaría de más al servidor.
    const [busqueda, setBusqueda] = useState('');
    // PAGINACION REAL: el endpoint acepta limit/skip y devuelve el total (sin paginar)
    // en el header X-Total-Count. La busqueda tambien es server-side (`buscar`) porque
    // con paginacion, filtrar en el cliente solo alcanzaria la pagina actual.
    const [porPagina, setPorPagina] = useState(25);
    const [pagina, setPagina] = useState(1);
    const [showModal, setShowModal] = useState(false);
    const [showVoucherModal, setShowVoucherModal] = useState(false);
    const [selectedAlumnoVoucher, setSelectedAlumnoVoucher] = useState(null);
    // Plan VIGENTE del alumno (si lo tiene) cuando se abre el comprobante: el
    // modal lo muestra y exige confirmación antes de crear una SEGUNDA
    // suscripción activa sobre la que ya tiene.
    const [planVigenteAlumno, setPlanVigenteAlumno] = useState(null);
    const [confirmarDuplicado, setConfirmarDuplicado] = useState(false);
    const [planSeleccionado, setPlanSeleccionado] = useState('');
    const [mensajeAprobacion, setMensajeAprobacion] = useState('');
    // La "Aprobación manual" está PLEGADA por defecto cuando el alumno ya subió un
    // comprobante pendiente: ese pago se aprueba en Admin → Pendientes, que activa el
    // plan y avisa al alumno. A mano sólo queda para el pago que llegó por fuera de la
    // app, así que el panel se abre con un clic explícito (`mostrarAprobacionManual`).
    const [mostrarAprobacionManual, setMostrarAprobacionManual] = useState(false);
    // ── Edición de la suscripción ACTIVA (se hace en el mismo modal del comprobante) ──
    // "Aprobar Pago" CREA una suscripción; este panel EDITA la que el alumno ya tiene
    // (plan / vencimiento / créditos) sin darla de baja y volver a crearla.
    const [editandoSuscripcion, setEditandoSuscripcion] = useState(false);
    const [formEdicion, setFormEdicion] = useState({
        plan_id: '', fecha_expiracion: '', creditos_totales: '', creditos_disponibles: '',
    });
    const [mensajeEdicion, setMensajeEdicion] = useState('');
    // Resultado de la última baja ("Alumno dado de baja" / "Revisa la lista…").
    const [mensajeBaja, setMensajeBaja] = useState('');
    // Pestaña activa: "alumnos" (el padrón de siempre) | "recurrente" | "baja".
    const [pestana, setPestana] = useState('alumnos');
    // Error de descarga del comprobante (blob autenticado): se muestra junto al archivo.
    const [avisoComprobante, setAvisoComprobante] = useState('');
    const [editingAlumno, setEditingAlumno] = useState(null);
    // Ficha unificada inline en la tabla: el id del alumno cuya ficha está abierta
    // (null = ninguna). La abren el nombre de la fila, "Ver ficha", "Ver historial"
    // y el deep-link `?alumno_id=`.
    const [alumnoConsultaId, setAlumnoConsultaId] = useState(null);
    const [searchParams, setSearchParams] = useSearchParams();
    // Navegación interna del panel (p. ej. aprobar un pago en Pendientes).
    const navigate = useNavigate();
    // Filtro por estado que llega desde el Dashboard. Se valida: un valor
    // desconocido en la URL no se manda al backend (allí no filtra nada).
    const estadoSolicitado = searchParams.get('estado');
    const estadoFiltro = ESTADOS_PADRON.has(estadoSolicitado) ? estadoSolicitado : '';
    // Alta del MES EN CURSO: la abre la tarjeta "Nuevos del mes" del Dashboard
    // (`?alta=mes`). Sólo se acepta el valor que valida el backend: otro texto
    // en la URL no se manda y la tabla queda como siempre.
    const altaFiltro = searchParams.get('alta') === 'mes' ? 'mes' : '';
    const quitarEstado = () => {
        const params = new URLSearchParams(searchParams);
        params.delete('estado');
        setSearchParams(params, { replace: true });
        setPagina(1);
    };
    const quitarAlta = () => {
        const params = new URLSearchParams(searchParams);
        params.delete('alta');
        setSearchParams(params, { replace: true });
        setPagina(1);
    };
    // NOTA (cobro recurrente en standby): `pestana` nace en 'alumnos' y sólo cambia
    // al hacer clic en una pestaña; como la pestaña 'recurrente' ya no se pinta
    // (ver PESTANAS), es imposible que quede seleccionada por URL ni por localStorage.

    // ── Datos (React Query) ─────────────────────────────────────────────────────
    // El padrón paginado: la página, el tamaño y el término de búsqueda van en la CLAVE
    // de la consulta, así que cambiar de página o buscar es un DATO más, no un efecto
    // que vuelva a pedir a mano. `placeholderData` deja la tabla anterior en pantalla
    // mientras llega la nueva (sin parpadeo).
    const { data: datos, isPending: cargandoAlumnos } = useAlumnosPaginados({
        porPagina, pagina, buscar: busqueda, estado: estadoFiltro, excluirPrueba,
        alta: altaFiltro,
    });
    const alumnos = datos?.lista ?? SIN_DATOS;
    const totalAlumnos = datos?.total ?? 0;

    // Planes ACTIVOS del box: los comparten la tabla (columna Plan Activo), el
    // comprobante (select + precio) y el resto del panel (`usePlanesActivos`).
    const { data: planesData } = usePlanesActivos();
    const planes = planesData ?? SIN_DATOS;

    // Suscripciones ACTIVAS del box: de acá salen "Plan Activo" y los créditos de la fila.
    const { data: suscripcionesData } = useSuscripcionesActivas();
    const suscripciones = suscripcionesData ?? SIN_DATOS;

    // ─── F2: el estado de beneficios del alumno que se está aprobando ──
    // Trae el descuento vigente y el precio final de cada plan (lo calcula el backend): el panel
    // avisa ANTES de asignar y precarga lo que hay que cobrar.
    const planIds = planes.map((p) => p.id).join(',');
    const { data: beneficioData } = useBeneficiosAlumno(selectedAlumnoVoucher?.id, planIds);
    const beneficioAlumno = beneficioData ?? null;

    // Suscripciones del alumno del comprobante: alimenta el aviso de plan ya vigente.
    const { data: suscripcionesAlumnoData } = useSuscripcionesAlumno(selectedAlumnoVoucher?.id);

    // La suscripción ACTIVA (vigente HOY, la que vence más tarde) del alumno del
    // comprobante: la usan el aviso de "ya tiene un plan vigente" y el panel de
    // edición. Sin alumno abierto, `suscripcionesAlumnoData` es undefined => null.
    const suscripcionActivaAlumno = useMemo(
        () => suscripcionVigente(suscripcionesAlumnoData),
        [suscripcionesAlumnoData],
    );
    // Alta automática de Mercado Pago: el webhook reescribe la fila, así que la
    // edición manual queda BLOQUEADA (el backend devuelve 409 si se intenta igual).
    const suscripcionVinculadaMp = Boolean(suscripcionActivaAlumno?.mp_preapproval_id);

    // ── Comprobante REAL del alumno (modal "Voucher" del padrón) ────────────────
    // Antes este modal pintaba un comprobante INVENTADO (TXN y monto fijos) y un
    // selector de plan: el admin creía estar revisando el pago sin haber visto ningún
    // archivo. Ahora se busca la solicitud del alumno y su archivo se pide al endpoint
    // autenticado (blob, con token). `enabled` (dentro del hook) evita el request
    // mientras el modal está cerrado.
    const solicitudesPlanQ = useSolicitudesPlanAlumno(selectedAlumnoVoucher?.id);
    const solicitudComprobante = useMemo(
        () => solicitudConComprobante(solicitudesPlanQ.data ?? SIN_DATOS),
        [solicitudesPlanQ.data],
    );
    // ¿El alumno ya subió un comprobante que está esperando revisión? Entonces la
    // aprobación NO se hace acá a mano: `/admin/pendientes?tab=solicitudes` es el
    // camino que activa el plan, registra quién aprobó y le avisa al alumno. Este
    // modal sólo deja la aprobación manual detrás de un clic explícito (pago por
    // fuera de la app) para no crear suscripciones duplicadas sin querer.
    const haySolicitudPendiente = solicitudComprobante?.estado === 'pending';
    const aprobacionManualVisible = !haySolicitudPendiente || mostrarAprobacionManual;
    const {
        preview: comprobantePreview,
        descargando: descargandoComprobante,
        descargar: descargarComprobante,
        reintentar: reintentarComprobante,
    } = useDocumentoAutenticado({
        previewUrl: solicitudComprobante?.id
            ? `/api/v1/solicitudes/${solicitudComprobante.id}/voucher?inline=1` : '',
        downloadUrl: solicitudComprobante?.id
            ? `/api/v1/solicitudes/${solicitudComprobante.id}/voucher` : '',
        nombreFallback: `comprobante_${selectedAlumnoVoucher?.id || ''}`,
    });

    // ── Mutaciones ──────────────────────────────────────────────────────────────
    // Crear/editar y dar de baja invalidan `['usuarios']`, así que la tabla se refresca
    // sola: ya no hace falta el `await fetchAlumnos()` que remataba cada acción.
    const guardarUsuario = useGuardarUsuario();
    const desactivarUsuario = useDesactivarUsuario();
    const crearSuscripcion = useCrearSuscripcion();
    // Edición manual de la suscripción existente (plan / vencimiento / créditos).
    const editarSuscripcion = useEditarSuscripcion();

    // Ref del <tbody> de la tabla: sirve para scrollear hasta la FILA del alumno cuya
    // ficha se abre (deep-link `?alumno_id=` o "Ver ficha"/nombre de la fila).
    const tbodyRef = useRef(null);

    // ?alumno_id=<id>: deep-link desde Notificaciones -> abre la ficha unificada de ESE
    // alumno (la misma que abre "Ver ficha"). Al abrir se limpia el param para que un
    // cambio de filtro no la vuelva a abrir. El scroll hasta la fila lo hace el efecto
    // de abajo, una vez que `alumnos` trae al alumno.
    useEffect(() => {
        const id = Number(searchParams.get('alumno_id'));
        if (Number.isFinite(id) && id > 0) {
            setAlumnoConsultaId(id);
            const next = new URLSearchParams(searchParams);
            next.delete('alumno_id');
            setSearchParams(next, { replace: true });
        }
    }, [searchParams, setSearchParams]);

    // Al abrir una ficha (deep-link o clic), scrollea hasta la FILA de ese alumno si ya
    // está en la página actual; si no está cargada, no hay a dónde scrollear todavía.
    useEffect(() => {
        if (!alumnoConsultaId) return;
        const fila = tbodyRef.current?.querySelector(`[data-alumno-id="${alumnoConsultaId}"]`);
        fila?.scrollIntoView({ behavior: 'smooth', block: 'center' });
    }, [alumnoConsultaId, alumnos]);

    const [formData, setFormData] = useState({
        nombre: '',
        correo: '',
        telefono: '',
        // Sin `password`: en el alta el backend genera la contraseña provisional y
        // se la manda al alumno por correo (igual que en el alta de coach).
        rol: 'alumno',
        rut: '',
        estado: 'activo',
        // D2: obligatorios para rol alumno (el alta del box los exige igual que el registro).
        peso_kg: '',
        genero: '',
    });

    // El término de búsqueda viaja al backend con un retardo de 350 ms (y sin retardo al
    // vaciar la caja): la misma espera de antes, ahora sin volver a pedir la tabla a mano.
    useEffect(() => {
        const timer = setTimeout(() => setBusqueda(searchTerm.trim()), searchTerm ? 350 : 0);
        return () => clearTimeout(timer);
    }, [searchTerm]);

    // Si la página pedida quedó FUERA DE RANGO (se borró el último de la última, o la
    // búsqueda encogió el total) se retrocede al último tramo válido en vez de mostrar una
    // tabla vacía: la misma regla que tenía el fetch manual, disparada cuando llega el total
    // del servidor. Sin datos (cargando o error) no se toca la página que eligió el admin.
    useEffect(() => {
        if (!datos || !paginaFueraDeRango(pagina, datos.total, porPagina)) return;
        setPagina(paginaValida(pagina, datos.total, porPagina));
    }, [datos, pagina, porPagina]);

    // ¿El alumno del comprobante ya tiene un plan ACTIVO? Se consulta al ABRIR el modal (no
    // al aprobar) para avisar y pedir confirmación antes de crear una SEGUNDA suscripción
    // activa sobre una vigente (doble cobro / doble plan). Best-effort: si la consulta falla
    // no se setea nada y el modal sigue igual (no se bloquea la aprobación).
    useEffect(() => {
        if (!selectedAlumnoVoucher || !suscripcionActivaAlumno) return;
        setPlanVigenteAlumno({
            plan_nombre: nombrePlan(planes, suscripcionActivaAlumno.plan_id),
            fecha_expiracion: suscripcionActivaAlumno.fecha_expiracion,
        });
    }, [suscripcionActivaAlumno, selectedAlumnoVoucher, planes]);

    /** Plan elegido en la aprobación del pago (o `undefined`). */
    const planElegido = planes.find((p) => p.id === parseInt(planSeleccionado));

    /** Plan elegido en la EDICIÓN: define si los créditos aplican (ilimitado = no). */
    const planEdicion = planes.find((p) => p.id === parseInt(formEdicion.plan_id));
    const edicionIlimitada = Boolean(planEdicion?.es_ilimitado);

    /** Desglose del descuento para un plan (o `null`): lo calcula el backend. */
    const precioConBeneficio = (plan) =>
        beneficioAlumno?.precios?.[String(plan?.id)] || null;

    // La busqueda y el total los resuelve el backend (server-side): el tramo que muestra el
    // pie lo calcula `rangoMostrado` (misma fórmula de siempre, cubierta por `test:alumnos`).
    const { totalPaginas, desde, hasta } = rangoMostrado({
        total: totalAlumnos, porPagina, pagina, enPagina: alumnos.length,
    });

    // La suscripción de una fila: mismo criterio (y mismo badge) que la vista móvil.
    const getSuscripcionAlumno = (alumnoId) => suscripcionDeAlumno(suscripciones, alumnoId);

    // Formato de fecha es-CL usado en toda la tabla (created_at viene del API).
    const fmtFecha = (v) => {
        if (!v) return '—';
        // Fecha del calendario CHILENO (no la del navegador).
        return fmtFechaChile(v) || v;
    };

    const openModal = (alumno = null, rolFijo = 'alumno') => {
        if (alumno) {
            setEditingAlumno(alumno);
            setFormData({
                nombre: alumno.nombre,
                correo: alumno.correo,
                telefono: alumno.telefono,
                estado: (alumno.estado === 'activo' || (!alumno.estado && alumno.activo)) ? 'activo' : 'inactivo',
            });
        } else {
            setEditingAlumno(null);
            setFormData({
                nombre: '', correo: '', telefono: '', rol: rolFijo,
                rut: '', estado: 'activo', peso_kg: '', genero: '',
            });
        }
        setShowModal(true);
    };

    const closeModal = () => {
        setShowModal(false);
        setEditingAlumno(null);
        setFormData({
            nombre: '', correo: '', telefono: '', rol: 'alumno',
            rut: '', estado: 'activo', peso_kg: '', genero: '',
        });
    };

    const openVoucherModal = (alumno) => {
        setSelectedAlumnoVoucher(alumno);
        setPlanSeleccionado('');
        setMensajeAprobacion('');
        setAvisoComprobante('');
        setPlanVigenteAlumno(null);
        setConfirmarDuplicado(false);
        setMostrarAprobacionManual(false);
        setEditandoSuscripcion(false);
        setMensajeEdicion('');
        setShowVoucherModal(true);
        // El "¿ya tiene un plan ACTIVO?" lo resuelve la consulta `useSuscripcionesAlumno`
        // (arranca al quedar puesto `selectedAlumnoVoucher`) y lo aplica el efecto de
        // arriba, que además deja el aviso listo antes de que el admin pueda aprobar.
        // El COMPROBANTE lo resuelve `useSolicitudesPlanAlumno` (mismo disparador).
    };

    const closeVoucherModal = () => {
        setShowVoucherModal(false);
        setSelectedAlumnoVoucher(null);
        setPlanVigenteAlumno(null);
        setConfirmarDuplicado(false);
        setMostrarAprobacionManual(false);
        setAvisoComprobante('');
        setEditandoSuscripcion(false);
        setMensajeEdicion('');
    };

    // ── Edición de la suscripción activa ────────────────────────────────────────
    // Se precarga con lo que HOY tiene la suscripción: el admin cambia sólo lo que
    // necesita y el backend audita los campos que REALMENTE cambian.
    const abrirEdicionSuscripcion = () => {
        if (!suscripcionActivaAlumno) return;
        setFormEdicion({
            plan_id: String(suscripcionActivaAlumno.plan_id ?? ''),
            // 'YYYY-MM-DD' del día CHILENO de vencimiento (el input no acepta otra cosa).
            fecha_expiracion: toChileFechaStr(suscripcionActivaAlumno.fecha_expiracion),
            creditos_totales: suscripcionActivaAlumno.creditos_totales ?? '',
            creditos_disponibles: suscripcionActivaAlumno.creditos_disponibles ?? '',
        });
        setMensajeEdicion('');
        setEditandoSuscripcion(true);
    };

    const cancelarEdicionSuscripcion = () => {
        setEditandoSuscripcion(false);
        setMensajeEdicion('');
    };

    const guardarEdicionSuscripcion = async () => {
        if (!suscripcionActivaAlumno) return;
        if (!formEdicion.plan_id) {
            setMensajeEdicion('Debes seleccionar un plan.');
            return;
        }
        if (!formEdicion.fecha_expiracion) {
            setMensajeEdicion('Debes indicar la fecha de vencimiento.');
            return;
        }
        // Plan ilimitado: los créditos no aplican (NULL, igual que en el alta).
        const aEntero = (v) => (v === '' || v === null || v === undefined ? null : Number(v));
        setMensajeEdicion('');
        try {
            await editarSuscripcion.mutateAsync({
                id: suscripcionActivaAlumno.id,
                plan_id: parseInt(formEdicion.plan_id),
                // 'YYYY-MM-DD': el backend lo guarda a las 23:59:59 de ese día de Chile.
                fecha_expiracion: formEdicion.fecha_expiracion,
                creditos_totales: edicionIlimitada
                    ? null : aEntero(formEdicion.creditos_totales),
                creditos_disponibles: edicionIlimitada
                    ? null : aEntero(formEdicion.creditos_disponibles),
            });
            setEditandoSuscripcion(false);
            setMensajeEdicion(MSG_EDICION_OK);
        } catch (error) {
            setMensajeEdicion(error?.response?.data?.detail
                || 'No se pudo actualizar la suscripción.');
        }
    };

    const handleSubmit = async (e) => {
        e.preventDefault();
        // Un solo hook para las dos caras del formulario: con `id` es PUT (editar) y sin
        // `id` es el alta. La mutación invalida `['usuarios']`, así que el padrón se
        // refresca solo (antes cada rama terminaba con un `await fetchAlumnos()`).
        const payload = editingAlumno
            ? {
                nombre: formData.nombre,
                correo: formData.correo,
                telefono: formData.telefono,
                // `estado` es la fuente de verdad: se manda él y el backend deriva `activo`.
                estado: formData.estado === 'activo' ? 'activo' : 'baja',
            }
            : {
                nombre: formData.nombre,
                correo: formData.correo,
                telefono: formData.telefono,
                // Sin `password`: la genera el backend y la manda por correo como
                // contraseña provisional (el alumno la cambia en su primer login).
                rol: formData.rol,
                rut: formData.rut,
                tenant_id: tenant_id,
                // D2: el alta de un ALUMNO exige peso y género (el formulario ya los marca
                // `required`); en coach/admin viajan en null.
                peso_kg: formData.rol === 'alumno' ? parseFloat(formData.peso_kg) : null,
                genero: formData.rol === 'alumno' ? formData.genero : null,
            };
        try {
            await guardarUsuario.mutateAsync({ id: editingAlumno?.id, payload });
            closeModal();
        } catch (error) {
            console.error('Error al guardar usuario:', error);
            alert((editingAlumno ? 'Error al actualizar: ' : 'Error al crear usuario: ')
                + (error.response?.data?.detail || 'Intenta nuevamente'));
        }
    };

    const handleDelete = async (alumno) => {
        if (!window.confirm(`¿Estás seguro de eliminar a ${alumno.nombre}?`)) return;
        setMensajeBaja('');
        try {
            // La baja invalida `['usuarios']`: el servidor vuelve a mandar el padrón y con
            // el total recalculado (filtrar en el cliente dejaría el pie "Mostrando A-B de
            // N" mintiendo y la página con una fila de menos).
            await desactivarUsuario.mutateAsync(alumno.id);
            // 204 sin cuerpo = baja aplicada. Antes la fila desaparecía sin decir nada.
            setMensajeBaja(MSG_BAJA_OK);
        } catch (error) {
            console.error('Error al eliminar alumno:', error);
            // La baja es lógica y se commitea ANTES de la auditoría: un error acá puede
            // llegar con el alumno YA dado de baja. No se afirma que falló; se refresca
            // el padrón para que la lista diga la verdad.
            setMensajeBaja(MSG_BAJA_DUDOSA);
            qc.invalidateQueries({ queryKey: ['usuarios'] });
        }
    };

    // La primera carga del padrón: mismo spinner que antes, pero sólo mientras no haya
    // NINGUNA página en caché (al cambiar de página se sigue viendo la tabla anterior).
    // Se limita a la pestaña "Alumnos": las otras no dependen del padrón y no tienen
    // por qué esperar a que cargue.
    if (cargandoAlumnos && pestana === 'alumnos') {
        return (
            <Layout>
                <div className="flex items-center justify-center h-96">
                    <div className="text-center">
                        <div className="animate-spin rounded-full h-12 w-12 border-b-2 border-blue-900 mx-auto mb-4"></div>
                        <p className="text-zinc-400">Cargando alumnos...</p>
                    </div>
                </div>
            </Layout>
        );
    }

    return (
        <Layout>
            <div className="space-y-6">
                <div>
                    <h1 className="text-3xl font-bold text-zinc-100">Gestión de Alumnos</h1>
                    <p className="text-zinc-400 mt-1">Administra los miembros de tu box</p>
                    {/* Pestañas superiores (mockup aprobado): el padrón de siempre y
                        "Pago recurrente". */}
                    <div
                        role="tablist"
                        aria-label="Secciones de Gestión de Alumnos"
                        className="mt-4 flex flex-wrap gap-2 border-b border-zinc-800"
                    >
                        {PESTANAS.map((p) => {
                            const activa = pestana === p.id;
                            return (
                                <button
                                    key={p.id}
                                    type="button"
                                    role="tab"
                                    aria-selected={activa}
                                    onClick={() => setPestana(p.id)}
                                    data-testid={`pestana-${p.id}`}
                                    className={`-mb-px px-4 py-2 text-sm font-medium border-b-2 transition-colors ${activa
                                        ? 'border-orange-500 text-orange-400'
                                        : 'border-transparent text-zinc-400 hover:text-zinc-200'}`}
                                >
                                    {p.texto}
                                </button>
                            );
                        })}
                    </div>
                    {pestana === 'alumnos' && (estadoFiltro || altaFiltro) && (
                        <div className="mt-3 flex flex-wrap items-center gap-2 text-sm">
                            <span className="text-zinc-400">Filtro activo:</span>
                            {estadoFiltro && (
                                <span className="inline-flex items-center gap-2 rounded-full border border-blue-500/40 bg-blue-500/15 px-3 py-1 font-medium text-blue-300">
                                    Estado: {badgeEstado(estadoFiltro).texto}
                                    <button
                                        type="button"
                                        onClick={quitarEstado}
                                        className="text-blue-200 hover:text-white"
                                        aria-label="Quitar filtro de estado"
                                        title="Quitar filtro"
                                    >
                                        ✕
                                    </button>
                                </span>
                            )}
                            {altaFiltro && (
                                <span className="inline-flex items-center gap-2 rounded-full border border-emerald-500/40 bg-emerald-500/15 px-3 py-1 font-medium text-emerald-300">
                                    Alta: este mes
                                    <button
                                        type="button"
                                        onClick={quitarAlta}
                                        className="text-emerald-200 hover:text-white"
                                        aria-label="Quitar filtro de alta del mes"
                                        title="Quitar filtro"
                                    >
                                        ✕
                                    </button>
                                </span>
                            )}
                        </div>
                    )}
                </div>

                {/* ══ Pestaña "Alumnos": el padrón de siempre, sin cambios ══ */}
                {pestana === 'alumnos' && (
                <>
                {/* Feedback de la BAJA: confirmación del 204 o aviso de "revisá la
                    lista" (la baja pudo aplicarse aunque la respuesta haya fallado). */}
                {mensajeBaja && (
                    <p
                        data-testid="mensaje-baja"
                        role="status"
                        className={`rounded-lg border px-4 py-3 text-sm font-medium ${mensajeBaja === MSG_BAJA_OK
                            ? 'border-emerald-500/40 bg-emerald-500/10 text-emerald-300'
                            : 'border-amber-500/40 bg-amber-500/10 text-amber-300'}`}
                    >
                        {mensajeBaja}
                    </p>
                )}

                <div className="bg-zinc-900 rounded-lg shadow overflow-hidden">
                    <div className="px-6 py-4 border-b border-zinc-800">
                        <div className="flex items-center justify-between">
                            <h2 className="text-lg font-bold text-zinc-100">Lista de Alumnos</h2>
                            <div className="flex gap-2">
                                <button
                                    onClick={() => openModal()}
                                    className="px-4 py-2 bg-orange-500 text-white rounded-lg hover:bg-orange-600 transition-colors font-medium text-sm"
                                >
                                    + Nuevo Alumno
                                </button>
                                <button
                                    onClick={() => navigate('/admin/coaches?nuevo=1')}
                                    className="px-4 py-2 bg-blue-900 text-white rounded-lg hover:bg-blue-800 transition-colors font-medium text-sm"
                                >
                                    + Nuevo Coach
                                </button>
                            </div>
                        </div>
                        <input
                            type="text"
                            placeholder="Buscar por nombre o correo..."
                            value={searchTerm}
                            onChange={(e) => {
                                setSearchTerm(e.target.value);
                                setAlumnoConsultaId(null);
                                setPagina(1);
                            }}
                            className="mt-3 w-full px-4 py-2 border border-zinc-700 rounded-lg focus:outline-none focus:ring-2 focus:ring-orange-500 bg-zinc-800 text-zinc-100 placeholder:text-zinc-500"
                            aria-label="Buscar alumno por nombre o correo"
                        />
                        <label className="mt-2 inline-flex items-center gap-2 text-sm text-zinc-300">
                            <input
                                type="checkbox"
                                checked={excluirPrueba}
                                onChange={(e) => {
                                    setExcluirPrueba(e.target.checked);
                                    setPagina(1);
                                }}
                                className="h-4 w-4 rounded border-zinc-600 bg-zinc-800 text-orange-500"
                            />
                            Excluir cuentas de prueba
                        </label>
                    </div>

                    {/* Vista MÓVIL (<768px): el padrón como TARJETAS con acordeón.
                        Reemplaza a la tabla en el teléfono; en >=768px no se muestra
                        (regla de oro: el escritorio no cambia). Los modales y los
                        manejadores NO se duplican: son los mismos de abajo y acá sólo
                        se avisa por callback. */}
                    <div data-testid="padron-movil" className="md:hidden">
                        <AlumnosMovil
                            alumnos={alumnos}
                            suscripciones={suscripciones}
                            planes={planes}
                            onVoucher={openVoucherModal}
                            onVerFicha={(alumno) => setAlumnoConsultaId(alumno.id)}
                            onEditar={(alumno) => openModal(alumno)}
                            onEliminar={handleDelete}
                        />
                        {alumnoConsultaId && (
                            <div className="mt-4 rounded-xl border border-zinc-800 bg-zinc-900">
                                <FichaAlumnoTabs alumnoId={alumnoConsultaId} />
                            </div>
                        )}
                    </div>

                    {/* Escritorio: el deep-link `?alumno_id=` puede apuntar a un alumno que
                        NO está en la página/filtro actual (Fidelización y Convertidos
                        traen alumnos de todo el padrón). Sin este bloque la ficha no se
                        vería: en >=768px se monta DENTRO de la fila del alumno. En móvil
                        ya la pinta el bloque de arriba, así que acá es sólo escritorio. */}
                    {!cargandoAlumnos && alumnoConsultaId
                        && !alumnos.some((a) => a.id === alumnoConsultaId) && (
                        <div className="hidden md:block mb-4 rounded-xl border border-zinc-800 bg-zinc-900">
                            <FichaAlumnoTabs alumnoId={alumnoConsultaId} />
                        </div>
                    )}

                    {/* Vista de ESCRITORIO (>=768px): la tabla con la ficha del alumno inline. */}
                    <div className="overflow-x-auto hidden md:block">
                        <table className="w-full">
                            <thead className="bg-blue-900 text-white">
                                <tr>
                                    <th className="px-6 py-3 text-left text-sm font-medium">Nombre</th>
                                    <th className="px-6 py-3 text-left text-sm font-medium">Correo</th>
                                    <th className="px-6 py-3 text-left text-sm font-medium">Teléfono</th>
                                    <th className="px-6 py-3 text-left text-sm font-medium">Estado</th>
                                    <th className="px-6 py-3 text-left text-sm font-medium">Fecha Registro</th>
                                    <th className="px-6 py-3 text-left text-sm font-medium">Plan Activo</th>
                                    <th className="px-6 py-3 text-left text-sm font-medium">Créditos</th>
                                    <th className="px-6 py-3 text-left text-sm font-medium">Acciones</th>
                                </tr>
                            </thead>
                            <tbody ref={tbodyRef} className="divide-y divide-zinc-800">
                                {alumnos.length > 0 ? (
                                    alumnos.map((alumno, index) => (
                                        <React.Fragment key={alumno.id}>
                                        <tr data-alumno-id={alumno.id} className={index % 2 === 0 ? 'bg-zinc-900' : 'bg-zinc-800/50'}>
                                            <td className="px-6 py-4 text-sm font-medium">
                                                <button
                                                    type="button"
                                                    onClick={() => setAlumnoConsultaId(alumnoConsultaId === alumno.id ? null : alumno.id)}
                                                    className="text-left text-zinc-100 hover:text-orange-400 underline-offset-2 hover:underline font-medium"
                                                >
                                                    {alumno.nombre}
                                                </button>
                                            </td>
                                            <td className="px-6 py-4 text-sm text-zinc-400">{alumno.correo}</td>
                                            <td className="px-6 py-4 text-sm text-zinc-400">{alumno.telefono}</td>
                                            <td className="px-6 py-4 text-sm">
                                                <span className={`px-3 py-1 rounded-full text-xs font-medium ${badgeEstado(alumno).clase}`}>
                                                    {badgeEstado(alumno).texto}
                                                </span>
                                                {fechaBajaProgramada(alumno) && (
                                                    <span
                                                        className="ml-2 text-xs text-zinc-400"
                                                        data-testid={`baja-programada-${alumno.id}`}
                                                        title="Último día pagado: conserva el acceso hasta esa fecha"
                                                    >
                                                        {fechaBajaProgramada(alumno)}
                                                    </span>
                                                )}
                                            </td>
                                            <td className="px-6 py-4 text-sm text-zinc-400">{fmtFecha(alumno.created_at)}</td>
                                            <td className="px-6 py-4 text-sm text-zinc-400">
                                                {(() => {
                                                    const sus = getSuscripcionAlumno(alumno.id);
                                                    if (!sus) return <span className="text-zinc-500">Sin plan</span>;
                                                    // El nombre del plan lo resuelve `nombrePlan` (utils/alumnos), igual que la vista móvil.
                                                    return <span className="px-2 py-1 bg-blue-500/20 text-blue-300 rounded-full text-xs font-medium">{nombrePlan(planes, sus.plan_id)}</span>;
                                                })()}
                                            </td>
                                            <td className="px-6 py-4 text-sm text-zinc-400">
                                                {(() => {
                                                    const sus = getSuscripcionAlumno(alumno.id);
                                                    if (!sus) return <span className="text-zinc-500">—</span>;
                                                    if (sus.creditos_disponibles === null) return <span className="font-bold text-orange-500">∞</span>;
                                                    return <span className="font-bold text-zinc-100">{sus.creditos_disponibles}</span>;
                                                })()}
                                            </td>
                                            <td className="px-6 py-4 text-sm space-x-2">
                                                <button
                                                    onClick={() => openVoucherModal(alumno)}
                                                    className="px-3 py-1 text-purple-600 hover:bg-purple-50 rounded transition-colors text-xs font-medium"
                                                >
                                                    📄 Voucher
                                                </button>
                                                <button
                                                    onClick={() => setAlumnoConsultaId(alumnoConsultaId === alumno.id ? null : alumno.id)}
                                                    data-testid={`btn-ver-ficha-${alumno.id}`}
                                                    className="px-3 py-1 text-emerald-400 hover:bg-zinc-800 rounded transition-colors text-xs font-medium"
                                                >
                                                    Ver ficha
                                                </button>
                                                {/* Historial del alumno: abre la MISMA ficha unificada de
                                                    "Ver ficha" (que ya trae todas las pestañas del
                                                    historial, incluida Bazar). La pantalla aparte
                                                    `/admin/alumnos/:id/historial` se eliminó: era un
                                                    subconjunto de esta ficha. */}
                                                <button
                                                    onClick={() => setAlumnoConsultaId(alumno.id)}
                                                    data-testid={`btn-ver-historial-${alumno.id}`}
                                                    className="px-3 py-1 text-sky-400 hover:bg-zinc-800 rounded transition-colors text-xs font-medium"
                                                >
                                                    Ver historial
                                                </button>
                                                <button
                                                    onClick={() => openModal(alumno)}
                                                    className="px-3 py-1 text-blue-400 hover:bg-zinc-800 rounded transition-colors text-xs font-medium"
                                                >
                                                    Editar
                                                </button>
                                                <button
                                                    onClick={() => handleDelete(alumno)}
                                                    className="px-3 py-1 text-red-600 hover:bg-red-50 rounded transition-colors text-xs font-medium"
                                                >
                                                    Eliminar
                                                </button>
                                            </td>
                                        </tr>
                                        {alumnoConsultaId === alumno.id && (
                                            <tr>
                                                <td colSpan="8" className="p-0">
                                                    <div className="bg-zinc-950 border-t-2 border-orange-500/40 p-5">
                                                        <FichaAlumnoTabs alumnoId={alumnoConsultaId} />
                                                    </div>
                                                </td>
                                            </tr>
                                        )}
                                        </React.Fragment>
                                    ))
                                ) : (
                                    <tr>
                                        <td colSpan="8" className="px-6 py-8 text-center text-zinc-400">
                                            No se encontraron alumnos
                                        </td>
                                    </tr>
                                )}
                            </tbody>
                        </table>
                    </div>

                    <div className="px-6 py-4 bg-zinc-800/50 border-t border-zinc-800 flex items-center justify-between gap-4 flex-wrap">
                        <p className="text-sm text-zinc-400" data-testid="rango-alumnos">
                            {totalAlumnos === 0
                                ? 'Sin resultados'
                                : <>Mostrando <span className="font-bold text-zinc-100">{desde}-{hasta}</span> de <span className="font-bold text-zinc-100">{totalAlumnos}</span>{searchTerm ? ' (búsqueda)' : ' alumnos'}</>}
                        </p>
                        <div className="flex items-center gap-2">
                            <label className="flex items-center gap-1 text-sm text-zinc-400">
                                Por página
                                <select
                                    data-testid="por-pagina"
                                    value={porPagina}
                                    onChange={(e) => { setPorPagina(Number(e.target.value)); setPagina(1); }}
                                    className="px-2 py-1.5 rounded-lg bg-zinc-800 border border-zinc-700 text-zinc-200 text-sm"
                                >
                                    <option value={25}>25</option>
                                    <option value={50}>50</option>
                                    <option value={100}>100</option>
                                </select>
                            </label>
                            <button
                                data-testid="pagina-anterior"
                                onClick={() => setPagina(p => Math.max(1, p - 1))}
                                disabled={pagina <= 1}
                                className="px-3 py-1.5 rounded-lg bg-zinc-800 hover:bg-zinc-700 text-zinc-300 text-sm disabled:opacity-40 disabled:cursor-not-allowed"
                            >◀ Anterior</button>
                            <span className="text-sm text-zinc-400">Página <span className="font-bold text-zinc-100">{pagina}</span> de {totalPaginas}</span>
                            <button
                                data-testid="pagina-siguiente"
                                onClick={() => setPagina(p => Math.min(totalPaginas, p + 1))}
                                disabled={pagina >= totalPaginas}
                                className="px-3 py-1.5 rounded-lg bg-zinc-800 hover:bg-zinc-700 text-zinc-300 text-sm disabled:opacity-40 disabled:cursor-not-allowed"
                            >Siguiente ▶</button>
                        </div>
                    </div>
                </div>

                </>
                )}

                {/* ══ Pestaña "Pago recurrente": cobro automático de Mercado Pago ══
                    En standby (COBRO_RECURRENTE_ACTIVO=false) no se monta. */}
                {COBRO_RECURRENTE_ACTIVO && pestana === 'recurrente' && (
                    <PagoRecurrentePanel habilitado />
                )}

                {showModal && (
                    <div className="fixed inset-0 bg-black bg-opacity-50 flex items-center justify-center z-50 p-4">
                        <div className="bg-zinc-900 rounded-lg shadow-xl max-w-md w-full">
                            <div className="bg-blue-900 text-white px-6 py-4 rounded-t-lg">
                                <h2 className="text-xl font-bold">{editingAlumno ? 'Editar Alumno' : (formData.rol === 'coach' ? 'Nuevo Coach' : 'Nuevo Alumno')}</h2>
                            </div>
                            <form onSubmit={handleSubmit} className="p-6 space-y-4">
                                <div>
                                    <label className="block text-sm font-medium text-zinc-300 mb-1">Nombre Completo</label>
                                    <input type="text" value={formData.nombre} onChange={(e) => setFormData({ ...formData, nombre: e.target.value })} className="w-full px-3 py-2 border border-zinc-700 rounded-lg focus:outline-none focus:ring-2 focus:ring-orange-500" required />
                                </div>
                                <div>
                                    <label className="block text-sm font-medium text-zinc-300 mb-1">RUT</label>
                                    <input type="text" value={formData.rut} onChange={(e) => setFormData({ ...formData, rut: e.target.value })} placeholder="12345678-9" className="w-full px-3 py-2 border border-zinc-700 rounded-lg focus:outline-none focus:ring-2 focus:ring-orange-500" required />
                                </div>
                                <div>
                                    <label className="block text-sm font-medium text-zinc-300 mb-1">Correo Electrónico</label>
                                    <input type="email" value={formData.correo} onChange={(e) => setFormData({ ...formData, correo: e.target.value })} className="w-full px-3 py-2 border border-zinc-700 rounded-lg focus:outline-none focus:ring-2 focus:ring-orange-500" required />
                                </div>
                                <div>
                                    <label className="block text-sm font-medium text-zinc-300 mb-1">Teléfono</label>
                                    <input type="tel" value={formData.telefono} onChange={(e) => setFormData({ ...formData, telefono: e.target.value })} className="w-full px-3 py-2 border border-zinc-700 rounded-lg focus:outline-none focus:ring-2 focus:ring-orange-500" required />
                                </div>
                                {/* D2: peso y género del alumno (obligatorios en el alta). Son los
                                    datos que el motor de niveles necesita; sin ellos el alumno nace
                                    con el perfil incompleto y su nivel nunca se publica. */}
                                {!editingAlumno && formData.rol === 'alumno' && (
                                    <div className="grid grid-cols-2 gap-3">
                                        <div>
                                            <label className="block text-sm font-medium text-zinc-300 mb-1">Peso (kg) *</label>
                                            <input type="number" min="1" max="400" step="0.1" value={formData.peso_kg} onChange={(e) => setFormData({ ...formData, peso_kg: e.target.value })} placeholder="70" className="w-full px-3 py-2 border border-zinc-700 rounded-lg focus:outline-none focus:ring-2 focus:ring-orange-500" required />
                                        </div>
                                        <div>
                                            <label className="block text-sm font-medium text-zinc-300 mb-1">Género *</label>
                                            <select value={formData.genero} onChange={(e) => setFormData({ ...formData, genero: e.target.value })} className="w-full px-3 py-2 border border-zinc-700 rounded-lg focus:outline-none focus:ring-2 focus:ring-orange-500" required>
                                                <option value="">Seleccionar</option>
                                                <option value="M">Masculino</option>
                                                <option value="F">Femenino</option>
                                            </select>
                                        </div>
                                    </div>
                                )}
                                {!editingAlumno && (
                                    <p className="text-xs text-zinc-500">
                                        Recibirá un correo con su contraseña provisional. Con ella entra y el
                                        sistema le pide cambiarla.
                                    </p>
                                )}
                                <div>
                                    <label className="block text-sm font-medium text-zinc-300 mb-1">Estado</label>
                                    <select value={formData.estado} onChange={(e) => setFormData({ ...formData, estado: e.target.value })} className="w-full px-3 py-2 border border-zinc-700 rounded-lg focus:outline-none focus:ring-2 focus:ring-orange-500">
                                        <option value="activo">Activo</option>
                                        <option value="inactivo">Inactivo</option>
                                    </select>
                                </div>
                                <div className="flex gap-3 pt-4">
                                    <button type="button" onClick={closeModal} className="flex-1 px-4 py-2 border border-zinc-700 text-zinc-300 rounded-lg hover:bg-zinc-800/50 transition-colors font-medium">Cancelar</button>
                                    <button type="submit" className="flex-1 px-4 py-2 bg-orange-500 text-white rounded-lg hover:bg-orange-600 transition-colors font-medium">{editingAlumno ? 'Actualizar' : 'Crear'}</button>
                                </div>
                            </form>
                        </div>
                    </div>
                )}

                {showVoucherModal && selectedAlumnoVoucher && (
                    <div className="fixed inset-0 bg-black bg-opacity-50 flex items-center justify-center z-50 p-4">
                        {/* `max-h` + `overflow-y-auto` en el CUERPO: antes el modal crecía
                            con el contenido y en pantallas bajas (o al abrir el comprobante)
                            los botones quedaban fuera de la vista. La cabecera no se mueve. */}
                        <div className="bg-zinc-900 rounded-lg shadow-xl max-w-3xl w-full max-h-[90vh] flex flex-col">
                            <div className="bg-purple-600 text-white px-6 py-4 rounded-t-lg flex items-center justify-between shrink-0">
                                <h2 className="text-xl font-bold">Comprobante de Pago</h2>
                                <button onClick={closeVoucherModal} className="text-white hover:text-gray-200 text-2xl">×</button>
                            </div>
                            <div className="p-6 space-y-6 overflow-y-auto">
                                <div className="bg-zinc-800/50 p-4 rounded-lg">
                                    <h3 className="text-sm font-semibold text-zinc-300 mb-3">Información del Alumno</h3>
                                    <div className="grid grid-cols-2 gap-4">
                                        <div><p className="text-xs text-zinc-400">Nombre</p><p className="text-sm font-medium text-zinc-100">{selectedAlumnoVoucher.nombre}</p></div>
                                        <div><p className="text-xs text-zinc-400">Correo</p><p className="text-sm font-medium text-zinc-100">{selectedAlumnoVoucher.correo}</p></div>
                                        <div><p className="text-xs text-zinc-400">Teléfono</p><p className="text-sm font-medium text-zinc-100">{selectedAlumnoVoucher.telefono}</p></div>
                                        <div><p className="text-xs text-zinc-400">Fecha Registro</p><p className="text-sm font-medium text-zinc-100">{fmtFecha(selectedAlumnoVoucher.created_at)}</p></div>
                                    </div>
                                </div>
                                {/* ── Comprobante REAL: el archivo que subió el alumno ──
                                    Se pide al endpoint autenticado (blob) porque
                                    /static/uploads/... se sirve sin token. Si el alumno no subió
                                    nada se dice con todas las letras: antes acá había un
                                    comprobante INVENTADO (TXN y monto fijos) y un cartel que
                                    daba el pago por verificado sin haber validado ningún
                                    archivo. */}
                                <div className="border border-zinc-700 rounded-lg bg-zinc-800/40 overflow-hidden"
                                    data-testid="comprobante-alumno">
                                    <div className="px-4 py-3 border-b border-zinc-800 flex flex-wrap items-center justify-between gap-2">
                                        <h3 className="text-sm font-semibold text-zinc-200">
                                            Comprobante enviado por el alumno
                                        </h3>
                                        {solicitudComprobante && (
                                            <span className={`text-xs font-medium ${estadoSolicitudPlan(solicitudComprobante.estado).clase}`}
                                                data-testid="estado-comprobante">
                                                Solicitud #{solicitudComprobante.id} ·{' '}
                                                {estadoSolicitudPlan(solicitudComprobante.estado).texto}
                                            </span>
                                        )}
                                    </div>

                                    {solicitudesPlanQ.isLoading ? (
                                        <div className="p-8 flex items-center justify-center">
                                            <div className="animate-spin rounded-full h-8 w-8 border-b-2 border-purple-500" />
                                        </div>
                                    ) : solicitudesPlanQ.error ? (
                                        <div className="p-6 text-center" data-testid="error-comprobante">
                                            <p className="text-sm text-red-400">
                                                No se pudieron cargar las solicitudes del alumno.
                                            </p>
                                            <button
                                                onClick={() => solicitudesPlanQ.refetch()}
                                                className="mt-3 px-4 py-2 rounded-lg bg-zinc-800 hover:bg-zinc-700 text-zinc-300 text-sm transition-colors"
                                            >
                                                Reintentar
                                            </button>
                                        </div>
                                    ) : !solicitudComprobante ? (
                                        <p className="p-6 text-sm text-zinc-400" data-testid="sin-comprobante">
                                            Este alumno no tiene comprobantes de plan cargados.
                                            <span className="block text-xs text-zinc-500 mt-1">
                                                Aparecen cuando el alumno sube el pago de un plan
                                                desde su panel.
                                            </span>
                                        </p>
                                    ) : (
                                        <>
                                            <div className="px-4 py-2 text-xs text-zinc-400 flex flex-wrap gap-x-4 gap-y-1">
                                                <span>
                                                    Plan:{' '}
                                                    <span className="text-zinc-200">{solicitudComprobante.plan_nombre}</span>
                                                </span>
                                                <span>
                                                    Monto:{' '}
                                                    <span className="text-zinc-200 font-semibold">
                                                        ${(solicitudComprobante.precio_final
                                                            ?? solicitudComprobante.plan_precio ?? 0).toLocaleString('es-CL')}
                                                    </span>
                                                    {solicitudComprobante.descuento_pct != null && (
                                                        <span className="ml-1 text-amber-300">
                                                            (−{solicitudComprobante.descuento_pct} % sobre
                                                            ${(solicitudComprobante.plan_precio || 0).toLocaleString('es-CL')})
                                                        </span>
                                                    )}
                                                </span>
                                                <span>
                                                    Enviado: {fmtFechaChile(solicitudComprobante.created_at)}
                                                </span>
                                            </div>
                                            <div className="p-4 min-h-[12rem] flex items-center justify-center bg-zinc-950/40">
                                                {comprobantePreview.loading ? (
                                                    <div className="animate-spin rounded-full h-8 w-8 border-b-2 border-purple-500" />
                                                ) : comprobantePreview.error ? (
                                                    <div className="text-center" data-testid="error-vista-comprobante">
                                                        <p className="text-sm text-red-400">{comprobantePreview.error}</p>
                                                        <button
                                                            onClick={reintentarComprobante}
                                                            className="mt-3 px-4 py-2 rounded-lg bg-zinc-800 hover:bg-zinc-700 text-zinc-300 text-sm transition-colors"
                                                        >
                                                            Reintentar
                                                        </button>
                                                    </div>
                                                ) : comprobantePreview.blobUrl ? (
                                                    comprobantePreview.mime.includes('pdf') ? (
                                                        <iframe src={comprobantePreview.blobUrl}
                                                            className="w-full h-80 rounded"
                                                            title="Comprobante PDF" />
                                                    ) : (
                                                        <img src={comprobantePreview.blobUrl} alt="Comprobante"
                                                            className="max-h-80 w-auto rounded" />
                                                    )
                                                ) : (
                                                    <p className="text-zinc-400 text-sm">Sin vista previa</p>
                                                )}
                                            </div>
                                            <div className="px-4 py-3 border-t border-zinc-800 flex justify-end">
                                                <button
                                                    onClick={async () => {
                                                        setAvisoComprobante('');
                                                        const r = await descargarComprobante();
                                                        if (!r.ok) {
                                                            setAvisoComprobante(r.error
                                                                || 'No se pudo descargar el comprobante');
                                                        }
                                                    }}
                                                    disabled={descargandoComprobante}
                                                    className="px-4 py-2 rounded-lg bg-purple-600 hover:bg-purple-700 disabled:opacity-50 text-white text-sm font-medium transition-colors"
                                                    data-testid="descargar-comprobante"
                                                >
                                                    {descargandoComprobante ? 'Descargando…' : '⬇ Descargar comprobante'}
                                                </button>
                                            </div>
                                            {avisoComprobante && (
                                                <p className="px-4 pb-3 text-xs text-red-400"
                                                    data-testid="error-descarga-comprobante">
                                                    ⚠️ {avisoComprobante}
                                                </p>
                                            )}
                                        </>
                                    )}
                                </div>

                                {/* ── SUSCRIPCIÓN ACTUAL: editar plan/vencimiento/créditos ──
                                    "Aprobar Pago" CREA otra suscripción; esto EDITA la que
                                    el alumno ya tiene (sin darla de baja y volver a crearla).
                                    Una suscripción de pago automático de Mercado Pago no se
                                    toca desde acá: el webhook de MP la reescribiría. */}
                                {suscripcionActivaAlumno && (
                                    <div className="border-t border-zinc-800 pt-4 space-y-3"
                                        data-testid="panel-editar-suscripcion">
                                        <div>
                                            <h3 className="text-sm font-semibold text-zinc-200">
                                                Suscripción actual
                                            </h3>
                                            <p className="text-xs text-zinc-500 mt-1">
                                                <span className="font-medium text-zinc-300">
                                                    {nombrePlan(planes, suscripcionActivaAlumno.plan_id)}
                                                </span>
                                                {' · '}vence el{' '}
                                                {fmtFechaChile(suscripcionActivaAlumno.fecha_expiracion)}
                                                {' · '}
                                                {suscripcionActivaAlumno.creditos_disponibles == null
                                                    ? 'créditos ilimitados'
                                                    : `${suscripcionActivaAlumno.creditos_disponibles} de ${suscripcionActivaAlumno.creditos_totales} créditos`}
                                            </p>
                                        </div>

                                        {!editandoSuscripcion && (
                                            <div className="flex flex-col gap-2 sm:flex-row sm:items-center">
                                                <button
                                                    type="button"
                                                    onClick={abrirEdicionSuscripcion}
                                                    disabled={suscripcionVinculadaMp}
                                                    title={suscripcionVinculadaMp
                                                        ? 'Vinculada a Mercado Pago, no editable'
                                                        : 'Editar plan, vencimiento y créditos'}
                                                    data-testid="abrir-edicion-suscripcion"
                                                    className="rounded-lg border border-orange-500/60 px-4 py-2 text-sm font-bold uppercase tracking-wide text-orange-400 transition-colors hover:bg-orange-500/10 disabled:cursor-not-allowed disabled:opacity-40 disabled:hover:bg-transparent"
                                                >
                                                    Editar Suscripción
                                                </button>
                                                {suscripcionVinculadaMp && (
                                                    <p className="text-[11px] text-zinc-500">
                                                        Vinculada a Mercado Pago, no editable.
                                                    </p>
                                                )}
                                            </div>
                                        )}

                                        {editandoSuscripcion && (
                                            <div className="space-y-3" data-testid="form-editar-suscripcion">
                                                <div>
                                                    <label className="block text-xs text-zinc-500 mb-1">Plan</label>
                                                    <select
                                                        value={formEdicion.plan_id}
                                                        onChange={(e) => setFormEdicion({ ...formEdicion, plan_id: e.target.value })}
                                                        data-testid="edicion-plan"
                                                        className="w-full bg-zinc-800 border border-zinc-700 rounded-lg px-3 py-2 text-sm text-zinc-100 focus:outline-none focus:ring-2 focus:ring-orange-500"
                                                    >
                                                        <option value="">-- Elige un plan --</option>
                                                        {planes.map((p) => (
                                                            <option key={p.id} value={p.id}>
                                                                {p.nombre} — ${p.precio_clp?.toLocaleString('es-CL')} / {p.duracion_dias} días
                                                            </option>
                                                        ))}
                                                    </select>
                                                </div>
                                                <div>
                                                    <label className="block text-xs text-zinc-500 mb-1">Vence el</label>
                                                    <input
                                                        type="date"
                                                        value={formEdicion.fecha_expiracion}
                                                        onChange={(e) => setFormEdicion({ ...formEdicion, fecha_expiracion: e.target.value })}
                                                        data-testid="edicion-fecha-expiracion"
                                                        className="w-full bg-zinc-800 border border-zinc-700 rounded-lg px-3 py-2 text-sm text-zinc-100 focus:outline-none focus:ring-2 focus:ring-orange-500"
                                                    />
                                                </div>
                                                <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                                                    <div>
                                                        <label className="block text-xs text-zinc-500 mb-1">Créditos totales</label>
                                                        <input
                                                            type="number"
                                                            min="0"
                                                            value={formEdicion.creditos_totales}
                                                            onChange={(e) => setFormEdicion({ ...formEdicion, creditos_totales: e.target.value })}
                                                            disabled={edicionIlimitada}
                                                            placeholder={edicionIlimitada ? 'No aplica (ilimitado)' : 'Ej. 20'}
                                                            data-testid="edicion-creditos-totales"
                                                            className="w-full bg-zinc-800 border border-zinc-700 rounded-lg px-3 py-2 text-sm text-zinc-100 disabled:opacity-50 focus:outline-none focus:ring-2 focus:ring-orange-500"
                                                        />
                                                    </div>
                                                    <div>
                                                        <label className="block text-xs text-zinc-500 mb-1">Créditos disponibles</label>
                                                        <input
                                                            type="number"
                                                            min="0"
                                                            value={formEdicion.creditos_disponibles}
                                                            onChange={(e) => setFormEdicion({ ...formEdicion, creditos_disponibles: e.target.value })}
                                                            disabled={edicionIlimitada}
                                                            placeholder={edicionIlimitada ? 'No aplica (ilimitado)' : 'Ej. 12'}
                                                            data-testid="edicion-creditos-disponibles"
                                                            className="w-full bg-zinc-800 border border-zinc-700 rounded-lg px-3 py-2 text-sm text-zinc-100 disabled:opacity-50 focus:outline-none focus:ring-2 focus:ring-orange-500"
                                                        />
                                                    </div>
                                                </div>
                                                {edicionIlimitada && (
                                                    <p className="text-[11px] text-zinc-500">
                                                        El plan elegido es ilimitado: los créditos se guardan vacíos.
                                                    </p>
                                                )}
                                                <div className="flex flex-wrap gap-3 pt-1">
                                                    <button
                                                        type="button"
                                                        onClick={cancelarEdicionSuscripcion}
                                                        className="px-4 py-2 rounded-lg border border-zinc-700 text-sm font-medium text-zinc-300 transition-colors hover:bg-zinc-800"
                                                    >
                                                        Cancelar
                                                    </button>
                                                    <button
                                                        type="button"
                                                        onClick={guardarEdicionSuscripcion}
                                                        disabled={editarSuscripcion.isPending}
                                                        data-testid="guardar-edicion-suscripcion"
                                                        className="px-4 py-2 rounded-lg bg-orange-500 text-sm font-bold uppercase tracking-wide text-white transition-colors hover:bg-orange-600 disabled:cursor-not-allowed disabled:opacity-50"
                                                    >
                                                        {editarSuscripcion.isPending ? 'Guardando...' : 'Guardar cambios'}
                                                    </button>
                                                </div>
                                            </div>
                                        )}

                                        {mensajeEdicion && (
                                            <p className={`text-sm font-medium ${mensajeEdicion === MSG_EDICION_OK ? 'text-green-500' : 'text-red-400'}`}
                                                data-testid="mensaje-edicion-suscripcion">
                                                {mensajeEdicion}
                                            </p>
                                        )}
                                    </div>
                                )}

                                {/* ── ¿Comprobante pendiente? Primero Pendientes ──────
                                    Si el alumno ya subió un comprobante esperando revisión,
                                    el camino correcto es /admin/pendientes?tab=solicitudes:
                                    ahí se activa el plan, queda quién aprobó y se le avisa
                                    al alumno. La aprobación manual esconde sus controles
                                    detrás de un clic para no crear una SEGUNDA
                                    suscripción por error (el bug: se aprobaba a mano algo
                                    que ya estaba esperando en Pendientes). */}
                                {!aprobacionManualVisible && (
                                    <div className="border-t border-zinc-800 pt-4 space-y-3"
                                        data-testid="aviso-solicitud-pendiente">
                                        <div>
                                            <h3 className="text-sm font-semibold text-teal-300">
                                                ✅ Este pago se aprueba desde Pendientes
                                            </h3>
                                            <p className="text-xs text-zinc-400 mt-1">
                                                <span className="font-medium text-zinc-200">
                                                    {selectedAlumnoVoucher?.nombre}
                                                </span>{' '}
                                                subió el comprobante
                                                {solicitudComprobante?.plan_nombre && (
                                                    <>
                                                        {' '}del plan{' '}
                                                        <span className="font-medium text-zinc-200">
                                                            {solicitudComprobante.plan_nombre}
                                                        </span>
                                                    </>
                                                )}{' '}
                                                y está esperando revisión. Aprobarlo ahí activa el
                                                plan y le avisa al alumno.
                                            </p>
                                        </div>
                                        <div className="flex flex-col gap-2 sm:flex-row">
                                            <button
                                                type="button"
                                                onClick={() => {
                                                    closeVoucherModal();
                                                    navigate('/admin/pendientes?tab=solicitudes');
                                                }}
                                                data-testid="ir-a-pendientes"
                                                className="rounded-lg bg-teal-600 px-3 py-2 text-sm font-medium text-white transition-colors hover:bg-teal-700"
                                            >
                                                Ir a Pendientes →
                                            </button>
                                            <button
                                                type="button"
                                                onClick={() => setMostrarAprobacionManual(true)}
                                                data-testid="abrir-aprobacion-manual"
                                                className="rounded-lg border border-zinc-700 px-3 py-2 text-sm font-medium text-zinc-300 hover:bg-zinc-800 hover:text-zinc-100"
                                            >
                                                El pago llegó por fuera de la app
                                            </button>
                                        </div>
                                        <p className="text-[11px] text-zinc-500">
                                            La aprobación manual crea la suscripción sin registro de
                                            revisión: usala sólo si el alumno pagó sin subir la solicitud.
                                        </p>
                                    </div>
                                )}

                                {/* ── Aprobación MANUAL (crear la suscripción a mano) ──
                                    El camino normal es aprobar el comprobante en Admin →
                                    Pendientes de revisión (activa el plan y avisa al alumno).
                                    Esto queda para el pago que llegó por fuera de la app. */}
                                {aprobacionManualVisible && (
                                <>
                                <div className="border-t border-zinc-800 pt-4 space-y-4"
                                    data-testid="aprobacion-manual">
                                    <div>
                                        <h3 className="text-sm font-semibold text-zinc-200">Aprobación manual</h3>
                                        <p className="text-xs text-zinc-500 mt-1">
                                            Sólo si el alumno pagó sin subir la solicitud: acá se crea
                                            la suscripción a mano.
                                        </p>
                                    </div>
                                {planVigenteAlumno && (
                                    <div className="bg-amber-500/10 border-l-4 border-amber-500 rounded p-4 text-sm text-amber-200"
                                        data-testid="aviso-plan-vigente">
                                        ⚠️ Este alumno ya tiene el plan{' '}
                                        <span className="font-bold">{planVigenteAlumno.plan_nombre}</span>{' '}
                                        vigente hasta el {fmtFechaChile(planVigenteAlumno.fecha_expiracion)}.
                                        <p className="text-xs mt-1 text-amber-300/80">
                                            ¿Crear otro de todas formas? Se creará una SEGUNDA suscripción
                                            activa sobre la que ya tiene.
                                        </p>
                                        <label className="mt-3 flex items-center gap-2 cursor-pointer text-amber-100">
                                            <input
                                                type="checkbox"
                                                checked={confirmarDuplicado}
                                                onChange={(e) => setConfirmarDuplicado(e.target.checked)}
                                                data-testid="confirmar-plan-duplicado"
                                            />
                                            Sí, crear una nueva suscripción de todas formas
                                        </label>
                                    </div>
                                )}
                                <div>
                                    <label className="block text-sm font-medium text-zinc-300 mb-1">Seleccionar Plan</label>
                                    <select value={planSeleccionado} onChange={(e) => setPlanSeleccionado(e.target.value)} className="w-full px-3 py-2 border border-zinc-700 rounded-lg focus:outline-none focus:ring-2 focus:ring-green-500">
                                        <option value="">-- Elige un plan --</option>
                                        {planes.map((p) => (
                                            <option key={p.id} value={p.id}>{p.nombre} — ${p.precio_clp?.toLocaleString('es-CL')} / {p.duracion_dias} días</option>
                                        ))}
                                    </select>
                                </div>
                                {planElegido && (
                                    <p className="text-sm text-zinc-300" data-testid="precio-precargado">
                                        Precio a cobrar:{' '}
                                        <span className="font-bold text-white">
                                            ${(precioConBeneficio(planElegido)?.precio_final_clp
                                                ?? planElegido.precio_clp ?? 0).toLocaleString('es-CL')}
                                        </span>
                                        {precioConBeneficio(planElegido) && (
                                            <span className="ml-2 text-xs text-zinc-500 line-through">
                                                ${(planElegido.precio_clp || 0).toLocaleString('es-CL')}
                                            </span>
                                        )}
                                    </p>
                                )}
                                {beneficioAlumno?.descuento_pct && (
                                    <div className="bg-amber-500/10 border-l-4 border-amber-500 rounded p-3 text-sm text-amber-200"
                                        data-testid="aviso-beneficio-alumno">
                                        🎁 Este alumno tiene un −{beneficioAlumno.descuento_pct} % de
                                        descuento vigente hasta el {fmtFechaChile(beneficioAlumno.descuento_hasta)}.
                                        <span className="block text-xs mt-1 text-amber-300/80">
                                            El descuento lo aplica el sistema cuando él solicita su plan
                                            desde la app: acá se muestra para cobrar el precio correcto.
                                        </span>
                                    </div>
                                )}
                                </div>
                                {mensajeAprobacion && (
                                    <p className={`text-sm font-medium ${mensajeAprobacion.startsWith('✅') ? 'text-green-700' : 'text-red-600'}`}>
                                        {mensajeAprobacion}
                                    </p>
                                )}
                                <div className="flex gap-3 pt-4">
                                    <button onClick={closeVoucherModal} className="flex-1 px-4 py-2 border border-zinc-700 text-zinc-300 rounded-lg hover:bg-zinc-800/50 transition-colors font-medium">Cerrar</button>
                                    <button
                                        disabled={crearSuscripcion.isPending || (planVigenteAlumno && !confirmarDuplicado)}
                                        onClick={async () => {
                                            if (!planSeleccionado) { setMensajeAprobacion('Debes seleccionar un plan antes de aprobar.'); return; }
                                            if (planVigenteAlumno && !confirmarDuplicado) { setMensajeAprobacion('El alumno ya tiene un plan vigente: marca la confirmación para crear otra suscripción.'); return; }
                                            setMensajeAprobacion('');
                                            try {
                                                const plan = planes.find((p) => p.id === parseInt(planSeleccionado));
                                                // Duracion exacta desde el instante del alta: el vencimiento cae el mismo
                                                // dia chileno N dias despues (sin aritmetica de calendario del navegador).
                                                const fechaInicio = new Date();
                                                const fechaExpiracion = sumarDiasInstante(fechaInicio, plan?.duracion_dias || 30);
                                                await crearSuscripcion.mutateAsync({
                                                    tenant_id: tenant_id,
                                                    usuario_id: selectedAlumnoVoucher.id,
                                                    plan_id: parseInt(planSeleccionado),
                                                    fecha_inicio: fechaInicio.toISOString(),
                                                    fecha_expiracion: fechaExpiracion.toISOString(),
                                                    estado: 'activo',
                                                    creditos_totales: plan?.es_ilimitado ? null : (plan?.creditos || null),
                                                    creditos_disponibles: plan?.es_ilimitado ? null : (plan?.creditos || null),
                                                });
                                                setMensajeAprobacion('✅ Suscripción creada correctamente.');
                                                setTimeout(() => closeVoucherModal(), 1500);
                                            } catch (error) {
                                                console.error('Error al crear suscripción:', error);
                                                setMensajeAprobacion('Error al crear la suscripción. Intenta nuevamente.');
                                            }
                                        }}
                                        className="flex-1 px-4 py-2 bg-green-600 text-white rounded-lg hover:bg-green-700 transition-colors font-medium disabled:opacity-50 disabled:cursor-not-allowed"
                                    >
                                        {crearSuscripcion.isPending ? 'Aprobando...' : 'Aprobar Pago'}
                                    </button>
                                </div>
                                </>
                                )}
                            </div>
                        </div>
                    </div>
                )}
            </div>

        </Layout>
    );
};

export default Alumnos;