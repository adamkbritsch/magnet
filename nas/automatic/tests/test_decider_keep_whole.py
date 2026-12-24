"""Keep and Stop Keeping with the real library move: two titles with one folder name, the Trash, and a restart anywhere (made-up titles only)."""
import itertools
import os
import shutil
import unittest
import unittest.mock

from automatic.decider.facts import NotKnown
from automatic.decider.service import Conflict
from automatic.decider.stays import DAY, KEEPING, MOVED, NO
from automatic.library_move import KEPT, exact_files
from test_decider_choose_page import film
from test_decider_undo import AFTER, LAST, Whole
from test_library_move import FILM, Q
from test_library_move_trash import ForgetfulPlex

A, B = "plex://movie/A", "plex://movie/B"
TAKEN = "a folder of that name is already where it would go"
WRITES = ("put", "update", "tag_put", "tag_end", "tag_seen")


def named(guid, folder, pool):
    t = film(guid[-1], folder=folder, pool=pool)
    return t.__class__(**{**t.__dict__, "guid": guid})


class OneName(Whole):
    """Two films with one folder name: A in Visiting, B in the owner's own folder. The folder the owner presses it on says which one the owner means."""
    PLEX = ForgetfulPlex

    def setUp(self):
        super().setUp()
        self.at, self.away = {}, False

    def begin(self, kind="movie"):
        super().begin(kind)
        self.put(f"movies-automated/{FILM}/other.mkv")
        self.at = {A: self.auto, B: self.own}

    def fresh(self):
        if self.away:
            raise NotKnown("Plex gave no answer")
        return unittest.mock.Mock(titles={g: named(g, at, at == self.auto) for g, at in self.at.items()}), None

    def press(self, folder, keep):
        got = self.keeping.act({"folder": folder, "keep": keep})
        return got["title"], got["waits"]

    def held(self):
        return {(t["guid"], t["reason"]) for t in self.store.tags() if not t["ended"]}

    def rows(self):
        return {guid: row["keep"] for guid, row in (self.store.get("decider.keep") or {}).items()}

    def tick(self):
        self.now += 60
        self.keeping.tick()

    def test_keep_on_the_other_one_leaves_the_first_protected(self):
        self.begin()
        self.assertEqual(self.press(self.auto, True), ("A", TAKEN))
        for _ in range(2):
            self.assertEqual(self.press(self.own, True), ("B", ""))
            self.assertEqual((self.held(), self.rows()), ({(A, KEEPING)}, {A: True}))
            self.tick()
        self.assertEqual(self.press(self.auto, True), ("A", TAKEN))
        shutil.rmtree(self.paths.to_disk(self.own))         # B is gone; A goes home the next day
        del self.at[B]
        for keep in (True, False):
            with self.assertRaisesRegex(ValueError, "no title of this library has that folder"):
                self.press(self.own, keep)                  # the page still shows B: A never was there
        self.plex.add(21, "movie", "A", [f"/media/movies-automated/{FILM}/other.mkv"])
        self.now += DAY
        self.tick()
        self.assertEqual((self.held(), self.ways()[-1]), ({(A, KEEPING)}, ("library", "queued")))
        self.mover.tick()
        self.tick()
        self.assertEqual((self.there(self.own), self.there(self.auto), self.held(), self.rows()), (True, False, set(), {}))

    def test_stop_keeping_the_other_one_changes_nothing_of_the_first(self):
        self.begin()
        self.press(self.auto, True)
        with self.assertRaisesRegex(Conflict, TAKEN):
            self.press(self.own, False)
        self.assertEqual((self.held(), self.rows()), ({(A, KEEPING)}, {A: True}))
        self.assertEqual(self.press(self.auto, False), ("A", ""))
        self.assertEqual((self.held(), self.rows()), ({(A, MOVED)}, {}))

    def test_without_plex_nobody_knows_which_one_it_is(self):
        self.begin()
        self.press(self.auto, True)
        self.away = True
        for keep in (True, False):
            with self.assertRaisesRegex(Conflict, "Plex gave no answer"):
                self.press(self.own, keep)
        self.assertEqual((self.held(), self.rows()), ({(A, KEEPING)}, {A: True}))
        self.assertEqual(self.press(self.auto, False), ("A", ""), "this one is known by its move")

    def test_one_that_comes_where_the_first_has_just_left(self):
        """A went to the other folder, and nobody has looked since. B is in the place it had."""
        for home in (True, False):
            with self.subTest(home=home):
                self.begin()
                gone, new = (self.own, self.auto) if home else (self.auto, self.own)
                shutil.rmtree(self.paths.to_disk(gone))
                self.at = {A: new}
                self.press(new, home) if home else self.press(new, False)
                self.plex.items.clear()
                name = "other.mkv" if home else f"{FILM}.mkv"
                self.plex.add(21, "movie", "A", [f"{self.paths.to_plex(new)}/{name}"])
                self.mover.tick()
                self.assertTrue(self.there(gone))
                self.put(f"{new[len(Q) + 1:]}/new.mkv")
                self.at = {A: gone, B: new}
                self.assertEqual(self.press(new, True), ("B", TAKEN if home else ""))
                self.assertEqual(self.rows(), {A: True, B: True} if home else {A: False})
                self.tick()
                self.assertEqual((self.held(), self.rows()), ({(B, KEEPING)}, {B: True}) if home else ({(A, MOVED)}, {}))
                del self.at[A]                              # Plex hasn't found it where it is now
                with self.assertRaisesRegex(ValueError, "no title of this library has that folder"):
                    self.press(gone, home)

    def trash(self, folder):
        os.makedirs(os.path.join(self.disk, "magnet-trash"), exist_ok=True)
        jid = self.mover.enqueue(folder, "the owner", to="trash", name="#1", files=exact_files(self.paths.to_disk(folder)))["id"]
        self.mover.tick()
        self.assertEqual(self.mover.view(jid)["state"], "moved")
        return jid

    def home_again(self, jid):
        self.mover.enqueue(self.mover.view(jid)["dest"], "the owner", to="back", journal=jid)
        self.mover.tick()

    def in_the_place_of_the_first(self):
        """A was kept, and waited, until its owner put it in the Trash. B is in the place it had."""
        self.begin()
        self.press(self.auto, True)
        self.trash(self.auto)
        self.press(self.own, False)
        self.plex.add(21, "movie", "B", [f"/media/movies/{FILM}/{FILM}.mkv"])
        self.mover.tick()
        self.assertTrue(self.there(self.auto))
        self.at[B] = self.auto

    def test_the_row_of_one_in_the_trash_is_not_for_the_one_in_its_place(self):
        self.in_the_place_of_the_first()
        del self.at[A]
        self.tick()
        self.assertEqual(self.press(self.auto, True), ("B", "its move to your own folder is queued"))
        self.assertEqual((self.held(), self.rows()), ({(A, KEEPING), (B, KEEPING)}, {A: True, B: True}))
        self.assertEqual(self.press(self.auto, False), ("B", ""))
        self.assertEqual((self.held(), self.rows()), ({(A, KEEPING), (B, MOVED)}, {A: True}))

    def test_when_plex_lists_two_titles_in_one_folder(self):
        """One of them is in the Trash, and Plex keeps it as missing. Neither the owner nor the daily try is told that it is the other one."""
        for later in (False, True):
            with self.subTest(later=later):
                self.in_the_place_of_the_first()
                self.tick()
                if later:
                    self.now += DAY
                    self.tick()
                for keep in (True, False):
                    with self.assertRaisesRegex(Conflict, "Plex lists two titles in that folder"):
                        self.press(self.auto, keep)
                self.assertEqual((self.held(), self.ways()[-1]), ({(A, KEEPING), (B, MOVED)}, ("automated", "moved")))

    def test_a_stop_keeping_that_was_cut_does_not_follow_another_titles_move(self):
        """B went to the Trash before the next minute, and A is on its way to the place it had."""
        for back in (False, True):
            with self.subTest(back=back):
                self.begin()
                self.store.update("decider.keep", lambda _: {B: {"folder": self.own, "title": "B", "keep": False, "new": True, "move": 0, "tried": 0, "waits": ""}})
                self.store.tag_put(B, MOVED, "2027-01-15", LAST, "viewer")
                jid = self.trash(self.own)
                self.watching = True
                self.mover.enqueue(self.auto, "another")
                if back:
                    self.watching = False
                    self.home_again(jid)
                self.tick()
                self.assertEqual((self.held(), self.rows()), (set(), {}))

    def test_one_in_the_trash_is_not_the_one_that_comes_in_its_place(self):
        """Plex still lists B where it lay, and somebody else asked for A's move there."""
        self.begin()
        self.trash(self.own)
        self.watching = True
        self.mover.enqueue(self.auto, "another")
        with self.assertRaisesRegex(Conflict, "in the Trash: use Put Back there"):
            self.press(self.own, True)
        self.assertEqual((self.held(), self.rows()), (set(), {}))

    def test_when_the_first_is_gone_the_other_ones_folder_is_not_its_home(self):
        self.begin()
        self.press(self.auto, True)
        shutil.rmtree(self.paths.to_disk(self.auto))        # its volume, or somebody's hand
        self.tick()
        self.assertEqual((self.held(), self.rows()), ({(A, KEEPING)}, {A: True}))
        self.assertEqual(self.press(self.own, True), ("B", ""))
        self.assertEqual((self.held(), self.rows()), ({(A, KEEPING)}, {A: True}))


class ToTheTrash(Whole):
    PLEX = ForgetfulPlex

    def begin(self, where="auto"):
        super().begin()
        os.makedirs(os.path.join(self.disk, "magnet-trash"))
        if where == "auto":
            self.ask(False)
            self.minute(5)
        self.home = self.lies()

    def restart(self):
        super().restart()
        self.keeping.fresh = lambda: self.fresh() if self.there(self.own) or self.there(self.auto) else (unittest.mock.Mock(titles={}), None)

    def trash(self):
        return self.mover.enqueue(self.home, "the owner", to="trash", name=FILM + " #1", files=exact_files(self.paths.to_disk(self.home)))["id"]

    def state(self):
        return self.store.tags(), self.store.get("decider.keep"), self.ways()

    def assertRefused(self, words):
        before = self.state()
        for keep in (True, False):
            with self.assertRaisesRegex(Conflict, words):
                self.keeping.act({"folder": self.home, "keep": keep})
            self.assertEqual(self.state(), before)

    def test_keep_is_refused_from_the_yes_to_the_trash_until_it_is_home(self):
        for where in ("own", "auto"):
            with self.subTest(where):
                self.begin(where)
                week = unittest.mock.Mock()
                self.keeping.week = lambda: week
                self.watching = True
                jid = self.trash()
                self.assertRefused("on its way to the Trash")
                self.mover.tick()
                self.assertRefused("on its way to the Trash")
                self.watching, real, seen = False, self.mover._left, []
                self.mover._left = lambda job: seen.append(self.assertRefused("on its way to the Trash")) or real(job)
                self.mover.tick()
                self.assertEqual((len(seen), self.mover.view(jid)["state"]), (1, "moved"))
                stale, self.keeping.fresh = self.keeping.fresh, lambda: (unittest.mock.Mock(titles={self.guid: named(self.guid, self.home, where == "auto")}), None)
                self.assertRefused("in the Trash: use Put Back there")       # Plex still lists it as missing
                self.keeping.fresh = stale
                self.watching = True
                back = self.mover.enqueue(self.mover.view(jid)["dest"], "the owner", to="back", journal=jid)["id"]
                self.assertRefused("on its way back from the Trash")
                self.assertEqual(week.mock_calls, [], "nor is it off the week's list")
                self.watching = False
                self.mover.tick()
                self.assertEqual((self.mover.view(back)["state"], self.lies()), ("moved", self.home))
                self.assertEqual(self.ask_at(True), "" if where == "own" else "its move to your own folder is queued")
                self.minute(5)
                self.assertEqual((self.lies(), self.reasons(), self.store.get("decider.keep")), (self.own, set(), {}))

    def ask_at(self, keep):
        return self.keeping.act({"folder": self.home, "keep": keep})["waits"]

    def test_an_older_one_of_its_name_is_in_the_trash(self):
        """The page shows the title where it was before its move. What went to the Trash from there was another one."""
        for where, keep in (("auto", True), ("own", False)):
            with self.subTest(where):
                self.begin(where)
                jid = self.trash()
                self.mover.tick()
                self.assertEqual(self.mover.view(jid)["state"], "moved")
                folder, page = ("movies-automated", self.auto) if where == "auto" else ("Movies", self.own)
                self.put(f"{folder}/{FILM}/{FILM}.mkv")
                self.plex.add(30, "movie", "Example Film", [f"/media/{'movies-automated' if where == 'auto' else 'movies'}/{FILM}/{FILM}.mkv"])
                self.home = page
                self.ask_at(keep)
                self.minute(5)
                self.assertNotEqual(self.lies(), page)
                self.assertEqual(self.ask_at(keep), "", "pressed once more")
                self.ask_at(not keep)
                self.minute(5)
                self.assertEqual(self.lies(), page, "and the other lever takes it back")

    def test_one_that_goes_to_visiting_first_and_to_the_trash_after(self):
        """Its move to the Trash is from the folder it has just left. When Plex doesn't take the first one, it goes there after all."""
        self.begin("own")
        self.ask_at(False)
        self.trash()
        real, seen = self.mover._verify, []

        def moved(job):
            self.home = self.auto
            seen.append(self.assertRefused("on its way to the Trash"))
            real(job)
        self.mover._verify = moved
        self.mover.tick()
        self.assertEqual((len(seen), self.lies(), self.reasons()), (1, self.auto, {MOVED}))
        self.mover.tick()                                   # there is nothing where the second one was to take it from
        self.assertEqual((self.mover.trashed([self.auto]), self.ask_at(True)), ("", "its move to your own folder is queued"))

    def test_an_old_page_shows_the_folder_it_has_left(self):
        """It lies in Visiting by now, and its move to the Trash waits there."""
        self.begin()
        self.watching = True
        self.trash()
        self.home = self.own
        self.assertRefused("on its way to the Trash")

    def test_another_ones_place_in_the_trash_is_no_reason(self):
        """What lay in the owner's own folder under this name is in the Trash. This one is on its way there, and the owner presses it twice."""
        self.begin("own")
        self.trash()
        self.mover.tick()
        self.put(f"movies-automated/{FILM}/{FILM}.mkv")
        self.watching, self.home = True, self.auto
        self.assertEqual([self.ask_at(True) for _ in range(2)], ["its move to your own folder is queued"] * 2)

    def test_one_the_trash_did_not_get_can_be_kept(self):
        self.begin()
        self.watching = True
        self.trash()
        self.put(f"movies-automated/{FILM}/new.mkv")        # not what the owner said yes to
        self.watching = False
        self.minute()
        self.assertEqual((self.lies(), self.ask_at(True)), (self.auto, "its move to your own folder is queued"))

    def test_a_move_between_the_owners_two_folders_is_no_reason(self):
        self.begin()
        self.watching = True
        self.assertEqual([self.ask_at(keep) for keep in (True, True, False, True)], ["its move to your own folder is queued"] * 2 + ["", "its move to your own folder is queued"])


class Stop(BaseException):
    """The power goes."""


class AnyMoment(Whole):
    """The service ends between any two of its writes, and comes up again."""

    def cut(self, n):
        """After n writes from now."""
        left = [n]
        for name in WRITES:
            def write(*a, _real=getattr(type(self.store), name).__get__(self.store), **kw):
                left[0] -= 1
                if left[0] < 0:
                    raise Stop
                return _real(*a, **kw)
            setattr(self.store, name, write)

    def whole(self):
        for name in WRITES:
            self.store.__dict__.pop(name, None)

    def own_at_rest(self):
        pass

    def visiting(self):
        self.ask(False)
        self.minute(5)
        self.store.tag_put(self.guid, NO, "2027-01-01", "", "viewer")

    def on_its_way_there(self):
        self.watching = True
        self.ask(False)

    def on_its_way_home(self):
        self.visiting()
        self.watching = True
        self.ask(True)

    def just_there(self):
        """Its move has ended, and the next minute hasn't come."""
        self.ask(False)
        self.mover.tick()

    def just_home(self):
        self.visiting()
        self.ask(True)
        self.mover.tick()

    def just_home_and_an_upscale(self):
        self.just_home()
        self.put(f"Movies/{FILM}/{FILM} 2160p AI Upscaled.mkv")

    def never_went(self):
        self.ask(False)
        self.plex.scans = False
        self.mover.tick()
        self.plex.scans = True

    def going_there(self):
        """Its move runs, and has renamed it."""
        self.ask(False)
        self.stop_at("_verify")

    def going_home(self):
        self.visiting()
        self.ask(True)
        self.stop_at("_verify")

    def undone_while_it_went(self):
        self.going_there()
        self.ask(True)

    def stop_at(self, step):
        with unittest.mock.patch.object(self.mover, step, side_effect=Stop):
            self.assertRaises(Stop, self.mover.tick)

    STATES = (own_at_rest, visiting, on_its_way_there, on_its_way_home, just_there, just_home, just_home_and_an_upscale,
              never_went, going_there, going_home, undone_while_it_went)

    def test_a_restart_at_any_write_ends_right_by_itself(self):
        cuts = 0
        for state, keep, first in itertools.product(self.STATES, (True, False), ("keeping", "mover")):      # first: who goes on first
            for n in itertools.count():
                self.begin()
                state(self)
                self.cut(n)
                try:
                    self.keeping.act({"folder": self.lies(), "keep": keep})
                    cut = False
                except (Conflict, Stop) as e:
                    cut = isinstance(e, Stop)
                self.whole()
                cuts += cut
                with self.subTest(state.__name__, keep=keep, first=first, n=n):
                    self.assertEnds(first)
                if not cut:
                    break
        self.assertGreater(cuts, 200)

    def test_a_stop_keeping_that_was_cut_before_its_move_was_asked_for_is_none(self):
        """The owner got no answer. That it once came home by a move is no yes to the way back."""
        for state in (AnyMoment.own_at_rest, AnyMoment.just_home):
            with self.subTest(state.__name__):
                self.begin()
                state(self)
                self.minute(2)
                self.store.tag_end(self.guid, NO, self.now)
                before = self.ways()
                self.cut(2)
                self.assertRaises(Stop, self.ask, False)
                self.whole()
                self.assertEqual(self.reasons(), {MOVED})
                self.restart()
                self.assertHome()
                self.assertEqual(self.ways(), before)

    def assertEnds(self, first):
        self.watching = False
        self.restart()
        if first == "mover":
            self.mover.tick()
        self.assertTrue(self.lies() == self.own or self.reasons() - {NO}, "nothing gets to Visiting without a tag")
        self.keeping.tick()
        self.assertFollowed()
        self.minute(8)
        self.now += DAY                                     # one that was refused meanwhile is tried again
        self.minute(8)
        self.assertEqual((self.reasons() - {NO}, self.store.get("decider.keep") or {}), (set() if self.lies() == self.own else {MOVED}, {}))
        self.assertEqual({state for _, state in self.ways()} & {"queued", "running"}, set())
        self.assertEqual(self.told()[1] and self.told()[1]["why"], None if self.lies() == self.own else MOVED)
        self.assertClean()

    def assertFollowed(self):
        """After the first look: protected as long as it is in Visiting, and a tag that has no end of its own has a row."""
        rows = self.store.get("decider.keep") or {}
        self.assertTrue(self.lies() == self.own or self.reasons() & {KEEPING, MOVED})
        self.assertLessEqual(KEEPING in self.reasons(), self.guid in rows)
        self.assertTrue(MOVED not in self.reasons() or self.lies() == self.auto or self.guid in rows)


class Slow(Whole):
    """What comes in between."""

    def test_its_files_get_new_names_while_the_way_home_waits(self):
        self.begin()
        self.ask(False)
        self.minute(5)
        self.watching = True
        self.ask(True)
        self.mover.enqueue_names(self.auto, {f"{FILM}.mkv": f"{FILM} 1080p.mkv"}, "test")
        with self.assertRaisesRegex(Conflict, "a library move of it is not finished"):
            self.ask(False)
        self.watching = False
        self.minute(2)
        self.assertEqual((self.lies(), self.reasons()), (self.own, set()), "the way home was not taken back")

    def test_pressed_again_once_it_had_moved_and_then_it_is_put_back(self):
        """The .nfo that lies in the owner's own folder again says nothing of a visit."""
        self.begin()
        self.watching = True
        self.ask(False)
        self.tags.tick(quiet=True)
        self.writer.tick()
        self.assertEqual(self.told()[1], {"why": MOVED, "until": LAST})
        self.watching, real = False, self.mover._verify

        def meanwhile(job):
            self.assertEqual(self.ask(False), "its move to the automated folder is queued")
            real(job)
        self.mover._verify, self.plex.scans = meanwhile, False
        self.mover.tick()
        self.plex.scans = True
        self.assertHome()
        self.assertEqual(self.ways(), [("automated", "rolled_back")])

    def forgotten(self, end):
        """The mover forgets a move before anybody has looked: so many others end in the same minute."""
        self.begin("show")
        self.watching = True
        self.ask(False)
        self.tags.tick(quiet=True)
        self.writer.tick()
        self.watching = False
        if end == "refused":
            self.plex.items.clear()
        self.mover.tick()
        self.now += 1
        for n in range(KEPT + 1):
            self.mover.enqueue(f"{Q}/Movies/None {n}", "test", to="automated")
        self.assertIsNone(self.mover.of(self.own))

    def test_a_move_that_the_mover_has_forgotten(self):
        for restart in (False, True):
            with self.subTest("moved", restart=restart):
                self.forgotten("moved")
                if restart:
                    self.restart()
                self.minute(5)
                self.assertEqual((self.lies(), self.reasons(), self.store.get("decider.keep")), (self.auto, {MOVED}, {}))
                self.assertEqual(self.told()[1], {"why": MOVED, "until": LAST})
            with self.subTest("refused", restart=restart):
                self.forgotten("refused")
                if restart:
                    self.restart()
                real, self.keeping.fresh = self.keeping.fresh, unittest.mock.Mock(side_effect=NotKnown("Plex gave no answer"))
                self.minute()
                self.assertEqual((self.reasons(), len(self.store.get("decider.keep"))), ({MOVED}, 1), "nobody knows yet")
                self.keeping.fresh = real
                self.assertHome()

    def test_its_folder_cannot_be_read_when_the_owner_presses_it(self):
        """A file goes while the mover lists it, as the .nfo writer's own do. The next minute asks again."""
        for keep in (True, False):
            with self.subTest(keep=keep):
                self.begin()
                if keep:
                    self.ask(False)
                    self.minute(5)
                with unittest.mock.patch("automatic.library_move._listing", side_effect=FileNotFoundError(2, "gone")):
                    self.assertRaises(FileNotFoundError, self.ask, keep)
                if keep:
                    self.assertEqual((self.reasons(), len(self.keeping.view()["waiting"])), ({KEEPING}, 1))
                self.assertHome()

    def test_undone_while_the_mover_is_switched_off(self):
        """The way home is still queued for the day it is on again: it goes, and the way back follows."""
        for queued in (True, False):
            with self.subTest(queued=queued):
                self.begin()
                self.ask(False)
                self.minute(5)
                if not queued:                              # nor has the mover ever heard of it
                    self.store.put("library.moves", [])
                    self.restart()
                self.watching = True
                if queued:
                    self.ask(True)
                self.keeping.mover = None
                for keep in (True, False):
                    waits = self.keeping.act({"folder": self.auto, "keep": keep})["waits"]
                    self.keeping.tick()
                self.assertEqual((waits, self.reasons(), self.keeping.view()), ("", {MOVED}, {"waiting": []}))
                self.restart()
                self.watching = False
                self.minute(5)
                self.assertEqual((self.lies(), self.reasons(), self.store.get("decider.keep")), (self.auto, {MOVED}, {}))
                self.assertEqual(self.ways(), [("automated", "moved"), ("library", "moved"), ("automated", "moved")] if queued else [])

    def test_undone_while_it_went_and_somebody_else_asked_too(self):
        self.begin()
        self.watching = True
        self.ask(False)
        other = self.mover.enqueue(self.own, "another", to="automated")["id"]
        self.assertEqual(self.ask(True), AFTER)
        self.watching = False
        self.minute()
        self.assertEqual(self.mover.view(other)["state"], "moved")
        self.assertHome()
        self.assertEqual(self.ways(), [("automated", "moved"), ("library", "moved")])


if __name__ == "__main__":
    unittest.main()
