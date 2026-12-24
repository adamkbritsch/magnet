"""Past Sundays on paper: the page about what may leave as it would have been that night, what the plain rule would have picked from it, and
what was played in the four weeks after. By hand:

    python -m automatic.decider.paper --save [--pool FILE]                      asks Plex once, and keeps its answers in plex.json
    python -m automatic.decider.paper 2027-03-07 2027-03-14 [--pool FILE] [--room GB]

A replay asks nobody, the AI included, and changes nothing: the database is opened for reading only, and Plex's list is the saved copy. The
.nfo files, the links' numbers and Plex's list are always today's; plays, tags and arrivals are those of that night.

--pool: a file with a title's folder on each line. They stand in for the automated folders, which are nearly empty until the first sorting.
--room: how much has to leave on each of their volumes.

The reports hold titles. They stand in the data folder's decider/paper, and only counts are printed."""
import argparse
import json
import os
import random
import sqlite3
import sys
import threading
import time
from collections import Counter
from dataclasses import dataclass
from datetime import date, datetime

from ..store import Store
from .choose import GB, WEEK, kept, leaves, lists, room, staying
from .clock import US_DAYS, today_line
from .facts import DAY, Gatherer, NotKnown
from .goal import Volume
from .page import TITLE, numbered, one_line, page
from .stays import why
from .sunday import START
from .taste import counts, was_finished

AFTER = 28                              # days
SIZE, GOAL = 20_000 * GB, 90            # of the volumes on paper: the real ones say nothing about that night
PLEX = "plex.json"


class ReadOnly(Store):
    """The service's database, which this can't write to."""

    def __init__(self, path):
        self._db = sqlite3.connect(f"file:{path}?mode=ro", uri=True, check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        self._lock = threading.Lock()


class Saved:
    """Plex's answers from save()'s file. What isn't in it is no answer."""

    def __init__(self, path):
        with open(path, encoding="utf-8") as f:
            self._answers = json.load(f)

    def get(self, path):
        return self._answers[path]


class GivenPool(Gatherer):
    """These titles are taken for the ones in the automated folders, and all others for the owner's own."""
    pool = frozenset()

    def _automated(self, folder):
        return folder in self.pool


@dataclass(frozen=True)
class Night:
    pool: int
    may_go: int
    picks: list             # the plain rule's, as rows of choose.py
    missed: int             # how many of those somebody played in the weeks after
    text: str               # the report


def _write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(os.open(path + ".tmp", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o640), "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(path + ".tmp", path)


def save(gatherer, path):
    """Everything Plex answers while the facts are gathered now, into this file."""
    libraries, ask = gatherer.libraries, gatherer.get
    answers = {"/library/sections": {"Directory": [{"title": t, "key": k} for t, k in libraries.sections().items() if t in libraries.names]}}

    def get(path):
        answers[path] = ask(path)
        return answers[path]
    gatherer.get = get
    try:
        gatherer.gather()
    finally:
        gatherer.get = ask
    _write(path, json.dumps(answers))


def moment(clock, day):
    """When that Sunday's run would have begun, as an epoch."""
    hour, minute = map(int, START.split(":"))
    return datetime(day.year, day.month, day.day, hour, minute, tzinfo=clock.zone).timestamp()


def _table(heads, rows):
    cell = lambda v: "?" if v is None else str(v).replace("|", "/")
    return "\n".join(f"| {' | '.join(map(cell, row))} |" for row in (heads, ["---"] * len(heads), *rows))


def _played(decider, at, until):
    """{guid: its plays, everybody's} between these two moments."""
    out = {}
    for p in counts(decider.store.plays(at), decider.libraries.numbers(), until):
        if p["at"] > at:
            out.setdefault(p["guid"], []).append(p)
    return out


def sunday(fresh, decider, day, need):
    """The Night of that day. fresh: around.Surroundings. need: bytes that have to leave on each volume of the pool. NotKnown when the saved
    copy of Plex's list says too little."""
    clock, at = decider.clock, moment(decider.clock, day)
    facts, around = fresh(at)
    words, counted, _, _ = decider.viewer(at)
    pool = [t for t in facts.titles.values() if t.pool]
    stays = {t.guid: [r.code for r in why(t, around)] for t in pool}
    volumes = [Volume(chr(ord("A") + n), path, SIZE, SIZE * (100 - GOAL) // 100 - need, GOAL) for n, path in enumerate(sorted({t.volume for t in pool}))]
    rows = lists(facts, volumes, around)
    picks = leaves(rows.get("may_go", []), volumes)
    if some := staying(facts, volumes, around, fresh.whole, {}):
        rows["staying"] = some
    played = _played(decider, at, min(clock.clock(), at + AFTER * DAY))
    picked, free = {r["guid"] for r in picks}, sum(not codes for codes in stays.values())
    missed = sum(g in played for g in picked)

    def said(guid):
        """What that night's list had to say about a title."""
        if guid in picked:
            return "picked"
        if guid in stays:
            return f"stayed: {', '.join(stays[guid])}" if stays[guid] else "could have gone"
        return "not in the pool" if guid in facts.titles else "not here that night"
    names, after, given = decider.store.titles(), [], ""
    if isinstance(fresh.gatherer, GivenPool):
        many = "every title" if len(pool) == len(facts.titles) else f"{len(pool)} of the {len(facts.titles)} titles"
        given = f"As if {many} were Visiting, so this is not what would leave. "
    for guid, plays in sorted(played.items(), key=lambda one: one[1][0]["at"]):
        t, known = facts.titles.get(guid), names.get(guid) or {}
        after.append((one_line(t.title if t else known.get("title") or "?", TITLE), t.year if t else known.get("year"),
                      " and ".join(who for who, by_owner in (("the owner", True), ("somebody else", False)) if any((p["account_id"] == decider.owner) == by_owner for p in plays)),
                      "yes" if any(map(was_finished, plays)) else "no", said(guid)))
    parts = [f"# {day.isoformat()}",
             f"{given}As if {need // GB} GB had to leave on each volume. The .nfo files, the links' numbers and Plex's list are today's; plays, tags and arrivals are "
             "those of that night. Nobody was asked.",
             "## The pool", f"Titles: {len(pool)}. May go: {free}. Why the others stay, a title under each of its reasons:",
             _table(("rule", "titles"), Counter(code for codes in stays.values() for code in codes).most_common()),
             "## What the plain rule would have picked",
             _table(("title", "year", "GB", "keep", "last played", "played in the weeks after"),
                    [(r["title"], r["year"], r["size"], r["keep"], r["last played"], "yes" if r["guid"] in played else "no") for r in picks]),
             f"## Played in the {AFTER // 7} weeks after"]
    if (passed := int((clock.clock() - at) // DAY)) < AFTER:
        parts.append(f"They aren't over: only {passed} days have passed.")
    parts += [_table(("title", "year", "who", "finished", "that night"), after), "## The page"]
    if rows:
        text = page("choose", today_line(day, fresh.days or US_DAYS), (words, counted), numbered(rows, random.Random(day.isoformat())),
                    {"Room": room(volumes, "", WEEK), "Kept for good": kept(facts.own)})
        parts.append(f"~~~~\n{text}~~~~")
    else:
        parts.append("There was nothing to ask about.")
    return Night(len(pool), free, picks, missed, "\n\n".join(parts) + "\n")


def _day(text, clock):
    try:
        day = date.fromisoformat(text)
    except ValueError:
        raise ValueError(f"{text} is no date: YYYY-MM-DD") from None
    if day.weekday() != 6:
        raise ValueError(f"{text} is no Sunday")
    if moment(clock, day) >= clock.clock():
        raise ValueError(f"{text} hasn't come yet")
    return day


def run(a, fresh, decider, data, say):
    """The reports for a.days, or none when one of them can't be. Returns the exit code."""
    try:
        days = [_day(text, decider.clock) for text in a.days]
        for day in days:
            night = sunday(fresh, decider, day, a.room * GB)
            _write(os.path.join(data, "decider", "paper", f"{day.isoformat()}.md"), night.text)
            say(f"{day.isoformat()}: {night.pool} in the pool, {night.may_go} may go, {len(night.picks)} picked, {night.missed} of them played "
                f"in the {AFTER // 7} weeks after")
    except ValueError as e:
        say(str(e))
        return 2
    except NotKnown as e:
        say(f"{e}: --save asks Plex again, with the same pool")
        return 1
    return 0


def pool_of(path):
    with open(path, encoding="utf-8") as f:
        return frozenset(line.strip().rstrip("/") for line in f if line.strip() and not line.startswith("#"))


def arguments(argv):
    a = argparse.ArgumentParser(prog="python -m automatic.decider.paper", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    a.add_argument("days", nargs="*", metavar="YYYY-MM-DD", help="Sundays that have passed")
    a.add_argument("--save", action="store_true", help="ask Plex for its list now, and make no report")
    a.add_argument("--pool", help="a file with a title's folder on each line")
    a.add_argument("--room", type=int, default=500, choices=range(1, SIZE * (100 - GOAL) // 100 // GB + 1), metavar="GB")
    return a.parse_args(argv)


def main(argv):
    from ..__main__ import coming_days, named_libraries, owner_account, owner_clock, plex_access
    from ..catalogue import Catalogue
    from ..nfo.dryrun import library
    from ..nfo.lists import Lists
    from ..seasons import Plex
    from .around import Surroundings
    from .known import Known
    from .service import Decider
    from .tag import Tags
    a, data = arguments(argv), os.environ.get("DATA_DIR", "/data")
    copy = os.path.join(data, "decider", "paper", PLEX)
    if a.save:
        if not (px := plex_access()):
            raise SystemExit("no Plex: PLEX_URL and PLEX_PREFS are needed")
        plex = Plex(*px, timeout=20)
    elif os.path.exists(copy):
        plex = Saved(copy)
    else:
        raise SystemExit("there is no saved copy of Plex's list: --save makes one")
    store, nfo, (clock, zone) = ReadOnly(os.path.join(data, "automatic.db")), library(data), owner_clock()
    nfo.store = store
    # No key and no Asker: from here the AI can't be reached.
    decider = Decider(store, None, None, clock, zone=zone, switches={}, libraries=named_libraries(plex), private=os.path.join(data, "decider"), log=print,
                      owner=owner_account(), known=Known(Catalogue(data)))
    gatherer = (GivenPool if a.pool else Gatherer)(store, plex.get, decider.libraries, nfo.paths, nfo.roots, nfo.read, Tags(store, decider.owner, clock=clock),
                                                  decider.owner, clock, decider.known, wait=lambda: time.sleep(1 if a.save else 0))
    if a.pool:
        gatherer.pool = pool_of(a.pool)
    if a.save:
        save(gatherer, copy)
        print("Plex's list is saved")
        return 0
    episodes = Lists(nfo, None, None)
    return run(a, Surroundings(gatherer, None, lambda folder: episodes.get(folder)[0], None, None, None, coming_days()), decider, data, print)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
