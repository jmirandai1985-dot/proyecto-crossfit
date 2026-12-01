// ESCENARIO G15 — Pago de MEMBRESÍA por Checkout Pro (pago ÚNICO del alumno).
//
// Complementa a G9, que cubre la suscripción RECURRENTE (apagada por diseño con
// `MP_SUSCRIPCION_RECURRENTE_HABILITADA`) y el webhook firmado. Acá se mide el
// camino que el alumno sí puede usar hoy:
//
//  a) "disponibilidad" — GET /api/v1/pagos/disponibilidad con el token de un
//     alumno: el interruptor maestro que el front consulta antes de mostrar
//     "Pagar con Mercado Pago". Responde 200 `{habilitado:true}`; no está
//     detrás de `require_full_access` ni expone credenciales ni el modo.
//  b) "membresia" — POST /api/v1/pagos/membresia `{plan_id}` con un alumno del
//     seed con plan de pago. El backend crea la solicitud OCULTA (`iniciado`) +
//     el pago (`iniciado`) + la preferencia en MP y devuelve `init_point`.
//     Después se comprueba con GET /pagos/{pago_id} y GET /planes/{plan_id} que
//     el cobro quedó ABIERTO (nunca `aprobado`), ligado a la solicitud del plan
//     (`referencia_tipo='solicitud_plan'`) y por un monto >= precio del plan
//     (el total es plan + matrícula si el box la cobra).
//
// Requisitos del entorno de TEST (si faltan, este escenario NO puede pasar):
//   · `MERCADOPAGO_HABILITADO=true` + credenciales en el backend que se prueba:
//     con la bandera apagada los POST responden 503 "usa transferencia" y el
//     umbral `g15_503: count==0` lo reporta (mismo criterio que G9 con el
//     secreto del webhook).
//   · seed fresco: el alumno elegido NO puede tener una solicitud `pending`
//     (400 "Ya tienes una solicitud pendiente") ni un checkout `iniciado` de
//     hace menos de 5 min (400 "pago en curso"). Por eso se excluyen los
//     alumnos con solicitud pendiente del seed y se usa un alumno DISTINTO por
//     VU (`n_g15`, default 1).
//   · `plan_pago_id` activo y con precio > 0.
//
// ⚠️ NO se paga nada: sólo se crea la preferencia en el sandbox de Mercado Pago
// (el mismo efecto que un clic real en "Pagar con tarjeta"). El checkout no se
// abre y el escenario no habla con MP por su cuenta.
import http from 'k6/http';
import { check } from 'k6';
import exec from 'k6/execution';
import { Counter } from 'k6/metrics';
import { tokens } from './lib/tokens.js';
import { PLAN_PAGO_ID, solicitudes } from './lib/config.js';
import {
  ALUMNO_G9,
  BASE_URL,
  N_G15,
  N_G15_DISPONIBILIDAD,
  headersAlumno,
} from './lib/config_flujos.js';

const dispHabilitado = new Counter('g15_disp_habilitado');
const pago200 = new Counter('g15_pago_200');
const initPointHttps = new Counter('g15_pago_init_point_https');
const pagoAbierto = new Counter('g15_pago_abierto');
const noDisponible503 = new Counter('g15_503');
const err5xx = new Counter('g15_5xx');
const otros = new Counter('g15_otros');

// Alumnos elegibles para el POST: token válido, plan de pago y SIN solicitud
// `pending` (esas las aprueba G8 y bloquean el checkout con 400). El alumno de
// G9 queda fuera: su pago lo siembra el seed y su historia es otra.
// `tokens.json` repite cada alumno por grupo (`alumno`/`conc`): se deduplica,
// porque dos VUs con el mismo alumno chocarían con el guard de "pago en curso".
const idsConSolicitud = new Set(
  (Array.isArray(solicitudes) ? solicitudes : []).map((s) => s.alumno_id)
);
const idAlumnoG9 = ALUMNO_G9 && ALUMNO_G9.alumno_id;
const vistos = new Set();
export const ALUMNOS = (Array.isArray(tokens) ? tokens : []).filter((t) => {
  if (!t || !t.token) return false;
  if (idsConSolicitud.has(t.alumno_id)) return false;
  if (t.alumno_id === idAlumnoG9) return false;
  if (vistos.has(t.alumno_id)) return false;
  vistos.add(t.alumno_id);
  return true;
});

const VUS = Math.min(N_G15, ALUMNOS.length) || 1;

export const options = {
  scenarios: {
    disponibilidad: {
      executor: 'per-vu-iterations',
      exec: 'disponibilidad',
      vus: 1,
      iterations: N_G15_DISPONIBILIDAD,
      maxDuration: '1m',
    },
    membresia: {
      executor: 'per-vu-iterations',
      exec: 'membresia',
      vus: VUS,
      iterations: 1,
      // Después de las lecturas del interruptor.
      startTime: '5s',
      maxDuration: '2m',
    },
  },
  thresholds: {
    // Cero 5xx y cero 503: el 503 es el fail-closed de la bandera apagada y es
    // justo lo que este escenario NO quiere medir (ver cabecera).
    g15_5xx: ['count==0'],
    g15_503: ['count==0'],
    g15_otros: ['count==0'],
    // El botón tiene que estar disponible en TODAS las lecturas.
    g15_disp_habilitado: [`count>=${N_G15_DISPONIBILIDAD}`],
    // Y cada VU tiene que dejar su checkout creado y abierto.
    g15_pago_200: [`count>=${VUS}`],
    g15_pago_init_point_https: [`count>=${VUS}`],
    g15_pago_abierto: [`count>=${VUS}`],
  },
};

function exigirAlumnos() {
  if (!ALUMNOS.length) {
    throw new Error('tokens.json no tiene alumnos elegibles para G15 '
      + '(corre `_seed_load_test.py`; ver FLUJOS_NUEVOS.md)');
  }
}

export function disponibilidad() {
  exigirAlumnos();
  const alumno = ALUMNOS[0];
  const res = http.get(`${BASE_URL}/api/v1/pagos/disponibilidad`, {
    headers: headersAlumno(alumno.token),
    tags: { name: 'pagos_disponibilidad' },
  });

  let habilitado = null;
  try {
    habilitado = JSON.parse(res.body).habilitado;
  } catch (e) {
    habilitado = null;
  }

  if (res.status === 200 && habilitado === true) dispHabilitado.add(1);
  else if (res.status === 503) noDisponible503.add(1);
  else if (res.status >= 500) err5xx.add(1);
  else otros.add(1);

  if (res.status !== 200) {
    console.log(`FALLO disponibilidad status=${res.status} `
      + `body=${String(res.body || '').slice(0, 300)}`);
  } else if (habilitado !== true) {
    // 200 con `habilitado:false` = MERCADOPAGO_HABILITADO apagado en el backend.
    console.log('FALLO disponibilidad: habilitado=false '
      + '(enciende MERCADOPAGO_HABILITADO en backend/.env.test)');
  }

  check(res, {
    '200 con habilitado=true': (r) => r.status === 200 && habilitado === true,
    'sin 5xx': (r) => r.status < 500,
    'sin 503 (el pago online está encendido)': (r) => r.status !== 503,
  });
}

export function membresia() {
  exigirAlumnos();
  if (!PLAN_PAGO_ID) {
    throw new Error('Falta plan_pago_id en load_config.json (ver FLUJOS_NUEVOS.md)');
  }
  const alumno = ALUMNOS[exec.scenario.iterationInTest % ALUMNOS.length];

  const res = http.post(
    `${BASE_URL}/api/v1/pagos/membresia`,
    JSON.stringify({ plan_id: PLAN_PAGO_ID }),
    { headers: headersAlumno(alumno.token), tags: { name: 'pago_membresia' } }
  );

  let body = {};
  try {
    body = JSON.parse(res.body) || {};
  } catch (e) {
    body = {};
  }
  const pagoId = body.pago_id;
  const initPoint = body.init_point;
  const montoPost = body.monto_clp;

  if (res.status === 200) pago200.add(1);
  else if (res.status === 503) noDisponible503.add(1);
  else if (res.status >= 500) err5xx.add(1);
  else otros.add(1);

  const esHttps = typeof initPoint === 'string'
    && initPoint.indexOf('https://') === 0;
  if (esHttps) initPointHttps.add(1);

  if (res.status !== 200) {
    // 400 = seed no fresco (solicitud/pago en curso), 403 = plan "Prueba",
    // 429 = rate limit. Se loguea el body para no adivinar.
    console.log(`FALLO pago membresía status=${res.status} `
      + `alumno=${alumno.alumno_id} body=${String(res.body || '').slice(0, 300)}`);
  }

  // ── El cobro nace ABIERTO: se lee su estado real y el precio del plan ──
  let estado = null;
  let referenciaTipo = null;
  let aplicado = null;
  let montoGet = null;
  if (res.status === 200 && pagoId) {
    const detalle = http.get(`${BASE_URL}/api/v1/pagos/${pagoId}`, {
      headers: headersAlumno(alumno.token),
      tags: { name: 'pago_membresia_estado' },
    });
    if (detalle.status >= 500) err5xx.add(1);
    else if (detalle.status !== 200) otros.add(1);
    try {
      const d = JSON.parse(detalle.body) || {};
      estado = d.estado;
      referenciaTipo = d.referencia_tipo;
      aplicado = d.aplicado;
      montoGet = d.monto_clp;
    } catch (e) {
      estado = null;
    }
    if (detalle.status !== 200) {
      console.log(`FALLO GET /pagos/${pagoId} status=${detalle.status} `
        + `body=${String(detalle.body || '').slice(0, 300)}`);
    }
  }

  let precioPlan = null;
  if (res.status === 200) {
    const plan = http.get(`${BASE_URL}/api/v1/planes/${PLAN_PAGO_ID}`, {
      headers: headersAlumno(alumno.token),
      tags: { name: 'plan_pago' },
    });
    if (plan.status >= 500) err5xx.add(1);
    else if (plan.status !== 200) otros.add(1);
    try {
      precioPlan = JSON.parse(plan.body).precio_clp;
    } catch (e) {
      precioPlan = null;
    }
    if (plan.status !== 200 || typeof precioPlan !== 'number') {
      console.log(`FALLO GET /planes/${PLAN_PAGO_ID} status=${plan.status} `
        + `body=${String(plan.body || '').slice(0, 300)}`);
    }
  }

  // `iniciado` es el estado con el que el backend crea el pago (todavía no hubo
  // ningún aviso de MP); `pendiente` también es válido si MP ya respondió algo
  // por otro camino. Lo que NO puede pasar es que quede `aprobado`/aplicado: eso
  // significaría que el escenario midió un cobro.
  const abierto = (estado === 'iniciado' || estado === 'pendiente')
    && aplicado === false
    && referenciaTipo === 'solicitud_plan'
    && typeof montoGet === 'number' && montoGet === montoPost
    && typeof precioPlan === 'number' && precioPlan > 0
    && typeof montoPost === 'number' && montoPost >= precioPlan;
  if (abierto) pagoAbierto.add(1);

  if (res.status === 200) {
    console.log(`G15 pago ${pagoId} alumno=${alumno.alumno_id} `
      + `estado=${estado} ref=${referenciaTipo} monto=${montoPost} `
      + `precio_plan=${precioPlan} init_point=${esHttps ? 'https' : 'NO'}`);
  }

  check(res, {
    '200 con pago_id, init_point y monto_clp': (r) =>
      r.status !== 200
      || (typeof pagoId === 'number' && typeof montoPost === 'number'
          && montoPost > 0),
    'init_point es https (Checkout Pro)': (r) => r.status !== 200 || esHttps,
    'el pago quedó ABIERTO (iniciado/pendiente), no aprobado': (r) =>
      r.status !== 200
      || ((estado === 'iniciado' || estado === 'pendiente') && aplicado === false),
    'el pago apunta a la solicitud del plan': (r) =>
      r.status !== 200 || referenciaTipo === 'solicitud_plan',
    'el monto cubre el precio del plan': (r) =>
      r.status !== 200
      || (typeof precioPlan === 'number' && precioPlan > 0
          && typeof montoPost === 'number' && montoPost >= precioPlan),
    'sin 5xx': (r) => r.status < 500,
    'sin 503 (el pago online está encendido)': (r) => r.status !== 503,
  });
}

