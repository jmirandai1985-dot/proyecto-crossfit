// Test aislado del rótulo de cada plan en la ficha: Programado / Vigente /
// Finalizado, cuándo un plan está CERRADO (botón "Editar") y el helper que
// existía antes (`esSuscripcionVigente`).
//   Ejecutar:  node scripts/test-ficha-alumno.mjs   (npm run test:ficha-alumno)
//
// `src/utils/fichaAlumno.js` concentra la regla (estadoPlanFicha /
// planCerradoFicha): fechas por DÍA CHILENO, mismo criterio que el backend.
import { readFileSync } from 'node:fs';
import {
    esSuscripcionVigente, estadoPlanFicha, etiquetaEstadoPlanFicha,
    planCerradoFicha, textoCreadoPor, textoParteEl,
} from '../src/utils/fichaAlumno.js';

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

// ── El rótulo de la ficha: Programado / Vigente / Finalizado ─────────────────
// Caso real: el plan nuevo parte el 24-12 y el anterior vence el 23-12; antes
// del 24 el plan nuevo salía "Finalizado" (al revés).
console.log('\n== 2. estadoPlanFicha: Programado / Vigente / Finalizado ==');
const plan = (extra = {}) => ({ id: 1, creditos: 12, es_ilimitado: false, ...extra });
const sus = (extra = {}) => ({
    estado: 'activo',
    fecha_inicio: '2026-06-01T12:00:00Z',
    fecha_expiracion: '2026-07-01T12:00:00Z',
    creditos_totales: 12,
    creditos_disponibles: 5,
    recargas_pendientes: null,
    ...extra,
});
eq(estadoPlanFicha(sus(), HOY), 'vigente', 'hoy dentro del rango → vigente');
eq(estadoPlanFicha(sus({ fecha_inicio: '2026-06-15T12:00:00Z' }), HOY), 'programado',
    'empieza después de hoy → programado');
eq(estadoPlanFicha(sus({ fecha_expiracion: '2026-06-10T12:00:00Z' }), HOY), 'finalizado',
    'vencido (hasta < hoy) → finalizado');
eq(estadoPlanFicha(sus({ fecha_inicio: '2026-06-11T12:00:00Z' }), HOY), 'vigente',
    'borde: fecha_inicio == hoy → vigente');
eq(estadoPlanFicha(sus({ fecha_expiracion: '2026-06-11T12:00:00Z' }), HOY), 'vigente',
    'borde: fecha_expiracion == hoy → vigente (el día vale completo)');
eq(estadoPlanFicha(sus({ estado: 'pendiente' }), HOY), 'pendiente',
    'pendiente: no da acceso (no es vigente ni programado)');
eq(estadoPlanFicha(sus({ estado: 'rechazado' }), HOY), 'rechazado',
    'rechazado: no da acceso');
eq(estadoPlanFicha(sus({ estado: 'inactiva' }), HOY), 'inactiva',
    'inactiva (baja del box): no da acceso');
eq(estadoPlanFicha(sus({ estado: 'ACTIVO' }), HOY), 'vigente',
    'estado en mayúsculas se normaliza');
eq(estadoPlanFicha(null, HOY), 'finalizado', 'suscripción nula → finalizado');
const HOY_JORGE = '2026-12-23';
eq(estadoPlanFicha(sus({
    fecha_inicio: '2026-12-24T03:00:00Z', fecha_expiracion: '2027-01-23T02:59:59Z',
}), HOY_JORGE), 'programado', 'plan que parte mañana → programado (antes: "Finalizado")');
eq(estadoPlanFicha(sus({
    fecha_inicio: '2026-11-24T03:00:00Z', fecha_expiracion: '2026-12-24T02:59:59Z',
}), HOY_JORGE), 'vigente', 'plan anterior el día en que vence (23-12 en Chile) → vigente');
eq(estadoPlanFicha(sus({
    fecha_inicio: '2026-11-24T03:00:00Z', fecha_expiracion: '2026-12-24T02:59:59Z',
}), '2026-12-24'), 'finalizado', 'al día siguiente (24-12) el plan anterior ya venció');
eq(textoParteEl({ fecha_inicio: '2026-12-24T03:00:00Z' }), 'Parte el 24-12-2026',
    'línea "Parte el DD-MM-AAAA" (día de Chile)');
eq(textoParteEl({}), '', 'sin fecha_inicio no se inventa la línea');
eq(etiquetaEstadoPlanFicha('programado').texto, 'Programado', 'etiqueta "Programado"');
eq(etiquetaEstadoPlanFicha('vigente').texto, 'Vigente', 'etiqueta "Vigente"');
eq(etiquetaEstadoPlanFicha('finalizado').texto, 'Finalizado', 'etiqueta "Finalizado"');

// ── Plan CERRADO: cuándo NO se muestra el botón "Editar" ─────────────────────
console.log('\n== 3. planCerradoFicha: vencido, clases agotadas, recargas y futuro ==');
eq(planCerradoFicha(sus({ fecha_expiracion: '2026-06-10T12:00:00Z' }), HOY), true,
    'vencido → cerrado (no se edita)');
eq(planCerradoFicha(sus(), HOY), false, 'vigente con clases → abierto (se puede editar)');
eq(planCerradoFicha(sus({ creditos_disponibles: 0 }), HOY, plan()), true,
    'clases agotadas (créditos finitos en 0) → cerrado');
eq(estadoPlanFicha(sus({ creditos_disponibles: 0 }), HOY, plan()), 'finalizado',
    'plan con las clases agotadas → finalizado');
eq(planCerradoFicha(sus({ creditos_disponibles: 0, creditos_totales: null }), HOY,
    plan({ es_ilimitado: true, creditos: null })), false,
    'plan ILIMITADO sin vencer: abierto aunque el saldo sea 0');
eq(planCerradoFicha(sus({ creditos_disponibles: 0, creditos_totales: null }), HOY), false,
    'créditos nulos (sin cupo que agotar): se cierra sólo por fecha');
eq(planCerradoFicha(sus({ creditos_disponibles: 0, recargas_pendientes: 2 }), HOY), false,
    'créditos 0 CON recarga pendiente y sin vencer → NO cerrado');
eq(planCerradoFicha(sus({
    creditos_disponibles: 0, recargas_pendientes: 2, fecha_expiracion: '2026-06-10T12:00:00Z',
}), HOY), true, 'vencido: las recargas pendientes no lo salvan');
eq(planCerradoFicha(sus({ fecha_inicio: '2026-06-15T12:00:00Z' }), HOY), false,
    'plan Programado (futuro) → se puede editar');
eq(planCerradoFicha(sus({ creditos_disponibles: null }), HOY), false,
    'sin saldo informado no se asume agotado');
eq(planCerradoFicha(null, HOY), true, 'sin suscripción no hay nada que editar');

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

console.log('\n== 3b. La ficha usa la regla única (Plan Programado) ==');
ok(fichaSrc.includes('estadoPlanFicha(s, hoyISO, plan)'),
    'la pestaña Planes rotula con estadoPlanFicha (día de Chile de la ficha)');
ok(fichaSrc.includes('etiquetaEstadoPlanFicha(estadoPlan)'),
    'el chip de estado sale de etiquetaEstadoPlanFicha');
ok(fichaSrc.includes('planCerradoFicha(s, hoyISO, plan)')
    && fichaSrc.includes('{esAdmin && !planCerrado && ('),
    'un plan CERRADO no muestra el botón Editar (un Programado sí)');
ok(fichaSrc.includes('{parteEl && (') && fichaSrc.includes('data-testid={`plan-programado-${s.id}`}'),
    'el plan Programado muestra la línea "Parte el ..."');
ok(!fichaSrc.includes('esSuscripcionVigente'),
    'la ficha ya no usa esSuscripcionVigente (la regla vive en estadoPlanFicha)');
const panelHistSrc = leer('../src/components/historial/PanelHistorial.jsx');
ok(panelHistSrc.includes('estadoPlanFicha(s, hoy)')
    && panelHistSrc.includes('No cuenta todavía'),
    'Membresías: un plan programado "no cuenta todavía" (con el motivo)');
ok(panelHistSrc.includes('data-testid="membresias-tarjetas"')
    && panelHistSrc.includes('className="hidden md:block"'),
    'Membresías: tarjetas apiladas en celular y tabla desde 768 px');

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
const idxVolver = fichaSrc.indexOf('data-testid="ficha-volver-lista"');
const idxCerrarMovil = fichaSrc.indexOf('data-testid="ficha-cerrar-movil"');
ok(idxVolver >= 0 && idxCerrarMovil > idxVolver
    && !fichaSrc.slice(idxVolver, idxCerrarMovil).includes('</div>'),
    'en celular "Volver a la lista" y la X móvil (ficha-cerrar-movil) comparten la fila superior');
const aperturaFilaMovil = fichaSrc.slice(fichaSrc.lastIndexOf('<div', idxVolver), idxVolver);
const clasesFilaMovil = ((aperturaFilaMovil.match(/className="([^"]*)"/) || [])[1] || '').split(/\s+/);
ok(clasesFilaMovil.includes('md:hidden') && clasesFilaMovil.includes('flex')
    && clasesFilaMovil.includes('items-center') && clasesFilaMovil.includes('justify-between')
    && clasesFilaMovil.includes('mb-2'),
    'fila superior en celular: md:hidden, flex, items-center, justify-between y mb-2');
ok(/\{onCerrar && \([\s\S]{0,500}?data-testid="ficha-volver-lista"/.test(fichaSrc),
    'la fila superior móvil se renderiza solo si existe onCerrar');
const claseDeBotonCabecera = (testid) => {
    const idx = fichaSrc.indexOf(`data-testid="${testid}"`);
    if (idx < 0) return '';
    const ini = fichaSrc.lastIndexOf('<button', idx);
    const fin = fichaSrc.indexOf('>', idx);
    return (fichaSrc.slice(ini, fin).match(/className="([^"]*)"/) || [])[1] || '';
};
const tokensVolver = claseDeBotonCabecera('ficha-volver-lista').split(/\s+/);
ok(tokensVolver.includes('h-10') && !tokensVolver.includes('mb-3'),
    'el botón "Volver a la lista" mide 40px y ya no lleva mb-3 propio');
const tokensCerrarMovil = claseDeBotonCabecera('ficha-cerrar-movil').split(/\s+/);
ok(tokensCerrarMovil.includes('md:hidden') && tokensCerrarMovil.includes('w-10')
    && tokensCerrarMovil.includes('h-10'),
    'la X móvil (ficha-cerrar-movil) mide 40px y es md:hidden');
const botonCerrarMovil = fichaSrc.slice(fichaSrc.lastIndexOf('<button', idxCerrarMovil),
    fichaSrc.indexOf('</button>', idxCerrarMovil) + 9);
ok(botonCerrarMovil.includes('onClick={onCerrar}')
    && botonCerrarMovil.includes('aria-label="Cerrar ficha"'),
    'la X móvil llama a onCerrar y se anuncia como "Cerrar ficha"');
const claseCerrarEscritorio = claseDeBotonCabecera('ficha-cerrar');
ok(claseCerrarEscritorio.split(/\s+/).includes('max-md:hidden')
    && !claseCerrarEscritorio.includes('max-md:ml-auto'),
    'la X ficha-cerrar es solo de escritorio (max-md:hidden, ya no lleva max-md:ml-auto)');
const inicioTabs = fichaSrc.indexOf('grid gap-2 px-3 pt-3');
const finTabs = fichaSrc.indexOf('<div className="p-5', inicioTabs);
const bloqueTabs = inicioTabs >= 0 && finTabs > inicioTabs ? fichaSrc.slice(inicioTabs, finTabs) : '';
ok(bloqueTabs.includes('max-md:flex-wrap') && bloqueTabs.includes('max-md:flex-none'),
    'en celular las pestañas se acomodan en varias filas (flex-wrap)');
ok(!bloqueTabs.includes('max-md:overflow-x-auto') && !bloqueTabs.includes('max-md:snap-x')
    && !bloqueTabs.includes('max-md:snap-start'),
    'sin scroll horizontal ni snap en la barra de pestañas del celular');
// Cabecera en celular (320-390 px): el grupo de botones NO puede llevar `shrink-0` a secas
// (no se achicaba ni envolvía y la X quedaba cortada fuera de pantalla). Sólo `md:shrink-0`.
// El div se ubica por su contenido: el que abre el bloque `{data && onVoucher`.
const cajaBotones = (fichaSrc.match(/<div className="([^"]*)">\s*\n\s*\{data && onVoucher/) || [])[1] || '';
ok(cajaBotones.includes('md:shrink-0') && !/(^|\s)shrink-0(\s|$)/.test(cajaBotones),
    'el contenedor de botones de la cabecera no tiene shrink-0 sin prefijo (usa md:shrink-0)');
ok(cajaBotones.includes('flex-wrap')
    && (cajaBotones.includes('max-md:w-full') || cajaBotones.includes('min-w-0')),
    'en escritorio el grupo de botones puede envolver y toma el ancho disponible');
ok(cajaBotones.split(/\s+/).includes('max-md:flex-nowrap')
    && cajaBotones.split(/\s+/).includes('max-md:gap-1.5'),
    'en celular los botones de acción van en UNA sola fila (flex-nowrap, gap 1.5)');

// Compactación SOLO en celular (escritorio sin cambios visuales).
const botonCabecera = (fichaSrc.match(/const BOTON_CABECERA = '([^']+)'/) || [])[1] || '';
const botonCabeceraPeligro = (fichaSrc.match(/const BOTON_CABECERA_PELIGRO = '([^']+)'/) || [])[1] || '';
const tokensBotonCabecera = botonCabecera.split(/\s+/);
const tokensBotonPeligro = botonCabeceraPeligro.split(/\s+/);
ok(tokensBotonCabecera.includes('px-3') && tokensBotonCabecera.includes('py-1.5')
    && !tokensBotonCabecera.includes('max-md:px-3') && !tokensBotonCabecera.includes('max-md:py-1.5'),
    'escritorio: BOTON_CABECERA conserva px-3 py-1.5 (los max-md son adicionales)');
ok(tokensBotonCabecera.includes('max-md:flex-1') && tokensBotonCabecera.includes('max-md:min-w-0')
    && tokensBotonCabecera.includes('max-md:h-10')
    && tokensBotonCabecera.includes('max-md:text-[13px]'),
    'botones de acción en celular: flex-1, min-w-0, alto 40px y texto 13px');
ok(tokensBotonPeligro.includes('max-md:flex-[1.2]') && tokensBotonPeligro.includes('max-md:min-w-0')
    && tokensBotonPeligro.includes('max-md:h-10')
    && tokensBotonPeligro.includes('max-md:text-[13px]'),
    '"Dar de baja" en celular: flex-[1.2] (un poco más de ancho), alto 40px y texto 13px');
ok((fichaSrc.match(/className=\{BOTON_CABECERA\}/g) || []).length >= 3
    && fichaSrc.includes('className={BOTON_CABECERA_PELIGRO}'),
    'los 4 botones de acción de la cabecera usan las clases compactas de celular');
const inicioCabecera = fichaSrc.indexOf('data-testid="ficha-alumno-contenido"');
const finCabecera = fichaSrc.indexOf('{mensajeCarga && (', inicioCabecera);
const bloqueCabecera = inicioCabecera >= 0 && finCabecera > inicioCabecera
    ? fichaSrc.slice(inicioCabecera, finCabecera) : '';
const tokensHeader = ((bloqueCabecera.match(/<div className="([^"]*)"/) || [])[1] || '').split(/\s+/);
ok(tokensHeader.includes('md:px-5') && tokensHeader.includes('md:py-4'),
    'escritorio: la cabecera conserva md:px-5 md:py-4');
ok(tokensHeader.includes('max-md:px-3') && tokensHeader.includes('max-md:pt-2.5')
    && tokensHeader.includes('max-md:pb-0') && tokensHeader.includes('max-md:gap-2')
    && tokensHeader.includes('max-md:flex-col'),
    'cabecera en celular: px-3, pt-2.5, pb-0 y gap vertical de 8px entre filas');
ok(bloqueCabecera.includes('text-xl md:text-2xl')
    && bloqueCabecera.includes('text-[13px] md:text-sm'),
    'nombre y correo más chicos en celular (text-xl / 13px), iguales en escritorio');
ok(bloqueTabs.includes('max-md:h-[34px]') && bloqueTabs.includes('max-md:py-0')
    && bloqueTabs.includes('max-md:inline-flex') && bloqueTabs.includes('max-md:items-center'),
    'pestañas en celular: chips de 34px con el texto centrado');
ok(bloqueTabs.includes('max-md:px-3') && bloqueTabs.includes('max-md:pt-2')
    && bloqueTabs.includes('max-md:pb-2.5'),
    'contenedor de pestañas en celular: px-3, pt-2, pb-2.5');
ok(fichaSrc.includes('p-5 max-md:p-3 overflow-y-auto flex-1 min-h-0'),
    'contenido con p-3 en celular y p-5 en escritorio');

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

// ── Celular: menú de SECCIONES en tarjetas (reemplaza a la fila de pestañas) ──
// En < md la fila de pestañas se oculta y el Resumen termina con una grilla de
// tarjetas que abren las MISMAS secciones (`setTab(key)`). En escritorio (md y
// más) no cambia nada: pestañas de siempre y ni la grilla ni el "Volver" se pintan.
console.log('\n== Celular: menú de secciones en tarjetas (en escritorio no cambia nada) ==');
const inicioTarjetas = fichaSrc.indexOf('const TARJETAS_MOVIL = [');
const finTarjetas = fichaSrc.indexOf('];', inicioTarjetas);
const bloqueTarjetas = inicioTarjetas >= 0 && finTarjetas > inicioTarjetas
    ? fichaSrc.slice(inicioTarjetas, finTarjetas) : '';
ok(bloqueTarjetas.length > 0, 'existe el arreglo TARJETAS_MOVIL junto a TABS');
eq((bloqueTarjetas.match(/\{ key: '/g) || []).length, 12,
    'TARJETAS_MOVIL tiene 12 entradas (una por sección)');
for (const [clave, rotulo, detalle] of [
    ['datos', 'Datos', 'Contacto y RUT'],
    ['planes', 'Planes', 'Historial de planes'],
    ['membresias', 'Membresías', 'Membresías del alumno'],
    ['promociones', 'Promociones', 'Ofertas del alumno'],
    ['cargar', 'Cargar plan', 'Cobro, pago diferido o cortesía'],
    ['pagos', 'Pagos', 'Cobros del alumno'],
    ['bazar', 'Bazar', 'Compras del Bazar'],
    ['asistencia', 'Asistencia', 'Clases y asistencia'],
    ['rms', 'RMs', 'Marcas personales'],
    ['beneficios', 'Beneficios', 'Descuentos activos'],
    ['referidos', 'Referidos', 'Código y referidos'],
    ['suspension', 'Suspensión', 'Pausas del plan'],
]) {
    ok(bloqueTarjetas.includes(`key: '${clave}'`) && bloqueTarjetas.includes(`label: '${rotulo}'`)
        && bloqueTarjetas.includes(`detalle: '${detalle}'`),
        `tarjeta de ${rotulo} con su detalle "${detalle}"`);
}
const ORDEN_TARJETAS = ['datos', 'planes', 'membresias', 'promociones', 'cargar', 'pagos',
    'bazar', 'asistencia', 'rms', 'beneficios', 'referidos', 'suspension'];
const posicionesTarjetas = ORDEN_TARJETAS.map((c) => bloqueTarjetas.indexOf(`key: '${c}'`));
ok(posicionesTarjetas.every((p, i) => p > 0 && (i === 0 || p > posicionesTarjetas[i - 1])),
    'las 12 tarjetas van en el orden acordado (Datos, Planes, Membresías, Promociones, Cargar plan, Pagos, Bazar, Asistencia, RMs, Beneficios, Referidos, Suspensión)');
ok(bloqueTarjetas.includes('soloAdmin: true'),
    'Promociones es soloAdmin: la grilla usa el MISMO esAdmin que las pestañas');
const iconosTarjetas = (bloqueTarjetas.match(/Icono: ([A-Z][A-Za-z]+)/g) || [])
    .map((t) => t.replace('Icono: ', ''));
const importLucide = (fichaSrc.match(/import \{([\s\S]*?)\} from 'lucide-react';/) || [])[1] || '';
ok(iconosTarjetas.length === 12 && iconosTarjetas.every((n) => importLucide.includes(n)),
    'cada tarjeta trae su ícono de lucide-react y todos están importados');
ok(importLucide.includes('ArrowLeft'),
    'el botón Volver usa el ícono ArrowLeft de lucide-react (sin emojis)');

// La fila de pestañas se OCULTA en celular sin tocar su contrato (escritorio igual).
console.log('\n== Celular: la fila de pestañas se oculta (max-md:hidden) ==');
const aperturaBarra = fichaSrc.slice(fichaSrc.lastIndexOf('<div', inicioTabs),
    fichaSrc.indexOf('>', inicioTabs));
const tokensBarra = ((aperturaBarra.match(/className="([^"]*)"/) || [])[1] || '').split(/\s+/);
ok(inicioTabs > 0 && tokensBarra.includes('max-md:hidden'),
    'la fila de pestañas lleva max-md:hidden (en celular no se ve)');
ok(tokensBarra.includes('grid')
    && aperturaBarra.includes("gridTemplateColumns: 'repeat(auto-fit, minmax(116px, 1fr))'"),
'la grilla auto-fit de escritorio sigue intacta (sin cambios para md y más)');
ok(!tokensBarra.includes('max-md:flex'),
    'la barra no pelea con display:flex en celular (hidden tiene que ganar sin empate)');
ok(/const tabsVisibles = \[\.\.\.TABS, \{ key: 'cargar', label: 'Cargar plan' \}\];/.test(fichaSrc)
    && fichaSrc.includes('{tabsVisibles.map(') && fichaSrc.includes('const TABS = ['),
    'tabsVisibles, TABS y {tabsVisibles.map( siguen intactos');

// Grilla de tarjetas y fila "Volver" (sólo celular).
console.log('\n== Celular: tarjetas de secciones y botón Volver ==');
ok(fichaSrc.includes('className="md:hidden" data-testid="ficha-secciones-movil"'),
    'la grilla de tarjetas es sólo de celular (md:hidden)');
ok(fichaSrc.includes('Secciones') && fichaSrc.includes('grid grid-cols-2 gap-2'),
    'el título "Secciones" y la grilla de 2 columnas están en el Resumen');
ok(fichaSrc.includes('{TARJETAS_MOVIL.map((t) => {'),
    'la grilla se pinta con TARJETAS_MOVIL.map (una sola fuente de textos)');
ok(fichaSrc.includes('data-testid={`ficha-tarjeta-${key}`}'),
    'cada tarjeta tiene data-testid="ficha-tarjeta-<key>"');
ok(fichaSrc.includes('aria-label={label}') && fichaSrc.includes('type="button"')
    && fichaSrc.includes('onClick={() => { setPagina(1); setTab(key); }}'),
'cada tarjeta es un botón con aria-label igual a su nombre y abre la MISMA sección que su pestaña');
const claseTarjeta = (fichaSrc.match(/className="(flex min-h-\[44px\] flex-col[^"]*)"/) || [])[1] || '';
const tokensTarjeta = claseTarjeta.split(/\s+/);
ok(tokensTarjeta.includes('min-h-[44px]') && tokensTarjeta.includes('rounded-xl')
    && tokensTarjeta.includes('border-zinc-700') && tokensTarjeta.includes('bg-zinc-900/60')
    && tokensTarjeta.includes('p-3') && tokensTarjeta.includes('text-left')
    && tokensTarjeta.includes('focus-visible:ring-2'),
'tarjeta: borde zinc-700, rounded-xl, fondo zinc-900/60, p-3, text-left, foco visible y 44px mínimo');
ok(fichaSrc.includes('className="h-5 w-5 text-orange-400"'),
    'el ícono de la tarjeta va arriba a la izquierda en orange-400');
ok(fichaSrc.includes('text-sm font-medium text-zinc-100')
    && fichaSrc.includes('w-full truncate text-xs text-zinc-400'),
    'nombre en text-sm font-medium y detalle corto truncado en text-xs zinc-400');
ok(fichaSrc.includes('`Plan en cola: ${planEnCola.plan_nombre}`'),
    'Membresías nombra el plan en cola si existe (dato ya cargado, sin consultas nuevas)');
const idxVolverSeccion = fichaSrc.indexOf('data-testid="ficha-volver-seccion"');
const bloqueVolver = idxVolverSeccion >= 0
    ? fichaSrc.slice(fichaSrc.lastIndexOf('<div', idxVolverSeccion),
        fichaSrc.indexOf('{loading ? (', idxVolverSeccion))
    : '';
ok(bloqueVolver.includes('md:hidden') && bloqueVolver.includes('data-testid="ficha-volver"')
    && bloqueVolver.includes('<ArrowLeft') && bloqueVolver.includes('Volver'),
    'en celular, arriba de la sección: fila "Volver" (ArrowLeft + Volver) y el nombre de la sección');
ok(bloqueVolver.includes("onClick={() => { setPagina(1); setTab('resumen'); }}")
    && bloqueVolver.includes('{etiquetaSeccion}') && fichaSrc.includes("{tab !== 'resumen' && ("),
'Volver vuelve al Resumen (menú de tarjetas) y la fila sólo se pinta fuera del Resumen');
ok(fichaSrc.includes("tab === 'datos' ? (") && fichaSrc.includes("tab === 'promociones' ? ("),
    'las ramas del contenido por sección siguen igual (no se tocó ninguna sección)');

// Scroll al inicio del contenido al cambiar de sección en celular (escritorio no).
ok(fichaSrc.includes("window.matchMedia('(max-width: 767px)')")
    && fichaSrc.includes('caja.scrollTo({ top: 0, behavior: comportamientoScroll() })')
    && fichaSrc.includes("import { comportamientoScroll } from '../utils/scrollAlFiltro';"),
'el celular vuelve arriba al cambiar de sección (con comportamientoScroll: respeta prefers-reduced-motion) y el escritorio no mueve el scroll');

// ── "Creado por" en la pestaña Datos ─────────────────────────────────────────
// La fila aparece SOLO si el backend expone `creado_por_nombre` (lo recibe el
// personal del box; al alumno no le llega). Texto: "<nombre> el <fecha corta>";
// sin fecha, solo el nombre. Sin nombre -> null y la fila no se pinta.
console.log('\n== "Creado por" en la ficha (Datos) ==');
const fmt = (v) => (v ? '28-12-2026' : '—');
eq(textoCreadoPor(
    { creado_por_nombre: 'Admin Uno', creado_en: '2026-12-28T12:00:00Z' }, fmt),
    'Admin Uno el 28-12-2026',
    'con creado_por_nombre y fecha -> "<nombre> el <fecha corta>"');
eq(textoCreadoPor(
    { creado_por_nombre: 'Admin Uno', created_at: '2026-12-28T12:00:00Z' }, fmt),
    'Admin Uno el 28-12-2026',
    'si no viene creado_en usa la fecha de alta de la ficha (created_at)');
eq(textoCreadoPor({ creado_por_nombre: 'Admin Uno' }, fmt), 'Admin Uno',
    'sin fecha -> solo el nombre');
eq(textoCreadoPor(
    { creado_por_nombre: 'Admin Uno', creado_en: '2026-12-28T12:00:00Z' }),
    'Admin Uno el 28-12-2026',
    'el formateador por defecto da la fecha corta de Chile');
eq(textoCreadoPor({}, fmt), null,
    'sin creado_por_nombre -> null (la fila no aparece)');
eq(textoCreadoPor({ creado_por_nombre: '   ' }, fmt), null,
    'nombre vacío -> null (no se pinta "Sin dato")');
eq(textoCreadoPor(null, fmt), null, 'data nula no rompe');
ok(fichaSrc.includes('data-testid="ficha-creado-por"'),
    'la fila lleva data-testid="ficha-creado-por"');
ok(fichaSrc.includes('const creadoPorTexto = textoCreadoPor(data, fmtFecha);')
    && fichaSrc.includes('{creadoPorTexto && ('),
    'la ficha pinta la fila solo cuando textoCreadoPor devuelve texto');
ok(fichaSrc.includes("['Fecha de registro', fmtFecha(data.created_at)]"),
    'los pares existentes de la ficha se conservan');

if (fallos > 0) {
    console.log(`\n${fallos} chequeo(s) fallido(s)`);
    process.exit(1);
}
console.log('\nTodos los chequeos pasaron.');
