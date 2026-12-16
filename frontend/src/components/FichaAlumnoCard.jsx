import React from 'react';
import ModalBase from './ModalBase';
import FichaAlumnoTabs from './FichaAlumnoTabs';
import { CLASES_CAPA } from '../utils/capas';

/**
 * Tarjeta modal de la ficha unificada del alumno (padrón de Alumnos).
 *
 * POR QUÉ EXISTE: antes la ficha se montaba DENTRO de la fila (o debajo de las
 * tarjetas móviles), empujando el contenido y obligando a bajar con scroll. Ahora es
 * una tarjeta centrada sobre la lista:
 *   - escritorio: máx. ~900px de ancho y 90vh de alto, con scroll interno;
 *   - celular (<768px): ocupa toda la pantalla y adentro está el botón "Volver a la lista".
 * La lista de abajo no se filtra ni cambia: al cerrar conserva su scroll.
 *
 * El contenido y la lógica de las pestañas siguen en `FichaAlumnoTabs` (no se
 * duplican); esta tarjeta sólo aporta el modal y le pasa las acciones de la cabecera.
 * Capa `fichaAlumno` (z-[45]) para quedar por debajo de los modales z-50 que abre
 * la propia ficha (Editar/Voucher) y de la confirmación de baja (z-[70]).
 */
const FichaAlumnoCard = ({
    alumnoId, nombre, onClose, onVoucher, onHistorial, onEditar,
    onSolicitarBaja, puedeDarDeBaja, devolverFocoA,
}) => {
    if (!alumnoId) return null;
    return (
        <ModalBase
            onClose={onClose}
            labelledBy="ficha-alumno-titulo"
            capa={CLASES_CAPA.fichaAlumno}
            testId="ficha-alumno-tarjeta"
            devolverFocoA={devolverFocoA}
            overlayClassName="p-0 md:p-4"
            cardClassName="w-full h-[100dvh] max-h-[100dvh] md:h-auto md:max-h-[90vh] md:max-w-[900px] bg-zinc-900 md:rounded-xl border border-zinc-700 shadow-2xl overflow-hidden flex flex-col"
        >
            <FichaAlumnoTabs
                alumnoId={alumnoId}
                nombre={nombre}
                onCerrar={onClose}
                onVoucher={onVoucher}
                onHistorial={onHistorial}
                onEditar={onEditar}
                onSolicitarBaja={onSolicitarBaja}
                puedeDarDeBaja={puedeDarDeBaja}
            />
        </ModalBase>
    );
};

export default FichaAlumnoCard;
