"""The master plan's I2 types, shared by the writer (W1) and the link checks and search (W4)."""
from dataclasses import dataclass


@dataclass(frozen=True)
class Candidate:
    """One search result for a movie version, a season or an episode."""
    name: str
    infohash: str
    magnet: str | None
    seeders: int
    leechers: int
    size: int | None          # bytes
    page: str | None          # the result's detail page
    site: str
    size_tol: int = 0         # bytes: a site that shows rounded sizes sends half a unit of its last digit
    confirmed: int = 0        # trackers a check saw a seeder on (the Alive rule's second tracker)


@dataclass(frozen=True)
class Check:
    """One look at a link's swarm."""
    at: str                   # ISO time
    seeders: int
    leechers: int
    completed: int
    trackers: int             # trackers that answered
    method: str               # scrape | qb | metadata
    confirmed: int            # answering trackers that reported 1+ seeder


@dataclass(frozen=True)
class ScoredLink:
    """A link as the re-download score sees it."""
    id: str
    covers: frozenset         # unit keys
    odds: float
    dep_key: str              # links sharing this fail together (same group, else same size)
    of: str = ""              # the link this is a part of: its parts live and die together (the likeliest last)
