"""Where the .nfo queue's rows come from: the hooks in the sorter, the Sonarr import check, the
mover and the season tidy; the relay watcher (copies Files made); and the sweep that finds what
nothing reported. All of them only queue rows. The writer (writer.py) is the one that acts."""
import functools
import os
import threading
import time

from . import queue
from .archive import Archive
from .constants import NFO_MOVIE, NFO_SHOW, SAMPLE, VIDEO_EXTS, is_extra_video, is_extras_dir, is_hidden
from .doc import NfoUnreadable, MovieDoc, read_doc
from .release import parse_release
from .writer import WRITER_AT, attention_clear, attention_post

RELAY_SEEN_KEPT = 2000
WRITER_LATE_S, WRITER_KEY = 30 * 60, "nfo-writer-stuck"
GONE_MAX, GONE_KEY = 10, "nfo-folders-gone"      # more folders than this gone in one sweep wait for a week
GONE_WAIT_S, GONE_SINCE_KEY = 7 * 86400, "nfo.gone_since"
WORKER = "/.magnet-worker"
FINISHED = ("done", "failed", "cancelled", "stopped")


def _base(path):
    return path.rstrip("/").rsplit("/", 1)[-1]


def _parent(path):
    return path.rstrip("/").rsplit("/", 1)[0]


def _guarded(default):
    """A hook never breaks the sorter, the API, the mover or the season tidy that calls it: a
    failure is logged, and the caller gets `default()`."""
    def wrap(fn):
        @functools.wraps(fn)
        def call(self, *args, **kwargs):
            try:
                return fn(self, *args, **kwargs)
            except Exception as e:
                self.log(f"nfo: the {fn.__name__} hook failed: {type(e).__name__}: {e}")
                return default()
        return call
    return wrap


class NfoHooks:
    """The one call each existing hook makes."""

    def __init__(self, store, roots, paths, log):
        self.store, self.roots, self.paths, self.log = store, roots, paths, log
        self._films = {}                        # {a film's folder: (its movie.nfo's mtime, the film)}

    # -- the pieces --------------------------------------------------------------------------
    def _host(self, relay):
        return self.paths.to_disk(relay) if self.paths else relay

    def _relay(self, host):
        return self.paths.from_disk(host) if self.paths else host

    def _where(self, relay_file):
        """(target, loose) for a file, or None when it is outside every library root."""
        got = self.roots().target(relay_file)
        if got:
            return got[0], False
        parent = _parent(relay_file)
        if parent in self.roots().movies:
            return parent, True                 # a loose movie: it waits for W2's sweep to folder it
        return None

    @_guarded(list)
    def videos(self, relay_top):
        """[(relay file, size, mtime)] for the video files at or under a relay path (no samples)."""
        if not relay_top or WORKER in relay_top:
            return []
        host = self._host(relay_top)
        if not host or not os.path.exists(host):
            return []
        if os.path.isfile(host):
            found = [(relay_top, host)] if host.lower().endswith(VIDEO_EXTS) and not SAMPLE.search(
                _base(relay_top)) and not is_hidden(relay_top) else []
        else:
            found = []
            for here, dirs, files in os.walk(host):
                dirs[:] = sorted(d for d in dirs if not d.startswith("."))
                for f in sorted(files):
                    if f.lower().endswith(VIDEO_EXTS) and not SAMPLE.search(f) and not is_hidden(f):
                        full = os.path.join(here, f)
                        found.append((relay_top.rstrip("/") + "/" + os.path.relpath(full, host), full))
        out = []
        for relay, full in found:
            st = os.stat(full)
            out.append((relay, st.st_size, int(st.st_mtime)))
        return out

    def _size_time(self, relay_file):
        """(size, mtime) of a file; (0, 0) when it isn't there, or is a folder."""
        try:
            host = self._host(relay_file)
            st = os.stat(host) if host and os.path.isfile(host) else None
        except OSError:
            st = None
        return (st.st_size, int(st.st_mtime)) if st else (0, 0)

    def _arrival(self, relay_file, size, mtime, via, infohash="", magnet="", release="", replaced=False):
        where = self._where(relay_file)
        if where is None:
            return False
        target, loose = where
        row = queue.arrival(target, relay_file, infohash, magnet, release, via, replaced=replaced, size=size,
                            mtime=mtime, loose=loose)
        if self.store.nfo_enqueue(*row):
            return True
        # Seen before (the sorter, the relay and a Mac note all report one copy): one row,
        # which gains the magnet if this report is the one that knows it.
        return self.store.nfo_add_magnet(*row)

    @_guarded(lambda: None)
    def film(self, folder):
        """(title, year) of the film whose folder this is, by its movie.nfo; None without one that can be read."""
        path = os.path.join(self._host(folder) or "", NFO_MOVIE)
        try:
            at = os.stat(path).st_mtime_ns
            if self._films.get(folder, (None,))[0] != at:
                doc = read_doc(path)
                self._films[folder] = at, ((doc.title, doc.year) if doc.title else None)
            return self._films[folder][1]
        except (FileNotFoundError, NfoUnreadable):
            return None

    # -- the hooks ---------------------------------------------------------------------------
    @_guarded(int)
    def arrived(self, relay_path, via, infohash="", magnet="", release="", replaced=False):
        """A file or folder that landed in the library. Returns how many files were queued."""
        return sum(self._arrival(f, size, mtime, via, infohash, magnet, release, replaced)
                   for f, size, mtime in self.videos(relay_path))

    @_guarded(lambda: None)
    def sorter_done(self, t, jobs, replaced):
        """The sorter's copy is done; the torrent is still on the seedbox."""
        for j in jobs:
            dest = j.get("dest_dir", "").rstrip("/") + "/" + (j.get("dest_name") or _base(j.get("src", "")))
            self.arrived(dest, "sorter", infohash=t.get("hash", ""), magnet=t.get("magnet_uri", ""),
                         release=t.get("name", ""), replaced=replaced)

    @_guarded(lambda: None)
    def sonarr_done(self, infohash, sonarr_paths):
        """Sonarr imported these (its own paths). The torrent is still in qBittorrent, so the
        writer reads its magnet there."""
        for p in sonarr_paths:
            relay = self.paths.from_sonarr(p) if self.paths else None
            if not relay:
                continue
            self._arrival(relay, *self._size_time(relay), "sonarr", infohash=infohash)

    @_guarded(lambda: None)
    def mover_done(self, job):
        """A NAS move or copy finished (the mover's own paths)."""
        src = self._relay(job.get("src", ""))
        dest = self._relay(os.path.join(job.get("dest_dir", ""), job.get("dest_name") or _base(job.get("src", ""))))
        if not src or not dest:
            return
        if job.get("keep"):
            self.arrived(dest, "mover")         # a copy: the original stays where it was
            return
        self._moved(src, dest, bool(job.get("is_dir")))

    @_guarded(lambda: None)
    def season_moved(self, moves):
        """The season tidy moved these files inside a show folder (its own paths)."""
        for old, new in moves:
            src, dest = self._relay(old), self._relay(new)
            if src and dest:
                self._moved(src, dest, False)

    def _moved(self, src, dest, is_dir, replaced=False, at=0):
        src, dest = src.rstrip("/"), dest.rstrip("/")
        if not is_dir and os.path.isdir(self._host(dest) or ""):
            is_dir = True                        # a folder whose note doesn't say so (Magnet's MCP move tool)
        whole = self.roots().target(src + "/" + NFO_MOVIE)
        if is_dir and whole and whole[0] == src:
            target = src                         # a whole .nfo folder: the writer moves its index
        else:
            to, frm = self._where(dest), self._where(src)
            have = next((w for w in (to, frm) if w and not w[1]), to or frm)
            if have is None:
                return 0
            target = have[0]
        # The same move of another file, or made again after one back, is a new row; noted twice it stays one.
        size, mtime = self._size_time(dest)
        row = queue.moved(target, src, dest, is_dir, replaced=replaced, size=size, mtime=int(at) or self.store.nfo_moved(dest, src) or mtime)
        new = self.store.nfo_enqueue(*row)
        if new and target == src:
            self.store.nfo_ahead(*row[:3])       # else the rows before it look for their files in the old folder
        return int(bool(new))

    @_guarded(int)
    def folder_moved(self, src, dest, at):
        """The library move put a whole folder somewhere else, when asked at `at` (so the same move, made again
        some day, is a new row)."""
        return self._moved(src, dest, True, at=at)

    @_guarded(int)
    def files_named(self, folder, names, at):
        """The library move gave files in a film's folder the names made from their entries, when asked at `at`."""
        n = 0
        for old, new in names.items():
            row = queue.moved(folder, f"{folder}/{old}", f"{folder}/{new}", False, mtime=int(at), named=True)
            if self.store.nfo_enqueue(*row):
                self.store.nfo_ahead(*row[:3])   # else a row before it looks for the old name
                n += 1
        return n

    @_guarded(int)
    def moved(self, src, dest, is_dir, replaced=False):
        """Files moved or renamed this (a Mac note). Returns how many rows were queued."""
        return self._moved(src, dest, is_dir, replaced)

    def _where_any(self, relay_path):
        """_where for a file, or for a folder (the .nfo folder it is, or is inside)."""
        path = relay_path.rstrip("/")
        return self._where(path) if path.lower().endswith(VIDEO_EXTS) else self._where(path + "/" + NFO_MOVIE)

    @_guarded(int)
    def removed(self, relay_path):
        """Files deleted this file or folder (a Mac note). Its entries go from their .nfo; a .nfo
        folder that went with it leaves the index, since no .nfo is left to write."""
        path, n = relay_path.rstrip("/"), 0
        for item in self.store.nfo_items():
            folder = item["path"]
            if (folder == path or folder.startswith(path + "/")) and not os.path.isdir(self._host(folder) or ""):
                self.store.nfo_gone(folder)
                n += 1
        where = self._where_any(path)
        if where and os.path.isdir(self._host(where[0]) or ""):
            n += int(bool(self.store.nfo_enqueue(*queue.removed(where[0], path, loose=where[1]))))
        return n

    @_guarded(int)
    def returned(self, folder, at):
        """A folder is back out of the Trash, asked for at `at`, with the .nfo it left with: that is read and listed again."""
        n = 0
        for name in (NFO_MOVIE, NFO_SHOW):
            path = os.path.join(self._host(folder) or "", name)
            if os.path.isfile(path):
                n += int(bool(self.store.nfo_enqueue(*queue.reread(folder, f"{folder}/{name}", os.stat(path).st_size,
                                                                   int(at)))))
        return n

    @_guarded(int)
    def expect(self, src, dest_dir, dest_name, infohash):
        """A copy from the seedbox is on its way (a Mac note): its torrent, for when it lands."""
        dest = dest_dir.rstrip("/") + "/" + (dest_name or _base(src))
        where = self._where_any(dest)
        if where is None:
            return 0
        return int(bool(self.store.nfo_enqueue(*queue.expect(where[0], src, dest_dir, dest_name, infohash))))

    def name(self, relay_path, stamp):
        """The owner wants this film's files, or this one, named as their .nfo describes them. Returns how many wait."""
        found = [f for f, _, _ in self.videos(str(relay_path or "").rstrip("/"))]
        rows = [queue.name(_parent(f), f, stamp) for f in found if self.roots().target(f) == (_parent(f), "movie")]
        if not rows:
            raise ValueError("path must be a film's folder in the library, or a video in it")
        return sum(int(bool(self.store.nfo_enqueue(*row))) for row in rows)

    @_guarded(int)
    def process(self, relay_path, reason):
        """Describe these files again (W2's watcher and backfill, or by hand). By hand that is each time it is asked,
        unless it still waits, and the links stay as they are."""
        n = 0
        for f, size, mtime in self.videos(relay_path):
            where = self._where(f)
            if where:
                row = (queue.again(where[0], f, size, mtime, loose=where[1]) if reason == "again"
                       else queue.process(where[0], f, reason, size, mtime, loose=where[1]))
                n += int(bool(self.store.nfo_enqueue(*row, over=reason == queue.MANUAL)))
        return n


class RelayWatch:
    """Copies Files made with the relay, seen when they finish (every minute)."""

    def __init__(self, store, relay, roots, finder, log, *, hooks):
        self.store, self.relay, self.roots, self.finder, self.log = store, relay, roots, finder, log
        self.hooks = hooks

    def tick(self):
        try:
            page = self.relay.call("GET", "v1/jobs") or {}
        except Exception as e:
            self.log(f"nfo: relay jobs not answering: {e}")
            return 0
        seen = list(self.store.get("nfo.relay_seen", []) or [])
        known = set(seen)
        queued = 0
        for job in sorted(page.get("recent") or [], key=lambda j: j.get("id") or 0):
            jid = job.get("id")
            if jid in known or job.get("state") not in FINISHED:
                continue
            seen.append(jid)
            known.add(jid)
            if job.get("state") != "done":
                continue
            dest = (job.get("dest_dir") or "").rstrip("/") + "/" + (job.get("dest_name") or _base(job.get("src", "")))
            if not any(dest == r or dest.startswith(r + "/") for r in self.roots().movies + self.roots().tv):
                continue
            src = job.get("src") or ""
            t = (self.finder(src) or {}) if src.startswith("/seedbox/") and WORKER not in src else {}
            # A done record keeps no sign of a finished replace (replace_path stays only when the
            # old item was kept). Nothing reads the flag yet: a replaced file is a new row anyway.
            queued += self.hooks.arrived(dest, "relay", infohash=t.get("hash", ""), magnet=t.get("magnet_uri", ""),
                                         release=t.get("name", ""), replaced=bool(job.get("replace")))
        self.store.put("nfo.relay_seen", seen[-RELAY_SEEN_KEPT:])
        return queued


class Sweep:
    """Every few hours, what nothing reported: files with no entry, entries whose file went,
    .nfo files edited by hand, and names that disagree with their entry. Folder listings only;
    a video file is never read."""

    def __init__(self, store, roots, streaming, log, every_hours=6, paths=None, clock=time.time):
        self.store, self.roots, self.streaming, self.log = store, roots, streaming, log
        self.every, self.paths, self.clock = every_hours * 3600, paths, clock

    def _host(self, relay):
        return self.paths.to_disk(relay) if self.paths else relay

    def tick(self):
        now = self.clock()
        if now - (self.store.get("nfo.sweep_at", 0) or 0) < self.every:
            return 0
        if self.streaming():
            return 0                            # deferred, not skipped: the next tick tries again
        n, gone, empty = 0, [], []
        roots = self.roots()
        for root, kind in [(m, "movie") for m in roots.movies] + [(t, "show") for t in roots.tv]:
            host = self._host(root)
            if not host or not os.path.isdir(host):
                continue
            targets = self._targets(host, kind)
            for rel in targets:
                n += self._folder(f"{root}/{rel}", kind)
            if not targets:
                empty.append(root.rstrip("/") + "/")
            gone += [i["path"] for i in self.store.nfo_items() if i["path"].startswith(root.rstrip("/") + "/")
                     and not os.path.isdir(self._host(i["path"]) or "")]
        self._drop_gone(gone, empty, now)
        self.store.put("nfo.sweep_at", now)
        return n

    def _drop_gone(self, gone, empty, now):
        """Folders under a mounted root that are no longer there leave the index. Many at once can be a drive that
        died or a wrong mount, not a clean-out: that is reported, and each leaves once it has been gone for a week
        beside folders that are there. Under a root with nothing in it (`empty`) they stay."""
        since, left = {}, gone
        if len(gone) > GONE_MAX:
            before = self.store.get(GONE_SINCE_KEY) or {}
            since = {p: before.get(p, now) for p in gone if not p.startswith(tuple(empty))}
            left = [p for p, at in since.items() if now - at >= GONE_WAIT_S]
        self.store.put(GONE_SINCE_KEY, since)
        for path in left:
            self.store.nfo_gone(path)
        if len(gone) <= GONE_MAX:
            attention_clear(self.store, GONE_KEY)
            return
        title = f"{len(gone)} film and show folders are gone"
        posted = (self.store.get("attention.posted") or {}).get(GONE_KEY)
        if not posted or posted["title"] != title:
            attention_post(self.store, GONE_KEY, title,
                           "Magnet keeps their entries for a week, in case a drive is away, and their links for good. "
                           f"Among them: {', '.join(gone[:5])}",
                           self.clock)

    @staticmethod
    def _targets(host, kind):
        """Relative folders to compare. TV: each show folder. Movies: every folder that holds a
        video itself, at any depth (film folders inside collection folders), extras aside."""
        with os.scandir(host) as it:
            top = sorted(e.name for e in it if e.is_dir() and not e.name.startswith("."))
        if kind == "show":
            return top
        out = []
        for here, dirs, files in os.walk(host):
            dirs[:] = sorted(d for d in dirs if not d.startswith(".") and not is_extras_dir(d))
            if here != host and any(f.lower().endswith(VIDEO_EXTS) for f in files):
                out.append(os.path.relpath(here, host))
        return sorted(out)

    def _files(self, host, kind):
        """{relative path: (size, mtime)} of the video files a folder's .nfo describes."""
        out = {}
        for here, dirs, files in os.walk(host):
            dirs[:] = sorted(d for d in dirs if not d.startswith("."))
            if kind == "movie" and here != host:
                continue                        # a movie's versions sit in its own folder
            for f in files:
                if f.lower().endswith(VIDEO_EXTS) and not (SAMPLE.search(f) or is_hidden(f)
                                                           or kind == "movie" and is_extra_video(f)):
                    st = os.stat(os.path.join(here, f))
                    out[os.path.relpath(os.path.join(here, f), host)] = (st.st_size, int(st.st_mtime))
        return out

    def _folder(self, target, kind):
        host = self._host(target)
        nfo = os.path.join(host, NFO_SHOW if kind == "show" else NFO_MOVIE)
        try:
            doc = read_doc(nfo)
        except NfoUnreadable:
            return 0                            # the writer reports it; nothing to compare with
        files = self._files(host, kind)
        entries = {}
        if doc is not None:
            if isinstance(doc, MovieDoc):
                entries = {v.file: v for v in doc.versions}
            else:
                entries = {e.file: e for s in doc.seasons for e in s.episodes if e.on_nas and e.file}
                entries.update({e.file: e for e in doc.extras if e.file})
        n = 0
        strays = {rel: v for rel, v in files.items() if rel not in entries}
        gone = sorted(set(entries) - set(files))
        # A file renamed behind the service's back (the old renamers, a hand rename): one entry
        # gone and one stray of the same size in the same folder is that file, and its entry
        # (and links) follow it. Two of a size are left to removed + process.
        for old in list(gone):
            size = getattr(entries[old], "size", None)
            same = [r for r, (sz, _) in strays.items() if size and sz == size]
            if len(same) == 1 and sum(1 for g in gone if getattr(entries[g], "size", None) == size) == 1:
                new = same[0]
                n += self.store.nfo_enqueue(*queue.moved(target, f"{target}/{old}", f"{target}/{new}", False,
                                                         size=strays[new][0], mtime=strays[new][1]))
                gone.remove(old)
                del strays[new]
                files.pop(new)
        for rel, (size, mtime) in sorted(files.items()):
            if rel not in entries:
                n += self.store.nfo_enqueue(*queue.process(target, f"{target}/{rel}", "sweep", size=size,
                                                           mtime=mtime))
            elif kind == "movie":
                self._compare(target, rel, entries[rel])
        for rel in gone:
            n += self.store.nfo_enqueue(*queue.removed(target, f"{target}/{rel}"))
        if doc is not None:
            st = os.stat(nfo)
            item = self.store.nfo_item(target)
            if item is None or item["size"] != st.st_size or abs((item["mtime"] or 0) - st.st_mtime) > 1e-6:
                n += self.store.nfo_enqueue(*queue.reread(target, f"{target}/{os.path.basename(nfo)}",
                                                          size=st.st_size, mtime=int(st.st_mtime)))
        return n

    def _compare(self, target, rel, entry):
        """A movie name whose own words disagree with its entry: reported, never renamed here."""
        r = parse_release(os.path.basename(rel))
        q = entry.quality
        said = {"resolution": r.resolution or "", "source": r.source or "", "codec": r.codec or "",
                "audio": r.audio or ""}
        off = [k for k, v in said.items() if v and getattr(q, k) and getattr(q, k) != v]
        if off:
            self.store.event("nfo_mismatch", "", f"{target}/{rel}: the name says "
                                                 + ", ".join(f"{k} {said[k]}" for k in off)
                                                 + "; the .nfo says " + ", ".join(getattr(q, k) for k in off))


class WriterWatch:
    """Reports a writer that has finished no tick for 30 minutes, and clears that when it does."""

    def __init__(self, store, clock=time.time):
        self.store, self.clock, self.started = store, clock, clock()

    def tick(self):
        late = self.clock() - max(self.started, self.store.get(WRITER_AT, 0)) > WRITER_LATE_S
        posted = WRITER_KEY in (self.store.get("attention.posted") or {})
        if late and not posted:
            attention_post(self.store, WRITER_KEY, "Magnet's .nfo writer is stuck",
                           "It has not finished a round for 30 minutes. New files get no .nfo until it does.", self.clock)
        elif posted and not late:
            attention_clear(self.store, WRITER_KEY)


def watch_run(ctx, finder=None, interval=60, stop=None, archive_dir=None):
    """The `nfo-watch` thread: the relay watcher every minute, the sweep when it is due.
    `finder` is the sorter's torrent_for (a seedbox path to its torrent); `stop` ends the loop."""
    stop = stop or threading.Event()
    hooks = NfoHooks(ctx.store, ctx.roots, ctx.paths, ctx.log)
    relay = RelayWatch(ctx.store, ctx.relay, ctx.roots, finder or (lambda src: None), ctx.log, hooks=hooks)
    sweep = Sweep(ctx.store, ctx.roots, ctx.streaming, ctx.log, paths=ctx.paths, clock=ctx.clock)
    parts = [WriterWatch(ctx.store, ctx.clock), relay, sweep]
    if archive_dir:
        parts.append(Archive(ctx.store, ctx.paths, ctx.streaming, archive_dir, ctx.log, clock=ctx.clock))
    while True:
        for part in parts:
            try:
                part.tick()
            except Exception as e:              # one bad pass must not end the thread
                ctx.log(f"nfo: {type(part).__name__} failed: {e}")
        if stop.wait(interval):
            return
