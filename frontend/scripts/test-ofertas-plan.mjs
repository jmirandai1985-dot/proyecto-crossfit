// Test aislado de las PROMOCIONES POR OFERTA (Parte B, frontend).
//   Ejecutar:  node scripts/test-ofertas-plan.mjs   (npm run test:ofertas-plan)
//
// El repo no tiene jsdom: se prueba lo que se puede probar de verdad sin
// navegador, en dos capas:
//   1. las reglas puras de `src/utils/ofertasPlan.js` (se importan y se ejecutan);
//   2. el CONTRATO de los componentes reales, leyendo su fuente: el aviso de la
//      campana, la hoja del alumno (hoja inferior en el celular y modal centrado
//      desde 768 px), el botón Pagar reutilizando el flujo de compra que ya
//      existe, la sección "Ofertas" del admin con su botón "Ofrecer promo",
//      "Anular" sólo en las pendientes y "Tarjeta" en el selector de medios.
import { readFileSync } from 'node:fs';
import {
    ESTADOS_OFERTA, FRASE_ACTIVACION, MENSAJE_OFERTA_NO_DISPONIBLE,
    TEXTO_CONFIRMAR_ANULACION, TIPO_AVISO_OFERTA,
    esAvisoOferta, etiquetaEstadoOferta, estadoOferta, mensajeError,
    normalizarOferta, normalizarOfertas, ofertaPendiente, ordenarOfertas,
    ordenarPlanesPromo,
    textoClasesOferta, textoClasesPromo, textoConfirmarOferta, textoDuracionOferta,
    textoFechaOferta, textoFilaPlanPromo, textoPeriodoPromo, textoPrecioOferta,
} from '../src/utils/ofertasPlan.js';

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

const CAMPANA = leer('../src/components/CampanaNotificaciones.jsx');
const HOJA = leer('../src/components/alumno/HojaOfertaPlan.jsx');
const SECCION = leer('../src/components/admin/OfertasAlumnoSeccion.jsx');
const HOJA_ADMIN = leer('../src/components/admin/HojaOfrecerPromo.jsx');
const FICHA = leer('../src/components/FichaAlumnoTabs.jsx');
const SOLICITAR = leer('../src/pages/alumno/SolicitarPlan.jsx');
const QUERIES = leer('../src/hooks/queries.js');
const DESTINOS = leer('../src/components/kpis/destinoNotificacion.js');
const PAQUETE = leer('../package.json');

// ── 1. Reglas puras ─────────────────────────────────────────────────────────
console.log('1. Reglas puras de las ofertas (utils/ofertasPlan.js)');
ok(esAvisoOferta(TIPO_AVISO_OFERTA), 'el tipo canónico del aviso es una oferta');
ok(esAvisoOferta('oferta_promo') && esAvisoOferta('OFERTA'), 'se aceptan alias y mayúsculas');
ok(!esAvisoOferta('pedido_nuevo') && !esAvisoOferta(null), 'otro tipo no se confunde con oferta');
eq(ESTADOS_OFERTA, { pendiente: 'Pendiente', pagada: 'Pagada', anulada: 'Anulada' },
    'los tres estados que se pintan son Pendiente, Pagada y Anulada');
eq(etiquetaEstadoOferta('pagada'), 'Pagada', 'Pagada');
eq(etiquetaEstadoOferta('anulada'), 'Anulada', 'Anulada');
eq(etiquetaEstadoOferta('cualquiera'), 'Pendiente', 'un estado raro se pinta Pendiente');
eq(estadoOferta({ estado: 'PAGADO' }), 'pagada', 'el estado se normaliza (sin mayúsculas)');
eq(ofertaPendiente({ estado: 'anulada' }), false, 'una anulada NO está pendiente');

const plana = normalizarOferta({
    id: 7, alumno_id: 3, plan_id: 11, estado: 'pendiente',
    created_at: '2026-12-20T10:00:00Z',
    plan_nombre: 'Plan CrossFit', precio_clp: 48000,
    clases_por_mes: 12, duracion_meses: 3,
});
const anidada = normalizarOferta({
    id: 8, estado: 'pagada',
    plan: {
        id: 12, nombre: 'Plan Full', precio_clp: 60000,
        es_ilimitado: true, duracion_dias: 90,
    },
});
eq([plana.id, plana.planId, plana.nombrePlan, plana.precioClp],
    [7, 11, 'Plan CrossFit', 48000], 'lee la oferta con el plan PLANO (plan_nombre/plan_id)');
eq([anidada.id, anidada.planId, anidada.nombrePlan, anidada.precioClp],
    [8, 12, 'Plan Full', 60000], 'lee la oferta con el plan ANIDADO (oferta.plan.*)');
eq(anidada.duracionMeses, 3, 'sin duracion_meses, los 90 días son 3 meses');
eq(textoClasesOferta(plana), '12', 'clases por mes con número');
eq(textoClasesOferta(anidada), 'ilimitado', 'plan ilimitado se muestra "ilimitado"');
eq(textoDuracionOferta(plana), '3 meses', 'duración en meses');
eq(textoDuracionOferta({ duracionMeses: 1 }), '1 mes', 'un solo mes en singular');
eq(textoPrecioOferta(plana), '$48.000', 'monto en CLP con formato chileno');
eq(textoPrecioOferta({ precioClp: 0 }), '$0', 'sin precio se pinta $0 (no un texto raro)');
ok(textoFechaOferta({ fecha: null }) === '—', 'sin fecha se pinta —');

const mezcla = ordenarOfertas([
    { id: 1, estado: 'pagada', fecha: '2026-12-01T10:00:00Z' },
    { id: 2, estado: 'pendiente', fecha: '2026-12-02T10:00:00Z' },
    { id: 3, estado: 'pendiente', fecha: '2026-12-05T10:00:00Z' },
]);
eq(mezcla.map((o) => o.id), [3, 2, 1], 'las pendientes primero y, dentro de cada grupo, la más nueva');
eq(normalizarOfertas({ ofertas: [{ id: 1 }, { id: 2 }] }).length, 2, 'acepta { ofertas: [] }');
eq(normalizarOfertas(null), [], 'una respuesta nula no rompe la lista');

eq(textoConfirmarOferta('Plan Full', 'Ana'), 'Ofrecer Plan Full a Ana',
    'la confirmación del admin dice "Ofrecer <plan> a <alumno>"');
eq(TEXTO_CONFIRMAR_ANULACION, 'Se quitará el aviso al alumno',
    'la confirmación de anular avisa que se quita el aviso');
eq(FRASE_ACTIVACION, 'Se activa cuando se confirme tu pago', 'la frase de activación es la acordada');
ok(MENSAJE_OFERTA_NO_DISPONIBLE.includes('anuló')
    && MENSAJE_OFERTA_NO_DISPONIBLE.includes('pagada'),
'el mensaje de oferta inexistente nombra las dos causas');
eq(mensajeError({ response: { data: { detail: 'Deuda abierta' } } }, 'x'), 'Deuda abierta',
    'se muestra el mensaje del backend tal cual');
eq(mensajeError({}, 'texto por defecto'), 'texto por defecto', 'sin detalle, el texto por defecto');

// ── 1.1. Orden de la lista de planes promo: por clases y Full al final ───────
console.log('1.1. Orden de los planes promo por cantidad de clases (ordenarPlanesPromo)');
const promoOrden = (extra) => ({
    planId: extra.planId, nombrePlan: extra.nombrePlan || `Plan ${extra.planId}`,
    precioClp: 0, esIlimitado: false, clasesPorMes: null, ...extra,
});
const planesPromoDesordenados = [
    promoOrden({ planId: 10, nombrePlan: 'Promo 10', clasesPorMes: 10, precioClp: 40000 }),
    promoOrden({ planId: 12, nombrePlan: 'Promo 12', clasesPorMes: 12, precioClp: 45000 }),
    promoOrden({ planId: 16, nombrePlan: 'Promo 16', clasesPorMes: 16, precioClp: 50000 }),
    promoOrden({ planId: 5, nombrePlan: 'Promo 5', clasesPorMes: 5, precioClp: 30000 }),
    promoOrden({ planId: 8, nombrePlan: 'Promo 8', clasesPorMes: 8, precioClp: 35000 }),
    promoOrden({ planId: 99, nombrePlan: 'Full', esIlimitado: true, clasesPorMes: null, precioClp: 60000 }),
];
const planesPromoOrdenados = ordenarPlanesPromo(planesPromoDesordenados);
eq(planesPromoOrdenados.map((p) => p.planId), [5, 8, 10, 12, 16, 99],
    'planes promo ordenados 5, 8, 10, 12, 16 y el ilimitado (Full) al final');
eq(planesPromoDesordenados.map((p) => p.planId), [10, 12, 16, 5, 8, 99],
    'ordenarPlanesPromo NO muta el arreglo original (copia con [...planes])');
eq(ordenarPlanesPromo([]), [], 'lista vacía devuelve []');
eq(ordenarPlanesPromo(null), [], 'null devuelve []');
eq(ordenarPlanesPromo(undefined), [], 'undefined devuelve []');
eq(ordenarPlanesPromo([
    promoOrden({ planId: 201, nombrePlan: 'Sin clases', clasesPorMes: null }),
    promoOrden({ planId: 202, nombrePlan: 'Full', esIlimitado: true }),
    promoOrden({ planId: 203, nombrePlan: 'Promo 5', clasesPorMes: 5 }),
]).map((p) => p.planId), [203, 202, 201],
'un plan sin clases (null) va al final, después del ilimitado');
eq(ordenarPlanesPromo([
    promoOrden({ planId: 302, nombrePlan: 'Caro', clasesPorMes: 8, precioClp: 40000 }),
    promoOrden({ planId: 301, nombrePlan: 'Barato', clasesPorMes: 8, precioClp: 35000 }),
]).map((p) => p.planId), [301, 302],
'mismas clases: primero el de menor precio');
eq(ordenarPlanesPromo([
    promoOrden({ planId: 402, nombrePlan: 'Promo Z', clasesPorMes: 8, precioClp: 35000 }),
    promoOrden({ planId: 401, nombrePlan: 'Promo A', clasesPorMes: 8, precioClp: 35000 }),
]).map((p) => p.planId), [401, 402],
'mismo precio y mismas clases: desempata por nombrePlan (localeCompare es)');
eq(ordenarPlanesPromo([
    promoOrden({ planId: 501, nombrePlan: 'Full', esIlimitado: true, clasesPorMes: 30 }),
    promoOrden({ planId: 502, nombrePlan: 'Promo 16', clasesPorMes: 16 }),
]).map((p) => p.planId), [502, 501],
'un ilimitado (aunque traiga un número de clases) va después de los planes con clases');
eq(ordenarPlanesPromo([
    promoOrden({ planId: 602, nombrePlan: 'Sin clases B', clasesPorMes: null, precioClp: 20000 }),
    promoOrden({ planId: 601, nombrePlan: 'Sin clases A', clasesPorMes: null, precioClp: 10000 }),
]).map((p) => p.planId), [601, 602],
'los planes sin clases también se desempatan por precio ascendente');

// ── 1.2. La hoja "Ofrecer promo" aplica ese orden ────────────────────────────
console.log('1.2. HojaOfrecerPromo ordena la lista de planes promo');
ok(HOJA_ADMIN.includes('ordenarPlanesPromo'),
    'HojaOfrecerPromo.jsx usa ordenarPlanesPromo');
ok(/import \{[\s\S]{0,300}?ordenarPlanesPromo[\s\S]{0,300}?\} from '\.\.\/\.\.\/utils\/ofertasPlan';/.test(HOJA_ADMIN),
    'HojaOfrecerPromo.jsx importa ordenarPlanesPromo de utils/ofertasPlan');
ok(/ordenarPlanesPromo\(\s*normalizarOfertas\(planesQ\.data\)\s*\.filter\(/.test(HOJA_ADMIN),
    'el useMemo de planes ordena con ordenarPlanesPromo después del filter');

// ── 1b. Contrato de la Parte A (adenda): las formas EXACTAS que llegan ──────
console.log('1b. Contrato de la Parte A: ofertas con plan anidado y planes promo pelados');
// GET /ofertas-plan/mias y GET /ofertas-plan?alumno_id= :
// [{id, estado, created_at, plan: {id, nombre, precio_clp, creditos,
//   es_ilimitado, periodo_meses, duracion_dias}}]
const OFERTAS_CONTRATO = [{
    id: 41, estado: 'pendiente', created_at: '2026-12-20T10:00:00Z',
    plan: {
        id: 9, nombre: 'Plan Full', precio_clp: 48000, creditos: 12,
        es_ilimitado: false, periodo_meses: null, duracion_dias: 30,
    },
}];
// GET /ofertas-plan/planes-promo : el PLAN pelado, sin `plan` ni `plan_id`.
const PROMO_CONTRATO = [
    {
        id: 7, nombre: 'Plan Promo Verano', precio_clp: 39000, creditos: 8,
        es_ilimitado: false, periodo_meses: 3, duracion_dias: 90,
    },
    {
        id: 8, nombre: 'Plan Full Promo', precio_clp: 60000, creditos: null,
        es_ilimitado: true, periodo_meses: null, duracion_dias: 30,
    },
];
const ofertaContrato = normalizarOfertas(OFERTAS_CONTRATO)[0];
eq([ofertaContrato.id, ofertaContrato.planId, ofertaContrato.nombrePlan, ofertaContrato.estado],
    [41, 9, 'Plan Full', 'pendiente'],
    'la oferta trae su id (41) y el del plan anidado (9) por separado');
eq([textoPrecioOferta(ofertaContrato), textoClasesOferta(ofertaContrato),
    textoDuracionOferta(ofertaContrato)], ['$48.000', '12', '1 mes'],
'la oferta se pinta con precio, clases por mes y duración desde plan.*');
const promoContrato = normalizarOfertas(PROMO_CONTRATO);
eq([promoContrato[0].planId, promoContrato[0].nombrePlan, textoPrecioOferta(promoContrato[0])],
    [7, 'Plan Promo Verano', '$39.000'],
    'un plan del catálogo promo usa SU id como plan_id (no se descarta por falta de plan_id)');
eq(promoContrato.length, 2, 'los dos planes promo sobreviven a la normalización');
eq(textoDuracionOferta(promoContrato[0]), '3 meses', 'periodo_meses del plan define la duración');
eq(textoClasesOferta(promoContrato[0]), '8', 'creditos por ciclo del extendido');
eq(textoClasesOferta(promoContrato[1]), 'ilimitado', 'creditos NULL + es_ilimitado = ilimitado');
eq(textoDuracionOferta(promoContrato[1]), '1 mes', 'sin periodo_meses manda duracion_dias (30)');
ok(normalizarOfertas(PROMO_CONTRATO).every((p) => p.planId !== null && p.planId !== undefined),
    'ningún plan promo queda sin planId (el filtro del admin no lo deja fuera)');
eq(TIPO_AVISO_OFERTA, 'oferta_plan', 'el tipo de aviso es exactamente oferta_plan');
ok(TIPO_AVISO_OFERTA.length <= 20, 'el tipo de aviso entra en el VARCHAR(20) de la tabla');

// ── 1c. Hoja "Ofrecer promo": textos de la fila compacta del paso 1 ─────────
console.log('1c. Hoja "Ofrecer promo": fila compacta del paso 1 (nombre, clases y duración)');
// Los planes promo que devuelve `GET /ofertas-plan/planes-promo` son el PLAN
// pelado; la fila compacta se arma con esas reglas puras.
const promoTrimestral = normalizarOfertas([{
    id: 21, nombre: 'Promo 3x2', precio_clp: 48000, creditos: 5,
    es_ilimitado: false, periodo_meses: 3, duracion_dias: 90,
}])[0];
const promoFull = normalizarOfertas([{
    id: 22, nombre: 'Promo 3x2', precio_clp: 66000, creditos: null,
    es_ilimitado: true, periodo_meses: 3, duracion_dias: 90,
}])[0];
const promoSemestral = normalizarOfertas([{
    id: 23, nombre: 'Promo 3x2', precio_clp: 90000, creditos: 5,
    es_ilimitado: false, periodo_meses: 6, duracion_dias: 180,
}])[0];
eq(textoFilaPlanPromo(promoTrimestral), 'Promo 3x2 · 5 clases por mes',
    'la fila de plan muestra "Promo 3x2" y sus clases: "Promo 3x2 · 5 clases por mes"');
eq(textoPeriodoPromo(promoTrimestral), 'Trimestral',
    'debajo, en letra chica, la duración de 3 meses se pinta "Trimestral"');
eq(textoPrecioOferta(promoTrimestral), '$48.000',
    'a la derecha de la fila va el precio con formato CLP');
eq(textoFilaPlanPromo(promoFull), 'Promo 3x2 · Full',
    'el plan ilimitado se pinta "Promo 3x2 · Full"');
ok(!textoFilaPlanPromo(promoFull).includes('ilimitado')
    && !textoClasesPromo(promoFull).includes('clases'),
'la fila de un ilimitado NO dice "ilimitado clases por mes"');
eq(textoPeriodoPromo(promoSemestral), '6 meses',
    'si el plan trae otra duración (6 meses) se muestra "N meses"');
eq(textoPeriodoPromo({ duracionMeses: 1 }), '1 mes', 'un solo mes en singular');
eq(textoPeriodoPromo({ duracionMeses: null }), '', 'sin duración no se inventa un período');
eq(textoClasesPromo({ esIlimitado: false, clasesPorMes: 1 }), '1 clase por mes',
    'una sola clase por mes en singular');

// ── 2. Campana: el aviso de oferta abre la hoja ─────────────────────────────
console.log('2. Campana: el aviso de oferta se ve y abre la hoja');
ok(CAMPANA.includes("import HojaOfertaPlan from './alumno/HojaOfertaPlan'"),
    'la campana monta la hoja de ofertas');
ok(/\[TIPO_AVISO_OFERTA\]: 'Oferta de plan'/.test(CAMPANA),
    'el tipo de oferta tiene su etiqueta legible en la campana');
ok(/\[TIPO_AVISO_OFERTA\]: \['alumno'\]/.test(CAMPANA),
    'la oferta es un aviso del ALUMNO (otro rol no la abre)');
ok(CAMPANA.includes('data-testid\': \'oferta-aviso\'') || CAMPANA.includes("'data-testid': 'oferta-aviso'"),
    'cada aviso de oferta tiene data-testid="oferta-aviso"');
ok(CAMPANA.includes('const abrirHojaOferta = () => {')
    && CAMPANA.includes('setHojaOferta(true);'),
'el toque en el aviso abre la hoja (no navega a otra pantalla)');
ok(/const destino = oferta \? null : destinoDe\(n\.tipo, rol\)/.test(CAMPANA),
    'el aviso de oferta no usa la tabla de destinos: su destino es la hoja');
ok(CAMPANA.includes('{n.mensaje}'),
    'el texto del aviso que manda el backend se sigue mostrando');
ok(CAMPANA.includes('<HojaOfertaPlan isOpen={hojaOferta} onCerrar={cerrarHojaOferta} />'),
    'la hoja se abre desde el estado de la campana');
ok(CAMPANA.includes('data-testid="oferta-aviso-error"'),
    'si la oferta ya no existe, el mensaje se lee aunque la hoja se cierre');

// ── 3. Hoja del alumno: hoja inferior / modal centrado ──────────────────────
console.log('3. Hoja del alumno: inferior en el celular, centrada en escritorio');
ok(HOJA.includes("import { createPortal } from 'react-dom';"),
    'la hoja se monta con un PORTAL (createPortal de react-dom)');
ok(HOJA.includes('return createPortal(') && HOJA.includes('document.body,'),
    'el portal va a document.body: el z-[60] compite en la raiz y no queda atrapado en el header z-30 (barra inferior .ub-nav z-40)');
ok(HOJA.indexOf('if (!isOpen) return null;') > 0
    && HOJA.indexOf('if (!isOpen) return null;') < HOJA.indexOf('return createPortal('),
'cerrada no renderiza nada: el portal ni se arma');
ok(HOJA.includes('fixed inset-0 flex items-end justify-center bg-black/70 md:items-center md:p-4'),
    'movil: anclada abajo (items-end); escritorio: centrada (md:items-center)');
ok(HOJA.includes('mx-auto mb-3 h-1.5 w-10 rounded-full bg-zinc-700 md:hidden'),
    'la manilla de hoja inferior se oculta desde 768 px (md:hidden)');
ok(HOJA.includes('pb-[max(1rem,env(safe-area-inset-bottom))]'),
    'el contenedor scrolleable deja aire abajo (safe-area): el boton Pagar no queda pegado al borde');
ok(HOJA.includes('md:pb-5'), 'en escritorio se conserva el padding inferior de siempre');
ok(HOJA.includes('rounded-t-2xl') && HOJA.includes('md:rounded-2xl'),
    'movil: esquinas de arriba; escritorio: las cuatro esquinas');
ok(HOJA.includes('role="dialog"') && HOJA.includes('aria-modal="true"'),
    'la hoja es un diálogo accesible');
ok(HOJA.includes('data-testid="oferta-hoja"'), 'la hoja tiene data-testid="oferta-hoja"');
ok(HOJA.includes('data-testid="oferta-pagar"'), 'cada oferta tiene su botón con data-testid="oferta-pagar"');
ok(HOJA.includes('useMisOfertas({ enabled: isOpen })'),
    'el detalle sale de GET /ofertas-plan/mias (sólo al abrir)');
ok(HOJA.includes('{oferta.nombrePlan}') && HOJA.includes('{textoPrecioOferta(oferta)}')
    && HOJA.includes('{textoClasesOferta(oferta)}') && HOJA.includes('{textoDuracionOferta(oferta)}'),
'la hoja muestra nombre, precio, clases por mes y duración');
ok(HOJA.includes('{FRASE_ACTIVACION}'),
    'la frase "Se activa cuando se confirme tu pago" va en cada oferta');
ok(HOJA.includes('{ofertas.map((oferta) => {'),
    'varias ofertas pendientes se listan como tarjetas, cada una con su Pagar');
ok(/normalizarOfertas\(ofertasQ\.data\)\)\.filter\(ofertaPendiente\)/.test(HOJA),
    'sólo las pendientes se pueden pagar');

// ── 4. Pagar: reutiliza el flujo de compra existente ─────────────────────────
console.log('4. Pagar reutiliza la compra que ya existe');
ok(HOJA.includes("irAPagar(oferta, 'tarjeta')")
    && HOJA.includes("irAPagar(oferta, 'transferencia')"),
'el alumno elige Tarjeta (Mercado Pago) o Transferencia');
ok(HOJA.includes('Tarjeta (Mercado Pago)') && HOJA.includes('Transferencia'),
    'las dos opciones se nombran como en la pantalla de compra');
ok(HOJA.includes('usePagoDisponible({ enabled: isOpen })'),
    'la tarjeta sólo se ofrece si la pasarela está encendida (misma regla de Solicitar plan)');
ok(HOJA.includes('navigate(`/alumno/solicitar-plan?plan_id=${actual.planId}&medio=${medio}`)'),
    'Pagar LLEVA a la pantalla de compra de siempre con el plan_id de la oferta');
ok(HOJA.includes("qc.invalidateQueries({ queryKey: ['planes'] });"),
    'invalida el catálogo de planes: el plan solo_oferta recién visible tiene que estar en /planes');
ok(!/api\.post\(/.test(HOJA) && !HOJA.includes('useCrearPagoMembresia'),
    'la hoja NO llama a ningún endpoint de pago nuevo ni duplica el cobro');
ok(!(/api\./).test(HOJA), 'la hoja ni siquiera habla con la API: todo pasa por los hooks');
ok(HOJA.includes('const res = await ofertasQ.refetch();'),
    'antes de salir a pagar se REVISA contra el backend que la oferta siga pendiente');
ok(HOJA.includes('cerrar(MENSAJE_OFERTA_NO_DISPONIBLE);'),
    'si la oferta ya no existe: mensaje claro y la hoja se cierra');
ok(HOJA.includes('role="alert"') && HOJA.includes('data-testid="oferta-hoja-error"'),
    'los errores se muestran con su testid (sin catch mudo)');
ok(HOJA.includes('data-testid="oferta-hoja-vacia"'),
    'sin ofertas pendientes se dice, no se deja la hoja vacía');

// ── 5. La pantalla de compra acepta el plan de la oferta ────────────────────
console.log('5. Solicitar plan: plan_id y medio desde la oferta');
ok(SOLICITAR.includes("const [searchParams] = useSearchParams();")
    && SOLICITAR.includes("const planOfertaId = searchParams.get('plan_id');")
    && SOLICITAR.includes("const medioOferta = searchParams.get('medio');"),
'Solicitar plan lee plan_id y medio de la URL');
ok(/if \(!planOfertaId \|\| planSeleccionado \|\| planes\.length === 0\) return;/.test(SOLICITAR)
    && SOLICITAR.includes('setPlanSeleccionado(plan);'),
'preselecciona el plan de la oferta y salta al paso de pago');
ok(SOLICITAR.includes("medioOferta === 'transferencia'")
    && SOLICITAR.includes("medioOferta === 'tarjeta' ? false : null"),
'el bloque del medio elegido arranca abierto (sin ``null`` cuando no hay ?medio=)');
ok(SOLICITAR.includes("api.get('/api/v1/pagos/disponibilidad')") === false
    && QUERIES.includes("api.post('/api/v1/pagos/membresia', payload)"),
'el cobro real sigue siendo el mismo endpoint de Mercado Pago de siempre');

// ── 6. Admin: pestaña "Promociones" y botón "Ofrecer promo" ─────────────────
console.log('6. Ficha del alumno: pestaña Promociones y botón Ofrecer promo');
// La rama de una pestaña del selector: desde `tab === '<clave>' ? (` hasta el
// siguiente `) : tab === '` (o el final si es la última).
const ramaDeTab = (clave) => {
    const inicio = FICHA.indexOf(`tab === '${clave}' ? (`);
    if (inicio < 0) return '';
    const siguiente = FICHA.indexOf(") : tab === '", inicio + 1);
    return FICHA.slice(inicio, siguiente > inicio ? siguiente : undefined);
};
const ramaMembresias = ramaDeTab('membresias');
const ramaPromociones = ramaDeTab('promociones');

ok(FICHA.includes("import OfertasAlumnoSeccion from './admin/OfertasAlumnoSeccion'"),
    'la ficha monta la sección Ofertas');
ok(/\{ key: 'promociones', label: 'Promociones', soloAdmin: true \}/.test(FICHA),
    'existe la pestaña "Promociones" (key promociones, label Promociones)');
ok(FICHA.indexOf("{ key: 'promociones'") > FICHA.indexOf("{ key: 'membresias'")
    && FICHA.indexOf("{ key: 'promociones'") < FICHA.indexOf("{ key: 'asistencia'"),
'la pestaña Promociones va justo despues de Membresias');
ok(FICHA.includes('if (t.soloAdmin && !esAdmin) return null;'),
    'la pestaña se oculta a los no admin (solo el admin la ve)');
ok(FICHA.includes('{tabsVisibles.map(')
    && /const tabsVisibles = \[\.\.\.TABS, \{ key: 'cargar', label: 'Cargar plan' \}\];/.test(FICHA),
'la barra de pestañas sigue armandose con tabsVisibles (sin tocar su contrato)');
const setPanel = (FICHA.match(/const SECCIONES_PANEL = new Set\(\[([\s\S]*?)\]\);/) || [])[1] || '';
ok(setPanel.length > 0 && !setPanel.includes("'promociones'"),
    'Promociones NO entra en SECCIONES_PANEL (no usa usePanelHistorial)');
ok(ramaPromociones.length > 0
    && /<OfertasAlumnoSeccion alumnoId=\{alumnoId\} alumnoNombre=\{nombreAlumno\} \/>/.test(ramaPromociones),
'la seccion Ofertas se renderiza en la rama de la pestaña Promociones');
ok(/\{esAdmin && \(\s*<OfertasAlumnoSeccion/.test(ramaPromociones),
    'dentro de la rama Promociones, solo el admin (no el coach ni el alumno) la ve');
ok(ramaPromociones.includes('<div className="space-y-5">'),
    'la rama Promociones envuelve la seccion en un contenedor space-y-5');
ok(ramaMembresias.length > 0 && !ramaMembresias.includes('OfertasAlumnoSeccion'),
    'Membresias ya NO renderiza la seccion Ofertas');
ok(ramaMembresias.includes('<SeccionMembresias'),
    'Membresias vuelve a ser solo la seccion de membresias');
ok(ramaPromociones.includes('OfertasAlumnoSeccion')
    && FICHA.indexOf("tab === 'promociones' ? (") > FICHA.indexOf("tab === 'membresias' ? ("),
'la pestana Promociones va despues de Membresias en el selector de contenido');
ok(SECCION.includes('data-testid="oferta-ofrecer"') && SECCION.includes('Ofrecer promo'),
    'la ficha tiene el botón "Ofrecer promo" (data-testid="oferta-ofrecer")');
ok(SECCION.includes('<HojaOfrecerPromo') && HOJA_ADMIN.includes('usePlanesPromo()'),
    'el botón abre la hoja con los planes promo (GET /ofertas-plan/planes-promo)');
ok(HOJA_ADMIN.includes('useOfrecerPromo()')
    && QUERIES.includes("api.post('/api/v1/ofertas-plan', payload)")
    && QUERIES.includes('/api/v1/ofertas-plan/planes-promo'),
'los endpoints son los de la Parte A (planes-promo y POST /ofertas-plan)');
ok(HOJA_ADMIN.includes('onClick={() => elegir(plan)}'),
    'un toque en la fila del plan elige (no crea la oferta)');
// PASO 1: filas compactas. Toda la fila es el botón (56 px de alto, sobre el
// mínimo táctil de 48 px), con el nombre y las clases a la izquierda, el precio
// a la derecha y la duración en letra chica debajo.
ok(HOJA_ADMIN.includes('{textoFilaPlanPromo(plan)}')
    && HOJA_ADMIN.includes('{textoPeriodoPromo(plan)}')
    && HOJA_ADMIN.includes('{textoPrecioOferta(plan)}'),
'la fila de plan muestra "Promo 3x2 · 5 clases por mes" (textoFilaPlanPromo), la duración y el precio');
ok(HOJA_ADMIN.includes('min-h-[56px]')
    && HOJA_ADMIN.includes('data-testid={`oferta-promo-${plan.planId}`}'),
'cada fila es un botón de 56 px con toda su superficie tocable');
// PASO 2: UNA sola confirmación final (sin el paso intermedio "Sí / No").
ok(HOJA_ADMIN.includes('data-testid="oferta-ofrecer-confirmar-si"')
    && HOJA_ADMIN.includes("'Sí, ofrecer la promo'"),
'el paso 2 confirma con "Sí, ofrecer la promo" en un solo paso');
ok(!HOJA_ADMIN.includes('data-testid="oferta-ofrecer-confirmar"')
    && !HOJA_ADMIN.includes('data-testid="oferta-ofrecer-confirmar-no"')
    && !HOJA_ADMIN.includes('setConfirmando'),
'no queda el paso intermedio: sin oferta-ofrecer-confirmar ni confirmar-no');
ok(HOJA_ADMIN.includes('{textoPrecioOferta(planElegido)}')
    && HOJA_ADMIN.includes('{textoClasesOferta(planElegido)}')
    && HOJA_ADMIN.includes('{textoDuracionOferta(planElegido)}')
    && HOJA_ADMIN.includes('{planElegido.nombrePlan}</strong>'),
'el resumen del paso 2 muestra el plan, el precio, las clases por mes y la duración');

// ── Rediseño mobile first de la hoja "Ofrecer promo" ────────────────────────
// (1) El paso 2 reemplaza a la lista: el resumen y la lista son ramas opuestas
//     del MISMO ternario, así que nunca se pintan juntos.
const idxResumen = HOJA_ADMIN.indexOf('data-testid="oferta-ofrecer-confirmacion"');
const idxLista = HOJA_ADMIN.indexOf('data-testid="oferta-promo-lista"');
ok(idxResumen > 0 && idxLista > idxResumen
    && HOJA_ADMIN.slice(idxResumen, idxLista).includes(') : ('),
'el paso 2 NO renderiza la lista: el resumen y la lista son ramas opuestas del mismo ternario');
// (2) y (3) Los botones del paso 2 viven en un pie sticky al fondo de la hoja,
//     FUERA del contenedor que hace scroll, con la safe-area del celular.
const idxPie = HOJA_ADMIN.indexOf('data-testid="oferta-ofrecer-pie"');
const piePaso2 = idxPie >= 0
    ? HOJA_ADMIN.slice(idxPie, HOJA_ADMIN.indexOf('</ModalBase>')) : '';
ok(piePaso2.includes('Elegir otro') && piePaso2.includes('onClick={volver}'),
    'existe el botón "Elegir otro", que vuelve al paso 1');
ok(piePaso2.includes('sticky bottom-0')
    && piePaso2.includes('pb-[max(1rem,env(safe-area-inset-bottom))]')
    && piePaso2.includes('data-testid="oferta-ofrecer-confirmar-si"')
    && piePaso2.includes('data-testid="oferta-ofrecer-elegir-otro"'),
'los botones del paso 2 están en un contenedor sticky al pie, con la safe-area del celular');
ok(idxPie > HOJA_ADMIN.indexOf('overflow-y-auto'),
    'el pie con los botones queda fuera del área que hace scroll: siempre visible');
ok(HOJA_ADMIN.includes("? 'Ofreciendo…'") && HOJA_ADMIN.includes('disabled={ofrecer.isPending}'),
    'mientras se envía se lee "Ofreciendo…" y los botones quedan deshabilitados');
ok(HOJA_ADMIN.includes('max-w-lg') && HOJA_ADMIN.includes('data-testid="oferta-ofrecer-error"')
    && HOJA_ADMIN.includes('data-testid="oferta-promo-vacia"')
    && HOJA_ADMIN.includes('planesQ.refetch()')
    && HOJA_ADMIN.includes('data-testid="oferta-ofrecer-cerrar"'),
'se conservan el ancho máximo de escritorio, el error, el vacío, el reintentar y el cerrar');
ok(HOJA_ADMIN.includes('mensajeError(err,') && HOJA_ADMIN.includes('data-testid="oferta-ofrecer-error"'),
    'si el backend rechaza (deuda abierta, oferta duplicada) se lee SU mensaje');
ok(HOJA_ADMIN.includes('alumno_id: alumnoId,') && HOJA_ADMIN.includes('plan_id: planElegido.planId,'),
    'el POST manda exactamente {alumno_id, plan_id}, como pide la Parte A');
ok(HOJA_ADMIN.includes('p.planId !== null && p.planId !== undefined'),
    'el filtro del catálogo acepta los planes promo pelados (su id es el plan_id)');

// ── 7. Anular sólo las pendientes, con confirmación ─────────────────────────
console.log('7. Anular: sólo pendientes y con confirmación');
ok(SECCION.includes('const pendiente = ofertaPendiente(o);'),
    'la sección decide por el estado normalizado de la oferta');
ok(/\{pendiente && \(confirmandoEsta \? \(/.test(SECCION)
    && /\{pendiente \? \(confirmandoEsta \? \(/.test(SECCION),
'en el celular y en la tabla el botón Anular vive DENTRO de la condición de pendiente');
ok(SECCION.includes('{TEXTO_CONFIRMAR_ANULACION}'),
    'antes de anular se avisa "Se quitará el aviso al alumno"');
ok(SECCION.includes('data-testid="oferta-anular"')
    && SECCION.includes('data-testid="oferta-anular-si"')
    && SECCION.includes('data-testid="oferta-anular-no"'),
'Anular tiene su confirmación y su cancelar con testids');
ok(SECCION.includes('useAnularOferta()')
    && QUERIES.includes('/api/v1/ofertas-plan/${ofertaId}/anular'),
'llama al endpoint de anular de la Parte A');
ok(/api\.post\(\s*`\/api\/v1\/ofertas-plan\/\$\{ofertaId\}\/anular`,?\s*\)/.test(QUERIES),
    'anular es un POST SIN cuerpo (la Parte A no espera body)');
ok(SECCION.includes('data-testid="oferta-estado"')
    && SECCION.includes('{etiquetaEstadoOferta(o.estado)}'),
'el estado se pinta con su etiqueta (Pendiente / Pagada / Anulada)');
ok(SECCION.includes('{textoPrecioOferta(o)}') && SECCION.includes('{textoFechaOferta(o)}'),
'la lista muestra precio y fecha de cada oferta');
ok(SECCION.includes('md:hidden') && SECCION.includes('hidden md:block')
    && SECCION.includes('<table className="w-full">') && !SECCION.includes('overflow-x-auto'),
'celular en tarjetas (md:hidden) y escritorio en tabla sin scroll lateral');
// Estado vacío: el texto de promociones y el botón "Ofrecer promo" siempre visible.
ok(SECCION.includes('Este alumno no tiene promociones'),
    'sin ofertas se lee "Este alumno no tiene promociones"');
ok(!SECCION.includes('Este alumno no tiene ofertas'),
    'ya no queda el texto viejo "Este alumno no tiene ofertas"');
ok(SECCION.indexOf('data-testid="oferta-ofrecer"') < SECCION.indexOf('ofertas-alumno-vacia'),
    'el boton "Ofrecer promo" esta visible aunque no haya promociones');
// Tarjeta compacta del celular: plan y precio arriba, estado y fecha en una
// linea, y el boton Anular al pie. Sin tabla ni scroll lateral.
const inicioMovil = SECCION.indexOf('<ul className="mt-4 space-y-3 md:hidden">');
const finMovil = SECCION.indexOf('</ul>', inicioMovil);
const tarjetaMovil = inicioMovil >= 0 && finMovil > inicioMovil
    ? SECCION.slice(inicioMovil, finMovil) : '';
ok(tarjetaMovil.length > 0, 'la lista del celular son tarjetas apiladas (ul md:hidden)');
ok(tarjetaMovil.indexOf('{textoPrecioOferta(o)}') > 0
    && tarjetaMovil.indexOf('{textoPrecioOferta(o)}') < tarjetaMovil.indexOf('{etiquetaEstadoOferta(o.estado)}'),
'la tarjeta del celular pone el precio arriba, junto al plan');
ok(tarjetaMovil.includes('{etiquetaEstadoOferta(o.estado)}')
    && tarjetaMovil.includes('{textoFechaOferta(o)}')
    && Math.abs(tarjetaMovil.indexOf('{etiquetaEstadoOferta(o.estado)}')
        - tarjetaMovil.indexOf('{textoFechaOferta(o)}')) < 400,
'estado y fecha van juntos en una linea de la tarjeta');
ok(tarjetaMovil.indexOf('data-testid="oferta-anular"') > tarjetaMovil.indexOf('{textoFechaOferta(o)}'),
'el boton Anular va al pie de la tarjeta');
ok(!tarjetaMovil.includes('<table') && !tarjetaMovil.includes('overflow-x-auto'),
'la tarjeta del celular no es una tabla ni scrollea de lado');
ok(!SECCION.includes('const Campo ='),
    'la tarjeta del celular ya no usa los campos etiquetados Precio/Fecha');

// ── 8. "Tarjeta" en el selector de medios de Cargar plan ────────────────────
console.log('8. Modal "Cargar plan": Tarjeta como medio de pago');
ok(FICHA.includes('<option value="tarjeta">Tarjeta</option>'),
    'el selector ofrece "Tarjeta"');
ok(FICHA.includes('<option value="transferencia">Transferencia</option>')
    && FICHA.includes('<option value="efectivo">Efectivo</option>')
    && FICHA.includes('<option value="otro">Otro</option>')
    && FICHA.includes('<option value="paga_despues">Paga después</option>'),
'los otros cuatro medios siguen ahí (Transferencia, Efectivo, Otro, Paga después)');
ok(FICHA.indexOf('<option value="tarjeta">') > FICHA.indexOf('<option value="transferencia">')
    && FICHA.indexOf('<option value="tarjeta">') < FICHA.indexOf('<option value="efectivo">'),
'va junto a Transferencia (antes de Efectivo)');
ok(FICHA.includes("tarjeta: 'Tarjeta'"),
    'el resumen de la confirmación muestra "Tarjeta", no la clave cruda');

// ── 9. Hooks, claves e invalidación ─────────────────────────────────────────
console.log('9. queries.js: claves de caché e invalidación');
ok(QUERIES.includes("planesPromo: ['ofertas-plan', 'planes-promo']"), 'clave del catálogo promo');
ok(QUERIES.includes("ofertasAlumno: (alumnoId) => ['ofertas-plan', 'alumno', alumnoId]"),
    'clave de las ofertas de un alumno (lleva el id)');
ok(QUERIES.includes("misOfertas: ['ofertas-plan', 'mias']"), 'clave de las ofertas del propio alumno');
for (const hook of ['usePlanesPromo', 'useOfertasAlumno', 'useMisOfertas', 'useOfrecerPromo', 'useAnularOferta']) {
    ok(QUERIES.includes(`export function ${hook}(`), `existe el hook ${hook}`);
}
ok(QUERIES.includes("qc.invalidateQueries({ queryKey: ['ofertas-plan'] });"),
    'ofrecer y anular invalidan la familia de ofertas (ficha + lista)');
ok(QUERIES.includes("qc.invalidateQueries({ queryKey: ['usuarios'] });")
    && QUERIES.includes("qc.invalidateQueries({ queryKey: ['historial-alumno'] });"),
'además se refresca la ficha del alumno (padrón y panel)');
ok(QUERIES.includes('params: { alumno_id: alumnoId },'),
    'la lista del admin manda alumno_id como pide la Parte A');
ok(QUERIES.includes("api.get('/api/v1/ofertas-plan/mias')"),
    'el alumno pide SUS ofertas (el backend saca el id del token)');
ok(DESTINOS.includes("oferta_plan: 'Oferta de plan'"),
    'la tabla de Notificaciones Enviadas tiene la etiqueta del nuevo tipo');

// ── 10. Presentación: sin emojis, sin voseo, contrato de testids ─────────────
console.log('10. Sin emojis, sin voseo y con los testids acordados');
// Un emoji se detecta por su punto de código base: el selector de variación
// (U+FE0F) no se mete en la clase porque no es un carácter emoji por sí solo.
const EMOJI = /[\u{1F000}-\u{1FAFF}\u{2600}-\u{27BF}\u{2B00}-\u{2BFF}]/u;
const VOSEO = /(tenés|podés|querés|sabés|elegí|tocá|pagá|andá|mirá|dejá|usá|ingresá|seleccioná|esperá|recordá|revisá)/i;
for (const [nombre, fuente] of [
    ['utils/ofertasPlan.js', leer('../src/utils/ofertasPlan.js')],
    ['alumno/HojaOfertaPlan.jsx', HOJA],
    ['admin/HojaOfrecerPromo.jsx', HOJA_ADMIN],
    ['admin/OfertasAlumnoSeccion.jsx', SECCION],
]) {
    ok(!EMOJI.test(fuente), `${nombre}: sin emojis`);
    ok(!VOSEO.test(fuente), `${nombre}: sin voseo`);
}
const JUNTOS = CAMPANA + HOJA + SECCION + HOJA_ADMIN + FICHA;
for (const testid of [
    'oferta-aviso', 'oferta-hoja', 'oferta-pagar', 'oferta-ofrecer', 'oferta-anular',
    'oferta-estado',
]) {
    ok(JUNTOS.includes(testid), `está el testid "${testid}"`);
}
ok(PAQUETE.includes('"test:ofertas-plan": "node scripts/test-ofertas-plan.mjs"'),
    'el script quedó en package.json como test:ofertas-plan');

if (fallos > 0) {
    console.log(`\n${fallos} chequeo(s) fallido(s)`);
    process.exit(1);
}
console.log('\nTodos los chequeos pasaron.');



