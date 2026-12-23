"""The two rows "Recommended for You", ordered by the AI at night.

The script that puts the rows into Plex and this job meet in two files: it leaves candidates.json, and it takes
order.json if that is from this very night. Whatever goes wrong here, there is no order, and the script uses its own."""
import json
import os
import random
import threading
import time
from datetime import date, datetime, timedelta, timezone
from typing import NamedTuple

from .clock import US_DAYS, today_line
from .page import form_for, genres, numbered, one_line, rows_cells, rows_page, system_text
from .check import rows_check
from .taste import never

STATE = "decider.rows"
ROWS = ("films", "shows")
VERSION = 1
START, WAIT, LAST, ANSWERED, READ = "03:30", "03:40", "03:57", "03:59", "04:00"      # READ: when the script reads the order
LEAST_S = 120               # from LAST to ANSWERED: with less than this left nothing is asked
PART, BEST, WINNERS = 40, 120, 10
STALE_S = 48 * 3600
FRONT, NIGHTS, LONG = 10, 7, 5       # a title that stood among the first ten on 5 of 7 nights had its week
TOP, OF_ONE_GENRE = 6, 2
NEW, FRESH = 2, 3                   # one that stood there on at most 2 is new there, and at least three of the ten are
SHOWN_FROM = timedelta(hours=4)     # what the script calls shown went up at the last 04:00
TICK_S = 30


def read_candidates(path, now):
    """(the script's file with its time as "at", "") or (None, why)."""
    try:
        with open(path, encoding="utf-8") as f:
            doc = json.load(f)
    except FileNotFoundError:
        return None, "no candidates.json"
    except (OSError, ValueError, RecursionError):
        return None, "candidates.json can't be read"
    if not isinstance(doc, dict) or doc.get("version") != VERSION:
        return None, "candidates.json has another version"
    try:
        made = datetime.fromisoformat(doc.get("made"))
        at = (made if made.tzinfo else made.replace(tzinfo=timezone.utc)).timestamp()
    except (TypeError, ValueError, OverflowError):
        return None, "its time is missing"
    if now - at > STALE_S:
        return None, "candidates.json is too old"
    return {**doc, "at": at}, ""


def read_order(path, day):
    """The rule for the script, to copy: {"films": [ids], "shows": [ids]}, only what was ordered for this day
    ("2027-04-20", the owner's date). A row that isn't there keeps the plain order."""
    import json
    try:
        with open(path, encoding="utf-8") as f:
            order = json.load(f)
        if order["version"] == 1 and order["for"] == day:
            return {name: ids for name, ids in order["rows"].items() if isinstance(ids, list)}
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        pass
    return {}


def _is_id(value):
    return type(value) in (int, str)


def _row(doc, name):
    """(the ids shown now, the titles in the plain order). An entry without an id or a title is left out, and so is a second one."""
    row = doc["rows"].get(name) if isinstance(doc.get("rows"), dict) else None
    shown, titles = (row.get(k) if isinstance(row, dict) else None for k in ("shown", "titles"))
    known = {}
    for t in titles if isinstance(titles, list) else ():
        if isinstance(t, dict) and _is_id(t.get("id")) and isinstance(t.get("title"), str) and one_line(t["title"]):
            known.setdefault(t["id"], t)
    return [i for i in shown if _is_id(i)] if isinstance(shown, list) else [], list(known.values())


def _nights(title, fronts):
    return sum(title["id"] in ids for ids in fronts)


def _two_of_a_genre(titles):
    """The same order, but among the first six at most two of one main genre: the third one stands behind them."""
    front, many = [], {}
    for t in titles:
        main = (genres(t.get("genres")) or [None])[0]
        if len(front) < TOP and (main is None or many.get(main, 0) < OF_ONE_GENRE):
            front.append(t)
            many[main] = many.get(main, 0) + 1
    there = {t["id"] for t in front}
    return front + [t for t in titles if t["id"] not in there]


def _score(title):
    score = title.get("score")
    return score if type(score) in (int, float) else 0


def _changed(titles, named, nights):
    """The same order, but with enough new ones among the first ten. named: how many of the titles the AI put in order: those come
    first, then the others by score. nights(title): how often it stood there lately."""
    front, after = titles[:FRONT], titles[FRONT:]
    old, behind = [t for t in front if nights(t) > NEW], max(0, named - FRONT)
    come = [t for t in after[:behind] + sorted(after[behind:], key=_score, reverse=True) if nights(t) <= NEW]
    n = min(max(0, FRESH - len(front) + len(old)), len(old), len(come))
    if not n or len(front) < FRONT:
        return titles
    moved = {t["id"] for t in old[-n:] + come[:n]}
    return [t for t in front if t["id"] not in moved] + come[:n] + old[-n:] + [t for t in after if t["id"] not in moved]


class Run(NamedTuple):
    """What one run's questions share."""
    day: str                # the owner's date the order is for
    made: str               # the candidates' own time
    rows: dict              # {name: (shown, titles)}
    fronts: dict            # {day: {name: what stood in front}}
    tried: dict             # taste.by_genre's
    page: object            # (tonight's cells) -> the page
    system: tuple           # system_text's
    until: float | None     # the epoch after which an answer is of no use
    ai: object              # ask.Session


class RowsJob:
    def __init__(self, store, asker, clock, folder, viewer, ready, log, *, private, days="", rng=None):
        """folder: where the two files are; viewer() -> (the owner's words, the counted lines, the last two weeks, taste.by_genre's);
        ready() -> "" or why nothing may be asked; private: the folder with the examples; days: today_line's."""
        self.store, self.asker, self.clock, self.folder = store, asker, clock, folder
        self.viewer, self.ready, self.log, self.private = viewer, ready, log, private
        self.days, self.rng = days or US_DAYS, rng or random.Random()
        self._busy = threading.Lock()

    def run(self, nap=time.sleep):
        while True:
            try:
                self.tick()
            except Exception as e:              # its words could hold a title
                self.log(f"decider: the rows' job failed ({type(e).__name__})")
            nap(TICK_S)

    @property
    def running(self):
        return self._busy.locked()

    def start(self):
        """Both rows now, by the owner's hand and through the night's own checks. "" or why not."""
        now, until = self.clock.now(), self.clock.at(START)
        if START <= now.strftime("%H:%M") < READ:
            return f"it runs by itself between {START} and {READ}"
        doc, why = self._candidates()
        why = why or self.ready()
        if why:
            return why
        if not self._busy.acquire(blocking=False):
            return "the rows are being ordered"
        threading.Thread(target=self._by_hand, args=(now.date().isoformat(), doc, until if self.clock.clock() < until else None),
                         name="rows-by-hand", daemon=True).start()
        return ""

    def _by_hand(self, day, doc, until):
        at, result = self.clock.clock(), dict.fromkeys(ROWS, "it broke off")
        try:
            self._order_all(self._run(day, doc, (self.store.get(STATE) or {}).get("fronts") or {}, until), result)
        except Exception as e:                  # its words could hold a title
            self.log(f"decider: ordering the rows by hand failed ({type(e).__name__})")
        finally:
            self.store.update(STATE, lambda state: {**(state or {}), "by_hand": {"at": at, "result": result}})
            self._busy.release()

    def _candidates(self):
        return read_candidates(os.path.join(self.folder, "candidates.json"), self.clock.clock())

    def tick(self):
        state = self.store.get(STATE) or {}
        night = self.clock.due(START, LAST, state.get("last", ""))
        if not night:
            return
        waits = self.clock.now().strftime("%H:%M") < WAIT
        doc, why = self._candidates()
        if waits and (why or self._local(doc["at"]).date().isoformat() != night):
            return
        why = why or self.ready()
        if why and waits:
            return
        if why:
            self._save(night, dict.fromkeys(ROWS, why), state.get("fronts") or {})
        elif self._busy.acquire(blocking=False):        # else the one by hand is about to end
            try:
                self._night(night, doc, state.get("fronts") or {})
            finally:
                self._busy.release()

    def _local(self, at):
        return datetime.fromtimestamp(at, self.clock.zone)

    def _save(self, night, result, fronts, done=True):
        self.store.update(STATE, lambda state: {**(state or {}), "last": night, "result": result, "fronts": fronts})
        if done:
            self.log(f"decider: the rows of {night}: " + "; ".join(f"{name}: {why}" for name, why in result.items()))

    def _night(self, night, doc, fronts):
        run, result = self._run(night, doc, fronts, self.clock.at(ANSWERED)), dict.fromkeys(ROWS, "it broke off")
        self._save(night, result, run.fronts, done=False)       # before the first question: a crash asks nothing twice
        self._order_all(run, result)
        self._save(night, result, run.fronts)

    def _run(self, day, doc, fronts, until):
        rows = {name: _row(doc, name) for name in ROWS}
        shown_on = (self._local(doc["at"]) - SHOWN_FROM).date().isoformat()
        first = (date.fromisoformat(day) - timedelta(days=NIGHTS)).isoformat()
        fronts = {**fronts, shown_on: {name: shown[:FRONT] for name, (shown, _) in rows.items()}}
        fronts = {d: fronts[d] for d in sorted(fronts)[-NIGHTS:] if d >= first}
        words, counted, lately, tried = self.viewer()

        def page(tonight):
            return rows_page(today_line(self.clock.now().date(), self.days), (words, counted), lately, tonight)
        return Run(day, doc["made"], rows, fronts, tried, page, system_text("rows", self.private), until, self.asker.session())

    def _order_all(self, run, result):
        """Fills result: "ordered", or why not, for each row."""
        order = {}
        for name, (_, titles) in run.rows.items():
            try:
                result[name] = self._order_one(run, name, titles, order) if len(titles) > 1 else "nothing to order"
            except Exception as e:              # its words could hold a title
                self.log(f"decider: the row {name} broke off ({type(e).__name__})")

    def _order_one(self, run, name, titles, order):
        """order: what the file holds so far; this row is added to it."""
        ordered, why = None, self.ready()       # again for each: the connection may be another one by now
        if not why:
            ordered = self._order(run, name, titles)
            why = "" if ordered else run.ai.why
        if ordered:
            order[name] = ordered
            why = self._write(run.day, run.made, order)
        self.store.decider_order_put(run.day, name, why, [[t["id"], one_line(t["title"]), t.get("year")] for t in titles[:PART]],
                                     ordered and ordered[:PART])
        return why or "ordered"

    def _order(self, run, name, titles):
        """The ids in the AI's order and then the plain one, or None."""
        fronts = [day.get(name, []) for day in run.fronts.values()]
        behind, got = {t["id"] for t in titles if self._behind(t, fronts, run.tried[name])}, []
        ahead = [t for t in titles if t["id"] not in behind]
        if len(ahead) > 1:
            got = self._best(run, name, ahead, fronts)
            if got is None:
                return None
            place = {i: n for n, i in enumerate(got)}
            ahead.sort(key=lambda t: place.get(t["id"], len(got)))
        ahead = _changed(_two_of_a_genre(ahead[:FRONT]) + ahead[FRONT:], len(got), lambda t: _nights(t, fronts))
        return [t["id"] for t in ahead + [t for t in titles if t["id"] in behind]]

    @staticmethod
    def _behind(t, fronts, tried):
        """What the page says nothing of: it follows behind the others."""
        series = t.get("series")
        return (isinstance(series, dict) and series.get("before_seen") is False or _nights(t, fronts) >= LONG
                or never(genres(t.get("genres")), tried))

    def _best(self, run, name, titles, fronts):
        """The ids the AI named, the best first, or None."""
        best, parts = titles[:BEST], -(-min(len(titles), BEST) // PART)

        def ask(part, some):
            return self._ask(run, f"{name} {part}".strip(), some, fronts)
        if parts > 1:
            winners = []
            for n in range(parts):              # every third title and so on: strong ones in each part
                part = best[n::parts]
                got = ask(f"{n + 1} of {parts}", part)
                if got is None and not run.ai.unusable:
                    return None
                winners += (got or [t["id"] for t in part])[:WINNERS]
            place = {t["id"]: n for n, t in enumerate(best)}
            best = [best[n] for n in sorted(place[i] for i in winners)]
        return ask("last" if parts > 1 else "", best)

    def _ask(self, run, part, titles, fronts):
        """The script's ids of one page's answer, the best first, or None."""
        now = self.clock.clock()
        numbers = numbered({"tonight": [{**t, "key": t["id"]} for t in titles]}, self.rng)["tonight"]
        tonight = [{"id": t["id"], **rows_cells(t, now, sum(t["key"] in ids for ids in fronts))} for t in numbers]
        got = run.ai.ask("rows", part, run.system[0], run.page(tonight), form_for("rows", {"tonight": tonight}), rows_check(tonight), run.system[1],
                         until=run.until, least=LEAST_S)
        keys = {t["id"]: t["key"] for t in numbers}
        return got and [keys[i] for i in [*(p["id"] for p in got["first"]), *got["next"]]]

    def _write(self, night, made, rows):
        """Whole or not at all. "" or why not."""
        path = os.path.join(self.folder, "order.json")
        tmp = path + ".tmp"
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump({"version": VERSION, "for": night, "candidates": made, "rows": rows}, f)
            os.replace(tmp, path)
        except OSError:
            if os.path.exists(tmp):
                os.remove(tmp)
            return "order.json can't be written"
        return ""
