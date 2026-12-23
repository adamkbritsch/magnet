"""The .nfo service: the context its runners share (W1's writer and watcher, W4's link checks
and searches), and what the /v1/nfo endpoints do."""
import importlib
import json
import os
import time
from dataclasses import dataclass, replace
from typing import Any, Callable

from . import levers, queue
from .check import META_FIRST_KEY
from .constants import NFO_MOVIE, NFO_SHOW
from .doc import MovieDoc, ShowDoc, read_doc
from .episodes import same_show
from .magnets import public_magnet
from .match import match
from .release import parse_release
from .rename import GUARD_KEY, HALTED_KEY, RENAME_KEY, STOPPED_KEY
from .watch import NfoHooks
from .writer import _all_entries, _link_units, _show_name, attention_clear, attention_post

NOTE_FIELDS = {"moved": ("from", "to"), "arrived": ("path",), "removed": ("path",),
               "expect": ("src", "dest_dir", "hash")}
PROCESS_REASONS = ("watcher", "backfill", "manual", "again")
PROCESS_MAX = 500                 # paths per /v1/nfo/process call (W2 sends batches)
WEAK_BELOW = 60
FIRST_MAX = 500                   # targets in nfo.meta.first (PUT /v1/nfo/first)
NOT_BUILT = "live search is not built on this NAS yet"


class NotBuilt(Exception):
    """W4's search module is not on this NAS yet: the live routes answer 404."""


@dataclass
class NfoContext:
    """What a runner gets. Runners read .nfo files through read() and change them only by
    queueing rows (enqueue); only W1's writer writes .nfo files."""
    store: Any                       # automatic.store.Store
    relay: Any                       # the Magnet relay client (call/enqueue/stat/...)
    qbit: Any                        # the seedbox qBittorrent client
    paths: Any                       # nfo.paths.Paths: relay <-> container <-> Sonarr paths
    roots: Callable[[], Any]         # -> nfo.paths.Roots, the library's Movies and TV roots now
    plex: Any                        # nfo.plexinfo.PlexLibrary, or None
    log: Callable[[str], None]
    streaming: Callable[[], bool]    # someone is watching on Plex now
    clock: Callable[[], float]
    torrents: Any = None             # api's Torrents (W4's metadata-only adds), or None
    sonarr: Any = None               # automatic.sonarr.Sonarr: a show title's TVDB lookup (A35), or None
    lists: Any = None                # nfo.lists.Lists: every show's episode list, or None
    bringing: Callable[[], set] | None = None    # the show folders on their way back to the NAS, or None
    sorter: Any = None               # sorter.Sorter: puts a finished torrent in a NAS file's place (nfo.redo), or None

    def read(self, target):
        """The target folder's MovieDoc or ShowDoc, or None when it has no .nfo yet.
        Raises nfo.doc.NfoUnreadable for a .nfo that can't be read (the writer reports it)."""
        host = self.paths.to_disk(target) if self.paths else target
        for name in (NFO_MOVIE, NFO_SHOW):
            p = os.path.join(host, name)
            if os.path.isfile(p):
                return read_doc(p)
        return None

    def enqueue(self, row):
        """A row from nfo.queue's builders. False when the same row is already queued."""
        return self.store.nfo_enqueue(*row)

    def attention(self, key, title, detail):
        attention_post(self.store, key, title, detail, self.clock)

    def attention_clear(self, key):
        attention_clear(self.store, key)


class Nfo:
    """What the /v1/nfo endpoints do. Everything here queues rows; only the writer writes."""

    def __init__(self, ctx, env_rename, hooks=None, series_imdb=None, checks=False):
        """checks: W4's searches and link checks run on this NAS (NFO_CHECK); without them nothing can be asked for now."""
        self.ctx, self.env_rename, self.checks = ctx, bool(env_rename), bool(checks)
        self.hooks = hooks or NfoHooks(ctx.store, ctx.roots, ctx.paths, ctx.log)
        self.series_imdb = series_imdb     # (show folder, its document) -> "tt..." from Sonarr's series record, or None
        self.renamer = None                # rename.Renamer, or None: no file can be given another name here
        self.arrivals = None               # nfo.arrivals.Arrivals, or None (NFO_ARRIVALS off): nothing arrives yet

    # -- settings ------------------------------------------------------------------------
    def settings(self):
        stored, halted = self.ctx.store.get(RENAME_KEY), self.ctx.store.get(HALTED_KEY)
        return {"rename": self.env_rename if stored is None else bool(stored), **({"halted": halted} if halted else {})}

    def set_settings(self, body):
        rename = (body or {}).get("rename")
        if not isinstance(rename, bool):
            raise ValueError("rename must be true or false")
        self.ctx.store.put(RENAME_KEY, rename)
        if rename and self.ctx.store.get(HALTED_KEY) is not None:
            self.ctx.store.put(HALTED_KEY, None)               # switched on again: the halt is over
            for key in (STOPPED_KEY, GUARD_KEY):
                self.ctx.attention_clear(key)
        return self.settings()

    def rename(self, body):
        """By hand, whether or not new films get their names: this film's files are named as their .nfo describes them,
        or with "undo" its last rename is undone (with a video's path, that file's). The library move does it, with all its checks."""
        path = str((body or {}).get("path") or "")
        if body.get("undo") is True:
            return self.renamer.undo(path)
        return {"queued": self.hooks.name(path, int(self.ctx.clock()))}

    def renames(self):
        return {**self.settings(), "jobs": self.renamer.mover.names()}

    # -- the links that gate an action (W4 reads them first) ------------------------------
    def set_first(self, targets):
        """Replaces nfo.meta.first, the targets whose links W4 checks before the rest: relay
        paths, deduplicated in order, at most FIRST_MAX. Anything else changes nothing."""
        if not isinstance(targets, list) or not all(isinstance(t, str) and t.startswith("/queue/") for t in targets):
            raise ValueError("targets must be a list of relay paths (/queue/...)")
        kept = list(dict.fromkeys(targets))[:FIRST_MAX]
        self.ctx.store.put(META_FIRST_KEY, kept)
        return {"targets": kept}

    # -- what Files and W2 tell it -------------------------------------------------------
    def notes(self, body):
        notes = (body or {}).get("notes")
        if not isinstance(notes, list):
            raise ValueError("notes must be a list")
        # The whole batch is checked first: a refused batch queues nothing.
        for n in notes:
            op = n.get("op") if isinstance(n, dict) else None
            if op not in NOTE_FIELDS:
                raise ValueError(f"unknown note op {op!r}")
            missing = [k for k in NOTE_FIELDS[op] if not isinstance(n.get(k), str) or not n.get(k)]
            if missing:
                raise ValueError(f"a {op} note needs {', '.join(missing)}")
        queued = 0
        for n in notes:
            op = n["op"]
            if op == "arrived":
                queued += self.hooks.arrived(n["path"], str(n.get("via") or "mac"), replaced=bool(n.get("replaced")))
            elif op == "moved":
                got = self.hooks.moved(n["from"], n["to"], bool(n.get("is_dir")), bool(n.get("replaced")))
                queued += got
                if not got and (self.hooks._where_any(n["from"]) or self.hooks._where_any(n["to"])):
                    self.ctx.store.event("nfo_note_unused", "", f"a move note queued nothing: {n['from']} to {n['to']}"
                                                                f" (is_dir {bool(n.get('is_dir'))})")
            elif op == "removed":
                queued += self.hooks.removed(n["path"])
            else:
                queued += self.hooks.expect(n["src"], n["dest_dir"], str(n.get("dest_name") or ""), n["hash"].lower())
        return {"queued": queued}

    def process(self, body):
        reason, paths = (body or {}).get("reason"), (body or {}).get("paths")
        if reason not in PROCESS_REASONS:
            raise ValueError(f"reason must be one of {', '.join(PROCESS_REASONS)}")
        if not isinstance(paths, list) or not all(isinstance(p, str) for p in paths):
            raise ValueError("paths must be a list of relay paths")
        if len(paths) > PROCESS_MAX:
            raise ValueError(f"at most {PROCESS_MAX} paths per call")
        return {"queued": sum(self.hooks.process(p, reason) for p in paths)}

    # -- known records (W4's import, I3) ------------------------------------------------
    def known(self, body):
        """{"rows": [...]} attaches each record to the files it is for; {"dry_run": [...]} says what that would do and
        queues nothing (a key of its own: a service that doesn't know it refuses it, and imports nothing). A record
        is found by its release name (search.known_links); by its nas_path only when no title in the library is its
        own, so a link that was refused or dropped stays so."""
        from .search import known_links
        body = body or {}
        dry = "dry_run" in body
        rows = body.get("dry_run" if dry else "rows")
        if not isinstance(rows, list):
            raise ValueError("rows must be a list")
        attached = unmatched = original = 0
        masters = index = None
        whys = {}
        for r in rows:
            got = None
            why = "file not found" if isinstance(r, dict) and r.get("made_from") else "not a record"
            if isinstance(r, dict) and r.get("infohash") and not r.get("made_from"):
                index = self._by_title() if index is None else index
                links, why = known_links(self.ctx, r, index)
                if links:
                    attached += 1
                    original += any(ln["found"]["how"] == "original-download" for _, ln in links)
                    for target, ln in links if not dry else ():
                        self.ctx.enqueue(queue.link(target, ln["covers"], ln))
                    continue
            made = r.get("made_from") if isinstance(r, dict) and isinstance(r.get("made_from"), dict) else None
            # A made_from row may have no torrent (P9): it sets the master's made_from and adds no link.
            if (made or why == "not in the library") and r.get("name") and r.get("nas_path"):
                if made and "/" not in str(r["nas_path"]):
                    # A master's file name alone: found in the index, never guessed.
                    masters = self._by_basename() if masters is None else masters
                    hits = masters.get(str(r["nas_path"]), [])
                    got = hits[0] if len(hits) == 1 else None
                else:
                    got = self._entry(str(r["nas_path"]))
            if got is not None and self._attach(r, *got, dry=dry):
                attached += 1
                continue
            unmatched += 1
            why = "no match" if got is not None else why
            whys[why] = whys.get(why, 0) + 1
        out = {"attached": attached, "unmatched": unmatched}
        return dict(out, original=original, why=whys) if dry else out

    def _read(self, target):
        try:
            return self.ctx.read(target)
        except Exception as e:
            self.ctx.log(f"nfo: cannot read {target}'s .nfo: {e}")
            return None

    def _entry(self, nas_path):
        where = self.hooks._where(nas_path)
        if where is None or where[1]:
            return None                     # outside the library, or loose (no .nfo yet)
        doc = self._read(where[0])
        rel = nas_path[len(where[0]) + 1:]
        entry = next((e for e in _all_entries(doc) if e.file == rel), None) if doc else None
        return (where[0], doc, entry) if entry else None

    def _by_title(self):
        from .search import known_index
        docs = ((i["path"], self._read(i["path"])) for i in self.ctx.store.nfo_items())
        return known_index((target, doc) for target, doc in docs if doc is not None)

    def _by_basename(self):
        out = {}
        for item in self.ctx.store.nfo_items():
            doc = self._read(item["path"])
            for e in _all_entries(doc) if doc else []:
                if e.file:
                    out.setdefault(os.path.basename(e.file), []).append((item["path"], doc, e))
        return out

    def _attach(self, r, target, doc, entry, dry=False):
        name, infohash = str(r["name"]), str(r.get("infohash") or "").lower()
        made = r.get("made_from") if isinstance(r.get("made_from"), dict) else None
        is_show = not isinstance(doc, MovieDoc)
        if made:
            mine = parse_release(str(made.get("release") or ""))
        else:
            mine = entry.quality.to_release(title=doc.title, year=None if is_show else doc.year,
                                            edition=getattr(entry, "edition", ""))
            mine = replace(mine, version=getattr(doc, "edition", ""))
        how = match(mine, parse_release(name), entry.size, None, cand_name=name)
        if how is None:
            return False
        kind, covers, _ = _link_units(name, is_show, getattr(entry, "key", ""))
        link = {"infohash": infohash, "uri": public_magnet(infohash, name, r.get("magnet"), r.get("trackers")), "name": name, "size": r.get("size"),
                "kind": kind, "covers": covers, "covers_from": "name", "status": "unchecked", "match": how,
                "found": {"how": "known-record", "at": str(r.get("first_seen") or "")}}
        if made:
            link.update(made_from={"release": str(made.get("release") or ""), "by": str(made.get("by") or "")},
                        for_file=entry.file)
        if not dry:
            self.ctx.enqueue(queue.link(target, covers, link))
        return True

    # -- the score's weak items (W2's redownload list) ----------------------------------
    def weak(self, below=WEAK_BELOW):
        return [{k: i[k] for k in ("path", "kind", "redownload", "reason")} for i in self.ctx.store.nfo_items()
                if i["redownload"] is not None and i["redownload"] < below]

    # -- the shows with missing episodes (W6; it only lists them) ------------------------
    def missing(self):
        """Every show with confirmed missing episodes, most first, and the free space where it lives. Two folders of
        one show are one row, under the name of the one that misses most."""
        store, out, free = self.ctx.store, {}, {}
        rows = [(json.loads(i["missing"] or "{}"), i) for i in store.nfo_items("show")]
        for n, i in sorted(((n, i) for n, i in rows if n.get("n")), key=lambda r: (-r[0]["n"], r[1]["path"])):
            same = next((t for t in store.nfo_ids_elsewhere(store.nfo_ids(i["path"]), i["path"]) if t in out), None)
            if same:
                for name, k in (("missing_real", "n"), ("with_links", "linked"), ("est_bytes", "bytes")):
                    out[same][name] += n[k]
                continue
            volume = next((r for r in sorted(self.ctx.paths.relay_map, key=len, reverse=True)
                           if i["path"].startswith(r.rstrip("/") + "/")), "")
            if volume not in free:
                free[volume] = self._free(volume)
            out[i["path"]] = {"show": i["path"].rsplit("/", 1)[-1], "missing_real": n["n"], "with_links": n["linked"],
                              "est_bytes": n["bytes"], "volume": volume, "volume_free_bytes": free[volume]}
        return sorted(out.values(), key=lambda m: (-m["missing_real"], m["show"]))

    # -- arrivals from Offloaded (the arrivals design) -------------------------------------
    def offloaded_last_legs(self):
        """The lever's shortlist and the Offloaded list's rows: offloaded titles on their last legs, with
        what the AI may be told of them (title, year, type, days since last play, one health word)."""
        return {"items": self.arrivals.shortlist()}

    def bring_back(self, body):
        """One pull of the way back, whoever pulls (the Offloaded-list button, the lever): an idempotent
        mark the mover watches; the grab, the placement and the settle are W9's."""
        return {"row": self.arrivals.bring_back(body)}

    def _free(self, volume):
        """The bytes free on a volume, None when it can't be read."""
        try:
            st = os.statvfs(self.ctx.paths.to_disk(volume) or "")
        except OSError:
            return None
        return st.f_bavail * st.f_frsize

    # -- a title's links, by the owner's hand (nfo.levers) --------------------------------
    def links(self, target):
        return levers.links(self.ctx, self._folder(target))

    def links_do(self, what, body):
        """find, check, look, remove, put-back, choice or list (all at once); None for anything else."""
        target, infohash, unit = body.get("target"), body.get("infohash"), str(body.get("unit") or "")
        file, ctx = str(body.get("file") or ""), self.ctx
        if what not in ("find", "check", "look", "remove", "put-back", "choice", "list"):
            return None
        target = self._folder(target)
        got = self.ctx.roots().target(f"{target}/{NFO_MOVIE}")
        if not got or got[0] != target:         # the writer takes no other folder
            raise levers.Refused("that title is not in the library folders (offloaded?): its links can't be changed yet")
        if what == "list":
            return levers.edit(ctx, target, body, checks=self.checks)
        again = what == "remove" and body.get("again") is True
        if what in ("find", "check", "look") or again:
            if not self.checks:
                raise levers.Refused("link checks are switched off")
            if again:
                return dict(levers.remove(ctx, target, infohash, again=True), ok=True)
            return levers.look(ctx, target, unit, body.get("uri"), file=file) if what == "look" else levers.ask(ctx, what, target, unit)
        if what == "remove":
            levers.remove(ctx, target, infohash)
        elif what == "put-back":
            levers.put_back(ctx, target, infohash)
        elif infohash:
            levers.use(ctx, target, unit, infohash, file=file, anyway=body.get("anyway") is True)
        else:
            levers.choose(ctx, target, unit, "", file=file)
        return {"ok": True}

    def links_seen(self, infohash):
        return levers.seen(self.ctx, infohash)

    def _folder(self, target):
        """A title's folder on a volume this NAS has."""
        target = target.rstrip("/") if isinstance(target, str) else ""
        if ".." in target.split("/") or not target or not self.ctx.paths.to_disk(target):
            raise ValueError("that is not a title's folder on the NAS")
        return target

    # -- the Mac's live searches (W4's search module, W5's queue) ------------------------
    def _search(self):
        try:
            return importlib.import_module(".search", __package__)
        except ModuleNotFoundError as e:
            if e.name != f"{__package__}.search":
                raise
            raise NotBuilt(NOT_BUILT) from None

    def live_next(self, site, limit):
        search = self._search()                     # not built on this NAS: says so, held or not
        if live_held():
            return {"items": [], "remaining": 0, "held": True}
        got = search.live_next(self.ctx.store, site, limit)
        reply = dict(got) if isinstance(got, dict) else {"items": list(got or [])}
        reply["items"] = [self._with_imdb(i) for i in reply.get("items") or []]
        return reply

    def live_result(self, body):
        return self._search().live_result(self.ctx.store, body)

    def _with_imdb(self, item):
        """The item's IMDb id, for the Mac's search: the .nfo's (Plex's guid), else Sonarr's."""
        target = item.get("nfo_target") if isinstance(item, dict) else None
        if not target or item.get("imdb"):
            return item
        doc = self._read(target)
        imdb = next((u.value for u in doc.ids if u.type == "imdb" and u.value), "") if doc else ""
        if not imdb and self.series_imdb:
            try:
                title, year = _show_name(target)
                imdb = self.series_imdb(target, doc or ShowDoc(title=title, year=year)) or ""
            except Exception as e:
                self.ctx.log(f"nfo: Sonarr's IMDb id for {target}: {e}")
        return dict(item, imdb=imdb) if imdb else item


def live_held() -> bool:
    """The Mac's live queue (W5) is served nothing until NFO_LIVE=true (the hub, 12-22: it waits for its
    fixtures and the owner's go). The checker still queues its misses, and nothing is leased meanwhile."""
    return os.environ.get("NFO_LIVE", "").strip().lower() != "true"


def sonarr_imdb(sonarr, paths, clock=time.time, ttl=600):
    """(show folder as a relay path, its document) -> Sonarr's imdbId for it, "" when it has none."""
    look = sonarr_series(sonarr, paths, clock, ttl)
    return lambda target, doc: (look(target, doc) or {}).get("imdbId") or ""


def sonarr_series(sonarr, paths, clock=time.time, ttl=600):
    """(show folder as a relay path, its document) -> Sonarr's series record for it; None when Sonarr has none there,
    or another show (same_show). The series list is read at most once every `ttl` seconds."""
    cache = {"at": None, "by": {}}

    def look(target, doc):
        if cache["at"] is None or clock() - cache["at"] > ttl:
            by = {}
            for s in sonarr.get("series") or []:
                relay = paths.from_sonarr(s.get("path") or "") if s.get("path") else None
                if relay:
                    by[relay.rstrip("/")] = s
            cache.update(at=clock(), by=by)
        s = cache["by"].get(target.rstrip("/"))
        return s if s and same_show(s, doc) else None
    return look
