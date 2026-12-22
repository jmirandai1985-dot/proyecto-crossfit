import React, { useEffect, useRef, useState } from 'react';
import { Check } from 'lucide-react';
import Layout from '../../components/Layout';
import { useAuth } from '../../context/AuthContext';
import { fmtFechaChile } from '../../utils/fecha';
// Reglas puras de los planes largos (probadas sin navegador en
// `scripts/test-planes-larga-duracion.mjs`). El ahorro NO se guarda: se recalcula.
import {
    PERIODOS_EXTENDIDOS, clasesPorMesDelPlan,
    creditosDesdeClasesPorMes, mesesDelPlan, periodosExtendidosActivosDeBase,
    periodosExtendidosDisponibles, planesBaseParaExtendidos, resumenPlanExtendido,
} from '../../utils/planes';
import {
    PESTANAS_PLANES, SECCIONES_EXTENDIDOS, TARJETAS_MENSUALES,
    agruparPlanesAdmin, conteosPestanasAdmin,
    filasExtendidosPorBase,
} from '../../utils/planesAdmin';
import { planEsIlimitado } from '../../utils/alumnos';
import {
    useActivarPlanExtendido, useCrearPlanExtendido, useDisciplinas,
    useEditarPrecioPlanExtendido, useEliminarPlan, useGuardarMatriculaConfig,
    useGuardarPlan, useMatriculaConfig, usePlanes, SIN_DATOS,
} from '../../hooks/queries';

// Campos numéricos del modal y su default cuando el valor queda vacío o inválido.
// Mientras se edita se acepta el texto tal cual (incluido `''`): normalizar en el `onChange`
// con `parseInt(valor) || default` reponía el default en el acto y no dejaba escribir un
// número nuevo (en "Duración" saltaba a 30 apenas se borraba el campo).
const CAMPOS_NUMERICOS = { precio_clp: 0, creditos: 0, duracion_dias: 30 };

const aEntero = (valor, porDefecto) => {
    if (valor === '' || valor === null || valor === undefined) return porDefecto;
    const numero = parseInt(valor, 10);
    return Number.isNaN(numero) ? porDefecto : numero;
};

// Copia del formulario con los 3 numéricos ya convertidos a entero (se usa al guardar).
const normalizarNumericos = (datos) => {
    const normalizado = { ...datos };
    Object.keys(CAMPOS_NUMERICOS).forEach((campo) => {
        normalizado[campo] = aEntero(normalizado[campo], CAMPOS_NUMERICOS[campo]);
    });
    return normalizado;
};

/** `$60.000` — mismo formato que las otras pantallas del panel. */
const fmtCLP = (monto) => `$${(Number(monto) || 0).toLocaleString('es-CL')}`;

// ── Grillas con bordes marcados (Mensuales, Extendidos y Otros planes) ──────
// El borde lo pone cada celda (derecho e inferior); la última columna y la
// última fila lo omiten para no duplicar el borde del contenedor.
const CLASE_TABLA = 'w-full min-w-[720px] border-collapse text-sm';
const CLASE_CELDA = 'border-b border-r border-slate-700 px-3.5 py-3 align-top';
const CLASE_CELDA_FINAL = 'border-b border-slate-700 px-3.5 py-3 align-top';
const CLASE_CABECERA = 'border-b border-r border-slate-700 bg-slate-800/60 px-3.5 py-2.5 text-left text-[11px] font-semibold uppercase tracking-wide text-slate-400';
const CLASE_CABECERA_FINAL = 'border-b border-slate-700 bg-slate-800/60 px-3.5 py-2.5 text-left text-[11px] font-semibold uppercase tracking-wide text-slate-400';
const CLASE_TBODY = '[&>tr:last-child>td]:border-b-0';

/** Chevron del acordeón: rota 180° cuando la sección está abierta. */
const ChevronSeccion = ({ abierta }) => (
    <svg
        viewBox="0 0 24 24"
        fill="none"
        stroke="currentColor"
        strokeWidth="2"
        strokeLinecap="round"
        strokeLinejoin="round"
        aria-hidden="true"
        className={`h-4 w-4 shrink-0 text-zinc-400 transition-transform duration-200 ${abierta ? 'rotate-180' : ''}`}
    >
        <path d="M6 9l6 6 6-6" />
    </svg>
);

/**
 * Sección en acordeón, igual en las 3 pestañas. El encabezado es un contenedor
 * con el botón de plegar (barra de color + título + cantidad + chevron) y, al
 * lado, el botón "+ Añadir": hermano del botón de plegar (nunca anidado dentro
 * de otro <button>) y con stopPropagation, así no abre ni cierra la sección.
 */
const SeccionAcordeon = ({
    testId, abierta, onToggle, barColor, textColor, titulo, cantidad, accion, children,
}) => {
    const idBoton = `${testId}-toggle`;
    const idPanel = `${testId}-panel`;
    return (
        <section data-testid={testId}
            className="overflow-hidden rounded-xl border border-zinc-800 bg-zinc-900/40">
            <div className={`flex items-stretch border-l-4 ${barColor} bg-zinc-900/50`}>
                <button
                    type="button"
                    id={idBoton}
                    aria-expanded={abierta}
                    aria-controls={idPanel}
                    onClick={onToggle}
                    className="flex min-w-0 flex-1 items-center justify-between gap-3 px-4 py-3 text-left transition-colors hover:bg-zinc-800/30"
                >
                    <span className={`text-base font-bold ${textColor}`}>
                        {titulo}
                        <span className="ml-2 text-sm font-normal text-zinc-500">({cantidad})</span>
                    </span>
                    <ChevronSeccion abierta={abierta} />
                </button>
                {accion && (
                    <button
                        type="button"
                        data-testid={accion.testId}
                        onClick={(event) => {
                            event.stopPropagation();
                            accion.onClick();
                        }}
                        className="my-2 mr-2 shrink-0 whitespace-nowrap rounded bg-blue-900 px-3 py-1.5 text-xs font-medium text-white hover:bg-blue-800"
                    >
                        {accion.etiqueta}
                    </button>
                )}
            </div>
            <div id={idPanel} role="region" aria-labelledby={idBoton}
                hidden={!abierta} className="border-t border-zinc-800">
                {abierta ? children : null}
            </div>
        </section>
    );
};

/** Punto de color + texto del estado de un plan (Activo / Inactivo). */
const EstadoPlan = ({ activo }) => (
    <span className="inline-flex items-center gap-2">
        <span aria-hidden="true"
            className={`h-2 w-2 shrink-0 rounded-full ${activo ? 'bg-green-500' : 'bg-zinc-500'}`} />
        <span className={activo ? 'text-zinc-200' : 'text-zinc-500'}>
            {activo ? 'Activo' : 'Inactivo'}
        </span>
    </span>
);

/**
 * Grilla de planes de una sección (Mensuales y Otros planes):
 * PLAN | CLASES | PRECIO | DURACIÓN | ESTADO | ACCIONES. La fila de un plan
 * apagado se atenúa y en ACCIONES aparece "Activar".
 */
const GrillaPlanes = ({ planes, subtitulo, testIdFila, onEditar, onEliminar, onActivar }) => (
    <table className={CLASE_TABLA}>
        <thead>
            <tr>
                <th scope="col" className={CLASE_CABECERA}>Plan</th>
                <th scope="col" className={CLASE_CABECERA}>Clases</th>
                <th scope="col" className={CLASE_CABECERA}>Precio</th>
                <th scope="col" className={CLASE_CABECERA}>Duración</th>
                <th scope="col" className={CLASE_CABECERA}>Estado</th>
                <th scope="col" className={CLASE_CABECERA_FINAL}>Acciones</th>
            </tr>
        </thead>
        <tbody className={CLASE_TBODY}>
            {planes.map((p) => {
                const activo = p.activo !== false;
                return (
                    <tr key={p.id} data-testid={testIdFila(p)}
                        className={`${activo ? '' : 'opacity-60 '}transition-colors hover:bg-zinc-800/30`}>
                        <td className={CLASE_CELDA}>
                            <div className="font-semibold text-zinc-100">{p.nombre}</div>
                            <div className="mt-0.5 text-xs text-zinc-500">{subtitulo(p)}</div>
                        </td>
                        <td className={CLASE_CELDA}>
                            {planEsIlimitado(p) ? 'Ilimitado' : (p.creditos || 0)}
                        </td>
                        <td className={CLASE_CELDA}>
                            <span className="font-bold text-zinc-100">{fmtCLP(p.precio_clp)}</span>
                        </td>
                        <td className={CLASE_CELDA}>{p.duracion_dias || 0} días</td>
                        <td className={CLASE_CELDA}><EstadoPlan activo={activo} /></td>
                        <td className={CLASE_CELDA_FINAL}>
                            <div className="flex flex-wrap items-center gap-3">
                                <button type="button" onClick={() => onEditar(p)}
                                    className="text-sm text-blue-400 hover:text-blue-300 hover:underline">
                                    Editar
                                </button>
                                {!activo && (
                                    <button type="button"
                                        data-testid={`btn-activar-plan-${p.id}`}
                                        onClick={() => onActivar(p)}
                                        className="text-sm text-emerald-400 hover:text-emerald-300 hover:underline">
                                        Activar
                                    </button>
                                )}
                                <button type="button" onClick={() => onEliminar(p.id)}
                                    className="text-sm text-red-500 hover:text-red-400 hover:underline">
                                    Eliminar
                                </button>
                            </div>
                        </td>
                    </tr>
                );
            })}
        </tbody>
    </table>
);

/** Mensaje de una sección abierta sin planes. */
const SeccionVacia = () => (
    <div className="px-5 py-6 text-center text-sm text-zinc-500">
        No hay planes en esta sección
    </div>
);


const Planes = () => {
    const { tenant_id } = useAuth();
    // Bloque 3 (parte A): la lista sale de la caché compartida y las mutaciones invalidan
    // `['planes']`, el prefijo que también cubre `planesActivos` (lo que ve el alumno al
    // solicitar plan): guardar acá deja al día las dos pantallas.
    const { data, isPending } = usePlanes();
    const planes = data || SIN_DATOS;
    const guardar = useGuardarPlan();
    const eliminar = useEliminarPlan();
    const { data: disciplinasData } = useDisciplinas();
    const disciplinas = Array.isArray(disciplinasData) ? disciplinasData : [];
    const crearExtendido = useCrearPlanExtendido();
    const editarPrecioExtendido = useEditarPrecioPlanExtendido();
    const activarExtendido = useActivarPlanExtendido();
    // Formulario nuevo de planes extendidos (reemplaza el viejo de "Larga duración").
    const [showFormExtendido, setShowFormExtendido] = useState(false);
    const [formExtendido, setFormExtendido] = useState({
        plan_base_id: '', periodo_meses: 3, precio_clp: '',
    });
    const [editandoPrecio, setEditandoPrecio] = useState(null);
    const [formData, setFormData] = useState({
        nombre: '', precio_clp: 0, creditos: 0, duracion_dias: 30,
        genero: 'masculino', disciplina_id: '', activo: true, es_estudiante: false,
        requiere_certificado_estudiante: false, es_ilimitado: false,
    });
    // "Clases por mes" es una CALCULADORA del formulario: no es una columna. Mientras
    // el admin no la toque (`clasesPorMesTocado` false) se respeta `creditos` tal cual
    // (un plan viejo de 100 créditos en 3 meses no se reescribe a 99 sin querer).
    const [clasesPorMes, setClasesPorMes] = useState('');
    const [clasesPorMesTocado, setClasesPorMesTocado] = useState(false);
    const [editingId, setEditingId] = useState(null);
    const [showForm, setShowForm] = useState(false);
    // Pestaña activa del listado: arranca en Mensuales.
    const [pestanaActiva, setPestanaActiva] = useState('mensuales');
    const tabsRef = useRef([]);
    // Secciones abiertas por pestaña (`{ mensuales: { femenino: true }, ... }`).
    // Vive en memoria (no se persiste): se conserva al cambiar de pestaña
    // dentro de la misma visita y se pierde al recargar. Vacío = todavía no se
    // tocó ninguna sección, así que se abre la PRIMERA que tenga planes.
    const [seccionesAbiertas, setSeccionesAbiertas] = useState({});

    // ── Matrícula del box (panel superior) ──────────────────────────────────
    const { data: configMatricula } = useMatriculaConfig();
    const guardarMatricula = useGuardarMatriculaConfig();
    // `null` = "todavía no lo tocó": manda el valor del servidor. Se DERIVA en el
    // render (sin un efecto que copie estado) y, al guardar, se fija con la
    // respuesta del PUT (que ya trae la config nueva).
    const [matriculaActivaEdit, setMatriculaActivaEdit] = useState(null);
    const [matriculaMontoEdit, setMatriculaMontoEdit] = useState(null);
    // ── Feedback del guardado (3 piezas, cada una con su reloj) ─────────────
    //   · `toastMatricula`  → aviso flotante de éxito, se va solo a los 3 s.
    //   · `errorMatricula`  → error inline (rojo). NO se auto-oculta: si falló,
    //     el admin tiene que poder leer el motivo.
    //   · `guardadoMonto`   → pill "Guardado" DENTRO del input + pulso verde en
    //     el borde, 1,8 s. `guardadoSeq` re-monta el bloque en cada guardado para
    //     que la animación se reinicie si el admin guarda dos veces seguidas (si
    //     sólo se togglea la clase, React la deja puesta y el pulso no vuelve).
    const [toastMatricula, setToastMatricula] = useState(false);
    const [errorMatricula, setErrorMatricula] = useState('');
    const [guardadoMonto, setGuardadoMonto] = useState(false);
    const [guardadoSeq, setGuardadoSeq] = useState(0);
    const toastTimerRef = useRef(null);
    const guardadoTimerRef = useRef(null);
    useEffect(() => () => {
        clearTimeout(toastTimerRef.current);
        clearTimeout(guardadoTimerRef.current);
    }, []);
    const matriculaActiva = matriculaActivaEdit === null
        ? Boolean(configMatricula?.activa) : matriculaActivaEdit;
    const matriculaMonto = matriculaMontoEdit === null
        ? (configMatricula?.monto_clp ?? '') : matriculaMontoEdit;

    const guardarConfigMatricula = async () => {
        // Cada guardado arranca limpio: sin error viejo, sin toast viejo y sin el
        // pulso anterior (los timers se cancelan para no pisar el nuevo estado).
        setErrorMatricula('');
        setToastMatricula(false);
        setGuardadoMonto(false);
        clearTimeout(toastTimerRef.current);
        clearTimeout(guardadoTimerRef.current);
        try {
            const guardada = await guardarMatricula.mutateAsync({
                activa: Boolean(matriculaActiva),
                monto_clp: aEntero(matriculaMonto, 0),
            });
            setMatriculaActivaEdit(Boolean(guardada?.activa));
            setMatriculaMontoEdit(guardada?.monto_clp ?? '');
            // Éxito: toast 3 s + "Guardado" con pulso 1,8 s (el pulso son 2
            // repeticiones de 900 ms; el timer apaga la pill cuando termina).
            setToastMatricula(true);
            setGuardadoSeq((n) => n + 1);
            setGuardadoMonto(true);
            toastTimerRef.current = setTimeout(() => setToastMatricula(false), 3000);
            guardadoTimerRef.current = setTimeout(() => setGuardadoMonto(false), 1800);
        } catch (error) {
            setErrorMatricula(
                error.response?.data?.detail || 'No se pudo guardar la matrícula.');
        }
    };

    const openNew = (tarjeta) => {
        setEditingId(null);
        setFormData({
            nombre: '', precio_clp: 0, creditos: 0, duracion_dias: 30,
            genero: tarjeta.genero || '',
            disciplina_id: '',
            activo: true,
            es_estudiante: Boolean(tarjeta.soloEstudiante),
            // Al dar "Añadir" en una tarjeta de estudiante, el plan nuevo se crea
            // como estudiantil (requiere certificado) de una — consistente con el
            // criterio real de filtrado.
            requiere_certificado_estudiante: Boolean(tarjeta.soloEstudiante),
            es_ilimitado: false,
        });
        setClasesPorMes('');
        setClasesPorMesTocado(false);
        setShowForm(true);
    };

    const openEdit = (p) => {
        // `requiere_certificado_estudiante` es la fuente REAL de "plan de
        // estudiante" (los 6 planes viejos tienen `es_estudiante = False` con el
        // certificado en True). Derivarlo al revés los degradaba al guardar.
        const esEstudiante = p.requiere_certificado_estudiante === true;
        const meses = mesesDelPlan(p.duracion_dias);
        setEditingId(p.id);
        setFormData({
            // `creditos` es la única columna nullable de las tres (NULL = plan sin cupo;
            // la marca de "ilimitado" vive aparte, en `es_ilimitado`).
            nombre: p.nombre, precio_clp: p.precio_clp, creditos: p.creditos ?? '',
            duracion_dias: p.duracion_dias,
            // `''` = plan sin género (sección "Otros planes"); los planes de las
            // 4 tarjetas siempre traen masculino/femenino.
            genero: p.genero || '',
            disciplina_id: p.disciplina_id != null ? String(p.disciplina_id) : '',
            activo: p.activo ?? true,
            es_estudiante: esEstudiante,
            requiere_certificado_estudiante: esEstudiante,
            es_ilimitado: p.es_ilimitado === true,
        });
        setClasesPorMes(
            p.es_ilimitado || p.creditos == null ? '' : String(Math.round(p.creditos / meses)));
        setClasesPorMesTocado(false);
        setShowForm(true);
    };

    // Al perder el foco, un campo vacío o inválido vuelve a su default (30 días / 0 / 0).
    // Mientras tanto el input muestra el texto que escribe el usuario, sin pisarlo.
    const normalizarCampo = (campo) => setFormData(prev => ({
        ...prev,
        [campo]: aEntero(prev[campo], CAMPOS_NUMERICOS[campo]),
    }));

    const handleSubmit = async (e) => {
        e.preventDefault();
        // Un submit con Enter puede llegar antes que el `onBlur` del input: se normalizan los
        // numéricos acá también (campo vacío o inválido -> default de cada uno).
        const formNormalizado = normalizarNumericos(formData);
        setFormData(formNormalizado);
        const esEstudiante = Boolean(formNormalizado.es_estudiante);
        // Total de créditos: si el admin usó la calculadora, manda el producto
        // (clases por mes × meses); si no, el valor tal cual estaba.
        const totalCalculado = creditosDesdeClasesPorMes(
            clasesPorMes, formNormalizado.duracion_dias);
        const creditosFinal = clasesPorMesTocado && totalCalculado !== null
            ? totalCalculado
            : aEntero(formNormalizado.creditos, 0);
        try {
            // Payload EXPLÍCITO (el endpoint valida con `extra="forbid"`): lo que no
            // está en la lista no viaja, y lo que se quiere LIMPIAR viaja en `null`.
            const payload = {
                nombre: formNormalizado.nombre,
                precio_clp: formNormalizado.precio_clp,
                duracion_dias: formNormalizado.duracion_dias,
                creditos: formNormalizado.es_ilimitado ? 0 : creditosFinal,
                es_ilimitado: Boolean(formNormalizado.es_ilimitado),
                // `''` = plan sin género ("Otros planes") -> viaja como null.
                genero: formNormalizado.genero || null,
                disciplina_id: formNormalizado.genero
                    ? null
                    : (formNormalizado.disciplina_id
                        ? Number(formNormalizado.disciplina_id) : null),
                es_estudiante: esEstudiante,
                requiere_certificado_estudiante: esEstudiante,
                activo: Boolean(formNormalizado.activo),
                ...(editingId ? {} : { tenant_id }),
            };
            await guardar.mutateAsync({ id: editingId, payload });
            setShowForm(false);
        } catch (error) {
            alert('Error: ' + (error.response?.data?.detail || error.message));
        }
    };

    const handleDelete = async (id) => {
        if (!window.confirm('¿Eliminar este plan?')) return;
        try {
            await eliminar.mutateAsync(id);
        } catch (e) { alert('Error: ' + (e.response?.data?.detail || e.message)); }
    };

    // Reactivar un plan comercial apagado (fila atenuada de la grilla). Reutiliza
    // el MISMO flujo del modal de edición (`useGuardarPlan` -> PUT /api/v1/planes/{id}),
    // que acepta actualización PARCIAL: viaja solo `activo: true` y el backend no
    // toca el resto de los campos. No hay endpoint nuevo.
    const handleActivarPlan = async (p) => {
        try {
            await guardar.mutateAsync({ id: p.id, payload: { activo: true } });
        } catch (error) {
            alert('Error: ' + (error.response?.data?.detail || error.message));
        }
    };

    // ── Planes EXTENDIDOS: formulario, precio y activar/desactivar ──────────
    const planesBase = planesBaseParaExtendidos(planes);

    const openNewExtendido = () => {
        const primerBase = planesBase[0] || null;
        const disponibles = primerBase
            ? periodosExtendidosDisponibles(planes, primerBase.id) : [];
        setFormExtendido({
            plan_base_id: primerBase ? String(primerBase.id) : '',
            periodo_meses: disponibles[0]?.meses || 3,
            precio_clp: '',
        });
        setShowFormExtendido(true);
    };

    const baseSeleccionada = planes.find(
        (p) => p.id === Number(formExtendido.plan_base_id)) || null;
    const periodosOcupados = periodosExtendidosActivosDeBase(
        planes, baseSeleccionada?.id);
    const periodoExtendidoOcupado = Boolean(baseSeleccionada)
        && periodosOcupados.includes(Number(formExtendido.periodo_meses));
    const resumenExtendido = resumenPlanExtendido({
        base: baseSeleccionada,
        periodoMeses: formExtendido.periodo_meses,
        precioTotal: formExtendido.precio_clp,
    });

    const cambiarBaseExtendido = (valor) => {
        const disponibles = periodosExtendidosDisponibles(planes, valor);
        const actual = Number(formExtendido.periodo_meses);
        const siguiente = disponibles.some((p) => p.meses === actual)
            ? actual
            : (disponibles[0]?.meses || 3);
        setFormExtendido({ ...formExtendido, plan_base_id: valor, periodo_meses: siguiente });
    };

    const handleSubmitExtendido = async (e) => {
        e.preventDefault();
        const precio = aEntero(formExtendido.precio_clp, 0);
        if (!formExtendido.plan_base_id) {
            alert('Elige un plan base.');
            return;
        }
        if (periodoExtendidoOcupado) {
            alert('Ya existe un plan extendido activo para ese plan base y periodo.');
            return;
        }
        if (precio <= 0) {
            alert('El precio total del periodo debe ser mayor a 0.');
            return;
        }
        try {
            await crearExtendido.mutateAsync({
                plan_base_id: Number(formExtendido.plan_base_id),
                periodo_meses: Number(formExtendido.periodo_meses),
                precio_clp: precio,
            });
            setShowFormExtendido(false);
        } catch (error) {
            alert('Error: ' + (error.response?.data?.detail || error.message));
        }
    };

    const handleGuardarPrecioExtendido = async (e) => {
        e.preventDefault();
        if (!editandoPrecio) return;
        const precio = aEntero(editandoPrecio.precio_clp, 0);
        if (precio <= 0) {
            alert('El precio total del periodo debe ser mayor a 0.');
            return;
        }
        try {
            await editarPrecioExtendido.mutateAsync({
                id: editandoPrecio.id, precio_clp: precio,
            });
            setEditandoPrecio(null);
        } catch (error) {
            alert('Error: ' + (error.response?.data?.detail || error.message));
        }
    };

    const handleToggleExtendido = async (p) => {
        try {
            await activarExtendido.mutateAsync({ id: p.id, activo: p.activo === false });
        } catch (error) {
            alert('Error: ' + (error.response?.data?.detail || error.message));
        }
    };

    // Reglas puras en `utils/planesAdmin.js`: cada plan comercial cae en UNA de
    // las 3 pestañas visibles (mensuales / extendidos / otros), sin duplicados
    // ni ausencias. Los internos (es_comercial false), Prueba y periodos sin
    // base no los devuelve el agrupador: no se muestran en esta pantalla.
    const planesPorPestana = agruparPlanesAdmin(planes);
    const conteosPestanas = conteosPestanasAdmin(planesPorPestana);
    const planesOtros = planesPorPestana.otros;
    const nombreDisciplina = (p) => {
        if (p.disciplina_id == null) return 'Sin disciplina';
        const disciplina = disciplinas.find(
            (d) => Number(d.id) === Number(p.disciplina_id));
        return disciplina?.nombre || `Disciplina #${p.disciplina_id}`;
    };
    // Género en texto chico bajo el nombre del plan (secciones de Mensuales).
    const etiquetaGenero = (p) => {
        const genero = String(p.genero || '').trim().toLowerCase();
        if (genero === 'femenino') return 'Femenino';
        if (genero === 'masculino') return 'Masculino';
        return 'Sin género';
    };

    // Cantidad de planes por sección de cada pestaña: define cuál arranca
    // abierta (la PRIMERA que tenga planes) cuando el admin no tocó nada aún.
    const conteosSecciones = {
        mensuales: TARJETAS_MENSUALES.map((tarjeta) => ({
            id: tarjeta.key,
            cantidad: (planesPorPestana.mensuales[tarjeta.key] || []).length,
        })),
        extendidos: SECCIONES_EXTENDIDOS.map((seccion) => ({
            id: seccion.id,
            cantidad: (planesPorPestana.extendidos[seccion.id] || []).length,
        })),
        otros: [{ id: 'otros', cantidad: planesOtros.length }],
    };

    const seccionAbierta = (pestanaId, seccionId) => {
        const guardado = seccionesAbiertas[pestanaId]?.[seccionId];
        if (typeof guardado === 'boolean') return guardado;
        const secciones = conteosSecciones[pestanaId] || [];
        const primeraConPlanes = secciones.find((seccion) => seccion.cantidad > 0);
        return Boolean(primeraConPlanes) && primeraConPlanes.id === seccionId;
    };

    const alternarSeccion = (pestanaId, seccionId) => {
        setSeccionesAbiertas((previo) => {
            const actuales = previo[pestanaId] || {};
            const guardado = actuales[seccionId];
            const secciones = conteosSecciones[pestanaId] || [];
            const abierta = typeof guardado === 'boolean'
                ? guardado
                : secciones.find((seccion) => seccion.cantidad > 0)?.id === seccionId;
            return { ...previo, [pestanaId]: { ...actuales, [seccionId]: !abierta } };
        });
    };

    // Navegación de teclado entre pestañas (patrón ARIA de tabs: flechas, Home, End).
    const handleTabKeyDown = (event, index) => {
        let siguiente = null;
        const cantidad = PESTANAS_PLANES.length;
        if (event.key === 'ArrowRight') siguiente = (index + 1) % cantidad;
        else if (event.key === 'ArrowLeft') siguiente = (index - 1 + cantidad) % cantidad;
        else if (event.key === 'Home') siguiente = 0;
        else if (event.key === 'End') siguiente = cantidad - 1;
        if (siguiente === null) return;
        event.preventDefault();
        setPestanaActiva(PESTANAS_PLANES[siguiente].id);
        tabsRef.current[siguiente]?.focus();
    };

    // Vista previa del formulario (misma aritmética que se guarda).
    const duracionFormulario = aEntero(formData.duracion_dias, 30);
    const mesesFormulario = mesesDelPlan(duracionFormulario);
    const totalDesdeClases = creditosDesdeClasesPorMes(clasesPorMes, duracionFormulario);
    const totalCreditosMostrado = clasesPorMesTocado && totalDesdeClases !== null
        ? totalDesdeClases
        : aEntero(formData.creditos, 0);

    if (isPending) {
        return (<Layout><div className="flex items-center justify-center h-96"><div className="animate-spin rounded-full h-12 w-12 border-b-2 border-blue-900"></div></div></Layout>);
    }

    return (
        <Layout>
            {/* Animaciones del feedback de matrícula. Van locales (no hay keyframes
                globales en el proyecto) y respetan `prefers-reduced-motion`. */}
            <style>{`
                @keyframes matricula-toast-in {
                    from { opacity: 0; transform: translateY(-16px); }
                    to   { opacity: 1; transform: translateY(0); }
                }
                .matricula-toast { animation: matricula-toast-in 350ms cubic-bezier(.16, 1, .3, 1) both; }

                @keyframes matricula-guardado-pulso {
                    0%   { box-shadow: 0 0 0 0 rgba(16, 185, 129, .55); }
                    60%  { box-shadow: 0 0 0 5px rgba(16, 185, 129, .16); }
                    100% { box-shadow: 0 0 0 0 rgba(16, 185, 129, 0); }
                }
                /* 2 repeticiones × 900 ms = 1,8 s */
                .matricula-guardado-pulso { animation: matricula-guardado-pulso 900ms ease-out 2; }

                @keyframes matricula-guardado-fade {
                    0%   { opacity: 0; transform: translateY(2px); }
                    12%  { opacity: 1; transform: translateY(0); }
                    75%  { opacity: 1; }
                    100% { opacity: 0; }
                }
                .matricula-guardado-fade { animation: matricula-guardado-fade 1800ms ease-out both; }

                @media (prefers-reduced-motion: reduce) {
                    .matricula-toast,
                    .matricula-guardado-pulso,
                    .matricula-guardado-fade { animation: none !important; }
                }
            `}</style>
            <div className="space-y-6">
                <div className="flex items-center justify-between">
                    <div><h1 className="text-3xl font-bold text-zinc-100">Planes</h1><p className="text-zinc-400 mt-1">Administra los planes de suscripción</p></div>
                    <button onClick={() => openNew(TARJETAS_MENSUALES[0])} className="px-4 py-2 bg-orange-500 text-white rounded-lg hover:bg-orange-600 font-medium text-sm">+ Nuevo Plan</button>
                </div>

                {/* ── PARTE SUPERIOR: matrícula configurable (un valor por box) ── */}
                <div className="rounded-lg border border-zinc-800 bg-zinc-900/40 p-5"
                    data-testid="panel-matricula">
                    <div className="flex flex-wrap items-start justify-between gap-4">
                        <div>
                            <h2 className="text-base font-bold text-zinc-100">Matrícula</h2>
                            <p className="text-sm text-zinc-400 mt-1">
                                Cobro único para el <strong className="text-zinc-300">alumno nuevo</strong>
                                {' '}(sin membresía pagada previa). Se suma al plan al momento de pagar.
                            </p>
                        </div>
                        <button
                            type="button"
                            onClick={() => setMatriculaActivaEdit(!matriculaActiva)}
                            data-testid="toggle-matricula"
                            className={`px-4 py-2 rounded-lg text-sm font-bold transition-colors ${matriculaActiva
                                ? 'bg-emerald-600 text-white hover:bg-emerald-500'
                                : 'border border-zinc-700 text-zinc-300 hover:bg-zinc-800'}`}>
                            {matriculaActiva ? 'Activa' : 'Inactiva'}
                        </button>
                    </div>
                    <div className="mt-4 flex flex-wrap items-end gap-4">
                        <div>
                            <label htmlFor="matricula-monto"
                                className="block text-xs text-zinc-500 mb-1">Monto ($)</label>
                            {/* `key={guardadoSeq}` re-monta en cada guardado para que el pulso
                                verde vuelva a correr aunque se guarde dos veces seguidas. */}
                            <div key={guardadoSeq} className="relative w-44">
                                <input id="matricula-monto" type="number" min="0"
                                    value={matriculaMonto}
                                    onChange={(e) => setMatriculaMontoEdit(e.target.value)}
                                    data-testid="monto-matricula"
                                    className={`w-44 rounded-lg border border-zinc-700 bg-zinc-950 py-2 pl-3 text-sm text-zinc-100 ${guardadoMonto
                                        ? 'pr-[5.75rem] matricula-guardado-pulso'
                                        : 'pr-3'}`} />
                                {guardadoMonto && (
                                    <span
                                        data-testid="guardado-matricula"
                                        aria-live="polite"
                                        className="matricula-guardado-fade pointer-events-none absolute inset-y-0 right-2.5 flex items-center gap-1 text-[11px] font-semibold text-emerald-400">
                                        <Check size={14} strokeWidth={3} aria-hidden="true" />
                                        Guardado
                                    </span>
                                )}
                            </div>
                        </div>
                        {configMatricula?.activada_en && (
                            matriculaActiva ? (
                                <span
                                    data-testid="badge-matricula"
                                    className="inline-flex items-center gap-2 rounded-full border border-[#A7F3D0] bg-[#ECFDF5] px-3 py-1 text-xs font-semibold text-[#047857]">
                                    <span aria-hidden="true"
                                        className="h-2 w-2 shrink-0 rounded-full bg-emerald-500" />
                                    Activa desde el {fmtFechaChile(configMatricula.activada_en)}
                                </span>
                            ) : (
                                <span
                                    data-testid="badge-matricula"
                                    className="inline-flex items-center rounded-full border border-zinc-700 bg-zinc-800/60 px-3 py-1 text-xs font-semibold text-zinc-300">
                                    Última activación: {fmtFechaChile(configMatricula.activada_en)}
                                </span>
                            )
                        )}
                        <p className="text-sm text-zinc-400" data-testid="contador-matricula">
                            <strong className="text-zinc-200">
                                {configMatricula?.alumnos_cobrados ?? 0}
                            </strong>
                            {' '}alumnos nuevos cobrados hasta hoy
                        </p>
                        <button type="button" onClick={guardarConfigMatricula}
                            disabled={guardarMatricula.isPending}
                            data-testid="guardar-matricula"
                            className="px-4 py-2 bg-orange-500 text-white rounded-lg hover:bg-orange-600 font-medium text-sm disabled:opacity-50">
                            {guardarMatricula.isPending ? 'Guardando...' : 'Guardar matrícula'}
                        </button>
                    </div>
                    {errorMatricula && (
                        <p role="alert" data-testid="mensaje-matricula"
                            className="mt-3 text-sm font-medium text-red-400">
                            {errorMatricula}
                        </p>
                    )}
                    {/* Toast flotante de éxito: fixed arriba a la derecha, entra con
                        slide-down + fade (350 ms) y se va solo a los 3 s. Es el
                        reemplazo del texto plano "Matrícula guardada.": el error
                        sigue siendo inline (arriba), para que se pueda leer. */}
                    {toastMatricula && (
                        <div role="status" aria-live="polite" data-testid="toast-matricula"
                            className="matricula-toast fixed right-4 top-4 z-[80] flex w-[min(92vw,22rem)] items-start gap-3 rounded-xl border border-emerald-500/25 bg-[#0F172A] p-4 shadow-2xl sm:right-6 sm:top-6">
                            <span aria-hidden="true"
                                className="mt-0.5 flex h-9 w-9 shrink-0 items-center justify-center rounded-full bg-emerald-500 text-white">
                                <Check size={20} strokeWidth={3} />
                            </span>
                            <div className="min-w-0">
                                <p className="text-sm font-bold text-white">Matrícula guardada</p>
                                <p className="mt-0.5 text-xs text-zinc-300">
                                    Los cambios se aplicaron correctamente
                                </p>
                            </div>
                        </div>
                    )}
                </div>

                {/* ── BARRA DE PESTAÑAS (reemplaza los acordeones) ── */}
                <div role="tablist" aria-label="Categorías de planes"
                    data-testid="pestanas-planes"
                    className="flex flex-wrap gap-2">
                    {PESTANAS_PLANES.map((pestana, index) => {
                        const activa = pestanaActiva === pestana.id;
                        return (
                            <button
                                key={pestana.id}
                                ref={(el) => { tabsRef.current[index] = el; }}
                                type="button"
                                role="tab"
                                id={`tab-planes-${pestana.id}`}
                                aria-selected={activa}
                                aria-controls={`panel-planes-${pestana.id}`}
                                tabIndex={activa ? 0 : -1}
                                data-testid={`pestana-planes-${pestana.id}`}
                                onClick={() => setPestanaActiva(pestana.id)}
                                onKeyDown={(event) => handleTabKeyDown(event, index)}
                                className={`rounded-lg px-4 py-2 text-sm font-semibold transition-colors ${activa
                                    ? 'bg-[#c2410c] text-white'
                                    : 'bg-[#18181b] text-zinc-200 hover:bg-zinc-800'}`}
                            >
                                {pestana.etiqueta}
                                <span className="ml-1.5 opacity-80">({conteosPestanas[pestana.id]})</span>
                            </button>
                        );
                    })}
                </div>

                <div className="space-y-3">
                    {pestanaActiva === 'mensuales' && (
                        <div role="tabpanel" id="panel-planes-mensuales"
                            aria-labelledby="tab-planes-mensuales"
                            data-testid="panel-planes-mensuales"
                            className="space-y-3">
                            {TARJETAS_MENSUALES.map((tarjeta) => {
                                const planesTarjeta = planesPorPestana.mensuales[tarjeta.key] || [];
                                return (
                                    <SeccionAcordeon
                                        key={tarjeta.key}
                                        testId={`seccion-mensual-${tarjeta.key}`}
                                        abierta={seccionAbierta('mensuales', tarjeta.key)}
                                        onToggle={() => alternarSeccion('mensuales', tarjeta.key)}
                                        barColor={tarjeta.barColor}
                                        textColor={tarjeta.textColor}
                                        titulo={tarjeta.label}
                                        cantidad={planesTarjeta.length}
                                        accion={{
                                            testId: `btn-anadir-mensual-${tarjeta.key}`,
                                            etiqueta: '+ Añadir',
                                            onClick: () => openNew(tarjeta),
                                        }}
                                    >
                                        {planesTarjeta.length === 0 ? (
                                            <SeccionVacia />
                                        ) : (
                                            <div className="p-3">
                                                <div className="overflow-hidden rounded-lg border border-slate-700">
                                                    <div className="overflow-x-auto">
                                                        <GrillaPlanes
                                                            planes={planesTarjeta}
                                                            subtitulo={etiquetaGenero}
                                                            testIdFila={(p) => `fila-plan-mensual-${p.id}`}
                                                            onEditar={openEdit}
                                                            onEliminar={handleDelete}
                                                            onActivar={handleActivarPlan}
                                                        />
                                                    </div>
                                                </div>
                                            </div>
                                        )}
                                    </SeccionAcordeon>
                                );
                            })}
                        </div>
                    )}

                    {pestanaActiva === 'extendidos' && (
                        <div role="tabpanel" id="panel-planes-extendidos"
                            aria-labelledby="tab-planes-extendidos"
                            data-testid="seccion-planes-extendidos"
                            className="space-y-4">
                            <div className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-zinc-800 bg-zinc-900/40 px-4 py-3">
                                <div>
                                    <h2 className="text-base font-bold text-zinc-100">Planes extendidos</h2>
                                    <p className="text-sm text-zinc-400">Trimestral, semestral y anual por plan base.</p>
                                </div>
                                <button
                                    type="button"
                                    data-testid="btn-crear-planes-extendidos"
                                    onClick={openNewExtendido}
                                    className="px-3 py-1.5 bg-orange-500 text-white rounded hover:bg-orange-600 text-xs font-medium whitespace-nowrap"
                                >Crear planes extendidos</button>
                            </div>
                            {SECCIONES_EXTENDIDOS.map((seccion) => {
                                const extendidosSeccion = planesPorPestana.extendidos[seccion.id] || [];
                                const filas = filasExtendidosPorBase(extendidosSeccion, planes);
                                return (
                                    <SeccionAcordeon
                                        key={seccion.id}
                                        testId={`seccion-extendidos-${seccion.id}`}
                                        abierta={seccionAbierta('extendidos', seccion.id)}
                                        onToggle={() => alternarSeccion('extendidos', seccion.id)}
                                        barColor={seccion.barColor}
                                        textColor={seccion.textColor}
                                        titulo={seccion.label}
                                        cantidad={extendidosSeccion.length}
                                        accion={{
                                            testId: `btn-anadir-extendido-${seccion.id}`,
                                            etiqueta: '+ Añadir',
                                            onClick: openNewExtendido,
                                        }}
                                    >
                                        {filas.length === 0 ? (
                                            <SeccionVacia />
                                        ) : (
                                            <div className="p-3">
                                                <div className="overflow-hidden rounded-lg border border-slate-700">
                                                    <div className="overflow-x-auto">
                                                        <table className={CLASE_TABLA}>
                                                            <thead data-testid={`encabezado-extendidos-${seccion.id}`}>
                                                                <tr>
                                                                    <th scope="col" className={CLASE_CABECERA}>Plan base</th>
                                                                    {PERIODOS_EXTENDIDOS.map((periodo, indice) => (
                                                                        <th key={periodo.meses} scope="col"
                                                                            className={indice === PERIODOS_EXTENDIDOS.length - 1
                                                                                ? CLASE_CABECERA_FINAL : CLASE_CABECERA}>
                                                                            {periodo.meses} meses
                                                                        </th>
                                                                    ))}
                                                                </tr>
                                                            </thead>
                                                            <tbody className={CLASE_TBODY}>
                                                                {filas.map((fila) => (
                                                                    <tr key={fila.clave}
                                                                        data-testid={`fila-extendido-base-${fila.clave}`}
                                                                        className="transition-colors hover:bg-zinc-800/30">
                                                                        <td className={CLASE_CELDA}>
                                                                            <div className="font-semibold text-zinc-100 break-words">{fila.nombre}</div>
                                                                            {fila.base && (
                                                                                <div className="mt-0.5 text-xs text-zinc-500">
                                                                                    {fmtCLP(fila.base.precio_clp)} · {planEsIlimitado(fila.base) ? 'Ilimitado' : `${clasesPorMesDelPlan(fila.base)} clases por mes`}
                                                                                </div>
                                                                            )}
                                                                            {fila.otrosPeriodos.length > 0 && (
                                                                                <div className="mt-1 text-xs text-zinc-400">
                                                                                    Otros periodos: {fila.otrosPeriodos.map((p) => p.nombre).join(', ')}
                                                                                </div>
                                                                            )}
                                                                        </td>
                                                                {PERIODOS_EXTENDIDOS.map((periodo, indice) => {
                                                                    const planesPeriodo = fila.periodos[periodo.meses] || [];
                                                                    const esUltimaColumna = indice === PERIODOS_EXTENDIDOS.length - 1;
                                                                    return (
                                                                        <td key={periodo.meses}
                                                                            data-testid={`celda-extendido-${fila.clave}-${periodo.meses}`}
                                                                            className={esUltimaColumna ? CLASE_CELDA_FINAL : CLASE_CELDA}>
                                                                            {planesPeriodo.length === 0 ? (
                                                                                <span className="text-zinc-500">-</span>
                                                                            ) : (
                                                                                <div className="flex flex-col gap-3">
                                                                                    {planesPeriodo.map((p) => (
                                                                                        <div key={p.id}
                                                                                            data-testid={`fila-plan-extendido-${p.id}`}
                                                                                            className="flex flex-col gap-1">
                                                                                            <div className="flex items-center gap-2 flex-wrap">
                                                                                                <span className="text-base font-bold text-zinc-100">{fmtCLP(p.precio_clp)}</span>
                                                                                                {p.activo === false && (
                                                                                                    <span
                                                                                                        data-testid={`badge-sin-publicar-${p.id}`}
                                                                                                        className="bg-zinc-700 text-zinc-300 uppercase text-[10px] font-semibold tracking-wide px-1.5 py-0.5 rounded">
                                                                                                        Sin publicar
                                                                                                    </span>
                                                                                                )}
                                                                                            </div>
                                                                                            <div className="text-xs text-zinc-500">
                                                                                                {planEsIlimitado(p) ? 'Ilimitado' : `${clasesPorMesDelPlan(p)} clases por mes`}
                                                                                            </div>
                                                                                            <div className="flex flex-wrap items-center gap-2 pt-0.5">
                                                                                                <button type="button"
                                                                                                    data-testid={`btn-editar-precio-${p.id}`}
                                                                                                    onClick={() => setEditandoPrecio({
                                                                                                        id: p.id, nombre: p.nombre,
                                                                                                        precio_clp: String(p.precio_clp ?? ''),
                                                                                                    })}
                                                                                                    className="text-blue-400 hover:text-blue-300 hover:underline text-xs">
                                                                                                    Editar precios
                                                                                                </button>
                                                                                                <button type="button"
                                                                                                    data-testid={`btn-toggle-extendido-${p.id}`}
                                                                                                    onClick={() => handleToggleExtendido(p)}
                                                                                                    className={`${p.activo !== false ? 'text-red-400 hover:text-red-300' : 'text-emerald-400 hover:text-emerald-300'} hover:underline text-xs`}>
                                                                                                    {p.activo !== false ? 'Desactivar' : 'Activar'}
                                                                                                </button>
                                                                                            </div>
                                                                                        </div>
                                                                                    ))}
                                                                                </div>
                                                                            )}
                                                                        </td>
                                                                    );
                                                                })}
                                                                    </tr>
                                                                ))}
                                                            </tbody>
                                                        </table>
                                                    </div>
                                                </div>
                                            </div>
                                        )}
                                    </SeccionAcordeon>
                                );
                            })}
                        </div>
                    )}
                    {pestanaActiva === 'otros' && (
                        <div role="tabpanel" id="panel-planes-otros"
                            aria-labelledby="tab-planes-otros"
                            data-testid="panel-planes-otros"
                            className="space-y-3">
                            <SeccionAcordeon
                                testId="seccion-otros-planes"
                                abierta={seccionAbierta('otros', 'otros')}
                                onToggle={() => alternarSeccion('otros', 'otros')}
                                barColor="border-l-emerald-500"
                                textColor="text-emerald-400"
                                titulo="Otros planes"
                                cantidad={planesOtros.length}
                                accion={{
                                    testId: 'btn-crear-otro-plan',
                                    etiqueta: '+ Añadir',
                                    onClick: () => openNew({ key: 'otros', genero: null, soloEstudiante: false }),
                                }}
                            >
                                {planesOtros.length === 0 ? (
                                    <SeccionVacia />
                                ) : (
                                    <div className="p-3">
                                        <div className="overflow-hidden rounded-lg border border-slate-700">
                                            <div className="overflow-x-auto">
                                                <GrillaPlanes
                                                    planes={planesOtros}
                                                    subtitulo={nombreDisciplina}
                                                    testIdFila={(p) => `fila-otro-plan-${p.id}`}
                                                    onEditar={openEdit}
                                                    onEliminar={handleDelete}
                                                    onActivar={handleActivarPlan}
                                                />
                                            </div>
                                        </div>
                                    </div>
                                )}
                            </SeccionAcordeon>
                        </div>
                    )}
                </div>

                {showForm && (
                    <div className="fixed inset-0 bg-black bg-opacity-50 flex items-center justify-center z-50">
                        <div className="bg-zinc-900 rounded-lg p-6 w-full max-w-md">
                            <h2 className="text-xl font-bold mb-4">{editingId ? 'Editar Plan' : 'Nuevo Plan'}</h2>
                            <form onSubmit={handleSubmit} className="space-y-4">
                                <div><label className="block text-sm font-medium text-zinc-300 mb-1">Nombre</label>
                                    <input type="text" value={formData.nombre} onChange={e => setFormData({ ...formData, nombre: e.target.value })} required className="w-full border rounded px-3 py-2" /></div>
                                <div><label className="block text-sm font-medium text-zinc-300 mb-1">Precio ($)</label>
                                    <input type="number" value={formData.precio_clp} onChange={e => setFormData({ ...formData, precio_clp: e.target.value })} onBlur={() => normalizarCampo('precio_clp')} className="w-full border rounded px-3 py-2" /></div>
                                {/* Ilimitado / Limitado: antes `es_ilimitado` NO se podía
                                    editar desde este modal (el PUT ya lo aceptaba). */}
                                <div>
                                    <label className="block text-sm font-medium text-zinc-300 mb-1">Clases</label>
                                    <div className="flex gap-2">
                                        <button type="button"
                                            data-testid="plan-limitado"
                                            onClick={() => setFormData({ ...formData, es_ilimitado: false })}
                                            className={`flex-1 px-3 py-2 rounded text-sm font-medium border transition-colors ${formData.es_ilimitado
                                                ? 'border-zinc-700 text-zinc-300 hover:bg-zinc-800'
                                                : 'border-orange-500 bg-orange-500/15 text-orange-300'}`}>
                                            Limitado
                                        </button>
                                        <button type="button"
                                            data-testid="plan-ilimitado"
                                            onClick={() => setFormData({ ...formData, es_ilimitado: true })}
                                            className={`flex-1 px-3 py-2 rounded text-sm font-medium border transition-colors ${formData.es_ilimitado
                                                ? 'border-orange-500 bg-orange-500/15 text-orange-300'
                                                : 'border-zinc-700 text-zinc-300 hover:bg-zinc-800'}`}>
                                            Ilimitado
                                        </button>
                                    </div>
                                </div>
                                {!formData.es_ilimitado && (
                                    <div>
                                        <label className="block text-sm font-medium text-zinc-300 mb-1">
                                            Clases por mes
                                        </label>
                                        <input type="number" min="0" value={clasesPorMes}
                                            data-testid="plan-clases-por-mes"
                                            onChange={(e) => {
                                                setClasesPorMes(e.target.value);
                                                setClasesPorMesTocado(true);
                                            }}
                                            className="w-full border rounded px-3 py-2" />
                                        <p className="text-xs text-zinc-500 mt-1"
                                            data-testid="plan-total-creditos">
                                            = {totalCreditosMostrado} créditos totales para los
                                            {' '}{duracionFormulario} días del plan
                                            {' '}({mesesFormulario} {mesesFormulario === 1 ? 'mes' : 'meses'})
                                        </p>
                                    </div>
                                )}
                                <div><label className="block text-sm font-medium text-zinc-300 mb-1">Duración (días)</label>
                                    <input type="number" value={formData.duracion_dias} onChange={e => setFormData({ ...formData, duracion_dias: e.target.value })} onBlur={() => normalizarCampo('duracion_dias')} className="w-full border rounded px-3 py-2" /></div>
                                {formData.genero ? (
                                    <div><label className="block text-sm font-medium text-zinc-300 mb-1">Género</label>
                                        <select value={formData.genero} onChange={e => setFormData({ ...formData, genero: e.target.value })} className="w-full border rounded px-3 py-2">
                                            <option value="masculino">Masculino</option><option value="femenino">Femenino</option>
                                        </select></div>
                                ) : (
                                    <div>
                                        <label htmlFor="plan-disciplina" className="block text-sm font-medium text-zinc-300 mb-1">Disciplina (opcional)</label>
                                        <select
                                            id="plan-disciplina"
                                            data-testid="plan-disciplina"
                                            value={formData.disciplina_id}
                                            onChange={e => setFormData({ ...formData, disciplina_id: e.target.value })}
                                            className="w-full border border-zinc-700 bg-zinc-950 text-zinc-100 rounded px-3 py-2"
                                        >
                                            <option value="">Sin restricción de disciplina</option>
                                            {disciplinas.filter(d => d.activo !== false).map(d => (
                                                <option key={d.id} value={d.id}>{d.nombre}</option>
                                            ))}
                                        </select>
                                        <p className="mt-1 text-xs text-zinc-500">
                                            Si eliges una disciplina, este plan solo permite reservar clases de esa disciplina.
                                        </p>
                                    </div>
                                )}
                                {formData.es_estudiante && (
                                    <>
                                        <div className="flex items-center gap-2 mt-2">
                                            <span className="inline-block px-2 py-0.5 bg-blue-500/20 text-blue-300 rounded text-xs font-medium">Creando/Editando plan estudiante</span>
                                        </div>
                                        <div className="flex items-center gap-2">
                                            <input type="checkbox" checked={!!formData.es_estudiante} disabled readOnly
                                                className="w-4 h-4 text-orange-500 rounded opacity-70" id="req_cert" />
                                            <label htmlFor="req_cert" className="text-sm text-zinc-400">Requiere certificado de estudiante (automático: lo define "es plan de estudiante")</label>
                                        </div>
                                    </>
                                )}
                                <div className="flex items-center gap-2">
                                    <input type="checkbox" checked={formData.activo} onChange={e => setFormData({ ...formData, activo: e.target.checked })} id="activo" />
                                    <label htmlFor="activo" className="text-sm text-zinc-300">Activo</label>
                                </div>
                                <div className="flex gap-3 justify-end pt-2">
                                    <button type="button" onClick={() => setShowForm(false)} className="px-4 py-2 text-zinc-400 hover:bg-zinc-800 rounded">Cancelar</button>
                                    <button type="submit" className="px-4 py-2 bg-blue-900 text-white rounded hover:bg-blue-800">{editingId ? 'Guardar' : 'Crear'}</button>
                                </div>
                            </form>
                        </div>
                    </div>
                )}

                {showFormExtendido && (
                    <div className="fixed inset-0 bg-black bg-opacity-50 flex items-center justify-center z-50 p-4">
                        <div className="bg-zinc-900 rounded-lg p-5 sm:p-6 w-full max-w-md max-h-[90vh] overflow-y-auto border border-zinc-700">
                            <h2 className="text-xl font-bold mb-4 text-zinc-100">Crear planes extendidos</h2>
                            <form onSubmit={handleSubmitExtendido} className="space-y-4" data-testid="form-plan-extendido">
                                <div>
                                    <label htmlFor="ext-plan-base" className="block text-sm font-medium text-zinc-300 mb-1">Plan base</label>
                                    <select
                                        id="ext-plan-base"
                                        data-testid="ext-plan-base"
                                        value={formExtendido.plan_base_id}
                                        onChange={(e) => cambiarBaseExtendido(e.target.value)}
                                        required
                                        className="w-full border border-zinc-700 bg-zinc-950 text-zinc-100 rounded px-3 py-2"
                                    >
                                        {planesBase.length === 0 && <option value="">No hay planes base disponibles</option>}
                                        {planesBase.map((b) => (
                                            <option key={b.id} value={b.id}>
                                                {`${b.nombre} - ${planEsIlimitado(b)
                                                    ? 'ilimitado'
                                                    : `${clasesPorMesDelPlan(b)} clases por mes`}`}
                                            </option>
                                        ))}
                                    </select>
                                </div>
                                <div>
                                    <label htmlFor="ext-periodo" className="block text-sm font-medium text-zinc-300 mb-1">Periodo</label>
                                    <select
                                        id="ext-periodo"
                                        data-testid="ext-periodo"
                                        value={formExtendido.periodo_meses}
                                        onChange={(e) => setFormExtendido({ ...formExtendido, periodo_meses: Number(e.target.value) })}
                                        className="w-full border border-zinc-700 bg-zinc-950 text-zinc-100 rounded px-3 py-2"
                                    >
                                        {PERIODOS_EXTENDIDOS.map((p) => {
                                            const ocupado = periodosOcupados.includes(p.meses);
                                            return (
                                                <option key={p.meses} value={p.meses} disabled={ocupado}>
                                                    {ocupado ? `${p.etiqueta} (ya existe)` : p.etiqueta}
                                                </option>
                                            );
                                        })}
                                    </select>
                                    {periodoExtendidoOcupado && (
                                        <p className="mt-1 text-xs text-amber-300"
                                            data-testid="ext-periodo-duplicado">
                                            Ya existe un plan extendido activo para ese plan base y periodo.
                                        </p>
                                    )}
                                </div>
                                <div>
                                    <label htmlFor="ext-precio" className="block text-sm font-medium text-zinc-300 mb-1">Precio total del periodo (CLP)</label>
                                    <input
                                        id="ext-precio"
                                        data-testid="ext-precio"
                                        type="number"
                                        min="1"
                                        step="1"
                                        required
                                        value={formExtendido.precio_clp}
                                        onChange={(e) => setFormExtendido({ ...formExtendido, precio_clp: e.target.value })}
                                        placeholder="Ej: 150000"
                                        className="w-full border border-zinc-700 bg-zinc-950 text-zinc-100 rounded px-3 py-2"
                                    />
                                </div>
                                <div data-testid="resumen-plan-extendido"
                                    className="rounded-lg border border-zinc-700 bg-zinc-800/50 p-3 text-sm text-zinc-300 space-y-1">
                                    {resumenExtendido.esIlimitado ? (
                                        <p>Clases ilimitadas (sin recarga)</p>
                                    ) : (
                                        <p>Se recargan <strong className="text-zinc-100">{resumenExtendido.clasesPorCiclo}</strong> clases cada 30 días</p>
                                    )}
                                    <p>Cantidad de recargas: <strong className="text-zinc-100">{resumenExtendido.recargas}</strong></p>
                                    <p>Duración: <strong className="text-zinc-100">{resumenExtendido.duracionDias} días</strong></p>
                                    <p>Equivale por mes: <strong className="text-zinc-100">{resumenExtendido.porMes ? fmtCLP(resumenExtendido.porMes) : '—'}</strong></p>
                                    <p data-testid="resumen-ahorro-extendido" className="text-emerald-300">
                                        {resumenExtendido.ahorro
                                            ? `Ahorro vs pagar los meses sueltos: ${fmtCLP(resumenExtendido.ahorro.ahorro)} (${resumenExtendido.ahorro.pct}%)`
                                            : 'Sin ahorro frente a pagar los meses sueltos'}
                                    </p>
                                </div>
                                <div className="flex flex-col-reverse sm:flex-row gap-3 sm:justify-end pt-2">
                                    <button type="button" onClick={() => setShowFormExtendido(false)}
                                        className="px-4 py-2 text-zinc-400 hover:bg-zinc-800 rounded">Cancelar</button>
                                    <button type="submit" data-testid="crear-plan-extendido-submit"
                                        disabled={crearExtendido.isPending || planesBase.length === 0 || periodoExtendidoOcupado}
                                        className="px-4 py-2 bg-orange-500 text-white rounded hover:bg-orange-600 disabled:opacity-50 font-medium">
                                        {crearExtendido.isPending ? 'Creando...' : 'Crear plan'}
                                    </button>
                                </div>
                            </form>
                        </div>
                    </div>
                )}

                {editandoPrecio && (
                    <div className="fixed inset-0 bg-black bg-opacity-50 flex items-center justify-center z-50 p-4">
                        <div className="bg-zinc-900 rounded-lg p-5 sm:p-6 w-full max-w-md border border-zinc-700">
                            <h2 className="text-xl font-bold mb-1 text-zinc-100">Editar precio</h2>
                            <p className="text-sm text-zinc-400 mb-4 truncate">{editandoPrecio.nombre}</p>
                            <form onSubmit={handleGuardarPrecioExtendido} className="space-y-4" data-testid="form-editar-precio-extendido">
                                <div>
                                    <label htmlFor="ext-edit-precio" className="block text-sm font-medium text-zinc-300 mb-1">Precio total del periodo (CLP)</label>
                                    <input
                                        id="ext-edit-precio"
                                        data-testid="ext-edit-precio"
                                        type="number"
                                        min="1"
                                        step="1"
                                        required
                                        value={editandoPrecio.precio_clp}
                                        onChange={(e) => setEditandoPrecio({ ...editandoPrecio, precio_clp: e.target.value })}
                                        className="w-full border border-zinc-700 bg-zinc-950 text-zinc-100 rounded px-3 py-2"
                                    />
                                </div>
                                <div className="flex flex-col-reverse sm:flex-row gap-3 sm:justify-end pt-2">
                                    <button type="button" onClick={() => setEditandoPrecio(null)}
                                        className="px-4 py-2 text-zinc-400 hover:bg-zinc-800 rounded">Cancelar</button>
                                    <button type="submit" data-testid="guardar-precio-extendido-submit"
                                        disabled={editarPrecioExtendido.isPending}
                                        className="px-4 py-2 bg-orange-500 text-white rounded hover:bg-orange-600 disabled:opacity-50 font-medium">
                                        {editarPrecioExtendido.isPending ? 'Guardando...' : 'Guardar precio'}
                                    </button>
                                </div>
                            </form>
                        </div>
                    </div>
                )}

            </div>
        </Layout>
    );
};

export default Planes;