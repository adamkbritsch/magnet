"""The re-download number, wired into the .nfo and the weak list (made-up titles only)."""
import datetime
import os
import shutil
import tempfile
import time
import unittest

from automatic.nfo import queue, scoring, search
from automatic.nfo.check import META_FILES_PREFIX
from automatic.nfo.doc import (Episode, Found, Link, MadeFrom, MovieDoc, Quality, Search, Season, ShowDoc, Version,
                               derive, read_doc)
from automatic.nfo.paths import Paths, Roots
from automatic.nfo.release import parse_release
from automatic.nfo.score import ScoredLink, redownload
from automatic.nfo.types import Check
from automatic.nfo.writer import NfoWriter
from automatic.store import Store
from test_nfo_writer import FakeLibrary, streams

H1, H2, H3 = "1" * 40, "2" * 40, "3" * 40
MOVIES, TV = "/queue/Disk2/Movies", "/queue/Disk2/TV-Shows"
FILM = "Quiet Bay (2015) [1080p BluRay x264 DTS 5.1]-GRP.mkv"
SAME = "Quiet.Bay.2015.1080p.BluRay.DTS.5.1.x264-GRP"
OTHER = "Quiet.Bay.2015.1080p.BluRay.DTS.5.1.x264-OTHER"
SILENT = "Quiet.Bay.2015.1080p.BluRay.x264-OTHER"           # names no audio: unconfirmed


def quality(name):
    return Quality.from_release(parse_release(name))


def link(i, name, odds=0.8, how="search", covers="", kind="movie", **kw):
    checks = [] if odds is None else [Check("2026-12-22T03:00:00Z", 20, 1, 5, 3, "scrape", 3)]
    return Link(id=f"L{i}", kind=kind, covers=covers, covers_from="name", status="alive" if checks else "unchecked",
                odds=odds, infohash=str(i) * 40, name=name, size=8_000_000_000, quality=quality(name),
                found=Found(how=how), checks=checks, **kw)


def film(*links, file=FILM, **kw):
    v = Version(file=file, size=8_000_000_000, quality=quality(file), search=Search(last="2026-12-22", result="matched"), **kw)
    return MovieDoc(title="Quiet Bay", year=2015, versions=[v], links=list(links))


def show(seasons, *links):
    """{season: episodes} of 1080p WEB-DL episodes."""
    return ShowDoc(title="Example Show", year=2015, links=list(links), seasons=[
        Season(number=n, folder=f"Season {n:02d}", episodes=[Episode(
            key=f"S{n:02d}E{e:02d}", file=f"Season {n:02d}/Example Show - S{n:02d}E{e:02d} [1080p WEB-DL x264 AAC 2.0]-GRP.mkv",
            size=1_000_000_000, quality=quality(f"Example.Show.S{n:02d}E{e:02d}.1080p.WEB-DL.AAC2.0.x264-GRP"))
            for e in range(1, count + 1)]) for n, count in seasons.items()])


def pack(i, season, odds=0.8, how="original-download"):
    return link(i, f"Example.Show.S{season:02d}.1080p.WEB-DL.AAC2.0.x264-GRP", odds, how, f"S{season:02d}", "season-pack")


class Numbers(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)
        self.store = Store(os.path.join(self.tmp, "s.db"))

    def rate(self, doc, *read):
        for h in read:
            self.store.put(META_FILES_PREFIX + h, {"at": "2026-12-22", "verdict": "ok", "files": []})
        derive(doc)
        return scoring.rate(doc, self.store)

    def test_a_film_whose_own_download_still_works(self):
        doc = film(link(1, SAME, 0.8, "original-download"))
        self.assertEqual(self.rate(doc), "")
        self.assertEqual((doc.versions[0].redownload, doc.summary.redownload), (80, 80))

    def test_the_torrent_a_telesync_copy_came_from_still_counts(self):
        # a search never offers another one (the hub, 12-22), but this is the same file
        name = "Quiet.Bay.2015.1080p.TELESYNC.HEVC.AAC2.0-GRP"
        doc = film(link(1, name, 0.8, "original-download"), file="Quiet Bay (2015) [1080p TELESYNC HEVC AAC 2.0]-GRP.mkv")
        self.rate(doc)
        self.assertEqual(doc.summary.redownload, 80)

    def test_a_pack_that_names_no_season_counts_only_once_its_files_are_read(self):
        doc = show({1: 2}, link(1, "Example.Show.COMPLETE.1080p.WEB-DL.AAC2.0.x264-GRP", 0.8, "search", "S01", "season-pack"))
        self.store.put(search.TITLE_LOOKUP_KEY, {"exampleshow": {"n": 1, "at": "2026-12-22T00:00:00+00:00"}})
        self.rate(doc)
        self.assertEqual(doc.summary.redownload, 0)
        self.rate(doc, H1)
        self.assertEqual(doc.summary.redownload, 40, "half: its size per minute is still open")

    def test_a_season_link_counts_in_full_once_its_files_are_big_enough(self):
        doc = show({1: 2}, pack(1, 1, how="search"))
        self.store.put(search.TITLE_LOOKUP_KEY, {"exampleshow": {"n": 1, "at": "2026-12-22T00:00:00+00:00"}})
        for size, want in ((900_000_000, 80), (600_000_000, 40)):
            files = [[f"Example.Show.S01E0{e}.1080p.WEB-DL.AAC2.0.x264-GRP.mkv", size] for e in (1, 2)]
            self.store.put(META_FILES_PREFIX + H1, {"at": "2026-12-22", "verdict": "ok", "files": files})
            self.rate(doc)
            self.assertEqual(doc.seasons[0].redownload, want, size)

    def test_an_unread_link_counts_half_until_its_files_are_read(self):
        doc = film(link(1, OTHER, 0.8))
        self.assertEqual((self.rate(doc), doc.summary.redownload), ("low odds", 40))
        self.assertEqual((self.rate(doc, H1), doc.summary.redownload), ("", 80))

    def test_an_unconfirmed_link_counts_half_even_when_read(self):
        doc = film(link(1, SILENT, 0.8))
        self.rate(doc, H1)
        self.assertEqual(doc.summary.redownload, 40)

    def test_a_link_whose_identity_is_unknown_counts_nothing(self):
        doc = show({1: 2}, pack(1, 1, how="search"))
        self.store.put(search.TITLE_LOOKUP_KEY, {})             # nobody looked whether two shows share this title
        self.assertEqual(self.rate(doc, H1), "uncovered: S01E01, S01E02; weakest: Season 01")
        self.assertEqual((doc.seasons[0].redownload, doc.summary.redownload), (0, 0))

    def test_a_show_counts_every_episode_and_names_its_weakest_season(self):
        doc = show({1: 3, 2: 2, 3: 2}, pack(1, 1, 0.9), pack(2, 2, 0.5), pack(3, 3, 0.9))
        self.assertEqual(self.rate(doc), "low odds; weakest: Season 02")
        self.assertEqual([s.redownload for s in doc.seasons], [90, 50, 90])
        self.assertLessEqual(doc.summary.redownload, 50)
        self.assertEqual(doc.summary.weakest, "Season 02")

    def test_an_uncovered_unit_scores_zero_and_says_why(self):
        doc = show({1: 3, 2: 2}, pack(1, 1, 0.9))
        self.assertEqual(self.rate(doc), "uncovered: S02E01, S02E02; weakest: Season 02")
        self.assertEqual(([s.redownload for s in doc.seasons], doc.summary.redownload), ([90, 0], 0))

    def test_a_long_list_of_uncovered_episodes_is_cut(self):
        self.assertEqual(self.rate(show({1: 1, 2: 13}, pack(1, 1))),
                         "uncovered: " + ", ".join(f"S02E{e:02d}" for e in range(1, 11)) + " and 3 more; weakest: Season 02")

    def test_a_confirmed_missing_episode_counts_and_an_unconfirmed_one_does_not(self):
        doc = show({1: 2}, link(1, "Example.Show.S01E01.1080p.WEB-DL.AAC2.0.x264-GRP", 0.8, "original-download", "S01E01", "episode"))
        gone = doc.seasons[0].episodes[1]
        gone.on_nas, gone.file, gone.missing = False, "", "unconfirmed"
        self.rate(doc)
        self.assertEqual(doc.summary.redownload, 80)
        gone.missing = ""
        self.assertEqual(self.rate(doc), "uncovered: S01E02; weakest: Season 01")

    def test_a_found_link_for_one_episode_is_judged_against_that_episode(self):
        names = [f"Example.Show.2015.S01E{e:02d}.1080p.WEB-DL.AAC2.0.x264-GRP" for e in range(1, 9)]
        doc = show({1: 8}, *[link(e, n, 0.8, "search", f"S01E{e:02d}", "episode") for e, n in enumerate(names, 1)])
        for ln in doc.links:
            ln.size = 1_000_000_000
        self.rate(doc, *[ln.infohash for ln in doc.links])
        read = doc.summary.redownload
        self.assertEqual(doc.seasons[0].redownload, read)
        self.assertGreater(read, 0)
        self.store = Store(os.path.join(self.tmp, "unread.db"))
        self.rate(doc)
        self.assertLess(doc.summary.redownload, read)

    def test_nothing_looked_for_yet_has_no_number(self):
        doc = film()
        doc.versions[0].search = None
        self.assertEqual((self.rate(doc), doc.versions[0].redownload, doc.summary.redownload), ("", None, None))
        doc.versions[0].search = Search(last="2026-12-22", result="no-match", next="2027-01-21")
        self.assertEqual((self.rate(doc), doc.versions[0].redownload, doc.summary.redownload), ("no links", 0, 0))

    def test_links_nobody_checked_yet_say_so(self):
        self.assertEqual(self.rate(film(link(1, OTHER, None))), "not checked yet")

    def test_the_lowest_version_is_the_films_number(self):
        doc = film(link(1, SAME, 0.9, "original-download"))
        doc.versions.append(Version(file="Quiet Bay (2015) [2160p UHD BluRay REMUX HDR10 HEVC TrueHD 7.1]-GRP.mkv", size=60_000_000_000,
                                    quality=quality("Quiet.Bay.2015.2160p.UHD.BluRay.REMUX.HDR10.HEVC.TrueHD.7.1-GRP")))
        self.assertEqual(self.rate(doc), "uncovered: " + doc.versions[1].file)
        self.assertEqual(([v.redownload for v in doc.versions], doc.summary.redownload), ([90, 0], 0))

    def test_stand_in_links_cover_a_master_and_the_reason_says_so(self):
        master = "Quiet Bay (2015) [2160p BluRay AI-Enhanced DV HEVC 10bit DTS 5.1]-VISIONARY.mkv"
        doc = film(link(1, OTHER, 0.4, match="stand-in"), file=master, made_from=MadeFrom("", "visionary"))
        self.assertEqual(self.rate(doc, H1), "low odds (stand-in)")
        self.assertEqual((doc.versions[0].covered_by, doc.versions[0].redownload), ("L1", 40))
        self.assertEqual(self.rate(film(link(1, OTHER, 0.4), file=master, made_from=MadeFrom("", "visionary"))),
                         "uncovered: " + master)

    def test_a_long_show_scores_fast_and_the_same_as_the_plain_sum(self):
        links = [link(1, "", 0.9, covers=f"S{s:02d}", kind="season-pack") for s in range(1, 27) for _ in range(5)]
        units = {f"S{s:02d}E{e:02d}": frozenset(f"{s}-{i}" for i in range(5)) for s in range(1, 27) for e in range(1, 27)}
        scored = [ScoredLink(f"{s}-{i}", frozenset(u for u, ls in units.items() if f"{s}-{i}" in ls), 0.6, f"g{i}")
                  for s in range(1, 27) for i in range(5)]
        t = time.process_time()
        fast = scoring.number(units, scored, "x")
        fast_s = time.process_time() - t
        t = time.process_time()
        self.assertEqual(fast, redownload(list(units), scored, "x"))
        self.assertLess(fast_s * 3, time.process_time() - t)


class Wired(unittest.TestCase):
    """The writer fills the numbers and the index (kv and queue rows as the checker leaves them)."""
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)
        self.store = Store(os.path.join(self.tmp, "s.db"))
        self.paths = Paths({"/queue/Disk2": os.path.join(self.tmp, "Disk2")}, {}, None)
        self.now = 1_800_000_000.0
        self.w = NfoWriter(self.store, lambda: Roots([MOVIES], [TV]), FakeLibrary({FILM: streams()}), None,
                           lambda m: None, clock=lambda: self.now, paths=self.paths)
        self.t = f"{MOVIES}/Quiet Bay (2015)"
        host = self.paths.to_host(f"{self.t}/{FILM}")
        os.makedirs(os.path.dirname(host))
        with open(host, "wb") as f:
            f.write(b"x" * 10)
        self.store.nfo_enqueue(*queue.arrival(self.t, f"{self.t}/{FILM}", H1, "", SAME, "sorter", size=10, mtime=1))
        self.w.tick()

    def doc(self, t=None):
        return read_doc(os.path.join(self.paths.to_host(t or self.t), "movie.nfo"))

    def check(self, odds, at="2026-12-22T03:00:00Z"):
        self.store.nfo_enqueue(*queue.check(self.t, H1, Check(at, 20, 1, 5, 3, "scrape", 3), "alive", odds))
        self.w.tick()

    def test_scores_fill_redownload_and_the_index(self):
        self.assertEqual(self.store.nfo_item(self.t)["reason"], "not checked yet")
        self.check(0.9)
        self.assertEqual((self.doc().versions[0].redownload, self.doc().summary.redownload), (90, 90))
        item = self.store.nfo_item(self.t)
        self.assertEqual((item["redownload"], item["reason"]), (90, ""))
        self.check(0.3, "2026-12-29T03:00:00Z")
        item = self.store.nfo_item(self.t)
        self.assertEqual((item["redownload"], item["reason"]), (30, "low odds"))

    def test_a_link_that_dies_makes_its_film_due_for_a_search_again(self):
        self.store.nfo_enqueue(*queue.search(self.t, "", "2026-12-14T00:00:00Z", "matched", ""))
        self.check(0.9)
        now = datetime.datetime(2026, 12, 29, tzinfo=datetime.timezone.utc)

        def due():
            v = self.doc().versions[0]
            return search._due({"search": {"last": v.search.last, "next": v.search.next}, "score": v.redownload}, now)
        self.assertFalse(due())
        self.store.nfo_enqueue(*queue.abandon(self.t, H1, "dead-a-month", "2026-11-20", "2027-12-22"))
        self.w.tick()
        self.assertEqual((self.doc().versions[0].redownload, self.store.nfo_item(self.t)["reason"]), (0, "no links"))
        self.assertTrue(due())

    def test_a_moved_folder_keeps_its_number_and_its_reason(self):
        self.check(0.3)
        dest = f"{MOVIES}/Quieter Bay (2015)"
        shutil.move(self.paths.to_host(self.t), self.paths.to_host(dest))
        self.store.nfo_enqueue(*queue.moved(self.t, self.t, dest, True))
        self.w.tick()
        item = self.store.nfo_item(dest)
        self.assertEqual((item["redownload"], item["reason"]), (30, "low odds"))


if __name__ == "__main__":
    unittest.main()
