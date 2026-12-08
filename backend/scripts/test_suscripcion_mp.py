"""
Script de prueba aislado para el flujo de preapproval/suscripción recurrente.

USO:
    cd backend
    python -m scripts.test_suscripcion_mp --plan-id <id> --email <email_sandbox>

REQUISITOS en .env:
    MERCADOPAGO_HABILITADO=true
    MERCADOPAGO_ACCESS_TOKEN=TEST-...   (token sandbox)
    MERCADOPAGO_MODO=test
    EMAIL_MODO=noop

El script crea el preapproval DIRECTAMENTE en MP (sin pasar por HTTP ni BD).
Imprime el init_point para que puedas abrirlo en el navegador y autorizar.
"""
import argparse
import logging
import sys
from pathlib import Path

# Permite correrlo desde backend/ con: python -m scripts.test_suscripcion_mp
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

# La consola de Windows (cp1252) no puede imprimir emojis como "✅" ni algunos
# acentos: reconfiguramos stdout/stderr a UTF-8 para que el script no muera con
# UnicodeEncodeError justo DESPUÉS de haber creado la suscripción.
try:
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
except Exception:  # streams redirigidos/sin reconfigure → seguimos igual
    pass

logging.basicConfig(
    level=logging.DEBUG,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    handlers=[logging.StreamHandler(sys.stdout)],
)
logger = logging.getLogger("test_suscripcion_mp")


def main():
    parser = argparse.ArgumentParser(description="Prueba preapproval MP")
    parser.add_argument("--plan-id", type=int, required=True, help="ID del plan en la BD")
    parser.add_argument("--email", required=True, help="Email del comprador sandbox (ej: test_user_xxx@testuser.com)")
    parser.add_argument("--monto", type=int, default=50000, help="Monto en CLP (default: 50000)")
    parser.add_argument(
        "--allow-production", action="store_true",
        help="Permite correr contra credenciales de PRODUCCIÓN (peligroso: crea "
             "una suscripción REAL). Por defecto el script sólo opera en sandbox.",
    )
    args = parser.parse_args()

    # Carga el archivo de entorno correcto ANTES de importar app.core.config.
    #
    # ⚠️ SEGURIDAD: NO cargar backend/.env (PRODUCCIÓN) a ciegas. `load_dotenv`
    # inyecta sus valores en os.environ y pydantic-settings le da a os.environ
    # PRIORIDAD sobre el `env_file`; como app.core.config sólo elige `.env` con
    # ENVIRONMENT=production, cargar `.env` acá haría que este script hable con
    # la API REAL de MP (token APP_USR-…) aunque config crea que está en test.
    #
    # Replicamos el mismo fail-safe que app.core.config:
    #   ENVIRONMENT=production  -> .env       (producción, sólo explícito)
    #   cualquier otro / vacío  -> .env.test  (sandbox)
    import os
    from dotenv import load_dotenv
    entorno = (os.getenv("ENVIRONMENT") or "").strip().lower()
    backend_dir = Path(__file__).resolve().parent.parent
    archivo_env = backend_dir / (".env" if entorno == "production" else ".env.test")
    if archivo_env.exists():
        load_dotenv(archivo_env, override=False)

    from app.services import mercadopago_cliente as mp

    logger.info("=== Iniciando prueba de preapproval MP ===")
    logger.info("Plan ID: %s | Email: %s | Monto: %s CLP", args.plan_id, args.email, args.monto)

    # Verifica que la configuración esté disponible
    try:
        config = mp.configuracion()
        logger.info("Configuración MP OK — modo=%s, sandbox=%s", config["modo"], config["sandbox"])
    except mp.PagoOnlineNoDisponible as e:
        logger.error("MP no disponible: %s", e)
        logger.error("Verifica MERCADOPAGO_HABILITADO=true y MERCADOPAGO_ACCESS_TOKEN en tu .env")
        sys.exit(1)

    # Candado de seguridad: este script es para SANDBOX. Un token PRODUCTIVO
    # (`APP_USR-…`) crearía una suscripción REAL en la cuenta de MP del box.
    # Sólo se permite si el operador lo pide EXPLÍCITAMENTE con --allow-production.
    if not config["access_token"].startswith("TEST-") and not args.allow_production:
        logger.error(
            "El access token NO es de sandbox (no empieza con 'TEST-'): parece de "
            "PRODUCCIÓN. Abortando para no tocar la cuenta real de Mercado Pago."
        )
        logger.error(
            "Para una prueba de sandbox: usá backend/.env.test (token TEST-…). "
            "Si de verdad querés apuntar a producción, agregá --allow-production."
        )
        sys.exit(2)
    logger.info("Token de sandbox verificado (prefijo 'TEST-').")

    # Crea el preapproval directamente
    logger.info("Creando preapproval en MP sandbox...")
    try:
        preapproval_id, init_point = mp.crear_preapproval(
            suscripcion_id=args.plan_id,  # ID ficticio para la prueba
            motivo=f"Test Plan {args.plan_id}",
            email=args.email,
            monto_clp=args.monto,
            referencia=f"sus:test_{args.plan_id}",
        )
        logger.info("✅ Preapproval creado exitosamente!")
        logger.info("   preapproval_id : %s", preapproval_id)
        logger.info("   init_point     : %s", init_point)
        print("\n" + "="*60)
        print("✅ ÉXITO — Preapproval creado en MP sandbox")
        print("="*60)
        print(f"preapproval_id : {preapproval_id}")
        print(f"init_point     : {init_point}")
        print("="*60)
        print("PRÓXIMO PASO: Abre el init_point en tu navegador y autoriza")
        print("con el test_user comprador que te da MP sandbox.")
        print("="*60)

    except mp.ErrorMercadoPago as e:
        logger.error("❌ Error de MP al crear preapproval: %s", e)
        logger.error("Revisa los logs de arriba para ver el detalle del error de MP.")
        sys.exit(1)
    except Exception as e:
        logger.exception("❌ Error inesperado: %s", e)
        sys.exit(1)


if __name__ == "__main__":
    main()
