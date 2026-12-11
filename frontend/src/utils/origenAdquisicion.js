/**
 * origenAdquisicion — reglas PURAS para leer el link de la landing pública y
 * armar el enlace de invitación del alumno.
 *
 * Vive aparte (sin React ni fetch) para probarlo sin navegador:
 * `node scripts/test-origen-adquisicion.mjs` (`npm run test:origen`).
 *
 * El backend NUNCA confía en estos valores: los vuelve a validar
 * (`app/services/origen_adquisicion.py`). Acá sólo se normalizan para mandarlos
 * prolijos y para prellenar/abrir el campo de código.
 */

// `?origen=` / `?ref=` sólo cuentan si son de esta lista (si no, se ignoran).
export const ORIGENES_PARAM_VALIDOS = ['instagram', 'facebook'];

const RE_CAMPANA = /^[a-z0-9_-]{1,60}$/;

// `?origen=` -> 'instagram' | 'facebook' | null (lista blanca, sin confiar).
export const normalizarOrigenParam = (valor) => {
    const limpio = String(valor || '').trim().toLowerCase();
    return ORIGENES_PARAM_VALIDOS.includes(limpio) ? limpio : null;
};

// `?campana=` -> texto válido en minúsculas, o null si no cumple el formato.
export const normalizarCampana = (valor) => {
    const limpio = String(valor || '').trim().toLowerCase();
    return RE_CAMPANA.test(limpio) ? limpio : null;
};

// Código de referido tecleado/enlazado: MAYÚSCULAS y sin espacios.
export const normalizarCodigo = (valor) =>
    String(valor || '').replace(/\s+/g, '').toUpperCase();

/**
 * Lee inv/ref/origen/campana de un `URLSearchParams` (de react-router) y los
 * devuelve normalizados. `inv` (invitación) gana: si viene, el campo de código
 * no se muestra.
 */
export const extraerParametrosLanding = (searchParams) => {
    const get = (clave) => (searchParams && typeof searchParams.get === 'function'
        ? searchParams.get(clave)
        : '');
    return {
        inv: String(get('inv') || '').trim(),
        ref: normalizarCodigo(get('ref') || ''),
        origen: normalizarOrigenParam(get('origen') || ''),
        campana: normalizarCampana(get('campana') || ''),
    };
};

/**
 * Link de invitación de un alumno: `{origin}/landing?ref=<codigo>`. Reusa el
 * mismo `origin` del navegador. Sin código devuelve '' (nada que copiar).
 */
export const enlaceInvitacion = (codigo, origin) => {
    const base = String(origin || '').replace(/\/+$/, '');
    const limpio = normalizarCodigo(codigo);
    return limpio ? `${base}/landing?ref=${encodeURIComponent(limpio)}` : '';
};
