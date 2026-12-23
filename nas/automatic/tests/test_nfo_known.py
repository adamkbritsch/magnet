"""Past downloads and the .nfo files (the hub, 2026-12-22): a record whose old path finds nothing is matched by its
release name to the film, the season or the episode it belongs to. Made-up names; the real match rule."""
import unittest

from automatic.nfo import search
from automatic.nfo.doc import (Episode, Found, Link, MadeFrom, MovieDoc, Quality, Season, ShowDoc, UniqueId, Version, derive)
from automatic.nfo.release import parse_release
from test_nfo_runners import FakeCtx, ago, hx
from test_nfo_search import FakeSonarr

FILM = "/queue/Vol/Movies/Example Film (2017)"
SHOW = "/queue/Vol/TV/Example Show (2015)"
WEB = "1080p.AMZN.WEB-DL.DDP5.1.H.264-GRP"
RENAMED = "Example Film (2017) [1080p WEB-DL x264 DDP 5.1]-GRP.mkv"


def rec(name, n=1, **kw):
    return dict({"infohash": hx(n), "name": name, "nas_path": "", "trackers": [], "magnet": "",
                 "first_seen": "2026-01-02T03:04:05Z", "sources": ["choice-log"]}, **kw)


def ep(key, file, **kw):
    return Episode(key=key, file=f"Season {key[1:3]}/{file}", size=9, quality=Quality.from_release(parse_release(file), source_from="name"), **kw)


class Fixture(unittest.TestCase):
    def setUp(self):
        self.ctx = FakeCtx()
        self.ctx.sonarr = FakeSonarr([{"title": "Example Show", "tvdbId": 5}])
        self.film(RENAMED)
        self.show(*[f"Example.Show.S01E0{n}.The.Pier.{n}.{WEB}.mkv" for n in (1, 2, 3)])

    def film(self, *files, links=(), history=()):
        self.ctx.docs[FILM] = MovieDoc(title="Example Film", year=2017, links=list(links), history=list(history), versions=[
            Version(file=f, size=9, quality=Quality.from_release(parse_release(f), source_from="name")) for f in files])

    def show(self, *files, **kw):
        eps = [ep(f"S01E0{n}", f) for n, f in enumerate(files, 1)]
        self.ctx.docs[SHOW] = ShowDoc(title="Example Show", year=2015, ids=[UniqueId("tvdb", "5")],
                                      seasons=[Season(number=1, folder="Season 01", episodes=eps)], **kw)

    def place(self, row):
        """[(target, how, kind, covers, match)] and why not."""
        links, why = search.known_links(self.ctx, row if isinstance(row, dict) else rec(row), search.known_index(self.ctx.docs.items()))
        return [(t, k["found"]["how"], k["kind"], k["covers"], k["match"]) for t, k in links], why

    def refused(self, name, why):
        self.assertEqual(self.place(name), ([], why), name)


class Films(Fixture):
    def test_a_record_finds_its_film_by_name(self):
        self.assertEqual(self.place("Example.Film.2017.1080p.WEB-DL.DDP5.1.H.264-ABC"), ([(FILM, "known-record", "movie", "", "exact")], ""))
        self.assertEqual(self.place("Example.Film.2017.1080p.BluRay.DDP5.1.x264-ABC"), ([(FILM, "known-record", "movie", "", "better")], ""))

    def test_why_one_does_not(self):
        self.refused("Other.Film.2017.1080p.WEB-DL.DDP5.1.H.264-GRP", "not in the library")
        self.refused("Example.Film.1998.1080p.WEB-DL.DDP5.1.H.264-GRP", "year")
        self.refused("Example.Film.2017.720p.WEB-DL.DDP5.1.H.264-GRP", "resolution")
        self.refused("Example.Film.2017.1080p.HDTS.x264-ABC", "bad source")
        self.refused("Example.Film.2017.1080p.WEB-DL.DDP5.1.H.264-GRP.exe", "bad source")
        self.refused("Example.Film.2018.1080p.WEB-DL.DDP5.1.H.264-GRP", "identity")
        self.refused("", "no name")

    def test_the_link_is_whole(self):
        [(_, link)], _ = search.known_links(self.ctx, rec("Example.Film.2017.1080p.WEB-DL.DDP5.1.H.264-ABC", 7), search.known_index(self.ctx.docs.items()))
        self.assertEqual((link["infohash"], link["name"], link["status"], link["covers_from"], link["found"]["at"]),
                         (hx(7), "Example.Film.2017.1080p.WEB-DL.DDP5.1.H.264-ABC", "unchecked", "name", "2026-01-02T03:04:05Z"))
        self.assertTrue(link["uri"].startswith("magnet:?xt=urn:btih:" + hx(7)))

    def test_a_file_that_kept_its_release_name_is_that_records_download(self):
        name = "Example.Film.2017.1080p.WEB-DL.DDP5.1.H.264-GRP"
        self.film(name + ".mkv")
        self.assertEqual(self.place(name + "[EZTVx.to]"), ([(FILM, "original-download", "movie", "", "exact")], ""))
        self.film(name + ".mkv", "Example.Film.2017.Extended.1080p.WEB-DL.DDP5.1.H.264-GRP.mkv")
        self.assertEqual(self.place(name)[0][0][1], "known-record", "another version came from elsewhere")

    def test_an_original_takes_its_files_quality_where_the_name_is_silent(self):
        self.film("Example.Film.2017.1080p.WEB-DL.H.264-GRP.mkv")
        self.ctx.docs[FILM].versions[0].quality.audio = "DDP"
        [(_, link)], _ = search.known_links(self.ctx, rec("Example.Film.2017.1080p.WEB-DL.H.264-GRP"), search.known_index(self.ctx.docs.items()))
        self.assertEqual((link["found"]["how"], link["quality"]["audio"]), ("original-download", "DDP"))

    def test_the_torrent_a_renamed_file_came_from_stays_a_link_whatever_it_is(self):
        self.film("Example Film (2017) [1080p WEBRip x264 AC3 2.0]-GRP.mkv")
        self.assertEqual(self.place("Example.Film.2017.1080p.HDTS.x264.AC3-GRP"), ([(FILM, "known-record", "movie", "", "exact")], ""))
        self.refused("Example.Film.2017.1080p.HDTS.x264.AC3-ABC", "bad source")

    def test_a_master_that_kept_a_plain_name_is_still_this_film(self):
        self.film("Example.Film.2017.HDR.2160p.WEB.h265-GRP HDR10 DV upscaled.mkv")
        self.assertEqual(self.place("Example Film 2017 HDR 2160p WEB H265-GRP"), ([(FILM, "original-download", "movie", "", "stand-in")], ""))
        self.assertEqual(self.place("Example Film 2017 2160p WEB H265-ABC"), ([(FILM, "known-record", "movie", "", "stand-in")], ""))
        self.refused("Example Film 2009 HDR 2160p WEB H265-GRP", "year")
        name = "Example.Film.2017.1080p.WEB-DL.DDP5.1.H.264-GRP"
        d = self.ctx.docs[FILM]
        d.links = [Link(id="L1", kind="movie", name=name, infohash=hx(1), match="stand-in", quality=Quality.from_release(parse_release(name), source_from="name")),
                   Link(id="L2", kind="movie", name="Other.Film.2017.1080p.WEB-DL.DDP5.1.H.264-GRP", infohash=hx(2), match="stand-in")]
        derive(d)
        self.assertEqual(d.versions[0].covered_by, "L1", "and the link covers it")

    def test_a_plain_web_record_is_kept_for_a_web_dl(self):
        self.film("Example Film (2017) [2160p WEB-DL HDR10+ DV HEVC 10bit DDP 5.1 Atmos]-GRP.mkv")
        self.assertEqual(self.place("Example.Film.2017.HDR.2160P.WEB.H265-ABC"), ([(FILM, "known-record", "movie", "", "exact")], ""))
        self.film("Example Film (2017) [2160p UHD BluRay HDR10 HEVC 10bit DDP 5.1]-GRP.mkv")
        self.refused("Example.Film.2017.HDR.2160P.WEB.H265-ABC", "source")

    def test_one_already_there_or_dropped_is_left_alone(self):
        name = "Example.Film.2017.1080p.WEB-DL.DDP5.1.H.264-ABC"
        self.film(RENAMED, links=[Link(id="L1", infohash=hx(1))])
        self.refused(name, "already a link")
        self.film(RENAMED, history=[Link(id="L1", infohash=hx(1))])
        self.refused(name, "dropped before")


class Shows(Fixture):
    def test_an_episode_goes_to_its_episode_and_a_pack_to_its_season(self):
        self.assertEqual(self.place("Example.Show.S01E02.1080p.WEB-DL.DDP5.1.H.264-ABC"), ([(SHOW, "known-record", "episode", "S01E02", "exact")], ""))
        self.assertEqual(self.place("Example.Show.S01.1080p.WEB-DL.DDP5.1.H.264-ABC"), ([(SHOW, "known-record", "season-pack", "S01", "exact")], ""))
        self.refused("Example.Show.S01E09.1080p.WEB-DL.DDP5.1.H.264-ABC", "no such episode on the NAS")
        self.refused("Example.Show.S04.1080p.WEB-DL.DDP5.1.H.264-ABC", "no such episode on the NAS")
        self.refused("Example.Show.Complete.Series.1080p.WEB-DL.DDP5.1.H.264-ABC", "names no season")
        self.refused("Example.Show.S01E02.720p.WEB-DL.DDP5.1.H.264-ABC", "resolution")

    def test_an_episode_of_two(self):
        self.show()
        self.ctx.docs[SHOW].seasons[0].episodes = [ep("S01E01-E02", f"Example.Show.S01E01E02.{WEB}.mkv")]
        for name, how in ((f"Example.Show.S01E01-E02.{WEB}", "original-download"), (f"Example.Show.S01E01-E02.{WEB[:-3]}ABC", "known-record")):
            self.assertEqual(self.place(name)[0][0][:4], (SHOW, how, "episode", "S01E01-E02"))
        self.refused("Example.Show.S01E01.1080p.WEB-DL.DDP5.1.H.264-ABC", "no such episode on the NAS")

    def test_the_files_own_name_is_its_download(self):
        self.assertEqual(self.place(f"Example Show S01E02 The Pier 2 {WEB.replace('.', ' ')}[eztv]"),
                         ([(SHOW, "original-download", "episode", "S01E02", "exact")], ""))

    def test_a_pack_is_the_download_only_of_a_season_it_all_came_from(self):
        self.assertEqual(self.place(f"Example.Show.S01.{WEB}"), ([(SHOW, "original-download", "season-pack", "S01", "exact")], ""))
        self.show(f"Example.Show.S01E01.The.Pier.{WEB}.mkv", "Example.Show.S01E02.1080p.WEB-DL.DDP5.1.H.264-ABC.mkv")
        self.assertEqual(self.place(f"Example.Show.S01.{WEB}")[0][0][:4], (SHOW, "known-record", "season-pack", "S01"))

    def test_a_master_named_as_its_source_was_made_from_it(self):
        # nine records of the library's, under made-up names (the hub, 12-23)
        self.show("Example.Show.S01E01.The.Pier.2160p.AMZN.WEB-DL.DDP5.1.x265-GRP HDR10 DV upscaled.mkv",
                  "Example Show - S01E02 - The Pier WEBDL-2160p HDR10 DV upscaled.mkv",
                  "Example.Show.S01E03.2160p.WEB.x265-GRP[EZTVx.to] HDR10 DV upscaled.mkv",
                  "Example Show - S01E04 - The Pier WEBDL-2160p.mkv")
        for name, how, unit, match in (
                ("Example Show S01E01 1080p WEB x264-abcdef", "known-record", "S01E01", "stand-in"),
                ("Example.SHOW.S01E01.iNTERNAL.1080p.WEB.H264-ABC[rartv]", "known-record", "S01E01", "stand-in"),
                ("example.show.s01e01.internal.720p.web.h264-abcde[eztv].mkv[eztvx.to]", "known-record", "S01E01", "stand-in"),
                ("Example Show S01E02 1080p WEB H264-ABCDE", "known-record", "S01E02", "stand-in"),
                ("Example Show S01E02 The Pier 1080p WEB", "known-record", "S01E02", "stand-in"),
                ("Example.Show.S01E03.1080p.WEB.h264-GRP[EZTVx.to].mkv", "original-download", "S01E03", "stand-in"),
                ("Example Show S01E04 2160p WEB H265-ABCD", "known-record", "S01E04", "exact")):
            self.assertEqual(self.place(name), ([(SHOW, how, "episode", unit, match)], ""), name)
        for name in ("Example.Show.S01E01.The.Pier.1080p.AMZN.WEBRip.DDP5.1.x264-GRP[rartv]", "Example Show S01E01 1080p HDTV x264-ABC"):
            self.refused(name, "source")

    def test_a_link_to_what_a_master_was_made_from_covers_it_and_takes_nothing_from_it(self):
        self.show("Example.Show.S01E01.2160p.WEB.x265-GRP HDR10 DV upscaled.mkv")
        [(_, link)], _ = search.known_links(self.ctx, rec("Example.Show.S01E01.1080p.WEB.h264-GRP"), search.known_index(self.ctx.docs.items()))
        self.assertNotIn("quality", link, "its HDR and Dolby Vision were made here")
        d = self.ctx.docs[SHOW]
        d.links = [Link(id="L1", kind="episode", covers="S01E01", name=link["name"], infohash=hx(1), match=link["match"], found=Found(how=link["found"]["how"]),
                        quality=Quality.from_release(parse_release(link["name"]), source_from="name"))]
        derive(d)
        self.assertEqual(d.seasons[0].episodes[0].covered_by, "L1")

    def test_a_file_made_here_by_other_means_is_no_download(self):
        self.show(f"Example.Show.S01E01.{WEB}.mkv")
        self.ctx.docs[SHOW].seasons[0].episodes[0].made_from = MadeFrom(release="", by="ai")
        self.assertEqual(self.place(f"Example.Show.S01E01.{WEB}")[0][0][1], "known-record")

    def test_a_title_two_shows_share_is_unsure_but_the_files_own_name_is_not(self):
        self.ctx.sonarr.hits.append({"title": "Example Show", "tvdbId": 6})
        self.refused("Example.Show.S01E02.1080p.WEB-DL.DDP5.1.H.264-ABC", "identity")
        self.assertEqual(self.place(f"Example.Show.S01E02.The.Pier.2.{WEB}")[0][0][1], "original-download")
        self.assertEqual(self.place("Example.Show.2015.S01E02.1080p.WEB-DL.DDP5.1.H.264-ABC")[0][0][1], "known-record")

    def test_a_show_is_found_by_its_year_its_country_its_number_and_its_folders_name(self):
        for folder, title, year, name in (("Harbour 2099 (2026)", "Harbour 2099", 2026, "Harbour.2099"), ("Harbour (US) (2015)", "Harbour (US)", 2015, "Harbour.US"),
                                          ("Harbour (2017)", "Example", 2017, "Harbour"), ("Harbour (2015)", "Harbour", 2015, "Harbour.2015")):
            there = "/queue/Vol/TV/" + folder
            self.ctx.docs = {there: ShowDoc(title=title, year=year, ids=[UniqueId("tvdb", "5")],
                                            seasons=[Season(number=1, episodes=[ep("S01E01", f"{name}.S01E01.{WEB}.mkv")])])}
            self.ctx.sonarr = FakeSonarr([{"title": t, "tvdbId": 5} for t in {title, "Harbour"}])
            self.assertEqual([p[0] for p in self.place(f"{name}.S01E01.1080p.WEB-DL.DDP5.1.H.264-ABC")[0]], [there], folder)

    def test_an_offloaded_episode_is_not_on_the_nas(self):
        self.ctx.docs[SHOW].seasons[0].episodes[1].on_nas = False
        self.refused("Example.Show.S01E02.1080p.WEB-DL.DDP5.1.H.264-ABC", "no such episode on the NAS")


if __name__ == "__main__":
    unittest.main()
