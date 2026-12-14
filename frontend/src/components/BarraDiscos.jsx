import './barraDiscos.css';

/**
 * Barra olímpica de discos (SVG) para la tarjeta "Clases restantes" del Inicio móvil.
 *
 * `pares` (0..8) dice cuántos pares de discos están puestos: 0 = barra vacía (todos los
 * discos como contorno punteado), 8 = barra llena. Presentacional: no calcula nada; los
 * pares los resuelve `utils/barraDiscos.js` y el texto accesible llega por `ariaLabel`.
 */
const CX = 160;
const CY = 35;
const PARES_DIBUJADOS = 8;
const ALTURAS = [56, 56, 50, 50, 44, 38, 32, 28];
const ANCHOS = [8, 8, 7, 7, 6, 6, 5, 5];

// 8 pares de discos de adentro hacia afuera. `off` parte en 44 y avanza con cada par;
// los topes (collars) van en la posición final.
const { DISCOS, OFF_TOPE } = (() => {
    let off = 44;
    const discos = ALTURAS.map((altura, i) => {
        const ancho = ANCHOS[i];
        const disco = {
            altura,
            ancho,
            xIzq: CX - off - ancho,
            xDer: CX + off,
            y: CY - altura / 2,
        };
        off += ancho + 1.5;
        return disco;
    });
    return { DISCOS: discos, OFF_TOPE: off };
})();

const Disco = ({ disco, lado, presente }) => (
    <>
        <rect
            className="bd-disco ausente"
            x={lado === 'izq' ? disco.xIzq : disco.xDer}
            y={disco.y}
            width={disco.ancho}
            height={disco.altura}
            rx="2"
            strokeDasharray="3 3"
            style={{ opacity: presente ? 0 : 1 }}
        />
        <rect
            className="bd-disco presente"
            x={lado === 'izq' ? disco.xIzq : disco.xDer}
            y={disco.y}
            width={disco.ancho}
            height={disco.altura}
            rx="2"
            style={{ opacity: presente ? 1 : 0 }}
        />
    </>
);

const BarraDiscos = ({ pares = 0, ariaLabel = '' }) => {
    const presentes = Math.max(0, Math.min(PARES_DIBUJADOS, Math.floor(Number(pares) || 0)));
    return (
        <svg className="bd" viewBox="0 0 320 70" width="100%" role="img" aria-label={ariaLabel}>
            {/* Barra y manguitos */}
            <rect className="bd-barra" x="6" y={CY - 2.5} width="308" height="5" rx="2" />
            <rect className="bd-manguito" x={CX - 96} y={CY - 4} width="56" height="8" rx="2" />
            <rect className="bd-manguito" x={CX + 40} y={CY - 4} width="56" height="8" rx="2" />

            {/* 8 pares de discos: se dibujan los dos estados y se alterna la opacidad */}
            {DISCOS.map((disco, i) => (
                <g key={i}>
                    <Disco disco={disco} lado="izq" presente={i < presentes} />
                    <Disco disco={disco} lado="der" presente={i < presentes} />
                </g>
            ))}

            {/* Topes al final de la barra */}
            <rect className="bd-tope" x={CX - OFF_TOPE - 4} y={CY - 9} width="4" height="18" rx="1.5" />
            <rect className="bd-tope" x={CX + OFF_TOPE} y={CY - 9} width="4" height="18" rx="1.5" />
        </svg>
    );
};

export default BarraDiscos;
