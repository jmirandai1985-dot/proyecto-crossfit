"""
Rate limiting global (slowapi).

Uso en endpoints:
    @router.post("/login")
    @limiter.limit("5/minute")
    def login(request: Request, ...):
        ...

La clave por defecto es la IP del cliente (get_remote_address).
"""
from slowapi import Limiter
from slowapi.util import get_remote_address

# Límite por IP
limiter = Limiter(key_func=get_remote_address)

# Límites predefinidos reutilizables
LIMIT_LOGIN = "5/minute"          # fuerza bruta de login
LIMIT_REGISTRO = "5/hour"          # abuso de registro masivo
LIMIT_CRITICO = "30/minute"        # cambios sensibles (pagos/aprobaciones)
# Webhooks de Mercado Pago (`/pagos/webhook/mercadopago` y `/mp/webhook`): NO son
# tráfico de usuario (hallazgo #27). Mercado Pago manda los avisos desde SUS IPs,
# reintenta cada 15 min y, en una campaña de cobros recurrentes, puede notificar
# decenas de suscripciones en segundos desde la misma IP. Con `LIMIT_CRITICO`
# (30/min) el endpoint respondía 429 y el aviso no se aplicaba hasta la
# reconciliación del día siguiente. Límite PROPIO y mucho más alto: el de los demás
# endpoints no se toca.
LIMIT_WEBHOOK_MP = "300/minute"
# POST /reservas: es un write del ALUMNO, no del admin, y detrás de una misma IP
# puede estar todo un box reservando la clase de las 19:00 (NAT de la sede/WiFi
# compartido). El límite es anti-abuso (un token filtrado no puede barrer clases
# ni vaciar los créditos de un alumno a fuerza bruta), no una barrera para el
# alumno: 60/min ≈ 1 por segundo y una clase entera entra sin verlo.
LIMIT_RESERVA = "60/minute"
# GET /configuracion: la ficha bancaria del box la leen TRES pantallas (Configuración,
# Bazar y Solicitar plan) y detrás de una misma IP puede estar todo un box entrenando
# (NAT de la sede/WiFi compartido). El límite es anti-abuso (un token filtrado no puede
# barrer la tabla a fuerza bruta), no una barrera para el alumno: 120/min ≈ 2 por segundo.
LIMIT_CONFIG_LECTURA = "120/minute"
# Código de retiro del Bazar: el mesón lo teclea/escanea y un código sólo tiene 4
# símbolos (31^4 = 923.521 combinaciones). Sin límite, un atacante con un token de
# coach podría barrer códigos hasta acertar el de otro alumno.
LIMIT_CODIGO_RETIRO = "10/minute"
