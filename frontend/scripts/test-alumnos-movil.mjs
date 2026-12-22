// Test aislado de las tarjetas MÓVILES del padrón de alumnos (<768px).
//   Ejecutar:  node scripts/test-alumnos-movil.mjs   (`npm run test:alumnos-movil`)
//
// Regla nueva: al tocar una tarjeta se abre DIRECTAMENTE la ficha completa
// (`onVerFicha`), igual que en el PC. Ya no hay panel desplegable ni botones
// propios en la tarjeta; Voucher, Editar y Dar de baja viven en la ficha.
//
// Cubre, sin navegador:
//   A. Al tocar la tarjeta se llama `onVerFicha`; no queda panel desplegable.
//   B. La tarjeta no inventa nada: nombre, estado, plan, créditos y vencimiento salen de
//      las MISMAS reglas de la tabla de escritorio (`utils/alumnos`).
//   C. La ficha completa conserva el contacto (correo, teléfono, fecha de registro) y
//      las acciones Voucher, Editar y Dar de baja.
//   D. Guard de FUENTE (sin DOM): CSS scopeado, tarjeta con marco propio, sin `title=`,
//      sin breakpoints `md:` en el móvil, sin API, y la tabla de escritorio intacta.
//   E. En 375 px: tocar un alumno abre la ficha; la ficha ofrece Voucher, Editar y Dar de
//      baja, abre arriba y bloquea el scroll del fondo.
import { readFileSync } from 'node:fs';
import { badgeEstadoTabla, fechaVenceTexto } from '../src/utils/alumnos.js';
import {
    CREDITOS_ILIMITADOS, SIN_DATO, SIN_PLAN, creditosResumen,
    resumenTarjeta, vencimientoDe,
} from '../src/utils/alumnosMovil.js';
import { hoyChileStr } from '../src/utils/fecha.js';

// Días de calendario relativos a HOY en Chile, como fecha sola ('YYYY-MM-DD'): las
// fechas solas se anclan a mediodía UTC (misma regla que fechaVenceTexto), así el
// resultado no depende de la hora ni de la zona del equipo que corre el test.
const HOY = hoyChileStr();
const sumarDias = (dias) => {
    const [anio, mes, dia] = HOY.split('-').map(Number);
    return new Date(Date.UTC(anio, mes - 1, dia + dias)).toISOString().slice(0, 10);
};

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

const leer = (rel) => readFileSync(new URL(rel, import.meta.url), 'utf8');
const jsx = leer('../src/pages/admin/AlumnosMovil.jsx');
const css = leer('../src/pages/admin/alumnosMovil.css');
const pagina = leer('../src/pages/admin/Alumnos.jsx');

// ── A. Al tocar la tarjeta se abre la ficha (sin panel desplegable) ──────────
console.log('A. Tocar la tarjeta abre la ficha completa');
ok(jsx.includes('onClick={() => onVerFicha(alumno)}'),
    'la tarjeta llama directo a onVerFicha(alumno)');
ok(jsx.includes('aria-label={`Ver ficha de ${resumen.nombre}`}'),
    'la tarjeta se anuncia como "Ver ficha de [nombre]"');
ok(!jsx.includes('useState') && !jsx.includes('setAbierta'),
    'ya no hay estado de tarjeta abierta');
ok(!jsx.includes('estado abierta') && !/\babierta\b/.test(jsx),
    'sin variable/estado abierta');
ok(!jsx.includes('detalle-alumno-movil') && !jsx.includes('ub-alu-panel'),
    'ya no existe el panel desplegable');
for (const testid of ['btn-voucher-movil-', 'btn-ficha-movil-', 'btn-editar-movil-', 'btn-eliminar-movil-']) {
    ok(!jsx.includes(testid), `ya no existe el botón viejo ${testid}`);
}
ok(!jsx.includes('aria-expanded') && !jsx.includes('aria-controls'),
    'la tarjeta ya no se anuncia como acordeón');
ok(!jsx.includes('onVoucher') && !jsx.includes('onEditar')
    && !jsx.includes('onEliminar') && !jsx.includes('puedeDarDeBaja'),
    'sin props muertas (Voucher/Editar/Eliminar/baja viven en la ficha)');

// ── B. La fila cerrada: la misma verdad que la tabla ─────────────────────────
console.log('B. Fila cerrada: estado, plan y créditos iguales a la tabla');
const PLANES = [
    { id: 3, nombre: 'Plan Mensual Libre' },
    { id: 7, nombre: 'Plan 12 clases' },
];
const SUSCRIPCIONES = [
    { id: 501, usuario_id: 1, plan_id: 3, creditos_disponibles: null },
    { id: 502, usuario_id: 2, plan_id: 7, creditos_disponibles: 8 },
    { id: 503, usuario_id: 4, plan_id: 99, creditos_disponibles: 0 },
];
const resumen = (alumno) => resumenTarjeta({ alumno, suscripciones: SUSCRIPCIONES, planes: PLANES });

const ACTIVO = { id: 1, nombre: 'Ana Pérez', correo: 'ana@box.cl', telefono: '+56911111111', estado: 'activo' };
const CON_CLASES = { id: 2, nombre: 'Beto Díaz', estado: 'activo' };
const SIN_SUS = { id: 3, nombre: 'Cami Soto', estado: 'pendiente_activacion' };
const PLAN_BORRADO = { id: 4, nombre: 'Dani Rojas', estado: 'rechazado' };
const SIN_ESTADO = { id: 9, nombre: 'Ema Lagos', activo: false };

eq(resumen(ACTIVO).nombre, 'Ana Pérez', 'el nombre se muestra tal cual');
eq(resumen({ id: 77 }).nombre, 'Alumno #77', 'sin nombre cae al id (igual que la tabla)');

// El badge es LITERALMENTE el de la tabla (`badgeEstadoTabla`): una sola píldora para las
// dos vistas, incluido "plan vencido" en ámbar cuando la cuenta está activa pero el plan venció.
eq(resumen(ACTIVO).estado, { key: 'activo', ...badgeEstadoTabla(ACTIVO) }, 'la píldora es la misma de la tabla');
eq(resumen(SIN_SUS).estado.key, 'pendiente_activacion', 'la clave del estado sale de estadoDe');
eq(resumen(SIN_SUS).estado.texto, 'pendiente', 'y su texto es el de la tabla');
eq(resumen(SIN_ESTADO).estado.key, 'baja', 'sin `estado`, el flag `activo` decide (como la tabla)');
eq(resumen({ ...ACTIVO, plan_vencido: true }).estado, {
    key: 'activo', texto: 'plan vencido', clase: 'bg-amber-100 text-amber-800',
}, 'activo con plan vencido -> "plan vencido" en ámbar (igual que la tabla)');
eq(resumen({ ...ACTIVO, plan_vencido: true, baja_programada_en: '2026-12-31T23:59:59-03:00' }).estado,
    { key: 'activo', texto: 'baja programada', clase: 'bg-amber-100 text-amber-800' },
    'la baja programada conserva su prioridad sobre "plan vencido"');

eq(resumen(ACTIVO).plan.texto, 'Plan Mensual Libre', 'el plan es el nombre del catálogo (nombrePlan)');
eq(resumen(SIN_SUS).plan, { hay: false, texto: SIN_PLAN }, 'sin suscripción -> "Sin plan"');
eq(resumen(PLAN_BORRADO).plan.texto, 'Plan ID 99', 'plan fuera del catálogo -> id (como la tabla)');

eq(resumen(SIN_SUS).creditos.texto, SIN_DATO, 'sin suscripción los créditos son "—"');
eq(resumen(ACTIVO).creditos, { hay: true, ilimitado: true, texto: CREDITOS_ILIMITADOS },
    'cupo NULL -> "∞" (plan ilimitado, la regla de la celda Créditos)');
eq(resumen(CON_CLASES).creditos.texto, '8', 'cupo real -> el número');
eq(resumen(PLAN_BORRADO).creditos.texto, '0', 'el 0 es un cupo VÁLIDO (no se convierte en "—")');
eq(creditosResumen(undefined).texto, SIN_DATO, 'sin suscripción tampoco rompe');
eq(creditosResumen({ creditos_disponibles: undefined }).texto, CREDITOS_ILIMITADOS,
    'cupo ausente se trata como ilimitado (misma regla que la fila NULL)');

// ── C. La ficha completa conserva contacto y acciones ────────────────────────
console.log('C. La ficha completa conserva contacto y acciones');
const fichaSrc = leer('../src/components/FichaAlumnoTabs.jsx');
ok(fichaSrc.includes('{correoAlumno}'), 'la ficha muestra el correo en la cabecera');
ok(fichaSrc.includes("['Teléfono', data.telefono]")
    && fichaSrc.includes("['Fecha de registro', fmtFecha(data.created_at)]"),
    'la ficha conserva teléfono y fecha de registro en la pestaña Datos');
ok(fichaSrc.includes('btn-voucher-ficha') && fichaSrc.includes('btn-editar-ficha')
    && fichaSrc.includes('btn-dar-baja-ficha-cabecera'),
    'la ficha ofrece Voucher, Editar y Dar de baja');
ok(!jsx.includes('detalleTarjeta') && !jsx.includes('fechaRegistroTexto'),
    'la tarjeta móvil ya no duplica el detalle de contacto');

// ── C2. Vencimiento en la tarjeta cerrada (misma regla que la columna "Vence") ──
console.log('C2. Vencimiento: vigente, vence hoy, en 2 días, vencido y sin suscripción');
const alumnoCon = (id, extra = {}) => ({ id, nombre: `Alumno ${id}`, estado: 'activo', ...extra });
const tarjetaCon = (suscripcion, alumnoExtra = {}) => resumenTarjeta({
    alumno: alumnoCon(1, alumnoExtra),
    suscripciones: suscripcion ? [{ id: 900, usuario_id: 1, plan_id: 3, creditos_disponibles: 4, ...suscripcion }] : [],
    planes: PLANES,
});
const VIGENTE = tarjetaCon({ fecha_expiracion: sumarDias(7) });
eq(VIGENTE.vence, {
    hay: true, texto: `Vence ${fechaVenceTexto(sumarDias(7))}`, tono: 'normal',
}, 'plan vigente: "Vence DD-MM-AAAA" en tono normal');
eq(vencimientoDe({ fecha_expiracion: sumarDias(7) }).texto,
    `Vence ${fechaVenceTexto(sumarDias(7))}`, 'el texto sale de fechaVenceTexto (día chileno)');

eq(tarjetaCon({ fecha_expiracion: sumarDias(0) }).vence,
    { hay: true, texto: 'Vence hoy', tono: 'aviso' },
    'vence HOY: sigue vigente (el día vale completo) y se avisa en ámbar');
eq(tarjetaCon({ fecha_expiracion: sumarDias(2) }).vence,
    { hay: true, texto: 'Vence en 2 días', tono: 'aviso' },
    'vence en 2 días -> aviso en ámbar');
eq(tarjetaCon({ fecha_expiracion: sumarDias(1) }).vence.texto, 'Vence en 1 día',
    'a 1 día usa singular');
eq(tarjetaCon({ fecha_expiracion: sumarDias(3) }).vence.tono, 'aviso',
    'a 3 días todavía es aviso');

const VENCIDO = tarjetaCon({ fecha_expiracion: sumarDias(-1) }, { plan_vencido: true });
eq(VENCIDO.vence, {
    hay: true, texto: `Venció ${fechaVenceTexto(sumarDias(-1))}`, tono: 'aviso',
}, 'vencido ayer: "Venció DD-MM-AAAA" en ámbar');
eq(VENCIDO.estado,
    { key: 'activo', texto: 'plan vencido', clase: 'bg-amber-100 text-amber-800' },
    'vencido ayer: el badge dice "plan vencido" (misma regla del escritorio)');

eq(tarjetaCon(null).vence, { hay: false, texto: null, tono: null },
    'sin suscripción: no hay línea de vencimiento');
eq(vencimientoDe({ fecha_expiracion: null }).hay, false, 'suscripción sin fecha: tampoco inventa línea');
const BAJA_PROGRAMADA = tarjetaCon({ fecha_expiracion: sumarDias(-1) }, {
    plan_vencido: true, baja_programada_en: '2026-12-31T23:59:59-03:00',
});
eq(BAJA_PROGRAMADA.estado.texto, 'baja programada',
    'baja programada conserva su prioridad sobre "plan vencido"');

// ── D. Guard de fuente: el componente y la pantalla que lo monta ─────────────
console.log('D. Fuente: tarjeta con CSS propio, texto visible y escritorio intacto');

// El componente es SÓLO presentación: no llama a la API ni usa hooks por su cuenta.
ok(jsx.includes("import './alumnosMovil.css'"), 'el componente trae su CSS de tarjeta');
ok(jsx.includes("from '../../utils/alumnosMovil'"), 'y las reglas de utils/alumnosMovil (fuente única)');
ok(jsx.includes('resumenTarjeta(') && !jsx.includes('detalleTarjeta')
    && !jsx.includes('alternarTarjeta'),
    'calcula la tarjeta con resumenTarjeta (sin helpers del panel viejo)');
ok(!jsx.includes('services/api') && !/(^|[^\w.$])api\s*\./m.test(jsx), 'no llama a la API a mano');
ok(!jsx.includes('hooks/queries'), 'no usa hooks: recibe el padrón por props (la pantalla es la dueña)');

// Cada alumno es una TARJETA con marco propio que abre la ficha.
ok(jsx.includes('ub-alu-card'), 'cada fila lleva la clase de tarjeta (ub-alu-card)');
ok(jsx.includes('data-estado') && !jsx.includes('data-abierta'), 'sólo se marca el estado real del alumno');
ok(jsx.includes('ChevronRight') && !css.includes('.ub-alu-chevron.abierto')
    && !/rotate\(90deg\)/.test(css),
    'el chevron apunta a la derecha ("ir a la ficha"), ya no rota como desplegable');
ok(!jsx.includes('title='), 'SIN title=: en el teléfono no hay hover, todo se explica con texto visible');
ok(jsx.includes('aria-label={`Ver ficha de ${resumen.nombre}`}'),
    'la tarjeta tiene nombre accesible "Ver ficha de [nombre]"');
ok(!/\bmd:(hidden|block|flex|grid|w-|p-|gap-)/.test(jsx),
    'el componente móvil no usa breakpoints md: (nada se filtra a >=768px)');

// El CSS: tarjeta con los cuatro ingredientes, scopeado bajo `.ub-alu`.
const bloqueCard = css.slice(css.indexOf('.ub-alu .ub-alu-card {'));
const cuerpoCard = bloqueCard.slice(0, bloqueCard.indexOf('}'));
ok(/border-radius/.test(cuerpoCard), 'bordes redondeados');
ok(/background:/.test(cuerpoCard), 'fondo propio (distinto del fondo de pantalla)');
ok(/box-shadow/.test(cuerpoCard), 'relieve sutil (box-shadow)');
ok(/gap: 12px/.test(css), 'separación clara entre una tarjeta y la siguiente');
ok(/radial-gradient/.test(css), 'reutiliza la luz radial de las KPI del dashboard móvil');
ok(css.includes("[data-estado='activo']"), 'el tinte de la tarjeta sale del estado real del alumno');
ok(!css.includes('.ub-alu-panel') && !css.includes('.ub-alu-acciones')
    && !css.includes('.ub-alu-btn'),
    'sin CSS muerto del panel desplegable y sus botones');
ok(!/^\s*\.ub-admin\b/m.test(css),
    'NO usa selectores .ub-admin (traía `button {background:none}` que apagaría el botón)');
ok(jsx.includes('data-testid={`vence-alumno-movil-${alumno.id}`}'),
    'la línea de vencimiento tiene su data-testid vence-alumno-movil-{id}');
ok(jsx.includes('resumen.vence.hay &&'), 'la línea se pinta sólo cuando hay vencimiento (sin suscripción no aparece)');
ok(/\.ub-alu-vence\.aviso\s*\{[^}]*color:\s*#f5a524/.test(css),
    'el aviso de vencimiento cercano/vencido usa ámbar scopeado en la tarjeta móvil');

// La pantalla: el móvil reemplaza SÓLO a la tabla; el escritorio queda igual y los
// manejadores siguen viviendo en un solo lugar.
ok(pagina.includes('md:hidden'), 'las tarjetas sólo se montan <768px (md:hidden)');
ok(pagina.includes('hidden md:block'), 'la tabla de escritorio sigue oculta en móvil (hidden md:block)');
ok(pagina.includes('data-testid="padron-movil"'), 'el bloque móvil del padrón está identificado');
ok(pagina.includes('<AlumnosMovil'), 'la pantalla monta el componente de tarjetas');
ok((pagina.match(/<th className=\{TH\}>/g) || []).length === 9,
    'la tabla de escritorio conserva sus 8 columnas + la condicional "Correo" (plan=en_prueba)');
ok(pagina.includes('overflow-x-auto'), 'la tabla de escritorio sigue con su contenedor de scroll');
const bloqueMovil = pagina.slice(
    pagina.indexOf('<AlumnosMovil'),
    pagina.indexOf('/>', pagina.indexOf('<AlumnosMovil')));
ok(bloqueMovil.includes('onVerFicha={(alumno) => abrirFicha(alumno)}'),
    'AlumnosMovil recibe onVerFicha que abre la ficha');
ok(!/onVoucher|onEditar|onEliminar|puedeDarDeBaja/.test(bloqueMovil),
    'AlumnosMovil ya no recibe las props del panel viejo');
ok(pagina.includes('onVoucher={openVoucherModal}')
    && pagina.includes('onEditar={(alumno) => openModal(alumno)}')
    && pagina.includes('onSolicitarBaja={handleDelete}'),
    'la ficha reutiliza los MISMOS manejadores de la tabla (no hay segunda copia)');
ok(!/window\.confirm\s*\(/.test(pagina), 'la confirmación de baja ya no usa window.confirm');
ok(pagina.includes('<ModalConfirmarBaja'), 'la confirmación de baja usa el modal propio');
for (const testid of ['rango-alumnos', 'por-pagina', 'pagina-anterior', 'pagina-siguiente']) {
    ok(pagina.includes(testid), `el pie del padrón sigue igual (${testid})`);
}

// Guard extra: los nombres que el JSX lee de las reglas EXISTEN de verdad.
const clavesResumen = Object.keys(resumen(ACTIVO));
eq(clavesResumen.sort(), ['creditos', 'estado', 'nombre', 'plan', 'vence'], 'la tarjeta expone lo que el JSX lee');
eq(Object.keys(resumen(ACTIVO).estado).sort(), ['clase', 'key', 'texto'], 'el estado trae clave, texto y clase');
eq(Object.keys(resumen(ACTIVO).plan).sort(), ['hay', 'texto'], 'el plan trae su texto');
eq(Object.keys(resumen(ACTIVO).creditos).sort(), ['hay', 'ilimitado', 'texto'], 'los créditos traen su texto');
eq(Object.keys(resumen(ACTIVO).vence).sort(), ['hay', 'texto', 'tono'], 'el vencimiento trae hay, texto y tono');
for (const clave of new Set([...jsx.matchAll(/resumen\.(\w+)/g)].map((m) => m[1]))) {
    ok(clavesResumen.includes(clave), `el JSX lee resumen.${clave} y la regla lo devuelve`);
}
// Las props que el componente declara son las que la pantalla le pasa.
for (const prop of ['alumnos', 'suscripciones', 'planes', 'onVerFicha']) {
    ok(jsx.includes(prop), `el componente declara la prop ${prop}`);
    ok(pagina.includes(`${prop}=`), `la pantalla pasa ${prop}`);
}

// ── E. En 375 px: tocar un alumno abre la ficha; desde la ficha están las acciones ──
console.log('E. 375px: tocar un alumno abre la ficha con Voucher, Editar y Dar de baja');
const fichaCardSrc = leer('../src/components/FichaAlumnoCard.jsx');
const modalSrc = leer('../src/components/ModalBase.jsx');
ok(/<AlumnosMovil[\s\S]{0,220}?onVerFicha={\(alumno\) => abrirFicha\(alumno\)}/.test(pagina),
    'en móvil tocar un alumno llama a abrirFicha');
ok(pagina.includes('<FichaAlumnoCard') && pagina.includes('alumnoId={alumnoConsultaId}'),
    'abrirFicha monta la ficha completa como tarjeta modal');
ok(fichaCardSrc.includes('h-[100dvh]') && fichaCardSrc.includes('overflow-hidden flex flex-col'),
    'en 375px la ficha ocupa toda la pantalla con cabecera fija y cuerpo propio');
ok(/<FichaAlumnoCard[\s\S]{0,520}?onVoucher={openVoucherModal}[\s\S]{0,220}?onEditar=\{\(alumno\) => openModal\(alumno\)\}[\s\S]{0,220}?onSolicitarBaja={handleDelete}/.test(pagina),
    'desde la ficha están disponibles Voucher, Editar y Dar de baja');
ok(/data-testid="btn-voucher-ficha"[\s\S]{0,300}>\s*Voucher\s*</.test(fichaSrc),
    'Voucher está en la cabecera de la ficha');
ok(/data-testid="btn-editar-ficha"[\s\S]{0,300}>\s*Editar\s*</.test(fichaSrc),
    'Editar está en la cabecera de la ficha');
ok(/data-testid="btn-dar-baja-ficha-cabecera"[\s\S]{0,300}>\s*Dar de baja\s*</.test(fichaSrc),
    'Dar de baja está en la cabecera de la ficha (junto a Voucher, Historial y Editar)');
ok(fichaSrc.includes('flex flex-col flex-1 min-h-0')
    && /className="p-5 max-md:p-3 overflow-y-auto flex-1 min-h-0"/.test(fichaSrc),
    'la ficha abre arriba: cabecera fija y cuerpo con scroll interno desde el inicio');
ok(modalSrc.includes("document.body.style.overflow = 'hidden'")
    && modalSrc.includes('preventScroll: true'),
    'al abrir la ficha el cuerpo queda bloqueado y el foco no arrastra scroll');
ok(!pagina.includes('scrollIntoView'),
    'no hay scrollIntoView que haga abrir la ficha al final de la pantalla');

if (fallos > 0) {
    console.log(`\n${fallos} chequeo(s) fallido(s)`);
    process.exit(1);
}
console.log('\nTodos los chequeos pasaron.');

