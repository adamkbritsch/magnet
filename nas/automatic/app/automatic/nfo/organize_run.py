"""The organizer's run: an approved plan's films, moved in batches of at most 50, each checked in Plex before the next.

Nothing moves while someone watches, while Plex scans, while a copy is on its way to one of the films, or while
another tool holds one of the locks. Every file is renamed on its own drive, never copied and never over another, and
only after a line that says how to undo it is on the disk. After a batch every item Plex had must be there under its
own key with its labels, watch state, subtitles and pictures; a picture Plex swapped by itself is chosen again. The
first real loss stops the run, and Undo puts its films back. Until the loss is undone, or someone says it may stay,
Plex's trash is not emptied and no other run starts.

Everything a run knows is on disk before the next thing happens, so a restart carries on: a film cut off halfway is
put back, and what had moved is checked."""
import contextlib
import http.client
import json
import os
import shutil
import threading
import time
import urllib.error
from dataclasses import asdict, dataclass, field, fields, replace

from ..pictures import Pictures
from ..plex_items import SUBTITLES, AutoEmptyHold, PlexItems, compare_moved
from ..sorter import RelayError
from .classify import is_film_video
from .constants import NFO_MOVIE, ORGANIZE_BATCH_MAX, ORGANIZE_CHECK_POLL_S, ORGANIZE_CHECK_WAIT_S, VIDEO_EXTS
from .organize_locks import PipelineLock
from .organize_plan import Entry, Move, Plan
from .paths import overlap
from .plexinfo import PlexDown
from .writer import SKIP_KEY, attention_clear, attention_post

HOLDER = "automatic-organizer"
HOLD_MIN, RENEW_S = 30, 600             # the NAS lock ends by itself unless it is renewed
QUEUED_S = 600                          # how long the pipeline's lock is left free for a run that queued behind it
QUEUED = "organize-pipeline-pending"
SCAN_SHOWS_S = 5                        # a scan can take a moment to show up
DECLINED_KEY = "organize.declined"      # {video: [size, time]}: not offered again until it changes
# {run after which Plex did not have everything: "open", or "answered" until Plex empties its trash again}
UNSETTLED_KEY = "organize.unsettled"
TRIES = 3                               # a step that keeps failing in a way nobody foresaw stops the run
RUN_STATES = ("queued", "waiting", "moving", "checking", "done", "halted", "undoing", "undone")
ENDED = ("done", "halted", "undone")
PLEX_AWAY = "Waiting for Plex, which is not answering"
VIDEO_GONE = "its video is no longer there"


@dataclass
class Run:
    id: str
    plan: str
    root: str
    auto: bool
    state: str = "queued"
    note: str | None = None             # what it waits for
    total: int = 0                      # films
    films_moved: int = 0
    batches: int = 0
    batches_done: int = 0
    held: list = field(default_factory=list)        # films left where they are: {entry, title, reason, detail}
    halt: dict | None = None                        # {film, reason, detail}
    undo: dict | None = None                        # {put_back, left, folders_removed, folders_left}
    started_at: float = 0
    finished_at: float | None = None
    stopping: bool = False                          # no further batch
    # what a restart needs
    todo: list = field(default_factory=list)        # the entries still to move
    batch: dict | None = None                       # the batch, or the slice of an Undo, that is not finished
    lost: str | None = None                         # the batch after which Plex did not have everything
    slices: int = 0                                 # of an Undo, finished
    tags: int = 0                                   # of an Undo, begun: each has files of its own
    keep_hold: bool = False
    tries: int = 0
    plex_away: float | None = None                  # since when, after a restart in the middle of a batch

    def view(self):
        """What the Mac sees."""
        names = [f.name for f in fields(self)]
        return {k: v for k, v in asdict(self).items() if names.index(k) < names.index("todo")}

    def to_json(self):
        return asdict(self)

    @classmethod
    def from_json(cls, d):
        return cls(**{f.name: d[f.name] for f in fields(cls) if f.name in d})


class Loss(Exception):
    """Plex no longer has something it had."""

    def __init__(self, reason, film, detail):
        super().__init__(detail)
        self.reason, self.film, self.detail = reason, film, detail


class MoveFailed(Exception):
    pass


class Runner:
    def __init__(self, store, paths, plex, hooks, planner, *, streaming, copying, record, data_dir, holds_dir,
                 created_log="", nas_lock, pipeline_lock, log=print, clock=time.time, sleep=time.sleep,
                 rename=os.rename, mkdir=os.mkdir):
        self.store, self.paths, self.plex, self.hooks, self.planner = store, paths, plex, hooks, planner
        self.streaming, self.copying, self.record = streaming, copying, record
        self.data_dir, self.created_log = data_dir, created_log
        self.nas_lock, self.pipeline_lock, self.log = nas_lock, pipeline_lock, log
        self.clock, self.sleep, self.rename, self.mkdir = clock, sleep, rename, mkdir
        self.items = PlexItems(plex)
        self.pictures = Pictures(self.items, sleep)
        self.hold = AutoEmptyHold(plex, holds_dir, HOLDER, clock)
        self._lock, self._runs, self._renewed = threading.RLock(), {}, 0
        self._left_free = {}                    # {queued run's flag: since when the pipeline's lock was left free for it}
        os.makedirs(data_dir, exist_ok=True)
        # Between the service and an Undo by hand. Both end with their process.
        self.serving = PipelineLock(self.path("serving.lock"))      # the service is there
        self.working = PipelineLock(self.path("working.lock"))      # one of them moves films

    def serve(self):
        """True when this process is the one that carries the runs on."""
        if not self.serving.held:
            if not self.serving.try_take():
                return False
            with self._lock:
                self._runs.clear()                      # an Undo by hand may have changed them
        return True

    # -- runs on disk ----------------------------------------------------------------------
    def path(self, name):
        return os.path.join(self.data_dir, name)

    def write(self, name, doc):
        path = self.path(name)
        with open(path + ".tmp", "w") as f:
            json.dump(doc, f)
            f.flush()
            os.fsync(f.fileno())
        os.replace(path + ".tmp", path)

    def read(self, name):
        with open(self.path(name)) as f:
            return json.load(f)

    def _save(self, run):
        with self._lock:
            self.write(f"{run.id}.json", run.to_json())

    def load(self, run_id):
        """The run, or None."""
        with self._lock:
            if run_id not in self._runs:
                try:
                    self._runs[run_id] = Run.from_json(self.read(f"{run_id}.json"))
                except FileNotFoundError:
                    return None
            return self._runs[run_id]

    def start(self, plan, exclude=frozenset(), auto=False):
        chosen = plan.only(lambda e: e.action == "move" and e.id not in exclude, "run")
        with self._lock:
            rid = base = time.strftime("%Y%m%d-%H%M%S", time.gmtime(self.clock()))
            n = 1
            while os.path.exists(self.path(f"{rid}.json")):
                n += 1
                rid = f"{base}-{n}"
            run = Run(rid, plan.id, plan.root, auto, total=len(chosen.entries), started_at=self.clock(),
                      todo=[e.id for e in chosen.entries], batches=_batches(len(chosen.entries)))
            self.write(f"{rid}.plan.json", chosen.to_json())
            self._runs[rid] = run
            self._save(run)
        for key in ("organize-halted", "organize-plex", "organize-undo-left"):      # about a run before this one
            attention_clear(self.store, key)
        return run

    def stop(self, run_id):
        """No further batch, or slice of an Undo. The one that is moving is finished and checked."""
        run = self.load(run_id)
        with self._lock:
            if run.state not in ENDED:
                run.stopping = True
                self._save(run)
        return run

    # -- one step --------------------------------------------------------------------------
    def step(self, run_id):
        """One batch through every gate, or one look at what it waits for."""
        run = self.load(run_id)
        if run.state in ENDED or not self.working.try_take():
            return run
        cut_off = run.batch is not None
        try:
            if run.undo is None:
                self._batch(run)
            else:
                self._undo_slice(run)
        except (PlexDown, urllib.error.HTTPError) as e:
            if not (cut_off and self._await_plex(run)):
                self._halt(run, "plex", "", str(e), keep_hold=self._begun(run))
        except Exception as e:
            run.tries += 1
            self._save(run)
            if run.tries < TRIES:
                raise
            self._halt(run, "error", "", f"{type(e).__name__}: {e}", keep_hold=self._begun(run))
        finally:
            self.working.release()
        return run

    def _await_plex(self, run):
        """After a restart Plex can be the last to be there. The batch that was cut off waits for it, for as long as a
        check would. False when that is over."""
        run.plex_away = run.plex_away or self.clock()
        if self.clock() - run.plex_away >= ORGANIZE_CHECK_WAIT_S:
            return False
        self._unlock()
        run.state, run.note = "waiting" if run.undo is None else "undoing", PLEX_AWAY
        self._save(run)
        return True

    def _batch(self, run):
        if run.batch is None:
            if run.stopping:
                return self._halt(run, "stopped")
            if not run.todo:
                return self._end(run, "done")
            if any(k.startswith(("poster-guard", "poster-missing")) for k in self.store.get("attention.posted") or {}):
                return self._halt(run, "poster-guard", "", "pictures changed in Plex; look at that first")
        why = self._waits_for(run)
        if why:
            run.state, run.note = "waiting", why
            return self._save(run)
        run.note = None
        failed = None
        try:
            films = self._resume(run) if run.batch else None
            if films is None:
                why = self._claim(run)
                if why:
                    self._unlock()
                    run.state, run.note = "waiting", why
                    return self._save(run)
                films, failed = self._move_batch(run)
            run.state, run.films_moved = "checking", run.batch["base"] + len(films)
            self._save(run)
            changed = self._check(run, films)
        except Loss as e:
            return self._halt(run, e.reason, e.film, e.detail, keep_hold=True)
        for film in films:
            for m in film.videos:
                self.hooks.moved(m.src, m.dst, False)
        self._close(run)
        run.batches_done += 1
        run.batches, run.tries = run.batches_done + _batches(len(run.todo)), 0
        if failed:
            return self._halt(run, "move failed", *failed)
        if changed:
            return self._halt(run, "picture", "", changed)
        if not run.todo:
            return self._end(run, "done")
        run.state, run.note = "waiting", "Waiting for Plex to finish streaming" if self.streaming() else None
        self._save(run)

    # -- the gates -------------------------------------------------------------------------
    def _waits_for(self, run):
        """What it has to wait for, or "" with both locks taken."""
        if self.streaming():
            return "Waiting for Plex to finish streaming"
        if not os.path.isdir(self._disk(run.root)):
            return f"Waiting for {run.root}, which is not there"
        if run.batch is None:
            why = self._on_its_way(run, run.todo[:ORGANIZE_BATCH_MAX])
            if why:
                return why
            try:
                if self.items.scanning():
                    return "Waiting while Plex is scanning"
            except PlexDown:
                return PLEX_AWAY                        # nothing has moved: it can wait
        what = f"batch {run.batches_done + 1}" if run.undo is None else f"undo {run.slices + 1}"
        try:
            if not self.nas_lock.try_take(f"{what} of run {run.id}", HOLD_MIN):
                return f"Waiting for the NAS lock ({self.nas_lock.holder()})"
        except OSError as e:
            return f"Waiting for the NAS lock, which can't be used: {e}"
        self._renewed = self.clock()
        try:
            if self.pipeline_lock.try_take():
                why = self._queued() if run.batch is None else ""
                if not why:
                    return ""
            else:
                self._left_free = {}
                why = "Waiting for the library's maintenance to finish"
        except OSError as e:
            why = f"Waiting for the library's maintenance lock, which can't be used: {e}"
        self.pipeline_lock.release()
        self.nas_lock.release()
        return why

    def _queued(self):
        """What to wait for when a run of the pipeline queued behind its lock, or "". The pipeline looks once a minute
        whether the lock is free, and batches follow each other at once, so the lock is left alone for a while. When
        nobody took it, the organizer goes on, and a notice says so."""
        now = self.clock()
        self._left_free = {flag: self._left_free.get(flag, now) for flag in self.pipeline_lock.pending()}
        if not self._left_free:
            self.queued_over()
        elif now - max(self._left_free.values()) < QUEUED_S:
            return "Waiting for library maintenance that queued up to have its turn"
        else:
            libraries = " and ".join(flag.rpartition(".")[2].replace("_", " ") for flag in self._left_free)
            attention_post(self.store, QUEUED, "Library maintenance is still waiting",
                           f"It did not start by itself for {libraries}. Start it by hand in OliveTin.", self.clock)
        return ""

    def queued_over(self):
        """The notice goes once nothing waits any more."""
        if QUEUED in (self.store.get("attention.posted") or {}) and not self.pipeline_lock.pending():
            attention_clear(self.store, QUEUED)

    def _on_its_way(self, run, ids):
        """What to wait for when a copy, or a move of Magnet's own, has a hand in one of these films, or ""."""
        plan = self._entries(run)
        try:
            why = self.copying([p for i in ids for p in (*(m.src for m in plan[i].files), plan[i].folder)])
        except (OSError, ValueError, http.client.HTTPException, RelayError) as e:
            why = f"what is being copied is not known: {e}"
        return f"Waiting: {why}" if why else ""

    def _claim(self, run):
        """Makes the next batch this run's, which has_in_hand tells the library move and the .nfo writer, and then asks
        once more what has a hand in its films: of two that start at once, one sees the other. Returns what to wait
        for, or ""."""
        self._open(run)
        why = self._on_its_way(run, run.batch["ids"])
        if why:
            run.batch, run.todo = None, run.batch["ids"] + run.todo
            self._save(run)
        return why

    def _open(self, run):
        ids, run.todo = run.todo[:ORGANIZE_BATCH_MAX], run.todo[ORGANIZE_BATCH_MAX:]
        if run.undo is None:
            batch = {"tag": f"b{run.batches_done + 1}"}
        else:
            run.tags += 1
            batch = {"tag": f"u{run.tags}", "put_back": run.undo["put_back"]}
        run.batch = {**batch, "ids": ids, "base": run.films_moved, "skipped": []}
        self._save(run)

    def has_in_hand(self, run, paths):
        """Why the batch that is moving touches one of these, or ""."""
        batch = run.batch
        if not batch:
            return ""
        plan = self._entries(run)
        theirs = [p for i in batch["ids"] for p in (plan[i].folder, *(m.src for m in plan[i].files))]
        return "its films are being put in folders" if overlap(theirs, paths) else ""

    def _still_ours(self):
        """Renews the NAS lock when it is due. False once it is lost."""
        if self.clock() - self._renewed < RENEW_S:
            return True
        try:
            if not self.nas_lock.renew(HOLD_MIN):
                return False
        except OSError:
            return False
        self._renewed = self.clock()
        return True

    # -- moving ----------------------------------------------------------------------------
    def _disk(self, relay):
        return self.paths.to_disk(relay) or ""

    def _entries(self, run):
        return {e.id: e for e in Plan.from_json(self.read(f"{run.id}.plan.json")).entries}

    def _hold_back(self, run, film, reason, detail):
        run.held = [h for h in run.held if h["entry"] != film.id]
        run.held.append({"entry": film.id, "title": film.title, "reason": reason, "detail": detail})

    def _move_batch(self, run):
        """Moves the next films. Returns (those that moved, (film, detail) of one that could not or None)."""
        plan, ids, run.state = self._entries(run), run.batch["ids"], "moving"
        self._save(run)
        if self.planner.visionary:
            self.planner.visionary.refresh()
        section = self.planner.plex.section_for(self.paths.to_plex(run.root))
        if section:
            self.planner.plex.films(section, fresh=True)
        films = []
        for i in ids:
            film = self.planner.recheck(plan[i])
            if film.action == "hold":
                self._hold_back(run, film, film.reason, film.detail)
            else:
                films.append(film)
        if films:
            self._prepare(run, section, films)
        moved = []
        for n, film in enumerate(films):
            if self.streaming() or not self._still_ours():
                run.todo = [f.id for f in films[n:]] + run.todo
                break
            try:
                held = self._move(run, film)
            except MoveFailed as e:
                run.todo = [f.id for f in films[n + 1:]] + run.todo
                self._hold_back(run, film, "changed", str(e))
                return moved, (film.title, str(e))
            if held:
                self._hold_back(run, film, *held)
            else:
                moved.append(film)
        return moved, None

    def _prepare(self, run, section, films):
        """Before anything moves: what Plex has of these films is on disk, its trash is not emptied, and the .nfo
        writer leaves their folders alone."""
        items, ours, trashed = [], set(), []
        if section:
            homes = tuple(self.paths.to_plex(f.folder) + "/" for f in films if f.join)
            owners = self.items.walk(section, "movie")
            of = lambda fs: {rk for f in fs for m in f.files for rk, _ in owners.get(self.paths.to_plex(m.src), ())}
            ours = of(films) | {rk for file, rks in owners.items() if file.startswith(homes) for rk, _ in rks}
            before_loss, lost = self._before_the_loss(run, films)
            rks = sorted(ours - of(lost) - {b["rk"] for b in before_loss})
            items = self.items.items(rks)
            if len(items) != len(rks):
                raise PlexDown(f"Plex gave the details of {len(items)} of {len(rks)} films")
            items += before_loss
            ours |= {b["rk"] for b in before_loss}
            trashed = sorted(self.items.trashed(section, "movie"))
            self._copy_pictures(run, items, before_loss)
        self.write(self._before_name(run), {"at": self.clock(), "section": section, "films": [asdict(f) for f in films],
                                             "items": items, "ours": sorted(ours), "trashed": trashed})
        have = self.store.get(SKIP_KEY) or []
        run.batch["skipped"] = [f for f in dict.fromkeys(f.folder for f in films) if f not in have]
        self._save(run)
        self._keep_off(run)
        self._keep_trash(run, section)

    def _before_the_loss(self, run, films):
        """(the items Plex had before the batch that lost something, the films of it that go back now): their Undo
        is measured against what was there then, not against the loss."""
        if run.undo is None or not run.lost:
            return [], []
        before = self.read(f"{run.id}-{run.lost}-before.json")
        ids = {f["id"] for f in before["films"]}
        lost = [f for f in films if f.id in ids]
        places = {self.paths.to_plex(m.dst) for f in lost for m in f.files}
        return [b for b in before["items"] if any(p["file"] in places for p in b["parts"])], lost

    def _copies(self, run, tag):
        """Where the copies of a batch's pictures are, until all are right."""
        return self.path(f"{run.id}-{tag}-pictures")

    def _copy_pictures(self, run, items, before_loss):
        """A copy of every picture of the batch, those of the items that lost something as they were before that."""
        copies, then = self._copies(run, run.batch["tag"]), {b["rk"] for b in before_loss}
        self.pictures.save([i for i in items if i["rk"] not in then], copies)
        if then:
            theirs = self._copies(run, run.lost)
            for name in os.listdir(theirs) if os.path.isdir(theirs) else ():
                if name.split("-")[0] in then:
                    shutil.copyfile(os.path.join(theirs, name), os.path.join(copies, name))

    def _forget_loss(self, run):
        if run.lost:
            shutil.rmtree(self._copies(run, run.lost), ignore_errors=True)
        run.lost = None

    def _keep_off(self, run):
        """The .nfo writer leaves the batch's folders alone."""
        mine = run.batch["skipped"]
        self.store.update(SKIP_KEY, lambda have: (have or []) + [p for p in mine if p not in (have or [])])

    def _keep_trash(self, run, section):
        """Plex does not empty its trash."""
        if section:
            try:
                self.hold.take(f"organizer run {run.id}")
            except PlexDown:
                raise
            except OSError as e:
                raise PlexDown(str(e)) from e

    @staticmethod
    def _before_name(run):
        return f"{run.id}-{run.batch['tag']}-before.json"

    def _line(self, run, **what):
        """A line of the rollback file, on the disk when this returns."""
        path = self.path(f"{run.id}.rollback.jsonl")
        new = not os.path.exists(path)
        with open(path, "ab+") as f:
            if f.tell():
                f.seek(-1, os.SEEK_END)
                if f.read() != b"\n":                   # a full disk cut the last one short: what it was for never happened
                    f.seek(0)
                    f.truncate(f.read().rfind(b"\n") + 1)
            f.write(json.dumps({**what, "batch": run.batch["tag"], "at": int(self.clock())}).encode() + b"\n")
            f.flush()
            os.fsync(f.fileno())
        if new:
            fd = os.open(self.data_dir, os.O_RDONLY)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)

    def _move(self, run, film):
        """Moves one film's files into its folder. Returns None, or (reason, detail) when it was left, or put back,
        where it was. Raises MoveFailed."""
        if not film.join:
            self._line(run, op="mkdir", path=film.folder, entry=film.id)
            try:
                self.mkdir(self._disk(film.folder))
            except OSError as e:
                self._line(run, op="no mkdir", path=film.folder, entry=film.id)
                return "mkdir-failed", f"its folder could not be made: {e.strerror or e}"
        done = []
        for m in film.files:
            why = self._not_as_planned(m)
            if why:
                self._put_back(run, film, done)
                return why
            self._line(run, op="mv", src=m.src, dst=m.dst, size=m.size, entry=film.id)
            try:
                self.rename(self._disk(m.src), self._disk(m.dst))
                done.append(m)
                self.record(m.src, m.dst)
            except OSError as e:
                stuck = self._put_back(run, film, done)
                raise MoveFailed(f"{os.path.basename(m.src)} could not be moved: {e.strerror or e}"
                                 + (f"; {stuck} of its files could not be put back" if stuck else "")) from e
        return None

    def _not_as_planned(self, m):
        name = os.path.basename(m.src)
        try:
            st = os.stat(self._disk(m.src))
        except OSError:
            return "gone", f"{name} is no longer there"
        if (st.st_size, st.st_mtime) != (m.size, m.mtime):
            return "changed", f"{name} changed just now"
        if os.path.lexists(self._disk(m.dst)):
            return "target-exists", f"{name} is already in {os.path.basename(os.path.dirname(m.dst))}"
        return None

    def _put_back(self, run, film, moves):
        """Puts moved files back, and removes the folder if it was made for them. Returns how many are stuck."""
        stuck = 0
        for m in reversed(moves):
            src, dst = self._disk(m.src), self._disk(m.dst)
            try:
                if os.path.lexists(src):
                    raise FileExistsError(f"{m.src} is there again")
                self.rename(dst, src)
            except OSError as e:
                self.log(f"organizer: {m.dst} could not be put back: {e}")
                stuck += 1
                continue
            self._record_back(m)
        self._unmake(run, film.folder)
        return stuck

    def _record_back(self, m):
        try:
            self.record(m.dst, m.src)
        except OSError as e:
            self.log(f"organizer: the rename record does not have that {m.src} was put back: {e}")

    def _lines(self, run):
        try:
            with open(self.path(f"{run.id}.rollback.jsonl")) as f:
                return [json.loads(line) for line in f if line.endswith("\n")]
        except FileNotFoundError:
            return []

    def _made(self, run):
        """The folders this run made."""
        made = set()
        for line in self._lines(run):
            if line["op"] == "mkdir":
                made.add(line["path"])
            elif line["op"] == "no mkdir":
                made.discard(line["path"])
        return made

    def _unmake(self, run, folder):
        """Removes a folder this run made, if nothing is in it."""
        if folder in self._made(run):
            try:
                os.rmdir(self._disk(folder))
            except OSError:
                pass

    def _begun(self, run):
        """Whether anything of the open batch was about to move, or did."""
        return run.batch is not None and any(line["op"] in ("mv", "back") and line["batch"] == run.batch["tag"]
                                             for line in self._lines(run))

    # -- after a restart -------------------------------------------------------------------
    def _resume(self, run):
        """A batch a restart cut off: the film it was at is put back, those it had not come to wait for the next
        batch, and the ones that had moved are returned. None when it had not come to moving any. All of that before
        Plex is asked for anything, since it may not be there yet."""
        try:
            before = self.read(self._before_name(run))
        except FileNotFoundError:
            run.todo, run.batch = run.batch["ids"] + run.todo, None
            return None
        films = [Entry.from_json(e) for e in before["films"]]
        self._keep_off(run)
        begun = [line for line in self._lines(run) if line["op"] == "mv" and line["batch"] == run.batch["tag"]]
        if begun and not run.batch.get("resumed") and self._is_moved(begun[-1]["src"], begun[-1]["dst"]):
            self.record(begun[-1]["src"], begun[-1]["dst"])         # it may have stopped just before this
        run.batch["resumed"] = True
        moved, later, held = [], [], {h["entry"] for h in run.held}
        for film in films:
            there = [m for m in film.files if self._is_moved(m.src, m.dst)]
            if len(there) == len(film.files):
                moved.append(film)
            elif there:
                self._put_back(run, film, there)
                self._hold_back(run, film, "interrupted", "a restart came while it was moving, so it was put back")
            else:
                self._unmake(run, film.folder)
                if film.id not in held and film.id not in run.todo:
                    later.append(film.id)
        run.todo, run.films_moved = later + run.todo, run.batch["base"] + len(moved)
        self._save(run)
        self._keep_trash(run, before["section"])
        return moved

    def _is_moved(self, src, dst):
        return os.path.lexists(self._disk(dst)) and not os.path.lexists(self._disk(src))

    # -- the check -------------------------------------------------------------------------
    def _check(self, run, films):
        """Plex has every item of the batch as it was, at its new place. Raises Loss. A picture Plex changed by itself is
        put back. Returns what is wrong with those that could not be, in words, or "": their copies then stay."""
        before = self.read(self._before_name(run)) if films else {"section": None}
        section, copies = before["section"], self._copies(run, run.batch["tag"])
        if not section:
            shutil.rmtree(copies, ignore_errors=True)
            return ""
        looked = set()
        # The new places first: finding a file there while the old item is still listed, Plex keeps the item.
        for folder in dict.fromkeys(os.path.dirname(m.dst) for f in films for m in f.files):
            self.plex.refresh(section, self.paths.to_plex(folder))
        now = self._settled(before, films, looked)
        self._show_extras(section, before, films, now)
        for folder in dict.fromkeys(os.path.dirname(m.src) for f in films for m in f.files):
            self.plex.refresh(section, self.paths.to_plex(folder))
        self.sleep(SCAN_SHOWS_S)
        still = self._wait(lambda: self.items.scanning())
        now = self._settled(before, films, looked)
        _, changed, gone = self.pictures.put_back(section, before["items"], now, copies)
        if gone:                                    # the next try looks for it again, and says what was lost
            raise OSError(f"{gone[0]} is gone from Plex" + _more(gone))
        if not changed:
            shutil.rmtree(copies, ignore_errors=True)
        others = self.items.trashed(section, "movie") - set(before["ours"]) - set(before["trashed"])
        if still or others:
            run.keep_hold = True
            why = f"{len(others)} other films went missing from Plex meanwhile" if others else "Plex did not stop scanning"
            attention_post(self.store, "organize-trash", "Plex is not emptying its trash",
                           f"While films were being put in folders, {why}, so its trash is left alone.", self.clock)
        return f"{changed[0]}{_more(changed)}. Copies of the pictures from before are kept beside the run's plan" if changed else ""

    def _wait(self, look):
        """Looks until it finds nothing more to wait for, at most half an hour while nobody watches. Returns what it
        last found."""
        left = ORGANIZE_CHECK_WAIT_S
        while True:
            began = self.clock()
            found = look()
            if not found or left <= 0:
                return found
            self._still_ours()
            playing = self.streaming()
            self.sleep(ORGANIZE_CHECK_POLL_S)
            if not playing:
                left -= self.clock() - began

    def _settled(self, before, films, looked):
        """{item: its key now}, once Plex has every item as it was. Raises Loss."""
        place = {self.paths.to_plex(m.src): self.paths.to_plex(m.dst) for f in films for m in f.files}
        titles, seen, now = {b["rk"]: b["title"] for b in before["items"]}, [], {}

        def wrong():
            found, problems = compare_moved(self.items, before["section"], "movie", before["items"],
                                            lambda f: place.get(f, f), lambda b: self._has_subtitle(b, place), looked)
            now.clear()
            now.update(found or {})
            new = [titles[rk] for rk, key in now.items() if key != rk]
            if new and new == seen:                 # twice the same: it stays a new one
                raise Loss("recreated", new[0], f"{new[0]} became a new item" + _more(new))
            seen[:] = new
            return problems or new
        left = self._wait(wrong)
        if left:
            film, what = left[0]
            reason = "not scanned" if what.endswith("not listed") else "changed"
            raise Loss(reason, film["title"] if film else "", (what if film else f"in this batch, {what}") + _more(left))
        return now

    def _has_subtitle(self, item, place):
        """Whether a subtitle file lies beside one of its videos, where they are now."""
        for p in item["parts"]:
            folder, name = os.path.split(place.get(p["file"], p["file"]))
            stem = os.path.splitext(name)[0]
            try:
                beside = os.listdir(self._disk(self.paths.from_plex(folder) or ""))
            except OSError:
                continue
            if any(n.lower().endswith(SUBTITLES) and n.startswith(stem) for n in beside):
                return True
        return False

    def _show_extras(self, section, before, films, now):
        """Plex's scans do not follow an extra that is a file beside the film: the item is refreshed, with its
        pictures locked first."""
        theirs = {self.paths.to_plex(p) for f in films
                  if any(x.role == "sidecar" and x.src.lower().endswith(VIDEO_EXTS) for x in f.files)
                  for m in f.videos for p in (m.src, m.dst)}
        items = [{**b, "rk": now[b["rk"]]} for b in before["items"] if any(p["file"] in theirs for p in b["parts"])]
        if items:
            self.items.lock_images(section, items)
            for b in items:
                self.items.refresh_item(b["rk"])

    # -- undoing ---------------------------------------------------------------------------
    def undo(self, run_id):
        """Puts the run's films back where they were, the last one first, in slices of a batch's size."""
        with self._lock:
            run = self._to_undo(run_id)
            run.state = "undoing"
            self._save(run)
        return run

    def _to_undo(self, run_id, unfinished=False):
        run = self.load(run_id)
        if run is None or not (unfinished or run.state in ("done", "halted") or run.state == "undone" and run.undo["left"]):
            raise ValueError("only a run that is done or stopped can be undone")
        if run.batch:
            self._let_write(run)
            shutil.rmtree(self._copies(run, run.batch["tag"]), ignore_errors=True)
            run.batch = None
        run.todo = [i for i, moves in self._moves(run) if any(not self._is_moved(dst, src) for src, dst in moves)]
        run.undo = {"put_back": 0, "folders_removed": [], **(run.undo or {}), "left": [], "folders_left": []}
        run.note, run.finished_at, run.stopping, run.keep_hold, run.tries = None, None, False, False, 0
        return run

    def can_undo(self, run):
        """Whether an Undo would find something to do."""
        if run.state == "undone":
            return any(x["why"] != VIDEO_GONE and os.path.lexists(self._disk(x["path"])) for x in run.undo["left"])
        return run.state in ENDED and any(os.path.lexists(self._disk(dst)) for _, moves in self._moves(run) for _, dst in moves)

    def _moves(self, run):
        """[(entry, [(where a file was, where it is)])], the last one first."""
        films = {}
        for line in self._lines(run):
            if line["op"] == "mv":
                films.setdefault(line["entry"], {})[line["src"], line["dst"]] = True
        return [(i, list(reversed(moves))) for i, moves in reversed(films.items())]

    def _undo_slice(self, run):
        if run.batch is None and not run.todo:
            return self._undone(run)
        if run.batch is None and run.stopping:
            return self._halt(run, "stopped")
        run.note = self._waits_for(run) or None
        if run.note:
            return self._save(run)
        try:
            before = self.read(self._before_name(run)) if run.batch else None
        except FileNotFoundError:
            before = None
        if before:
            films = [Entry.from_json(f) for f in before["films"]]
            self._keep_off(run)
            self._keep_trash(run, before["section"])
            last = [line for line in self._lines(run) if line["op"] == "back"][-1:]
            if last and self._is_moved(last[0]["src"], last[0]["dst"]):
                self.record(last[0]["src"], last[0]["dst"])         # it may have stopped just before this
        else:
            run.note = None if run.batch else self._claim(run) or None
            if run.note:
                self._unlock()
                return self._save(run)
            films = self._next_back(run)
            if films:
                self._prepare(run, self.planner.plex.section_for(self.paths.to_plex(run.root)), films)
        back = self._all_back(run, films)
        try:
            changed = self._check(run, back)
        except Loss as e:
            return self._halt(run, e.reason, e.film, e.detail, keep_hold=True)
        for film in back:
            for m in film.videos:
                self.hooks.moved(m.src, m.dst, False)
        for folder in dict.fromkeys(f.folder for f in back):
            if not os.path.isdir(self._disk(folder)):
                self.hooks.removed(folder)
        self._close(run)
        run.slices, run.tries = run.slices + 1, 0
        if changed:
            return self._halt(run, "picture", "", changed)
        self._save(run)
        if not run.todo:
            self._undone(run)

    def _next_back(self, run):
        """The slice's films with the files that can go back, as moves the other way. What can't is listed."""
        if self.planner.visionary:
            self.planner.visionary.refresh()
        plan, moves, films = self._entries(run), dict(self._moves(run)), []
        for i in run.batch["ids"]:
            there, why, video = [], None, False
            for src, dst in moves[i]:
                video = video or is_film_video(os.path.basename(src)) and (os.path.lexists(self._disk(dst))
                                                                           or self._is_moved(dst, src))
                if self._is_moved(dst, src):
                    continue                                    # back already
                try:
                    st = os.stat(self._disk(dst))
                except OSError:
                    self._leave(run, "left", dst, "it is no longer there")
                    continue
                name = os.path.basename(src)
                there.append(Move(dst, src, "video" if is_film_video(name) else "sidecar", st.st_size, st.st_mtime))
                if os.path.lexists(self._disk(src)):
                    why = f"{name} is in its old place again"
                elif not os.path.isdir(self._disk(os.path.dirname(src))):
                    why = "its old folder is gone"
            if not there:
                continue
            if not video:                                       # replaced since: what goes with it stays with the new one
                for m in there:
                    self._leave(run, "left", m.src, VIDEO_GONE)
                continue
            folder = os.path.dirname(there[0].src)
            used = self.planner.in_use(folder, [(m.src, m.mtime) for m in there])
            why = why or (used[1] if used else None)
            if why:                                             # whole or not at all
                for m in there:
                    self._leave(run, "left", m.src, why)
            else:
                films.append(replace(plan[i], folder=folder, files=tuple(there)))
        self._save(run)
        return films

    @staticmethod
    def _leave(run, where, path, why):
        run.undo[where] = [x for x in run.undo[where] if x["path"] != path] + [{"path": path, "why": why}]

    def _all_back(self, run, films, always=False):
        """Moves the slice's films back and removes the folders that were made for them. Returns those it came to
        before someone watched or the lock was lost."""
        for n, film in enumerate(films):
            if not always and (self.streaming() or not self._still_ours()):
                run.todo = [f.id for f in films[n:]] + run.todo
                films = films[:n]
                break
            for m in film.files:
                if self._is_moved(m.src, m.dst):
                    continue                                    # before a restart
                if os.path.lexists(self._disk(m.dst)):
                    self._leave(run, "left", m.src, f"{os.path.basename(m.dst)} is in its old place again")
                    continue
                self._line(run, op="back", src=m.src, dst=m.dst, entry=film.id)
                try:
                    self.rename(self._disk(m.src), self._disk(m.dst))
                except OSError as e:
                    self._leave(run, "left", m.src, f"it could not be moved: {e.strerror or e}")
                    continue
                self._record_back(Move(m.dst, m.src, m.role, m.size, m.mtime))
            self._empty_out(run, film)
        back = [f for f in films if all(self._is_moved(m.src, m.dst) for m in f.files)]
        run.films_moved = run.batch["base"] - len(back)
        run.undo["put_back"] = run.batch["put_back"] + sum(self._is_moved(m.src, m.dst) for f in films for m in f.files)
        self._save(run)
        declined = {m.dst: [m.size, m.mtime] for f in back for m in f.videos}
        self.store.update(DECLINED_KEY, lambda have: {**(have or {}), **declined})
        return films

    def _empty_out(self, run, film):
        """Removes a folder this run made, once its films are out. The .nfo Magnet wrote in it is kept beside the
        run; anything else that is in it keeps the folder."""
        folder, disk = film.folder, self._disk(film.folder)
        if folder not in self._made(run) or not os.path.isdir(disk):
            return
        if os.listdir(disk) == [NFO_MOVIE] and self._wrote(f"{folder}/{NFO_MOVIE}"):
            nfo, kept = os.path.join(disk, NFO_MOVIE), self.path(f"{run.id}-nfo")
            os.makedirs(kept, exist_ok=True)
            with open(nfo, "rb") as f, open(os.path.join(kept, f"{film.id}.nfo"), "wb") as g:
                g.write(f.read())
                g.flush()
                os.fsync(g.fileno())
            os.remove(nfo)
        try:
            os.rmdir(disk)
            run.undo["folders_removed"].append(folder)
        except OSError:
            self._leave(run, "folders_left", folder, "something else is in it")

    def _wrote(self, relay_nfo):
        """Whether Magnet made this .nfo."""
        try:
            with open(self.created_log) as f:
                return any(json.loads(line).get("path") == relay_nfo for line in f if line.endswith("}\n"))
        except (OSError, ValueError):
            return False

    def _undone(self, run):
        files, folders = run.undo["left"], run.undo["folders_left"]
        said = []
        if files:
            said.append(f"{_count(files, 'file')} could not go back: {_first(files)}.")
        if folders:
            said.append(f"{_count(folders, 'folder')} stayed: {_first(folders)}.")
        if said:
            attention_post(self.store, "organize-undo-left", "Undo left something where it is", " ".join(said), self.clock)
        else:
            attention_clear(self.store, "organize-undo-left")
        run.halt = None
        self._forget_loss(run)
        for folder in self._made(run):
            with contextlib.suppress(OSError):
                os.rmdir(self._disk(folder))                    # one that a kill left empty
        self._answered(run, None if run.keep_hold else "answered")
        if not run.keep_hold:
            self._let_trash_go()
        self._end(run, "undone")

    # -- a loss that waits for someone's answer --------------------------------------------
    def unsettled(self):
        """The runs after which Plex did not have everything, until they are undone or may stay as they are."""
        return sorted(r for r, said in (self.store.get(UNSETTLED_KEY) or {}).items() if said == "open")

    def keep(self, run_id):
        """Someone says a run's loss may stay: Plex empties its trash again (settle), and other runs may start."""
        with self._lock:
            if run_id not in self.unsettled():
                raise ValueError("nothing about that run waits for an answer")
            run = self.load(run_id)
            self._forget_loss(run)
            self._save(run)
            self._answered(run, "answered")

    def _answered(self, run, how):
        self.store.update(UNSETTLED_KEY, lambda have: {k: v for k, v in {**(have or {}), run.id: how}.items() if v})
        if not self.unsettled():
            for key in ("organize-halted", "organize-plex"):
                attention_clear(self.store, key)

    def settle(self):
        """What an answer left to do in Plex, between two runs."""
        if self.store.get(UNSETTLED_KEY):
            self._let_trash_go()

    def _let_trash_go(self):
        """Plex empties its trash by itself again, unless a loss is still open."""
        if self.unsettled():
            return
        try:
            self.hold.release()
            self.store.put(UNSETTLED_KEY, {})
            attention_clear(self.store, "organize-trash")
        except OSError as e:
            attention_post(self.store, "organize-trash", "Plex is not emptying its trash",
                           f"It could not be told to go on doing so by itself: {e}", self.clock)

    def undo_offline(self, run_id):
        """Undo by hand, without waiting for anyone and with or without Plex, for when the service can't do its own. A
        run that has not ended is only taken when no service is there to carry it on."""
        if not self.working.try_take():
            raise ValueError("the service is moving films just now")
        try:
            alone = self.serving.try_take()
            if not self.nas_lock.try_take(f"undo of run {run_id}", HOLD_MIN):
                raise ValueError(f"the NAS lock is held by {self.nas_lock.holder()}")
            if not self.pipeline_lock.try_take():
                raise ValueError("the library's maintenance is running")
            run, back = self._to_undo(run_id, unfinished=alone), []
            section = self._by_hand_in_plex(run)
            while run.todo:
                self._open(run)
                back += self._all_back(run, self._next_back(run), always=True)
                run.batch, run.slices = None, run.slices + 1
            if section and back:
                self._show_back(run, section, back)
            self._undone(run)
        finally:
            self._unlock()
            self.serving.release()
            self.working.release()
        return run

    def _by_hand_in_plex(self, run):
        """The library's section, with Plex's trash kept; None when Plex does not answer."""
        try:
            section = self.planner.plex.section_for(self.paths.to_plex(run.root))
            self._keep_trash(run, section)
            return section
        except OSError as e:
            self.log(f"organizer: undone without Plex: {e}")
            return None

    def _show_back(self, run, section, films):
        """Has Plex look at the old places, then at the folders, before its trash is let go."""
        try:
            for end in ("dst", "src"):
                for folder in dict.fromkeys(os.path.dirname(getattr(m, end)) for f in films for m in f.files):
                    self.plex.refresh(section, self.paths.to_plex(folder))
            self.sleep(SCAN_SHOWS_S)
            why = "Plex did not stop scanning" if self._wait(lambda: self.items.scanning()) else ""
        except PlexDown as e:
            why = str(e)
        if why:
            run.keep_hold = True
            attention_post(self.store, "organize-trash", "Plex is not emptying its trash",
                           f"After films were put back by hand, {why}, so its trash is left alone.", self.clock)

    # -- letting go ------------------------------------------------------------------------
    def _close(self, run, keep_hold=False):
        """The batch is over: everything put on hold for it goes on, in Plex only if nothing was lost."""
        self._let_write(run)
        if not (keep_hold or run.keep_hold):
            self._let_trash_go()
        self._unlock()
        run.batch = run.plex_away = None

    def _let_write(self, run):
        """The .nfo writer may have the batch's folders again."""
        mine = (run.batch or {}).get("skipped") or []
        if mine:
            self.store.update(SKIP_KEY, lambda have: [p for p in have or [] if p not in mine])

    def _unlock(self):
        self.pipeline_lock.release()
        try:
            self.nas_lock.release()
        except OSError as e:
            self.log(f"organizer: the NAS lock was not given back, and ends by itself: {e}")

    def _halt(self, run, reason, film="", detail="", keep_hold=False):
        if keep_hold and run.batch and run.undo is None:
            run.lost = run.batch["tag"]
        if keep_hold:
            self._answered(run, "open")
        self._close(run, keep_hold)
        run.halt = {"film": film, "reason": reason, "detail": detail}
        if reason != "stopped":
            undo = " Undo puts this run's films back." if run.films_moved else ""
            if run.undo is not None:
                undo = " Undo carries on where it stopped."
            trash = " Until then Plex's trash is not emptied." if keep_hold else ""
            attention_post(self.store, "organize-plex" if reason == "plex" else "organize-halted",
                           "Putting films in folders stopped", f"{detail}.{undo}{trash}", self.clock)
        self._end(run, "halted")

    def _end(self, run, state):
        run.state, run.note, run.finished_at = state, None, self.clock()
        self._save(run)
        said = f": {run.halt['detail'] or run.halt['reason']}" if run.halt else ""
        self.log(f"organizer run {run.id}: {state}, {run.films_moved} of {run.total} films moved{said}")


def _count(things, name):
    return f"{len(things)} {name}{'' if len(things) == 1 else 's'}"


def _first(things):
    return "; ".join(f"{x['path']} ({x['why']})" for x in things[:3]) + (" and more" if things[3:] else "")


def _batches(films):
    return -(-films // ORGANIZE_BATCH_MAX)


def _more(found):
    return f" (and {len(found) - 1} more)" if found[1:] else ""
