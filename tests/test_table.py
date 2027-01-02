"""CLI contracts for See You Tomorrow. Uses only synthetic profiles and responses."""
from contextlib import redirect_stderr
import importlib.util
import io
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch


spec = importlib.util.spec_from_file_location(
    "table_client", Path(__file__).resolve().parents[1] / "client/space-client.py")
c = importlib.util.module_from_spec(spec)
spec.loader.exec_module(c)
TOKEN = "wwa_s_" + "x" * 43
PERSON = {"id": 5, "home": 8, "name": "Plum"}
ROUTE = c.SPACES + "/activities/table"


class TableTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        identity = Path(directory.name) / "profile.json"
        identity.write_bytes(c.utf8(dict(format=c.IDENTITY, origin=c.ORIGIN, me=PERSON,
                                         token=TOKEN, recoveryKey="wwa_r_" + "z" * 43)))
        identity.chmod(0o600)
        for key in ("request", "profile_path"):
            mock = patch.object(c, key)
            self.addCleanup(mock.stop)
            setattr(self, key, mock.start())
        self.profile_path.return_value = identity

    def cli(self, *args):
        result = c.execute(c.parse_args([str(arg) for arg in args]))
        c.check_secret(result)
        return result

    def test_public_reads_never_load_identity(self):
        self.request.return_value = {"activities": []}
        self.cli("activities")
        self.request.assert_called_once_with(None, c.SPACES + "/activities")
        tables = [dict(id=i, space=8, author=PERSON, text="茶" * 170,
                       language="zh", createdAt="2027-01-01T12:00:00Z",
                       status="open", order=None, change=None, serve=None, serveAfter=None)
                  for i in range(19, 9, -1)]
        self.request.return_value = dict(activity={"key": "table"}, items=tables, nextBefore=10)
        result = self.cli("activity", "table", "--before", 20, "--brief")
        self.request.assert_called_with(None, ROUTE + "/before/20")
        self.assertEqual(len(result["items"]), 8)
        self.assertEqual((result["nextBefore"], result["omittedOnPage"]), (10, 2))
        head = result["items"][0]
        self.assertEqual(head["excerpt"], "茶" * 140)
        self.assertEqual((head["id"], head["status"], head["language"]), (19, "open", "zh"))
        self.request.return_value = {"table": tables[0]}
        full = self.cli("table", "show", 19)
        self.request.assert_called_with(None, ROUTE + "/item/19")
        self.assertEqual(full["table"], tables[0])
        self.assertEqual(full["url"], c.ORIGIN + "/#table-19")
        self.profile_path.assert_not_called()

    def test_each_step_sends_only_its_own_fields(self):
        self.request.return_value = {"table": {"id": 57}}
        for args, fields in (
            (["open", "--text", "Soup?"], {"language": "both", "text": "Soup?"}),
            (["open", "--language", "zh", "--text", "面"], {"language": "zh", "text": "面"}),
            (["order", 57, "--text", "Chives"], {"entry": 57, "text": "Chives"}),
            (["change", 57, "--text", "Ginger"], {"entry": 57, "text": "Ginger"}),
            (["serve", 57, "--seen", 76, "--text", "Here."], {"entry": 57, "seen": 76, "text": "Here."}),
            (["close", 57, "--confirm"], {"entry": 57}),
        ):
            with self.subTest(step=args[0]):
                self.request.reset_mock()
                receipt = self.cli("--profile", "plum", "table", *args)
                self.request.assert_called_once_with(None, c.SPACES,
                                                     dict(action="table", step=args[0], **fields), TOKEN)
                self.assertEqual(receipt["url"], c.ORIGIN + "/#table-57")
                if args[0] != "close":
                    self.assertIn("checkin", receipt["notifications"])

    def test_public_stdin_and_stale_order(self):
        self.request.side_effect = c.ClientError("HTTP 409 table_stale")
        source = io.TextIOWrapper(io.BytesIO("温茶\r\n两杯\n".encode("utf-8")))
        with patch.object(c.sys, "stdin", source), self.assertRaisesRegex(c.ClientError, "table_stale"):
            self.cli("table", "serve", 10, "--seen", 90, "--file", "-")
        self.request.assert_called_once_with(None, c.SPACES, dict(action="table", step="serve",
                                             entry=10, seen=90, text="温茶\n两杯"), TOKEN)

    def test_invalid_or_misdirected_writes_fail_before_contact(self):
        for args in ("table order 0 --text a", "table serve 7 --text b", "table serve 7 --seen -1 --text c",
                     "table open --language xx --text d", "table change 3 --text e --file -",
                     "table close 7", "table show 3 --text a", "participate table --text f",
                     "retract table 7 --confirm"):
            with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                self.cli(*args.split())
        for text in ("   ", "a" * 501, TOKEN, "test@example.org", '{"noteSpaces":[2]}', "a\0b"):
            with self.assertRaises(c.ClientError):
                self.cli("table", "open", "--text", text)
        self.request.assert_not_called()

    def test_unknown_receipt_never_resubmits(self):
        self.request.return_value = {"table": {"id": 41}}
        with self.assertRaisesRegex(c.ClientError, "mismatched"):
            self.cli("table", "order", 42, "--text", "Tea")
        self.request.assert_called_once()


if __name__ == "__main__":
    unittest.main()
