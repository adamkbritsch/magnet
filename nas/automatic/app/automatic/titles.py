"""Every title that is on the NAS, once, for Magnet's screens. Read-only: what a screen says is worked out here, so the Mac shows it as it
is. The .nfo files say what a title is; one is read again only after the writer has changed it."""
import os
import re
import threading
from dataclasses import dataclass

from .nfo.doc import MovieDoc, NfoUnreadable
from .nfo.redo import _made_here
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
                   any(e.made_from and e.made_from.by == "visionary" or _made_here(e) for e in here))


def _home(folder):
    return VISITING if _is_automated_folder(folder.rsplit("/", 1)[0]) else STAYING


def _volume(folder):
    return "/".join(folder.split("/")[:3])


class Titles:
    def __init__(self, ctx, posters=None):
        """ctx: the .nfo files' context. posters: posters.Posters, or None without Plex."""
        self.ctx, self.store, self.posters = ctx, ctx.store, posters
        self._read, self._lock = {}, threading.Lock()       # {folder: ((mtime, size), Summary)}

    def warm(self):
        """Reads every .nfo once, so the first question doesn't wait for it."""
        try:
            self.rows()
        except Exception as e:                              # the next question tries again
            self.ctx.log(f"titles: {type(e).__name__}: {e}")

    def _summaries(self):
        """[(the index's row, its Summary)]"""
        out, items = [], self.store.nfo_items()
        with self._lock:
            for item in items:
                stamp, had = (item["mtime"], item["size"]), self._read.get(item["path"])
                if not had or had[0] != stamp:
                    try:
                        doc = self.ctx.read(item["path"])
                    except (NfoUnreadable, OSError):
                        doc = None
                    had = self._read[item["path"]] = stamp, _summary(doc, item["path"])
                out.append((item, had[1]))
            for folder in self._read.keys() - {item["path"] for item in items}:
                del self._read[folder]
        return out

    def _together(self):
        """[[(item, Summary)]]: the folders of one title. They share an id, and films their edition too."""
        by = {}                                             # {(kind, edition, id): its group}
        groups = []
        for item, s in self._summaries():
            if not s.here:
                continue
            keys, mine = [(item["kind"], s.edition, i) for i in s.ids], [(item, s)]
            for other in {id(by[k]): by[k] for k in keys if k in by}.values():
                mine += other
                groups.remove(other)
            groups.append(mine)
            by.update({(i["kind"], x.edition, one): mine for i, x in mine for one in x.ids})
        return groups

    def rows(self):
        return sorted(map(self._row, self._together()), key=lambda r: (r["title"].casefold(), r["year"] or 0, r["edition"], r["id"]))

    def _row(self, group):
        group = sorted(group, key=lambda one: (_home(one[0]["path"]) != STAYING, one[0]["path"]))
        (first, s), folders = group[0], [item["path"] for item, _ in group]
        sizes = [x.size for _, x in group if x.size is not None]
        poster, since = self.posters.of(first["kind"], [i for _, x in group for i in x.ids], s.edition) if self.posters else ("", None)
        return {"id": folders[0], "folders": folders, "kind": first["kind"], "title": s.title, "year": s.year, "edition": s.edition,
                "home": _home(folders[0]), "volume": _volume(folders[0]), "size": sum(sizes) if sizes else None,
                "made": any(x.made for _, x in group), "poster": poster, "since": since}

    # -- the room --------------------------------------------------------------------------
    def disk(self, path):
        """(its device, its size, what is free) of the disk a volume lies on."""
        here = self.ctx.paths.to_disk(path)
        st = os.statvfs(here)
        return os.stat(here).st_dev, st.f_blocks * st.f_frsize, st.f_bavail * st.f_frsize

    def room(self):
        """What fills each volume, in bytes: the films and shows that stay, those that visit, and everything else. One that can't be read is
        left out, and so is a second path to the same disk."""
        filled, seen, out = {}, set(), []
        for item, s in self._summaries():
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
            out.append({"path": path, "size": size, "free": free, **by, "other": max(0, size - free - sum(by.values()))})
        return out
