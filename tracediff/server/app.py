"""Small loopback-only HTTP interface. Only bundled files and catalog IDs are addressable."""

from __future__ import annotations

import json
import mimetypes
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.resources import files
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

from .. import TraceError, __version__, compare, trends
from ..storage.reader import loads_run, parse_record
from ..storage.repository import Catalog
from ..storage.writer import trace_dir

STATIC = files("tracediff").joinpath("static")
MAX_PREVIEW_BYTES = 16 * 1024 * 1024
_BAD_INPUT = {
    "INVALID_THRESHOLD",
    "INVALID_MIN_DELTA",
    "INVALID_IGNORE",
    "INVALID_LIMIT",
    "BAD_REQUEST",
    "INVALID_MIN_SAMPLES",
    "SAME_VERSION",
    "MISSING_PARAMETER",
}


def _one(params, name, default=None):
    vals = params.get(name)
    if vals is None and default is not None:
        return default
    if not vals or len(vals) != 1 or not vals[0]:
        raise TraceError("MISSING_PARAMETER", "Supply one value for " + name)
    return vals[0]


def _options(params):
    return {
        "threshold_pct": float(_one(params, "threshold_pct", "20")),
        "min_delta_ms": float(_one(params, "min_delta_ms", "0")),
    }


class Handler(BaseHTTPRequestHandler):
    server_version = "TraceDiff"
    sys_version = ""

    def log_message(self, *args):
        # Do not copy local run names, selectors, or request bodies into access logs.
        pass

    def _send(self, code, data, mime):
        self.send_response(code)
        self.send_header("Content-Type", mime)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cache-Control", "no-store")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; style-src 'self' 'unsafe-inline'; "
            "img-src 'self' data:; frame-ancestors 'none'; object-src 'none'; "
            "base-uri 'none'; form-action 'none'",
        )
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

    def _json(self, code, obj):
        self._send(
            code,
            json.dumps(obj, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode(),
            "application/json; charset=utf-8",
        )

    def _reject(self, status, code, message):
        self._json(status, {"error": {"code": code, "message": message}})

    def _static(self, path):
        rel = "index.html" if path == "/" else path.lstrip("/")
        file = self.server.assets.get(rel)
        if file is None:
            return self._reject(404, "NOT_FOUND", "Resource not found")
        mime = {
            ".js": "text/javascript",
            ".css": "text/css",
            ".html": "text/html; charset=utf-8",
            ".woff2": "font/woff2",
        }.get(Path(rel).suffix) or mimetypes.guess_type(file.name)[0]
        self._send(200, file.read_bytes(), mime or "application/octet-stream")

    def _preview(self, q):
        size = int(self.headers.get("Content-Length", "0"))
        if not 0 < size <= MAX_PREVIEW_BYTES:
            return self._reject(413, "INVALID_SIZE", "Preview body must be within 16 MiB")
        if self.headers.get_content_type() != "application/json":
            return self._reject(415, "INVALID_FORMAT", "Expected application/json")
        data = parse_record(self.rfile.read(size), 1)
        if not all(isinstance(data.get(k), str) for k in ("base", "target")):
            raise TraceError("BAD_REQUEST", "Expected base and target JSONL strings")
        result = compare(
            loads_run(data["base"]),
            loads_run(data["target"]),
            ignore=q.get("ignore", []),
            **_options(q),
        )
        self._json(200, result)

    def _route(self):
        port = self.server.server_port
        allowed = {f"127.0.0.1:{port}", f"localhost:{port}"}
        if port == 80:
            allowed.update({"127.0.0.1", "localhost"})
        host = self.headers.get("Host")
        origin = self.headers.get("Origin")
        if (
            host not in allowed
            or (origin and origin != "http://" + host)
            or self.headers.get("Sec-Fetch-Site") == "cross-site"
        ):
            return self._reject(403, "LOCAL_ONLY", "Use the local dashboard origin")
        url = urlsplit(self.path)
        path = unquote(url.path, errors="strict")
        q = parse_qs(url.query, keep_blank_values=True, max_num_fields=120)
        if self.command == "POST":
            if path != "/api/preview":
                return self._reject(405, "METHOD_NOT_ALLOWED", "Read-only endpoint")
            return self._preview(q)
        if not path.startswith("/api/"):
            return self._static(path)
        if path == "/api/health":
            return self._json(
                200, {"status": "ok", "version": __version__, "watch": self.server.watch_state}
            )
        store = self.server.catalog or Catalog(self.server.directory)
        if path == "/api/runs":
            state = self.server.watch_state
            if state:
                store.rows = [m for m in store.rows if m["case_id"] == state["case_id"]]
            listing = store.listing()
            if state and len(store.rows) > 1:
                # On save, the immediately preceding run is the baseline, even
                # if the user retained a fixed label or edited comments only.
                listing["base"] = store.rows[1]["run_id"]
            return self._json(200, {**listing, "watch": state})
        if path.startswith("/api/runs/"):
            return self._json(200, store.get(path[len("/api/runs/") :]))
        if path in {"/api/diff", "/api/trends"}:
            a, b = _one(q, "base"), _one(q, "target")
            if path == "/api/diff":
                result = compare(
                    store.get(a), store.get(b), ignore=q.get("ignore", []), **_options(q)
                )
            else:
                case = _one(q, "case", "default")
                n = int(_one(q, "limit", "20"))
                result = trends(
                    store.cohort(a, case, n),
                    store.cohort(b, case, n),
                    min_samples=int(_one(q, "min_samples", "5")),
                    **_options(q),
                )
            return self._json(200, result)
        self._reject(404, "NOT_FOUND", "Unknown API route")

    def _handle(self):
        try:
            self._route()
        except TraceError as exc:
            code = 404 if exc.code == "RUN_NOT_FOUND" else 400 if exc.code in _BAD_INPUT else 422
            self._reject(code, exc.code, str(exc))
        except (ValueError, OverflowError):
            self._reject(400, "BAD_REQUEST", "Invalid request parameter")
        except (BrokenPipeError, ConnectionResetError, TimeoutError):
            pass
        except Exception:
            self._reject(500, "INTERNAL_ERROR", "Failed to build response")

    do_GET = do_POST = do_HEAD = _handle


class LocalServer(ThreadingHTTPServer):
    def get_request(self):
        conn, addr = super().get_request()
        conn.settimeout(15)
        return conn, addr


def build_server(*, port=8765, directory=None, demo=False, catalog=None):
    if not 0 <= port <= 65535:
        raise TraceError("INVALID_PORT")
    store = Catalog.demo() if demo else catalog
    assets = {}
    # A fixed allow-list works for both unpacked installs and portable zipapps.
    for prefix, root in (("", STATIC), ("assets/", STATIC.joinpath("assets"))):
        if root.is_dir():
            for resource in root.iterdir():
                if resource.is_file() and not getattr(resource, "is_symlink", lambda: False)():
                    assets[prefix + resource.name] = resource
    srv = LocalServer(("127.0.0.1", port), Handler)
    srv.assets = assets
    srv.watch_state = None
    srv.catalog = store
    srv.directory = trace_dir(directory)
    return srv


def serve(*, port=8765, directory=None, demo=False, open_browser=True, catalog=None):
    if not (STATIC / "index.html").is_file():
        raise TraceError("MISSING_STATIC", "Build the dashboard with npm run build in frontend/")
    with build_server(port=port, directory=directory, demo=demo, catalog=catalog) as server:
        url = f"http://127.0.0.1:{server.server_port}/"
        label = (
            "Offline examples"
            if demo
            else "Local OTLP pair"
            if catalog
            else f"Directory: {server.directory}"
        )
        print(f"TraceDiff {__version__} · {label}\n{url}\nPress Ctrl+C to stop.", flush=True)
        if open_browser:
            threading.Timer(0.2, webbrowser.open, (url,)).start()
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
