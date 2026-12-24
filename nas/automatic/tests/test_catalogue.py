"""What is known of the library's titles, from made-up lists in IMDb's format and made-up series in Wikidata's."""
import gzip
import http.server
import json
import os
import tempfile
import threading
import types
import unittest
import urllib.parse
from datetime import datetime
from unittest import mock
from zoneinfo import ZoneInfo

from automatic.catalogue import Catalogue, CatalogueError, Found, Set, Stopped, Weekly, gather
from automatic.decider.clock import OwnerClock
from automatic.store import Store

HEADS = {
    "title.ratings": "tconst averageRating numVotes",
    "title.basics": "tconst titleType primaryTitle originalTitle isAdult startYear endYear runtimeMinutes genres",
    "title.crew": "tconst directors writers",
    "name.basics": "nconst primaryName birthYear deathYear primaryProfession knownForTitles",
    "title.episode": "tconst parentTconst seasonNumber episodeNumber",
}


def lines(name, rows, head=None):
    """A list as IMDb writes it: tabs between the cells, \\N where there is nothing."""
    cells = [(head or HEADS[name]).split()] + [["\\N" if c is None else str(c) for c in row] for row in rows]
    return ["\t".join(row).encode() for row in cells]


def zipped(some):
    return gzip.compress(b"".join(line + b"\n" for line in some))


class Lists:
    """Made-up titles. Each one adds its line to every list it belongs in."""

    def __init__(self):
        self.rows = {name: [] for name in HEADS}
        self.people = {}
        self.series = []

    def add(self, n, name, year, genres="Drama", *, kind="movie", score=7.0, votes=5000, original=None, adult=0, end=None,
            minutes=100, directors=(), writers=(), seasons=()):
        tt = f"tt{n:07d}"
        if votes:
            self.rows["title.ratings"].append((tt, score, votes))
        self.rows["title.basics"].append((tt, kind, name, original or name, adult, year, end, minutes, genres))
        ids = [",".join(self._person(p) for p in some) or None for some in (directors, writers)]
        self.rows["title.crew"].append((tt, *ids))
        for season in seasons:
            for number in (1, 2):
                self.rows["title.episode"].append((f"tt{9000000 + len(self.rows['title.episode'])}", tt, season, number))
        return tt

    def _person(self, name):
        if name not in self.people:
            self.people[name] = f"nm{len(self.people) + 1:07d}"
            self.rows["name.basics"].append((self.people[name], name, 1950, None, "director", None))
        return self.people[name]

    def in_series(self, name, *parts, id=None):
        """parts: (tt, the place as Wikidata writes it, "" when it has none)."""
        id = id or f"Q{len(self.series) + 1}"
        self.series += [(tt, id, name, place) for tt, place in parts]

    def open(self, name):
        return iter(lines(name, self.rows[name]))

    def ids(self):
        return [row[0] for row in self.rows["title.basics"]]


class CatalogueCase(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder, self.lists, self.now = folder.name, Lists(), 1_800_000_000.0
        self.catalogue = Catalogue(self.folder, clock=lambda: self.now)

    def filled(self, keep=None):
        """keep: the library's ids; without it, every made-up title is one of the library's."""
        self.write(self.lists.open, self.lists.ids() if keep is None else keep)
        return self.catalogue

    def write(self, opened, keep):
        with open(os.path.join(self.folder, "catalogue.json"), "w", encoding="utf-8") as f:
            json.dump(gather(opened, self.lists.series, keep, self.now), f)


class WhatIsKept(CatalogueCase):
    def test_a_film_has_every_fact(self):
        tt = self.lists.add(1234567, "The Copper Tide", 1994, "Crime,Drama,Sci-Fi", score=8.1, votes=20000, minutes=142,
                            original="La marée de cuivre", directors=("Ada Brook",), writers=("Cy Dale",))
        self.assertEqual(self.filled().get(tt), Found(
            id="tt1234567", kind="film", title="The Copper Tide", original="La marée de cuivre", year=1994, end=None,
            genres=("crime", "drama", "science fiction"), minutes=142, seasons=None, score=8.1, votes=20000, makers=("Ada Brook",)))

    def test_a_show_has_its_seasons_its_last_year_and_its_writers(self):
        tt = self.lists.add(12345678, "Harbor Nine", 2008, "Comedy", kind="tvSeries", end=2013, minutes=45,
                            directors=("Ada Brook",), writers=("Cy Dale", "Di Epps"), seasons=(0, 1, 2, 4, None))
        found = self.filled().get(tt)
        self.assertEqual((found.id, found.kind, found.end, found.seasons, found.makers),
                         ("tt12345678", "show", 2013, 3, ("Cy Dale", "Di Epps")))

    def test_the_kinds_that_are_films_and_shows(self):
        ids = {kind: self.lists.add(n, kind, 2000, kind=kind) for n, kind in enumerate(
            ("movie", "tvMovie", "short", "tvSpecial", "video", "tvSeries", "tvMiniSeries", "tvEpisode", "videoGame"), 1)}
        got = self.filled().many(ids.values())
        self.assertEqual({kind: got[tt].kind for kind, tt in ids.items() if tt in got},
                         {**dict.fromkeys(("movie", "tvMovie", "short", "tvSpecial", "video"), "film"), "tvSeries": "show", "tvMiniSeries": "show"})

    def test_only_the_librarys_titles_are_kept_whatever_their_votes(self):
        few, unrated = self.lists.add(1, "Few", 2000, votes=12, score=6.5), self.lists.add(2, "Nobody Voted", 2000, votes=0)
        other = self.lists.add(3, "Famous", 2000, votes=900000, directors=("Ada Brook",))
        got = self.filled(keep=[few, unrated, "", None, "tvdb:5"]).many([few, unrated, other])
        self.assertEqual({tt: (f.score, f.votes) for tt, f in got.items()}, {few: (6.5, 12), unrated: (None, 0)})
        with open(os.path.join(self.folder, "catalogue.json"), encoding="utf-8") as f:
            self.assertNotRegex(f.read(), "Famous|Ada Brook")

    def test_at_most_three_makers_in_their_order(self):
        tt = self.lists.add(1, "Many Hands", 2000, directors=("D One", "C Two", "B Three", "A Four"))
        self.assertEqual(self.filled().get(tt).makers, ("D One", "C Two", "B Three"))

    def test_genres_that_ai_pages_have_no_word_for_are_left_out(self):
        tt = self.lists.add(1, "The Long Match", 2000, "Biography,Music,Musical,Sport")
        none = self.lists.add(2, "No Genre", 2000, None)
        got = self.filled().many([tt, none])
        self.assertEqual((got[tt].genres, got[none].genres), (("music",), ()))

    def test_what_a_list_does_not_say_is_none(self):
        tt = self.lists.add(1, "Bare", None, None, minutes=None)
        found = self.filled().get(tt)
        self.assertEqual((found.year, found.minutes, found.makers), (None, None, ()))

    def test_a_list_without_a_column_it_needs_is_refused_by_name(self):
        changed = {"title.basics": HEADS["title.basics"].replace("runtimeMinutes", "runtime")}
        with self.assertRaisesRegex(CatalogueError, "title.basics.*runtimeMinutes"):
            gather(lambda name: iter(lines(name, [], changed.get(name))), (), ["tt0000001"], self.now)

    def test_a_new_column_and_another_order_change_nothing(self):
        tt = self.lists.add(1, "The Copper Tide", 1994, votes=2000)
        def turned(name):
            order = HEADS[name].split()
            rows = [dict(zip(order, r)) | {"new": "x"} for r in self.lists.rows[name]]
            head = ["new", *reversed(order)]
            return iter(lines(name, [[r[c] for c in head] for r in rows], " ".join(head)))
        self.write(turned, [tt])
        self.assertEqual((self.catalogue.get(tt).title, self.catalogue.get(tt).votes), ("The Copper Tide", 2000))


class Asking(CatalogueCase):
    def test_without_a_catalogue_nothing_is_known(self):
        c = self.catalogue
        self.assertEqual((c.get("tt0000001"), c.many(["tt0000001"]), c.sets(["tt0000001"]), c.age()), (None, {}, {}, None))
        self.assertEqual(os.listdir(self.folder), [])

    def test_many_answers_for_hundreds_and_leaves_out_what_it_does_not_know(self):
        ids = [self.lists.add(n, f"Title {n}", 2000, directors=(f"Maker {n}",)) for n in range(1, 1201)]
        got = self.filled().many([*ids, "tt9999999", "", None, "nonsense"])
        self.assertEqual(list(got), ids)
        self.assertEqual({(f.title, f.makers) for f in got.values()}, {(f"Title {n}", (f"Maker {n}",)) for n in range(1, 1201)})

    def test_an_id_that_is_none_is_no_title(self):
        self.lists.add(1, "One", 2000)
        self.assertEqual([self.filled().get(x) for x in ("", None, "tt", "1", "tt1x", "nm0000001")], [None] * 6)

    def test_a_file_of_another_version_counts_as_none(self):
        self.lists.add(1, "One", 2000)
        for text in ("", "[]", '{"loaded": 1, "titles": [{"id": "tt0000001"}], "sets": []}'):
            with self.subTest(text), open(os.path.join(self.folder, "catalogue.json"), "w") as f:
                f.write(text)
                f.flush()
                self.assertEqual((self.catalogue.get("tt0000001"), self.catalogue.age()), (None, None))
        self.assertEqual(self.filled().get("tt0000001").title, "One")

    def test_age_is_in_days(self):
        self.lists.add(1, "One", 2000)
        self.filled()
        self.now += 3.5 * 86400
        self.assertEqual(self.catalogue.age(), 3)


class Sets(CatalogueCase):
    def test_a_film_has_its_set_its_place_and_the_parts_the_library_has(self):
        one, two, four = (self.lists.add(n, f"Tide {n}", 2000 + n) for n in (1, 2, 4))
        self.lists.in_series("Tide", (four, "4"), (two, "2"), ("tt0000003", "3"), (one, "1"))
        parts = ((one, 1), (two, 2), (four, 4))
        self.assertEqual(self.filled().sets([two, one, "tt0000003", "tt9999999", None]),
                         {two: (Set("Tide", 2, parts),), one: (Set("Tide", 1, parts),)})

    def test_a_place_that_is_no_number_is_none_and_comes_last_by_year(self):
        late, early, placed = self.lists.add(1, "Late", 2010), self.lists.add(2, "Early", 1990), self.lists.add(3, "Placed", 2020)
        self.lists.in_series("Reef", (late, ""), (early, "2-3"), (placed, "7"))
        self.assertEqual(self.filled().sets([late])[late], (Set("Reef", None, ((placed, 7), (early, None), (late, None))),))

    def test_a_film_of_two_sets_has_both_the_smaller_one_first(self):
        a, b, c = (self.lists.add(n, f"Film {n}", 2000 + n) for n in (1, 2, 3))
        self.lists.in_series("Everything", (a, "1"), (b, "2"), (c, "3"))
        self.lists.in_series("Small", (a, "1"), (b, "2"))
        got = self.filled().sets([a, c])
        self.assertEqual({tt: [s.name for s in some] for tt, some in got.items()}, {a: ["Small", "Everything"], c: ["Everything"]})

    def test_a_set_without_a_name_and_a_film_named_twice(self):
        a, b = self.lists.add(1, "One", 2001), self.lists.add(2, "Two", 2002)
        self.lists.in_series("", (a, "1"), (b, "2"))
        self.lists.in_series("Pair", (a, "1"), (a, "5"), (b, "2"))
        self.assertEqual(self.filled().sets([a]), {a: (Set("Pair", 1, ((a, 1), (b, 2))),)})


class Server(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        body = self.server.answer(self)
        self.send_response(body if isinstance(body, int) else 200)
        self.send_header("Content-Length", str(0 if isinstance(body, int) else len(body)))
        self.end_headers()
        if not isinstance(body, int):
            self.wfile.write(body)

    def log_message(self, *a):
        pass


class LoadCase(CatalogueCase):
    """IMDb's and Wikidata's answers, from a server of this test's own."""

    def setUp(self):
        super().setUp()
        self.asked, self.instead = [], {}
        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Server)
        srv.answer = self.answer
        threading.Thread(target=srv.serve_forever, args=(0.01,), daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        at = f"http://127.0.0.1:{srv.server_address[1]}/"
        self.catalogue = Catalogue(self.folder, clock=lambda: self.now, lists=at, wikidata=at + "sparql")
        self.one, self.two = (self.lists.add(n, f"Tide {n}", 2000 + n, directors=("Ada Brook",)) for n in (1, 2))
        self.lists.in_series("Tide", (self.one, "1"), (self.two, "2"))

    def answer(self, request):
        path = urllib.parse.urlsplit(request.path).path.strip("/")
        self.asked.append((path, request.headers["User-Agent"]))
        if path in self.instead:
            return self.instead[path]
        if path == "sparql":
            return self.series()
        return zipped(self.lists.open(path.removesuffix(".tsv.gz")))

    def series(self):
        return "\r\n".join(["imdb,series,place,en,mul"] + [
            f"{tt},http://www.wikidata.org/entity/{id},{place},{name}," for tt, id, name, place in self.lists.series] + [""]).encode()

    def files(self):
        return sorted(os.listdir(self.folder))


class Loading(LoadCase):
    def test_a_load_brings_the_librarys_titles_and_their_sets(self):
        self.lists.add(3, "Not Here", 2003, votes=900000)
        self.catalogue.load([self.one, self.two])
        self.assertEqual({tt: (f.title, f.makers) for tt, f in self.catalogue.many([self.one, self.two, "tt0000003"]).items()},
                         {self.one: ("Tide 1", ("Ada Brook",)), self.two: ("Tide 2", ("Ada Brook",))})
        self.assertEqual(self.catalogue.sets([self.one])[self.one][0].name, "Tide")
        self.assertEqual((self.catalogue.age(), self.files()), (0, ["catalogue.json"]))

    def test_nothing_that_is_asked_says_what_the_library_has(self):
        self.catalogue.load([self.one, self.two])
        self.assertEqual(self.asked, [(p, "Magnet") for p in ("sparql", "title.ratings.tsv.gz", "title.basics.tsv.gz", "title.crew.tsv.gz",
                                                              "name.basics.tsv.gz", "title.episode.tsv.gz")])

    def test_the_file_is_its_owners_alone_so_the_nightly_copy_skips_it(self):
        self.catalogue.load([self.one])
        self.assertEqual(os.stat(os.path.join(self.folder, "catalogue.json")).st_mode & 0o777, 0o600)

    def test_a_list_longer_than_one_read_loses_no_line(self):
        ids = [self.lists.add(n, os.urandom(40).hex(), 2000) for n in range(10, 9000)]
        self.catalogue.load(ids)
        self.assertEqual(len(self.catalogue.many(ids)), len(ids))

    def test_what_fails_keeps_the_old_file_and_leaves_nothing_behind(self):
        self.catalogue.load([self.one, self.two])
        whole = zipped(self.lists.open("title.crew"))
        basics = lines("title.basics", self.lists.rows["title.basics"])
        for name, path, body in (
                ("a list cut off in the middle", "title.crew.tsv.gz", whole[:len(whole) // 2]),
                ("a list cut off in its last bytes", "title.crew.tsv.gz", whole[:-4]),
                ("a list in two parts", "title.crew.tsv.gz", whole + whole),
                ("no list at all", "title.crew.tsv.gz", 404),
                ("a page in place of a list", "title.crew.tsv.gz", b"<html>later</html>"),
                ("a changed column", "title.basics.tsv.gz", zipped([basics[0].replace(b"runtimeMinutes", b"runtime"), *basics[1:]])),
                ("a line with too little", "title.basics.tsv.gz", zipped([*basics, b"tt0000002\tmovie"])),
                ("a list without our titles", "title.basics.tsv.gz", zipped(basics[:1]))):
            with self.subTest(name):
                self.instead = {path: body}
                self.now += 86400
                with self.assertRaises(CatalogueError):
                    self.catalogue.load([self.one, self.two])
                self.assertEqual((self.files(), self.catalogue.get(self.one).title), (["catalogue.json"], "Tide 1"))
        self.assertEqual(self.catalogue.age(), 8)

    def test_without_wikidata_the_facts_are_new_and_the_sets_stay(self):
        three = self.lists.add(3, "Tide 3", 2003)
        self.lists.in_series("Other", (self.one, ""), (three, "2"))
        self.lists.in_series("Tide", (three, "1"))      # another series of the same name
        before = self.catalogue
        self.assertEqual(before.load([self.one, self.two, three]), "3 titles")
        sets = before.sets([self.one, self.two, three])
        self.assertEqual([len(some) for some in sets.values()], [2, 1, 2])
        head = b"imdb,series,place,en,mul\r\n"
        for name, body, why in (("too many questions", 429, "429"), ("a page", b"<html>\n", "not the list"), ("nothing", b"", "not the list"),
                                ("no series", head, "empty"), ("no end", head + b"x" * 200_000, "field"), ("out of time in the middle", self.series() + b"java.TimeoutException\n", "cut off")):
            with self.subTest(name):
                self.instead = {"sparql": body}
                self.now += 86400
                self.assertRegex(before.load([self.one, self.two, three]), f"^3 titles; the film series are the last ones.*{why}")
                self.assertEqual((before.age(), before.sets([self.one, self.two, three])), (0, sets))

    def test_a_title_that_left_the_library_leaves_the_kept_sets_too(self):
        self.catalogue.load([self.one, self.two])
        self.instead = {"sparql": 429}
        self.catalogue.load([self.two])
        self.assertEqual(self.catalogue.sets([self.one, self.two]), {self.two: (Set("Tide", 2, ((self.two, 2),)),)})

    def test_a_set_named_for_all_languages_only(self):
        self.instead = {"sparql": f"imdb,series,place,en,mul\r\n{self.one},x/Q1,1,,Tide\r\n{self.two},x/Q2,1,Reef,Riff\r\n".encode()}
        self.catalogue.load([self.one, self.two])
        self.assertEqual([self.catalogue.sets([tt])[tt][0].name for tt in (self.one, self.two)], ["Tide", "Reef"])

    def test_a_last_line_without_its_end_counts(self):
        self.instead = {"title.basics.tsv.gz": gzip.compress(b"\n".join(self.lists.open("title.basics")))}
        self.catalogue.load([self.one, self.two])
        self.assertEqual(self.catalogue.get(self.two).title, "Tide 2")

    def test_what_an_ended_load_left_does_not_disturb_the_next(self):
        with open(os.path.join(self.folder, "catalogue.json.new"), "wb") as f:
            f.write(b"half a file")
        self.catalogue.load([self.one])
        self.assertEqual((self.files(), self.catalogue.get(self.one).title), (["catalogue.json"], "Tide 1"))

    def test_a_stream_that_starts_stops_the_load(self):
        self.catalogue.load([self.one])
        seen = []

        def streaming():
            self.now += 60
            seen.append(1)
            return len(seen) > 3
        with self.assertRaises(Stopped):
            self.catalogue.load([self.one, self.two], streaming)
        self.assertLess(len(self.asked), 12, "it stops where it is, not after the last list")
        self.assertEqual((self.files(), self.catalogue.get(self.two)), (["catalogue.json"], None))

    def test_whether_somebody_streams_is_not_asked_for_every_piece(self):
        seen = []
        self.catalogue.load([self.one], lambda: seen.append(1))
        self.assertEqual(len(seen), 1)


class EachWeek(LoadCase):
    def setUp(self):
        super().setUp()
        self.store = Store(os.path.join(self.folder, "automatic.db"))
        self.addCleanup(self.store.close)
        self.streams, self.log = False, []
        self.now = datetime(2027, 3, 1, 3, 30, tzinfo=ZoneInfo("Asia/Tokyo")).timestamp()     # the evening before in UTC
        self.keep = [self.one, self.two]
        self.weekly = Weekly(self.catalogue, self.store, lambda: self.keep, lambda: self.streams, self.log.append,
                             OwnerClock("Asia/Tokyo", lambda: self.now))

    def loads(self):
        before = self.asked.count(("title.basics.tsv.gz", "Magnet"))
        self.weekly.tick()
        return self.asked.count(("title.basics.tsv.gz", "Magnet")) - before

    def notices(self):
        return [n["title"] for n in (self.store.get("attention.posted") or {}).values()]

    def test_the_first_night_and_then_once_a_week(self):
        self.assertEqual(self.loads(), 1)
        week = []
        for _ in range(15):
            self.now += 86400
            week.append(self.loads())
        self.assertEqual([n for n, loaded in enumerate(week, 1) if loaded], [7, 14])

    def test_only_in_the_owners_night(self):
        start = self.now
        for hours, loaded in ((-1.75, 0), (6, 0), (12, 0), (18, 0), (22.25, 0), (22.75, 1)):      # it is 03:30 for the owner
            self.now = start + hours * 3600
            self.assertEqual(self.loads(), loaded, hours)

    def test_new_titles_do_not_wait_for_the_week_but_for_the_next_night(self):
        three = self.lists.add(3, "Tide 3", 2003)
        self.keep = [self.one]
        self.assertEqual(self.loads(), 1)
        self.keep = [self.one, self.two, three]
        self.now += 3600
        self.assertEqual(self.loads(), 0, "not twice in one night")
        self.now += 86400 - 3600
        self.assertEqual((self.loads(), len(self.catalogue.many(self.keep))), (1, 3))
        self.now += 86400
        self.keep = [self.one]
        self.assertEqual(self.loads(), 0, "one that left is no reason")

    def test_a_title_the_lists_do_not_have_is_asked_for_once_a_week(self):
        self.keep = [self.one, "tt7777777", "tt77x"]
        week = []
        for _ in range(8):
            week.append(self.loads())
            self.now += 86400
        self.assertEqual(week, [1, 0, 0, 0, 0, 0, 0, 1])

    def test_not_while_somebody_streams_and_not_without_a_library(self):
        self.streams = True
        self.assertEqual(self.loads(), 0)
        self.streams, self.keep = False, []
        self.assertEqual(self.loads(), 0)
        self.keep = [self.one]
        self.assertEqual(self.loads(), 1)

    def test_stopped_by_a_stream_it_tries_again_an_hour_later(self):
        answers = iter([False, True])                   # nobody at the start, somebody at the first list
        self.weekly.streaming = lambda: next(answers, False)
        self.weekly.tick()
        self.assertIsNone(self.catalogue.age())
        self.now += 1800
        self.assertEqual(self.loads(), 0)
        self.now += 1800
        self.assertEqual((self.loads(), self.catalogue.age()), (1, 0))

    def test_a_failed_load_waits_for_the_next_night(self):
        self.instead = {"title.crew.tsv.gz": 503}
        self.assertEqual(self.loads(), 1)
        self.now += 5400
        self.assertEqual(self.loads(), 0)
        self.now += 86400 - 5400
        self.instead = {}
        self.assertEqual((self.loads(), self.catalogue.age()), (1, 0))
        self.assertIn("503", " ".join(self.log))

    def test_a_load_the_service_was_killed_in_does_not_start_again_the_same_night(self):
        with mock.patch.object(self.catalogue, "load", side_effect=SystemExit), self.assertRaises(SystemExit):
            self.weekly.tick()
        self.now += 5400
        self.assertEqual(self.loads(), 0)
        self.now += 86400 - 5400
        self.assertEqual((self.loads(), self.catalogue.age()), (1, 0))

    def test_three_weeks_without_a_load_give_a_notice_that_goes_with_the_next_good_one(self):
        self.instead = {"title.crew.tsv.gz": 503}
        for _ in range(21):
            self.weekly.tick()
            self.now += 86400
        self.assertEqual(self.notices(), [])
        self.weekly.tick()
        self.assertEqual(self.notices(), ["Facts about films and shows are out of date"])
        self.instead = {}
        self.now += 86400
        self.weekly.tick()
        self.assertEqual(self.notices(), [])
        self.instead = {"title.crew.tsv.gz": 503}
        self.now += 8 * 86400
        self.weekly.tick()
        self.assertEqual(self.notices(), [], "it counts from the start again")


class Startup(CatalogueCase):
    def start(self, value):
        import automatic.__main__ as main
        store, started = Store(os.path.join(self.folder, "automatic.db")), []
        store.nfo_ids_set("/library/One", ["imdb://tt0000001", "tvdb://5"])
        store.nfo_ids_set("/library/One again", ["imdb://tt0000001"])
        store.nfo_ids_set("/library/Two", ["imdb://tt0000002"])
        api = types.SimpleNamespace(streaming=lambda: False)
        with mock.patch.dict(os.environ, {"CATALOGUE": value}), \
                mock.patch.object(main.threading, "Thread", lambda target, **k: types.SimpleNamespace(start=lambda: started.append(target.__self__))):
            main.start_catalogue(store, api, self.folder)
        return api, started

    def test_it_reads_the_lists_only_when_it_is_switched_on(self):
        for value in ("", "false", "yes"):
            api, started = self.start(value)
            self.assertEqual((started, api.catalogue.many(["tt0000001"])), ([], {}), value)

    def test_it_asks_for_every_imdb_id_of_the_library_once(self):
        with mock.patch.dict(os.environ, {"OWNER_TZ": "Asia/Tokyo"}):
            api, (weekly,) = self.start("true")
        self.assertEqual(str(weekly.clock.zone), "Asia/Tokyo")
        self.assertIs(weekly.catalogue, api.catalogue)
        self.assertEqual(sorted(weekly.keep()), ["tt0000001", "tt0000002"])


if __name__ == "__main__":
    unittest.main()
