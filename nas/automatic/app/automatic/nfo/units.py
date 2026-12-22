"""Unit keys and the `covers` grammar of the .nfo schema (I1).

A key names one video file: S01E01, S01E100, S01E02-E03 (a multi-episode file) or YYYY-MM-DD
(a daily show). A movie version's key is "". A link's `covers` is a comma-separated list of
S01, S01-S05, S02E03, S02E03-E05, S00E01 and YYYY-MM-DD; an empty one covers a movie version."""
import re

KEY = re.compile(r'^S(\d{1,2})E(\d{2,3})(?:-E(\d{2,3}))?$')
DATE = re.compile(r'^\d{4}-\d{2}-\d{2}$')
SEASONS = re.compile(r'^S(\d{1,2})(?:-S(\d{1,2}))?$')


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
