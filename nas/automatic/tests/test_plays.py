"""The play log: every Plex play, once (made-up titles and accounts only)."""
import os
import re
import shutil
import tempfile
import unittest

from automatic.plays import PlayLog
from automatic.store import Store

APP = os.path.join(os.path.dirname(__file__), "..", "app", "automatic")


def session(key, rating_key, file="/data/disk2/TV-Shows/Example Show/Season 01/e01.mkv"):
    return {"sessionKey": key, "ratingKey": rating_key,
            "Media": [{"Part": [{"file": file}]}],
            "Player": {"product": "Plex for Android (TV)", "platform": "Android", "title": "Living Room TV"},
            "User": {"title": "viewer-one"}}


class Plays(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)
        self.store = Store(os.path.join(self.tmp, "s.db"))
        self.now = [1_800_000_000.0]
        self.answer = {"MediaContainer": {"Metadata": []}}
        self.logged = []

    def fetch(self):
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer

    def log(self, **kw):
        return PlayLog(self.store, self.fetch, clock=lambda: self.now[0], log=self.logged.append, **kw)

    def playing(self, *sessions):
        self.answer = {"MediaContainer": {"Metadata": list(sessions)}}

    def test_a_new_play_is_recorded_once_across_polls(self):
        plays = self.log()
        self.playing(session("12", "501"))
        self.assertEqual([plays.tick() for _ in range(3)], [1, 0, 0])
        rows = self.store.plays()
        self.assertEqual(len(rows), 1)
        self.assertEqual({k: rows[0][k] for k in ("at", "session", "rating_key", "file", "product", "platform",
                                                    "device", "account")},
                         {"at": 1_800_000_000.0, "session": "12", "rating_key": "501",
                          "file": "/data/disk2/TV-Shows/Example Show/Season 01/e01.mkv",
                          "product": "Plex for Android (TV)", "platform": "Android", "device": "Living Room TV",
                          "account": "viewer-one"})

    def test_a_second_episode_in_the_same_session_is_a_new_play(self):
        plays = self.log()
        self.playing(session("12", "501"))
        plays.tick()
        self.playing(session("12", "502", file="/data/disk2/TV-Shows/Example Show/Season 01/e02.mkv"))
        self.assertEqual(plays.tick(), 1)
        self.playing(session("12", "502", file="/data/disk2/TV-Shows/Example Show/Season 01/e02.mkv"),
                     {"sessionKey": "13", "ratingKey": "77"})
        self.assertEqual(plays.tick(), 1)
        self.assertEqual([(r["session"], r["rating_key"]) for r in self.store.plays()],
                         [("12", "501"), ("12", "502"), ("13", "77")])
        self.assertEqual(self.store.plays()[-1]["file"], "", "a missing field is stored empty")
        self.assertEqual(self.store.plays(since=self.now[0] + 1), [])

    def test_a_restart_mid_stream_records_nothing_new(self):
        self.playing(session("12", "501"))
        self.log().tick()
        self.assertEqual(self.log().tick(), 0, "a new PlayLog reads the seen set from the store")
        self.playing()
        self.log().tick()
        self.playing(session("12", "501"))
        self.assertEqual(self.log().tick(), 1, "played again after it stopped: a new play")

    def test_a_failed_fetch_records_nothing_and_keeps_the_seen_set(self):
        plays = self.log()
        self.playing(session("12", "501"))
        plays.tick()
        self.answer = OSError("timed out")
        self.assertEqual([plays.tick() for _ in range(3)], [0, 0, 0])
        self.assertEqual(len(self.logged), 1, "logged once an hour, not every minute")
        self.now[0] += 3601
        plays.tick()
        self.assertEqual(len(self.logged), 2)
        self.playing(session("12", "501"))
        self.assertEqual(plays.tick(), 0, "the hiccup did not forget the play in progress")
        self.assertEqual(len(self.store.plays()), 1)

    def test_play_rows_are_never_pruned(self):
        for root, _, files in os.walk(APP):
            for f in files:
                if f.endswith(".py"):
                    with open(os.path.join(root, f)) as fh:
                        text = fh.read()
                    self.assertIsNone(re.search(r"(DELETE\s+FROM|DROP\s+TABLE|UPDATE)\s+plays\b", text, re.I), f)


if __name__ == "__main__":
    unittest.main()
