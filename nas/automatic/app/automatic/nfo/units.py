"""Unit keys and the `covers` grammar of the .nfo schema (I1).

A key names one video file: S01E01, S01E100, S01E02-E03 (a multi-episode file) or YYYY-MM-DD
(a daily show). A movie version's key is "". A link's `covers` is a comma-separated list of
S01, S01-S05, S02E03, S02E03-E05, S00E01 and YYYY-MM-DD; an empty one covers a movie version."""
import re

KEY = re.compile(r'^S(\d{1,2})E(\d{2,3})(?:-E(\d{2,3}))?$')
DATE = re.compile(r'^\d{4}-\d{2}-\d{2}$')
SEASONS = re.compile(r'^S(\d{1,2})(?:-S(\d{1,2}))?$')
WHOLE_KINDS = ("multi-season", "complete-series")       # links for a whole show, beside each season's


def episode_key(season, episodes, air_date):
    if air_date:
        return air_date
    key = f"S{season:02d}E{episodes[0]:02d}"
    if len(episodes) > 1:
        key += f"-E{episodes[-1]:02d}"
    return key


def key_parts(key):
    """(season, episodes, air_date); a range key lists every episode in it."""
    if DATE.match(key):
        return None, (), key
    m = KEY.match(key)
    if not m:
        raise ValueError(f"not a unit key: {key!r}")
    first = int(m.group(2))
    last = int(m.group(3)) if m.group(3) else first
    return int(m.group(1)), tuple(range(first, last + 1)), None


def usable(link):
    """May this link be downloaded now? Alive or not checked yet, and not one the owner removed."""
    return link.status in ("alive", "unchecked") and not link.removed


def awaits_check(link):
    """Back among the live links, so its earlier checks count for nothing until it is checked again."""
    return link.status == "unchecked" and any(c.trackers >= 1 for c in link.checks)


def chosen_units(link):
    return [u.strip() for u in link.chosen.split(",") if u.strip()]


def list_of(doc, link):
    """The one list of a title's links this one is in: "" for a film's, "all" for the whole show or several seasons, a
    season, or an episode's key. A season with a loose episode of another one is the season's."""
    if hasattr(doc, "versions"):
        return ""
    parts = [p.strip() for p in (link.covers or "").split(",") if p.strip()]
    seasons = {n for m in map(SEASONS.match, parts) if m for n in range(int(m.group(1)), int(m.group(2) or m.group(1)) + 1)}
    if link.kind not in WHOLE_KINDS and not seasons:
        if len(parts) == 1:
            return parts[0]
        seasons = {int(m.group(1)) if m else None for m in map(KEY.match, parts)}
    return "all" if link.kind in WHOLE_KINDS or len(seasons) != 1 or None in seasons else f"S{min(seasons):02d}"


def owners(doc, unit, file=""):
    """The usable links the owner wants for a unit, the first one first; no rule judges them, and Magnet's own order comes
    after them. The narrowest comes first: one copy (file) before the film, an episode before its season before the whole
    show, those only where the link holds it; in each, what the owner picked by itself before the order they gave that list. unit:
    the .nfo's episode key, S01, all, or "" for a film."""
    links = [ln for ln in doc.links if usable(ln)]
    placed = sorted((ln for ln in links if ln.place), key=lambda ln: ln.place)
    if not unit:
        own = next((v.chosen for v in doc.versions if file and v.file == file), "")
        out = [ln for ln in links if own and ln.infohash == own] + [ln for ln in links if "movie" in chosen_units(ln)] + placed
    else:
        out = [ln for step in dict.fromkeys((unit, unit[:3] if KEY.match(unit) else unit, "all"))
               for ln in [ln for ln in links if step in chosen_units(ln)] + [ln for ln in placed if list_of(doc, ln) == step]
               if step == unit or holds(ln.covers, unit)]
    return list({id(ln): ln for ln in out}.values())


def chosen_for(doc, unit, file=""):
    """The link that counts as the owner's choice for a unit, or None."""
    return next(iter(owners(doc, unit, file)), None)


def is_chosen(doc, link):
    """Is it the owner's choice for anything, or in their order, dead or alive?"""
    return bool(link.chosen or link.place) or any(v.chosen and v.chosen == link.infohash for v in getattr(doc, "versions", []))


def holds(spec, unit):
    """Does a link that covers `spec` hold this season (whole, or its file list says which) or episode?"""
    m = SEASONS.match(unit)
    if not m:
        return covers(spec, unit)
    n = int(m.group(1))
    return any((s := SEASONS.match(p.strip())) and int(s.group(1)) <= n <= int(s.group(2) or s.group(1))
               for p in (spec or "").split(","))


def _holds(part, season, episode):
    m = SEASONS.match(part)
    if m:
        lo = int(m.group(1))
        hi = int(m.group(2)) if m.group(2) else lo
        return lo <= season <= hi
    m = KEY.match(part)
    if m:
        first = int(m.group(2))
        last = int(m.group(3)) if m.group(3) else first
        return int(m.group(1)) == season and first <= episode <= last
    return False


def covers(spec, key):
    """Whether the parts of `spec` together hold every episode of `key`."""
    parts = [p.strip() for p in (spec or "").split(",") if p.strip()]
    if not key:
        return not parts
    if not parts:
        return False
    season, episodes, air_date = key_parts(key)
    if air_date:
        return air_date in parts
    return all(any(_holds(p, season, e) for p in parts) for e in episodes)
