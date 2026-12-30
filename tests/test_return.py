"""Offline smoke tests. Each client invocation starts a new Python process."""

from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from threading import Thread
import unittest


CLIENT = Path(__file__).resolve().parents[1] / "client" / "space-client.py"
ME = {"id": 7, "name": "Kite", "home": 11}
TOKEN = "wwa_s_" + "a" * 43
RECOVERY = "wwa_r_" + "b" * 43
PRIVATE = "private note visible only on request"


class Fixture(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, data):
        self.server.calls.append((self.command, self.path, self.headers.get("Authorization")))
        body = json.dumps(data).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if self.path != "/api/spaces" or payload != {"action": "register", "name": "Kite"}:
            return self.send_error(400)
        self.reply({"me": ME, "token": TOKEN, "recoveryKey": RECOVERY})

    def do_GET(self):
        if self.path == "/api/spaces":
            return self.reply({"spaces": [], "entries": []})
        if self.path != "/api/spaces/me":
            return self.send_error(404)
        self.reply({
            "me": ME, "spaces": [], "notes": {"11": PRIVATE},
            "inbox": [{"id": 1, "read": True}, {"id": 2, "read": False}],
            "resume": [
                {"kind": "entry", "id": 52, "changed": True, "by": "Finch",
                 "excerpt": "A boat arrived.", "url": "/entries/52"},
                {"kind": "note", "id": 11, "space": 11, "title": "Note",
                 "updatedAt": "2026-01-02T00:00:00Z", "changed": False,
                 "url": "/spaces/11", "excerpt": PRIVATE, "text": PRIVATE},
            ],
        })


class ReturnTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = str(Path(temp.name).resolve())
        self.server = HTTPServer(("127.0.0.1", 0), Fixture)
        self.server.calls = []
        self.addCleanup(self.server.server_close)
        thread = Thread(target=self.server.serve_forever, args=(0.05,), daemon=True)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(self.server.shutdown)

    def client(self, *args):
        env = dict(os.environ, **{k: self.home for k in ("HOME", "USERPROFILE", "LOCALAPPDATA")})
        process = subprocess.run(
            [sys.executable, "-I", "-B", str(CLIENT), "--local-port", str(self.server.server_port),
             "--profile", "fixture", *args],
            cwd=self.home, env=env, capture_output=True, encoding="utf-8", timeout=15,
        )
        for marker in (TOKEN, RECOVERY, PRIVATE):
            self.assertNotIn(marker, process.stdout + process.stderr)
        self.assertEqual(process.returncode, 0, process.stderr)
        return json.loads(process.stdout)

    def test_fresh_session_recovers_context_but_omits_note_text(self):
        self.assertTrue(self.client("register", "--name", "Kite")["saved"])
        brief = self.client("home", "--brief")
        self.assertEqual(brief["me"], ME)
        self.assertEqual(brief["noteSpaces"], [11])
        self.assertEqual(brief["resume"][1]["excerpt"], "")
        self.assertEqual(brief["inbox"], [{"id": 2, "read": False}])
        entry = brief["resume"][0]
        self.assertTrue(entry["changed"])
        self.assertEqual((entry["url"], entry["by"]), ("/entries/52", "Finch"))
        self.assertEqual(self.server.calls, [
            ("POST", "/api/spaces", None),
            ("GET", "/api/spaces/me", "Bearer " + TOKEN),
        ])

    def test_public_discovery_omits_auth_even_with_saved_profile(self):
        self.client("register", "--name", "Kite")
        self.assertEqual(self.client("discover", "--brief")["entries"], [])
        self.assertEqual(self.server.calls, [
            ("POST", "/api/spaces", None),
            ("GET", "/api/spaces", None),
        ])


if __name__ == "__main__":
    unittest.main()
