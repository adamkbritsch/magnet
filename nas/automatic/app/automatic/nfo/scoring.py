"""The re-download number of a .nfo (design 11b), from its links' odds. The hub's rules (12-22): a link that is
unconfirmed, or whose files nobody has read, counts half; one whose identity is unknown counts nothing, nor does
one whose name says no season or episode until its file list is read."""
from .constants import LOW_SCORE
from .doc import MovieDoc
from .evidence import learned_rules, link_evidence
from .match import match_detail, unconfirmed
from .release import parse_release
from .score import ScoredLink, dep_key, link_odds, redownload

KEYS_NAMED = 10


def number(units, links, seed):
    """score.redownload over {unit: ids of the links that cover it}. Units with the same links stand or fall
    together, so one of them is enough (a long show's draws are many)."""
    one = {}
    for unit, ids in units.items():
        one.setdefault(frozenset(ids), unit)
    return redownload(list(one.values()), [ScoredLink(k.id, k.covers & set(one.values()), k.odds, k.dep_key)
                                           for k in links], seed)


def _weight(doc, ln, unit, kind, file, store, target):
    """1, 0.5 or 0: how far this link counts for this movie version, season or episode."""
    from . import search
    from .check import META_FILES_PREFIX
    if ln.found.how == "original-download":
        return 1.0                          # the file on the NAS came from it
    got = search._unit(doc, unit, kind, file, target=target, store=store)
    if got is None:
        return 0.5
    stored = store.get(META_FILES_PREFIX + (ln.infohash or "").lower())
    how, states = match_detail(got[0], parse_release(ln.name or ""), stand_in=got[5], cand_name=ln.name,
                               evidence=link_evidence(ln), learned=learned_rules(store), nas_size=got[1],
                               cand_size=ln.size, season=got[6], cand_files=(stored or {}).get("files"))
    read = stored is not None
    if read:
        states.pop("coverage", None)        # the file list settled it (check._lacks_episodes)
    if how is None or "unknown" in (states.get("identity"), states.get("coverage")):
        return 0.0
    return 1.0 if read and not unconfirmed(states) else 0.5


def _odds(ln):
    return ln.odds if ln.odds is not None else link_odds(ln.checks, ln.checks[0].trackers if ln.checks else 0, None)


def _looked(doc, entries):
    return bool(doc.links or doc.history or any(e.search and e.search.last for e in entries))


def _named(keys):
    more = len(keys) - KEYS_NAMED
    return ", ".join(keys[:KEYS_NAMED]) + (f" and {more} more" if more > 0 else "")


def _reason(live, uncovered, score):
    if not live:
        return "no links"
    if uncovered:
        return "uncovered: " + _named(uncovered)
    if not any(ln.checks for ln in live):
        return "not checked yet"
    return "low odds" if score < LOW_SCORE else ""


def rate(doc, store, target=""):
    """Fill the numbers of a doc that derive() just went over. Returns why the lowest one is low, for the weak
    list ("" when it is not). Nothing looked for yet: no numbers, for that is unknown, not zero."""
    from . import search
    live = {ln.id: ln for ln in doc.links if ln.status != "abandoned"}
    seed = f"{doc.title} ({doc.year})"      # the same after a move or a rename

    def scored(weights, covers):
        return [ScoredLink(i, frozenset(covers[i]), _odds(live[i]) * w,
                           dep_key(parse_release(live[i].name or "").group, live[i].size, live[i].infohash))
                for i, w in weights.items() if w > 0]
    if isinstance(doc, MovieDoc):
        if not _looked(doc, doc.versions):
            return ""
        lowest = None
        for v in doc.versions:
            weights = {i: _weight(doc, live[i], "", "movie", v.file, store, target) for i in v.covered_by.split()}
            links = scored(weights, {i: {v.file} for i in weights})
            v.redownload = number({v.file: [k.id for k in links]}, links, seed)
            if lowest is None or v.redownload < lowest[0].redownload:
                lowest = (v, links)
        if lowest is None:
            return ""
        v, links = lowest
        doc.summary.redownload = v.redownload
        why = _reason(live.values(), [] if links else [v.file], v.redownload)
        stand_in = links and all(live[k.id].match == "stand-in" for k in links)
        return f"{why} (stand-in)" if why and stand_in else why

    entries = [e for s in doc.seasons for e in s.episodes]
    if not _looked(doc, entries):
        return ""
    units, covers, least, uncovered, seasons = {}, {}, {}, [], []
    for s in doc.seasons:
        counted = [e for e in s.episodes if e.on_nas or e.missing != "unconfirmed"]
        mine = {f"{e.key}|{e.file}": e.covered_by.split() for e in counted}
        unit = f"S{s.number:02d}"
        held = {}
        for e in counted:
            for i in e.covered_by.split():
                held.setdefault(i, []).append(e.key)
        # A pack is judged against the season, a link for single episodes against those.
        weights = {i: _weight(doc, live[i], unit, "season", None, store, target) if search._covers(live[i], unit)
                   else min(_weight(doc, live[i], key, "episode", None, store, target) for key in keys)
                   for i, keys in sorted(held.items())}
        mine = {u: [i for i in ids if weights[i] > 0] for u, ids in mine.items()}
        for u, ids in mine.items():
            for i in ids:
                covers.setdefault(i, set()).add(u)
        for i, w in weights.items():
            least[i] = min(least.get(i, 1.0), w) if w > 0 else least.get(i, 1.0)
        uncovered += [e.key for e in counted if not mine[f"{e.key}|{e.file}"]]
        s.redownload = number(mine, scored(weights, covers), f"{seed}:S{s.number}") if counted else None
        if counted:
            seasons.append((s.redownload, sum(map(bool, mine.values())) / len(mine), s))
        units.update(mine)
    if not units:
        return ""
    doc.summary.redownload = number(units, scored({i: w for i, w in least.items() if i in covers}, covers), seed)
    weakest = min(seasons, key=lambda x: x[:2])[2]
    doc.summary.weakest = "Specials" if weakest.number == 0 else weakest.folder
    why = _reason(live.values(), uncovered, doc.summary.redownload)
    return f"{why}; weakest: {doc.summary.weakest}" if why else ""
