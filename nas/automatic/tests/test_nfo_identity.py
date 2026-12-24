"""Who a show is, its version mark, every language, and one item in two folders (made-up titles only)."""
import os
import shutil
import tempfile
import unittest
from dataclasses import replace
from types import SimpleNamespace

from automatic.library_move import LibraryMove
from automatic.nfo import queue
from automatic.nfo.doc import Episode, Quality, Season, ShowDoc, read_doc
from automatic.nfo.match import match
from automatic.nfo.paths import Paths, Roots
from automatic.nfo.plexinfo import PlexLibrary
from automatic.nfo.release import parse_release
from automatic.nfo.search import _unit, query_for
from automatic.nfo.episodes import same_show
from automatic.nfo.service import Nfo, sonarr_series
from automatic.nfo.writer import NfoWriter, _same_name, show_mark
from automatic.store import Store
from test_nfo_writer import FakeLibrary, streams

MOVIES, MOVIES_A, TV = "/queue/Disk2/Movies", "/queue/Disk2/movies-automated", "/queue/Disk2/TV-Shows"
FILM = "Quiet Bay (2015) [1080p BluRay x264 DTS 5.1]-GRP.mkv"
EP = "Example Show - S01E01 [1080p WEB-DL x264 AAC 2.0]-GRP.mkv"
IDS = ("imdb://tt0000009", "tmdb://9", "tvdb://99")


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)
        self.store = Store(os.path.join(self.tmp, "s.db"))
        self.addCleanup(self.store.close)
        self.paths = Paths({"/queue/Disk2": os.path.join(self.tmp, "Disk2")}, {}, None)
        self.now, self.lib, self.series, self.moving = 1_800_000_000.0, FakeLibrary(), {}, ""
        self.w = NfoWriter(self.store, lambda: Roots([MOVIES, MOVIES_A], [TV]), self.lib, None, lambda m: None,
                           clock=lambda: self.now, paths=self.paths, series=self.of_sonarr,
                           moving=lambda paths: self.moving)

    def of_sonarr(self, target, doc):
        s = self.series.get(target)
        return s if s and same_show(s, doc) else None

    def arrive(self, target, name, got, season=""):
        rel = f"{season}/{name}" if season else name
        host = self.paths.to_host(f"{target}/{rel}")
        os.makedirs(os.path.dirname(host), exist_ok=True)
        with open(host, "wb") as f:
            f.write(b"x" * 10)
        self.lib.answers[name] = got
        self.store.nfo_enqueue(*queue.arrival(target, f"{target}/{rel}", "", "", "", "sorter", size=10, mtime=1))
        self.w.tick()

    def doc(self, target, name="tvshow.nfo"):
        return read_doc(os.path.join(self.paths.to_host(target), name))

    def posted(self, prefix):
        return [v for k, v in (self.store.get("attention.posted") or {}).items() if k.startswith(prefix)]


class Shows(Base):
    def show(self, folder, title, year, ids=IDS):
        got = streams(plex_title="Pilot", guids=("imdb://tt7777777",))
        self.arrive(f"{TV}/{folder}", EP, replace(got, show_title=title, show_year=year, show_guids=tuple(ids)), "Season 01")
        d = self.doc(f"{TV}/{folder}")
        return d.title, d.year, [(u.type, u.value, u.default) for u in d.ids]

    def test_plexs_match_names_the_show(self):
        self.assertEqual(self.show("Example Show (2016)", "The Example Show", 2015),
                         ("The Example Show", 2015, [("imdb", "tt0000009", "true"), ("tmdb", "9", ""), ("tvdb", "99", "")]))
        self.assertEqual(self.posted("nfo-show-year"), [], "a year one off is the same show")

    def test_a_year_in_plexs_title_is_not_part_of_it(self):
        self.assertEqual(self.show("Example Show (2015)", "Example Show (2015)", 2015)[:2], ("Example Show", 2015))

    def test_a_year_that_disagrees_takes_nothing_from_plex_and_is_reported(self):
        self.assertEqual(self.show("Example Show (1963)", "Example Show", 2005), ("Example Show", 1963, []))
        (a,) = self.posted("nfo-show-year")
        self.assertIn("2005", a["detail"])
        self.lib.answers[EP] = replace(self.lib.answers[EP], show_year=1963)
        t = f"{TV}/Example Show (1963)"
        self.store.nfo_enqueue(*queue.again(t, f"{t}/Season 01/{EP}", 10, 1))
        self.w.tick()
        self.assertEqual((len(self.doc(t).ids), self.posted("nfo-show-year")), (3, []))

    def test_sonarrs_series_fills_what_plex_does_not_say(self):
        t = f"{TV}/Example Show (2015)"
        self.series[t] = {"title": "Example Show (2015)", "year": 2015, "imdbId": "tt0000009", "tvdbId": 99, "tmdbId": 0}
        self.assertEqual(self.show("Example Show (2015)", "", None, ()),
                         ("Example Show", 2015, [("imdb", "tt0000009", "true"), ("tvdb", "99", "")]))

    def test_another_show_sonarr_has_in_the_folder_gives_no_ids(self):
        t = f"{TV}/Example Show (2015)"
        self.series[t] = {"title": "Example Show", "year": 1999, "imdbId": "tt0000009", "tvdbId": 99}
        self.assertEqual(self.show("Example Show (2015)", "", None, ()), ("Example Show", 2015, []))

    def test_the_folder_name_is_the_last_resort_and_never_replaces_a_match(self):
        self.assertEqual(self.show("Example Show (2015)", "", None, ()), ("Example Show", 2015, []))
        self.show("Other Show (2015)", "The Other Show", 2015)
        t = f"{TV}/Other Show (2015)"
        self.arrive(t, EP.replace("E01", "E02"), streams(), "Season 01")       # Plex said nothing of the show this time
        self.assertEqual((self.doc(t).title, len(self.doc(t).ids)), ("The Other Show", 3))

    def test_a_year_twice_in_a_folder_is_one_year(self):
        self.assertEqual(self.show("Example Show (2005) (2005)", "", None, ())[:2], ("Example Show", 2005))

    def test_a_year_in_the_middle_of_a_folder_ends_the_title(self):
        self.assertEqual(self.show("Example Show (1961) Color", "", None, ())[:2], ("Example Show", 1961))
        self.show("Third Show (1961) Color", "Third Show", 1961)
        self.assertEqual(self.doc(f"{TV}/Third Show (1961) Color").edition, "Color")
        self.show("Other Show (1961) Color", "Other Show", 2005)
        self.assertEqual(len(self.posted("nfo-show-year")), 1, "it disagrees like one at the end")

    def test_words_left_over_in_the_folder_are_the_shows_version(self):
        for folder, title, mark in (("Example Show Superfan Episodes HDR10 DV Upscaled", "Example Show (US)", "Superfan Episodes"),
                                    ("Example Show (1961) Color", "Example Show", "Color"),
                                    ("Example Show (2015) Season 1-4 S01-S04 (1080p BluRay x265 HEVC 10bit AAC 5.1 Someone)",
                                     "Example Show", ""),
                                    ("Example Show US 2160p", "Example Show (US)", ""), ("Example - The Show (2015)", "Example: The Show", ""),
                                    ("Last Example on Earth", "The Last Example on Earth", ""), ("Example Show", "Another Name", ""),
                                    ("Example Show Season 1-5 Complete", "Example Show", ""), ("Example Shows", "Example Show", "")):
            with self.subTest(folder):
                self.assertEqual(show_mark(folder, title), mark)
        self.show("Example Show Superfan Episodes", "Example Show (US)", 2005)
        t = f"{TV}/Example Show Superfan Episodes"
        self.assertEqual((self.doc(t).title, self.doc(t).edition), ("Example Show (US)", "Superfan Episodes"))
        with open(os.path.join(self.paths.to_host(t), "tvshow.nfo")) as f:
            self.assertIn('edition="Superfan Episodes"', f.read())

    def test_a_folders_year_ends_its_title_so_only_words_after_it_are_a_version(self):
        for folder, title, mark in (("Example Show (US) (2013)", "Example Show", ""),
                                    ("The Example Show - Boy Hero (2002)", "The Example Show", ""),
                                    ("Example Show Color (1961)", "Example Show", ""),
                                    ("Example Show (US) (2013) Color", "Example Show", "Color"),
                                    ("Example Show (US) (2013) (2013) Color", "Example Show (US)", "Color"),
                                    ("Example Show 2100 (2013) Extended", "Example Show 2100", "Extended")):
            with self.subTest(folder):
                self.assertEqual(show_mark(folder, title), mark)

    def test_a_country_or_a_year_in_plexs_title_does_not_make_it_another_name(self):
        for folder, title, same in (("Example Show Superfan Episodes", "Example Show (US)", True), ("Example Show", "Example Show (2015)", True),
                                    ("Other Show", "Example Show (US)", False)):
            self.assertIs(_same_name(folder, title), same, folder)


class Languages(Base):
    STREAMS = [{"streamType": 1}, {"streamType": 2, "languageCode": "jpn", "selected": True},
               {"streamType": 2, "languageTag": "en-US"}, {"streamType": 2, "languageCode": "eng", "title": "Director's Commentary"},
               {"streamType": 2, "languageCode": "jpn"}, {"streamType": 3, "languageCode": "eng", "forced": True},
               {"streamType": 3, "languageCode": "fre"}, {"streamType": 3},
               {"streamType": 3, "languageCode": "ita", "title": "Forced"},
               {"streamType": 3, "languageCode": "fre", "key": "/library/streams/9"},
               {"streamType": 3, "languageCode": "eng", "forced": True, "key": "/library/streams/8"}]

    def plex(self, found, part=None, media=None):
        class Plex:
            def get(self, path):
                if path == "/library/sections":
                    return {"Directory": [{"key": "1", "Location": [{"path": TV}]}]}
                if path.startswith("/library/metadata/50"):
                    return {"Metadata": [{"title": "Example Show", "year": 2015, "Guid": [{"id": i} for i in IDS],
                                          "Location": [{"path": f"{TV}/Example Show (2015)"}]}]}
                item = {"ratingKey": "7", "title": "Pilot", "grandparentRatingKey": "50",
                        "Media": [{**(media or {}), "Part": [{"file": f"{TV}/a.mkv", "Stream": found, **(part or {})}]}]}
                return {"Metadata": [item]}
        same = type("P", (), {"to_plex": staticmethod(lambda p: p), "from_plex": staticmethod(lambda p: p)})()
        return PlexLibrary(Plex(), same).find(f"{TV}/a.mkv", "show")

    def test_plex_gives_the_show_and_every_language_of_the_file(self):
        got = self.plex(self.STREAMS)
        self.assertEqual((got.show_title, got.show_year, got.show_guids), ("Example Show", 2015, IDS))
        self.assertEqual(got.audio_languages, ("ja", "en", "en:commentary"))
        self.assertEqual(got.subtitles, ("en:forced", "fr", "und", "it:forced", "fr:external", "en:forced:external"))
        self.assertEqual(self.plex([{"streamType": 1}, {"streamType": 2, "languageCode": "eng"}]).subtitles, ("none",))

    def test_plex_gives_the_files_own_length_in_whole_seconds(self):
        for part, media, want in (({"duration": 1261840}, {"duration": 2500000}, 1262), ({}, {"duration": 1261400}, 1261),
                                  ({}, {}, None), ({"duration": 0}, {"duration": 0}, None), ({"duration": "x"}, {}, None)):
            self.assertEqual(self.plex(self.STREAMS, part, media).runtime, want, (part, media))

    def test_the_length_is_written_only_when_known(self):
        t = f"{MOVIES}/Quiet Bay (2015)"
        self.arrive(t, FILM, replace(streams(), runtime=5412))
        self.assertEqual(self.doc(t, "movie.nfo").versions[0].quality.runtime, "5412")
        other = f"{MOVIES}/Quiet Orbit (2016)"
        self.arrive(other, "Quiet Orbit (2016) [1080p BluRay x264]-GRP.mkv", replace(streams(), title="Quiet Orbit", year=2016, guids=("imdb://tt0000002",)))
        self.assertEqual(self.doc(other, "movie.nfo").versions[0].quality.runtime, "")
        with open(os.path.join(self.paths.to_host(other), "movie.nfo")) as f:
            self.assertNotIn("runtime", f.read())

    def test_they_are_written_per_file_and_never_onto_a_link(self):
        t = f"{MOVIES}/Quiet Bay (2015)"
        self.arrive(t, FILM, replace(streams(), audio_languages=("ja", "en"), subtitles=("en:forced", "fr"), runtime=5412))
        q = self.doc(t, "movie.nfo").versions[0].quality
        self.assertEqual((q.audio_languages, q.subtitles), ("ja, en", "en:forced, fr"))
        self.store.nfo_enqueue(*queue.arrival(t, f"{t}/{FILM}", "1" * 40, "", "Quiet.Bay.2015-GRP", "sorter", size=11, mtime=2))
        self.w.tick()
        ln = self.doc(t, "movie.nfo").links[0]
        self.assertEqual((ln.quality.audio_languages, ln.quality.subtitles, ln.quality.runtime), ("", "", ""))


class TwoFolders(Base):
    HERE, THERE = f"{MOVIES}/Quiet Bay (2015)", f"{MOVIES_A}/Quiet Bay (2015)"
    BOTH = (HERE, THERE)

    def setUp(self):
        super().setUp()
        self.arrive(self.HERE, FILM, streams())
        self.second = FILM.replace("1080p", "2160p")

    def has(self, target):
        return os.path.exists(os.path.join(self.paths.to_host(target), "movie.nfo"))

    def hours(self, n):
        self.now += n * 3600 + 1
        self.w.tick()

    def test_each_folder_gets_its_own_nfo_after_a_day_listing_only_its_files(self):
        self.arrive(self.THERE, self.second, streams(folders=self.BOTH))
        self.hours(22)
        self.assertFalse(self.has(self.THERE))
        self.assertIn("24 hours", self.posted("nfo-s")[0]["detail"])
        self.hours(3)
        self.assertEqual([v.file for v in self.doc(self.THERE, "movie.nfo").versions], [self.second])
        self.assertEqual([v.file for v in self.doc(self.HERE, "movie.nfo").versions], [FILM])
        self.assertEqual(self.posted("nfo-s"), [])

    def test_an_open_move_holds_it_as_long_as_it_takes(self):
        self.moving = "a copy into it or out of it is on its way"
        self.arrive(self.THERE, self.second, streams(folders=self.BOTH))
        self.hours(30)
        self.assertFalse(self.has(self.THERE))
        self.moving = ""
        self.hours(2)
        self.assertTrue(self.has(self.THERE))

    def test_a_folder_plex_calls_something_else_is_held_until_cleared(self):
        for folder, title, year in (("Other Film (2015)", "Quiet Bay", 2015), ("Quiet Bay (1999)", "Quiet Bay", 2015)):
            t = f"{MOVIES_A}/{folder}"
            name = self.second.replace("GRP", folder[:3])
            self.arrive(t, name, streams(folders=(self.HERE, t), plex_title=title, year=year))
            self.hours(30)
            self.assertFalse(self.has(t), folder)
        self.store.put("nfo.split_ok", [t])
        self.hours(2)
        self.assertTrue(self.has(t))

    def test_a_relay_that_does_not_answer_holds_it(self):
        self.w.moving = lambda paths: 1 / 0
        self.arrive(self.THERE, self.second, streams(folders=self.BOTH))
        self.hours(30)
        self.assertFalse(self.has(self.THERE))


class Again(Base):
    def test_a_second_pass_describes_a_written_file_once_more(self):
        t = f"{MOVIES}/Quiet Bay (2015)"
        self.arrive(t, FILM, streams())
        self.lib.answers[FILM] = replace(streams(), subtitles=("en",))
        for _ in range(2):
            self.store.nfo_enqueue(*queue.again(t, f"{t}/{FILM}", 10, 1))
            self.w.tick()
        self.assertEqual(self.doc(t, "movie.nfo").versions[0].quality.subtitles, "en")
        self.assertEqual(self.store._rows("SELECT COUNT(*) n FROM nfo_queue")[0]["n"], 2, "asked twice, done once")


class SpecialVersion(unittest.TestCase):
    """A show whose folder says which version it is takes only releases that say it too."""
    def nas(self, version, title="The Example (US)"):
        r = parse_release("Example.S01E01.1080p.WEB-DL.DDP5.1.x264-GRP.mkv")
        return replace(r, title=title, episodes=(), pack="season-pack", version=version)

    def takes(self, version, name, title="The Example (US)"):
        return match(self.nas(version, title), parse_release(name), None, None, cand_name=name) is not None

    def test_only_a_release_that_says_the_word_matches(self):
        for name in ("The.Example.US.S01.Superfan.Episodes.1080p.WEB-DL.DDP5.1.x264-GRP",
                     "The.Example.US.Superfan.Edition.S01.1080p.WEB-DL.DDP5.1.x264-GRP",
                     "The.Example.US.SUPERFAN.S01.1080p.WEB-DL.DDP5.1.x264-GRP"):
            self.assertTrue(self.takes("Superfan Episodes", name), name)
        self.assertFalse(self.takes("Superfan Episodes", "The.Example.US.S01.1080p.WEB-DL.DDP5.1.x264-GRP"))
        self.assertFalse(self.takes("Superfan Episodes", "The.Example.US.S01.All.Episodes.1080p.WEB-DL.DDP5.1.x264-GRP"),
                         "a word any release may carry says nothing")
        self.assertTrue(self.takes("Superfan Episodes", "Example.The.Series.Superfan.S01.1080p.WEB-DL.DDP5.1.x264-GRP",
                                   "Example: The Series"), "the show's own words stay")
        self.assertFalse(self.takes("Superfan Episodes", "Other.Show.Superfan.S01.1080p.WEB-DL.DDP5.1.x264-GRP"))

    def test_the_words_other_spellings(self):
        for word in ("Color", "COLORIZED", "Colourised", "Colour"):
            name = f"Example.Show.{word}.S01.1080p.WEB-DL.DDP5.1.x264-GRP"
            self.assertTrue(self.takes("Color", name, "Example Show"), name)

    def test_a_show_with_no_version_is_judged_as_before(self):
        self.assertTrue(self.takes("", "The.Example.US.S01.1080p.WEB-DL.DDP5.1.x264-GRP"))
        self.assertFalse(self.takes("", "The.Example.US.Color.S01.1080p.WEB-DL.DDP5.1.x264-GRP"))

    def test_the_search_asks_for_it_and_judges_by_it(self):
        self.assertEqual(query_for({"kind": "season", "title": "The Example (US)", "season": 1, "version": "Superfan Episodes"}),
                         query_for({"kind": "season", "title": "The Example (US) superfan", "season": 1}))
        self.assertIn("color", query_for({"kind": "episode", "title": "Example Show", "air_date": "2015-01-02", "version": "Color"}))
        ep = Episode(key="S01E01", file="Season 01/a.mkv", size=10, quality=Quality(resolution="1080p"))
        doc = ShowDoc(title="The Example (US)", year=2005, edition="Superfan Episodes", seasons=[Season(1, "Season 01", [ep])])
        self.assertEqual(_unit(doc, "S01E01", "episode", ep.file)[0].version, "Superfan Episodes")


    def test_a_known_record_must_say_it_too(self):
        ep = Episode(key="S01E01", file="Season 01/a.mkv", quality=Quality(resolution="1080p", source="WEB-DL"))
        doc = ShowDoc(title="The Example (US)", edition="Superfan Episodes", seasons=[Season(1, "Season 01", [ep])])
        got = []
        api = SimpleNamespace(ctx=SimpleNamespace(enqueue=lambda row: got.append(row) or True))
        for i, name in enumerate(("The.Example.US.S01E01.1080p.WEB-DL.x264-GRP", "The.Example.US.S01E01.Superfan.1080p.WEB-DL.x264-GRP")):
            Nfo._attach(api, {"name": name, "infohash": str(i) * 40}, f"{TV}/Example", doc, ep)
        self.assertEqual(["Superfan" in str(row) for row in got], [True])


class Moving(unittest.TestCase):
    def test_a_library_move_is_open_until_it_ends(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp)
        lib = LibraryMove(Store(os.path.join(tmp, "s.db")), None, None, None, None, streaming=lambda: False,
                          copying=lambda p: "", holds_dir=tmp, journal_dir=tmp, log=lambda m: None)
        here, there = f"{MOVIES}/Quiet Bay (2015)", f"{MOVIES_A}/Quiet Bay (2015)"
        lib._jobs.append({"id": 1, "state": "queued", "src": here, "dest": None})
        self.assertIn("move", lib.busy([here]))
        self.assertEqual(lib.busy([there, f"{MOVIES}/Quiet Bay (2015) Two"]), "")
        lib._jobs[0].update(state="running", dest=there)
        self.assertIn("move", lib.busy([there]))
        lib._jobs[0]["state"] = "moved"
        self.assertEqual(lib.busy([here, there]), "")


class Series(unittest.TestCase):
    def test_sonarrs_series_by_folder_read_once_in_ten_minutes(self):
        asked, now = [], [0.0]

        class Sonarr:
            def get(self, what):
                asked.append(what)
                return [{"path": "/tv/Example Show", "title": "Example Show", "year": 2009, "imdbId": "tt1"}]
        doc = ShowDoc(title="Example Show", year=2009)
        look = sonarr_series(Sonarr(), type("P", (), {"from_sonarr": staticmethod(lambda p: "/queue/D" + p)})(), clock=lambda: now[0])
        self.assertEqual((look("/queue/D/tv/Example Show/", doc)["imdbId"], look("/queue/D/tv/Other", doc)), ("tt1", None))
        self.assertIsNone(look("/queue/D/tv/Example Show", ShowDoc(title="Example Show", year=1999)), "another show of that name")
        self.assertEqual(len(asked), 1)
        now[0] = 700.0
        look("/queue/D/tv/Example Show", doc)
        self.assertEqual(len(asked), 2)


if __name__ == "__main__":
    unittest.main()
