"""The organizer's run: an approved plan's films, moved in batches of at most 50, each checked in Plex before the next.

Nothing moves while someone watches, while Plex scans, while a copy is on its way to one of the films, or while
another tool holds one of the locks. Every file is renamed on its own drive, never copied and never over another, and
only after a line that says how to undo it is on the disk. After a batch every item Plex had must be there under its
own key with its labels, watch state, subtitles and pictures; a picture Plex swapped by itself is chosen again. The
first real loss stops the run, and Undo puts its films back.

Everything a run knows is on disk before the next thing happens, so a restart carries on: a film cut off halfway is
put back, and what had moved is checked."""
import http.client
import json
import os
import threading
import time
from dataclasses import asdict, dataclass, field, fields

from ..plex_items import LOCKS, SUBTITLES, AutoEmptyHold, PlexItems, compare_moved
from ..sorter import RelayError
from .constants import ORGANIZE_BATCH_MAX, ORGANIZE_CHECK_POLL_S, ORGANIZE_CHECK_WAIT_S, VIDEO_EXTS
from .organize_plan import Entry, Plan
from .plexinfo import PlexDown
from .writer import SKIP_KEY, attention_clear, attention_post

HOLDER = "automatic-organizer"
HOLD_MIN, RENEW_S = 30, 600             # the NAS lock ends by itself unless it is renewed
SCAN_SHOWS_S = 5                        # a scan can take a moment to show up
TRIES = 3                               # a step that keeps failing in a way nobody foresaw stops the run
RUN_STATES = ("queued", "waiting", "moving", "checking", "done", "halted", "undoing", "undone")
ENDED = ("done", "halted", "undone")
IMAGE_NAMES = {"posters": "poster", "arts": "background", "themes": "theme music", "banners": "banner"}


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
    held: list = field(default_factory=list)        # films left where they are: {id, title, reason, detail}
    halt: dict | None = None                        # {film, reason, detail}
    undo: dict | None = None
    started_at: float = 0
    finished_at: float | None = None
    # what a restart needs
    todo: list = field(default_factory=list)        # the entries still to move
    batch: dict | None = None                       # the batch that is not finished
    stopping: bool = False
    keep_hold: bool = False
    tries: int = 0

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
        self.hold = AutoEmptyHold(plex, holds_dir, HOLDER, clock)
        self._lock, self._runs, self._renewed = threading.RLock(), {}, 0
        os.makedirs(data_dir, exist_ok=True)

    # -- runs on disk ----------------------------------------------------------------------
    def _path(self, name):
        return os.path.join(self.data_dir, name)

    def _write(self, name, doc):
        path = self._path(name)
        with open(path + ".tmp", "w") as f:
            json.dump(doc, f)
            f.flush()
            os.fsync(f.fileno())
        os.replace(path + ".tmp", path)

    def _read(self, name):
        with open(self._path(name)) as f:
            return json.load(f)

    def _save(self, run):
        with self._lock:
            self._write(f"{run.id}.json", run.to_json())

    def load(self, run_id):
        """The run, or None."""
        with self._lock:
            if run_id not in self._runs:
                try:
                    self._runs[run_id] = Run.from_json(self._read(f"{run_id}.json"))
                except FileNotFoundError:
                    return None
            return self._runs[run_id]

    def start(self, plan, exclude=frozenset(), auto=False):
        chosen = plan.only(lambda e: e.action == "move" and e.id not in exclude, "run")
        with self._lock:
            rid = base = time.strftime("%Y%m%d-%H%M%S", time.gmtime(self.clock()))
            n = 1
            while os.path.exists(self._path(f"{rid}.json")):
                n += 1
                rid = f"{base}-{n}"
            run = Run(rid, plan.id, plan.root, auto, total=len(chosen.entries), started_at=self.clock(),
                      todo=[e.id for e in chosen.entries], batches=_batches(len(chosen.entries)))
            self._write(f"{rid}.plan.json", chosen.to_json())
            self._runs[rid] = run
            self._save(run)
        for key in ("organize-halted", "organize-plex"):        # about a run before this one
            attention_clear(self.store, key)
        return run

    def stop(self, run_id):
        """No further batch. The one that is moving is finished and checked."""
        run = self.load(run_id)
        with self._lock:
            if run.state not in ENDED and run.state != "undoing":
                run.stopping = True
                self._save(run)
        return run

    # -- one step --------------------------------------------------------------------------
    def step(self, run_id):
        """One batch through every gate, or one look at what it waits for."""
        run = self.load(run_id)
        if run.state in ENDED:
            return run
        try:
            self._batch(run)
        except PlexDown as e:
            self._halt(run, "plex", "", str(e), keep_hold=self._begun(run))
        except Exception as e:
            run.tries += 1
            self._save(run)
            if run.tries < TRIES:
                raise
            self._halt(run, "error", "", f"{type(e).__name__}: {e}", keep_hold=self._begun(run))
        return run

    def _batch(self, run):
        open_batch = run.batch is not None
        if not open_batch:
            if run.stopping:
                return self._halt(run, "stopped")
            if not run.todo:
                return self._end(run, "done")
            if any(k.startswith("poster-guard") for k in self.store.get("attention.posted") or {}):
                return self._halt(run, "poster-guard", "", "pictures changed in Plex; look at that first")
        why = self._waits_for(run, open_batch)
        if why:
            run.state, run.note = "waiting", why
            return self._save(run)
        run.note = None
        failed = None
        try:
            films = self._resume(run) if open_batch else None
            if films is None:
                films, failed = self._move_batch(run)
            self._check(run, films)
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
        if not run.todo:
            return self._end(run, "done")
        run.state, run.note = "waiting", "Waiting for Plex to finish streaming" if self.streaming() else None
        self._save(run)

    # -- the gates -------------------------------------------------------------------------
    def _waits_for(self, run, open_batch):
        """What it has to wait for, or "" with both locks taken."""
        if self.streaming():
            return "Waiting for Plex to finish streaming"
        if not os.path.isdir(self._disk(run.root)):
            return f"Waiting for {run.root}, which is not there"
        if not open_batch:
            plan = self._entries(run)
            paths = [p for i in run.todo[:ORGANIZE_BATCH_MAX] for p in (*(m.src for m in plan[i].files), plan[i].folder)]
            try:
                why = self.copying(paths)
            except (OSError, ValueError, http.client.HTTPException, RelayError) as e:
                why = f"what is being copied is not known: {e}"
            if why:
                return f"Waiting: {why}"
            if self.items.scanning():
                return "Waiting while Plex is scanning"
        n = run.batch["n"] if open_batch else run.batches_done + 1
        try:
            if not self.nas_lock.try_take(f"batch {n} of run {run.id}", HOLD_MIN):
                return f"Waiting for the NAS lock ({self.nas_lock.holder()})"
        except OSError as e:
            return f"Waiting for the NAS lock, which can't be used: {e}"
        self._renewed = self.clock()
        if not self.pipeline_lock.try_take():
            self.nas_lock.release()
            return "Waiting for the library's maintenance to finish"
        return ""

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
        return {e.id: e for e in Plan.from_json(self._read(f"{run.id}.plan.json")).entries}

    def _hold_back(self, run, film, reason, detail):
        run.held = [h for h in run.held if h["id"] != film.id]
        run.held.append({"id": film.id, "title": film.title, "reason": reason, "detail": detail})

    def _move_batch(self, run):
        """Moves the next films. Returns (those that moved, (film, detail) of one that could not or None)."""
        plan, ids = self._entries(run), run.todo[:ORGANIZE_BATCH_MAX]
        run.batch = {"n": run.batches_done + 1, "ids": ids, "base": run.films_moved, "skipped": []}
        run.todo, run.state = run.todo[ORGANIZE_BATCH_MAX:], "moving"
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
        items, trashed = [], []
        if section:
            theirs = {self.paths.to_plex(m.src) for f in films for m in f.files}
            homes = tuple(self.paths.to_plex(f.folder) + "/" for f in films if f.join)
            rks = sorted({rk for file, owners in self.items.walk(section, "movie").items()
                          if file in theirs or file.startswith(homes) for rk, _ in owners})
            items = self.items.items(rks)
            if len(items) != len(rks):
                raise PlexDown(f"Plex gave the details of {len(items)} of {len(rks)} films")
            trashed = sorted(self.items.trashed(section, "movie"))
        self._write(self._before_name(run), {"at": self.clock(), "section": section, "films": [asdict(f) for f in films],
                                             "items": items, "trashed": trashed})
        have = self.store.get(SKIP_KEY) or []
        run.batch["skipped"] = [f for f in dict.fromkeys(f.folder for f in films) if f not in have]
        self._save(run)
        self._quiet(run, section)

    def _quiet(self, run, section):
        mine = run.batch["skipped"]
        self.store.update(SKIP_KEY, lambda have: (have or []) + [p for p in mine if p not in (have or [])])
        if section:
            try:
                self.hold.take(f"organizer run {run.id}")
            except PlexDown:
                raise
            except OSError as e:
                raise PlexDown(str(e)) from e

    @staticmethod
    def _before_name(run):
        return f"{run.id}-b{run.batch['n']}-before.json"

    def _line(self, run, **what):
        """A line of the rollback file, on the disk when this returns."""
        path = self._path(f"{run.id}.rollback.jsonl")
        new = not os.path.exists(path)
        with open(path, "a") as f:
            f.write(json.dumps({**what, "batch": run.batch["n"], "at": int(self.clock())}) + "\n")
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
            with open(self._path(f"{run.id}.rollback.jsonl")) as f:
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
        return run.batch is not None and any(line["op"] == "mv" and line["batch"] == run.batch["n"]
                                             for line in self._lines(run))

    # -- after a restart -------------------------------------------------------------------
    def _resume(self, run):
        """A batch a restart cut off: the film it was at is put back, those it had not come to wait for the next
        batch, and the ones that had moved are returned. None when it had not come to moving any."""
        try:
            films = [Entry.from_json(e) for e in self._read(self._before_name(run))["films"]]
        except FileNotFoundError:
            run.todo, run.batch = run.batch["ids"] + run.todo, None
            return None
        self._quiet(run, self._read(self._before_name(run))["section"])
        begun = [line for line in self._lines(run) if line["op"] == "mv" and line["batch"] == run.batch["n"]]
        if begun and self._is_moved(begun[-1]["src"], begun[-1]["dst"]):
            self.record(begun[-1]["src"], begun[-1]["dst"])         # it may have stopped just before this
        moved, later, held = [], [], {h["id"] for h in run.held}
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
        run.todo = later + run.todo
        self._save(run)
        return moved

    def _is_moved(self, src, dst):
        return os.path.lexists(self._disk(dst)) and not os.path.lexists(self._disk(src))

    # -- the check -------------------------------------------------------------------------
    def _check(self, run, films):
        """Plex has every item of the batch as it was, at its new place. Raises Loss."""
        run.films_moved = run.batch["base"] + len(films)
        run.state = "checking"
        self._save(run)
        if not films:
            return
        before = self._read(self._before_name(run))
        section = before["section"]
        if not section:
            return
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
        self._settled(before, films, looked)
        ours = {b["rk"] for b in before["items"]}
        others = self.items.trashed(section, "movie") - ours - set(before["trashed"])
        if still or others:
            run.keep_hold = True
            why = f"{len(others)} other films went missing from Plex meanwhile" if others else "Plex did not stop scanning"
            attention_post(self.store, "organize-trash", "Plex is not emptying its trash",
                           f"While films were being put in folders, {why}, so its trash is left alone.", self.clock)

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
                                            lambda f: place.get(f, f), lambda b: self._has_subtitle(b, place), looked,
                                            self._image)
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

    def _image(self, before, after, image, ref):
        """A picture that is no longer the one chosen is chosen again. It is lost when that can't be done and it was
        someone's own choice, or there is none now."""
        if self.items.choose(after["rk"], image, ref):
            return ""
        now = after["images"].get(image)
        chosen = ref.startswith("upload://") or LOCKS.get(image) in before["locks"]
        return f"its {IMAGE_NAMES[image]} was lost" if chosen or not now else ""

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
        moved = {self.paths.to_plex(m.src) for f in films for m in f.videos
                 if any(x.role == "sidecar" and x.src.lower().endswith(tuple(VIDEO_EXTS)) for x in f.files)}
        items = [{**b, "rk": now[b["rk"]]} for b in before["items"] if any(p["file"] in moved for p in b["parts"])]
        if items:
            self.items.lock_images(section, items)
            for b in items:
                self.items.refresh_item(b["rk"])

    # -- letting go ------------------------------------------------------------------------
    def _close(self, run, keep_hold=False):
        """The batch is over: everything put on hold for it goes on, in Plex only if nothing was lost."""
        mine = (run.batch or {}).get("skipped") or []
        if mine:
            self.store.update(SKIP_KEY, lambda have: [p for p in have or [] if p not in mine])
        if not (keep_hold or run.keep_hold):
            try:
                self.hold.release()
                attention_clear(self.store, "organize-trash")
            except OSError as e:
                attention_post(self.store, "organize-trash", "Plex is not emptying its trash",
                               f"It could not be told to go on doing so by itself: {e}", self.clock)
        self.pipeline_lock.release()
        try:
            self.nas_lock.release()
        except OSError as e:
            self.log(f"organizer: the NAS lock was not given back, and ends by itself: {e}")
        run.batch = None
        waiting = self.pipeline_lock.pending()
        if waiting:
            attention_post(self.store, "organize-pipeline-pending", "Library maintenance waited for the organizer",
                           f"It can run now: {', '.join(waiting)}", self.clock)
        else:
            attention_clear(self.store, "organize-pipeline-pending")

    def _halt(self, run, reason, film="", detail="", keep_hold=False):
        self._close(run, keep_hold)
        run.halt = {"film": film, "reason": reason, "detail": detail}
        if reason != "stopped":
            undo = " Undo puts this run's films back." if run.films_moved else ""
            trash = " Until then Plex's trash is not emptied." if keep_hold else ""
            attention_post(self.store, "organize-plex" if reason == "plex" else "organize-halted",
                           "Putting films in folders stopped", f"{detail}.{undo}{trash}", self.clock)
        self._end(run, "halted")

    def _end(self, run, state):
        run.state, run.note, run.finished_at = state, None, self.clock()
        self._save(run)
        said = f": {run.halt['detail'] or run.halt['reason']}" if run.halt else ""
        self.log(f"organizer run {run.id}: {state}, {run.films_moved} of {run.total} films moved{said}")


def _batches(films):
    return -(-films // ORGANIZE_BATCH_MAX)


def _more(found):
    return f" (and {len(found) - 1} more)" if found[1:] else ""
