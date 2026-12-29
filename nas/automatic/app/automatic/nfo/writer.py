"""The single .nfo writer: the `nfo` thread. Producers only add queue rows (queue.py); this is the
one place that reads, changes and writes movie.nfo / tvshow.nfo.

Each tick takes the due rows folder by folder, applies them in order to that folder's document,
derives the computed parts, and writes the file only when its bytes change. Plex is never waited
on: a file Plex has not analysed yet goes back to the queue with a later due time, and after the
last wait it is described from its name alone."""
import copy
import hashlib
import json
import os
import re
import time
import unicodedata
from contextlib import contextmanager
from dataclasses import fields
from datetime import datetime, timezone

from . import arrange, queue
from .classify import film_state
from .constants import (AUTOMATIC, CHECKS_KEPT, NFO_MOVIE, NFO_SHOW, OWNER, VIDEO_EXTS, is_extra_video, is_extras_dir,
                        is_hidden)
from .evidence import (EVIDENCE_SOURCES, HEADER, IDENTITY, LEARNED_KEY, add_finding, format_ids, format_states, parse_ids,
                       parse_states)
from .lists import counts
from .magnets import public_magnet
from .match import FLOOR_ATTRS
from .doc import (Found, Keep, Link, MadeFrom, MovieDoc, NfoUnreadable, Quality, Search, Season, ShowDoc, Episode,
                  UniqueId, Version, derive, read_doc, render, link_from_xml, link_xml)
from .queue import NAME
from .release import SEASONS, parse_release
from .scoring import rate
from .step1 import AUDIO_CODECS, LAYOUTS, describe, stream_hdr
from .types import Check
from .units import awaits_check, chosen_units, covers, episode_key, is_chosen, list_of

# Minutes before each new look at a file Plex has not analysed; after the last, the name alone.
READY_WAITS_MIN = (2, 5, 15, 30, 60, 120, 240, 480, 1440)
EXPECT_DAYS = 7
LOOSE_WAIT_S = 86400
WRITE_RETRY_S = 60
MARK_WAIT_S = 600            # what the owner decided about a folder that has no file yet: looked at this often,
MARK_DAYS = 30               # and given up after this long
UNREADABLE_WAIT_S = 3600     # an unreadable .nfo, or an unmounted volume: its rows look again hourly
SPLIT_WAIT_S = 3600          # a split item (two folders, or ids another .nfo has): its rows look again hourly
SPLIT_OK_KEY = "nfo.split_ok"   # targets or ids the hub cleared: a legitimate split gets its .nfo
RECORDED_EVIDENCE = ("fps", "scan", "language")   # Task 21's MediaInfo values beside the floor (12-22)
SKIP_KEY = "nfo.skip"           # folders the writer leaves alone for now (the hub's): their rows wait
KEEP_WRITTEN_DAYS = 7
TMP_SUFFIX = ".magnet-tmp"
WRITER_AT = "nfo.writer_at"      # when the writer last finished a tick
PLEX_KINDS = ("arrival", "process")
SPLIT_SINCE_KEY = "nfo.split_since"     # {target: when its hold began}
SPLIT_HOLD_S = 24 * 3600
YEARS_APART = 1              # Plex's, Sonarr's and a folder's year for one show may differ by this much
LOOKUP_COST = 5                # the requests one Plex lookup may take; one for a file the index has
QUIET_KINDS = ("episodes", "mark")      # rows that wait while someone watches on Plex, as the backlog does
BACKLOG_REASONS = ("sweep", "backfill", "plex-listed", "again")    # process rows that wait while someone watches on Plex
NAME_ONLY_KEY = "nfo.name_only"     # {relay file: {target, kind[, by_hand]}}: entries written from the name alone
NAME_ONLY_EVERY_S = 3600            # how often Plex's index is asked about them (it is cached an hour)


# ---- posted attention items (kv "attention.posted"; GET /v1/activity lists them) ----------------
def attention_post(store, key, title, detail, clock=time.time):
    item = {"key": key, "title": title, "detail": detail, "at": clock()}
    store.update("attention.posted", lambda posted: {**(posted or {}), key: item})


def attention_clear(store, key):
    store.update("attention.posted", lambda posted: {k: v for k, v in (posted or {}).items() if k != key})


# ---- small helpers ---------------------------------------------------------------------------
def _iso_local(t):
    return datetime.fromtimestamp(t).astimezone().isoformat(timespec="seconds")


def _iso_utc(t):
    return datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _ids(doc):
    return [f"{u.type}://{u.value}" for u in doc.ids if u.type and u.value]


def _states_text(states):
    """A link row's states (a dict, or a states string) as the .nfo writes them."""
    return format_states(states if isinstance(states, dict) else parse_states(str(states or "")))


def _same_film(a, b):
    ra, rb = parse_release(a), parse_release(b or "")
    key = (lambda t: re.sub(r"[^a-z0-9]", "", (t or "").lower()))
    return bool(key(ra.title)) and key(ra.title) == key(rb.title) and (rb.year is None or ra.year == rb.year)


def _rel(target, path):
    base = target.rstrip("/") + "/"
    return path[len(base):] if path.startswith(base) else path


def _dir(rel):
    return rel.rsplit("/", 1)[0] if "/" in rel else ""


def _base(path):
    return path.rsplit("/", 1)[-1]


SHOW_FOLDER = re.compile(r'^(?P<t>.+?) \((?P<y>(?:19|20)\d{2})\)(?: .+)?$')
# Words in a show's folder that say how the copy looks, and which seasons it holds, not which version it is.
QUALITY_WORD = re.compile(r"\d{3,4}[pi]|[48]k|uhd|f?hd|sdr|hdr(?:10)?\+?|dv|dovi|dolby|ai|ai-enhanced|upscaled?|remux|"
                          r"blu-?ray|bd|dvd(?:rip)?|web(?:-?(?:dl|rip))?|hdtv|[xh]26[45]|hevc|avc|av1|\d+-?bit|\d+fps", re.I)
SEASON_WORD = re.compile(r"s\d+(?:-s?\d+)?|seasons?|series|\d+(?:-\d+)?|complete|and|the", re.I)
SEASON_DIR = re.compile(r'^season[\s._-]*0*(\d{1,3})$', re.I)
SEASON_NUMBER = re.compile(r'^E?(\d{1,3})(?=[\s._-])', re.I)


def _show_name(target):
    """A show's title and year from its folder: "Example Show (2016)" is ("Example Show", 2016). The first year
    ends the title: what follows it is a version, a release's tags, or the year once more."""
    m = SHOW_FOLDER.match(_base(target))
    return (m.group("t"), int(m.group("y"))) if m else (_base(target), None)


def _words(name):
    """A title's words, for comparing: no accents, no punctuation, "&" as "and"."""
    text = unicodedata.normalize("NFKD", (name or "").replace("&", " and "))
    text = "".join(c for c in text if not unicodedata.combining(c)).replace("'", "").replace("\u2019", "")
    return re.findall(r"[^\W_]+", text.lower())


def show_mark(folder, title):
    """The words a show's folder has beyond its title, up to its first quality word, years and seasons left out:
    "Superfan Episodes". They say which version of the show it is; after a quality word come a release's tags.
    A folder's year ends its title, whatever Plex calls the show, so then only words after the year count.
    "" when the folder does not begin with the title."""
    folder, title = _base(folder), _show_name(title)[0]
    country = re.search(r"\(([^()]*)\)\s*$", title)
    name = _words(title[:country.start()] if country else title)
    spoken = [w for w in re.split(r"[\s._]+", folder) if _words(w)]
    n = 0
    while spoken and n < len(name) and _words(spoken[0]) == name[n:n + len(_words(spoken[0]))]:
        n += len(_words(spoken.pop(0)))
    if n < len(name):
        return ""
    year = SHOW_FOLDER.match(folder)
    if year:
        spoken = folder[year.end("y") + 1:].split()
    skip, mark = set(_words(country.group(1))) if country else set(), []
    for w in spoken:
        bare = w.strip("()[],-")
        if QUALITY_WORD.fullmatch(bare):
            break
        if not SEASON_WORD.fullmatch(bare) and not set(_words(w)) <= skip:
            mark.append(w)
    return " ".join(mark)


def _same_name(folder, title):
    """Whether a folder's name and Plex's title can be one item: either holds all words of the other."""
    a, b = set(_words(folder)), set(_words(re.sub(r"\s*\([^()]*\)\s*$", "", title or "")))
    return not a or not b or a <= b or b <= a


def _old_show_name(target):
    """The title written before 12-22, read through the TV branch, which keeps the folder's year in it."""
    return parse_release(_base(target) + " S01E01.mkv").title or _base(target)


def _season_folder_key(rel):
    """(season, episodes) for a file its Season folder numbers only by its start, as Plex's scanner does
    (Torrents, 12-22): "Season 01/E01 - Show S01 Film Cut.mkv", "Season 2/02 The Long Arc Film Cut.mkv"."""
    parts = rel.split("/")
    sm = SEASON_DIR.match(parts[-2]) if len(parts) > 1 else None
    em = SEASON_NUMBER.match(parts[-1])
    return (int(sm.group(1)), (int(em.group(1)),)) if sm and em else None



def _near(a, b):
    """Two years that can be one show's; an unknown one can."""
    return not a or not b or abs(a - b) <= YEARS_APART


def _unique_ids(guids):
    pairs = [g.split("://", 1) for g in guids if "://" in g]
    return [UniqueId(t, v, "true" if i == 0 else "") for i, (t, v) in enumerate(pairs)]


def _link_num(ln):
    return int(ln.id[1:]) if ln.id[1:].isdigit() else 0


def _next_id(doc):
    return f"L{max((_link_num(ln) for ln in doc.links + doc.history), default=0) + 1}"


def _all_entries(doc):
    if isinstance(doc, MovieDoc):
        return list(doc.versions)
    return [e for s in doc.seasons for e in s.episodes] + list(doc.extras)


def _release_kept(old, entry):
    """The release a file came from, which only its arrival tells: the same file described again keeps it."""
    return old.release if (old.file, old.size) == (entry.file, entry.size) else ""


def _used_streams(d):
    """Whether describe applied Plex's streams: not to a stack part, an extra, or a file Plex
    has not matched (no year), whose fields stay what the name says."""
    return d.keep_name not in ("stack", "extra", "no-plex")


def _quality_from(d, plex_used, streams=None):
    q = Quality.from_release(d.release, source_from=d.source_from, width=str(d.width or ""))
    if plex_used:
        # Plex's streams say so: SDR and no Dolby Vision are known, not unknown.
        q.hdr = d.release.hdr or "none"
        q.dv = "true" if d.release.dv else "false"
        if streams is None:
            proven = {"hdr": "evidenced", "dv": "evidenced"}
        else:       # evidenced only where the streams prove it; a word only the name states stays stated
            proven = {a: "evidenced" for a, ok in (("hdr", stream_hdr(streams) == q.hdr),
                                                   ("dv", bool(streams.dovi) == (q.dv == "true"))) if ok}
        if streams is not None and streams.audio_language:
            q.language = streams.audio_language
            proven["language"] = "evidenced"
        q.states = format_states(proven)
        if streams is not None:
            # A plain frame rate; whether it is interlaced is its own attribute.
            q.fps = streams.frame_rate or ""
            q.scan = streams.scan_type if streams.scan_type in ("progressive", "interlaced") else ""
            q.audio_languages, q.subtitles = ", ".join(streams.audio_languages), ", ".join(streams.subtitles)
            q.runtime = str(streams.runtime or "")
            # What is still open of the sound. Only here: a file's new name is made from the Release.
            if not q.audio:
                q.audio = AUDIO_CODECS.get(streams.audio_codec.lower(), "")
                q.atmos = "true" if q.audio and streams.audio_atmos else q.atmos
            q.channels = q.channels or LAYOUTS.get(streams.audio_channels, "")
    return q


OWN_ATTRS = ("source_from", "width", "fps", "states", "language", "audio_languages", "subtitles", "runtime")   # the file's, not its name's


def _fill_unknown(q, known):
    """A link's quality is what its name says; what the name leaves unknown is the file's, since
    the file came from that torrent."""
    for f in fields(Quality):
        if not getattr(q, f.name) and getattr(known, f.name) and f.name not in OWN_ATTRS:
            setattr(q, f.name, getattr(known, f.name))
    if q.source_from == "unknown" and q.source:
        q.source_from = known.source_from


def _link_units(name, is_show, entry_key):
    """(kind, covers, grows) from a torrent name. `grows`: the name does not say what it holds,
    so covers gains each file that arrives from it."""
    if not is_show:
        return "movie", "", False
    r = parse_release(name)
    if r.episodes or r.air_date:
        return "episode", episode_key(r.season or 0, r.episodes, r.air_date), False
    if r.pack == "multi-season":
        m = SEASONS.search(name)
        return "multi-season", f"S{int(m.group(1)):02d}-S{int(m.group(2)):02d}", False
    if r.pack == "season-pack" and r.season is not None:
        return "season-pack", f"S{r.season:02d}", False
    if r.pack == "complete-series":
        return "complete-series", "", True
    return "episode", "", True


def _grow(covers, unit):
    parts = [p for p in covers.split(",") if p.strip()]
    if unit and unit not in parts:
        parts.append(unit)
    return ",".join(parts)


class _Open:
    """One .nfo read for this tick: its document, where it lives, and what is on disk now."""

    def __init__(self, target, kind, disk, doc, on_disk):
        self.target, self.kind, self.disk, self.doc, self.on_disk = target, kind, disk, doc, on_disk
        self.touched = False
        self.split = ()             # Plex keeps the item in these folders, some of them not this one
        self.unlike = ""            # Plex's name for the item, when its folder is called something else
        self.names = {}             # {file: (the name it should have, who asked, why it keeps its own)}

    @property
    def nfo(self):
        return os.path.join(self.disk, NFO_SHOW if self.kind == "show" else NFO_MOVIE)


class _Hold(Exception):
    """A new .nfo that must not be written yet: the item it would describe is split."""


class _Defer(Exception):
    """The row cannot be applied now; (state, due) says when to try again."""

    def __init__(self, state, due, bump=True):
        super().__init__(state)
        self.state, self.due, self.bump = state, due, bump    # bump: the wait counts as one of its tries


class _Missing(Exception):
    """The .nfo's folder is not on the NAS (its volume is): its rows wait a while, then fail."""


class _Fail(Exception):
    pass


def _ts(iso):
    """An ISO time as a timestamp; 0 for empty or unreadable."""
    try:
        return datetime.fromisoformat(iso).timestamp() if iso else 0.0
    except ValueError:
        return 0.0

class NfoWriter:
    def __init__(self, store, roots, plex, qbit, log, clock=time.time, batch_folders=20, plex_calls=40, rename=None,
                 paths=None, streaming=None, created_log=None, series=None, moving=None, lists=None):
        self.store, self.roots, self.plex, self.qbit, self.log = store, roots, plex, qbit, log
        # G1's rollback list: every .nfo this writer creates, as JSON lines {"at", "path"} (the
        # relay path), each written before its file is made. Never pruned. None: no list.
        self.created_log = created_log
        self.streaming = streaming      # someone is watching on Plex: the backlog's writes wait
        self.clock, self.batch_folders, self.plex_calls, self.rename = clock, batch_folders, plex_calls, rename
        # rename(folder, file, the name it should have, who asked, why it keeps its own): nfo.rename.Renamer.offer,
        # called once the .nfo is written. None: no file gets another name.
        self.paths = paths              # relay path -> the container's path; None: they are the same
        self.series = series or (lambda target, doc: None)  # (a show's folder, its document) -> Sonarr's series record
        self.moving = moving or (lambda paths: "")          # why a move has a hand in one of these folders, or ""
        self.lists = lists              # lists.Lists: every show's episode list, or None
        self._gone = set()
        self._timeless = set()          # titles whose folder could not be given its time back: named once
        self._name_only_at = float("-inf")

    # ---- the loop ----------------------------------------------------------------------------
    def run(self, interval=60):
        while True:
            self.round()
            time.sleep(interval)

    def round(self):
        """One tick, and the time it finished (watch.WriterWatch reports a writer that finishes none)."""
        try:
            self.tick()
            self.store.nfo_prune(self.clock() - KEEP_WRITTEN_DAYS * 86400)
            self.store.put(WRITER_AT, self.clock())
        except Exception as e:          # the thread must outlive any one bad folder
            self.log(f"nfo: tick failed: {e}")

    def tick(self):
        if self.store.get("paused", False):
            return 0
        now = self.clock()
        self._prune_expect(now)
        self._budget = self.plex_calls * LOOKUP_COST
        self._gone = set()              # rows a move absorbed this tick: no other folder applies them
        self._refresh_name_only(now)
        folders = {}
        wait = BACKLOG_REASONS + QUIET_KINDS if self._streaming() else ()       # each write makes Plex scan its folder
        for row in self.store.nfo_due(now, self.batch_folders * 50, but=wait):
            if row["target"] in folders or len(folders) < self.batch_folders:
                folders.setdefault(row["target"], []).append(row)
        written = 0
        for target, rows in folders.items():
            written += self._folder(target, sorted(rows, key=lambda r: r["id"]), now)
        return written

    def _streaming(self):
        try:
            return bool(self.streaming and self.streaming())
        except Exception as e:
            self.log(f"nfo: the stream check failed: {e}")
            return False

    # ---- one folder --------------------------------------------------------------------------
    def _folder(self, target, rows, now):
        rows = [r for r in rows if r["id"] not in self._gone]
        loose = [r for r in rows if r["body"].get("loose")]
        if loose:
            # Waiting for W2 to put it in a folder is not a try: Plex's tries start after.
            self.store.nfo_mark([r["id"] for r in loose], "waiting", due=now + LOOSE_WAIT_S, bump=False)
            rows = [r for r in rows if not r["body"].get("loose")]
        rest, moved = [], False
        for r in rows:
            b = r["body"]
            if r["kind"] == "moved" and b.get("is_dir") and b.get("src", "").rstrip("/") == target.rstrip("/"):
                self._move_folder(r, target.rstrip("/"), b["dest"].rstrip("/"))
                moved = True
            else:
                rest.append(r)
        if not rest or moved:
            return 0                            # after a folder move its other rows follow it (nfo_repath)
        if target.rstrip("/") in {t.rstrip("/") for t in self.store.get(SKIP_KEY) or []}:
            # Left alone until the hub takes it off the list; a folder move above still goes through.
            self.store.nfo_mark([r["id"] for r in rest], "waiting", due=now + SPLIT_WAIT_S, bump=False)
            return 0
        held = self._needs_folder(target, now)
        if held is None:
            return 0                            # out of Plex calls to ask: its rows keep their turn
        if held:
            self.store.nfo_mark([r["id"] for r in rest], "waiting", due=now + LOOSE_WAIT_S, bump=False)
            return 0
        self._open, self._absorbed = {}, set()
        try:
            here = self._doc(target)
        except _Defer as d:                     # an unreadable .nfo, or the volume is not mounted
            self.store.nfo_mark([r["id"] for r in rest], d.state, due=d.due, bump=d.bump)
            return 0
        except _Missing:
            for r in rest:                      # a move may still say where it went
                if r["kind"] in queue.OWNER_KINDS:
                    d = self._mark_early(r, now)
                    self.store.nfo_mark([r["id"]], d.state, due=d.due, bump=d.bump)
                elif r["tries"] < len(READY_WAITS_MIN):
                    self.store.nfo_mark([r["id"]], "waiting", due=now + READY_WAITS_MIN[r["tries"]] * 60)
                else:
                    self.store.nfo_mark([r["id"]], "failed")
            return 0
        except _Fail:
            self.store.nfo_mark([r["id"] for r in rest], "failed")
            return 0
        done, later, failed = [], [], []
        blocked = False
        for r in sorted(rest, key=lambda r: r["kind"] == "mark"):       # a mark waits for the show's first file
            if blocked:
                break
            try:
                self._apply(here, r, now)
                done.append(r)
            except _Defer as d:
                later.append((r, d))
                if d.state == "queued":         # out of Plex calls: keep this folder's order
                    blocked = True
            except Exception as e:                 # _Fail, or a row no code expected: it fails alone
                self.log(f"nfo: {r['kind']} for {target}: {type(e).__name__}: {e}")
                failed.append(r)
        written = 0
        try:
            for o in self._open.values():
                if o.touched or o is here and done:
                    written += self._save(o, now, index_only=not o.touched and
                                          all(r["kind"] == "reread" for r in done))
        except _Hold:
            # Nothing is written: its rows (and their magnets) wait for the hub to clear it.
            self.store.nfo_mark([r["id"] for r in done], "waiting", due=now + SPLIT_WAIT_S, bump=False)
            done = []
        except OSError as e:
            self.log(f"nfo: could not write {here.nfo}: {e}")
            self.store.nfo_mark([r["id"] for r in done], "queued", due=now + WRITE_RETRY_S)
            done = []
        if done:
            self.store.nfo_mark(sorted(self._absorbed), "written")
            self._gone |= self._absorbed
        self.store.nfo_mark([r["id"] for r in done if r["id"] not in self._absorbed], "written")
        self.store.nfo_mark([r["id"] for r in failed if r["id"] not in self._absorbed], "failed")
        for r, d in later:
            if d.state != "queued" and r["id"] not in self._absorbed:
                self.store.nfo_mark([r["id"]], d.state, due=d.due, bump=d.bump)
        return written

    def _mark_early(self, r, now):
        """What to do with a mark whose show has no file yet: it waits, and is given up after MARK_DAYS."""
        at = r["body"].get("at", now)
        if now - (_ts(at) if isinstance(at, str) else at) <= MARK_DAYS * 86400:
            return _Defer("waiting", now + MARK_WAIT_S, bump=False)
        self.log(f"nfo: what was marked for {r['target']} is dropped: it had no file in {MARK_DAYS} days")
        return _Defer("failed", 0)

    def _disk(self, relay):
        return self.paths.to_disk(relay) if self.paths else relay

    def _doc(self, target):
        """The document for this folder, read once per tick; _Fail when it cannot be read."""
        if target in self._open:
            return self._open[target]
        got = self.roots().target(target.rstrip("/") + "/" + NFO_MOVIE)
        disk = self._disk(target)
        if not got or got[0] != target.rstrip("/") or not disk:
            raise _Fail(f"{target} is not a library folder")
        kind = got[1]
        if not os.path.isdir(disk):
            roots = self.roots()
            root = next((r for r in list(roots.movies) + list(roots.tv) if target.startswith(r.rstrip("/") + "/")),
                        None)
            if root is None or not os.path.isdir(self._disk(root) or ""):
                raise _Defer("waiting", self.clock() + UNREADABLE_WAIT_S, bump=False)   # not mounted
            raise _Missing(target)              # never made here: a .nfo is written only into its folder
        nfo = os.path.join(disk, NFO_SHOW if kind == "show" else NFO_MOVIE)
        key = "nfo-unreadable-" + hashlib.sha1(target.encode()).hexdigest()[:8]
        try:
            doc = read_doc(nfo)
        except NfoUnreadable as e:
            self.store.event("nfo_unreadable", "", f"{target}: {e}")
            attention_post(self.store, key, f"Magnet cannot read {_base(target)}'s .nfo",
                           f"{nfo} is not valid XML. Magnet leaves it alone until it is fixed or removed.",
                           self.clock)
            # Its rows (and their magnets) wait for the fix; waiting is not one of their tries.
            raise _Defer("waiting", self.clock() + UNREADABLE_WAIT_S, bump=False)
        attention_clear(self.store, key)
        foreign_key = "nfo-foreign-" + hashlib.sha1(target.encode()).hexdigest()[:8]
        if doc is not None and not doc.marked and not self._created_here(target.rstrip("/") + "/" + _base(nfo)):
            # Another tool's .nfo (the hub, 12-22): never rewritten. Its rows wait, as for an unreadable one.
            self.store.event("nfo_foreign", "", f"{target}: {_base(nfo)} has no <magnet> element")
            attention_post(self.store, foreign_key, f"Magnet leaves {_base(target)}'s .nfo alone",
                           f"{nfo} was made by another tool (it has no <magnet> element). Magnet does not change "
                           "it; this folder waits until that file is removed.", self.clock)
            raise _Defer("waiting", self.clock() + UNREADABLE_WAIT_S, bump=False)
        attention_clear(self.store, foreign_key)
        on_disk = None
        if doc is not None:
            with open(nfo, "rb") as f:
                on_disk = f.read()
        else:
            doc = ShowDoc() if kind == "show" else MovieDoc()
            for r in self.store.nfo_kept(target.rstrip("/")):       # its .nfo or its folder was lost
                (doc.history if r["history"] else doc.links).append(link_from_xml(r["body"]))
        o = self._open[target] = _Open(target.rstrip("/"), kind, disk, doc, on_disk)
        if kind == "show" and doc.title and doc.year is None and doc.title == _old_show_name(target):
            name = _show_name(target)
            if name != (doc.title, doc.year):
                doc.title, doc.year = name      # written before 12-22 with the folder's year in its title
                o.touched = True
        return o

    def _created_here(self, relay_nfo):
        """True when nfo-created.jsonl lists this .nfo: Magnet made it (read again when the list changes)."""
        try:
            mtime = os.stat(self.created_log).st_mtime if self.created_log else None
        except OSError:
            return False
        if mtime is None:
            return False
        if getattr(self, "_created", (None,))[0] != mtime:
            paths = set()
            with open(self.created_log) as f:
                for line in f:
                    try:
                        paths.add(json.loads(line).get("path", ""))
                    except ValueError:
                        continue
            self._created = (mtime, paths)
        return relay_nfo in self._created[1]

    def _list_created(self, relay_nfo, now):
        line = json.dumps({"at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now)), "path": relay_nfo})
        fd = os.open(self.created_log, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o640)
        try:
            os.write(fd, (line + "\n").encode())      # one write per line: lines never interleave
            os.fsync(fd)
        finally:
            os.close(fd)

    def _hold_split(self, o):
        """One item in two folders (Plex keeps it in both, or another folder's .nfo has its ids): each folder
        gets its own .nfo for its own files. A new one waits while a move of either is open, for its first 24
        hours, and while Plex calls this folder's item something else, unless the hub cleared it (SPLIT_OK_KEY)."""
        ids = _ids(o.doc)
        cleared = set(self.store.get(SPLIT_OK_KEY) or [])
        name, key = _base(o.target), "nfo-split-" + hashlib.sha1(o.target.encode()).hexdigest()[:8]
        attention_clear(self.store, key.replace("-split-", "-second-"))         # its name before 12-22's rule
        others = sorted({f for f in o.split if f != o.target}
                        | {t for t in self.store.nfo_ids_elsewhere(ids, o.target) if self._has_nfo(t, o.kind)})
        ok = not others or o.target in cleared or any(i in cleared for i in ids)
        since = self.store.get(SPLIT_SINCE_KEY) or {}
        why = "" if ok else self._why_hold(o, others, since.get(o.target))
        if not why:
            attention_clear(self.store, key)
            if o.target in since:
                self.store.update(SPLIT_SINCE_KEY, lambda v: {k: t for k, t in (v or {}).items() if k != o.target})
            return
        if o.target not in since:
            self.store.update(SPLIT_SINCE_KEY, lambda v: {**(v or {}), o.target: self.clock()})
        attention_post(self.store, key, f"{name} is in more than one folder",
                       f"It is also in {', '.join(others)}. Magnet writes no .nfo in {o.target} yet: {why}.", self.clock)
        self.store.event("nfo_held_split", "", o.target)
        raise _Hold(o.target)

    def _why_hold(self, o, others, since):
        if o.unlike:
            return f"Plex calls it {o.unlike}. The hub or the NAS hub clears it"
        if since is None or self.clock() - since < SPLIT_HOLD_S:
            return "it waits 24 hours, in case a move is not finished"
        try:
            return self.moving([o.target, *others])
        except Exception as e:
            self.log(f"nfo: cannot tell whether {o.target} is being moved: {e}")
            return "Magnet cannot tell whether a move is still open"

    def _has_nfo(self, target, kind):
        """Whether that folder has a .nfo of this kind: TMDB and TVDB count films and shows apart, so a film can have a show's number."""
        disk = self._disk(target)
        return bool(disk) and os.path.exists(os.path.join(disk, NFO_SHOW if kind == "show" else NFO_MOVIE))

    def _files_of(self, infohash):
        """The file list a check read for a torrent ([[name, size], ...]), else None."""
        from .check import link_files
        return (link_files(self.store, infohash) or {}).get("files")

    @contextmanager
    def _folder_time_kept(self, target, *ours):
        """The title's folder keeps its time while these files of ours in it are written. Plex refreshes a title whose folder is newer
        than its last refresh, and may pick other pictures then. What else came into the folder meanwhile stays new to it."""
        folder, names = os.path.dirname(ours[0]), {os.path.basename(p) for p in ours}

        def others():
            with os.scandir(folder) as it:
                found = {e.name: e.stat(follow_symlinks=False) for e in it if e.name not in names}
            return {name: (st.st_size, st.st_mtime_ns) for name, st in found.items()}

        def unchanged():
            try:
                return others() == there
            except OSError:
                return False                            # not sure: a refresh too many is better than a subtitle Plex misses
        try:
            there, was = others(), os.stat(folder)      # in this order: what lands in between is seen below
        except OSError:
            there = was = None                          # a file left while we looked: the .nfo is written all the same
        try:
            yield
        finally:
            try:
                if was and unchanged():
                    os.utime(folder, ns=(was.st_atime_ns, was.st_mtime_ns))
                    if not unchanged():                 # it landed just before that
                        os.utime(folder)
            except OSError as e:
                if target not in self._timeless:
                    self._timeless.add(target)
                    self.log(f"nfo: {target} keeps no time of its own ({type(e).__name__}); Plex may refresh it")

    def _save(self, o, now, index_only=False):
        """Derive, render, and write when the bytes change. Returns 1 when the file was written."""
        if o.on_disk is None and not _all_entries(o.doc) and not o.doc.links and not o.doc.history:
            return 0
        if o.on_disk is None:
            self._hold_split(o)
        wrote = 0
        why = (self.store.nfo_item(o.target) or {}).get("reason") or ""
        whole = not index_only or o.on_disk is None
        if whole:
            if self.lists and o.kind == "show":
                doc = copy.deepcopy(o.doc)
                if self._with_lists(o.target, "apply", doc) is not False:       # else: as it was before it failed
                    o.doc = doc
            derive(o.doc, files_of=self._files_of)
            why = rate(o.doc, self.store, o.target)
            old = o.doc.written
            if render(o.doc) != o.on_disk:
                o.doc.written = _iso_local(now)
                data = render(o.doc)
                tmp = o.nfo + TMP_SUFFIX
                if o.on_disk is None and self.created_log:
                    self._list_created(o.target.rstrip("/") + "/" + os.path.basename(o.nfo), now)
                with self._folder_time_kept(o.target, o.nfo, tmp):
                    try:
                        with open(tmp, "wb") as f:
                            f.write(data)
                            f.flush()
                            os.fsync(f.fileno())
                        os.replace(tmp, o.nfo)
                    except OSError:
                        o.doc.written = old
                        if os.path.exists(tmp):
                            os.remove(tmp)
                        raise
                o.on_disk, wrote = data, 1
        st = os.stat(o.nfo)
        self.store.nfo_index(o.target, o.kind, o.doc.summary.redownload, why, st.st_size, st.st_mtime,
                             counts(o.doc) if o.kind == "show" else "")
        self.store.nfo_links_set(o.target, self._link_rows(o.doc))
        self.store.nfo_keep(o.target, [(ln.id, False, link_xml(ln)) for ln in o.doc.links]
                            + [(ln.id, True, link_xml(ln, True)) for ln in o.doc.history])
        self.store.nfo_ids_set(o.target, _ids(o.doc))
        if whole and self.lists and o.kind == "show":
            self._with_lists(o.target, "saved", o.doc, bool(wrote))
        for file, asked in o.names.items():
            try:
                self.rename(o.target, file, *asked)
            except Exception as e:                  # its .nfo is written, and that is what the rows were for
                self.log(f"nfo: no name could be asked for {o.target}/{file}: {type(e).__name__}: {e}")
        return wrote

    def _with_lists(self, target, call, *args):
        """One call to the episode lists; False when it fails, which never keeps a .nfo from being written."""
        try:
            return getattr(self.lists, call)(target, *args)
        except Exception as e:
            self.log(f"nfo: the episode list of {target} ({call}): {type(e).__name__}: {e}")
            return False

    def _refresh_name_only(self, now):
        """Entries written from the name alone (Plex did not list the file in time) are written again
        once Plex's index lists the file (the hub, 12-22): a name-only entry is never final."""
        listed = getattr(self.plex, "listed", None)
        if listed is None or now - self._name_only_at < NAME_ONLY_EVERY_S:
            return
        self._name_only_at = now
        waiting = self.store.get(NAME_ONLY_KEY, {}) or {}
        kept = {}
        for path, e in waiting.items():
            disk = self._disk(path)
            if not disk or not os.path.isfile(disk):
                continue                        # moved or removed: those rows describe it again
            try:
                if listed(path, e.get("kind", "movie")):
                    st, by_hand = os.stat(disk), bool(e.get("by_hand"))
                    self.store.nfo_enqueue(*queue.refresh(e["target"], path, size=st.st_size, mtime=int(st.st_mtime),
                                                          by_hand=by_hand), over=by_hand)
                    continue
            except Exception as ex:
                self.log(f"nfo: Plex index for {path} failed: {ex}")
            kept[path] = e
        if kept != waiting:
            self.store.put(NAME_ONLY_KEY, kept)

    def _note_name_only(self, path, o, name_only, by_hand=False):
        waiting = self.store.get(NAME_ONLY_KEY, {}) or {}
        if name_only and by_hand and path in waiting:
            return                              # its arrival's own second look is still to come
        if name_only:
            waiting[path] = {"target": o.target, "kind": o.kind, **({"by_hand": True} if by_hand else {})}
        elif path in waiting:
            del waiting[path]
        else:
            return
        self.store.put(NAME_ONLY_KEY, waiting)

    def _name_only_moved(self, src, dest):
        """A file or folder went from src to dest: its entries from the name alone are still to be written again."""
        waiting = self.store.get(NAME_ONLY_KEY, {}) or {}
        now_at = {p: dest + p[len(src):] for p in waiting if p == src or p.startswith(src + "/")}
        if now_at:
            self.store.put(NAME_ONLY_KEY, {now_at.get(p, p): {**e, "target": (self.roots().target(now_at[p]) or [e["target"]])[0]}
                                           if p in now_at else e for p, e in waiting.items()})

    def _plex_had_its_chance(self, path, disk, is_show, now):
        """A file on the NAS for more than a day that Plex's full index does not list: waiting
        longer would only delay its entry (a backfill's extras, episodes Plex never matched).
        A copy that kept its old mtime landed when its ctime says."""
        absent = getattr(self.plex, "known_absent", None)
        try:
            st = os.stat(disk)
            return bool(absent) and max(st.st_mtime, st.st_ctime) < now - 86400 and \
                absent(path, "show" if is_show else "movie")
        except Exception as e:
            self.log(f"nfo: Plex index for {path} failed: {e}")
            return False

    def _needs_folder(self, target, now):
        """A Movies target that is not one film's folder (several films, or a collection
        folder holding film folders) gets no movie.nfo: its rows wait like loose ones, and it is
        counted once in kv nfo.needs_folder until it is sorted into folders."""
        got = self.roots().target(target.rstrip("/") + "/" + NFO_MOVIE)
        if not got or got[1] != "movie":
            return False
        state = film_state(self._disk(target))
        if state == "several":
            one = self._one_film_in_plex(target)
            if one is None:
                return None
            state = "film" if one else state
        need = dict(self.store.get("nfo.needs_folder", {}) or {})
        if state in ("film", "empty"):
            if target in need:
                need.pop(target)
                self.store.put("nfo.needs_folder", need)
            return False
        if target not in need:
            need[target] = now
            self.store.put("nfo.needs_folder", need)
            what = "holds several films" if state == "several" else "holds film folders and loose films"
            self.store.event("nfo_needs_folder", "", f"{target}: {what}; no movie.nfo until each film has its "
                                                     "own folder")
        return True

    def _one_film_in_plex(self, target):
        """True when Plex matches every video here to one movie (a shared imdb:// or tmdb:// id): one film's
        editions, however their names differ (the design, hub 12-22: Episode III's two cuts). None when this
        tick has too few Plex calls left to ask."""
        try:
            with os.scandir(self._disk(target)) as it:
                names = sorted(e.name for e in it if e.is_file() and e.name.lower().endswith(VIDEO_EXTS)
                               and not is_extra_video(e.name) and not is_hidden(e.name))
        except OSError:
            return False
        if self.plex is None or len(names) < 2:
            return False
        if self._budget < len(names) * LOOKUP_COST:
            return None
        common = None
        for name in names:
            self._budget -= LOOKUP_COST
            try:
                found = self.plex.find(target.rstrip("/") + "/" + name, "movie")
            except Exception as e:
                self.log(f"nfo: Plex lookup for {target}/{name} failed: {e}")
                return False
            ids = {g for g in (found.guids if found else ()) if g.startswith(("imdb://", "tmdb://"))}
            common = ids if common is None else common & ids
            if not common:
                return False
        return True

    def _link_rows(self, doc):
        """The index: the live links, plus links abandoned as dead-a-month that W4 still
        rechecks (status "dead-a-month") until their recheck_until."""
        now = self.clock()
        return [self._link_row(ln) for ln in doc.links] + [
            dict(self._link_row(ln), status="dead-a-month") for ln in doc.history
            if ln.reason == "dead-a-month" and _ts(ln.recheck_until) > now]

    @staticmethod
    def _link_row(ln):
        newest = "" if awaits_check(ln) else max((c.at for c in ln.checks), default="")
        return {"link_id": ln.id, "kind": ln.kind, "covers": ln.covers, "infohash": ln.infohash, "uri": ln.uri,
                "name": ln.name, "size": ln.size, "status": ln.status, "odds": ln.odds, "checked": newest,
                "since": ln.since, "recheck_until": ln.recheck_until}

    def _move_folder(self, row, src, dest):
        """A whole .nfo folder (or a collection folder of them) moved: the files inside are
        unchanged; the index follows them, and so do the rows still waiting in them."""
        olds = [i["path"] for i in self.store.nfo_items() if i["path"] == src or i["path"].startswith(src + "/")]
        for old in sorted(set(olds) | {src}):
            new = dest + old[len(src):]
            got = self.roots().target(new + "/" + NFO_MOVIE)
            disk = self._disk(new)
            if got and got[0] == new and disk:
                nfo = os.path.join(disk, NFO_SHOW if got[1] == "show" else NFO_MOVIE)
                try:
                    doc = read_doc(nfo)
                except NfoUnreadable:
                    doc = None
                if doc is not None:
                    st = os.stat(nfo)
                    why = (self.store.nfo_item(old) or {}).get("reason") or ""
                    self.store.nfo_index(new, got[1], doc.summary.redownload, why, st.st_size, st.st_mtime,
                                         counts(doc) if got[1] == "show" else "")
                    self.store.nfo_links_set(new, self._link_rows(doc))
                    if self.lists and got[1] == "show":     # in another root, it may be another folder's turn
                        self.store.nfo_enqueue(*queue.episodes(new, f"{old}@{self.clock()}"))
            self.store.nfo_list_move(old, new)
            self.store.nfo_links_set(old, [])
            self.store.nfo_unindex(old)
        self.store.nfo_keep_move(src, dest)
        self.store.nfo_ids_move(src, dest)
        self.store.nfo_mark([row["id"]], "written")
        self.store.nfo_repath(src, dest, skip=row["id"])
        self._name_only_moved(src, dest)

    # ---- rows --------------------------------------------------------------------------------
    def _apply(self, o, row, now):
        b, kind = row["body"], row["kind"]
        if kind in PLEX_KINDS:
            path = b.get("file") or b.get("path") or ""
            if _base(path) in (NFO_MOVIE, NFO_SHOW):
                return                          # our own write, seen by the watcher: the doc is the truth
            if not path.lower().endswith(VIDEO_EXTS):
                return
            if kind == "process" and b.get("reason") == "watcher" and not b.get("infohash") and self._only_moved(o, path):
                return
            self._describe_into(o, row, path, now)
        elif kind == "moved":
            self._moved(o, row, now)
        elif kind == "removed":
            self._removed(o, b["path"])
        elif kind == "expect":
            dest = b["dest_dir"].rstrip("/") + "/" + (b.get("dest_name") or _base(b["src"]))
            expect = self.store.get("nfo.expect", {}) or {}
            expect[dest] = {"infohash": b["infohash"], "at": now}
            self.store.put("nfo.expect", expect)
        elif kind == "reread":
            if self.lists and o.kind == "show" and o.on_disk is not None:
                o.touched = bool(self._with_lists(o.target, "pin_hand_edits", o.doc)) or o.touched
        elif kind == "episodes":
            return                              # _save applies the show's list to every write
        elif kind in queue.OWNER_KINDS and o.on_disk is None and not _all_entries(o.doc):
            raise self._mark_early(row, now)
        elif kind == "mark":
            for a in ("cuts", "wanted"):
                if a in b and o.kind == "show":
                    setattr(o.doc, a, b[a])
        elif kind == "remove_link":
            o.touched = arrange.take_off(o.doc, b["infohash"].lower(), b["at"]) or o.touched
        elif kind == "put_back":
            old = self._old_link(o.doc, b["infohash"])
            if old is not None and old.removed:
                arrange.bring_back(o.doc, old)
                o.touched = True
        elif kind == "links":
            arrange.edit(o.doc, b, b["at"], lambda link: self._add_link(o, {"link": link}))
            o.touched = True
        elif kind == "choose":
            self._choose(o, b)
        elif kind == "link":
            self._add_link(o, b)
        elif kind == "rejudge":
            ln = self._link(o.doc, b["infohash"])
            if ln is not None:
                ln.match, ln.rules = b["match"], b["rules"]
                if b.get("states") is not None:         # what was proved stays (link_evidence reads it)
                    proved = {a: s for a, s in parse_states(ln.states).items() if s == "evidenced"}
                    ln.states = format_states({**b["states"], **proved})
                o.touched = True
        elif kind == "check":
            ln = self._link(o.doc, b["infohash"])
            old = None if ln is not None else self._old_link(o.doc, b["infohash"])
            if ln is not None:
                ln.checks = sorted([Check(**b["check"])] + list(ln.checks), key=lambda c: c.at,
                                   reverse=True)[:CHECKS_KEPT]
                ln.status, ln.odds = b.get("status") or ln.status, b.get("odds")
                o.touched = True
            elif old is not None:
                # W4's monthly recheck of an abandoned link. W4 decides a revival (REVIVE_CHECKS
                # in a row) and says so with status "alive": the link comes back.
                old.checks = sorted([Check(**b["check"])] + list(old.checks), key=lambda c: c.at,
                                    reverse=True)[:CHECKS_KEPT]
                if b.get("status") == "alive" and not old.removed:
                    o.doc.history.remove(old)
                    old.status, old.odds = "alive", b.get("odds")
                    old.reason = old.since = old.recheck_until = ""
                    o.doc.links.append(old)
                o.touched = True
        elif kind == "evidence":
            self._evidence(o, b)
        elif kind == "keep":
            new, keeps = Keep(**b["keep"]) if b["keep"] else None, o.doc.keeps
            if new and not any(k.reason == b["reason"] for k in keeps):
                keeps = [*keeps, new]
            keeps = [k for k in (new if k.reason == b["reason"] else k for k in keeps) if k]
            if keeps != o.doc.keeps:
                o.doc.keeps, o.touched = keeps, True
        elif kind == "abandon":
            ln = self._link(o.doc, b["infohash"])
            if ln is not None and is_chosen(o.doc, ln) and b.get("reason") != "dead-a-month" and not b.get("fake"):
                return                          # no rule takes the owner's own choice off
            if ln is not None:
                o.doc.links.remove(ln)
                ln.status, ln.reason = "abandoned", b.get("reason", "")
                ln.since, ln.recheck_until = b.get("since", ""), b.get("recheck_until", "")
                o.doc.history.append(ln)
                o.touched = True
        elif kind == "search":
            s = Search(last=b.get("last", ""), result=b.get("result", ""), next=b.get("next", ""), rules=b.get("rules"))
            for e in _all_entries(o.doc):
                if (e.key if isinstance(e, Episode) else "") == b.get("unit", ""):
                    e.search = s
                    o.touched = True
        else:
            raise _Fail(f"unknown row kind {kind}")

    def _describe_into(self, o, row, path, now):
        disk = self._disk(path)
        if not disk or not os.path.isfile(disk):
            if row["tries"] < len(READY_WAITS_MIN):
                # Moved before it was written: the move's row takes this one's magnet over.
                raise _Defer("waiting", now + READY_WAITS_MIN[row["tries"]] * 60)
            self.store.event("nfo_missing", "", path)
            raise _Fail(f"{path} is not on the NAS")
        is_show = o.kind == "show"
        rel = _rel(o.target, path)
        if is_hidden(rel):
            return                              # a Mac's "._" twin (a row queued before 12-22): no video
        in_extras = any(is_extras_dir(d) for d in rel.split("/")[:-1])
        if (in_extras or is_extra_video(rel)) and not is_show:
            return                              # a film's sample or extra: not one of its versions
        folder = _base(_dir(path))
        body = row["body"]
        by_hand, st = body.get("reason") == queue.MANUAL, os.stat(disk)     # by_hand: a title done over
        was = next((e for e in _all_entries(o.doc) if (e.file, e.size) == (rel, st.st_size)), None) if by_hand else None
        # Its links stay as they are. But a copy that has just landed gets its own here: this row stands for its arrival's too.
        infohash = "" if was else (body.get("infohash") or self._expected(path) or "").lower()
        if infohash:
            # The magnet is recorded now: it must not wait on Plex, and the seedbox copy may go.
            self._original_link(o, infohash, body, None, now)
        streams, plex_used = None, False
        if self.plex is not None and not in_extras:    # Plex lists no extras-folder file as such
            tries = row["tries"]
            if tries < len(READY_WAITS_MIN):
                if self._budget <= 0:
                    raise _Defer("queued", 0)
                kind = "show" if is_show else "movie"
                cost = 1 if self.plex.at_hand(path, kind) else LOOKUP_COST
                self._budget -= cost
                try:
                    streams = self.plex.find(path, kind)
                except Exception as e:
                    self._budget -= LOOKUP_COST - cost      # a Plex that is down is not asked for long
                    self.log(f"nfo: Plex lookup for {path} failed: {e}")
                    streams = None
                if streams is None and self._plex_had_its_chance(path, disk, is_show, now):
                    pass                        # Plex does not list an old file at all: its name now
                elif streams is None or not streams.ready:
                    raise _Defer("waiting", now + READY_WAITS_MIN[tries] * 60)
                else:
                    plex_used = True
                    if any(f != o.target and not f.startswith(o.target + "/") for f in streams.folders):
                        o.split = streams.folders       # Plex keeps it elsewhere too (A23's guard)
            else:
                self.store.event("nfo_no_plex", infohash, path)
            # By hand, that second look comes once too, like an arrival's.
            self._note_name_only(path, o, not plex_used and not (by_hand and row["hash"].startswith("plex:")), by_hand)
            if was and not plex_used:
                return                          # its name alone says less than its entry does
        d = describe(_base(path), folder, streams, "show" if is_show else "movie",
                     release_name=body.get("release") or None)
        quality = _quality_from(d, plex_used and _used_streams(d), streams)
        made = MadeFrom(release=d.made_from[0], by=d.made_from[1]) if d.made_from else None
        doc = o.doc
        if was and was.made_from and was.made_from.release:
            made = was.made_from    # a record named its source, which no description can: without it no link fits, and one is looked for
        if is_show:
            entry = Episode(key="", on_nas=True, file=rel, size=st.st_size, mtime=_iso_utc(st.st_mtime),
                            quality=quality, release=d.release_name, made_from=made)
            r = d.release
            key = None
            if not in_extras:
                key = ((r.season or 0, r.episodes, r.air_date) if r.episodes or r.air_date
                       else (_season_folder_key(rel) or (None, None)) + (None,))
            if key and key[0] is not None:
                entry.key = episode_key(*key)
                doc.extras = [e for e in doc.extras if e.file != rel]     # an extra before 12-22's cut rule
                self._seat(doc, key[0], _dir(rel), entry)
            else:
                doc.extras = [e for e in doc.extras if e.file != rel] + [entry]
            self._identify(o, streams if plex_used else None)
        else:
            entry = Version(file=rel, size=st.st_size, mtime=_iso_utc(st.st_mtime), quality=quality,
                            release=d.release_name, made_from=made, edition=d.release.edition or "")
            old = next((v for v in doc.versions if v.file == rel), None)
            if old is not None:
                entry.search, entry.chosen = old.search, old.chosen
                entry.release = entry.release or _release_kept(old, entry)
                doc.versions[doc.versions.index(old)] = entry
            else:
                doc.versions.append(entry)
            if not doc.title:
                doc.title = (streams.title if streams else "") or d.release.title or ""
                doc.year = (streams.year if streams else None) or d.release.year
            if streams and not doc.ids:
                doc.ids = _unique_ids(streams.guids)
            if streams and streams.title:
                folder_title, year = _show_name(folder)
                if not (_same_name(folder_title, streams.title) and _near(year, streams.year)):
                    o.unlike = f"{streams.title} ({streams.year})"
            self._name(o, row, rel, d)
        o.touched = True
        if infohash:
            self._original_link(o, infohash, body, entry, now)

    def _name(self, o, row, rel, d):
        """Has a film's file renamed once its .nfo is written: a new one, unless its name is right or Plex took it for
        another film; any the owner asked for, with the reason when it keeps its name. A filtered edition keeps the name it came
        with: the program that makes it writes it again under that one."""
        if not self.rename:
            return
        if row["body"].get("reason") == NAME:
            o.names[rel] = (d.planned_name, OWNER, d.keep_name)
        elif ((row["kind"] == "arrival" or row["body"].get("arrived")) and d.planned_name and d.planned_name != rel
              and not o.unlike and not (parse_release(_base(rel)).edition or "").startswith("Filtered")):
            o.names[rel] = (d.planned_name, AUTOMATIC, None)

    def _identify(self, o, streams):
        """A show's title, year and ids: Plex's match, then Sonarr's series, then its folder's name."""
        doc, (name, year) = o.doc, _show_name(o.target)
        key = "nfo-show-year-" + hashlib.sha1(o.target.encode()).hexdigest()[:8]
        if streams is not None and streams.show_title:
            called = f"{_show_name(streams.show_title)[0]} ({streams.show_year})"
            if not _near(year, streams.show_year):
                o.unlike = called
                attention_post(self.store, key, f"Plex may have matched {_base(o.target)} wrongly",
                               f"Plex calls it {called}. Magnet takes nothing from that match until the years "
                               "agree: fix the match in Plex, or the folder's name.", self.clock)
            else:
                attention_clear(self.store, key)
                o.unlike = "" if _same_name(name, streams.show_title) else called
                doc.title, doc.year = _show_name(streams.show_title)[0], streams.show_year or year
                doc.ids = _unique_ids(streams.show_guids) or doc.ids
        if not doc.ids:
            try:
                s = self.series(o.target, ShowDoc(title=doc.title or name, year=doc.year or year)) or {}
            except Exception as e:                      # Sonarr may be paused: the folder's name for now
                self.log(f"nfo: Sonarr does not say what {o.target} is: {e}")
                s = {}
            if s:
                doc.title, doc.year = _show_name(s["title"])[0], s.get("year") or year
                doc.ids = _unique_ids(f"{t}://{s[k]}" for t, k in (("imdb", "imdbId"), ("tmdb", "tmdbId"),
                                                                    ("tvdb", "tvdbId")) if s.get(k))
        if not doc.title:
            doc.title, doc.year = name, year
        doc.edition = show_mark(o.target, doc.title)

    def _seat(self, doc, number, folder, entry):
        season = next((s for s in doc.seasons if s.number == number), None)
        if season is None:
            season = Season(number=number, folder=folder)
            doc.seasons.append(season)
            doc.seasons.sort(key=lambda s: s.number)
        season.folder = folder
        old = next((e for e in season.episodes if e.key == entry.key), None)
        if old is not None:
            entry.search = entry.search or old.search
            entry.release = entry.release or _release_kept(old, entry)
            season.episodes[season.episodes.index(old)] = entry
        else:
            season.episodes.append(entry)
            season.episodes.sort(key=lambda e: e.key)

    def _expected(self, path):
        for dest, e in (self.store.get("nfo.expect", {}) or {}).items():
            if path == dest or path.startswith(dest + "/"):
                return e.get("infohash", "")
        return ""

    def _prune_expect(self, now):
        expect = self.store.get("nfo.expect", {}) or {}
        kept = {k: v for k, v in expect.items() if now - v.get("at", 0) < EXPECT_DAYS * 86400}
        if kept != expect:
            self.store.put("nfo.expect", kept)

    @staticmethod
    def _link(doc, infohash):
        return next((ln for ln in doc.links if ln.infohash == infohash.lower()), None)

    @staticmethod
    def _old_link(doc, infohash):
        return next((h for h in doc.history if h.infohash == infohash.lower()), None)

    def _choose(self, o, b):
        """The link the owner wants first for one unit; it moves there from the link that had it."""
        doc, infohash, file = o.doc, (b.get("infohash") or "").lower(), b.get("file") or ""
        old = self._old_link(doc, infohash) if infohash else None
        if old is not None and old.removed:
            return                              # put back comes first
        if old is not None and self._link(doc, infohash) is None:
            arrange.bring_back(doc, old)
            o.touched = True
        elif infohash and b.get("link"):
            self._add_link(o, {"unit": b.get("unit", ""), "link": b["link"]})
        ln = self._link(doc, infohash) if infohash else None
        if infohash and ln is None:
            return
        if file:
            for v in getattr(doc, "versions", []):
                if v.file == file:
                    v.chosen, o.touched = infohash, True
            return
        unit = b.get("unit") or "movie"
        for x in doc.links + doc.history:
            units = [u for u in chosen_units(x) if u != unit] + ([unit] if x is ln else [])
            if units != chosen_units(x):
                x.chosen, o.touched = ", ".join(units), True

    def _original_link(self, o, infohash, body, entry, now):
        doc, is_show = o.doc, o.kind == "show"
        if (old := self._old_link(doc, infohash)) is not None and old.removed:
            return
        unit = getattr(entry, "key", "") if entry is not None else ""
        ln = self._link(doc, infohash)
        if ln is not None:
            if entry is None:
                return
            if ln.found.how == "original-download":
                _fill_unknown(ln.quality, entry.quality)
            if is_show and ln.covers_from != "file-list":
                kind, covers, grows = _link_units(ln.name, True, unit)
                if grows and unit:
                    arrange.cover(doc, ln, _grow(ln.covers, unit if kind == "episode" else unit[:3]))
            o.touched = True
            return
        qb = self._qb(infohash) or {}
        name = qb.get("name") or body.get("release") or _base(body.get("file") or body.get("path") or
                                                               "").rsplit(".", 1)[0]
        uri = public_magnet(infohash, name, body.get("magnet") or qb.get("magnet_uri"))
        kind, covers, grows = _link_units(name, is_show, unit)
        if grows:
            covers = (unit if kind == "episode" else unit[:3]) if unit else ""
        quality = Quality.from_release(parse_release(name), source_from="name")
        if entry is not None:
            _fill_unknown(quality, entry.quality)
        doc.links.append(Link(id=_next_id(doc), kind=kind, covers=covers, covers_from="name", status="unchecked",
                              uri=uri, infohash=infohash, name=name, size=qb.get("size"), quality=quality,
                              found=Found(how="original-download", via=body.get("via", ""), at=_iso_local(now))))
        o.touched = True

    def _qb(self, infohash):
        if self.qbit is None:
            return None
        try:
            rows = self.qbit.get_json("/api/v2/torrents/info", {"hashes": infohash})
        except Exception as e:
            self.log(f"nfo: qBittorrent lookup for {infohash} failed: {e}")
            return None
        return rows[0] if rows else None

    def _add_link(self, o, b):
        d = dict(b.get("link") or {})
        infohash = (d.get("infohash") or "").lower()
        made = d.get("made_from") if isinstance(d.get("made_from"), dict) else None
        if made and d.get("for_file"):
            # A known record of a master's source (N2): the master is made from it.
            for e in _all_entries(o.doc):
                if e.file == d["for_file"]:
                    e.made_from = MadeFrom(release=str(made.get("release") or ""), by=str(made.get("by") or ""))
                    o.touched = True
        if not infohash or self._link(o.doc, infohash) is not None:
            return
        if (old := self._old_link(o.doc, infohash)) is not None and old.removed:
            return
        q = Quality(**{k: v for k, v in (d.get("quality") or {}).items() if k in Quality.__dataclass_fields__})
        if not d.get("quality") and d.get("name"):
            q = Quality.from_release(parse_release(d["name"]), source_from="name")
        f = Found(**{k: v for k, v in (d.get("found") or {}).items() if k in Found.__dataclass_fields__})
        o.doc.links.append(Link(id=_next_id(o.doc), kind=d.get("kind", ""), covers=d.get("covers", b.get("unit", "")),
                                covers_from=d.get("covers_from", "name"), status=d.get("status", "unchecked"),
                                odds=d.get("odds"), uri=public_magnet(infohash, d.get("name", ""), d.get("uri")),
                                infohash=infohash, name=d.get("name", ""),
                                size=d.get("size"), quality=q, found=f, match=d.get("match", ""),
                                states=_states_text(d.get("states")), rules=d.get("rules")))
        o.touched = True

    def _evidence(self, o, b):
        """A W4 finding (W4 Task 21): the metadata's full name replaces a cut site title of the
        same film, and fills what it states; each attribute the link's name left unknown takes
        the finding's value, marked evidenced, and counts toward the learned table. A stated
        value is never overwritten. A pack covers what its file list holds, once read. A finding
        for a link the doc doesn't have is dropped."""
        infohash = (b.get("infohash") or "").lower()
        ln = self._link(o.doc, infohash)
        if ln is None:
            self.store.event("nfo_evidence_dropped", infohash, f"{o.target}: no link {infohash} for its finding")
            return
        if b.get("covers") and ln.found.how != "original-download":     # that one says which files here came from it
            arrange.cover(o.doc, ln, b["covers"])
            ln.covers_from = "file-list"
        states = parse_states(ln.states)
        name = str(b.get("name") or "").strip()
        if name and len(name) > len(ln.name or "") and _same_film(name, ln.name):
            ln.name = name
            full = Quality.from_release(parse_release(name))
            for a in FLOOR_ATTRS:
                if not getattr(ln.quality, a) and getattr(full, a):
                    setattr(ln.quality, a, getattr(full, a))
                    states[a] = "stated"
        r = parse_release(ln.name or "")
        table = dict(self.store.get(LEARNED_KEY) or {})
        learned = False
        for a, item in (b.get("attrs") or {}).items():
            value = str((item or {}).get("value", "")).strip()
            if not value or (item or {}).get("source") not in EVIDENCE_SOURCES:
                continue
            if a in HEADER:                             # its own video header: kept raw; hdr is match's (A39)
                raw = parse_ids(ln.header, HEADER)
                raw.setdefault(a, value)
                ln.header = format_ids(raw, HEADER)
                dv = {"none": "false"}.get(value, "true" if value.isdigit() else "") if a == "dv_profile" else ""
                if dv and not ln.quality.dv:            # a whole header shows DV, or its absence
                    ln.quality.dv = dv
                    states["dv"] = "evidenced"
                    add_finding(table, r.group, r.source, "dv", dv)
                    learned = True
                continue
            if a in IDENTITY:                           # the release's own year and ids: kept, never learned
                ids = parse_ids(ln.ids)
                ids.setdefault(a, value)
                ln.ids = format_ids(ids)
                continue
            if a in RECORDED_EVIDENCE:                  # kept, never learned: the table is the floor's
                if not getattr(ln.quality, a):
                    setattr(ln.quality, a, value)
                    if a != "scan":
                        states[a] = "evidenced"
                continue
            if a not in FLOOR_ATTRS:
                continue
            if getattr(ln.quality, a):
                continue                        # stated: kept, and it teaches nothing about silent names
            setattr(ln.quality, a, value)
            states[a] = "evidenced"
            add_finding(table, r.group, r.source, a, value)
            learned = True
        ln.states = format_states(states)
        if learned:
            self.store.put(LEARNED_KEY, table)
        o.touched = True

    def _removed(self, o, path):
        rel = _rel(o.target, path.rstrip("/"))
        doc = o.doc
        gone = lambda f: f == rel or f.startswith(rel + "/")     # a file, or a folder of them
        if isinstance(doc, MovieDoc):
            doc.versions = [v for v in doc.versions if not gone(v.file)]
        else:
            doc.extras = [e for e in doc.extras if not gone(e.file)]
            for e in _all_entries(doc):
                if e.file and gone(e.file):
                    e.release = e.release or _base(e.file).rsplit(".", 1)[0]        # what was here, for a search
                    e.on_nas, e.file, e.size, e.mtime = False, "", None, ""
        o.touched = True

    def _moved(self, o, row, now):
        b = row["body"]
        src, dest = b["src"].rstrip("/"), b["dest"].rstrip("/")
        if b.get("is_dir"):
            # A folder inside this .nfo's folder (a season folder renamed): its files' paths follow.
            old, new = _rel(o.target, src), _rel(o.target, dest)
            for e in _all_entries(o.doc):
                if e.file.startswith(old + "/"):
                    e.file = new + e.file[len(old):]
            for s in getattr(o.doc, "seasons", []):
                if s.folder == old:
                    s.folder = new
            o.touched = True
            self.store.nfo_repath(src, dest, skip=row["id"])
            self._name_only_moved(src, dest)
            return
        src_t, dest_t = self.roots().target(src), self.roots().target(dest)
        try:
            so = self._doc(src_t[0]) if src_t else None
        except _Missing:
            so = None                           # the folder it came from is gone: nothing to carry
        if so is None or not any(e.file == _rel(so.target, src) for e in _all_entries(so.doc)):
            if dest_t and dest.lower().endswith(VIDEO_EXTS):
                self._arrive_moved(row, src, dest, dest_t, now)
            return
        self._name_only_moved(src, dest)
        if dest_t and dest_t[0] == o.target and _dir(src) == _dir(dest):
            self._rename_in_place(o, _rel(o.target, src), _rel(o.target, dest), b.get("named"))
            if b.get("named"):
                self.store.nfo_repath(src, dest, skip=row["id"])
        elif dest_t and src_t and dest_t[0] == src_t[0]:
            self._move_within(self._doc(src_t[0]), _rel(src_t[0], src), _rel(src_t[0], dest))
        else:
            self._move_across(src_t, dest_t, src, dest)

    def _only_moved(self, o, path):
        """The watcher brings every file at a new path. One that is listed as it is, or was under the same name at a place in this
        folder where it no longer is, is no new file: its entry stays, with the new path. False: it has to be described."""
        disk = self._disk(path)
        if not disk or not os.path.isfile(disk) or self._expected(path):
            return False
        st, rel = os.stat(disk), _rel(o.target, path)
        same = [e.file for e in _all_entries(o.doc) if e.file and _base(e.file) == _base(rel)
                and (e.size, e.mtime) == (st.st_size, _iso_utc(st.st_mtime))]
        if rel in same:
            return True
        gone = [f for f in same if not os.path.exists(self._disk(o.target + "/" + f) or "")]
        if len(gone) != 1:
            return False
        self._name_only_moved(o.target + "/" + gone[0], path)
        self._move_within(o, gone[0], rel)
        return True

    @staticmethod
    def _at(doc, entry, rel):
        """The entry is of the file at this path now. What was listed there goes: the watcher may have brought the file before the
        move was told, and the entry that comes along knows more."""
        for entries in [doc.versions] if isinstance(doc, MovieDoc) else [doc.extras, *(s.episodes for s in doc.seasons)]:
            entries[:] = [e for e in entries if e is entry or e.file != rel]
        entry.file = rel

    def _arrive_moved(self, row, src, dest, dest_t, now):
        """A file moved before its .nfo entry was made (Plex had not read it yet, or a loose movie
        was put in its folder): describe it at its new path, with the waiting arrival's magnet."""
        pending = [p for p in self.store.nfo_pending_for(src) if p["id"] != row["id"]]
        if not any(p["body"].get("infohash") for p in pending) and self._only_moved(self._doc(dest_t[0]), dest):
            self._absorbed.update(p["id"] for p in pending)
            return
        body = {"file": dest, "via": "moved"}
        if any(p["kind"] == "arrival" for p in pending) and _base(src) == _base(dest):
            body["arrived"] = True              # with another name, that is the one its owner gave it
        for p in pending:
            for k in ("infohash", "magnet", "release", "via"):
                if p["body"].get(k):
                    body[k] = p["body"][k]
        self._describe_into(self._doc(dest_t[0]), {**row, "body": body}, dest, now)
        self._absorbed.update(p["id"] for p in pending)

    def _rename_in_place(self, o, old_rel, new_rel, named=False):
        """The owner renamed the file: every field the new name carries is the new truth. named: the name was made
        from the entry, which says more than a name can."""
        entry = next((e for e in _all_entries(o.doc) if e.file == old_rel), None)
        if entry is None:
            return
        if named:
            entry.file, o.touched = new_rel, True
            return
        r = parse_release(_base(new_rel))
        named = Quality.from_release(r, source_from="name")
        for f in fields(Quality):
            if f.name not in ("source_from", "width", "fps") and getattr(named, f.name):
                setattr(entry.quality, f.name, getattr(named, f.name))
        if named.audio:
            entry.quality.atmos = named.atmos       # only a name tells of it, and this one says what the sound is
        if r.source:
            entry.quality.source_from = "name"
        self._at(o.doc, entry, new_rel)
        if isinstance(entry, Version) and r.edition:
            entry.edition = r.edition
        if isinstance(entry, Episode) and (r.episodes or r.air_date):
            key = episode_key(r.season or 0, r.episodes, r.air_date)
            if key != entry.key:
                for s in o.doc.seasons:
                    if entry in s.episodes:
                        s.episodes.remove(entry)
                entry.key = key
                self._seat(o.doc, r.season or 0, _dir(new_rel), entry)
        o.touched = True

    def _move_within(self, o, old_rel, new_rel):
        entry = next((e for e in _all_entries(o.doc) if e.file == old_rel), None)
        if entry is None:
            return
        self._at(o.doc, entry, new_rel)
        if isinstance(entry, Episode):
            for s in o.doc.seasons:
                if entry in s.episodes:
                    s.folder = _dir(new_rel)
        o.touched = True

    def _move_across(self, src_t, dest_t, src, dest):
        """A file moved to another .nfo folder: its entry goes with it. Links that covered only it
        move; links other entries share are copied."""
        if not src_t:
            return
        so = self._doc(src_t[0])
        derive(so.doc, files_of=self._files_of)
        rel = _rel(so.target, src)
        entry = next((e for e in _all_entries(so.doc) if e.file == rel), None)
        if entry is None:
            return
        mine = set(entry.covered_by.split())
        others = {i for e in _all_entries(so.doc) if e is not entry for i in e.covered_by.split()}
        if not getattr(entry, "key", ""):       # a film's chosen link goes with it, and those of the owner's order, match or not
            chosen = getattr(entry, "chosen", "")
            own = {ln.id for ln in so.doc.links if chosen and ln.infohash == chosen or ln.place or "movie" in chosen_units(ln)}
            mine |= own
            others |= own if len(getattr(so.doc, "versions", [])) > 1 else set()
        carried = [copy.deepcopy(ln) for ln in so.doc.links if ln.id in mine]
        so.doc.links = [ln for ln in so.doc.links if ln.id not in mine or ln.id in others]
        key = getattr(entry, "key", "")
        taken_off = [copy.deepcopy(ln) for ln in so.doc.history if ln.removed and (not key or covers(ln.covers, key))]
        if isinstance(so.doc, MovieDoc):
            so.doc.versions.remove(entry)
        else:
            for s in so.doc.seasons:
                if entry in s.episodes:
                    s.episodes.remove(entry)
            if entry in so.doc.extras:
                so.doc.extras.remove(entry)
        so.touched = True
        if not dest_t or dest_t[1] != so.kind:
            return
        do = self._doc(dest_t[0])
        self._at(do.doc, entry, _rel(do.target, dest))
        if isinstance(do.doc, MovieDoc):
            do.doc.versions.append(entry)
            if not do.doc.title:
                do.doc.title, do.doc.year = so.doc.title, so.doc.year
        elif isinstance(entry, Episode) and entry.key:
            self._seat(do.doc, int(entry.key[1:3]) if entry.key[:1] == "S" else 0, _dir(entry.file), entry)
        else:
            do.doc.extras.append(entry)
        # What the owner removed stays removed, whichever of the two folders says so.
        for ln in taken_off:
            if self._link(do.doc, ln.infohash) is None and self._old_link(do.doc, ln.infohash) is None:
                ln.id = _next_id(do.doc)
                do.doc.history.append(ln)
            else:
                arrange.take_off(do.doc, ln.infohash, ln.removed)
        off = {h.infohash for h in do.doc.history if h.removed}
        if isinstance(entry, Version) and entry.chosen in off:
            entry.chosen = ""
        last = arrange.last_places(do.doc)
        for ln in carried:
            if self._link(do.doc, ln.infohash) is None and ln.infohash not in off:
                ln.id = _next_id(do.doc)
                ln.place += last.get(list_of(do.doc, ln), 0) if ln.place else 0
                do.doc.links.append(ln)
        do.touched = True
