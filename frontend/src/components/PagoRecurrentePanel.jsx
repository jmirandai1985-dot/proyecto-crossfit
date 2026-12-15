import React, { useMemo, useState } from 'react';
import {
    SIN_DATOS, useAlumnosParaRecurrente, useCancelarPagoRecurrente,
    usePlanes, useSuscripcionesRecurrentes,
} from '../hooks/queries';
import { fechaSolaAInstante, fmtFechaChile, toChileFechaStr } from '../utils/fecha';

/**
 * Pestaña "Pago recurrente" del padrón (Admin → Alumnos).
 *
 * Qué muestra: los alumnos **con cobro automático** de Mercado Pago, es decir una
 * suscripción CON `mp_preapproval_id`, sin importar su `estado`: `pendiente` (MP
 * todavía no autorizó), `activo` o `vencido` (se le pasó el periodo) son cobros
 * automáticos iguales y el admin tiene que poder cancelarlos. El listado llega ya
 * filtrado por el SERVIDOR —`GET /suscripciones?recurrente=true` (hallazgo #9)— y
 * los nombres se cruzan con `GET /usuarios` (una sola consulta, sólo mientras la
 * pestaña está abierta).
 *
 * En el cliente queda UNA sola exclusión: `mp_estado` `cancelled`/`paused` (el alumno
 * ya cortó el débito en MP). El servidor no filtra por `mp_estado` y la caché puede
 * ser anterior a un webhook, así que se vuelve a mirar acá.
 *
 * Qué hace el botón: `POST /suscripciones/{id}/cancelar-recurrente`, que sólo le pide a
 * MP que deje de cobrar el mes siguiente. **No da de baja al alumno ni le quita el
 * acceso**: conserva el periodo que ya pagó. El `estado` de la suscripción lo escribe
 * el webhook de MP (`procesar_preapproval`), no esta pantalla.
 *
 * El banner de éxito dice hasta cuándo conserva el acceso el alumno —la
 * `fecha_expiracion` de su fila, o sea su último día pagado— y que no habrá cobros
 * posteriores (hallazgo #19). La respuesta del endpoint NO trae la fecha del próximo
 * cobro ni el vencimiento, por eso se usa la que ya está en pantalla.
 *
 * El mensaje de confirmación del navegador lo dice con todas las letras porque el
 * admin tiene que entender que NO está dando de baja a nadie.
 */
const AVISO_ACCESO = 'El alumno conserva su acceso hasta que termine el periodo pagado';

// Estados de MP que significan "ya no cobra": el alumno canceló o pausó el débito.
// Desde que una cancelación NO pasa la fila a `inactiva` (conserva el periodo
// pagado), `mp_estado` es lo que dice si el cobro automático sigue vivo.
const MP_SIN_COBRO_AUTOMATICO = new Set(['cancelled', 'paused']);

/**
 * Fecha de acceso en `dd/mm/yyyy` del día CHILENO de `fecha` ('' si no hay fecha).
 *
 * `fmtFechaChile` (el resto de la pestaña) usa `Intl` con `es-CL`, que devuelve
 * `dd-mm-aaaa`; acá el mensaje se lee con barras, así que se toma el día chileno
 * (`toChileFechaStr`, 'YYYY-MM-DD' en America/Santiago) y se reordena. Las fechas
 * "solas" se anclan a mediodía UTC antes de convertir, igual que `fmtFechaChile`:
 * sin eso la conversión a Chile las corre un día.
 */
const fechaAccesoChile = (fecha) => {
    if (!fecha) return '';
    const instante = fechaSolaAInstante(fecha);
    if (Number.isNaN(instante.getTime())) return '';
    const chile = toChileFechaStr(instante);
    if (!chile) return '';
    const [anio, mes, dia] = chile.split('-');
    return `${dia}/${mes}/${anio}`;
};

/**
 * Banner de éxito al cancelar el cobro automático (hallazgo #19).
 *
 * `POST /suscripciones/{id}/cancelar-recurrente` devuelve
 * `{ok, mensaje, suscripcion_id, mp_preapproval_id, mp_estado}`: **no** trae la fecha
 * del próximo cobro ni el vencimiento, así que la fecha de acceso sale de la fila que
 * ya está en pantalla —`fecha_expiracion`, el último día pagado del alumno—. El texto
 * dice hasta cuándo conserva el acceso y que no habrá cobros posteriores; sin fecha,
 * el mensaje va solo, sin inventar ninguna.
 */
const mensajeCancelado = (fila) => {
    const vence = fechaAccesoChile(fila?.fecha_expiracion);
    if (!vence) return 'Cobro automático cancelado';
    return `Cobro automático cancelado. ${fila.nombre} conserva su acceso hasta el `
        + `${vence}. No habrá cobros posteriores.`;
};

const PagoRecurrentePanel = ({ habilitado = true }) => {
    const { data: suscripcionesData, isPending: cargando } = useSuscripcionesRecurrentes();
    const { data: alumnosData } = useAlumnosParaRecurrente(habilitado);
    // Catálogo COMPLETO de planes (activos e inactivos): acá solo se resuelve
    // el nombre del plan de cada suscripción.
    const { data: planesData } = usePlanes();
    const cancelarRecurrente = useCancelarPagoRecurrente();

    const [busqueda, setBusqueda] = useState('');
    // `{ tipo: 'ok' | 'error', texto }`: el mismo banner sirve para las dos cosas.
    const [mensaje, setMensaje] = useState(null);
    // Qué fila está esperando a MP (el botón se deshabilita sólo en esa).
    const [cancelandoId, setCancelandoId] = useState(null);

    const planes = planesData ?? SIN_DATOS;
    const alumnosPorId = useMemo(() => {
        const mapa = new Map();
        (alumnosData ?? SIN_DATOS).forEach((alumno) => mapa.set(alumno.id, alumno));
        return mapa;
    }, [alumnosData]);

    // "Cobro automático" = suscripción CON `mp_preapproval_id` (eso ya lo filtró el
    // servidor con `?recurrente=true`) y SIN cancelación/pausa en MP (`mp_estado`).
    // NO se mira `estado`: `pendiente` (MP todavía no autorizó) y `vencido` (se le
    // pasó el periodo) también son cobros automáticos y antes quedaban afuera porque
    // se filtraba `estado === 'activo'`. El `mp_estado` se vuelve a mirar acá porque
    // la caché puede ser anterior a un webhook.
    const filas = useMemo(
        () => (suscripcionesData ?? SIN_DATOS)
            .filter((s) => Boolean(s.mp_preapproval_id)
                && !MP_SIN_COBRO_AUTOMATICO.has(
                    String(s.mp_estado || '').trim().toLowerCase()))
            .map((s) => {
                const alumno = alumnosPorId.get(s.usuario_id);
                const plan = planes.find((p) => p.id === s.plan_id);
                return {
                    ...s,
                    nombre: alumno?.nombre || `Alumno #${s.usuario_id}`,
                    correo: alumno?.correo || '',
                    plan: plan ? plan.nombre : `Plan ID ${s.plan_id}`,
                };
            }),
        [suscripcionesData, alumnosPorId, planes],
    );

    const texto = busqueda.trim().toLowerCase();
    const visibles = texto
        ? filas.filter((f) => `${f.nombre} ${f.correo}`.toLowerCase().includes(texto))
        : filas;

    const handleCancelar = async (fila) => {
        if (!window.confirm(`${AVISO_ACCESO}. ¿Cancelar el cobro automático de ${fila.nombre}?`)) {
            return;
        }
        setMensaje(null);
        setCancelandoId(fila.id);
        try {
            await cancelarRecurrente.mutateAsync(fila.id);
            // El banner dice hasta cuándo conserva el acceso el alumno y que no habrá
            // cobros posteriores. La fecha sale de la FILA (`fecha_expiracion`), no de
            // la respuesta: el endpoint no devuelve el próximo cobro ni el vencimiento.
            setMensaje({ tipo: 'ok', texto: mensajeCancelado(fila) });
        } catch (error) {
            console.error('Error al cancelar el cobro automático:', error);
            // El backend explica qué pasó (409 sin cobro automático, 502 si MP no
            // confirma y NO se tocó nada, 503 pasarela apagada).
            setMensaje({
                tipo: 'error',
                texto: error?.response?.data?.detail
                    || 'No se pudo cancelar el cobro automático. Intenta nuevamente.',
            });
        } finally {
            setCancelandoId(null);
        }
    };

    return (
        <div className="bg-zinc-900 rounded-lg shadow overflow-hidden" data-testid="pago-recurrente">
            <div className="px-6 py-4 border-b border-zinc-800">
                <h2 className="text-lg font-bold text-zinc-100">Pago recurrente</h2>
                <p className="text-sm text-zinc-400 mt-1">
                    Alumnos con cobro automático en Mercado Pago. Cancelarlo corta
                    el próximo cobro: {AVISO_ACCESO.toLowerCase()}.
                </p>
                <input
                    type="text"
                    value={busqueda}
                    onChange={(e) => setBusqueda(e.target.value)}
                    placeholder="Buscar alumno por nombre o correo..."
                    aria-label="Buscar alumno con pago recurrente"
                    data-testid="buscar-pago-recurrente"
                    className="mt-3 w-full px-4 py-2 border border-zinc-700 rounded-lg focus:outline-none focus:ring-2 focus:ring-orange-500 bg-zinc-800 text-zinc-100 placeholder:text-zinc-500"
                />
            </div>

            {mensaje && (
                <p
                    role="status"
                    data-testid="mensaje-pago-recurrente"
                    className={`mx-6 mt-4 rounded-lg border px-4 py-3 text-sm font-medium ${mensaje.tipo === 'ok'
                        ? 'border-emerald-500/40 bg-emerald-500/10 text-emerald-300'
                        : 'border-red-500/40 bg-red-500/10 text-red-300'}`}
                >
                    {mensaje.texto}
                </p>
            )}

            {cargando ? (
                <p className="px-6 py-8 text-center text-zinc-400">Cargando cobros automáticos...</p>
            ) : visibles.length === 0 ? (
                <p
                    className="px-6 py-8 text-center text-zinc-400"
                    data-testid="sin-pago-recurrente"
                >
                    {filas.length === 0
                        ? 'Todavía no hay alumnos con cobro automático.'
                        : 'Ningún alumno coincide con la búsqueda.'}
                </p>
            ) : (
                <ul className="divide-y divide-zinc-800">
                    {visibles.map((fila) => (
                        <li
                            key={fila.id}
                            className="px-6 py-4 flex flex-wrap items-center justify-between gap-3"
                            data-testid={`fila-pago-recurrente-${fila.id}`}
                        >
                            <div className="min-w-0">
                                <p className="font-medium text-zinc-100 truncate">{fila.nombre}</p>
                                <p className="text-sm text-zinc-400 truncate">
                                    {fila.correo || 'sin correo'} · {fila.plan}
                                </p>
                                <p className="text-xs text-zinc-500 mt-1">
                                    Vence: {fmtFechaChile(fila.fecha_expiracion) || '—'}
                                    {fila.mp_estado ? ` · Mercado Pago: ${fila.mp_estado}` : ''}
                                </p>
                            </div>
                            <button
                                type="button"
                                onClick={() => handleCancelar(fila)}
                                disabled={cancelandoId === fila.id}
                                data-testid={`btn-cancelar-recurrente-${fila.id}`}
                                className="px-4 py-2 bg-red-600 text-white rounded-lg hover:bg-red-700 transition-colors font-medium text-sm disabled:opacity-50 disabled:cursor-not-allowed"
                            >
                                {cancelandoId === fila.id ? 'Cancelando...' : 'Cancelar pago recurrente'}
                            </button>
                        </li>
                    ))}
                </ul>
            )}
        </div>
    );
};

export default PagoRecurrentePanel;

