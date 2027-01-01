import React, { useEffect, useMemo, useRef, useState } from 'react';
import {
    ArrowLeft, BadgeCheck, CalendarCheck, CheckCircle2, CirclePause, Clock, Gift,
    Layers, PlusCircle, Share2, ShoppingBag, Tag, Trophy, User, Wallet,
} from 'lucide-react';
import api from '../services/api';
// Programado/Vigente/Finalizado de la pestaña Planes (una sola regla pura,
// testeada en `test-ficha-alumno.mjs`) y copy del aviso/recuadro del Resumen.
import {
    detallePlanEnCola, esSuscripcionAnulada, estadoPlanFicha, etiquetaEstadoPlanFicha,
    filasBeneficiosVigentes, planCerradoFicha, textoCreadoPor, textoParteEl,
} from '../utils/fichaAlumno';
// Textos/reglas puras de "Anular plan" (motivo, aviso de reservas y tarjeta
// anulada), testeadas en `scripts/test-anular-plan.mjs`.
import {
    etiquetaMotivoAnulacion, montoPagoQueSeMantiene,
    textoAnuladoPor, textoPagoSeMantiene,
} from '../utils/anularPlan';
import { fmtFechaChile, hoyChileStr } from '../utils/fecha';
// "Cómo se cargó cada plan" (quién, monto, medio y origen) en la tarjeta del
// Resumen: las MISMAS etiquetas que Membresías, en un solo helper puro
// (testeado en `scripts/test-ficha-planes.mjs`).
import {
    etiquetaPlanEnFicha, ordenarPlanesFicha, tieneDatosOrigen, textoCargadoPor,
    textoCreditosPlan, textoEmpiezaEl, textoMedioPago, textoMontoCobrado, textoOrigen,
} from '../utils/fichaPlanes';
import { formatearRut } from '../utils/rut';
import { planEsIlimitado } from '../utils/alumnos';
// `behavior` del scroll: 'auto' con prefers-reduced-motion, 'smooth' en el resto
// (misma regla que usan Fidelización, el carrusel y Solicitar plan).
import { comportamientoScroll } from '../utils/scrollAlFiltro';
import { useAuth } from '../context/AuthContext';
import SuspensionSaludPanel from './admin/SuspensionSaludPanel';
// Promociones por oferta (Parte B): sección "Ofertas" de la ficha (pestaña
// Membresías) con su botón "Ofrecer promo". La sección vive en su propio
// archivo para no inflar esta ficha.
import OfertasAlumnoSeccion from './admin/OfertasAlumnoSeccion';
// Calendario de la fecha de pago del plan diferido ("Paga después") + reglas
// puras de la ventana hoy .. hoy + 90 días (testeadas en `test:pago-diferido-admin`).
import CalendarioFechaPago from './admin/CalendarioFechaPago';
import {
    DIAS_MAXIMOS_FECHA_PAGO,
    esFechaPagoValida,
    fechaPagoPorDefecto,
    fechaPagoMaxima,
} from '../utils/calendarioPagoDiferido';
// Editar una suscripción ya cargada (corrección de datos del admin, no una
// compra). El modal vive aparte para no inflar esta ficha.
import EditarSuscripcionModal, {
    TEXTO_COBRO_AUTOMATICO,
} from './EditarSuscripcionModal';
// Modal "Anular plan": anulación definitiva (no toca el dinero). Va aparte para
// no inflar esta ficha.
import AnularSuscripcionModal from './AnularSuscripcionModal';
import {
    useActualizarDescuentoConvenio, useCargarPlanConCobro,
    useCargarPlanExistente, useCargarPlanExtendido, usePagosDiferidosAdmin,
    usePanelHistorial,
} from '../hooks/queries';
// Franja "Plan diferido" de la cabecera de la ficha: se muestra SÓLO si el
// alumno debe un plan cargado con "Paga después". Reutiliza la lista de deudas
// abiertas (`GET /pagos-diferidos`), la util de formato y el MISMO modal del
// panel del inicio (no hay lógica nueva que probar acá).
import FichaAlumnoPlanDiferido from './FichaAlumnoPlanDiferido';
// Marca del plan diferido DENTRO de los datos del plan (Resumen, Planes y
// Membresías): la deuda se pega a SU suscripción por `suscripcion_id`. Los
// textos salen de la misma util (reutiliza `filaPagoDiferido`).
import { esSuscripcionDiferida, marcaPlanDiferido } from '../utils/pagoDiferidoAdmin';
import {
    calcularDescuento, calcularInicioPlan, fechaCortaISO,
    planesParaCargaConCobro, tuvoSuscripcionReal,
} from '../utils/descuentoConvenio';
import {
    OPCIONES_ESPECIALES_MIGRACION, PERIODOS_EXTENDIDOS,
    agruparPlanesCargaConCobro, agruparPlanesSelect, calcularCargaManualExtendida,
    clasesEspecialesDeSeleccion,
    clasesPorMesDelPlan, claveClasesCargaConCobro, esSeleccionEspecial,
    etiquetaPeriodoPlan, nombrePlanEspecialMigracion,
    normalizarClasesEspeciales, pasosSelectorCargaConCobro, periodoMesesDelPlan,
    planesBaseParaExtendidos,
    seleccionEspecialFull, seleccionEspecialOtro,
} from '../utils/planes';
// Las secciones del PanelHistorial (la MISMA pantalla que ve el alumno) se reutilizan
// como pestañas de esta ficha unificada. Se importan por separado para no montar el
// `<PanelHistorial>` completo, que maneja su propia pestaña por URL.
import {
    SeccionAsistencia,
    SeccionBeneficios,
    SeccionBazar,
    SeccionGestion,
    SeccionMembresias,
    SeccionPagos,
    SeccionRms,
} from './historial/PanelHistorial';
// Bloque ÚNICO de descuento (Lista / Descuento / Cobrado / origen) y del
// convenio informativo. El formato vive en `utils/lineaDescuento.js`.
import LineaDescuento from './LineaDescuento';

const TABS = [
    { key: 'resumen', label: 'Resumen' },
    { key: 'datos', label: 'Datos' },
    { key: 'planes', label: 'Planes' },
    { key: 'membresias', label: 'Membresías' },
    // Promociones por oferta: pestaña PROPIA (antes la sección vivía dentro de
    // Membresías). `soloAdmin` la oculta al resto de los roles (coach, etc.):
    // la ficha la comparten admin y coach, pero ofrecer/anular es del admin.
    { key: 'promociones', label: 'Promociones', soloAdmin: true },
    { key: 'asistencia', label: 'Asistencia' },
    { key: 'pagos', label: 'Pagos' },
    { key: 'bazar', label: 'Bazar' },
    { key: 'rms', label: 'RMs' },
    { key: 'beneficios', label: 'Beneficios' },
    { key: 'referidos', label: 'Referidos' },
    { key: 'suspension', label: 'Suspensión' },
];

/**
 * Menú de SECCIONES en tarjetas para el CELULAR (sólo < md).
 *
 * En pantallas chicas la fila de pestañas se oculta (`max-md:hidden`) y el
 * Resumen termina con esta grilla: cada tarjeta abre la MISMA sección que su
 * pestaña (`setTab(key)`), así que no hay dos navegaciones distintas. El detalle
 * de cada tarjeta sale de datos que la ficha YA tiene cargados (ninguna consulta
 * nueva). `soloAdmin` oculta Promociones al resto de los roles, igual que en
 * las pestañas.
 */
const TARJETAS_MOVIL = [
    { key: 'datos', label: 'Datos', detalle: 'Contacto y RUT', Icono: User },
    { key: 'planes', label: 'Planes', detalle: 'Historial de planes', Icono: Layers },
    { key: 'membresias', label: 'Membresías', detalle: 'Membresías del alumno', Icono: BadgeCheck },
    { key: 'promociones', label: 'Promociones', detalle: 'Ofertas del alumno', Icono: Tag, soloAdmin: true },
    { key: 'cargar', label: 'Cargar plan', detalle: 'Cobro, pago diferido o cortesía', Icono: PlusCircle },
    { key: 'pagos', label: 'Pagos', detalle: 'Cobros del alumno', Icono: Wallet },
    { key: 'bazar', label: 'Bazar', detalle: 'Compras del Bazar', Icono: ShoppingBag },
    { key: 'asistencia', label: 'Asistencia', detalle: 'Clases y asistencia', Icono: CalendarCheck },
    { key: 'rms', label: 'RMs', detalle: 'Marcas personales', Icono: Trophy },
    { key: 'beneficios', label: 'Beneficios', detalle: 'Descuentos activos', Icono: Gift },
    { key: 'referidos', label: 'Referidos', detalle: 'Código y referidos', Icono: Share2 },
    { key: 'suspension', label: 'Suspensión', detalle: 'Pausas del plan', Icono: CirclePause },
];

// Pestañas que se resuelven con `usePanelHistorial` (la fuente del alumno). El resto
// (Datos/Planes/Referidos/Suspensión/Promociones) sigue con los datos que ya carga
// esta ficha: `promociones` NO va acá (su única consulta es la del propio panel de
// ofertas, `useOfertasAlumno`).
const SECCIONES_PANEL = new Set([
    'resumen', 'asistencia', 'membresias', 'pagos', 'bazar', 'rms', 'beneficios',
]);
const POR_PAGINA = 25;

// Envuelve una sección del PanelHistorial con su estado de carga/error, sin duplicar
// el spinner en cada pestaña.
const SeccionPanel = ({ cargando, error, onReintentar, children }) => {
    if (cargando) {
        return (
            <div className="flex justify-center py-16">
                <div className="animate-spin rounded-full h-10 w-10 border-b-2 border-orange-500" />
            </div>
        );
    }
    if (error) {
        return (
            <div className="bg-red-500/10 border-l-4 border-red-500 rounded p-4 text-sm text-red-300">
                <p className="font-medium">⚠️ {error}</p>
                <button type="button" onClick={onReintentar}
                    className="mt-2 px-3 py-1 bg-red-600 text-white rounded text-xs font-bold hover:bg-red-700">
                    Reintentar
                </button>
            </div>
        );
    }
    return children;
};

// ── "Cargar plan" (traspaso BoxMagic) ──────────────────────────────────────────
// Formulario para dar de alta el plan que el alumno YA tenia en BoxMagic (la plata
// ya se cobro alla). Es la alternativa a "Aprobar Pago" cuando NO hay un cobro
// nuevo que registrar. Vive en la ficha solo si el alumno no tiene plan vigente.
// Validacion EN LINEA (sin alert/confirm del navegador) + confirmacion propia.
const CargarPlanForm = ({
    alumnoId, alumnoNombre, planes = [], suscripciones = [], onExito, onCancelar,
}) => {
    const [planId, setPlanId] = useState('');
    const [clases, setClases] = useState('');
    const [fecha, setFecha] = useState('');
    const [nota, setNota] = useState('');
    const [avisar, setAvisar] = useState(false);
    const [errores, setErrores] = useState({});
    const [confirmando, setConfirmando] = useState(false);
    const cargar = useCargarPlanExistente();

    const planesActivos = useMemo(
        () => (planes || []).filter((p) => p.activo !== false),
        [planes],
    );
    // "Cargar plan" (sin cobro) es solo para planes de 1 mes: los extendidos
    // (periodo_meses no nulo) van exclusivamente por "Cargar plan extendido".
    const planesSinExtendidos = useMemo(
        () => (planes || []).filter((p) => periodoMesesDelPlan(p) === null),
        [planes],
    );
    const gruposPlan = useMemo(
        () => agruparPlanesSelect(planesSinExtendidos),
        [planesSinExtendidos],
    );
    const planElegido = planesActivos.find((p) => String(p.id) === String(planId)) || null;
    const esIlimitado = Boolean(planElegido && (planElegido.es_ilimitado || planElegido.creditos == null));
    const maxClases = planElegido && !esIlimitado ? Number(planElegido.creditos) : null;
    const inicioPlan = useMemo(
        () => calcularInicioPlan({ suscripciones, planes, plan: planElegido }),
        [suscripciones, planes, planElegido],
    );

    // La fecha minima es MAÑANA (dia de Chile), en 'YYYY-MM-DD'. Se arma con
    // aritmetica en UTC para no depender de la zona del navegador.
    const minFecha = useMemo(() => {
        const [y, m, d] = (hoyChileStr() || '').split('-').map(Number);
        return new Date(Date.UTC(y, (m || 1) - 1, (d || 1) + 1)).toISOString().slice(0, 10);
    }, []);

    const nombreCorto = String(alumnoNombre || 'El alumno').trim().split(/\s+/)[0];
    const fechaTxt = fecha ? fecha.split('-').reverse().join('/') : '';
    const clasesTxt = (!esIlimitado && clases) ? `${clases} ${Number(clases) === 1 ? 'clase' : 'clases'}, ` : '';
    const resumen = (planElegido && fecha)
        ? `${nombreCorto} tendrá ${planElegido.nombre}, ${clasesTxt}hasta el ${fechaTxt}.`
          + (inicioPlan.fechaInicio
              ? ` Empieza el ${fechaCortaISO(inicioPlan.fechaInicio)}.` : '')
        : '';

    const validar = () => {
        const e = {};
        if (!planId) e.plan = 'Elige un plan.';
        if (planElegido && !esIlimitado) {
            const n = Number(clases);
            if (clases === '' || clases === null) e.clases = 'Indica cuántas clases le quedan.';
            else if (!Number.isFinite(n) || n < 1 || n > maxClases) e.clases = `Entre 1 y ${maxClases}.`;
        }
        if (!fecha) e.fecha = 'Elige la fecha de vencimiento.';
        else if (fecha < minFecha) e.fecha = 'La fecha debe ser futura.';
        else if (inicioPlan.fechaInicio && fecha < inicioPlan.fechaInicio) {
            e.fecha = `La fecha debe ser igual o posterior al inicio del plan (${fechaCortaISO(inicioPlan.fechaInicio)}).`;
        }
        if (inicioPlan.futura) {
            e.fecha = `El alumno ya tiene una suscripción futura (empieza el ${fechaCortaISO(inicioPlan.fechaFutura)}). No se apilan dos planes futuros.`;
        }
        setErrores(e);
        return Object.keys(e).length === 0;
    };

    const confirmar = async () => {
        setErrores({});
        try {
            const data = await cargar.mutateAsync({
                usuario_id: alumnoId,
                plan_id: Number(planId),
                clases_restantes: esIlimitado ? null : Number(clases),
                fecha_vencimiento: fecha,
                nota: nota.trim() ? nota.trim() : null,
                avisar_por_correo: avisar,
            });
            onExito(data, avisar);
        } catch (error) {
            const detalle = error?.response?.data?.detail
                || 'No se pudo cargar el plan. Intenta nuevamente.';
            setErrores({ general: detalle });
            setConfirmando(false);
        }
    };

    return (
        <div className="space-y-4" data-testid="form-cargar-plan">
            <p className="text-sm text-zinc-400">
                Para alumnos que ya tenían un plan en BoxMagic. No registra ningún cobro.
            </p>

            <div>
                <label className="block text-xs font-bold text-zinc-400 uppercase tracking-wide mb-1">Plan</label>
                <select
                    value={planId}
                    disabled={confirmando}
                    onChange={(e) => setPlanId(e.target.value)}
                    data-testid="cargar-plan-select"
                    className="w-full px-3 py-2 border border-zinc-700 bg-zinc-800 text-zinc-100 rounded-lg focus:outline-none focus:ring-2 focus:ring-orange-500"
                >
                    <option value="">-- Elige un plan --</option>
                    {gruposPlan.map((grupo) => (
                        <optgroup key={grupo.id} label={grupo.etiqueta}>
                            {grupo.opciones.map((opcion) => (
                                <option key={opcion.planId} value={opcion.planId}>
                                    {opcion.texto}
                                </option>
                            ))}
                        </optgroup>
                    ))}
                </select>
                <p
                    className="mt-2 text-[11px] text-zinc-500"
                    data-testid="cargar-plan-nota-extendidos"
                >
                    Para trimestrales, semestrales y anuales usa Cargar plan extendido.
                </p>
                {errores.plan && <p className="text-xs text-red-400 mt-1">{errores.plan}</p>}
                {planElegido && (
                    <div
                        className="mt-2 rounded-lg border border-zinc-800 bg-zinc-900/60 px-3 py-2 text-sm"
                        data-testid="cargar-plan-resumen-elegido"
                    >
                        <p className="font-medium text-zinc-100">{planElegido.nombre}</p>
                        <p className="text-xs text-zinc-400">
                            {etiquetaPeriodoPlan(Number(planElegido.periodo_meses) || 1)}
                            {' · '}
                            Precio de lista: ${Number(planElegido.precio_clp || 0).toLocaleString('es-CL')}
                        </p>
                    </div>
                )}
            </div>

            {!esIlimitado && (
                <div>
                    <label className="block text-xs font-bold text-zinc-400 uppercase tracking-wide mb-1">Clases que le quedan</label>
                    <input
                        type="number"
                        min="1"
                        max={maxClases || undefined}
                        value={clases}
                        disabled={confirmando}
                        onChange={(e) => setClases(e.target.value)}
                        data-testid="cargar-plan-clases"
                        className="w-full px-3 py-2 border border-zinc-700 bg-zinc-800 text-zinc-100 rounded-lg focus:outline-none focus:ring-2 focus:ring-orange-500"
                    />
                    {maxClases != null && <p className="text-xs text-zinc-500 mt-1">Máximo {maxClases}, el total del plan.</p>}
                    {errores.clases && <p className="text-xs text-red-400 mt-1">{errores.clases}</p>}
                </div>
            )}

            <div>
                <label className="block text-xs font-bold text-zinc-400 uppercase tracking-wide mb-1">Vence el</label>
                <input
                    type="date"
                    value={fecha}
                    min={minFecha}
                    disabled={confirmando}
                    onChange={(e) => setFecha(e.target.value)}
                    data-testid="cargar-plan-fecha"
                    className="w-full px-3 py-2 border border-zinc-700 bg-zinc-800 text-zinc-100 rounded-lg focus:outline-none focus:ring-2 focus:ring-orange-500"
                />
                {errores.fecha && <p className="text-xs text-red-400 mt-1">{errores.fecha}</p>}
            </div>

            <div>
                <label className="block text-xs font-bold text-zinc-400 uppercase tracking-wide mb-1">Nota (opcional)</label>
                <input
                    type="text"
                    maxLength={200}
                    value={nota}
                    disabled={confirmando}
                    onChange={(e) => setNota(e.target.value)}
                    data-testid="cargar-plan-nota"
                    className="w-full px-3 py-2 border border-zinc-700 bg-zinc-800 text-zinc-100 rounded-lg focus:outline-none focus:ring-2 focus:ring-orange-500"
                />
            </div>

            {resumen && (
                <p className="text-sm text-zinc-300 bg-zinc-800/60 rounded-lg px-3 py-2" data-testid="cargar-plan-resumen">
                    {resumen}
                </p>
            )}

            <label className="flex items-center gap-2 cursor-pointer text-sm text-zinc-300">
                <input
                    type="checkbox"
                    checked={avisar}
                    disabled={confirmando}
                    onChange={(e) => setAvisar(e.target.checked)}
                    data-testid="cargar-plan-avisar"
                />
                Avisar al alumno por correo
            </label>

            {errores.general && <p className="text-sm text-red-400">{errores.general}</p>}

            {confirmando ? (
                <div className="bg-amber-500/10 border-l-4 border-amber-500 rounded p-4 text-sm text-amber-200"
                    data-testid="cargar-plan-confirmar">
                    <p>¿Confirmas la carga de este plan?</p>
                    <p className="mt-1 text-amber-100">{resumen}</p>
                    <div className="flex gap-3 pt-3">
                        <button
                            type="button"
                            onClick={() => setConfirmando(false)}
                            disabled={cargar.isPending}
                            className="flex-1 px-4 py-2 border border-zinc-700 text-zinc-300 rounded-lg hover:bg-zinc-800/50 transition-colors font-medium"
                        >
                            Volver
                        </button>
                        <button
                            type="button"
                            onClick={confirmar}
                            disabled={cargar.isPending}
                            data-testid="cargar-plan-confirmar-si"
                            className="flex-1 px-4 py-2 bg-green-600 text-white rounded-lg hover:bg-green-700 transition-colors font-medium disabled:opacity-50 disabled:cursor-not-allowed"
                        >
                            {cargar.isPending ? 'Cargando...' : 'Confirmar carga'}
                        </button>
                    </div>
                </div>
            ) : (
                <div className="flex gap-3 pt-2">
                    <button
                        type="button"
                        onClick={onCancelar}
                        className="flex-1 px-4 py-2 border border-zinc-700 text-zinc-300 rounded-lg hover:bg-zinc-800/50 transition-colors font-medium"
                    >
                        Cancelar
                    </button>
                    <button
                        type="button"
                        onClick={() => { if (validar()) setConfirmando(true); }}
                        data-testid="cargar-plan-enviar"
                        className="flex-1 px-4 py-2 bg-green-600 text-white rounded-lg hover:bg-green-700 transition-colors font-medium"
                    >
                        Cargar plan
                    </button>
                </div>
            )}
        </div>
    );
};

// ── "Cargar plan extendido" (alumno migrado, sin cobro) ───────────────────────
// Opción APARTE dentro de la pestaña "Cargar plan". No hay campo de clases: el
// ciclo se carga completo (clases por mes del plan base). El backend reutiliza o
// crea OCULTO el plan extendido de (plan base + periodo).
const CargarPlanExtendidoForm = ({ alumnoId, alumnoNombre, planes = [], onExito, onCancelar }) => {
    const [planBaseId, setPlanBaseId] = useState('');
    const [clasesOtras, setClasesOtras] = useState('');
    const [periodo, setPeriodo] = useState('3');
    const [fechaTermino, setFechaTermino] = useState('');
    const [errores, setErrores] = useState({});
    const [confirmando, setConfirmando] = useState(false);
    const cargar = useCargarPlanExtendido();

    const bases = useMemo(() => planesBaseParaExtendidos(planes), [planes]);
    const baseElegida = bases.find((p) => String(p.id) === String(planBaseId)) || null;
    const esEspecial = esSeleccionEspecial(planBaseId);
    const baseEsIlimitada = Boolean(baseElegida && planEsIlimitado(baseElegida));
    // Full: el especial de migración o un plan base ILIMITADO (Full, Musculación,
    // Open Box). En ambos casos sólo hay fecha de término, sin ciclos de recarga.
    const esFull = (esEspecial && seleccionEspecialFull(planBaseId))
        || (!esEspecial && baseEsIlimitada);
    const esOtroEspecial = esEspecial && seleccionEspecialOtro(planBaseId);
    const periodoNum = Number(periodo);
    const periodoInfo = PERIODOS_EXTENDIDOS.find((p) => p.meses === periodoNum) || null;
    const clasesPorCiclo = esEspecial
        ? (esFull ? null : clasesEspecialesDeSeleccion(planBaseId, clasesOtras))
        : (baseElegida && !baseEsIlimitada ? clasesPorMesDelPlan(baseElegida) : 0);
    const hoy = useMemo(() => hoyChileStr(), []);
    const preview = useMemo(() => {
        if (!fechaTermino) return null;
        return calcularCargaManualExtendida({
            periodoMeses: periodoNum, fechaTermino, hoy, sinRecargas: esFull,
        });
    }, [fechaTermino, periodoNum, hoy, esFull]);

    // Rango permitido: de hoy a hoy + periodo*30 días (misma regla del backend).
    const maxFecha = useMemo(() => {
        const [y, m, d] = (hoy || '').split('-').map(Number);
        if (!y || !m || !d) return '';
        return new Date(Date.UTC(y, m - 1, d + periodoNum * 30)).toISOString().slice(0, 10);
    }, [hoy, periodoNum]);

    const nombreCorto = String(alumnoNombre || 'El alumno').trim().split(/\s+/)[0];
    const fechaTxt = fechaTermino ? fechaTermino.split('-').reverse().join('/') : '';
    const periodoNombre = periodoInfo ? periodoInfo.nombre.toLowerCase() : '';
    const nombreEspecial = esEspecial
        ? nombrePlanEspecialMigracion({
            clasesPorCiclo, periodoMeses: periodoNum, esIlimitado: esFull,
        })
        : '';
    const nombrePlan = esEspecial
        ? nombreEspecial
        : (baseElegida ? `${baseElegida.nombre} ${periodoNombre}` : '');
    const resumen = (planBaseId && fechaTermino && (!esOtroEspecial || clasesPorCiclo))
        ? (esFull
            ? `${nombreCorto} tendrá ${nombrePlan} sin recargas, con vencimiento el ${fechaTxt}.`
            : `${nombreCorto} tendrá ${nombrePlan} con recarga cada 30 días hasta el ${fechaTxt}.`)
        : '';
    const proximaTxt = preview?.ok && preview.proximaRecarga
        ? preview.proximaRecarga.split('-').reverse().join('/')
        : '—';

    const validar = () => {
        const e = {};
        if (!planBaseId) e.planBase = 'Elige un plan base o un plan especial.';
        if (esOtroEspecial && normalizarClasesEspeciales(clasesOtras) === null) {
            e.clases = 'Ingresa un número entero de clases por ciclo entre 1 y 30.';
        }
        if (!fechaTermino) e.fecha = 'Elige la fecha de término.';
        else if (preview && !preview.ok) {
            if (preview.error === 'fecha_pasada') e.fecha = 'La fecha de término no puede ser anterior a hoy.';
            else if (preview.error === 'fecha_lejana') e.fecha = `La fecha de término no puede superar los ${periodoNum * 30} días del periodo.`;
            else e.fecha = 'La fecha de término no es válida.';
        }
        setErrores(e);
        return Object.keys(e).length === 0;
    };

    const confirmar = async () => {
        setErrores({});
        try {
            const payload = {
                usuario_id: alumnoId,
                periodo_meses: periodoNum,
                fecha_termino: fechaTermino,
            };
            if (esEspecial) {
                if (esFull) payload.es_ilimitado = true;
                else payload.clases_por_ciclo = clasesPorCiclo;
            } else {
                payload.plan_base_id = Number(planBaseId);
            }
            const data = await cargar.mutateAsync(payload);
            onExito(data, false);
        } catch (error) {
            const detalle = error?.response?.data?.detail
                || 'No se pudo cargar el plan extendido. Intenta nuevamente.';
            setErrores({ general: detalle });
            setConfirmando(false);
        }
    };

    return (
        <div className="space-y-4" data-testid="form-cargar-plan-extendido">
            <p className="text-sm text-zinc-400">
                Para alumnos migrados que ya tenían un plan extendido. No registra ningún cobro.
            </p>

            <div>
                <label className="block text-xs font-bold text-zinc-400 uppercase tracking-wide mb-1">Plan base</label>
                <select
                    value={planBaseId}
                    disabled={confirmando}
                    onChange={(e) => setPlanBaseId(e.target.value)}
                    data-testid="cargar-extendido-plan-base"
                    className="w-full px-3 py-2 border border-zinc-700 bg-zinc-800 text-zinc-100 rounded-lg focus:outline-none focus:ring-2 focus:ring-orange-500"
                >
                    <option value="">-- Elige un plan base --</option>
                    {bases.length > 0 && (
                        <optgroup label="Planes base">
                            {bases.map((p) => (
                                <option key={p.id} value={p.id}>
                                    {p.nombre} — {planEsIlimitado(p)
                                        ? 'clases ilimitadas'
                                        : `${clasesPorMesDelPlan(p)} clases por mes`}
                                </option>
                            ))}
                        </optgroup>
                    )}
                    <optgroup label="Especiales de migración, sin precio">
                        {OPCIONES_ESPECIALES_MIGRACION.map((o) => (
                            <option key={o.valor} value={o.valor}>{o.etiqueta}</option>
                        ))}
                    </optgroup>
                </select>
                {errores.planBase && <p className="text-xs text-red-400 mt-1">{errores.planBase}</p>}
            </div>

            {esOtroEspecial && (
                <div>
                    <label className="block text-xs font-bold text-zinc-400 uppercase tracking-wide mb-1">
                        Número de clases por ciclo
                    </label>
                    <input
                        type="number"
                        min="1"
                        max="30"
                        step="1"
                        value={clasesOtras}
                        disabled={confirmando}
                        onChange={(e) => setClasesOtras(e.target.value)}
                        data-testid="cargar-extendido-clases-especial"
                        className="w-full px-3 py-2 border border-zinc-700 bg-zinc-800 text-zinc-100 rounded-lg focus:outline-none focus:ring-2 focus:ring-orange-500"
                    />
                    {errores.clases && <p className="text-xs text-red-400 mt-1">{errores.clases}</p>}
                </div>
            )}

            <div>
                <label className="block text-xs font-bold text-zinc-400 uppercase tracking-wide mb-1">Periodo</label>
                <select
                    value={periodo}
                    disabled={confirmando}
                    onChange={(e) => setPeriodo(e.target.value)}
                    data-testid="cargar-extendido-periodo"
                    className="w-full px-3 py-2 border border-zinc-700 bg-zinc-800 text-zinc-100 rounded-lg focus:outline-none focus:ring-2 focus:ring-orange-500"
                >
                    {PERIODOS_EXTENDIDOS.map((p) => (
                        <option key={p.meses} value={p.meses}>{p.etiqueta}</option>
                    ))}
                </select>
            </div>

            {(baseElegida || esEspecial) && (esFull || !esOtroEspecial || clasesPorCiclo) && (
                <div className="rounded-lg bg-zinc-800/60 px-3 py-2 text-sm text-zinc-300 space-y-1"
                    data-testid="cargar-extendido-info">
                    {esFull ? (
                        <>
                            <p>Clases ilimitadas (plan Full)</p>
                            <p>Sin recargas: sólo vencimiento</p>
                        </>
                    ) : (
                        <>
                            <p>{`Clases por ciclo: ${clasesPorCiclo} (ciclo completo)`}</p>
                            <p>Recarga cada 30 días</p>
                        </>
                    )}
                </div>
            )}

            <div>
                <label className="block text-xs font-bold text-zinc-400 uppercase tracking-wide mb-1">Fecha de término</label>
                <input
                    type="date"
                    value={fechaTermino}
                    min={hoy || undefined}
                    max={maxFecha || undefined}
                    disabled={confirmando}
                    onChange={(e) => setFechaTermino(e.target.value)}
                    data-testid="cargar-extendido-fecha"
                    className="w-full px-3 py-2 border border-zinc-700 bg-zinc-800 text-zinc-100 rounded-lg focus:outline-none focus:ring-2 focus:ring-orange-500"
                />
                {errores.fecha && <p className="text-xs text-red-400 mt-1">{errores.fecha}</p>}
            </div>

            {preview?.ok && (
                <p className="text-sm text-zinc-300 bg-zinc-800/60 rounded-lg px-3 py-2"
                    data-testid="cargar-extendido-preview">
                    {esFull
                        ? `Sin recargas - vencimiento: ${fechaTxt}`
                        : `Próxima recarga: ${proximaTxt} - recargas pendientes: ${preview.recargasPendientes}`}
                </p>
            )}

            {errores.general && <p className="text-sm text-red-400" data-testid="cargar-extendido-error">{errores.general}</p>}

            {confirmando ? (
                <div className="bg-amber-500/10 border-l-4 border-amber-500 rounded p-4 text-sm text-amber-200"
                    data-testid="cargar-extendido-confirmar">
                    <p>¿Confirmas la carga de este plan extendido?</p>
                    <p className="mt-1 text-amber-100">{resumen}</p>
                    <div className="flex gap-3 pt-3">
                        <button
                            type="button"
                            onClick={() => setConfirmando(false)}
                            disabled={cargar.isPending}
                            className="flex-1 px-4 py-2 border border-zinc-700 text-zinc-300 rounded-lg hover:bg-zinc-800/50 transition-colors font-medium"
                        >
                            Volver
                        </button>
                        <button
                            type="button"
                            onClick={confirmar}
                            disabled={cargar.isPending}
                            data-testid="cargar-extendido-confirmar-si"
                            className="flex-1 px-4 py-2 bg-green-600 text-white rounded-lg hover:bg-green-700 transition-colors font-medium disabled:opacity-50 disabled:cursor-not-allowed"
                        >
                            {cargar.isPending ? 'Cargando...' : 'Confirmar carga'}
                        </button>
                    </div>
                </div>
            ) : (
                <div className="flex gap-3 pt-2">
                    <button
                        type="button"
                        onClick={onCancelar}
                        className="flex-1 px-4 py-2 border border-zinc-700 text-zinc-300 rounded-lg hover:bg-zinc-800/50 transition-colors font-medium"
                    >
                        Cancelar
                    </button>
                    <button
                        type="button"
                        onClick={() => { if (validar()) setConfirmando(true); }}
                        data-testid="cargar-extendido-enviar"
                        className="flex-1 px-4 py-2 bg-green-600 text-white rounded-lg hover:bg-green-700 transition-colors font-medium"
                    >
                        Cargar plan extendido
                    </button>
                </div>
            )}
        </div>
    );
};

// ── "Cargar plan con cobro" (admin, ficha del alumno) ─────────────────────────
// Registra un cobro real (transferencia / efectivo / otro) o una cortesía (0).
// El inicio lo decide el backend: si hay plan vigente, el día siguiente a su
// vencimiento; si no, hoy. El formulario muestra ese inicio y el descuento en
// vivo; el monto final se calcula en el BACKEND, nunca se confía en el front.
const crearClaveIdempotencia = () => {
    const raw = (globalThis.crypto && typeof globalThis.crypto.randomUUID === 'function')
        ? globalThis.crypto.randomUUID()
        : `${Date.now()}_${Math.random().toString(36).slice(2)}`;
    return raw.replace(/[^A-Za-z0-9_-]/g, '').slice(0, 48) || `manual_${Date.now()}`;
};

const sumarDiasISO = (iso, dias) => {
    if (!iso) return null;
    const [y, m, d] = String(iso).split('-').map(Number);
    const fecha = new Date(Date.UTC(y, (m || 1) - 1, d || 1));
    fecha.setUTCDate(fecha.getUTCDate() + (Number(dias) || 0));
    return fecha.toISOString().slice(0, 10);
};

// Tipos de plan del filtro de "Con cobro": Normales, Estudiantiles,
// Extendidos y Otros. La clasificación vive en `utils/planes.js`.
const TEST_ID_TIPO_PLAN = {
    normales: 'cargar-cobro-tipo-normales',
    estudiantiles: 'cargar-cobro-tipo-estudiantiles',
    extendidos: 'cargar-cobro-tipo-extendidos',
    otros: 'cargar-cobro-tipo-otros',
};

// Etiqueta legible del medio de pago de "Cargar plan con cobro". El backend
// guarda la CLAVE (`transferencia`, `tarjeta`, `efectivo`, `otro`,
// `paga_despues`) y es él quien traduce el medio en sus pantallas; esta copia
// es sólo para el resumen de la confirmación que ve el admin ANTES de guardar.
const ETIQUETAS_MEDIO_PAGO = {
    transferencia: 'Transferencia',
    tarjeta: 'Tarjeta',
    efectivo: 'Efectivo',
    otro: 'Otro',
    paga_despues: 'Paga después',
};

// Clases del `<select>` de cada paso del selector de plan en CELULAR: 52px de
// alto, esquinas de 12px, fondo zinc-800, borde zinc-700 y foco visible. Las
// comparten los tres pasos (clases, periodo y plan).
const SELECT_PASO_MOVIL = 'h-[52px] w-full rounded-xl border border-zinc-700 bg-zinc-800 px-3 text-base text-zinc-100 focus:outline-none focus:ring-2 focus:ring-orange-500 disabled:opacity-60 disabled:cursor-not-allowed';

const CargarPlanConCobroForm = ({
    alumnoId, alumnoNombre, planes = [], suscripciones = [], onExito, onCancelar,
}) => {
    const [tipoPlan, setTipoPlan] = useState('normales');
    const [planId, setPlanId] = useState('');
    const [valorCobrado, setValorCobrado] = useState('');
    const [cortesia, setCortesia] = useState(false);
    const [medioPago, setMedioPago] = useState('transferencia');
    // Plan diferido ("Paga después"): día acordado de pago (Chile). Arranca en
    // hoy + 15 días; el calendario sólo deja elegir entre hoy y hoy + 90.
    const hoyISO = hoyChileStr();
    const [fechaPago, setFechaPago] = useState(() => fechaPagoPorDefecto(hoyISO));
    const [nota, setNota] = useState('');
    const [avisar, setAvisar] = useState(false);
    const [errores, setErrores] = useState({});
    const [confirmando, setConfirmando] = useState(false);
    const [idempotencia, setIdempotencia] = useState(null);
    // Selector de plan en CELULAR (< md): estado LOCAL sólo de interfaz (qué
    // clases y qué periodo se eligieron en los pasos). El plan elegido sigue
    // pasando por `elegirPlan`, que es quien completa el valor cobrado, el
    // descuento, la cortesía y el "Paga después".
    const [clasesSel, setClasesSel] = useState('');
    const [periodoSel, setPeriodoSel] = useState('');
    const cargar = useCargarPlanConCobro();

    const planesCobrables = useMemo(
        () => planesParaCargaConCobro(planes),
        [planes],
    );
    const gruposPlan = useMemo(
        () => agruparPlanesCargaConCobro(planesCobrables, { conPrecio: true }),
        [planesCobrables],
    );
    const tiposDisponibles = gruposPlan.filter((grupo) => grupo.opciones.length > 0);
    const tipoActivo = tiposDisponibles.some((grupo) => grupo.id === tipoPlan)
        ? tipoPlan
        : (tiposDisponibles[0]?.id || 'normales');
    const opcionesPlan = tiposDisponibles.find(
        (grupo) => grupo.id === tipoActivo)?.opciones || [];
    const planElegido = planesCobrables.find((p) => String(p.id) === String(planId)) || null;
    const precioLista = planElegido ? Number(planElegido.precio_clp) || 0 : 0;
    // Planes COMPLETOS del tipo activo para los pasos del celular: las opciones
    // del tipo ya vienen clasificadas por `agruparPlanesCargaConCobro`; acá sólo
    // se busca el objeto completo de cada `planId` (no se duplica la regla de tipos).
    const planesPorId = new Map(planesCobrables.map((p) => [String(p.id), p]));
    const planesTipoActivo = opcionesPlan
        .map((opcion) => planesPorId.get(String(opcion.planId)))
        .filter(Boolean);
    // Plan elegido para los pasos del celular (mismo `planId` que `planElegido`,
    // en su propia variable: así no se toca la memoización del resto del form).
    const planSel = planesCobrables.find((p) => String(p.id) === String(planId)) || null;
    // Pasos del celular: si hay un plan elegido mandan SUS clases y SU periodo
    // (también con un plan ya cargado o elegido en escritorio); si no, manda lo
    // que se eligió en los pasos.
    const clasesEnSelector = planSel ? claveClasesCargaConCobro(planSel) : clasesSel;
    const periodoPlanElegido = periodoMesesDelPlan(planSel);
    const periodoEnSelector = planSel
        ? (periodoPlanElegido && periodoPlanElegido > 1 ? String(periodoPlanElegido) : '')
        : periodoSel;
    const pasos = pasosSelectorCargaConCobro({
        planes: planesTipoActivo, tipo: tipoActivo,
        clases: clasesEnSelector, periodo: periodoEnSelector,
    });
    // Número del paso "Plan": 2 en normales/estudiantiles, 3 en extendidos, 1 en "otros".
    const numeroPasoPlan = 1 + (pasos.mostrarClases ? 1 : 0) + (pasos.mostrarPeriodo ? 1 : 0);
    // Línea secundaria del resultado en celular: clases (o "Full ilimitado") y,
    // si el plan es extendido, su periodo ("3 meses").
    const clasesPlanElegido = planSel && !planEsIlimitado(planSel)
        ? clasesPorMesDelPlan(planSel) : 0;
    const detallePlanElegido = [
        planEsIlimitado(planSel)
            ? 'Full ilimitado'
            : (clasesPlanElegido > 0
                ? `${clasesPlanElegido} ${clasesPlanElegido === 1 ? 'clase' : 'clases'}`
                : null),
        periodoPlanElegido && periodoPlanElegido > 1
            ? etiquetaPeriodoPlan(periodoPlanElegido) : null,
    ].filter(Boolean).join(' · ');
    const valorNum = valorCobrado === '' ? null : Number(valorCobrado);
    const calc = useMemo(
        () => calcularDescuento({ precioLista, valorCobrado: valorNum }),
        [precioLista, valorNum],
    );
    const inicioPlan = useMemo(
        () => calcularInicioPlan({ suscripciones, planes, plan: planElegido }),
        [suscripciones, planes, planElegido],
    );
    const fechaFin = planElegido && inicioPlan.fechaInicio
        ? sumarDiasISO(inicioPlan.fechaInicio, planElegido.duracion_dias || 30)
        : null;
    const nombreCorto = String(alumnoNombre || 'El alumno').trim().split(/\s+/)[0];

    // "Paga después" = PLAN DIFERIDO: el plan se activa igual que hoy, pero NO se
    // registra ingreso hasta que el alumno pague (tarjeta o comprobante aprobado).
    // Una cortesía (valor 0) no se puede diferir: no hay saldo que cobrar.
    const esPagaDespues = medioPago === 'paga_despues';
    const fechaPagoValida = !esPagaDespues || esFechaPagoValida(fechaPago, hoyISO);
    const fechaMaximaISO = fechaPagoMaxima(hoyISO);

    // Al cambiar de medio, si se elige "Paga después" se desmarca la cortesía y
    // vuelve el precio de lista (0 no es un saldo válido para diferir).
    const elegirMedioPago = (e) => {
        const medio = e.target.value;
        setIdempotencia(null);
        setMedioPago(medio);
        if (medio === 'paga_despues' && cortesia) {
            setCortesia(false);
            setValorCobrado(planElegido ? String(Number(planElegido.precio_clp) || 0) : '');
        }
    };

    const elegirFechaPago = (iso) => {
        setIdempotencia(null);
        setFechaPago(iso);
    };

    // Si cambian los datos del formulario, el próximo envío es un intento nuevo;
    // un reintento sin cambios conserva la clave (idempotencia del backend).
    const cambiarCampo = (setter) => (e) => {
        setIdempotencia(null);
        setter(e.target.value);
    };

    const elegirPlan = (valor) => {
        setIdempotencia(null);
        setPlanId(String(valor));
        // Sin plan (lo dejó vacío el <select>, un paso del celular o quedó así
        // desde afuera, p. ej. tras guardar con éxito) se limpian también las
        // clases y el periodo elegidos en los pasos del celular.
        if (String(valor) === '') {
            setClasesSel('');
            setPeriodoSel('');
        }
        if (cortesia) {
            setValorCobrado('0');
            return;
        }
        const plan = planesCobrables.find((p) => String(p.id) === String(valor));
        setValorCobrado(plan ? String(Number(plan.precio_clp) || 0) : '');
    };

    // Pasos del selector de plan en CELULAR: al elegir clases se limpia el
    // periodo y el plan; al elegir periodo se limpia el plan. Se apoya en
    // `elegirPlan('')` (misma regla de cobro que el <select> de escritorio y
    // limpia los pasos) y después fija lo recién elegido.
    const elegirClasesMovil = (valor) => {
        elegirPlan('');
        setClasesSel(valor);
        setPeriodoSel('');
    };

    const elegirPeriodoMovil = (valor) => {
        elegirPlan('');
        setClasesSel(clasesEnSelector);
        setPeriodoSel(valor);
    };

    const cambiarTipoPlan = (siguienteTipo) => {
        if (siguienteTipo === tipoActivo) return;
        setIdempotencia(null);
        setTipoPlan(siguienteTipo);
        setPlanId('');
        setClasesSel('');
        setPeriodoSel('');
        setValorCobrado('');
        setCortesia(false);
        setErrores({});
    };

    const alternarCortesia = (marcada) => {
        // Con "Paga después" no hay cortesía posible: el saldo tiene que ser > 0.
        if (marcada && esPagaDespues) return;
        setIdempotencia(null);
        setCortesia(marcada);
        if (marcada) {
            setValorCobrado('0');
        } else {
            setValorCobrado(planElegido
                ? String(Number(planElegido.precio_clp) || 0)
                : '');
        }
    };

    const descuentoVisible = calc.ok && calc.descuentoClp > 0;

    const validar = () => {
        const e = {};
        if (!planId) e.plan = 'Elige un plan.';
        if (valorCobrado === '') e.valor = 'Ingresa el valor cobrado.';
        else if (!calc.ok) {
            if (calc.error === 'cobrado_mayor_que_lista') {
                e.valor = `El valor cobrado no puede superar el precio de lista ($ ${precioLista.toLocaleString('es-CL')}).`;
            } else {
                e.valor = 'Ingresa un valor entero en CLP (0 o más).';
            }
        }
        if (inicioPlan.futura) {
            e.inicio = `El alumno ya tiene una suscripción futura (empieza el ${fechaCortaISO(inicioPlan.fechaFutura)}). No se apilan dos planes futuros.`;
        }
        if (nota.length > 200) e.nota = 'La nota no puede superar 200 caracteres.';
        // Plan diferido ("Paga después"): la fecha de pago es obligatoria y el
        // saldo tiene que ser mayor que 0 (una cortesía no se puede diferir).
        if (esPagaDespues) {
            if (valorCobrado !== '' && (cortesia || Number(valorCobrado) <= 0)) {
                e.valor = 'Con "Paga después" el valor a cobrar tiene que ser mayor que 0: una cortesía no se puede diferir.';
            }
            if (!fechaPagoValida) {
                e.fechaPago = `Elige una fecha de pago entre hoy y el ${fechaCortaISO(fechaMaximaISO)} (máximo ${DIAS_MAXIMOS_FECHA_PAGO} días).`;
            }
        }
        setErrores(e);
        return Object.keys(e).length === 0;
    };

    const confirmar = async () => {
        if (!planElegido || !calc.ok) return;
        setErrores({});
        const clave = idempotencia || crearClaveIdempotencia();
        if (!idempotencia) setIdempotencia(clave);
        try {
            const data = await cargar.mutateAsync({
                usuario_id: alumnoId,
                plan_id: Number(planId),
                valor_cobrado_clp: Number(valorCobrado),
                medio_pago: medioPago,
                // Sólo con "Paga después": la fecha acordada (YYYY-MM-DD, día de
                // Chile). Con otro medio el backend la ignora.
                ...(esPagaDespues ? { fecha_pago: fechaPago } : {}),
                nota: nota.trim() ? nota.trim() : null,
                // El descuento de la carga con cobro vale SOLO para este cobro y queda
                // en el Pago: no se guarda nada en la ficha del alumno (el backend ya
                // no escribe `usuarios.descuento_convenio_pct`).
                idempotencia: clave,
                avisar_por_correo: avisar,
            });
            onExito(data, avisar);
        } catch (error) {
            const detalle = error?.response?.data?.detail
                || 'No se pudo cargar el plan con cobro. Intenta nuevamente.';
            setErrores({ general: detalle });
            setConfirmando(false);
        }
    };

    const inicioTexto = inicioPlan.futura
        ? null
        : (inicioPlan.vigenteHasta
            ? `Empieza el ${fechaCortaISO(inicioPlan.fechaInicio)}, al vencer su plan actual (${fechaCortaISO(inicioPlan.vigenteHasta)}).`
            : `Empieza hoy (${fechaCortaISO(inicioPlan.fechaInicio)}).`);
    const resumen = planElegido && calc.ok && !inicioPlan.futura
        ? (esPagaDespues
            ? `${nombreCorto}: ${planElegido.nombre} · paga después $${Number(valorCobrado).toLocaleString('es-CL')}`
              + (descuentoVisible
                  ? ` (lista $${precioLista.toLocaleString('es-CL')}, descuento $${calc.descuentoClp.toLocaleString('es-CL')} / ${calc.porcentajeMostrado} %)`
                  : '')
              + ` · sin ingreso hasta que pague · fecha de pago ${fechaCortaISO(fechaPago)}`
              + ` · inicia ${fechaCortaISO(inicioPlan.fechaInicio)}`
              + (fechaFin ? ` y termina ${fechaCortaISO(fechaFin)}` : '')
            : (cortesia
                ? `${nombreCorto}: ${planElegido.nombre} · cortesía, sin cobro`
                : `${nombreCorto}: ${planElegido.nombre} · cobrado $${Number(valorCobrado).toLocaleString('es-CL')}`
                  + (descuentoVisible
                      ? ` (lista $${precioLista.toLocaleString('es-CL')}, descuento $${calc.descuentoClp.toLocaleString('es-CL')} / ${calc.porcentajeMostrado} %)`
                      : '')
                  + ` · ${ETIQUETAS_MEDIO_PAGO[medioPago] || medioPago}`
                  + ` · inicia ${fechaCortaISO(inicioPlan.fechaInicio)}`
                  + (fechaFin ? ` y termina ${fechaCortaISO(fechaFin)}` : '')))
        : '';
    return (
        <div className="space-y-4" data-testid="form-cargar-plan-con-cobro">
            <p className="text-sm text-zinc-400">
                Registra un plan con cobro real (transferencia, tarjeta, efectivo u otro), un plan
                con &quot;Paga después&quot; (se activa hoy y el alumno paga más adelante) o una
                cortesía con valor 0.
            </p>

            <div>
                <label className="block text-xs font-bold text-zinc-400 uppercase tracking-wide mb-1">Tipo de plan</label>
                {/* Los MISMOS chips se reutilizan en escritorio (una fila) y en
                    celular (grilla de 2 columnas, cada chip de 44px de alto): no
                    se duplican. */}
                <div className="flex flex-wrap gap-2 max-md:grid max-md:grid-cols-2" role="group" aria-label="Tipo de plan">
                    {tiposDisponibles.map((tipo) => {
                        const activo = tipo.id === tipoActivo;
                        return (
                            <button
                                key={tipo.id}
                                type="button"
                                disabled={confirmando}
                                aria-pressed={activo}
                                data-testid={TEST_ID_TIPO_PLAN[tipo.id] || `cargar-cobro-tipo-${tipo.id}`}
                                onClick={() => cambiarTipoPlan(tipo.id)}
                                className={`px-3 py-1.5 rounded-full border text-xs font-semibold transition-colors disabled:opacity-50 disabled:cursor-not-allowed max-md:flex max-md:min-h-[44px] max-md:items-center max-md:justify-center max-md:text-center ${activo
                                    ? 'border-orange-500 bg-orange-500/10 text-orange-400'
                                    : 'border-zinc-700 text-zinc-400 hover:text-zinc-200 hover:border-zinc-500'}`}
                            >
                                {tipo.etiqueta}
                            </button>
                        );
                    })}
                </div>
            </div>

            {/* Escritorio (md y más): el <select> de plan de siempre con su
                resumen (sin cambios). En celular se oculta (max-md:hidden) porque
                lo reemplaza la tarjeta con pasos de abajo. */}
            <div className="max-md:hidden">
                <label className="block text-xs font-bold text-zinc-400 uppercase tracking-wide mb-1 max-md:hidden">Plan</label>
                <select
                    value={planId}
                    disabled={confirmando}
                    onChange={(e) => elegirPlan(e.target.value)}
                    data-testid="cargar-cobro-plan"
                    className="w-full px-3 py-2 border border-zinc-700 bg-zinc-800 text-zinc-100 rounded-lg focus:outline-none focus:ring-2 focus:ring-orange-500 max-md:hidden"
                >
                    <option value="">-- Elige un plan --</option>
                    {opcionesPlan.map((opcion) => (
                        <option key={opcion.planId} value={opcion.planId}>
                            {opcion.texto}
                        </option>
                    ))}
                </select>
                {errores.plan && <p className="text-xs text-red-400 mt-1 max-md:hidden">{errores.plan}</p>}
                {planElegido && (
                    <div
                        className="mt-2 rounded-lg border border-zinc-800 bg-zinc-900/60 px-3 py-2 text-sm max-md:hidden"
                        data-testid="cargar-cobro-resumen-elegido"
                    >
                        <p className="font-medium text-zinc-100">{planElegido.nombre}</p>
                        <p className="text-xs text-zinc-400" data-testid="cargar-cobro-precio-lista">
                            {etiquetaPeriodoPlan(Number(planElegido.periodo_meses) || 1)}
                            {' · '}
                            Precio de lista: $ {precioLista.toLocaleString('es-CL')}
                        </p>
                    </div>
                )}
            </div>

            {/* Celular (< md): tarjeta elevada con pasos numerados (Variante A).
                Los chips de "Tipo de plan" son los de arriba (no se duplican) y
                el plan elegido sale SIEMPRE de `elegirPlan`, así que el valor
                cobrado, el descuento, la cortesía y "Paga después" no cambian. */}
            <div
                className="md:hidden rounded-2xl border border-zinc-700 bg-zinc-900 p-4 space-y-3"
                data-testid="cargar-cobro-movil"
            >
                <p className="border-b border-zinc-700 pb-3 text-[15px] font-medium text-zinc-100">
                    Cargar plan con cobro
                </p>

                {pasos.mostrarClases && (
                    <div>
                        <div className="mb-1.5 flex items-center gap-2">
                            <span className="flex h-[22px] w-[22px] items-center justify-center rounded-full bg-orange-500 text-xs font-medium text-zinc-900">
                                1
                            </span>
                            <label
                                htmlFor="cargar-cobro-movil-clases"
                                className="text-xs text-zinc-400"
                            >
                                Clases al mes
                            </label>
                        </div>
                        <select
                            id="cargar-cobro-movil-clases"
                            data-testid="cargar-cobro-paso-clases"
                            value={clasesEnSelector}
                            disabled={confirmando}
                            onChange={(e) => elegirClasesMovil(e.target.value)}
                            className={SELECT_PASO_MOVIL}
                        >
                            <option value="">-- Elige cuántas clases --</option>
                            {pasos.opcionesClases.map((opcion) => (
                                <option key={opcion.valor} value={opcion.valor}>
                                    {opcion.etiqueta}
                                </option>
                            ))}
                        </select>
                    </div>
                )}

                {pasos.mostrarPeriodo && (
                    <div>
                        <div className="mb-1.5 flex items-center gap-2">
                            <span className="flex h-[22px] w-[22px] items-center justify-center rounded-full bg-orange-500 text-xs font-medium text-zinc-900">
                                2
                            </span>
                            <label
                                htmlFor="cargar-cobro-movil-periodo"
                                className="text-xs text-zinc-400"
                            >
                                Periodo
                            </label>
                        </div>
                        <select
                            id="cargar-cobro-movil-periodo"
                            data-testid="cargar-cobro-paso-periodo"
                            value={periodoEnSelector}
                            disabled={confirmando}
                            onChange={(e) => elegirPeriodoMovil(e.target.value)}
                            className={SELECT_PASO_MOVIL}
                        >
                            <option value="">-- Elige el periodo --</option>
                            {pasos.opcionesPeriodo.map((opcion) => (
                                <option key={opcion.valor} value={opcion.valor}>
                                    {opcion.etiqueta}
                                </option>
                            ))}
                        </select>
                    </div>
                )}

                <div>
                    <div className="mb-1.5 flex items-center gap-2">
                        <span className="flex h-[22px] w-[22px] items-center justify-center rounded-full bg-orange-500 text-xs font-medium text-zinc-900">
                            {numeroPasoPlan}
                        </span>
                        <label
                            htmlFor="cargar-cobro-movil-plan"
                            className="text-xs text-zinc-400"
                        >
                            Plan
                        </label>
                    </div>
                    <select
                        id="cargar-cobro-movil-plan"
                        data-testid="cargar-cobro-paso-plan"
                        value={planId}
                        disabled={confirmando}
                        onChange={(e) => elegirPlan(e.target.value)}
                        className={SELECT_PASO_MOVIL}
                    >
                        <option value="">-- Elige un plan --</option>
                        {pasos.opcionesPlan.map((opcion) => (
                            <option key={opcion.planId} value={opcion.planId}>
                                {`${opcion.nombre} - $ ${opcion.precio.toLocaleString('es-CL')}`}
                            </option>
                        ))}
                    </select>
                </div>

                <div data-testid="cargar-cobro-resultado">
                    {planElegido ? (
                        <div className="flex items-center gap-3 rounded-xl border border-orange-500 bg-orange-500/10 px-3 py-3">
                            <CheckCircle2 className="h-5 w-5 shrink-0 text-orange-400" aria-hidden="true" />
                            <div className="min-w-0 flex-1">
                                <p className="font-medium text-zinc-100 truncate">{planElegido.nombre}</p>
                                <p className="text-xs text-zinc-400">{detallePlanElegido}</p>
                            </div>
                            <p className="shrink-0 text-lg font-medium text-orange-400">
                                $ {precioLista.toLocaleString('es-CL')}
                            </p>
                        </div>
                    ) : (
                        <div className="rounded-xl border border-dashed border-zinc-700 px-3 py-3 text-sm text-zinc-400">
                            Aún no eliges un plan.
                        </div>
                    )}
                    {errores.plan && (
                        <p className="mt-1 text-xs text-red-400">{errores.plan}</p>
                    )}
                </div>
            </div>

            <div>
                <label className="block text-xs font-bold text-zinc-400 uppercase tracking-wide mb-1">
                    Valor cobrado (CLP)
                </label>
                <input
                    type="number"
                    min={esPagaDespues ? 1 : 0}
                    step="1"
                    value={valorCobrado}
                    disabled={confirmando || cortesia}
                    onChange={cambiarCampo(setValorCobrado)}
                    data-testid="cargar-cobro-valor"
                    className="w-full px-3 py-2 border border-zinc-700 bg-zinc-800 text-zinc-100 rounded-lg focus:outline-none focus:ring-2 focus:ring-orange-500 disabled:opacity-60 disabled:cursor-not-allowed"
                />
                {descuentoVisible && (
                    <>
                        <p className="text-xs font-semibold text-emerald-400 mt-1" data-testid="cargar-cobro-descuento">
                            Descuento: ${calc.descuentoClp.toLocaleString('es-CL')} ({calc.porcentajeMostrado} %)
                        </p>
                        <p className="mt-0.5 text-xs text-zinc-500" data-testid="cargar-cobro-descuento-nota">
                            El descuento vale solo para este cobro.
                        </p>
                    </>
                )}
                {planElegido && valorCobrado !== '' && !calc.ok && calc.error === 'cobrado_mayor_que_lista' && (
                    <p className="text-xs text-red-400 mt-1">El valor cobrado no puede superar el precio de lista.</p>
                )}
                {errores.valor && <p className="text-xs text-red-400 mt-1">{errores.valor}</p>}
                <label className="mt-3 flex items-start gap-2 cursor-pointer text-sm text-zinc-300">
                    <input
                        type="checkbox"
                        checked={cortesia}
                        disabled={confirmando || esPagaDespues}
                        onChange={(e) => alternarCortesia(e.target.checked)}
                        data-testid="cargar-cobro-cortesia"
                        className="mt-0.5"
                    />
                    <span>
                        Cortesía (no se cobra)
                        <span className="block text-[11px] text-zinc-500">
                            {esPagaDespues
                                ? 'No se puede con "Paga después": una cortesía no tiene saldo que cobrar después.'
                                : 'El plan se carga con valor $0 y no se registra ingreso.'}
                        </span>
                    </span>
                </label>
            </div>

            <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
                <div>
                    <label className="block text-xs font-bold text-zinc-400 uppercase tracking-wide mb-1">Medio de pago</label>
                    <select
                        value={medioPago}
                        disabled={confirmando || cortesia}
                        onChange={elegirMedioPago}
                        data-testid="cargar-cobro-medio"
                        className="w-full px-3 py-2 border border-zinc-700 bg-zinc-800 text-zinc-100 rounded-lg focus:outline-none focus:ring-2 focus:ring-orange-500 disabled:opacity-60 disabled:cursor-not-allowed"
                    >
                        <option value="transferencia">Transferencia</option>
                        <option value="tarjeta">Tarjeta</option>
                        <option value="efectivo">Efectivo</option>
                        <option value="otro">Otro</option>
                        <option value="paga_despues">Paga después</option>
                    </select>
                </div>

                <div>
                    <label className="block text-xs font-bold text-zinc-400 uppercase tracking-wide mb-1">
                        Nota (opcional)
                    </label>
                    <input
                        type="text"
                        maxLength={200}
                        value={nota}
                        disabled={confirmando}
                        onChange={cambiarCampo(setNota)}
                        data-testid="cargar-cobro-nota"
                        className="w-full px-3 py-2 border border-zinc-700 bg-zinc-800 text-zinc-100 rounded-lg focus:outline-none focus:ring-2 focus:ring-orange-500"
                    />
                    {errores.nota && <p className="text-xs text-red-400 mt-1">{errores.nota}</p>}
                </div>
            </div>

            {esPagaDespues && (
                <div className="space-y-2" data-testid="cargar-cobro-diferido">
                    <label className="block text-xs font-bold text-zinc-400 uppercase tracking-wide">
                        Fecha de pago acordada
                    </label>
                    <CalendarioFechaPago
                        fecha={fechaPago}
                        hoyISO={hoyISO}
                        onCambiar={elegirFechaPago}
                        disabled={confirmando}
                    />
                    {errores.fechaPago && (
                        <p className="text-xs text-red-400" data-testid="cargar-cobro-fecha-error">
                            {errores.fechaPago}
                        </p>
                    )}
                    <p className="rounded-lg bg-amber-500/10 border-l-4 border-amber-500 px-3 py-2 text-xs text-amber-200"
                        data-testid="cargar-cobro-diferido-nota">
                        El plan se activa hoy y el alumno puede usarlo desde ya. No se registra
                        ingreso hasta que pague: cuando pague con tarjeta desde la app, el ingreso
                        se registra solo. Si paga por transferencia, el alumno sube su comprobante
                        y lo apruebas tú acá.
                    </p>
                </div>
            )}

            <div className="rounded-lg bg-zinc-800/60 px-3 py-2 text-sm text-zinc-300"
                data-testid="cargar-cobro-inicio">
                {inicioPlan.futura ? (
                    <p className="text-amber-300">
                        El alumno ya tiene una suscripción futura (empieza el {fechaCortaISO(inicioPlan.fechaFutura)}).
                        No se apilan dos planes futuros.
                    </p>
                ) : <p>{inicioTexto}</p>}
                {errores.inicio && <p className="text-xs text-red-400 mt-1">{errores.inicio}</p>}
            </div>

            <label className="flex items-center gap-2 cursor-pointer text-sm text-zinc-300">
                <input
                    type="checkbox"
                    checked={avisar}
                    disabled={confirmando}
                    onChange={(e) => { setIdempotencia(null); setAvisar(e.target.checked); }}
                    data-testid="cargar-cobro-avisar"
                />
                Avisar al alumno por correo
            </label>

            {errores.general && <p className="text-sm text-red-400" data-testid="cargar-cobro-error">{errores.general}</p>}
            {confirmando ? (
                <div className="bg-amber-500/10 border-l-4 border-amber-500 rounded p-4 text-sm text-amber-200"
                    data-testid="cargar-cobro-confirmar">
                    <p>{esPagaDespues
                        ? '¿Confirmas cargar este plan con "Paga después"?'
                        : '¿Confirmas cargar este plan y registrar el cobro?'}</p>
                    <p className="mt-1 text-amber-100" data-testid="cargar-cobro-resumen">{resumen}</p>
                    <div className="flex gap-3 pt-3">
                        <button
                            type="button"
                            onClick={() => setConfirmando(false)}
                            disabled={cargar.isPending}
                            className="flex-1 px-4 py-2 border border-zinc-700 text-zinc-300 rounded-lg hover:bg-zinc-800/50 transition-colors font-medium"
                        >
                            Volver
                        </button>
                        <button
                            type="button"
                            onClick={confirmar}
                            disabled={cargar.isPending}
                            data-testid="cargar-cobro-confirmar-si"
                            className="flex-1 px-4 py-2 bg-green-600 text-white rounded-lg hover:bg-green-700 transition-colors font-medium disabled:opacity-50 disabled:cursor-not-allowed"
                        >
                            {cargar.isPending
                                ? 'Cargando...'
                                : (cortesia
                                    ? 'Confirmar carga como cortesía'
                                    : (esPagaDespues
                                        ? 'Confirmar plan con "Paga después"'
                                        : 'Confirmar carga y cobro'))}
                        </button>
                    </div>
                </div>
            ) : (
                <div className="flex gap-3 pt-2">
                    <button
                        type="button"
                        onClick={onCancelar}
                        className="flex-1 px-4 py-2 border border-zinc-700 text-zinc-300 rounded-lg hover:bg-zinc-800/50 transition-colors font-medium"
                    >
                        Cancelar
                    </button>
                    <button
                        type="button"
                        onClick={() => { if (validar()) setConfirmando(true); }}
                        disabled={inicioPlan.futura}
                        data-testid="cargar-cobro-enviar"
                        className="flex-1 px-4 py-2 bg-green-600 text-white rounded-lg hover:bg-green-700 transition-colors font-medium disabled:opacity-50 disabled:cursor-not-allowed"
                    >
                        {cortesia
                            ? 'Cargar plan como cortesía'
                            : (esPagaDespues ? 'Cargar plan con "Paga después"' : 'Cargar plan y registrar cobro')}
                    </button>
                </div>
            )}
        </div>
    );
};

// Selector de modo: el formulario de planes normales queda igual, la carga de
// plan extendido vive como una opción APARTE y "Con cobro" es la tercera.
// Las opciones SIN cobro (traspaso BoxMagic) solo se muestran si el alumno
// NUNCA tuvo una suscripción real; si ya tuvo, solo se ve "Con cobro". El
// backend valida la misma regla.
const CargarPlanPanel = (props) => {
    const [modo, setModo] = useState('normal');
    const baseBoton = 'flex-1 px-3 py-2 rounded-lg border text-sm font-medium transition-colors';
    const tuvoPlanReal = useMemo(
        () => tuvoSuscripcionReal(props.suscripciones || []),
        [props.suscripciones],
    );
    // Si el alumno ya tuvo un plan real, solo se muestra "Con cobro" (sin
    // pestañas internas ni opciones sin cobro).
    if (tuvoPlanReal) return <CargarPlanConCobroForm {...props} />;
    return (
        <div className="space-y-4">
            <div className="flex flex-wrap gap-2" role="tablist" aria-label="Tipo de carga de plan">
                <button
                    type="button"
                    role="tab"
                    aria-selected={modo === 'normal'}
                    data-testid="modo-cargar-normal"
                    onClick={() => setModo('normal')}
                    className={`${baseBoton} ${modo === 'normal'
                        ? 'border-orange-500 bg-orange-500/10 text-orange-400'
                        : 'border-zinc-700 text-zinc-400 hover:text-zinc-200'}`}
                >
                    Cargar plan
                </button>
                <button
                    type="button"
                    role="tab"
                    aria-selected={modo === 'extendido'}
                    data-testid="modo-cargar-extendido"
                    onClick={() => setModo('extendido')}
                    className={`${baseBoton} ${modo === 'extendido'
                        ? 'border-orange-500 bg-orange-500/10 text-orange-400'
                        : 'border-zinc-700 text-zinc-400 hover:text-zinc-200'}`}
                >
                    Cargar plan extendido
                </button>
                <button
                    type="button"
                    role="tab"
                    aria-selected={modo === 'con_cobro'}
                    data-testid="modo-cargar-con-cobro"
                    onClick={() => setModo('con_cobro')}
                    className={`${baseBoton} ${modo === 'con_cobro'
                        ? 'border-orange-500 bg-orange-500/10 text-orange-400'
                        : 'border-zinc-700 text-zinc-400 hover:text-zinc-200'}`}
                >
                    Con cobro
                </button>
            </div>
            {modo === 'normal'
                ? <CargarPlanForm {...props} />
                : modo === 'extendido'
                    ? <CargarPlanExtendidoForm {...props} />
                    : <CargarPlanConCobroForm {...props} />}
        </div>
    );
};

// ── Descuento por convenio (pestaña Beneficios de la ficha) ───────────────────
// Sección propia ARRIBA de los regalos de fidelización. Solo el admin del box
// puede editarla (la ficha es una vista de admin). El porcentaje se guarda
// exacto (4 decimales) y se muestra redondeado; "Quitar" lo deja sin convenio.
//
// 2026-12: el porcentaje es SOLO INFORMATIVO. No cambia el precio de ninguna
// compra (el descuento de un cobro se define al cargar el plan con cobro y queda
// en su Pago) y se muestra mientras el plan del alumno siga vigente: la línea
// sale de `descuento_convenio_vigente_pct` / `descuento_convenio_vigente_hasta`
// (vigencia resuelta por el backend), nunca del porcentaje guardado crudo.
const DescuentoConvenioSection = ({
    alumnoId, pctActual, vigentePct, vigenteHasta, onActualizado,
}) => {
    const inicial = pctActual !== null && pctActual !== undefined ? String(Number(pctActual)) : '';
    const [valor, setValor] = useState(inicial);
    const [error, setError] = useState('');
    const [mensaje, setMensaje] = useState('');
    const actualizar = useActualizarDescuentoConvenio();

    const pctNum = valor === '' ? null : Number(valor);
    const invalido = valor !== '' && (!Number.isFinite(pctNum) || pctNum < 0 || pctNum > 100);

    const guardar = async () => {
        setError('');
        setMensaje('');
        if (valor === '' || invalido) {
            setError('Ingresa un porcentaje entre 0 y 100.');
            return;
        }
        try {
            const resp = await actualizar.mutateAsync({
                alumnoId,
                pct: pctNum === 0 ? null : pctNum,
            });
            onActualizado?.(resp?.descuento_convenio_pct ?? null);
            setMensaje(resp?.descuento_convenio_pct
                ? `Porcentaje guardado: ${resp.descuento_pct_mostrado} % (${resp.descuento_convenio_pct} % exacto).`
                : 'Porcentaje quitado.');
        } catch (e) {
            setError(e?.response?.data?.detail || 'No se pudo guardar el porcentaje.');
        }
    };

    const quitar = async () => {
        setError('');
        setMensaje('');
        try {
            const resp = await actualizar.mutateAsync({ alumnoId, pct: null });
            onActualizado?.(resp?.descuento_convenio_pct ?? null);
            setMensaje('Porcentaje quitado.');
        } catch (e) {
            setError(e?.response?.data?.detail || 'No se pudo quitar el porcentaje.');
        }
    };

    return (
        <div className="bg-zinc-800/60 border border-zinc-700 rounded-lg shadow-sm p-5"
            data-testid="descuento-convenio">
            <h3 className="text-sm font-bold uppercase tracking-wide text-orange-400 mb-1">
                Descuento por convenio
            </h3>
            <p className="text-xs text-zinc-500 mb-3">
                Porcentaje informativo: se muestra mientras el plan del alumno siga vigente y
                no cambia el precio de las compras. El descuento de un cobro se define al cargar
                el plan con cobro. Se guarda exacto y se muestra redondeado.
            </p>
            <div className="flex flex-wrap items-end gap-3">
                <div>
                    <label className="block text-xs font-bold text-zinc-400 uppercase tracking-wide mb-1"
                        htmlFor="descuento-convenio-pct">
                        Porcentaje (0 a 100)
                    </label>
                    <input
                        id="descuento-convenio-pct"
                        type="number"
                        min="0"
                        max="100"
                        step="0.0001"
                        value={valor}
                        disabled={actualizar.isPending}
                        onChange={(e) => setValor(e.target.value)}
                        data-testid="descuento-convenio-input"
                        className="w-40 px-3 py-2 border border-zinc-700 bg-zinc-900 text-zinc-100 rounded-lg focus:outline-none focus:ring-2 focus:ring-orange-500"
                    />
                </div>
                <button
                    type="button"
                    onClick={guardar}
                    disabled={actualizar.isPending || invalido}
                    data-testid="descuento-convenio-guardar"
                    className="px-4 py-2 rounded-lg bg-orange-600 text-white text-sm font-bold hover:bg-orange-700 disabled:opacity-50"
                >
                    {actualizar.isPending ? 'Guardando...' : 'Guardar'}
                </button>
                <button
                    type="button"
                    onClick={quitar}
                    disabled={actualizar.isPending || pctActual == null}
                    data-testid="descuento-convenio-quitar"
                    className="px-4 py-2 rounded-lg border border-zinc-600 text-zinc-200 text-sm font-medium hover:bg-zinc-700 disabled:opacity-50"
                >
                    Quitar
                </button>
            </div>
            {/* Vigencia del porcentaje informativo: sale de `descuento_convenio_vigente_pct`
                / `_hasta` (el backend la resuelve con el plan EN CURSO). Sin plan vigente no
                se pinta la línea; el % guardado sigue en el campo editable de arriba. */}
            {vigentePct !== null && vigentePct !== undefined && (
                <LineaDescuento
                    convenio={{ pct: vigentePct, hasta: vigenteHasta }}
                    testid="descuento-convenio-vigente"
                    className="mt-3"
                />
            )}
            {error && <p className="mt-2 text-sm text-red-400" data-testid="descuento-convenio-error">{error}</p>}
            {mensaje && <p className="mt-2 text-sm text-emerald-300" data-testid="descuento-convenio-mensaje">{mensaje}</p>}
        </div>
    );
};

/**
 * Ficha unificada del alumno (vista admin) con 11 pestañas. Es el ÚNICO punto de entrada
 * a la ficha desde el padrón de Alumnos: fusiona la antigua "consulta rápida" (Datos/
 * Planes/Referidos/Suspensión) con las secciones del `PanelHistorial` (Membresías/
 * Asistencia/Pagos/Bazar/RMs/Beneficios y el bloque de gestión del Resumen), la MISMA
 * fuente que ve el alumno en `/mi-historial`.
 *
 * Los datos "propios" (usuario, suscripciones, referidos, suspensiones) se cargan con
 * `Promise.allSettled`: cada bloque se resuelve aparte y muestra su propio error, sin
 * dejar la ficha en blanco por un solo fallo. Las pestañas de historial usan
 * `usePanelHistorial` (caché de React Query) controlado por el estado `tab` local.
 *
 * Esta ficha es el ÚNICO punto de entrada a la historia del alumno desde el panel: la
 * pantalla aparte `/admin/alumnos/:id/historial` se eliminó por redundante (todas sus
 * secciones están acá, más Datos/Planes/Referidos/Suspensión y la gestión del box). Por
 * eso ya no hay botón "Ver historial completo": no había a dónde ir.
 */
const BOTON_CABECERA = 'px-3 py-1.5 rounded-lg border border-zinc-600 text-sm font-medium text-zinc-200 hover:bg-zinc-800 hover:border-zinc-500 transition-colors max-md:flex-1 max-md:min-w-0 max-md:h-10 max-md:px-1 max-md:py-0 max-md:text-[13px]';
// Mismo botón de cabecera en rojo (acción destructiva: "Dar de baja").
// En celular lleva un poco más de ancho (flex-[1.2]) para que el texto no se corte.
const BOTON_CABECERA_PELIGRO = 'px-3 py-1.5 rounded-lg border border-red-500/60 text-sm font-medium text-red-300 hover:bg-red-500/10 hover:border-red-500 transition-colors max-md:flex-[1.2] max-md:min-w-0 max-md:h-10 max-md:px-1 max-md:py-0 max-md:text-[13px]';

const FichaAlumnoTabs = ({
    alumnoId,
    nombre,
    onCerrar,
    onVoucher,
    onEditar,
    onSolicitarBaja,
    puedeDarDeBaja,
}) => {
    const [tab, setTab] = useState('resumen');
    const [pagina, setPagina] = useState(1);
    const [data, setData] = useState(null);
    const [suscripcion, setSuscripcion] = useState(null);
    const [suscripcionesActivas, setSuscripcionesActivas] = useState([]);
    const [planes, setPlanes] = useState([]);
    const [codigoReferido, setCodigoReferido] = useState(null);
    const [suscripciones, setSuscripciones] = useState([]);
    const [referidosUsados, setReferidosUsados] = useState([]);
    const [suspensionesPropias, setSuspensionesPropias] = useState([]);
    const [mensajeCarga, setMensajeCarga] = useState(null);
    const [loading, setLoading] = useState(true);
    const [errores, setErrores] = useState({});
    // Suscripción que se está corrigiendo en el modal "Editar" (pestaña Planes).
    const [suscripcionAEditar, setSuscripcionAEditar] = useState(null);
    // Suscripción que se está anulando en el modal "Anular plan" (pestaña Planes).
    const [suscripcionAAnular, setSuscripcionAAnular] = useState(null);
    // Contador para volver a cargar la ficha después de anular (el POST devuelve
    // sólo id + reservas canceladas; la ficha recarga el estado real).
    const [refresco, setRefresco] = useState(0);
    // El botón "Editar" es SOLO del admin/administrador del box: el coach y el
    // alumno pueden ver la ficha, pero no corregir una suscripción a mano (el
    // backend responde 403 igual: esto es la mitad visible de la regla).
    const { rol } = useAuth();
    const esAdmin = rol === 'administrador' || rol === 'admin';

    // ── "Plan diferido" del alumno (franja bajo la cabecera de la ficha) ──────
    // MISMA lista que la tarjeta "Pagos diferidos" del inicio
    // (`GET /pagos-diferidos`, deudas abiertas del box): no hay endpoint por
    // alumno, así que se filtra por `alumno_id` acá. Las mutaciones invalidan
    // `['pagos-diferidos']` al aprobar/rechazar el comprobante, la lista se
    // refresca y la franja se actualiza sola. `autoRefrescoMs` de 30 s es el
    // mismo del panel: si el alumno sube su comprobante, la franja lo muestra.
    const pagosDiferidosQ = usePagosDiferidosAdmin({ autoRefrescoMs: 30_000 });
    const deudaDiferida = useMemo(() => {
        const lista = Array.isArray(pagosDiferidosQ.data) ? pagosDiferidosQ.data : [];
        return lista.find((d) => String(d.alumno_id) === String(alumnoId)) || null;
    }, [pagosDiferidosQ.data, alumnoId]);
    // La misma deuda pegada a SU suscripción (`suscripcion_id`): marca el
    // Resumen, la fila de Planes y el detalle de Membresías. `null` sin deuda o
    // si la deuda no está vinculada a una suscripción (ahí sólo queda la franja).
    const hoyISO = hoyChileStr();
    const marcaDiferida = useMemo(
        () => marcaPlanDiferido(deudaDiferida, hoyISO),
        [deudaDiferida, hoyISO],
    );

    // Pestañas de historial (membresías/asistencia/pagos/bazar/rms/beneficios + el bloque
    // de gestión del Resumen): la MISMA fuente que ve el alumno en `/mi-historial`. Sólo se
    // pide cuando la pestaña activa lo necesita (`enabled`), para no pegar al backend en
    // Datos/Planes/Referidos/Suspensión.
    const seccionPanel = SECCIONES_PANEL.has(tab) ? tab : 'resumen';
    const {
        data: panel,
        isPending: cargandoPanel,
        isError: errorPanel,
        error: errorConsulta,
        refetch: reintentarPanel,
    } = usePanelHistorial({
        alumnoId,
        seccion: seccionPanel,
        pagina,
        porPagina: POR_PAGINA,
        enabled: SECCIONES_PANEL.has(tab),
    });
    const errorPanelMsg = errorPanel
        ? (errorConsulta?.response?.data?.detail || 'No se pudo cargar el historial.')
        : '';

    useEffect(() => {
        if (!alumnoId) return;
        setLoading(true);
        setErrores({});
        const carga = async () => {
            const [usr, sus, plan, cod, suscHist, refs, susp] = await Promise.allSettled([
                api.get(`/api/v1/usuarios/${alumnoId}`),
                api.get('/api/v1/suscripciones', { params: { usuario_id: alumnoId, estado: 'activo' } }),
                api.get('/api/v1/planes'),
                api.get(`/api/v1/admin/alumnos/${alumnoId}/codigo-referido`),
                api.get('/api/v1/suscripciones', { params: { usuario_id: alumnoId } }),
                api.get(`/api/v1/admin/alumnos/${alumnoId}/referidos-usados`),
                api.get('/api/v1/admin/suspensiones', { params: { usuario_id: alumnoId } }),
            ]);
            const det = (r) => r.reason?.response?.data?.detail || r.reason?.message || 'No se pudo cargar';
            const errs = {};

            if (usr.status === 'fulfilled') setData(usr.value.data || {});
            else { setData(null); errs.usuario = det(usr); }

            if (sus.status === 'fulfilled') {
                const activas = Array.isArray(sus.value.data) ? sus.value.data : [];
                setSuscripcionesActivas(activas);
                setSuscripcion(activas[0] || null);
            } else errs.suscripcion = det(sus);

            if (plan.status === 'fulfilled') {
                const d = plan.value.data;
                setPlanes(Array.isArray(d) ? d : (d?.planes || []));
            } else errs.planes = det(plan);

            if (cod.status === 'fulfilled') setCodigoReferido(cod.value.data || null);
            else errs.codigo = det(cod);

            if (suscHist.status === 'fulfilled') setSuscripciones(Array.isArray(suscHist.value.data) ? suscHist.value.data : []);
            else errs.suscripciones = det(suscHist);

            if (refs.status === 'fulfilled') setReferidosUsados(Array.isArray(refs.value.data) ? refs.value.data : []);
            else errs.referidos = det(refs);

            if (susp.status === 'fulfilled') setSuspensionesPropias(Array.isArray(susp.value.data) ? susp.value.data : []);
            else errs.suspensiones = det(susp);

            setErrores(errs);
            setLoading(false);
        };
        void carga();  // fire-and-forget: usa Promise.allSettled y pinta el error de cada bloque
    }, [alumnoId, refresco]);

    // Al cambiar de alumno se vuelve a la pestaña Resumen.
    // Al cambiar de alumno se vuelve a Resumen y se limpia el aviso de carga.
    useEffect(() => { setTab('resumen'); setMensajeCarga(null); }, [alumnoId]);

    // Planes que cuentan como vigentes en la ficha (Resumen y "Membresía
    // activa"): una suscripción ANULADA no cuenta (se filtra por robustez,
    // aunque el backend ya no la manda en `?estado=activo`).
    const activasNoAnuladas = suscripcionesActivas.filter(
        (s) => !esSuscripcionAnulada(s));
    // Orden de la tarjeta "Planes activos": primero los vigentes y después los que
    // están en cola, por fecha de inicio (regla pura en `utils/fichaPlanes.js`).
    const planesVigentes = ordenarPlanesFicha(
        activasNoAnuladas.length > 0
            ? activasNoAnuladas
            : (suscripcion && !esSuscripcionAnulada(suscripcion) ? [suscripcion] : []),
        hoyISO,
    );
    const suscripcionesOrdenadas = useMemo(
        () => [...suscripciones].sort((a, b) => new Date(b.fecha_inicio || 0) - new Date(a.fecha_inicio || 0)),
        [suscripciones],
    );

    const fmtFecha = (v) => (v ? (fmtFechaChile(v) || '—') : '—');

    // Fila "Creado por" (pestaña Datos): texto "<nombre> el <fecha corta>" o
    // null. Solo existe cuando el backend expone `creado_por_nombre` (personal
    // del box); sin nombre la fila no se pinta.
    const creadoPorTexto = textoCreadoPor(data, fmtFecha);

    // La pestaña "Cargar plan" está SIEMPRE visible para cualquier alumno: dentro
    // se ofrecen las opciones sin cobro (solo si nunca tuvo plan real) y "Con cobro".
    const tabsVisibles = [...TABS, { key: 'cargar', label: 'Cargar plan' }];

    // ── Celular: al cambiar de sección la vista parte ARRIBA ──────────────────
    // `contenidoRef` es el contenedor que hace scroll (`overflow-y-auto flex-1
    // min-h-0`, el de siempre). En el celular el menú de tarjetas reemplaza a la
    // fila de pestañas y la sección nueva tiene que empezar desde arriba; en
    // escritorio el scroll NO se toca (las pestañas se comportan igual que hoy).
    // El corte `max-width: 767px` es el mismo de Tailwind (`md` = 768 px) y
    // `comportamientoScroll` respeta `prefers-reduced-motion`.
    const contenidoRef = useRef(null);
    useEffect(() => {
        const caja = contenidoRef.current;
        if (!caja) return;
        const esCelular = typeof window !== 'undefined'
            && typeof window.matchMedia === 'function'
            && window.matchMedia('(max-width: 767px)').matches;
        if (!esCelular) return;
        caja.scrollTo({ top: 0, behavior: comportamientoScroll() });
    }, [tab]);

    // Al cargar el plan: se agrega a la lista local; se deja un aviso de éxito.
    // Si el nuevo plan empieza al vencer el actual, no se reemplaza la membresía
    // vigente que muestra el Resumen.
    const onCargarExito = (data, avisar) => {
        const cobrado = Number(data.precio_final_clp) || 0;
        const descuentoClp = Number(data.descuento_clp) || 0;
        // Mismo objeto UNIFORME que devuelve el backend al recargar (sólo se
        // renombran sus campos): con "Paga después" todavía no hay Pago -> sin cobro.
        // Una carga SIN cobro (traspaso) tampoco tiene Pago -> sin cobro.
        const objetoDescuento = data.precio_lista_clp !== undefined && data.precio_lista_clp !== null
            ? {
                precio_lista_clp: data.precio_lista_clp,
                descuento_clp: descuentoClp,
                descuento_pct: data.descuento_pct,
                cobrado_clp: cobrado,
                origen: data.es_cortesia ? 'cortesia' : (descuentoClp > 0 ? 'manual' : 'ninguno'),
                sin_cobro: Boolean(data.pago_diferido_id),
            }
            : { sin_cobro: true, origen: 'ninguno' };
        const nueva = {
            id: data.id, plan_id: data.plan_id, estado: 'activo',
            creditos_totales: data.creditos_totales,
            creditos_disponibles: data.creditos_disponibles,
            // Un plan nuevo no hereda el extra por mes de la suscripción anterior.
            clases_extra_mes: 0,
            fecha_inicio: data.fecha_inicio || new Date().toISOString(),
            fecha_expiracion: data.fecha_expiracion,
            precio_pagado_clp: data.precio_final_clp,
            descuento: objetoDescuento,
        };
        setSuscripciones((prev) => [...prev, nueva]);
        // "Paga después": el plan rige igual, pero el pago queda agendado como
        // deuda del alumno (visible en la tarjeta "Pagos diferidos" del panel).
        const textoDiferido = data.pago_diferido_id
            ? ` Plan con "Paga después": el pago quedó agendado para el ${fechaCortaISO(data.fecha_pago)}.`
            : '';
        if (data.motivo_inicio === 'al_vencer_plan_actual') {
            const inicioTxt = fmtFechaChile(data.fecha_inicio) || '';
            const conCobro = data.precio_final_clp !== undefined;
            setMensajeCarga(
                `${conCobro ? 'Plan cargado con cobro' : 'Plan cargado'}. `
                + `Empieza el ${inicioTxt}, al vencer su plan actual.${textoDiferido}`);
            setTab('resumen');
            return;
        }
        setSuscripcion(nueva);
        setSuscripcionesActivas((prev) => [
            ...prev.filter((s) => s.id !== nueva.id), nueva,
        ]);
        setMensajeCarga(avisar && !data.correo_enviado
            ? `Plan cargado. El alumno ya puede reservar. No se pudo enviar el correo.${textoDiferido}`
            : `Plan cargado. El alumno ya puede reservar.${textoDiferido}`);
        setTab('resumen');
    };

    // Corrección de una suscripción ya cargada (modal "Editar"): la fila que
    // devuelve el PUT reemplaza la de la lista local (la pestaña Planes y el
    // Resumen leen de acá) y se deja un aviso corto. El modal ya invalidó las
    // consultas de React Query del resto de los paneles.
    const onSuscripcionEditada = (actualizada) => {
        if (!actualizada || actualizada.id === null || actualizada.id === undefined) return;
        const fusionar = (s) => (s.id === actualizada.id ? { ...s, ...actualizada } : s);
        setSuscripciones((prev) => prev.map(fusionar));
        setSuscripcionesActivas((prev) => prev.map(fusionar));
        setSuscripcion((prev) => (prev && prev.id === actualizada.id
            ? { ...prev, ...actualizada } : prev));
        setMensajeCarga('Suscripción actualizada.');
    };

    // Anulación de un plan (modal "Anular plan"): la anulación es definitiva y
    // el POST devuelve sólo `suscripcion_id` + `reservas_canceladas`, así que se
    // recarga la ficha para traer el estado real (anulada_en, motivo, quién) y
    // se deja un aviso corto. El hook ya invalidó las consultas de React Query.
    const onSuscripcionAnulada = () => {
        setMensajeCarga('Plan anulado. El pago no se modifica.');
        setRefresco((n) => n + 1);
    };

    const etiquetaEstado = (d) => {
        const est = String(d?.estado || '').toLowerCase();
        if (est === 'pendiente_activacion') return { texto: 'Pendiente', clase: 'bg-amber-500/15 text-amber-300' };
        if (est === 'rechazado') return { texto: 'Rechazado', clase: 'bg-red-500/15 text-red-300' };
        if (est === 'activo' || d?.activo) return { texto: 'Activo', clase: 'bg-emerald-500/15 text-emerald-300' };
        return { texto: 'Inactivo', clase: 'bg-red-500/15 text-red-300' };
    };

    if (!alumnoId) return null;

    const estadoBadge = data ? etiquetaEstado(data) : null;
    const nombreAlumno = data?.nombre || nombre || 'Ficha del alumno';
    const correoAlumno = data?.correo || '';
    // Aviso "Plan en cola" y recuadro "Beneficios vigentes" del Resumen: salen del
    // MISMO panel que ya carga la pestaña (sin una consulta extra). Sólo se pintan
    // si hay algo (sin solicitud en cola / sin beneficios, quedan ocultos).
    const planEnCola = panel?.datos?.plan_en_cola || null;
    const detalleCola = planEnCola ? detallePlanEnCola(planEnCola) : '';
    const filasBeneficios = filasBeneficiosVigentes(panel?.datos?.beneficios_vigentes);
    // Nombre de la sección abierta: lo muestra la fila "Volver" del celular.
    const etiquetaSeccion = tabsVisibles.find((t) => t.key === tab)?.label || '';

    return (
        <div className="flex flex-col flex-1 min-h-0 bg-zinc-900" data-testid="ficha-alumno-contenido">
            <div className="md:px-5 md:py-4 max-md:px-3 max-md:pt-2.5 max-md:pb-0 border-b border-zinc-800 shrink-0 max-md:flex max-md:flex-col max-md:gap-2">
                {/* En celular la tarjeta ocupa toda la pantalla: fila superior con "Volver a la
                    lista" a la izquierda y la X a la derecha (la X del grupo de acciones queda
                    solo en escritorio). Ambas se ocultan si no hay onCerrar. */}
                {onCerrar && (
                    <div className="md:hidden flex items-center justify-between gap-2 mb-2">
                        <button
                            type="button"
                            onClick={onCerrar}
                            data-testid="ficha-volver-lista"
                            className="inline-flex items-center gap-1 h-10 rounded-lg border border-zinc-600 px-3 text-sm font-medium text-zinc-200 hover:bg-zinc-800"
                        >
                            ← Volver a la lista
                        </button>
                        <button
                            type="button"
                            onClick={onCerrar}
                            aria-label="Cerrar ficha"
                            data-testid="ficha-cerrar-movil"
                            className="md:hidden inline-flex items-center justify-center w-10 h-10 shrink-0 rounded-lg border border-zinc-600 text-zinc-300 text-lg leading-none hover:bg-zinc-800 hover:text-white"
                        >
                            ×
                        </button>
                    </div>
                )}
                <div className="flex flex-wrap items-start justify-between gap-3">
                    <div className="min-w-0">
                        <div className="flex flex-wrap items-center gap-2">
                            <h2 id="ficha-alumno-titulo" className="text-xl md:text-2xl font-bold text-zinc-100 break-words">
                                {nombreAlumno}
                            </h2>
                            {estadoBadge && (
                                <span className={`px-3 py-1 rounded-full text-xs font-bold border border-current ${estadoBadge.clase}`}>
                                    {estadoBadge.texto}
                                </span>
                            )}
                        </div>
                        <p className="text-[13px] md:text-sm text-zinc-400 break-words">{correoAlumno}</p>
                    </div>
                    {/* Acciones de la ficha: Voucher, Historial (lleva a la pestaña Asistencia,
                        que es donde vive el historial), Editar y Dar de baja. Voucher, Editar y
                        la baja reutilizan los MISMOS manejadores de Alumnos.jsx (su modal de
                        siempre y la confirmación de baja). En escritorio envuelve si hace falta
                        (`flex-wrap md:shrink-0`), igual que antes. En celular los cuatro van en
                        UNA sola fila repartidos en partes iguales (`max-md:flex-nowrap max-md:w-full`
                        con `max-md:gap-1.5`; cada botón `flex-1`, alto 40px). La X móvil vive en la
                        fila superior. */}
                    <div className="flex flex-wrap items-center gap-2 min-w-0 max-md:w-full max-md:flex-nowrap max-md:gap-1.5 md:shrink-0">
                        {data && onVoucher && (
                            <button
                                type="button"
                                onClick={() => onVoucher(data)}
                                data-testid="btn-voucher-ficha"
                                className={BOTON_CABECERA}
                            >
                                Voucher
                            </button>
                        )}
                        {data && (
                            <button
                                type="button"
                                onClick={() => { setPagina(1); setTab('asistencia'); }}
                                data-testid="btn-historial-ficha"
                                className={BOTON_CABECERA}
                            >
                                Historial
                            </button>
                        )}
                        {data && onEditar && (
                            <button
                                type="button"
                                onClick={() => onEditar(data)}
                                data-testid="btn-editar-ficha"
                                className={BOTON_CABECERA}
                            >
                                Editar
                            </button>
                        )}
                        {data && onSolicitarBaja && (!puedeDarDeBaja || puedeDarDeBaja(data)) && (
                            <button
                                type="button"
                                onClick={() => onSolicitarBaja(data)}
                                data-testid="btn-dar-baja-ficha-cabecera"
                                className={BOTON_CABECERA_PELIGRO}
                            >
                                Dar de baja
                            </button>
                        )}
                        {onCerrar && (
                            <button
                                type="button"
                                onClick={onCerrar}
                                aria-label="Cerrar ficha"
                                data-testid="ficha-cerrar"
                                className="max-md:hidden px-3 py-1.5 rounded-lg border border-zinc-600 text-zinc-300 text-lg leading-none hover:bg-zinc-800 hover:text-white"
                            >
                                ×
                            </button>
                        )}
                    </div>
                </div>
            </div>

            {/* Franja "Plan diferido": SÓLO si el alumno debe un plan cargado con
                "Paga después". Va justo bajo la cabecera y antes de las pestañas,
                así se ve apenas se abre la ficha; sin deuda no se dibuja nada. */}
            {deudaDiferida && <FichaAlumnoPlanDiferido deuda={deudaDiferida} />}

            {mensajeCarga && (
                <div className="mx-3 mt-3 rounded-lg border-l-4 border-emerald-500 bg-emerald-500/10 px-3 py-2 text-sm text-emerald-300"
                    data-testid="aviso-plan-cargado">
                    {mensajeCarga}
                </div>
            )}

            {/* Pestañas: en escritorio es la grilla auto-fit de siempre. En CELULAR esta
                fila se OCULTA (`max-md:hidden`): ahí navega el menú de tarjetas del Resumen
                (`TARJETAS_MOVIL`). Las clases `max-md:*` se conservan (con `display:none`
                no se aplican) y el escritorio queda idéntico. */}
            <div className="grid gap-2 px-3 pt-3 border-b border-zinc-800 shrink-0 max-md:hidden max-md:flex-wrap max-md:gap-1.5 max-md:px-3 max-md:pt-2 max-md:pb-2.5" style={{ gridTemplateColumns: 'repeat(auto-fit, minmax(116px, 1fr))' }}>
                {tabsVisibles.map((t) => {
                    // Las pestañas marcadas `soloAdmin` (Promociones) no se pintan
                    // para el coach ni para ningún otro rol. Igual la rama del
                    // contenido vuelve a exigir `esAdmin`.
                    if (t.soloAdmin && !esAdmin) return null;
                    return (
                    <button
                        key={t.key}
                        type="button"
                        onClick={() => { setPagina(1); setTab(t.key); }}
                        className={`px-3 py-2 text-sm font-medium rounded-lg border transition-colors whitespace-nowrap max-md:flex-none max-md:inline-flex max-md:items-center max-md:h-[34px] max-md:px-2.5 max-md:py-0 max-md:text-[13px] ${tab === t.key ? 'border-orange-500 bg-orange-500/10 text-orange-400' : 'border-zinc-700 text-zinc-400 hover:text-zinc-200 hover:border-zinc-500'}`}
                    >
                        {t.label}
                    </button>
                    );
                })}
            </div>

            <div className="p-5 max-md:p-3 overflow-y-auto flex-1 min-h-0" ref={contenidoRef}>
                {/* Celular: arriba de la sección abierta, "Volver" (vuelve al Resumen con
                    el menú de tarjetas) y el nombre de la sección. En escritorio no se
                    pinta: ahí la navegación son las pestañas de arriba. */}
                {tab !== 'resumen' && (
                    <div className="mb-3 flex items-center gap-3 md:hidden" data-testid="ficha-volver-seccion">
                        <button
                            type="button"
                            onClick={() => { setPagina(1); setTab('resumen'); }}
                            data-testid="ficha-volver"
                            className="inline-flex min-h-[44px] shrink-0 items-center gap-1 rounded-lg border border-zinc-600 px-3 text-sm font-medium text-zinc-200 transition-colors hover:bg-zinc-800 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-orange-400"
                        >
                            <ArrowLeft aria-hidden="true" className="h-4 w-4" />
                            Volver
                        </button>
                        <span className="min-w-0 truncate text-sm font-semibold text-zinc-100"
                            data-testid="ficha-seccion-actual">
                            {etiquetaSeccion}
                        </span>
                    </div>
                )}
                {loading ? (
                    <div className="flex justify-center py-10">
                        <div className="animate-spin rounded-full h-8 w-8 border-b-2 border-orange-500" />
                    </div>
                ) : !data ? (
                    <div className="py-6 text-center text-red-400 text-sm">⚠️ {errores.usuario || 'Alumno no encontrado'}</div>
                ) : tab === 'resumen' ? (
                    <div className="space-y-4">
                        {/* Aviso de plan en cola: visible SÓLO si hay una solicitud en
                            `en_cola`. Ocupa todo el ancho también en móvil. */}
                        {planEnCola && (
                            <div
                                className="w-full rounded-lg border border-zinc-700 bg-zinc-800/50 p-4"
                                data-testid="aviso-plan-en-cola"
                            >
                                <div className="flex items-start gap-2">
                                    <Clock aria-hidden="true" className="mt-0.5 h-4 w-4 shrink-0 text-zinc-400" />
                                    <div className="min-w-0">
                                        <p
                                            className="text-sm font-semibold text-zinc-100 break-words"
                                            data-testid="aviso-plan-en-cola-titulo"
                                        >
                                            Plan en cola: {planEnCola.plan_nombre}
                                        </p>
                                        {detalleCola && (
                                            <p
                                                className="mt-1 text-xs text-zinc-400 break-words"
                                                data-testid="aviso-plan-en-cola-detalle"
                                            >
                                                {detalleCola}
                                            </p>
                                        )}
                                    </div>
                                </div>
                            </div>
                        )}

                        {/* Recuadro "Beneficios vigentes": visible SÓLO si hay al menos uno.
                            Lista compacta; cada fila aparece sólo si aplica. */}
                        {filasBeneficios.length > 0 && (
                            <div
                                className="w-full rounded-lg border border-zinc-700 bg-zinc-800/50 p-4"
                                data-testid="beneficios-vigentes"
                            >
                                <p className="text-xs font-bold text-zinc-400 uppercase tracking-wide mb-2">
                                    Beneficios vigentes
                                </p>
                                <ul className="space-y-2">
                                    {filasBeneficios.map((fila) => (
                                        <li
                                            key={fila.clave}
                                            className="text-sm"
                                            data-testid={`beneficio-vigente-${fila.clave}`}
                                        >
                                            <div className="flex flex-wrap items-baseline justify-between gap-x-3 gap-y-0.5">
                                                <span className="text-xs text-zinc-500">{fila.etiqueta}</span>
                                                <span className="text-zinc-200 font-medium">{fila.valor}</span>
                                            </div>
                                            {fila.detalle && (
                                                <p className="text-xs text-zinc-400 break-words">{fila.detalle}</p>
                                            )}
                                        </li>
                                    ))}
                                </ul>
                                <button
                                    type="button"
                                    onClick={() => { setPagina(1); setTab('beneficios'); }}
                                    data-testid="btn-ver-beneficios"
                                    className="mt-3 inline-flex items-center rounded-lg border border-zinc-600 px-3 py-1.5 text-sm font-medium text-zinc-200 hover:bg-zinc-800 hover:border-zinc-500 transition-colors"
                                >
                                    Ver beneficios
                                </button>
                            </div>
                        )}

                        <div className="bg-zinc-800/50 rounded-lg p-4">
                            <p className="text-xs font-bold text-zinc-400 uppercase tracking-wide mb-3">
                                {planesVigentes.length > 1 ? 'Planes activos' : 'Membresía activa'}
                            </p>
                            {errores.suscripcion && <p className="text-sm text-red-400 mb-2">⚠️ {errores.suscripcion}</p>}
                            {planesVigentes.length > 0 ? (
                                <div className="space-y-3">
                                    {planesVigentes.map((sus) => {
                                        const plan = planes.find((p) => p.id === sus.plan_id);
                                        // ¿Esta suscripción es la que debe el plan diferido?
                                        const diferida = esSuscripcionDiferida(marcaDiferida, sus.id);
                                        // Rótulo y color del plan: la MISMA regla de la pestaña
                                        // Planes (`estadoPlanFicha`). Un plan que todavía no parte
                                        // se rotula "En cola" y muestra la fecha en que empieza.
                                        const estadoPlan = estadoPlanFicha(sus, hoyISO, plan);
                                        const enCola = sus.en_cola === true || estadoPlan === 'programado';
                                        const sello = etiquetaEstadoPlanFicha(estadoPlan);
                                        const empiezaEl = enCola ? textoEmpiezaEl(sus) : '';
                                        // "Monto cobrado / Medio / Origen / Cargado por" viajan sólo
                                        // para el staff (`OrigenSuscripcionOut` en `GET /suscripciones`):
                                        // el bloque se pinta cuando el payload los trae.
                                        const conOrigen = tieneDatosOrigen(sus);
                                        return (
                                            <div
                                                key={sus.id}
                                                className="border-b border-zinc-700/60 pb-3 last:border-b-0 last:pb-0"
                                                data-testid={`resumen-plan-${sus.id}`}
                                            >
                                                <div className="flex flex-wrap items-center justify-between gap-2">
                                                    <p className="min-w-0 text-sm font-semibold text-zinc-100 break-words">
                                                        {plan ? plan.nombre : (sus.plan_nombre || `Plan ID ${sus.plan_id}`)}
                                                    </p>
                                                    <span
                                                        className={`shrink-0 rounded-full px-2 py-0.5 text-xs font-medium ${sello.clase}`}
                                                        data-testid={`resumen-plan-estado-${sus.id}`}
                                                    >
                                                        {etiquetaPlanEnFicha(estadoPlan)}
                                                    </span>
                                                </div>
                                                {empiezaEl && (
                                                    <p
                                                        className="mt-0.5 text-xs text-sky-300"
                                                        data-testid={`resumen-plan-empieza-${sus.id}`}
                                                    >
                                                        {empiezaEl}
                                                    </p>
                                                )}
                                                {/* Descuento del plan (desde su Pago): Lista /
                                                    Descuento / Cobrado / origen, o "Sin cobro
                                                    registrado". */}
                                                <LineaDescuento
                                                    descuento={sus.descuento}
                                                    testid={`resumen-plan-descuento-${sus.id}`}
                                                    className="mt-1.5"
                                                />
                                                <div className="mt-2 grid grid-cols-2 gap-3 text-sm">
                                                    <div><p className="text-xs text-zinc-500">Desde</p><p className="text-zinc-200">{fmtFecha(sus.fecha_inicio)}</p></div>
                                                    <div><p className="text-xs text-zinc-500">Hasta</p><p className="text-zinc-200">{fmtFecha(sus.fecha_expiracion)}</p></div>
                                                    <div><p className="text-xs text-zinc-500">Créditos</p><p className="text-zinc-200">{textoCreditosPlan(sus, plan ? Boolean(plan.es_ilimitado) : null)}</p></div>
                                                    {conOrigen && (
                                                        <div>
                                                            <p className="text-xs text-zinc-500">Monto cobrado</p>
                                                            <p className="text-zinc-200" data-testid={`resumen-plan-monto-${sus.id}`}>{textoMontoCobrado(sus)}</p>
                                                        </div>
                                                    )}
                                                    {conOrigen && (
                                                        <div>
                                                            <p className="text-xs text-zinc-500">Medio de pago</p>
                                                            <p className="text-zinc-200" data-testid={`resumen-plan-medio-${sus.id}`}>{textoMedioPago(sus)}</p>
                                                        </div>
                                                    )}
                                                    {conOrigen && (
                                                        <div>
                                                            <p className="text-xs text-zinc-500">Origen</p>
                                                            <p className="text-zinc-200" data-testid={`resumen-plan-origen-${sus.id}`}>{textoOrigen(sus)}</p>
                                                        </div>
                                                    )}
                                                    {conOrigen && (
                                                        <div className="col-span-2" data-testid={`resumen-plan-cargado-por-${sus.id}`}>
                                                            <p className="text-xs text-zinc-500">Cargado por</p>
                                                            <p className="text-zinc-200 break-words">{textoCargadoPor(sus)}</p>
                                                        </div>
                                                    )}
                                                </div>
                                                {/* Plan diferido: naranja a tiempo, rojo vencido (sin
                                                    animación). Sólo en la suscripción que debe ese plan. */}
                                                {diferida && (
                                                    <div
                                                        className={`col-span-2 rounded-lg border-l-4 px-3 py-2 ${marcaDiferida.vencida
                                                            ? 'border-red-500 bg-red-500/10'
                                                            : 'border-orange-500 bg-orange-500/10'}`}
                                                        data-testid={`resumen-plan-diferido-${sus.id}`}
                                                    >
                                                        <p className={`text-xs md:text-[13px] font-semibold ${marcaDiferida.vencida ? 'text-red-300' : 'text-orange-300'}`}>
                                                            {marcaDiferida.resumen}
                                                        </p>
                                                        {marcaDiferida.plazo && (
                                                            <p className="mt-0.5 text-xs text-zinc-400">
                                                                <span
                                                                    className={marcaDiferida.vencida ? 'font-semibold text-red-400' : ''}
                                                                    data-testid={`resumen-plan-diferido-plazo-${sus.id}`}
                                                                >
                                                                    {marcaDiferida.plazo}
                                                                </span>
                                                            </p>
                                                        )}
                                                    </div>
                                                )}
                                            </div>
                                        );
                                    })}
                                </div>
                            ) : (
                                <p className="text-sm text-zinc-400">Sin suscripción activa.</p>
                            )}
                        </div>
                        <div className="bg-zinc-800/50 rounded-lg p-4">
                            <p className="text-xs font-bold text-zinc-400 uppercase tracking-wide mb-2">Código de referido</p>
                            <p className="text-zinc-200 text-lg font-mono">{codigoReferido?.codigo || 'Sin código asignado'}</p>
                        </div>

                        {data.acepta_tyc_en && (
                            <p className="text-xs text-zinc-500 mt-2">
                                Términos y Condiciones aceptados: {new Date(data.acepta_tyc_en).toLocaleDateString('es-CL')}
                                {' '}(v{data.acepta_tyc_version})
                            </p>
                        )}
                        {data.acepta_salud_en && (
                            <p className="text-xs text-zinc-500 mt-1">
                                Declaración de salud aceptada: {new Date(data.acepta_salud_en).toLocaleDateString('es-CL')}
                                {' '}(v{data.acepta_salud_version})
                            </p>
                        )}

                        {/* Bloque de gestión (arquetipo/riesgo): la MISMA info que el box ve
                            en el PanelHistorial, fusionada en el Resumen de esta ficha. */}
                        <SeccionPanel cargando={cargandoPanel} error={errorPanelMsg} onReintentar={reintentarPanel}>
                            <SeccionGestion datos={panel?.datos || {}} />
                        </SeccionPanel>

                        {/* ── CELULAR: menú de SECCIONES en tarjetas ────────────────────
                            Reemplaza a la fila de pestañas en pantallas chicas: cada
                            tarjeta abre la MISMA sección que su pestaña (`setTab`). El
                            detalle sale de datos que la ficha ya tiene cargados (en
                            Membresías, si hay un plan en cola, lo nombra). En escritorio
                            no se pinta: ahí navegan las pestañas de arriba. */}
                        <div className="md:hidden" data-testid="ficha-secciones-movil">
                            <p className="text-xs font-bold uppercase tracking-wide text-zinc-400">
                                Secciones
                            </p>
                            <div className="mt-2 grid grid-cols-2 gap-2">
                                {TARJETAS_MOVIL.map((t) => {
                                    // Promociones es del admin, igual que en las pestañas.
                                    if (t.soloAdmin && !esAdmin) return null;
                                    const { key, label, Icono } = t;
                                    // Membresías: si hay un plan en cola, se nombra acá.
                                    const detalle = (key === 'membresias' && planEnCola?.plan_nombre)
                                        ? `Plan en cola: ${planEnCola.plan_nombre}`
                                        : t.detalle;
                                    return (
                                        <button
                                            key={key}
                                            type="button"
                                            onClick={() => { setPagina(1); setTab(key); }}
                                            aria-label={label}
                                            data-testid={`ficha-tarjeta-${key}`}
                                            className="flex min-h-[44px] flex-col items-start gap-2 rounded-xl border border-zinc-700 bg-zinc-900/60 p-3 text-left transition-colors hover:border-zinc-500 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-orange-400"
                                        >
                                            <Icono aria-hidden="true" className="h-5 w-5 text-orange-400" />
                                            <span className="text-sm font-medium text-zinc-100">
                                                {label}
                                            </span>
                                            <span className="w-full truncate text-xs text-zinc-400">
                                                {detalle}
                                            </span>
                                        </button>
                                    );
                                })}
                            </div>
                        </div>
                    </div>
                ) : tab === 'datos' ? (
                    <div className="grid grid-cols-2 gap-3 text-sm">
                        {[
                            ['RUT', formatearRut(data.rut)],
                            ['Teléfono', data.telefono],
                            ['Fecha de nacimiento', fmtFecha(data.fecha_nacimiento)],
                            ['Género', data.genero],
                            ['Peso', data.peso_kg ? `${data.peso_kg} kg` : null],
                            ['Estatura', data.estatura_cm ? `${data.estatura_cm} cm` : null],
                            ['Fecha de registro', fmtFecha(data.created_at)],
                            ['Rol', data.rol],
                        ].map(([label, valor]) => (
                            <div key={label}>
                                <p className="text-xs text-zinc-500">{label}</p>
                                <p className="text-zinc-200 capitalize">{valor || '—'}</p>
                            </div>
                        ))}
                        {/* Creado por: solo si el backend expone `creado_por_nombre`
                            (personal del box). Sin nombre no hay fila. */}
                        {creadoPorTexto && (
                            <div data-testid="ficha-creado-por">
                                <p className="text-xs text-zinc-500">Creado por</p>
                                <p className="text-zinc-200">{creadoPorTexto}</p>
                            </div>
                        )}
                    </div>

                ) : tab === 'planes' ? (
                    <div className="space-y-3">
                        {errores.suscripciones && <p className="text-sm text-red-400">⚠️ {errores.suscripciones}</p>}
                        {suscripcionesOrdenadas.length === 0 ? (
                            <p className="text-sm text-zinc-400">Sin suscripciones registradas.</p>
                        ) : (
                            suscripcionesOrdenadas.map((s) => {
                                const plan = planes.find((p) => p.id === s.plan_id);
                                // Rótulo de la fila (regla ÚNICA de `utils/fichaAlumno`):
                                // un plan que todavía no parte es "Programado"; "Finalizado"
                                // queda para el vencido o cerrado (fecha pasada o clases
                                // agotadas). Antes un plan futuro salía "Finalizado".
                                const estadoPlan = estadoPlanFicha(s, hoyISO, plan);
                                const etiquetaPlan = etiquetaEstadoPlanFicha(estadoPlan);
                                const parteEl = estadoPlan === 'programado' ? textoParteEl(s) : '';
                                // Un plan CERRADO ya no se edita: el botón no se muestra
                                // (un plan Programado sí se puede editar).
                                const planCerrado = planCerradoFicha(s, hoyISO, plan);
                                // Alta automática de Mercado Pago: el webhook de MP
                                // volvería a escribir esos campos, así que el backend
                                // responde 409 y acá el botón queda deshabilitado.
                                const cobroAutomatico = Boolean(s.mp_preapproval_id);
                                // ¿Esta suscripción es la que debe el plan diferido?
                                const diferida = esSuscripcionDiferida(marcaDiferida, s.id);
                                // Anulada (migración 110): se pinta en gris, con el
                                // nombre tachado y el detalle de la anulación. No se
                                // edita ni se anula de nuevo.
                                const anulada = esSuscripcionAnulada(s);
                                const estadoS = String(s.estado || '').toLowerCase();
                                const motivoAnulado = anulada
                                    ? etiquetaMotivoAnulacion(s.motivo_anulacion, s.motivo_anulacion_texto)
                                    : '';
                                const anuladoPorTexto = anulada && s.anulada_en
                                    ? textoAnuladoPor(s.anulada_por_nombre, fmtFecha(s.anulada_en))
                                    : '';
                                const pagoSeMantiene = anulada
                                    ? textoPagoSeMantiene(montoPagoQueSeMantiene(s, plan))
                                    : '';
                                return (
                                    <div
                                        key={s.id}
                                        className={`flex flex-wrap items-start justify-between gap-3 rounded-lg border bg-zinc-800/40 px-3 py-2.5 ${anulada
                                            ? 'border-zinc-800 opacity-70'
                                            : diferida
                                                ? (marcaDiferida.vencida ? 'border-red-500/60' : 'border-orange-500/50')
                                                : 'border-zinc-800'}`}
                                    >
                                        <div className="min-w-0 flex-1">
                                            <p className={`font-medium truncate ${anulada ? 'text-zinc-500 line-through' : 'text-zinc-200'}`}>
                                                {plan?.nombre || `Plan ID ${s.plan_id}`}
                                            </p>
                                            <p className="text-xs text-zinc-500">{fmtFecha(s.fecha_inicio)} → {fmtFecha(s.fecha_expiracion)}</p>
                                            {/* Plan que todavía no parte: la fecha en que empieza. */}
                                            {parteEl && (
                                                <p
                                                    className="text-xs text-sky-300"
                                                    data-testid={`plan-programado-${s.id}`}
                                                >
                                                    {parteEl}
                                                </p>
                                            )}
                                            {/* Descuento del plan (lista de suscripciones = GET
                                                /suscripciones): Lista / Descuento / Cobrado /
                                                origen, o "Sin cobro registrado". */}
                                            <LineaDescuento
                                                descuento={s.descuento}
                                                testid={`plan-descuento-${s.id}`}
                                                className="mt-1"
                                            />
                                            {/* Plan diferido: fecha de pago y monto por pagar
                                                (mismos textos que la franja y el Resumen). */}
                                            {diferida && (
                                                <p
                                                    className={`mt-1 text-xs ${marcaDiferida.vencida ? 'text-red-300' : 'text-orange-200'}`}
                                                    data-testid={`plan-diferido-detalle-${s.id}`}
                                                >
                                                    {marcaDiferida.estado}
                                                    {marcaDiferida.plazo && (
                                                        <>
                                                            {' · '}
                                                            <span className={marcaDiferida.vencida ? 'font-semibold text-red-400' : 'text-zinc-400'}>
                                                                {marcaDiferida.plazo}
                                                            </span>
                                                        </>
                                                    )}
                                                </p>
                                            )}
                                            {/* Anulada: motivo, quién/cuándo y el pago
                                                que se mantiene (si hay monto). */}
                                            {anulada && (
                                                <div className="mt-1 space-y-0.5" data-testid={`plan-anulado-${s.id}`}>
                                                    {motivoAnulado && (
                                                        <p className="text-xs text-zinc-400" data-testid={`plan-anulado-motivo-${s.id}`}>
                                                            Motivo: {motivoAnulado}
                                                        </p>
                                                    )}
                                                    {anuladoPorTexto && (
                                                        <p className="text-xs text-zinc-400" data-testid={`plan-anulado-por-${s.id}`}>
                                                            {anuladoPorTexto}
                                                        </p>
                                                    )}
                                                    {pagoSeMantiene && (
                                                        <p className="text-xs text-zinc-400" data-testid={`plan-anulado-pago-${s.id}`}>
                                                            {pagoSeMantiene}
                                                        </p>
                                                    )}
                                                </div>
                                            )}
                                        </div>
                                        <div className="flex shrink-0 flex-wrap items-center gap-2">
                                            {diferida && (
                                                <span
                                                    className={`shrink-0 px-2 py-0.5 rounded-full text-xs font-bold ${marcaDiferida.vencida
                                                        ? 'bg-red-500/15 text-red-300'
                                                        : 'bg-orange-500/15 text-orange-300'}`}
                                                    data-testid={`chip-plan-diferido-${s.id}`}
                                                >
                                                    {marcaDiferida.chip}
                                                </span>
                                            )}
                                            {esAdmin && !planCerrado && (
                                                <span
                                                    title={cobroAutomatico ? TEXTO_COBRO_AUTOMATICO : undefined}
                                                    className={cobroAutomatico ? 'cursor-not-allowed' : undefined}
                                                >
                                                    <button
                                                        type="button"
                                                        onClick={() => setSuscripcionAEditar(s)}
                                                        disabled={cobroAutomatico}
                                                        title={cobroAutomatico ? TEXTO_COBRO_AUTOMATICO : undefined}
                                                        data-testid={`btn-editar-suscripcion-${s.id}`}
                                                        className="px-3 py-1 rounded-lg border border-zinc-600 text-xs font-medium text-zinc-200 hover:bg-zinc-800 hover:border-zinc-500 transition-colors disabled:opacity-50 disabled:cursor-not-allowed disabled:hover:bg-transparent"
                                                    >
                                                        Editar
                                                    </button>
                                                </span>
                                            )}
                                            {/* "Anular plan": solo admin, solo un plan
                                                activo y nunca sobre una anulada. Con
                                                cobro automático queda deshabilitado con
                                                el mismo tooltip que Editar. */}
                                            {esAdmin && estadoS === 'activo' && !anulada && (
                                                <span
                                                    title={cobroAutomatico ? TEXTO_COBRO_AUTOMATICO : undefined}
                                                    className={cobroAutomatico ? 'cursor-not-allowed' : undefined}
                                                >
                                                    <button
                                                        type="button"
                                                        onClick={() => setSuscripcionAAnular(s)}
                                                        disabled={cobroAutomatico}
                                                        title={cobroAutomatico ? TEXTO_COBRO_AUTOMATICO : undefined}
                                                        data-testid={`btn-anular-suscripcion-${s.id}`}
                                                        className="px-3 py-1 rounded-lg border border-red-500/60 text-xs font-medium text-red-300 hover:bg-red-500/10 hover:border-red-400 transition-colors disabled:opacity-50 disabled:cursor-not-allowed disabled:hover:bg-transparent"
                                                    >
                                                        Anular plan
                                                    </button>
                                                </span>
                                            )}
                                            <span
                                                className={`shrink-0 px-2 py-0.5 rounded-full text-xs font-bold ${etiquetaPlan.clase}`}
                                                data-testid={`estado-plan-${s.id}`}
                                            >
                                                {etiquetaPlan.texto}
                                            </span>
                                        </div>
                                    </div>
                                );
                            })
                        )}
                    </div>
                ) : tab === 'membresias' ? (
                    <SeccionPanel cargando={cargandoPanel} error={errorPanelMsg} onReintentar={reintentarPanel}>
                        {/* La marca del plan diferido viaja sólo desde la ficha del
                            admin: el alumno (PanelHistorial) ve su deuda en su inicio. */}
                        <SeccionMembresias
                            datos={panel?.datos || {}}
                            onPagina={setPagina}
                            marcaDiferida={marcaDiferida}
                        />
                    </SeccionPanel>
                ) : tab === 'promociones' ? (
                    <div className="space-y-5">
                        {/* Promociones por oferta: pestaña propia del ADMIN (la pestaña
                            ya se oculta a los demás roles; el guard se repite acá por si
                            la clave llegara de otro lado). No usa `usePanelHistorial`. */}
                        {esAdmin && (
                            <OfertasAlumnoSeccion alumnoId={alumnoId} alumnoNombre={nombreAlumno} />
                        )}
                    </div>
                ) : tab === 'asistencia' ? (
                    <SeccionPanel cargando={cargandoPanel} error={errorPanelMsg} onReintentar={reintentarPanel}>
                        <SeccionAsistencia datos={panel?.datos || {}} onPagina={setPagina} />
                    </SeccionPanel>
                ) : tab === 'pagos' ? (
                    <SeccionPanel cargando={cargandoPanel} error={errorPanelMsg} onReintentar={reintentarPanel}>
                        <SeccionPagos datos={panel?.datos || {}} onPagina={setPagina} />
                    </SeccionPanel>
                ) : tab === 'bazar' ? (
                    <SeccionPanel cargando={cargandoPanel} error={errorPanelMsg} onReintentar={reintentarPanel}>
                        <SeccionBazar datos={panel?.datos || {}} onPagina={setPagina} />
                    </SeccionPanel>
                ) : tab === 'rms' ? (
                    <SeccionPanel cargando={cargandoPanel} error={errorPanelMsg} onReintentar={reintentarPanel}>
                        <SeccionRms datos={panel?.datos || {}} onPagina={setPagina} />
                    </SeccionPanel>
                ) : tab === 'beneficios' ? (
                    <div className="space-y-5">
                        <DescuentoConvenioSection
                            key={`${alumnoId}-${data?.descuento_convenio_pct ?? ''}`}
                            alumnoId={alumnoId}
                            pctActual={data?.descuento_convenio_pct ?? null}
                            vigentePct={data?.descuento_convenio_vigente_pct ?? null}
                            vigenteHasta={data?.descuento_convenio_vigente_hasta ?? null}
                            onActualizado={(pct) => setData((prev) => {
                                if (!prev) return prev;
                                // El % vigente sigue al guardado SOLO si hay plan en curso:
                                // la fecha de vigencia la decide el backend y no cambia al
                                // editar el porcentaje.
                                const hayPlanEnCurso = prev.descuento_convenio_vigente_hasta != null;
                                return {
                                    ...prev,
                                    descuento_convenio_pct: pct,
                                    descuento_convenio_vigente_pct:
                                        (pct != null && hayPlanEnCurso) ? pct : null,
                                };
                            })}
                        />
                        <SeccionPanel cargando={cargandoPanel} error={errorPanelMsg} onReintentar={reintentarPanel}>
                            {/* La sección de arriba ya muestra el convenio vigente (y su
                                vigencia): acá no se repite. */}
                            <SeccionBeneficios
                                datos={panel?.datos || {}}
                                onPagina={setPagina}
                                ocultarConvenio
                            />
                        </SeccionPanel>
                    </div>
                ) : tab === 'referidos' ? (
                    <div className="space-y-4">
                        <div className="bg-zinc-800/50 rounded-lg p-4">
                            <p className="text-xs font-bold text-zinc-400 uppercase tracking-wide mb-2">Tu código</p>
                            <p className="text-zinc-200 text-lg font-mono">{codigoReferido?.codigo || 'Sin código asignado'}</p>
                        </div>
                        <div>
                            <p className="text-xs font-bold text-zinc-400 uppercase tracking-wide mb-2">Quién lo usó</p>
                            {errores.referidos && <p className="text-sm text-red-400 mb-2">⚠️ {errores.referidos}</p>}
                            {referidosUsados.length === 0 ? (
                                <p className="text-sm text-zinc-400">Nadie usó su código todavía.</p>
                            ) : (
                                <ul className="space-y-2">
                                    {referidosUsados.map((r) => (
                                        <li key={r.usuario_invitado_id} className="flex items-center justify-between gap-3 rounded-lg border border-zinc-800 bg-zinc-800/40 px-3 py-2.5">
                                            <div className="min-w-0">
                                                <p className="text-zinc-200 font-medium truncate">{r.nombre}</p>
                                                <p className="text-xs text-zinc-500 truncate">{r.correo}</p>
                                            </div>
                                            <span className={`shrink-0 px-2 py-0.5 rounded-full text-xs font-bold ${r.estado === 'convertido' ? 'bg-emerald-500/15 text-emerald-300' : 'bg-amber-500/15 text-amber-300'}`}>
                                                {r.estado === 'convertido' ? 'Convertido' : 'Pendiente'}
                                            </span>
                                        </li>
                                    ))}
                                </ul>
                            )}
                        </div>
                    </div>
                ) : tab === 'cargar' ? (
                    <CargarPlanPanel
                        alumnoId={alumnoId}
                        alumnoNombre={data?.nombre}
                        planes={planes}
                        suscripciones={suscripciones}
                        onExito={onCargarExito}
                        onCancelar={() => setTab('resumen')}
                    />
                ) : (
                    <div className="space-y-4">
                        {/* Resumen de solo lectura: suspensiones propias (origen='alumno') */}
                        <div className="bg-zinc-800/60 border border-zinc-700 rounded-lg shadow-sm p-5">
                            <p className="text-sm font-bold uppercase tracking-wide text-orange-400 mb-3">
                                Suspensiones del alumno (solo lectura)
                            </p>
                            {errores.suspensiones && <p className="text-sm text-red-400 mb-2">⚠️ {errores.suspensiones}</p>}
                            {suspensionesPropias.length === 0 ? (
                                <p className="text-sm text-zinc-400">Sin suspensiones propias.</p>
                            ) : (
                                <ul className="space-y-3">
                                    {suspensionesPropias.map((s) => (
                                        <li key={s.id} className="border border-zinc-700 rounded-lg p-3">
                                            <div className="flex items-center justify-between gap-3 mb-2">
                                                <span className="text-sm font-semibold text-zinc-200">
                                                    {fmtFecha(s.fecha_inicio)} → {fmtFecha(s.fecha_fin)}
                                                </span>
                                                <span className="shrink-0 px-2 py-0.5 rounded-full text-xs font-bold bg-zinc-700 text-zinc-300 capitalize">
                                                    {s.cancelada ? 'Cancelada' : s.estado}
                                                </span>
                                            </div>
                                            <div className="grid grid-cols-2 gap-3 text-sm">
                                                <div>
                                                    <p className="text-xs text-zinc-500">Duración</p>
                                                    <p className="text-zinc-200">{s.dias} día(s)</p>
                                                </div>
                                                <div>
                                                    <p className="text-xs text-zinc-500">Información</p>
                                                    <p className="text-zinc-200">
                                                        {s.cancelada && s.cancelada_en
                                                            ? `El alumno canceló esta suspensión el ${fmtFecha(s.cancelada_en)}`
                                                            : 'Sin novedades'}
                                                    </p>
                                                </div>
                                            </div>
                                        </li>
                                    ))}
                                </ul>
                            )}
                        </div>

                        {/* Panel de salud (crea/cancela el admin) */}
                        <SuspensionSaludPanel usuarioId={alumnoId} />

                        {/* "Dar de baja" vive en la CABECERA de la ficha (botón rojo, junto a
                            Voucher/Historial/Editar): un solo lugar para la acción. La
                            confirmación y la baja REAL las sigue resolviendo Alumnos.jsx
                            (`onSolicitarBaja`) con la misma regla de siempre: ni el propio
                            admin ni otro administrador se dan de baja. */}
                    </div>
                )}
            </div>

            {/* Modal "Editar suscripción" (pestaña Planes): corrección de datos
                de una suscripción ya cargada. Se monta sólo mientras está abierto. */}
            {suscripcionAEditar && (
                <EditarSuscripcionModal
                    suscripcion={suscripcionAEditar}
                    planes={planes}
                    onCerrar={() => setSuscripcionAEditar(null)}
                    onGuardado={onSuscripcionEditada}
                />
            )}

            {/* Modal "Anular plan" (pestaña Planes): anulación definitiva, no
                toca el dinero. Se monta sólo mientras está abierto. */}
            {suscripcionAAnular && (
                <AnularSuscripcionModal
                    suscripcion={suscripcionAAnular}
                    planes={planes}
                    onCerrar={() => setSuscripcionAAnular(null)}
                    onAnulado={onSuscripcionAnulada}
                />
            )}
        </div>
    );
};

export default FichaAlumnoTabs;

