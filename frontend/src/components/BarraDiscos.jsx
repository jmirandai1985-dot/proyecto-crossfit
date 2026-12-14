import { discosBarra } from '../utils/barraDiscos';
import './barraDiscos.css';

/**
 * Barra olímpica de discos (SVG) para la tarjeta "Tu plan" del Inicio móvil.
 *
 * UN DISCO = UNA CLASE (o un grupo cuando el plan supera los 24 discos). `totalDiscos` y
 * `usados` llegan resueltos desde `utils/barraDiscos.js` (`discosPlan`/`discosIlimitado`);
 * acá sólo se dibuja. Los discos se cargan desde la punta (x=14) hacia el centro, con el
 * más interno (i=0) más alto. Los usados salen de afuera hacia adentro alternando lados y
 * empezando por el DERECHO (con total impar el externo derecho no existe y se omite).
 * Máximo 24 discos: con más clases se agrupan en un mismo disco. El plan ilimitado usa
 * un ciclo fijo de 16 discos (una clase = un disco).
 */
const CY = 46;
const X_PUNTA = 14;
const SEPARACION = 1.4;

const BarraDiscos = ({ totalDiscos = 0, usados = 0, ariaLabel = '' }) => {
    const total = Math.max(0, Math.floor(Number(totalDiscos) || 0));
    const fuera = Math.max(0, Math.min(total, Math.floor(Number(usados) || 0)));
    const porLado = Math.ceil(total / 2);
    const wd = porLado > 0 ? Math.min(9.2, 92 / porLado - 1.4) : 0;
    const discos = discosBarra(total, fuera);
    const xInternoIzq = porLado > 0 ? X_PUNTA + (porLado - 1) * (wd + SEPARACION) : 0;
    const xTopeIzq = xInternoIzq + wd;
    const xTopeDer = 320 - xInternoIzq - wd - 5;

    return (
        <svg className="bd" viewBox="0 0 320 90" width="100%" role="img" aria-label={ariaLabel}>
            {/* Barra y manguitos */}
            <rect className="bd-barra" x="6" y={CY - 3} width="308" height="6" rx="3" />
            <rect className="bd-manguito" x="10" y={CY - 5} width="98" height="10" rx="3" />
            <rect className="bd-manguito" x="212" y={CY - 5} width="98" height="10" rx="3" />

            {/* Discos: se dibujan los dos estados y se alterna la opacidad */}
            {discos.map((disco) => {
                const alto = Math.max(40, 76 - disco.i * 5);
                const xBase = X_PUNTA + (porLado - 1 - disco.i) * (wd + SEPARACION);
                const x = disco.lado === 'izq' ? xBase : 320 - xBase - wd;
                const y = CY - alto / 2;
                return (
                    <g key={`${disco.lado}-${disco.i}`}>
                        <rect
                            className="bd-disco usado"
                            x={x + 0.75}
                            y={y + 0.75}
                            width={Math.max(0, wd - 1.5)}
                            height={Math.max(0, alto - 1.5)}
                            rx="2"
                            strokeDasharray="3 2.5"
                            style={{ opacity: disco.presente ? 0 : 1 }}
                        />
                        <rect
                            className="bd-disco presente"
                            x={x}
                            y={y}
                            width={wd}
                            height={alto}
                            rx="2"
                            style={{ opacity: disco.presente ? 1 : 0 }}
                        />
                    </g>
                );
            })}

            {/* Topes (collars) pegados al disco más interno de cada lado */}
            {porLado > 0 && (
                <>
                    <rect className="bd-tope" x={xTopeIzq} y={CY - 12} width="5" height="24" rx="2" />
                    <rect className="bd-tope" x={xTopeDer} y={CY - 12} width="5" height="24" rx="2" />
                </>
            )}
        </svg>
    );
};

export default BarraDiscos;
