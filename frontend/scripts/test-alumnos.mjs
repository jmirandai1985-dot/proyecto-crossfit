// Test aislado de las reglas puras del padrón de alumnos — `src/utils/alumnos.js`.
//   Ejecutar:  node scripts/test-alumnos.mjs
//
// Estas reglas estaban DENTRO de `pages/admin/Alumnos.jsx` y ahora las comparten la
// tabla de escritorio (≥768px) y la vista móvil del padrón (<768px, A5). Acá se fija
// el contrato que ambas tienen que cumplir, sin navegador ni framework:
//   1. vigencia de la suscripción por DÍA CHILENO (el día de vencimiento vale completo)
//   2. de varias vigentes manda la del vencimiento más lejano (criterio del backend)
//   3. la suscripción de UN alumno se busca por `usuario_id`, no por el id de la fila
//   4. params del padrón paginado: skip correcto y `buscar` que no viaja vacío
//   5. badge de estado: mismos textos y mismas clases de siempre
//   6. el tramo pedido FUERA DE RANGO retrocede al último válido (no deja la tabla vacía)
//   7. el "Mostrando A-B de N" del pie (última página incompleta incluida)
//   9. qué solicitud abre el modal "Voucher": la del ARCHIVO real (pendiente primero) y
//      `null` cuando el alumno nunca subió comprobante (antes se inventaba uno)
//  10. qué se ve en el modal cuando el alumno YA subió un comprobante pendiente: la
//      aprobación manual queda plegada y el camino es Admin → Pendientes
import { readFileSync } from 'node:fs';
import {
    actualizarPlanEnUrl, badgeEstado, badgeEstadoTabla, cambioFiltroPlan,
    columnaInvitacionVisible, conteoPlanDe, estadoBotonInvitacion, estadoSolicitudPlan,
    etiquetaFiltroPlan, etiquetaInvitacionPrueba, etiquetasPlanAlumnos,
    fechaBajaProgramada, fechaVenceTexto,
    nombrePlan, normalizarAlta, normalizarFiltroPlan, paginaFueraDeRango, paginaValida,
    paramsAlumnos, paramsConteoPlan, planEsIlimitado, rangoMostrado,
    solicitudConComprobante, suscripcionDeAlumno, suscripcionEsIlimitada,
    suscripcionVigente, suscripcionVigenteHoy, suscripcionesParaMostrar,
    textoCreditos, totalPaginas,
} from '../src/utils/alumnos.js';
import { sumarDiasInstante, hoyChileStr } from '../src/utils/fecha.js';
import { resumenTarjeta, vencimientoDe } from '../src/utils/alumnosMovil.js';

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

// Instantes relativos a AHORA (en días): se usan instantes ISO, que es lo que manda
// el backend en `fecha_expiracion`.
const ayer = sumarDiasInstante(new Date(), -1);
const manana = sumarDiasInstante(new Date(), 1);
const enUnaSemana = sumarDiasInstante(new Date(), 7);
const vencida = { id: 1, usuario_id: 9, fecha_expiracion: ayer.toISOString() };
const vigenteCorta = { id: 2, usuario_id: 9, fecha_expiracion: manana.toISOString() };
const vigenteLarga = { id: 3, usuario_id: 9, fecha_expiracion: enUnaSemana.toISOString() };
const sinFecha = { id: 4, usuario_id: 9, fecha_expiracion: null };

console.log('== 1. Vigencia por día chileno ==');
ok(suscripcionVigenteHoy(new Date()), 'un vencimiento de HOY está vigente (el día vale completo)');
ok(suscripcionVigenteHoy(manana), 'un vencimiento de mañana está vigente');
ok(!suscripcionVigenteHoy(ayer), 'un vencimiento de ayer NO está vigente');
ok(!suscripcionVigenteHoy(null), 'vencimiento NULL -> no vigente');
ok(!suscripcionVigenteHoy(undefined), 'vencimiento ausente -> no vigente');
ok(!suscripcionVigenteHoy(''), 'vencimiento vacío -> no vigente (nunca "vigente por accidente")');
ok(!suscripcionVigenteHoy('no-es-fecha'), 'fecha inválida -> no vigente');

console.log('\n== 2. De varias, la vigente con el vencimiento más lejano ==');
eq(suscripcionVigente([]), null, 'lista vacía -> null');
eq(suscripcionVigente(), null, 'lista ausente -> null (no explota)');
eq(suscripcionVigente([vencida]), null, 'sólo vencidas -> null');
eq(suscripcionVigente([vencida, vigenteCorta]), vigenteCorta, 'mezcla vencida+vigente -> la vigente');
eq(suscripcionVigente([vigenteCorta, vigenteLarga]), vigenteLarga, 'dos vigentes -> la de vencimiento más lejano');
eq(suscripcionVigente([vigenteLarga, sinFecha]), vigenteLarga, 'una fila sin fecha no gana');
eq(suscripcionVigente([sinFecha]), null, 'la única fila no tiene fecha -> null');
ok(suscripcionVigente([vigenteCorta, vigenteLarga]) === vigenteLarga, 'devuelve el OBJETO de la lista (no una copia)');

console.log('\n== 3. La suscripción de UN alumno (columna Plan Activo) ==');
const listaBox = [
    { id: 10, usuario_id: 1, plan_id: 5 },
    { id: 11, usuario_id: 2, plan_id: 6 },
];
eq(suscripcionDeAlumno(listaBox, 2), listaBox[1], 'busca por `usuario_id` (no por el id de la suscripción)');
eq(suscripcionDeAlumno(listaBox, 10), null, 'el id de la SUSCRIPCIÓN no cuenta como alumno');
eq(suscripcionDeAlumno(listaBox, 99), null, 'alumno sin plan -> null');
eq(suscripcionDeAlumno(undefined, 1), null, 'lista ausente (suscripciones cargando) -> null');
eq(suscripcionDeAlumno([], 1), null, 'lista vacía -> null');

// "Plan activo"/"Vence" del padrón: una suscripción por alumno, combinando
// activas + históricas (vencidas/inactivas) y quedándose con la expiración más
// reciente. Así un vencido muestra su último plan/fecha (no "Sin plan"/"-").
const susActivaVieja = { id: 21, usuario_id: 7, estado: 'activo', fecha_expiracion: '2026-11-30T23:59:59-03:00' };
const susVencidaMasNueva = { id: 22, usuario_id: 7, estado: 'vencido', fecha_expiracion: '2026-12-15T23:59:59-03:00' };
const susActivaVigente = { id: 23, usuario_id: 8, estado: 'activo', fecha_expiracion: '2027-01-15T23:59:59-03:00' };
const susVencidaVieja = { id: 24, usuario_id: 8, estado: 'vencido', fecha_expiracion: '2026-11-30T23:59:59-03:00' };
eq(suscripcionesParaMostrar([susActivaVieja], [susVencidaMasNueva]), [susVencidaMasNueva],
    'vencido con última expiración más nueva que la activa vieja -> muestra la última');
eq(suscripcionesParaMostrar([susActivaVigente], [susVencidaVieja]), [susActivaVigente],
    'con plan vigente manda el vigente (no la histórica)');
eq(suscripcionesParaMostrar([], [
    { ...susVencidaVieja, usuario_id: 7 }, susVencidaMasNueva,
]), [susVencidaMasNueva], 'dos vencidas del mismo alumno -> la expiración más reciente');
eq(suscripcionesParaMostrar([susActivaVigente, { ...susActivaVieja, usuario_id: 8 }], []),
    [susActivaVigente], 'dos activas del mismo alumno -> la expiración más reciente');
eq(suscripcionesParaMostrar([], []), [], 'sin suscripciones -> lista vacía');
eq(suscripcionesParaMostrar(
    [{ id: 30, usuario_id: 9, estado: 'pendiente', fecha_expiracion: '2027-01-01T00:00:00Z' }],
    [{ id: 31, usuario_id: 9, estado: 'rechazado', fecha_expiracion: '2027-02-01T00:00:00Z' }],
), [], 'pendiente/rechazado no se muestran como plan');

console.log('\n== 4. Nombre del plan (con catálogo incompleto) ==');
eq(nombrePlan([{ id: 5, nombre: 'Crossfit Ilimitado' }], 5), 'Crossfit Ilimitado', 'plan en el catálogo -> su nombre');
eq(nombrePlan([], 5), 'Plan ID 5', 'plan fuera del catálogo -> "Plan ID 5" (nunca vacío)');
eq(nombrePlan(undefined, 7), 'Plan ID 7', 'catálogo ausente -> "Plan ID 7"');
eq(nombrePlan([{ id: '5', nombre: 'otro' }], 5), 'Plan ID 5', 'sólo id estricto (5 no es "5")');

console.log('\n== 5. Badge de estado ==');
eq(badgeEstado({ estado: 'activo' }), { texto: 'activo', clase: 'bg-green-100 text-green-800' }, 'activo -> verde');
eq(badgeEstado({ estado: 'pendiente_activacion' }), { texto: 'pendiente', clase: 'bg-amber-100 text-amber-800' }, 'pendiente_activacion -> "pendiente" ámbar');
eq(badgeEstado({ estado: 'rechazado' }), { texto: 'rechazado', clase: 'bg-red-100 text-red-800' }, 'rechazado -> rojo');
eq(badgeEstado({ estado: 'baja' }), { texto: 'dado de baja', clase: 'bg-zinc-700 text-zinc-300' }, 'baja -> gris, rotulada "dado de baja"');
eq(badgeEstado({ activo: true }), { texto: 'activo', clase: 'bg-green-100 text-green-800' }, 'sin `estado` pero activo -> activo (flag derivado)');
eq(badgeEstado({}), { texto: 'dado de baja', clase: 'bg-zinc-700 text-zinc-300' }, 'sin `estado` ni `activo` -> baja');
eq(badgeEstado({ estado: 'activo', activo: false }), { texto: 'activo', clase: 'bg-green-100 text-green-800' }, 'manda `estado`, no el flag');

// ── Baja DIFERIDA (migración 097) ──
// El alumno sigue `activo` (login y acceso intactos) hasta su último día pagado: se
// rotula "baja programada" en ámbar y la fecha va al lado, en DD/MM/YYYY de Chile.
eq(badgeEstado({ estado: 'activo', baja_programada_en: '2026-05-31T23:59:59-04:00' }),
    { texto: 'baja programada', clase: 'bg-amber-100 text-amber-800' },
    'activo con baja programada -> "baja programada" ámbar');
eq(badgeEstado({ estado: 'baja', baja_programada_en: '2026-05-31T23:59:59-04:00' }),
    { texto: 'dado de baja', clase: 'bg-zinc-700 text-zinc-300' },
    'la baja TOTAL manda sobre la fecha programada');
eq(fechaBajaProgramada({ baja_programada_en: '2026-05-31T23:59:59-04:00' }),
    '31/05/2026', 'fecha de la baja programada en DD/MM/YYYY (día de Chile)');
eq(fechaBajaProgramada({ estado: 'activo' }), '', 'sin baja programada no hay fecha');

console.log('\n== 6. Params del padrón paginado (server-side) ==');
eq(paramsAlumnos(), { rol: 'alumno', limit: 25, skip: 0, buscar: undefined }, 'default: alumnos, 25 por página, página 1, sin búsqueda');
eq(paramsAlumnos({ rol: 'coach' }).rol, 'coach', 'el rol viaja (el padrón de coaches usa el mismo hook)');
eq(paramsAlumnos({ pagina: 3, porPagina: 25 }).skip, 50, 'página 3 de 25 -> skip 50');
eq(paramsAlumnos({ pagina: 2, porPagina: 50 }).skip, 50, 'página 2 de 50 -> skip 50');
eq(paramsAlumnos({ pagina: 0 }).skip, 0, 'página 0 (borde) -> skip 0, nunca negativo');
eq(paramsAlumnos({ buscar: '  Ana  ' }).buscar, 'Ana', 'la búsqueda viaja recortada');
eq(paramsAlumnos({ buscar: '   ' }).buscar, undefined, 'búsqueda en blanco -> undefined (no viaja el param)');
ok('buscar' in paramsAlumnos({ buscar: 'x' }), 'la clave `buscar` existe (axios omite el undefined)');
eq(paramsAlumnos().excluir_prueba, undefined,
    'sin filtro, no viaja `excluir_prueba`');
eq(paramsAlumnos({ excluirPrueba: true }).excluir_prueba, true,
    'el filtro opcional excluye cuentas de prueba');

console.log('\n== 7. Paginación: tramo fuera de rango retrocede ==');
eq(totalPaginas(0, 25), 1, 'sin resultados -> 1 página (nunca 0)');
eq(totalPaginas(25, 25), 1, 'justo una página llena -> 1');
eq(totalPaginas(26, 25), 2, '26 -> 2 páginas');
eq(totalPaginas(60, 25), 3, '60 con 25 -> 3 páginas');
ok(!paginaFueraDeRango(1, 60, 25), 'página 1 de 3 está dentro');
ok(!paginaFueraDeRango(3, 60, 25), 'página 3 de 3 está dentro');
ok(paginaFueraDeRango(4, 60, 25), 'página 4 de 3 quedó fuera');
ok(paginaFueraDeRango(2, 0, 25), 'tras vaciar el padrón / buscar algo sin resultados, la página 2 quedó fuera');
eq(paginaValida(4, 60, 25), 3, 'fuera por arriba -> último tramo válido');
eq(paginaValida(2, 0, 25), 1, 'fuera por arriba con total 0 -> página 1');
eq(paginaValida(2, 60, 25), 2, 'una página VÁLIDA no se toca');
eq(paginaValida(0, 60, 25), 1, 'página 0 -> 1');

console.log('\n== 8. "Mostrando A-B de N" del pie ==');
eq(rangoMostrado({ total: 0, porPagina: 25, pagina: 1, enPagina: 0 }), { totalPaginas: 1, desde: 0, hasta: 0 }, 'sin resultados -> 0-0');
eq(rangoMostrado({ total: 60, porPagina: 25, pagina: 1, enPagina: 25 }), { totalPaginas: 3, desde: 1, hasta: 25 }, 'página 1 -> 1-25 de 60');
eq(rangoMostrado({ total: 60, porPagina: 25, pagina: 2, enPagina: 25 }), { totalPaginas: 3, desde: 26, hasta: 50 }, 'página 2 -> 26-50 de 60');
eq(rangoMostrado({ total: 60, porPagina: 25, pagina: 3, enPagina: 10 }), { totalPaginas: 3, desde: 51, hasta: 60 }, 'última página incompleta -> 51-60 de 60');
eq(rangoMostrado({ total: 7, porPagina: 25, pagina: 1, enPagina: 7 }), { totalPaginas: 1, desde: 1, hasta: 7 }, 'página única -> 1-7 de 7');
eq(rangoMostrado({ total: 0, porPagina: 25, pagina: 2, enPagina: 0 }).desde, 0, 'sin datos, ninguna página inventa un "desde 26"');

console.log('\n== 9. Modal "Voucher" del padrón: qué solicitud tiene el comprobante ==');
// Lo que devuelve `/api/v1/solicitudes/alumno/{id}`: nuevas primero, con y sin archivo.
const solNuevaSinArchivo = { id: 30, estado: 'rejected', voucher_url: null, created_at: '2026-03-10T12:00:00' };
const solViejaAprobada = { id: 20, estado: 'approved', voucher_url: '/static/uploads/v20.pdf', created_at: '2026-03-01T09:00:00' };
const solPendiente = { id: 10, estado: 'pending', voucher_url: '/static/uploads/v10.jpg', created_at: '2026-02-20T09:00:00' };
const solNuevaAprobada = { id: 25, estado: 'approved', voucher_url: '/static/uploads/v25.jpg', created_at: '2026-03-05T09:00:00' };
eq(solicitudConComprobante([]), null, 'sin solicitudes -> null (el modal dice que no hay comprobante)');
eq(solicitudConComprobante(), null, 'lista ausente -> null (no explota)');
eq(solicitudConComprobante([solNuevaSinArchivo]), null,
    'solicitudes SIN archivo -> null: no hay nada que mostrar (nunca se inventa un monto)');
eq(solicitudConComprobante([solNuevaSinArchivo, solViejaAprobada]), solViejaAprobada,
    'se salta la solicitud sin archivo y toma la que sí lo tiene');
eq(solicitudConComprobante([solNuevaAprobada, solPendiente]), solPendiente,
    'si hay una PENDIENTE manda esa, aunque no sea la más nueva (es la que hay que revisar)');
eq(solicitudConComprobante([solViejaAprobada, solNuevaAprobada]), solNuevaAprobada,
    'sin pendientes -> la más NUEVA con archivo');
eq(solicitudConComprobante([solPendiente, solNuevaSinArchivo]).id, 10,
    'una pendiente SIN archivo no bloquea a la pendiente que sí lo tiene');
eq(estadoSolicitudPlan('pending').texto, 'Pendiente de revisión', 'rótulo de pendiente');
eq(estadoSolicitudPlan('approved').texto, 'Aprobada', 'rótulo de aprobada');
eq(estadoSolicitudPlan('rejected').texto, 'Rechazada', 'rótulo de rechazada');
eq(estadoSolicitudPlan('raro'), { texto: 'raro', clase: 'text-zinc-400' },
    'un estado desconocido se muestra tal cual (no rompe el modal)');
eq(estadoSolicitudPlan(null), { texto: 'Sin estado', clase: 'text-zinc-400' }, 'estado nulo -> "Sin estado"');

console.log('\n== 10. Modal "Voucher": solo revisa el comprobante y aprueba o rechaza ==');
// El repo no tiene jsdom: se fija el CONTRATO del componente real (`Alumnos.jsx`).
const alumnosSrc = readFileSync(new URL('../src/pages/admin/Alumnos.jsx', import.meta.url), 'utf8');
ok(/const solicitudPendiente = solicitudComprobante\?\.estado === 'pending'/.test(alumnosSrc),
    'el modal sabe si el comprobante sigue PENDIENTE');
ok(alumnosSrc.includes('useAprobarSolicitud') && alumnosSrc.includes('useRechazarSolicitud'),
    'aprueba y rechaza con los MISMOS hooks de Admin -> Pendientes');
ok(/data-testid="aprobar-solicitud"/.test(alumnosSrc)
    && /data-testid="rechazar-solicitud"/.test(alumnosSrc),
    'existen los botones "Aprobar plan" y "Rechazar"');
ok(/\{solicitudPendiente \? \(/.test(alumnosSrc),
    'Aprobar/Rechazar solo se ofrecen con la solicitud pendiente');
ok(/data-testid="solicitud-solo-lectura"/.test(alumnosSrc),
    'aprobada o rechazada, el modal queda en solo lectura');
ok(alumnosSrc.includes('<ModalMotivoRechazo'),
    'el rechazo pide el motivo con el modal compartido de Pendientes');
ok(/data-testid="mensaje-solicitud"/.test(alumnosSrc),
    'el modal muestra el resultado de aprobar o rechazar');
// Lo que SALIÓ del modal: la decisión es SOLO revisar el comprobante del alumno.
for (const eliminado of ['aprobacion-manual', 'confirmar-plan-duplicado',
    'aviso-plan-vigente', 'aviso-beneficio-alumno', 'panel-editar-suscripcion',
    'Seleccionar Plan', 'Aprobar Pago']) {
    ok(!alumnosSrc.includes(eliminado), `el modal ya no ofrece "${eliminado}"`);
}

console.log('\n== 11. Columna "Vence": fecha de expiración DD-MM-AAAA (día de Chile) ==');
// La columna "Vence" del padrón usa la MISMA fecha de la suscripción que "Plan activo"
// y "Créditos" (que ya llega en `useSuscripcionesActivas`), formateada DD-MM-AAAA en el
// calendario chileno; "-" cuando la fila no tiene plan/fecha.
eq(fechaVenceTexto('2026-07-15T12:00:00Z'), '15-07-2026', 'ISO a mediodía UTC -> DD-MM-AAAA');
eq(fechaVenceTexto('2026-07-16T01:00:00Z'), '15-07-2026',
    'a las 01:00 UTC en Chile todavía es el 15 -> manda el día CHILENO');
eq(fechaVenceTexto('2026-07-15'), '15-07-2026',
    'fecha sola (YYYY-MM-DD) se ancla a mediodía y no se corre un día');
eq(fechaVenceTexto(null), '-', 'sin fecha -> "-"');
eq(fechaVenceTexto(undefined), '-', 'fecha ausente -> "-"');
eq(fechaVenceTexto(''), '-', 'fecha vacía -> "-"');
eq(fechaVenceTexto('no-es-fecha'), '-', 'fecha inválida -> "-" (no rompe la fila)');
eq(fechaVenceTexto(new Date('2026-12-31T12:00:00Z')), '31-12-2026', 'acepta un Date');

console.log('\n== 12. Columna "Créditos": "ilimitado" si el plan es ilimitado ==');
// Misma regla que el backend: ilimitado = `es_ilimitado` o `creditos` NULL del plan.
const planesCredito = [
    { id: 1, nombre: 'Libre', es_ilimitado: true, creditos: null },
    { id: 2, nombre: '12 clases', es_ilimitado: false, creditos: 12 },
    { id: 3, nombre: 'Sin marca de ilimitado', es_ilimitado: false, creditos: null },
    { id: 4, nombre: 'Cupo viejo', es_ilimitado: false, creditos: 8 },
];
eq(planEsIlimitado(planesCredito[0]), true, 'es_ilimitado=true -> ilimitado');
eq(planEsIlimitado(planesCredito[2]), true, 'creditos NULL -> ilimitado (regla del backend)');
eq(planEsIlimitado(planesCredito[1]), false, 'plan con clases -> NO ilimitado');
eq(planEsIlimitado(null), false, 'plan ausente no es ilimitado');

const susIlimitada = { id: 10, usuario_id: 1, plan_id: 1, creditos_disponibles: null };
const susConClases = { id: 11, usuario_id: 2, plan_id: 2, creditos_disponibles: 7 };
const susCupoNull = { id: 12, usuario_id: 3, plan_id: 2, creditos_disponibles: null };
const susPlanFuera = { id: 13, usuario_id: 4, plan_id: 99, creditos_disponibles: null };
eq(suscripcionEsIlimitada(susIlimitada, planesCredito), true, 'suscripción de plan ilimitado');
eq(suscripcionEsIlimitada(susConClases, planesCredito), false, 'suscripción de plan con clases');
eq(suscripcionEsIlimitada(susCupoNull, planesCredito), false,
    'plan con clases y cupo NULL -> NO se inventa ilimitado (manda el plan)');
eq(suscripcionEsIlimitada(susPlanFuera, planesCredito), true,
    'plan fuera del catálogo: se conserva la regla histórica (cupo NULL = ilimitado)');
eq(suscripcionEsIlimitada(null, planesCredito), false, 'sin suscripción no es ilimitada');

eq(textoCreditos(susIlimitada, planesCredito), 'ilimitado', 'plan ilimitado -> "ilimitado"');
eq(textoCreditos(susConClases, planesCredito), '7', 'plan con clases -> el número');
eq(textoCreditos(susCupoNull, planesCredito), '—', 'plan con clases y cupo NULL -> "—"');
eq(textoCreditos(susPlanFuera, planesCredito), 'ilimitado', 'plan desconocido con cupo NULL -> "ilimitado"');
eq(textoCreditos(null, planesCredito), '—', 'sin plan -> "—"');
eq(textoCreditos(undefined), '—', 'sin datos -> "—" (no explota)');

console.log('\n== 13. Rediseño de la tabla: Vence sí, Acciones no, ficha como tarjeta ==');
const paginaAlumnos = readFileSync(new URL('../src/pages/admin/Alumnos.jsx', import.meta.url), 'utf8');
const tablaSrc = paginaAlumnos.slice(
    paginaAlumnos.indexOf('<table className="w-full min-w-[860px]'),
    paginaAlumnos.indexOf('</table>'),
);
ok(/<th className=\{TH\}>Vence<\/th>/.test(tablaSrc), 'la columna Vence está en la cabecera de la tabla');
ok(!/>Acciones</.test(tablaSrc), 'la columna Acciones se eliminó');
for (const columna of ['Nombre', 'Correo', 'Teléfono', 'Estado', 'Registro', 'Plan activo', 'Vence', 'Créditos']) {
    ok(new RegExp(`<th className=\\{TH\\}>${columna}</th>`).test(tablaSrc),
        `la tabla tiene la columna "${columna}"`);
}
ok((tablaSrc.match(/<th className=\{TH\}>/g) || []).length === 9,
    'la tabla tiene 8 columnas fijas + la columna condicional "Correo" (plan=en_prueba)');
ok(tablaSrc.includes('{columnaInvitacionVisible(planFiltro) && (')
    && tablaSrc.includes('<th className={TH}>Correo</th>'),
    'la columna final "Correo" sólo se pinta con el filtro plan=en_prueba');
ok(paginaAlumnos.includes('title={alumno.correo}') && paginaAlumnos.includes('truncate'),
    'el correo se trunca con "..." y lleva `title` con el correo completo');
ok(paginaAlumnos.includes('fechaVenceTexto(sus?.fecha_expiracion)'),
    'la celda Vence usa `fechaVenceTexto` sobre la suscripción de la fila');
ok(paginaAlumnos.includes('textoCreditos(sus, planes)'),
    'la celda Créditos usa `textoCreditos` (ilimitado / número / —)');
ok(paginaAlumnos.includes('onClick={() => abrirFicha(alumno)}'),
    'la fila abre la ficha al pincharla');
ok(paginaAlumnos.includes('onClick={(e) => { e.stopPropagation(); abrirFicha(alumno); }}'),
    'el nombre es un botón que abre la ficha (accesible con Enter)');
ok(paginaAlumnos.includes('<FichaAlumnoCard') && !paginaAlumnos.includes('<FichaAlumnoTabs'),
    'la ficha se monta como TARJETA modal (ya no inline en la fila)');
ok(!paginaAlumnos.includes('tbodyRef') && !paginaAlumnos.includes('scrollIntoView'),
    'ya no se monta la ficha debajo de la fila ni se scrollea a ella');
ok(!/alumnos\s*\.\s*filter\(/.test(paginaAlumnos),
    'la lista NO se filtra al abrir la ficha');
ok(paginaAlumnos.includes('data-testid="tabla-alumnos"') && paginaAlumnos.includes('min-w-[860px]'),
    'la tabla conserva contenedor con scroll horizontal de respaldo');
ok(paginaAlumnos.includes('onVoucher={openVoucherModal}')
    && paginaAlumnos.includes('onEditar={(alumno) => openModal(alumno)}')
    && paginaAlumnos.includes('onSolicitarBaja={handleDelete}')
    && paginaAlumnos.includes('onClose={cerrarFicha}'),
    'la tarjeta reutiliza los MISMOS manejadores (Voucher, Editar, baja, cierre)');
ok(!/window\.confirm\s*\(/.test(paginaAlumnos) && paginaAlumnos.includes('<ModalConfirmarBaja'),
    'la baja pide confirmación con el modal propio (no window.confirm)');
ok(/const navigate = useNavigate\(\)/.test(paginaAlumnos) && paginaAlumnos.includes("navigate('/admin/coaches?nuevo=1')"),
    '"+ Nuevo Coach" tiene su `navigate` declarado (antes faltaba el hook)');

console.log('\n== 14. Filtros rápidos por plan: URL, etiquetas con conteo y página ==');
eq(normalizarFiltroPlan('con'), 'con', 'plan=con válido');
eq(normalizarFiltroPlan('vencido'), 'vencido', 'plan=vencido válido');
eq(normalizarFiltroPlan('sin'), 'sin', 'plan=sin válido');
eq(normalizarFiltroPlan('en_prueba'), 'en_prueba', 'plan=en_prueba válido');
eq(normalizarFiltroPlan('beneficio'), 'beneficio', 'plan=beneficio válido');
eq(normalizarFiltroPlan('en_cola'), 'en_cola', 'plan=en_cola válido');
eq(normalizarFiltroPlan(''), '', 'vacío -> Todos');
eq(normalizarFiltroPlan(null), '', 'null -> Todos');
eq(normalizarFiltroPlan('todos'), '', 'valor inválido en la URL -> Todos');
eq(normalizarFiltroPlan('CON'), '', 'mayúsculas no son un valor válido -> Todos');
eq(paramsAlumnos({ plan: 'con' }).plan, 'con', 'paramsAlumnos manda plan=con');
eq(paramsAlumnos({ plan: 'vencido' }).plan, 'vencido', 'paramsAlumnos manda plan=vencido');
eq(paramsAlumnos({ plan: 'sin' }).plan, 'sin', 'paramsAlumnos manda plan=sin');
eq(paramsAlumnos({ plan: 'en_prueba' }).plan, 'en_prueba', 'paramsAlumnos manda plan=en_prueba');
eq(paramsAlumnos({ plan: 'beneficio' }).plan, 'beneficio', 'paramsAlumnos manda plan=beneficio');
eq(paramsAlumnos({ plan: 'en_cola' }).plan, 'en_cola', 'paramsAlumnos manda plan=en_cola');
eq(paramsAlumnos({ plan: 'raro' }).plan, undefined, 'plan inválido no viaja al backend');
eq(paramsAlumnos().plan, undefined, 'sin plan no viaja (request de siempre)');
eq(conteoPlanDe({ todos: 34, con_plan: 25, vencidos: 7, sin_plan: 9, en_prueba: 4, con_beneficio: 5, en_cola: 2 }, 'todos'), 34, 'conteo de todos');
eq(conteoPlanDe({ todos: 34, con_plan: 25, vencidos: 7, sin_plan: 9, en_prueba: 4, con_beneficio: 5, en_cola: 2 }, 'vencidos'), 7,
    'conteo de vencidos');
eq(conteoPlanDe({ todos: 34, con_plan: 25, vencidos: 7, sin_plan: 9, en_prueba: 4, con_beneficio: 5, en_cola: 2 }, 'en_prueba'), 4,
    'conteo de en prueba');
eq(conteoPlanDe({ todos: 34, con_plan: 25, vencidos: 7, sin_plan: 9, en_prueba: 4, con_beneficio: 5, en_cola: 2 }, 'con_beneficio'), 5,
    'conteo de con beneficio');
eq(conteoPlanDe({ todos: 34, con_plan: 25, vencidos: 7, sin_plan: 9, en_prueba: 4, con_beneficio: 5, en_cola: 2 }, 'en_cola'), 2,
    'conteo de en cola');
eq(conteoPlanDe({ todos: 0, con_plan: 0, vencidos: 0, sin_plan: 0, en_prueba: 0, con_beneficio: 0, en_cola: 0 }, 'todos'), 0,
    '0 real es un conteo válido');
eq(conteoPlanDe(null, 'todos'), null, 'sin conteo aún -> null (no 0)');
eq(conteoPlanDe({}, 'con_plan'), null, 'clave ausente -> null');
eq(conteoPlanDe({}, 'vencidos'), null, 'clave vencidos ausente -> null');
eq(conteoPlanDe({}, 'en_prueba'), null, 'clave en_prueba ausente -> null');
eq(conteoPlanDe({}, 'con_beneficio'), null, 'clave con_beneficio ausente -> null');
eq(conteoPlanDe({}, 'en_cola'), null, 'clave en_cola ausente -> null');
eq(conteoPlanDe({ todos: -1 }, 'todos'), null, 'negativo -> null');
eq(conteoPlanDe({ todos: 'x' }, 'todos'), null, 'no numérico -> null');
eq(etiquetasPlanAlumnos({ todos: 34, con_plan: 25, vencidos: 7, sin_plan: 9, en_prueba: 4, con_beneficio: 5, en_cola: 2 }).map((c) => c.texto),
    ['Todos (34)', 'Con plan (25)', 'Vencidos (7)', 'Sin plan (9)', 'En prueba (4)', 'Con beneficio (5)', 'En cola (2)'],
    'etiquetas con conteo en vivo (En prueba tras Sin plan; Con beneficio y En cola tras la divisoria)');
eq(etiquetasPlanAlumnos(null).map((c) => c.texto),
    ['Todos', 'Con plan', 'Vencidos', 'Sin plan', 'En prueba', 'Con beneficio', 'En cola'],
    'mientras carga: chips SIN número (nunca "0")');
eq(etiquetasPlanAlumnos({ todos: 0, con_plan: 0, vencidos: 0, sin_plan: 0, en_prueba: 0, con_beneficio: 0, en_cola: 0 }).map((c) => c.texto),
    ['Todos (0)', 'Con plan (0)', 'Vencidos (0)', 'Sin plan (0)', 'En prueba (0)', 'Con beneficio (0)', 'En cola (0)'], 'padrón vacío: (0) real');
eq(etiquetasPlanAlumnos(null).map((c) => c.valor),
    ['', 'con', 'vencido', 'sin', 'en_prueba', 'beneficio', 'en_cola'],
    'valores de los chips');
const chipsConteo = etiquetasPlanAlumnos({ todos: 34, con_plan: 25, vencidos: 7, sin_plan: 9, en_prueba: 4, con_beneficio: 5, en_cola: 2 });
const idxSinPlan = chipsConteo.findIndex((c) => c.clave === 'sin_plan');
const idxEnPrueba = chipsConteo.findIndex((c) => c.clave === 'en_prueba');
const idxBeneficio = chipsConteo.findIndex((c) => c.grupo === 'beneficio');
eq(idxEnPrueba, idxSinPlan + 1, 'el chip En prueba va justo después de Sin plan');
ok(idxEnPrueba >= 0 && idxEnPrueba < idxBeneficio,
    'el chip En prueba queda antes del separador de Con beneficio');
eq(chipsConteo[idxEnPrueba].grupo, 'plan', 'En prueba pertenece al grupo plan');
eq(chipsConteo[idxEnPrueba].etiqueta, 'En prueba', 'etiqueta del chip En prueba');
eq(etiquetasPlanAlumnos({ todos: 34, con_plan: 25, vencidos: 7, sin_plan: 9, con_beneficio: 5, en_cola: 2 })
    .find((c) => c.clave === 'en_prueba').texto, 'En prueba',
    'sin conteo en_prueba: se pinta sin número (nunca un 0 inventado)');
eq(etiquetaFiltroPlan('con'), 'Con plan', 'etiqueta del filtro con plan');
eq(etiquetaFiltroPlan('vencido'), 'Vencidos', 'etiqueta del filtro vencidos');
eq(etiquetaFiltroPlan('sin'), 'Sin plan', 'etiqueta del filtro sin plan');
eq(etiquetaFiltroPlan('en_prueba'), 'En prueba', 'etiqueta del filtro en prueba');
eq(etiquetaFiltroPlan(''), 'Todos', 'etiqueta del filtro todos');
eq(etiquetaFiltroPlan('raro'), 'Todos', 'valor inválido -> Todos');
eq(actualizarPlanEnUrl(new URLSearchParams('estado=activo'), 'vencido').get('plan'), 'vencido',
    'cambiar a vencido actualiza ?plan');
const urlPlan = actualizarPlanEnUrl(new URLSearchParams('estado=activo&alta=mes&plan=con'), 'sin');
eq(urlPlan.get('plan'), 'sin', 'cambiar a sin actualiza ?plan');
eq(urlPlan.get('estado'), 'activo', 'conserva estado');
eq(urlPlan.get('alta'), 'mes', 'conserva alta');
eq(actualizarPlanEnUrl(new URLSearchParams('plan=sin&estado=activo'), '').has('plan'), false,
    'Todos quita el parámetro plan');
eq(actualizarPlanEnUrl(new URLSearchParams('plan=con'), 'raro').has('plan'), false,
    'valor inválido deja la URL sin plan (Todos)');
eq(actualizarPlanEnUrl(new URLSearchParams(), 'en_prueba').get('plan'), 'en_prueba',
    'cambiar a En prueba actualiza ?plan');
const cambioPlan = cambioFiltroPlan(new URLSearchParams('plan=con'), 'sin');
eq(cambioPlan.pagina, 1, 'cambiar el chip vuelve a la página 1');
eq(cambioPlan.params.get('plan'), 'sin', 'y actualiza el plan en la URL');
eq(paramsConteoPlan(), { estado: undefined, alta: undefined, excluir_prueba: undefined },
    'conteo por defecto: sin filtros extra');
eq(paramsConteoPlan({ estado: 'activo', excluirPrueba: true, alta: 'mes' }),
    { estado: 'activo', alta: 'mes', excluir_prueba: true },
    'el conteo manda estado, alta y excluir_prueba');
eq(paramsConteoPlan({ alta: 'raro' }).alta, undefined, 'alta inválida no viaja');
ok(!('buscar' in paramsConteoPlan()), 'el conteo NO manda buscar (chips = padrón completo)');
console.log('\n== 14b. Filtro de alta sin migración (tarjeta "Nuevos del mes") ==');
eq(normalizarAlta('mes'), 'mes', 'alta=mes válido (contrato anterior)');
eq(normalizarAlta('mes_sin_migracion'), 'mes_sin_migracion',
    'alta=mes_sin_migracion válido (sin traspasos)');
eq(normalizarAlta(''), '', 'alta vacío -> sin filtro');
eq(normalizarAlta('otro'), '', 'alta inválido -> sin filtro');
eq(paramsAlumnos({ alta: 'mes_sin_migracion' }).alta, 'mes_sin_migracion',
    'paramsAlumnos manda alta=mes_sin_migracion');
eq(paramsAlumnos({ alta: 'mes' }).alta, 'mes', 'paramsAlumnos conserva alta=mes');
eq(paramsConteoPlan({ alta: 'mes_sin_migracion' }).alta, 'mes_sin_migracion',
    'el conteo también respeta alta=mes_sin_migracion (chips = lista)');

console.log('\n== 15. Pantalla: chips, URL, conteo y estilos ==');
const filtrosSrc = readFileSync(new URL('../src/components/FiltrosPlanAlumnos.jsx', import.meta.url), 'utf8');
const queriesSrc = readFileSync(new URL('../src/hooks/queries.js', import.meta.url), 'utf8');
const cssPlanSrc = readFileSync(new URL('../src/pages/admin/alumnosTabla.css', import.meta.url), 'utf8');
const alumnosUtilSrc = readFileSync(new URL('../src/utils/alumnos.js', import.meta.url), 'utf8');
ok(paginaAlumnos.includes("import FiltrosPlanAlumnos from '../../components/FiltrosPlanAlumnos'"),
    'Alumnos importa el componente de chips');
ok(paginaAlumnos.includes("normalizarFiltroPlan(searchParams.get('plan'))"),
    'lee ?plan= normalizado (valor inválido = Todos)');
ok(paginaAlumnos.includes('plan: planFiltro') && paginaAlumnos.includes('useConteoPlanAlumnos({'),
    'el listado manda plan y los chips leen el conteo del endpoint');
ok(paginaAlumnos.includes('estado: estadoFiltro, excluirPrueba, alta: altaFiltro')
    && !/useConteoPlanAlumnos\(\{[\s\S]{0,200}buscar:/.test(paginaAlumnos),
    'el conteo respeta estado/excluirPrueba/alta y NO manda la búsqueda');
// La casilla "Excluir cuentas de prueba" arranca MARCADA: la lista paginada
// (`useAlumnosPaginados`) y los contadores (`useConteoPlanAlumnos`) salen sin
// las cuentas `es_prueba`; al desmarcarla se ven todas, como antes.
ok(paginaAlumnos.includes('const [excluirPrueba, setExcluirPrueba] = useState(true);'),
    'la casilla "Excluir cuentas de prueba" viene marcada por defecto');
ok(paginaAlumnos.includes('porPagina, pagina, buscar: busqueda, estado: estadoFiltro, excluirPrueba,')
    && paginaAlumnos.includes('estado: estadoFiltro, excluirPrueba, alta: altaFiltro,'),
    'la lista y los contadores reciben el MISMO excluirPrueba (arrancan excluyendo)');
ok(paginaAlumnos.includes('<FiltrosPlanAlumnos')
    && paginaAlumnos.indexOf('Excluir cuentas de prueba') < paginaAlumnos.indexOf('<FiltrosPlanAlumnos')
    && paginaAlumnos.indexOf('<FiltrosPlanAlumnos') < paginaAlumnos.indexOf('data-testid="padron-movil"'),
    'los chips van debajo del buscador/checkbox y arriba de la tabla y de la vista móvil');
ok(/<AlumnosMovil[\s\S]{0,180}alumnos=\{alumnos\}/.test(paginaAlumnos),
    'la vista móvil recibe la misma página filtrada (no tiene buscador propio)');
ok(paginaAlumnos.includes('etiquetaFiltroPlan(planFiltro).toLowerCase()'),
    'el pie "Mostrando..." refleja el filtro elegido');
ok(paginaAlumnos.includes('useSuscripcionesHistoricas()')
    && paginaAlumnos.includes('suscripcionesParaMostrar(')
    && paginaAlumnos.includes('useMemo'),
    'Plan activo/Vence combinan activas + históricas para mostrar el último plan de un vencido');
ok(queriesSrc.includes('export function useSuscripcionesHistoricas(')
    && queriesSrc.includes('suscripcionesHistoricas:')
    && queriesSrc.includes("params: { estado: 'vencido' }"),
    'hook de suscripciones históricas (vencidas/inactivas) para el padrón');
ok(filtrosSrc.includes('etiquetasPlanAlumnos(conteo)')
    && filtrosSrc.includes('aria-pressed={activo}')
    && filtrosSrc.includes('data-testid={`filtro-plan-${chip.clave}`}'),
    'chips accesibles con aria-pressed y testid');
ok(alumnosUtilSrc.includes("{ valor: 'en_prueba', clave: 'en_prueba', etiqueta: 'En prueba', grupo: 'plan' }"),
    'chip En prueba definido con valor/clave/etiqueta/grupo pedidos');
ok(filtrosSrc.includes("chip.grupo === 'beneficio'")
    && filtrosSrc.includes("chips[indice - 1].grupo !== 'beneficio'"),
    'la divisoria sigue pintándose entre el último chip de plan (En prueba) y Con beneficio');
ok(filtrosSrc.includes('chip.texto'),
    'el componente usa el texto con conteo o sin conteo calculado por etiquetasPlanAlumnos');
ok(queriesSrc.includes('export function useConteoPlanAlumnos(')
    && queriesSrc.includes("'/api/v1/usuarios/conteo-plan'"),
    'hook useConteoPlanAlumnos llama al endpoint nuevo');
ok(queriesSrc.includes('conteoPlanAlumnos: (estado, excluirPrueba, alta)')
    && queriesSrc.includes("['usuarios', 'alumnos', 'conteo-plan'"),
    'la clave del conteo incluye estado/excluirPrueba/alta y cuelga de usuarios');
ok(queriesSrc.includes('excluirPrueba, alta, plan') && queriesSrc.includes("plan || ''"),
    'useAlumnosPaginados manda plan en los params y en la clave');
const bloqueConteo = queriesSrc.slice(
    queriesSrc.indexOf('export function useConteoPlanAlumnos('),
    queriesSrc.indexOf('export function useSuscripcionesActivas('),
);
ok(bloqueConteo.length > 0 && !bloqueConteo.includes('placeholderData'),
    'el conteo no usa placeholderData: chips sin número mientras carga');
ok(/useInvalidarColas\(\)[\s\S]{0,1200}invalidateQueries\(\{ queryKey: \['usuarios'\] \}\)/.test(queriesSrc),
    'aprobar/rechazar invalida el padrón y su conteo');
ok(cssPlanSrc.includes('.ub-planfiltro.activo')
    && /background-color:\s*#f97316 !important/.test(cssPlanSrc)
    && /color:\s*#09090b !important/.test(cssPlanSrc),
    'chip activo naranja #f97316 con texto oscuro en negrita');
ok(cssPlanSrc.includes('min-height: 44px') && cssPlanSrc.includes('overflow-x: auto'),
    'chips táctiles (44 px) en una fila con scroll horizontal');
ok(/\.ub-planfiltro\s*\{[^}]*border:\s*2px solid #9a9aa6/.test(cssPlanSrc),
    'chip inactivo con borde gris igual que la tabla');
ok(!filtrosSrc.includes('window.confirm') && !/[\u{1F300}-\u{1FAFF}]/u.test(filtrosSrc),
    'sin emojis en los chips');

console.log('\n== 16. Columna "Correo" de invitación (plan=en_prueba) y estado plan vencido ==');
const AMBAR = 'bg-amber-100 text-amber-800';
eq(columnaInvitacionVisible('en_prueba'), true, 'la columna Correo se muestra con plan=en_prueba');
for (const otro of ['', null, undefined, 'con', 'vencido', 'sin', 'beneficio', 'en_cola']) {
    eq(columnaInvitacionVisible(otro), false, `sin plan=en_prueba no hay columna (${JSON.stringify(otro)})`);
}
eq(etiquetaInvitacionPrueba('prueba_clase_manual'), 'Recordatorio de clase de prueba',
    'etiqueta del recordatorio de clase de prueba');
eq(etiquetaInvitacionPrueba('prueba_plan_manual'), 'Invitación a contratar plan',
    'etiqueta de la invitación a contratar plan');
eq(etiquetaInvitacionPrueba('otro'), 'Invitación de prueba', 'tipo desconocido no rompe');

// Estado del botón: el día se calcula en America/Santiago (día chileno).
const ahoraMediodia = new Date('2026-12-18T15:00:00Z');   // 12:00 CLT del 18/12
eq(estadoBotonInvitacion(null), { enviadoHoy: false, deshabilitado: false, texto: 'Enviar', nota: '' },
    'sin envío previo: botón habilitado "Enviar"');
eq(estadoBotonInvitacion('no-es-fecha'), { enviadoHoy: false, deshabilitado: false, texto: 'Enviar', nota: '' },
    'fecha ilegible: botón habilitado (no se bloquea para siempre)');
eq(estadoBotonInvitacion('2026-12-18T13:05:00Z', { ahora: ahoraMediodia }),
    { enviadoHoy: true, deshabilitado: true, texto: 'Enviado hoy 10:05', nota: '' },
    'enviado HOY (Chile): botón deshabilitado con "Enviado hoy HH:MM"');
eq(estadoBotonInvitacion('2026-12-17T15:00:00Z', { ahora: ahoraMediodia }),
    { enviadoHoy: false, deshabilitado: false, texto: 'Enviar', nota: 'Último envío: 17/12' },
    'enviado otro día: botón reactivado con la nota "Último envío: dd/mm"');
// Borde de medianoche: 01:00 UTC del 18 = 22:00 CLT del 17; "ahora" 02:00 UTC del 18 = 23:00 CLT del 17.
eq(estadoBotonInvitacion('2026-12-18T01:00:00Z', { ahora: new Date('2026-12-18T02:00:00Z') }),
    { enviadoHoy: true, deshabilitado: true, texto: 'Enviado hoy 22:00', nota: '' },
    'un envío de las 22:00 CLT cuenta como HOY aunque en UTC ya sea mañana');
eq(estadoBotonInvitacion('2026-12-18T01:00:00Z', { ahora: new Date('2026-12-18T04:00:00Z') }),
    { enviadoHoy: false, deshabilitado: false, texto: 'Enviar', nota: 'Último envío: 17/12' },
    'al día siguiente (Chile) el botón se reactiva con la fecha del envío');

// Estado "plan vencido" en la TABLA (badgeEstadoTabla); la tarjeta móvil usa la MISMA regla.
eq(badgeEstadoTabla({ estado: 'activo' }), { texto: 'activo', clase: 'bg-green-100 text-green-800' },
    'activo sin plan vencido: verde de siempre');
eq(badgeEstadoTabla({ estado: 'activo', plan_vencido: true }),
    { texto: 'plan vencido', clase: AMBAR },
    'activo con plan vencido: muestra "plan vencido" en ámbar (aviso)');
eq(badgeEstadoTabla({ estado: 'baja', plan_vencido: true }),
    { texto: 'dado de baja', clase: 'bg-zinc-700 text-zinc-300' },
    'una baja sigue mostrando "dado de baja" aunque tuviera plan vencido');
eq(badgeEstadoTabla({ estado: 'pendiente_activacion', plan_vencido: true }),
    { texto: 'pendiente', clase: AMBAR },
    'pendiente_activacion conserva su badge');
eq(badgeEstadoTabla({ estado: 'activo', plan_vencido: true, baja_programada_en: '2026-12-31T23:59:59-03:00' }),
    { texto: 'baja programada', clase: AMBAR },
    'con baja programada se conserva la prioridad de "baja programada"');
eq(badgeEstado({ estado: 'activo', plan_vencido: true }),
    { texto: 'activo', clase: 'bg-green-100 text-green-800' },
    'badgeEstado (vista móvil) NO cambia: sigue mostrando el estado de la cuenta');

// Contrato de pantalla: columna, modal, iframe sandbox y mensajes de error.
ok(paginaAlumnos.includes("import ModalInvitacionPrueba from '../../components/ModalInvitacionPrueba'"),
    'Alumnos importa el modal de invitación');
ok(paginaAlumnos.includes('badgeEstadoTabla(alumno)'),
    'la columna Estado de la tabla usa badgeEstadoTabla');
ok(paginaAlumnos.includes('estadoBotonInvitacion(alumno.ultimo_envio_invitacion)'),
    'el botón de la fila usa ultimo_envio_invitacion');
ok(paginaAlumnos.includes('colSpan={columnaInvitacionVisible(planFiltro) ? 9 : 8}'),
    'la fila vacía ajusta el colSpan a la columna condicional');
ok(paginaAlumnos.includes('<ModalInvitacionPrueba')
    && paginaAlumnos.includes("onEnviado={() => qc.invalidateQueries({ queryKey: ['usuarios'] })}"),
    'al enviar se refresca el padrón (botón "Enviado hoy HH:MM")');
const modalSrc = readFileSync(
    new URL('../src/components/ModalInvitacionPrueba.jsx', import.meta.url), 'utf8');
ok(modalSrc.includes('/invitacion/vista-previa`'),
    'el modal pide la vista previa al endpoint solo-admin');
ok(modalSrc.includes('sandbox=""') && modalSrc.includes('srcDoc={preview.html'),
    'el HTML del correo se muestra en iframe sandbox con srcdoc');
ok(!modalSrc.includes('dangerouslySetInnerHTML') && !paginaAlumnos.includes('dangerouslySetInnerHTML'),
    'nunca se usa dangerouslySetInnerHTML');
ok(modalSrc.includes('etiquetaInvitacionPrueba(preview.tipo)'),
    'la ventana indica cuál de los dos correos es');
ok(modalSrc.includes('data?.exito') && modalSrc.includes('detalle_error')
    && modalSrc.includes('setErrorEnvio'),
    'si el envío falla se muestra el error y no se marca como enviado');
ok(modalSrc.includes('Enviado hoy') || modalSrc.includes('estadoBoton.texto'),
    'el botón del modal refleja el estado (Enviar / Enviado hoy HH:MM)');

console.log('\n== 17. Tarjeta móvil: vigencia del plan y línea de vencimiento ==');
// La tarjeta cerrada muestra "plan vencido" (badgeEstadoTabla) y la fecha de vencimiento
// con la MISMA regla de la columna "Vence" y de `suscripcionVigenteHoy`.
const DIA_HOY = hoyChileStr();
const diaRelativo = (dias) => {
    const [anio, mes, dia] = DIA_HOY.split('-').map(Number);
    return new Date(Date.UTC(anio, mes - 1, dia + dias)).toISOString().slice(0, 10);
};
const tarjetaDe = (suscripcion, alumnoExtra = {}) => resumenTarjeta({
    alumno: { id: 40, nombre: 'Alumno Prueba', estado: 'activo', ...alumnoExtra },
    suscripciones: suscripcion
        ? [{ id: 70, usuario_id: 40, plan_id: 5, creditos_disponibles: 3, ...suscripcion }]
        : [],
    planes: [{ id: 5, nombre: 'Plan Mensual' }],
});
eq(vencimientoDe(null), { hay: false, texto: null, tono: null },
    'sin suscripción: no se muestra línea de vencimiento');
eq(tarjetaDe({ fecha_expiracion: diaRelativo(7) }).vence,
    { hay: true, texto: `Vence ${fechaVenceTexto(diaRelativo(7))}`, tono: 'normal' },
    'plan vigente: "Vence DD-MM-AAAA" en gris (tono normal)');
eq(tarjetaDe({ fecha_expiracion: diaRelativo(0) }).vence,
    { hay: true, texto: 'Vence hoy', tono: 'aviso' },
    'vence hoy: todavía vigente, aviso en ámbar');
eq(tarjetaDe({ fecha_expiracion: diaRelativo(2) }).vence,
    { hay: true, texto: 'Vence en 2 días', tono: 'aviso' },
    'vence en 2 días: aviso en ámbar');
const tarjetaVencida = tarjetaDe({ fecha_expiracion: diaRelativo(-1) }, { plan_vencido: true });
eq(tarjetaVencida.vence,
    { hay: true, texto: `Venció ${fechaVenceTexto(diaRelativo(-1))}`, tono: 'aviso' },
    'vencido ayer: "Venció DD-MM-AAAA" en ámbar');
eq(tarjetaVencida.estado.texto, 'plan vencido',
    'vencido ayer: la tarjeta muestra "plan vencido" (badgeEstadoTabla)');
eq(tarjetaDe({ fecha_expiracion: diaRelativo(-1) }, {
    plan_vencido: true, baja_programada_en: '2026-12-31T23:59:59-03:00',
}).estado.texto, 'baja programada',
    'la baja programada conserva su prioridad sobre "plan vencido"');
eq(tarjetaDe(null).vence.hay, false, 'sin suscripción la tarjeta no pinta la línea');
ok(!/[\u{1F300}-\u{1FAFF}]/u.test(modalSrc),
    'sin emojis en el modal de invitación');

console.log('\n' + (fallos === 0 ? 'TODO OK' : `${fallos} FALLO(S)`));

process.exit(fallos === 0 ? 0 : 1);

