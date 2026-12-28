/**
 * FiltroDisciplina — chips "Todas" + cada disciplina.
 *
 * POR QUÉ EXISTE: el mismo control lo usan "Mis Reservas" (variante `claro`,
 * Tailwind) y las pantallas móviles que pintan clases: "Clases disponibles"
 * del Inicio del alumno (variante `grilla`, grilla de 3 columnas con "Todas"
 * primero, estilos en `inicioMobile.css`) y la "Asistencia" del panel del admin
 * (variante `ub`, estilos de `inicioMobileAdmin.css`, según el ancestro).
 *
 * Reglas del mockup que respeta:
 *   · objetivos táctiles ≥44px de alto (`min-h-11` / `min-height: 44px`);
 *   · las variantes `claro`/`ub` scrollean en horizontal si hay muchas disciplinas;
 *   · con UNA sola disciplina no se pinta nada (`hayQueFiltrar`): no hay nada
 *     que filtrar y "Todas" sería un chip inútil.
 *
 * Regla ≥768px: en Mis Reservas el filtro ahora se ve TAMBIÉN en desktop, como una
 * fila normal de chips (wraps, sin el scroll horizontal forzado de mobile); el Inicio
 * móvil entero sigue pintándose bajo <768px.
 */
import { TODAS, hayQueFiltrar, ordenarChips } from '../utils/filtroDisciplina';
import { esInsignia } from '../utils/disciplinas';

// Las dos pieles del mismo control. `claro` = panel del alumno (Tailwind);
// `ub` = Inicio móvil (clases `ub-*` definidas en pages/alumno/inicioMobile.css).
// `insignia` = la disciplina insignia (CrossFit): siempre relleno naranja sólido.
const VARIANTES = {
    claro: {
        contenedor: 'flex gap-2 overflow-x-auto pb-1 md:flex-wrap md:overflow-x-visible',
        boton: 'shrink-0 inline-flex items-center justify-center min-h-11 px-4 rounded-full border text-sm font-semibold transition-colors',
        activo: 'bg-emerald-500 text-white border-emerald-500',
        inactivo: 'bg-white text-gray-700 border-gray-300 hover:border-emerald-400',
        insignia: 'bg-orange-500 text-white border-orange-500',
    },
    ub: {
        contenedor: 'filtro',
        boton: '',
        activo: 'on',
        inactivo: '',
        insignia: 'insignia',
    },
    // Grilla móvil de "Clases disponibles": 3 columnas, sin scroll horizontal y
    // con "Todas" PRIMERO. El estado manda (activo naranja): la insignia no se
    // pinta aparte para no dejar dos botones naranjas al mismo tiempo.
    grilla: {
        contenedor: 'filtro-grilla',
        boton: '',
        activo: 'on',
        inactivo: '',
        insignia: '',
        todasPrimero: true,
    },
};

const FiltroDisciplina = ({
    disciplinas = [],
    valor = TODAS,
    onCambiar,
    variante = 'claro',
    testid,
}) => {
    const piel = VARIANTES[variante] || VARIANTES.claro;
    if (!hayQueFiltrar(disciplinas)) return null;

    // `ordenarChips` deja la insignia (CrossFit) primero y "Todas" al final;
    // la grilla móvil necesita "Todas" primero y el resto en ese mismo orden.
    const orden = ordenarChips(disciplinas);
    const chips = piel.todasPrimero
        ? [TODAS, ...orden.filter((d) => d !== TODAS)]
        : orden;

    return (
        <div className={piel.contenedor} data-testid={testid}>
            {chips.map((disciplina) => {
                const activo = valor === disciplina;
                const insignia = Boolean(piel.insignia) && esInsignia(disciplina);
                const clases = insignia
                    ? [piel.boton, piel.insignia]
                    : [piel.boton, activo ? piel.activo : piel.inactivo];
                return (
                    <button
                        key={disciplina}
                        type="button"
                        onClick={() => onCambiar && onCambiar(disciplina)}
                        aria-pressed={activo}
                        className={clases.filter(Boolean).join(' ')}
                        title={disciplina}
                    >
                        {disciplina}
                    </button>
                );
            })}
        </div>
    );
};

export default FiltroDisciplina;
