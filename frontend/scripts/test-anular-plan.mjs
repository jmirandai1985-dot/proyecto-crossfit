// Test aislado de "Anular plan" (ficha del alumno) y de "Fecha de inicio" en
// el modal Editar.
//   Ejecutar:  node scripts/test-anular-plan.mjs
//
// Cubre las reglas PURAS de `src/utils/anularPlan.js`, la clasificación de
// `anulada` en `utils/fichaAlumno.js` / `utils/descuentoConvenio.js` y el
// contrato de fuente de los componentes (el repo no usa React Testing Library:
// el comportamiento de UI se fija por helpers puros + contrato de fuente):
//   * el modal exige motivo; "Otro" exige texto;
//   * el aviso de reservas futuras aparece SOLO con N > 0;
//   * el botón "Anular plan" está oculto en anuladas y deshabilitado con cobro
//     automático (mismo tooltip que Editar);
//   * la tarjeta anulada muestra motivo, quién/cuándo y el pago que se mantiene;
//   * Editar tiene "Fecha de inicio" y valida inicio <= vencimiento.
import { readFileSync } from 'node:fs';
import {
    MOTIVOS_ANULACION, cuerpoAnulacion, etiquetaMotivoAnulacion,
    mensajeValidacionAnulacion, montoPagoQueSeMantiene, textoAnuladoPor,
    textoAvisoReservas, textoPagoSeMantiene,
} from '../src/utils/anularPlan.js';
import {
    esSuscripcionAnulada, estadoPlanFicha, etiquetaEstadoPlanFicha,
    planCerradoFicha,
} from '../src/utils/fichaAlumno.js';
import {
    suscripcionesFuturas, suscripcionesVigentes, tuvoSuscripcionReal,
} from '../src/utils/descuentoConvenio.js';

let fallos = 0;
const eq = (obtenido, esperado, msg) => {
    if (JSON.stringify(obtenido) === JSON.stringify(esperado)) {
        console.log('  PASS  ' + msg);
    } else {
        fallos++;
        console.log(`  FAIL  ${msg}  (esperado: ${JSON.stringify(esperado)} · obtenido: ${JSON.stringify(obtenido)})`);
    }
};
const ok = (cond, msg) => eq(Boolean(cond), true, msg);
const leer = (rel) => readFileSync(new URL(rel, import.meta.url), 'utf8');

// ── 1. Motivos y validación inline ───────────────────────────────────────────
console.log('== 1. Motivo obligatorio y "Otro" exige texto ==');
eq(MOTIVOS_ANULACION.map((m) => m.valor).join(','),
    'plan_equivocado,alumno_equivocado,fecha_equivocada,otro',
    'los 4 motivos de la lista fija, en orden');
eq(MOTIVOS_ANULACION.map((m) => m.etiqueta).join(' | '),
    'Plan equivocado | Alumno equivocado | Fecha equivocada | Otro',
    'etiquetas de los 4 botones');
eq(mensajeValidacionAnulacion('', ''), 'Elige un motivo primero.',
    'sin motivo pide elegir uno');
eq(mensajeValidacionAnulacion('porque_si', 'texto'), 'Elige un motivo primero.',
    'motivo fuera de la lista: pide elegir uno');
eq(mensajeValidacionAnulacion('plan_equivocado', ''), '',
    'motivo fijo: no pide texto');
eq(mensajeValidacionAnulacion('otro', '   '), 'Escribe el motivo.',
    '"Otro" sin texto: pide escribirlo');
eq(mensajeValidacionAnulacion('otro', 'se eligió mal'), '',
    '"Otro" con texto: válido');
eq(cuerpoAnulacion('plan_equivocado', 'esto se ignora'), { motivo: 'plan_equivocado' },
    'con motivo fijo el texto libre NO se manda');
eq(cuerpoAnulacion('otro', '  se eligió mal  '),
    { motivo: 'otro', motivo_texto: 'se eligió mal' },
    'con "Otro" se manda el texto recortado');

// ── 2. Aviso de reservas futuras: solo con N > 0 ────────────────────────────
console.log('\n== 2. Aviso naranja de reservas futuras ==');
eq(textoAvisoReservas(0), '', 'sin reservas futuras no hay aviso');
eq(textoAvisoReservas(null), '', 'null no inventa aviso');
eq(textoAvisoReservas(1),
    'Este plan tiene 1 reserva futura. Se cancelarán al anular.',
    'una reserva: aviso en singular');
eq(textoAvisoReservas(4),
    'Este plan tiene 4 reservas futuras. Se cancelarán al anular.',
    'varias reservas: aviso en plural');

// ── 3. Textos de la tarjeta anulada ─────────────────────────────────────────
console.log('\n== 3. Tarjeta de una suscripción anulada ==');
eq(etiquetaMotivoAnulacion('plan_equivocado'), 'Plan equivocado', 'motivo fijo legible');
eq(etiquetaMotivoAnulacion('fecha_equivocada'), 'Fecha equivocada', 'otro motivo fijo');
eq(etiquetaMotivoAnulacion('otro', 'se cargó dos veces'),
    'se cargó dos veces', 'con "Otro" muestra el texto libre');
eq(etiquetaMotivoAnulacion('otro', ''), 'Otro', 'con "Otro" sin texto cae a "Otro"');
eq(etiquetaMotivoAnulacion('otro', '  se cargó dos veces  '),
    'se cargó dos veces', 'el texto libre va recortado');
eq(etiquetaMotivoAnulacion(null), '', 'sin motivo no inventa texto');
eq(textoAnuladoPor('Admin Uno', '28-12-2026'),
    'Anulado por Admin Uno el 28-12-2026', 'quién anuló y cuándo');
eq(textoAnuladoPor(null, '28-12-2026'), 'Anulado el 28-12-2026',
    'sin nombre: solo la fecha');
eq(textoAnuladoPor('Admin Uno', ''), '', 'sin fecha no pinta la línea');
eq(montoPagoQueSeMantiene({ precio_pagado_clp: 30000 }, { precio_clp: 44000 }), 30000,
    'usa el precio pagado guardado en la suscripción');
eq(montoPagoQueSeMantiene({ precio_pagado_clp: null }, { precio_clp: 44000 }), 44000,
    'si falta el pagado usa el precio del plan');
eq(montoPagoQueSeMantiene({ precio_pagado_clp: 0 }, { precio_clp: 44000 }), null,
    'cortesía ($0) no muestra "pago"');
eq(montoPagoQueSeMantiene({}, null), null, 'sin monto ni plan -> null');
eq(textoPagoSeMantiene(30000), 'El pago de $30.000 se mantiene',
    'texto del pago que se mantiene');
eq(textoPagoSeMantiene(null), '', 'sin monto no pinta la línea');

// ── 4. "Anulada" no cuenta como plan vigente ni futuro ──────────────────────
console.log('\n== 4. anulada no da acceso ni es plan futuro ==');
const HOY = '2026-06-11';
eq(estadoPlanFicha({ estado: 'anulada' }, HOY), 'anulada',
    'estadoPlanFicha clasifica anulada');
eq(etiquetaEstadoPlanFicha('anulada').texto, 'Anulado', 'chip "Anulado"');
eq(planCerradoFicha({ estado: 'anulada', fecha_inicio: '2026-07-01T12:00:00Z' }, HOY),
    true, 'una anulada siempre está cerrada (no se edita)');
eq(esSuscripcionAnulada({ estado: 'anulada' }), true, 'detecta estado anulada');
eq(esSuscripcionAnulada({ estado: 'activo' }), false, 'activo no es anulada');
eq(esSuscripcionAnulada({ estado: 'activo', anulada_en: '2026-06-01T12:00:00Z' }),
    true, 'anulada_en también la marca como anulada');
eq(tuvoSuscripcionReal([{ estado: 'anulada' }]), false,
    'una anulada no es un plan real');
eq(suscripcionesFuturas([{
    estado: 'anulada', fecha_inicio: '2026-07-01T12:00:00Z',
    fecha_expiracion: '2026-07-30T12:00:00Z',
}], '2026-06-11').length, 0, 'una anulada no es "suscripción futura"');
eq(suscripcionesVigentes([{
    estado: 'anulada', fecha_inicio: '2026-06-01T12:00:00Z',
    fecha_expiracion: '2026-07-01T12:00:00Z',
}], '2026-06-11').length, 0, 'una anulada no da acceso hoy');

// ── 5. Contrato de fuente: modal, ficha, Editar y hooks ─────────────────────
console.log('\n== 5. Contrato de fuente (modal, ficha, Editar, hooks) ==');
const modalSrc = leer('../src/components/AnularSuscripcionModal.jsx');
const fichaSrc = leer('../src/components/FichaAlumnoTabs.jsx');
const editarSrc = leer('../src/components/EditarSuscripcionModal.jsx');
const queriesSrc = leer('../src/hooks/queries.js');

// Modal "Anular plan"
ok(modalSrc.includes('<ModalBase'), 'el modal usa ModalBase compartido');
ok(modalSrc.includes('useAnulacionPrevia(suscripcion?.id, true)'),
    'pide la previa (reservas futuras) al abrir');
ok(modalSrc.includes('useAnularSuscripcion()'), 'usa el hook de anular');
ok(modalSrc.includes('{avisoReservas && (')
    && modalSrc.includes('data-testid="anular-aviso-reservas"'),
    'el aviso de reservas futuras solo se pinta con N > 0');
ok(modalSrc.includes('El pago y el ingreso no se modifican.')
    && modalSrc.includes('data-testid="anular-aviso-pago"'),
    'recuadro verde: el pago y el ingreso no se modifican');
ok(modalSrc.includes('grid grid-cols-2 gap-2')
    && modalSrc.includes('MOTIVOS_ANULACION.map((opcion) => {'),
    'motivo: 4 botones en grilla de 2 columnas (lista fija)');
ok(modalSrc.includes('{motivo === MOTIVO_OTRO && (')
    && modalSrc.includes('data-testid="anular-motivo-texto"'),
    'el campo de texto aparece SOLO con "Otro"');
ok(modalSrc.includes('role="status"') && modalSrc.includes('aria-live="polite"')
    && modalSrc.includes('data-testid="anular-validacion"'),
    'validación inline con aria-live');
ok(modalSrc.includes('mensajeValidacionAnulacion(motivo, motivoTexto)'),
    'la validación sale del helper puro (motivo y "Otro" con texto)');
ok(modalSrc.includes('bg-red-600') && modalSrc.includes('data-testid="anular-confirmar"')
    && modalSrc.includes("'Anulando...'"),
    'botón rojo "Anular plan" y estado guardando');
ok(modalSrc.includes('data-testid="anular-cancelar"') && modalSrc.includes('Cancelar'),
    'botón secundario "Cancelar"');
ok(modalSrc.includes('disabled={anular.isPending}'),
    'mientras guarda, los controles quedan deshabilitados');
ok(modalSrc.includes("typeof detalle === 'string'"),
    'muestra tal cual el error del servidor');
ok(modalSrc.includes('data-testid="anular-plan-nombre"')
    && modalSrc.includes('data-testid="anular-plan-fechas"'),
    'muestra el nombre del plan y las fechas');
ok(!modalSrc.includes('precio_pagado_clp') && !modalSrc.includes('pagos'),
    'el modal no manda nada de dinero');

// Ficha (pestaña Planes)
ok(fichaSrc.includes("import AnularSuscripcionModal from './AnularSuscripcionModal';"),
    'la ficha importa el modal de anular');
ok(fichaSrc.includes('<AnularSuscripcionModal')
    && fichaSrc.includes('onAnulado={onSuscripcionAnulada}'),
    'el modal se monta desde la ficha y refresca la lista');
ok(fichaSrc.includes('data-testid={`btn-anular-suscripcion-${s.id}`}')
    && fichaSrc.includes('Anular plan'),
    'botón "Anular plan" con testid por suscripción');
ok(fichaSrc.includes("{esAdmin && estadoS === 'activo' && !anulada && ("),
    'botón Anular: solo admin, solo estado activo y oculto si ya está anulada');
ok(fichaSrc.includes('{esAdmin && !planCerrado && ('),
    'el botón Editar conserva su condición (no en planes cerrados)');
ok(fichaSrc.includes('const anulada = esSuscripcionAnulada(s);')
    && fichaSrc.includes('line-through'),
    'la anulada se pinta en gris con el nombre tachado');
ok(fichaSrc.includes('data-testid={`plan-anulado-motivo-${s.id}`}')
    && fichaSrc.includes('Motivo: {motivoAnulado}'),
    'la tarjeta anulada muestra "Motivo: ..."');
ok(fichaSrc.includes('data-testid={`plan-anulado-por-${s.id}`}')
    && fichaSrc.includes('textoAnuladoPor('),
    'la tarjeta anulada muestra "Anulado por <nombre> el <fecha>"');
ok(fichaSrc.includes('data-testid={`plan-anulado-pago-${s.id}`}')
    && fichaSrc.includes('textoPagoSeMantiene('),
    'la tarjeta anulada muestra "el pago de $X se mantiene"');
ok(fichaSrc.includes('activasNoAnuladas = suscripcionesActivas.filter(')
    && fichaSrc.includes('!esSuscripcionAnulada(s)'),
    'las anuladas no cuentan en los planes vigentes de la ficha');
ok(fichaSrc.includes('disabled={cobroAutomatico}')
    && fichaSrc.includes('title={cobroAutomatico ? TEXTO_COBRO_AUTOMATICO : undefined}'),
    'con cobro automático el botón queda deshabilitado con el tooltip de Editar');

// Editar: "Fecha de inicio"
ok(editarSrc.includes('data-testid="editar-suscripcion-fecha-inicio"')
    && editarSrc.includes('Fecha de inicio'),
    'Editar tiene el campo "Fecha de inicio"');
ok(editarSrc.includes('payload.fecha_inicio = fechaInicio')
    && editarSrc.includes('fechaInicio !== fechaInicioActual'),
    'fecha_inicio viaja SOLO si cambió');
ok(editarSrc.includes('El pago no cambia al editar el plan.'),
    'texto de ayuda: el pago no cambia al editar el plan');
ok(editarSrc.includes('if (fecha && fechaInicio > fecha)')
    && editarSrc.includes('La fecha de inicio no puede ser posterior a la fecha de vencimiento.'),
    'valida inicio <= vencimiento antes de enviar');
ok(editarSrc.includes("campo: 'Inicio'"),
    'la confirmación muestra el antes/después de la fecha de inicio');

// Hooks
ok(queriesSrc.includes('export function useAnulacionPrevia(suscripcionId, habilitado = true)')
    && queriesSrc.includes('/anulacion-previa'),
    'hook useAnulacionPrevia consulta /anulacion-previa');
ok(queriesSrc.includes('export function useAnularSuscripcion()')
    && queriesSrc.includes('/anular`'),
    'hook useAnularSuscripcion llama a POST /anular');
ok(queriesSrc.includes('queryKey: claves.anulacionPrevia(suscripcionId),')
    && queriesSrc.includes('anulacionPrevia: (suscripcionId) =>'),
    'la previa tiene su clave en el objeto claves');
ok(queriesSrc.includes("qc.invalidateQueries({ queryKey: ['reservas'] });")
    && queriesSrc.includes("qc.invalidateQueries({ queryKey: ['suscripciones'] });"),
    'anular invalida reservas y suscripciones');

console.log('\n' + (fallos === 0 ? 'TODO OK' : `${fallos} FALLO(S)`));
process.exit(fallos === 0 ? 0 : 1);



