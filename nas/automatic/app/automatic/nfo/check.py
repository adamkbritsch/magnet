"""W4: link checks. Part 1, reading a scrape: what a tracker answer says about a link.

A tracker that gave no answer says nothing: it is never read as zero seeders. A link counts as
dead only when every tracker that did answer says zero.
"""
from .constants import ALIVE_MIN_SEEDERS, CHECKS_KEPT
from .types import Check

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
