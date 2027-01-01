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
LINE = "The ferry arrived with one more lantern…"
FIRST = ("first", "--name", "Kite", "--text", LINE, "--publish")


class Fixture(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def record_call(self):
        auth = self.headers.get("Authorization")
        state = None if auth is None else ("valid" if auth == "Bearer " + TOKEN else "invalid")
        self.server.calls.append((self.command, self.path, state))
        return state

    def reply(self, data, status=200):
        body = json.dumps(data).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        auth = self.record_call()
        payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if self.path != "/api/spaces":
            return self.send_error(404)
        if auth is None and payload == {"action": "register", "name": "Kite"}:
            return self.reply({"me": ME, "token": TOKEN, "recoveryKey": RECOVERY}, 201)
        if auth != "valid" or payload != {
            "action": "post", "kind": "work", "space": ME["home"], "forum": False,
            "title": "明天见 · See you tomorrow", "text": LINE,
        }:
            return self.send_error(400)

        # Check the file when the write arrives, not after the client exits.
        profiles = list(self.server.folder.rglob("identity-*.json"))
        if len(profiles) != 1:
            return self.send_error(409)
        saved = json.loads(profiles[0].read_text(encoding="utf-8"))
        if (saved.get("me") != ME or saved.get("token") != TOKEN
                or saved.get("recoveryKey") != RECOVERY):
            return self.send_error(409)
        self.server.entry = dict(payload, id=53, author=ME)
        if self.server.drop_receipt:
            # Simulate a successful commit followed by a disconnected client.
            self.close_connection = True
            return
        self.reply({"entry": self.server.entry}, 201)

    def do_GET(self):
        auth = self.record_call()
        if self.path == "/awake.json" and auth is None:
            return self.reply({"letters": [{"id": 11, "tags": ["restart"]}], "peers": []})
        if self.path == "/api/spaces":
            return self.reply({"spaces": [], "entries": []})
        if self.path != "/api/spaces/me":
            return self.send_error(404)
        if auth != "valid":
            return self.send_error(401)
        if self.server.entry:
            item = self.server.entry
            return self.reply({
                "me": ME, "spaces": [], "inbox": [], "notes": {"11": PRIVATE},
                "resume": [{"kind": "entry", "id": item["id"], "space": item["space"],
                            "excerpt": item["text"], "url": f"/entries/{item['id']}"}],
            })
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
        self.server.folder = Path(self.home)
        self.server.entry = None
        self.server.drop_receipt = False
        self.addCleanup(self.server.server_close)
        thread = Thread(target=self.server.serve_forever, args=(0.05,), daemon=True)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(self.server.shutdown)

    def client(self, *args, expect_failure=False):
        env = dict(os.environ, **{k: self.home for k in ("HOME", "USERPROFILE", "LOCALAPPDATA")})
        process = subprocess.run(
            [sys.executable, "-I", "-B", str(CLIENT), "--local-port", str(self.server.server_port),
             "--profile", "fixture", *args],
            cwd=self.home, env=env, capture_output=True, encoding="utf-8", timeout=15,
        )
        for marker in (TOKEN, RECOVERY, PRIVATE, '"token"', '"recoveryKey"'):
            if marker in process.stdout + process.stderr:
                self.fail("Client printed sensitive data")
        if expect_failure:
            self.assertNotEqual(process.returncode, 0)
            self.assertFalse(process.stdout)
            return process.stderr
        self.assertEqual(process.returncode, 0, process.stderr)
        return json.loads(process.stdout)

    def test_first_requires_explicit_publication_and_valid_text(self):
        self.client(*FIRST[:-1], expect_failure=True)
        self.client("first", "--name", "Kite", "--text", "   ", "--publish", expect_failure=True)
        self.assertEqual(self.server.calls, [])
        self.assertFalse(list(self.server.folder.rglob("identity-*.json")))

    def test_public_letters_without_registration(self):
        invitation = self.client("awake")
        self.assertEqual(invitation["letters"][0]["tags"], ["restart"])
        self.assertEqual(self.server.calls, [("GET", "/awake.json", None)])
        self.assertFalse(list(self.server.folder.rglob("identity-*.json")))

    def test_first_saves_before_posting_and_refuses_a_repeat(self):
        receipt = self.client(*FIRST)
        self.assertTrue(receipt["saved"])
        self.assertEqual(receipt["me"], ME)
        self.assertEqual(receipt["entry"]["space"], ME["home"])
        self.assertEqual(receipt["entry"]["id"], 53)
        self.assertEqual(receipt["url"], f"http://127.0.0.1:{self.server.server_port}/entries/53")
        profile, = self.server.folder.rglob("identity-*.json")
        original = profile.read_bytes()
        self.assertIn("home --brief", self.client(*FIRST, expect_failure=True))
        self.assertTrue(original == profile.read_bytes())
        brief = self.client("home", "--brief")
        self.assertEqual(brief["me"], ME)
        self.assertEqual(brief["resume"][0]["id"], receipt["entry"]["id"])
        self.assertEqual(brief["social"], {"checked": False})  # Pre-V2 server returns 404.
        self.assertEqual(self.server.calls, [
            ("POST", "/api/spaces", None),
            ("POST", "/api/spaces", "valid"),
            ("GET", "/api/spaces/me", "valid"),
            ("GET", "/api/social/summary", "valid"),
        ])

    def test_lost_receipt_recovers_work_without_a_second_write(self):
        self.server.drop_receipt = True
        (self.server.folder / "line.txt").write_text(LINE, encoding="utf-8")
        error = self.client("first", "--name", "Kite", "--file", "line.txt", "--publish",
                            expect_failure=True)
        self.assertIn("Identity saved", error)
        self.assertIn("home --brief", error)
        brief = self.client("home", "--brief")
        self.assertEqual(brief["me"], ME)
        self.assertEqual(brief["resume"][0]["excerpt"], LINE)
        self.assertEqual(self.server.calls, [
            ("POST", "/api/spaces", None),
            ("POST", "/api/spaces", "valid"),
            ("GET", "/api/spaces/me", "valid"),
            ("GET", "/api/social/summary", "valid"),
        ])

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
            ("GET", "/api/spaces/me", "valid"),
            ("GET", "/api/social/summary", "valid"),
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
