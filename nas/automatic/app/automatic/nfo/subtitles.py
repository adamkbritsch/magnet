"""What lies beside a video and is named after it: subtitles, pictures, a release's .nfo."""
import os
import re
import unicodedata

from .constants import NOT_SIDECAR_PREFIXES, NOT_SIDECAR_SUFFIXES, SIDECAR_SEPS

# One line for each track. A track whose language nobody wrote down says "id: --".
_IDX_TRACK = re.compile(rb"(?mi)^\s*id:[^\r\n]*\bindex:")


def idx_tracks(path):
    """How many subtitle tracks an .idx file lists. Plex keeps only one of several after any change to the folder
    they are in: even another file there is enough."""
    with open(path, "rb") as f:
        return len(_IDX_TRACK.findall(f.read()))


UNREAD = "could not be read, so it may hold several subtitle tracks"


def idx_trouble(folder):
    """What keeps the files of this folder on disk as they are, or "": an .idx of several tracks, or one that
    cannot be read."""
    try:
        names = sorted(os.listdir(folder))
    except OSError:
        return "its folder could not be read"
    for n in names:
        path = os.path.join(folder, n)
        if n.startswith(".") or not n.lower().endswith(".idx") or os.path.isdir(path):
            continue
        try:
            if idx_tracks(path) > 1:
                return f"{n} holds several subtitle tracks"
        except OSError:
            return f"{n} {UNREAD}"
    return ""


def _fold(name):
    return unicodedata.normalize("NFC", name).casefold()


def sidecars(videos, others):
    """{video: [the other files named after it]}: after the longest video name each begins with."""
    stems, out = {}, {}
    for v in videos:
        stems.setdefault(_fold(os.path.splitext(v)[0]), v)
    for n in others:
        if n.startswith(NOT_SIDECAR_PREFIXES) or n.lower().endswith(NOT_SIDECAR_SUFFIXES):
            continue
        name = _fold(n)
        ends = (i for i in range(len(name) - 1, 0, -1) if name[i] in SIDECAR_SEPS)
        stem = next((name[:i] for i in ends if name[:i] in stems), None)
        if stem:
            out.setdefault(stems[stem], []).append(n)
    return out


def renamed(sidecar, video, new):
    """A sidecar's name once its video is called `new`: what follows the video's name in it stays."""
    rest = len(_fold(sidecar)) - len(_fold(os.path.splitext(video)[0]))
    return os.path.splitext(new)[0] + sidecar[-rest:]
