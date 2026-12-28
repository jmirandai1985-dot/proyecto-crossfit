import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { AlertTriangle, Bell, BellOff, CheckCheck, Inbox, RefreshCw, Trash2, X } from 'lucide-react';
import api from '../services/api';
import { useAuth } from '../context/AuthContext';
import {
    DIAS_VIGENCIA_NOTIFICACION, contarNoLeidas, filtrarVisibles, guardarOcultarLeidas,
    leerOcultarLeidas, ordenarPorSeveridad,
} from '../utils/notificacionesPanel';
import { CLASES_CAPA } from '../utils/capas';
// Ofertas de plan (Parte B): el aviso de oferta no navega a una pantalla, abre
// la HOJA con el detalle de la oferta y su botón Pagar.
import HojaOfertaPlan from './alumno/HojaOfertaPlan';
import { esAvisoOferta, TIPO_AVISO_OFERTA } from '../utils/ofertasPlan';

// ══════════════════════════════════════════════════════════════════════════
//  N-2 — Campana de notificaciones del ALUMNO (Layout del panel alumno)
//
//  Contrato de la UI:
//    * contador de NO leídas: consulta al montar + refresco cada 45 s y al
//      volver el foco a la ventana. Sin eso, el admin aprobaba un voucher o
//      entraba un pedido y el badge seguía en 0 hasta recargar la página;
//    * el panel se REFRESCA AL ABRIRLO y el refresco de fondo se PAUSA mientras
//      está abierto (no se pisa la lista que el usuario está leyendo);
//    * marcar una leída (PUT /{id}/leer) y marcar todas (PUT /leer-todas);
//    * BORRAR TODAS (DELETE /notificaciones?confirmar=N): soft-delete en el backend. El panel
//      muestra el número N y pide confirmación; si la cantidad cambió (llegó un aviso nuevo),
//      el backend responde 409 con el total real y no borra nada;
//    * LIMPIEZA DE VISTA (utils/notificacionesPanel.js): los avisos de más de 30
//      días no se listan ni cuentan en el badge, y "Ocultar leídas" deja el panel
//      sólo con lo pendiente (preferencia guardada en localStorage).
//    * estados de CARGA y de ERROR visibles, con Reintentar (sin catch mudo).
//
//  Endpoints: todos derivan el `alumno_id` del token JWT (notificaciones.py),
//  así que la campana nunca manda el id de otro alumno.
// ══════════════════════════════════════════════════════════════════════════

const formatearFecha = (iso) => {
    if (!iso) return '';
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return '';
    return d.toLocaleString('es-CL', {
        day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit',
    });
};

const ETIQUETAS_TIPO = {
    aprobado: 'Plan aprobado',
    rechazado: 'Plan rechazado',
    // Cobro RECURRENTE de Mercado Pago y baja del cobro automático
    // (services/suscripciones_mp.py). El `tipo` es EXACTO al que escribe el
    // backend: `notificaciones.tipo` es VARCHAR(20), así que la cancelación usa
    // la forma corta `susc_cancelada` (21 caracteres no entran).
    cobro_aprobado: 'Cobro mensual aprobado',
    cobro_rechazado: 'Cobro mensual rechazado',
    susc_cancelada: 'Suscripción cancelada',
    suscripcion_pausada: 'Suscripción pausada',
    plan_activo: 'Plan activo',
    // Solicitud de plan con voucher: la pide el alumno y la revisa el ADMIN
    // (solicitudes_planes.py -> notificar_admins_del_tenant).
    plan_solicitado: 'Solicitud de plan (voucher)',
    // Cobro ONLINE de un plan (services/pagos.py -> admins del box). No es
    // `plan_solicitado`: acá no hay comprobante que revisar, hay un pago de
    // Mercado Pago que se mira en "Pagos del día".
    plan_pagado_online: 'Pago online de plan',
    // Alertas de un pago APROBADO que NO activó el plan (services/pagos.py,
    // `_alertar_admins`). Sin estas etiquetas la campana mostraba el slug crudo
    // (`pago_aprobado_solicitud_rechazada`). El texto dice qué pasó y qué hacer:
    // activar el plan desde la ficha del alumno o devolver el dinero.
    pago_aprobado_solicitud_rechazada: 'Pago aprobado sin plan (solicitud cerrada)',
    pago_aprobado_en_cola: 'Pago aprobado sin plan (ya tiene plan en cola)',
    pago_monto_no_coincide: 'Pago con monto distinto',
    pago_aprobado_sin_plan: 'Pago aprobado sin plan',
    pago_bazar_sin_pedido: 'Pago del Bazar sin pedido',
    pago_bazar_pedido_vencido: 'Pago del Bazar con pedido vencido',
    // Alta de alumno por autoservicio (alumnos.py -> admins del box).
    alumno_nuevo: 'Alumno nuevo',
    // Premio por ciclo de referidos (services/tramos_referidos_service.py): la
    // campana avisa al admin al cerrar el ciclo del alumno.
    tramo_referido: 'Premio por ciclo de referidos',
    // Cobertura de emergencia: un coach cubrió una clase que no era suya
    // (core/dependencies.py -> admins del box).
    emergencia: 'Cobertura de emergencia',
    // Bazar: aviso de campana al admin del box y al alumno dueño (pedidos.py).
    pedido_nuevo: 'Pedido nuevo (Bazar)',
    pedido_validado: 'Pedido validado',
    pedido_entregado: 'Pedido entregado',
    // Datos bancarios del box: los guarda un admin en /admin/configuracion y los DEMÁS
    // admins del box se enteran por acá (api/v1/configuracion.py, I1).
    config_bancaria: 'Datos bancarios actualizados',
    // Supervisión → Coach (B3/B4): el admin asignó, reasignó o liberó una clase
    // y el coach se entera por SU campana (services/asignaciones_clases.py).
    clase_asignada: 'Clase asignada',
    clase_reasignada: 'Clase reasignada',
    clase_liberada: 'Clase liberada',
    // Oferta de plan (Parte A): el box le ofrece un plan promo al alumno. El
    // aviso se borra solo cuando el alumno paga o el admin anula la oferta.
    [TIPO_AVISO_OFERTA]: 'Oferta de plan',
};

// Pantalla propia de cada tipo de aviso: la fila navega al hacer click. El
// backend no guarda URLs, así que el destino se deriva del `tipo` (igual que
// hace la tabla de Notificaciones Enviadas con destinoNotificacion.js).
const DESTINOS_TIPO = {
    // Tanda 4: los pendientes del box viven en UNA pantalla con pestañas. Cada aviso
    // abre la pestaña que lo resuelve (antes: pedidos -> `/admin/pedidos`, plan ->
    // Dashboard y alta -> `/admin/alumnos-pendientes`, así que el admin aterrizaba
    // en tres lugares distintos para hacer la misma ronda).
    pedido_nuevo: '/admin/pendientes?tab=pedidos',
    pedido_validado: '/alumno/mis-pedidos',
    pedido_entregado: '/alumno/mis-pedidos',
    // Planes: la solicitud con comprobante se aprueba en la pestaña Solicitudes; el
    // alumno ve el estado de su trámite en su pantalla de solicitar plan.
    plan_solicitado: '/admin/pendientes?tab=solicitudes',
    // Pago online: la tarjeta/pantalla que muestra los cobros del día con su
    // estado (Activo / Pendiente de activar). Antes este aviso era
    // `plan_solicitado` y abría la pestaña de vouchers, que para un cobro online
    // está vacía.
    plan_pagado_online: '/admin/pagos-del-dia',
    // Pago aprobado que quedó sin activar: se revisa y se resuelve en "Pagos del
    // día" (donde está el cobro con su estado real).
    pago_aprobado_solicitud_rechazada: '/admin/pagos-del-dia',
    pago_aprobado_en_cola: '/admin/pagos-del-dia',
    pago_monto_no_coincide: '/admin/pagos-del-dia',
    pago_aprobado_sin_plan: '/admin/pagos-del-dia',
    // Los pagos del Bazar se revisan en la pestaña Pedidos de Pendientes.
    pago_bazar_sin_pedido: '/admin/pendientes?tab=pedidos',
    pago_bazar_pedido_vencido: '/admin/pendientes?tab=pedidos',
    aprobado: '/alumno/mi-historial?seccion=membresias',
    rechazado: '/alumno/mi-historial?seccion=membresias',
    // Cobro recurrente y baja del cobro automático (Mercado Pago): la pantalla
    // donde el alumno revisa su medio de pago y, si hace falta, reactiva el plan.
    cobro_aprobado: '/alumno/solicitar-plan',
    cobro_rechazado: '/alumno/solicitar-plan',
    susc_cancelada: '/alumno/solicitar-plan',
    suscripcion_pausada: '/alumno/solicitar-plan',
    // Alta de alumno: los que se registraron solos esperan activación en Registros.
    alumno_nuevo: '/admin/pendientes?tab=registros',
    // Premio por ciclo de referidos (services/tramos_referidos_service.py): la
    // campana avisa al admin cuando el premio ya se aplicó (o quedó guardado).
    tramo_referido: '/admin/marketing?tab=referidos',
    // Cobertura de emergencia: la grilla de Supervisión (marca "emergencia").
    emergencia: '/admin/supervision-clases',
    // Datos bancarios del box: la pantalla que los edita (sólo admin).
    config_bancaria: '/admin/configuracion',
    // Los avisos de clase van SIEMPRE a un coach: su grilla semanal, que desde el retiro de
    // "Gestión de Clases" es la sub-pestaña Clases del panel (`?tab=clases`). Antes apuntaban
    // a la pantalla vieja de Gestión de Clases: esa pantalla ya no existe (menú, ruta y
    // archivo) y el aviso tiene que llevar a un lugar que el coach reconozca.
    clase_asignada: '/coach/dashboard?tab=clases',
    clase_reasignada: '/coach/dashboard?tab=clases',
    clase_liberada: '/coach/dashboard?tab=clases',
};

// Rol(es) que pueden abrir cada destino. Evita ofrecer (y seguir) un link a una
// pantalla de otro rol si un aviso llegara a un destinatario inesperado: en ese
// caso la fila queda sin link, pero se puede leer y marcar como leída.
// La campana es la MISMA para alumno, admin y coach (Layout.jsx).
const ROLES_POR_TIPO = {
    pedido_nuevo: ['administrador', 'admin'],
    pedido_validado: ['alumno'],
    pedido_entregado: ['alumno'],
    plan_solicitado: ['administrador', 'admin'],
    plan_pagado_online: ['administrador', 'admin'],
    // Alertas de cobro (services/pagos.py): son para los admins del box.
    pago_aprobado_solicitud_rechazada: ['administrador', 'admin'],
    pago_aprobado_en_cola: ['administrador', 'admin'],
    pago_monto_no_coincide: ['administrador', 'admin'],
    pago_aprobado_sin_plan: ['administrador', 'admin'],
    pago_bazar_sin_pedido: ['administrador', 'admin'],
    pago_bazar_pedido_vencido: ['administrador', 'admin'],
    aprobado: ['alumno'],
    rechazado: ['alumno'],
    // Cobro recurrente y baja del cobro automático: son avisos del ALUMNO (el
    // backend los crea con `notificar_alumno`).
    cobro_aprobado: ['alumno'],
    cobro_rechazado: ['alumno'],
    susc_cancelada: ['alumno'],
    suscripcion_pausada: ['alumno'],
    alumno_nuevo: ['administrador', 'admin'],
    tramo_referido: ['administrador', 'admin'],
    emergencia: ['administrador', 'admin'],
    config_bancaria: ['administrador', 'admin'],
    clase_asignada: ['coach'],
    clase_reasignada: ['coach'],
    clase_liberada: ['coach'],
    // La oferta de plan es del ALUMNO: se le ofrece a él y la hoja usa su token
    // (`GET /ofertas-plan/mias`). Otro rol no ve la hoja ni el link.
    [TIPO_AVISO_OFERTA]: ['alumno'],
};

// Tipos de aviso que NO navegan a una pantalla: abren la hoja de ofertas.
const abreHojaDeOfertas = (tipo) => esAvisoOferta(tipo);

/** Ruta del aviso para el rol actual (null = la fila NO navega).
 *
 * Acepta las DOS formas de destino que conviven en el proyecto: el string pelado
 * (este mapa) y el objeto `{ path }` (el de `kpis/destinoNotificacion.js`, que
 * además lleva `label`/`conAlumno`). Sin normalizar, una entrada con forma de
 * objeto llegaría tal cual a `navigate()` y el clic no llevaría a ningún lado.
 */
const destinoDe = (tipo, rol) => {
    const destino = DESTINOS_TIPO[tipo];
    if (!destino) return null;
    const roles = ROLES_POR_TIPO[tipo];
    if (roles && !roles.includes(rol)) return null;
    return typeof destino === 'string' ? destino : (destino.path || null);
};

const CampanaNotificaciones = () => {
    // El rol decide si un aviso puede abrir su pantalla (ROLES_POR_TIPO): la
    // misma campana la usan alumno, admin y —desde B4— el coach.
    const { rol } = useAuth();
    const [abierto, setAbierto] = useState(false);
    const [noLeidas, setNoLeidas] = useState(0);
    const [contadorError, setContadorError] = useState('');
    const [notificaciones, setNotificaciones] = useState([]);
    const [cargando, setCargando] = useState(false);
    const [error, setError] = useState('');
    const [accionando, setAccionando] = useState(false);
    // Borrado masivo con confirmación por N (el backend exige `confirmar=N`).
    const [confirmandoBorrado, setConfirmandoBorrado] = useState(false);
    const [avisoBorrado, setAvisoBorrado] = useState('');
    // "Sólo pendientes": preferencia de la vista, no del servidor (no hay DELETE).
    const [ocultarLeidas, setOcultarLeidas] = useState(() => leerOcultarLeidas());
    // Hoja de ofertas (Parte B): se abre al tocar el aviso de oferta. El aviso
    // sigue en la campana mientras el backend no lo borre (al pagar o al anular).
    const [hojaOferta, setHojaOferta] = useState(false);
    // Mensaje que deja la hoja al cerrarse (p. ej. la oferta ya no existe). Vive
    // acá para que el alumno lo lea aunque la hoja ya no esté en pantalla.
    const [avisoOferta, setAvisoOferta] = useState('');
    const navigate = useNavigate();

    // ── Contador: consulta al montar + refresco de fondo (ver el efecto de abajo) ──
    const cargarContador = useCallback(async () => {
        try {
            const { data } = await api.get('/api/v1/notificaciones',
                { params: { solo_no_leidas: true } });
            // El backend ya filtra las leídas, pero NO las vencidas: el badge tiene
            // que contar lo mismo que se ve al abrir el panel.
            setNoLeidas(contarNoLeidas(Array.isArray(data) ? data : []));
            setContadorError('');
        } catch (e) {
            console.error('No se pudo consultar las notificaciones no leídas:', e);
            setContadorError('No se pudo consultar el contador de notificaciones.');
        }
    }, []);

    useEffect(() => { cargarContador(); }, [cargarContador]);

    // ── F4: el contador se entera SOLO de los avisos nuevos ──
    // El aviso lo provoca OTRO usuario (el alumno sube el voucher, compra en el
    // Bazar, se registra) mientras el admin puede estar en cualquier pantalla:
    // sin este refresco el badge sólo cambiaba al recargar la página. Mismo
    // intervalo que la grilla de Supervisión (45 s) y también al volver el foco
    // a la ventana (el caso más común: volver después de estar en otra app).
    // Se PAUSA con el panel abierto: la lista se refresca al abrirlo y el usuario
    // puede estar leyéndola (no se pisa).
    useEffect(() => {
        const vigilarContador = () => {
            if (!abierto) cargarContador();
        };
        const intervalo = setInterval(vigilarContador, 45000);
        window.addEventListener('focus', vigilarContador);
        return () => {
            clearInterval(intervalo);
            window.removeEventListener('focus', vigilarContador);
        };
    }, [cargarContador, abierto]);

    // ── Lista: se pide cada vez que se ABRE el panel ──
    const cargarLista = useCallback(async () => {
        setCargando(true);
        setError('');
        try {
            const { data } = await api.get('/api/v1/notificaciones');
            const lista = Array.isArray(data) ? data : [];
            setNotificaciones(lista);
            setNoLeidas(contarNoLeidas(lista));
            setContadorError('');
        } catch (e) {
            console.error('No se pudieron cargar las notificaciones:', e);
            setError('No se pudieron cargar tus notificaciones. Verifica la conexión '
                + 'con el servidor e intenta de nuevo.');
        } finally {
            setCargando(false);
        }
    }, []);

    const togglePanel = () => {
        if (abierto) {
            setAbierto(false);
            // Un diálogo de borrado abierto no sobrevive al cierre del panel.
            setConfirmandoBorrado(false);
            return;
        }
        setAbierto(true);
        cargarLista();
    };

    // ── Marcar una como leída ──
    const marcarLeida = async (id) => {
        setAccionando(true);
        setError('');
        try {
            await api.put(`/api/v1/notificaciones/${id}/leer`);
            // Actualización local: no hace falta repedir la lista.
            setNotificaciones((prev) => prev.map(
                (n) => (n.id === id ? { ...n, leida: true } : n)));
            setNoLeidas((n) => Math.max(0, n - 1));
        } catch (e) {
            console.error('No se pudo marcar la notificación como leída:', e);
            setError('No se pudo marcar la notificación como leída. Intenta de nuevo.');
        } finally {
            setAccionando(false);
        }
    };

    // ── Marcar todas como leídas ──
    const marcarTodas = async () => {
        setAccionando(true);
        setError('');
        try {
            await api.put('/api/v1/notificaciones/leer-todas');
            setNotificaciones((prev) => prev.map((n) => ({ ...n, leida: true })));
            setNoLeidas(0);
        } catch (e) {
            console.error('No se pudieron marcar todas las notificaciones:', e);
            setError('No se pudieron marcar todas como leídas. Intenta de nuevo.');
        } finally {
            setAccionando(false);
        }
    };

    // ── Cuántos avisos borraría "Borrar todas" ──
    // Todos menos los de OFERTA de plan: el aviso de oferta es el único camino del
    // alumno a su oferta y el backend no lo borra nunca desde acá (se borra solo al
    // pagar o al anular la oferta). El N que se muestra y se confirma tiene que
    // excluirlo — si no, el backend respondería 409.
    const cantidadBorrable = useMemo(
        () => notificaciones.filter((n) => n.tipo !== TIPO_AVISO_OFERTA).length,
        [notificaciones],
    );

    // ── Borrar todas (soft-delete con confirmación por N) ──
    // El panel muestra el N y pide confirmación; el request manda `confirmar=N`. Si entre el
    // diálogo y el click llegó un aviso nuevo, el backend responde 409 con el total real: se
    // muestra y se recarga la lista. Desde este arreglo, `cantidad` es `cantidadBorrable`
    // (el listado menos los avisos de oferta de plan), porque el backend NUNCA borra ésos:
    // así el N que se ve y se confirma es exactamente el N que el backend borra.
    const borrarTodas = async () => {
        const cantidad = cantidadBorrable;
        setAccionando(true);
        setError('');
        setAvisoBorrado('');
        try {
            const { data } = await api.delete('/api/v1/notificaciones', {
                params: { confirmar: cantidad },
            });
            // El aviso de oferta de plan NO se borra: se recarga la lista para que
            // siga a la vista (y el badge cuente solo lo que quedó vivo).
            await cargarLista();
            setConfirmandoBorrado(false);
            setAvisoBorrado(`Se borraron ${data?.eliminadas ?? cantidad} notificaciones.`);
        } catch (e) {
            const detalle = e.response?.data?.detail;
            const totalActual = (detalle && typeof detalle === 'object')
                ? detalle.total_actual
                : null;
            console.error('No se pudieron borrar las notificaciones:', e);
            setError(totalActual !== null && totalActual !== undefined
                ? `La cantidad de notificaciones cambió (ahora hay ${totalActual}). `
                    + 'Revisa y confirma de nuevo.'
                : 'No se pudieron borrar las notificaciones. Intenta de nuevo.');
            setConfirmandoBorrado(false);
            // Resincroniza el N real con el backend.
            cargarLista();
        } finally {
            setAccionando(false);
        }
    };

    // ── Limpieza de la vista (ver utils/notificacionesPanel.js) ──
    // Se calcula sobre lo que ya está en memoria: no hay request extra. El ORDEN es por
    // severidad (críticas primero) y, dentro de cada nivel, lo más nuevo arriba.
    const visibles = useMemo(
        () => ordenarPorSeveridad(filtrarVisibles(notificaciones, { ocultarLeidas })),
        [notificaciones, ocultarLeidas],
    );

    // ¿Quedó vacío por VENCIMIENTO o sólo porque el usuario ocultó las leídas? El
    // aviso de los 30 días sólo tiene sentido en el primer caso.
    const todoVencido = useMemo(
        () => notificaciones.length > 0
            && filtrarVisibles(notificaciones, { ocultarLeidas: false }).length === 0,
        [notificaciones],
    );

    const alternarOcultarLeidas = () => {
        const siguiente = !ocultarLeidas;
        setOcultarLeidas(siguiente);
        guardarOcultarLeidas(siguiente);
    };

    // Ir a la pantalla del aviso (si el tipo tiene una) y cerrar el panel.
    const abrirDestino = (tipo) => {
        const destino = destinoDe(tipo, rol);
        if (!destino) return;
        setAbierto(false);
        navigate(destino);
    };

    // Aviso de OFERTA: no hay pantalla de destino; se abre la hoja con el
    // detalle (nombre, precio, clases por mes y duración) y el botón Pagar.
    const abrirHojaOferta = () => {
        setAbierto(false);
        setAvisoOferta('');
        setHojaOferta(true);
    };

    // La hoja devuelve el mensaje con el que se cerró (si lo hay) para poder
    // mostrarlo aunque la hoja ya no esté montada.
    const cerrarHojaOferta = (mensaje) => {
        setHojaOferta(false);
        if (mensaje) setAvisoOferta(mensaje);
    };

    return (
        <div className="relative">
            <button
                type="button"
                onClick={togglePanel}
                aria-label="Notificaciones"
                aria-expanded={abierto}
                title="Notificaciones"
                className="relative p-2 rounded-lg text-zinc-300 hover:text-white hover:bg-zinc-800 transition-colors"
            >
                <Bell className="w-5 h-5" />
                {noLeidas > 0 && (
                    <span
                        aria-label={`${noLeidas} notificaciones sin leer`}
                        className="absolute -top-0.5 -right-0.5 min-w-[18px] h-[18px] px-1 rounded-full bg-orange-500 text-white text-[10px] font-bold flex items-center justify-center"
                    >
                        {noLeidas > 99 ? '99+' : noLeidas}
                    </span>
                )}
            </button>


            {abierto && (
                <>
                    {/* Cierra al hacer click fuera del panel */}
                    <button
                        type="button"
                        aria-label="Cerrar notificaciones"
                        onClick={() => setAbierto(false)}
                        className="fixed inset-0 z-40 cursor-default"
                    />
                    {/* En mobile el panel se ancla al VIEWPORT (fixed, de borde a borde con
                        un margen de 8px). Antes era `absolute right-0 w-80` colgado de la
                        campana: en un teléfono de 360px la campana está a ~50px del borde
                        derecho, así que el panel arrancaba en x=-10 y se comía las primeras
                        letras ("lotificaciones", "LAN APROBADO"). Desde `sm` vuelve a ser
                        un dropdown normal, alineado a la derecha de la campana. */}
                    <div
                        role="dialog"
                        aria-label="Notificaciones"
                        className={`fixed inset-x-2 top-[calc(env(safe-area-inset-top)+4.5rem)] max-h-[70vh] overflow-y-auto overscroll-contain rounded-xl border border-zinc-800 bg-zinc-900 shadow-2xl sm:absolute sm:inset-x-auto sm:right-0 sm:top-full sm:mt-2 sm:w-96 sm:max-w-[calc(100vw-2rem)] ${CLASES_CAPA.notificaciones}`}
                    >
                        <div className="flex items-center justify-between px-4 py-3 border-b border-zinc-800">
                            <p className="text-sm font-semibold text-zinc-100">
                                Notificaciones
                                {noLeidas > 0 && (
                                    <span className="ml-2 text-xs font-normal text-orange-400">
                                        {noLeidas} sin leer
                                    </span>
                                )}
                            </p>
                            <div className="flex items-center gap-1">
                                <button
                                    type="button"
                                    onClick={alternarOcultarLeidas}
                                    aria-pressed={ocultarLeidas}
                                    title={ocultarLeidas
                                        ? 'Mostrar también las leídas'
                                        : 'Ocultar las leídas'}
                                    aria-label={ocultarLeidas
                                        ? 'Mostrar también las notificaciones leídas'
                                        : 'Ocultar las notificaciones leídas'}
                                    className={`p-1.5 rounded-lg hover:bg-zinc-800 transition-colors ${
                                        ocultarLeidas
                                            ? 'text-orange-400 hover:text-orange-300'
                                            : 'text-zinc-400 hover:text-white'
                                    }`}
                                >
                                    {ocultarLeidas
                                        ? <Bell className="w-4 h-4" />
                                        : <BellOff className="w-4 h-4" />}
                                </button>
                                <button
                                    type="button"
                                    onClick={marcarTodas}
                                    disabled={accionando || noLeidas === 0}
                                    title="Marcar todas como leídas"
                                    aria-label="Marcar todas como leídas"
                                    className="p-1.5 rounded-lg text-zinc-400 hover:text-emerald-400 hover:bg-zinc-800 disabled:opacity-40 disabled:hover:text-zinc-400 transition-colors"
                                >
                                    <CheckCheck className="w-4 h-4" />
                                </button>
                                <button
                                    type="button"
                                    onClick={() => { setConfirmandoBorrado(true); setAvisoBorrado(''); }}
                                    disabled={accionando || cantidadBorrable === 0}
                                    title="Borrar todas"
                                    aria-label="Borrar todas las notificaciones"
                                    data-testid="borrar-todas-notificaciones"
                                    className="p-1.5 rounded-lg text-zinc-400 hover:text-red-400 hover:bg-zinc-800 disabled:opacity-40 disabled:hover:text-zinc-400 transition-colors"
                                >
                                    <Trash2 className="w-4 h-4" />
                                </button>
                                <button
                                    type="button"
                                    onClick={() => setAbierto(false)}
                                    aria-label="Cerrar panel de notificaciones"
                                    className="p-1.5 rounded-lg text-zinc-400 hover:text-white hover:bg-zinc-800 transition-colors"
                                >
                                    <X className="w-4 h-4" />
                                </button>
                            </div>
                        </div>

                        {contadorError && (
                            <div className="px-4 py-2 text-[11px] text-amber-300 bg-amber-500/10 border-b border-amber-500/20">
                                ⚠️ {contadorError}
                            </div>
                        )}

                        {error && (
                            <div className="px-4 py-3 border-b border-zinc-800 bg-red-500/10">
                                <p className="text-xs text-red-300 flex items-start gap-2">
                                    <AlertTriangle className="w-4 h-4 shrink-0 mt-0.5" />
                                    <span>{error}</span>
                                </p>
                                <button
                                    type="button"
                                    onClick={cargarLista}
                                    className="mt-2 inline-flex items-center gap-1.5 text-xs font-semibold text-red-200 hover:text-white"
                                >
                                    <RefreshCw className="w-3.5 h-3.5" /> Reintentar
                                </button>
                            </div>
                        )}

                        {avisoBorrado && (
                            <div className="px-4 py-2 text-[11px] text-emerald-300 bg-emerald-500/10 border-b border-emerald-500/20"
                                data-testid="aviso-borrado-notificaciones">
                                ✓ {avisoBorrado}
                            </div>
                        )}

                        {confirmandoBorrado && cantidadBorrable > 0 && (
                            <div className="px-4 py-3 border-b border-red-500/30 bg-red-500/10"
                                data-testid="confirmar-borrar-todas">
                                <p className="text-xs text-red-200">
                                    ¿Borrar <strong>{cantidadBorrable}</strong>{' '}
                                    {cantidadBorrable === 1 ? 'notificación' : 'notificaciones'}?
                                    Dejan de mostrarse en tu panel (incluye las de más de 30 días).
                                </p>
                                <div className="mt-2 flex flex-wrap gap-2">
                                    <button
                                        type="button"
                                        onClick={borrarTodas}
                                        disabled={accionando}
                                        data-testid="confirmar-borrar-todas-si"
                                        className="px-3 py-1.5 rounded-md bg-red-600 text-white text-xs font-bold hover:bg-red-500 disabled:opacity-50"
                                    >
                                        Sí, borrar {cantidadBorrable}
                                    </button>
                                    <button
                                        type="button"
                                        onClick={() => setConfirmandoBorrado(false)}
                                        disabled={accionando}
                                        className="px-3 py-1.5 rounded-md bg-zinc-800 text-zinc-200 text-xs font-semibold hover:bg-zinc-700"
                                    >
                                        Cancelar
                                    </button>
                                </div>
                            </div>
                        )}

                        {cargando ? (
                            <p className="px-4 py-8 text-center text-sm text-zinc-400">
                                Cargando notificaciones…
                            </p>
                        ) : (!error && visibles.length === 0) ? (
                            <div className="px-4 py-8 text-center text-sm text-zinc-400">
                                <Inbox className="w-8 h-8 mx-auto mb-2 text-zinc-600" />
                                {notificaciones.length === 0
                                    ? 'No tienes notificaciones.'
                                    : 'No hay notificaciones recientes.'}
                                {todoVencido && (
                                    <p className="mt-2 text-[11px] text-zinc-500">
                                        Los avisos de más de {DIAS_VIGENCIA_NOTIFICACION} días
                                        dejan de mostrarse.
                                    </p>
                                )}
                                {ocultarLeidas && (
                                    <button
                                        type="button"
                                        onClick={alternarOcultarLeidas}
                                        className="mt-3 inline-flex items-center gap-1.5 text-xs font-semibold text-orange-400 hover:text-orange-300"
                                    >
                                        <Bell className="w-3.5 h-3.5" /> Ver también las leídas
                                    </button>
                                )}
                            </div>
                        ) : (
                            <ul className="divide-y divide-zinc-800">
                                {visibles.map((n) => {
                                    // Oferta de plan: abre la hoja (no navega a una
                                    // pantalla). El resto sigue yendo a su destino.
                                    const oferta = abreHojaDeOfertas(n.tipo);
                                    const destino = oferta ? null : destinoDe(n.tipo, rol);
                                    const accionable = oferta || Boolean(destino);
                                    const abrir = oferta
                                        ? abrirHojaOferta
                                        : () => abrirDestino(n.tipo);
                                    return (
                                    <li key={n.id}
                                        {...(oferta ? { 'data-testid': 'oferta-aviso' } : {})}
                                        {...(accionable ? {
                                            onClick: abrir,
                                            role: 'button',
                                            tabIndex: 0,
                                            onKeyDown: (e) => {
                                                if (e.key === 'Enter' || e.key === ' ') {
                                                    e.preventDefault();
                                                    abrir();
                                                }
                                            },
                                        } : {})}
                                        className={`px-4 py-3 ${n.leida ? 'opacity-60' : ''} ${accionable ? 'cursor-pointer hover:bg-zinc-800/60 transition-colors' : ''}`}>
                                        <div className="flex items-start justify-between gap-2">
                                            <div className="min-w-0">
                                                <p className="text-[11px] uppercase tracking-wide text-orange-400 font-semibold">
                                                    {!n.leida && (
                                                        <span className="inline-block w-1.5 h-1.5 rounded-full bg-orange-400 mr-1.5 align-middle" />
                                                    )}
                                                    {ETIQUETAS_TIPO[n.tipo] || n.tipo || 'Aviso'}
                                                </p>
                                                <p className="text-sm text-zinc-100 mt-0.5 break-words">
                                                    {n.mensaje}
                                                </p>
                                                <p className="text-[11px] text-zinc-500 mt-1">
                                                    {formatearFecha(n.created_at)}
                                                </p>
                                            </div>
                                            {!n.leida && (
                                                <button
                                                    type="button"
                                                    onClick={(e) => {
                                                        e.stopPropagation();
                                                        void marcarLeida(n.id);  // fire-and-forget: la función ya pinta su propio error
                                                    }}
                                                    disabled={accionando}
                                                    className="shrink-0 text-[11px] font-semibold text-emerald-400 hover:text-emerald-300 disabled:opacity-40"
                                                >
                                                    Marcar leída
                                                </button>
                                            )}
                                        </div>
                                    </li>
                                    );
                                })}
                            </ul>
                        )}
                    </div>
                </>
            )}

            {/* Hoja de ofertas (Parte B). Vive FUERA del panel: el panel se cierra
                al abrirla y la hoja se queda con la oferta que el alumno tocó.
                Cuando la hoja se cierra con un mensaje (la oferta ya no existe),
                éste se lee en el aviso de abajo. */}
            <HojaOfertaPlan isOpen={hojaOferta} onCerrar={cerrarHojaOferta} />

            {avisoOferta && (
                <div
                    role="status"
                    data-testid="oferta-aviso-error"
                    className={`fixed inset-x-3 bottom-4 rounded-lg border-l-4 border-amber-500 bg-zinc-900 px-3 py-2 text-sm text-amber-200 shadow-2xl ${CLASES_CAPA.modalAviso}`}
                >
                    <div className="flex items-start justify-between gap-3">
                        <p className="min-w-0 break-words">{avisoOferta}</p>
                        <button
                            type="button"
                            onClick={() => setAvisoOferta('')}
                            aria-label="Cerrar aviso"
                            className="shrink-0 rounded px-1 text-zinc-400 hover:text-zinc-100"
                        >
                            ×
                        </button>
                    </div>
                </div>
            )}
        </div>
    );
};

export default CampanaNotificaciones;

