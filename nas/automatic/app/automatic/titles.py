"""Every title that is on the NAS, once, for Magnet's screens. Read-only: what a screen says is worked out here, so the Mac shows it as it
is. The .nfo files say what a title is; one is read again only after the writer has changed it."""
import datetime as dt
import json
import os
import re
import threading
import time
from collections import Counter
from dataclasses import dataclass

from .decider.goal import EPISODES, GOAL, GOALS
from .nfo.doc import MovieDoc, NfoUnreadable
from .nfo.redo import _made_here
from .nfo.units import key_parts
from .sorter import _is_automated_folder

STAYING, VISITING = "staying", "visiting"       # in the owner's own folder, or in an automated one
SHELVES = {"movie": "movies", "show": "shows"}
_FOLDER = re.compile(r"(.*?) \((\d{4})\)")


@dataclass
class Summary:
    """What the list needs of one .nfo."""
    title: str
    year: int | None = None
    edition: str = ""
    ids: tuple = ()
    size: int | None = None         # bytes; None when nobody can say
    here: bool = True               # it has a file on the NAS, or nobody can say
    made: bool = False              # made here, so no other copy is like it
    keeps: tuple = ()               # why it must stay, and until when (doc.Keep)


def _summary(doc, folder):
    """doc: None when the .nfo can't be read; then its folder says what it is."""
    if doc is None:
        m = _FOLDER.match(name := folder.rsplit("/", 1)[1])
        return Summary(m[1] if m else name, int(m[2]) if m else None)
    film = isinstance(doc, MovieDoc)
    here = [e for e in (doc.versions if film else [e for s in doc.seasons for e in s.episodes]) if e.on_nas]
    editions = {v.edition for v in doc.versions} if film else {doc.edition}
    return Summary(doc.title, doc.year, editions.pop() if len(editions) == 1 else "", tuple(f"{i.type}://{i.value}" for i in doc.ids if i.value),
                   sum({e.file: e.size or 0 for e in here}.values()), bool(here),
                   any(e.made_from and e.made_from.by == "visionary" or _made_here(e) for e in here), tuple(doc.keeps))


def _words(q):
    """A format as the owner says it: "4K Dolby Vision, WEB-DL"."""
    if not q:
        return ""
    picture = " ".join(filter(None, ("4K" if q.resolution == "2160p" else q.resolution,
                                     "Dolby Vision" if q.dv == "true" else "" if q.hdr == "none" else q.hdr)))
    return ", ".join(filter(None, (picture, "Blu-ray" if "BluRay" in q.source or "REMUX" in q.source else q.source)))


def _most(files):
    """The format most of these files' bytes have, in words."""
    by = Counter()
    for e in files:
        by[_words(e.quality)] += e.size or 0
    return by.most_common(1)[0][0] if by else ""


def _files(entries):
    """One entry for each file that is here: two episodes can share one."""
    return list({e.file: e for e in entries if e.on_nas}.values())


def _numbers(key):
    """The episodes an entry stands for: one, a range, or a day."""
    try:
        season, episodes, day = key_parts(key)
    except ValueError:
        return {key} if key else set()
    return {day} if day else {(season, n) for n in episodes}


def _home(folder):
    return VISITING if _is_automated_folder(folder.rsplit("/", 1)[0]) else STAYING


def _volume(folder):
    return "/".join(folder.split("/")[:3])


class Titles:
    def __init__(self, ctx, posters=None, mover=lambda: None, today=dt.date.today):
        """ctx: the .nfo files' context. posters: posters.Posters, or None without Plex. mover: gives the LibraryMove, or None.
        today: the owner's day."""
        self.ctx, self.store, self.posters, self.mover, self.today = ctx, ctx.store, posters, mover, today
        self._read, self._lock = {}, threading.Lock()       # {folder: ((mtime, size), Summary)}
        self._all = False                                   # every .nfo was read once

    def warm(self, wait=lambda: time.sleep(60)):
        """Reads every .nfo once; not one while somebody streams, as the volumes are spinning disks. Until it is done a question reads none."""
        told = ""
        while not self._all:
            try:
                for item in self.store.nfo_items():
                    if item["path"] in self._read:          # before it broke off
                        continue
                    while self.ctx.streaming():
                        wait()
                    self._known(item)
                self._all = True
            except Exception as e:                          # the index or the look at the streams: later it goes on from here
                if told != (told := type(e).__name__):
                    self.ctx.log(f"titles: the first read broke off and goes on later: {told}: {e}")
                wait()

    def _known(self, item):
        """The Summary of one row of the index."""
        path, stamp = item["path"], (item["mtime"], item["size"])
        with self._lock:
            had = self._read.get(path)
            if had and had[0] == stamp:
                return had[1]
            try:
                doc = self.ctx.read(path)
                if doc is None:
                    raise FileNotFoundError(path)
                s = _summary(doc, path)
            except OSError:                                 # its volume is away now: the next question looks again
                return had[1] if had else _summary(None, path)
            except Exception as e:                          # one odd .nfo is a title without details, and not the end of the list
                if not isinstance(e, NfoUnreadable):
                    self.ctx.log(f"titles: {path}: {type(e).__name__}: {e}")
                s = _summary(None, path)
            self._read[path] = stamp, s
            return s

    def _summaries(self):
        """([(the index's row, its Summary)], whether warm() still reads: then only what it has read so far)"""
        items = self.store.nfo_items()
        if not self._all:
            with self._lock:
                return [(item, self._read[item["path"]][1]) for item in items if item["path"] in self._read], True
        out = [(item, self._known(item)) for item in items]
        with self._lock:
            for folder in self._read.keys() - {item["path"] for item in items}:
                del self._read[folder]
        return out, False

    def _together(self):
        """([[(item, Summary)]], as _summaries): the folders of one title. They share an id, and films their edition too."""
        by = {}                                             # {(kind, edition, id): its group}
        groups, (known, reading) = [], self._summaries()
        for item, s in known:
            if not s.here:
                continue
            keys, mine = [(item["kind"], s.edition, i) for i in s.ids], [(item, s)]
            for other in {id(by[k]): by[k] for k in keys if k in by}.values():
                mine += other
                groups.remove(other)
            groups.append(mine)
            by.update({(i["kind"], x.edition, one): mine for i, x in mine for one in x.ids})
        return groups, reading

    def listed(self):
        """Every title by name. `reading`: more are to come, the .nfo files aren't all read yet."""
        groups, reading = self._together()
        return {"titles": sorted(map(self._row, groups), key=lambda r: (r["title"].casefold(), r["year"] or 0, r["edition"], r["id"])),
                "reading": reading}

    def _row(self, group):
        group = sorted(group, key=lambda one: (_home(one[0]["path"]) != STAYING, one[0]["path"]))
        (first, s), folders = group[0], [item["path"] for item, _ in group]
        sizes = [x.size for _, x in group if x.size is not None]
        today = self.today().isoformat()
        keep = next((k for _, x in group for k in x.keeps if not k.until or k.until >= today), None)
        plex = self.posters and (first["kind"], [i for _, x in group for i in x.ids], s.edition)
        poster, since = self.posters.of(*plex) if plex else ("", None)
        return {"id": folders[0], "folders": folders, "kind": first["kind"], "title": s.title, "year": s.year, "edition": s.edition,
                "home": _home(folders[0]), "volume": _volume(folders[0]), "size": sum(sizes) if sizes else None, "sizes": [x.size for _, x in group],
                "made": any(x.made for _, x in group), "keep": keep and {"why": keep.reason, "until": keep.until},
                "poster": poster, "since": since, "last": ((plex and self.posters.played(*plex)) or {}).get("last")}

    # -- one title -------------------------------------------------------------------------
    def page(self, folder):
        """Its row and what only its page shows, or None when the NAS has no title in that folder."""
        for item in self.store.nfo_items():
            if item["path"] == folder:
                self._known(item)                           # this one is read, also before warm() is done
        groups, reading = self._together()
        group = next((g for g in groups if any(item["path"] == folder for item, _ in g)), None)
        if group is None:
            return None
        row, docs = self._row(group), []
        for path in row["folders"]:
            try:
                docs.append(self.ctx.read(path))
            except Exception:                               # the page has less to say; _known() has told the log
                pass
        docs = [d for d in docs if d]
        films = [v for d in docs if isinstance(d, MovieDoc) for v in d.versions if v.on_nas]
        seasons = [s for d in docs if not isinstance(d, MovieDoc) for s in d.seasons]
        files = films + [e for d in docs if not isinstance(d, MovieDoc) for e in _files(e for s in d.seasons for e in s.episodes)]
        ids = [i for _, s in group for i in s.ids]
        return {**row, "format": _most(files), "versions": [{"file": v.file, "size": v.size, "format": _words(v.quality)} for v in films],
                "seasons": self._seasons(docs) if seasons else [], "next": self._next(row, seasons),
                "played": self.posters.played(row["kind"], ids, row["edition"]) if self.posters else None, "move": self._move(row),
                "reading": reading}

    @staticmethod
    def _seasons(docs):
        """Each season over all the title's folders. An episode in two of them is one episode, and both files take room."""
        by = {}
        for doc in docs:
            for s in doc.seasons:
                here, known, files = by.setdefault(s.number, (set(), set(), []))
                for e in s.episodes:
                    if e.on_nas or e.missing != "unconfirmed":
                        known |= _numbers(e.key)
                    if e.on_nas:
                        here |= _numbers(e.key)
                files += _files(s.episodes)
        return [{"number": n, "here": len(here), "of": len(known), "size": sum(e.size or 0 for e in files), "format": _most(files)}
                for n, (here, known, files) in sorted(by.items())]

    def _next(self, row, seasons):
        """The next episode to air that isn't here, from the show's kept list, or None."""
        here = set().union(*(_numbers(e.key) for s in seasons for e in s.episodes if e.on_nas))
        today, coming = self.today().isoformat(), []
        for folder in row["folders"]:
            kept = self.store.nfo_list(folder)
            for e in json.loads(kept["body"])["episodes"] if kept and kept["body"] else []:
                if e["kind"] == "regular" and e["aired"] >= today and not _numbers(e["key"]) & here:
                    coming.append((e["aired"], e["key"], e["title"]))
        return dict(zip(("aired", "key", "title"), min(coming))) if coming else None

    def _move(self, row):
        """Where the title can go, and why it can't now ("" when it can). None without the mover."""
        mover = self.mover()
        if not mover:
            return None
        to = "library" if row["home"] == VISITING else "automated"
        return {"to": to, "why": "it lies in more than one folder" if len(row["folders"]) > 1 else mover.why_not(row["id"], to)}

    # -- the room --------------------------------------------------------------------------
    def disk(self, path):
        """(its device, its size, what is free) of the disk a volume lies on."""
        here = self.ctx.paths.to_disk(path)
        st = os.statvfs(here)
        return os.stat(here).st_dev, st.f_blocks * st.f_frsize, st.f_bavail * st.f_frsize

    def room(self):
        """What fills each volume, in bytes: the films and shows that stay, those that visit, and everything else; and the owner's goal for
        it, in percent, and what the coming month's episodes will take, None until that was counted once. One that can't be read is left out, and
        so is a second path to the same disk."""
        filled, seen, out, goals, ahead = {}, set(), [], self.store.get(GOALS) or {}, self.store.get(EPISODES)
        known, reading = self._summaries()                  # what isn't read yet is among everything else
        for item, s in known:
            shelf = "visiting" if _home(item["path"]) == VISITING else SHELVES[item["kind"]]
            by = filled.setdefault(_volume(item["path"]), {})
            by[shelf] = by.get(shelf, 0) + (s.size or 0)
        for path in sorted(self.ctx.paths.relay_map):
            try:
                device, size, free = self.disk(path)
            except OSError:
                continue
            if device in seen:
                continue
            seen.add(device)
            by = {k: filled.get(path, {}).get(k, 0) for k in ("movies", "shows", "visiting")}
            out.append({"path": path, "size": size, "free": free, "goal": goals.get(path, GOAL),
                        "episodes": None if ahead is None else ahead.get(path, 0), **by,
                        "other": max(0, size - free - sum(by.values()))})
        return {"volumes": out, "reading": reading}
