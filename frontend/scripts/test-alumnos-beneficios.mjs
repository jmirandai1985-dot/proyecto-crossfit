// Test aislado de los filtros "Con beneficio" / "En cola", los íconos de la
// fila del padrón y el aviso/recuadro del Resumen de la ficha.
//   Ejecutar:  node scripts/test-alumnos-beneficios.mjs
//
// Cubre lo puro de `src/utils/alumnos.js` y `src/utils/fichaAlumno.js`, más los
// contratos de pantalla (divisoria, íconos con title + aria-label, botón
// "Ver beneficios" que cambia a la pestaña Beneficios).
import { readFileSync } from 'node:fs';
import {
    etiquetaFiltroPlan, etiquetasPlanAlumnos, iconosBeneficiosAlumno,
    normalizarFiltroPlan, paramsAlumnos,
} from '../src/utils/alumnos.js';
import {
    detallePlanEnCola, filasBeneficiosVigentes, textoBeneficioFidelizacion,
} from '../src/utils/fichaAlumno.js';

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
const leer = (rel) => readFileSync(new URL(rel, import.meta.url), 'utf8');

console.log('== 1. Chips "En prueba", "Con beneficio" y "En cola" ==');
const conteo = { todos: 34, con_plan: 25, vencidos: 7, sin_plan: 9, en_prueba: 4, con_beneficio: 5, en_cola: 2 };
eq(etiquetasPlanAlumnos(conteo).map((c) => c.texto),
    ['Todos (34)', 'Con plan (25)', 'Vencidos (7)', 'Sin plan (9)', 'En prueba (4)',
        'Con beneficio (5)', 'En cola (2)'],
    'los chips nuevos muestran su contador');
eq(etiquetasPlanAlumnos(null).map((c) => c.texto),
    ['Todos', 'Con plan', 'Vencidos', 'Sin plan', 'En prueba', 'Con beneficio', 'En cola'],
    'sin conteo aún: sin número inventado');
eq(etiquetasPlanAlumnos(conteo).slice(4, 5).map((c) => c.grupo),
    ['plan'], 'En prueba va en el grupo plan (antes de la divisoria)');
eq(etiquetasPlanAlumnos(conteo).slice(5).map((c) => c.grupo),
    ['beneficio', 'beneficio'], 'los dos chips nuevos forman su propio grupo (divisoria)');
eq(normalizarFiltroPlan('en_prueba'), 'en_prueba', '?plan=en_prueba válido');
eq(normalizarFiltroPlan('beneficio'), 'beneficio', '?plan=beneficio válido');
eq(normalizarFiltroPlan('en_cola'), 'en_cola', '?plan=en_cola válido');
eq(etiquetaFiltroPlan('en_prueba'), 'En prueba', 'etiqueta del filtro en prueba');
eq(etiquetaFiltroPlan('beneficio'), 'Con beneficio', 'etiqueta del filtro activo');
eq(etiquetaFiltroPlan('en_cola'), 'En cola', 'etiqueta del filtro en cola');
eq(paramsAlumnos({ plan: 'en_prueba' }).plan, 'en_prueba', 'el filtro en prueba viaja al backend');
eq(paramsAlumnos({ plan: 'beneficio' }).plan, 'beneficio', 'el filtro viaja al backend');
eq(paramsAlumnos({ plan: 'en_cola' }).plan, 'en_cola', 'el filtro de cola viaja al backend');
eq(paramsAlumnos({ conBeneficios: true }).con_beneficios, true,
    'el padrón pide las banderas con con_beneficios=true');
eq(paramsAlumnos().con_beneficios, undefined,
    'sin opt-in no viaja (los demás listados no cambian)');

console.log('\n== 2. Íconos de la fila (mismo gris, tooltip y aria-label) ==');
eq(iconosBeneficiosAlumno({}), [], 'sin banderas -> ningún ícono (fila igual que hoy)');
eq(iconosBeneficiosAlumno({ tiene_convenio: false, tiene_beneficio: false, en_cola: false }),
    [], 'banderas en false -> ningún ícono');
const soloConvenio = iconosBeneficiosAlumno({
    tiene_convenio: true, descuento_convenio_pct: 16.6667, descuento_pct_mostrado: 17,
});
eq(soloConvenio.map((i) => [i.icono, i.etiqueta]), [['descuento', 'Convenio 17%']],
    'descuento: tooltip "Convenio 17%" con el porcentaje mostrado');
eq(iconosBeneficiosAlumno({ tiene_convenio: true, descuento_convenio_pct: 16.6667 })
    .map((i) => i.etiqueta), ['Convenio 17%'],
    'si no viene descuento_pct_mostrado, redondea el pct exacto');
eq(iconosBeneficiosAlumno({ tiene_beneficio: true }).map((i) => [i.icono, i.etiqueta]),
    [['regalo', 'Beneficio de fidelización sin usar']], 'regalo: beneficio sin usar');
eq(iconosBeneficiosAlumno({ en_cola: true }).map((i) => [i.icono, i.etiqueta]),
    [['reloj', 'Plan en cola']], 'reloj: plan en cola');
eq(iconosBeneficiosAlumno({
    tiene_convenio: true, descuento_pct_mostrado: 17, tiene_beneficio: true, en_cola: true,
}).map((i) => i.icono), ['descuento', 'regalo', 'reloj'],
    'varios beneficios -> varios íconos juntos');

console.log('\n== 3. Aviso "Plan en cola" y recuadro "Beneficios vigentes" ==');
eq(detallePlanEnCola({
    plan_nombre: 'Mensual full', medio_pago: 'voucher', fecha_aprobacion: '2026-12-17',
}), 'Se activa cuando termine el plan actual · Pago con transferencia · Aprobado el 17-12-2026',
    'detalle del aviso con activación, medio de pago y fecha');
eq(detallePlanEnCola({
    medio_pago: 'mercadopago', fecha_aprobacion: '2026-12-17',
}), 'Se activa cuando termine el plan actual · Pago con Mercado Pago · Aprobado el 17-12-2026',
    'medio Mercado Pago');
eq(detallePlanEnCola(null), '', 'sin plan en cola no hay detalle');
eq(textoBeneficioFidelizacion({ unidad: 'pct', valor: 20 }),
    '20% de descuento en el próximo plan', 'qué es un beneficio de descuento');
eq(textoBeneficioFidelizacion({ unidad: 'clases', valor: 1 }), '1 clase gratis',
    'qué es un beneficio de 1 clase');
eq(textoBeneficioFidelizacion({ unidad: 'clases', valor: 3 }), '3 clases gratis',
    'qué es un beneficio de varias clases');
eq(filasBeneficiosVigentes({ convenio: null, fidelizacion: [],
    referidos: { descuentos_disponibles: 0 } }), [], 'sin beneficios -> recuadro no se pinta');
const filas = filasBeneficiosVigentes({
    convenio: { descuento_convenio_pct: 16.6667, descuento_pct_mostrado: 17 },
    fidelizacion: [{ unidad: 'clases', valor: 2 }],
    referidos: { descuentos_disponibles: 2 },
});
eq(filas.map((f) => f.clave), ['convenio', 'fidelizacion', 'referidos'],
    'sólo se muestran las filas que aplican (Convenio/Fidelización/Referidos)');
eq(filas[0].valor, '17% de descuento', 'Convenio usa descuento_pct_mostrado');
eq(filas[1].valor, '1 beneficio sin usar', 'Fidelización muestra la cantidad');
eq(filas[1].detalle, '2 clases gratis', 'y qué es cada beneficio');
eq(filas[2].valor, '2 descuentos disponibles', 'Referidos muestra la cantidad');
eq(filasBeneficiosVigentes({ convenio: null, fidelizacion: [],
    referidos: { descuentos_disponibles: 1 } }).map((f) => f.clave), ['referidos'],
    'una sola categoría aplica -> una sola fila');
// 2026-12: el porcentaje guardado en la ficha quedó en NULL. Con el convenio en
// null (o con porcentaje null) el recuadro NO muestra la fila Convenio y no rompe.
eq(filasBeneficiosVigentes({
    convenio: null,
    fidelizacion: [{ unidad: 'clases', valor: 2 }],
    referidos: { descuentos_disponibles: 2 },
}).map((f) => f.clave), ['fidelizacion', 'referidos'],
    'convenio null -> recuadro sin fila Convenio, el resto sigue');
eq(filasBeneficiosVigentes({
    convenio: { descuento_convenio_pct: null, descuento_pct_mostrado: null, vigente_hasta: null },
    fidelizacion: [], referidos: { descuentos_disponibles: 0 },
}), [], 'convenio con porcentaje null -> sin filas (no se pinta el recuadro)');
eq(filasBeneficiosVigentes({
    convenio: { descuento_pct_mostrado: 17, vigente_hasta: '2027-02-15' },
    fidelizacion: [], referidos: { descuentos_disponibles: 0 },
})[0].detalle, 'Vigente hasta el 15/02/2027', 'con vigencia: detalle "Vigente hasta el ..."');

console.log('\n== 4. Pantalla: divisoria, íconos y ficha ==');
const filtrosSrc = leer('../src/components/FiltrosPlanAlumnos.jsx');
const alumnosSrc = leer('../src/pages/admin/Alumnos.jsx');
const queriesSrc = leer('../src/hooks/queries.js');
const cssSrc = leer('../src/pages/admin/alumnosTabla.css');
const fichaSrc = leer('../src/components/FichaAlumnoTabs.jsx');
ok(filtrosSrc.includes('ub-planfiltros-sep')
    && filtrosSrc.includes("chip.grupo === 'beneficio'"),
    'la divisoria vertical se pinta entre los filtros de plan y los de beneficio');
ok(filtrosSrc.includes('ub-planfiltro${activo ?') && filtrosSrc.includes('aria-pressed={activo}'),
    'los chips nuevos usan el mismo estilo y aria-pressed que los actuales');
ok(cssSrc.includes('.ub-planfiltros-sep') && cssSrc.includes('width: 1px'),
    'la divisoria es una línea vertical sutil (1px)');
ok(alumnosSrc.includes('BadgePercent') && alumnosSrc.includes('Gift') && alumnosSrc.includes('Clock'),
    'los íconos son del set del proyecto (lucide-react), sin emojis');
ok(alumnosSrc.includes('title={beneficio.etiqueta}')
    && alumnosSrc.includes('aria-label={beneficio.etiqueta}'),
    'cada ícono lleva tooltip (title) y aria-label');
ok(alumnosSrc.includes('text-zinc-500') && !alumnosSrc.includes('bg-zinc-500'),
    'mismo tono gris y sin colores de relleno');
ok(alumnosSrc.includes('conBeneficios: true'),
    'el padrón pide las banderas al endpoint de alumnos');
ok(alumnosSrc.includes('iconosBeneficio.length > 0')
    && alumnosSrc.includes('iconosBeneficiosAlumno(alumno)'),
    'si no tiene banderas no se pinta nada junto al nombre');
ok(queriesSrc.includes('conBeneficios = false') && queriesSrc.includes('conBeneficios,')
    && leer('../src/utils/alumnos.js').includes('con_beneficios'),
    'el hook manda con_beneficios al backend');
ok(fichaSrc.includes('data-testid="aviso-plan-en-cola"')
    && fichaSrc.includes('Plan en cola: {planEnCola.plan_nombre}'),
    'aviso "Plan en cola: <nombre>" en el Resumen');
ok(fichaSrc.includes('detallePlanEnCola(planEnCola)')
    && fichaSrc.includes('aviso-plan-en-cola-detalle'),
    'el aviso lleva su línea de detalle');
ok(fichaSrc.includes('{planEnCola && (') && fichaSrc.includes('{filasBeneficios.length > 0 && ('),
    'aviso y recuadro sólo se pintan si hay datos');
ok(fichaSrc.includes('Beneficios vigentes') && fichaSrc.includes('data-testid="beneficios-vigentes"'),
    'recuadro "Beneficios vigentes" en el Resumen');
ok(fichaSrc.includes('data-testid="btn-ver-beneficios"')
    && fichaSrc.includes("setTab('beneficios')"),
    'botón "Ver beneficios" lleva a la pestaña Beneficios de la misma ficha');
ok(fichaSrc.includes('w-full rounded-lg border border-zinc-700'),
    'aviso y recuadro ocupan todo el ancho (también en móvil) con borde fino oscuro');
ok(!detallePlanEnCola({ medio_pago: 'voucher', fecha_aprobacion: '2026-12-17' }).includes('!'),
    'copy sin signos de exclamación');

console.log('\n' + (fallos === 0 ? 'TODO OK' : `${fallos} FALLO(S)`));
process.exit(fallos === 0 ? 0 : 1);
