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
