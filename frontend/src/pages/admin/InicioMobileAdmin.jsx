import React, { useCallback, useEffect, useState } from 'react';
import { createPortal } from 'react-dom';
import { useNavigate } from 'react-router-dom';
import { useAuth } from '../../context/AuthContext';
import api from '../../services/api';
// Modal COMPARTIDO de entrega por código de retiro: lo usan el admin de escritorio
// (Pedidos) y el coach, y es el ÚNICO que llama al endpoint de entrega del backend. La
// pestaña "Entregar pedido" del panel móvil lo reusa tal cual: no duplica la llamada
// ni el manejo de errores (404 código inexistente / 409 sin validar o ya entregado).
import ModalEntregarPedido from '../../components/ModalEntregarPedido';
// Voucher privado: el blob se pide CON token (el mismo hook que usan el Dashboard
// ≥768px y Pendientes). Sin él, la URL pública /static/uploads/... no sirve.
import { useDocumentoAutenticado } from '../../hooks/useDocumentoAutenticado';
// Fecha de CHILE (el navegador puede estar en otra zona) para el rótulo "hoy/ayer",
// el mes en curso y el panel de Ocupación. Ya no se usa para rejillas de asistencia.
import { fechaSolaAInstante, hoyChileStr } from '../../utils/fecha';
import { formatPorcentaje, textoOcupacion } from '../../utils/formato';
import {
    useClasesAsistenciaHoy, useDesgloseAlumnos, useResumenPagosDiferidos,
    useVencidos, useVencimientosInminentes,
} from '../../hooks/queries';
// Contadores de la tarjeta única de Asistencia (misma lógica pura que /admin/asistencia
// y el Dashboard de escritorio; no se duplica el cálculo en esta pantalla).
import { contadoresDeClases, sinCoachPorCubrir } from '../../utils/asistenciaDia';
// Cupo de créditos del alumno: la MISMA regla que el resto del panel (ilimitado -> ∞,
// cupo sin cargar -> —, número -> el número).
import { rotuloCreditos } from '../../utils/rotuloCreditos';
// Texto "hace 12 min / ayer / hace 18 días": una sola definición para el voucher,
// el correo manual y los pedidos esperando retiro (util con test aislado propio).
import { textoHace } from '../../utils/hace';
// Rótulos de la tarjeta "Alumnos nuevos y en prueba" (estado, días y fecha de alta).
// La pantalla y su fetch viven en componentes/hooks COMPARTIDOS: la usan el Inicio
// móvil (<768px) y la ruta de escritorio `/admin/alumnos-prueba`.
import PanelAlumnosPrueba from '../../components/PanelAlumnosPrueba';
import FichaAlumnoTabs from '../../components/FichaAlumnoTabs';
import { useAlumnosPrueba } from '../../hooks/useAlumnosPrueba';
// Tarjeta "Pagos del día": el MISMO componente que el Dashboard de escritorio
// (≥768px) y la pantalla /admin/pagos-del-dia. Acá se abre como accordion desde
// el KPI "Ingresos de hoy" (no navega).
import { KpiDesgloseModal } from '../../components/kpis/KpiDesgloseModal';
import {
    COLS_ALUMNOS, COLS_BAZAR, COLS_INGRESOS_DIA, COLS_INGRESOS_MES, COLS_MRR,
} from '../../components/kpis/columnasDesglose';
// Paneles de las tarjetas de Negocio/Ocupación: los MISMOS componentes del
// escritorio (ingreso por día, ranking de planes, MRR y ocupación por clase).
import {
    PanelAlumnosActivos, PanelMembresiasMes,
    PanelOcupacionConDatos,
} from '../../components/dashboard/PanelesNegocio';
import { PanelAsistenciaReal } from '../../components/dashboard/PanelAsistenciaReal';
// "Pagos diferidos": la tarjeta del inicio (resumen) abre la hoja inferior con la
// lista de deudas. Es el MISMO panel que usa el Dashboard de escritorio.
// `resumenTarjeta` decide los textos ("3 alumnos" / "1 vencido") y cuándo NO se
// dibuja la tarjeta (cantidad 0): lógica pura, probada en node.
import PanelPagosDiferidos from '../../components/dashboard/PanelPagosDiferidos';
// Aviso "N clases de hoy sin coach": abre el panel con esas clases y los coaches LIBRES a
// su hora (hoja inferior). Es el MISMO componente y la MISMA regla del Dashboard.
import PanelClasesSinCoach from '../../components/dashboard/PanelClasesSinCoach';
import { resumenTarjeta } from '../../utils/pagoDiferidoAdmin';
// "Planes vencidos" (tarjeta de la sección "Alumnos"): MISMO hook y MISMA caché
// que el chip "Vencidos (N)" de Fidelización y la tarjeta del Dashboard de
// escritorio (`useVencidos`). Los textos y el "se oculta con 0" salen del util.
import { TITULO_TARJETA_VENCIDOS, resumenPlanesVencidos } from '../../utils/fidelizacionVencidos';
import { iniciales } from '../../utils/iniciales';
// Pedidos listos para entrega (Bazar): qué fila se lista y qué dice cada una.
// OJO: el CÓDIGO DE RETIRO no se muestra en la tarjeta —es la prueba de que el pedido
// es de quien lo retira, así que el admin se lo PIDE al alumno y lo escribe—.
import {
    esListoParaEntrega, textoProducto, textoEspera,
    textoInformado, mapaInformados,
} from '../../utils/pedidosEntrega';
// Entrega por código desde esta pantalla: cuándo se puede validar y qué se confirma
// en voz alta con el alumno (el POST lo hace el modal compartido, ver arriba).
import {
    MSG_CODIGO_REQUERIDO, puedeValidar, codigoParaValidar, resumenEntrega,
} from '../../utils/entregaMovil';
// Vista previa del aviso de retiro: la petición viaja CON PLAZO. Sin esto, una petición
// que no responde dejaba el modal girando para siempre (bug de PROD: ver utils/avisoRetiro.js).
import { cargarPreviewAviso } from '../../utils/avisoRetiro';
// Secciones del Bazar móvil (pestañas "Catálogo" | "Entregar pedido"): única definición
// de cuáles son, cuál arranca y qué pestaña abre cada acceso rápido.
import { TABS_BAZAR, TAB_INICIAL, etiquetaTab, tabDelAcceso } from '../../utils/bazarMovil';
// Enlaces a la pantalla unificada "Pendientes" (Tanda 4): el deep-link viejo
// (`/admin/alumnos-pendientes`) sigue funcionando como redirect, pero acá vamos
// directo a la pestaña que corresponde (`?tab=`).
import { rutaPendientes } from '../../utils/pendientes';
// Estilos del Dashboard móvil del admin (mockup admin-mobile-mockup.html), acotados a
// `.ub-admin`: NO alcanzan la versión ≥768px ni el tema del resto del panel.
import './inicioMobileAdmin.css';

// La pestaña "Catálogo" ES la pantalla de Bazar que ya existía (publicar/editar
// productos). Se carga PEREZOSA —mismo code-splitting por rol que usa App.jsx— para no
// arrastrar el inventario al chunk del dashboard. `sinLayout` porque ya estamos dentro
// del shell del panel (ver pages/admin/Bazar.jsx).
const BazarCatalogo = React.lazy(() => import('./Bazar'));

// Íconos del mockup (trazo 24px). Se definen acá y crecen bloque a bloque.
const ICONOS = {
    users: <path d="M9 8a3.5 3.5 0 1 0 0-7 3.5 3.5 0 0 0 0 7ZM2.5 20c.6-3.6 3.2-5.5 6.5-5.5s5.9 1.9 6.5 5.5M17 5a3.5 3.5 0 0 1 0 6.5M21.5 20c-.3-2.4-1.5-4-3.5-4.8" />,
    clock: <path d="M12 5.5V13l2.5 1.5M12 20.5a7.5 7.5 0 1 0 0-15 7.5 7.5 0 0 0 0 15ZM9 2.5h6" />,
    voucher: <path d="M7 3h7l5 5v13H7zM14 3v5h5M10 14l2 2 3.5-4" />,
    caja: <path d="M3 6h18v12H3zM12 14a2.5 2.5 0 1 0 0-5 2.5 2.5 0 0 0 0 5Z" />,
    search: <path d="M11 5.5a6.5 6.5 0 1 0 0 13 6.5 6.5 0 0 0 0-13ZM20 20l-4-4" />,
    heart: <path d="M12 20s-7-4.4-7-10a4 4 0 0 1 7-2.4A4 4 0 0 1 19 10c0 5.6-7 10-7 10Z" />,
    cart: <path d="M6 7h13l-1.5 8H8L6 4H3M9 19a1.3 1.3 0 1 0 0-2.6 1.3 1.3 0 0 0 0 2.6M17 19a1.3 1.3 0 1 0 0-2.6 1.3 1.3 0 0 0 0 2.6" />,
    check: <path d="m5 12.5 4.5 4.5L19 7.5" />,
    chart: <path d="M4 20h16M6 20v-6M10 20V9M14 20v-8M18 20V5" />,
};

const Icono = ({ nombre }) => (
    <svg viewBox="0 0 24 24" aria-hidden="true">{ICONOS[nombre]}</svg>
);

/**
 * Capa de overlays del dashboard móvil, montada en <body> (portal).
 *
 * POR QUÉ EXISTE (bug 10/08/2026: "el buscador queda tapado por el header"):
 * este componente se pinta dentro de `<main>` → `<div className="relative z-10">`
 * del Layout, y ese `z-index:10` crea un CONTEXTO DE APILADO que queda por debajo
 * del header (`relative z-30`). Consecuencia: un `position:fixed; z-index:50>` de
 * acá adentro no puede tapar el header NUNCA (el z-index es relativo a su contexto),
 * así que la franja superior de la pantalla completa —la barra con la flecha y el
 * input de búsqueda— quedaba escondida detrás del header y no había scroll que la
 * salvara (la capa es `fixed`).
 *
 * El portal saca la capa de ese contexto (queda al nivel de `#root`, z-index 50 >
 * 30 del header) y `md:hidden` la borra en ≥768px: la regla de oro no se toca y,
 * de paso, un overlay abierto en <768px ya no puede "filtrarse" al escritorio al
 * agrandar la ventana.
 *
 * `top` (alto REAL del header, medido con el DOM) deja la pantalla completa JUSTO
 * debajo del header: el input queda siempre visible, sin scroll.
 */
const CapaMovil = ({ top = 0, children }) => createPortal(
    <div className="ub-admin ub-capa md:hidden"
        style={{ '--ub-capa-top': `${top}px` }}>
        {children}
    </div>,
    document.body,
);

/**
 * Texto de la cifra de un porcentaje del mes: si la consulta falló dice "s/d" (nunca
 * un 0 falso), mientras carga un punto y, si no, el porcentaje ya formateado.
 * Misma regla que el componente `Kpi`, para las cifras tocables de una tarjeta doble.
 */
const cifraMes = (error, cargando, valor) => (
    error ? 's/d' : cargando ? '·' : formatPorcentaje(valor)
);

/** "$186.000" (o "" si el valor no es un número: nunca "$NaN"). */
const precioCLP = (v) => {
    const n = Number(v);
    if (!isFinite(n)) return '';
    return new Intl.NumberFormat('es-CL', {
        style: 'currency', currency: 'CLP', maximumFractionDigits: 0,
    }).format(n);
};

/**
 * "mié 7 oct" en el calendario de Chile.
 * Sin argumento = HOY (la fecha de arriba de los KPIs); con una fecha 'YYYY-MM-DD' =
 * ese día (el rótulo del día elegido en la rejilla de "Asistencia").
 */
const fechaCorta = (valor) => {
    const fecha = valor ? fechaSolaAInstante(valor) : new Date();
    const s = new Intl.DateTimeFormat('es-CL', {
        timeZone: 'America/Santiago', weekday: 'short', day: 'numeric', month: 'short',
    }).format(fecha);
    return s.replace(/\./g, '').replace(',', '');
};

/** "hace 12 min" / "hace 2 h" / "ayer" — antigüedad (misma definición que el util). */
const haceCuanto = (valor) => textoHace(valor);

/**
 * Motivo legible de una promesa rechazada (una llamada que falló).
 * Regla del panel: el error va A LA VISTA con su motivo; nunca un 0 disfrazado de dato.
 */
const motivoError = (resultado) => resultado?.reason?.response?.data?.detail
    || (resultado?.reason?.response?.status
        ? `HTTP ${resultado.reason.response.status}` : resultado?.reason?.message)
    || 'No se pudo cargar';

/** Píldora de estado del alumno en la ficha rápida (plan y días que le quedan). */
const estadoAlumno = (membresia) => {
    if (!membresia) return { clase: 'bad', texto: 'Sin plan' };
    const dias = membresia.dias_restantes;
    if (dias === null || dias === undefined) return { clase: 'warn', texto: 'Sin vencimiento' };
    if (dias <= 0) return { clase: 'bad', texto: 'Vence hoy' };
    if (dias <= 5) return { clase: 'warn', texto: `Vence en ${dias} d` };
    return { clase: 'ok', texto: 'Al día' };
};

/** "31 oct" del vencimiento (o "—" si no hay dato). */
const fechaVencimiento = (valor) => {
    if (!valor) return '—';
    const d = new Date(valor);
    if (isNaN(d.getTime())) return '—';
    return new Intl.DateTimeFormat('es-CL', {
        timeZone: 'America/Santiago', day: 'numeric', month: 'short',
    }).format(d).replace('.', '');
};

/** "hoy" / "ayer" / "hace 18 d" de la última asistencia (fecha del día chileno). */
const ultimaVisita = (fecha) => {
    const dia = fecha ? String(fecha).slice(0, 10) : '';
    if (!dia) return '—';
    const dias = Math.round((Date.parse(hoyChileStr()) - Date.parse(dia)) / 86400000);
    if (!isFinite(dias) || dias < 0) return '—';
    if (dias === 0) return 'hoy';
    if (dias === 1) return 'ayer';
    return `hace ${dias} d`;
};

/**
 * Tarjeta KPI. Regla del panel: si el endpoint falló se muestra "s/d" + el motivo
 * (nunca un 0 falso, que en un panel de caja se lee como "no entró plata").
 *
 * `chevron` marca las que ABREN una pantalla (en vez de navegar a otra sección) y
 * `testid` permite distinguir dos tarjetas que usan el mismo ícono.
 *
 * A1: SIN `onClick` la tarjeta es INFORMATIVA y se pinta como `<div>` — no es un botón,
 * no lleva el cursor de enlace (`.ub-admin button { cursor: pointer }`) y el teclado no
 * la enfoca. Con `onClick` sigue siendo el botón de siempre.
 */
const Kpi = ({ clase, icono, label, valor, sub, nota, error, cargando, dinero, pulso, onClick,
    chevron, testid }) => {
    const Etiqueta = onClick ? 'button' : 'div';
    return (
        <Etiqueta
            {...(onClick ? { type: 'button', 'aria-label': label } : {})}
            className={`kpi ${clase}`} onClick={onClick}
            data-testid={testid || `kpi-${icono}`}>
            {pulso && <span className="pulse" />}
            <span className="kpi-top">
                <span className="chip"><Icono nombre={icono} /></span>
                <span className="kpi-label">{label}</span>
                {chevron && <span className="kpi-go" aria-hidden="true">›</span>}
            </span>
            <span>
                <span className="kpi-val">
                    <b className={`num${dinero ? ' money' : ''}`}>
                        {error ? 's/d' : cargando ? '·' : dinero && valor != null ? precioCLP(valor) : (valor ?? 'n/d')}
                    </b>
                </span>
                {error
                    ? <span className="kpi-error">{error}</span>
                    : <><span className="kpi-sub">{sub}</span>
                        {nota && (
                            <span className="kpi-sub" style={{ display: 'block' }}
                                data-testid="kpi-nota">{nota}</span>
                        )}</>}
            </span>
        </Etiqueta>
    );
};

/**
 * Dashboard del admin para <768px (mockup admin-mobile-mockup.html) con datos REALES.
 *
 * No reemplaza ninguna pantalla: resume y enlaza a las que ya existen (Pendientes,
 * Asistencia, Supervisión, Alumnos, Bazar). Los datos salen de los MISMOS endpoints que
 * usa el panel de escritorio. "Ingresos de hoy" sale de los cobros de
 * `GET /admin/pagos-del-dia` (la MISMA fuente que la lista que abre la tarjeta), no de
 * la caja de `GET /finanzas/resumen-hoy`.
 *
 * Bloques: KPIs (A), accesos rápidos (B), "En revisión" (C), "Asistencia de hoy" (D) y
 * buscador de alumnos (E).
 */
/**
 * Tarjeta móvil + su detalle como HOJA INFERIOR (bottom sheet).
 *
 * Al tocar la tarjeta, el detalle sube sobre la pantalla en una hoja fija con
 * scrim y botón Cerrar (mismo patrón que el comprobante), sin empujar ni hacer
 * scroll en la página. El contenido se monta por portal a <body> para quedar
 * sobre el header del Layout.
 */
const TarjetaMovilConPanel = ({
    abierto, panel, children, titulo, subtitulo, onCerrar,
}) => {
    useEffect(() => {
        if (!abierto) return undefined;
        const onKey = (e) => { if (e.key === 'Escape' && onCerrar) onCerrar(); };
        window.addEventListener('keydown', onKey);
        return () => window.removeEventListener('keydown', onKey);
    }, [abierto, onCerrar]);

    return (
        <>
            {children}
            {abierto && panel ? createPortal(
                <div className="ub-admin ub-capa md:hidden"
                    data-testid="hoja-inferior-movil">
                    <div className="scrim" onClick={onCerrar} />
                    <section className="sheet" role="dialog" aria-modal="true"
                        aria-label={titulo || 'Detalle'}>
                        <div className="sheet-grab" />
                        {titulo && (
                            <div className="sheet-head">
                                <div>
                                    <h3>{titulo}</h3>
                                    {subtitulo && <small>{subtitulo}</small>}
                                </div>
                                <button type="button" className="close-x"
                                    onClick={onCerrar} aria-label="Cerrar">✕</button>
                            </div>
                        )}
                        <div className="sheet-body">{panel}</div>
                        <div className="sheet-foot una">
                            <button type="button" className="btn primary"
                                onClick={onCerrar}>Cerrar</button>
                        </div>
                    </section>
                </div>,
                document.body,
            ) : null}
        </>
    );
};

const InicioMobileAdmin = ({ resumenAdmin }) => {
    const navigate = useNavigate();
    const { tenant_id } = useAuth();

    // ── KPIs: un dato por tarjeta y error POR BLOQUE ─────────────────────────
    // Si un endpoint falla, ESA tarjeta dice "s/d" con el motivo y las demás siguen
    // mostrando su número real (mismo criterio que el panel ≥768px).
    // `errores.vouchers` es el único error de ESTA carga: la cola de comprobantes ("En
    // revisión" y la fila "Solicitudes pendientes"). El resto de las cifras salen de
    // `resumenAdmin` (useResumenAdmin) y de sus propios hooks.
    const [errores, setErrores] = useState({ vouchers: '' });

    // Vouchers pendientes: el MISMO listado que alimenta la pantalla Pendientes.
    const [vouchers, setVouchers] = useState([]);

    // ── G. Bazar (indicador en el acceso rápido + pantalla con DOS pestañas) ──
    // El indicador y la lista usan el MISMO listado que la pantalla Pedidos del admin
    // (`GET /pedidos?estado=validado`): validados que aún nadie retiró.
    const [pedidos, setPedidos] = useState([]);
    const [pedidosError, setPedidosError] = useState('');
    // Pedidos del Bazar ESPERANDO CONFIRMACIÓN (estado "pendiente"). Antes no se pedían en
    // esta pantalla: el alumno compraba, la campana avisaba "PEDIDO NUEVO (BAZAR)" y la
    // tarjeta "En revisión" seguía en 0 porque sólo contaba los vouchers de plan.
    const [pedidosPendientes, setPedidosPendientes] = useState([]);
    const [pedidosPendientesError, setPedidosPendientesError] = useState('');
    const [listaPedidos, setListaPedidos] = useState(false);   // pantalla abierta
    const [pedidosCargando, setPedidosCargando] = useState(false);
    const [informados, setInformados] = useState({});          // {pedido_id: fecha}
    // Pestaña activa del Bazar: 'catalogo' (la pantalla de productos, default) | 'entrega'.
    const [bazarTab, setBazarTab] = useState(TAB_INICIAL);
    // Vista previa del aviso al comprador: { pedido, cargando, preview, error, enviando }.
    const [aviso, setAviso] = useState(null);
    // Entrega por CÓDIGO DE RETIRO: el admin lo ESCRIBE (la tarjeta del pedido no lo
    // muestra: el código es del alumno), el botón abre el modal compartido y la última
    // entrega queda a la vista para confirmarla en voz alta.
    const [codigoEntrega, setCodigoEntrega] = useState('');
    const [entregaAbierta, setEntregaAbierta] = useState(false);
    const [ayudaCodigo, setAyudaCodigo] = useState('');
    const [ultimaEntrega, setUltimaEntrega] = useState(null);

    const cargarKpis = useCallback(async () => {
        // Sólo lo que ESTA pantalla pinta: la cola de comprobantes ("En revisión" y la
        // fila "Solicitudes pendientes") y los pedidos del Bazar (indicador del acceso
        // rápido + pantalla). Los vencimientos salen del hook compartido
        // `useVencimientosInminentes` (la MISMA consulta del escritorio); reportes y
        // `finanzas/resumen-hoy` se pidieron acá durante un tiempo sin que nadie
        // leyera su resultado (el resumen del escritorio y `resumenAdmin` ya traen
        // esas cifras), así que se retiraron.
        const [rVouchers, rPedidos, rPendientes] = await Promise.allSettled([
            // Solicitudes de plan CON COMPROBANTE (transferencia): esperan validación
            // manual y son parte de "En revisión". Las de pago ONLINE (sin voucher) se
            // resuelven solas (webhook / expiran a las 24 h) y no entran acá.
            api.get('/api/v1/solicitudes/pendientes', { params: { solo_con_voucher: true } }),
            // Pedidos validados sin retirar: el indicador del Bazar (y su pantalla).
            api.get('/api/v1/pedidos', { params: { estado: 'validado' } }),
            // Pedidos PENDIENTES CON COMPROBANTE (transferencia): esperan validación manual y
            // son parte de "En revisión". Los pendientes SIN voucher son pagos ONLINE que se
            // resuelven solos (webhook / auto-rechazo) y no entran acá (Parte I).
            api.get('/api/v1/pedidos', { params: { estado: 'pendiente', solo_con_voucher: true } }),
        ]);

        const motivo = motivoError;

        const errs = { vouchers: '' };

        if (rVouchers.status === 'fulfilled') {
            setVouchers(Array.isArray(rVouchers.value.data) ? rVouchers.value.data : []);
        } else {
            errs.vouchers = motivo(rVouchers);
        }

        if (rPedidos.status === 'fulfilled') {
            // Sólo los que de verdad esperan retiro (la misma regla que la pantalla).
            setPedidos((Array.isArray(rPedidos.value.data) ? rPedidos.value.data : [])
                .filter(esListoParaEntrega));
            setPedidosError('');
        } else {
            setPedidos([]);
            setPedidosError(motivo(rPedidos));
        }

        if (rPendientes.status === 'fulfilled') {
            setPedidosPendientes(Array.isArray(rPendientes.value.data) ? rPendientes.value.data : []);
            setPedidosPendientesError('');
        } else {
            setPedidosPendientes([]);
            setPedidosPendientesError(motivo(rPendientes));
        }

        setErrores(errs);
    }, []);

    useEffect(() => {
        cargarKpis();
    }, [cargarKpis]);

    // Vencimientos de los próximos 7 días: MISMA consulta (mismos parámetros y misma
    // caché) que el Dashboard de escritorio, así los dos pintan el mismo número.
    const vencimientosQ = useVencimientosInminentes(tenant_id, 7);
    const vencimientosError = vencimientosQ.error
        ? (vencimientosQ.error?.response?.data?.detail || 'No se pudo cargar el dato')
        : '';
    const planesPorVencer = vencimientosQ.data
        ? (Number(vencimientosQ.data.total_vencimientos) || 0) : null;
    // "Planes vencidos" (los que YA vencieron, distinto de los inminentes de arriba):
    // MISMO hook y MISMA caché que el chip "Vencidos (N)" de Fidelización y la tarjeta
    // del Dashboard. Total 0 -> no se dibuja; si el endpoint falla, se omite la tarjeta
    // y el resto del inicio sigue igual (no se bloquea ninguna otra).
    const vencidosQ = useVencidos(tenant_id);
    const planesVencidos = resumenPlanesVencidos(vencidosQ.data);

    const hayVouchers = vouchers.length > 0;
    // "En revisión" = todo lo que espera una DECISIÓN del admin: el voucher de un plan y el
    // pedido del Bazar recién creado (estado "pendiente"). Si falla cualquiera de las dos
    // fuentes el badge dice "s/d" (no un total incompleto).
    const hayPedidosPendientes = pedidosPendientes.length > 0;
    const errorRevision = errores.vouchers || pedidosPendientesError;
    const totalRevision = vouchers.length + pedidosPendientes.length;

    // ── C. "En revisión": revisar el comprobante y aprobar/rechazar ──────────
    const [revision, setRevision] = useState(null);      // voucher abierto (objeto)
    const [motivoRechazo, setMotivoRechazo] = useState('');
    const [procesando, setProcesando] = useState(false);
    const [ampliado, setAmpliado] = useState(false);     // comprobante a pantalla completa
    const [toast, setToast] = useState(null);            // { texto, error }
    // El documento se pide CON token al endpoint de solicitudes (blob), nunca por su URL.
    const voucherDoc = useDocumentoAutenticado({
        previewUrl: revision ? `/api/v1/solicitudes/${revision.id}/voucher?inline=1` : '',
        nombreFallback: revision ? `voucher_${revision.id}` : 'voucher',
    });

    // ── D. Asistencia de hoy: UNA tarjeta; el detalle vive en /admin/asistencia ──
    // Mismo hook y mismo util puro que el Dashboard de escritorio. No se duplica el
    // cálculo de contadores ni se pide el listado de alumnos en el celular.
    const clasesQ = useClasesAsistenciaHoy({ autoRefrescoMs: 45_000 });
    const clases = clasesQ.data || [];
    const clasesError = clasesQ.isError
        ? (clasesQ.error?.response?.data?.detail || 'No se pudieron cargar las clases de hoy')
        : '';
    const contadoresAsistencia = contadoresDeClases(clases);
    const asistenciaHoy = clasesQ.data ? contadoresAsistencia.asistieron : null;
    // Clases sin coach que todavía se pueden cubrir (las terminadas no cuentan): la MISMA
    // regla (`sinCoachPorCubrir`) que las filas del panel que abre este aviso.
    const clasesSinCoach = clases.filter(sinCoachPorCubrir).length;
    // Fecha del día chileno para el panel de Ocupación (mes en curso).
    const hoy = hoyChileStr();


    // ── E. Buscador de alumnos (ficha rápida) ───────────────────────────────
    const [buscador, setBuscador] = useState(false);
    const [consulta, setConsulta] = useState('');
    const [resultados, setResultados] = useState([]);
    const [alumnoSeleccionadoId, setAlumnoSeleccionadoId] = useState(null);
    const [buscando, setBuscando] = useState(false);
    const [errorBusqueda, setErrorBusqueda] = useState('');
    // Alto REAL del header del Layout (incluye la safe-area del iPhone): la pantalla
    // completa se ancla debajo para que el input no quede nunca escondido.
    const [altoHeader, setAltoHeader] = useState(0);

    useEffect(() => {
        if (!buscador) return;
        const medir = () => {
            const header = document.querySelector('header');
            setAltoHeader(header ? Math.round(header.getBoundingClientRect().height) : 0);
        };
        medir();
        window.addEventListener('resize', medir);
        window.addEventListener('orientationchange', medir);
        return () => {
            window.removeEventListener('resize', medir);
            window.removeEventListener('orientationchange', medir);
        };
    }, [buscador]);

    // Búsqueda con retardo (350 ms): no se dispara una consulta por cada tecla. Se pide
    // `con_membresia=true` para que el MISMO listado de Alumnos traiga plan, vencimiento,
    // créditos y última visita (extras opt-in: el resto del panel no los paga).
    useEffect(() => {
        const texto = consulta.trim();
        if (!buscador || texto.length < 2) {
            setResultados([]);
            setBuscando(false);
            setErrorBusqueda('');
            return undefined;
        }
        setBuscando(true);
        const t = setTimeout(async () => {
            try {
                const res = await api.get('/api/v1/usuarios/', {
                    params: { rol: 'alumno', buscar: texto, limit: 20, con_membresia: true },
                });
                setResultados(Array.isArray(res.data) ? res.data : []);
                setErrorBusqueda('');
            } catch (err) {
                setResultados([]);
                setErrorBusqueda(err.response?.data?.detail || 'No se pudo buscar alumnos');
            }
            setBuscando(false);
        }, 350);
        return () => clearTimeout(t);
    }, [consulta, buscador]);

    const avisar = (texto, error = false) => {
        setToast({ texto, error });
        setTimeout(() => setToast(null), 2600);
    };

    // ── C. Revisión de vouchers ─────────────────────────────────────────────
    // Aprobar/rechazar van al MISMO endpoint que usa la pantalla Pendientes; el backend
    // resuelve la suscripción, los créditos y la caja del día por su cuenta.
    const aprobar = async () => {
        if (!revision || procesando) return;
        setProcesando(true);
        try {
            await api.put(`/api/v1/solicitudes/${revision.id}/aprobar`);
            avisar(`Plan activado para ${revision.alumno_nombre}`);
            setRevision(null);
            setMotivoRechazo('');
            // El voucher aprobado cambia la caja del día y los pendientes: se recargan.
            cargarKpis();
        } catch (err) {
            avisar(err.response?.data?.detail || 'No se pudo aprobar la solicitud', true);
        }
        setProcesando(false);
    };

    const rechazar = async () => {
        if (!revision || procesando) return;
        const motivo = motivoRechazo.trim();
        if (!motivo) {
            avisar('Escribe el motivo del rechazo', true);
            return;
        }
        setProcesando(true);
        try {
            await api.put(`/api/v1/solicitudes/${revision.id}/rechazar`,
                null, { params: { motivo } });
            avisar(`Comprobante de ${revision.alumno_nombre} rechazado`);
            setRevision(null);
            setMotivoRechazo('');
            cargarKpis();
        } catch (err) {
            avisar(err.response?.data?.detail || 'No se pudo rechazar la solicitud', true);
        }
        setProcesando(false);
    };

    // "En revisión": abre la hoja con el comprobante del voucher (sin salir del Inicio).
    const abrirRevision = (solicitud) => {
        setRevision(solicitud || vouchers[0] || null);
        setMotivoRechazo('');
    };
    const cerrarRevision = () => {
        setRevision(null);
        setAmpliado(false);
        setMotivoRechazo('');
    };
    // Buscador: pantalla completa con ficha rápida (sin salir del Inicio).
    const abrirBuscador = () => {
        setBuscador(true);
        setErrorBusqueda('');
    };
    const cerrarBuscador = () => {
        setBuscador(false);
        setConsulta('');
        setAlumnoSeleccionadoId(null);
    };

    // ── F. "Alumnos nuevos y en prueba" (tarjeta + pantalla completa) ────────
    // El fetch y la pantalla viven en `useAlumnosPrueba` + `PanelAlumnosPrueba`:
    // la MISMA implementación la usa la ruta de escritorio `/admin/alumnos-prueba`.
    // Acá sólo se guarda si la capa está abierta y se refresca al abrirla.
    const prueba = useAlumnosPrueba();

    // ── Pagos del día (accordion del KPI "Ingresos de hoy") ──────────────────
    // Se abre y se cierra a mano: NO navega fuera del dashboard. El dato lo pide
    // el propio `PagosDelDia` (misma queryKey que el escritorio), así que acá no
    // hace falta el hook.
    const [mostrarPagos, setMostrarPagos] = useState(false);

    // ── "Pagos diferidos" (tarjeta + hoja inferior con la lista) ────────────
    // El resumen llena la tarjeta; la lista la pide el panel al abrirse. Con
    // cantidad 0 la tarjeta NO se dibuja.
    const [mostrarDiferidos, setMostrarDiferidos] = useState(false);
    const resumenDiferidosQ = useResumenPagosDiferidos();
    const diferidos = resumenTarjeta(resumenDiferidosQ.data);
    // "Nuevos del mes" (móvil): MISMA fuente y MISMO detalle que el Dashboard de
    // escritorio (`/kpis/desglose/alumnos`): creados en el mes, no migrados, con
    // pago real o plan Prueba. Abre una hoja inferior; no navega al padrón.
    const [anioNuevos, mesNuevos] = String(hoyChileStr()).split('-').map(Number);
    const desgloseNuevosMesQ = useDesgloseAlumnos({
        periodo: 'mes', year: anioNuevos, month: mesNuevos, excluir_migracion: true,
    });
    // Subtítulo de "Nuevos del mes": el MISMO subtítulo del escritorio, sobre el mismo
    // conjunto de nuevos (`pagaron` + `en_prueba` = la cifra de la tarjeta).
    const nuevosDelMes = desgloseNuevosMesQ.data || null;
    const subtituloNuevosMes = nuevosDelMes
        ? `${nuevosDelMes.pagaron ?? 0} pagaron plan · ${nuevosDelMes.en_prueba ?? 0} en prueba`
        : null;

    // ── "Requiere atención": sólo las filas con algo que hacer ────────────────
    // El riesgo sale de `resumenAdmin` (mismo contador de activos); con el modelo sin
    // reentrenar (`riesgoPendiente`) NO se pinta un 0 que parezca "nadie en riesgo".
    const alumnosEnRiesgo = (!resumenAdmin.riesgoPendiente && resumenAdmin.alumnosRiesgo > 0)
        ? resumenAdmin.alumnosRiesgo : 0;
    const hayAtencion = clasesSinCoach > 0
        || (planesPorVencer || 0) > 0
        || alumnosEnRiesgo > 0
        || totalRevision > 0
        || Boolean(errorRevision)
        || diferidos.requiereAtencion
        || Boolean(vencimientosError);

    // ── Paneles de Negocio del mes y Ocupación (mismos del escritorio) ────────
    // 'ingreso' | 'membresias' | 'mrr' | null; Ocupación tiene su propio estado.
    const [panelNegocio, setPanelNegocio] = useState(null);
    const [mostrarOcupacion, setMostrarOcupacion] = useState(false);
    const [mostrarAsistencia, setMostrarAsistencia] = useState(false);
    const [mostrarAlumnosActivos, setMostrarAlumnosActivos] = useState(false);
    const [mostrarNuevosMes, setMostrarNuevosMes] = useState(false);
    // Panel del aviso "N clases de hoy sin coach" (en vez de navegar a Asistencia, que sólo
    // lista clases con reservas).
    const [panelSinCoach, setPanelSinCoach] = useState(false);

    const [tarjeta, setTarjeta] = useState(false);       // pantalla abierta

    const abrirTarjeta = () => {
        setTarjeta(true);
        prueba.recargar();
    };
    const cerrarTarjeta = () => setTarjeta(false);

    // ── G. Bazar: pantalla con pestañas + aviso MANUAL al comprador ──────────
    const hayPedidos = pedidos.length > 0;

    /**
     * Lista de pedidos validados sin retirar + la traza de los avisos manuales: UNA
     * definición, compartida por el abrir de la pantalla y el refresco tras una entrega
     * (el pedido entregado deja de estar "esperando retiro" y desaparece de la lista).
     * La traza alimenta el "Informado hace X" de todas las filas con UNA sola llamada.
     */
    const cargarPedidos = useCallback(async () => {
        setPedidosCargando(true);
        const [rPedidos, rTraza] = await Promise.allSettled([
            api.get('/api/v1/pedidos', { params: { estado: 'validado' } }),
            api.get('/api/v1/auditoria', {
                params: { accion: 'EMAIL_MANUAL', entidad: 'pedido', limit: 200 },
            }),
        ]);
        if (rPedidos.status === 'fulfilled') {
            setPedidos((Array.isArray(rPedidos.value.data) ? rPedidos.value.data : [])
                .filter(esListoParaEntrega));
            setPedidosError('');
        } else {
            setPedidos([]);
            setPedidosError(motivoError(rPedidos));
        }
        setInformados(rTraza.status === 'fulfilled' ? mapaInformados(rTraza.value.data) : {});
        setPedidosCargando(false);
    }, []);

    /**
     * Abre la sección Bazar en la pestaña que corresponda al acceso usado:
     * `acceso` = 'icono' (el ícono del acceso rápido -> Catálogo, la pantalla de siempre)
     * o 'badge' (el pulso con la cantidad -> Entregar pedido).
     */
    const abrirBazar = async (acceso = 'icono') => {
        setBazarTab(tabDelAcceso(acceso));
        setListaPedidos(true);
        await cargarPedidos();
    };

    /**
     * "Validar y entregar": el admin escribe el código que el alumno le muestra y el
     * modal COMPARTIDO (el único que llama al endpoint de entrega) lo valida y cierra.
     * Sin código no se abre nada —no hay qué validar— y el motivo queda en pantalla.
     */
    const abrirEntrega = (texto) => {
        const codigo = codigoParaValidar(texto ?? codigoEntrega);
        if (!puedeValidar(codigo)) {
            setAyudaCodigo(MSG_CODIGO_REQUERIDO);
            return;
        }
        setAyudaCodigo('');
        setCodigoEntrega(codigo);
        setEntregaAbierta(true);
    };

    /** Entrega OK: se confirma en pantalla, se limpia el campo y se refresca la lista. */
    const alEntregar = async (datos) => {
        setUltimaEntrega(datos);
        setCodigoEntrega('');
        await cargarPedidos();
    };

    const cerrarBazar = () => {
        setListaPedidos(false);
        setAviso(null);
        setEntregaAbierta(false);
    };

    /** Tocar un pedido lleva a la pantalla de PEDIDOS (no a la ficha del alumno). */
    const irAPedido = () => navigate('/admin/pedidos');

    // Vista previa NO editable del aviso de retiro: el HTML lo arma el backend con los
    // datos reales del pedido (misma función que el envío). Es un correo ADICIONAL a la
    // campana automática `pedido_validado`, no la reemplaza ni la duplica.
    //
    // La petición va CON PLAZO y siempre termina en un desenlace: si el backend no
    // responde a tiempo, la hoja muestra el motivo + "Reintentar" (nunca se queda en
    // "Armando el correo…"). Es un GET sin efectos secundarios: reintentar es seguro.
    const abrirAviso = async (pedido) => {
        setAviso({ pedido, cargando: true, preview: null, error: '', enviando: false });
        const res = await cargarPreviewAviso(
            () => api.get(`/api/v1/pedidos/${pedido.id}/aviso-retiro/preview`));
        setAviso({
            pedido, cargando: false, enviando: false,
            preview: res.preview, error: res.error,
        });
    };

    const enviarAviso = async () => {
        if (!aviso?.pedido || aviso.enviando) return;
        setAviso((a) => ({ ...a, enviando: true }));
        try {
            const { data } = await api.post(`/api/v1/pedidos/${aviso.pedido.id}/aviso-retiro`);
            if (data?.exito) {
                if (data.informado_en) {
                    setInformados((prev) => ({ ...prev, [aviso.pedido.id]: data.informado_en }));
                }
                avisar(data.ya_enviado
                    ? 'Ese aviso ya se había enviado hoy'
                    : `Aviso enviado a ${aviso.pedido.alumno_nombre || 'el comprador'}`);
            } else {
                avisar(data?.detalle_error || 'No se pudo enviar el aviso', true);
            }
            setAviso(null);
        } catch (err) {
            avisar(err.response?.data?.detail || 'No se pudo enviar el aviso', true);
            setAviso((a) => (a ? { ...a, enviando: false } : a));
        }
    };

    return (
        <div className="ub-admin" data-testid="admin-inicio-movil">
            <div className="col">
                <p className="note" style={{ marginTop: 0, textAlign: 'left' }}>
                    {fechaCorta()} · resumen del día
                </p>

                {/* ── 1. REQUIERE ATENCIÓN: filas tocables, sólo las que tienen algo que
                    hacer. Si no hay nada pendiente (ni un error que avisar) el bloque NO
                    se dibuja. ─────────────────────────────────────────────────────── */}
                {hayAtencion && (
                    <section className="card" aria-labelledby="ub-atencion" data-testid="admin-atencion">
                        <div className="card-head">
                            <h2 id="ub-atencion">Requiere atención</h2>
                        </div>
                        {vencimientosError && (
                            <p className="empty-line" role="alert">
                                {vencimientosError}
                                <button type="button" className="btn ghost small"
                                    onClick={() => vencimientosQ.refetch()}>
                                    Reintentar
                                </button>
                            </p>
                        )}
                        <div className="atencion">
                            {clasesSinCoach > 0 && (
                                <button type="button" className="atencion-fila"
                                    data-testid="aviso-clases-sin-coach-movil"
                                    aria-label={`${clasesSinCoach} ${clasesSinCoach === 1 ? 'clase' : 'clases'} de hoy sin coach, ver las clases y asignar coach`}
                                    onClick={() => setPanelSinCoach(true)}>
                                    <span>
                                        {clasesSinCoach} {clasesSinCoach === 1 ? 'clase' : 'clases'} de hoy sin coach
                                    </span>
                                    <span className="atencion-ir">Revisar</span>
                                </button>
                            )}
                            {(planesPorVencer || 0) > 0 && (
                                <button type="button" className="atencion-fila"
                                    data-testid="aviso-vencimientos-movil"
                                    aria-label={`Próximos 7 días: ${planesPorVencer} ${planesPorVencer === 1 ? 'plan vence' : 'planes vencen'}, revisar en Fidelización`}
                                    onClick={() => navigate('/admin/fidelizacion?filtro=plan_urgente')}>
                                    <span>
                                        {planesPorVencer} {planesPorVencer === 1 ? 'plan vence' : 'planes vencen'} en los próximos 7 días
                                    </span>
                                    <span className="atencion-ir">Revisar</span>
                                </button>
                            )}
                            {alumnosEnRiesgo > 0 && (
                                <button type="button" className="atencion-fila"
                                    data-testid="aviso-alumnos-en-riesgo-movil"
                                    onClick={() => navigate('/admin/fidelizacion?filtro=riesgo_activos')}>
                                    <span>
                                        {alumnosEnRiesgo} {alumnosEnRiesgo === 1 ? 'alumno en riesgo' : 'alumnos en riesgo'}
                                    </span>
                                    <span className="atencion-ir">Revisar</span>
                                </button>
                            )}
                            {(totalRevision > 0 || errorRevision) && (
                                <button type="button" className="atencion-fila"
                                    data-testid="aviso-solicitudes-pendientes-movil"
                                    onClick={() => navigate('/admin/pendientes')}>
                                    <span>
                                        {errorRevision
                                            ? 'Solicitudes pendientes: s/d'
                                            : `${totalRevision} ${totalRevision === 1 ? 'solicitud pendiente' : 'solicitudes pendientes'}`}
                                        <span className="atencion-sub">
                                            {errorRevision
                                                ? 'No se pudieron contar los pendientes'
                                                : (
                                                    <>
                                                        {vouchers.length} {vouchers.length === 1 ? 'comprobante de plan' : 'comprobantes de plan'}
                                                        {' · '}{pedidosPendientes.length} {pedidosPendientes.length === 1 ? 'pedido del Bazar' : 'pedidos del Bazar'}
                                                    </>
                                                )}
                                        </span>
                                    </span>
                                    <span className="atencion-ir">Revisar</span>
                                </button>
                            )}
                            {diferidos.requiereAtencion && (
                                <button type="button" className="atencion-fila"
                                    data-testid="aviso-diferidos-vencidos-movil"
                                    onClick={() => setMostrarDiferidos(true)}>
                                    <span>
                                        {diferidos.venceHoy > 0 && (
                                            <span className="atencion-aviso"
                                                data-testid="diferidos-vence-hoy-movil">
                                                {diferidos.textoVenceHoy}
                                            </span>
                                        )}
                                        {diferidos.venceHoy > 0 && diferidos.vencidos > 0 && <br />}
                                        {diferidos.vencidos > 0 && (
                                            <span className="atencion-rojo"
                                                data-testid="diferidos-vencidos-texto-movil">
                                                {diferidos.textoPagosVencidos}
                                            </span>
                                        )}
                                    </span>
                                    <span className="atencion-ir">Revisar</span>
                                </button>
                            )}
                        </div>
                    </section>
                )}

                {/* ── 2. HOY: 2 tarjetas ─────────────────────────────────────
                    Asistencia e ingresos del día. ─────────────────────────────── */}
                <section className="kpis" aria-label="Resumen de hoy">
                    <Kpi
                        clase="k-venc" icono="users" label="Asistencia de hoy"
                        valor={asistenciaHoy}
                        error={clasesError} cargando={clasesQ.isPending}
                        sub={contadoresAsistencia.reservaron > 0
                            ? `Hoy · ${contadoresAsistencia.asistieron} de ${contadoresAsistencia.reservaron} marcados${contadoresAsistencia.sinMarcar > 0 ? ` · ${contadoresAsistencia.sinMarcar} sin marcar` : ''}`
                            : 'Hoy · sin reservas registradas'}
                        chevron onClick={() => navigate('/admin/asistencia')}
                    />
                    <TarjetaMovilConPanel
                        abierto={mostrarPagos}
                        titulo="Ingresos del día (bruto)"
                        subtitulo={`Día ${resumenAdmin.periodoTexto || ''}`}
                        onCerrar={() => setMostrarPagos(false)}
                        panel={(
                            <KpiDesgloseModal
                                titulo="Ingresos del día (bruto)"
                                subtitulo={`Día ${resumenAdmin.periodoTexto || ''}`}
                                nota="Membresía + matrícula (transacciones) y pedidos de Bazar cobrados del día. Es BRUTO: no resta egresos. Misma fuente que Kpis."
                                endpoint="/api/v1/kpis/desglose/ingresos"
                                params={{ periodo: 'dia', fecha: hoyChileStr() }}
                                columnas={COLS_INGRESOS_DIA}
                                onCerrar={() => setMostrarPagos(false)}
                                enHojaInferior
                            />
                        )}>
                        <Kpi
                            clase="k-caja" icono="caja" label="Ingresos del día (bruto)" dinero
                            valor={resumenAdmin.ingresosHoy ?? null}
                            error={resumenAdmin.errores.pagosDia}
                            cargando={resumenAdmin.cargando || resumenAdmin.pagosDiaCargando}
                            sub={resumenAdmin.cobrosHoy == null
                                ? 'Hoy · desglose del día'
                                : `Hoy · ${resumenAdmin.cobrosHoy} ${resumenAdmin.cobrosHoy === 1 ? 'movimiento' : 'movimientos'} (membresía + matrícula + Bazar)`}
                            chevron onClick={() => setMostrarPagos((v) => !v)}
                        />
                    </TarjetaMovilConPanel>
                </section>

                {/* ── Accesos rápidos ─────────────────────────────────────── */}
                <nav className="apps" aria-label="Accesos rápidos">
                    <button type="button" className="app a-search" onClick={abrirBuscador}>
                        <span className="ico"><Icono nombre="search" /></span>Alumnos
                    </button>
                    <button type="button" className="app a-fid"
                        onClick={() => navigate('/admin/fidelizacion')}>
                        <span className="ico"><Icono nombre="heart" /></span>Fidelización
                    </button>
                    <button type="button" className={`app a-baz${hayPedidos ? ' alive' : ''}`}
                        onClick={() => abrirBazar('icono')} data-testid="app-bazar"
                        aria-label={hayPedidos
                            ? `Bazar: ${pedidos.length} ${pedidos.length === 1 ? 'pedido listo' : 'pedidos listos'} para entrega`
                            : 'Bazar'}>
                        {/* Mismo pulso que "Vouchers por aprobar" + la cantidad de
                            pedidos validados que aún nadie retiró. */}
                        {hayPedidos && <span className="pulse" />}
                        <span className="ico">
                            <Icono nombre="cart" />
                            {/* El ÍCONO abre el Catálogo (la pantalla que se había
                                perdido); el BADGE con la cantidad es un atajo directo a
                                "Entregar pedido" (lo que el pulso anuncia). La vía
                                accesible son las DOS pestañas de la pantalla, no este
                                atajo: por eso el badge va con aria-hidden. */}
                            {hayPedidos && (
                                <span className="tag"
                                    aria-hidden="true"
                                    onClick={(e) => {
                                        e.stopPropagation();
                                        void abrirBazar('badge');  // fire-and-forget: `cargarPedidos` pinta `pedidosError`
                                    }}>
                                    {pedidos.length}
                                </span>
                            )}
                        </span>Bazar
                        {/* A5.3: lo que antes sólo decía el `title=` del badge va como TEXTO
                            visible (en un teléfono no hay hover y el aviso desaparecía). */}
                        {hayPedidos && (
                            <span className="app-sub">{pedidos.length} por entregar</span>
                        )}
                    </button>
                    <button type="button" className="app a-rep"
                        onClick={() => navigate('/admin/reportes')}
                        data-testid="app-reportes">
                        <span className="ico"><Icono nombre="chart" /></span>Reportes
                    </button>
                </nav>


                {/* ── 3. PLATA DEL MES: la plata del mes en curso. "Pagos diferidos por
                    cobrar" NO es ingreso (es plata que falta cobrar) y se oculta con
                    cantidad 0. ─────────────────────────────────────────────────── */}
                <section className="card" aria-labelledby="ub-negocio" data-testid="admin-negocio">
                    <div className="card-head">
                        <h2 id="ub-negocio">Plata del mes</h2>
                        <span className="badge">parcial</span>
                    </div>
                    <div className="kpis">
                        <TarjetaMovilConPanel
                            abierto={panelNegocio === 'ingreso'}
                            titulo="Ingreso neto del mes"
                            subtitulo={resumenAdmin.periodoTexto || ''}
                            onCerrar={() => setPanelNegocio(null)}
                            panel={(
                                <KpiDesgloseModal
                                    titulo="Ingreso neto del mes"
                                    subtitulo={resumenAdmin.periodoTexto || ''}
                                    nota="Ingresos menos egresos registrados en Finanzas durante el mes (caja neta). Misma fuente que Kpis."
                                    endpoint="/api/v1/kpis/desglose/ingresos"
                                    params={{ periodo: 'mes', year: resumenAdmin.periodoAnio, month: resumenAdmin.periodoMes }}
                                    columnas={COLS_INGRESOS_MES}
                                    onCerrar={() => setPanelNegocio(null)}
                                    enHojaInferior
                                />
                            )}>
                            <Kpi
                                clase="k-caja" icono="caja" label="Ingreso neto del mes" dinero
                                valor={resumenAdmin.ingresoMes?.total_clp ?? null}
                                error={resumenAdmin.ingresoMesError}
                                cargando={resumenAdmin.ingresoMesCargando}
                                sub={`Mes en curso · ${resumenAdmin.ingresoMes?.cantidad ?? 0} movimientos (ingresos − egresos)`}
                                chevron
                                onClick={() => setPanelNegocio((v) => (v === 'ingreso' ? null : 'ingreso'))}
                            />
                        </TarjetaMovilConPanel>
                        <TarjetaMovilConPanel
                            abierto={panelNegocio === 'mrr'}
                            titulo="MRR de hoy (mensualizado)"
                            subtitulo={`Corte ${resumenAdmin.mrr?.fecha || resumenAdmin.hoy || hoyChileStr()}`}
                            onCerrar={() => setPanelNegocio(null)}
                            panel={(
                                <KpiDesgloseModal
                                    titulo="MRR de hoy (mensualizado)"
                                    subtitulo={`Corte ${resumenAdmin.mrr?.fecha || resumenAdmin.hoy || hoyChileStr()}`}
                                    nota="MRR CONFIRMADO: suscripciones comerciales vigentes hoy con pago o transacción asociada. El MRR estimado (cargas sin cobro a precio de lista) va aparte y no se suma."
                                    endpoint="/api/v1/kpis/desglose/mrr"
                                    params={{ fecha: resumenAdmin.hoy || hoyChileStr() }}
                                    columnas={COLS_MRR}
                                    onCerrar={() => setPanelNegocio(null)}
                                    enHojaInferior
                                />
                            )}>
                            <Kpi
                                clase="k-activos" icono="chart" label="MRR de hoy (mensualizado)" dinero
                                valor={resumenAdmin.mrr?.total_clp ?? null}
                                error={resumenAdmin.mrrError}
                                cargando={resumenAdmin.mrrCargando}
                                sub={`Confirmado al ${resumenAdmin.mrr?.fecha || resumenAdmin.hoy || hoyChileStr()} · ${resumenAdmin.mrr?.alumnos ?? 0} planes`}
                                chevron
                                onClick={() => setPanelNegocio((v) => (v === 'mrr' ? null : 'mrr'))}
                            />
                        </TarjetaMovilConPanel>
                        <TarjetaMovilConPanel
                            abierto={panelNegocio === 'membresias'}
                            onCerrar={() => setPanelNegocio(null)}
                            panel={(
                                <PanelMembresiasMes
                                    ranking={resumenAdmin.membresiasMes}
                                    cargando={resumenAdmin.membresiasMesCargando}
                                    error={resumenAdmin.membresiasMesError}
                                    onCerrar={() => setPanelNegocio(null)}
                                />
                            )}>
                            <Kpi
                                clase="k-vouch" icono="users" label="Membresías vendidas"
                                valor={resumenAdmin.membresiasMes?.total_altas ?? null}
                                error={resumenAdmin.membresiasMesError}
                                cargando={resumenAdmin.membresiasMesCargando}
                                sub={`Mes en curso · cargas sin cobro: ${resumenAdmin.membresiasMes?.cargas_sin_cobro ?? 0}`}
                                chevron
                                onClick={() => setPanelNegocio((v) => (v === 'membresias' ? null : 'membresias'))}
                            />
                        </TarjetaMovilConPanel>
                        <TarjetaMovilConPanel
                            abierto={panelNegocio === 'bazar'}
                            titulo="Ventas Bazar"
                            subtitulo={resumenAdmin.periodoTexto || ''}
                            onCerrar={() => setPanelNegocio(null)}
                            panel={(
                                <KpiDesgloseModal
                                    titulo="Ventas Bazar"
                                    subtitulo={resumenAdmin.periodoTexto || ''}
                                    nota="Pedidos de Bazar cobrados (validado/entregado) del mes. Misma fuente que Kpis."
                                    endpoint="/api/v1/kpis/desglose/bazar"
                                    params={{ periodo: 'mes', year: resumenAdmin.periodoAnio, month: resumenAdmin.periodoMes }}
                                    columnas={COLS_BAZAR}
                                    onCerrar={() => setPanelNegocio(null)}
                                    enHojaInferior
                                />
                            )}>
                            <Kpi
                                clase="k-venc" icono="cart" label="Ventas Bazar" dinero
                                valor={resumenAdmin.ventasBazar ?? null}
                                error={resumenAdmin.ventasBazarError}
                                cargando={resumenAdmin.ventasBazarCargando}
                                sub={`Mes en curso · ${resumenAdmin.ventasBazarPedidos ?? 0} pedidos cobrados`}
                                chevron onClick={() => setPanelNegocio((v) => (v === 'bazar' ? null : 'bazar'))}
                            />
                        </TarjetaMovilConPanel>
                        {/* "Pagos diferidos por cobrar": planes cargados con "Paga después"
                            que el alumno todavía no paga. El total NO es ingreso (no se suma
                            a "Ingreso neto del mes"): es plata que falta cobrar. Se oculta
                            con cantidad 0; el acento naranja y los vencidos en rojo avisan
                            que hay algo que revisar. */}
                        {diferidos.visible && (
                            <TarjetaMovilConPanel
                                abierto={mostrarDiferidos}
                                titulo="Pagos diferidos por cobrar"
                                subtitulo={diferidos.textoVencidos
                                    ? `${diferidos.alumnos} · ${diferidos.textoVencidos}`
                                    : diferidos.alumnos}
                                onCerrar={() => setMostrarDiferidos(false)}
                                panel={<PanelPagosDiferidos />}>
                                <Kpi
                                    clase="k-difer" icono="clock" label="Pagos diferidos por cobrar" dinero
                                    testid="kpi-pagos-diferidos"
                                    valor={resumenDiferidosQ.data?.total_clp ?? null}
                                    cargando={resumenDiferidosQ.isPending}
                                    sub={(
                                        <>
                                            {diferidos.alumnos}
                                            {diferidos.textoVencidos ? (
                                                <>
                                                    {' · '}
                                                    <span style={{ color: 'var(--ub-red)', fontWeight: 700 }}
                                                        data-testid="kpi-diferidos-vencidos">
                                                        {diferidos.textoVencidos}
                                                    </span>
                                                </>
                                            ) : null}
                                        </>
                                    )}
                                    chevron onClick={() => setMostrarDiferidos((v) => !v)}
                                />
                            </TarjetaMovilConPanel>
                        )}
                    </div>

                </section>

                {/* ── 4. ALUMNOS: la base del box y el embudo de prueba a plan. La cifra
                    de convertidos vive DENTRO de "Conversión prueba→plan" (ya no hay
                    tarjeta "Convertidos") y el riesgo está en "Requiere atención". ── */}
                <section className="card" aria-labelledby="ub-alumnos" data-testid="admin-alumnos-mock">
                    <div className="card-head">
                        <h2 id="ub-alumnos">Alumnos</h2>
                        <span className="live">Hoy + mes en curso</span>
                    </div>
                    <div className="kpis">
                        <TarjetaMovilConPanel
                            abierto={mostrarAlumnosActivos}
                            onCerrar={() => setMostrarAlumnosActivos(false)}
                            panel={(
                                <PanelAlumnosActivos
                                    resumen={resumenAdmin.alumnosActivosResumen}
                                    cargando={resumenAdmin.alumnosActivosCargando}
                                    error={resumenAdmin.alumnosActivosError}
                                    onCerrar={() => setMostrarAlumnosActivos(false)}
                                    onVerTodo={() => navigate('/admin/alumnos?estado=activo')}
                                />
                            )}>
                            <Kpi
                                clase="k-activos" icono="users" label="Alumnos activos"
                                valor={resumenAdmin.alumnosActivos}
                                error={resumenAdmin.errores.diario}
                                cargando={resumenAdmin.alumnosActivosCargando}
                                sub="Hoy · suscripciones vigentes (en vivo)"
                                chevron onClick={() => setMostrarAlumnosActivos((v) => !v)}
                            />
                        </TarjetaMovilConPanel>
                        <TarjetaMovilConPanel
                            abierto={mostrarNuevosMes}
                            titulo="Alumnos nuevos"
                            subtitulo={resumenAdmin.periodoTexto || ''}
                            onCerrar={() => setMostrarNuevosMes(false)}
                            panel={(
                                <KpiDesgloseModal
                                    titulo="Alumnos nuevos"
                                    subtitulo={resumenAdmin.periodoTexto || ''}
                                    nota="Alumnos dados de alta en el mes que no vienen de migración BoxMagic y pagaron membresía/matrícula o entraron al plan Prueba. Las cuentas de prueba no se cuentan."
                                    endpoint="/api/v1/kpis/desglose/alumnos"
                                    params={{ periodo: 'mes', year: anioNuevos, month: mesNuevos, excluir_migracion: true }}
                                    columnas={COLS_ALUMNOS}
                                    onCerrar={() => setMostrarNuevosMes(false)}
                                    enHojaInferior
                                />
                            )}>
                            <Kpi
                                clase="k-prueba" icono="users" label="Nuevos del mes"
                                valor={desgloseNuevosMesQ.data ? desgloseNuevosMesQ.data.total_cuadre : null}
                                error={desgloseNuevosMesQ.error ? 'No se pudo cargar' : ''} cargando={desgloseNuevosMesQ.isPending}
                                sub={subtituloNuevosMes || 'Mes en curso · pagaron membresía/matrícula o entraron al plan Prueba'}
                                chevron onClick={() => setMostrarNuevosMes(true)}
                            />
                        </TarjetaMovilConPanel>
                        <Kpi
                            clase="k-prueba wide" icono="chart" label="Conversión prueba→plan"
                            valor={resumenAdmin.conversionRate === null
                                ? null
                                : `${resumenAdmin.conversionRate}%`}
                            error={resumenAdmin.errores.mensual} cargando={resumenAdmin.cargando}
                            sub={`${resumenAdmin.conversionHint}${resumenAdmin.periodoTexto
                                ? ` · ${resumenAdmin.periodoTexto}` : ''}`}
                            chevron onClick={() => navigate(
                                `/admin/alumnos-convertidos?anio=${resumenAdmin.periodoAnio}&mes=${resumenAdmin.periodoMes}`)}
                        />
                        {/* "Planes vencidos": los que YA vencieron (los "Vencen en los
                            próximos 7 días" de "Requiere atención" son los que VAN a
                            vencer). La cifra es el `total` de `useVencidos`, el MISMO
                            número del chip "Vencidos (N)" de Fidelización; tocar la
                            tarjeta abre esa pantalla con ese filtro. Se oculta con 0 y,
                            si la consulta falla, no se dibuja. Va ancha (`wide`) porque
                            la grilla es de 2 columnas y la de Conversión ya ocupa la fila
                            entera: una media tarjeta dejaría un hueco al lado. */}
                        {planesVencidos.visible && (
                            <Kpi
                                clase={`k-vencidos wide${planesVencidos.conBeneficio > 0 ? ' beneficio' : ''}`}
                                icono="clock" label={TITULO_TARJETA_VENCIDOS}
                                testid="kpi-planes-vencidos"
                                valor={planesVencidos.total}
                                sub={planesVencidos.subtexto}
                                chevron onClick={() => navigate('/admin/fidelizacion?filtro=vencidos')}
                            />
                        )}
                    </div>
                </section>

                {/* ── 5. OPERACIÓN DEL MES: UNA sola tarjeta ("Asistencia y ocupación")
                    con las dos cifras; cada cifra abre SU hoja inferior. ───────── */}
                <section className="card" aria-labelledby="ub-operacion" data-testid="admin-ocupacion-mock">
                    <div className="card-head">
                        <h2 id="ub-operacion">Operación del mes</h2>
                        <span className="live">{resumenAdmin.periodoTexto
                            ? `mes en curso · ${resumenAdmin.periodoTexto}`
                            : 'mes en curso'}</span>
                    </div>
                    <div className="kpi wide doble">
                        <span className="doble-titulo">Asistencia y ocupación</span>
                        <p className="kpi-sub">
                            Asistencia real sobre cupo de las clases con asistencia marcada (mes en curso)
                        </p>
                        <div className="doble-grid">
                        <TarjetaMovilConPanel
                            abierto={mostrarOcupacion}
                            onCerrar={() => setMostrarOcupacion(false)}
                            panel={(
                                <PanelOcupacionConDatos
                                    anio={Number(hoy.slice(0, 4))}
                                    mes={Number(hoy.slice(5, 7))}
                                    onCerrar={() => setMostrarOcupacion(false)}
                                />
                            )}>
                            <button type="button" className="doble-cifra"
                                data-testid="cifra-ocupacion"
                                onClick={() => setMostrarOcupacion((v) => !v)}
                                aria-label={`Ocupación del mes: ${formatPorcentaje(resumenAdmin.ocupacionReal)}, ver el detalle por clase`}>
                                <span className="doble-label">Ocupación</span>
                                <b className="num">
                                    {cifraMes(resumenAdmin.errores.mensual, resumenAdmin.cargando, resumenAdmin.ocupacionReal)}
                                </b>
                                <span className="kpi-sub">
                                    {textoOcupacion(resumenAdmin.ocupacionReal, resumenAdmin.ocupacionDetalle?.clases_con_asistencia, resumenAdmin.ocupacionDetalle?.clases)}
                                </span>
                            </button>
                        </TarjetaMovilConPanel>
                        <TarjetaMovilConPanel
                            abierto={mostrarAsistencia}
                            onCerrar={() => setMostrarAsistencia(false)}
                            panel={(
                                <PanelAsistenciaReal
                                    valor={resumenAdmin.asistenciaReal}
                                    detalle={resumenAdmin.asistenciaDetalle}
                                    onCerrar={() => setMostrarAsistencia(false)}
                                />
                            )}>
                            <button type="button" className="doble-cifra"
                                data-testid="cifra-asistencia-real"
                                onClick={() => setMostrarAsistencia((v) => !v)}
                                aria-label={`Asistencia real del mes: ${formatPorcentaje(resumenAdmin.asistenciaReal)}, ver el detalle`}>
                                <span className="doble-label">Asistencia real</span>
                                <b className="num">
                                    {cifraMes(resumenAdmin.errores.mensual, resumenAdmin.cargando, resumenAdmin.asistenciaReal)}
                                </b>
                                <span className="kpi-sub">
                                    {textoOcupacion(resumenAdmin.asistenciaReal, resumenAdmin.asistenciaDetalle?.clases_con_asistencia, resumenAdmin.asistenciaDetalle?.clases_realizadas)}
                                </span>
                            </button>
                        </TarjetaMovilConPanel>
                        </div>
                    </div>
                </section>

                {/* ── 6. ALUMNOS DE PRUEBA: abre la MISMA pantalla compartida que la
                    ruta de escritorio `/admin/alumnos-prueba` (los que están en prueba
                    hoy/mes y los nuevos del mes). ─────────────────────────────── */}
                <section className="card" aria-labelledby="ub-prueba" data-testid="admin-prueba-movil">
                    <div className="card-head">
                        <h2 id="ub-prueba">Alumnos de prueba</h2>
                        <span className="live">Hoy + mes en curso</span>
                    </div>
                    <button type="button" className="atencion-fila"
                        onClick={abrirTarjeta}
                        aria-label="Ver los alumnos en prueba y los nuevos del mes">
                        <span>
                            {prueba.cargando
                                ? 'Consultando los alumnos de prueba…'
                                : `${prueba.enPrueba.length} ${prueba.enPrueba.length === 1 ? 'alumno en prueba' : 'alumnos en prueba'}`}
                            <span className="atencion-sub">
                                {prueba.errorPrueba
                                    ? prueba.errorPrueba
                                    : 'Toca para ver el detalle, invitar o reenviar el correo'}
                            </span>
                        </span>
                        <span className="atencion-ir">Ver</span>
                    </button>
                </section>

                {/* ── "En revisión": la cola de comprobantes del celular (en el
                    escritorio es la tabla "Solicitudes de plan pendientes"). Cuenta lo
                    MISMO que la fila "Solicitudes pendientes" de "Requiere atención":
                    comprobantes de plan con voucher + pedidos del Bazar con voucher. ── */}
                <section className="card" aria-labelledby="ub-revision" data-testid="admin-revision">
                    <div className="card-head">
                        <h2 id="ub-revision">
                            En revisión
                            <span className={`badge${totalRevision ? '' : ' ok'}`}>
                                {errorRevision ? 's/d' : totalRevision}
                            </span>
                        </h2>
                        {totalRevision > 0 && (
                            <button type="button" className="link"
                                onClick={() => navigate('/admin/pendientes')}>
                                Ver todas
                            </button>
                        )}
                    </div>

                    {errorRevision ? (
                        <p className="empty-line" role="alert">{errorRevision}</p>
                    ) : (!hayVouchers && !hayPedidosPendientes) ? (
                        <p className="empty-line">
                            <Icono nombre="check" />
                            Todo al día. Los comprobantes y pedidos nuevos aparecen acá.
                        </p>
                    ) : (
                        <>
                            {vouchers.slice(0, 2).map((v) => (
                                <button key={v.id} type="button" className="vrow"
                                    onClick={() => abrirRevision(v)}
                                    aria-label={`Revisar comprobante de ${v.alumno_nombre}`}>
                                    <span className="mini" aria-hidden="true">
                                        <i /><i /><i /><i />
                                    </span>
                                    <span>
                                        <span className="n" style={{ display: 'block' }}>{v.alumno_nombre}</span>
                                        <span className="p" style={{ display: 'block' }}>
                                            {v.plan_nombre} · {haceCuanto(v.created_at)}
                                        </span>
                                    </span>
                                    <span className="m">
                                        <b className="num">{precioCLP(v.precio_final ?? v.plan_precio)}</b>
                                        <span>Revisar</span>
                                    </span>
                                </button>
                            ))}

                            {/* Pedidos del Bazar esperando confirmación: la tarjeta ya no muestra
                                "0" cuando el alumno compró. Se revisan en la MISMA pantalla de
                                pendientes (pestaña Pedidos: ahí se valida —se genera el código
                                de retiro— o se rechaza con motivo), igual que los vouchers, que
                                llevan a la pestaña Solicitudes. */}
                            {pedidosPendientes.slice(0, 2).map((p) => (
                                <button key={`pedido-${p.id}`} type="button" className="vrow"
                                    onClick={() => navigate(rutaPendientes('pedidos'))}
                                    aria-label={`Revisar pedido de ${p.alumno_nombre || 'un alumno'}`}>
                                    <span className="mini" aria-hidden="true">
                                        <i /><i /><i /><i />
                                    </span>
                                    <span>
                                        <span className="n" style={{ display: 'block' }}>
                                            {p.alumno_nombre || 'Pedido del Bazar'}
                                        </span>
                                        <span className="p" style={{ display: 'block' }}>
                                            Pedido del Bazar · {p.producto_nombre || 'Producto'} ·{' '}
                                            {haceCuanto(p.fecha_pedido || p.updated_at)}
                                        </span>
                                    </span>
                                    <span className="m">
                                        <b className="num">{precioCLP(p.total)}</b>
                                        <span>Revisar</span>
                                    </span>
                                </button>
                            ))}

                            {pedidosPendientes.length > 2 && (
                                <button type="button" className="link"
                                    onClick={() => navigate(rutaPendientes('pedidos'))}>
                                    Ver los {pedidosPendientes.length} pedidos
                                </button>
                            )}
                        </>
                    )}
                </section>

                {/* ── Pagos del día: el panel vive arriba, debajo de la fila Hoy ── */}


            </div>

            {/* ── Capas del móvil (hojas, comprobante, toast y pantallas) ──
                Van por PORTAL a <body>: dentro de `<main>` el contexto de apilado
                del Layout (`relative z-10`) queda por debajo del header (z-30) y el
                buscador aparecía detrás del header. Ver `CapaMovil`. */}
            <CapaMovil top={altoHeader}>
            {/* ── Hoja inferior: revisar el comprobante (C) ─────────────── */}
            {revision && (
                <>
                    <div className="scrim" onClick={cerrarRevision} />
                    <section className="sheet" aria-label="Revisar comprobante">
                        <div className="sheet-grab" />
                        <div className="sheet-head">
                            <div>
                                <h3>Revisar comprobante</h3>
                                <small>
                                    {revision.alumno_nombre} · {revision.plan_nombre}
                                    {revision.descuento_pct ? ` · -${revision.descuento_pct}%` : ''}
                                </small>
                            </div>
                            <button type="button" className="close-x" onClick={cerrarRevision}
                                aria-label="Cerrar">✕</button>
                        </div>
                        <div className="sheet-body">
                            {voucherDoc.preview.loading ? (
                                <p className="empty-line">Cargando el comprobante…</p>
                            ) : voucherDoc.preview.error ? (
                                <div className="empty-line" role="alert" style={{ flexWrap: 'wrap' }}>
                                    <span>⚠️ {voucherDoc.preview.error}</span>
                                    <button type="button" className="btn ghost small"
                                        onClick={voucherDoc.reintentar}>Reintentar</button>
                                </div>
                            ) : voucherDoc.preview.blobUrl ? (
                                <div className="doc" role="button" tabIndex={0}
                                    onClick={() => setAmpliado(true)}
                                    onKeyDown={(e) => { if (e.key === 'Enter') setAmpliado(true); }}>
                                    {voucherDoc.preview.mime.includes('pdf')
                                        ? <iframe src={voucherDoc.preview.blobUrl} title="Comprobante PDF" />
                                        : <img src={voucherDoc.preview.blobUrl} alt="Comprobante de pago" />}
                                </div>
                            ) : null}

                            {/* Resumen del cobro (lo que ya trae la solicitud pendiente). */}
                            <div className="receipt" role="button" tabIndex={0}
                                onClick={() => setAmpliado(true)}
                                onKeyDown={(e) => { if (e.key === 'Enter') setAmpliado(true); }}>
                                <span className="zoom">Ampliar</span>
                                <div className="r-top">
                                    <span className="tick"><Icono nombre="check" /></span>
                                    <div>
                                        <b>Comprobante de pago</b>
                                        <small>{revision.alumno_nombre} · {revision.plan_nombre}</small>
                                    </div>
                                </div>
                                <div className="r-amt">
                                    {precioCLP(revision.precio_final ?? revision.plan_precio)}
                                </div>
                                <dl>
                                    <dt>Plan</dt>
                                    <dd>{revision.plan_nombre}</dd>
                                    <dt>Precio de lista</dt>
                                    <dd>{precioCLP(revision.plan_precio)}</dd>
                                    {revision.descuento_pct
                                        ? (<><dt>Descuento</dt><dd>-{revision.descuento_pct}%</dd></>)
                                        : null}
                                    <dt>Solicitud</dt>
                                    <dd>{haceCuanto(revision.created_at)}</dd>
                                </dl>
                            </div>

                            <label className="search" style={{ height: 46, marginTop: 10 }}>
                                <input value={motivoRechazo}
                                    onChange={(e) => setMotivoRechazo(e.target.value)}
                                    placeholder="Motivo del rechazo (si rechazas)" />
                            </label>
                        </div>
                        <div className="sheet-foot">
                            <button type="button" className="btn ghost" onClick={rechazar}
                                disabled={procesando || !motivoRechazo.trim()}>
                                Rechazar
                            </button>
                            <button type="button" className="btn primary" onClick={aprobar}
                                disabled={procesando}>
                                {procesando ? 'Procesando…' : 'Activar plan'}
                            </button>
                        </div>
                    </section>
                </>
            )}

            {/* Comprobante a pantalla completa (tocar para cerrar). */}
            {ampliado && voucherDoc.preview.blobUrl && (
                <div className="light" onClick={() => setAmpliado(false)}>
                    {voucherDoc.preview.mime.includes('pdf') ? (
                        <iframe src={voucherDoc.preview.blobUrl} title="Comprobante PDF ampliado"
                            style={{ width: '100%', height: '80dvh', border: 0, background: '#fff' }} />
                    ) : (
                        <img src={voucherDoc.preview.blobUrl} alt="Comprobante ampliado"
                            style={{ width: '100%', borderRadius: 12 }} />
                    )}
                </div>
            )}

            {toast && (
                <div className={`toast${toast.error ? ' error' : ''}`} role="status">{toast.texto}</div>
            )}

            {/* ── Pantalla completa: buscador de alumnos (E) ─────────────── */}
            {buscador && (
                <section className="screen" aria-label="Buscar alumno">
                    {alumnoSeleccionadoId ? (
                        <>
                            <div className="s-head">
                                <button type="button" className="icon-btn"
                                    onClick={() => setAlumnoSeleccionadoId(null)}
                                    aria-label="Volver">←</button>
                                <span style={{ fontWeight: 600 }}>Ficha del alumno</span>
                            </div>
                            <div className="results" style={{ padding: '12px' }}>
                                <FichaAlumnoTabs alumnoId={alumnoSeleccionadoId} />
                            </div>
                        </>
                    ) : (
                        <>
                            <div className="s-head">
                                <button type="button" className="icon-btn" onClick={cerrarBuscador}
                                    aria-label="Volver">←</button>
                                <label className="search">
                                    <Icono nombre="search" />
                                    <input type="search" autoFocus value={consulta}
                                        onChange={(e) => setConsulta(e.target.value)}
                                        placeholder="Nombre o correo del alumno"
                                        aria-label="Buscar alumno" />
                                </label>
                            </div>

                            <div className="results">
                                {errorBusqueda ? (
                                    <p className="empty-line" role="alert">⚠️ {errorBusqueda}</p>
                                ) : consulta.trim().length < 2 ? (
                                    <p className="hint">
                                        Escribe al menos 2 letras del nombre o del correo.
                                    </p>
                                ) : buscando ? (
                                    <p className="hint">Buscando…</p>
                                ) : resultados.length === 0 ? (
                                    <p className="hint">Sin resultados para «{consulta.trim()}».</p>
                                ) : (
                                    resultados.map((a) => {
                                        const m = a.membresia || null;
                                        const est = estadoAlumno(m);
                                        return (
                                            <article className="student" key={a.id} role="button" tabIndex={0}
                                                onClick={() => setAlumnoSeleccionadoId(a.id)}
                                                onKeyDown={(e) => { if (e.key === 'Enter' || e.key === ' ') setAlumnoSeleccionadoId(a.id); }}
                                                style={{ cursor: 'pointer' }}>
                                                <div className="st-top">
                                                    <span className="avatar">{iniciales(a.nombre)}</span>
                                                    <div style={{ minWidth: 0 }}>
                                                        <div className="st-name">{a.nombre}</div>
                                                        <div className="st-plan">
                                                            {m?.plan_nombre || 'Sin plan activo'}
                                                        </div>
                                                    </div>
                                                    <span className={`state ${est.clase}`}>{est.texto}</span>
                                                </div>
                                                <div className="st-grid">
                                                    <div>
                                                        <small>Vence</small>
                                                        <b>{fechaVencimiento(m?.fecha_expiracion)}</b>
                                                    </div>
                                                    <div>
                                                        <small>Créditos</small>
                                                        <b>
                                                            {m?.es_ilimitado
                                                                ? '∞'
                                                                : (m?.creditos_totales != null && m?.creditos_disponibles != null)
                                                                    ? `${m.creditos_totales - m.creditos_disponibles} de ${m.creditos_totales}`
                                                                    : rotuloCreditos(m?.es_ilimitado, m?.creditos_disponibles)}
                                                        </b>
                                                    </div>
                                                    <div>
                                                        <small>Plan</small>
                                                        <b className="truncate">{m?.plan_nombre || '—'}</b>
                                                    </div>
                                                </div>
                                            </article>
                                        );
                                    })
                                )}
                            </div>
                        </>
                    )}
                </section>
            )}
            {/* ── Pantalla completa: alumnos nuevos y en prueba (F) ────────
                Mismo componente que la ruta de escritorio `/admin/alumnos-prueba`.
                Acá va SIN `embebido`: se mantiene la capa fija del Inicio móvil. */}
            {tarjeta && (
                <PanelAlumnosPrueba
                    estado={prueba}
                    onVolver={cerrarTarjeta}
                    onToast={avisar}
                />
            )}
            {/* ── Pantalla completa: sección Bazar (G) ──────────────────────
                DOS pestañas de la MISMA sección: "Catálogo" (la pantalla de Bazar de
                siempre: publicar/editar productos) y "Entregar pedido" (pedidos
                validados sin retirar + aviso al comprador). El acceso rápido entra por
                Catálogo; el badge con la cantidad entra por "Entregar pedido". */}
            {listaPedidos && (
                <section className="screen" aria-label="Bazar">
                    <div className="s-head">
                        <button type="button" className="icon-btn" onClick={cerrarBazar}
                            aria-label="Volver">←</button>
                        <div className="s-title">
                            {bazarTab === 'catalogo' ? (
                                <>
                                    <h3>Bazar</h3>
                                    <small>Publica y edita los productos del catálogo</small>
                                </>
                            ) : (
                                <>
                                    <h3>Pedidos listos para entrega</h3>
                                    <small>
                                        {pedidos.length} {pedidos.length === 1
                                            ? 'pedido esperando retiro'
                                            : 'pedidos esperando retiro'}
                                    </small>
                                </>
                            )}
                        </div>
                    </div>

                    <div className="tabs" role="tablist" aria-label="Secciones del Bazar">
                        {TABS_BAZAR.map((t) => (
                            <button key={t.id} type="button" role="tab"
                                id={`bazar-tab-${t.id}`}
                                aria-selected={bazarTab === t.id}
                                aria-controls={`bazar-panel-${t.id}`}
                                className={`tab${bazarTab === t.id ? ' on' : ''}`}
                                data-testid={`bazar-tab-${t.id}`}
                                onClick={() => setBazarTab(t.id)}>
                                {etiquetaTab(t.id, pedidos.length)}
                            </button>
                        ))}
                    </div>

                    {bazarTab === 'catalogo' ? (
                        <div className="bazar-cat" role="tabpanel" id="bazar-panel-catalogo"
                            aria-labelledby="bazar-tab-catalogo" data-testid="bazar-catalogo">
                            {/* La pantalla de Bazar de SIEMPRE, sin cambios; se monta sin
                                el shell porque ya estamos dentro de él (`sinLayout`). */}
                            <React.Suspense fallback={<p className="hint">Cargando catálogo…</p>}>
                                <BazarCatalogo sinLayout />
                            </React.Suspense>
                        </div>
                    ) : (
                        <div className="results" role="tabpanel" id="bazar-panel-entrega"
                            aria-labelledby="bazar-tab-entrega">
                            {/* El mesón: el admin PIDE el código y lo escribe —la tarjeta no
                                lo muestra, es la prueba de que el pedido es de quien retira—.
                                El botón abre el modal COMPARTIDO de entrega (el mismo del
                                admin de escritorio y del coach), que valida contra el backend
                                y cierra el pedido. Sin código no se abre: no hay qué validar. */}
                            <form className="valida"
                                onSubmit={(e) => { e.preventDefault(); abrirEntrega(); }}>
                                <label htmlFor="bazar-codigo">
                                    Código que muestra el alumno
                                </label>
                                <div className="valida-row">
                                    <input id="bazar-codigo" type="text"
                                        value={codigoEntrega}
                                        onChange={(e) => {
                                            setCodigoEntrega(e.target.value);
                                            if (ayudaCodigo) setAyudaCodigo('');
                                        }}
                                        placeholder="UB-4827" autoComplete="off"
                                        autoCapitalize="characters" spellCheck={false}
                                        data-testid="bazar-codigo" />
                                    <button type="submit" className="btn primary"
                                        data-testid="bazar-validar">
                                        Validar y entregar
                                    </button>
                                </div>
                                {ayudaCodigo && (
                                    <p className="aviso" role="alert">⚠️ {ayudaCodigo}</p>
                                )}
                                {ultimaEntrega && (
                                    <p className="ok">
                                        ✅ Entregado: {resumenEntrega(ultimaEntrega)}
                                    </p>
                                )}
                            </form>
                            {pedidosError ? (
                                <p className="empty-line" role="alert">⚠️ {pedidosError}</p>
                            ) : pedidosCargando ? (
                                <p className="hint">Cargando…</p>
                            ) : pedidos.length === 0 ? (
                                <p className="hint">No hay pedidos esperando retiro.</p>
                            ) : pedidos.map((p) => (
                                <article className="orow" key={p.id}>
                                    {/* Tocar el pedido abre la pantalla de Pedidos (donde se
                                        gestiona y se entrega), no la ficha del alumno. */}
                                    <button type="button" className="or-head" onClick={irAPedido}>
                                        <span className="o-name">{p.alumno_nombre || 'Alumno'}</span>
                                        <span className="pr-go" aria-hidden="true">›</span>
                                    </button>
                                    <p className="o-prod">{textoProducto(p)}</p>
                                    {/* El CÓDIGO no se muestra: es la prueba de que quien
                                        retira es el dueño. Se lo pide al alumno y se
                                        escribe en el campo de arriba ("Validar y
                                        entregar"). */}
                                    <p className="o-espera">{textoEspera(p)}</p>
                                    <div className="pr-foot">
                                        <button type="button" className="btn soft small"
                                            onClick={() => abrirAviso(p)}>
                                            Avisar al comprador
                                        </button>
                                        {informados[p.id] && (
                                            <span className="pr-note">
                                                {textoInformado(informados[p.id])}
                                            </span>
                                        )}
                                    </div>
                                </article>
                            ))}
                        </div>
                    )}
                </section>
            )}
            {/* ── Hoja inferior: vista previa del aviso de retiro (G) ─────── */}
            {aviso && (
                <>
                    {/* `.sobre`: esta hoja se abre DESDE la pantalla completa del Bazar
                        (`.screen`, z-index 50) y sin su propio escalón quedaba DETRÁS
                        (el estado se actualizaba y el DOM existía, pero no se veía).
                        Ver el escalón de overlays en inicioMobileAdmin.css. */}
                    <div className="scrim sobre" onClick={() => setAviso(null)} />
                    <section className="sheet sobre" aria-label="Vista previa del aviso">
                        <div className="sheet-grab" />
                        <div className="sheet-head">
                            <div>
                                <h3>Vista previa del aviso</h3>
                                <small>
                                    {aviso.pedido?.alumno_nombre}
                                    {aviso.preview?.destinatario ? ` · ${aviso.preview.destinatario}` : ''}
                                </small>
                            </div>
                            <button type="button" className="close-x"
                                onClick={() => setAviso(null)} aria-label="Cerrar">✕</button>
                        </div>
                        <div className="sheet-body">
                            {aviso.cargando ? (
                                <p className="empty-line">Armando el correo…</p>
                            ) : (aviso.error || !aviso.preview) ? (
                                /* Sin respuesta o con error: se ve el motivo y se puede
                                   reintentar (el GET no tiene efectos: es seguro). */
                                <div className="empty-line" role="alert">
                                    <span>⚠️ {aviso.error || 'No se pudo armar el correo'}</span>
                                    <button type="button" className="btn soft small"
                                        onClick={() => abrirAviso(aviso.pedido)}>
                                        Reintentar
                                    </button>
                                </div>
                            ) : (
                                <>
                                    <div className="mail-meta">
                                        <small>Asunto</small>
                                        <b>{aviso.preview.asunto}</b>
                                    </div>
                                    {/* HTML del backend: se muestra tal cual, sin editar
                                        y sin ejecutar nada (sandbox=""). */}
                                    <iframe className="mail-doc" title="Vista previa del aviso"
                                        sandbox="" srcDoc={aviso.preview.html} />
                                    <p className="note">
                                        Recordatorio manual de retiro: es ADICIONAL al aviso
                                        automático que el alumno ya recibió al validarse su pedido.
                                    </p>
                                </>
                            )}
                        </div>
                        <div className="sheet-foot una">
                            <button type="button" className="btn primary" onClick={enviarAviso}
                                disabled={aviso.cargando || Boolean(aviso.error)
                                    || !aviso.preview || aviso.enviando}>
                                {aviso.enviando ? 'Enviando…' : 'Enviar'}
                            </button>
                        </div>
                    </section>
                </>
            )}
            </CapaMovil>

            {/* ── Entrega por CÓDIGO de retiro: el modal COMPARTIDO ─────────────
                Es el MISMO componente que usan el admin de escritorio (Pedidos) y el
                coach, y el ÚNICO que llama al endpoint de entrega del backend: acá no se
                duplica ni la llamada ni el manejo de 404 (código inexistente) / 409
                (sin validar o ya entregado), que el backend ya devuelve con su texto.

                Va por PORTAL a <body> y FUERA de `.ub-admin` a propósito:
                  * este panel tiene su propio reset de `button` (`background: none;
                    border: 0`) SIN capas, y en Tailwind v4 las utilidades van dentro de
                    `@layer utilities`: el reset le ganaría y le borraría los colores al
                    modal (dejaría de verse igual que en el escritorio);
                  * `.ub-capa-entrega` le da su propio escalón (z-index 55) para quedar
                    por encima de la capa móvil (50) sin depender del orden del DOM;
                  * `md:hidden` evita que se filtre al escritorio si la ventana crece
                    (el dashboard móvil entero vive dentro de un `md:hidden`). */}
            {entregaAbierta && createPortal(
                <div className="ub-capa-entrega md:hidden">
                    <ModalEntregarPedido
                        codigoInicial={codigoEntrega}
                        etiquetaAccion="Validar y entregar"
                        onCerrar={() => setEntregaAbierta(false)}
                        onEntregado={alEntregar}
                    />
                </div>,
                document.body,
            )}

            {/* Panel del aviso "N clases de hoy sin coach": hoja inferior en el celular.
                Va por PORTAL a <body> y FUERA de `.ub-admin` por lo mismo que el modal de
                entrega: el reset de `button` de ese panel (sin capa) le borraría los colores
                a los botones. `ub-capa-entrega` es la capa de z-index 55 (por encima de la
                capa móvil, 50) y `md:hidden` evita que se filtre al escritorio, donde el
                Dashboard monta el suyo. Lee las clases del día que ya trajo este inicio. */}
            {panelSinCoach && createPortal(
                <div className="ub-capa-entrega md:hidden">
                    <PanelClasesSinCoach
                        clases={clases}
                        onCerrar={() => setPanelSinCoach(false)}
                    />
                </div>,
                document.body,
            )}

        </div>
    );
};

export default InicioMobileAdmin;

