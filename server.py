import os
import json
from http.server import HTTPServer, BaseHTTPRequestHandler

class Servidor(BaseHTTPRequestHandler):

    def do_GET(self):

        if self.path.split("?")[0] not in ["/", "/health"]:
            self.send_error(404)
            return

        datos = {
            "aplicacion": "RosasDrive Cloud",
            "version": "1.0",
            "servidor": "Online",
            "tesla_conectado": False
        }

        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(json.dumps(datos).encode())

puerto = int(os.environ.get("PORT", 10000))

print("RosasDrive Cloud iniciado", flush=True)

HTTPServer(("0.0.0.0", puerto), Servidor).serve_forever()
