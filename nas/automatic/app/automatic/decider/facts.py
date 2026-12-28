"""What is known about each title of the libraries the owner named: Plex's list, the play log, the .nfo files and the tags, as of one
moment. The .nfo files and Plex's list are always today's; plays, tags and arrivals after that moment are left out.

Plex is asked for lists only, never for one title itself: that makes it look at a title whose folder is newer again, and it may change
the title's pictures.

The pool is what may ever leave: a title whose one folder is an automated one. Of everything else the owner's own folders hold,
only counts and names are told, never a folder."""
import os
from collections import Counter
from dataclasses import dataclass, field, replace

from ..nfo.doc import MovieDoc, NfoUnreadable
from ..nfo.plexinfo import _parts
from ..plays import imdb_of
from ..sorter import _is_automated_folder
from .page import genres
from .taste import counts, was_finished

DAY = 86400
ASKED, FEW, NAMED = (OSError, ValueError, LookupError, AttributeError, TypeError), 5, 40
PAGE = 200                  # titles in one answer of Plex's: a whole library at once takes too much memory
SHORT = "excludeFields=summary,tagline&excludeElements=Genre,Role,Director,Writer,Country,Image,UltraBlurColors"


class NotKnown(Exception):
    """Plex gave no answer, or not a whole one. That is never the same as "nothing is there"."""


@dataclass(frozen=True)
class Unit:
    """What leaves or stays as one: a film's version, a show's season."""
    number: int | None          # how sure a comeback is
    bytes: int
    links: tuple                # nfo.doc.Link, those that cover it and aren't abandoned
    made: bool                  # made here: once it is deleted, it has to be made again
    covered: bool               # every file of it has a link
    best: bool = False          # a 2160p remux with HDR or Dolby Vision: the hardest copy to replace
    bar: int = 90               # the number it needs to leave


@dataclass(frozen=True)
class Title:
    guid: str
    kind: str                   # movie | show
    title: str
    year: int | None
    genres: tuple               # the main one first; empty: the catalogue doesn't know it
    minutes: int | None
    folder: str                 # "" when it lies in several, or in none that is known
    pool: bool
    bytes: int | None
    seasons: int | None
    added: float
    stars: float | None         # the owner's, 0 to 5
    collections: tuple
    tags: tuple                 # (reason, its last day or "")
    units: dict = field(default_factory=dict)       # empty: there is no .nfo that can be read
    finished: tuple = ()        # when anybody finished it, or an episode of it, the newest first
    times: int = 0              # how often the owner did
    episodes: tuple | None = None       # a show: (seen by the owner, all)
    again: bool = False         # somebody finished it, or an episode of it, twice
    last: float | None = None   # the last time anybody played it; None is never
    own_last: float | None = None
    reached: float | None = None        # a film the owner stopped: how far they got, 0 to 1
    partway: float | None = None        # when somebody last stopped before its end
    others: int = 0             # other people who played it in the last year
    others_last: float | None = None    # when one of them last did

    @property
    def volume(self):
        return "/".join(self.folder.split("/")[:3])

    @property
    def runs(self):
        """How often the owner saw all of it."""
        if self.kind == "movie":
            return self.times
        seen, episodes = self.episodes or (0, 0)
        return self.times // episodes if seen >= episodes > 0 else 0

    @property
    def played(self):
        """The page's words for it: "2x", "0", "34 of 62" or "62 of 62, 3x"."""
        if self.kind == "movie":
            return f"{self.times}x" if self.times else "0"
        return "{} of {}".format(*self.episodes or (0, "?")) + (f", {self.runs}x" if self.runs > 1 else "")


@dataclass(frozen=True)
class Own:
    """The owner's own folders, for knowledge only."""
    films: int
    shows: int
    genres: dict
    decades: dict
    played: tuple               # (title, year, kind, genres, Title.played), half of them the most played, half the last ones


@dataclass(frozen=True)
class Facts:
    at: float
    titles: dict                # {Plex's guid: Title}
    own: Own


def _best(q):
    return q.resolution == "2160p" and "REMUX" in q.source.upper() and (q.hdr not in ("", "none") or q.dv == "true")


BAR, BAR_OF_THE_BEST = 90, 95


def _units(doc):
    """{a film's file, or a show's "S01": its Unit}. None: there is no .nfo."""
    if doc is None:
        return {}
    links = {ln.id: ln for ln in doc.links if ln.status != "abandoned"}

    def unit(number, files):
        ids = dict.fromkeys(i for f in files for i in f.covered_by.split() if i in links)
        best = all(_best(f.quality) for f in files)
        return Unit(number, sum(f.size or 0 for f in files), tuple(links[i] for i in ids),
                    any(f.made_from and f.made_from.by == "visionary" for f in files),
                    all(any(i in links for i in f.covered_by.split()) for f in files), best, BAR_OF_THE_BEST if best else BAR)
    if isinstance(doc, MovieDoc):
        return {v.file: unit(v.redownload, [v]) for v in doc.versions}
    held = [(s, [e for e in s.episodes if e.on_nas]) for s in doc.seasons]
    return {f"S{s.number:02d}": unit(s.redownload, files) for s, files in held if files}


class Gatherer:
    def __init__(self, store, get, libraries, paths, roots, read, tags, owner, clock, known, wait=lambda: None,
                 size=lambda folder: 0, films=lambda told: None):
        """get(path): Plex's answer. libraries: plays.Libraries. paths, roots() and read(folder) -> doc: the .nfo files'. tags: tag.Tags.
        owner: Plex's account number. known: known.Known. wait(): called before each show whose episodes are asked for; it takes its time while
        somebody watches. size(folder) -> the bytes of all that leaves with a title's folder, 0 when it can't be read. films([(folder, what Plex
        calls it, its numbers in Plex)]): told of every film there is, each time they are gathered as they are now."""
        self.store, self.get, self.libraries, self.paths, self.roots, self.read = store, get, libraries, paths, roots, read
        self.tags, self.owner, self.clock, self.known, self.wait, self.size, self.films = tags, owner, clock, known, wait, size, films

    def gather(self, at=None):
        """The Facts now, or as they were at that moment."""
        now, films = at is None, []
        at = at or self.clock.clock()
        try:
            sections = self.libraries.numbers()
            if not self.libraries.names or len(sections) < len(self.libraries.names):
                raise NotKnown("a library that was named isn't in Plex")
            items = [{**item, "section": section} for section in sorted(sections) for item in self._list(section, "all?includeGuids=1")
                     if item.get("type") in ("movie", "show") and item.get("guid") and item.get("title")]
            self._whole(items)
            collections = self._collections(sections, items)
            told = self.known.many(map(imdb_of, items))
            everybodys = counts(self.store.plays(), sections, at)
            later = [p for p in self.store.plays(at) if p["at"] > at and p["account_id"] == self.owner and was_finished(p)]
            log_began, tags, titles = min((p["at"] for p in everybodys), default=at), self.tags.then(at), {}
            plays, after = {}, {}
            for found, rows in ((plays, everybodys), (after, later)):
                for p in rows:
                    found.setdefault(p["guid"], []).append(p)
            manual = set()
            for item in items:
                guid = item["guid"]
                if (item.get("addedAt") or 0) > at or guid in titles:
                    continue
                one = told.get(imdb_of(item))
                folders = self._where(item)
                if item["type"] == "movie":
                    films += [(f, f"{item['title']} ({item.get('year')})", [g["id"] for g in item.get("Guid") or []]) for f in folders if f]
                automated = [self._automated(f) for f in folders]
                if any(f and not auto for f, auto in zip(folders, automated)):
                    manual.add(guid)
                titles[guid] = self._title(item, one.genres if one else (), folders, automated == [True], tuple(tags.get(guid, ())),
                                           tuple(collections.get(item["ratingKey"], ())),
                                           self._played(item, plays.get(guid, []), after.get(guid, []), log_began, at))
        except ASKED as e:
            raise NotKnown(f"Plex gave no answer that can be used ({type(e).__name__})") from e
        if now:
            self.films(films)
        return Facts(at, titles, self._own([titles[g] for g in titles if g in manual]))

    def _list(self, section, what, show=None):
        """All of one of a library's lists. show: the key of the one whose episodes these are; with another's among them, there are none."""
        out, total = [], None
        while total is None or len(out) < total:
            page = self.get(f"/library/sections/{section}/{what}&{SHORT}&X-Plex-Container-Start={len(out)}&X-Plex-Container-Size={PAGE}")
            rows, said = page.get("Metadata") or [], page["totalSize"]
            if len(rows) != min(PAGE, said - len(out)) or total not in (None, said):
                raise NotKnown("one of Plex's lists isn't whole, or it changed while it was read")
            if show and any(one.get("grandparentRatingKey") != show for one in rows):
                return []
            out, total = out + rows, said
        return out

    def _collections(self, sections, items):
        """{title's key in Plex: its collections}. The library's own list names only two of a title's. One that is missed here may be what
        keeps a title, so whatever doesn't fit together is no answer. A smart one is a search with a name: no title carries it."""
        out = {}
        for section in sorted(sections):
            counts = {}
            for one in self._list(section, "collections?sort=titleSort"):
                if not one.get("smart"):
                    counts.setdefault(one["title"], []).append(one["childCount"])
            here = self.get(f"/library/sections/{section}/collection")
            names = here.get("Directory") or []
            if len(names) != here["size"] or {name for name, n in counts.items() if sum(n)} - {one["title"] for one in names}:
                raise NotKnown("Plex's list of collections isn't whole")
            for one in names:
                titles, n = self._list(section, f"all?collection={one['key']}"), counts[one["title"]]
                if not max(n) <= len(titles) <= sum(n):         # two of one name come as one
                    raise NotKnown("Plex counts other titles in a collection than it lists")
                for item in titles:
                    out.setdefault(item["ratingKey"], []).append(one["title"])
        if any(own["tag"] not in out.get(item["ratingKey"], ()) for item in items for own in item.get("Collection") or ()):
            raise NotKnown("a title names a collection that Plex doesn't list it in")
        return out

    def _whole(self, items):
        """While Plex starts, or reads a library in, its list is empty or short."""
        for kind in ("movie", "show"):
            here, listed = len(self.store.nfo_items(kind)), sum(item["type"] == kind for item in items)
            if here > FEW and listed < here / 2:
                raise NotKnown(f"Plex lists {listed} {kind}s, and there are .nfo files of {here}")

    # -- where it is -----------------------------------------------------------------------
    def _targets(self, folders, kind):
        """The title's folder for each of them, "" for a place that is no title's own folder."""
        roots = self.roots()
        found = [roots.target(folder.rstrip("/") + "/x") if folder else None for folder in folders]
        return sorted({got[0] if got and got[1] == kind else "" for got in found})

    def _automated(self, folder):
        roots = self.roots()
        return any(_is_automated_folder(root) for root in (*roots.movies, *roots.tv) if folder.startswith(root + "/"))

    def _where(self, item):
        """The title's folders. The list doesn't say where a show is: the .nfo files do, and for one that may be in the pool its episodes,
        as one of its folders may have no .nfo."""
        kind = item["type"]
        if kind == "show":
            folders = [f for f in self._targets(self.store.nfo_ids_elsewhere([g["id"] for g in item.get("Guid") or []], ""), kind) if f]
            if folders and not any(map(self._automated, folders)):
                return folders
            self.wait()
        files = [item] if kind == "movie" else self._list(item["section"], f"all?type=4&show.id={item['ratingKey']}", item["ratingKey"])
        return self._targets([self.paths.from_plex(os.path.dirname(p["file"])) for one in files for _, p in _parts(one)], kind)

    # -- what it is ------------------------------------------------------------------------
    def _title(self, item, words, folders, pool, tags, collections, played):
        doc, minutes = None, item.get("duration")
        if pool:
            try:
                doc = self.read(folders[0])
            except (OSError, ValueError, NfoUnreadable):
                pass                                    # no units: nothing is known, so it stays
        units = _units(doc)
        size = pool and self.size(folders[0]) or sum(u.bytes for u in units.values()) or sum(p.get("size") or 0 for _, p in _parts(item)) or None
        seasons = None
        if item["type"] == "show":
            seasons = sum(name != "S00" for name in units) if units else item.get("childCount")
        return Title(item["guid"], item["type"], item["title"], item.get("year"), words, round(minutes / 60000) if minutes else None,
                     folders[0] if len(folders) == 1 else "", pool, size, seasons, item.get("addedAt") or 0,
                     item["userRating"] / 2 if item.get("userRating") else None, collections, tags, units, **played)

    def whole(self, title):
        """The same title with its units, also when it isn't in the pool: gather() reads the .nfo files of the pool alone."""
        try:
            return replace(title, units=_units(self.read(title.folder)) if title.folder else {})
        except (OSError, ValueError, NfoUnreadable):
            return replace(title, units={})

    # -- who played it ---------------------------------------------------------------------
    def _played(self, item, plays, after, log_began, at):
        """plays: everybody's until that moment. after: what the owner finished since then, for Plex counts to this day."""
        show, episode = item["type"] == "show", lambda p: p["episode_guid"] or p["rating_key"]
        when = lambda p: min(p["last"] or p["at"], at)
        people, done = {}, [p for p in plays if was_finished(p)]
        for p in plays:
            people.setdefault(p["account_id"], []).append(p)
        own = people.get(self.owner, [])
        own_done = [p for p in own if was_finished(p)]
        seen_then = {episode(p) for p in own_done}

        # Plex remembers the owner's plays from before the log, as a number and one date.
        viewed = item.get("lastViewedAt")
        viewed = viewed if viewed and viewed <= at else None
        older = (item.get("viewCount") or 0) - len(after) - len(own_done)
        seen = 0
        if show:
            seen = max((item.get("viewedLeafCount") or 0) - len({episode(p) for p in after} - seen_then), len(seen_then))
            older = max(older, seen - len(seen_then))
        older = max(0, older)
        times = len(own_done) + older

        lasts = {who: max(map(when, those)) for who, those in people.items()}
        own_last = max((t for t in (lasts.get(self.owner), viewed) if t), default=None)
        stopped, reached = [], None
        for who, those in people.items():
            if show:
                if who != self.owner and len({episode(p) for p in those if was_finished(p)}) < (item.get("leafCount") or 0):
                    stopped.append(lasts[who])
            elif not was_finished(newest := max(those, key=lambda p: p["at"])):
                stopped.append(lasts[who])
                if who == self.owner and newest["duration_s"] and newest["reached_s"] is not None:
                    reached = newest["reached_s"] / newest["duration_s"]
        if show:
            if own_last and seen < (item.get("leafCount") or 0):
                stopped.append(own_last)
        elif viewed and item.get("viewOffset") and item.get("duration") and viewed > lasts.get(self.owner, 0) + DAY:
            stopped.append(viewed)                      # before the log
            reached = item["viewOffset"] / item["duration"]
        twice = Counter((p["account_id"], episode(p) if show else "") for p in done)
        return {"finished": tuple(sorted([when(p) for p in done] + [min(log_began, viewed or log_began)] * older, reverse=True)),
                "times": times, "episodes": (seen, item.get("leafCount") or 0) if show else None,
                "again": any(n > 1 for n in twice.values()) or times > (seen if show else 1),
                "last": max((t for t in (*lasts.values(), viewed) if t), default=None), "own_last": own_last,
                "reached": reached, "partway": max(stopped, default=None),
                "others_last": max((t for who, t in lasts.items() if who != self.owner), default=None),
                "others": len({p["account_id"] for p in plays if p["account_id"] not in ("", self.owner) and p["at"] > at - 365 * DAY})}

    def _own(self, titles):
        words = {t.guid: tuple(genres(t.genres)) for t in titles}
        played = sorted((t for t in titles if t.times), key=lambda t: (-t.times, -(t.own_last or 0)))
        most = played[:NAMED // 2]
        rest = sorted(played[NAMED // 2:], key=lambda t: -(t.own_last or 0))[:NAMED - len(most)]
        return Own(sum(t.kind == "movie" for t in titles), sum(t.kind == "show" for t in titles),
                   dict(Counter(w for some in words.values() for w in some).most_common()),
                   dict(sorted(Counter(t.year // 10 * 10 for t in titles if t.year).items())),
                   tuple((t.title, t.year, t.kind, words[t.guid], t.played) for t in most + rest))
