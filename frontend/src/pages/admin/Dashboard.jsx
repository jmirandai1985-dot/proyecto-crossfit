import React, { useState, useEffect, useMemo } from 'react';
import { useNavigate } from 'react-router-dom';
import {
    Activity, Banknote, Clock, DollarSign, ShoppingCart,
    Target, TrendingUp, TriangleAlert, UserPlus, Users,
} from 'lucide-react';
import Layout from '../../components/Layout';
import { useAuth } from '../../context/AuthContext';
// Dashboard MÓVIL (<768px) del admin: réplica del mockup admin-mobile-mockup.html
// conectada a datos reales. Conviven por CSS (`md:hidden` / `hidden md:block`), igual
// que el Inicio del alumno: en ≥768px esta pantalla queda EXACTAMENTE como hoy.
import InicioMobileAdmin from './InicioMobileAdmin';
import api from '../../services/api';
import { hoyChileStr } from '../../utils/fecha';
// Filtros del modal "Membresías del Mes": buscador por alumno, tipo de plan (con la
// opción de sacar las pruebas) y orden por fecha. Lógica en JS puro y testeable.
import {
    FILTRO_PLAN_SIN_PRUEBA, FILTRO_PLAN_TODOS, filtrarMembresias, planesDe,
} from '../../utils/membresiasMes';
import AdminTarjetaAlumnosPrueba from '../../components/AdminTarjetaAlumnosPrueba';
// La tarjeta "Ingresos del día (bruto)" abre el desglose de /kpis/desglose/* (KpiDesgloseModal).
// Paneles de las tarjetas de NEGOCIO y de OCUPACIÓN: se abren anclados a su
// tarjeta (TarjetaConPanel), no debajo de la fila. Los datos los trae `useResumenAdmin`.
import {
    PanelAlumnosActivos,
    PanelOcupacionConDatos,
} from '../../components/dashboard/PanelesNegocio';
import { PanelAsistenciaReal } from '../../components/dashboard/PanelAsistenciaReal';
// "Pagos diferidos": la tarjeta del inicio (resumen) abre ESTE panel con la lista
// de deudas abiertas. Es el mismo componente que usa el inicio móvil.
// `resumenTarjeta` decide los textos ("3 alumnos" / "1 vencido") y cuándo NO se
// dibuja la tarjeta (cantidad 0): lógica pura, probada en node.
import PanelPagosDiferidos from '../../components/dashboard/PanelPagosDiferidos';
import { resumenTarjeta } from '../../utils/pagoDiferidoAdmin';
import { KpiDesgloseModal } from '../../components/kpis/KpiDesgloseModal';
import {
    COLS_ALUMNOS, COLS_BAZAR, COLS_INGRESOS_DIA, COLS_INGRESOS_MEMBRESIA,
    COLS_INGRESOS_MES, COLS_MRR,
} from '../../components/kpis/columnasDesglose';
// "Asistencia de hoy": próximas 3 clases (no terminadas) con barra de reservas sobre
// el cupo y, como apoyo, las clases realizadas del día y las asistencias marcadas hoy.
// Mismo destino: /admin/asistencia.
import TarjetaAsistenciaHoy from '../../components/dashboard/TarjetaAsistenciaHoy';
// Aviso REUTILIZABLE (secciones + Reintentar) para las tarjetas que pueden fallar.
import AvisoCarga from '../../components/AvisoCarga';
import { KpiCard } from '../../components/kpis/KpiCard';
import { useResumenAdmin } from '../../components/dashboard/useResumenAdmin';
import { formatCLP, formatPorcentaje, textoOcupacion } from '../../utils/formato';
// Vista previa/descarga del voucher: la lógica del blob autenticado (y su
// descarga forzada) vive en el hook compartido, no en cada pantalla.
import { useDocumentoAutenticado } from '../../hooks/useDocumentoAutenticado';
// Datos compartidos con otras pantallas, en la caché de React Query (misma queryKey:
// lo que una pantalla ya trajo, la otra lo pinta sin volver a pedirlo).
import { mensajeError } from '../../services/queryClient';
import {
    useAprobarCertificado, useAprobarSolicitud, useAlumnosNuevosMes,
    useClasesAsistenciaHoy, useCountPendientesActivacion,
    useDesgloseAlumnos,
    useRechazarCertificado, useRechazarSolicitud, useResumenPagosDiferidos,
    useResumenPendientes,
    useSolicitudesPendientes, useStatsDashboard,
} from '../../hooks/queries';
// Contadores de la pantalla unificada "Pendientes" (Tanda 4): la tarjeta del
// Dashboard, el badge del menú, la campana y la pantalla leen el MISMO resumen.
import { normalizarResumen, rutaPendientes } from '../../utils/pendientes';

// Cómo se ve el estado del CERTIFICADO de estudiante en la cola (migración 099).
// `vencido` NO está guardado: es un `pendiente` de más de 48 h que el backend
// deriva (`services/certificado_estudiante.estado_visible`).
const TEXTO_CERTIFICADO = {
    pendiente: 'Pendiente',
    vencido: 'Vencido',
    aprobado: 'Aprobado',
    rechazado: 'Rechazado',
};
const COLOR_CERTIFICADO = {
    pendiente: 'bg-amber-900/60 text-amber-200',
    vencido: 'bg-red-900/60 text-red-200',
    aprobado: 'bg-emerald-900/60 text-emerald-200',
    rechazado: 'bg-red-900/60 text-red-200',
};

// (La lista grande de "Clases de hoy" y su modal de alumnos se retiraron: la
// asistencia se marca en /admin/asistencia. La alerta de coach vive como una línea
// compacta más abajo, para no perderla.)


/**
 * Tarjeta + su panel ANCLADO. El panel se posiciona absoluto justo debajo de
 * ESA tarjeta (no después de toda la fila), así abrir uno no empuja ni mueve
 * las demás tarjetas. El ancho se limita al viewport y el alto a 75vh con
 * scroll propio para paneles largos (Ingreso del mes, Ocupación).
 */
const TarjetaConPanel = ({ abierto, panel, children, align = 'left' }) => (
    <div className="relative">
        {children}
        {abierto && panel ? (
            <div className={`absolute top-full z-50 mt-2 max-h-[75vh] w-[min(44rem,calc(100vw-2rem))] overflow-auto rounded-lg bg-zinc-900 shadow-2xl ring-1 ring-zinc-700 ${align === 'right' ? 'right-0' : 'left-0'}`}>
                {panel}
            </div>
        ) : null}
    </div>
);

const AdminDashboard = () => {
    const navigate = useNavigate();
    const { tenant_id } = useAuth();
    // ── Datos del dashboard en la caché compartida (React Query) ──────────────
    // `solicitudes` y el conteo de registros usan las MISMAS queryKey que la pantalla
    // "Pendientes de revisión": si el admin ya pasó por allá, acá se pintan al instante
    // y no se vuelven a pedir (antes cada pantalla los pedía por su cuenta en un
    // useEffect, así que navegar entre las dos costaba 4 requests).
    const solicitudesQ = useSolicitudesPendientes();
    const registrosQ = useCountPendientesActivacion();
    // Los CUATRO contadores (solicitudes, pedidos, registros, premios) en un solo
    // request. La tarjeta usa este resumen para el total y el desglose; las listas
    // de abajo siguen con sus hooks propios (traen las filas, no sólo el número).
    const resumenQ = useResumenPendientes();
    const statsQ = useStatsDashboard(tenant_id);
    // "Alumnos nuevos de este mes": MISMA fuente que la pantalla de detalle
    // (`GET /admin/alumnos-nuevos`), así el número de la tarjeta y la lista no
    // pueden discrepar. Antes la tarjeta mostraba el KPI DIARIO del BI y el
    // detalle abría el acumulado del mes.
    const nuevosMesQ = useAlumnosNuevosMes();
    // "Nuevos del mes" (tarjeta): MISMA fuente que Kpis (/kpis/desglose/alumnos)
    // pero SIN los traspasos de migración (`excluir_migracion=true`): no son alumnos
    // nuevos del negocio. El modal de desglose usa EXACTAMENTE los mismos parámetros,
    // así tarjeta y detalle cuadran.
    const [anioNuevos, mesNuevos] = String(hoyChileStr()).split('-').map(Number);
    const desgloseNuevosMesQ = useDesgloseAlumnos({
        periodo: 'mes', year: anioNuevos, month: mesNuevos, excluir_migracion: true,
    });
    const [desgloseNuevos, setDesgloseNuevos] = useState(false);
    // "Membresías del mes": MISMA fuente que el móvil (`/admin/membresias-mes`):
    // membresías vendidas = cobros de membresía reales del mes (definición única
    // `membresias_vendidas`). Las cargas sin cobro (`cargas_sin_cobro`) van como
    // línea aparte y NO se suman.
    // "Clases de hoy": el listado y la asistencia viven en /admin/asistencia. Acá
    // quedan los contadores de la tarjeta y la alerta compacta de coach.
    const aprobarSolicitud = useAprobarSolicitud();
    const rechazarSolicitud = useRechazarSolicitud();
    // Revisión del CERTIFICADO de estudiante (migración 099): el admin lo aprueba o
    // lo rechaza desde la MISMA fila de la cola. Rechazar puede cancelar el cobro
    // automático del alumno en Mercado Pago (lo hace el backend, MP primero).
    const aprobarCertificado = useAprobarCertificado();
    const rechazarCertificado = useRechazarCertificado();
    // `{id, accion}` de la fila que está pidiendo confirmación; `null` = ninguna.
    const [certificadoConfirm, setCertificadoConfirm] = useState(null);
    const [certificadoMensaje, setCertificadoMensaje] = useState('');
    const [revisandoCertificado, setRevisandoCertificado] = useState(false);

    /** Aprueba o rechaza el certificado de la solicitud (con confirmación previa). */
    const handleRevisarCertificado = async (solicitud) => {
        const accion = certificadoConfirm?.accion;
        if (!accion) return;
        setRevisandoCertificado(true);
        setCertificadoMensaje('');
        try {
            const mutacion = accion === 'aprobar'
                ? aprobarCertificado : rechazarCertificado;
            await mutacion.mutateAsync(solicitud.id);
            setCertificadoConfirm(null);
            setCertificadoMensaje(
                accion === 'aprobar'
                    ? 'Certificado aprobado: el alumno ya puede comprar planes de estudiante.'
                    : 'Certificado rechazado. Si tenía cobro automático de estudiante, se canceló.');
        } catch (err) {
            setCertificadoMensaje(
                err.response?.data?.detail
                || 'No se pudo revisar el certificado. Intenta nuevamente.');
        } finally {
            setRevisandoCertificado(false);
        }
    };
    // ── Pendientes: cada cola con su propio error ──────────────────────────────
    // `solicitudes` = SOLICITUDES DE PLAN con comprobante (/solicitudes/pendientes)
    // `registrosQ`  = conteo de alumnos en `pendiente_activacion`
    //                 (pendientes-activacion/count). Ya NO se suma al total de
    //                 pendientes: ningún flujo deja a un alumno en ese estado y el
    //                 resumen lo manda en 0. Se conserva su carga porque sostiene el
    //                 estado de carga y el motivo de error de la tarjeta.
    // Antes la tarjeta del dashboard mostraba SOLO los registros: con 1 comprobante de
    // plan esperando revisión, el contador decía "0". Y si un endpoint fallaba, se
    // pintaba un 0 falso; ahora se muestra "s/d" + el motivo.
    // Derivados de las consultas de arriba: MISMOS nombres y MISMOS textos de error que
    // antes, así el JSX de la pantalla no cambia.
    const solicitudes = solicitudesQ.data || [];
    const stats = statsQ.data ?? null;
    const resumenAdmin = useResumenAdmin();
    const registrosError = registrosQ.error
        ? mensajeError(registrosQ.error, 'No se pudo cargar el dato') : '';
    const solicitudesError = solicitudesQ.error
        ? mensajeError(solicitudesQ.error, 'No se pudieron cargar las solicitudes de plan') : '';
    const loading = solicitudesQ.isLoading || registrosQ.isLoading || statsQ.isLoading;
    const [processingId, setProcessingId] = useState(null);
    const [msg, setMsg] = useState('');
    const [voucherModal, setVoucherModal] = useState({ open: false, solicitud_id: null, tipo: 'voucher' });
    // Voucher AUTENTICADO: la vista previa y la descarga van por el endpoint
    // protegido GET /solicitudes/{id}/voucher (con Bearer) y se materializan como
    // blob (hook `useDocumentoAutenticado` más abajo). Así no se depende de la URL
    // pública /static/uploads/... (que se sirve sin autenticación por StaticFiles).
    const [rechazoModal, setRechazoModal] = useState({ open: false, solicitud_id: null, motivo: '' });
    // Fidelización state
    const [vencimientos, setVencimientos] = useState([]);
    const [fidelizacionLoading, setFidelizacionLoading] = useState(true);
    const [fidelizacionError, setFidelizacionError] = useState({ vencimientos: '' });
    // ── "Clases de hoy" (tarjeta y alerta de coach) ────────────────────────────
    // La tarjeta cuenta el día completo y la línea de abajo avisa cuántas clases que
    // EXIGEN coach no lo tienen. El listado accionable se movió a /admin/asistencia.
    const clasesDiaQ = useClasesAsistenciaHoy();
    const clasesDia = clasesDiaQ.data || [];
    const clasesDiaLoading = clasesDiaQ.isLoading;
    const clasesDiaError = clasesDiaQ.error
        ? mensajeError(clasesDiaQ.error, 'No se pudieron cargar las clases de hoy') : '';
    // "Asistencia de hoy" = asistencias REALES registradas hoy (suma de
    // `marcados_count`, las reservas con `asistio=True`). Es el MISMO número que el
    // contador "Asistieron" de /admin/asistencia; antes sumaba `asistentes_confirmados`
    // (reservas creadas) y la tarjeta no cuadraba con la pantalla.
    const asistenciaHoy = clasesDiaQ.data
        ? clasesDia.reduce((total, c) => total + (Number(c.marcados_count) || 0), 0)
        : null;
    // Año/mes del calendario de Chile para el panel de Ocupación.
    const [anioActual, mesActual] = String(hoyChileStr()).split('-').map(Number);
    // ── Paneles anclados: UNO SOLO abierto a la vez ─────────────────────────
    // 'pagos' | 'ingreso' | 'mrr' | 'bazar' | 'membresias' | 'alumnos' | 'ocupacion' | null.
    // Abrir otro cierra el anterior (no se superponen) y un segundo clic cierra.
    const [panelActivo, setPanelActivo] = useState(null);
    const alternarPanel = (clave) => setPanelActivo(
        (actual) => (actual === clave ? null : clave));
    const cerrarPanel = () => setPanelActivo(null);
    // "Pagos diferidos": resumen para la TARJETA del inicio (cantidad, total,
    // vencidos). La lista se pide recién al abrir el panel. Con cantidad 0 la
    // tarjeta NO se dibuja (no es un $0 de "no entró plata").
    const resumenDiferidosQ = useResumenPagosDiferidos();
    const diferidos = resumenTarjeta(resumenDiferidosQ.data);
    // Fidelización — modal membresías del mes
    const [fidelizacionModal, setFidelizacionModal] = useState(null); // 'membresias'
    // Filtros del listado de membresías: un mes normal trae 263 filas y sin buscador
    // no había forma de encontrar a un alumno; las cuentas de "Prueba" tampoco son
    // ventas. Se resuelven sobre los datos que el Dashboard ya tiene (sin endpoint).
    const [busquedaMembresias, setBusquedaMembresias] = useState('');
    const [planMembresias, setPlanMembresias] = useState(FILTRO_PLAN_TODOS);
    const [ordenMembresias, setOrdenMembresias] = useState('reciente');
    const suscripcionesMes = stats?.suscripcionesMes || [];
    // La dependencia es el dato de React Query (referencia estable), no el `|| []`
    // de arriba, que crearía un arreglo nuevo en cada render.
    const planesMembresias = useMemo(() => planesDe(stats?.suscripcionesMes), [stats?.suscripcionesMes]);
    const membresiasVisibles = useMemo(() => filtrarMembresias(stats?.suscripcionesMes, {
        busqueda: busquedaMembresias, plan: planMembresias, orden: ordenMembresias,
    }), [stats?.suscripcionesMes, busquedaMembresias, planMembresias, ordenMembresias]);
    useEffect(() => {
        // Las consultas migradas a React Query (solicitudes, conteo de registros, stats,
        // clases y tarjetas del mes) se disparan solas al declarar sus hooks; acá queda
        // sólo la fidelización, que sigue con estado local. El auto-refresco de
        // "Clases de hoy" cada 45 s lo hace `refetchInterval` del hook (y NO corre con
        // la pestaña oculta).
        void cargarFidelizacion();  // fire-and-forget: la función ya pinta su propio error
        // eslint-disable-next-line react-hooks/exhaustive-deps
    }, [tenant_id]);

    // Botón "Actualizar" del dashboard: refresca TODO. Lo que vive en React Query se
    // re-pide con `refetch()` (y comparte caché con las otras pantallas); la
    // fidelización sigue con su carga local.
    const recargarDatos = () => {
        solicitudesQ.refetch();
        registrosQ.refetch();
        statsQ.refetch();
        clasesDiaQ.refetch();
        nuevosMesQ.refetch();
        resumenAdmin.recargar();
        void cargarFidelizacion();  // fire-and-forget: la función ya pinta su propio error
    };

    const cargarFidelizacion = async () => {
        // El riesgo ahora sale del snapshot de churn (`useResumenAdmin`); acá
        // sólo queda la tarjeta de vencimientos. Sin catch mudo: si falla, se
        // muestra el motivo y no un 0 falso.
        setFidelizacionLoading(true);
        try {
            const res = await api.get(`/api/v1/fidelizacion/tenant/${tenant_id}/vencimientos`);
            setVencimientos(res.data?.alumnos || []);
            setFidelizacionError((prev) => ({ ...prev, vencimientos: '' }));
        } catch (error) {
            setVencimientos([]);
            setFidelizacionError((prev) => ({
                ...prev,
                vencimientos: error?.response?.data?.detail
                    || error?.message
                    || 'No se pudo cargar el dato',
            }));
        }
        setFidelizacionLoading(false);
    };

    const handleAprobar = async (id) => {
        setProcessingId(id);
        setMsg('');
        try {
            await aprobarSolicitud.mutateAsync(id);
            setMsg(`✅ Solicitud #${id} aprobada. Tokens asignados.`);
            setTimeout(() => setMsg(''), 4000);
            // Sin `cargarSolicitudes()`: la mutación invalida las colas y React Query
            // las refresca (acá y en Pendientes). La fidelización sigue con estado local.
            void cargarFidelizacion();  // fire-and-forget: la función ya pinta su propio error
        } catch (err) {
            setMsg('❌ ' + (err.response?.data?.detail || err.message));
            setTimeout(() => setMsg(''), 4000);
        }
        setProcessingId(null);
    };

    const handleRechazar = async (id, motivo) => {
        setProcessingId(id);
        setMsg('');
        try {
            await rechazarSolicitud.mutateAsync({ id, motivo });
            setMsg(`✅ Solicitud #${id} rechazada.`);
            setTimeout(() => setMsg(''), 4000);
        } catch (err) {
            setMsg('❌ ' + (err.response?.data?.detail || err.message));
            setTimeout(() => setMsg(''), 4000);
        }
        setProcessingId(null);
    };

    // Vista previa del documento (voucher o CERTIFICADO) por su endpoint
    // AUTENTICADO: la lógica vive en el hook compartido, que además revoca el
    // object URL al cerrar el modal. La URL pública /static/uploads/... ya no se
    // usa para el certificado (ver GET /solicitudes/{id}/certificado).
    const esCertificado = voucherModal.tipo === 'certificado';
    const {
        preview: voucherPreview,
        descargando: descargandoVoucher,
        descargar: descargarDocumento,
        reintentar: reintentarVoucher,
    } = useDocumentoAutenticado({
        previewUrl: (voucherModal.open && voucherModal.solicitud_id)
            ? `/api/v1/solicitudes/${voucherModal.solicitud_id}/${esCertificado ? 'certificado' : 'voucher'}?inline=1`
            : '',
        nombreFallback: `${esCertificado ? 'certificado' : 'voucher'}_${voucherModal.solicitud_id || ''}`,
    });

    const handleDescargarDocumento = async (solicitud_id, tipo) => {
        if (!solicitud_id) return;
        const certificado = tipo === 'certificado';
        setMsg('');
        // Descarga AUTENTICADA (axios con Bearer -> blob -> URL objeto): nunca se
        // navega a la URL del backend, porque esa navegación no lleva el token.
        const res = await descargarDocumento(
            `/api/v1/solicitudes/${solicitud_id}/${certificado ? 'certificado' : 'voucher'}`);
        setMsg(res.ok
            ? (certificado ? '✅ Certificado descargado.' : '✅ Voucher descargado.')
            : '❌ ' + res.error);
        setTimeout(() => setMsg(''), 4000);
    };

    // Pendientes por revisar = los contadores del resumen que son trabajo del admin:
    // solicitudes de plan con comprobante y pedidos del Bazar sin validar. Es lo MISMO
    // que cuenta el "En revisión" del Inicio móvil: los registros de alumno
    // (`pendiente_activacion`) ya NO suman (ningún flujo deja a un alumno en ese estado
    // y el backend manda `registros: 0`). Si falló el resumen se cae al cálculo viejo
    // (las solicitudes que la pantalla ya tenía cargadas) y, si también falló, se
    // devuelve null y la tarjeta muestra "s/d" en vez de un total incompleto.
    const resumen = normalizarResumen(resumenQ.data);
    const resumenError = resumenQ.error
        ? mensajeError(resumenQ.error, 'No se pudieron contar los pendientes') : '';
    const hayResumen = !!resumenQ.data && !resumenError;
    const totalPendientes = hayResumen
        ? resumen.total
        : solicitudesError
            ? null
            : solicitudes.length;
    // Desglose de la tarjeta: las dos colas que el admin trabaja. `registros` se quitó
    // porque el backend lo manda en 0: no es un pendiente.
    const desglosePendientes = [
        { clave: 'solicitudes', label: 'solicitud de plan', plural: 'solicitudes de plan' },
        { clave: 'pedidos', label: 'pedido', plural: 'pedidos' },
    ].map(({ clave, label, plural }) => ({
        clave,
        texto: `${resumen[clave]} ${resumen[clave] === 1 ? label : plural}`,
    }));

    // "Alumnos nuevos de este mes": número y listado salen del MISMO endpoint que
    // abre la tarjeta (`/admin/alumnos-nuevos`). El SUBTÍTULO, en cambio, sale del
    // embudo de Conversión (`/kpis/mes-en-curso` vía useResumenAdmin): los alumnos
    // en prueba del mes (`alumnos_prueba` = `baseConversion`) y los que ya pagaron
    // (`alumnos_plan_comprado` = `planComprado`) son los MISMOS números de la
    // tarjeta "Conversión". Antes se derivaba del flag `convertido` de
    // /admin/alumnos-nuevos, que usa otra regla (plan comercial vigente HOY, sin
    // exigir pago ni plan Prueba).
    const nuevosMes = nuevosMesQ.data?.alumnos || [];
    const totalNuevosMes = nuevosMesQ.data?.total ?? nuevosMes.length;
    const enPruebaMes = resumenAdmin.baseConversion;
    const pagaronMes = resumenAdmin.planComprado;
    const subtituloNuevosMes = enPruebaMes === null || pagaronMes === null
        ? 'Sin datos del mes en curso'
        : `${enPruebaMes} en prueba · ${pagaronMes} ya pagaron`;

    // Clases realizadas + total del día: alimentan la línea de apoyo de "Asistencia de hoy".
    const clasesDiaRealizadas = clasesDia.filter(c => c.estado === 'realizada').length;
    const clasesDiaTotal = clasesDia.length;
    // Alerta compacta de coach: clases que EXIGEN coach y no lo tienen asignado.
    const clasesDiaSinCoach = clasesDia.filter(c => c.requiere_coach && !c.coach).length;

    if (loading) {
        return (
            <Layout>
                {/* <768px: el dashboard móvil ya tiene su propio estado de carga
                    (nunca un spinner a pantalla completa que tape los KPIs). */}
                <div className="md:hidden">
                    <InicioMobileAdmin resumenAdmin={resumenAdmin} />
                </div>
                <div className="hidden md:flex items-center justify-center h-96">
                    <div className="animate-spin rounded-full h-12 w-12 border-b-2 border-blue-900 mx-auto mb-4" />
                    <p className="text-zinc-400">Cargando...</p>
                </div>
            </Layout>
        );
    }

    return (
        <Layout>
            {/* Vista MÓVIL (<768px): resume el día y enlaza a las pantallas que ya
                existen. No se monta en ≥768px (regla de oro: el escritorio no cambia). */}
            <div className="md:hidden">
                <InicioMobileAdmin resumenAdmin={resumenAdmin} />
            </div>

            {/* Vista de ESCRITORIO (≥768px): el dashboard de siempre, sin cambios. */}
            <div className="hidden md:block space-y-6">
                <div className="flex items-center justify-between">
                    <div>
                        <h1 className="text-3xl font-bold text-zinc-100">Dashboard Administrativo</h1>
                        <p className="text-zinc-400">Panel de gestión de membresías y fidelización</p>
                    </div>
                    <button onClick={recargarDatos} className="px-4 py-2 bg-blue-600 text-white rounded-lg hover:bg-blue-700 font-bold">
                        🔄 Recargar
                    </button>
                </div>

                {msg && (
                    <div className={`p-4 rounded-lg font-bold shadow-lg transition-all ${msg.includes('✅') ? 'bg-green-100 text-green-800' : msg.includes('❌') ? 'bg-red-100 text-red-800' : 'bg-blue-500/20 text-blue-300'}`}>
                        {msg}
                    </div>
                )}

                {/* ── BLOQUES DEL MOCKUP (escritorio) ─────────────────────────
                    Hoy → Negocio del mes → Alumnos → Conversión → Ocupación.
                    Cada bloque dice su período. Los detalles operativos siguen
                    debajo como profundización. ─────────────────────────────── */}

                <section aria-labelledby="dashboard-hoy" className="space-y-3">
                    <div>
                        <h2 id="dashboard-hoy" className="text-lg font-bold text-zinc-100">Hoy</h2>
                        <p className="text-xs text-zinc-500">Operación e ingresos del día en curso</p>
                    </div>
                    {clasesDiaSinCoach > 0 && (
                        <button
                            type="button"
                            onClick={() => navigate('/admin/asistencia')}
                            data-testid="aviso-clases-sin-coach"
                            className="flex w-full items-center justify-between gap-3 rounded-lg border border-amber-500/40 bg-amber-500/10 px-4 py-2.5 text-left text-[13px] font-semibold text-amber-200 transition-colors hover:bg-amber-500/15"
                        >
                            <span>
                                {clasesDiaSinCoach} {clasesDiaSinCoach === 1 ? 'clase' : 'clases'} de hoy sin coach
                            </span>
                            <span className="shrink-0 font-bold">Revisar</span>
                        </button>
                    )}
                    <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
                        {/* "Asistencia de hoy" (lleva a /admin/asistencia) e "Ingresos del día"
                            se reparten el ancho de la fila Hoy. */}
                        <TarjetaAsistenciaHoy
                            clases={clasesDia}
                            cargando={clasesDiaLoading}
                            error={clasesDiaError}
                            marcadas={asistenciaHoy}
                            realizadas={clasesDiaRealizadas}
                            total={clasesDiaTotal}
                            onDetalle={() => navigate('/admin/asistencia')}
                        />
                        {/* "Ingresos de hoy" es la ÚNICA tarjeta del día: muestra el total
                            cobrado del día y la cantidad de cobros, y abre la lista de
                            pagos. El valor sale de "Pagos del día" (membresías + Bazar),
                            NO de la caja de `transacciones_financieras` (que se quedaba en
                            $0 cuando el webhook no escribía la transacción). "Pagos de hoy"
                            (su tarjeta hermana) se eliminó: repetía el mismo panel. */}
                        <TarjetaConPanel
                            abierto={panelActivo === 'pagos'}
                            align="right"
                            panel={(
                                <KpiDesgloseModal
                                    titulo="Ingresos del día (bruto)"
                                    subtitulo={`Día ${resumenAdmin.periodoTexto || ''}`}
                                    nota="Membresía + matrícula (transacciones) y pedidos de Bazar cobrados del día. Es BRUTO: no resta egresos. Misma fuente que Kpis."
                                    endpoint="/api/v1/kpis/desglose/ingresos"
                                    params={{ periodo: 'dia', fecha: hoyChileStr() }}
                                    columnas={COLS_INGRESOS_DIA}
                                    onCerrar={cerrarPanel}
                                />
                            )}>
                            <KpiCard
                                label="Ingresos del día (bruto)"
                                value={resumenAdmin.ingresosHoy ?? null}
                                unit="CLP"
                                icon={DollarSign}
                                color="border-emerald-500"
                                hint={resumenAdmin.cobrosHoy == null
                                    ? 'Hoy · desglose del día — Clic para ver el detalle'
                                    : `Hoy · ${resumenAdmin.cobrosHoy} ${resumenAdmin.cobrosHoy === 1 ? 'movimiento' : 'movimientos'} (membresía + matrícula + Bazar) — Clic para ver el desglose`}
                                onDetalle={() => alternarPanel('pagos')}
                                chevron
                            />
                        </TarjetaConPanel>
                        {/* "Pagos diferidos": planes cargados con "Paga después" que
                            el alumno todavía no paga. El total NO es ingreso (no se
                            suma a "Ingresos del día"): es plata que falta cobrar.
                            Se oculta con cantidad 0; el borde naranja y los vencidos
                            en rojo avisan que hay algo que revisar. */}
                        {diferidos.visible && (
                            <TarjetaConPanel
                                abierto={panelActivo === 'diferidos'}
                                align="right"
                                panel={<PanelPagosDiferidos />}>
                                <KpiCard
                                    label="Pagos diferidos"
                                    value={resumenDiferidosQ.data?.total_clp ?? null}
                                    unit="CLP"
                                    icon={Clock}
                                    color="border-orange-500"
                                    hint={(
                                        <>
                                            {`${diferidos.alumnos}`}
                                            {diferidos.textoVencidos ? (
                                                <>
                                                    {' · '}
                                                    <span
                                                        className="font-semibold text-red-400"
                                                        data-testid="diferidos-vencidos"
                                                    >
                                                        {diferidos.textoVencidos}
                                                    </span>
                                                </>
                                            ) : null}
                                            {' — Clic para revisar'}
                                        </>
                                    )}
                                    onDetalle={() => alternarPanel('diferidos')}
                                    chevron
                                />
                            </TarjetaConPanel>
                        )}
                    </div>

                </section>

                <section aria-labelledby="dashboard-negocio-mes" className="space-y-3">
                    <div>
                        <h2 id="dashboard-negocio-mes" className="text-lg font-bold text-zinc-100">Negocio del mes</h2>
                        <p className="text-xs text-zinc-500">
                            Mes en curso · parcial · comparación con el mes anterior: n/d
                            (no se compara un mes parcial contra un mes completo)
                        </p>
                    </div>
                    <div className="grid grid-cols-1 sm:grid-cols-2 xl:grid-cols-4 gap-4">
                        <TarjetaConPanel
                            abierto={panelActivo === 'ingreso'}
                            panel={(
                                <KpiDesgloseModal
                                    titulo="Ingreso neto del mes"
                                    subtitulo={resumenAdmin.periodoTexto || ''}
                                    nota="Ingresos menos egresos registrados en Finanzas durante el mes (caja neta). El detalle lista ingresos y egresos por separado. Misma fuente que Kpis."
                                    endpoint="/api/v1/kpis/desglose/ingresos"
                                    params={{ periodo: 'mes', year: resumenAdmin.periodoAnio, month: resumenAdmin.periodoMes }}
                                    columnas={COLS_INGRESOS_MES}
                                    onCerrar={cerrarPanel}
                                />
                            )}>
                            <KpiCard
                                label="Ingreso neto del mes"
                                value={resumenAdmin.ingresoMesCargando ? '…'
                                    : (resumenAdmin.ingresoMes?.total_clp ?? null)}
                                unit={resumenAdmin.ingresoMesCargando ? '' : 'CLP'}
                                icon={DollarSign}
                                color="border-amber-500"
                                hint={resumenAdmin.ingresoMesError
                                    || `Mes en curso · ${resumenAdmin.ingresoMes?.cantidad ?? 0} movimientos (ingresos − egresos) — Clic para ver el desglose`}
                                onDetalle={() => alternarPanel('ingreso')}
                                chevron
                            />
                        </TarjetaConPanel>
                        <TarjetaConPanel
                            abierto={panelActivo === 'mrr'}
                            panel={(
                                <KpiDesgloseModal
                                    titulo="MRR de hoy (mensualizado)"
                                    subtitulo={`Corte ${resumenAdmin.mrr?.fecha || resumenAdmin.hoy || hoyChileStr()}`}
                                    nota="MRR CONFIRMADO: suscripciones comerciales vigentes hoy con pago o transacción asociada. Los planes extendidos aportan su precio total dividido por los meses del período. El MRR estimado (cargas sin cobro a precio de lista) va aparte y no se suma."
                                    endpoint="/api/v1/kpis/desglose/mrr"
                                    params={{ fecha: resumenAdmin.hoy || hoyChileStr() }}
                                    columnas={COLS_MRR}
                                    onCerrar={cerrarPanel}
                                />
                            )}>
                            <KpiCard
                                label="MRR de hoy (mensualizado)"
                                value={resumenAdmin.mrrCargando ? '…'
                                    : (resumenAdmin.mrr?.total_clp ?? null)}
                                unit={resumenAdmin.mrrCargando ? '' : 'CLP'}
                                icon={Banknote}
                                color="border-emerald-500"
                                hint={resumenAdmin.mrrError
                                    || `MRR confirmado al ${resumenAdmin.mrr?.fecha || resumenAdmin.hoy || hoyChileStr()} · ${resumenAdmin.mrr?.alumnos ?? 0} planes vigentes — Clic para ver el desglose`}
                                nota={resumenAdmin.mrr
                                    ? `MRR estimado (cargas sin cobro): ${formatCLP(resumenAdmin.mrr.mrr_estimado_clp ?? 0)} · no se suma`
                                    : null}
                                onDetalle={() => alternarPanel('mrr')}
                                chevron
                            />
                        </TarjetaConPanel>
                        <TarjetaConPanel
                            abierto={panelActivo === 'bazar'}
                            align="right"
                            panel={(
                                <KpiDesgloseModal
                                    titulo="Ventas Bazar"
                                    subtitulo={resumenAdmin.periodoTexto || ''}
                                    nota="Pedidos de Bazar cobrados (validado/entregado) del mes. Misma fuente que Kpis."
                                    endpoint="/api/v1/kpis/desglose/bazar"
                                    params={{ periodo: 'mes', year: resumenAdmin.periodoAnio, month: resumenAdmin.periodoMes }}
                                    columnas={COLS_BAZAR}
                                    onCerrar={cerrarPanel}
                                />
                            )}>
                            <KpiCard
                                label="Ventas Bazar"
                                value={resumenAdmin.ventasBazarCargando ? '…'
                                    : (resumenAdmin.ventasBazar ?? null)}
                                unit={resumenAdmin.ventasBazarCargando ? '' : 'CLP'}
                                icon={ShoppingCart}
                                color="border-teal-500"
                                hint={resumenAdmin.ventasBazarError
                                    || `Mes en curso · ${resumenAdmin.ventasBazarPedidos ?? 0} pedidos cobrados — Clic para ver el desglose`}
                                onDetalle={() => alternarPanel('bazar')}
                                chevron
                            />
                        </TarjetaConPanel>
                        <TarjetaConPanel
                            abierto={panelActivo === 'membresias'}
                            align="right"
                            panel={(
                                <KpiDesgloseModal
                                    titulo="Membresías del mes"
                                    subtitulo={resumenAdmin.periodoTexto || ''}
                                    nota="Cobros de membresía del mes (transacciones reales, sin cuentas de prueba). Misma fuente que la tarjeta y el ranking."
                                    endpoint="/api/v1/kpis/desglose/ingresos-membresia"
                                    params={{ periodo: 'mes', year: anioNuevos, month: mesNuevos }}
                                    columnas={COLS_INGRESOS_MEMBRESIA}
                                    onCerrar={cerrarPanel}
                                />
                            )}>
                            <KpiCard
                                label="Membresías del mes"
                                value={resumenAdmin.membresiasMesCargando ? '…'
                                    : (resumenAdmin.membresiasMes?.total_altas ?? null)}
                                icon={Users}
                                color="border-green-500"
                                hint={resumenAdmin.membresiasMesError
                                    || 'Mes en curso · cobros de membresía reales (sin cuentas de prueba) — Clic para ver el desglose'}
                                nota={resumenAdmin.membresiasMes
                                    ? `Cargas sin cobro: ${resumenAdmin.membresiasMes.cargas_sin_cobro ?? 0}`
                                    : null}
                                onDetalle={() => alternarPanel('membresias')}
                                chevron
                            />
                        </TarjetaConPanel>
                    </div>

                </section>

                <section aria-labelledby="dashboard-alumnos" className="space-y-3">
                    <div>
                        <h2 id="dashboard-alumnos" className="text-lg font-bold text-zinc-100">Alumnos</h2>
                        <p className="text-xs text-zinc-500">Base de clientes y señales de riesgo</p>
                    </div>
                    <div className="grid grid-cols-1 sm:grid-cols-3 gap-4">
                        <TarjetaConPanel
                            abierto={panelActivo === 'alumnos'}
                            panel={(
                                <PanelAlumnosActivos
                                    resumen={resumenAdmin.alumnosActivosResumen}
                                    cargando={resumenAdmin.alumnosActivosCargando}
                                    error={resumenAdmin.alumnosActivosError}
                                    onCerrar={cerrarPanel}
                                    onVerTodo={() => navigate('/admin/alumnos?estado=activo')}
                                />
                            )}>
                            <KpiCard
                                label="Alumnos activos"
                                value={resumenAdmin.alumnosActivos}
                                icon={Users}
                                color="border-sky-500"
                                hint="Hoy · suscripciones vigentes (en vivo) — Clic para ver el resumen"
                                onDetalle={() => alternarPanel('alumnos')}
                                chevron
                            />
                        </TarjetaConPanel>
                        <KpiCard
                            label="Alumnos en riesgo"
                            value={resumenAdmin.alumnosRiesgo}
                            icon={TriangleAlert}
                            color="border-red-500"
                            hint={resumenAdmin.riesgoPendiente
                                ? 'pendiente de reentrenar'
                                : 'Hoy · crítico + alto entre los alumnos activos — Clic para ver la lista filtrada'}
                            onDetalle={() => navigate('/admin/fidelizacion?filtro=riesgo_activos')}
                        />
                        <KpiCard
                            label="Nuevos del mes"
                            value={desgloseNuevosMesQ.data ? desgloseNuevosMesQ.data.total_cuadre : null}
                            icon={UserPlus}
                            color="border-green-500"
                            hint="Mes en curso · pagaron membresía/matrícula o entraron al plan Prueba — Clic para ver el desglose"
                            nota={desgloseNuevosMesQ.data
                                ? `${desgloseNuevosMesQ.data.migrados ?? 0} migrados de BoxMagic`
                                : null}
                            onDetalle={() => setDesgloseNuevos(true)}
                            chevron
                        />
                        {desgloseNuevos && (
                            <KpiDesgloseModal
                                titulo="Alumnos nuevos"
                                subtitulo={resumenAdmin.periodoTexto || ''}
                                nota="Alumnos dados de alta en el mes que no vienen de migración BoxMagic y pagaron membresía/matrícula o entraron al plan Prueba. Los migrados se informan aparte y no se cuentan como nuevos."
                                endpoint="/api/v1/kpis/desglose/alumnos"
                                params={{ periodo: 'mes', year: anioNuevos, month: mesNuevos, excluir_migracion: true }}
                                columnas={COLS_ALUMNOS}
                                onCerrar={() => setDesgloseNuevos(false)}
                            />
                        )}
                    </div>
                </section>

                <section aria-labelledby="dashboard-conversion-mock" className="space-y-3">
                    <div>
                        <h2 id="dashboard-conversion-mock" className="text-lg font-bold text-zinc-100">Conversión</h2>
                        <p className="text-xs text-zinc-500">
                            Prueba → plan · {resumenAdmin.periodoTexto
                                ? `mes en curso: ${resumenAdmin.periodoTexto}`
                                : 'mes en curso'}
                        </p>
                    </div>
                    <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
                        <KpiCard
                            label="Conversión prueba→plan"
                            value={resumenAdmin.conversionRate}
                            unit={resumenAdmin.conversionRate === null ? '' : '%'}
                            icon={TrendingUp}
                            color="border-green-500"
                            hint={`${resumenAdmin.conversionHint}${resumenAdmin.periodoTexto
                                ? ` · ${resumenAdmin.periodoTexto}` : ''} — Clic para ver los convertidos`}
                            onDetalle={() => navigate(
                                `/admin/alumnos-convertidos?anio=${resumenAdmin.periodoAnio}&mes=${resumenAdmin.periodoMes}`)}
                            chevron
                        />
                    </div>
                </section>

                <section aria-labelledby="dashboard-ocupacion" className="space-y-3">
                    <div>
                        <h2 id="dashboard-ocupacion" className="text-lg font-bold text-zinc-100">Ocupación</h2>
                        <p className="text-xs text-zinc-500">
                            Mes en curso · asistencia real sobre cupo de las clases realizadas
                            {resumenAdmin.periodoTexto ? ` (${resumenAdmin.periodoTexto})` : ''}
                        </p>
                    </div>
                    <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
                        <TarjetaConPanel
                            abierto={panelActivo === 'ocupacion'}
                            panel={(
                                <PanelOcupacionConDatos
                                    anio={anioActual}
                                    mes={mesActual}
                                    onCerrar={cerrarPanel}
                                />
                            )}>
                            <KpiCard
                                label="Ocupación (asistencia confirmada)"
                                value={formatPorcentaje(resumenAdmin.ocupacionReal)}
                                icon={Target}
                                color="border-amber-500"
                                hint={resumenAdmin.periodoTexto
                                    ? `Mes en curso · ${resumenAdmin.periodoTexto} · ${textoOcupacion(resumenAdmin.ocupacionReal, resumenAdmin.ocupacionDetalle?.clases_con_asistencia, resumenAdmin.ocupacionDetalle?.clases)} — Clic para ver el detalle por clase`
                                    : `Mes en curso · ${textoOcupacion(resumenAdmin.ocupacionReal, resumenAdmin.ocupacionDetalle?.clases_con_asistencia, resumenAdmin.ocupacionDetalle?.clases)} — Clic para ver el detalle por clase`}
                                onDetalle={() => alternarPanel('ocupacion')}
                                chevron
                            />
                        </TarjetaConPanel>
                        <TarjetaConPanel
                            abierto={panelActivo === 'asistencia'}
                            align="right"
                            panel={(
                                <PanelAsistenciaReal
                                    valor={resumenAdmin.asistenciaReal}
                                    detalle={resumenAdmin.asistenciaDetalle}
                                    onCerrar={cerrarPanel}
                                />
                            )}>
                            <KpiCard
                                label="Asistencia real"
                                value={formatPorcentaje(resumenAdmin.asistenciaReal)}
                                icon={Activity}
                                color="border-purple-500"
                                hint={`Mes en curso${resumenAdmin.periodoTexto ? ` · ${resumenAdmin.periodoTexto}` : ''} · ${textoOcupacion(resumenAdmin.asistenciaReal, resumenAdmin.asistenciaDetalle?.clases_con_asistencia, resumenAdmin.asistenciaDetalle?.clases_realizadas)} — Clic para ver el detalle`}
                                onDetalle={() => alternarPanel('asistencia')}
                                chevron
                            />
                        </TarjetaConPanel>
                    </div>
                </section>

                <div className="pt-3 border-t border-zinc-800">
                    <h2 className="text-lg font-bold text-zinc-100">Detalle operativo</h2>
                    <p className="text-xs text-zinc-500">
                        Clases, solicitudes, pagos y prospectos del día
                    </p>
                </div>

                {/* 1. OPERATIVA INMEDIATA: lo que requiere atención HOY va primero.
                    Quedó la cola de solicitudes de plan: la asistencia se marca en su pantalla. */}
                {stats && (
                    <section aria-labelledby="dashboard-operativa" className="space-y-3">
                        <div>
                            <h2 id="dashboard-operativa" className="text-lg font-bold text-zinc-100">
                                Operativa de hoy
                            </h2>
                            <p className="text-xs text-zinc-500">
                                Solicitudes de plan que requieren atención ahora
                            </p>
                        </div>
                        <div className="grid grid-cols-1 gap-4">
                            <button onClick={() => navigate(rutaPendientes('solicitudes'))} className="bg-zinc-900 rounded-lg shadow p-5 border-l-4 border-rose-600 hover:shadow-md hover:border-rose-700 transition-all cursor-pointer text-left">
                                <p className="text-xs font-bold text-zinc-400 uppercase tracking-wide">Solicitudes Pendientes</p>
                                {totalPendientes === null ? (
                                    <p className="text-sm font-bold text-rose-400 mt-2" title={registrosError || solicitudesError || resumenError}>
                                        ⚠️ s/d (no se pudo consultar)
                                    </p>
                                ) : (
                                    <p className="text-3xl font-bold text-rose-700 mt-1">{totalPendientes}</p>
                                )}
                                {/* Desglose de la pantalla unificada: antes sólo se contaban los
                                    registros y una solicitud de plan con voucher no sumaba en
                                    ninguna parte (y los pedidos / premios no aparecían acá). */}
                                <p className="text-xs text-zinc-500 mt-1">
                                    {desglosePendientes.map((d) => d.texto).join(' · ')} — Clic para ver
                                </p>
                            </button>
                        </div>
                    </section>
                )}

                {/* SOLICITUDES PENDIENTES */}
                <div id="solicitudes-pendientes" className="bg-zinc-900 rounded-lg shadow overflow-hidden">
                    <div className="px-6 py-4 border-b border-zinc-800 flex items-center justify-between gap-3">
                        <div>
                            <h2 className="text-lg font-bold text-zinc-100">
                                📋 Solicitudes de plan pendientes {solicitudes.length > 0 && `(${solicitudes.length})`}
                            </h2>
                            <p className="text-xs text-zinc-500 mt-0.5">
                                Comprobantes de pago (voucher) esperando aprobación o rechazo
                            </p>
                        </div>
                        <button
                            onClick={() => navigate(rutaPendientes('registros'))}
                            className="shrink-0 px-3 py-2 rounded-lg bg-zinc-800 hover:bg-zinc-700 text-zinc-300 text-xs font-semibold transition-colors"
                            title="Ver los registros de alumnos nuevos pendientes en la pantalla unificada"
                        >
                            Ver registros pendientes
                        </button>
                    </div>
                    {solicitudesError ? (
                        <div className="p-8 text-center">
                            <p className="text-red-400 text-sm">⚠️ {solicitudesError}</p>
                            <button
                                onClick={() => solicitudesQ.refetch()}
                                className="mt-3 px-4 py-2 rounded-lg bg-zinc-800 hover:bg-zinc-700 text-zinc-300 text-sm transition-colors"
                            >
                                Reintentar
                            </button>
                        </div>
                    ) : solicitudes.length === 0 ? (
                        <div className="p-8 text-center text-zinc-400">
                            No hay solicitudes de plan esperando revisión
                            <span className="block text-xs text-zinc-500 mt-1">
                                Aparecen acá cuando un alumno sube el comprobante de un plan desde su panel.
                            </span>
                        </div>
                    ) : (
                        <div className="overflow-x-auto">
                            {certificadoMensaje && (
                                <p className="px-6 py-2 text-xs font-semibold text-amber-200"
                                    data-testid="mensaje-certificado">
                                    {certificadoMensaje}
                                </p>
                            )}
                            <table className="w-full">
                                <thead className="bg-amber-800 text-white">
                                    <tr>
                                        <th className="px-6 py-3 text-left text-sm font-medium">Alumno</th>
                                        <th className="px-6 py-3 text-left text-sm font-medium">Plan</th>
                                        <th className="px-6 py-3 text-left text-sm font-medium">Precio</th>
                                        <th className="px-6 py-3 text-left text-sm font-medium">Voucher</th>
                                        <th className="px-6 py-3 text-left text-sm font-medium">Certificado</th>
                                        <th className="px-6 py-3 text-left text-sm font-medium">Fecha</th>
                                        <th className="px-6 py-3 text-left text-sm font-medium">Acciones</th>
                                    </tr>
                                </thead>
                                <tbody className="divide-y divide-zinc-800">
                                    {solicitudes.map((s, idx) => (
                                        <tr key={s.id} className={idx % 2 === 0 ? 'bg-zinc-900' : 'bg-zinc-800/50'}>
                                            <td className="px-6 py-4">
                                                <p className="text-sm font-bold text-zinc-100">{s.alumno_nombre}</p>
                                                <p className="text-xs text-zinc-400">{s.alumno_email}</p>
                                            </td>
                                            <td className="px-6 py-4 text-sm text-zinc-100">{s.plan_nombre}</td>
                                            <td className="px-6 py-4 text-sm font-bold text-green-700">
                                                ${(s.precio_final ?? s.plan_precio ?? 0).toLocaleString('es-CL')}
                                                {/* F2: si la solicitud trae un beneficio, se dice el % y el
                                                    precio de lista (lo que el alumno va a pagar es el final). */}
                                                {s.descuento_pct != null && (
                                                    <span className="block text-[11px] font-medium text-amber-600"
                                                        data-testid={`beneficio-aplicado-${s.id}`}>
                                                        Beneficio aplicado: −{s.descuento_pct} %
                                                        <span className="ml-1 text-zinc-500 line-through">
                                                            ${(s.plan_precio || 0).toLocaleString('es-CL')}
                                                        </span>
                                                    </span>
                                                )}
                                            </td>
                                            <td className="px-6 py-4">
                                                {s.voucher_url ? (
                                                    <button onClick={() => setVoucherModal({ open: true, solicitud_id: s.id, tipo: 'voucher' })}
                                                        className="text-blue-400 underline text-xs hover:text-blue-300">
                                                        📎 Ver Voucher
                                                    </button>
                                                ) : (
                                                    <span className="text-zinc-500 text-xs">Sin voucher</span>
                                                )}
                                            </td>
                                            <td className="px-6 py-4">
                                                {s.certificado_estudiante_url ? (
                                                    <div className="space-y-1">
                                                        <button onClick={() => setVoucherModal({ open: true, solicitud_id: s.id, tipo: 'certificado' })}
                                                            className="text-amber-600 underline text-xs hover:text-amber-800">
                                                            🎓 Ver Certificado
                                                        </button>
                                                        <span data-testid={`certificado-estado-${s.id}`}
                                                            className={`block w-fit rounded-full px-2 py-0.5 text-[10px] font-bold uppercase ${COLOR_CERTIFICADO[s.certificado_estado_visible] || 'bg-zinc-800 text-zinc-300'}`}>
                                                            {TEXTO_CERTIFICADO[s.certificado_estado_visible] || 'Sin revisar'}
                                                        </span>
                                                        {s.puede_revisar_certificado && (
                                                            certificadoConfirm?.id === s.id ? (
                                                                <div className="mt-1 space-y-1" data-testid={`confirmar-certificado-${s.id}`}>
                                                                    <p className="text-[11px] font-semibold text-zinc-300">
                                                                        ¿Seguro? {certificadoConfirm.accion === 'aprobar'
                                                                            ? 'Habilitarás comprar planes de estudiante.'
                                                                            : 'Se cancelará su cobro automático de estudiante si lo tiene.'}
                                                                    </p>
                                                                    <div className="flex gap-1">
                                                                        <button onClick={() => handleRevisarCertificado(s)}
                                                                            disabled={revisandoCertificado}
                                                                            data-testid={`si-revisar-certificado-${s.id}`}
                                                                            className="px-2 py-1 rounded bg-zinc-100 text-[10px] font-bold text-zinc-900 hover:bg-white disabled:opacity-50">
                                                                            {revisandoCertificado
                                                                                ? '...'
                                                                                : (certificadoConfirm.accion === 'aprobar' ? 'Sí, aprobar' : 'Sí, rechazar')}
                                                                        </button>
                                                                        <button onClick={() => setCertificadoConfirm(null)}
                                                                            disabled={revisandoCertificado}
                                                                            data-testid={`no-revisar-certificado-${s.id}`}
                                                                            className="px-2 py-1 rounded border border-zinc-700 text-[10px] font-bold text-zinc-300 hover:bg-zinc-800">
                                                                            No
                                                                        </button>
                                                                    </div>
                                                                </div>
                                                            ) : (
                                                                <div className="flex flex-wrap gap-1">
                                                                    <button onClick={() => { setCertificadoMensaje(''); setCertificadoConfirm({ id: s.id, accion: 'aprobar' }); }}
                                                                        data-testid={`aprobar-certificado-${s.id}`}
                                                                        className="px-2 py-1 bg-emerald-600 text-white rounded text-[10px] font-bold hover:bg-emerald-700">
                                                                        Aprobar certificado
                                                                    </button>
                                                                    <button onClick={() => { setCertificadoMensaje(''); setCertificadoConfirm({ id: s.id, accion: 'rechazar' }); }}
                                                                        data-testid={`rechazar-certificado-${s.id}`}
                                                                        className="px-2 py-1 bg-red-600 text-white rounded text-[10px] font-bold hover:bg-red-700">
                                                                        Rechazar certificado
                                                                    </button>
                                                                </div>
                                                            )
                                                        )}
                                                    </div>
                                                ) : (
                                                    <span className="text-zinc-500 text-xs">—</span>
                                                )}
                                            </td>
                                            <td className="px-6 py-4 text-sm text-zinc-400">
                                                {s.created_at ? new Date(s.created_at).toLocaleDateString('es-CL') : '-'}
                                            </td>
                                            <td className="px-6 py-4">
                                                <div className="flex gap-2">
                                                    <button onClick={() => handleAprobar(s.id)}
                                                        disabled={processingId === s.id}
                                                        className="px-3 py-1.5 bg-green-600 text-white rounded-lg text-xs font-bold hover:bg-green-700 disabled:opacity-50">
                                                        {processingId === s.id ? '...' : '✅ Aprobar'}
                                                    </button>
                                                    <button onClick={() => setRechazoModal({ open: true, solicitud_id: s.id, motivo: '' })}
                                                        disabled={processingId === s.id}
                                                        className="px-3 py-1.5 bg-red-600 text-white rounded-lg text-xs font-bold hover:bg-red-700 disabled:opacity-50">
                                                        {processingId === s.id ? '...' : '❌ Rechazar'}
                                                    </button>
                                                </div>
                                            </td>
                                        </tr>
                                    ))}
                                </tbody>
                            </table>
                        </div>
                    )}
                </div>

                {/* 1b. El detalle de PAGOS DEL DÍA se movió arriba: se ancla a la tarjeta
                    "Ingresos de hoy" y se despliega allí (bloque 9), para no duplicar
                    la sección ni obligar a bajar hasta el final. */}

                {/* 2. FINANCIERA Y DE NEGOCIO */}
                {stats && (
                    <section aria-labelledby="dashboard-negocio" className="space-y-3">
                        <div>
                            <h2 id="dashboard-negocio" className="text-lg font-bold text-zinc-100">
                                Finanzas y negocio
                            </h2>
                            <p className="text-xs text-zinc-500">
                                Alumnos, membresías e ingresos del mes
                            </p>
                        </div>
                        <div className="grid grid-cols-1 sm:grid-cols-2 xl:grid-cols-4 gap-4">
                            <button onClick={() => navigate('/admin/alumnos?estado=activo')} className="bg-zinc-900 rounded-lg shadow p-5 border-l-4 border-blue-600 hover:shadow-md hover:border-blue-700 transition-all cursor-pointer text-left">
                                <p className="text-xs font-bold text-zinc-400 uppercase tracking-wide">Alumnos Activos</p>
                                <p className="text-3xl font-bold text-blue-400 mt-1">{resumenAdmin.alumnosActivos ?? 'n/d'}</p>
                                <p className="text-xs text-zinc-500 mt-1">Hoy · suscripciones vigentes (en vivo) — Clic para ver el padrón activo</p>
                            </button>
                            <button onClick={() => setFidelizacionModal('membresias')} className="bg-zinc-900 rounded-lg shadow p-5 border-l-4 border-green-600 hover:shadow-md hover:border-green-700 transition-all cursor-pointer text-left">
                                <p className="text-xs font-bold text-zinc-400 uppercase tracking-wide">Membresías Mensuales</p>
                                <p className="text-3xl font-bold text-green-700 mt-1">{stats.totalSuscripcionesMes || 0}</p>
                                <p className="text-xs text-zinc-500 mt-1">Membresías vendidas este mes (cobros reales) — Clic para ver detalle</p>
                                <p className="text-xs text-zinc-500 mt-0.5" data-testid="dashboard-cargas-sin-cobro">
                                    Cargas sin cobro: {stats.cargasSinCobro ?? 0}
                                </p>
                            </button>
                            <div className="bg-zinc-900 rounded-lg shadow p-5 border-l-4 border-amber-600">
                                <p className="text-xs font-bold text-zinc-400 uppercase tracking-wide">Ingreso neto del mes</p>
                                <p className="text-3xl font-bold text-amber-700 mt-1">
                                    ${(resumenAdmin.ingresoMes?.total_clp || 0).toLocaleString('es-CL')}
                                </p>
                                <p className="text-xs text-zinc-500 mt-1">Mes en curso · ingresos − egresos (transacciones)</p>
                                <p className="text-xs font-bold text-zinc-500 mt-1"
                                    title="El mes en curso no se compara contra un mes completo: no es el mismo tramo.">
                                    comparación: n/d
                                </p>
                            </div>
                            {/* Ventas del Bazar del mes: campo propio de /reportes/ (`ventasBazar`).
                                Es BRUTA y no recurrente: no está dentro de "Ingreso Mensual" (neto de
                                transacciones) ni del MRR.
                                La tarjeta abre PEDIDOS (/admin/pedidos), que es la venta REAL pedido a
                                pedido (comprobante, estado y total). Antes iba a
                                `/admin/reportes?seccion=bazar`, que sólo hacía scroll hasta este mismo
                                número en el informe de métricas: un clic para volver a leer la tarjeta. */}
                            <button onClick={() => navigate('/admin/pedidos')} className="bg-zinc-900 rounded-lg shadow p-5 border-l-4 border-teal-600 hover:shadow-md hover:border-teal-700 transition-all cursor-pointer text-left">
                                <p className="text-xs font-bold text-zinc-400 uppercase tracking-wide">Ventas Bazar (mes)</p>
                                <p className="text-3xl font-bold text-teal-600 mt-1">
                                    ${(resumenAdmin.ventasBazar || 0).toLocaleString('es-CL')}
                                </p>
                                <p className="text-xs text-zinc-500 mt-1">
                                    {resumenAdmin.ventasBazarPedidos || 0} pedido{(resumenAdmin.ventasBazarPedidos || 0) === 1 ? '' : 's'} cobrado{(resumenAdmin.ventasBazarPedidos || 0) === 1 ? '' : 's'} del mes
                                    {' · comparación: n/d (mes parcial)'}
                                </p>
                            </button>
                        </div>
                    </section>
                )}

                {/* 3. RETENCIÓN Y FIDELIZACIÓN: alertas tempranas, después de la
                    operativa y de los números de negocio. */}
                <section aria-labelledby="dashboard-retencion" className="space-y-3">
                    <div>
                        <h2 id="dashboard-retencion" className="text-lg font-bold text-zinc-100">
                            Retención y fidelización
                        </h2>
                        <p className="text-xs text-zinc-500">
                            Alertas tempranas para intervenir antes de perder al alumno
                        </p>
                    </div>
                    {/* El fallo se avisa ARRIBA y con Reintentar: las tarjetas ya muestran su
                    motivo en vez de un 0 falso, pero sin botón el admin tenía que
                    recargar la página entera para volver a intentar. */}
                {!fidelizacionLoading && (
                    <AvisoCarga
                        secciones={[
                            fidelizacionError.vencimientos && 'vencimientos inminentes',
                        ].filter(Boolean)}
                        variante="oscura"
                        testid="aviso-fidelizacion"
                        onReintentar={cargarFidelizacion}
                    />
                )}
                {!fidelizacionLoading && (
                    <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
                        {/* Tarjeta Alumnos en Riesgo */}
                        <button onClick={() => navigate('/admin/fidelizacion?filtro=riesgo_activos')} className="bg-zinc-900 rounded-lg shadow p-5 border-l-4 border-red-600 hover:shadow-md hover:border-red-700 transition-all cursor-pointer text-left">
                            <div className="flex items-center justify-between">
                                <div>
                                    <p className="text-xs font-bold text-zinc-400 uppercase tracking-wide">Alumnos en riesgo</p>
                                    <p className="text-3xl font-bold text-red-700 mt-1">
                                        {resumenAdmin.alumnosRiesgo ?? 'n/d'}
                                    </p>
                                    <p className="text-xs text-zinc-500 mt-1">
                                        {resumenAdmin.riesgoPendiente
                                            ? 'pendiente de reentrenar — Clic para ir a Fidelización'
                                            : 'Hoy · crítico + alto entre los activos — Clic para ir a Fidelización'}
                                    </p>
                                </div>
                                <span className="text-4xl">⚠️</span>
                            </div>
                        </button>
                        {/* Tarjeta Vencimientos Inminentes */}
                        <button onClick={() => navigate('/admin/fidelizacion?filtro=plan_urgente')} className="bg-zinc-900 rounded-lg shadow p-5 border-l-4 border-orange-600 hover:shadow-md hover:border-orange-700 transition-all cursor-pointer text-left">
                            <div className="flex items-center justify-between">
                                <div>
                                    <p className="text-xs font-bold text-zinc-400 uppercase tracking-wide">Vencimientos Inminentes</p>
                                    {fidelizacionError.vencimientos ? (
                                        <p className="text-sm font-bold text-orange-400 mt-2">⚠️ {fidelizacionError.vencimientos}</p>
                                    ) : (
                                        <p className="text-3xl font-bold text-orange-700 mt-1">{vencimientos.length}</p>
                                    )}
                                    <p className="text-xs text-zinc-500 mt-1">Próximos 7 días — Clic para ir a Fidelización</p>
                                </div>
                                <span className="text-4xl">⏰</span>
                            </div>
                        </button>
                    </div>
                )}
                </section>

                {/* 4. CONVERSIÓN Y PROSPECTOS: el embudo de prueba a plan pagado
                    queda al final, como seguimiento y no como operativa del día. */}
                <section aria-labelledby="dashboard-conversion" className="space-y-3">
                    <div>
                        <h2 id="dashboard-conversion" className="text-lg font-bold text-zinc-100">
                            Conversión y prospectos
                        </h2>
                        <p className="text-xs text-zinc-500">
                            Alumnos de prueba del día y su paso a un plan pagado
                        </p>
                    </div>
                    {/* Tarjeta "Alumnos de Prueba Hoy" (solo panel admin) */}
                    <AdminTarjetaAlumnosPrueba />

                    {/* TARJETAS: "Alumnos nuevos de este mes" (endpoint operativo, mismo
                        número que el detalle) y "Convertidos" (BI mensual). La primera
                        abre la pantalla con los DOS listados (en prueba + altas del mes);
                        antes mandaba a /admin/kpis, que no era lo que el admin esperaba. */}
                    <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
                        <button onClick={() => navigate('/admin/alumnos-prueba')} className="bg-zinc-900 rounded-lg shadow p-5 border-l-4 border-emerald-600 hover:shadow-md hover:border-emerald-700 transition-all cursor-pointer text-left">
                            <div className="flex items-center justify-between">
                                <div>
                                    <p className="text-xs font-bold text-zinc-400 uppercase tracking-wide">Alumnos nuevos de este mes</p>
                                    {nuevosMesQ.isPending ? (
                                        <p className="text-3xl font-bold text-zinc-600 mt-1">…</p>
                                    ) : nuevosMesQ.isError ? (
                                        <p className="text-sm font-bold text-amber-400 mt-2" title={mensajeError(nuevosMesQ.error, 'No se pudieron cargar las altas del mes')}>
                                            ⚠️ s/d
                                        </p>
                                    ) : (
                                        <p className="text-3xl font-bold text-emerald-600 mt-1">{totalNuevosMes}</p>
                                    )}
                                    <p className="text-xs text-zinc-500 mt-1">
                                        {nuevosMesQ.isPending
                                            ? 'Consultando las altas del mes…'
                                            : nuevosMesQ.isError
                                                ? 'No se pudieron cargar las altas del mes'
                                                : subtituloNuevosMes}
                                        {!nuevosMesQ.isError && ' — Clic para ver el detalle'}
                                    </p>
                                    {!nuevosMesQ.isPending && !nuevosMesQ.isError && (
                                        <p className="text-xs text-zinc-500 mt-0.5"
                                            data-testid="dashboard-migrados-mes">
                                            {nuevosMesQ.data?.migrados ?? 0} migrados de BoxMagic
                                        </p>
                                    )}
                                </div>
                                <span className="text-4xl">👤</span>
                            </div>
                        </button>
                        <button
                            onClick={() => navigate(
                                `/admin/alumnos-convertidos?anio=${resumenAdmin.periodoAnio}&mes=${resumenAdmin.periodoMes}`)}
                            className="bg-zinc-900 rounded-lg shadow p-5 border-l-4 border-teal-600 hover:shadow-md hover:border-teal-700 transition-all cursor-pointer text-left"
                        >
                            <div className="flex items-center justify-between">
                                <div>
                                    <p className="text-xs font-bold text-zinc-400 uppercase tracking-wide">Convertidos</p>
                                    {resumenAdmin.cargando ? (
                                        <p className="text-3xl font-bold text-zinc-600 mt-1">…</p>
                                    ) : resumenAdmin.planComprado === null ? (
                                        <p className="text-sm font-bold text-amber-400 mt-2">s/d</p>
                                    ) : (
                                        <p className="text-3xl font-bold text-teal-600 mt-1">{resumenAdmin.planComprado}</p>
                                    )}
                                    <p className="text-xs text-zinc-500 mt-1">
                                        {resumenAdmin.cargando
                                            ? 'Consultando el mes en curso…'
                                            : resumenAdmin.errores.mensual
                                                ? `⚠️ ${resumenAdmin.errores.mensual}`
                                                // MISMO período que la tarjeta "Conversión": mes en
                                                // curso. Ya no se mezcla un mes cerrado del BI.
                                                : `Compraron plan${resumenAdmin.periodoTexto ? ` (${resumenAdmin.periodoTexto})` : ''} · mes en curso`}
                                        {!resumenAdmin.errores.mensual && ' — Clic para ver el detalle'}
                                    </p>
                                </div>
                                <span className="text-4xl">🚀</span>
                            </div>
                        </button>
                    </div>
                </section>

            </div>

            {/* MODAL VOUCHER / CERTIFICADO */}
            {voucherModal.open && (
                <div className="fixed inset-0 bg-black/60 flex items-center justify-center z-50 p-4"
                    onClick={() => setVoucherModal({ open: false, solicitud_id: null, tipo: 'voucher' })}>
                    <div className="bg-zinc-900 rounded-xl max-w-2xl max-h-[90vh] overflow-auto shadow-2xl"
                        onClick={e => e.stopPropagation()}>
                        <div className="p-4 border-b flex justify-between items-center">
                            <h3 className="font-bold text-zinc-100">
                                {voucherModal.tipo === 'certificado' ? '🎓 Certificado de Estudiante' : '📎 Voucher de Pago'}
                            </h3>
                            <button onClick={() => setVoucherModal({ open: false, solicitud_id: null, tipo: 'voucher' })}
                                className="text-zinc-400 hover:text-zinc-300 text-xl font-bold">✕</button>
                        </div>
                        <div className="p-4 min-h-[12rem] flex items-center justify-center">
                            {voucherPreview.loading ? (
                                <div className="animate-spin rounded-full h-8 w-8 border-b-2 border-orange-500" />
                            ) : voucherPreview.error ? (
                                <div className="text-center py-6 space-y-3">
                                    <p className="text-red-400 text-sm">{voucherPreview.error}</p>
                                    <button type="button" onClick={reintentarVoucher}
                                        className="px-4 py-2 bg-zinc-700 text-zinc-100 rounded-lg hover:bg-zinc-600 text-sm font-bold">
                                        Reintentar
                                    </button>
                                </div>
                            ) : voucherPreview.blobUrl ? (
                                voucherPreview.mime.includes('pdf') ? (
                                    <iframe src={voucherPreview.blobUrl} className="w-full h-96" title="Documento PDF" />
                                ) : (
                                    <img src={voucherPreview.blobUrl} alt="Documento" className="w-full rounded-lg" />
                                )
                            ) : (
                                <p className="text-center text-zinc-500 text-sm py-6">Sin previsualización disponible</p>
                            )}
                        </div>
                        <div className="p-4 border-t flex justify-end gap-2">
                            <button onClick={() => handleDescargarDocumento(voucherModal.solicitud_id, voucherModal.tipo)}
                                disabled={descargandoVoucher}
                                className="px-4 py-2 bg-green-600 text-white rounded-lg hover:bg-green-700 text-sm font-bold disabled:opacity-50 disabled:cursor-not-allowed">
                                {descargandoVoucher ? 'Descargando...' : '📥 Descargar'}
                            </button>
                        </div>
                    </div>
                </div>
            )}

            {/* MODAL MEMBRESÍAS DEL MES
                Tres capas para que el scroll no sea del modal entero: la tarjeta fija el
                ancho y el alto, la cabecera no se mueve y SÓLO la lista scrollea. Antes
                `overflow-auto` estaba en el panel, así que la barra nativa quedaba pegada
                al borde y arrastraba el título al bajar. */}
            {fidelizacionModal === 'membresias' && (
                <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 p-3 sm:p-6"
                    onClick={() => setFidelizacionModal(null)}
                    role="presentation">
                    <div
                        role="dialog"
                        aria-modal="true"
                        aria-labelledby="membresias-mes-titulo"
                        className="flex max-h-[85dvh] w-full max-w-3xl flex-col overflow-hidden rounded-xl border border-zinc-700 bg-zinc-900 shadow-2xl"
                        onClick={e => e.stopPropagation()}
                    >
                        <div className="flex shrink-0 items-start justify-between gap-4 border-b border-zinc-700 px-5 py-4">
                            <div>
                                <h3 id="membresias-mes-titulo" className="font-bold text-zinc-100">
                                    📦 Membresías del Mes
                                </h3>
                                <p className="mt-0.5 text-xs text-zinc-500">
                                    {suscripcionesMes.length} suscripción
                                    {suscripcionesMes.length === 1 ? '' : 'es'}
                                    {' '}iniciada{suscripcionesMes.length === 1 ? '' : 's'}
                                    {' '}este mes
                                    {membresiasVisibles.length !== suscripcionesMes.length
                                        && ` · ${membresiasVisibles.length} con los filtros`}
                                    {' '}· Alumno, plan y fecha de inicio
                                </p>
                            </div>
                            <button type="button" onClick={() => setFidelizacionModal(null)}
                                aria-label="Cerrar membresías del mes"
                                className="shrink-0 rounded-lg px-1.5 text-xl font-bold text-zinc-400 hover:bg-zinc-800 hover:text-zinc-200">
                                ✕
                            </button>
                        </div>
                        {/* FILTROS del listado: el mes trae cientos de filas. Buscador por
                            alumno, select de plan (con "Sin pruebas", que es lo que
                            interesa para vender) y orden por fecha. Todo en el cliente
                            sobre lo que ya vino en /admin/dashboard. */}
                        <div className="flex flex-col gap-2 border-b border-zinc-800 px-3 py-2.5 sm:flex-row sm:items-center sm:px-4">
                            <input
                                type="search"
                                value={busquedaMembresias}
                                onChange={(e) => setBusquedaMembresias(e.target.value)}
                                placeholder="Buscar alumno…"
                                aria-label="Buscar alumno en las membresías del mes"
                                className="min-w-0 flex-1 rounded-lg border border-zinc-700 bg-zinc-950 px-3 py-1.5 text-sm text-zinc-100 placeholder:text-zinc-500 focus:border-orange-500 focus:outline-none"
                            />
                            <div className="flex items-center gap-2">
                                <select
                                    value={planMembresias}
                                    onChange={(e) => setPlanMembresias(e.target.value)}
                                    aria-label="Filtrar por tipo de plan"
                                    className="min-w-0 flex-1 rounded-lg border border-zinc-700 bg-zinc-950 px-2 py-1.5 text-sm text-zinc-100 focus:border-orange-500 focus:outline-none sm:flex-none"
                                >
                                    <option value={FILTRO_PLAN_TODOS}>Todos los planes</option>
                                    <option value={FILTRO_PLAN_SIN_PRUEBA}>Sin pruebas</option>
                                    {planesMembresias.map((nombre) => (
                                        <option key={nombre} value={nombre}>{nombre}</option>
                                    ))}
                                </select>
                                <button
                                    type="button"
                                    onClick={() => setOrdenMembresias((o) => (o === 'reciente' ? 'antigua' : 'reciente'))}
                                    title={ordenMembresias === 'reciente'
                                        ? 'Ordenado por fecha: más reciente primero (clic para invertir)'
                                        : 'Ordenado por fecha: más antigua primero (clic para invertir)'}
                                    className="shrink-0 rounded-lg border border-zinc-700 bg-zinc-900 px-2.5 py-1.5 text-xs font-semibold text-zinc-300 hover:bg-zinc-800 hover:text-zinc-100"
                                >
                                    {ordenMembresias === 'reciente' ? '↓ Fecha' : '↑ Fecha'}
                                </button>
                            </div>
                        </div>
                        <div className="flex min-h-0 flex-1 flex-col px-3 py-3 sm:px-4 sm:py-4">
                            {/* Contenedor con scroll PROPIO (alto acotado por el flex y
                                barra separada del borde). La tabla tiene mínimo de 34rem:
                                en un teléfono scrollea en horizontal DENTRO de la tarjeta,
                                nunca desborda el modal. */}
                            <div className="min-h-0 w-full min-w-0 flex-1 overflow-auto rounded-lg border border-zinc-800 bg-zinc-950/40 [scrollbar-gutter:stable]">
                                {suscripcionesMes.length === 0 ? (
                                    <p className="px-5 py-10 text-center text-zinc-500">
                                        No hay membresías vendidas este mes
                                    </p>
                                ) : membresiasVisibles.length === 0 ? (
                                    <div className="px-5 py-10 text-center text-zinc-500">
                                        <p>Ninguna membresía coincide con los filtros.</p>
                                        <button
                                            type="button"
                                            onClick={() => { setBusquedaMembresias(''); setPlanMembresias(FILTRO_PLAN_TODOS); }}
                                            className="mt-3 rounded-lg border border-zinc-700 bg-zinc-900 px-3 py-1.5 text-xs font-semibold text-zinc-300 hover:bg-zinc-800 hover:text-zinc-100"
                                        >
                                            Limpiar filtros
                                        </button>
                                    </div>
                                ) : (
                                    <table className="w-full min-w-[34rem] table-fixed text-sm">
                                        <thead className="sticky top-0 z-10 bg-zinc-800">
                                            <tr>
                                                <th className="w-[46%] px-3 py-2.5 text-left text-xs font-bold uppercase text-zinc-300 sm:px-4">Alumno</th>
                                                <th className="w-[32%] px-3 py-2.5 text-left text-xs font-bold uppercase text-zinc-300 sm:px-4">Plan</th>
                                                <th className="w-[22%] px-3 py-2.5 text-left text-xs font-bold uppercase text-zinc-300 sm:px-4">Fecha</th>
                                            </tr>
                                        </thead>
                                        <tbody className="divide-y divide-zinc-800">
                                            {membresiasVisibles.map((s, idx) => (
                                                // El endpoint no manda id de suscripción: la fila no
                                                // se reordena entre renders (sale estable del filtro),
                                                // así que `idx` sirve de key.
                                                <tr key={idx} className="hover:bg-zinc-900/60">
                                                    <td className="break-words px-3 py-3 font-medium text-zinc-100 sm:px-4">{s.alumno_nombre}</td>
                                                    <td className="break-words px-3 py-3 text-green-400 sm:px-4">{s.plan_nombre}</td>
                                                    <td className="whitespace-nowrap px-3 py-3 tabular-nums text-zinc-400 sm:px-4">{s.fecha_inicio || '-'}</td>
                                                </tr>
                                            ))}
                                        </tbody>
                                    </table>
                                )}
                            </div>
                        </div>
                    </div>
                </div>
            )}

            {/* MODAL RECHAZO */}
            {rechazoModal.open && (
                <div className="fixed inset-0 bg-black/60 flex items-center justify-center z-50 p-4"
                    onClick={() => setRechazoModal({ open: false, solicitud_id: null, motivo: '' })}>
                    <div className="bg-zinc-900 rounded-xl max-w-md w-full shadow-2xl"
                        onClick={e => e.stopPropagation()}>
                        <div className="p-4 border-b flex justify-between items-center">
                            <h3 className="font-bold text-zinc-100">❌ Rechazar Solicitud</h3>
                            <button onClick={() => setRechazoModal({ open: false, solicitud_id: null, motivo: '' })}
                                className="text-zinc-400 hover:text-zinc-300 text-xl font-bold">✕</button>
                        </div>
                        <div className="p-4 space-y-4">
                            <p className="text-sm text-zinc-400">Indica el motivo del rechazo:</p>
                            <textarea
                                value={rechazoModal.motivo}
                                onChange={e => setRechazoModal(prev => ({ ...prev, motivo: e.target.value }))}
                                placeholder="Voucher inválido, datos incorrectos, etc."
                                className="w-full p-3 border rounded-lg text-sm"
                                rows={3}
                            />
                            <div className="flex gap-2 justify-end">
                                <button onClick={() => setRechazoModal({ open: false, solicitud_id: null, motivo: '' })}
                                    className="px-4 py-2 bg-zinc-700 text-zinc-300 rounded-lg hover:bg-zinc-600 text-sm font-bold">
                                    Cancelar
                                </button>
                                <button onClick={() => {
                                    if (rechazoModal.motivo.trim()) {
                                        void handleRechazar(rechazoModal.solicitud_id, rechazoModal.motivo.trim());  // fire-and-forget: el catch lo pinta en `msg`
                                        setRechazoModal({ open: false, solicitud_id: null, motivo: '' });
                                    }
                                }}
                                    disabled={!rechazoModal.motivo.trim()}
                                    className="px-4 py-2 bg-red-600 text-white rounded-lg hover:bg-red-700 text-sm font-bold disabled:opacity-50">
                                    Rechazar
                                </button>
                            </div>
                        </div>
                    </div>
                </div>
            )}

        </Layout>
    );
};

export default AdminDashboard;
