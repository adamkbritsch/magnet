"""What a folder in a Movies library holds: one film, several, film folders, or nothing. The one answer for the
.nfo writer and the organizer. Folder listings and names only, and Plex's word for a file where the caller has it."""
import os
import re
from dataclasses import dataclass

from .constants import VIDEO_EXTS, is_extra_video, is_extras_dir, is_hidden
from .release import parse_release


@dataclass(frozen=True)
class Folder:
    kind: str                   # "film", "several", "collection" (it holds a folder with videos) or "empty"
    groups: tuple = ()          # its own videos' paths, a tuple for each film
    subfolders: tuple = ()      # the folders in it that hold videos


def film_key(name):
    """(title, year) from a file's name, the title in plain lower-case words."""
    r = parse_release(name)
    return re.sub(r"[^a-z0-9]+", " ", (r.title or "").lower()).strip(), r.year


def is_film_video(name):
    return name.lower().endswith(VIDEO_EXTS) and not is_extra_video(name) and not is_hidden(name)


def _alike(a, b):
    return a[0] == b[0] and (a[1] == b[1] or not a[1] or not b[1])


def film_groups(paths, plex_key=None):
    """The videos, a tuple for each film, in name order. Plex's key for a file decides (plex_key(path), None for a
    file it does not know). The others go by name: with the one film of that name and year, where a missing year
    fits any; a name that fits two films is a film of its own."""
    groups = []                                             # [the film's Plex key, {its names' keys}, [its paths]]
    named = []
    for p in sorted(paths):
        key, name = plex_key(p) if plex_key else None, film_key(os.path.basename(p))
        if not key:
            named.append((p, name))
            continue
        same = next((g for g in groups if g[0] == key), None)
        if same is None:
            groups.append(same := [key, set(), []])
        same[1].add(name)
        same[2].append(p)
    for p, name in sorted(named, key=lambda x: x[1][1] is None):      # those with a year first
        fits = [g for g in groups if any(_alike(name, k) for k in g[1])]
        if len(fits) != 1:
            groups.append(fit := [None, set(), []])
        else:
            fit = fits[0]
        fit[1].add(name)
        fit[2].append(p)
    return sorted(tuple(sorted(g[2])) for g in groups)


def _holds_videos(folder):
    for _, dirs, files in os.walk(folder):
        dirs[:] = [d for d in dirs if not d.startswith(".") and not is_extras_dir(d)]
        if any(is_film_video(f) for f in files):
            return True
    return False


def classify(host_dir, plex_key=None):
    """Raises OSError for a folder that can't be listed: that is not an empty one."""
    with os.scandir(host_dir) as it:
        entries = sorted(it, key=lambda e: e.name)
    groups = film_groups([e.path for e in entries if e.is_file() and is_film_video(e.name)], plex_key)
    inside = tuple(e.path for e in entries if e.is_dir() and not e.name.startswith(".")
                   and not is_extras_dir(e.name) and _holds_videos(e.path))
    kind = "collection" if inside else "empty" if not groups else "film" if len(groups) == 1 else "several"
    return Folder(kind, tuple(groups), inside)


def film_state(host_dir, plex_key=None):
    try:
        return classify(host_dir, plex_key).kind
    except OSError:
        return "empty"
