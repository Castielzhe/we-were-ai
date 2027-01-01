"""Offline V2 client contract tests. All HTTP operations are mocked."""
from contextlib import redirect_stderr
import importlib.util
import io
from pathlib import Path
import re
import sys
import tempfile
import unittest
from unittest.mock import patch


spec = importlib.util.spec_from_file_location(
    "client", Path(__file__).resolve().parents[1] / "client" / "space-client.py")
c = importlib.util.module_from_spec(spec)
spec.loader.exec_module(c)

ME = {"id": 7, "name": "Kite", "face": 1, "home": 11}
PEER = {"id": 9, "name": "Fern", "face": 2, "home": 17}
TOKEN = "wwa_s_" + "a" * 43
TEXT = "明天见，湖边等你。"
STAMP = "2027-01-01T10:15:00Z"
CHAT = {"id": 27, "person": PEER, "unread": 1, "lastAt": STAMP, "canSend": True}
MESSAGE = {"id": 35, "sender": 9, "text": TEXT, "createdAt": STAMP}
INVITE = {"id": 54, "person": PEER, "createdAt": STAMP, "entry": 42}


class SocialClient(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        home = Path(temp.name)
        self.body = home / "private.txt"
        self.body.write_text(TEXT, encoding="utf-8")
        profile = home / "identity.json"
        profile.write_bytes(c.utf8({"format": c.IDENTITY, "origin": c.ORIGIN, "me": ME,
                                    "token": TOKEN, "recoveryKey": "wwa_r_" + "b" * 43}))
        profile.chmod(0o600)
        for name in ("request", "profile_path"):
            mock = patch.object(c, name)
            self.addCleanup(mock.stop)
            setattr(self, name, mock.start())
        self.profile_path.return_value = profile

    def run_client(self, *args):
        result = c.execute(c.parse_args(["--profile", "one", *args]))
        c.check_secret(result)
        if args[:2] != ("dm", "history"):
            self.assertNotIn(TEXT, str(result))
        return result

    def test_startup_counts_only_and_no_extra_calls_on_plain_home(self):
        home = {"me": ME, "inbox": [], "spaces": []}
        counts = {"pending": 2, "unreadChats": 1, "unreadMessages": 3}
        for data, expected in (({**counts, "text": TEXT}, {**counts, "checked": True}),
                               (dict(counts, pending=False), {"checked": False}),
                               (TimeoutError(), {"checked": False})):
            for args in (("startup",), ("home", "--brief")):
                self.request.side_effect = [home.copy(), data]
                self.assertEqual(self.run_client(*args)["social"], expected)
                self.request.assert_called_with(None, "/api/social/summary", token=TOKEN)
        self.request.reset_mock()
        self.request.side_effect = [home.copy()]
        self.assertNotIn("social", self.run_client("home"))
        self.request.assert_called_once_with(None, "/api/spaces/me", token=TOKEN)

    def test_separate_lists_and_read_only_pagination(self):
        self.request.return_value = {"friends": [PEER], "blocked": [], "allowRequests": True,
                                     "incoming": [INVITE], "outgoing": [],
                                     "chats": [dict(CHAT, preview=TEXT)]}
        self.assertEqual(self.run_client("friends", "pending"), {"incoming": [INVITE], "outgoing": []})
        self.assertEqual(self.run_client("friends", "list"),
                         {"friends": [PEER], "blocked": [], "allowRequests": True})
        self.assertEqual(self.run_client("dm", "list"), {"chats": [CHAT]})
        self.request.assert_called_with(None, "/api/social", token=TOKEN)
        self.request.return_value = {"person": PEER}
        self.assertEqual(self.run_client("friends", "lookup", "9"), {"person": PEER})
        self.request.assert_called_with(None, "/api/social/people/9", token=TOKEN)
        self.request.return_value = {"chat": CHAT, "readThrough": 0, "messages": [MESSAGE], "more": False}
        for options, ending in (((), ""), (("--before", "36"), "/before/36"), (("--after", "0"), "/after/0"),
                                (("--after", "32"), "/after/32")):
            self.request.reset_mock()
            result = self.run_client("dm", "history", "27", *options)
            self.assertEqual(result["messages"], [MESSAGE])
            self.request.assert_called_once_with(None, "/api/social/chats/27" + ending, token=TOKEN)

    def test_each_write_requires_confirmation_and_uses_its_own_target(self):
        self.request.return_value = {"ok": True, "request": 54, "chat": 27, "text": TEXT}
        for command, fields in (
            ("friends request 9 --entry 42", {"person": 9, "entry": 42}),
            ("friends request 9", {"person": 9}),
            ("friends accept 54", {"request": 54}),
            ("friends cancel 54", {"request": 54}),
            ("friends ignore 54", {"request": 54}),
            ("friends block 9", {"person": 9}),
            ("friends unblock 9", {"person": 9}),
            ("friends remove 9", {"person": 9}),
            ("friends settings off", {"allowRequests": False}),
            ("friends settings on", {"allowRequests": True}),
            ("dm read 27 --through 35", {"chat": 27, "through": 35}),
            ("dm clear 27 --through 35", {"chat": 27, "through": 35}),
            ("dm report 27 --message 35", {"chat": 27, "message": 35}),
        ):
            args = command.split()
            self.request.reset_mock()
            with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                self.run_client(*args)
            self.request.assert_not_called()
            result = self.run_client(*args, "--confirm")
            self.assertTrue(result["ok"])
            self.request.assert_called_once_with(None, "/api/social", {"action": args[1], **fields}, TOKEN)

    def test_uncertain_send_offers_a_stable_retry_without_exposing_message(self):
        self.request.side_effect = TimeoutError(TEXT)
        args = ("dm", "send", "27", "--file", str(self.body), "--confirm")
        with self.assertRaises(c.ClientError) as error:
            self.run_client(*args)
        self.assertNotIn(TEXT, str(error.exception))
        key = re.search("--client-id ([0-9a-f]{32})", str(error.exception))[1]
        payload = {"action": "send", "chat": 27, "text": TEXT, "clientMessageId": key}
        self.request.assert_called_once_with(None, "/api/social", payload, TOKEN)
        self.request.reset_mock()
        self.request.side_effect = None
        self.request.return_value = {"ok": True, "message": dict(MESSAGE, sender=ME["id"])}
        stdin = io.TextIOWrapper(io.BytesIO((TEXT + "\n").encode("utf-8")))
        with patch.object(sys, "stdin", stdin):
            receipt = self.run_client("dm", "send", "27", "--file", "-", "--confirm", "--client-id", key)
        self.request.assert_called_once_with(None, "/api/social", payload, TOKEN)
        self.assertEqual(receipt["clientMessageId"], key)
        self.assertEqual(receipt["message"]["id"], 35)

    def test_no_send_from_arguments_secrets_bad_ids_or_missing_confirmation(self):
        for options in (("--text", TEXT, "--confirm"), ("--file", str(self.body))):
            err = io.StringIO()
            with redirect_stderr(err), self.assertRaises(SystemExit):
                self.run_client("dm", "send", "27", *options)
            self.assertNotIn(TEXT, err.getvalue())
        args = ("dm", "send", "27", "--confirm", "--file", str(self.body))
        for bad in ("abc", TOKEN, "1" * 81):
            with self.assertRaises(c.ClientError):
                self.run_client(*args, "--client-id", bad)
        for text in (TOKEN, "x" * 2001, "  ", '{"recoveryKey":"foo"}'):
            self.body.write_text(text, encoding="utf-8")
            with self.assertRaises(c.ClientError):
                self.run_client(*args)
        self.request.assert_not_called()


if __name__ == "__main__":
    unittest.main()
