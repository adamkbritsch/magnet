"""A file the owner wants again from another link. He took off the link it came from; the next best one downloads and
takes the file's place through the sorter's replace step. The old file stays until the new one is on the NAS and has
passed the sorter's check, and with no other link it stays until a search finds one. Only his click starts this.

The copy he has is deleted at the end, so a link is taken only when it is proved as for a delete (check.link_unknowns)
or is his own choice, holds one video file of the right episode, and is shared by somebody."""
import datetime
import os
import threading
import unicodedata

from . import check, search
from .doc import MovieDoc
from .match import our_file
from .names import upscaled
from .release import parse_release
from .search import _listed
from .units import KEY, chosen_for, covers, usable

REDO_KEY = "nfo.redo"       # {"target|file": {"target", "unit", "file", "was", "at", "state", "why", "infohash", "since", "no"}}
TICK_S = 60                 # how often a file under way is looked at
READ_WAIT_S = 7200          # how long a link may take to be read, or counted, before the next one is tried
ADD_WAIT_S = 600            # a torrent qBittorrent doesn't show by then never got there
UNDER_WAY = ("adding", "downloading")
_LOCK = threading.Lock()    # the HTTP thread begins and calls off, the check thread does the work
WORDS = {"language": "English audio", "fps": "frame rate", "identity": "title", "hdr": "HDR", "dv": "Dolby Vision", "atmos": "Atmos"}


def _all(store) -> dict:
    return store.get(REDO_KEY, {}) or {}


def targets(store) -> set:
    """The titles whose links are read before the rest, all of them: a file waits for one."""
    return {job["target"] for job in _all(store).values() if job["state"] not in UNDER_WAY + ("stopped",)}


def of(ctx, target) -> list:
    return [{k: job[k] for k in ("file", "unit", "state", "why", "infohash", "at")} for job in _all(ctx.store).values()
            if job["target"] == target]


def _made_here(entry) -> bool:
    """An upscale or a master: no link has that version, only what it was made from."""
    return search._master(entry) or upscaled(parse_release(entry.file.rsplit("/", 1)[-1]))


def in_use(ctx, doc) -> dict:
    """{(unit, file): the link that file on the NAS came from}: a download that holds our very file, else the last one
    nobody has read yet, else any link with our very file, else the last download. A file made here, or that nobody can
    say it of, isn't in it."""
    film = isinstance(doc, MovieDoc)
    there = [("", v) for v in doc.versions if v.on_nas] if film else [(e.key, e) for s in doc.seasons for e in s.episodes if e.on_nas]
    files = {ln.id: (check.link_files(ctx.store, ln.infohash) or {}).get("files") for ln in doc.links}
    out = {}
    for unit, entry in there:
        if _made_here(entry):
            continue
        mine = [ln for ln in doc.links if film or covers(ln.covers, unit)]
        holds = [ln for ln in mine if our_file(entry.size, files[ln.id])]
        came = [ln for ln in mine if ln.found.how == "original-download"
                and (ln in holds or len(there) == 1 or not film or ln.id in entry.covered_by.split())]
        best = [ln for ln in came if ln in holds] or [ln for ln in came if not files[ln.id]] or holds or came
        if best:
            out[unit, entry.file] = max(best, key=lambda ln: check._when(ln.found.at) or check._EPOCH)
    return out


def _came_from(ctx, doc, ln) -> tuple:
    """([(unit, file)], why none): the file on the NAS that came from this link, when just that file can be replaced."""
    mine = [at for at, x in in_use(ctx, doc).items() if x is ln]
    if len(mine) == 1 and (isinstance(doc, MovieDoc) or KEY.match(ln.covers)):
        return mine, ""
    if mine:
        return [], "it holds more than one episode: the files stay"
    if ln.found.how != "original-download":
        return [], "nothing on the NAS came from it"
    there = [v for v in doc.versions if v.on_nas] if isinstance(doc, MovieDoc) else [
        e for s in doc.seasons for e in s.episodes if e.on_nas and covers(ln.covers, e.key)]
    if there and all(map(_made_here, there)):
        return [], "that file was made here from it: it stays"
    if isinstance(doc, MovieDoc) and len(there) > 1 and not any(ln.id in v.covered_by.split() for v in there):
        return [], "it isn't clear which copy came from it: the files stay"
    return [], "nothing on the NAS came from it"


def begin(ctx, target, doc, ln) -> dict:
    """He takes this link off and wants its file again from the next one: {"again": [file], "stays": why not}."""
    found, stays = _came_from(ctx, doc, ln)
    at = check._iso(check.now_of(ctx))
    with _LOCK:
        jobs = _all(ctx.store)
        for unit, file in found:
            if (jobs.get(f"{target}|{file}") or {}).get("state") in UNDER_WAY:
                raise ValueError("another link is downloading for that file already")
            jobs[f"{target}|{file}"] = {"target": target, "unit": unit, "file": file, "was": ln.infohash, "at": at, "state": "looking",
                                        "why": "", "infohash": "", "since": {}, "no": []}
        ctx.store.put(REDO_KEY, jobs)
    return {"again": [file for _, file in found], "stays": stays}


def waits_for(store, target, infohash) -> bool:
    """Was this link taken off for a file that is under way (the writer may not have done it yet)?"""
    return any(job["target"] == target and job["was"] == infohash for job in _all(store).values())


def call_off(ctx, target, infohash) -> None:
    """He puts the link back: its file stays as it is. Too late once the other one downloads."""
    with _LOCK:
        jobs = _all(ctx.store)
        mine = [key for key, job in jobs.items() if job["target"] == target and job["was"] == infohash]
        if any(jobs[key]["state"] in UNDER_WAY for key in mine):
            raise ValueError("another link is downloading for that file already: delete that torrent first")
        ctx.store.put(REDO_KEY, {key: job for key, job in jobs.items() if key not in mine})


def tick(ctx, checker):
    """One step for each file under way; when to look again, or None with nothing to do."""
    left = False
    for key, job in _all(ctx.store).items():
        if job["state"] == "stopped":
            continue
        try:
            done = _step(ctx, key, job)
        except Exception as e:
            ctx.log(f"nfo: the new copy of {key} waits: {type(e).__name__}: {e}")
            done = False
        left = left or not done
        _save(ctx, key, None if done else job)
    return TICK_S if left else None


def _save(ctx, key, job) -> bool:
    """False when he called it off meanwhile."""
    with _LOCK:
        jobs = _all(ctx.store)
        if key not in jobs:
            return False
        if job is None:
            del jobs[key]
        else:
            jobs[key] = job
        ctx.store.put(REDO_KEY, jobs)
        return True


def _row(ctx, h):
    rows = ctx.qbit.get_json("/api/v2/torrents/info", {"hashes": h}) or []
    return rows[0] if rows else None


def _step(ctx, key, job) -> bool:
    """True when there is nothing left to do."""
    if job["state"] == "adding":
        _hand_over(ctx, job)
        return False
    if job["state"] == "downloading":
        return _landed(ctx, job)
    doc = ctx.read(job["target"])
    entry = _entry(doc, job)
    if entry is None:
        return True                             # the file went
    if any(ln.infohash == job["was"] for ln in doc.links):
        return False                            # the writer hasn't taken the link off yet
    ln, state, why = _next(ctx, doc, entry, job)
    category = _category(ctx, doc) if state == "adding" else ""     # before the link counts as used
    job.update(state=state, why=why, infohash=ln.infohash if ln is not None else "")
    if state in ("searching", "unsure") and not job.get("asked"):
        from . import levers
        levers.ask(ctx, "find", job["target"], job["unit"])
        job["asked"] = True
    if state == "adding":
        job["added"] = check._iso(check.now_of(ctx))
        if _save(ctx, key, job):                # on record before it is made
            ctx.torrents.add(ln.uri, category, paused=True)
    return False


def _entry(doc, job):
    if doc is None:
        return None
    entries = doc.versions if isinstance(doc, MovieDoc) else [e for s in doc.seasons for e in s.episodes]
    return next((e for e in entries if e.file == job["file"] and e.on_nas), None)


def _next(ctx, doc, entry, job) -> tuple:
    """(the link to use, "adding", ""), or (the link it waits for, the state, why)."""
    film, live = isinstance(doc, MovieDoc), [ln for ln in doc.links if usable(ln)]
    listed = None if film else _listed(ctx, job["target"])
    order, fits, _ = check.in_order(doc, job["unit"], "movie" if film else "episode", job["file"] if film else None, live, listed)
    mine = chosen_for(doc, job["unit"], job["file"] if film else "")
    unsure = None
    for ln in order:
        if ln.infohash in job["no"] or ln is not mine and ln.infohash not in fits:
            continue
        verdict, why = _weigh(ctx, doc, entry, ln, job, ln is mine, listed)
        if verdict == "yes":
            return ln, "adding", ""
        if verdict == "wait":
            return ln, "looking", why
        if verdict == "unsure" and unsure is None:
            unsure = ln, "unsure", why
    return unsure or (None, "searching", "no other link can take its place yet")


def _weigh(ctx, doc, entry, ln, job, chosen, listed) -> tuple:
    """Can this link's file take the place of ours? ("yes" | "wait" | "unsure" | "no", why)"""
    from .levers import _fake, _within
    now = check.now_of(ctx)
    waits = _within(now, job["since"].setdefault(ln.infohash, check._iso(now)), READ_WAIT_S)
    row = _row(ctx, ln.infohash)
    if row is not None:
        return ("wait", "it is being read") if row.get("category") == check.CHECK_CATEGORY else ("no", "")
    got = check.link_files(ctx.store, ln.infohash) or {}
    files = got.get("files")
    if not files:
        return ("wait", "what is in it is being read") if waits else ("no", "")
    if _fake(files) or our_file(entry.size, files) or not _one_file(ctx, job, files):
        return "no", ""
    if chosen:
        return "yes", ""
    if ln.status != "alive":
        return ("wait", "the people sharing it are being counted") if waits else ("no", "")
    from .evidence import learned_rules
    unknown = check.link_unknowns(doc, ln, learned_rules(ctx.store), gating=True, listed=listed, files=files,
                                  target=job["target"], store=ctx.store)
    if not unknown:
        return "yes", ""
    if "match" in unknown:
        return "no", ""
    if waits and "probe" not in got:
        return "wait", "what is in it is being read"
    return "unsure", "nobody could confirm its " + ", ".join(WORDS.get(a) or a for a in unknown) + ": use it first to take it anyway"


def _one_file(ctx, job, files) -> bool:
    """One video and nothing bigger, of the episode ours is, under a name the folder doesn't have (it would be
    written over before anything was checked)."""
    videos = [(str(n), s or 0) for n, s in files if check._episode_file(n)]
    if len(videos) != 1 or any((s or 0) > videos[0][1] for _, s in files):
        return False
    name = videos[0][0].rsplit("/", 1)[-1]
    if job["unit"] and check._held_episodes(name) != set(_episodes(job["unit"])):
        return False
    folder = os.path.dirname(ctx.paths.to_disk(f"{job['target']}/{job['file']}"))

    def same(n):
        return unicodedata.normalize("NFC", n).casefold()
    return same(name) not in {same(n) for n in os.listdir(folder)}


def _episodes(key) -> list:
    from .units import key_parts
    season, episodes, _ = key_parts(key)
    return [(season, e) for e in episodes]


def _category(ctx, doc) -> str:
    """The owner's own Movies or TV category: the sorter's replace step decides where the file goes."""
    kind = "movies" if isinstance(doc, MovieDoc) else "tv"
    return next(c["name"] for c in ctx.sorter.categories() if c["kind"] == kind and not c.get("automated"))


def _hand_over(ctx, job) -> None:
    """The stopped torrent is there: the sorter is told what it replaces, and only then it starts."""
    h = job["infohash"]
    if _row(ctx, h) is None:
        from .levers import _within
        if not _within(check.now_of(ctx), job["added"], ADD_WAIT_S):
            job.update(state="looking", no=job["no"] + [h])
        return
    try:
        ctx.sorter.replace_when_done(h, f"{job['target']}/{job['file']}")
    except ValueError as e:
        ctx.qbit.delete([h], files=False)       # it never started: what lies at its place is another torrent's
        job.update(state="stopped", why=str(e))
        return
    ctx.qbit.start([h])
    job["state"] = "downloading"


def _landed(ctx, job) -> bool:
    """What the sorter says of it. It keeps its word on a torrent for days after that is gone, and says "done" too when
    the copy didn't check out and the old file was kept."""
    said = (ctx.store.get("sorter.torrents", {}) or {}).get(job["infohash"]) or {}
    status, why = said.get("status"), said.get("why") or ""
    if status in ("done", "removed"):
        if not os.path.exists(ctx.paths.to_disk(f"{job['target']}/{job['file']}")):
            return True
        job.update(state="stopped", why="the new copy didn't check out: both are there")
    elif status != "copying" and _row(ctx, job["infohash"]) is None:
        return True                             # he deleted the torrent: the file stays
    elif status == "refused" or status == "failed" and said.get("tries", 0) >= 3:
        job.update(state="stopped", why=why or "its copy failed")
    else:
        job["why"] = why if status in ("waiting", "held", "failed") else ""
    return False
