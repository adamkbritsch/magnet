"""What the owner does with a title's links by hand: see them all, take one off, put it back, use one first. Reading
changes nothing; the marks go to the writer as rows, and it alone writes the .nfo. And what he asks for now: more
links, or a check of those there are. That goes to the front of the queue, never around a guard."""
import datetime
import threading

from . import check, queue, search
from .doc import MovieDoc
from .search import WHOLE_KINDS, _listed
from .units import KEY, SEASONS, chosen_for, holds, usable

SAME_SECOND = 5         # clicks of one kind on one link within a second, each its own row
ASK_KEYS = {"find": "nfo.ask.find", "check": "nfo.ask.check"}   # [{"target", "unit"[, "left": the items still to ask]}, ...]
NOW = "now-"            # a job named so is taken first by the worker
CHECKED_LATELY_S = 3600     # a link checked this recently is not asked again
_ASK_LOCK = threading.Lock()    # the HTTP thread asks, the search and check threads answer
_WAKE = {kind: threading.Event() for kind in ASK_KEYS}


def _doc(ctx, target):
    doc = ctx.read(target) if isinstance(target, str) and target.startswith("/queue/") else None
    if doc is None:
        raise ValueError("there is no .nfo in that folder")
    return doc


# ---- the list ----------------------------------------------------------------------------
def _row(doc, ln):
    last = ln.checks[0] if ln.checks else None
    files = [v.file for v in getattr(doc, "versions", ()) if v.chosen and v.chosen == ln.infohash]
    return {"id": ln.id, "infohash": ln.infohash, "name": ln.name, "size": ln.size, "seeders": last and last.seeders,
            "checked": last.at if last else "", "covers": ln.covers, "status": ln.status, "match": ln.match, "how": ln.found.how,
            "original": ln.found.how == "original-download", "chosen": ", ".join(files) or ln.chosen, "removed": ln.removed}


def _whole(doc, live):
    """The links that hold the whole show, in the order they'd be used."""
    mine = chosen_for(doc, "all")
    found = sorted((ln for ln in live if ln.kind in WHOLE_KINDS), key=lambda ln: -(ln.checks[0].seeders if ln.checks else -1))
    return ([mine] if mine else []) + [ln for ln in found if ln is not mine]


def links(ctx, target) -> dict:
    """Every link the .nfo has for a title, the removed ones too, and for each copy of a film, or the whole show, each
    season and each episode with a link of its own, the ids in the order they'd be used."""
    doc = _doc(ctx, target)
    live, listed = [ln for ln in doc.links if usable(ln)], _listed(ctx, target)
    units = [{"unit": unit, "file": file or "", "order": [ln.id for ln in check.in_order(doc, unit, kind, file, live, listed)[0]]}
             for unit, kind, file in check.units_with_links(doc, live)]
    whole = [] if isinstance(doc, MovieDoc) else [ln.id for ln in _whole(doc, live)]
    return {"target": target, "kind": "movie" if isinstance(doc, MovieDoc) else "show", "title": doc.title, "year": doc.year,
            "links": [_row(doc, ln) for ln in [*doc.links, *(h for h in doc.history if h.removed)]],
            "units": ([{"unit": "all", "file": "", "order": whole}] if whole else []) + units}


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


def remove(ctx, target, infohash) -> None:
    ln = _find(_doc(ctx, target), infohash)
    if ln.removed:
        raise ValueError("that link is removed already")
    _send(ctx, lambda at: queue.remove_link(target, ln.infohash, at))


def put_back(ctx, target, infohash) -> None:
    ln = _find(_doc(ctx, target), infohash)
    if not ln.removed:
        raise ValueError("that link is not removed")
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


def _by_hand_out(ctx, key) -> list:
    """The jobs still out that he asked for by hand."""
    return [job for jid, job in (ctx.store.get(key, {}) or {}).items() if jid.startswith(NOW) and not job.get("saved")]


def to_check(ctx, target, unit) -> list:
    """The title's live links in the index that nobody checked within the hour, nor is checking now because he asked."""
    now, recent = check.now_of(ctx), ctx.store.get(check.RECENT_KEY, {}) or {}
    out = {h.lower() for job in _by_hand_out(ctx, check.JOBS_KEY) for _, _, h, _ in job["links"]}

    def lately(r):
        times = [check._when(r.get("checked") or ""), check._when(recent.get((r.get("infohash") or "").lower()) or "")]
        return any(t is not None and now - t < datetime.timedelta(seconds=CHECKED_LATELY_S) for t in times)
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
        t = check._when(iso or "")
        return t is None or now - t >= datetime.timedelta(seconds=check.WORKER_STALE_S)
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
