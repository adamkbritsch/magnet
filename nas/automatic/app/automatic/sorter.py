"""Categories: a finished torrent goes to the NAS folder its category names.

A category here is a qBittorrent category on the seedbox, kept in step both ways with
Magnet's Settings (made or deleted on either side, it is on both), with NAS folders and a choice of whether the torrent leaves the
seedbox once its copy is on the NAS. Two are built in and sort themselves:

  TV      only the episode files (and subtitles named after them) go, each into its
          show's season folder, on whichever volume already has the show; a show the
          library does not have yet gets a new folder on the TV folder with the most
          free space. Season folders are found the way Plex reads them, and a new one
          is named like the show's others. Files asks the same thing for a NAS or Mac
          item given TV (`place`).
  Movies  only the movie file (and subtitles named after it) goes, to whichever of
          its folders has the most free space.

movies-automated and tv-automated are built in too, each with folders of its own (every
volume's folder of that name, at first): what goes there is decided elsewhere, never by a
torrent's name or Automatic's grabs, and a Visionary master never does. Until then they
sort like Movies and TV, which never use their folders.

Any other category copies the torrent as it is into whichever of its folders has the
most free space. Every category gets the gate's program check as soon as qBittorrent knows a
torrent's files: one carrying an executable is stopped and held on the seedbox for review
(Magnet asks: approve it, or find a replacement automatically). A category can turn the
check off; it then copies the whole download as it is, folder and all, TV and Movies included. No folder is filled past FLOOR_BYTES of free space; a torrent with
nowhere to go waits, and says so.

A category is also a place on the seedbox: qBittorrent's automatic management keeps each
category's torrents in a folder of that name under its downloads folder, so giving a
torrent a category moves it there, and Files tags a row by the folder it is in.

TV and movies are also assigned by themselves: a torrent added to the seedbox after the
sorter first ran, with no category, is looked at by name -- an episode or season marker
makes it TV, a year with a quality or source tag makes it a movie. Anything else is
left for you to give a category to, in qBittorrent. Torrents that were already on the
seedbox are never swept up, and Automatic's own category is never touched.

Every copy is a job on the Files relay -- Magnet's own transfer engine, visible in Files
-> Transfers -- and file names are kept as they come. TV and movies pass the same file
check the gate makes before anything is copied.
"""

import base64
import json
import os
import re
import threading
import time
import uuid
import urllib.error
import urllib.parse
import urllib.request

from . import qbstate, rules
from .plexmatch import MatchUnavailable
from .qbit import AuthRejected, UpstreamError
from .nfo.constants import CHECK_CATEGORY, EXTRA_NAME, SAMPLE, is_extras_dir
from .nfo.release import is_visionary_master
from .seasons import PADDED, VIDEO, season_of_dir, standard_name
from .sonarr import SonarrError

FLOOR_BYTES = 50 * 1000 ** 3     # 50 GB, as Finder counts
TV, MOVIES, CUSTOM = "tv", "movies", "custom"
SUBTITLES = (".srt", ".ass", ".ssa", ".sub", ".idx", ".vtt", ".sup")
EPISODE = re.compile(r"(?i)(?:^|[^a-z0-9])s(\d{1,2})[ ._-]?e(\d{1,3})(?:[^0-9]|$)|(?:^|[^0-9])(\d{1,2})x(\d{2,3})(?:[^0-9]|$)")
SEASON = re.compile(r"(?i)(?:^|[^a-z0-9])(?:s(\d{1,2})(?![ ._-]?e\d)(?:[^a-z0-9]|$)|season[ ._-]?(\d{1,2})(?!\d))")
YEAR = re.compile(r"(?:^|[^0-9])((?:19|20)\d{2})(?:[^0-9]|$)")
QUALITY = re.compile(r"(?i)\b(?:480p|576p|720p|1080p|2160p|4k|uhd|blu-?ray|bdrip|brrip|web-?dl|webrip|web|hdrip|"
                     r"dvdrip|remux|hdr|x264|x265|h\.?264|h\.?265|hevc)\b")
# Extras that come with a show (is_extras_dir, EXTRA_NAME, SAMPLE: nfo/constants.py) are never episodes.
# qBittorrent's name for a file it has not finished ("Append .!qB extension").
UNFINISHED = re.compile(r"(?i)\.!qb$")
HASH = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")


class RelayError(Exception):
    pass


class Relay:
    """The Files relay on the NAS: what Magnet's Files pane transfers with."""

    def __init__(self, base, token, timeout=60):
        self.base = base.rstrip("/")
        self.token = token
        self.timeout = timeout

    def call(self, method, path, params=None, body=None):
        url = f"{self.base}/{path.lstrip('/')}"
        if params:
            url += "?" + urllib.parse.urlencode(params)
        data = None if body is None else json.dumps(body).encode()
        req = urllib.request.Request(url, data=data, method=method,
                                     headers={"Authorization": f"Bearer {self.token}",
                                              "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                raw = r.read()
        except urllib.error.HTTPError as e:
            detail = e.read()[:300].decode("utf-8", "replace") if e.fp else ""
            raise RelayError(f"{method} {path}: {e.code} {detail}") from None
        except (urllib.error.URLError, OSError) as e:
            raise RelayError(f"the Files relay is not answering: {getattr(e, 'reason', e)}") from None
        return json.loads(raw) if raw else {}

    def _raw(self, method, path, params, data=None, limit=None):
        url = f"{self.base}/{path.lstrip('/')}?" + urllib.parse.urlencode(params)
        req = urllib.request.Request(url, data=data, method=method,
                                     headers={"Authorization": f"Bearer {self.token}",
                                              "Content-Type": "application/octet-stream"})
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                raw = r.read() if limit is None else r.read(limit + 1)
        except urllib.error.HTTPError as e:
            detail = e.read()[:300].decode("utf-8", "replace") if e.fp else ""
            raise RelayError(f"{method} {path}: {e.code} {detail}") from None
        except (urllib.error.URLError, OSError) as e:
            raise RelayError(f"the Files relay is not answering: {getattr(e, 'reason', e)}") from None
        if limit is not None and len(raw) > limit:
            raise RelayError(f"{params.get('path')}: larger than {limit} bytes")
        return raw

    def upload(self, path, data):
        """Writes `data` (bytes) as the file `path`, on the NAS or the seedbox."""
        self._raw("POST", "v1/upload", {"path": path}, data=bytes(data))

    def fetch(self, path, limit=4 * 1024 * 1024):
        """The bytes of the file `path`. Raises RelayError when it is missing or over `limit`."""
        return self._raw("GET", "v1/fetch", {"path": path}, limit=limit)

    def free(self):
        """{"/queue/<name>": free bytes} for each real drop target."""
        out = {}
        for t in self.call("GET", "v1/targets").get("targets", []):
            if t.get("exists") and not t.get("is_test_target"):
                out[t["path"]] = int(t.get("free_bytes") or 0)
        return out

    def enqueue(self, src, dest_dir, dest_name=None, on_conflict="skip", replace=None):
        """A copy job; by default an item already there under that name is skipped.
        `replace`: a NAS item the relay deletes once this copy has landed AND checked
        out -- never before, and never if the copy comes up short."""
        body = {"src": src, "dest_dir": dest_dir}
        if on_conflict:
            body["on_conflict"] = on_conflict
        if dest_name:
            body["dest_name"] = dest_name
        if replace:
            body["replace"] = replace
        return self.call("POST", "v1/jobs", body=body)["id"]

    def move(self, path, dest_dir):
        """Moves an item into another folder on its volume. Refused (409) when that folder
        already has something by its name -- nothing is overwritten."""
        return self.call("POST", "v1/move", body={"path": path, "dest_dir": dest_dir})

    def stat(self, path):
        """The relay's stat of one item, or None when it is not there."""
        try:
            return self.call("GET", "v1/stat", params={"path": path})
        except RelayError as e:
            if " 404 " in f" {e} " or ": 404" in str(e):
                return None
            raise

    def job(self, jid):
        """One job, or None when the relay no longer has it."""
        try:
            return self.call("GET", f"v1/jobs/{jid}")
        except RelayError as e:
            if ": 404" in str(e) or " 404 " in str(e):
                return None
            raise

    def mkdir(self, parent, name):
        self.call("POST", "v1/mkdir", body={"parent": parent, "name": name, "exist_ok": True})
        return f"{parent.rstrip('/')}/{name}"

    def exists(self, path):
        try:
            self.call("GET", "v1/stat", params={"path": path})
            return True
        except RelayError as e:
            if " 404 " in f" {e} " or ": 404" in str(e):
                return False
            raise


# Built in beside TV and Movies, with folders of their own: what goes there is decided
# elsewhere (never by name, never by Automatic's grabs), and until then they are library
# folders like any other.
AUTOMATED = (("movies-automated", MOVIES), ("tv-automated", TV))
AUTOMATED_LOOK_S = 600


def labels(cats):
    """{a built-in category's name: what a person reads}. Its own name points at its folders on the seedbox and the NAS, so
    whatever is sent or compared keeps that. Without a folder for what only visits, TV and Movies are just that."""
    split = {c["kind"] for c in cats if c.get("automated") and c["folders"]}
    return {c["name"]: f"{'TV' if c['kind'] == TV else 'Movies'} - {'Visiting' if c.get('automated') else 'Staying'}"
            for c in cats if c["kind"] in split}


def _is_automated_folder(folder):
    return folder.rstrip("/").rsplit("/", 1)[-1].lower().endswith("-automated")


def classify(name):
    """TV, MOVIES or None, from a torrent's name."""
    if EPISODE.search(name) or SEASON.search(name) or re.search(r"(?i)complete[ ._-]series", name):
        return TV
    if YEAR.search(name) and QUALITY.search(name):
        return MOVIES
    return None


def episode_of(name):
    """(season, episode) from a file or release name, or (season, None) for a season,
    or None."""
    m = EPISODE.search(name)
    if m:
        s, e = (m.group(1), m.group(2)) if m.group(1) else (m.group(3), m.group(4))
        return int(s), int(e)
    m = SEASON.search(name)
    if m:
        return int(m.group(1) or m.group(2)), None
    return None


def show_title(name):
    """The part of a release name before its episode or season marker, as words."""
    cut = len(name)
    for rx in (EPISODE, SEASON):
        m = rx.search(name)
        if m:
            cut = min(cut, m.start())
    title = re.sub(r"[._]+", " ", name[:cut])
    title = re.sub(r"\s*[\[(]?(?:19|20)\d{2}[\])]?\s*$", "", title)
    return re.sub(r"\s+", " ", title).strip(" -")


def norm(title):
    """For comparing a show's name with a folder's: no year, case, punctuation or "The"."""
    t = re.sub(r"\((?:19|20)\d{2}\)", " ", title.lower())
    t = re.sub(r"[^a-z0-9]+", " ", t.replace("&", " and ").replace("'", ""))
    t = re.sub(r"^the ", "", t.strip())
    return re.sub(r"\s+", " ", t).strip()


def episodes(name, files):
    """[(file, size, season)] for the episodes in a download called `name`, then the
    subtitles named after them; `files` are (path, size). Only videos count, never a
    sample or an extra. A video whose own name says which episode or season it is goes
    by that. When none does, the download's name decides: one episode's name takes only
    the biggest video (what sits beside it is an extra), a season's takes them all. So
    the folder, readmes, .nfo files, pictures and extras are never part of it."""
    def base(n):
        return os.path.basename(n)

    def extra(n):
        dirs = n.replace("\\", "/").split("/")[:-1]
        return any(is_extras_dir(d) for d in dirs) or bool(EXTRA_NAME.search(os.path.splitext(base(n))[0]))

    videos = [(n, s) for n, s in files if n.lower().endswith(VIDEO)
              and not SAMPLE.search(base(n)) and not extra(n)]
    marked = [(n, s, episode_of(base(n))) for n, s in videos]
    marked = [(n, s, se[0]) for n, s, se in marked if se]
    if not marked:
        whole = episode_of(name)
        if whole and whole[1] is not None and videos:
            n, s = max(videos, key=lambda v: v[1])
            marked = [(n, s, whole[0])]
        elif whole:
            marked = [(n, s, whole[0]) for n, s in videos]
    out, seen = list(marked), {n for n, _, _ in marked}
    for n, _, season in marked:
        stem = os.path.splitext(base(n))[0]
        for sn, ss in files:
            if sn not in seen and sn.lower().endswith(SUBTITLES) and base(sn).startswith(stem):
                out.append((sn, ss, season))
                seen.add(sn)
    return out


REPLACE_TRIES = 5
# While Magnet asks whether a torrent replaces a lookalike on the NAS, its own copy waits:
# until it is answered, or this long.
ASK_HOLD = 3600
COPY_TRIES = 3      # how often a copy that failed is tried again
MEDIA = VIDEO + SUBTITLES + (".mp3", ".m4a", ".m4b", ".flac", ".aac", ".ogg", ".epub", ".pdf", ".mobi", ".azw3")


def _title_parts(name):
    """(the words before a name's year, quality, episode or season marker; its year or None)."""
    n = re.sub(r"\[[^\]]*\]", " ", name)
    stem, ext = os.path.splitext(n)
    if ext.lower() in MEDIA:
        n = stem
    # A year at the very start is part of the title ("2001 A Quiet Voyage").
    year = next((m for m in YEAR.finditer(n) if m.start() > 0), None)
    marks = [m.start() for rx in (QUALITY, EPISODE, SEASON) for m in [rx.search(n)] if m and m.start() > 0]
    marks += [year.start()] if year else []
    words = re.sub(r"\s+", " ", re.sub(r"[._]+", " ", n[:min(marks, default=len(n))])).strip(" -([")
    return words, int(year.group(1)) if year else None


def title_year(name):
    """(normalised title, year or None) of a release, file or folder name. "Old.Film.2011.2160p.WEB"
    and "Old Film (2011)" both give ("old film", 2011)."""
    words, year = _title_parts(name)
    return norm(words), year


def display_title(name):
    """A folder name for a title, the way Plex reads one: "Old Film (2011)" from
    "Old.Film.2011.1080p.BluRay.mkv"."""
    words, year = _title_parts(name)
    return safe_folder(f"{words} ({year})" if year else words)


# A film's own folder, as the library's renamers recognise one: "Title (Year)".
FILM_FOLDER = re.compile(r"^(.+?) \((?:19|20)\d{2}\)$")
_ENDS_WITH_YEAR = re.compile(r"\(\d{4}\)$")


def with_year(title, year):
    """"Title (Year)", the way Sonarr's {Series TitleYear} writes it: a title that already
    ends in "(year)" (TVDB's "Example Show (2021)") is kept as it is, whatever the year."""
    t = str(title).strip()
    return t if not year or _ENDS_WITH_YEAR.search(t) else f"{t} ({year})"


def film_folder(title, year):
    """The folder for a film as Plex lists it: "Old Film (2011)". A title a folder cannot
    hold is written the way the library's renamer writes it: "Harbour - Unlit (1996)"."""
    t = str(title).replace("/", " ").replace(":", " -")
    t = re.sub(r"\s+", " ", re.sub(r'[<>"\\|?*]', "", t)).strip()
    return with_year(t.lstrip(". ") or t, year)         # a dot first would hide the folder


def renamed(videos, subs, as_name):
    """{file: new name} for a movie copied as `as_name` ("Old Film (2011)"): the video
    "Old Film (2011).mkv" (parts of one in name order: "... - pt1.mkv"), and each subtitle
    after its video, keeping what follows the video's name (".en.srt")."""
    out, stems = {}, {}
    ordered = sorted(videos, key=lambda n: os.path.basename(n).lower())
    for i, n in enumerate(ordered, 1):
        stem, ext = os.path.splitext(os.path.basename(n))
        new = as_name if len(ordered) == 1 else f"{as_name} - pt{i}"
        out[n] = new + ext
        stems[stem] = new
    for n in subs:
        base = os.path.basename(n)
        old = max((st for st in stems if base.startswith(st)), key=len, default=None)
        out[n] = stems[old] + base[len(old):] if old else base
    return out
# Automatic's downloads had a category of their own before they shared TV.
LEGACY_AUTOMATIC = "tv-sonarr"
SUPERSEED_DEFAULT = 7 * 86400     # a week
SUPERSEED_MAX = 365 * 86400
# Where a finished torrent waits out its superseeding once nothing needs it in its own
# category: qBittorrent moves its files to this category's folder, and Magnet's
# qBittorrent pane lists it under this category alone, never under All.
SEEDING = "Seeding"
# Where you put a torrent to get it out of sight -- a long download, say. Magnet's
# qBittorrent pane lists it under this category alone, like Seeding. It is still its own
# category's to the NAS (the one it had before), so it is copied when it finishes.
HIDDEN = "Hidden"
# The metadata check's own torrents (Automatic's link checks) and the seedbox worker's job
# folder. The sorter never sorts, superseeds, parks or copies either, and never names a path
# inside the worker's folder.
CHECK = CHECK_CATEGORY
COLLECTION_DEPTH = 3      # how deep a film's folder is looked for inside collection folders
WORKER = "/.magnet-worker"


def _reserved(t):
    return (t.get("category") or "") == CHECK or WORKER in (t.get("content_path") or "") \
        or WORKER in (t.get("save_path") or "")


def _span(secs):
    """3600 -> "1 hour", 604800 -> "1 week", 259200 -> "3 days"."""
    for unit, size in (("week", 604800), ("day", 86400), ("hour", 3600)):
        if secs >= size and secs % size == 0:
            n = secs // size
            return f"{n} {unit}" + ("" if n == 1 else "s")
    return f"{round(secs / 3600)} hours"


def _words(text):
    return [w for w in re.split(r"[^a-z0-9]+", text.lower()) if w]


def replacement_query(name):
    """What to search for to find another release of the same thing: its title and
    episode or year, and its resolution -- not the group, source or codec."""
    name = re.sub(r"\[[^\]]*\]", " ", name)
    words = [w for w in re.split(r"[\s._]+", name) if w]
    out, marked = [], False
    for w in words:
        if re.fullmatch(r"(?i)(480|576|720|1080|2160)p|4k", w):
            out.append(w.lower())
            break
        if marked:
            continue            # an episode's own title, or tags before the resolution
        if QUALITY.fullmatch(w) or re.fullmatch(r"(?i)(web-?dl|webrip|bluray|remux|hdtv|amzn|nf|dsnp|atvp|hmax)", w):
            break
        out.append(w)
        if EPISODE.search(" " + w + " ") or SEASON.search(" " + w + " ") or YEAR.fullmatch(w):
            marked = True
    return " ".join(out[:10]).strip(" -")


def magnet_hash(url):
    """A magnet link's info hash, lower-case hex (base32 converted), or None."""
    m = re.search(r"(?i)xt=urn:btih:([a-z0-9]+)", url or "")
    if not m:
        return None
    h = m.group(1)
    if len(h) == 32:
        try:
            return base64.b32decode(h.upper()).hex()
        except (ValueError, TypeError):
            return None
    return h.lower() if len(h) == 40 else None


def safe_folder(name):
    return re.sub(r'[\\/:*?"<>|]+', " ", name).strip().rstrip(".") or "Unknown Show"


MAKES_ROOM = "; the Trash makes room for it"


class NoRoom(str):
    """Why something isn't copied now: none of these folders' volumes has room for so many bytes."""

    def __new__(cls, why, folders, size):
        self = super().__new__(cls, why)
        self.folders, self.size = list(folders), size
        return self


class Sorter:
    def __init__(self, qbit, relay, store, sonarr=None, library=None, relay_map=None, plex=None, plex_map=None,
                 seedbox_map=("/downloads/", "/seedbox/downloads/"), log=print, clock=time.time, floor=FLOOR_BYTES):
        self.qbit = qbit
        self.relay = relay
        self.store = store
        self.sonarr = sonarr
        self.library = library          # LibraryMap: TV roots, host > here > plex
        self.relay_map = relay_map or {}  # "/queue/<name>" -> host path
        self.plex = plex                # seasons.Plex, or None
        self.plex_map = plex_map or {}  # host path -> Plex's path
        self.seedbox_map = seedbox_map  # qBittorrent's save path -> the relay's seedbox path
        self.log = log
        self.now = clock
        self.floor = floor
        self.make_room = lambda folders, size, title: False     # trash.Trash.make_room, when there is a Trash
        self._sections = (0.0, [])
        self._automatic = set()   # Automatic's own torrents this pass (the gate's decisions)
        self._review_lock = threading.RLock()
        self.space = None         # space.SeedboxSpace: the plan's real room, for superseeding to give way
        self.nfo = None           # nfo.watch.NfoHooks: every copy queued for its .nfo; None = off
        self.reserve = 0          # bytes kept free on the seedbox (the gate's floor)
        # Whether Automatic is finished with one of its own (in the library), so it can
        # wait in Seeding. Set by the API; until then Automatic's stay in their category.
        self.automatic_done = lambda h: False
        self.streaming = lambda: False      # whether someone is watching on Plex; set by the API
        # query -> [{title, seeders, url}]: the seedbox's search, for replacements.
        self.finder = None
        # plexmatch.PlexMatch: whether Plex will match a Movies or TV download, asked
        # before it is copied. None: not asked.
        self.matcher = None
        self._automated_looked = float("-inf")      # when an automated category last looked for its folder

    # -- the categories ------------------------------------------------------------
    def categories(self):
        """[{name, kind, folders, remove_after}], TV and Movies first, then the automated ones."""
        cats = self.store.get("sorter.categories")
        if cats is None:
            cats = self._defaults()
            self.store.put("sorter.categories", cats)
        if self._with_automated(cats) | self._without_automated_folders(cats):
            self.store.put("sorter.categories", cats)
        return cats

    def called(self, name):
        """What a person reads for a category's name."""
        return labels(self.categories()).get(name, name)

    @staticmethod
    def _without_automated_folders(cats):
        """No category but an automated one lists a folder named "...-automated", even once it
        is part of a Plex library: TV and Movies downloads never land there. True when changed."""
        changed = False
        for c in cats:
            if not c.get("automated"):
                kept = [f for f in c["folders"] if not _is_automated_folder(f)]
                if kept != c["folders"]:
                    c["folders"], changed = kept, True
        return changed

    def _with_automated(self, cats):
        """Adds movies-automated and tv-automated where they are missing (a store from
        before them), and makes one made in qBittorrent under that name the automated one.
        Each starts with every volume's folder of its own name that the relay can see.
        True when `cats` changed."""
        changed = False
        look = time.monotonic() - self._automated_looked >= AUTOMATED_LOOK_S
        for name, kind in AUTOMATED:
            found = next((c for c in cats if c["name"] == name), None)
            if found is not None and found.get("automated"):
                if not found["folders"] and look:
                    # Made before its NAS folder: it looks again (at most every 10 minutes).
                    self._automated_looked = time.monotonic()
                    found["folders"] = self._volume_folders(name)
                    changed |= bool(found["folders"])
                continue
            if found is None:
                found = {"name": name, "kind": kind, "automated": True, "folders": [],
                         "remove_after": True, "check_files": True}
                after = max((i for i, c in enumerate(cats) if c["kind"] in (TV, MOVIES)), default=-1)
                cats.insert(after + 1, found)
            found.update(kind=kind, automated=True)
            found["folders"] = found.get("folders") or self._volume_folders(name)
            changed = True
        return changed

    def _volume_folders(self, sub):
        try:
            return [f"{t}/{sub}" for t in sorted(self.relay.free()) if self.relay.exists(f"{t}/{sub}")]
        except RelayError as e:
            self.log(f"sorter: no {sub} folders yet ({e})")
            return []

    def _defaults(self):
        """TV and Movies, with every volume's TV-Shows and Movies folder the relay can see."""
        tv, movies = [], []
        try:
            for target in sorted(self.relay.free()):
                for sub, into in (("TV-Shows", tv), ("Movies", movies)):
                    if self.relay.exists(f"{target}/{sub}"):
                        into.append(f"{target}/{sub}")
        except RelayError as e:
            self.log(f"sorter: no default folders yet ({e})")
        return [{"name": "TV", "kind": TV, "folders": tv, "remove_after": True, "check_files": True},
                {"name": "Movies", "kind": MOVIES, "folders": movies, "remove_after": True, "check_files": True}]

    def view(self):
        try:
            free = self.relay.free()
        except RelayError:
            free = {}
        cats = self.categories()
        called = labels(cats)
        return {"categories": [{**c, "label": called[c["name"]]} if c["name"] in called else c for c in cats],
                "free": free, "floor": self.floor,
                "torrents": self.store.get("sorter.torrents", {})}

    def change(self, body):
        """add / update / delete a category, keeping qBittorrent's list in step."""
        action = body.get("action")
        name = (body.get("name") or "").strip()
        cats = self.categories()
        found = next((c for c in cats if c["name"] == name), None)
        if not name or "\\" in name or "/" in name:
            raise ValueError("a category needs a name, without slashes")
        if name == self.automatic_category() and not found:
            raise ValueError(f"{name} belongs to Automatic")
        if name == SEEDING:
            raise ValueError(f"{SEEDING} is where torrents wait out their superseeding")
        if name == HIDDEN:
            raise ValueError(f"{HIDDEN} is where torrents go to be out of sight; they keep their own category")
        if action == "add":
            if found:
                raise ValueError(f"there is already a category called {name}")
            found = {"name": name, "kind": CUSTOM, "folders": [], "remove_after": True, "check_files": True}
            cats.append(found)
            self._qb_create(name)
        elif not found:
            raise ValueError(f"no category called {name}")
        if action in ("add", "update"):
            if "folders" in body:
                folders = [str(f).rstrip("/") for f in body["folders"] or []]
                if any(not f.startswith("/queue/") or ".." in f.split("/") for f in folders):
                    raise ValueError("folders must be NAS folders")
                if not found.get("automated") and any(_is_automated_folder(f) for f in folders):
                    raise ValueError("an automated folder belongs to its own automated category")
                found["folders"] = folders
            if "remove_after" in body:
                found["remove_after"] = bool(body["remove_after"])
            if "check_files" in body:
                found["check_files"] = bool(body["check_files"])
            if "superseed_seconds" in body:
                secs = int(body["superseed_seconds"])
                if not 3600 <= secs <= SUPERSEED_MAX:
                    raise ValueError("superseeding lasts from an hour to a year")
                found["superseed_seconds"] = secs
        elif action == "delete":
            if found["kind"] != CUSTOM:
                raise ValueError(f"{self.called(name)} is built in; it can be left with no folders instead")
            cats.remove(found)
            try:
                self.qbit.post("/api/v2/torrents/removeCategories", {"categories": name})
            except (UpstreamError, AuthRejected) as e:
                self.log(f"sorter: could not remove {name} from qBittorrent: {e}")
        else:
            raise ValueError(f"unknown action {action!r}")
        self.store.put("sorter.categories", cats)
        return self.view()

    # -- copies that wait for qBittorrent ---------------------------------------------
    def copy_when_done(self, src, dest_dir, dest_name=None, on_conflict=None):
        """Files asked for an item qBittorrent has not finished (its name ends ".!qB"),
        or one the listing showed before it finished. It is copied under its finished
        name once the torrent it belongs to is complete -- at once if it already is."""
        if not src.startswith("/seedbox/") or not dest_dir.startswith("/queue/"):
            raise ValueError("only seedbox items can wait to be copied to the NAS")
        if WORKER in src:
            raise ValueError("the seedbox worker's own files stay on the seedbox")
        final = self._finished_name(src)
        item = {"id": uuid.uuid4().hex, "src": final, "dest_dir": dest_dir.rstrip("/"),
                "dest_name": self._finished_name(dest_name) if dest_name else None,
                "on_conflict": on_conflict, "at": self.now()}
        with_pending = self.store.get("sorter.pending", []) + [item]
        self.store.put("sorter.pending", with_pending)
        try:
            torrents = self.qbit.get_json("/api/v2/torrents/info") or []
        except (UpstreamError, AuthRejected):
            torrents = None
        self._pending(torrents)
        waiting = any(p["id"] == item["id"] for p in self.store.get("sorter.pending", []))
        name = os.path.basename(final)
        if waiting:
            self.store.event("copy_waiting", "", f"{name}: copies to {dest_dir} once qBittorrent finishes it")
        return {"waiting": waiting,
                "message": (f"{name} copies to the NAS once qBittorrent finishes it" if waiting
                            else f"{name} is finished; copying it to the NAS")}

    def torrent_for(self, src):
        """The torrent whose files hold this seedbox path (a relay job's source), or None."""
        if not src or not src.startswith("/seedbox/") or WORKER in src:
            return None
        try:
            torrents = self.qbit.get_json("/api/v2/torrents/info") or []
        except (UpstreamError, AuthRejected):
            return None
        for t in torrents:
            root = None if _reserved(t) else self._seedbox_path(t)
            if root:
                root = self._finished_name(root)
                if src == root or src.startswith(root + "/"):
                    return t
        return None

    @staticmethod
    def _finished_name(path):
        return UNFINISHED.sub("", path)

    def _pending(self, torrents):
        """Starts each waiting copy whose torrent is finished. `torrents` None: the
        seedbox is not answering, so nothing is decided."""
        pending = self.store.get("sorter.pending", [])
        if not pending or torrents is None:
            return
        roots = []
        for t in torrents:
            root = self._seedbox_path(t)
            if root:
                roots.append((self._finished_name(root), t))
        keep = []
        for p in pending:
            src = p["src"]
            if WORKER in src:
                self.store.event("copy_waiting", "", f"{os.path.basename(src)}: not copied -- the seedbox "
                                                     "worker's own files stay on the seedbox")
                continue
            owner = next((t for r, t in roots if src == r or src.startswith(r + "/")), None)
            ready = qbstate.is_finished(owner) if owner else None
            try:
                if ready is None:
                    # No torrent owns it now: copy it if it is there, else give up after a week.
                    ready = self.relay.exists(src)
                    if not ready and self.now() - p["at"] > 7 * 86400:
                        self.store.event("copy_waiting", "", f"{os.path.basename(src)}: gave up -- "
                                                             "it never appeared on the seedbox")
                        continue
                if ready:
                    self.relay.enqueue(src, p["dest_dir"], p.get("dest_name"), p.get("on_conflict") or "skip")
                    self.store.event("sorting", "", f"{os.path.basename(src)}: copying to {p['dest_dir']}")
                    continue
            except RelayError as e:
                self.log(f"sorter: waiting copy of {src}: {e}")
            keep.append(p)
        self.store.put("sorter.pending", keep)

    # -- replacing something on the NAS, decided when the torrent was added ---------------
    def replace_when_done(self, h, target, mode="replace"):
        """Magnet's new-torrent question: when this torrent finishes, it takes the place of
        `target` on the NAS instead of going where its category says. It is copied into
        the target's folder under its own name, and the relay deletes the target only
        once that copy has landed and checked out. `target` None takes it back, which
        is possible until the copy starts.

        mode "beside" keeps both instead: the torrent goes with `target`, the two pooled
        in a folder of their own (`_together`), and nothing is deleted."""
        if mode not in ("replace", "beside"):
            raise ValueError(f"unknown mode {mode!r}")
        h = (h or "").strip().lower()
        if not HASH.fullmatch(h):
            raise ValueError("that is not a torrent's hash")
        state = self.store.get("sorter.torrents", {})
        entry = state.get(h) or {}
        started = entry.get("status") not in (None, "new", "waiting", "held")
        plans = self.store.get("sorter.replace", {})
        self._answered(h)
        if target is None:
            if started and entry.get("replace"):
                raise ValueError("its copy has already started; too late to take it back")
            gone = plans.pop(h, None)
            self.store.put("sorter.replace", plans)
            if gone:
                self.store.event("category", h, f"{gone.get('torrent') or h}: no longer replaces "
                                                f"{os.path.basename(gone['target'])}")
            return {"hash": h, "target": None}
        target = target.rstrip("/")
        if not target.startswith("/queue/") or target.count("/") < 3:
            raise ValueError("only something inside a NAS folder can be replaced")
        if started:
            raise ValueError("it has already been copied to the NAS by its category")
        try:
            st = self.relay.stat(target)
        except RelayError as e:
            raise ValueError(str(e)) from None
        if st is None:
            raise ValueError(f"{os.path.basename(target)} is not on the NAS")
        t = self._torrent(h)
        category = self._home(t, self.store.get("sorter.superseed", {})) if t else ""
        if t is not None and not category:
            raise ValueError("give it a category first")
        name = entry.get("name") or (t or {}).get("name") or ""
        plans[h] = {"target": target, "is_dir": bool(st.get("is_dir")), "torrent": name or h, "at": self.now(),
                    "mode": mode}
        if mode == "beside":
            cat = {c["name"]: c for c in self.categories()}.get(category)
            if not cat:
                raise ValueError(f"there is no category {category!r}")
            plans[h]["together"] = self._together(cat, {"path": target, "name": os.path.basename(target),
                                                        "is_dir": bool(st.get("is_dir"))})
        self.store.put("sorter.replace", plans)
        old = os.path.basename(target)
        self.store.event("category", h, f"{name or h}: " + (
            f"goes with {old} in {os.path.basename(plans[h]['together'])} once it finishes" if mode == "beside"
            else f"replaces {old} on the NAS once it finishes"))
        return {"hash": h, "target": target, "is_dir": bool(st.get("is_dir")), "mode": mode,
                "together": plans[h].get("together")}

    def replace_candidates(self, h, category):
        """Magnet's new-torrent question, once a category is chosen: what in that
        category's NAS folders looks like an older copy of this torrent -- the same title
        (and year, when both have one); for TV, the same episode or season of the show.
        Best first. While there is one, the torrent's own copy waits for the answer
        (`replace_when_done`, either way), or an hour."""
        h = (h or "").strip().lower()
        if not HASH.fullmatch(h):
            raise ValueError("that is not a torrent's hash")
        cat = {c["name"]: c for c in self.categories()}.get(category)
        if not cat:
            raise ValueError(f"there is no category {category!r}")
        t = self._torrent(h)
        if t is None:
            raise ValueError("qBittorrent does not have that torrent")
        try:
            found = self._lookalikes(t, cat)
        except RelayError as e:
            raise ValueError(str(e)) from None
        asking = self.store.get("sorter.asking", {})
        if found:
            asking[h] = {"at": self.now(), "category": category, "candidates": found}
        else:
            asking.pop(h, None)
        self.store.put("sorter.asking", asking)
        return {"hash": h, "candidates": found}

    def _answered(self, h):
        asking = self.store.get("sorter.asking", {})
        if asking.pop(h, None) is not None:
            self.store.put("sorter.asking", asking)

    def _torrent(self, h):
        try:
            return next((x for x in self.qbit.get_json("/api/v2/torrents/info", {"hashes": h}) or []
                         if x["hash"].lower() == h), None)
        except (UpstreamError, AuthRejected):
            return None

    def _browse(self, path):
        try:
            return self.relay.call("GET", "v1/browse", params={"path": path, "limit": 5000}).get("entries", [])
        except RelayError as e:
            if ": 404" in str(e) or " 404 " in f" {e} ":
                return []
            raise

    def _lookalikes(self, t, cat, most=5):
        """[{path, name, is_dir, files, bytes}] in `cat`'s folders that look like the torrent `t`."""
        found, name = [], t.get("name") or ""
        if cat["kind"] == TV:
            se = episode_of(name)
            show = self._find_show(name, cat) if se else None
            if show:
                entries = self._browse(show)
                if se[1] is None:
                    found = [e for e in entries if e.get("is_dir") and season_of_dir(e["name"]) == se[0]]
                else:
                    seasons = [e for e in entries if e.get("is_dir") and season_of_dir(e["name"]) == se[0]]
                    files = [e for e in entries if not e.get("is_dir")]
                    for d in seasons:
                        files += [e for e in self._browse(d["path"]) if not e.get("is_dir")]
                    found = [e for e in files if e["name"].lower().endswith(VIDEO) and episode_of(e["name"]) == se]
        else:
            want, year = title_year(name)
            # A loose file is a lookalike only when it is the thing itself, never the
            # subtitles or .nfo sitting beside it (those go where it goes).
            things = VIDEO if cat["kind"] == MOVIES else tuple(x for x in MEDIA if x not in SUBTITLES)
            if want:
                for folder in cat["folders"]:
                    for e in self._browse(folder):
                        if not e.get("is_dir") and not e["name"].lower().endswith(things):
                            continue
                        title, y = title_year(e["name"])
                        if not title or (year and y and year != y):
                            continue
                        if cat["kind"] == MOVIES and e.get("is_dir") and not self._may_hold(e["path"], t, cat):
                            continue
                        short, long = sorted((title.split(), want.split()), key=len)
                        if title == want or (cat["kind"] == CUSTOM and len(short) >= 2 and long[:len(short)] == short):
                            found.append(e)
        out = []
        for e in found[:most]:
            st = self.relay.stat(e["path"]) or {}
            out.append({"path": e["path"], "name": e["name"], "is_dir": bool(e.get("is_dir")),
                        "files": int(st.get("files") or (0 if e.get("is_dir") else 1)),
                        "bytes": int(st.get("bytes") or e.get("size") or 0),
                        "together": self._together(cat, e)})
        return out

    def _may_hold(self, folder, t, cat):
        """Whether a folder can hold this torrent's film: unless its movie.nfo names another, going by the torrent's
        own name and by what Plex calls it."""
        names = (t.get("name") or "", self._film_name(t, cat, []))
        return self._film_in(folder) in (None, *map(title_year, names))

    @staticmethod
    def _together(cat, item):
        """The folder a torrent and its lookalike share when both are kept. TV: the
        lookalike's season folder, where Plex takes two copies of an episode as versions.
        A folder: that folder. A loose file: a new folder named for its title, which it
        moves into -- Plex's way of keeping two versions of a film."""
        if cat["kind"] == TV:
            return item["path"] if item.get("is_dir") else os.path.dirname(item["path"])
        if item.get("is_dir"):
            return item["path"]
        return f"{os.path.dirname(item['path'])}/{display_title(item['name'])}"

    def plan_beside(self, t, cat, target, together):
        """Where a kept-both torrent's files go: its category's own choice of files, into
        the folder it shares with `target` -- made, and `target` moved into it, the first
        time (so cancelling the torrent before then leaves the library as it was)."""
        if cat is None:
            return "refused: it has no category"
        plan = self.plan(t, cat, make=False)
        if cat["kind"] == TV or isinstance(plan, str) and not isinstance(plan, NoRoom):
            return plan                 # TV: its own placement is the lookalike's season folder
        if cat["kind"] == MOVIES and not self._may_hold(together, t, cat):
            return f"refused: {self._another_film(together)}"
        size = sum(int(f.get("size") or 0) for f in self.qbit.files(t["hash"]) if f.get("priority", 1) != 0)
        if self._free(together) - size < self.floor:
            return NoRoom(f"{together} would drop below {self.floor // 1000 ** 3} GB free "
                          f"({size / 1024 ** 3:.1f} GB to copy)", [together], size)
        if isinstance(plan, str):
            return str(plan)            # no room where it would go without the other one: what goes there doesn't help this one
        if together != target and self.relay.stat(target) is not None:
            parent, name = os.path.split(target)
            taken = {e["name"] for e in self._browse(together)}
            if name in taken:
                return f"refused: {together} already has a {name}"
            if not self.relay.exists(together):
                self.relay.mkdir(*os.path.split(together))
            # Its subtitles and .nfo ("Old.Film.2011.en.srt") go with it, or Plex loses them.
            stem = os.path.splitext(name)[0]
            sidecars = [e["path"] for e in self._browse(parent) if not e.get("is_dir")
                        and e["name"] != name and e["name"] not in taken
                        and e["name"].startswith(stem + ".")
                        and e["name"].lower().endswith(SUBTITLES + (".nfo",))]
            self.relay.move(target, together)
            for path in sidecars:
                try:
                    self.relay.move(path, together)
                except RelayError as e:
                    self.log(f"sorter: {path} stays where it was: {e}")
            self.store.event("category", t["hash"].lower(),
                             f"{name} moved into {os.path.basename(together)} to sit with {t.get('name')}")
            self._tell_plex([parent])       # so Plex sees it moved rather than missing
        # A third item is the name it lands under (a film renamed so Plex matches it).
        return [(src, together, *named) for src, _, *named in plan]

    def will_replace(self, paths):
        """Why these folders stay where they are for now, or "": a torrent's place on the NAS is chosen
        by its path, and a copy that hasn't begun yet would not find it after a move."""
        state = self.store.get("sorter.torrents", {})
        for h, r in self.store.get("sorter.replace", {}).items():
            e, target = state.get(h) or {}, r["target"]
            over = e.get("status") in ("done", "removed", "refused") \
                or e.get("status") == "failed" and e.get("tries", 0) >= COPY_TRIES
            if not over and any(target == p or target.startswith(p + "/") or p.startswith(target + "/") for p in paths):
                return "a download is on its way to replace something in it"
        return ""

    def replacements(self):
        """Every standing replace decision, for Magnet's new-torrent rows -- whatever made
        it: hash -> what it replaces, and how far it has got; and the open questions."""
        state = self.store.get("sorter.torrents", {})
        return {"replaces": {h: {"target": r["target"], "is_dir": bool(r.get("is_dir")),
                                 "status": (state.get(h) or {}).get("status") or "waiting",
                                 "mode": r.get("mode", "replace"), "together": r.get("together")}
                             for h, r in self.store.get("sorter.replace", {}).items()},
                # Questions still open: Magnet shows them however the category was set.
                "asking": {h: {"category": a["category"], "candidates": a["candidates"]}
                           for h, a in self.store.get("sorter.asking", {}).items()
                           if self.now() - a["at"] < ASK_HOLD}}

    def plan_replace(self, t, target):
        """[(source, the target's folder)] for a torrent replacing `target`: the whole
        torrent for a folder, its biggest file for a file. Or a string, as plan()."""
        files = [(f["name"], int(f.get("size") or 0)) for f in self.qbit.files(t["hash"])
                 if f.get("priority", 1) != 0]
        root = self._seedbox_path(t, files)
        if root is None:
            return f"cannot map {t.get('content_path')!r} to the seedbox folder Files sees"
        if not files:
            return "none of its files are set to download"
        if t["hash"].lower() not in set(self.store.get("sorter.approved", [])):
            ok, reason, _ = rules.executables(files)
            if not ok:
                return f"refused: {reason}"
        st = self.relay.stat(target)
        if st is None:
            return f"refused: {os.path.basename(target)} is no longer on the NAS to replace"
        single = len(files) == 1 and "/" not in files[0][0]
        loose = not single and all("/" not in n for n, _ in files)
        dest = os.path.dirname(target)
        if st.get("is_dir"):
            if loose:
                return "refused: its files have no folder of their own to take a folder's place"
            src, size = root, sum(s for _, s in files)
        else:
            name, size = max(files, key=lambda f: f[1])
            parts = name.split("/", 1)
            src = root if single else f"{root}/{parts[1]}" if len(parts) == 2 else f"{root}/{name}"
        if self._free(dest) - size < self.floor:
            return NoRoom(f"{dest} would drop below {self.floor // 1000 ** 3} GB free "
                          f"({size / 1024 ** 3:.1f} GB to copy)", [dest], size)
        return [(src, dest)]

    def _retire_legacy(self, torrents, have):
        """Automatic's downloads used to have a category of their own; they share TV now.
        Any still in the old one move into TV (qBittorrent moves their files with them),
        and the emptied category goes -- rather than joining as a category of yours."""
        auto = self.automatic_category()
        if LEGACY_AUTOMATIC not in have or auto == LEGACY_AUTOMATIC:
            return have
        left = [t for t in torrents if (t.get("category") or "") == LEGACY_AUTOMATIC]
        try:
            if left:
                hashes = "|".join(t["hash"] for t in left)
                self.qbit.post("/api/v2/torrents/setCategory", {"hashes": hashes, "category": auto})
                self.qbit.post("/api/v2/torrents/setAutoManagement", {"hashes": hashes, "enable": "true"})
                for t in left:
                    t["category"] = auto
            self.qbit.post("/api/v2/torrents/removeCategories", {"categories": LEGACY_AUTOMATIC})
        except (UpstreamError, AuthRejected) as e:
            self.log(f"sorter: could not retire {LEGACY_AUTOMATIC}: {e}")
            return have
        self.store.event("category", "", f"Automatic's downloads now share {self.called(auto)}"
                                         + (f" ({len(left)} moved)" if left else "") + f"; {LEGACY_AUTOMATIC} removed")
        return set(have) - {LEGACY_AUTOMATIC}

    def _reconcile(self, have):
        """Keep Magnet's categories and qBittorrent's the same list, both ways: one made
        in qBittorrent joins (with no NAS folder yet), one deleted there leaves (TV and
        Movies are built in, so they are made again), and one made in Magnet is made
        in qBittorrent. Which side changed is told by what qBittorrent had last time."""
        cats = self.categories()
        seen = self.store.get("sorter.qb_seen")
        seen = set(seen) if seen is not None else set(have)
        names = {c["name"] for c in cats}
        changed = False
        # An empty answer after a full one is a seedbox having a moment, not a purge.
        if have or not seen:
            for c in [c for c in cats if c["kind"] == CUSTOM and c["name"] in seen and c["name"] not in have]:
                cats.remove(c)
                names.discard(c["name"])
                changed = True
                self.store.event("category", "", f"category {c['name']} was deleted on the seedbox")
        for name in sorted(have - names):
            if name in (self.automatic_category(), SEEDING, HIDDEN, CHECK) or not name or "/" in name or "\\" in name:
                continue
            cats.append({"name": name, "kind": CUSTOM, "folders": [], "remove_after": True, "check_files": True})
            names.add(name)
            changed = True
            self.store.event("category", "", f"category {name} came from the seedbox; give it a NAS folder "
                                             "in Settings > Categories")
        for c in cats:
            if c["name"] not in have:
                self._qb_create(c["name"])
        if changed:
            self.store.put("sorter.categories", cats)
        self.store.put("sorter.qb_seen", sorted(have | names))
        return cats

    def automatic_category(self):
        return os.environ.get("QB_CATEGORY", "TV")

    def _qb_create(self, name):
        try:
            self.qbit.post("/api/v2/torrents/createCategory", {"category": name, "savePath": ""})
        except UpstreamError as e:
            if "409" not in str(e):     # already there
                raise

    # -- the pass ------------------------------------------------------------------
    def tick(self):
        if self.store.get("paused", False):
            # Nothing is copied while paused, but a program is still kept off the seedbox.
            try:
                torrents = [t for t in self.qbit.get_json("/api/v2/torrents/info") or [] if not _reserved(t)]
            except (UpstreamError, AuthRejected):
                return
            state = self.store.get("sorter.torrents", {})
            self._screen(torrents, {c["name"]: c for c in self.categories()}, state)
            self.store.put("sorter.torrents", state)
            return
        started = self.store.get("sorter.since")
        if started is None:
            started = self.now()
            self.store.put("sorter.since", started)
        cats = {c["name"]: c for c in self.categories()}
        try:
            torrents = [t for t in self.qbit.get_json("/api/v2/torrents/info") or [] if not _reserved(t)]
            have = set((self.qbit.get_json("/api/v2/torrents/categories") or {}).keys()) - {CHECK}
        except (UpstreamError, AuthRejected) as e:
            self.log(f"sorter: seedbox not answering: {e}")
            return
        have = self._retire_legacy(torrents, have)
        if HIDDEN not in have:
            self._qb_create(HIDDEN)         # there to pick in qBittorrent's own Category menu
        cats = {c["name"]: c for c in self._reconcile(have)}
        self._pending(torrents)
        state = self.store.get("sorter.torrents", {})
        # Automatic's own (the gate has a decision for each) share the TV category but
        # are Automatic's to judge, copy and retire; they only superseed here.
        self._automatic = set(self.store.decisions())
        self._remember_homes(torrents)
        self._screen([t for t in torrents if t["hash"].lower() not in self._automatic], cats, state)
        self._superseed(torrents, cats, state)
        seeds = self.store.get("sorter.superseed", {})
        replaces = self.store.get("sorter.replace", {})
        asking = self.store.get("sorter.asking", {})
        # Never an automated category: what goes there is decided elsewhere.
        by_kind = {c["kind"]: c["name"] for c in cats.values() if c["kind"] in (TV, MOVIES) and not c.get("automated")}
        for t in torrents:
            h = t["hash"].lower()
            cat = t.get("category") or ""
            if cat in (SEEDING, HIDDEN):
                # Waiting out its superseeding, or put out of sight: still its own
                # category's to finish. One with no category before is left alone.
                cat = self._home(t, seeds)
                if not cat:
                    continue
            if h in self._automatic or (cat == self.automatic_category() and cat not in cats):
                continue
            if h in replaces or (state.get(h) or {}).get("replace"):
                # It takes the place of something on the NAS: that, not its category,
                # says where it goes.
                self._replacing(t, cat, cats, state, replaces.get(h))
                continue
            if self.now() - (asking.get(h) or {}).get("at", -ASK_HOLD) < ASK_HOLD \
                    and (state.get(h) or {}).get("status") in (None, "new", "waiting"):
                continue            # Magnet is asking whether it replaces something there
            if not cat and (t.get("added_on") or 0) >= started and h not in state:
                kind = classify(t.get("name") or "")
                if kind and by_kind.get(kind):
                    try:
                        self.qbit.post("/api/v2/torrents/setCategory", {"hashes": h, "category": by_kind[kind]})
                        # A category is a place: qBittorrent's automatic management keeps
                        # each category's torrents in its own folder, so it moves there.
                        self.qbit.post("/api/v2/torrents/setAutoManagement", {"hashes": h, "enable": "true"})
                    except (UpstreamError, AuthRejected) as e:
                        self.log(f"sorter: could not set a category on {t.get('name')}: {e}")
                        continue
                    self.store.event("category", h, f"{t.get('name')}: category {self.called(by_kind[kind])}")
                    # Copied from its new folder, on the next pass, once it has moved.
                    continue
            if cat not in cats:
                continue
            entry = state.get(h)
            # Given another category since: it goes where the new one says (once any
            # copy under way has finished).
            if entry is not None and entry["status"] == "held":
                continue
            if entry is not None and entry.get("category") != cat and entry["status"] != "copying":
                del state[h]
                entry = None
            if cats[cat]["kind"] in (TV, MOVIES) and (entry is None or entry["status"] in ("new", "waiting")) \
                    and not self._matches(t, cats[cat]):
                # Magnet asks what to call it, or which category it belongs in. Its
                # copy waits until then.
                if entry is None and qbstate.is_finished(t):
                    state[h] = entry = {"name": t.get("name"), "category": cat, "status": "new", "at": self.now()}
                if entry is not None:
                    self._wait(entry, h, "Plex would not match it under its name")
                continue
            if entry is None and qbstate.is_finished(t):
                state[h] = entry = {"name": t.get("name"), "category": cat, "status": "new", "at": self.now()}
            if entry is None:
                continue
            try:
                self._advance(t, cats[cat], entry)
            except RelayError as e:
                self.log(f"sorter: {t.get('name')}: {e}")
            except (UpstreamError, AuthRejected) as e:
                self.log(f"sorter: seedbox: {e}")
        known = {t["hash"].lower() for t in torrents}
        # A decision whose torrent is gone (deleted, or its copy done and it removed)
        # is over. Read afresh: Magnet may have made one since this pass began.
        fresh = self.store.get("sorter.replace", {})
        if any(h not in known for h in fresh):
            self.store.put("sorter.replace", {h: r for h, r in fresh.items() if h in known})
        fresh = self.store.get("sorter.asking", {})
        if any(h not in known or self.now() - a["at"] >= ASK_HOLD for h, a in fresh.items()):
            self.store.put("sorter.asking", {h: a for h, a in fresh.items()
                                             if h in known and self.now() - a["at"] < ASK_HOLD})
        for key in ("sorter.unmatched", "sorter.matched", "sorter.copy_as"):
            got = self.store.get(key, {})
            if any(h not in known for h in got):
                self.store.put(key, {h: v for h, v in got.items() if h in known})
        # Forget torrents that are gone from the seedbox once their story is over.
        for h in [h for h, e in state.items() if h not in known
                  and e["status"] in ("done", "removed", "refused", "held", "new", "waiting", "failed")]:
            if self.now() - state[h].get("at", 0) > 7 * 86400:
                del state[h]
        self.store.put("sorter.torrents", state)

    def _screen(self, torrents, cats, state):
        """The gate's check for every category's torrents, as soon as qBittorrent knows
        what is in them. One carrying a program is stopped and HELD on the seedbox for
        review -- never copied -- until it is approved or replaced (`review`). A
        replacement being tried is checked the same way: clean, it starts; carrying a
        program, it is deleted and the next one is tried. A category with the check
        turned off is left alone."""
        checked = set(self.store.get("sorter.checked", []))
        with self._review_lock:
            review = self.store.get("sorter.review", {})
            trying = {i["hash"]: k for k, i in review.items() if i.get("status") == "replacing" and i.get("hash")}
            seeds = self.store.get("sorter.superseed", {})
            known = set()
            for t in torrents:
                h = t["hash"].lower()
                known.add(h)
                cat = cats.get(self._home(t, seeds))
                if h in trying:
                    self._try_candidate(t, review, trying[h])
                    continue
                if not cat or not cat.get("check_files", True) or h in checked:
                    continue
                if not qbstate.has_metadata(t) or qbstate.is_checking(t):
                    continue
                files = self._wanted_files(h)
                if not files:
                    continue
                checked.add(h)
                ok, reason, bad = rules.executables(files)
                if ok:
                    continue
                name = t.get("name")
                try:
                    if not qbstate.is_finished(t) and t.get("state") not in qbstate.STOPPED:
                        self.qbit.stop([h])
                except (UpstreamError, AuthRejected) as e:
                    self.log(f"sorter: could not stop {name}: {e}")
                state[h] = {"name": name, "category": cat["name"], "status": "held", "why": reason, "at": self.now()}
                review[h] = {"hash": h, "name": name, "category": cat["name"], "why": reason, "files": bad[:20],
                             "size": int(t.get("size") or t.get("total_size") or 0), "status": "held",
                             "at": self.now()}
                self.store.event("held", h, f"{name}: held on the seedbox for review -- {reason}")
                self.log(f"sorter: held for review: {name} -- {reason}")
            self.store.put("sorter.review", review)
        self.store.put("sorter.checked", sorted(checked & known))

    def _wanted_files(self, h):
        try:
            return [(f["name"], int(f.get("size") or 0)) for f in self.qbit.files(h) if f.get("priority", 1) != 0]
        except (UpstreamError, AuthRejected):
            return []

    # -- review: held torrents, approved or replaced ------------------------------------------
    def review_items(self):
        """What is waiting for you: held torrents, replacements under way, and ones for
        which no clean replacement was found. Oldest first."""
        items = [dict({k: v for k, v in i.items() if k != "candidates"}, key=key)
                 for key, i in self.store.get("sorter.review", {}).items()]
        items.sort(key=lambda i: i.get("at", 0))
        return {"items": items}

    def review(self, key, action):
        """approve: it downloads and is copied, the program check skipped for it alone.
        replace: it is deleted and another release of the same thing is looked for and
        tried, one carrying a program skipped. dismiss: forget a finished search."""
        key = (key or "").lower()
        with self._review_lock:
            review = self.store.get("sorter.review", {})
            item = review.get(key)
            if not item:
                raise ValueError("nothing is waiting under that hash")
            if action == "approve":
                if item["status"] != "held":
                    raise ValueError("only a held torrent can be approved")
                approved = set(self.store.get("sorter.approved", []))
                approved.add(key)
                self.store.put("sorter.approved", sorted(approved))
                state = self.store.get("sorter.torrents", {})
                state.pop(key, None)        # copied as any other once it finishes
                self.store.put("sorter.torrents", state)
                try:
                    self.qbit.start([key])
                except (UpstreamError, AuthRejected) as e:
                    self.log(f"sorter: could not start {item['name']}: {e}")
                del review[key]
                self.store.put("sorter.review", review)
                self.store.event("approved", key, f"{item['name']}: approved; it downloads and is copied")
                return self.review_items()
            if action == "dismiss":
                if item["status"] == "replacing":
                    raise ValueError("a replacement is still being looked for")
                if item["status"] == "held":
                    raise ValueError("approve it or find a replacement")
                del review[key]
                self.store.put("sorter.review", review)
                return self.review_items()
            if action != "replace":
                raise ValueError("action must be approve, replace or dismiss")
            if item["status"] == "replacing":
                raise ValueError("a replacement is already being looked for")
            if not self.finder:
                raise ValueError("finding a replacement needs the seedbox's search")
            if item["status"] == "held":
                try:
                    self.qbit.delete([item["hash"]])
                except (UpstreamError, AuthRejected) as e:
                    raise ValueError(f"could not remove it from the seedbox: {e}") from None
                state = self.store.get("sorter.torrents", {})
                state.pop(item["hash"], None)
                self.store.put("sorter.torrents", state)
            item.update(status="replacing", hash=None, tried=0, rejected=[key] + item.get("rejected", []),
                        note="looking for another release", at=self.now())
            self.store.put("sorter.review", review)
        self.store.event("replacing", key, f"{item['name']}: looking for another release")
        threading.Thread(target=self._find_replacement, args=(key,), name="replace", daemon=True).start()
        return self.review_items()

    def _find_replacement(self, key):
        item = self.store.get("sorter.review", {}).get(key) or {}
        query = replacement_query(item.get("name") or "")
        try:
            found = self.finder(query) if query else []
        except Exception as e:      # the search plugins fail in many ways; say so, never crash the thread
            found = []
            self.log(f"sorter: replacement search for {item.get('name')}: {e}")
        words = set(_words(query))
        rejected = set(item.get("rejected") or [])
        candidates = []
        for r in found:
            url, h = r.get("url") or "", magnet_hash(r.get("url") or "")
            if not h or h in rejected or (r.get("seeders") or 0) <= 0:
                continue
            if not words <= set(_words(r.get("title") or "")):
                continue
            candidates.append({"url": url, "hash": h, "title": r.get("title"), "seeders": r.get("seeders") or 0})
        candidates.sort(key=lambda c: c["seeders"], reverse=True)
        with self._review_lock:
            review = self.store.get("sorter.review", {})
            item = review.get(key)
            if not item:
                return
            item["candidates"] = candidates[:REPLACE_TRIES]
            item["query"] = query
            self._next_candidate(review, key)
            self.store.put("sorter.review", review)

    def _next_candidate(self, review, key):
        item = review[key]
        while item.get("candidates"):
            c = item["candidates"].pop(0)
            item["tried"] = item.get("tried", 0) + 1
            try:
                self.qbit.post("/api/v2/torrents/add", {"urls": c["url"], "category": item["category"],
                                                        "autoTMM": "true", "stopCondition": "MetadataReceived"})
            except (UpstreamError, AuthRejected) as e:
                self.log(f"sorter: could not add {c['title']}: {e}")
                continue
            item.update(hash=c["hash"], trying=c["title"], note=f"trying {c['title']}", at=self.now())
            return
        item.update(status="unreplaced", hash=None, at=self.now(),
                    note=f"no release without a program was found (tried {item.get('tried', 0)})")
        self.store.event("unreplaced", key, f"{item['name']}: no clean replacement found")

    def _try_candidate(self, t, review, key):
        """A replacement under trial: judged once qBittorrent knows its files."""
        h = t["hash"].lower()
        if not qbstate.has_metadata(t) or qbstate.is_checking(t):
            return
        files = self._wanted_files(h)
        if not files:
            return
        item = review[key]
        ok, reason, _ = rules.executables(files)
        if ok:
            checked = set(self.store.get("sorter.checked", []))
            checked.add(h)
            self.store.put("sorter.checked", sorted(checked))
            try:
                self.qbit.start([h])
            except (UpstreamError, AuthRejected) as e:
                self.log(f"sorter: could not start {t.get('name')}: {e}")
                return
            del review[key]
            self.store.event("replaced", h, f"{item['name']}: replaced by {t.get('name')}")
            return
        try:
            self.qbit.delete([h])
        except (UpstreamError, AuthRejected):
            return
        item["rejected"] = [h] + item.get("rejected", [])
        self.store.event("rejected", h, f"{t.get('name')}: not used as a replacement -- {reason}")
        self._next_candidate(review, key)

    def _replacing(self, t, cat, cats, state, decision):
        """One pass for a torrent that replaces something on the NAS (`decision`, or
        None when it was taken back)."""
        h = t["hash"].lower()
        entry = state.get(h)
        if entry is not None and entry["status"] == "held":
            return
        if decision is None:
            if entry["status"] in ("new", "waiting"):
                del state[h]            # taken back before its copy began: its category's again
            elif entry["status"] in ("copying", "done", "failed", "removed", "refused"):
                entry["category"] = cat
                self._step(t, cats.get(cat), entry)
            return
        if entry is None:
            if not qbstate.is_finished(t):
                return
            state[h] = entry = {"name": t.get("name"), "status": "new", "at": self.now()}
        if entry["status"] in ("new", "waiting"):
            entry.update(replace=decision["target"], mode=decision.get("mode", "replace"),
                         together=decision.get("together"))
        # Kept in step, so it is parked for its superseeding like any other of the category.
        entry["category"] = cat
        self._step(t, cats.get(cat), entry)

    def _step(self, t, cat, entry):
        try:
            self._advance(t, cat, entry)
        except RelayError as e:
            self.log(f"sorter: {t.get('name')}: {e}")
        except (UpstreamError, AuthRejected) as e:
            self.log(f"sorter: seedbox: {e}")

    def _advance(self, t, cat, entry):
        h = t["hash"].lower()
        replace = entry.get("replace")
        beside = entry.get("mode") == "beside"
        if entry["status"] in ("new", "waiting"):
            if replace and self.streaming():
                # The old one is deleted or moved in the end, and it may be what plays.
                self._wait(entry, h, "someone is watching on Plex")
                return
            if replace and beside:
                plan = self.plan_beside(t, cat, replace, entry.get("together"))
            elif replace:
                plan = self.plan_replace(t, replace)
            elif not cat["folders"]:
                self._wait(entry, h, f"the category {self.called(cat['name'])} has no NAS folder yet")
                return
            else:
                plan = self.plan(t, cat)
            if isinstance(plan, NoRoom):
                if self.make_room(plan.folders, plan.size, self._title(t, cat)):
                    plan += MAKES_ROOM
            elif (entry.get("why") or "").endswith(MAKES_ROOM):
                self.make_room([], 0, self._title(t, cat))          # nothing more has to go for it
            if isinstance(plan, str):
                if plan.startswith("refused"):
                    entry.update(status="refused", why=plan, at=self.now())
                    self.store.event("refused", h, f"{t.get('name')}: not copied -- {plan[len('refused: '):]}")
                else:
                    self._wait(entry, h, plan)
                return
            jobs = []
            for src, dest, *named in plan:
                # A replace was confirmed when it was chosen, so a same-named item there
                # is overwritten rather than asked about. A third item is the name it
                # lands under: one renamed so Plex matches it.
                try:
                    jobs.append(self.relay.enqueue(src, dest, on_conflict="overwrite", replace=replace)
                                if replace and not beside
                                else self.relay.enqueue(src, dest, dest_name=named[0] if named else None))
                except RelayError as e:
                    if jobs or "source does not exist" not in str(e):
                        raise
                    # Given a category just as it finished: qBittorrent is moving it into
                    # that category's folder. The next pass plans from where it lands.
                    self._wait(entry, h, "its files are moving on the seedbox")
                    return
            entry.update(status="copying", jobs=jobs, dests=sorted({p[1] for p in plan}), at=self.now(), why=None)
            self.store.event("sorting", h, f"{t.get('name')}: copying to {', '.join(entry['dests'])}"
                                           + (f", beside {os.path.basename(replace)}" if beside
                                              else f" in place of {os.path.basename(replace)}" if replace else ""))
        elif entry["status"] == "copying":
            mine = [self.relay.job(j) for j in entry["jobs"]]
            if any(j is not None and j.get("state") in ("queued", "running") for j in mine):
                return
            bad = [j for j in mine if j is None or j.get("state") != "done"]
            if bad:
                why = "the relay lost the copy" if bad[0] is None else (bad[0].get("error") or bad[0].get("state"))
                entry.update(status="failed", why=why, at=self.now())
                self.store.event("sort_failed", h, f"{t.get('name')}: the copy did not finish -- {entry['why']}")
                return
            entry.update(status="done", at=self.now())
            where = f"{t.get('name')}: on the NAS in {', '.join(entry['dests'])}"
            if beside:
                where += f", beside {os.path.basename(replace)}"
            elif replace:
                old = os.path.basename(replace)
                # The relay leaves replace_path set on a done job when the copy did not
                # check out: then the old item was kept, and both are there.
                kept = any(j and j.get("replace_path") for j in mine)
                where += (f"; {old} was kept because the copy did not check out" if kept
                          else f" in place of {old}")
            self.store.event("sorted", h, where)
            if self.nfo:
                # Before the delete below: the torrent row is the only place the magnet is.
                self.nfo.sorter_done(t, [j for j in mine if j], bool(replace) and not beside
                                     and not any(j and j.get("replace_path") for j in mine))
            self._tell_plex(entry["dests"])
            if cat and cat.get("remove_after", True):
                if self._still_superseeding(h, cat):
                    entry["remove_after_seeding"] = True    # removed when its superseeding ends
                    return
                self.qbit.delete([h])
                entry.update(status="removed", at=self.now())
                self.store.event("removed", h, f"{t.get('name')}: removed from the seedbox")
        elif entry["status"] == "failed" and self.now() - entry.get("at", 0) > 30 * 60 and entry.get("tries", 0) < COPY_TRIES:
            entry.update(status="waiting", tries=entry.get("tries", 0) + 1)

    # -- superseeding -------------------------------------------------------------------------
    def _still_superseeding(self, h, cat=None):
        """Whether a torrent is (or is about to be) superseeding, so it must stay."""
        return not (self.store.get("sorter.superseed", {}).get(h) or {}).get("ended")

    def superseeding(self, h):
        """For Automatic's own torrents: whether it is superseeding, or has finished and
        is about to start -- either way not to be removed yet."""
        s = self.store.get("sorter.superseed", {}).get(h.lower())
        return s is None or not s.get("ended")

    def superseeding_now(self):
        """The hashes superseeding right now."""
        return sorted(h for h, s in self.store.get("sorter.superseed", {}).items() if not s.get("ended"))

    def _superseed(self, torrents, cats, state):
        """Every finished torrent superseeds -- each category's, and Automatic's own --
        for its category's time (a week unless set otherwise; Automatic's, a week); then
        it is taken out of super-seeding and removed from the seedbox, if it is one that
        leaves once copied and its copy is done. It is passive: `_give_way` ends it early
        when the seedbox needs the room. Held torrents are never touched.

        While it superseeds, once nothing needs it in its own category -- its copy is on
        the NAS, or Automatic has it in the library -- it waits in Seeding (qBittorrent
        moves its files there); when superseeding ends it is removed, or goes back."""
        seeds = self.store.get("sorter.superseed", {})
        known = {}
        auto = self.automatic_category()
        automatic = getattr(self, "_automatic", set())
        for t in torrents:
            h = t["hash"].lower()
            known[h] = t
            name = self._home(t, seeds)
            cat = cats.get(name) or ({"name": auto} if auto and name == auto else None)
            if cat and h in automatic:
                cat = dict(cat, automatic=True)
            if h not in seeds:
                if cat and qbstate.is_finished(t) and state.get(h, {}).get("status") != "held":
                    try:
                        self.qbit.post("/api/v2/torrents/setSuperSeeding", {"hashes": h, "value": "true"})
                    except (UpstreamError, AuthRejected) as e:
                        self.log(f"sorter: could not superseed {t.get('name')}: {e}")
                        continue
                    secs = int(cat.get("superseed_seconds") or SUPERSEED_DEFAULT)
                    seeds[h] = {"since": self.now(), "until": self.now() + secs, "name": t.get("name"),
                                "automatic": bool(cat.get("automatic")) or (name == auto and name not in cats)}
                    self.store.event("superseeding", h, f"{t.get('name')}: superseeding for {_span(secs)}")
                continue
            s = seeds[h]
            if s.get("ended"):
                self._unpark(t, s)          # one that could not go back last time
                continue
            if self.now() < s["until"]:
                self._park(t, s, cat, state)
                continue
            try:
                self.qbit.post("/api/v2/torrents/setSuperSeeding", {"hashes": h, "value": "false"})
            except (UpstreamError, AuthRejected) as e:
                self.log(f"sorter: could not end superseeding for {t.get('name')}: {e}")
                continue
            s["ended"] = self.now()
            self.store.event("superseeded", h, f"{t.get('name')}: superseeding ended")
            entry = state.get(h)
            if entry and entry.get("remove_after_seeding") and entry["status"] == "done" and cat \
                    and cat.get("remove_after", True):
                try:
                    self.qbit.delete([h])
                except (UpstreamError, AuthRejected) as e:
                    self.log(f"sorter: could not remove {t.get('name')}: {e}")
                    continue
                entry.update(status="removed", at=self.now())
                self.store.event("removed", h, f"{t.get('name')}: removed from the seedbox")
                continue
            self._unpark(t, s)
        self._give_way(known, cats, state, seeds)
        self.store.put("sorter.superseed", {h: v for h, v in seeds.items() if h in known})

    def _home(self, t, seeds):
        """A torrent's own category: the one it came from, while it waits in Seeding or
        is out of sight in Hidden."""
        name = t.get("category") or ""
        if name not in (SEEDING, HIDDEN):
            return name
        h = t["hash"].lower()
        parked = (seeds.get(h) or {}).get("home") if name == SEEDING else None
        return parked or getattr(self, "_homes", {}).get(h) or ""

    def _remember_homes(self, torrents):
        """Each torrent's last category outside Seeding and Hidden, so one put out of
        sight is still sorted as its own category's. Automatic's own go back: Sonarr
        follows its downloads by their category, and loses one moved out of it."""
        homes = self.store.get("sorter.homes", {})
        seen = {}
        for t in torrents:
            h = t["hash"].lower()
            cat = t.get("category") or ""
            seen[h] = homes.get(h, "") if cat in (SEEDING, HIDDEN) else cat
            if cat == HIDDEN and h in self._automatic and seen[h]:
                try:
                    self.qbit.post("/api/v2/torrents/setCategory", {"hashes": h, "category": seen[h]})
                except (UpstreamError, AuthRejected) as e:
                    self.log(f"sorter: could not put {t.get('name')} back in {seen[h]}: {e}")
                    continue
                t["category"] = seen[h]
                self.store.event("category", h, f"{t.get('name')}: back in {self.called(seen[h])} -- Automatic's own "
                                                 f"can't be hidden; Sonarr follows them there")
        if seen != homes:
            self.store.put("sorter.homes", seen)
        self._homes = seen

    def _park(self, t, s, cat, state):
        """Into Seeding for the rest of its superseeding, once nothing needs it where it
        is: copied to the NAS, or (Automatic's) in the library. Never mid-copy -- its files
        move with it. Once only: one taken out of Seeding by hand stays where it was put."""
        h = t["hash"].lower()
        if s.get("parked") or not cat or (t.get("category") or "") in ("", SEEDING, HIDDEN):
            return                  # (one in Hidden stays out of sight there)
        if cat.get("automatic"):
            if not self.automatic_done(h):
                return
        elif (state.get(h) or {}).get("status") != "done" or state[h].get("category") != t.get("category"):
            # Not copied yet, or given another category since: its next copy reads its
            # files where they are.
            return
        home = t.get("category")
        try:
            self._qb_create(SEEDING)
            self.qbit.post("/api/v2/torrents/setCategory", {"hashes": h, "category": SEEDING})
            # A category is a place: its files move to Seeding's folder with it.
            self.qbit.post("/api/v2/torrents/setAutoManagement", {"hashes": h, "enable": "true"})
        except (UpstreamError, AuthRejected) as e:
            self.log(f"sorter: could not move {t.get('name')} to {SEEDING}: {e}")
            return
        s.update(home=home, parked=self.now())
        t["category"] = SEEDING
        self.store.event("parked", h, f"{t.get('name')}: in {SEEDING} until its superseeding ends")

    def _unpark(self, t, s):
        """Back to its own category when its superseeding is over and it stays on the
        seedbox: Automatic finds its own there to remove, and one kept on purpose is
        where it belongs."""
        home = s.get("home")
        if s.get("back") or not home or (t.get("category") or "") != SEEDING:
            return
        h = t["hash"].lower()
        try:
            self.qbit.post("/api/v2/torrents/setCategory", {"hashes": h, "category": home})
            self.qbit.post("/api/v2/torrents/setAutoManagement", {"hashes": h, "enable": "true"})
        except (UpstreamError, AuthRejected) as e:
            self.log(f"sorter: could not move {t.get('name')} back to {home}: {e}")
            return
        t["category"] = home
        s["back"] = self.now()
        self.store.event("unparked", h, f"{t.get('name')}: back in {home}, its superseeding over")

    def _give_way(self, known, cats, state, seeds):
        """Superseeding is passive: when the seedbox's room runs short of what its
        unfinished downloads still need, plus the reserve, superseeding torrents that would
        leave once done anyway -- already copied to the NAS, in a category that removes
        torrents -- stop now and are removed, the longest-seeded first, until there is
        room. A torrent kept on purpose, or not yet copied, is never touched."""
        if not self.space:
            return
        yieldable = []
        for h, s in seeds.items():
            t, entry = known.get(h), state.get(h) or {}
            cat = cats.get(self._home(t, seeds) if t else "")
            if not t or s.get("ended"):
                continue
            if s.get("automatic") or (entry.get("status") == "done" and cat and cat.get("remove_after", True)):
                yieldable.append((s.get("since", 0), h, t))
        if not yieldable:
            return
        free = self.space.free()
        if free is None:
            return
        need = self.reserve + sum(int(t.get("amount_left") or 0) for t in known.values() if not qbstate.is_finished(t))
        for _, h, t in sorted(yieldable):
            if free >= need:
                break
            if seeds[h].get("automatic"):
                # Automatic removes its own once their copy is in the library: ending the
                # superseeding is what lets it.
                try:
                    self.qbit.post("/api/v2/torrents/setSuperSeeding", {"hashes": h, "value": "false"})
                except (UpstreamError, AuthRejected):
                    pass
                seeds[h]["ended"] = self.now()
                free += int(t.get("completed") or t.get("size") or 0)
                self.store.event("superseeded", h, f"{t.get('name')}: superseeding stopped early -- the room was needed")
                self._unpark(t, seeds[h])
                continue
            try:
                self.qbit.delete([h])
            except (UpstreamError, AuthRejected) as e:
                self.log(f"sorter: could not remove {t.get('name')}: {e}")
                continue
            seeds[h]["ended"] = self.now()
            state[h].update(status="removed", at=self.now())
            free += int(t.get("completed") or t.get("size") or 0)
            self.store.event("removed", h, f"{t.get('name')}: superseeding stopped early and removed from the "
                                           "seedbox -- the room was needed")

    def _wait(self, entry, h, why):
        if entry.get("why") != why:
            self.store.event("sort_waiting", h, f"{entry['name']}: waiting -- {why}")
        entry.update(status="waiting", why=why, at=self.now())

    # -- will Plex match it? --------------------------------------------------------------
    @staticmethod
    def _movie_names(t, files):
        """The names Plex could read a movie by: its biggest video's file name (what Plex
        reads from a loose file), then the torrent's own name."""
        videos = [(n, s) for n, s in files if n.lower().endswith(VIDEO) and not SAMPLE.search(os.path.basename(n))]
        out = [os.path.basename(max(videos, key=lambda v: v[1])[0])] if videos else []
        return out + ([t["name"]] if t.get("name") else [])

    def check_match(self, t, cat, files, as_name=None):
        """Whether Plex will match this download in `cat`: (True, the name to copy it as,
        or None to keep its own), (False, why not), or (None, why) when there is no
        verdict (no Plex account here, or its search did not answer). A third item is the
        film as Plex lists it, (title, year), when Plex matched a movie: its folder's name."""
        if not self.matcher:
            return None, "no Plex account on the NAS", None
        try:
            if cat["kind"] == MOVIES:
                names = [as_name] if as_name else self._movie_names(t, files)
                for i, n in enumerate(names):
                    words, year = _title_parts(n)
                    hit = self.matcher.find(words, year, "movie") if words else None
                    if hit:
                        # Matched by a name other than the file's own: copied under it, so
                        # the file in the library matches as well.
                        return True, (display_title(n) if as_name or i > 0 else None), tuple(hit)
                words, year = _title_parts(names[0]) if names else ("", None)
                return False, "Plex finds no movie called " + (f"\u201c{words}\u201d" + (f" ({year})" if year else "")
                                                               if words else "anything in its name"), None
            if as_name:
                words, year = _title_parts(as_name)
                if words and (self._find_titled(words, cat) or self.matcher.find(words, year, "show")):
                    return True, display_title(as_name), None
                return False, f"Plex finds no show called \u201c{words or as_name}\u201d", None
            name = t.get("name") or ""
            if self._find_show(name, cat):
                return True, None, None     # the library has it already
            title = show_title(name)
            if title and self.matcher.find(title, None, "show"):
                return True, None, None
            return False, "Plex finds no show called " + (f"\u201c{title}\u201d" if title else "anything in its name"), None
        except MatchUnavailable as e:
            return None, str(e), None

    def _title(self, t, cat):
        """What a person calls it."""
        name = (self._copy_as(t, cat) if cat else None) or t.get("name") or ""
        return (show_title(name) if cat and cat["kind"] == TV else display_title(name)) or name or "something new"

    def _copy_as(self, t, cat):
        """The name Magnet gave it (or the sorter chose) so Plex matches it, in this category."""
        got = self.store.get("sorter.copy_as", {}).get(t["hash"].lower()) or {}
        return got.get("name") if got.get("category") == cat["name"] else None

    def _matches(self, t, cat):
        """False while Plex would not match it (Magnet then asks what to call it). Judged
        once for each category and name, as soon as qBittorrent knows its files; with no
        verdict (Plex not answering) it goes ahead as before."""
        h = t["hash"].lower()
        as_name = self._copy_as(t, cat)
        judged = self.store.get("sorter.matched", {}).get(h) or {}
        if judged.get("category") == cat["name"] and judged.get("as") == (as_name or ""):
            return judged.get("ok", True)
        if not qbstate.has_metadata(t) or qbstate.is_checking(t):
            return True
        files = self._wanted_files(h)
        if not files:
            return True
        ok, said, plex = self.check_match(t, cat, files, as_name)
        if ok is None:
            if self.matcher:
                self.log(f"sorter: could not ask Plex about {t.get('name')}: {said}")
            return True
        unmatched = self.store.get("sorter.unmatched", {})
        if ok:
            if unmatched.pop(h, None) is not None:
                self.store.put("sorter.unmatched", unmatched)
            if said and said != as_name:
                copy_as = self.store.get("sorter.copy_as", {})
                copy_as[h] = {"category": cat["name"], "name": said}
                self.store.put("sorter.copy_as", copy_as)
                as_name = said
                self.store.event("renamed", h, f"{t.get('name')}: copied as {said}, the name Plex matches")
        else:
            unmatched[h] = {"hash": h, "name": t.get("name"), "category": cat["name"], "kind": cat["kind"],
                            "why": said, "suggest": self._suggest(t, cat), "at": self.now()}
            self.store.put("sorter.unmatched", unmatched)
            self.store.event("unmatched", h, f"{t.get('name')}: not copied yet -- {said}")
            self.log(f"sorter: {t.get('name')}: {said}")
        matched = self.store.get("sorter.matched", {})
        matched[h] = {"category": cat["name"], "as": as_name or "", "ok": bool(ok), "plex": list(plex) if plex else None}
        self.store.put("sorter.matched", matched)
        return bool(ok)

    @staticmethod
    def _suggest(t, cat):
        """What the rename box starts with: the title (and year) from the torrent's name."""
        name = t.get("name") or ""
        return display_title(name) if cat["kind"] == MOVIES else (show_title(name) or display_title(name))

    def unmatched_items(self):
        """Movies and TV downloads Plex would not match under their names, oldest first."""
        items = [dict(i, key=h) for h, i in self.store.get("sorter.unmatched", {}).items()]
        items.sort(key=lambda i: i.get("at", 0))
        return {"items": items}

    def unmatched_action(self, key, action, name=None, category=None):
        """rename: try `name` (a movie's "Title (Year)", a show's title); when Plex
        matches it, the download is copied under it. category: give it another category."""
        key = (key or "").lower()
        unmatched = self.store.get("sorter.unmatched", {})
        item = unmatched.get(key)
        if not item:
            raise ValueError("nothing is waiting under that hash")
        if action == "category":
            category = (category or "").strip()
            if not category:
                raise ValueError("which category?")
            try:
                self.qbit.post("/api/v2/torrents/setCategory", {"hashes": key, "category": category})
                self.qbit.post("/api/v2/torrents/setAutoManagement", {"hashes": key, "enable": "true"})
            except (UpstreamError, AuthRejected) as e:
                raise ValueError(f"the seedbox did not take the category: {e}") from None
            del unmatched[key]
            self.store.put("sorter.unmatched", unmatched)
            self.store.event("category", key, f"{item['name']}: category {self.called(category)}")
            return self.unmatched_items()
        if action != "rename":
            raise ValueError("action must be rename or category")
        name = re.sub(r"\s+", " ", (name or "").strip())
        if not name or "/" in name or name in (".", ".."):
            raise ValueError("give it a name")
        t = self._torrent(key)
        cat = next((c for c in self.categories() if c["name"] == item["category"]), None)
        if t is None or cat is None:
            raise ValueError("it is no longer on the seedbox in that category")
        ok, said, plex = self.check_match(t, cat, self._wanted_files(key), as_name=name)
        if ok is None:
            raise ValueError(said)
        if not ok:
            raise ValueError(f"{said} either -- try the title as Plex lists it, with its year")
        copy_as = self.store.get("sorter.copy_as", {})
        copy_as[key] = {"category": cat["name"], "name": said or name}
        self.store.put("sorter.copy_as", copy_as)
        matched = self.store.get("sorter.matched", {})
        matched[key] = {"category": cat["name"], "as": said or name, "ok": True, "plex": list(plex) if plex else None}
        self.store.put("sorter.matched", matched)
        del unmatched[key]
        self.store.put("sorter.unmatched", unmatched)
        self.store.event("renamed", key, f"{item['name']}: copied as {said or name}, which Plex matches")
        return self.unmatched_items()

    # -- where things go ---------------------------------------------------------------
    def plan(self, t, cat, make=True):
        """[(relay source, relay destination folder)], or a string saying why not now
        ("refused: ..." when never). A film's own folder is made unless `make` is False
        (Keep Both puts it in the folder it shares instead)."""
        # Only the files set to download: one episode taken from a season pack is copied
        # alone, never the episodes that were left on the seedbox's list unwanted.
        files = [(f["name"], int(f.get("size") or 0)) for f in self.qbit.files(t["hash"])
                 if f.get("priority", 1) != 0]
        root = self._seedbox_path(t, files)
        if root is None:
            return f"cannot map {t.get('content_path')!r} to the seedbox folder Files sees"
        if master := self._master_in(cat, [t.get("name") or ""] + [n for n, _ in files]):
            return f"refused: {master}"
        check = cat.get("check_files", True)
        approved = t["hash"].lower() in set(self.store.get("sorter.approved", []))
        if check and cat["kind"] in (TV, MOVIES):
            ok, reason, _ = rules.judge(files, check_executables=not approved)
            if not ok:
                return f"refused: {reason}"
        elif check and not approved:
            ok, reason, _ = rules.executables(files)
            if not ok:
                return f"refused: {reason}"
        single = len(files) == 1 and "/" not in files[0][0]
        # Several files with no folder of their own: the content path is the seedbox's
        # whole download folder, so only the torrent's own files may be copied.
        loose = not single and all("/" not in n for n, _ in files)
        base = root

        def src(name):
            # A one-file torrent's content path IS the file; a folder's files sit under it.
            if single:
                return root
            parts = name.split("/", 1)
            return f"{base}/{parts[1]}" if len(parts) == 2 else f"{base}/{name}"

        if cat["kind"] == CUSTOM or not check:
            # As it is: the torrent's folder and everything in it (with the check off,
            # TV and Movies too -- nothing is picked out or left behind).
            size = sum(s for _, s in files)
            dest = self._roomiest(cat["folders"], size)
            if not dest:
                return self._no_room(cat, size)
            return [(src(n), dest) for n, _ in files] if loose else [(root, dest)]
        videos = [(n, s) for n, s in files if n.lower().endswith(VIDEO) and not SAMPLE.search(os.path.basename(n))]
        if not videos:
            return "refused: no video in it apart from samples"
        if cat["kind"] == MOVIES:
            biggest = max(s for _, s in videos)
            keep = [(n, s) for n, s in videos if s >= biggest * 0.4]
            stems = {os.path.splitext(os.path.basename(n))[0] for n, _ in keep}
            subs = [(n, s) for n, s in files if n.lower().endswith(SUBTITLES)
                    and any(os.path.basename(n).startswith(st) for st in stems)]
            # Its .nfo goes with it (never a sample's), under its own name.
            nfos = [(n, s) for n, s in files if n.lower().endswith(".nfo") and not SAMPLE.search(n)]
            size = sum(s for _, s in keep + subs + nfos)
            # Every film has a folder of its own: the one the library has for it already
            # (another version of it), on whichever volume, else a new one.
            name = self._film_name(t, cat, files)
            got = self._movie_dest(cat, name, size, make=make)
            if isinstance(got, str):
                return got
            dest = got[0]
            as_name = self._copy_as(t, cat)
            if as_name:
                names = renamed([n for n, _ in keep], [n for n, _ in subs], as_name)
                return [(src(n), dest, names[n]) for n, _ in keep + subs] + [(src(n), dest) for n, _ in nfos]
            return [(src(n), dest) for n, _ in keep + subs + nfos]
        return self._plan_tv(t, cat, files, videos, src)

    def _film_name(self, t, cat, files):
        """A film's folder name: "Title (Year)" as Plex lists it when its match check found
        it, else the title and year in the name it is copied as, its torrent's name, or its
        biggest video's."""
        judged = self.store.get("sorter.matched", {}).get(t["hash"].lower()) or {}
        plex = judged.get("plex") if judged.get("category") == cat["name"] else None
        if plex and plex[0]:
            return film_folder(plex[0], plex[1])
        for n in [self._copy_as(t, cat), t.get("name")] + self._movie_names({}, files):
            if n and _title_parts(n)[0]:
                return display_title(n)
        return safe_folder(t.get("name") or t["hash"])

    def _movie_dest(self, cat, name, size, volume=None, make=True):
        """(folder, loose) for a film called `name`, or a string saying why not. The copy
        plan and Files' place both choose here, so they never disagree:
        - no year to name a folder by: loose in a Movies root, where the renamers look;
        - the library's folder for the film, on whichever volume (inside a collection folder
          too), when it has one;
        - else a new "Title (Year)" folder directly in a Movies root.
        The root is `volume`'s Movies folder when it has one (a move within a volume adds
        nothing), else the one with the most room. `make` False only says where."""
        same = (lambda p: volume is not None and p.split("/")[:3] == volume.rstrip("/").split("/")[:3])
        root = next((f for f in cat["folders"] if same(f)), None)
        if not FILM_FOLDER.match(name):
            # The renamers would not take a folder without a year for a film's.
            root = root or self._roomiest(cat["folders"], size)
            return (root, True) if root else self._no_room(cat, size)
        if dest := self._film_folder(cat, name):
            if not same(dest) and self._free(dest) - size < self.floor:
                return NoRoom(f"the volume {dest} is on has less than {self.floor // 1000 ** 3} GB free", [dest], size)
            return dest, False
        root = root or self._roomiest(cat["folders"], size)
        if not root:
            return self._no_room(cat, size)
        if self._film_in(f"{root}/{name}"):
            return f"refused: {self._another_film(f'{root}/{name}')}"
        return (self.relay.mkdir(root, name) if make else f"{root}/{name}"), False

    def _another_film(self, folder):
        return f"{folder} holds another film, {film_folder(*self.nfo.film(folder))}, by its movie.nfo"

    def _film_in(self, folder):
        """title_year of the film a folder holds, by its movie.nfo; None where nothing says so."""
        film = self.nfo.film(folder) if self.nfo else None
        return title_year(film_folder(*film)) if film else None

    def _film_folder(self, cat, name):
        """The library's folder for the film `name` names, if it has one: a folder of that
        very name first, else a "Title (Year)" one of the same title and year ("Harbour
        Unlit (1996)"), else one whose movie.nfo names the film; never one whose movie.nfo
        names another. Collection folders (a folder that is no film's, holding film
        folders) are looked inside, a few levels deep. A folder under a release name is not a
        film's folder: the library's renamers never look inside one."""
        want = title_year(name)
        alike, others = None, []
        todo = [(folder, 0) for folder in cat["folders"]]
        while todo:
            folder, depth = todo.pop(0)
            for e in self._browse(folder):
                if not e.get("is_dir"):
                    continue
                if not FILM_FOLDER.match(e["name"]):
                    if depth < COLLECTION_DEPTH and not e["name"].startswith(".") and \
                            not is_extras_dir(e["name"]):
                        todo.append((e["path"], depth + 1))
                    continue
                if e["name"] != name and title_year(e["name"]) != want:
                    others.append(e["path"])
                elif self._film_in(e["path"]) not in (None, want):
                    continue
                elif e["name"] == name:
                    return e["path"]
                elif want[0]:
                    alike = alike or e["path"]
        return alike or next((p for p in others if self._film_in(p) == want), None)

    def _plan_tv(self, t, cat, files, videos, src):
        name = t.get("name") or ""
        placed = self.place_tv(name, cat, episodes(name, files), title=self._copy_as(t, cat))
        if isinstance(placed, str):
            return placed
        return [(src(n), dest) for n, dest in placed]

    def place_tv(self, name, cat, picked, volume=None, dry=False, title=None):
        """[(file, season folder)] for `picked` (from `episodes`), or a string saying why
        not. The show's folder is the one the library already has, on whichever volume;
        a show it does not have gets a new folder, in the TV folder on `volume` when there
        is one there, else the one with the most free space. Folders are made as needed,
        except when `dry`, which only says where things would go."""
        if not picked:
            return "refused: no episode in it says which season it belongs to"
        size = sum(s for n, s, _ in picked if n.lower().endswith(VIDEO))
        same = (lambda p: volume is not None and p.split("/")[:3] == volume.rstrip("/").split("/")[:3])
        # `title`: the show's name as Magnet gave it, so Plex matches it.
        show = self._find_titled(_title_parts(title)[0], cat) if title else self._find_show(name, cat)
        if show is None:
            given = title
            title = _title_parts(title)[0] if title else show_title(name)
            if not title:
                return "refused: no show name in its name"
            root = next((f for f in cat["folders"] if same(f)), None) or self._roomiest(cat["folders"], size)
            if root is None:
                return self._no_room(cat, size)
            folder = safe_folder(given if given and _title_parts(given)[1] else self._canonical(title))
            show = f"{root}/{folder}" if dry else self.relay.mkdir(root, folder)
            existing = []
        else:
            # A move within one volume adds nothing to it; a copy needs the room.
            if not same(show) and self._free(show) - size < self.floor:
                return NoRoom(f"the volume {show} is on has less than {self.floor // 1000 ** 3} GB free", [show], size)
            # Sonarr can know a show whose folder is not made yet.
            if not dry:
                self.relay.mkdir(os.path.dirname(show), os.path.basename(show))
            existing = self._list_dirs(show)
        padded = any(PADDED.match(d) for d in existing)
        out, made = [], {}
        for n, _, season in picked:
            if season not in made:
                folder = next((d for d in sorted(existing) if season_of_dir(d) == season), None)
                folder = folder or standard_name(season, padded)
                made[season] = f"{show}/{folder}" if dry else self.relay.mkdir(show, folder)
            out.append((n, made[season]))
        return out

    def place(self, body):
        """Where a NAS or Mac item's episodes go when Files gives it TV: {show, places:
        [{path, dest}]}, only the episode files and their subtitles. `dry` only says."""
        cat = next((c for c in self.categories() if c["name"] == body.get("category")), None)
        if cat is None:
            raise ValueError(f"no category called {body.get('category')}")
        name = str(body.get("name") or "")
        files = [(str(f["path"]), int(f.get("size") or 0)) for f in body.get("files") or []]
        if master := self._master_in(cat, [name] + [n for n, _ in files]):
            raise ValueError(master)
        if cat["kind"] == MOVIES:
            if not files:
                raise ValueError("nothing in it to place")
            # Every file Files sends (it picks the film and its subtitles) goes to one folder.
            got = self._movie_dest(cat, display_title(name) if _title_parts(name)[0] else safe_folder(name),
                                   sum(z for _, z in files), body.get("volume") or None,
                                   make=not body.get("dry"))
            if isinstance(got, str):
                raise ValueError(got.removeprefix("refused: "))
            folder, loose = got
            return {"folder": folder, "loose": loose, "places": [{"path": n, "dest": folder} for n, _ in files]}
        if cat["kind"] != TV:
            raise ValueError(f"{self.called(cat['name'])} is not placed episode by episode")
        placed = self.place_tv(name, cat, episodes(name, files), body.get("volume") or None,
                               dry=bool(body.get("dry")))
        if isinstance(placed, str):
            raise ValueError(placed.removeprefix("refused: "))
        show = os.path.dirname(placed[0][1])
        return {"show": show, "places": [{"path": n, "dest": d} for n, d in placed]}

    def _find_show(self, name, cat):
        """The relay path of the show's folder, if the library has the show."""
        if self.sonarr:
            try:
                parsed = self.sonarr.get("parse", title=name) or {}
                path = ((parsed.get("series") or {}).get("path") or "").rstrip("/")
                relay = self._relay_path(self.library.to_host(path)) if path and self.library else None
                if relay and any(relay.startswith(f + "/") for f in cat["folders"]):
                    return relay
            except SonarrError:
                pass
        want = norm(show_title(name))
        if not want:
            return None
        for folder in cat["folders"]:
            for d in self._list_dirs(folder):
                if norm(d) == want:
                    return f"{folder}/{d}"
        return None

    def _find_titled(self, title, cat):
        """The relay path of the library's folder for a show of this title, if it has one."""
        want = norm(title)
        if not want:
            return None
        for folder in cat["folders"]:
            for d in self._list_dirs(folder):
                if norm(d) == want:
                    return f"{folder}/{d}"
        return None

    def _canonical(self, title):
        """"Title (Year)" from Sonarr's lookup when it knows the show, else the title."""
        if self.sonarr:
            try:
                hits = self.sonarr.get("series/lookup", term=title) or []
                if hits and norm(hits[0].get("title") or "") == norm(title):
                    return with_year(hits[0]["title"], hits[0].get("year"))
            except SonarrError:
                pass
        return title

    def _list_dirs(self, relay_path):
        host = self._host_path(relay_path)
        here = self.library.from_host(host) if host and self.library else None
        try:
            return [d for d in os.listdir(here) if os.path.isdir(os.path.join(here, d))] if here else []
        except OSError:
            return []

    def _free(self, path):
        volume = "/".join(path.split("/")[:3])
        try:
            return self.relay.free().get(volume, 0)
        except RelayError:
            return 0

    def _roomiest(self, folders, size):
        try:
            free = self.relay.free()
        except RelayError:
            return None
        room = [(free.get("/".join(f.split("/")[:3]), 0), f) for f in folders]
        room = [(b, f) for b, f in room if b - size >= self.floor]
        return max(room)[1] if room else None

    @staticmethod
    def _master_in(cat, names):
        """Why not, when `cat` is automated and one of `names` is a Visionary master's."""
        if not cat.get("automated"):
            return None
        master = next((os.path.basename(n) for n in names if n and is_visionary_master(os.path.basename(n))), None)
        return f"{master} is a Visionary master; masters stay in the manual folders" if master else None

    def _no_room(self, cat, size):
        if not cat["folders"]:
            return f"the category {self.called(cat['name'])} has no NAS folder yet"
        return NoRoom(f"every {self.called(cat['name'])} folder would drop below {self.floor // 1000 ** 3} GB free "
                      f"({size / 1024 ** 3:.1f} GB to copy)", cat["folders"], size)

    # -- paths ---------------------------------------------------------------------------
    def _seedbox_path(self, t, files=None):
        """The torrent's top on the seedbox, as Files sees it: its folder, or its one
        file. qBittorrent's content path is the FILE for a one-file torrent even when
        that file sits in a folder of its own. Taken as the top, the file's path was
        built as ".../film.mkv/film.mkv", which never exists, and the copy waited for
        ever on "its files are moving". `files` (the wanted ones) says where the folder
        ends; without them, the torrent's name does."""
        content = (t.get("content_path") or "").rstrip("/")
        a, b = (x.rstrip("/") for x in self.seedbox_map)
        if content == a:
            return b
        if not content.startswith(a + "/"):
            return None
        path = b + "/" + content[len(a) + 1:]
        if files is not None:
            if len(files) == 1 and "/" in files[0][0]:
                inner = files[0][0].split("/", 1)[1]
                if path.endswith("/" + inner):
                    path = path[:-len(inner) - 1]
        else:
            name = t.get("name") or ""
            if name and os.path.basename(path) != name and os.path.basename(os.path.dirname(path)) == name:
                path = os.path.dirname(path)
        return path

    def relay_folder(self, sonarr_path):
        """Where Files sees a folder Sonarr names, or None."""
        if not sonarr_path or not self.library:
            return None
        return self._relay_path(self.library.to_host(sonarr_path.rstrip("/")))

    def sonarr_folder(self, relay_path):
        """Where Sonarr sees a folder Files names, or None when it is not in a TV library."""
        host = self._host_path((relay_path or "").rstrip("/"))
        return self.library.from_host(host) if host and self.library else None

    def _host_path(self, relay_path):
        for prefix, host in self.relay_map.items():
            if relay_path == prefix or relay_path.startswith(prefix + "/"):
                return host + relay_path[len(prefix):]
        return None

    def _relay_path(self, host_path):
        if not host_path:
            return None
        for prefix, host in self.relay_map.items():
            if host_path == host or host_path.startswith(host + "/"):
                return prefix + host_path[len(host):]
        return None

    def _tell_plex(self, folders):
        if not self.plex:
            return
        for folder in folders:
            host = self._host_path(folder)
            plex_path = None
            for h, p in self.plex_map.items():
                if host and (host == h or host.startswith(h + "/")):
                    plex_path = p + host[len(h):]
            if not plex_path:
                continue
            try:
                when, sections = self._sections
                if self.now() - when > 3600 or not sections:
                    data = self.plex.get("/library/sections") or {}
                    sections = [(d.get("key"), [loc.get("path") for loc in d.get("Location") or []])
                                for d in data.get("Directory") or []]
                    self._sections = (self.now(), sections)
                key = next((k for k, locs in sections if any(plex_path == p or plex_path.startswith(p + "/")
                                                            for p in locs)), None)
                if key:
                    self.plex.refresh(key, plex_path)
            except Exception as e:                 # Plex is told best-effort; the copy stands
                self.log(f"sorter: Plex not told about {folder}: {e}")

    def run(self, interval=30):
        while True:
            try:
                self.tick()
            except Exception as e:
                self.log(f"sorter: {type(e).__name__}: {e}")
            time.sleep(interval)
