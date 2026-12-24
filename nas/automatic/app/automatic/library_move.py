"""Moves a whole show or film folder between a library folder and its "-automated" twin on the same volume
(tv-automated <-> TV-Shows), or gives a show's folder, or a film's files, another name where they are, so that
Plex, Sonarr and the .nfo files follow and lose nothing.

The rename itself is instant; the care is around it. Nothing moves while someone watches, while Plex scans,
while a copy or an episode is on its way into the folder, or while Visionary has a hand in it (unless Visionary
asked). An upscale never goes into an automated folder, and a folder with a subtitle file Plex would lose a
track of is left alone. Before it: every file and Plex item is written to a journal, the .nfo writer and Sonarr
leave the show alone, and Plex's automatic trash emptying is held off. After it: only the new folder is scanned,
and unless every item is there under its own key with the same labels, watch state and subtitles, the folder is
renamed back. Only then is the old folder scanned and Sonarr told. A picture Plex changed by itself meanwhile
undoes nothing: it is put back from a copy made before.

A title its owner puts in the Trash (trash.py) goes to its volume's magnet-trash folder, where Plex forgets it, and comes
home from there the same way. Its journal is then what Plex gets back. Once such a folder has moved it stays moved, and
what doesn't work after that is only told.

One at a time. Each step is saved before it starts and can be run again, so a restart carries on.
"""

import contextlib
import http.client
import json
import os
import re
import shutil
import stat
import threading
import time

from .nfo.constants import AUTOMATIC, NFO_MOVIE, NFO_SHOW, VIDEO_EXTS
from .nfo.names import upscaled
from .nfo.paths import overlap
from .nfo.release import is_visionary_master, parse_release
from .nfo.rename import HALTED_KEY, STOPPED_KEY, off
from .nfo.subtitles import UNREAD, idx_tracks, renamed, sidecars
from .nfo.writer import SKIP_KEY, attention_clear, attention_post
from .pictures import Pictures
from .plex_back import forgotten, found_again, into_playlists, match_again, no_place, not_as_before, put_back
from .plex_items import SUBTITLES, AutoEmptyHold, PlexItems, compare_moved
from .sonarr import SonarrError
from .sorter import RelayError, _is_automated_folder

HOLDER = "automatic-mover"
JOBS_KEY, ID_KEY = "library.moves", "library.move_id"
KEPT = 200                      # finished moves remembered, the last to end: a name can be taken back for as long
STEPS = ("quiet", "snapshot", "rename", "verify", "record", "extras", "old_scan", "pictures", "sonarr",
         "finish")
BEFORE = STEPS[:3]              # nothing has moved yet: a stop here only puts things back
TWINS = ("library", "automated")    # the two ways between a library folder and its automated twin
TRASH = "magnet-trash"          # each volume's folder for what its owner threw away
WAYS = {"trash": (*BEFORE, "left", "finish"), "back": (*BEFORE, "listed", "playlists", "extras", "pictures", "sonarr", "finish")}
WORDS = {"files": ("new names for its files", "{}: its files have new names", "{}: a rename stopped"),
         "trash": ("move to the Trash", "{} is in the Trash", "{}: its move to the Trash stopped"),
         "back": ("way back from the Trash", "{} is back from the Trash", "{}: its way back from the Trash stopped")}
GIVEN_UP = {"left": "Plex may still show it", "listed": "what was yours in it was not put back in Plex",
            "playlists": "your playlists may miss it", "extras": "its extras may have lost their marks",
            "pictures": "its pictures may not be yours", "sonarr": "Sonarr may not follow it"}
VERIFY_S = 1800                 # Plex lists the new folder by then, or the move is undone
MATCH_S = 300                   # Plex finds out by itself by then what a title is that is back
EXTRAS_S = SCAN_S = SONARR_S = 900
POLL_S = (5, 10, 20, 30)
WAIT_S = 60                     # between looks while a move waits, and between tries of a step
TRIES = 30
HOLD_ALARM_S = 4 * 3600
UNFINISHED = "a library move of it is not finished"
ALARM_KEY = "autoempty-holds"
AWAY = (OSError, ValueError, http.client.HTTPException, SonarrError, RelayError)   # a service not answering


class Refused(Exception):
    """Nothing was touched, and asking again changes nothing."""


class Halt(Exception):
    """The move cannot go on: undone."""


class Wait(Exception):
    """Not now: put back, and tried again later."""


def _name_fits(name):
    return bool(name and name == name.strip() and not name.startswith(".") and "/" not in name and name.isprintable()
                and len(name.encode()) <= 255)


def destination(roots, path, to, name=None):
    """(kind, where it goes) for a folder directly inside a library folder, or Refused. With a name: that name, in
    the folder it is in."""
    parent, now = os.path.split(path)
    for kind, folders in (("show", roots.tv), ("movie", roots.movies)):
        if parent not in folders or not now:
            continue
        if to == "trash":
            if not _name_fits(name):
                raise Refused("that is no name for a folder")
            return kind, f"{trash_of(path)}/{name}"
        if name is not None:
            if kind != "show":
                raise Refused("only a show's folder is given another name")
            if not _name_fits(name):
                raise Refused("that is not a new name for a folder")
            return kind, f"{parent}/{name}"
        if _is_automated_folder(parent) != (to == "library"):
            raise Refused(f"it is not in {'an automated' if to == 'library' else 'a library'} folder")
        twins = [f for f in folders if os.path.dirname(f) == os.path.dirname(parent)
                 and _is_automated_folder(f) == (to == "automated")]
        if len(twins) != 1:
            raise Refused(f"its volume has {len(twins)} folders it could go to, not one")
        return kind, f"{twins[0]}/{now}"
    raise Refused("only a folder directly inside a Movies or TV library folder moves")


def trash_of(path):
    """The trash folder of a path's volume."""
    return "/".join(path.split("/")[:3]) + f"/{TRASH}"


def in_flight(relay, mover):
    """copying(paths) for the move: why a copy or a move between volumes has a hand in one of them, or ""."""
    def look(paths):
        jobs = list((relay.call("GET", "v1/jobs") or {}).get("active") or [])
        jobs += [j for j in mover.view()["jobs"] if j["state"] in ("queued", "running")] if mover else []
        for j in jobs:
            src = (j.get("src") or "").rstrip("/")
            dest = (j.get("dest_dir") or "").rstrip("/") + "/" + (j.get("dest_name") or os.path.basename(src))
            if overlap((src, dest), paths):
                return "a copy into it or out of it is on its way"
        return ""
    return look


def is_upscale(name):
    """An upscaled video, by its name: a Visionary master, or a download that says so."""
    return is_visionary_master(name) or upscaled(parse_release(name))


def _by_visionary(job):
    return job["by"].strip().lower() == "visionary"


def _edition(name):
    found = re.search(r"\{edition-([^}]+)\}", name)
    return found.group(1) if found else ""


def _swap(path, old, new):
    return new + path[len(old):] if path.startswith(old + "/") else path


class LibraryMove:
    def __init__(self, store, paths, roots, plex, hooks, *, sonarr=None, streaming, copying, holds_dir, journal_dir,
                 tidying=lambda: (), visionary=None, record=lambda old, new, kind: None, log=print, clock=time.time,
                 sleep=time.sleep):
        self.store, self.paths, self.roots, self.plex, self.hooks = store, paths, roots, plex, hooks
        self.sonarr, self.streaming, self.copying, self.tidying = sonarr, streaming, copying, tidying
        self.holds_dir, self.journal_dir, self.log = holds_dir, journal_dir, log
        self.visionary, self.record = visionary, record
        self.clock, self.sleep = clock, sleep
        self.items = PlexItems(plex)
        self.pictures = Pictures(self.items, sleep)
        self.hold = AutoEmptyHold(plex, holds_dir, HOLDER, clock)
        self.trash = lambda: None                       # the trash.Trash, which is made after this
        self._lock, self._wake = threading.RLock(), threading.Event()
        self._jobs = list(store.get(JOBS_KEY, []) or [])

    # -- asking ----------------------------------------------------------------------------
    def enqueue(self, path, by="", to="library", name=None, files=None, journal=None):
        """name: the folder's new name where it is, instead of a move. Only for the Trash: to="trash" with the folder's name
        there and the exact files its owner said yes to; to="back" with the id of the move that took it there."""
        if to == "trash" and name and files:
            return self._enqueue(path, by, to, name, files=files)
        if to == "back" and journal is not None:
            return self._enqueue(path, by, to, None, journal=int(journal))
        if to not in TWINS:
            raise ValueError('"to" is library or automated')
        return self._enqueue(path, by, to if name is None else "rename", name)

    def enqueue_names(self, folder, names, by=""):
        """names: {a video in this film's folder: the name it gets}. What is named after a video goes with it."""
        return self._enqueue(folder, by, "files", dict(names))

    def _enqueue(self, path, by, to, name, **more):
        src, roots = str(path).rstrip("/"), self.roots()
        with self._lock:
            same = next((j for j in self._jobs if (j["src"], j["to"], j.get("name")) == (src, to, name)
                         and j["state"] in ("queued", "running")), None)
            if same:
                if str(by) not in (same["by"], *same.get("also", ())):
                    same["also"] = [*same.get("also", ()), str(by)]     # who follows it too: drop() asks
                    self._save()
                return {"id": same["id"]}
            jid = int(self.store.get(ID_KEY, 1) or 1)
            self.store.put(ID_KEY, jid + 1)
            job = {"id": jid, "state": "queued", "step": "check", "src": src, "dest": None, "to": to, "name": name,
                   "by": str(by), "kind": None, "note": None, "error": None, "warnings": [], "tries": 0,
                   "at": self.clock(), **more}
            try:                                    # any other error is the caller's, and nothing is queued
                job["kind"], job["dest"] = (_film(roots, src) if to == "files" else self._home(roots, job) if to == "back"
                                            else destination(roots, src, to, name))
                self._still_possible(job)
            except Refused as e:
                self._end(job, "refused", str(e))
            self._jobs.append(job)
            self._save()
        self._wake.set()
        return {"id": jid}

    def why_not(self, path, to):
        """Why this folder can't go there now, or "". Only asks: nothing is queued."""
        src = str(path).rstrip("/")
        try:
            _, dest = destination(self.roots(), src, to)
            self._still_possible({"src": src, "dest": dest, "to": to})
        except Refused as e:
            return str(e)
        except OSError:
            return "its folder can't be read now"
        return self.busy([src, dest])

    def busy(self, paths, but=None):
        """Why a move not yet ended has a hand in one of these, or "" (the .nfo writer and the organizer ask). but: the id of
        one that doesn't count."""
        with self._lock:
            mine = {p for j in self._jobs if j["state"] in ("queued", "running") and j["id"] != but for p in (j["src"], j["dest"])}
        return UNFINISHED if overlap(mine, paths) else ""

    def trashed(self, paths, ends=()):
        """Why the title with one of these folders can't be kept: it is on its way to the Trash, in it, or on its way home; or "".
        ends: the two of a move of it that goes on. What is in the Trash from there is another title."""
        with self._lock:
            job = next((j for j in reversed(self._jobs) if j["to"] in WAYS and j["state"] in ("queued", "running", "moved")
                        and overlap((j["src"], j["dest"]), paths if j["state"] == "moved" else (*paths, *ends))), None)
        if job and job["state"] != "moved":
            return ("it is on its way to the Trash: once it is there, use Put Back" if job["to"] == "trash" else
                    "it is on its way back from the Trash: ask again once it is home")
        there = job and job["to"] == "trash" and os.path.isdir(self._disk(job["dest"])) and not os.path.isdir(self._disk(job["src"]))
        return "it is in the Trash: use Put Back there" if there else ""

    def view(self, jid):
        with self._lock:
            job = next((j for j in self._jobs if j["id"] == int(jid)), None)
            return {k: job[k] for k in ("id", "state", "step", "src", "dest", "note", "error")} if job else None

    def of(self, what):
        """The newest move between a library folder and its automated twin with this id, or with this folder at one of its
        ends: view() with who asked for it first, `to`, and where the title is now, `at`: "" when that can't be seen. Or None.
        Where it never went, came back from, or has left since, a folder of that name is another title's."""
        def went(j):
            return j["step"] not in ("check", *BEFORE, "unwind") or j.get("stuck")
        with self._lock:
            job = max((j for j in self._jobs if j["to"] in TWINS and what in (j["id"], j["src"], j["dest"])),
                      key=lambda j: (j["state"] != "refused", j["id"]), default=None)
            if not job:
                return None
            got, src, dest = {**self.view(job["id"]), "to": job["to"], "by": job["by"]}, job["src"], job["dest"]
            at, or_at = (dest, src) if went(job) else (src, dest if got["state"] == "running" else "")
            for j in self._jobs:                        # every later one that took it on, to the Trash too
                if j["id"] > job["id"] and j["src"] == at and went(j):
                    at, or_at = j["dest"], ""
        ends = [f for f in (what, at, or_at) if f in (src, dest) and f]     # a folder that is there says it itself
        return {**got, "at": next((f for f in ends if os.path.isdir(self._disk(f))), "")}

    def drop(self, jid, by=None):
        """Takes back a move between a library folder and its automated twin that has not begun, or was put back to wait:
        it never runs. False for one that has begun or ended, and for the Trash's, which it follows itself. by: only when
        nobody but these asked for it."""
        with self._lock:
            job = next((j for j in self._jobs if j["id"] == jid and j["state"] == "queued" and j["to"] in TWINS), None)
            if job and by is not None and not {job["by"], *job.get("also", ())} <= set(by):
                return False
            if job:
                self.forget(jid)                    # the journal, when it had begun before
                job["warnings"] = []
                self._end(job, "refused", "it was taken back")
                self._save()
        return bool(job)

    def call_off(self, stays, why="it was taken back"):
        """Takes back moves to the Trash, all of them or none. stays: {the folder's name there: the move's id, or None when it was never
        told}. True: none of them runs any more, and each folder is where it was. False: one has begun, or isn't known any more."""
        with self._lock:
            jobs = {j["name"]: j for j in self._jobs if j["to"] == "trash" and j["name"] in stays}
            if any(jobs[name]["state"] not in ("queued", "refused") if name in jobs else jid is not None for name, jid in stays.items()):
                return False
            for job in jobs.values():
                if job["state"] == "queued":
                    self.forget(job["id"])          # the journal, when it had begun before
                    job["warnings"] = []
                    self._end(job, "refused", why)
            self._save()
        return True

    def forget(self, jid):
        """The title a move took to the Trash is home or deleted: its journal and picture copies go. They stay when it came
        home without something that is in them."""
        with self._lock:
            if any(j.get("journal") == int(jid) and j.get("keep_copies") for j in self._jobs):
                return
        job = {"id": int(jid)}
        shutil.rmtree(self._copies(job), ignore_errors=True)
        with contextlib.suppress(FileNotFoundError):
            os.remove(self._journal_path(job))

    def names(self, folder=None):
        """The renames of files it remembers, the newest first, and how each stands."""
        with self._lock:
            return [{k: j[k] for k in ("id", "state", "src", "name", "by", "note", "error", "at")}
                    for j in reversed(self._jobs) if j["to"] == "files" and folder in (None, j["src"])]

    # -- the worker ------------------------------------------------------------------------
    def run(self):
        while True:
            try:
                wait = self.tick()
            except Exception as e:                  # the thread must outlive any one bad answer
                self.log(f"library move: {type(e).__name__}: {e}")
                wait = WAIT_S
            self._wake.wait(wait)
            self._wake.clear()

    def tick(self):
        self._hold_alarm()
        with self._lock:
            jobs = sorted((j for j in self._jobs if j["state"] in ("queued", "running")),
                          key=lambda j: j["state"] != "running")
        for job in jobs:
            if job["state"] not in ("queued", "running"):       # the Trash took it back with the one before
                continue
            if job["state"] != "running":
                why = no = None
                try:
                    why = self._not_yet(job)
                except Refused as e:
                    no = str(e)
                with self._lock:
                    if job["state"] != "queued":    # taken back since tick() chose it, by drop() or call_off()
                        continue
                    if no:
                        self._end(job, "refused", no)
                    elif why:
                        job["note"] = why
                    else:
                        job.update(state="running", step="quiet", note=None, tries=0)
                    self._save()
                if no or why:
                    continue
            self._work(job)
            break
        return WAIT_S

    def _work(self, job):
        steps = WAYS.get(job["to"], STEPS)
        while job["state"] == "running":
            step = job["step"]
            try:
                getattr(self, "_" + step)(job)
            except Wait as e:
                self._stop(job, str(e), "queued")
            except Halt as e:
                self._stop(job, str(e), "failed")
            except Exception as e:
                if step in BEFORE:                  # a service away is waited for; anything else would only repeat
                    self._stop(job, _said(e), "queued" if isinstance(e, AWAY) else "failed")
                else:
                    if not self.streaming():        # stream-guard pauses Sonarr while someone watches
                        job["tries"] += 1
                    job["note"] = f"trying again: {_said(e)}"
                    if job["tries"] >= TRIES and job["to"] in WAYS and step in GIVEN_UP:
                        self._warn(job, [f"{GIVEN_UP[step]} ({_said(e)})"])
                        job.update(step=steps[steps.index(step) + 1], tries=0, keep_copies=True)
                    elif job["tries"] >= TRIES:
                        self._end(job, "failed", f"stopped at {step}: {_said(e)}; what was put on hold for it is left so")
                    self._save()
                    return
            else:
                if job["step"] == step and step in steps and job["state"] == "running":
                    job["step"] = steps[steps.index(step) + 1]
                job["tries"] = 0
                if job["state"] == "running":       # one that waits again keeps its note, and drop() may have ended it already
                    job["note"] = None
            self._save()

    def _stop(self, job, why, then):
        """What follows a step that could not go on: back to how it was, by way of a rename once it has moved."""
        untouched = job["step"] in BEFORE and not job.get("touched")
        job.update(step="unwind" if untouched else "rollback", then=then, why=why)

    def _save(self):
        with self._lock:
            done = [j for j in self._jobs if j["state"] not in ("queued", "running")]
            for j in sorted(done, key=lambda j: j.get("ended", 0))[:-KEPT]:     # the last to end stay; one from before doesn't say when
                self._jobs.remove(j)
            self.store.put(JOBS_KEY, self._jobs)

    def _end(self, job, state, error=None, note=None):
        job.update(state=state, error=error, note=note, ended=self.clock())
        job.pop("files", None)
        name = os.path.basename(job["dest"] or "" if job["to"] == "back" else job["src"]) or job["src"]
        said, files = error or note or "", job["to"] == "files"
        what, done, stopped = WORDS.get(job["to"], ("library move", "{} moved", "{}: a library move stopped"))
        its = job["dest"] if job["to"] == "back" or state == "moved" and job["to"] != "trash" else job["src"]       # never one in the Trash
        self.store.event("move", "", f"{name}: {what} {state.replace('_', ' ')}" + (f" -- {said}" if said else ""), folder=its or "")
        self.log(f"library move {job['id']}: {state}" + (f" -- {said}" if said else ""))
        told, key = ([error] if error and state != "refused" else []) + job["warnings"], f"library-move-{job['id']}"
        titles = {"moved": f"{done.format(name)}, with something to check", "rolled_back": f"{name} was put back where it was"}
        if files:
            titles["rolled_back"] = f"{name}: its files have their old names back"
            if job.get("touched") and state in ("failed", "rolled_back"):
                key = STOPPED_KEY
                self.store.put(HALTED_KEY, {"reason": f"{name}: {error}", "at": self.clock()})
                told.append("New films keep their names until renaming is switched on again")
        if told:
            attention_post(self.store, key, titles.get(state, stopped.format(name)), "; ".join(told), self.clock)

    @staticmethod
    def _warn(job, words):
        job["warnings"] += [w for w in words if w not in job["warnings"]]

    def _until(self, seconds, look):
        """Looks until nothing is missing. Returns what still is when the time is up."""
        end, n = self.clock() + seconds, 0
        while True:
            try:
                left = look()
            except Exception as e:
                left = [_said(e)]
            if not left or self.clock() >= end:
                return left
            self.sleep(POLL_S[min(n, len(POLL_S) - 1)])
            n += 1

    def _hold_alarm(self):
        """A hold left open keeps Plex's trash from ever being emptied. It is reported, never cleared here."""
        old = []
        for n in sorted(os.listdir(self.holds_dir)) if os.path.isdir(self.holds_dir) else []:
            if n.endswith(".hold") and self.clock() - os.stat(os.path.join(self.holds_dir, n)).st_mtime > HOLD_ALARM_S:
                old.append(n[:-5])
        posted = (self.store.get("attention.posted") or {}).get(ALARM_KEY)
        if old:
            detail = f"Held for over {HOLD_ALARM_S // 3600} hours by: {', '.join(old)}"
            if not posted or posted["detail"] != detail:
                attention_post(self.store, ALARM_KEY, "Plex is not emptying its trash", detail, self.clock)
        elif posted:
            attention_clear(self.store, ALARM_KEY)

    # -- before ----------------------------------------------------------------------------
    def _disk(self, relay):
        return self.paths.to_disk(relay) or ""

    def _still_possible(self, job):
        if not os.path.isdir(self._disk(job["src"])):
            raise Refused("there is no such folder")
        if job["to"] == "files":
            self._names_possible(job)
        elif os.path.lexists(self._disk(job["dest"])):
            raise Refused("a folder of that name is already where it would go")
        if job["to"] == "trash":
            if not os.path.isdir(self._disk(trash_of(job["src"]))):
                raise Refused("its volume has no Trash folder")
            other = first_change(job["files"], exact_files(self._disk(job["src"])))
            if other:
                raise Refused(f"{other} is not as it was when it was put in the Trash")
        if job["to"] in WAYS:                       # two tracks in one file were a warning in the owner's question
            return
        for p in _listing(self._disk(job["src"])):
            name = os.path.basename(p)
            if name.startswith(".") or not name.lower().endswith(".idx"):
                continue
            try:
                tracks = idx_tracks(os.path.join(self._disk(job["src"]), p))
            except OSError:
                raise Refused(f"{name} {UNREAD}") from None
            if tracks > 1:
                raise Refused(f"{name} holds {tracks} subtitle tracks, and Plex keeps only one of them "
                              "after any change to its folder")
        if job["to"] == "rename":
            for root in self.roots().tv:
                if os.path.lexists(self._disk(f"{root}/{job['name']}")):
                    raise Refused(f"a folder of that name is already in {root}, and Plex would take both for one show")
        if job["to"] == "automated":
            master = next((n for n in self._changed(job) if is_upscale(n)), None)
            if master:
                raise Refused(f"{master} is an upscale; upscales stay in the manual folders")

    def _names_possible(self, job):
        if job["by"] == AUTOMATIC and off(self.store):
            raise Refused(off(self.store))
        here = self._files(job)
        for old, new in job["name"].items():
            if old not in here or not old.lower().endswith(VIDEO_EXTS):
                raise Refused(f"there is no video {old} in it")
            if not _name_fits(new) or new == old or os.path.splitext(new)[1] != os.path.splitext(old)[1]:
                raise Refused(f"that is not a new name for {old}")
        pairs = self._pairs(job)
        taken = next((n for n in pairs.values() if n in here or list(pairs.values()).count(n) > 1), None)
        if taken:
            raise Refused(f"{taken} is already there")

    def _files(self, job):
        folder = self._disk(job["src"])
        return {n for n in os.listdir(folder) if os.path.isfile(os.path.join(folder, n))}

    def _pairs(self, job):
        """{old name: new name} of the videos it is about and of what is named after them."""
        here, out = self._files(job), {}
        videos = {n for n in here if n.lower().endswith(VIDEO_EXTS)}
        beside = sidecars(sorted(videos), sorted(here - videos))
        for old, new in job["name"].items():
            out[old] = new
            out.update((n, renamed(n, old, new)) for n in beside.get(old, ()))
        return out

    def _editions(self, job):
        """{file in Plex: the edition its new name gives it}, for those whose name says another one than before."""
        folder = self.paths.to_plex(job["src"])
        return {f"{folder}/{old}": _edition(new) for old, new in job["name"].items()
                if _edition(old) != _edition(new)} if job["to"] == "files" else {}

    def _changed(self, job):
        """{name: when it last changed} of the folder's files, without the .nfo written here."""
        out = {}
        for p, (_, at) in _listing(self._disk(job["src"])).items():
            if p not in (NFO_SHOW, NFO_MOVIE):
                n = os.path.basename(p)
                out[n] = max(at, out.get(n, at))
        return out

    def _upscaler(self, job):
        """What Visionary has a hand in, or "" (its own requests are not asked about)."""
        if not self.visionary or _by_visionary(job):
            return ""
        self.visionary.refresh()
        return self.visionary.busy(job["src"], self._changed(job))

    def _not_yet(self, job):
        """Why the move waits, or "". Raises Refused. It holds no lock, for the Trash asks the mover while it has its own."""
        self._still_possible(job)
        try:
            why = self._busy(job)
            if why:
                return why
            if job["to"] not in WAYS and self._series(job) and not self._sonarr_path(job):
                raise Refused("Sonarr does not have the folder it would go to")
            self._find(job)
            if why := self._upscaler(job):
                return why
            trash = self.trash() if job["to"] == "trash" else None
            return trash.ask_again(job["src"]) if trash else ""     # last, for what it hears may be a minute old
        except Refused:
            raise
        except Exception as e:                      # it waits, and holds up no other move
            return _said(e)

    def _busy(self, job):
        """What has a hand in the folder or in Plex now, or ""."""
        if self.streaming():
            return "someone is watching on Plex"
        why = self.copying([job["src"], job["dest"]])
        if why:
            return why
        series = self._series(job)
        if series and self.sonarr.call("GET", "queue/details", {"seriesId": series["id"]}):
            return "Sonarr has an episode of it on its way"
        if series and series["id"] in self.tidying():
            return "its season folders are being tidied"
        return "Plex is scanning" if self.items.scanning() else ""

    def _series(self, job):
        """Sonarr's series in this folder, or None."""
        if job["kind"] != "show" or not self.sonarr:
            return None
        home = job["dest" if job["to"] == "back" else "src"]
        return next((s for s in self.sonarr.call("GET", "series") or []
                     if self.paths.from_sonarr((s.get("path") or "").rstrip("/")) == home), None)

    def _home(self, roots, job):
        """(kind, where it was) for a folder in the Trash, by the journal of the move that took it there; or Refused."""
        try:
            was = self._journal(job)
        except (OSError, ValueError):
            was = {}
        if not was or was["dest"] != job["src"]:
            raise Refused("the journal of its move to the Trash is not there, so nobody knows where it was")
        root = os.path.dirname(was["src"])
        if root not in (*roots.tv, *roots.movies):
            raise Refused("the folder it was in is no library folder any more")
        return "show" if root in roots.tv else "movie", was["src"]

    def _find(self, job):
        """The folder's items in Plex: job["section"] and job["rks"]."""
        if job["to"] == "back":
            job["section"] = self.items.section(self.paths.to_plex(job["dest"]) or "")
            if not job["section"]:
                raise Refused("Plex does not have the folder it was in")
            return
        old = self.paths.to_plex(job["src"])
        section = self.items.section(old) if old else None
        new = old if job["to"] == "trash" else self.paths.to_plex(job["dest"])
        if not section or not new or self.items.section(new) != section:
            raise Refused("Plex does not have both folders in one library")
        mine = {i for f, items in self.items.walk(section, self._leaf(job)).items() if f.startswith(old + "/")
                for i in items}
        if not mine and job["to"] != "trash":
            raise Refused("Plex does not list anything in it")
        if job["kind"] == "show":
            shows = {show for _, show in mine}
            if len(shows) != 1 and job["to"] != "trash":
                raise Refused(f"Plex files it as {len(shows)} shows, not one")
            job["top"] = sorted(shows)
        else:
            job["top"] = sorted({rk for rk, _ in mine})
        editions = self._editions(job)
        if editions:
            items = self.items.items(job["top"])
            for f, e in editions.items():
                if any(i["edition"] == e and f not in {p["file"] for p in i["parts"]} for i in items):
                    raise Refused(f"Plex has {f'a {e} edition' if e else 'one without an edition'} of it already")
        job["section"] = section

    @staticmethod
    def _leaf(job):
        return "episode" if job["kind"] == "show" else "movie"

    def _quiet(self, job):
        """The .nfo writer, Sonarr and Plex's trash leave it alone. What was changed is noted before it is."""
        if "skipped" not in job:
            have = self.store.get(SKIP_KEY) or []
            job["skipped"] = [p for p in dict.fromkeys((job["src"], job["dest"])) if p not in have]
            series = self._series(job)
            job["series"] = {"id": series["id"], "monitored": bool(series.get("monitored")),
                             "files": _files_of(series)} if series else None
            if job["to"] == "back":                 # as it was before the Trash; until it is home nothing is looked for
                was = self._journal(job)["series"]
                if was and not series:
                    self._warn(job, ["Sonarr no longer has it"])
                job["series"] = {**was, "id": series["id"], "monitored": was["monitored"] or bool(series.get("monitored"))} \
                    if was and series else None
            self._save()
        self.store.update(SKIP_KEY, lambda have: (have or []) + [p for p in job["skipped"] if p not in (have or [])])
        if job["series"] and job["series"]["monitored"] and job["to"] != "back":
            self._sonarr_put(job, monitored=False)
        if job["to"] in WAYS:                       # Plex shall forget it, and finds it new later
            return
        try:
            self.hold.take(f"library move {job['id']} for {job['by'] or 'Magnet'}")
        except AWAY as e:
            raise Halt(str(e)) from None

    def _snapshot(self, job):
        """The journal: every file and every Plex item, before anything moves, with a copy of each picture."""
        if job["to"] == "back":
            return                                  # the one of its move to the Trash
        old = self.paths.to_plex(job["src"])
        rks = [rk for top in job["top"] for rk in self.items.family(top)] if job["kind"] == "show" else job["top"]
        items = self.items.items(rks)
        if len(items) != len(rks):                  # none: it has another key by now, or Plex can't say, so it waits
            raise (Halt if items else OSError)(f"Plex gave the details of {len(items)} of its {len(rks)} items")
        extras = self.items.extras(rks, old)
        for x in extras:
            x["others"] = self.items.others_views(x["rk"])
        asked = self.visionary.status() if self.visionary else None
        silent = asked and asked["on"] and not asked["saved_at"] and not _by_visionary(job)
        job["warnings"] = ["Visionary has never answered, so what it has in work was not known"] if silent else []
        undo, lists = "rename dest back to src, then scan both folders in Plex", []
        if job["to"] == "files":
            job["pairs"] = self._pairs(job)
            undo = "give each file in names its old name back, then scan the folder in Plex"
        if job["to"] == "trash":
            undo = "Put Back in the Trash; by hand, rename dest back to src, then scan src in Plex"
            lists = [{"id": key, "title": title, "items": self.items.entries(key)} for key, title in self.items.playlists()]
            lists = [p for p in lists if any(rk in rks for _, rk in p["items"])]
        journal = {"id": job["id"], "at": self.clock(), "by": job["by"], "src": job["src"], "dest": job["dest"],
                   "names": job.get("pairs"), "visionary": asked, "undo": undo,
                   "files": _listing(self._disk(job["src"])), "series": job["series"],
                   "plex": {"section": job["section"], "items": items, "extras": extras, "playlists": lists,
                            "trashed": sorted(self.items.trashed(job["section"], self._leaf(job)))}}
        os.makedirs(self.journal_dir, exist_ok=True)
        self.pictures.save(items, self._copies(job))
        path = self._journal_path(job)
        # Read by the group, and so by the nightly backup, whatever the umask.
        with open(os.open(path + ".tmp", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o640), "w") as f:
            json.dump(journal, f, indent=1)
            f.flush()
            os.fsync(f.fileno())
        os.replace(path + ".tmp", path)

    def _journal_path(self, job):
        return os.path.join(self.journal_dir, f"library-move-{job.get('journal') or job['id']}.json")

    def _copies(self, job):
        """Where the copies of its pictures are, until the move has ended with all of them right."""
        return os.path.join(self.journal_dir, f"library-move-{job.get('journal') or job['id']}-pictures")

    def _journal(self, job):
        with open(self._journal_path(job)) as f:
            return json.load(f)

    # -- the move --------------------------------------------------------------------------
    def _rename(self, job):
        if job["to"] == "files":
            self._rename_files(job)
            return
        src, dest = self._disk(job["src"]), self._disk(job["dest"])
        if os.path.isdir(dest) and not os.path.lexists(src):
            return                                  # renamed just before a restart
        self._last_look(job)
        try:
            os.rename(src, dest)
        except OSError as e:
            raise Halt(f"it could not be renamed: {e.strerror or e}") from None

    def _last_look(self, job):
        """The journal took a while."""
        try:
            why = self._busy(job) or self._upscaler(job)
            self._still_possible(job)
        except Refused as e:
            raise Halt(str(e)) from None
        if why:
            raise Wait(why)

    def _rename_files(self, job):
        folder = self._disk(job["src"])
        if not job.get("touched"):                  # else a restart came in between: the rest follows
            self._last_look(job)
            if self._pairs(job) != job["pairs"]:
                raise Wait("a file came into its folder or left it")
            job["touched"] = True
            self._save()
        try:
            for old, new in job["pairs"].items():
                src, dest = os.path.join(folder, old), os.path.join(folder, new)
                if os.path.lexists(dest):
                    if os.path.lexists(src):
                        raise FileExistsError(17, f"{new} is already there")
                    continue
                os.rename(src, dest)
        except OSError as e:
            raise Halt(f"its files could not be renamed: {e.strerror or e}") from None

    def _names_back(self, job):
        """Each file gets its old name back. Returns the new names that stayed, their old one being there again."""
        folder, left = self._disk(job["src"]), []
        for old, new in reversed(job["pairs"].items()):
            src, dest = os.path.join(folder, old), os.path.join(folder, new)
            if os.path.lexists(dest):
                if os.path.lexists(src):
                    left.append(new)
                else:
                    os.rename(dest, src)
        return left

    def _where(self, job, back=False):
        """where(file in Plex) -> its place now; with `back`, once it has been undone."""
        old, new = self.paths.to_plex(job["src"]), self.paths.to_plex(job["dest"])
        if back:
            return lambda f: f
        if job["to"] == "files":
            moved = {f"{old}/{a}": f"{old}/{b}" for a, b in job["pairs"].items()}
            return lambda f: moved.get(f, f)
        return lambda f: _swap(f, old, new)

    def _verify(self, job):
        """Every item is there at the new path, on its own key, with nothing lost; or Halt, which undoes it."""
        journal, dest = self._journal(job), job["dest"]
        have = _listing(self._disk(dest))
        gone = [f for f in journal["files"] if job.get("pairs", {}).get(f, f) not in have]
        if gone:
            raise Halt(f"{len(gone)} of its files are not in the new folder")
        self._scan(job, dest)
        looked = set()
        left = self._until(VERIFY_S, lambda: self._problems(job, journal, self._where(job), looked,
                                                               self._editions(job)))
        if left:
            raise Halt(f"Plex did not take it over whole: {left[0]}" + (f" (and {len(left) - 1} more)" if left[1:] else ""))
        # From here it stays: the writer moves its index, ahead of the rows waiting for the old folder.
        if job["to"] == "files":
            self.hooks.files_named(job["src"], job["name"], job["at"])
        else:
            self.hooks.folder_moved(job["src"], dest, job["at"])

    def _scan(self, job, relay):
        self.plex.refresh(job["section"], self.paths.to_plex(relay))

    def _problems(self, job, journal, where, looked, editions=None):
        """What is not yet, or no longer, as the journal has it. where(file): its place now."""
        old = self.paths.to_plex(job["src"])
        now, wrong = compare_moved(self.items, job["section"], self._leaf(job), journal["plex"]["items"], where,
                                   lambda b: self._has_sidecar(journal, b, old), looked, editions=editions)
        if now is not None:
            job["now"] = now
        return [text for _, text in wrong]

    @staticmethod
    def _has_sidecar(journal, item, old):
        stems = [os.path.splitext(p["file"][len(old) + 1:])[0] for p in item["parts"] if p["file"].startswith(old + "/")]
        return any(f.lower().endswith(SUBTITLES) and f.startswith(s + ".") for s in stems for f in journal["files"])

    # -- the Trash -------------------------------------------------------------------------
    def _left(self, job):
        """It is in the Trash: Plex and the .nfo index let it go. Sonarr stays as _quiet left it."""
        self.hooks.removed(job["src"])
        old = self.paths.to_plex(job["src"]) + "/"
        self._scan(job, job["src"])
        self._scan(job, os.path.dirname(job["src"]))

        def listed():
            return [f for f in self.items.walk(job["section"], self._leaf(job)) if f.startswith(old)]
        if self._until(SCAN_S, listed):
            self._warn(job, ["Plex still lists it as missing, until its own trash is emptied"])

    def _listed(self, job):
        """It is home: Plex lists it again as what it was, and gets back what it forgot."""
        self.hooks.returned(job["dest"], job["at"])
        self._scan(job, job["dest"])
        before, folder = self._journal(job)["plex"]["items"], self.paths.to_plex(job["dest"])

        job["now"], other = {}, []

        def look(guids=True):
            job["now"], missing, other[:] = found_again(self.items, job["section"], self._leaf(job), before, folder)
            return [f"{missing} of its files are not listed in Plex"] if missing else \
                [f"Plex takes {b['title']} for something else" for b in other] if guids else []
        left = self._until(VERIFY_S, lambda: look(False)) or self._until(MATCH_S, look)
        if match_again(self.items, other, job["now"]):
            left = self._until(MATCH_S, look)
        now = job["now"]
        job["top"] = [now[b["rk"]] for b in before if b["type"] in ("show", "movie") and b["rk"] in now]
        here = [b for b in before if b["rk"] in now]
        put_back(self.items, job["section"], here, now)
        left += [f"{b['title']}: Plex lists it another way now, so what was yours in it was not put back"
                 for b in no_place(before, now, folder)]
        left += self._until(MATCH_S, lambda: not_as_before(self.items, here, now, folder))
        if left:
            job["keep_copies"] = True
            self._warn(job, [left[0] + (f" (and {len(left) - 1} more)" if left[1:] else "")])

    def _playlists(self, job):
        """What left the owner's playlists with it is in them again."""
        plex = self._journal(job)["plex"]
        left = into_playlists(self.items, plex["playlists"], plex["items"], job.get("now") or {}, self.paths.to_plex(job["dest"]))
        if left:
            job["keep_copies"] = True
            self._warn(job, left)

    # -- after -----------------------------------------------------------------------------
    def _record(self, job):
        """The permanent record's line, which Visionary follows with its own records; one for each file."""
        files = [(f"{job['src']}/{a}", f"{job['dest']}/{b}", "file") for a, b in job.get("pairs", {}).items()]
        try:
            for line in (files or [(job["src"], job["dest"], "folder")])[job.get("recorded", 0):]:
                self.record(*line)
                job["recorded"] = job.get("recorded", 0) + 1
                self._save()
        except OSError as e:                        # the show must not stay half moved for a line in a file
            if job["tries"] + 1 < TRIES:
                raise
            job["warnings"].append(f"the rename record does not have it, so Visionary can't follow: {_said(e)}")

    def _extras(self, job):
        """Plex's scans do not follow local extras: the item is refreshed, with its images locked first."""
        plex, now = self._journal(job)["plex"], job.get("now") or {}
        extras, before = [x for x in plex["extras"] if x["of"] in now], [b for b in plex["items"] if b["rk"] in now]
        if not extras:
            return
        new = self.paths.to_plex(job["dest"])
        rks = list(now.values())
        if job["to"] == "files" and {x["rel"] for x in extras} <= {x["rel"] for x in self.items.extras(rks, new)}:
            return                                  # they lie where they lay, and are still its own
        self.items.lock_images(job["section"], [{**b, "rk": now[b["rk"]]} for b in before])
        for rk in sorted({now[x["of"]] for x in extras} if job["kind"] == "movie" else job["top"]):
            self.items.refresh_item(rk)
        found = {}

        def missing():
            found.clear()
            found.update({(x["rel"], x["title"]): x for x in self.items.extras(rks, new)})
            return [x["title"] for x in extras if (x["rel"], x["title"]) not in found]
        warn = [f"the extra {t} did not come back" for t in self._until(EXTRAS_S, missing)]
        for x in extras:
            y = found.get((x["rel"], x["title"]))
            if y and x["views"] and not y["views"]:
                self.plex.scrobble(y["rk"])
            if y and x["offset"] and not y["offset"]:
                self.plex.progress(y["rk"], x["offset"])
            if x["others"]:
                warn.append(f"plays of the extra {x['title']} by other accounts did not follow it: "
                            + ", ".join(f"{n} {c}" for n, c in sorted(x["others"].items())))
        self._warn(job, warn)

    def _old_scan(self, job):
        """Plex sees that the old folder is gone. Its trash is only let go if nothing but this is in it."""
        if job["to"] != "files":
            self._scan(job, job["src"])
            self._scan(job, os.path.dirname(job["src"]))
        self.sleep(POLL_S[0])                       # a scan can take a moment to show up
        if self._until(SCAN_S, lambda: ["scanning"] if self.items.scanning() else []):
            raise OSError("Plex is still scanning")
        ours = set(job["now"]) | set(job["now"].values())
        others = self.items.trashed(job["section"], self._leaf(job)) - ours - set(self._journal(job)["plex"]["trashed"])
        if others:
            job["keep_hold"] = True
            job["warnings"].append(f"{len(others)} other items went missing from Plex meanwhile, so its automatic trash "
                                   "emptying was left off")

    def _pictures(self, job):
        """Both scans are done, and Plex is quiet: each picture shows what it did, or is put back and locked."""
        self._warn(job, self._put_back(job))

    def _put_back(self, job):
        """Returns the pictures that could not be put back, in words; their copies then stay."""
        now = job.get("now") or {}
        items = [b for b in self._journal(job)["plex"]["items"] if b["rk"] in now]
        if job["to"] == "back":
            items = forgotten(items, now)
        put, left, gone = self.pictures.put_back(job["section"], items, now, self._copies(job))
        left += [f"{title}: it is gone from Plex, so its pictures were not looked at" for title in gone]
        if put:
            self.log(f"library move {job['id']}: {put} pictures Plex had changed were put back and locked")
        if left:
            job["keep_copies"] = True
        return left

    def _sonarr_put(self, job, **change):
        s = self.sonarr.call("GET", f"series/{job['series']['id']}")
        if any(s.get(k) != v for k, v in change.items()):
            self.sonarr.call("PUT", f"series/{s['id']}", {"moveFiles": "false"}, {**s, **change})

    def _sonarr_path(self, job):
        host = self.paths.to_host(job["dest"])
        return self.paths.library.from_host(host) if self.paths.library and host else None

    def _sonarr(self, job):
        series, state = job["series"], {}
        if not series:
            return
        if self.streaming():                        # stream-guard may have paused Sonarr: that is not a no
            raise OSError("Sonarr waits until nobody is watching")

        def rescanned():
            if "command" not in state:
                self._sonarr_put(job, path=self._sonarr_path(job))
                state["command"] = self.sonarr.call("POST", "command", None, {"name": "RescanSeries",
                                                                              "seriesId": series["id"]})["id"]
            status = self.sonarr.call("GET", f"command/{state['command']}").get("status")
            if status in ("failed", "aborted", "cancelled"):
                state.clear()                       # asked again
            return [] if status == "completed" else [f"the rescan is {status}"]
        left = self._until(SONARR_S, rescanned)
        if left and self.streaming():
            raise OSError("Sonarr waits until nobody is watching")
        files = None if left else _files_of(self.sonarr.call("GET", f"series/{series['id']}"))
        if files == series["files"]:
            self._sonarr_put(job, monitored=series["monitored"])
            return
        why = left[0] if left else f"it counts {files} episodes there, not {series['files']}"
        job["warnings"].append(f"Sonarr: {why}; the show was left unmonitored")

    def _finish(self, job):
        if job["to"] == "files":
            back = [n for n in job["pairs"] if os.path.lexists(os.path.join(self._disk(job["src"]), n))]
            if back:
                job["warnings"].append(f"{', '.join(back)} is there again")
        elif os.path.lexists(self._disk(job["src"])):
            job["warnings"].append("a folder of that name is back in the old place")
        self._let_go(job)
        self._end(job, "moved", note="; ".join(job["warnings"]) or None)

    def _let_go(self, job):
        mine = job.get("skipped") or []
        if mine:
            self.store.update(SKIP_KEY, lambda have: [p for p in have or [] if p not in mine])
        if job["to"] in WAYS:                       # no hold was taken, and forget() is told when the copies can go
            return
        if not job.get("keep_hold"):
            self.hold.release()
        if not job.get("keep_copies"):
            shutil.rmtree(self._copies(job), ignore_errors=True)

    # -- undoing ---------------------------------------------------------------------------
    def _rollback(self, job):
        src, dest = self._disk(job["src"]), self._disk(job["dest"])
        if job["to"] == "files":
            left = self._names_back(job)
            stuck = f"{', '.join(left)} kept the new name, because the old one is there again" if left else ""
        else:
            if os.path.isdir(dest) and not os.path.lexists(src):
                os.rename(dest, src)
            stuck = ("it could not be put back, because a folder of that name is in the old place again"
                     if os.path.lexists(dest) else "")
        if stuck:
            job["keep_hold"] = job["keep_copies"] = job["stuck"] = True
            job["why"] += f"; {stuck}"
            job.update(step="unwind", then="failed")
            return
        for relay in dict.fromkeys((job["src"], job["dest"])):
            self._scan(job, relay)
        journal = self._journal(job)
        left = self._until(VERIFY_S, lambda: self._problems(job, journal, self._where(job, back=True), set()))
        if left:
            job["keep_hold"] = job["keep_copies"] = True
            job["why"] += f"; it was renamed back, but Plex does not have it as it was: {left[0]}"
        else:
            job["why"] = "; ".join([job["why"], *self._put_back(job)])
        job.update(step="unwind", then="failed" if left else "rolled_back")

    def _unwind(self, job):
        if job.get("series") and job["series"]["monitored"] and job["to"] != "back":
            self._sonarr_put(job, monitored=True)
        self._let_go(job)
        if job["to"] == "trash":                    # it did not go, so there is no way back to keep them for
            shutil.rmtree(self._copies(job), ignore_errors=True)
        then, why = job.pop("then"), job.pop("why")
        for k in ("skipped", "series", "now", "pairs"):
            job.pop(k, None)
        if then == "queued":
            job.update(state="queued", step="check", note=why)
        else:
            self._end(job, then, why)


def _film(roots, folder):
    """("movie", the folder) when this is a film's own folder, or Refused."""
    got = roots.target(f"{folder}/{NFO_MOVIE}")
    if folder in roots.movies or not got or got != (folder, "movie"):
        raise Refused("only the files in a film's own folder are given other names")
    return "movie", folder


def _said(e):
    return f"not answering: {e}" if isinstance(e, AWAY) else f"{type(e).__name__}: {e}"


def _files_of(series):
    return (series.get("statistics") or {}).get("episodeFileCount")


def exact_files(disk):
    """[{"path" inside the folder, "size", "mtime" in ns}] of every file, but what the NAS or a Mac left there (the remover's
    junk): what the Trash's owner says yes to. Refused when there is something the remover would not delete."""
    out = []
    if os.path.islink(disk) or not os.path.isdir(disk):
        raise Refused("there is no such folder")

    def failed(e):
        raise Refused(f"it can't be read: {e.strerror}")
    for d, dirs, names in os.walk(disk, onerror=failed):
        links = [n for n in dirs if os.path.islink(os.path.join(d, n))]
        dirs[:] = [n for n in dirs if n.lower() != "@eadir"]
        for n in sorted(names + links):
            path = os.path.join(d, n)
            st, inside = os.lstat(path), os.path.relpath(path, disk)
            if stat.S_ISREG(st.st_mode) and (n.startswith("._") or n.lower() == ".ds_store"):
                continue
            if not stat.S_ISREG(st.st_mode):
                raise Refused(f"{inside} is a link or no plain file")
            out.append({"path": inside, "size": st.st_size, "mtime": st.st_mtime_ns})
    if not out:
        raise Refused("there is nothing in it")
    return sorted(out, key=lambda f: f["path"])


def first_change(agreed, now):
    """The first file that is not the same in both of these lists, or "". The folder's .nfo is written to until it leaves."""
    agreed, now = ([f for f in files if f["path"] not in (NFO_MOVIE, NFO_SHOW)] for files in (agreed, now))
    return next(iter(sorted({f["path"] for f in now if f not in agreed} | {f["path"] for f in agreed if f not in now})), "")


def _listing(folder):
    """{path inside the folder: [size, mtime]} of every file, without the NAS's own thumbnail folders."""
    out = {}
    for d, dirs, files in os.walk(folder):
        dirs[:] = [n for n in dirs if n != "@eaDir"]
        for n in files:
            st = os.lstat(os.path.join(d, n))
            out[os.path.relpath(os.path.join(d, n), folder)] = [st.st_size, int(st.st_mtime)]
    return out
