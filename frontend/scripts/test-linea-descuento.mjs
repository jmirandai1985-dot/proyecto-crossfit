// Test aislado de `utils/lineaDescuento.js` y del componente `LineaDescuento`.
//   Ejecutar:  node scripts/test-linea-descuento.mjs
//              (npm run test:linea-descuento)
//
// 1. El objeto UNIFORME de descuento del backend
//    ({precio_lista_clp, descuento_clp, descuento_pct, cobrado_clp, origen, sin_cobro})
//    se convierte en las lineas apiladas: Lista / Descuento / Cobrado / origen.
//    Casos: manual (51.000 / 11.000 / 21,6 % / 40.000), cortesia (100 %, cobrado 0),
//    promo, porcentaje_vigente, ninguno, sin_cobro y valores null/ausentes.
// 2. Convenio informativo: "Convenio vigente: X % hasta DD/MM/YYYY".
// 3. "Descuentos aplicados" de la ficha: `esDescuentoAplicado` y
//    `filasDescuentosAplicados` (filtro de `ninguno`/`sin_cobro`, orden mas
//    reciente primero, Vigente/Vencido por dia de Chile, lista vacia).
// 4. Contrato de pantallas: el componente se usa en Resumen, Membresias,
//    Beneficios y Detalle de pagos (ficha y Mi historial) y en la lista de
//    suscripciones; ya no existe la casilla "Guardar este descuento" ni el campo
//    de porcentaje de convenio en la ficha; la pestana Beneficios de la ficha
//    muestra "Descuentos aplicados".
import { readFileSync } from 'node:fs';
import {
    TEXTO_SIN_COBRO, esDescuentoAplicado, etiquetaOrigenDescuento, filasDescuentosAplicados,
    formatearClp, formatearFechaVigencia, formatearPorcentajeDescuento,
    textoConvenioInformativo, vistaDescuento,
} from '../src/utils/lineaDescuento.js';
import { filasBeneficiosVigentes } from '../src/utils/fichaAlumno.js';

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
const ok = (cond, msg) => eq(Boolean(cond), true, msg);
const leer = (rel) => readFileSync(new URL(rel, import.meta.url), 'utf8').replace(/\r\n/g, '\n');

// ── 1. Formato base ───────────────────────────────────────────────────────────
console.log('== 1. Formato CLP, porcentaje y fecha ==');
eq(formatearClp(51000), '$51.000', 'CLP con separador de miles');
eq(formatearClp(0), '$0', 'cero es $0 (no null)');
eq(formatearClp(null), null, 'monto null -> null');
eq(formatearClp(undefined), null, 'monto ausente -> null');
eq(formatearClp('no-es-numero'), null, 'monto basura -> null');
eq(formatearPorcentajeDescuento(21.5686), '21,6 %', 'porcentaje con coma y un decimal');
eq(formatearPorcentajeDescuento(100), '100,0 %', '100 % se muestra con un decimal');
eq(formatearPorcentajeDescuento(0), '0,0 %', '0 % sin inventar nada');
eq(formatearPorcentajeDescuento(null), null, 'porcentaje null -> null');
eq(formatearFechaVigencia('2027-02-15'), '15/02/2027', 'fecha sola -> DD/MM/YYYY');
eq(formatearFechaVigencia(''), '', 'fecha vacia -> vacio');
eq(formatearFechaVigencia(null), '', 'fecha null -> vacio');
eq(formatearFechaVigencia('raro'), '', 'fecha invalida -> vacio');

// ── 2. Objeto uniforme -> lineas ──────────────────────────────────────────────
console.log('\n== 2. vistaDescuento: origen por origen ==');
// Manual (caso real: lista 51.000, cobrado 40.000 -> 21,5686 %).
const manual = vistaDescuento({
    precio_lista_clp: 51000, descuento_clp: 11000, descuento_pct: 21.5686,
    cobrado_clp: 40000, origen: 'manual', sin_cobro: false,
});
eq(manual.mostrar, true, 'manual: se pinta');
eq(manual.sinCobro, false, 'manual: no es sin cobro');
eq(manual.lista, '$51.000', 'manual: Lista $51.000');
eq(manual.descuento, '-$11.000', 'manual: Descuento -$11.000');
eq(manual.porcentaje, '21,6 %', 'manual: (21,6 %)');
eq(manual.cobrado, '$40.000', 'manual: Cobrado $40.000');
eq(manual.origen, 'Descuento manual', 'manual: etiqueta Descuento manual');
eq(manual.hayDescuento, true, 'manual: hay descuento');

// Cortesia: Pago de $0 -> 100 % y cobrado $0.
const cortesia = vistaDescuento({
    precio_lista_clp: 60000, descuento_clp: 60000, descuento_pct: 100.0,
    cobrado_clp: 0, origen: 'cortesia', sin_cobro: false,
});
eq([cortesia.lista, cortesia.descuento, cortesia.porcentaje, cortesia.cobrado, cortesia.origen],
    ['$60.000', '-$60.000', '100,0 %', '$0', 'Cortesía'],
    'cortesia: 100 % y cobrado $0');
eq(cortesia.sinCobro, false, 'cortesia NO es "sin cobro"');

// Promocion (beneficio F2 o credito de referido).
const promo = vistaDescuento({
    precio_lista_clp: 60000, descuento_clp: 12000, descuento_pct: 20,
    cobrado_clp: 48000, origen: 'promo', sin_cobro: false,
});
eq([promo.lista, promo.descuento, promo.porcentaje, promo.cobrado, promo.origen],
    ['$60.000', '-$12.000', '20,0 %', '$48.000', 'Promoción'], 'promo: Promoción');

// Convenio historico (porcentaje_vigente).
const convenio = vistaDescuento({
    precio_lista_clp: 60000, descuento_clp: 10000, descuento_pct: 16.6667,
    cobrado_clp: 50000, origen: 'porcentaje_vigente', sin_cobro: false,
});
eq([convenio.descuento, convenio.porcentaje, convenio.origen],
    ['-$10.000', '16,7 %', 'Convenio'], 'porcentaje_vigente: etiqueta Convenio');

// Ninguno (pago sin descuento): solo "Cobrado $X", sin lineas de descuento.
const ninguno = vistaDescuento({
    precio_lista_clp: 60000, descuento_clp: 0, descuento_pct: 0,
    cobrado_clp: 60000, origen: 'ninguno', sin_cobro: false,
});
eq([ninguno.mostrar, ninguno.hayDescuento, ninguno.lista, ninguno.descuento,
    ninguno.porcentaje, ninguno.origen, ninguno.cobrado],
[true, false, null, null, null, null, '$60.000'],
'ninguno: solo "Cobrado $60.000"');
eq(vistaDescuento({
    precio_lista_clp: 60000, descuento_clp: 0, descuento_pct: 0,
    cobrado_clp: 60000, origen: 'manual', sin_cobro: false,
}).origen, null, 'descuento 0 con origen manual: sin etiqueta ni lineas de descuento');

// Sin cobro: plan sin Pago registrado (pago_id null / diferido impago).
const sinCobro = vistaDescuento({
    precio_lista_clp: 60000, descuento_clp: 0, descuento_pct: 0,
    cobrado_clp: 0, origen: 'ninguno', sin_cobro: true,
});
eq([sinCobro.mostrar, sinCobro.sinCobro, sinCobro.texto, sinCobro.lista, sinCobro.cobrado,
    sinCobro.descuento, sinCobro.origen],
[true, true, TEXTO_SIN_COBRO, null, null, null, null],
'sin_cobro: solo "Sin cobro registrado", sin montos inventados');
eq(TEXTO_SIN_COBRO, 'Sin cobro registrado', 'texto exacto de sin cobro');
ok(!/\$/.test(sinCobro.texto), 'el texto de sin cobro no lleva montos');

// Null / ausentes: no rompe y no pinta nada.
eq(vistaDescuento(null).mostrar, false, 'null -> no se pinta');
eq(vistaDescuento(undefined).mostrar, false, 'undefined -> no se pinta');
eq(vistaDescuento({}).mostrar, false, 'objeto vacio -> no se pinta');
eq(vistaDescuento({
    precio_lista_clp: null, descuento_clp: null, descuento_pct: null,
    cobrado_clp: null, origen: null, sin_cobro: false,
}).mostrar, false, 'campos todos null -> no se pinta');
eq(vistaDescuento({
    precio_lista_clp: 60000, descuento_clp: 0, descuento_pct: null,
    cobrado_clp: 60000, origen: null, sin_cobro: false,
}), { mostrar: true, sinCobro: false, texto: '', lista: null, descuento: null,
    porcentaje: null, cobrado: '$60.000', origen: null, hayDescuento: false },
'sin origen ni descuento -> solo Cobrado');

eq(etiquetaOrigenDescuento('manual'), 'Descuento manual', 'etiqueta manual');
eq(etiquetaOrigenDescuento('cortesia'), 'Cortesía', 'etiqueta cortesia');
eq(etiquetaOrigenDescuento('promo'), 'Promoción', 'etiqueta promo');
eq(etiquetaOrigenDescuento('porcentaje_vigente'), 'Convenio', 'etiqueta porcentaje_vigente');
eq(etiquetaOrigenDescuento('ninguno'), '', 'ninguno no tiene etiqueta');
eq(etiquetaOrigenDescuento(null), '', 'origen null no rompe');
eq(etiquetaOrigenDescuento('inventado'), '', 'origen desconocido no inventa etiqueta');

// ── 3. Convenio informativo (sin montos) ──────────────────────────────────────
console.log('\n== 3. textoConvenioInformativo ==');
eq(textoConvenioInformativo({ descuento_convenio_vigente_pct: 21.5686,
    descuento_convenio_vigente_hasta: '2027-02-15' }),
'Convenio vigente: 22 % hasta 15/02/2027', 'ficha: pct redondeado y fecha DD/MM/YYYY');
eq(textoConvenioInformativo({ descuento_convenio_vigente_pct: 10,
    descuento_convenio_vigente_hasta: null }),
'Convenio vigente: 10 %', 'sin fecha de vigencia queda el pct');
eq(textoConvenioInformativo({ descuento_pct_mostrado: 17, vigente_hasta: '2027-02-15' }),
'Convenio vigente: 17 % hasta 15/02/2027', 'historial: descuento_pct_mostrado + vigente_hasta');
eq(textoConvenioInformativo({ pct: 10, hasta: '2027-02-15' }),
'Convenio vigente: 10 % hasta 15/02/2027', 'forma corta {pct, hasta}');
eq(textoConvenioInformativo({ descuento_convenio_vigente_pct: null,
    descuento_convenio_vigente_hasta: '2027-02-15' }), '', 'sin pct vigente -> no se pinta');
eq(textoConvenioInformativo(null), '', 'convenio null -> no se pinta');
ok(!/\$/.test(textoConvenioInformativo({ pct: 10, hasta: '2027-02-15' })),
    'el convenio informativo no muestra montos');

// Resumen de la ficha: la fila Convenio usa el mismo formato de fecha.
const filaConvenio = filasBeneficiosVigentes({
    convenio: { descuento_pct_mostrado: 17, vigente_hasta: '2027-02-15' },
    fidelizacion: [], referidos: { descuentos_disponibles: 0 },
});
eq(filaConvenio.map((f) => [f.clave, f.valor, f.detalle]),
    [['convenio', '17% de descuento', 'Vigente hasta el 15/02/2027']],
    'Resumen: fila Convenio con hasta cuando vale');
eq(filasBeneficiosVigentes({
    convenio: { descuento_pct_mostrado: 17 }, fidelizacion: [],
    referidos: { descuentos_disponibles: 0 },
})[0].detalle, '', 'Convenio sin vigente_hasta: sin detalle inventado');
eq(filasBeneficiosVigentes({
    convenio: null, fidelizacion: [], referidos: { descuentos_disponibles: 0 },
}), [], 'sin convenio vigente no hay fila');

// ── 3b. "Descuentos aplicados" (pestaña Beneficios de la ficha) ──────────────
console.log('\n== 3b. esDescuentoAplicado / filasDescuentosAplicados ==');
const manualOk = {
    precio_lista_clp: 51000, descuento_clp: 11000, descuento_pct: 21.5686,
    cobrado_clp: 40000, origen: 'manual', sin_cobro: false,
};
ok(esDescuentoAplicado(manualOk), 'manual con descuento: es descuento aplicado');
ok(esDescuentoAplicado({
    precio_lista_clp: 60000, descuento_clp: 60000, descuento_pct: 100,
    cobrado_clp: 0, origen: 'cortesia', sin_cobro: false,
}), 'cortesia: es descuento aplicado aunque el cobrado sea $0');
ok(esDescuentoAplicado({ ...manualOk, origen: 'promo' }), 'promo: es descuento aplicado');
ok(esDescuentoAplicado({ ...manualOk, origen: 'porcentaje_vigente' }), 'convenio: es descuento aplicado');
ok(!esDescuentoAplicado({
    precio_lista_clp: 60000, descuento_clp: 0, descuento_pct: 0,
    cobrado_clp: 60000, origen: 'ninguno', sin_cobro: false,
}), 'origen ninguno: NO entra a la lista');
ok(!esDescuentoAplicado({ ...manualOk, sin_cobro: true }),
    'sin_cobro (plan sin pago): NO entra aunque diga manual');
ok(!esDescuentoAplicado({ ...manualOk, descuento_clp: 0 }),
    'manual con descuento 0: NO entra (no hay descuento real)');
for (const vacio of [null, undefined, {}, 'manual', 7]) {
    ok(!esDescuentoAplicado(vacio), `descuento ausente (${JSON.stringify(vacio)}) no rompe`);
}

const HOY_LISTA = '2026-12-18';
const suscripcionesLista = [
    {   // Sin descuento: fuera
        id: 10, plan_id: 1, plan_nombre: 'Plan sin descuento',
        fecha_inicio: '2026-12-10T12:00:00+00:00', fecha_expiracion: '2027-01-10T12:00:00+00:00',
        descuento: { precio_lista_clp: 60000, descuento_clp: 0, descuento_pct: 0,
            cobrado_clp: 60000, origen: 'ninguno', sin_cobro: false },
    },
    {   // Manual vigente (el más reciente)
        id: 3, plan_id: 2, plan_nombre: 'Plan Full',
        fecha_inicio: '2026-12-01T12:00:00+00:00', fecha_expiracion: '2026-12-31T23:59:00+00:00',
        descuento: manualOk,
    },
    {   // Sin cobro: fuera
        id: 11, plan_id: 1, plan_nombre: 'Plan diferido',
        fecha_inicio: '2026-12-05T12:00:00+00:00', fecha_expiracion: '2027-01-05T12:00:00+00:00',
        descuento: { precio_lista_clp: 60000, descuento_clp: 0, descuento_pct: 0,
            cobrado_clp: 0, origen: 'ninguno', sin_cobro: true },
    },
    {   // Cortesía vencida (la más antigua); sin plan_nombre -> usa el catálogo
        id: 1, plan_id: 7, plan_nombre: null,
        fecha_inicio: '2026-10-01T12:00:00+00:00', fecha_expiracion: '2026-10-31T23:59:00+00:00',
        descuento: { precio_lista_clp: 40000, descuento_clp: 40000, descuento_pct: 100.0,
            cobrado_clp: 0, origen: 'cortesia', sin_cobro: false },
    },
    {   // Promoción vencida; sin nombre en ninguna parte -> "Plan 9"
        id: 2, plan_id: 9,
        fecha_inicio: '2026-11-01T12:00:00+00:00', fecha_expiracion: '2026-11-30T23:59:00+00:00',
        descuento: { precio_lista_clp: 60000, descuento_clp: 12000, descuento_pct: 20,
            cobrado_clp: 48000, origen: 'promo', sin_cobro: false },
    },
];
const filasLista = filasDescuentosAplicados(suscripcionesLista, {
    planes: [{ id: 7, nombre: 'Plan Estudiante' }],
    hoy: HOY_LISTA,
});
eq(filasLista.map((f) => f.id), [3, 2, 1],
    'solo planes con descuento real, mas reciente primero (por fecha de inicio)');
eq(filasLista.map((f) => f.plan), ['Plan Full', 'Plan 9', 'Plan Estudiante'],
    'nombre del plan: plan_nombre, si falta el catalogo, y "Plan <id>" al final');
eq(filasLista.map((f) => f.vence), ['31/12/2026', '30/11/2026', '31/10/2026'],
    'Vale hasta con la fecha de vencimiento (DD/MM/AAAA)');
eq(filasLista.map((f) => f.vigente), [true, false, false],
    'Vigente / Vencido segun la fecha de vencimiento (dia de Chile)');
eq(filasLista[0].descuento, manualOk, 'la fila conserva el objeto de descuento para LineaDescuento');
ok(filasLista.every((f) => !('orden' in f)), 'sin la clave interna de orden');
eq(filasLista[0], {
    id: 3, plan: 'Plan Full', descuento: manualOk, vence: '31/12/2026', vigente: true,
}, 'forma exacta de una fila');

// Con `cargado_en` (fecha en que se cargó el plan, la del cobro) manda esa fecha
// para ordenar: un plan que empieza antes pero se cargó después va primero.
const porCarga = filasDescuentosAplicados([
    {
        id: 21, plan_id: 1, plan_nombre: 'Plan A', cargado_en: '2026-12-10', fecha_inicio: '2026-11-01',
        fecha_expiracion: '2026-11-30', descuento: manualOk,
    },
    {
        id: 22, plan_id: 1, plan_nombre: 'Plan B', cargado_en: '2026-12-15', fecha_inicio: '2026-12-16',
        fecha_expiracion: '2027-01-15', descuento: manualOk,
    },
], { hoy: HOY_LISTA });
eq(porCarga.map((f) => f.id), [22, 21], 'orden por cargado_en (fecha del cobro), mas reciente primero');

// El ultimo dia del plan sigue vigente; al dia siguiente, vencido.
const unDia = (hoy) => filasDescuentosAplicados([{
    id: 5, plan_id: 1, plan_nombre: 'Plan Full',
    fecha_inicio: '2026-12-01T12:00:00+00:00', fecha_expiracion: '2026-12-18T12:00:00+00:00',
    descuento: manualOk,
}], { hoy })[0].vigente;
eq(unDia('2026-12-18'), true, 'el dia de vencimiento cuenta completo (vigente)');
eq(unDia('2026-12-19'), false, 'pasado el dia de vencimiento queda vencido');

// Un instante ISO se lleva al dia de Chile antes de comparar y formatear
// (02:00 UTC del 19 es el 18 en Chile).
const filaInstante = filasDescuentosAplicados([{
    id: 6, plan_id: 1, plan_nombre: 'Plan Full',
    fecha_inicio: '2026-12-01T12:00:00+00:00', fecha_expiracion: '2026-12-19T02:00:00+00:00',
    descuento: manualOk,
}], { hoy: HOY_LISTA })[0];
eq([filaInstante.vence, filaInstante.vigente], ['18/12/2026', true],
    'instante ISO -> dia de Chile en la fecha y en la marca');

// Sin fecha de vencimiento: no inventa fecha ni marca.
const filaSinFecha = filasDescuentosAplicados([{
    id: 8, plan_id: 3, plan_nombre: 'Plan Full', fecha_inicio: '2026-12-01T12:00:00+00:00',
    fecha_expiracion: null, descuento: manualOk,
}], { hoy: HOY_LISTA })[0];
eq([filaSinFecha.vence, filaSinFecha.vigente], ['', null],
    'sin fecha de vencimiento: sin "Vale hasta" ni marca');

// Lista vacia / datos ausentes: arreglo vacio (texto "Todavia no tiene...").
eq(filasDescuentosAplicados([], { hoy: HOY_LISTA }), [], 'lista vacia -> sin filas');
eq(filasDescuentosAplicados(null, { hoy: HOY_LISTA }), [], 'suscripciones null -> sin filas');
eq(filasDescuentosAplicados([{ id: 1, descuento: null }], { hoy: HOY_LISTA }), [],
    'sin objeto de descuento -> sin filas');

// ── 3c. Resumen: Beneficios vigentes no se rompe con el convenio en null ─────
console.log('\n== 3c. Beneficios vigentes con convenio null ==');
eq(filasBeneficiosVigentes({
    convenio: { descuento_convenio_pct: null, descuento_pct_mostrado: null, vigente_hasta: null },
    fidelizacion: [{ unidad: 'clases', valor: 2 }],
    referidos: { descuentos_disponibles: 1 },
}).map((f) => f.clave), ['fidelizacion', 'referidos'],
'convenio con porcentaje null: sin fila Convenio, el resto sigue');
eq(filasBeneficiosVigentes({
    convenio: { descuento_pct_mostrado: 17, vigente_hasta: null },
    fidelizacion: [], referidos: { descuentos_disponibles: 0 },
})[0], { clave: 'convenio', etiqueta: 'Convenio', valor: '17% de descuento', detalle: '' },
'convenio con porcentaje: fila Convenio (sin detalle si no hay fecha)');


// ── 4. Contrato de pantallas ──────────────────────────────────────────────────
console.log('\n== 4. Componente y pantallas ==');
const COMPONENTE = leer('../src/components/LineaDescuento.jsx');
const PANEL = leer('../src/components/historial/PanelHistorial.jsx');
const FICHA = leer('../src/components/FichaAlumnoTabs.jsx');
const FICHA_UTIL = leer('../src/utils/fichaAlumno.js');
const QUERIES = leer('../src/hooks/queries.js');
const PAQUETE = leer('../package.json');

ok(/from '\.\.\/utils\/lineaDescuento'/.test(COMPONENTE),
    'LineaDescuento usa la funcion pura de utils/lineaDescuento');
ok(COMPONENTE.includes('Lista {vista.lista}') && COMPONENTE.includes('Cobrado {vista.cobrado}'),
    'el componente pinta Lista y Cobrado');
ok(COMPONENTE.includes('Descuento {vista.descuento}'), 'el componente pinta Descuento');
ok(COMPONENTE.includes('data-testid={`${testid}-sin-cobro`}'), 'el componente pinta sin cobro');
ok(COMPONENTE.includes('data-testid={`${testid}-convenio`}'),
    'el componente pinta el convenio informativo');
const EMOJI = /[\u{1F000}-\u{1FAFF}\u{2600}-\u{27BF}\u{2B00}-\u{2BFF}]/u;
ok(!EMOJI.test(COMPONENTE), 'el componente no tiene emojis');
ok(!EMOJI.test(leer('../src/utils/lineaDescuento.js')), 'el util no tiene emojis');

// Resumen (Membresia actual), Membresias, Pagos y Beneficios del historial.
ok(PANEL.includes("from '../LineaDescuento'"), 'el panel del historial importa LineaDescuento');
ok(PANEL.includes('descuento={actual.descuento}')
    && PANEL.includes('testid="resumen-membresia-descuento"'),
'Resumen: usa LineaDescuento en la membresia actual');
ok(PANEL.includes('testid="membresia-actual-descuento"'),
    'Membresias: usa LineaDescuento en el plan vigente hoy');
ok(PANEL.includes('testid={`membresia-descuento-${s.id}`}'),
    'Membresias: usa LineaDescuento en la tarjeta de cada suscripcion');
ok(PANEL.includes('testid={`membresia-descuento-tabla-${s.id}`}'),
    'Membresias: usa LineaDescuento en la tabla de suscripciones');
ok(PANEL.includes('descuento={i.descuento}') && PANEL.includes('testid="historial-pago-descuento"')
    && PANEL.includes('testid="historial-pago-tabla-descuento"'),
'Detalle de pagos: usa LineaDescuento en la tarjeta y en la tabla');
ok(PANEL.includes('<LineaDescuento convenio={datos.convenio}'),
    'Beneficios: muestra el convenio informativo con LineaDescuento (sin montos)');
ok(PANEL.includes('{convenio && ('),
    'Beneficios: la tarjeta Convenio solo se pinta si hay convenio (null -> no)');
// "Descuentos aplicados" (pestaña Beneficios de la ficha): tarjeta nueva.
ok(PANEL.includes('descuentosAplicados'), 'Beneficios: recibe la lista "Descuentos aplicados"');
ok(PANEL.includes('<Card titulo="Descuentos aplicados" testid="beneficios-descuentos-aplicados">'),
    'Beneficios: tarjeta "Descuentos aplicados"');
ok(PANEL.includes('Todavía no tiene descuentos aplicados.'),
    'Beneficios: texto cuando no hay descuentos aplicados');
ok(PANEL.includes('{fila.vigente ? \'Vigente\' : \'Vencido\'}'),
    'Beneficios: marca Vigente / Vencido por fecha');
ok(PANEL.includes('Vale hasta {fila.vence}'),
    'Beneficios: linea "Vale hasta DD/MM/AAAA"');
ok(PANEL.includes('descuento={fila.descuento}'),
    'Beneficios: cada fila reutiliza LineaDescuento (sin montos propios)');
ok(PANEL.includes('{fila.plan}'), 'Beneficios: muestra el nombre del plan');
ok(!PANEL.includes('ocultarConvenio'),
    'sin el prop ocultarConvenio (la ficha ya no tiene su propio bloque de convenio)');
const idxDesc = PANEL.indexOf('titulo="Descuentos aplicados"');
const idxRegalos = PANEL.indexOf('titulo="Regalos del box"');
ok(idxDesc >= 0 && idxRegalos > idxDesc,
    '"Descuentos aplicados" va ARRIBA de "Regalos del box"');
ok(!/>\s*Sin cobro registrado\s*</.test(PANEL),
    'el texto de sin cobro vive en el util/componente, no copiado en el panel');
ok(!/>\s*sin pago registrado\s*</i.test(PANEL), 'se fue el texto viejo "sin pago registrado"');
ok(!PANEL.includes('lista {clp(i.precio_lista_clp)}'),
    'se fue la linea vieja "lista $X · -$Y" armada en la pantalla');

// Ficha: Resumen (Planes activos) y lista de suscripciones (GET /suscripciones).
ok(FICHA.includes("from './LineaDescuento'"), 'la ficha importa LineaDescuento');
ok(FICHA.includes('descuento={sus.descuento}'), 'ficha Resumen: LineaDescuento por plan activo');
ok(FICHA.includes('descuento={s.descuento}'),
    'ficha Planes: LineaDescuento en la lista de suscripciones');
ok(!FICHA.includes('descuento_convenio_pct') && !FICHA.includes('DescuentoConvenioSection'),
    'la ficha ya no tiene el campo de porcentaje de convenio');
ok(!FICHA.includes('descuento-convenio'), 'sin testids del bloque de porcentaje (input/Guardar/Quitar)');
ok(!FICHA.includes('Porcentaje (0 a 100)'), 'sin campo "Porcentaje (0 a 100)"');
ok(!FICHA.includes('useActualizarDescuentoConvenio'), 'sin la mutacion de convenio en la ficha');
ok(!QUERIES.includes('useActualizarDescuentoConvenio') && !QUERIES.includes('/descuento-convenio'),
    'se fue el hook muerto useActualizarDescuentoConvenio de queries.js');

// La casilla "Guardar este descuento" ya no existe ni se envia el campo.
ok(!FICHA.includes('cargar-cobro-guardar-descuento'), 'se fue la casilla Guardar este descuento');
ok(!FICHA.includes('Guardar este descuento'), 'se fue el texto de la casilla');
ok(!FICHA.includes('guardarDescuento') && !FICHA.includes('guardar_descuento'),
    'la carga con cobro ya no envia guardar_descuento');
ok(FICHA.includes('El descuento vale solo para este cobro.'),
    'la carga con cobro aclara que el descuento vale solo para ese cobro');
ok(!/próximas compras/.test(FICHA),
    'sin textos que prometan guardar el descuento para proximas compras');
ok(!FICHA.includes('Descuento vigente:'), 'se fue la linea vieja "Descuento vigente" con el pct crudo');
ok(FICHA.includes('descuentosAplicados={descuentosAplicados}'),
    'la pestana Beneficios de la ficha muestra "Descuentos aplicados"');
ok(FICHA.includes('filasDescuentosAplicados(suscripciones, { planes, hoy: hoyISO })'),
    'la lista sale de filasDescuentosAplicados (helper puro, sin logica duplicada)');

// Resumen de la ficha: la fila Convenio agrega hasta cuando vale.
ok(FICHA_UTIL.includes('vigente_hasta') && FICHA_UTIL.includes('formatearFechaVigencia'),
    'Beneficios vigentes del Resumen usan la fecha de vigencia del convenio');

// Script de tests agregado a package.json como los demas.
ok(PAQUETE.includes('"test:linea-descuento": "node scripts/test-linea-descuento.mjs"'),
    'package.json registra test:linea-descuento');

console.log(fallos === 0 ? '\nTODO OK' : `\n${fallos} FALLOS`);
process.exit(fallos === 0 ? 0 : 1);


