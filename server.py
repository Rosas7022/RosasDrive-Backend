import os
import json
import urllib.request
import uuid

from http.server import HTTPServer, BaseHTTPRequestHandler
from urllib.parse import urlsplit

# Credenciales almacenadas en Render
REDIS_URL = os.environ.get("UPSTASH_REDIS_REST_URL")
REDIS_TOKEN = os.environ.get("UPSTASH_REDIS_REST_TOKEN")

# Comunicacion con Redis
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
        solicitud, timeout=8
    ) as respuesta:

        datos = json.load(respuesta)

        if "error" in datos:
            raise RuntimeError("Error de Redis")

        return datos["result"]

# Prueba de escritura y lectura
def probar_redis():

    if not REDIS_URL or not REDIS_TOKEN:
        print("Faltan variables de Upstash", flush=True)
        return False

    try:

        clave = "rosasdrive:prueba:" + uuid.uuid4().hex

        escritura = redis([
            "SET", clave, "Conexion exitosa", "EX", 60
        ])

        lectura = redis(["GET", clave])

        correcto = (
            escritura == "OK"
            and lectura == "Conexion exitosa"
        )

        print("Redis conectado:", correcto, flush=True)

        return correcto

    except Exception as error:

        print(
            "Error Redis:", type(error).__name__,
            flush=True
        )

        return False

redis_conectado = probar_redis()

# Servidor web
class Servidor(BaseHTTPRequestHandler):

    def do_GET(self):

        ruta = urlsplit(self.path).path

        if ruta not in ["/", "/health"]:
            self.send_error(404)
            return

        datos = {
            "aplicacion": "RosasDrive Cloud",
            "version": "1.1",
            "servidor": "Online",
            "redis_conectado": redis_conectado,
            "tesla_conectado": False
        }

        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()

        self.wfile.write(json.dumps(datos).encode())

puerto = int(os.environ.get("PORT", 10000))

print("RosasDrive Cloud iniciado", flush=True)

HTTPServer(
    ("0.0.0.0", puerto), Servidor
).serve_forever()
