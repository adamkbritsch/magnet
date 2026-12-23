"""The two rows "Recommended for You", ordered by the AI at night.

The script that puts the rows into Plex and this job meet in two files: it leaves candidates.json, and it takes
order.json if that is from this very night. Whatever goes wrong here, there is no order, and the script uses its own."""
import json
import os
import random
import time
from datetime import date, datetime, timedelta, timezone

from .clock import US_DAYS, today_line
from .page import form_for, numbered, one_line, rows_cells, rows_page, system_text
from .check import rows_check

STATE = "decider.rows"
ROWS = ("films", "shows")
VERSION = 1
START, WAIT, LAST, ANSWERED = "03:30", "03:40", "03:57", "03:59"      # the script reads the order at 04:00
LEAST_S = 120               # from LAST to ANSWERED: with less than this left nothing is asked
PART, BEST, WINNERS = 40, 120, 10
STALE_S = 48 * 3600
FRONT, NIGHTS = 10, 7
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


class RowsJob:
    def __init__(self, store, asker, clock, folder, viewer, ready, log, *, private, days="", rng=None):
        """folder: where the two files are; viewer() -> (the owner's words, the counted lines, the last two weeks); ready() -> ""
        or why nothing may be asked; private: the folder with the examples; days: today_line's."""
        self.store, self.asker, self.clock, self.folder = store, asker, clock, folder
        self.viewer, self.ready, self.log, self.private = viewer, ready, log, private
        self.days, self.rng = days or US_DAYS, rng or random.Random()

    def run(self, nap=time.sleep):
        while True:
            try:
                self.tick()
            except Exception as e:              # its words could hold a title
                self.log(f"decider: the rows' job failed ({type(e).__name__})")
            nap(TICK_S)

    def tick(self):
        state = self.store.get(STATE) or {}
        night = self.clock.due(START, LAST, state.get("last", ""))
        if not night:
            return
        waits = self.clock.now().strftime("%H:%M") < WAIT
        doc, why = read_candidates(os.path.join(self.folder, "candidates.json"), self.clock.clock())
        if waits and (why or self._local(doc["at"]).date().isoformat() != night):
            return
        why = why or self.ready()
        if why and waits:
            return
        if why:
            self._save(night, dict.fromkeys(ROWS, why), state.get("fronts") or {})
        else:
            self._night(night, doc, state.get("fronts") or {})

    def _local(self, at):
        return datetime.fromtimestamp(at, self.clock.zone)

    def _save(self, night, result, fronts, done=True):
        self.store.put(STATE, {"last": night, "result": result, "fronts": fronts})
        if done:
            self.log(f"decider: the rows of {night}: " + "; ".join(f"{name}: {why}" for name, why in result.items()))

    def _night(self, night, doc, fronts):
        rows = {name: _row(doc, name) for name in ROWS}
        shown_on = (self._local(doc["at"]) - SHOWN_FROM).date().isoformat()
        first = (date.fromisoformat(night) - timedelta(days=NIGHTS)).isoformat()
        fronts = {**fronts, shown_on: {name: shown[:FRONT] for name, (shown, _) in rows.items()}}
        fronts = {day: fronts[day] for day in sorted(fronts)[-NIGHTS:] if day >= first}
        words, counted, lately = self.viewer()
        system = system_text("rows", self.private)

        def page(tonight):
            return rows_page(today_line(self.clock.now().date(), self.days), (words, counted), lately, tonight)
        result, order = dict.fromkeys(ROWS, "it broke off"), {}
        self._save(night, result, fronts, done=False)           # before the first question: a crash asks nothing twice
        self.asker.new_night()
        for name, (_, titles) in rows.items():
            ordered, why = None, "nothing to order"
            if len(titles) > 1:
                ordered = self._order(name, titles, [day.get(name, []) for day in fronts.values()], page, system)
                why = "" if ordered else self.asker.why
                if ordered:
                    order[name] = ordered
                    why = self._write(night, doc["made"], order)
                self.store.decider_order_put(night, name, why, [[t["id"], one_line(t["title"]), t.get("year")] for t in titles[:PART]],
                                             ordered and ordered[:PART])
            result[name] = why or "ordered"
        self._save(night, result, fronts)

    def _order(self, name, titles, fronts, page, system):
        """The ids in the AI's order and then the plain one, or None."""
        best, parts = titles[:BEST], -(-min(len(titles), BEST) // PART)

        def ask(part, some):
            return self._ask(f"{name} {part}".strip(), some, fronts, page, system)
        if parts > 1:
            winners = []
            for n in range(parts):              # every third title and so on: strong ones in each part
                got = ask(f"{n + 1} of {parts}", best[n::parts])
                if got is None:
                    return None
                winners += got[:WINNERS]
            place = {t["id"]: n for n, t in enumerate(best)}
            best = [best[n] for n in sorted(place[i] for i in winners)]
        got = ask("last" if parts > 1 else "", best)
        return got and got + [t["id"] for t in titles if t["id"] not in set(got)]

    def _ask(self, part, titles, fronts, page, system):
        """The script's ids of one page's answer, the best first, or None."""
        now = self.clock.clock()
        numbers = numbered([{**t, "key": t["id"]} for t in titles], self.rng)
        tonight = [{"id": t["id"], **rows_cells(t, now, sum(t["key"] in ids for ids in fronts))} for t in numbers]
        got = self.asker.ask("rows", part, system[0], page(tonight), form_for("rows", tonight), rows_check(tonight), system[1],
                             until=self.clock.at(ANSWERED), least=LEAST_S)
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
