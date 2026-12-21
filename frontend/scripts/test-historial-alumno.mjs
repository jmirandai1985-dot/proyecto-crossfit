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
// 3. NOTA y MEDIO DE PAGO de los cobros manuales en la tabla "Detalle de pagos": se pintan
//    debajo del nombre del plan cuando el backend los manda (vista del staff) y no se pinta
//    nada cuando no vienen (carga sin cobro, o el propio alumno, que no recibe las claves).
import { readFileSync } from 'node:fs';
import { fmtFechaChile, fmtFechaCortaChile } from '../src/utils/fecha.js';
import { etiquetaMedioPago, notaPago } from '../src/utils/historialPagos.js';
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

// Guardas de fuente: la celda "Detalle" pinta las dos líneas SÓLO cuando vienen, en texto
// chico y gris, debajo del nombre del plan, y nunca como HTML.
const iMedio = PANEL.indexOf('{medio && (');
const iTestMedio = PANEL.indexOf('data-testid="historial-pago-medio"');
const iNota = PANEL.indexOf('{nota && (');
const iTestNota = PANEL.indexOf('data-testid="historial-pago-nota"');
eq(iMedio > -1 && iMedio < iTestMedio, true,
    'la línea "Medio:" se pinta sólo si el item trae medio_pago (condicional)');
eq(iNota > -1 && iNota < iTestNota, true,
    'la nota se pinta sólo si el item la trae (condicional)');
eq(PANEL.includes('const medio = etiquetaMedioPago(i.medio_pago);')
    && PANEL.includes('const nota = notaPago(i);'), true,
    'las dos líneas salen de las reglas puras de utils/historialPagos');
eq(PANEL.includes("from '../../utils/historialPagos'"), true,
    'el panel importa el util compartido');
eq(PANEL.includes('Medio: {medio}'), true, 'el texto dice "Medio: <...>"');
eq(/data-testid="historial-pago-medio">[\s\S]{0,60}Medio: \{medio\}/.test(PANEL), true,
    'el medio va dentro de su propia línea');
eq(/data-testid="historial-pago-nota">\s*\{nota\}\s*<\/span>/.test(PANEL), true,
    'la nota se renderiza como texto de React ({nota}), en una línea propia');
eq(PANEL.includes('text-xs text-zinc-400'), true, 'las dos líneas van en texto chico y gris (zinc)');
eq(PANEL.includes('dangerouslySetInnerHTML'), false, 'nunca se inyecta HTML para la nota');
eq(PANEL.includes("columnas={['Fecha', 'Tipo', 'Detalle', 'Monto']}"), true,
    'la tabla "Detalle de pagos" conserva sus columnas');
eq(PANEL.indexOf('{i.detalle}') < iMedio && iMedio < iNota, true,
    'las dos líneas van debajo del nombre del plan (en la celda Detalle)');

if (fallos > 0) {
    console.log(`\n${fallos} chequeo(s) fallido(s)`);
    process.exit(1);
}
console.log('\nTodos los chequeos pasaron.');
