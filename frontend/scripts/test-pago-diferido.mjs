// Test aislado del PLAN DIFERIDO ("paga después") en el frontend del alumno.
//   Ejecutar:  node scripts/test-pago-diferido.mjs
//
// Sin navegador ni framework:
//   1. `utils/pagoDiferido.js` (reglas puras): texto y variante de la etiqueta
//      del inicio, formato de fecha/monto, si sale el pop-up, copy del panel y
//      del aviso, y el motivo del comprobante rechazado.
//   2. El JSX de las pantallas nuevas se revisa por fuente (guardas de texto,
//      como el resto de los tests de pantalla): la etiqueta es un botón con
//      `aria-label` fuera del `(plan || nivel)`, el latido respeta
//      prefers-reduced-motion, el panel sube el comprobante como documento
//      privado y redirige a `init_point` igual que Solicitar plan, y el botón
//      de cancelar de PagoResultado vuelve al inicio para un pago diferido.
import { readFileSync } from 'node:fs';
import {
    ESTADO_EN_REVISION,
    ESTADO_PENDIENTE,
    MENSAJE_EN_REVISION,
    NOTA_MANADA,
    NOTA_METODOS,
    TEXTO_EN_REVISION,
    TEXTO_ETIQUETA,
    TITULO_BLOQUEO_PLAN,
    VARIANTE_QUIETA,
    VARIANTE_VENCIDA,
    deudaAbierta,
    debeMostrarAviso,
    detallePanel,
    etiquetaPagoDiferido,
    fechaLarga,
    montoCLP,
    motivoRechazo,
    saldoPanel,
    textoAviso,
    textoBloqueoPlan,
} from '../src/utils/pagoDiferido.js';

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

const leer = (rel) => readFileSync(new URL(rel, import.meta.url), 'utf8').replace(/\r\n/g, '\n');

// ── Fixtures: lo que devuelve `GET /pagos-diferidos/mio` ─────────────────────
const DEUDA = (extra = {}) => ({
    id: 44,
    plan_nombre: 'Plan Full',
    monto_clp: 55000,
    fecha_pago: '2027-01-07',
    estado: ESTADO_PENDIENTE,
    estado_fecha: 'antes',
    dias_vencido: 0,
    comentario_admin: null,
    mostrar_aviso: false,
    ...extra,
});

console.log('A. Montos y fechas en formato chileno');
eq(montoCLP(55000), '$55.000', 'el saldo se muestra como $55.000');
eq(montoCLP(0), '$0', 'un monto 0 no revienta');
eq(montoCLP(null), '$0', 'un monto ausente cae a $0 (no inventa NaN)');
eq(fechaLarga('2027-01-07'), '7 de enero de 2027', 'la fecha de pago es larga: 7 de enero de 2027');
eq(fechaLarga('2026-12-16'), '16 de diciembre de 2026', 'diciembre también se lee largo');
eq(fechaLarga(''), '', 'sin fecha devuelve texto vacío');
eq(saldoPanel(DEUDA()), '$55.000', 'el panel muestra el saldo de la deuda');

console.log('B. Etiqueta del inicio: variante y texto según estado y fecha');
eq(etiquetaPagoDiferido(null), null, 'sin deuda no se dibuja etiqueta');
eq(etiquetaPagoDiferido({ estado: 'pagado', estado_fecha: 'antes' }), null,
    'una deuda pagada ya no muestra la etiqueta');
eq(etiquetaPagoDiferido({ estado: 'anulado', estado_fecha: 'antes' }), null,
    'una deuda anulada tampoco');
eq(etiquetaPagoDiferido(DEUDA()).variante, VARIANTE_QUIETA, 'antes de la fecha: naranja y quieta');
eq(etiquetaPagoDiferido(DEUDA()).texto, TEXTO_ETIQUETA, 'antes de la fecha dice "Plan diferido"');
eq(etiquetaPagoDiferido(DEUDA({ estado_fecha: 'hoy', fecha_pago: '2026-12-16' })).variante,
    VARIANTE_QUIETA, 'el día de pago sigue quieta (no es un atraso)');
ok(etiquetaPagoDiferido(DEUDA({ estado_fecha: 'hoy' })).ariaLabel.includes('hoy es la fecha de pago'),
    'el aria-label del día de pago lo dice');
const vencida = DEUDA({ estado_fecha: 'vencido', dias_vencido: 3, fecha_pago: '2026-12-13' });
eq(etiquetaPagoDiferido(vencida).variante, VARIANTE_VENCIDA, 'vencida: roja con latido');
ok(etiquetaPagoDiferido(vencida).ariaLabel.includes('vencido hace 3 días'),
    'el aria-label de vencida dice cuántos días lleva');
ok(etiquetaPagoDiferido(DEUDA({ estado_fecha: 'vencido', dias_vencido: 1 }))
    .ariaLabel.includes('hace 1 día'), 'un solo día se dice en singular');
const revision = DEUDA({ estado: ESTADO_EN_REVISION, estado_fecha: 'vencido', dias_vencido: 2 });
eq(etiquetaPagoDiferido(revision).texto, TEXTO_EN_REVISION,
    'con el comprobante en revisión la etiqueta cambia de texto');
eq(etiquetaPagoDiferido(revision).variante, VARIANTE_QUIETA,
    'en revisión NO se pone roja ni late (está en manos del admin)');
ok(etiquetaPagoDiferido(DEUDA()).ariaLabel.includes('7 de enero de 2027'),
    'el aria-label nombra la fecha acordada');

console.log('C. Deuda abierta y pop-up de aviso');
eq(deudaAbierta(null), false, 'sin deuda no hay deuda abierta');
eq(deudaAbierta(DEUDA()), true, 'pendiente es una deuda abierta');
eq(deudaAbierta(DEUDA({ estado: ESTADO_EN_REVISION })), true, 'en revisión también está abierta');
eq(deudaAbierta(DEUDA({ estado: 'pagado' })), false, 'pagada ya no está abierta');
eq(debeMostrarAviso(DEUDA({ mostrar_aviso: true })), true,
    'el pop-up sale cuando el backend dice mostrar_aviso');
eq(debeMostrarAviso(DEUDA({ mostrar_aviso: false })), false, 'si ya se mostró hoy, no sale');
eq(debeMostrarAviso(null), false, 'sin deuda no hay pop-up');
const avisoHoy = textoAviso(DEUDA({ estado_fecha: 'hoy', fecha_pago: '2026-12-16' }), 'Ana Pérez');
eq(avisoHoy.titulo, 'Hola, Ana Pérez', 'el título saluda con el nombre completo');
ok(avisoHoy.cuerpo.startsWith('Hoy es el día que acordamos para tu plan Plan Full, con un saldo de $55.000.'),
    'el cuerpo del día de pago nombra el plan y el saldo');
ok(avisoHoy.cuerpo.includes('sin ningún costo adicional'),
    'el día de pago aclara que no tiene costo adicional');
eq(avisoHoy.nota, NOTA_MANADA, 'la línea de la manada va aparte');
const avisoVencido = textoAviso(DEUDA({ estado_fecha: 'vencido', fecha_pago: '2026-12-10' }), 'Ana');
ok(avisoVencido.cuerpo.startsWith('Tu plan Plan Full tenía fecha de pago el 10 de diciembre de 2026'),
    'vencida nombra la fecha que se había acordado');
ok(avisoVencido.cuerpo.includes('Cuando puedas, lo dejamos al día, sin ningún costo adicional.'),
    'vencida mantiene el tono cordial y el costo cero');
eq(textoAviso(DEUDA({ estado_fecha: 'hoy' }), '  ').titulo, 'Hola, Atleta',
    'sin nombre se usa "Atleta" (no "Hola, ")');

console.log('D. Panel: detalle, comprobante en revisión y rechazo');
eq(detallePanel(DEUDA()),
    'Tu plan Plan Full, que pediste pagar después. Fecha de pago: 7 de enero de 2027.',
    'el panel dice el plan y la fecha acordada');
eq(MENSAJE_EN_REVISION,
    'Recibimos tu comprobante. Lo estamos revisando y te avisamos apenas esté aprobado.',
    'el mensaje de "en revisión" es el acordado');
eq(NOTA_METODOS,
    'Con tarjeta el pago queda al día al instante. Con transferencia, lo revisamos y te avisamos.',
    'la nota de los dos medios es la acordada');
eq(motivoRechazo(DEUDA({ comentario_admin: 'El monto no coincide' })),
    'No pudimos aprobar tu comprobante: "El monto no coincide". Puedes volver a intentarlo '
    + 'con otro comprobante, o pagar con tarjeta.',
    'el rechazo muestra el motivo con tono cordial y ofrece reintentar');
eq(motivoRechazo(DEUDA({ comentario_admin: null })), '',
    'sin motivo cargado no se muestra nada');
eq(motivoRechazo(DEUDA({ estado: ESTADO_EN_REVISION, comentario_admin: 'viejo' })), '',
    'con el comprobante en revisión no se muestra el motivo viejo');

console.log('E. Aviso al pedir otro plan');
eq(TITULO_BLOQUEO_PLAN, 'Un paso antes de tu próximo plan', 'el título del bloqueo es el acordado');
ok(textoBloqueoPlan(DEUDA()).startsWith(
    'Para tomar un plan nuevo, primero dejemos al día tu plan Plan Full ($55.000).'),
    'el cuerpo nombra el plan y el saldo entre paréntesis');
ok(textoBloqueoPlan(DEUDA()).includes('Sigue entrenando con total normalidad, tus clases no se tocan.'),
    'aclara que las clases no se tocan');
ok(textoBloqueoPlan(DEUDA()).includes('Somos la manada Urban y te vamos a apoyar siempre.'),
    'cierra con la manada Urban');
ok(textoBloqueoPlan(null).includes('tu plan diferido.'),
    'sin datos de la deuda el texto sigue siendo cierto');

console.log('F. Guardas del JSX y del CSS (sin navegador)');
const INICIO = leer('../src/pages/alumno/InicioMobile.jsx');
const CSS = leer('../src/pages/alumno/inicioMobile.css');
const PANEL = leer('../src/components/alumno/PanelPagoDiferido.jsx');
const AVISO = leer('../src/components/alumno/AvisoPagoDiferido.jsx');
const SOLICITAR = leer('../src/pages/alumno/SolicitarPlan.jsx');
const RESULTADO = leer('../src/pages/alumno/PagoResultado.jsx');
const UTIL = leer('../src/utils/pagoDiferido.js');

// Etiqueta del inicio.
ok(/<button[\s\S]{0,700}className=\{`pd-etiqueta pd-etiqueta--\$\{etiquetaDiferido\.variante\}`\}/.test(INICIO),
    'la etiqueta es un <button> con la variante de la util');
ok(INICIO.includes('aria-label={etiquetaDiferido.ariaLabel}'),
    'la etiqueta tiene nombre accesible (aria-label)');
ok(INICIO.includes('(plan || nivel || etiquetaDiferido) && ('),
    'la etiqueta se muestra aunque no haya plan ni nivel');
ok(INICIO.includes('data-testid="etiqueta-pago-diferido"'),
    'la etiqueta es localizable por los tests de UI');
ok(/<svg className="pd-reloj"[\s\S]{0,220}<circle/.test(INICIO),
    'lleva el reloj dibujado en SVG');
ok(INICIO.includes('useMiPagoDiferido()'), 'el inicio consulta la deuda del alumno');
ok(INICIO.includes('useAvisoPagoDiferidoVisto()') && INICIO.includes('avisoDiferidoVisto.mutate()'),
    'cerrar el pop-up registra el aviso como visto');
ok(INICIO.includes('debeMostrarAviso(pagoDiferido)'),
    'el pop-up depende del mostrar_aviso que calcula el backend');
ok(INICIO.includes('<PanelPagoDiferido') && INICIO.includes('<AvisoPagoDiferido'),
    'el inicio monta el panel de pago y el pop-up');

// CSS: latido suave, reduced motion y botones táctiles.
ok(CSS.includes('@keyframes ub-latido'), 'el latido tiene su @keyframes');
ok(/\.ub-inicio \.pd-etiqueta--vencida\s*\{[^}]*animation:\s*ub-latido/.test(CSS),
    'la variante vencida es la que late');
const reducido = CSS.slice(CSS.indexOf('@media (prefers-reduced-motion: reduce)'));
ok(reducido.length > 0 && /\.ub-inicio \.pd-etiqueta--vencida\s*\{\s*animation:\s*none;/.test(reducido),
    'con prefers-reduced-motion la etiqueta queda quieta');
ok(/\.ub-inicio \.pd-etiqueta\s*\{[^}]*min-height:\s*44px/.test(CSS),
    'la etiqueta es táctil (44px de alto mínimo)');
ok(/\.pd-raiz \.pd-btn\s*\{[^}]*min-height:\s*50px/.test(CSS),
    'los botones del panel/aviso miden 50px');
ok(!/\.ub-inicio \.pd-btn\b/.test(CSS),
    'el panel/aviso no depende de .ub-inicio (se abre también en Solicitar plan)');

// Panel inferior.
ok(PANEL.includes('accept="image/*,application/pdf"'),
    'el selector de comprobante acepta imagen o PDF');
ok(PANEL.includes('useSubirArchivoPrivado()'), 'sube el comprobante como documento privado');
ok(PANEL.includes('useSubirComprobantePagoDiferido()'), 'y lo manda a /pagos-diferidos/mio/comprobante');
ok(PANEL.includes('window.location.href = pago.init_point'),
    'redirige a init_point igual que Solicitar plan');
ok(PANEL.includes('disabled={ocupado}'), 'evita el doble clic en los botones de pago');
ok(PANEL.includes('Pagar con tarjeta') && PANEL.includes('Subir comprobante de transferencia'),
    'ofrece los dos medios de pago');
ok(PANEL.includes('enRevision ?'), 'con el comprobante en revisión no muestra botones de pago');
ok(PANEL.includes('motivoRechazo(deuda)'), 'muestra el motivo con tono cordial si fue rechazado');

// Pop-up de aviso.
ok(AVISO.includes('CLASES_CAPA.modalAviso'),
    'el aviso usa la capa de modal (siempre sobre la campana)');
ok(AVISO.includes('Pagar ahora') && AVISO.includes('Lo hago más tarde'),
    'los dos botones del aviso son los acordados');
ok(AVISO.includes('<ModalBase'), 'reutiliza el modal compartido (Escape, foco, fondo)');

// Bloqueo en Solicitar plan.
ok(SOLICITAR.includes("'pago_diferido_pendiente'"), 'detecta el 409 por su código estable');
ok(SOLICITAR.includes('useMiPagoDiferido()'), 'consulta la deuda al entrar a la pantalla');
ok(SOLICITAR.includes('TITULO_BLOQUEO_PLAN') && SOLICITAR.includes('textoBloqueoPlan(deudaDiferida)'),
    'el aviso cordial usa el texto de la util');
ok(SOLICITAR.includes('Dejarlo al día') && SOLICITAR.includes('Volver'),
    'ofrece los dos botones: pagar o volver');
ok(SOLICITAR.includes('<PanelPagoDiferido'), 'abre el mismo panel de pago del inicio');

// PagoResultado: cancelar / intentar de nuevo un pago diferido vuelve al inicio.
ok(/const volverA = pago\?\.concepto === 'bazar'[\s\S]{0,200}pago\?\.concepto === 'pago_diferido'[\s\S]{0,120}'\/alumno\/dashboard'[\s\S]{0,60}'\/alumno\/solicitar-plan'/.test(RESULTADO),
    'PagoResultado: con concepto pago_diferido el botón vuelve a /alumno/dashboard');

// Sin emojis en lo nuevo (tuteo neutro, nada de íconos "de estilo IA").
const EMOJI = /[\u{1F300}-\u{1FAFF}\u{2600}-\u{27BF}]/u;
for (const [nombre, fuente] of [
    ['utils/pagoDiferido.js', UTIL],
    ['PanelPagoDiferido.jsx', PANEL],
    ['AvisoPagoDiferido.jsx', AVISO],
]) {
    ok(!EMOJI.test(fuente), `${nombre}: sin emojis`);
}

if (fallos > 0) {
    console.log(`\n${fallos} chequeo(s) fallido(s)`);
    process.exit(1);
}
console.log('\nTodos los chequeos pasaron.');
