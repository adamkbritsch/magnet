"""When the AI writes to its owner, and what they do with it (made-up titles)."""
import json
import os
import random
import shutil
import tempfile
import time
import types
import unittest
from datetime import date, datetime, timedelta, timezone

from automatic.decider.ask import Asker
from automatic.decider.clock import OwnerClock
from automatic.decider.connect import Connection, KeyFile, save
from automatic.decider.known import Known
from automatic.decider.message import answers, merged
from automatic.decider.rows import STOOD
from automatic.decider.service import Conflict
from automatic.decider.styles import Fault, Reply
from automatic.decider.writing import Writing
from automatic.store import Store

SUNDAY = "2027-03-14"
ASKS = {"what_matters": "x", "send": "a question", "title": "Fewer dramas for a while?",
        "text": ["I put 40 dramas in front of you in the last 8 weeks, and you played none of them. Drama 1 was one. Shall I leave them out?"],
        "titles": [], "answers": ["Leave Them Out", "Keep Trying"]}
WESTERNS = {**ASKS, "title": "Fewer westerns?", "text": ["You played no western. Shall I leave them out?"]}
NOTHING = {**ASKS, "send": "nothing"}


class AI:
    def __init__(self, test):
        self.test, self.asked, self.answers = test, [], []

    def send(self, conn, key, system, page, form, timeout):
        self.asked.append({"system": system, "page": page, "form": form})
        self.test.now += 5
        how = self.answers.pop(0) if self.answers else ASKS
        if isinstance(how, Fault):
            raise how
        if isinstance(how, dict):
            ids = {line.split(" | ")[1]: int(line.split(" | ")[0]) for line in page.split("\n") if line[:1].isdigit() and line.count(" | ") > 3}
            how = json.dumps({**how, "titles": [ids["Drama 1"]] if "Drama 1" in ids else []})
        return Reply(how, "", 100, 20), 5


class Catalogue:
    """Its genres by the number of the title: tt1xx are dramas, tt2xx crime, tt3xx westerns."""

    def many(self, ids):
        from dataclasses import make_dataclass
        One = make_dataclass("One", ["genres"], frozen=True)
        return {i: One(({"1": "drama", "2": "crime", "3": "western"}[i[2]],)) for i in ids}


class Case(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)
        self.store = Store(os.path.join(self.tmp, "automatic.db"))
        self.addCleanup(self.store.close)
        save(self.store, Connection("c1", "openai", "http://127.0.0.1:9", "made-up-1", True))
        self.ai, self.lines, self.why_not, self.words, self.plex = AI(self), [], "", [], True
        self.settled, self.question, self.stage, self.plex_asked = True, False, "off", 0
        self.choose = types.SimpleNamespace(settled=lambda: self.settled, week=types.SimpleNamespace(asks=lambda: self.question, stage=lambda: self.stage))
        self.plays, self.titles = [], {}
        self.stood({"films": [(100 + n, f"Drama {n}") for n in range(40)] + [(200 + n, f"Crime {n}") for n in range(40)]})
        self.at(SUNDAY, "04:05")
        for n in range(6):
            self.played(200 + n, f"Crime {n}")
        self.job = self.make()

    def make(self, catalogue=Catalogue(), choose=True):
        clock = OwnerClock("", lambda: self.now)
        known = Known(catalogue)

        def played():
            if not self.plex:
                raise OSError("nobody there")
            return self.plays, known.played(self.titles)
        return Writing(self.store, Asker(self.store, KeyFile(self.tmp), clock, self.lines.append, send=self.ai.send), clock, lambda: (self.words, ["Films: 3."], [], {}),
                       played, self.ready, known, self.lines.append, choose=self.choose if choose else None, rng=random.Random(4))

    def ready(self, ask=True):
        self.plex_asked += ask
        return self.why_not

    def stood(self, rows, night="2027-03-01"):
        self.store.put(STOOD, {**(self.store.get(STOOD) or {}), night: {name: [[n, f"tt{n}", title, 2001] for n, title in some] for name, some in rows.items()}})

    def played(self, n, title, days_ago=5, guid=None):
        guid, at = guid or f"g{n}", self.now - days_ago * 86400
        self.titles[guid] = {"title": title, "year": 2001, "imdb": f"tt{n}", "kind": "movie", "minutes": 90}
        self.plays.append({"guid": guid, "kind": "movie", "at": at, "last": at + 5400, "episode_guid": "", "rating_key": str(n), "season": None,
                           "duration_s": 5400, "reached_s": 5400, "watched_s": 5400, "account_id": "1", "section": "1"})

    def at(self, day, hhmm="04:05"):
        self.now = datetime.fromisoformat(f"{day}T{hhmm}:00+00:00").timestamp()

    def turn(self, day=None, hhmm="04:05"):
        if day:
            self.at(day, hhmm)
        self.job.tick()

    def result(self):
        return (self.job.view()["last"] or {}).get("result")

    def message(self):
        return self.job.view()["message"]

    def by_hand(self):
        self.job.act({"do": "now"})
        for _ in range(500):
            if not self.job.running:
                return self.job.view()["by_hand"]["result"]
            time.sleep(0.01)
        self.fail("it didn't end")


class When(Case):
    def test_it_writes_once_on_a_sunday_when_something_stands_out(self):
        self.turn(SUNDAY, "04:04")
        self.assertEqual(self.ai.asked, [])
        self.turn(SUNDAY, "04:05")
        self.assertEqual((self.result(), len(self.ai.asked)), ("it wrote to you", 1))
        self.assertEqual({k: self.message()[k] for k in ("title", "text", "answers")}, {k: ASKS[k] for k in ("title", "text", "answers")})
        self.assertEqual(self.message()["titles"], [{"id": 101, "imdb": "tt101", "title": "Drama 1", "year": 2001, "kind": "movie"}])
        self.job = self.make()
        self.turn(SUNDAY, "09:00")
        self.assertEqual(len(self.ai.asked), 1, "a restart asks nothing twice")

    def test_not_on_another_day_and_not_after_ten(self):
        self.turn("2027-03-13")
        self.turn("2027-03-15")
        self.turn(SUNDAY, "10:00")
        self.assertEqual((self.ai.asked, self.result()), ([], None))

    def test_nothing_is_asked_when_nothing_stands_out(self):
        for n in range(3):
            self.played(100 + n, f"Drama {n}")
        self.turn()
        self.assertEqual((self.result(), self.ai.asked, self.message()), ("nothing stands out", [], None))

    def test_without_the_catalogue_nothing_stands_out(self):
        self.job = self.make(catalogue=None)
        self.turn()
        self.assertEqual((self.result(), self.ai.asked), ("nothing stands out", []))

    def test_what_stood_there_more_than_eight_weeks_ago_does_not_count(self):
        kept = self.store.get(STOOD)["2027-03-01"]
        for night, there in (("2027-01-17", 1), ("2027-01-16", 0)):
            self.store.put(STOOD, {night: kept})
            self.store.put("decider.message", None)
            self.turn(SUNDAY)
            self.assertEqual(len(self.ai.asked), there, night)
            self.job.act({"do": "close", "id": self.message()["id"]}) if there else None
            self.ai.asked.clear()

    def test_it_waits_for_choose(self):
        self.settled = False
        self.turn(SUNDAY, "04:30")
        self.assertEqual((self.ai.asked, self.result()), ([], None))
        self.settled = True
        self.turn(SUNDAY, "05:10")
        self.assertEqual(len(self.ai.asked), 1)

    def test_not_while_another_question_waits_and_that_week_is_over(self):
        self.question = True
        self.turn()
        self.question = False
        self.turn(SUNDAY, "05:00")
        self.assertEqual((self.ai.asked, self.result()), ([], "another question waits for you"))

    def test_without_choose_nothing_is_waited_for(self):
        self.settled, self.question = False, True
        self.job = self.make(choose=False)
        self.turn()
        self.assertEqual(len(self.ai.asked), 1)

    def test_not_before_the_last_one_is_answered_or_closed(self):
        self.turn()
        self.job.act({"do": "seen", "id": self.message()["id"]})
        self.turn("2027-03-21")
        self.assertEqual((len(self.ai.asked), self.result()), (1, "its last message waits for you"))

    def test_after_two_closed_ones_only_every_fourth_week(self):
        def again(day, title, n):
            self.stood({"films": [(n * 100 + i, f"{title} {i}") for i in range(45)]}, "2027-03-02")
            self.turn(day)
        self.turn()
        self.job.act({"do": "close", "id": self.message()["id"]})
        self.ai.answers = [WESTERNS]
        again("2027-03-21", "Western", 3)
        self.job.act({"do": "close", "id": self.message()["id"]})
        self.turn("2027-04-11")
        self.assertEqual((len(self.ai.asked), self.result()), (2, "you closed its last two, so it writes every fourth week only"))
        self.turn("2027-04-18")
        self.assertEqual(self.result(), "nothing stands out", "both kinds had their message; but it looked again")

    def test_one_answered_ends_that(self):
        self.turn()
        self.job.act({"do": "answer", "id": self.message()["id"], "answer": "Keep Trying"})
        for n, (closed, answer) in enumerate(((1, ""), (2, "")), 1):
            self.store.decider_message_add(at=self.now + n, night="2027-03-21", model="made-up-1", title=f"T{n}", text="[]", titles="[]", answers='["A", "B"]')
            line = self.message()["id"]
            self.job.act({"do": "answer", "id": line, "answer": "A"} if n == 2 else {"do": "close", "id": line})
        self.turn("2027-03-28")
        self.assertEqual(self.result(), "nothing stands out")

    def test_when_it_cannot_be_asked_it_is_tried_again(self):
        for how in ("connection", "plex", "fault"):
            self.store.put("decider.message", None)
            self.at(SUNDAY)
            self.why_not, self.plex = "no AI is connected" if how == "connection" else "", how != "plex"
            self.ai.answers = [Fault("later", "it is busy")] if how == "fault" else []
            self.turn()
            self.assertEqual(self.result(), {"connection": "no AI is connected", "plex": "Plex doesn't answer (OSError)", "fault": "it is busy"}[how])
            self.why_not, self.plex, asked = "", True, len(self.ai.asked)
            self.turn(SUNDAY, "04:20")
            self.assertEqual(len(self.ai.asked), asked)
            self.turn(SUNDAY, "04:40")
            self.assertEqual((len(self.ai.asked), self.result()), (asked + 1, "it wrote to you"), how)
            self.job.act({"do": "close", "id": self.message()["id"]})
            self.store._exec("DELETE FROM decider_messages")

    def test_a_break_off_is_no_second_question(self):
        self.job.viewer = lambda: 1 / 0
        with self.assertRaises(ZeroDivisionError):
            self.turn()
        self.assertEqual((self.result(), self.job.running), ("it broke off", False))
        self.job.viewer = lambda: ([], [], [], {})
        self.turn(SUNDAY, "05:00")
        self.assertEqual(self.ai.asked, [])


class Next(Case):
    def next(self):
        return self.job.view()["next"]

    def test_it_is_the_sunday_the_job_goes_by(self):
        self.at("2027-03-10", "12:00")
        self.assertEqual(self.next(), "2027-03-14T04:05:00+00:00")
        self.turn(SUNDAY, "04:04")
        self.assertEqual((self.ai.asked, self.next()), ([], "2027-03-14T04:05:00+00:00"))
        self.ai.answers = [NOTHING]
        self.turn(SUNDAY, "04:05")
        self.assertEqual((len(self.ai.asked), self.next()), (1, "2027-03-21T04:05:00+00:00"))

    def test_after_choosing_when_that_is_on(self):
        self.at("2027-03-10", "12:00")
        self.stage = "paper"
        self.assertEqual(self.next(), "2027-03-14T04:30:00+00:00")
        self.turn(SUNDAY, "04:29")
        self.assertEqual(self.ai.asked, [])
        self.turn(SUNDAY, "04:30")
        self.assertEqual(len(self.ai.asked), 1)

    def test_after_a_fault_it_is_the_next_try(self):
        self.ai.answers = [Fault("later", "it is busy")] * 2
        self.turn(SUNDAY, "04:05")
        self.assertEqual(self.next(), "2027-03-14T04:35:05+00:00", "half an hour after its answer, which took 5 seconds")
        self.turn(SUNDAY, "09:45")
        self.assertEqual(self.next(), "2027-03-21T04:05:00+00:00", "after ten it is over for this week")

    def test_there_is_none_when_it_would_ask_nothing(self):
        self.at("2027-03-10", "12:00")
        self.job.allow({"write": False})
        self.assertIsNone(self.next())
        self.job.allow({"write": True})
        self.why_not = "its test hasn't passed"
        self.assertIsNone(self.next())
        self.why_not, self.question = "", True
        self.assertIsNone(self.next())
        self.question = False
        self.assertIsNotNone(self.next())
        self.turn(SUNDAY)
        self.assertIsNone(self.next(), "its message waits")
        self.job.act({"do": "close", "id": self.message()["id"]})
        self.assertEqual(self.next(), "2027-03-21T04:05:00+00:00")

    def test_plex_may_answer_again_by_then(self):
        self.at("2027-03-10", "12:00")
        self.why_not = "Plex doesn't answer"
        self.assertEqual(self.next(), "2027-03-14T04:05:00+00:00")

    def test_no_view_waits_for_plex(self):
        self.turn()
        asked, self.plex = self.plex_asked, False
        for body in ({"do": "seen", "id": self.message()["id"]}, {"do": "close", "id": self.message()["id"]}):
            self.assertIn("next", self.job.act(body))
        self.job.allow({"write": False})
        self.assertEqual((self.job.allow({"write": True})["next"], self.next(), self.plex_asked), (*["2027-03-21T04:05:00+00:00"] * 2, asked))

    def test_before_plex_was_asked_there_is_none_and_the_next_look_asks_it_once(self):
        self.at("2027-03-10", "12:00")
        self.why_not = "Plex wasn't asked yet"
        self.assertEqual((self.next(), self.plex_asked), (None, 0))
        self.turn()
        self.assertEqual(self.plex_asked, 1)
        self.why_not = ""
        self.turn()
        self.assertEqual((self.next(), self.plex_asked), ("2027-03-14T04:05:00+00:00", 1))
        self.job.allow({"write": False})
        self.why_not = "Plex wasn't asked yet"
        self.turn()
        self.assertEqual(self.plex_asked, 1, "it writes nothing")

    def test_after_two_closed_ones_it_is_the_fourth_sunday(self):
        for night in ("2027-03-14", "2027-03-21"):
            self.store.decider_message_add(at=self.now, night=night, model="made-up-1", title="T", text="[]", titles="[]", answers='["A", "B"]')
            self.job.act({"do": "close", "id": self.message()["id"]})
        self.at("2027-03-22", "12:00")
        self.assertEqual(self.next(), "2027-04-18T04:05:00+00:00")
        self.turn("2027-04-11")
        self.assertEqual((self.ai.asked, self.next()), ([], "2027-04-18T04:05:00+00:00"))


class Asked(Case):
    def test_three_times_at_most(self):
        self.ai.answers = ["", "{", {**ASKS, "title": "Fewer musicals?", "text": ["You played none."]}]
        self.turn()
        self.assertEqual((len(self.ai.asked), self.result(), self.message()), (3, "no answer could be used", None))
        self.turn(SUNDAY, "06:00")
        self.assertEqual(len(self.ai.asked), 3, "that was this week's")
        self.assertEqual([r["job"] for r in self.store.decider_runs()], ["message"] * 3)

    def test_the_third_one_counts(self):
        self.ai.answers = ["", "{"]
        self.turn()
        self.assertEqual((len(self.ai.asked), self.result()), (3, "it wrote to you"))

    def test_it_may_have_nothing_to_say(self):
        self.ai.answers = [NOTHING]
        self.turn()
        self.assertEqual((len(self.ai.asked), self.result(), self.message()), (1, "it had nothing to say", None))

    def test_what_it_gets(self):
        self.words = ['2027-02-01: "more ships"']
        self.played(100 + 50, "Quiet Bay")
        self.store.decider_message_add(at=self.now - 9 * 86400, night="2027-03-05", model="m", title="Fewer westerns?", text="[]", titles="[]", answers='["A", "B"]',
                                       seen=1, done=2, answer="")
        self.turn()
        got = self.ai.asked[0]
        self.assertTrue(got["system"].startswith("# Your job"))
        self.assertNotIn("# Reasons", got["system"])
        parts = [part.split("\n")[0] for part in ("\n" + got["page"]).split("\n# ")[1:]]
        self.assertEqual(parts, ["Today", "Who is watching", "What stands out", "What you put in front", "Your record", "The last two weeks", "Your last messages", "Your form"])
        for text in ("Sunday, 14 March 2027.", '- 2027-02-01: "more ships"', "drama: you put 40 titles in front in the last 8 weeks, and none was played. Of the other kinds they played 6.",
                     "In front in the last 8 weeks: 80 titles. Finished 6, started 0, never played 74.", " | Quiet Bay | 2001 | drama | finished", "9 days ago | Fewer westerns? | closed it"):
            self.assertIn(text, got["page"])
        front = got["page"].split("# What you put in front\n\n")[1].split("\n\n")[0].split("\n")
        self.assertEqual((len(front), {line.split(" | ")[3] for line in front[1:]}), (11, {"drama"}))
        run = self.store.decider_run(self.store.decider_runs()[0]["id"])
        self.assertEqual(set(run["versions"]), {"guides/message.md", "forms/message.md", "forms/message.json", "forms/MESSAGES.md", "forms/viewer.md"})

    def test_an_old_message_is_not_on_the_page_but_the_last_half_year_counts(self):
        for n in range(12):
            self.store.decider_message_add(at=self.now - (200 if n == 0 else 100 - n) * 86400, night=f"2026-11-{n + 10}", model="m",
                                           title={0: "Fewer dramas?", 11: "Fewer westerns?"}.get(n, f"Old {n}"), text="[]", titles="[]", answers='["A", "B"]', seen=1, done=2, answer="A")
        self.turn()
        self.assertEqual(self.result(), "it wrote to you", "the one about dramas is older than half a year")
        page = self.ai.asked[0]["page"]
        self.assertEqual([f"Old {n}" in page.replace("Old 10", "Old ten") for n in (1, 2, 9)], [False, True, True])


class TheOwner(Case):
    def setUp(self):
        super().setUp()
        self.turn()
        self.id = self.message()["id"]

    def test_an_answer_is_one_of_the_two(self):
        for body in ({"do": "answer", "id": self.id, "answer": "Maybe"}, {"do": "answer", "id": self.id}, {"do": "answer", "answer": "Keep Trying"}, {"do": "answer", "id": True, "answer": "Keep Trying"},
                     {"do": "close", "id": 99}, {"do": "close"}, {"do": "burn", "id": self.id}, {"do": ["close"], "id": self.id}, [], None):
            with self.assertRaises(ValueError, msg=body):
                self.job.act(body)
        self.assertIsNone(self.message()["seen"])

    def test_it_is_answered_once(self):
        got = self.job.act({"do": "answer", "id": self.id, "answer": "Keep Trying"})
        self.assertEqual((got["message"], got["models"]), (None, [{"model": "made-up-1", "messages": 1, "answered": 1, "closed": 0}]))
        for body in ({"do": "answer", "id": self.id, "answer": "Leave Them Out"}, {"do": "close", "id": self.id}, {"do": "seen", "id": self.id}):
            with self.assertRaises(Conflict):
                self.job.act(body)
        self.assertEqual(answers(self.store, timezone.utc), ['2027-03-14: asked "Fewer dramas for a while?", they chose "Keep Trying"'])

    def test_closing_it_says_nothing(self):
        got = self.job.act({"do": "close", "id": self.id})
        self.assertEqual((got["message"], got["models"], answers(self.store, timezone.utc)), (None, [{"model": "made-up-1", "messages": 1, "answered": 0, "closed": 1}], []))

    def test_seen_keeps_the_first_time(self):
        first = self.now
        self.job.act({"do": "seen", "id": self.id})
        self.now += 60
        self.assertEqual(self.job.act({"do": "seen", "id": self.id})["message"]["seen"], first)

    def test_the_day_is_the_answers_own(self):
        self.at("2027-03-16", "20:00")
        self.job.act({"do": "answer", "id": self.id, "answer": "Keep Trying"})
        line = '2027-03-16: asked "Fewer dramas for a while?", they chose "Keep Trying"'
        self.assertEqual((answers(self.store, timezone.utc, date(2027, 3, 15)), answers(self.store, timezone.utc, date(2027, 3, 16))), ([], [line]))

    def test_write_to_me_off(self):
        got = self.job.allow({"write": False})
        self.assertEqual((got["write"], got["message"]), (False, None))
        for body in ({}, {"write": 1}, {"write": "no"}, None):
            with self.assertRaises(ValueError):
                self.job.allow(body)
        self.store._exec("DELETE FROM decider_messages")
        self.turn("2027-03-21")
        with self.assertRaises(Conflict):
            self.job.act({"do": "now"})
        self.assertEqual(len(self.ai.asked), 1)
        self.assertTrue(self.job.allow({"write": True})["write"])
        self.turn("2027-03-21")
        self.assertEqual(len(self.ai.asked), 2)

    def test_now_goes_through_the_same_checks(self):
        with self.assertRaisesRegex(Conflict, "its last message waits for you"):
            self.job.act({"do": "now"})
        self.job.act({"do": "close", "id": self.id})
        self.question = True
        with self.assertRaisesRegex(Conflict, "another question waits for you"):
            self.job.act({"do": "now"})
        self.question, self.why_not = False, "its test hasn't passed"
        with self.assertRaisesRegex(Conflict, "its test hasn't passed"):
            self.job.act({"do": "now"})
        self.assertEqual(len(self.ai.asked), 1)

    def test_now_is_not_tied_to_sunday_and_the_weeks_own_comes_all_the_same(self):
        self.job.act({"do": "close", "id": self.id})
        self.at("2027-03-17", "20:00")
        self.assertEqual(self.by_hand(), "nothing stands out")
        self.store._exec("DELETE FROM decider_messages")
        self.assertEqual(self.by_hand(), "it wrote to you")
        self.job.act({"do": "close", "id": self.message()["id"]})
        self.turn("2027-03-21")
        self.assertEqual(self.job.view()["last"]["result"], "nothing stands out")

    def test_now_when_it_breaks_off(self):
        self.job.act({"do": "close", "id": self.id})
        self.job.viewer = lambda: 1 / 0
        self.assertEqual(self.by_hand(), "it broke off")
        self.assertIn("ZeroDivisionError", self.lines[-1])


class Merged(unittest.TestCase):
    def test_the_newest_first_and_the_owners_own_order_stays(self):
        own = ["2027-03-10: a", "no day", "2027-01-01: b", "2027-02-01: c"]
        self.assertEqual(merged(own, ["2027-03-12: x", "2027-03-10: y", "2026-12-01: z"]),
                         ["2027-03-12: x", "2027-03-10: a", "no day", "2027-03-10: y", "2027-01-01: b", "2027-02-01: c", "2026-12-01: z"])
        self.assertEqual((merged([], ["2027-03-12: x"]), merged(["a"], [])), (["2027-03-12: x"], ["a"]))


if __name__ == "__main__":
    unittest.main()
