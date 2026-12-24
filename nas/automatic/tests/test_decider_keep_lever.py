"""Keep and Stop Keeping: the tag at once, the move when it can be (made-up titles, a made-up mover)."""
import unittest

from automatic.decider.clock import OwnerClock
from automatic.decider.keeping import DAY, Keeping
from automatic.decider.service import Conflict
from automatic.decider.stays import KEEPING, NO, WATCHING, why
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
        return self.busy_with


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

    def test_without_the_mover_it_stays_where_it_is(self):
        self.change("Quiet Bay", pool=False)
        self.keeping = self.keeper(mover=False)
        with self.assertRaisesRegex(Conflict, "can't be moved out of your own folder"):
            self.stop()

    def test_before_its_move_began_only_the_tag_ends(self):
        self.keeping = self.keeper(mover=False)
        self.keep()
        self.assertEqual(self.stop(), {"folder": self.folder, "title": "Quiet Bay", "kept": False, "waits": ""})
        self.assertEqual((self.held(), self.codes(), self.keeping.view()), (set(), [], {"waiting": []}))

    def test_while_its_move_goes_on_he_is_told_to_wait(self):
        self.keep()
        self.mover.busy_with = "a library move of it is not finished"
        with self.assertRaisesRegex(Conflict, "a library move of it is not finished"):
            self.stop()
        self.assertEqual(len(self.held()), 1)

    def test_his_no_ends_with_it_and_what_he_watches_does_not(self):
        self.store.tag_put("plex://Quiet Bay", NO, "2027-01-01", "", "viewer")
        self.store.tag_put("plex://Quiet Bay", WATCHING, "2027-01-01", "2099-01-01", "magnet")
        self.stop()
        self.assertEqual(self.held(), {("plex://Quiet Bay", WATCHING, "2099-01-01", "magnet")})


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
        self.assertEqual((len(ends), len(self.keeping.view()["waiting"])), (2, 1))
        self.assertNotIn("Quiet Bay", " ".join(self.said))


if __name__ == "__main__":
    unittest.main()
