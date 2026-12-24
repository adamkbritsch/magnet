"""The match rule on names a site really sends (the hub's list, 2026-12-22): made-up titles only.

An outcome is "refuse", "unknown" (kept, but something is unconfirmed: ranked last, gates nothing), "exact" or
"better"."""
import unittest
from dataclasses import replace

from automatic.nfo.match import SAME_FILE_MIN, match_detail, name_numbers, rank, show_title, unconfirmed
from automatic.nfo.names import other_name, own_release
from automatic.nfo.release import parse_release
from automatic.nfo.types import Candidate

GB = 10 ** 9
FILM = "A Film (2019) [1080p BluRay x264 DTS 5.1].mkv"
REST = "1080p.BluRay.x264.DTS.5.1-GRP"


def judge(nas, name, **kw):
    nas = parse_release(nas) if isinstance(nas, str) else nas
    kind, states = match_detail(nas, parse_release(name), cand_name=name, nas_size=20 * GB, cand_size=20 * GB, **kw)
    return "refuse" if kind is None else "unknown" if unconfirmed(states) else kind


def why(nas, name, **kw):
    return match_detail(parse_release(nas), parse_release(name), cand_name=name, **kw)[1].get("refused")


class Case(unittest.TestCase):
    def outcomes(self, nas, want, *names, **kw):
        for name in names:
            self.assertEqual(judge(nas, name, **kw), want, name)


class BadSources(Case):
    def test_a_cinema_or_preview_copy_never_matches(self):
        for w in ("HDCAM", "HD-CAM", "CAM", "CAMRip", "HDTS", "HD-TS", "TELESYNC", "TS", "HDTC", "TELECINE", "TC", "DVDSCR",
                  "SCREENER", "WEB.SCREENER", "R5", "WORKPRINT"):
            self.outcomes(FILM, "refuse", f"A.Film.2019.1080p.{w}.x264.DTS.5.1-GRP")
        self.assertEqual(why(FILM, "A.Film.2019.1080p.HDCAM.x264.DTS.5.1-GRP"), "bad source")

    def test_line_audio_burned_in_subtitles_and_samples_never_match(self):
        self.outcomes(FILM, "refuse", "A.Film.2019.1080p.BluRay.LiNE.x264.DTS.5.1-GRP", "A.Film.2019.1080p.BluRay.Mic.Audio.x264-GRP",
                      "A.Film.2019.1080p.BluRay.HC.x264.DTS.5.1-GRP", "A.Film.2019.1080p.BluRay.KORSUB.x264.DTS.5.1-GRP",
                      "A.Film.2019.1080p.BluRay.HardSubs.x264.DTS.5.1-GRP", "A.Film.2019.1080p.BluRay.x264.DTS.5.1.SAMPLE-GRP")

    def test_a_disc_image_never_matches(self):
        self.outcomes(FILM, "refuse", "A.Film.2019.1080p.BluRay.x264.DTS.5.1-GRP.iso", "A.Film.2019.COMPLETE.BLURAY.1080p.AVC.DTS.5.1-GRP",
                      "A.Film.2019.1080p.BluRay.BD50.AVC.DTS.5.1-GRP", "A.Film.2019.1080p.Full.Disc.BluRay.AVC.DTS.5.1-GRP")
        show = "Example Show (2016) - S01E01 [1080p BluRay x264 DTS 5.1].mkv"
        self.outcomes(show, "exact", "Example.Show.S01.COMPLETE.BluRay.1080p.x264.DTS.5.1-GRP")      # an encode of the season
        self.outcomes(show, "refuse", "Example.Show.S01.COMPLETE.BLURAY.1080p.AVC.DTS.5.1-GRP")

    def test_only_the_words_after_the_year_or_the_quality_count(self):
        self.outcomes("Cam (2018) [1080p BluRay x264 DTS 5.1].mkv", "exact", "Cam.2018.1080p.BluRay.x264.DTS.5.1-GRP")
        self.outcomes("The Line (2020) [1080p BluRay x264 DTS 5.1].mkv", "exact", f"The.Line.2020.{REST}")
        show = "Example Show - S01E05 [1080p BluRay x264 DTS 5.1].mkv"
        self.outcomes(show, "exact", f"Example.Show.S01E05.{REST}", f"Example.Show.S01E05.The.Long.Line.{REST}",
                      f"Example.Show.S01E05.Sample.Cam.3D.{REST}", f"Example.Show.S01E05.The.Uncut.Version.{REST}")
        self.outcomes(show, "refuse", "Example.Show.S01E05.The.Long.Line.1080p.BluRay.HC.x264.DTS.5.1-GRP")
        self.outcomes(FILM, "exact", "A.Film.2019.1080p.BluRay.x264.DTS.5.1-LiNE", "A.Film.2019.1080p.BluRay.x264.DTS.5.1-SAMPLE")

    def test_a_bare_ts_counts_only_when_no_other_source_is_named(self):
        self.outcomes(FILM, "exact", "A.Film.2019.1080p.BluRay.TS.x264.DTS.5.1-GRP")

    def test_3d_and_upscaled_match_only_a_copy_that_is_the_same(self):
        flat = ("A.Film.2019.1080p.3D.HSBS.BluRay.x264.DTS.5.1-GRP", "A.Film.2019.1080p.3D.Half-OU.BluRay.x264.DTS.5.1-GRP",
                "A.Film.2019.1080p.H-SBS.BluRay.x264.DTS.5.1-GRP")
        self.outcomes(FILM, "refuse", *flat)
        self.outcomes("A Film (2019) {edition-3D} [1080p BluRay x264 DTS 5.1].mkv", "exact", *flat[:2])
        self.outcomes("A Film (2019) {edition-3D} [1080p BluRay x264 DTS 5.1].mkv", "refuse", f"A.Film.2019.{REST}")
        up = "A.Film.2019.2160p.AI.Upscaled.BluRay.x265.DTS.5.1-GRP"
        self.outcomes(FILM, "refuse", up, "A.Film.2019.2160p.UPSCALE.BluRay.x265.DTS.5.1-GRP")
        self.outcomes("A Film (2019) [2160p BluRay HEVC DTS 5.1 AI-Enhanced].mkv", "exact", up)
        self.assertIsNone(match_detail(parse_release("A Film (2019) [2160p BluRay HEVC 10bit DTS 5.1]-GRP HDR10 DV upscaled.mkv"),
                                       parse_release(up), cand_name=up, stand_in=True)[0], "an upscale is no master's source")


class Cuts(Case):
    def test_another_cut_is_no_match(self):
        for w in ("Redux", "UNCUT", "Despecialized", "Black.and.Chrome", "Assembly.Cut", "Ultimate.Cut", "Producers.Cut",
                  "TV.Cut", "Alternate.Cut", "Zebra.Cut", "Fan.Edit", "FanEdit", "Colorized", "Special.Edition", "Extended.Cut",
                  "Directors.Edition"):
            self.outcomes(FILM, "refuse", f"A.Film.2019.{w}.{REST}")
        self.assertEqual(why(FILM, f"A.Film.2019.Zebra.Cut.{REST}"), "edition")

    def test_a_label_is_unknown_not_another_cut(self):
        for w in ("50th.Anniversary.Edition", "Anniversary", "Criterion", "Criterion.Collection", "Zebra.Edition",
                  "Collectors.Edition", "Remastered", "4K.Remaster"):
            self.outcomes(FILM, "unknown", f"A.Film.2019.{w}.{REST}")
        self.outcomes(FILM, "exact", f"A.Film.2019.REPACK.{REST}", f"A.Film.2019.PROPER.{REST}")

    def test_the_owners_own_unusual_cut_matches_the_same_words(self):
        mine = "A Film (2019) {{edition-{}}} [1080p BluRay x264 DTS 5.1].mkv"
        self.outcomes(mine.format("Ultimate Cut"), "exact", f"A.Film.2019.Ultimate.Cut.{REST}", f"A.Film.2019.The.Ultimate.Cut.{REST}")
        self.outcomes(mine.format("Ultimate Cut"), "unknown", f"A.Film.2019.{REST}")
        self.outcomes(mine.format("Ultimate Cut"), "refuse", f"A.Film.2019.Zebra.Cut.{REST}")
        for asked, theirs in (("Director's Cut", "Directors.Cut"), ("Extended Edition", "EXTENDED"), ("Extended", "Extended.Cut"),
                            ("Theatrical Cut", "Theatrical"), ("Unrated", "Unrated.Uncut"), ("Redux", "Redux"),
                            ("Black & Chrome", "Black.and.Chrome"), ("50th Anniversary Edition", "50th.Anniversary.Edition"),
                            ("Remastered", "Remastered")):
            self.outcomes(mine.format(asked), "exact", f"A.Film.2019.{theirs}.{REST}")


class SpecialVersions(Case):
    """A version of a whole show (longer episodes, a colorized one) is another cut, for a show that isn't it."""
    SAYS = ("Example.Show.S01E01.Superfan.Episodes.1080p.WEB-DL.DDP5.1.x264-AAA",
            "Example.Show.S01E01.COLORIZED.1080p.WEB-DL.DDP5.1.x264-AAA", "Example.Show.S01E01.Colourised.1080p.WEB-DL.DDP5.1.x264-AAA")
    MINE = "Example Show - S01E01 [1080p WEB-DL x264 DDP 5.1]-GRP.mkv"

    def test_an_ordinary_show_takes_no_special_version(self):
        for name in self.SAYS:
            self.assertEqual(why(self.MINE, name), "edition", name)

    def test_a_show_of_that_version_takes_its_own(self):
        for version, names in (("Superfan Episodes", self.SAYS[:1]), ("Color", self.SAYS[1:]), ("Colorized", self.SAYS[1:2])):
            for name in names:
                nas = replace(parse_release(self.MINE), version=version)
                self.assertEqual(match_detail(nas, parse_release(name), cand_name=name)[0], "exact", (version, name))

    def test_a_title_that_says_the_word_is_safe(self):
        self.assertIsNone(why(self.MINE, "Example.Show.S01E01.The.Superfan.1080p.WEB-DL.DDP5.1.x264-AAA"), "an episode's title")
        self.assertIsNotNone(judge(parse_release("Superfan (2017) [1080p WEB-DL x264 DDP 5.1]-GRP.mkv"),
                                   "Superfan.2017.1080p.WEB-DL.DDP5.1.x264-AAA"))


class Titles(Case):
    def test_ampersand_accents_and_site_prefixes_are_the_same_title(self):
        salt = "Salt & Stone (2019) [1080p BluRay x264 DTS 5.1].mkv"
        self.outcomes(salt, "exact", f"Salt.and.Stone.2019.{REST}", f"Salt.&.Stone.2019.{REST}")
        self.outcomes(salt, "refuse", f"Salt.2019.{REST}")
        self.outcomes("Salt and Stone (2019) [1080p BluRay x264 DTS 5.1].mkv", "exact", f"Salt.&.Stone.2019.{REST}")
        self.outcomes("\u00c9lodie (2019) [1080p BluRay x264 DTS 5.1].mkv", "exact", f"Elodie.2019.{REST}", f"\u00c9lodie.2019.{REST}")
        self.outcomes("Sm\u00f8rg\u00e5s (2019) [1080p BluRay x264 DTS 5.1].mkv", "exact", f"Smorgas.2019.{REST}")
        self.outcomes(FILM, "exact", "www.Site.org    -    A Film 2019 1080p BluRay x264 DTS 5.1-GRP",
                      f"[ www.Site.com ] - A.Film.2019.{REST}", f"[Site.com] A.Film.2019.{REST}", f"www.site.net - A.Film.2019.{REST}")
        self.outcomes("Example Show - S01E05 [1080p BluRay x264 DTS 5.1].mkv", "exact",
                      f"www.Site.org - Example.Show.S01E05.{REST}")

    def test_titles_in_another_script_are_compared_not_ignored(self):
        self.outcomes("\u041f\u0440\u0438\u043c\u0435\u0440 (2019) [1080p BluRay x264 DTS 5.1].mkv", "refuse",
                      f"\u0414\u0440\u0443\u0433\u043e\u0439.2019.{REST}")

    def test_a_year_one_off_or_missing_is_unknown(self):
        self.outcomes(FILM, "unknown", f"A.Film.2020.{REST}", f"A.Film.2018.{REST}", f"A.Film.{REST}")
        self.outcomes(FILM, "refuse", f"A.Film.2009.{REST}", f"A.Film.2021.{REST}", f"A.Film.2.2019.{REST}")
        self.assertEqual(match_detail(parse_release(FILM), parse_release(f"A.Film.2020.{REST}"))[1]["identity"], "unknown")

    def test_a_missing_series_prefix_or_subtitle_is_unknown_when_the_year_agrees(self):
        prefixed, subtitled = ("Big Saga - The Example (2019) [1080p BluRay x264 DTS 5.1].mkv",
                               "Glass Thing - A Knives Tale (2019) [1080p BluRay x264 DTS 5.1].mkv")
        self.outcomes(prefixed, "unknown", f"The.Example.2019.{REST}")
        self.outcomes(subtitled, "unknown", f"Glass.Thing.2019.{REST}")
        self.outcomes(subtitled, "exact", f"Glass.Thing.A.Knives.Tale.2019.{REST}")
        self.outcomes(subtitled, "refuse", f"Glass.Thing.2020.{REST}", f"Glass.Thing.{REST}", f"Knives.2019.{REST}")

    def test_a_numbered_part_is_another_film(self):
        for title in ("A Film - Part Two", "A Film - Vol. 2", "A Film - Chapter 4", "A Film - II", "A Film - Part Two - The End"):
            self.outcomes(f"{title} (2019) [1080p BluRay x264 DTS 5.1].mkv", "refuse", f"A.Film.2019.{REST}")
        self.outcomes("A Film - Part Two (2019) [1080p BluRay x264 DTS 5.1].mkv", "refuse", f"Part.Two.2019.{REST}")
        self.outcomes("A Film - Part Two (2019) [1080p BluRay x264 DTS 5.1].mkv", "exact", f"A.Film.Part.Two.2019.{REST}")

    def test_the_releases_own_word_settles_who_it_is(self):
        nas = replace(parse_release(FILM), show_ids=("imdb:tt0000001",))
        off = f"A.Film.2020.{REST}"
        self.outcomes(nas, "exact", off, evidence={"imdb": "tt0000001"})
        self.outcomes(nas, "refuse", off, evidence={"imdb": "tt0000009"})
        self.outcomes(nas, "refuse", f"A.Film.2019.{REST}", evidence={"imdb": "tt0000009"})
        self.outcomes(nas, "exact", off, evidence={"year": "2019"})
        self.outcomes(nas, "unknown", off, evidence={"year": "2020"})
        self.outcomes(nas, "refuse", f"A.Film.{REST}", evidence={"year": "1985"})
        self.outcomes(nas, "exact", off, evidence={"runtime": "7110"}, nas_runtime=7200)
        self.outcomes(nas, "unknown", off, evidence={"runtime": "7000"}, nas_runtime=7200)
        short = parse_release("Big Saga - The Example (2019) [1080p BluRay x264 DTS 5.1].mkv")
        self.outcomes(short, "unknown", f"The.Example.2019.{REST}", evidence={"year": "2019"})      # says nothing new
        self.outcomes(short, "exact", f"The.Example.2019.{REST}", evidence={"runtime": "7201"}, nas_runtime=7200)


class Countries(Case):
    SHOW = "{} - S01E05 [1080p BluRay x264 DTS 5.1].mkv"

    def show(self, title, country=""):
        return replace(parse_release(self.SHOW.format("Example Show")), title=title, country=country)

    def test_the_same_country_matches_and_another_refuses(self):
        us = f"Example.Show.US.S01E05.{REST}"
        self.outcomes(self.show("Example Show (US)"), "exact", us, f"Example.Show.(US).S01E05.{REST}", f"Example.Show.USA.S01E05.{REST}")
        self.outcomes(self.show("Example Show", country="us"), "exact", us)
        self.outcomes(self.show("Example Show (UK)"), "refuse", us)
        self.outcomes(self.show("Example Show", country="uk"), "refuse", us)

    def test_a_country_only_one_side_states_is_unknown(self):
        self.outcomes(self.show("Example Show"), "unknown", f"Example.Show.US.S01E05.{REST}")
        self.outcomes(self.show("Example Show (US)"), "unknown", f"Example.Show.S01E05.{REST}")
        self.outcomes(self.show("Example Show"), "exact", f"Example.Show.S01E05.{REST}")

    def test_a_title_that_ends_in_us_is_no_country(self):
        for name in (f"That.Was.Us.S01E05.{REST}", f"THAT.WAS.US.S01E05.{REST}", f"that.was.us.s01e05.{REST}"):
            self.outcomes(self.show("That Was Us"), "exact", name)


class TwoNames(Case):
    """A show whose folder says "Harbour" and that Plex calls "Example": releases mostly carry both names."""
    def show(self, **kw):
        return replace(parse_release("Example - S01E01 [1080p WEB-DL x264 DDP 5.1]-GRP.mkv"), title="Example", also="Harbour",
                       year=2017, **kw)

    def test_a_release_with_both_names_is_kept_until_its_year_or_id_settles_it(self):
        name = "HARBOUR.Example.The.Harbour.Story.S01E01.1080p.WEB-DL.DDP5.1.x264-AAA"
        self.outcomes(self.show(), "unknown", name, "Example.The.Harbour.Story.S01E01.1080p.WEB-DL.DDP5.1.x264-AAA")
        self.outcomes(self.show(), "exact", name.replace("S01E01", "2017.S01E01"))
        self.outcomes(self.show(), "refuse", name.replace("S01E01", "2012.S01E01"))
        self.outcomes(self.show(show_ids=("tvdb:5",)), "exact", name, evidence={"tvdb": "5"})
        self.outcomes(self.show(show_ids=("tvdb:5",)), "refuse", name, evidence={"tvdb": "6"})

    def test_one_name_and_other_words_is_another_show(self):
        self.outcomes(self.show(), "refuse", "Example.Musings.S01E01.1080p.WEB-DL.DDP5.1.x264-AAA",
                      "Harbour.Lights.S01E01.1080p.WEB-DL.DDP5.1.x264-AAA")

    def test_the_folders_name_is_as_good_as_plexs(self):
        for name in ("Harbour.S01E01.1080p.WEB-DL.DDP5.1.x264-AAA", "Example.S01E01.1080p.WEB-DL.DDP5.1.x264-AAA"):
            self.outcomes(self.show(), "exact", name)
            self.outcomes(self.show(shared_title=None), "unknown", name)
            self.outcomes(self.show(), "refuse", name.replace("S01E01", "2012.S01E01"))

    def test_only_a_folder_with_a_name_of_its_own_says_one(self):
        for folder, title, want in (("Harbour (2017)", "Example", "Harbour"), ("Example (2017)", "Example", ""),
                                    ("Example Show (2017) [1080p]", "Example Show", ""), ("Example", "Example: The Series", ""),
                                    ("Example Show Superfan Episodes", "Example Show", ""), ("", "Example", "")):
            self.assertEqual(other_name(folder, title), want, (folder, title))


class NumberedTitle(Case):
    """A show named "Harbour 2099" that came out in 2026: the number is its name, not its year."""
    def show(self, title="Harbour 2099", year=2026, **kw):
        return replace(parse_release("Harbour 2099 - S01E05 [1080p BluRay x264 DTS 5.1]-GRP.mkv"), title=title, year=year, **kw)

    def test_a_number_that_is_not_the_shows_year_is_its_name(self):
        self.outcomes(self.show(), "exact", f"Harbour.2099.S01E05.{REST}", f"Harbour.2099.2026.S01E05.{REST}",
                      f"Harbour 2099 (2026) S01E05 {REST}")
        self.outcomes(self.show(), "refuse", f"Harbour.S01E05.{REST}", f"Harbour.2049.S01E05.{REST}",
                      f"Harbour.2099.2019.S01E05.{REST}", f"Harbour.2026.S01E05.{REST}")
        self.outcomes(self.show(shared_title=None), "unknown", f"Harbour.2099.S01E05.{REST}")

    def test_another_shows_number_is_its_year(self):
        self.outcomes(self.show("Harbour", 2017), "refuse", f"Harbour.2099.S01E05.{REST}", f"Harbour.1999.S01E05.{REST}")
        self.assertEqual(show_title("Harbour 2099", name_numbers(("Harbour",), 2017)), show_title("Harbour 2099"))

    def test_a_show_with_no_known_year_reads_as_before(self):
        self.outcomes(self.show(year=None), "exact", f"Harbour.2099.S01E05.{REST}")

    def test_a_shows_own_year_is_still_a_year(self):
        for title in ("Harbour", "Harbour 2017", "Harbour (2017)", "Harbour (2016)"):
            self.outcomes(self.show(title, 2017), "exact", f"Harbour.2017.S01E05.{REST}", f"Harbour.S01E05.{REST}")
            self.outcomes(self.show(title, 2017), "refuse", f"Harbour.2005.S01E05.{REST}")
        self.outcomes(self.show("Harbour 2099 (US)", 2026), "exact", f"Harbour.2099.US.S01E05.{REST}")

    def test_the_folders_name_may_end_in_one_too(self):
        self.outcomes(self.show("Example", also="Harbour 2099"), "exact", f"Harbour.2099.S01E05.{REST}", f"Example.S01E05.{REST}")


class NoVideo(Case):
    def test_a_program_or_an_archive_is_no_release(self):
        film, show = "A Film (2019) [1080p WEB-DL x264 DDP 5.1].mkv", "Example Show - S01E05 [1080p WEB-DL x264 DDP 5.1].mkv"
        for end in (".exe", " .exe", " 7z", ".rar", ".mkv.exe", ".zip", " [SelfExtract Bundle]", ".msi", ".lnk"):
            self.outcomes(film, "refuse", f"A.Film.2019.1080p.WEB-DL.DDP5.1.x264-GRP{end}")
            self.outcomes(show, "refuse", f"Example Show S01E05 1080p WEB-DL DDP5 1 x264-GRP{end}")
        self.outcomes(show, "exact", "Example.Show.S01E05.The.Zip.exe.File.1080p.WEB-DL.DDP5.1.x264-GRP")


class OwnRelease(unittest.TestCase):
    """Is a past download's name the release a file on the NAS came as? Such a link counts in full."""
    def own(self, want, file, *names):
        for name in names:
            self.assertEqual(own_release(name, file), want, (name, file))

    def test_a_file_that_kept_its_name(self):
        self.own("name", "Season 01/Example.Show.S01E05.The.Pier.1080p.AMZN.WEB-DL.DDP5.1.H.264-GRP.mkv",
                 "Example.Show.S01E05.The.Pier.1080p.AMZN.WEB-DL.DDP5.1.H.264-GRP",
                 "Example Show S01E05 The Pier 1080p AMZN WEB-DL DDP5 1 H 264-GRP[EZTVx.to].mkv[eztvx.to]",
                 "www.Site.org    -    example show s01e05 the pier 1080p amzn web-dl ddp5 1 h 264-grp [rartv]")
        self.own("", "Example.Show.S01E05.The.Pier.1080p.AMZN.WEB-DL.DDP5.1.H.264-GRP.mkv",
                 "Example.Show.S01E05.1080p.AMZN.WEB-DL.DDP5.1.H.264-GRP", "Example.Show.S01E05.The.Pier.1080p.AMZN.WEB-DL.DDP5.1.H.264-ABC",
                 "Example.Show.S01E06.The.Pier.1080p.AMZN.WEB-DL.DDP5.1.H.264-GRP", "Example.Show.S01E05.The.Pier.1080p.AMZN.WEB-DL.DDP5.1.H.264-GRP.exe")
        self.own("", "Example.mkv", "Example")
        self.own("", "Example Show S01E05 [1080p] [WEB-DL] [AAA].mkv", "Example Show S01E05 [1080p] [WEB-DL] [BBB]")

    def test_a_season_pack_by_its_files_names_less_the_episode(self):
        file = "Example.Show.S02E03.The.Pier.UHD.BluRay.2160p.TrueHD.Atmos.7.1.DV.HEVC.REMUX-GRP.mkv"
        self.own("name", file, "Example Show S02 UHD BluRay 2160p TrueHD Atmos 7 1 DV HEVC REMUX-GRP")
        self.own("name", "Example.Show.S02E03.1080p.WEBRip.x265-GRP.mkv", "Example.Show.S02.1080p.WEBRip.x265-GRP")
        self.own("", file, "Example Show S01 UHD BluRay 2160p TrueHD Atmos 7 1 DV HEVC REMUX-GRP", "Example Show S02 HEVC REMUX-ABC",
                 "Other Show S02 UHD BluRay 2160p TrueHD Atmos 7 1 DV HEVC REMUX-GRP", "Example Show S02", "Example Show S02 REMUX-GRP")

    def test_a_renamed_file_by_everything_both_names_say(self):
        film = "A Film (2019) [2160p WEB-DL HDR10+ DV HEVC 10bit DDP 5.1]-GRP.mkv"
        self.own("said", film, "A.Film.2019.4K.HDR.DV.2160p.WEBDL Ita Eng x265-GRP", "A.Film.2019.2160p.WEB-DL.DDP5.1.H.265-GRP")
        self.own("", film, "A.Film.2019.2160p.WEB-DL.DDP5.1.H.265-ABC", "A.Film.2019.2160p.WEB-DL.DDP5.1.H.265", "A.Film.2019.1080p.WEB-DL.x265-GRP",
                 "A.Film.2019.WEB-DL.DDP5.1.H.265-GRP", "A.Film.2018.2160p.WEB-DL.DDP5.1.H.265-GRP", "A.Film.2019.2160p.BluRay.x265-GRP",
                 "A.Film.2019.Extended.2160p.WEB-DL.DDP5.1.H.265-GRP", "A.Film.2019.2160p.WEB-DL.TrueHD.7.1.H.265-GRP")
        self.own("", film, "A.Film.2019.2160p.WEB-DL.DDP5.1.H.265-GRP.exe", "A.Film.2019.2160p.WEB-DL.DDP5.1.H.265.7z-GRP")
        self.own("said", "A Film (2019) [1080p BluRay x264 DTS 5.1]-GRP.mkv", "A.Film.2019.1080p.BluRay.x264.DTS.5.1-GRP")   # the same letters
        self.own("", film.replace("]-GRP", "]"), "A.Film.2019.2160p.WEB-DL.DDP5.1.H.265-GRP")
        self.own("said", "A Film (2019) [1080p WEBRip x264 AC3 2.0]-GRP.mkv", "A.Film.2019.V2.1080p.HDTS.English.Mic.Audio.x264-GRP")
        fixed = "A Film (2019) [1080p WEB-DL x264 DDP 5.1 REPACK]-GRP.mkv"
        self.own("said", fixed, "A.Film.2019.REPACK2.1080p.AMZN.WEB-DL.DDP5.1.H.264-GRP")
        self.own("", fixed, "A.Film.2019.1080p.AMZN.WEB-DL.DDP5.1.H.264-GRP")
        self.own("", fixed.replace(" REPACK", ""), "A.Film.2019.REPACK.1080p.AMZN.WEB-DL.DDP5.1.H.264-GRP")

    def test_a_master_by_its_name_with_visionarys_changes_taken_back(self):
        # the resolution, the codec and the added words, nothing else (the hub, 12-23)
        file = "Example.Show.S01E05.2160p.WEB.x265-GRP[EZTVx.to] HDR10 DV upscaled.mkv"
        self.own("name", file, "Example.Show.S01E05.1080p.WEB.h264-GRP[EZTVx.to].mkv", "Example Show S01E05 720p WEB H 264-GRP",
                 "Example.Show.S01E05.2160p.WEB.x265-GRP")
        self.own("", file, "Example.Show.S01E05.1080p.WEB.h264-ABC", "Example.Show.S01E05.1080p.WEBRip.h264-GRP", "Example.Show.S01E05.WEB.h264-GRP",
                 "Example.Show.S01E05.REPACK.1080p.WEB.h264-GRP", "Example.Show.S01E06.1080p.WEB.h264-GRP")
        sdr = "Example.Show.S02E03.The.Pier.1080p.AMZN.WEB-DL.DDP5.1.x265-GRP SDR upscaled.mkv"
        self.own("name", sdr, "Example.Show.S02E03.The.Pier.720p.AMZN.WEB-DL.DDP5.1.H.264-GRP", "Example.Show.S02.720p.AMZN.WEB-DL.DDP5.1.H.264-GRP")
        self.own("", sdr, "Example.Show.S02E03.The.Pier.2160p.AMZN.WEB-DL.DDP5.1.H.265-GRP", "Example.Show.S02.2160p.AMZN.WEB-DL.DDP5.1.H.265-GRP",
                 "Example.Show.S02.720p.WEB-DL.DDP5.1.H.264-GRP", "Example.Show.S03.720p.AMZN.WEB-DL.DDP5.1.H.264-GRP")
        self.own("", "A Film (2019) [2160p WEB-DL x265 DDP 5.1]-GRP HDR10 DV upscaled.mkv", "A.Film.2019.2160p.WEB-DL.DDP5.1.x265-GRP")


class OurFile(Case):
    """A torrent that holds a file of exactly our file's size holds our file (the hub, 12-23)."""
    TS = "A.Film.2019.1080p.HDTS.x264.AC3-GRP"

    def got(self, nas, name, size, *sizes, **kw):
        files = [[f"{name}/{n}.mkv", s] for n, s in enumerate(sizes)]
        return match_detail(parse_release(nas), parse_release(name), cand_name=name, nas_size=size, cand_files=files, **kw)

    def test_nothing_its_name_says_or_leaves_out_matters_then(self):
        for name in (self.TS, "A.Film.2019.x264-ABC", "A.Film.2019.720p.HDTV.x264-ABC"):
            self.assertEqual(self.got(FILM, name, 2 * GB, 10 ** 6, 2 * GB), ("exact", {}), name)
            self.assertNotEqual(self.got(FILM, name, 2 * GB, 2 * GB + 1), ("exact", {}), name)
        self.assertIsNone(self.got(FILM, self.TS, 2 * GB, 2 * GB + 1)[0])

    def test_a_small_file_says_nothing(self):
        self.assertEqual(self.got(FILM, self.TS, SAME_FILE_MIN, SAME_FILE_MIN)[0], "exact")
        self.assertIsNone(self.got(FILM, self.TS, SAME_FILE_MIN - 1, SAME_FILE_MIN - 1)[0])
        self.assertIsNone(self.got(FILM, self.TS, None, 2 * GB)[0])

    def test_a_record_without_a_size_has_its_files(self):
        web = ("A Film (2019) [1080p WEB-DL x264 DDP 5.1]-GRP.mkv", "A.Film.2019.1080p.WEB.DDP5.1.x265-SML")
        self.assertEqual(self.got(*web, 6 * GB, 2 * GB)[1].get("refused"), "size")
        self.assertEqual(self.got(*web, 6 * GB, 4 * GB)[0], "exact")


class PlainWeb(Case):
    """A release that says only WEB (the hub, 12-23): untouched or re-encoded, its name is no proof of either."""
    DL = "A Film (2019) [2160p WEB-DL HEVC DDP 5.1]-GRP.mkv"
    SAID = "A Film (2019) [1080p WEB x264 DDP 5.1]-GRP.mkv"
    UHD, HD = "A.Film.2019.2160p.WEB.DDP5.1.H.265-ABC", "A.Film.2019.1080p.WEB.DDP5.1.H.264-ABC"

    def source(self, nas, name, minutes=None, **kw):
        nas = replace(parse_release(nas), lengths=(("", 60 * minutes),) if minutes else ())
        kind, states = match_detail(nas, parse_release(name), cand_name=name, **kw)
        return (kind, states["source"]) if kind else states["refused"]

    def test_it_is_unknown_where_a_web_dl_is_needed(self):
        self.assertEqual(self.source(self.DL, self.UHD), ("exact", "unknown"))
        self.assertEqual(self.source(self.SAID, self.HD), ("exact", "unknown"))
        self.outcomes(self.DL, "unknown", self.UHD)
        self.assertEqual(self.source(self.DL.replace("]-GRP", "]-GRP HDR10 DV upscaled"), self.HD, stand_in=True), ("stand-in", "unknown"))

    def test_the_same_group_and_resolution_saying_it_too_is_the_same_source(self):
        self.assertEqual(self.source(self.SAID, self.HD.replace("ABC", "grp")), ("exact", "stated"))
        self.assertEqual(self.source(self.SAID, self.UHD.replace("ABC", "GRP")), ("better", "unknown"))
        self.assertEqual(self.source(self.SAID.replace("-GRP", ""), self.HD.replace("-ABC", "")), ("exact", "unknown"))
        self.assertEqual(self.source(self.SAID, self.HD.replace("WEB", "WEB-DL")), ("better", "stated"))

    def test_its_size_per_minute_makes_it_a_web_dl(self):
        # 100 minutes: 13.5 GB is 18 Mbit/s, 3.75 GB is 5
        for nas, name, step in ((self.DL, self.UHD, 13_500_000_000), (self.SAID, self.HD, 3_750_000_000)):
            self.assertEqual(self.source(nas, name, 100, cand_size=step), ("exact", "inferred"))
            self.assertEqual(self.source(nas, name, 100, cand_size=step - 10 ** 7), ("exact", "unknown"))
            self.assertEqual(self.source(nas, name, cand_size=step), ("exact", "unknown"), "no length to go by")
            self.assertEqual(self.source(nas, name, 100, cand_size=step, evidence={"runtime": "12000"}), ("exact", "unknown"), "its own length first")
        self.assertEqual(self.source(self.DL, "A.Film.2019.WEB.DDP5.1.H.265-ABC", 100, cand_size=9 ** 11), ("exact", "unknown"), "no resolution, no step")

    def test_a_season_goes_by_its_episodes_files(self):
        nas = replace(parse_release("Example.Show.S01E01.1080p.WEB-DL.DDP5.1.H.264-GRP"), lengths=(("S01E01", 2400), ("S01E02", 2400)))
        name = "Example.Show.S01.1080p.WEB.DDP5.1.H.264-ABC"

        def got(*sizes, **kw):
            files = [[f"{name}/Example.Show.S01E0{n}.1080p.WEB.DDP5.1.H.264-ABC.mkv", s] for n, s in enumerate(sizes, 1)]
            return match_detail(nas, parse_release(name), cand_name=name, cand_size=9 * GB, cand_files=files or None, **kw)[1]["source"]
        self.assertEqual(got(1_500_000_000, 1_500_000_000, 10 ** 8), "inferred", "one more than we have says nothing")
        self.assertEqual(got(1_500_000_000, 1_000_000_000), "unknown")
        self.assertEqual(got(), "unknown", "the pack's size says nothing while its episodes are unknown")

    def test_what_stays_out(self):
        self.assertEqual(self.source(self.DL, self.UHD.replace("WEB", "WEBRip")), "source")
        self.assertEqual(self.source(self.SAID, self.HD.replace("WEB", "WEBRip")), "source")
        self.assertEqual(self.source(FILM, "A.Film.2019.1080p.WEB.DTS.5.1.H.264-GRP", 100, cand_size=50 * GB), "source")
        self.assertEqual(self.source(self.DL, "A.Film.2019.2160p.WEB.DDP5.1.x265-SML", 100, nas_size=20 * GB, cand_size=9 * GB), "size")
        self.assertEqual(self.source(self.SAID.replace("WEB", "WEBRip"), self.HD), ("exact", "stated"), "a WEBRip needs no more")

    def test_a_stated_web_dl_comes_first(self):
        def c(n, name, seeders):
            return Candidate(name, f"{n:040d}", None, seeders, 0, 20 * GB, None, "site")
        best = rank(parse_release(self.DL), None, [c(1, self.UHD, 900), c(2, self.UHD.replace("WEB", "WEB-DL"), 9)])
        self.assertEqual([x.infohash[-1] for x in best], ["2", "1"])


class Quality(Case):
    PLUS = "A Film (2019) [2160p WEB-DL HDR10+ DV HEVC 10bit DDP 5.1 Atmos].mkv"

    def test_an_hdr10_plus_copy_is_refused_only_on_evidence(self):
        web = "A.Film.2019.2160p.WEB-DL.DDP5.1.Atmos.DV.{}.H.265-GRP"
        self.outcomes(self.PLUS, "unknown", web.format("HDR"), web.format("HDR10"))
        self.outcomes(self.PLUS, "exact", web.format("HDR10+"), web.format("HDR10Plus"))
        self.outcomes(self.PLUS, "refuse", web.format("SDR"))
        silent = "A.Film.2019.2160p.WEB-DL.DDP5.1.Atmos.DV.H.265-GRP"
        self.outcomes(self.PLUS, "refuse", silent, evidence={"hdr": "HDR10"})
        self.outcomes("A Film (2019) [2160p UHD BluRay REMUX HDR10+ DV HEVC 10bit TrueHD 7.1 Atmos].mkv", "unknown",
                      "A.Film.2019.2160p.UHD.BluRay.REMUX.DV.TrueHD.7.1.Atmos.HEVC-GRP")

    def test_hdr_in_a_name_is_hdr10(self):
        nas = "A Film (2019) [2160p WEB-DL HDR10 HEVC 10bit DDP 5.1].mkv"
        web = "A.Film.2019.2160p.WEB-DL.DDP5.1.{}H.265-GRP"
        self.outcomes(nas, "exact", web.format("HDR."), web.format("HDR10."))
        self.outcomes(nas, "better", web.format("HDR10+."))
        self.outcomes(nas, "unknown", web.format(""))
        self.outcomes(nas, "refuse", web.format("SDR."))

    def test_the_best_of_two_audio_tracks_counts(self):
        pcm = "A Film (2019) [1080p BluRay x264 PCM 5.1].mkv"
        self.outcomes(pcm, "exact", "A.Film.2019.1080p.BluRay.PCM5.1+DDP5.1.x264-GRP", "A.Film.2019.1080p.BluRay.DDP5.1+PCM5.1.x264-GRP")
        self.outcomes(pcm, "refuse", "A.Film.2019.1080p.BluRay.DDP5.1.x264-GRP")
        hd = "A Film (2019) [1080p BluRay x264 TrueHD 7.1 Atmos].mkv"
        self.outcomes(hd, "exact", "A.Film.2019.1080p.BluRay.DDP5.1.TrueHD.7.1.Atmos.x264-GRP",
                      "A.Film.2019.1080p.BluRay.AC3.5.1.TrueHD.Atmos.7.1.x264-GRP")
        self.outcomes(hd, "refuse", "A.Film.2019.1080p.BluRay.DDP7.1.TrueHD.5.1.Atmos.x264-GRP")     # the 7.1 is the lossy one

    def test_dts_spellings(self):
        ma = "A Film (2019) [1080p BluRay x264 DTS-HD MA 5.1].mkv"
        for w in ("DTS-HDMA5.1", "DTS-HD.MA.5.1", "DTSHD.MA.5.1", "DTS-HD.MA5.1"):
            self.outcomes(ma, "exact", f"A.Film.2019.1080p.BluRay.{w}.x264-GRP")
        self.outcomes(ma, "refuse", "A.Film.2019.1080p.BluRay.DTS-HD.HRA.5.1.x264-GRP")
        self.assertEqual(parse_release("A.Film.2019.1080p.BluRay.DTS.x264-GRP").audio, "DTS", "x264 is no DTS:X")
        self.assertEqual(parse_release("A.Film.2019.1080p.BluRay.DTS-X.7.1.x264-GRP").audio, "DTS-X")

    def test_a_dub_or_foreign_subtitles_alone_leave_the_language_unknown(self):
        self.outcomes(FILM, "unknown", f"A.Film.2019.DUBBED.{REST}", f"A.Film.2019.VOSTFR.{REST}")
        self.outcomes(FILM, "exact", f"A.Film.2019.VOSTFR.{REST}", evidence={"language": "en"})
        self.outcomes(replace(parse_release(FILM), languages=("en",)), "exact", f"A.Film.2019.ENGLISH.DUBBED.{REST}")

    def test_a_downloaded_60fps_film_matches_its_own_class(self):
        mine = "A Film (2019) {edition-60 FPS} [2160p UHD BluRay HEVC 10bit TrueHD 7.1 Atmos AI-Enhanced RIFE]-GRP.mkv"
        uhd = "A.Film.2019.2160p.UHD.BluRay.{}TrueHD.7.1.Atmos.x265-GRP"
        for nas in (mine, replace(parse_release(mine), fps="59.940")):
            self.outcomes(nas, "exact", uhd.format("60fps.AI-Enhanced.RIFE."), uhd.format("60fps."))
            self.outcomes(nas, "refuse", uhd.format("23.976fps."), uhd.format("24fps."))
            self.outcomes(nas, "unknown", uhd.format(""))


class HubRulings(unittest.TestCase):
    """The hub's answers of 12-22, 20:22Z."""

    def kind(self, mine, theirs):
        return match_detail(parse_release(mine), parse_release(theirs), cand_name=theirs)[0]

    def test_every_proper_release_is_better_than_a_telesync_copy(self):
        for mine in ("Example Film (2017) [1080p TELESYNC HEVC AAC 2.0]-GRP.mkv", "Example Film (2017) [1080p HDTS x264 AAC 2.0]-GRP.mkv",
                     "Example Film (2017) [1080p HDCAM x264 AAC 2.0]-GRP.mkv", "Example Film (2017) [1080p WEB-DL x264 LiNE AAC 2.0]-GRP.mkv"):
            for theirs in ("Example.Film.2017.1080p.WEB-DL.DDP5.1.x264-AAA", "Example.Film.2017.1080p.WEB-DL.AAC2.0.x264-AAA",
                           "Example.Film.2017.1080p.WEBRip.AAC2.0.x265-AAA", "Example.Film.2017.1080p.BluRay.DTS.5.1.x264-AAA"):
                self.assertEqual(self.kind(mine, theirs), "better", (mine, theirs))
            self.assertIsNone(self.kind(mine, "Example.Film.2017.1080p.TELESYNC.HEVC.AAC2.0-GRP"), mine)
            self.assertIsNone(self.kind(mine, "Example.Film.2017.Extended.1080p.WEB-DL.DDP5.1.x264-AAA"), "another cut")

    def test_an_extended_remaster_is_still_an_extended_cut(self):
        plain, extended = "Example Film (2017) [1080p BluRay x264 DTS 5.1]-GRP.mkv", "Example.Film.2017.Extended.Remastered.1080p.BluRay.DTS.5.1.x264-AAA"
        self.assertIsNone(self.kind(plain, extended))
        self.assertEqual(self.kind("Example Film (2017) {edition-Extended} [1080p BluRay x264 DTS 5.1]-GRP.mkv", extended), "exact")

    def test_a_shortened_title_needs_a_year_on_both_sides(self):
        short = "The.Example.1080p.WEB-DL.DDP5.1.x264-AAA"
        self.assertIsNone(self.kind("Big Saga - The Example (2017) [1080p WEB-DL x264 DDP 5.1]-GRP.mkv", short))
        self.assertIsNone(self.kind("Big Saga - The Example [1080p WEB-DL x264 DDP 5.1]-GRP.mkv", short))
        self.assertIsNone(self.kind("Big Saga - The Example [1080p WEB-DL x264 DDP 5.1]-GRP.mkv", short.replace("Example.", "Example.2017.")))
        self.assertIsNone(self.kind("Big Saga - The Example - S01E01 [1080p WEB-DL x264 DDP 5.1]-GRP.mkv",
                                    "The.Example.S01.1080p.WEB-DL.DDP5.1.x264-AAA"), "nor a show's")


if __name__ == "__main__":
    unittest.main()
