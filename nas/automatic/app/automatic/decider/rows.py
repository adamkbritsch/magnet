"""The two rows "Recommended for You", ordered by the AI at night.

The script that puts the rows into Plex and this job meet in two files: it leaves candidates.json, and it takes
order.json if that is for this very day. Whatever goes wrong here, there is no order, and the script uses its own.

The script lists every title the owner hasn't seen, with nothing but what Plex counted itself. Genres and scores come from the
catalogue, and what an AI is asked about is chosen here."""
import json
import os
import random
import threading
import time
from datetime import date, datetime, timedelta, timezone
from statistics import median
from typing import NamedTuple

from .clock import US_DAYS, today_line
from .page import form_for, numbered, one_line, rows_cells, rows_page, system_text
from .check import rows_check
from .taste import never

STATE = "decider.rows"
STOOD, KEPT = "decider.stood", timedelta(days=56)       # {night: {row: [[id, IMDb id, title, year]]}} of what really stood in front
ROWS = ("films", "shows")
VERSION = 2                 # of both files
START, WAIT, LAST, ANSWERED, READ = "03:30", "03:40", "03:57", "03:59", "04:00"      # READ: when the script reads the order
LEAST_S = 120               # from LAST to ANSWERED: with less than this left nothing is asked
AGAIN_S = 10 * 60           # after a fault that may pass, such as an AI at home without room to start, a night with no order is tried again until LAST
PART, BEST, WINNERS = 40, 120, 10
LEAST, MOST = 20, 30        # the script uses no order with fewer titles, and no title after the thirtieth
FIELDS = ("id", "title", "year", "minutes", "seasons", "came", "plays", "episodes")     # of the script's file; nothing else in it is read
FEW_VOTES = 5000            # with this many votes a score counts half, and the middle of the row the other half
ORDERS = 3                  # so many of the last orders are kept, to see whether the script took one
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


def _is_id(value):
    return type(value) is int


def _row(doc, name, known):
    """(the ids shown now, the titles in the plain order). An entry without an id or a title is left out, and so is a second one."""
    row = doc["rows"].get(name) if isinstance(doc.get("rows"), dict) else None
    shown, titles = (row.get(k) if isinstance(row, dict) else None for k in ("shown", "titles"))
    there = {}
    for t in titles if isinstance(titles, list) else ():
        if isinstance(t, dict) and _is_id(t.get("id")) and isinstance(t.get("title"), str) and one_line(t["title"]):
            there.setdefault(t["id"], t)
    return [i for i in shown if _is_id(i)] if isinstance(shown, list) else [], _plain(list(there.values()), known)


def _plain(titles, known):
    """The same titles with what the catalogue knows of them, the best score first. A score of few votes is pulled to the middle of
    the row, and a title without one stands in the middle; of two alike the one that stands first in the file comes first."""
    ids = [t["imdb"] if isinstance(t.get("imdb"), str) else "" for t in titles]
    found = known.many(ids)
    scores = [one.score for one in found.values() if one.score is not None]
    middle = median(scores) if scores else 0

    def weight(one):
        return (one.score * one.votes + middle * FEW_VOTES) / (one.votes + FEW_VOTES) if one and one.score is not None else middle
    facts = [found.get(i) for i in ids]
    rows = [{**{k: t.get(k) for k in FIELDS}, "imdb": i, "genres": one.genres if one else (), "score": one.score if one else None}
            for t, i, one in zip(titles, ids, facts)]
    return [row for _, row in sorted(zip(map(weight, facts), rows), key=lambda pair: -pair[0])]


def _asked_about(titles):
    """The best 120, a third of them of one main genre at most, as long as there are others."""
    chosen, over, many = [], [], {}
    for t in titles:
        main = _main(t)
        many[main] = many.get(main, 0) + 1
        (over if main and many[main] > BEST // 3 else chosen).append(t["id"])
    chosen = {*chosen[:BEST], *over[:max(0, BEST - len(chosen))]}
    return [t for t in titles if t["id"] in chosen]


def _main(title):
    return next(iter(title["genres"]), None)


def _taken(shown, orders):
    """The newest of these orders that the script put into Plex, or None: what it shows is that order. Titles that went away since
    don't count."""
    there = set(shown)
    return next((ids for ids in reversed(orders) if [i for i in ids if i in there][:FRONT] == shown[:FRONT]), None) if shown else None


def _named(titles):
    """{an id as JSON keeps it: what still names the title once it was watched, and so is in no list any more}"""
    return {str(t["id"]): [t["imdb"], one_line(t["title"]), t["year"]] for t in titles}


def _nights(title, fronts):
    return sum(title["id"] in ids for ids in fronts)


def _two_of_a_genre(titles):
    """The same order, but among the first six at most two of one main genre: the third one stands behind them."""
    front, many = [], {}
    for t in titles:
        main = _main(t)
        if len(front) < TOP and (main is None or many.get(main, 0) < OF_ONE_GENRE):
            front.append(t)
            many[main] = many.get(main, 0) + 1
    there = {t["id"] for t in front}
    return front + [t for t in titles if t["id"] not in there]


def _changed(titles, nights):
    """The same order, but with enough new ones among the first ten. nights(title): how often it stood there lately."""
    front, after = titles[:FRONT], titles[FRONT:]
    old, come = [t for t in front if nights(t) > NEW], [t for t in after if nights(t) <= NEW]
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
    stood: dict             # {the last night: {name: the same and what was watched since, each with its name}}, for STOOD
    tried: dict             # taste.by_genre's
    page: object            # (tonight's cells) -> the page
    system: tuple           # system_text's
    until: float | None     # the epoch after which an answer is of no use
    ai: object              # ask.Session


class RowsJob:
    def __init__(self, store, asker, clock, folder, viewer, ready, log, *, private, known, days="", rng=None):
        """folder: where the two files are; viewer() -> (the owner's words, the counted lines, the last two weeks, taste.by_genre's);
        ready() -> "" or why nothing may be asked; private: the folder with the examples; known: known.Known; days: today_line's."""
        self.store, self.asker, self.clock, self.folder = store, asker, clock, folder
        self.viewer, self.ready, self.log, self.private, self.known = viewer, ready, log, private, known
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
            self._order_all(self._run(day, doc, until), result)
        except Exception as e:                  # its words could hold a title
            self.log(f"decider: ordering the rows by hand failed ({type(e).__name__})")
        finally:
            self.store.update(STATE, lambda state: {**(state or {}), "by_hand": {"at": at, "result": result}})
            self._busy.release()

    def _candidates(self):
        return read_candidates(os.path.join(self.folder, "candidates.json"), self.clock.clock())

    def next_run(self):
        """The epoch of the next run by itself: now, while tonight's is still to come. tick goes by it too."""
        state = self.store.get(STATE) or {}
        again = state.get("again")
        return self.clock.coming(START, LAST, "" if again else state.get("last", ""), rest=again or 0)

    def tick(self):
        if self.next_run() > self.clock.clock():
            return
        state, night = self.store.get(STATE) or {}, self.clock.now().date().isoformat()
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
                self._night(night, doc)
            finally:
                self._busy.release()

    def _local(self, at):
        return datetime.fromtimestamp(at, self.clock.zone)

    def _save(self, night, result, fronts, done=True, again=None):
        """again: the epoch of this night's next try."""
        self.store.update(STATE, lambda state: {**(state or {}), "last": night, "result": result, "fronts": fronts, "again": again})
        if done:
            self.log(f"decider: the rows of {night}: " + "; ".join(f"{name}: {why}" for name, why in result.items()))

    def _night(self, night, doc):
        run, result = self._run(night, doc, self.clock.at(ANSWERED)), dict.fromkeys(ROWS, "it broke off")
        self._save(night, result, run.fronts, done=False)       # before the first question: a crash asks nothing twice
        if run.stood:
            first = (date.fromisoformat(night) - KEPT).isoformat()
            self.store.update(STOOD, lambda kept: {d: row for d, row in {**(kept or {}), **run.stood}.items() if d >= first})
        self._order_all(run, result)
        passes = run.ai.over and run.ai.fault.kind == "later" and "ordered" not in result.values()
        self._save(night, result, run.fronts, again=self.clock.clock() + AGAIN_S if passes else None)

    def _run(self, day, doc, until):
        rows, state = {name: _row(doc, name, self.known) for name in ROWS}, self.store.get(STATE) or {}
        shown_on = (self._local(doc["at"]) - SHOWN_FROM).date().isoformat()
        first = (date.fromisoformat(day) - timedelta(days=NIGHTS)).isoformat()
        fronts, orders = state.get("fronts") or {}, state.get("orders") or []
        taken = {name: ids for name, (shown, _) in rows.items() if (ids := _taken(shown, [o[name] for o in orders if name in o]))}
        ours = {name: rows[name][0][:FRONT] for name in taken}
        fronts = {**fronts, shown_on: {**fronts.get(shown_on, {}), **ours}}     # the plain row's nights are none of an AI's page
        fronts = {d: fronts[d] for d in sorted(fronts)[-NIGHTS:] if d >= first}
        about = {**_named(t for _, titles in rows.values() for t in titles), **state.get("about", {})}
        stood = {name: [[i, *about.get(str(i), ("", "", None))] for i in dict.fromkeys(ids[:FRONT] + ours[name])]
                 for name, ids in taken.items()}
        words, counted, lately, tried = self.viewer()

        def page(tonight):
            return rows_page(today_line(self.clock.now().date(), self.days), (words, counted), lately, tonight)
        return Run(day, doc["made"], rows, fronts, {shown_on: stood} if stood else {}, tried, page, system_text("rows", self.private), until, self.asker.session())

    def _order_all(self, run, result):
        """Fills result: "ordered", or why not, for each row. What the script may take is remembered."""
        order = {}
        for name, (_, titles) in run.rows.items():
            try:
                result[name] = self._order_one(run, name, titles, order) if len(titles) >= LEAST else "too few titles"
            except Exception as e:              # its words could hold a title
                self.log(f"decider: the row {name} broke off ({type(e).__name__})")
        if order:
            self.store.update(STATE, lambda state: self._remembered(state or {}, order, _named(t for _, titles in run.rows.values() for t in titles)))

    @staticmethod
    def _remembered(state, order, names):
        orders, about = [*state.get("orders", []), order][-ORDERS:], {**state.get("about", {}), **names}
        ids = {str(i) for one in orders for row in one.values() for i in row}
        return {**state, "orders": orders, "about": {i: about[i] for i in about if i in ids}}

    def _order_one(self, run, name, titles, order):
        """order: what the file holds so far; this row is added to it."""
        ordered, why = None, self.ready()       # again for each: the connection may be another one by now
        if not why:
            ordered = self._order(run, name, titles)
            why = "" if ordered else run.ai.why
        if ordered:
            order[name] = ordered
            why = self._write(run.day, run.made, order)
        self.store.decider_order_put(run.day, name, why, [[t["id"], one_line(t["title"]), t["year"]] for t in titles[:MOST]], ordered)
        return why or "ordered"

    def _order(self, run, name, titles):
        """The ids in the AI's order and then the plain one, as many as the script takes, or None."""
        fronts = [day.get(name, []) for day in run.fronts.values()]
        behind, got = {t["id"] for t in titles if self._behind(t, fronts, run.tried[name])}, []
        ahead = [t for t in titles if t["id"] not in behind]
        if len(ahead) > 1:
            got = self._best(run, name, ahead, fronts)
            if got is None:
                return None
            place = {i: n for n, i in enumerate(got)}
            ahead.sort(key=lambda t: place.get(t["id"], len(got)))
        ahead = _changed(_two_of_a_genre(ahead[:FRONT]) + ahead[FRONT:], lambda t: _nights(t, fronts))
        return [t["id"] for t in ahead + [t for t in titles if t["id"] in behind]][:MOST]

    @staticmethod
    def _behind(t, fronts, tried):
        """What the page says nothing of: it follows behind the others."""
        return _nights(t, fronts) >= LONG or never(t["genres"], tried)

    def _best(self, run, name, titles, fronts):
        """The ids the AI named, the best first, or None."""
        best = _asked_about(titles)
        parts = -(-len(best) // PART)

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
