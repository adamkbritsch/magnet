"""W4: how likely a link is to still download, and the re-download score built from those odds (I2).

The score is the chance, out of 100, that every unit (a movie version, or every episode of a show) is
covered by at least one link that still works. Links that tend to fail together share a dep_key.
"""
import itertools
import math
import random

from .check import is_alive
from .types import Check, ScoredLink

ODDS_SCALE = 8              # seeders at which a link's base odds reach 1 - 1/e
TREND_FACTOR = 0.7          # the newest seeders are below half of the oldest of the last 8 checks
ONE_TRACKER_FACTOR = 0.85   # only one tracker answers
PAGE_GONE_FACTOR = 0.9      # the result's page is gone
ZERO_ODDS = 0.05            # no live seeders
MAX_ODDS = 0.99
SHARED_FATE_P = 0.5         # chance a dep_key group fails together
EXACT_MAX_LINKS = 12        # up to here the score is exact; past it, Monte Carlo
MC_DRAWS = 20000
TREND_WINDOW = 8            # the newest checks the trend looks at


def link_odds(checks: list[Check], trackers_answering: int, page_alive: bool | None) -> float:
    """checks newest first. Only answered checks count: a week nobody answered says nothing."""
    answered = [c for c in checks if c.trackers >= 1]
    n = answered[0].seeders if answered and is_alive(answered[0]) else 0
    if n == 0:
        return ZERO_ODDS
    odds = 1 - math.exp(-n / ODDS_SCALE)
    window = answered[:TREND_WINDOW]
    if len(window) >= 3 and window[0].seeders < window[-1].seeders / 2:
        odds *= TREND_FACTOR
    if trackers_answering == 1:
        odds *= ONE_TRACKER_FACTOR
    if page_alive is False:
        odds *= PAGE_GONE_FACTOR
    return min(odds, MAX_ODDS)


def dep_key(group: str | None, size: int | None, infohash: str) -> str:
    if group:
        return "g:" + group.lower()
    if size:
        return "s:" + str(size)
    return "h:" + infohash


def _groups(links):
    """[(dep_key, [link, ...])], in a fixed order so a seed always gives the same draws."""
    by = {}
    for link in sorted(links, key=lambda l: (l.dep_key, l.id)):
        by.setdefault(link.dep_key, []).append(link)
    return sorted(by.items())


def _covered(units, alive):
    have = set().union(*(l.covers for l in alive)) if alive else set()
    return all(u in have for u in units)


def _by_link(group):
    """A group's links, each as the list of its parts (ScoredLink.of): nearly always itself alone."""
    by = {}
    for link in group:
        by.setdefault(link.of or link.id, []).append(link)
    return list(by.values())


def _p_together(links, alive_ids):
    """P(exactly these are alive) when one draw u decides them all: each is alive iff u < its odds."""
    inside = [l.odds for l in links if l.id in alive_ids]
    outside = [l.odds for l in links if l.id not in alive_ids]
    return max(0.0, (min(inside) if inside else 1.0) - (max(outside) if outside else 0.0))


def _p_group(group, alive_ids):
    """P(exactly these links of one group are alive): half coupled (one draw for all of them), half independent
    (one for each link)."""
    apart = math.prod(_p_together(parts, alive_ids) for parts in _by_link(group))
    return SHARED_FATE_P * _p_together(group, alive_ids) + (1 - SHARED_FATE_P) * apart


def _exact(units, links) -> float:
    groups = _groups(links)
    total = 0.0
    for picks in itertools.product(*[[c for r in range(len(g) + 1) for c in itertools.combinations(g, r)]
                                     for _, g in groups]):
        alive = [l for pick in picks for l in pick]
        if not _covered(units, alive):
            continue
        ids = {l.id for l in alive}
        total += math.prod(_p_group(g, ids) for _, g in groups)
    return total


def _monte_carlo(units, links, seed) -> float:
    rng = random.Random(seed)
    groups = [(g, _by_link(g)) for _, g in _groups(links)]
    hits = 0
    for _ in range(MC_DRAWS):
        alive = []
        for g, apart in groups:
            if rng.random() < SHARED_FATE_P:
                u = rng.random()
                alive.extend(l for l in g if u < l.odds)
            else:
                alive.extend(l for parts in apart for u in (rng.random(),) for l in parts if u < l.odds)
        hits += _covered(units, alive)
    return hits / MC_DRAWS


def redownload(units: list[str], links: list[ScoredLink], seed: str) -> int:
    """P(every unit is covered by a live link) x 100, rounded. 0 for no units or an uncovered unit."""
    if not units:
        return 0
    links = [l for l in links if l.covers & set(units)]
    if not _covered(units, links):
        return 0
    p = _exact(units, links) if len(links) <= EXACT_MAX_LINKS else _monte_carlo(units, links, seed)
    return round(p * 100)


def _scored(links, covers_of):
    out = []
    for d in links:
        covers = covers_of.get(d["id"], frozenset())
        if covers:
            out.append(ScoredLink(d["id"], frozenset(covers),
                                  link_odds(d.get("checks") or [], d.get("trackers_answering") or 0, d.get("page_alive")),
                                  dep_key(d.get("group"), d.get("size"), d.get("infohash") or d["id"])))
    return out


def _covers_of(entries):
    by = {}
    for e in entries:
        for link_id in e.get("covered_by") or []:
            by.setdefault(link_id, set()).add(e["key"])
    return by


def score_movie(versions: list[dict], links: list[dict], seed: str) -> dict:
    """{version key: score, ..., "summary": the lowest}. A movie with no versions scores 0."""
    scored = _scored(links, _covers_of(versions))
    out = {v["key"]: redownload([v["key"]], scored, seed) for v in versions}
    out["summary"] = min(out.values()) if out else 0
    return out


def score_show(units: list[dict], links: list[dict], seed: str) -> dict:
    """{"show": every episode covered, "seasons": {n: that season's episodes covered}}."""
    scored = _scored(links, _covers_of(units))
    seasons = {}
    for u in units:
        seasons.setdefault(u["season"], []).append(u["key"])
    return {"show": redownload([u["key"] for u in units], scored, seed),
            "seasons": {n: redownload(keys, scored, f"{seed}:S{n}") for n, keys in sorted(seasons.items())}}
