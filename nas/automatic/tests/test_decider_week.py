"""The week's list: what may leave, the owner's yes and no, and what happens by itself (made-up titles)."""
import os
import shutil
import tempfile
import unittest
from datetime import date

from automatic.decider.clock import OwnerClock
from automatic.decider.facts import Facts, NotKnown, Unit
from automatic.decider.service import Conflict
from automatic.decider.stays import Around, why
from automatic.decider.week import DAY, EARLY_S, WEEK_S, Week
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


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)
        self.store = Store(os.path.join(self.tmp, "s.db"))
        self.now, self.stage, self.said, self.looks = NOW, "ask", [], 0
        self.titles = {t.guid: t for t in (film("Quiet Bay"), film("Old Harbour"), film("Example Film"))}
        self.offload, self.around = Offload(self), {}
        self.week = self.make()

    def make(self):
        return Week(self.store, OwnerClock("", lambda: self.now), self.offload, self.fresh, lambda: self.stage, self.said.append)

    def fresh(self):
        self.looks += 1
        if self.titles is None:
            raise NotKnown("Plex gave no answer")
        tags = {}
        for t in self.store.tags():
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

    def yes(self, name="Quiet Bay", files=None):
        row = self.row(name)
        return self.week.yes(row["id"], row["files"] if files is None else files)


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
        self.offload.no[folder] = "no link brings back all of it"
        self.put("Quiet Bay")
        self.assertEqual((self.row()["state"], self.row()["said"]), ("refused", "no link brings back all of it"))

    def test_a_title_that_is_on_the_list_keeps_its_line(self):
        self.put("Quiet Bay")
        self.put("Quiet Bay", "Old Harbour")
        self.assertEqual([r["title"] for r in self.week.rows()], ["Quiet Bay", "Old Harbour"])

    def test_by_his_own_hand(self):
        folder = self.titles["plex://Quiet Bay"].folder
        self.change("Quiet Bay", own_last=NOW - 9 * DAY, last=NOW - 9 * DAY)
        row = self.week.add(folder)
        self.assertEqual((row["by"], row["state"]), ("you", "listed"), "he played it lately, and he asks for it himself")

    def test_his_own_hand_is_no_way_past_a_title_that_stays(self):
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
    def test_his_yes_offloads_right_away_with_those_files(self):
        self.put("Quiet Bay")
        row = self.yes()
        self.assertEqual(self.offload.asked, [{"folder": row["folder"], "confirm": True, "files": row["files"]}], "no title: this one doesn't stay")
        self.assertEqual(row["state"], "agreed")

    def test_paper_only_tries_things_out(self):
        self.stage = "paper"
        self.put("Quiet Bay")
        with self.assertRaisesRegex(Conflict, "nothing leaves"):
            self.yes()
        self.now += 9 * DAY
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

    def test_he_played_it_after_it_was_listed(self):
        self.put("Quiet Bay")
        self.change("Quiet Bay", own_last=self.now, last=self.now)
        with self.assertRaisesRegex(Conflict, "played it today"):
            self.yes()
        self.assertEqual((self.offload.asked, self.row()["state"]), ([], "off"))

    def test_what_it_waits_for_still_counts_at_the_yes(self):
        self.change("Quiet Bay", own_last=NOW - 9 * DAY, last=NOW - 9 * DAY)
        self.put("Quiet Bay", waits="B")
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

    def test_an_offload_of_last_year_is_not_this_one(self):
        self.put("Quiet Bay")
        folder = self.row()["folder"]
        self.yes()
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


    def test_a_yes_taken_back_does_not_go_by_itself_a_minute_later(self):
        self.stage = "auto"
        self.put("Quiet Bay")
        self.now += WEEK_S + 60
        self.week.tick()
        self.week.take_back(self.row()["id"])
        self.week.tick()
        self.assertEqual((self.row()["state"], self.row()["due"]), ("listed", self.now + WEEK_S))

    def test_he_plays_it_between_his_yes_and_the_delete(self):
        self.put("Quiet Bay", "Old Harbour")
        for name in ("Quiet Bay", "Old Harbour"):
            self.yes(name)
        self.now += 60
        self.store.play_add(self.now, guid="plex://Quiet Bay")
        self.store.play_add(NOW - DAY, guid="plex://Old Harbour")
        self.week.tick()
        self.assertEqual((self.states(), self.row()["said"]), ({"Quiet Bay": "off", "Old Harbour": "agreed"}, "it was played"))
        self.assertEqual(self.offload.jobs[self.row()["folder"]]["state"], "cancelled")

    def test_he_keeps_it_between_his_yes_and_the_delete(self):
        self.put("Quiet Bay")
        self.yes()
        self.store.tag_put("plex://Quiet Bay", "keeping", "2027-03-14", "", "viewer")
        self.week.tick()
        self.assertEqual((self.row()["state"], self.offload.jobs[self.row()["folder"]]["state"]), ("off", "cancelled"))

    def test_what_is_being_deleted_is_not_called_off(self):
        self.put("Quiet Bay")
        self.offload.jobs[self.yes()["folder"]]["state"] = "running"
        self.store.play_add(self.now + 1, guid="plex://Quiet Bay")
        self.week.tick()
        self.assertEqual(self.row()["state"], "going")


class No(Base):
    def test_a_no_is_remembered(self):
        self.put("Quiet Bay")
        self.assertEqual(self.week.off(self.row()["id"])["state"], "off")
        facts, around = self.fresh()
        self.assertEqual([r.code for r in why(facts.titles["plex://Quiet Bay"], around, "A")], ["tag"], "it gives way to nothing")
        self.assertEqual([t["reason"] for t in self.store.tags()], ["no"])
        self.now += 57 * DAY
        facts, around = self.fresh()
        self.assertEqual(why(facts.titles["plex://Quiet Bay"], around), [], "for 8 weeks")

    def test_a_no_for_good(self):
        self.put("Quiet Bay")
        self.week.off(self.row()["id"], forever=True)
        self.now += 900 * DAY
        facts, around = self.fresh()
        self.assertEqual([r.code for r in why(facts.titles["plex://Quiet Bay"], around)], ["tag"])

    def test_a_no_after_his_yes(self):
        self.put("Quiet Bay", "Old Harbour")
        self.assertEqual(self.week.off(self.yes()["id"])["state"], "off")
        self.assertEqual(self.offload.jobs[self.row()["folder"]]["state"], "cancelled")
        other = self.yes("Old Harbour")
        self.offload.jobs[other["folder"]]["state"] = "running"
        with self.assertRaisesRegex(Conflict, "it has begun"):
            self.week.off(other["id"])
        self.assertEqual([t["guid"] for t in self.store.tags()], ["plex://Quiet Bay"], "a no that came too late is none")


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
        self.now += WEEK_S - 60
        self.week.tick()
        self.assertEqual(self.row()["state"], "listed")
        self.now += 120
        self.week.tick()
        self.assertEqual((self.row()["state"], self.offload.asked, self.store.tags()), ("off", [], []), "no answer is no yes, and no no either")

    def test_auto_waits_its_week_and_names_no_title(self):
        self.stage = "auto"
        self.put("Quiet Bay")
        self.now += WEEK_S - 60
        self.week.tick()
        self.assertEqual(self.offload.asked, [])
        self.now += 120
        self.week.tick()
        self.assertEqual((len(self.offload.asked), self.row()["state"]), (1, "agreed"))
        self.assertNotIn("title", self.offload.asked[0])

    def test_auto_lets_an_early_one_go_after_a_day(self):
        self.stage = "auto"
        self.put("Quiet Bay", waits="C")
        self.now += EARLY_S - 60
        self.week.tick()
        self.assertEqual(self.offload.asked, [], "he has a day for his no")
        self.now += 120
        self.week.tick()
        self.assertEqual(self.row()["state"], "agreed")

    def test_a_title_that_stays_is_never_agreed_to_by_itself(self):
        self.stage = "auto"
        self.put("Quiet Bay", "Old Harbour", "Example Film")
        self.store.tag_put("plex://Quiet Bay", "watching", "2027-01-01", "2099-01-01", "magnet")
        self.change("Old Harbour", pool=False)
        self.change("Example Film", own_last=self.now, last=self.now)
        self.now += WEEK_S + 60
        self.week.tick()
        self.assertEqual((self.offload.asked, set(self.states().values())), ([], {"off"}))

    def test_nothing_goes_by_itself_while_nothing_is_known(self):
        self.stage = "auto"
        self.put("Quiet Bay")
        self.now += WEEK_S + 60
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
        self.now += WEEK_S + 60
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
        self.now += DAY + 1
        self.week.tick()
        self.assertEqual((self.row()["state"], self.row()["said"]), ("off", "its links lost more than half of the people who share them"))

    def test_a_quiet_minute_asks_plex_nothing(self):
        self.put("Quiet Bay")
        self.looks = 0
        for _ in range(60):
            self.now += 60
            self.week.tick()
        self.assertEqual(self.looks, 0)

    def test_the_weeks_limit_binds_what_he_did_not_agree_to(self):
        self.stage = "auto"
        for name, gb in (("Quiet Bay", 300), ("Old Harbour", 250), ("Example Film", 150)):
            self.sized(name, gb)
        self.put("Quiet Bay", "Old Harbour", "Example Film")
        self.now += WEEK_S + 60
        self.week.tick()
        self.assertEqual(self.states(), {"Quiet Bay": "agreed", "Old Harbour": "listed", "Example Film": "agreed"}, "500 GB a week")
        self.assertEqual(self.week.spent(), (450 * GB, 2))
        self.assertEqual(self.yes("Old Harbour")["state"], "agreed", "his own yes isn't held up by it")
        self.assertEqual(self.week.spent(), (700 * GB, 3), "and it counts")
        self.now += 8 * DAY
        self.assertEqual(self.week.spent(), (0, 0))

    def test_what_makes_room_for_something_that_waits_is_not_counted(self):
        self.stage = "auto"
        self.sized("Quiet Bay", 600)
        self.put("Quiet Bay", waits="A")
        self.now += EARLY_S + 60
        self.week.tick()
        self.assertEqual((self.row()["state"], self.week.spent()), ("agreed", (0, 0)))

    def test_with_the_decider_off_a_yes_that_was_given_still_ends(self):
        self.put("Quiet Bay", "Old Harbour")
        folder = self.yes()["folder"]
        self.stage = "off"
        self.offload.jobs[folder]["state"] = "offloaded"
        self.now += WEEK_S + 60
        self.week.tick()
        self.assertEqual(self.states(), {"Quiet Bay": "gone", "Old Harbour": "off"})


if __name__ == "__main__":
    unittest.main()
