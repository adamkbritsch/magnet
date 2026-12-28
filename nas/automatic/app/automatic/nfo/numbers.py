"""A film whose match was changed in Plex: its .nfo keeps the number it had, and the links that were found with it. The owner is told."""
import os

from ..decider.ask import notice
from .writer import attention_clear

NOTICE = "nfo-other-film"
KINDS = ("imdb", "tmdb", "tvdb")        # the first one both have counts: the others' entries are joined and split more often
NAMED = 3


def _kinds(ids):
    got = {}
    for kind, number in sorted(i.split("://", 1) for i in ids if "://" in i):
        got.setdefault(kind, []).append(number)
    return got


def _differ(plexs, ours):
    """(Plex's number, the .nfo's), or None when they agree or can't be compared. The .nfo has two of a kind when two cuts in its folder
    each have an entry of their own: Plex's may be either."""
    plexs, ours = _kinds(plexs), _kinds(ours)
    kind = next((k for k in KINDS if k in plexs and k in ours), None)
    if kind is None or set(plexs[kind]) & set(ours[kind]):
        return None
    return tuple(f"{kind} {', '.join(ids[kind])}" for ids in (plexs, ours))


def other_films(store, films, clock):
    """films: [(folder, what Plex calls the film there, its numbers in Plex)], every one of them. One notice names those whose .nfo has
    another number; it goes when there is none."""
    found = sorted((os.path.basename(folder), name, *two) for folder, name, ids in films if (two := _differ(ids, store.nfo_ids(folder))))
    if not found:
        return attention_clear(store, NOTICE)
    lines = [f"{folder}: Plex says {name}, {plexs}, and its .nfo says {ours}." for folder, name, plexs, ours in found[:NAMED]]
    more = [f"And {len(found) - NAMED} more."] if len(found) > NAMED else []
    notice(store, NOTICE, "Plex and a film's .nfo don't agree" if len(found) == 1 else f"Plex and {len(found)} films' .nfo files don't agree",
           " ".join([*lines, *more, "Magnet keeps the .nfo's number and its links. If Plex is right, the .nfo needs Plex's number; "
                                       "if the .nfo is right, fix the match in Plex."]), clock)
