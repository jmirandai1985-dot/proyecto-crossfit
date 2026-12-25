import React, { useLayoutEffect, useRef, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import {
    Activity, Banknote, Clock, DollarSign, ShoppingCart,
    Target, TrendingUp, UserPlus, Users,
} from 'lucide-react';
import Layout from '../../components/Layout';
import { useAuth } from '../../context/AuthContext';
// Dashboard MÓVIL (<768px) del admin: réplica del mockup admin-mobile-mockup.html
// conectada a datos reales. Conviven por CSS (`md:hidden` / `hidden md:block`), igual
// que el Inicio del alumno: en ≥768px esta pantalla queda EXACTAMENTE como hoy.
import InicioMobileAdmin from './InicioMobileAdmin';
import { hoyChileStr } from '../../utils/fecha';
import AdminTarjetaAlumnosPrueba from '../../components/AdminTarjetaAlumnosPrueba';
// La tarjeta "Ingresos del día (bruto)" abre el desglose de /kpis/desglose/* (KpiDesgloseModal).
// Paneles de las tarjetas de NEGOCIO y de OCUPACIÓN: se abren anclados a su
// tarjeta (TarjetaConPanel), no debajo de la fila. Los datos los trae `useResumenAdmin`.
import {
    PanelAlumnosActivos,
    PanelOcupacionConDatos,
} from '../../components/dashboard/PanelesNegocio';
import { PanelAsistenciaReal } from '../../components/dashboard/PanelAsistenciaReal';
// "Pagos diferidos": la tarjeta de "Plata del mes" y la fila de "Requiere atención"
// abren ESTE panel con la lista de deudas abiertas. Es el mismo componente que usa
// el inicio móvil.
// `resumenTarjeta` decide los textos ("3 alumnos" / "1 vencido") y cuándo NO se
// dibuja la tarjeta (cantidad 0): lógica pura, probada en node.
import PanelPagosDiferidos from '../../components/dashboard/PanelPagosDiferidos';
// "N clases de hoy sin coach": el aviso abre ESTE panel (hoja inferior en celular / modal
// centrado en escritorio) con esas clases y los coaches LIBRES a su hora. Usa la MISMA
// regla del contador (`sinCoachPorCubrir`) y el MISMO PUT parcial de Asistencia.
import PanelClasesSinCoach from '../../components/dashboard/PanelClasesSinCoach';
import { sinCoachPorCubrir } from '../../utils/asistenciaDia';
import { resumenTarjeta } from '../../utils/pagoDiferidoAdmin';
// Anclaje del panel de una tarjeta: se MIDE contra el área de contenido para que un
// panel de 44rem nunca quede fuera (bug del recuadro cortado). Lógica pura, probada
// en node (`scripts/test-planes-vencidos.mjs`).
import { anclarPanel } from '../../utils/panelAnclado';
// "Planes vencidos" (tarjeta de la sección "Alumnos"): el MISMO endpoint y la
// MISMA caché que el chip "Vencidos (N)" de Fidelización (`useVencidos`), así el
// número no se recalcula ni se pide dos veces. `resumenPlanesVencidos` decide los
// textos ("Sin plan vigente, para recuperar" · "N con más de 30 días") y cuándo
// NO se dibuja la tarjeta (total 0): lógica pura, probada en node.
import { TITULO_TARJETA_VENCIDOS, resumenPlanesVencidos } from '../../utils/fidelizacionVencidos';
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
import { formatPorcentaje, textoOcupacion } from '../../utils/formato';
// Vista previa/descarga del voucher: la lógica del blob autenticado (y su
// descarga forzada) vive en el hook compartido, no en cada pantalla.
import { useDocumentoAutenticado } from '../../hooks/useDocumentoAutenticado';
// Datos compartidos con otras pantallas, en la caché de React Query (misma queryKey:
// lo que una pantalla ya trajo, la otra lo pinta sin volver a pedirlo).
import { mensajeError } from '../../services/queryClient';
import {
    useAprobarCertificado, useAprobarSolicitud,
    useClasesAsistenciaHoy, useDesgloseAlumnos,
    useRechazarCertificado, useRechazarSolicitud, useResumenPagosDiferidos,
    useResumenPendientes,
    useSolicitudesPendientes, useVencidos, useVencimientosInminentes,
} from '../../hooks/queries';
// Contadores de la pantalla unificada "Pendientes" (Tanda 4): la fila de "Requiere
// atención", el badge del menú, la campana y la pantalla leen el MISMO resumen.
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
// asistencia se marca en /admin/asistencia. La alerta de coach vive como una fila
// de "Requiere atención".)


/**
 * Tarjeta + su panel ANCLADO. El panel se posiciona absoluto justo debajo de
 * ESA tarjeta (no después de toda la fila), así abrir uno no empuja ni mueve
 * las demás tarjetas. El ancho se limita al viewport y el alto a 75vh con
 * scroll propio para paneles largos (Ingreso del mes, Ocupación).
 *
 * ANCLAJE MEDIDO (bug del recuadro cortado): antes el lado se elegía con
 * `align` fijo (`right-0` en la última columna, `left-0` en la primera). Un panel
 * de 44rem anclado a la DERECHA de una tarjeta de la PRIMERA columna crece hacia
 * la izquierda: se mete debajo del menú lateral y se sale del área de contenido
 * (le pasaba a "Pagos diferidos por cobrar", que quedó sola al inicio de la
 * segunda fila de "Plata del mes"). La grilla cambia de columnas por breakpoint,
 * así que un `align` escrito a mano no puede saber su lugar real: ahora, al abrir
 * (y al redimensionar o hacer scroll), se mide la tarjeta contra el área visible
 * de contenido (`<main>` del Layout) y el panel se corre lo justo para quedar
 * SIEMPRE adentro; `align` sólo es el lado PREFERIDO cuando los dos caben. La
 * cuenta vive en `utils/panelAnclado` (pura, probada en node).
 */
const TarjetaConPanel = ({ abierto, panel, children, align = 'left' }) => {
    const cajaRef = useRef(null);
    const panelRef = useRef(null);
    // `{ left, width }` en px, relativos al borde izquierdo de la tarjeta.
    // `null` = todavía no se midió (el primer render usa `align` y el ancho del CSS).
    const [ajuste, setAjuste] = useState(null);
    const hayPanel = Boolean(panel);

    useLayoutEffect(() => {
        if (!abierto || !hayPanel) return undefined;
        const main = cajaRef.current?.closest('main') || null;
        const medir = () => {
            const caja = cajaRef.current;
            const panelEl = panelRef.current;
            if (!caja || !panelEl) return;
            const nuevo = anclarPanel({
                caja: caja.getBoundingClientRect(),
                // Área visible de contenido: el <main> con scroll del Layout.
                limite: main
                    ? main.getBoundingClientRect()
                    : { left: 0, right: window.innerWidth },
                ancho: panelEl.offsetWidth,
                align,
            });
            // Sin cambio no se re-renderiza (el scroll del <main> dispara muchas medidas).
            setAjuste((anterior) => (anterior
                && anterior.left === nuevo.left && anterior.width === nuevo.width
                ? anterior : nuevo));
        };
        medir();
        window.addEventListener('resize', medir);
        main?.addEventListener('scroll', medir, { passive: true });
        return () => {
            window.removeEventListener('resize', medir);
            main?.removeEventListener('scroll', medir);
        };
    }, [abierto, hayPanel, align]);

    // La medida de la apertura ANTERIOR no se usa: al abrir, el efecto de arriba mide
    // de nuevo antes de que el navegador pinte, así que el panel nunca aparece corrido.
    const ajusteActivo = abierto ? ajuste : null;

    return (
        <div className="relative" ref={cajaRef}>
            {children}
            {abierto && panel ? (
                <div
                    ref={panelRef}
                    style={ajusteActivo
                        ? { left: `${ajusteActivo.left}px`, width: `${ajusteActivo.width}px` }
                        : undefined}
                    className={`absolute top-full z-50 mt-2 max-h-[75vh] w-[min(44rem,calc(100vw-2rem))] overflow-auto rounded-lg bg-zinc-900 shadow-2xl ring-1 ring-zinc-700 ${ajusteActivo ? '' : (align === 'right' ? 'right-0' : 'left-0')}`}
                >
                    {panel}
                </div>
            ) : null}
        </div>
    );
};

/**
 * Fila de "Requiere atención": UNA alerta tocable de cuerpo entero (texto corto +
 * "Revisar"). `tono` cambia sólo el color del aviso; `etiqueta` es el nombre
 * accesible cuando el texto visible no alcanza para explicar qué hace.
 */
const TONOS_ATENCION = {
    amber: 'border-amber-500/40 bg-amber-500/10 text-amber-200 hover:bg-amber-500/15',
    red: 'border-red-500/40 bg-red-500/10 text-red-200 hover:bg-red-500/15',
    rose: 'border-rose-500/40 bg-rose-500/10 text-rose-200 hover:bg-rose-500/15',
    orange: 'border-orange-500/40 bg-orange-500/10 text-orange-200 hover:bg-orange-500/15',
};

// Cifra tocable dentro de la tarjeta "Asistencia y ocupación": cada mitad abre su
// propio panel, así que se comporta como un botón (foco visible, objetivo cómodo).
const CLASE_CIFRA_TOCABLE = 'w-full rounded-md p-2 text-left transition hover:bg-zinc-800/70 focus:outline-none focus:ring-2 focus:ring-sky-500';

const FilaAtencion = ({ tono = 'amber', onClick, testid, etiqueta, children }) => (
    <button
        type="button"
        onClick={onClick}
        data-testid={testid}
        aria-label={etiqueta}
        className={`flex w-full items-center justify-between gap-3 rounded-lg border px-4 py-3 text-left text-[13px] font-semibold transition-colors focus:outline-none focus:ring-2 focus:ring-sky-500 ${TONOS_ATENCION[tono] || TONOS_ATENCION.amber}`}
    >
        <span className="min-w-0">{children}</span>
        <span className="shrink-0 font-bold">Revisar</span>
    </button>
);

const AdminDashboard = () => {
    const navigate = useNavigate();
    const { tenant_id } = useAuth();
    // ── Datos del dashboard en la caché compartida (React Query) ──────────────
    // `solicitudes` usa la MISMA queryKey que la pantalla "Pendientes de revisión":
    // si el admin ya pasó por allá, acá se pintan al instante y no se vuelven a pedir.
    const solicitudesQ = useSolicitudesPendientes();
    // Los contadores de las DOS colas que son trabajo del admin (solicitudes de plan
    // y pedidos del Bazar, ambas con comprobante) en un solo request. La fila de
    // "Requiere atención" usa este resumen para el total y el desglose; la tabla de
    // abajo sigue con su hook propio (trae las filas, no sólo el número).
    const resumenQ = useResumenPendientes();
    // "Nuevos del mes" (tarjeta): MISMA fuente que Kpis (/kpis/desglose/alumnos)
    // pero SIN los traspasos de migración (`excluir_migracion=true`): no son alumnos
    // nuevos del negocio. El modal de desglose usa EXACTAMENTE los mismos parámetros,
    // así tarjeta y detalle cuadran.
    const [anioNuevos, mesNuevos] = String(hoyChileStr()).split('-').map(Number);
    const desgloseNuevosMesQ = useDesgloseAlumnos({
        periodo: 'mes', year: anioNuevos, month: mesNuevos, excluir_migracion: true,
    });
    const [desgloseNuevos, setDesgloseNuevos] = useState(false);
    // "Membresías vendidas": MISMA fuente que el móvil (`/admin/membresias-mes`):
    // membresías vendidas = cobros de membresía reales del mes (definición única
    // `membresias_vendidas`). Las cargas sin cobro (`cargas_sin_cobro`) van como
    // línea aparte y NO se suman.
    // "Clases de hoy": el listado y la asistencia viven en /admin/asistencia. Acá
    // quedan los contadores de la tarjeta y la alerta de coach de "Requiere atención".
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
    // `resumenQ`    = total de /admin/pendientes/resumen (solicitudes + pedidos del
    //                 Bazar, ambas CON comprobante). Es la MISMA definición que el
    //                 "En revisión" del Inicio móvil. Si el resumen falla se cae al
    //                 cálculo viejo (las solicitudes ya cargadas) y, si también falla,
    //                 la fila dice "s/d" en vez de un total incompleto.
    const solicitudes = solicitudesQ.data || [];
    const resumenAdmin = useResumenAdmin();
    const solicitudesError = solicitudesQ.error
        ? mensajeError(solicitudesQ.error, 'No se pudieron cargar las solicitudes de plan') : '';
    const loading = solicitudesQ.isLoading;
    const [processingId, setProcessingId] = useState(null);
    const [msg, setMsg] = useState('');
    const [msgError, setMsgError] = useState(false);
    const [voucherModal, setVoucherModal] = useState({ open: false, solicitud_id: null, tipo: 'voucher' });
    // Voucher AUTENTICADO: la vista previa y la descarga van por el endpoint
    // protegido GET /solicitudes/{id}/voucher (con Bearer) y se materializan como
    // blob (hook `useDocumentoAutenticado` más abajo). Así no se depende de la URL
    // pública /static/uploads/... (que se sirve sin autenticación por StaticFiles).
    const [rechazoModal, setRechazoModal] = useState({ open: false, solicitud_id: null, motivo: '' });
    // ── "Clases de hoy" (tarjeta y alerta de coach) ────────────────────────────
    // La tarjeta cuenta el día completo y la fila de "Requiere atención" avisa cuántas
    // clases que EXIGEN coach no lo tienen. El listado accionable se movió a
    // /admin/asistencia.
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
    // 'pagos' | 'ingreso' | 'mrr' | 'bazar' | 'membresias' | 'alumnos' | 'ocupacion'
    // | 'asistencia' | 'diferidos' | 'diferidos-vencidos' | null.
    // Abrir otro cierra el anterior (no se superponen) y un segundo clic cierra.
    const [panelActivo, setPanelActivo] = useState(null);
    // Panel "Clases de hoy sin coach" (el aviso de "Requiere atención" lo abre en vez de
    // navegar a Asistencia, que sólo lista clases con reservas).
    const [panelSinCoach, setPanelSinCoach] = useState(false);
    const alternarPanel = (clave) => setPanelActivo(
        (actual) => (actual === clave ? null : clave));
    const cerrarPanel = () => setPanelActivo(null);
    // "Pagos diferidos": resumen para la tarjeta de "Plata del mes" y la fila de
    // "Requiere atención" (cantidad, total, vencidos). La lista se pide recién al
    // abrir el panel. Con cantidad 0 la tarjeta NO se dibuja (no es un $0 de "no
    // entró plata").
    const resumenDiferidosQ = useResumenPagosDiferidos();
    const diferidos = resumenTarjeta(resumenDiferidosQ.data);
    // Vencimientos de los próximos 7 días: MISMA fuente y MISMOS parámetros que el
    // Inicio móvil (`useVencimientosInminentes`, 7 días), así las dos pantallas pintan
    // el mismo número. Si falla, la fila no se pinta con 0: se avisa con AvisoCarga.
    const vencimientosQ = useVencimientosInminentes(tenant_id, 7);
    const vencimientosError = vencimientosQ.error
        ? mensajeError(vencimientosQ.error, 'No se pudo cargar el dato') : '';
    const planesPorVencer = vencimientosQ.data
        ? (Number(vencimientosQ.data.total_vencimientos) || 0) : null;
    // "Planes vencidos" (los que YA vencieron, distinto de los inminentes de arriba):
    // MISMO hook que el chip "Vencidos (N)" de Fidelización —misma queryKey, misma
    // caché— así las dos pantallas muestran el mismo número sin pedirlo dos veces.
    // Total 0 -> la tarjeta no se dibuja; si el endpoint falla, se omite la tarjeta y
    // el resto del dashboard sigue funcionando (no se bloquea ninguna otra).
    const vencidosQ = useVencidos(tenant_id);
    const planesVencidos = resumenPlanesVencidos(vencidosQ.data);

    // Botón "Recargar" del dashboard: refresca TODO lo que se pinta acá. Lo que vive
    // en React Query se re-pide con `refetch()` (y comparte caché con las otras
    // pantallas) y `useResumenAdmin` recarga lo suyo.
    const recargarDatos = () => {
        solicitudesQ.refetch();
        resumenQ.refetch();
        desgloseNuevosMesQ.refetch();
        resumenDiferidosQ.refetch();
        clasesDiaQ.refetch();
        vencimientosQ.refetch();
        vencidosQ.refetch();
        resumenAdmin.recargar();
    };

    // "Reintentar" del aviso de error de los vencimientos: el mismo nombre de antes
    // (lo usa el AvisoCarga) y ahora refresca la consulta compartida.
    const cargarFidelizacion = () => vencimientosQ.refetch();

    const handleAprobar = async (id) => {
        setProcessingId(id);
        setMsg('');
        try {
            await aprobarSolicitud.mutateAsync(id);
            setMsg(`Solicitud #${id} aprobada. Tokens asignados.`);
            setMsgError(false);
            setTimeout(() => setMsg(''), 4000);
            // Sin `cargarSolicitudes()`: la mutación invalida las colas y React Query
            // las refresca (acá y en Pendientes). Los vencimientos se vuelven a pedir
            // con la misma consulta compartida.
            void cargarFidelizacion();  // fire-and-forget: la consulta pinta su propio error
        } catch (err) {
            setMsg(err.response?.data?.detail || err.message);
            setMsgError(true);
            setTimeout(() => setMsg(''), 4000);
        }
        setProcessingId(null);
    };

    const handleRechazar = async (id, motivo) => {
        setProcessingId(id);
        setMsg('');
        try {
            await rechazarSolicitud.mutateAsync({ id, motivo });
            setMsg(`Solicitud #${id} rechazada.`);
            setMsgError(false);
            setTimeout(() => setMsg(''), 4000);
        } catch (err) {
            setMsg(err.response?.data?.detail || err.message);
            setMsgError(true);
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
            ? (certificado ? 'Certificado descargado.' : 'Voucher descargado.')
            : res.error);
        setMsgError(!res.ok);
        setTimeout(() => setMsg(''), 4000);
    };

    // Pendientes por revisar = los contadores del resumen que son trabajo del admin:
    // solicitudes de plan con comprobante y pedidos del Bazar con comprobante. Es lo
    // MISMO que cuenta el "En revisión" del Inicio móvil: los registros de alumno
    // (`pendiente_activacion`) ya NO suman (ningún flujo deja a un alumno en ese estado
    // y el backend manda `registros: 0`). Si falló el resumen se cae al cálculo viejo
    // (las solicitudes que la pantalla ya tenía cargadas) y, si también falló, se
    // devuelve null y la fila muestra "s/d" en vez de un total incompleto.
    const resumen = normalizarResumen(resumenQ.data);
    const resumenError = resumenQ.error
        ? mensajeError(resumenQ.error, 'No se pudieron contar los pendientes') : '';
    const hayResumen = !!resumenQ.data && !resumenError;
    const totalPendientes = hayResumen
        ? resumen.total
        : solicitudesError
            ? null
            : solicitudes.length;
    // Desglose de la fila: las dos colas que el admin trabaja. `registros` se quitó
    // porque el backend lo manda en 0: no es un pendiente.
    const desglosePendientes = [
        { clave: 'solicitudes', label: 'solicitud de plan', plural: 'solicitudes de plan' },
        { clave: 'pedidos', label: 'pedido', plural: 'pedidos' },
    ].map(({ clave, label, plural }) => ({
        clave,
        texto: `${resumen[clave]} ${resumen[clave] === 1 ? label : plural}`,
    }));

    // "Nuevos del mes": la cifra es `total_cuadre` (misma fuente que Kpis) y el
    // SUBTÍTULO sale del MISMO conjunto de nuevos, partido en sus dos ramas:
    // `pagaron` (pagó membresía/matrícula) y `en_prueba` (sólo plan Prueba). Los dos
    // campos los calcula el backend sobre la definición única de NUEVO y suman la cifra.
    const nuevosDelMes = desgloseNuevosMesQ.data || null;
    const subtituloNuevosMes = nuevosDelMes
        ? `${nuevosDelMes.pagaron ?? 0} pagaron plan · ${nuevosDelMes.en_prueba ?? 0} en prueba`
        : null;

    // Clases realizadas + total del día: alimentan la línea de apoyo de "Asistencia de hoy".
    const clasesDiaRealizadas = clasesDia.filter(c => c.estado === 'realizada').length;
    const clasesDiaTotal = clasesDia.length;
    // Alerta de coach: clases que EXIGEN coach, no lo tienen y TODAVÍA se pueden cubrir
    // (las terminadas no cuentan). La MISMA regla (`sinCoachPorCubrir`) que lista el panel
    // que abre el aviso, así el número y las filas coinciden.
    const clasesDiaSinCoach = clasesDia.filter(sinCoachPorCubrir).length;
    // "Requiere atención": sólo se pinta la fila que tiene algo que hacer. El riesgo
    // sale del contador de activos de `useResumenAdmin`; con el modelo sin reentrenar
    // (`riesgoPendiente`) NO se pinta un 0 que parezca "nadie en riesgo".
    const alumnosEnRiesgo = (!resumenAdmin.riesgoPendiente && resumenAdmin.alumnosRiesgo > 0)
        ? resumenAdmin.alumnosRiesgo : 0;
    const hayPendientesPorRevisar = totalPendientes === null || totalPendientes > 0;
    const hayAtencion = clasesDiaSinCoach > 0
        || (planesPorVencer || 0) > 0
        || alumnosEnRiesgo > 0
        || hayPendientesPorRevisar
        || diferidos.requiereAtencion
        || Boolean(vencimientosError);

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
                        Recargar
                    </button>
                </div>

                {msg && (
                    <div className={`p-4 rounded-lg font-bold shadow-lg transition-all ${msgError ? 'bg-red-100 text-red-800' : 'bg-green-100 text-green-800'}`}>
                        {msg}
                    </div>
                )}

                {/* ── BLOQUES DEL DASHBOARD (escritorio) ──────────────────────
                    El MISMO orden que el Inicio móvil, de lo urgente a lo
                    informativo: Requiere atención → Hoy → Plata del mes →
                    Alumnos → Operación del mes → Alumnos de prueba de hoy.
                    Cada bloque dice su período; la cola de solicitudes queda
                    abajo, como detalle operativo. ─────────────────────────── */}

                {/* 1. REQUIERE ATENCIÓN: sólo lo que tiene algo que hacer. Si no hay
                    nada pendiente (ni un error que avisar) el bloque NO se dibuja. */}
                {hayAtencion && (
                    <section aria-labelledby="dashboard-requiere-atencion" className="space-y-3">
                        <div>
                            <h2 id="dashboard-requiere-atencion" className="text-lg font-bold text-zinc-100">
                                Requiere atención
                            </h2>
                            <p className="text-xs text-zinc-500">
                                Lo que espera una decisión tuya, a un toque
                            </p>
                        </div>
                        {vencimientosError && (
                            <AvisoCarga
                                secciones={[`vencimientos inminentes: ${vencimientosError}`]}
                                variante="oscura"
                                testid="aviso-fidelizacion"
                                onReintentar={cargarFidelizacion}
                            />
                        )}
                        <div className="grid grid-cols-1 gap-2">
                            {clasesDiaSinCoach > 0 && (
                                <FilaAtencion
                                    tono="amber"
                                    testid="aviso-clases-sin-coach"
                                    etiqueta={`${clasesDiaSinCoach} ${clasesDiaSinCoach === 1 ? 'clase' : 'clases'} de hoy sin coach, ver las clases y asignar coach`}
                                    onClick={() => setPanelSinCoach(true)}
                                >
                                    {clasesDiaSinCoach} {clasesDiaSinCoach === 1 ? 'clase' : 'clases'} de hoy sin coach
                                </FilaAtencion>
                            )}
                            {(planesPorVencer || 0) > 0 && (
                                <FilaAtencion
                                    tono="amber"
                                    testid="aviso-vencimientos"
                                    etiqueta={`Próximos 7 días: ${planesPorVencer} ${planesPorVencer === 1 ? 'plan vence' : 'planes vencen'}, revisar en Fidelización`}
                                    onClick={() => navigate('/admin/fidelizacion?filtro=plan_urgente')}
                                >
                                    {planesPorVencer} {planesPorVencer === 1 ? 'plan vence' : 'planes vencen'} en los próximos 7 días
                                </FilaAtencion>
                            )}
                            {alumnosEnRiesgo > 0 && (
                                <FilaAtencion
                                    tono="red"
                                    testid="aviso-alumnos-en-riesgo"
                                    etiqueta={`${alumnosEnRiesgo} ${alumnosEnRiesgo === 1 ? 'alumno en riesgo' : 'alumnos en riesgo'}, revisar en Fidelización`}
                                    onClick={() => navigate('/admin/fidelizacion?filtro=riesgo_activos')}
                                >
                                    {alumnosEnRiesgo} {alumnosEnRiesgo === 1 ? 'alumno en riesgo' : 'alumnos en riesgo'}
                                </FilaAtencion>
                            )}
                            {hayPendientesPorRevisar && (
                                <FilaAtencion
                                    tono="rose"
                                    testid="aviso-solicitudes-pendientes"
                                    etiqueta="Solicitudes pendientes de revisión, ir a Pendientes"
                                    onClick={() => navigate('/admin/pendientes')}
                                >
                                    {totalPendientes === null ? (
                                        <>
                                            Solicitudes pendientes: s/d
                                            <span className="block text-[11px] font-medium text-zinc-400"
                                                title={resumenError || solicitudesError}>
                                                No se pudieron contar los pendientes
                                            </span>
                                        </>
                                    ) : (
                                        <>
                                            {totalPendientes} {totalPendientes === 1 ? 'solicitud pendiente' : 'solicitudes pendientes'}
                                            <span className="block text-[11px] font-medium text-zinc-400">
                                                {desglosePendientes.map((d) => d.texto).join(' · ')}
                                            </span>
                                        </>
                                    )}
                                </FilaAtencion>
                            )}
                            {diferidos.requiereAtencion && (
                                <TarjetaConPanel
                                    abierto={panelActivo === 'diferidos-vencidos'}
                                    align="right"
                                    panel={<PanelPagosDiferidos />}>
                                    <FilaAtencion
                                        tono={diferidos.vencidos > 0 ? 'orange' : 'amber'}
                                        testid="aviso-diferidos-vencidos"
                                        etiqueta={[
                                            diferidos.textoVenceHoy,
                                            diferidos.textoPagosVencidos,
                                        ].filter(Boolean).join(' · ') + ', ver la lista'}
                                        onClick={() => alternarPanel('diferidos-vencidos')}
                                    >
                                        {diferidos.venceHoy > 0 && (
                                            <span
                                                className="font-semibold text-amber-200"
                                                data-testid="diferidos-vence-hoy"
                                            >
                                                {diferidos.textoVenceHoy}
                                            </span>
                                        )}
                                        {diferidos.venceHoy > 0 && diferidos.vencidos > 0 && ' · '}
                                        {diferidos.vencidos > 0 && (
                                            <span
                                                className="font-semibold text-red-400"
                                                data-testid="diferidos-vencidos-texto"
                                            >
                                                {diferidos.textoPagosVencidos}
                                            </span>
                                        )}
                                    </FilaAtencion>
                                </TarjetaConPanel>
                            )}
                        </div>
                    </section>
                )}

                {/* 2. HOY: operación e ingresos del día en curso. */}
                <section aria-labelledby="dashboard-hoy" className="space-y-3">
                    <div>
                        <h2 id="dashboard-hoy" className="text-lg font-bold text-zinc-100">Hoy</h2>
                        <p className="text-xs text-zinc-500">Operación e ingresos del día en curso</p>
                    </div>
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
                                    ? 'Hoy · desglose del día'
                                    : `Hoy · ${resumenAdmin.cobrosHoy} ${resumenAdmin.cobrosHoy === 1 ? 'movimiento' : 'movimientos'} (membresía + matrícula + Bazar)`}
                                onDetalle={() => alternarPanel('pagos')}
                                chevron
                                mostrarVerDetalle={false}
                            />
                        </TarjetaConPanel>
                    </div>

                </section>

                {/* 3. PLATA DEL MES: la tarjeta de la plata del mes en curso. "Pagos
                    diferidos por cobrar" NO es ingreso (es plata que falta cobrar):
                    se oculta con cantidad 0. */}
                <section aria-labelledby="dashboard-negocio-mes" className="space-y-3">
                    <div>
                        <h2 id="dashboard-negocio-mes" className="text-lg font-bold text-zinc-100">Plata del mes</h2>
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
                                    || `Mes en curso · ${resumenAdmin.ingresoMes?.cantidad ?? 0} movimientos (ingresos − egresos)`}
                                onDetalle={() => alternarPanel('ingreso')}
                                chevron
                                mostrarVerDetalle={false}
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
                                    || `Confirmado al ${resumenAdmin.mrr?.fecha || resumenAdmin.hoy || hoyChileStr()} · ${resumenAdmin.mrr?.alumnos ?? 0} planes vigentes`}
                                onDetalle={() => alternarPanel('mrr')}
                                chevron
                                mostrarVerDetalle={false}
                            />
                        </TarjetaConPanel>
                        <TarjetaConPanel
                            abierto={panelActivo === 'membresias'}
                            align="right"
                            panel={(
                                <KpiDesgloseModal
                                    titulo="Membresías vendidas"
                                    subtitulo={resumenAdmin.periodoTexto || ''}
                                    nota="Cobros de membresía del mes (transacciones reales, sin cuentas de prueba). Misma fuente que la tarjeta y el ranking."
                                    endpoint="/api/v1/kpis/desglose/ingresos-membresia"
                                    params={{ periodo: 'mes', year: anioNuevos, month: mesNuevos }}
                                    columnas={COLS_INGRESOS_MEMBRESIA}
                                    onCerrar={cerrarPanel}
                                />
                            )}>
                            <KpiCard
                                label="Membresías vendidas"
                                value={resumenAdmin.membresiasMesCargando ? '…'
                                    : (resumenAdmin.membresiasMes?.total_altas ?? null)}
                                icon={Users}
                                color="border-green-500"
                                hint={resumenAdmin.membresiasMesError
                                    || `Mes en curso · cargas sin cobro: ${resumenAdmin.membresiasMes?.cargas_sin_cobro ?? 0}`}
                                onDetalle={() => alternarPanel('membresias')}
                                chevron
                                mostrarVerDetalle={false}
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
                                    || `Mes en curso · ${resumenAdmin.ventasBazarPedidos ?? 0} pedidos cobrados`}
                                onDetalle={() => alternarPanel('bazar')}
                                chevron
                                mostrarVerDetalle={false}
                            />
                        </TarjetaConPanel>
                        {/* "Pagos diferidos por cobrar": planes cargados con "Paga después"
                            que el alumno todavía no paga. El total NO es ingreso (no se suma
                            a "Ingreso neto del mes"): es plata que falta cobrar. Se oculta
                            con cantidad 0; el borde naranja y los vencidos en rojo avisan
                            que hay algo que revisar. */}
                        {diferidos.visible && (
                            <TarjetaConPanel
                                abierto={panelActivo === 'diferidos'}
                                align="right"
                                panel={<PanelPagosDiferidos />}>
                                <KpiCard
                                    label="Pagos diferidos por cobrar"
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
                                        </>
                                    )}
                                    onDetalle={() => alternarPanel('diferidos')}
                                    chevron
                                    mostrarVerDetalle={false}
                                />
                            </TarjetaConPanel>
                        )}
                    </div>

                </section>

                {/* 4. ALUMNOS: la base del box y el embudo de prueba a plan. La cifra de
                    convertidos vive DENTRO de la tarjeta "Conversión prueba→plan"
                    (ya no hay tarjeta "Convertidos" aparte). El riesgo está en
                    "Requiere atención", no se repite acá. */}
                <section aria-labelledby="dashboard-alumnos" className="space-y-3">
                    <div>
                        <h2 id="dashboard-alumnos" className="text-lg font-bold text-zinc-100">Alumnos</h2>
                        <p className="text-xs text-zinc-500">Base de clientes y altas del mes</p>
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
                                hint="Hoy · suscripciones vigentes (en vivo)"
                                onDetalle={() => alternarPanel('alumnos')}
                                chevron
                                mostrarVerDetalle={false}
                            />
                        </TarjetaConPanel>
                        <KpiCard
                            label="Nuevos del mes"
                            value={desgloseNuevosMesQ.data ? desgloseNuevosMesQ.data.total_cuadre : null}
                            icon={UserPlus}
                            color="border-green-500"
                            hint={subtituloNuevosMes
                                || 'Mes en curso · pagaron membresía/matrícula o entraron al plan Prueba'}
                            onDetalle={() => setDesgloseNuevos(true)}
                            chevron
                            mostrarVerDetalle={false}
                        />
                        <KpiCard
                            label="Conversión prueba→plan"
                            value={resumenAdmin.conversionRate}
                            unit={resumenAdmin.conversionRate === null ? '' : '%'}
                            icon={TrendingUp}
                            color="border-green-500"
                            hint={`${resumenAdmin.conversionHint}${resumenAdmin.periodoTexto
                                ? ` · ${resumenAdmin.periodoTexto}` : ''}`}
                            onDetalle={() => navigate(
                                `/admin/alumnos-convertidos?anio=${resumenAdmin.periodoAnio}&mes=${resumenAdmin.periodoMes}`)}
                            chevron
                            mostrarVerDetalle={false}
                        />
                        {/* "Planes vencidos": los que YA vencieron (los "Vencimientos
                            inminentes" de "Requiere atención" son los que VAN a vencer).
                            La cifra es el `total` de `useVencidos`, el MISMO número del
                            chip "Vencidos (N)" de Fidelización, y tocar la tarjeta abre
                            esa pantalla con el mismo filtro. Se oculta con 0 (igual que
                            "Pagos diferidos por cobrar") y, si la consulta falla, se omite
                            sin romper las demás tarjetas. Borde azul (familia de las
                            tarjetas de personas) y ámbar cuando hay vencidos de más de 30
                            días (`considerar_beneficio` del backend). */}
                        {planesVencidos.visible && (
                            <KpiCard
                                label={TITULO_TARJETA_VENCIDOS}
                                value={planesVencidos.total}
                                icon={Clock}
                                color={planesVencidos.conBeneficio > 0
                                    ? 'border-amber-500' : 'border-sky-500'}
                                hint={planesVencidos.subtexto}
                                onDetalle={() => navigate('/admin/fidelizacion?filtro=vencidos')}
                                chevron
                                mostrarVerDetalle={false}
                            />
                        )}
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

                {/* 5. OPERACIÓN DEL MES: UNA sola tarjeta ("Asistencia y ocupación") con
                    las dos cifras; cada cifra abre SU panel (ocupación por clase /
                    asistencia real), anclado debajo de la cifra que se tocó. */}
                <section aria-labelledby="dashboard-operacion" className="space-y-3">
                    <div>
                        <h2 id="dashboard-operacion" className="text-lg font-bold text-zinc-100">Operación del mes</h2>
                        <p className="text-xs text-zinc-500">
                            Mes en curso · asistencia real sobre cupo de las clases con asistencia marcada
                            {resumenAdmin.periodoTexto ? ` (${resumenAdmin.periodoTexto})` : ''}
                        </p>
                    </div>
                    <div className="rounded-lg border-l-4 border-amber-500 bg-zinc-900 p-4 shadow">
                        <p className="text-xs uppercase tracking-wide text-gray-400">
                            Asistencia y ocupación
                        </p>
                        <div className="mt-2 grid grid-cols-1 gap-2 sm:grid-cols-2">
                            <TarjetaConPanel
                                abierto={panelActivo === 'ocupacion'}
                                panel={(
                                    <PanelOcupacionConDatos
                                        anio={anioActual}
                                        mes={mesActual}
                                        onCerrar={cerrarPanel}
                                    />
                                )}>
                                <button
                                    type="button"
                                    onClick={() => alternarPanel('ocupacion')}
                                    data-testid="cifra-ocupacion"
                                    aria-label={`Ocupación del mes: ${formatPorcentaje(resumenAdmin.ocupacionReal)}, ver el detalle por clase`}
                                    className={CLASE_CIFRA_TOCABLE}
                                >
                                    <span className="flex items-center justify-between gap-2">
                                        <span className="text-[11px] font-semibold uppercase tracking-wide text-zinc-400">
                                            Ocupación
                                        </span>
                                        <Target className="h-4 w-4 text-gray-600" />
                                    </span>
                                    <span className="mt-1 block text-2xl font-bold text-white">
                                        {formatPorcentaje(resumenAdmin.ocupacionReal)}
                                    </span>
                                    <span className="mt-1 block text-[11px] text-zinc-500">
                                        {textoOcupacion(
                                            resumenAdmin.ocupacionReal,
                                            resumenAdmin.ocupacionDetalle?.clases_con_asistencia,
                                            resumenAdmin.ocupacionDetalle?.clases,
                                        )}
                                    </span>
                                </button>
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
                                <button
                                    type="button"
                                    onClick={() => alternarPanel('asistencia')}
                                    data-testid="cifra-asistencia-real"
                                    aria-label={`Asistencia real del mes: ${formatPorcentaje(resumenAdmin.asistenciaReal)}, ver el detalle`}
                                    className={CLASE_CIFRA_TOCABLE}
                                >
                                    <span className="flex items-center justify-between gap-2">
                                        <span className="text-[11px] font-semibold uppercase tracking-wide text-zinc-400">
                                            Asistencia real
                                        </span>
                                        <Activity className="h-4 w-4 text-gray-600" />
                                    </span>
                                    <span className="mt-1 block text-2xl font-bold text-white">
                                        {formatPorcentaje(resumenAdmin.asistenciaReal)}
                                    </span>
                                    <span className="mt-1 block text-[11px] text-zinc-500">
                                        {textoOcupacion(
                                            resumenAdmin.asistenciaReal,
                                            resumenAdmin.asistenciaDetalle?.clases_con_asistencia,
                                            resumenAdmin.asistenciaDetalle?.clases_realizadas,
                                        )}
                                    </span>
                                </button>
                            </TarjetaConPanel>
                        </div>
                    </div>
                </section>

                {/* 6. ALUMNOS DE PRUEBA DE HOY: la tarjeta compartida, con su botón
                    Refrescar y su auto-refresco (sin cambios). */}
                <section aria-labelledby="dashboard-conversion" className="space-y-3">
                    <div>
                        <h2 id="dashboard-conversion" className="text-lg font-bold text-zinc-100">
                            Alumnos de prueba de hoy
                        </h2>
                        <p className="text-xs text-zinc-500">
                            Los que se registraron hoy con su clase de prueba
                        </p>
                    </div>
                    <AdminTarjetaAlumnosPrueba />
                </section>

                <div className="pt-3 border-t border-zinc-800">
                    <h2 className="text-lg font-bold text-zinc-100">Detalle operativo</h2>
                    <p className="text-xs text-zinc-500">
                        Solicitudes de plan esperando aprobación o rechazo
                    </p>
                </div>

                {/* SOLICITUDES PENDIENTES: cola ÚNICA del escritorio (la tabla con
                    voucher, certificado y rechazo). El conteo de la fila de "Requiere
                    atención" es el MISMO resumen; acá se abre la pantalla unificada. */}
                <div id="solicitudes-pendientes" className="bg-zinc-900 rounded-lg shadow overflow-hidden">
                    <div className="px-6 py-4 border-b border-zinc-800 flex flex-wrap items-center justify-between gap-3">
                        <div>
                            <h2 className="text-lg font-bold text-zinc-100">
                                Solicitudes de plan pendientes {solicitudes.length > 0 && `(${solicitudes.length})`}
                            </h2>
                            <p className="text-xs text-zinc-500 mt-0.5">
                                Comprobantes de pago (voucher) esperando aprobación o rechazo
                            </p>
                        </div>
                        <div className="flex shrink-0 items-center gap-2">
                            <button
                                onClick={() => navigate(rutaPendientes('solicitudes'))}
                                className="px-3 py-2 rounded-lg bg-zinc-800 hover:bg-zinc-700 text-zinc-300 text-xs font-semibold transition-colors"
                            >
                                Ver en Pendientes
                            </button>
                            <button
                                onClick={() => navigate(rutaPendientes('registros'))}
                                className="px-3 py-2 rounded-lg bg-zinc-800 hover:bg-zinc-700 text-zinc-300 text-xs font-semibold transition-colors"
                                title="Ver los registros de alumnos nuevos pendientes en la pantalla unificada"
                            >
                                Ver registros pendientes
                            </button>
                        </div>
                    </div>
                    {solicitudesError ? (
                        <div className="p-8 text-center">
                            <p className="text-red-400 text-sm">{solicitudesError}</p>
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
                                                        Ver voucher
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
                                                            Ver certificado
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
                                                        {processingId === s.id ? '...' : 'Aprobar'}
                                                    </button>
                                                    <button onClick={() => setRechazoModal({ open: true, solicitud_id: s.id, motivo: '' })}
                                                        disabled={processingId === s.id}
                                                        className="px-3 py-1.5 bg-red-600 text-white rounded-lg text-xs font-bold hover:bg-red-700 disabled:opacity-50">
                                                        {processingId === s.id ? '...' : 'Rechazar'}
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

                {/* (El bloque "Finanzas y negocio" se eliminó: repetía Alumnos activos,
                    Ingreso neto del mes y Ventas Bazar, que viven en "Alumnos" y en
                    "Plata del mes". La tarjeta de membresías que abría el modal
                    "Membresías del Mes" también se fue: la cifra única es
                    "Membresías vendidas", con su desglose.) */}

            </div>

            {/* MODAL VOUCHER / CERTIFICADO */}
            {voucherModal.open && (
                <div className="fixed inset-0 bg-black/60 flex items-center justify-center z-50 p-4"
                    onClick={() => setVoucherModal({ open: false, solicitud_id: null, tipo: 'voucher' })}>
                    <div className="bg-zinc-900 rounded-xl max-w-2xl max-h-[90vh] overflow-auto shadow-2xl"
                        onClick={e => e.stopPropagation()}>
                        <div className="p-4 border-b flex justify-between items-center">
                            <h3 className="font-bold text-zinc-100">
                                {voucherModal.tipo === 'certificado' ? 'Certificado de estudiante' : 'Voucher de pago'}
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
                                {descargandoVoucher ? 'Descargando...' : 'Descargar'}
                            </button>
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
                            <h3 className="font-bold text-zinc-100">Rechazar solicitud</h3>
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

            {/* Panel del aviso "N clases de hoy sin coach": hoja inferior en celular y modal
                centrado en escritorio. Se monta acá (fuera del `clasesDiaSinCoach > 0`) para
                que quede abierto al asignar la última clase y muestre "Todas las clases de
                hoy tienen coach". Lee las clases del día que ya trajo el Dashboard. */}
            {panelSinCoach && (
                <PanelClasesSinCoach
                    clases={clasesDia}
                    onCerrar={() => setPanelSinCoach(false)}
                />
            )}

        </Layout>
    );
};

export default AdminDashboard;
