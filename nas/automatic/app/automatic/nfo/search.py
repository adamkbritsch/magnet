"""W4: finding new links. Queries for the seedbox worker's I4 search jobs, candidates from its rows,
which ones to add (pick), and which targets to search next (backfill).

A candidate is only ever as good as the NAS file or better (W1's match), and never one abandoned before.
"""
import base64
import binascii
import datetime
import json
import re
import threading
import unicodedata
import urllib.parse
from collections import Counter
from dataclasses import asdict, dataclass, replace
from types import SimpleNamespace

from .constants import ALIVE_MIN_SEEDERS, LOW_SCORE, MAX_LINKS, SAFE_SCORE
from .doc import Quality
from .magnets import PUBLIC_TRACKERS, public_magnet
from .match import (HEALTHY_SEEDERS, KIND_ORDER as MATCH_ORDER, RULES, SeasonFloor, _is_tv, alive, match, match_detail,
                    our_file, rank, show_title, version_words)
from .names import country_off, only_extras, other_name, own_release, seasons_said, short_titles, title_key
from .release import is_visionary_master, parse_release
from .types import Candidate
from .units import covers as unit_held, episode_key, is_chosen
from .writer import _fill_unknown, _link_units

SITES = ("apibay", "torrents-csv", "limetorrents", "knaben", "eztv")
SEARCH_JOB_MAX = 25             # distinct queries per I4 search job
SEARCH_RETRY_DAYS = 30          # a target with no match is searched again after this
LOW_SCORE_RESEARCH_DAYS = 7     # a target scoring below LOW_SCORE is searched again weekly
DEFAULT_TRACKERS = PUBLIC_TRACKERS
KIND_ORDER = {"movie": 0, "show": 1, "season": 2, "episode": 3}
WHOLE = "all"                   # the unit of a search for a whole show, before those for its seasons
WHOLE_KINDS = ("multi-season", "complete-series")       # links with places of their own, beside each season's
PACK_KINDS = WHOLE_KINDS + ("season-pack",)
_PUNCT = re.compile(r"[:'\"!?,.()\[\]{}]")
_HEX = re.compile(r"[0-9a-f]{40}")
_B32 = re.compile(r"[A-Z2-7]{32}")


def _norm(title):
    t = unicodedata.normalize("NFKD", (title or "").replace("&", " and "))
    t = re.sub("['\u2018\u2019\u02bc]", "", t)          # Ocean's -> Oceans, as release names spell it
    t = "".join(c for c in t if not unicodedata.combining(c))
    return " ".join(_PUNCT.sub(" ", t).split())


def query_for(target: dict) -> str:
    """Movie "Title Year Resolution" (resolution left out when unknown); a whole show "Title " and the words by_name
    gives it; season "Title S01"; episode "Title S01E05" (the first of a multi-episode file); daily "Title YYYY MM DD"."""
    title = _norm(target.get("title"))
    kind = target.get("kind")
    if kind == "movie":
        parts = [title, str(target["year"]) if target.get("year") else "", target.get("resolution") or ""]
        return " ".join(p for p in parts if p)
    title = " ".join([title, *version_words(target.get("version"))])
    if kind == "show":
        return f"{title} {target['words']}"
    if target.get("air_date"):
        return f"{title} {target['air_date'].replace('-', ' ')}"
    season = int(target.get("season") or 0)
    if kind == "season" or not target.get("episodes"):
        return f"{title} S{season:02d}"
    return f"{title} S{season:02d}E{int(target['episodes'][0]):02d}"


def by_name(targets: list[dict], limit: int = SEARCH_JOB_MAX) -> list[dict]:
    """The targets, one per name to ask for: a show whose folder has a name of its own ("also") is asked by both.
    A whole show is asked for in two ways, the ones that found the most of six on 2026-12-23 (packs named "S01-S07"
    answer a season's search too). A target whose queries don't all fit in `limit` waits for the next job, so its
    names' answers come together."""
    out, asked = [], set()
    for t in targets:
        ways = [dict(t, words=w) for w in ("complete", f"season 1-{t['last_season']}")] if t.get("kind") == "show" else [t]
        names = ways + ([dict(w, title=t["also"]) for w in ways] if t.get("also") else [])
        new = asked | {query_for(x) for x in names}
        if len(new) <= limit:
            out, asked = out + names, new
    return out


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


def _btih(magnet):
    m = re.search(r"xt=urn:btih:([0-9A-Za-z]{32,40})", str(magnet or ""))
    return m.group(1) if m else None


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
            h = (_hex_hash(r.get("infohash")) or _hex_hash(_btih(r.get("magnet")))) if isinstance(r, dict) else None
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
    return [Candidate(m["name"], h, public_magnet(h, m["name"], m["magnet"]), m["seeders"], m["leechers"],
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


def _groups(existing) -> set:
    return {_group(e["candidate"]) for e in existing if e.get("candidate")} - {None}


def _fill(adds, ranked, free, groups) -> None:
    """Candidates into the places left: first one of each group not held yet, then by rank."""
    for c in ranked:
        g = _group(c)
        if len(adds) < free and g is not None and g not in groups:
            adds.append(c)
            groups.add(g)
    for c in ranked:
        if len(adds) < free and c not in adds:
            adds.append(c)


def pick(nas, nas_size, existing: list[dict], cands: list[Candidate], excluded: set, stand_in=False,
         season=None) -> Pick:
    """Which candidates join a version's links, and which existing link one of them displaces. stand_in: a
    master with an unknown source (the owner's ruling), matched and ranked by W1's stand-in rule. season: a
    season unit's SeasonFloor (match_detail's per-minute floor)."""
    held = {str(e.get("infohash") or "").lower() for e in existing}
    kinds = {}
    for c in cands:
        if c.infohash in held or c.infohash in excluded or not alive(c):
            continue
        kind = match(nas, parse_release(c.name), nas_size, c.size, stand_in, cand_name=c.name, season=season)
        if kind is not None:
            kinds[c.infohash] = kind
    ranked = [c for c in rank(nas, nas_size, [c for c in cands if c.infohash in kinds], stand_in, season=season)
              if c.infohash in kinds]
    ours, better = ([c for c in ranked if (kinds[c.infohash] == "better") is b] for b in (False, True))
    free = MAX_LINKS - len(existing)
    adds = []
    if free > 0:
        groups = _groups(existing)
        for some in (ours, better):                        # better ones fill the places left (the hub, 12-22)
            _fill(adds, some, free, groups)
        return Pick(tuple((c, kinds[c.infohash]) for c in adds), ())
    if not ranked or not existing:
        return Pick((), ())
    top = (ours or better)[0]
    checked = [e for e in existing if not e.get("unchecked")     # found minutes ago, never checked: never displaced,
               and not e.get("chosen")]                          # nor the owner's own choice
    if not checked:
        return Pick((), ())
    dead = [e for e in checked if not e.get("alive")]
    if dead:
        weakest = _last_by_rank(nas, nas_size, dead, stand_in, season)
        return Pick(((top, kinds[top.infohash]),), (weakest["id"],))
    if not ours:                                           # a better one never takes a living exact one's place
        checked = [e for e in checked if e.get("match") == "better"]
        if not checked:
            return Pick((), ())
    weakest = _last_by_rank(nas, nas_size, checked, stand_in, season)
    first = rank(nas, nas_size, [top, weakest["candidate"]], stand_in, floor=False,
                 season=season)                                     # its checks say it lives
    if first and first[0].infohash == top.infohash:
        return Pick(((top, kinds[top.infohash]),), (weakest["id"],))
    return Pick((), ())


def _whole_fit(seasons, c):
    """A release of a whole show against each season on the NAS its name may hold ([(unit, _unit's answer)]):
    (the match kinds of those it is good enough for, else what refused it, whether it states its resolution)."""
    r, kinds, why, told = parse_release(c.name), [], "", True
    for unit, (nas, size, _, _, _, stand_in, season) in seasons:
        if _names_unit(c.name, unit) is False:
            continue
        kind, states = match_detail(nas, r, stand_in=stand_in, cand_name=c.name, nas_size=size, cand_size=c.size,
                                    season=season)
        if kind is None:
            why = why or states["refused"]
        else:
            kinds.append(kind)
            told = told and states.get("resolution") != "unknown"
    return kinds, "" if kinds else why or "coverage", told


def pick_whole(seasons, existing: list[dict], cands: list[Candidate], excluded: set) -> Pick:
    """pick for a whole show's own places: of those that state a quality the one good enough for the most seasons first,
    then one whose name says which it holds, one enough people share, an exact one."""
    def place(c):
        kinds, _, told = _whole_fit(seasons, c)
        return (not told, -len(kinds), _claims(c.name) in ("", WHOLE), c.seeders < HEALTHY_SEEDERS, set(kinds) != {"exact"},
                -c.seeders, c.infohash)

    held = {e["infohash"] for e in existing}
    fits = {c.infohash: _whole_fit(seasons, c)[0] for c in cands if c.infohash not in held | excluded and alive(c)}
    ranked = sorted((c for c in cands if fits.get(c.infohash)), key=place)
    kind = {h: max(kinds, key=lambda k: MATCH_ORDER[k]) for h, kinds in fits.items() if kinds}
    free, adds = MAX_LINKS - len(existing), []
    if free > 0:
        _fill(adds, ranked, free, _groups(existing))
        return Pick(tuple((c, kind[c.infohash]) for c in adds), ())
    checked = [e for e in existing if not e.get("unchecked") and not e.get("chosen")]
    dead = [e for e in checked if not e.get("alive")]
    if not ranked or not checked:
        return Pick((), ())
    weakest = max(dead or checked, key=lambda e: place(e["candidate"]))
    if dead or place(ranked[0])[:-1] < place(weakest["candidate"])[:-1]:
        return Pick(((ranked[0], kind[ranked[0].infohash]),), (weakest["id"],))
    return Pick((), ())


def _last_by_rank(nas, nas_size, links, stand_in=False, season=None):
    """The weakest of these links: last by rank; one that no longer matches at all is weaker still."""
    order = {c.infohash: i for i, c in enumerate(rank(nas, nas_size, [e["candidate"] for e in links if e.get("candidate")],
                                                      stand_in, floor=False, season=season))}
    return max(links, key=lambda e: order.get(getattr(e.get("candidate"), "infohash", None), len(order)))


PARTIAL_RETRY_DAYS = 1      # no match while a site answered with an error: look again tomorrow, not in 30 days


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


def _old_rules(it) -> bool:
    """Did an older version of the match rules judge this item's last search, or a link a search found for it?"""
    return bool((it.get("search") or {}).get("last")) and it.get("rules", RULES) < RULES


def backfill_targets(items: list[dict], now: datetime.datetime, limit: int) -> list[dict]:
    """The next targets to search: movie versions, then whole shows, seasons, uncovered episodes, then the episodes
    that are missing on the NAS; never-searched first, then the lowest score. An item is {"id", "kind", "title",
    "year", "release", "made_from", "search", "score", "alive_links", "season", "episodes", "air_date", "imdb",
    "covered"[, "rules", "version", "also", "missing", "last_season"]}; one judged by older rules is due whatever its
    wait, its score or its links."""
    picked = []
    for it in items:
        kind = it.get("kind")
        old = _old_rules(it)
        if kind not in KIND_ORDER or (kind == "episode" and it.get("covered") and not old):
            continue
        made = it.get("made_from")
        stand_in = made is not None and not (made.get("release") or "")     # a master whose source is unknown
        score = it.get("score")
        if not old and it.get("alive_links", 0) >= MAX_LINKS and score is not None and score >= LOW_SCORE:
            continue
        if not old and not _due(it, now):
            continue
        release = (made or {}).get("release") or it.get("release") or ""
        r = parse_release(release) if release else None
        picked.append({"id": it.get("id"), "kind": kind, "title": it.get("title") or (r.title if r else ""),
                       "year": it.get("year") or (r.year if r else None),
                       "resolution": None if stand_in or not r else r.resolution, "season": it.get("season"),
                       "stand_in": stand_in,
                       "episodes": tuple(it.get("episodes") or ()), "air_date": it.get("air_date"),
                       "imdb": it.get("imdb"), "release": release,
                       "version": it.get("version") or "", "also": it.get("also") or "",
                       "last_season": it.get("last_season"),
                       "_order": (bool(it.get("missing")), KIND_ORDER[kind],
                                  it.get("search") is not None and bool((it["search"] or {}).get("last")),
                                  score if score is not None else -1)})
    picked.sort(key=lambda t: t["_order"])
    for t in picked:
        del t["_order"]
    return picked[:max(limit, 0)]


def attach_known(row: dict, versions: list[dict]) -> tuple[list[tuple[str, str]], str]:
    """Which versions a known link (an I3 /v1/nfo/known row) attaches to, by its name: ([(version id, match kind)],
    why none does). Each version is {"id", "release": Release, "files": its files' names, "size", "infohashes": set},
    with "stand_in" and "season" as _unit gives them. The row's nas_path is never used: sorter paths predate the
    folder move and the renames. The release a version's own file came as is attached whatever it is; one whose
    identity stays unknown (another year, a shortened title) to none: nothing here would settle it."""
    h, name = str(row.get("infohash") or "").lower(), str(row.get("name") or "")
    if any(h in (v.get("infohashes") or ()) for v in versions):
        return [], "already a link"
    same = [(v["id"], "stand-in" if v.get("stand_in") else "exact") for v in versions if any(own_release(name, f) for f in v["files"])]
    if same:
        return same, ""
    r = parse_release(name)
    out, why = [], ""
    for v in versions:
        kind, states = match_detail(v["release"], r, cand_name=name, nas_size=v.get("size"),
                                    stand_in=v.get("stand_in", False), season=v.get("season"))
        if kind is not None and states.get("identity") != "unknown":
            out.append((v["id"], kind))
        else:
            why = why or (states.get("refused") or "no match" if kind is None else "identity")
    return out, "" if out else why


def _title_keys(title, show, numbers=()):
    """The keys a title is looked up by: more than it needs, for the match rule has the last word."""
    from .match import _country, show_title
    if not show:
        return {title_key(t) for t in [title, *short_titles(title)]}
    return {title_key(title), show_title(title, numbers)[0], _country(title, numbers)[0]}


def known_index(docs) -> dict:
    """{(is a show, title key): [(target, doc)]} over (target, doc) pairs, for known_links."""
    out = {}
    for target, doc in docs:
        show = hasattr(doc, "seasons")
        names = [doc.title, _also(target, doc)] if show else [doc.title]
        for k in {k for t in names if t for k in _title_keys(t, show, _numbers(target, doc) if show else ())} - {""}:
            out.setdefault((show, k), []).append((target, doc))
    return out


def known_links(ctx, row, index) -> tuple[list[tuple[str, dict]], str]:
    """The links a past download makes, found by its release name alone: ([(target, link)], why there is none)."""
    from . import check
    name = str(row.get("name") or "")
    if not name.strip():
        return [], "no name"
    r = parse_release(name)
    show = r.season is not None or bool(r.air_date or r.episodes or r.pack)
    found = {t: d for k in _title_keys(r.title or "", show) for t, d in index.get((show, k), [])}
    links, whys = [], []
    for target, doc in found.items():
        if show:
            look_up_names(ctx, target, doc, check.now_of(ctx))
        link, why = _known_link(row, target, doc, ctx.store)
        if link is None:
            whys.append(why)
        else:
            links.append((target, link))
    return links, "" if links else (whys or ["not in the library"])[0]


def _downloaded(e) -> bool:
    """Does a file's name say what it came as? One made here by AI tools has another's; a Visionary master keeps it."""
    return e.made_from is None or is_visionary_master(e.file or "")


def _known_link(row, target, doc, store):
    """(link, "") for the film, the season or the episodes a past download holds, or (None, why). It is the
    original download when every file it covers has its name; else it is judged like any other link."""
    name, h = str(row["name"]), str(row.get("infohash") or "").lower()
    if h in {(k.infohash or "").lower() for k in doc.history}:
        return None, "dropped before"
    if not hasattr(doc, "seasons"):
        kind, covers = "movie", ""
        held = [(("", "movie", v.file), [v]) for v in doc.versions if v.file]
    else:
        kind, covers, silent = _link_units(name, True, "")
        if silent:
            return None, "names no season"
        here = [(s, [e for e in s.episodes if e.on_nas and e.file]) for s in doc.seasons]
        if kind == "episode":
            held = [((e.key, "episode", None), [e]) for _, eps in here for e in eps if unit_held(covers, e.key)]
        else:
            held = [((f"S{s.number:02d}", "season", None), eps) for s, eps in here
                    if eps and _covers(SimpleNamespace(covers=covers), f"S{s.number:02d}")]
    if not held:
        return None, "no such episode on the NAS" if kind != "movie" else "no file on the NAS"
    links = {(k.infohash or "").lower() for k in doc.links}
    versions = []
    for (unit, what, file), entries in held:
        got = _unit(doc, unit, what, file, target=target, store=store)
        if got is not None:
            versions.append({"id": (unit, file), "release": got[0], "size": got[1], "infohashes": links, "stand_in": got[5],
                             "season": got[6], "files": [_base(e.release or e.file) for e in entries if _downloaded(e)]})
    hits, why = attach_known(row, versions)
    if not hits:
        return None, why or "no match"
    entries = [e for _, es in held for e in es]
    own = all(_downloaded(e) and own_release(name, e.release or e.file) == "name" for e in entries)
    link = {"infohash": h, "uri": public_magnet(h, name, row.get("magnet"), row.get("trackers")), "name": name,
            "size": row.get("size"), "kind": kind, "covers": covers, "covers_from": "name", "status": "unchecked",
            "match": hits[0][1], "found": {"how": "original-download" if own else "known-record", "at": str(row.get("first_seen") or "")}}
    if own and len(entries) == 1 and not _master(entries[0]):       # a master's HDR and Dolby Vision were made here
        quality = Quality.from_release(parse_release(name), source_from="name")
        _fill_unknown(quality, entries[0].quality)
        link["quality"] = asdict(quality)
    return link, ""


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
            nfo = _nfo_folder(item)
            if nfo:
                row["nfo_target"] = nfo                     # the route fills imdb from this .nfo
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


def _nfo_folder(item):
    units = item.get("units") or []
    first = str(units[0][0]) if units and units[0] else ""
    return first.rsplit("/", 1)[0] if first.endswith(".nfo") else first


def take_live_results(store) -> list[dict]:
    """The stored live results, oldest first, for search.tick to handle; they leave the store."""
    with _LIVE_LOCK:
        kept = store.get(LIVE_RESULTS_KEY, [])
        store.put(LIVE_RESULTS_KEY, [])
        return kept if isinstance(kept, list) else []



# The search runner (Task 16). One search job in flight: the next goes up as soon as the last is saved.
# Search jobs reach only the search sites (through the seedbox worker), never trackers.
SEARCH_TICK_S = 300
SEARCH_BACK_S = 60          # while a job is out: the worker does about three a run, and rests long if none is left
SEARCH_JOBS_OUT = 3         # jobs waiting at the worker: enough to fill the 240 s of a run (a job takes about 100 s, at
                            # one query a site every 3 s); what a run leaves unasked is due again
SEARCH_JOBS_KEY = "nfo.search.jobs"
SCAN_IDLE_KEY = "nfo.search.idle_until"
SHOWS_WAIT_KEY = "nfo.search.shows_waiting"      # the shows that have no ids yet: they aren't searched
# True once the owner has seen what is missing and wants links looked for; unset or false, no missing episode is searched.
SEARCH_MISSING_KEY = "nfo.search.missing"
MISSING_ONLY_KEY = "nfo.search.missing_only_until"      # the last whole scan found only missing episodes due
SCAN_IDLE_S = 3600          # a full scan that found nothing due: the next scan waits an hour
_KIND_LINK = {"movie": "movie", "season": "season-pack", "episode": "episode"}
_EP_KEY = re.compile(r"S(\d+)E(\d+)((?:-?E\d+)*)", re.I)
_SEASON_TERM = re.compile(r"S(\d+)(?:-S(\d+))?", re.I)
_DAY = re.compile(r"\d{4}-\d{2}-\d{2}")


def _covers(link, unit):
    """Does this link stand for the unit? The same term, or a season term (or range) over its season."""
    terms = [t.strip() for t in str(getattr(link, "covers", "") or "").split(",") if t.strip()]
    if unit == "":
        return True
    if unit in terms:
        return True
    m = _EP_KEY.fullmatch(unit) or _SEASON_TERM.fullmatch(unit)
    if not m:
        return False
    n = int(m.group(1))
    for t in terms:
        sm = _SEASON_TERM.fullmatch(t)
        if sm and int(sm.group(1)) <= n <= int(sm.group(2) or sm.group(1)):
            return True
    return False


def _held(link):
    seeders = link.checks[0].seeders if link.checks else 0
    confirmed = link.checks[0].confirmed if link.checks else 0
    return {"id": link.id, "infohash": (link.infohash or "").lower(), "match": link.match, "kind": link.kind,
            "alive": link.status == "alive", "unchecked": link.status == "unchecked",
            "candidate": Candidate(link.name, (link.infohash or "").lower(), link.uri, seeders, 0, link.size,
                                   link.found.page or None, link.found.site, 0, confirmed)}


def _made(x):
    """made_from, or None for a file nobody made here. W1 marks every 60fps, RIFE or AI-Enhanced file "ai", and
    most are downloads (the hub, 12-22): only one named as a master, or whose source a record gives, was made here."""
    made = getattr(x, "made_from", None)
    if made is not None and made.by == "ai" and not made.release and not is_visionary_master(getattr(x, "file", "") or ""):
        return None
    return made


def _unknown_master(x) -> bool:
    """A Visionary master whose source is unknown: made_from with no release, or (W1 sets no made_from for
    episode masters) a file named as a master with no made_from at all."""
    made = _made(x)
    if made is not None:
        return not made.release
    return is_visionary_master(getattr(x, "file", "") or "")


def _master_release(file, kind, doc=None):
    """What a master's name says about its original, read the way W1 reads it (step1.describe). doc: the film's, for
    a plain file name ("Example.Film.2017...") gives neither title nor year there."""
    from .step1 import describe
    r = describe((file or "").rsplit("/", 1)[-1], "", None, "movie" if kind == "movie" else "show").release
    return replace(r, title=r.title or doc.title, year=r.year or doc.year) if doc is not None else r


def _measured(nas, entry):
    """The NAS parse with what the .nfo keeps from Plex for its file: the audio language (the
    hub's P1), the frame rate and scan type (A33, A38), and its length."""
    q = getattr(entry, "quality", None) if entry is not None else None
    if q is None:
        return nas
    lang = getattr(q, "language", "") or ""
    return replace(nas, languages=(lang,) if lang else nas.languages, fps=getattr(q, "fps", "") or nas.fps,
                   scan=getattr(q, "scan", "") or nas.scan, lengths=_lengths([entry]))


def _lengths(entries) -> tuple:
    """((key, "" for a film; seconds), ...) of the files whose length Plex gave."""
    said = [(getattr(e, "key", "") or "", str(getattr(e.quality, "runtime", "") or "")) for e in entries]
    return tuple((key, int(s)) for key, s in said if s.isdigit() and int(s))


def own_files(doc, covers, files) -> list:
    """For each of our files a link with these covers stands for: does its file list hold that very file?"""
    ours = doc.versions if hasattr(doc, "versions") else [e for s in getattr(doc, "seasons", []) for e in s.episodes
                                                          if e.on_nas and unit_held(covers, e.key)]
    return [our_file(e.size, files) for e in ours]


# {show title key: {"n": TVDB shows by that title, "at": iso, "countries": {tvdb id: the country its title ends in}}}
TITLE_LOOKUP_KEY = "nfo.title_lookup"
TITLE_LOOKUP_DAYS = 30


def look_up_title(store, sonarr, title, now, numbers=()):
    """Whether TVDB knows another show by this title (the hub's A35), from Sonarr's series lookup,
    kept TITLE_LOOKUP_DAYS per title: True, False, or None while nobody knows (Sonarr down, or TVDB
    knows no show by it). numbers: match.name_numbers of the show."""
    key = show_title(title, numbers)[0]
    seen = dict(store.get(TITLE_LOOKUP_KEY) or {})
    got = seen.get(key)
    if got and _when(got.get("at", "")) and now - _when(got["at"]) < datetime.timedelta(days=TITLE_LOOKUP_DAYS):
        return _shared(got)
    if sonarr is None:
        return _shared(got) if got else None
    try:
        hits = sonarr.get("series/lookup", term=title) or []
    except Exception:
        return _shared(got) if got else None
    ids = [str(h.get("tvdbId")) for h in hits if show_title(h.get("title") or "", numbers)[0] == key]
    got = {"n": len(ids), "ids": ids,
           "at": now.isoformat(timespec="seconds"),
           "countries": {str(h.get("tvdbId")): c for h in hits if (c := country_off(h.get("title") or "")[1])}}
    seen[key] = got
    store.put(TITLE_LOOKUP_KEY, seen)
    return _shared(got)


def look_up_names(ctx, target, doc, now):
    """look_up_title for a show's title, and for its folder's own name when it has one."""
    for name in (doc.title, _also(target, doc)):
        if name:
            look_up_title(ctx.store, getattr(ctx, "sonarr", None), name, now, _numbers(target, doc))


def _shared(got):
    n = int((got or {}).get("n") or 0)
    return None if n == 0 else n > 1


def _shared_title(store, title, numbers=()):
    if store is None:
        return None
    return _shared((store.get(TITLE_LOOKUP_KEY) or {}).get(show_title(title, numbers)[0]))


def _shared_names(store, target, doc):
    """_shared_title for a show, by both its names when its folder has one of its own: TVDB may know it by either,
    so what counts is another show's id under one of them."""
    also = _also(target, doc)
    if store is None or not also:
        return _shared_title(store, doc.title, _numbers(target, doc))
    seen = store.get(TITLE_LOOKUP_KEY) or {}
    ids = [(seen.get(show_title(name, _numbers(target, doc))[0]) or {}).get("ids") for name in (doc.title, also)]
    own = {str(i.value) for i in getattr(doc, "ids", []) if i.type == "tvdb"}
    return None if None in ids else bool({i for some in ids for i in some} - own)


def _numbers(target, doc):
    """match.name_numbers of this show, by both its names."""
    from .match import name_numbers
    return name_numbers((doc.title, _also(target, doc)), _show_year(doc, target))


def _country(store, target, doc):
    """The country Sonarr's title gives this show ("Example Show (US)"), by its TVDB id; "" while unknown."""
    if store is None:
        return ""
    got = (store.get(TITLE_LOOKUP_KEY) or {}).get(show_title(doc.title, _numbers(target, doc))[0]) or {}
    own = next((str(i.value) for i in getattr(doc, "ids", []) if i.type == "tvdb"), "")
    return (got.get("countries") or {}).get(own, "")


def _ids(doc):
    return tuple(f"{i.type}:{i.value}" for i in getattr(doc, "ids", []) if i.type in ("imdb", "tvdb") and i.value)


def _show_year(doc, target):
    """The show's own year: its .nfo's, else its folder's last (YYYY) (the hub's A35)."""
    if getattr(doc, "year", None):
        return doc.year
    years = re.findall(r'\((\d{4})\)', (target or "").rstrip("/").rsplit("/", 1)[-1])
    return int(years[-1]) if years else None


def _also(target, doc):
    """The show's folder's own name, when Plex's title for it is another ("" when they are one)."""
    return other_name((target or "").rstrip("/").rsplit("/", 1)[-1], getattr(doc, "title", ""))


def _unit(doc, unit, kind, file, *, target="", store=None, listed=None):
    """(NAS release, its size, existing links, excluded hashes, units to record the search on, stand_in,
    season floor), or None. stand_in: a master with an unknown source, whose video fields never constrain
    (the owner's ruling); a season is one when every episode on the NAS is such a master. A show's release
    carries the show's own title, never its file's path (Automatic, 12-22), the show's own year and whether
    TVDB knows another show by its title (the hub's A35). The season floor is a season unit's SeasonFloor
    (_season_floor_of, with listed, W6's episode list for the show: _listed), else None."""
    got = _unit_of(doc, unit, kind, file, listed)
    if got is None or kind == "movie":
        return got
    nas = replace(got[0], title=getattr(doc, "title", "") or got[0].title, year=_show_year(doc, target),
                  shared_title=_shared_names(store, target, doc), show_ids=_ids(doc), country=_country(store, target, doc),
                  version=getattr(doc, "edition", ""), also=_also(target, doc))
    return (nas,) + tuple(got[1:])


def _listed(ctx, target):
    """W6's episode list for a show (Automatic, 12-22): Lists.get(target) gives (EpisodeList or None, pins).
    None while there is none, or it can't be read."""
    lists = getattr(ctx, "lists", None)
    if lists is None:
        return None
    try:
        got = lists.get(target)
    except Exception:
        return None
    got = got[0] if isinstance(got, tuple) else got
    return got if getattr(got, "episodes", None) is not None else None


def _base(name):
    return (name or "").rsplit("/", 1)[-1]


def _master(e) -> bool:
    """Any Visionary master, its source known or not: its size is the upscale's."""
    return _made(e) is not None or is_visionary_master(getattr(e, "file", "") or "")


def _names_episode(file) -> bool:
    """Does a file's own name name its episodes (a key or an air date)? A merged cut's names only its season or
    none, though the writer seats it at one key (Plex's scanner numbers it by its start)."""
    r = parse_release(_base(file))
    return bool(r.episodes or r.air_date)


def _season_cut(season):
    """The one file a season holds on the NAS when it is a merged cut: a single file (masters left out) whose own
    name names no episode, only its season or none. None otherwise."""
    held = [e for e in getattr(season, "episodes", []) if e.on_nas and e.file and not _master(e)]
    if len({e.file for e in held}) != 1:
        return None
    return None if _names_episode(held[0].file) else held[0]


def _keys(key):
    """The one-episode keys a doc key names ("S01E01-E03": three), as W6 keys its rows."""
    m = _EP_KEY.fullmatch(key or "")
    if not m:
        return []
    season, first = int(m.group(1)), int(m.group(2))
    more = [int(n) for n in re.findall(r"\d+", m.group(3) or "")]
    return [episode_key(season, (n,), None) for n in range(first, (more[-1] if more else first) + 1)]


def _seconds(rows):
    return 60 * sum(r.runtime for r in rows) if rows and all(r is not None and r.runtime for r in rows) else None


def _season_floor_of(season, listed):
    """A season's SeasonFloor (the hub, 12-22): a merged cut's size against the listed total of every regular
    episode of its season; otherwise its episode files' summed size on the NAS, masters left out (an upscale's
    size says nothing of its source: Automatic, 12-22), against those episodes' listed total. The total is None
    while W6 lists none, or any lacks a runtime, or a file's own name names no episode (an arc cut, several a
    season, seated at one key yet holding several: Automatic, 12-22); the size, when any file's is unknown. None
    with no file. The files are a per-episode season's own whose names name their episodes, each with the key
    of the one entry it holds. A movie version merged
    from episodes isn't covered: it can't match a TV set today, and no gate needs it (the hub, 12-22)."""
    rows: list = list(getattr(listed, "episodes", None) or ())
    cut = _season_cut(season)
    if cut is not None:
        return SeasonFloor(cut.size or None, _seconds([r for r in rows if r.season == season.number
                                                       and r.kind == "regular"]), True)
    held = [e for e in season.episodes if e.on_nas and e.file and not _master(e)]
    if not held:
        return None
    sizes = {e.file: e.size for e in held}
    by_key: dict = {}
    for r in rows:
        by_key.setdefault(r.key, []).append(r)      # one file can hold two listed episodes numbered as one
    keys = list(dict.fromkeys(k for e in held for k in _keys(e.key)))
    named = [e for e in held if _names_episode(e.file)]
    alone = [e for e in named if sum(1 for x in held if x.file == e.file) == 1 and e.size]
    return SeasonFloor(sum(sizes.values()) if all(sizes.values()) else None,
                       _seconds([r for k in keys for r in by_key.get(k) or [None]]) if len(named) == len(held) else None, False,
                       tuple((e.key, e.size) for e in alone))


def _numbers_of(m):
    """The episodes a key's match (_EP_KEY) names, () for an air date's (None)."""
    return (int(m.group(2)),) + tuple(int(x) for x in re.findall(r"\d+", m.group(3) or "")) if m else ()


def _in_show(nas, key):
    """A show's file whose own name says no season or date ("E01 - ... Film Cut") stands where its entry does (key: the
    season's or the episode's), or match would judge it as a film and refuse every link."""
    if _is_tv(nas):
        return nas
    m = _EP_KEY.fullmatch(key)
    if m:
        return replace(nas, season=int(m.group(1)), episodes=_numbers_of(m))
    m = _SEASON_TERM.fullmatch(key)
    return replace(nas, season=int(m.group(1))) if m else replace(nas, air_date=key)


def _missing(e) -> bool:
    """A real episode that isn't on the NAS (W6 is sure of it) and has a quality to look for."""
    return not e.on_nas and not e.missing and bool(e.quality.resolution)


def _unit_of(doc, unit, kind, file, listed=None):
    excluded = {(h.infohash or "").lower() for h in getattr(doc, "history", [])}
    if kind == "movie":
        v = next((v for v in getattr(doc, "versions", []) if v.file == file), None)
        if v is None:
            return None
        stand_in = _unknown_master(v)
        if stand_in:
            nas, size = _master_release(v.file, "movie", doc), None
        else:
            made = v.made_from.release if v.made_from and v.made_from.release else ""
            nas = parse_release(_base(made or v.release or v.file))
            size = None if made else v.size
        nas = replace(_measured(nas, v), show_ids=_ids(doc))
        existing = [_held(l) for l in doc.links
                    if l.name and match(nas, parse_release(l.name), size, l.size, stand_in,
                                        cand_name=l.name) is not None]
        return nas, size, existing, excluded, [""], stand_in, None
    seasons = getattr(doc, "seasons", [])
    if kind == "season":
        m = _SEASON_TERM.fullmatch(unit)
        season = next((x for x in seasons if m and x.number == int(m.group(1))), None)
        eps = [e for e in season.episodes if e.on_nas] if season else []
        plain = [e for e in eps if not _unknown_master(e)]
        rel = next((e.release or e.file for e in plain if e.release or e.file), "")
        stand_in = bool(eps) and not plain
        if stand_in:
            nas = _master_release(next((e.file for e in eps if e.file), ""), "show")
        elif not eps or not rel:
            return None
        else:
            nas = parse_release(_base(rel))
        nas = replace(_measured(_in_show(nas, unit), (plain or eps)[0]), lengths=_lengths(eps))
        return (nas, None, [_held(l) for l in doc.links if _covers(l, unit)], excluded, [e.key for e in eps], stand_in,
                None if stand_in else _season_floor_of(season, listed))
    e = next((e for x in seasons for e in x.episodes if e.key == unit), None)
    if e is None:
        return None
    if not (e.release or e.file):
        if not _missing(e):
            return None
        return (_in_show(e.quality.to_release(title=doc.title), unit), None,        # its season's quality, no measured length
                [_held(l) for l in doc.links if _covers(l, unit)], excluded, [e.key], False, None)
    if _unknown_master(e):
        return (_measured(_in_show(_master_release(e.file, "show"), unit), e), None, [_held(l) for l in doc.links if _covers(l, unit)],
                excluded, [e.key], True, None)
    return (_measured(_in_show(parse_release(_base(e.release or e.file)), unit), e), e.size,
            [_held(l) for l in doc.links if _covers(l, unit)], excluded, [e.key], False, None)


def _link_row(c, kind_match, kind, unit, now_iso, via, last_season=1):
    covers, link_kind = unit, _KIND_LINK.get(kind)
    if kind == "show":
        covers = _claims(c.name)
        link_kind = "complete-series" if covers in ("", WHOLE) else "multi-season"
        if link_kind == "complete-series":              # what it really holds, its file list says (check.pack_covers)
            covers = f"S01-S{last_season:02d}" if last_season > 1 else "S01"
    return {"infohash": c.infohash, "name": c.name, "uri": c.magnet, "size": c.size, "kind": link_kind,
            "covers": covers, "covers_from": "name", "match": kind_match, "status": "unchecked", "rules": RULES,
            "found": {"how": "search", "site": c.site, "via": via, "at": now_iso, "page": c.page or ""}}


def _claims(name) -> str:
    """What a TV release's name says it holds, as covers says it; WHOLE for a complete series, "" when it says nothing."""
    kind, covers, silent = _link_units(name, True, "")
    if not silent:
        return covers
    said = seasons_said(name)
    if said:
        return f"S{said[0]:02d}" + (f"-S{said[1]:02d}" if said[1] > said[0] else "")
    return WHOLE if kind == "complete-series" else ""


def _names_unit(name, unit):
    """Does a result's own name hold this TV unit (a season, or an episode's key)? None when it names no season,
    episode or date: unknown, so kept. A site's text search for one season also returns its single episodes and
    the show's other seasons, and nothing later would tell: the match rule compares quality, and the metadata
    check takes one episode of a season as that season. A season's extras or bonus disc is not the season."""
    if unit != "S00" and only_extras(parse_release(name), name):
        return False
    covers = _claims(name)
    if covers in ("", WHOLE):
        return None
    if _SEASON_TERM.fullmatch(unit):
        return _covers(SimpleNamespace(covers=covers), unit)
    return unit_held(covers, unit)


def _places(unit, kind, found) -> dict:
    """{(unit, kind): the results for its places}, what was asked for first. A pack goes to the season or the whole show
    its name says, whatever the search that found it asked for; one that says nothing counts as what was asked."""
    out = {(unit, kind): []}
    for c in found:
        claims = _claims(c.name)
        level = ("" if not claims else "show" if claims == WHOLE or "-S" in claims
                 else "season" if _SEASON_TERM.fullmatch(claims) else "episode")
        if kind == "show":
            if level == "episode" or only_extras(parse_release(c.name), c.name):
                continue
        elif _names_unit(c.name, unit) is False:
            continue
        to = (WHOLE, "show") if level == "show" else (claims, "season") if level == "season" else (unit, kind)
        out.setdefault(to, []).append(c)
    return out


def _why_not(nas, c, size, stand_in, season, excluded) -> str:
    """Why a candidate finds nothing for its unit: the match rule's word, "seeders", "excluded", or "identity" for
    a film's that may be another film (the hub, 12-22: kept as a link, but it counts for nothing until its own text
    says who it is). "" for one that does. A show's unknown identity is only a title another show has too."""
    states = match_detail(nas, parse_release(c.name), stand_in=stand_in, cand_name=c.name, nas_size=size,
                          cand_size=c.size, season=season)[1]
    if states.get("refused"):
        return states["refused"]
    if not alive(c):
        return "seeders"
    if c.infohash in excluded:
        return "excluded"
    return "identity" if season is None and nas.season is None and not nas.air_date \
        and states.get("identity") == "unknown" else ""


# Words that make a release a package of the title rather than another title, as a person reads them.
_PACKAGE = re.compile(r"(?i)(?<![^\W_])(?:(?:the|a)[\W_]+)?(complete|entire|full|duology|trilogy|quadrilogy|tetralogy|pentalogy"
                      r"|hexalogy|anthology|collection|box(?:ed)?[\W_]*set|saga|pack|movies|films|series|seasons)(?![^\W_])")
_VOLUME = re.compile(r"(?i)(?<![^\W_])(?:vol(?:ume)?|part|book|disc)[\W_]*\d{1,2}(?![^\W_])")
_NUMBERS = re.compile(r"(?i)[\W_]+(?:1|i)(?:[\W_]+(?:\d|[ivx]{1,4}))+(?:[\W_]+(?:19|20)\d\d)?$")


def _unpacked(nas, name, tv):
    """A release's name read without its package words, when what is left is our title ("Title Trilogy", "Title 1-3 Box
    Set", for a show "Title Volume 1"); None when it has none or names something else. A word of the title stays."""
    ours = set(_norm(f"{nas.title} {nas.also}").lower().split())
    bare = _PACKAGE.sub(lambda m: m[0] if m[1].lower() in ours else " ", name)
    if tv:
        bare = _VOLUME.sub(" ", bare)
    if bare == name:
        return None
    r = parse_release(bare)
    title = title_key(_NUMBERS.sub("", r.title or ""))
    return r if title and title in {title_key(t) for t in (nas.title, nas.also) if t} else None


def _left_open(judged, c, kind) -> str:
    """Why no rule could settle this release for any unit it may hold ([(unit, _unit's answer)]), for the AI to judge
    (the owner, 12-23): "coverage" for a show's that names no season or episode, "identity", "edition", "year" for our
    title with another year (a season may carry its own), "title" for an odd package of ours. "" for one that is settled: a stated fact (another
    episode, a cinema recording, 3D, a lower quality) keeps one out whatever else is odd about it."""
    for unit, (nas, size, _, _, _, stand_in, season) in judged:
        if kind != "movie" and _names_unit(c.name, unit) is False:
            continue

        def says(r):
            return match_detail(nas, r, stand_in=stand_in, cand_name=c.name, nas_size=size, cand_size=c.size, season=season)
        r = parse_release(c.name)
        how, states = says(r)
        why = states.get("refused", "")
        if why == "title" and kind != "movie" and show_title(r.title)[0] in {show_title(t)[0] for t in (nas.title, nas.also) if t}:
            why = "year"
        elif why == "title":
            r = _unpacked(nas, c.name, kind != "movie")
        if how is None:
            if why in ("title", "year") and r is not None and says(replace(r, title=nas.title, year=nas.year))[0]:
                return why
        elif kind != "movie":
            if states.get("coverage") == "unknown" and not _claims(c.name):
                return "coverage"
        else:
            unknown = [a for a in ("identity", "edition") if states.get(a) == "unknown"]
            if unknown:
                return unknown[0]
    return ""


def left_open(ctx, target, unit):
    """What the last search for a unit (a film: its file; a whole show: WHOLE) left for the AI: {"at", "asked": {query:
    how many came back}, "open": [[name, hash, size, people sharing, why], ...]}, the most shared first; None before
    any. A new search replaces it; the Mac's answers and a film's shorter titles add to it. What is a link of the title
    by now, or was one (the owner may have removed it), is left out."""
    got = ctx.store.get(f"{OPEN_PREFIX}{target}|{unit}")
    doc = ctx.read(target) if got else None
    if doc is None:
        return got
    known = {ln.infohash.lower() for ln in [*doc.links, *doc.history]}
    return dict(got, open=[row for row in got["open"] if row[1] not in known])


def _job_line(job_id, items, tally) -> str:
    """A saved search job in counts, for the log: its result file is deleted next, and nothing else keeps what
    each site said or why candidates were refused. No titles."""
    sites = {}
    for it in items:
        if isinstance(it, dict):
            sites.setdefault(str(it.get("site")), Counter())[it.get("error") or "answered"] += 1
    said = [f"{site} " + ", ".join(f"{n} {what}" for what, n in sorted(c.items())) for site, c in sorted(sites.items())]
    units, refused = tally["units"], tally["refused"]
    said.append(f"units: {units['matched']} matched, {units['not']} not")
    if refused:
        said.append("refused: " + ", ".join(f"{what} {n}" for what, n in
                                            sorted(refused.items(), key=lambda kv: (-kv[1], kv[0]))))
    return f"nfo: search job {job_id}: " + "; ".join(said)


# A film nothing answered under its full title is searched once more by its shorter ones (the hub, 12-22):
# {"target|file": {"row": [target, unit, kind, file], "query": the full title's, "asked": the shorter queries,
# "errored": did a site fail the full title's}}.
# Until those are answered it is no miss: nothing is recorded, and its live search waits.
SHORT_KEY = "nfo.search.short"


def _failed(rows, query, doc) -> bool:
    """Did a site leave this question unanswered? EZTV is only asked for a numbered episode of a show with an IMDb
    id (the worker's _eztv_want): skipped for all else, it hasn't failed. Nor has apibay where Knaben answered: of
    2,906 links only 8 were apibay's alone (measured 12-23)."""
    carried = _imdb(doc) and re.search(r"\bS\d{1,2}E\d{1,3}\b", query, re.I)
    rows = [r for r in rows if isinstance(r, dict)]
    by_knaben = any(r.get("site") == "knaben" and not r.get("error") for r in rows)
    return any(r.get("error") and not (r.get("site") == "apibay" and by_knaben)
               and (carried or (r.get("site"), r["error"]) != ("eztv", "skipped")) for r in rows)


def _ask_shorter(ctx, query, doc, row, now, errored) -> bool:
    """Note a film for one more search by its shorter titles. False when it has none, or they were just asked."""
    waiting = ctx.store.get(SHORT_KEY, {}) or {}
    key = f"{row[0]}|{row[3]}"
    if not short_titles(doc.title) or query in (waiting.get(key) or {}).get("asked", []):
        return False
    waiting[key] = {"row": row, "query": query, "asked": [], "errored": errored}
    ctx.store.put(SHORT_KEY, waiting)
    recent = ctx.store.get(RECENT_KEY, {}) or {}
    recent[f"{row[0]}|{row[1]}"] = now.isoformat(timespec="seconds")      # the backfill leaves it alone meanwhile
    ctx.store.put(RECENT_KEY, recent)
    return True


def _short_targets(ctx, now, flying=frozenset()) -> list:
    """The targets waiting for a search by their shorter titles, each once per title; one no longer due is dropped.
    One whose job is still out (flying: its rows, as tuples) isn't asked again."""
    waiting = ctx.store.get(SHORT_KEY, {}) or {}
    out = []
    for key, held in list(waiting.items()):
        if tuple(held["row"]) in flying:
            continue
        target = held["row"][0]
        try:
            doc = ctx.read(target)
        except Exception as e:
            ctx.log(f"nfo: backfill skipped {target}: {e}")
            continue
        items = [it for it in _items(target, doc) if it["_where"] == held["row"]] if doc is not None else []
        found = backfill_targets(items, now, 1)
        titles = short_titles(doc.title) if found else []
        if not titles:
            del waiting[key]
            continue
        if len(out) + len(titles) > SEARCH_JOB_MAX:
            break
        out += [dict(found[0], title=t, where=held["row"], short=key) for t in titles]
    ctx.store.put(SHORT_KEY, waiting)
    return out


def _rejudge(ctx, target, doc, unit, now_iso) -> set:
    """The links an older version of the match rules chose for this unit, judged by today's against every copy
    each stands for: one that still matches some is renewed, one that matches none is abandoned as wrong. One that
    also covers a unit with no copy left to judge it by stays as it was, and so does one that holds any of our very
    files. Returns the abandoned hashes. The file's own download and a known record were chosen by no search."""
    from . import check, queue as nfoqueue
    from .evidence import link_evidence
    dropped, listed = set(), _listed(ctx, target)
    for ln in doc.links:
        if ln.found.how != "search" or (ln.rules or 0) >= RULES \
                or not (unit == "" or _covers(ln, unit) or unit == WHOLE and ln.kind in WHOLE_KINDS):
            continue
        files = (check.link_files(ctx.store, ln.infohash) or {}).get("files")
        how, states, unsure, r = None, None, any(own_files(doc, ln.covers, files)), parse_release(ln.name or "")
        unsure = unsure or is_chosen(doc, ln)
        for u, kind, file in check.units_with_links(doc, [ln]):
            if how or (kind != "movie" and not (_covers(ln, u) and _names_unit(ln.name, u) is not False)):
                continue
            got = _unit(doc, u, kind, file, target=target, store=ctx.store, listed=listed)
            if got is None:
                unsure = True
            else:
                how, states = match_detail(got[0], r, stand_in=got[5], cand_name=ln.name, evidence=link_evidence(ln),
                                           nas_size=got[1], cand_size=ln.size, season=got[6], cand_files=files)
        if how or unsure:
            ctx.enqueue(nfoqueue.rejudge(target, ln.infohash, how or ln.match, RULES, states if how else None))
        else:
            dropped.add(ln.infohash.lower())
            ctx.enqueue(nfoqueue.abandon(target, ln.infohash, "wrong", now_iso, ""))
    return dropped


def _asked(ctx, target, doc, unit, kind, file, listed):
    """What a unit's releases are judged against: _unit's answer; for a whole show [(unit, that)] of each season with a
    file. None when there is nothing to judge by."""
    def one(u, what):
        return _unit(doc, u, what, file, target=target, store=ctx.store, listed=listed)
    if kind != "show":
        return one(unit, kind)
    units = [f"S{s.number:02d}" for s in doc.seasons]
    return [(u, got) for u, got in ((u, one(u, "season")) for u in units) if got is not None] or None


def _take(ctx, target, doc, unit, kind, info, found, excluded, now_iso) -> None:
    """The best of what was found ({hash: (release, by the Mac)}) into the places of one unit, whose links alone count
    for them: a whole show's use up none of a season's, nor a season's an episode's, and none is put out for one of
    another size (the hub, 12-23)."""
    from . import queue as nfoqueue
    if kind == "show":
        existing = [_held(ln) for ln in doc.links if ln.kind in WHOLE_KINDS]
    else:
        others = {"season": WHOLE_KINDS, "episode": PACK_KINDS}.get(kind, ())
        existing = [e for e in info[2] if e["kind"] not in others]
    mine = {ln.infohash.lower() for ln in doc.links if is_chosen(doc, ln)}
    existing = [dict(e, chosen=e["infohash"] in mine) for e in existing if e["infohash"] not in excluded]
    known = excluded | {(ln.infohash or "").lower() for ln in doc.links} - {e["infohash"] for e in existing}
    cands = [c for c, _ in found.values()]
    if kind == "show":
        p = pick_whole(info, existing, cands, known)
    else:
        p = pick(info[0], info[1], existing, cands, known, info[5], info[6])
    last = max((s.number for s in getattr(doc, "seasons", [])), default=1)
    for c, kind_match in p.adds:
        ctx.enqueue(nfoqueue.link(target, unit, _link_row(c, kind_match, kind, unit, now_iso,
                                                          "mac" if found[c.infohash][1] else "seedbox", last)))
    by_id = {e["id"]: e["infohash"] for e in existing}
    for lid in p.displaced:
        ctx.enqueue(nfoqueue.abandon(target, by_id[lid], "displaced", now_iso, ""))


def _handle(ctx, query, rows, units, now, live, acc, tally=None):
    """One query's rows (every site) for the targets that asked it. Search rows gather in `acc`
    ({(target, unit): {"matched", "next"}}), written once per tick by _flush: W1 keys them by unit and time.
    tally ({"units", "refused"}, Counters) counts units matched or not, and what refused an unmatched one's:
    "coverage" is a result whose name holds other episodes."""
    from . import queue as nfoqueue
    if not searched(rows):
        return
    found = candidates(rows)
    now_iso = now.isoformat(timespec="seconds")
    for target, unit, kind, file in units:
        try:
            doc = ctx.read(target)
        except Exception as e:
            ctx.log(f"nfo: search results for {target} skipped: {e}")
            continue
        if doc is not None and kind != "movie":
            look_up_names(ctx, target, doc, now)
        listed = _listed(ctx, target) if doc is not None and kind != "movie" else None
        info = _asked(ctx, target, doc, unit, kind, file, listed) if doc is not None else None
        if info is None:
            continue
        errored = _failed(rows, query, doc)
        dropped = _rejudge(ctx, target, doc, unit, now_iso)
        excluded = {(h.infohash or "").lower() for h in doc.history} | dropped
        places = {(unit, kind): found} if kind == "movie" else _places(unit, kind, found)
        for (u, what), some in places.items():
            got = info if (u, what) == (unit, kind) else _asked(ctx, target, doc, u, what, "", listed)
            if some and got is not None:                    # placed by _flush, over every question's answers
                held = acc.setdefault(("place", f"{target}|{u}|{what}|{file}"), {"found": {}, "excluded": set()})
                held.update(to=(target, doc, u, what, got))
                held["excluded"] |= excluded
                for c in some:
                    if c.infohash not in held["found"] or c.seeders > held["found"][c.infohash][0].seeders:
                        held["found"][c.infohash] = (c, live)
        if kind == "show":
            cands, record = places[unit, kind], [WHOLE]
            why_not = [_whole_fit(info, c)[1] or ("excluded" if c.infohash in excluded else "" if alive(c) else "seeders")
                       for c in cands]
        else:
            nas, size, _, _, record, stand_in, season = info
            cands = found if kind == "movie" else [c for some in places.values() for c in some]
            why_not = [_why_not(nas, c, size, stand_in, season, excluded) for c in cands]
        matched = "" in why_not
        judged = [(unit, info)] if kind != "show" else info
        held = acc.setdefault(("open", f"{target}|{unit or file}"), {"asked": {}, "open": {}, "adds": True})
        held["asked"][query] = held["asked"].get(query, 0) + len(found)
        for c in found:
            why = _left_open(judged, c, kind) if c.seeders and c.infohash not in excluded else ""
            if why:
                held["open"][c.infohash] = [c.name, c.infohash, c.size, c.seeders, why]
        short = (ctx.store.get(SHORT_KEY, {}) or {}).get(f"{target}|{file}") if kind == "movie" and not live else None
        if short and query not in short["asked"]:
            short = None
        held["adds"] = held["adds"] and bool(live or short)
        if tally is not None:
            tally["units"]["matched" if matched else "not"] += 1
            if not matched:
                tally["refused"].update(["coverage"] * (len(found) - len(cands)))
                tally["refused"].update(why_not)
        if kind == "movie" and not (matched or live or short) \
                and _ask_shorter(ctx, query, doc, [target, unit, kind, file], now, errored):
            continue
        nxt = next_search(matched, now) if matched or not (errored or short and short["errored"]) else \
            (now + datetime.timedelta(days=PARTIAL_RETRY_DAYS)).isoformat(timespec="seconds")
        if kind != "movie" and not live:
            asked = set(ctx.store.get(OWN_PREFIX + target, []) or [])
            ctx.store.put(OWN_PREFIX + target, sorted(asked | {unit} if kind == "episode" else asked - set(record)))
        for u in record:
            got = acc.setdefault((target, u), {"matched": False, "next": None})
            got["matched"] = got["matched"] or matched
            got["next"] = "" if got["matched"] else min(x for x in (got["next"], nxt) if x is not None)
        if short:                                           # _flush queues a miss, once every title has missed
            held = acc.setdefault(("short", f"{target}|{file}"), dict(short, matched=False))
            held["matched"] = held["matched"] or matched
        elif not live:                                      # and a miss under each name the unit was asked by
            held = acc.setdefault(("live", f"{target}|{unit}|{file}"),
                                  {"row": [target, unit, kind, file], "queries": [], "matched": False})
            held["matched"] = held["matched"] or matched
            held["queries"].append(query)


def _flush(ctx, acc, now):
    """The tick's links, five at most per place over all its questions, its search rows, one per (target, unit), and
    RECENT_KEY so the backfill waits for the writer."""
    from . import queue as nfoqueue
    if not acc:
        return
    now_iso = now.isoformat(timespec="seconds")
    for held in [acc.pop(key) for key in list(acc) if key[0] == "place"]:
        target, doc, unit, kind, info = held["to"]
        try:
            _take(ctx, target, doc, unit, kind, info, held["found"], held["excluded"], now_iso)
        except Exception as e:
            ctx.log(f"nfo: the links found for {target} {unit} were not taken: {e}")
    for key, held in [(k, acc.pop(k)) for k in list(acc) if k[0] == "open"]:
        old = (ctx.store.get(OPEN_PREFIX + key[1]) if held["adds"] else None) or {"asked": {}, "open": []}
        rows = {**{row[1]: row for row in old["open"]}, **held["open"]}
        ctx.store.put(OPEN_PREFIX + key[1], {
            "at": now_iso, "asked": {q: old["asked"].get(q, 0) + held["asked"].get(q, 0) for q in {**old["asked"], **held["asked"]}},
            "open": sorted(rows.values(), key=lambda row: -row[3])[:OPEN_MAX]})
    shorts = {key: acc.pop((mark, key)) for mark, key in list(acc) if mark == "short"}
    if shorts:
        waiting = ctx.store.get(SHORT_KEY, {}) or {}
        for key, held in shorts.items():
            waiting.pop(key, None)
            if not held["matched"]:
                add_live(ctx.store, held["query"], held["row"][2], [held["row"]], now)
        ctx.store.put(SHORT_KEY, waiting)
    missed = {}
    for held in [acc.pop(key) for key in list(acc) if key[0] == "live"]:
        for q in held["queries"] if not held["matched"] else ():
            missed.setdefault(q, []).append(held["row"])
    for q, rows in missed.items():
        add_live(ctx.store, q, rows[0][2], rows, now)
    recent = ctx.store.get(RECENT_KEY, {}) or {}
    for (target, unit), got in acc.items():
        if unit == WHOLE:                   # its own record, so that it puts off none of its seasons
            ctx.store.put(SHOW_PREFIX + target, {"last": now_iso, "result": "matched" if got["matched"] else "no-match",
                                                 "next": got["next"], "rules": RULES})
            continue
        ctx.enqueue(nfoqueue.search(target, unit, now_iso, "matched" if got["matched"] else "no-match", got["next"],
                                    RULES))
        recent[f"{target}|{unit}"] = now_iso
    ctx.store.put(RECENT_KEY, recent)
    acc.clear()


def _imdb(doc):
    return next((i.value for i in getattr(doc, "ids", []) if getattr(i, "type", "") == "imdb" and i.value), None)


def _asdict(x):
    return None if x is None else {k: getattr(x, k) for k in x.__dataclass_fields__}


def _rules_of(searches, links) -> int:
    """The oldest rules among these searches and the links a search found; RULES when there is neither."""
    return min([s.rules or 0 for s in searches if s is not None and s.last]
               + [ln.rules or 0 for ln in links if ln.found.how == "search"], default=RULES)


def _items(target, doc, here=None):
    """A doc's backfill items (see backfill_targets), each with its target, unit and version file. here: the numbers of
    a show's files (scoring.of_files): its own search and its seasons' go by those."""
    out = []
    imdb = _imdb(doc)
    if hasattr(doc, "versions"):
        alive = sum(1 for l in doc.links if l.status == "alive")
        for v in doc.versions:
            score = v.redownload if v.redownload is not None else doc.summary.redownload
            out.append({"id": f"{target}|{v.file}", "kind": "movie", "title": doc.title, "year": doc.year,
                        "release": v.release or v.file, "made_from": _asdict(_made(v)), "search": _asdict(v.search),
                        "score": score, "alive_links": alive, "season": None, "episodes": (), "air_date": None,
                        "imdb": imdb, "covered": False, "rules": _rules_of([v.search], doc.links),
                        "_where": [target, "", "movie", v.file]})
        return out
    also = _also(target, doc)
    real = [s.number for s in doc.seasons if s.number > 0 and any(e.on_nas or not e.missing for e in s.episodes)]
    if len(real) > 1 and any(e.on_nas for s in doc.seasons for e in s.episodes):
        whole = [ln for ln in doc.links if ln.kind in WHOLE_KINDS]
        out.append({"id": f"{target}|{WHOLE}", "kind": "show", "title": doc.title, "year": None, "version": doc.edition,
                    "also": also, "release": "", "made_from": None, "search": None, "score": (here or {}).get(None, doc.summary.redownload),
                    "alive_links": sum(ln.status == "alive" for ln in whole), "season": None, "last_season": max(real),
                    "episodes": (), "air_date": None, "imdb": imdb, "covered": False, "rules": _rules_of([], whole),
                    "_where": [target, WHOLE, "show", ""]})
    for season in getattr(doc, "seasons", []):
        eps = [e for e in season.episodes if e.on_nas]
        episodes = eps + [e for e in season.episodes if _missing(e)]
        unit = f"S{season.number:02d}"
        if eps:                             # a season with no file has no unit: its episodes are asked for one by one
            states = [e.search for e in eps]
            state = None if any(x is None or not x.last for x in states) else min(states, key=lambda x: x.last)
            alive = sum(1 for l in doc.links if l.status == "alive" and l.kind not in WHOLE_KINDS and _covers(l, unit))
            out.append({"id": f"{target}|{unit}", "kind": "season", "title": doc.title, "year": None, "version": doc.edition,
                        "also": also,
                        "release": next((e.release for e in eps if e.release), ""), "made_from": None,
                        "search": _asdict(state), "score": (here or {}).get(season.number, season.redownload), "alive_links": alive, "season": season.number,
                        "episodes": (), "air_date": None, "imdb": imdb, "covered": False, "_where": [target, unit, "season", ""],
                        "rules": _rules_of(states, [l for l in doc.links if _covers(l, unit)])})
        for e in episodes:
            m = _EP_KEY.fullmatch(e.key)
            date = e.key if _DAY.fullmatch(e.key) else None
            if not m and not date:
                continue
            out.append({"id": f"{target}|{e.key}", "kind": "episode", "title": doc.title, "year": None, "version": doc.edition,
                        "also": also,
                        "release": e.release or e.file, "made_from": _asdict(_made(e)), "search": _asdict(e.search),
                        "score": season.redownload, "alive_links": 0, "season": int(m.group(1)) if m else None,
                        "episodes": _numbers_of(m), "air_date": date, "imdb": imdb, "covered": bool(e.covered_by),
                        "missing": not e.on_nas,
                        "rules": _rules_of([] if e.covered_by else [e.search], [l for l in doc.links if l.covers == e.key]),
                        "_where": [target, e.key, "episode", ""]})
    return out


def _target_of(path):
    from .constants import NFO_MOVIE, NFO_SHOW
    import os
    return os.path.dirname(path) if os.path.basename(path) in (NFO_MOVIE, NFO_SHOW) else path


RECENT_KEY = "nfo.search.recent"     # {"target|unit": searched at}: recorded, not yet in the .nfo
RECENT_HOLD_DAYS = 1
OWN_PREFIX = "nfo.search.own:"       # + target: the episodes asked for by themselves since their season's last search
OPEN_PREFIX = "nfo.search.open:"     # + target|unit (a film: its file): what its last search left open (left_open)
OPEN_MAX = 40
SHOW_PREFIX = "nfo.search.show:"     # + target: the last search for the whole show {"last", "result", "next", "rules"}


def _last_of(doc, unit):
    """The .nfo's <search> last for a recorded unit ("" = every version of a movie), or None."""
    if hasattr(doc, "versions"):
        lasts = [_when(v.search.last) for v in doc.versions if v.search and v.search.last]
    else:
        lasts = [_when(e.search.last) for x in getattr(doc, "seasons", []) for e in x.episodes
                 if e.key == unit and e.search and e.search.last]
    lasts = [t for t in lasts if t is not None]
    return max(lasts) if lasts else None


def _record_units(it, doc):
    target, unit, kind, _ = it["_where"]
    if kind == "season":
        season = next((x for x in getattr(doc, "seasons", []) if f"S{x.number:02d}" == unit), None)
        return [e.key for e in season.episodes if e.on_nas] if season else []
    return [unit]


def _unsafe(doc, season, score) -> bool:
    """Is a season still under SAFE_SCORE now that every link it has is checked?"""
    links = [ln for ln in doc.links if _covers(ln, f"S{season.number:02d}")]
    return score is not None and score < SAFE_SCORE \
        and bool(links) and all(ln.checks for ln in links)


def _by_steps(ctx, target, doc, items, waits, now, here) -> list:
    """A show's items, a step at a time: the whole show, then its seasons, then its episodes (the owner, 12-23).
    While a step is due, out or not yet written (waits(item)), the smaller ones under it are left out, since a pack may
    cover them. An episode's own search is told apart from its season's, which is recorded on every episode and says
    nothing about their own releases (12-23: they would wait 30 days with it): it is asked once by itself after that,
    when no link covers it or its season isn't safe (here: scoring.of_files, for the files that are here)."""
    if hasattr(doc, "versions"):
        return items
    said = ctx.store.get(SHOW_PREFIX + target) or {}
    items = [dict(it, search=said, rules=min(it["rules"], said.get("rules") or 0)) if it["kind"] == "show" and said else it
             for it in items]
    for it in items:
        if it["kind"] == "show" and (waits(it) or backfill_targets([it], now, 1)):
            return [it]
    season_of = {e.key: f"S{x.number:02d}" for x in doc.seasons for e in x.episodes}
    held = {it["_where"][1] for it in items if it["kind"] == "season" and (waits(it) or backfill_targets([it], now, 1))}
    unsafe = {f"S{x.number:02d}" for x in doc.seasons if _unsafe(doc, x, here[x.number])}
    own = set(ctx.store.get(OWN_PREFIX + target, []) or [])
    out = []
    for it in items:
        if it["kind"] == "episode" and (not it["covered"] or season_of.get(it["_where"][1]) in unsafe):
            if season_of.get(it["_where"][1]) in held:
                continue
            it = dict(it, covered=False)
            if it["_where"][1] not in own:
                it["search"] = None
        out.append(it)
    return out


def _log_waiting(ctx, waits, waiting, now):
    """Keep which shows wait for their ids (a scan that stops early doesn't reach them all), and log how many when
    that changes: at most once an hour, except when the first one waits or the last one stops."""
    said, told = waits.get("said") or 0, _when(waits.get("at") or "")
    if len(waiting) != said and (not waiting or not said or told is None or now - told >= datetime.timedelta(hours=1)):
        ctx.log(f"nfo: {len(waiting)} shows wait for their ids before they are searched" if waiting
                else "nfo: no show waits for its ids any more")
        said, told = len(waiting), now
    new = {"shows": sorted(waiting), "said": said, "at": told.isoformat(timespec="seconds") if told else ""}
    if new != waits and (waits or waiting):
        ctx.store.put(SHOWS_WAIT_KEY, new)


def _lacks(row) -> bool:
    """Whether the index says a show has missing episodes that no link covers."""
    m = json.loads(row.get("missing") or "{}")
    return m.get("n", 0) > m.get("linked", 0)


def _targets(ctx, now, flying=frozenset()):
    """Up to SEARCH_JOB_MAX backfill targets, reading docs never searched first (films, then shows: a show is whole
    only after its second pass; the hub, 12-23), then lowest redownload first; each target carries
    "where" = [target, unit, kind, file]. Each doc's items are judged once (linear in the library), and a
    unit searched in the last day whose result the .nfo doesn't show yet is left out, as is one whose job is
    still out (flying: their "where", as tuples). A show waits until its .nfo has ids (the hub, 12-22): its
    year, title and special version come with them. When only missing episodes are due, only their shows are read
    for an hour: there can be thousands, and each job would read the whole library. They are left out until
    SEARCH_MISSING_KEY is on."""
    from . import check, scoring
    idle = _when(ctx.store.get(SCAN_IDLE_KEY, "") or "")
    if idle is not None and now < idle:
        return []
    recent = {k: v for k, v in (ctx.store.get(RECENT_KEY, {}) or {}).items()
              if _when(v) is not None and now - _when(v) <= datetime.timedelta(days=RECENT_HOLD_DAYS)}
    rows = sorted(ctx.store.nfo_items() or [],
                  key=lambda r: (r.get("redownload") is not None, r.get("redownload") or 0, r.get("kind") != "movie",
                                 r.get("path") or ""))
    waits = ctx.store.get(SHOWS_WAIT_KEY, {}) or {}
    waiting = set(waits.get("shows") or ()) & {_target_of(r.get("path") or "") for r in rows}
    absent = ctx.store.get(SEARCH_MISSING_KEY, False) is True
    until = _when(ctx.store.get(MISSING_ONLY_KEY, "") or "")
    only = absent and until is not None and now < until
    rows = [r for r in rows if not only or _lacks(r)]
    items, chosen = {}, []
    for r in rows:
        target = _target_of(r.get("path") or "")
        try:
            doc = ctx.read(target)
        except Exception as e:
            ctx.log(f"nfo: backfill skipped {target}: {e}")
            continue
        if doc is None:
            continue
        if hasattr(doc, "seasons") and not doc.ids:
            waiting.add(target)
            continue
        waiting.discard(target)
        for key in [k for k in recent if k.split("|", 1)[0] == target]:
            last = _last_of(doc, key.split("|", 1)[1])
            if last is not None and last >= _when(recent[key]):
                del recent[key]                          # the writer has it
        own = []

        def waits_for(it):
            return tuple(it["_where"]) in flying or any(f"{target}|{u}" in recent for u in _record_units(it, doc))
        here = scoring.of_files(doc, ctx.store, target) if hasattr(doc, "seasons") else {}
        due = [it for it in _items(target, doc, here) if absent or not it.get("missing")]
        for it in _by_steps(ctx, target, doc, due, waits_for, now, here):
            if waits_for(it):
                continue
            items[it["id"]] = it
            own.append(it)
        chosen += [items[t["id"]] for t in backfill_targets(own, now, SEARCH_JOB_MAX)]
        if sum(only or not it.get("missing") for it in chosen) >= SEARCH_JOB_MAX:
            break                                   # what is missing on the NAS never comes before what is there
    else:
        if only and not chosen:
            ctx.store.put(MISSING_ONLY_KEY, "")     # the next scan looks at everything
        elif not only and any(it.get("missing") for it in chosen):
            ctx.store.put(MISSING_ONLY_KEY, check._iso(now + datetime.timedelta(seconds=SCAN_IDLE_S)))
    ctx.store.put(RECENT_KEY, recent)
    _log_waiting(ctx, waits, waiting, now)
    found = backfill_targets(chosen, now, SEARCH_JOB_MAX)
    # What is out, or not yet written, may ask for more: a film's shorter titles, the episodes no pack covered.
    fresh = any(now - _when(v) < datetime.timedelta(seconds=SCAN_IDLE_S) for v in recent.values())
    if not found and not only and not flying and not fresh:
        ctx.store.put(SCAN_IDLE_KEY, check._iso(now + datetime.timedelta(seconds=SCAN_IDLE_S)))
    for t in found:
        t["where"] = items[t["id"]]["_where"]
    return found


def _save_search(ctx, job, result, now, acc):
    if result.get("error"):
        ctx.log(f"nfo: the worker could not run search job {result.get('id')}: {result['error']}")
    by_query, tally = {}, {"units": Counter(), "refused": Counter()}
    for it in result.get("items") or []:
        if isinstance(it, dict):
            by_query.setdefault(it.get("query"), []).append(it)
    for query, units in (job.get("queries") or {}).items():
        try:
            _handle(ctx, query, by_query.get(query, []), units, now, False, acc, tally)
        except Exception as e:
            ctx.log(f"nfo: search results for {query!r} skipped: {e}")
    if by_query:
        ctx.log(_job_line(result.get("id"), result["items"], tally))


def _live(ctx, now, acc):
    """The Mac's live results: each handled once; one that fails goes to the back, dropped after SAVE_TRIES
    (those pages may have cost a bot check, so a failure is tried again rather than lost at once)."""
    from . import check
    failed = []
    for lr in take_live_results(ctx.store):
        try:
            rows = [{"query": lr.get("query"), "site": lr.get("site"), "error": "", "results": lr.get("results") or []}]
            _handle(ctx, lr.get("query"), rows, [list(u) + [""] * (4 - len(u)) for u in lr.get("units") or []],
                    now, True, acc)
        except Exception as e:
            lr["tries"] = int(lr.get("tries") or 0) + 1
            if lr["tries"] < check.SAVE_TRIES:
                ctx.log(f"nfo: the live result for {lr.get('query')!r} failed ({e}); trying again next tick")
                failed.append(lr)
            else:
                ctx.log(f"nfo: the live result for {lr.get('query')!r} failed {lr['tries']} times ({e}); dropped")
    if failed:
        with _LIVE_LOCK:
            ctx.store.put(LIVE_RESULTS_KEY, (ctx.store.get(LIVE_RESULTS_KEY, []) or []) + failed)


def _flying(jobs) -> frozenset:
    """The rows every job still out asks for, as tuples."""
    return frozenset(tuple(w) for j in jobs.values() if not j.get("saved") for ws in (j.get("queries") or {}).values() for w in ws)


def _by_hand(target, doc, unit, left):
    """The items of a title the owner wants more links for, each due whatever it has: its copies; a show whole, by
    season and by the episodes no link covers. One that is missing on the NAS only when it is the one he names."""
    from .levers import about
    out = []
    for it in _items(target, doc):
        where = it["_where"][1]
        if (left is not None and it["id"] not in left) or it.get("missing") and where != unit \
                or it["covered"] and where != unit or unit and not (where == unit or unit != "all" and it["kind"] == "episode" and about(where, unit)):
            continue
        out.append(dict(it, search=None, score=None, alive_links=0, covered=False, missing=False))
    return out


def _send_asked(ctx, jobs, now) -> None:
    """What the owner asked for by hand, ahead of everything: one title a job, and one such job at a time."""
    from . import check, levers
    if any(jid.startswith(levers.NOW) and not j.get("saved") for jid, j in jobs.items()):
        return
    for ask in levers.asked(ctx, "find"):
        try:
            doc = ctx.read(ask["target"])
        except Exception as e:
            ctx.log(f"nfo: the search asked for {ask['target']} is dropped: {e}")
            doc = None
        flying = _flying(jobs)
        items = {it["id"]: it for it in (_by_hand(ask["target"], doc, ask["unit"], ask.get("left")) if doc is not None else [])
                 if tuple(it["_where"]) not in flying}
        targets = [dict(t, where=items[t["id"]]["_where"]) for t in backfill_targets(list(items.values()), now, len(items))]
        asked = _send(ctx, jobs, by_name(targets), now, levers.NOW + "srch")
        levers.answered(ctx, "find", ask, [t["id"] for t in targets if not all(query_for(x) in asked for x in by_name([t]))])
        if asked:
            return


def _send_next(ctx, jobs, now) -> bool:
    """One more search job to the worker, of targets no job still out asks for. False when there is nothing to ask."""
    flying = _flying(jobs)
    targets = _short_targets(ctx, now, flying)
    return bool(_send(ctx, jobs, by_name(targets + _targets(ctx, now, flying)), now, "srch"))


def _send(ctx, jobs, targets, now, prefix) -> set:
    """The first job these targets make, sent and on record: the queries it asks."""
    from . import check
    built = search_jobs(targets, lambda: check.new_job_id(prefix))
    if not built:
        return set()
    job = built[0]
    asked = {it["query"] for it in job["items"]}
    queries = {}
    for t in targets:
        q = query_for(t)
        if q in asked and t["where"] not in queries.setdefault(q, []):
            queries[q].append(t["where"])
    check.put_job(ctx, job)
    jobs[job["id"]] = {"at": check._iso(now), "queries": queries}
    ctx.store.put(SEARCH_JOBS_KEY, jobs)
    waiting = ctx.store.get(SHORT_KEY, {}) or {}
    for t in targets:
        if t.get("short") in waiting and query_for(t) in asked:
            waiting[t["short"]]["asked"].append(query_for(t))
    ctx.store.put(SHORT_KEY, waiting)
    return asked


def tick(ctx) -> float:
    from . import check
    if ctx.streaming():
        return check.STREAM_WAIT_S
    now = check.now_of(ctx)
    jobs = ctx.store.get(SEARCH_JOBS_KEY, {}) or {}
    acc, back = {}, False
    for jid, job in list(jobs.items()):
        if job.get("saved"):
            continue
        result = check.fetch_result(ctx, jid)
        if result is None:
            continue
        if check.save_tried(ctx, jid, job, lambda: _save_search(ctx, job, result, now, acc)):
            check.result_saved(ctx, now)
            back = True
        ctx.store.put(SEARCH_JOBS_KEY, jobs)
    check.finish_saved(ctx, SEARCH_JOBS_KEY, jobs)
    _live(ctx, now, acc)
    _flush(ctx, acc, now)
    if check.drop_stale_and_watch(ctx, SEARCH_JOBS_KEY, jobs, now):
        ctx.store.put(SEARCH_JOBS_KEY, jobs)
    _send_asked(ctx, jobs, now)
    # Filled up when a job is back, or none is out: with jobs out and none back, the library was just read for them.
    if back or all(j.get("saved") for j in jobs.values()):
        while sum(1 for j in jobs.values() if not j.get("saved")) < SEARCH_JOBS_OUT and _send_next(ctx, jobs, now):
            pass
    return SEARCH_BACK_S if any(not j.get("saved") for j in jobs.values()) else SEARCH_TICK_S


def run(ctx, sleep=None, tick_fn=None) -> None:
    from . import check, levers
    check.run(ctx, sleep=sleep or levers.sleeper("find"), tick=tick_fn or tick)
