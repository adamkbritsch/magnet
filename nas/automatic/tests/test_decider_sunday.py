"""Sunday night: when the AI is asked what may leave, what of its answers counts, and that nothing leaves from here (made-up titles)."""
import json
import os
import random
import shutil
import tempfile
import threading
import time
import types
import unittest
from datetime import date, datetime, timedelta, timezone

from automatic.decider.ask import Asker
from automatic.decider.clock import OwnerClock
from automatic.decider.connect import Connection, KeyFile, save
from automatic.decider.facts import Facts, NotKnown, Own
from automatic.decider.stays import Around
from automatic.decider.styles import Fault, Reply
from automatic.decider.sunday import ChooseJob
from automatic.decider.week import Week
from automatic.store import Store
from test_decider_choose_page import A, B, DAY, FULL, GB, NOW, film, own, volume

SUNDAY = "2027-03-14"
COMFORT = {"times": 3, "last": 200}             # played three times, the last time within a year


class AI:
    """Picks titles by name: wants = {a part of the form: [titles]}, the same for every page, or one such dict for each question."""

    def __init__(self, test):
        self.test, self.asked, self.wants, self.answers = test, [], {}, []

    def send(self, conn, key, system, page, form, timeout):
        lists = {}
        for part in page.split("\n# ")[1:]:
            lines = part.strip().split("\n\n")[1].split("\n")
            if lines[0].startswith("id | "):
                lists[part.split("\n")[0]] = {line.split(" | ")[1]: int(line.split(" | ")[0]) for line in lines[1:]}
        self.asked.append({"page": page, "form": form, "lists": {head: set(titles) for head, titles in lists.items()}, "at": self.test.now})
        how = self.answers.pop(0) if self.answers else "good"
        self.test.now += 5
        if how != "good":
            if isinstance(how, Fault):
                raise how
            return Reply(how, "", 100, 20), 5
        wants = self.wants.pop(0) if isinstance(self.wants, list) else self.wants
        answer = {k: "" if part["type"] == "string" else [] for k, part in form["properties"].items()}
        ids = {title: i for titles in lists.values() for title, i in titles.items()}
        for lever in answer:
            if form["properties"][lever]["type"] == "array":
                code = form["properties"][lever]["items"]["properties"]["codes"]["items"]["enum"]
                answer[lever] = [{"title": t, "id": ids[t], **({"weeks": 8} if lever == "keep_longer" else {}), "why": f"About {t}.", "codes": code[:1]}
                                 for t in wants.get(lever, ()) if t in ids]
        return Reply(json.dumps(answer), "", 100, 20), 5


class Plans:
    """The offload's plan for a folder; refuses the ones named."""

    def __init__(self):
        self.no, self.sizes, self.trash = set(), {}, {}

    def rows(self):
        return []

    def holds(self, listed):
        return self.trash

    def came_home(self):
        return []

    def ask(self, body):
        if body.get("confirm"):
            raise AssertionError("nothing may leave from here")
        folder, no = body["folder"], body["folder"].split("/")[-1] in self.no
        return {"folder": folder, "title": folder.split("/")[-1], "state": "refused" if no else "plan", "why": ["it has no working link"] if no else [],
                "files": [{"path": folder + "/a.mkv", "size": self.sizes.get(folder, 30 * GB)}]}


class Night(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)
        self.store = Store(os.path.join(self.tmp, "automatic.db"))
        self.addCleanup(self.store.close)
        save(self.store, Connection("c1", "openai", "http://127.0.0.1:9", "made-up-1", True))
        self.ai, self.plans, self.lines, self.why_not, self.stage, self.words = AI(self), Plans(), [], "", "paper", ["2027-01-01: \"ships\""]
        self.around, self.expected, self.volumes, self.looks = {}, [], [volume(over=50)], 0
        self.has(film("Quiet Bay"), film("Old Harbour"), film("Example Film"))
        self.at(SUNDAY, "04:30")
        self.job = self.make()

    def has(self, *titles):
        self.titles = {t.guid: t for t in titles}
        self.plans.sizes = {t.folder: t.bytes for t in titles}

    def make(self):
        clock = OwnerClock("", lambda: self.now)
        self.week = Week(self.store, clock, self.plans, self.fresh, lambda: self.stage, self.lines.append)
        surroundings = type("Fresh", (), {"__call__": lambda _: self.fresh(), "ahead": lambda _, facts: {A: 7}, "whole": lambda _, t: t})()
        goals = types.SimpleNamespace(volumes=lambda: list(self.volumes), expect=self.expected.append)
        return ChooseJob(self.store, Asker(self.store, KeyFile(self.tmp), clock, self.lines.append, send=self.ai.send), clock, surroundings, goals, self.week,
                         lambda: (self.words, ["Films: 3."], [], {}), lambda: self.why_not, self.lines.append, private=self.tmp, rng=random.Random(4))

    def fresh(self):
        self.looks += 1
        if self.titles is None:
            raise NotKnown("Plex gave no answer")
        today, tags = datetime.fromtimestamp(self.now, timezone.utc).date(), {}
        for t in self.store.tags():
            if not t["ended"]:
                tags.setdefault(t["guid"], []).append((t["reason"], t["until"]))
        titles = {g: t.__class__(**{**t.__dict__, "tags": tuple(tags.get(g, t.tags))}) for g, t in self.titles.items()}
        return Facts(self.now, titles, Own(1, 0, {}, {}, (("Kestrel", 2019, "movie", ("drama",), "4x"),))), Around(self.now, today, **self.around)

    def at(self, day, hhmm):
        self.now = datetime.fromisoformat(f"{day}T{hhmm}:00+00:00").timestamp()

    def turn(self, day=None, hhmm="04:30"):
        """What the thread does each minute."""
        if day:
            self.at(day, hhmm)
        self.week.tick()
        self.job.tick()

    def listed(self, state="listed"):
        return [(r["title"], r["waits"]) for r in self.week.rows() if r["state"] == state]

    def ended(self):
        for _ in range(500):
            if not self.job.running:
                return
            time.sleep(0.01)
        self.fail("it didn't end")

    def notice(self):
        return ((self.store.get("attention.posted") or {}).get("decider-room") or {}).get("detail")


class When(Night):
    def test_when_the_message_may_come(self):
        """decider/writing.py waits until nothing more is asked here."""
        self.assertFalse(self.job.settled())
        self.ai.answers = [Fault("later", "it is busy")]
        self.turn(SUNDAY, "04:30")
        self.assertFalse(self.job.settled(), "it is tried again")
        self.turn(SUNDAY, "05:05")
        self.assertTrue(self.job.settled())
        self.at("2027-03-21", "04:05")
        self.assertFalse(self.job.settled())
        self.stage = "off"
        self.assertTrue(self.job.settled())
        self.assertFalse(self.week.asks())
        t = self.titles[next(iter(self.titles))]
        self.week.ask({"guid": t.guid, "folder": t.folder, "title": t.title, "units": 1, "why": "x", "codes": []})
        self.assertTrue(self.week.asks())

    def test_it_runs_once_on_a_sunday_and_after_a_restart(self):
        self.ai.wants = {"let_go": ["Quiet Bay", "Old Harbour"]}
        self.turn(SUNDAY, "04:29")
        self.assertEqual(self.ai.asked, [])
        self.turn(SUNDAY, "04:30")
        self.assertEqual((len(self.ai.asked), self.listed()), (3, [("Quiet Bay", ""), ("Old Harbour", "")]))
        self.turn()
        self.job = self.make()
        self.turn()
        self.turn("2027-03-15")
        self.turn("2027-03-20")
        self.assertEqual(len(self.ai.asked), 3)
        self.turn("2027-03-21")
        self.assertEqual(len(self.ai.asked), 6)

    def test_last_weeks_list_is_settled_before_the_new_one_is_made(self):
        self.ai.wants = {"let_go": ["Quiet Bay", "Old Harbour"]}
        self.turn(SUNDAY, "06:00")                          # it began late
        self.turn("2027-03-21", "04:30")
        self.assertEqual(self.ai.asked[-1]["lists"]["May go"], {"Quiet Bay", "Old Harbour", "Example Film"})
        self.assertEqual([r["state"] for r in self.week.rows()], ["off", "off", "listed", "listed"])

    def test_one_that_was_missed_is_made_up_for_the_next_night(self):
        self.turn("2027-03-16", "10:00")
        self.assertEqual(self.ai.asked, [])
        self.turn("2027-03-17", "04:30")
        self.assertEqual(len(self.ai.asked), 3)

    def test_it_waits_while_the_ai_is_away_until_ten(self):
        self.why_not = "its test hasn't passed"
        self.turn(SUNDAY, "04:30")
        self.why_not = ""
        self.turn(SUNDAY, "04:59")
        self.assertEqual((self.ai.asked, self.job.status()["last"]["result"]), ([], "its test hasn't passed"))
        self.turn(SUNDAY, "05:00")
        self.assertEqual(len(self.ai.asked), 3)

    def test_a_fault_is_tried_again_and_so_is_plex_without_an_answer(self):
        self.ai.answers = ["good", Fault("later", "it can't be reached", 503)]
        self.ai.wants = {"let_go": ["Quiet Bay"]}
        self.turn(SUNDAY, "04:30")
        self.assertEqual((self.listed(), self.job.status()["last"]["result"]), ([], "it can't be reached"))
        titles, self.titles = self.titles, None
        self.turn(SUNDAY, "05:01")
        self.assertEqual((len(self.ai.asked), self.job.status()["last"]["result"]), (2, "Plex gave no answer"))
        self.titles = titles
        self.turn(SUNDAY, "05:32")
        self.assertEqual((len(self.ai.asked), self.listed()), (5, [("Quiet Bay", "")]))

    def test_a_crash_asks_nothing_twice_that_night(self):
        self.titles["plex://Quiet Bay"] = None                      # anything that breaks
        with self.assertRaises(AttributeError):
            self.turn(SUNDAY, "04:30")
        self.assertEqual(self.job.status()["last"]["result"], "it broke off")
        looks = self.looks
        self.turn(SUNDAY, "05:30")
        self.assertEqual(self.looks, looks)

    def test_switched_off_asks_nothing(self):
        self.stage = "off"
        self.turn(SUNDAY, "04:30")
        self.assertEqual((self.ai.asked, self.looks), ([], 0))

    def test_when_it_comes_next(self):
        nexts = []
        for day, hhmm in ((SUNDAY, "03:00"), (SUNDAY, "11:00")):
            self.at(day, hhmm)
            nexts.append(self.job.status()["next"])
        self.turn(SUNDAY, "04:30")
        self.assertEqual([*nexts, self.job.status()["next"]], [SUNDAY, "2027-03-15", "2027-03-21"])


class ThePage(Night):
    def test_three_requests_about_the_same_titles_in_another_order(self):
        self.turn()
        self.assertEqual({frozenset(a["lists"]["May go"]) for a in self.ai.asked}, {frozenset({"Quiet Bay", "Old Harbour", "Example Film"})})
        self.assertEqual(len({a["page"].split("# May go")[1] for a in self.ai.asked}), 3)
        page = self.ai.asked[0]["page"]
        for part in ("Sunday, 14 March 2027. Spring.", "- 2027-01-01: \"ships\"", "- Films: 3.", "Up to 50 GB may leave this week.", "Kestrel | 2019 | film"):
            self.assertIn(part, page)
        self.assertEqual(self.expected, [{A: 7}])

    def test_nothing_of_the_rows_is_on_it(self):
        self.turn()
        self.assertNotIn("Tonight's list", self.ai.asked[0]["page"])
        self.assertNotIn("/queue", self.ai.asked[0]["page"])

    def test_what_is_on_the_list_already_is_not_asked_about(self):
        self.ai.wants = {"let_go": ["Quiet Bay"]}
        self.turn()
        self.assertEqual(self.job.start(), "")
        self.ended()
        self.assertEqual(self.ai.asked[-1]["lists"]["May go"], {"Old Harbour", "Example Film"})
        self.assertIn("A | 90% | 90% | 0 GB | 20 GB", self.ai.asked[-1]["page"], "30 of the 50 GB are on their way out")



class WhatCounts(Night):
    def test_picks_go_down_the_list_until_the_room_is_there(self):
        self.ai.wants = {"let_go": ["Example Film", "Quiet Bay", "Old Harbour"]}
        self.turn()
        self.assertEqual(self.listed(), [("Example Film", ""), ("Quiet Bay", "")])
        self.assertEqual(self.week.rows()[0]["why"], "About Example Film.")

    def test_no_more_than_the_week_may_have(self):
        self.volumes = [volume(over=900)]
        self.has(*(film(f"Quiet Bay {n}", bytes=200 * GB) for n in range(4)))
        self.ai.wants = {"let_go": [f"Quiet Bay {n}" for n in range(4)]}
        self.turn()
        self.assertEqual(len(self.listed()), 2)
        self.job.start()
        self.ended()
        self.assertIn("Up to 100 GB may leave this week.", self.ai.asked[-1]["page"])
        self.assertEqual(len(self.listed()), 2)

    def test_two_of_the_three_answers_must_have_it(self):
        self.ai.wants = [{"let_go": ["Quiet Bay", "Old Harbour"]}, {"let_go": ["Example Film", "Quiet Bay"]}, {"let_go": ["Quiet Bay"]}]
        self.turn()
        self.assertEqual(self.listed(), [("Quiet Bay", "")])

    def test_two_good_answers_are_enough_and_one_is_not(self):
        self.ai.wants, self.ai.answers = {"let_go": ["Quiet Bay"]}, ["no JSON", "none either"]
        self.turn()
        self.assertEqual(self.listed(), [("Quiet Bay", "")])
        self.ai.answers = ["no JSON"] * 4
        self.turn("2027-03-21")
        self.assertEqual((self.listed(), self.job.status()["last"]["result"]), ([], "too few answers could be used"))
        asked = len(self.ai.asked)
        self.turn("2027-03-21", "06:00")
        self.assertEqual(len(self.ai.asked), asked, "the same night it would only be the same")
        self.turn("2027-03-22")
        self.assertEqual(len(self.ai.asked), asked + 3)

    def test_on_paper_keep_longer_is_only_shown(self):
        """The mark would be real: it goes into the title's .nfo file, and holds for weeks."""
        self.ai.wants = {"keep_longer": ["Quiet Bay"], "let_go": ["Example Film"]}
        self.turn()
        until = (date(2027, 3, 14) + timedelta(weeks=8)).isoformat()
        self.assertEqual((self.store.tags(), self.listed()), ([], [("Example Film", "")]))
        quiet = self.titles["plex://Quiet Bay"]
        self.assertEqual(self.week.view()["keep_longer"], [{"guid": quiet.guid, "folder": quiet.folder, "title": "Quiet Bay", "weeks": 8, "until": until,
                                                            "why": "About Quiet Bay."}])
        for stage in ("off", "ask", "auto"):
            self.stage = stage
            self.assertEqual(self.week.view()["keep_longer"], [], "what was only tried says nothing there")

    def test_on_paper_the_next_run_shows_its_own(self):
        self.ai.wants = {"keep_longer": ["Quiet Bay"]}
        self.turn()
        self.ai.wants = {}
        self.turn("2027-03-21")
        self.assertEqual(self.week.view()["keep_longer"], [])

    def test_past_paper_keep_longer_is_real(self):
        self.stage, self.ai.wants = "ask", {"keep_longer": ["Quiet Bay"]}
        self.turn()
        self.assertEqual(([(t["guid"], t["reason"], t["by"]) for t in self.store.tags()], self.week.view()["keep_longer"]), ([("plex://Quiet Bay", "longer", "ai")], []))

    def test_keep_longer_only_ever_adds_time(self):
        self.stage = "ask"
        self.ai.wants = {"keep_longer": ["Quiet Bay", "Old Harbour"]}
        self.store.tag_put("plex://Old Harbour", "longer", SUNDAY, "2027-08-01", "ai")
        self.store.tag_end("plex://Old Harbour", "longer", self.now)        # over: it counts no more
        self.turn()
        eight = (date(2027, 3, 14) + timedelta(weeks=8)).isoformat()
        self.assertEqual({t["guid"]: (t["until"], t["by"]) for t in self.store.tags()}, {"plex://Quiet Bay": (eight, "ai"), "plex://Old Harbour": (eight, "ai")})
        self.store.tag_put("plex://Quiet Bay", "longer", SUNDAY, "2027-08-01", "ai")
        self.job._keep({"guid": "plex://Quiet Bay", "weeks": 2})
        self.assertIn("2027-08-01", [t["until"] for t in self.store.tags()])

    def test_what_the_plain_rule_would_have_picked_is_kept(self):
        self.ai.wants = {"let_go": ["Example Film"]}
        self.has(film("Quiet Bay", last=900), film("Old Harbour", last=900), film("Example Film", last=200))
        self.turn()
        night, = self.store.decider_orders(SUNDAY)
        self.assertEqual((night["row"], [title for _, title, _ in night["plain"]], night["ordered"]), ("leave", ["Quiet Bay", "Old Harbour"], ["plex://Example Film"]))

    def test_one_question_about_a_title_that_stays_but_not_on_paper(self):
        self.has(film("Quiet Bay"), film("Old Harbour", last=900, tags=(("keeping", ""),), bytes=200 * GB))
        self.ai.wants = {"ask_about": ["Old Harbour"]}
        self.turn()
        self.assertEqual(self.ai.asked[0]["lists"], {"May go": {"Quiet Bay"}, "Staying": {"Old Harbour"}})
        self.assertEqual(self.week.rows(), [], "no yes could do anything there")
        self.stage = "ask"
        self.turn("2027-03-21")
        self.assertEqual(self.listed("asked"), [("Old Harbour", "A")])


class NearlyFull(Night):
    """A volume over 95%: 1,060 GB over its goal of 90% is 60 over that."""

    def setUp(self):
        super().setUp()
        self.volumes = [volume(over=1060), volume("B", B, over=50)]

    def test_what_brings_it_under_again_waits_a_day_only(self):
        self.ai.wants = {"let_go": ["Example Film", "Quiet Bay", "Old Harbour"]}
        self.turn()
        self.assertEqual(self.listed(), [("Example Film", "C"), ("Quiet Bay", "C"), ("Old Harbour", "")])
        self.assertEqual(len(self.ai.asked), 3)

    def test_it_is_asked_about_on_any_night_for_letting_go_only(self):
        self.volumes = [volume(over=50)]
        self.turn()
        self.volumes = [volume(over=1030), volume("B", B, over=50)]
        self.ai.wants = {"let_go": ["Quiet Bay", "Old Harbour"]}
        self.turn("2027-03-16")
        self.assertEqual(self.listed(), [("Quiet Bay", "C")])
        page, form = self.ai.asked[-1]["page"], self.ai.asked[-1]["form"]
        self.assertEqual(set(form["properties"]), {"what_matters", "let_go", "note"})
        self.assertNotIn("\nB | ", page)
        self.turn("2027-03-16", "05:30")
        self.assertEqual(len(self.ai.asked), 6, "once a night")

    def test_a_second_question_with_the_titles_whose_rules_give_way(self):
        self.volumes = [volume(over=1060)]
        self.has(film("Quiet Bay"), film("Old Harbour", bytes=40 * GB, **COMFORT))
        self.ai.wants = {"let_go": ["Quiet Bay", "Old Harbour"]}
        self.turn()
        self.assertEqual(self.ai.asked[0]["lists"], {"May go": {"Quiet Bay"}})
        self.assertEqual(self.ai.asked[3]["lists"], {"Protected": {"Old Harbour"}})
        self.assertIn("This shelf is nearly full. Your first picks are already counted.", self.ai.asked[3]["page"])
        self.assertIn("A | 95% | 95% | 0 GB | 30 GB", self.ai.asked[3]["page"])
        self.assertEqual((self.listed(), [r["early"] for r in self.week.rows()]), ([("Quiet Bay", "C"), ("Old Harbour", "C")], [False, True]))
        self.assertIsNone(self.notice())

    def test_it_asks_again_about_the_rest_three_times_at_most(self):
        self.volumes = [volume(over=1500)]
        self.has(*(film(f"Quiet Bay {n}", **COMFORT) for n in range(6)))
        self.ai.wants = [{"let_go": [f"Quiet Bay {n // 3}"]} for n in range(18)]
        self.turn()
        self.assertEqual([len(a["lists"]["Protected"]) for a in self.ai.asked[::3]], [6, 5, 4])
        self.assertEqual(self.notice(), "Disk1 is 98% full, and what may leave there isn't enough.")

    def test_it_stops_as_soon_as_an_answer_brings_nothing(self):
        self.has(film("Quiet Bay", **COMFORT), film("Old Harbour", **COMFORT))
        self.turn()
        self.assertEqual(len(self.ai.asked), 3)

    def test_a_title_kept_longer_a_moment_ago_shows_its_rule(self):
        self.ai.wants = {"keep_longer": ["Quiet Bay"], "let_go": ["Example Film"]}
        self.turn()
        self.assertEqual(self.ai.asked[3]["lists"], {"May go": {"Old Harbour"}, "Protected": {"Quiet Bay"}})
        self.assertIn("you kept it longer, until 9 May", self.ai.asked[3]["page"])

    def test_one_the_offload_refuses_frees_nothing(self):
        self.plans.no = {"Quiet Bay (2019)"}
        self.ai.wants = {"let_go": ["Quiet Bay", "Old Harbour", "Example Film"]}
        self.turn()
        self.assertEqual((self.listed(), self.listed("refused")), ([("Old Harbour", "C"), ("Example Film", "C")], [("Quiet Bay", "C")]))


class InTheTrash(Night):
    """What is in the Trash still fills its volume for thirty days: nothing more leaves for the same room."""

    def test_the_next_sunday_picks_nothing_more(self):
        self.volumes, self.plans.trash = [volume(over=50)], {A: 50 * GB}
        self.ai.wants = {"let_go": ["Quiet Bay", "Old Harbour"]}
        self.turn()
        self.assertEqual((self.ai.asked, self.listed(), self.notice()), ([], [], None))
        self.assertEqual(self.job.status()["last"]["result"], "every volume has its room")

    def test_only_what_is_still_missing(self):
        self.volumes, self.plans.trash = [volume(over=50)], {A: 30 * GB, B: 900 * GB}
        self.ai.wants = {"let_go": ["Quiet Bay", "Old Harbour"]}
        self.turn()
        self.assertEqual(self.listed(), [("Quiet Bay", "")])

    def test_on_other_nights(self):
        self.volumes = [volume(over=0, room=50)]
        self.turn()
        self.volumes, self.plans.trash = [volume(over=1060)], {A: 80 * GB}
        self.turn("2027-03-16")
        self.assertEqual(self.ai.asked, [])

    def test_by_hand_for_one_volume(self):
        self.volumes, self.plans.trash = [volume(over=50)], {A: 50 * GB}
        self.assertEqual(self.job.start(A), "there is room on it")

    def test_by_hand_for_one_that_only_the_trash_keeps_full(self):
        self.volumes, self.plans.trash = [volume(over=1060)], {A: 1100 * GB}
        self.assertEqual(self.job.start(A), "1,100 GB of it is in the Trash: delete it there to make room now")
        self.assertEqual(self.ai.asked, [])

    def test_a_volume_that_only_the_trash_keeps_full(self):
        self.volumes, self.plans.trash = [volume(over=1060)], {A: 1100 * GB}
        self.turn()
        self.assertEqual((self.ai.asked, self.notice()), ([], "Disk1 is 95% full, and 1,100 GB of that is in the Trash. Delete it there to make room now."))

    def test_the_notice_says_how_full_it_is(self):
        self.volumes, self.plans.trash = [volume(over=1500)], {A: 100 * GB}
        self.turn()
        self.assertEqual(self.notice(), "Disk1 is 98% full, and what may leave there isn't enough.")
        self.why_not = "no AI is connected"
        self.turn("2027-03-16")
        self.assertEqual(self.notice(), "Disk1 is 98% full, and the AI can't be asked what may leave: no AI is connected.")


class Notices(Night):
    def test_nothing_is_picked_without_the_ai(self):
        self.volumes, self.why_not = [volume(over=1060)], "no AI is connected"
        self.turn()
        self.assertEqual((self.week.rows(), self.notice()), ([], "Disk1 is 95% full, and the AI can't be asked what may leave: no AI is connected."))
        at = self.store.get("attention.posted")["decider-room"]["at"]
        self.turn(SUNDAY, "05:01")
        self.assertEqual(self.store.get("attention.posted")["decider-room"]["at"], at, "one, not one every half an hour")

    def test_everything_stays(self):
        self.has(own("Quiet Bay"))
        self.turn()
        self.assertEqual((self.ai.asked, self.notice()), ([], "Disk1 is over its goal of 90%, and every title there stays."))
        self.volumes = [volume(over=0, room=50)]
        self.turn("2027-03-21")
        self.assertIsNone(self.notice())

    def test_with_room_everywhere_nothing_is_asked(self):
        self.volumes = [volume(over=0, room=50)]
        self.turn()
        self.assertEqual((self.ai.asked, self.job.status()["last"]["result"]), ([], "every volume has its room"))


class ByHand(Night):
    def test_make_room_now_is_the_same_page_for_one_volume(self):
        self.volumes = FULL
        self.has(film("Quiet Bay"), film("Old Harbour", disk="/queue/Disk3"))
        self.ai.wants = {"let_go": ["Quiet Bay", "Old Harbour"]}
        self.at("2027-03-17", "15:00")
        self.assertEqual(self.job.start("/queue/Disk3"), "")
        self.ended()
        self.assertEqual((self.ai.asked[0]["lists"], set(self.ai.asked[0]["form"]["properties"])), ({"May go": {"Old Harbour"}}, {"what_matters", "let_go", "note"}))
        self.assertEqual(self.listed(), [("Old Harbour", "")])
        self.assertEqual(self.job.status()["by_hand"]["result"], "1 on the list")
        self.turn("2027-03-18")
        self.assertEqual(len(self.ai.asked), 6, "the week's own run comes all the same")

    def test_it_says_why_not(self):
        self.volumes = FULL
        self.assertEqual(self.job.start(B), "there is room on it")
        with self.assertRaises(ValueError):
            self.job.start("/queue/Disk9")
        self.why_not = "no AI is connected"
        self.assertEqual(self.job.start(), "no AI is connected")
        self.why_not, wait = "", threading.Event()
        send, self.ai.send = self.ai.send, None
        self.job.asker.send = lambda *a: (wait.wait(5), send(*a))[1]
        self.assertEqual((self.job.start(), self.job.start()), ("", "it is being asked already"))
        wait.set()
        self.ended()
        self.stage = "off"
        self.assertEqual(self.job.start(), "choosing what may leave is switched off")

    def test_a_fault_is_said(self):
        self.ai.answers = [Fault("later", "it can't be reached", 503)]
        self.assertEqual(self.job.start(), "")
        self.ended()
        self.assertEqual(self.job.status()["by_hand"]["result"], "it can't be reached")


if __name__ == "__main__":
    unittest.main()
