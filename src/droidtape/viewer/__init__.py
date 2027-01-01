"""A read-only web viewer for recordings, served to this machine only."""

import json
import re
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.resources import files
from pathlib import Path
from urllib.parse import urlsplit

from ..compare import struggles
from ..device import parse_elements
from ..recording import list_runs, load_run, summarize

_PAGES = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/style.css": ("style.css", "text/css; charset=utf-8"),
}
# Strict patterns, so a request can only name files inside a run.
_RUN = re.compile(r"/api/runs/([A-Za-z0-9-]+)")
_SCREEN = re.compile(r"/api/runs/([A-Za-z0-9-]+)/(screens/[0-9]+\.jpg)")
_TREE = re.compile(r"/api/runs/([A-Za-z0-9-]+)/(trees/[0-9]+\.xml)")
_LOCAL_HOSTS = {"127.0.0.1", "localhost"}


class _Handler(BaseHTTPRequestHandler):
    server: "ViewerServer"

    def do_GET(self) -> None:
        # Refuse other host names, so a website cannot reach recordings by DNS rebinding.
        if self.headers.get("Host", "").rsplit(":", 1)[0] not in _LOCAL_HOSTS:
            return self._error(403, "Open the viewer through 127.0.0.1 or localhost.")
        path = urlsplit(self.path).path
        try:
            self._route(path)
        except FileNotFoundError:
            self._error(404, "Not found.")
        except (ValueError, KeyError):
            self._error(500, "This recording is damaged and cannot be read.")

    def _route(self, path: str) -> None:
        runs_dir = self.server.runs_dir
        if path in _PAGES:
            name, kind = _PAGES[path]
            self._send(200, kind, files(__package__).joinpath(name).read_bytes())
        elif path == "/api/runs":
            self._json([summarize(p) for p in list_runs(runs_dir)])
        elif match := _RUN.fullmatch(path):
            run = load_run(runs_dir / match[1])
            self._json(run | {"struggles": struggles(runs_dir / match[1], run)})
        elif match := _SCREEN.fullmatch(path):
            self._send(200, "image/jpeg", (runs_dir / match[1] / match[2]).read_bytes())
        elif match := _TREE.fullmatch(path):
            xml = (runs_dir / match[1] / match[2]).read_text(encoding="utf-8")
            self._json([e.to_dict() for e in parse_elements(xml)])
        else:
            self._error(404, "Not found.")

    def _json(self, value, status: int = 200) -> None:
        self._send(status, "application/json", json.dumps(value).encode())

    def _error(self, status: int, message: str) -> None:
        self._json({"error": message}, status)

    def _send(self, status: int, kind: str, body: bytes) -> None:
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
            "connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'",
        )
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args) -> None:
        pass


class ViewerServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, runs_dir: Path, port: int):
        self.runs_dir = Path(runs_dir)
        super().__init__(("127.0.0.1", port), _Handler)

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.server_address[1]}/"
