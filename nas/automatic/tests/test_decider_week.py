"""The week's list: what may leave, the owner's yes and no, and what happens by itself (made-up titles)."""
import os
import re
import shutil
import tempfile
import unittest
from datetime import date
from unittest import mock

from automatic.decider.clock import OwnerClock
from automatic.decider.facts import Facts, NotKnown, Unit
from automatic.decider.service import Conflict
from automatic.decider.stays import Around, why
from automatic.decider.week import DAY, EARLY_S, WEEK_S, OnlyPlans, Week
from automatic.nfo.doc import Link
from automatic.nfo.types import Check
from automatic.store import Store
from test_decider_choose_page import NOW, film

GB = 10 ** 9


class Offload:
    """The offload's own door: a plan, a yes to exactly its files, and its rows."""

    def __init__(self, test):
        self.test, self.files, self.asked, self.jobs, self.no = test, {}, [], {}, {}

    def ask(self, body):
        folder = body["folder"]
        files = self.files.get(folder, [{"path": folder + "/a.mkv", "size": 30 * GB}])
        plan = {"folder": folder, "title": folder.rsplit("/", 1)[-1], "files": files, "state": "plan", "why": []}
        if folder in self.no:
            return {**plan, "state": "refused", "why": [self.no[folder]]}
        if body.get("stop"):
            if self.jobs.get(folder, {}).get("state") != "waiting":
                raise ValueError("it has begun, so it can't be taken back")
            self.jobs[folder]["state"] = "cancelled"
            return self.jobs[folder]
        if not body.get("confirm"):
            return plan
        self.asked.append(body)
        if body["files"] != files:
            return {**plan, "state": "refused", "why": ["the files are other ones now"]}
        if self.jobs.get(folder, {}).get("state") not in ("waiting", "checking", "running"):
            self.jobs[folder] = {**plan, "state": "waiting", "note": "", "at": self.test.now}
        return self.jobs[folder]

    def rows(self):
        return list(self.jobs.values())

    def came_home(self):
        return []


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)
        self.store = Store(os.path.join(self.tmp, "s.db"))
        self.addCleanup(self.store.close)
        self.now, self.stage, self.said, self.looks = NOW, "ask", [], 0
        self.titles = {t.guid: t for t in (film("Quiet Bay"), film("Old Harbour"), film("Example Film"))}
        self.offload, self.around = Offload(self), {}
        self.week = self.make()

    def make(self):
        return Week(self.store, OwnerClock("", lambda: self.now), self.offload, self.fresh, lambda: self.stage, self.said.append)

    def runs(self, seconds):
        """So long the service runs, with a look every minute."""
        self.now += seconds
        for key in ("trash.ticked", "decider.week_ticked"):
            self.store.put(key, {"at": self.now, "set": True})

    def fresh(self):
        self.looks += 1
        if self.titles is None:
            raise NotKnown("Plex gave no answer")
        tags = {}
        for t in self.store.tags():
            if not t["ended"]:
                tags.setdefault(t["guid"], []).append((t["reason"], t["until"]))
        titles = {g: t.__class__(**{**t.__dict__, "tags": tuple(tags.get(g, t.tags))}) for g, t in self.titles.items()}
        return Facts(self.now, titles, None), Around(self.now, date.fromtimestamp(self.now), **self.around)

    def pick(self, name, **kw):
        t = self.titles["plex://" + name]
        return {"guid": t.guid, "folder": t.folder, "title": t.title, "units": len(t.units), "why": "It is long finished.", "codes": [], **kw}

    def put(self, *names, waits="", **kw):
        self.week.put([self.pick(n, **kw) for n in names], waits)

    def row(self, name="Quiet Bay"):
        return next(r for r in reversed(self.week.rows()) if r["title"] == name)

    def states(self):
        return {r["title"]: r["state"] for r in self.week.rows()}

    def change(self, name, **kw):
        guid = "plex://" + name
        self.titles[guid] = self.titles[guid].__class__(**{**self.titles[guid].__dict__, **kw})

    def sized(self, name, gb):
        folder = self.titles["plex://" + name].folder
        self.offload.files[folder] = [{"path": folder + "/a.mkv", "size": gb * GB}]

    def unheard(self):
        """A restart came between the saved yes and the offload."""
        self.offload.jobs = {}
        for r in self.store.decider_week():
            if r["state"] == "sent":
                self.store.decider_week_set(r["id"], state="agreed")

    def yes(self, name="Quiet Bay", files=None):
        row = self.row(name)
        return self.week.yes(row["id"], row["files"] if files is None else files)


class NoOffload(unittest.TestCase):
    """While nothing here can delete, the list has its files, and no yes gets through."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)
        os.makedirs(os.path.join(self.tmp, "Season 01", "@eaDir"))
        for name, size in (("Season 01/a.mkv", 7), ("Season 01/a.nfo", 1), ("tvshow.nfo", 1), ("Season 01/a.en.srt", 2), ("Season 01/@eaDir/a.jpg", 1)):
            with open(os.path.join(self.tmp, name), "wb") as f:
                f.write(b"x" * size)
        self.plans = OnlyPlans(lambda folder: self.tmp if folder == "/queue/Disk1/tv-automated/Example Show" else None)

    def test_a_plan_names_the_files_and_not_the_way_back(self):
        folder = "/queue/Disk1/tv-automated/Example Show"
        self.assertEqual(self.plans.ask({"folder": folder}), {"folder": folder, "title": "Example Show", "state": "plan", "why": [], "files": [
            {"path": folder + "/Season 01/a.en.srt", "size": 2}, {"path": folder + "/Season 01/a.mkv", "size": 7}]})
        self.assertEqual(self.plans.rows(), [])

    def test_a_yes_is_refused_and_nothing_is_touched(self):
        folder = "/queue/Disk1/tv-automated/Example Show"
        got = self.plans.ask({"folder": folder, "confirm": True, "files": self.plans.ask({"folder": folder})["files"], "title": "Example Show"})
        self.assertEqual((got["state"], got["why"]), ("refused", ["nothing can be offloaded here yet"]))
        self.assertTrue(os.path.exists(os.path.join(self.tmp, "Season 01", "a.mkv")))

    def test_a_folder_that_cannot_be_read_has_no_plan(self):
        self.assertEqual(self.plans.ask({"folder": "/queue/Disk1/tv-automated/Gone"})["state"], "refused")


class Listing(Base):
    def test_a_pick_is_listed_with_its_files_and_its_line_of_why(self):
        self.put("Quiet Bay")
        row = self.row()
        self.assertEqual((row["state"], row["by"], row["why"], row["early"], row["files"]),
                         ("listed", "ai", "It is long finished.", False, [{"path": row["folder"] + "/a.mkv", "size": 30 * GB}]))
        self.assertEqual(self.offload.asked, [], "a list is no yes")

    def test_one_that_makes_room_for_something_that_waits_leaves_early(self):
        self.put("Quiet Bay", waits="B", codes=["comfort"])
        self.assertEqual((self.row()["early"], self.row()["codes"]), (True, ["comfort"]))

    def test_what_the_offload_refuses_is_said_and_not_listed(self):
        folder = self.titles["plex://Quiet Bay"].folder
        self.offload.no[folder] = "no working link"
        self.put("Quiet Bay")
        self.assertEqual((self.row()["state"], self.row()["said"]), ("refused", "no working link"))

    def test_a_title_that_is_on_the_list_keeps_its_line(self):
        self.put("Quiet Bay")
        self.put("Quiet Bay", "Old Harbour")
        self.assertEqual([r["title"] for r in self.week.rows()], ["Quiet Bay", "Old Harbour"])

    def test_by_the_owners_own_hand(self):
        folder = self.titles["plex://Quiet Bay"].folder
        self.change("Quiet Bay", own_last=NOW - 9 * DAY, last=NOW - 9 * DAY)
        row = self.week.add(folder)
        self.assertEqual((row["by"], row["state"]), ("you", "listed"), "the owner played it lately, and the owner asks for it themselves")

    def test_the_owners_own_hand_is_no_way_past_a_title_that_stays(self):
        self.store.tag_put("plex://Quiet Bay", "watching", "2027-01-01", "2099-01-01", "magnet")
        with self.assertRaisesRegex(Conflict, "watching it"):
            self.week.add(self.titles["plex://Quiet Bay"].folder)
        with self.assertRaises(ValueError):
            self.week.add("/queue/Disk1/Movies-automated/Nothing (2001)")
        self.change("Old Harbour", pool=False)
        with self.assertRaisesRegex(Conflict, "own folder"):
            self.week.add(self.titles["plex://Old Harbour"].folder)
        self.assertEqual(self.week.rows(), [])

    def test_without_facts_nothing_is_listed_by_hand(self):
        self.titles = None
        with self.assertRaisesRegex(Conflict, "Plex gave no answer"):
            self.week.add("/queue/Disk1/Movies-automated/Quiet Bay (2019)")


class Yes(Base):
    def test_the_owners_yes_offloads_right_away_with_those_files(self):
        self.put("Quiet Bay")
        row = self.yes()
        self.assertEqual(self.offload.asked, [{"folder": row["folder"], "confirm": True, "files": row["files"], "by": "you", "why": "It is long finished.", "own": False}],
                         "no title: this one doesn't stay")
        self.assertEqual(row["state"], "agreed")

    def test_paper_only_tries_things_out(self):
        self.stage = "paper"
        self.put("Quiet Bay")
        with self.assertRaisesRegex(Conflict, "nothing leaves"):
            self.yes()
        self.runs(9 * DAY)
        self.week.tick()
        self.assertEqual(self.offload.asked, [])

    def test_a_yes_to_other_files_is_refused(self):
        self.put("Quiet Bay")
        with self.assertRaisesRegex(Conflict, "other files"):
            self.yes(files=[{"path": "/x.mkv", "size": 1}])
        self.assertEqual((self.offload.asked, self.row()["state"]), ([], "listed"))

    def test_files_that_changed_since_are_shown_again(self):
        self.put("Quiet Bay")
        row = self.row()
        self.offload.files[row["folder"]] = [{"path": row["folder"] + "/b.mkv", "size": 40 * GB}]
        with self.assertRaisesRegex(Conflict, "changed"):
            self.yes()
        self.assertEqual((self.row()["state"], self.row()["files"][0]["size"], self.offload.jobs), ("listed", 40 * GB, {}))
        self.assertEqual(self.yes()["state"], "agreed")

    def test_a_rule_that_speaks_only_now_is_shown_and_the_owners_second_yes_goes_through(self):
        self.put("Quiet Bay")
        self.runs(2 * DAY)
        self.change("Quiet Bay", others_last=self.now - DAY, last=self.now - DAY)
        with self.assertRaisesRegex(Conflict, "^someone else in the house played it lately$"):
            self.yes()
        row = self.row()
        self.assertEqual((self.offload.asked, row["state"], row["codes"], row["early"], row["said"]),
                         ([], "listed", ["others_90"], True, "someone else in the house played it lately"))
        self.runs(DAY + 60)
        self.week.tick()
        self.assertEqual((self.row()["state"], self.row()["said"]), ("listed", row["said"]), "it waits for the owner's second yes, with the same words")
        self.assertEqual(self.yes()["state"], "agreed")

    def test_two_rules_at_once_and_another_one_later(self):
        self.put("Quiet Bay")
        self.change("Quiet Bay", others_last=NOW, last=NOW, partway=NOW - 9 * DAY)
        with self.assertRaisesRegex(Conflict, "lately; someone stopped"):
            self.yes()
        self.change("Quiet Bay", own_last=NOW)
        with self.assertRaisesRegex(Conflict, "^you played it today$"):
            self.yes()
        self.assertEqual(self.row()["codes"], ["others_90", "partway", "played_90"])
        self.assertEqual(self.yes()["state"], "agreed")

    def test_the_play_the_owner_was_shown_does_not_take_the_line_off(self):
        self.put("Quiet Bay")
        self.now += 60
        self.store.play_add(self.now - 5, guid="plex://Quiet Bay")
        self.change("Quiet Bay", own_last=self.now - 5, last=self.now - 5)
        with self.assertRaisesRegex(Conflict, "you played it today"):
            self.yes()
        self.week.tick()
        self.assertEqual(self.row()["state"], "listed")

    def test_a_plain_no_takes_it_off_even_at_the_owners_yes(self):
        self.put("Quiet Bay")
        self.around["playing"] = frozenset({"plex://Quiet Bay"})
        with self.assertRaisesRegex(Conflict, "watching it now"):
            self.yes()
        self.assertEqual((self.offload.asked, self.row()["state"]), ([], "off"))

    def test_the_week_itself_takes_no_second_look_at_a_rule(self):
        """With nobody pressing, a rule that speaks now takes the line off, also when the owner was shown it and left it at that."""
        self.stage = "auto"
        self.put("Quiet Bay", "Old Harbour")
        self.change("Quiet Bay", others_last=NOW, last=NOW)
        self.change("Old Harbour", others_last=NOW, last=NOW)
        with self.assertRaises(Conflict):
            self.yes()
        self.runs(WEEK_S + 60)
        self.week.tick()
        self.assertEqual((self.states(), self.offload.asked), ({"Quiet Bay": "off", "Old Harbour": "off"}, []))

    def test_what_it_waits_for_still_counts_at_the_yes(self):
        self.change("Quiet Bay", own_last=NOW - 9 * DAY, last=NOW - 9 * DAY)
        self.put("Quiet Bay", waits="B", codes=["played_90"])
        self.assertEqual(self.yes()["state"], "agreed", "a rule that gives way to it doesn't come back at the yes")

    def test_a_title_that_moved_keeps_its_line(self):
        self.put("Quiet Bay")
        old, new = self.row()["folder"], "/queue/Disk3/Movies-automated/Quiet Bay (2019)"
        self.change("Quiet Bay", folder=new)
        with self.assertRaisesRegex(Conflict, "moved"):
            self.yes()
        self.assertEqual([(r["folder"], r["state"]) for r in self.week.rows()], [(new, "listed")])
        self.assertNotEqual(old, new)
        self.assertEqual(self.yes()["folder"], new)

    def test_one_that_is_gone_from_plex_or_unknown(self):
        self.put("Quiet Bay", "Old Harbour")
        del self.titles["plex://Quiet Bay"]
        with self.assertRaisesRegex(Conflict, "isn't in Plex"):
            self.yes()
        self.titles = None
        with self.assertRaisesRegex(Conflict, "Plex gave no answer"):
            self.yes("Old Harbour")
        self.assertEqual((self.states(), self.offload.asked), ({"Quiet Bay": "off", "Old Harbour": "listed"}, []))

    def test_only_a_listed_one_takes_a_yes(self):
        self.put("Quiet Bay")
        self.yes()
        with self.assertRaisesRegex(Conflict, "agreed"):
            self.yes()
        with self.assertRaises(ValueError):
            self.week.yes(99, [])

    def test_how_it_goes_on(self):
        self.put("Quiet Bay")
        folder = self.yes()["folder"]
        for state, shown in (("checking", "agreed"), ("running", "going"), ("offloaded", "gone")):
            self.offload.jobs[folder]["state"] = state
            self.week.tick()
            self.assertEqual(self.row()["state"], shown)

    def test_one_the_offload_stops_says_why(self):
        self.put("Quiet Bay")
        folder = self.yes()["folder"]
        self.offload.jobs[folder] |= {"state": "refused", "why": ["its links could not be checked again"]}
        self.week.tick()
        self.assertEqual((self.row()["state"], self.row()["said"]), ("refused", "its links could not be checked again"))

    def test_a_restart_after_the_yes_asks_once(self):
        self.put("Quiet Bay")
        self.yes()
        self.week = self.make()
        self.week.tick()
        self.assertEqual((len(self.offload.asked), self.row()["state"]), (1, "agreed"))

    def test_a_restart_before_the_offload_heard_of_it_asks_again(self):
        self.put("Quiet Bay")
        ask, self.offload.ask = self.offload.ask, lambda body: (_ for _ in ()).throw(KeyboardInterrupt()) if body.get("confirm") else ask(body)
        with self.assertRaises(KeyboardInterrupt):
            self.yes()
        self.offload.ask = ask
        self.week = self.make()
        self.week.tick()
        self.assertEqual(([b["folder"] for b in self.offload.asked], self.row()["state"]), ([self.row()["folder"]], "agreed"))

    def test_after_a_restart_the_owners_yes_is_still_theirs(self):
        self.put("Quiet Bay", "Old Harbour")
        self.change("Quiet Bay", others_last=NOW, last=NOW)
        with self.assertRaises(Conflict):
            self.yes()
        self.yes()
        self.yes("Old Harbour")
        self.unheard()
        self.change("Old Harbour", others_last=NOW, last=NOW)
        self.week = self.make()
        self.week.tick()
        self.assertEqual(self.states(), {"Quiet Bay": "agreed", "Old Harbour": "listed"}, "the owner was shown the one's rule, not the other's")
        self.assertEqual(list(self.offload.jobs), [self.row()["folder"]])

    def test_an_offload_of_last_year_is_not_this_one(self):
        self.put("Quiet Bay")
        folder = self.row()["folder"]
        self.yes()
        self.unheard()
        self.offload.jobs[folder] = {"folder": folder, "state": "offloaded", "why": [], "at": self.now - 300 * DAY}
        self.week.tick()
        self.assertEqual((self.row()["state"], len(self.offload.asked)), ("agreed", 2))

    def test_a_yes_can_be_taken_back_until_it_begins(self):
        self.put("Quiet Bay", "Old Harbour")
        self.assertEqual(self.week.take_back(self.yes()["id"])["state"], "listed")
        other = self.yes("Old Harbour")
        self.offload.jobs[other["folder"]]["state"] = "running"
        with self.assertRaisesRegex(Conflict, "it has begun"):
            self.week.take_back(other["id"])

    def test_a_yes_taken_back_leaves_what_kept_it(self):
        """What the owner moved to Visiting themselves waits for the owner's yes at every stage, and a yes the owner takes back is none."""
        self.stage = "auto"
        self.store.tag_put("plex://Quiet Bay", "moved", "2027-03-01", "2027-06-01", "viewer")
        self.store.tag_put("plex://Quiet Bay", "keep", "2027-02-01", "", "viewer")
        self.store.tag_end("plex://Quiet Bay", "keep", self.now - DAY)      # over long before
        before = self.store.tags()
        self.week.add(self.titles["plex://Quiet Bay"].folder)
        self.yes()
        self.assertEqual([t["reason"] for t in self.store.tags() if not t["ended"]], [])
        self.now += 60
        self.week.take_back(self.row()["id"])
        self.assertEqual(self.store.tags(), before)
        for _ in range(3):
            self.runs(WEEK_S)
            self.week.tick()
        self.assertEqual((len(self.offload.asked), self.offload.jobs[self.row()["folder"]]["state"]), (1, "cancelled"), "only the owner's yes")

    def test_a_yes_taken_back_does_not_go_by_itself_a_minute_later(self):
        self.stage = "auto"
        self.put("Quiet Bay")
        self.runs(WEEK_S + 60)
        self.week.tick()
        self.week.take_back(self.row()["id"])
        self.week.tick()
        self.assertEqual((self.row()["state"], self.row()["due"]), ("listed", self.now + WEEK_S))

    def test_a_yes_taken_back_is_no_longer_the_owners(self):
        self.stage = "auto"
        self.put("Quiet Bay")
        self.assertEqual(self.yes()["yes"], "you")
        self.assertEqual(self.week.take_back(self.row()["id"])["yes"], "")
        self.change("Quiet Bay", others_last=NOW, last=NOW)
        self.runs(WEEK_S + 60)
        self.week.tick()
        self.assertEqual((self.row()["state"], len(self.offload.asked)), ("off", 1), "the rules count again")

    def test_the_owner_plays_it_between_their_yes_and_the_delete(self):
        self.put("Quiet Bay", "Old Harbour")
        for name in ("Quiet Bay", "Old Harbour"):
            self.yes(name)
        self.now += 60
        self.store.play_add(self.now, guid="plex://Quiet Bay")
        self.store.play_add(NOW - DAY, guid="plex://Old Harbour")
        self.week.tick()
        self.assertEqual((self.states(), self.row()["said"]), ({"Quiet Bay": "off", "Old Harbour": "agreed"}, "it was played"))
        self.assertEqual(self.offload.jobs[self.row()["folder"]]["state"], "cancelled")

    def test_the_owner_keeps_it_between_their_yes_and_the_delete(self):
        self.put("Quiet Bay")
        self.yes()
        self.store.tag_put("plex://Quiet Bay", "keeping", "2027-03-14", "", "viewer")
        self.week.tick()
        self.assertEqual((self.row()["state"], self.offload.jobs[self.row()["folder"]]["state"]), ("off", "cancelled"))

    def test_a_line_that_changes_while_plex_is_read(self):
        """The owner's no comes from another window while the owner's yes waits for Plex."""
        self.put("Quiet Bay")
        fresh, line = self.fresh, self.row()["id"]
        self.week.fresh = lambda: (fresh(), self.week.off(line))[0]
        with self.assertRaisesRegex(Conflict, "it changed just now"):
            self.yes()
        self.assertEqual((self.row()["state"], self.offload.asked), ("off", []))

    def test_the_owners_own_line_that_the_week_agreed_to_needs_auto(self):
        """The offload never heard of that yes, and it was none of the owner's."""
        for stage, said in (("paper", "the AI was turned off"), ("off", "the AI was turned off"), ("ask", "nothing leaves by itself any more")):
            with self.subTest(stage):
                self.setUp()
                self.stage = "auto"
                self.week.add(self.titles["plex://Quiet Bay"].folder)
                self.runs(WEEK_S + 60)
                self.week.tick()
                self.unheard()
                self.offload.asked, self.stage = [], stage
                self.week.tick()
                self.assertEqual((self.row()["state"], self.row()["said"], self.offload.asked), ("off", said, []))

    def test_one_that_begins_this_very_moment(self):
        self.put("Quiet Bay")
        self.yes()
        self.store.play_add(self.now + 1, guid="plex://Quiet Bay")
        with mock.patch.object(self.offload, "ask", side_effect=ValueError("it has begun")):
            self.week.tick()
        self.assertEqual((self.row()["state"], self.said), ("agreed", []), "the next look says so")

    def test_what_is_being_deleted_is_not_called_off(self):
        self.put("Quiet Bay")
        self.offload.jobs[self.yes()["folder"]]["state"] = "running"
        self.store.play_add(self.now + 1, guid="plex://Quiet Bay")
        self.week.tick()
        self.assertEqual(self.row()["state"], "going")


class HandedOver(Base):
    """An offload that begins at once, as the Trash does."""

    def setUp(self):
        super().setUp()
        ask = self.offload.ask

        def at_once(body):
            got = ask(body)
            if got["state"] == "waiting":
                got["state"] = "running"
            return got
        self.offload.ask = at_once

    def test_it_has_begun_with_the_owners_yes(self):
        self.put("Quiet Bay")
        self.assertEqual(self.yes()["state"], "going")
        with self.assertRaisesRegex(Conflict, "it has begun"):
            self.yes()
        self.assertEqual(len(self.offload.asked), 1)

    def test_one_that_is_no_longer_there_is_not_asked_for_again(self):
        self.stage = "auto"
        self.put("Quiet Bay")
        self.runs(WEEK_S + 60)
        self.week.tick()
        self.assertEqual(self.row()["state"], "going")
        self.offload.jobs = {}                          # put back, before this list looked again
        for _ in range(3):
            self.runs(WEEK_S)
            self.week.tick()
        self.assertEqual((len(self.offload.asked), self.row()["state"], self.row()["said"]), (1, "off", "it isn't in the Trash any more"))


class No(Base):
    def test_a_no_is_remembered(self):
        self.put("Quiet Bay")
        self.assertEqual(self.week.off(self.row()["id"])["state"], "off")
        facts, around = self.fresh()
        self.assertEqual([r.code for r in why(facts.titles["plex://Quiet Bay"], around, "A")], ["tag"], "it gives way to nothing")
        self.assertEqual([t["reason"] for t in self.store.tags()], ["no"])
        self.runs(57 * DAY)
        facts, around = self.fresh()
        self.assertEqual(why(facts.titles["plex://Quiet Bay"], around), [], "for 8 weeks")

    def test_a_no_for_good(self):
        self.put("Quiet Bay")
        self.week.off(self.row()["id"], forever=True)
        self.runs(900 * DAY)
        facts, around = self.fresh()
        self.assertEqual([r.code for r in why(facts.titles["plex://Quiet Bay"], around)], ["tag"])

    def test_a_no_after_the_owners_yes(self):
        self.put("Quiet Bay", "Old Harbour")
        self.assertEqual(self.week.off(self.yes()["id"])["state"], "off")
        self.assertEqual(self.offload.jobs[self.row()["folder"]]["state"], "cancelled")
        other = self.yes("Old Harbour")
        self.offload.jobs[other["folder"]]["state"] = "running"
        with self.assertRaisesRegex(Conflict, "it has begun"):
            self.week.off(other["id"])
        self.assertEqual([t["guid"] for t in self.store.tags()], ["plex://Quiet Bay"], "a no that came too late is none")


class Mover:
    """The library move: a title out of the owner's own folder goes to the automated one beside it."""

    def __init__(self, test):
        self.test, self.jobs, self.asked = test, {}, []

    def enqueue(self, path, by="", to="library"):
        self.asked.append((path, by, to))
        self.jobs[len(self.asked)] = {"id": len(self.asked), "state": "queued", "note": None, "error": None}
        return {"id": len(self.asked)}

    def view(self, jid):
        return self.jobs.get(jid)


class MayItLeave(Base):
    """The one question a week about a title that stays."""
    HOME, POOL = "/queue/Disk1/Movies/Quiet Bay (2019)", "/queue/Disk1/movies-automated/Quiet Bay (2019)"

    def setUp(self):
        super().setUp()
        self.units = self.titles["plex://Quiet Bay"].units
        self.store.tag_put("plex://Old Harbour", "watching", "2027-01-01", "2027-07-01", "magnet")
        self.change("Quiet Bay", folder=self.HOME, pool=False, units={}, own_last=NOW - 400 * DAY)
        self.mover = Mover(self)
        self.week = self.make()

    def make(self):
        return Week(self.store, OwnerClock("", lambda: self.now), self.offload, self.fresh, lambda: self.stage, self.said.append,
                    move=getattr(self, "mover", None), whole=lambda t: t if t.pool else t.__class__(**{**t.__dict__, "units": self.units}))

    def ask(self, name="Old Harbour"):
        self.week.ask(self.pick(name))
        return self.row(name)

    def moved(self, state="moved", error=None):
        self.mover.jobs[1] |= {"state": state, "error": error}
        if state == "moved":
            self.change("Quiet Bay", folder=self.POOL, pool=True, units=self.units)
        self.week.tick()

    def test_it_is_only_a_question(self):
        row = self.ask()
        self.assertEqual((row["state"], row["side"], row["files"][0]["size"]), ("asked", "ask", 30 * GB))
        self.assertEqual(self.week.asked(), {"plex://Old Harbour": NOW})
        for self.stage in ("auto", "ask"):
            self.week.tick()
        self.assertEqual((self.offload.asked, len(self.store.tags()), self.store.tags()[0]["ended"]), ([], 1, None))

    def test_auto_never_agrees_by_itself(self):
        self.stage = "auto"
        self.ask()
        self.runs(WEEK_S + 60)
        self.week.tick()
        self.assertEqual((self.offload.asked, self.row("Old Harbour")["state"]), ([], "off"))
        self.assertEqual(self.store.tags()[0]["ended"], None, "no answer: it stays")
        self.assertEqual(self.week.asked(), {"plex://Old Harbour": NOW}, "and isn't asked about again so soon")

    def test_yes_ends_the_tag_and_offloads_that_one_title(self):
        self.ask()
        self.assertEqual(self.yes("Old Harbour")["state"], "agreed")
        body, = self.offload.asked
        self.assertEqual((body["title"], body["own"]), ("Old Harbour (2019)", False), "the owner's own yes named it")
        self.assertEqual([t["ended"] for t in self.store.tags()], [NOW])
        self.week.tick()
        self.assertEqual(self.row("Old Harbour")["state"], "agreed")
        self.assertEqual(self.week.spent(), (0, 0), "the owner's own wish doesn't use up the week")

    def test_yes_to_one_in_the_owners_own_folder_moves_it_first(self):
        self.ask("Quiet Bay")
        self.assertEqual(self.yes()["state"], "moving")
        self.assertEqual((self.mover.asked, self.offload.asked), ([(self.HOME, "decider", "automated")], []))
        self.mover.jobs[1]["note"] = "somebody is watching"
        self.week.tick()
        self.assertEqual((self.row()["state"], self.row()["said"]), ("moving", "somebody is watching"))
        self.moved()
        self.assertEqual((self.row()["state"], self.row()["folder"]), ("agreed", self.POOL))
        self.assertEqual([(b["folder"], b["files"][0]["path"], b["own"]) for b in self.offload.asked], [(self.POOL, self.POOL + "/a.mkv", True)],
                         "and it stays known that it came out of the owner's own folder")

    def test_a_restart_while_it_is_moved(self):
        self.ask("Quiet Bay")
        self.yes()
        self.week = self.make()
        self.moved()
        self.assertEqual((len(self.mover.asked), self.row()["state"]), (1, "agreed"))

    def test_other_files_after_the_move_are_asked_about_again(self):
        self.ask("Quiet Bay")
        self.yes()
        self.offload.files[self.POOL] = [{"path": self.POOL + "/b.mkv", "size": 31 * GB}]
        self.moved()
        self.assertEqual((self.row()["state"], self.row()["files"][0]["size"], self.offload.jobs), ("asked", 31 * GB, {}))

    def test_a_move_that_is_refused_says_why_and_it_stays(self):
        self.store.tag_put("plex://Quiet Bay", "keeping", "2027-01-01", "", "viewer")
        self.ask("Quiet Bay")
        self.yes()
        kept_by = lambda: [t["reason"] for t in self.store.tags() if t["guid"] == "plex://Quiet Bay" and not t["ended"]]
        self.assertEqual(kept_by(), [])
        self.now += 60
        self.moved("refused", "an upscale is in it")
        self.assertEqual((self.row()["state"], self.row()["said"], self.offload.asked), ("refused", "an upscale is in it", []))
        self.assertEqual(kept_by(), ["keeping"], "the owner's yes came to nothing, so that keeps it again")

    def test_plex_may_need_a_minute_after_the_move(self):
        self.ask("Quiet Bay")
        self.yes()
        self.mover.jobs[1]["state"] = "moved"
        self.week.tick()
        self.assertEqual((self.row()["state"], self.row()["said"], self.offload.asked), ("moving", "Plex doesn't show it in its new folder yet", []))
        self.moved()
        self.assertEqual(self.row()["state"], "agreed")

    def test_without_the_mover_one_in_the_owners_own_folder_stays(self):
        self.mover = None
        self.week = self.make()
        self.ask("Quiet Bay")
        with self.assertRaisesRegex(Conflict, "can't be moved out of your own folder now"):
            self.yes()

    def test_a_plain_no_starts_no_move_and_stops_it_after_one(self):
        self.ask("Quiet Bay")
        self.around["playing"] = frozenset({"plex://Quiet Bay"})
        with self.assertRaisesRegex(Conflict, "watching it now"):
            self.yes()
        self.assertEqual((self.mover.asked, self.row()["state"]), ([], "off"))
        self.around.clear()
        self.ask("Quiet Bay")
        self.yes()
        self.around["visionary"] = frozenset({self.POOL})
        self.moved()
        self.assertEqual((self.row()["state"], self.offload.asked), ("off", []))
        self.assertIn("Visionary", self.row()["said"])

    def test_a_rule_is_shown_before_anything_is_ended_or_moved(self):
        self.ask()
        self.ask("Quiet Bay")
        for name in ("Old Harbour", "Quiet Bay"):
            self.change(name, others_last=NOW, last=NOW)
            with self.assertRaisesRegex(Conflict, "someone else"):
                self.yes(name)
            self.assertEqual((self.row(name)["state"], self.row(name)["codes"]), ("asked", ["others_90"]))
        self.assertEqual((self.mover.asked, self.store.tags()[0]["ended"]), ([], None))
        self.assertEqual((self.yes("Old Harbour")["state"], self.yes()["state"]), ("agreed", "moving"))
        self.moved()
        self.assertEqual(self.row()["state"], "agreed")

    def test_what_could_not_leave_any_more_stays(self):
        self.ask("Quiet Bay")
        self.units = {}
        with self.assertRaisesRegex(Conflict, "can't be read"):
            self.yes()
        self.assertEqual((self.mover.asked, self.row()["state"]), ([], "off"))

    def test_keep_it_is_remembered(self):
        self.ask()
        self.week.off(self.row("Old Harbour")["id"])
        self.assertEqual(sorted(t["reason"] for t in self.store.tags() if not t["ended"]), ["no", "watching"])

    def test_keep_it_after_all_while_it_is_moved(self):
        self.ask("Quiet Bay")
        self.yes()
        self.assertEqual(self.week.off(self.row()["id"])["state"], "off")
        self.moved()
        self.assertEqual((self.row()["state"], self.offload.asked), ("off", []))
        self.assertEqual([t["until"] for t in self.store.tags() if t["reason"] == "no"], [""], "it was the owner's own, so for good")

    def test_the_owner_plays_it_instead_of_an_answer(self):
        self.ask()
        self.store.play_add(self.now + 5, guid="plex://Old Harbour")
        self.week.tick()
        self.assertEqual((self.row("Old Harbour")["state"], self.row("Old Harbour")["said"]), ("off", "it was played"))

    def test_a_keep_or_a_play_after_the_owners_yes(self):
        for change in (lambda: self.store.tag_put("plex://Old Harbour", "keeping", "2027-03-14", "", "viewer"),
                       lambda: self.store.play_add(self.now + 5, guid="plex://Old Harbour")):
            self.setUp()
            self.ask()
            self.yes("Old Harbour")
            change()
            self.week.tick()
            self.assertEqual((self.row("Old Harbour")["state"], self.offload.jobs[self.row("Old Harbour")["folder"]]["state"]), ("off", "cancelled"))

    def test_a_question_beside_the_list(self):
        self.ask()
        self.put("Example Film")
        got = self.week.view()
        self.assertEqual(([r["title"] for r in got["leaving"]], [r["title"] for r in got["asked"]]), (["Example Film"], ["Old Harbour"]))
        self.put("Old Harbour")
        self.assertEqual(len(self.week.rows()), 2, "one line for a title")


    def test_the_movers_own_words(self):
        """What the library move calls its ends, from its own code."""
        import inspect
        from automatic import library_move
        ends = set(re.findall(r'_(?:end|stop)\(job, .*?"(\w+)"', inspect.getsource(library_move))) | {"running"}
        self.assertTrue({"moved", "refused", "failed", "queued"} <= ends, ends)


class ByHand(Base):
    """What the API's one route takes."""

    def test_every_lever(self):
        row = self.week.act({"do": "add", "folder": self.titles["plex://Quiet Bay"].folder})
        self.assertEqual(self.week.act({"do": "yes", "id": row["id"], "files": row["files"]})["state"], "agreed")
        self.assertEqual(self.week.act({"do": "take_back", "id": row["id"]})["state"], "listed")
        self.assertEqual(self.week.act({"do": "off", "id": row["id"]})["state"], "off")
        self.assertEqual(self.store.tags()[0]["until"], "2027-05-09")

    def test_a_no_for_good_must_be_said_as_one(self):
        self.put("Quiet Bay")
        self.week.act({"do": "off", "id": self.row()["id"], "forever": True})
        self.assertEqual(self.store.tags()[0]["until"], "")

    def test_what_is_no_lever_is_refused(self):
        self.put("Quiet Bay")
        for body in ({}, [], None, {"do": "delete", "id": 1}, {"do": "yes", "id": 1}, {"do": "yes", "id": "1", "files": []}, {"do": "off"},
                     {"do": "off", "id": True}, {"do": "off", "id": 1, "forever": "no"}, {"do": "add"}, {"do": "add", "folder": 5}, {"do": ["off"], "id": 1}):
            with self.assertRaises(ValueError, msg=body):
                self.week.act(body)
        self.assertEqual((self.row()["state"], self.offload.asked), ("listed", []))

    def test_what_is_shown(self):
        self.stage = "auto"
        self.sized("Quiet Bay", 300)
        self.put("Quiet Bay", "Old Harbour")
        self.yes()
        got = self.week.view()
        self.assertEqual((got["stage"], [r["title"] for r in got["leaving"]], got["week"]),
                         ("auto", ["Quiet Bay", "Old Harbour"], {"bytes": 300 * GB, "units": 1, "most_bytes": 500 * GB, "most_units": 50}))


class ByItself(Base):
    def test_in_ask_a_list_nobody_answered_is_dropped(self):
        self.put("Quiet Bay")
        self.runs(WEEK_S - 60)
        self.week.tick()
        self.assertEqual(self.row()["state"], "listed")
        self.now += 120
        self.week.tick()
        self.assertEqual((self.row()["state"], self.offload.asked, self.store.tags()), ("off", [], []), "no answer is no yes, and no no either")

    def test_when_plex_does_not_answer_it_is_asked_once_and_the_lines_keep_their_words(self):
        self.stage = "auto"
        self.put("Quiet Bay", "Old Harbour", "Example Film")
        self.change("Quiet Bay", others_last=NOW, last=NOW)
        with self.assertRaises(Conflict):
            self.yes()
        self.store.play_add(self.now + 5, guid="plex://Example Film")
        titles, self.titles, self.looks, self.said[:] = self.titles, None, 0, []
        self.runs(WEEK_S + 60)
        for looks in (1, 2):
            self.week.tick()
            self.assertEqual((self.looks, self.said), (looks, ["decider: the week's list waits: Plex gave no answer"]), "once a minute, and said once")
        self.assertEqual({r["title"]: r["said"] for r in self.week.rows()},
                         {"Quiet Bay": "someone else in the house played it lately", "Old Harbour": "", "Example Film": "it was played"},
                         "what the play log alone says goes on")
        self.titles = titles
        self.week.tick()
        self.assertEqual(self.states(), {"Quiet Bay": "off", "Old Harbour": "agreed", "Example Film": "off"})

    def test_auto_waits_its_week_and_names_no_title(self):
        self.stage = "auto"
        self.put("Quiet Bay")
        self.runs(WEEK_S - 60)
        self.week.tick()
        self.assertEqual(self.offload.asked, [])
        self.now += 120
        self.week.tick()
        self.assertEqual((len(self.offload.asked), self.row()["state"]), (1, "agreed"))
        self.assertNotIn("title", self.offload.asked[0])

    def test_auto_lets_an_early_one_go_after_a_day(self):
        self.stage = "auto"
        self.put("Quiet Bay", waits="C")
        self.runs(EARLY_S - 60)
        self.week.tick()
        self.assertEqual(self.offload.asked, [], "the owner has a day for their no")
        self.now += 120
        self.week.tick()
        self.assertEqual(self.row()["state"], "agreed")

    def test_a_title_that_stays_is_never_agreed_to_by_itself(self):
        self.stage = "auto"
        self.put("Quiet Bay", "Old Harbour", "Example Film")
        self.store.tag_put("plex://Quiet Bay", "watching", "2027-01-01", "2099-01-01", "magnet")
        self.change("Old Harbour", pool=False)
        self.change("Example Film", own_last=self.now, last=self.now)
        self.runs(WEEK_S + 60)
        self.week.tick()
        self.assertEqual((self.offload.asked, set(self.states().values())), ([], {"off"}))

    def test_nothing_goes_by_itself_while_nothing_is_known(self):
        self.stage = "auto"
        self.put("Quiet Bay")
        self.runs(WEEK_S + 60)
        titles, self.titles = self.titles, None
        self.week.tick()
        self.assertEqual((self.offload.asked, self.row()["state"]), ([], "listed"))
        self.titles = titles
        self.week.tick()
        self.assertEqual(self.row()["state"], "agreed", "the next minute it goes on")

    def test_files_that_changed_start_their_week_anew(self):
        self.stage = "auto"
        self.put("Quiet Bay")
        folder = self.row()["folder"]
        self.runs(WEEK_S + 60)
        self.offload.files[folder] = [{"path": folder + "/b.mkv", "size": 40 * GB}]
        self.week.tick()
        self.assertEqual((self.offload.jobs, self.row()["state"], self.row()["due"]), ({}, "listed", self.now + WEEK_S))

    def test_links_that_went_bad_take_it_off_the_list(self):
        self.put("Quiet Bay")
        unit = next(iter(self.titles["plex://Quiet Bay"].units.values()))
        fade = [Check(f"2027-01-0{9 - n}T00:00:00Z", s, 0, 0, 3, "scrape", 1) for n, s in enumerate((1, 9, 9, 9, 9, 9, 9, 40), 1)]
        links = (Link(id="L1", match="exact", checks=fade),)
        self.change("Quiet Bay", units={"x": Unit(**{**unit.__dict__, "links": links})})
        self.week.tick()
        self.assertEqual(self.row()["state"], "listed", "it is looked at once a day")
        self.runs(DAY + 1)
        self.week.tick()
        self.assertEqual((self.row()["state"], self.row()["said"]), ("off", "its links lost more than half of the people who share them"))

    def test_a_quiet_minute_asks_plex_nothing(self):
        self.put("Quiet Bay")
        self.looks = 0
        for _ in range(60):
            self.now += 60
            self.week.tick()
        self.assertEqual(self.looks, 0)

    def test_the_weeks_limit_binds_what_the_owner_did_not_agree_to(self):
        self.stage = "auto"
        for name, gb in (("Quiet Bay", 300), ("Old Harbour", 250), ("Example Film", 150)):
            self.sized(name, gb)
        self.put("Quiet Bay", "Old Harbour", "Example Film")
        self.runs(WEEK_S + 60)
        self.week.tick()
        self.assertEqual(self.states(), {"Quiet Bay": "agreed", "Old Harbour": "listed", "Example Film": "agreed"}, "500 GB a week")
        self.assertEqual(self.week.spent(), (450 * GB, 2))
        self.assertEqual(self.yes("Old Harbour")["state"], "agreed", "the owner's own yes isn't held up by it")
        self.assertEqual(self.week.spent(), (700 * GB, 3), "and it counts")
        self.runs(8 * DAY)
        self.assertEqual(self.week.spent(), (0, 0))

    def test_what_makes_room_for_something_that_waits_is_not_counted(self):
        self.stage = "auto"
        self.sized("Quiet Bay", 600)
        self.put("Quiet Bay", waits="A")
        self.runs(EARLY_S + 60)
        self.week.tick()
        self.assertEqual((self.row()["state"], self.week.spent()), ("agreed", (0, 0)))

    def test_one_that_leaves_by_itself_is_the_weeks(self):
        self.stage = "auto"
        self.put("Quiet Bay")
        self.runs(WEEK_S + 60)
        self.week.tick()
        self.assertEqual([(b["by"], b["why"]) for b in self.offload.asked], [("week", "It is long finished.")])

    def test_one_with_files_in_another_folder_waits_for_the_owners_yes(self):
        self.stage = "auto"
        for name in ("Quiet Bay", "Old Harbour"):
            folder = self.titles["plex://" + name].folder
            self.offload.files[folder] = [{"path": f"{f}/a.mkv", "size": GB} for f in (folder, folder.replace("Disk1", "Disk2"))]
        self.put("Quiet Bay", "Old Harbour", waits="B")
        self.runs(EARLY_S + 60)
        self.week.tick()
        self.assertEqual((self.offload.asked, self.states()), ([], {"Quiet Bay": "listed", "Old Harbour": "listed"}))
        self.assertEqual(self.yes()["state"], "agreed")
        self.runs(WEEK_S)
        self.week.tick()
        self.assertEqual((len(self.offload.asked), self.row("Old Harbour")["state"], self.row("Old Harbour")["said"]), (1, "off", "nobody answered in time"))

    def test_switched_off_while_plex_is_asked(self):
        self.stage = "auto"
        self.put("Quiet Bay")
        self.runs(WEEK_S + 60)
        fresh = self.week.fresh

        def off_meanwhile():
            self.stage = "off"
            return fresh()
        self.week.fresh = off_meanwhile
        self.week.tick()
        self.assertEqual((self.offload.asked, self.row()["state"]), ([], "listed"))
        self.week.tick()
        self.assertEqual((self.offload.asked, self.row()["state"], self.row()["said"]), ([], "off", "the AI was turned off"))

    def test_with_the_ai_off_only_the_owners_own_lines_are_there(self):
        self.put("Quiet Bay")
        self.week.add(self.titles["plex://Old Harbour"].folder)
        t = self.titles["plex://Example Film"]
        self.week.ask({"guid": t.guid, "folder": t.folder, "title": t.title, "units": 1, "why": "x", "codes": []})
        self.stage = "off"
        view = self.week.view()
        self.assertEqual((view["stage"], [r["title"] for r in view["leaving"]], view["asked"]), ("off", ["Old Harbour"], []))
        with self.assertRaisesRegex(Conflict, "nothing leaves"):
            self.yes()
        self.looks = 0
        self.week.tick()
        self.stage = "auto"
        self.week.tick()
        self.runs(EARLY_S + 60)
        self.week.tick()
        self.assertEqual(self.states(), {"Quiet Bay": "off", "Old Harbour": "agreed", "Example Film": "off"}, "what the AI had listed is over")
        self.assertEqual([b["folder"] for b in self.offload.asked], [self.titles["plex://Old Harbour"].folder])

    def test_the_owners_own_line_takes_their_yes_at_every_stage(self):
        for n, (name, stage) in enumerate({"Quiet Bay": "off", "Old Harbour": "paper", "Example Film": "ask"}.items(), 1):
            self.stage = stage
            self.week.add(self.titles["plex://" + name].folder)
            self.week.tick()
            self.assertEqual((self.row(name)["state"], len(self.offload.asked)), ("listed", n - 1), "it waits for the owner's yes")
            self.assertEqual(self.yes(name)["state"], "agreed")
            self.assertEqual((len(self.offload.asked), self.offload.asked[-1]["by"]), (n, "you"))

    def test_the_switch_to_auto_starts_the_week_anew(self):
        """On paper nothing could go, so nobody had a reason to say no."""
        for before in ("paper", "ask"):
            for waits, whole in (("", WEEK_S), ("C", EARLY_S)):
                with self.subTest(before + waits):
                    self.setUp()
                    self.stage = before
                    self.put("Quiet Bay", waits=waits)
                    self.week.tick()
                    self.runs(6 * DAY)
                    self.stage = "auto"
                    self.assertEqual(self.week.view()["leaving"][0]["due"], self.now + whole, "and the owner reads the new day at once")
                    self.week.tick()
                    self.runs(whole - 60)
                    self.week = self.make()
                    self.week.tick()
                    self.assertEqual((self.row()["state"], self.offload.asked), ("listed", []))
                    self.runs(120)
                    self.week.tick()
                    self.assertEqual(self.row()["state"], "agreed")

    def test_each_switch_to_auto_counts(self):
        self.stage = "auto"
        self.put("Quiet Bay")
        self.runs(6 * DAY)
        self.week.tick()
        self.stage = "ask"
        self.week.tick()
        self.stage = "auto"
        self.week.tick()
        self.assertEqual(self.row()["due"], self.now + WEEK_S)

    def test_a_line_that_goes_later_anyway_keeps_its_day(self):
        self.stage = "ask"
        self.put("Quiet Bay", "Old Harbour")
        self.store.decider_week_set(self.row()["id"], due=self.now + 9 * DAY)
        self.stage = "auto"
        self.runs(60)
        self.week.tick()
        self.assertEqual((self.row()["due"], self.row("Old Harbour")["due"]), (NOW + 9 * DAY, self.now + WEEK_S))

    def test_a_week_is_one_in_which_the_service_ran(self):
        self.stage = "auto"
        self.put("Quiet Bay")
        self.week.tick()
        self.runs(DAY)
        left = self.row()["due"] - self.now
        for away in (8 * DAY, 3601):
            self.now += away
            self.week = self.make()
            self.week.tick()
            self.assertEqual((self.row()["state"], self.row()["due"] - self.now), ("listed", left))
        self.now += 3600
        self.week.tick()
        self.assertEqual(self.row()["due"] - self.now, left - 3600)

    def test_a_clock_that_jumps(self):
        self.stage = "auto"
        self.put("Quiet Bay")
        self.week.tick()
        self.now += 8 * DAY
        self.week.tick()
        due = self.row()["due"]
        self.now -= 8 * DAY
        self.week.tick()
        self.assertEqual((self.row()["state"], self.row()["due"]), ("listed", due), "never earlier")

    def test_a_clock_that_was_not_set(self):
        self.stage = "auto"
        self.put("Quiet Bay")
        self.week.tick()
        right, left, self.now = self.now, WEEK_S, 60
        self.week = self.make()
        self.put("Old Harbour")
        self.now += 8 * DAY
        self.week.tick()
        self.assertEqual(self.states(), {"Quiet Bay": "listed", "Old Harbour": "listed"}, "it is nobody's day")
        self.now = right + 600
        self.week.tick()
        self.assertEqual({r["title"]: r["due"] - self.now for r in self.week.rows()}, {"Quiet Bay": left, "Old Harbour": left})

    def test_a_restart_with_the_ai_on_paper_keeps_the_owners_yes_to_their_own_line_only(self, stage="paper"):
        self.put("Quiet Bay")
        self.week.add(self.titles["plex://Old Harbour"].folder)
        for name in ("Quiet Bay", "Old Harbour"):
            self.yes(name)
        self.unheard()                                                         # of either
        self.offload.asked, self.stage = [], stage
        self.week = self.make()
        self.week.tick()
        self.assertEqual(self.states(), {"Quiet Bay": "off", "Old Harbour": "agreed"})
        self.assertEqual([b["folder"] for b in self.offload.asked], [self.titles["plex://Old Harbour"].folder])

    def test_a_restart_with_the_ai_off_does_so_too(self):
        self.test_a_restart_with_the_ai_on_paper_keeps_the_owners_yes_to_their_own_line_only("off")

    def test_with_nothing_on_the_list_plex_is_left_alone(self):
        self.stage, naps = "off", []

        def nap(s):
            naps.append(s)
            self.now += s
            if len(naps) == 5:
                raise KeyboardInterrupt
        self.week.add(self.titles["plex://Old Harbour"].folder)
        self.looks = 0
        with self.assertRaises(KeyboardInterrupt):
            self.week.run(nap)
        self.assertEqual((self.looks, naps), (0, [60] * 5), "nor for the owner's own line, before a day is over")

    def test_its_thread_outlives_a_bad_minute(self):
        def nap(s):
            raise KeyboardInterrupt
        with mock.patch.object(self.week, "tick", side_effect=OSError("Quiet Bay")), self.assertRaises(KeyboardInterrupt):
            self.week.run(nap)
        self.assertEqual(self.said, ["decider: the week's list failed (OSError)"], "without the words, which could hold a title")

    def test_with_the_decider_off_a_yes_that_was_given_still_ends(self):
        self.put("Quiet Bay", "Old Harbour")
        folder = self.yes()["folder"]
        self.stage = "off"
        self.offload.jobs[folder]["state"] = "offloaded"
        self.runs(WEEK_S + 60)
        self.week.tick()
        self.assertEqual(self.states(), {"Quiet Bay": "gone", "Old Harbour": "off"})


if __name__ == "__main__":
    unittest.main()
