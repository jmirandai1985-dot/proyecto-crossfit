// Test aislado de la tarjeta "Planes vencidos" (Dashboard de escritorio + Inicio móvil)
// y del ANCLAJE MEDIDO de `TarjetaConPanel`.
//   Ejecutar:  node scripts/test-planes-vencidos.mjs
//
// Sin navegador ni red. Cubre:
//   1. La lógica pura del util compartido (`utils/fidelizacionVencidos`): el número es
//      el MISMO `total` del chip "Vencidos (N)", la marca de los que ya pasaron los 30
//      días, los textos y el "se oculta con 0".
//   2. El anclaje del panel (`utils/panelAnclado`): con la tarjeta en la PRIMERA columna
//      un panel de 44rem anclado a la derecha ya no se sale del área de contenido (bug
//      del recuadro cortado de "Pagos diferidos por cobrar"), y nunca queda fuera.
//   3. Guardas de fuente: la tarjeta "Planes vencidos" dentro de la sección "Alumnos" de
//      Dashboard.jsx y de InicioMobileAdmin.jsx, su destino
//      (/admin/fidelizacion?filtro=vencidos), que use `useVencidos` (no otro endpoint ni
//      otra definición de "vencido"), que se oculte con 0 y que no haya emojis ni voseo
//      en lo nuevo.
import { readFileSync } from 'node:fs';
import {
    TEXTO_NINGUNO_RECUPERAR, TEXTO_RECUPERAR, TITULO_TARJETA_VENCIDOS,
    UMBRAL_BENEFICIO_DIAS, contarConBeneficio, resumenPlanesVencidos, textoConBeneficio,
} from '../src/utils/fidelizacionVencidos.js';
import { ANCHO_PANEL_MAX, anclarPanel } from '../src/utils/panelAnclado.js';

let fallos = 0;
const eq = (obtenido, esperado, msg) => {
    const a = JSON.stringify(obtenido);
    const b = JSON.stringify(esperado);
    if (a === b) console.log('  PASS  ' + msg);
    else {
        fallos++;
        console.log(`  FAIL  ${msg}  (esperado: ${b} · obtenido: ${a})`);
    }
};
const ok = (cond, msg) => eq(Boolean(cond), true, msg);

const leer = (rel) => readFileSync(new URL(rel, import.meta.url), 'utf8');
const dashboard = leer('../src/pages/admin/Dashboard.jsx');
const movil = leer('../src/pages/admin/InicioMobileAdmin.jsx');
const fid = leer('../src/pages/admin/Fidelizacion.jsx');
const util = leer('../src/utils/fidelizacionVencidos.js');
const utilPanel = leer('../src/utils/panelAnclado.js');
const cssMovil = leer('../src/pages/admin/inicioMobileAdmin.css');
const EMOJI = /[\u{1F300}-\u{1FAFF}\u{2600}-\u{27BF}]/u;
const VARIATION_SELECTOR = /\u{FE0F}/u;
const VOSEO = /\b(querés|podés|tenés|sabés|preferís|elegí|vení|hacé|andá|mirá|fijate|acordate|contame|decime|vos)\b/i;

// Trozo de fuente entre dos marcas: se revisa SÓLO lo nuevo de un archivo grande
// (Dashboard.jsx e InicioMobileAdmin.jsx ya traían glifos como ✕ o ⚠ de antes).
const entre = (fuente, desde, hasta) => {
    const a = fuente.indexOf(desde);
    const b = fuente.indexOf(hasta, a + 1);
    return a >= 0 && b > a ? fuente.slice(a, b) : '';
};

console.log('1. El número y los textos salen del util compartido');
eq(UMBRAL_BENEFICIO_DIAS, 30, 'el umbral del front es el mismo del backend (30 días)');
eq(TITULO_TARJETA_VENCIDOS, 'Planes vencidos', 'título de la tarjeta');
eq(TEXTO_RECUPERAR, 'Sin plan vigente, para recuperar', 'texto secundario');
eq(TEXTO_NINGUNO_RECUPERAR, 'Ninguno por recuperar', 'texto secundario con 0');
eq(textoConBeneficio(0), '', 'sin vencidos de más de 30 días no agrega texto');
eq(textoConBeneficio(3), '3 con más de 30 días', '"N con más de 30 días"');
eq(contarConBeneficio([
    { considerar_beneficio: true }, { considerar_beneficio: false }, {},
]), 1, 'cuenta la marca del backend, no los días');
// El `total` es el del endpoint (el mismo del chip): aunque la lista traiga menos
// filas, el número grande NO se recalcula.
eq(resumenPlanesVencidos({
    total: 7,
    alumnos: [{ considerar_beneficio: false }, { considerar_beneficio: false }],
}), {
    total: 7,
    conBeneficio: 0,
    visible: true,
    subtexto: TEXTO_RECUPERAR,
}, 'usa el total del backend y el texto sin marca');
eq(resumenPlanesVencidos({
    total: 4,
    alumnos: [{ considerar_beneficio: true }, { considerar_beneficio: true }],
}).subtexto, 'Sin plan vigente, para recuperar · 2 con más de 30 días',
'con vencidos de más de 30 días agrega la marca');
eq(resumenPlanesVencidos({ total: 0, alumnos: [] }), {
    total: 0,
    conBeneficio: 0,
    visible: false,
    subtexto: TEXTO_NINGUNO_RECUPERAR,
}, 'con 0 vencidos: no visible (Dashboard) y texto de "ninguno" (Fidelización)');
eq(resumenPlanesVencidos(undefined).visible, false,
    'mientras carga o si el endpoint falla no se dibuja la tarjeta');
ok(!VOSEO.test(util), 'el util no usa voseo');
ok(!EMOJI.test(util) && !VARIATION_SELECTOR.test(util), 'el util no tiene emojis');

console.log('\n2. Anclaje del panel: nunca se sale del área de contenido');
eq(ANCHO_PANEL_MAX, 704, '44rem = 704px');
const area = { left: 0, right: 1000 };
// Grilla de 4 columnas (xl): la tarjeta de la PRIMERA columna es la que rompía
// ("Pagos diferidos por cobrar" sola al inicio de la segunda fila).
const primera = { left: 24, right: 280 };
const anclajePrimera = anclarPanel({ caja: primera, limite: area, ancho: 704, align: 'right' });
eq(primera.left + anclajePrimera.left >= area.left
    && primera.left + anclajePrimera.left + anclajePrimera.width <= area.right, true,
'primera columna con align="right": el panel entra entero en el área de contenido');
eq(anclajePrimera, { left: -24, width: 704 }, 'se corre lo justo (arranca en el borde del área)');
const ultima = { left: 700, right: 980 };
eq(anclarPanel({ caja: ultima, limite: area, ancho: 704, align: 'right' }),
    { left: -424, width: 704 }, 'última columna: se pega al borde derecho de la tarjeta');
eq(anclarPanel({ caja: primera, limite: area, ancho: 704, align: 'left' }),
    { left: 0, width: 704 }, 'primera columna: el panel arranca en la tarjeta');
// El área de contenido más angosta que el panel (md/lg con el menú lateral abierto):
const angosto = { left: 0, right: 464 };
const enAngosto = anclarPanel({ caja: primera, limite: angosto, ancho: 704, align: 'right' });
eq(enAngosto.width <= 464
    && primera.left + enAngosto.left >= angosto.left
    && primera.left + enAngosto.left + enAngosto.width <= angosto.right, true,
'área angosta: además de correrse, el panel se angosta para entrar');
// Barrido: para CUALQUIER columna y los dos `align`, el panel queda dentro.
let fuera = 0;
for (const align of ['left', 'right']) {
    for (const columna of [0, 1, 2, 3]) {
        const caja = { left: 24 + columna * 240, right: 24 + columna * 240 + 216 };
        for (const ancho of [0, 320, 704]) {
            const a = anclarPanel({ caja, limite: area, ancho, align });
            const izq = caja.left + a.left;
            if (izq < area.left || izq + a.width > area.right) fuera++;
        }
    }
}
eq(fuera, 0, 'barrido de columnas/align/anchos: ningún panel queda fuera del área visible');
// El cálculo se mudó a un util puro y `TarjetaConPanel` lo usa midiendo el DOM.
ok(utilPanel.includes('export function anclarPanel('), 'existe el util puro del anclaje');
const tarjetaConPanel = entre(dashboard, 'const TarjetaConPanel =', 'const TONOS_ATENCION');
ok(tarjetaConPanel.length > 0, 'Dashboard define TarjetaConPanel');
ok(tarjetaConPanel.includes('useLayoutEffect('), 'mide al abrir el panel (antes de pintar)');
ok(tarjetaConPanel.includes("closest('main')"),
    'mide contra el área de contenido (<main> del Layout), no contra la ventana');
ok(tarjetaConPanel.includes('getBoundingClientRect()'), 'usa la posición REAL de la tarjeta');
ok(tarjetaConPanel.includes('anclarPanel({'), 'delega la decisión al util puro');
ok(tarjetaConPanel.includes('ancho: panelEl.offsetWidth'), 'mide el ancho real del panel');
ok(tarjetaConPanel.includes('style={ajusteActivo')
    && tarjetaConPanel.includes('left: `${ajusteActivo.left}px`'),
'posiciona el panel con la medida en px (no con un right-0 fijo)');
ok(tarjetaConPanel.includes("ajusteActivo ? '' : (align === 'right' ? 'right-0' : 'left-0')"),
    'align queda sólo como lado PREFERIDO hasta que se mide');
ok(tarjetaConPanel.includes("addEventListener('resize', medir)")
    && tarjetaConPanel.includes("addEventListener('scroll', medir"),
'vuelve a medir al redimensionar y al hacer scroll');
ok(tarjetaConPanel.includes('w-[min(44rem,calc(100vw-2rem))]'), 'conserva el tope de 44rem');
ok(/\{diferidos\.visible && \([\s\S]{0,400}?align="right"/.test(dashboard),
    'la tarjeta "Pagos diferidos por cobrar" conserva su panel y su align preferido');

console.log('\n3. La tarjeta "Planes vencidos" está en la sección Alumnos (escritorio)');
const bloqueAlumnos = entre(dashboard,
    'aria-labelledby="dashboard-alumnos"', 'aria-labelledby="dashboard-operacion"');
const tarjetaDash = entre(bloqueAlumnos, '{planesVencidos.visible && (', '/>');
ok(bloqueAlumnos.includes('planesVencidos.visible && ('),
    'se oculta con 0 (mismo patrón que "Pagos diferidos por cobrar")');
ok(tarjetaDash.includes('label={TITULO_TARJETA_VENCIDOS}'), 'el título es "Planes vencidos"');
ok(tarjetaDash.includes('value={planesVencidos.total}'), 'la cifra es el total de useVencidos');
ok(tarjetaDash.includes('hint={planesVencidos.subtexto}'),
    'el texto secundario sale del util ("Sin plan vigente, para recuperar")');
ok(tarjetaDash.includes("navigate('/admin/fidelizacion?filtro=vencidos')"),
    'al tocarla va a /admin/fidelizacion?filtro=vencidos');
ok(tarjetaDash.includes("'border-amber-500' : 'border-sky-500'"),
    'borde azul de las tarjetas de personas y ámbar si hay más de 30 días');
ok(!EMOJI.test(tarjetaDash) && !VARIATION_SELECTOR.test(tarjetaDash),
    'la tarjeta nueva no tiene emojis');
ok(!VOSEO.test(tarjetaDash), 'la tarjeta nueva no usa voseo');
ok(dashboard.includes('const vencidosQ = useVencidos(tenant_id);'),
    'usa el hook compartido useVencidos (misma caché que Fidelización)');
ok(dashboard.includes('const planesVencidos = resumenPlanesVencidos(vencidosQ.data);'),
    'el número y los textos salen del util');
ok(dashboard.includes('vencidosQ.refetch();'), 'el botón Recargar también recarga los vencidos');
ok(!/fidelizacion\/tenant\/\$\{tenant_id\}\/vencidos/.test(dashboard),
    'no pide el endpoint por su cuenta (no hay petición duplicada)');
ok(bloqueAlumnos.includes('label="Alumnos activos"')
    && bloqueAlumnos.includes('label="Nuevos del mes"')
    && bloqueAlumnos.includes('label="Conversión prueba→plan"'),
    'las tres tarjetas de Alumnos siguen ahí');
ok(entre(dashboard, 'aria-labelledby="dashboard-requiere-atencion"',
    'aria-labelledby="dashboard-hoy"').includes('testid="aviso-vencimientos"'),
    'la fila de vencimientos inminentes sigue intacta (no se tocó)');

console.log('\n4. La tarjeta "Planes vencidos" está en la sección Alumnos (celular)');
const bloqueAlumnosMovil = entre(movil, 'data-testid="admin-alumnos-mock"',
    'data-testid="admin-ocupacion-mock"');
const tarjetaMovil = entre(bloqueAlumnosMovil, '{planesVencidos.visible && (', '/>');
ok(bloqueAlumnosMovil.includes('planesVencidos.visible && ('), 'celular: se oculta con 0');
ok(tarjetaMovil.includes('label={TITULO_TARJETA_VENCIDOS}'), 'celular: título "Planes vencidos"');
ok(tarjetaMovil.includes('valor={planesVencidos.total}'), 'celular: la cifra es el total');
ok(tarjetaMovil.includes('sub={planesVencidos.subtexto}'), 'celular: el texto sale del util');
ok(tarjetaMovil.includes("navigate('/admin/fidelizacion?filtro=vencidos')"),
    'celular: al tocarla va a /admin/fidelizacion?filtro=vencidos');
ok(tarjetaMovil.includes('testid="kpi-planes-vencidos"'),
    'celular: testid propio (no se confunde con otra tarjeta de reloj)');
ok(tarjetaMovil.includes('k-vencidos'), 'celular: clase propia con su color');
ok(!/title\s*=/.test(tarjetaMovil), 'celular: sin tooltips (en táctil no se leen)');
ok(!EMOJI.test(tarjetaMovil) && !VARIATION_SELECTOR.test(tarjetaMovil),
    'celular: la tarjeta nueva no tiene emojis');
ok(!VOSEO.test(tarjetaMovil), 'celular: la tarjeta nueva no usa voseo');
ok(movil.includes('const vencidosQ = useVencidos(tenant_id);'),
    'celular: usa el hook compartido useVencidos');
ok(movil.includes('const planesVencidos = resumenPlanesVencidos(vencidosQ.data);'),
    'celular: el número y los textos salen del util');
ok(!/fidelizacion\/tenant\/\$\{tenant_id\}\/vencidos/.test(movil),
    'celular: no pide el endpoint por su cuenta');
ok(cssMovil.includes('.ub-admin .k-vencidos { --tint: var(--ub-teal); }'),
    'CSS: tinte de las tarjetas de personas (no rojo agresivo)');
ok(cssMovil.includes('.ub-admin .k-vencidos.beneficio')
    && cssMovil.includes('--tint: var(--ub-amber);'),
    'CSS: ámbar de "Requiere atención" cuando hay más de 30 días');
const bloqueCss = entre(cssMovil, '.k-vencidos', '.kpi.alive');
ok(!EMOJI.test(bloqueCss) && !VARIATION_SELECTOR.test(bloqueCss),
    'CSS: sin emojis en el bloque nuevo');
ok(!VOSEO.test(bloqueCss), 'CSS: sin voseo');

console.log('\n5. Fidelización: el título y el texto son los MISMOS del Dashboard');
ok(fid.includes('{TITULO_TARJETA_VENCIDOS}'),
    'Fidelización usa el mismo título del util (tarjeta y Dashboard dicen lo mismo)');
ok(fid.includes('{planesVencidos.subtexto}'), 'Fidelización usa el mismo texto secundario');
ok(!fid.includes("'Planes vencidos'"),
    'el título no se repite literal en el JSX: sale del util compartido');

console.log('\n' + (fallos === 0 ? 'TODO OK' : `${fallos} FALLO(S)`));
process.exit(fallos === 0 ? 0 : 1);
