"""W4 Task 21: a link's detail page, read on the seedbox (the worker's "detail" jobs) for the floor
attributes its name leaves unknown, before its own .nfo or mediainfo text is fetched from the swarm.
Only MediaInfo output on the page that names, or sizes, one of the torrent's own files is evidence
(the hub's rule A33: a title, a description or a summary is an uploader's claim and never passes a
delete gate); it goes to W1's writer as evidence (source "detail-page") once the torrent's file list
is known. Only W1 writes .nfo files. The NAS asks no site itself: the worker fetches every page,
paced, and never solves a bot check."""
import urllib.parse

from . import queue as nfoqueue
from .match import FLOOR_ATTRS
from .nfotext import GATE_ATTRS, matched_attrs, mediainfo_dumps

DETAIL_JOBS_KEY = "nfo.detail.jobs"     # {job id: {"at", "links": [[target, infohash, url, tries], ...]}}
DETAIL_WANT_KEY = "nfo.detail.want"     # {infohash: {"target", "url", "tries"}}: pages to read, in order
DETAIL_TRIED_KEY = "nfo.detail.tried"   # {infohash: {"at", "error", "target", "attrs"[, "dumps"]}}: read (or
                                        # given up), once; "dumps" wait there for the torrent's file list
DETAIL_JOB_MAX = 20                     # pages per job: at 3 s a host, well inside one worker run
DETAIL_TRIES = 3                        # a page that keeps meeting a challenge or no answer is given up
SKIP_HOSTS = ("1337x", "eztv", "nyaa")  # FlareSolverr-tagged indexers: never asked (the worker's DETAIL_SKIP_HOSTS)
_AGAIN = ("challenge", "rate-limited", "network", "skipped")    # worth another try later


def readable(url) -> bool:
    """A page the worker may read: http(s), not on a FlareSolverr-tagged site."""
    u = urllib.parse.urlsplit(url or "") if isinstance(url, str) else None
    host = ((u.hostname if u else "") or "").lower()
    return bool(u) and u.scheme in ("http", "https") and bool(host) and not any(s in host for s in SKIP_HOSTS)


def tried(store, infohash):
    """{"at", "error", "target", "attrs": [attr, ...][, "dumps"]} once the link's page was read or given
    up, else None. "attrs": the floor attributes its matching MediaInfo gave."""
    v = (store.get(DETAIL_TRIED_KEY, {}) or {}).get(str(infohash or "").lower())
    return v if isinstance(v, dict) else None


def _match(ctx, h, rec, now) -> bool:
    """The page's dumps against the torrent's own files, once its file list is known (False while it
    isn't): what matching dumps agree on goes to W1 as evidence, and the dumps are done with."""
    from .check import _iso, link_files
    got = link_files(ctx.store, h)
    if got is None:
        return False
    attrs = matched_attrs(rec.pop("dumps", []), got.get("files") or [])
    if attrs:
        ctx.enqueue(nfoqueue.evidence(rec.get("target") or "", h, {"name": "", "at": _iso(now), "attrs": {
            a: {"value": v, "source": "detail-page"} for a, v in attrs.items()}}))
    rec["attrs"] = [a for a in FLOOR_ATTRS + GATE_ATTRS if a in attrs]
    return True


def files_known(ctx, infohash, now) -> None:
    """A metadata check stored the torrent's file list: a page read before it is matched now, and its
    target looked at again, so the text is fetched only for what the page left unknown."""
    from .check import META_SEEN_KEY
    h = str(infohash or "").lower()
    done = ctx.store.get(DETAIL_TRIED_KEY, {}) or {}
    rec = done.get(h)
    if not isinstance(rec, dict) or "dumps" not in rec or not _match(ctx, h, rec, now):
        return
    ctx.store.put(DETAIL_TRIED_KEY, done)
    seen = ctx.store.get(META_SEEN_KEY, {}) or {}
    seen.pop(rec.get("target"), None)
    ctx.store.put(META_SEEN_KEY, seen)


def _out(ctx):
    jobs = ctx.store.get(DETAIL_JOBS_KEY, {}) or {}
    return {lk[1] for job in jobs.values() if not job.get("saved") for lk in job.get("links") or []}


def pending(ctx, target, infohash, url) -> bool:
    """Is the link's page still to be read? True while it is wanted or out on a job (wanted here when it
    is neither yet); False once tried, or when it is not a page the worker may read."""
    h = str(infohash or "").lower()
    rec = tried(ctx.store, h)
    if rec is not None:
        return "dumps" in rec           # read, its MediaInfo waiting for the torrent's file list
    if not readable(url):
        return False
    want = ctx.store.get(DETAIL_WANT_KEY, {}) or {}
    if h not in want and h not in _out(ctx):
        want[h] = {"target": target, "url": url, "tries": 0}
        ctx.store.put(DETAIL_WANT_KEY, want)
    return True


def waiting(ctx) -> bool:
    return bool(ctx.store.get(DETAIL_WANT_KEY, {}) or _out(ctx))


def _save(ctx, job, result, now):
    from .check import META_SEEN_KEY, _iso
    items = {str(it.get("infohash") or "").lower(): it for it in result.get("items") or [] if isinstance(it, dict)}
    done = ctx.store.get(DETAIL_TRIED_KEY, {}) or {}
    want = ctx.store.get(DETAIL_WANT_KEY, {}) or {}
    seen = ctx.store.get(META_SEEN_KEY, {}) or {}
    for target, h, url, tries in job.get("links") or []:
        it = items.get(h) or {}
        error = str(it.get("error", "skipped")) if it else "skipped"
        if error in _AGAIN and tries + 1 < DETAIL_TRIES:
            want[h] = {"target": target, "url": url, "tries": tries + 1}
            continue
        rec = {"at": _iso(now), "error": error, "target": target, "attrs": []}
        dumps = mediainfo_dumps(str(it.get("text") or "")) if not error else []
        if dumps:
            rec["dumps"] = dumps
            _match(ctx, h, rec, now)    # at once when the file list is known, else when it comes (files_known)
        done[h] = rec
        seen.pop(target, None)          # looked at again now: what the page left unknown goes to the text
    ctx.store.put(DETAIL_TRIED_KEY, done)
    ctx.store.put(DETAIL_WANT_KEY, want)
    ctx.store.put(META_SEEN_KEY, seen)


def collect(ctx, now) -> None:
    """Saves the worker's answers to detail jobs, and wants again the pages of a job dropped as stale."""
    from .check import drop_stale_and_watch, fetch_result, finish_saved, result_saved, save_tried
    jobs = ctx.store.get(DETAIL_JOBS_KEY, {}) or {}
    for jid, job in list(jobs.items()):
        if job.get("saved"):
            continue
        result = fetch_result(ctx, jid)
        if result is None:
            continue
        if save_tried(ctx, jid, job, lambda: _save(ctx, job, result, now)):
            result_saved(ctx, now)
        ctx.store.put(DETAIL_JOBS_KEY, jobs)
    finish_saved(ctx, DETAIL_JOBS_KEY, jobs)
    out = {jid: job for jid, job in jobs.items() if not job.get("saved")}
    if drop_stale_and_watch(ctx, DETAIL_JOBS_KEY, jobs, now):
        want = ctx.store.get(DETAIL_WANT_KEY, {}) or {}
        for jid in set(out) - set(jobs):
            for target, h, url, tries in out[jid].get("links") or []:
                want.setdefault(h, {"target": target, "url": url, "tries": tries})
        ctx.store.put(DETAIL_WANT_KEY, want)


def submit(ctx, now) -> None:
    """One detail job at a time, of up to DETAIL_JOB_MAX wanted pages, oldest first."""
    from .check import _iso, new_job_id, put_job
    jobs = ctx.store.get(DETAIL_JOBS_KEY, {}) or {}
    want = ctx.store.get(DETAIL_WANT_KEY, {}) or {}
    if not want or any(not job.get("saved") for job in jobs.values()):
        return
    picked = list(want.items())[:DETAIL_JOB_MAX]
    job = {"id": new_job_id("dtl"), "kind": "detail", "items": [{"infohash": h, "url": w["url"]} for h, w in picked]}
    put_job(ctx, job)
    jobs[job["id"]] = {"at": _iso(now), "links": [[w["target"], h, w["url"], int(w.get("tries") or 0)]
                                                  for h, w in picked]}
    ctx.store.put(DETAIL_JOBS_KEY, jobs)
    for h, _ in picked:
        del want[h]
    ctx.store.put(DETAIL_WANT_KEY, want)
