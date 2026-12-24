"""Moves between the NAS's volumes.

The Files relay moves within one volume (a rename) and copies only from the seedbox,
so nothing on the NAS could go from one of its volumes to another. This does: each
volume the relay serves is mounted here at its relay path (/queue/<Volume>, written by
deploy.sh), and a move is a copy to a hidden partial name beside where it goes, every
file's size checked against the original's, a rename into place, and only then the
original deleted. A copy is the same without that last step.

One at a time, at the lowest disk priority, and slowed (or paused) while Plex is
streaming, so a film being watched never stutters for it. A restart starts the move
it was in the middle of over again; the original is untouched until the copy is in
place.
"""

import ctypes
import os
import shutil
import stat
import threading
import time

PARTIAL = ".magnet-moving-"
CHUNK = 8 * 1024 * 1024
KEPT = 100                          # finished moves remembered
WAITS = "the Trash makes room for it"
SKIP = {"@eaDir"}                   # the NAS's own thumbnail folders: never copied, not counted
STREAMING_MBPS = 0.0               # while Plex streams: 0 pauses a move (the hub, 12-22: playback first)
ID_KEY = "mover.next_id"
JOBS_KEY = "mover.jobs"


class MoveError(ValueError):
    pass


class Cancelled(Exception):
    pass


def _idle_disk():
    """The lowest disk priority (IOPRIO_CLASS_IDLE) and CPU niceness for the calling
    thread, so Plex's reads always go first. Best effort: False when the kernel says no."""
    try:
        os.setpriority(os.PRIO_PROCESS, threading.get_native_id(), 19)
    except (OSError, AttributeError):
        pass
    nr = {"x86_64": 251, "aarch64": 30, "armv7l": 314}.get(os.uname().machine)
    if nr is None:
        return False
    try:
        return ctypes.CDLL(None, use_errno=True).syscall(nr, 1, 0, 3 << 13) == 0
    except Exception:
        return False


def tree(path):
    """{relative path: size} of every file in an item ("" for a lone file). Refuses
    links and anything that is not a plain file or folder, which a copy could follow
    off the volume or hang on."""
    st = os.lstat(path)
    if stat.S_ISLNK(st.st_mode):
        raise MoveError(f"{os.path.basename(path)} is a link; only real files and folders move")
    if stat.S_ISREG(st.st_mode):
        return {"": st.st_size}
    if not stat.S_ISDIR(st.st_mode):
        raise MoveError(f"{os.path.basename(path)} is not a file or a folder")
    out = {}
    for d, dirs, files in os.walk(path):
        dirs[:] = [n for n in dirs if n not in SKIP]
        for n in dirs + files:
            p = os.path.join(d, n)
            m = os.lstat(p).st_mode
            if stat.S_ISLNK(m):
                raise MoveError(f"{os.path.relpath(p, os.path.dirname(path))} is a link; "
                                "only real files and folders move")
            if n in files and not stat.S_ISREG(m):
                raise MoveError(f"{os.path.relpath(p, os.path.dirname(path))} is not a plain file")
        for n in files:
            p = os.path.join(d, n)
            out[os.path.relpath(p, path)] = os.lstat(p).st_size
    return out


def _public(job):
    """A move as it is saved and shown: without the worker's own bookkeeping."""
    return {k: v for k, v in job.items() if not k.startswith("_") and k != "cancel"}


def _title(job):
    name = job["dest_name"]
    return name if job["is_dir"] else os.path.splitext(name)[0]


def _copy_times(src, dst):
    """The original's times and nothing else. On the NAS a chmod swaps the share's
    inherited permissions for bare Unix ones, so a copy keeps whatever its folder gives
    it, as the relay's copies do."""
    try:
        st = os.lstat(src)
        os.utime(dst, ns=(st.st_atime_ns, st.st_mtime_ns))
    except OSError:
        pass


def _remove(path):
    if os.path.isdir(path) and not os.path.islink(path):
        shutil.rmtree(path)
    elif os.path.lexists(path):
        os.remove(path)


class Mover:
    def __init__(self, roots, store, log=print, streaming=None, streaming_mbps=STREAMING_MBPS,
                 floor=50 * 1000 ** 3):
        self.roots = sorted({os.path.normpath(r) for r in roots}, key=len, reverse=True)
        self.store = store
        self.log = log
        self.streaming = streaming or (lambda: False)
        self.streaming_mbps = float(streaming_mbps)      # 0 pauses while Plex streams
        self.floor = floor
        self._lock = threading.RLock()
        self._wake = threading.Event()
        self._jobs = list(store.get(JOBS_KEY, []) or [])
        for j in self._jobs:
            if j["state"] == "running":              # interrupted by a restart: from the top
                j.update(state="queued", bytes_done=0, files_done=0, speed=0, eta=-1)
        self._saved = 0.0
        self._streams = (0.0, False)
        self._pace0 = None
        self.make_room = lambda folders, size, title: False     # trash.Trash.make_room, when there is a Trash
        self.nfo = None                 # nfo.watch.NfoHooks: each finished move queued for its .nfo

    # -- paths -----------------------------------------------------------------
    def volume(self, path):
        for r in self.roots:
            if path == r or path.startswith(r + "/"):
                return r
        return None

    @staticmethod
    def _name_ok(name):
        return (name not in ("", ".", "..") and "/" not in name and not name.startswith(PARTIAL)
                and not any(ord(c) < 32 for c in name))

    def _check(self, src, dest_dir, name):
        src, dest_dir = os.path.normpath(src), os.path.normpath(dest_dir)
        sv, dv = self.volume(src), self.volume(dest_dir)
        if not sv or not dv:
            raise MoveError("only items on the NAS's volumes move between them")
        if src == sv:
            raise MoveError("that is a whole volume, not something on one")
        if sv == dv:
            raise MoveError("that is the same volume: Files moves it there itself")
        if not os.path.lexists(src):
            raise MoveError(f"no such item: {src}")
        if not os.path.isdir(dest_dir):
            raise MoveError(f"no such folder: {dest_dir}")
        name = name or os.path.basename(src)
        if not self._name_ok(name):
            raise MoveError("the name must be a single path component")
        return src, dest_dir, name

    # -- the queue -------------------------------------------------------------
    def enqueue(self, src, dest_dir, dest_name=None, overwrite=False, keep=False):
        """Queue a move (or, with keep, a copy). A name already taken there comes back
        as {"conflict": ...} -- the relay's conflict report -- unless overwrite says to
        replace it, which only a file can do to a file."""
        src, dest_dir, name = self._check(src, dest_dir, dest_name)
        files = tree(src)
        total = sum(files.values())
        dest = os.path.join(dest_dir, name)
        with self._lock:
            if any(j["src"] == src and j["state"] in ("queued", "running") for j in self._jobs):
                raise MoveError(f"{os.path.basename(src)} is already on its way")
            if os.path.lexists(dest):
                if not overwrite:
                    return {"conflict": self._conflict(src, dest, name, total)}
                if os.path.isdir(dest) or os.path.isdir(src):
                    raise MoveError(f"a folder named {name} is there already: a move only replaces "
                                    "a file with a file, so rename one of them")
            short = self._short(dest_dir, total)
            jid = int(self.store.get(ID_KEY, 1) or 1)
            self.store.put(ID_KEY, jid + 1)
            now = time.time()
            job = {"id": jid, "state": "queued", "is_dir": os.path.isdir(src), "src": src,
                   "dest_dir": dest_dir, "dest_name": name, "keep": bool(keep),
                   "overwrite": bool(overwrite), "bytes_done": 0, "bytes_total": total,
                   "percent": 0.0, "speed": 0.0, "eta": -1, "files_done": 0,
                   "files_total": len(files), "error": None, "note": WAITS if short else None,
                   "created_at": now, "updated_at": now, "finished_at": None}
            self._jobs.append(job)
            self._save(force=True)
        if short and not self._makes_room(job):
            with self._lock:
                if job["state"] == "queued":            # the worker hasn't found any meanwhile
                    job["state"] = "cancelled"          # nor does it when it has it in hand
                    self._jobs.remove(job)
                    self._save(force=True)
                    raise MoveError(short)
        self._wake.set()
        self.log(f"mover: queued {src} -> {dest}" + (" (copy)" if keep else ""))
        return {"job": _public(job)}

    def _short(self, dest_dir, total):
        """Why so many bytes don't fit there, or ""."""
        room = shutil.disk_usage(dest_dir).free - total
        return "" if room >= self.floor else (f"{os.path.basename(self.volume(dest_dir))} would be left with "
                                              f"{max(room, 0) / 1000 ** 3:.0f} GB free, under the "
                                              f"{self.floor / 1000 ** 3:.0f} GB every volume keeps")

    @staticmethod
    def _conflict(src, dest, name, total):
        def mtime(p):
            try:
                return os.lstat(p).st_mtime
            except OSError:
                return 0.0
        dest_size = os.lstat(dest).st_size if os.path.isfile(dest) else 0
        return {"dest_name": name, "truncated": False,
                "conflicts": [{"path": dest, "src_size": total, "src_mtime": mtime(src),
                               "dest_size": dest_size, "dest_mtime": mtime(dest)}]}

    def view(self, limit=60):
        with self._lock:
            jobs = sorted(self._jobs, key=lambda j: j["created_at"], reverse=True)[:limit]
            return {"enabled": bool(self.roots), "volumes": sorted(self.roots),
                    "streaming_mbps": self.streaming_mbps, "jobs": [_public(j) for j in jobs]}

    def act(self, jid, action):
        """cancel (stop it; the partial copy is removed, the original was never
        touched), dismiss (forget a finished one), retry (queue a failed or cancelled
        one again)."""
        waited = False
        with self._lock:
            job = next((j for j in self._jobs if j["id"] == int(jid)), None)
            if job is None:
                raise MoveError("no such move")
            if action == "cancel":
                if job["state"] == "queued":
                    waited = job["note"] == WAITS
                    self._finish(job, "cancelled")
                elif job["state"] == "running":
                    job["cancel"] = True
                else:
                    raise MoveError("it is not moving")
            elif action == "dismiss":
                if job["state"] in ("queued", "running"):
                    raise MoveError("it is still moving: stop it first")
                self._jobs.remove(job)
                self._save(force=True)
            elif action == "retry":
                if job["state"] not in ("failed", "cancelled"):
                    raise MoveError("only a failed or stopped move can go again")
            else:
                raise MoveError(f"unknown action: {action}")
        if action == "retry":                           # without the lock, like all that may ask the Trash
            got = self.enqueue(job["src"], job["dest_dir"], job["dest_name"],
                               overwrite=job.get("overwrite", False), keep=job.get("keep", False))
            if "job" in got:
                with self._lock:
                    if job in self._jobs:
                        self._jobs.remove(job)
                    self._save(force=True)
            return got
        if waited:
            self._needs_no_room(job)
        return self.view()

    def busy(self):
        with self._lock:
            return any(j["state"] in ("queued", "running") for j in self._jobs)

    def _save(self, force=False):
        now = time.time()
        if not force and now - self._saved < 3:
            return
        self._saved = now
        with self._lock:
            done = [j for j in self._jobs if j["state"] not in ("queued", "running")]
            for j in sorted(done, key=lambda j: j["finished_at"] or 0)[:-KEPT]:
                self._jobs.remove(j)
            self.store.put(JOBS_KEY, [_public(j) for j in self._jobs])

    def _finish(self, job, state, error=None, note=None):
        now = time.time()
        job.update(state=state, error=error, note=note, speed=0.0, eta=-1, updated_at=now, finished_at=now)
        job.pop("cancel", None)
        job.pop("_rate", None)
        self._save(force=True)
        name = job["dest_name"]
        vol = os.path.basename(self.volume(job["dest_dir"]) or job["dest_dir"])
        verb = "copied" if job.get("keep") else "moved"
        if state == "done":
            msg = f"{name}: {verb} to {vol}" + (f" ({note})" if note else "")
        elif state == "failed":
            msg = f"{name}: not {verb} to {vol} -- {error}"
        else:
            msg = f"{name}: {'copy' if job.get('keep') else 'move'} to {vol} stopped"
        self.store.event("move", "", msg)
        self.log("mover: " + msg)
        if state == "done" and self.nfo:
            self.nfo.mover_done(job)

    # -- the work --------------------------------------------------------------
    def run(self):
        if not _idle_disk():
            self.log("mover: could not lower its disk priority; moves run at normal priority")
        while True:
            job = self.next_job()
            if not job:
                self._wake.wait(30)
                self._wake.clear()
                continue
            try:
                self.move(job)
            except Exception as e:                         # never let the worker die
                self.log(f"mover: {job['src']}: {type(e).__name__}: {e}")
                if job["state"] == "running":
                    self._finish(job, "failed", error=f"{type(e).__name__}: {e}")

    def next_job(self):
        """The oldest that can go now, which is running from here on. One that waits for room keeps no other one."""
        with self._lock:
            queued = [j for j in sorted(self._jobs, key=lambda j: j["created_at"]) if j["state"] == "queued"]
        for job in queued:
            try:
                if job["note"] == WAITS and not self._has_room(job):
                    continue
            except Exception as e:                          # its volume is away, say: the worker goes on
                self._finish(job, "failed", error=f"{type(e).__name__}: {e}")
                continue
            with self._lock:
                if job["state"] == "queued":            # nobody stopped it meanwhile
                    job.update(state="running", note=None, updated_at=time.time())
                    self._save(force=True)
                    return job
        return None

    def _has_room(self, job):
        """Whether one that waited for the Trash fits now. When the Trash can't help after all, it has failed."""
        why = self._short(job["dest_dir"], job["bytes_total"])
        if why and not self._makes_room(job):
            with self._lock:
                if job["state"] == "queued":
                    self._finish(job, "failed", error=why)
        elif not why:
            self._needs_no_room(job)
        return not why

    def _needs_no_room(self, job):
        """The Trash deletes nothing more for it."""
        self.make_room([], 0, _title(job))

    def _makes_room(self, job):
        """Whether the Trash makes room for it, or it fits by now: the Trash says no then too. Never with the lock: the Trash has
        one of its own, and asks what moves here."""
        dest_dir, total = job["dest_dir"], job["bytes_total"]
        return self.make_room([dest_dir], total, _title(job)) or not self._short(dest_dir, total)

    def move(self, job):
        src, dest_dir, name = job["src"], job["dest_dir"], job["dest_name"]
        dest = os.path.join(dest_dir, name)
        partial = os.path.join(dest_dir, PARTIAL + name)
        try:
            if os.path.lexists(partial):                   # ours, from a move a restart cut short
                _remove(partial)
            if not os.path.lexists(src):
                raise MoveError("it is not there any more")
            want = tree(src)
            job.update(bytes_total=sum(want.values()), files_total=len(want), bytes_done=0, files_done=0)
            self._pace0 = None
            self._copy(src, partial, job)
            got = tree(partial)
            if got != want:
                short = sum(1 for k, v in want.items() if got.get(k) != v)
                raise MoveError(f"the copy did not check out ({short} of {len(want)} files differ); "
                                "the original is kept")
        except Cancelled:
            self._discard(partial)
            self._finish(job, "cancelled")
            return
        except Exception as e:
            self._discard(partial)
            self._finish(job, "failed", error=str(e) if isinstance(e, (MoveError, OSError)) else
                         f"{type(e).__name__}: {e}")
            return
        # In place: a rename on one volume, never a second copy.
        try:
            if os.path.lexists(dest):
                if not (job.get("overwrite") and os.path.isfile(dest) and os.path.isfile(partial)):
                    raise MoveError(f"{name} turned up there while copying; the original is kept")
                os.replace(partial, dest)
            else:
                os.rename(partial, dest)
        except (OSError, MoveError) as e:
            self._discard(partial)
            self._finish(job, "failed", error=str(e) if isinstance(e, MoveError) else
                         f"could not put the copy in place ({e}); the original is kept")
            return
        note = None
        if not job.get("keep"):
            try:
                if tree(src) != want:
                    note = "the original changed while it was copying, so it was kept"
                else:
                    _remove(src)
            except (OSError, MoveError) as e:
                note = f"the copy is in place, but the original could not all be deleted: {e}"
        job.update(bytes_done=job["bytes_total"], files_done=job["files_total"], percent=100.0)
        self._finish(job, "done", note=note)

    def _discard(self, partial):
        try:
            _remove(partial)
        except OSError as e:
            self.log(f"mover: could not remove {partial}: {e}")

    def _copy(self, src, dst, job):
        if not os.path.isdir(src):
            self._copy_file(src, dst, job)
            return
        os.mkdir(dst)
        for d, dirs, files in os.walk(src):
            dirs[:] = [n for n in dirs if n not in SKIP]
            rel = os.path.relpath(d, src)
            here = dst if rel == "." else os.path.join(dst, rel)
            os.makedirs(here, exist_ok=True)
            for n in files:
                self._copy_file(os.path.join(d, n), os.path.join(here, n), job)
        # Folder times last: writing into a folder changes its own.
        for d, dirs, _ in os.walk(src, topdown=False):
            dirs[:] = [n for n in dirs if n not in SKIP]
            rel = os.path.relpath(d, src)
            _copy_times(d, dst if rel == "." else os.path.join(dst, rel))

    def _copy_file(self, src, dst, job):
        with open(src, "rb") as fi, open(dst, "wb") as fo:
            while True:
                self._pace(job)
                chunk = fi.read(CHUNK)
                if not chunk:
                    break
                fo.write(chunk)
                self._progress(job, len(chunk))
            fo.flush()
            os.fsync(fo.fileno())                          # on disk before any original goes
        _copy_times(src, dst)
        job["files_done"] += 1

    def _progress(self, job, n):
        now = time.monotonic()
        job["bytes_done"] += n
        total = job["bytes_total"] or 1
        job["percent"] = round(100.0 * job["bytes_done"] / total, 1)
        rate = job.get("_rate")
        if rate is None:
            job["_rate"] = (now, job["bytes_done"] - n)
        elif now - rate[0] >= 2:
            job["speed"] = (job["bytes_done"] - rate[1]) / (now - rate[0])
            job["eta"] = int((total - job["bytes_done"]) / job["speed"]) if job["speed"] > 0 else -1
            job["_rate"] = (now, job["bytes_done"])
        job["updated_at"] = time.time()
        self._save()

    def _streaming_now(self):
        at, was = self._streams
        if time.monotonic() - at > 15:
            try:
                was = bool(self.streaming())
            except Exception:
                was = False
            self._streams = (time.monotonic(), was)
        return was

    def _pace(self, job):
        """Between chunks: stop if asked; while Plex streams, hold the copy to
        streaming_mbps (or wait it out at 0)."""
        while True:
            if job.get("cancel"):
                raise Cancelled()
            if not self._streaming_now():
                if job.get("note") == "waiting for Plex to finish streaming":
                    job["note"] = None
                self._pace0 = None
                return
            if self.streaming_mbps > 0:
                break
            job.update(note="waiting for Plex to finish streaming", speed=0.0, eta=-1)
            self._save()
            time.sleep(5)
        now = time.monotonic()
        if self._pace0 is None:
            self._pace0 = (now, job["bytes_done"])
            return
        t0, b0 = self._pace0
        due = (job["bytes_done"] - b0) / (self.streaming_mbps * 1000 ** 2)
        if due > now - t0:
            time.sleep(min(due - (now - t0), 5))
