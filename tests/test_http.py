import json
import tempfile
import threading
import unittest
import urllib.request
import urllib.error
from pathlib import Path

from healflow.engine import Engine
from healflow.server import make_server


class HTTPTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.server = make_server(Engine(Path(tmp.name) / "http.db", sleeper=lambda _: None), 0)
        t = threading.Thread(target=self.server.serve_forever, daemon=True)
        t.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.base = f"http://127.0.0.1:{self.server.server_port}"
        self.token = self.req("/api/session")[1]["token"]

    def req(self, path, body=None, token=True, host=None):
        headers = {}
        if body is not None:
            headers["Content-Type"] = "application/json"
            if token:
                headers["X-Demo-Token"] = self.token
        if host:
            headers["Host"] = host
        req = urllib.request.Request(self.base+path, data=json.dumps(body).encode() if body is not None else None, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=5) as r:
                return r.status, json.load(r)
        except urllib.error.HTTPError as e:
            return e.code, json.load(e)

    def test_end_to_end_drift(self):
        status, result = self.req("/api/runs", {"scenario":"schema_drift"})
        self.assertEqual(status, 201)
        run = result["id"]
        self.assertEqual(self.req("/api/state")[1]["runs"][0]["state"], "review")
        self.assertEqual(self.req("/api/action", {"id":run,"action":"approve"})[0], 200)
        self.assertEqual(self.req("/api/state")[1]["runs"][0]["state"], "completed")

    def test_token_required(self):
        self.assertEqual(self.req("/api/runs", {"scenario":"healthy"}, token=False)[0], 403)

    def test_host_required(self):
        self.assertEqual(self.req("/api/state", host="untrusted.example")[0], 403)

    def test_unknown_action(self):
        self.assertEqual(self.req("/api/action", {"id":"x","action":"__init__"})[0], 404)

    def test_unknown_scenario(self):
        self.assertEqual(self.req("/api/runs", {"scenario":"real"})[0], 409)

    def test_invalid_json_shape(self):
        self.assertEqual(self.req("/api/runs", ["healthy"])[0], 400)

    def test_ui_served_with_csp(self):
        with urllib.request.urlopen(self.base, timeout=5) as r:
            self.assertIn("frame-ancestors 'none'", r.headers["Content-Security-Policy"])
            self.assertIn(b"Workflow control", r.read())
