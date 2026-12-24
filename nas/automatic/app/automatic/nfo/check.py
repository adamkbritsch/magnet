"""W4: link checks. Part 1, reading a scrape: what a tracker answer says about a link.

A tracker that gave no answer says nothing: it is never read as zero seeders. A link counts as
dead only when every tracker that did answer says zero.
"""
import calendar
import dataclasses
import hashlib
import datetime
import json
import os
import re
import time
import urllib.parse
import uuid
from types import SimpleNamespace

from .. import rules
from . import detail
from . import queue as nfoqueue
from .constants import (ALIVE_MIN_SEEDERS, CHECK_CATEGORY, CHECK_EVERY_DAYS, CHECKS_KEPT, DEAD_CHECKS,
                        METADATA_TIMEOUT_S, RECHECK_MONTHS, REVIVE_CHECKS, REVIVE_SEEDERS, VIDEO_EXTS,
                        WORKER_ROOT)
from .doc import MovieDoc
from .match import _SAMPLE, CUT_ATTRS, RUNTIME_SPREAD, SAME_FILE_MIN, our_file
from .nfotext import GATE_ATTRS, TEXT_MAX, read_text, text_file
from .probe import HEAD_BYTES
from .types import Check
from .units import owners

WORKER_LOG = f"{WORKER_ROOT}/worker.log"
WORKER_LOG_LIMIT = 1 << 20          # the worker keeps its last 256 KiB
_BOX_LINE = re.compile(r"^(\S+) jobs done \d+, left \d+, tasks (\w+)", re.M)
RECHECK_EVERY_DAYS = 30     # an abandoned "dead-a-month" link is looked at once a month ...
SCRAPE_JOB_MAX = 2000       # infohashes per I4 scrape job
SIZE_TOLERANCE = 0.15       # a movie's largest video file vs the NAS copy
# Metadata checks running at once (the hub, 2026-12-23: the first 1,700 in hours, not days). A dead one holds its
# place for METADATA_TIMEOUT_S: simulated at half a second a qB call, 24 do 1,700 in 2 to 3.7 hours with 15 to 50%
# dead (16: up to 5.4). They are forced: none takes a slot of qB's queue.
AT_ONCE = 24
CHECK_POLL_S = 15           # while checks run, the runner looks at them this often
CHECK_FAST_S = 300          # while checks wait or run, the whole check tick comes every 5 minutes
QB_BUSY = 10                # no new metadata check while the owner has this many torrents downloading
BOX_TASKS_MAX = 125         # nor while the seedbox account runs more tasks (its cap is 150), by the worker's last
BOX_FRESH_S = 1200          # count, unless that is older than this: it logs one every 5 to 9 minutes
BOX_KEY = "nfo.check.box"   # {"at": read at, "tasks": the account's tasks then, 0 when that isn't known}
FULL_KEY = "nfo.check.full_at"      # when the last whole tick began; between two, only running checks are looked at
METACHECK_KEY = "nfo.check.metacheck"
TEXT_TIMEOUT_S = 900        # a text read (one .nfo or mediainfo .txt, a few KB) not downloaded by then is given up
# A probe (W4 Task 21 step 4, the hub's A39): the start of one Matroska file of a gating link's torrent.
PROBE_TIMEOUT_S = 3600      # its first pieces, then the worker's copy, by then, or it is given up
PROBE_POLL_S = 15           # while its pieces come (sequential, capped), the runner looks this often
PROBE_LIMIT = 4 * 1024 * 1024       # its download cap, bytes a second (the hub: 4 MiB/s)
PROBE_ATTRS = ("resolution", "hdr", "dv", "audio", "channels", "fps", "language")   # what a header can give
PROBE_SHARE_MIN = SAME_FILE_MIN     # a probed file whose exact size another torrent holds is the same encode
_MATROSKA = (".mkv", ".webm")
_VIDEO = _MATROSKA + (".mp4", ".m4v", ".avi", ".ts", ".m2ts", ".mov", ".wmv")


def _episode_file(name) -> bool:
    """A video file that is one of the release's own: not its sample."""
    name = str(name or "")
    return name.lower().endswith(_VIDEO) and not _SAMPLE.search(name)


def _more_probe(a, b):
    """Two probe requests as one: "all" (every episode file) over one file over none."""
    return "all" if "all" in (a, b) else bool(a or b)
_NO_METADATA = {"metaDL", "forcedMetaDL"}       # still asking the swarm: no file list to read
_LOADING = {"downloading", "metaDL", "forcedMetaDL", "stalledDL", "forcedDL", "queuedDL", "checkingDL",
            "allocating"}      # qB states that hold a download slot or wait for one; stopped ones don't

_SWARM_ROWS = "** ["            # qB's DHT, PeX and LSD rows: swarm sources, not trackers


def _check(answers, at, method):
    """answers: (seeders, leechers, completed) per tracker that answered."""
    if not answers:
        return Check(at, 0, 0, 0, 0, method, 0)
    best = max(answers, key=lambda a: a[0])
    return Check(at, best[0], best[1], best[2], len(answers), method, sum(1 for a in answers if a[0] >= 1))


def _n(v):
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


def interpret(per_tracker: list[dict], at: str) -> Check:
    """The worker's I4 per_tracker rows -> a Check (method "scrape")."""
    answers = []
    for r in per_tracker or []:
        if not isinstance(r, dict) or r.get("ok") is not True:
            continue
        s = _n(r.get("seeders"))
        if s is None or s < 0:
            continue
        answers.append((s, max(_n(r.get("leechers")) or 0, 0), max(_n(r.get("completed")) or 0, 0)))
    return _check(answers, at, "scrape")


def interpret_qb(rows: list[dict], at: str) -> Check:
    """qB's torrents/trackers rows -> a Check (method "qb"). Only working trackers (status 2) with a
    count answer; -1 is qB's "not known", read as no answer."""
    answers = []
    for r in rows or []:
        if not isinstance(r, dict) or str(r.get("url", "")).startswith(_SWARM_ROWS) or r.get("status") != 2:
            continue
        s = _n(r.get("num_seeds"))
        if s is None or s < 0:
            continue
        answers.append((s, max(_n(r.get("num_leeches")) or 0, 0), max(_n(r.get("num_downloaded")) or 0, 0)))
    return _check(answers, at, "qb")


def is_alive(c: Check) -> bool:
    return c.seeders >= ALIVE_MIN_SEEDERS or (c.seeders >= 1 and c.confirmed >= 2)


def is_zero(c: Check) -> bool:
    """Every tracker that answered says zero seeders (and at least one answered)."""
    return c.trackers >= 1 and c.seeders == 0


def status(checks: list[Check]) -> str:
    """The newest check with an answer decides: "alive" or "no-seeders"; with none, "unchecked"."""
    for c in checks:
        if c.trackers >= 1:
            return "alive" if is_alive(c) else "no-seeders"
    return "unchecked"


def add_check(checks: list[Check], c: Check) -> list[Check]:
    """Newest first, at most CHECKS_KEPT (the .nfo's share; the service DB keeps every check)."""
    return sorted([c] + list(checks), key=lambda x: x.at, reverse=True)[:CHECKS_KEPT]


# Part 2: the weekly schedule, scrape jobs and abandonment.

def _when(iso):
    try:
        t = datetime.datetime.fromisoformat(iso)
    except (TypeError, ValueError):
        return None
    return t if t.tzinfo else t.replace(tzinfo=datetime.timezone.utc)


def due(link: dict, now: datetime.datetime) -> bool:
    """Is this link's check due? Active links weekly; "dead-a-month" ones monthly until recheck_until;
    any other abandoned reason ("wrong", "displaced") never."""
    gone = link.get("abandoned")
    last = _when(link.get("last_check") or "")
    if gone:
        if gone.get("reason") != "dead-a-month":
            return False
        until = _when(gone.get("recheck_until") or "")
        if until is None or now >= until:
            return False
        return last is None or now - last >= datetime.timedelta(days=RECHECK_EVERY_DAYS)
    return last is None or now - last >= datetime.timedelta(days=CHECK_EVERY_DAYS)


def scrape_jobs(links: list[dict], make_id) -> list[dict]:
    """I4 scrape jobs of at most SCRAPE_JOB_MAX hashes. A hash on several links is asked once, with all
    their trackers; the worker adds its defaults."""
    merged = {}
    for link in links:
        h = str(link.get("infohash") or "").lower()
        if not h:
            continue
        trackers = merged.setdefault(h, [])
        for t in link.get("trackers") or []:
            if t not in trackers:
                trackers.append(t)
    items = [{"infohash": h, "trackers": t} for h, t in merged.items()]
    return [{"id": make_id(), "kind": "scrape", "items": items[i:i + SCRAPE_JOB_MAX]}
            for i in range(0, len(items), SCRAPE_JOB_MAX)]


def zero_streak(checks: list[Check]) -> int:
    """Answered checks in a row, newest first, where every answering tracker said zero. Checks nobody
    answered are skipped; the first answered check with a seeder ends the streak."""
    n = 0
    for c in checks:
        if c.trackers == 0:
            continue
        if not is_zero(c):
            break
        n += 1
    return n


def needs_metadata_check(checks: list[Check]) -> bool:
    return zero_streak(checks) >= DEAD_CHECKS


_EP = re.compile(r"(?i)(?<![a-z0-9])s(\d{1,2})((?:[ ._-]?e\d{1,3})+)(?!\d)")
_DATE = re.compile(r"(?<!\d)(\d{4})[ ._-](\d{2})[ ._-](\d{2})(?!\d)")


def _episodes(text):
    """{(season, episode)} named in a file name: S01E01, S01E02E03, S01E02-E03."""
    out = set()
    for m in _EP.finditer(text):
        season = int(m.group(1))
        out.update((season, int(e)) for e in re.findall(r"(?i)e(\d{1,3})", m.group(2)))
    return out


def _dates(text):
    return {"-".join(m.groups()) for m in _DATE.finditer(text)}


def _is_video(name):
    return os.path.splitext(name)[1].lower() in VIDEO_EXTS


_TERMS = (
    (re.compile(r"(?i)s(\d{1,2})"), lambda m: ("seasons", range(int(m[1]), int(m[1]) + 1))),
    (re.compile(r"(?i)s(\d{1,2})-s(\d{1,2})"), lambda m: ("seasons", range(int(m[1]), int(m[2]) + 1))),
    (re.compile(r"(?i)s(\d{1,2})e(\d{1,3})"), lambda m: ("episodes", [(int(m[1]), int(m[2]))])),
    (re.compile(r"(?i)s(\d{1,2})e(\d{1,3})-e(\d{1,3})"),
     lambda m: ("episodes", [(int(m[1]), e) for e in range(int(m[2]), int(m[3]) + 1)])),
    (re.compile(r"(\d{4})-(\d{2})-(\d{2})"), lambda m: ("dates", ["-".join(m.groups())])),
)


def _covered_units(covers):
    """I1's covers grammar (S01, S01-S05, S02E03, S02E03-E05, S00E01, YYYY-MM-DD, comma-separated) ->
    {"seasons", "episodes", "dates"}, or None when a term can't be read. Accepts the DB's comma-joined
    string or a list of terms."""
    terms = covers.split(",") if isinstance(covers, str) else list(covers)
    want = {"seasons": set(), "episodes": set(), "dates": set()}
    for term in (str(t).strip() for t in terms):
        if not term:
            continue
        for pattern, read in _TERMS:
            m = pattern.fullmatch(term)
            if m:
                kind, units = read(m)
                want[kind].update(units)
                break
        else:
            return None
    return want


_ARCHIVE = re.compile(r"7z|rar|zip|tar|gz|bz2|xz|ace|[rz]\d\d|\d{3}")     # by extension, the parts of a split one too


def fake(files) -> str:
    """Why a torrent is no release at all, by its file list; "" for one that is, or that nobody read. A small archive
    beside the video is just not used."""
    if not files:
        return ""
    fine, why, _ = rules.executables([(str(n), s) for n, s in files])
    if not fine:
        return f"it {why}: a program, not a video"
    packed = [(s or 0, rules.extension(str(n))) for n, s in files if _ARCHIVE.fullmatch(rules.extension(str(n)))]
    shown = [s or 0 for n, s in files if _is_video(str(n))]
    if packed and sum(s for s, _ in packed) > sum(shown):
        return f"it is packed in an archive (.{max(packed)[1]})"
    return "" if shown else "it has no video in it"


def metadata_verdict(files, nas_size, covers) -> str:
    """The metadata check's verdict: "dead" when no metadata came back in time; "ok" or "wrong" by the
    torrent's files.
    - A pack holds every covered unit: each covered episode and date, and at least one episode of each
      covered season. When the covers or every file name can't be read, the check can't judge: "ok".
    - A movie (empty covers): its largest video file is within SIZE_TOLERANCE of `nas_size`, the size the
      link itself was recorded with (never the NAS file's: better copies and masters differ); with no size,
      any video file will do."""
    if files is None:
        return "dead"
    videos = [(str(n), s) for n, s in files if _is_video(str(n))]
    if not videos:
        return "wrong"
    want = _covered_units(covers or "")
    if want is None:
        return "ok"                  # a covers term this check can't read: it can't judge, so never "wrong"
    if any(want.values()):
        have = set().union(*(_episodes(n) for n, _ in videos))
        dates = set().union(*(_dates(n) for n, _ in videos))
        if not have and not dates:
            return "ok"              # names this check can't read (1x01, "Show - 01"): can't judge
        seasons = {season for season, _ in have}
        ok = want["episodes"] <= have and want["dates"] <= dates and want["seasons"] <= seasons
        return "ok" if ok else "wrong"
    if not nas_size:
        return "ok"
    largest = max(s for _, s in videos)
    return "ok" if abs(largest - nas_size) <= SIZE_TOLERANCE * nas_size else "wrong"


def _add_months(t, months):
    y, m = divmod(t.month - 1 + months, 12)
    y, m = t.year + y, m + 1
    return t.replace(year=y, month=m, day=min(t.day, calendar.monthrange(y, m)[1]))


def abandon(checks: list[Check], verdict: str, now: datetime.datetime):
    """(reason, recheck_until) when the link is abandoned, else None."""
    if verdict == "wrong":
        return ("wrong", "")
    if verdict == "dead" and needs_metadata_check(checks):
        return ("dead-a-month", _add_months(now, RECHECK_MONTHS).isoformat(timespec="seconds"))
    return None


def revived(checks_since: list[Check]) -> bool:
    """The REVIVE_CHECKS newest answered checks all saw REVIVE_SEEDERS or more seeders."""
    answered = [c for c in checks_since if c.trackers >= 1][:REVIVE_CHECKS]
    return len(answered) == REVIVE_CHECKS and all(c.seeders >= REVIVE_SEEDERS for c in answered)


def apply_result(link: dict, c: Check, now: datetime.datetime) -> dict:
    """One scrape (or qB) result applied to a link {"checks", "status", "abandoned", ...}. Returns the
    updated {"checks", "status", "needs_metadata", "revive"}; Task 16 saves it through W1.
    - needs_metadata: an active link's fresh zero brings its zero streak to DEAD_CHECKS or more. Each
      later zero week asks again, since a metadata check that found the torrent leaves the link active.
    - revive: a "dead-a-month" link whose checks since it was abandoned meet `revived`."""
    checks = add_check(link.get("checks") or [], c)
    gone = link.get("abandoned")
    if not gone:
        return {"checks": checks, "status": status(checks),
                "needs_metadata": is_zero(c) and needs_metadata_check(checks), "revive": False}
    since = _when(gone.get("since") or "")
    after = [x for x in checks if since is None or (_when(x.at) or since) > since]
    back = gone.get("reason") == "dead-a-month" and revived(after)
    return {"checks": checks, "status": status(checks) if back else link.get("status", "abandoned"),
            "needs_metadata": False, "revive": back}



# Part 3: the metadata check (N4). A torrent already in qB is read where it is: never added, never removed.

class MetadataChecker:
    """Asks the swarm for a torrent's file list, for links the scrape says have no seeders. Its queue and
    running checks live in the store (METACHECK_KEY), so a restart carries on."""

    def __init__(self, torrents, qbit, store, clock=time.time, read=None, head=None):
        """read(path) -> bytes: a seedbox file, by its path under qB's default save path (the relay's
        fetch, W4 Task 21); None: no text reads. head: the worker's head jobs (headjob.HeadJobs: submit,
        result, cancel); None: no probes."""
        self.torrents, self.qbit, self.store, self.clock, self.read = torrents, qbit, store, clock, read
        self.head = head

    def _load(self):
        st = self.store.get(METACHECK_KEY) or {}
        return {"queue": list(st.get("queue") or []), "active": dict(st.get("active") or {}),
                "finished": list(st.get("finished") or []), "adding": dict(st.get("adding") or {})}

    def queue(self, infohash: str, magnet: str, covers, nas_size, first=False, text=False, probe=False):
        """first: a link that gates an action (a delete waiting on it), checked before the rest. text: read
        the torrent's own .nfo or mediainfo .txt too, for a link whose name leaves a floor attribute
        unknown (W4 Task 21). probe: read the header of one of its Matroska files (step 4), for a gating
        link that still lacks a value after its name, its page and its text; "all": of every episode file,
        one at a time, for the episodes' summed runtime."""
        h = str(infohash or "").lower()
        if not re.fullmatch(r"[0-9a-f]{40}", h):
            raise ValueError("an infohash is 40 hex digits")
        st = self._load()
        for running in (st["active"].get(h), st["adding"].get(h)):
            if running is not None and text and not running.get("text") and "text_at" not in running:
                running["text"] = True      # its metadata isn't back yet: the text is read after it
                self.store.put(METACHECK_KEY, st)
            if running is not None and probe and _more_probe(running.get("probe"), probe) != running.get("probe") \
                    and "probe_at" not in running:
                running["probe"] = _more_probe(running.get("probe"), probe)
                self.store.put(METACHECK_KEY, st)
        if h in st["active"] or h in st["adding"]:
            return
        old = next((q for q in st["queue"] if q["infohash"] == h), None)
        if old is not None and ((text and not old.get("text")) or _more_probe(old.get("probe"), probe) != old.get("probe")):
            old["text"] = bool(old.get("text") or text)
            old["probe"] = _more_probe(old.get("probe"), probe)
            self.store.put(METACHECK_KEY, st)
        if old is not None and (old.get("first") or not first):
            return
        if old is not None:
            st["queue"].remove(old)
        item = old or {"infohash": h, "magnet": magnet or "magnet:?xt=urn:btih:" + h,
                       "covers": covers if isinstance(covers, str) else list(covers or []), "nas_size": nas_size}
        item["first"] = bool(first)
        item["text"] = bool(item.get("text") or text)
        item["probe"] = _more_probe(item.get("probe"), probe)
        at = next((i for i, q in enumerate(st["queue"]) if not q.get("first")), len(st["queue"])) if first \
            else len(st["queue"])
        st["queue"].insert(at, item)
        self.store.put(METACHECK_KEY, st)

    def waiting(self) -> bool:
        """Checks queued or running: the runner comes back in CHECK_FAST_S, not TICK_S."""
        st = self._load()
        return bool(st["queue"] or st["active"] or st["adding"])

    def running(self) -> bool:
        """Checks in qB now: the runner looks at them every CHECK_POLL_S."""
        st = self._load()
        return bool(st["active"] or st["adding"])

    def probing(self) -> bool:
        """A probe's pieces on their way: the runner looks every PROBE_POLL_S, so little more than the
        first 4 MiB come down before its torrent is stopped."""
        return any("probe_at" in j and "probe_job" not in j for j in self._load()["active"].values())

    def _row(self, h):
        rows = self.qbit.get_json("/api/v2/torrents/info", {"hashes": h}) or []
        return rows[0] if rows else None

    def _rows(self, hashes):
        """{infohash: qB's row} of these torrents, asked in one call."""
        if not hashes:
            return {}
        rows = self.qbit.get_json("/api/v2/torrents/info", {"hashes": "|".join(hashes)}) or []
        return {str(r.get("hash") or "").lower(): r for r in rows}

    def _owner_busy(self) -> bool:
        """Do the owner's own downloads fill qB, or does one of them wait for a slot? Checks don't count."""
        rows = [r for r in self.qbit.get_json("/api/v2/torrents/info", {"filter": "downloading"}) or []
                if r.get("category") != CHECK_CATEGORY]
        return sum(1 for r in rows if r.get("state") in _LOADING) >= QB_BUSY \
            or any(r.get("state") == "queuedDL" for r in rows)

    def _check_root(self):
        """qB's own path for magnet-check's folder: its default save path, then magnet-check."""
        return self._base() + "/" + CHECK_CATEGORY

    def _category(self):
        """magnet-check's folder, its category made if qB doesn't have it."""
        root = self._check_root()
        if CHECK_CATEGORY not in (self.qbit.get_json("/api/v2/torrents/categories") or {}):
            self.qbit.post("/api/v2/torrents/createCategory", {"category": CHECK_CATEGORY, "savePath": root})
        return root

    def _add(self, h, magnet, root):
        """Metadata only, in magnet-check, in a folder of its own (magnet-check/<hash>) that no real
        download shares: automatic management off, so the category never moves it. Forced, so it takes none of
        the owner's download slots; in the add itself, since a force start sent after its metadata had come and
        stopped it would start it again."""
        self.qbit.post("/api/v2/torrents/add", {"urls": magnet, "category": CHECK_CATEGORY, "savepath": f"{root}/{h}",
                                                 "autoTMM": "false", "stopCondition": "MetadataReceived", "forced": "true"})

    def _start(self, st, now, new=True):
        # An add recorded before a restart: in qB, it is this checker's own and running; not in qB, it
        # never got there and goes back to the head of the queue.
        for h, item in list(st["adding"].items()):
            if self._row(h) is not None:
                st["active"][h] = dict(item, started=now, added=True)
            else:
                st["queue"].insert(0, item)
            del st["adding"][h]
        picked, probing = [], any(j.get("probe") for j in st["active"].values())
        for item in st["queue"] if new else ():
            if len(st["active"]) + len(picked) >= AT_ONCE:
                break
            if item.get("probe") and probing:
                continue                 # one probe at a time: it downloads, where the others only ask
            probing = probing or bool(item.get("probe"))
            picked.append(item)
        there = self._rows([item["infohash"] for item in picked])
        busy = root = None               # asked once, only if something is added
        for item in picked:
            h = item["infohash"]
            if h in there:
                # Already in qB, in whatever category (magnet-check too): read where it is. It was not
                # added here, so it is never removed.
                st["queue"].remove(item)
                st["active"][h] = dict(item, started=now, added=False)
            else:
                if busy is None:
                    busy = self._owner_busy()
                if busy:
                    return               # a turn missed
                root = root or self._category()
                st["queue"].remove(item)
                st["adding"][h] = item
                self.store.put(METACHECK_KEY, st)    # the add is on record before it is made
                self._add(h, item["magnet"], root)
                del st["adding"][h]
                st["active"][h] = dict(item, started=now, added=True)

    def _finish(self, h, job, row, verdict, files=None, text=None, probe=None):
        out = {"infohash": h, "verdict": verdict}
        name = str((row or {}).get("name") or "").strip()
        if files and name and name.lower() != h:
            out["name"] = name          # the torrent's own name: a site title may be cut or retitled
        if files:
            out["files"] = [[str(f.get("name", "")), f.get("size") or 0] for f in files]
        if text is not None:
            out["text"] = text
        if probe is not None:
            out["probe"] = probe
        fetched = "text_at" in job or "probe_at" in job
        if not job.get("added") or row is None:
            return out                   # not ours, or already gone from qB: nothing to remove
        row = self._row(h)               # as it is now, not as it was when this look at them all began
        if row is None:
            return out
        if row.get("category") != CHECK_CATEGORY:
            out["left"] = True           # someone moved it out of magnet-check: theirs now, left alone
            return out
        if fetched and self._own_folder(h, row):
            # It fetched its text file, or a probe's first pieces (and the pieces those share), into its own
            # folder, which no other torrent uses: those go with it, and nothing else can (the hub, W4 Task 21).
            self.qbit.post("/api/v2/torrents/delete", {"hashes": h, "deleteFiles": "true"})
            return out
        # A metadata check writes nothing, so it never deletes files (the hub, 2026-12-22).
        self.qbit.post("/api/v2/torrents/delete", {"hashes": h, "deleteFiles": "false"})
        if row.get("downloaded") or fetched:
            out["left"] = True           # bytes were written all the same: the torrent goes, its files stay
        return out

    def _base(self):
        status, _, body = self.qbit.request("GET", "/api/v2/app/defaultSavePath")
        base = (body or b"").decode("utf-8", "replace").strip() if status == 200 else ""
        if not base.startswith("/"):
            raise ValueError("qB gave no default save path")
        return base.rstrip("/")

    def _own_folder(self, h, row):
        """Is the torrent where this checker put it: in magnet-check, saved in magnet-check/<hash>, its
        incomplete files (if qB keeps them apart) there too? Only then are its files ever deleted."""
        if row is None or row.get("category") != CHECK_CATEGORY:
            return False
        want = self._check_root() + "/" + h
        save = str(row.get("save_path") or "").rstrip("/")
        temp = str(row.get("download_path") or "").rstrip("/")
        return save == want and (not temp or temp == want or temp.startswith(want + "/"))

    def _text(self, row, name):
        """{"file", "source", "attrs"} from the text file's bytes, read through the relay where qB saved
        it; {"file", "error"} when it can't be read."""
        source = "mediainfo" if name.lower().endswith(".txt") else "nfo-file"
        base = self._base()
        save = str(row.get("save_path") or "").rstrip("/")
        if self.read is None or not (save == base or save.startswith(base + "/")):
            return {"file": name, "error": "not readable"}
        rel = (save[len(base):].strip("/") + "/" + name).lstrip("/")
        try:
            data = self.read(rel)
        except Exception:
            return {"file": name, "error": "not readable"}
        if not isinstance(data, (bytes, bytearray)) or len(data) > TEXT_MAX:
            return {"file": name, "error": "not readable"}
        return {"file": name, "source": source, "attrs": read_text(bytes(data).decode("utf-8", "replace"))}

    def _text_step(self, h, job, row, files, verdict, now):
        """After the metadata of a text check: (done, text). Its own torrent, in its own folder, gets the
        text file alone (every other file at priority 0) and is started; a torrent already in qB is read
        in place only when the file is there, and never changed."""
        pick = text_file([(f.get("name", ""), f.get("size") or 0) for f in files])
        if pick is None or self.read is None:
            return True, None
        i, name = pick
        if not job.get("added"):
            if (files[i].get("progress") or 0) >= 1:
                return True, self._text(row, name)
            return True, None
        if not self._own_folder(h, row):
            return True, None
        others = [str(f.get("index", n)) for n, f in enumerate(files) if n != i]
        if others:
            self.qbit.post("/api/v2/torrents/filePrio", {"hash": h, "id": "|".join(others), "priority": "0"})
        self.qbit.start([h])
        job.update(text_at=now, text_file=name, text_index=i, verdict=verdict)
        return False, None

    def _probe_step(self, h, job, row, files, verdict, now):
        """After the metadata of a probe check: (done, probe). Its own torrent, in its own folder, gets its
        largest Matroska file alone (every other file at priority 0), sequential, capped at PROBE_LIMIT, and
        is started; a torrent already in qB is never changed, so never probed."""
        if self.head is None or not job.get("added") or not self._own_folder(h, row):
            return True, None
        mkv = [(f.get("size") or 0, n) for n, f in enumerate(files)
               if str(f.get("name", "")).lower().endswith(_MATROSKA)]
        if not mkv:
            return True, {"error": "no Matroska file"}
        order = [max(mkv)[1]]
        episodes = [n for n, f in enumerate(files) if _episode_file(f.get("name"))]
        if job.get("probe") == "all" and all(str(files[n].get("name", "")).lower().endswith(_MATROSKA)
                                             for n in episodes):
            order = episodes            # in the torrent's order; a non-Matroska one leaves one file standing
        i = order[0]
        others = [str(f.get("index", n)) for n, f in enumerate(files) if n != i]
        if others:
            self.qbit.post("/api/v2/torrents/filePrio", {"hash": h, "id": "|".join(others), "priority": "0"})
        if not row.get("seq_dl"):
            self.qbit.post("/api/v2/torrents/toggleSequentialDownload", {"hashes": h})
        self.qbit.post("/api/v2/torrents/setDownloadLimit", {"hashes": h, "limit": str(PROBE_LIMIT)})
        self.qbit.start([h])
        job.update(probe_order=order, probe_reads=[], verdict=verdict, all=len(order) > 1)
        self._probe_file(job, files, i, now)
        return False, None

    @staticmethod
    def _probe_file(job, files, i, now):
        job.pop("probe_job", None)
        job.update(probe_at=now, probe_file=str(files[i].get("name", "")), probe_index=i,
                   probe_size=files[i].get("size") or 0)

    def _probe_read(self, h, job, files, read, now):
        """One file's header read (or given up): the next file in turn, or (done, probe)."""
        reads = job.setdefault("probe_reads", [])
        reads.append(read)
        order = job.get("probe_order") or [job["probe_index"]]
        if len(reads) < len(order):
            prev, i = order[len(reads) - 1], order[len(reads)]
            self.qbit.post("/api/v2/torrents/filePrio", {"hash": h, "id": str(files[i].get("index", i)), "priority": "1"})
            self.qbit.post("/api/v2/torrents/filePrio", {"hash": h, "id": str(files[prev].get("index", prev)),
                                                         "priority": "0"})
            self.qbit.start([h])
            self._probe_file(job, files, i, now)
            return False, None
        if not job.get("all"):
            return True, read
        ok = [r for r in reads if isinstance(r.get("attrs"), dict)]
        if not ok:
            return True, {"files": reads, "error": "no file read"}
        # What every file read says, for the whole release; each file's own runtime summed when all were read.
        attrs = {k: v for k, v in ok[0]["attrs"].items() if k != "duration"
                 and all(r["attrs"].get(k) == v for r in ok[1:])}
        if len(ok) == len(order) and all(str(r["attrs"].get("duration", "")).isdigit() for r in ok):
            attrs["runtime"] = str(sum(int(r["attrs"]["duration"]) for r in ok))
        return True, {"files": reads, "source": "stream-header", "attrs": attrs}

    def _probe_wait(self, h, job, row, files, now):
        """A probe under way: (done, probe). Once the pieces holding its file's first HEAD_BYTES are in, the
        torrent stops and the worker copies them; the copy's header comes back as the probe."""
        said = {"file": job["probe_file"], "size": job.get("probe_size") or 0}
        late = now - job["probe_at"] >= PROBE_TIMEOUT_S
        if row is None or row.get("category") != CHECK_CATEGORY or not self._own_folder(h, row):
            if "probe_job" in job:
                self.head.cancel(job["probe_job"])
            return True, dict(said, error="moved")
        if "probe_job" in job:
            got = self.head.result(job["probe_job"])
            if got is not None:
                return self._probe_read(h, job, files, dict(said, **(
                    {"error": str(got["error"])} if got.get("error") else
                    {"source": "stream-header", "attrs": dict(got.get("attrs") or {})})), now)
            if not late:
                return False, None
            self.head.cancel(job["probe_job"])
            return self._probe_read(h, job, files, dict(said, error="not read in time"), now)
        if self._head_in(h, job, files):
            self.qbit.stop([h])
            temp = str(row.get("download_path") or "").rstrip("/")
            own = self._check_root() + "/" + h
            whole = (files[job["probe_index"]].get("progress") or 0) >= 1     # moved out of the incomplete folder
            under = temp[len(own):].strip("/") if temp.startswith(own + "/") and not whole else ""
            job["probe_job"] = self.head.submit(h, (under + "/" if under else "") + job["probe_file"])
            return False, None
        if not late:
            return False, None
        return self._probe_read(h, job, files, dict(said, error="not downloaded in time"), now)

    def _head_in(self, h, job, files):
        """Are the pieces that hold the probed file's first HEAD_BYTES all downloaded?"""
        i = job.get("probe_index", -1)
        if not files or not 0 <= i < len(files):
            return False
        at = files[i].get("index", i)
        start = sum(f.get("size") or 0 for n, f in enumerate(files) if f.get("index", n) < at)
        need = min(HEAD_BYTES, files[i].get("size") or 0)
        piece = (self.qbit.get_json("/api/v2/torrents/properties", {"hash": h}) or {}).get("piece_size") or 0
        if need <= 0 or piece <= 0:
            return False
        states = self.qbit.get_json("/api/v2/torrents/pieceStates", {"hash": h}) or []
        first, last = start // piece, (start + need - 1) // piece
        return isinstance(states, list) and last < len(states) and all(x == 2 for x in states[first:last + 1])

    def settle(self, infohash, tries=0) -> None:
        """A finished check's result is saved, and off the list; or saving it failed, tries times by now."""
        st = self._load()
        st["finished"] = [dict(d, tries=tries) if d["infohash"] == infohash else d for d in st["finished"]
                          if tries or d["infohash"] != infohash]
        self.store.put(METACHECK_KEY, st)

    def tick(self, new=True, keep=False) -> list[dict]:
        """Starts queued checks (new False: none) and collects finished ones: [{"infohash", "verdict"[, "name"]
        [, "files"][, "left": True]}], "files" being [[name, size], ...] and "name" the torrent's own name
        whenever metadata came back. keep: they stay on the list, and come back each time, until settle."""
        st = self._load()
        now = self.clock()
        self._start(st, now, new)
        self.store.put(METACHECK_KEY, st)     # saved before anything else can fail, so no add is forgotten
        rows = self._rows(list(st["active"]))
        for h, job in list(st["active"].items()):
            row = rows.get(h)
            files = self.qbit.get_json("/api/v2/torrents/files", {"hash": h}) \
                if row is not None and row.get("state") not in _NO_METADATA else None
            text = probe = None
            if "probe_at" in job:
                done, probe = self._probe_wait(h, job, row, files, now)
                if not done:
                    self.store.put(METACHECK_KEY, st)
                    continue
                verdict = job.get("verdict")
            elif "text_at" in job:
                # Its text file is on its way: read once it is all there, given up after TEXT_TIMEOUT_S.
                i = job.get("text_index", -1)
                f = files[i] if files and 0 <= i < len(files) else None
                verdict = job.get("verdict")
                if f is not None and (f.get("progress") or 0) >= 1 and row.get("category") == CHECK_CATEGORY:
                    text = self._text(row, job["text_file"])
                elif row is not None and row.get("category") == CHECK_CATEGORY \
                        and now - job["text_at"] < TEXT_TIMEOUT_S:
                    continue
                else:
                    text = {"file": job["text_file"], "error": "not downloaded in time"}
            elif files:
                verdict = metadata_verdict([(f.get("name", ""), f.get("size") or 0) for f in files],
                                           job.get("nas_size"), job.get("covers") or [])
                if job.get("text"):
                    done, text = self._text_step(h, job, row, files, verdict, now)
                    if not done:
                        self.store.put(METACHECK_KEY, st)
                        continue
                elif job.get("probe"):
                    if any("probe_at" in j for j in st["active"].values()):
                        continue             # asked for while it ran: it waits for the probe under way
                    done, probe = self._probe_step(h, job, row, files, verdict, now)
                    if not done:
                        self.store.put(METACHECK_KEY, st)
                        continue
            elif now - job["started"] >= METADATA_TIMEOUT_S:
                # Gone from qB (removed by hand, or lost in an error): nothing was learned, so "unknown".
                verdict = "dead" if row is not None else "unknown"
            else:
                continue
            st["finished"].append(self._finish(h, job, row, verdict, files, text, probe))
            del st["active"][h]
            self.store.put(METACHECK_KEY, st)    # each finish kept at once: a later qB error loses none
        self._start(st, now, new)             # the next check starts in the tick that finished one
        done = st["finished"]
        if not keep:
            st["finished"] = []
        self.store.put(METACHECK_KEY, st)
        return done


# Part 4: the runner (Task 16). It runs on the NAS and contacts no tracker: scrape jobs go to the seedbox
# worker as files through the relay, and the results come back the same way. Only W1's writer writes
# .nfo files; this queues rows for it.

TICK_S = 3600               # a check tick: at most one scrape job (2000 hashes) an hour reaches trackers
STREAM_WAIT_S = 60          # while someone watches on Plex, look again in a minute and do nothing else
JOB_STALE_S = 2 * 86400     # a job with no result by then is dropped, so its links are due again
WORKER_STALE_S = 1800       # no result from the worker for this long, with a job waiting: attention
JOBS_KEY = "nfo.check.jobs"
LAST_RESULT_KEY = "nfo.worker.last_result"
STALE_KEY = "nfo-worker-stale"
RESULT_LIMIT = 64 * 1024 * 1024     # a 2000-hash scrape result with many trackers passes 4 MiB
SAVE_TRIES = 2              # a result that fails to save this many times is set aside (deleted, not retried)
RECENT_KEY = "nfo.check.recent"     # {infohash: check at}: saved, not yet in the index (the writer lags)
RECENT_KEEP_DAYS = 40
LAST_SUBMIT_KEY = "nfo.check.last_submit"
HEAD_JOBS_KEY = "nfo.head.jobs"         # {job id: {"at", "infohash"[, "saved", "out", "head_gone"]}}: probes' copies
META_FILES_PREFIX = "nfo.meta.files."   # + infohash: {"at", "verdict", "files"}, every check that got metadata
META_SEEN_KEY = "nfo.meta.seen"         # {target: its index links' signature}, as last read for primaries
META_SCAN_MAX = 100                     # targets with changed links read per tick
META_ASKED_KEY = "nfo.meta.asked"       # {infohash: when its file list was asked for}, while there is none
META_AGAIN_DAYS = 30                    # a living link nobody sent a file list for is asked again after this
META_FIRST_KEY = "nfo.meta.first"       # [target, ...]: links that gate an action (a delete waits on them):
                                        # read every tick until checked, and checked before the rest
_LIVE = ("alive", "unchecked")
DROPPED_SUFFIX = ".dropped"         # <runner key>.dropped: {id: {"at", "job", "tries"}}, stale jobs to clear up
LATE_WINDOW_S = 600                 # a worker run (285 s) that had a dropped job open has written by then
DROP_TRIES = 3                      # failed deletes for a dropped job before it is forgotten
_JOB_ID = re.compile(r"[A-Za-z0-9_-]{1,64}")
_CHECK_FIELDS = {f.name for f in dataclasses.fields(Check)}


def now_of(ctx) -> datetime.datetime:
    return datetime.datetime.fromtimestamp(ctx.clock(), datetime.timezone.utc)


def _iso(t):
    return t.isoformat(timespec="seconds")


def new_job_id(prefix):
    return f"{prefix}-{uuid.uuid4().hex[:16]}"


def put_job(ctx, job) -> None:
    """Up under its own name: the relay renames nothing on the seedbox. The worker leaves one it can't read yet."""
    ctx.relay.upload(f"{WORKER_ROOT}/jobs/{job['id']}.json", json.dumps(job).encode())


def fetch_result(ctx, job_id):
    """The worker's result for one of our jobs, or None while there is none (or it can't be read yet)."""
    try:
        raw = ctx.relay.fetch(f"{WORKER_ROOT}/results/{job_id}.json", limit=RESULT_LIMIT)
    except Exception as e:
        if "larger than" in str(e):
            ctx.log(f"nfo: the worker result {job_id} is too large to read (over {RESULT_LIMIT} bytes); set aside")
            return {"id": job_id, "error": "result too large to read", "items": []}
        return None                 # not there yet, or the relay is away: the next tick looks again
    try:
        out = json.loads(raw)
    except ValueError:
        return None
    return out if isinstance(out, dict) else None


def delete_worker_file(ctx, key: str, job_id, sub: str, ext: str = ".json") -> bool:
    """Deletes <WORKER_ROOT>/<sub>/<job_id><ext> on the seedbox, and nothing else: Magnet's own scratch files
    (the owner's yes on result deletes, and the hub's ruling that job files are the same kind). Only "jobs" or
    "results", only an id of the right shape that this runner created: a result of a job saved under `key`,
    or the job or result file of a job dropped as stale (`key` + DROPPED_SUFFIX). ext ".head": a head job's
    copy (the hub, A39: the job's own output in results/), only in results and only for HEAD_JOBS_KEY. The
    path is built here. A 404 is an answer: the relay looks through a mount that doesn't show this folder, so
    asking again never helps (12-23: every result, every tick). The worker clears its old results itself."""
    if sub not in ("jobs", "results"):
        ctx.log(f"nfo: refused to delete a worker file in {sub!r}: only jobs and results")
        return False
    if ext != ".json" and not (ext == ".head" and sub == "results" and key == HEAD_JOBS_KEY):
        ctx.log(f"nfo: refused to delete the worker file {sub}/{job_id}{ext}: not a head job's copy")
        return False
    if not isinstance(job_id, str) or not _JOB_ID.fullmatch(job_id):
        ctx.log(f"nfo: refused to delete a worker file for the id {job_id!r}: not a job id")
        return False
    job = (ctx.store.get(key, {}) or {}).get(job_id)
    saved = isinstance(job, dict) and job.get("saved") is True
    dropped = job_id in (ctx.store.get(key + DROPPED_SUFFIX, {}) or {})
    if not (dropped or (saved and sub == "results")):
        ctx.log(f"nfo: refused to delete the worker file {sub}/{job_id}{ext}: not one {key} saved or dropped")
        return False
    try:
        ctx.relay.call("POST", "v1/delete", body={"path": f"{WORKER_ROOT}/{sub}/{job_id}{ext}"})
    except Exception as e:
        if str(e).startswith("POST v1/delete: 404"):
            return True
        ctx.log(f"nfo: deleting the worker file {sub}/{job_id}{ext} failed: {e}")
        return False
    return True


def delete_result(ctx, key: str, job_id) -> bool:
    return delete_worker_file(ctx, key, job_id, "results")


def _clear_dropped(ctx, key, now) -> None:
    """A dropped job's file goes at once, so a worker that comes back never runs it beside its replacement.
    A result it may still write (a run that had it open) goes unread after LATE_WINDOW_S, then the id is
    forgotten; a delete that keeps failing is given up after DROP_TRIES."""
    dkey = key + DROPPED_SUFFIX
    dropped = ctx.store.get(dkey, {}) or {}
    if not dropped:
        return
    for jid, d in list(dropped.items()):
        if not d.get("job"):
            if delete_worker_file(ctx, key, jid, "jobs"):
                d["job"] = True
            else:
                d["tries"] = d.get("tries", 0) + 1
        at = _when(d.get("at") or "")
        if d.get("job") and (at is None or now - at >= datetime.timedelta(seconds=LATE_WINDOW_S)):
            if key == HEAD_JOBS_KEY and not d.get("head"):
                # A copy is written only with a result that has none of an error, so a failed delete may
                # be of nothing: once tried, it is not tried again.
                delete_worker_file(ctx, key, jid, "results", ".head")
                d["head"] = True
            if delete_worker_file(ctx, key, jid, "results"):
                del dropped[jid]
                continue
            d["tries"] = d.get("tries", 0) + 1
        if d.get("tries", 0) >= DROP_TRIES:
            ctx.log(f"nfo: gave up clearing the dropped worker job {jid}")
            del dropped[jid]
    ctx.store.put(dkey, dropped)


def result_saved(ctx, now) -> None:
    ctx.store.put(LAST_RESULT_KEY, _iso(now))
    ctx.attention_clear(STALE_KEY)


def drop_stale_and_watch(ctx, key, jobs, now) -> bool:
    """Drops jobs past JOB_STALE_S (returns whether any went) and posts the worker-stale attention when a
    job has waited past WORKER_STALE_S and no result at all has come back for as long."""
    dropped = False
    waiting = False
    for jid, job in list(jobs.items()):
        if job.get("saved"):
            continue
        at = _when(job.get("at") or "")
        if at is None or now - at >= datetime.timedelta(seconds=JOB_STALE_S):
            del jobs[jid]
            dropped = True
            gone = ctx.store.get(key + DROPPED_SUFFIX, {}) or {}
            gone[jid] = {"at": _iso(now), "job": False, "tries": 0}
            ctx.store.put(key + DROPPED_SUFFIX, gone)
        elif now - at >= datetime.timedelta(seconds=WORKER_STALE_S):
            waiting = True
    if dropped:
        ctx.store.put(key, jobs)    # the guard reads the store: a dropped id is no longer a pending job
    _clear_dropped(ctx, key, now)
    last = _when(ctx.store.get(LAST_RESULT_KEY, "") or "")
    if waiting and (last is None or now - last >= datetime.timedelta(seconds=WORKER_STALE_S)):
        ctx.attention(STALE_KEY, "The seedbox worker has stopped answering",
                      "No result has come back from the seedbox worker for 30 minutes while jobs wait. "
                      "A restart there may have stopped its screen loop.")
    return dropped


def finish_saved(ctx, key, jobs) -> None:
    """Deletes the result files of saved jobs and drops their ids (a failed delete is tried next tick)."""
    for jid in [j for j, job in jobs.items() if job.get("saved")]:
        if delete_result(ctx, key, jid):
            del jobs[jid]
    ctx.store.put(key, jobs)


def run(ctx, sleep=None, tick=None) -> None:
    """Forever: tick, then sleep as long as it says. An exception is logged and the runner waits TICK_S."""
    from .levers import sleeper
    tick, sleep = tick or globals()["tick"], sleep or sleeper("check")
    while True:
        try:
            wait = tick(ctx)
        except Exception as e:
            ctx.log(f"nfo: {getattr(tick, '__module__', 'runner')} tick failed: {type(e).__name__}: {e}")
            wait = TICK_S
        sleep(wait)


def trackers_of(uri: str) -> list[str]:
    try:
        return urllib.parse.parse_qs(urllib.parse.urlsplit(uri or "").query).get("tr", [])
    except ValueError:
        return []


def units_of(covers) -> list[str]:
    if isinstance(covers, (list, tuple)):
        return [str(u) for u in covers if u]
    return [u.strip() for u in str(covers or "").split(",") if u.strip()]


def _history(ctx, target, link_id) -> list[Check]:
    rows = ctx.store.nfo_check_history(target, link_id) or []
    out = [Check(**{k: v for k, v in r.items() if k in _CHECK_FIELDS}) for r in rows]
    return sorted(out, key=lambda c: c.at, reverse=True)


def _state(ctx, row) -> dict:
    gone = None
    if row.get("status") == "dead-a-month":
        gone = {"reason": "dead-a-month", "since": row.get("since") or "", "recheck_until": row.get("recheck_until") or ""}
    return {"checks": _history(ctx, row["target"], row["link_id"]), "status": row.get("status") or "",
            "abandoned": gone, "last_check": row.get("checked") or ""}


def _expected_size(row):
    """The size a movie link's metadata check compares with: the link's own recorded size, or None."""
    size = row.get("size")
    return int(size) if isinstance(size, (int, float)) and size > 0 else None


def _save_scrape(ctx, job, result, checker, now):
    if result.get("error"):
        ctx.log(f"nfo: the worker could not run scrape job {result.get('id')}: {result['error']}")
    at = result.get("finished") or _iso(now)
    found = {}
    for it in result.get("items") or []:
        if isinstance(it, dict) and isinstance(it.get("infohash"), str):
            found[it["infohash"].lower()] = interpret(it.get("per_tracker") or [], at)
    from .levers import look_counted
    from .score import link_odds
    rows = {(r["target"], r["link_id"]): r for r in ctx.store.nfo_links()}
    recent = ctx.store.get(RECENT_KEY, {}) or {}
    for target, link_id, infohash, units in job.get("links") or []:
        c, r = found.get(infohash), rows.get((target, link_id))
        if c is None or r is None or (r.get("infohash") or "").lower() != infohash:
            continue                # not answered, or the link went (or changed) while the job was out
        try:
            st = _state(ctx, r)
            logged = any(x.at == c.at for x in st["checks"])     # a rerun after a kill: logged once only
            if logged:
                st["checks"] = [x for x in st["checks"] if x.at != c.at]
            out = apply_result(st, c, now)
            if not logged:
                ctx.store.nfo_check_log(target, link_id, infohash, units, c)
            ctx.enqueue(nfoqueue.check(target, infohash, c, "alive" if out["revive"] else out["status"],
                                       link_odds(out["checks"], c.trackers, None)))
            recent[infohash] = c.at
            if out["needs_metadata"] and checker is not None:
                checker.queue(infohash, r.get("uri") or "", units, _expected_size(r))
        except Exception as e:
            ctx.log(f"nfo: the check of {infohash} for {target} {link_id} was skipped: {e}")
    ctx.store.put(RECENT_KEY, recent)
    for h in job.get("looks") or []:
        if h in found:
            look_counted(ctx, h, found[h])


def pack_covers(doc, files):
    """What a pack's file list holds, as covers says it: a season whole when it has every real episode the show's .nfo
    lists for it, else its episodes one by one. None when no file names an episode, or the show goes by dates."""
    held = {}
    for name, _ in files or ():
        for season, episode in _held_episodes(str(name)) if _episode_file(name) else ():
            held.setdefault(season, set()).add(episode)
    whole, terms = [], []
    for n in sorted(held):
        entries = [e for s in doc.seasons if s.number == n for e in s.episodes if e.on_nas or e.missing != "unconfirmed"]
        real = [(_covered_units(e.key) or {}).get("episodes") for e in entries]
        if not all(real):
            return None
        if real and set().union(*real) <= {(n, e) for e in held[n]}:
            whole.append(n)
        else:
            terms += [(n, f"S{n:02d}E{a:02d}" + (f"-E{b:02d}" if b > a else "")) for a, b in _runs(held[n])]
    terms += [(a, f"S{a:02d}" + (f"-S{b:02d}" if b > a else "")) for a, b in _runs(whole)]
    return ",".join(t for _, t in sorted(terms)) or None


def _runs(numbers):
    """[(first, last)] of the consecutive numbers."""
    out = []
    for n in sorted(numbers):
        if out and out[-1][1] == n - 1:
            out[-1] = (out[-1][0], n)
        else:
            out.append((n, n))
    return out


def _pack_holds(ctx, r, files):
    """(what a pack's file list says it covers, or None; whether it holds any of the show's files here, None for a
    link whose own name says what it is). A complete series claims every season only because we guessed so, and one of
    several seasons may lack some: neither is wrong for that. With no episode named, as many videos as we have
    episodes in those seasons will do."""
    from . import search
    if not files or r.get("kind") not in search.PACK_KINDS:
        return None, None
    try:
        doc = ctx.read(r["target"])
    except Exception as e:
        ctx.log(f"nfo: the files of {r['infohash']} were not compared with {r['target']}: {e}")
        return None, None
    if doc is None:
        return None, None
    covers = pack_covers(doc, files)
    if r["kind"] not in search.WHOLE_KINDS:
        return covers, None
    here = [k for s in doc.seasons for e in s.episodes if e.on_nas for k in search._keys(e.key) or [e.key]]
    if covers:
        return covers, any(search.unit_held(covers, k) for k in here)
    link = SimpleNamespace(covers=r.get("covers") or "")
    need = [k for s in doc.seasons if search._covers(link, f"S{s.number:02d}") for e in s.episodes if e.on_nas
            for k in search._keys(e.key) or [e.key]]
    return None, sum(map(_episode_file, (n for n, _ in files))) >= len(need) > 0


def _our_files(ctx, r, files):
    """(any, all): does a file list hold the very files a link stands for? A film's holds all with any version's."""
    from . import search
    if not files or max((s for _, s in files if isinstance(s, int)), default=0) < SAME_FILE_MIN:
        return False, False
    try:
        doc = ctx.read(r["target"])
    except Exception as e:
        ctx.log(f"nfo: the files of {r['infohash']} were not compared with {r['target']}: {e}")
        return False, False
    own = search.own_files(doc, r.get("covers") or "", files) if doc is not None else []
    return any(own), any(own) if isinstance(doc, MovieDoc) else bool(own) and all(own)


def _lacks_episodes(ctx, r, name, files) -> bool:
    """A link recorded for a season its name doesn't say (the hub, 12-22): does its file list hold fewer episodes of
    that season than the NAS does? Files that name their episodes are counted by them, others one each, samples
    never. False for a name that says its season, and while the show can't be read."""
    from . import search
    from .match import _SAMPLE
    want = _covered_units(r.get("covers") or "")
    name = name or str(r.get("name") or "")
    if not want or len(want["seasons"]) != 1 or not name or search._names_unit(name, r["covers"]) is not None:
        return False
    [number] = want["seasons"]
    try:
        doc = ctx.read(r["target"])
    except Exception as e:
        ctx.log(f"nfo: the files of {r['infohash']} were not compared with {r['target']}: {e}")
        return False
    season = next((x for x in getattr(doc, "seasons", []) if x.number == number), None)
    need = {k for e in getattr(season, "episodes", []) if e.on_nas for k in search._keys(e.key) or [e.key]}
    videos = [str(n) for n, _ in files if _is_video(str(n)) and not _SAMPLE.search(str(n))]
    named = {ep for n in videos for ep in _held_episodes(n)}
    have = sum(1 for s, _ in named if s == number) if named else len(videos)
    return have < len(need)


def _held_episodes(name):
    """{(season, episode)} a file's own name says, a range filled in (S01E01-E04: four)."""
    from .release import parse_release
    r = parse_release(name.rsplit("/", 1)[-1])
    return {(r.season, e) for e in range(r.episodes[0], r.episodes[-1] + 1)} if r.season is not None and r.episodes else set()


def box_over(store) -> bool:
    """Was the seedbox account over BOX_TASKS_MAX at the last count?"""
    return ((store.get(BOX_KEY) or {}).get("tasks") or 0) > BOX_TASKS_MAX


def _box_full(ctx, now) -> bool:
    """Is the seedbox account near its cap of tasks? By the last count in the worker's log, read at most every
    CHECK_FAST_S. One that is old or can't be read stops nothing: the worker's silence has its own attention."""
    at, was = _when((ctx.store.get(BOX_KEY) or {}).get("at") or ""), box_over(ctx.store)
    if at is not None and now - at < datetime.timedelta(seconds=CHECK_FAST_S):
        return was
    tasks = 0
    try:
        lines = _BOX_LINE.findall(ctx.relay.fetch(WORKER_LOG, limit=WORKER_LOG_LIMIT).decode("utf-8", "replace"))
        when = _when(lines[-1][0]) if lines else None
        if when is not None and now - when < datetime.timedelta(seconds=BOX_FRESH_S) and lines[-1][1].isdigit():
            tasks = int(lines[-1][1])
    except Exception:
        pass
    ctx.store.put(BOX_KEY, {"at": _iso(now), "tasks": tasks})
    full = box_over(ctx.store)
    if full != was:
        ctx.log(f"nfo: no new link checks for now: the seedbox runs {tasks} tasks" if full
                else "nfo: the seedbox has room again: link checks go on")
    return full


def _look(ctx, checker, now, new=True) -> bool:
    """_metadata, with an error logged and not raised: a qB that is away for a moment costs CHECK_FAST_S, not the
    hour a failed tick waits, and never the rest of the tick."""
    try:
        _metadata(ctx, checker, now, new)
        return True
    except Exception as e:
        ctx.log(f"nfo: the running link checks were not looked at: {type(e).__name__}: {e}")
        return False


def _metadata(ctx, checker, now, new=True):
    if checker is None:
        return
    for done in checker.tick(new=new and not (checker.waiting() and _box_full(ctx, now)), keep=True) or []:
        job = {"tries": done.get("tries") or 0}
        saved = save_tried(ctx, f"of the check of {done.get('infohash')}", job, lambda: _save_metadata(ctx, done, now))
        checker.settle(done.get("infohash"), 0 if saved else job["tries"])


def _save_metadata(ctx, done, now) -> None:
    """One finished metadata check: its file list, and what follows from it for every title with that link."""
    h = str(done.get("infohash") or "").lower()
    name = str(done.get("name") or "")
    before = None if done.get("tries") else (link_files(ctx.store, h) or {}).get("files")   # a first try may have stored it
    text = done.get("text") if isinstance(done.get("text"), dict) else None
    probe = done.get("probe") if isinstance(done.get("probe"), dict) else None
    if done.get("files"):
        got = {"at": _iso(now), "verdict": done.get("verdict"), "files": done["files"]}
        if name:
            got["name"] = name
        old = link_files(ctx.store, h) or {}
        for k, v in (("text", text), ("probe", probe)):
            if v is not None or k in old:
                got[k] = v if v is not None else old[k]     # read or tried: not fetched again
        ctx.store.put(META_FILES_PREFIX + h, got)
        detail.files_known(ctx, h, now)
    else:
        from .levers import look_failed
        look_failed(ctx, h, done.get("verdict"))
    attrs = {}
    for said in (text, probe):
        if said is not None and not said.get("error"):
            attrs.update({a: {"value": v, "source": said.get("source")} for a, v in (said.get("attrs") or {}).items()})
    files = (link_files(ctx.store, h) or {}).get("files") if done.get("files") else None
    for r in ctx.store.nfo_links():
        if (r.get("infohash") or "").lower() != h:
            continue
        fresh = bool(name) and name != (r.get("name") or "")
        ours, all_ours = _our_files(ctx, r, files)
        covers, holds = _pack_holds(ctx, r, files)
        read = bool(covers) and (files != before or covers != (r.get("covers") or ""))
        # One that holds our very file counts in full from now on: the .nfo is written again (the hub, 12-23).
        if fresh or attrs or read or (ours and files != before):
            # The torrent's own name and what its own text says, for W1's writer (W4 Task 21): the
            # name replaces a cut site title and fills what it states; the text fills what the name
            # left unknown. W4 never writes the .nfo itself.
            ctx.enqueue(nfoqueue.evidence(r["target"], h, {"name": name if fresh else "", "attrs": attrs,
                                                           "at": _iso(now), **({"covers": covers} if read else {})}))
        if r.get("status") == "dead-a-month":
            continue
        verdict = "ok" if all_ours else "wrong" if fake(files) else "ok" if holds else "wrong" if holds is False else done.get("verdict")
        if verdict == "ok" and _lacks_episodes(ctx, r, name, done.get("files") or []):
            verdict = "wrong"
        ab = abandon(_history(ctx, r["target"], r["link_id"]), verdict, now)
        if ab is not None:
            ctx.enqueue(nfoqueue.abandon(r["target"], h, ab[0], _iso(now), ab[1], fake=ab[0] == "wrong" and bool(fake(files))))
    if done.get("left"):
        ctx.attention(f"nfo-check-left-{h[:8]}", "A link check left a torrent in qBittorrent",
                      f"The metadata check of {h} left its torrent in qBittorrent: it was moved out of "
                      f"{CHECK_CATEGORY}, or it had written data. Its files were kept.")


def link_files(store, infohash):
    """{"at", "verdict", "files": [[name, size], ...][, "name"][, "text"]} for a hash a metadata check
    has read, else None. "text": the torrent's own .nfo or mediainfo .txt as read ({"file", "source",
    "attrs"}), or as tried ({"file", "error"})."""
    v = store.get(META_FILES_PREFIX + str(infohash or "").lower())
    return v if isinstance(v, dict) else None


def link_unknowns(doc, ln, learned=None, gating=False, listed=None, files=None, target="", store=None) -> list:
    """The floor attributes W1's matcher can't confirm for this link against the NAS copy of each unit it
    stands for (and any its states string records as unknown), in FLOOR_ATTRS order: what its own .nfo
    or mediainfo text could fill (W4 Task 21). For a link a delete waits on (gating), also fps and
    language (GATE_ATTRS) unless known: a frame rate in its quality or its name, or either one its
    states call stated or evidenced, or a language in its quality. A remux's name states the floor but not these.
    Gating, also a season floor still undecided (CUT_ATTRS: deletes are strict, the hub 12-22), which only a
    probe's runtime, the episodes' listed total (listed, W6's list) or its own file sizes (files, its
    metadata read's [name, size]) settle, never a text read; the coverage of a TV link whose name says no
    season, until its file list is read (_metadata judges it then); and the edition. An unknown identity (a
    film's year one off or missing, a shortened title; a show's shared title or country, which target and store
    give) is listed for any link: its own text may name it. One that holds our very files leaves nothing open.
    Gating, "match" too for a link a unit of its refuses, or that stands for none: an empty list says proved."""
    from . import search
    from .evidence import link_evidence, parse_states
    from .match import FLOOR_ATTRS, HIGH_FPS, match_detail, unconfirmed
    from .release import parse_release
    states_now = parse_states(ln.states)
    out = {a for a, st in states_now.items() if st == "unknown"}
    if gating:
        if (not getattr(ln.quality, "fps", "") and not HIGH_FPS.search(ln.name or "")
                and states_now.get("fps") not in ("stated", "evidenced")):
            out.add("fps")
        if not getattr(ln.quality, "language", "") and states_now.get("language") not in ("stated", "evidenced"):
            out.add("language")
    cand = parse_release(ln.name or "")
    ours = rest = refused = False
    for unit, kind, file in units_with_links(doc, [ln]):
        if kind != "movie" and not search._covers(ln, unit):
            continue
        got = search._unit(doc, unit, kind, file, listed=listed, target=target, store=store)
        if got is None:
            continue
        own = search.own_files(doc, unit, files) if kind == "season" else [not got[5] and our_file(got[1], files)]
        if own and all(own):
            ours = True
            continue
        match_kind, states = match_detail(got[0], cand, stand_in=got[5], cand_name=ln.name,
                                          evidence=link_evidence(ln), learned=learned, nas_size=got[1],
                                          cand_size=ln.size, season=got[6], cand_files=files)
        if match_kind is not None:
            rest = True
            unknown = set(unconfirmed(states))
            if store is None and kind != "movie":
                unknown.discard("identity")             # nobody to ask whether TVDB knows another show by its title
            out |= unknown
        elif kind != "movie":
            refused = True                  # a film's link stands for one of its copies, a show's for every unit it covers
    if ours and not rest and not refused:
        return []
    if gating and (refused or not (ours or rest)):
        out.add("match")
    if files is not None:
        out.discard("coverage")
    return [a for a in FLOOR_ATTRS + ("identity",) + (("edition",) + GATE_ATTRS + CUT_ATTRS + ("match",) if gating else ())
            if a in out]


def units_with_links(doc, live):
    """(unit, kind, file) for each movie version, each season, and each episode a live link names."""
    if isinstance(doc, MovieDoc):
        return [("", "movie", v.file) for v in doc.versions]
    from .search import _EP_KEY
    units = [(f"S{x.number:02d}", "season", None) for x in getattr(doc, "seasons", [])]
    eps = {t.strip() for ln in live for t in str(ln.covers or "").split(",") if _EP_KEY.fullmatch(t.strip())}
    return units + [(e, "episode", None) for e in sorted(eps)]


def in_order(doc, unit, kind, file, live, listed=None):
    """(the live links of one unit in the order they'd be used, the hashes of those that match the copy we have, whether
    there is a copy to judge by). The ones the owner chose or put in order come first, then W1's `rank` against the copy,
    then for a show whatever else covers the unit."""
    from . import search
    from .match import rank
    got, order, judged = search._unit(doc, unit, kind, file, listed=listed), [], False
    if got is not None:
        nas, size, existing, stand_in = got[0], got[1], got[2], got[5]
        held = {e["infohash"]: e for e in existing if e["alive"] or e["unchecked"]}
        by = {ln.infohash.lower(): ln for ln in live}
        order = [by[c.infohash] for c in rank(nas, size, [e["candidate"] for e in held.values()], stand_in, floor=False,
                                              season=got[6]) if c.infohash in by]
        judged = not stand_in
    fits = {ln.infohash.lower() for ln in order}
    if kind != "movie":
        order += [ln for ln in live if ln not in order and search._covers(ln, unit)]
    mine = owners(doc, unit, file or "")
    return mine + [ln for ln in order if all(ln is not m for m in mine)], fits, judged


def primary_links(doc, listed=None) -> list:
    """Per movie version or covered TV unit, the link the owner chose, or the live (alive or unchecked) one W1's
    `rank` puts first against the NAS copy; with no NAS copy to rank against (an offloaded unit), the first one the .nfo
    lists. W1 stores no rank, so W4 ranks. Each link once. listed: W6's episode list (a season's floor).
    After them, each live link no rule matches for a copy we have (a telesync copy's own torrent): it counts only
    if it holds our very file, and only its file list says so (the hub, 12-23)."""
    from . import search
    live = [ln for ln in getattr(doc, "links", []) if ln.status in _LIVE and ln.infohash]
    out, seen, fits, judged = [], set(), set(), []
    for unit, kind, file in units_with_links(doc, live):
        order, fit, by_copy = in_order(doc, unit, kind, file, live, listed)
        fits |= fit
        if by_copy:
            judged.append(unit)
        if order and order[0].infohash.lower() not in seen:
            seen.add(order[0].infohash.lower())
            out.append(order[0])
    return out + [ln for ln in live if ln.infohash.lower() not in seen | fits and any(search._covers(ln, u) for u in judged)]


def _signature(rows) -> str:
    key = sorted([r.get("link_id") or "", (r.get("infohash") or "").lower(), r.get("status") or ""] for r in rows)
    return hashlib.sha1(json.dumps(key).encode()).hexdigest()[:16]


def _first_record(ctx, checker) -> None:
    """The metadata check when a primary link is first recorded (design: "right after a link is first
    recorded"; W9 places files from its list). A target whose links changed in the index is read, and each
    primary link with no stored file list is queued, within the checker's own pacing."""
    if checker is None:
        return
    from . import search
    by = {}
    for r in ctx.store.nfo_links():
        by.setdefault(r["target"], []).append(r)
    seen = {t: sig for t, sig in (ctx.store.get(META_SEEN_KEY, {}) or {}).items() if t in by}
    from .redo import targets as waiting
    firsts = set(ctx.store.get(META_FIRST_KEY, []) or []) | waiting(ctx.store)
    from .evidence import learned_rules
    learned = learned_rules(ctx.store)
    looked, asked = 0, dict(ctx.store.get(META_ASKED_KEY, {}) or {})
    for target, rows in sorted(by.items(), key=lambda kv: kv[0] not in firsts):
        sig = _signature(rows)
        if seen.get(target) == sig and target not in firsts:
            continue
        if looked >= META_SCAN_MAX:
            break
        looked += 1
        try:
            doc = ctx.read(target)
        except Exception as e:
            ctx.log(f"nfo: the primary links of {target} were not read: {e}")
            continue
        index = {(r.get("infohash") or "").lower(): r for r in rows}
        listed = search._listed(ctx, target)
        if doc is not None and not isinstance(doc, MovieDoc):
            search.look_up_names(ctx, target, doc, now_of(ctx))
        links = primary_links(doc, listed) if doc is not None else []
        if target in firsts and doc is not None:
            # A target a delete waits on: every live link is read, primaries first, so the gate can rest on
            # whichever link carries the evidence (the hub: a season's second swarm may hold its .nfo).
            have = {ln.infohash.lower() for ln in links}
            for ln in getattr(doc, "links", []):
                if ln.status in _LIVE and ln.infohash and ln.infohash.lower() not in have:
                    have.add(ln.infohash.lower())
                    links.append(ln)
        for ln in links:
            h = ln.infohash.lower()
            r = index.get(h)
            if r is None:
                continue            # not in the index yet: the next change brings it
            got = link_files(ctx.store, h)
            try:
                # Its own text too, when its name leaves a floor attribute unknown (W4 Task 21): once, and
                # for a link already read only if its file list has a text file to fetch. Its detail page
                # is read first, on the seedbox; the text is fetched for what the page left unknown.
                text = False
                if got is None or ("text" not in got and text_file(got.get("files")) is not None):
                    unknown = [a for a in link_unknowns(doc, ln, learned, gating=target in firsts, listed=listed,
                                                        files=(got or {}).get("files"), target=target, store=ctx.store)
                               if a not in CUT_ATTRS + ("source", "match")]     # no text settles these
                    if unknown and not detail.pending(ctx, target, h, ln.found.page):
                        told = set((detail.tried(ctx.store, h) or {}).get("attrs") or [])
                        text = any(a not in told for a in unknown)
            except Exception as e:
                ctx.log(f"nfo: the attributes of {h} for {target} were not weighed: {e}")
                text = False
            probe = False
            if got is not None and not text and target in firsts and "probe" not in got \
                    and getattr(checker, "head", None) is not None:
                try:
                    probe = _wants_probe(ctx, doc, ln, got, learned, target, rows)
                except Exception as e:
                    ctx.log(f"nfo: the header of {h} for {target} was not weighed: {e}")
            if got is not None and not text and not probe:
                continue            # already read
            try:
                checker.queue(h, r.get("uri") or ln.uri, units_of(r.get("covers")), _expected_size(r),
                              first=target in firsts, text=text, probe=probe)
                asked[h] = _iso(now_of(ctx))
            except ValueError as e:
                ctx.log(f"nfo: the metadata check of {h} for {target} was not queued: {e}")
        seen[target] = sig
    ctx.store.put(META_SEEN_KEY, seen)
    if not looked and not checker.waiting():
        _read_backups(ctx, checker, [r for rows in by.values() for r in rows], asked)
    ctx.store.put(META_ASKED_KEY, asked)


def _read_backups(ctx, checker, rows, asked) -> None:
    """The file lists of the links that are nobody's first choice, once every first one is read: until then a link
    counts half (the hub, 12-23). Films first, META_SCAN_MAX at a time. asked is kept to what has no list yet."""
    now, unread = now_of(ctx), {}
    for r in sorted(rows, key=lambda r: bool(r.get("covers"))):
        h = (r.get("infohash") or "").lower()
        if h and r.get("status") in _LIVE and h not in unread and link_files(ctx.store, h) is None:
            unread[h] = r
    for h in [h for h in asked if h not in unread]:
        del asked[h]
    due = [h for h in unread if h not in asked or now - (_when(asked[h]) or _EPOCH) >= datetime.timedelta(days=META_AGAIN_DAYS)]
    for h in due[:META_SCAN_MAX]:
        asked[h] = _iso(now)
        try:
            checker.queue(h, unread[h].get("uri"), units_of(unread[h].get("covers")), _expected_size(unread[h]))
        except ValueError as e:
            ctx.log(f"nfo: the metadata check of {h} was not queued: {e}")


def _wants_probe(ctx, doc, ln, got, learned, target, rows):
    """Step 4 (the hub's A39) for a gating link read through step 3: False, True (one file stands for the
    release) or "all" (every episode file, for their summed runtime). One file when an attribute a header
    can give stays unknown after its name, its page and its text; what the page and the text said counts
    before W1's writer has it. Every file when a merged cut compares against its episode files (_merged_cut).
    A link of the target holding the probed files in exact bytes (the same encode) gives their header instead,
    so one probe serves both."""
    h = ln.infohash.lower()
    if detail.pending(ctx, target, h, ln.found.page):
        return False
    said = set((detail.tried(ctx.store, h) or {}).get("attrs") or [])
    text = got.get("text") if isinstance(got.get("text"), dict) else {}
    said |= set(text.get("attrs") or {})
    left = [a for a in link_unknowns(doc, ln, learned, gating=True, files=got.get("files")) if a in PROBE_ATTRS and a not in said]
    mode = "all" if _merged_cut(doc, ln, got) else bool(left)
    if not mode:
        return False
    files = [(n, s) for n, s in got.get("files") or [] if isinstance(s, int)]
    sizes = {s for _, s in files if s >= PROBE_SHARE_MIN}
    episodes = sorted(s for n, s in files if _episode_file(n))
    for r in rows:
        other = (r.get("infohash") or "").lower()
        theirs = link_files(ctx.store, other) if other and other != h else None
        probed = (theirs or {}).get("probe")
        if _shares(probed, mode, sizes, episodes):
            now = now_of(ctx)
            ctx.enqueue(nfoqueue.evidence(target, h, {"name": "", "at": _iso(now), "attrs": {
                a: {"value": v, "source": "stream-header"} for a, v in probed["attrs"].items()}}))
            ctx.store.put(META_FILES_PREFIX + h, dict(got, probe=dict(probed, via=other)))
            return False
    return mode


def _shares(probed, mode, sizes, episodes) -> bool:
    """Does another link's probe stand for this one: a file it read in exact bytes (PROBE_SHARE_MIN or more),
    or, for every file, the same episode files, each in exact bytes, all read?"""
    if not isinstance(probed, dict) or not probed.get("attrs"):
        return False
    read = [f.get("size") for f in probed.get("files") or [] if isinstance(f, dict) and "attrs" in f]
    if mode == "all":
        return ("runtime" in probed["attrs"] and sorted(read) == episodes
                and all(isinstance(s, int) and s >= PROBE_SHARE_MIN for s in read))
    return any(s in sizes for s in (read if "files" in probed else [probed.get("size")]))


def _merged_cut(doc, ln, got) -> bool:
    """A merged cut on the NAS against per-episode files compares whole against whole: the set's size over
    its episodes' own summed runtime (the hub, A39 and section 10.5). Every episode file is probed, Sonarr's
    runtimes or not (they may refuse a set, never clear it: the hub, 12-22), unless the set clears the floor
    on any runtime: its size at least BITRATE_FLOOR of the cut's at RUNTIME_SPREAD times the cut's runtime.
    The set holds the same episodes, but its own runtime may run to 1.5x their listed total, which the cut's
    rate is computed on; at 0.75x the cut's size it clears BITRATE_FLOOR 0.5 for any set runtime up to 1.5x
    that total (the hub's ruling). A cut is a movie version or a season whose episodes on the NAS are one
    file whose name names no episode (search._season_cut, as W1's season floor reads it); one of unknown size
    can't be compared."""
    from .match import BITRATE_FLOOR
    from .search import _covers, _season_cut
    if not ln.size:
        return False
    if sum(1 for n, _ in got.get("files") or [] if _episode_file(n)) < 2:
        return False
    if isinstance(doc, MovieDoc):
        cuts = [max((v.size or 0 for v in doc.versions), default=0)]
    else:
        cuts = []
        for x in getattr(doc, "seasons", []):
            cut = _season_cut(x)
            if _covers(ln, f"S{x.number:02d}") and cut is not None:
                cuts.append(cut.size or 0)
    return bool(cuts) and all(cuts) and ln.size < RUNTIME_SPREAD * BITRATE_FLOOR * sum(cuts)


SEEDBOX_ROOT = WORKER_ROOT.rsplit("/", 1)[0]     # qB's default save path, as the relay sees it


def _checker(ctx):
    if getattr(ctx, "torrents", None) is None or getattr(ctx, "qbit", None) is None:
        return None             # no qB on this NAS: no metadata checks (a fresh zero stays a zero)
    from .headjob import HeadJobs
    return MetadataChecker(ctx.torrents, ctx.qbit, ctx.store, ctx.clock,
                           read=lambda rel: ctx.relay.fetch(f"{SEEDBOX_ROOT}/{rel}", limit=TEXT_MAX),
                           head=HeadJobs(ctx))


def tick(ctx, checker=None) -> float:
    now = now_of(ctx)
    checker = checker if checker is not None else _checker(ctx)
    if checker is not None and checker.probing():
        # A probe's pieces are coming: only the check is looked at, every PROBE_POLL_S, so its torrent stops
        # soon after the first 4 MiB are in. While someone watches too: it asks only qB on the seedbox (and
        # sends one small job), and left alone the torrent would fetch the whole file. No other check starts then.
        _look(ctx, checker, now, new=not ctx.streaming())
        if checker.probing():
            return PROBE_POLL_S
    if ctx.streaming():
        return STREAM_WAIT_S
    last = _when(ctx.store.get(FULL_KEY, "") or "")
    from .levers import asked, to_look
    if checker is not None and checker.running() and last is not None and not asked(ctx, "check") and not to_look(ctx) \
            and now - last < datetime.timedelta(seconds=CHECK_FAST_S):
        if not _look(ctx, checker, now):
            return CHECK_FAST_S
        if checker.running():
            return CHECK_POLL_S
    ctx.store.put(FULL_KEY, _iso(now))
    jobs = ctx.store.get(JOBS_KEY, {}) or {}
    for jid, job in list(jobs.items()):
        if job.get("saved"):
            continue
        result = fetch_result(ctx, jid)
        if result is None:
            continue
        if save_tried(ctx, jid, job, lambda: _save_scrape(ctx, job, result, checker, now)):
            result_saved(ctx, now)
        ctx.store.put(JOBS_KEY, jobs)
    finish_saved(ctx, JOBS_KEY, jobs)
    if drop_stale_and_watch(ctx, JOBS_KEY, jobs, now):
        ctx.store.put(JOBS_KEY, jobs)
    detail.collect(ctx, now)
    if getattr(checker, "head", None) is not None:
        checker.head.tidy(now)
    _send_asked(ctx, checker, jobs, now)
    _first_record(ctx, checker)
    detail.submit(ctx, now)
    looked = _look(ctx, checker, now)
    # Checks running: back in 15 seconds, for them alone. Checks or detail pages waiting: in 5 minutes. Scrape
    # jobs keep their own hour (LAST_SUBMIT_KEY), whatever the pace.
    pace = CHECK_FAST_S if (checker is not None and checker.waiting()) or detail.waiting(ctx) else TICK_S
    if checker is not None and looked and checker.running():
        pace = CHECK_POLL_S
    if getattr(ctx, "sorter", None) is not None and checker is not None:
        from . import redo
        pace = min(pace, redo.tick(ctx, checker) or pace)
    if any(not job.get("saved") for job in jobs.values()):
        return min(pace, CHECK_FAST_S)      # one scrape job in flight: a worker that is away never piles them up
    last = _when(ctx.store.get(LAST_SUBMIT_KEY, "") or "")
    if last is not None and now - last < datetime.timedelta(seconds=TICK_S):
        return pace                 # within the hour of the last scrape job: nothing sent yet
    links = ctx.store.nfo_links()
    recent = _recent(ctx, links, now)
    due_rows = []
    for r in links:
        h = (r.get("infohash") or "").lower()
        if not h:
            continue
        st = _state_for_due(r)
        if h in recent and (_when(st["last_check"]) or _EPOCH) < (_when(recent[h]) or _EPOCH):
            st["last_check"] = recent[h]          # checked, though the index doesn't show it yet
        if due(st, now):
            due_rows.append(dict(r, infohash=h, trackers=trackers_of(r.get("uri"))))
    if _send_scrape(ctx, jobs, due_rows, now, "chk"):
        ctx.store.put(LAST_SUBMIT_KEY, _iso(now))
        return min(pace, CHECK_FAST_S)
    return pace


def _send_scrape(ctx, jobs, rows, now, prefix, looks=False) -> bool:
    """The first scrape job of these index rows, sent and on record. looks: links the owner pasted, of no title yet."""
    rows = [dict(r, infohash=r["infohash"].lower(), trackers=trackers_of(r.get("uri"))) for r in rows]
    built = scrape_jobs(rows, lambda: new_job_id(prefix))
    if not built:
        return False
    job = built[0]
    hashes = {it["infohash"] for it in job["items"]}
    put_job(ctx, job)
    jobs[job["id"]] = {"at": _iso(now), "links": [[r["target"], r["link_id"], r["infohash"], units_of(r.get("covers"))]
                                                  for r in rows if r["infohash"] in hashes and not looks]}
    if looks:
        jobs[job["id"]]["looks"] = sorted(hashes)
    ctx.store.put(JOBS_KEY, jobs)
    return True


def _send_asked(ctx, checker, jobs, now) -> None:
    """The links the owner wants checked now, each title a job of its own whatever the hourly pace; those whose files
    nobody has read go to the front of the file-list checks."""
    from . import levers
    for ask in levers.asked(ctx, "check"):
        rows = levers.to_check(ctx, ask["target"], ask["unit"])
        _send_scrape(ctx, jobs, rows, now, levers.NOW + "chk")
        for r in rows if checker is not None else ():
            if link_files(ctx.store, r["infohash"]) is None:
                try:
                    checker.queue(r["infohash"].lower(), r.get("uri") or "", units_of(r.get("covers")), _expected_size(r), first=True)
                except ValueError as e:
                    ctx.log(f"nfo: the metadata check of {r['infohash']} was not queued: {e}")
        levers.answered(ctx, "check", ask)
    looks = levers.to_look(ctx)
    if not looks:
        return
    rows = [{"target": "", "link_id": "", "infohash": h, "uri": look["uri"], "covers": ""} for h, look in looks.items()]
    _send_scrape(ctx, jobs, rows, now, levers.NOW + "chk", looks=True)
    for h, look in looks.items():
        if link_files(ctx.store, h) is None:
            if checker is None:
                levers.look_failed(ctx, h, "")
            else:
                checker.queue(h, look["uri"], "", None, first=True)
        levers.look_sent(ctx, h)


_EPOCH = datetime.datetime(1970, 1, 1, tzinfo=datetime.timezone.utc)


def _recent(ctx, links, now) -> dict:
    """RECENT_KEY less the hashes the index has caught up with (checked at or after) and old ones."""
    recent = ctx.store.get(RECENT_KEY, {}) or {}
    checked = {}
    for r in links:
        h, t = (r.get("infohash") or "").lower(), _when(r.get("checked") or "")
        if h and t is not None and (h not in checked or t > checked[h]):
            checked[h] = t
    keep = {}
    for h, at in recent.items():
        t = _when(at or "")
        if t is None or now - t > datetime.timedelta(days=RECENT_KEEP_DAYS):
            continue
        if h in checked and checked[h] >= t:
            continue
        keep[h] = at
    if keep != recent:
        ctx.store.put(RECENT_KEY, keep)
    return keep


def save_tried(ctx, job_id, job, save) -> bool:
    """Runs save(); True once the job is saved. A failure is logged and tried next tick; after SAVE_TRIES
    the result is set aside (marked saved, so its file is deleted) instead of wedging the runner."""
    try:
        save()
    except Exception as e:
        job["tries"] = int(job.get("tries") or 0) + 1
        if job["tries"] < SAVE_TRIES:
            ctx.log(f"nfo: saving the worker result {job_id} failed ({e}); trying again next tick")
            return False
        ctx.log(f"nfo: saving the worker result {job_id} failed {job['tries']} times ({e}); set aside")
    job["saved"] = True
    return True


def _state_for_due(r):
    gone = None
    if r.get("status") == "dead-a-month":
        gone = {"reason": "dead-a-month", "since": r.get("since") or "", "recheck_until": r.get("recheck_until") or ""}
    return {"abandoned": gone, "last_check": r.get("checked") or ""}
