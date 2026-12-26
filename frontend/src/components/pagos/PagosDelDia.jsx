import React from 'react';
import { useNavigate } from 'react-router-dom';
import {
    ArrowRight, Banknote, CreditCard, Landmark, RefreshCw,
} from 'lucide-react';
import { usePagosDelDia } from '../../hooks/queries';
import AvisoCarga from '../AvisoCarga';
import { resumenPagosDelDia } from '../../utils/pagosDelDia';
import { fmtFechaChile } from '../../utils/fecha';

/**
 * "Pagos del día": TODOS los cobros aprobados y pendientes del día (membresías y
 * Bazar), cada uno con su alumno, su monto y CÓMO se pagó.
 *
 * Lo monta la pantalla `/admin/pagos-del-dia` (lista completa). El destino de la
 * campana `plan_pagado_online` es esa pantalla.
 *
 * MOBILE FIRST: en el celular, una TARJETA por cobro; desde 768 px, una TABLA con
 * las mismas columnas. Las dos pintan los mismos datos y en el mismo orden: el
 * ALUMNO primero, después el plan/producto con el monto, y luego el medio de pago
 * y quién lo cargó, cada uno con su etiqueta visible y en tamaño normal (el medio
 * de pago ya no es una píldora de 11 px ni el alumno una línea gris chica).
 *
 * Todo lo que se pinta viene calculado del backend (`services/pagos_del_dia.py`):
 * acá no se decide si un pago "está activo" ni se traduce el medio de pago; se
 * muestra la etiqueta que manda el backend (`medio_pago`, `cargado_por`, `canal`)
 * y sólo se colorea y se elige el ícono de la clave (`tipo_cobro_clave`). Sin dato
 * se pinta "—": nunca el valor crudo de Mercado Pago ("credit_card", "visa").
 */

const clp = (v) => `$${Number(v || 0).toLocaleString('es-CL')}`;
// Lo que se pinta cuando el backend no tiene el dato (nunca un texto inventado).
const SIN_DATO = '—';
// Columnas de la tabla de escritorio (>=768 px), en el orden acordado.
const COLUMNAS_TABLA = [
    'Alumno', 'Plan', 'Monto', 'Medio de pago', 'Cargado por',
    'Fecha', 'Hora', 'Origen', 'Categoría',
];

// Estado del COBRO: aprobado / pendiente / cancelado (texto de color).
// Sale de `estado_pago` = el estado REAL del pago (`pagos.estado`, traducido de
// Mercado Pago). `estado` (sin sufijo) es el estado del NEGOCIO —si el plan ya activó—.
const ESTADOS_PAGO = {
    aprobado: { label: 'Aprobado', clase: 'text-emerald-400' },
    pendiente: { label: 'Pendiente', clase: 'text-amber-300' },
    en_proceso: { label: 'En proceso', clase: 'text-amber-300' },
    cancelado: { label: 'Cancelado', clase: 'text-red-400' },
    rechazado: { label: 'Rechazado', clase: 'text-red-400' },
    reembolsado: { label: 'Reembolsado', clase: 'text-zinc-400' },
    expirado: { label: 'Expirado', clase: 'text-zinc-400' },
};

// Origen del cobro: "Membresía" (color de ACENTO; incluye planes y matrícula) o
// "Bazar" (color de WARNING; pedidos). El borde izquierdo de la tarjeta usa el mismo.
const ORIGENES = {
    membresia: { label: 'Membresía', etiqueta: 'text-indigo-300', borde: 'border-l-indigo-500' },
    bazar: { label: 'Bazar', etiqueta: 'text-amber-300', borde: 'border-l-amber-500' },
};
const ORIGEN_DEFAULT = ORIGENES.membresia;

// Ícono del medio de pago según la CLAVE que manda el backend
// (`tipo_cobro_clave`). El diseño pedía Tabler (`ti-credit-card`, `ti-building-bank`,
// `ti-cash`); este proyecto no tiene Tabler instalado, así que se usan los
// equivalentes de lucide-react que ya usa la app (no se agregan dependencias).
const ICONOS_TIPO = {
    tarjeta_credito: CreditCard,
    tarjeta_debito: CreditCard,
    cuenta_mp: CreditCard,
    transferencia: Landmark,
    efectivo: Banknote,
    canal: CreditCard,
};

const IconoTipo = ({ clave }) => {
    const Icono = ICONOS_TIPO[clave] || CreditCard;
    return <Icono className="h-3.5 w-3.5" aria-hidden="true" />;
};

// Un campo de la ficha del cobro: la ETIQUETA visible arriba y el valor debajo,
// en tamaño normal. No es una píldora ni gris chico: el admin tiene que poder
// leer "Medio de pago: Tarjeta de crédito" de un vistazo.
const Campo = ({ etiqueta, testid, children }) => (
    <div className="min-w-0">
        <p className="text-xs font-semibold text-zinc-400">{etiqueta}</p>
        <div className="mt-0.5 text-sm text-zinc-100" data-testid={testid}>
            {children}
        </div>
    </div>
);

// Lo que la tarjeta y la tabla pintan de cada cobro. Todo sale del backend:
// `medio_pago` y `cargado_por` ya vienen como etiquetas legibles (o null), y
// `canal` es "Mercado Pago" / "Cobro manual" — nunca el valor crudo.
const datosDe = (p) => ({
    estado: ESTADOS_PAGO[p.estado_pago] || {
        label: p.estado_pago || SIN_DATO,
        clase: 'text-zinc-400',
    },
    origen: ORIGENES[p.origen] || ORIGEN_DEFAULT,
    producto: p.producto || p.origen_detalle || p.plan || 'Sin detalle',
    medio: p.medio_pago || SIN_DATO,
    cargadoPor: p.cargado_por || SIN_DATO,
    canal: p.canal || SIN_DATO,
    fecha: fmtFechaChile(p.fecha) || SIN_DATO,
    hora: p.hora || SIN_DATO,
});


const PagosDelDia = ({ maxFilas = null, mostrarEnlace = false }) => {
    const navigate = useNavigate();
    const { data, isPending, isFetching, isError, refetch } = usePagosDelDia();
    // Encabezado: cantidad y total del DÍA (los manda el backend en `resumen`) y la
    // lista completa. La MISMA función alimenta la tarjeta "Ingresos de hoy", así
    // que ambas cifras no pueden discrepar (`utils/pagosDelDia`).
    const { pagos, cantidad, totalClp } = resumenPagosDelDia(data);
    const visibles = maxFilas === null ? pagos : pagos.slice(0, maxFilas);
    const ocultos = pagos.length - visibles.length;

    // Ficha/historial del alumno: se abre EN EL PADRÓN con deep-link. NO existe
    // `/admin/alumnos/:id`; `?alumno_id=` es lo que lee `Alumnos.jsx` para abrir
    // la ficha unificada (mismo patrón que PanelAlumnosPrueba y la campana).
    const irAFicha = (alumnoId) => {
        if (!alumnoId) return;
        navigate(`/admin/alumnos?alumno_id=${alumnoId}`);
    };

    return (
        <div
            className="bg-zinc-900 rounded-lg shadow p-5 border-l-4 border-orange-600"
            data-testid="pagos-del-dia"
        >
            <div className="flex flex-wrap items-start justify-between gap-3">
                <div>
                    <p className="text-xs font-bold text-zinc-400 uppercase tracking-wide">
                        Pagos del día
                    </p>
                    <p className="text-[11.5px] text-zinc-500" data-testid="pagos-del-dia-resumen">
                        {cantidad} {cantidad === 1 ? 'cobro' : 'cobros'} · total {clp(totalClp)}
                    </p>
                </div>
                <button
                    type="button"
                    onClick={() => refetch()}
                    disabled={isFetching}
                    className="inline-flex items-center gap-1.5 rounded-lg border border-zinc-700 px-3 py-1.5 text-[12px] font-semibold text-zinc-300 transition hover:border-orange-500 hover:text-orange-400 disabled:opacity-50"
                >
                    <RefreshCw className={`h-3.5 w-3.5 ${isFetching ? 'animate-spin' : ''}`}
                        aria-hidden="true" />
                    Actualizar
                </button>
            </div>

            <AvisoCarga
                secciones={isError ? ['los pagos del día'] : []}
                variante="oscura"
                testid="aviso-pagos-del-dia"
                onReintentar={() => refetch()}
            />

            {/* La lista NO lleva cajas de resumen: la cantidad y el total viven en el
                encabezado ("N cobros · total $X") y en la tarjeta "Ingresos de hoy". */}

            {isPending && pagos.length === 0 ? (
                <div className="mt-4 space-y-2" aria-hidden="true">
                    {[0, 1, 2].map((i) => (
                        <div key={i} className="h-12 rounded-lg bg-zinc-800/60 animate-pulse" />
                    ))}
                </div>
            ) : pagos.length === 0 ? (
                <p className="mt-4 text-sm text-zinc-500" data-testid="pagos-del-dia-vacio">
                    Todavía no hay pagos hoy.
                </p>
            ) : (
                <div className="mt-4 space-y-4 md:hidden" data-testid="pagos-del-dia-lista">
                    {visibles.map((p) => {
                        const d = datosDe(p);
                        // Sin `alumno_id` no hay ficha a la que ir: la tarjeta NO es clicable.
                        const clicable = Boolean(p.alumno_id);
                        const abrirFicha = () => irAFicha(p.alumno_id);
                        return (
                            <div
                                key={p.pago_id}
                                data-testid={`pago-del-dia-${p.pago_id}`}
                                {...(clicable ? {
                                    role: 'button',
                                    tabIndex: 0,
                                    onClick: abrirFicha,
                                    onKeyDown: (e) => {
                                        if (e.key === 'Enter' || e.key === ' ') {
                                            e.preventDefault();
                                            abrirFicha();
                                        }
                                    },
                                    'aria-label': `Abrir la ficha de ${p.nombre}`,
                                    title: `Abrir la ficha de ${p.nombre}`,
                                } : {})}
                                className={`rounded-xl border-y-[0.5px] border-r-[0.5px] border-l-[3px] border-zinc-700 ${d.origen.borde} bg-zinc-900 px-[22px] py-[20px]${clicable
                                    ? ' cursor-pointer transition hover:border-zinc-500 hover:bg-zinc-800/60 focus:outline-none focus:ring-2 focus:ring-sky-500'
                                    : ''}`}
                            >
                                {/* 1. ALUMNO: primera línea, en negrita. */}
                                <p className="text-sm font-bold text-zinc-100">{p.nombre}</p>

                                {/* 2. Plan (o producto del Bazar) y monto. */}
                                <div className="mt-1 flex items-start justify-between gap-3">
                                    <p className="min-w-0 text-sm text-zinc-200">{d.producto}</p>
                                    <div className="shrink-0 text-right">
                                        <p className="text-sm font-bold text-zinc-100">
                                            {clp(p.monto_clp)}
                                        </p>
                                        <p className={`text-xs font-semibold ${d.estado.clase}`}>
                                            {d.estado.label}
                                        </p>
                                    </div>
                                </div>

                                {/* 3. Medio de pago y Cargado por: dos campos con su
                                    etiqueta visible, en tamaño normal (no píldora). */}
                                <div className="mt-3 grid grid-cols-1 gap-3 sm:grid-cols-2">
                                    <Campo etiqueta="Medio de pago" testid="pago-del-dia-medio-pago">
                                        <span className="inline-flex items-center gap-1.5">
                                            <IconoTipo clave={p.tipo_cobro_clave} />
                                            {d.medio}
                                        </span>
                                    </Campo>
                                    <Campo etiqueta="Cargado por" testid="pago-del-dia-cargado-por">
                                        {d.cargadoPor}
                                    </Campo>
                                </div>

                                {/* 4. Fecha, hora y origen (el canal legible). */}
                                <p className="mt-3 text-sm text-zinc-300">
                                    {d.fecha} · {d.hora} · {d.canal}
                                </p>

                                {/* 5. Categoría (Membresía / Bazar) como etiqueta. */}
                                <p className="mt-2">
                                    <span className={`inline-flex items-center rounded-full border border-zinc-700 px-2.5 py-0.5 text-xs font-semibold ${d.origen.etiqueta}`}>
                                        {d.origen.label}
                                    </span>
                                </p>
                            </div>
                        );
                    })}
                </div>
            )}

            {/* Escritorio (>=768 px): la MISMA lista como TABLA, con las columnas
                en el orden acordado. El encabezado es visible y del mismo tamaño y
                color que el alumno y el monto (text-sm text-zinc-100). */}
            {pagos.length > 0 && (
                <div className="mt-4 hidden md:block" data-testid="pagos-del-dia-tabla">
                    <div className="overflow-x-auto rounded-lg border border-zinc-800">
                        <table className="min-w-full">
                            <thead className="bg-zinc-800/60">
                                <tr className="text-left text-sm text-zinc-100">
                                    {COLUMNAS_TABLA.map((columna) => (
                                        <th key={columna} scope="col"
                                            className="whitespace-nowrap px-3 py-2 font-semibold">
                                            {columna}
                                        </th>
                                    ))}
                                </tr>
                            </thead>
                            <tbody>
                                {visibles.map((p) => {
                                    const d = datosDe(p);
                                    const clicable = Boolean(p.alumno_id);
                                    const abrirFicha = () => irAFicha(p.alumno_id);
                                    return (
                                        <tr
                                            key={p.pago_id}
                                            data-testid={`pago-del-dia-fila-${p.pago_id}`}
                                            {...(clicable ? {
                                                role: 'button',
                                                tabIndex: 0,
                                                onClick: abrirFicha,
                                                onKeyDown: (e) => {
                                                    if (e.key === 'Enter' || e.key === ' ') {
                                                        e.preventDefault();
                                                        abrirFicha();
                                                    }
                                                },
                                                'aria-label': `Abrir la ficha de ${p.nombre}`,
                                                title: `Abrir la ficha de ${p.nombre}`,
                                            } : {})}
                                            className={`border-t border-zinc-800${clicable
                                                ? ' cursor-pointer transition hover:bg-zinc-800/60 focus:outline-none focus:ring-2 focus:ring-sky-500'
                                                : ''}`}
                                        >
                                            <td className="px-3 py-2 text-sm font-bold text-zinc-100">
                                                {p.nombre}
                                            </td>
                                            <td className="px-3 py-2 text-sm text-zinc-200">
                                                {d.producto}
                                            </td>
                                            <td className="px-3 py-2 text-sm font-bold text-zinc-100">
                                                {clp(p.monto_clp)}
                                            </td>
                                            <td className="px-3 py-2 text-sm text-zinc-300"
                                                data-testid="pago-del-dia-tabla-medio-pago">
                                                <span className="inline-flex items-center gap-1.5">
                                                    <IconoTipo clave={p.tipo_cobro_clave} />
                                                    {d.medio}
                                                </span>
                                            </td>
                                            <td className="px-3 py-2 text-sm text-zinc-300"
                                                data-testid="pago-del-dia-tabla-cargado-por">
                                                {d.cargadoPor}
                                            </td>
                                            <td className="whitespace-nowrap px-3 py-2 text-sm text-zinc-300">
                                                {d.fecha}
                                            </td>
                                            <td className="px-3 py-2 text-sm text-zinc-300">
                                                {d.hora}
                                            </td>
                                            <td className="px-3 py-2 text-sm text-zinc-300">
                                                {d.canal}
                                            </td>
                                            <td className="px-3 py-2 text-sm">
                                                <span className={`font-semibold ${d.origen.etiqueta}`}>
                                                    {d.origen.label}
                                                </span>
                                            </td>
                                        </tr>
                                    );
                                })}
                            </tbody>
                        </table>
                    </div>
                </div>
            )}

            {mostrarEnlace && pagos.length > 0 && (
                <button
                    type="button"
                    onClick={() => navigate('/admin/pagos-del-dia')}
                    className="mt-3 inline-flex items-center gap-1.5 text-[12.5px] font-semibold text-orange-400 transition hover:text-orange-300"
                    data-testid="pagos-del-dia-ver-todos"
                >
                    {ocultos > 0
                        ? `Ver los ${pagos.length} pagos del día`
                        : 'Ver pantalla completa'}
                    <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
                </button>
            )}
        </div>
    );
};

export default PagosDelDia;
