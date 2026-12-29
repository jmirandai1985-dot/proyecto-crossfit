import React, { useMemo, useState } from 'react';
import ModalBase from './ModalBase';
import { useEditarSuscripcion } from '../hooks/queries';
import { fmtFechaChile, hoyChileStr, toChileFechaStr } from '../utils/fecha';
import {
    CLASES_EXTRA_MAX, CLASES_EXTRA_MIN, agruparPlanesPorTipo,
    precargaEdicionPlan, previsualizarExtraMes, validarClasesExtraMes,
} from '../utils/planes';

// Textos del modal. Viven acá (exportados) porque la pestaña Planes de la ficha
// usa el mismo mensaje en el tooltip del botón deshabilitado.
export const TEXTO_COBRO_AUTOMATICO =
    'Tiene cobro automático de Mercado Pago; no se edita a mano';
export const AVISO_RECARGAS_EXTENDIDO =
    'Se recalculan las recargas mensuales desde la fecha de vencimiento.';

const CLASE_INPUT = 'w-full px-3 py-2 border border-zinc-700 bg-zinc-800 text-zinc-100 rounded-lg focus:outline-none focus:ring-2 focus:ring-orange-500';
const CLASE_BOTON_SECUNDARIO = 'flex-1 px-4 py-2 border border-zinc-700 text-zinc-300 rounded-lg hover:bg-zinc-800/50 transition-colors font-medium disabled:opacity-50';
const CLASE_BOTON_PRIMARIO = 'flex-1 px-4 py-2 bg-green-600 text-white rounded-lg hover:bg-green-700 transition-colors font-medium disabled:opacity-50 disabled:cursor-not-allowed';

const aTextoNumero = (valor) => (
    valor === null || valor === undefined ? '' : String(valor)
);

/**
 * Modal "Editar suscripción" (pestaña Planes de la ficha del alumno).
 *
 * CORRECCIÓN de datos de una suscripción YA cargada: plan, fecha de vencimiento
 * y clases. NO es una compra: el endpoint `PUT /suscripciones/{id}` no crea
 * pagos ni toca `transacciones_financieras`, y la confirmación lo dice.
 *
 * Reglas de la UI:
 *  - el selector de planes agrupa TODO el box por tipo (mensual, trimestral,
 *    semestral y anual) con `agruparPlanesPorTipo` (`utils/planes.js`);
 *  - al elegir un plan se precargan las clases con `plan.creditos` y, si el
 *    plan es ilimitado, los campos de clases se ocultan;
 *  - "Clases extra por mes" (0..20) sólo aplica a planes con cupo: al subirlo
 *    se muestra la previsualización de los disponibles (10 → 14); al bajarlo
 *    el alumno conserva las clases del ciclo actual (no baja nada);
 *  - el bloque de resumen muestra: Clases del plan, Extra por mes, Total por
 *    mes y Disponibles ahora;
 *  - en trimestral / semestral / anual se avisa que se recalculan las recargas;
 *  - antes de guardar se muestra el antes/después de plan, fecha y clases;
 *  - el mensaje de error del servidor (400/409) se muestra tal cual llega.
 */
const EditarSuscripcionModal = ({ suscripcion, planes = [], onCerrar, onGuardado }) => {
    const planActual = planes.find(
        (p) => String(p.id) === String(suscripcion?.plan_id)) || null;
    const grupos = useMemo(() => agruparPlanesPorTipo(planes), [planes]);
    const hayOpciones = useMemo(
        () => grupos.some((grupo) => grupo.opciones.some(
            (opcion) => String(opcion.planId) === String(suscripcion?.plan_id))),
        [grupos, suscripcion],
    );

    const [planId, setPlanId] = useState(aTextoNumero(suscripcion?.plan_id));
    const [fecha, setFecha] = useState(
        toChileFechaStr(suscripcion?.fecha_expiracion) || hoyChileStr());
    // Fecha de inicio (día de Chile): se manda SÓLO si cambió. El backend la
    // guarda a las 00:00 de ese día y valida inicio <= vencimiento.
    const [fechaInicio, setFechaInicio] = useState(
        toChileFechaStr(suscripcion?.fecha_inicio) || hoyChileStr());
    const [clasesTotales, setClasesTotales] = useState(
        aTextoNumero(suscripcion?.creditos_totales));
    const [clasesDisponibles, setClasesDisponibles] = useState(
        aTextoNumero(suscripcion?.creditos_disponibles));
    // "Clases extra por mes" (migración 112): default 0 si la suscripción no
    // trae el campo (payload viejo) o la columna está en 0.
    const [clasesExtra, setClasesExtra] = useState(
        aTextoNumero(suscripcion?.clases_extra_mes ?? 0));
    const [confirmando, setConfirmando] = useState(false);
    const [error, setError] = useState('');
    const editar = useEditarSuscripcion();

    const extraActualRaw = Number(suscripcion?.clases_extra_mes ?? 0);
    const extraActual = Number.isInteger(extraActualRaw) && extraActualRaw > 0
        ? extraActualRaw : 0;
    const planElegido = planes.find((p) => String(p.id) === String(planId)) || null;
    const precarga = precargaEdicionPlan(planElegido);
    const esIlimitado = precarga.esIlimitado;
    const cambioPlan = String(planId) !== String(suscripcion?.plan_id);
    const fechaActual = toChileFechaStr(suscripcion?.fecha_expiracion);
    const fechaInicioActual = toChileFechaStr(suscripcion?.fecha_inicio);

    const elegirPlan = (valor) => {
        setPlanId(valor);
        setConfirmando(false);
        setError('');
        const plan = planes.find((p) => String(p.id) === String(valor)) || null;
        if (!plan) return;
        // Precarga del plan elegido: clases totales = plan.creditos (NULL =
        // ilimitado: los campos de clases quedan ocultos y vacíos).
        const datos = precargaEdicionPlan(plan);
        setClasesTotales(datos.creditosTotales);
        setClasesDisponibles(datos.creditosDisponibles);
    };

    const numero = (texto) => {
        if (texto === '' || texto === null || texto === undefined) return null;
        const n = Number(texto);
        return Number.isFinite(n) ? n : null;
    };
    const totalesNum = numero(clasesTotales);
    const disponiblesNum = numero(clasesDisponibles);
    const extraNum = numero(clasesExtra);
    const extraValido = validarClasesExtraMes(clasesExtra) === '' ? extraNum : 0;
    // Previsualización del resumen: total del mes y disponibles antes/después.
    // Subir el extra suma la diferencia a los disponibles; bajarlo no quita nada.
    const resumenExtra = previsualizarExtraMes({
        totalesPlan: totalesNum,
        disponibles: disponiblesNum,
        extraActual,
        extraNuevo: extraValido,
    });

    // Sólo viaja lo que REALMENTE cambió: el backend actualiza únicamente los
    // campos presentes en el body. Las clases se mandan explícitas cuando el
    // plan cambia (un plan ilimitado las deja en NULL para no arrastrar cupo).
    const payload = {};
    if (cambioPlan) payload.plan_id = Number(planId);
    if (fecha && fecha !== fechaActual) payload.fecha_expiracion = fecha;
    if (fechaInicio && fechaInicio !== fechaInicioActual) {
        payload.fecha_inicio = fechaInicio;
    }
    if (esIlimitado) {
        if (cambioPlan && (suscripcion?.creditos_totales !== null
                || suscripcion?.creditos_disponibles !== null)) {
            payload.creditos_totales = null;
            payload.creditos_disponibles = null;
        }
        // Un plan ilimitado no tiene cupo: si venía con extra, se limpia.
        if (cambioPlan && extraActual > 0) {
            payload.clases_extra_mes = 0;
        }
    } else {
        if (totalesNum !== null && totalesNum !== suscripcion?.creditos_totales) {
            payload.creditos_totales = totalesNum;
        }
        if (disponiblesNum !== null
                && disponiblesNum !== suscripcion?.creditos_disponibles) {
            payload.creditos_disponibles = disponiblesNum;
        }
        if (extraNum !== null && extraNum !== extraActual) {
            payload.clases_extra_mes = extraNum;
        }
    }
    const hayCambios = Object.keys(payload).length > 0;

    const validar = () => {
        if (!planId) return 'Elige un plan.';
        if (!fechaInicio) return 'Elige la fecha de inicio.';
        if (!fecha) return 'Elige la fecha de vencimiento.';
        if (fecha && fechaInicio > fecha) {
            return 'La fecha de inicio no puede ser posterior a la fecha de vencimiento.';
        }
        if (!esIlimitado) {
            if (totalesNum === null || !Number.isInteger(totalesNum) || totalesNum < 0) {
                return 'Las clases totales deben ser un número entero.';
            }
            if (disponiblesNum === null || !Number.isInteger(disponiblesNum)
                    || disponiblesNum < 0) {
                return 'Las clases disponibles deben ser un número entero.';
            }
            const problemaExtra = validarClasesExtraMes(clasesExtra);
            if (problemaExtra) return problemaExtra;
            // El tope es el cupo del mes (plan + extra). Al bajar/quitar el
            // extra el alumno conserva las clases del ciclo actual, así que se
            // permite hasta el cupo que tenía antes.
            const cupoMes = totalesNum + extraValido;
            const cupoPermitido = extraValido < extraActual
                ? Math.max(cupoMes, totalesNum + extraActual)
                : cupoMes;
            if (disponiblesNum > cupoPermitido) {
                return `Los créditos disponibles no pueden superar los créditos totales (${disponiblesNum} > ${cupoPermitido}).`;
            }
        }
        if (!hayCambios) return 'No hay cambios para guardar.';
        return '';
    };

    const planNombreActual = planActual?.nombre || `Plan ID ${suscripcion?.plan_id}`;
    const textoClases = (cant) => (cant === null || cant === undefined
        ? 'ilimitado' : String(cant));

    // Antes/después corto de lo que se va a guardar (sólo lo que cambia).
    const lineas = [];
    if (cambioPlan) {
        lineas.push({
            campo: 'Plan',
            antes: planNombreActual,
            despues: planElegido?.nombre || `Plan ID ${planId}`,
        });
    }
    if (fechaInicio && fechaInicio !== fechaInicioActual) {
        lineas.push({
            campo: 'Inicio',
            antes: fmtFechaChile(suscripcion?.fecha_inicio) || '—',
            despues: fmtFechaChile(fechaInicio) || '—',
        });
    }
    if (fecha && fecha !== fechaActual) {
        lineas.push({
            campo: 'Vencimiento',
            antes: fmtFechaChile(suscripcion?.fecha_expiracion) || '—',
            despues: fmtFechaChile(fecha) || '—',
        });
    }
    if ('clases_extra_mes' in payload) {
        lineas.push({
            campo: 'Clases extra por mes',
            antes: String(extraActual),
            despues: String(payload.clases_extra_mes),
        });
    }
    if ('creditos_totales' in payload) {
        lineas.push({
            campo: 'Clases totales',
            antes: textoClases(suscripcion?.creditos_totales),
            despues: textoClases(payload.creditos_totales),
        });
    }
    if ('creditos_disponibles' in payload) {
        // Al subir el extra el backend suma la diferencia a los disponibles.
        const sumadas = Math.max(0, resumenExtra.extra - extraActual);
        lineas.push({
            campo: 'Clases disponibles',
            antes: textoClases(suscripcion?.creditos_disponibles),
            despues: textoClases(disponiblesNum === null
                ? null : disponiblesNum + sumadas),
        });
    } else if (resumenExtra.cambiaDisponibles) {
        lineas.push({
            campo: 'Clases disponibles',
            antes: textoClases(suscripcion?.creditos_disponibles),
            despues: textoClases(resumenExtra.disponiblesDespues),
        });
    }

    const guardar = async () => {
        setError('');
        try {
            const data = await editar.mutateAsync({
                suscripcionId: suscripcion.id,
                payload,
            });
            onGuardado?.(data);
            onCerrar?.();
        } catch (e) {
            // El mensaje del servidor (400/409) se muestra TAL CUAL llega.
            const detalle = e?.response?.data?.detail;
            setError(typeof detalle === 'string'
                ? detalle : 'No se pudo guardar la suscripción.');
            setConfirmando(false);
        }
    };

    return (
        <ModalBase
            onClose={onCerrar}
            labelledBy="titulo-editar-suscripcion"
            bloquearCierre={editar.isPending}
            overlayClassName="p-4"
            testId="modal-editar-suscripcion"
            cardClassName="bg-zinc-900 rounded-xl border border-zinc-700 shadow-2xl w-full max-w-lg max-h-[90vh] overflow-y-auto p-5"
        >
            <h2 id="titulo-editar-suscripcion" className="text-lg font-bold text-zinc-100">
                Editar suscripción
            </h2>
            <p className="mt-1 text-xs text-zinc-400" data-testid="editar-suscripcion-nota">
                Corrección de datos de una suscripción ya cargada. No registra un pago
                ni cambia los ingresos del box.
            </p>
            <p className="mt-1 text-xs text-zinc-500" data-testid="editar-suscripcion-ayuda-pago">
                El pago no cambia al editar el plan.
            </p>

            <div className="mt-4 space-y-4">
                <div>
                    <label
                        htmlFor="editar-suscripcion-plan"
                        className="block text-xs font-bold text-zinc-400 uppercase tracking-wide mb-1"
                    >
                        Plan
                    </label>
                    <select
                        id="editar-suscripcion-plan"
                        value={planId}
                        disabled={editar.isPending}
                        onChange={(e) => elegirPlan(e.target.value)}
                        data-testid="editar-suscripcion-plan"
                        className={CLASE_INPUT}
                    >
                        {grupos.map((grupo) => (
                            <optgroup key={grupo.id} label={grupo.etiqueta}>
                                {grupo.opciones.map((opcion) => (
                                    <option key={opcion.planId} value={opcion.planId}>
                                        {opcion.texto}
                                    </option>
                                ))}
                            </optgroup>
                        ))}
                        {!hayOpciones && planActual && (
                            <optgroup label="Plan actual">
                                <option value={planActual.id}>{planActual.nombre}</option>
                            </optgroup>
                        )}
                    </select>
                </div>

                <div>
                    <label
                        htmlFor="editar-suscripcion-fecha-inicio"
                        className="block text-xs font-bold text-zinc-400 uppercase tracking-wide mb-1"
                    >
                        Fecha de inicio
                    </label>
                    <input
                        id="editar-suscripcion-fecha-inicio"
                        type="date"
                        value={fechaInicio}
                        disabled={editar.isPending}
                        onChange={(e) => { setFechaInicio(e.target.value); setConfirmando(false); }}
                        data-testid="editar-suscripcion-fecha-inicio"
                        className={CLASE_INPUT}
                    />
                </div>

                <div>
                    <label
                        htmlFor="editar-suscripcion-fecha"
                        className="block text-xs font-bold text-zinc-400 uppercase tracking-wide mb-1"
                    >
                        Vence el
                    </label>
                    <input
                        id="editar-suscripcion-fecha"
                        type="date"
                        value={fecha}
                        disabled={editar.isPending}
                        onChange={(e) => { setFecha(e.target.value); setConfirmando(false); }}
                        data-testid="editar-suscripcion-fecha"
                        className={CLASE_INPUT}
                    />
                </div>
                {!esIlimitado && (
                    <div className="grid grid-cols-2 gap-3">
                        <div>
                            <label
                                htmlFor="editar-suscripcion-clases-totales"
                                className="block text-xs font-bold text-zinc-400 uppercase tracking-wide mb-1"
                            >
                                Clases totales
                            </label>
                            <input
                                id="editar-suscripcion-clases-totales"
                                type="number"
                                min="0"
                                value={clasesTotales}
                                disabled={editar.isPending}
                                onChange={(e) => {
                                    setClasesTotales(e.target.value);
                                    setConfirmando(false);
                                }}
                                data-testid="editar-suscripcion-clases-totales"
                                className={CLASE_INPUT}
                            />
                        </div>
                        <div>
                            <label
                                htmlFor="editar-suscripcion-clases-disponibles"
                                className="block text-xs font-bold text-zinc-400 uppercase tracking-wide mb-1"
                            >
                                Clases disponibles
                            </label>
                            <input
                                id="editar-suscripcion-clases-disponibles"
                                type="number"
                                min="0"
                                value={clasesDisponibles}
                                disabled={editar.isPending}
                                onChange={(e) => {
                                    setClasesDisponibles(e.target.value);
                                    setConfirmando(false);
                                }}
                                data-testid="editar-suscripcion-clases-disponibles"
                                className={CLASE_INPUT}
                            />
                        </div>
                        <div className="col-span-2">
                            <label
                                htmlFor="editar-suscripcion-clases-extra"
                                className="block text-xs font-bold text-zinc-400 uppercase tracking-wide mb-1"
                            >
                                Clases extra por mes
                            </label>
                            <input
                                id="editar-suscripcion-clases-extra"
                                type="number"
                                min={CLASES_EXTRA_MIN}
                                max={CLASES_EXTRA_MAX}
                                step="1"
                                inputMode="numeric"
                                value={clasesExtra}
                                disabled={editar.isPending}
                                onChange={(e) => {
                                    setClasesExtra(e.target.value);
                                    setConfirmando(false);
                                }}
                                data-testid="editar-suscripcion-clases-extra"
                                className={CLASE_INPUT}
                            />
                            <p className="mt-1 text-xs text-zinc-500">
                                Se suma cada mes a esta suscripción (0 a {CLASES_EXTRA_MAX}).
                            </p>
                        </div>
                    </div>
                )}

                {!esIlimitado && (
                    <div
                        className="rounded-lg border border-zinc-700 bg-zinc-800/50 p-3"
                        data-testid="editar-suscripcion-resumen-extra"
                    >
                        <p className="text-xs font-bold text-zinc-400 uppercase tracking-wide mb-2">
                            Resumen de clases por mes
                        </p>
                        <dl className="space-y-1 text-sm">
                            <div className="flex items-baseline justify-between gap-3">
                                <dt className="text-zinc-400">Clases del plan</dt>
                                <dd className="text-zinc-100" data-testid="resumen-clases-plan">
                                    {totalesNum === null ? '—' : totalesNum}
                                </dd>
                            </div>
                            <div className="flex items-baseline justify-between gap-3">
                                <dt className="text-zinc-400">Extra por mes</dt>
                                <dd className="text-zinc-100" data-testid="resumen-extra-mes">
                                    {resumenExtra.extra}
                                </dd>
                            </div>
                            <div className="flex items-baseline justify-between gap-3">
                                <dt className="text-zinc-400">Total por mes</dt>
                                <dd className="text-zinc-100" data-testid="resumen-total-mes">
                                    {resumenExtra.totalMes}
                                </dd>
                            </div>
                            <div className="flex items-baseline justify-between gap-3">
                                <dt className="text-zinc-400">Disponibles ahora</dt>
                                <dd className="text-zinc-100" data-testid="resumen-disponibles-ahora">
                                    {resumenExtra.disponiblesAntes === null
                                        ? '—'
                                        : resumenExtra.cambiaDisponibles
                                            ? `${resumenExtra.disponiblesAntes} → ${resumenExtra.disponiblesDespues}`
                                            : resumenExtra.disponiblesAntes}
                                </dd>
                            </div>
                        </dl>
                    </div>
                )}

                {precarga.avisoRecargas && (
                    <p
                        className="rounded-lg border-l-4 border-amber-500 bg-amber-500/10 px-3 py-2 text-sm text-amber-200"
                        data-testid="editar-suscripcion-aviso-recargas"
                    >
                        {AVISO_RECARGAS_EXTENDIDO}
                    </p>
                )}

                {error && (
                    <p className="text-sm text-red-400" data-testid="editar-suscripcion-error">
                        {error}
                    </p>
                )}

                {confirmando ? (
                    <div
                        className="bg-amber-500/10 border-l-4 border-amber-500 rounded p-4 text-sm text-amber-200"
                        data-testid="editar-suscripcion-confirmar"
                    >
                        <p>¿Confirmas la corrección de esta suscripción?</p>
                        <ul className="mt-2 space-y-1" data-testid="editar-suscripcion-resumen">
                            {lineas.map((linea) => (
                                <li key={linea.campo} className="text-amber-100">
                                    {linea.campo}: {linea.antes} → {linea.despues}
                                </li>
                            ))}
                        </ul>
                        <div className="flex gap-3 pt-3">
                            <button
                                type="button"
                                onClick={() => setConfirmando(false)}
                                disabled={editar.isPending}
                                data-testid="editar-suscripcion-volver"
                                className={CLASE_BOTON_SECUNDARIO}
                            >
                                Volver
                            </button>
                            <button
                                type="button"
                                onClick={guardar}
                                disabled={editar.isPending}
                                data-testid="editar-suscripcion-confirmar-si"
                                className={CLASE_BOTON_PRIMARIO}
                            >
                                {editar.isPending ? 'Guardando...' : 'Confirmar cambios'}
                            </button>
                        </div>
                    </div>
                ) : (
                    <div className="flex gap-3 pt-2">
                        <button
                            type="button"
                            onClick={onCerrar}
                            disabled={editar.isPending}
                            data-testid="editar-suscripcion-cancelar"
                            className={CLASE_BOTON_SECUNDARIO}
                        >
                            Cancelar
                        </button>
                        <button
                            type="button"
                            onClick={() => {
                                const problema = validar();
                                setError(problema);
                                if (!problema) setConfirmando(true);
                            }}
                            disabled={editar.isPending}
                            data-testid="editar-suscripcion-guardar"
                            className={CLASE_BOTON_PRIMARIO}
                        >
                            Guardar cambios
                        </button>
                    </div>
                )}
            </div>
        </ModalBase>
    );
};

export default EditarSuscripcionModal;
