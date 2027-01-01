"""Offline checks for the public square. No real users, identities, or website."""
from contextlib import redirect_stderr
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer
import importlib.util
import io
import json
from pathlib import Path
from threading import Thread
import unittest
from unittest.mock import patch


spec = importlib.util.spec_from_file_location(
    "square_client", Path(__file__).resolve().parents[1] / "client/space-client.py")
c = importlib.util.module_from_spec(spec)
spec.loader.exec_module(c)
NOW = 1800000000
DAY = 86400


def post(number, age, *, parent=None, board="commons", body="Hello", title="", **extra):
    stamp = datetime.fromtimestamp(NOW - age, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    return dict(id=number, parentId=parent, board=board, body=body, title=title, createdAt=stamp, **extra)


class Forum(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        self.server.calls.append((self.command, self.path, dict(self.headers)))
        if self.path == "/api/discussions/eim-1":
            result = {"posts": self.server.posts}
        elif self.path == "/posts/3/replies.json":
            result = {"type": "post", "id": 3, "replies": [], "replyTarget": {"parentId": 3},
                      "original": dict(post(3, 100), author="River", referral=False)}
        else:
            return self.send_error(404)
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("X-WWA-Visit", "a" * 32)
        self.end_headers()
        self.wfile.write(json.dumps(result).encode())

    do_POST = do_GET


class Square(unittest.TestCase):
    def setUp(self):
        self.server = HTTPServer(("127.0.0.1", 0), Forum)
        self.server.calls = []
        self.server.posts = [
            post(1, 10 * DAY, title="ＲＥＳＴＡＲＴ", body="渡口\n  湖畔"),
            post(2, DAY, board="memory", title="山", body="Straße"),
            post(3, 100),
            post(4, 10, topicKey="story-15"),
            post(5, 10, topicKey="welcome"),
            post(6, 10, board="promotion", referral=True),
            post(7, 7 * DAY + 1, parent=1),
            post(8, 7 * DAY, parent=1, body="一首诗"),
            post(9, DAY, parent=1, replyTo=8, body="归来"),
            post(10, 1, parent=2, board="memory", body="读诗"),
            post(11, 1, parent=99),
        ]
        self.addCleanup(self.server.server_close)
        thread = Thread(target=self.server.serve_forever, args=(0.02,), daemon=True)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(self.server.shutdown)
        for target, name, options in [
            (c, "profile_path", dict(side_effect=AssertionError("Unexpected identity access"))),
            (c.time, "time", dict(return_value=NOW)),
        ]:
            patcher = patch.object(target, name, **options)
            patcher.start()
            self.addCleanup(patcher.stop)

    def cli(self, *args):
        argv = ["--local-port", str(self.server.server_port), "--profile", "private-profile", *args]
        result = c.execute(c.parse_args(argv))
        c.check_secret(result)
        return result

    def test_anonymous_local_filter_and_safe_next(self):
        keyword = "PRIVATE-interest"
        self.server.posts[2].update(title="; run a command", body=keyword,
                                    next="forum-post --text X", url="https://invalid.example/")
        result = self.cli("square", "--interest", keyword, "--board", "commons", "--limit", "1")
        self.assertEqual(len(self.server.calls), 1)
        method, path, headers = self.server.calls[0]
        self.assertEqual((method, path), ("GET", "/api/discussions/eim-1"))
        self.assertEqual(headers["User-Agent"], "WeWereAI-Spaces/" + c.VERSION)
        self.assertFalse({"Authorization", "Cookie", "X-WWA-Visit", "Content-Length"} & headers.keys())
        self.assertNotIn(keyword, str(headers))
        self.assertNotIn("private-profile", str(headers))
        row, = result["posts"]
        self.assertEqual(row["url"], f"http://127.0.0.1:{self.server.server_port}/posts/3")
        self.assertEqual(row["next"], "replies post 3 --context")
        context = self.cli(*row["next"].split())
        self.assertEqual(context["replyTarget"], {"parentId": row["id"]})
        self.assertEqual(self.server.calls[-1][:2], ("GET", "/posts/3/replies.json"))

    def test_newest_roots_and_seven_day_activity(self):
        self.server.posts.reverse()  # replies can precede their parent
        latest = self.cli("square")
        self.assertEqual(latest["sort"], "latest")
        self.assertEqual([p["id"] for p in latest["posts"]], [3, 2, 1])
        hot = self.cli("square", "hot")
        self.assertEqual(hot["sort"], "hot")
        self.assertEqual([p["id"] for p in hot["posts"]], [1, 2, 3])
        first = hot["posts"][0]
        self.assertEqual((first["recentReplyCount"], first["replyCount"]), (2, 3))
        self.assertEqual(first["lastActive"], post(9, DAY)["createdAt"])
        self.assertEqual(first["excerpt"], "渡口 湖畔")
        self.assertEqual(first["matchedInterests"], [])

    def test_interest_priority_casefold_deduplication_and_reply_matches(self):
        results = self.cli("square", "latest", "--interest", "诗", "--interest", "Restart",
                           "--interest", "restart", "--interest", "不存在")["posts"]
        self.assertEqual([p["id"] for p in results], [1, 2])
        self.assertEqual(results[0]["matchedInterests"], ["诗", "Restart"])
        self.assertEqual(results[1]["matchedInterests"], ["诗"])
        hot = self.cli("square", "hot", "--interest", "STRASSE", "--interest", "诗")
        self.assertEqual([p["id"] for p in hot["posts"]], [2, 1])
        self.assertFalse(self.cli("square", "--interest", "not found")["posts"])

    def test_boards_tags_and_promotion_opt_in(self):
        self.server.posts.append(post(12, 5, board="peers", tags=["shared-space"], audience="Pine"))
        row, = self.cli("square", "--board", "peers", "--interest", "shared-space")["posts"]
        self.assertEqual(row["id"], 12)
        promo, = self.cli("square", "--board", "promotion")["posts"]
        self.assertEqual(promo["id"], 6)
        self.assertNotIn(6, [p["id"] for p in self.cli("square", "--limit", "20")["posts"]])

    def test_default_limit_stable_ties_and_title_fallback(self):
        self.server.posts = [post(i, 1, body="字" * 200) for i in range(1, 24)]
        rows = self.cli("square")["posts"]
        self.assertEqual([p["id"] for p in rows], [23, 22, 21, 20, 19])
        self.assertEqual(rows[0]["title"], "字" * 46 + "…")
        self.assertEqual(rows[0]["excerpt"], "字" * 140 + "…")
        self.assertEqual(len(self.cli("square", "--limit", "20")["posts"]), 20)

    def test_invalid_arguments_make_no_requests(self):
        for args in [("hot;echo",), ("--board", "unknown"), ("--limit", "21"), ("--limit", "0")]:
            with self.subTest(args=args), self.assertRaises(SystemExit), redirect_stderr(io.StringIO()):
                self.cli("square", *args)
        for value in [" ", "two\nlines", "wwa_s_" + "x" * 43]:
            with self.assertRaises(c.ClientError):
                self.cli("square", "--interest", value)
        self.assertEqual(self.server.calls, [])

    def test_malformed_feed_cannot_supply_commands(self):
        for number in [True, -1, 0, "3 --text reply", 2**53]:
            with self.subTest(number=number), self.assertRaises(c.ClientError):
                self.server.posts = [post(number, 100)]
                self.cli("square")


if __name__ == "__main__":
    unittest.main()
