"""Shared values for the .nfo work. Every workstream imports these; none re-types them."""
import re

# I5 (the master plan's table).
MAX_LINKS = 5                 # links kept per movie version or season
LOW_SCORE = 60                # a re-download score below this is weak and gets a search
SAFE_SCORE = 90               # a score this high is safe: under it, a season's episodes are searched one by one too
CHECK_EVERY_DAYS = 7          # how often each link is checked
DEAD_CHECKS = 4               # zero-seeder checks in a row before a link is abandoned
METADATA_TIMEOUT_S = 300      # how long the metadata check waits before calling a link dead
RECHECK_MONTHS = 6            # how long an abandoned link is still looked at
REVIVE_SEEDERS = 2            # seeders an abandoned link needs ...
REVIVE_CHECKS = 2             # ... on this many checks in a row to come back
ALIVE_MIN_SEEDERS = 2         # seeders that make a link alive on their own
RENAME_GUARD_MAX = 50         # renames per run at most
AUTOMATIC, OWNER = "rename", "owner"    # who asked for a file's new name: the service for a new film, or the owner
CHECK_CATEGORY = "magnet-check"   # the seedbox category the metadata check uses
WORKER_ROOT = "/seedbox/downloads/.magnet-worker"   # the seedbox worker's job and result files

# W1's own.
NFO_MOVIE = "movie.nfo"
NFO_SHOW = "tvshow.nfo"
SCHEMA_VERSION = 1
CHECKS_KEPT = 8               # checks kept per link in the .nfo (the service DB keeps them all)
VIDEO_EXTS = (".mkv", ".mp4", ".avi", ".m4v", ".mov", ".wmv")
# Plex's extras folders (and the sample folders torrents carry): their videos belong to the film
# (or show) folder around them. The sorter, the writer, the hooks and the sweep share these.
EXTRAS_DIRS = frozenset({"behind the scenes", "deleted scenes", "featurettes", "featurette", "interviews",
                         "scenes", "shorts", "trailers", "other", "extras", "bonus", "samples", "sample"})
# A folder whose name ends in "Extras" ("Book 1b - Extras"); never a season pack "S01 + Extras (1080p
# ...)", which holds the season's episodes beside them (12-22).
EXTRAS_WORD = re.compile(r"(?i)(?:^|[^a-z])extras\s*$")
SAMPLE = re.compile(r"(?i)(?:^|[^a-z])sample(?:[^a-z]|$)")


def is_extras_dir(name):
    """An extras folder: one of Plex's names, or a folder whose name ends in "Extras"."""
    return name.lower() in EXTRAS_DIRS or bool(EXTRAS_WORD.search(name))
# Plex's "-featurette" style name endings, and the bare extra names (Trailer.mkv).
EXTRA_NAME = re.compile(r"(?i)-(?:behindthescenes|deleted|featurette|interview|scene|short|trailer|other)$")
EXTRA_WORDS = frozenset({"trailer", "teaser", "sample", "featurette"})


def is_hidden(name):
    """A hidden file: a Mac's "._" metadata twin on an SMB share carries the video's own name and
    extension, and is never a video (12-22: 412 on the NAS)."""
    return name.replace("\\", "/").rsplit("/", 1)[-1].startswith(".")


def is_extra_video(name):
    """A sample, or an extra named by its ending (-trailer) or by itself (Trailer.mkv): never a
    film's version."""
    base = name.replace("\\", "/").rsplit("/", 1)[-1]
    stem = base.rsplit(".", 1)[0] if "." in base else base
    return bool(SAMPLE.search(base) or EXTRA_NAME.search(stem) or stem.lower() in EXTRA_WORDS)


# ---- the organizer (organize_plan.py, organize_run.py) ------------------------------------------
# Why a film stays where it is, the first that applies.
HOLD_REASONS = ("visionary-master", "visionary-busy", "recent", "two-track-idx", "unidentified", "year-mismatch",
                "name-shared", "folder-taken", "target-exists", "other-volume", "same-name-parent", "changed", "gone",
                "mkdir-failed", "interrupted")
SETTLE_S = 15 * 60                      # a file that changed since may still be being written
SIDECAR_SEPS = (".", "-", " ")          # what follows a video's name in its sidecar's
NOT_SIDECAR_PREFIXES = ("._", ".plexify-", ".magnet-moving-")
NOT_SIDECAR_SUFFIXES = (".part", ".tmp", ".magnet-tmp", ".ug-tmp")
ORGANIZE_BATCH_MAX = RENAME_GUARD_MAX   # films moved before Plex is checked
ORGANIZE_CHECK_WAIT_S, ORGANIZE_CHECK_POLL_S = 1800, 30
