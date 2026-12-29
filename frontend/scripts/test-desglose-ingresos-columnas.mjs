// Test aislado de las columnas del desglose de "Ingresos" y del "Detalle de Movimientos".
//   Ejecutar:  node scripts/test-desglose-ingresos-columnas.mjs
//              (npm run test:desglose-ingresos)
//
// El repo no tiene jsdom: se fija el CONTRATO de los archivos reales (columnas + modal +
// Reportes) leyendo su fuente. Lo que se valida:
//   1. COLS_INGRESOS_DIA / _MES / _MEMBRESIA: Alumno PRIMERO (`principal: true`), luego
//      Plan, Monto, Medio de pago, Cargado por, Fecha, Hora, Origen y Categoría (MES conserva
//      además Tipo). "Medio de pago" y "Cargado por" son claves propias con data-testid.
//   2. Los DEMÁS desgloses (MRR, Bazar, alumnos, clases, actividad, ocupación…) conservan
//      exactamente sus columnas y ninguna marca `principal` (el modal usa la primera).
//   3. KpiDesgloseModal: filas EXPANDIBLES en el celular (`md:hidden`, botón con
//      aria-expanded + flecha que gira, línea cerrada alumno/monto/plan/hora y detalle
//      etiqueta/valor en una columna), agrupadas por día SOLO en el desglose del mes
//      (encabezado sticky "Lun 28 dic · 2 pagos · $119.000"); tabla desde 768 px
//      (`hidden md:block`, data-testid="desglose-fila"), encabezado en text-sm (sin
//      text-[11px]) y SIN whitespace-nowrap; conserva el total de cuadre, la paginación,
//      el estado vacío, `enHojaInferior` y sus data-testid.
//   4. Reportes "Detalle de Movimientos": columnas Alumno, Fecha, Tipo, Categoría, Monto,
//      Medio de pago, Cargado por, Descripción; tarjetas en el celular; sin emojis; el orden
//      por Fecha/Monto y los filtros siguen ahí.
import { readFileSync } from 'node:fs';
import {
    COLS_ACTIVIDAD, COLS_ALUMNOS, COLS_BAZAR, COLS_CLASES, COLS_INGRESOS_DIA,
    COLS_INGRESOS_MEMBRESIA, COLS_INGRESOS_MES, COLS_MRR, COLS_OCUPACION,
} from '../src/components/kpis/columnasDesglose.js';
import {
    agruparFilasPorDia, armarColumnasFila, diaDeFila, etiquetaDia,
} from '../src/components/kpis/filasDesglose.js';

let fallos = 0;
const ok = (valor, msg) => {
    if (valor) {
        console.log('  PASS  ' + msg);
    } else {
        fallos++;
        console.log('  FAIL  ' + msg);
    }
};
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

const leer = (rel) => readFileSync(new URL(rel, import.meta.url), 'utf8').replace(/\r\n/g, '\n');
const MODAL = leer('../src/components/kpis/KpiDesgloseModal.jsx');
const REPORTES = leer('../src/pages/admin/Reportes.jsx');

const etiquetas = (cols) => cols.map((c) => c.label);
const claves = (cols) => cols.map((c) => c.key);
const ORDEN_INGRESOS = ['Alumno', 'Plan', 'Monto', 'Medio de pago', 'Cargado por',
    'Fecha', 'Hora', 'Origen', 'Categoría'];

// ── 1. Ingresos: alumno primero y las dos columnas nuevas ────────────────────
console.log('1. Columnas de Ingresos (día, mes, membresía)');
eq(etiquetas(COLS_INGRESOS_DIA), ORDEN_INGRESOS, 'DÍA: orden de las 9 columnas');
eq(etiquetas(COLS_INGRESOS_MES), [...ORDEN_INGRESOS, 'Tipo'],
    'MES: las 9 + Tipo (el mes es neto: conserva ingresos y egresos)');
eq(etiquetas(COLS_INGRESOS_MEMBRESIA), ORDEN_INGRESOS, 'MEMBRESÍA: orden de las 9 columnas');

for (const [nombre, cols] of [
    ['DÍA', COLS_INGRESOS_DIA], ['MES', COLS_INGRESOS_MES],
    ['MEMBRESÍA', COLS_INGRESOS_MEMBRESIA],
]) {
    eq(cols[0].key, 'alumno', `${nombre}: la primera columna es el alumno`);
    eq(cols[0].principal, true, `${nombre}: Alumno va marcada como "principal" (título de la tarjeta)`);
    eq(cols.filter((c) => c.principal).length, 1, `${nombre}: una sola columna principal`);
    const medio = cols.find((c) => c.key === 'medio_pago');
    const cargado = cols.find((c) => c.key === 'cargado_por');
    eq([medio?.label, medio?.tipo, medio?.testid],
        ['Medio de pago', 'texto', 'desglose-medio-pago'], `${nombre}: campo "Medio de pago"`);
    eq([cargado?.label, cargado?.tipo, cargado?.testid],
        ['Cargado por', 'texto', 'desglose-cargado-por'], `${nombre}: campo "Cargado por"`);
    eq(cols.find((c) => c.key === 'monto')?.tipo, 'clp', `${nombre}: el monto es tipo 'clp'`);
}

// ── 2. Los demás desgloses conservan sus columnas ────────────────────────────
console.log('2. Los otros desgloses no cambian');
eq(claves(COLS_MRR), ['alumno', 'plan', 'periodo', 'precio_lista_clp',
    'precio_pagado_clp', 'monto', 'fecha_expiracion'], 'MRR conserva sus 7 columnas');
eq(claves(COLS_BAZAR), ['fecha', 'hora', 'alumno', 'estado', 'monto'],
    'Bazar conserva sus 5 columnas');
eq(claves(COLS_ALUMNOS), ['fecha', 'nombre', 'origen', 'canal', 'campana'],
    'Alumnos nuevos conserva sus columnas');
eq(claves(COLS_CLASES), ['fecha', 'hora', 'disciplina', 'coach'],
    'Clases conserva sus columnas');
eq(claves(COLS_ACTIVIDAD), ['fecha', 'alumno', 'disciplina'],
    'Actividad conserva sus columnas');
eq(claves(COLS_OCUPACION), ['fecha', 'disciplina', 'asistentes', 'cupo', 'pct'],
    'Ocupación conserva sus columnas');
const otros = [COLS_MRR, COLS_BAZAR, COLS_ALUMNOS, COLS_CLASES, COLS_ACTIVIDAD, COLS_OCUPACION];
ok(otros.every((cols) => cols.every((c) => !c.principal && !c.testid)),
    'ninguno de los otros desgloses marca `principal` ni `testid`: el modal usa la primera columna');

// ── 2b. Filas expandibles y agrupación por día (helpers puros) ───────────────
console.log('2b. Filas expandibles y agrupación por día');
const layoutIngresos = armarColumnasFila(COLS_INGRESOS_MES);
eq(layoutIngresos.cerrada.map((c) => c.key), ['alumno', 'monto', 'plan', 'hora'],
    'MES: línea cerrada = alumno, monto, plan y hora');
eq(layoutIngresos.detalle.map((c) => c.label),
    ['Medio de pago', 'Cargado por', 'Fecha', 'Hora', 'Origen', 'Categoría', 'Tipo'],
    'MES: detalle abierto = el resto de las columnas (incluye Fecha y Hora)');
const layoutBazar = armarColumnasFila(COLS_BAZAR);
eq(layoutBazar.cerrada.map((c) => c.key), ['alumno', 'monto', 'estado', 'hora'],
    'Bazar: línea cerrada = alumno, monto, estado y hora');
eq(layoutBazar.detalle.map((c) => c.key), ['fecha', 'hora'],
    'Bazar: detalle abierto = fecha y el resto');
const layoutDia = armarColumnasFila(COLS_INGRESOS_DIA);
eq(layoutDia.cerrada.map((c) => c.key), ['alumno', 'monto', 'plan', 'hora'],
    'Día: misma línea cerrada que el mes (sin Tipo)');
ok(!layoutDia.detalle.some((c) => c.key === 'tipo'),
    'Día: el detalle no agrega Tipo (esa columna es sólo del mes)');

eq(etiquetaDia('2026-12-28'), 'Lun 28 dic', 'rótulo del día: "Lun 28 dic"');
eq(diaDeFila({ fecha: '2026-12-28', hora: '2026-12-28T15:30:00-03:00' }, COLS_INGRESOS_MES),
    '2026-12-28', 'día de la fila desde la columna Fecha');
const fmtPrueba = (n) => `$${Number(n).toLocaleString('es-CL')}`;
const grupos = agruparFilasPorDia([
    { alumno: 'Ana', monto: 50000, fecha: '2026-12-28', hora: '2026-12-28T10:00:00-03:00' },
    { alumno: 'Beto', monto: 69000, fecha: '2026-12-28', hora: '2026-12-28T11:00:00-03:00' },
    { alumno: 'Carla', monto: 20000, fecha: '2026-12-25', hora: '2026-12-25T09:00:00-03:00' },
], COLS_INGRESOS_MES, fmtPrueba);
eq(grupos.map((g) => g.dia), ['2026-12-28', '2026-12-25'],
    'grupos por día: día más reciente primero');
eq(grupos[0].encabezado, 'Lun 28 dic · 2 pagos · $119.000',
    'encabezado: día · cantidad de pagos · total del día');
eq([grupos[1].cantidad, grupos[1].textoCantidad, grupos[1].textoTotal],
    [1, '1 pago', '$20.000'], 'un solo pago se escribe "1 pago"');
const parcial = agruparFilasPorDia([
    { alumno: 'Ana', monto: 50000, fecha: '2026-12-28' },
], COLS_INGRESOS_MES, fmtPrueba);
eq(parcial[0].encabezado, 'Lun 28 dic · 1 pago · $50.000',
    'página que corta el día: cuenta y suma sólo lo cargado');

// ── 3. El modal: filas expandibles en el celular, tabla desde 768 px ─────────
console.log('3. KpiDesgloseModal genérico');
ok(MODAL.includes('const FilaDesglose = ({ fila, layout, abierta, onToggle }) => {'),
    'la fila expandible sale de un componente propio (`FilaDesglose`)');
ok(MODAL.includes('armarColumnasFila(columnas)'),
    'lee las columnas de columnasDesglose (principal, monto/tipo clp, plan/estado, hora)');
ok(MODAL.includes('aria-expanded={abierta}'),
    'la fila cerrada es un botón con aria-expanded');
ok(MODAL.includes('ChevronRight') && MODAL.includes("abierta ? 'rotate-90' : ''"),
    'flecha chica que gira al abrir');
ok(MODAL.includes('useState(() => new Set())') && MODAL.includes('siguiente.add(clave)'),
    'varias filas pueden quedar abiertas a la vez (acordeón libre)');
ok(/text-sm font-bold text-zinc-100/.test(MODAL),
    'monto en CLP en negrita en la línea cerrada');
ok(MODAL.includes('data-testid="desglose-fila-abierta"') && MODAL.includes('<dl'),
    'la fila abierta es una lista etiqueta/valor');
ok(!MODAL.includes('sm:grid-cols-2'),
    'sin grilla de 2 columnas en celular');
ok(MODAL.includes('agruparFilasPorDia(filas, columnas, fmtCLP)'),
    'el desglose del mes agrupa por día con el total de la página cargada');
ok(MODAL.includes('agruparPorDia') && MODAL.includes('data-testid="desglose-dia-header"'),
    'encabezado del día sólo cuando corresponde al desglose del mes');
ok(MODAL.includes('sticky top-0'), 'encabezado del día sticky');
ok(MODAL.includes('{grupo.encabezado}'), 'muestra "día · pagos · total del día"');
ok(!MODAL.includes('TarjetaFila'), 'se fue la tarjeta vieja que apilaba todo');
ok(!MODAL.includes('text-[11px]'), 'no queda ningún text-[11px] en el modal');
ok(!/className="[^"]*whitespace-nowrap/.test(MODAL) && !/whitespace-nowrap\s+px-/.test(MODAL),
    'las celdas ya no fuerzan `whitespace-nowrap` (pueden quebrar línea)');
ok(/<div className="space-y-3 md:hidden" data-testid="desglose-tarjetas">/.test(MODAL),
    'las tarjetas se muestran sólo en el celular (md:hidden)');
ok(/<div className="hidden overflow-x-auto rounded-lg border border-zinc-700 md:block">/.test(MODAL),
    'la tabla se muestra desde 768 px (hidden md:block)');
ok(MODAL.includes('data-testid="desglose-tarjeta"'), 'cada tarjeta tiene data-testid="desglose-tarjeta"');
ok(MODAL.includes('data-testid="desglose-fila"'), 'cada fila tiene data-testid="desglose-fila"');
ok(/\.\.\.\(c\.testid \? \{ 'data-testid': c\.testid \} : \{\}\)/.test(MODAL),
    'la tarjeta usa el `testid` de la columna (desglose-medio-pago / desglose-cargado-por)');
ok(/\.\.\.\(c\.testid \? \{ 'data-testid': `\$\{c\.testid\}-tabla` \} : \{\}\)/.test(MODAL),
    'la tabla usa la variante `-tabla` del mismo testid (sin duplicar ids en el DOM)');
ok(MODAL.includes('<tr className="text-left text-sm font-semibold text-zinc-200">'),
    'el encabezado de la tabla es legible (text-sm, no 11 px)');
ok(MODAL.includes('data-testid="desglose-total"'), 'conserva el total de cuadre (desglose-total)');
ok(MODAL.includes('data-testid="desglose-hoja-inferior"'), 'conserva la hoja inferior móvil');
ok(MODAL.includes('Página {pagina} de {totalPaginas}'), 'conserva la paginación');
ok(MODAL.includes('{textoVacio}'), 'conserva el estado vacío');
ok(/return \(valor === null \|\| valor === undefined \|\| valor === ''\) \? '—' : String\(valor\);/.test(MODAL),
    'un valor vacío se pinta "—" (nunca en blanco)');
ok(MODAL.includes('enHojaInferior') && MODAL.includes('columnas = []'), 'conserva las props del modal');

// ── 4. Reportes: "Detalle de Movimientos" ────────────────────────────────────
console.log('4. Reportes · Detalle de Movimientos');
ok(REPORTES.includes('>Detalle de Movimientos</h2>'), 'el título ya no lleva emoji');
ok(!['\u{1F4CB}', '\u2B06', '\u2B07', '\u{1F4B8}', '\u{1F4B5}']
    .some((emoji) => REPORTES.includes(emoji))
    && !REPORTES.includes('\u{1F4B0} + Registrar'),
'sin emojis en el detalle ni en el alta de movimientos');
ok(REPORTES.includes("{m.tipo === 'ingreso' ? 'Ingreso' : 'Egreso'}"),
    'el tipo se escribe con texto: Ingreso / Egreso');
ok(REPORTES.includes('<th className="px-6 py-3 text-left text-sm font-medium">Alumno</th>'),
    'columna Alumno (primera)');
ok(REPORTES.includes('data-testid="movimiento-fila"') && REPORTES.includes('data-testid="movimiento-tarjeta"'),
    'filas de escritorio y tarjetas de celular con data-testid');
ok(REPORTES.includes('data-testid="movimiento-tabla-medio-pago"')
    && REPORTES.includes('data-testid="movimiento-tabla-cargado-por"'),
    'la tabla tiene Medio de pago y Cargado por como columnas propias');
ok(REPORTES.includes('data-testid="movimiento-medio-pago"')
    && REPORTES.includes('data-testid="movimiento-cargado-por"'),
    'la tarjeta móvil tiene los mismos dos campos');
ok(REPORTES.includes('<div className="divide-y divide-zinc-800 md:hidden" data-testid="movimientos-tarjetas">')
    && REPORTES.includes('<div className="hidden overflow-x-auto md:block">'),
    'tarjetas en el celular y tabla desde 768 px');
ok(REPORTES.includes('<ThOrden campo="fecha" etiqueta="Fecha"')
    && REPORTES.includes('<ThOrden campo="monto" etiqueta="Monto"'),
    'se puede seguir ordenando por Fecha y por Monto');
ok(REPORTES.includes('filtroTipo') && REPORTES.includes('filtroCategoria')
    && REPORTES.includes('colSpan={8}'), 'los filtros siguen y las filas vacías cubren las 8 columnas');
ok(REPORTES.includes('const titulo = textoOMenos(m.alumno) !== \'—\' ? m.alumno : textoOMenos(m.descripcion);'),
    'el título de la tarjeta es el alumno, o la descripción si el movimiento no tiene alumno');
ok(/const textoOMenos = \(valor\) => \{[\s\S]{0,160}return texto \|\| '—';/.test(REPORTES),
    'sin dato se pinta "—" (nunca en blanco)');
ok(!REPORTES.includes('dangerouslySetInnerHTML'), 'nada de HTML inyectado');

if (fallos > 0) {
    console.log(`\n${fallos} chequeo(s) fallido(s)`);
    process.exit(1);
}
console.log('\nTodos los chequeos pasaron.');
