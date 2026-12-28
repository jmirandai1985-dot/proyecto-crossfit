import { test, expect } from '@playwright/test';
import { creds, login, tokenDe } from '../helpers.js';

// ─── Selección determinista de la clase a reservar ───────────────────────────
// La grilla del Inicio (`GrillaReservaClases` + `utils/grillaReserva`) pinta los
// próximos 7 días (HOY + 6) y DEDUPLICA las filas por
// (disciplina, hora_inicio, hora_fin): la fila muestra la primera clase de cada
// grupo. Por eso la clase se elige por GRUPO (fecha + esos tres campos) y no por
// id, y se exige que TODO el grupo tenga cupo y que el alumno no tenga ninguna
// reserva viva ahí: así la fila que se pinte siempre es reservable.
const DIAS_GRILLA = 7;
const FRANJA_MANANA_HASTA = 14;
// Mismos estados de cancelación que el backend (`shared/estados.py` →
// ESTADOS_CANCELADA): una reserva en estos estados no bloquea volver a reservar.
const ESTADOS_CANCELADA = new Set(['cancelled', 'cancelada', 'cancelada_por_suspension', 'cancelada_por_anulacion']);

// Día de HOY en el calendario chileno (mismo criterio que el Dashboard:
// `hoyChileStr`), independiente de la zona horaria del navegador.
function hoyChile() {
  return new Intl.DateTimeFormat('en-CA', {
    timeZone: 'America/Santiago',
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
  }).format(new Date());
}

// Contexto API SIN cookies, para hablar como OTRO usuario que el del navegador.
//
// Por qué hace falta: el fixture `request` comparte el cookie jar con el
// contexto del navegador, y ahí vive la cookie httpOnly `access_token` del
// ALUMNO. El backend da prioridad a la cookie sobre el header Bearer
// (`app/core/dependencies.py::get_current_user`: "si la cookie está presente,
// manda ella") y además exige CSRF en mutaciones autenticadas por cookie. Con
// el fixture `request`, el PUT de asistencia con el Bearer del admin viajaba
// con la cookie del alumno y respondía:
//   403 {"detail":"CSRF: falta el header X-CSRF-Token o no coincide con la cookie"}
// Mismo patrón que `apiNueva()` de pago-membresia.spec.js.
async function apiSinCookies(playwright) {
  return playwright.request.newContext({
    baseURL: process.env.E2E_BASE_URL || 'http://localhost',
    storageState: { cookies: [], origins: [] },
  });
}

// Token del staff en un contexto APARTE y descartable: el propio login responde
// con Set-Cookie `access_token`, y el APIRequestContext guarda esa cookie y la
// reenvía en los requests siguientes (con lo que la mutación pasaría a ser "por
// cookie" y exigiría CSRF). Por eso se pide el token acá y se usa en un contexto
// que nunca se logueó (sólo Bearer, sin cookies).
async function tokenStaff(playwright, admin) {
  const api = await apiSinCookies(playwright);
  try {
    const res = await api.post('/api/v1/auth/login', {
      data: { correo: admin.email, password: admin.password },
    });
    expect(res.ok(), 'login del admin para marcar asistencia').toBeTruthy();
    const token = (await res.json()).access_token;
    if (!token) {
      console.log(`[E2E] login del admin sin access_token: ${res.status()} ${await res.text()}`);
    }
    return token;
  } finally {
    await api.dispose();
  }
}

// Próximos días que muestra la grilla (`getProximosDias`: HOY + 6, anclados a
// mediodía UTC para que sumar días no se corra por la zona horaria).
function proximosDiasGrilla() {
  const base = new Date(`${hoyChile()}T12:00:00Z`);
  const dias = [];
  for (let i = 0; i < DIAS_GRILLA; i += 1) {
    const d = new Date(base.getTime() + i * 24 * 60 * 60 * 1000);
    dias.push({ fecha: d.toISOString().slice(0, 10), diaNum: d.getUTCDate() });
  }
  return dias;
}

// Clave de la FILA de la grilla. Un día puede tener clases distintas que
// comparten disciplina y horario (la grilla muestra una sola fila por grupo).
function claveGrupo(fecha, clase) {
  return [
    fecha,
    clase.disciplina_nombre || '',
    clase.hora_inicio || '',
    clase.hora_fin || '',
  ].join('|');
}

// Elige por API (GET /clases + GET /reservas, SÓLO lectura) una fila futura con
// cupo disponible donde el alumno no tenga reserva activa. Devuelve null si no
// hay ninguna (el test lo reporta en vez de fallar con un 400 del backend).
async function elegirFilaReservable(request, auth) {
  const dias = proximosDiasGrilla();
  const hoy = dias[0].fecha;
  const hasta = dias[dias.length - 1].fecha;

  const resClases = await request.get(
    `/api/v1/clases/?fecha_desde=${hoy}&fecha_hasta=${hasta}&limit=500`,
    { headers: auth },
  );
  expect(resClases.ok(), 'GET /clases del rango que muestra la grilla').toBeTruthy();
  const clases = (await resClases.json()) || [];

  const resReservas = await request.get('/api/v1/reservas', { headers: auth });
  expect(resReservas.ok(), 'GET /reservas del alumno').toBeTruthy();
  const reservas = (await resReservas.json()) || [];

  const clasesReservadas = new Set();
  const gruposReservados = new Set();
  reservas.forEach((r) => {
    if (ESTADOS_CANCELADA.has(r.estado)) return;
    clasesReservadas.add(r.clase_id);
    if (r.clase_fecha) gruposReservados.add(claveGrupo(r.clase_fecha, r));
  });

  const grupos = new Map();
  clases.forEach((clase) => {
    const fecha = clase.fecha || clase.fecha_clase;
    // Sólo días FUTUROS: hoy ya pasó (o está pasando) y no sirve para el flujo.
    if (!fecha || fecha <= hoy || clase.cancelada) return;
    const id = claveGrupo(fecha, clase);
    const grupo = grupos.get(id) || {
      id,
      fecha,
      diaNum: Number(fecha.slice(8, 10)),
      disciplina_nombre: clase.disciplina_nombre || '',
      hora_inicio: clase.hora_inicio || '',
      hora_fin: clase.hora_fin || '',
      reservable: true,
    };
    const sinTope = clase.cupo_maximo === null || clase.cupo_maximo === undefined;
    const hayCupo = sinTope
      || (clase.cupo_maximo || 0) > (clase.asistentes_confirmados || 0);
    // La fila sirve sólo si TODAS sus clases tienen cupo y ninguna está reservada.
    grupo.reservable = grupo.reservable && hayCupo && !clasesReservadas.has(clase.id);
    grupos.set(id, grupo);
  });

  const candidatas = [...grupos.values()]
    .filter((g) => g.reservable && !gruposReservados.has(g.id))
    .sort((a, b) => `${a.fecha}T${a.hora_inicio}`.localeCompare(`${b.fecha}T${b.hora_inicio}`));
  return candidatas[0] || null;
}

// Flujo: alumno reserva una clase disponible (UI), confirma que aparece en
// "Mis reservas" y se le marca la asistencia con el endpoint de check-in que ya
// usa el panel de Asistencia (staff). Se usa ese endpoint (en vez del QR del
// alumno) porque el check-in por QR sólo marca cuando la clase está en su
// ventana de check-in (-120 min a fin) y no es determinístico para un test automatizado.
test('alumno reserva clase, la ve en Mis reservas y se le marca asistencia', async ({ page, request, playwright }) => {
  const { alumno, admin } = creds();

  // 1. Login del alumno por UI.
  await login(page, alumno);
  await expect(page).toHaveURL(/\/alumno\/dashboard/);

  // Token del alumno para verificar contra los endpoints reales (mismo origen).
  const token = await tokenDe(page);
  const auth = { Authorization: `Bearer ${token}` };

  // Reservas ANTES (para detectar la nueva sin depender de datos previos).
  const antesRes = await request.get('/api/v1/reservas', { headers: auth });
  expect(antesRes.ok()).toBeTruthy();
  const idsAntes = new Set(((await antesRes.json()) || []).map((r) => r.id));

  // 2. Elegir una clase FUTURA con cupo y SIN reserva activa del alumno. La
  //    elección se hace por API (sólo GET: no escribe nada) y no asumiendo que
  //    la primera clase de mañana está libre: el alumno de TEST acumula reservas
  //    de corridas anteriores y el backend responde "El alumno ya tiene una
  //    reserva activa para esta clase".
  const fila = await elegirFilaReservable(request, auth);
  expect(
    fila,
    'debería haber una clase futura (próximos 7 días) con cupo y sin reserva activa del alumno',
  ).toBeTruthy();

  const botonDia = page.locator('button').filter({
    has: page.locator('span.block.text-lg', {
      hasText: new RegExp(`^${fila.diaNum}$`),
    }),
  }).first();
  await botonDia.waitFor({ state: 'visible', timeout: 45_000 });
  // La grilla abre sola el primer día con clases: si el día elegido YA está
  // abierto, volver a tocarlo lo cerraría (y las franjas desaparecerían).
  const yaAbierto = await botonDia.locator('span:has-text("abierto")').count();
  if (!yaAbierto) {
    await botonDia.click();
  }

  // Las secciones MAÑANA/TARDE arrancan colapsadas: hay que abrir la franja de la
  // clase elegida (misma regla que `separarClasesPorFranja`: hora < 14 es MAÑANA).
  const horaElegida = parseInt((fila.hora_inicio || '00:00').split(':')[0], 10);
  const esManana = horaElegida < FRANJA_MANANA_HASTA;
  const seccion = page.getByRole('button', { name: esManana ? /MAÑANA/ : /TARDE/ }).first();
  await seccion.waitFor({ state: 'visible', timeout: 20_000 });
  await seccion.click();

  // Fila de la grilla de ESCRITORIO (la tabla con el botón Reservar), identificada
  // por disciplina + hora de inicio: es la misma fila que se eligió por API.
  let filaGrilla = page.locator('tr').filter({
    has: page.getByRole('button', { name: /^(Reservar|Lleno)$/ }),
  });
  if (fila.disciplina_nombre) {
    filaGrilla = filaGrilla.filter({ hasText: fila.disciplina_nombre });
  }
  const reservar = filaGrilla
    .filter({ hasText: fila.hora_inicio })
    .first()
    .getByRole('button', { name: 'Reservar' });
  await reservar.waitFor({ state: 'visible', timeout: 20_000 });
  await reservar.click();

  await expect(page.getByRole('button', { name: /Confirmar Reserva/ })).toBeVisible();
  await page.getByRole('button', { name: /Confirmar Reserva/ }).click();

  // 3. La reserva nueva se refleja en GET /reservas. Se espera por polling porque
  //    durante el submit el botón pasa a "Reservando..." (ya no matchea
  //    "Confirmar Reserva") y un `toBeHidden` pasaría antes de que el POST termine.
  let nueva;
  await expect.poll(async () => {
    const res = await request.get('/api/v1/reservas', { headers: auth });
    const data = await res.json();
    const lista = Array.isArray(data) ? data : [];
    nueva = lista.find((r) => !idsAntes.has(r.id));
    return Boolean(nueva);
  }, { timeout: 20_000, message: 'la reserva nueva debería reflejarse en GET /reservas' }).toBe(true);

  // La reserva quedó confirmada (el estado crudo es 'confirmada'; `estado_visible`
  // puede ser 'reservada' o 'falto' según si la clase de hoy ya pasó, así que no se
  // aserta un valor fijo).
  expect(nueva.estado).toBe('confirmada');

  // La reserva nueva es la de la FILA ELEGIDA (misma fecha, hora y disciplina), no
  // "cualquier reserva nueva" del alumno: la elección se hizo por API antes de
  // tocar la UI y la grilla respeta ese mismo grupo disciplina + horario.
  expect(nueva.clase_fecha).toBe(fila.fecha);
  expect(nueva.hora_inicio).toBe(fila.hora_inicio);
  if (fila.disciplina_nombre) {
    expect(nueva.disciplina_nombre).toBe(fila.disciplina_nombre);
  }

  // 4. Confirmar que aparece en el "Historial de Reservas" (UI). Se usa el encabezado
  //    de la tarjeta (h3 "🏋️ <disciplina>") y no getByText, porque el chip del filtro
  //    de disciplinas también contiene el nombre y puede estar oculto.
  await page.locator('nav').getByRole('link', { name: 'Historial de Reservas' }).click();
  await expect(page).toHaveURL(/\/alumno\/mis-reservas/);
  await expect(
    page.getByRole('heading', { name: nueva.disciplina_nombre || 'Clase' }).first()
  ).toBeVisible();

  // 5. Marcar asistencia con el endpoint de check-in del panel (staff/admin,
  //    determinístico: el admin no tiene la restricción de "mismo día" del coach).
  //    El staff se autentica en un contexto SIN cookies: si viajara la cookie del
  //    alumno, el backend autenticaría como alumno y la mutación exigiría CSRF
  //    (ver `apiSinCookies`).
  const adminToken = await tokenStaff(playwright, admin);
  // Contexto NUEVO (nunca logueado): viaja sólo el Bearer, sin cookie de sesión,
  // así que la mutación no pasa por la vía cookie y no exige CSRF.
  const apiStaff = await apiSinCookies(playwright);
  try {
    const marca = await apiStaff.put(`/api/v1/reservas/${nueva.id}/asistencia`, {
      headers: { Authorization: `Bearer ${adminToken}`, 'Content-Type': 'application/json' },
      data: { asistio: true },
    });
    if (!marca.ok()) {
      // Diagnóstico: antes, una falla del PUT no imprimía nada.
      console.log(
        `[E2E] PUT /reservas/${nueva.id}/asistencia -> ${marca.status()} ${await marca.text()}`,
      );
    }
    expect(marca.ok(), 'marcar asistencia de la reserva').toBeTruthy();
    expect((await marca.json()).asistio).toBe(true);
  } finally {
    await apiStaff.dispose();
  }

  // 6. Verificación: la reserva queda con `asistio === true`.
  const trasMarca = await request.get('/api/v1/reservas', { headers: auth });
  const marcada = ((await trasMarca.json()) || []).find((r) => r.id === nueva.id);
  expect(marcada.asistio).toBe(true);

  // 7. Limpieza best-effort: cancelar la reserva creada para no acumular datos en
  //    corridas repetidas (restaura el cupo/crédito). No falla el test si no corre.
  //    Se hace con un contexto SIN cookies y el Bearer del alumno: con la cookie,
  //    el DELETE es una mutación autenticada por cookie y exige CSRF, así que
  //    quedaba en 403 y la reserva se acumulaba entre corridas.
  const apiAlumno = await apiSinCookies(playwright);
  try {
    const borrado = await apiAlumno.delete(`/api/v1/reservas/${nueva.id}`, { headers: auth });
    if (!borrado.ok()) {
      console.log(
        `[E2E] DELETE /reservas/${nueva.id} -> ${borrado.status()} ${await borrado.text()}`,
      );
    }
  } catch (error) {
    // best-effort: la corrida siguiente puede chocar con "ya reservada"; ver README.
    console.log(`[E2E] DELETE /reservas/${nueva.id} falló: ${error.message}`);
  } finally {
    await apiAlumno.dispose();
  }
});

// Regresión Bloque 3: en el teléfono "Agendar Reserva" tiene que mostrar la
// grilla MÓVIL (selector de día + tarjetas + Reservar), la misma del Inicio, y
// NO la tabla de escritorio apretada. No reserva nada: sólo verifica qué UI se
// monta a 390px, así que no ensucia los datos.
test('agendar reserva en mobile muestra las tarjetas y no la tabla', async ({ page }) => {
  // Viewport de teléfono (iPhone 12/13): dispara el switch `md:hidden` (<768px).
  await page.setViewportSize({ width: 390, height: 844 });

  await login(page, creds().alumno);
  await expect(page).toHaveURL(/\/alumno\/dashboard/);

  // La pestaña del bug, abierta por URL directa.
  await page.goto('/alumno/agendar-reserva');
  await expect(page).toHaveURL(/\/alumno\/agendar-reserva/);

  // 1. Se ve la grilla móvil compartida: selector de día + al menos una tarjeta.
  const grillaMobile = page.getByTestId('ub-clases-mobile');
  await expect(grillaMobile).toBeVisible({ timeout: 45_000 });
  await expect(grillaMobile.getByRole('tablist', { name: 'Elige el día' })).toBeVisible();
  await expect(grillaMobile.getByTestId('ub-clase').first()).toBeVisible();

  // 2. Cada tarjeta ofrece su botón Reservar (o Lleno si no quedan cupos).
  await expect(
    grillaMobile.getByRole('button', { name: /Reservar|Lleno/ }).first()
  ).toBeVisible();

  // 3. La versión de escritorio queda en el DOM bajo `hidden md:block`: su tabla
  //    y su título no pueden verse en el teléfono.
  await expect(page.locator('table:visible')).toHaveCount(0);
  await expect(
    page.getByRole('heading', { name: /CLASES DISPONIBLES — PRÓXIMOS 7 DÍAS/ })
  ).toBeHidden();
});

