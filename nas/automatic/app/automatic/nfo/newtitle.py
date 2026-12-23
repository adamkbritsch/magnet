"""W4: links for a title the library has never had (L4 step 8).

The matcher compares a release with the copy on the NAS. A new title has none, so the least copy worth having stands
in for it: 1080p from WEB-DL or better, the original language, the usual cut, a regular frame rate. What the matcher
never takes for a film in the library (cinema copies, burned-in subtitles, 3D, upscales, fan cuts) it doesn't take
here either. On top of that come a size limit, a floor for the running time, and the order below.

What can't be told from a name is kept and counts half, as everywhere, except who the title is: with no copy whose
length or ids could settle it, a release that may be another film or show is refused."""
import re
from dataclasses import dataclass

from .constants import MAX_LINKS
from .match import HEALTHY_SEEDERS, _hdr, alive, match_detail, unconfirmed
from .names import cuts_of, dubbed
from .release import Release, parse_release
from .score import ScoredLink, dep_key, link_odds, redownload
from .search import _group, _names_unit

# What comes first: (resolution, source, people sharing it at least). A release's place is the first line it fits; one
# that fits none is refused. Within a line: English subtitles in the name when the audio isn't English, what the name
# says for sure, enough people sharing, Dolby Vision, HDR10, SDR, and an IMAX version (the same film, a taller picture).
ORDER = {
    "movie": (("2160p", "WEB-DL", 0), ("2160p", "REMUX", 0), ("2160p", "BluRay", 0), ("1080p", "", 0)),
    "show": (("2160p", "WEB-DL", HEALTHY_SEEDERS), ("1080p", "", 0), ("2160p", "WEB-DL", 0), ("2160p", "BluRay", 0)),
}
GB = 10 ** 9
MOST = {"movie": 60 * GB, "show": 100 * GB}         # a film, and one season of a show (L4 section 7)
ENGLISH_SUBS = re.compile(r"(?i)(?<![a-z])(?:e|eng|english|m|multi)[\s._-]?sub(?:s|titles?|bed)?(?![a-z])")
LEAST_MBPS = {"2160p": 7, "1080p": 2}               # nine in ten of the library's own WEB-DLs are above these


@dataclass(frozen=True)
class Title:
    kind: str                       # movie | show
    title: str
    year: int | None
    language: str = "en"            # the original one (ISO 639-1)
    seconds: int | None = None      # the film's running time, or one episode's
    seasons: tuple = ()             # a show's: ((number, episodes), ...), every season that must be there
    imdb: str = ""
    also: str = ""                  # a show's second name
    country: str = ""
    shared: bool | None = None      # another show has this title too; None: nobody has looked (search.look_up_title)


def targets(title: Title) -> list[dict]:
    """What to ask the sites for, as search.by_name and search.search_jobs take it: a film in both resolutions, a
    show season by season."""
    base = {"kind": "movie", "title": title.title, "year": title.year, "imdb": title.imdb or None}
    if title.kind == "movie":
        return [dict(base, resolution=r) for r in ("2160p", "1080p")]
    return [dict(base, kind="season", season=n, also=title.also) for n, _ in title.seasons]


def _wanted(title, season, imax=False) -> Release:
    """The least copy worth having, as the matcher reads a copy on the NAS. imax: that version of a film."""
    return Release(title=title.title, year=title.year, edition="", resolution="1080p", source="WEB-DL", hdr="", dv=None,
                   codec=None, bitdepth=None, audio=None, channels=None, atmos=None, group=None,
                   specials=("IMAX",) if imax else (),
                   season=season, episodes=(), air_date=None, pack=None if season is None else "season-pack",
                   languages=(title.language,), shared_title=title.shared, also=title.also, country=title.country)


def _held(title, name, r) -> list:
    """The show's seasons a release's name says it holds; a complete series holds them all."""
    whole = r.pack == "complete-series"
    got = [(n, _names_unit(name, f"S{n:02d}")) for n, _ in title.seasons]
    return [n for n, holds in got if holds or (holds is None and whole)]


def _source(r) -> str:
    s = r.source or ""
    return "WEB-DL" if s.startswith("WEB") else "REMUX" if s.endswith("REMUX") else "BluRay" if s.endswith("BluRay") else s


def _judge(title, c, season):
    """(why it is refused or "", its place in the order, the matcher's states)."""
    r = parse_release(c.name)
    held = _held(title, c.name, r) if title.kind == "show" else []
    if title.kind == "show" and season not in held:
        return "season", None, {}
    seconds = title.seconds
    if held and seconds:
        seconds *= sum(count for n, count in title.seasons if n in held)
    imax = title.kind == "movie" and "imax" in cuts_of(r)[0]
    how, states = match_detail(_wanted(title, season, imax), r, cand_name=c.name, cand_size=c.size, cand_runtime=seconds)
    if how is None:
        return states["refused"], None, states
    if r.resolution is None or r.source is None:
        return "resolution" if r.resolution is None else "source", None, states
    if dubbed(r) and states.get("language") == "unknown":
        return "language", None, states
    if states.get("identity") == "unknown":
        return "identity", None, states
    if c.size and seconds and c.size * 8 / seconds / 1e6 < LEAST_MBPS.get(r.resolution, 0):
        return "too small", None, states
    if c.size and c.size / max(len(held), 1) > MOST[title.kind]:
        return "too big", None, states
    line = next((i for i, (resolution, source, sharing) in enumerate(ORDER[title.kind])
                 if r.resolution == resolution and source in ("", _source(r)) and c.seeders >= sharing), None)
    if line is None:
        return "order", None, states
    if not alive(c):
        return "seeders", None, states
    colour = 0 if r.dv else 1 if _hdr(r.hdr) else 2
    unsaid = title.language != "en" and not ENGLISH_SUBS.search(c.name)
    place = (line, unsaid, bool(unconfirmed(states)), c.seeders < HEALTHY_SEEDERS, colour, not imax, len(held), -c.seeders)
    return "", place, states


def why_not(title: Title, c, season=None) -> str:
    """Why this release is no good for the title (a show's: for that season); "" when it is."""
    return _judge(title, c, season)[0]


def rank(title: Title, cands, season=None) -> list:
    """The good ones, best first."""
    judged = [(_judge(title, c, season), c) for c in cands]
    return [c for (why, place, _), c in sorted((x for x in judged if not x[0][0]), key=lambda x: (x[0][1], x[1].infohash))]


def pick(title: Title, cands, season=None, excluded=()) -> list:
    """The links to keep: the best, then the best of every other group (links of one group fail together), then
    whatever comes next."""
    ranked = [c for c in rank(title, cands, season) if c.infohash not in excluded]
    first, groups = [], set()
    for c in ranked:
        g = _group(c)
        if not first or (g is not None and g not in groups):
            first.append(c)
            groups.add(g)
    return (first + [c for c in ranked if c not in first])[:MAX_LINKS]


def number(title: Title, links) -> int:
    """How sure it is that the title could be downloaded again, 0 to 100, as score says it for one in the library; for
    a show, every season of it. links: [(candidate, its checks newest first, has its file list been read and does it
    hold what its name says), ...]."""
    seasons = [n for n, _ in title.seasons] if title.kind == "show" else [None]
    scored = []
    for c, checks, read in links:
        weights = {}
        for n in seasons:
            why, _, states = _judge(title, c, n)
            if read:
                states = {k: v for k, v in states.items() if k != "coverage"}
            if why in ("", "seeders") and states.get("coverage") != "unknown":     # its checks know better than the site
                weights[n] = 1.0 if read and not unconfirmed(states) else 0.5
        if weights:
            odds = link_odds(checks, checks[0].trackers if checks else 0, None) * min(weights.values())
            scored.append(ScoredLink(c.infohash, frozenset(map(str, weights)), odds, dep_key(_group(c), c.size, c.infohash)))
    return redownload([str(n) for n in seasons], scored, f"{title.title} ({title.year})")
