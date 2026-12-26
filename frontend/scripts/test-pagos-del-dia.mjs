// Test aislado de la pantalla "Pagos del día" (`components/pagos/PagosDelDia.jsx`).
//   Ejecutar:  node scripts/test-pagos-del-dia.mjs   (npm run test:pagos-del-dia)
//
// El repo no tiene jsdom: se fija el CONTRATO del componente real leyendo su
// fuente. Lo que se valida es lo que el admin ve en cada cobro:
//   1. el ALUMNO va primero (primera línea, `text-sm font-bold`, no gris chico)
//   2. "Medio de pago" y "Cargado por" son dos campos con su etiqueta visible
//   3. el medio de pago ya NO es una píldora de 11 px (sin `text-[11px]` ni
//      `rounded-full` en ese campo)
//   4. desde 768 px hay TABLA con las 9 columnas acordadas y encabezado visible
//   5. nunca se pinta el valor crudo de MP ("credit_card", "visa"): se usa la
//      etiqueta que manda el backend (`medio_pago`, `cargado_por`, `canal`)
//   6. los data-testid que ya existían siguen ahí
import { readFileSync } from 'node:fs';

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

const leer = (rel) => readFileSync(new URL(rel, import.meta.url), 'utf8');
const fuente = leer('../src/components/pagos/PagosDelDia.jsx');

// ── 1. El alumno va PRIMERO en la tarjeta ───────────────────────────────────
console.log('1. La tarjeta abre con el alumno');
const iniTarjeta = fuente.indexOf('data-testid={`pago-del-dia-${p.pago_id}`}');
const finTarjeta = fuente.indexOf('{/* 2.', iniTarjeta);
ok(iniTarjeta >= 0 && finTarjeta > iniTarjeta, 'se encuentra el bloque de la tarjeta');
const cabeceraTarjeta = iniTarjeta >= 0 && finTarjeta > iniTarjeta
    ? fuente.slice(iniTarjeta, finTarjeta)
    : '';
ok(/\{p\.nombre\}/.test(cabeceraTarjeta), 'el nombre del alumno es el primer dato de la tarjeta');
ok(/text-sm font-bold/.test(cabeceraTarjeta),
    'el alumno va en tamaño normal y en negrita (text-sm font-bold)');
ok(!/text-xs/.test(cabeceraTarjeta), 'el alumno ya no es una línea gris chica (text-xs)');
ok(!/text-\[11px\]/.test(cabeceraTarjeta), 'el alumno no usa texto de 11 px');

// ── 2. Los dos campos con etiqueta visible ──────────────────────────────────
console.log('2. "Medio de pago" y "Cargado por" con su etiqueta');
ok(fuente.includes('etiqueta="Medio de pago"'), 'la tarjeta tiene el campo "Medio de pago"');
ok(fuente.includes('etiqueta="Cargado por"'), 'la tarjeta tiene el campo "Cargado por"');
ok(fuente.includes('testid="pago-del-dia-medio-pago"'),
    'el valor del medio de pago tiene data-testid');
ok(fuente.includes('testid="pago-del-dia-cargado-por"'),
    'el valor del cargado por tiene data-testid');
ok(fuente.includes('data-testid="pago-del-dia-tabla-medio-pago"')
    && fuente.includes('data-testid="pago-del-dia-tabla-cargado-por"'),
    'la tabla tiene los mismos campos con data-testid');
// Las etiquetas viven en `Campo`: etiqueta arriba y valor debajo, en `text-sm`.
ok(/const Campo = \(\{ etiqueta, testid, children \}\) => \(/.test(fuente),
    'los dos campos salen del mismo componente `Campo` (etiqueta + valor)');
ok(/className="mt-0\.5 text-sm text-zinc-100" data-testid=\{testid\}/.test(fuente),
    'el valor del campo se pinta en text-sm y no en gris chico');

// ── 3. El medio de pago ya no es una píldora de 11 px ───────────────────────
console.log('3. El medio de pago no es una píldora');
ok(!fuente.includes('text-[11px]'), 'no queda ningún text-[11px] en la pantalla');
const iniMedio = fuente.indexOf('testid="pago-del-dia-medio-pago"');
const finMedio = fuente.indexOf('</Campo>', iniMedio);
const bloqueMedio = iniMedio >= 0 && finMedio > iniMedio
    ? fuente.slice(iniMedio, finMedio)
    : '';
ok(bloqueMedio.length > 0 && !bloqueMedio.includes('rounded-full'),
    'el medio de pago no va dentro de una píldora (rounded-full)');
ok(!bloqueMedio.includes('border-zinc-700'), 'el medio de pago no va en una caja con borde');
ok(fuente.indexOf('etiqueta="Medio de pago"') < fuente.indexOf('testid="pago-del-dia-medio-pago"'),
    'la etiqueta "Medio de pago" se ve antes que el valor');

// ── 4. La tabla de escritorio (>=768 px) ────────────────────────────────────
console.log('4. Tabla desde 768 px');
ok(fuente.includes('hidden md:block') && fuente.includes('md:hidden'),
    'la tabla aparece desde 768 px y la lista de tarjetas queda para el celular');
ok(/'Alumno', 'Plan', 'Monto', 'Medio de pago', 'Cargado por',/.test(fuente)
    && /'Fecha', 'Hora', 'Origen', 'Categoría',/.test(fuente),
    'las columnas son Alumno, Plan, Monto, Medio de pago, Cargado por, Fecha, Hora, Origen, Categoría');
ok(/<thead/.test(fuente) && /<th key=\{columna\} scope="col"/.test(fuente),
    'el encabezado de la tabla es visible (thead + th)');
ok(/<tr className="text-left text-sm text-zinc-100">/.test(fuente),
    'el encabezado usa text-sm del mismo color que Alumno y Monto (text-zinc-100)');
ok(fuente.includes('data-testid="pagos-del-dia-tabla"'),
    'la tabla tiene su data-testid');

// ── 5. Nunca el valor crudo: siempre la etiqueta del backend ─────────────────
console.log('5. Sólo etiquetas legibles');
ok(fuente.includes('p.medio_pago') && fuente.includes('p.cargado_por'),
    'se usan `medio_pago` y `cargado_por` del backend');
ok(!/p\.(tipo_pago|metodo_pago)/.test(fuente),
    'la pantalla no lee el valor crudo de MP (tipo_pago / metodo_pago)');
ok(fuente.includes('{d.medio}') && !fuente.includes("{p.tipo_cobro ||"),
    'el medio que se pinta es `d.medio` (la etiqueta del backend), no `tipo_cobro`');
ok(fuente.includes("const SIN_DATO = '—';"), 'sin dato se pinta "—"');
ok(fuente.includes('p.canal || SIN_DATO'), 'el origen es el canal legible (Mercado Pago / Cobro manual)');
ok(!fuente.includes('p.origen_cobro'), 'no se muestra el origen crudo (`mercadopago` / `manual_admin`)');

// ── 6. Los data-testid que ya existían siguen ahí ───────────────────────────
console.log('6. data-testid existentes');
for (const testid of [
    'pagos-del-dia', 'pagos-del-dia-resumen', 'pagos-del-dia-vacio',
    'pagos-del-dia-lista', 'pagos-del-dia-ver-todos',
]) {
    ok(fuente.includes(`data-testid="${testid}"`), `sigue el data-testid "${testid}"`);
}
ok(fuente.includes('data-testid={`pago-del-dia-${p.pago_id}`}'),
    'cada cobro conserva su data-testid');
ok(fuente.includes('testid="aviso-pagos-del-dia"'), 'sigue el aviso de error con su testid');

// ── 7. El orden de la tarjeta ───────────────────────────────────────────────
console.log('7. Orden de la tarjeta');
const posNombre = fuente.indexOf('{/* 1. ALUMNO');
const posMonto = fuente.indexOf('{/* 2. Plan');
const posMedio = fuente.indexOf('{/* 3. Medio de pago');
const posFecha = fuente.indexOf('{/* 4. Fecha, hora y origen');
const posCategoria = fuente.indexOf('{/* 5. Categoría');
eq([posNombre, posMonto, posMedio, posFecha, posCategoria].every((p) => p >= 0)
    && posNombre < posMonto && posMonto < posMedio && posMedio < posFecha
    && posFecha < posCategoria, true,
'alumno -> plan y monto -> medio de pago y cargado por -> fecha, hora y origen -> categoría');

if (fallos > 0) {
    console.log(`\n${fallos} chequeo(s) fallido(s)`);
    process.exit(1);
}
console.log('\nTodos los chequeos pasaron.');
