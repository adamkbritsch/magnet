"""Where a file's .nfo lives, path mapping, and reading Plex (made-up paths and titles only)."""
import http.client
import unittest
import urllib.error
from unittest import mock

from automatic.nfo.paths import Paths, Roots
from automatic.nfo.plexinfo import PatientPlex, PlexDown, PlexLibrary, base_guid
from automatic.seasons import LibraryMap

RELAY = {"/queue/Disk2": "/vol/Disk2"}
PLEX = {"/vol/Disk2": "/data/disk2"}
MOVIES, TV = "/queue/Disk2/Movies", "/queue/Disk2/TV-Shows"
SECTIONS = {"Directory": [{"key": "1", "type": "movie", "Location": [{"path": "/data/disk2/Movies"}]},
                          {"key": "2", "type": "show", "Location": [{"path": "/data/disk2/TV-Shows"}]}]}


def listing(section, kind, page):
    t = 1 if kind == "movie" else 4
    return (f"/library/sections/{section}/all?type={t}&sort=addedAt:desc"
            f"&X-Plex-Container-Start={page * 50}&X-Plex-Container-Size=50")


def index_page(section, kind, page):
    t = 1 if kind == "movie" else 4
    return (f"/library/sections/{section}/all?type={t}"
            f"&X-Plex-Container-Start={page * 500}&X-Plex-Container-Size=500")


def part(file, streams=True, dovi=False):
    p = {"file": file}
    if streams:
        p["Stream"] = [{"streamType": 1, "displayTitle": "4K DoVi/HDR10 (HEVC Main 10)" if dovi else "1080p (H.264)",
                        "extendedDisplayTitle": "4K DoVi/HDR10+ (HEVC Main 10)" if dovi else "1080p (H.264)",
                        "colorTrc": "smpte2084" if dovi else "", "DOVIPresent": dovi,
                        "frameRate": 23.976, "scanType": "progressive"},
                       {"streamType": 2, "displayTitle": "English (TRUEHD 7.1)"}]
    return p


def media(file, width=1920, res="1080", codec="h264", streams=True, dovi=False):
    return {"width": width, "videoResolution": res, "videoCodec": codec, "videoProfile": "main", "bitrate": 9000,
            "audioCodec": "truehd", "audioChannels": 8, "Part": [part(file, streams, dovi)]}


def item(rk, *medias, title="Quiet Bay", year=2015, edition=""):
    return {"ratingKey": rk, "title": title, "year": year, "editionTitle": edition,
            "Guid": [{"id": "imdb://tt0000001"}, {"id": "tmdb://100002"}], "Media": list(medias)}


class StubPlex:
    def __init__(self, data):
        self.data = {"/library/sections": SECTIONS, **data}
        self.calls, self.refreshed = [], []

    def get(self, path):
        self.calls.append(path)
        return self.data.get(path, {})

    def refresh(self, section, path):
        self.refreshed.append((section, path))


class PathsAndRoots(unittest.TestCase):
    def test_paths_round_trip_relay_host_plex(self):
        lib = LibraryMap("/vol/Disk2/TV-Shows>/tv2>/data/disk2/TV-Shows")
        p = Paths(RELAY, PLEX, lib)
        relay = "/queue/Disk2/Movies/Quiet Bay (2015)/Quiet Bay (2015).mkv"
        self.assertEqual(p.to_host(relay), "/vol/Disk2/Movies/Quiet Bay (2015)/Quiet Bay (2015).mkv")
        self.assertEqual(p.to_plex(relay), "/data/disk2/Movies/Quiet Bay (2015)/Quiet Bay (2015).mkv")
        self.assertEqual(p.from_plex(p.to_plex(relay)), relay)
        self.assertEqual(p.to_relay(p.to_host(relay)), relay)
        self.assertEqual(p.from_sonarr("/tv2/Example Show/Season 01/e01.mkv"),
                         "/queue/Disk2/TV-Shows/Example Show/Season 01/e01.mkv")
        self.assertIsNone(p.to_host("/queue/Other/x.mkv"))
        self.assertIsNone(p.from_plex("/elsewhere/x.mkv"))
        self.assertIsNone(Paths(RELAY, PLEX, None).from_sonarr("/tv2/x.mkv"))

    def test_in_the_container_a_relay_path_is_the_files_own_path(self):
        lib = LibraryMap("/vol/Disk2/TV-Shows>/tv2>/data/disk2/TV-Shows")
        relay = "/queue/Disk2/Movies/Quiet Bay (2015)/Quiet Bay (2015).mkv"
        here = Paths(RELAY, PLEX, lib, on_disk_at_relay=True)
        self.assertEqual(here.to_disk(relay), relay, "deploy.sh mounts each volume at its relay path")
        self.assertEqual(here.to_plex(relay), "/data/disk2/Movies/Quiet Bay (2015)/Quiet Bay (2015).mkv")
        self.assertEqual(here.from_disk(relay), relay, "the mover's own paths are relay paths")
        self.assertEqual(here.from_disk("/tv2/Example Show/Season 01/e01.mkv"),
                         "/queue/Disk2/TV-Shows/Example Show/Season 01/e01.mkv", "the season tidy's are Sonarr's")
        self.assertIsNone(here.from_disk("/elsewhere/x.mkv"))
        tests = Paths(RELAY, PLEX, lib)
        self.assertEqual(tests.to_disk(relay), tests.to_host(relay), "elsewhere: the files are at the host path")
        self.assertEqual(tests.from_disk(tests.to_host(relay)), relay)

    def test_a_longer_prefix_wins_and_a_lookalike_prefix_does_not_match(self):
        p = Paths({"/queue/Disk2": "/vol/Disk2", "/queue/Disk20": "/vol/Disk20"}, {}, None)
        self.assertEqual(p.to_host("/queue/Disk20/a"), "/vol/Disk20/a")

    def test_loose_movie_has_no_target_and_a_film_folder_does(self):
        r = Roots([MOVIES], [TV])
        self.assertIsNone(r.target(f"{MOVIES}/Home Video.mkv"))
        self.assertEqual(r.target(f"{MOVIES}/Quiet Bay (2015)/Quiet Bay (2015) [1080p].mkv"),
                         (f"{MOVIES}/Quiet Bay (2015)", "movie"))
        self.assertEqual(r.target(f"{MOVIES}/Quiet Bay (2015)/Featurettes/x.mkv"),
                         (f"{MOVIES}/Quiet Bay (2015)", "movie"))
        self.assertIsNone(r.target("/queue/Disk2/Other/x.mkv"))
        # film folders at any depth (collection folders); an extras folder belongs to its film
        self.assertEqual(r.target(f"{MOVIES}/Bay Collection/Quiet Bay (2015)/Quiet Bay (2015) [1080p].mkv"),
                         (f"{MOVIES}/Bay Collection/Quiet Bay (2015)", "movie"))
        self.assertEqual(r.target(f"{MOVIES}/Bay Collection/Quiet Bay (2015)/Deleted Scenes/x.mkv"),
                         (f"{MOVIES}/Bay Collection/Quiet Bay (2015)", "movie"))
        self.assertEqual(r.target(f"{MOVIES}/Bay Collection/Sky-Hook (2011).mkv"),
                         (f"{MOVIES}/Bay Collection", "movie"), "a candidate; the writer finds it holds films")
        self.assertIsNone(r.target(f"{MOVIES}/Extras/x.mkv"), "an extras folder in the root is no film folder")

    def test_tv_target_is_the_show_folder_even_inside_a_release_subfolder(self):
        r = Roots([MOVIES], [TV])
        self.assertEqual(r.target(f"{TV}/Example Show/Season 01/Example.Show.S01.1080p-GRP/e01.mkv"),
                         (f"{TV}/Example Show", "show"))
        self.assertIsNone(r.target(f"{TV}/loose.mkv"))

    def test_roots_from_categories(self):
        r = Roots.roots_from([{"name": "TV", "kind": "tv", "folders": [TV]},
                              {"name": "Movies", "kind": "movies", "folders": [MOVIES]},
                              {"name": "Other", "kind": "custom", "folders": ["/queue/Disk2/Other"]}])
        self.assertEqual((r.movies, r.tv), ([MOVIES], [TV]))


class Library(unittest.TestCase):
    FILE = f"{MOVIES}/Quiet Bay (2015)/Quiet Bay (2015) {{edition-IMAX}} [2160p].mkv"
    PLEX_FILE = "/data/disk2/Movies/Quiet Bay (2015)/Quiet Bay (2015) {edition-IMAX} [2160p].mkv"

    def lib(self, data, clock=lambda: 1000.0):
        self.plex = StubPlex(data)
        return PlexLibrary(self.plex, Paths(RELAY, PLEX, None), clock=clock)

    def test_episodes_give_plexs_title_and_date_per_file(self):
        def leaf(rk, n, file, **kw):
            return {"ratingKey": rk, "parentIndex": 1, "index": n, "title": f"T{n}", "originallyAvailableAt": f"2011-01-0{n}",
                    "Media": [media(f"/data/disk2/TV-Shows/{file}", streams=False)], **kw}
        page = index_page("2", "show", 0)
        lib = self.lib({page: {"Metadata": [
            leaf("1", 1, "Example Show/Season 01/e01.mkv"), leaf("2", 2, "Example Show/Season 01/e02-e03.mkv"),
            leaf("3", 3, "Example Show/Season 01/e02-e03.mkv"), leaf("4", 1, "Example Show 2/e01.mkv"),
            {"ratingKey": "5", "Media": [media("/data/disk2/TV-Shows/Example Show/e09.mkv", streams=False)]}]}})
        want = {f"{TV}/Example Show/Season 01/e01.mkv": ((1, 1, "T1", "2011-01-01"),),
                f"{TV}/Example Show/Season 01/e02-e03.mkv": ((1, 2, "T2", "2011-01-02"), (1, 3, "T3", "2011-01-03")),
                f"{TV}/Example Show/e09.mkv": ((None, None, "", ""),)}
        self.assertEqual(lib.episodes(f"{TV}/Example Show"), want)
        self.assertEqual(len(lib.episodes(f"{TV}/Example Show 2")), 1)
        self.assertEqual(self.plex.calls.count(page), 1, "from the hourly index: no request of its own")
        self.assertEqual(lib.episodes("/queue/Elsewhere/Example Show"), {})

    def test_find_returns_the_part_with_this_file_among_two_versions(self):
        other = "/data/disk2/Movies/Quiet Bay (2015)/Quiet Bay (2015) [1080p].mkv"
        both = item("77", media(other), media(self.PLEX_FILE, 3840, "4k", "hevc", dovi=True), edition="IMAX")
        lib = self.lib({listing("1", "movie", 0): {"Metadata": [item("5", media("/data/disk2/Movies/a.mkv")), both]},
                        "/library/metadata/77": {"Metadata": [both]}})
        s = lib.find(self.FILE, "movie")
        self.assertEqual((s.rating_key, s.title, s.year, s.edition, s.width, s.video_resolution, s.video_codec,
                          s.audio_codec, s.audio_channels, s.dovi, s.color_trc, s.ready),
                         ("77", "Quiet Bay", 2015, "IMAX", 3840, "4k", "hevc", "truehd", 8, True, "smpte2084", True))
        self.assertEqual(s.guids, ("imdb://tt0000001", "tmdb://100002"))
        self.assertIn("DoVi", s.display_title)
        self.assertIn("HDR10+", s.extended_display_title)     # today's HDR10+ detection reads both titles
        self.assertEqual((s.frame_rate, s.scan_type), ("23.976", "progressive"))

    def test_hdr10_plus_is_a_field_of_its_own(self):
        for said, kept in ((True, True), ("1", True), (1, True), (False, False), ("0", False), (None, False)):
            one = item("77", media(self.PLEX_FILE, dovi=True))
            one["Media"][0]["Part"][0]["Stream"][0]["HDR10PlusPresent"] = said
            lib = self.lib({listing("1", "movie", 0): {"Metadata": [one]}, "/library/metadata/77": {"Metadata": [one]}})
            self.assertIs(lib.find(self.FILE, "movie").hdr10plus, kept, said)

    def test_the_dolby_vision_profile_and_compat_id_are_kept(self):
        one = item("77", media(self.PLEX_FILE, dovi=True))
        one["Media"][0]["Part"][0]["Stream"][0].update({"DOVIProfile": 8, "DOVIBLCompatID": 1})
        lib = self.lib({listing("1", "movie", 0): {"Metadata": [one]}, "/library/metadata/77": {"Metadata": [one]}})
        s = lib.find(self.FILE, "movie")
        self.assertEqual((s.dovi_profile, s.dovi_compat), (8, 1))
        del one["Media"][0]["Part"][0]["Stream"][0]["DOVIProfile"]
        lib = self.lib({listing("1", "movie", 0): {"Metadata": [one]}, "/library/metadata/77": {"Metadata": [one]}})
        self.assertIsNone(lib.find(self.FILE, "movie").dovi_profile)

    def test_the_default_audio_streams_language_is_kept(self):
        one = item("77", media(self.PLEX_FILE))
        streams = one["Media"][0]["Part"][0]["Stream"]
        streams[1].update({"languageTag": "en", "languageCode": "eng"})
        streams.append({"streamType": 2, "languageTag": "fr", "languageCode": "fra", "selected": True})
        lib = self.lib({listing("1", "movie", 0): {"Metadata": [one]}, "/library/metadata/77": {"Metadata": [one]}})
        self.assertEqual(lib.find(self.FILE, "movie").audio_language, "fr", "the selected stream, else the first")
        del streams[2]
        lib = self.lib({listing("1", "movie", 0): {"Metadata": [one]}, "/library/metadata/77": {"Metadata": [one]}})
        self.assertEqual(lib.find(self.FILE, "movie").audio_language, "en")
        del streams[1]["languageTag"]
        lib = self.lib({listing("1", "movie", 0): {"Metadata": [one]}, "/library/metadata/77": {"Metadata": [one]}})
        self.assertEqual(lib.find(self.FILE, "movie").audio_language, "en", "a three-letter code, made two")

    def test_atmos_is_told_by_the_track_whose_codec_and_channels_the_file_has(self):
        """media() says TrueHD with 8 channels."""
        atmos, plain = {"profile": "dolby truehd + dolby atmos"}, {"profile": None}
        for tracks, said in (([{"codec": "truehd", "channels": 8, **atmos}], True),
                             ([{"codec": "truehd", "channels": 8, "displayTitle": "English (TRUEHD 7.1 + Atmos)"}], True),
                             ([{"codec": "truehd", "channels": 8, **plain}], False),
                             ([{"codec": "truehd", "channels": 8, **plain}, {"codec": "eac3", "channels": 6, **atmos}], False),
                             ([{"codec": "truehd", "channels": 8, **plain, "title": "Atmos, the way it was mixed"}], False),
                             ([], False)):
            one = item("77", media(self.PLEX_FILE))
            one["Media"][0]["Part"][0]["Stream"][1:] = [{"streamType": 2, **t} for t in tracks]
            lib = self.lib({listing("1", "movie", 0): {"Metadata": [one]}, "/library/metadata/77": {"Metadata": [one]}})
            self.assertIs(lib.find(self.FILE, "movie").audio_atmos, said, tracks)

    def test_a_movies_folders_are_where_its_parts_sit(self):
        same = "/data/disk2/Movies/Quiet Bay (2015)/Quiet Bay (2015) [1080p].mkv"
        apart = "/data/disk2/Movies/Quiet Bay Old/Quiet Bay.mkv"
        one = item("77", media(same), media(self.PLEX_FILE))
        two = item("78", media(apart), media(self.PLEX_FILE))
        lib = self.lib({listing("1", "movie", 0): {"Metadata": [one]}, "/library/metadata/77": {"Metadata": [one]}})
        self.assertEqual(lib.find(self.FILE, "movie").folders, (f"{MOVIES}/Quiet Bay (2015)",))
        lib = self.lib({listing("1", "movie", 0): {"Metadata": [two]}, "/library/metadata/78": {"Metadata": [two]}})
        self.assertEqual(lib.find(self.FILE, "movie").folders,
                         (f"{MOVIES}/Quiet Bay (2015)", f"{MOVIES}/Quiet Bay Old"))

    def test_an_episodes_folders_are_its_shows_locations(self):
        ep = f"{TV}/Example Show/Season 01/e01.mkv"
        e = dict(item("90", media("/data/disk2/TV-Shows/Example Show/Season 01/e01.mkv"), title="Pilot"),
                 grandparentRatingKey="80")
        show = {"ratingKey": "80", "Location": [{"path": "/data/disk2/TV-Shows/Example Show"},
                                                {"path": "/data/disk2/TV-Shows/Example Show Classic"}]}
        lib = self.lib({listing("2", "show", 0): {"Metadata": [e]}, "/library/metadata/90": {"Metadata": [e]},
                        "/library/metadata/80": {"Metadata": [show]}})
        self.assertEqual(lib.find(ep, "show").folders,
                         (f"{TV}/Example Show", f"{TV}/Example Show Classic"))

    def test_an_item_without_streams_is_not_ready(self):
        bare = item("78", media(self.PLEX_FILE, streams=False))
        lib = self.lib({listing("1", "movie", 0): {"Metadata": [bare]}, "/library/metadata/78": {"Metadata": [bare]}})
        s = lib.find(self.FILE, "movie")
        self.assertEqual((s.rating_key, s.ready, s.dovi, s.display_title), ("78", False, False, ""))

    def test_find_gives_up_after_four_pages_and_the_full_index(self):
        full = {"Metadata": [item(str(i), media(f"/data/disk2/Movies/{i}.mkv")) for i in range(50)]}
        lib = self.lib({listing("1", "movie", n): full for n in range(10)})
        self.assertIsNone(lib.find(self.FILE, "movie"))
        self.assertEqual(sum(1 for c in self.plex.calls if "sort=addedAt" in c), 4)
        self.assertTrue(lib.known_absent(self.FILE, "movie"))
        self.assertFalse(lib.listed(self.FILE, "movie"))
        walks = sum(1 for c in self.plex.calls if "sort=addedAt" not in c and "/all?" in c)
        self.assertIsNone(lib.find(self.FILE, "movie"))
        self.assertEqual(sum(1 for c in self.plex.calls if "sort=addedAt" not in c and "/all?" in c), walks,
                         "the index is cached an hour")

    def test_find_locates_an_item_older_than_the_newest_200(self):
        full = {"Metadata": [item(str(i), media(f"/data/disk2/Movies/{i}.mkv")) for i in range(50)]}
        old = item("88", media(self.PLEX_FILE, 3840, "4k", "hevc"))
        data = {listing("1", "movie", n): full for n in range(4)}
        data[index_page("1", "movie", 0)] = {"Metadata": full["Metadata"] + [old]}
        data["/library/metadata/88"] = {"Metadata": [old]}
        lib = self.lib(data)
        self.assertEqual(lib.find(self.FILE, "movie").rating_key, "88")
        self.assertFalse(lib.known_absent(self.FILE, "movie"))
        self.assertTrue(lib.listed(self.FILE, "movie"))
        self.assertEqual([lib.listed(f, "movie") for f in ("/queue/Elsewhere/x.mkv",)], [False],
                         "a file outside every section is not listed (nor known absent)")

    def test_a_file_the_index_has_costs_one_request(self):
        full = {"Metadata": [item(str(i), media(f"/data/disk2/Movies/{i}.mkv")) for i in range(50)]}
        old = item("88", media(self.PLEX_FILE, 3840, "4k", "hevc"))
        data = {listing("1", "movie", n): full for n in range(4)}
        data[index_page("1", "movie", 0)] = {"Metadata": full["Metadata"] + [old]}
        data["/library/metadata/88"] = {"Metadata": [old]}
        now = [0.0]
        lib = self.lib(data, lambda: now[0])
        self.assertFalse(lib.at_hand(self.FILE, "movie"))
        lib.find(self.FILE, "movie")
        self.plex.calls.clear()
        self.assertTrue(lib.at_hand(self.FILE, "movie"))
        self.assertFalse(lib.at_hand(self.FILE, "show"))
        self.assertEqual(self.plex.calls, [], "asking that costs nothing")
        self.assertEqual(lib.find(self.FILE, "movie").rating_key, "88")
        self.assertEqual(self.plex.calls, ["/library/metadata/88"])
        now[0] = 3601.0
        self.assertFalse(lib.at_hand(self.FILE, "movie"), "the index is an hour old at most")

    def test_an_item_that_left_plex_since_the_index_is_looked_for_again(self):
        old, new = item("88", media(self.PLEX_FILE)), item("99", media(self.PLEX_FILE))
        full = {"Metadata": [item(str(i), media(f"/data/disk2/Movies/{i}.mkv")) for i in range(50)]}
        data = {**{listing("1", "movie", n): full for n in range(4)}, index_page("1", "movie", 0): {"Metadata": [old]},
                "/library/metadata/88": {"Metadata": [old]}}
        lib = self.lib(data)
        lib.find(self.FILE, "movie")
        self.plex.data.update({"/library/metadata/88": {}, listing("1", "movie", 0): {"Metadata": [new]},
                               "/library/metadata/99": {"Metadata": [new]}})
        self.assertEqual(lib.find(self.FILE, "movie").rating_key, "99")
        gone = urllib.error.HTTPError("http://plex.invalid", 404, "Not Found", {}, None)
        with mock.patch.object(self.plex, "get", side_effect=lambda path, get=self.plex.get:
                               (_ for _ in ()).throw(gone) if path.endswith("/88") else get(path)):
            self.assertEqual(lib.find(self.FILE, "movie").rating_key, "99")
        with mock.patch.object(self.plex, "get", side_effect=OSError("timed out")) as get:
            self.assertRaises(OSError, lib.find, self.FILE, "movie")
            self.assertEqual(get.call_count, 1, "Plex is not asked again when it does not answer")

    def test_a_short_page_ends_the_search(self):
        lib = self.lib({listing("1", "movie", 0): {"Metadata": [item("5", media("/data/disk2/Movies/a.mkv"))]}})
        self.assertIsNone(lib.find(self.FILE, "movie"))
        self.assertEqual(sum(1 for c in self.plex.calls if "/all?" in c), 1)

    def test_episodes_are_listed_as_type_4_in_the_show_section(self):
        ep = f"{TV}/Example Show/Season 01/e01.mkv"
        e = item("90", media("/data/disk2/TV-Shows/Example Show/Season 01/e01.mkv"), title="Pilot", year=2008)
        lib = self.lib({listing("2", "show", 0): {"Metadata": [e]}, "/library/metadata/90": {"Metadata": [e]}})
        self.assertEqual(lib.find(ep, "show").title, "Pilot")

    def test_section_is_cached_and_refresh_names_only_that_path(self):
        lib = self.lib({})
        lib.refresh(self.FILE)
        lib.refresh(self.FILE)
        self.assertEqual(self.plex.refreshed, [("1", self.PLEX_FILE)] * 2)
        self.assertEqual(self.plex.calls.count("/library/sections"), 1)
        self.assertIsNone(lib.section_for("/elsewhere/x.mkv"))

    def test_a_file_plex_cannot_see_is_none(self):
        lib = self.lib({})
        self.assertIsNone(lib.find("/queue/Other/x.mkv", "movie"))
        lib.refresh("/queue/Other/x.mkv")
        self.assertEqual(self.plex.refreshed, [])


class Films(unittest.TestCase):
    """What the organizer reads: every film of a section, and which film a file is."""
    lib = Library.lib

    def film(self, rk, *files, guid="plex://movie/abc", **more):
        return dict(item(rk, *[media(f"/data/disk2/Movies/{f}") for f in files], **more), guid=guid)

    def walks(self):
        return sum(1 for c in self.plex.calls if "/all?" in c and "sort=" not in c)

    def test_films_walks_the_section_once_with_guids(self):
        first = [self.film(str(i), f"{i}.mkv", guid=f"plex://movie/{i}") for i in range(500)]
        lib = self.lib({index_page("1", "movie", 0): {"Metadata": first},
                        index_page("1", "movie", 1): {"Metadata": [self.film("900", "a.mkv", "b.mkv", edition="IMAX")]}})
        films = lib.films("1")
        self.assertEqual(len(films), 502)
        one = films["/data/disk2/Movies/b.mkv"]
        self.assertEqual((one.rating_key, one.guid, one.title, one.year, one.edition, one.matched),
                         ("900", "plex://movie/abc", "Quiet Bay", 2015, "IMAX", True))
        self.assertEqual(self.walks(), 2)
        self.assertTrue(lib.listed(f"{MOVIES}/a.mkv", "movie"))
        self.assertEqual(lib.film_for(f"{MOVIES}/a.mkv"), one)
        self.assertEqual(self.walks(), 2, "one walk serves both")
        self.assertIsNotNone(lib.film_for(f"{MOVIES}/a.mkv", fresh=True))
        self.assertEqual(self.walks(), 4)

    def test_base_guid_cuts_the_edition(self):
        self.assertEqual(base_guid("plex://movie/abc/edition/imax"), "plex://movie/abc")
        self.assertEqual(base_guid("plex://movie/abc"), "plex://movie/abc")

    def test_unmatched_items_have_no_film_key(self):
        lib = self.lib({index_page("1", "movie", 0): {"Metadata": [
            self.film("1", "a.mkv", guid="local://77"), self.film("2", "b.mkv", guid="com.plexapp.agents.none://x"),
            self.film("3", "c.mkv", guid="plex://movie/abc/edition/imax"),
            self.film("4", "e.mkv", guid="tv.plex.agents.none://4")]}})
        self.assertEqual([lib.film_key_for(f"{MOVIES}/{n}.mkv") for n in "abcde"],
                         [None, None, "plex://movie/abc", None, None])
        self.assertEqual([lib.film_for(f"{MOVIES}/{n}.mkv").matched for n in "abce"], [False, False, True, False])
        self.assertIsNone(lib.film_key_for("/queue/Elsewhere/x.mkv"))

    def test_movie_locations_are_relay_paths(self):
        lib = self.lib({"/library/sections": {"Directory": [
            {"key": "1", "type": "movie", "Location": [{"path": "/data/disk2/Movies/"}, {"path": "/elsewhere/Films"}]},
            {"key": "2", "type": "show", "Location": [{"path": "/data/disk2/TV-Shows"}]}]}})
        self.assertEqual(lib.movie_locations(), [MOVIES], "no TV, and nothing the relay does not serve")

    def test_a_library_of_other_videos_is_no_movies_library(self):
        """Plex calls it one, but looks nothing up in it."""
        section = lambda key, name, agent: {"key": key, "type": "movie", "agent": agent,
                                            "Location": [{"path": f"/data/disk2/{name}"}]}
        lib = self.lib({"/library/sections": {"Directory": [
            section("1", "Movies", "tv.plex.agents.movie"), section("2", "Old Movies", "com.plexapp.agents.imdb"),
            section("3", "Other", "tv.plex.agents.none"), section("4", "Old Other", "com.plexapp.agents.none")]}})
        self.assertEqual(lib.movie_locations(), [MOVIES, MOVIES.replace("Movies", "Old Movies")])
        self.assertEqual(lib.section_for("/data/disk2/Other/a.mkv"), "3", "its videos are still found")


class Patience(unittest.TestCase):
    """The client for work nobody waits for."""

    def setUp(self):
        self.now, self.slept, self.fail, self.calls = 0.0, [], [], []

    def get(self, path):
        self.calls.append((self.now, path))
        if self.fail:
            raise self.fail.pop(0)
        return {"ok": path}

    put = fetch = get

    def post(self, path, data):
        self.get(path)
        self.calls[-1] += (data,)

    def refresh(self, section, path):
        return self.get(f"{section} {path}")

    def patient(self):
        def sleep(s):
            self.slept.append(s)
            self.now += s
        return PatientPlex(self, sleep=sleep, clock=lambda: self.now)

    def test_plex_reads_retry_three_times_then_raise_plex_down(self):
        self.fail = [OSError("away")] * 4
        with self.assertRaises(PlexDown):
            self.patient().get("/x")
        self.assertEqual([s for s in self.slept if s >= 5], [5, 15, 45])
        self.assertEqual(len(self.calls), 4)

    def test_an_answer_after_a_failure_is_the_answer(self):
        self.fail = [ValueError("half a page"), http.client.RemoteDisconnected()]
        self.assertEqual(self.patient().get("/x"), {"ok": "/x"})
        self.fail = [OSError("away")]
        self.patient().refresh("1", "/data")
        self.fail = [OSError("away")]
        self.patient().put("/y")

    def test_an_item_plex_does_not_have_is_no_outage(self):
        self.fail = [urllib.error.HTTPError("u", 404, "Not Found", {}, None)]
        self.assertEqual(self.patient().get("/library/metadata/1"), {})
        self.assertEqual(self.slept, [])

    def test_a_refusal_is_an_answer_too_and_not_asked_again(self):
        for ask in (lambda p: p.put("/y"), lambda p: p.post("/z", b"data")):
            self.fail = [urllib.error.HTTPError("u", 400, "Bad Request", {}, None)]
            with self.assertRaises(urllib.error.HTTPError):
                ask(self.patient())
        self.assertEqual(self.slept, [])

    def test_a_picture_is_given_as_it_is_and_none_where_there_is_none(self):
        self.assertEqual(self.patient().fetch("/library/metadata/1/thumb"), {"ok": "/library/metadata/1/thumb"})
        self.fail = [urllib.error.HTTPError("u", 404, "Not Found", {}, None)]
        self.assertIsNone(self.patient().fetch("/library/metadata/1/thumb"))
        self.fail = [OSError("away")]
        self.patient().post("/z", b"data")
        self.assertEqual(self.calls[-1][1:], ("/z", b"data"))

        plex = self.patient()
        for i in range(9):
            plex.get(f"/{i}")
        self.assertGreaterEqual(self.calls[-1][0] - self.calls[0][0], 2.0)


if __name__ == "__main__":
    unittest.main()
