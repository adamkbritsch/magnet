"""The owner's word on a title's links, done to its .nfo document: what they take off, put back, and the order they put
them in. The writer saves it; levers.edit does the same to a copy, to say what Done would do."""
import hashlib
import json

from .units import chosen_units, list_of


def _by_hash(links, infohash):
    return next((ln for ln in links if ln.infohash == infohash), None)


def bring_back(doc, old) -> None:
    """A link of the history among the live ones again, to be checked before it counts."""
    doc.history.remove(old)
    old.status, old.odds = "unchecked", None
    old.reason = old.since = old.recheck_until = old.removed = ""
    doc.links.append(old)


def take_off(doc, infohash, at) -> bool:
    """The owner took a link off: it stays in the history with the date, so nothing that finds it again brings it back, and
    it is chosen for nothing any more. False when it isn't there or is off already."""
    ln = _by_hash(doc.links, infohash)
    old = ln or _by_hash(doc.history, infohash)
    if old is None or old.removed:
        return False
    if ln is not None:
        doc.links.remove(ln)
        doc.history.append(ln)
    old.status, old.reason, old.since, old.recheck_until = "abandoned", "removed", at, ""
    old.removed, old.chosen, old.place = at, "", 0
    for v in getattr(doc, "versions", []):
        if v.chosen == infohash:
            v.chosen = ""
    return True


def order(doc, lists, sort=()) -> None:
    """lists: {list: [infohash, ...]}, the owner's order of each list they changed; sort: the lists Magnet orders again. Either
    ends what the owner had picked for that list before; a copy of a film that has several keeps its own."""
    for name in [*lists, *sort]:
        for ln in doc.links + doc.history:
            if list_of(doc, ln) == name:
                ln.place = 0
            ln.chosen = ", ".join(u for u in chosen_units(ln) if u != (name or "movie"))
        if not name and len(doc.versions) == 1:
            doc.versions[0].chosen = ""
        for n, h in enumerate(lists.get(name) or [], 1):
            ln = _by_hash(doc.links + doc.history, h)
            if ln is not None and not ln.removed and list_of(doc, ln) == name:
                ln.place = n


def edit(doc, b, at, add) -> None:
    """The owner's whole edited list ({"remove", "put_back", "add", "order", "sort"}). add(link): puts a new one in."""
    for h in b.get("remove") or []:
        take_off(doc, h, at)
    for h in b.get("put_back") or []:
        if (old := _by_hash(doc.history, h)) is not None and old.removed:
            bring_back(doc, old)
    for link in b.get("add") or []:
        if (old := _by_hash(doc.history, link["infohash"])) is not None:
            bring_back(doc, old)
        elif _by_hash(doc.links, link["infohash"]) is None:
            add(link)
    order(doc, b.get("order") or {}, b.get("sort") or ())


def cover(doc, ln, covers) -> None:
    """What a link holds, now that it is known: its place was one in the list it seemed to be in."""
    before = list_of(doc, ln)
    ln.covers = covers
    if list_of(doc, ln) != before:
        ln.place = 0


def last_places(doc) -> dict:
    """{list: the owner's last place in it}: links that come with a file from another folder go after those."""
    out = {}
    for ln in doc.links + doc.history:
        out[list_of(doc, ln)] = max(ln.place, out.get(list_of(doc, ln), 0))
    return out


def seen(doc) -> str:
    """What the owner has decided about the links so far, in short: another answer than before means that it changed."""
    marks = sorted([ln.infohash, ln.chosen, ln.place, bool(ln.removed)] for ln in doc.links + doc.history
                   if ln.chosen or ln.place or ln.removed)
    copies = sorted([v.file, v.chosen] for v in getattr(doc, "versions", []) if v.chosen)
    return hashlib.sha1(json.dumps([marks, copies]).encode()).hexdigest()[:12]
