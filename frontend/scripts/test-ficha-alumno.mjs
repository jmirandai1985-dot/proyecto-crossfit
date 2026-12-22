// Test aislado de la regla "Vigente / Finalizado" de la pestaña Planes de la ficha.
//   Ejecutar:  node scripts/test-ficha-alumno.mjs   (npm run test:ficha-alumno)
//
// `src/utils/fichaAlumno.js` decide si una suscripción del historial está VIGENTE
// hoy (estado activo + hoy dentro de [fecha_inicio, fecha_expiracion], en Chile).
import { readFileSync } from 'node:fs';
import { esSuscripcionVigente } from '../src/utils/fichaAlumno.js';

let fallos = 0;
const eq = (obtenido, esperado, msg) => {
    if (obtenido === esperado) {
        console.log('  PASS  ' + msg);
    } else {
        fallos++;
        console.log(`  FAIL  ${msg}  (esperado: ${esperado} · obtenido: ${obtenido})`);
    }
};

const HOY = '2026-06-11';
const s = (estado, inicio, hasta) => ({ estado, fecha_inicio: inicio, fecha_expiracion: hasta });

eq(esSuscripcionVigente(s('activo', '2026-06-01T12:00:00Z', '2026-07-01T12:00:00Z'), HOY), true,
    'activo dentro del rango → vigente');
eq(esSuscripcionVigente(s('finalizada', '2026-06-01T12:00:00Z', '2026-07-01T12:00:00Z'), HOY), false,
    'estado no activo → no vigente');
eq(esSuscripcionVigente(s('activo', '2026-06-01T12:00:00Z', '2026-06-10T12:00:00Z'), HOY), false,
    'expirada (hasta < hoy) → no vigente');
eq(esSuscripcionVigente(s('activo', '2026-06-15T12:00:00Z', '2026-07-01T12:00:00Z'), HOY), false,
    'futura (desde > hoy) → no vigente');
eq(esSuscripcionVigente(s('activo', null, '2026-07-01T12:00:00Z'), HOY), true,
    'sin fecha_inicio pero hasta >= hoy → vigente');
eq(esSuscripcionVigente(s('activo', '2026-06-01T12:00:00Z', null), HOY), true,
    'sin fecha_expiracion pero desde <= hoy → vigente');
eq(esSuscripcionVigente(s('ACTIVO', '2026-06-01T12:00:00Z', '2026-07-01T12:00:00Z'), HOY), true,
    'estado en mayúsculas se normaliza');
eq(esSuscripcionVigente(null, HOY), false, 'suscripción nula → no vigente');

// ── Rediseño: la ficha abre como TARJETA modal y concentra las acciones ──────────
const leer = (rel) => readFileSync(new URL(rel, import.meta.url), 'utf8');
const fichaSrc = leer('../src/components/FichaAlumnoTabs.jsx');
const cardSrc = leer('../src/components/FichaAlumnoCard.jsx');
const alumnosSrc = leer('../src/pages/admin/Alumnos.jsx');
const modalSrc = leer('../src/components/ModalBase.jsx');
const confirmarSrc = leer('../src/components/ModalConfirmarBaja.jsx');
const capasSrc = leer('../src/utils/capas.js');
const tablaCss = leer('../src/pages/admin/alumnosTabla.css');
const ok = (cond, msg) => eq(Boolean(cond), true, msg);

console.log('\n== Cargar plan: alumno con plan previo y cortesía ==');
const inicioPanelCarga = fichaSrc.indexOf('const CargarPlanPanel');
const finPanelCarga = fichaSrc.indexOf('// ── Descuento por convenio', inicioPanelCarga);
const bloquePanelCarga = inicioPanelCarga >= 0 && finPanelCarga > inicioPanelCarga
    ? fichaSrc.slice(inicioPanelCarga, finPanelCarga) : '';
ok(/if \(tuvoPlanReal\) return <CargarPlanConCobroForm \{\.\.\.props\} \/>;/.test(bloquePanelCarga),
    'alumno con plan previo ve solo Con cobro, sin pestañas internas');
ok(!/modoReal/.test(fichaSrc) && !/hayPlanConDisciplina/.test(fichaSrc),
    'sin estado ni rama de Cargar plan para alumno con plan previo');
ok(fichaSrc.includes('cargar-cobro-tipo-normales')
    && fichaSrc.includes('cargar-cobro-tipo-estudiantiles')
    && fichaSrc.includes('cargar-cobro-tipo-extendidos')
    && fichaSrc.includes('cargar-cobro-tipo-otros'),
    'filtros de tipo de plan en Con cobro');
ok(fichaSrc.includes('data-testid="cargar-cobro-cortesia"')
    && fichaSrc.includes('Cortesía (no se cobra)')
    && fichaSrc.includes('El plan se carga con valor $0 y no se registra ingreso.'),
    'casilla Cortesía con texto y ayuda');

console.log('\n== Tarjeta modal: cierre con X, Escape y clic en el fondo ==');
ok(cardSrc.includes('<ModalBase') && cardSrc.includes('CLASES_CAPA.fichaAlumno'),
    'FichaAlumnoCard usa el modal base compartido en la capa de la ficha');
ok(cardSrc.includes('md:max-w-[900px]') && cardSrc.includes('md:max-h-[90vh]'),
    'escritorio: ancho máximo ~900px y alto máximo 90vh');
ok(cardSrc.includes('h-[100dvh]') && cardSrc.includes('md:h-auto'),
    'celular: la tarjeta ocupa toda la pantalla (100dvh)');
ok(cardSrc.includes('testId="ficha-alumno-tarjeta"')
    && modalSrc.includes('data-testid={testId}'),
    'la tarjeta tiene testid propio (ModalBase lo pinta como data-testid)');
ok(cardSrc.includes('<FichaAlumnoTabs') && cardSrc.includes('alumnoId={alumnoId}'),
    'la tarjeta reutiliza las MISMAS pestañas y lógica (FichaAlumnoTabs)');
ok(modalSrc.includes('role="dialog"') && modalSrc.includes('aria-modal="true"')
    && modalSrc.includes('aria-labelledby={labelledBy}'),
    'ModalBase declara rol/atributos ARIA de diálogo');
ok(/e\.key !== 'Escape'/.test(modalSrc), 'ModalBase cierra con la tecla Escape');
ok(modalSrc.includes('e.target !== e.currentTarget'), 'ModalBase cierra con clic en el fondo');
ok(modalSrc.includes("document.body.style.overflow = 'hidden'")
    && modalSrc.includes('document.body.style.overflow = previo'),
    'ModalBase bloquea el scroll del fondo y lo restaura al cerrar');
ok(modalSrc.includes('destino?.focus?.({ preventScroll: true })'),
    'ModalBase enfoca dentro de la tarjeta al abrir');
ok(modalSrc.includes('volver.focus({ preventScroll: true })'),
    'ModalBase devuelve el foco al elemento original al cerrar');
ok(modalSrc.includes('devolverFocoA'), 'ModalBase acepta el elemento que recupera el foco');
ok(modalSrc.includes('pilaAbiertos'), 'ModalBase apila modales (Escape sólo cierra el superior)');

console.log('\n== Cabecera de la ficha: Voucher, Historial y Editar ==');
ok(fichaSrc.includes('id="ficha-alumno-titulo"'), 'la cabecera tiene el título referenciado por aria-labelledby');
ok(/data-testid="btn-voucher-ficha"[\s\S]{0,300}>\s*Voucher\s*</.test(fichaSrc),
    'botón Voucher en la cabecera');
ok(/data-testid="btn-historial-ficha"[\s\S]{0,300}>\s*Historial\s*</.test(fichaSrc),
    'botón Historial en la cabecera');
ok(fichaSrc.includes("onClick={() => { setPagina(1); setTab('asistencia'); }}")
    && !fichaSrc.includes('onHistorial'),
    'Historial lleva a la pestaña Asistencia de la ficha (sin handler de Alumnos.jsx)');
ok(/data-testid="btn-editar-ficha"[\s\S]{0,300}>\s*Editar\s*</.test(fichaSrc),
    'botón Editar en la cabecera');
ok(fichaSrc.includes('onClick={() => onVoucher(data)}')
    && fichaSrc.includes('onClick={() => onEditar(data)}'),
    'Voucher y Editar reutilizan los callbacks de Alumnos.jsx (misma lógica)');
ok(fichaSrc.includes('data-testid="ficha-cerrar"') && fichaSrc.includes('aria-label="Cerrar ficha"'),
    'la cabecera tiene el botón X de cierre');
ok(fichaSrc.includes('data-testid="ficha-volver-lista"') && fichaSrc.includes('md:hidden mb-3'),
    'en celular hay botón claro "Volver a la lista"');
ok(fichaSrc.includes('max-md:flex-wrap') && fichaSrc.includes('max-md:flex-none'),
    'en celular las pestañas se acomodan en varias filas (flex-wrap)');
ok(!fichaSrc.includes('max-md:overflow-x-auto') && !fichaSrc.includes('max-md:flex-nowrap')
    && !fichaSrc.includes('max-md:snap-x') && !fichaSrc.includes('max-md:snap-start'),
    'sin scroll horizontal ni snap en la barra de pestañas del celular');
// Cabecera en celular (320-390 px): el grupo de botones NO puede llevar `shrink-0` a secas
// (no se achicaba ni envolvía y la X quedaba cortada fuera de pantalla). Sólo `md:shrink-0`.
// El div se ubica por su contenido: el que abre el bloque `{data && onVoucher`.
const cajaBotones = (fichaSrc.match(/<div className="([^"]*)">\s*\n\s*\{data && onVoucher/) || [])[1] || '';
ok(cajaBotones.includes('md:shrink-0') && !/(^|\s)shrink-0(\s|$)/.test(cajaBotones),
    'el contenedor de botones de la cabecera no tiene shrink-0 sin prefijo (usa md:shrink-0)');
ok(cajaBotones.includes('flex-wrap')
    && (cajaBotones.includes('max-md:w-full') || cajaBotones.includes('min-w-0')),
    'en celular el grupo de botones puede envolver y toma el ancho disponible');
ok(/data-testid="ficha-cerrar"[\s\S]{0,320}?className="[^"]*max-md:ml-auto/.test(fichaSrc),
    'la X de cerrar queda siempre visible y se alinea a la derecha en celular');

console.log('\n== "Dar de baja" en la cabecera, con confirmación ==');
ok(fichaSrc.includes('data-testid="btn-dar-baja-ficha-cabecera"'),
    'el botón "Dar de baja" está en la cabecera de la ficha');
ok(/data-testid="btn-dar-baja-ficha-cabecera"[\s\S]{0,300}>\s*Dar de baja\s*</.test(fichaSrc),
    'el botón de la cabecera dice "Dar de baja"');
ok(fichaSrc.includes('border-red-500/60') && fichaSrc.includes('text-red-300')
    && fichaSrc.includes('hover:bg-red-500/10'),
    'el botón de la cabecera es rojo (borde, texto y hover)');
ok(fichaSrc.includes('onClick={() => onSolicitarBaja(data)}'),
    'el botón llama al manejador de baja de la pantalla (no reimplementa la baja)');
ok(fichaSrc.includes('{data && onSolicitarBaja && (!puedeDarDeBaja || puedeDarDeBaja(data)) && ('),
    'se conserva la regla: ni el propio admin ni un administrador se dan de baja');
ok(!fichaSrc.includes('zona-dar-baja') && !fichaSrc.includes('data-testid="btn-dar-baja-ficha"'),
    'la zona roja "Dar de baja al alumno" de Suspensión ya no existe (un solo lugar)');
ok(fichaSrc.includes('<SuspensionSaludPanel usuarioId={alumnoId} />'),
    'el panel de salud de Suspensión se conserva');
const posCabecera = fichaSrc.indexOf('data-testid="btn-voucher-ficha"');
const posBajaCabecera = fichaSrc.indexOf('data-testid="btn-dar-baja-ficha-cabecera"');
const posCerrarCabecera = fichaSrc.indexOf('data-testid="ficha-cerrar"');
ok(posCabecera >= 0 && posBajaCabecera > posCabecera && posCerrarCabecera > posBajaCabecera,
    'el botón de baja vive en el grupo de la cabecera (después de Voucher, antes de la X)');
ok(confirmarSrc.includes('<ModalBase') && confirmarSrc.includes('CLASES_CAPA.confirmacion'),
    'la confirmación de baja es un modal en la capa superior a la ficha');
ok(confirmarSrc.includes('alumno.nombre') && confirmarSrc.includes('¿Dar de baja a'),
    'el modal de confirmación muestra el NOMBRE del alumno');
ok(confirmarSrc.includes('data-testid="confirmar-baja"')
    && confirmarSrc.includes('data-testid="cancelar-baja"'),
    'el modal ofrece confirmar y cancelar');
ok(confirmarSrc.includes('bloquearCierre={enviando}'),
    'no se cierra mientras la baja está en vuelo');

console.log('\n== Capas y grilla cuadriculada ==');
ok(capasSrc.includes("fichaAlumno: 'z-[45]'") && capasSrc.includes("confirmacion: 'z-[70]'"),
    'las capas de la ficha y de la confirmación son literales y están declaradas');
const { ORDEN_CAPAS } = await import('../src/utils/capas.js');
// "Editar" de la cabecera: el modal "Editar Alumno" se abre POR ENCIMA de la ficha.
// Se comprobó con la app real (clics/taps de verdad, escritorio y 390 px): el modal
// queda en z-50 sobre la capa fichaAlumno (z-[45]) y el foco entra en el formulario.
// Este bloque fija ese contrato para que ningún refactor lo desconecte en silencio.
ok(fichaSrc.includes('onClick={() => onEditar(data)}')
    && cardSrc.includes('onEditar={onEditar}')
    && alumnosSrc.includes('onEditar={(alumno) => openModal(alumno)}'),
    'Editar -> onEditar(data) -> openModal(alumno), de punta a punta');
ok(alumnosSrc.includes('setShowModal(true)')
    && alumnosSrc.includes('{showModal && (')
    && alumnosSrc.includes("'Editar Alumno'"),
    'openModal abre el modal de edición (showModal) con el título "Editar Alumno"');
ok(alumnosSrc.includes('fixed inset-0 bg-black bg-opacity-50 flex items-center justify-center z-50 p-4'),
    'el modal de edición está en la capa z-50');
ok(ORDEN_CAPAS.fichaAlumno < 50,
    'la capa de la ficha (45) queda por debajo del modal de edición (z-50): no lo tapa');
ok(ORDEN_CAPAS.fichaAlumno < ORDEN_CAPAS.notificaciones
    && ORDEN_CAPAS.notificaciones < ORDEN_CAPAS.modalAviso
    && ORDEN_CAPAS.modalAviso < ORDEN_CAPAS.confirmacion,
    'orden de capas: ficha < campana/modal de aviso < confirmación de baja');
ok(tablaCss.includes('border: 2px solid #9a9aa6'), 'todas las celdas tienen borde visible de 2px (#9a9aa6)');
ok(tablaCss.includes('padding: 14px'), 'padding de celda de 14px');
ok(tablaCss.includes('background-color: #f97316') && tablaCss.includes('color: #09090b')
    && tablaCss.includes('font-weight: 700'),
    'encabezado naranja con texto oscuro en negrita');
ok(tablaCss.includes('nth-child(odd)') && tablaCss.includes('nth-child(even)'),
    'filas alternadas (zebra)');
ok(tablaCss.includes('tbody tr:hover'), 'la fila se resalta al pasar el mouse');

if (fallos > 0) {
    console.log(`\n${fallos} chequeo(s) fallido(s)`);
    process.exit(1);
}
console.log('\nTodos los chequeos pasaron.');
