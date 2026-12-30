import React, { useEffect, useState } from 'react';
// Paleta, tarjetas y chips del Inicio móvil: todas las reglas están acotadas a
// `.ub-inicio` (ver inicioMobile.css). El CSS se importa acá para que el bloque
// se vea igual cuando se monta fuera del Inicio (pestaña "Agendar Reserva").
import '../pages/alumno/inicioMobile.css';
// Disciplinas: el MISMO componente, hook y criterio que "Mis Reservas" y el
// Inicio móvil (no se duplica ni el control ni su memoria de sesión). Acá se
// pinta en su variante "grilla" (3 columnas, "Todas" primero).
import FiltroDisciplina from './FiltroDisciplina';
import { useFiltroDisciplina } from '../hooks/useFiltroDisciplina';
import { CLAVE_FILTRO_INICIO, filtrarPorDisciplina } from '../utils/filtroDisciplina';
// Filtro por franja horaria. La franja se preselecciona con la hora de Chile
// (misma fuente que el resto de la app).
import { franjaActual, filtrarPorFranja, rangoFranja, TODO_EL_DIA, FRANJAS } from '../utils/franjaHoraria';
import {
    agruparClasesRepetidas, asistentesDeGrupo, contadorCupos, fraseAsistentes, horaCorta,
    inicialesNombre, textoCoachClase,
} from '../utils/grillaReserva';

// Título con el que la sección se ve en el Inicio del alumno.
const TITULO_POR_DEFECTO = 'Clases disponibles';

// "Pocos cupos": por debajo de este umbral la tarjeta muestra un badge rojo
// (advertencia de que la clase está por llenarse). No hay otro umbral definido
// en el resto de la app, así que este es el único.
const UMBRAL_POCOS_CUPOS = 3;

/**
 * Grilla de reserva para TOMAR una clase en móvil (<768px): selector de día,
 * disciplinas en grilla, franja segmentada y las clases del día en TARJETAS
 * (hora + disciplina + coach/cupos, barra de ocupación, quién va y botón
 * Reservar). Es el bloque que vivía inline en `pages/alumno/InicioMobile.jsx`
 * y ahora comparten el Inicio móvil y la pestaña "Agendar Reserva".
 *
 * Genérica: no consulta la API ni conoce el rol ni la membresía. Recibe los
 * días, las clases ya agrupadas por día, el mapa de asistentes y
 * `onReservar(clase)`. La confirmación vive en `ModalConfirmarReserva`
 * (`GrillaReservaClases`), igual para las dos vistas.
 *
 * Props:
 *   proximosDias       — [{ fecha, nombreDia, diaNum }] (utils/grillaReserva)
 *   clasesPorDia       — { [fecha]: clase[] } (utils/grillaReserva)
 *   asistentesPorClase — { [clase_id]: [{ alumno_id, nombre }] } (useAsistentesClases)
 *   usuarioId          — id del alumno conectado: su fila se marca "Tú"
 *   onReservar         — (clase) => void; abre el modal compartido
 *   onVerWod           — (clase) => void; abre el detalle del WOD publicado
 *   titulo             — encabezado de la tarjeta
 *   id                 — ancla del bloque (el Inicio móvil la usa en "Reservar otra clase")
 *   suelto             — true cuando se monta fuera del Inicio (hereda la paleta, sin
 *                        el marco de pantalla completa del Inicio)
 *   testid             — data-testid de la tarjeta (tests E2E)
 */
const GrillaReservaClasesMobile = ({
    proximosDias = [],
    clasesPorDia = {},
    asistentesPorClase = {},
    usuarioId = null,
    onReservar,
    onVerWod,
    titulo = TITULO_POR_DEFECTO,
    id = 'ub-clases',
    suelto = false,
    testid = 'ub-clases-mobile',
}) => {
    // Día elegido. Arranca en el primer día con clases (igual que el acordeón
    // del Inicio de escritorio); se fija cuando llegan los datos.
    const [diaSeleccionado, setDiaSeleccionado] = useState(null);
    useEffect(() => {
        if (diaSeleccionado) return;
        const primero = proximosDias.find((d) => (clasesPorDia[d.fecha] || []).length > 0);
        if (primero) setDiaSeleccionado(primero.fecha);
    }, [proximosDias, clasesPorDia, diaSeleccionado]);

    // Clases del día elegido SIN agrupar: con ellas se unen los asistentes de
    // TODO el grupo de clases repetidas (las reservas pueden estar repartidas
    // entre las clases del grupo, una por coach).
    const clasesDiaSinAgrupar = clasesPorDia[diaSeleccionado] || [];
    // Clases del día elegido: deduplicadas (varias sedes comparten disciplina y
    // hora) y ordenadas por horario.
    const clasesDelDia = agruparClasesRepetidas(clasesDiaSinAgrupar)
        .sort((a, b) => (a.hora_inicio || '').localeCompare(b.hora_inicio || ''));

    // Lista de asistentes abierta por clase: abrir una tarjeta no cierra las otras.
    const [asistentesAbiertos, setAsistentesAbiertos] = useState({});
    const alternarAsistentes = (claseId) => setAsistentesAbiertos((previos) => ({
        ...previos,
        [claseId]: !previos[claseId],
    }));

    // ── Filtro por disciplina ──
    // Filtra la LISTA del día elegido (con varias disciplinas la lista se hace
    // larguísima). El selector de 7 días NO se filtra: cada día sigue mostrando
    // el TOTAL de clases que trae `clasesPorDia` (por eso se filtra una copia).
    // La última disciplina elegida se recuerda mientras dure la sesión.
    const {
        disponibles: disciplinasClases,
        filtro: filtroClases,
        cambiar: cambiarFiltroClases,
        mostrar: mostrarFiltroClases,
    } = useFiltroDisciplina(clasesDelDia, CLAVE_FILTRO_INICIO);
    const clasesFiltradas = filtrarPorDisciplina(clasesDelDia, filtroClases);

    // ── Filtro por franja horaria (se combina con el de disciplina) ──
    // Arranca preseleccionado en la franja del momento (hora de Chile); el alumno
    // puede cambiarlo libremente. "Todo" no filtra por franja.
    const [franjaFiltro, setFranjaFiltro] = useState(franjaActual);
    const clasesFiltradasPorFranja = filtrarPorFranja(clasesFiltradas, franjaFiltro);

    return (
        // `.ub-inicio` aporta las variables de color y el reset de botones del
        // Inicio móvil; `.ub-inicio-suelto` anula sólo el marco de pantalla
        // completa cuando la grilla se monta en otra pantalla.
        <div className={suelto ? 'ub-inicio ub-inicio-suelto' : undefined}>
            <section className="card sec grilla-mobile" id={id} aria-label={titulo} data-testid={testid}>
                <div className="head grilla-head">
                    <h2>{titulo}</h2>
                </div>

                {proximosDias.length > 0 && (
                    <div className="days" role="tablist" aria-label="Elige el día">
                        {proximosDias.map((d) => {
                            const n = (clasesPorDia[d.fecha] || []).length;
                            const activo = d.fecha === diaSeleccionado;
                            return (
                                <button
                                    key={d.fecha}
                                    type="button"
                                    role="tab"
                                    aria-selected={activo}
                                    className={`day${activo ? ' on' : ''}`}
                                    onClick={() => setDiaSeleccionado(d.fecha)}
                                >
                                    <span className="dn">{d.nombreDia.substring(0, 3)}</span>
                                    <span className="dd">{d.diaNum}</span>
                                    <span className={`dc${n ? ' has' : ''}`}>{n || '–'}</span>
                                </button>
                            );
                        })}
                    </div>
                )}

                {/* Disciplinas del día elegido, SIEMPRE visibles: grilla de 3
                    columnas con "Todas" primero (los nombres salen de los datos).
                    Si hay una sola disciplina no se pinta: "Todas" y esa
                    disciplina darían la misma lista. */}
                {mostrarFiltroClases && (
                    <FiltroDisciplina
                        variante="grilla"
                        disciplinas={disciplinasClases}
                        valor={filtroClases}
                        onCambiar={cambiarFiltroClases}
                        testid="ub-filtro-disciplina"
                    />
                )}

                {/* Franja horaria: UNA fila de 3 botones segmentados (Todo,
                    Mañana, Tarde). Conserva los ids de `FRANJAS` y la
                    preselección por la hora de Chile. */}
                <div className="franja-seg" data-testid="ub-filtro-franja" role="group" aria-label="Filtrar por franja horaria">
                    {FRANJAS.map((f) => (
                        <button
                            key={f.id}
                            type="button"
                            onClick={() => setFranjaFiltro(f.id)}
                            aria-pressed={franjaFiltro === f.id}
                            className={franjaFiltro === f.id ? 'on' : ''}
                        >
                            {f.label}
                        </button>
                    ))}
                </div>
                {franjaFiltro !== TODO_EL_DIA && (
                    <p className="franja-info">
                        Mostrando {rangoFranja(franjaFiltro)} · {clasesFiltradasPorFranja.length} de {clasesFiltradas.length} horarios
                    </p>
                )}

                <div className="clases">
                    {clasesDelDia.length === 0 ? (
                        <p className="vacio">Sin clases programadas este día.</p>
                    ) : clasesFiltradas.length === 0 ? (
                        <p className="vacio">No hay clases de {filtroClases} este día.</p>
                    ) : clasesFiltradasPorFranja.length === 0 ? (
                        <p className="vacio">No hay clases en esta franja horaria.</p>
                    ) : (
                        clasesFiltradasPorFranja.map((clase) => {
                            // Migración 066: cupo NULL = sin tope (Musculación / Open Box).
                            const sinTope = clase.cupo_maximo === null || clase.cupo_maximo === undefined;
                            const cupos = sinTope
                                ? Infinity
                                : (clase.cupo_maximo || 0) - (clase.asistentes_confirmados || 0);
                            const libre = cupos > 0;
                            // Pocos cupos = advertencia roja (sin tope no cuenta).
                            const pocosCupos = !sinTope && libre && cupos <= UMBRAL_POCOS_CUPOS;
                            // WOD publicado en la clase (`wod_id` de GET /clases/): la
                            // tarjeta ofrece SIEMPRE el botón "Ver WOD" (nunca el título del
                            // WOD) y el detalle lo abre la pantalla que pasa `onVerWod`. Sin
                            // `onVerWod` no se pinta nada: no queda un texto sin acción.
                            //
                            // Barra fina de ocupación: solo con cupo máximo real (NULL =
                            // acceso libre). Pasa a rojo desde el 80% de ocupación.
                            const ocupacion = sinTope || !clase.cupo_maximo
                                ? 0
                                : Math.min(100, Math.round(
                                    ((clase.asistentes_confirmados || 0) / clase.cupo_maximo) * 100,
                                ));
                            const ocupacionAlta = ocupacion >= 80;
                            // Contador pegado a la barra ("5 de 20 reservados" /
                            // "15 cupos"). null si falta el cupo total: no se pinta.
                            const contador = contadorCupos(clase);
                            // Asistentes de TODO el grupo de clases repetidas: la grilla
                            // pinta un representante, pero las reservas pueden estar
                            // repartidas entre las clases del grupo (una por coach).
                            const asistentes = asistentesDeGrupo(
                                clasesDiaSinAgrupar, clase, asistentesPorClase, usuarioId,
                            );
                            const frase = fraseAsistentes(asistentes, usuarioId);
                            const abierta = Boolean(asistentesAbiertos[clase.id]);
                            const coachTexto = textoCoachClase(clase);
                            // Con tope, los cupos libres ya se leen en el contador
                            // bajo la barra; "acceso libre" se conserva solo para las
                            // clases sin cupo máximo (NULL) que NO son sala libre
                            // (en "Sala libre" sería redundante).
                            const cupoTexto = sinTope && clase.sala_libre !== true
                                ? 'acceso libre'
                                : '';
                            return (
                                <div className="clase" key={clase.id} data-testid="ub-clase">
                                    <div className="clase-top">
                                        <div className="ci">
                                            <span className="ch">{horaCorta(clase.hora_inicio)}</span>
                                            <span className="cd">{clase.disciplina_nombre || 'Clase'}</span>
                                            <span className="cc">
                                                {cupoTexto ? `${coachTexto} · ${cupoTexto}` : coachTexto}
                                            </span>
                                            {clase.wod_id && onVerWod && (
                                                <button
                                                    type="button"
                                                    className="cw"
                                                    data-testid={`ver-wod-${clase.id}`}
                                                    onClick={() => onVerWod(clase)}
                                                >
                                                    Ver WOD
                                                </button>
                                            )}
                                        </div>
                                        <div className="cq">
                                            {(!libre || pocosCupos) && (
                                                <span className={`cupos${!libre ? ' no' : ' pocos'}`}>
                                                    {!libre ? 'Lleno' : `¡Quedan ${cupos}!`}
                                                </span>
                                            )}
                                            <button
                                                type="button"
                                                className="res"
                                                disabled={!libre}
                                                onClick={() => onReservar && onReservar(clase)}
                                            >
                                                {libre ? 'Reservar' : 'Lleno'}
                                            </button>
                                        </div>
                                    </div>

                                    {!sinTope && (
                                        <div className="ocup-bloque">
                                            <div
                                                className={`ocup${ocupacionAlta ? ' alta' : ''}${contador && contador.llena ? ' llena' : ''}`}
                                                aria-hidden="true"
                                            >
                                                <i style={{ width: `${ocupacion}%` }} />
                                            </div>
                                            {contador && (
                                                <div className="ocup-fila" data-testid={`ub-cupos-${clase.id}`}>
                                                    <span className="ocup-res">{contador.textoIzquierda}</span>
                                                    <span className={`ocup-libres${contador.llena ? ' no' : ''}`}>
                                                        {contador.textoDerecha}
                                                    </span>
                                                </div>
                                            )}
                                        </div>
                                    )}

                                    <div className="casist">
                                        {asistentes.length === 0 ? (
                                            <span className="asist-fila vacia" data-testid={`ub-asistentes-${clase.id}`}>
                                                {frase}
                                            </span>
                                        ) : (
                                            <button
                                                type="button"
                                                className="asist-fila"
                                                data-testid={`ub-asistentes-${clase.id}`}
                                                aria-expanded={abierta}
                                                aria-controls={`ub-asistentes-lista-${clase.id}`}
                                                onClick={() => alternarAsistentes(clase.id)}
                                            >
                                                <span className="asist-frase">{frase}</span>
                                                <span className={`asist-flecha${abierta ? ' up' : ''}`} aria-hidden="true">
                                                    ›
                                                </span>
                                            </button>
                                        )}
                                        {abierta && asistentes.length > 0 && (
                                            <ul
                                                className="asist-lista"
                                                id={`ub-asistentes-lista-${clase.id}`}
                                                data-testid={`ub-asistentes-lista-${clase.id}`}
                                            >
                                                {asistentes.map((asistente) => {
                                                    const propio = usuarioId != null
                                                        && String(asistente.alumno_id) === String(usuarioId);
                                                    return (
                                                        <li
                                                            key={asistente.alumno_id}
                                                            className={propio ? 'asist propio' : 'asist'}
                                                        >
                                                            <span className="asist-avatar" aria-hidden="true">
                                                                {inicialesNombre(asistente.nombre)}
                                                            </span>
                                                            <span className="asist-nombre">
                                                                {propio ? 'Tú' : asistente.nombre}
                                                            </span>
                                                        </li>
                                                    );
                                                })}
                                            </ul>
                                        )}
                                    </div>
                                </div>
                            );
                        })
                    )}
                </div>
            </section>
        </div>
    );
};

export default GrillaReservaClasesMobile;
