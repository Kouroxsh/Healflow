"""Local HTTP vendor simulator and bounded client. The URL is never user supplied."""
import contextlib
import json
import threading
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from .engine import SCENARIOS, TransientError, WorkflowError, source_fixture


@contextlib.contextmanager
def local_vendor():
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            pass

        def do_GET(self):
            path = urllib.parse.urlsplit(self.path)
            q = urllib.parse.parse_qs(path.query)
            scenario = q.get("scenario", [""])[0]
            try:
                attempt = int(q.get("attempt", ["0"])[0])
                if path.path != "/inventory" or scenario not in SCENARIOS or not 1 <= attempt <= 3:
                    raise ValueError()
                data = source_fixture(scenario, attempt)
                status, payload = 200, data
            except TransientError:
                status, payload = 503, {"error": "simulated temporary failure"}
            except ValueError:
                status, payload = 400, {"error": "invalid scenario"}
            raw = json.dumps(payload).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    base = f"http://127.0.0.1:{server.server_port}/inventory"

    def fetch(scenario, attempt):
        query = urllib.parse.urlencode({"scenario": scenario, "attempt": attempt})
        try:
            with urllib.request.urlopen(base+"?"+query, timeout=2) as res:
                raw = res.read(128_001)
                if len(raw) > 128_000:
                    raise WorkflowError("Vendor response exceeds 128 KB")
                return json.loads(raw)
        except urllib.error.HTTPError as exc:
            if exc.code in (429, 502, 503, 504):
                raise TransientError(f"Vendor HTTP {exc.code}") from exc
            raise WorkflowError(f"Vendor HTTP {exc.code}") from exc
        except (urllib.error.URLError, TimeoutError) as exc:
            raise TransientError("Vendor unavailable") from exc
        except (ValueError, UnicodeError) as exc:
            raise WorkflowError("Malformed vendor JSON") from exc

    try:
        yield fetch
    finally:
        server.shutdown()
        server.server_close()
        t.join(timeout=3)
