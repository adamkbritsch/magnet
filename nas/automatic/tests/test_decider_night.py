"""One whole night with the service's own parts: the key, the test, a play, the rows (a made-up AI, made-up titles)."""
import http.server
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest
import urllib.request
from dataclasses import asdict
from datetime import datetime
from unittest import mock
from zoneinfo import ZoneInfo

from automatic import __main__ as service
from automatic.api import API, make_handler
from automatic.catalogue import FILE, Found
from automatic.plays import PlayLog
from automatic.store import Store
from fake_ai import FakeAI
from test_decider_rows import read_order

ZONE = ZoneInfo("Europe/Berlin")
KEY = "made-up-key-0123456789"
EPISODE = {"type": "episode", "ratingKey": "501", "guid": "plex://episode/e1", "grandparentGuid": "plex://show/s1", "grandparentRatingKey": "500",
           "librarySectionID": "4", "parentIndex": 1, "index": 1, "duration": 3_000_000, "sessionKey": "12", "User": {"id": "1", "title": "viewer-one"},
           "Media": [{"Part": [{"file": "/data/disk2/TV-Shows/Example Show/secret-name.mkv"}]}]}
SHOW = {"type": "show", "title": "Example Show", "year": 2016, "Genre": [{"tag": "Western"}], "Guid": [{"id": "imdb://tt500"}], "duration": 3_000_000}


def last_first(body):
    """An AI that likes the highest number in a title best. It reads the ids from the page, as a real one must."""
    page = body["messages"][-1]["content"]
    if "# Tonight's list" not in page:
        return '{"ok": true}'
    lines = page.split("# Tonight's list\n\n")[1].split("\n\n")[0].split("\n")[1:]
    rows = sorted(([*line.split(" | ")] for line in lines), key=lambda c: -int((re.findall(r"\d+$", c[1]) or ["0"])[0]))
    return json.dumps({"what_matters": "x", "first": [{"title": c[1], "id": int(c[0]), "why": "It fits.", "codes": ["good_scores"]} for c in rows[:10]],
                       "next": [int(c[0]) for c in rows[10:30]], "note": ""})


class WholeNight(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)
        self.folder = os.path.join(self.tmp, "rows")
        os.makedirs(self.folder)
        self.lines, self.playing = [], []
        for p in (mock.patch.dict(os.environ, {"OWNER_TZ": "Europe/Berlin", "OWNER_ACCOUNT": "1", "DECIDER_ROWS": "on", "ROWS_DIR": self.folder,
                                               "DECIDER_LIBRARIES": "Films|Shows", "DECIDER_DAYS": ""}),
                  mock.patch.object(service, "log", self.lines.append)):
            p.start()
            self.addCleanup(p.stop)
        self.at("2027-04-19", "20:00")
        self.store = Store(os.path.join(self.tmp, "automatic.db"))
        self.addCleanup(self.store.close)
        plex = types.SimpleNamespace(get=lambda path: {"Directory": [{"title": "Films", "key": "2"}, {"title": "Shows", "key": "4"}]}
                                     if path == "/library/sections" else {"Metadata": [SHOW]})
        with open(os.path.join(self.tmp, FILE), "w") as f:
            json.dump({"loaded": 0, "asked": ["tt500"], "sets": [], "titles": [
                asdict(Found("tt500", "show", "Example Show", "", 2016, None, ("drama",), 50, 1, 7.0, 10, ()))]}, f)
        api = types.SimpleNamespace(streaming=lambda: False)
        service.start_catalogue(self.store, api, self.tmp)
        self.decider = service.make_decider(self.store, self.tmp, plex, api.catalogue)
        self.tags = service.make_tags(self.store, None, plex)
        self.decider.clock.clock = self.tags.clock.clock = lambda: self.now
        self.rows = service.make_rows(self.decider)
        self.plays = PlayLog(self.store, lambda: {"MediaContainer": {"Metadata": self.playing}}, clock=lambda: self.now, log=self.lines.append,
                             details=lambda key: plex.get(f"/library/metadata/{key}")["Metadata"][0], after=self.tags.tick,
                             libraries=self.decider.libraries)
        gate = types.SimpleNamespace(qbit=types.SimpleNamespace(configured=True, blocked=False, last_error=""), known={})
        api = API(gate, None, self.store, "tok", ("/downloads/", "/seedbox/downloads/"), log=self.lines.append)
        api.decider = self.decider
        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), make_handler(api))
        threading.Thread(target=srv.serve_forever, args=(0.01,), daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        self.url = f"http://127.0.0.1:{srv.server_address[1]}/v1/decider"

    def at(self, day, hhmm):
        self.now = datetime.fromisoformat(f"{day}T{hhmm}:00").replace(tzinfo=ZONE).timestamp()

    def call(self, method="GET", path="", body=None):
        r = urllib.request.Request(self.url + path, data=body and json.dumps(body).encode(), method=method, headers={"Authorization": "Bearer tok"})
        with urllib.request.urlopen(r, timeout=10) as resp:
            return json.load(resp)

    def night(self, day):
        """The script's list at 03:20, then every half minute to 04:00."""
        self.at(day, "03:20")
        made = datetime.fromtimestamp(self.now, ZoneInfo("UTC")).strftime("%Y-%m-%dT%H:%M:%SZ")

        def titles(first, word):
            return {"shown": [first], "titles": [{"id": first + n, "imdb": f"tt{first + n}", "title": f"{word} {n}", "year": 2001, "minutes": 100}
                                                  for n in range(22)]}
        with open(os.path.join(self.folder, "candidates.json"), "w") as f:
            json.dump({"version": 2, "made": made, "rows": {"films": titles(1000, "Quiet Bay"), "shows": titles(5000, "Kestrel")}}, f)
        for _ in range(80):
            self.now += 30
            self.rows.tick()

    def test_a_whole_night_then_one_without_the_ai(self):
        for style in ("openai", "claude"):
            with self.subTest(style):
                if style == "claude":
                    self.doCleanups()
                    self.setUp()
                self.whole(style)

    def whole(self, style):
        ai = FakeAI(style, good=last_first)
        self.addCleanup(ai.close)
        # the key, by the owner's command
        app = os.path.join(os.path.dirname(os.path.abspath(service.__file__)), "..")
        done = subprocess.run([sys.executable, "-m", "automatic.decider.key", ai.url], input=KEY + "\n", capture_output=True, text=True,
                              env={**os.environ, "DATA_DIR": self.tmp, "PYTHONPATH": app, "PYTHONDONTWRITEBYTECODE": "1"})
        self.assertEqual((done.returncode, KEY in done.stdout + done.stderr), (0, False), done.stderr)
        # connected and tested
        self.assertEqual(self.call("PUT", "/connection", {"style": style, "address": ai.url, "model": "made-up-1"})["rows"]["why_not"], "its test hasn't passed")
        self.call("POST", "/test", {})
        for _ in range(500):
            if not self.decider.testing:
                break
            time.sleep(0.01)
        status = self.call()
        self.assertEqual((status["rows"]["on"], status["rows"]["why_not"], status["connection"]["test"]["passed"]), (True, "", True), status)
        # an evening: twenty minutes of an episode
        for minute in range(21):
            self.playing = [{**EPISODE, "viewOffset": minute * 60_000, "Player": {"state": "playing"}}]
            self.plays.tick()
            self.now += 60
        self.playing = []
        self.plays.tick()
        self.assertEqual([(t["guid"], t["start"], t["until"]) for t in self.store.tags()], [("plex://show/s1", "2027-04-19", "2027-08-19")])
        # the night
        ai.seen.clear()
        self.night("2027-04-20")
        path = os.path.join(self.folder, "order.json")
        self.assertEqual(read_order(path, "2027-04-20"), {"films": list(range(1021, 999, -1)), "shows": list(range(5021, 4999, -1))})
        self.assertEqual(self.call()["rows"]["last"], {"night": "2027-04-20", "result": {"films": "ordered", "shows": "ordered"}})
        self.assertEqual(len(ai.seen), 2)
        for _, headers, body in ai.seen:
            self.assertIn(KEY, headers["authorization" if style == "openai" else "x-api-key"])
            page = body["messages"][-1]["content"]
            self.assertIn("Example Show | 2016 | drama | watching", page)
            self.assertNotRegex(json.dumps(body), "secret-name|viewer-one|/data/|plex://|" + KEY)
        # the next night the AI is away
        ai.close()
        self.night("2027-04-21")
        self.assertEqual(read_order(path, "2027-04-21"), {})
        self.assertEqual(self.call()["rows"]["last"], {"night": "2027-04-21", "result": dict.fromkeys(("films", "shows"), "it can't be reached")})
        self.assertNotIn("decider-ai", self.store.get("attention.posted") or {})
        self.assertEqual(len(self.store.tags()), 1)
        # the key is in its file and nowhere else
        self.store._exec("PRAGMA wal_checkpoint(TRUNCATE)")
        for name in os.listdir(self.tmp):
            if os.path.isfile(os.path.join(self.tmp, name)) and name != "decider-key.json":
                with open(os.path.join(self.tmp, name), "rb") as f:
                    self.assertNotIn(KEY.encode(), f.read(), name)
        self.assertNotIn(KEY, "\n".join(map(str, self.lines)))


if __name__ == "__main__":
    unittest.main()
