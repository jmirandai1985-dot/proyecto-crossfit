/**
 * Datos y reglas compartidas por el Dashboard admin (escritorio y móvil).
 *
 * Reglas de negocio que viven acá para que las dos vistas no diverjan:
 *  - Alumnos activos: `/admin/alumnos-activos` (fuente única
 *    `dashboard_admin.ids_alumnos_activos`): rol alumno, usuario activo, NO
 *    es_prueba, suscripción activa vigente HOY (día chileno) de CUALQUIER plan
 *    EXCEPTO el "Pase de regreso". Es la MISMA base que usan `/kpis/churn`
 *    (`total_activos`), Reportes y `/desglose/activos`, así que el riesgo es por
 *    construcción un subconjunto de los activos. NO confundir con los "alumnos
 *    con plan comercial" de `metricas_service.alumnos_vigentes` (dinero/MRR).
 *  - Alumnos en riesgo: `criticos_activos + altos_activos` de `/kpis/churn`
 *    (predicciones intersectadas con los alumnos activos). La lista de
 *    Fidelización sigue mostrando todas las predicciones del box; el CONTADOR
 *    de la tarjeta es el de activos. Con 0 predicciones el modelo todavía no
 *    tiene datos y la UI dice "pendiente de reentrenar".
 *  - Conversión, asistencia real y ocupación: MES EN CURSO (hoy en Chile),
 *    calculado EN VIVO por `GET /kpis/mes-en-curso` — el mes en curso todavía no
 *    tiene fila en `monthly_kpis` (el job BI publica al cierre).
 *  - Conversión: SIN mínimo de base. Se publica el porcentaje y el conteo
 *    ("2 de 3 pagaron") con los alumnos que empezaron prueba este mes. Con 0
 *    alumnos en prueba se publica 0% y el hint lo explica.
 *  - OCUPACIÓN = asistencias marcadas / CUPO MÁXIMO de las clases CON ASISTENCIA
 *    MARCADA (`metricas_service.ocupacion_promedio`). ASISTENCIA REAL = asistencias
 *    marcadas / RESERVAS CONFIRMADAS de esas mismas clases
 *    (`metricas_service.asistencia_real_detalle`). Sin umbral de cobertura: se
 *    publica desde la primera clase marcada. Son dos denominadores distintos:
 *    ocupación mide uso del cupo; asistencia real mide cumplimiento de reservas.
 *    El panel de ocupación usa exactamente la misma fórmula que la tarjeta.
 *  - Negocio del mes: MISMA fuente que Kpis (`/kpis/desglose/*`).
 *    · Ingreso neto del mes: `/kpis/desglose/ingresos?periodo=mes` (transacciones
 *      ingreso − egreso del mes, sin cuentas `es_prueba`).
 *    · Ventas Bazar: `/kpis/desglose/bazar` (pedidos cobrados `validado/entregado`).
 *    · Membresías del mes: `/admin/membresias-mes` → `membresias_vendidas`
 *      (filas de `transacciones_financieras` ingreso/membresía reales del mes;
 *      plan resuelto por referencia) + `cargas_sin_cobro` como línea APARTE que
 *      nunca se suma al total.
 *    · MRR: `/admin/mrr` (fuente ÚNICA `metricas_service.mrr`, corte HOY en
 *      Chile): principal = CONFIRMADO (suscripción con pago/transacción); el
 *      ESTIMADO (cargas sin cobro a precio de lista) va aparte y nunca se suma.
 */
import { useCallback, useEffect, useState } from 'react';
import api from '../../services/api';
import { hoyChileStr } from '../../utils/fecha';
import {
    useAlumnosActivosResumen, useDesgloseBazar, useDesgloseIngresos,
    useMembresiasMes, useMrr,
} from '../../hooks/queries';

const MESES_LARGOS = ['enero', 'febrero', 'marzo', 'abril', 'mayo', 'junio',
    'julio', 'agosto', 'septiembre', 'octubre', 'noviembre', 'diciembre'];

const numOrNull = (valor) => {
    if (valor === null || valor === undefined || valor === '') return null;
    const numero = Number(valor);
    return Number.isFinite(numero) ? numero : null;
};

const motivoError = (error) => error?.response?.data?.detail
    || (error?.response?.status ? `HTTP ${error.response.status}` : error?.message)
    || 'No se pudo cargar';

export function useResumenAdmin() {
    // `churn` y `mesCurso` son lecturas EN VIVO: el snapshot diario del BI ya no
    // se usa para "Alumnos activos" (ese número sale de `/admin/alumnos-activos`,
    // la misma base de `ids_alumnos_activos`) ni para la asistencia del día.
    const [datos, setDatos] = useState({ churn: null, mesCurso: null });
    const [errores, setErrores] = useState({});
    const [cargando, setCargando] = useState(true);

    // Período "hoy" (calendario de Chile): fecha para el desglose del día y
    // año/mes para los del mes. Se calcula ANTES de pedir los desgloses.
    const hoy = hoyChileStr();
    const [anioHoy, mesHoy] = String(hoy).split('-').map(Number);

    // ── Tarjetas de PLATA: MISMA fuente que Kpis (/kpis/desglose/*) ──────────
    // `transacciones_financieras` + `pedidos` vía `metricas_service`; YA NO `pagos`.
    const alumnosActivosQ = useAlumnosActivosResumen(10);
    const membresiasMesQ = useMembresiasMes();
    const diaIngresosQ = useDesgloseIngresos({ periodo: 'dia', fecha: hoy });
    const mesIngresosQ = useDesgloseIngresos({ periodo: 'mes', year: anioHoy, month: mesHoy });
    const mesBazarQ = useDesgloseBazar({ periodo: 'mes', year: anioHoy, month: mesHoy });
    const mrrQ = useMrr();

    const cargar = useCallback(async () => {
        setCargando(true);
        const [churnRes, mesRes] = await Promise.allSettled([
            // Churn EN VIVO: el conteo sale de `predictions_churn` (la lectura que
            // ya usa Fidelización), no del snapshot diario del BI.
            api.get('/api/v1/kpis/churn'),
            // MES EN CURSO calculado en vivo (embudo de prueba→plan, asistencia real y
            // ocupación del mes a la fecha). NO se pide `/kpis/mensual`: el mes en curso
            // todavía no tiene fila en `monthly_kpis` y respondería 404.
            api.get('/api/v1/kpis/mes-en-curso'),
        ]);

        const errs = {};
        const churn = churnRes.status === 'fulfilled' ? churnRes.value.data : null;
        if (churnRes.status === 'rejected') errs.churn = motivoError(churnRes.reason);

        // La clave del error sigue siendo `mensual`: es la que leen las tres tarjetas
        // del bloque mensual (Conversión, Asistencia real, Ocupación).
        const mesCurso = mesRes.status === 'fulfilled' ? mesRes.value.data : null;
        if (mesRes.status === 'rejected') errs.mensual = motivoError(mesRes.reason);

        setDatos({ churn, mesCurso });
        setErrores(errs);
        setCargando(false);
    }, []);

    useEffect(() => { cargar(); }, [cargar]);

    // "Alumnos activos" EN VIVO: suscripción vigente HOY (misma base que el
    // riesgo). El total y la lista salen del MISMO endpoint, así que la tarjeta
    // y su panel no pueden discrepar.
    const alumnosActivos = numOrNull(alumnosActivosQ.data?.total);
    const alumnosActivosLista = Array.isArray(alumnosActivosQ.data?.alumnos)
        ? alumnosActivosQ.data.alumnos : [];
    const alumnosActivosError = alumnosActivosQ.error
        ? motivoError(alumnosActivosQ.error) : '';

    // Riesgo EN VIVO: críticos + altos de las predicciones INTERSECTADAS con
    // los alumnos activos (`criticos_activos`/`altos_activos` de `/kpis/churn`).
    // Así el riesgo NUNCA supera a los activos. Con 0 predicciones el modelo
    // todavía no tiene datos (la tarjeta dice "pendiente de reentrenar"); con
    // predicciones y 0 en riesgo se muestra 0, que es un dato real.
    const criticos = numOrNull(datos.churn?.criticos_activos);
    const altos = numOrNull(datos.churn?.altos_activos);
    const totalPredicciones = numOrNull(datos.churn?.total);
    const alumnosRiesgo = criticos === null || altos === null
        ? null : criticos + altos;
    const riesgoPendiente = alumnosRiesgo === null
        || totalPredicciones === null || totalPredicciones === 0;

    // ── Conversión prueba→plan del MES EN CURSO ──────────────────────────────
    // SIN mínimo de base: con 1 alumno en prueba ya se publica (antes se ocultaba
    // hasta llegar a 5 y el admin veía "n/d" aunque hubiera datos). El texto dice
    // SIEMPRE el conteo ("2 de 3 pagaron") además del porcentaje.
    const baseConversion = numOrNull(datos.mesCurso?.alumnos_prueba);
    const rateCrudo = numOrNull(datos.mesCurso?.conversion_rate);
    // Con 0 alumnos en prueba no hay división: el mes se publica en 0% (y el
    // hint dice "sin alumnos en prueba") en vez de un "n/d" que el admin no
    // puede distinguir de un endpoint caído.
    const conversionRate = baseConversion === 0 ? 0 : rateCrudo;
    const planComprado = numOrNull(datos.mesCurso?.alumnos_plan_comprado);
    const clasePrueba = numOrNull(datos.mesCurso?.alumnos_clase_prueba_ejecutada);
    const conversionHint = baseConversion === null
        ? 'Sin datos del mes en curso'
        : baseConversion === 0
            ? 'Sin alumnos en prueba este mes'
            : `${planComprado ?? 0} de ${baseConversion} pagaron plan`
                + ` · ${clasePrueba ?? 0} hicieron clase de prueba`;

    // Asistencia real del mes: asistencias marcadas / reservas confirmadas de las
    // clases realizadas CON asistencia marcada (`kpis_populate.calcular_asistencia_mes`,
    // la MISMA definición del BI). Sin umbral: null ("Sin datos") solo si no hay
    // ninguna clase con asistencia marcada.
    const asistenciaReal = numOrNull(datos.mesCurso?.asistencia_promedio);
    // Base de la asistencia real (viaja siempre, también cuando el % es null):
    // clases con asistencia marcada / clases realizadas y asistencias / reservas
    // confirmadas de esas clases marcadas.
    const asistenciaDetalle = datos.mesCurso ? {
        asistentes: numOrNull(datos.mesCurso.asistentes),
        reservas_confirmadas: numOrNull(datos.mesCurso.reservas_confirmadas),
        reservas_marcadas: numOrNull(datos.mesCurso.reservas_marcadas),
        clases_realizadas: numOrNull(datos.mesCurso.clases_realizadas),
        clases_con_asistencia: numOrNull(datos.mesCurso.clases_con_asistencia),
    } : null;
    // Ocupación del mes: asistencias marcadas / cupo de las clases CON asistencia
    // marcada (`metricas_service.ocupacion_promedio`). La tarjeta y el panel por
    // clase miden lo mismo: asistencia marcada sobre cupo de las clases marcadas.
    const ocupacionReal = numOrNull(datos.mesCurso?.ocupacion_promedio);

    // Período de las tarjetas: el MES EN CURSO en Chile (no el último mes cerrado).
    const periodoTexto = Number.isFinite(mesHoy) && mesHoy >= 1 && mesHoy <= 12
        ? `${MESES_LARGOS[mesHoy - 1]} ${anioHoy}`
        : null;

    const pagosDiaError = diaIngresosQ.error ? motivoError(diaIngresosQ.error) : '';

    // ── Negocio del mes (fuente: /kpis/desglose/*, igual que Kpis) ───────────
    const ingresoMes = mesIngresosQ.data
        ? {
            total_clp: numOrNull(mesIngresosQ.data.total_cuadre),
            cantidad: numOrNull(mesIngresosQ.data.total_filas),
            neto: true,
        }
        : null;
    const membresiasMes = membresiasMesQ.data ?? null;
    const mrrResumen = mrrQ.data
        ? {
            total_clp: numOrNull(mrrQ.data.total_clp),
            alumnos: numOrNull(mrrQ.data.alumnos),
            fecha: mrrQ.data.fecha_corte || mrrQ.data.fecha,
            actual: {
                fecha_corte: mrrQ.data.fecha_corte || mrrQ.data.fecha,
                total_clp: numOrNull(mrrQ.data.total_clp),
                alumnos: numOrNull(mrrQ.data.alumnos),
            },
            mrr_estimado_clp: numOrNull(mrrQ.data.mrr_estimado_clp),
            estimado: mrrQ.data.estimado || null,
            confirmado: mrrQ.data.confirmado || null,
        }
        : null;
    const ventasBazar = mesBazarQ.data ? numOrNull(mesBazarQ.data.total_cuadre) : null;
    const ventasBazarPedidos = mesBazarQ.data ? numOrNull(mesBazarQ.data.total_filas) : null;

    const ingresoMesError = mesIngresosQ.error ? motivoError(mesIngresosQ.error) : '';
    const membresiasMesError = membresiasMesQ.error
        ? motivoError(membresiasMesQ.error) : '';
    const mrrError = mrrQ.error ? motivoError(mrrQ.error) : '';
    const ventasBazarError = mesBazarQ.error ? motivoError(mesBazarQ.error) : '';

    const erroresFinales = { ...errores };
    if (alumnosActivosError) erroresFinales.diario = alumnosActivosError;
    if (pagosDiaError) erroresFinales.pagosDia = pagosDiaError;
    if (ingresoMesError) erroresFinales.ingresoMes = ingresoMesError;
    if (membresiasMesError) erroresFinales.membresiasMes = membresiasMesError;
    if (mrrError) erroresFinales.mrr = mrrError;

    return {
        ...datos,
        cargando,
        errores: erroresFinales,
        // "Recargar" del Dashboard: refresca TODO lo que alimenta el hook. Las
        // consultas de React Query comparten caché con las pantallas que usan el
        // mismo dato, así que refrescar acá también las actualiza.
        recargar: () => {
            cargar();
            alumnosActivosQ.refetch();
            membresiasMesQ.refetch();
            diaIngresosQ.refetch();
            mesIngresosQ.refetch();
            mesBazarQ.refetch();
            mrrQ.refetch();
        },
        alumnosActivos,
        alumnosActivosResumen: alumnosActivosQ.data ?? null,
        alumnosActivosLista,
        alumnosActivosCargando: alumnosActivosQ.isPending,
        alumnosActivosError,
        alumnosRiesgo,
        riesgoPendiente,
        criticos,
        altos,
        baseConversion,
        planComprado,
        clasePrueba,
        conversionRate,
        conversionHint,
        asistenciaReal,
        asistenciaDetalle,
        ocupacionReal,
        periodoTexto,
        periodoAnio: anioHoy,
        periodoMes: mesHoy,
        // ── Negocio del mes (fuente /kpis/desglose/*) ──
        ingresoMes,
        ingresoMesCargando: mesIngresosQ.isPending,
        ingresoMesError,
        membresiasMes,
        membresiasMesCargando: membresiasMesQ.isPending,
        membresiasMesError,
        mrr: mrrResumen,
        mrrCargando: mrrQ.isPending,
        mrrError,
        reservasSobreCupo: numOrNull(datos.mesCurso?.reservas_sobre_cupo),
        ocupacionDetalle: datos.mesCurso?.ocupacion_detalle || null,
        hoy,
        ventasBazar,
        ventasBazarPedidos,
        ventasBazarCargando: mesBazarQ.isPending,
        ventasBazarError,
        // "Ingresos del día (bruto)" = desglose del día (membresía + matrícula + Bazar).
        ingresosHoy: diaIngresosQ.data ? numOrNull(diaIngresosQ.data.total_cuadre) : null,
        cobrosHoy: diaIngresosQ.data ? numOrNull(diaIngresosQ.data.total_filas) : null,
        pagosDiaCargando: diaIngresosQ.isPending,
    };
}

export default useResumenAdmin;

