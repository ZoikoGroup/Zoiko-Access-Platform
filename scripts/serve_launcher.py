"""Development launcher (http://localhost:5000): one page with every app and a one-click login.

Serves ONLY dev-links.html: nothing else in the project folder (such as .env) is reachable.
Development use only, on this machine (127.0.0.1).
"""
import pathlib
import sys
from http.server import BaseHTTPRequestHandler, HTTPServer

PAGE = pathlib.Path(__file__).resolve().parent.parent / "dev-links.html"


class LauncherHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path.split("?", 1)[0] not in ("/", "/index.html", "/dev-links.html"):
            self.send_error(404)
            return
        body = PAGE.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)


def run(port=5000):
    httpd = HTTPServer(("127.0.0.1", port), LauncherHandler)
    print(f"Launcher running at http://localhost:{port}/")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    run(int(sys.argv[1]) if len(sys.argv) > 1 else 5000)
