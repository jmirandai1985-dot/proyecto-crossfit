// Test aislado del banner de la mensualidad del sistema (admin del box).
//   Ejecutar:  node scripts/test-banner-mensualidad.mjs
//              (npm run test:banner-mensualidad)
//
// 1. Lógica pura de `src/utils/bannerMensualidad.js`: no mostrar, vence_hoy,
//    vencida 1 día / N días, color del banner, monto en CLP (null no se pinta)
//    y filas del modal de datos de pago (los campos vacíos no se muestran).
// 2. Contrato del componente y de los montajes: falla en silencio, banner sin
//    botón de cerrar, bottom sheet compartido, "Copiar" con `copiarAlPortapapeles`
//    y confirmación "Copiado", sin emojis y sin procesar pagos; queda arriba de
//    las tarjetas en el Inicio móvil y en el Dashboard de escritorio.
// OJO: los datos bancarios de prueba son textos genéricos (no hay datos reales).
import { readFileSync } from 'node:fs';
import {
    COLOR_VENCE_HOY, COLOR_VENCIDA, MENSAJE_SIN_DATOS_PAGO, TEXTO_VENCE_HOY,
    colorAviso, diasDeAtraso, filasDatosPago, hayAviso, textoAviso, textoMonto,
} from '../src/utils/bannerMensualidad.js';

const leer = (rel) => readFileSync(new URL(rel, import.meta.url), 'utf8').replace(/\r\n/g, '\n');
const BANNER = leer('../src/components/admin/BannerMensualidad.jsx');
const MOVIL = leer('../src/pages/admin/InicioMobileAdmin.jsx');
const DASHBOARD = leer('../src/pages/admin/Dashboard.jsx');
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

// Respuesta del backend con aviso (datos de pago genéricos, NO reales).
const conAviso = (extra = {}) => ({
    mostrar: true,
    estado: 'vence_hoy',
    periodo: '2026-12',
    vence_el: '2026-12-30',
    dias_atraso: 0,
    monto_clp: 45000,
    datos_pago: {
        banco: 'texto de prueba',
        tipo_cuenta: 'tipo de prueba',
        numero_cuenta: 'valor de prueba',
        titular: 'titular de prueba',
        rut: 'texto',
        correo: 'pago@test.local',
    },
    ...extra,
});
const vencida = (dias, extra = {}) => conAviso({ estado: 'vencida', dias_atraso: dias, ...extra });

// ── 1. No mostrar / sin datos / estado desconocido ───────────────────────────
for (const [entrada, nombre] of [
    [null, 'null'], [undefined, 'undefined'], [{}, 'objeto vacío'],
    [{ mostrar: false }, 'mostrar:false'],
    [{ mostrar: 'true', estado: 'vence_hoy' }, 'mostrar como texto'],
    [{ mostrar: true, estado: 'otro' }, 'estado desconocido'],
    [{ mostrar: true }, 'mostrar:true sin estado'],
]) {
    eq(hayAviso(entrada), false, `${nombre} -> no hay aviso (no se dibuja el banner)`);
    eq(textoAviso(entrada), '', `${nombre} -> sin texto`);
    eq(colorAviso(entrada), '', `${nombre} -> sin color`);
    eq(diasDeAtraso(entrada), 0, `${nombre} -> sin días de atraso`);
}
eq(filasDatosPago(null).length, 0, 'sin estado -> modal sin filas');
eq(filasDatosPago({ mostrar: false }).length, 0, 'mostrar:false -> modal sin filas');

// ── 2. vence_hoy ─────────────────────────────────────────────────────────────
const hoy = conAviso();
eq(hayAviso(hoy), true, 'vence_hoy -> hay aviso');
eq(textoAviso(hoy), 'Hoy vence la mensualidad del sistema', 'vence_hoy -> titular');
eq(textoAviso(hoy), TEXTO_VENCE_HOY, 'vence_hoy usa la constante compartida');
eq(colorAviso(hoy), '#f97316', 'vence_hoy -> banner naranja #f97316');
eq(colorAviso(hoy), COLOR_VENCE_HOY, 'vence_hoy usa COLOR_VENCE_HOY');
eq(diasDeAtraso(hoy), 0, 'vence_hoy -> 0 días de atraso');

// ── 3. vencida: 1 día (singular) y N días (plural) ───────────────────────────
eq(textoAviso(vencida(1)), 'Mensualidad vencida hace 1 día', 'vencida 1 día -> singular');
eq(textoAviso(vencida(5)), 'Mensualidad vencida hace 5 días', 'vencida 5 días -> plural');
eq(textoAviso(vencida(30)), 'Mensualidad vencida hace 30 días', 'vencida 30 días -> plural');
eq(colorAviso(vencida(1)), '#dc2626', 'vencida -> banner rojo #dc2626');
eq(colorAviso(vencida(1)), COLOR_VENCIDA, 'vencida usa COLOR_VENCIDA');
eq(diasDeAtraso(vencida(5)), 5, 'vencida 5 -> diasDeAtraso 5');
eq(diasDeAtraso(vencida('3')), 3, 'dias_atraso como texto -> número');
eq(diasDeAtraso(vencida(4.9)), 4, 'dias_atraso con decimales -> entero');
eq(diasDeAtraso(vencida(0)), 1, 'vencida con 0 días -> se lee como 1 (nunca "hace 0 días")');
eq(textoAviso(vencida(0)), 'Mensualidad vencida hace 1 día', 'vencida sin días -> singular');
eq(textoAviso(vencida(undefined)), 'Mensualidad vencida hace 1 día', 'vencida sin dias_atraso -> singular');
eq(textoAviso(vencida('x')), 'Mensualidad vencida hace 1 día', 'vencida con dias_atraso inválido -> singular');

// ── 4. Monto en CLP (sólo si no es null) ─────────────────────────────────────
eq(textoMonto(null), '', 'monto null -> no se muestra');
eq(textoMonto(undefined), '', 'monto undefined -> no se muestra');
eq(textoMonto(''), '', 'monto vacío -> no se muestra');
eq(textoMonto(45000), '$45.000', 'monto 45000 -> $45.000');
eq(textoMonto(1200000), '$1.200.000', 'monto 1200000 -> $1.200.000');
eq(textoMonto('30000'), '$30.000', 'monto como texto -> $30.000');
eq(textoMonto('abc'), '', 'monto inválido -> no se muestra');
eq(textoMonto(0), '$0', 'monto 0 (dato presente) -> $0');

// ── 5. Filas del modal "Ver datos de pago" ───────────────────────────────────
const filas = filasDatosPago(hoy);
eq(filas.length, 7, 'con todos los datos -> 7 filas (6 datos + monto)');
eq(filas.map((f) => f.clave).join(','),
    'banco,tipo_cuenta,numero_cuenta,titular,rut,correo,monto',
    'orden de las filas: banco, tipo de cuenta, número, titular, RUT, correo y monto');
eq(filas.map((f) => f.etiqueta).join(','),
    'Banco,Tipo de cuenta,Número de cuenta,Titular,RUT,Correo,Monto',
    'etiquetas visibles de cada fila');
eq(filas[0].valor, 'texto de prueba', 'la fila Banco lleva el valor del backend');
eq(filas[6].valor, '$45.000', 'la fila Monto lleva el monto en CLP');

const vacio = filasDatosPago(conAviso({
    monto_clp: null,
    datos_pago: { banco: null, tipo_cuenta: '', numero_cuenta: '   ', titular: null, rut: null, correo: '' },
}));
eq(vacio.length, 0, 'datos vacíos y monto null -> ninguna fila (no hay nada que copiar)');

const soloBanco = filasDatosPago(conAviso({
    monto_clp: null,
    datos_pago: { banco: 'texto de prueba', tipo_cuenta: null, numero_cuenta: '', titular: null, rut: null, correo: null },
}));
eq(soloBanco.length, 1, 'un solo dato cargado -> una sola fila');
eq(soloBanco[0].clave, 'banco', 'la fila que queda es la del dato cargado');

const soloMonto = filasDatosPago(conAviso({ monto_clp: 45000, datos_pago: {} }));
eq(soloMonto.length, 1, 'sin datos de pago pero con monto -> sólo la fila Monto');
eq(soloMonto[0].clave, 'monto', 'la fila es Monto');

eq(filasDatosPago(conAviso({ monto_clp: null, datos_pago: null })).length, 0,
    'datos_pago null y monto null -> sin filas');
ok(MENSAJE_SIN_DATOS_PAGO.includes('Aún no hay datos de pago cargados'),
    'mensaje sin datos: "Aún no hay datos de pago cargados..."');
ok(MENSAJE_SIN_DATOS_PAGO.includes('Contacta a tu proveedor del sistema.'),
    'mensaje sin datos: "Contacta a tu proveedor del sistema."');

// ── 6. Contrato del componente ───────────────────────────────────────────────
ok(BANNER.includes('useCobroSistemaEstado'), 'usa el hook compartido useCobroSistemaEstado');
ok(BANNER.includes("from '../../utils/bannerMensualidad'"), 'usa la lógica pura del util');
ok(!BANNER.includes('services/api')
    && !/(^|[^\w.$])api\s*\.\s*(get|post|put|delete)\s*\(/.test(BANNER),
    'el banner no llama a la API por su cuenta');
ok(BANNER.includes('if (!hayAviso(estado)) return null;'),
    'sin aviso, sin datos o con error no renderiza nada (falla en silencio)');
ok(BANNER.includes('style={{ backgroundColor: colorAviso(estado) }}'),
    'el color del banner sale de colorAviso (#f97316 / #dc2626)');
ok(BANNER.includes('textoAviso(estado)') && BANNER.includes('textoMonto(estado.monto_clp)'),
    'titular y monto salen del util (monto sólo si no es null)');
ok(BANNER.includes('{monto && (') && BANNER.includes('Monto: {monto}'),
    'el monto se pinta sólo cuando hay dato');
ok(BANNER.includes('Ver datos de pago'), 'tiene el botón "Ver datos de pago"');
ok(BANNER.includes('import BottomSheet') && BANNER.includes('<BottomSheet'),
    'reutiliza el BottomSheet compartido como modal/bottom sheet');
ok(BANNER.includes('copiarAlPortapapeles'), 'copia con el helper compartido (clipboard + fallback)');
ok(BANNER.includes('Copiar') && BANNER.includes('Copiado'),
    'cada fila tiene "Copiar" y confirmación breve "Copiado"');
ok(BANNER.includes('MENSAJE_SIN_DATOS_PAGO'), 'si no hay datos muestra el mensaje del util');
ok(BANNER.includes('filasDatosPago(estado)'), 'las filas del modal salen de filasDatosPago (vacías se omiten)');
ok(!BANNER.includes('aria-label="Cerrar"') && !BANNER.includes('>Cerrar<'),
    'el banner no se puede cerrar (sin botón de cerrar)');
ok(!BANNER.includes('useRegistrarPagoSistema') && !BANNER.includes('useGuardarCobroSistema')
    && !BANNER.includes('useAnularPagoSistema') && !BANNER.includes('mutate'),
    'es sólo informativo: no procesa pagos ni registra nada');
ok(BANNER.includes("from 'lucide-react'"), 'los iconos salen de lucide-react');
const EMOJI = /[\u{1F000}-\u{1FAFF}\u{2600}-\u{27BF}\u{2B00}-\u{2BFF}]/u;
ok(!EMOJI.test(BANNER), 'el banner no tiene emojis');
ok(!EMOJI.test(leer('../src/utils/bannerMensualidad.js')), 'el util no tiene emojis');

// ── 7. Montaje: arriba de las tarjetas en móvil y escritorio ─────────────────
ok(MOVIL.includes("import BannerMensualidad from '../../components/admin/BannerMensualidad'"),
    'InicioMobileAdmin importa el banner');
const posBannerMovil = MOVIL.indexOf('<BannerMensualidad />');
ok(posBannerMovil > 0, 'InicioMobileAdmin monta <BannerMensualidad />');
ok(posBannerMovil < MOVIL.indexOf('data-testid="admin-atencion"'),
    'móvil: el banner queda ARRIBA de la primera tarjeta (Requiere atención)');
ok(posBannerMovil > MOVIL.indexOf('data-testid="admin-inicio-movil"'),
    'móvil: el banner va dentro del Inicio móvil');

ok(DASHBOARD.includes("import BannerMensualidad from '../../components/admin/BannerMensualidad'"),
    'Dashboard importa el banner');
const posBannerDashboard = DASHBOARD.indexOf('<BannerMensualidad />');
ok(posBannerDashboard > 0, 'Dashboard monta <BannerMensualidad />');
ok(posBannerDashboard > DASHBOARD.indexOf('hidden md:block space-y-6'),
    'escritorio: el banner va dentro de la columna de escritorio');
ok(posBannerDashboard < DASHBOARD.indexOf('aria-labelledby="dashboard-requiere-atencion"'),
    'escritorio: el banner queda ARRIBA de la primera tarjeta');

ok(QUERIES.includes('export function useCobroSistemaEstado()')
    && QUERIES.includes("'/api/v1/cobro-sistema/estado'"),
    'queries.js expone useCobroSistemaEstado contra /cobro-sistema/estado');

console.log(fallos === 0 ? '\nTODO OK' : `\n${fallos} FALLOS`);
process.exit(fallos === 0 ? 0 : 1);

