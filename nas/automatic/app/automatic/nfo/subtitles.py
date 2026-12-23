"""Subtitles that lie beside a video."""
import re

# One line for each track. A track whose language nobody wrote down says "id: --".
_IDX_TRACK = re.compile(rb"(?mi)^\s*id:[^\r\n]*\bindex:")


def idx_tracks(path):
    """How many subtitle tracks an .idx file lists. Plex keeps only one of several after any change to the folder
    they are in: even another file there is enough."""
    with open(path, "rb") as f:
        return len(_IDX_TRACK.findall(f.read()))
