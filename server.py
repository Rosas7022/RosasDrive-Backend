import time
import urllib.error
from urllib.parse import urlencode, quote
import os
import json
import secrets
import urllib.request

from http.server import HTTPServer, BaseHTTPRequestHandler
from urllib.parse import urlsplit
from cryptography.fernet import Fernet

# Variables privadas de Render
REDIS_URL = os.environ["UPSTASH_REDIS_REST_URL"]
REDIS_TOKEN = os.environ["UPSTASH_REDIS_REST_TOKEN"]
API_KEY = os.environ["ROSAS_API_KEY"]
ENCRYPTION_KEY = os.environ["ROSAS_ENCRYPTION_KEY"]

if len(API_KEY) < 32:
    raise RuntimeError("API Key incorrecta")

cifrador = Fernet(ENCRYPTION_KEY.encode())

# Conexion con Redis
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

# Funciones de cifrado
def cifrar(datos):
    contenido = json.dumps(datos).encode()
    return cifrador.encrypt(contenido).decode()

def descifrar(datos):
    contenido = cifrador.decrypt(datos.encode())
    return json.loads(contenido)

# Comprobar cifrado y almacenamiento
def probar_seguridad():

    try:
        original = {
            "prueba": secrets.token_hex(16)
        }

        cifrado = cifrar(original)

        clave = "rosasdrive:seguridad:" + secrets.token_hex(8)

        escritura = redis([
            "SET", clave, cifrado, "EX", 60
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

print("Cifrado verificado:", seguridad_correcta, flush=True)
# Configuracion de Tesla Fleet API
TESLA_API = "https://fleet-api.prd.na.vn.cloud.tesla.com"

TESLA_AUTH = (
    "https://fleet-auth.prd.vn.cloud.tesla.com"
    "/oauth2/v3/token"
)

CLIENT_ID = os.environ["TESLA_CLIENT_ID"]

# Recuperar la sesion cifrada
def obtener_sesion():

    guardado = redis(["GET", "rosasdrive:sesion"])

    if not guardado:
        raise RuntimeError("Sesion no disponible")

    return descifrar(guardado)

# Renovar los tokens cuando sea necesario
def obtener_token():

    sesion = obtener_sesion()
    tokens = sesion["tokens"]

    if time.time() >= sesion["vence"] - 120:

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
            }
        )

        with urllib.request.urlopen(
            solicitud, timeout=20
        ) as respuesta:

            nuevos = json.load(respuesta)

        sesion["tokens"] = nuevos
        sesion["vence"] = (
            time.time() + nuevos["expires_in"]
        )

        resultado = redis([
            "SET",
            "rosasdrive:sesion",
            cifrar(sesion)
        ])

        if resultado != "OK":
            raise RuntimeError("No se guardo la sesion")

        print("Token Tesla renovado", flush=True)

    return sesion

# Consultar bateria y autonomia
def obtener_estado():

    guardado = redis(["GET", "rosasdrive:estado"])

    anterior = descifrar(guardado) if guardado else None

    # Limitar consultas a Tesla a una cada 15 minutos
    permiso = redis([
        "SET", "rosasdrive:limite",
        "1", "NX", "EX", 900
    ])

    if permiso != "OK":

        if anterior:
            return anterior

        return {
            "error": "Consulta pendiente"
        }

    try:

        sesion = obtener_token()

        vin = quote(sesion["vin"], safe="")

        solicitud = urllib.request.Request(
            TESLA_API + "/api/1/vehicles/" + vin
            + "/vehicle_data_cached",
            headers={
                "Authorization": "Bearer "
                + sesion["tokens"]["access_token"]
            }
        )

        with urllib.request.urlopen(
            solicitud, timeout=20
        ) as respuesta:

            datos = json.load(respuesta)["response"]

        carga = datos["charge_state"]

        autonomia = carga.get("battery_range")

        estado = {
            "bateria": carga.get("battery_level"),
            "autonomia": (
                round(autonomia * 1.609344, 1)
                if autonomia is not None else None
            ),
            "estadoCarga": carga.get("charging_state"),
            "actualizado": carga.get("timestamp"),
            "error": None
        }

        redis([
            "SET",
            "rosasdrive:estado",
            cifrar(estado)
        ])

        return estado

    except urllib.error.HTTPError as error:

        mensaje = "Tesla HTTP " + str(error.code)

    except Exception as error:

        mensaje = "Error: " + type(error).__name__

    estado = anterior or {
        "bateria": None,
        "autonomia": None,
        "estadoCarga": None,
        "actualizado": None
    }

    estado["error"] = mensaje

    redis([
        "SET", "rosasdrive:estado", cifrar(estado)
    ])

    return estado
# Servidor web
class Servidor(BaseHTTPRequestHandler):

    def responder(self, datos, codigo=200):

        self.send_response(codigo)
        self.send_header(
            "Content-Type", "application/json"
        )
        self.send_header("Cache-Control", "no-store")
        self.end_headers()

        self.wfile.write(json.dumps(datos).encode())

    def autorizado(self):

        recibido = self.headers.get("Authorization", "")
        esperado = "Bearer " + API_KEY

        return secrets.compare_digest(
            recibido.encode(),
            esperado.encode()
        )

    def do_GET(self):

        ruta = urlsplit(self.path).path

        if ruta in ["/", "/health"]:

            self.responder({
                "aplicacion": "RosasDrive Cloud",
                "version": "1.2",
                "servidor": "Online"
            })
                elif ruta == "/estado":

            if not self.autorizado():

                self.responder({
                    "error": "Acceso no autorizado"
                }, 401)

                return

            try:
                self.responder(obtener_estado())

            except Exception:
                self.responder({
                    "error": "Servidor no disponible"
                }, 503)
        elif ruta == "/seguridad":

            if not self.autorizado():
                self.responder({
                    "error": "Acceso no autorizado"
                }, 401)
                return

            self.responder({
                "autenticado": True,
                "cifrado_verificado": seguridad_correcta,
                "tesla_conectado": False
            }, 200 if seguridad_correcta else 503)

        else:
            self.responder({
                "error": "Ruta no encontrada"
            }, 404)

puerto = int(os.environ.get("PORT", 10000))

print("RosasDrive Cloud V1.2 iniciado", flush=True)

HTTPServer(
    ("0.0.0.0", puerto), Servidor
).serve_forever()
