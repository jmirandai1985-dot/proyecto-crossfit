import React, { useEffect, useMemo, useRef, useState } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import Layout from '../../components/Layout';
import { useAuth } from '../../context/AuthContext';
import { useSearchParams } from 'react-router-dom';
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
import ModalMotivoRechazo from '../../components/pendientes/ModalMotivoRechazo';
import { fmtFechaChile } from '../../utils/fecha';
// El comprobante del alumno se pide al endpoint AUTENTICADO (blob): /static/uploads/...
// se sirve sin token, así que no se puede abrir por URL pública.
import { useDocumentoAutenticado } from '../../hooks/useDocumentoAutenticado';
import {
    SIN_DATOS, useAlumnosPaginados, useAprobarSolicitud, useDesactivarUsuario,
    useGuardarUsuario, usePlanes, useRechazarSolicitud,
    useSolicitudesPlanAlumno, useSuscripcionesActivas,
} from '../../hooks/queries';
// Las reglas del padrón (¿la suscripción está vigente HOY?, badge del estado, params del
// listado paginado, tramos de la paginación) viven en `utils/alumnos`: las comparte la
// tabla de escritorio con la vista móvil del padrón (A5) y no pueden divergir.
import {
    badgeEstado, estadoSolicitudPlan, fechaBajaProgramada, nombrePlan,
    paginaFueraDeRango, paginaValida, rangoMostrado, solicitudConComprobante,
    suscripcionDeAlumno,
} from '../../utils/alumnos';
// Flag compartido: el cobro recurrente está en standby (ver `config/features.js`).
import { COBRO_RECURRENTE_ACTIVO } from '../../config/features';


// `?estado=` que acepta `GET /usuarios/`. La tarjeta "Alumnos Activos" del
// Dashboard llega con `?estado=activo`, así la tabla abre YA filtrada en el
// servidor (no filtra la página actual en el cliente).
const ESTADOS_PADRON = new Set(['activo', 'pendiente_activacion', 'rechazado', 'baja']);

// Feedback de la BAJA (soft delete). El texto de error NO afirma que falló: la baja
// se commitea antes de la auditoría, así que un 500 puede llegar con la baja YA
// aplicada (ver `handleDelete`).
const MSG_BAJA_OK = 'Alumno dado de baja';
const MSG_BAJA_DUDOSA = 'Revisa la lista: la baja pudo aplicarse';

// Pestañas superiores de la pantalla. La baja de un alumno NO tiene pestaña propia:
// se hace desde "Alumnos" → Dar de baja. (La pestaña "Dar de baja alumno" era un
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
    const { tenant_id, usuario_id } = useAuth();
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
    // Resultado de la última acción sobre el comprobante (aprobar o rechazar).
    const [mensajeSolicitud, setMensajeSolicitud] = useState('');
    // Ventana de motivo del rechazo: el MISMO componente de las colas de Pendientes.
    const [rechazoAbierto, setRechazoAbierto] = useState(false);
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

    // Catálogo COMPLETO de planes del box (activos e inactivos): lo comparten la
    // tabla (columna Plan Activo) y la vista móvil, que resuelven el nombre con
    // `nombrePlan`. Los planes desactivados también deben mostrar su nombre.
    const { data: planesData } = usePlanes();
    const planes = planesData ?? SIN_DATOS;

    // Suscripciones ACTIVAS del box: de acá salen "Plan Activo" y los créditos de la fila.
    const { data: suscripcionesData } = useSuscripcionesActivas();
    const suscripciones = suscripcionesData ?? SIN_DATOS;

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
    // ¿El comprobante está esperando revisión? Sólo entonces se ofrece aprobar o
    // rechazar; después queda en modo lectura con el estado final.
    const solicitudPendiente = solicitudComprobante?.estado === 'pending';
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
    // Mismo camino que Admin -> Pendientes: aprobar activa el plan, registra quién
    // aprobó y avisa al alumno; rechazar guarda el motivo que ve en su panel.
    const aprobarSolicitud = useAprobarSolicitud();
    const rechazarSolicitud = useRechazarSolicitud();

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
        setMensajeSolicitud('');
        setAvisoComprobante('');
        setRechazoAbierto(false);
        setShowVoucherModal(true);
        // El COMPROBANTE lo resuelve `useSolicitudesPlanAlumno` (arranca al quedar
        // puesto `selectedAlumnoVoucher`).
    };

    const closeVoucherModal = () => {
        setShowVoucherModal(false);
        setSelectedAlumnoVoucher(null);
        setMensajeSolicitud('');
        setAvisoComprobante('');
        setRechazoAbierto(false);
    };

    // ── Aprobar / rechazar el comprobante ───────────────────────────────────────
    // Mismo camino que Admin -> Pendientes (`useAprobarSolicitud` /
    // `useRechazarSolicitud`): los hooks invalidan `['solicitudes']`, así que el
    // modal pasa solo al estado de lectura con el resultado.
    const aprobarComprobante = async () => {
        if (!solicitudComprobante) return;
        setMensajeSolicitud('');
        try {
            const resultado = await aprobarSolicitud.mutateAsync(solicitudComprobante.id);
            setMensajeSolicitud(resultado?.estado === 'en_cola'
                ? `Solicitud #${solicitudComprobante.id} aprobada. El plan quedó en cola: se activa cuando termine el plan actual.`
                : `Solicitud #${solicitudComprobante.id} aprobada. Plan activado y alumno notificado.`);
        } catch (error) {
            setMensajeSolicitud(error?.response?.data?.detail
                || 'No se pudo aprobar la solicitud. Intenta nuevamente.');
        }
    };

    const rechazarComprobante = async (motivo) => {
        if (!solicitudComprobante) return;
        setMensajeSolicitud('');
        try {
            await rechazarSolicitud.mutateAsync({ id: solicitudComprobante.id, motivo });
            setRechazoAbierto(false);
            setMensajeSolicitud(`Solicitud #${solicitudComprobante.id} rechazada.`);
        } catch (error) {
            // La ventana de motivo queda abierta con lo escrito (mismo criterio que
            // PanelSolicitudes).
            setMensajeSolicitud(error?.response?.data?.detail
                || 'No se pudo rechazar la solicitud. Intenta nuevamente.');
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

    // El admin logueado y los administradores no se dan de baja desde el padrón: la
    // fila no muestra el botón (el backend igual responde 403).
    const puedeDarDeBaja = (alumno) => (
        Number(alumno?.id) !== Number(usuario_id) && alumno?.rol !== 'administrador'
    );

    // La baja es LÓGICA: no borra filas; retira el acceso y conserva el historial.
    const handleDelete = async (alumno) => {
        if (!window.confirm(`¿Dar de baja a ${alumno.nombre}? Perderá el acceso. Su historial se conserva.`)) return;
        setMensajeBaja('');
        try {
            // La baja invalida `['usuarios']`: el servidor vuelve a mandar el padrón y con
            // el total recalculado (filtrar en el cliente dejaría el pie "Mostrando A-B de
            // N" mintiendo y la página con una fila de menos).
            await desactivarUsuario.mutateAsync(alumno.id);
            // 204 sin cuerpo = baja aplicada. Antes la fila desaparecía sin decir nada.
            setMensajeBaja(MSG_BAJA_OK);
        } catch (error) {
            console.error('Error al dar de baja al alumno:', error);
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
                            puedeDarDeBaja={puedeDarDeBaja}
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
                                                    Voucher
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
                                                {puedeDarDeBaja(alumno) && (
                                                    <button
                                                        onClick={() => handleDelete(alumno)}
                                                        aria-label={`Dar de baja a ${alumno.nombre}`}
                                                        className="px-3 py-1 text-red-600 hover:bg-red-50 rounded transition-colors text-xs font-medium"
                                                    >
                                                        Dar de baja
                                                    </button>
                                                )}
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
                                                    {descargandoComprobante ? 'Descargando…' : 'Descargar comprobante'}
                                                </button>
                                            </div>
                                            {avisoComprobante && (
                                                <p className="px-4 pb-3 text-xs text-red-400"
                                                    data-testid="error-descarga-comprobante">
                                                    {avisoComprobante}
                                                </p>
                                            )}
                                        </>
                                    )}
                                </div>

                                {/* ── Revisar y aprobar/rechazar (solo con comprobante pendiente) ──
                                    El admin NO elige el plan: el alumno ya lo eligió en su
                                    solicitud. Aprobar usa el MISMO camino que Admin -> Pendientes
                                    (activa el plan, registra quién aprobó y avisa al alumno). */}
                                {solicitudComprobante && (
                                    <div className="border-t border-zinc-800 pt-4 space-y-3"
                                        data-testid="acciones-solicitud">
                                        {solicitudPendiente ? (
                                            <>
                                                <div>
                                                    <h3 className="text-sm font-semibold text-zinc-200">
                                                        Revisar el comprobante
                                                    </h3>
                                                    <p className="text-xs text-zinc-500 mt-1">
                                                        Aprobar activa el plan que el alumno ya eligió y le
                                                        avisa. Rechazar pide un motivo, que el alumno verá en
                                                        su panel.
                                                    </p>
                                                </div>
                                                <div className="flex flex-wrap gap-3">
                                                    <button
                                                        type="button"
                                                        onClick={() => setRechazoAbierto(true)}
                                                        disabled={rechazarSolicitud.isPending}
                                                        data-testid="rechazar-solicitud"
                                                        className="px-4 py-2 rounded-lg border border-red-500/40 text-red-300 hover:bg-red-500/10 text-sm font-semibold transition-colors disabled:opacity-50"
                                                    >
                                                        Rechazar
                                                    </button>
                                                    <button
                                                        type="button"
                                                        onClick={aprobarComprobante}
                                                        disabled={aprobarSolicitud.isPending}
                                                        data-testid="aprobar-solicitud"
                                                        className="px-4 py-2 rounded-lg bg-emerald-500 hover:bg-emerald-600 text-white text-sm font-semibold transition-colors disabled:opacity-50"
                                                    >
                                                        {aprobarSolicitud.isPending ? 'Aprobando…' : 'Aprobar plan'}
                                                    </button>
                                                </div>
                                            </>
                                        ) : (
                                            <div>
                                                <h3 className="text-sm font-semibold text-zinc-200">
                                                    Solicitud revisada
                                                </h3>
                                                <p className="text-xs text-zinc-500 mt-1"
                                                    data-testid="solicitud-solo-lectura">
                                                    Esta solicitud ya no está pendiente: el modal queda en
                                                    solo lectura.
                                                </p>
                                            </div>
                                        )}
                                        {mensajeSolicitud && (
                                            <p className="text-sm font-medium text-zinc-200"
                                                role="status" data-testid="mensaje-solicitud">
                                                {mensajeSolicitud}
                                            </p>
                                        )}
                                    </div>
                                )}

                            </div>
                        </div>
                    </div>
                )}

                {/* Rechazo: el MISMO modal de motivo que usan las colas de Pendientes. */}
                {rechazoAbierto && solicitudComprobante && (
                    <ModalMotivoRechazo
                        titulo="Rechazar solicitud"
                        contexto={`Solicitud #${solicitudComprobante.id} de ${selectedAlumnoVoucher?.nombre || 'el alumno'} para el plan ${solicitudComprobante.plan_nombre || 'elegido'}.`}
                        ayuda="El alumno verá el motivo en su panel y podrá volver a enviar el comprobante."
                        enviando={rechazarSolicitud.isPending}
                        onConfirmar={rechazarComprobante}
                        onCancelar={() => setRechazoAbierto(false)}
                    />
                )}

            </div>

        </Layout>
    );
};

export default Alumnos;
