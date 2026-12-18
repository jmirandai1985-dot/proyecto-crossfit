/**
 * fichaAlumno — reglas PURAS de la ficha con pestañas del admin (FUENTE ÚNICA).
 *
 * Por qué existe: la pestaña "Planes" de la ficha etiqueta cada suscripción del
 * historial como "Vigente" o "Finalizado". Esa regla es pura (sin React ni red)
 * y vive acá para poder probarla aislado, igual que `utils/alumnos.js`.
 *
 * "Vigente" = `estado === 'activo'` Y hoy cae dentro de la ventana
 * [fecha_inicio, fecha_expiracion]. Las fechas se comparan por DÍA CHILENO
 * (reusa `utils/fecha.js`), mismo criterio que el resto del panel.
 */
import { fmtFechaChile, hoyChileStr, toChileFechaStr } from './fecha.js';

/**
 * ¿La suscripción está vigente HOY? `hoyStr` se inyecta (default: Chile) para
 * poder probar sin depender del reloj. Una fecha nula no acota ese borde.
 */
export function esSuscripcionVigente(s, hoyStr = hoyChileStr()) {
    if (!s) return false;
    if (String(s.estado || '').toLowerCase() !== 'activo') return false;

    const desde = s.fecha_inicio ? toChileFechaStr(s.fecha_inicio) : null;
    const hasta = s.fecha_expiracion ? toChileFechaStr(s.fecha_expiracion) : null;
    if (desde && desde > hoyStr) return false;
    if (hasta && hasta < hoyStr) return false;
    return true;
}

// ── Resumen de la ficha: aviso "Plan en cola" y recuadro "Beneficios vigentes" ─
// Reglas PURAS de presentación sobre lo que devuelve el Resumen del historial
// (`/alumnos/{id}/historial?seccion=resumen` → `datos.plan_en_cola` y
// `datos.beneficios_vigentes`). Los números y qué cuenta como vigente los decide
// el backend (mismas reglas que la pantalla Beneficios); acá sólo se arma el copy.
const MEDIO_PAGO_TEXTO = {
    mercadopago: 'Mercado Pago',
    voucher: 'transferencia',
    efectivo: 'efectivo',
};

/** Línea de detalle del aviso: activación, medio de pago y fecha de aprobación. */
export function detallePlanEnCola(plan) {
    if (!plan) return '';
    const partes = ['Se activa cuando termine el plan actual'];
    const medio = MEDIO_PAGO_TEXTO[String(plan.medio_pago || '').toLowerCase()];
    if (medio) partes.push(`Pago con ${medio}`);
    const fecha = fmtFechaChile(plan.fecha_aprobacion);
    if (fecha) partes.push(`Aprobado el ${fecha}`);
    return partes.join(' · ');
}

/** Qué es un beneficio de fidelización sin usar ("1 clase gratis", "20% de descuento..."). */
export function textoBeneficioFidelizacion(beneficio) {
    if (!beneficio) return '';
    const valor = Number(beneficio.valor) || 0;
    if (beneficio.unidad === 'pct') {
        return `${valor}% de descuento en el próximo plan`;
    }
    return `${valor} ${valor === 1 ? 'clase gratis' : 'clases gratis'}`;
}

/**
 * Filas del recuadro "Beneficios vigentes": sólo las categorías que aplican.
 * * Convenio: "17% de descuento" (usa `descuento_pct_mostrado`).
 * * Fidelización: cantidad de beneficios sin usar y qué son.
 * * Referidos: cantidad de descuentos disponibles.
 */
export function filasBeneficiosVigentes(beneficios) {
    const filas = [];
    if (!beneficios || typeof beneficios !== 'object') return filas;

    const convenio = beneficios.convenio;
    const pct = convenio?.descuento_pct_mostrado;
    if (convenio && pct !== null && pct !== undefined && pct !== '') {
        filas.push({
            clave: 'convenio',
            etiqueta: 'Convenio',
            valor: `${pct}% de descuento`,
            detalle: '',
        });
    }

    const fidelizacion = Array.isArray(beneficios.fidelizacion)
        ? beneficios.fidelizacion : [];
    if (fidelizacion.length > 0) {
        filas.push({
            clave: 'fidelizacion',
            etiqueta: 'Fidelización',
            valor: `${fidelizacion.length} ${fidelizacion.length === 1 ? 'beneficio sin usar' : 'beneficios sin usar'}`,
            detalle: fidelizacion.map(textoBeneficioFidelizacion).filter(Boolean).join(' · '),
        });
    }

    const referidos = Number(beneficios.referidos?.descuentos_disponibles) || 0;
    if (referidos > 0) {
        filas.push({
            clave: 'referidos',
            etiqueta: 'Referidos',
            valor: `${referidos} ${referidos === 1 ? 'descuento disponible' : 'descuentos disponibles'}`,
            detalle: '',
        });
    }
    return filas;
}
