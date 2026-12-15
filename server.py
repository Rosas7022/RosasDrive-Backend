
import os
import json
import time
import secrets
import base64
import urllib.request
import urllib.error

from http.server import HTTPServer, BaseHTTPRequestHandler
from urllib.parse import urlsplit, urlencode, quote
from cryptography.fernet import Fernet


# ==========================================
# CONFIGURACION GENERAL
# ==========================================

REDIS_URL = os.environ["UPSTASH_REDIS_REST_URL"]
REDIS_TOKEN = os.environ["UPSTASH_REDIS_REST_TOKEN"]

API_KEY = os.environ["ROSAS_API_KEY"]
ENCRYPTION_KEY = os.environ["ROSAS_ENCRYPTION_KEY"]

CLIENT_ID = os.environ["TESLA_CLIENT_ID"]

TESLA_API = "https://fleet-api.prd.na.vn.cloud.tesla.com"

TESLA_AUTH = (
    "https://fleet-auth.prd.vn.cloud.tesla.com"
    "/oauth2/v3/token"
)

VERSION = "1.5"
INTERVALO = 900

CLAVE_SESION = "rosasdrive:sesion"
CLAVE_ESTADO = "rosasdrive:estado:v14"
CLAVE_LIMITE = "rosasdrive:limite:v14"

if len(API_KEY) < 32:
    raise RuntimeError("API Key incorrecta")

cifrador = Fernet(ENCRYPTION_KEY.encode())


# ==========================================
# CONEXION CON UPSTASH REDIS
# ==========================================

def redis(comando):

    solicitud = urllib.request.Request(
        REDIS_URL,
        data=json.dumps(comando).encode(),
        headers={
            "Authorization": "Bearer " + REDIS_TOKEN,
            "Content-Type": "application/json"
        },
        method="POST"
    )

    with urllib.request.urlopen(
        solicitud, timeout=10
    ) as respuesta:

        datos = json.load(respuesta)

        if "error" in datos:
            raise RuntimeError("Error Redis")

        return datos["result"]


# ==========================================
# CIFRADO Y DESCIFRADO
# ==========================================

def cifrar(datos):

    contenido = json.dumps(datos).encode()

    return cifrador.encrypt(contenido).decode()


def descifrar(datos):

    contenido = cifrador.decrypt(datos.encode())

    return json.loads(contenido)


# ==========================================
# PRUEBA DE SEGURIDAD
# ==========================================

def probar_seguridad():

    try:

        original = {
            "prueba": secrets.token_hex(16)
        }

        clave = (
            "rosasdrive:seguridad:"
            + secrets.token_hex(8)
        )

        escritura = redis([
            "SET", clave,
            cifrar(original),
            "EX", 60
        ])

        guardado = redis(["GET", clave])

        recuperado = descifrar(guardado)

        return (
            escritura == "OK"
            and recuperado == original
        )

    except Exception as error:

        print(
            "Error de seguridad:",
            type(error).__name__,
            flush=True
        )

        return False


seguridad_correcta = probar_seguridad()

print(
    "Cifrado verificado:",
    seguridad_correcta,
    flush=True
)


# ==========================================
# RECUPERAR SESION DE TESLA
# ==========================================

def obtener_sesion():

    guardado = redis(["GET", CLAVE_SESION])

    if not guardado:
        raise RuntimeError("Sesion no disponible")

    return descifrar(guardado)


# ==========================================
# RENOVACION AUTOMATICA DE TOKENS
# ==========================================

def obtener_token():

    sesion = obtener_sesion()

    tokens = sesion["tokens"]

    if time.time() >= sesion["vence"] - 120:

        print("Renovando token Tesla...", flush=True)

        contenido = urlencode({
            "grant_type": "refresh_token",
            "client_id": CLIENT_ID,
            "refresh_token": tokens["refresh_token"]
        }).encode()

        solicitud = urllib.request.Request(
            TESLA_AUTH,
            data=contenido,
            headers={
                "Content-Type":
                "application/x-www-form-urlencoded"
            },
            method="POST"
        )

        with urllib.request.urlopen(
            solicitud, timeout=20
        ) as respuesta:

            nuevos = json.load(respuesta)

        if not nuevos.get("access_token"):
            raise RuntimeError("Falta access token")

        if not nuevos.get("refresh_token"):
            raise RuntimeError("Falta refresh token")

        sesion["tokens"] = nuevos

        sesion["vence"] = (
            time.time() + int(nuevos["expires_in"])
        )

        resultado = redis([
            "SET",
            CLAVE_SESION,
            cifrar(sesion)
        ])

        if resultado != "OK":
            raise RuntimeError("No se guardo la sesion")

        print(
            "Token Tesla renovado correctamente",
            flush=True
        )

    return sesion


# ==========================================
# CONSULTAR ESTADO DEL VEHICULO
# ==========================================

def obtener_estado():

    guardado = redis(["GET", CLAVE_ESTADO])

    anterior = descifrar(guardado) if guardado else None

    # Limitar consultas a una cada 15 minutos

    permiso = redis([
        "SET", CLAVE_LIMITE,
        "1", "NX", "EX", INTERVALO
    ])

    if permiso != "OK":

        if anterior:
            return anterior

        return {
            "bateria": None,
            "autonomia": None,
            "estadoCarga": None,
            "actualizado": None,
            "error": "Consulta pendiente"
        }

    try:

        sesion = obtener_token()

        vin = quote(sesion["vin"], safe="")

        url = (
            TESLA_API
            + "/api/1/vehicles/"
            + vin
            + "/vehicle_data_cached"
        )

        solicitud = urllib.request.Request(
            url,
            headers={
                "Authorization": "Bearer "
                + sesion["tokens"]["access_token"]
            }
        )

        with urllib.request.urlopen(
            solicitud, timeout=20
        ) as respuesta:

            datos = json.load(respuesta)["response"]

        carga = datos.get("charge_state") or {}

        if not carga:
            raise RuntimeError("Datos no disponibles")

        autonomia = carga.get("battery_range")

        estado = {
            "bateria": carga.get("usable_battery_level")
    if carga.get("usable_battery_level") is not None
    else carga.get("battery_level"),

            "autonomia": (
                round(autonomia * 1.609344, 1)
                if autonomia is not None
                else None
            ),

            "estadoCarga": carga.get("charging_state"),

            "actualizado": carga.get("timestamp"),

            "error": None
        }

        resultado = redis([
            "SET",
            CLAVE_ESTADO,
            cifrar(estado)
        ])

        if resultado != "OK":
            raise RuntimeError("Error guardando estado")

        print(
            "Consulta Tesla exitosa",
            flush=True
        )

        return estado

    except urllib.error.HTTPError as error:

        mensaje = "Error HTTP de servicio: " + str(error.code)

    except Exception as error:

        mensaje = "Error: " + type(error).__name__

    # Conservar los ultimos datos disponibles

    estado = anterior or {
        "bateria": None,
        "autonomia": None,
        "estadoCarga": None,
        "actualizado": None
    }

    estado["error"] = mensaje

    redis([
        "SET",
        CLAVE_ESTADO,
        cifrar(estado)
    ])

    print(mensaje, flush=True)

    return estado


# ==========================================
# DIAGNOSTICO DE COMANDOS (SOLO CONSULTA)
# ==========================================

def alcance_comandos(tokens):
    # El JWT se lee solo para diagnostico, no para autorizar solicitudes.
    # La autorizacion real corresponde a Tesla.
    alcance = tokens.get("scope")
    if alcance is None:
        try:
            segmento = tokens["access_token"].split(".")[1]
            segmento += "=" * (-len(segmento) % 4)
            datos = json.loads(base64.urlsafe_b64decode(segmento))
            alcance = datos.get("scp", datos.get("scope"))
        except Exception:
            return None
    if isinstance(alcance, str):
        alcance = alcance.split()
    if isinstance(alcance, list):
        return "vehicle_cmds" in alcance
    return None


def interpretar_flotilla(datos, vin):
    respuesta = datos.get("response")
    if not isinstance(respuesta, dict):
        raise ValueError("Respuesta fleet_status desconocida")
    info = respuesta.get("vehicle_info") or {}
    vehiculo = info.get(vin) or {} if isinstance(info, dict) else {}
    vinculada = None
    if vin in (respuesta.get("key_paired_vins") or []):
        vinculada = True
    elif vin in (respuesta.get("unpaired_vins") or []):
        vinculada = False
    protocolo = vehiculo.get("vehicle_command_protocol_required")
    return {
        "llave_virtual_vinculada": vinculada,
        "requiere_comandos_firmados": protocolo if isinstance(protocolo, bool) else None,
    }


def diagnosticar_comandos():
    sesion = obtener_token()
    tokens = sesion["tokens"]
    vin = sesion["vin"]
    resultado = {
        "permiso_vehicle_cmds": alcance_comandos(tokens),
        "llave_virtual_vinculada": None,
        "requiere_comandos_firmados": None,
        "fleet_status_http": None,
        "error": None,
        "solo_diagnostico": True,
    }
    solicitud = urllib.request.Request(
        TESLA_API + "/api/1/vehicles/fleet_status",
        data=json.dumps({"vins": [vin]}).encode(),
        headers={
            "Authorization": "Bearer " + tokens["access_token"],
            "Content-Type": "application/json"
        },
        method="POST"
    )
    try:
        with urllib.request.urlopen(solicitud, timeout=20) as respuesta:
            resultado["fleet_status_http"] = respuesta.status
            datos = json.load(respuesta)
        resultado.update(interpretar_flotilla(datos, vin))
    except urllib.error.HTTPError as error:
        resultado["fleet_status_http"] = error.code
        resultado["error"] = "Tesla rechazo la consulta de flotilla"
    except Exception as error:
        resultado["error"] = "Diagnostico incompleto: " + type(error).__name__
    return resultado


# ==========================================
# SERVIDOR WEB
# ==========================================

class Servidor(BaseHTTPRequestHandler):

    def responder(self, datos, codigo=200):

        contenido = json.dumps(datos).encode()

        self.send_response(codigo)

        self.send_header(
            "Content-Type",
            "application/json"
        )

        self.send_header(
            "Cache-Control",
            "no-store"
        )

        self.send_header(
            "Content-Length",
            str(len(contenido))
        )

        self.end_headers()

        self.wfile.write(contenido)


    # Verificar API Key

    def autorizado(self):

        recibido = self.headers.get(
            "Authorization", ""
        )

        esperado = "Bearer " + API_KEY

        return secrets.compare_digest(
            recibido.encode(),
            esperado.encode()
        )


    # Procesar solicitudes GET

    def do_GET(self):

        ruta = urlsplit(self.path).path

        # RUTA PUBLICA: /health

        if ruta in ["/", "/health"]:

            self.responder({
                "aplicacion": "RosasDrive Cloud",
                "version": VERSION,
                "servidor": "Online"
            })

            return


        # RUTAS PRIVADAS

        if ruta not in ["/estado", "/seguridad", "/diagnostico-comandos"]:

            self.responder({
                "error": "Ruta no encontrada"
            }, 404)

            return


        if not self.autorizado():

            self.responder({
                "error": "Acceso no autorizado"
            }, 401)

            return


        # RUTA: /seguridad

        if ruta == "/seguridad":

            try:

                sesion = obtener_sesion()

                sesion_guardada = bool(
                    sesion.get("tokens")
                    and sesion.get("vin")
                )

            except Exception:

                sesion_guardada = False

            self.responder({
                "autenticado": True,
                "cifrado_verificado": seguridad_correcta,
                "sesion_tesla_guardada": sesion_guardada
            }, 200 if seguridad_correcta else 503)

            return


        # RUTA: /diagnostico-comandos (privada, no acciona el auto)
        if ruta == "/diagnostico-comandos":
            try:
                self.responder(diagnosticar_comandos())
            except Exception as error:
                print("Error diagnostico:", type(error).__name__, flush=True)
                self.responder({"error": "Diagnostico no disponible"}, 503)
            return


        # RUTA: /estado

        if ruta == "/estado":

            try:

                estado = obtener_estado()

                self.responder(estado)

            except Exception as error:

                print(
                    "Error del servidor:",
                    type(error).__name__,
                    flush=True
                )

                self.responder({
                    "error": "Servidor no disponible"
                }, 503)

            return


# ==========================================
# INICIAR ROSASDRIVE CLOUD
# ==========================================

if __name__ == "__main__":

    puerto = int(
        os.environ.get("PORT", 10000)
    )

    print(
        "RosasDrive Cloud V" + VERSION + " iniciado",
        flush=True
    )

    print("Ruta disponible: /health", flush=True)
    print("Ruta disponible: /seguridad", flush=True)
    print("Ruta disponible: /estado", flush=True)
    print("Ruta disponible: /diagnostico-comandos", flush=True)

    HTTPServer(
        ("0.0.0.0", puerto),
        Servidor
    ).serve_forever()
