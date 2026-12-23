"""What is known of the library's films and shows: from IMDb's free lists (https://datasets.imdbws.com/, for personal and
non-commercial use), and which series a film is in, from Wikidata. In a file of its own, made anew each week, or sooner for new titles. CREDIT belongs
wherever a fact from here is shown."""
import csv
import http.client
import io
import json
import os
import re
import time
import urllib.parse
import urllib.request
import zlib
from dataclasses import asdict, dataclass

from .nfo.writer import attention_clear, attention_post

CREDIT = "Information courtesy of IMDb (https://www.imdb.com). Used with permission."
LISTS = "https://datasets.imdbws.com/"
WIKIDATA = "https://query.wikidata.org/sparql"
AGENT = {"User-Agent": "Magnet"}
FILE = "catalogue.json"
MAKERS = 3
KINDS = {**dict.fromkeys(("movie", "tvMovie", "short", "tvShort", "tvSpecial", "video"), "film"), "tvSeries": "show", "tvMiniSeries": "show"}
# IMDb's genres in its own order, which is the alphabet's and says nothing of their weight, each with the word that
# the AI's forms have for it. Those they have no word for are left out.
GENRES = {"Action": "action", "Adventure": "adventure", "Animation": "animation", "Comedy": "comedy", "Crime": "crime",
          "Documentary": "documentary", "Drama": "drama", "Family": "family", "Fantasy": "fantasy", "History": "history",
          "Horror": "horror", "Music": "music", "Musical": "music", "Mystery": "mystery", "Romance": "romance",
          "Sci-Fi": "science fiction", "Thriller": "thriller", "War": "war", "Western": "western"}
# Every film of every film series (Q24856, and the kinds of it), with its place (P1545). The name is English, or the one for all languages.
SERIES = """SELECT ?imdb ?series ?place ?en ?mul WHERE {
  ?series wdt:P31/wdt:P279* wd:Q24856 . ?st ps:P179 ?series ; a wikibase:BestRank . ?film p:P179 ?st ; wdt:P345 ?imdb .
  OPTIONAL { ?st pq:P1545 ?place }
  OPTIONAL { ?series rdfs:label ?en FILTER(lang(?en) = "en") }
  OPTIONAL { ?series rdfs:label ?mul FILTER(lang(?mul) = "mul") }
}"""
PIECE = 1 << 14                     # bytes of a list at a time: its lines are all in memory at once, and 256 KB took 70 MB
LOOK_S = 10                         # how often a load looks whether somebody streams
DAY = 86400
NIGHT = range(2, 6)                 # hours, by the owner's clock


class CatalogueError(Exception):
    pass


BROKEN = (CatalogueError, OSError, http.client.HTTPException, zlib.error, csv.Error, ValueError, IndexError)   # what a bad answer raises


class Stopped(Exception):
    """Somebody started to stream."""


@dataclass(frozen=True)
class Found:
    id: str                         # "tt…"
    kind: str                       # film | show
    title: str
    original: str
    year: int | None
    end: int | None                 # a show's last year
    genres: tuple                   # in the words of the AI's forms, by the alphabet
    minutes: int | None
    seasons: int | None             # of a show
    score: float | None
    votes: int
    makers: tuple                   # a film's directors, a show's writers


@dataclass(frozen=True)
class Set:
    name: str
    place: int | None               # of the film that was asked for
    parts: tuple                    # ((id, place), …) of the films in it that the library has


# ---- from the lists ----------------------------------------------------------------------
def _unpacked(url, look):
    """The lines of a gzipped list as they come: it is never whole, in memory or on disk."""
    unzip, rest = zlib.decompressobj(wbits=31), b""
    with urllib.request.urlopen(urllib.request.Request(url, headers=AGENT), timeout=60) as r:
        while piece := r.read(PIECE):
            look()
            *whole, rest = (rest + unzip.decompress(piece)).split(b"\n")
            yield from whole
    if not unzip.eof or unzip.unused_data:
        raise CatalogueError(f"{url} was cut off")
    if rest:
        yield rest


def _series(url):
    """(a film's id, the series, its name, the film's place in it). Always the whole list: what the library has is not told."""
    query = urllib.parse.urlencode({"query": SERIES})
    with urllib.request.urlopen(urllib.request.Request(f"{url}?{query}", headers={**AGENT, "Accept": "text/csv"}), timeout=90) as r:
        rows, n = csv.reader(io.TextIOWrapper(r, "utf-8", newline="")), 0
        if next(rows, None) != ["imdb", "series", "place", "en", "mul"]:
            raise CatalogueError("Wikidata's answer is not the list of film series")
        for n, row in enumerate(rows, 1):
            if len(row) != 5:                           # its error, after the rows it had until then
                raise CatalogueError("Wikidata's list of film series was cut off")
            yield row[0], row[1], row[3] or row[4], row[2]
        if not n:
            raise CatalogueError("Wikidata's list of film series is empty")


def _own(ids):
    return {id for id in ids if isinstance(id, str) and re.fullmatch(r"tt\d+", id, re.ASCII)}


def _whole(cell):
    return int(cell) if cell.isdigit() else None


def _rows(name, lines, by, columns, wanted):
    """(id, the cells of `columns`) of each line whose id in the column `by` is wanted. The lists have millions of lines:
    one that isn't wanted is left as early as possible."""
    lines, wanted = lines(name), {id.encode() for id in wanted}
    head = next(lines, b"").decode("utf-8", "replace").split("\t")
    if missing := [c for c in (by, *columns) if c not in head]:
        raise CatalogueError(f"IMDb's list {name} has no column {', '.join(missing)}")
    key, at = head.index(by), [head.index(c) for c in columns]
    for line in lines:
        if line.split(b"\t", key + 1)[key] in wanted:
            cells = line.decode("utf-8", "replace").split("\t")
            yield cells[key], *("" if cells[n] == "\\N" else cells[n] for n in at)


def gather(lines, series, keep, now):
    """The file's content. lines(name): the lines of one of IMDb's lists, as bytes without their ends, its head first. series: rows as _series
    gives them. keep: the ids of the library's titles; nothing else is kept."""
    own = _own(keep)
    rated = {id: (float(score), int(votes)) for id, score, votes in
             _rows("title.ratings", lines, "tconst", ("averageRating", "numVotes"), own)}
    titles = {}
    for id, form, name, original, year, end, minutes, genres in _rows(
            "title.basics", lines, "tconst",
            ("titleType", "primaryTitle", "originalTitle", "startYear", "endYear", "runtimeMinutes", "genres"), own):
        if form in KINDS and name:
            score, votes = rated.get(id, (None, 0))
            titles[id] = Found(id, KINDS[form], name, original, _whole(year), _whole(end),
                               tuple(dict.fromkeys(GENRES[g] for g in genres.split(",") if g in GENRES)),
                               _whole(minutes), None, score, votes, ())
    if len(titles) * 2 < len(own):
        raise CatalogueError(f"IMDb's lists have only {len(titles)} of the library's {len(own)} titles")
    makers = {id: [p for p in (directors if titles[id].kind == "film" else writers).split(",") if p][:MAKERS]
              for id, directors, writers in _rows("title.crew", lines, "tconst", ("directors", "writers"), titles)}
    names = dict(_rows("name.basics", lines, "nconst", ("primaryName",), {p for some in makers.values() for p in some}))
    seasons = {}
    for id, season in _rows("title.episode", lines, "parentTconst", ("seasonNumber",),
                            [id for id, t in titles.items() if t.kind == "show"]):
        if season.isdigit() and int(season):
            seasons.setdefault(id, set()).add(season)
    sets = {}
    for id, which, name, place in series:
        if id in titles and name:
            sets.setdefault(which, {"name": name, "parts": {}})["parts"].setdefault(id, _whole(place))
    return {"loaded": now, "asked": sorted(own), "sets": list(sets.values()), "titles": [
        {**asdict(t), "seasons": len(seasons[id]) if id in seasons else None,
         "makers": [names[p] for p in makers.get(id, ()) if p in names]} for id, t in titles.items()]}


# ---- the catalogue -----------------------------------------------------------------------
class Catalogue:
    """Any thread may ask. Without a file nothing is known, and nothing fails."""

    def __init__(self, folder, clock=time.time, lists=LISTS, wikidata=WIKIDATA):
        self.path, self.clock, self.lists, self.wikidata = os.path.join(folder, FILE), clock, lists, wikidata
        self._read = (None, (None, {}, {}, set()))             # the file it was, and what is in it

    def _known(self):
        """(when it was loaded, {id: Found}, {id: (Set, …)}, the ids it was asked for) of the file as it is now."""
        try:
            st = os.stat(self.path)
            version = (st.st_ino, st.st_mtime_ns, st.st_size)
            if version != self._read[0]:
                with open(self.path, encoding="utf-8") as f:
                    data = json.load(f)
                titles = {t["id"]: Found(**{**t, "genres": tuple(t["genres"]), "makers": tuple(t["makers"])}) for t in data["titles"]}
                sets = {}
                for s in sorted(data["sets"], key=lambda s: (len(s["parts"]), s["name"])):
                    parts = tuple(sorted(s["parts"].items(), key=lambda p: (p[1] is None, p[1] or 0, titles[p[0]].year or 0, p[0])))
                    for id, place in parts:
                        sets[id] = (*sets.get(id, ()), Set(s["name"], place, parts))
                self._read = (version, (data["loaded"], titles, sets, set(data["asked"])))
            return self._read[1]
        except (OSError, ValueError, KeyError, TypeError):      # none yet, or one of another version
            return None, {}, {}, set()

    def get(self, id):
        return self._known()[1].get(id)

    def many(self, ids):
        """{id: Found} of those it knows, in the order they are asked for."""
        known = self._known()[1]
        return {id: known[id] for id in ids if id in known}

    def sets(self, ids):
        """{id: (Set, …)} of the films that are in a series; of several, the one the library has the fewest films of first."""
        known = self._known()[2]
        return {id: known[id] for id in ids if id in known}

    def age(self):
        """How many days ago the lists were read; None before the first time."""
        loaded = self._known()[0]
        return None if loaded is None else int((self.clock() - loaded) // DAY)

    def new(self, ids):
        """Those that the lists were not asked for yet. A title they don't have is not new the next time."""
        return _own(ids) - self._known()[3]

    def load(self, keep, streaming=lambda: False):
        """Read the lists for these ids and put the new file in the old one's place; says what it read. Whatever goes wrong
        with IMDb's, the old file stays. Without Wikidata's, its film series do."""
        looked = None

        def look():
            nonlocal looked
            now = self.clock()
            if looked is None or now - looked >= LOOK_S:
                looked = now
                if streaming():
                    raise Stopped
        try:
            own = _own(keep)
            series, missed = [row for row in _series(self.wikidata) if row[0] in own], ""
        except BROKEN as e:
            series = [(id, (s.name, s.parts), s.name, str(s.place))
                      for id, some in self._known()[2].items() for s in some]
            missed = f"; the film series are the last ones ({type(e).__name__}: {e})"
        try:
            data = gather(lambda name: _unpacked(f"{self.lists}{name}.tsv.gz", look), series, keep, self.clock())
        except BROKEN as e:
            raise CatalogueError(f"{type(e).__name__}: {e}") from e
        new = self.path + ".new"
        with open(new, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False)
        os.chmod(new, 0o600)                            # the NAS's nightly copy skips what only its owner can read
        os.replace(new, self.path)
        return f"{len(data['titles'])} titles{missed}"


class Weekly:
    """Loads the catalogue once a week, or the next night when the library has new titles: at the owner's night, and never
    while somebody streams. clock: an OwnerClock."""

    def __init__(self, catalogue, store, keep, streaming, log, clock):
        self.catalogue, self.store, self.keep, self.streaming, self.log, self.clock = catalogue, store, keep, streaming, log, clock

    def tick(self):
        now, age = self.clock.clock(), self.catalogue.age()
        if self.clock.now().hour not in NIGHT or now < self.store.get("catalogue.next", 0) or self.streaming():
            return
        keep = self.keep()
        if not keep or (age is not None and age < 7 and not self.catalogue.new(keep)):
            return
        self.store.put("catalogue.next", now + 20 * 3600)       # first: a service that is killed in a load must not begin again
        try:
            read = self.catalogue.load(keep, self.streaming)
        except Stopped:
            self.store.put("catalogue.next", now + 3600)
            return
        except CatalogueError as e:
            self.log(f"catalogue: not read, the last one stays: {e}")
            since = self.store.get("catalogue.failing") or now
            self.store.put("catalogue.failing", since)
            if now - since >= 21 * DAY:
                attention_post(self.store, "catalogue", "Facts about films and shows are out of date",
                               f"IMDb's lists could not be read for three weeks. The last error: {e}", self.clock.clock)
            return
        self.store.put("catalogue.failing", None)
        attention_clear(self.store, "catalogue")
        self.log(f"catalogue: read, {read}")

    def run(self):
        while True:
            try:
                self.tick()
            except Exception as e:
                self.log(f"catalogue: {type(e).__name__}: {e}")
            time.sleep(600)
