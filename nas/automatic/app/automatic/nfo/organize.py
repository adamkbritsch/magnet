"""The folder organizer: it looks for films that have no "Title (Year)" folder of their own, offers to give them one,
and runs what was approved. The Mac's review sheet talks to it through /v1/organize.

A library is reviewed until someone has answered for it once, or all its films have their folders. Films dropped in
loose later get the same offer, or, with the automatic setting on, go into their folders by themselves: only films Plex
knows, at most one batch, and never a Visionary master or a folder of several films, which are still offered for review.

By hand, inside the container (nothing is moved by the first):

    python3 -m automatic.nfo.organize plan [--root R] [--rename-check]
    python3 -m automatic.nfo.organize undo RUN"""
import json
import os
import re
import sys
import threading
import time
from collections import Counter

from .constants import ORGANIZE_BATCH_MAX
from .organize_locks import NasLock, PipelineLock
from .organize_plan import Plan, Planner, find_libraries
from .organize_run import DECLINED_KEY, ENDED, Runner
from .plexinfo import PatientPlex, PlexDown, PlexLibrary
from .renames import record_rename
from .step1 import describe
from .visionary import Visionary
from .writer import attention_clear, attention_post

ORGANIZE_EVERY_H = 6            # how often a library is looked at for new loose films
TICK_S, AGAIN_S = 60, 600       # ... and again after Plex, or a library, could not be read
RUNS_KEPT = 20                  # how far back a run can be undone from the Mac
LIBRARIES_KEY, AUTO_KEY = "organize.libraries", "organize.auto"
ACTIVE_KEY, LAST_KEY, RUNS_KEY = "organize.run", "organize.last", "organize.runs"
REVIEW, LOOK, IDX = "organize-review", "organize-look", "organize-idx"
STOPPED = ("organize-halted", "organize-plex", "organize-trash")
ID = re.compile(r"[\w-]+")


class Conflict(Exception):
    """Not now, or not any more."""


class Missing(Exception):
    pass


class Organizer:
    def __init__(self, runner, volumes, tv, auto=False):
        """volumes: the NAS's, as relay paths; tv(): the TV library folders; auto: the setting's starting value."""
        self.runner, self.volumes, self.tv, self.env_auto = runner, volumes, tv, auto
        self.store, self.paths, self.planner = runner.store, runner.paths, runner.planner
        self.clock, self.log = runner.clock, runner.log
        self._lock, self._wake = threading.RLock(), threading.Event()
        self._asked, self._retry_at = set(), 0
        self._failed = {}                           # {library: (when to look again, why it could not be)}

    # -- the thread ------------------------------------------------------------------------
    def run(self):
        while True:
            try:
                wait = self.tick()
            except Exception as e:                  # the thread must outlive any one bad answer
                self.log(f"organizer: {type(e).__name__}: {e}")
                wait = TICK_S
            self._wake.wait(wait)
            self._wake.clear()

    def tick(self):
        """One batch of the run that is on, or a look for libraries that are due. Returns when to come back."""
        if not self.runner.serve():
            return TICK_S                           # someone undoes a run by hand
        run = self.active()
        if run:
            before = (run.batches_done, run.slices)
            self.runner.step(run.id)
            self.active()
            return 0 if (run.batches_done, run.slices) != before else TICK_S
        self.runner.queued_over()
        if not self.runner.streaming() and self.clock() >= self._retry_at:
            try:
                self.runner.settle()
                self._look()
            except PlexDown as e:
                self.log(f"organizer: {e}")
                self._retry_at = self.clock() + AGAIN_S
        return TICK_S

    def active(self):
        """The run or Undo that has not ended, or None."""
        with self._lock:
            rid = self.store.get(ACTIVE_KEY)
            run = self.runner.load(rid) if rid else None
            if run and run.state not in ENDED:
                return run
            if rid:
                self.store.put(LAST_KEY, rid)
                self.store.put(ACTIVE_KEY, None)
            return None

    def busy(self, paths):
        """Why the batch that is on has a hand in one of these folders, or "" (the library move asks)."""
        run = self.active()
        return self.runner.has_in_hand(run, paths) if run else ""

    # -- looking ---------------------------------------------------------------------------
    def libraries(self):
        return find_libraries(self.volumes, self.planner.plex.movie_locations(), self.tv(),
                              exists=lambda p: os.path.isdir(self.paths.to_disk(p) or ""))

    def _look(self):
        for root in self.libraries():
            lib = self._library(root)
            due = lib["at"] + ORGANIZE_EVERY_H * 3600 if lib else 0
            if root not in self._asked and self.clock() < self._failed.get(root, (due, ""))[0]:
                continue
            try:
                if self._scan(root, lib):
                    self._asked.discard(root)
                self._failed.pop(root, None)
            except PlexDown:
                raise
            except Exception as e:                  # it holds up no other library
                self.log(f"organizer: {root}: {type(e).__name__}: {e}")
                self._asked.discard(root)
                self._failed[root] = self.clock() + AGAIN_S, f"{root} ({getattr(e, 'strerror', None) or e})"
            self._say(LOOK, "A Movies library could not be looked at", "; ".join(w for _, w in self._failed.values()))
            if self.active():
                return                              # a run has begun: the other libraries after it

    def _library(self, root):
        return (self.store.get(LIBRARIES_KEY) or {}).get(root)

    def _scan(self, root, lib):
        """False when what it saw is out of date already."""
        if self.planner.visionary:
            self.planner.visionary.refresh()
        plan = self._undeclined(self.planner.scan(root))
        reviewed = bool(lib and lib["reviewed"])
        mine = self._by_itself(plan) if reviewed and self.auto() else set()
        with self._lock:
            if self.active():
                return False                        # approved since: its films are not where this scan saw them
            if mine:
                self._start(plan.only(lambda e: e.id in mine, "auto"), auto=True)
                plan = plan.only(lambda e: e.id not in mine, "review")
            self._offer(root, plan, lib, reviewed)
        return True

    def _start(self, plan, exclude=frozenset(), auto=False):
        run = self.runner.start(plan, exclude, auto)
        self.store.put(ACTIVE_KEY, run.id)
        self.store.update(RUNS_KEY, lambda have: [run.id, *(have or [])][:RUNS_KEPT])
        return run

    def _undeclined(self, plan):
        """The plan without the films someone said no to, or put back, as long as they have not changed. An answer is
        kept when its film isn't seen: the drive may only be away."""
        said = self.store.get(DECLINED_KEY) or {}
        no = {e.id for e in plan.entries if e.videos and all(said.get(m.src) == [m.size, m.mtime] for m in e.videos)}
        return Plan(plan.id, plan.root, plan.built_at, plan.visionary, tuple(e for e in plan.entries if e.id not in no),
                    plan.left)

    def _by_itself(self, plan):
        """The films an automatic run takes: none when there are too many, when one is only known by its file's name,
        or while an earlier run waits for someone's look."""
        mine = [e for e in plan.moves if e.kind == "loose" and not e.master]
        if (len(mine) > ORGANIZE_BATCH_MAX or any(e.named_from != "plex" for e in mine) or self.runner.unsettled()
                or any(k in (self.store.get("attention.posted") or {}) for k in STOPPED)):
            return set()
        return {e.id for e in mine}

    def _offer(self, root, plan, lib, reviewed):
        old = lib["plan"] if lib else None
        if plan.moves and old and self._same(old, plan):
            plan_id = old                           # the sheet may be open on it
        else:
            plan_id = plan.id if plan.moves else None
            if plan_id:
                self.runner.write(f"plan-{plan_id}.json", plan.to_json())
            self._forget(old if old != plan_id else None)
        idx = [e.detail for e in plan.entries if e.reason == "two-track-idx"]
        # Nobody has to be asked about a library whose films all have their folders.
        organized = not plan.entries and plan.left["film_folders"] > 0
        self._set(root, state="offered" if plan.moves else "organized", plan=plan_id, moves=len(plan.moves),
                  held=len(plan.entries) - len(plan.moves), reviewed=reviewed or organized, at=self.clock(),
                  idx=f"{_films(len(idx))} in {root}: {idx[0]}" if idx else "")

    def _same(self, plan_id, plan):
        try:
            return self._plan(plan_id).entries == plan.entries
        except Missing:
            return False

    def _forget(self, plan_id):
        if plan_id:
            try:
                os.remove(self.runner.path(f"plan-{plan_id}.json"))
            except FileNotFoundError:
                pass

    def _set(self, root, **what):
        self.store.update(LIBRARIES_KEY, lambda have: {**(have or {}), root: {**(have or {}).get(root, {}), **what}})
        libs = sorted(self.store.get(LIBRARIES_KEY).items())
        offered = ", ".join(f"{_films(lib['moves'])} in {r}" for r, lib in libs if lib["state"] == "offered")
        self._say(REVIEW, "Films to put in their own folders",
                  offered and offered + ". Nothing moves until you approve the plan in Files.")
        self._say(IDX, "Films wait because of a subtitle file", "; ".join(lib["idx"] for _, lib in libs if lib.get("idx")))

    def _say(self, key, title, detail):
        """An attention item, as long as there is something to say."""
        posted = (self.store.get("attention.posted") or {}).get(key)
        if detail and (not posted or posted["detail"] != detail):
            attention_post(self.store, key, title, detail, self.clock)
        elif posted and not detail:
            attention_clear(self.store, key)

    # -- the routes ------------------------------------------------------------------------
    def answer(self, method, path, q, body):
        """(status, answer) for a /v1/organize route."""
        routes = {("GET", ""): lambda: self.overview(), ("GET", "/plan"): lambda: self.plan(q.get("id")),
                  ("GET", "/run"): lambda: self._seen(self._run(q.get("id"))), ("POST", "/scan"): lambda: self.scan(body),
                  ("POST", "/approve"): lambda: self.approve(body), ("POST", "/undo"): lambda: self.undo(body),
                  ("POST", "/keep"): lambda: self.keep(body),
                  ("POST", "/stop"): lambda: self.stop(body), ("GET", "/settings"): lambda: self.settings(),
                  ("PUT", "/settings"): lambda: self.set_settings(body)}
        route = routes.get((method, path[len("/v1/organize"):]))
        try:
            return (200, route()) if route else (404, {"error": "no such endpoint"})
        except Missing as e:
            return 404, {"error": str(e)}
        except Conflict as e:
            return 409, {"error": str(e)}

    def overview(self):
        run, last = self.active(), self.store.get(LAST_KEY)
        last = self.runner.load(last) if last else None
        ended = [r for r in map(self.runner.load, self.store.get(RUNS_KEY) or []) if r and r is not run]
        return {"auto": self.auto(), "run": self._seen(run) if run else None, "last": self._seen(last) if last else None,
                "runs": [r for r in map(self._seen, ended) if r["can_undo"] or r["unsettled"]],
                "libraries": [{"root": root, **{k: lib[k] for k in ("state", "plan", "moves", "held")}}
                              for root, lib in sorted((self.store.get(LIBRARIES_KEY) or {}).items())]}

    def _seen(self, run):
        """A run as the Mac sees it."""
        return {**run.view(), "can_undo": self.runner.can_undo(run), "unsettled": run.id in self.runner.unsettled()}

    def _plan(self, plan_id):
        if not ID.fullmatch(str(plan_id or "")):
            raise Missing("no such plan")
        try:
            return Plan.from_json(self.runner.read(f"plan-{plan_id}.json"))
        except FileNotFoundError:
            raise Missing("no such plan") from None

    def plan(self, plan_id):
        return self._plan(plan_id).to_json()

    def _run(self, run_id):
        run = self.runner.load(run_id) if ID.fullmatch(str(run_id or "")) else None
        if run is None:
            raise Missing("no such run")
        return run

    def scan(self, body):
        known = {*(self.store.get(LIBRARIES_KEY) or {}), *self._failed}
        root = body.get("root")
        if root is not None and root not in known:
            raise Missing("no such library")
        self._asked |= {root} if root else known
        self._wake.set()
        return {"queued": True}

    def approve(self, body):
        plan_id, exclude = body.get("plan"), body.get("exclude") or []
        if not isinstance(plan_id, str) or not isinstance(exclude, list):
            raise ValueError('"plan" is a plan\'s id, and "exclude" a list of its entries\' ids')
        with self._lock:
            root = next((r for r, lib in (self.store.get(LIBRARIES_KEY) or {}).items() if lib["plan"] == plan_id), None)
            if root is None:
                if ID.fullmatch(plan_id) and re.match(r"\d+-", plan_id):
                    raise Conflict("there is a newer plan for that library")
                raise Missing("no such plan")
            if self.active():
                raise Conflict("another run is still running")
            plan = self._plan(plan_id)
            no = [e for e in plan.moves if e.id in exclude]
            if len(no) < len(plan.moves):
                if self.runner.unsettled():
                    raise Conflict("Plex lost something in an earlier run: undo that run, or keep it as it is, first")
                if not os.path.isdir(self.paths.to_disk(root) or ""):
                    raise Conflict(f"{root} is not there now")
            self.store.update(DECLINED_KEY, lambda have: {
                **(have or {}), **{m.src: [m.size, m.mtime] for e in no for m in e.videos}})
            run = None
            if len(no) < len(plan.moves):
                run = self._start(plan, frozenset(exclude))
            self._set(root, state="organized", plan=None, moves=0, reviewed=True)
            self._forget(plan_id)
        self._wake.set()
        return {"run": run.id} if run else {"run": None, "declined": len(no)}

    def undo(self, body):
        with self._lock:
            run = self._run(body.get("run"))
            other = self.active()
            if other:
                raise Conflict("another run is still running" if other is not run else "that run is still running")
            self.store.put(ACTIVE_KEY, run.id)      # first: a restart in between finds a run that has ended
            try:
                if run.state != "undoing":
                    self.runner.undo(run.id)
            except ValueError as e:
                self.store.put(ACTIVE_KEY, None)
                raise Conflict(str(e)) from None
        self._wake.set()
        return {"undo": run.id}

    def keep(self, body):
        """A run after which Plex did not have everything stays as it is."""
        with self._lock:
            run = self._run(body.get("run"))
            if self.active() is run:
                raise Conflict("that run is still running")
            try:
                self.runner.keep(run.id)
            except ValueError as e:
                raise Conflict(str(e)) from None
        self._wake.set()
        return {"kept": run.id}

    def stop(self, body):
        run = self.runner.stop(self._run(body.get("run")).id)
        self._wake.set()
        return self._seen(run)

    def auto(self):
        said = self.store.get(AUTO_KEY)
        return self.env_auto if said is None else bool(said)

    def settings(self):
        return {"auto": self.auto()}

    def set_settings(self, body):
        if not isinstance(body.get("auto"), bool):
            raise ValueError('"auto" is true or false')
        self.store.put(AUTO_KEY, body["auto"])
        return self.settings()


def _films(n):
    return f"{n} film{'' if n == 1 else 's'}"


# ---- putting it together ---------------------------------------------------------------------
def from_parts(store, paths, roots, plex, hooks, streaming, copying, log):
    """The organizer over these, set up from the environment. plex: a client of its own."""
    env = lambda name: os.environ.get(name, "").strip()
    data, shared = env("DATA_DIR") or "/data", env("RENAMES_COPY")
    patient = PatientPlex(plex)
    visionary = Visionary(store, env("VISIONARY_URL"), env("VISIONARY_KEY"), follows=bool(shared), log=log)
    runner = Runner(store, paths, patient, hooks, Planner(paths, PlexLibrary(patient, paths), visionary),
                    streaming=streaming, copying=copying, log=log,
                    record=lambda old, new: record_rename(data, old, new, "organizer", "file", copy=shared),
                    data_dir=os.path.join(data, "organize"), created_log=os.path.join(data, "nfo-created.jsonl"),
                    holds_dir=env("AUTOEMPTY_HOLDS_DIR") or os.path.join(data, "autoempty-holds"),
                    nas_lock=NasLock(env("NAS_LOCK_STATE")), pipeline_lock=PipelineLock(env("ORGANIZE_LOCK")))
    return Organizer(runner, sorted(paths.relay_map), lambda: roots().tv,
                     auto=env("ORGANIZE_AUTO").lower() in ("1", "true", "yes"))


def _from_env():
    """The same, for the command line: beside the service, which goes on working."""
    from ..__main__ import plex_access
    from ..plays import plex_sessions
    from ..seasons import LibraryMap, Plex
    from ..sorter import MOVIES, TV
    from ..store import Store
    from .paths import Paths, Roots
    from .watch import NfoHooks
    pairs = lambda spec: dict(p.split("=", 1) for p in (spec or "").split("|") if "=" in p)
    library = LibraryMap(os.environ.get("LIBRARY_MAP", ""))
    paths = Paths(pairs(os.environ.get("RELAY_MAP")), pairs(os.environ.get("PLEX_MAP")),
                  library if library.roots else None, on_disk_at_relay=True)
    store = Store(os.path.join(os.environ.get("DATA_DIR") or "/data", "automatic.db"))

    def roots():
        cats = store.get("sorter.categories") or []
        return Roots([f for c in cats if c["kind"] == MOVIES for f in c["folders"]],
                     [f for c in cats if c["kind"] == TV for f in c["folders"]])
    px = plex_access()
    if not px:
        raise SystemExit("no Plex: PLEX_URL and PLEX_PREFS are needed")
    log = lambda m: print(m, file=sys.stderr)
    sessions = plex_sessions(*px)
    os.umask(0o002)
    return from_parts(store, paths, roots, Plex(*px), NfoHooks(store, roots, paths, log),
                      lambda: bool((sessions().get("MediaContainer") or {}).get("size")), lambda paths: "", log)


def _dry_run(organizer, root, rename_check):
    """Counts over the real library. Each plan is kept beside the runs; nothing else is written."""
    planner, runner = organizer.planner, organizer.runner
    out = {"libraries": 0, "films_to_move": 0, "files_to_move": 0, "held": Counter(),
           "left": {"film_folders": 0, "collection_folders": 0}, "masters": 0}
    risk = 0
    if planner.visionary:
        planner.visionary.refresh()
    for r in [root] if root else organizer.libraries():
        while runner.streaming():
            runner.sleep(TICK_S)
        plan = planner.scan(r)
        runner.write(f"dry-{plan.id}.json", plan.to_json())
        counts = plan.to_json()["counts"]
        out["libraries"] += 1
        for k in ("films_to_move", "files_to_move"):
            out[k] += counts[k]
        for k in out["left"]:
            out["left"][k] += plan.left[k]
        out["held"].update(e.reason for e in plan.entries if e.action == "hold")
        out["masters"] += sum(e.master for e in plan.moves)
        out["visionary_answered"] = plan.visionary["answered"]
        if rename_check:
            risk += sum(_name_would_change(planner.plex, e, m) for e in plan.moves for m in e.videos)
    return {**out, **({"rename_risk": risk} if rename_check else {})}


def _name_would_change(plex, entry, move):
    """Whether the new folder's name would change the name the renamer gives this file."""
    streams = plex.find(move.src, "movie")
    if not streams:
        return False
    name, old, new = (os.path.basename(p) for p in (move.src, os.path.dirname(move.src), entry.folder))
    return describe(name, old, streams, "movie").planned_name != describe(name, new, streams, "movie").planned_name


def main(argv):
    if argv[:1] == ["plan"]:
        root = argv[argv.index("--root") + 1].rstrip("/") if "--root" in argv else None
        print(json.dumps(_dry_run(_from_env(), root, "--rename-check" in argv)))
        return 0
    if argv[:1] == ["undo"] and len(argv) == 2:
        organizer = _from_env()
        try:
            run = organizer.runner.undo_offline(argv[1])
        except ValueError as e:
            print(f"not undone: {e}", file=sys.stderr)
            return 1
        print(json.dumps(run.undo))
        return 1 if run.undo["left"] or run.undo["folders_left"] else 0
    print("usage: python3 -m automatic.nfo.organize plan [--root R] [--rename-check] | undo RUN", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
