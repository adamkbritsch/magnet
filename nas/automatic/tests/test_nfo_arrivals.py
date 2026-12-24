"""Arrivals from Offloaded (the arrivals design): the OFFLOADED lifecycle read from the index and the .nfo,
the LAST-LEGS shortlist, and the idempotent bring-back marks. Made-up titles only."""
import os
import shutil
import tempfile
import time
import unittest

from automatic.nfo import arrivals
from automatic.nfo.bars import FADING, NONE, ONE_LEFT, STRONG
from automatic.nfo.doc import Link, MovieDoc, ShowDoc, UniqueId
from automatic.nfo.types import Check
from automatic.store import Store


def chk(seeders, confirmed=0, day=1):
    return Check(f"2026-12-{day:02d}T00:00:00+00:00", seeders, 0, 0, 3, "scrape", confirmed)


def link(*checks, kind="movie", status="alive"):
    return Link(id=f"l{len(checks)}", kind=kind, status=status, checks=list(checks))


def fade(*seeders):
    """A fading link's checks, newest first, day-stamped in the given order."""
    return link(*(chk(s, day=len(seeders) - i) for i, s in enumerate(seeders)), kind="movie")


MOVIES_OFF = "/queue/Disk2/Movies-Offloaded"
TV_OFF = "/queue/Disk2/TV-Offloaded"
AUTOMATED = "/queue/Disk2/Movies"


class ArrivalsCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)
        self.store = Store(os.path.join(self.tmp, "s.db"))
        self.docs = {}
        self.arr = arrivals.Arrivals(self.store, read=self.docs.get, clock=lambda: 1_800_000_000.0)

    def index(self, path, kind="movie", redownload=None):
        self.store.nfo_index(path, kind, redownload, "", 1000, "2026-12-01T00:00:00+00:00")

    def film(self, *checks, year=2024, imdb=""):
        doc = MovieDoc(title="Dune Part Two", year=year, links=list(checks))
        if imdb:
            doc.ids = [UniqueId("imdb", imdb)]
        self.docs[f"{MOVIES_OFF}/Dune Part Two ({year})"] = doc
        return doc


class OffloadedTest(ArrivalsCase):
    def test_only_indexed_titles_under_an_offloaded_root(self):
        self.index(f"{MOVIES_OFF}/Dune Part Two (2024)")
        self.index(f"{TV_OFF}/Slow Lightning (2023)", kind="show")
        self.index(f"{AUTOMATED}/Quiet Bay (2015)")
        self.index("/queue/Disk2/movies-offloaded/Legacy (1999)")       # case does not matter
        got = {r["path"] for r in self.arr.offloaded()}
        self.assertEqual(got, {f"{MOVIES_OFF}/Dune Part Two (2024)", f"{TV_OFF}/Slow Lightning (2023)",
                               "/queue/Disk2/movies-offloaded/Legacy (1999)"})

    def test_a_path_that_merely_mentions_the_word_is_not_offloaded(self):
        self.index(f"{AUTOMATED}/The Offloaded (2020)/Dune (2024)/file.mkv".rsplit("/", 1)[0])
        self.index(f"{AUTOMATED}/Prequels")
        self.assertEqual(self.arr.offloaded(), [])


class StateTest(ArrivalsCase):
    def state(self, doc, path=None, redownload=None):
        path = path or f"{MOVIES_OFF}/Dune Part Two (2024)"
        self.docs[path] = doc
        self.index(path, redownload=redownload)
        item = self.store.nfo_item(path)
        return self.arr.state_of(item, self.docs.get(path))

    def test_a_healthy_title_is_checked(self):
        self.assertEqual(self.state(MovieDoc(links=[link(chk(6)), link(chk(9))]), redownload=96), "checked")

    def test_under_the_bar_is_last_legs(self):
        self.assertEqual(self.state(MovieDoc(links=[link(chk(6)), link(chk(9))]), redownload=89), "last-legs")

    def test_one_link_left_is_last_legs(self):
        self.assertEqual(self.state(MovieDoc(links=[link(chk(6)), link(chk(0))]), redownload=99), "last-legs")

    def test_all_links_dead_is_link_rotting(self):
        self.assertEqual(self.state(MovieDoc(links=[link(chk(0)), link(status="abandoned")])), "link-rotting")

    def test_a_dead_link_alongside_healthy_ones_is_dying(self):
        # two survivors and one dead: not the lever's set (more than one link left, over the bar, not fading)
        doc = MovieDoc(links=[link(chk(9)), link(chk(8)), link(chk(0))])
        self.assertEqual(self.state(doc, redownload=99), "dying")

    def test_one_survivor_alone_is_last_legs_not_dying(self):
        # design: one link left alive IS the lever's trigger set, whatever the score
        self.assertEqual(self.state(MovieDoc(links=[link(chk(9)), link(chk(0))]), redownload=99), "last-legs")

    def test_a_fading_survivor_is_dying_unless_it_is_the_only_signal(self):
        # fading alone under the last-legs rule: at least one alive, fading -> last-legs
        doc = MovieDoc(links=[fade(4, 9, 18, 30), link(chk(9))])
        self.assertEqual(self.state(doc, redownload=99), "last-legs")

    def test_no_doc_yet_is_still_offloaded(self):
        self.index(f"{MOVIES_OFF}/Dune Part Two (2024)")
        item = self.store.nfo_item(f"{MOVIES_OFF}/Dune Part Two (2024)")
        self.assertEqual(self.arr.state_of(item, None), "offloaded")

    def test_arriving_beats_everything(self):
        path = f"{MOVIES_OFF}/Dune Part Two (2024)"
        self.docs[path] = MovieDoc(links=[link(chk(6))])
        self.index(path)
        self.arr.bring_back({"path": path})
        self.assertEqual(self.arr.state_of(self.store.nfo_item(path), self.docs[path]), "arriving")


class ShortlistTest(ArrivalsCase):
    def test_only_last_legs_titles_appear_and_with_their_fields(self):
        good = f"{MOVIES_OFF}/Quiet Bay (2015)"
        self.docs[good] = MovieDoc(title="Quiet Bay", year=2015, links=[link(chk(6)), link(chk(9))])
        self.index(good, redownload=96)
        decaying = f"{MOVIES_OFF}/Dune Part Two (2024)"
        self.docs[decaying] = MovieDoc(title="Dune Part Two", year=2024, links=[link(chk(6))])
        self.index(decaying, redownload=99)
        rows = self.arr.shortlist()
        self.assertEqual([r["path"] for r in rows], [decaying])
        r = rows[0]
        self.assertEqual((r["title"], r["year"], r["type"]), ("Dune Part Two", 2024, "movie"))
        self.assertEqual(r["health"], ONE_LEFT)
        self.assertIsNone(r["days_since_play"], "never played: no days to give")
        self.assertEqual(r["state"], "last-legs")

    def test_played_titles_come_first(self):
        unseen = f"{MOVIES_OFF}/Dune Part Two (2024)"
        self.docs[unseen] = MovieDoc(title="Dune Part Two", year=2024, links=[link(chk(6))])
        self.index(unseen, redownload=99)
        played = f"{MOVIES_OFF}/Quiet Bay (2015)"
        self.docs[played] = MovieDoc(title="Quiet Bay", year=2015, links=[link(chk(6))],
                                     ids=[UniqueId("imdb", "tt0000002")])
        self.index(played, redownload=99)
        self.store.title_put("g1", "movie", "Quiet Bay", 2015, "tt0000002", 0)
        self.store._exec("UPDATE titles SET seen=? WHERE guid=?", (1_800_000_000.0 - 86400, "g1"))
        rows = self.arr.shortlist()
        self.assertEqual([r["path"] for r in rows], [played, unseen])
        self.assertEqual(rows[0]["days_since_play"], 1)
        self.assertIsNone(rows[1]["days_since_play"])

    def test_days_since_play_comes_from_the_titles_table(self):
        path = f"{MOVIES_OFF}/Dune Part Two (2024)"
        self.docs[path] = MovieDoc(title="Dune Part Two", year=2024, links=[link(chk(6))],
                                   ids=[UniqueId("imdb", "tt0000001")])
        self.index(path, redownload=99)
        self.store.title_put("g1", "movie", "Dune Part Two", 2024, "tt0000001", 0)
        self.store._exec("UPDATE titles SET seen=? WHERE guid=?", (1_800_000_000.0 - 5 * 86400, "g1"))
        rows = self.arr.shortlist()
        self.assertEqual(rows[0]["days_since_play"], 5)

    def test_a_show_is_typed_show_and_barred_by_the_season_bar(self):
        path = f"{TV_OFF}/Slow Lightning (2023)"
        self.docs[path] = ShowDoc(title="Slow Lightning", year=2023,
                                  links=[link(chk(6), kind="complete-series")])
        self.index(path, kind="show", redownload=96)
        rows = self.arr.shortlist()
        self.assertEqual([(r["path"], r["type"]) for r in rows], [(path, "show")])

    def test_a_title_without_a_readable_doc_is_not_offered(self):
        # no doc means no links to read: last legs cannot be seen, so it is not offered however low its score is
        path = f"{MOVIES_OFF}/Dune Part Two (2024)"
        self.index(path, redownload=80)
        self.assertEqual(self.arr.shortlist(), [])

    def test_a_read_that_raises_anything_else_skips_the_title_and_survives(self):
        # an index row whose path left the library makes ctx.read raise TypeError (join on None), and an I/O
        # error raises OSError: either is one bad row, not a failed request
        path = f"{MOVIES_OFF}/Dune Part Two (2024)"
        self.index(path, redownload=80)

        def boom(_p):
            raise TypeError("must be str, not NoneType")

        arr = arrivals.Arrivals(self.store, read=boom, clock=lambda: 1_800_000_000.0)
        self.assertEqual(arr.shortlist(), [])

    def test_a_failed_read_is_logged_then_skipped(self):
        path = f"{MOVIES_OFF}/Dune Part Two (2024)"
        self.index(path, redownload=80)
        logged = []

        def boom(_p):
            raise OSError("disk gone")

        arr = arrivals.Arrivals(self.store, read=boom, clock=lambda: 1_800_000_000.0, log=logged.append)
        self.assertEqual(arr.shortlist(), [])
        self.assertEqual(logged, [f"nfo: an arrivals read of {path} failed: disk gone"])


class BringBackTest(ArrivalsCase):
    def test_a_first_pull_makes_an_open_mark(self):
        path = f"{MOVIES_OFF}/Dune Part Two (2024)"
        self.index(path)
        row = self.arr.bring_back({"path": path})
        self.assertEqual(row["state"], "arriving")
        self.assertEqual(row["by"], "owner")
        self.assertEqual(self.arr.arriving(), {path})

    def test_a_second_pull_returns_the_open_row_without_a_second_mark(self):
        path = f"{MOVIES_OFF}/Dune Part Two (2024)"
        self.index(path)
        first = self.arr.bring_back({"path": path})
        again = self.arr.bring_back({"path": path, "by": "ai"})
        self.assertEqual(again, first)
        marks = self.store.get(arrivals.ARRIVALS_KEY)
        self.assertEqual(list(marks), [path])

    def test_the_by_is_kept(self):
        path = f"{MOVIES_OFF}/Dune Part Two (2024)"
        self.index(path)
        row = self.arr.bring_back({"path": path, "by": "ai"})
        self.assertEqual(row["by"], "ai")

    def test_a_title_that_is_not_offloaded_is_refused(self):
        self.index(f"{AUTOMATED}/Quiet Bay (2015)")
        with self.assertRaises(ValueError):
            self.arr.bring_back({"path": f"{AUTOMATED}/Quiet Bay (2015)"})
        with self.assertRaises(ValueError):
            self.arr.bring_back({})

    def test_settle_closes_the_mark_and_leaves_arriving(self):
        path = f"{MOVIES_OFF}/Dune Part Two (2024)"
        self.index(path)
        self.arr.bring_back({"path": path})
        self.arr.settle(path, "arrived")
        self.assertEqual(self.arr.arriving(), set())
        self.assertEqual(self.store.get(arrivals.ARRIVALS_KEY)[path]["state"], "arrived")

    def test_a_failed_settle_can_be_pulled_again(self):
        path = f"{MOVIES_OFF}/Dune Part Two (2024)"
        self.index(path)
        self.arr.bring_back({"path": path})
        self.arr.settle(path, "failed")
        row = self.arr.bring_back({"path": path})
        self.assertEqual(row["state"], "arriving")
        self.assertEqual(self.arr.arriving(), {path})

    def test_a_second_settle_keeps_the_first_mark_whole(self):
        # a retry of settle must not move the settled time (the clock is advanced so a re-stamp would show)
        path = f"{MOVIES_OFF}/Dune Part Two (2024)"
        self.index(path)
        now = [1_800_000_000.0]
        arr = arrivals.Arrivals(self.store, read=self.docs.get, clock=lambda: now[0])
        arr.bring_back({"path": path})
        arr.settle(path, "arrived")
        first = dict(self.store.get(arrivals.ARRIVALS_KEY)[path])
        now[0] += 500
        arr.settle(path, "arrived")
        self.assertEqual(self.store.get(arrivals.ARRIVALS_KEY)[path], first)

    def test_a_late_failed_never_downgrades_an_arrived_mark(self):
        # W9's failed pull can report after the mark was re-pulled and arrived: arrived stays arrived
        path = f"{MOVIES_OFF}/Dune Part Two (2024)"
        self.index(path)
        arr = arrivals.Arrivals(self.store, read=self.docs.get, clock=lambda: 1_800_000_000.0)
        arr.bring_back({"path": path})
        arr.settle(path, "arrived")
        arr.settle(path, "failed")
        self.assertEqual(self.store.get(arrivals.ARRIVALS_KEY)[path]["state"], "arrived")

    def test_a_settle_of_a_path_with_no_mark_changes_nothing_and_says_so(self):
        self.index(f"{MOVIES_OFF}/Dune Part Two (2024)")
        logged = []
        arr = arrivals.Arrivals(self.store, read=self.docs.get, clock=lambda: 1_800_000_000.0, log=logged.append)
        missing = f"{MOVIES_OFF}/Quiet Bay (2015)"
        arr.settle(missing, "arrived")
        self.assertFalse(self.store.get(arrivals.ARRIVALS_KEY))
        self.assertEqual(logged, [f"nfo: a settle of {missing} found no mark; nothing changed"])


if __name__ == "__main__":
    unittest.main()