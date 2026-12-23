"""The nightly rows: two files, a window of 30 minutes, and the plain order whenever anything is missing (made-up titles)."""
import json
import os
import random
import re
import shutil
import tempfile
import threading
import time
import types
import unittest
from datetime import datetime
from unittest import mock
from zoneinfo import ZoneInfo

from automatic.decider import rows
from automatic.decider.ask import Asker
from automatic.decider.clock import OwnerClock
from automatic.decider.connect import Connection, KeyFile, save
from automatic.decider.rows import _changed as changed_row
from automatic.decider.rows import RowsJob, read_candidates, read_order
from automatic.decider.styles import Fault, Reply
from automatic.store import Store

ZONE = "America/Denver"
DAY = 86400


class AI:
    """Orders a page by the number in each title, the highest first."""

    def __init__(self, test):
        self.test, self.asked, self.answers, self.takes = test, [], [], 5

    def send(self, conn, key, system, page, form, timeout):
        lines = page.split("# Tonight's list\n\n")[1].split("\n\n")[0].split("\n")[1:]
        cells = [line.split(" | ") for line in lines]
        self.asked.append({"ids": [int(c[0]) for c in cells], "titles": [c[1] for c in cells], "page": page, "system": system, "at": self.test.now})
        how = self.answers.pop(0) if self.answers else "good"
        if isinstance(how, BaseException):
            raise how
        took = min(self.takes, timeout)
        self.test.now += took
        if self.takes > timeout:
            raise Fault("later", "it took too long")
        if isinstance(how, int):
            raise Fault("stop" if how == 402 else "later", {402: "there is no credit left", 503: "it can't be reached"}[how], how)
        best = sorted(cells, key=lambda c: -int(re.findall(r"\d+", c[1])[0]))
        answer = {"what_matters": "x", "first": [{"title": c[1], "id": int(c[0]), "why": "", "codes": ["good_scores"]} for c in best[:10]],
                  "next": [int(c[0]) for c in best[10:30]], "note": ""}
        return Reply(json.dumps(answer) if how == "good" else how, "", 100, 20), took


class Night(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)
        self.folder = os.path.join(self.tmp, "rows")
        os.makedirs(self.folder)
        self.store = Store(os.path.join(self.tmp, "automatic.db"))
        save(self.store, Connection("c1", "openai", "http://127.0.0.1:9", "made-up-1", True))
        self.ai, self.lines, self.why_not, self.tried = AI(self), [], "", {"films": {}, "shows": {}}
        self.at("2027-04-20", "03:29")
        self.job = self.make()

    def make(self, **kw):
        clock = OwnerClock(ZONE, lambda: self.now)
        asker = Asker(self.store, KeyFile(self.tmp), clock, self.lines.append, send=self.ai.send)
        return RowsJob(self.store, asker, clock, self.folder, lambda: (["2027-01-01: \"ships\""], ["Films: 3."], [], self.tried), lambda: self.why_not,
                       self.lines.append, private=self.tmp, rng=random.Random(4), **kw)

    def at(self, day, hhmm):
        self.now = datetime.fromisoformat(f"{day}T{hhmm}:00").replace(tzinfo=ZoneInfo(ZONE)).timestamp()

    def path(self, name="candidates.json"):
        return os.path.join(self.folder, name)

    def candidates(self, films=12, shows=12, made=None, **kw):
        def row(first, n, word):
            return {"shown": list(range(first, first + min(n, 20))), "titles": [
                {"id": first + i, "title": f"{word} {i}", "year": 2001, "genres": ["Drama"], "minutes": 100, "seasons": None, "came": self.now - 9 * DAY,
                 "score": 7.0, "plays": 0, "episodes": None, "series": None, "note": ""} for i in range(n)]}
        self.film_ids, self.show_ids = list(range(1000, 1000 + films)), list(range(5000, 5000 + shows))
        made = made or self.now - 540
        doc = {"version": 1, "made": datetime.fromtimestamp(made, ZoneInfo("UTC")).strftime("%Y-%m-%dT%H:%M:%SZ"),
               "rows": {"films": row(1000, films, "Quiet Bay"), "shows": row(5000, shows, "Kestrel")}, **kw}
        self.write(json.dumps(doc))
        self.made = doc["made"]
        return doc

    def write(self, text):
        with open(self.path(), "w") as f:
            f.write(text)

    def night(self, until="04:01"):
        """Every 30 seconds from now on."""
        day = datetime.fromtimestamp(self.now, ZoneInfo(ZONE)).date().isoformat()
        now = self.now
        self.at(day, until)
        end, self.now = self.now, now
        while self.now < end:
            self.job.tick()
            self.now += 30

    def order(self):
        try:
            with open(self.path("order.json")) as f:
                return json.load(f)
        except FileNotFoundError:
            return None

    def result(self):
        return self.store.get("decider.rows")["result"]

    def next_night(self, day):
        self.at(day, "03:29")
        self.ai.asked.clear()


class Ordering(Night):
    def test_a_night(self):
        self.candidates(films=100, shows=12)
        self.night()
        self.assertEqual([len(r["ids"]) for r in self.ai.asked], [34, 33, 33, 30, 12])
        order = self.order()
        self.assertEqual((order["version"], order["for"], sorted(order["rows"]["films"])), (1, "2027-04-20", sorted(self.film_ids)))
        self.assertEqual(order["rows"]["films"][:12], [1000 + n for n in range(99, 87, -1)])
        self.assertEqual(order["rows"]["shows"], self.show_ids[::-1])
        self.assertEqual(self.result(), {"films": "ordered", "shows": "ordered"})
        self.assertEqual(order["candidates"], self.made)
        self.assertEqual(sorted(os.listdir(self.folder)), ["candidates.json", "order.json"])

    def test_each_part_has_strong_ones_and_its_best_ten_meet(self):
        self.candidates(films=100, shows=0)
        self.night()
        number = lambda titles: [int(t.split()[-1]) for t in titles]
        self.assertEqual([min(number(r["titles"])) for r in self.ai.asked[:3]], [0, 1, 2])
        last = sorted(number(self.ai.asked[3]["titles"]))
        self.assertEqual(last, list(range(70, 100)))
        films = self.order()["rows"]["films"]
        self.assertEqual(films[30:], self.film_ids[:70], "what the AI didn't name follows in the plain order")

    def test_more_than_the_best_120_follow_in_the_plain_order(self):
        self.candidates(films=200, shows=0)
        self.night()
        self.assertEqual([len(r["ids"]) for r in self.ai.asked], [40, 40, 40, 30])
        films = self.order()["rows"]["films"]
        self.assertEqual((films[0], films[-80:], len(films)), (1119, self.film_ids[120:], 200))

    def test_the_page_and_its_ids(self):
        self.candidates()
        self.night()
        asked = self.ai.asked[0]
        self.assertEqual(sorted(asked["ids"]), list(range(1, 13)))
        self.assertIn("Tuesday, 20 April 2027. Spring.", asked["page"])
        self.assertIn('- 2027-01-01: "ships"', asked["page"])
        self.assertNotIn("1003", asked["page"])
        self.assertNotIn("2027", asked["system"])

    def test_the_days_can_be_the_owners_own(self):
        self.job = self.make(days="Queen's Day=04-27")
        self.candidates()
        self.night()
        self.assertIn("Coming up: Queen's Day in 7 days.", self.ai.asked[0]["page"])

    def test_up_front_counts_the_nights(self):
        for day in range(20, 24):
            self.next_night(f"2027-04-{day}")
            self.candidates(films=12, shows=0)
            self.night()
        fronts = dict(re.findall(r"(Quiet Bay \d+) .*(\d of 7)", self.ai.asked[0]["page"]))
        self.assertEqual((fronts["Quiet Bay 0"], fronts["Quiet Bay 9"], fronts["Quiet Bay 11"]), ("4 of 7", "4 of 7", "0 of 7"))
        for day in range(24, 30):
            self.next_night(f"2027-04-{day}")
            self.candidates(films=12, shows=0)
            self.night()
        self.assertEqual(len(self.store.get("decider.rows")["fronts"]), 7)

    def with_films(self, **changes):
        """The file with films 0 to 11, some of them changed: {"f3": {...}}."""
        self.candidates(films=12, shows=0)
        with open(self.path(), encoding="utf-8") as f:
            doc = json.load(f)
        for n, more in changes.items():
            doc["rows"]["films"]["titles"][int(n[1:])].update(more)
        self.write(json.dumps(doc))

    def test_what_stands_behind_the_others_is_not_asked_about(self):
        self.tried = {"films": {"horror": (0, 4)}, "shows": {}}
        self.with_films(f11={"series": {"part": 2, "of": 3, "before_seen": False}}, f10={"genres": ["Horror"]}, f9={"series": {"part": 2, "of": 3}},
                        f8={"series": {"part": 2, "of": 3, "before_seen": True}})
        self.night()
        asked = {int(t.split()[-1]) for t in self.ai.asked[0]["titles"]}
        self.assertEqual(asked, set(range(10)), "not known whether the part before was seen: it stays on the page")
        self.assertEqual(self.order()["rows"]["films"], [1000 + n for n in (9, 8, 7, 6, 5, 4, 3, 2, 1, 0, 10, 11)], "in the plain order")

    def test_a_title_has_its_week_in_front(self):
        for day in range(20, 25):
            self.next_night(f"2027-04-{day}")
            self.candidates(films=12, shows=0)
            self.night()
        self.assertEqual({int(t.split()[-1]) for t in self.ai.asked[0]["titles"]}, {10, 11}, "the other ten stood there for five nights")
        self.assertEqual(self.order()["rows"]["films"], [1011, 1010, *self.film_ids[:10]])

    def test_nothing_is_asked_when_one_title_is_left(self):
        gone = {f"f{n}": {"genres": ["Horror"]} for n in range(11)}
        self.tried = {"films": {"horror": (0, 4)}, "shows": {}}
        self.with_films(**gone)
        self.night()
        self.assertEqual((self.ai.asked, self.order()["rows"]["films"][:2], self.result()["films"]), ([], [1011, 1000], "ordered"))

    def test_two_of_one_genre_among_the_first_six(self):
        self.with_films(**{f"f{n}": {"genres": ["Comedy"]} for n in (11, 10, 9, 8, 3, 2)}, **{f"f{n}": {"genres": [g]} for n, g in
                                                                                            ((7, "Drama"), (6, "Drama"), (5, "Crime"), (4, "Curling"), (1, "Curling"))})
        self.night()
        self.assertEqual(self.order()["rows"]["films"][:10], [1000 + n for n in (11, 10, 7, 6, 5, 4, 9, 8, 3, 2)])

    def test_three_of_the_ten_are_new_there(self):
        stood = {f"2027-04-{day}": {"films": [1000 + n for n in range(21, 30)]} for day in (15, 16, 17)}
        self.store.put("decider.rows", {"last": "2027-04-19", "result": {}, "fronts": stood})
        self.candidates(films=30, shows=0)
        self.night()
        self.assertEqual([i - 1000 for i in self.order()["rows"]["films"]], [29, 28, 27, 26, 25, 24, 23, 20, 19, 18, 22, 21, *range(17, -1, -1)])

    def test_where_the_new_ones_come_from(self):
        titles = lambda *some: [{"id": n, "score": score} for n, score in some]
        ten, nights = titles(*((n, 7.0) for n in range(10))), dict.fromkeys(range(10), 3)
        changed = lambda after, named=10, **more: [t["id"] for t in changed_row(ten + after, named, lambda t: {**nights, **{int(k[1:]): v for k, v in more.items()}}.get(t["id"], 0))]
        rest = titles((10, 5.0), (11, "none"), (12, 9.0), (13, 6.0))
        self.assertEqual(changed(rest), [0, 1, 2, 3, 4, 5, 6, 12, 13, 10, 7, 8, 9, 11], "none is named: by score")
        self.assertEqual(changed(rest, named=12), [0, 1, 2, 3, 4, 5, 6, 10, 11, 12, 7, 8, 9, 13], "those the AI named come first")
        self.assertEqual(changed(rest, n0=2, n9=0), [0, 1, 2, 3, 4, 5, 6, 7, 9, 12, 8, 10, 11, 13], "two are new there already")
        self.assertEqual(changed(rest, n0=2, n1=2, n9=0), list(range(14)), "three are")
        self.assertEqual(changed(rest, n10=3, n12=3, n13=7), [0, 1, 2, 3, 4, 5, 6, 7, 8, 11, 9, 10, 12, 13], "there is only one new one")
        self.assertEqual(changed([]), list(range(10)))
        self.assertEqual([t["id"] for t in changed_row(ten[:9], 9, lambda t: 3)], list(range(9)), "a short list stays as it is")

    def test_the_same_file_two_nights_is_one_night_up_front(self):
        self.candidates(films=12, shows=0)
        self.night()
        self.next_night("2027-04-21")
        self.night()
        self.assertEqual(len(self.ai.asked), 1)
        self.assertIn("1 of 7", self.ai.asked[0]["page"])
        self.assertNotIn("2 of 7", self.ai.asked[0]["page"])

    def test_what_a_plain_rule_picked_is_kept_beside_it(self):
        self.candidates(films=12, shows=12)
        self.ai.answers = ["good", 503]
        self.night()
        films, shows = self.store.decider_orders("2027-04-20")
        self.assertEqual((films["row"], films["why"], films["plain"][:2], films["ordered"][:2]),
                         ("films", "", [[1000, "Quiet Bay 0", 2001], [1001, "Quiet Bay 1", 2001]], [1011, 1010]))
        self.assertEqual((shows["row"], shows["why"], shows["ordered"], len(shows["plain"])), ("shows", "it can't be reached", None, 12))


class Stopping(Night):
    def test_no_file_half_a_file_or_an_old_one_asks_nothing(self):
        def half_a_file():
            self.write(json.dumps(self.candidates())[:200])
        ways = {"no candidates.json": lambda: None, "candidates.json can't be read": half_a_file,
                "candidates.json is too old": lambda: self.candidates(made=self.now - 14 * DAY),
                "candidates.json has another version": lambda: self.candidates(version=2),
                "its time is missing": lambda: self.candidates(made_=1) and self.write(json.dumps({"version": 1, "rows": {}}))}
        for why, how in ways.items():
            self.next_night("2027-04-20")
            self.store.put("decider.rows", None)
            how()
            self.night()
            self.assertEqual((self.ai.asked, self.order(), self.result()), ([], None, {"films": why, "shows": why}))

    def test_a_row_of_one_title_or_of_none_needs_no_order(self):
        self.candidates(films=1, shows=0)
        self.night()
        self.assertEqual((self.ai.asked, self.order(), self.result()), ([], None, {"films": "nothing to order", "shows": "nothing to order"}))

    def test_what_is_wrong_in_the_file_costs_only_itself(self):
        doc = self.candidates(films=3, shows=0)
        titles = doc["rows"]["films"]["titles"]
        titles += [{"title": "no id"}, {"id": 7}, "x", None, dict(titles[0]), {"id": True, "title": "Quiet Bay 50"}, {"id": "s-9", "title": "Quiet Bay 60"}]
        doc["rows"]["shows"] = "none"
        self.write(json.dumps(doc))
        self.night()
        self.assertEqual(self.order()["rows"], {"films": ["s-9", 1002, 1001, 1000]})

    def test_it_waits_ten_minutes_for_tonights_file(self):
        self.candidates(made=self.now - DAY, films=12, shows=0)
        self.night("03:36")
        self.assertEqual(self.ai.asked, [])
        self.candidates(films=13, shows=0)
        self.night()
        self.assertEqual([len(r["ids"]) for r in self.ai.asked], [13])
        self.at("2027-04-20", "03:37")
        self.assertLess(self.ai.asked[0]["at"], self.now)

    def test_after_ten_minutes_it_takes_yesterdays(self):
        self.candidates(made=self.now - DAY, films=12, shows=0)
        self.night()
        self.at("2027-04-20", "03:40")
        self.assertEqual((len(self.ai.asked), self.ai.asked[0]["at"]), (1, self.now))

    def test_a_crash_in_the_night_asks_nothing_twice(self):
        self.candidates()
        self.ai.answers = [SystemExit()]
        with self.assertRaises(SystemExit):
            self.night()
        self.at("2027-04-20", "03:36")
        self.job = self.make()
        self.night()
        self.assertEqual((len(self.ai.asked), self.order(), self.result()), (1, None, {"films": "it broke off", "shows": "it broke off"}))

    def test_the_second_row_fails_and_the_first_stays(self):
        self.candidates()
        self.ai.answers = ["good", 503]
        self.night()
        self.assertEqual((list(self.order()["rows"]), self.result()), (["films"], {"films": "ordered", "shows": "it can't be reached"}))

    def test_a_row_that_breaks_off_leaves_the_other_alone(self):
        self.candidates()
        self.ai.answers = [ZeroDivisionError("Quiet Bay")]
        self.night()
        self.assertEqual((list(self.order()["rows"]), self.result()), (["shows"], {"films": "it broke off", "shows": "ordered"}))
        self.assertNotIn("Quiet Bay", "".join(self.lines))

    def test_a_connection_that_changes_between_the_rows_is_not_asked(self):
        self.candidates()
        send = self.ai.send

        def changed(*a):
            self.why_not = "its test hasn't passed"
            return send(*a)
        self.job.asker.send = changed
        self.night()
        self.assertEqual((len(self.ai.asked), self.result()), (1, {"films": "ordered", "shows": "its test hasn't passed"}))

    def test_the_first_row_fails_in_a_fault_and_the_second_is_not_asked(self):
        self.candidates()
        self.ai.answers = [402]
        self.night()
        self.assertEqual((len(self.ai.asked), self.order(), self.result()),
                         (1, None, {"films": "there is no credit left", "shows": "there is no credit left"}))

    def test_a_part_without_an_answer_sends_its_plain_first_ten(self):
        self.candidates(films=100, shows=12)
        self.ai.answers = ["good", "no", "no"]
        self.night()
        self.assertEqual([len(r["ids"]) for r in self.ai.asked], [34, 33, 33, 33, 30, 12], "asked twice, then the next part")
        number = lambda titles: {int(t.split()[-1]) for t in titles}
        self.assertLessEqual({1, 4, 7, 28}, number(self.ai.asked[4]["titles"]), "the second part's first ones of the plain order")
        self.assertEqual(self.result(), {"films": "ordered", "shows": "ordered"})

    def test_a_last_round_without_an_answer_leaves_its_row_only(self):
        self.candidates(films=100, shows=12)
        self.ai.answers = ["good", "good", "good", "no", "no"]
        self.night()
        self.assertEqual((list(self.order()["rows"]), self.result()), (["shows"], {"films": "not JSON", "shows": "ordered"}))

    def test_a_fault_in_a_part_ends_it(self):
        self.candidates(films=100, shows=12)
        self.ai.answers = ["good", 503]
        self.night()
        self.assertEqual((len(self.ai.asked), self.order(), set(self.result().values())), (2, None, {"it can't be reached"}))

    def test_a_second_try_has_the_ids_of_the_first(self):
        self.candidates(films=12, shows=0)
        self.ai.answers = ["no"]
        self.night()
        self.assertEqual(self.ai.asked[0]["page"], self.ai.asked[1]["page"])

    def test_an_answer_without_good_lines_leaves_the_plain_order(self):
        self.candidates(films=12, shows=0)
        bad = json.dumps({"what_matters": "", "first": [], "next": [1, 1], "note": ""})
        self.ai.answers = [bad, bad.replace("1, 1", "1, 77")]
        self.night()
        self.assertEqual((self.order(), self.result()["films"]), (None, "too few good lines"))

    def test_it_stops_before_the_script_runs(self):
        self.candidates(films=100, shows=12)
        self.ai.takes = 14 * 60
        self.night()
        self.assertEqual([len(r["ids"]) for r in self.ai.asked], [34, 33])
        self.assertEqual((self.order(), self.result()), (None, {"films": "no time left", "shows": "no time left"}))

    def test_an_answer_must_be_there_before_the_script_reads(self):
        self.candidates(films=12, shows=12)
        self.at("2027-04-20", "03:50")
        self.ai.takes = 6 * 60
        self.night()
        self.assertEqual((list(self.order()["rows"]), self.result()["shows"]), (["films"], "it took too long"))
        self.at("2027-04-20", "04:00")
        self.assertLess(self.ai.asked[1]["at"], self.now - 180)

    def test_not_ready_asks_nothing_and_says_why(self):
        self.candidates()
        self.why_not = "its test hasn't passed"
        self.night()
        self.assertEqual((self.ai.asked, self.order(), self.result()), ([], None, {"films": self.why_not, "shows": self.why_not}))
        self.assertEqual(len([line for line in self.lines if self.why_not in line]), 1)

    def by_hand(self):
        """Its answer, once what it started has ended."""
        why = self.job.start()
        for _ in range(1000):
            if not self.job.running:
                return why
            time.sleep(0.005)
        self.fail("it never ends")

    def test_by_hand_both_rows_are_ordered_for_today(self):
        self.at("2027-04-20", "10:00")
        self.candidates()
        self.assertEqual(self.by_hand(), "")
        order, state = self.order(), self.store.get("decider.rows")
        self.assertEqual((order["for"], order["rows"]["films"], order["rows"]["shows"]), ("2027-04-20", self.film_ids[::-1], self.show_ids[::-1]))
        self.assertEqual(state["by_hand"], {"at": self.now - 10, "result": {"films": "ordered", "shows": "ordered"}})

    def test_the_night_comes_all_the_same(self):
        self.at("2027-04-20", "02:00")
        self.candidates()
        self.by_hand()
        self.at("2027-04-20", "03:29")
        self.candidates()
        self.night()
        self.assertEqual((len(self.ai.asked), self.result()), (4, {"films": "ordered", "shows": "ordered"}))
        self.assertIn("by_hand", self.store.get("decider.rows"))
        fronts = self.store.get("decider.rows")["fronts"]
        self.at("2027-04-20", "12:00")
        self.by_hand()
        state = self.store.get("decider.rows")
        self.assertEqual((state["last"], state["fronts"]), ("2027-04-20", fronts))

    def test_by_hand_nothing_is_skipped(self):
        self.at("2027-04-20", "10:00")
        self.assertEqual(self.by_hand(), "no candidates.json")
        self.candidates()
        self.why_not = "its test hasn't passed"
        self.assertEqual(self.by_hand(), "its test hasn't passed")
        self.why_not = ""
        for hhmm in ("03:30", "03:59"):
            self.at("2027-04-20", hhmm)
            self.assertEqual(self.by_hand(), "it runs by itself between 03:30 and 04:00")
        self.assertEqual((self.ai.asked, self.order()), ([], None))

    def test_only_one_at_a_time(self):
        self.at("2027-04-20", "03:00")
        self.candidates()
        go, began, send = threading.Event(), threading.Event(), self.ai.send

        def slow(*a):
            began.set()
            go.wait(60)
            return send(*a)
        self.job.asker.send = slow
        self.assertEqual(self.job.start(), "")
        self.assertEqual(self.job.start(), "the rows are being ordered")
        self.assertTrue(began.wait(60), "moved now, the clock would end it before it asked")
        self.at("2027-04-20", "03:41")
        self.job.tick()
        self.assertEqual((self.ai.asked, (self.store.get("decider.rows") or {}).get("last")), ([], None), "the night waits for it")
        go.set()
        while self.job.running:
            time.sleep(0.005)
        self.job.tick()
        self.assertEqual(self.store.get("decider.rows")["last"], "2027-04-20")

    def test_by_hand_it_ends_before_the_night_begins(self):
        self.at("2027-04-20", "03:20")
        self.candidates()
        self.ai.takes = 9 * 60
        self.by_hand()
        self.assertEqual(self.store.get("decider.rows")["by_hand"]["result"], {"films": "ordered", "shows": "no time left"})

    def test_by_hand_a_failure_is_told_and_lets_go(self):
        self.at("2027-04-20", "10:00")
        self.candidates()
        self.job.viewer = lambda: 1 / 0
        self.by_hand()
        self.assertEqual(self.store.get("decider.rows")["by_hand"]["result"], {"films": "it broke off", "shows": "it broke off"})
        self.assertIn("ZeroDivisionError", self.lines[-1])

    def test_outside_the_window_it_looks_at_nothing(self):
        self.candidates()
        with mock.patch.object(rows, "read_candidates", side_effect=AssertionError):
            for hhmm in ("00:10", "03:29", "03:57", "04:30", "15:30"):
                self.at("2027-04-20", hhmm)
                self.job.tick()

    def test_a_tick_that_fails_does_not_end_the_thread(self):
        naps = []

        def nap(seconds):
            naps.append(seconds)
            if len(naps) == 2:
                raise SystemExit
        with mock.patch.object(self.job, "tick", side_effect=ValueError("Quiet Bay 3")), self.assertRaises(SystemExit):
            self.job.run(nap)
        self.assertEqual((naps, self.lines), ([30, 30], ["decider: the rows' job failed (ValueError)"] * 2))


class TheScriptsSide(Night):
    def test_an_answer_after_the_script_is_not_used_tomorrow(self):
        self.candidates()
        self.night()
        path = self.path("order.json")
        self.assertEqual(read_order(path, "2027-04-20")["films"], self.film_ids[::-1])
        self.assertEqual(read_order(path, "2027-04-21"), {})

    def test_whatever_is_there_it_gets_an_order_or_none(self):
        path = self.path("order.json")
        for text in (None, "", "{", "[]", "7", '{"version": 2, "for": "2027-04-20", "rows": {"films": [1]}}', '{"version": 1, "for": "2027-04-20"}',
                     '{"version": 1, "for": "2027-04-20", "rows": {"films": 5}}'):
            if text is not None:
                with open(path, "w") as f:
                    f.write(text)
            self.assertEqual(read_order(path, "2027-04-20"), {}, text)

    def test_it_can_be_copied_alone(self):
        import inspect
        alone = {}
        exec(inspect.getsource(read_order), alone)
        self.assertEqual(alone["read_order"]("/nowhere", "2027-04-20"), {})

    def test_the_file_is_there_whole_or_not_at_all(self):
        self.candidates(shows=0)
        with mock.patch("os.replace", side_effect=OSError("full")):
            self.night()
        self.assertEqual((self.order(), os.listdir(self.folder), self.result()["films"]), (None, ["candidates.json"], "order.json can't be written"))


class Off(unittest.TestCase):
    def test_off_means_no_thread_no_request_and_no_file(self):
        from automatic.__main__ import make_rows
        with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryDirectory() as data:
            d = types.SimpleNamespace(switches={"rows": False}, store=Store(os.path.join(data, "a.db")), asker=None, clock=None, viewer=None, ready=None, private=tmp)
            with mock.patch.dict(os.environ, {"ROWS_DIR": tmp}):
                self.assertIsNone(make_rows(d))
                d.switches["rows"] = True
                self.assertIsNotNone(make_rows(d))
                os.environ["ROWS_DIR"] = ""
                with mock.patch("automatic.__main__.log") as said:
                    self.assertIsNone(make_rows(d))
                self.assertIn("ROWS_DIR", said.call_args[0][0])
                os.environ.update(ROWS_DIR=tmp, DECIDER_DAYS="Queen's Day=soon")
                with mock.patch("automatic.__main__.log") as said:
                    self.assertEqual(make_rows(d).days, rows.US_DAYS)
                self.assertIn("DECIDER_DAYS", said.call_args[0][0])
            self.assertEqual(os.listdir(tmp), [])


if __name__ == "__main__":
    unittest.main()
