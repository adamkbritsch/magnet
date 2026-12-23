"""One title's page (made-up titles only)."""
import datetime as dt
import json
import os
import unittest.mock
import urllib.parse

from automatic.library_move import LibraryMove
from automatic.nfo.doc import Episode, MovieDoc, Quality, Season, ShowDoc, UniqueId, Version
from automatic.titles import Titles
from test_posters import Plex, Posters, named
from test_titles import BAY, FILMS, GB, OWN_FILMS, OWN_SHOWS, SHOW, SHOWS, Served, a_film, a_show

UHD, HD = Quality(resolution="2160p", source="WEB-DL", hdr="HDR10", dv="true"), Quality(resolution="1080p", source="BluRay REMUX", hdr="none", dv="false")


class Page(Served):
    def setUp(self):
        super().setUp()
        self.api.titles = self.titles

    def page(self, folder):
        status, _, body = self.get("/v1/title?" + urllib.parse.urlencode({"id": folder}))
        self.assertEqual(status, 200, body)
        return json.loads(body)

    def listed(self, folder, *episodes):
        rows = [{"key": f"S{s:02d}E{e:02d}", "season": s, "number": e, "abs": None, "title": f"Title {s}.{e}", "aired": aired, "runtime": 50, "kind": kind,
                 "confirmed": True, "listed": "", "file": ""} for s, e, aired, kind in episodes]
        self.store.nfo_list_set(folder, source="sonarr", body=json.dumps({"fetched": "", "usual_runtime": 50, "episodes": rows}))


class Films(Page):
    def test_a_film_has_its_row_and_each_version_in_words(self):
        doc = a_film(quality=UHD)
        doc.versions.append(Version(file="other.mkv", size=9 * GB, quality=HD))
        folder = self.add(f"{FILMS}/{BAY}", doc)
        got = self.page(folder)
        self.assertEqual({k: got[k] for k in self.rows()[0]}, self.rows()[0], "the same as in the list")
        self.assertEqual((got["format"], got["seasons"], got["next"]), ("4K Dolby Vision, WEB-DL", [], None))
        self.assertEqual(got["versions"], [{"file": f"{BAY}.mkv", "size": 20 * GB, "format": "4K Dolby Vision, WEB-DL"},
                                           {"file": "other.mkv", "size": 9 * GB, "format": "1080p, Blu-ray"}])

    def test_the_words_for_a_format(self):
        folder = f"{FILMS}/{BAY}"
        for quality, said in ((Quality(resolution="2160p", source="UHD BluRay", hdr="HDR10+"), "4K HDR10+, Blu-ray"),
                              (Quality(resolution="720p"), "720p"), (Quality(resolution="1080p", source="REMUX"), "1080p, Blu-ray"),
                              (Quality(source="WEB-DL"), "WEB-DL"), (Quality(), "")):
            self.add(folder, a_film(quality=quality, file=f"{len(said)}.mkv"))
            self.assertEqual(self.page(folder)["format"], said)

    def test_a_version_that_is_not_here_is_not_shown(self):
        doc = a_film(quality=HD)
        doc.versions.append(Version(file="gone.mkv", size=90 * GB, quality=UHD, on_nas=False))
        got = self.page(self.add(f"{FILMS}/{BAY}", doc))
        self.assertEqual(([v["file"] for v in got["versions"]], got["format"]), ([f"{BAY}.mkv"], "1080p, Blu-ray"))

    def test_only_a_title_of_the_list_has_a_page(self):
        self.add(f"{FILMS}/{BAY}", a_film())
        for query in ("", "?id=", "?id=/queue/Disk2/movies-automated", "?id=/etc"):
            self.assertEqual(self.get(f"/v1/title{query}")[0], 404, query)

    def test_before_the_first_read_is_done_the_page_asked_for_is_read_and_only_that(self):
        folder = self.add(f"{FILMS}/{BAY}", a_film(quality=HD))
        self.add(f"{FILMS}/Gullwing (2022)", a_film(title="Gullwing", year=2022, imdb="tt0000022"))
        self.titles = self.api.titles = Titles(self.ctx)
        got = self.page(folder)
        self.assertEqual((got["title"], got["format"], got["reading"], set(self.read)), ("Quiet Bay", "1080p, Blu-ray", True, {folder}))
        self.titles.warm()
        self.assertFalse(self.page(folder)["reading"])

    def test_a_nfo_that_cannot_be_read_has_a_page_without_details(self):
        folder = self.add(f"{FILMS}/{BAY}", a_film())
        with open(self.paths.to_disk(f"{folder}/movie.nfo"), "w") as f:
            f.write("<movie")
        got = self.page(folder)
        self.assertEqual((got["title"], got["format"], got["versions"]), ("Quiet Bay", "", []))

    def test_a_volume_that_is_away_gives_a_page_without_details(self):
        folder = self.add(f"{FILMS}/{BAY}", a_film())
        self.rows()
        for away in (unittest.mock.Mock(side_effect=OSError("stale")), unittest.mock.Mock(return_value=None)):
            self.ctx.read = away
            got = self.page(folder)
            self.assertEqual((got["title"], got["size"], got["versions"]), ("Quiet Bay", 20 * GB, []))


class Shows(Page):
    def test_each_season_says_how_much_of_it_is_here(self):
        doc = a_show(quality=HD)
        doc.seasons[0].episodes += [Episode(key="S01E03", on_nas=False), Episode(key="S01E04", on_nas=False, missing="unconfirmed")]
        doc.seasons[1].episodes = [Episode(key="S02E01-E03", file="Season 02/a.mkv", size=6 * GB, quality=UHD)]
        doc.seasons.append(Season(3, "Season 03", [Episode(key="S03E01", on_nas=False)]))
        folder = self.add(f"{SHOWS}/{SHOW}", doc)
        got = self.page(folder)
        self.assertEqual(got["seasons"], [{"number": 1, "here": 2, "of": 3, "size": 4 * GB, "format": "1080p, Blu-ray"},
                                          {"number": 2, "here": 3, "of": 3, "size": 6 * GB, "format": "4K Dolby Vision, WEB-DL"},
                                          {"number": 3, "here": 0, "of": 1, "size": 0, "format": ""}])
        self.assertEqual((got["format"], got["versions"]), ("4K Dolby Vision, WEB-DL", []), "what most of it is")

    def test_two_episodes_in_one_file_take_its_room_once(self):
        got = self.page(self.add(f"{SHOWS}/{SHOW}", a_show(seasons=(1,), file="Season 01/both.mkv")))
        self.assertEqual([(s["here"], s["size"]) for s in got["seasons"]], [(2, 2 * GB)])

    def test_a_file_that_names_no_episode_takes_room_and_is_no_episode(self):
        doc = a_show(seasons=(1,))
        doc.seasons[0].episodes.append(Episode(key="", file="Season 01/what.mkv", size=GB))
        self.assertEqual([(s["here"], s["of"], s["size"]) for s in self.page(self.add(f"{SHOWS}/{SHOW}", doc))["seasons"]], [(2, 2, 5 * GB)])

    def test_the_seasons_of_two_folders_are_one_list(self):
        own, visits = self.add(f"{OWN_SHOWS}/{SHOW}", a_show(seasons=(2,))), self.add(f"{SHOWS}/{SHOW}", a_show(seasons=(1, 2)))
        for folder in (own, visits):
            self.assertEqual([(s["number"], s["here"], s["of"], s["size"]) for s in self.page(folder)["seasons"]], [(1, 2, 2, 4 * GB), (2, 2, 2, 8 * GB)],
                             "the same episode twice is one episode, and both copies take room")

    def test_the_next_episode_is_the_first_that_is_not_here(self):
        folder = self.add(f"{SHOWS}/{SHOW}", a_show())
        self.assertIsNone(self.page(folder)["next"], "nobody has listed its episodes")
        self.store.nfo_list_set(folder, source="none")
        self.assertIsNone(self.page(folder)["next"], "nobody knows them")
        self.listed(folder, (1, 9, "2026-12-01", "regular"), (2, 2, "2027-01-15", "regular"), (3, 3, "2027-02-02", "regular"), (3, 1, "", "regular"),
                    (3, 2, "2027-01-26", "regular"), (0, 7, "2027-01-20", "extra"))
        self.assertEqual(self.page(folder)["next"], {"key": "S03E02", "title": "Title 3.2", "aired": "2027-01-26"})
        self.listed(folder, (3, 1, "2027-01-14", "regular"), (3, 2, "2027-01-26", "regular"))
        self.assertEqual(self.page(folder)["next"]["key"], "S03E02")
        self.day = dt.date(2027, 1, 14)
        self.assertEqual(self.page(folder)["next"]["key"], "S03E01", "it is still that day where the owner is")


class Played(Page):
    def test_what_was_played_comes_from_plex(self):
        plex = Plex()
        plex.items = {"2": [Plex.item(15, "imdb://tt0000015", viewCount=2, lastViewedAt=1790000000)],
                      "4": [Plex.item(111, "tvdb://111", viewedLeafCount=3, leafCount=4, lastViewedAt=1780000000)]}
        posters = Posters(plex, os.path.join(self.tmp, "posters"), named(plex, "Films", "Shows"), log=lambda m: None)
        self.titles = self.api.titles = Titles(self.ctx, posters)
        self.titles.warm()
        film, show = self.add(f"{FILMS}/{BAY}", a_film()), self.add(f"{SHOWS}/{SHOW}", a_show())
        self.assertIsNone(self.page(film)["played"], "Plex wasn't asked yet")
        posters.look()
        self.assertEqual(self.page(film)["played"], {"times": 2, "seen": None, "of": None, "last": 1790000000})
        self.assertEqual(self.page(show)["played"], {"times": None, "seen": 3, "of": 4, "last": 1780000000})
        self.assertNotIn("played", self.rows()[0], "the list stays small")

    def test_the_list_says_only_when_it_was_last_played(self):
        plex = Plex()
        plex.items = {"2": [Plex.item(15, "imdb://tt0000015", viewCount=2, lastViewedAt=1790000000)],
                      "4": [Plex.item(111, "tvdb://111", viewedLeafCount=0, leafCount=4)]}
        posters = Posters(plex, os.path.join(self.tmp, "posters"), named(plex, "Films", "Shows"), log=lambda m: None)
        self.titles = self.api.titles = Titles(self.ctx, posters)
        self.titles.warm()
        self.add(f"{FILMS}/{BAY}", a_film()), self.add(f"{SHOWS}/{SHOW}", a_show())
        self.assertEqual([r["last"] for r in self.rows()], [None, None], "Plex wasn't asked yet")
        posters.look()
        self.assertEqual({r["kind"]: r["last"] for r in self.rows()}, {"movie": 1790000000, "show": None})
        self.titles.posters = None
        self.assertEqual([r["last"] for r in self.rows()], [None, None], "nobody to ask")


class Levers(Page):
    """Why a title can't be moved now; "" when it can."""

    def setUp(self):
        super().setUp()
        for d in (OWN_FILMS, FILMS, OWN_SHOWS, SHOWS):
            os.makedirs(self.paths.to_disk(d), exist_ok=True)
        self.mover = LibraryMove(self.store, self.paths, self.ctx.roots, None, None, streaming=lambda: False, copying=lambda paths: "",
                                 holds_dir=self.tmp, journal_dir=os.path.join(self.tmp, "journal"), log=lambda m: None)
        self.titles.mover = lambda: self.mover

    def test_one_that_visits_can_go_to_the_owners_folder_and_back(self):
        self.assertEqual(self.page(self.add(f"{FILMS}/{BAY}", a_film()))["move"], {"to": "library", "why": ""})
        self.assertEqual(self.page(self.add(f"{OWN_SHOWS}/{SHOW}", a_show()))["move"], {"to": "automated", "why": ""})
        self.assertEqual(self.mover._jobs, [], "asking moves nothing")

    def test_a_folder_of_that_name_in_the_way(self):
        folder = self.add(f"{FILMS}/{BAY}", a_film())
        os.makedirs(self.paths.to_disk(f"{OWN_FILMS}/{BAY}"))
        self.assertIn("already where it would go", self.page(folder)["move"]["why"])

    def test_one_that_is_moving(self):
        folder = self.add(f"{FILMS}/{BAY}", a_film())
        self.mover.enqueue(folder)
        self.assertIn("not finished", self.page(folder)["move"]["why"])

    def test_a_folder_that_cannot_be_read_now(self):
        folder = self.add(f"{FILMS}/{BAY}", a_film())
        with unittest.mock.patch("automatic.library_move._listing", side_effect=OSError("stale")):
            self.assertEqual(self.page(folder)["move"]["why"], "its folder can't be read now")

    def test_one_in_two_folders(self):
        folder = self.add(f"{SHOWS}/{SHOW}", a_show(seasons=(1,)))
        self.add(f"{OWN_SHOWS}/{SHOW} b", a_show(seasons=(2,)))
        self.assertEqual(self.page(folder)["move"]["why"], "it lies in more than one folder")

    def test_without_the_mover_there_is_no_such_lever(self):
        self.titles.mover = lambda: None
        self.assertIsNone(self.page(self.add(f"{FILMS}/{BAY}", a_film()))["move"])
