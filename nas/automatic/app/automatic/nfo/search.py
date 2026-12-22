"""W4: finding new links. Queries for the seedbox worker's I4 search jobs, candidates from its rows,
which ones to add (pick), and which targets to search next (backfill).

A candidate is only ever as good as the NAS file or better (W1's match), and never one abandoned before.
"""
import base64
import binascii
import datetime
import re
import threading
import unicodedata
import urllib.parse
from dataclasses import dataclass

from .constants import ALIVE_MIN_SEEDERS, LOW_SCORE, MAX_LINKS, VIDEO_EXTS
from .match import match, rank
from .release import parse_release
from .types import Candidate

SITES = ("apibay", "torrents-csv", "limetorrents", "knaben", "eztv")
SEARCH_JOB_MAX = 25             # distinct queries per I4 search job
SEARCH_RETRY_DAYS = 30          # a target with no match is searched again after this
LOW_SCORE_RESEARCH_DAYS = 7     # a target scoring below LOW_SCORE is searched again weekly
DEFAULT_TRACKERS = (            # the seedbox worker's own list (a test keeps them the same)
    "udp://tracker.opentrackr.org:1337/announce",
    "udp://open.stealth.si:80/announce",
    "udp://tracker.torrent.eu.org:451/announce",
    "udp://exodus.desync.com:6969/announce",
    "udp://open.demonii.com:1337/announce",
)
KIND_ORDER = {"movie": 0, "season": 1, "episode": 2}
_PUNCT = re.compile(r"[:'\"!?,.()\[\]{}]")
_HEX = re.compile(r"[0-9a-f]{40}")
_B32 = re.compile(r"[A-Z2-7]{32}")


def _norm(title):
    t = unicodedata.normalize("NFKD", (title or "").replace("&", " and "))
    t = "".join(c for c in t if not unicodedata.combining(c))
    return " ".join(_PUNCT.sub(" ", t).split())


def query_for(target: dict) -> str:
    """Movie "Title Year Resolution" (resolution left out when unknown); season "Title S01"; episode
    "Title S01E05" (the first of a multi-episode file); daily "Title YYYY MM DD"."""
    title = _norm(target.get("title"))
    kind = target.get("kind")
    if kind == "movie":
        parts = [title, str(target["year"]) if target.get("year") else "", target.get("resolution") or ""]
        return " ".join(p for p in parts if p)
    if target.get("air_date"):
        return f"{title} {target['air_date'].replace('-', ' ')}"
    season = int(target.get("season") or 0)
    if kind == "season" or not target.get("episodes"):
        return f"{title} S{season:02d}"
    return f"{title} S{season:02d}E{int(target['episodes'][0]):02d}"


def search_jobs(targets: list[dict], make_id) -> list[dict]:
    """I4 search jobs of at most SEARCH_JOB_MAX distinct queries, each asked of every site. An item
    carries the target's IMDb id when known (EZTV answers only those)."""
    items, seen = [], {}
    for t in targets:
        q = query_for(t)
        if not q:
            continue
        if q in seen:
            if t.get("imdb") and "imdb" not in seen[q]:
                seen[q]["imdb"] = t["imdb"]
            continue
        it = {"query": q, "sites": list(SITES)}
        if t.get("imdb"):
            it["imdb"] = t["imdb"]
        seen[q] = it
        items.append(it)
    return [{"id": make_id(), "kind": "search", "items": items[i:i + SEARCH_JOB_MAX]}
            for i in range(0, len(items), SEARCH_JOB_MAX)]


def _hex_hash(raw):
    h = str(raw or "").strip()
    if _HEX.fullmatch(h.lower()):
        return h.lower()
    if _B32.fullmatch(h.upper()):
        try:
            return base64.b32decode(h.upper()).hex()
        except (binascii.Error, ValueError):
            return None
    return None


def _magnet(h, name):
    tr = "".join("&tr=" + urllib.parse.quote(t, safe="") for t in DEFAULT_TRACKERS)
    return f"magnet:?xt=urn:btih:{h}&dn={urllib.parse.quote(name, safe='')}{tr}"


def _int(v):
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


def candidates(items: list[dict]) -> list[Candidate]:
    """One query's worker rows (every site) -> Candidates, merged by infohash: the most seeders, the first
    page, the longest name (sites cut long names), and the size with the smallest tolerance (exact first)."""
    merged, order = {}, []
    for it in items or []:
        if not isinstance(it, dict) or it.get("error"):
            continue
        for r in it.get("results") or []:
            h = _hex_hash(r.get("infohash")) if isinstance(r, dict) else None
            if h is None:
                continue
            m = merged.get(h)
            if m is None:
                m = merged[h] = {"name": "", "magnet": "", "seeders": 0, "leechers": 0, "size": None,
                                 "tol": None, "page": None, "site": it.get("site") or ""}
                order.append(h)
            name = str(r.get("name") or "")
            if len(name) > len(m["name"]):
                m["name"] = name
            if not m["magnet"] and str(r.get("magnet") or "").startswith("magnet:"):
                m["magnet"] = r["magnet"]
            seeders = _int(r.get("seeders"))
            if seeders is not None and seeders > m["seeders"]:
                m["seeders"], m["leechers"] = seeders, max(_int(r.get("leechers")) or 0, 0)
            size, tol = _int(r.get("size")), max(_int(r.get("size_tol")) or 0, 0)
            if size and size > 0 and (m["tol"] is None or tol < m["tol"]):
                m["size"], m["tol"] = size, tol
            if not m["page"] and r.get("page"):
                m["page"] = r["page"]
    return [Candidate(m["name"], h, m["magnet"] or _magnet(h, m["name"]), m["seeders"], m["leechers"],
                      m["size"], m["page"], m["site"], m["tol"] or 0)
            for h, m in ((h, merged[h]) for h in order) if m["name"]]


def searched(items) -> bool:
    """False when no site really answered: nothing is recorded and next_search is not pushed."""
    return any(isinstance(it, dict) and it.get("error") == "" for it in items or [])


@dataclass(frozen=True)
class Pick:
    adds: tuple       # ((Candidate, match kind), ...)
    displaced: tuple  # existing link ids


def _group(c):
    g = parse_release(c.name).group
    return g.lower() if g else None


def pick(nas, nas_size, existing: list[dict], cands: list[Candidate], excluded: set) -> Pick:
    """Which candidates join a version's links, and which existing link one of them displaces."""
    held = {str(e.get("infohash") or "").lower() for e in existing}
    kinds = {}
    for c in cands:
        if c.infohash in held or c.infohash in excluded or c.seeders < ALIVE_MIN_SEEDERS:
            continue
        kind = match(nas, parse_release(c.name), nas_size, c.size)
        if kind is not None:
            kinds[c.infohash] = kind
    if "exact" in kinds.values() or any(e.get("match") == "exact" for e in existing):
        kinds = {h: k for h, k in kinds.items() if k != "better"}
    ranked = [c for c in rank(nas, nas_size, [c for c in cands if c.infohash in kinds]) if c.infohash in kinds]
    free = MAX_LINKS - len(existing)
    adds = []
    if free > 0:
        groups = {_group(e["candidate"]) for e in existing if e.get("candidate")} - {None}
        for c in ranked:                                   # first: groups not held yet
            g = _group(c)
            if len(adds) < free and g is not None and g not in groups:
                adds.append(c)
                groups.add(g)
        for c in ranked:                                   # then: by rank
            if len(adds) < free and c not in adds:
                adds.append(c)
        return Pick(tuple((c, kinds[c.infohash]) for c in adds), ())
    if not ranked or not existing:
        return Pick((), ())
    top = ranked[0]
    dead = [e for e in existing if not e.get("alive")]
    if dead:
        weakest = _last_by_rank(nas, nas_size, dead)
        return Pick(((top, kinds[top.infohash]),), (weakest["id"],))
    weakest = _last_by_rank(nas, nas_size, existing)
    first = rank(nas, nas_size, [top, weakest["candidate"]])
    if first and first[0].infohash == top.infohash:
        return Pick(((top, kinds[top.infohash]),), (weakest["id"],))
    return Pick((), ())


def _last_by_rank(nas, nas_size, links):
    """The weakest of these links: last by rank; one that no longer matches at all is weaker still."""
    order = {c.infohash: i for i, c in enumerate(rank(nas, nas_size, [e["candidate"] for e in links if e.get("candidate")]))}
    return max(links, key=lambda e: order.get(getattr(e.get("candidate"), "infohash", None), len(order)))


def next_search(matched: bool, now: datetime.datetime) -> str:
    return "" if matched else (now + datetime.timedelta(days=SEARCH_RETRY_DAYS)).isoformat(timespec="seconds")


def _when(iso):
    try:
        t = datetime.datetime.fromisoformat(iso)
    except (TypeError, ValueError):
        return None
    return t if t.tzinfo else t.replace(tzinfo=datetime.timezone.utc)


def _due(it, now):
    s = it.get("search") or {}
    last, nxt = _when(s.get("last") or ""), _when(s.get("next") or "")
    if nxt is not None and nxt > now:
        return False                                       # a no-match waits out its SEARCH_RETRY_DAYS
    if last is None or nxt is not None:
        return True                                        # never searched, or its retry is due
    score = it.get("score")
    return score is not None and score < LOW_SCORE and now - last >= datetime.timedelta(days=LOW_SCORE_RESEARCH_DAYS)


def backfill_targets(items: list[dict], now: datetime.datetime, limit: int) -> list[dict]:
    """The next targets to search: movie versions, then seasons, then uncovered episodes; never-searched
    first, then the lowest score. An item is {"id", "kind", "title", "year", "release", "made_from",
    "search", "score", "alive_links", "season", "episodes", "air_date", "imdb", "covered"}."""
    picked = []
    for it in items:
        kind = it.get("kind")
        if kind not in KIND_ORDER or (kind == "episode" and it.get("covered")):
            continue
        made = it.get("made_from")
        if made is not None and not (made.get("release") or ""):
            continue                                       # made from an unknown source: nothing to search for
        score = it.get("score")
        if it.get("alive_links", 0) >= MAX_LINKS and score is not None and score >= LOW_SCORE:
            continue
        if not _due(it, now):
            continue
        release = (made or {}).get("release") or it.get("release") or ""
        r = parse_release(release) if release else None
        picked.append({"id": it.get("id"), "kind": kind, "title": it.get("title") or (r.title if r else ""),
                       "year": it.get("year") or (r.year if r else None),
                       "resolution": r.resolution if r else None, "season": it.get("season"),
                       "episodes": tuple(it.get("episodes") or ()), "air_date": it.get("air_date"),
                       "imdb": it.get("imdb"), "release": release,
                       "_order": (KIND_ORDER[kind], it.get("search") is not None and bool((it["search"] or {}).get("last")),
                                  score if score is not None else -1)})
    picked.sort(key=lambda t: t["_order"])
    for t in picked:
        del t["_order"]
    return picked[:max(limit, 0)]


def _plain_name(name):
    n = str(name or "").strip()
    for ext in VIDEO_EXTS:
        if n.lower().endswith(ext):
            return n[:-len(ext)].casefold()
    return n.casefold()


def attach_known(row: dict, versions: list[dict]) -> list[tuple[str, str]]:
    """Which versions a known link (an I3 /v1/nfo/known row) attaches to: [(version id, match kind)].
    Each version is {"id", "release": Release, "release_name", "size", "infohashes": set}. The row's
    nas_path is never used: sorter paths predate the folder move and the renames."""
    h = str(row.get("infohash") or "").lower()
    if any(h in (v.get("infohashes") or ()) for v in versions):
        return []
    name = _plain_name(row.get("name"))
    same = [(v["id"], "exact") for v in versions if name and _plain_name(v.get("release_name")) == name]
    if same:
        return same
    r = parse_release(row.get("name") or "")
    out = []
    for v in versions:
        kind = match(v["release"], r, v.get("size"), None)
        if kind is not None:
            out.append((v["id"], kind))
    return out


# The live queue behind /v1/nfo/live/* (W5 searches these sites from the Mac's browser; I3).
# An item is {"site", "query", "target", "units": [[nfo path, unit]], "added", "lease": n, "until"}. The id W5
# sees is "<key>.<lease>": a result for the current lease is taken even after it ran out (the page may have
# cost a bot check); a result for an older lease, or for an item already taken, is an unknown id.
LIVE_SITES = ("1337x",)
LIVE_LEASE_S = 1800
LIVE_MAX_LEASES = 3   # leased this often with no result (W5 skips a page it can't load): dropped; its no-match stands
LIVE_LIMIT_MAX = 100
LIVE_KEY = "nfo.search.live"
LIVE_SEQ_KEY = "nfo.search.live_seq"
LIVE_RESULTS_KEY = "nfo.search.live_results"
LIVE_OUTCOMES = ("results", "no-results")
_LIVE_LOCK = threading.Lock()       # the HTTP thread (live_next, live_result) and the search thread share these keys


def _now(now):
    return now or datetime.datetime.now(datetime.timezone.utc)


def _live_items(store) -> dict:
    v = store.get(LIVE_KEY, {})
    return v if isinstance(v, dict) else {}


def add_live(store, query: str, target: str, units: list, now=None) -> None:
    """One live item per LIVE_SITES site for a query no box search matched; the same query joins its units."""
    at = _now(now).isoformat(timespec="seconds")
    with _LIVE_LOCK:
        items = _live_items(store)
        seq = int(store.get(LIVE_SEQ_KEY, 0) or 0)
        for site in LIVE_SITES:
            held = next((v for v in items.values() if v.get("site") == site and v.get("query") == query), None)
            if held is not None:
                held["units"] += [list(u) for u in units if list(u) not in held["units"]]
                continue
            seq += 1
            items[f"L{seq}"] = {"site": site, "query": query, "target": target, "units": [list(u) for u in units],
                                "added": at, "lease": 0, "until": ""}
        store.put(LIVE_SEQ_KEY, seq)
        store.put(LIVE_KEY, items)


def _free(item, now):
    until = _when(item.get("until") or "")
    return until is None or until <= now


def live_next(store, site: str, limit: int, now=None) -> dict:
    """The oldest free items for a site, each leased for LIVE_LEASE_S (P5: with the count still free)."""
    now = _now(now)
    limit = min(max(int(limit or 0), 1), LIVE_LIMIT_MAX)
    with _LIVE_LOCK:
        items = _live_items(store)
        spent = [k for k, v in items.items() if v.get("site") == site and _free(v, now)
                 and int(v.get("lease") or 0) >= LIVE_MAX_LEASES]
        for k in spent:
            del items[k]
        free = sorted(((k, v) for k, v in items.items() if v.get("site") == site and _free(v, now)),
                      key=lambda kv: (kv[1].get("added") or "", kv[0]))
        out = []
        for key, item in free[:limit]:
            item["lease"] = int(item.get("lease") or 0) + 1
            item["until"] = (now + datetime.timedelta(seconds=LIVE_LEASE_S)).isoformat(timespec="seconds")
            row = {"id": f"{key}.{item['lease']}", "query": item["query"], "target": item["target"],
                   "min_seeders": ALIVE_MIN_SEEDERS}
            if item.get("page"):
                row["page"] = item["page"]
            out.append(row)
        if out or spent:
            store.put(LIVE_KEY, items)
        return {"items": out, "remaining": max(len(free) - len(out), 0)}


def live_result(store, body, now=None) -> dict:
    """Keep a W5 result for the next search tick and drop its item from the queue."""
    if not isinstance(body, dict) or not isinstance(body.get("id"), str) \
            or body.get("outcome") not in LIVE_OUTCOMES or not isinstance(body.get("results", []), list):
        return {"error": "bad result"}
    key, _, lease = body["id"].rpartition(".")
    with _LIVE_LOCK:
        items = _live_items(store)
        item = items.get(key)
        if item is None or not lease.isdigit() or int(lease) != int(item.get("lease") or 0) or int(lease) == 0:
            return {"error": "unknown id"}
        results = [r for r in body.get("results") or [] if isinstance(r, dict)]
        kept = store.get(LIVE_RESULTS_KEY, [])
        kept = kept if isinstance(kept, list) else []
        kept.append({"at": _now(now).isoformat(timespec="seconds"), "site": item["site"], "query": item["query"],
                     "target": item["target"], "units": item["units"], "outcome": body["outcome"], "results": results})
        store.put(LIVE_RESULTS_KEY, kept)
        del items[key]
        store.put(LIVE_KEY, items)
        return {"queued": 1}


def take_live_results(store) -> list[dict]:
    """The stored live results, oldest first, for search.tick to handle; they leave the store."""
    with _LIVE_LOCK:
        kept = store.get(LIVE_RESULTS_KEY, [])
        store.put(LIVE_RESULTS_KEY, [])
        return kept if isinstance(kept, list) else []
