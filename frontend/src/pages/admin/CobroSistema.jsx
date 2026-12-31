import React, { useEffect, useRef, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import {
    CircleAlert, CircleCheck, Landmark, Loader2, ReceiptText, ShieldAlert,
} from 'lucide-react';
import Layout from '../../components/Layout';
import {
    useAnularPagoSistema, useCobroSistemaConfig, useCobroSistemaPagos,
    useGuardarCobroSistema, useRegistrarPagoSistema,
} from '../../hooks/queries';
import { fmtFechaChile, horaChileStr } from '../../utils/fecha';
import { formatCLP } from '../../utils/formato';
import {
    errorConfig, estadoPago, etiquetaEstado, formDesdeConfig,
    formularioVacio, hayCambios, payloadConfig, textoPeriodo,
} from '../../utils/cobroSistema';

/**
 * Pantalla privada "Cobro del sistema" (/admin/cobro-sistema).
 *
 * Es la mensualidad que el box le paga al dueño del sistema. El backend
 * (`/api/v1/cobro-sistema`) responde SÓLO al dueño del sistema (`config` y
 * `pagos`); al resto de los admins les da 403, así que la pantalla muestra
 * "No tienes acceso" sin romper (el hook va con `retry: false`).
 *
 * Mobile first: una columna, tarjetas zinc sobre el fondo del panel. Sin
 * emojis: los iconos son de lucide-react. Los campos de datos de transferencia
 * arrancan VACÍOS (el dueño los escribe acá; no hay datos de ejemplo).
 */

/** Mensaje legible de un error de la API (un 422 de FastAPI puede traer lista). */
const detalleDeError = (err) => {
    const detalle = err?.response?.data?.detail;
    if (typeof detalle === 'string') return detalle;
    if (Array.isArray(detalle)) {
        const lineas = detalle.map((e) => {
            const campo = (e.loc || []).filter((p) => p !== 'body').join('.');
            const msg = String(e.msg || '').replace(/^Value error, /, '');
            return campo ? `${campo}: ${msg}` : msg;
        });
        if (lineas.length) return lineas.join(' · ');
    }
    return 'No se pudo completar la acción. Inténtalo de nuevo.';
};

// Campos de "Datos de transferencia": etiqueta visible y largo máximo de la
// columna del backend (la validación del servidor usa el mismo máximo).
const CAMPOS_TRANSFERENCIA = [
    { campo: 'banco', etiqueta: 'Banco', max: 100, tipo: 'text' },
    { campo: 'tipo_cuenta', etiqueta: 'Tipo de cuenta', max: 50, tipo: 'text' },
    { campo: 'numero_cuenta', etiqueta: 'Número de cuenta', max: 50, tipo: 'text' },
    { campo: 'titular', etiqueta: 'Titular', max: 120, tipo: 'text' },
    { campo: 'rut', etiqueta: 'RUT', max: 20, tipo: 'text' },
    { campo: 'correo', etiqueta: 'Correo', max: 200, tipo: 'email' },
];

const Aviso = ({ tipo, children }) => (
    <div
        role={tipo === 'error' ? 'alert' : 'status'}
        data-testid="cobro-aviso"
        className={`flex items-start gap-2 rounded-xl border px-4 py-3 text-sm font-medium ${tipo === 'error'
            ? 'border-red-700 bg-red-900/30 text-red-200'
            : 'border-emerald-700 bg-emerald-900/30 text-emerald-200'}`}
    >
        {tipo === 'error'
            ? <CircleAlert className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
            : <CircleCheck className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />}
        <span>{children}</span>
    </div>
);

const CobroSistema = () => {
    const navigate = useNavigate();
    const configQuery = useCobroSistemaConfig();
    const pagosQuery = useCobroSistemaPagos({ enabled: configQuery.isSuccess });
    const guardar = useGuardarCobroSistema();
    const registrar = useRegistrarPagoSistema();
    const anular = useAnularPagoSistema();

    const [form, setForm] = useState(formularioVacio);
    const [aviso, setAviso] = useState({ tipo: '', texto: '' });
    const [ocupado, setOcupado] = useState('');
    // El formulario se rellena UNA vez, cuando llega la primera respuesta: un
    // refetch en segundo plano no puede pisar lo que el dueño está escribiendo.
    const rellenado = useRef(false);

    const config = configQuery.data || null;

    useEffect(() => {
        if (!config || rellenado.current) return;
        rellenado.current = true;
        setForm(formDesdeConfig(config));
    }, [config]);

    if (configQuery.isPending) {
        return (
            <Layout>
                <div className="flex h-96 items-center justify-center">
                    <Loader2 className="h-10 w-10 animate-spin text-orange-500" aria-hidden="true" />
                </div>
            </Layout>
        );
    }

    if (configQuery.isError) {
        const prohibido = configQuery.error?.response?.status === 403;
        return (
            <Layout>
                <div className="mx-auto max-w-md rounded-2xl border border-zinc-800 bg-zinc-900 p-6 text-center"
                    data-testid="cobro-sin-acceso">
                    <span className="mx-auto flex h-14 w-14 items-center justify-center rounded-full bg-orange-500/10 text-orange-400">
                        <ShieldAlert className="h-7 w-7" aria-hidden="true" />
                    </span>
                    <h1 className="mt-4 text-xl font-bold text-zinc-100">No tienes acceso</h1>
                    <p className="mt-2 text-sm text-zinc-400">
                        {prohibido
                            ? 'Esta pantalla es sólo para el dueño del sistema.'
                            : 'No pudimos cargar la configuración del cobro del sistema. Revisa tu conexión e inténtalo de nuevo.'}
                    </p>
                    <div className="mt-5 flex flex-col gap-2 sm:flex-row sm:justify-center">
                        {!prohibido && (
                            <button
                                type="button"
                                onClick={() => configQuery.refetch()}
                                data-testid="cobro-reintentar"
                                className="rounded-xl border border-zinc-700 px-4 py-2.5 text-sm font-semibold text-zinc-200 transition-colors hover:border-zinc-600"
                            >
                                Reintentar
                            </button>
                        )}
                        <button
                            type="button"
                            onClick={() => navigate('/admin/dashboard')}
                            className="rounded-xl bg-orange-500 px-4 py-2.5 text-sm font-bold text-white transition-colors hover:bg-orange-600"
                        >
                            Ir al panel
                        </button>
                    </div>
                </div>
            </Layout>
        );
    }

    const cambios = hayCambios(form, config);
    const problema = errorConfig(form);
    const pagos = pagosQuery.data?.pagos || [];

    const cambiar = (campo) => (valor) => {
        setForm((actual) => ({ ...actual, [campo]: valor }));
        setAviso({ tipo: '', texto: '' });
    };

    const guardarConfig = async (evento) => {
        evento?.preventDefault();
        if (problema) {
            setAviso({ tipo: 'error', texto: problema });
            return;
        }
        setAviso({ tipo: '', texto: '' });
        setOcupado('guardar');
        try {
            const guardada = await guardar.mutateAsync(payloadConfig(form));
            // El formulario queda igual a lo que devolvió el servidor (ya
            // normalizado): así "Guardar" se deshabilita solo.
            setForm(formDesdeConfig(guardada));
            setAviso({ tipo: 'exito', texto: 'Cambios guardados.' });
        } catch (err) {
            setAviso({ tipo: 'error', texto: detalleDeError(err) });
        } finally {
            setOcupado('');
        }
    };

    const registrarPago = async (periodo) => {
        setAviso({ tipo: '', texto: '' });
        setOcupado(`pago:${periodo}`);
        try {
            // El monto del pago es el de la config (el backend acepta monto_clp null).
            await registrar.mutateAsync({ periodo, monto_clp: config?.monto_clp ?? null });
        } catch (err) {
            setAviso({ tipo: 'error', texto: detalleDeError(err) });
        } finally {
            setOcupado('');
        }
    };

    const anularPago = async (periodo) => {
        const etiqueta = textoPeriodo(periodo);
        const confirmado = window.confirm(
            `¿Anular el pago registrado de ${etiqueta}? El mes vuelve a quedar pendiente.`);
        if (!confirmado) return;
        setAviso({ tipo: '', texto: '' });
        setOcupado(`anular:${periodo}`);
        try {
            await anular.mutateAsync(periodo);
        } catch (err) {
            setAviso({ tipo: 'error', texto: detalleDeError(err) });
        } finally {
            setOcupado('');
        }
    };

    return (
        <Layout>
            <div className="mx-auto w-full max-w-2xl space-y-6 pb-10">
                <div className="flex items-start gap-3">
                    <span className="flex h-11 w-11 shrink-0 items-center justify-center rounded-full bg-orange-500/10 text-orange-400">
                        <Landmark className="h-5 w-5" aria-hidden="true" />
                    </span>
                    <div>
                        <h1 className="text-2xl font-bold text-zinc-100">Cobro del sistema</h1>
                        <p className="text-sm text-zinc-400">
                            Mensualidad que este box le paga al dueño del sistema.
                        </p>
                    </div>
                </div>

                {aviso.texto && <Aviso tipo={aviso.tipo}>{aviso.texto}</Aviso>}

                <form onSubmit={guardarConfig} className="space-y-6 rounded-2xl border border-zinc-800 bg-zinc-900 p-5">
                    <div className="flex items-center justify-between gap-4">
                        <div>
                            <p className="text-sm font-semibold text-zinc-100">Cobro activo</p>
                            <p className="text-xs text-zinc-500">
                                Encendido, el box ve el aviso cuando vence la mensualidad.
                            </p>
                        </div>
                        <button
                            type="button"
                            role="switch"
                            aria-checked={form.activo}
                            aria-label="Cobro activo"
                            data-testid="cobro-activo"
                            onClick={() => cambiar('activo')(!form.activo)}
                            className={`relative inline-flex h-7 w-12 shrink-0 items-center rounded-full transition-colors ${form.activo ? 'bg-orange-500' : 'bg-zinc-700'}`}
                        >
                            <span className={`inline-block h-5 w-5 rounded-full bg-white transition-transform ${form.activo ? 'translate-x-6' : 'translate-x-1'}`} />
                        </button>
                    </div>

                    <div className="grid gap-4 sm:grid-cols-2">
                        <label className="block">
                            <span className="mb-1 block text-sm font-medium text-zinc-300">Día de cobro</span>
                            <input
                                type="number"
                                inputMode="numeric"
                                min={1}
                                max={31}
                                step={1}
                                value={form.dia_cobro}
                                onChange={(e) => cambiar('dia_cobro')(e.target.value)}
                                data-testid="cobro-dia"
                                className="w-full rounded-lg border border-zinc-700 bg-zinc-950 px-4 py-2.5 text-sm text-zinc-100 focus:border-orange-500 focus:ring-2 focus:ring-orange-500"
                            />
                            <span className="mt-1 block text-xs text-zinc-500">
                                Entre 1 y 31. En meses más cortos vence el último día del mes.
                            </span>
                        </label>
                        <label className="block">
                            <span className="mb-1 block text-sm font-medium text-zinc-300">Monto mensual (CLP)</span>
                            <input
                                type="number"
                                inputMode="numeric"
                                min={0}
                                step={1}
                                value={form.monto_clp}
                                onChange={(e) => cambiar('monto_clp')(e.target.value)}
                                placeholder="Sin monto"
                                data-testid="cobro-monto"
                                className="w-full rounded-lg border border-zinc-700 bg-zinc-950 px-4 py-2.5 text-sm text-zinc-100 focus:border-orange-500 focus:ring-2 focus:ring-orange-500"
                            />
                            <span className="mt-1 block text-xs text-zinc-500">
                                Vacío = sin monto definido.
                            </span>
                        </label>
                        <label className="block sm:col-span-2">
                            <span className="mb-1 block text-sm font-medium text-zinc-300">Cobrar desde</span>
                            <input
                                type="month"
                                value={form.desde_periodo}
                                onChange={(e) => cambiar('desde_periodo')(e.target.value)}
                                data-testid="cobro-desde"
                                className="w-full rounded-lg border border-zinc-700 bg-zinc-950 px-4 py-2.5 text-sm text-zinc-100 focus:border-orange-500 focus:ring-2 focus:ring-orange-500"
                            />
                            <span className="mt-1 block text-xs text-zinc-500">
                                Primer mes que se cobra, con formato YYYY-MM. Sin mes, el aviso no se muestra.
                            </span>
                        </label>
                    </div>

                    <div className="border-t border-zinc-800 pt-5">
                        <h2 className="text-sm font-semibold text-zinc-100">Datos de transferencia</h2>
                        <p className="text-xs text-zinc-500">
                            Lo que el box ve para transferir la mensualidad. Los cargas tú acá.
                        </p>
                        <div className="mt-3 grid gap-4 sm:grid-cols-2">
                            {CAMPOS_TRANSFERENCIA.map(({ campo, etiqueta, max, tipo }) => (
                                <label key={campo} className="block">
                                    <span className="mb-1 block text-sm font-medium text-zinc-300">{etiqueta}</span>
                                    <input
                                        type={tipo}
                                        value={form[campo]}
                                        onChange={(e) => cambiar(campo)(e.target.value)}
                                        maxLength={max}
                                        autoComplete="off"
                                        data-testid={`cobro-${campo}`}
                                        className="w-full rounded-lg border border-zinc-700 bg-zinc-950 px-4 py-2.5 text-sm text-zinc-100 focus:border-orange-500 focus:ring-2 focus:ring-orange-500"
                                    />
                                </label>
                            ))}
                        </div>
                    </div>

                    {problema && (
                        <p className="text-sm text-red-300" data-testid="cobro-error-local">{problema}</p>
                    )}
                    <button
                        type="submit"
                        disabled={!cambios || ocupado === 'guardar' || guardar.isPending || Boolean(problema)}
                        data-testid="cobro-guardar"
                        className="w-full rounded-xl bg-orange-500 py-3 text-sm font-bold text-white transition-colors hover:bg-orange-600 disabled:cursor-not-allowed disabled:opacity-50"
                    >
                        {guardar.isPending ? 'Guardando...' : 'Guardar'}
                    </button>
                </form>

                <section className="rounded-2xl border border-zinc-800 bg-zinc-900 p-5">
                    <div className="flex items-center gap-2">
                        <ReceiptText className="h-4 w-4 text-orange-400" aria-hidden="true" />
                        <h2 className="text-sm font-semibold text-zinc-100">Pagos</h2>
                    </div>
                    <p className="mt-1 text-xs text-zinc-500">
                        Últimos 12 meses desde "Cobrar desde". Registra el pago cuando lo recibas.
                    </p>
                    {pagosQuery.isPending ? (
                        <div className="flex justify-center py-6">
                            <Loader2 className="h-6 w-6 animate-spin text-orange-500" aria-hidden="true" />
                        </div>
                    ) : pagosQuery.isError ? (
                        <p className="mt-4 text-sm text-red-300" role="alert">
                            No se pudieron cargar los pagos. Inténtalo de nuevo.
                        </p>
                    ) : pagos.length === 0 ? (
                        <p className="mt-4 text-sm text-zinc-400" data-testid="cobro-pagos-vacio">
                            Todavía no hay meses para mostrar. Define "Cobrar desde" y guarda.
                        </p>
                    ) : (
                        <ul className="mt-4 divide-y divide-zinc-800">
                            {pagos.map((pago) => {
                                const estilo = estadoPago(pago.estado);
                                const pagado = pago.estado === 'pagado';
                                const trabajando = ocupado === `pago:${pago.periodo}`
                                    || ocupado === `anular:${pago.periodo}`;
                                return (
                                    <li key={pago.periodo}
                                        className="flex flex-wrap items-center justify-between gap-3 py-3"
                                        data-testid={`cobro-pago-${pago.periodo}`}>
                                        <div className="min-w-0">
                                            <p className="text-sm font-semibold text-zinc-100">
                                                {textoPeriodo(pago.periodo)}
                                            </p>
                                            <p className="text-xs text-zinc-500">
                                                {pago.monto_clp != null ? `${formatCLP(pago.monto_clp)} · ` : ''}
                                                {pagado && pago.pagado_en
                                                    ? `Pagado el ${fmtFechaChile(pago.pagado_en)} ${horaChileStr(pago.pagado_en)}`
                                                    : `Vence el ${fmtFechaChile(pago.vence_el)}`}
                                            </p>
                                        </div>
                                        <div className="flex items-center gap-2">
                                            <span
                                                data-testid={`cobro-estado-${pago.periodo}`}
                                                className={`rounded-full border px-2.5 py-1 text-xs font-semibold ${estilo.fondo} ${estilo.clase}`}
                                            >
                                                {etiquetaEstado(pago.estado)}
                                            </span>
                                            {pagado ? (
                                                <button
                                                    type="button"
                                                    onClick={() => anularPago(pago.periodo)}
                                                    disabled={trabajando || anular.isPending}
                                                    data-testid={`cobro-anular-${pago.periodo}`}
                                                    className="rounded-lg border border-red-500/40 px-3 py-1.5 text-xs font-semibold text-red-300 transition-colors hover:border-red-500 disabled:opacity-50"
                                                >
                                                    Anular
                                                </button>
                                            ) : (
                                                <button
                                                    type="button"
                                                    onClick={() => registrarPago(pago.periodo)}
                                                    disabled={trabajando || registrar.isPending}
                                                    data-testid={`cobro-registrar-${pago.periodo}`}
                                                    className="rounded-lg bg-orange-500 px-3 py-1.5 text-xs font-bold text-white transition-colors hover:bg-orange-600 disabled:opacity-50"
                                                >
                                                    Registrar pago
                                                </button>
                                            )}
                                        </div>
                                    </li>
                                );
                            })}
                        </ul>
                    )}
                </section>
            </div>
        </Layout>
    );
};

export default CobroSistema;

