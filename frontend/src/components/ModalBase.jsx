import React, { useEffect, useRef } from 'react';

// Pila en orden de apertura (el último es el modal superior).
const pilaAbiertos = [];

/**
 * Modal base reutilizable (overlay oscuro + tarjeta) del padrón de Alumnos.
 *
 * POR QUÉ EXISTE: los modales del proyecto repetían a mano el overlay, el cierre con
 * Escape, el bloqueo del scroll del fondo y el manejo del foco. La tarjeta de la ficha
 * del alumno y la confirmación de baja comparten esos comportamientos, así que viven
 * acá una sola vez:
 *   - overlay oscuro semitransparente, centrado; clic en el fondo cierra;
 *   - Escape cierra (sólo el modal SUPERIOR si hay dos montados a la vez);
 *   - bloquea el scroll del fondo mientras está abierto y lo restaura al cerrar;
 *   - foco inicial dentro de la tarjeta y devolución del foco al cerrar;
 *   - `role="dialog"` + `aria-modal` + `aria-labelledby`.
 *
 * Props:
 *   - onClose:        callback de cierre (el padre es dueño del estado).
 *   - labelledBy:     id del título (para `aria-labelledby`).
 *   - capa:           clase z-index (`CLASES_CAPA.*`), para el orden de apilado.
 *   - cardClassName:  estilos de la tarjeta (ancho, alto, fondo, bordes).
 *   - overlayClassName: estilos extra del overlay (p. ej. padding responsive).
 *   - bloquearCierre: true mientras hay una petición en vuelo (no cierra).
 *   - focoInicialRef: ref al elemento que debe recibir el foco al abrir (si no, la tarjeta).
 *   - devolverFocoA:  ref al elemento que recupera el foco al cerrar (si no, el que
 *                     tenía el foco al abrir).
 *   - testId:         data-testid de la tarjeta.
 */
const ModalBase = ({
    onClose,
    labelledBy,
    capa = 'z-50',
    cardClassName = '',
    overlayClassName = '',
    cerrarConEsc = true,
    cerrarAlClicFondo = true,
    bloquearCierre = false,
    focoInicialRef,
    devolverFocoA,
    testId,
    children,
}) => {
    const cardRef = useRef(null);
    const openerRef = useRef(null);
    const onCloseRef = useRef(onClose);
    // Pila de modales abiertos: con dos modales montados (ficha + confirmación), Escape
    // sólo cierra el de arriba; si no, cerraría los dos de una vez.
    const tokenRef = useRef(Symbol('modal'));

    useEffect(() => { onCloseRef.current = onClose; }, [onClose]);

    // Identidad en la pila + foco inicial/devolución: sólo al montar/desmontar.
    useEffect(() => {
        const token = tokenRef.current;
        pilaAbiertos.push(token);
        // Se captura el destino AHORA (el ref puede cambiar mientras el modal está abierto).
        const volverA = devolverFocoA?.current || null;
        const opener = volverA || document.activeElement;
        openerRef.current = opener;
        const destino = focoInicialRef?.current || cardRef.current;
        destino?.focus?.({ preventScroll: true });
        return () => {
            const idx = pilaAbiertos.indexOf(token);
            if (idx >= 0) pilaAbiertos.splice(idx, 1);
            const volver = volverA && volverA.isConnected ? volverA : openerRef.current;
            if (volver && typeof volver.focus === 'function' && volver.isConnected) {
                volver.focus({ preventScroll: true });
            }
        };
        // eslint-disable-next-line react-hooks/exhaustive-deps -- sólo al abrir/cerrar
    }, []);

    // Scroll del fondo bloqueado mientras está abierto (se restaura el valor previo).
    useEffect(() => {
        const previo = document.body.style.overflow;
        document.body.style.overflow = 'hidden';
        return () => { document.body.style.overflow = previo; };
    }, []);

    // Escape: cierra sólo el modal superior y sólo si no hay algo en vuelo.
    useEffect(() => {
        if (!cerrarConEsc) return undefined;
        const alTeclear = (e) => {
            if (e.key !== 'Escape') return;
            if (pilaAbiertos[pilaAbiertos.length - 1] !== tokenRef.current) return;
            if (bloquearCierre) return;
            e.stopPropagation();
            onCloseRef.current?.();
        };
        document.addEventListener('keydown', alTeclear);
        return () => document.removeEventListener('keydown', alTeclear);
    }, [cerrarConEsc, bloquearCierre]);

    return (
        <div
            role="presentation"
            className={`fixed inset-0 bg-black/70 flex items-center justify-center ${capa} ${overlayClassName}`}
            onClick={(e) => {
                if (!cerrarAlClicFondo || bloquearCierre) return;
                if (e.target !== e.currentTarget) return;
                if (pilaAbiertos[pilaAbiertos.length - 1] !== tokenRef.current) return;
                onCloseRef.current?.();
            }}
        >
            <div
                ref={cardRef}
                role="dialog"
                aria-modal="true"
                aria-labelledby={labelledBy}
                tabIndex={-1}
                data-testid={testId}
                onClick={(e) => e.stopPropagation()}
                className={`outline-none ${cardClassName}`}
            >
                {children}
            </div>
        </div>
    );
};

export default ModalBase;
