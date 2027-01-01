// Test aislado de los números que muestra "Mi historial" del alumno.
//   Ejecutar:  node scripts/test-historial-alumno.mjs   (npm run test:historial-alumno)
//
// 1. FECHA "alumno desde". El backend manda `alumno_desde` como fecha SOLA
//    ('YYYY-MM-DD') y `antiguedad_dias` como días de calendario (127 entre el
//    19-07-2026 y el 23-11-2026, ver backend/tests/test_historial_calculos.py).
//    El frontend sólo formatea: si convirtiera la fecha sola como un instante UTC,
//    el encabezado mostraría el día ANTERIOR (18-07) mientras el backend cuenta
//    127 días desde el 19-07. Acá se fija que los dos hablen del MISMO día.
// 2. "% de asistencia": las DOS pantallas (Mi historial y Mis Reservas) usan la MISMA
//    función/base, así con 4 asistencias de 12 que cuentan las dos dicen 33 %.
// 3. NOTA, MEDIO DE PAGO y "CARGADO POR" de cada cobro: la pestaña Pagos y la de Membresías
//    los muestran como campos propios con su etiqueta visible (tarjeta en el celular, tabla
//    desde 768 px), en texto normal. La fuente del medio es la etiqueta del backend
//    (`medio_pago_etiqueta`); MEDIOS_PAGO queda sólo como respaldo y NUNCA se muestra un
//    valor crudo como "visa". Sin dato se pinta "—".
import { readFileSync } from 'node:fs';
import { fmtFechaChile, fmtFechaCortaChile } from '../src/utils/fecha.js';
import {
    cargadoPorHistorial, etiquetaMedioPago, medioPagoHistorial, notaPago,
} from '../src/utils/historialPagos.js';
import { porcentajeAsistencia, porcentajeDesdeResumen } from '../src/utils/porcentajeAsistencia.js';

const leer = (rel) => readFileSync(new URL(rel, import.meta.url), 'utf8').replace(/\r\n/g, '\n');
const PANEL = leer('../src/components/historial/PanelHistorial.jsx');

let fallos = 0;
const eq = (obtenido, esperado, msg) => {
    if (obtenido === esperado) {
        console.log('  PASS  ' + msg);
    } else {
        fallos++;
        console.log(`  FAIL  ${msg}  (esperado: ${esperado} · obtenido: ${obtenido})`);
    }
};

// ── 1. "alumno desde 19-07-2026" ─────────────────────────────────────────────
eq(fmtFechaChile('2026-07-19'), '19-07-2026',
    'fecha sola (date del backend) se lee en Chile sin correrse al día anterior');
eq(fmtFechaCortaChile('2026-07-19'), '19/7',
    'la variante corta ya anclaba a mediodía UTC: sigue dando el mismo día');
// Un `timestamptz`: 02:00 UTC del 20-jul es 23:00 del 19-jul en Chile.
eq(fmtFechaChile('2026-07-20T02:00:00+00:00'), '19-07-2026',
    'un instante se convierte a hora de Chile (02:00 UTC = 19-07 en Chile)');
eq(fmtFechaChile('2026-07-20T12:00:00+00:00'), '20-07-2026',
    'un instante de mediodía UTC sigue siendo el mismo día en Chile');
eq(fmtFechaChile(''), '', 'sin fecha -> cadena vacía');

// ── 2. "% de asistencia": la MISMA base en "Mi historial" y "Mis Reservas" ────
// La lista de "Mis Reservas" y los contadores que manda el backend del historial
// entran por la MISMA función (`porcentajeAsistencia` / `porcentajeDesdeResumen`).
const cuatroDeDoce = [
    ...Array.from({ length: 4 }, (_, i) => ({ id: i + 1, estado_visible: 'asistio' })),
    ...Array.from({ length: 8 }, (_, i) => ({ id: i + 5, estado_visible: 'falto' })),
];
eq(porcentajeAsistencia(cuatroDeDoce), 33,
    'Mis Reservas: 4 asistidas de 12 que cuentan = 33 %');
eq(porcentajeDesdeResumen({ asistidas: 4, faltadas: 8 }), 33,
    'Mi historial (Resumen, datos.asistencia) = 33 %');
eq(porcentajeDesdeResumen({ asistio: 4, falto: 8 }), 33,
    'Mi historial (Asistencia, datos.totales) = 33 %');
eq(porcentajeDesdeResumen({ asistidas: 4, faltadas: 8 }), porcentajeAsistencia(cuatroDeDoce),
    'las dos pantallas muestran el MISMO número con los mismos datos');

// La cancelación A TIEMPO no entra en la base; la tardía sí (cuenta como falta).
const conCancelaciones = [
    ...cuatroDeDoce.slice(0, 11),                       // 4 asistió + 7 faltó
    { id: 30, estado_visible: 'cancelada' },            // a tiempo: NO cuenta
    { id: 31, estado_visible: 'cancelada_tarde' },      // tarde: SÍ cuenta
    { id: 32, estado_visible: 'reservada' },            // futura: NO cuenta
];
eq(porcentajeAsistencia(conCancelaciones), 33,
    'Mis Reservas: 4 de 12 que cuentan = 33 % (cancelación a tiempo fuera)');
eq(porcentajeDesdeResumen({
    asistio: 4, falto: 7, cancelada_tarde: 1, cancelada: 2, reservada: 3,
}), 33, 'Mi historial: misma base -> 33 % (cancelación a tiempo fuera)');

// ── 3. Nota y medio de pago del cobro manual (tabla "Detalle de pagos") ───────
// El backend manda `medio_pago` y `nota` en cada membresía SÓLO al staff.
eq(etiquetaMedioPago('transferencia'), 'Transferencia', 'medio_pago transferencia -> Transferencia');
eq(etiquetaMedioPago('efectivo'), 'Efectivo', 'medio_pago efectivo -> Efectivo');
eq(etiquetaMedioPago('otro'), 'Otro', 'medio_pago otro -> Otro');
eq(etiquetaMedioPago('TRANSFERENCIA'), 'Transferencia',
    'el medio guardado en mayúsculas también se traduce');
eq(etiquetaMedioPago('visa'), 'visa', 'cualquier otro medio (pasarela) se muestra tal cual');
eq(etiquetaMedioPago(null), null, 'sin medio_pago no hay línea que pintar');
eq(etiquetaMedioPago(undefined), null, 'si la clave no viene (vista del alumno) tampoco');
eq(etiquetaMedioPago('   '), null, 'un medio en blanco no pinta "Medio: "');

eq(notaPago({ nota: 'Pagó en efectivo en recepción' }), 'Pagó en efectivo en recepción',
    'la nota se muestra tal cual');
eq(notaPago({ nota: '  con espacios  ' }), 'con espacios', 'y se le quita el espacio sobrante');
eq(notaPago({}), '', 'sin la clave `nota` no se pinta la línea');
eq(notaPago({ nota: null }), '', 'nota null tampoco');
eq(notaPago({ nota: '   ' }), '', 'una nota vacía no deja una línea en blanco');
eq(notaPago({ nota: '<b>no es html</b>' }), '<b>no es html</b>',
    'el texto llega literal: se renderiza como texto de React, no como HTML');
eq(notaPago({ nota: 123 }), '', 'una nota que no es texto se descarta (no se inventa)');
eq(notaPago(null), '', 'un item nulo no rompe la celda');

// ── 4. "Medio de pago" y "Cargado por": campos propios, nunca el valor crudo ──
// La FUENTE del medio es la etiqueta del backend (`medio_pago_etiqueta`, del resolvedor
// único de "Pagos del día"). `MEDIOS_PAGO` es sólo el respaldo: si no hay etiqueta se
// traduce un medio manual conocido y, si no, se pinta "—". Un "visa" no se muestra jamás.
eq(medioPagoHistorial({ medio_pago_etiqueta: 'Tarjeta de crédito', medio_pago: 'visa' }),
    'Tarjeta de crédito', 'manda la etiqueta legible del backend');
eq(medioPagoHistorial({ medio_pago_etiqueta: 'Transferencia' }), 'Transferencia',
    'cobro manual por transferencia');
eq(medioPagoHistorial({ medio_pago_etiqueta: '  Efectivo  ' }), 'Efectivo',
    'la etiqueta se recorta');
eq(medioPagoHistorial({ medio_pago: 'transferencia' }), 'Transferencia',
    'sin etiqueta (payload viejo) el respaldo MEDIOS_PAGO traduce el medio manual');
eq(medioPagoHistorial({ medio_pago: 'visa' }), '—',
    'un medio crudo de la pasarela NO se muestra: se pinta "—"');
eq(medioPagoHistorial({ medio_pago_etiqueta: null, medio_pago: 'credit_card' }), '—',
    'sin etiqueta y con un tipo de Mercado Pago -> "—" (no se inventa tarjeta)');
eq(medioPagoHistorial({ medio_pago_etiqueta: '   ' }), '—', 'una etiqueta en blanco es "—"');
eq(medioPagoHistorial({}), '—', 'sin ninguna clave -> "—"');
eq(medioPagoHistorial(null), '—', 'un item nulo no rompe el campo');

eq(cargadoPorHistorial({ cargado_por: 'Carla Admin' }), 'Carla Admin',
    'el administrador que cargó el cobro manual');
eq(cargadoPorHistorial({ cargado_por: 'Pagó el alumno' }), 'Pagó el alumno',
    'un cobro de Mercado Pago dice quién pagó');
eq(cargadoPorHistorial({ cargado_por: '  ' }), '—', 'un nombre en blanco es "—"');
eq(cargadoPorHistorial({ cargado_por: null }), '—', 'sin dato -> "—"');
eq(cargadoPorHistorial({}), '—', 'la clave no viene (vista del alumno) -> "—"');
eq(cargadoPorHistorial(null), '—', 'un item nulo no rompe el campo');

// Guardas de fuente: los dos campos se pintan con su ETIQUETA visible (componente
// `CampoDato`: etiqueta arriba y el valor en `text-sm`), en las dos pestañas.
const iCampo = PANEL.indexOf('const CampoDato =');
const bloqueCampo = iCampo >= 0 ? PANEL.slice(iCampo, PANEL.indexOf(');', iCampo)) : '';
eq(iCampo > -1 && /etiqueta/.test(bloqueCampo) && /\{children\}/.test(bloqueCampo), true,
    'los campos etiquetados salen de un solo componente (etiqueta + valor)');
eq(/className="mt-0\.5 text-sm text-zinc-100 break-words" data-testid=\{testid\}/.test(bloqueCampo),
    true, 'el valor del campo va en text-sm (nunca text-xs ni 11 px)');

eq(/<CampoDato etiqueta="Medio de pago"[\s\S]{0,160}testid="historial-pago-medio-pago"/.test(PANEL),
    true, 'Pagos: "Medio de pago" con etiqueta visible y su data-testid');
eq(/<CampoDato etiqueta="Cargado por"[\s\S]{0,160}testid="historial-pago-cargado-por"/.test(PANEL),
    true, 'Pagos: "Cargado por" con etiqueta visible y su data-testid');
eq(/<CampoDato etiqueta="Medio de pago"[\s\S]{0,180}testid="historial-membresia-medio-pago"/.test(PANEL),
    true, 'Membresías: "Medio de pago" con etiqueta visible y su data-testid');
eq(/<CampoDato etiqueta="Cargado por"[\s\S]{0,180}testid="historial-membresia-cargado-por"/.test(PANEL),
    true, 'Membresías: "Cargado por" con etiqueta visible y su data-testid');
eq(PANEL.includes('Medio: {medio}'), false, 'se fue la línea gris "Medio: ..."');
eq(PANEL.includes('data-testid="historial-pago-medio"'), false,
    'ya no existe el span chico del medio');
eq(PANEL.includes('etiquetaMedioPago'), false,
    'el panel usa medioPagoHistorial (la etiqueta del backend), no etiquetaMedioPago');
eq(PANEL.includes('medioPagoHistorial(i)') && PANEL.includes('cargadoPorHistorial(i)'), true,
    'Pagos usa las reglas puras de utils/historialPagos');
eq(PANEL.includes('medioPagoHistorial(s)') && PANEL.includes('cargadoPorHistorial(s)'), true,
    'Membresías usa las mismas reglas puras');
eq(PANEL.includes("from '../../utils/historialPagos'"), true,
    'el panel importa el util compartido');
eq(PANEL.includes('dangerouslySetInnerHTML'), false, 'nunca se inyecta HTML para la nota');

// Tablas de escritorio (>=768 px): columnas propias, y tarjetas en el celular.
eq(PANEL.includes("columnas={['Fecha', 'Tipo', 'Detalle', 'Monto', 'Medio de pago', 'Cargado por', 'Nota']}"),
    true, 'la tabla "Detalle de pagos" tiene columnas propias para medio de pago, cargado por y nota');
eq(PANEL.includes("columnas={['Plan', 'Vigencia', 'Estado y vigencia', 'Créditos', 'Precio de lista', 'Pagado', 'Medio de pago', 'Origen', 'Cargado por']}"),
    true, 'la tabla de Membresías muestra créditos, precio de lista, pagado, medio de pago, origen y cargado por');
eq(PANEL.includes('testid="historial-membresia-origen"')
    && PANEL.includes('data-testid="historial-membresia-tabla-origen"'),
    true, 'Membresías: el Origen tiene su campo en la tarjeta del celular y su columna en la tabla');
eq(PANEL.includes('textoMontoCobrado(s) ?? pagadoDe(s)')
    && PANEL.includes('textoMedioPago(s) ?? medioPagoHistorial(s)')
    && PANEL.includes('textoCargadoPor(s) ?? cargadoPorHistorial(s)'),
    true, 'Membresías: Pagado, Medio de pago y Cargado por usan el origen del backend con su respaldo');
eq(PANEL.includes('data-testid="historial-pagos-tarjetas"')
    && PANEL.includes('data-testid="membresias-tarjetas"'), true,
    'las dos pestañas tienen su lista de tarjetas para el celular');
eq(PANEL.includes("{nota || '—'}"), true, 'sin nota se pinta "—" en la Nota (no una línea vacía)');
eq(/pagado > 0 \? clp\(pagado\) : '—'/.test(PANEL), true,
    'Membresías: sin cobro (cortesía/prueba) el Pagado es "—", no "$0"');
eq(PANEL.includes('testid="historial-pago-descuento"')
    && PANEL.includes('testid="historial-pago-tabla-descuento"'), true,
    'el descuento (LineaDescuento) conserva su data-testid en la tarjeta y en la tabla');
eq(PANEL.includes("from '../LineaDescuento'"), true,
    'Detalle de pagos usa el componente unico LineaDescuento (formato en utils/lineaDescuento)');
eq(PANEL.includes('data-testid="historial-pago"'), true,
    'la fila de la tabla de Pagos conserva su data-testid');
eq(/testid=\{`membresia-tarjeta-\$\{s\.id\}`\}/.test(PANEL)
    && /testid=\{`membresia-diferida-\$\{s\.id\}`\}/.test(PANEL), true,
    'Membresías conserva el testid de la tarjeta y el de la marca diferida');

if (fallos > 0) {
    console.log(`\n${fallos} chequeo(s) fallido(s)`);
    process.exit(1);
}
console.log('\nTodos los chequeos pasaron.');
