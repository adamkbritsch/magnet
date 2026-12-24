"""Keep and Stop Keeping: the tag at once, the move when it can be (made-up titles, a made-up mover)."""
import unittest
from datetime import datetime, timedelta, timezone

from automatic.decider.clock import OwnerClock
from automatic.decider.keeping import DAY, Keeping
from automatic.decider.service import Conflict
from automatic.decider.stays import HIS, KEEPING, MOVED, NO, WATCHING, why
from test_decider_choose_page import film
from test_decider_week import Base


class Mover:
    """The library move's own door: it takes a folder, refuses some, and its jobs go on when the test says so."""

    def __init__(self):
        self.jobs, self.no, self.busy_with = [], {}, ""

    def enqueue(self, path, by="", to="library"):
        no = self.no.get(path)
        self.jobs.append({"id": len(self.jobs) + 1, "state": "refused" if no else "queued", "src": path, "to": to, "by": by, "note": None, "error": no})
        return {"id": len(self.jobs)}

    def view(self, jid):
        return next((j for j in self.jobs if j["id"] == jid), None)

    def busy(self, paths):
        return self.busy_with or next(("a library move of it is not finished" for j in self.jobs if j["state"] in ("queued", "running")
                                       and {self.other(j["src"]), j["src"]} & set(paths)), "")

    @staticmethod
    def other(folder):
        return folder.replace("/movies-automated/", "/movies/") if "/movies-automated/" in folder else folder.replace("/movies/", "/movies-automated/")

    def of(self, what):
        job = max((j for j in self.jobs if what in (j["id"], j["src"], self.other(j["src"]))), key=lambda j: (j["state"] != "refused", j["id"]), default=None)
        return job and {**job, "dest": self.other(job["src"]), "at": job.get("at", self.other(job["src"]) if job["state"] == "moved" else job["src"])}

    def drop(self, jid):
        job = self.view(jid)
        if job["state"] != "queued":
            return False
        job.update(state="refused", error="it was taken back")
        return True


class Lever(Base):
    def setUp(self):
        super().setUp()
        self.mover = Mover()
        self.keeping = self.keeper()
        self.folder = self.titles["plex://Quiet Bay"].folder

    def keeper(self, mover=True, week=True):
        return Keeping(self.store, OwnerClock("", lambda: self.now), self.fresh, lambda: self.week if week else None, self.mover if mover else None, self.said.append)

    def keep(self, name="Quiet Bay", **kw):
        return self.keeping.act({"folder": self.titles["plex://" + name].folder, "title": name, "keep": True, **kw})

    def stop(self, name="Quiet Bay"):
        return self.keep(name, keep=False)

    def held(self):
        return {(t["guid"], t["reason"], t["until"], t["by"]) for t in self.store.tags() if not t["ended"]}

    def until(self, days=30):
        return (datetime.fromtimestamp(self.now, timezone.utc).date() + timedelta(days=days)).isoformat()

    def visiting(self):
        """The one tag it has: moved here by himself, for thirty days."""
        return {("plex://Quiet Bay", MOVED, self.until(), "viewer")}

    def ways(self):
        """Every move asked for: where to, and how it stands."""
        return [(j["to"], j["state"]) for j in self.mover.jobs]

    def codes(self, name="Quiet Bay"):
        facts, around = self.fresh()
        return [r.code for r in why(facts.titles["plex://" + name], around, "A")]


class KeepIt(Lever):
    def test_it_is_kept_at_once_and_moved_when_it_can_be(self):
        self.assertEqual(self.codes(), [])
        got = self.keep()
        self.assertEqual(got, {"folder": self.folder, "title": "Quiet Bay", "kept": True, "waits": "its move to your own folder is queued"})
        self.assertEqual((self.held(), self.codes()), ({("plex://Quiet Bay", KEEPING, "", "viewer")}, ["kept"]))
        job, = self.mover.jobs
        self.assertEqual((job["src"], job["to"]), (self.folder, "library"))
        job["state"], job["note"] = "running", "somebody is watching"
        self.keeping.tick()
        self.assertEqual(self.keeping.view(), {"waiting": [{"folder": self.folder, "title": "Quiet Bay", "waits": "somebody is watching"}]})

    def test_the_tag_ends_when_the_move_is_done(self):
        self.keep()
        self.change("Quiet Bay", pool=False, folder="/queue/Disk1/movies/Quiet Bay (2019)")
        self.mover.jobs[0]["state"] = "moved"
        self.keeping.tick()
        self.assertEqual((self.held(), self.codes(), self.keeping.view()), (set(), ["kept"], {"waiting": []}))
        self.keeping.tick()
        self.assertEqual(len(self.mover.jobs), 1)

    def test_it_works_with_the_mover_off(self):
        self.keeping = self.keeper(mover=False)
        self.assertEqual(self.keep()["waits"], "moving titles to your own folder is switched off; it stays all the same")
        self.keeping.tick()
        self.assertEqual((self.codes(), len(self.keeping.view()["waiting"])), (["kept"], 1))
        self.keeping = self.keeper()                        # switched on, some deploy later
        self.keeping.tick()
        self.assertEqual([j["src"] for j in self.mover.jobs], [self.folder])

    def test_a_move_that_came_to_nothing_is_tried_again_the_next_day(self):
        self.mover.no[self.folder] = "there is a folder of that name already"
        self.assertEqual(self.keep()["waits"], "there is a folder of that name already")
        self.keeping.tick()
        self.assertEqual((len(self.mover.jobs), self.codes()), (1, ["kept"]))
        self.mover.no, self.now = {}, self.now + DAY
        self.titles = None                                  # Plex gives no answer: nothing is known, so nothing is moved
        self.keeping.tick()
        self.assertEqual(len(self.mover.jobs), 1)
        self.titles = {t.guid: t for t in [film("Quiet Bay")]}
        self.keeping.tick()
        self.assertEqual([j["state"] for j in self.mover.jobs], ["refused", "queued"])

    def test_a_title_that_came_to_his_folder_by_another_way_is_done(self):
        self.mover.no[self.folder] = "no"
        self.keep()
        self.change("Quiet Bay", pool=False, folder="/queue/Disk1/movies/Quiet Bay (2019)")
        self.now += DAY
        self.keeping.tick()
        self.assertEqual((self.held(), self.keeping.view(), len(self.mover.jobs)), (set(), {"waiting": []}, 1))

    def test_a_tag_ended_elsewhere_ends_the_wait(self):
        self.keeping = self.keeper(mover=False)
        self.keep()
        self.store.tag_end("plex://Quiet Bay", KEEPING, self.now)
        self.keeping = self.keeper()
        self.keeping.tick()
        self.assertEqual((self.keeping.view(), self.mover.jobs), ({"waiting": []}, []))

    def test_twice_is_one_move(self):
        self.keep()
        self.keep()
        self.assertEqual(len(self.mover.jobs), 1)

    def test_it_comes_off_the_list_at_once(self):
        for stage in ("paper", "ask"):
            self.stage = stage
            self.put("Quiet Bay")
            self.keep()
            self.assertEqual((self.row()["state"], self.row()["said"]), ("off", "you are keeping it"))
            self.store.tag_end("plex://Quiet Bay", KEEPING, self.now)
            self.now += 60

    def test_a_yes_that_has_not_begun_is_taken_back(self):
        self.put("Quiet Bay")
        self.yes()
        self.keep()
        self.assertEqual((self.row()["state"], self.offload.jobs[self.folder]["state"]), ("off", "cancelled"))

    def test_one_that_is_leaving_already_is_refused(self):
        self.put("Quiet Bay")
        self.yes()
        self.offload.jobs[self.folder]["state"] = "running"
        with self.assertRaisesRegex(Conflict, "it has begun"):
            self.keep()
        self.assertEqual((self.held(), self.mover.jobs), (set(), []))

    def test_an_answer_to_a_question_about_it(self):
        self.change("Quiet Bay", pool=False)
        self.week.ask(self.pick("Quiet Bay"))
        self.assertEqual(self.keep(), {"folder": self.folder, "title": "Quiet Bay", "kept": True, "waits": ""})
        self.assertEqual((self.row()["state"], self.held(), self.mover.jobs), ("off", set(), []))

    def test_without_a_list_it_works_too(self):
        self.keeping = self.keeper(week=False)
        self.assertTrue(self.keep()["kept"])


class StopKeeping(Lever):
    def test_one_in_his_own_folder_goes_through_the_movers_checks(self):
        self.change("Quiet Bay", pool=False)
        got = self.stop()
        self.assertEqual(got, {"folder": self.folder, "title": "Quiet Bay", "kept": False, "waits": "its move to the automated folder is queued"})
        self.assertEqual([(j["src"], j["to"]) for j in self.mover.jobs], [(self.folder, "automated")])

    def test_what_the_mover_refuses_stays_and_says_why(self):
        self.change("Quiet Bay", pool=False)
        self.mover.no[self.folder] = "it is an upscale, and those stay in your own folders"
        with self.assertRaisesRegex(Conflict, "it is an upscale"):
            self.stop()
        self.assertEqual((self.held(), self.store.get("decider.keep")), (set(), {}), "a title that never moved isn't visiting")

    def test_without_the_mover_it_stays_where_it_is(self):
        self.change("Quiet Bay", pool=False)
        self.keeping = self.keeper(mover=False)
        with self.assertRaisesRegex(Conflict, "can't be moved out of your own folder"):
            self.stop()

    def test_without_a_move_only_the_tag_changes(self):
        self.keeping = self.keeper(mover=False)
        self.keep()
        self.assertEqual(self.stop(), {"folder": self.folder, "title": "Quiet Bay", "kept": False, "waits": ""})
        self.assertEqual((self.held(), self.codes(), self.keeping.view()), (self.visiting(), ["moved"], {"waiting": []}))

    def test_while_its_move_goes_on_he_is_told_to_wait(self):
        self.keep()
        self.mover.jobs[0]["state"] = "running"
        with self.assertRaisesRegex(Conflict, "a library move of it is not finished"):
            self.stop()
        self.assertEqual((self.held(), self.ways()), ({("plex://Quiet Bay", KEEPING, "", "viewer")}, [("library", "running")]))
        self.mover.jobs, self.mover.busy_with = [], "a library move of it is not finished"      # a rename, or the Trash
        with self.assertRaisesRegex(Conflict, "a library move of it is not finished"):
            self.stop()

    def test_his_no_ends_with_it_and_what_he_watches_does_not(self):
        self.store.tag_put("plex://Quiet Bay", NO, "2027-01-01", "", "viewer")
        self.store.tag_put("plex://Quiet Bay", WATCHING, "2027-01-01", "2099-01-01", "magnet")
        self.stop()
        self.assertEqual(self.held(), {("plex://Quiet Bay", WATCHING, "2099-01-01", "magnet")} | self.visiting())


class Ways(Lever):
    """Between his own folder and Visiting."""

    def setUp(self):
        super().setUp()
        self.auto, self.own = self.folder, Mover.other(self.folder)

    def in_his_own(self):
        self.change("Quiet Bay", folder=self.own, pool=False)
        self.folder = self.own

    def moved(self, state="moved", **kw):
        """The newest move ends, and Plex shows the title where it is then."""
        job = self.mover.jobs[-1]
        job.update(state=state, **kw)
        at = self.mover.of(job["id"])["at"]
        self.change("Quiet Bay", folder=at, pool=at == self.auto)


class Visiting(Ways):
    """Keep: false puts a title into Visiting, and holds it there for thirty days."""

    def test_one_that_is_visiting_stays_for_thirty_days(self):
        self.assertEqual(self.stop()["waits"], "")
        self.assertEqual((self.held(), self.codes(), self.mover.jobs), (self.visiting(), ["moved"], []))
        facts, around = self.fresh()
        self.assertEqual([r.told for r in why(facts.titles["plex://Quiet Bay"], around)], ["you moved it here yourself, so it stays until 13 April 2027"])
        self.assertEqual(why(facts.titles["plex://Quiet Bay"], around, HIS), [])
        self.now += 30 * DAY
        self.assertEqual(self.codes(), ["moved"], "its last day")
        self.now += DAY
        self.assertEqual(self.codes(), [], "over by itself")

    def test_the_ai_never_gets_past_it(self):
        self.stage = "auto"
        self.put("Quiet Bay")
        self.stop()
        self.now += 8 * DAY
        self.week.tick()
        self.assertEqual((self.row()["state"], self.offload.asked), ("off", []))
        for waits in ("", "A", "B", "C", "D"):
            facts, around = self.fresh()
            self.assertEqual([r.code for r in why(facts.titles["plex://Quiet Bay"], around, waits)], ["moved"])

    def test_the_last_day_is_the_owners_and_no_clock_change_moves_it(self):
        """Thirty days of 24 hours would end on another day when the clocks change, or late in the evening."""
        for zone, at, last in (("Europe/Berlin", "2027-03-14T23:30:00+01:00", "2027-04-13"), ("Europe/Berlin", "2027-10-10T00:10:00+02:00", "2027-11-09"),
                               ("America/Denver", "2027-03-13T23:30:00-07:00", "2027-04-12"), ("America/Denver", "2026-12-23T20:00:00-07:00", "2027-01-22")):
            self.now = datetime.fromisoformat(at).timestamp()
            self.keeping = Keeping(self.store, OwnerClock(zone, lambda: self.now), self.fresh, lambda: None, self.mover, self.said.append)
            self.stop()
            tag, = [t for t in self.store.tags() if t["reason"] == MOVED]
            self.assertEqual((tag["start"], tag["until"]), (at[:10], last), zone)

    def test_from_his_own_folder_it_is_held_at_once_and_moved_when_it_can_be(self):
        self.in_his_own()
        self.assertEqual(self.stop()["waits"], "its move to the automated folder is queued")
        self.assertEqual((self.held(), self.ways()), (self.visiting(), [("automated", "queued")]))
        self.mover.jobs[0].update(note="someone is watching on Plex")
        self.keeping.tick()
        self.assertEqual((self.held(), self.keeping.view()), (self.visiting(), {"waiting": []}), "that list is of what is kept")
        self.keeping = self.keeper()                        # a restart
        self.mover.jobs[0]["state"] = "running"
        self.keeping.tick()
        self.moved()
        self.keeping.tick()
        self.assertEqual((self.held(), self.codes(), self.store.get("decider.keep")), (self.visiting(), ["moved"], {}))

    def test_a_move_that_comes_to_nothing_ends_the_tag(self):
        for state in ("refused", "failed", "rolled_back"):
            for restart in (False, True):
                with self.subTest(state, restart=restart):
                    self.setUp()
                    self.in_his_own()
                    self.stop()
                    self.moved(state, error="no")
                    if restart:
                        self.keeping = self.keeper()
                    self.keeping.tick()
                    self.assertEqual((self.held(), self.codes(), self.store.get("decider.keep"), len(self.mover.jobs)), (set(), ["kept"], {}, 1))

    def test_one_that_failed_once_it_had_moved_is_visiting(self):
        """The mover gave up on a later step, and the title is where he wanted it."""
        self.in_his_own()
        self.stop()
        self.moved("failed", at=self.auto, error="stopped at sonarr")
        self.keeping.tick()
        self.assertEqual((self.held(), self.codes(), self.store.get("decider.keep")), (self.visiting(), ["moved"], {}))

    def test_a_folder_that_cannot_be_seen_now_keeps_its_tag(self):
        self.in_his_own()
        self.stop()
        self.mover.jobs[0].update(state="failed", at="")
        self.keeping.tick()
        self.assertEqual(self.held(), self.visiting())
        self.mover.jobs[0]["at"] = self.own
        self.keeping.tick()
        self.assertEqual(self.held(), set())

    def test_a_restart_just_before_or_just_after_the_move_was_asked_for(self):
        """The tag was there first, so nothing gets to Visiting without it."""
        class Stop(BaseException):
            pass
        real = self.mover.enqueue

        def cut(*a, asked, **kw):
            if asked:
                real(*a, **kw)
            raise Stop
        for asked, held in ((False, set()), (True, self.visiting())):
            with self.subTest(asked=asked):
                self.setUp()
                self.in_his_own()
                real, self.mover.enqueue = self.mover.enqueue, lambda *a, **kw: cut(*a, asked=asked, **kw)
                with self.assertRaises(Stop):
                    self.stop()
                self.mover.enqueue, self.keeping = real, self.keeper()
                self.keeping.tick()
                self.assertEqual(self.held(), held)
        self.moved()
        self.keeping.tick()
        self.assertEqual((self.held(), self.codes(), self.store.get("decider.keep")), (self.visiting(), ["moved"], {}))


class Undo(Ways):
    """What was asked last is what happens, however far the first move is."""

    def setUp(self):
        super().setUp()
        self.kept = {("plex://Quiet Bay", KEEPING, "", "viewer")}

    def test_a_move_that_has_not_begun_is_taken_back(self):
        for restart in (False, True):
            with self.subTest(restart=restart):
                self.setUp()
                self.in_his_own()
                self.stop()
                self.mover.jobs[0]["note"] = "someone is watching on Plex"
                self.keeping.tick()
                if restart:
                    self.keeping = self.keeper()
                self.assertEqual(self.keep(), {"folder": self.own, "title": "Quiet Bay", "kept": True, "waits": ""})
                self.keeping.tick()
                self.assertEqual((self.held(), self.ways(), self.codes(), self.store.get("decider.keep")), (set(), [("automated", "refused")], ["kept"], {}))

    def test_one_that_has_begun_ends_and_a_move_back_follows(self):
        for restart in (False, True):
            with self.subTest(restart=restart):
                self.setUp()
                self.in_his_own()
                self.stop()
                self.mover.jobs[0]["state"] = "running"
                says = "a move to the automated folder ends first; then it comes back to your own folder"
                self.assertEqual(self.keep()["waits"], says)
                self.assertEqual((self.held(), self.ways()), (self.kept, [("automated", "running")]))
                if restart:
                    self.keeping = self.keeper()
                self.keeping.tick()
                self.assertEqual(self.keeping.view(), {"waiting": [{"folder": self.own, "title": "Quiet Bay", "waits": says}]})
                self.moved()
                if restart:
                    self.keeping = self.keeper()
                self.keeping.tick()                         # not a day later
                self.assertEqual((self.held(), self.ways()), (self.kept, [("automated", "moved"), ("library", "queued")]))
                self.assertEqual((self.mover.jobs[1]["src"], self.keeping.view()["waiting"][0]["waits"]), (self.auto, "its move to your own folder is queued"))
                self.moved()
                self.keeping.tick()
                self.assertEqual((self.held(), self.codes(), self.store.get("decider.keep"), len(self.mover.jobs)), (set(), ["kept"], {}, 2))

    def test_when_the_first_move_fails_nothing_more_is_needed(self):
        for state in ("refused", "failed", "rolled_back"):
            with self.subTest(state):
                self.setUp()
                self.in_his_own()
                self.stop()
                self.mover.jobs[0]["state"] = "running"
                self.keep()
                self.keeping = self.keeper()                # a restart in between
                self.moved(state, error="no")
                self.keeping.tick()
                self.assertEqual((self.held(), self.codes(), self.store.get("decider.keep"), len(self.mover.jobs)), (set(), ["kept"], {}, 1))

    def test_one_that_was_put_back_to_wait_never_goes(self):
        self.in_his_own()
        self.stop()
        self.mover.jobs[0]["state"] = "running"
        self.keep()
        self.mover.jobs[0].update(state="queued", note="someone is watching on Plex")
        self.keeping.tick()
        self.assertEqual((self.held(), self.ways(), self.store.get("decider.keep")), (set(), [("automated", "refused")], {}))

    def test_the_worker_begins_between_the_look_and_the_drop(self):
        self.in_his_own()
        self.stop()
        real = self.mover.drop

        def late(jid):
            self.mover.jobs[0]["state"] = "running"
            return real(jid)
        self.mover.drop = late
        self.assertIn("ends first", self.keep()["waits"])
        self.assertEqual(self.held(), self.kept)
        self.moved()
        self.keeping.tick()
        self.assertEqual((self.held(), self.ways()), (self.kept, [("automated", "moved"), ("library", "queued")]))

    def test_one_that_is_done_is_moved_back_as_before(self):
        self.in_his_own()
        self.stop()
        self.moved()
        self.keeping.tick()
        self.folder = self.auto
        self.assertEqual(self.keep()["waits"], "its move to your own folder is queued")
        self.assertEqual((self.held(), self.ways()), (self.kept, [("automated", "moved"), ("library", "queued")]))

    def test_the_folder_it_had_before_the_move_will_do(self):
        """The page he presses Undo on is a moment old, and so may Plex be."""
        self.in_his_own()
        self.stop()
        self.mover.jobs[0]["state"] = "moved"               # neither the next tick nor Plex has seen it
        self.assertEqual(self.keep()["waits"], "its move to your own folder is queued")
        self.assertEqual((self.mover.jobs[1]["src"], self.held()), (self.auto, self.kept))
        self.moved()
        self.keeping.tick()
        self.folder = self.auto
        self.assertEqual((self.keep()["waits"], self.held(), len(self.mover.jobs)), ("", set(), 2), "it is in his own folder already")

    def test_while_plex_shows_it_in_both_folders(self):
        self.in_his_own()
        self.stop()
        self.mover.jobs[0]["state"] = "running"
        self.change("Quiet Bay", folder="", pool=False)
        got = self.keep(folder=self.own)
        self.assertEqual((got["title"], got["folder"], self.held()), ("Quiet Bay", self.own, self.kept))
        self.titles = None                                  # nor is Plex needed for a move he asked for here
        self.assertEqual((self.keeping.act({"folder": self.own, "keep": False})["kept"], self.held()), (False, self.visiting()))

    def test_a_keep_that_has_not_begun_to_move_is_taken_back_too(self):
        for restart in (False, True):
            with self.subTest(restart=restart):
                self.setUp()
                self.keep()
                if restart:
                    self.keeping = self.keeper()
                self.assertEqual(self.stop(), {"folder": self.auto, "title": "Quiet Bay", "kept": False, "waits": ""})
                self.keeping.tick()
                self.assertEqual((self.held(), self.ways(), self.store.get("decider.keep")), (self.visiting(), [("library", "refused")], {}))

    def test_do_and_undo_in_a_row_end_in_what_was_asked_last(self):
        for begun in (False, True):
            for last in (True, False):
                with self.subTest(begun=begun, keep=last):
                    self.setUp()
                    self.in_his_own()
                    self.stop()
                    if begun:
                        self.mover.jobs[0]["state"] = "running"
                    for keep in (True, False, False, True, True, False, *[True] * last):
                        self.keep(keep=keep)
                        self.keeping.tick()
                        self.assertLessEqual([j["state"] in ("queued", "running") for j in self.mover.jobs].count(True), 1)
                        self.assertEqual({r for _, r, _, _ in self.held()}, {KEEPING} if keep and begun else set() if keep else {MOVED})
                    for _ in range(3):
                        if self.mover.jobs[-1]["state"] in ("queued", "running"):
                            self.moved()
                        self.keeping.tick()
                    self.assertEqual((self.titles["plex://Quiet Bay"].folder, self.codes(), self.store.get("decider.keep")),
                                     (self.own, ["kept"], {}) if last else (self.auto, ["moved"], {}))
                    self.assertEqual(len(self.held()), 0 if last else 1)

    def test_a_move_another_service_asked_for_is_never_taken_back(self):
        """enqueue() gives him the one that waits already, whoever asked."""
        self.in_his_own()
        self.mover.jobs.append({"id": 1, "state": "queued", "src": self.own, "to": "automated", "by": "another", "note": None, "error": None})
        self.stop()
        self.assertEqual((len(self.mover.jobs), self.held()), (1, self.visiting()))
        self.assertEqual(self.keep()["waits"], "a move to the automated folder ends first; then it comes back to your own folder")
        self.keeping.tick()
        self.assertEqual((self.held(), self.ways()), (self.kept, [("automated", "queued")]))
        self.moved()
        self.keeping.tick()
        self.assertEqual((self.held(), self.ways()), (self.kept, [("automated", "moved"), ("library", "queued")]))
        self.setUp()
        self.mover.jobs.append({"id": 1, "state": "queued", "src": self.auto, "to": "library", "by": "another", "note": None, "error": None})
        with self.assertRaisesRegex(Conflict, "a library move of it is not finished"):
            self.stop()
        self.assertEqual((self.held(), self.ways()), (set(), [("library", "queued")]))

    def test_keep_after_his_yes_to_the_ais_question(self):
        """The week's own move, which nobody else follows once he keeps the title."""
        self.in_his_own()
        self.week.move = self.mover
        self.week.whole = lambda t: t.__class__(**{**t.__dict__, "units": film("Quiet Bay").units})
        self.week.ask(self.pick("Quiet Bay"))
        self.assertEqual(self.yes()["state"], "moving")
        self.assertEqual((self.keep()["waits"], self.ways(), self.row()["state"], self.held()), ("", [("automated", "refused")], "off", set()))

    def test_with_the_mover_off_meanwhile(self):
        self.in_his_own()
        self.stop()
        self.keeping = self.keeper(mover=False)
        self.keeping.tick()
        self.assertEqual(self.held(), self.visiting())
        self.assertEqual(self.keep()["waits"], "moving titles to your own folder is switched off; it stays all the same")
        self.keeping = self.keeper()                        # its queue waited all the while
        self.keeping.tick()
        self.assertEqual((self.held(), self.ways(), self.store.get("decider.keep")), (set(), [("automated", "refused")], {}))

    def test_a_keep_from_before_there_was_an_undo_goes_on(self):
        self.keep()
        self.store.update("decider.keep", lambda rows: {g: {k: v for k, v in r.items() if k != "keep"} for g, r in rows.items()})
        self.keeping.tick()
        self.assertEqual((self.held(), len(self.keeping.view()["waiting"])), (self.kept, 1))
        self.moved()
        self.keeping.tick()
        self.assertEqual((self.held(), self.store.get("decider.keep")), (set(), {}))

    def test_a_move_of_long_ago_says_nothing_about_a_keep_of_now(self):
        """It went to his own folder once, and came back by another way than the mover."""
        self.mover.jobs.append({"id": 1, "state": "moved", "src": self.auto, "to": "library", "by": "viewer", "note": None, "error": None, "at": self.auto})
        self.keeping = self.keeper(mover=False)
        self.keep()
        self.keeping = self.keeper()
        self.keeping.tick()
        self.assertEqual((self.held(), self.ways()), (self.kept, [("library", "moved"), ("library", "queued")]))

    def test_when_plex_shows_it_in_both_folders_a_day_later_it_is_still_held(self):
        self.keep()
        self.mover.jobs[0].update(state="failed", error="stopped", at="")
        self.now += DAY
        self.change("Quiet Bay", folder="", pool=False)
        self.keeping.tick()
        self.assertEqual((self.held(), self.keeping.view()["waiting"][0]["waits"]), (self.kept, "it lies in more than one folder"))

    def test_an_undo_during_a_tick_is_not_written_over(self):
        self.in_his_own()
        self.stop()
        self.mover.jobs[0]["state"] = "running"
        real = self.keeping._rows

        def rows():
            got = real()
            if got and not got["plex://Quiet Bay"]["keep"]:
                self.keeping._rows = real
                self.keep()
            return got
        self.keeping._rows = rows
        self.keeping.tick()
        self.assertEqual((self.held(), self.store.get("decider.keep")["plex://Quiet Bay"]["keep"]), (self.kept, True))


class Asked(Lever):
    def test_only_a_titles_own_folder(self):
        self.change("Old Harbour", folder="", pool=False)       # Plex shows it in two folders
        for body in ({}, [], None, {"folder": self.folder}, {"folder": self.folder, "keep": 1}, {"title": "Quiet Bay", "keep": True},
                     {"folder": "", "title": "Old Harbour", "keep": True}, {"folder": None, "keep": True}, {"folder": 1, "keep": True}):
            with self.assertRaisesRegex(ValueError, "needs folder, and keep", msg=body):
                self.keeping.act(body)
        for folder in ("/queue/Disk9/x", self.folder + "/", self.folder.rsplit("/", 1)[0]):
            with self.assertRaisesRegex(ValueError, "^no title of this library has that folder$", msg=folder):
                self.keeping.act({"folder": folder, "title": "Quiet Bay", "keep": True})
        self.assertEqual((self.held(), self.mover.jobs), (set(), []))

    def test_the_folder_alone_says_which_title_it_is(self):
        """The app sends the name of the .nfo, and Plex can have another."""
        for more in ({"title": "The Quiet Bay"}, {"title": None}, {}):
            got = self.keeping.act({"folder": self.folder, "keep": True, **more})
            self.assertEqual((got["title"], got["folder"], got["kept"]), ("Quiet Bay", self.folder, True), "the name is Plex's")
        self.assertEqual(len(self.mover.jobs), 1)

    def test_when_nothing_is_known(self):
        body = {"folder": self.folder, "title": "Quiet Bay", "keep": True}
        self.titles = None
        with self.assertRaisesRegex(Conflict, "Plex gave no answer"):
            self.keeping.act(body)

    def test_one_that_fails_does_not_stop_the_others(self):
        self.keep()
        self.keep("Old Harbour")
        for job in self.mover.jobs:
            job["state"] = "moved"
        first, ends = self.store.tag_end, []

        def end(guid, *rest):
            ends.append(guid)
            if len(ends) == 1:
                raise OSError("Quiet Bay")
            return first(guid, *rest)
        self.store.tag_end = end
        self.keeping.tick()
        self.assertEqual((len(set(ends)), len(self.keeping.view()["waiting"])), (2, 1))
        self.assertNotIn("Quiet Bay", " ".join(self.said))


if __name__ == "__main__":
    unittest.main()
