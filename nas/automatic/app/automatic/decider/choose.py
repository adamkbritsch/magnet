"""Sunday's page: what may go, the room, and what the owner keeps for good; and how much of the picks really leaves.

Which title may stand on a list is stays.py's to say. Paths, files and people are in a row for the service, and have no column."""
import re
from dataclasses import replace

from .keep import score
from .page import CELL, NEEDED, TITLE, WAITS, age, cut, genres, one_line
from .stays import holiday_of, may_ask, sundays, why

GB = 10 ** 9
MOST, STAYING, WEEK = 40, 10, 500 * GB       # titles on a list; what may leave in a week
AGAIN = 8                           # weeks until the same title is asked about once more
CHOICE = 1.5                        # the others on a shelf make its room when they are half as much again as what must leave
GENRES_NAMED, DECADES_NAMED = 8, 6
KINDS = {"movie": "film", "show": "show"}


def after(volumes, titles):
    """The volumes once these titles have left."""
    gone = {}
    for t in titles:
        gone[t.volume] = gone.get(t.volume, 0) + (t.bytes or 0)
    return [replace(v, free=v.free + gone.get(v.path, 0)) for v in volumes]


def _note(t, around, held):
    parts = []
    share = t.reached if t.kind == "movie" else t.episodes[0] / t.episodes[1] if t.episodes and 0 < t.episodes[0] < t.episodes[1] else None
    if share is not None:
        parts.append(f"stopped at {100 * share:.0f}%, {age(t.own_last, around.at)} ago".replace("today ago", "today"))
    if (name := holiday_of(t, around)) and "season_of_year" not in held:
        parts.append(f"holiday title: {name}")
    return "; ".join(parts)


def _row(t, around, shelf, reasons):
    note, points = _note(t, around, [r.code for r in reasons]), score(t, around.at, around.roles, around.back).points
    return {"title": one_line(t.title, TITLE), "year": t.year, "kind": KINDS[t.kind], "genres": ", ".join(genres(t.genres)) or None,
            "size": t.bytes and max(1, round(t.bytes / GB)), "shelf": shelf, "here": age(t.added, around.at),
            "put here by": "you" if t.guid in around.arrivals and t.guid not in around.back else "viewer", "played": t.played,
            "last played": age(t.own_last, around.at), "keep": points, "note": note,
            "rule": "; ".join([r.text for r in reasons] + [note] * bool(note)),
            "guid": t.guid, "folder": t.folder, "bytes": t.bytes, "units": len(t.units), "codes": [r.code for r in reasons], "last": t.last or 0}


def lists(facts, volumes, around, waits="", taken=()):
    """{the form's name of a list: its rows, those that would be missed least first}. Only what lies on a volume that needs room.
    waits: "" for the first question, else what the room is for (A to D). taken: what was picked already, by guid."""
    shelves, found = {v.path: v.shelf for v in volumes if v.must_leave}, {}
    for t in facts.titles.values():
        if not t.pool or t.volume not in shelves or t.guid in taken:
            continue
        reasons = why(t, around)
        name = "may_go" if not reasons else "protected" if waits and not why(t, around, waits) else ""
        if name:
            found.setdefault(name, []).append(_row(t, around, shelves[t.volume], reasons))
    found = {name: sorted(rows, key=lambda r: (r["keep"], -(r["bytes"] or 0), r["last"])) for name, rows in found.items()}
    if waits:
        found = _spared(found, volumes)
    found = {name: rows[:MOST] for name, rows in found.items() if rows}
    if waits:
        _needed([r for rows in found.values() for r in rows], volumes)
    return found


def _spared(found, volumes):
    """The second question's lists without the titles two or more rules speak for, on every shelf whose others are enough."""
    others = [r for rows in found.values() for r in [r for r in rows if len(r["codes"]) < 2][:MOST]]
    enough = {v.shelf for v in volumes if sum(r["bytes"] or 0 for r in others if r["shelf"] == v.shelf) >= CHOICE * v.must_leave}
    return {name: [r for r in rows if len(r["codes"]) < 2 or r["shelf"] not in enough] for name, rows in found.items()}


def _needed(rows, volumes):
    """A title without which the others of its shelf on this page are too small says so."""
    for v in volumes:
        there = [r for r in rows if r["shelf"] == v.shelf]
        total = sum(r["bytes"] or 0 for r in there)
        for r in there:
            if total >= v.must_leave > total - (r["bytes"] or 0):
                r["note"], r["rule"] = (f"{words}; {NEEDED}" if words else NEEDED for words in (r["note"], r["rule"]))


def staying(facts, volumes, around, whole, asked, moves=True):
    """The rows of "Staying": what the owner may be asked about this week. whole(title) -> it with its units. asked: {guid: when they were
    last asked}. moves: a title can be moved out of their own folder."""
    if any(around.at - at < sundays(1) for at in asked.values()):
        return []
    shelves, found = {v.path: v.shelf for v in volumes if v.must_leave}, []
    for t in sorted((t for t in facts.titles.values() if t.volume in shelves), key=lambda t: -(t.bytes or 0)):
        reasons = why(t, around, "A")
        if len(found) == STAYING or not reasons or not all(r.asks for r in reasons) or t.guid in asked and around.at - asked[t.guid] < sundays(AGAIN):
            continue
        if (t.pool or moves) and (because := may_ask(t := whole(t), around)):
            rules = [r.code for r in why(t, around) if r.gives]
            found.append({**_row(t, around, shelves[t.volume], []), "codes": rules, "stays because": because})
    return found


# What only the page calls so, once its own shelf has its volume's name: another shelf, a list, a code, an id, the `keep`.
_PAGES_WORDS = re.compile(r"\b[Ss]hel(?:f|ves) [A-Z]\b|\bMay[ -]go\b|\b[a-z]+_[a-z_]+|\b(?i:ids? \d|keep score|keep\W+(?:(?:is|of|at) )?\d)")
_SENTENCES = re.compile(r"(?<=[.!?])" + "".join(rf"(?<!\b{short}\.)" for short in ("Mr", "Mrs", "Ms", "Dr", "St", "Jr", "Sr", "Vol", "vs")) + " +(?![a-z])")
_SIZE = re.compile(r"(\d[\d,]*(?:\.\d+)?) ?([GT])B\b")
_VIEWER = re.compile(r"\b(?:the|this) viewer(?:(['’]s)\b| (has|is|was|does)(n['’]t)?\b)?", re.I)
_VIEWER_DOES = re.compile(r"\b(?:the|this) viewer (?!(?:has|is|was|does)\b)[a-z]+s\b", re.I)          # "watches": no "you" in front of that
_YOU = {"has": "have", "is": "are", "was": "were", "does": "do"}


def _you(m):
    said = "your" if m[1] else f"you {_YOU[m[2].lower()]}{m[3] or ''}" if m[2] else "you"
    return said.capitalize() if m[0][0] == "T" else said


def owners_line(why, row):
    """The AI's line of why as the owner reads it, who never sees the page. A sentence that names what only the page calls so goes, and one
    with a size that isn't the title's own. row: the title's, as lists() and staying() have it."""
    own, left = row["folder"].split("/")[2], []
    for part in _SENTENCES.split(why):
        part = re.sub(rf"\b[Ss]helf {row['shelf']}\b", lambda _: own, part)
        sizes = [float(n.replace(",", "")) * (1000 if unit == "T" else 1) for n, unit in _SIZE.findall(part)]
        if not (_PAGES_WORDS.search(part) or _VIEWER_DOES.search(part) or any(size != row["size"] for size in sizes)):
            left.append(_VIEWER.sub(_you, part))
    if left:
        return cut(" ".join(left), CELL)
    last = row["last played"]
    return "You haven't played it." if last == "never" else f"You last played it {last}{'' if last == 'today' else ' ago'}."


def _some(n, word):
    return f"{n} {word}{'' if n == 1 else 's'}"


def room(volumes, waits="", week=WEEK):
    """(the rows of "Room", the line under them). week: what may still leave this week, in bytes."""
    if waits:
        volumes, week = [v for v in volumes if v.must_leave], max((v.must_leave for v in volumes), default=0)
    rows = [{"shelf": v.shelf, "full": f"{v.full:.0f}%", "goal": f"{v.goal}%", "free for arrivals": v.room // GB,
             "must leave": round(min(v.must_leave, week) / GB)} for v in volumes]
    if waits:
        return rows, WAITS[waits]
    leaving = min(week, sum(v.must_leave for v in volumes))
    return rows, f"Up to {round(leaving / GB)} GB may leave this week." if leaving else ""


def kept(own):
    """(the counts, the titles) of "Kept for good", from facts.Own."""
    if not own.films and not own.shows:
        return "", []
    most = lambda counts, n, word: ", ".join(f"{word(k)} {c}" for k, c in sorted(counts.items(), key=lambda one: -one[1])[:n])
    count = [f"{_some(own.films, 'film')} and {_some(own.shows, 'show')}.", *(f"{head}: {some}." for head, some in (
        ("Genres", most(own.genres, GENRES_NAMED, str)), ("Decades", most(own.decades, DECADES_NAMED, lambda d: f"{d}s"))) if some)]
    return " ".join(count), [{"title": one_line(title, TITLE), "year": year, "kind": KINDS[kind], "genres": ", ".join(words) or None, "played": played}
                             for title, year, kind, words, played in own.played]


def leaves(picks, volumes, week=WEEK, spent=0):
    """Those of the picks that really leave: from the top, as long as their volume lacks room; then, from the end, one without which it
    has its room too stays. week: what may leave in one, spent: what did already; a title bigger than a week may leave alone.
    week None: it isn't counted, for what waits matters more."""
    need, out, used = {v.path: v.must_leave for v in volumes}, [], spent
    disk = lambda p: "/".join(p["folder"].split("/")[:3])
    for p in picks:
        path, size = disk(p), p["bytes"]
        if size and need.get(path, 0) > 0 and (week is None or used + size <= week or not used):
            out.append(p)
            used, need[path] = used + size, need[path] - size
    for p in out[::-1]:
        if need[disk(p)] + p["bytes"] <= 0:
            out.remove(p)
            need[disk(p)] += p["bytes"]
    return out
