"""The one-time copy of the plays from before the play log (made-up titles only)."""
import contextlib
import io
import json
import os
import shutil
import tempfile
import time
import unittest
import urllib.error
from unittest import mock

from automatic.plays import Libraries
from automatic.plays_import import Shows, copy, main
from automatic.store import Store

SHOW = {"ratingKey": "500", "type": "show", "guid": "plex://show/s1", "title": "Example Show", "year": 2015, "duration": 1_440_000,
        "Genre": [{"tag": "Drama"}], "Guid": [{"id": "imdb://tt500"}]}


class FakePlex:
    def __init__(self, *shows):
        self.shows, self.asked, self.down = {s["ratingKey"]: s for s in shows}, [], False

    def get(self, path):
        self.asked.append(path)
        if self.down:
            raise OSError("timed out")
        if path == "/library/sections":
            return {"Directory": [{"key": "2", "type": "movie", "title": "Films"}, {"key": "4", "type": "show", "title": "Shows"},
                                  {"key": "9", "type": "show", "title": "Home Videos"}]}
        if path == "/library/sections/2/all?includeGuids=1":
            return {"Metadata": [{"type": "movie", "guid": "plex://movie/m1", "Guid": [{"id": "imdb://tt77"}]}, {"type": "movie", "guid": "plex://movie/m9"}]}
        if path == "/library/sections/4/all?type=2":
            return {"Metadata": [{k: s[k] for k in ("ratingKey", "title", "year", "guid") if k in s} for s in self.shows.values()]}
        key = path.rsplit("/", 1)[1]
        if key not in self.shows:
            raise urllib.error.HTTPError(path, 404, "Not Found", {}, None)
        return {"Metadata": [self.shows[key]]}


class Copy(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)
        self.store = Store(os.path.join(self.tmp, "automatic.db"))
        self.addCleanup(self.store.close)
        self.store.put("plays.detail_since", 50_000.0)
        self.plex, self.previewed, self.named = FakePlex(SHOW), [], ["Films", "Shows"]

    def line(self, ref=7, **kw):
        return {"ref": ref, "at": 1000, "last": 1600, "watched_s": 600, "reached_s": 500, "duration_s": 1440, "section": "4", "rating_key": "501",
                "kind": "episode", "guid": "", "episode_guid": "plex://episode/e1", "season": 1, "episode": 4, "title": "Example Show", "year": 2019,
                "show_key": "500", "owner": True, "user": 5, **kw}

    def film(self, ref=8, **kw):
        return self.line(ref, **{"kind": "movie", "guid": "plex://movie/m1", "episode_guid": "", "season": None, "episode": None, "title": "Quiet Orbit",
                                 "show_key": "", "section": "2", "rating_key": "77", **kw})

    def preview(self, plays):
        self.previewed = plays
        return 3, 1

    def run_it(self, *lines, dry=False, owner="1"):
        out = io.StringIO()
        code = copy(self.store, io.StringIO("".join(json.dumps(p) + "\n" for p in lines)), Shows(self.plex.get),
                    Libraries(self.named, lambda: {"Films": "2", "Shows": "4", "Home Videos": "9"}), owner, self.preview, dry, out)
        self.said = out.getvalue()
        return code

    def test_an_episode_and_a_film(self):
        self.assertEqual(self.run_it(self.line(), self.film()), 0)
        a, b = self.store.plays()
        self.assertEqual({k: a[k] for k in ("source", "session", "at", "last", "watched_s", "reached_s", "duration_s", "section", "kind", "guid",
                                            "episode_guid", "season", "episode", "account_id", "rating_key", "file", "account")},
                         {"source": "tautulli", "session": "tautulli:7", "at": 1000, "last": 1600, "watched_s": 600, "reached_s": 500, "duration_s": 1440,
                          "section": "4", "kind": "episode", "guid": "plex://show/s1", "episode_guid": "plex://episode/e1", "season": 1, "episode": 4,
                          "account_id": "1", "rating_key": "501", "file": "", "account": ""})
        self.assertEqual((b["guid"], b["kind"]), ("plex://movie/m1", "movie"))
        got = self.store.titles()
        self.assertEqual((got["plex://show/s1"]["title"], got["plex://show/s1"]["year"], got["plex://show/s1"]["imdb"], got["plex://show/s1"]["minutes"]),
                         ("Example Show", 2015, "tt500", 24), "the show's own year, from Plex")
        self.assertEqual((got["plex://movie/m1"]["kind"], got["plex://movie/m1"]["year"], got["plex://movie/m1"]["imdb"]), ("movie", 2019, "tt77"))

    def test_a_film_plex_no_longer_has_is_copied_without_its_id(self):
        self.run_it(self.film(8), self.film(9, guid="plex://movie/m9"), self.film(10, guid="plex://movie/gone"))
        self.assertEqual({guid: t["imdb"] for guid, t in self.store.titles().items()}, {"plex://movie/m1": "tt77", "plex://movie/m9": "", "plex://movie/gone": ""})
        self.assertEqual(sum("sections/2/all" in path for path in self.plex.asked), 1, "one list for all of them")

    def test_a_second_run_adds_nothing(self):
        self.run_it(self.line(), self.film())
        self.run_it(self.line(), self.film())
        self.assertEqual(len(self.store.plays()), 2)
        self.assertIn("read 2, added 0, already there 2, too new 0, without a show 0", self.said)

    def test_a_play_the_log_already_has_is_too_new(self):
        self.run_it(self.line(at=50_000.0), self.line(8, at=49_999))
        self.assertIn("read 2, added 1, already there 0, too new 1, without a show 0", self.said)

    def test_nothing_before_the_log_has_begun(self):
        self.store.put("plays.detail_since", None)
        self.assertEqual(self.run_it(self.line()), 1)
        self.assertEqual(self.store.plays(), [])

    def test_a_show_that_left_plex_is_found_by_its_title_or_left_out(self):
        again = {**SHOW, "ratingKey": "600"}
        self.plex = FakePlex(again)
        self.run_it(self.line())
        self.assertEqual([p["guid"] for p in self.store.plays()], ["plex://show/s1"])
        for n, shows in enumerate(([], [{**SHOW, "ratingKey": "600", "title": "Third Show"}],
                                   [again, {**SHOW, "ratingKey": "601", "guid": "plex://show/s2", "year": 2017}]), 10):
            self.plex = FakePlex(*shows)
            self.run_it(self.line(n))
            self.assertIn("added 0", self.said, shows)
            self.assertIn("without a show 1", self.said)

    def test_a_play_from_another_library_is_not_copied(self):
        self.run_it(self.line(section="9"), {**self.film(), "section": "9"}, self.film(10))
        self.assertEqual(([p["session"] for p in self.store.plays()], list(self.store.titles()), self.plex.asked),
                         (["tautulli:10"], ["plex://movie/m1"], ["/library/sections", "/library/sections/2/all?includeGuids=1"]))
        self.assertIn("read 3, added 1, already there 0, too new 0, without a show 0, from other libraries 2", self.said)

    def test_a_show_is_looked_for_in_the_named_libraries_only(self):
        self.run_it(self.line(show_key=""))
        self.assertEqual(self.plex.asked, ["/library/sections", "/library/sections/4/all?type=2", "/library/metadata/500"])

    def test_with_no_library_named_nothing_is_copied(self):
        self.named = []
        self.assertEqual(self.run_it(self.line(), self.film()), 1)
        self.assertEqual((self.store.plays(), self.store.titles(), self.plex.asked), ([], {}, []))
        self.assertIn("no library is named", self.said)

    def test_a_show_made_after_the_episode_is_another_one(self):
        self.plex = FakePlex({**SHOW, "ratingKey": "600"}, {**SHOW, "ratingKey": "601", "guid": "plex://show/s2", "year": 2024})
        self.run_it(self.line(year=2019))
        self.assertEqual([p["guid"] for p in self.store.plays()], ["plex://show/s1"])

    def test_a_show_is_asked_for_once(self):
        self.run_it(*[self.line(n, episode_guid=f"plex://episode/e{n}") for n in range(20)])
        self.assertEqual(len(self.plex.asked), 1)

    def test_plex_not_answering_adds_nothing(self):
        self.plex.down = True
        self.assertEqual(self.run_it(self.film(), self.line()), 1)
        self.assertEqual((self.store.plays(), self.store.titles()), ([], {}))

    def test_the_dry_run_writes_nothing_and_counts_the_tags(self):
        self.assertEqual(self.run_it(self.line(), self.film(), dry=True), 0)
        self.assertEqual((self.store.plays(), self.store.titles()), ([], {}))
        self.assertIn("read 2, would add 2,", self.said)
        self.assertIn("shows that would be kept: 3, of them without a folder: 1", self.said)
        self.assertEqual([(p["guid"], p["account_id"]) for p in self.previewed], [("plex://show/s1", "1"), ("plex://movie/m1", "1")])

    def test_the_output_is_counts_only(self):
        for dry in (True, False):
            self.run_it(self.line(), self.film(), self.line(9, show_key="", title="Third Show"), dry=dry)
            for word in ("Example", "Quiet", "Third", "plex://"):
                self.assertNotIn(word, self.said)

    def test_somebody_elses_play_is_never_the_owners(self):
        self.run_it(self.line(owner=False, user=1), self.line(8, owner=True, user=1), owner="7")
        self.assertEqual([p["account_id"] for p in self.store.plays()], ["t:1", "7"])

    def test_a_title_the_log_knows_stays_as_it_is(self):
        self.store.title_put("plex://movie/m1", "movie", "Quiet Orbit", 2020, "tt77", 104)
        self.run_it(self.film())
        self.assertEqual(self.store.titles()["plex://movie/m1"]["year"], 2020)

    def test_the_whole_command_finds_the_librarys_folders(self):
        self.store.put("sorter.categories", [{"name": "TV", "kind": "tv", "folders": ["/queue/Disk2/TV-Shows"]}])
        now = time.time()
        self.store.put("plays.detail_since", now)
        there = {**SHOW, "Location": [{"path": "/data/disk2/TV-Shows/Example Show (2015)"}]}
        gone = {**SHOW, "ratingKey": "600", "guid": "plex://show/s2", "title": "Third Show", "Location": [{"path": "/elsewhere/Third Show"}]}

        class Plex(FakePlex):
            def __init__(self, *access, timeout):
                super().__init__(there, gone)

            def get(self, path):
                if path.startswith("/library/all?type=2&guid="):
                    return {"Metadata": [s for s in self.shows.values() if s["guid"].rsplit("/", 1)[1] == path[-2:]]}
                return super().get(path)
        lines = [self.line(at=now - 9000, last=now - 8000), self.line(8, at=now - 9000, last=now - 8000, show_key="600", title="Third Show")]
        env = {"DATA_DIR": self.tmp, "RELAY_MAP": "/queue/Disk2=/vol2", "PLEX_MAP": "/vol2=/data/disk2", "LIBRARY_MAP": "", "OWNER_TZ": "", "OWNER_ACCOUNT": "", "DECIDER_LIBRARIES": "Films|Shows"}
        for args, said in ((["--dry-run"], "shows that would be kept: 2, of them without a folder: 1"), ([], "read 2, added 2,")):
            out = io.StringIO()
            with mock.patch.dict(os.environ, env), mock.patch("automatic.__main__.plex_access", lambda: ("http://plex.invalid", "x")), \
                    mock.patch("automatic.seasons.Plex", Plex), mock.patch("sys.stdin", io.StringIO("".join(json.dumps(p) + "\n" for p in lines))), \
                    contextlib.redirect_stdout(out):
                self.assertEqual(main(args), 0)
            self.assertIn(said, out.getvalue())
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(main(["--dryrun"]), 2, "a mistyped word must not start the real run")


if __name__ == "__main__":
    unittest.main()
