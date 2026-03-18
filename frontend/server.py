from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from http.client import HTTPConnection
from pathlib import Path
from urllib.parse import urlparse
import os


BACKEND = os.getenv("MINERU_API_BASE", "http://mineru-api:8000")
BACKEND_URL = urlparse(BACKEND)
ROOT = Path("/app/dist")


class AppHandler(SimpleHTTPRequestHandler):
    def translate_path(self, path: str) -> str:
        requested = path.split("?", 1)[0].split("#", 1)[0]
        relative = requested.lstrip("/")
        candidate = (ROOT / relative).resolve()
        if requested in ("", "/"):
            return str(ROOT / "index.html")
        if candidate.exists() and (candidate == ROOT or ROOT in candidate.parents):
            return str(candidate)
        return str(ROOT / "index.html")

    def do_GET(self):
        if self.path.startswith("/api/"):
            self._proxy()
            return
        super().do_GET()

    def do_POST(self):
        if self.path.startswith("/api/"):
            self._proxy()
            return
        self.send_error(405, "Method Not Allowed")

    def do_PUT(self):
        if self.path.startswith("/api/"):
            self._proxy()
            return
        self.send_error(405, "Method Not Allowed")

    def do_DELETE(self):
        if self.path.startswith("/api/"):
            self._proxy()
            return
        self.send_error(405, "Method Not Allowed")

    def do_OPTIONS(self):
        if self.path.startswith("/api/"):
            self._proxy()
            return
        self.send_response(204)
        self.end_headers()

    def _proxy(self):
        content_length = int(self.headers.get("Content-Length", "0"))
        body = self.rfile.read(content_length) if content_length else None
        target_path = self.path[4:] or "/"
        headers = {
          key: value
          for key, value in self.headers.items()
          if key.lower() not in {"host", "connection"}
        }

        connection = HTTPConnection(BACKEND_URL.hostname, BACKEND_URL.port, timeout=3600)
        try:
            connection.request(self.command, target_path, body=body, headers=headers)
            response = connection.getresponse()
            payload = response.read()

            self.send_response(response.status)
            for key, value in response.getheaders():
                if key.lower() in {"transfer-encoding", "connection", "server", "date"}:
                    continue
                self.send_header(key, value)
            self.send_header("Content-Length", str(len(payload)))
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(payload)
            self.close_connection = True
        except Exception as error:
            self.send_error(502, f"Proxy error: {error}")
        finally:
            connection.close()


if __name__ == "__main__":
    os.chdir(ROOT)
    host = os.getenv("MINERU_WEB_HOST", "0.0.0.0")
    port = int(os.getenv("MINERU_WEB_PORT", "80"))
    server = ThreadingHTTPServer((host, port), AppHandler)
    server.serve_forever()
