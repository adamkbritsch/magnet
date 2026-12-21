"""Shared values for the .nfo work. Every workstream imports these; none re-types them."""

# I5 (the master plan's table).
MAX_LINKS = 5                 # links kept per movie version or season
LOW_SCORE = 60                # a re-download score below this is weak and gets a search
CHECK_EVERY_DAYS = 7          # how often each link is checked
DEAD_CHECKS = 4               # zero-seeder checks in a row before a link is abandoned
METADATA_TIMEOUT_S = 300      # how long the metadata check waits before calling a link dead
RECHECK_MONTHS = 6            # how long an abandoned link is still looked at
REVIVE_SEEDERS = 2            # seeders an abandoned link needs ...
REVIVE_CHECKS = 2             # ... on this many checks in a row to come back
ALIVE_MIN_SEEDERS = 2         # seeders that make a link alive on their own
RENAME_GUARD_MAX = 50         # renames per run at most
CHECK_CATEGORY = "magnet-check"   # the seedbox category the metadata check uses

# W1's own.
NFO_MOVIE = "movie.nfo"
NFO_SHOW = "tvshow.nfo"
SCHEMA_VERSION = 1
CHECKS_KEPT = 8               # checks kept per link in the .nfo (the service DB keeps them all)
VIDEO_EXTS = (".mkv", ".mp4", ".avi", ".m4v", ".mov", ".wmv")
