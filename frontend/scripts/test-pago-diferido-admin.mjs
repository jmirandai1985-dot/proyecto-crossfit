// Test aislado de "PAGOS DIFERIDOS" en el frontend del ADMIN (etapa 3).
//   Ejecutar:  node scripts/test-pago-diferido-admin.mjs
//
// Sin navegador ni framework:
//   1. `utils/calendarioPagoDiferido.js` (reglas puras): ventana hoy .. hoy + 90
//      días, fecha por defecto (hoy + 15), "en N días", meses navegables y las
//      semanas del mes (lunes→domingo).
//   2. `utils/pagoDiferidoAdmin.js` (reglas puras): textos de la tarjeta, plazo
//      de cada fila (vencido en rojo / faltan N días), qué filas llevan "Ver
//      comprobante" (sólo `en_revision`), orden (vencidas primero) y las URLs
//      del voucher autenticado.
//   3. El JSX se revisa por fuente (guardas de texto, como el resto de los tests
//      de pantalla): opción "Paga después" con calendario y fecha en el payload,
//      tarjeta en Dashboard y en el inicio móvil, lista tarjetas/tabla, modal con
//      blob autenticado y doble clic bloqueado, y los dos tipos de correo nuevos.
import { readFileSync } from 'node:fs';
import {
    DIAS_MAXIMOS_FECHA_PAGO,
    DIAS_POR_DEFECTO_FECHA_PAGO,
    LETRAS_DIA,
    desplazarMes,
    diferenciaDias,
    diasHastaFecha,
    esFechaPagoValida,
    etiquetaMes,
    fechaPagoMaxima,
    fechaPagoPorDefecto,
    mesDe,
    mesTieneFechasValidas,
    semanasDelMes,
    sumarDiasISO,
    textoFechaPago,
} from '../src/utils/calendarioPagoDiferido.js';
import {
    AVISO_REVISAR,
    TEXTO_EN_REVISION,
    TEXTO_RECHAZO,
    TEXTO_VER_COMPROBANTE,
    TITULO_TARJETA,
    datosComprobante,
    esSuscripcionDiferida,
    filaPagoDiferido,
    filasPagoDiferido,
    marcaPlanDiferido,
    nombreArchivoVoucher,
    ordenarDeudas,
    resumenTarjeta,
    textoAlumnos,
    textoPagosVencidos,
    textoVencenHoy,
    textoVencidos,
    urlVoucherDiferido,
} from '../src/utils/pagoDiferidoAdmin.js';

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
const ok = (valor, msg) => eq(!!valor, true, msg);
const coincide = (texto, regex, msg) => ok(regex.test(texto), msg);
const noCoincide = (texto, regex, msg) => ok(!regex.test(texto), msg);

const leer = (rel) => readFileSync(new URL(rel, import.meta.url), 'utf8').replace(/\r\n/g, '\n');

// Día de Chile fijo para todas las cuentas del test.
const HOY = '2026-12-23';

// ── 1. Calendario de la fecha de pago ────────────────────────────────────────
console.log('\n== 1. Calendario: ventana hoy .. hoy + 90 días ==');
eq(DIAS_POR_DEFECTO_FECHA_PAGO, 15, 'la fecha por defecto es hoy + 15 días');
eq(DIAS_MAXIMOS_FECHA_PAGO, 90, 'el máximo es hoy + 90 días');
eq(fechaPagoPorDefecto(HOY), '2027-01-07', 'por defecto: 23-12-2026 -> 07-01-2027');
eq(fechaPagoMaxima(HOY), '2027-03-23', 'máximo: 23-12-2026 -> 23-03-2027');
eq(sumarDiasISO('2026-12-31', 1), '2027-01-01', 'sumar días cruza el año');
eq(sumarDiasISO('', 3), null, 'una fecha vacía no inventa un día');
eq(diferenciaDias('2027-01-07', HOY), 15, 'diferencia en días');
eq(diasHastaFecha('2026-12-25', HOY), 2, 'días que faltan');
eq(diasHastaFecha('2026-12-20', HOY), -3, 'días negativos si ya pasó');
ok(esFechaPagoValida(HOY, HOY), 'hoy es una fecha válida');
ok(esFechaPagoValida('2027-03-23', HOY), 'hoy + 90 días es válido');
ok(!esFechaPagoValida('2027-03-24', HOY), 'hoy + 91 días NO es válido');
ok(!esFechaPagoValida('2026-12-22', HOY), 'ayer NO es válido');
ok(!esFechaPagoValida('', HOY), 'vacío NO es válido');
ok(!esFechaPagoValida('21-12-2026', HOY), 'un formato que no es YYYY-MM-DD NO es válido');

console.log('\n== 1b. Textos del calendario ==');
eq(textoFechaPago('2027-01-07', HOY), 'jueves 7 de enero de 2027, en 15 días',
    'texto de la fecha elegida con los días que faltan');
eq(textoFechaPago(HOY, HOY), 'miércoles 23 de diciembre de 2026, es hoy',
    'para hoy dice "es hoy"');
eq(textoFechaPago('2026-12-24', HOY), 'jueves 24 de diciembre de 2026, en 1 día',
    'un solo día en singular');
eq(textoFechaPago('2026-12-20', HOY), 'domingo 20 de diciembre de 2026, ya pasó',
    'una fecha pasada lo dice');
eq(textoFechaPago('', HOY), '', 'sin fecha no hay texto');
eq(etiquetaMes(2027, 1), 'enero 2027', 'etiqueta del mes');
eq(LETRAS_DIA.join(''), 'LMXJVSD', 'la semana empieza el lunes');

console.log('\n== 1c. Navegación de meses y semanas ==');
eq(mesDe('2027-01-07'), { anio: 2027, mes: 1 }, 'mes de una fecha');
eq(desplazarMes({ anio: 2026, mes: 12 }, 1), { anio: 2027, mes: 1 }, 'avanzar de año');
eq(desplazarMes({ anio: 2027, mes: 1 }, -1), { anio: 2026, mes: 12 }, 'retroceder de año');
ok(mesTieneFechasValidas({ anio: 2026, mes: 12 }, HOY), 'diciembre 2026 es navegable');
ok(mesTieneFechasValidas({ anio: 2027, mes: 3 }, HOY), 'marzo 2027 es navegable');
ok(!mesTieneFechasValidas({ anio: 2027, mes: 4 }, HOY), 'abril 2027 NO es navegable');
ok(!mesTieneFechasValidas({ anio: 2026, mes: 11 }, HOY), 'noviembre 2026 NO es navegable');
const semanas = semanasDelMes({ anio: 2027, mes: 1 }, { hoyISO: HOY, seleccionada: '2027-01-07' });
eq(semanas.length, 5, 'enero 2027 tiene 5 semanas de lunes a domingo');
eq(semanas[0].map((c) => (c ? c.dia : null)), [null, null, null, null, 1, 2, 3],
    'el 1 de enero de 2027 cae viernes (4 huecos de lunes a jueves)');
const celdas = semanas.flat().filter(Boolean);
eq(celdas.length, 31, 'están los 31 días del mes');
eq(celdas.find((c) => c.iso === '2027-01-07').esElegida, true, 'la fecha elegida queda marcada');
eq(celdas.find((c) => c.iso === '2027-01-07').habilitada, true, 'la fecha elegida está habilitada');
eq(semanasDelMes({ anio: 2026, mes: 12 }, { hoyISO: HOY }).flat().filter(Boolean)
    .find((c) => c.iso === '2026-12-22').habilitada, false, 'un día pasado sale deshabilitado');
eq(semanasDelMes({ anio: 2026, mes: 12 }, { hoyISO: HOY }).flat().filter(Boolean)
    .find((c) => c.iso === '2026-12-23').esHoy, true, 'el día de hoy queda marcado');

// ── 2. Presentación de la lista del admin ────────────────────────────────────
// Fixture: lo que devuelve `GET /pagos-diferidos` (una fila por deuda abierta).
// `suscripcion_id` es el campo (solo lectura) con el que la ficha del alumno
// marca la suscripción a la que pertenece la deuda.
const DEUDA = (extra = {}) => ({
    id: 7,
    alumno_id: 3,
    suscripcion_id: 3,
    alumno_nombre: 'Camila Rojas',
    plan_nombre: 'Plan Full',
    monto_clp: 55000,
    fecha_pago: '2027-01-07',
    estado: 'pendiente',
    estado_fecha: 'antes',
    dias_vencido: 0,
    tiene_comprobante: false,
    ...extra,
});

console.log('\n== 2. Filas de la lista ==');
const filaAntes = filaPagoDiferido(DEUDA(), HOY);
eq(filaAntes.alumno, 'Camila Rojas', 'nombre del alumno');
eq(filaAntes.plan, 'Plan Full', 'nombre del plan');
eq(filaAntes.monto, '$55.000', 'monto en CLP');
eq(filaAntes.fecha, 'Paga el 7 de enero de 2027', 'fecha acordada');
eq(filaAntes.plazo, 'Faltan 15 días', 'días que faltan');
eq(filaAntes.tono, 'normal', 'a tiempo: tono normal (gris)');
eq(filaAntes.verComprobante, false, 'sin comprobante en revisión NO hay botón');
eq(filaAntes.enRevision, false, 'no está en revisión');

const filaVencida = filaPagoDiferido(DEUDA({
    estado_fecha: 'vencido', dias_vencido: 4, fecha_pago: '2026-12-19',
}), HOY);
eq(filaVencida.plazo, 'Vencido hace 4 días', 'vencida: cuántos días');
eq(filaVencida.tono, 'vencida', 'vencida: tono rojo');
eq(filaPagoDiferido(DEUDA({
    estado_fecha: 'vencido', dias_vencido: 1, fecha_pago: '2026-12-22',
}), HOY).plazo, 'Vencido hace 1 día', 'vencida en singular');
eq(filaPagoDiferido(DEUDA({ estado_fecha: 'hoy', fecha_pago: HOY }), HOY).plazo,
    'Vence hoy', 'el día acordado dice "Vence hoy"');
eq(filaPagoDiferido(DEUDA({ fecha_pago: '2026-12-24' }), HOY).plazo,
    'Falta 1 día', '"Falta 1 día" en singular');

const filaRevision = filaPagoDiferido(DEUDA({
    estado: 'en_revision', tiene_comprobante: true,
}), HOY);
eq(filaRevision.etiquetaRevision, TEXTO_EN_REVISION, 'en revisión: "Comprobante por revisar"');
eq(TEXTO_EN_REVISION, 'Comprobante por revisar', 'texto exacto del chip');
eq(filaRevision.verComprobante, true, 'en revisión + comprobante: botón "Ver comprobante"');
eq(filaRevision.enRevision, true, 'en revisión');
eq(TEXTO_VER_COMPROBANTE, 'Ver comprobante', 'texto exacto del botón');
eq(filaPagoDiferido(DEUDA({ estado: 'en_revision', tiene_comprobante: false }), HOY)
    .verComprobante, false, 'en revisión sin archivo: no ofrece un botón que daría 404');
eq(filaPagoDiferido(DEUDA({}), HOY).etiquetaRevision, '',
    'las demás filas no muestran el chip');

console.log('\n== 2b. Orden: vencidas primero ==');
const orden = filasPagoDiferido([
    DEUDA({ id: 1, alumno_nombre: 'Zoe', fecha_pago: '2027-01-20', estado_fecha: 'antes' }),
    DEUDA({
        id: 2, alumno_nombre: 'Ana', fecha_pago: '2026-12-10',
        estado_fecha: 'vencido', dias_vencido: 13,
    }),
    DEUDA({ id: 3, alumno_nombre: 'Luis', fecha_pago: '2027-01-02', estado_fecha: 'antes' }),
    DEUDA({
        id: 4, alumno_nombre: 'Bea', fecha_pago: '2026-12-01',
        estado_fecha: 'vencido', dias_vencido: 22,
    }),
], HOY).map((f) => f.id);
eq(orden, [4, 2, 3, 1], 'vencidas (la más antigua primero) y después por fecha asc');
const empate = ordenarDeudas([
    DEUDA({ id: 5, alumno_nombre: 'Zoe' }), DEUDA({ id: 6, alumno_nombre: 'Ana' }),
]).map((d) => d.id);
eq(empate, [6, 5], 'a igual fecha, por nombre del alumno');
eq(ordenarDeudas(null), [], 'una lista que no llegó no rompe el orden');

console.log('\n== 2c. Tarjeta "Pagos diferidos" ==');
eq(TITULO_TARJETA, 'Pagos diferidos', 'título de la tarjeta');
eq(resumenTarjeta({ cantidad: 0, total_clp: 0, vencidos: 0 }).visible, false,
    'sin deudas la tarjeta NO se dibuja');
eq(resumenTarjeta(undefined).visible, false, 'sin datos (todavía cargando) tampoco');
const llena = resumenTarjeta({ cantidad: 3, total_clp: 165000, vencidos: 1 });
eq(llena.visible, true, 'con deudas la tarjeta se dibuja');
eq(llena.total, '$165.000', 'total adeudado en CLP');
eq(llena.alumnos, '3 alumnos', '"N alumnos"');
eq(llena.textoVencidos, '1 vencido', '"N vencidos" en singular');
eq(resumenTarjeta({ cantidad: 2, total_clp: 1000, vencidos: 2 }).textoVencidos,
    '2 vencidos', '"N vencidos" en plural');
eq(resumenTarjeta({ cantidad: 1, total_clp: 1000, vencidos: 0 }).textoVencidos, '',
    'sin vencidos no hay texto rojo');
eq(textoAlumnos(1), '1 alumno', 'un solo alumno en singular');
eq(textoVencidos(0), '', 'cero vencidos = sin texto');

// ── "vence hoy" (el resumen del backend ahora trae `vence_hoy`) ───────────────
// La tarjeta usa `textoVencidos` ("1 vencido"), pero la fila de "Requiere
// atención" habla de "pagos diferidos": vence hoy (aviso) y vencidos (rojo).
console.log('\n== 2c-bis. Vencen hoy: textos y fila de "Requiere atención" ==');
eq(textoVencenHoy(1), '1 pago diferido vence hoy', '"vence hoy" en singular');
eq(textoVencenHoy(3), '3 pagos diferidos vencen hoy', '"vence hoy" en plural');
eq(textoVencenHoy(0), '', 'cero: sin texto de aviso');
eq(textoPagosVencidos(1), '1 pago diferido vencido', '"vencido" en singular');
eq(textoPagosVencidos(4), '4 pagos diferidos vencidos', '"vencido" en plural');
eq(textoPagosVencidos(0), '', 'cero: sin texto rojo');
const conHoy = resumenTarjeta({ cantidad: 2, total_clp: 120000, vencidos: 0, vence_hoy: 2 });
eq(conHoy.venceHoy, 2, 'resumen con vence_hoy: se lee el campo del backend');
eq(conHoy.textoVenceHoy, '2 pagos diferidos vencen hoy', 'texto de aviso');
eq(conHoy.textoPagosVencidos, '', 'sin vencidos no hay texto rojo');
eq(conHoy.requiereAtencion, true, 'con vence_hoy la fila de atención aparece');
eq(conHoy.visible, true, 'la tarjeta sigue visible (cantidad > 0)');
const ambos = resumenTarjeta({ cantidad: 3, total_clp: 90000, vencidos: 1, vence_hoy: 2 });
eq(ambos.textoVenceHoy, '2 pagos diferidos vencen hoy', 'ambos: aviso');
eq(ambos.textoPagosVencidos, '1 pago diferido vencido', 'ambos: rojo en singular');
eq(ambos.requiereAtencion, true, 'ambos: la fila aparece una vez');
const sinHoy = resumenTarjeta({ cantidad: 1, total_clp: 50000, vencidos: 1 });
eq(sinHoy.venceHoy, 0, 'sin el campo vence_hoy (backend viejo) no rompe');
eq(sinHoy.textoVenceHoy, '', 'sin vence_hoy no hay texto de aviso');
eq(sinHoy.requiereAtencion, true, 'con vencidos alcanza para la fila');
eq(resumenTarjeta({ cantidad: 1, total_clp: 1000, vencidos: 0, vence_hoy: 0 }).requiereAtencion,
    false, 'sin vencidos ni vence_hoy la fila no sale');

console.log('\n== 2d. Modal y voucher ==');
eq(datosComprobante(DEUDA()), {
    alumno: 'Camila Rojas',
    plan: 'Plan Full',
    monto: '$55.000',
    fechaPago: '7 de enero de 2027',
}, 'datos del modal (alumno, plan, monto y fecha)');
eq(AVISO_REVISAR,
    'Revisa que el monto y la fecha coincidan con tu cuenta antes de aprobar.',
    'aviso antes de aprobar');
coincide(TEXTO_RECHAZO, /motivo/, 'el rechazo explica que el alumno verá el motivo');
eq(urlVoucherDiferido(7), '/api/v1/pagos-diferidos/7/voucher?inline=1',
    'el voucher se pide al endpoint autenticado');
eq(urlVoucherDiferido(7, false), '/api/v1/pagos-diferidos/7/voucher', 'URL de descarga');
eq(urlVoucherDiferido(null), '', 'sin id no hay URL');
eq(nombreArchivoVoucher(7), 'comprobante_diferido_7', 'nombre de archivo de respaldo');

console.log('\n== 2e. Marca del plan diferido en SU suscripción (ficha del alumno) ==');
// Sin deuda no hay marca.
eq(marcaPlanDiferido(null, HOY), null, 'sin deuda no hay marca');
eq(marcaPlanDiferido(undefined, HOY), null, 'sin deuda (undefined) tampoco');
// Deuda sin suscripción vinculada: no se marca nada extra (sigue sólo la franja).
eq(marcaPlanDiferido(DEUDA({ suscripcion_id: null }), HOY), null,
    'deuda sin suscripcion_id: no marca nada');
eq(marcaPlanDiferido(DEUDA({ suscripcion_id: undefined }), HOY), null,
    'deuda con suscripcion_id vacío: no marca nada');

const marca = marcaPlanDiferido(DEUDA(), HOY);
eq(marca.suscripcionId, 3, 'la marca apunta a la suscripción de la deuda');
eq(marca.id, 7, 'conserva el id de la deuda');
eq(marca.chip, 'Plan diferido', 'chip de la pestaña Planes');
eq(marca.resumen, 'Plan diferido: paga el 7 de enero de 2027, $55.000',
    'Resumen: "Plan diferido: paga el <fecha>, <monto>"');
eq(marca.estado, 'Pago pendiente, paga el 7 de enero de 2027, $55.000',
    'detalle: "Pago pendiente, paga el <fecha>, <monto>"');
eq(marca.plazo, 'Faltan 15 días', 'el plazo es el mismo de la franja');
eq(marca.vencida, false, 'a tiempo: no está vencida');
eq(marca.tono, 'normal', 'a tiempo: tono normal');
eq(marca.enRevision, false, 'sin comprobante en revisión');
eq(marca.revision, '', 'sin revisión no hay texto de comprobante');

// El ejemplo del pedido: $64.000 y paga el 5 de enero de 2027 -> faltan 13 días.
const marcaEjemplo = marcaPlanDiferido(DEUDA({ monto_clp: 64000, fecha_pago: '2027-01-05' }), HOY);
eq(marcaEjemplo.resumen, 'Plan diferido: paga el 5 de enero de 2027, $64.000',
    'Resumen con el ejemplo exacto del pedido');
eq(marcaEjemplo.estado, 'Pago pendiente, paga el 5 de enero de 2027, $64.000',
    'detalle de Membresías con el ejemplo exacto del pedido');
eq(marcaEjemplo.plazo, 'Faltan 13 días', '"Faltan 13 días"');

// Vencida: rojo y "Vencido hace N días" (mismo plazo que la franja).
const marcaVencida = marcaPlanDiferido(DEUDA({
    estado_fecha: 'vencido', dias_vencido: 4, fecha_pago: '2026-12-19',
}), HOY);
eq(marcaVencida.vencida, true, 'vencida: la marca es roja');
eq(marcaVencida.tono, 'vencida', 'vencida: tono vencida');
eq(marcaVencida.plazo, 'Vencido hace 4 días', 'vencida: "Vencido hace N días"');

// En revisión: el detalle de Membresías suma "Comprobante por revisar".
const marcaRevision = marcaPlanDiferido(DEUDA({
    estado: 'en_revision', tiene_comprobante: true,
}), HOY);
eq(marcaRevision.enRevision, true, 'en revisión');
eq(marcaRevision.revision, TEXTO_EN_REVISION, '"Comprobante por revisar" en el detalle');
eq(marcaRevision.revision, 'Comprobante por revisar', 'texto exacto de la revisión');

// ¿Es la suscripción de la deuda? (número o texto, nunca otra)
ok(esSuscripcionDiferida(marca, 3), 'la suscripción 3 es la deudora');
ok(esSuscripcionDiferida(marca, '3'), 'acepta el id como texto (el backend manda número)');
ok(!esSuscripcionDiferida(marca, 4), 'otra suscripción NO se marca');
ok(!esSuscripcionDiferida(marca, null), 'sin id de suscripción no marca');
ok(!esSuscripcionDiferida(null, 3), 'sin marca (sin deuda) no marca nada');
ok(!esSuscripcionDiferida(marcaPlanDiferido(DEUDA({ suscripcion_id: null }), HOY), 3),
    'deuda sin suscripción no marca ninguna fila');

// ── 3. Guardas de fuente (JSX y CSS) ─────────────────────────────────────────
const FICHA = leer('../src/components/FichaAlumnoTabs.jsx');
const CALENDARIO = leer('../src/components/admin/CalendarioFechaPago.jsx');
const PANEL = leer('../src/components/dashboard/PanelPagosDiferidos.jsx');
const MODAL = leer('../src/components/dashboard/ModalComprobanteDiferido.jsx');
const CSS_PANEL = leer('../src/components/dashboard/pagosDiferidosAdmin.css');
const DASHBOARD = leer('../src/pages/admin/Dashboard.jsx');
const MOVIL = leer('../src/pages/admin/InicioMobileAdmin.jsx');
const CSS_MOVIL = leer('../src/pages/admin/inicioMobileAdmin.css');
const QUERIES = leer('../src/hooks/queries.js');
const DESTINOS = leer('../src/components/kpis/destinoNotificacion.js');

console.log('\n== 3. "Cargar plan con cobro": opción Paga después ==');
coincide(FICHA, /<option value="paga_despues">Paga después<\/option>/,
    'el medio de pago ofrece "Paga después"');
coincide(FICHA, /import CalendarioFechaPago from '\.\/admin\/CalendarioFechaPago';/,
    'importa el calendario');
coincide(FICHA, /<CalendarioFechaPago[\s\S]{0,220}?fecha=\{fechaPago\}[\s\S]{0,220}?hoyISO=\{hoyISO\}[\s\S]{0,220}?onCambiar=\{elegirFechaPago\}/,
    'el calendario recibe la fecha, el hoy de Chile y el handler');
coincide(FICHA, /useState\(\(\) => fechaPagoPorDefecto\(hoyISO\)\)/,
    'la fecha arranca en hoy + 15 días');
coincide(FICHA, /\.\.\.\(esPagaDespues \? \{ fecha_pago: fechaPago \} : \{\}\)/,
    'manda fecha_pago (YYYY-MM-DD) sólo con "Paga después"');
coincide(FICHA, /medio_pago: medioPago/, 'manda medio_pago (paga_despues)');
coincide(FICHA, /const fechaPagoValida = !esPagaDespues \|\| esFechaPagoValida\(fechaPago, hoyISO\)/,
    'valida la fecha contra la ventana hoy .. hoy + 90');
coincide(FICHA, /disabled=\{confirmando \|\| esPagaDespues\}/,
    'con "Paga después" la cortesía queda bloqueada (saldo > 0)');
coincide(FICHA, /data-testid="cargar-cobro-diferido"/, 'bloque del calendario');
coincide(FICHA, /data-testid="cargar-cobro-diferido-nota"/, 'nota del plan diferido');
coincide(FICHA, /data-testid="cargar-cobro-fecha-error"/, 'error de la fecha a la vista');
coincide(FICHA, /El plan se activa hoy y el alumno puede usarlo desde ya\. No se registra\s+ingreso hasta que pague/,
    'la nota explica que el plan se activa hoy y NO se registra ingreso');
coincide(FICHA, /data-testid="cargar-cobro-error"/,
    'el detalle del backend (409 pago_diferido_abierto / 422 fecha_pago_invalida) se muestra');
coincide(FICHA, /Plan con "Paga después": el pago quedó agendado para el/,
    'al volver con éxito avisa la fecha de pago agendada');

console.log('\n== 3b. Calendario (componente) ==');
coincide(CALENDARIO, /semanasDelMes\(mesVisible, \{ hoyISO, seleccionada: fecha \}\)/,
    'las semanas salen de la util pura');
coincide(CALENDARIO, /textoFechaPago\(fecha, hoyISO\)/, 'muestra la fecha elegida y los días que faltan');
coincide(CALENDARIO, /data-testid="calendario-fecha-texto"/, 'testid del texto de la fecha');
coincide(CALENDARIO, /disabled=\{disabled \|\| !celda\.habilitada\}/,
    'los días fuera de la ventana no se pueden elegir');
coincide(CALENDARIO, /aria-pressed=\{celda\.esElegida\}/, 'el día elegido es accesible (aria-pressed)');
coincide(CALENDARIO, /min-h-\[44px\]/, 'celdas de 44 px de alto mínimo (celular primero)');
coincide(CALENDARIO, /aria-label="Mes anterior"/, 'flecha de mes anterior con nombre accesible');
coincide(CALENDARIO, /aria-label="Mes siguiente"/, 'flecha de mes siguiente con nombre accesible');
noCoincide(CALENDARIO, /title=/, 'sin title= (en táctil no se lee)');

console.log('\n== 3c. Panel "Pagos diferidos" ==');
coincide(PANEL, /usePagosDiferidosAdmin\(\{ autoRefrescoMs: 30_000 \}\)/,
    'lista con auto-refresco de 30 s (el alumno sube el comprobante cuando quiere)');
coincide(PANEL, /filasPagoDiferido\(deudas, hoy\)/, 'las filas salen de la util (orden y textos)');
coincide(PANEL, /const hoy = hoyChileStr\(\);/, 'los días se cuentan contra el día de Chile');
coincide(PANEL, /data-testid="diferidos-tarjetas"/, 'tarjetas apiladas para el celular');
coincide(PANEL, /data-testid="diferidos-tabla"/, 'tabla para el computador');
coincide(PANEL, /<ModalComprobanteDiferido[\s\S]{0,160}?onCerrar=\{cerrarModal\}[\s\S]{0,120}?onResultado=\{setMensaje\}/,
    'abre el modal del comprobante y muestra su resultado');
noCoincide(PANEL, /useAprobarPagoDiferido|useRechazarPagoDiferido/,
    'el panel NO duplica aprobar/rechazar: la acción vive en el modal');
coincide(PANEL, /fila\.verComprobante && \(/, 'el botón depende de verComprobante (sólo en revisión)');
coincide(PANEL, /No hay pagos diferidos abiertos/, 'estado vacío explicado');

console.log('\n== 3d. Modal del comprobante ==');
coincide(MODAL, /useDocumentoAutenticado\(\{/, 'el voucher se pide con el hook autenticado (blob)');
coincide(MODAL, /previewUrl: urlVoucherDiferido\(deuda\?\.id\)/,
    'el endpoint autenticado es /pagos-diferidos/{id}/voucher');
coincide(MODAL, /createPortal\(/, 'se monta por portal (queda sobre las hojas móviles)');
coincide(MODAL, /role="dialog"[\s\S]{0,80}?aria-modal="true"/, 'es un diálogo accesible');
coincide(MODAL, /data-testid="diferido-aviso">\{AVISO_REVISAR\}/,
    'muestra el aviso de revisar monto y fecha');
coincide(MODAL, /data-testid="diferido-alumno"/, 'muestra el alumno');
coincide(MODAL, /data-testid="diferido-plan"/, 'muestra el plan');
coincide(MODAL, /data-testid="diferido-monto"/, 'muestra el monto');
coincide(MODAL, /data-testid="diferido-fecha"/, 'muestra la fecha acordada');
coincide(MODAL, /\{enviando \? 'Aprobando…' : 'Aprobar pago'\}/, 'botón "Aprobar pago"');
coincide(MODAL, /onClick=\{\(\) => setPaso\('rechazar'\)\}/, 'botón "Rechazar"');
coincide(MODAL, /maxLength=\{500\}[\s\S]{0,400}?data-testid="diferido-motivo"/,
    'el motivo del rechazo es opcional (textarea sin obligatorio)');
coincide(MODAL, /onClick=\{\(\) => rechazarDeuda\(motivo\.trim\(\)\)\}/,
    'el motivo se envía recortado (puede ir vacío)');
coincide(MODAL, /if \(!enviando\) onCerrar\?\.\(\)/, 'no se cierra a mitad de una petición');
noCoincide(MODAL, /window\.(confirm|alert)\(/, 'sin confirm/alert del navegador');
// La acción vive en el modal: la usan el panel del inicio Y la franja de la ficha.
coincide(MODAL, /const aprobar = useAprobarPagoDiferido\(\);/, 'el modal aprueba con su mutación');
coincide(MODAL, /const rechazar = useRechazarPagoDiferido\(\);/, 'el modal rechaza con su mutación');
coincide(MODAL, /await aprobar\.mutateAsync\(deuda\.id\)/, 'aprueba la deuda abierta en el modal');
coincide(MODAL, /await rechazar\.mutateAsync\(\{ deudaId: deuda\.id, comentario \}\)/,
    'rechaza con el motivo (opcional)');
coincide(MODAL, /if \(enviando\) return;[\s\S]{0,120}?setEnviando\(true\)/,
    'no dispara dos veces la misma acción (doble clic)');
coincide(MODAL, /onResultado\?\.\(MSG_DIFERIDO_APROBADO\)/,
    'al aprobar avisa el resultado a quien abrió el modal');
coincide(MODAL, /onResultado\?\.\(MSG_DIFERIDO_RECHAZADO\)/,
    'al rechazar avisa el resultado a quien abrió el modal');

console.log('\n== 3e. La tarjeta del inicio (escritorio y móvil) ==');
coincide(DASHBOARD, /const resumenDiferidosQ = useResumenPagosDiferidos\(\);/,
    'Dashboard: pide el resumen a /pagos-diferidos/resumen');
coincide(DASHBOARD, /const diferidos = resumenTarjeta\(resumenDiferidosQ\.data\);/,
    'Dashboard: los textos salen de la util');
// El commit que reordenó el dashboard movió la tarjeta de la fila "Hoy" a "Plata del
// mes" y la llamó "Pagos diferidos por cobrar" (es plata que falta cobrar, no ingreso).
coincide(DASHBOARD, /\{diferidos\.visible && \([\s\S]{0,600}?label="Pagos diferidos por cobrar"/,
    'Dashboard: la tarjeta se dibuja sólo si hay deudas');
coincide(DASHBOARD, /color="border-orange-500"/, 'Dashboard: borde naranja');
coincide(DASHBOARD, /panel=\{<PanelPagosDiferidos \/>\}/, 'Dashboard: abre el panel de la lista');
coincide(DASHBOARD, /alternarPanel\('diferidos'\)/, 'Dashboard: la tarjeta abre/cierra su panel');
coincide(DASHBOARD, /className="font-semibold text-red-400"/, 'Dashboard: los vencidos van en rojo');
coincide(MOVIL, /const resumenDiferidosQ = useResumenPagosDiferidos\(\);/,
    'inicio móvil: pide el mismo resumen');
coincide(MOVIL, /\{diferidos\.visible && \([\s\S]{0,900}?titulo="Pagos diferidos por cobrar"/,
    'inicio móvil: tarjeta + hoja inferior "Pagos diferidos por cobrar"');
coincide(MOVIL, /clase="k-difer" icono="clock" label="Pagos diferidos por cobrar" dinero/,
    'inicio móvil: KPI con la clase naranja');
coincide(MOVIL, /panel=\{<PanelPagosDiferidos \/>\}/, 'inicio móvil: el MISMO panel del escritorio');
coincide(CSS_MOVIL, /\.ub-admin \.k-difer \{[\s\S]{0,140}?border-color: rgba\(249, 115, 22/,
    'inicio móvil: borde naranja de la tarjeta');
coincide(MOVIL, /data-testid="kpi-diferidos-vencidos"/, 'inicio móvil: vencidos con su testid');
// La fila de "Requiere atención" ahora cubre los DOS casos que el resumen
// distingue: `vence_hoy` (aviso) y `vencidos` (rojo). Antes sólo miraba
// `vencidos`, así que un pago que vencía HOY no avisaba nada.
coincide(DASHBOARD, /testid="aviso-diferidos-vencidos"[\s\S]{0,1200}?diferidos\.textoVenceHoy/,
    'Dashboard: la fila de alerta muestra "N pagos diferidos vencen hoy"');
coincide(DASHBOARD, /testid="aviso-diferidos-vencidos"[\s\S]{0,1200}?diferidos\.textoPagosVencidos/,
    'Dashboard: la fila de alerta muestra "N pagos diferidos vencidos"');
coincide(DASHBOARD, /\{diferidos\.requiereAtencion && \(/,
    'Dashboard: la fila aparece con vencidos O con vence_hoy');
coincide(DASHBOARD, /\|\| diferidos\.requiereAtencion/,
    'Dashboard: "Requiere atención" también se abre por vence_hoy');
coincide(MOVIL, /data-testid="aviso-diferidos-vencidos-movil"[\s\S]{0,1400}?diferidos\.textoVenceHoy/,
    'inicio móvil: la fila de alerta muestra "N pagos diferidos vencen hoy"');
coincide(MOVIL, /data-testid="aviso-diferidos-vencidos-movil"[\s\S]{0,1400}?diferidos\.textoPagosVencidos/,
    'inicio móvil: la fila de alerta muestra "N pagos diferidos vencidos"');
coincide(MOVIL, /\{diferidos\.requiereAtencion && \(/,
    'inicio móvil: la fila aparece con vencidos O con vence_hoy');
coincide(CSS_MOVIL, /\.ub-admin \.atencion-aviso \{[\s\S]{0,80}?color: var\(--ub-amber\)/,
    'inicio móvil: "vence hoy" va en ámbar (tono de aviso)');
// El KPI/Tarjeta del inicio sigue con el texto corto de siempre ("1 vencido").
coincide(MOVIL, /data-testid="kpi-diferidos-vencidos">[\s\S]{0,60}?\{diferidos\.textoVencidos\}/,
    'inicio móvil: el KPI conserva el subtítulo corto de los vencidos');

console.log('\n== 3f. Mobile first: tarjetas en celular, tabla en computador ==');
coincide(CSS_PANEL, /\.pgd-raiz \.pgd-tabla-wrap \{\s*display: none;/, 'la tabla arranca oculta (celular)');
coincide(CSS_PANEL, /@media \(min-width: 768px\) \{\s*\.pgd-raiz \.pgd-tarjetas \{\s*display: none;[\s\S]{0,140}?\.pgd-raiz \.pgd-tabla-wrap \{\s*display: block;/,
    'desde 768 px se ocultan las tarjetas y aparece la tabla');
coincide(CSS_PANEL, /\.pgd-raiz \.pgd-btn \{[\s\S]{0,180}?min-height: 44px;/, 'botones de 44 px de alto mínimo');
coincide(CSS_PANEL, /@media \(prefers-reduced-motion: reduce\)/, 'respeta prefers-reduced-motion');
coincide(CSS_PANEL, /\.pgd-raiz\.pgd-capa \{[\s\S]{0,120}?z-index: 70;/, 'el modal queda sobre las hojas móviles');
coincide(CSS_PANEL, /\.pgd-raiz \.pgd-cerrar-x \{[\s\S]{0,140}?width: 44px;\s*height: 44px;/,
    'el botón de cerrar mide 44 x 44');

console.log('\n== 3g. Hooks y tipos de correo ==');
coincide(QUERIES, /pagosDiferidosAdmin: \['pagos-diferidos', 'admin'\]/, 'clave de la lista');
coincide(QUERIES, /resumenPagosDiferidos: \['pagos-diferidos', 'resumen'\]/, 'clave del resumen');
coincide(QUERIES, /export function usePagosDiferidosAdmin/, 'hook de la lista');
coincide(QUERIES, /\(await api\.get\('\/api\/v1\/pagos-diferidos'\)\)\.data/, 'GET /pagos-diferidos');
coincide(QUERIES, /\(await api\.get\('\/api\/v1\/pagos-diferidos\/resumen'\)\)\.data/,
    'GET /pagos-diferidos/resumen');
coincide(QUERIES, /`\/api\/v1\/pagos-diferidos\/\$\{deudaId\}\/aprobar`/, 'PUT aprobar');
coincide(QUERIES, /`\/api\/v1\/pagos-diferidos\/\$\{deudaId\}\/rechazar`,[\s\S]{0,80}?\{ comentario: comentario \|\| null \}/,
    'PUT rechazar con { comentario } (opcional)');
coincide(QUERIES, /export function useAprobarPagoDiferido[\s\S]{0,500}?queryKey: \['pagos-diferidos'\]/,
    'aprobar invalida la familia pagos-diferidos (lista + resumen)');
coincide(QUERIES, /export function useRechazarPagoDiferido[\s\S]{0,600}?queryKey: \['pagos-diferidos'\]/,
    'rechazar invalida la familia pagos-diferidos');
coincide(QUERIES, /queryKey: \['pagos-diferidos'\] \}\);\s*\}\s*,?\s*\}\s*\);\s*\}\s*\n\s*\/\/ CANCELAR el COBRO AUTOMÁTICO/,
    'cargar un plan con cobro refresca "Pagos diferidos"');
coincide(DESTINOS, /pago_diferido_cargado: 'Plan diferido cargado'/, 'etiqueta del correo de carga');
coincide(DESTINOS, /pago_diferido_pagado: 'Plan diferido pagado'/, 'etiqueta del correo de pago');

console.log('\n== 3h. Franja "Plan diferido" en la ficha del alumno ==');
const FRANJA = leer('../src/components/FichaAlumnoPlanDiferido.jsx');
coincide(FICHA, /const pagosDiferidosQ = usePagosDiferidosAdmin\(\{ autoRefrescoMs: 30_000 \}\);/,
    'la ficha reutiliza la lista de deudas abiertas (sin endpoint nuevo)');
coincide(FICHA, /lista\.find\(\(d\) => String\(d\.alumno_id\) === String\(alumnoId\)\) \|\| null/,
    'filtra la deuda por el id del alumno');
coincide(FICHA, /\{deudaDiferida && <FichaAlumnoPlanDiferido deuda=\{deudaDiferida\} \/>\}/,
    'sin deuda no se dibuja nada');
// La franja va JUSTO bajo la cabecera (el nombre del alumno, `id="ficha-alumno-titulo"`)
// y ANTES de las pestañas.
const iTituloFicha = FICHA.indexOf('id="ficha-alumno-titulo"');
const iFranjaFicha = FICHA.indexOf('<FichaAlumnoPlanDiferido');
const iPestanasFicha = FICHA.indexOf('{tabsVisibles.map(');
ok(iTituloFicha > 0 && iFranjaFicha > iTituloFicha && iPestanasFicha > iFranjaFicha,
    'la franja va bajo la cabecera y antes de las pestañas');
coincide(FRANJA, /import ModalComprobanteDiferido from '\.\/dashboard\/ModalComprobanteDiferido';/,
    'reutiliza el MISMO modal del panel del inicio');
coincide(FRANJA, /import \{ TEXTO_VER_COMPROBANTE, filaPagoDiferido \} from '\.\.\/utils\/pagoDiferidoAdmin';/,
    'reutiliza la util de la lista (textos, tono y si lleva botón)');
coincide(FRANJA, /filaPagoDiferido\(deuda, hoyISO\)/, 'los textos y el tono salen de la util');
coincide(FRANJA, /const hoyISO = hoyChileStr\(\);/, 'los días se cuentan contra el día de Chile');
coincide(FRANJA, /data-testid="ficha-plan-diferido"/, 'testid de la franja');
coincide(FRANJA, /data-testid="ficha-diferido-monto"/, 'muestra el monto');
coincide(FRANJA, /data-testid="ficha-diferido-fecha"/, 'muestra "Paga el ..."');
coincide(FRANJA, /data-testid="ficha-diferido-plazo"/, 'muestra los días que faltan o vencidos');
coincide(FRANJA, /data-testid="ficha-diferido-revision"/, 'chip "Comprobante por revisar"');
coincide(FRANJA, /data-testid="ficha-diferido-ver-comprobante"/, 'botón "Ver comprobante"');
coincide(FRANJA, /\{fila\.verComprobante && \(/, 'el botón SÓLO sale con el comprobante en revisión');
coincide(FRANJA, /\{TEXTO_VER_COMPROBANTE\}/, 'el botón usa el texto compartido');
coincide(FRANJA, /border-orange-500 bg-orange-500\/10/, 'naranja cuando NO está vencida');
coincide(FRANJA, /border-red-500 bg-red-500\/10/, 'roja cuando está vencida');
coincide(FRANJA, /min-h-\[44px\]/, 'botón de 44 px de alto mínimo');
coincide(FRANJA, /w-full md:w-auto/, 'mobile first: botón a lo ancho en el celular');
coincide(FRANJA, /<ModalComprobanteDiferido[\s\S]{0,120}?deuda=\{deuda\}/,
    'abre el modal con la deuda del alumno');
noCoincide(FRANJA, /animate-/, 'sin animación (la franja vencida queda quieta)');
noCoincide(FRANJA, /window\.(confirm|alert)\(/, 'sin confirm/alert del navegador');
noCoincide(FRANJA, /useAprobarPagoDiferido|useRechazarPagoDiferido/,
    'no duplica aprobar/rechazar: lo hace el modal');

console.log('\n== 3i. Marca DENTRO de los datos del plan (Resumen, Planes, Membresías) ==');
const HISTORIAL = leer('../src/components/historial/PanelHistorial.jsx');
// La deuda se pega a SU suscripción: la marca sale de la util compartida.
coincide(FICHA, /import \{ esSuscripcionDiferida, marcaPlanDiferido \} from '\.\.\/utils\/pagoDiferidoAdmin';/,
    'la ficha usa la util de la marca (mismos textos que la franja)');
coincide(FICHA, /const marcaDiferida = useMemo\(\s*\(\) => marcaPlanDiferido\(deudaDiferida, hoyISO\),/,
    'la marca se arma una vez desde la deuda del alumno');
// 1) Resumen: recuadro de la membresía/plan activo.
coincide(FICHA, /const diferida = esSuscripcionDiferida\(marcaDiferida, sus\.id\);/,
    'Resumen: marca SÓLO la suscripción que debe el plan');
coincide(FICHA, /data-testid=\{`resumen-plan-diferido-\$\{sus\.id\}`\}/, 'Resumen: testid de la línea');
coincide(FICHA, /\{marcaDiferida\.resumen\}/, 'Resumen: "Plan diferido: paga el ..., $..."');
coincide(FICHA, /data-testid=\{`resumen-plan-diferido-plazo-\$\{sus\.id\}`\}/,
    'Resumen: "Faltan N días" / "Vencido hace N días"');
coincide(FICHA, /marcaDiferida\.vencida\s*\?\s*'border-red-500 bg-red-500\/10'\s*:\s*'border-orange-500 bg-orange-500\/10'/,
    'Resumen: naranja a tiempo, rojo vencido');
// 2) Pestaña Planes: chip "Plan diferido" junto a "Vigente" + detalle.
coincide(FICHA, /const diferida = esSuscripcionDiferida\(marcaDiferida, s\.id\);/,
    'Planes: marca SÓLO la suscripción que debe el plan');
coincide(FICHA, /data-testid=\{`chip-plan-diferido-\$\{s\.id\}`\}[\s\S]{0,220}?\{marcaDiferida\.chip\}/,
    'Planes: chip "Plan diferido" en la fila');
coincide(FICHA, /\{marcaDiferida\.chip\}/, 'Planes: el chip usa el texto de la util');
coincide(FICHA, /data-testid=\{`plan-diferido-detalle-\$\{s\.id\}`\}[\s\S]{0,120}?\{marcaDiferida\.estado\}/,
    'Planes: detalle con fecha de pago y monto por pagar');
coincide(FICHA, /data-testid=\{`chip-plan-diferido-\$\{s\.id\}`\}/,
    'Planes: el chip se pinta aparte del chip Vigente/Finalizado');
// 3) Pestaña Membresías: el detalle de esa suscripción.
coincide(FICHA, /<SeccionMembresias[\s\S]{0,220}?marcaDiferida=\{marcaDiferida\}/,
    'Membresías: la marca viaja sólo desde la ficha del admin');
coincide(HISTORIAL, /import \{ esSuscripcionDiferida \} from '\.\.\/\.\.\/utils\/pagoDiferidoAdmin';/,
    'Membresías: usa la misma util para decidir qué suscripción se marca');
coincide(HISTORIAL, /export const SeccionMembresias = \(\{ datos, onPagina, misPagos, marcaDiferida = null \}\)/,
    'Membresías: prop opcional (el alumno no la pasa: su vista no cambia)');
coincide(HISTORIAL, /const MarcaDiferida = \(\{ marca, testid \}\) => \{[\s\S]{0,700}?\{marca\.estado\}[\s\S]{0,300}?\{marca\.revision\}/,
    'Membresías: estado "Pago pendiente, ..." + "Comprobante por revisar"');
coincide(HISTORIAL, /esSuscripcionDiferida\(marcaDiferida, actual\.suscripcion_id\)/,
    'Membresías: marca el "Plan vigente hoy" si es esa suscripción');
coincide(HISTORIAL, /esSuscripcionDiferida\(marcaDiferida, s\.id\)/,
    'Membresías: marca la fila de "Suscripciones registradas"');
coincide(HISTORIAL, /testid=\{`membresia-diferida-\$\{s\.id\}`\}/, 'Membresías: testid de la fila');
coincide(HISTORIAL, /testid="membresia-actual-diferida"/, 'Membresías: testid del plan vigente');
coincide(HISTORIAL, /marca\.vencida\s*\?\s*'border-red-500 text-red-300'\s*:\s*'border-orange-500 text-orange-200'/,
    'Membresías: naranja a tiempo, rojo vencido');
// 4) Sin botones nuevos: el "Ver comprobante" sigue SOLO en la franja de arriba.
noCoincide(FICHA, /Ver comprobante/, 'la ficha NO agrega "Ver comprobante" en los datos del plan');
noCoincide(FICHA, /ModalComprobanteDiferido/, 'la ficha no abre otro modal desde la marca');
noCoincide(HISTORIAL, /Ver comprobante/, 'Membresías no agrega botones');
const iMarcaHist = HISTORIAL.indexOf('const MarcaDiferida =');
const bloqueMarcaHist = HISTORIAL.slice(iMarcaHist, HISTORIAL.indexOf('\n};', iMarcaHist));
ok(iMarcaHist > 0 && !/<button/.test(bloqueMarcaHist), 'la marca de Membresías no tiene botones');
// 5) Al pagarse la deuda sale de las abiertas: la marca desaparece sola.
coincide(FICHA, /return lista\.find\(\(d\) => String\(d\.alumno_id\) === String\(alumnoId\)\) \|\| null;/,
    'sin deuda abierta no hay deuda ni marca (se limpia sola)');
coincide(FICHA, /\{deudaDiferida && <FichaAlumnoPlanDiferido deuda=\{deudaDiferida\} \/>\}/,
    'la franja de arriba sigue igual (queda sin deuda -> desaparece)');

console.log('\n== 3j. Sin emojis ni "usted" en lo nuevo ==');
const EMOJI = /[\u{1F300}-\u{1FAFF}\u{2600}-\u{27BF}]/u;
const NUEVOS = {
    'utils/calendarioPagoDiferido.js': leer('../src/utils/calendarioPagoDiferido.js'),
    'utils/pagoDiferidoAdmin.js': leer('../src/utils/pagoDiferidoAdmin.js'),
    'admin/CalendarioFechaPago.jsx': CALENDARIO,
    'dashboard/PanelPagosDiferidos.jsx': PANEL,
    'dashboard/ModalComprobanteDiferido.jsx': MODAL,
    'dashboard/pagosDiferidosAdmin.css': CSS_PANEL,
    'FichaAlumnoPlanDiferido.jsx': FRANJA,
};
for (const [nombre, fuente] of Object.entries(NUEVOS)) {
    ok(!EMOJI.test(fuente), `${nombre}: sin emojis`);
    ok(!/\busted\b/i.test(fuente), `${nombre}: tuteo (sin "usted")`);
}

if (fallos > 0) {
    console.log(`\n${fallos} chequeo(s) fallido(s)`);
    process.exit(1);
}
console.log('\nTodos los chequeos pasaron.');
