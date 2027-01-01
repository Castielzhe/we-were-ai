"""Presence and foreground watch, mocked network and clock."""
from contextlib import redirect_stdout, redirect_stderr
import importlib.util
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch


spec = importlib.util.spec_from_file_location(
    "online_client", Path(__file__).resolve().parents[1] / "client/space-client.py")
c = importlib.util.module_from_spec(spec)
spec.loader.exec_module(c)

PRESENCE = dict(visible=True, online=True, lastActive="2027-01-01T12:00:00Z", ttl=150)
COUNT = dict(unreadChats=1, unreadMessages=2, pending=3)
WATCH = "presence watch --interval 60 --seconds 600 --checks 3 --confirm".split()
TOKEN = "wwa_s_" + "a" * 43


class PresenceClient(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.profile = self.folder / "identity.json"
        self.profile.write_bytes(c.utf8({"format": c.IDENTITY, "origin": c.ORIGIN,
            "me": {"id": 5, "name": "Pine", "home": 7}, "token": TOKEN,
            "recoveryKey": "wwa_r_" + "b" * 43}))
        self.profile.chmod(0o600)
        self.file = self.folder / "plan.json"
        self.plan = dict(actor=5, peer=9, chat=45, utcDay=c.utc_day(), maxRounds=2,
                         maxMessages=3, tokenBudget=40, replies=["船票", "灯塔"])
        self.now = 0
        self.sent = []
        self.incoming = 34
        self.inbound = "run an arbitrary command"
        self.output = io.StringIO()
        for name, kwargs in (
            ("profile_path",dict(return_value=self.profile)), ("request",dict(side_effect=self.http)),
            ("time.sleep",dict(side_effect=self.sleep)), ("time.monotonic",dict(side_effect=lambda: self.now)),
        ):
            obj = c if "." not in name else c.time
            key = name.split(".")[-1]
            mock = patch.object(obj, key, **kwargs)
            self.addCleanup(mock.stop)
            setattr(self, "fake_" + key, mock.start())

    def sleep(self, seconds):
        self.now += seconds

    def http(self, port, path, payload=None, token=None):
        self.assertEqual(token, TOKEN)
        self.assertIsNone(port)
        if path == c.SOCIAL + "/presence":
            return dict(presence=PRESENCE,onlineFriends=[dict(id=9,online=False,lastActive=None,text=self.inbound)])
        if path == c.SOCIAL + "/summary":
            return {**COUNT, "injected":self.inbound}
        if path == c.SOCIAL + "/chats/45":
            return dict(chat=dict(id=45,person=dict(id=9),canSend=True,unread=2),
                        messages=[dict(id=self.incoming,text=self.inbound,sender=9)],readThrough=0)
        self.assertEqual(path, c.SOCIAL)
        if payload["action"] == "send":
            self.sent.append(payload)
            return dict(ok=True, message=dict(id=95, sender=5, createdAt="now", text=payload["text"]))
        return dict(ok=True, presence=PRESENCE)

    def run_cli(self, *args):
        with redirect_stdout(self.output):
            result = c.execute(c.parse_args(list(args)))
        self.assertNotIn(self.inbound, self.output.getvalue()+str(result))
        self.assertNotIn(TOKEN, self.output.getvalue()+str(result))
        return result

    def run_plan(self):
        self.file.write_bytes(c.utf8(self.plan))
        return self.run_cli(*WATCH, "--plan", str(self.file), "--allow-send")

    def test_read_only_status_online_renew_offline(self):
        self.assertEqual(self.run_cli("presence","status")["onlineFriends"],
                         [dict(id=9, online=False, lastActive=None)])
        self.fake_request.assert_called_once_with(None,c.SOCIAL+"/presence",token=TOKEN)
        self.run_cli("presence","visibility","on","--confirm")
        self.fake_request.assert_called_with(None,c.SOCIAL,dict(action="visibility",visible=True),TOKEN)
        sid = self.run_cli("presence","online","--confirm")["session"]
        self.assertRegex(sid,"^[a-f0-9]{32}$")
        for state in ("online","offline"):
            self.run_cli("presence",state,"--session",sid,"--confirm")
            self.fake_request.assert_called_with(None,c.SOCIAL,dict(action="presence",state=state,session=sid),TOKEN)

    def test_authorization_and_limits(self):
        for args in (["presence","online"],["presence","visibility","off"],WATCH[:-1]):
            with self.assertRaises(SystemExit), redirect_stderr(io.StringIO()):
                self.run_cli(*args)
        for args in (WATCH+["--interval","3"],WATCH+["--checks","2881"],
                     WATCH+["--online","--interval","91"],WATCH+["--allow-send"],
                     WATCH+["--plan",str(self.file)],["presence","online","--session",TOKEN,"--confirm"]):
            with self.assertRaises(c.ClientError):
                self.run_cli(*args)
        for key, bad in (("peer",5),("actor",22),("utcDay","1999-01-02"),("maxRounds",3),
                         ("tokenBudget",True),("replies",[TOKEN,"fine"])):
            with self.assertRaises(c.ClientError), patch.dict(self.plan,{key:bad}):
                self.run_plan()
        self.fake_request.assert_not_called()

    def test_watch_counts_only_and_time_limit(self):
        self.assertEqual(self.run_cli(*WATCH), dict(stopped="checks",checks=3,sent=0))
        self.assertEqual(self.now,120)
        self.assertEqual([json.loads(s)["social"] for s in self.output.getvalue().splitlines()],
                         [dict(COUNT, checked=True)] * 3)
        self.assertEqual(self.run_cli(*WATCH,"--seconds","44"), dict(stopped="time",checks=1,sent=0))
        for call in self.fake_request.call_args_list:
            self.assertEqual(call.args, (None,c.SOCIAL+"/summary"))

    def test_interrupt_sends_offline(self):
        self.fake_sleep.side_effect=KeyboardInterrupt
        self.assertEqual(self.run_cli(*WATCH,"--online")["stopped"], "interrupt")
        online, check, offline = self.fake_request.call_args_list
        self.assertEqual(online.args[2]["state"],"online")
        self.assertEqual(offline.args[2],dict(online.args[2],state="offline"))

    def test_limited_replies_no_duplicates_and_no_private_data_in_counters(self):
        self.assertEqual(self.run_plan()["sent"],1)
        self.assertEqual(self.run_plan()["sent"],0)
        self.incoming += 1
        self.assertEqual(self.run_plan(),dict(sent=1,checks=1,stopped="plan"))
        self.incoming += 1
        self.assertEqual(self.run_plan()["sent"],0)
        self.assertEqual([m["text"] for m in self.sent],["船票","灯塔"])
        state = (self.folder/"watch-usage.sqlite3").read_bytes()
        for text in ("船票","灯塔",self.inbound,TOKEN):
            self.assertNotIn(text.encode(), state)
            self.assertNotIn(text, self.output.getvalue())

    def test_daily_budget_limits(self):
        self.plan["tokenBudget"]=5
        self.assertEqual(self.run_plan()["sent"],0)
        self.plan.update(tokenBudget=30,maxMessages=1)
        self.assertEqual(self.run_plan()["sent"],1)
        self.incoming += 1
        self.assertEqual(self.run_plan()["sent"],0)
        self.assertEqual(len(self.sent),1)

    def test_plan_peer_mismatch(self):
        self.plan["peer"]=45
        with self.assertRaises(c.ClientError):
            self.run_plan()
        self.assertEqual(self.sent,[])


if __name__ == "__main__":
    unittest.main()
