import React from 'react';
import { Navigate, Outlet, useLocation } from 'react-router-dom';
import { useAuth } from '../context/AuthContext';
import { esAlumnoSinPlan } from '../config/menu';
// Rutas permitidas sin plan (JS puro: las valida `scripts/test-menu.mjs`).
import { rutaPermitidaSinPlan } from '../config/accesoAlumno';
import { useAccesoAlumno } from '../hooks/queries';

/**
 * Guard del PANEL DEL ALUMNO: un alumno SIN plan vigente sólo puede estar en
 * Planes (comprar/renovar), el resultado del pago y sus Ajustes.
 *
 * La regla la decide el BACKEND (`GET /alumnos/me/acceso`, con el mismo criterio que
 * `da_acceso_hoy`): acá sólo se aplica. `esAlumnoSinPlan` es la MISMA función que usa
 * el menú (`config/menu.js`), así que el ítem que no se ve tampoco se puede abrir por
 * URL.
 *
 * ⚠️ El alumno de PRUEBA no entra acá (`es_prueba=true` ⇒ `esAlumnoSinPlan` false): su
 * comportamiento no cambia.
 */
const GuardaPlanAlumno = () => {
    const { rol } = useAuth();
    const { pathname } = useLocation();
    // MISMA cacheKey que el menú del Layout: una sola request para los dos.
    const { data } = useAccesoAlumno({ enabled: rol === 'alumno' });

    // Sin dato (cargando o error) NO se redirige: el menú ya arranca restringido y un
    // fallo de red no puede dejar al alumno en un bucle de redirects.
    const sinPlan = esAlumnoSinPlan({
        esPrueba: data?.es_prueba,
        tienePlanVigente: data?.tiene_plan_vigente,
    });

    if (rol === 'alumno' && sinPlan && !rutaPermitidaSinPlan(pathname)) {
        return <Navigate to="/alumno/solicitar-plan" replace />;
    }
    return <Outlet />;
};

export default GuardaPlanAlumno;
