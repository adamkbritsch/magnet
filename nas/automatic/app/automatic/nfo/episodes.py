"""Which episodes a show really has (design 5): from Sonarr for the shows it manages, else from TVmaze,
which needs no key; put in Plex's order (align); and applied to its tvshow.nfo (apply_list): an entry for every
real episode that is missing. Nothing here downloads anything. The runner (lists.py) asks and keeps the lists."""
import http.client
import json
import re
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter
from dataclasses import dataclass, fields, replace
from datetime import date, datetime, timezone

from .constants import is_extra_video, is_extras_dir
from .doc import Episode, Quality, Season
from .match import match
from .release import parse_release
from .units import covers, episode_key, key_parts

TVMAZE = "https://api.tvmaze.com"
TVMAZE_TIMEOUT_S = 30
TVMAZE_KINDS = {"regular": "regular", "significant_special": "special", "insignificant_special": "extra"}
# What a release can match of a season's files; the rest is each file's own.
TARGET_ATTRS = ("resolution", "source", "source_from", "hdr", "dv", "codec", "bitdepth", "fps", "scan", "audio",
                "channels", "atmos", "language")
MEASURED_ATTRS = tuple(f.name for f in fields(Quality) if f.name not in TARGET_ATTRS)   # only a file here had these
CUT_NAMED, CUT_UNNAMED = 1.5, 1.25      # longer than its listed episodes by this: a file holds others too
# A title that says only which number it is, or that there is none yet.
NO_TITLE = re.compile(r"(?:episode|ep|part|chapter)?\d{0,4}|tba|tbd")
SPECIALS_DIR = re.compile(r"(?i)specials?|season[\s._-]*0+")
AIRED_S = 2 * 86400     # an air date this far back is over everywhere; the clock here is UTC
# An episode's title in its file's name starts after its number or air date (or the bare number the name starts with),
# and ends at a bracket that says more than which part it is, or at a release's first tag.
NUMBERED = (re.compile(r"(?i)\b(?:s\d{1,2} ?e\d{1,3}(?:-?e?\d{1,3})*|\d{1,2}x\d{2,3}|\d{4}[- ]\d\d[- ]\d\d) "),
            re.compile(r"^\d{1,3} "))
TITLE_ENDS = re.compile(r"(?i)[\[{]|\((?!(?:part |pt )?(?:\d{1,2}|[ivx]+)\))|\b(?:\d{3,4}[pi]|web|web-?dl|web-?rip|blu-?ray|"
                        r"bdrip|brrip|dvd|dvdrip|hdtv|remux|amzn|nf|dsnp|hulu|hmax|atvp|remastered|repack|proper|"
                        r"upscaled|hdr\d*|dv|[xh] ?26[45]|hevc)\b")
YEAR_LAST = re.compile(r"(?<=\S) (?:19|20)\d\d$")       # the title's own, or the release's
# Which part of its story a title says it is: "(2)", ", Part Two", ": Parts 1 & 2".
PART = re.compile(r"(?i)[\s,:-]*(?:\((?:\d{1,2}|[ivx]+)\)|\(?\b(?:parts?|pts?)\.? \w+(?:(?: ?[&,-] ?| and )\w+)*\)?)$")
LAST_NUMBER = re.compile(r"(?i)(?<=\S) (?:\d{1,2}|[ivx]+)$")     # a list's "Title" and "Title II" are two parts, or may be


class ListUnavailable(Exception):
    """A source could not answer now (busy, down, or not JSON): the last list stays."""


@dataclass(frozen=True)
class Listed:
    """One episode a source lists."""
    key: str                        # in Plex's order once align() has run
    season: int
    number: int | None              # the source's own; None when it numbers it by date only
    abs: int | None
    title: str
    aired: str                      # YYYY-MM-DD, "" when not known
    runtime: int | None             # minutes
    kind: str                       # regular | special | extra (a short one: never counted)
    confirmed: bool
    listed: str = ""                # the source's own number, when key is another
    file: str = ""                  # the path Sonarr has for it; once kept, the file here whose name doesn't number it


@dataclass(frozen=True)
class EpisodeList:
    source: str                     # sonarr | tvmaze
    fetched: str
    usual_runtime: int | None
    episodes: tuple
    ended: bool | None = None       # its source says so and no air date is still to come; None: kept before it was asked


def _iso(now):
    return datetime.fromtimestamp(now, timezone.utc).isoformat(timespec="seconds")


def aired_by(now):
    """The last air date that is over everywhere (YYYY-MM-DD)."""
    return time.strftime("%Y-%m-%d", time.gmtime(now - AIRED_S))


def _ended(status, episodes, now):
    """Whether a show has ended: any other status, or none, is one that still runs."""
    over = aired_by(now)
    return (status or "").lower() == "ended" and all(e.aired <= over for e in episodes)


# ---- Sonarr ------------------------------------------------------------------------------
def from_sonarr(sonarr, series, now):
    """Every episode of one of Sonarr's series. A season-0 one is a real episode when it runs at least half as
    long as the show's usual, and unsure when either length is missing."""
    usual = series.get("runtime") or None
    files = {f["id"]: f.get("path") or "" for f in sonarr.get("episodefile", seriesId=series["id"]) or []}
    out = []
    for e in sonarr.get("episode", seriesId=series["id"]) or []:
        season, number, runtime = e["seasonNumber"], e["episodeNumber"], e.get("runtime") or None
        kind, sure = "regular", True
        if season == 0:
            sure = bool(usual and runtime)
            kind = "extra" if sure and runtime < usual / 2 else "special"
        out.append(Listed(episode_key(season, (number,), None), season, number, e.get("absoluteEpisodeNumber"),
                          e.get("title") or "", e.get("airDate") or "", runtime, kind, sure,
                          file=files.get(e.get("episodeFileId"), "")))
    return EpisodeList("sonarr", _iso(now), usual, tuple(out), _ended(series.get("status"), out, now))


# ---- TVmaze ------------------------------------------------------------------------------
def _http_get(url):
    req = urllib.request.Request(url, headers={"User-Agent": "Magnet", "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=TVMAZE_TIMEOUT_S) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, b""


class TVMaze:
    """TVmaze's public API, at most one call every min_gap_s (it allows 20 in 10 s)."""

    def __init__(self, get=_http_get, clock=time.time, sleep=time.sleep, min_gap_s=1.0):
        self._get, self.clock, self.sleep, self.gap = get, clock, sleep, min_gap_s
        self._last = float("-inf")

    def _json(self, path):
        wait = self._last + self.gap - self.clock()
        if wait > 0:
            self.sleep(min(wait, self.gap))
        self._last = self.clock()
        try:
            status, body = self._get(TVMAZE + path)
        except (OSError, http.client.HTTPException) as e:
            raise ListUnavailable(f"TVmaze: {e}") from None
        if status == 404:
            return None
        if status != 200:
            raise ListUnavailable(f"TVmaze answered {status}")
        try:
            return json.loads(body)
        except ValueError:
            raise ListUnavailable("TVmaze sent no JSON") from None

    def show(self, tvdb, imdb):
        """Its record for a show, by TVDB id, then IMDb id; None when it knows neither."""
        for name, value in (("thetvdb", tvdb), ("imdb", imdb)):
            got = self._json("/lookup/shows?" + urllib.parse.urlencode({name: value})) if value else None
            if got:
                return got
        return None

    def episodes(self, show_id):
        return self._json(f"/shows/{int(show_id)}/episodes?specials=1") or []


def from_tvmaze(tvmaze, ids, now):
    """The list of the show with these ids ({"tvdb", "imdb"}), or None when TVmaze doesn't know it. Its specials
    have no number: each is keyed by its air date and unsure."""
    show = tvmaze.show(ids.get("tvdb") or "", ids.get("imdb") or "")
    if show is None:
        return None
    out = []
    for e in tvmaze.episodes(show["id"]):
        kind, number, aired = TVMAZE_KINDS.get(e.get("type"), "extra"), e.get("number"), e.get("airdate") or ""
        if kind == "regular" and number is not None:
            key, season, sure = episode_key(e["season"], (number,), None), e["season"], True
        elif aired:
            key, season, number, sure = aired, 0, None, kind == "regular"
        else:
            continue
        out.append(Listed(key, season, number, None, e.get("name") or "", aired, e.get("runtime") or None, kind, sure))
    return EpisodeList("tvmaze", _iso(now), show.get("averageRuntime") or show.get("runtime") or None, tuple(out),
                       _ended(show.get("status"), out, now))


# ---- in Plex's order ---------------------------------------------------------------------
@dataclass(frozen=True)
class Held:
    """One episode a file on the NAS holds: numbered as its .nfo key has it, with what Plex calls it ("" when
    Plex says nothing)."""
    season: int | None
    number: int | None
    date: str                       # its key, when that is an air date
    title: str
    aired: str
    file: str

    @property
    def key(self):
        return self.date or episode_key(self.season, (self.number,), None)


def named_title(file):
    """The episode's title in its file's own name; "" when there is none."""
    name = re.sub(r"[._\s]+", " ", file.rsplit("/", 1)[-1].rsplit(".", 1)[0]) + " "
    m = next((m for m in (p.search(name) for p in NUMBERED) if m), None)
    return TITLE_ENDS.split(name[m.end():], maxsplit=1)[0].strip(" -") if m else ""


def _letters(name):
    """A name to compare: no case, accents, punctuation or leading article."""
    t = "".join(c for c in unicodedata.normalize("NFKD", name or "") if not unicodedata.combining(c))
    t = re.sub(r"^(?:the|an?)\s+", "", t.casefold().replace("&", " and ").strip())
    return "".join(c for c in t if c.isalnum())


def _plain(title):
    """An episode's title to compare; "" when it is no title."""
    t = _letters(title)
    return "" if NO_TITLE.fullmatch(t) else t


def _split_stories(rows, held, files):
    """(row -> the key it sits at, the keys of every part) of the stories the files here have in more parts than the
    list: which of the list's parts a file is, nobody says."""
    parts, at, keys = {}, {}, set()
    for h in held:
        name = named_title(h.file) if len(files[h.file]) == 1 else ""
        title = name if PART.search(name) else h.title
        if PART.search(title):
            parts.setdefault(_plain(PART.sub("", title)), set()).add(h.key)
    for story, mine in parts.items():
        listed = [i for i, r in enumerate(rows) if story and r.kind != "extra"
                  and story in (_plain(PART.sub("", r.title)), _plain(LAST_NUMBER.sub("", r.title)))]
        if 0 < len(listed) < len(mine):
            at.update(zip(listed, sorted(mine)))
            keys |= mine
    return at, keys


def _both_ids(series, doc):
    """[(kind, the document's id, Sonarr's)] for every kind of id both have."""
    ids = {"tvdb": series.get("tvdbId"), "imdb": series.get("imdbId"), "tmdb": series.get("tmdbId")}
    return [(i.type, str(i.value), str(ids[i.type])) for i in doc.ids if i.value and ids.get(i.type)]


def another_show(series, doc):
    """What a log says of a series that same_show refused."""
    ids = ", ".join(f"{kind} {theirs} and not {ours}" for kind, ours, theirs in _both_ids(series, doc))
    return f"{series.get('title')} ({series.get('year')}), {ids or 'with no id to compare'}"


def same_show(series, doc):
    """Whether one of Sonarr's series is this document's show; Sonarr can have another of the same name in its folder.
    An id both have decides. With none to compare, the title and the year must both agree."""
    both = _both_ids(series, doc)
    if both:
        return any(ours == theirs for _, ours, theirs in both)
    ours, theirs = (_letters(re.sub(r"\s*\([^()]*\)\s*$", "", t or "")) for t in (doc.title, series.get("title")))
    return bool(ours and ours == theirs and doc.year and series.get("year") and abs(doc.year - series["year"]) <= 1)


def _days_apart(a, b):
    try:
        return abs((date.fromisoformat(a) - date.fromisoformat(b)).days)
    except ValueError:
        return None


def _close(a, b):
    """Air dates a day apart at most: two sources, two time zones."""
    days = _days_apart(a, b)
    return days is not None and days <= 1


def _same_episode(h, row):
    """Whether the row with this file's number is its episode: True, False, or None when neither a title nor a
    date can be compared."""
    mine, theirs = _plain(h.title), _plain(row.title)
    if mine and theirs and mine == theirs or _close(h.aired, row.aired):
        return True
    return False if mine and theirs or _days_apart(h.aired, row.aired) is not None else None


def align(lst, held):
    """The list with each row's key in Plex's order, which the .nfo's keys follow. A row is a file's episode when
    the title in the file's own name fits it alone (Plex and Sonarr go by the number, which can follow another
    order), else when Sonarr's own record says so, else when title and air date do, else by its number while nothing
    speaks against it, else when the two are alone on their air date. A row no file holds keeps its number, unless a
    file has that number: then only its air date names it, and it is unsure, as it is when Sonarr has a file for it.
    A story in more parts here than in the list is here, but its rows say no title and no date: they may be another part's."""
    rows, held = lst.episodes, tuple(held)
    if not held:
        return lst
    titles = [_plain(r.title) for r in rows]
    by_number = {(r.season, r.number): i for i, r in enumerate(rows) if r.number is not None}
    by_date, by_title = {}, {}
    for i, r in enumerate(rows):
        if r.aired:
            by_date.setdefault(r.aired, []).append(i)
        if titles[i]:
            by_title.setdefault(titles[i], []).append(i)
    files = {}
    for h in held:
        files.setdefault(h.file, []).append(h)
    at, split = _split_stories(rows, held, files)       # row -> the key it sits at
    vague, clear = set(at), [h for h in held if h.key not in split]

    def own(h):
        return by_date.get(h.date, [None])[-1] if h.date else by_number.get((h.season, h.number))

    def free(i, h):
        return at.get(i, h.key) == h.key                # two copies of one episode are both it
    record = {}                                         # file -> the rows Sonarr has it for
    for i, r in enumerate(rows):
        if any(h.key not in split for h in files.get(r.file, ())):
            record.setdefault(r.file, []).append(i)
    placed = set()                                      # (file, key) of what its own name or Sonarr's record places
    for h in clear:
        title = named_title(h.file) if len(files[h.file]) == 1 else ""
        fits = by_title.get(_plain(title)) or by_title.get(_plain(YEAR_LAST.sub("", title)), ())
        if len(fits) == 1 and free(fits[0], h):
            at[fits[0]] = h.key
            placed.add((h.file, h.key))
            if fits[0] not in record.get(h.file, ()):
                record.pop(h.file, None)                # Sonarr went by the number
    for file, mine in record.items():
        for i in mine:
            h = next((h for h in files[file] if own(h) == i), files[file][0])
            if free(i, h):
                at[i] = h.key
                placed.add((h.file, h.key))
    unsure = []
    for h in clear:                                     # what a title settles comes before a bare number
        if (h.file, h.key) in placed:
            continue
        i, title = own(h), _plain(h.title)
        if i is not None and title and titles[i] == title and free(i, h):
            at[i] = h.key
            continue
        same_day = i is not None and _close(h.aired, rows[i].aired)
        named = [j for j in by_title.get(title, ()) if j != i and _close(h.aired, rows[j].aired) and free(j, h)
                 and not (rows[j].kind == "extra" and same_day)]
        if len(named) == 1:
            at[named[0]] = h.key
        else:
            unsure.append(h)
    lost = {}                                           # air date -> the files still without an episode
    for h in unsure:
        i = own(h)
        if i is not None and free(i, h) and _same_episode(h, rows[i]) is not False:
            at[i] = h.key
        elif h.aired:
            lost.setdefault(h.aired, []).append(h)
    for day, alone in lost.items():                     # another language's titles, another split into seasons
        left = [i for i in by_date.get(day, ()) if i not in at and rows[i].kind != "extra"]
        if len(alone) == len(left) == 1:
            at[left[0]] = alone[0].key
    numbers = {(h.season, h.number) for h in held}
    daily = all(h.date for h in held)
    out = []
    for i, r in enumerate(rows):
        key, sure = at.get(i), r.confirmed
        if key is None:
            taken = r.number is not None and (r.season, r.number) in numbers
            sure = sure and not taken and not r.file    # with a file, it is here: the .nfo just doesn't have it yet
            key = r.aired if daily or taken else r.key
        if i in vague:
            r = replace(r, title="", aired="", abs=None)
        if key:
            out.append(replace(r, key=key, confirmed=sure, listed=r.key if r.number is not None and key != r.key else ""))
    return replace(lst, episodes=tuple(out))


# ---- applied to a show's document --------------------------------------------------------
def _numbers(key):
    """The episodes a key covers, to compare: (season, number) pairs, or an air date."""
    try:
        season, numbers, day = key_parts(key)
    except ValueError:
        return frozenset()
    return frozenset([day]) if day else frozenset((season, n) for n in numbers)


def _order_of(number):
    """The season whose order an episode belongs to. Plex's S02E00 is one of the specials, and an air date sits
    in season 0, where the writer seats it."""
    return number[0] if isinstance(number, tuple) and number[1] else 0


def _entries(doc):
    return [e for s in doc.seasons for e in s.episodes]


def _made_here(e):
    """An entry this module made. One of a file that was on the NAS has its release's name, what it was made from, or
    something Plex measured, and stays as that file left it."""
    return not (e.on_nas or e.release or e.made_from or any(getattr(e.quality, a) for a in MEASURED_ATTRS))


def unnumbered(doc):
    """The files here whose name numbers no episode, though neither it nor its folder says it's an extra: each may
    be any episode."""
    return [e for e in doc.extras if e.on_nas and not e.key and not is_extra_video(e.file)
            and not any(is_extras_dir(d) for d in e.file.split("/")[:-1])]


def _among_specials(e):
    return any(SPECIALS_DIR.fullmatch(d) for d in e.file.split("/")[:-1])


def _holds_more(e, rows):
    """Whether a file holds more than the episodes of its key, as a merged cut does (the writer seats it at its
    first). Its length says so; without one, a name that names no episode does."""
    from .search import _names_episode
    listed = sum(r.runtime for r in rows) if rows and all(r.runtime for r in rows) else None
    named = _names_episode(e.file)
    if not listed or not e.quality.runtime.isdigit():
        return not named
    return int(e.quality.runtime) > 60 * listed * (CUT_NAMED if named else CUT_UNNAMED)


def _target_quality(entries):
    """What a missing episode should come as: the most common quality of these files, the better one on a tie. A
    master counts as its source, or not at all when that is unknown: no release is the upscale."""
    from .search import _made, _unknown_master
    kinds = Counter()
    for e in entries:
        if _unknown_master(e):
            continue
        made = _made(e)
        q = Quality.from_release(parse_release(made.release)) if made and made.release else e.quality
        kinds[tuple(getattr(q, a) for a in TARGET_ATTRS)] += 1
    most = [Quality(**dict(zip(TARGET_ATTRS, k))) for k, n in kinds.items() if n == max(kinds.values())]
    best = most[0] if most else Quality()
    for q in most[1:]:
        if match(best.to_release(), q.to_release(), None, None) == "better":
            best = q
    return replace(best)


def _describe(e, rows, target=None):
    """What the list says of an entry: its number there, and its title, date and absolute number where it has none."""
    own = [r.listed or r.key for r in rows]
    e.listed = ", ".join(own) if any(r.listed for r in rows) else ""
    e.title = e.title or " / ".join(r.title for r in rows if r.title)
    e.aired = e.aired or rows[0].aired
    if len(rows) == 1 and rows[0].abs is not None:
        e.abs = e.abs or str(rows[0].abs)
    if target is not None:
        e.quality = target


def _forget(doc, was, lst, pins):
    """What the list before this one said goes, so that this one's word is taken: the titles, dates and numbers it
    gave, and the entries made from it that this one lacks. What was set by hand stays."""
    before, now = {}, {n for r in lst.episodes for n in _numbers(r.key)}
    for r in was:
        for n in _numbers(r.key):
            before.setdefault(n, []).append(r)
    for e in _entries(doc) + doc.extras:
        rows = [r for n in sorted(_numbers(e.key)) for r in before.get(n, ())]
        if rows:
            said = Episode(key=e.key)
            _describe(said, rows)
            for name in ("title", "aired", "abs"):
                if getattr(e, name) == getattr(said, name):
                    setattr(e, name, "")

    def dropped(e):
        ns = _numbers(e.key)
        return _made_here(e) and e.key not in pins and ns and all(n in before and n not in now for n in ns)
    for s in doc.seasons:
        s.episodes = [e for e in s.episodes if not dropped(e)]


def apply_list(doc, lst, today, pins=None, others=(), carries=True, away=False, was=()):
    """Bring a show's entries off the NAS in line with its episode list; the files' own entries keep all they
    have. `others` are the same show's documents in the other TV roots; only the one that `carries` them has the
    missing entries, beside what each still says of its own files that are gone. away: the show is offloaded, or
    on its way back, so nothing of it is missing. was: the episodes of the list before this one, where it differed."""
    doc.episode_list = lst.source if lst else "none"
    if away:
        for e in _entries(doc):
            if not e.on_nas:
                e.missing = "offloaded"
    elif doc.cuts:
        for s in doc.seasons:
            s.episodes = [e for e in s.episodes if not _made_here(e)]
    elif lst is None:
        return
    else:
        _forget(doc, was, lst, pins or {})
        _apply(doc, lst, today, pins or {}, others, carries)
    doc.seasons = [s for s in doc.seasons if s.episodes]


def _apply(doc, lst, today, pins, others, carries):
    rows = {}                                       # episode -> its rows (two when one number holds two of the list's)
    for r in lst.episodes:
        for n in _numbers(r.key):
            rows.setdefault(n, []).append(r)

    def listed(key):
        return [r for n in sorted(_numbers(key)) for r in rows.get(n, ())]

    # The files here: a short extra's goes to the extras, and each gets what the list says of it.
    for s in doc.seasons:
        extra = [e for e in s.episodes if e.on_nas and listed(e.key)
                 and all(r.kind == "extra" for r in listed(e.key))]
        s.episodes = [e for e in s.episodes if e not in extra]
        doc.extras = [e for e in doc.extras if e.file not in {x.file for x in extra}] + extra
    held = [e for d in (doc, *others) for e in _entries(d) if e.on_nas]
    for e in _entries(doc) + doc.extras:
        if e.on_nas and listed(e.key):
            _describe(e, listed(e.key))
    at = {}                                         # a file whose name numbers nothing -> its rows, by Plex's numbers
    for r in lst.episodes:
        if r.file:
            at.setdefault(r.file, []).append(r)
    loose = [e for d in (doc, *others) for e in unnumbered(d)]
    present = {n for d in (doc, *others) for e in _entries(d) + d.extras
               if e.on_nas or e.missing == "offloaded" and d is not doc and not _made_here(e) for n in _numbers(e.key)}
    present |= {n for e in loose for r in at.get(e.file, ()) for n in _numbers(r.key)}
    # What a file of the other folders was, stays there: one entry is enough.
    elsewhere = {n for d in others for e in _entries(d) if not (e.on_nas or _made_here(e)) for n in _numbers(e.key)}

    # A file the list doesn't have may be any of its episodes, split into seasons another way; among the specials,
    # one of those. A merged cut holds some more of its own season.
    off_list = {_order_of(n) if isinstance(n, tuple) else None for e in held for n in _numbers(e.key) if n not in rows}
    off_list |= {0 if _among_specials(e) else None for e in loose if e.file not in at}
    doubt = off_list & {0}
    doubt |= {n[0] if isinstance(n, tuple) else 0 for e in held if _holds_more(e, listed(e.key)) for n in _numbers(e.key)}
    doubt |= {r.season if _order_of(n) else 0 for e in loose if _holds_more(e, at.get(e.file, ())) for r in at.get(e.file, ())
              for n in _numbers(r.key)}
    unsure = bool(off_list - {0}) or bool(doc.edition and not doc.wanted)

    # What should be here and isn't, by episode.
    def wanted(r):
        return not doc.wanted or covers(doc.wanted, r.key) or bool(r.listed) and covers(doc.wanted, r.listed)
    gone = {n: r for n, rs in rows.items() for r in rs[:1]
            if n not in present and r.aired and r.aired <= today and wanted(r)}

    def value(key):
        if key in pins:
            return pins[key]
        ns = _numbers(key)
        sure = ns and not unsure and all(n in gone and gone[n].kind != "extra" and gone[n].confirmed and _order_of(n) not in doubt
                          for n in ns)
        return "" if sure else "unconfirmed"

    def stays(e):
        ns = _numbers(e.key)
        if e.on_nas:
            return True
        if ns and ns <= present:
            return False                            # it landed, here or in another folder
        if not _made_here(e):
            return True
        return carries and not (ns and ns <= elsewhere) and not (
            ns and all(n in rows and (n not in gone or gone[n].kind == "extra") for n in ns))
    for s in doc.seasons:
        s.episodes = [e for e in s.episodes if stays(e)]
    off = [e for e in _entries(doc) if not e.on_nas]
    shows = _target_quality([e for e in _entries(doc) if e.on_nas] or held or [e for e in off if not _made_here(e)])
    targets = {}

    def target(number):
        if number not in targets:
            files = [e for s in doc.seasons if s.number == number for e in s.episodes if e.on_nas]
            targets[number] = _target_quality(files) if files else shows
        return replace(targets[number])

    def season_of(key):
        return next((n[0] if isinstance(n, tuple) else 0 for n in _numbers(key)), 0)
    for e in off:
        if listed(e.key):
            _describe(e, listed(e.key), target(season_of(e.key)) if _made_here(e) else None)
        if e.missing != "offloaded" or _made_here(e):       # what never was here wasn't offloaded either
            e.missing = value(e.key)
    have = {n for e in off for n in _numbers(e.key)}
    old = {e.key: e for e in doc.extras if not e.on_nas}
    doc.extras = [e for e in doc.extras if e.on_nas]
    for n, r in gone.items():
        if n in have or n in elsewhere or not carries:
            continue
        e = old.get(r.key) or Episode(key=r.key, on_nas=False)
        _describe(e, rows[n], target(season_of(r.key)))
        if r.kind == "extra":
            doc.extras.append(e)
            continue
        e.missing, number = value(r.key), season_of(r.key)
        season = next((s for s in doc.seasons if s.number == number), None)
        if season is None:
            season = Season(number=number, folder=f"Season {number:02d}")
            doc.seasons.append(season)
        season.episodes.append(e)
    doc.seasons.sort(key=lambda s: s.number)
    for s in doc.seasons:
        s.episodes.sort(key=lambda e: e.key)
