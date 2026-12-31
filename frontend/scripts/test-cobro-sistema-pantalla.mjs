// Test aislado de la pantalla "Cobro del sistema" (/admin/cobro-sistema).
//   Ejecutar:  node scripts/test-cobro-sistema-pantalla.mjs
//              (npm run test:cobro-sistema-pantalla)
//
// 1. Helpers puros de `src/utils/cobroSistema.js`: validaciones (día 1..31,
//    monto entero > 0, periodo YYYY-MM), etiquetas de estado, etiqueta de mes
//    y el ida y vuelta formulario <-> API (incluido "Guardar" sin cambios).
// 2. Contrato de la pantalla: usa los hooks de `hooks/queries.js` (no llama a
//    la API a mano), muestra "No tienes acceso" si el backend responde 403,
//    tiene el interruptor, los campos pedidos y los botones de pago; la entrada
//    de Configuración sólo se monta con `isSuccess`; la ruta está en App.jsx.
// OJO: acá NO hay datos bancarios de ejemplo; se usan textos genéricos.
import { readFileSync } from 'node:fs';
import {
    CAMPOS_TEXTO, errorConfig, esPeriodoValido, estadoPago, etiquetaEstado,
    formDesdeConfig, formularioVacio, hayCambios, payloadConfig, textoPeriodo,
    validarDiaCobro, validarMontoMensual, validarPeriodo,
} from '../src/utils/cobroSistema.js';

const leer = (rel) => readFileSync(new URL(rel, import.meta.url), 'utf8').replace(/\r\n/g, '\n');
const PANTALLA = leer('../src/pages/admin/CobroSistema.jsx');
const CONFIG = leer('../src/pages/admin/Configuracion.jsx');
const APP = leer('../src/App.jsx');
const QUERIES = leer('../src/hooks/queries.js');

let fallos = 0;
const eq = (obtenido, esperado, msg) => {
    if (obtenido === esperado) {
        console.log('  PASS  ' + msg);
    } else {
        fallos++;
        console.log(`  FAIL  ${msg}  (esperado: ${JSON.stringify(esperado)} · obtenido: ${JSON.stringify(obtenido)})`);
    }
};
const ok = (cond, msg) => eq(Boolean(cond), true, msg);

// ── 1. Día de cobro (1..31) ──────────────────────────────────────────────────
eq(validarDiaCobro('1'), '', 'día 1 -> válido');
eq(validarDiaCobro('31'), '', 'día 31 -> válido');
eq(validarDiaCobro(15), '', 'día 15 (número) -> válido');
ok(Boolean(validarDiaCobro('0')), 'día 0 -> error');
ok(Boolean(validarDiaCobro('32')), 'día 32 -> error');
ok(Boolean(validarDiaCobro('-5')), 'día negativo -> error');
ok(Boolean(validarDiaCobro('15.5')), 'día decimal -> error');
ok(Boolean(validarDiaCobro('')), 'día vacío -> error');
ok(Boolean(validarDiaCobro('abc')), 'día no numérico -> error');

// ── 2. Monto mensual (entero > 0; vacío = sin monto) ─────────────────────────
eq(validarMontoMensual(''), '', 'monto vacío -> válido (sin monto)');
eq(validarMontoMensual(null), '', 'monto null -> válido (sin monto)');
ok(Boolean(validarMontoMensual('0')), 'monto 0 -> error (si viene monto, entero > 0)');
eq(validarMontoMensual('1'), '', 'monto 1 -> válido (el mínimo entero > 0)');
eq(validarMontoMensual('45000'), '', 'monto entero positivo -> válido');
ok(Boolean(validarMontoMensual('-1')), 'monto negativo -> error');
ok(Boolean(validarMontoMensual('12.5')), 'monto con decimales -> error');
ok(Boolean(validarMontoMensual('abc')), 'monto no numérico -> error');

// ── 3. Periodo YYYY-MM ───────────────────────────────────────────────────────
ok(esPeriodoValido('2026-01'), '2026-01 es periodo válido');
ok(!esPeriodoValido('2026-13'), 'mes 13 no es periodo válido');
ok(!esPeriodoValido('2026-1'), 'mes sin cero no es periodo válido');
eq(validarPeriodo('2026-12'), '', 'periodo válido -> OK');
eq(validarPeriodo(''), '', 'periodo vacío -> OK (todavía no se cobra)');
eq(validarPeriodo(null), '', 'periodo null -> OK');
ok(Boolean(validarPeriodo('2026-13')), 'periodo con mes 13 -> error');
ok(Boolean(validarPeriodo('diciembre')), 'periodo con texto -> error');

// ── 4. Primer error del formulario ───────────────────────────────────────────
eq(errorConfig(formularioVacio()), '', 'formulario vacío (defaults) -> sin errores');
eq(errorConfig({ ...formularioVacio(), dia_cobro: '32' }), validarDiaCobro('32'),
    'día inválido -> primero el error del día');
ok(Boolean(errorConfig({ ...formularioVacio(), monto_clp: '-1' })), 'monto negativo -> error');
eq(errorConfig({ ...formularioVacio(), desde_periodo: '2026-99' }), validarPeriodo('2026-99'),
    'periodo inválido -> error del periodo');

// ── 5. Etiquetas de estado y de mes ──────────────────────────────────────────
eq(etiquetaEstado('pagado'), 'Pagado', 'estado pagado -> Pagado');
eq(etiquetaEstado('pendiente'), 'Pendiente', 'estado pendiente -> Pendiente');
eq(etiquetaEstado('vencido'), 'Vencido', 'estado vencido -> Vencido');
eq(etiquetaEstado('otro'), 'Pendiente', 'estado desconocido -> Pendiente (gris)');
eq(etiquetaEstado(null), 'Pendiente', 'estado nulo -> Pendiente');
ok(estadoPago('pagado').clase.includes('emerald'), 'pagado en verde');
ok(estadoPago('pendiente').clase.includes('zinc'), 'pendiente en gris');
ok(estadoPago('vencido').clase.includes('red'), 'vencido en rojo');

eq(textoPeriodo('2026-12'), 'Diciembre 2026', '2026-12 -> Diciembre 2026');
eq(textoPeriodo('2026-01'), 'Enero 2026', '2026-01 -> Enero 2026');
eq(textoPeriodo('2026-07'), 'Julio 2026', '2026-07 -> Julio 2026');
eq(textoPeriodo('raro'), 'raro', 'periodo inválido -> tal cual');
eq(textoPeriodo(''), '', 'periodo vacío -> vacío');

// ── 6. Formulario <-> API ────────────────────────────────────────────────────
const vacio = formularioVacio();
ok(CAMPOS_TEXTO.every((campo) => vacio[campo] === ''), 'los datos de transferencia arrancan vacíos');
eq(vacio.activo, false, 'el interruptor arranca apagado');
eq(vacio.dia_cobro, '30', 'día de cobro arranca en 30');
eq(vacio.monto_clp, '', 'monto arranca vacío');
eq(vacio.desde_periodo, '', 'Cobrar desde arranca vacío');

const guardada = {
    activo: true, dia_cobro: 5, monto_clp: 45000, desde_periodo: '2026-03',
    banco: 'texto de prueba', tipo_cuenta: 'texto', numero_cuenta: 'valor',
    titular: 'texto de prueba', rut: 'texto', correo: 'correo@test.local',
};
const form = formDesdeConfig(guardada);
eq(form.dia_cobro, '5', 'día guardado -> string del input');
eq(form.monto_clp, '45000', 'monto guardado -> string del input');
eq(form.activo, true, 'interruptor guardado -> true');
eq(formDesdeConfig(null).monto_clp, '', 'config nula -> formulario vacío');
eq(formDesdeConfig({ activo: false, dia_cobro: 30, monto_clp: null, desde_periodo: null,
    banco: null, tipo_cuenta: null, numero_cuenta: null, titular: null, rut: null,
    correo: null }).banco, '', 'null del backend -> campo vacío');

const payload = payloadConfig(form);
eq(payload.activo, true, 'payload: activo booleano');
eq(payload.dia_cobro, 5, 'payload: día entero');
eq(payload.monto_clp, 45000, 'payload: monto entero');
eq(payload.desde_periodo, '2026-03', 'payload: desde_periodo tal cual');
eq(payload.banco, 'texto de prueba', 'payload: textos con trim');
eq(payloadConfig({ ...form, monto_clp: '' }).monto_clp, null, 'payload: monto vacío -> null');
eq(payloadConfig({ ...form, desde_periodo: '' }).desde_periodo, null, 'payload: periodo vacío -> null');
eq(payloadConfig({ ...form, banco: '   ' }).banco, null, 'payload: texto de espacios -> null');

// "Guardar" deshabilitado sin cambios.
eq(hayCambios(form, guardada), false, 'sin cambios -> Guardar deshabilitado');
eq(hayCambios({ ...form, activo: false }, guardada), true, 'cambiar el interruptor -> hay cambios');
eq(hayCambios({ ...form, dia_cobro: '6' }, guardada), true, 'cambiar el día -> hay cambios');
eq(hayCambios({ ...form, monto_clp: '45001' }, guardada), true, 'cambiar el monto -> hay cambios');
eq(hayCambios({ ...form, banco: 'otro texto' }, guardada), true, 'cambiar un dato -> hay cambios');
eq(hayCambios(vacio, {
    activo: false, dia_cobro: 30, monto_clp: null, desde_periodo: null,
    banco: null, tipo_cuenta: null, numero_cuenta: null, titular: null, rut: null, correo: null,
}), false, 'defaults del backend (configurado:false) vs formulario vacío -> sin cambios');

// ── 7. Contrato de la pantalla ───────────────────────────────────────────────
ok(PANTALLA.includes("from '../../hooks/queries'"), 'la pantalla usa los hooks compartidos');
ok(!/services\/api/.test(PANTALLA), 'la pantalla no importa services/api');
ok(!/(^|[^\w.$])api\s*\.\s*(get|post|put|delete)\s*\(/.test(PANTALLA),
    'la pantalla no llama a la API a mano');
for (const hook of ['useCobroSistemaConfig', 'useCobroSistemaPagos', 'useGuardarCobroSistema',
    'useRegistrarPagoSistema', 'useAnularPagoSistema']) {
    ok(PANTALLA.includes(hook), `la pantalla usa ${hook}`);
    ok(new RegExp(`export function ${hook}\\(`).test(QUERIES), `queries.js exporta ${hook}`);
}
ok(PANTALLA.includes('status === 403') && PANTALLA.includes('No tienes acceso'),
    'un 403 de GET /config muestra "No tienes acceso" sin romper');
ok(PANTALLA.includes("navigate('/admin/dashboard')"), 'ofrece volver al panel');
ok(PANTALLA.includes('role="switch"') && PANTALLA.includes('aria-checked={form.activo}'),
    'interruptor "Cobro activo" accesible');

for (const texto of ['Cobro activo', 'Día de cobro', 'Monto mensual (CLP)', 'Cobrar desde',
    'Datos de transferencia', 'Guardar', 'Registrar pago', 'Anular', 'Pagos']) {
    ok(PANTALLA.includes(texto), `la pantalla muestra "${texto}"`);
}
ok(PANTALLA.includes('window.confirm('), 'Anular pide confirmación antes de ejecutar');
ok(PANTALLA.includes('disabled={!cambios') && PANTALLA.includes('hayCambios(form, config)'),
    'Guardar se deshabilita sin cambios');
ok(PANTALLA.includes('data-testid="cobro-guardar"') && PANTALLA.includes('Cambios guardados.'),
    'Guardar tiene testid y confirmación de guardado');
ok(PANTALLA.includes('type="month"'), 'Cobrar desde es un selector de mes (YYYY-MM)');
ok(PANTALLA.includes('formDesdeConfig') && PANTALLA.includes('payloadConfig')
    && PANTALLA.includes('errorConfig(form)') && PANTALLA.includes('etiquetaEstado(pago.estado)'),
    'la pantalla usa la lógica pura del util');
// Sin emojis en la pantalla ni en el util (los iconos son de lucide-react).
const EMOJI = /[\u{1F000}-\u{1FAFF}\u{2600}-\u{27BF}\u{2B00}-\u{2BFF}]/u;
ok(!EMOJI.test(PANTALLA), 'la pantalla no tiene emojis');
ok(!EMOJI.test(leer('../src/utils/cobroSistema.js')), 'el util no tiene emojis');
ok(PANTALLA.includes("from 'lucide-react'"), 'los iconos salen de lucide-react');
// Los campos de datos de transferencia no traen valores de ejemplo.
ok(!/placeholder="[^"]*(Banco|cuenta|RUT|[0-9]{4,})/i.test(PANTALLA),
    'los campos de datos de transferencia no traen datos de ejemplo');

// ── 8. Hooks, ruta y acceso desde Configuración ──────────────────────────────
ok(QUERIES.includes("'/api/v1/cobro-sistema/config'")
    && QUERIES.includes("'/api/v1/cobro-sistema/pagos'")
    && QUERIES.includes("'/api/v1/cobro-sistema/estado'"),
    'queries.js llama a los 3 endpoints del cobro del sistema');
ok((QUERIES.match(/retry: false/g) || []).length >= 3, 'los hooks del cobro van con retry: false');
ok(QUERIES.includes('cobroSistema:')
    && QUERIES.includes("cobroSistemaConfig: ['cobro-sistema', 'config']")
    && QUERIES.includes("cobroSistemaPagos: ['cobro-sistema', 'pagos']")
    && QUERIES.includes("cobroSistemaEstado: ['cobro-sistema', 'estado']"),
    'las claves de config, pagos y estado del banner están declaradas');
eq((QUERIES.match(/invalidateQueries\(\{ queryKey: claves\.cobroSistema \}\)/g) || []).length, 3,
    'las 3 mutaciones invalidan la familia cobro-sistema (config, pagos y aviso)');
ok(QUERIES.includes("'/api/v1/cobro-sistema/pagos', { periodo, monto_clp },"),
    'POST /pagos manda { periodo, monto_clp } (PagoRegistro)');
ok(QUERIES.includes('/api/v1/cobro-sistema/pagos/${encodeURIComponent(periodo)}'),
    'DELETE /pagos/{periodo} codifica el periodo');

ok(APP.includes("import('./pages/admin/CobroSistema')"), 'App.jsx carga CobroSistema');
ok(APP.includes('<Route path="cobro-sistema"'), 'App.jsx registra /admin/cobro-sistema');

ok(CONFIG.includes('useCobroSistemaConfig'), 'Configuración usa el hook del cobro del sistema');
ok(CONFIG.includes('to="/admin/cobro-sistema"') && CONFIG.includes('Cobro del sistema'),
    'Configuración tiene la entrada a Cobro del sistema');
ok(CONFIG.includes('{cobroSistema.isSuccess && ('),
    'la entrada sólo se monta con isSuccess (no aparece ni parpadea para los demás admins)');

console.log(fallos === 0 ? '\nTODO OK' : `\n${fallos} FALLOS`);
process.exit(fallos === 0 ? 0 : 1);


