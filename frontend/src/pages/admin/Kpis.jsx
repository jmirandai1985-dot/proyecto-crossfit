import React, { useState, useEffect, useCallback } from 'react';
import { useNavigate, useSearchParams } from 'react-router-dom';
import {
    BarChart, Bar, AreaChart, Area, LineChart, Line,
    XAxis, YAxis, CartesianGrid, Tooltip, ReferenceLine, ResponsiveContainer,
} from 'recharts';
import {
    TrendingUp, Users, UserPlus, Activity, DollarSign, Percent,
    CalendarDays, TriangleAlert, Banknote, ShoppingCart, Gauge, Target,
    Sparkles,
} from 'lucide-react';
import Layout from '../../components/Layout';
import { useAuth } from '../../context/AuthContext';
import api from '../../services/api';
import { TabBar } from '../../components/kpis/TabBar';
import { KpiCard } from '../../components/kpis/KpiCard';
import { fechaSolaAInstante, hoyChileStr } from '../../utils/fecha';
import { ChartCard } from '../../components/kpis/ChartCard';
import { DataTable } from '../../components/kpis/DataTable';
import { DetalleModal } from '../../components/kpis/DetalleModal';
import { KpiDetalleModal } from '../../components/kpis/KpiDetalleModal';
import { KpiDesgloseModal } from '../../components/kpis/KpiDesgloseModal';
import {
    COLS_ACTIVIDAD, COLS_ACTIVOS, COLS_ALUMNOS, COLS_ASISTENCIA, COLS_BAZAR,
    COLS_CLASES, COLS_CONVERSION, COLS_INGRESOS_DIA, COLS_INGRESOS_MEMBRESIA,
    COLS_INGRESOS_MES, COLS_MRR, COLS_OCUPACION, COLS_RIESGO,
} from '../../components/kpis/columnasDesglose';
import AvisoCarga from '../../components/AvisoCarga';
import { textoOcupacion } from '../../utils/formato';

// ── Bloqueo temporal de Inteligencia de Negocio (6 meses) ───────────────────
// El backend responde `GET /kpis/estado-bi` sin 423 para que la pestaña pueda
// avisar ANTES de disparar los endpoints de BI (que sí responden 423).
const fmtFechaDesbloqueo = (iso) => {
    if (!iso) return '';
    const [year, month, day] = String(iso).split('-').map(Number);
    if (!year || !month || !day) return String(iso);
    // Mediodía local: evita que el cambio de zona mueva el día mostrado.
    const fecha = new Date(year, month - 1, day, 12);
    const texto = fecha.toLocaleDateString('es-CL', {
        day: 'numeric', month: 'long', year: 'numeric',
    });
    return texto.charAt(0).toUpperCase() + texto.slice(1);
};

const textoBloqueoBi = (estado) => {
    if (!estado || !estado.bloqueada) return '';
    if (estado.motivo === 'sin_activaciones') {
        return 'Inteligencia de negocio se habilita cuando se active el primer '
            + 'alumno: necesita 6 meses de datos desde esa activación.';
    }
    return `Inteligencia de negocio se habilita el ${fmtFechaDesbloqueo(estado.desbloquea_en)}: `
        + 'necesita 6 meses de datos desde la primera activación del box.';
};

const TABS = [
    { id: 'diario', label: 'Diario' },
    { id: 'mensual', label: 'Mensual' },
    { id: 'bi', label: 'Inteligencia de negocio' },
];

const MESES = ['ene', 'feb', 'mar', 'abr', 'may', 'jun',
    'jul', 'ago', 'sep', 'oct', 'nov', 'dic'];

const MESES_LARGOS = ['enero', 'febrero', 'marzo', 'abril', 'mayo', 'junio',
    'julio', 'agosto', 'septiembre', 'octubre', 'noviembre', 'diciembre'];

const fmtMesLargo = (year, month) => {
    const texto = `${MESES_LARGOS[Number(month) - 1] || ''} ${year ?? ''}`.trim();
    return texto ? texto.charAt(0).toUpperCase() + texto.slice(1) : 'n/d';
};

const fmtFechaCompleta = (iso) => {
    if (!iso) return 'n/d';
    const fecha = new Date(`${iso}T12:00:00`);
    if (Number.isNaN(fecha.getTime())) return String(iso);
    const texto = fecha.toLocaleDateString('es-CL', {
        weekday: 'long', day: 'numeric', month: 'long', year: 'numeric',
    });
    return texto.charAt(0).toUpperCase() + texto.slice(1);
};

const numOrNull = (valor) => {
    if (valor === null || valor === undefined || valor === '') return null;
    const numero = Number(valor);
    return Number.isFinite(numero) ? numero : null;
};

// Regla ÚNICA de la conversión prueba→plan: la base es la cantidad de alumnos
// en prueba y el porcentaje sólo se publica desde 5. La usan el embudo de BI y
// la tarjeta de la pestaña Mensual; no se duplica el umbral en cada bloque.
const MIN_BASE_CONVERSION = 5;
const baseConversionSuficiente = (base) => {
    const numero = numOrNull(base);
    return numero !== null && numero >= MIN_BASE_CONVERSION;
};


// ─── Helpers de fecha (hora local del navegador) ──────────────────────────
const toISO = (d) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;

const fmtFechaCorta = (iso) => {
    const [, m, d] = String(iso).split('-');
    return `${Number(d)} ${MESES[Number(m) - 1]}`;
};

const fmtMesCorto = (iso) => {
    const [y, m] = String(iso).split('-');
    return `${MESES[Number(m) - 1]} ${String(y).slice(2)}`;
};

const fmtCLP = (n) => `$${Number(n || 0).toLocaleString('es-CL')}`;

// Índice estacional: 1,00x = un mes igual al promedio del período; 1,42x = 42%
// arriba del promedio. `null` = ese mes no tiene dato (se muestra "s/d", nunca 0).
const fmtIndice = (v) => (v === null || v === undefined)
    ? 'n/d'
    : `${Number(v).toLocaleString('es-CL', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}×`;

// Celda de retención de una cohorte: "activos/evaluables (P%)" o "n/d" si el
// horizonte todavía no maduró (el backend manda `retencion_pct: null`).
const fmtCohorte = (h) => {
    if (!h || h.retencion_pct === null || h.retencion_pct === undefined) return 'n/d';
    return `${h.activos}/${h.evaluables} (${h.retencion_pct}%)`;
};

const TOOLTIP_STYLE = {
    contentStyle: { backgroundColor: '#18181b', border: '1px solid #3f3f46', borderRadius: '0.5rem' },
    labelStyle: { color: '#e4e4e7' },
};

/**
 * Página KPIs (admin) — 3 pestañas por query param `?tab=diario|mensual|bi`.
 * Consume los data marts vía /api/v1/kpis/* (poblados por el cron `box-crossfit-kpis-ml` de Render).
 */
const AdminKpis = () => {
    const [searchParams] = useSearchParams();
    const navigate = useNavigate();
    const { tenant_id } = useAuth();
    const activeTab = searchParams.get('tab') || 'diario';

    const [loading, setLoading] = useState(true);
    const [sinDatos, setSinDatos] = useState(false);
    const [error, setError] = useState(null);

    const [serieDiaria, setSerieDiaria] = useState([]);
    const [serieMensual, setSerieMensual] = useState([]);
    // Pestaña MENSUAL: meses con fila en `monthly_kpis` (índice del backend), el mes
    // elegido en el selector y el mes EN CURSO (calendario chileno) que informa el
    // backend para poder decir "todavía no cerró" sin adivinarlo en el navegador.
    const [periodos, setPeriodos] = useState([]);
    const [mesSel, setMesSel] = useState(null);
    const [mesActual, setMesActual] = useState(null);
    // True cuando se eligió el MES EN CURSO y todavía no tiene fila en `monthly_kpis`:
    // el tab lo explica (los KPIs se publican al cierre) en vez de mostrar un error.
    const [mesSinFila, setMesSinFila] = useState(false);
    // Secciones que fallaron al cargar (banner AvisoCarga + Reintentar).
    const [erroresCarga, setErroresCarga] = useState([]);
    const [churn, setChurn] = useState(null);
    const [forecast, setForecast] = useState([]);
    const [alumnosActivosBi, setAlumnosActivosBi] = useState(null);
    // Datos del ÚLTIMO MES CERRADO para BI: embudo, asistencia, ocupación y MRR.
    const [mesBi, setMesBi] = useState(null);
    // Bloque financiero: ticket promedio + vida (GET /kpis/financiero) y ARPU
    // REUSADO de GET /reportes/ (misma fuente que muestra Reportes.jsx).
    const [financiero, setFinanciero] = useState(null);
    const [arpu, setArpu] = useState(null);
    // MRR de HOY (decisión 3): mismo número y corte que Dashboard/Reportes.
    const [mrrHoy, setMrrHoy] = useState(null);
    const [mrrEstimado, setMrrEstimado] = useState(null);
    // Vencimientos próximos 7 días (decisión 6): mismo endpoint que Dashboard.
    const [vencimientosProximos, setVencimientosProximos] = useState(null);
    // Bloques horarios (pico vs valle): oferta y asistencia por turno.
    const [bloques, setBloques] = useState(null);
    // Estacionalidad: índice por mes del año (ene..dic) de ingresos y alumnos.
    const [estacionalidad, setEstacionalidad] = useState(null);
    // Cohortes de retención por mes de alta.
    const [cohortes, setCohortes] = useState(null);
    // Bloque abierto en el modal de detalle ampliado (null = ninguno).
    const [detalle, setDetalle] = useState(null);
    // Tarjeta de KPI abierta en su detalle: `{ id, valor, unidad, nota }`. El texto sale del
    // catálogo `detallesKpi` (id = "<pestaña>:<dato>") y el valor se copia del que se está viendo.
    const [detalleKpi, setDetalleKpi] = useState(null);
    // Desglose de PLATA (tabla + total de cuadre) abierto en `KpiDesgloseModal`.
    const [desglose, setDesglose] = useState(null);
    // Números EN VIVO del MES EN CURSO (/kpis/mes-en-curso): se muestran (parciales)
    // cuando el mes elegido todavía no tiene fila en `monthly_kpis`.
    const [mesEnCurso, setMesEnCurso] = useState(null);
    // Estado del bloqueo de Inteligencia de Negocio (6 meses desde la 1ª
    // activación). `null` = todavía consultando `/kpis/estado-bi`.
    const [estadoBi, setEstadoBi] = useState(null);

    // ─── BI: SOLO LECTURA ────────────────────────────────────────────────
    // La gestión individual de alumnos vive en /admin/fidelizacion: acá las
    // tarjetas y las alertas NAVEGAN a esa pantalla con un query param.

    // ─── DIARIO: últimos 7 días ──────────────────────────────────────────
    // El cron `box-crossfit-kpis-ml` de Render puebla el DÍA ANTERIOR, por eso la serie termina ayer.
    const cargarDiario = useCallback(async () => {
        setLoading(true); setError(null); setSinDatos(false);
        // Días en calendario CHILENO (no la zona del navegador): la serie
        // termina ayer en Chile.
        const hoyChile = fechaSolaAInstante(hoyChileStr());
        const fin = new Date(hoyChile.getTime() - 86400000);
        const fechas = [];
        for (let i = 6; i >= 0; i--) {
            fechas.push(new Date(fin.getTime() - i * 86400000)
                .toISOString().slice(0, 10));
        }
        try {
            const res = await Promise.allSettled(
                fechas.map((fecha) => api.get('/api/v1/kpis/diario', { params: { fecha } }))
            );
            const serie = res
                .map((r, i) => (r.status === 'fulfilled' ? { ...r.value.data, fecha: fechas[i] } : null))
                .filter(Boolean);
            setSerieDiaria(serie);
            setSinDatos(serie.length === 0);
        } catch (err) {
            setError(err.response?.data?.detail || err.message);
        }
        setLoading(false);
    }, []);

    // ─── MENSUAL: meses CON fila en monthly_kpis (índice) ────────────────
    // Antes se pedían a ciegas los últimos 6 meses: los que no tienen fila (el mes
    // en curso, o los meses que el job aún no pobló) respondían 404 y se descartaban.
    // Con el índice se pide SOLO lo que existe, se muestra por defecto el ÚLTIMO MES
    // CERRADO con datos y se puede elegir otro mes en el selector.
    const cargarMensual = useCallback(async (seleccion = null) => {
        setLoading(true); setError(null); setSinDatos(false); setErroresCarga([]);
        try {
            const rPer = await api.get('/api/v1/kpis/mensual/periodos');
            const lista = rPer.data?.periodos || [];
            const actual = rPer.data?.actual || null;
            setPeriodos(lista);
            setMesActual(actual);

            if (lista.length === 0) {
                setMesSel(null); setSerieMensual([]); setSinDatos(true);
                setMesSinFila(false);
                setLoading(false);
                return;
            }

            // El mes a mostrar: el que eligió el usuario (si sigue existiendo) o el
            // `default` del backend = último mes CERRADO con datos.
            // El MES EN CURSO también es elegible aunque todavía no tenga fila: figura en
            // el selector marcado "(en curso)" y NUNCA es el default.
            const esActual = (p) => !!(actual && p.year === actual.year && p.month === actual.month);
            const actualSinFila = !!(actual && !actual.tiene_fila);
            const enLista = (p) => lista.some((x) => x.year === p.year && x.month === p.month);
            const defaultEs = rPer.data?.default || null;
            const pedido = (seleccion && (enLista(seleccion) || (actualSinFila && esActual(seleccion))))
                ? seleccion
                : defaultEs;
            setMesSel(pedido);

            // Mes en curso SIN fila: no se pide `/mensual` (daría 404). Se traen los
            // números EN VIVO (`/kpis/mes-en-curso`) para mostrarlos parciales.
            if (pedido && actualSinFila && esActual(pedido) && !enLista(pedido)) {
                setSerieMensual([]); setErroresCarga([]); setMesSinFila(true);
                try {
                    const rCurso = await api.get('/api/v1/kpis/mes-en-curso');
                    setMesEnCurso(rCurso.data || null);
                } catch {
                    setMesEnCurso(null);
                }
                setLoading(false);
                return;
            }
            setMesSinFila(false);
            setMesEnCurso(null);

            // Serie del gráfico: los últimos 6 meses CON datos hasta el elegido.
            const idx = pedido
                ? lista.findIndex((p) => p.year === pedido.year && p.month === pedido.month)
                : -1;
            const fin = idx >= 0 ? idx + 1 : lista.length;
            const recorte = lista.slice(Math.max(0, fin - 6), fin);
            const res = await Promise.allSettled(
                recorte.map((p) => api.get('/api/v1/kpis/mensual', { params: { year: p.year, month: p.month } }))
            );
            const serie = res
                .map((r, i) => (r.status === 'fulfilled' ? { ...r.value.data, ...recorte[i] } : null))
                .filter(Boolean);
            setSerieMensual(serie);

            // Si algún mes de la serie falla, se avisa y se ofrece Reintentar en vez
            // de mostrar el gráfico incompleto como si fuera todo lo que hay.
            const fallidos = res.filter((r) => r.status === 'rejected').length;
            setErroresCarga(fallidos > 0
                ? [`${fallidos} de los ${recorte.length} meses del gráfico`] : []);
            setSinDatos(serie.length === 0);
        } catch (err) {
            setError(err.response?.data?.detail || err.message);
        }
        setLoading(false);
    }, []);

    // ─── BI: churn + forecast (+ MRR DE HOY vía /reportes/) ──────────────
    const cargarBi = useCallback(async () => {
        setLoading(true); setError(null); setSinDatos(false); setErroresCarga([]);
        setMesBi(null); setAlumnosActivosBi(null);
        // Secciones que fallaron: se avisan con AvisoCarga + Reintentar en vez de
        // dejar el bloque vacío como si no hubiera dato (catch mudo).
        const fallos = [];
        try {
            const [churnRes, forecastRes] = await Promise.all([
                api.get('/api/v1/kpis/churn').catch(() => null),
                api.get('/api/v1/kpis/forecast', { params: { meses: 3 } }).catch(() => null),
            ]);
            if (!churnRes) {
                fallos.push('el riesgo de abandono (GET /kpis/churn)');
            }
            if (!forecastRes) {
                fallos.push('el pronóstico de ingresos (GET /kpis/forecast)');
            }
            setChurn(churnRes?.data || null);
            setForecast(forecastRes?.data?.proyecciones || []);

            // Alumnos activos de HOY y ARPU: GET /reportes/ es la misma fuente
            // que usa Reportes.jsx y ya devuelve ambos campos.
            const rRep = tenant_id
                ? await api.get(`/api/v1/reportes/?tenant_id=${tenant_id}`).catch(() => null)
                : null;
            if (!rRep) {
                fallos.push('los alumnos activos y el ARPU de HOY (GET /reportes/)');
            }
            setAlumnosActivosBi(rRep?.data?.alumnosActivos ?? null);
            setArpu(rRep?.data?.arpu ?? null);
            setMrrHoy(rRep?.data?.mrr ?? null);
            setMrrEstimado(rRep?.data?.mrrEstimado ?? null);
            if (tenant_id) {
                const rVenc = await api.get(
                    `/api/v1/fidelizacion/tenant/${tenant_id}/vencimientos`).catch(() => null);
                setVencimientosProximos(rVenc?.data?.total_vencimientos ?? null);
            }

            // Bloque financiero (opcional, criterio de siempre): el ticket y la vida
            // salen del endpoint propio.
            const rFin = await api.get('/api/v1/kpis/financiero').catch(() => null);
            setFinanciero(rFin?.data || null);

            // Bloques horarios (pico vs valle): opcional, mismo criterio.
            const rBlo = await api.get('/api/v1/kpis/bloques-horarios')
                .catch(() => null);
            setBloques(rBlo?.data || null);

            // Estacionalidad (índice por mes del año): NO es opcional en silencio.
            // Es la tarjeta que responde "¿cuáles son mis meses fuertes?": si la
            // lectura falla, se avisa con AvisoCarga + Reintentar en vez de dejar la
            // tarjeta vacía sin explicación.
            const rEst = await api.get('/api/v1/kpis/estacionalidad')
                .catch(() => null);
            if (!rEst) {
                fallos.push('la estacionalidad (GET /kpis/estacionalidad)');
            }
            setEstacionalidad(rEst?.data || null);

            // Cohortes de retención: opcional, mismo criterio.
            const rCoh = await api.get('/api/v1/kpis/cohortes')
                .catch(() => null);
            setCohortes(rCoh?.data || null);

            // Último mes CERRADO para el embudo, asistencia, ocupación y MRR del BI.
            // Se toma `periodos` y se descarta el mes en curso / parcial.
            const rPerBi = await api.get('/api/v1/kpis/mensual/periodos')
                .catch(() => null);
            const cerrados = (rPerBi?.data?.periodos || []).filter((p) => !p.parcial);
            const periodoBi = cerrados.length ? cerrados[cerrados.length - 1] : null;
            if (!periodoBi) {
                setMesBi(null);
                fallos.push('los KPIs del último mes cerrado (embudo, asistencia y ocupación)');
            } else {
                const rMesBi = await api.get('/api/v1/kpis/mensual', {
                    params: { year: periodoBi.year, month: periodoBi.month },
                }).catch(() => null);
                if (!rMesBi) {
                    fallos.push(`los KPIs del mes cerrado ${fmtMesLargo(periodoBi.year, periodoBi.month)}`);
                }
                setMesBi(rMesBi?.data
                    ? { ...rMesBi.data, periodo: periodoBi }
                    : null);
            }

            setErroresCarga(fallos);
        } catch (err) {
            setError(err.response?.data?.detail || err.message);
        }
        setLoading(false);
    }, [tenant_id]);

    // ─── BI: estado del bloqueo (6 meses desde la primera activación) ────
    // Se consulta al entrar para NO disparar los endpoints de BI mientras esté
    // bloqueada. Si la consulta falla, se intenta el BI igual: los endpoints
    // responden 423 y el panel de bloqueo lo explica.
    useEffect(() => {
        let vivo = true;
        api.get('/api/v1/kpis/estado-bi')
            .then((r) => { if (vivo) setEstadoBi(r.data || { bloqueada: false }); })
            .catch(() => { if (vivo) setEstadoBi({ bloqueada: false, motivo: null }); });
        return () => { vivo = false; };
    }, []);

    useEffect(() => {
        if (activeTab === 'diario') cargarDiario();
        else if (activeTab === 'mensual') cargarMensual();
        else if (!estadoBi) setLoading(true);            // aún consultando el estado
        else if (estadoBi.bloqueada) {                   // BI bloqueada: ni una request
            setLoading(false);
            setSinDatos(false);
            setError(null);
        } else cargarBi();
    }, [activeTab, estadoBi, cargarDiario, cargarMensual, cargarBi]);

    const dia = serieDiaria.length ? serieDiaria[serieDiaria.length - 1] : null;
    // El mes que se muestra es el ELEGIDO en el selector (no simplemente el último de
    // la serie: el gráfico se recorta hasta el mes elegido, así que coinciden, pero
    // si un mes fallara la serie no mandaría sobre la selección del usuario).
    const mes = (mesSel && serieMensual.find((p) => p.year === mesSel.year && p.month === mesSel.month))
        || (serieMensual.length ? serieMensual[serieMensual.length - 1] : null);
    // "parcial" = el mes elegido es el mes EN CURSO (lo dice el backend, calendario
    // chileno): sus números son de un mes a medias.
    const mesParcial = !!(mes && mes.parcial);
    // Nota de "foto guardada" para las tarjetas que vienen de `monthly_kpis`
    // (alumnos_activos_inicio, churn_rate, conversion_rate): no se puede listar
    // fila a fila desde un snapshot, así que se aclara cuándo se calculó.
    const notaSnapshot = mes?.actualizado_en
        ? ` · Foto guardada · Calculado el ${fmtFechaCompleta(String(mes.actualizado_en).slice(0, 10))}`
        : '';
    const mesCerradoConDatos = periodos.filter((p) => !p.parcial).slice(-1)[0] || null;
    // Botón (no texto suelto) para volver al último mes cerrado: es el estado por
    // defecto de la pestaña, y desde otro mes se llega en un click.
    const volverAlCerrado = mesCerradoConDatos && mesSel
        && (mesCerradoConDatos.year !== mesSel.year || mesCerradoConDatos.month !== mesSel.month)
        ? mesCerradoConDatos : null;

    // Opciones del selector: los meses con fila en `monthly_kpis` + el MES EN CURSO aunque
    // todavía no tenga fila (marcado "(en curso)"). El backend los manda del más viejo al
    // más nuevo; acá se muestran del más nuevo al más viejo. El mes en curso NUNCA es el
    // default: el default es el último mes CERRADO con datos.
    const mesActualSinFila = !!(mesActual && !mesActual.tiene_fila
        && !periodos.some((p) => p.year === mesActual.year && p.month === mesActual.month));
    const opcionesMes = mesActualSinFila
        ? [...periodos, { year: mesActual.year, month: mesActual.month, parcial: true }]
        : periodos;
    const selectorMes = (
        <div className="flex flex-wrap items-center gap-3">
            <label htmlFor="mes-mensual" className="text-sm text-gray-400">Mes:</label>
            <select
                id="mes-mensual"
                data-testid="selector-mes-mensual"
                value={mesSel ? `${mesSel.year}-${String(mesSel.month).padStart(2, '0')}` : ''}
                onChange={(e) => {
                    const [y, m] = e.target.value.split('-').map(Number);
                    cargarMensual({ year: y, month: m });
                }}
                className="rounded-lg border border-zinc-700 bg-zinc-900 px-3 py-1.5 text-sm text-white focus:outline-none focus:ring-2 focus:ring-orange-500"
            >
                {[...opcionesMes].reverse().map((p) => (
                    <option
                        key={`${p.year}-${p.month}`}
                        value={`${p.year}-${String(p.month).padStart(2, '0')}`}
                    >
                        {MESES[p.month - 1]} {p.year}{p.parcial ? ' (en curso)' : ''}
                    </option>
                ))}
            </select>
            {mesParcial && (
                <span
                    data-testid="badge-mes-parcial"
                    title="El mes todavía no cerró: los números son de un mes a medias."
                    className="rounded-full bg-amber-900/40 px-2 py-0.5 text-[11px] font-bold uppercase tracking-wide text-amber-300"
                >
                    parcial
                </span>
            )}
            {volverAlCerrado && (
                <button
                    type="button"
                    data-testid="ir-ultimo-mes-cerrado"
                    onClick={() => cargarMensual(volverAlCerrado)}
                    className="text-xs text-orange-400 underline transition-colors hover:text-orange-300"
                >
                    Ir al último mes cerrado ({MESES[volverAlCerrado.month - 1]} {volverAlCerrado.year})
                </button>
            )}
        </div>
    );

    // Nota del mes en curso: está SIEMPRE en el selector (marcado "(en curso)"), pero sus
    // KPIs se publican al cierre. Si todavía no tiene fila, elegirlo lo explica en vez de
    // mostrar un error.
    const notaMesEnCurso = mesActual ? (
        <p data-testid="nota-mes-en-curso" className="text-[11px] text-zinc-500">
            {MESES[mesActual.month - 1]} {mesActual.year} está en curso{mesActual.tiene_fila
                ? ': los números son parciales hasta el cierre del mes.'
                : ': todavía no tiene KPIs publicados (se generan al cierre del mes).'}
        </p>
    ) : null;

    // LTV estimado = ARPU mensual × vida promedio del alumno en meses.
    // (La fórmula y sus límites los documenta el backend en `financiero`.)
    const ltvEstimado = (arpu != null && financiero?.vida?.vida_promedio_meses)
        ? Math.round(arpu * financiero.vida.vida_promedio_meses)
        : null;

    // ─── BI: períodos y datos derivados (sin inventar cifras) ──────────────
    const periodoBiTexto = mesBi ? fmtMesLargo(mesBi.year, mesBi.month) : null;
    const alumnosRiesgoBi = churn
        ? (numOrNull(churn.criticos_activos) === null
            || numOrNull(churn.altos_activos) === null
            ? null
            : numOrNull(churn.criticos_activos) + numOrNull(churn.altos_activos))
        : null;
    const baseFunnelBi = numOrNull(mesBi?.alumnos_prueba);
    const funnelSuficiente = baseConversionSuficiente(baseFunnelBi);
    const baseConversionMes = numOrNull(mes?.alumnos_prueba);
    const conversionMes = baseConversionSuficiente(baseConversionMes)
        ? numOrNull(mes?.conversion_rate)
        : null;
    const hintConversionMes = conversionMes === null
        ? `n/d · base de ${baseConversionMes ?? 'n/d'}, mínimo ${MIN_BASE_CONVERSION}`
        : `Base de ${baseConversionMes} alumnos`;
    const pasosFunnelBi = mesBi ? [
        {
            label: 'Alumnos en prueba',
            valor: numOrNull(mesBi.alumnos_prueba),
            color: 'bg-zinc-500',
        },
        {
            label: 'Ejecutaron clase de prueba',
            valor: numOrNull(mesBi.alumnos_clase_prueba_ejecutada),
            color: 'bg-cyan-500',
        },
        {
            label: 'Compraron plan',
            valor: numOrNull(mesBi.alumnos_plan_comprado),
            color: 'bg-emerald-500',
        },
    ] : [];
    const conversionBi = funnelSuficiente
        ? numOrNull(mesBi?.conversion_rate)
        : null;
    const asistenciaBi = numOrNull(mesBi?.asistencia_promedio);
    const ocupacionBi = numOrNull(mesBi?.ocupacion_promedio);
    const vida = financiero?.vida || null;
    const vidaMesesBi = numOrNull(vida?.vida_promedio_meses);
    const vidaDiasBi = numOrNull(vida?.vida_promedio_dias);
    const vidaNBi = numOrNull(vida?.n_alumnos);
    const criticosBi = numOrNull(churn?.criticos);
    const altosBi = numOrNull(churn?.altos);
    const mediosBi = numOrNull(churn?.medios);

    // ─── Detalle de las tarjetas de KPI ──────────────────────────────────
    // Cada tarjeta se abre al hacer clic (o con Enter/Espacio) y muestra qué mide, cómo se
    // calcula, cómo se lee y qué hacer (el texto vive en `components/kpis/detallesKpi.js`).
    // El período que se está mirando viaja como `nota`, así el modal no repite la pantalla.
    const verKpiDiario = (id, valor, unidad = '') => () => setDetalleKpi({
        id, valor, unidad,
        nota: dia ? `Día ${fmtFechaCorta(dia.fecha)}` : '',
    });
    const verKpiMensual = (id, valor, unidad = '') => () => setDetalleKpi({
        id, valor, unidad,
        nota: mes
            ? `${MESES[mes.month - 1]} ${mes.year}${mesParcial ? ' · mes en curso, números parciales' : ' · mes cerrado'}`
            : '',
    });
    const verKpiBi = (id, valor, unidad = '', nota = '') => () => setDetalleKpi({
        id, valor, unidad, nota,
    });

    // ─── Desgloses de PLATA (Fase 1 §11): tabla + total de cuadre ────────────
    // Reutiliza `KpiDesgloseModal`; el total lo calcula el backend con la MISMA
    // consulta del KPI (regla de cuadre §11.4). Columnas por tipo de desglose.
    const abrirDesglose = (cfg) => setDesglose(cfg);
    // Columnas: importadas de `columnasDesglose.js` (compartidas con el Dashboard).
    // Atajos para las tarjetas de ALUMNOS NUEVOS (Diario/Mensual y por origen).
    const desgloseAlumnosNuevos = (params, subtitulo) => abrirDesglose({
        titulo: 'Alumnos nuevos',
        subtitulo,
        nota: 'Alumnos dados de alta en el período (todos los orígenes, incluida migración). Las tarjetas por origen NO cuentan migración ni cuentas de prueba; el total de esta tarjeta SÍ incluye migración.',
        endpoint: '/api/v1/kpis/desglose/alumnos',
        params,
        columnas: COLS_ALUMNOS,
    });
    const desgloseAlumnosPorOrigen = (origen, etiqueta, params, subtitulo) => abrirDesglose({
        titulo: `Alumnos nuevos · ${etiqueta}`,
        subtitulo,
        nota: 'Alumnos nuevos de este origen (NO incluye migración ni cuentas de prueba). La migración sólo aparece en el desglose general de "Alumnos nuevos".',
        endpoint: '/api/v1/kpis/desglose/alumnos',
        params: { ...params, origen },
        columnas: COLS_ALUMNOS,
    });
    // Desglose del MES EN CURSO (actividad / ingresos por membresía): usa el mes
    // seleccionado (mesSel) y el patrón /kpis/desglose/* con periodo=mes.
    const desgloseMes = (endpoint, columnas, titulo, nota, opts = {}) => abrirDesglose({
        titulo,
        subtitulo: mesSel ? `${MESES[mesSel.month - 1]} ${mesSel.year} (en curso)` : '',
        nota,
        endpoint,
        params: { periodo: 'mes', year: mesSel?.year, month: mesSel?.month },
        columnas,
        ...opts,
    });

    // Pico vs valle: ordenado por cantidad de clases (dato real de la oferta).
    const bloquesOrdenados = [...(bloques?.bloques || [])]
        .sort((a, b) => b.clases - a.clases);
    const bloquePico = bloquesOrdenados[0] || null;

    // Gráfico de bloques horarios y tabla de cohortes: mismo criterio que el
    // pronóstico (una sola definición, usada por la página y por el modal).
    const chartBloques = (
        <BarChart data={bloques?.bloques || []}>
            <CartesianGrid strokeDasharray="3 3" stroke="#3f3f46" />
            <XAxis dataKey="bloque" stroke="#a1a1aa" fontSize={11} />
            <YAxis stroke="#a1a1aa" fontSize={12} />
            <Tooltip {...TOOLTIP_STYLE} />
            <Bar dataKey="clases" name="Clases" fill="#0ea5e9" radius={[4, 4, 0, 0]} />
            <Bar dataKey="asistencias_por_clase" name="Asistencias por clase" fill="#f97316" radius={[4, 4, 0, 0]} />
        </BarChart>
    );

    const tablaCohortes = cohortes?.cohortes?.length > 0 ? (
        <>
            <DataTable
                columns={[
                    { key: 'cohorte', label: 'Cohorte (alta)' },
                    { key: 'n_alumnos', label: 'Alumnos' },
                    { key: 'h30', label: 'Activos a 30 d\u00edas', render: (h) => fmtCohorte(h) },
                    { key: 'h60', label: 'Activos a 60 d\u00edas', render: (h) => fmtCohorte(h) },
                    { key: 'h90', label: 'Activos a 90 d\u00edas', render: (h) => fmtCohorte(h) },
                ]}
                data={cohortes.cohortes}
            />
            <p className="mt-2 text-[11px] leading-relaxed text-zinc-500">
                {cohortes.definicion}
                {' '}Global: a 30 d\u00edas {fmtCohorte(cohortes.global?.h30)},
                {' '}a 60 d\u00edas {fmtCohorte(cohortes.global?.h60)},
                {' '}a 90 d\u00edas {fmtCohorte(cohortes.global?.h90)}.
            </p>
        </>
    ) : null;

    // Gráfico y tabla del pronóstico: se definen una vez y los usan TANTO la
    // tarjeta de la página como el modal de detalle (evita duplicar el JSX).
    const chartForecast = (
        <LineChart data={forecast}>
            <CartesianGrid strokeDasharray="3 3" stroke="#3f3f46" />
            <XAxis dataKey="mes_prediccion" tickFormatter={fmtMesCorto} stroke="#a1a1aa" fontSize={12} />
            <YAxis stroke="#a1a1aa" fontSize={12} />
            <Tooltip {...TOOLTIP_STYLE} formatter={(v) => fmtCLP(v)} />
            <Line type="monotone" dataKey="ingresos_predicho" name="Ingresos proyectados" stroke="#f97316" strokeWidth={2} dot={{ r: 4 }} />
        </LineChart>
    );

    // Función (no valor) a propósito: `forecastDetalle` se declara más abajo,
    // así el cuerpo se evalúa recién al renderizar y no en la declaración
    // (evita el ReferenceError de zona muerta temporal).
    const tablaPronostico = () => (
        <div>
            <h3 className="text-lg font-semibold text-white mb-3">Detalle del pronóstico (mes a mes)</h3>
            <DataTable
                columns={[
                    { key: 'mes_prediccion', label: 'Mes', render: (v) => fmtMesCorto(v) },
                    { key: 'ingresos_predicho', label: 'Ingresos proyectados (CLP)', render: (v) => fmtCLP(v) },
                    {
                        key: 'variacion', label: 'Variación vs mes anterior',
                        render: (v) => (v === null
                            ? '\u2014'
                            : `${v > 0 ? '+' : ''}${v.toLocaleString('es-CL', { minimumFractionDigits: 1, maximumFractionDigits: 1 })}%`),
                    },
                    ...(forecast.some((f) => f.alumnos_predicho != null)
                        ? [{
                            key: 'alumnos_predicho', label: 'Alumnos proyectados',
                            render: (v) => (v ?? '\u2014'),
                        }]
                        : []),
                ]}
                data={forecastDetalle}
            />
        </div>
    );
    const bloqueValle = bloquesOrdenados.length > 1
        ? bloquesOrdenados[bloquesOrdenados.length - 1]
        : null;

    // Desglose mes a mes del pronóstico. La variación % vs mes anterior se
    // calcula acá (el backend expone `tasa_crecimiento`, que es otra métrica).
    const forecastDetalle = forecast.map((f, i) => {
        const previo = i > 0 ? Number(forecast[i - 1].ingresos_predicho) : null;
        const actual = Number(f.ingresos_predicho);
        return {
            ...f,
            variacion: previo ? ((actual - previo) / previo) * 100 : null,
        };
    });

    // ─── Estacionalidad: derivados del índice por mes (ene..dic) ────────────
    // El mes en curso NO entra al cálculo (lo excluye el backend: es un mes a
    // medias) y un índice `null` significa "ese mes del año no tiene dato": no se
    // dibuja ni se cuenta como 0.
    const filasEstacionalidad = estacionalidad?.filas || [];
    const conIndice = filasEstacionalidad.filter((f) => f.indice_ingresos !== null);
    const mesFuerte = conIndice.length
        ? conIndice.reduce((a, b) => (b.indice_ingresos > a.indice_ingresos ? b : a))
        : null;
    const mesDebil = conIndice.length
        ? conIndice.reduce((a, b) => (b.indice_ingresos < a.indice_ingresos ? b : a))
        : null;
    // La serie de alumnos se dibuja SÓLO si el backend la declara disponible: si ningún
    // mes cargado tiene alumnos, una línea plana en 0 PARECERÍA un dato (el backend
    // manda el motivo, que la UI muestra tal cual).
    const alumnosDisponible = !!estacionalidad?.alumnos_activos?.disponible;
    // Menos de 12 meses cerrados = todavía no se puede hablar de estacionalidad.
    const avisoInsuficiente = !!estacionalidad && !estacionalidad.suficiente;
    const notaEstacionalidad = estacionalidad?.nota_historia || '';

    const chartEstacionalidad = (
        <LineChart data={filasEstacionalidad}>
            <CartesianGrid strokeDasharray="3 3" stroke="#3f3f46" />
            <XAxis dataKey="label" stroke="#a1a1aa" fontSize={11} />
            <YAxis stroke="#a1a1aa" fontSize={11} tickFormatter={(v) => `${v}×`} />
            <Tooltip {...TOOLTIP_STYLE} formatter={(v) => fmtIndice(v)} />
            {/* 1,00× = promedio del período: la referencia deja ver de un golpe qué
                meses están arriba (fuertes) y cuáles abajo (flojos). */}
            <ReferenceLine y={1} stroke="#71717a" strokeDasharray="4 4" />
            <Line type="monotone" dataKey="indice_ingresos" name="Ingresos"
                stroke="#10b981" strokeWidth={2} dot={{ r: 3 }} />
            {alumnosDisponible && (
                <Line type="monotone" dataKey="indice_alumnos" name="Alumnos con plan comercial"
                    stroke="#38bdf8" strokeWidth={2} dot={{ r: 3 }} />
            )}
        </LineChart>
    );

    const tablaEstacionalidad = (
        <DataTable
            columns={[
                { key: 'label', label: 'Mes' },
                {
                    key: 'ingresos', label: 'Ingresos del mes (CLP)',
                    render: (v) => (v === null ? 'sin datos' : fmtCLP(v)),
                },
                { key: 'indice_ingresos', label: 'Índice ingresos', render: (v) => fmtIndice(v) },
                {
                    key: 'alumnos_activos', label: 'Alumnos con plan comercial',
                    render: (v) => (v === null ? 'sin datos' : v),
                },
                { key: 'indice_alumnos', label: 'Índice alumnos', render: (v) => fmtIndice(v) },
            ]}
            data={filasEstacionalidad}
        />
    );

    const explicacionEstacionalidad = (
        <>
            El <span className="text-zinc-100">índice estacional</span> compara cada mes del año
            contra el promedio del período: <span className="text-zinc-100">1,00×</span> es un mes
            igual al promedio, más de 1,00× un mes fuerte y menos de 1,00× un mes flojo. Se calcula
            {' '}<em>valor del mes ÷ promedio de los meses</em> con los meses ya cerrados (los
            ingresos netos del mes, en CLP, y los alumnos con plan comercial al inicio del mes). El mes en
            curso queda afuera porque todavía no cerró: sus números son parciales.
            {mesFuerte && mesDebil && (
                <> En este perfil el mes más fuerte es
                    {' '}<span className="text-zinc-100">{mesFuerte.label}</span>
                    {' '}({fmtIndice(mesFuerte.indice_ingresos)}) y el más flojo
                    {' '}<span className="text-zinc-100">{mesDebil.label}</span>
                    {' '}({fmtIndice(mesDebil.indice_ingresos)}).</>
            )}
            {' '}Cómo se usa: para planificar campañas y dotación. El mes flojo es el que hay que
            llenar (ahí va la campaña de captación y las promos) y el fuerte es el que hay que
            aguantar (cupos, horarios extra y profes). Comparar el mismo mes entre años avisa si el
            perfil se está moviendo.
            {estacionalidad?.suficiente && notaEstacionalidad ? ` ${notaEstacionalidad}` : ''}
            {!alumnosDisponible && estacionalidad?.alumnos_activos?.motivo
                ? ` Alumnos con plan comercial: ${estacionalidad.alumnos_activos.motivo}` : ''}
        </>
    );

    return (
        <Layout>
            <div className="max-w-7xl mx-auto">
                {/* ── Encabezado ── */}
                <div className="mb-6 flex items-center gap-3">
                    <TrendingUp className="w-8 h-8 text-orange-500" />
                    <div>
                        <h1 className="text-3xl font-bold text-white">KPIs</h1>
                        <p className="text-sm text-gray-400">
                            Indicadores actualizados automáticamente
                        </p>
                    </div>
                </div>

                <TabBar tabs={TABS} />

                {/* ── Estados ── */}
                {loading && (
                    <div className="flex items-center justify-center py-20">
                        <div className="animate-spin rounded-full h-10 w-10 border-b-2 border-orange-500" />
                    </div>
                )}

                {!loading && error && (
                    <div className="bg-red-900/30 border border-red-700 text-red-200 rounded-lg p-4">
                        Error al cargar los KPIs: {error}
                    </div>
                )}

                {!loading && !error && sinDatos && (
                    <div className="bg-zinc-900 border border-zinc-700 rounded-lg p-8 text-center">
                        <p className="text-gray-300 font-medium">
                            {activeTab === 'mensual'
                                ? 'Todavía no hay KPIs mensuales cerrados.'
                                : 'Sin datos para el período.'}
                        </p>
                        <p className="text-sm text-gray-500 mt-2">
                            {activeTab === 'mensual'
                                ? 'Los KPIs mensuales se publican al cierre de cada mes: un mes que ya terminó aparece acá en cuanto se procesan sus datos.'
                                : 'Los datos se están generando: intenta de nuevo en unos minutos.'}
                        </p>
                    </div>
                )}

                {/* ══ TAB DIARIO ══ */}
                {!loading && !error && !sinDatos && activeTab === 'diario' && dia && (
                    <div className="space-y-6">
                        <div className="flex flex-wrap items-end justify-between gap-3 border-b border-zinc-800 pb-4">
                            <div>
                                <p className="text-xs font-semibold uppercase tracking-wide text-zinc-500">Datos del día</p>
                                <h2 className="mt-1 text-2xl font-bold text-white" data-testid="fecha-diario">
                                    {fmtFechaCompleta(dia.fecha)}
                                </h2>
                            </div>
                            <span className="rounded-full border border-zinc-700 bg-zinc-900 px-3 py-1 text-[11px] font-medium text-zinc-400">
                                Último día publicado
                            </span>
                        </div>

                        <h3 className="text-sm font-semibold uppercase tracking-wide text-zinc-400">Alumnos y actividad</h3>
                        <div className="grid grid-cols-2 lg:grid-cols-4 gap-4">
                            <KpiCard label="Alumnos activos" value={dia.alumnos_activos} icon={Users} color="border-blue-500"
                                onDetalle={() => abrirDesglose({ titulo: 'Alumnos activos', subtitulo: 'Hoy', nota: 'Alumnos con suscripción vigente hoy; las cuentas de prueba no se cuentan.', endpoint: '/api/v1/kpis/desglose/activos', params: {}, columnas: COLS_ACTIVOS })} />
                            <KpiCard label="Alumnos nuevos" value={dia.alumnos_nuevos} icon={UserPlus} color="border-green-500"
                                nota={`${dia.alumnos_migrados ?? 0} migrados de BoxMagic`}
                                onDetalle={() => desgloseAlumnosNuevos({ periodo: 'dia', fecha: dia?.fecha }, `Día ${fmtFechaCorta(dia.fecha)}`)} />
                            <KpiCard label="Asistentes del día" value={dia.asistentes_totales} icon={Activity} color="border-purple-500"
                                onDetalle={verKpiDiario('diario:asistentes_totales', dia.asistentes_totales)} />
                        </div>

                        {dia.alumnos_nuevos_por_origen && (
                            <>
                                <h3 className="text-sm font-semibold uppercase tracking-wide text-zinc-400">Alumnos nuevos por origen</h3>
                                <div className="grid grid-cols-2 lg:grid-cols-4 gap-4" data-testid="kpi-origen-diario">
                                    <KpiCard label="Invitación de alumno" value={dia.alumnos_nuevos_por_origen.referido ?? 0} icon={UserPlus} color="border-emerald-500"
                                        onDetalle={() => desgloseAlumnosPorOrigen('referido', 'Invitación de alumno', { periodo: 'dia', fecha: dia?.fecha }, `Día ${fmtFechaCorta(dia.fecha)}`)} />
                                    <KpiCard label="Instagram" value={dia.alumnos_nuevos_por_origen.instagram ?? 0} icon={UserPlus} color="border-pink-500"
                                        onDetalle={() => desgloseAlumnosPorOrigen('instagram', 'Instagram', { periodo: 'dia', fecha: dia?.fecha }, `Día ${fmtFechaCorta(dia.fecha)}`)} />
                                    <KpiCard label="Facebook" value={dia.alumnos_nuevos_por_origen.facebook ?? 0} icon={UserPlus} color="border-blue-500"
                                        onDetalle={() => desgloseAlumnosPorOrigen('facebook', 'Facebook', { periodo: 'dia', fecha: dia?.fecha }, `Día ${fmtFechaCorta(dia.fecha)}`)} />
                                    <KpiCard label="Directo" value={dia.alumnos_nuevos_por_origen.directo ?? 0} icon={UserPlus} color="border-zinc-500"
                                        onDetalle={() => desgloseAlumnosPorOrigen('directo', 'Directo', { periodo: 'dia', fecha: dia?.fecha }, `Día ${fmtFechaCorta(dia.fecha)}`)} />
                                </div>
                            </>
                        )}

                        <h3 className="text-sm font-semibold uppercase tracking-wide text-zinc-400">Clases y ocupación</h3>
                        <div className="grid grid-cols-2 lg:grid-cols-4 gap-4">
                            <KpiCard label="Clases ejecutadas" value={dia.clases_ejecutadas} icon={CalendarDays} color="border-cyan-500"
                                onDetalle={verKpiDiario('diario:clases_ejecutadas', dia.clases_ejecutadas)} />
                            <KpiCard label="Ocupación promedio"
                                value={numOrNull(dia.ocupacion_promedio) === null ? 'Sin datos' : numOrNull(dia.ocupacion_promedio)}
                                unit={numOrNull(dia.ocupacion_promedio) === null ? '' : '%'}
                                nota={textoOcupacion(numOrNull(dia.ocupacion_promedio), dia.ocupacion_detalle?.clases_con_asistencia, dia.ocupacion_detalle?.clases)}
                                icon={Percent} color="border-amber-500"
                                onDetalle={verKpiDiario('diario:ocupacion_promedio', numOrNull(dia.ocupacion_promedio), '%')} />
                            <KpiCard label="Reservas confirmadas" value={dia.reservas_confirmadas} icon={Gauge} color="border-sky-500"
                                onDetalle={verKpiDiario('diario:reservas_confirmadas', dia.reservas_confirmadas)} />
                            <KpiCard label="Cancelaciones" value={dia.cancellaciones} icon={TriangleAlert} color="border-red-500"
                                onDetalle={verKpiDiario('diario:cancellaciones', dia.cancellaciones)} />
                        </div>

                        <h3 className="text-sm font-semibold uppercase tracking-wide text-zinc-400">Ingresos del día</h3>
                        <div className="grid grid-cols-2 lg:grid-cols-4 gap-4">
                            <KpiCard label="Ingresos del día (bruto)" value={Number(dia.ingresos_total)} unit="CLP" icon={DollarSign} color="border-emerald-500"
                                onDetalle={() => abrirDesglose({ titulo: 'Ingresos del día (bruto)', subtitulo: dia ? `Día ${fmtFechaCorta(dia.fecha)}` : '', nota: 'Membresía + matrícula (transacciones) y pedidos de Bazar cobrados del día. Es BRUTO: no resta egresos.', endpoint: '/api/v1/kpis/desglose/ingresos', params: { periodo: 'dia', fecha: dia?.fecha }, columnas: COLS_INGRESOS_DIA })} />
                            <KpiCard label="Ingresos por membresía" value={Number(dia.ingresos_membresia)} unit="CLP" icon={Banknote} color="border-emerald-500"
                                onDetalle={verKpiDiario('diario:ingresos_membresia', Number(dia.ingresos_membresia), 'CLP')} />
                            <KpiCard label="Ingresos por bazar" value={Number(dia.ingresos_bazar)} unit="CLP" icon={ShoppingCart} color="border-teal-500"
                                onDetalle={() => abrirDesglose({ titulo: 'Ingresos por bazar', subtitulo: dia ? `Día ${fmtFechaCorta(dia.fecha)}` : '', nota: 'Pedidos de Bazar cobrados (validado/entregado) del día.', endpoint: '/api/v1/kpis/desglose/bazar', params: { periodo: 'dia', fecha: dia?.fecha }, columnas: COLS_BAZAR })} />
                        </div>

                        <ChartCard title="Últimos 7 días · asistentes vs reservas confirmadas">
                            <BarChart data={serieDiaria}>
                                <CartesianGrid strokeDasharray="3 3" stroke="#3f3f46" />
                                <XAxis dataKey="fecha" tickFormatter={fmtFechaCorta} stroke="#a1a1aa" fontSize={12} />
                                <YAxis stroke="#a1a1aa" fontSize={12} />
                                <Tooltip {...TOOLTIP_STYLE} />
                                <Bar dataKey="asistentes_totales" name="Asistentes" fill="#a855f7" radius={[4, 4, 0, 0]} />
                                <Bar dataKey="reservas_confirmadas" name="Reservas confirmadas" fill="#06b6d4" radius={[4, 4, 0, 0]} />
                            </BarChart>
                        </ChartCard>

                        <ChartCard title="Ingresos por día (CLP)">
                            <AreaChart data={serieDiaria}>
                                <CartesianGrid strokeDasharray="3 3" stroke="#3f3f46" />
                                <XAxis dataKey="fecha" tickFormatter={fmtFechaCorta} stroke="#a1a1aa" fontSize={12} />
                                <YAxis stroke="#a1a1aa" fontSize={12} />
                                <Tooltip {...TOOLTIP_STYLE} formatter={(v) => fmtCLP(v)} />
                                <Area type="monotone" dataKey="ingresos_total" name="Ingresos" stroke="#10b981" fill="#10b981" fillOpacity={0.25} />
                            </AreaChart>
                        </ChartCard>
                    </div>
                )}

                {/* ══ TAB MENSUAL: se eligió el MES EN CURSO y todavía no tiene fila ══ */}
                {!loading && !error && activeTab === 'mensual' && mesSinFila && mesSel && (
                    <div className="space-y-2" data-testid="mensual-mes-en-curso">
                        {selectorMes}
                        <p data-testid="nota-mes-en-curso-sin-kpis" className="text-sm text-gray-300">
                            {MESES[mesSel.month - 1]} {mesSel.year} está en curso: los números
                            de abajo son EN VIVO y PARCIALES hasta hoy. El cierre oficial del
                            mes se publica al terminar el mes.
                        </p>
                        {mesEnCurso && (
                            <div className="space-y-3 pt-2">
                                <p className="text-xs text-zinc-500">
                                    Números EN VIVO de {fmtMesLargo(mesSel.year, mesSel.month)} a hoy (parciales).
                                </p>
                                <div className="grid grid-cols-2 lg:grid-cols-4 gap-4">
                                    <KpiCard label="Alumnos nuevos" value={mesEnCurso.alumnos_nuevos ?? 0} icon={UserPlus} color="border-green-500"
                                        nota={`${mesEnCurso.alumnos_migrados ?? 0} migrados de BoxMagic`}
                                        onDetalle={() => desgloseAlumnosNuevos({ periodo: 'mes', year: mesSel.year, month: mesSel.month }, `${MESES[mesSel.month - 1]} ${mesSel.year}`)} />
                                </div>
                                <h3 className="text-sm font-semibold uppercase tracking-wide text-zinc-400">Ingresos y actividad (en vivo)</h3>
                                <div className="grid grid-cols-2 lg:grid-cols-4 gap-4" data-testid="kpi-actividad-mes-en-curso">
                                    <KpiCard label="Ingresos por membresía" value={mesEnCurso.ingresos_membresia ?? 0} unit="CLP" icon={Banknote} color="border-emerald-500"
                                        onDetalle={() => desgloseMes('/api/v1/kpis/desglose/ingresos-membresia', COLS_INGRESOS_MEMBRESIA, 'Ingresos por membresía', 'Membresías cobradas en el mes (caja de membresía, sin cuentas de prueba).')} />
                                    <KpiCard label="Clases ejecutadas" value={mesEnCurso.clases_ejecutadas ?? 0} icon={CalendarDays} color="border-sky-500"
                                        onDetalle={() => desgloseMes('/api/v1/kpis/desglose/clases', COLS_CLASES, 'Clases ejecutadas', 'Clases realizadas con al menos una reserva confirmada del período.', { esDinero: false, unidadFilas: { singular: 'clase', plural: 'clases' } })} />
                                    <KpiCard label="Asistentes" value={mesEnCurso.asistentes ?? 0} icon={Activity} color="border-purple-500"
                                        onDetalle={() => desgloseMes('/api/v1/kpis/desglose/asistencias', COLS_ACTIVIDAD, 'Asistencias', 'Asistencias reales marcadas en clases realizadas (sin cuentas de prueba).', { esDinero: false, unidadFilas: { singular: 'asistencia', plural: 'asistencias' } })} />
                                    <KpiCard label="Reservas confirmadas" value={mesEnCurso.reservas_confirmadas ?? 0} icon={Users} color="border-cyan-500"
                                        onDetalle={() => desgloseMes('/api/v1/kpis/desglose/reservas', COLS_ACTIVIDAD, 'Reservas confirmadas', 'Reservas confirmadas de clases realizadas (sin cuentas de prueba).', { esDinero: false, unidadFilas: { singular: 'reserva', plural: 'reservas' } })} />
                                    <KpiCard label="Cancelaciones" value={mesEnCurso.cancelaciones ?? 0} icon={TriangleAlert} color="border-red-500"
                                        onDetalle={() => desgloseMes('/api/v1/kpis/desglose/cancelaciones', COLS_ACTIVIDAD, 'Cancelaciones', 'Reservas canceladas de clases realizadas del período.', { esDinero: false, unidadFilas: { singular: 'cancelación', plural: 'cancelaciones' } })} />
                                    <KpiCard label="Ocupación promedio"
                                        value={numOrNull(mesEnCurso.ocupacion_promedio) === null ? 'Sin datos' : numOrNull(mesEnCurso.ocupacion_promedio)}
                                        unit={numOrNull(mesEnCurso.ocupacion_promedio) === null ? '' : '%'}
                                        nota={textoOcupacion(numOrNull(mesEnCurso.ocupacion_promedio), mesEnCurso.ocupacion_detalle?.clases_con_asistencia, mesEnCurso.ocupacion_detalle?.clases)}
                                        icon={Target} color="border-amber-500"
                                        onDetalle={() => desgloseMes('/api/v1/kpis/desglose/ocupacion', COLS_OCUPACION, 'Ocupación promedio', 'Asistencias confirmadas sobre el cupo de las clases realizadas. Solo hay porcentaje si hay asistencia marcada en al menos el 50% de las clases realizadas; si no, Sin datos.', { esDinero: false, sufijoTotal: '%', unidadFilas: { singular: 'clase', plural: 'clases' } })} />
                                    <KpiCard label="Asistencia promedio"
                                        value={numOrNull(mesEnCurso.asistencia_promedio) === null ? 'Sin datos' : numOrNull(mesEnCurso.asistencia_promedio)}
                                        unit={numOrNull(mesEnCurso.asistencia_promedio) === null ? '' : '%'}
                                        icon={Activity} color="border-purple-500"
                                        onDetalle={() => desgloseMes('/api/v1/kpis/desglose/asistencia', COLS_ASISTENCIA, 'Asistencia promedio', 'Asistencias confirmadas sobre las reservas confirmadas de las clases realizadas. Solo hay porcentaje si hay asistencia marcada en al menos el 50% de las clases realizadas; si no, Sin datos.', { esDinero: false, sufijoTotal: '%', unidadFilas: { singular: 'clase', plural: 'clases' } })} />
                                    <KpiCard label="Reservas sobre cupo"
                                        value={numOrNull(mesEnCurso.reservas_sobre_cupo) === null ? 'Sin datos' : numOrNull(mesEnCurso.reservas_sobre_cupo)}
                                        unit={numOrNull(mesEnCurso.reservas_sobre_cupo) === null ? '' : '%'}
                                        icon={Percent} color="border-sky-500"
                                        hint="Reservas confirmadas ÷ cupo. NO es asistencia real." />
                                </div>
                                {mesEnCurso.alumnos_nuevos_por_origen && (
                                    <>
                                        <h3 className="text-sm font-semibold uppercase tracking-wide text-zinc-400">Alumnos nuevos por origen</h3>
                                        <div className="grid grid-cols-2 lg:grid-cols-4 gap-4" data-testid="kpi-origen-mes-en-curso">
                                            <KpiCard label="Invitación de alumno" value={mesEnCurso.alumnos_nuevos_por_origen.referido ?? 0} icon={UserPlus} color="border-emerald-500"
                                                onDetalle={() => desgloseAlumnosPorOrigen('referido', 'Invitación de alumno', { periodo: 'mes', year: mesSel.year, month: mesSel.month }, `${MESES[mesSel.month - 1]} ${mesSel.year}`)} />
                                            <KpiCard label="Instagram" value={mesEnCurso.alumnos_nuevos_por_origen.instagram ?? 0} icon={UserPlus} color="border-pink-500"
                                                onDetalle={() => desgloseAlumnosPorOrigen('instagram', 'Instagram', { periodo: 'mes', year: mesSel.year, month: mesSel.month }, `${MESES[mesSel.month - 1]} ${mesSel.year}`)} />
                                            <KpiCard label="Facebook" value={mesEnCurso.alumnos_nuevos_por_origen.facebook ?? 0} icon={UserPlus} color="border-blue-500"
                                                onDetalle={() => desgloseAlumnosPorOrigen('facebook', 'Facebook', { periodo: 'mes', year: mesSel.year, month: mesSel.month }, `${MESES[mesSel.month - 1]} ${mesSel.year}`)} />
                                            <KpiCard label="Directo" value={mesEnCurso.alumnos_nuevos_por_origen.directo ?? 0} icon={UserPlus} color="border-zinc-500"
                                                onDetalle={() => desgloseAlumnosPorOrigen('directo', 'Directo', { periodo: 'mes', year: mesSel.year, month: mesSel.month }, `${MESES[mesSel.month - 1]} ${mesSel.year}`)} />
                                        </div>
                                    </>
                                )}
                            </div>
                        )}
                    </div>
                )}

                {/* ══ TAB MENSUAL ══ */}
                {!loading && !error && !sinDatos && activeTab === 'mensual' && mes && (
                    <div className="space-y-6" data-testid="tab-mensual">
                        <AvisoCarga
                            secciones={erroresCarga}
                            variante="oscura"
                            onReintentar={() => cargarMensual(mesSel)}
                        />
                        <div className="space-y-3">
                            {selectorMes}
                            {notaMesEnCurso}
                            <div className="flex flex-wrap items-end justify-between gap-3 border-b border-zinc-800 pb-4">
                                <div>
                                    <p className="text-xs font-semibold uppercase tracking-wide text-zinc-500">
                                        {mesParcial ? 'Mes en curso' : 'Mes cerrado'}
                                    </p>
                                    <h2 className="mt-1 text-2xl font-bold text-white" data-testid="mes-mensual-explicito">
                                        {fmtMesLargo(mes.year, mes.month)}
                                    </h2>
                                    {mes.actualizado_en && (
                                        <p className="mt-0.5 text-[11px] text-zinc-500" data-testid="mes-calculado-en">
                                            Calculado el {fmtFechaCompleta(String(mes.actualizado_en).slice(0, 10))}
                                        </p>
                                    )}
                                </div>
                                <div className="flex flex-wrap items-center gap-2 text-[11px] text-zinc-400">
                                    {mesParcial ? (
                                        <span className="rounded-full bg-amber-900/40 px-2 py-0.5 font-bold uppercase tracking-wide text-amber-300">
                                            parcial
                                        </span>
                                    ) : (
                                        <span className="rounded-full border border-emerald-800 bg-emerald-900/30 px-2 py-0.5 font-semibold uppercase tracking-wide text-emerald-300">
                                            cerrado
                                        </span>
                                    )}
                                    {mesCerradoConDatos && !volverAlCerrado ? (
                                        <span>Último mes cerrado con datos</span>
                                    ) : null}
                                </div>
                            </div>
                        </div>

                        {/* Tarjetas del MES CERRADO: el período está en el encabezado
                            y en el caption, no repetido en cada tarjeta. */}
                        <h3 className="text-sm font-semibold uppercase tracking-wide text-zinc-400">Finanzas del mes</h3>
                        <p className="text-xs text-zinc-500">
                            Todos los valores corresponden a {fmtMesLargo(mes.year, mes.month)}
                            {mesParcial ? ' (mes en curso, parcial)' : ' (mes cerrado)'}.
                        </p>
                        <div className="grid grid-cols-2 md:grid-cols-3 xl:grid-cols-5 gap-4">
                            <KpiCard label="MRR al cierre (mensualizado)" value={numOrNull(mes.mrr)} unit="CLP" icon={Banknote} color="border-emerald-500"
                                onDetalle={() => abrirDesglose({ titulo: 'MRR al cierre (mensualizado)', subtitulo: mes ? `${MESES[mes.month - 1]} ${mes.year}` : '', nota: 'Suscripciones de planes comerciales vigentes al cierre del mes. Los planes extendidos (trimestral/semestral/anual) aportan su precio total dividido por los meses del período; los normales, su precio de lista. Un alumno con 2 planes cuenta 2.', endpoint: '/api/v1/kpis/desglose/mrr', params: { year: mes?.year, month: mes?.month }, columnas: COLS_MRR })} />
                            <KpiCard label="Ingreso neto del mes" value={numOrNull(mes.ingresos_total)} unit="CLP" icon={DollarSign} color="border-blue-500"
                                onDetalle={() => abrirDesglose({ titulo: 'Ingreso neto del mes', subtitulo: mes ? `${MESES[mes.month - 1]} ${mes.year}` : '', nota: 'Ingresos menos egresos registrados en Finanzas durante el mes (caja neta). El detalle lista ingresos y egresos por separado.', endpoint: '/api/v1/kpis/desglose/ingresos', params: { periodo: 'mes', year: mes?.year, month: mes?.month }, columnas: COLS_INGRESOS_MES })} />
                            {/* Ventas del Bazar: tarjeta APARTE del MRR y del ingreso del mes. */}
                            <KpiCard label="Ventas Bazar" value={numOrNull(mes.ingresos_bazar)} unit="CLP" icon={ShoppingCart} color="border-teal-500"
                                onDetalle={() => abrirDesglose({ titulo: 'Ventas Bazar', subtitulo: mes ? `${MESES[mes.month - 1]} ${mes.year}` : '', nota: 'Pedidos de Bazar cobrados (validado/entregado) del mes.', endpoint: '/api/v1/kpis/desglose/bazar', params: { periodo: 'mes', year: mes?.year, month: mes?.month }, columnas: COLS_BAZAR })} />
                            <KpiCard
                                label="Conversión prueba→plan"
                                value={conversionMes}
                                unit={conversionMes === null ? '' : '%'}
                                icon={TrendingUp}
                                color="border-green-500"
                                hint={hintConversionMes + notaSnapshot}
                                onDetalle={() => abrirDesglose({ titulo: 'Conversión prueba→plan', subtitulo: mes ? `${MESES[mes.month - 1]} ${mes.year}` : '', nota: 'Cohorte de alumnos en prueba del período y su estado (en prueba / hizo clase / compró plan).', endpoint: '/api/v1/kpis/desglose/conversion', params: { periodo: 'mes', year: mes?.year, month: mes?.month }, columnas: COLS_CONVERSION })}
                            />
                            <KpiCard label="Riesgo de abandono" value={numOrNull(mes.churn_rate)} unit={numOrNull(mes.churn_rate) === null ? '' : '%'} icon={TriangleAlert} color="border-red-500"
                                hint={notaSnapshot || undefined}
                                onDetalle={() => abrirDesglose({ titulo: 'Alumnos en riesgo', subtitulo: 'Hoy', nota: 'Alumnos activos con riesgo CRÍTICO o ALTO (crítico + alto).', endpoint: '/api/v1/kpis/desglose/riesgo', params: {}, columnas: COLS_RIESGO })} />
                        </div>

                        <h3 className="text-sm font-semibold uppercase tracking-wide text-zinc-400">Actividad y ocupación</h3>
                        <div className="grid grid-cols-2 lg:grid-cols-4 gap-4">
                            <KpiCard label="Alumnos con plan comercial (inicio)" value={mes.alumnos_activos_inicio} icon={Users} color="border-sky-500"
                                hint={notaSnapshot || undefined}
                                onDetalle={() => abrirDesglose({ titulo: 'Alumnos activos (hoy)', subtitulo: 'Hoy', nota: 'Alumnos activos de hoy (suscripción vigente hoy, sin el Pase de regreso ni cuentas de prueba). La tarjeta es el inicio del mes con plan comercial: otra ventana.', endpoint: '/api/v1/kpis/desglose/activos', params: {}, columnas: COLS_ACTIVOS })} />
                            <KpiCard label="Asistencia real"
                                value={numOrNull(mes.asistencia_promedio) === null ? 'Sin datos' : numOrNull(mes.asistencia_promedio)}
                                unit={numOrNull(mes.asistencia_promedio) === null ? '' : '%'}
                                icon={Activity} color="border-purple-500"
                                onDetalle={verKpiMensual('mensual:asistencia_promedio', numOrNull(mes.asistencia_promedio), '%')} />
                            <KpiCard label="Frecuencia semanal" value={numOrNull(mes.frecuencia_semanal)} unit="clases/sem" icon={Gauge} color="border-cyan-500"
                                onDetalle={verKpiMensual('mensual:frecuencia_semanal', numOrNull(mes.frecuencia_semanal), 'clases/sem')} />
                            <KpiCard label="Ocupación promedio"
                                value={numOrNull(mes.ocupacion_promedio) === null ? 'Sin datos' : numOrNull(mes.ocupacion_promedio)}
                                unit={numOrNull(mes.ocupacion_promedio) === null ? '' : '%'}
                                nota={textoOcupacion(numOrNull(mes.ocupacion_promedio), mes.ocupacion_detalle?.clases_con_asistencia ?? mes.clases_con_asistencia, mes.ocupacion_detalle?.clases ?? mes.clases_realizadas)}
                                icon={Target} color="border-amber-500"
                                onDetalle={verKpiMensual('mensual:ocupacion_promedio', numOrNull(mes.ocupacion_promedio), '%')} />
                        </div>

                        <h3 className="text-sm font-semibold uppercase tracking-wide text-zinc-400">Alumnos nuevos</h3>
                        <div className="grid grid-cols-2 lg:grid-cols-4 gap-4">
                            <KpiCard label="Alumnos nuevos" value={mes.alumnos_nuevos ?? 0} icon={UserPlus} color="border-green-500"
                                nota={`${mes.alumnos_migrados ?? 0} migrados de BoxMagic`}
                                onDetalle={() => desgloseAlumnosNuevos({ periodo: 'mes', year: mes.year, month: mes.month }, `${MESES[mes.month - 1]} ${mes.year}`)} />
                        </div>
                        {mes.alumnos_nuevos_por_origen && (
                            <>
                                <h3 className="text-sm font-semibold uppercase tracking-wide text-zinc-400">Alumnos nuevos por origen</h3>
                                <div className="grid grid-cols-2 lg:grid-cols-4 gap-4" data-testid="kpi-origen-mensual">
                                    <KpiCard label="Invitación de alumno" value={mes.alumnos_nuevos_por_origen.referido ?? 0} icon={UserPlus} color="border-emerald-500"
                                        onDetalle={() => desgloseAlumnosPorOrigen('referido', 'Invitación de alumno', { periodo: 'mes', year: mes.year, month: mes.month }, `${MESES[mes.month - 1]} ${mes.year}`)} />
                                    <KpiCard label="Instagram" value={mes.alumnos_nuevos_por_origen.instagram ?? 0} icon={UserPlus} color="border-pink-500"
                                        onDetalle={() => desgloseAlumnosPorOrigen('instagram', 'Instagram', { periodo: 'mes', year: mes.year, month: mes.month }, `${MESES[mes.month - 1]} ${mes.year}`)} />
                                    <KpiCard label="Facebook" value={mes.alumnos_nuevos_por_origen.facebook ?? 0} icon={UserPlus} color="border-blue-500"
                                        onDetalle={() => desgloseAlumnosPorOrigen('facebook', 'Facebook', { periodo: 'mes', year: mes.year, month: mes.month }, `${MESES[mes.month - 1]} ${mes.year}`)} />
                                    <KpiCard label="Directo" value={mes.alumnos_nuevos_por_origen.directo ?? 0} icon={UserPlus} color="border-zinc-500"
                                        onDetalle={() => desgloseAlumnosPorOrigen('directo', 'Directo', { periodo: 'mes', year: mes.year, month: mes.month }, `${MESES[mes.month - 1]} ${mes.year}`)} />
                                </div>
                            </>
                        )}

                        <ChartCard title={`Últimos ${serieMensual.length} meses con datos · Ingresos recurrentes e ingresos totales (CLP)`}>
                            <AreaChart data={serieMensual}>
                                <CartesianGrid strokeDasharray="3 3" stroke="#3f3f46" />
                                <XAxis dataKey="month" tickFormatter={(mm) => MESES[Number(mm) - 1]} stroke="#a1a1aa" fontSize={12} />
                                <YAxis stroke="#a1a1aa" fontSize={12} />
                                <Tooltip {...TOOLTIP_STYLE} formatter={(v) => fmtCLP(v)} />
                                <Area type="monotone" dataKey="mrr" name="Ingresos recurrentes" stroke="#f97316" fill="#f97316" fillOpacity={0.25} />
                                <Area type="monotone" dataKey="ingresos_total" name="Ingresos" stroke="#10b981" fill="#10b981" fillOpacity={0.2} />
                            </AreaChart>
                        </ChartCard>
                    </div>
                )}

                {/* ══ TAB BI (Inteligencia de Negocio) ══ */}
                {/* ── BI BLOQUEADA: 6 meses desde la primera activación ── */}
                {activeTab === 'bi' && estadoBi?.bloqueada && (
                    <div className="rounded-lg border border-zinc-700 bg-zinc-900 p-6"
                        data-testid="bi-bloqueada">
                        <h2 className="text-lg font-semibold text-white">Inteligencia de negocio</h2>
                        <p className="mt-2 text-sm text-zinc-300" data-testid="bi-bloqueada-texto">
                            {textoBloqueoBi(estadoBi)}
                        </p>
                        <p className="mt-3 text-[11px] leading-relaxed text-zinc-500">
                            El pronóstico, el riesgo, la estacionalidad y el resto de los análisis
                            se calculan con modelos que necesitan seis meses de datos reales del box.
                            Los KPIs Diario y Mensual no se ven afectados.
                        </p>
                    </div>
                )}

                {!loading && !error && !sinDatos && activeTab === 'bi'
                    && !estadoBi?.bloqueada && (
                    <div className="space-y-6" data-testid="tab-bi">
                        {/* Si GET /reportes/ falla, los alumnos activos y el ARPU de HOY
                            no tienen de dónde salir: se avisa con Reintentar en vez de
                            dejar la tarjeta vacía como si el número no existiera. */}
                        <AvisoCarga
                            secciones={erroresCarga}
                            variante="oscura"
                            onReintentar={cargarBi}
                        />
                        {/* Las alertas operativas se muestran al final del BI para que
                            la fila superior sea la del mockup (activos, riesgo y MRR). */}


                        {/* ── Fila superior del mockup: activos HOY, riesgo HOY y MRR
                            del último MES CERRADO, cada uno con su período. ── */}
                        <h3 className="text-sm font-semibold uppercase tracking-wide text-zinc-400">Resumen de hoy y del mes cerrado</h3>
                        <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-4 gap-4">
                            <KpiCard
                                label="Alumnos activos"
                                value={alumnosActivosBi}
                                icon={Users}
                                color="border-sky-500"
                                hint="Hoy · con suscripción vigente"
                                onDetalle={verKpiBi('bi:alumnos_activos', alumnosActivosBi, '', 'Hoy · con suscripción vigente')}
                            />
                            <KpiCard
                                label="Alumnos en riesgo"
                                value={alumnosRiesgoBi}
                                icon={TriangleAlert}
                                color="border-red-500"
                                hint="Hoy · crítico + alto entre los alumnos activos"
                                onDetalle={verKpiBi('bi:alumnos_riesgo', alumnosRiesgoBi, '', 'Hoy · crítico + alto entre los alumnos activos (misma base de Alumnos activos)')}
                            />
                            <KpiCard
                                label="Ingresos Recurrentes Mensuales (MRR)"
                                value={numOrNull(mrrHoy ?? mesBi?.mrr)}
                                unit="CLP"
                                icon={Banknote}
                                color="border-emerald-500"
                                hint="Hoy · MRR confirmado (mismo número y corte que Dashboard/Reportes)"
                                nota={`MRR estimado (cargas sin cobro): ${fmtCLP(mrrEstimado || 0)} · no se suma`}
                                onDetalle={verKpiBi('bi:mrr', numOrNull(mrrHoy ?? mesBi?.mrr), 'CLP',
                                    'Hoy · MRR confirmado (mismo número y corte que Dashboard/Reportes)')}
                            />
                            <KpiCard
                                label="Vencimientos próximos 7 días"
                                value={vencimientosProximos}
                                icon={CalendarDays}
                                color="border-orange-500"
                                hint="Próximos 7 días · suscripciones vigentes sin cuentas de prueba — Clic para ver la lista"
                                onDetalle={() => navigate('/admin/fidelizacion?filtro=plan_urgente')}
                            />
                        </div>

                        {/* ── Embudo por cohorte (último mes cerrado) ── */}
                        <h3 className="text-sm font-semibold uppercase tracking-wide text-zinc-400">Conversión prueba → plan por cohorte</h3>
                        <div className="bg-zinc-900 rounded-lg shadow p-6" data-testid="bi-funnel">
                            <div className="flex flex-wrap items-start justify-between gap-2">
                                <div>
                                    <h3 className="text-lg font-semibold text-white">Embudo de la cohorte</h3>
                                    <p className="text-xs text-zinc-500">
                                        {periodoBiTexto
                                            ? `Cohorte ${periodoBiTexto} · alumnos que empezaron prueba en el mes`
                                            : 'Sin mes cerrado con datos'}
                                    </p>
                                </div>
                                <span className="rounded-full border border-zinc-700 px-2 py-0.5 text-[11px] font-medium text-zinc-400">
                                    Base mínima: {MIN_BASE_CONVERSION} alumnos
                                </span>
                            </div>

                            {mesBi ? (
                                <div className="mt-4 space-y-4">
                                    {pasosFunnelBi.map((f) => {
                                        const pct = funnelSuficiente && baseFunnelBi > 0 && f.valor !== null
                                            ? Math.min(100, (f.valor / baseFunnelBi) * 100)
                                            : null;
                                        return (
                                            <div key={f.label}>
                                                <div className="flex items-center justify-between text-sm mb-1">
                                                    <span className="text-gray-400">{f.label}</span>
                                                    <span className="text-white font-semibold">
                                                        {f.valor === null ? 'n/d' : f.valor}
                                                        {pct !== null && (
                                                            <span className="ml-2 text-xs font-normal text-zinc-400">
                                                                {pct.toFixed(1)}%
                                                            </span>
                                                        )}
                                                        {pct === null && (
                                                            <span className="ml-2 text-xs font-normal text-zinc-500">n/d</span>
                                                        )}
                                                    </span>
                                                </div>
                                                <div className="h-2 bg-zinc-800 rounded-full overflow-hidden">
                                                    <div className={`h-full ${f.color}`} style={{ width: `${pct ?? 0}%` }} />
                                                </div>
                                            </div>
                                        );
                                    })}
                                    <div className="pt-3 border-t border-zinc-800 flex items-center justify-between">
                                        <span className="text-sm text-gray-400">Conversión prueba → plan</span>
                                        <span className="text-xl font-bold text-white">
                                            {conversionBi === null ? 'n/d' : `${Number(conversionBi)}%`}
                                        </span>
                                    </div>
                                    {!funnelSuficiente && (
                                        <p className="text-[11px] leading-relaxed text-zinc-500">
                                            El porcentaje se publica sólo con una base de {MIN_BASE_CONVERSION} alumnos o más.
                                            Con {baseFunnelBi === null ? 'n/d' : baseFunnelBi} alumnos en prueba,
                                            la conversión queda en n/d.
                                        </p>
                                    )}
                                </div>
                            ) : (
                                <p className="mt-4 text-sm text-zinc-400">
                                    n/d — no hay un mes cerrado con KPIs para calcular el embudo.
                                </p>
                            )}
                        </div>

                        {/* ── Retención por cohorte + vida promedio (sólo activos) ── */}
                        <div className="flex items-start justify-between gap-3">
                            <h3 className="text-sm font-semibold uppercase tracking-wide text-zinc-400">Retención por cohorte y vida promedio</h3>
                            {cohortes?.cohortes?.length > 0 && (
                                <button
                                    type="button"
                                    onClick={() => setDetalle('cohortes')}
                                    aria-label="Ampliar: Cohortes de retención"
                                    className="shrink-0 rounded border border-zinc-600 px-2 py-0.5 text-xs font-medium text-zinc-300 transition hover:bg-zinc-700/60 hover:text-white"
                                >
                                    Ampliar
                                </button>
                            )}
                        </div>
                        <div className="grid grid-cols-1 lg:grid-cols-3 gap-6">
                            <div className="lg:col-span-2">
                                {cohortes?.cohortes?.length > 0 ? tablaCohortes : (
                                    <div className="rounded-lg border border-zinc-700 bg-zinc-900 p-6 text-sm text-zinc-400">
                                        n/d — no hay datos de cohortes de retención.
                                    </div>
                                )}
                            </div>
                            <div>
                                <KpiCard
                                    label="Vida promedio del alumno"
                                    value={vidaMesesBi}
                                    unit="meses"
                                    icon={Users}
                                    color="border-purple-500"
                                    hint={vidaNBi !== null
                                        ? `Sólo alumnos activos · ${vidaNBi} alumnos`
                                        : 'Sólo alumnos activos'}
                                    onDetalle={verKpiBi('bi:vida_promedio', vidaMesesBi, 'meses',
                                        `${vidaDiasBi === null ? 'n/d' : `${vidaDiasBi} días`} · ${vidaNBi === null ? 'n/d' : `${vidaNBi} alumnos activos`}`)}
                                />
                                <p className="mt-1 text-[11px] leading-relaxed text-zinc-500">
                                    {vidaDiasBi === null ? 'n/d' : `${vidaDiasBi} días`} · base: alumnos activos.
                                    Excluye rechazados, bajas y cuentas de prueba.
                                </p>
                            </div>
                        </div>

                        {/* ── Asistencia real + ocupación del último mes cerrado ── */}
                        <h3 className="text-sm font-semibold uppercase tracking-wide text-zinc-400">Asistencia real y ocupación</h3>
                        <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
                            <KpiCard
                                label="Asistencia real"
                                value={asistenciaBi === null ? 'Sin datos' : asistenciaBi}
                                unit={asistenciaBi === null ? '' : '%'}
                                icon={Activity}
                                color="border-purple-500"
                                hint={periodoBiTexto ? `Mes cerrado · ${periodoBiTexto}` : 'Sin mes cerrado'}
                                onDetalle={verKpiBi('bi:asistencia_real', asistenciaBi, '%',
                                    periodoBiTexto ? `Mes cerrado · ${periodoBiTexto}` : 'Sin mes cerrado')}
                            />
                            <KpiCard
                                label="Ocupación"
                                value={ocupacionBi === null ? 'Sin datos' : ocupacionBi}
                                unit={ocupacionBi === null ? '' : '%'}
                                icon={Target}
                                color="border-amber-500"
                                hint={periodoBiTexto ? `Mes cerrado · ${periodoBiTexto}` : 'Sin mes cerrado'}
                                nota={textoOcupacion(
                                    ocupacionBi,
                                    mesBi?.ocupacion_detalle?.clases_con_asistencia ?? mesBi?.clases_con_asistencia,
                                    mesBi?.ocupacion_detalle?.clases ?? mesBi?.clases_realizadas)}
                                onDetalle={verKpiBi('bi:ocupacion', ocupacionBi, '%',
                                    periodoBiTexto ? `Mes cerrado · ${periodoBiTexto}` : 'Sin mes cerrado')}
                            />
                        </div>

                        {/* ── Forecast y riesgo (modelos reentrenados con datos reales) ── */}
                        <h3 className="text-sm font-semibold uppercase tracking-wide text-zinc-400">Forecast y riesgo</h3>
                        <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
                            {forecast.length ? (
                                <ChartCard title="Pronóstico de ingresos (CLP)"
                                    onAmpliar={() => setDetalle('forecast')}>
                                    {chartForecast}
                                </ChartCard>
                            ) : (
                                <div className="flex h-full min-h-64 items-center justify-center rounded-lg border border-zinc-700 bg-zinc-900 p-6 text-sm text-zinc-400">
                                    n/d — no hay proyección disponible.
                                </div>
                            )}

                            <div className="bg-zinc-900 rounded-lg shadow p-6" data-testid="bi-risk">
                                <div className="flex items-start justify-between gap-3">
                                    <div>
                                        <h3 className="text-lg font-semibold text-white">Riesgo de abandono</h3>
                                        <p className="text-xs text-zinc-500">
                                            Alumnos con riesgo alto o crítico del modelo.
                                        </p>
                                    </div>
                                    <TriangleAlert className="h-6 w-6 text-red-500" />
                                </div>
                                <div className="mt-4 grid grid-cols-3 gap-3 text-center">
                                    {[
                                        { label: 'Crítico', valor: criticosBi, color: 'text-red-400' },
                                        { label: 'Alto', valor: altosBi, color: 'text-orange-400' },
                                        { label: 'Medio', valor: mediosBi, color: 'text-yellow-400' },
                                    ].map((r) => (
                                        <div key={r.label} className="rounded-lg border border-zinc-800 bg-zinc-950/40 p-3">
                                            <p className="text-[11px] uppercase tracking-wide text-zinc-500">{r.label}</p>
                                            <p className={`mt-1 text-2xl font-bold ${r.color}`}>
                                                {r.valor === null ? 'n/d' : r.valor}
                                            </p>
                                        </div>
                                    ))}
                                </div>
                                <div className="mt-4 flex flex-wrap items-center justify-between gap-2 border-t border-zinc-800 pt-3">
                                    <p className="text-sm text-zinc-300">
                                        Alto + crítico: <span className="font-semibold text-white">{alumnosRiesgoBi === null ? 'n/d' : alumnosRiesgoBi}</span>
                                    </p>
                                    <button
                                        type="button"
                                        onClick={() => navigate('/admin/fidelizacion?filtro=total')}
                                        className="rounded border border-zinc-600 px-2 py-1 text-xs font-medium text-orange-300 transition hover:bg-zinc-700/60 hover:text-orange-200"
                                    >
                                        Ver alumnos
                                    </button>
                                </div>
                            </div>
                        </div>
                        <p className="text-[11px] leading-relaxed text-zinc-500">
                            El pronóstico y el riesgo son estimaciones de modelos que se reentrenan con datos
                            reales del box. No son datos cerrados: si la base cambia, la próxima corrida
                            actualiza ambos modelos.
                        </p>

                        {/* Análisis complementario: proyección rápida y estacionalidad. */}
                        {churn?.insight?.mensajes?.length > 0 && (
                            <div className="bg-zinc-900 border border-zinc-700 rounded-lg p-5">
                                <div className="mb-3 flex items-center gap-2">
                                    <Sparkles className="w-5 h-5 text-orange-500" />
                                    <h2 className="font-semibold text-white">Alertas operativas</h2>
                                </div>
                                <ul className="space-y-2">
                                    {churn.insight.mensajes.map((m, i) => (
                                        <li key={i} className="flex gap-2 text-sm text-zinc-200">
                                            <span className="text-orange-500 shrink-0">•</span>
                                            <span>
                                                {m}
                                                {churn.insight.reglas?.[i] === 'riesgo_con_plan' && (
                                                    <button
                                                        type="button"
                                                        onClick={() => navigate('/admin/fidelizacion?filtro=plan_urgente')}
                                                        aria-label="Ver en Fidelizacion los alumnos de esta alerta"
                                                        className="ml-2 rounded border border-zinc-600 px-2 py-0.5 text-xs font-medium text-orange-300 hover:bg-zinc-700/60 hover:text-orange-200"
                                                    >
                                                        Ver alumnos
                                                    </button>
                                                )}
                                            </span>
                                        </li>
                                    ))}
                                </ul>
                            </div>
                        )}

                        <h3 className="text-sm font-semibold uppercase tracking-wide text-zinc-400">Proyección y estacionalidad</h3>
                        <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
                            <KpiCard
                                label="Proyección mes 1"
                                value={forecast.length ? Number(forecast[0].ingresos_predicho) : null}
                                unit="CLP"
                                icon={TrendingUp}
                                color="border-orange-500"
                                onDetalle={verKpiBi('bi:forecast_mes1',
                                    forecast.length ? Number(forecast[0].ingresos_predicho) : null,
                                    'CLP', 'Estimación del mes que viene')}
                            />
                            {/* Estacionalidad (índice por mes del año): tercer bloque de la
                                fila. Se clickea (o se abre con Enter/Espacio) y abre el
                                DetalleModal, el MISMO patrón de los otros gráficos del BI. */}
                            <div
                                role="button"
                                tabIndex={0}
                                onClick={() => setDetalle('estacionalidad')}
                                onKeyDown={(e) => {
                                    if (e.key === 'Enter' || e.key === ' ') {
                                        e.preventDefault();
                                        setDetalle('estacionalidad');
                                    }
                                }}
                                title="Ver el detalle ampliado"
                                data-testid="card-estacionalidad"
                                className="bg-zinc-900 rounded-lg shadow p-6 border-l-4 border-sky-500 cursor-zoom-in"
                            >
                                <div className="flex justify-between items-start">
                                    <div>
                                        <p className="text-sm text-gray-400 uppercase tracking-wide">
                                            Estacionalidad
                                        </p>
                                        <p className="text-3xl font-bold text-white mt-2"
                                            data-testid="estacionalidad-mes-fuerte">
                                            {mesFuerte ? mesFuerte.label : 'n/d'}
                                            {mesFuerte && (
                                                <span className="text-lg ml-2 text-gray-500"
                                                    title="1,00× = mes promedio">
                                                    {fmtIndice(mesFuerte.indice_ingresos)}
                                                </span>
                                            )}
                                        </p>
                                    </div>
                                    <CalendarDays className="w-8 h-8 text-gray-600" />
                                </div>
                                <p className="mt-1 text-[11px] text-zinc-500">
                                    {avisoInsuficiente
                                        ? `${estacionalidad.meses_con_datos} de ${estacionalidad.minimo_meses} meses con datos`
                                        : (mesFuerte && mesDebil
                                            ? `Mes más fuerte vs ${mesDebil.label} (${fmtIndice(mesDebil.indice_ingresos)})`
                                            : 'Todavía sin meses cerrados con datos')}
                                    {' · '}1,00× = mes promedio
                                </p>
                                <div className="mt-3 h-16">
                                    {filasEstacionalidad.length > 0 && (
                                        <ResponsiveContainer width="100%" height="100%">
                                            {chartEstacionalidad}
                                        </ResponsiveContainer>
                                    )}
                                </div>
                            </div>
                        </div>

                        {/* Aviso de honestidad: con menos de 12 meses cerrados no se publica
                            como "estacionalidad" (un año es el mínimo para un perfil). */}
                        {avisoInsuficiente && (
                            <div
                                data-testid="aviso-estacionalidad"
                                role="status"
                                className="rounded-xl border border-amber-600 bg-amber-900/30 px-4 py-3 text-sm text-amber-200"
                            >
                                ⚠️ Aún no hay suficiente historia para calcular la estacionalidad:
                                se necesitan {estacionalidad.minimo_meses} meses y hay{' '}
                                {estacionalidad.meses_con_datos}. El gráfico se completa
                                automáticamente a medida que cierran los meses.
                            </div>
                        )}

                        {/* ── Bloque financiero: ticket, matrícula y LTV ──
                            El ticket y la vida salen de GET /kpis/financiero; el ARPU se
                            REUSA de GET /reportes/ (misma definición que Reportes.jsx). */}
                        <div className="bg-zinc-900 border border-zinc-700 rounded-lg p-5">
                            <div className="mb-4 flex items-center gap-2">
                                <Banknote className="w-5 h-5 text-emerald-500" />
                                <h2 className="font-semibold text-white">Financiero</h2>
                            </div>
                            <div className="grid grid-cols-2 lg:grid-cols-3 gap-4">
                                <div>
                                    <KpiCard
                                        label="Ticket promedio"
                                        value={financiero?.ticket_promedio?.global ?? null}
                                        unit="CLP"
                                        icon={Banknote}
                                        color="border-emerald-500"
                                        onDetalle={verKpiBi('bi:ticket_promedio',
                                            financiero?.ticket_promedio?.global ?? null, 'CLP',
                                            `Membresías (${financiero?.ticket_promedio?.n_transacciones ?? 'n/d'} compras)`)}
                                    />
                                    <p className="mt-1 text-[11px] text-zinc-500">
                                        Membresías ({financiero?.ticket_promedio?.n_transacciones ?? 'n/d'} transacciones)
                                    </p>
                                </div>
                                <div>
                                    <KpiCard
                                        label="Matrícula"
                                        value={financiero?.matricula?.ingreso_total ?? null}
                                        unit="CLP"
                                        icon={Banknote}
                                        color="border-orange-500"
                                        onDetalle={verKpiBi('bi:matricula',
                                            financiero?.matricula?.ingreso_total ?? null, 'CLP',
                                            `Matrículas (${financiero?.matricula?.n_transacciones ?? 'n/d'} cobros)`)}
                                    />
                                    <p className="mt-1 text-[11px] text-zinc-500">
                                        {financiero?.matricula?.n_transacciones ?? 'n/d'} cobros ·
                                        {' '}ticket {financiero?.matricula?.global != null
                                            ? fmtCLP(financiero.matricula.global)
                                            : 'n/d'}
                                    </p>
                                </div>
                                <div>
                                    <KpiCard
                                        label="LTV estimado"
                                        value={ltvEstimado}
                                        unit="CLP"
                                        icon={TrendingUp}
                                        color="border-sky-500"
                                        onDetalle={verKpiBi('bi:ltv_estimado', ltvEstimado, 'CLP',
                                            `ARPU ${arpu != null ? fmtCLP(arpu) : 'n/d'} × ${financiero?.vida?.vida_promedio_meses ?? 'n/d'} meses`)}
                                    />
                                    <p className="mt-1 text-[11px] text-zinc-500">
                                        ARPU {arpu != null ? fmtCLP(arpu) : 'n/d'} × {financiero?.vida?.vida_promedio_meses ?? 'n/d'} meses
                                    </p>
                                </div>
                            </div>

                            {financiero?.ticket_promedio?.por_plan?.length > 0 && (
                                <div className="mt-5">
                                    <h3 className="mb-2 text-sm font-semibold text-zinc-300">
                                        Ticket promedio por plan (top 8 por ingreso)
                                    </h3>
                                    <DataTable
                                        columns={[
                                            { key: 'plan', label: 'Plan' },
                                            { key: 'precio_lista', label: 'Precio de lista', render: (v) => fmtCLP(v) },
                                            { key: 'ticket_promedio', label: 'Ticket promedio', render: (v) => fmtCLP(v) },
                                            { key: 'suscripciones', label: 'Suscripciones' },
                                            { key: 'n_transacciones', label: 'Transacciones' },
                                            { key: 'ingreso_total', label: 'Ingreso total', render: (v) => fmtCLP(v) },
                                        ]}
                                        data={financiero.ticket_promedio.por_plan.slice(0, 8)}
                                    />
                                </div>
                            )}

                            <p className="mt-3 text-[11px] leading-relaxed text-zinc-500">
                                <span className="text-zinc-400">LTV = ARPU mensual × vida promedio (meses).</span>
                                {' '}El ARPU es el de Reportes (ingresos netos del mes ÷ alumnos
                                activos), para que no haya dos versiones del mismo número. Vida
                                promedio: {financiero?.vida?.formula ?? 'n/d'}.
                                {financiero?.vida?.limitaciones ? ` (${financiero.vida.limitaciones})` : ''}
                                {' '}No se calcula CAC: {financiero?.nota_cac ?? 'no hay dato de costo de adquisición.'}
                            </p>
                        </div>

                        <div className="grid grid-cols-1 gap-6">
                            {/* Pico vs valle: oferta real por turno (clases y cupo) y, cuando
                                el join asistencias->clase tenga datos, la asistencia promedio
                                por clase. ChartCard admite UN solo gráfico -> las notas van
                                como caption hermano. */}
                            <div>
                                <ChartCard title="Concurrencia por bloque horario (pico vs valle)"
                                    onAmpliar={() => setDetalle('bloques')}>
                                    {chartBloques}
                                </ChartCard>
                                <div className="mt-2 space-y-1 text-[11px] leading-relaxed text-zinc-500">
                                    {bloquePico && (
                                        <p>
                                            Pico: <span className="text-zinc-300">{bloquePico.bloque}</span>
                                            {' '}({bloquePico.clases} clases · cupo prom. {bloquePico.cupo_promedio})
                                            {' · '}Valle: <span className="text-zinc-300">{bloqueValle?.bloque}</span>
                                            {bloqueValle ? ` (${bloqueValle.clases} clases)` : ''}
                                        </p>
                                    )}
                                    {bloques?.cobertura && (
                                        <p>
                                            Asistencias asociadas a su clase: {bloques.cobertura.con_clase} de {bloques.cobertura.asistencias_total} ({bloques.cobertura.pct}%).
                                            {' '}{bloques.cobertura.nota}
                                        </p>
                                    )}
                                </div>
                            </div>
                        </div>

                        {/* Desglose mes a mes del pronóstico. "Alumnos proyectados" sólo
                            se muestra si el campo viene en la respuesta (hoy viene). */}
                        {tablaPronostico()}

                    </div>
                )}
            </div>

            {/* ── Detalle de una tarjeta de KPI (clic o Enter/Espacio en la tarjeta) ── */}
            {desglose && (
                <KpiDesgloseModal
                    titulo={desglose.titulo}
                    subtitulo={desglose.subtitulo}
                    nota={desglose.nota}
                    endpoint={desglose.endpoint}
                    params={desglose.params}
                    columnas={desglose.columnas}
                    totalEtiqueta={desglose.totalEtiqueta}
                    onCerrar={() => setDesglose(null)}
                />
            )}

            {detalleKpi && (
                <KpiDetalleModal
                    id={detalleKpi.id}
                    valor={detalleKpi.valor}
                    unidad={detalleKpi.unidad}
                    nota={detalleKpi.nota}
                    onCerrar={() => setDetalleKpi(null)}
                />
            )}

            {/* ── Detalle ampliado: pronóstico (gráfico + tabla de desglose) ── */}
            {detalle === 'forecast' && (
                <DetalleModal
                    titulo="Pronóstico de ingresos (CLP)"
                    subtitulo="Proyección mes a mes y su desglose, en grande"
                    onCerrar={() => setDetalle(null)}
                    explicacion={(
                        <>
                            Proyección de ingresos del box mes a mes, calculada por el modelo de
                            pronóstico sobre los ingresos históricos netos (ingresos − egresos)
                            agrupados por mes. Cada punto es el ingreso proyectado de ese mes; la tabla
                            de abajo muestra además la variación % contra el mes anterior y los alumnos
                            proyectados cuando el modelo los estima. Si un mes no tiene mes anterior
                            comparable, la variación aparece como guion en vez de un 0% inventado.
                        </>
                    )}
                >
                    <ChartCard title="Pronóstico de ingresos (CLP)" height="h-96">
                        {chartForecast}
                    </ChartCard>
                    <div className="mt-4">{tablaPronostico()}</div>
                </DetalleModal>
            )}

            {/* ── Detalle ampliado: pico vs valle por bloque horario ── */}
            {detalle === 'bloques' && (
                <DetalleModal
                    titulo="Concurrencia por bloque horario (pico vs valle)"
                    subtitulo="Oferta real por turno y, cuando hay datos, asistencia por clase"
                    onCerrar={() => setDetalle(null)}
                    explicacion={(
                        <>
                            Mide cuántas clases se dictan en cada franja horaria (la oferta) y el cupo
                            promedio ofrecido. La barra naranja (asistencias por clase) es el promedio
                            de asistentes confirmados por clase del bloque, que es el dato que permite
                            comparar pico vs valle. Sirve para decidir dónde falta oferta y dónde sobra
                            cupo. Hoy la asistencia por clase puede verse en 0 porque las asistencias
                            todavía no quedan vinculadas a su clase: el dato siempre confiable de este
                            gráfico es la oferta (clases y cupo).
                        </>
                    )}
                >
                    <ChartCard title="Concurrencia por bloque horario (pico vs valle)" height="h-96">
                        {chartBloques}
                    </ChartCard>
                    <div className="mt-4 space-y-1 text-xs leading-relaxed text-zinc-400">
                        {bloquePico && (
                            <p>
                                Pico: <span className="text-zinc-200">{bloquePico.bloque}</span>
                                {' '}({bloquePico.clases} clases · cupo prom. {bloquePico.cupo_promedio})
                                {' · '}Valle: <span className="text-zinc-200">{bloqueValle?.bloque}</span>
                                {bloqueValle ? ` (${bloqueValle.clases} clases)` : ''}
                            </p>
                        )}
                        {bloques?.cobertura && (
                            <p>
                                Asistencias asociadas a su clase: {bloques.cobertura.con_clase} de{' '}
                                {bloques.cobertura.asistencias_total} ({bloques.cobertura.pct}%).{' '}
                                {bloques.cobertura.nota}
                            </p>
                        )}
                    </div>
                </DetalleModal>
            )}

            {/* ── Detalle ampliado: cohortes de retención ── */}
            {detalle === 'cohortes' && (
                <DetalleModal
                    titulo="Cohortes de retención por mes de alta"
                    subtitulo="Retención a 30, 60 y 90 días por cohorte (mes de alta del alumno)"
                    onCerrar={() => setDetalle(null)}
                    explicacion={(
                        <>
                            Cohorte = el mes en que el alumno se dio de alta. "Activo a los N días"
                            significa que tiene al menos una asistencia desde su alta hasta N días
                            después: es la señal de retención disponible hoy, porque las asistencias
                            todavía no quedan asociadas a su clase. Solo se promedian los alumnos que ya
                            cumplieron ese plazo; si la cohorte es más nueva, la celda muestra n/d en vez
                            de un 0% inventado.
                        </>
                    )}
                >
                    {tablaCohortes}
                </DetalleModal>
            )}

            {/* ── Detalle ampliado: estacionalidad (índice por mes del año) ──
                Mismo DetalleModal que el resto del BI: gráfico ampliado, tabla por mes y
                la explicación en lenguaje simple (meses fuertes/flojos y cómo se usa para
                planificar campañas). */}
            {detalle === 'estacionalidad' && (
                <DetalleModal
                    titulo="Estacionalidad del box (índice por mes del año)"
                    subtitulo={estacionalidad
                        ? `Cada mes ÷ promedio del período (1,00× = mes promedio) · ${estacionalidad.meses_con_datos} meses con datos`
                        : 'Todavía sin datos'}
                    onCerrar={() => setDetalle(null)}
                    explicacion={explicacionEstacionalidad}
                >
                    {avisoInsuficiente && (
                        <div
                            data-testid="aviso-estacionalidad-modal"
                            className="mb-4 rounded-lg border border-amber-600 bg-amber-900/30 px-4 py-3 text-sm text-amber-200"
                        >
                            ⚠️ Aún no hay suficiente historia para calcular la estacionalidad:
                            se necesitan {estacionalidad.minimo_meses} meses y hay{' '}
                            {estacionalidad.meses_con_datos}. El gráfico se completa
                            automáticamente a medida que cierran los meses.
                        </div>
                    )}

                    {filasEstacionalidad.length > 0 ? (
                        <>
                            <ChartCard
                                title="Índice por mes del año (1,00× = mes promedio)"
                                height="h-96"
                            >
                                {chartEstacionalidad}
                            </ChartCard>
                            <div className="mt-4 space-y-2">
                                {tablaEstacionalidad}
                                <p className="text-[11px] leading-relaxed text-zinc-500">
                                    Cada mes se compara con el promedio del período:
                                    {' '}{estacionalidad.ingresos.observaciones} meses cerrados de
                                    ingresos
                                    {alumnosDisponible
                                        ? ` y ${estacionalidad.alumnos_activos.observaciones} de alumnos con plan comercial.`
                                        : '. Alumnos con plan comercial: todavía sin serie histórica.'}
                                </p>
                            </div>
                        </>
                    ) : (
                        <div className="rounded-lg border border-zinc-700 bg-zinc-800/40 p-4 text-sm leading-relaxed text-zinc-300">
                            Todavía no hay meses cerrados con datos. Los KPIs mensuales se publican al
                            cierre de cada mes; el gráfico se completa solo a medida que cierran los
                            meses.
                        </div>
                    )}
                </DetalleModal>
            )}
        </Layout>
    );
};

export default AdminKpis;





