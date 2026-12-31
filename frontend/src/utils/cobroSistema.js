/**
 * Helpers PUROS de la pantalla "Cobro del sistema" (/admin/cobro-sistema).
 *
 * El backend (`/api/v1/cobro-sistema`) valida igual que acá, pero la pantalla
 * avisa ANTES de mandar y habilita "Guardar" sólo si hay cambios reales.
 * Todo se prueba sin navegador en `scripts/test-cobro-sistema-pantalla.mjs`.
 *
 * OJO: acá NO hay datos bancarios de ejemplo: el formulario arranca vacío y lo
 * llena el dueño del sistema en la pantalla.
 */

// ── Estados de un periodo de pago (los de GET /pagos) ────────────────────────
// `pagado` en verde, `pendiente` en gris y `vencido` en rojo.
const ESTADOS_PAGO = {
    pagado: {
        texto: 'Pagado',
        clase: 'text-emerald-400',
        fondo: 'border-emerald-500/40 bg-emerald-500/10',
    },
    pendiente: {
        texto: 'Pendiente',
        clase: 'text-zinc-300',
        fondo: 'border-zinc-500/40 bg-zinc-500/10',
    },
    vencido: {
        texto: 'Vencido',
        clase: 'text-red-400',
        fondo: 'border-red-500/40 bg-red-500/10',
    },
};

/**
 * Etiqueta y clases de color de un estado de pago.
 * Un estado desconocido (o vacío) se pinta como `pendiente` (gris): nunca rompe
 * la fila ni inventa un color de alarma.
 */
export function estadoPago(estado) {
    return ESTADOS_PAGO[String(estado || '').toLowerCase()] || ESTADOS_PAGO.pendiente;
}

/** Sólo el texto del estado: 'Pagado' | 'Pendiente' | 'Vencido'. */
export function etiquetaEstado(estado) {
    return estadoPago(estado).texto;
}

// ── Meses / periodo ('YYYY-MM') ──────────────────────────────────────────────
const MESES = [
    'enero', 'febrero', 'marzo', 'abril', 'mayo', 'junio',
    'julio', 'agosto', 'septiembre', 'octubre', 'noviembre', 'diciembre',
];
const PATRON_PERIODO = /^\d{4}-(0[1-9]|1[0-2])$/;

/** True si `valor` es un periodo 'YYYY-MM' (mes 01..12). */
export function esPeriodoValido(valor) {
    return PATRON_PERIODO.test(String(valor || '').trim());
}

/** '2026-12' -> 'Diciembre 2026'. Sin dato o inválido devuelve el texto tal cual. */
export function textoPeriodo(periodo) {
    const clave = String(periodo || '').trim();
    if (!esPeriodoValido(clave)) return clave;
    const [anio, mes] = clave.split('-');
    const nombre = MESES[Number(mes) - 1];
    return `${nombre.charAt(0).toUpperCase()}${nombre.slice(1)} ${anio}`;
}

// ── Validaciones del formulario ──────────────────────────────────────────────
export const MSG_DIA = 'El día de cobro tiene que ser un número entero entre 1 y 31.';
export const MSG_MONTO = 'El monto tiene que ser un número entero mayor que 0.';
export const MSG_PERIODO = 'El mes de inicio tiene que tener el formato YYYY-MM.';

/** Día de cobro: entero entre 1 y 31. '' = OK. */
export function validarDiaCobro(valor) {
    const texto = String(valor ?? '').trim();
    if (!/^\d+$/.test(texto)) return MSG_DIA;
    const dia = Number(texto);
    if (dia < 1 || dia > 31) return MSG_DIA;
    return '';
}

/**
 * Monto mensual: vacío = sin monto (se manda `null`); si viene, entero > 0.
 * Misma regla que el servidor (`monto_clp > 0` cuando hay monto): un 0 se
 * rechaza acá y no hace falta esperar el 422.
 */
export function validarMontoMensual(valor) {
    const texto = String(valor ?? '').trim();
    if (!texto) return '';
    if (!/^\d+$/.test(texto)) return MSG_MONTO;
    return Number(texto) > 0 ? '' : MSG_MONTO;
}

/** Mes de inicio: vacío = todavía no se cobra; si viene, 'YYYY-MM'. '' = OK. */
export function validarPeriodo(valor) {
    const texto = String(valor ?? '').trim();
    if (!texto) return '';
    return esPeriodoValido(texto) ? '' : MSG_PERIODO;
}

/** Primer problema del formulario de configuración ('' = se puede guardar). */
export function errorConfig(form) {
    if (!form) return '';
    return validarDiaCobro(form.dia_cobro)
        || validarMontoMensual(form.monto_clp)
        || validarPeriodo(form.desde_periodo);
}

// ── Formulario <-> API ───────────────────────────────────────────────────────
// Campos de texto de los datos de transferencia (mismos nombres que la API).
export const CAMPOS_TEXTO = [
    'banco', 'tipo_cuenta', 'numero_cuenta', 'titular', 'rut', 'correo',
];

/** Formulario vacío: los datos de transferencia arrancan en blanco. */
export function formularioVacio() {
    return {
        activo: false,
        dia_cobro: '30',
        monto_clp: '',
        desde_periodo: '',
        banco: '',
        tipo_cuenta: '',
        numero_cuenta: '',
        titular: '',
        rut: '',
        correo: '',
    };
}

/** Configuración guardada (GET /config) -> strings del formulario. */
export function formDesdeConfig(config) {
    if (!config) return formularioVacio();
    const texto = (valor) => (valor === null || valor === undefined ? '' : String(valor));
    const form = {
        activo: Boolean(config.activo),
        dia_cobro: texto(config.dia_cobro),
        monto_clp: texto(config.monto_clp),
        desde_periodo: texto(config.desde_periodo),
    };
    for (const campo of CAMPOS_TEXTO) form[campo] = texto(config[campo]);
    return form;
}

/** Formulario -> cuerpo de PUT /config (texto vacío = null; día y monto enteros). */
export function payloadConfig(form) {
    const limpio = (valor) => {
        const texto = String(valor ?? '').trim();
        return texto || null;
    };
    const dia = String(form?.dia_cobro ?? '').trim();
    const monto = String(form?.monto_clp ?? '').trim();
    const payload = {
        activo: Boolean(form?.activo),
        dia_cobro: dia === '' ? null : Number(dia),
        monto_clp: monto === '' ? null : Number(monto),
        desde_periodo: limpio(form?.desde_periodo),
    };
    for (const campo of CAMPOS_TEXTO) payload[campo] = limpio(form?.[campo]);
    return payload;
}

const CAMPOS_COMPARADOS = ['activo', 'dia_cobro', 'monto_clp', 'desde_periodo', ...CAMPOS_TEXTO];

/** ¿El formulario difiere de lo guardado? (habilita o no el botón "Guardar"). */
export function hayCambios(form, guardada) {
    const actual = payloadConfig(form);
    const original = payloadConfig(formDesdeConfig(guardada));
    return CAMPOS_COMPARADOS.some((campo) => actual[campo] !== original[campo]);
}

