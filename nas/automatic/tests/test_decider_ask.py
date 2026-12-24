"""One question, asked at most twice; recorded, counted, and stopped by a limit (a made-up AI, no network)."""
import json
import os
import shutil
import tempfile
import threading
import time
import unittest
from datetime import datetime, timezone

from automatic.decider.ask import NOTICE, Asker
from automatic.decider.clock import OwnerClock
from automatic.decider.connect import Connection, KeyFile, save
from automatic.decider.styles import Fault, Reply
from automatic.store import Store
from fake_ai import FakeAI

KEY = "sk-made-up"
GOOD = {"first": [1]}
FORM = {"type": "object", "additionalProperties": False, "required": ["first"],
        "properties": {"first": {"type": "array", "items": {"type": "integer", "enum": [1, 2]}}}}
WRAPPED, WRONG = '```json\n{"first": [1]}\n```', '{"second": 1}'
DAY = 86400


def check(text):
    try:
        got = json.loads(text)
    except ValueError:
        return None, ["not JSON"]
    if set(got) != {"first"}:
        return None, ["wrong shape"]
    kept = [n for n in got["first"] if n in (1, 2)]
    return {"first": kept}, [f"{n} is not on the list" for n in got["first"] if n not in kept]


class Asking(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)
        self.store, self.keys, self.lines = Store(os.path.join(self.tmp, "automatic.db")), KeyFile(self.tmp), []
        self.addCleanup(self.store.close)
        self.ai = FakeAI("openai", good=json.dumps(GOOD))
        self.addCleanup(self.ai.close)
        self.now = datetime(2027, 4, 20, 10, 30, tzinfo=timezone.utc).timestamp()
        self.connect()
        self.keys.save(self.ai.url, KEY)
        self.asker = self.make()
        self.session = self.asker.session()

    def make(self, **kw):
        return Asker(self.store, self.keys, OwnerClock("", lambda: self.now), self.lines.append, **kw)

    def connect(self, **kw):
        save(self.store, Connection("c1", "openai", self.ai.url, "made-up-1", True, **kw))

    def ask(self, page="the page", **kw):
        return self.session.ask("rows", "films", "the guides", page, FORM, check, {"guides": "1"}, **kw)

    def reset(self):
        self.ai.answers.clear(), self.ai.seen.clear()

    def night(self, *answers):
        """A night with one question; the next one is a day later."""
        self.reset()
        self.session = self.asker.session()
        self.ai.answers = list(answers)
        got = self.ask()
        self.now += DAY
        return got

    def notices(self):
        return list(self.store.get("attention.posted") or {})

    def used(self):
        return {month: tokens.get(self.ai.url) for month, tokens in self.store.get("decider.tokens").items()}


class Twice(Asking):
    def test_a_bad_answer_is_asked_for_once_more_then_skipped(self):
        for bad in ("blank", "spaces", "cut off", "refused", WRAPPED, WRONG):
            self.ai.answers = [bad, "good"]
            self.assertEqual(self.ask(), GOOD, bad)
            self.reset()
            self.ai.answers = [bad, bad, "good"]
            self.assertIsNone(self.ask(), bad)
            self.assertEqual(len(self.ai.seen), 2, bad)
            self.assertFalse(self.session.over, "the next question may do better")
            self.reset()
        self.assertEqual(self.notices(), [])

    def test_what_it_sends(self):
        self.ask()
        [(path, headers, body)] = self.ai.seen
        self.assertEqual((path, headers["authorization"], [m["content"] for m in body["messages"]]),
                         ("/v1/chat/completions", f"Bearer {KEY}", ["the guides", "the page"]))

    def test_no_connection_asks_nothing(self):
        self.store.put("decider.connection", None)
        self.assertIsNone(self.ask())
        self.assertEqual((self.ai.seen, self.store.decider_runs()), ([], []))


class Faults(Asking):
    def test_a_bad_key_is_one_notice_and_one_request(self):
        self.ai.answers = [401] * 9
        for _ in range(3):
            self.assertIsNone(self.ask())
        self.assertEqual((len(self.ai.seen), self.notices(), self.session.over), (1, [NOTICE], True))
        told = self.store.get("attention.posted")[NOTICE]
        self.assertEqual(told["title"], "The AI couldn't be asked")
        self.assertIn("The key was refused", told["detail"])

    def test_the_notice_goes_with_the_next_good_answer(self):
        self.night(402)
        self.assertEqual(self.notices(), [NOTICE])
        self.night(503)
        self.assertEqual(self.notices(), [NOTICE], "nothing says that it is over")
        self.assertEqual(self.night("good"), GOOD)
        self.assertEqual(self.notices(), [])

    def test_the_log_says_what_kind_of_fault_it_was(self):
        for how, said in ((503, "it can't be reached (HTTP 503)"), (401, "the key was refused (HTTP 401)"),
                          ("hang up", "it can't be reached (RemoteDisconnected)"), ("half", "it can't be reached (HTTPException)")):
            self.lines.clear()
            self.night(how)
            self.assertEqual(self.lines[0], f"decider: rows films: {said}")
        self.reset()
        self.ai.close()
        self.lines.clear()
        self.assertIsNone(self.asker.session().ask("rows", "films", "the guides", "the page", FORM, check, {}))
        self.assertRegex(self.lines[0], r"^decider: rows films: it can't be reached \(ConnectionRefusedError \d+\)$")

    def test_the_same_notice_is_not_put_up_again(self):
        self.night(402)
        first = self.store.get("attention.posted")[NOTICE]
        self.night(402)
        self.assertEqual(self.store.get("attention.posted")[NOTICE], first)
        self.night(401)
        self.assertIn("The key was refused", self.store.get("attention.posted")[NOTICE]["detail"])

    def test_a_passing_fault_ends_the_night_without_a_word(self):
        self.ai.answers = [503]
        self.assertIsNone(self.ask())
        self.assertIsNone(self.ask())
        self.assertEqual((len(self.ai.seen), self.notices()), (1, []))
        self.session = self.asker.session()
        self.assertEqual(self.ask(), GOOD)

    def test_a_silent_week_is_one_notice(self):
        for n in range(6):
            self.night(*[(503,), (WRAPPED, WRAPPED)][n % 2])
            self.assertEqual(self.notices(), [], n)
        self.night(503)
        self.assertEqual(self.notices(), [NOTICE])
        self.assertIn("it can't be reached", self.store.get("attention.posted")[NOTICE]["detail"])
        self.night("good")
        self.assertEqual(self.notices(), [])
        for n in range(6):
            self.night(503)
        self.assertEqual(self.notices(), [], "it counts from the last night that went well")

    def test_a_night_that_ends_in_a_fault_is_a_bad_one_whatever_came_before(self):
        for n in range(7):
            self.assertEqual(self.notices(), [], n)
            self.reset()
            self.session = self.asker.session()
            self.ai.answers = ["good", 503]
            self.ask(), self.ask()
            self.now += DAY
        self.assertEqual(self.notices(), [NOTICE])


class Sessions(Asking):
    """Several jobs share one AI: each has its own bad luck, and they take turns."""

    def test_a_fault_ends_only_its_own_session(self):
        one, other = self.asker.session(), self.asker.session()
        question = ("rows", "films", "the guides", "the page", FORM, check, {})
        self.ai.answers = [503]
        self.assertIsNone(one.ask(*question))
        self.assertEqual((one.over, one.why), (True, "it can't be reached"))
        self.assertEqual(other.ask(*question), GOOD)
        self.assertEqual((other.over, other.why), (False, ""))
        self.assertIsNone(one.ask(*question))
        self.assertEqual(len(self.ai.seen), 2)

    def test_two_jobs_never_ask_at_the_same_time(self):
        open_now, most = [0], []

        def send(*a):
            open_now[0] += 1
            most.append(open_now[0])
            time.sleep(0.02)
            open_now[0] -= 1
            return Reply(json.dumps(GOOD), "", 1, 1), 0
        asker, got = self.make(send=send), []

        def ask():
            got.append(asker.session().ask("links", "", "g", "p", FORM, check, {}))
        jobs = [threading.Thread(target=ask) for _ in range(4)]
        for job in jobs:
            job.start()
        for job in jobs:
            job.join()
        self.assertEqual((got, max(most)), ([GOOD] * 4, 1))

    def waits(self, meanwhile, **kw):
        """What a question's session says that had to wait for another one's answer while `meanwhile` happened."""
        first, go, asked = threading.Event(), threading.Event(), []

        def send(conn, *a):
            asked.append(conn.model)
            first.set()
            go.wait(5)
            return Reply(json.dumps(GOOD), "", 1, 1), 0
        asker = self.make(send=send)
        other, mine, got = asker.session(), asker.session(), []
        busy = threading.Thread(target=lambda: other.ask("links", "", "g", "p", FORM, check, {}))
        busy.start()
        self.assertTrue(first.wait(5))
        waiting = threading.Thread(target=lambda: got.append(mine.ask("rows", "", "g", "p", FORM, check, {}, **kw)))
        waiting.start()
        time.sleep(0.05)
        self.assertEqual((asked, got), (["made-up-1"], []), "it waits")
        meanwhile()
        go.set()
        busy.join(), waiting.join()
        self.assertEqual(got, [None])
        return mine.why, asked

    def test_the_time_spent_waiting_counts(self):
        def meanwhile():
            self.now += 900
        self.assertEqual(self.waits(meanwhile, until=self.now + 930), ("no time left", ["made-up-1"]))

    def test_one_that_waits_never_reaches_an_ai_that_was_taken_away_or_changed(self):
        self.assertEqual(self.waits(lambda: self.store.put("decider.connection", None)), ("no AI is connected", ["made-up-1"]))
        self.connect()
        other = Connection("c2", "openai", self.ai.url, "made-up-2", True)
        self.assertEqual(self.waits(lambda: save(self.store, other)), ("another AI was connected", ["made-up-1"]))


class Disconnected(Asking):
    """The owner takes the AI away while it thinks."""

    def test_its_answer_is_used_for_nothing_and_it_is_not_asked_again(self):
        for last in ("good", "blank", 401, 503):
            with self.subTest(last):
                self.reset()
                self.connect()
                self.session = self.asker.session()

                def made(body):
                    self.store.put("decider.connection", None)
                    return json.dumps(GOOD)
                self.ai.make, self.ai.answers = made, [last]
                self.assertIsNone(self.ask())
                self.assertEqual((self.session.why, len(self.ai.seen), self.notices()), ("no AI is connected", 1, []))


class Limits(Asking):
    def test_the_monthly_limit_stops_before_a_request_and_starts_again_next_month(self):
        self.connect(tokens_month=300)
        self.assertEqual([self.ask(), self.ask()], [GOOD, GOOD])         # 150 each
        self.assertIsNone(self.ask())
        self.assertEqual((len(self.ai.seen), self.used(), self.notices(), self.session.over), (2, {"2027-04": [240, 60]}, [NOTICE], True))
        self.assertIn("300", self.store.get("attention.posted")[NOTICE]["detail"])
        self.now += 11 * DAY
        self.session = self.asker.session()
        self.assertEqual(self.ask(), GOOD)
        self.assertEqual((self.used(), self.notices()), ({"2027-04": [240, 60], "2027-05": [120, 30]}, []))

    def test_the_second_try_is_under_the_limit_too(self):
        self.connect(tokens_month=100)
        self.ai.answers = [WRAPPED]
        self.assertIsNone(self.ask())
        self.assertEqual(len(self.ai.seen), 1)

    def test_the_limit_is_for_one_provider(self):
        self.store.put("decider.tokens", {"2027-04": {"http://192.168.1.9:8080": [9_000_000, 0]}})
        self.connect(tokens_month=100_000)
        self.assertEqual((self.ask(), self.asker.used("http://192.168.1.9:8080")), (GOOD, 9_000_000), "the one before was another one")
        self.connect(tokens_month=1)
        self.assertIsNone(self.ask(), "connected again, it is still the same one")
        self.assertIn("limit", self.session.why)

    def test_no_usage_is_counted_by_the_letters(self):
        self.ai.answers = [{"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(GOOD)}}]}]
        self.ask()
        sent = len("the guides") + len("the page") + len(json.dumps(FORM))
        self.assertEqual(self.used(), {"2027-04": [sent // 3, len(json.dumps(GOOD)) // 3]})

    def test_a_year_and_a_month_of_numbers(self):
        self.store.put("decider.tokens", {f"{y}-{m:02d}": {"https://ai.example.com": [1, 1]} for y in (2025, 2026) for m in range(1, 13)})
        self.ask()
        self.assertEqual((len(self.used()), min(self.used())), (13, "2026-01"))

    def test_the_time_that_is_left(self):
        took = []

        def send(conn, key, system, page, form, timeout):
            took.append(timeout)
            self.now += 700
            return Reply("no", "", 1, 1), 700
        self.session = self.make(send=send).session()
        self.assertIsNone(self.ask())
        self.assertIsNone(self.ask(until=self.now + 1000))
        self.assertIsNone(self.ask(until=self.now + 730))
        self.assertIsNone(self.ask(until=self.now + 59))
        self.assertEqual([round(t) for t in took], [900, 900, 900, 300, 730])
        self.assertEqual((self.session.over, self.notices()), (False, []))


class Record(Asking):
    def test_every_request_is_a_row(self):
        self.ai.answers = [WRAPPED, '{"first": [1, 9]}', 503]
        self.ask(), self.ask()
        runs = self.store.decider_runs()
        self.assertEqual([(r["why"], r["dropped"], r["tokens_in"], r["tokens_out"]) for r in runs],
                         [("it can't be reached", [], 0, 0), ("", ["9 is not on the list"], 120, 30), ("not JSON", [], 120, 30)])
        self.assertEqual({(r["night"], r["job"], r["part"], r["connection"], r["model"]) for r in runs}, {("2027-04-20", "rows", "films", "c1", "made-up-1")})
        self.assertFalse({"page", "form", "answer", "text"} & set(runs[0]), "the list is short; one row has it all")
        whole = self.store.decider_run(runs[1]["id"])
        self.assertEqual((whole["text"], whole["page"], json.loads(whole["form"]), whole["answer"], whole["versions"]),
                         ("the guides", "the page", FORM, '{"first": [1, 9]}', {"guides": "1"}))
        self.assertIsNone(self.store.decider_run(99))

    def test_the_list_by_job_and_time(self):
        self.ask()
        self.now += 100
        self.asker.session().ask("look", "", "g", "p", FORM, check, {})
        self.assertEqual([r["job"] for r in self.store.decider_runs()], ["look", "rows"])
        self.assertEqual([r["job"] for r in self.store.decider_runs(job="rows")], ["rows"])
        self.assertEqual([r["job"] for r in self.store.decider_runs(since=self.now - 50)], ["look"])
        self.assertEqual(len(self.store.decider_runs(limit=1)), 1)

    def test_the_guides_are_kept_once(self):
        self.ask(), self.ask()
        self.assertEqual(self.store._rows("SELECT COUNT(*) n FROM decider_texts")[0]["n"], 1)

    def test_after_a_year_only_the_numbers_stay(self):
        self.ask()
        self.now += 370 * DAY
        self.session = self.asker.session()
        self.ask(page="a later page")
        self.session = self.asker.session()
        new, old = [self.store.decider_run(r["id"]) for r in self.store.decider_runs()]
        self.assertEqual((old["page"], old["form"], old["answer"], old["tokens_in"], old["why"]), (None, None, None, 120, ""))
        self.assertEqual((new["page"], new["text"]), ("a later page", "the guides"))
        self.now += 370 * DAY
        self.session = self.asker.session()
        self.assertEqual(self.store._rows("SELECT COUNT(*) n FROM decider_texts")[0]["n"], 0)

    def test_a_very_long_answer_is_cut_in_the_record_only(self):
        long = json.dumps({"first": [1], "x": "é" * 50_000}, ensure_ascii=False)
        self.ai.answers = [long, long]
        self.ask()
        kept = self.store.decider_run(1)["answer"]
        self.assertTrue(65_000 < len(kept.encode()) <= 65_536 and long.startswith(kept))

    def test_the_key_is_nowhere_but_in_its_file(self):
        self.ai.answers = ["good", f"Authorization: Bearer {KEY}", f'{{"{KEY}": 1}}', "good", 401]
        self.ask(), self.ask(), self.ask(), self.ask()
        self.assertEqual(len(self.ai.seen), 5)
        found = [name for name in sorted(os.listdir(self.tmp)) if KEY.encode() in open_bytes(os.path.join(self.tmp, name))]
        self.assertEqual(found, ["decider-key.json"])
        self.assertFalse([line for line in self.lines if KEY in line])
        self.assertIn("Authorization: Bearer [key]", [self.store.decider_run(r["id"])["answer"] for r in self.store.decider_runs()])

    def test_a_check_that_names_the_key_is_no_leak_either(self):
        def naming(text):
            return None, [f"{KEY} is not on the list"]
        self.asker.session().ask("rows", "films", "g", "p", FORM, naming, {})
        self.assertEqual({r["why"] for r in self.store.decider_runs()}, {"[key] is not on the list"})


class Once(Asking):
    def test_the_connections_test_asks_without_ending_a_night_or_a_notice(self):
        conn = Connection("c2", "openai", self.ai.url, "made-up-2", True)
        got = self.asker.once(conn, "test", "form", "g", "p", FORM, check, {}, 60)
        self.assertEqual((got.kept, got.why, got.reply.tokens_in), (GOOD, "", 120))
        self.ai.answers = [WRAPPED, 401]
        self.assertEqual(self.asker.once(conn, "test", "form", "g", "p", FORM, check, {}, 60).why, "not JSON")
        with self.assertRaises(Fault) as e:
            self.asker.once(conn, "test", "form", "g", "p", FORM, check, {}, 60)
        self.assertEqual((e.exception.status, self.session.over, self.notices()), (401, False, []))
        self.assertEqual((len(self.store.decider_runs(job="test")), self.used()), (3, {"2027-04": [240, 60]}))

    def test_its_faults_are_no_bad_nights(self):
        conn = Connection("c2", "openai", self.ai.url, "made-up-2", True)
        for n in range(6):
            self.night(503)
        self.ai.answers = [503]
        with self.assertRaises(Fault):
            self.asker.once(conn, "test", "form", "g", "p", FORM, check, {}, 60)
        self.now += DAY
        self.assertEqual(self.night("good"), GOOD)
        self.assertEqual(self.notices(), [])


def open_bytes(path):
    with open(path, "rb") as f:
        return f.read()


if __name__ == "__main__":
    unittest.main()
