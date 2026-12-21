import React, { useSyncExternalStore } from 'react';
import { useAuth } from '../context/AuthContext';
import {
    MENSAJE_VERSION_NUEVA, TEXTO_ACTUALIZAR_VERSION, TEXTO_MAS_TARDE_VERSION,
    avisoVersionNueva,
} from '../utils/recargaAutomatica.js';

/**
 * Barra discreta de "Hay una versión nueva de la app." (PWA en modo aviso).
 *
 * Antes el service worker recargaba la pestaña solo al activarse la versión nueva
 * (`autoUpdate`), perdiendo lo que se estuviera llenando. Ahora el SW queda esperando
 * y esta barra (montada una sola vez en `App.jsx`, aplica a admin, coach y alumno)
 * deja decidir: "Actualizar" activa el SW y recarga (`updateSW(true)`); "Más tarde"
 * la oculta sin recargar hasta la próxima apertura de la app.
 *
 * En el panel del alumno se ubica por encima de la barra de navegación inferior
 * (`.ub-inicio .ub-nav`, fija al pie). Es `role="status"` para que el lector de
 * pantalla anuncie el aviso sin interrumpir, y los botones tienen foco visible.
 */
const AvisoVersionNueva = () => {
    const { rol } = useAuth();
    const estado = useSyncExternalStore(avisoVersionNueva.suscribir, avisoVersionNueva.estado);

    if (!estado.visible) return null;
    const sobreNavAlumno = rol === 'alumno';

    return (
        <div
            role="status"
            aria-live="polite"
            data-testid="aviso-version-nueva"
            style={{
                bottom: sobreNavAlumno
                    ? 'calc(76px + env(safe-area-inset-bottom))'
                    : 'max(12px, env(safe-area-inset-bottom))',
            }}
            className="fixed left-1/2 z-50 flex w-[calc(100%-24px)] max-w-md -translate-x-1/2 flex-col gap-3 rounded-2xl border border-zinc-700 bg-zinc-900/95 px-4 py-3 shadow-xl backdrop-blur sm:flex-row sm:items-center sm:justify-between"
        >
            <p className="text-sm font-semibold text-zinc-100">{MENSAJE_VERSION_NUEVA}</p>
            <div className="flex shrink-0 gap-2">
                <button
                    type="button"
                    onClick={() => avisoVersionNueva.masTarde()}
                    data-testid="btn-mas-tarde-version"
                    className="min-h-11 flex-1 rounded-xl border border-zinc-700 bg-zinc-900 px-3 text-sm font-semibold text-zinc-200 transition-colors hover:border-zinc-600 hover:text-zinc-100 focus:outline-none focus-visible:ring-2 focus-visible:ring-orange-500 sm:flex-none"
                >
                    {TEXTO_MAS_TARDE_VERSION}
                </button>
                <button
                    type="button"
                    onClick={() => avisoVersionNueva.actualizar()}
                    data-testid="btn-actualizar-version"
                    className="min-h-11 flex-1 rounded-xl bg-orange-500 px-4 text-sm font-bold text-white transition-colors hover:bg-orange-400 focus:outline-none focus-visible:ring-2 focus-visible:ring-orange-300 focus-visible:ring-offset-2 focus-visible:ring-offset-zinc-900 sm:flex-none"
                >
                    {TEXTO_ACTUALIZAR_VERSION}
                </button>
            </div>
        </div>
    );
};

export default AvisoVersionNueva;
