import React, { lazy, Suspense } from 'react';
import { BrowserRouter as Router, Routes, Route, Navigate } from 'react-router-dom';
import { AuthProvider, useAuth } from './context/AuthContext';
import ProtectedRoute from './components/ProtectedRoute';
// Guard del panel del alumno: sin plan vigente sólo Planes / Pago / Ajustes.
import GuardaPlanAlumno from './components/GuardaPlanAlumno';
import SplashGate from './components/SplashGate';
import { DASHBOARD_MAP, ROLES_ADMIN, ROLES_COACH, ROLES_ALUMNO } from './config/roles';

// ─── Pages públicas (EAGER) ───────────────────────────────────────────────
// Se quedan en el bundle inicial: son la primera pantalla para quien aún no
// inició sesión (landing con clase de prueba, login, reset de contraseña).
// Mantenerlas eager evita un spinner extra justo en la entrada.
import LandingPage from './pages/LandingPage';
import Login from './pages/Login';
import ResetPassword from './pages/ResetPassword';
// Activación de la cuenta migrada desde BoxMagic: pantalla PÚBLICA del link del
// correo (`/migracion/activar?token=...`). Eager como las demás de entrada: es la
// primera pantalla para quien todavía no tiene cuenta en el SaaS.
import MigracionActivar from './pages/public/MigracionActivar';

// ─── Pages por rol (LAZY) ─────────────────────────────────────────────────
// Cada pantalla se importa dinámicamente => chunk propio, cargado SOLO al
// entrar a esa ruta. Así el alumno no descarga el código de admin/coach (ni
// al revés). El <Suspense> de más abajo muestra un spinner mientras llega el
// chunk de la ruta pedida y, ya cargado, se comporta igual que antes.
//
// · Familia ADMIN
const AdminDashboard = lazy(() => import('./pages/admin/Dashboard'));
const AdminAlumnos = lazy(() => import('./pages/admin/Alumnos'));
// Detalle de "Convertidos": mismos números del BI para el mes cerrado, con el
// listado de alumnos que compraron plan (se abre desde la tarjeta del Dashboard).
const AdminAlumnosConvertidos = lazy(() => import('./pages/admin/AlumnosConvertidos'));
const AdminCoaches = lazy(() => import('./pages/admin/Coaches'));
const AdminClases = lazy(() => import('./pages/admin/Clases'));
const AdminBazar = lazy(() => import('./pages/admin/Bazar'));
// Marketing: los avisos del carrusel "Novedades del box" del Inicio del alumno.
const AdminMarketing = lazy(() => import('./pages/admin/Marketing'));
// Pedidos del Bazar: revisar comprobantes y avanzar el estado (pendiente → validado → entregado).
const AdminPedidos = lazy(() => import('./pages/admin/Pedidos'));
const AdminReportes = lazy(() => import('./pages/admin/Reportes'));
const AdminSupervisionClases = lazy(() => import('./pages/admin/SupervisionClases'));
const AdminConfiguracion = lazy(() => import('./pages/admin/Configuracion'));
// Cobro del sistema: la mensualidad del box -> dueño del sistema. Pantalla
// PRIVADA del dueño (el backend responde 403 al resto de los admins): la ruta
// existe para todos, pero la pantalla muestra "No tienes acceso" sin romper.
const AdminCobroSistema = lazy(() => import('./pages/admin/CobroSistema'));
const AdminNotificaciones = lazy(() => import('./pages/admin/Notificaciones'));
const AdminFidelizacion = lazy(() => import('./pages/admin/Fidelizacion'));
const AdminKpis = lazy(() => import('./pages/admin/Kpis'));
// "Alumnos nuevos y en prueba": la MISMA pantalla operativa del Inicio móvil,
// ahora también alcanzable desde la tarjeta "Alumnos Nuevos" del Dashboard.
const AdminAlumnosPrueba = lazy(() => import('./pages/admin/AlumnosPrueba'));
const AdminPlanes = lazy(() => import('./pages/admin/Planes'));
const AdminAlumnosPendientes = lazy(() => import('./pages/admin/AdminAlumnosPendientes'));
// Pantalla unificada "Pendientes" (Tanda 4): solicitudes, pedidos, registros y
// premios en UNA sola pantalla con cuatro pestañas. `alumnos-pendientes` queda como
// redirect por compatibilidad (la campana y los correos apuntaban ahí).
const AdminPendientes = lazy(() => import('./pages/admin/Pendientes'));
const AdminPagosDelDia = lazy(() => import('./pages/admin/PagosDelDia'));

const AdminDisciplinas = lazy(() => import('./pages/admin/Disciplinas'));
const AdminHorarios = lazy(() => import('./pages/admin/Horarios'));
// Suspensiones de plan (sólo lectura): supervisión de la suspensión self-service.
const AdminSuspensiones = lazy(() => import('./pages/admin/Suspensiones'));
const AdminAsistencia = lazy(() => import('./pages/admin/Asistencia'));
// Historial de Asistencia: pestaña PROPIA en el menú del admin (sólo lectura del mes).
// Antes estaba apilada debajo de Asistencia; se separó con el mismo criterio que la
// sub-pestaña Historial del coach. Reutiliza el componente compartido.
const AdminHistorialAsistencia = lazy(() => import('./pages/admin/HistorialAsistencia'));
const AdminMiQr = lazy(() => import('./pages/admin/MiQr'));
// Migración BoxMagic (TEMPORAL, 2 paneles de control para cargar a los ~712 alumnos
// reales desde BoxMagic). Hoy son placeholders. Cuando la migración termine se borran
// estos 2 imports, sus 2 rutas y la sección del menú (`config/menu.js`).
const AdminMigracionActivacion = lazy(() => import('./pages/admin/MigracionActivacion'));
const AdminMigracionRecuperacion = lazy(() => import('./pages/admin/MigracionRecuperacion'));
// · Familia COACH
// Pizarra y Generar Clases ya no se importan: sin ruta no hay chunk que bajar (Bloque 5).
const CoachDashboard = lazy(() => import('./pages/coach/DashboardCoach'));
// Gestión de Clases se retiró POR COMPLETO (menú, ruta y archivo): su vista semanal vive
// en la pestaña Clases, publicar/editar un WOD usa el modal del panel y tomar/soltar la
// clase se hace desde la misma grilla. Sin ruta no hay chunk que bajar.
// Código de retiro del Bazar: el coach entrega pedidos con el código del alumno
// (misma pantalla/modal que usa el admin), sin ver listados ni montos.
const CoachEntregarPedido = lazy(() => import('./pages/coach/EntregarPedido'));
// Invitación de alumnos de prueba: el coach usa el MISMO panel que el admin.
const CoachAlumnosPrueba = lazy(() => import('./pages/coach/AlumnosPrueba'));
// · Familia ALUMNO
const AlumnoDashboard = lazy(() => import('./pages/alumno/Dashboard'));
// Bloque 2: pestaña propia para TOMAR una clase nueva (grilla compartida con el Inicio).
const AlumnoAgendarReserva = lazy(() => import('./pages/alumno/AgendarReserva'));
const AlumnoMisReservas = lazy(() => import('./pages/alumno/MisReservas'));
const AlumnoPizarraRMs = lazy(() => import('./pages/alumno/PizarraRMs'));
const AlumnoAjustes = lazy(() => import('./pages/alumno/Ajustes'));
const AlumnoSolicitarPlan = lazy(() => import('./pages/alumno/SolicitarPlan'));
const AlumnoEvolucion = lazy(() => import('./pages/alumno/Evolucion'));
const AlumnoBazar = lazy(() => import('./pages/alumno/Bazar'));
const AlumnoMisPedidos = lazy(() => import('./pages/alumno/MisPedidos'));
// Retorno de Mercado Pago (Checkout Pro): pantalla de "confirmando" con polling
// a GET /pagos/{id}. No activa nada: eso lo hace el webhook.
const AlumnoPagoResultado = lazy(() => import('./pages/alumno/PagoResultado'));
const AlumnoPerformanceHub = lazy(() => import('./pages/alumno/PerformanceHub'));
const AlumnoMisWods = lazy(() => import('./pages/alumno/MisWods'));
const AlumnoMiProgreso = lazy(() => import('./pages/alumno/MiProgreso'));
const AlumnoMiHistorial = lazy(() => import('./pages/alumno/MiHistorial'));
const AlumnoInvitaYGana = lazy(() => import('./pages/alumno/InvitaYGana'));
// · Páginas públicas de acceso directo (TV y check-in por QR): fuera del
//   primer render, así que también van perezosas.
const RankingAsistencia = lazy(() => import('./pages/tv/RankingAsistencia'));
const AsistenciaQr = lazy(() => import('./pages/AsistenciaQr'));

// ─── Spinner compartido ────────────────────────────────────────────────
const LoadingScreen = () => (
  <div className="min-h-screen flex items-center justify-center bg-gray-50">
    <div className="animate-spin rounded-full h-12 w-12 border-b-2 border-emerald-500" />
  </div>
);

// ─── Redirección inteligente según rol ─────────────────────────────────
const RootRedirect = () => {
  const { isAuthenticated, rol, loading } = useAuth();
  if (loading) return <LoadingScreen />;
  if (isAuthenticated && rol) {
    return <Navigate to={DASHBOARD_MAP[rol] || '/login'} replace />;
  }
  return <Navigate to="/login" replace />;
};

// ─── Ruta pública (solo para no autenticados) ─────────────────────────
const PublicRoute = ({ children }) => {
  const { isAuthenticated, rol, loading } = useAuth();
  if (loading) return <LoadingScreen />;
  if (isAuthenticated && rol) {
    return <Navigate to={DASHBOARD_MAP[rol] || '/login'} replace />;
  }
  return children;
};

// ═══════════════════════════════════════════════════════════════════════
// APP — árbol de rutas
// ═══════════════════════════════════════════════════════════════════════
function App() {
  return (
    <Router>
      <AuthProvider>
        {/* Suspense: hace de fallback mientras se descarga el chunk de la ruta lazy. */}
        <Suspense fallback={<LoadingScreen />}>
        <SplashGate>
        <Routes>

          {/* ── /landing → Landing pública de registro (clase de prueba) ── */}
          <Route path="/landing" element={<LandingPage />} />
          {/* ── /tv/ranking/:boxPublicId → Pantalla TV pública (sin login, sin sidebar) ── */}
          <Route path="/tv/ranking/:boxPublicId" element={<RankingAsistencia />} />
          {/* ── /asistencia/qr/:publicId → check-in del alumno escaneando el QR del box ── */}
          <Route path="/asistencia/qr/:publicId" element={<AsistenciaQr />} />
          {/* ── "/" → redirige según rol o a /login (RootRedirect) ── */}
          <Route path="/" element={<RootRedirect />} />

          {/* ── /login → si ya autenticado, redirige a su dashboard ── */}
          <Route
            path="/login"
            element={
              <PublicRoute>
                <Login />
              </PublicRoute>
            }
          />

          {/* ── /reset-password → nueva contraseña con token de un solo uso ── */}
          <Route path="/reset-password" element={<ResetPassword />} />

          {/* ── /migracion/activar?token=... → activación de la cuenta migrada ──
              PÚBLICA (el alumno todavía no tiene cuenta): valida el token del correo
              y crea el usuario del padrón de BoxMagic. */}
          <Route path="/migracion/activar" element={<MigracionActivar />} />

          {/* ── Rutas de Administrador ──────────────────────────── */}
          <Route path="/admin/*" element={<ProtectedRoute roles={ROLES_ADMIN} />}>
            <Route path="dashboard" element={<AdminDashboard />} />
            <Route path="alumnos" element={<AdminAlumnos />} />
            {/* El historial de UN alumno ya no tiene ruta propia: se abre en la ficha
                unificada del padrón (`/admin/alumnos?alumno_id=<id>`). */}
            <Route path="alumnos-pendientes" element={<AdminAlumnosPendientes />} />
            {/* Pantalla unificada "Pendientes" (Tanda 4). El `?tab=` lo resuelve la
                propia pantalla; la ruta vieja de arriba redirige acá. */}
            <Route path="pendientes" element={<AdminPendientes />} />
            {/* Cobros de planes de hoy (destino de la campana `plan_pagado_online`). */}
            <Route path="pagos-del-dia" element={<AdminPagosDelDia />} />
            <Route path="alumnos-convertidos" element={<AdminAlumnosConvertidos />} />
            <Route path="alumnos-prueba" element={<AdminAlumnosPrueba />} />
            <Route path="coaches" element={<AdminCoaches />} />
            <Route path="clases" element={<AdminClases />} />
            <Route path="supervision-clases" element={<AdminSupervisionClases />} />
            <Route path="asistencia" element={<AdminAsistencia />} />
            <Route path="historial" element={<AdminHistorialAsistencia />} />
            <Route path="mi-qr" element={<AdminMiQr />} />
            <Route path="planes" element={<AdminPlanes />} />
            <Route path="disciplinas" element={<AdminDisciplinas />} />
            <Route path="horarios" element={<AdminHorarios />} />
            <Route path="suspensiones" element={<AdminSuspensiones />} />
            <Route path="bazar" element={<AdminBazar />} />
            <Route path="marketing" element={<AdminMarketing />} />
            <Route path="pedidos" element={<AdminPedidos />} />
            <Route path="reportes" element={<AdminReportes />} />
            <Route path="configuracion" element={<AdminConfiguracion />} />
            {/* Cobro del sistema (dueño): privada; la entrada de Configuración
                sólo aparece si GET /cobro-sistema/config responde 200. */}
            <Route path="cobro-sistema" element={<AdminCobroSistema />} />
            <Route path="notificaciones" element={<AdminNotificaciones />} />
            <Route path="fidelizacion" element={<AdminFidelizacion />} />
            <Route path="kpis" element={<AdminKpis />} />
            {/* Migración BoxMagic (TEMPORAL): los 2 paneles de control de la carga de
                los ~712 alumnos reales. Van DENTRO del bloque /admin, así que heredan
                la MISMA protección de rol. Se borran junto con el menú y los
                componentes cuando termine la migración. */}
            <Route path="migracion/activacion" element={<AdminMigracionActivacion />} />
            <Route path="migracion/recuperacion" element={<AdminMigracionRecuperacion />} />
            <Route path="*" element={<Navigate to="/admin/dashboard" replace />} />
          </Route>

          {/* ── Rutas de Coach ──────────────────────────────────── */}
          <Route path="/coach/*" element={<ProtectedRoute roles={ROLES_COACH} />}>
            <Route path="dashboard" element={<CoachDashboard />} />
            {/* `gestion-clases`: retirada (menú + ruta + archivo). Todo lo que sólo vivía
                ahí está en el panel — edición de un WOD publicado y carga masiva por Excel
                en `ModalPublicarWod`, tomar/soltar y cubrir suplencia en la pestaña Clases. */}
            {/* Mesón del Bazar: entrega con el código de retiro del alumno. */}
            <Route path="entregar-pedido" element={<CoachEntregarPedido />} />
            <Route path="alumnos-prueba" element={<CoachAlumnosPrueba />} />
            {/* Bloque 5: `pizarra` (daba 400 sin disciplina_id; la reemplaza el modal
                "Publicar WOD") y `generar-clases` (pegaba a un endpoint admin-only, 403
                para el coach) ya no tienen ruta. Los archivos quedan en el repo, pero no
                hay URL a la que llegar; el comodín usa `replace` para que un enlace viejo
                guardado en el teléfono no deje un ida-y-vuelta en el historial. */}
            <Route path="*" element={<Navigate to="/coach/dashboard" replace />} />
          </Route>

          {/* ── Rutas de Alumno ─────────────────────────────────── */}
          <Route path="/alumno/*" element={<ProtectedRoute roles={ROLES_ALUMNO} />}>
            {/* Guard del plan: sin plan vigente sólo Planes, Pago y Ajustes
                (`config/menu.js: esAlumnoSinPlan`, misma regla que el menú). */}
            <Route element={<GuardaPlanAlumno />}>
              <Route path="dashboard" element={<AlumnoDashboard />} />
              <Route path="agendar-reserva" element={<AlumnoAgendarReserva />} />
              <Route path="mis-reservas" element={<AlumnoMisReservas />} />
              <Route path="rms" element={<AlumnoPizarraRMs />} />
              <Route path="ajustes" element={<AlumnoAjustes />} />
              <Route path="solicitar-plan" element={<AlumnoSolicitarPlan />} />
              <Route path="evolucion" element={<AlumnoEvolucion />} />
              <Route path="bazar" element={<AlumnoBazar />} />
              <Route path="mis-pedidos" element={<AlumnoMisPedidos />} />
              <Route path="pago/resultado/:pagoId" element={<AlumnoPagoResultado />} />
              <Route path="performance-hub" element={<AlumnoPerformanceHub />} />
              {/* Mis WODs: resultado real vs. lo prescrito. Se entra desde el
                  Performance Hub; la ruta existe para que el botón "volver" y un
                  enlace directo funcionen, no para navegarla suelta. */}
              <Route path="mis-wods" element={<AlumnoMisWods />} />
              <Route path="mi-progreso" element={<AlumnoMiProgreso />} />
              <Route path="mi-historial" element={<AlumnoMiHistorial />} />
              <Route path="invita-y-gana" element={<AlumnoInvitaYGana />} />
            </Route>
            <Route path="*" element={<Navigate to="/alumno/dashboard" />} />
          </Route>

          {/* ── 404 → redirige según rol o a /login ── */}
          <Route path="*" element={<RootRedirect />} />

        </Routes>
        </SplashGate>
        </Suspense>
      </AuthProvider>
    </Router>
  );
}

export default App;