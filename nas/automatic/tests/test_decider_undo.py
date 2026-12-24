"""Keep and Undo all the way: the real library move, tags, .nfo writer and list of titles (made-up titles only)."""
import datetime as dt
import os
import unittest
import unittest.mock

from automatic.decider.clock import OwnerClock
from automatic.decider.keeping import Keeping
from automatic.decider.service import Conflict
from automatic.decider.stays import KEEPING, MOVED
from automatic.decider.tag import Tags
from automatic.nfo.doc import read_doc, render
from automatic.nfo.service import NfoContext
from automatic.nfo.writer import NfoWriter
from automatic.titles import Titles
from test_decider_choose_page import film, show
from test_library_move import FILM, SHOW, Base, Q
from test_nfo_writer import FakeLibrary, FakeQB
from test_titles import a_film, a_show

LAST = "2027-02-14"                             # thirty days after Base's day, 15 January
AFTER = "a move to the automated folder ends first; then it comes back to your own folder"


class Whole(Base):
    """One title, a film or a show, in the owner's own folder. minute() is what every service does once."""

    def begin(self, kind="movie"):
        self.setUp()
        self.kind, self.guid = kind, f"plex://{kind}/one"
        if kind == "movie":
            self.own, self.auto, name, doc = f"{Q}/Movies/{FILM}", f"{Q}/movies-automated/{FILM}", "movie.nfo", a_film()
            self.put(f"Movies/{FILM}/{FILM}.mkv")
            self.plex.add(20, "movie", "Example Film", [f"/media/movies/{FILM}/{FILM}.mkv"])
        else:
            self.own, self.auto, name, doc = self.dest, self.src, "tvshow.nfo", a_show()
            self.mover.enqueue(self.src, "test")
            self.go_on(1)
            self.assertTrue(self.there(self.own))
        self.nfo = name
        with open(os.path.join(self.paths.to_disk(self.own), name), "wb") as f:
            f.write(render(doc))
        st = os.stat(f.name)
        self.store.nfo_index(self.own, "movie" if kind == "movie" else "show", None, "", st.st_size, st.st_mtime)
        self.restart()

    def restart(self):
        self.make()
        clock = OwnerClock("", lambda: self.now)
        self.writer = NfoWriter(self.store, self.roots, FakeLibrary(), FakeQB(), lambda m: None, clock=lambda: self.now, paths=self.paths)
        ctx = NfoContext(store=self.store, relay=None, qbit=None, paths=self.paths, roots=self.roots, plex=None, log=lambda m: None,
                         streaming=lambda: False, clock=lambda: self.now)
        self.tags = Tags(self.store, "1", lambda guid, file: ([], True), ctx.enqueue, ctx.read, clock, lambda m: None)
        self.titles = Titles(ctx, today=lambda: clock.now().date())
        self.titles.warm()
        self.keeping = Keeping(self.store, clock, self.fresh, lambda: None, self.mover, lambda m: self.fail(m))

    def lies(self):
        there = [f for f in (self.own, self.auto) if self.there(f)]
        self.assertEqual(len(there), 1, there)
        return there[0]

    def fresh(self):
        at = self.lies()
        make = film if self.kind == "movie" else show
        t = make("Example", folder=at, pool=at == self.auto)
        return unittest.mock.Mock(titles={self.guid: t.__class__(**{**t.__dict__, "guid": self.guid})}), None

    def ask(self, keep):
        return self.keeping.act({"folder": self.own, "keep": keep})["waits"]

    def minute(self, times=1):
        for _ in range(times):
            self.now += 60
            for one in (self.mover, self.keeping, self.writer):
                one.tick()
            self.tags.tick(quiet=not self.watching)

    def reasons(self):
        return {t["reason"] for t in self.store.tags() if not t["ended"]}

    def told(self):
        """What the .nfo says, and what /v1/titles makes of it."""
        keeps = [(k.reason, k.until, k.by) for k in read_doc(os.path.join(self.paths.to_disk(self.lies()), self.nfo)).keeps]
        row, = [r for r in self.titles.listed()["titles"] if self.lies() in r["folders"]]
        return keeps, row["keep"]

    def ways(self):
        """The moves asked for since the title lay in the owner's own folder."""
        return [(j["to"], j["state"]) for j in self.store.get("library.moves") or [] if j["by"] != "test"]

    def assertHome(self):
        self.minute(5)
        self.assertEqual((self.lies(), self.reasons(), self.store.get("decider.keep"), self.told()), (self.own, set(), {}, ([], None)))
        self.assertClean()


class Undo(Whole):
    def test_a_film_and_a_show_visit_for_thirty_days_and_their_nfo_says_so(self):
        for kind in ("movie", "show"):
            with self.subTest(kind):
                self.begin(kind)
                self.assertEqual(self.ask(False), "its move to the automated folder is queued")
                self.minute(5)
                self.assertEqual((self.lies(), self.reasons()), (self.auto, {MOVED}))
                self.assertEqual(self.told(), ([(MOVED, LAST, "viewer")], {"why": MOVED, "until": LAST}))
                self.now = dt.datetime(2027, 2, 14, 23, 50, tzinfo=dt.timezone.utc).timestamp()
                self.minute(3)
                self.assertEqual(self.told()[1], {"why": MOVED, "until": LAST}, "the last day counts")
                self.now += 3600
                self.minute(3)
                self.assertEqual(self.told(), ([], None))

    def test_the_nfo_says_it_while_the_move_waits_too(self):
        self.begin()
        self.watching = True
        self.ask(False)
        self.minute(2)
        self.watching = False
        with unittest.mock.patch.object(self.mover, "_not_yet", return_value="Plex is scanning"):
            self.minute(3)
            self.assertEqual((self.lies(), self.told()), (self.own, ([(MOVED, LAST, "viewer")], {"why": MOVED, "until": LAST})))
            self.assertEqual(self.ask(True), "")
        self.assertHome()
        self.assertEqual(self.ways(), [("automated", "refused")])

    def test_a_queued_move_is_taken_back(self):
        for kind in ("movie", "show"):
            for restart in (False, True):
                with self.subTest(kind, restart=restart):
                    self.begin(kind)
                    self.watching = True
                    self.ask(False)
                    self.minute(2)
                    if restart:
                        self.restart()
                    self.assertEqual(self.ask(True), "")
                    self.watching = False
                    if restart:
                        self.restart()
                    self.assertHome()
                    self.assertEqual(self.ways(), [("automated", "refused")])

    def test_the_undo_comes_while_the_worker_asks_whether_it_can_begin(self):
        self.begin()
        self.ask(False)
        real = self.mover._not_yet

        def slow(job):
            said = real(job)
            self.assertEqual(self.ask(True), "")
            self.mover._not_yet = real
            return said
        self.mover._not_yet = slow
        self.assertHome()
        self.assertEqual(self.ways(), [("automated", "refused")])

    def test_the_undo_comes_while_the_move_runs(self):
        """At each of its steps: it ends, and the way back follows within minutes."""
        for step in ("_quiet", "_snapshot", "_rename", "_verify", "_record", "_finish"):
            for restart in (False, True):
                with self.subTest(step, restart=restart):
                    self.begin("show" if restart else "movie")
                    self.ask(False)
                    real, said = getattr(self.mover, step), []

                    class Stop(BaseException):
                        pass

                    def meanwhile(job):
                        if not said:
                            said.append(self.ask(True))
                            self.assertEqual(self.reasons(), {KEEPING})
                            if restart:
                                raise Stop
                        real(job)
                    setattr(self.mover, step, meanwhile)
                    if restart:
                        with self.assertRaises(Stop):
                            self.mover.tick()
                        self.restart()
                    self.minute(3)
                    self.assertEqual(said, [AFTER])
                    self.assertHome()
                    self.assertEqual(self.ways(), [("automated", "moved"), ("library", "moved")])

    def test_while_the_way_back_waits_its_nfo_no_longer_says_that_the_owner_moved_it(self):
        self.begin()
        self.watching = True
        self.ask(False)
        self.minute()
        self.watching = False
        self.tags.tick(quiet=True)
        self.writer.tick()
        self.assertEqual(self.told()[1], {"why": MOVED, "until": LAST})
        real = self.mover._rename

        def meanwhile(job):
            real(job)
            self.assertEqual(self.ask(True), AFTER)
            self.mover._not_yet = lambda job: "Plex is scanning"
        self.mover._rename = meanwhile
        self.minute(4)
        self.assertEqual((self.lies(), self.reasons(), self.told()), (self.auto, {KEEPING}, ([], None)))
        self.assertEqual(self.keeping.view()["waiting"], [{"folder": self.auto, "title": "Example", "waits": "Plex is scanning"}])
        self.restart()
        self.assertHome()

    def test_the_first_move_is_rolled_back_after_the_undo(self):
        for restart in (False, True):
            with self.subTest(restart=restart):
                self.begin()
                self.ask(False)
                real = self.mover._rename

                def meanwhile(job):
                    self.assertEqual(self.ask(True), AFTER)
                    self.plex.scans = False                 # Plex never lists it there, so the mover puts it back
                    real(job)
                self.mover._rename = meanwhile
                self.mover.tick()
                self.plex.scans = True
                if restart:
                    self.restart()
                self.assertHome()
                self.assertEqual(self.ways(), [("automated", "rolled_back")])

    def test_a_move_that_is_rolled_back_or_refused_is_no_visit(self):
        for restart in (False, True):
            with self.subTest(restart=restart):
                self.begin()
                self.ask(False)
                self.plex.scans = False
                self.mover.tick()
                self.plex.scans = True
                if restart:
                    self.restart()
                self.assertHome()
                self.assertEqual(self.ways(), [("automated", "rolled_back")])
        self.begin()
        self.watching = True
        self.ask(False)
        self.minute(2)
        self.plex.items.clear()                             # Plex lists nothing in it: refused at its turn
        self.watching = False
        self.minute()
        self.assertEqual((self.ways(), self.reasons(), self.store.get("decider.keep")), ([("automated", "refused")], set(), {}))

    def test_a_keep_that_waits_is_taken_back_and_one_that_runs_is_not(self):
        self.begin()
        self.ask(False)
        self.minute(5)
        self.watching = True
        self.assertEqual(self.ask(True), "its move to your own folder is queued")
        self.minute()
        self.assertEqual(self.ask(False), "")
        self.watching = False
        self.minute(5)
        self.assertEqual((self.lies(), self.reasons(), self.ways()), (self.auto, {MOVED}, [("automated", "moved"), ("library", "refused")]))
        self.assertEqual(self.told(), ([(MOVED, LAST, "viewer")], {"why": MOVED, "until": LAST}))
        self.ask(True)
        real = self.mover._rename

        def meanwhile(job):
            with self.assertRaisesRegex(Conflict, "a library move of it is not finished"):
                self.ask(False)
            real(job)
        self.mover._rename = meanwhile
        self.mover.tick()
        self.assertHome()

    def test_do_and_undo_in_a_row(self):
        for last in (True, False):
            with self.subTest(keep=last):
                self.begin()
                self.watching = True
                for n in range(6 if last else 7):
                    self.ask(n % 2 == 1)
                    self.minute(n % 3)
                    self.assertLessEqual(sum(state == "queued" for _, state in self.ways()), 1)
                self.watching = False
                self.minute(5)
                if last:
                    self.assertHome()
                else:
                    self.assertEqual((self.lies(), self.reasons(), self.told()[1]), (self.auto, {MOVED}, {"why": MOVED, "until": LAST}))


if __name__ == "__main__":
    unittest.main()
