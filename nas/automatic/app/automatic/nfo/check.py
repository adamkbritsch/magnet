"""W4: link checks. Part 1, reading a scrape: what a tracker answer says about a link.

A tracker that gave no answer says nothing: it is never read as zero seeders. A link counts as
dead only when every tracker that did answer says zero.
"""
import calendar
import datetime
import os
import re
import time

from .constants import (ALIVE_MIN_SEEDERS, CHECK_CATEGORY, CHECK_EVERY_DAYS, CHECKS_KEPT, DEAD_CHECKS,
                        METADATA_TIMEOUT_S, RECHECK_MONTHS, REVIVE_CHECKS, REVIVE_SEEDERS, VIDEO_EXTS)
from .types import Check

RECHECK_EVERY_DAYS = 30     # an abandoned "dead-a-month" link is looked at once a month ...
SCRAPE_JOB_MAX = 2000       # infohashes per I4 scrape job
SIZE_TOLERANCE = 0.15       # a movie's largest video file vs the NAS copy
AT_ONCE = 3                 # metadata checks running at once
QB_BUSY = 10                # no new metadata check while qB has this many torrents downloading (its limit is 12)
METACHECK_KEY = "nfo.check.metacheck"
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


def metadata_verdict(files, nas_size, covers) -> str:
    """The metadata check's verdict: "dead" when no metadata came back in time; "ok" or "wrong" by the
    torrent's files.
    - A pack holds every covered unit: each covered episode and date, and at least one episode of each
      covered season. A covers term this check can't read is never passed as covered.
    - A movie (empty covers): its largest video file is within SIZE_TOLERANCE of the NAS copy; with no NAS
      size to compare, any video file will do."""
    if files is None:
        return "dead"
    videos = [(str(n), s) for n, s in files if _is_video(str(n))]
    if not videos:
        return "wrong"
    want = _covered_units(covers or "")
    if want is None:
        return "wrong"
    if any(want.values()):
        have = set().union(*(_episodes(n) for n, _ in videos))
        dates = set().union(*(_dates(n) for n, _ in videos))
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

    def __init__(self, torrents, qbit, store, clock=time.time):
        self.torrents, self.qbit, self.store, self.clock = torrents, qbit, store, clock

    def _load(self):
        st = self.store.get(METACHECK_KEY) or {}
        return {"queue": list(st.get("queue") or []), "active": dict(st.get("active") or {})}

    def queue(self, infohash: str, magnet: str, covers, nas_size):
        h = str(infohash or "").lower()
        if not re.fullmatch(r"[0-9a-f]{40}", h):
            raise ValueError("an infohash is 40 hex digits")
        st = self._load()
        if h in st["active"] or any(q["infohash"] == h for q in st["queue"]):
            return
        st["queue"].append({"infohash": h, "magnet": magnet or "magnet:?xt=urn:btih:" + h,
                            "covers": covers if isinstance(covers, str) else list(covers or []),
                            "nas_size": nas_size})
        self.store.put(METACHECK_KEY, st)

    def _row(self, h):
        rows = self.qbit.get_json("/api/v2/torrents/info", {"hashes": h}) or []
        return rows[0] if rows else None

    def _busy(self):
        rows = self.qbit.get_json("/api/v2/torrents/info", {"filter": "downloading"}) or []
        return sum(1 for r in rows if r.get("state") in _LOADING)

    def _start(self, st, now):
        room = AT_ONCE - len(st["active"])
        free = None                      # download slots, counted once a tick, only if something is added
        while room > 0 and st["queue"]:
            item = st["queue"][0]
            h = item["infohash"]
            row = self._row(h)
            if row is not None:
                # Read in place. One in magnet-check is this checker's own (W1 reserves the category for
                # it): a check whose state was lost in a restart, so it is removed like any other.
                st["active"][h] = dict(item, started=now, added=row.get("category") == CHECK_CATEGORY)
            else:
                if free is None:
                    free = QB_BUSY - self._busy()
                if free <= 0:
                    return
                self.torrents.add([item["magnet"]], category=CHECK_CATEGORY, metadata_only=True)
                st["active"][h] = dict(item, started=now, added=True)
                free -= 1
            st["queue"].pop(0)
            room -= 1

    def _finish(self, h, job, row, verdict):
        out = {"infohash": h, "verdict": verdict}
        if not job.get("added") or row is None:
            return out                   # not ours, or already gone from qB: nothing to remove
        if row.get("category") != CHECK_CATEGORY:
            out["left"] = True           # someone moved it out of magnet-check: theirs now, left alone
            return out
        empty = row.get("downloaded") == 0
        self.qbit.post("/api/v2/torrents/delete", {"hashes": h, "deleteFiles": "true" if empty else "false"})
        if not empty:
            out["left"] = True           # bytes were written: the torrent goes, its files stay
        return out

    def tick(self) -> list[dict]:
        """Starts queued checks and collects finished ones: [{"infohash", "verdict"[, "left": True]}]."""
        st = self._load()
        now = self.clock()
        self._start(st, now)
        self.store.put(METACHECK_KEY, st)     # saved before anything else can fail, so no add is forgotten
        done = []
        for h, job in list(st["active"].items()):
            row = self._row(h)
            files = self.qbit.get_json("/api/v2/torrents/files", {"hash": h}) if row is not None else None
            if files:
                verdict = metadata_verdict([(f.get("name", ""), f.get("size") or 0) for f in files],
                                           job.get("nas_size"), job.get("covers") or [])
            elif now - job["started"] >= METADATA_TIMEOUT_S:
                verdict = "dead"
            else:
                continue
            done.append(self._finish(h, job, row, verdict))
            del st["active"][h]
        self.store.put(METACHECK_KEY, st)
        return done
