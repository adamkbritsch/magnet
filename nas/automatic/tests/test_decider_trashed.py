"""The week's yes on its way into the Trash, with real folders, the real Trash and the real remover (made-up titles)."""
import json
import os
import shutil
import unittest
from datetime import date, timedelta
from unittest import mock

from automatic.decider.clock import OwnerClock
from automatic.decider.facts import Facts, NotKnown
from automatic.decider.service import Conflict
from automatic.decider.stays import Around
from automatic.decider.trashed import IntoTheTrash
from automatic.decider.week import EARLY_S, WEEK_S, Week
from automatic.library_move import Refused
from automatic.nfo.paths import Roots
from automatic.trash import DAY, DAYS
from test_decider_choose_page import NOW, film
from test_trash import Base as TrashBase

AUTO, AUTO2, MINE = "/queue/Disk1/movies-automated", "/queue/Disk2/movies-automated", "/queue/Disk1/Movies"
BAY, TWIN, OWN = (f"{r}/Quiet Bay (2019)" for r in (AUTO, AUTO2, MINE))
HARBOUR = f"{AUTO}/Old Harbour (2019)"


class Base(TrashBase):
    def setUp(self):
        super().setUp()
        self.roots, self.now, self.stage = Roots([AUTO, AUTO2, MINE], ["/queue/Disk1/tv-automated"]), NOW, "ask"
        self.plex = [*self.roots.movies, *self.roots.tv]
        for d in self.plex:
            os.makedirs(self.disk(d), exist_ok=True)
        for f in (BAY, HARBOUR):
            self.put(f"{f}/a.mkv", "x" * 9)
            self.put(f"{f}/Subs/a.en.srt")
            self.put(f"{f}/movie.nfo")
        self.titles = {t.guid: t for t in (film("Quiet Bay"), film("Old Harbour"))}
        self.up_again()

    def up_again(self):
        """The service as it comes up."""
        self.start()
        self.door = IntoTheTrash(self.trash)
        self.week = Week(self.store, OwnerClock("", lambda: self.now), self.door, self.fresh, lambda: self.stage, self.said.append)

    def fresh(self):
        return Facts(self.now, self.titles, None), Around(self.now, date.fromtimestamp(self.now))

    def files(self, folder=BAY):
        return self.door.ask({"folder": folder})["files"]

    def send(self, folder=BAY, by="you", **kw):
        """A yes to what is there now."""
        return self.door.ask({"folder": folder, "confirm": True, "files": self.files(folder), "by": by, "why": "It is long finished.", **kw})

    def nothing_moved(self):
        self.assertEqual((self.mover.asked, self.items()), ([], []))

    def refused(self, got, words):
        self.assertEqual(got["state"], "refused")
        self.assertRegex("; ".join(got["why"]), words)
        self.assertNotRegex("; ".join(got["why"]), "/")
        self.nothing_moved()

    # -- with the week
    def listed(self, *names, waits=""):
        self.week.put([{"guid": t.guid, "folder": t.folder, "title": t.title, "units": 1, "why": "It is long finished.", "codes": []}
                       for t in (self.titles["plex://" + n] for n in names or ["Quiet Bay"])], waits)

    def row(self, name="Quiet Bay"):
        return next(r for r in reversed(self.week.rows()) if r["title"] == name)

    def said_of(self, name="Quiet Bay"):
        return self.row(name)["state"], self.row(name)["said"]

    def agree(self, name="Quiet Bay"):
        return self.week.yes(self.row(name)["id"], self.row(name)["files"])

    def lies_in(self, name, folder, **kw):
        t = self.titles["plex://" + name]
        self.titles[t.guid] = t.__class__(**{**t.__dict__, "folder": folder, **kw})

    def minute(self, seconds=60):
        self.runs(seconds)
        self.mover.ends()
        self.trash.tick()
        self.week.tick()


class APlan(Base):
    def changed(self, relay):
        return int(os.stat(self.disk(relay)).st_mtime)

    def test_exactly_the_files_that_would_go(self):
        self.put(f"{BAY}/@eaDir/a.jpg")
        self.put(f"{BAY}/.DS_Store")
        self.assertEqual(self.door.ask({"folder": BAY}), {"folder": BAY, "title": "Quiet Bay (2019)", "state": "plan", "why": [], "files": [
            {"path": f"{BAY}/Subs/a.en.srt", "size": 1, "mtime": self.changed(f"{BAY}/Subs/a.en.srt")},
            {"path": f"{BAY}/a.mkv", "size": 9, "mtime": self.changed(f"{BAY}/a.mkv")}]})
        self.nothing_moved()

    def test_the_files_of_every_folder_it_has(self):
        self.put(f"{TWIN}/b.mkv", "xx")
        self.put(f"{OWN}/c.mkv", "xxx")
        self.assertEqual([f["path"] for f in self.files(TWIN)], [f"{TWIN}/b.mkv", f"{BAY}/Subs/a.en.srt", f"{BAY}/a.mkv", f"{OWN}/c.mkv"], "its own first")
        self.nothing_moved()
        self.send(title="Quiet Bay (2019)")
        self.assertEqual({i["from"] for i in self.items()}, {BAY, TWIN, OWN}, "and these are the folders that go")

    def test_why_there_is_none(self):
        self.refused(self.door.ask({"folder": f"{AUTO}/Third Show"}), "there is no such folder")
        self.refused(self.door.ask({"folder": "/queue/Disk1/Other/Third Show"}), "only a title's own folder")
        os.symlink("a.mkv", self.disk(f"{BAY}/b.mkv"))
        self.refused(self.door.ask({"folder": BAY}), "b.mkv is a link")
        self.plex = OSError("no answer")
        self.refused(self.door.ask({"folder": HARBOUR}), "Plex does not say")

    def test_a_folder_that_cannot_be_read_now(self):
        with mock.patch.object(self.trash, "question", side_effect=FileNotFoundError(2, "No such file", self.disk(BAY))):
            self.refused(self.door.ask({"folder": BAY}), "^its folder can't be read now$")

    def test_no_path_of_the_disk(self):
        """In what is refused, and in what became of a move."""
        self.put(f"{BAY}/Subs/more/b.srt")
        os.symlink("b.srt", self.disk(f"{BAY}/Subs/more/c.srt"))
        self.refused(self.door.ask({"folder": BAY}), "^c.srt is a link or no plain file$")
        os.remove(self.disk(f"{BAY}/Subs/more/c.srt"))
        files = self.files()
        with mock.patch.object(self.trash, "put_in", side_effect=FileNotFoundError(2, "No such file", self.disk(BAY))):
            self.refused(self.door.ask({"folder": BAY, "confirm": True, "files": files, "by": "you"}), "^its folder can't be read now$")
        self.send()
        self.mover.ends("failed", f"OSError: [Errno 13] Permission denied: '{self.disk(BAY)}/a.mkv'")
        self.trash.tick()
        self.assertEqual(self.door.rows()[0]["why"], ["OSError: [Errno 13] Permission denied: a.mkv"])

    def test_one_with_nothing_but_its_nfo(self):
        self.put(f"{AUTO}/Third Show/movie.nfo")
        self.refused(self.door.ask({"folder": f"{AUTO}/Third Show"}), "^there is nothing in it$")

    def test_a_volume_that_is_away_could_hold_another_folder_of_it(self):
        files = self.files()
        os.rename(self.disk(AUTO2), self.disk(AUTO2) + ".away")
        self.refused(self.door.ask({"folder": BAY}), "a volume is not there now")
        for by in ("you", "week"):
            self.refused(self.door.ask({"folder": BAY, "confirm": True, "files": files, "by": by}), "a volume is not there now")

    def test_what_the_owner_must_know_first(self):
        self.put(f"{BAY}/Quiet Bay (2019) [2160p] HDR10 DV upscaled.mkv")
        self.assertRegex("; ".join(self.door.ask({"folder": BAY})["why"]), "upscale")
        self.refused(self.send(by="week"), "^it needs your yes: ")
        self.assertEqual(self.send()["state"], "waiting")


class AYes(Base):
    def test_it_goes_into_the_trash_with_who_and_why(self):
        got = self.send()
        self.assertEqual((got["state"], got["why"], got["folder"]), ("waiting", [], BAY))
        item = self.item()
        self.assertEqual((item["state"], item["from"], item["by"], item["reason"], item["why"]), ("moving", BAY, "you", "It is long finished.", ""))
        self.minute()
        self.assertFalse(self.there(BAY))
        self.assertEqual([(e["title"], e["by"], e["why"]) for e in self.trash.departed()["titles"]], [("Quiet Bay", "you", "It is long finished.")])

    def test_the_trash_looks_right_after_a_yes(self):
        self.trash._wake.clear()
        self.send()
        self.assertTrue(self.trash._wake.is_set())

    def test_what_the_trash_refuses_at_the_last_moment(self):
        with mock.patch.object(self.mover, "enqueue", side_effect=Refused("not this one")):
            self.refused(self.send(), "^not this one$")

    def test_another_file_than_the_line_showed(self):
        for change in (lambda: self.put(f"{BAY}/b.mkv"), lambda: self.put(f"{BAY}/a.mkv", "x" * 8), lambda: os.remove(self.disk(f"{BAY}/Subs/a.en.srt")),
                       lambda: self.put(f"{TWIN}/a.mkv", "x" * 9)):
            files = self.files()
            change()
            self.refused(self.door.ask({"folder": BAY, "confirm": True, "files": files, "by": "you"}), "its files are other ones now")

    def test_the_nfo_is_written_to_until_the_end(self):
        files = self.files()
        self.put(f"{BAY}/movie.nfo", "a new line")
        self.assertEqual(self.door.ask({"folder": BAY, "confirm": True, "files": files, "by": "you"})["state"], "waiting")

    def test_a_file_that_comes_between_the_look_and_the_move(self):
        put_in = self.trash.put_in

        def late(*a, **k):
            self.put(f"{BAY}/b.mkv")
            return put_in(*a, **k)
        with mock.patch.object(self.trash, "put_in", late):
            self.refused(self.send(), "its files are other ones now")

    def test_two_folders_never_without_the_owners_yes(self):
        self.put(f"{TWIN}/a.mkv")
        self.refused(self.send(by="week"), "more than one folder")
        self.refused(self.door.ask({"folder": BAY, "confirm": True, "files": self.files()}), "more than one folder")
        self.assertEqual(self.send()["state"], "waiting")

    def test_the_owners_own_folder_only_when_their_yes_names_the_title(self):
        self.put(f"{OWN}/a.mkv")
        self.refused(self.send(OWN), "your own folder")
        self.refused(self.send(OWN, title="Old Harbour (2019)"), "your own folder")
        self.refused(self.send(OWN, by="week", title="Quiet Bay (2019)"), "your own folder")
        self.refused(self.send(BAY), "your own folder")
        self.assertEqual(self.send(OWN, title="Quiet Bay (2019)")["state"], "waiting")

    def test_a_second_yes_to_the_same(self):
        files = self.files()
        self.send()
        got = self.door.ask({"folder": BAY, "confirm": True, "files": files, "by": "you"})
        self.assertEqual((got["state"], got["why"], len(self.items())), ("refused", ["it is on its way already"], 1))

    def test_it_can_be_stopped_until_it_begins(self):
        self.send()
        self.assertEqual(self.door.ask({"folder": BAY, "stop": True})["state"], "cancelled")
        self.assertEqual((self.items(), self.door.rows(), self.there(BAY)), ([], [], True))
        self.send()
        self.mover.jobs[2]["state"] = "running"
        with self.assertRaisesRegex(ValueError, "can't be stopped") as e:
            self.door.ask({"folder": BAY, "stop": True})
        self.assertIn("Put Back", str(e.exception))
        self.assertEqual(self.item()["state"], "moving")

    def test_whether_it_is_still_what_the_yes_was_to(self):
        still = lambda: self.door.ask({"folder": BAY, "again": True})["why"]
        self.put(f"{BAY}/movie.nfo", "one line")
        self.send()
        self.put(f"{BAY}/movie.nfo", "a new line")
        self.assertEqual(still(), [])
        with mock.patch.object(self.trash, "_list", side_effect=OSError("no answer")):
            self.assertEqual(still(), [], "nobody knows, and the mover looks once more")
        self.put(f"{TWIN}/a.mkv")
        self.assertEqual(still(), ["its files are other ones now"], "one more folder of it")
        shutil.rmtree(self.disk(TWIN))
        for change in (lambda: self.put(f"{BAY}/b.mkv"), lambda: os.rename(self.disk(BAY), self.disk(BAY) + ".x")):
            self.assertEqual(still(), [])
            change()
            self.assertEqual(still(), ["its files are other ones now"])
            if self.there(BAY):
                os.remove(self.disk(f"{BAY}/b.mkv"))


class Rows(Base):
    def rows(self):
        return [(r["folder"], r["state"], r["why"]) for r in self.door.rows()]

    def test_from_the_yes_to_the_end(self):
        self.assertEqual(self.rows(), [])
        self.send()
        self.assertEqual((self.rows(), self.door.rows()[0]["at"]), ([(BAY, "waiting", [])], self.now))
        self.mover.jobs[1]["state"] = "running"
        self.assertEqual(self.rows(), [(BAY, "running", [])])
        self.mover.jobs[1]["state"] = "queued"
        self.assertEqual(self.rows(), [(BAY, "waiting", [])], "somebody watches again")
        self.minute()
        self.assertEqual(self.rows(), [(BAY, "offloaded", [])])
        self.ask(self.item()["folder"], "back")
        self.assertEqual(self.rows(), [(BAY, "offloaded", [])], "it had left")
        self.minute()
        self.assertEqual(self.rows(), [])

    def test_one_that_did_not_go(self):
        self.send()
        self.mover.ends("refused", "its files changed on the way")
        self.trash.tick()
        self.assertEqual(self.rows(), [(BAY, "refused", ["its files changed on the way"])])

    def test_two_folders_are_one_yes(self):
        self.put(f"{TWIN}/a.mkv")
        self.send()
        self.assertEqual(self.rows(), [(BAY, "waiting", []), (TWIN, "waiting", [])])
        self.mover.jobs[2]["state"] = "running"
        self.minute()
        self.assertEqual([i["state"] for i in self.items()], ["in", "moving"])
        self.assertEqual(self.rows(), [(BAY, "running", []), (TWIN, "running", [])])
        self.mover.jobs[2].update(state="refused", error="there is no room")
        self.minute()
        words = "what was in movies-automated on Disk1 is in the Trash until 13 April 2027; what is in movies-automated on Disk2 stayed: there is no room"
        self.assertEqual(self.rows(), [(BAY, "refused", [words]), (TWIN, "refused", [words])])

    def test_items_from_before(self):
        self.send()
        self.send(HARBOUR)
        self.mover.jobs[1]["state"] = "running"
        self.minute()
        for i in self.trash._items:
            for k in ("by", "reason", "with", "name", "year"):
                del i[k]
        self.trash._save()
        self.store.put("trash.departed", None)
        self.up_again()
        self.assertEqual(self.rows(), [(BAY, "running", []), (HARBOUR, "offloaded", [])])
        self.assertEqual([(i["by"], i["reason"]) for i in self.items()], [("you", "")] * 2)
        self.mover.jobs[1]["state"] = "queued"
        self.minute()
        self.assertEqual([(e["title"], e["by"], e["why"]) for e in self.trash.departed()["titles"]], [("Quiet Bay", "you", ""), ("Old Harbour", "you", "")])


class WithTheWeek(Base):
    def test_the_owners_yes_and_what_becomes_of_it(self):
        self.listed()
        self.assertEqual(self.agree()["state"], "agreed")
        self.minute()
        self.assertEqual((self.said_of(), self.item()["state"], self.item()["by"]), (("gone", ""), "in", "you"))
        self.runs(DAYS * DAY)
        self.minute()
        self.assertEqual((self.items(), self.row()["state"]), ([], "gone"))

    def test_by_itself(self):
        self.stage = "auto"
        self.listed()
        self.minute(WEEK_S - 60)
        self.nothing_moved()
        self.minute(120)
        self.assertEqual((self.row()["state"], self.item()["by"], self.item()["reason"]), ("agreed", "week", "It is long finished."))

    def test_put_back_is_not_sent_again(self):
        self.stage = "auto"
        self.listed()
        self.minute(WEEK_S + 60)
        self.minute()
        self.ask(self.item()["folder"], "back")
        self.minute()
        self.assertTrue(self.there(BAY))
        for _ in range(4):
            self.minute(WEEK_S)
        self.assertEqual((self.items(), self.row()["state"], len(self.mover.asked)), ([], "gone", 2), "one way there and one way back")

    def test_put_back_before_the_week_looked(self):
        self.listed()
        self.agree()
        self.mover.ends()
        self.trash.tick()
        self.ask(self.item()["folder"], "back")
        self.mover.ends()
        self.trash.tick()
        self.up_again()
        self.stage = "auto"
        for _ in range(4):
            self.minute(WEEK_S)
        self.assertEqual((self.items(), self.said_of(), len(self.mover.asked)), ([], ("off", "it isn't in the Trash any more"), 2))

    def test_a_restart_between_the_saved_yes_and_the_trash(self):
        self.listed()
        with mock.patch.object(self.trash, "put_in", side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
            self.agree()
        self.assertEqual((self.row()["state"], self.items()), ("agreed", []))
        self.up_again()
        self.week.tick()
        self.week.tick()
        self.assertEqual((self.row()["state"], self.item()["by"], len(self.mover.asked)), ("agreed", "you", 1))

    def test_a_restart_between_the_trash_and_the_weeks_next_word(self):
        self.listed()
        put_in = self.trash.put_in

        def stops(*a, **k):
            put_in(*a, **k)
            raise KeyboardInterrupt
        with mock.patch.object(self.trash, "put_in", stops), self.assertRaises(KeyboardInterrupt):
            self.agree()
        self.assertEqual(self.row()["state"], "agreed")
        self.up_again()
        self.week.tick()
        self.assertEqual((self.row()["state"], len(self.items()), len(self.mover.asked)), ("agreed", 1, 1))
        self.mover.jobs[1]["state"] = "running"
        with self.assertRaisesRegex(Conflict, "can't be stopped"):
            self.week.off(self.row()["id"])

    def test_a_restart_before_the_owners_yes_ended_what_kept_it(self):
        """The Trash has it, and the tag still speaks: the owner's yes was to that."""
        self.asked()
        with mock.patch.object(self.week, "_free", side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
            self.agree()
        self.assertEqual((self.kept_by(), len(self.items())), (["keep"], 1))
        self.up_again()
        self.week.tick()
        self.assertEqual((self.row()["state"], self.kept_by(), len(self.items())), ("agreed", [], 1))

    def test_what_changed_since_the_list(self):
        for change in (lambda: self.put(f"{BAY}/b.mkv"), lambda: self.put(f"{BAY}/a.mkv", "x" * 8), lambda: os.remove(self.disk(f"{BAY}/b.mkv"))):
            self.listed()
            change()
            with self.assertRaisesRegex(Conflict, "its files changed"):
                self.agree()
            self.nothing_moved()
            self.assertEqual(self.row()["files"], self.files(), "now it shows these")
        self.assertEqual(self.agree()["state"], "agreed")

    def test_one_that_did_not_go_ends_its_line_once(self):
        self.stage = "auto"
        self.listed()
        self.minute(WEEK_S + 60)
        self.mover.ends("refused", "a file is open")
        self.minute()
        for _ in range(4):
            self.minute(WEEK_S)
        self.assertEqual((self.said_of(), len(self.mover.asked), self.there(BAY)), (("refused", "a file is open"), 1, True))

    def test_a_second_folder_at_the_due_time(self):
        self.stage = "auto"
        self.listed()
        self.put(f"{TWIN}/a.mkv")
        self.minute(WEEK_S + 60)
        self.nothing_moved()
        self.assertEqual((self.row()["state"], len(self.row()["files"])), ("listed", 3), "the line shows both")
        self.minute(WEEK_S + 60)
        self.nothing_moved()
        self.assertEqual(self.said_of(), ("off", "nobody answered in time"))

    def test_with_the_owners_yes_both_folders_go(self):
        self.put(f"{TWIN}/a.mkv")
        self.listed()
        self.agree()
        self.minute()
        self.assertEqual(([i["from"] for i in self.items()], self.row()["state"], len(self.trash.departed()["titles"])), ([BAY, TWIN], "gone", 1))

    def asked(self):
        """The AI asks about one that the owner keeps."""
        self.store.tag_put("plex://Quiet Bay", "keep", "2026-01-01", "", "viewer")
        self.kept_by = lambda: [t["reason"] for t in self.store.tags() if not t["ended"]]
        t = self.titles["plex://Quiet Bay"]
        self.week.ask({"guid": t.guid, "folder": t.folder, "title": t.title, "units": 1, "why": "It is long finished.", "codes": []})

    def test_a_yes_that_is_refused_ends_nothing_that_kept_it(self):
        self.asked()
        os.rename(self.disk(AUTO2), self.disk(AUTO2) + ".away")
        with self.assertRaisesRegex(Conflict, "a volume is not there now"):
            self.agree()
        self.assertEqual((self.items(), self.kept_by()), ([], ["keep"]))
        os.rename(self.disk(AUTO2) + ".away", self.disk(AUTO2))
        self.week.ask({**{k: self.row()[k] for k in ("guid", "folder", "title", "why", "codes")}, "units": 1})
        self.put(f"{BAY}/b.mkv", "xx")
        with self.assertRaisesRegex(Conflict, "its files changed"):
            self.agree()
        self.assertEqual((self.items(), self.kept_by()), ([], ["keep"]))
        with mock.patch.object(self.trash, "put_in", side_effect=Refused("somebody watches it")), self.assertRaisesRegex(Conflict, "somebody watches it"):
            self.agree()
        self.assertEqual((self.items(), self.kept_by()), ([], ["keep"]))

    def test_a_yes_that_goes_through_ends_what_kept_it(self):
        self.store.tag_put("plex://Quiet Bay", "moved", "2026-01-01", "2099-01-01", "viewer")
        self.lies_in("Quiet Bay", BAY, tags=(("moved", "2099-01-01"),))
        self.asked()
        self.assertEqual((self.agree()["state"], self.kept_by()), ("agreed", []))

    def test_what_the_owner_does_while_plex_is_read_holds(self):
        """At the due time: the list has its facts already when the owner moves the title to Visiting themselves, or plays it."""
        self.stage = "auto"
        for does, said in ((lambda: self.store.tag_put("plex://Quiet Bay", "moved", "2026-01-01", "2099-01-01", "viewer"), "it stays now"),
                           (lambda: self.store.play_add(self.now, guid="plex://Quiet Bay"), "it was played")):
            with self.subTest(said):
                self.setUp()
                self.stage = "auto"
                self.listed()
                self.runs(WEEK_S + 60)
                fresh, self.week.fresh = self.fresh, lambda: (fresh(), does())[0]
                self.week.tick()
                self.assertEqual((self.items(), self.said_of()), ([], ("off", said)))

    def test_what_is_in_the_trash_still_fills_its_volume(self):
        self.assertEqual(self.week.holds(), {})
        self.listed()
        self.agree()
        self.assertEqual((self.week.holds(), self.week.leaving()), ({}, {"plex://Quiet Bay"}), "counted once")
        self.yes(HARBOUR)                               # the owner's own Move to Trash has no line
        harbour = lambda: next(i for i in self.items() if i["from"] == HARBOUR)
        self.assertEqual(self.week.holds(), {"/queue/Disk1": harbour()["bytes"]})
        self.mover.ends()
        self.trash.tick()
        both = sum(i["bytes"] for i in self.items())
        self.assertEqual(self.week.holds(), {"/queue/Disk1": both}, "the list hasn't looked yet, and Plex doesn't have it any more")
        self.minute()
        self.assertEqual((self.week.holds(), self.week.leaving()), ({"/queue/Disk1": both}, set()))
        self.ask(harbour()["folder"], "back")
        self.assertLess(self.week.holds()["/queue/Disk1"], both, "one on its way home stays")
        self.runs(DAYS * DAY)
        self.minute()
        self.assertEqual(self.week.holds(), {})

    def test_in_the_owners_own_folder_at_the_due_time(self):
        self.stage = "auto"
        self.listed("Quiet Bay", "Old Harbour")
        os.rename(self.disk(BAY), self.disk(OWN))
        self.lies_in("Quiet Bay", OWN, pool=False)
        os.rename(self.disk(HARBOUR), self.disk(HARBOUR.replace(AUTO, MINE)))       # and of this one Plex doesn't know yet
        self.minute(WEEK_S + 60)
        self.nothing_moved()
        self.assertEqual([self.row(n)["state"] for n in ("Quiet Bay", "Old Harbour")], ["off", "refused"])

    def test_a_line_whose_title_was_moved_meanwhile(self):
        self.listed("Quiet Bay", "Old Harbour")
        os.rename(self.disk(BAY), self.disk(TWIN))
        with self.assertRaisesRegex(Conflict, "no such folder"):
            self.agree()                                # Plex doesn't know its new folder yet
        os.rename(self.disk(HARBOUR), self.disk(HARBOUR.replace(AUTO, AUTO2)))
        self.lies_in("Old Harbour", HARBOUR.replace(AUTO, AUTO2))
        with self.assertRaisesRegex(Conflict, "it moved, so look at its files again"):
            self.agree("Old Harbour")
        self.nothing_moved()
        self.assertEqual(self.agree("Old Harbour")["folder"], HARBOUR.replace(AUTO, AUTO2), "the owner's yes to what it shows now")

    def test_the_owners_own_move_to_trash_while_the_line_waits(self):
        self.stage = "auto"
        self.listed()
        self.yes(BAY)
        self.runs(WEEK_S + 60)
        self.week.tick()
        self.assertEqual((self.said_of(), len(self.items())), (("refused", "it is on its way already"), 1))

    def test_from_auto_to_off_while_lines_wait(self):
        self.stage = "auto"
        self.listed("Quiet Bay", "Old Harbour", waits="A")
        self.agree("Old Harbour")
        self.stage = "off"
        self.minute(EARLY_S + 60)
        self.assertEqual((self.said_of(), self.row("Old Harbour")["state"]), (("off", "the AI was turned off"), "gone"))
        self.stage = "auto"
        self.minute(WEEK_S)
        self.assertEqual(([i["from"] for i in self.items()], self.there(BAY)), ([HARBOUR], True))

    def test_the_owners_own_line_with_the_ai_off(self):
        self.stage = "off"
        self.week.add(BAY)
        self.minute()
        self.nothing_moved()
        self.assertEqual(self.agree()["state"], "agreed")
        self.minute()
        self.assertEqual((self.row()["state"], self.item()["by"], self.item()["reason"]), ("gone", "you", ""))


class Room(Base):
    """Each title that leaves makes room once: in the list's own count, or as a part of the Trash."""

    def held(self):
        return self.week.holds()

    def test_one_that_has_left_its_folder_before_its_move_is_over(self):
        self.listed()
        self.agree()
        self.assertEqual(self.held(), {}, "Plex has it, and the list counts it")
        os.makedirs(self.disk("/queue/Disk1/magnet-trash"))
        os.rename(self.disk(BAY), self.disk("/queue/Disk1/magnet-trash/Quiet Bay (2019) #1"))
        self.assertEqual(self.held(), {"/queue/Disk1": 11}, "Plex may not have it any more")

    def test_one_the_owner_sends_while_a_question_about_it_waits(self):
        t = self.titles["plex://Quiet Bay"]
        self.week.ask({"guid": t.guid, "folder": t.folder, "title": t.title, "units": 1, "why": "x", "codes": []})
        self.yes(BAY)
        self.assertEqual((self.row()["state"], self.week.leaving(), self.held()), ("asked", set(), {"/queue/Disk1": 11}))

    def test_one_in_two_folders(self):
        """Plex's list has no folder for it then, so its size is counted nowhere else."""
        self.listed()
        self.put(f"{TWIN}/a.mkv", "xxx")
        with self.assertRaises(Conflict):
            self.agree()
        self.agree()
        self.assertEqual(self.held(), {"/queue/Disk1": 11, "/queue/Disk2": 3})

    def test_only_what_leaves_by_itself(self):
        self.put(f"{TWIN}/a.mkv", "xxx")
        self.send()
        self.mover.jobs[2].update(state="refused", error="a file is open")
        self.minute()
        self.assertEqual(([i["state"] for i in self.items()], self.held()), (["in", "not moved"], {"/queue/Disk1": 11}), "that one is not in the Trash")
        item = self.trash._items[0]
        item["state"] = "deleting"
        self.assertEqual(self.held(), {"/queue/Disk1": 11})
        self.trash._stop(item, "a.mkv is not as it was")
        self.assertEqual(self.held(), {}, "nobody knows when that one goes")

    def test_a_disk_that_gives_no_answer(self):
        self.listed()
        self.agree()
        with mock.patch("os.lstat", side_effect=OSError(5, "Input/output error")):
            self.assertEqual(self.held(), {"/queue/Disk1": 11}, "rather one title too few on the list")


class AnotherFile(Base):
    """A file of the same size is not the same file."""

    def swap(self, relay=f"{BAY}/a.mkv"):
        st = os.stat(self.disk(relay))
        self.put(relay, "y" * st.st_size)
        os.utime(self.disk(relay), (st.st_atime, st.st_mtime + 5))

    def test_between_the_list_and_the_owners_yes(self):
        self.listed()
        self.swap()
        with self.assertRaisesRegex(Conflict, "its files changed"):
            self.agree()
        self.nothing_moved()
        self.assertEqual(self.agree()["state"], "agreed", "now the owner has seen it")

    def test_between_the_list_and_the_week(self):
        self.stage = "auto"
        self.listed()
        self.swap()
        self.minute(WEEK_S + 60)
        self.nothing_moved()
        self.assertEqual(self.said_of()[0], "listed")

    def test_while_the_yes_waits(self):
        self.listed()
        self.agree()
        self.swap()
        self.week.tick()
        self.assertEqual((self.said_of(), self.items()), (("off", "its files are other ones now"), []))

    def test_the_owners_nfo_may_change_all_the_while(self):
        self.listed()
        self.swap(f"{BAY}/movie.nfo")
        self.assertEqual(self.agree()["state"], "agreed")

    def test_a_line_or_an_app_that_does_not_know_the_time(self):
        self.listed()
        plain = [{"path": f["path"], "size": f["size"]} for f in self.row()["files"]]
        for wrong in ([1], [{**plain[0], "size": 5}, *plain[1:]], plain[1:], [{**f, "mtime": 5} for f in plain]):
            with self.assertRaisesRegex(Conflict, "other files than the list has"):
                self.week.yes(self.row()["id"], wrong)
        self.store.decider_week_set(self.row()["id"], files=json.dumps(plain))
        self.assertEqual(self.week.yes(self.row()["id"], plain)["state"], "agreed")


class Halves(Base):
    """Two folders, of which one didn't go."""

    def half(self):
        self.put(f"{TWIN}/a.mkv", "xxx")
        self.listed()
        self.agree()
        self.mover.jobs[2].update(state="refused", error=f"'{self.disk(TWIN)}/a.mkv' is open")
        self.minute()

    def test_the_line_and_the_trash_say_which(self):
        self.half()
        words = ("what was in movies-automated on Disk1 is in the Trash until 13 April 2027; what is in movies-automated on Disk2 stayed: a.mkv is open")
        self.assertEqual(self.said_of(), ("refused", words))
        self.assertEqual([(i["from"], i["state"], i["why"]) for i in self.trash.view()["items"]], [(BAY, "in", words), (TWIN, "not moved", words)])
        self.assertTrue(self.there(TWIN))

    def test_as_long_as_the_one_is_in_the_trash(self):
        self.half()
        self.minute(20 * DAY)
        self.assertEqual([i["state"] for i in self.trash.view()["items"]], ["in", "not moved"])
        self.minute(11 * DAY)
        self.minute()
        self.assertEqual((self.items(), self.there(TWIN)), ([], True))
        self.assertEqual([e["message"] for e in self.store.events() if e["kind"] == "trash"][0], "Quiet Bay, movies-automated on Disk1: deleted for good")

    def test_the_one_on_its_way_home(self):
        self.half()
        self.ask(self.items()[0]["folder"], "back")
        self.assertRegex(self.trash.view()["items"][0]["why"], "^what was in movies-automated on Disk1 is on its way back; ")

    def test_both_went_or_none(self):
        self.put(f"{TWIN}/a.mkv", "xxx")
        self.send()
        self.minute()
        self.assertEqual([i["why"] for i in self.trash.view()["items"]], ["", ""])
        self.send(HARBOUR)
        self.mover.ends("refused", "a file is open")
        self.trash.tick()
        self.assertEqual(self.trash.view()["items"][-1]["why"], "a file is open")


class ComesHome(Base):
    """Put Back is a no: the title stays as long as after one, whoever had sent it to the Trash."""

    def tags(self):
        return [(t["guid"], t["reason"], t["until"], t["by"]) for t in self.store.tags() if not t["ended"]]

    def as_after_a_no(self, name="Quiet Bay"):
        self.assertEqual(self.tags(), [("plex://" + name, "no", (date.fromtimestamp(self.now) + timedelta(days=56)).isoformat(), "viewer")])

    def home(self):
        self.ask(self.item()["folder"], "back")
        self.mover.ends()
        self.trash.tick()
        self.assertEqual(self.items(), [])

    def by_itself(self):
        self.stage = "auto"
        self.listed()
        self.minute(WEEK_S + 60)
        self.minute()
        self.assertEqual(self.row()["state"], "gone")

    def test_one_the_week_had_sent(self):
        self.by_itself()
        self.home()
        self.assertEqual(self.tags(), [])
        self.titles.clear()                             # Plex doesn't show it yet, and needn't
        self.week.tick()
        self.as_after_a_no()
        self.week.tick()
        self.assertEqual(self.trash.came_home(), [])

    def test_a_restart_in_between(self):
        self.by_itself()
        self.home()
        self.up_again()
        self.week.tick()
        self.as_after_a_no()

    def test_a_restart_before_the_trash_wrote_that_it_is_home(self):
        self.by_itself()
        self.ask(self.item()["folder"], "back")
        self.mover.ends()
        with mock.patch.object(self.trash, "_drop", side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
            self.trash.tick()
        self.up_again()
        self.trash.tick()
        self.week.tick()
        self.as_after_a_no()

    def test_one_the_owner_had_sent_themselves(self):
        self.yes(HARBOUR)
        self.mover.ends()
        self.trash.tick()
        self.home()
        self.week.tick()
        self.as_after_a_no("Old Harbour")

    def test_plex_may_not_show_it_yet(self):
        self.yes(HARBOUR)
        self.mover.ends()
        self.trash.tick()
        self.home()
        harbour, looks, fresh = self.titles.pop("plex://Old Harbour"), [], self.fresh
        self.week.fresh = lambda: looks.append(self.now) or fresh()
        for _ in range(5):
            self.minute()
        self.assertEqual((len(looks), self.tags()), (1, []), "it isn't asked every minute")
        self.titles[harbour.guid] = harbour
        with self.subTest("the AI picks it before the next look"):
            self.assertEqual(self.week.put([{"guid": harbour.guid, "folder": HARBOUR, "title": "Old Harbour", "units": 1, "why": "x", "codes": []}]), [])
            self.assertEqual((self.week.rows(), self.trash.came_home()), ([], []))
            self.as_after_a_no("Old Harbour")
        self.store.tag_end(harbour.guid, "no", self.now)
        self.trash._home(HARBOUR)
        with self.subTest("the AI asks about it"):
            self.week.ask({"guid": harbour.guid, "folder": HARBOUR, "title": "Old Harbour", "units": 1, "why": "x", "codes": []})
            self.assertEqual(self.week.rows(), [])
            self.as_after_a_no("Old Harbour")
        self.store.tag_end(harbour.guid, "no", self.now)
        self.trash._home(HARBOUR)
        self.minute(DAY)
        self.as_after_a_no("Old Harbour")

    def test_plex_gives_no_answer(self):
        self.yes(HARBOUR)
        self.mover.ends()
        self.trash.tick()
        self.home()
        self.stage = "auto"
        self.listed()
        self.runs(WEEK_S + 60)
        fresh, self.week.fresh = self.fresh, mock.Mock(side_effect=NotKnown("Plex gave no answer"))
        self.minute()
        self.minute()
        self.assertEqual(self.week.fresh.call_count, 2, "once a minute, also for the line that is due")
        self.assertEqual((self.tags(), [m for m in self.said if m.startswith("decider")]), ([], ["decider: the week's list waits: Plex gave no answer"]))
        self.week.fresh = fresh
        self.minute()
        self.as_after_a_no("Old Harbour")

    def test_a_no_for_good_stays_one(self):
        self.by_itself()
        self.store.tag_put("plex://Quiet Bay", "no", "2027-01-01", "", "viewer")
        self.home()
        self.week.tick()
        self.assertEqual(self.tags(), [("plex://Quiet Bay", "no", "", "viewer")])

    def test_one_that_the_owner_stops_on_its_way(self):
        """Move to Trash, and the owner changes their mind before it begins."""
        self.put(f"{TWIN}/a.mkv")
        self.yes(BAY)
        self.assertEqual(self.ask(TWIN, "stop")[0], 200)
        self.week.tick()
        self.as_after_a_no()

    def test_what_does_not_come_home_gets_none(self):
        self.by_itself()
        self.ask(self.item()["folder"], "back")
        self.mover.ends("refused", "a file is open")
        self.minute()
        self.assertEqual((self.item()["state"], self.tags(), self.trash.came_home()), ("stopped", [], []))


if __name__ == "__main__":
    unittest.main()
