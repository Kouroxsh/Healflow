"""Loopback-only local demo UI. No external API or credentials."""
from __future__ import annotations

import argparse
import hmac
import json
import secrets
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

from .engine import Engine, WorkflowError
from .vendor import local_vendor

STATIC = Path(__file__).with_name("static")


def make_server(engine, port=8080):
    token = secrets.token_urlsafe(32)

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            pass

        def send_bytes(self, status, content, mime):
            self.send_response(status)
            self.send_header("Content-Type", mime)
            self.send_header("Content-Length", str(len(content)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Content-Security-Policy", "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; img-src 'self'; base-uri 'none'; frame-ancestors 'none'")
            self.end_headers()
            self.wfile.write(content)

        def json(self, status, value):
            self.send_bytes(status, json.dumps(value).encode(), "application/json; charset=utf-8")

        def valid_host(self):
            return self.headers.get("Host", "") in (f"127.0.0.1:{self.server.server_port}", f"localhost:{self.server.server_port}")

        def do_GET(self):
            if not self.valid_host():
                self.json(403, {"error": "Loopback host required"})
                return
            path = urlsplit(self.path).path
            if path == "/api/state":
                self.json(200, engine.snapshot())
            elif path == "/api/session":
                self.json(200, {"token": token})
            elif path in ("/", "/app.js", "/style.css"):
                name = {"/": "index.html", "/app.js": "app.js", "/style.css": "style.css"}[path]
                mime = {"/": "text/html", "/app.js": "text/javascript", "/style.css": "text/css"}[path]
                self.send_bytes(200, (STATIC / name).read_bytes(), mime + "; charset=utf-8")
            else:
                self.json(404, {"error": "Not found"})

        def do_POST(self):
            if not self.valid_host() or not hmac.compare_digest(self.headers.get("X-Demo-Token", ""), token):
                self.json(403, {"error": "Invalid session or host"})
                return
            if self.headers.get("Content-Type") != "application/json":
                self.json(415, {"error": "JSON required"})
                return
            try:
                size = int(self.headers.get("Content-Length", "0"))
                if not 0 < size <= 4096:
                    raise ValueError()
                data = json.loads(self.rfile.read(size))
                if not isinstance(data, dict):
                    raise ValueError()
                path = urlsplit(self.path).path
                if path == "/api/runs":
                    run = engine.start(data.get("scenario"))
                    self.json(201, {"id": run})
                    return
                run, action = data.get("id"), data.get("action")
                if not isinstance(run, str) or not isinstance(action, str):
                    raise ValueError()
                if path != "/api/action" or action not in ("approve", "reject", "resume", "rollback"):
                    self.json(404, {"error": "Unknown action"})
                    return
                result = getattr(engine, action)(run)
                if result is False:
                    self.json(409, {"error": "Rollback conflict: newer inventory transaction"})
                else:
                    self.json(200, {"ok": True})
            except (ValueError, TypeError, json.JSONDecodeError):
                self.json(400, {"error": "Invalid request"})
            except WorkflowError as exc:
                self.json(409, {"error": str(exc)})

    return ThreadingHTTPServer(("127.0.0.1", port), Handler)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dsn", help="PostgreSQL connection string; defaults to HEALFLOW_DATABASE_URL")
    parser.add_argument("--port", type=int, default=8080)
    args = parser.parse_args()
    with local_vendor() as source:
        server = make_server(Engine(args.dsn, source=source), args.port)
        print(f"Healflow local sandbox: http://127.0.0.1:{server.server_port}", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            server.server_close()


if __name__ == "__main__":
    main()
