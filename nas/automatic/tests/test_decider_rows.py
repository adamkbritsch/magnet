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
from automatic.decider.known import Known
from automatic.decider.rows import _changed as changed_row
from automatic.decider.rows import RowsJob, read_candidates
from automatic.decider.styles import Fault, Reply
from automatic.store import Store
from test_decider_known import Catalogue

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


def read_order(path, day):
    """The script's own rule (rows_exchange.py): a list of different numbers, for this day."""
    with open(path) as f:
        order = json.load(f)
    if type(order["version"]) is not int or order["version"] != 2 or order["for"] != day:
        return {}
    for ids in order["rows"].values():
        if not isinstance(ids, list) or any(type(i) is not int for i in ids) or len(set(ids)) != len(ids):
            raise ValueError("ids are not a list of different numbers")
    return order["rows"]


class Night(unittest.TestCase):
    LEAST = 2                   # most of these nights have few titles; the real number has its own tests

    def setUp(self):
        least = mock.patch.object(rows, "LEAST", self.LEAST)
        least.start()
        self.addCleanup(least.stop)
        self.catalogue, self.shown = Catalogue(), {}
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)
        self.folder = os.path.join(self.tmp, "rows")
        os.makedirs(self.folder)
        self.store = Store(os.path.join(self.tmp, "automatic.db"))
        self.addCleanup(self.store.close)
        save(self.store, Connection("c1", "openai", "http://127.0.0.1:9", "made-up-1", True))
        self.ai, self.lines, self.why_not, self.tried = AI(self), [], "", {"films": {}, "shows": {}}
        self.at("2027-04-20", "03:29")
        self.job = self.make()

    def make(self, **kw):
        clock = OwnerClock(ZONE, lambda: self.now)
        asker = Asker(self.store, KeyFile(self.tmp), clock, self.lines.append, send=self.ai.send)
        return RowsJob(self.store, asker, clock, self.folder, lambda: (["2027-01-01: \"ships\""], ["Films: 3."], [], self.tried), lambda: self.why_not,
                       self.lines.append, private=self.tmp, rng=random.Random(4), known=Known(self.catalogue), **kw)

    def at(self, day, hhmm):
        self.now = datetime.fromisoformat(f"{day}T{hhmm}:00").replace(tzinfo=ZoneInfo(ZONE)).timestamp()

    def path(self, name="candidates.json"):
        return os.path.join(self.folder, name)

    def candidates(self, films=12, shows=12, made=None, **kw):
        def row(name, first, n, word):
            for i in range(first, first + n):
                if f"tt{i}" not in self.catalogue.titles:
                    self.catalogue.put(**{f"tt{i}": (("drama",), 7.0, 9000)})
            return {"shown": self.shown.get(name, list(range(first, first + min(n, 20)))), "titles": [
                {"id": first + i, "imdb": f"tt{first + i}", "title": f"{word} {i}", "year": 2001, "minutes": 100, "seasons": None,
                 "came": int(self.now - 9 * DAY), "plays": 0, "episodes": None} for i in range(n)]}
        self.film_ids, self.show_ids = list(range(1000, 1000 + films)), list(range(5000, 5000 + shows))
        made = made or self.now - 540
        doc = {"version": 2, "made": datetime.fromtimestamp(made, ZoneInfo("UTC")).strftime("%Y-%m-%dT%H:%M:%SZ"),
               "rows": {"films": row("films", 1000, films, "Quiet Bay"), "shows": row("shows", 5000, shows, "Kestrel")}, **kw}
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

    def next_night(self, day, taken=True):
        """taken: the script put last night's order into Plex."""
        self.shown = self.order()["rows"] if taken and self.order() else {}
        self.at(day, "03:29")
        self.ai.asked.clear()

    def by_hand(self):
        """Its answer, once what it started has ended."""
        why = self.job.start()
        for _ in range(1000):
            if not self.job.running:
                return why
            time.sleep(0.005)
        self.fail("it never ends")

    def films(self, **facts):
        """What the catalogue knows of films by their number: f3=("horror",) or f3=(("horror",), 8.1, 12000)."""
        for n, what in facts.items():
            self.catalogue.put(**{f"tt{1000 + int(n[1:])}": what if what and isinstance(what[0], tuple) else (what, 7.0, 9000)})


class Ordering(Night):
    def test_a_night(self):
        self.candidates(films=100, shows=12)
        self.night()
        self.assertEqual([len(r["ids"]) for r in self.ai.asked], [34, 33, 33, 30, 12])
        order = self.order()
        self.assertEqual((order["version"], order["for"]), (2, "2027-04-20"))
        self.assertEqual(order["rows"]["films"], [1000 + n for n in range(99, 69, -1)], "ten, twenty more, and no other")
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

    def test_what_the_ai_did_not_name_fills_the_row_in_the_plain_order(self):
        self.candidates(films=40, shows=0)
        send = self.ai.send

        def four(*a):
            reply, took = send(*a)
            answer = json.loads(reply.text)
            return Reply(json.dumps({**answer, "next": answer["next"][:2]}), "", 100, 20), took
        self.job.asker.send = four
        self.night()
        self.assertEqual(self.order()["rows"]["films"], [1000 + n for n in (*range(39, 27, -1), *range(18))])

    def test_the_best_120_are_asked_about(self):
        self.candidates(films=200, shows=0)
        self.films(f150=(("drama",), 9.0, 90000), f160=(("drama",), 9.4, 12), f3=(("drama",), 5.0, 90000), f170=(("drama",), None, 0))
        self.night()
        self.assertEqual([len(r["ids"]) for r in self.ai.asked], [40, 40, 40, 30])
        asked = {int(t.split()[-1]) for r in self.ai.asked for t in r["titles"]}
        self.assertEqual(asked, {150, 160, *range(119)} - {3}, "twelve votes pull it up a little, no score is one in the middle, and the newest come first")
        self.assertEqual([title for _, title, _ in self.store.decider_orders("2027-04-20")[0]["plain"][:3]], ["Quiet Bay 150", "Quiet Bay 160", "Quiet Bay 0"])

    def test_a_third_of_one_genre_when_there_are_others(self):
        self.candidates(films=200, shows=0)
        self.films(**{f"f{n}": ("comedy", "drama") for n in range(130, 160)}, **{f"f{n}": () for n in range(160, 170)})
        self.night()
        asked = {int(t.split()[-1]) for r in self.ai.asked for t in r["titles"]}
        self.assertEqual(asked, {*range(80), *range(130, 170)}, "40 dramas, 30 comedies, 10 of no known genre; then dramas fill what is left")

    def test_the_file_is_not_asked_for_genres_or_scores(self):
        doc = self.candidates(films=12, shows=0)
        for t in doc["rows"]["films"]["titles"]:
            t.update(genres=["Western"], score=1.0, note="made up elsewhere")
        self.write(json.dumps(doc))
        self.films(f3=(("crime", "drama"), 6.24, 800), f4=((), None, 0))
        self.night()
        page = self.ai.asked[0]["page"]
        self.assertNotIn("western", page.casefold())
        self.assertNotIn("elsewhere", page)
        line = lambda n: next(line for line in page.split("\n") if f"| Quiet Bay {n} |" in line).split(" | ")[3:]
        self.assertEqual([line(n)[i] for n in (3, 4) for i in (0, 3)], ["crime, drama", "6.2", "?", "?"])

    def test_without_a_catalogue_the_file_s_order_is_the_plain_one(self):
        self.job.known = Known()
        self.candidates(films=200, shows=0)
        self.night()
        self.assertEqual({int(t.split()[-1]) for r in self.ai.asked for t in r["titles"]}, set(range(120)))
        self.assertIn("| ? | 100 min |", self.ai.asked[0]["page"])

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

    def up_front(self):
        lines = [[cell.strip() for cell in line.split("|")] for line in self.ai.asked[0]["page"].splitlines() if " | Quiet Bay " in line]
        return {int(line[1].split()[-1]): int(cell[0]) for line in lines for cell in line if cell.endswith(" of 7")}

    def test_up_front_counts_the_nights(self):
        for day in range(20, 25):
            self.next_night(f"2027-04-{day}")
            self.candidates(films=12, shows=0)
            self.night()
        self.assertEqual(self.up_front(), {**dict.fromkeys(range(4, 12), 4), 3: 3, 2: 3, 1: 1, 0: 1}, "after three nights two new ones came in")
        for day in range(25, 31):
            self.next_night(f"2027-04-{day}")
            self.candidates(films=12, shows=0)
            self.night()
        self.assertEqual(len(self.store.get("decider.rows")["fronts"]), 7)

    def test_a_night_with_the_plain_row_is_not_one_up_front(self):
        for day, taken in ((20, False), (21, True), (22, False), (23, True)):
            self.next_night(f"2027-04-{day}", taken)
            self.candidates(films=12, shows=0)
            self.night()
        self.assertEqual(self.up_front(), {**dict.fromkeys(range(2, 12), 2), 1: 0, 0: 0})
        self.assertEqual([len(day.get("films", [])) for day in self.store.get("decider.rows")["fronts"].values()], [0, 10, 0, 10])

    def test_our_order_is_known_with_a_title_gone_and_after_one_by_hand(self):
        self.candidates(films=30, shows=0)
        self.night()
        first = self.order()["rows"]["films"]
        self.at("2027-04-20", "10:00")
        self.candidates(films=28, shows=0)
        self.by_hand()
        self.assertNotEqual(self.order()["rows"]["films"][:10], first[:10], "another order, which the script didn't take")
        self.next_night("2027-04-21")
        self.shown = {"films": first[:4] + first[5:]}
        self.candidates(films=30, shows=0)
        self.night()
        self.assertEqual({n for n, nights in self.up_front().items() if nights}, {i - 1000 for i in first[:11]} - {first[4] - 1000})

    def stood(self):
        """{day: the numbers of the films kept for it}, and that each is told whole."""
        kept = self.store.get("decider.stood") or {}
        for day in kept.values():
            for i, *told in day.get("films", []):
                self.assertEqual(told, [f"tt{i}", f"Quiet Bay {i - 1000}", 2001])
        return {day: [i - 1000 for i, *_ in row["films"]] for day, row in kept.items()}

    def test_what_stood_in_front_is_kept_with_its_name_after_it_was_watched(self):
        self.candidates(films=30, shows=0)
        self.night()
        first = self.order()["rows"]["films"]
        self.assertEqual(self.stood(), {}, "Plex hasn't shown it yet")
        self.next_night("2027-04-21")
        self.shown = {"films": first[1:]}
        doc = self.candidates(films=30, shows=0)
        doc["rows"]["films"]["titles"] = [t for t in doc["rows"]["films"]["titles"] if t["id"] != first[0]]      # it was watched
        self.write(json.dumps(doc))
        self.night()
        self.assertEqual(self.stood(), {"2027-04-20": [i - 1000 for i in first[:11]]}, "the ten, and the one that moved up")

    def test_a_plain_night_is_not_kept(self):
        for day, taken in ((20, False), (21, True), (22, False), (23, True)):
            self.next_night(f"2027-04-{day}", taken)
            self.candidates(films=12, shows=0)
            self.night()
        self.assertEqual({day: len(films) for day, films in self.stood().items()}, {"2027-04-20": 10, "2027-04-22": 10})

    def test_eight_weeks_are_kept(self):
        self.store.put("decider.stood", {"2027-02-23": {"films": []}, "2027-02-24": {"films": []}, "2027-04-01": {"films": []}})
        self.at("2027-04-20", "03:29")
        self.candidates(films=12, shows=0)
        self.night()
        self.assertEqual(sorted(self.stood()), ["2027-02-23", "2027-02-24", "2027-04-01"])
        self.next_night("2027-04-21")
        self.candidates(films=12, shows=0)
        self.night()
        self.assertEqual(sorted(self.stood()), ["2027-02-24", "2027-04-01", "2027-04-20"])

    def test_an_order_from_before_the_names_were_kept(self):
        self.candidates(films=12, shows=0)
        self.night()
        self.store.update("decider.rows", lambda state: {k: v for k, v in state.items() if k != "about"})
        self.next_night("2027-04-21")
        self.candidates(films=12, shows=0)
        self.night()
        self.assertEqual(len(self.stood()["2027-04-20"]), 10, "they are in tonight's list")

    def test_only_the_last_orders_names_are_kept(self):
        for day in range(20, 26):
            self.next_night(f"2027-04-{day}")
            self.candidates(films=12 + day, shows=0)
            self.night()
        state = self.store.get("decider.rows")
        self.assertEqual(set(state["about"]), {str(i) for order in state["orders"] for ids in order.values() for i in ids})

    def with_films(self, **genres):
        """The file with films 0 to 11, some of them of other genres."""
        self.candidates(films=12, shows=0)
        self.films(**genres)

    def test_what_stands_behind_the_others_is_not_asked_about(self):
        self.tried = {"films": {"horror": (0, 4)}, "shows": {}}
        self.with_films(f10=("horror",), f4=("horror",))
        self.night()
        self.assertEqual({int(t.split()[-1]) for t in self.ai.asked[0]["titles"]}, set(range(12)) - {4, 10})
        self.assertEqual(self.order()["rows"]["films"], [1000 + n for n in (11, 9, 8, 7, 6, 5, 3, 2, 1, 0, 4, 10)], "in the plain order")

    def test_a_title_has_its_week_in_front(self):
        stood = {f"2027-04-{day}": {"films": self.film_ids_of(range(10))} for day in range(15, 20)}
        self.store.put("decider.rows", {"last": "2027-04-19", "result": {}, "fronts": stood})
        self.candidates(films=12, shows=0)
        self.night()
        self.assertEqual({int(t.split()[-1]) for t in self.ai.asked[0]["titles"]}, {10, 11}, "the other ten stood there for five nights")
        self.assertEqual(self.order()["rows"]["films"], [1011, 1010, *self.film_ids[:10]])

    def film_ids_of(self, numbers):
        return [1000 + n for n in numbers]

    def test_nothing_is_asked_when_one_title_is_left(self):
        gone = {f"f{n}": ("horror",) for n in range(11)}
        self.tried = {"films": {"horror": (0, 4)}, "shows": {}}
        self.with_films(**gone)
        self.night()
        self.assertEqual((self.ai.asked, self.order()["rows"]["films"][:2], self.result()["films"]), ([], [1011, 1000], "ordered"))

    def test_two_of_one_genre_among_the_first_six(self):
        self.with_films(**{f"f{n}": ("comedy",) for n in (11, 10, 9, 8, 3, 2)}, f7=("drama",), f6=("drama",), f5=("crime",), f4=(), f1=())
        self.night()
        self.assertEqual(self.order()["rows"]["films"][:10], [1000 + n for n in (11, 10, 7, 6, 5, 4, 9, 8, 3, 2)])

    def test_three_of_the_ten_are_new_there(self):
        stood = {f"2027-04-{day}": {"films": [1000 + n for n in range(21, 30)]} for day in (15, 16, 17)}
        self.store.put("decider.rows", {"last": "2027-04-19", "result": {}, "fronts": stood})
        self.candidates(films=30, shows=0)
        self.night()
        self.assertEqual([i - 1000 for i in self.order()["rows"]["films"]], [29, 28, 27, 26, 25, 24, 23, 20, 19, 18, 22, 21, *range(17, -1, -1)])

    def test_new_ones_when_the_ai_named_only_ten(self):
        stood = {f"2027-04-{day}": {"films": self.film_ids_of(range(20, 30))} for day in (15, 16, 17)}
        self.store.put("decider.rows", {"last": "2027-04-19", "result": {}, "fronts": stood})
        self.candidates(films=30, shows=0)
        self.films(f7=(("drama",), 8.8, 90000))
        send = self.ai.send

        def ten(*a):
            reply, took = send(*a)
            return Reply(json.dumps({**json.loads(reply.text), "next": []}), "", 100, 20), took
        self.job.asker.send = ten
        self.night()
        self.assertEqual([i - 1000 for i in self.order()["rows"]["films"][:14]], [29, 28, 27, 26, 25, 24, 23, 7, 0, 1, 22, 21, 20, 2], "the best of our own")

    def test_where_the_new_ones_come_from(self):
        titles = lambda *some: [{"id": n} for n in some]
        ten, nights = titles(*range(10)), dict.fromkeys(range(10), 3)
        changed = lambda after, **more: [t["id"] for t in changed_row(ten + after, lambda t: {**nights, **{int(k[1:]): v for k, v in more.items()}}.get(t["id"], 0))]
        rest = titles(10, 11, 12, 13)
        self.assertEqual(changed(rest), [0, 1, 2, 3, 4, 5, 6, 10, 11, 12, 7, 8, 9, 13])
        self.assertEqual(changed(rest, n0=2, n9=0), [0, 1, 2, 3, 4, 5, 6, 7, 9, 10, 8, 11, 12, 13], "two are new there already")
        self.assertEqual(changed(rest, n0=2, n1=2, n9=0), list(range(14)), "three are")
        self.assertEqual(changed(rest, n10=3, n12=3, n13=7), [0, 1, 2, 3, 4, 5, 6, 7, 8, 11, 9, 10, 12, 13], "there is only one new one")
        self.assertEqual(changed([]), list(range(10)))
        self.assertEqual([t["id"] for t in changed_row(ten[:9], lambda t: 3)], list(range(9)), "a short list stays as it is")

    def test_the_same_file_two_nights_is_one_night_up_front(self):
        self.candidates(films=12, shows=0)
        self.night()
        self.next_night("2027-04-21")
        self.candidates(films=12, shows=0)
        self.night()
        self.next_night("2027-04-22")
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
                "candidates.json has another version": lambda: self.candidates(version=1),
                "its time is missing": lambda: self.candidates(made_=1) and self.write(json.dumps({"version": 2, "rows": {}}))}
        for why, how in ways.items():
            self.next_night("2027-04-20")
            self.store.put("decider.rows", None)
            how()
            self.night()
            self.assertEqual((self.ai.asked, self.order(), self.result()), ([], None, {"films": why, "shows": why}))

    def test_a_row_of_one_title_or_of_none_needs_no_order(self):
        self.candidates(films=1, shows=0)
        self.night()
        self.assertEqual((self.ai.asked, self.order(), self.result()), ([], None, dict.fromkeys(("films", "shows"), "too few titles")))

    def test_what_is_wrong_in_the_file_costs_only_itself(self):
        doc = self.candidates(films=3, shows=0)
        titles = doc["rows"]["films"]["titles"]
        titles += [{"title": "no id"}, {"id": 7}, "x", None, dict(titles[0]), {"id": True, "title": "Quiet Bay 50"}, {"id": "s-9", "title": "Quiet Bay 60"},
                   {"id": 1060, "title": "Quiet Bay 60", "imdb": 5, "minutes": "long", "came": None, "episodes": 3}]
        doc["rows"]["shows"] = "none"
        self.write(json.dumps(doc))
        self.night()
        self.assertEqual(self.order()["rows"], {"films": [1060, 1002, 1001, 1000]}, "the script takes numbers only")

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
        self.night(until="03:39")
        self.assertEqual((len(self.ai.asked), self.order(), set(self.result().values())), (2, None, {"it can't be reached"}))

    def clock_of(self, asked):
        return [datetime.fromtimestamp(r["at"], ZoneInfo(ZONE)).strftime("%d %H:%M") for r in asked]

    def test_a_refused_night_is_asked_again_while_there_is_time(self):
        """An AI at home that has no room to start just now."""
        self.candidates()
        self.ai.answers = [503, 503]
        self.night()
        self.assertEqual(self.clock_of(self.ai.asked), ["20 03:30", "20 03:40", "20 03:50", "20 03:50"])
        self.assertEqual((self.order()["rows"]["films"], self.result()), (self.film_ids[::-1], {"films": "ordered", "shows": "ordered"}))

    def test_the_last_try_leaves_the_script_its_time(self):
        self.candidates()
        self.ai.answers = [503] * 9
        self.night()
        self.assertEqual((self.clock_of(self.ai.asked), self.order(), set(self.result().values())),
                         (["20 03:30", "20 03:40", "20 03:50"], None, {"it can't be reached"}))
        self.assertEqual(self.job.clock.iso(self.job.next_run()), "2027-04-21T03:30:00-06:00")
        self.ai.answers = []
        self.next_night("2027-04-21")
        self.candidates()
        self.night()
        self.assertEqual((self.clock_of(self.ai.asked), self.result()["films"]), (["21 03:30"] * 2, "ordered"))

    def test_a_refusal_outlives_a_restart_and_names_its_next_try(self):
        self.candidates()
        self.ai.answers = [503]
        self.night(until="03:31")
        self.job = self.make()
        self.assertEqual(self.job.clock.iso(self.job.next_run())[:16], "2027-04-20T03:40")
        self.night()
        self.assertEqual((self.clock_of(self.ai.asked), self.result()["shows"]), (["20 03:30", "20 03:40", "20 03:40"], "ordered"))

    def test_what_only_the_owner_can_put_right_is_not_asked_again(self):
        self.candidates()
        self.ai.answers = [402]
        self.night()
        self.assertEqual(self.clock_of(self.ai.asked), ["20 03:30"])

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


class Next(Night):
    """The status asks the job itself."""

    def next(self):
        return self.job.clock.iso(self.job.next_run())

    def test_the_job_goes_by_the_time_it_names(self):
        for day in ("2027-04-20", "2027-04-21"):
            self.assertEqual(self.next(), f"{day}T03:30:00-06:00")
            self.now = self.job.next_run() - 1
            self.candidates()
            asked = len(self.ai.asked)
            self.job.tick()
            self.assertEqual(len(self.ai.asked), asked)
            self.now += 1
            self.job.tick()
            self.assertEqual((len(self.ai.asked) > asked, self.result()["films"]), (True, "ordered"))

    def test_it_is_now_while_tonights_file_is_waited_for(self):
        self.at("2027-04-20", "03:34")
        self.job.tick()
        self.assertEqual(self.next(), "2027-04-20T03:34:00-06:00")

    def test_a_night_without_an_order_is_over_too(self):
        self.at("2027-04-20", "03:40")
        self.job.tick()
        self.assertEqual((self.result()["films"], self.next()), ("no candidates.json", "2027-04-21T03:30:00-06:00"))


class TheScriptsSide(Night):
    def test_an_answer_after_the_script_is_not_used_tomorrow(self):
        self.candidates()
        self.night()
        path = self.path("order.json")
        self.assertEqual(read_order(path, "2027-04-20")["films"], self.film_ids[::-1])
        self.assertEqual(read_order(path, "2027-04-21"), {})

    def test_the_file_is_there_whole_or_not_at_all(self):
        self.candidates(shows=0)
        with mock.patch("os.replace", side_effect=OSError("full")):
            self.night()
        self.assertEqual((self.order(), os.listdir(self.folder), self.result()["films"]), (None, ["candidates.json"], "order.json can't be written"))


class HowMany(Night):
    """The script uses an order of 20 to 30 titles."""
    LEAST = rows.LEAST

    def test_twenty_at_least(self):
        self.candidates(films=19, shows=20)
        self.night()
        self.assertEqual(self.result(), {"films": "too few titles", "shows": "ordered"})
        self.assertEqual({name: len(ids) for name, ids in read_order(self.path("order.json"), "2027-04-20").items()}, {"shows": 20})

    def test_thirty_at_most(self):
        self.candidates(films=31, shows=130)
        self.night()
        self.assertEqual({name: len(ids) for name, ids in read_order(self.path("order.json"), "2027-04-20").items()}, {"films": 30, "shows": 30})


class Off(unittest.TestCase):
    def test_off_means_no_thread_no_request_and_no_file(self):
        from automatic.__main__ import make_rows
        with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryDirectory() as data:
            d = types.SimpleNamespace(switches={"rows": False}, store=Store(os.path.join(data, "a.db")), asker=None, clock=None, viewer=None, ready=None, private=tmp, known=None)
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
