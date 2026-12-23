"""Reading the plays Tautulli kept (made-up titles only)."""
import contextlib
import io
import json
import os
import pathlib
import sqlite3
import tempfile
import unittest

import tautulli_plays

HISTORY = ("id INTEGER PRIMARY KEY, reference_id INTEGER, started INTEGER, stopped INTEGER, rating_key INTEGER, user_id INTEGER, user TEXT, "
           "ip_address TEXT, paused_counter INTEGER, grandparent_rating_key INTEGER, media_type TEXT, section_id INTEGER, view_offset INTEGER, live INTEGER")
META = ("id INTEGER PRIMARY KEY, title TEXT, grandparent_title TEXT, media_index INTEGER, parent_media_index INTEGER, year INTEGER, "
        "duration INTEGER, guid TEXT, genres TEXT")


class Reading(unittest.TestCase):
    def setUp(self):
        fd, self.path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        self.addCleanup(os.remove, self.path)
        self.db = sqlite3.connect(self.path)
        self.addCleanup(self.db.close)
        self.db.execute(f"CREATE TABLE session_history ({HISTORY})")
        self.db.execute(f"CREATE TABLE session_history_metadata ({META})")

    def play(self, ref, spans, offsets, media_type="episode", section=4, user=5, live=0):
        for (started, stopped, paused), offset in zip(spans, offsets):
            row = self.db.execute("INSERT INTO session_history (reference_id, started, stopped, rating_key, user_id, user, ip_address, paused_counter, "
                                  "grandparent_rating_key, media_type, section_id, view_offset, live) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                                  (ref, started, stopped, 501, user, "somebody", "192.0.2.7", paused, 500 if media_type == "episode" else "",
                                   media_type, section, offset, live)).lastrowid
            episode = media_type == "episode"
            self.db.execute("INSERT INTO session_history_metadata VALUES (?,?,?,?,?,?,?,?,?)",
                            (row, "Four" if episode else "Quiet Orbit", "Example Show" if episode else "", 4 if episode else "", 1 if episode else "",
                             2019, 1_440_000, "plex://episode/e1" if episode else "plex://movie/m1", "Drama;Science Fiction"))
        self.db.commit()

    def lines(self, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            tautulli_plays.main([self.path, *(args or ("--owner", "5", "--sections", "2,4"))])
        self.text = out.getvalue()
        return [json.loads(line) for line in self.text.splitlines()]

    def test_a_play_resumed_twice_is_one_play(self):
        self.play(7, [(1000, 1600, 100), (9000, 9300, 0)], [500_000, 800_000])
        self.assertEqual([(p["at"], p["last"], p["watched_s"], p["reached_s"]) for p in self.lines()], [(1000, 9300, 800, 800)])

    def test_the_whole_line(self):
        self.play(7, [(1000, 1600, 0)], [500_000])
        self.play(8, [(2000, 2600, 0)], [600_000], media_type="movie", section=2, user=9)
        show, film = self.lines()
        self.assertEqual(show, {"ref": 7, "at": 1000, "last": 1600, "watched_s": 600, "reached_s": 500, "duration_s": 1440, "section": "4",
                                "rating_key": "501", "kind": "episode", "guid": "", "episode_guid": "plex://episode/e1", "season": 1, "episode": 4,
                                "title": "Example Show", "year": 2019, "genres": ["Drama", "Science Fiction"], "show_key": "500", "owner": True, "user": 5})
        self.assertEqual({k: film[k] for k in ("kind", "guid", "episode_guid", "season", "episode", "title", "show_key", "owner", "user")},
                         {"kind": "movie", "guid": "plex://movie/m1", "episode_guid": "", "season": None, "episode": None, "title": "Quiet Orbit",
                          "show_key": "", "owner": False, "user": 9})
        self.assertNotIn("somebody", self.text)
        self.assertNotIn("192.0.2.7", self.text)

    def test_only_films_and_episodes_of_the_named_sections(self):
        self.play(7, [(1000, 1600, 0)], [0])
        self.play(8, [(1000, 1600, 0)], [0], section=10)
        self.play(9, [(1000, 1600, 0)], [0], media_type="track")
        self.play(10, [(1000, 1600, 0)], [0], live=1)
        self.assertEqual([p["ref"] for p in self.lines()], [7])
        self.assertEqual([p["ref"] for p in self.lines("--owner", "5", "--sections", "10")], [8])

    def test_a_row_without_a_start_or_with_an_odd_clock(self):
        self.play(7, [(None, 1600, 0), (2000, 1900, 0), (3000, 3100, 500)], [0, 0, 60_000])
        self.assertEqual([(p["at"], p["last"], p["watched_s"]) for p in self.lines()], [(2000, 3100, 0)])

    def test_the_database_is_only_read(self):
        self.play(7, [(1000, 1600, 0)], [0])
        before = pathlib.Path(self.path).read_bytes()
        self.lines()
        self.assertEqual(pathlib.Path(self.path).read_bytes(), before)
        with self.assertRaises(sqlite3.OperationalError):
            tautulli_plays.main([self.path + ".none", "--owner", "5", "--sections", "4"])
        self.assertFalse(os.path.exists(self.path + ".none"))


if __name__ == "__main__":
    unittest.main()
