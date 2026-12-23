"""What the owner does with a title's links by hand: see them all, take one off, put it back, use one first. Reading
changes nothing; the marks go to the writer as rows, and it alone writes the .nfo. And what he asks for now: more
links, or a check of those there are. That goes to the front of the queue, never around a guard. A link he pastes is
looked into first (look, seen): what it holds, before anything changes (use)."""
import datetime
import os
import threading
from dataclasses import asdict

from .. import rules
from . import check, queue, search
from .doc import MovieDoc, Quality
from .magnets import public_magnet
from .match import RULES, match_detail
from .release import parse_release
from .search import WHOLE, WHOLE_KINDS, _listed
from .units import KEY, SEASONS, chosen_for, covers as holds_key, holds, usable

SAME_SECOND = 5         # clicks of one kind on one link within a second, each its own row
ASK_KEYS = {"find": "nfo.ask.find", "check": "nfo.ask.check"}   # [{"target", "unit"[, "left": the items still to ask]}, ...]
NOW = "now-"            # a job named so is taken first by the worker
CHECKED_LATELY_S = 3600     # a link checked this recently is not asked again
LOOK_KEY = "nfo.look"       # {infohash he pasted: {"target", "unit", "file", "uri", "at", "sent"[, "seeders", "checked", "failed"]}}
LOOK_KEEP_S = 86400
_ASK_LOCK = threading.Lock()    # the HTTP thread asks, the search and check threads answer
_WAKE = {kind: threading.Event() for kind in ASK_KEYS}


def _doc(ctx, target):
    doc = ctx.read(target) if isinstance(target, str) and target.startswith("/queue/") else None
    if doc is None:
        raise ValueError("there is no .nfo in that folder")
    return doc


# ---- the list ----------------------------------------------------------------------------
def row(doc, ln, used):
    last = ln.checks[0] if ln.checks else None
    files = [v.file for v in getattr(doc, "versions", ()) if v.chosen and v.chosen == ln.infohash]
    return {"id": ln.id, "infohash": ln.infohash, "name": ln.name, "size": ln.size, "seeders": last and last.seeders,
            "checked": last.at if last else "", "covers": ln.covers, "status": ln.status, "match": ln.match, "how": ln.found.how,
            "used": ln.id in used, "chosen": ", ".join(files) or ln.chosen, "removed": ln.removed}


def _whole(doc, live):
    """The links that hold the whole show, in the order they'd be used."""
    mine = chosen_for(doc, "all")
    found = sorted((ln for ln in live if ln.kind in WHOLE_KINDS), key=lambda ln: -(ln.checks[0].seeders if ln.checks else -1))
    return ([mine] if mine else []) + [ln for ln in found if ln is not mine]


def links(ctx, target) -> dict:
    """Every link the .nfo has for a title, the removed ones too, and for each copy of a film, or the whole show, each
    season and each episode with a link of its own, the ids in the order they'd be used."""
    from . import redo
    doc = _doc(ctx, target)
    live, listed = [ln for ln in doc.links if usable(ln)], _listed(ctx, target)
    units = [{"unit": unit, "file": file or "", "order": [ln.id for ln in check.in_order(doc, unit, kind, file, live, listed)[0]]}
             for unit, kind, file in check.units_with_links(doc, live)]
    whole = [] if isinstance(doc, MovieDoc) else [ln.id for ln in _whole(doc, live)]
    used = {ln.id for ln in redo.in_use(ctx, doc).values()}
    return {"target": target, "kind": "movie" if isinstance(doc, MovieDoc) else "show", "title": doc.title, "year": doc.year,
            "links": [row(doc, ln, used) for ln in [*doc.links, *(h for h in doc.history if h.removed)]],
            "units": ([{"unit": "all", "file": "", "order": whole}] if whole else []) + units, "again": redo.of(ctx, target)}


# ---- his marks ---------------------------------------------------------------------------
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
        if fake := _fake((check.link_files(ctx.store, infohash) or {}).get("files")):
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
    """The jobs still out that he asked for by hand."""
    return [job for jid, job in (ctx.store.get(key, {}) or {}).items() if jid.startswith(NOW) and not job.get("saved")]


def to_check(ctx, target, unit) -> list:
    """The title's live links in the index that nobody checked within the hour, nor is checking now because he asked."""
    now, recent = check.now_of(ctx), ctx.store.get(check.RECENT_KEY, {}) or {}
    out = {h.lower() for job in _by_hand_out(ctx, check.JOBS_KEY) for _, _, h, _ in job["links"]}

    def lately(r):
        return any(_within(now, at, CHECKED_LATELY_S) for at in (r.get("checked"), recent.get(r["infohash"].lower())))
    return [r for r in ctx.store.nfo_links(target=target) if r.get("infohash") and r.get("status") != "dead-a-month"
            and r["infohash"].lower() not in out and not lately(r)
            and (r.get("kind") in WHOLE_KINDS if unit == "all" else about(r.get("covers"), unit))]


def _searching(ctx, target, unit) -> bool:
    """Is a search out that he asked for by hand, for this title ("") or this unit of it?"""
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
    return "worker" if silent or (ctx.store.get(check.BOX_KEY) or {}).get("tasks") else ""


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


# ---- a link he pastes --------------------------------------------------------------------
class Refused(ValueError):
    """Not possible, whatever he says: a fake, or the link checks are switched off."""


class Doubts(ValueError):
    """The link doesn't look like what it is wanted for: his to decide (use's anyway)."""
    def __init__(self, doubts):
        super().__init__(" ".join(doubts))
        self.doubts = doubts


SAYS = {                    # match.py's word for what rules a release out -> what he reads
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
    """What came back about a link he looks at; nothing for any other hash."""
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
    """Read what a pasted link holds, for a title and a unit of it; seen() has the answer. The .nfo stays as it is."""
    _check_unit(_doc(ctx, target), unit, file)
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


def _fake(files) -> str:
    """Why a torrent is no release at all, by its file list; "" for one that is, or that nobody read."""
    if not files:
        return ""
    fine, why, _ = rules.executables([(str(n), s) for n, s in files])
    if not fine:
        return f"it {why}: a program, not a video"
    if any(rules.extension(str(n)) == "7z" for n, _ in files):
        return "it is packed in a .7z file"
    return "" if any(check._is_video(str(n)) for n, _ in files) else "it has no video in it"


def _covers(doc, name, files, unit) -> tuple:
    """(what a TV torrent holds, by its files, else by its name, else what he wants it for; where that comes from)."""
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
    """(the match kind, what refused it) against the copies we have of what he wants it for; ("", "") with none."""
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
    """What a torrent whose file list was read holds, for a unit of a title."""
    doc, name, files = _doc(ctx, target), str(got.get("name") or ""), got["files"]
    videos = [(n, s or 0) for n, s in files if check._episode_file(n)]
    r, film = parse_release(name), isinstance(doc, MovieDoc)
    size = max((s for _, s in videos), default=0) if film else sum(s for _, s in videos)
    how, why = _judge(ctx, target, doc, unit, file, name, size or None, files)
    doubts = [SAYS.get(why, f"It doesn't match your copy ({why}).")] if why else []
    held, source = ("", "name") if film else _covers(doc, name, files, unit)
    wanted = [] if film else _wanted(doc, unit)
    missing = [k for k in wanted if not holds_key(held, k)]
    if missing:
        what = "this show" if unit == WHOLE else unit
        doubts.append(f"It has nothing of {what}." if len(missing) == len(wanted) else f"It lacks {', '.join(missing)}.")
    return {"name": name, "title": r.title or "", "year": r.year, "size": sum(s or 0 for _, s in files), "videos": len(videos),
            "quality": {k: v for k, v in asdict(Quality.from_release(r)).items() if v}, "holds": held, "holds_from": source,
            "missing": missing, "match": how, "fake": _fake(files), "doubts": doubts}


def seen(ctx, infohash) -> dict:
    """What came of a look: {"state": "waiting" | "reading" | "ready" | "failed", ...}; ready: what the link holds, how
    many share it (None while nobody counted), what it lacks of what he wants it for, why it may be wrong ("doubts")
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
    """The .nfo's kind for a link he wants for a unit."""
    if isinstance(doc, MovieDoc):
        return "movie"
    many = SEASONS.match(covers)
    if unit == WHOLE or many and many.group(2):
        whole = all(holds(covers, f"S{s.number:02d}") for s in doc.seasons if s.number > 0)
        return "complete-series" if whole else "multi-season"
    return "episode" if KEY.match(covers) else "season-pack"


def use(ctx, target, unit, infohash, file="", anyway=False) -> None:
    """Use a link first that he found on the title's list or pasted. One that isn't on it yet must have been looked at,
    and one that looks wrong raises Doubts unless he says so anyway. A fake is never used."""
    doc, h = _doc(ctx, target), str(infohash or "").strip().lower()
    _check_unit(doc, unit, file)
    if any(ln.infohash == h for ln in [*doc.links, *doc.history]):
        return choose(ctx, target, unit, h, file=file)
    at, got = _looks(ctx).get(h), check.link_files(ctx.store, h)
    if at is None or not got or not got.get("files"):
        raise ValueError("look at that link first: nobody has read what is in it")
    view = _inside(ctx, target, unit, file, h, got)
    if view["fake"]:
        raise Refused(view["fake"])
    if view["doubts"] and not anyway:
        raise Doubts(view["doubts"])
    link = {"infohash": h, "name": view["name"], "uri": at["uri"], "size": view["size"], "kind": _kind(doc, unit, view["holds"]),
            "covers": view["holds"], "covers_from": view["holds_from"], "match": view["match"], "status": "unchecked", "rules": RULES,
            "found": {"how": "by-hand", "site": "", "via": "", "at": check._iso(check.now_of(ctx)), "page": ""}}
    _send(ctx, lambda when: queue.choose(target, unit, h, when, file=file, link=link))
