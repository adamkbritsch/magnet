"""What is known about each title: a made-up Plex, play log and .nfo files."""
import os
import shutil
import tempfile
import unittest
from dataclasses import replace
from datetime import datetime, timezone
from unittest import mock
from urllib.parse import parse_qsl, urlsplit

from automatic.decider import facts as facts_module
from automatic.decider.clock import OwnerClock
from automatic.decider.facts import Gatherer, NotKnown
from automatic.decider.known import Known
from automatic.decider.tag import Tags
from automatic.nfo.doc import Episode, Link, MadeFrom, MovieDoc, NfoUnreadable, Quality, Season, ShowDoc, Version
from automatic.nfo.paths import Paths, Roots
from automatic.plays import Libraries
from automatic.store import Store
from test_decider_known import Catalogue

NOW, DAY, GB = datetime(2027, 4, 20, 12, tzinfo=timezone.utc).timestamp(), 86400, 10 ** 9
FILMS, SHOWS = "/queue/Disk1/movies-automated", "/queue/Disk1/tv-automated"
OWN_FILMS, OWN_SHOWS = "/queue/Disk2/Movies", "/queue/Disk2/TV-Shows"


def film_doc(*versions, links=()):
    return MovieDoc(versions=list(versions), links=list(links))


class Plex:
    """Its lists, cut as Plex cuts them: they name two collections of a title, and no folder of a show. A title that is asked for
    itself is looked at again when its folder is newer, and may get other pictures: that is a failure here."""

    def __init__(self):
        self.items, self.asked, self.sections = {}, [], {"Movies": "2", "TV Shows": "4", "Home Videos": "15"}
        self.every = self.whole = False         # it takes no notice of show.id, or of the page's size
        self.between = lambda: None             # what happens after each of its answers
        self.more = []                          # collections beside those its titles name

    def add(self, section, key, **item):
        self.items[str(key)] = {"section": section, "ratingKey": str(key), "addedAt": NOW - 400 * DAY, **item}

    def get(self, path):
        self.asked.append(path)
        url = urlsplit(path)
        _, library, sections, section, what = url.path.split("/")
        if (library, sections) != ("library", "sections"):
            raise AssertionError(f"more than a list was asked for: {path}")
        q, here = dict(parse_qsl(url.query)), [item for item in self.items.values() if item["section"] == section]
        named = lambda item: [t["tag"] for t in item.get("Collection") or ()]
        tags = {str(700 + n): name for n, name in enumerate(sorted({name for item in here for name in named(item)}))}
        if what == "collection":
            return {"size": len(tags), "Directory": [{"key": key, "title": name} for key, name in tags.items()]}
        left_out = {"section", "Location", *q["excludeFields"].split(","), *q["excludeElements"].split(","), *["Guid"] * ("includeGuids" not in q)}
        if what == "collections":
            rows = [{"ratingKey": f"9{key}", "title": name, "childCount": sum(name in named(item) for item in here)} for key, name in tags.items()] + self.more
        elif q.get("type") == "4":
            rows = [{"type": "episode", "grandparentRatingKey": item["ratingKey"], "Media": [{"Part": [{"file": f"{at['path']}/Season 01/{n}.mkv"}]}]}
                    for item in here if item["type"] == "show" and (self.every or item["ratingKey"] == q["show.id"])
                    for n, at in enumerate(item["Location"])]
        else:
            rows = [{k: v[:2] if k == "Collection" else v for k, v in item.items() if k not in left_out}
                    for item in here if "collection" not in q or tags.get(q["collection"]) in named(item)]
        start = int(q["X-Plex-Container-Start"])
        self.between()
        return {"totalSize": len(rows), "Metadata": rows if self.whole else rows[start:start + int(q["X-Plex-Container-Size"])]}


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp)
        self.store, self.plex, self.docs, self.genres, self.sizes = Store(os.path.join(tmp, "s.db")), Plex(), {}, {}, {}
        self.addCleanup(self.store.close)
        self.at, self.waited, self.told = NOW, [], []
        self.clock = OwnerClock("", lambda: self.at)
        self.libraries = Libraries(("Movies", "TV Shows"), lambda: self.plex.sections)

    def read(self, folder):
        doc = self.docs[folder]
        if isinstance(doc, Exception):
            raise doc
        return doc

    def gatherer(self):
        paths = Paths({"/queue/Disk1": "/host1", "/queue/Disk2": "/host2"}, {"/host1": "/data/disk1", "/host2": "/data/disk2"})
        return Gatherer(self.store, self.plex.get, self.libraries, paths, lambda: Roots([FILMS, OWN_FILMS], [SHOWS, OWN_SHOWS]), self.read,
                        Tags(self.store, "1", clock=self.clock), "1", self.clock, Known(Catalogue(**{i: (g, 7.0, 10) for i, g in self.genres.items()})),
                        wait=lambda: self.waited.append(1), size=lambda folder: self.sizes.get(folder, 0), films=self.told.append)

    def gather(self, at=None):
        return self.gatherer().gather(at)

    def tags(self, names):
        return [{"tag": name} for name in names]

    def film(self, key, title, root=FILMS, year=2019, genres=("drama",), doc=True, size=20, folder=None, **item):
        folder = folder or f"{root}/{title} ({year})"
        data = folder.replace("/queue/Disk", "/data/disk")
        self.plex.add("2", key, type="movie", guid=f"plex://movie/{key}", title=title, year=year, duration=6_000_000, Genre=self.tags(["Western"]),
                      Collection=self.tags(item.pop("collections", ())), Guid=[{"id": f"imdb://tt{key}"}],
                      Media=[{"Part": [{"file": f"{data}/{title}.mkv", "size": size * GB}]}], **item)
        self.genres[f"tt{key}"] = genres
        self.index(folder, "movie", f"tt{key}")
        if doc is True:
            doc = film_doc(Version(file=f"{title}.mkv", size=size * GB, redownload=97, covered_by="L1"), links=[Link(id="L1")])
        self.docs[folder] = doc
        return folder

    def show(self, key, title, root=SHOWS, doc=None, places=None, year=2016, genres=("comedy",), seen=0, **item):
        folder = f"{root}/{title} ({year})"
        places = places or [folder]
        self.plex.add("4", key, type="show", guid=f"plex://show/{key}", title=title, year=year, duration=1_800_000, Genre=self.tags(["Western"]),
                      Guid=[{"id": f"tvdb://{key}"}, {"id": f"imdb://tt{key}"}], leafCount=4, viewedLeafCount=seen, childCount=2,
                      Location=[{"path": p.replace("/queue/Disk", "/data/disk")} for p in places], **item)
        self.genres[f"tt{key}"] = genres
        for place in places:
            self.index(place, "show", str(key), "tvdb")
        self.docs[folder] = doc or ShowDoc(seasons=[
            Season(1, "Season 01", [Episode("S01E01", file="a.mkv", size=2 * GB, covered_by="L1"), Episode("S01E02", file="b.mkv", size=3 * GB, covered_by="L1")], 95),
            Season(2, "Season 02", [Episode("S02E01", file="c.mkv", size=4 * GB, covered_by="L1 L2"), Episode("S02E02", on_nas=False)], 84)],
            links=[Link(id="L1"), Link(id="L2")])
        return folder

    def index(self, folder, kind, ident, source="imdb"):
        name = "tvshow.nfo" if kind == "show" else "film.nfo"
        self.store.nfo_index(f"{folder}/{name}", kind, 91, "", 1, 1.0)
        self.store.nfo_ids_set(folder, [f"{source}://{ident}"])

    def play(self, key, days, reached=1.0, account="1", episode=None, minutes=100):
        kind, length = ("episode", 1800) if episode else ("movie", minutes * 60)
        at = NOW - days * DAY
        self.store.play_add(at, kind=kind, guid=f"plex://{'show' if episode else 'movie'}/{key}", section="4" if episode else "2", account_id=account,
                            account=f"viewer-{account}", episode_guid=f"e{key}/{episode}" if episode else "", season=1 if episode else None,
                            episode=episode, duration_s=length, reached_s=length * reached, watched_s=length * reached, last=at + 60)

    def one(self, key, at=None):
        return next(t for t in self.gather(at).titles.values() if t.guid.endswith(f"/{key}"))


class WhatIsRead(Base):
    def test_only_the_named_libraries_are_asked_for(self):
        self.film(11, "Example Film")
        self.plex.add("15", 99, type="movie", guid="plex://movie/99", title="A day at the lake", Media=[])
        facts = self.gather()
        self.assertNotIn("A day at the lake", repr(facts))
        self.assertEqual({p.split("/")[3] for p in self.plex.asked if p.startswith("/library/sections/")}, {"2", "4"})

    def test_a_title_of_the_pool(self):
        folder = self.film(11, "Example Film", genres=("crime", "drama", "thriller"), collections=("One", "Two", "Three"), userRating=8.0)
        t = self.one(11)
        self.assertEqual((t.kind, t.title, t.year, t.minutes, t.folder, t.volume, t.pool, t.bytes, t.added),
                         ("movie", "Example Film", 2019, 100, folder, "/queue/Disk1", True, 20 * GB, NOW - 400 * DAY))
        self.assertEqual((t.genres, t.collections, t.stars), (("crime", "thriller", "drama"), ("One", "Three", "Two"), 4.0))

    def test_every_film_is_told_with_its_folder_and_its_numbers_in_plex(self):
        """Also one of the owner's own; no show, whose .nfo takes Plex's numbers itself."""
        places = [self.film(11, "Example Film"), self.film(12, "Quiet Bay", OWN_FILMS)]
        self.show(21, "Example Show")
        self.gather()
        self.assertEqual(self.told, [[(places[0], "Example Film (2019)", ["imdb://tt11"]), (places[1], "Quiet Bay (2019)", ["imdb://tt12"])]])

    def test_a_past_day_and_half_an_answer_tell_nothing(self):
        self.film(11, "Example Film")
        self.gather(NOW - DAY)
        self.plex.more = [{"ratingKey": "9", "title": "Gone", "childCount": 1}]
        with self.assertRaises(NotKnown):
            self.gather()
        self.assertEqual(self.told, [])

    def test_a_title_the_catalogue_does_not_know_has_no_genres(self):
        self.film(11, "Example Film")
        self.show(21, "Example Show")
        self.genres.clear()
        self.plex.items["21"]["Guid"] = [{"id": "tvdb://21"}]
        self.assertEqual([self.one(key).genres for key in (11, 21)], [(), ()], "Plex's own are never taken")

    def test_a_title_in_a_manual_folder_is_not_in_the_pool(self):
        self.film(11, "Example Film", OWN_FILMS)
        self.show(21, "Example Show", OWN_SHOWS)
        facts = self.gather()
        self.assertEqual([(t.pool, t.units) for t in facts.titles.values()], [(False, {}), (False, {})])
        self.assertEqual((facts.own.films, facts.own.shows), (1, 1))
        self.assertNotIn("/queue", repr(facts.own))
        self.assertNotIn("plex://", repr(facts.own))
        self.assertEqual([p for p in self.plex.asked if "show.id" in p], [], "nothing more is asked about the owner's own titles")

    def test_a_show_that_lies_in_a_manual_folder_too_is_not_in_the_pool(self):
        self.show(21, "Example Show", places=[f"{SHOWS}/Example Show (2016)", f"{OWN_SHOWS}/Example Show (2016)"])
        self.store.nfo_ids_set(f"{OWN_SHOWS}/Example Show (2016)", [])         # the index knows only one of them
        self.assertFalse(self.one(21).pool)

    def test_a_film_in_two_automated_folders_is_not_in_the_pool(self):
        for elsewhere in ("Sky-Hook/x.mkv", "x.mkv"):               # another folder, and none at all
            self.film(11, "Example Film")
            self.plex.items["11"]["Media"].append({"Part": [{"file": f"/data/disk1/movies-automated/{elsewhere}", "size": GB}]})
            facts = self.gather()
            self.assertEqual([(t.pool, t.folder) for t in facts.titles.values()], [(False, "")], elsewhere)
            self.assertEqual(facts.own.films, 0, "nor is it one of the owner's own")

    def test_a_long_list_comes_in_pages(self):
        for n in range(5):
            self.film(10 + n, f"Film {n}", collections=("One", "Two", "Three"))
        with mock.patch.object(facts_module, "PAGE", 2):
            facts = self.gather()
        self.assertEqual([t.collections for t in facts.titles.values()], [("One", "Three", "Two")] * 5)

    def test_a_page_longer_than_was_asked_for_is_not_known(self):
        for n in range(3):
            self.film(10 + n, f"Film {n}")
        self.plex.whole = True
        with mock.patch.object(facts_module, "PAGE", 2), self.assertRaises(NotKnown):
            self.gather()
        self.assertEqual(len([p for p in self.plex.asked if "/2/all?" in p]), 1, "asked again")

    def test_a_list_that_changes_between_its_pages_is_not_known(self):
        """The title after the one that went would be left out, and would lose its collection: the third, which no other list names."""
        for n in range(5):
            self.film(10 + n, f"Film {n}", collections=("One", "Three", "Two"))
        for what in ("includeGuids", "collection=702"):
            films = dict(self.plex.items)
            self.plex.between = lambda: what in self.plex.asked[-1] and self.plex.items.pop("10", None)
            with self.subTest(what), mock.patch.object(facts_module, "PAGE", 2), self.assertRaises(NotKnown):
                self.gather()
            self.plex.items = films

    def test_episodes_that_change_between_the_pages_are_not_known(self):
        """The one in the owner's own folder would be left out, and the show would be in the pool."""
        auto, own = f"{SHOWS}/Example Show (2016)", f"{OWN_SHOWS}/Example Show (2016)"
        self.show(21, "Example Show", places=[auto, auto, own, auto])
        self.store.nfo_ids_set(own, [])
        places = self.plex.items["21"]["Location"]
        self.plex.between = lambda: "show.id" in self.plex.asked[-1] and len(places) == 4 and places.pop(0)
        with mock.patch.object(facts_module, "PAGE", 2), self.assertRaises(NotKnown):
            self.gather()

    def test_half_an_answer_is_not_known(self):
        self.film(11, "Example Film", collections=("One",))
        self.show(21, "Example Show")
        whole, lists = self.plex.get, ("/2/all?includeGuids", "/2/all?collection=", "/4/all?type=4", "/2/collections?")
        for what, but in [("/2/collection", "size"), ("/2/collection", "Directory"), *[(p, k) for p in lists for k in ("totalSize", "Metadata")]]:
            self.plex.get = lambda path: {k: v for k, v in whole(path).items() if not (path.endswith(what) or "?" in what and what in path) or k != but}
            with self.subTest(what, but=but), self.assertRaises(NotKnown):
                self.gather()

    def test_a_collection_plex_gives_nothing_of_is_not_known(self):
        """Its titles would look as if nothing kept them."""
        self.film(11, "Example Film", collections=("One", "Three", "Two"))
        whole = self.plex.get
        self.plex.get = lambda path: {"totalSize": 0, "size": 0} if "collection=702" in path else whole(path)
        with self.assertRaises(NotKnown):
            self.gather()

    def test_an_empty_collection_stops_nothing(self):
        """The Trash may have taken its last title. Plex may name it all the same."""
        self.film(11, "Example Film", collections=("One",))
        self.plex.more = [{"ratingKey": "95", "title": "Empty", "childCount": 0}]
        self.assertEqual(self.one(11).collections, ("One",))
        whole = self.plex.get

        def get(path):
            got = whole(path)
            return {"size": 2, "Directory": [*got["Directory"], {"key": "799", "title": "Empty"}]} if path.endswith("/2/collection") else got
        self.plex.get = get
        self.assertEqual(self.one(11).collections, ("One",))

    def test_a_smart_collection_stops_nothing(self):
        """It is a search with a name: no title carries it."""
        self.film(11, "Example Film", collections=("One",))
        self.plex.more = [{"ratingKey": "95", "title": "Long ones", "childCount": 7, "smart": True}]
        self.assertEqual(self.one(11).collections, ("One",))

    def test_a_collection_of_another_length_is_not_known(self):
        for n in range(3):
            self.film(10 + n, f"Film {n}", collections=("One", "Three", "Two"))
        whole = self.plex.get
        for count in (0, 2, 4):
            def get(path):
                got = whole(path)
                if "/2/collections?" in path:
                    got["Metadata"][-1]["childCount"] = count
                return got
            self.plex.get = get
            with self.subTest(count), self.assertRaises(NotKnown):
                self.gather()

    def test_collections_the_two_lists_do_not_share_are_not_known(self):
        self.film(11, "Example Film", collections=("One",))
        self.plex.more = [{"ratingKey": "95", "title": "Four", "childCount": 1}]
        with self.assertRaises(NotKnown):
            self.gather()
        self.plex.more, whole = [], self.plex.get
        self.plex.get = lambda path: {"totalSize": 0} if "/2/collections?" in path else whole(path)
        with self.assertRaises(NotKnown):
            self.gather()

    def test_two_collections_of_one_name(self):
        """Plex gives both their titles under that name."""
        for n in range(3):
            self.film(10 + n, f"Film {n}", collections=("One",))
        whole = self.plex.get

        def get(path):
            got = whole(path)
            if "/2/collections?" in path:
                got["Metadata"][0]["childCount"] = 2
                got = {"totalSize": 2, "Metadata": [*got["Metadata"], {"ratingKey": "95", "title": "One", "childCount": 2}]}
            return got
        self.plex.get = get
        self.assertEqual([t.collections for t in self.gather().titles.values()], [("One",)] * 3)

    def test_a_collection_only_the_title_names_is_not_known(self):
        self.film(11, "Example Film", collections=("One",))
        self.film(12, "Quiet Orbit", collections=("One", "Two"))
        whole = self.plex.get

        def get(path):
            got = whole(path)
            if "/2/collections?" in path:
                return {"totalSize": 1, "Metadata": got["Metadata"][:1]}
            return {"size": 1, "Directory": got["Directory"][:1]} if path.endswith("/2/collection") else got
        self.plex.get = get
        with self.assertRaises(NotKnown):
            self.gather()

    def test_another_shows_episodes_say_nothing_about_a_show(self):
        """A Plex that takes no notice of show.id gives each show the whole library's episodes."""
        for n in range(3):
            self.show(21 + n, f"Show {n}")
        self.plex.every = True
        with mock.patch.object(facts_module, "PAGE", 2):
            facts = self.gather()
        self.assertEqual([(t.pool, t.folder) for t in facts.titles.values()], [(False, "")] * 3)
        self.assertEqual(facts.own.shows, 0, "nor is it one of the owner's own")
        self.assertEqual(len([p for p in self.plex.asked if "show.id" in p]), 3, "a page each")

    def test_a_show_plex_lists_no_file_of_is_not_in_the_pool(self):
        folder = self.show(21, "Example Show")
        self.plex.items["21"]["Location"] = []
        self.assertEqual((self.one(21).pool, self.one(21).folder), (False, ""), folder)
        self.show(22, "Quiet Orbit")
        self.plex.every = True                  # then all of these are of the other show, in its automated folder
        self.assertEqual((self.one(21).pool, self.one(21).folder), (False, ""))

    def test_a_show_the_index_does_not_know_is_asked_for(self):
        folder = self.show(21, "Example Show")
        self.store.nfo_ids_set(folder, [])
        self.assertEqual((self.one(21).pool, self.one(21).folder), (True, folder))

    def test_an_empty_library_is_not_known(self):
        for n in range(12):
            self.index(f"{OWN_FILMS}/Film {n}", "movie", f"tt{n}")
        with self.assertRaises(NotKnown):
            self.gather()
        for n in range(5):
            self.film(100 + n, f"Film {n}", OWN_FILMS)
        with self.assertRaises(NotKnown):
            self.gather()                   # 5 of 17: it is still being read in

    def test_a_small_library_may_be_empty(self):
        self.index(f"{OWN_FILMS}/Film", "movie", "tt1")
        self.assertEqual(self.gather().titles, {})

    def test_no_answer_and_a_library_that_is_not_there_are_not_known(self):
        self.film(11, "Example Film")
        for sections in ({"Movies": "2"}, {}):
            self.plex.sections = sections
            with self.assertRaises(NotKnown):
                self.gather()
        self.plex.sections = {"Movies": "2", "TV Shows": "4"}
        self.plex.get = lambda path: (_ for _ in ()).throw(OSError("no answer"))
        with self.assertRaises(NotKnown):
            self.gather()

    def test_a_title_plex_does_not_list_is_left_out(self):
        self.film(11, "Example Film")
        folder = self.film(12, "Quiet Orbit")
        del self.plex.items["12"]
        self.assertNotIn(folder, repr(self.gather()))

    def test_somebody_who_starts_to_watch_is_waited_for(self):
        self.show(21, "Example Show"), self.show(22, "Quiet Orbit")
        self.gather()
        self.assertGreaterEqual(len(self.waited), 2, "before each show whose episodes are asked for")


class Units(Base):
    def test_a_film_with_two_versions_has_two_units(self):
        links = [Link(id="L1"), Link(id="L2", status="abandoned"), Link(id="L3")]
        self.film(11, "Example Film", doc=film_doc(
            Version(file="a.mkv", size=60 * GB, redownload=97, covered_by="L1 L2"),
            Version(file="b.mkv", size=9 * GB, redownload=40, made_from=MadeFrom(by="visionary")), links=links))
        t = self.one(11)
        self.assertEqual({k: (u.number, u.bytes, [ln.id for ln in u.links], u.made, u.covered) for k, u in t.units.items()},
                         {"a.mkv": (97, 60 * GB, ["L1"], False, True), "b.mkv": (40, 9 * GB, [], True, False)})
        self.assertEqual(t.bytes, 69 * GB)

    def test_a_show_has_a_unit_for_each_season_with_files(self):
        self.show(21, "Example Show")
        t = self.one(21)
        self.assertEqual({k: (u.number, u.bytes, [ln.id for ln in u.links], u.covered) for k, u in t.units.items()},
                         {"S01": (95, 5 * GB, ["L1"], True), "S02": (84, 4 * GB, ["L1", "L2"], True)})
        self.assertEqual((t.bytes, t.seasons, t.minutes), (9 * GB, 2, 30))

    def test_its_size_is_everything_that_leaves_with_it(self):
        """What isn't an episode, a featurette for one, leaves with the folder too: the week's list shows it."""
        self.sizes[self.show(21, "Example Show")] = 13 * GB
        self.sizes[self.film(11, "Example Film", OWN_FILMS)] = 99 * GB
        self.assertEqual((self.one(21).bytes, sum(u.bytes for u in self.one(21).units.values())), (13 * GB, 9 * GB))
        self.assertEqual(self.one(11).bytes, 20 * GB, "no folder outside the pool is read")

    def test_the_best_copy_there_is(self):
        best = Quality(resolution="2160p", source="UHD BluRay REMUX", hdr="HDR10")
        for quality, is_best in ((best, True), (replace(best, hdr="", dv="true"), True), (replace(best, hdr="", dv="false"), False), (replace(best, hdr=""), False), (replace(best, hdr="none"), False),
                                 (replace(best, source="UHD BluRay"), False), (replace(best, resolution="1080p"), False)):
            self.film(11, "Example Film", doc=film_doc(Version(file="a.mkv", size=GB, quality=quality)))
            self.assertEqual(self.one(11).units["a.mkv"].best, is_best, quality)

    def test_one_file_without_a_link_leaves_its_season_uncovered(self):
        self.show(21, "Example Show", doc=ShowDoc(seasons=[Season(1, "Season 01", [
            Episode("S01E01", file="a.mkv", size=GB, covered_by="L1"), Episode("S01E02", file="b.mkv", size=GB)], 95)], links=[Link(id="L1")]))
        self.assertFalse(self.one(21).units["S01"].covered)

    def test_a_title_without_an_nfo_has_no_units(self):
        """Its .nfo waits, for one, while its name in Plex is another than its folder's."""
        for root in (FILMS, OWN_FILMS):
            self.film(11, "Example Film", root, doc=None)
            t = self.one(11)
            self.assertEqual((t.units, self.gatherer().whole(t).units), ({}, {}), root)

    def test_an_unreadable_nfo_has_no_units(self):
        for doc in (NfoUnreadable("cut off"), OSError("gone"), None):
            self.film(11, "Example Film", doc=doc)
            t = self.one(11)
            self.assertEqual((t.pool, t.units, t.bytes), (True, {}, 20 * GB), repr(doc))


class Plays(Base):
    def test_what_was_played(self):
        self.film(11, "Example Film"), self.film(12, "Quiet Orbit"), self.film(13, "Third Film")
        self.play(11, 200), self.play(11, 30)
        self.play(12, 40, reached=0.3)
        a, b, c = self.one(11), self.one(12), self.one(13)
        self.assertEqual(([round((NOW - at) / DAY) for at in a.finished], a.times, round((NOW - a.last) / DAY), a.reached, a.partway), ([30, 200], 2, 30, None, None))
        self.assertEqual((b.finished, b.times, round((NOW - b.last) / DAY), round(b.reached, 2), round((NOW - b.partway) / DAY)), ((), 0, 40, 0.3, 40))
        self.assertEqual((c.finished, c.times, c.last, c.reached, c.partway, c.others), ((), 0, None, None, None, 0))

    def test_finished_after_a_stop_is_not_partway(self):
        self.film(11, "Example Film")
        self.play(11, 40, reached=0.3), self.play(11, 39)
        self.assertEqual((self.one(11).partway, self.one(11).reached), (None, None))

    def test_plays_before_the_log_come_from_plex(self):
        year_ago = NOW - 365 * DAY
        self.film(11, "Example Film", viewCount=2, lastViewedAt=year_ago)
        t = self.one(11)
        self.assertEqual((t.finished, t.times, t.last), ((year_ago, year_ago), 2, year_ago))

    def test_the_same_play_is_not_counted_twice(self):
        self.film(11, "Example Film", viewCount=2, lastViewedAt=NOW - 30 * DAY)
        self.play(12, 100)                                                      # the log begins here
        self.play(11, 30)
        t = self.one(11)
        self.assertEqual(([round((NOW - at) / DAY) for at in t.finished], t.times), ([30, 100], 2), "the other one was before the log")

    def test_a_stop_before_the_log_comes_from_plex(self):
        self.film(11, "Example Film", viewOffset=1_500_000, lastViewedAt=NOW - 500 * DAY)
        t = self.one(11)
        self.assertEqual((t.reached, t.partway, t.last), (0.25, NOW - 500 * DAY, NOW - 500 * DAY))

    def test_a_shows_episodes(self):
        self.show(21, "Example Show", seen=3)
        for days, episode in ((30, 1), (29, 2), (3, 1)):
            self.play(21, days, episode=episode)
        t = self.one(21)
        self.assertEqual((t.episodes, t.times, len(t.finished), t.again, t.partway is not None), ((3, 4), 4, 4, True, True),
                         "three in the log, and one episode Plex has as seen that isn't among them")
        self.show(22, "Third Show", seen=4)
        self.assertEqual((self.one(22).partway, self.one(22).again), (None, False))

    def test_other_people_are_counted_never_named(self):
        self.film(11, "Example Film")
        self.play(11, 20, account="7"), self.play(11, 25, account="8"), self.play(11, 21, account="7"), self.play(11, 400, account="9")
        facts = self.gather()
        t = next(iter(facts.titles.values()))
        self.assertEqual((t.others, t.times, len(t.finished), round((NOW - t.last) / DAY), t.own_last, t.others_last), (2, 0, 4, 20, None, t.last))
        self.assertNotIn("viewer-", repr(facts))

    def test_somebody_else_who_stopped_in_the_middle_counts(self):
        self.film(11, "Example Film")
        self.play(11, 200), self.play(11, 5, reached=0.5, account="7")
        t = self.one(11)
        self.assertEqual((round((NOW - t.partway) / DAY), t.reached), (5, None), "how far is said of the owner only")


class HisOwn(Base):
    def test_what_the_owner_has_in_their_own_folders(self):
        self.film(11, "Example Film", OWN_FILMS, year=1987, genres=("crime", "drama"))
        self.film(12, "Quiet Orbit", OWN_FILMS, year=2003, genres=("drama",))
        self.show(21, "Example Show", OWN_SHOWS)
        self.film(13, "Third Film", FILMS)
        self.play(11, 50), self.play(11, 90), self.play(12, 3)
        own = self.gather().own
        self.assertEqual((own.films, own.shows, own.genres, own.decades), (2, 1, {"drama": 2, "crime": 1, "comedy": 1}, {1980: 1, 2000: 1, 2010: 1}))
        self.assertEqual(own.played, (("Example Film", 1987, "movie", ("crime", "drama"), "2x"), ("Quiet Orbit", 2003, "movie", ("drama",), "1x")))

    def test_forty_of_them_half_by_plays_half_by_date(self):
        for n in range(50):
            self.film(100 + n, f"Film {n:02}", OWN_FILMS)
            for times in range(3 if n < 30 else 1):
                self.play(100 + n, 300 - n - times)
        played = [title for title, *_ in self.gather().own.played]
        self.assertEqual(len(set(played)), 40)
        self.assertEqual((played[0], played[20]), ("Film 29", "Film 49"))


class APastDay(Base):
    def test_nothing_newer_is_known(self):
        self.film(11, "Example Film", viewCount=3, lastViewedAt=NOW - 2 * DAY)
        self.film(12, "Quiet Orbit", addedAt=NOW - 5 * DAY)
        self.play(11, 50), self.play(11, 20), self.play(11, 2)
        self.show(21, "Example Show", seen=2, viewCount=2, lastViewedAt=NOW - 4 * DAY)
        self.play(21, 40, episode=1), self.play(21, 4, episode=2)
        facts = self.gather(NOW - 10 * DAY)
        self.assertEqual([t.title for t in facts.titles.values()], ["Example Film", "Example Show"])
        film, show = facts.titles.values()
        self.assertEqual((film.times, round((NOW - film.last) / DAY)), (2, 20))
        self.assertEqual((show.times, show.episodes, round((NOW - show.last) / DAY)), (1, (1, 4), 40))
        self.assertEqual(show.tags, (("watching", "2027-07-11"),))
        self.assertEqual(self.one(21).tags, (("watching", "2027-08-16"),))
        self.assertEqual(facts.at, NOW - 10 * DAY)

    def test_a_tag_that_was_ended_later_still_held(self):
        self.show(21, "Example Show")
        self.play(21, 40, episode=1)
        self.store.tag_put("plex://show/21", "watching", "2027-03-11", "2027-07-11", "magnet")
        self.store.tag_end("plex://show/21", "watching", NOW - 5 * DAY)
        self.assertEqual((self.one(21).tags, self.one(21, NOW - 10 * DAY).tags), ((), (("watching", "2027-07-11"),)))

    def test_a_tag_without_an_end_and_one_that_ran_out(self):
        self.film(11, "Example Film")
        for reason, until in (("kept", ""), ("asked", "2027-04-20"), ("old", "2027-04-19"), ("ahead", "2027-09-01")):
            self.store.tag_put("plex://movie/11", reason, "2027-05-01" if reason == "ahead" else "2027-01-01", until, "viewer")
        self.assertEqual(sorted(self.one(11).tags), [("asked", "2027-04-20"), ("kept", "")])


if __name__ == "__main__":
    unittest.main()
