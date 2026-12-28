// Test aislado de "cómo se cargó cada plan" en la ficha del alumno.
//   Ejecutar:  node scripts/test-ficha-planes.mjs   (npm run test:ficha-planes)
//
// Las dos listas de planes de la ficha —la tarjeta "Planes activos" del Resumen
// (FichaAlumnoTabs) y la tabla "Suscripciones registradas" de Membresías
// (PanelHistorial)— usan el MISMO helper puro (`src/utils/fichaPlanes.js`) sobre
// los campos de `OrigenSuscripcionOut`:
//   * Cargado por: "<nombre> - 05 dic 2026" (o "Pago en la app"; sin dato, "Sin dato").
//   * Monto cobrado: "$51.000" con pago, "$0" en una cortesía, "Sin cobro registrado" sin pago.
//   * Medio de pago: Transferencia / Tarjeta / Efectivo / Otro; "Tarjeta (Mercado Pago)"
//     si el pago es de la pasarela; "No aplica" en cortesía o sin cobro.
//   * Origen: Traspaso BoxMagic, Carga manual, Carga sin cobro, Cortesía, Plan extendido,
//     Pago en la app; sin dato, "Sin dato".
//   * Plan en cola: chip "En cola" y "Empieza el 05 dic 2026".
// Un payload sin los campos nuevos (vista del alumno / payload viejo) devuelve `null`
// en Monto, Medio y Cargado por: la pantalla usa su respaldo y no se inventa nada.
import { readFileSync } from 'node:fs';
import {
    etiquetaPlanEnFicha, fechaMediaChile, ordenarPlanesFicha, tieneDatosOrigen,
    textoCargadoPor, textoCreditosPlan, textoEmpiezaEl, textoMedioPago,
    textoMontoCobrado, textoOrigen,
} from '../src/utils/fichaPlanes.js';

const leer = (rel) => readFileSync(new URL(rel, import.meta.url), 'utf8').replace(/\r\n/g, '\n');
const RESUMEN = leer('../src/components/FichaAlumnoTabs.jsx');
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

// Fila del backend con los campos de `OrigenSuscripcionOut` (como la manda el staff).
const fila = (extra = {}) => ({
    id: 1, plan_id: 2, creditos_totales: 12, creditos_disponibles: 3,
    fecha_inicio: '2026-12-01T12:00:00+00:00',
    fecha_expiracion: '2026-12-31T23:59:59+00:00',
    origen: 'carga_manual', cargado_por_nombre: 'Carla Admin',
    cargado_en: '2026-12-01', monto_clp: 51000, medio_pago: 'transferencia',
    en_cola: false,
    ...extra,
});

console.log('\n== 1. Cómo se cargó cada plan (datos del backend) ==');

// Con pago manual por transferencia.
eq(textoOrigen(fila()), 'Carga manual', 'pago manual -> Origen "Carga manual"');
eq(textoMontoCobrado(fila()), '$51.000', 'pago manual -> Monto cobrado con separador de miles');
eq(textoMedioPago(fila()), 'Transferencia', 'pago manual -> Medio "Transferencia"');
eq(textoCargadoPor(fila()), 'Carla Admin - 01 dic 2026',
    'Cargado por: nombre del admin y la fecha en que se cargó el plan');

// Pago de Mercado Pago (el alumno pagó solo en la app).
const app = fila({
    origen: 'pago_app', medio_pago: 'mercadopago', cargado_por_nombre: 'Pago en la app',
});
eq(textoOrigen(app), 'Pago en la app', 'pago por la pasarela -> Origen "Pago en la app"');
eq(textoMedioPago(app), 'Tarjeta (Mercado Pago)', 'pago por la pasarela -> "Tarjeta (Mercado Pago)"');
eq(textoCargadoPor(app), 'Pago en la app - 01 dic 2026',
    'Cargado por neutral: "Pago en la app" (no supone el género)');

// Cortesía de $0.
const cortesia = fila({
    origen: 'cortesia', monto_clp: 0, medio_pago: 'cortesia',
    cargado_por_nombre: 'Carla Admin',
});
eq(textoOrigen(cortesia), 'Cortesía', 'valor 0 con cortesía -> Origen "Cortesía"');
eq(textoMontoCobrado(cortesia), '$0', 'valor 0 con cortesía -> Monto "$0"');
eq(textoMedioPago(cortesia), 'No aplica', 'cortesía -> Medio "No aplica"');

// Plan sin pago (traspaso BoxMagic / carga sin cobro).
const traspaso = fila({
    origen: 'traspaso_boxmagic', monto_clp: null, medio_pago: null,
    cargado_por_nombre: 'Carla Admin', cargado_en: '2026-11-20',
});
eq(textoOrigen(traspaso), 'Traspaso BoxMagic', 'traspaso -> Origen "Traspaso BoxMagic"');
eq(textoMontoCobrado(traspaso), 'Sin cobro registrado', 'sin pago -> "Sin cobro registrado"');
eq(textoMedioPago(traspaso), 'No aplica', 'sin pago -> Medio "No aplica"');
eq(textoOrigen(fila({ origen: 'carga_sin_cobro', monto_clp: null, medio_pago: null })),
    'Carga sin cobro', 'alta sin cobro -> Origen "Carga sin cobro"');
eq(textoOrigen(fila({ origen: 'plan_extendido', monto_clp: null, medio_pago: null })),
    'Plan extendido', 'plan extendido -> Origen "Plan extendido"');

// Medios de la carga manual.
eq(textoMedioPago(fila({ medio_pago: 'tarjeta' })), 'Tarjeta', 'medio tarjeta');
eq(textoMedioPago(fila({ medio_pago: 'efectivo' })), 'Efectivo', 'medio efectivo');
eq(textoMedioPago(fila({ medio_pago: 'otro' })), 'Otro', 'medio otro');
eq(textoMedioPago(fila({ medio_pago: 'visa' })), 'Sin dato',
    'un valor crudo de la pasarela NUNCA se muestra: queda "Sin dato"');
eq(textoMontoCobrado(fila({ monto_clp: 0, origen: 'carga_manual' })), '$0',
    'un cobro manual de $0 también se muestra como "$0"');

// Sin dato: nada que mostrar no inventa nombre, monto ni origen.
const sinDato = fila({
    origen: 'sin_dato', cargado_por_nombre: null, cargado_en: null,
    monto_clp: null, medio_pago: null,
});
eq(textoOrigen(sinDato), 'Sin dato', 'sin origen -> "Sin dato"');
eq(textoCargadoPor(sinDato), 'Sin dato', 'sin nombre ni fecha -> "Sin dato"');
eq(textoMedioPago(sinDato), 'No aplica', 'sin cobro -> "No aplica"');
eq(textoOrigen(fila({ origen: 'codigo_desconocido' })), 'Sin dato',
    'un código que la ficha no conoce -> "Sin dato"');
eq(textoMedioPago(fila({ medio_pago: null, monto_clp: 20000 })), 'Sin dato',
    'con cobro pero sin medio informado -> "Sin dato" (no se inventa el medio)');
eq(textoOrigen(sinDato).includes('sin_dato'), false,
    'nunca se muestra el código crudo del backend');

console.log('\n== 2. Plan en cola y créditos ==');
eq(textoEmpiezaEl(fila({ fecha_inicio: '2027-01-05T03:00:00+00:00' })),
    'Empieza el 05 ene 2027', 'plan en cola: "Empieza el DD mmm AAAA" (día de Chile)');
eq(textoEmpiezaEl({ fecha_inicio: null }), '', 'sin fecha de inicio no se pinta la línea');
eq(etiquetaPlanEnFicha('programado'), 'En cola',
    'un plan que todavía no parte se rotula "En cola"');
eq(etiquetaPlanEnFicha('vigente'), 'Vigente', 'un plan corriendo se rotula "Vigente"');
eq(etiquetaPlanEnFicha('finalizado'), 'Finalizado',
    'un plan cerrado conserva el rótulo de la pestaña Planes');
eq(etiquetaPlanEnFicha('anulada'), 'Anulado', 'una anulada sigue siendo "Anulado"');
eq(textoCreditosPlan(fila()), '3 de 12', 'créditos: "X de Y"');
eq(textoCreditosPlan(fila({ creditos_totales: null, creditos_disponibles: null })),
    'Ilimitado', 'plan sin total ni cupo -> "Ilimitado"');
eq(textoCreditosPlan(fila(), true), 'Ilimitado',
    'el catálogo dice ilimitado -> "Ilimitado" (aunque la fila traiga cupo)');
eq(textoCreditosPlan(fila({ creditos_totales: null, creditos_disponibles: 5 })), '5',
    'sin totales pero con cupo -> sólo el número');
eq(textoCreditosPlan(null), '—', 'sin plan no hay cupo que inventar');

console.log('\n== 3. Fechas y payload sin los campos nuevos (vista del alumno) ==');
eq(fechaMediaChile('2026-12-01'), '01 dic 2026', 'fecha sola -> día de Chile');
eq(fechaMediaChile('2026-12-02T02:00:00+00:00'), '01 dic 2026',
    'instante UTC de la noche -> el día chileno anterior');
eq(fechaMediaChile(''), '', 'sin fecha -> vacío');
eq(fechaMediaChile('no-es-fecha'), '', 'una fecha ilegible no rompe');
eq(textoCargadoPor(fila({ cargado_en: null })), 'Carla Admin',
    'sin fecha de carga se muestra sólo el nombre (sin guion colgando)');
eq(tieneDatosOrigen(fila()), true, 'la fila del staff sí trae los campos de origen');
eq(tieneDatosOrigen({ id: 1, precio_clp: 40000 }), false,
    'un payload viejo (o del alumno) no los trae');
eq(textoMontoCobrado({ id: 1, precio_clp: 40000 }), null,
    'sin campos nuevos, Monto devuelve null (la pantalla usa su respaldo)');
eq(textoMedioPago({ id: 1, medio_pago_etiqueta: 'Efectivo' }), null,
    'sin campos nuevos, Medio devuelve null (la pantalla usa su respaldo)');
eq(textoCargadoPor({ id: 1, cargado_por: 'Carla Admin' }), null,
    'sin campos nuevos, Cargado por devuelve null (la pantalla usa su respaldo)');
eq(textoMedioPago({ medio_pago: 'transferencia' }), 'Transferencia',
    'el medio manual conocido se traduce igual (no es un valor crudo)');

console.log('\n== 4. Las dos pantallas usan el mismo helper ==');

// Resumen: tarjeta "Planes activos" / "Membresía activa".
eq(RESUMEN.includes("from '../utils/fichaPlanes'"), true,
    'el Resumen importa el helper compartido');
eq(RESUMEN.includes('etiquetaPlanEnFicha(estadoPlan)')
    && RESUMEN.includes('resumen-plan-estado-'),
    true, 'Resumen: cada plan lleva su chip ("En cola" / "Vigente")');
eq(RESUMEN.includes('textoEmpiezaEl(sus)')
    && RESUMEN.includes('resumen-plan-empieza-'),
    true, 'Resumen: un plan en cola muestra "Empieza el ..."');
eq(RESUMEN.includes('>Desde<') && RESUMEN.includes('>Hasta<')
    && RESUMEN.includes('>Créditos<'),
    true, 'Resumen: Desde, Hasta y Créditos como campos separados');
eq(RESUMEN.includes('>Monto cobrado<') && RESUMEN.includes('textoMontoCobrado(sus)')
    && RESUMEN.includes('>Medio de pago<') && RESUMEN.includes('textoMedioPago(sus)')
    && RESUMEN.includes('>Origen<') && RESUMEN.includes('textoOrigen(sus)'),
    true, 'Resumen: Monto cobrado, Medio de pago y Origen con el helper');
eq(RESUMEN.includes('textoCargadoPor(sus)')
    && RESUMEN.includes('resumen-plan-cargado-por-')
    && RESUMEN.includes('className="col-span-2" data-testid={`resumen-plan-cargado-por-'),
    true, 'Resumen: "Cargado por" a ancho completo de la grilla');
eq(RESUMEN.includes('const conOrigen = tieneDatosOrigen(sus);'), true,
    'Resumen: los campos nuevos se pintan sólo si el payload los trae');

// Membresías: tarjeta en el celular (2 columnas) y tabla desde 768 px.
eq(PANEL.includes("from '../../utils/fichaPlanes'"), true,
    'Membresías importa el mismo helper');
eq(PANEL.includes('<div className="mt-2 grid grid-cols-2 gap-2">'), true,
    'Membresías: la tarjeta del celular es una grilla de 2 columnas');
eq(PANEL.includes('etiqueta="Cargado por" className="col-span-2"'), true,
    'Membresías: "Cargado por" ocupa el ancho completo en el celular');
eq(PANEL.includes('etiqueta="Desde"') && PANEL.includes('etiqueta="Hasta"'), true,
    'Membresías: Desde y Hasta como campos separados en la tarjeta');
eq(PANEL.includes('textoMontoCobrado(s) ?? pagadoDe(s)')
    && PANEL.includes('textoMedioPago(s) ?? medioPagoHistorial(s)')
    && PANEL.includes('textoCargadoPor(s) ?? cargadoPorHistorial(s)'),
    true, 'Membresías: Pagado, Medio y Cargado por usan el helper con su respaldo');
eq(PANEL.includes('origenDe(s)')
    && PANEL.includes('testid="historial-membresia-origen"')
    && PANEL.includes('data-testid="historial-membresia-tabla-origen"'),
    true, 'Membresías: Origen en la tarjeta del celular y en la tabla de escritorio');
eq(PANEL.includes("tieneDatosOrigen(suscripcion) ? textoOrigen(suscripcion) : '—'"), true,
    'Membresías: sin los campos (vista del alumno) el Origen es "—", no "Sin dato"');
eq(PANEL.includes("'Medio de pago', 'Origen', 'Cargado por']}"), true,
    'Membresías: la tabla tiene la columna Origen entre Medio de pago y Cargado por');

console.log('\n== 5. Orden: vigentes primero, luego en cola por fecha de inicio ==');
const HOY = '2026-12-28';
const orden = ordenarPlanesFicha([
    { id: 'c', en_cola: true, fecha_inicio: '2027-02-01T03:00:00+00:00' },
    { id: 'a', en_cola: false, fecha_inicio: '2026-12-01T03:00:00+00:00' },
    { id: 'b', en_cola: true, fecha_inicio: '2027-01-05T03:00:00+00:00' },
    { id: 'd', en_cola: false, fecha_inicio: '2026-12-10T03:00:00+00:00' },
], HOY);
eq(orden.map((p) => p.id).join(','), 'a,d,b,c',
    'los vigentes conservan su orden y los en cola van por fecha de inicio');
eq(ordenarPlanesFicha([
    { id: 'cola', fecha_inicio: '2027-01-05T03:00:00+00:00' },
    { id: 'hoy', fecha_inicio: '2026-12-28T03:00:00+00:00' },
], HOY).map((p) => p.id).join(','), 'hoy,cola',
    'sin `en_cola` (payload viejo) el orden se decide por la fecha de inicio');
eq(ordenarPlanesFicha([], HOY).length, 0, 'lista vacía');
eq(ordenarPlanesFicha(null, HOY).length, 0, 'sin lista no explota');
eq(RESUMEN.includes('ordenarPlanesFicha('), true,
    'el Resumen ordena los planes con el helper compartido');

if (fallos > 0) {
    console.log(`\n${fallos} chequeo(s) fallido(s)`);
    process.exit(1);
}
console.log('\nTodos los chequeos pasaron.');
