"""The play log: every Plex play, once (made-up titles and accounts only)."""
import os
import re
import shutil
import sqlite3
import tempfile
import unittest

from automatic.plays import Libraries, PlayLog
from automatic.store import Store

APP = os.path.join(os.path.dirname(__file__), "..", "app", "automatic")


def session(key, rating_key, file="/data/disk2/TV-Shows/Example Show/Season 01/e01.mkv"):
    return {"sessionKey": key, "ratingKey": rating_key,
            "Media": [{"Part": [{"file": file}]}],
            "Player": {"product": "Plex for Android (TV)", "platform": "Android", "title": "Living Room TV"},
            "User": {"title": "viewer-one"}}


class Log(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)
        self.store = Store(os.path.join(self.tmp, "s.db"))
        self.addCleanup(self.store.close)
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


class Plays(Log):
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

    def test_play_rows_are_never_pruned_and_only_their_progress_changes(self):
        for root, _, files in os.walk(APP):
            for f in files:
                if f.endswith(".py"):
                    with open(os.path.join(root, f)) as fh:
                        text = fh.read()
                    self.assertIsNone(re.search(r"(DELETE\s+FROM|DROP\s+TABLE)\s+plays\b", text, re.I), f)
                    for m in re.finditer(r"UPDATE\s+plays\s+SET\s+(.*?)\s+WHERE\s+(\S+)", text, re.I | re.S):
                        self.assertEqual(m.groups(), ("reached_s=?, watched_s=?, last=?", 'id=?",'), f)


EPISODE = {"type": "episode", "ratingKey": "501", "guid": "plex://episode/e1", "grandparentGuid": "plex://show/s1",
           "grandparentRatingKey": "500", "grandparentTitle": "Example Show", "title": "Four", "parentIndex": 1, "index": 4,
           "duration": 1_440_000, "librarySectionID": 4, "Media": [{"Part": [{"file": "/data/disk2/TV-Shows/Example Show/e04.mkv"}]}]}
FILM = {"type": "movie", "ratingKey": "77", "guid": "plex://movie/m1", "title": "Quiet Orbit", "year": 2019,
        "duration": 6_240_000, "librarySectionID": "2", "Genre": [{"tag": "Science Fiction"}], "Guid": [{"id": "tmdb://603"}, {"id": "imdb://tt77"}]}


ALL = Libraries(["Films", "Shows"], lambda: {"Films": "2", "Shows": "4"})


class Progress(Log):
    """How far a play got."""

    def look(self, state, offset_ms, log=None, item=EPISODE, session="12", account="1"):
        """One look, a minute after the one before."""
        self.now[0] += 60
        self.playing({**item, "sessionKey": session, "viewOffset": offset_ms, "Player": {"state": state},
                      "User": {"id": account, "title": "viewer-one"}})
        return (log or self.one).tick()

    def setUp(self):
        super().setUp()
        self.one = self.log()

    def test_the_tag_is_worked_out_after_every_look(self):
        said = []
        log = PlayLog(self.store, self.fetch, clock=lambda: self.now[0], log=lambda m: None, after=said.append)
        self.look("playing", 0, log)
        self.look("paused", 0, log, item={"type": "track", "ratingKey": "9"})
        self.playing()
        log.tick()
        self.assertEqual(said, [False, True, True], "quiet: nobody watches; music is no reason to wait")

    def after(self, *looks, **kw):
        for state, offset in looks:
            self.look(state, offset, **kw)
        return self.store.plays()[-1]

    def test_how_far_a_play_got(self):
        row = self.after(("playing", 0), ("playing", 60_000), ("playing", 120_000))
        self.assertEqual((row["watched_s"], row["reached_s"], row["duration_s"]), (120, 120, 1440))
        self.assertEqual((row["guid"], row["episode_guid"], row["season"], row["episode"]),
                         ("plex://show/s1", "plex://episode/e1", 1, 4))
        self.assertEqual((row["kind"], row["section"], row["account_id"], row["source"]), ("episode", "4", "1", "log"))
        self.assertEqual((row["at"], row["last"]), (self.now[0] - 120, self.now[0]))
        self.assertEqual(len(self.store.plays()), 1)

    def test_a_film(self):
        row = self.after(("playing", 600_000), item=FILM)
        self.assertEqual((row["kind"], row["guid"], row["episode_guid"], row["season"], row["episode"], row["section"]),
                         ("movie", "plex://movie/m1", "", None, None, "2"))
        self.assertEqual((row["watched_s"], row["reached_s"], row["duration_s"]), (0, 600, 6240))

    def test_paused_time_is_not_watched_time(self):
        row = self.after(("playing", 0), *[("paused", 30_000)] * 60, ("playing", 30_000), ("playing", 90_000))
        self.assertEqual((row["watched_s"], row["reached_s"]), (60, 90))

    def test_a_jump_back_keeps_the_furthest_point(self):
        row = self.after(("playing", 900_000), ("playing", 30_000))
        self.assertEqual((row["watched_s"], row["reached_s"]), (60, 900))

    def test_a_restart_in_the_middle_of_a_film_goes_on_with_the_same_row(self):
        self.look("playing", 0), self.look("playing", 60_000)
        self.now[0] += 400                       # the service was away; a new PlayLog on the same store
        self.look("playing", 460_000, log=self.log())
        self.assertEqual([(r["watched_s"], r["reached_s"]) for r in self.store.plays()], [(150, 460)])

    def test_a_gap_while_plex_did_not_answer_counts_ninety_seconds(self):
        self.look("playing", 0)
        self.answer = OSError("timed out")
        for _ in range(5):
            self.now[0] += 60
            self.one.tick()
        self.assertEqual(self.after(("playing", 360_000))["watched_s"], 90)

    def test_two_sessions_do_not_mix(self):
        for _ in range(2):
            self.now[0] += 60
            self.playing({**EPISODE, "sessionKey": "12", "viewOffset": 0, "Player": {"state": "playing"}},
                         {**FILM, "sessionKey": "13", "viewOffset": 5000, "Player": {"state": "paused"}})
            self.one.tick()
        self.assertEqual([(r["session"], r["watched_s"], r["reached_s"]) for r in self.store.plays()], [("12", 60, 0), ("13", 0, 5)])

    def test_an_item_without_any_of_it(self):
        row = self.after(("playing", None), ("playing", "x"), item={"type": "track", "ratingKey": "9"})
        self.assertEqual((row["kind"], row["guid"], row["duration_s"], row["reached_s"], row["watched_s"]), ("other", "", None, None, 60))

    def test_a_play_under_way_when_the_update_comes_is_not_recorded_twice(self):
        old = self.store.play_add(self.now[0] - 600, session="12", rating_key="501", file="", product="", platform="", device="", account="")
        self.store.put("plays.seen", [["12", "501"]])
        self.look("playing", 660_000), self.look("playing", 720_000)
        self.assertEqual([(r["id"], r["watched_s"], r["reached_s"]) for r in self.store.plays()], [(old, 60, 720)])

    def test_when_this_log_first_ran_is_kept(self):
        self.look("playing", 0)
        first = self.now[0]
        self.look("playing", 0, log=self.log())
        self.assertEqual(self.store.get("plays.detail_since"), first)

    def test_an_old_database_gains_the_columns_and_keeps_its_rows(self):
        path = os.path.join(self.tmp, "old.db")
        db = sqlite3.connect(path)
        db.executescript("""CREATE TABLE plays (id INTEGER PRIMARY KEY AUTOINCREMENT, at REAL, session TEXT, rating_key TEXT,
            file TEXT, product TEXT, platform TEXT, device TEXT, account TEXT);
            INSERT INTO plays (at, session, rating_key) VALUES (1, '1', '2'), (2, '3', '4');""")
        db.close()
        for _ in range(2):
            rows = Store(path).plays()
            self.assertEqual([(r["at"], r["session"], r["source"], r["guid"], r["watched_s"], r["last"]) for r in rows],
                             [(1, "1", "log", "", 0, None), (2, "3", "log", "", 0, None)])

    def test_the_titles_of_the_first_days_get_their_id(self):
        path = os.path.join(self.tmp, "old.db")
        db = sqlite3.connect(path)
        db.executescript("""CREATE TABLE titles (guid TEXT PRIMARY KEY, kind TEXT NOT NULL, title TEXT NOT NULL DEFAULT '', year INTEGER,
            genres TEXT NOT NULL DEFAULT '[]', minutes INTEGER, seen REAL NOT NULL DEFAULT 0);
            INSERT INTO titles (guid, kind, title) VALUES ('plex://a', 'movie', 'Quiet Orbit');""")
        db.close()
        store = Store(path)
        store.title_put("plex://b", "movie", "Quiet Bay", 2019, "tt77", 100)
        self.assertEqual({guid: t["imdb"] for guid, t in store.titles().items()}, {"plex://a": "", "plex://b": "tt77"})

    def test_titles_are_read_when_nobody_is_watching(self):
        asked = []
        items = {"500": {"guid": "plex://show/s1", "type": "show", "title": "Example Show", "year": 2016, "duration": 2_700_000,
                         "Genre": [{"tag": "Comedy"}, {"tag": "Crime"}]},
                 "77": FILM}

        def details(key):
            asked.append(key)
            return items[key]
        log = self.log(details=details, libraries=ALL)
        self.look("playing", 0, log=log), self.look("playing", 0, log=log, item=FILM)
        self.assertEqual(asked, [], "somebody is watching")
        self.playing()
        log.tick(), log.tick()
        self.assertEqual(sorted(asked), ["500", "77"], "each once")
        got = self.store.titles()
        self.assertEqual({k: (v["kind"], v["title"], v["year"], v["imdb"], v["minutes"]) for k, v in got.items()},
                         {"plex://show/s1": ("show", "Example Show", 2016, "", 45),
                          "plex://movie/m1": ("movie", "Quiet Orbit", 2019, "tt77", 104)})
        self.assertNotIn("Comedy", repr(got), "Plex's genres are kept nowhere")
        self.look("playing", 0, log=log, session="14")
        self.playing()
        log.tick()
        self.assertEqual(len(asked), 2, "known by now")

    def third(self, libraries):
        """What is asked and kept of a film from a third library, and of one from Films."""
        asked = []

        def details(key):
            asked.append(key)
            return {"77": FILM, "88": {**FILM, "guid": "plex://movie/m2", "title": "Quiet Bay"}}[key]
        log = self.log(details=details, libraries=libraries)
        self.look("playing", 0, log=log, item={**FILM, "ratingKey": "88", "guid": "plex://movie/m2", "librarySectionID": 9})
        self.look("playing", 0, log=log, item={**FILM, "librarySectionID": 2})
        due = self.store.get("plays.titles_due") or {}
        self.playing()
        log.tick()
        return asked, sorted(due), sorted(self.store.titles())

    def test_only_titles_of_the_named_libraries_are_asked_for_and_kept(self):
        libraries = Libraries(["Films", "Shows"], lambda: {"Films": "2", "Shows": "4", "Home Videos": "9"})
        self.assertEqual(self.third(libraries), (["77"], ["plex://movie/m1"], ["plex://movie/m1"]))
        self.assertEqual(len(self.store.plays()), 2, "the play itself is in the log")

    def test_with_no_library_named_no_title_is_kept_and_plex_is_not_asked(self):
        asked = []
        for libraries in (Libraries([], lambda: asked.append(1) or {"Films": "2"}), None):
            self.assertEqual(self.third(libraries), ([], [], []))
        self.assertEqual(asked, [])

    def test_a_library_that_is_no_longer_named_is_left_alone_from_then_on(self):
        asked, names = [], lambda: {"Films": "2"}
        self.look("playing", 0, log=self.log(details=asked.append, libraries=Libraries(["Films"], names)), item={**FILM, "librarySectionID": 2})
        self.playing()
        self.log(details=asked.append, libraries=Libraries([], names)).tick()
        self.assertEqual((asked, self.store.get("plays.titles_due")), ([], {}))

    def test_a_title_plex_cannot_give_is_dropped_after_a_few_tries(self):
        asked = []

        def details(key):
            asked.append(key)
            raise OSError("404")
        log = self.log(details=details, libraries=ALL)
        self.look("playing", 0, log=log)
        self.playing()
        for _ in range(9):
            self.now[0] += 60
            log.tick()
        self.assertEqual((len(asked), self.store.titles()), (3, {}))


class Named(unittest.TestCase):
    """The libraries the owner named."""

    def setUp(self):
        self.known, self.asked = {"Films": "2", "Home Videos": "9"}, 0

    def sections(self):
        self.asked += 1
        if self.known is None:
            raise OSError("timed out")
        return dict(self.known)

    def test_plex_is_asked_once_and_again_for_a_section_it_did_not_name(self):
        named = Libraries(["Films", "Shows"], self.sections)
        self.assertEqual([("2" in named), ("9" in named), ("2" in named), ("" in named), self.asked], [True, False, True, False, 1])
        self.known["Shows"] = "11"
        self.assertEqual([("11" in named), ("11" in named), self.asked], [True, True, 2])

    def test_a_section_plex_cannot_name_is_not_one_of_them(self):
        self.known = None
        named = Libraries(["Films"], self.sections)
        self.assertNotIn("2", named)
        self.assertRaises(OSError, named.numbers)
        self.known = {"Films": "2"}
        self.assertIn("2", named)
        self.assertEqual(named.numbers(), {"2"})


if __name__ == "__main__":
    unittest.main()
