// Test aislado del aviso "Hay una versión nueva de la app." (PWA en modo prompt).
//   Ejecutar:  node scripts/test-version-nueva.mjs
//
// Sin navegador ni service worker real: se reemplaza el módulo virtual
// `virtual:pwa-register` por un `registerSW` falso (`registerSWFalso`) y se comprueba
// el estado del aviso, "Más tarde" y "Actualizar" (que debe llamar a updateSW(true)).
import { readFileSync } from 'node:fs';
import {
    MENSAJE_VERSION_NUEVA, TEXTO_ACTUALIZAR_VERSION, TEXTO_MAS_TARDE_VERSION,
    avisoVersionNueva, crearAvisoVersionNueva, registrarVersionNueva,
} from '../src/utils/recargaAutomatica.js';

let fallos = 0;
const eq = (obtenido, esperado, msg) => {
    const a = JSON.stringify(obtenido);
    const b = JSON.stringify(esperado);
    if (a === b) {
        console.log('  PASS  ' + msg);
    } else {
        fallos++;
        console.log(`  FAIL  ${msg}  (esperado: ${b} · obtenido: ${a})`);
    }
};
const ok = (valor, msg) => eq(!!valor, true, msg);

// ── A. Estado inicial ────────────────────────────────────────────────────────
console.log('A. Sin versión nueva pendiente no hay aviso');
const aviso = crearAvisoVersionNueva();
eq(aviso.estado(), { hayVersionNueva: false, visible: false }, 'estado inicial: aviso oculto');
eq(aviso.actualizar(), false, 'sin versión pendiente "Actualizar" no hace nada');
eq(aviso.estado().visible, false, 'y sigue oculto');

// ── B. Mock de virtual:pwa-register + onNeedRefresh ──────────────────────────
console.log('B. registerSW en modo aviso: aparece cuando llega onNeedRefresh');
let opciones = null;
const llamadasUpdateSW = [];
const registerSWFalso = (recibidas) => {
    opciones = recibidas;
    return (recargar) => { llamadasUpdateSW.push(recargar); };
};
let notificaciones = 0;
aviso.suscribir(() => { notificaciones += 1; });
const updateSW = aviso.registrar(registerSWFalso);
eq(typeof updateSW, 'function', 'registrar devuelve el updateSW del plugin');
eq(opciones.immediate, true, 'registerSW se llama con immediate: true');
eq(typeof opciones.onNeedRefresh, 'function', 'y con onNeedRefresh (sin recarga automática)');
eq(aviso.estado().visible, false, 'mientras el SW no pide refrescar, el aviso no aparece');

opciones.onNeedRefresh();
eq(aviso.estado(), { hayVersionNueva: true, visible: true }, 'onNeedRefresh -> el aviso aparece');
eq(notificaciones, 1, 'los suscriptores se enteran del cambio');
eq(llamadasUpdateSW, [], 'aparecer el aviso NO recarga la página sola');

// ── C. "Más tarde" oculta hasta la próxima apertura ──────────────────────────
console.log('C. "Más tarde" oculta el aviso sin recargar');
aviso.masTarde();
eq(aviso.estado(), { hayVersionNueva: true, visible: false }, '"Más tarde" lo oculta');
eq(llamadasUpdateSW, [], 'y no llama a updateSW (no se pierde lo escrito)');
opciones.onNeedRefresh();
eq(aviso.estado().visible, false, 'un nuevo aviso en la misma sesión sigue oculto tras "Más tarde"');

// ── D. "Actualizar" llama a updateSW(true) ──────────────────────────────────
console.log('D. "Actualizar" activa el SW y recarga');
eq(aviso.actualizar(), true, 'con versión nueva, "Actualizar" responde que actualizó');
eq(llamadasUpdateSW, [true], 'llama a updateSW(true) (skipWaiting + reload)');

// ── E. registro global (lo que usa main.jsx) ────────────────────────────────
console.log('E. registrarVersionNueva conecta el aviso global');
let opcionesGlobal = null;
const updateGlobal = registrarVersionNueva((recibidas) => {
    opcionesGlobal = recibidas;
    return () => {};
});
eq(typeof updateGlobal, 'function', 'registrarVersionNueva devuelve updateSW');
eq(opcionesGlobal.immediate, true, 'usa immediate: true');
opcionesGlobal.onNeedRefresh();
eq(avisoVersionNueva.estado(), { hayVersionNueva: true, visible: true }, 'el aviso global se activa');
avisoVersionNueva.masTarde();
eq(avisoVersionNueva.estado().visible, false, 'y se puede posponer');

// ── F. Guard de fuente: main.jsx, vite.config.js, App.jsx y el componente ────
console.log('\nF. Fuente: modo prompt sin recarga automática y barra accesible');
const leer = (rel) => readFileSync(new URL(rel, import.meta.url), 'utf8');
const main = leer('../src/main.jsx');
const vite = leer('../vite.config.js');
const app = leer('../src/App.jsx');
const avisoJsx = leer('../src/components/AvisoVersionNueva.jsx');

ok(main.includes("import { registerSW } from 'virtual:pwa-register'"),
    'main.jsx importa registerSW del módulo virtual');
ok(main.includes('registrarVersionNueva(registerSW)'),
    'main.jsx registra el SW con el modo aviso (onNeedRefresh)');
ok(!main.includes('registerSW({ immediate: true })'),
    'main.jsx ya NO llama registerSW({ immediate: true }) directo');
ok(main.indexOf('instalarRecargaPorChunk()') < main.indexOf('createRoot('),
    'se mantiene instalarRecargaPorChunk (recuperación por chunk viejo) antes del render');
ok(vite.includes("registerType: 'prompt'"), 'vite.config.js usa registerType prompt');
ok(!vite.includes("registerType: 'autoUpdate'"), 'vite.config.js ya no usa autoUpdate');
ok(app.includes("import AvisoVersionNueva from './components/AvisoVersionNueva'"),
    'App.jsx importa el aviso');
eq((app.match(/<AvisoVersionNueva \/>/g) || []).length, 1,
    'el aviso se monta UNA sola vez a nivel de App (admin, coach y alumno)');
ok(avisoJsx.includes('role="status"') && avisoJsx.includes('aria-live="polite"'),
    'el aviso es accesible (role status + aria-live)');
ok(avisoJsx.includes('data-testid="aviso-version-nueva"')
    && avisoJsx.includes('data-testid="btn-actualizar-version"')
    && avisoJsx.includes('data-testid="btn-mas-tarde-version"'),
    'el aviso y sus botones tienen data-testid');
ok(avisoJsx.includes('MENSAJE_VERSION_NUEVA') && avisoJsx.includes('TEXTO_ACTUALIZAR_VERSION')
    && avisoJsx.includes('TEXTO_MAS_TARDE_VERSION'),
    'los textos salen de la util (única fuente)');
ok(avisoJsx.includes('avisoVersionNueva.actualizar()') && avisoJsx.includes('avisoVersionNueva.masTarde()'),
    'los botones llaman a Actualizar y Más tarde del estado');
ok(avisoJsx.includes('focus-visible:ring'), 'los botones tienen foco visible');
ok(avisoJsx.includes('env(safe-area-inset-bottom)') && avisoJsx.includes("rol === 'alumno'"),
    'en el celular del alumno queda por encima de la barra de navegación inferior');
ok(!/[\u{1F300}-\u{1FAFF}]/u.test(avisoJsx), 'el aviso no usa emojis');
eq(MENSAJE_VERSION_NUEVA, 'Hay una versión nueva de la app.', 'texto exacto del aviso');
eq(TEXTO_ACTUALIZAR_VERSION, 'Actualizar', 'texto del botón principal');
eq(TEXTO_MAS_TARDE_VERSION, 'Más tarde', 'texto del botón secundario');

console.log('\n' + (fallos === 0 ? 'TODO OK' : `${fallos} FALLO(S)`));
process.exit(fallos === 0 ? 0 : 1);
