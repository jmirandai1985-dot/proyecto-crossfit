import { textoConvenioInformativo, vistaDescuento } from '../utils/lineaDescuento';

/**
 * LineaDescuento — el bloque UNICO de descuento de un plan/cobro.
 *
 * Se usa en las 4 pantallas del alumno (Resumen, Membresias, Beneficios y
 * Detalle de pagos) y en la lista de suscripciones de la ficha del admin.
 * Toda la logica de formato vive en `utils/lineaDescuento.js`.
 *
 * Props:
 *   - descuento: objeto uniforme del backend
 *       { precio_lista_clp, descuento_clp, descuento_pct, cobrado_clp, origen, sin_cobro }
 *     Se pinta apilado (mobile first):
 *       Lista $51.000
 *       Descuento -$11.000 (21,6 %)
 *       Cobrado $40.000
 *       Descuento manual            (manual | cortesia | promo | porcentaje_vigente)
 *     con `sin_cobro = true` -> solo "Sin cobro registrado"; sin descuento
 *     (`descuento_clp` 0 o `origen = 'ninguno'`) -> solo "Cobrado $X".
 *   - convenio: convenio INFORMATIVO (no es un cobro: no lleva montos).
 *       { descuento_convenio_vigente_pct, descuento_convenio_vigente_hasta }
 *       o { descuento_pct_mostrado, vigente_hasta }  ->  "Convenio vigente: 10 % hasta 15/02/2027"
 *   - testid: prefijo de los data-testid (`${testid}`, `-lista`, `-descuento`,
 *     `-cobrado`, `-origen`, `-sin-cobro`, `-convenio`).
 *
 * Si no hay nada que mostrar no se pinta nada (null).
 */
const LineaDescuento = ({
    descuento, convenio, testid = 'linea-descuento', className = '',
}) => {
    if (convenio !== undefined && convenio !== null) {
        const texto = textoConvenioInformativo(convenio);
        if (!texto) return null;
        return (
            <p
                className={`text-sm text-sky-300 ${className}`.trim()}
                data-testid={`${testid}-convenio`}
            >
                {texto}
            </p>
        );
    }

    const vista = vistaDescuento(descuento);
    if (!vista.mostrar) return null;
    if (vista.sinCobro) {
        return (
            <p
                className={`text-sm text-zinc-400 ${className}`.trim()}
                data-testid={`${testid}-sin-cobro`}
            >
                {vista.texto}
            </p>
        );
    }

    return (
        <div className={`space-y-0.5 text-sm ${className}`.trim()} data-testid={testid}>
            {vista.lista && (
                <p className="text-zinc-300" data-testid={`${testid}-lista`}>
                    Lista {vista.lista}
                </p>
            )}
            {vista.hayDescuento && (
                <p className="text-emerald-400" data-testid={`${testid}-descuento`}>
                    Descuento {vista.descuento}
                    {vista.porcentaje ? ` (${vista.porcentaje})` : ''}
                </p>
            )}
            {vista.cobrado && (
                <p className="font-semibold text-zinc-100" data-testid={`${testid}-cobrado`}>
                    Cobrado {vista.cobrado}
                </p>
            )}
            {vista.origen && (
                <p className="text-xs text-zinc-400" data-testid={`${testid}-origen`}>
                    {vista.origen}
                </p>
            )}
        </div>
    );
};

export default LineaDescuento;
