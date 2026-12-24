"""What the owner does with a title's links by hand: see them all, take one off, put it back, use one first. Reading
changes nothing; the marks go to the writer as rows, and it alone writes the .nfo. And what the owner asks for now: more
links, or a check of those there are. That goes to the front of the queue, never around a guard. A link the owner pastes is
looked into first (look, seen): what it holds, before anything changes (use)."""
import copy
import datetime
import os
import threading
from dataclasses import asdict

from . import arrange, check, queue, search
from .doc import Found, Link, MovieDoc, Quality
from .magnets import public_magnet
from .match import RULES, match_detail
from .release import parse_release
from .search import WHOLE, _listed
from .units import KEY, SEASONS, WHOLE_KINDS, covers as holds_key, holds, list_of, owners, usable

SAME_SECOND = 5         # clicks of one kind on one link within a second, each its own row
ASK_KEYS = {"find": "nfo.ask.find", "check": "nfo.ask.check"}   # [{"target", "unit"[, "left": the items still to ask]}, ...]
NOW = "now-"            # a job named so is taken first by the worker
CHECKED_LATELY_S = 3600     # a link checked this recently is not asked again
LOOK_KEY = "nfo.look"       # {infohash the owner pasted: {"target", "unit", "file", "uri", "at", "sent"[, "seeders", "checked", "failed"]}}
LOOK_KEEP_S = 86400
_ASK_LOCK = threading.Lock()    # the HTTP thread asks, the search and check threads answer
_EDIT_LOCK = threading.Lock()   # one edited list at a time
_WAKE = {kind: threading.Event() for kind in ASK_KEYS}


def _doc(ctx, target):
    doc = ctx.read(target) if isinstance(target, str) and target.startswith("/queue/") else None
    if doc is None:
        raise ValueError("there is no .nfo in that folder")
    return doc


# ---- the list ----------------------------------------------------------------------------
def row(doc, ln, used, files=None):
    """files: its file list, where it was read: a fake says so, for the owner's own choice counts nothing then."""
    last = ln.checks[0] if ln.checks else None
    copies = [v.file for v in getattr(doc, "versions", ()) if v.chosen and v.chosen == ln.infohash]
    return {"id": ln.id, "infohash": ln.infohash, "name": ln.name, "size": ln.size, "seeders": last and last.seeders,
            "checked": last.at if last else "", "covers": ln.covers, "status": ln.status, "match": ln.match, "how": ln.found.how,
            "used": ln.id in used, "chosen": ", ".join(copies) or ln.chosen, "removed": ln.removed, "list": list_of(doc, ln),
            "place": ln.place, "fake": check.fake(files)}


def _whole(doc, live):
    """The links that hold the whole show, in the order they'd be used."""
    mine = owners(doc, WHOLE)
    found = sorted((ln for ln in live if ln.kind in WHOLE_KINDS), key=lambda ln: -(ln.checks[0].seeders if ln.checks else -1))
    return mine + [ln for ln in found if all(ln is not m for m in mine)]


def _files(ctx, ln):
    return (check.link_files(ctx.store, ln.infohash) or {}).get("files")


def _works(ctx, ln) -> bool:
    return usable(ln) and not check.fake(_files(ctx, ln))


def _shown(doc) -> list:
    """The links the owner sees: the live ones, and of the history those they removed or have in their order."""
    return [*doc.links, *(h for h in doc.history if h.removed or h.place)]


def _lists(doc, listed) -> dict:
    """{list: its links, removed ones left out, in the order they'd be used}: what the owner picked, their order with the dead
    ones in their places, then Magnet's order, and last those that would not be used."""
    out, live = {}, [ln for ln in doc.links if usable(ln)]
    shown = _shown(doc)
    for name in sorted({list_of(doc, ln) for ln in shown}, key=lambda n: (n != WHOLE, n)):
        mine = [ln for ln in shown if list_of(doc, ln) == name and not ln.removed]
        placed = sorted((ln for ln in mine if ln.place), key=lambda ln: ln.place)
        if isinstance(doc, MovieDoc):
            used = [ln for v in doc.versions for ln in check.in_order(doc, "", "movie", v.file, live, listed)[0]]
        elif name == WHOLE:
            used = _whole(doc, live)
        else:
            kind = "season" if SEASONS.match(name) else "episode" if KEY.match(name) else ""
            used = check.in_order(doc, name, kind, None, live, listed)[0] if kind else []
        picked = [ln for ln in used if (name or "movie") in ln.chosen.split(", ")]
        rest = [ln for ln in used if not ln.place]
        out[name] = [ln for ln in {id(ln): ln for ln in picked + placed + rest + mine}.values() if any(ln is m for m in mine)]
    return out


def _saving(ctx, target) -> bool:
    """Has the writer still something of the owner's to do for this title?"""
    return ctx.store.nfo_waiting(target, queue.OWNER_KINDS)


def links(ctx, target) -> dict:
    """Every link the .nfo has for a title, the removed ones too, and for each copy of a film, or the whole show, each
    season and each episode with a link of its own, the ids in the order they'd be used. "lists" is the same as the owner edits
    it: each link in one list; "works" False with "by" you: none of the owner's does, so Magnet's order is used. "seen" goes back
    with the owner's edit; "saving": their last one isn't in the .nfo yet."""
    from . import redo
    doc = _doc(ctx, target)
    live, listed = [ln for ln in doc.links if usable(ln)], _listed(ctx, target)
    units = [{"unit": unit, "file": file or "", "order": [ln.id for ln in check.in_order(doc, unit, kind, file, live, listed)[0]]}
             for unit, kind, file in check.units_with_links(doc, live)]
    whole = [] if isinstance(doc, MovieDoc) else [ln.id for ln in _whole(doc, live)]
    used = {ln.id for ln in redo.in_use(ctx, doc).values()}
    return {"target": target, "kind": "movie" if isinstance(doc, MovieDoc) else "show", "title": doc.title, "year": doc.year,
            "links": [row(doc, ln, used, _files(ctx, ln)) for ln in _shown(doc)],
            "lists": [{"list": name, "by": "you" if (own := [ln for ln in mine if ln.place]) else "magnet",
                       "works": any(_works(ctx, ln) for ln in own or mine), "order": [ln.id for ln in mine],
                       "removed": [ln.id for ln in _shown(doc) if ln.removed and list_of(doc, ln) == name]}
                      for name, mine in _lists(doc, listed).items()], "seen": arrange.seen(doc), "saving": _saving(ctx, target),
            "units": ([{"unit": "all", "file": "", "order": whole}] if whole else []) + units, "again": redo.of(ctx, target)}


# ---- the owner's marks ---------------------------------------------------------------------------
def _find(doc, infohash):
    h = str(infohash or "").strip().lower()
    ln = next((x for x in [*doc.links, *doc.history] if h and x.infohash == h), None)
    if ln is None:
        raise ValueError("that is not one of this title's links")
    return ln


def _send(ctx, row):
    """row(at) to the writer. The queue keys a row by its second: the same click again comes a second later."""
    now = check.now_of(ctx)
    for n in range(SAME_SECOND):
        if ctx.enqueue(row(check._iso(now + datetime.timedelta(seconds=n)))):
            return


def remove(ctx, target, infohash, again=False) -> dict:
    """again: the file that came from it is downloaded again from the next best link, which takes its place:
    {"again": [file], "stays": why the files stay}."""
    from . import redo
    doc = _doc(ctx, target)
    ln = _find(doc, infohash)
    if ln.removed:
        raise ValueError("that link is removed already")
    got = redo.begin(ctx, target, doc, ln) if again else {"again": [], "stays": ""}
    try:
        _send(ctx, lambda at: queue.remove_link(target, ln.infohash, at))
    except Exception:
        if got["again"]:
            redo.call_off(ctx, target, ln.infohash)     # the link is still on: its file isn't fetched again
        raise
    if got["again"]:
        _WAKE["check"].set()
    return got


def put_back(ctx, target, infohash) -> None:
    from . import redo
    ln = _find(_doc(ctx, target), infohash)
    if not ln.removed and not redo.waits_for(ctx.store, target, ln.infohash):
        raise ValueError("that link is not removed")
    redo.call_off(ctx, target, ln.infohash)
    _send(ctx, lambda at: queue.put_back(target, ln.infohash, at))


def _check_unit(doc, unit, file):
    if isinstance(doc, MovieDoc):
        if unit:
            raise ValueError("a film has no seasons or episodes")
        if file and all(v.file != file for v in doc.versions):
            raise ValueError("there is no copy with that file name")
    elif unit != "all" and not KEY.match(unit) and not SEASONS.match(unit):
        raise ValueError("a show's link is chosen for all, a season (S01) or an episode (S01E02)")


def choose(ctx, target, unit, infohash, file="") -> None:
    """The link to use first for a film (file: for one copy of it), a whole show ("all"), a season or an episode;
    infohash "": Magnet's own pick again."""
    doc = _doc(ctx, target)
    _check_unit(doc, unit, file)
    if infohash:
        ln = _find(doc, infohash)
        infohash = ln.infohash
        if fake := check.fake((check.link_files(ctx.store, infohash) or {}).get("files")):
            raise Refused(fake)
        if ln.removed:
            raise ValueError("that link is removed: put it back first")
        if unit == "all" and ln.kind not in WHOLE_KINDS:
            raise ValueError("that link doesn't hold the whole show")
        if unit not in ("", "all") and not holds(ln.covers, unit):
            raise ValueError(f"that link doesn't hold {unit}")
    _send(ctx, lambda at: queue.choose(target, unit, infohash or "", at, file=file))


# ---- now ---------------------------------------------------------------------------------
def asked(ctx, kind) -> list:
    return ctx.store.get(ASK_KEYS[kind], []) or []


def answered(ctx, kind, ask, left=None) -> None:
    """One request is on its way, but for the items in `left`."""
    with _ASK_LOCK:
        rest = [a for a in asked(ctx, kind) if (a["target"], a["unit"]) != (ask["target"], ask["unit"])]
        ctx.store.put(ASK_KEYS[kind], ([dict(ask, left=left)] if left else []) + rest)


def sleeper(kind):
    """The sleep of the loop that answers these requests: a new one ends it."""
    def sleep(seconds):
        _WAKE[kind].wait(seconds)
        _WAKE[kind].clear()
    return sleep


def about(covers, unit) -> bool:
    """Is a link that covers this one to look at for a season (its packs and its episodes), an episode, or the title ("")?"""
    parts = [p.strip() for p in (covers or "").split(",") if p.strip()]
    return not unit or holds(covers, unit) or any(p.startswith(unit + "E") for p in parts)


def _within(now, iso, seconds) -> bool:
    """Was it less than this long ago?"""
    t = check._when(iso or "")
    return t is not None and now - t < datetime.timedelta(seconds=seconds)


def _by_hand_out(ctx, key) -> list:
    """The jobs still out that the owner asked for by hand."""
    return [job for jid, job in (ctx.store.get(key, {}) or {}).items() if jid.startswith(NOW) and not job.get("saved")]


def to_check(ctx, target, unit) -> list:
    """The title's live links in the index that nobody checked within the hour, nor is checking now because the owner asked."""
    now, recent = check.now_of(ctx), ctx.store.get(check.RECENT_KEY, {}) or {}
    out = {h.lower() for job in _by_hand_out(ctx, check.JOBS_KEY) for _, _, h, _ in job["links"]}

    def lately(r):
        return any(_within(now, at, CHECKED_LATELY_S) for at in (r.get("checked"), recent.get(r["infohash"].lower())))
    return [r for r in ctx.store.nfo_links(target=target) if r.get("infohash") and r.get("status") != "dead-a-month"
            and r["infohash"].lower() not in out and not lately(r)
            and (r.get("kind") in WHOLE_KINDS if unit == "all" else about(r.get("covers"), unit))]


def _searching(ctx, target, unit) -> bool:
    """Is a search out that the owner asked for by hand, for this title ("") or this unit of it?"""
    return any(w[0] == target and unit in ("", w[1]) for job in _by_hand_out(ctx, search.SEARCH_JOBS_KEY)
               for ws in job["queries"].values() for w in ws)


def _waits(ctx) -> str:
    """What a request waits for besides its turn: a stream, or a worker that is silent or whose box is full."""
    if ctx.streaming():
        return "stream"
    now = check.now_of(ctx)

    def old(iso):
        return not _within(now, iso, check.WORKER_STALE_S)
    out = [job for key in (check.JOBS_KEY, search.SEARCH_JOBS_KEY) for job in (ctx.store.get(key, {}) or {}).values() if not job.get("saved")]
    silent = old(ctx.store.get(check.LAST_RESULT_KEY)) and any(old(job.get("at")) for job in out)
    return "worker" if silent or check.box_over(ctx.store) else ""


def ask(ctx, kind, target, unit="") -> dict:
    """More links for a title now ("find"), or a check of its links now ("check"); unit: a season, an episode or "all"
    of a show, "" for everything. {"queued": False when it is asked for already or there is nothing to do, "waits": "",
    "stream" or "worker"}."""
    if kind not in ASK_KEYS:
        raise ValueError("ask for find or check")
    doc = _doc(ctx, target)
    if unit:
        _check_unit(doc, unit, "")
    queued = not _searching(ctx, target, unit) if kind == "find" else bool(to_check(ctx, target, unit))
    if queued:
        with _ASK_LOCK:
            there = asked(ctx, kind)
            queued = all(a["target"] != target or a["unit"] not in ("", unit) for a in there)
            if queued:
                ctx.store.put(ASK_KEYS[kind], there + [{"target": target, "unit": unit}])
        _WAKE[kind].set()
    return {"queued": queued, "waits": _waits(ctx)}


# ---- a link the owner pastes --------------------------------------------------------------------
class Refused(ValueError):
    """Not possible, whatever the owner says: a fake, or the link checks are switched off."""


class Doubts(ValueError):
    """The link doesn't look like what it is wanted for: the owner's to decide (use's anyway)."""
    def __init__(self, doubts):
        super().__init__(" ".join(doubts))
        self.doubts = doubts


SAYS = {                    # match.py's word for what rules a release out -> what the owner reads
    "version": "Its name says another version of this show.", "title": "Its name says another title.",
    "year": "Its name says another year.", "bad source": "It was filmed in a cinema or made from a screener.",
    "3D": "One of the two is 3D and the other isn't.", "upscaled": "Its name says it was upscaled.",
    "edition": "It is another cut than your copy.", "language": "It has no English audio, by its name.",
    "fps": "It has another frame rate than your copy.", "source": "Its source is worse than your copy's.",
    "audio": "Its audio is worse than your copy's.", "size": "It is far smaller than your copy.",
    "resolution": "Its resolution is lower than your copy's.", "dv": "It has no Dolby Vision and your copy does.",
    "hdr": "Its HDR is worse than your copy's.", "bitrate": "Its picture has a far lower bitrate than your copy's.",
}


def _looks(ctx) -> dict:
    return ctx.store.get(LOOK_KEY, {}) or {}


def _look_says(ctx, infohash, **said) -> None:
    """What came back about a link the owner looks at; nothing for any other hash."""
    with _ASK_LOCK:
        looks = _looks(ctx)
        if infohash in looks:
            looks[infohash].update(said)
            ctx.store.put(LOOK_KEY, looks)


def to_look(ctx) -> dict:
    """{infohash: its look} of those nobody was asked about yet."""
    return {h: look for h, look in _looks(ctx).items() if not look["sent"]}


def look_sent(ctx, infohash) -> None:
    _look_says(ctx, infohash, sent=True)


def look_counted(ctx, infohash, c) -> None:
    """The trackers answered: how many people share it."""
    if c.trackers:
        _look_says(ctx, infohash, seeders=c.seeders, checked=c.at)


def look_failed(ctx, infohash, verdict) -> None:
    """Its file list never came."""
    _look_says(ctx, infohash, failed="nobody sent what is in it: maybe nobody shares it right now" if verdict == "dead"
               else "the check was cut off: try it again")


def look(ctx, target, unit, uri, file="") -> dict:
    """Read what a pasted link holds, for a title and a unit of it; seen() has the answer. The .nfo stays as it is. A show
    without a unit: what is in it says what it is for."""
    doc = _doc(ctx, target)
    if unit or isinstance(doc, MovieDoc):
        _check_unit(doc, unit, file)
    text = str(uri or "").strip()
    h = search._hex_hash(search._btih(text) if text.startswith("magnet:") else text)
    if h is None:
        raise ValueError("paste a magnet link, or a torrent's hash")
    now = check.now_of(ctx)
    with _ASK_LOCK:
        looks = {k: v for k, v in _looks(ctx).items() if _within(now, v["at"], LOOK_KEEP_S)}
        looks[h] = {"target": target, "unit": unit, "file": file, "at": check._iso(now), "sent": False,
                    "uri": public_magnet(h, "", text.split()[0] if text.startswith("magnet:") else "")}
        ctx.store.put(LOOK_KEY, looks)
    _WAKE["check"].set()
    return {"infohash": h, "waits": _waits(ctx)}


def _covers(doc, name, files, unit) -> tuple:
    """(what a TV torrent holds, by its files, else by its name, else what the owner wants it for; where that comes from)."""
    held = check.pack_covers(doc, files)
    if held:
        return held, "file-list"
    said = search._claims(name)
    last = max((s.number for s in doc.seasons), default=1)
    every = f"S01-S{last:02d}" if last > 1 else "S01"
    return (said if said not in ("", WHOLE) else every if said == WHOLE or unit == WHOLE else unit), "name"


def _wanted(doc, unit) -> list:
    """The episodes there are of a show, a season, or the one episode."""
    if KEY.match(unit):
        return [unit]
    return [e.key for s in doc.seasons for e in s.episodes if (e.on_nas or e.missing != "unconfirmed")
            and (s.number > 0 if unit == WHOLE else s.number == int(unit[1:]))]


def _judge(ctx, target, doc, unit, file, name, size, files) -> tuple:
    """(the match kind, what refused it) against the copies we have of what the owner wants it for; ("", "") with none."""
    film = isinstance(doc, MovieDoc)
    kind = "movie" if film else "show" if unit == WHOLE else "episode" if KEY.match(unit) else "season"
    listed = None if film else _listed(ctx, target)
    copies = [v.file for v in doc.versions if file in ("", v.file)] if film else [""]
    units, why = [], ""
    for f in copies:
        info = search._asked(ctx, target, doc, unit, kind, f, listed)
        units += [got for _, got in info or []] if kind == "show" else [info] if info is not None else []
    for nas, ours, _, _, _, stand_in, season in units:
        how, states = match_detail(nas, parse_release(name), stand_in=stand_in, cand_name=name, nas_size=ours, cand_size=size,
                                   season=season, cand_files=files)
        if how is not None:
            return how, ""
        why = why or states["refused"]
    return "", why


def _inside(ctx, target, unit, file, h, got) -> dict:
    """What a torrent whose file list was read holds, for a unit of a title: "list" is the one it belongs to, "also" what
    else is in it. A show without a unit: it is weighed for that list, and for the seasons it has something of."""
    doc, name, files = _doc(ctx, target), str(got.get("name") or ""), got["files"]
    videos = [(n, s or 0) for n, s in files if check._episode_file(n)]
    r, film, fake = parse_release(name), isinstance(doc, MovieDoc), check.fake(files)
    size = max((s for _, s in videos), default=0) if film else sum(s for _, s in videos)
    held, source = ("", "name") if film else _covers(doc, name, files, unit)
    home = list_of(doc, Link(kind=_kind(doc, unit, held), covers=held)) if held else ""
    parts = [p.strip() for p in held.split(",") if p.strip()]
    if film:
        also = [n.rsplit("/", 1)[-1] for n, _ in sorted(videos, key=lambda v: -v[1])[1:]]
    else:
        also = [p for p in parts if home != WHOLE and p != home and not p.startswith(home + "E")] if SEASONS.match(home) else []
    wanted = [] if film or not held else _wanted(doc, unit or home)
    if not film and not unit:
        if not held:
            fake = fake or "nothing in it says which episodes of this show it holds"
        elif home == WHOLE:
            wanted = [k for k in wanted if any(holds(p, k[:3]) or p.startswith(k[:3] + "E") for p in parts)]
        unit = home
    how, why = _judge(ctx, target, doc, unit, file, name, size or None, files) if film or unit else ("", "")
    doubts = [SAYS.get(why, f"It doesn't match your copy ({why}).")] if why else []
    missing = [k for k in wanted if not holds_key(held, k)]
    if missing:
        what = "this show" if unit == WHOLE else unit
        doubts.append(f"It has nothing of {what}." if len(missing) == len(wanted) else f"It lacks {', '.join(missing)}.")
    return {"name": name, "title": r.title or "", "year": r.year, "size": sum(s or 0 for _, s in files), "videos": len(videos),
            "quality": {k: v for k, v in asdict(Quality.from_release(r)).items() if v}, "holds": held, "holds_from": source,
            "list": home, "also": also, "missing": missing, "match": how, "fake": fake, "doubts": doubts}


def seen(ctx, infohash) -> dict:
    """What came of a look: {"state": "waiting" | "reading" | "ready" | "failed", ...}; ready: what the link holds, how
    many share it (None while nobody counted), what it lacks of what the owner wants it for, why it may be wrong ("doubts")
    and why it can't be used at all ("fake")."""
    h = str(infohash or "").strip().lower()
    at = _looks(ctx).get(h)
    if at is None:
        raise ValueError("look at that link first")
    out = {"infohash": h, "target": at["target"], "unit": at["unit"], "file": at["file"], "seeders": at.get("seeders"),
           "checked": at.get("checked", ""), "waits": "", "why": ""}
    got = check.link_files(ctx.store, h)
    if got and got.get("files"):
        return dict(out, state="ready", **_inside(ctx, at["target"], at["unit"], at["file"], h, got))
    if at.get("failed"):
        return dict(out, state="failed", why=at["failed"])
    return dict(out, state="reading" if at["sent"] else "waiting", waits=_waits(ctx))


def _kind(doc, unit, covers) -> str:
    """The .nfo's kind for a link the owner wants for a unit."""
    if isinstance(doc, MovieDoc):
        return "movie"
    many = SEASONS.match(covers)
    if unit == WHOLE or many and many.group(2):
        whole = all(holds(covers, f"S{s.number:02d}") for s in doc.seasons if s.number > 0)
        return "complete-series" if whole else "multi-season"
    return "episode" if KEY.match(covers) else "season-pack"


def use(ctx, target, unit, infohash, file="", anyway=False) -> None:
    """Use a link first that the owner found on the title's list or pasted. One that isn't on it yet must have been looked at,
    and one that looks wrong raises Doubts unless the owner says so anyway. A fake is never used."""
    doc, h = _doc(ctx, target), str(infohash or "").strip().lower()
    _check_unit(doc, unit, file)
    if any(ln.infohash == h for ln in [*doc.links, *doc.history]):
        return choose(ctx, target, unit, h, file=file)
    link, view = _pasted(ctx, target, doc, unit, h, file)
    if view["doubts"] and not anyway:
        raise Doubts(view["doubts"])
    _send(ctx, lambda when: queue.choose(target, unit, h, when, file=file, link=link))


def _pasted(ctx, target, doc, unit, h, file="") -> tuple:
    """(a link the owner pasted as the .nfo has it, what it holds). It was looked at first, and a fake is refused."""
    at, got = _looks(ctx).get(h), check.link_files(ctx.store, h)
    if at is None or not got or not got.get("files"):
        raise ValueError("look at that link first: nobody has read what is in it")
    view = _inside(ctx, target, unit, file, h, got)
    if view["fake"]:
        raise Refused(view["fake"])
    return {"infohash": h, "name": view["name"], "uri": at["uri"], "size": view["size"], "kind": _kind(doc, unit or view["list"], view["holds"]),
            "covers": view["holds"], "covers_from": view["holds_from"], "match": view["match"], "status": "unchecked", "rules": RULES,
            "found": {"how": "by-hand", "site": "", "via": "", "at": check._iso(check.now_of(ctx)), "page": ""}}, view


# ---- the owner's whole edited list ---------------------------------------------------------------
def _hashes(body, key) -> list:
    """The links one part of the owner's edit names, each once."""
    got = body.get(key) or []
    if not isinstance(got, list) or not all(isinstance(h, str) and h for h in got):
        raise ValueError(f"{key} must be a list of links")
    got = [h.strip().lower() for h in got]
    if len(set(got)) != len(got):
        raise ValueError("one link is in there twice")
    return got


def _wanted_edit(ctx, target, doc, body) -> tuple:
    """(what the writer gets, [{"infohash", "list", "holds"}] of the pasted links with something else in them too). All of
    it is checked before anything is done."""
    orders, sort = body.get("order") or {}, body.get("sort") or []
    if not isinstance(orders, dict) or not isinstance(sort, list) or not all(isinstance(n, str) for n in [*orders, *sort]):
        raise ValueError("order must be {list: [links]}, and sort a list of lists")
    orders = {name: _hashes(orders, name) for name in orders}
    gone, back, paste = (_hashes(body, key) for key in ("remove", "put_back", "add"))
    have = {ln.infohash: ln for ln in doc.links + doc.history if ln.infohash}
    if any(h not in have and h not in paste for h in [*gone, *back, *(h for hs in orders.values() for h in hs)]):
        raise Refused("a link is gone since you opened the list: load it again")
    for h in gone:
        if have[h].removed:
            raise ValueError("that link is removed already")
    for h in back:
        if not have[h].removed:
            raise ValueError("that link is not removed")
    if set(gone) & {*back, *paste} or set(orders) & set(sort):
        raise ValueError("it can only be one or the other")
    home, new, top, also = {h: list_of(doc, ln) for h, ln in have.items()}, [], {}, []
    for h in paste:
        if h in have:
            if fake := check.fake(_files(ctx, have[h])):
                raise Refused(fake)
            if have[h].removed:
                back = [*back, *([h] if h not in back else [])]
            elif have[h] in doc.history:
                new.append({"infohash": h})
        else:
            link, view = _pasted(ctx, target, doc, "", h)
            home[h] = view["list"]
            new.append(link)
            also += [{"infohash": h, "list": view["list"], "holds": view["also"]}] if view["also"] else []
        top.setdefault(home[h], []).append(h)
    for name, hs in orders.items():
        for h in hs:
            if home[h] != name:
                raise ValueError("a link in that order belongs to another list")
            if h in gone or have.get(h) is not None and have[h].removed and h not in back:
                raise ValueError("a link in that order is removed: put it back first")

    def owners_now(name):
        placed = sorted((ln for ln in have.values() if ln.place and home[ln.infohash] == name), key=lambda ln: ln.place)
        return orders.get(name) or [ln.infohash for ln in placed if ln.infohash not in gone]
    for name, hs in top.items():                # pasted: on top, unless the owner dragged it somewhere else afterwards
        if name not in sort:
            now = owners_now(name)
            orders[name] = [h for h in hs if h not in now] + now
    for h in back:                              # put back: at the end, where the order is the owner's
        if home[h] not in sort and h not in (now := owners_now(home[h])) and now:
            orders[home[h]] = [*now, h]
    return {"order": orders, "sort": sort, "remove": gone, "put_back": back, "add": new}, also


def edit(ctx, target, body, checks=True) -> dict:
    """Done: the owner's whole edited list at once, all of it or nothing. body: {"seen": what links() said, "order": {list:
    [infohash]} for the lists the owner changed, "sort": the lists Magnet orders again, "remove", "put_back", "add": links they
    pasted and looked at, "replace": the new first link also replaces what is on the NAS, "try": only say what it would
    do}. The answer, the same with try: {"order": as it will be, "downloads": [{"unit", "file", "infohash": the link that
    comes next, "" with none}], "stays": [{"list", "why"}], "empty": the lists left without a working link, "also"}."""
    from . import redo
    for key in ("try", "replace"):
        if not isinstance(body.get(key, False), bool):
            raise ValueError(f"{key} must be true or false")
    if not isinstance(body.get("seen"), str):
        raise ValueError("load the list first, and send back its \"seen\"")
    with _EDIT_LOCK:
        doc = _doc(ctx, target)
        if _saving(ctx, target):
            raise Refused("your last change is still being saved: try again in a moment")
        if body["seen"] != arrange.seen(doc):
            raise Refused("the list changed since you opened it: load it again")
        want, also = _wanted_edit(ctx, target, doc, body)
        after = copy.deepcopy(doc)
        arrange.edit(after, want, check._iso(check.now_of(ctx)), lambda d: after.links.append(Link(
            id=f"new-{d['infohash']}", kind=d["kind"], covers=d["covers"], status="unchecked", infohash=d["infohash"], name=d["name"],
            size=d["size"], match=d["match"], quality=Quality.from_release(parse_release(d["name"])), found=Found(how="by-hand"))))
        by = {ln.infohash: ln for ln in doc.links + doc.history + after.links}
        files, stays = redo.plan(ctx, target, doc, after, [by[h] for h in want["remove"]], list(want["order"]) if body.get("replace") else [])
        if files and not checks:
            raise Refused("link checks are switched off")
        lists = _lists(after, None if isinstance(doc, MovieDoc) else _listed(ctx, target))
        touched = list(dict.fromkeys([*want["order"], *want["sort"], *(list_of(doc, by[h]) for h in want["remove"] + want["put_back"])]))
        out = {"ok": True, "order": {name: [ln.infohash for ln in lists.get(name, [])] for name in touched},
               "downloads": [{"unit": f["unit"], "file": f["file"], "infohash": f["next"]} for f in files], "stays": stays,
               "empty": [name for name in touched if not any(_works(ctx, ln) for ln in lists.get(name, []))],
               "also": also}
        begin = [{k: v for k, v in f.items() if k != "next"} for f in files]
        undo = redo.start(ctx, target, begin, back=want["put_back"], dry=body.get("try") is True)
        if body.get("try"):
            return out
        try:
            _send(ctx, lambda at: queue.links(target, at, want))
        except Exception:
            undo()                              # nothing was saved, so nothing is fetched
            raise
    if files:
        _WAKE["check"].set()
    return out
