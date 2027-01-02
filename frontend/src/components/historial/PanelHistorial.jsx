import React, { useState } from 'react';
import { useSearchParams } from 'react-router-dom';
// Fase 2 (Bloque 1): el panel sale de la caché compartida (`usePanelHistorial`), no de un
// `useEffect` con axios. Lo montan el alumno (`/alumno/mi-historial`) y la ficha del box.
import { usePanelHistorial, useMisPagos } from '../../hooks/queries';
import { fmtFechaChile, fmtFechaCortaChile, hoyChileStr } from '../../utils/fecha';
// Rótulo de cada plan en Membresías: la MISMA regla pura de la pestaña Planes
// de la ficha (`Programado` / `Vigente` / `Finalizado`), definida en un solo lugar.
import {
    ESTADO_PLAN_PROGRAMADO, estadoPlanFicha, textoParteEl,
} from '../../utils/fichaAlumno';
// % de asistencia: la MISMA función que "Mis Reservas" (`utils/porcentajeAsistencia.js`).
// Las dos pantallas comparten base (asistió + faltó + canceló tarde), así no pueden
// mostrar números distintos con los mismos datos.
import { porcentajeDesdeResumen } from '../../utils/porcentajeAsistencia';
// Nota y datos del cobro (medio de pago legible y quién lo cargó): el backend manda esas
// claves SÓLO al staff (`incluir_privado`), así que al alumno no le llegan nunca.
import {
    cargadoPorHistorial, medioPagoHistorial, notaPago,
} from '../../utils/historialPagos';
// "Cómo se cargó cada plan" (Cargado por, Monto cobrado, Medio de pago y Origen):
// las MISMAS etiquetas que la tarjeta "Planes activos" del Resumen, en un solo
// helper puro (`utils/fichaPlanes.js`, testeado en `test-ficha-planes.mjs`).
import {
    tieneDatosOrigen, textoCargadoPor, textoMedioPago, textoMontoCobrado, textoOrigen,
    textoTotalConExtra,
} from '../../utils/fichaPlanes';
// Rótulo ÚNICO del cupo de créditos (mismo que el Dashboard y la ficha del coach).
import { rotuloCreditos } from '../../utils/rotuloCreditos';
// Plan diferido: la marca del detalle de una suscripción viene SÓLO desde la
// ficha del admin (`marcaDiferida`); el alumno ve su deuda en su propio inicio.
import { esSuscripcionDiferida } from '../../utils/pagoDiferidoAdmin';
// Bloque ÚNICO de descuento (Lista / Descuento / Cobrado / origen) que usan
// Resumen, Membresías, Beneficios y Detalle de pagos. El formato vive en
// `utils/lineaDescuento.js` (probado en `scripts/test-linea-descuento.mjs`).
import LineaDescuento from '../LineaDescuento';

/**
 * Panel del Historial del alumno: la MISMA pantalla para el box y para el alumno.
 *
 * El backend devuelve SIEMPRE la misma envoltura para las 7 secciones
 * (`{alumno, seccion, secciones, incluye_privado, datos}`), así que acá hay un solo
 * cliente: se pide una sección por vez (`?seccion=...`) y se dibuja lo que traiga
 * `datos`. Salvo el % de asistencia —que sale de la función compartida con "Mis
 * Reservas"— los números vienen calculados del backend, que es la única definición
 * de cada métrica.
 *
 * Props:
 *   - alumnoId: id del alumno (vista del box). Sin `alumnoId` se usa la puerta del
 *     propio alumno (`/alumnos/me/historial`), que NUNCA trae la gestión del box.
 */

const POR_PAGINA = 25;

// Los 5 estados de una reserva (mismos valores que el servicio del backend).
const ESTADOS_ASISTENCIA = {
    asistio: { label: 'Asistió', clase: 'bg-emerald-500/20 text-emerald-300' },
    falto: { label: 'Faltó', clase: 'bg-red-500/20 text-red-300' },
    cancelada: { label: 'Cancelada', clase: 'bg-zinc-600/40 text-zinc-300' },
    cancelada_tarde: { label: 'Cancelada tarde', clase: 'bg-amber-500/20 text-amber-200' },
    reservada: { label: 'Reservada', clase: 'bg-sky-500/20 text-sky-300' },
};

const TIPOS_PAGO = {
    membresia: { label: 'Membresía', clase: 'bg-violet-500/20 text-violet-300' },
    bazar: { label: 'Bazar', clase: 'bg-orange-500/20 text-orange-300' },
};

const MESES = ['ene', 'feb', 'mar', 'abr', 'may', 'jun',
    'jul', 'ago', 'sep', 'oct', 'nov', 'dic'];

// ── Formato (solo presentación: los números vienen calculados del backend) ──
const clp = (v) => (v === null || v === undefined ? '—' : `$${Number(v).toLocaleString('es-CL')}`);
const num = (v) => (v === null || v === undefined ? '—' : Number(v).toLocaleString('es-CL'));
const fecha = (v) => (v ? fmtFechaChile(String(v)) : '—');
const fechaCorta = (v) => (v ? fmtFechaCortaChile(String(v)) : '—');
const etiquetaMes = (anio, mes) => `${MESES[mes - 1] || mes} ${String(anio).slice(2)}`;

const Card = ({ titulo, children, testid }) => (
    <div className="bg-zinc-800/60 border border-zinc-700 rounded-lg shadow-sm p-5" data-testid={testid}>
        {titulo && (
            <h3 className="text-sm font-bold uppercase tracking-wide text-orange-400 mb-3">
                {titulo}
            </h3>
        )}
        {children}
    </div>
);

const Dato = ({ label, valor, testid, destacado = false }) => (
    <div className="bg-zinc-800/50 rounded-lg p-3">
        <p className="text-xs text-zinc-500">{label}</p>
        <p className={`font-bold ${destacado ? 'text-2xl text-white' : 'text-lg text-zinc-100'}`}
            data-testid={testid}>
            {valor}
        </p>
    </div>
);

/**
 * Un campo con su ETIQUETA visible (mismo patrón que "Pagos del día": etiqueta arriba y el
 * dato debajo, en `text-sm`). "Medio de pago" y "Cargado por" se leen así: son datos que el
 * admin tiene que poder leer, no una línea gris de 11 px. Sin dato se pinta "—".
 */
const CampoDato = ({ etiqueta, testid, children, className = '' }) => (
    <div className={`min-w-0 ${className}`}>
        <p className="text-xs font-semibold text-zinc-400">{etiqueta}</p>
        <p className="mt-0.5 text-sm text-zinc-100 break-words" data-testid={testid}>
            {children}
        </p>
    </div>
);

const EstadoAsistencia = ({ estado }) => {
    const conf = ESTADOS_ASISTENCIA[estado] || { label: estado, clase: 'bg-zinc-700 text-zinc-200' };
    return (
        <span className={`px-2 py-0.5 rounded-full text-xs font-medium ${conf.clase}`}>
            {conf.label}
        </span>
    );
};

const Paginado = ({ paginado, onPagina, testid = 'historial-paginado' }) => {
    if (!paginado || paginado.paginas <= 1) return null;
    return (
        <div className="flex items-center justify-between gap-3 pt-3 text-sm text-zinc-400"
            data-testid={testid}>
            <span>
                Página {paginado.pagina} de {paginado.paginas} · {num(paginado.total)} en total
            </span>
            <div className="flex gap-2">
                <button type="button" disabled={paginado.pagina <= 1}
                    onClick={() => onPagina(paginado.pagina - 1)}
                    className="px-3 py-1 rounded-lg bg-zinc-800 font-bold text-zinc-200 hover:bg-zinc-700 disabled:opacity-40">
                    Anterior
                </button>
                <button type="button" disabled={paginado.pagina >= paginado.paginas}
                    onClick={() => onPagina(paginado.pagina + 1)}
                    className="px-3 py-1 rounded-lg bg-zinc-800 font-bold text-zinc-200 hover:bg-zinc-700 disabled:opacity-40">
                    Siguiente
                </button>
            </div>
        </div>
    );
};

const Tabla = ({ columnas, children }) => (
    <div className="overflow-x-auto">
        <table className="w-full text-sm border-collapse">
            <thead>
                <tr className="text-white text-xs uppercase tracking-wide font-bold">
                    {columnas.map((c) => (
                        <th key={c} className="py-2 px-3 border border-zinc-500 bg-zinc-700">
                            {c}
                        </th>
                    ))}
                </tr>
            </thead>
            <tbody>{children}</tbody>
        </table>
    </div>
);


// ══════════════════════════════════════════════════════════════════════════════
// Secciones
// ══════════════════════════════════════════════════════════════════════════════
// Bloque de gestión del box (arquetipo/riesgo) del Resumen. Se extrae para reutilizarlo
// en la ficha unificada del admin sin montar el `<PanelHistorial>` completo (que maneja su
// propia pestaña por URL). No cambia el render que ya hacía `SeccionResumen`.
export const SeccionGestion = ({ datos }) => {
    const g = datos.gestion;
    if (!g) return null;
    return (
        <Card titulo="Gestión del box" testid="historial-gestion">
            <div className="grid grid-cols-2 gap-3 text-sm">
                <div>
                    <p className="text-xs text-zinc-500">Arquetipo</p>
                    <p className="text-zinc-100 font-semibold">{g.arquetipo || '—'}</p>
                    {g.arquetipo_calculado_en && (
                        <p className="text-[10px] text-zinc-500 mt-0.5"
                            title="Cuándo se entrenó el modelo de segmentación">
                            calculado el {fechaCorta(g.arquetipo_calculado_en)}
                        </p>
                    )}
                </div>
                <div>
                    <p className="text-xs text-zinc-500">Riesgo de baja</p>
                    <p className="text-zinc-100 font-semibold">
                        {g.riesgo_nivel || '—'}
                        {g.riesgo_probabilidad !== null && g.riesgo_probabilidad !== undefined
                            && <span className="text-zinc-400"> · {g.riesgo_probabilidad}%</span>}
                    </p>
                    {g.riesgo_calculado_en && (
                        <p className="text-[10px] text-zinc-500 mt-0.5"
                            title="Cuándo se calculó el modelo (no es la situación de hoy, que es en vivo)">
                            calculado el {fechaCorta(g.riesgo_calculado_en)}
                        </p>
                    )}
                </div>
                <div>
                    <p className="text-xs text-zinc-500">Gestión</p>
                    <p className="text-zinc-100 font-semibold">{g.estado_gestion || 'PENDIENTE'}</p>
                </div>
                <div>
                    <p className="text-xs text-zinc-500">Días sin asistir</p>
                    <p className="text-zinc-100 font-semibold">{num(g.dias_sin_asistir)}</p>
                </div>
            </div>
        </Card>
    );
};

export const SeccionResumen = ({ datos }) => {
    const a = datos.asistencia || {};
    const m = datos.membresia || {};
    const p = datos.pagos || {};
    const r = datos.rms || {};
    const actual = m.actual;

    return (
        <div className="space-y-5">
            <div className="grid grid-cols-2 md:grid-cols-4 gap-3" data-testid="historial-resumen">
                <Dato label="Clases asistidas" valor={num(a.asistidas)} destacado
                    testid="historial-asistidas" />
                <Dato label="% de asistencia" valor={`${num(porcentajeDesdeResumen(a))}%`}
                    testid="historial-pct" />
                <Dato label="Promedio por semana" valor={num(a.promedio_semanal)}
                    testid="historial-promedio" />
                <Dato label="Racha (meses al 100%)" valor={num(a.racha_meses_100)} />
                <Dato label="Total pagado" valor={clp(p.total_clp)} destacado
                    testid="historial-total-pagado" />
                <Dato label="Meses con plan"
                    valor={`${num(m.meses_con_plan)} de ${num(m.meses_como_alumno)}`} />
                <Dato label="Días sin asistir" valor={num(a.dias_sin_asistir)}
                    testid="historial-dias-sin-asistir" />
                <Dato label="PRs registrados" valor={num(r.movimientos)} />
            </div>

            <Card titulo="Membresía actual">
                {!actual ? (
                    <p className="text-sm text-zinc-500">Sin plan vigente hoy</p>
                ) : (
                    <>
                        <div className="grid grid-cols-2 md:grid-cols-4 gap-3 text-sm">
                            <div>
                                <p className="text-xs text-zinc-500">Plan</p>
                                <p className="text-zinc-100 font-semibold">{actual.plan}</p>
                            </div>
                            <div>
                                <p className="text-xs text-zinc-500">Créditos disponibles</p>
                                <p className="text-zinc-100 font-semibold">
                                    {actual.es_ilimitado ? '∞'
                                        : (actual.creditos_disponibles ?? '—')}
                                </p>
                            </div>
                            <div>
                                <p className="text-xs text-zinc-500">Vence el</p>
                                <p className="text-zinc-100 font-semibold">
                                    {fechaCorta(actual.fecha_expiracion)}
                                </p>
                            </div>
                            <div>
                                <p className="text-xs text-zinc-500">Días restantes</p>
                                <p className="text-zinc-100 font-semibold">{num(actual.dias_restantes)}</p>
                            </div>
                        </div>
                        {/* Descuento del plan en curso (desde su Pago): Lista /
                            Descuento / Cobrado / origen, o "Sin cobro registrado". */}
                        <LineaDescuento
                            descuento={actual.descuento}
                            testid="resumen-membresia-descuento"
                            className="mt-3"
                        />
                    </>
                )}
            </Card>

            <div className="grid grid-cols-1 md:grid-cols-2 gap-5">
                <Card titulo="Hitos de constancia">
                    {datos.hitos?.alcanzados ? (
                        <p className="text-sm text-zinc-300">
                            {num(datos.hitos.alcanzados)} hito(s) acumulado(s) · racha máxima{' '}
                            <strong className="text-white">{num(datos.hitos.nivel_maximo)}</strong>{' '}
                            mes(es) al 100%
                        </p>
                    ) : (
                        <p className="text-sm text-zinc-500">Todavía sin hitos</p>
                    )}
                </Card>

                <SeccionGestion datos={datos} />
            </div>
        </div>
    );
};


export const SeccionAsistencia = ({ datos, onPagina }) => {
    const t = datos.totales || {};
    const suspendidas = t.clases_suspendidas || 0;
    const items = datos.items || [];
    const porMes = datos.por_mes || [];

    return (
        <div className="space-y-5" data-testid="historial-asistencia">
            <div className="grid grid-cols-2 md:grid-cols-6 gap-3">
                <Dato label="Asistió" valor={num(t.asistio)} />
                <Dato label="Faltó" valor={num(t.falto)} />
                <Dato label="Cancelada" valor={num(t.cancelada)} />
                <Dato label="Cancelada tarde" valor={num(t.cancelada_tarde)} />
                <Dato label="Reservada" valor={num(t.reservada)} />
                <Dato label="% de asistencia" valor={`${num(porcentajeDesdeResumen(t))}%`} destacado
                    testid="historial-asistencia-pct" />
            </div>

            <p className="text-xs text-zinc-500">
                El % se calcula sobre las {num(t.cuentan)} clases que cuentan (asistidas + faltadas
                + canceladas con menos de 6 h de margen). Cancelar a tiempo y las reservas futuras
                no lo mueven.
            </p>
            {suspendidas > 0 && (
                <p className="text-xs text-amber-300" data-testid="historial-suspendidas">
                    {num(suspendidas)} clase(s) suspendida(s) por el box: no se cuentan como falta.
                </p>
            )}

            <Card titulo="Todas las clases">
                <Tabla columnas={['Fecha', 'Hora', 'Disciplina', 'Coach', 'Estado', 'Créditos']}>
                    {items.map((i) => (
                        <tr key={i.reserva_id} data-testid="historial-clase">
                            <td className="py-2 px-3 border border-zinc-500 text-zinc-200">{fechaCorta(i.fecha)}</td>
                            <td className="py-2 px-3 border border-zinc-500 text-zinc-400">{i.hora_inicio}</td>
                            <td className="py-2 px-3 border border-zinc-500 text-zinc-300">{i.disciplina || '—'}</td>
                            <td className="py-2 px-3 border border-zinc-500 text-zinc-400">{i.coach || '—'}</td>
                            <td className="py-2 px-3 border border-zinc-500">
                                <EstadoAsistencia estado={i.estado_asistencia} />
                            </td>
                            <td className="py-2 px-3 border border-zinc-500 text-zinc-400">{i.creditos_gastados}</td>
                        </tr>
                    ))}
                    {items.length === 0 && (
                        <tr>
                            <td colSpan="6" className="py-6 text-center text-zinc-500 border border-zinc-500">
                                Sin clases registradas
                            </td>
                        </tr>
                    )}
                </Tabla>
                <Paginado paginado={datos.paginado} onPagina={onPagina} />
            </Card>

            <Card titulo="Mes a mes">
                <Tabla columnas={['Mes', 'Asistió', 'Faltó', 'C. tarde', 'Cancelada',
                    'Reservada', '%']}>
                    {porMes.map((m) => (
                        <tr key={`${m.anio}-${m.mes}`}>
                            <td className="py-2 px-3 border border-zinc-500 text-zinc-200">{etiquetaMes(m.anio, m.mes)}</td>
                            <td className="py-2 px-3 border border-zinc-500 text-emerald-300">{m.asistio}</td>
                            <td className="py-2 px-3 border border-zinc-500 text-red-300">{m.falto}</td>
                            <td className="py-2 px-3 border border-zinc-500 text-amber-200">{m.cancelada_tarde}</td>
                            <td className="py-2 px-3 border border-zinc-500 text-zinc-400">{m.cancelada}</td>
                            <td className="py-2 px-3 border border-zinc-500 text-sky-300">{m.reservada}</td>
                            <td className="py-2 px-3 border border-zinc-500 font-semibold text-zinc-100">{m.pct}%</td>
                        </tr>
                    ))}
                    {porMes.length === 0 && (
                        <tr>
                            <td colSpan="7" className="py-6 text-center text-zinc-500 border border-zinc-500">
                                Sin meses con actividad
                            </td>
                        </tr>
                    )}
                </Tabla>
            </Card>
        </div>
    );
};


// ── Compras propias (`GET /alumnos/mis-pagos`) ──────────────────────────────
// Distinto de la CAJA del box que pinta `SeccionPagos` (transacciones, sólo
// planes ya activados): acá el alumno ve TODAS sus compras, incluidas las que
// tienen el pago hecho y el plan sin activar. Llega como prop desde
// `PanelHistorial` y sólo cuando la vista es la del PROPIO alumno.
const ESTADOS_COMPRA = {
    aprobado: { label: 'Aprobado', clase: 'bg-emerald-500/20 text-emerald-300' },
    pendiente: { label: 'Pendiente', clase: 'bg-yellow-500/20 text-yellow-200' },
    rechazado: { label: 'Rechazado', clase: 'bg-red-500/20 text-red-300' },
    cancelado: { label: 'Cancelado', clase: 'bg-zinc-600/40 text-zinc-300' },
    reembolsado: { label: 'Reembolsado', clase: 'bg-sky-500/20 text-sky-300' },
    expirado: { label: 'Expirado', clase: 'bg-zinc-600/40 text-zinc-300' },
};

const METODOS_COMPRA = {
    mercadopago: 'Mercado Pago',
    voucher: 'Voucher / transferencia',
    efectivo: 'Efectivo',
};

const EstadoCompra = ({ estado }) => {
    const conf = ESTADOS_COMPRA[estado] || { label: estado, clase: 'bg-zinc-700 text-zinc-200' };
    return (
        <span className={`px-2 py-0.5 rounded-full text-xs font-medium ${conf.clase}`}>
            {conf.label}
        </span>
    );
};

const HistorialCompras = ({ misPagos, error }) => {
    if (error) {
        return (
            <Card titulo="Historial de compras">
                <p className="text-sm text-yellow-200" data-testid="historial-compras-error">
                    ⚠️ No se pudo cargar el historial de compras.
                </p>
            </Card>
        );
    }
    // `null` = cargando o vista del box (ahí no hay endpoint del alumno).
    if (!misPagos) return null;
    const compras = Array.isArray(misPagos.pagos) ? misPagos.pagos : [];

    return (
        <Card titulo="Historial de compras" testid="historial-compras">
            <p className="mb-3 text-xs text-zinc-500">
                Todas tus compras, aunque el plan todavía no esté activo. El estado es el del pago.
            </p>
            <Tabla columnas={['Fecha', 'Plan', 'Método', 'Estado', 'Monto']}>
                {compras.map((c) => (
                    <tr key={c.solicitud_id} data-testid="historial-compra">
                        <td className="py-2 px-3 border border-zinc-500 text-zinc-200">
                            {fechaCorta(c.fecha)}
                        </td>
                        <td className="py-2 px-3 border border-zinc-500 text-zinc-200">{c.plan}</td>
                        <td className="py-2 px-3 border border-zinc-500 text-zinc-300">
                            {METODOS_COMPRA[c.metodo] || c.metodo}
                        </td>
                        <td className="py-2 px-3 border border-zinc-500">
                            <EstadoCompra estado={c.estado} />
                        </td>
                        <td className="py-2 px-3 border border-zinc-500 font-semibold text-zinc-100">
                            {clp(c.monto_clp)}
                            {c.matricula_clp > 0 && (
                                <span className="block text-xs font-normal text-zinc-500">
                                    + {clp(c.matricula_clp)} matrícula
                                </span>
                            )}
                        </td>
                    </tr>
                ))}
                {compras.length === 0 && (
                    <tr>
                        <td colSpan="5" className="py-6 text-center text-zinc-500 border border-zinc-500">
                            Todavía no hay compras registradas
                        </td>
                    </tr>
                )}
            </Tabla>
        </Card>
    );
};

/**
 * Tarjeta amarilla "Pendiente de activar": compras ONLINE con el pago APROBADO
 * y el plan todavía sin activar (en cola, o expirada por el job cuando el
 * webhook no llegó — ver `services/mis_pagos.py`).
 */
const PendientesDeActivar = ({ misPagos }) => {
    const pendientes = misPagos?.pendientes_activar || [];
    if (!pendientes.length) return null;
    return (
        <div className="space-y-3" data-testid="historial-pendientes-activar">
            {pendientes.map((p) => (
                <div
                    key={p.solicitud_id}
                    data-testid={`historial-pendiente-activar-${p.solicitud_id}`}
                    className="rounded-lg border border-yellow-500/40 bg-yellow-500/10 p-4"
                >
                    <p className="text-xs font-bold uppercase tracking-wide text-yellow-300">
                        Pendiente de activar
                    </p>
                    <p className="mt-1 text-sm font-semibold text-yellow-100">
                        {p.plan} · {clp(p.monto_clp)}
                    </p>
                    <p className="text-xs text-yellow-200/80">
                        Pagado el {fechaCorta(p.fecha)}
                    </p>
                    <p className="mt-2 text-[13px] text-yellow-200">
                        {p.estado_solicitud === 'en_cola'
                            ? 'Se activa automáticamente al vencer tu plan actual.'
                            : 'Pendiente de activación por el administrador.'}
                    </p>
                </div>
            ))}
        </div>
    );
};


export const SeccionPagos = ({ datos, onPagina, misPagos, misPagosError }) => {
    const t = datos.totales || {};
    const items = datos.items || [];
    const porAnio = datos.por_anio || [];

    return (
        <div className="space-y-5" data-testid="historial-pagos">
            <div className="grid grid-cols-2 md:grid-cols-4 gap-3">
                <Dato label="Total pagado" valor={clp(t.total_clp)} destacado
                    testid="historial-total-pagado" />
                <Dato label="Membresías" valor={clp(t.membresias_clp)} />
                <Dato label="Bazar" valor={clp(t.bazar_clp)} />
                <Dato label="Último pago" valor={fechaCorta(t.ultimo_pago)} />
            </div>

            <PendientesDeActivar misPagos={misPagos} />
            <HistorialCompras misPagos={misPagos} error={misPagosError} />

            <p className="text-xs text-zinc-500">
                En cada membresía se ve el precio de lista, el descuento y lo cobrado según el pago
                registrado del plan (si no hay pago, no se inventa un descuento); del Bazar
                solo cuentan los pedidos validados o entregados.
            </p>
            {t.descuentos_clp > 0 && (
                <p className="text-xs text-emerald-400" data-testid="historial-descuentos">
                    Pagó {clp(t.descuentos_clp)} menos que el precio de lista.
                </p>
            )}

            <Card titulo="Por año">
                <Tabla columnas={['Año', 'Membresías', 'Bazar', 'Total']}>
                    {porAnio.map((a) => (
                        <tr key={a.anio}>
                            <td className="py-2 px-3 border border-zinc-500 text-zinc-200">{a.anio}</td>
                            <td className="py-2 px-3 border border-zinc-500 text-zinc-300">{clp(a.membresias)}</td>
                            <td className="py-2 px-3 border border-zinc-500 text-zinc-300">{clp(a.bazar)}</td>
                            <td className="py-2 px-3 border border-zinc-500 font-semibold text-white">{clp(a.total)}</td>
                        </tr>
                    ))}
                    {porAnio.length === 0 && (
                        <tr>
                            <td colSpan="4" className="py-6 text-center text-zinc-500 border border-zinc-500">Sin pagos</td>
                        </tr>
                    )}
                </Tabla>
            </Card>

            <Card titulo="Detalle de pagos">
                {/* Mobile first: en el celular cada pago es una TARJETA con sus campos
                    etiquetados; "Medio de pago" y "Cargado por" van en tamaño normal (ya no
                    son la línea gris "Medio: ..."). Desde 768 px es la tabla de siempre,
                    ahora con esas dos columnas propias y la Nota. */}
                <div className="md:hidden space-y-3" data-testid="historial-pagos-tarjetas">
                    {items.map((i) => {
                        const tipo = TIPOS_PAGO[i.tipo]
                            || { label: i.tipo, clase: 'bg-zinc-700 text-zinc-200' };
                        // Datos del cobro: llegan SÓLO en la vista del staff. Sin dato (o en
                        // la carga sin cobro) se pinta "—": no se inventa medio ni admin.
                        const medio = medioPagoHistorial(i);
                        const cargadoPor = cargadoPorHistorial(i);
                        const nota = notaPago(i);
                        return (
                            <div key={`${i.tipo}-${i.referencia_id}`}
                                className="rounded-lg border border-zinc-700 bg-zinc-800/40 p-3"
                                data-testid={`historial-pago-tarjeta-${i.tipo}-${i.referencia_id}`}>
                                <div className="flex items-start justify-between gap-2">
                                    <p className="min-w-0 text-sm font-semibold text-zinc-100 break-words">
                                        {i.detalle}
                                    </p>
                                    <span className={`shrink-0 px-2 py-0.5 rounded-full text-xs font-medium ${tipo.clase}`}>
                                        {tipo.label}
                                    </span>
                                </div>
                                {/* Descuento del plan armado desde su Pago (objeto uniforme):
                                    Lista / Descuento / Cobrado / origen, o "Sin cobro
                                    registrado". El Bazar no tiene precio de lista: va su
                                    monto tal cual. Sin objeto (payload viejo), el monto. */}
                                {i.tipo === 'membresia' && i.descuento ? (
                                    <LineaDescuento
                                        descuento={i.descuento}
                                        testid="historial-pago-descuento"
                                        className="mt-1"
                                    />
                                ) : (
                                    <p className="mt-1 text-sm font-bold text-zinc-100">
                                        {clp(i.monto_clp)}
                                    </p>
                                )}
                                <div className="mt-2 grid grid-cols-1 gap-2 sm:grid-cols-2">
                                    <CampoDato etiqueta="Medio de pago"
                                        testid="historial-pago-medio-pago">
                                        {medio}
                                    </CampoDato>
                                    <CampoDato etiqueta="Cargado por"
                                        testid="historial-pago-cargado-por">
                                        {cargadoPor}
                                    </CampoDato>
                                    <CampoDato etiqueta="Fecha">
                                        {fechaCorta(i.fecha)}
                                    </CampoDato>
                                    <CampoDato etiqueta="Nota" testid="historial-pago-nota">
                                        {nota || '—'}
                                    </CampoDato>
                                </div>
                            </div>
                        );
                    })}
                    {items.length === 0 && (
                        <p className="py-6 text-center text-sm text-zinc-500">
                            Todavía no hay pagos registrados
                        </p>
                    )}
                </div>
                <div className="hidden md:block">
                    <Tabla columnas={['Fecha', 'Tipo', 'Detalle', 'Monto', 'Medio de pago', 'Cargado por', 'Nota']}>
                        {items.map((i) => {
                            const tipo = TIPOS_PAGO[i.tipo]
                                || { label: i.tipo, clase: 'bg-zinc-700 text-zinc-200' };
                            const medio = medioPagoHistorial(i);
                            const cargadoPor = cargadoPorHistorial(i);
                            const nota = notaPago(i);
                            return (
                                <tr key={`${i.tipo}-${i.referencia_id}`} data-testid="historial-pago">
                                    <td className="py-2 px-3 border border-zinc-500 text-zinc-200">{fechaCorta(i.fecha)}</td>
                                    <td className="py-2 px-3 border border-zinc-500">
                                        <span className={`px-2 py-0.5 rounded-full text-xs font-medium ${tipo.clase}`}>
                                            {tipo.label}
                                        </span>
                                    </td>
                                    <td className="py-2 px-3 border border-zinc-500 text-zinc-300 align-top">
                                        {i.detalle}
                                    </td>
                                    <td className="py-2 px-3 border border-zinc-500 font-semibold text-zinc-100">
                                        {i.tipo === 'membresia' && i.descuento ? (
                                            <LineaDescuento
                                                descuento={i.descuento}
                                                testid="historial-pago-tabla-descuento"
                                            />
                                        ) : (
                                            clp(i.monto_clp)
                                        )}
                                    </td>
                                    <td className="py-2 px-3 border border-zinc-500 text-sm text-zinc-100"
                                        data-testid="historial-pago-tabla-medio-pago">
                                        {medio}
                                    </td>
                                    <td className="py-2 px-3 border border-zinc-500 text-sm text-zinc-100"
                                        data-testid="historial-pago-tabla-cargado-por">
                                        {cargadoPor}
                                    </td>
                                    <td className="py-2 px-3 border border-zinc-500 text-sm text-zinc-200"
                                        data-testid="historial-pago-tabla-nota">
                                        {nota || '—'}
                                    </td>
                                </tr>
                            );
                        })}
                        {items.length === 0 && (
                            <tr>
                                <td colSpan="7" className="py-6 text-center text-zinc-500 border border-zinc-500">
                                    Todavía no hay pagos registrados
                                </td>
                            </tr>
                        )}
                    </Tabla>
                </div>
                <Paginado paginado={datos.paginado} onPagina={onPagina} />
            </Card>
        </div>
    );
};


/**
 * Marca del plan diferido dentro del detalle de UNA suscripción (pestaña
 * Membresías de la ficha del admin): "Pago pendiente, paga el 5 de enero de
 * 2027, $64.000" y, si el comprobante está en revisión, "Comprobante por
 * revisar". Naranja a tiempo, rojo vencido. Los textos ya vienen armados desde
 * `utils/pagoDiferidoAdmin.marcaPlanDiferido`.
 */
const MarcaDiferida = ({ marca, testid }) => {
    if (!marca) return null;
    return (
        <span
            className={`block mt-1 rounded border-l-2 pl-2 text-[11px] leading-snug normal-case ${marca.vencida
                ? 'border-red-500 text-red-300'
                : 'border-orange-500 text-orange-200'}`}
            data-testid={testid}
        >
            {marca.estado}
            {marca.enRevision && (
                <span
                    className="block font-semibold text-orange-300"
                    data-testid={`${testid}-revision`}
                >
                    {marca.revision}
                </span>
            )}
        </span>
    );
};

/**
 * Estado de la suscripción en "Suscripciones registradas": la MISMA regla de
 * la pestaña Planes (`estadoPlanFicha`). Un plan que todavía no parte se
 * rotula "Programado" y muestra la fecha en que empieza; los demás conservan
 * el `estado` crudo que manda el backend.
 */
const EstadoSuscripcion = ({ suscripcion, estadoPlan }) => {
    if (estadoPlan === ESTADO_PLAN_PROGRAMADO) {
        return (
            <span>
                <span className="text-sky-300">Programado</span>
                <span className="block text-[11px] leading-snug text-zinc-400">
                    {textoParteEl(suscripcion)}
                </span>
            </span>
        );
    }
    return <span className="capitalize">{suscripcion.estado || '—'}</span>;
};

/**
 * Columna "Cuenta como vigente": un plan que todavía no parte NO cuenta hoy
 * (antes decía "Sí" porque el backend mira sólo el estado) y se explica el
 * motivo: "No cuenta todavía (parte el DD-MM-AAAA)".
 */
const textoCuentaComoVigente = (suscripcion, estadoPlan) => {
    if (estadoPlan === ESTADO_PLAN_PROGRAMADO) {
        const parte = textoParteEl(suscripcion);
        return parte
            ? `No cuenta todavía (${parte.charAt(0).toLowerCase()}${parte.slice(1)})`
            : 'No cuenta todavía';
    }
    return suscripcion.cuenta_como_vigente ? 'Sí' : 'No (nunca estuvo vigente)';
};

/**
 * Créditos de una suscripción: "3 de 12" o "3 de 12 + 4 extra" cuando tiene
 * `clases_extra_mes` (dato del staff). Sin cupo cargado (o un plan ilimitado,
 * cuya fila no trae totales) se pinta "—" con el rótulo compartido: nunca un 0
 * inventado.
 */
const textoCreditos = (suscripcion) => {
    const disponibles = rotuloCreditos(false, suscripcion.creditos_disponibles);
    const totales = suscripcion.creditos_totales;
    return (totales === null || totales === undefined)
        ? disponibles
        : `${disponibles} de ${textoTotalConExtra(totales, suscripcion.clases_extra_mes)}`;
};

/**
 * Lo que se COBRÓ por la membresía (`pagado_clp`, que manda el backend sólo en la vista
 * del staff y sale de las transacciones, no del precio de lista).
 *
 * Una carga sin cobro (cortesía, plan de prueba) o una devuelta por completo no tiene
 * monto que mostrar: "—". La clave ausente (el propio alumno no la recibe) también.
 */
const pagadoDe = (suscripcion) => {
    const pagado = Number(suscripcion.pagado_clp);
    return Number.isFinite(pagado) && pagado > 0 ? clp(pagado) : '—';
};

/**
 * Origen del plan: "Sin dato" cuando el box no tiene el dato (fila del staff con
 * `origen: 'sin_dato'`) y "—" cuando la fila no trae los campos (vista del
 * alumno), igual que las otras columnas privadas de esta tabla.
 */
const origenDe = (suscripcion) => (
    tieneDatosOrigen(suscripcion) ? textoOrigen(suscripcion) : '—'
);

export const SeccionMembresias = ({ datos, onPagina, misPagos, marcaDiferida = null }) => {
    const r = datos.resumen || {};
    const actual = datos.membresia_actual;
    const items = datos.items || [];
    const suscripciones = datos.suscripciones || [];
    // Día de Chile para el rótulo de cada plan (misma regla que la pestaña Planes).
    const hoy = hoyChileStr();

    return (
        <div className="space-y-5" data-testid="historial-membresias">
            <div className="grid grid-cols-3 gap-3">
                <Dato label="Meses como alumno" valor={num(r.meses_como_alumno)} />
                <Dato label="Meses con plan" valor={num(r.meses_con_plan)} destacado
                    testid="historial-meses-con-plan" />
                <Dato label="Meses sin plan" valor={num(r.meses_sin_plan)} />
            </div>

            {/* Compra pagada que todavía no activó: el alumno tiene que verla en
                Membresías (es SU plan), no sólo en la pestaña Pagos. */}
            <PendientesDeActivar misPagos={misPagos} />

            <Card titulo="Plan vigente hoy">
                {!actual ? (
                    <p className="text-sm text-zinc-500">Sin plan vigente hoy</p>
                ) : (
                    <>
                        <p className="text-sm text-zinc-300">
                            <strong className="text-white">{actual.plan}</strong> · {clp(actual.precio_clp)}
                            {' · '}créditos {actual.es_ilimitado ? '∞' : (actual.creditos_disponibles ?? '—')}
                            {' · '}vence el {fechaCorta(actual.fecha_expiracion)}
                            {' '}({num(actual.dias_restantes)} días)
                        </p>
                        {/* Descuento del plan en curso, desde su Pago (objeto uniforme). */}
                        <LineaDescuento
                            descuento={actual.descuento}
                            testid="membresia-actual-descuento"
                            className="mt-2"
                        />
                        {/* Plan diferido de ESTA suscripción (sólo ficha del admin). */}
                        {esSuscripcionDiferida(marcaDiferida, actual.suscripcion_id) && (
                            <MarcaDiferida marca={marcaDiferida} testid="membresia-actual-diferida" />
                        )}
                    </>
                )}
            </Card>

            <Card titulo="Mes a mes">
                <Tabla columnas={['Mes', 'Plan', 'Estado', 'Precio']}>
                    {items.map((i) => (
                        <tr key={`${i.anio}-${i.mes}`} data-testid="historial-mes">
                            <td className="py-2 px-3 border border-zinc-500 text-zinc-200">{etiquetaMes(i.anio, i.mes)}</td>
                            <td className="py-2 px-3 border border-zinc-500 text-zinc-300">
                                {i.plan || <span className="text-zinc-500">Sin plan</span>}
                            </td>
                            <td className="py-2 px-3 border border-zinc-500 capitalize text-zinc-400">{i.estado || '—'}</td>
                            <td className="py-2 px-3 border border-zinc-500 text-zinc-300">
                                {i.con_plan ? clp(i.precio_clp) : '—'}
                            </td>
                        </tr>
                    ))}
                    {items.length === 0 && (
                        <tr>
                            <td colSpan="4" className="py-6 text-center text-zinc-500 border border-zinc-500">
                                Todavía no hay meses registrados
                            </td>
                        </tr>
                    )}
                </Tabla>
                <Paginado paginado={datos.paginado} onPagina={onPagina}
                    testid="historial-paginado-meses" />
            </Card>

            <Card titulo="Suscripciones registradas">
                {/* Mobile first: en el celular cada membresía es una TARJETA con sus campos
                    etiquetados en grilla de 2 columnas (desde, hasta, créditos, precio de
                    lista, pagado, medio de pago, origen y cuenta como vigente) y "Cargado
                    por" a ancho completo. "Medio de pago" y "Cargado por" van en tamaño
                    normal, no en una línea gris chica. Desde 768 px es la tabla. */}
                <div className="md:hidden space-y-3" data-testid="membresias-tarjetas">
                    {suscripciones.map((s) => {
                        const estadoPlan = estadoPlanFicha(s, hoy);
                        // "Pagado / Medio de pago / Cargado por / Origen" salen del origen
                        // que manda el backend al staff (`OrigenSuscripcionOut`); sin ese
                        // dato (payload viejo o vista del alumno) se usa el respaldo de
                        // siempre: nunca se inventa un monto ni un administrador.
                        const pagado = textoMontoCobrado(s) ?? pagadoDe(s);
                        const medio = textoMedioPago(s) ?? medioPagoHistorial(s);
                        const cargadoPor = textoCargadoPor(s) ?? cargadoPorHistorial(s);
                        return (
                            <div
                                key={s.id}
                                className="rounded-lg border border-zinc-700 bg-zinc-800/40 p-3"
                                data-testid={`membresia-tarjeta-${s.id}`}
                            >
                                <div className="flex items-start justify-between gap-2">
                                    <p className="min-w-0 text-sm font-semibold text-zinc-100 break-words">
                                        {s.plan || `Plan ${s.plan_id}`}
                                    </p>
                                    <span className="shrink-0 text-right text-sm text-zinc-200">
                                        <EstadoSuscripcion suscripcion={s} estadoPlan={estadoPlan} />
                                    </span>
                                </div>
                                {/* Celular: campos en grilla de 2 columnas. "Cargado por"
                                    ocupa el ancho completo (es el texto más largo). */}
                                <LineaDescuento
                                    descuento={s.descuento}
                                    testid={`membresia-descuento-${s.id}`}
                                    className="mt-2"
                                />
                                <div className="mt-2 grid grid-cols-2 gap-2">
                                    <CampoDato etiqueta="Desde">{fechaCorta(s.fecha_inicio)}</CampoDato>
                                    <CampoDato etiqueta="Hasta">{fechaCorta(s.fecha_expiracion)}</CampoDato>
                                    <CampoDato etiqueta="Créditos">{textoCreditos(s)}</CampoDato>
                                    <CampoDato etiqueta="Precio de lista">{clp(s.precio_clp)}</CampoDato>
                                    <CampoDato etiqueta="Pagado" testid="historial-membresia-pagado">
                                        {pagado}
                                    </CampoDato>
                                    <CampoDato etiqueta="Medio de pago"
                                        testid="historial-membresia-medio-pago">
                                        {medio}
                                    </CampoDato>
                                    <CampoDato etiqueta="Origen" testid="historial-membresia-origen">
                                        {origenDe(s)}
                                    </CampoDato>
                                    <CampoDato etiqueta="Cuenta como vigente">
                                        {textoCuentaComoVigente(s, estadoPlan)}
                                    </CampoDato>
                                    <CampoDato etiqueta="Cargado por" className="col-span-2"
                                        testid="historial-membresia-cargado-por">
                                        {cargadoPor}
                                    </CampoDato>
                                </div>
                                {esSuscripcionDiferida(marcaDiferida, s.id) && (
                                    <MarcaDiferida marca={marcaDiferida} testid={`membresia-diferida-movil-${s.id}`} />
                                )}
                            </div>
                        );
                    })}
                    {suscripciones.length === 0 && (
                        <p className="py-6 text-center text-sm text-zinc-500">Sin suscripciones</p>
                    )}
                </div>
                <div className="hidden md:block">
                    <Tabla columnas={['Plan', 'Vigencia', 'Estado y vigencia', 'Créditos', 'Precio de lista', 'Pagado', 'Medio de pago', 'Origen', 'Cargado por']}>
                        {suscripciones.map((s) => {
                            const estadoPlan = estadoPlanFicha(s, hoy);
                            return (
                                <tr key={s.id} data-testid={`membresia-fila-${s.id}`}>
                                    <td className="py-2 px-3 border border-zinc-500 text-zinc-200">
                                        {s.plan || `Plan ${s.plan_id}`}
                                    </td>
                                    <td className="py-2 px-3 border border-zinc-500 text-sm text-zinc-300 whitespace-nowrap">
                                        {fechaCorta(s.fecha_inicio)} · {fechaCorta(s.fecha_expiracion)}
                                    </td>
                                    <td className="py-2 px-3 border border-zinc-500 text-zinc-300">
                                        <EstadoSuscripcion suscripcion={s} estadoPlan={estadoPlan} />
                                        <span className="block text-sm text-zinc-300">
                                            {textoCuentaComoVigente(s, estadoPlan)}
                                        </span>
                                        {/* Plan diferido de ESTA suscripción (sólo ficha del admin). */}
                                        {esSuscripcionDiferida(marcaDiferida, s.id) && (
                                            <MarcaDiferida marca={marcaDiferida} testid={`membresia-diferida-${s.id}`} />
                                        )}
                                    </td>
                                    <td className="py-2 px-3 border border-zinc-500 text-zinc-300">
                                        {textoCreditos(s)}
                                    </td>
                                    <td className="py-2 px-3 border border-zinc-500 text-zinc-300">
                                        {clp(s.precio_clp)}
                                    </td>
                                    <td className="py-2 px-3 border border-zinc-500 text-sm text-zinc-100">
                                        {textoMontoCobrado(s) ?? pagadoDe(s)}
                                        {/* Descuento del plan (desde su Pago), igual que en la tarjeta. */}
                                        <LineaDescuento
                                            descuento={s.descuento}
                                            testid={`membresia-descuento-tabla-${s.id}`}
                                            className="mt-1"
                                        />
                                    </td>
                                    <td className="py-2 px-3 border border-zinc-500 text-sm text-zinc-100"
                                        data-testid="historial-membresia-tabla-medio-pago">
                                        {textoMedioPago(s) ?? medioPagoHistorial(s)}
                                    </td>
                                    <td className="py-2 px-3 border border-zinc-500 text-sm text-zinc-100"
                                        data-testid="historial-membresia-tabla-origen">
                                        {origenDe(s)}
                                    </td>
                                    <td className="py-2 px-3 border border-zinc-500 text-sm text-zinc-100"
                                        data-testid="historial-membresia-tabla-cargado-por">
                                        {textoCargadoPor(s) ?? cargadoPorHistorial(s)}
                                    </td>
                                </tr>
                            );
                        })}
                        {suscripciones.length === 0 && (
                            <tr>
                                <td colSpan="9" className="py-6 text-center text-zinc-500 border border-zinc-500">
                                    Sin suscripciones
                                </td>
                            </tr>
                        )}
                    </Tabla>
                </div>
            </Card>
        </div>
    );
};


// Estados de un pedido del Bazar (mismos valores que el backend) para la etiqueta de color.
const ESTADOS_BAZAR = {
    pendiente: { label: 'Pendiente', clase: 'bg-amber-500/20 text-amber-200' },
    validado: { label: 'Validado', clase: 'bg-sky-500/20 text-sky-300' },
    entregado: { label: 'Entregado', clase: 'bg-emerald-500/20 text-emerald-300' },
    cancelado: { label: 'Cancelado', clase: 'bg-red-500/20 text-red-300' },
};

export const SeccionBazar = ({ datos, onPagina }) => {
    const t = datos.totales || {};
    const items = datos.items || [];

    return (
        <div className="space-y-5" data-testid="historial-bazar">
            <div className="grid grid-cols-2 md:grid-cols-4 gap-3">
                <Dato label="Pedidos" valor={num(t.pedidos)} destacado
                    testid="historial-bazar-pedidos" />
                <Dato label="Cobrados" valor={num(t.cobrados)} />
                <Dato label="Pendientes" valor={num(t.pendientes)} />
                <Dato label="Total cobrado" valor={clp(t.cobrado_clp)}
                    testid="historial-bazar-cobrado" />
            </div>

            <p className="text-xs text-zinc-500">
                Aparecen TODOS los pedidos, incluidos los que todavía no se validaron. El “Total
                cobrado” suma solo los validados y entregados: es el mismo Bazar que muestra la
                pestaña Pagos. El código de retiro se genera cuando el box valida el pedido.
            </p>

            <Card titulo="Pedidos del bazar">
                <Tabla columnas={['Fecha', 'Producto', 'Cant.', 'Total', 'Estado', 'Código',
                    'Entregado por', 'Entregado el']}>
                    {items.map((p) => {
                        const estado = ESTADOS_BAZAR[p.estado]
                            || { label: p.estado, clase: 'bg-zinc-700 text-zinc-200' };
                        return (
                            <tr key={p.id} data-testid="historial-pedido">
                                <td className="py-2 px-3 border border-zinc-500 text-zinc-200">{fechaCorta(p.fecha)}</td>
                                <td className="py-2 px-3 border border-zinc-500 text-zinc-300">{p.producto}</td>
                                <td className="py-2 px-3 border border-zinc-500 text-zinc-400">{num(p.cantidad)}</td>
                                <td className="py-2 px-3 border border-zinc-500 font-semibold text-zinc-100">{clp(p.total_clp)}</td>
                                <td className="py-2 px-3 border border-zinc-500">
                                    <span className={`px-2 py-0.5 rounded-full text-xs font-medium ${estado.clase}`}>
                                        {estado.label}
                                    </span>
                                </td>
                                <td className="py-2 px-3 border border-zinc-500 font-mono text-zinc-300">
                                    {p.codigo_retiro
                                        || <span className="font-sans text-zinc-600">—</span>}
                                </td>
                                <td className="py-2 px-3 border border-zinc-500 text-zinc-400">{p.entregado_por || '—'}</td>
                                <td className="py-2 px-3 border border-zinc-500 text-zinc-400">
                                    {p.entregado_en ? fechaCorta(p.entregado_en) : '—'}
                                </td>
                            </tr>
                        );
                    })}
                    {items.length === 0 && (
                        <tr>
                            <td colSpan="8" className="py-6 text-center text-zinc-500 border border-zinc-500">
                                Todavía no hay pedidos del bazar
                            </td>
                        </tr>
                    )}
                </Tabla>
                <Paginado paginado={datos.paginado} onPagina={onPagina}
                    testid="historial-paginado-bazar" />
            </Card>
        </div>
    );
};


export const SeccionRms = ({ datos, onPagina }) => {
    const t = datos.totales || {};
    const items = datos.items || [];
    const porCategoria = t.por_categoria || {};

    return (
        <div className="space-y-5" data-testid="historial-rms">
            <div className="grid grid-cols-2 md:grid-cols-4 gap-3">
                <Dato label="Movimientos con marca" valor={num(t.movimientos)} destacado />
                <Dato label="Registros" valor={num(t.registros)} />
                <Dato label="Fuerza" valor={num(porCategoria.fuerza || 0)} />
                <Dato label="Gimnasia" valor={num(porCategoria.gimnastico || 0)} />
            </div>

            <Card titulo="Mejor marca por movimiento">
                <Tabla columnas={['Movimiento', 'Categoría', 'Mejor marca', 'Registros', 'Última']}>
                    {items.map((i) => (
                        <tr key={i.id} data-testid="historial-rm">
                            <td className="py-2 px-3 border border-zinc-500 text-zinc-200">{i.movimiento_nombre}</td>
                            <td className="py-2 px-3 border border-zinc-500 capitalize text-zinc-400">{i.categoria}</td>
                            <td className="py-2 px-3 border border-zinc-500 font-semibold text-white">
                                {i.valor_mostrado}
                            </td>
                            <td className="py-2 px-3 border border-zinc-500 text-zinc-400">{num(i.registros)}</td>
                            <td className="py-2 px-3 border border-zinc-500 text-zinc-400">{fechaCorta(i.ultima_fecha)}</td>
                        </tr>
                    ))}
                    {items.length === 0 && (
                        <tr>
                            <td colSpan="5" className="py-6 text-center text-zinc-500 border border-zinc-500">
                                Sin marcas registradas
                            </td>
                        </tr>
                    )}
                </Tabla>
                <Paginado paginado={datos.paginado} onPagina={onPagina}
                    testid="historial-paginado-rms" />
            </Card>
        </div>
    );
};


const ESTADO_BENEFICIO = {
    vigente: 'bg-emerald-500/15 text-emerald-300',
    usado: 'bg-sky-500/15 text-sky-300',
    vencido: 'bg-zinc-700/40 text-zinc-300',
    anulado: 'bg-red-500/10 text-red-300',
};

export const SeccionBeneficios = ({ datos, onPagina, descuentosAplicados }) => {
    const t = datos.totales || {};
    const items = datos.items || [];
    // Convenio registrado del alumno: el backend lo manda SOLO mientras su plan en
    // curso sigue vigente (origen `porcentaje_vigente` + `vigente_hasta`). Con el
    // porcentaje en NULL (`convenio = null`) la tarjeta no se pinta. No es un
    // cobro, asi que no lleva montos de lista/cobrado.
    const convenio = datos.convenio || null;
    // "Descuentos aplicados" lo arma quien conoce las suscripciones del alumno
    // (la ficha del admin, con `utils/lineaDescuento.filasDescuentosAplicados`).
    // Si no se pasa la lista, la tarjeta no existe (vista del alumno).
    const tieneLista = Array.isArray(descuentosAplicados);

    return (
        <div className="space-y-5" data-testid="historial-beneficios">
            <div className="grid grid-cols-2 md:grid-cols-4 gap-3">
                <Dato label="Vigentes" valor={num(t.vigentes)} destacado />
                <Dato label="Usados" valor={num(t.usados)} />
                <Dato label="Vencidos" valor={num(t.vencidos)} />
                <Dato label="Anulados" valor={num(t.anulados)} />
            </div>

            {convenio && (
                <Card titulo="Convenio" testid="historial-beneficios-convenio">
                    <LineaDescuento convenio={datos.convenio} testid="historial-convenio" />
                    <p className="mt-1 text-xs text-zinc-500">
                        Porcentaje registrado en la ficha del alumno; se muestra mientras el plan
                        siga vigente. Los descuentos se definen al cargar el plan y valen solo
                        para ese cobro.
                    </p>
                </Card>
            )}

            {tieneLista && (
                <Card titulo="Descuentos aplicados" testid="beneficios-descuentos-aplicados">
                    {descuentosAplicados.length === 0 ? (
                        <p className="text-sm text-zinc-500" data-testid="descuentos-aplicados-vacio">
                            Todavía no tiene descuentos aplicados.
                        </p>
                    ) : (
                        <div className="space-y-3" data-testid="descuentos-aplicados-lista">
                            {descuentosAplicados.map((fila, indice) => {
                                const clave = fila.id ?? indice;
                                return (
                                    <div
                                        key={`descuento-aplicado-${clave}`}
                                        className="rounded-lg border border-zinc-700 bg-zinc-900/60 p-3"
                                        data-testid={`descuento-aplicado-${clave}`}
                                    >
                                        <div className="flex items-start justify-between gap-2">
                                            <p className="min-w-0 text-sm font-semibold text-zinc-100 break-words">
                                                {fila.plan}
                                            </p>
                                            {fila.vigente !== null && fila.vigente !== undefined && (
                                                <span
                                                    className={`shrink-0 rounded-full px-2 py-0.5 text-xs font-medium ${fila.vigente
                                                        ? 'bg-emerald-500/15 text-emerald-300'
                                                        : 'bg-zinc-700 text-zinc-300'}`}
                                                    data-testid={`descuento-aplicado-estado-${clave}`}
                                                >
                                                    {fila.vigente ? 'Vigente' : 'Vencido'}
                                                </span>
                                            )}
                                        </div>
                                        <LineaDescuento
                                            descuento={fila.descuento}
                                            testid={`descuento-aplicado-linea-${clave}`}
                                            className="mt-2"
                                        />
                                        {fila.vence && (
                                            <p
                                                className="mt-1 text-xs text-zinc-400"
                                                data-testid={`descuento-aplicado-vence-${clave}`}
                                            >
                                                Vale hasta {fila.vence}
                                            </p>
                                        )}
                                    </div>
                                );
                            })}
                        </div>
                    )}
                </Card>
            )}

            <Card titulo="Regalos del box">
                <Tabla columnas={['Beneficio', 'Estado', 'Dado', 'Vale hasta', 'Uso', 'Nota']}>
                    {items.map((b) => (
                        <tr key={b.id} data-testid="historial-beneficio">
                            <td className="py-2 px-3 border border-zinc-500 text-zinc-200">
                                {b.tipo_label}
                                <span className="ml-1 font-semibold text-white">
                                    {b.unidad === 'pct' ? `−${b.valor} %` : `${b.valor} clase${b.valor === 1 ? '' : 's'}`}
                                </span>
                            </td>
                            <td className="py-2 px-3 border border-zinc-500">
                                <span className={`inline-block rounded-full px-2 py-0.5 text-xs ${ESTADO_BENEFICIO[b.estado] || ''}`}>
                                    {b.estado}
                                </span>
                            </td>
                            <td className="py-2 px-3 border border-zinc-500 text-zinc-400">{fechaCorta(b.created_at)}</td>
                            <td className="py-2 px-3 border border-zinc-500 text-zinc-400">{fechaCorta(b.vigente_hasta)}</td>
                            <td className="py-2 px-3 border border-zinc-500 text-zinc-400">
                                {b.estado === 'usado'
                                    ? `${fechaCorta(b.usado_en)}${b.descuento_clp != null ? ` · $${b.descuento_clp.toLocaleString('es-CL')}` : ''}`
                                    : '—'}
                            </td>
                            <td className="py-2 px-3 border border-zinc-500 text-zinc-500">
                                {b.anulado_motivo
                                    || (b.avisado_por_correo ? 'avisado por correo' : 'sin correo')}
                            </td>
                        </tr>
                    ))}
                    {items.length === 0 && (
                        <tr>
                            <td colSpan="6" className="py-6 text-center text-zinc-500 border border-zinc-500">
                                Todavía no tiene beneficios
                            </td>
                        </tr>
                    )}
                </Tabla>
                <Paginado paginado={datos.paginado} onPagina={onPagina}
                    testid="historial-paginado-beneficios" />
            </Card>
        </div>
    );
};

// Sección → componente. La clave es el `id` que devuelve el backend.
const SECCIONES_RENDER = {
    resumen: SeccionResumen,
    asistencia: SeccionAsistencia,
    pagos: SeccionPagos,
    membresias: SeccionMembresias,
    bazar: SeccionBazar,
    rms: SeccionRms,
    beneficios: SeccionBeneficios,
};

// Pestañas del primer render (mientras llega la primera respuesta), con los mismos
// ids/labels que el servicio para no inventar un menú distinto al del backend.
const SECCIONES_UI = [
    { id: 'resumen', label: 'Resumen', disponible: true },
    { id: 'asistencia', label: 'Asistencia', disponible: true },
    { id: 'pagos', label: 'Pagos', disponible: true },
    { id: 'membresias', label: 'Membresías', disponible: true },
    { id: 'bazar', label: 'Bazar', disponible: true },
    { id: 'rms', label: 'RMs', disponible: true },
    { id: 'beneficios', label: 'Beneficios', disponible: true },
];


const PanelHistorial = ({ alumnoId = null }) => {
    const [searchParams, setSearchParams] = useSearchParams();
    const seccion = searchParams.get('seccion') || 'resumen';
    const [pagina, setPagina] = useState(1);

    // La URL la arma el hook: sin `alumnoId` usa la puerta del propio alumno (que nunca
    // trae la gestión del box).
    const {
        data: panel, isPending, isError, error: errorConsulta, refetch,
    } = usePanelHistorial({ alumnoId, seccion, pagina, porPagina: POR_PAGINA });

    // Compras del PROPIO alumno (incluye las pagadas sin plan activo). Sólo en su
    // vista: la ficha del box ya muestra la caja del alumno y el endpoint es del
    // token del alumno.
    const misPagosQ = useMisPagos({ enabled: !alumnoId });

    // "Cargando" sólo mientras NO hay nada que mostrar: al cambiar de sección o de página
    // se sigue viendo la anterior hasta que llega la nueva (`placeholderData`), sin
    // parpadeo en blanco. El error se DERIVA de la consulta (antes era un estado aparte
    // que había que limpiar a mano antes de cada carga).
    const cargando = isPending;
    const error = isError
        ? (errorConsulta?.response?.data?.detail || 'No se pudo cargar el historial.')
        : '';

    // Cambiar de sección vuelve a la página 1 (una sección más corta daría vacío).
    const irASeccion = (id) => {
        setPagina(1);
        setSearchParams({ seccion: id });
    };

    const secciones = panel?.secciones?.length ? panel.secciones : SECCIONES_UI;
    const Render = SECCIONES_RENDER[seccion] || SeccionResumen;
    const alumno = panel?.alumno;

    return (
        <div className="space-y-5" data-testid="historial-panel">
            {alumno && (
                <div className="bg-zinc-900 rounded-lg shadow p-5 flex flex-wrap items-center justify-between gap-3 min-w-0">
                    <div className="min-w-0">
                        <h2 className="text-xl font-bold text-white truncate">{alumno.nombre}</h2>
                        <p className="text-sm text-zinc-400 break-words">
                            {alumno.correo} · alumno desde {fecha(alumno.alumno_desde || alumno.created_at)}
                            {alumno.antiguedad_dias !== null
                                && ` (${num(alumno.antiguedad_dias)} días)`}
                        </p>
                    </div>
                    <span className="px-3 py-1 rounded-full text-xs font-medium bg-zinc-800 text-zinc-300 capitalize">
                        {alumno.estado || '—'}
                    </span>
                </div>
            )}

            {/* Tabs del historial. En móvil (<768px): scroll horizontal (swipe),
                cada pestaña con alto táctil ≥44px y sin encogerse (shrink-0) para
                que el texto no se corte ni se monten unas con otras. En ≥768px
                se ve EXACTAMENTE igual que hoy (variantes `max-md:`). */}
            <div className="flex gap-2 overflow-x-auto pb-1 max-md:snap-x" data-testid="historial-tabs">
                {secciones.map((s) => (
                    <button
                        key={s.id}
                        type="button"
                        data-testid={`historial-tab-${s.id}`}
                        disabled={!s.disponible}
                        title={s.disponible ? undefined : (s.motivo || 'No disponible')}
                        onClick={() => irASeccion(s.id)}
                        className={`max-md:shrink-0 max-md:inline-flex max-md:items-center max-md:justify-center max-md:min-h-11 max-md:snap-start px-4 py-2 rounded-lg text-sm font-semibold whitespace-nowrap transition ${
                            seccion === s.id
                                ? 'bg-orange-500/20 text-orange-300 ring-1 ring-orange-500/40'
                                : 'text-zinc-400 hover:bg-zinc-800 hover:text-zinc-200'
                        } ${!s.disponible ? 'opacity-40 cursor-not-allowed' : ''}`}
                    >
                        {s.label}
                    </button>
                ))}
            </div>

            {cargando && (
                <div className="flex justify-center py-16">
                    <div className="animate-spin rounded-full h-10 w-10 border-b-2 border-orange-500" />
                </div>
            )}

            {!cargando && error && (
                <div className="bg-red-500/10 border-l-4 border-red-500 rounded p-4 text-sm text-red-300"
                    data-testid="historial-error">
                    <p className="font-medium">⚠️ {error}</p>
                    <button type="button" onClick={() => refetch()}
                        className="mt-2 px-3 py-1 bg-red-600 text-white rounded text-xs font-bold hover:bg-red-700">
                        Reintentar
                    </button>
                </div>
            )}

            {!cargando && !error && panel && (
                <Render
                    datos={panel.datos || {}}
                    onPagina={setPagina}
                    misPagos={alumnoId ? null : misPagosQ.data}
                    misPagosError={alumnoId ? false : misPagosQ.isError}
                />
            )}
        </div>
    );
};

export default PanelHistorial;
