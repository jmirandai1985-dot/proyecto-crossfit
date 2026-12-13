import React from 'react';
import { usePremiosTramo } from '../hooks/queries';
import { etiquetaPremioCiclo, mensajeDeError } from '../utils/referidos';

const formatearFecha = (valor) => {
    if (!valor) return '—';
    const fecha = new Date(valor);
    if (Number.isNaN(fecha.getTime())) return '—';
    return new Intl.DateTimeFormat('es-CL', {
        day: '2-digit', month: '2-digit', year: 'numeric',
        hour: '2-digit', minute: '2-digit',
    }).format(fecha);
};

/**
 * REGISTRO de los premios por ciclo del invitador (Marketing > Referidos).
 *
 * SOLO LECTURA: el admin no confirma ni rechaza nada. El premio se aplica SOLO al
 * cerrar el ciclo del alumno (job diario de las 00:20):
 *   · tramo alcanzado: el premio del escalón más alto (p. ej. 1 mes gratis);
 *   · sin tramo pero con 1+ referidos convertidos: UN descuento para su próxima
 *     compra (el % de "Descuento para quien invita", igual con 1 o 2);
 *   · 0 referidos: nada. Nunca los dos premios: máximo uno por ciclo.
 *
 * Los `mes_gratis`/`dias_gratis` extienden el plan VIGENTE (el del ciclo
 * siguiente). Si el alumno todavía no contrató, el premio queda GUARDADO y se
 * aplica en la primera corrida en que tenga plan. El `descuento_extra` crea un
 * crédito pendiente para la próxima compra.
 */
const PremiosTramoCiclo = () => {
    const premiosQuery = usePremiosTramo('todas');

    const premios = premiosQuery.data || [];
    const aplicados = premios.filter((fila) => Boolean(fila.aplicado_en)).length;
    const guardados = premios.filter(
        (fila) => fila.estado === 'confirmado' && !fila.aplicado_en,
    ).length;

    return (
        <section className="space-y-3 border-t border-zinc-800 pt-4"
            data-testid="premios-ciclo-registro">
            <div>
                <h3 className="text-base font-extrabold text-zinc-100">Premios por ciclo</h3>
                <p className="text-[12.5px] text-zinc-500 mt-1">
                    Se aplican solos al cerrar el ciclo de cada alumno: este es el registro,
                    no hay nada que confirmar.
                    {' '}{aplicados} aplicado(s), {guardados} guardado(s) esperando plan.
                </p>
            </div>

            {premiosQuery.isPending ? (
                <div className="bg-zinc-900 border border-zinc-800 rounded-2xl p-6 flex justify-center">
                    <div className="animate-spin rounded-full h-6 w-6 border-4 border-orange-500 border-t-transparent"></div>
                </div>
            ) : premiosQuery.isError ? (
                <p className="rounded-2xl border border-red-500/40 bg-red-500/10 px-4 py-3 text-sm text-red-200">
                    {mensajeDeError(premiosQuery.error, 'No pudimos cargar los premios por ciclo.')}
                </p>
            ) : premios.length === 0 ? (
                <p className="rounded-2xl border border-zinc-800 bg-zinc-900/60 px-4 py-6 text-sm text-zinc-400">
                    Todavía no se aplicó ningún premio por ciclo en este box. Se calculan al
                    cerrar el ciclo de facturación de cada alumno que trajo referidos.
                </p>
            ) : (
                <div className="space-y-3">
                    {premios.map((fila) => {
                        const etiqueta = etiquetaPremioCiclo(fila);
                        const aplicado = Boolean(fila.aplicado_en);
                        return (
                            <article key={fila.id}
                                data-testid={`premio-tramo-${fila.id}`}
                                className="rounded-2xl border border-zinc-800 bg-zinc-900 p-4 sm:p-5">
                                <div className="flex flex-col sm:flex-row sm:items-start sm:justify-between gap-3">
                                    <div>
                                        <p className="text-sm font-bold text-zinc-100">
                                            {fila.alumno_nombre}
                                            <span className="ml-2 text-xs font-normal text-zinc-500">{fila.alumno_correo}</span>
                                        </p>
                                        <p className="text-[13px] text-zinc-300 mt-1">
                                            {fila.referidos_convertidos} referido(s) en su ciclo
                                            {fila.es_consuelo
                                                ? ' · sin tramo alcanzado · descuento por traer referidos'
                                                : ` · tramo de ${fila.umbral_referidos}`}
                                            {' · '}{fila.ciclo_inicio} a {fila.ciclo_fin}
                                        </p>
                                    </div>
                                    <span className={`self-start rounded-full border px-2.5 py-1 text-[11px] font-bold ${aplicado
                                        ? 'border-green-500/30 bg-green-500/10 text-green-300'
                                        : fila.estado === 'rechazado'
                                            ? 'border-zinc-700 bg-zinc-800 text-zinc-400'
                                            : fila.estado === 'confirmado'
                                                ? 'border-amber-500/30 bg-amber-500/10 text-amber-300'
                                                : 'border-zinc-700 bg-zinc-800 text-zinc-300'}`}>
                                        {etiqueta}
                                    </span>
                                </div>

                                <div className="mt-3 rounded-xl border border-zinc-800 bg-zinc-950/60 px-3.5 py-3">
                                    <p className="text-[11px] font-semibold uppercase tracking-wide text-zinc-500">Premio</p>
                                    <p className="text-sm font-bold text-orange-300 mt-1">{fila.premio_texto}</p>
                                    <p className="text-[11.5px] text-zinc-500 mt-1">
                                        Ciclo cerrado el {formatearFecha(fila.fecha_deteccion)}
                                        {aplicado && ` · Aplicado el ${formatearFecha(fila.aplicado_en)}`}
                                    </p>
                                    {!aplicado && fila.estado === 'confirmado' && (
                                        <p className="mt-2 rounded-lg border border-amber-500/30 bg-amber-500/10 px-2.5 py-1.5 text-[11.5px] text-amber-200">
                                            Guardado: se aplicará solo en la primera corrida en que
                                            el alumno tenga un plan vigente.
                                        </p>
                                    )}
                                </div>
                            </article>
                        );
                    })}
                </div>
            )}
        </section>
    );
};

export default PremiosTramoCiclo;

