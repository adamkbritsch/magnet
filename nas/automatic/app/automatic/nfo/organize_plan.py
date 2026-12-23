"""The organizer's plan for one Movies library: a "Title (Year)" folder, where it is, for every film that has none.

A film folder and a folder of film folders stay as they are. A film loose in the library, or beside film folders, gets
a folder there; a folder of several films gets one for each inside it. A film's versions, subtitles, pictures and
extras go with it, under their own names. Whatever is in doubt is held, with the reason. Nothing is touched here:
folder listings, file times and the small .idx files are all it reads."""
import hashlib
import os
import re
import time
import unicodedata
from collections import Counter
from dataclasses import asdict, dataclass, field, replace

from ..sorter import FILM_FOLDER, _is_automated_folder, film_folder
from .classify import classify, film_groups, film_key, is_film_video
from .constants import NOT_SIDECAR_PREFIXES, NOT_SIDECAR_SUFFIXES, SETTLE_S, SIDECAR_SEPS, is_extras_dir
from .release import is_visionary_master, parse_release

IDX_TRACK = re.compile(rb"(?mi)^\s*id:\s*\w")


@dataclass(frozen=True)
class Move:
    src: str
    dst: str                    # "" for a film with no name
    role: str                   # "video" or "sidecar"
    size: int
    mtime: float


@dataclass(frozen=True)
class Entry:
    """One film."""
    id: str                     # the same in every scan, for the same videos
    action: str                 # "move" or "hold"
    kind: str                   # "loose" (in the library or beside film folders) or "several" (in a folder of several)
    title: str
    year: int | None
    named_from: str             # "plex" or "name"
    folder: str                 # the film's folder, "" for a film with no name
    join: bool                  # that folder is there already
    files: tuple
    reason: str | None = None   # one of HOLD_REASONS
    detail: str = ""            # the same in words
    rating_keys: tuple = ()
    master: bool = False        # a Visionary master is among its videos

    @property
    def videos(self):
        return [m for m in self.files if m.role == "video"]

    @classmethod
    def from_json(cls, d):
        return cls(**{**d, "files": tuple(Move(**m) for m in d["files"]), "rating_keys": tuple(d["rating_keys"])})


@dataclass(frozen=True)
class Plan:
    id: str
    root: str
    built_at: float
    visionary: dict
    entries: tuple
    left: dict = field(default_factory=dict)

    @property
    def moves(self):
        return [e for e in self.entries if e.action == "move"]

    def only(self, keep, tag):
        """The plan with the entries `keep` picks, under an id of its own."""
        return replace(self, id=f"{self.id}-{tag}", entries=tuple(e for e in self.entries if keep(e)))

    def to_json(self):
        return {"id": self.id, "root": self.root, "built_at": self.built_at, "visionary": self.visionary,
                "counts": {"films_to_move": len(self.moves), "files_to_move": sum(len(e.files) for e in self.moves),
                           "held": len(self.entries) - len(self.moves)},
                "left": self.left, "entries": [asdict(e) for e in self.entries]}

    @classmethod
    def from_json(cls, d):
        return cls(d["id"], d["root"], d["built_at"], d["visionary"], tuple(map(Entry.from_json, d["entries"])), d["left"])


def folder_name(film, file_name):
    """(folder name or None, title, year, "plex" or "name"): as Plex has the film, else as its file is named."""
    if film and film.matched:
        title, year, by = film.title, film.year, "plex"
    else:
        r = parse_release(file_name)
        episode = r.season is not None or r.episodes or r.air_date or r.pack
        title, year, by = r.title or "", None if episode else r.year, "name"
    name = film_folder(title, year) if title else ""
    return name if FILM_FOLDER.match(name) and not name.startswith(".") else None, title, year, by


def _fold(name):
    return unicodedata.normalize("NFC", name).casefold()


def _shown(path):
    """A path as text for a person, whatever bytes its name has."""
    return path.encode("utf-8", "surrogateescape").decode("utf-8", "replace")


def sidecars(videos, others):
    """{video: [the other files named after it]}: after the longest video name each begins with."""
    stems, out = {}, {}
    for v in videos:
        stems.setdefault(_fold(os.path.splitext(v)[0]), v)
    for n in others:
        if n.startswith(NOT_SIDECAR_PREFIXES) or n.lower().endswith(NOT_SIDECAR_SUFFIXES):
            continue
        name = _fold(n)
        stem = next((name[:i] for i in range(len(name) - 1, 0, -1) if name[i] in SIDECAR_SEPS and name[:i] in stems), None)
        if stem:
            out.setdefault(stems[stem], []).append(n)
    return out


def find_libraries(volumes, plex_locations, tv_roots, exists=os.path.isdir):
    """Every Movies library, as relay paths: each volume's Movies folder and Plex's own. One inside another is that
    other's, and nothing under a TV library is one."""
    found = {p for p in [f"{v}/Movies" for v in volumes] + [p.rstrip("/") for p in plex_locations] if exists(p)}
    inside = lambda p, tops: any(p.startswith(t + "/") for t in tops)
    return sorted(p for p in found if not inside(p, found) and p not in tv_roots and not inside(p, tv_roots))


class _Look:
    """One folder as it is now, listed once for all the films in it."""

    def __init__(self, relay, disk, tracks):
        """tracks(path): how many subtitle tracks an .idx lists."""
        self.relay = relay
        with os.scandir(disk) as it:
            entries = sorted(it, key=lambda e: e.name)
        files = [e.name for e in entries if e.is_file()]
        self.names = {}                             # each name as compared -> as it is written
        for e in entries:
            self.names.setdefault(_fold(e.name), e.name)
        self.beside = sidecars([n for n in files if is_film_video(n)], [n for n in files if not is_film_video(n)])
        self.idx = next(filter(None, (_idx_trouble(os.path.join(disk, n), tracks) for n in files
                                      if n.lower().endswith(".idx") and not n.startswith("."))), "")


def _idx_trouble(path, tracks):
    """Why nothing in this .idx's folder may change, or ""."""
    name = _shown(os.path.basename(path))
    try:
        several = tracks(path) > 1
    except OSError:
        return f"{name} in the same folder could not be read, so it may hold several subtitle tracks"
    return (f"{name} in the same folder holds several subtitle tracks, and Plex drops one of them when anything there "
            "changes") if several else ""


class Planner:
    def __init__(self, paths, plex, visionary=None, clock=time.time, dev=lambda p: os.stat(p).st_dev):
        self.paths, self.plex, self.visionary, self.clock, self.dev = paths, plex, visionary, clock, dev
        self._tracks = {}               # (.idx file, its size, its time) -> how many subtitle tracks it lists

    # -- a whole library ---------------------------------------------------------------------
    def scan(self, root):
        root, now = root.rstrip("/"), self.clock()
        section = self.plex.section_for(self.paths.to_plex(root)) if self.plex else None
        if section:
            self.plex.films(section, fresh=True)
        entries, left = [], {"film_folders": 0, "collection_folders": 0, "listed": []}
        self._folder(root, root, entries, left)
        status = self.visionary.status() if self.visionary else {"on": False, "answered": False, "saved_at": None}
        pid = f"{int(now)}-{hashlib.sha1(root.encode()).hexdigest()[:6]}"
        return Plan(pid, root, now, status, tuple(entries), left)

    def _folder(self, folder, root, entries, left):
        disk = self._disk(folder)
        found = classify(disk, self._film_key)
        if folder != root and found.kind == "film":
            left["film_folders"] += 1
            return
        if folder != root and found.kind == "collection":
            left["collection_folders"] += 1
        kind = "several" if folder != root and found.kind == "several" else "loose"
        if kind == "several":
            left["listed"] += [{"path": _shown(f"{folder}/{n}"), "why": "extras of a film that can't be told"}
                               for n in sorted(os.listdir(disk)) if is_extras_dir(n)
                               and os.path.isdir(os.path.join(disk, n))]
        if found.groups:
            here = self._look(folder)
            films = [self._film(kind, here, [os.path.basename(p) for p in g]) for g in found.groups]
            unclear = [m.src for e in films for m in e.files if _shown(m.src) != m.src]
            if unclear:                             # the plan could not even be written down for the Mac
                left["listed"] += [{"path": _shown(p), "why": "its name is not text"} for p in unclear]
                films = [e for e in films if not any(m.src in unclear for m in e.files)]
            names = Counter(_fold(e.folder) for e in films if e.folder)
            entries += [self._judged(e, here, shared=names[_fold(e.folder)] > 1) for e in films]
        for sub in found.subfolders:
            self._folder(f"{folder}/{os.path.basename(sub)}", root, entries, left)

    def _disk(self, relay):
        return self.paths.to_disk(relay) or ""

    def _look(self, relay):
        return _Look(relay, self._disk(relay), self._idx_tracks)

    def _idx_tracks(self, path):
        st = os.stat(path)
        key = (path, st.st_size, st.st_mtime)
        if key not in self._tracks:
            with open(path, "rb") as f:
                self._tracks[key] = len(IDX_TRACK.findall(f.read()))
        return self._tracks[key]

    def _film_key(self, disk_path):
        return self.plex.film_key_for(self.paths.from_disk(disk_path)) if self.plex else None

    # -- one film ----------------------------------------------------------------------------
    def _files(self, here, videos, folder):
        """The film's videos, then whatever in the same folder is named after one of them, as they are now."""
        out = []
        for role, names in (("video", videos), ("sidecar", [n for v in videos for n in here.beside.get(v, [])])):
            for n in names:
                st = os.stat(self._disk(f"{here.relay}/{n}"))
                out.append(Move(f"{here.relay}/{n}", f"{folder}/{n}" if folder else "", role, st.st_size, st.st_mtime))
        return tuple(out)

    def _film(self, kind, here, videos):
        films = [f for f in (self.plex.film_for(f"{here.relay}/{v}") for v in videos) if f] if self.plex else []
        known = next((f for f in films if f.matched), None)
        name, title, year, by = folder_name(known, videos[0])
        folder = f"{here.relay}/{name}" if name else ""
        own = "\n".join(f"{here.relay}/{v}" for v in sorted(videos)).encode("utf-8", "surrogateescape")
        eid = hashlib.sha1(own).hexdigest()[:12]
        return Entry(id=eid, action="move", kind=kind, title=title or os.path.splitext(videos[0])[0], year=year,
                     named_from=by, folder=folder, join=False, files=self._files(here, videos, folder),
                     rating_keys=tuple(dict.fromkeys(f.rating_key for f in films)),
                     master=any(is_visionary_master(v) for v in videos))

    def recheck(self, entry):
        """The film as it is now, just before it moves into the folder that was planned: a "move" entry, or a held
        one when something came between."""
        for m in entry.files:
            name = os.path.basename(m.src)
            try:
                st = os.stat(self._disk(m.src))
            except OSError:
                return self._hold(entry, "gone", f"{name} is no longer there")
            if (st.st_size, st.st_mtime) != (m.size, m.mtime):
                return self._hold(entry, "changed", f"{name} changed since the plan was made")
        here = self._look(os.path.dirname(entry.files[0].src))
        videos = [os.path.basename(m.src) for m in entry.videos]
        return self._judged(replace(entry, files=self._files(here, videos, entry.folder)), here)

    def in_use(self, folder, files):
        """(reason, in words) why these files stay where they are for now, or None. files: [(path, when it changed)]."""
        changed = {os.path.basename(p): at for p, at in files}
        why = self.visionary.busy(folder, changed) if self.visionary else ""
        if why:
            return "visionary-busy", why
        new = next((n for n, at in changed.items() if abs(self.clock() - at) < SETTLE_S), None)
        return ("recent", f"{new} changed in the last {SETTLE_S // 60} minutes") if new else None

    @staticmethod
    def _hold(entry, reason, detail):
        return replace(entry, action="hold", reason=reason, detail=detail)

    def _judged(self, entry, here, shared=False):
        """The entry as it goes ahead (into the folder that is there, if it is the same film's), or held."""
        there = here.names.get(_fold(os.path.basename(entry.folder))) if entry.folder else None
        if there:                                   # under its own name, in whatever case
            folder = f"{here.relay}/{there}"
            entry = replace(entry, folder=folder, files=tuple(replace(m, dst=f"{folder}/{os.path.basename(m.dst)}")
                                                              for m in entry.files))
        held = self._why(entry, here, bool(there), shared)
        return self._hold(entry, *held) if held else replace(entry, action="move", join=bool(there), reason=None,
                                                             detail="")

    def _why(self, entry, here, there, shared):
        name = os.path.basename(entry.folder)
        if entry.master and any(_is_automated_folder(p) for p in entry.files[0].src.split("/")[:-1]):
            return "visionary-master", "it is a Visionary master, and masters stay out of the automated folders"
        used = self.in_use(entry.folder or here.relay, [(m.src, m.mtime) for m in entry.files])
        if used:
            return used
        idx = here.idx or (self._look(entry.folder).idx if there and os.path.isdir(self._disk(entry.folder)) else "")
        if idx:
            return "two-track-idx", idx
        if not name:
            return "unidentified", "it can't be told which film this is"
        said = next((y for y in (parse_release(os.path.basename(m.src)).year for m in entry.videos) if y), None)
        if entry.year and said and said != entry.year:
            return "year-mismatch", f"its name says {said}, and Plex says {entry.year}"
        if shared:
            return "name-shared", f"two films here would both be {name}"
        if there and not self._same_film(entry):
            return "folder-taken", f"{name} is already there, and it is not only this film's"
        for m in entry.files:
            if os.path.lexists(self._disk(m.dst)):
                return "target-exists", f"{os.path.basename(m.dst)} is already in {name}"
        if any(self.dev(self._disk(m.src)) != self.dev(self._disk(here.relay)) for m in entry.files):
            return "other-volume", "it is on another drive than its folder"
        own = os.path.basename(here.relay)
        if _fold(name) == _fold(own) or film_key(own)[1] and film_key(own) == film_key(name):
            return "same-name-parent", f"it is already in {own}, beside another folder with videos"
        return None

    def _same_film(self, entry):
        """Whether the folder that is there holds this film and no other, or no video at all."""
        folder = self._disk(entry.folder)
        try:
            inside = classify(folder, self._film_key)
        except OSError:
            return False                                # a file can have that name
        if inside.kind == "empty":
            return True
        videos = [p for g in inside.groups for p in g] + [self._disk(m.src) for m in entry.videos]
        return inside.kind == "film" and len(film_groups(videos, self._film_key)) == 1
