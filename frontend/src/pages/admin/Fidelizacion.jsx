import React, { useState, useEffect, useRef } from 'react';
import { useSearchParams, useNavigate } from 'react-router-dom';
import { useQueryClient } from '@tanstack/react-query';
import Layout from '../../components/Layout';
import { useAuth } from '../../context/AuthContext';
// El churn y la segmentación viven en la caché de React Query: volver a esta pantalla
// (o buscar un término y volver) ya no vuelve a pedir lo mismo al backend.
import { mensajeError } from '../../services/queryClient';
import { useChurn, useMarcarGestionChurn, useSegmentacion, useSugerenciasChurn, useVencidos } from '../../hooks/queries';
import AlumnoFichaModal from '../../components/AlumnoFichaModal';
import { RiskBadge } from '../../components/kpis/RiskBadge';
import RecomendacionModal from '../../components/kpis/RecomendacionModal';
import { ARQUETIPOS_UI, estiloArquetipo, arquetipoDe } from '../../components/kpis/arquetipoEstilo';
import { KpiCard } from '../../components/kpis/KpiCard';
import { ArquetipoBadge } from '../../components/kpis/ArquetipoBadge';
import ModalEnviarCorreo from '../../components/ModalEnviarCorreo';
import BeneficioModal from '../../components/BeneficioModal';
import BeneficiosPanel from '../../components/BeneficiosPanel';
import DarBeneficiosPanel from '../../components/DarBeneficiosPanel';
import { TabBar } from '../../components/kpis/TabBar';
import FidelizacionMovil from './FidelizacionMovil';
import FidelizacionVencidosTabla from '../../components/FidelizacionVencidosTabla';
import api from '../../services/api';
import { fmtFechaChile, hoyChileStr } from '../../utils/fecha';
import { formatPorcentaje } from '../../utils/formato';
import {
    URL_GENERAR_SEGMENTACION,
    ejecutarGenerarSegmentacion,
} from '../../utils/fidelizacionSegmentacion';
// Chip "Vencidos": el valor del query param y la búsqueda por nombre/correo de esa lista
// viven en el util compartido (mismas reglas para móvil, escritorio y los scripts de test).
// La tarjeta "Planes vencidos" (junto a "Vencimientos Inminentes") lee de acá el título, el
// número y el texto secundario: la MISMA definición que la tarjeta del Dashboard.
import {
    FILTRO_VENCIDOS, TITULO_TARJETA_VENCIDOS, coincideVencido, resumenPlanesVencidos,
} from '../../utils/fidelizacionVencidos';
// Scroll inicial hasta la lista cuando se ENTRA con un filtro en la URL (los enlaces del
// Dashboard y de KPIs ya traen `?filtro=` o `?arquetipo=`): la pantalla bajaba abierta
// arriba y la lista filtrada quedaba fuera de la vista. Ver `utils/scrollAlFiltro`.
import { MARGEN_LISTA_PX, hayFiltroEnUrl } from '../../utils/scrollAlFiltro';
import { useScrollUnaVezAlFiltro } from '../../hooks/useScrollUnaVezAlFiltro';
import { Eye, TriangleAlert, Users, Sparkles, Gift, Mail, X } from 'lucide-react';
import { BarChart, Bar, XAxis, YAxis, CartesianGrid, Tooltip, ResponsiveContainer, Cell } from 'recharts';

/**
 * Días sin asistir de una fila del churn.
 *
 * El backend ya publica `dias_inactivo` (calculado en vivo). El fallback por
 * `motivo` mantiene el filtro funcionando mientras conviva con un backend viejo
 * (el motivo siempre empieza con "N días sin asistir").
 */
const diasSinActividad = (p) => {
    if (p?.dias_inactivo !== null && p?.dias_inactivo !== undefined
        && p?.dias_inactivo !== '') {
        const directo = Number(p.dias_inactivo);
        if (Number.isFinite(directo)) return directo;
    }
    const match = /^(\d+)\s+d[ií]as?\s+sin\s+asistir/i.exec(String(p?.motivo || ''));
    return match ? Number(match[1]) : null;
};

// ── Filtros de la tabla ────────────────────────────────────────────────
// Los activa la pestaña BI por query param (KPIs es solo lectura y manda
// acá la lista ya enfocada): ?filtro=critico|alto|total|riesgo_activos|sin_actividad|plan_urgente y/o
// ?arquetipo=CODE. Es el MISMO panel (GET /kpis/churn), filtrado client-side
// con los datos que la fila ya trae: no hay endpoint nuevo.
const FILTROS = {
    critico: {
        etiqueta: 'Abandono crítico (activos)',
        test: (p) => p.activo === true && p.riesgo_nivel === 'CRITICO',
    },
    alto: {
        etiqueta: 'Riesgo alto (activos)',
        test: (p) => p.activo === true && p.riesgo_nivel === 'ALTO',
    },
    total: {
        etiqueta: 'En riesgo (activos)',
        test: (p) => p.activo === true
            && ['ALTO', 'CRITICO'].includes(p.riesgo_nivel),
    },
    // Alias del enlace del Dashboard/KPIs: MISMO conjunto (activos, crítico+alto).
    riesgo_activos: {
        etiqueta: 'En riesgo (activos)',
        test: (p) => p.activo === true
            && ['ALTO', 'CRITICO'].includes(p.riesgo_nivel),
    },
    sin_actividad: {
        // Misma condición que la tarjeta "Alumnos en Riesgo" del Dashboard:
        // más de 7 días sin asistir. `tiene_historial === false` (nunca asistió)
        // queda fuera, igual que en la tarjeta. Usa el `dias_inactivo` EN VIVO del
        // churn (con fallback al motivo para backends aún sin el campo).
        etiqueta: 'Sin actividad > 7 días',
        test: (p) => {
            if (p?.tiene_historial === false) return false;
            const dias = diasSinActividad(p);
            return dias !== null && dias > 7;
        },
    },
    plan_urgente: {
        // Decisión 6: vencimientos = suscripciones vigentes que vencen en los
        // próximos 7 días, sin pruebas, con fecha de Chile. La tarjeta y el
        // filtro usan EXACTAMENTE este test.
        etiqueta: 'Vencimientos inminentes (≤ 7 días)',
        test: (p) => {
            const f = p.fecha_proxima_renovacion
                ? String(p.fecha_proxima_renovacion).slice(0, 10) : null;
            if (!f || p.activo !== true || p.es_prueba === true) return false;
            const hoy = hoyChileStr();
            const d = new Date(`${hoy}T12:00:00Z`);
            d.setUTCDate(d.getUTCDate() + 7);
            const limite = d.toISOString().slice(0, 10);
            return f >= hoy && f <= limite;
        },
    },
};

// Pestañas de la pantalla. Los ids viajan en `?tab=` (TabBar) y el resto de la URL (los filtros)
// se conserva al cambiar de pestaña.
const TABS = [
    { id: 'gestion', label: 'Gestión' },
    { id: 'dar', label: 'Dar beneficios' },
    { id: 'beneficios', label: 'Historial de beneficios' },
];

const Fidelizacion = () => {
    const { tenant_id, rol } = useAuth();
    const esAdmin = rol === 'administrador';
    const queryClient = useQueryClient();
    // Filtros que llegan desde la pestaña BI (?filtro=... y/o ?arquetipo=...).
    const [searchParams, setSearchParams] = useSearchParams();
    // Pestaña activa: Gestión (la tabla de siempre) o Historial de beneficios
    // (seguimiento de los beneficios ya otorgados).
    const tab = searchParams.get('tab') || 'gestion';
    // ── Datos del BI en la caché compartida (React Query) ─────────────────────
    // `useChurn` ya reacciona a `buscar` (el término va en su queryKey) y conserva la
    // tabla anterior mientras llega la nueva (`keepPreviousData`): el buscador no
    // parpadea ni dispara una request por tecla.
    // ORDEN: `buscar` se declara ANTES de usarlo. `useChurn` lo recibe como argumento y
    // un `const` leído antes de su declaración tira "Cannot access 'buscar' before
    // initialization" (TDZ) al renderizar: la pantalla quedaba en el ErrorBoundary
    // ("La app no pudo abrir esta pantalla"). El bug se veía SOLO en el build de
    // producción porque ahí el nombre minificado (`so`/`se`) sale en el mensaje.
    // Búsqueda server-side (nombre o correo) de la tabla: input con debounce (350ms,
    // igual que Alumnos.jsx). `buscar` es el término YA aplicado (el que viaja al
    // backend); los filtros de riesgo/arquetipo se combinan ENCIMA de su resultado.
    const [searchTerm, setSearchTerm] = useState('');
    const [buscar, setBuscar] = useState('');
    // El filtro "En riesgo (activos)" necesita que el BACKEND recorte la lista
    // a la base de activos (la misma del contador del Dashboard). Se deriva del
    // query param antes de declarar `claveFiltro` para no romper el orden TDZ.
    const filtroSolicitado = searchParams.get('filtro') || null;
    // Chip "Vencidos": cambia la tabla de activos por la lista de alumnos con plan vencido
    // (consulta propia, no sale del churn). Se declara ANTES de los hooks y de `loading`
    // por la misma razón que `buscar`: leer un `const` antes de su línea rompe el render.
    const verVencidos = filtroSolicitado === FILTRO_VENCIDOS;
    // Scroll inicial hasta la lista filtrada: se decide UNA vez, al montar, con la URL de
    // entrada (`?filtro=` de cualquier filtro o `?arquetipo=`). Congelado en estado: cambiar
    // filtros dentro de la pantalla (chips, tarjetas, "Limpiar filtros") no vuelve a
    // scrollear, y entrar sin filtro no scrollea nunca.
    const [scrollAlEntrar] = useState(() => hayFiltroEnUrl(searchParams.toString()));
    // Decisión 6: la pantalla de Fidelización trabaja sobre la base de activos
    // (misma de la tarjeta Alumnos activos), así el número y la lista coinciden.
    const soloActivos = true;
    const churnQ = useChurn(tenant_id, buscar, soloActivos);
    // Decisión 6: la tarjeta y la lista de "Próximos 7 días" usan el MISMO
    // endpoint que Dashboard y KPIs (suscripciones vigentes, sin pruebas, Chile).
    const [vencimientos7d, setVencimientos7d] = useState(null);
    useEffect(() => {
        if (!tenant_id) return undefined;
        let vigente = true;
        api.get(`/api/v1/fidelizacion/tenant/${tenant_id}/vencimientos`,
            { params: { dias_umbral: 7 } })
            .then((r) => { if (vigente) setVencimientos7d(r.data); })
            .catch(() => { if (vigente) setVencimientos7d(null); });
        return () => { vigente = false; };
    }, [tenant_id]);
    const segQ = useSegmentacion(tenant_id);
    const churn = churnQ.data ?? null;
    const segmentacion = segQ.data ?? null;
    // Alumnos con plan vencido (chip "Vencidos"). La consulta se hace siempre: alimenta el
    // número del chip y, si el chip está activo, la tabla que reemplaza a la de activos.
    const vencidosQ = useVencidos(tenant_id);
    const vencidos = vencidosQ.data?.alumnos || [];
    // Tarjeta "Planes vencidos": el `total` del MISMO endpoint que el chip "Vencidos (N)"
    // (no se recalcula) y la marca de los que ya pasaron los 30 días. Con 0 la tarjeta se
    // pinta igual (en esta pantalla las tarjetas siempre se ven) con "Ninguno por recuperar".
    const planesVencidos = resumenPlanesVencidos(vencidosQ.data);
    // "Falló el fetch" se sigue distinguiendo de "respondió pero todavía no hay nada
    // generado" (total 0): son dos avisos distintos en pantalla.
    const segError = segQ.isError;
    const haySegmentacion = Number(segmentacion?.total || 0) > 0;
    // Con el chip "Vencidos" activo lo que se espera es la lista de vencidos (el churn y la
    // segmentación siguen cargando para los contadores, que no cambian).
    const loading = verVencidos ? vencidosQ.isLoading : (churnQ.isLoading || segQ.isLoading);
    // Lista de ESCRITORIO (la tabla): su ref + el scroll de UNA sola vez, cuando ya llegaron
    // los datos. En <768px esta vista está oculta (`hidden md:block`), así que el hook no
    // gasta el guard: ahí scrollea la lista de `FidelizacionMovil`, con su propio ref.
    const listaEscritorioRef = useRef(null);
    useScrollUnaVezAlFiltro(listaEscritorioRef, { activo: scrollAlEntrar, listo: !loading });
    const marcarGestion = useMarcarGestionChurn();
    const [confirmarSegmentacion, setConfirmarSegmentacion] = useState(false);
    const [generandoSegmentacion, setGenerandoSegmentacion] = useState(false);
    // Alumno al que se le va a mandar un correo: abre el modal de envío (F1).
    const [alumnoCorreo, setAlumnoCorreo] = useState(null);
    // Alumno al que se le va a DAR un beneficio: abre el modal de la F2.
    const [alumnoBeneficio, setAlumnoBeneficio] = useState(null);
    // Sugerencia de plantilla por alumno (`POST /fidelizacion/sugerencias`): es la MISMA regla
    // que usa el modal de envío, así la columna "Recomendación" y la plantilla propuesta no
    // pueden decir cosas distintas.
    // Sugerencias de plantilla por alumno (`POST /fidelizacion/sugerencias`): es la MISMA
    // regla que usa el modal de envío, así la columna "Recomendación" y la plantilla
    // propuesta no pueden decir cosas distintas. Va en la queryKey de la lista de ids:
    // si la lista no cambió, no se vuelve a pedir.
    // Los ids de la sugerencia son los de la lista que se está mirando: con el chip
    // "Vencidos" se pide la de los vencidos (misma regla del backend, `POST /sugerencias`).
    const idsSugerencias = verVencidos
        ? vencidos.map((v) => v.usuario_id)
        : (churn?.predicciones || []).map((p) => p.usuario_id);
    const sugerenciasQ = useSugerenciasChurn(tenant_id, idsSugerencias);
    const sugerencias = sugerenciasQ.data || {};
    const [fichaAlumnoId, setFichaAlumnoId] = useState(null);
    const [detalleReco, setDetalleReco] = useState(null);
    const [msg, setMsg] = useState('');
    // Navegación a la FICHA del alumno: desde el modal se abre el padrón de Alumnos
    // con el deep-link `?alumno_id=` (el mismo patrón que las notificaciones). La
    // pantalla aparte `/admin/alumnos/:id/historial` ya no existe: la ficha inline
    // (`FichaAlumnoTabs`) trae TODAS sus secciones, incluida la gestión del box.
    const navigate = useNavigate();

    // (La carga del churn y sus sugerencias la maneja `useChurn`/`useSugerenciasChurn`.)

    // Botón "Recargar" (y el "reintentar" de la segmentación): vuelve a pedir las dos
    // consultas del BI. React Query deduplica, así que no se dispara dos veces lo mismo.
    const cargarFidelizacion = () => {
        churnQ.refetch();
        segQ.refetch();
        vencidosQ.refetch();
    };

    const generarSegmentacionAhora = async () => {
        if (generandoSegmentacion) return;
        setGenerandoSegmentacion(true);
        setConfirmarSegmentacion(false);
        setMsg('');
        const resultado = await ejecutarGenerarSegmentacion({
            post: () => api.post(URL_GENERAR_SEGMENTACION),
            invalidar: () => queryClient.invalidateQueries({
                queryKey: ['segmentacion', tenant_id],
            }),
        });
        setMsg(resultado.mensaje);
        setGenerandoSegmentacion(false);
        if (resultado.ok) setTimeout(() => setMsg(''), 8000);
    };

    // Debounce del input (350ms): no dispara una request por tecla.
    useEffect(() => {
        const t = setTimeout(() => setBuscar(searchTerm.trim()), 350);
        return () => clearTimeout(t);
    }, [searchTerm]);

    // Enviar correo (F1): abre el modal con la plantilla sugerida. La sugerencia la resuelve el
    // BACKEND con los datos del alumno (`POST /fidelizacion/sugerir`) y la pantalla le pasa la que
    // ya trajo en lote (`/sugerencias`), así el modal arranca con EXACTAMENTE lo que muestra la
    // columna "Recomendación" de esta misma tabla.
    const enviarCorreoManual = (alumno) => {
        setMsg('');
        setAlumnoCorreo({ fila: alumno });
    };

    // Dar beneficio (F2): abre el modal que crea el regalo (y, si se pide, avisa por correo).
    const darBeneficio = (alumno) => {
        setMsg('');
        setAlumnoBeneficio({ fila: alumno });
    };

    // Pestaña 'Dar beneficios': la fila ya viene con el tipo elegido en el botón.
    const darBeneficioDesdeLista = (fila, tipoId) => {
        setMsg('');
        setAlumnoBeneficio({ fila, tipoInicial: tipoId });
    };

    // El error de la carga del churn se suma al cartel de siempre (antes lo escribía
    // `cargarChurn` con `setMsg`; ahora el error vive en la consulta).
    const msgMostrar = msg || (churnQ.isError
        ? mensajeError(churnQ.error, 'No se pudo cargar el panel')
        : (verVencidos && vencidosQ.isError)
            ? mensajeError(vencidosQ.error, 'No se pudo cargar la lista de vencidos')
            : '');
    const msgEsExito = /^(Beneficio dado|Correo enviado|Segmentación generada)/.test(msgMostrar);
    // El beneficio quedó dado: se avisa en el cartel de la pantalla (la pestaña Historial lo
    // muestra al recargar) y se dice CÓMO se avisó al alumno.
    const beneficioDado = (resultado) => {
        const b = resultado?.beneficio || {};
        const entrega = b.unidad === 'pct' ? `−${formatPorcentaje(b.valor)}` : `${b.valor} clases`;
        let correo = 'sin avisar por correo';
        if (resultado?.correo) {
            correo = resultado.correo.estado === 'fallido'
                ? 'el correo no salió'
                : `correo ${resultado.correo.estado}`;
        }
        setMsg(`Beneficio dado a ${b.alumno_nombre || 'el alumno'}: ${entrega} · ${correo}`);
        setTimeout(() => setMsg(''), 10000);
    };

    // El correo SALIÓ (el modal no avisa en modo prueba): se marca la gestión como CONTACTADO
    // en el BI, con el mismo PUT probado que usa la pestaña de KPIs. Si el PUT falla, el correo
    // ya salió: se avisa y no se rompe el flujo.
    const correoEnviado = async () => {
        const alumno = alumnoCorreo?.fila;
        if (!alumno) return;
        // Una fila de "Vencidos" no vive en el churn: puede no tener fila en
        // `predictions_churn` (y el PUT de gestión responde 404 en ese caso). El correo ya
        // salió; se avisa y no se intenta marcarlo en `churn_gestion`.
        if (alumno.dias_vencido !== undefined) {
            setMsg(`Correo enviado a ${alumno.alumno_nombre || `alumno #${alumno.usuario_id}`}`);
            setTimeout(() => setMsg(''), 8000);
            return;
        }
        setMsg(`Correo enviado a ${alumno.alumno_nombre}`);
        try {
            const data = await marcarGestion.mutateAsync({
                usuarioId: alumno.usuario_id, estado: 'CONTACTADO',
            });
            // La fila se actualiza sola: la mutación invalida `['kpis','churn']` y React
            // Query vuelve a traer la tabla (ya no se parchea el estado a mano).
            setMsg(`Correo enviado a ${alumno.alumno_nombre} · gestión marcada como CONTACTADO (antes ${data?.estado_anterior || 'PENDIENTE'})`);
        } catch (errPut) {
            setMsg(`Correo enviado a ${alumno.alumno_nombre}. No se pudo marcar la gestión como CONTACTADO: ${errPut.response?.data?.detail || errPut.message}`);
        }
        setTimeout(() => setMsg(''), 8000);
    };

    // Ver la ficha del alumno: se abre con el CLIC EN SU NOMBRE (ya no hay menú de acciones).
    const verDetalleAlumno = (id) => {
        setFichaAlumnoId(id);
    };

    // ── Derivados del BI (los mismos criterios que las tarjetas) ──
    // En riesgo: riesgo ALTO/CRÍTICO del modelo. Vencimientos inminentes: el plan vence en ≤ 5
    // días, medido con el MISMO test que aplica su filtro (el número de la tarjeta y las filas
    // de la tabla no pueden diferir; el campo es de la fila: no hay endpoint nuevo).
    const predicciones = churn?.predicciones || [];
    const enRiesgo = predicciones.filter(
        (p) => p.activo === true && ['ALTO', 'CRITICO'].includes(p.riesgo_nivel));
    const porVencer = predicciones.filter(FILTROS.plan_urgente.test);
    const totalVencimientos7d = vencimientos7d?.total_vencimientos
        ?? porVencer.length;

    // ── Filtro activo (query params) ─────────────────────────────────────
    const claveFiltro = searchParams.get('filtro') || null;
    const filtroArquetipo = searchParams.get('arquetipo') || null;
    const filtroArquetipoActivo = haySegmentacion ? filtroArquetipo : null;

    // ?alumno_id=<id>: deep-link desde Notificaciones -> abre la ficha de ESE
    // alumno. AlumnoFichaModal se auto-carga por API, asi que no depende de que
    // el alumno este en la lista. Al cerrar se limpia el param (si no, un cambio
    // de filtro lo volveria a abrir).
    useEffect(() => {
        const id = Number(searchParams.get('alumno_id'));
        if (Number.isFinite(id) && id > 0) setFichaAlumnoId(id);
    }, [searchParams]);

    // Con el chip "Vencidos" activo no se aplica el filtro de riesgo (esos tests son sobre
    // las filas del churn); la lista que se muestra es la de vencidos.
    const filtroDef = (claveFiltro && claveFiltro !== FILTRO_VENCIDOS)
        ? FILTROS[claveFiltro] : null;
    const prediccionesFiltradas = predicciones.filter((p) => {
        const okRiesgo = filtroDef ? filtroDef.test(p) : true;
        const okArquetipo = filtroArquetipoActivo
            ? arquetipoDe(p) === filtroArquetipoActivo : true;
        return okRiesgo && okArquetipo;
    });
    // Lista de vencidos recortada por el buscador (nombre o correo, sin tildes). El resto de
    // los filtros (riesgo/arquetipo) NO aplica a estas filas: son del churn.
    const vencidosFiltrados = vencidos.filter((v) => coincideVencido(v, buscar));
    const quitarFiltros = () => setSearchParams({});

    // TODOS los filtros activos, uno por chip: el de riesgo y el de arquetipo SE SUMAN, así que la
    // pantalla no puede mostrar sólo uno (antes, con los dos puestos, el de riesgo quedaba oculto:
    // la tarjeta decía 37 y la tabla mostraba 1). Cada chip se quita solo. El chip "Vencidos"
    // se quita con su propio botón (y "Limpiar filtros" también vuelve a la vista normal).
    const filtrosActivos = [
        claveFiltro && claveFiltro !== FILTRO_VENCIDOS && { clave: 'filtro', valor: claveFiltro,
                         etiqueta: `Riesgo: ${filtroDef?.etiqueta || claveFiltro}` },
        filtroArquetipoActivo && !verVencidos && { clave: 'arquetipo', valor: filtroArquetipoActivo,
                                   etiqueta: `Arquetipo: ${estiloArquetipo(filtroArquetipoActivo).label}` },
    ].filter(Boolean);
    // `hayFiltros` es SÓLO de los filtros del churn (las tarjetas de conteo no cambian con el
    // chip "Vencidos"); `hayFiltrosOLista` suma el chip para mostrar "Limpiar filtros".
    const hayFiltros = filtrosActivos.length > 0;
    const hayFiltrosOLista = hayFiltros || verVencidos;

    const quitarFiltro = (clave) => {
        const next = new URLSearchParams(searchParams);
        next.delete(clave);
        setSearchParams(next);
    };

    // Los filtros viven en la URL (query params): los setean las tarjetas y el
    // dropdown de ESTA pantalla, y el link que llega desde KPIs ya los trae.
    const ponerFiltro = (clave) => {
        const next = new URLSearchParams(searchParams);
        if (clave) next.set('filtro', clave);
        else next.delete('filtro');
        setSearchParams(next);
    };
    const alternarFiltro = (clave) => ponerFiltro(claveFiltro === clave ? null : clave);
    const ponerArquetipo = (codigo) => {
        const next = new URLSearchParams(searchParams);
        if (codigo) next.set('arquetipo', codigo);
        else next.delete('arquetipo');
        setSearchParams(next);
    };
    const alternarArquetipo = (codigo) => (
        ponerArquetipo(filtroArquetipo === codigo ? null : codigo));

    // Las 6 tarjetas de arquetipo, en el orden de ARQUETIPOS_UI (el backend manda
    // su propio orden y puede no traer los que quedaron en 0).
    const arquetiposSegmentacion = ARQUETIPOS_UI.map((codigo) => {
        const item = (segmentacion?.arquetipos || [])
            .find((a) => a.arquetipo === codigo);
        return { codigo, ...(item || { n: 0, pct: 0, descripcion: '' }) };
    });

    const chartData = [
        { name: 'Riesgo alto/crítico', total: enRiesgo.length },
        { name: 'Vencen en ≤7 días', total: porVencer.length },
    ];

    return (
        <Layout>
            <div className="space-y-6">
                <div className="flex items-center justify-between">
                    <div>
                        <h1 className="text-3xl font-bold text-zinc-100">Fidelización</h1>
                        <p className="text-zinc-400">Alumnos en riesgo de abandono y vencimientos próximos</p>
                    </div>
                    <button onClick={cargarFidelizacion} className="px-4 py-2 bg-blue-600 text-white rounded-lg hover:bg-blue-700 font-bold">
                        Recargar
                    </button>
                </div>

                <TabBar tabs={TABS} />

                {msgMostrar && (
                    <div className={`p-4 rounded-lg font-bold shadow-lg transition-all ${msgEsExito ? 'bg-green-100 text-green-800' : 'bg-red-100 text-red-800'}`}>
                        {msgMostrar}
                    </div>
                )}

                {/* ── Pestaña Dar beneficios: elegir alumno y abrir el modal ── */}
                {tab === 'dar' && (
                    <DarBeneficiosPanel onDar={darBeneficioDesdeLista} />
                )}

                {/* ── Pestaña Historial de beneficios: seguimiento de lo otorgado ── */}
                {tab === 'beneficios' && (
                    <BeneficiosPanel onVerAlumno={verDetalleAlumno} onMensaje={setMsg} />
                )}

                {tab === 'gestion' && (loading ? (
                    <div className="flex justify-center py-12">
                        <div className="animate-spin rounded-full h-10 w-10 border-b-2 border-orange-500" />
                    </div>
                ) : (
                    <>
                        {/* ── Tarjetas de riesgo (MOVIDAS desde la BI) ──
                            Acá NO navegan: filtran la tabla de abajo en el acto (el
                            filtro vive en la URL, igual que el link que llega de KPIs).
                            La ex "Alumnos en Riesgo" se reemplaza por la de riesgo
                            total: era el mismo número.
                            Son CINCO tarjetas (las tres de riesgo + "Vencimientos
                            Inminentes" + "Planes vencidos"): la grilla pasa a 3 columnas
                            en `lg` (dos filas) y a 5 en `xl` (una sola fila), así ninguna
                            queda deformada por el ancho. */}
                        <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 xl:grid-cols-5 gap-4">
                            {[
                                // Decisión 6: En riesgo = CRÍTICO + ALTO de alumnos
                                // activos (regla de los 64). Los números y la lista
                                // usan exactamente el mismo conjunto.
                                { clave: 'critico', label: 'Abandono Crítico (activos)', valor: churn?.criticos_activos ?? 0, icon: TriangleAlert, color: 'border-red-500', test: FILTROS.critico.test },
                                { clave: 'alto', label: 'Riesgo alto (activos)', valor: churn?.altos_activos ?? 0, icon: TriangleAlert, color: 'border-orange-500', test: FILTROS.alto.test },
                                { clave: 'total', label: 'En riesgo (activos)', valor: churn?.riesgo_activo_total ?? ((churn?.criticos_activos ?? 0) + (churn?.altos_activos ?? 0)), icon: Users, color: 'border-red-600', test: FILTROS.total.test },
                            ].map(({ clave, label, valor, icon, color, test }) => {
                                // Los números de la tarjeta son los del BI; con un filtro puesto se
                                // aclara cuántos de ese grupo quedan EN LA TABLA (el arquetipo y el
                                // riesgo se suman): así el número grande no contradice al de abajo.
                                const conFiltro = predicciones.filter((p) => test(p)
                                    && (!filtroArquetipoActivo || arquetipoDe(p) === filtroArquetipoActivo)).length;
                                return (
                                    <button
                                        key={clave}
                                        type="button"
                                        onClick={() => alternarFiltro(clave)}
                                        aria-pressed={claveFiltro === clave}
                                        aria-label={`Filtrar la tabla por: ${label}`}
                                        title={claveFiltro === clave
                                            ? 'Quitar este filtro'
                                            : 'Filtrar la tabla por este grupo'}
                                        className={`w-full text-left rounded-lg transition ${claveFiltro === clave
                                            ? 'ring-2 ring-orange-500'
                                            : 'hover:ring-1 hover:ring-zinc-600'}`}
                                    >
                                        <KpiCard label={label} value={valor} icon={icon} color={color} />
                                        <p className="px-6 -mt-4 pb-2 text-xs text-zinc-500"
                                            data-testid={`tarjeta-aclaracion-${clave}`}>
                                            {hayFiltros ? `${conFiltro} con el filtro activo` : `${valor} en total`}
                                        </p>
                                    </button>
                                );
                            })}
                            {/* Clickeable: aplica el filtro `plan_urgente` (≤ 7 días) con su chip, y se
                                combina con los otros. El número sale del MISMO test que el filtro. */}
                            <button
                                type="button"
                                onClick={() => alternarFiltro('plan_urgente')}
                                aria-pressed={claveFiltro === 'plan_urgente'}
                                aria-label="Filtrar la tabla por vencimientos inminentes (≤ 7 días)"
                                title={claveFiltro === 'plan_urgente'
                                    ? 'Quitar este filtro'
                                    : 'Filtrar la tabla por los planes que vencen en ≤ 7 días'}
                                data-testid="tarjeta-vencimientos"
                                className={`w-full text-left rounded-lg transition ${claveFiltro === 'plan_urgente'
                                    ? 'ring-2 ring-orange-500'
                                    : 'hover:ring-1 hover:ring-zinc-600'}`}
                            >
                                <div className="bg-zinc-900 rounded-lg shadow p-6 border-l-4 border-orange-600">
                                    <p className="text-sm text-gray-400 uppercase tracking-wide">Vencimientos Inminentes</p>
                                    <p className="text-3xl font-bold text-white mt-2">{totalVencimientos7d}</p>
                                    <p className="text-sm mt-2 text-zinc-500">
                                        Próximos 7 días · planes que vencen en ≤ 7 días
                                        {hayFiltros && ` · ${porVencer.filter((p) => !filtroArquetipoActivo || arquetipoDe(p) === filtroArquetipoActivo).length} con el filtro activo`}
                                    </p>
                                </div>
                            </button>
                            {/* "Planes vencidos": los que YA vencieron (la tarjeta de al lado
                                muestra los que VAN a vencer). Aplica el MISMO filtro del chip "Vencidos"
                                (`alternarFiltro(FILTRO_VENCIDOS)`), así tarjeta y chip se marcan
                                juntos y el número grande es el mismo `total` de `useVencidos`
                                que el del chip y el de la tarjeta del Dashboard. Acá la tarjeta
                                NO se oculta con 0: en esta pantalla todas se ven. */}
                            <button
                                type="button"
                                onClick={() => alternarFiltro(FILTRO_VENCIDOS)}
                                aria-pressed={verVencidos}
                                aria-label="Filtrar la tabla por planes vencidos"
                                title={verVencidos
                                    ? 'Quitar este filtro'
                                    : 'Filtrar la tabla por los alumnos sin plan vigente'}
                                data-testid="tarjeta-vencidos"
                                className={`w-full text-left rounded-lg transition ${verVencidos
                                    ? 'ring-2 ring-orange-500'
                                    : 'hover:ring-1 hover:ring-zinc-600'}`}
                            >
                                <div className="bg-zinc-900 rounded-lg shadow p-6 border-l-4 border-amber-500">
                                    <p className="text-sm text-gray-400 uppercase tracking-wide">
                                        {TITULO_TARJETA_VENCIDOS}
                                    </p>
                                    <p className="text-3xl font-bold text-white mt-2"
                                        data-testid="tarjeta-vencidos-total">
                                        {planesVencidos.total}
                                    </p>
                                    <p className="text-sm mt-2 text-zinc-500"
                                        data-testid="tarjeta-vencidos-texto">
                                        {planesVencidos.subtexto}
                                    </p>
                                </div>
                            </button>
                        </div>

                        {claveFiltro === 'plan_urgente' && (
                            <div data-testid="fidelizacion-lista-vencimientos-7d"
                                className="bg-zinc-900 border border-zinc-800 rounded-xl p-4">
                                <p className="text-xs font-semibold uppercase tracking-wide text-orange-400">
                                    Próximos 7 días · lista de vencimientos
                                </p>
                                {vencimientos7d?.alumnos?.length ? (
                                    <ul className="mt-2 divide-y divide-zinc-800">
                                        {vencimientos7d.alumnos.map((a) => (
                                            <li key={a.id}
                                                className="flex flex-wrap items-center justify-between gap-2 py-2 text-sm">
                                                <span className="text-zinc-100">{a.nombre}</span>
                                                <span className="text-zinc-400">{a.plan_nombre}</span>
                                                <span className="text-zinc-300">
                                                    vence el {fmtFechaChile(a.fecha_expiracion)}
                                                    {' '}({a.dias_restantes} día{a.dias_restantes === 1 ? '' : 's'})
                                                </span>
                                            </li>
                                        ))}
                                    </ul>
                                ) : (
                                    <p className="mt-2 text-sm text-zinc-500">
                                        No hay vencimientos en los próximos 7 días.
                                    </p>
                                )}
                            </div>
                        )}

                        {/* ── Tarjetas de arquetipos (MOVIDAS desde la BI) ──
                            Igual que las de riesgo: filtran la tabla de abajo in-place. */}
                        {segError && (
                            <div className="bg-red-500/10 border-l-4 border-red-500 rounded-lg p-4">
                                <p className="text-sm text-red-300">
                                    No se pudo cargar la segmentación de alumnos.
                                </p>
                                <button
                                    onClick={cargarFidelizacion}
                                    className="mt-3 px-4 py-2 bg-red-500 text-white rounded-lg text-sm font-bold hover:bg-red-600 transition-colors"
                                >
                                    Reintentar
                                </button>
                            </div>
                        )}

                        {!segError && segmentacion && segmentacion.total === 0 && (
                            <div className="bg-zinc-900 border border-zinc-800 rounded-xl p-4"
                                data-testid="fidelizacion-segmentacion-mensaje">
                                <p className="text-sm text-zinc-300">
                                    La segmentación de alumnos aún no está disponible.
                                </p>
                                <p className="text-xs text-zinc-500 mt-1">
                                    Se calcula con el historial de asistencia de tus alumnos.
                                    Puedes generarla ahora con el botón de abajo.
                                </p>
                                {esAdmin && (
                                    <div className="mt-3">
                                        {!confirmarSegmentacion ? (
                                            <button
                                                type="button"
                                                onClick={() => setConfirmarSegmentacion(true)}
                                                disabled={generandoSegmentacion}
                                                data-testid="fidelizacion-generar-segmentacion"
                                                className="inline-flex items-center justify-center rounded-lg bg-orange-600 px-4 py-2 text-sm font-bold text-white hover:bg-orange-700 disabled:opacity-60 disabled:cursor-not-allowed"
                                            >
                                                {generandoSegmentacion
                                                    ? 'Generando…'
                                                    : 'Generar segmentación ahora'}
                                            </button>
                                        ) : (
                                            <div className="rounded-lg border border-zinc-700 bg-zinc-950/40 p-3"
                                                data-testid="fidelizacion-confirmar-segmentacion">
                                                <p className="text-sm text-zinc-200">
                                                    Se calculará la segmentación con los datos actuales. ¿Continuar?
                                                </p>
                                                <div className="mt-3 flex flex-wrap gap-2">
                                                    <button
                                                        type="button"
                                                        onClick={() => setConfirmarSegmentacion(false)}
                                                        disabled={generandoSegmentacion}
                                                        className="rounded-lg border border-zinc-700 px-3 py-1.5 text-xs font-semibold text-zinc-300 hover:bg-zinc-800/50 disabled:opacity-50"
                                                    >
                                                        Cancelar
                                                    </button>
                                                    <button
                                                        type="button"
                                                        onClick={generarSegmentacionAhora}
                                                        disabled={generandoSegmentacion}
                                                        data-testid="fidelizacion-confirmar-generar"
                                                        className="rounded-lg bg-orange-600 px-3 py-1.5 text-xs font-bold text-white hover:bg-orange-700 disabled:opacity-60 disabled:cursor-not-allowed"
                                                    >
                                                        {generandoSegmentacion ? 'Generando…' : 'Generar'}
                                                    </button>
                                                </div>
                                            </div>
                                        )}
                                    </div>
                                )}
                            </div>
                        )}

                        {segmentacion?.total > 0 && (
                            <div className="bg-zinc-900 border border-zinc-700 rounded-lg p-5">
                                <div className="mb-4 flex flex-wrap items-baseline justify-between gap-2">
                                    <div className="flex items-center gap-2">
                                        <Sparkles className="w-5 h-5 text-sky-400" />
                                        <h2 className="font-semibold text-white">Segmentación de alumnos</h2>
                                    </div>
                                    <p className="text-xs text-zinc-500">
                                        {segmentacion.total} alumnos segmentados
                                        {segmentacion.modelo_fecha
                                            ? ` · modelo del ${fmtFechaChile(segmentacion.modelo_fecha)}`
                                            : ''}
                                    </p>
                                </div>
                                <div className="grid grid-cols-2 md:grid-cols-3 lg:grid-cols-6 gap-3">
                                    {arquetiposSegmentacion.map(({ codigo, n, pct, descripcion }) => {
                                        const estilo = estiloArquetipo(codigo);
                                        const activo = filtroArquetipoActivo === codigo;
                                        return (
                                            <button
                                                key={codigo}
                                                type="button"
                                                onClick={() => alternarArquetipo(codigo)}
                                                aria-pressed={activo}
                                                aria-label={`Filtrar la tabla por arquetipo: ${estilo.label}`}
                                                title={descripcion
                                                    ? `${descripcion} Click para filtrar la tabla.`
                                                    : 'Click para filtrar la tabla.'}
                                                className={`rounded-lg border-l-4 ${estilo.borde} bg-zinc-800/60 p-3 text-left transition ${activo
                                                    ? 'ring-2 ring-orange-500'
                                                    : 'hover:ring-1 hover:ring-zinc-600'}`}
                                            >
                                                <p className="text-[10px] font-semibold uppercase tracking-wide text-zinc-400">
                                                    {estilo.label}
                                                </p>
                                                <p className="mt-1 text-2xl font-bold text-white">{n}</p>
                                                <p className="text-[11px] text-zinc-500">{formatPorcentaje(pct)} del total</p>
                                            </button>
                                        );
                                    })}
                                </div>
                            </div>
                        )}

                        {/* ── Buscador + filtros de la tabla (mismo estado que en KPIs) ── */}
                        <div className="flex flex-wrap items-center gap-3">
                            {/* Buscador SERVER-SIDE por nombre o correo (sin mayúsculas ni
                                tildes, con debounce 350ms). Se combina con los filtros de abajo:
                                el backend filtra por texto y la tabla por riesgo/arquetipo. */}
                            <div className="relative">
                                <input
                                    type="text"
                                    value={searchTerm}
                                    onChange={(e) => setSearchTerm(e.target.value)}
                                    placeholder="Buscar alumno"
                                    aria-label="Buscar alumno por nombre o correo"
                                    data-testid="buscar-fidelizacion"
                                    className="bg-zinc-800 border border-zinc-600 rounded px-3 py-1 pr-8 text-xs text-white w-56 focus:outline-none focus:border-orange-500"
                                />
                                {searchTerm && (
                                    <button
                                        type="button"
                                        onClick={() => { setSearchTerm(''); setBuscar(''); }}
                                        aria-label="Limpiar búsqueda"
                                        title="Limpiar búsqueda"
                                        data-testid="limpiar-busqueda"
                                        className="absolute right-1.5 top-1/2 -translate-y-1/2 text-zinc-400 hover:text-white"
                                    ><X className="h-3 w-3" /></button>
                                )}
                            </div>
                            {/* Chip "Vencidos": reemplaza la lista de activos por la de alumnos con
                                plan vencido (recuperación). Se quita con el mismo botón y vuelve a la
                                vista normal; el número sale de la MISMA consulta que la lista. */}
                            <button
                                type="button"
                                onClick={() => alternarFiltro(FILTRO_VENCIDOS)}
                                aria-pressed={verVencidos}
                                aria-label={verVencidos
                                    ? 'Quitar el filtro Vencidos'
                                    : 'Ver los alumnos con plan vencido'}
                                data-testid="chip-vencidos"
                                className={`inline-flex items-center gap-1 px-3 py-1 rounded-full border text-xs font-semibold transition ${verVencidos
                                    ? 'bg-orange-600 border-orange-500 text-white'
                                    : 'bg-zinc-800 border-zinc-600 text-zinc-200 hover:bg-zinc-700'}`}
                            >
                                Vencidos{vencidosQ.data?.total != null ? ` (${vencidosQ.data.total})` : ''}
                                {verVencidos && <X className="h-3 w-3" />}
                            </button>
                            {haySegmentacion && (
                                <label className="flex items-center gap-2 text-xs text-zinc-400">
                                    Arquetipo
                                    <select
                                        value={filtroArquetipoActivo || ''}
                                        onChange={(e) => ponerArquetipo(e.target.value || null)}
                                        aria-label="Filtrar la tabla por arquetipo de segmentación"
                                        className="bg-zinc-800 border border-zinc-600 rounded px-2 py-1 text-xs text-white focus:outline-none focus:border-orange-500"
                                    >
                                        <option value="">Todos</option>
                                        {ARQUETIPOS_UI.map((codigo) => (
                                            <option key={codigo} value={codigo}>
                                                {estiloArquetipo(codigo).label}
                                            </option>
                                        ))}
                                    </select>
                                </label>
                            )}
                            {/* TODOS los filtros activos como chips: el riesgo y el arquetipo se SUMAN,
                                y cada uno se quita solo con su botón (antes se mostraba uno solo y el otro
                                quedaba oculto mintiendo sobre el número de filas). */}
                            {filtrosActivos.map((f) => (
                                <span key={f.clave}
                                    data-testid={`chip-filtro-${f.clave}`}
                                    className="flex items-center gap-1 rounded-full bg-zinc-800 border border-zinc-600 px-2 py-0.5 text-xs text-orange-300">
                                    {f.etiqueta}
                                    <button type="button" onClick={() => quitarFiltro(f.clave)}
                                        aria-label={`Quitar el filtro ${f.etiqueta}`}
                                        className="text-zinc-400 hover:text-white"><X className="h-3 w-3" /></button>
                                </span>
                            ))}
                            <span className="text-xs text-zinc-500" data-testid="resultados-fidelizacion">
                                {(verVencidos ? vencidosFiltrados.length : prediccionesFiltradas.length)} resultados
                            </span>
                            <span className="text-xs text-zinc-600">
                                {verVencidos
                                    ? `${vencidosFiltrados.length} de ${vencidos.length} vencidos`
                                    : `${prediccionesFiltradas.length} de ${predicciones.length} alumnos`}
                            </span>
                            {hayFiltrosOLista && (
                                <button
                                    type="button"
                                    onClick={quitarFiltros}
                                    data-testid="limpiar-filtros"
                                    className="px-3 py-1 bg-zinc-800 text-zinc-200 rounded-lg text-xs font-medium hover:bg-zinc-700"
                                >
                                    Limpiar filtros
                                </button>
                            )}
                        </div>


                        {verVencidos ? (
                            <>
                                {/* Vista MÓVIL (<768px) de vencidos: tarjetas con el plan que venció,
                                    "Vencido hace N días", la última asistencia y la marca de
                                    beneficio. Tocar una tarjeta abre el correo de recuperación. */}
                                <div data-testid="panel-vencidos-movil"
                                    className="md:hidden rounded-lg bg-zinc-900 shadow overflow-hidden">
                                    <div className="border-b border-zinc-800 px-4 py-3">
                                        <h2 className="text-base font-bold text-zinc-100">
                                            Alumnos con plan vencido ({vencidosFiltrados.length})
                                        </h2>
                                        <p className="mt-0.5 text-[11px] text-zinc-500">
                                            Toca un alumno para enviarle el correo de recuperación.
                                        </p>
                                    </div>
                                    <FidelizacionMovil
                                        vencidos
                                        alumnos={vencidosFiltrados}
                                        sugerencias={sugerencias}
                                        haySegmentacion={haySegmentacion}
                                        scrollAlEntrar={scrollAlEntrar}
                                        onVerFicha={verDetalleAlumno}
                                        onVerRecomendacion={setDetalleReco}
                                        onEnviarCorreo={enviarCorreoManual}
                                        onDarBeneficio={darBeneficio}
                                    />
                                </div>
                                {/* Vista de ESCRITORIO (>=768px): tabla propia de vencidos (en su
                                    componente: la pantalla conserva UNA sola tabla, la del churn). */}
                                <FidelizacionVencidosTabla
                                    refLista={listaEscritorioRef}
                                    alumnos={vencidosFiltrados}
                                    onEnviarCorreo={enviarCorreoManual}
                                    onDarBeneficio={darBeneficio}
                                />
                            </>
                        ) : (
                            <>
                        {/* Vista MÓVIL (<768px): tarjetas COMPACTAS con acordeón (una sola
                            abierta a la vez). Reemplaza a la tabla en el teléfono; en
                            >=768px no se muestra (regla de oro: el escritorio no cambia).
                            Las acciones y los modales son los mismos de abajo. */}
                        <div data-testid="panel-accion-movil"
                            className="md:hidden rounded-lg bg-zinc-900 shadow overflow-hidden">
                            <div className="border-b border-zinc-800 px-4 py-3">
                                <h2 className="text-base font-bold text-zinc-100">
                                    Panel de Acción y Fidelización ({prediccionesFiltradas.length} alumnos)
                                </h2>
                                <p className="mt-0.5 text-[11px] text-zinc-500">
                                    Toca un alumno para ver el arquetipo, el motivo completo, la
                                    recomendación y las acciones.
                                </p>
                            </div>
                            <FidelizacionMovil
                                alumnos={prediccionesFiltradas}
                                sugerencias={sugerencias}
                                haySegmentacion={haySegmentacion}
                                scrollAlEntrar={scrollAlEntrar}
                                onVerFicha={verDetalleAlumno}
                                onVerRecomendacion={setDetalleReco}
                                onEnviarCorreo={enviarCorreoManual}
                                onDarBeneficio={darBeneficio}
                            />
                        </div>

                        {/* Vista de ESCRITORIO (>=768px): la tabla de siempre, sin cambios. */}
                        {/* Tabla de acción y fidelización */}
                        <div data-testid="panel-accion-escritorio"
                            ref={listaEscritorioRef}
                            style={{ scrollMarginTop: MARGEN_LISTA_PX }}
                            className="hidden md:block bg-zinc-900 rounded-lg shadow overflow-hidden">
                            <div className="px-6 py-4 border-b border-zinc-800">
                                <h2 className="text-lg font-bold text-zinc-100">
                                    Panel de Acción y Fidelización ({prediccionesFiltradas.length} alumnos)
                                </h2>
                            </div>

                            <div className="overflow-x-auto">
                                <table className="w-full">
                                    <thead className="bg-amber-800 text-white">
                                        <tr>
                                            <th className="px-6 py-3 text-left text-sm font-medium">Alumno</th>
                                            <th className="px-6 py-3 text-left text-sm font-medium">Riesgo</th>
                                            <th className="px-6 py-3 text-left text-sm font-medium">Arquetipo</th>
                                            <th className="px-6 py-3 text-left text-sm font-medium">Motivo</th>
                                            <th className="px-6 py-3 text-left text-sm font-medium">Recomendación</th>
                                            <th className="px-6 py-3 text-left text-sm font-medium">Gestión</th>
                                            <th className="px-6 py-3 text-left text-sm font-medium">Acción</th>
                                        </tr>
                                    </thead>
                                    <tbody className="divide-y divide-zinc-800">
                                        {prediccionesFiltradas.length === 0 && (
                                            <tr>
                                                <td colSpan={7} className="px-6 py-8 text-center text-sm text-zinc-500">
                                                    No hay alumnos que cumplan este filtro.
                                                </td>
                                            </tr>
                                        )}
                                        {prediccionesFiltradas.map((p, idx) => (
                                            <tr key={p.usuario_id} className={idx % 2 === 0 ? 'bg-zinc-900' : 'bg-zinc-800/50'}>
                                                <td className="px-6 py-4">
                                                    {/* El detalle se abre con clic en el NOMBRE (ya no hay
                                                        menú "Acción Rápida"): las dos acciones están a la
                                                        vista, una por fila. */}
                                                    <button
                                                        type="button"
                                                        onClick={() => verDetalleAlumno(p.usuario_id)}
                                                        aria-label={`Ver el detalle de ${p.alumno_nombre || `alumno #${p.usuario_id}`}`}
                                                        className="text-sm font-bold text-zinc-100 hover:text-orange-300 underline decoration-dotted"
                                                        data-testid={`alumno-nombre-${p.usuario_id}`}
                                                    >
                                                        {p.alumno_nombre || `Alumno #${p.usuario_id}`}
                                                    </button>
                                                    <p className="text-xs text-zinc-500">#{p.usuario_id}{p.alumno_correo ? ` · ${p.alumno_correo}` : ''}</p>
                                                </td>
                                                <td className="px-6 py-4">
                                                    <RiskBadge nivel={p.riesgo_nivel} />
                                                    <p className="text-xs text-zinc-500 mt-1">{formatPorcentaje(p.probabilidad_churn || 0)}</p>
                                                    {p.riesgo_calculado_en && (
                                                        <p className="text-[10px] text-zinc-600 mt-0.5"
                                                            title="Cuándo se calculó el modelo (no es la situación de hoy, que es en vivo)">
                                                            Calculado el {fmtFechaChile(p.riesgo_calculado_en)}
                                                        </p>
                                                    )}
                                                </td>
                                                <td className="px-6 py-4">
                                                    {haySegmentacion
                                                        ? <ArquetipoBadge arquetipo={p.arquetipo} enPrueba={Boolean(p.en_prueba)} />
                                                        : <span className="text-zinc-500">—</span>}
                                                    {p.arquetipo_calculado_en && (
                                                        <p className="text-[10px] text-zinc-600 mt-0.5"
                                                            title="Cuándo se entrenó el modelo de segmentación">
                                                            Calculado el {fmtFechaChile(p.arquetipo_calculado_en)}
                                                        </p>
                                                    )}
                                                </td>
                                                <td className="px-6 py-4 text-sm text-zinc-400">{p.motivo || '—'}</td>
                                                <td className="px-6 py-4">
                                                    {/* Esta columna y el modal de detalle salen de la MISMA función
                                                        del backend (`sugerir()`), pedida en lote: no pueden decir
                                                        cosas distintas del mismo alumno. */}
                                                    {(() => {
                                                        const sug = sugerencias[String(p.usuario_id)];
                                                        if (!sug) return <span className="text-zinc-500">—</span>;
                                                        return (
                                                            <div className="max-w-xs border-l-2 pl-2 border-orange-500"
                                                                data-testid={`sugerencia-${p.usuario_id}`}>
                                                                <div className="flex items-start justify-between gap-2">
                                                                    <span className="text-[10px] font-semibold uppercase tracking-wide text-orange-300"
                                                                        title={sug.label || 'Sin correo que mandar'}>
                                                                        {sug.plantilla || 'Sin correo que mandar'}
                                                                    </span>
                                                                    <button
                                                                        type="button"
                                                                        onClick={() => setDetalleReco(p)}
                                                                        title={`Detalle de hoy: ${sug.plantilla ? sug.label : 'sin acción'} · ${sug.motivo}`}
                                                                        aria-label={`Ver el detalle para ${p.alumno_nombre || `alumno #${p.usuario_id}`}`}
                                                                        className="shrink-0 rounded p-0.5 text-zinc-400 hover:bg-zinc-700/60 hover:text-orange-400"
                                                                    >
                                                                        <Eye className="h-3.5 w-3.5" />
                                                                    </button>
                                                                </div>
                                                                <div className="text-xs leading-snug text-zinc-300 line-clamp-2">
                                                                    {sug.plantilla ? sug.label : sug.motivo}
                                                                </div>
                                                                {sug.plantilla && (
                                                                    <div className="text-[11px] leading-snug text-zinc-500 line-clamp-1">
                                                                        {sug.motivo}
                                                                    </div>
                                                                )}
                                                            </div>
                                                        );
                                                    })()}
                                                </td>
                                                <td className="px-6 py-4 text-xs">
                                                    <span className="inline-block px-2 py-0.5 rounded-full bg-zinc-800 text-zinc-300">
                                                        {p.estado_gestion || 'PENDIENTE'}
                                                    </span>
                                                </td>
                                                <td className="px-6 py-4">
                                                    {/* DOS botones a la vista (antes era un menú "Acción Rápida"):
                                                        una fila = dos acciones, sin abrir nada para verlas. */}
                                                    <div className="flex flex-wrap gap-2">
                                                        {!p.es_prueba && (
                                                        <button
                                                            type="button"
                                                            onClick={() => enviarCorreoManual(p)}
                                                            title="Elegir plantilla y ver el correo exacto antes de mandarlo"
                                                            data-testid={`enviar-correo-${p.usuario_id}`}
                                                            className="inline-flex items-center gap-1 px-3 py-1.5 bg-blue-600 text-white rounded-lg text-xs font-bold hover:bg-blue-700"
                                                        >
                                                            <Mail className="h-3.5 w-3.5" /> Enviar correo
                                                        </button>
                                                        )}
                                                        <button
                                                            type="button"
                                                            onClick={() => darBeneficio(p)}
                                                            title="Regalar clases o un descuento (y avisarle por correo si quieres)"
                                                            data-testid={`dar-beneficio-${p.usuario_id}`}
                                                            className="inline-flex items-center gap-1 px-3 py-1.5 bg-emerald-600 text-white rounded-lg text-xs font-bold hover:bg-emerald-700"
                                                        >
                                                            <Gift className="h-3.5 w-3.5" /> Dar beneficio
                                                        </button>
                                                    </div>
                                                </td>
                                            </tr>
                                        ))}
                                    </tbody>
                                </table>
                            </div>
                        </div>
                            </>
                        )}
                        {/* Gráfico de barras: desglose de alertas (al final, para que arriba de la tabla queden las tarjetas de conteo y los filtros) */}
                        <div className="bg-zinc-900 rounded-lg shadow p-5">
                            <h2 className="text-lg font-bold text-zinc-100 mb-2">Desglose de alertas</h2>
                            <p className="text-xs text-zinc-400 mb-4">Riesgo alto/crítico del modelo vs planes que vencen en ≤7 días</p>
                            {predicciones.length === 0 ? (
                                <div className="py-8 text-center text-zinc-500 text-sm">Sin alertas activas</div>
                            ) : (
                                <ResponsiveContainer width="100%" height={220}>
                                    <BarChart data={chartData} barSize={70}>
                                        <CartesianGrid strokeDasharray="3 3" />
                                        <XAxis dataKey="name" tick={{ fontSize: 12 }} />
                                        <YAxis allowDecimals={false} tick={{ fontSize: 12 }} />
                                        <Tooltip cursor={{ fill: 'rgba(255,255,255,0.05)' }} />
                                        <Bar dataKey="total" name="Alumnos" radius={[6, 6, 0, 0]}>
                                            {chartData.map((d, idx) => (
                                                <Cell key={idx} fill={d.name === 'Riesgo alto/crítico' ? '#dc2626' : '#f97316'} />
                                            ))}
                                        </Bar>
                                    </BarChart>
                                </ResponsiveContainer>
                            )}
                        </div>

                    </>
                ))}
            </div>

            {/* MODAL FICHA ALUMNO */}
            {fichaAlumnoId && (
                <AlumnoFichaModal
                    alumnoId={fichaAlumnoId}
                    tenantId={tenant_id}
                    onVerHistorial={() => navigate(`/admin/alumnos?alumno_id=${fichaAlumnoId}`)}
                    onClose={() => {
                        setFichaAlumnoId(null);
                        // Limpia el deep-link para no re-abrir la ficha.
                        const next = new URLSearchParams(searchParams);
                        next.delete('alumno_id');
                        setSearchParams(next);
                    }}
                />
            )}

            {/* MODAL DE DETALLE: la recomendación es la MISMA función que la columna (sugerir),
                y el riesgo/probabilidad del modelo va aparte, como contexto. */}
            {detalleReco && (
                <RecomendacionModal
                    fila={detalleReco}
                    sugerencia={sugerencias[String(detalleReco.usuario_id)] || null}
                    onClose={() => setDetalleReco(null)}
                />
            )}

            {/* MODAL ENVIAR CORREO (F1): elegir plantilla → ver el correo exacto → enviar.
                La sugerencia viaja desde acá (la misma que muestra la columna "Recomendación"),
                para que el modal arranque con la plantilla que el admin acaba de ver en la tabla. */}
            {alumnoCorreo && (
                <ModalEnviarCorreo
                    alumno={alumnoCorreo.fila}
                    sugerencia={sugerencias[String(alumnoCorreo.fila.usuario_id)] || null}
                    onClose={() => setAlumnoCorreo(null)}
                    onEnviado={correoEnviado}
                />
            )}

            {/* MODAL DAR BENEFICIO (F2): tipo → valor → plan del pase → (avisar por correo) */}
            {alumnoBeneficio && (
                <BeneficioModal
                    alumno={alumnoBeneficio.fila}
                    tipoInicial={alumnoBeneficio.tipoInicial}
                    onClose={() => setAlumnoBeneficio(null)}
                    onCreado={beneficioDado}
                />
            )}
        </Layout>
    );
};

export default Fidelizacion;
