"""parse_release: one parser for canonical bracket names and scene names (made-up titles only)."""
import unittest

from automatic.nfo.release import (parse_release as P, parse_release, is_visionary_master, leave_alone,
                                   SPECIALS_ORDER, Release as R, format_movie_name, SOURCE_RANK)


class Release(unittest.TestCase):
    def test_canonical_bracket_name(self):
        r = P("Harbor Lights (2019) {edition-IMAX} [2160p UHD BluRay REMUX HDR10 DV HEVC 10bit TrueHD 7.1 Atmos Remastered]-GROUP.mkv")
        self.assertEqual((r.title, r.year, r.edition, r.resolution, r.source, r.hdr, r.dv, r.codec, r.bitdepth,
                          r.audio, r.channels, r.atmos, r.specials, r.group),
                         ("Harbor Lights", 2019, "IMAX", "2160p", "UHD BluRay REMUX", "HDR10", True, "HEVC", 10,
                          "TrueHD", "7.1", True, ("Remastered",), "GROUP"))

    def test_scene_name_reads_tokens_only_after_the_year(self):
        r = P("An.Extended.Evening.2011.1080p.BluRay.x264.DTS-GRP.mkv")
        self.assertEqual((r.title, r.year, r.source, r.specials, r.group),
                         ("An Extended Evening", 2011, "BluRay", (), "GRP"))

    def test_hyphenated_title_word_is_not_a_group(self):
        self.assertIsNone(P("Sky-Hook (1999) [1080p BluRay x264 AC3 5.1].mkv").group)

    def test_last_year_in_parentheses_is_the_year(self):
        r = P("Night Train (1984) (2020) [1080p WEB-DL x264 AAC 2.0].mkv")
        self.assertEqual((r.title, r.year), ("Night Train (1984)", 2020))

    def test_bare_web_and_remux_are_kept(self):          # question 2
        self.assertEqual(P("Quiet Bay (2015) [1080p WEB x264 AAC 2.0].mkv").source, "WEB")
        self.assertEqual(P("Quiet Bay (2015) [1080p REMUX AVC DTS-HD MA 5.1].mkv").source, "REMUX")

    def test_tv_keys_and_packs(self):
        self.assertEqual(P("Example.Show.S01E02-E03.1080p.WEB-DL.DDP5.1-GRP.mkv").episodes, (2, 3))
        self.assertEqual(P("Example Show S01E100 720p HDTV.mkv").episodes, (100,))
        self.assertEqual(P("Example.Show.2024.01.05.720p.WEB.mkv").air_date, "2024-01-05")
        self.assertEqual(P("Example.Show.S02.1080p.BluRay.x264-GRP").pack, "season-pack")
        self.assertEqual(P("Example.Show.S01-S05.1080p.WEB-DL-GRP").pack, "multi-season")
        self.assertEqual(P("Example Show Complete Series 1080p BluRay").pack, "complete-series")

    def test_tv_title_season_and_tokens_come_from_around_the_key(self):
        r = P("Example.Show.S01E02-E03.1080p.WEB-DL.DDP5.1-GRP.mkv")
        self.assertEqual((r.title, r.season, r.resolution, r.source, r.audio, r.channels, r.group, r.pack),
                         ("Example Show", 1, "1080p", "WEB-DL", "DDP", "5.1", "GRP", None))

    def test_a_key_may_have_a_gap_in_it(self):
        for name, episodes in (("Example Show - S01 E01 - The Title (1080p - AMZN Web-DL).mp4", (1,)),
                               ("Example Show - S01.E01 - The Title 2160p UHD BDRip x265.mkv", (1,)),
                               ("Example Show S01_E01.mkv", (1,)),
                               ("Example Show S01 E19-E20 720p WEB.mkv", (19, 20))):
            with self.subTest(name):
                r = P(name)
                self.assertEqual((r.title, r.season, r.episodes, r.pack), ("Example Show", 1, episodes, P(name.replace("S01 E", "S01E")).pack))

    def test_a_season_with_a_word_behind_it_is_no_episode(self):
        for name in ("Example.Show.S01.Extras.1080p.WEB-DL-GRP", "Example Show S01 1080p WEB-DL-GRP", "Example.Show.S01.E-AC-3.1080p.WEB-GRP",
                     "Example Show S01  E01 1080p-GRP"):
            with self.subTest(name):
                r = P(name)
                self.assertEqual((r.season, r.episodes, r.pack), (1, P("Example.Show.S01.1080p.WEB-DL-GRP").episodes, "season-pack"))

    def test_an_nxnn_key_is_a_season_and_episode(self):
        # Torrents (12-22): a gate season named "1x03" parsed as title text, so no link could match it.
        r = P("Example.Show.1x03.The.Title.ITA.ENG.1080p.AMZN.WEB-DLMux.H.264-GRP.mkv")
        self.assertEqual((r.title, r.season, r.episodes, r.resolution, r.group), ("Example Show", 1, (3,), "1080p", "GRP"))
        self.assertEqual(set(r.languages), {"en", "it"})
        r = P("Example Show 12x104 720p HDTV.mkv")
        self.assertEqual((r.season, r.episodes), (12, (104,)))
        self.assertEqual(P("Example.Show.2x01x02.720p.WEB.mkv").episodes, (1, 2))
        self.assertEqual(P("Example.Show.2x01-02.720p.WEB.mkv").episodes, (1, 2))
        self.assertEqual(P("Example.Show.S02E05.1x03.720p.WEB.mkv").episodes, (5,), "an SxxEyy key wins")

    def test_a_name_that_says_sdr_is_known_sdr(self):
        # Torrents (12-22): "SDR" in a name read as unknown, so it matched an HDR copy as exact.
        self.assertEqual(P("Example Show S01E05 2160p SDR DDP 5 1 Atmos x265 MKV-GRP").hdr, "none")
        self.assertEqual(P("Quiet Bay (2015) [2160p WEB-DL SDR HEVC DDP 5.1]-GRP.mkv").hdr, "none")
        self.assertEqual(P("Quiet.Bay.2015.2160p.WEB-DL.SDR.HEVC-GRP.mkv").hdr, "none")
        self.assertEqual(P("Quiet.Bay.2015.2160p.WEB-DL.HDR10.SDR.HEVC-GRP.mkv").hdr, "HDR10", "an HDR word wins")
        self.assertEqual(P("Quiet Bay (2015) [2160p WEB-DL SDR HDR10 HEVC]-GRP.mkv").hdr, "HDR10", "in brackets too")
        self.assertEqual(P("Quiet.Bay.2015.1080p.WEB-DL.x264-GRP.mkv").hdr, "", "a silent name is still unknown")
        self.assertEqual(P("Quiet.Bay.2015.1080p.WEB-DL.x264-SDRGRP.mkv").hdr, "", "only the word itself")

    def test_nxnn_lookalikes_are_not_keys(self):
        for name in ("Quiet Bay (2015) [1080p WEB-DL DD5.1x264]-GRP.mkv", "Quiet.Bay.2015.1920x1080.WEB.x264-GRP.mkv",
                     "Quiet.Bay.2015.720x480.DVDRip.x264-GRP.mkv", "Quiet.Bay.2015.1080p.DD5.1x264-GRP.mkv"):
            r = P(name)
            self.assertEqual((r.season, r.episodes), (None, ()), name)

    def test_defaults(self):
        r = P("Quiet Bay (2015) [1080p WEB-DL x264 AAC 2.0].mkv")
        self.assertEqual((r.hdr, r.dv, r.edition, r.specials, r.episodes, r.season, r.air_date, r.pack, r.atmos),
                         ("", None, "", (), (), None, None, None, None), "a name can't say a token is absent")

    def test_visionary_masters_stacks_and_extras(self):
        self.assertTrue(is_visionary_master("Quiet Bay (2015) [2160p ...] HDR10 DV upscaled.mkv"))
        self.assertTrue(is_visionary_master("Quiet Bay (2015) SDR Upscaled.mkv"))
        self.assertFalse(is_visionary_master("Quiet Bay (2015) [1080p BluRay x264].mkv"))
        self.assertTrue(leave_alone("Quiet Bay (2015) - cd1.avi", "Quiet Bay"))
        self.assertTrue(leave_alone("Trailer.mkv", "Quiet Bay"))
        self.assertFalse(leave_alone("Quiet Bay (2015) [1080p BluRay x264].mkv", "Quiet Bay"))

    def test_a_channel_count_written_with_a_space_is_read_after_its_audio(self):
        for name, audio, ch in (("Example Show S01 2160p DSNP WEB-DL DDP5 1 DV HEVC-GRP", "DDP", "5.1"),
                                ("Example Show S01 1080p WEB-DL AAC2 0 H 264-GRP", "AAC", "2.0"),
                                ("Quiet Bay 2015 1080p BluRay DTS-HD MA 7 1-GRP", "DTS-HD MA", "7.1"),
                                ("Quiet Bay 2015 1080p BluRay DD5 1 x264-GRP", "AC3", "5.1"),
                                ("Quiet Bay 2015 1080p WEB-DL TrueHD 7 1 Atmos x265-GRP", "TrueHD", "7.1")):
            r = parse_release(name)
            self.assertEqual((r.audio, r.channels), (audio, ch), name)
        for name in ("Example Show S05 1080p WEB-DL x264-GRP", "Example Show S01E05 1 080p WEB x264-GRP",
                     "Quiet Bay 2015 Part 2 0 1080p WEB-DL x264-GRP", "Quiet Bay 2015 1080p BluRay x264 Redd 2 0-GRP"):
            self.assertIsNone(parse_release(name).channels, f"no audio word before the digits: {name}")

    def test_scene_audio_glued_to_its_channels_is_read(self):
        for name, audio, ch in (("Quiet.Bay.2015.1080p.WEB-DL.x264.AAC2.0-X", "AAC", "2.0"),
                                ("Quiet.Bay.2015.1080p.BluRay.x264.DTS5.1-X", "DTS", "5.1"),
                                ("Quiet.Bay.2015.1080p.WEB-DL.DD5.1.H.264-X", "AC3", "5.1"),
                                ("Quiet Bay 2015 UHD BluRay 2160p HEVC LPCM 2.0 x265-X", "PCM", "2.0"),
                                ("Quiet.Bay.2015.1080p.WEB-DL.DDP5.1.H.264-X", "DDP", "5.1")):
            r = P(name)
            self.assertEqual((r.audio, r.channels), (audio, ch), name)

    def test_specials_order_is_the_old_renamers(self):
        self.assertEqual(SPECIALS_ORDER, ("AI-Enhanced", "60fps", "RIFE", "OpenMatte", "Remastered", "REPACK",
                                          "PROPER", "IMAX", "Extended", "Final Cut", "Directors Cut",
                                          "Collectors Cut", "Theatrical", "Unrated"))


EDGE_TITLES = ["Fox & Hound Redux", "Caf\u00e9 M\u00fcller", "Station 2049", "Night Train (1984)",
               "Extended Stay", "IMAX Pioneers", "Harbor Lights - The Long Cut"]

# (resolution, source, hdr, dv, codec, bitdepth, audio, channels, atmos, specials, group, edition)
TOKEN_GRID = [
    ("2160p", "UHD BluRay REMUX", "HDR10", True, "HEVC", 10, "TrueHD", "7.1", True, (), "GRP", ""),
    ("2160p", "BluRay REMUX", "HDR10+", None, "HEVC", 10, "DTS-HD MA", "5.1", None, (), "GRP", ""),
    ("1080p", "REMUX", "", None, "x264", None, "DTS-HD MA", "5.1", None, (), None, ""),
    ("2160p", "UHD BluRay", "HDR", True, "HEVC", 10, "DDP", "5.1", True, ("Remastered",), "Grp2", "IMAX"),
    ("1080p", "BluRay", "", None, "x264", None, "DTS", "5.1", None, ("Directors Cut",), "GRP", ""),
    ("2160p", "WEB-DL", "HDR10", True, "HEVC", 10, "DDP", "5.1", True, ("REPACK",), "GRP", ""),
    ("1080p", "WEBRip", "", None, "x265", None, "AAC", "2.0", None, (), "GRP", ""),
    ("1080p", "WEB", "", None, "x264", None, "AAC", "2.0", None, (), None, ""),
    ("720p", "HDTV", "", None, "x264", None, "AC3", "5.1", None, (), "GRP", ""),
    ("480p", "DVD", "", None, "MPEG2", None, "AC3", "2.0", None, (), None, ""),
    ("576p", "DVDRip", "", None, "MPEG4", None, "MP3", "2.0", None, (), "GRP", ""),
    ("2160p", "UHD BluRay", "", None, "HEVC", 10, "TrueHD", "7.1", True,
     ("AI-Enhanced", "60fps", "RIFE"), "GRP", "60 FPS"),
    ("2160p", "WEB-DL", "", None, "HEVC", 10, "FLAC", "7.1", None, ("OpenMatte",), "GRP", "OpenMatte"),
    ("1080p", "BluRay", "", None, "x264", None, "DTS-HD MA", None, None,
     ("PROPER", "Final Cut", "Collectors Cut"), "GRP", "Long Night Cut"),
    ("2160p", "UHD BluRay REMUX", "HDR10", True, "HEVC", 10, None, "7.1", None, (), None, ""),
    (None, None, "", None, None, None, None, None, None, (), None, ""),
    (None, None, "", None, None, None, None, None, None, (), "GRP", "Extended"),
    ("1080p", "WEB-DL", "", None, "AV1", None, "Opus", "5.1", None, ("Theatrical", "Unrated"), "GRP", ""),
    ("2160p", "WEB-DL", "HDR10+", True, None, None, None, None, None, (), None, ""),
    ("1080p", "BluRay", "", None, "VC1", None, "PCM", "1.0", None, ("Extended", "IMAX"), "GRP", ""),
]


def releases():
    """A grid of formattable movie releases: every edge title x a spread of token sets."""
    for t in EDGE_TITLES:
        for res, src, hdr, dv, codec, bd, audio, ch, atmos, spec, grp, ed in TOKEN_GRID:
            yield R(t, 2001, ed, res, src, hdr, dv, codec, bd, audio, ch, atmos, spec, grp,
                    None, (), None, None)


class Languages(unittest.TestCase):
    """The hub's P1 (12-22): a name's audio-language words, read from the tags only."""
    def test_language_words_in_the_tags_are_read(self):
        self.assertEqual(P("Quiet.Bay.2015.FRENCH.1080p.BluRay.x264-GRP").languages, ("fr",))
        self.assertEqual(P("Quiet.Bay.2015.MULTi.1080p.BluRay.x264-GRP").languages, ("multi",))
        self.assertEqual(P("Quiet.Bay.2015.iTALiAN.ENG.1080p.BluRay.x264-GRP").languages, ("en", "it"))
        self.assertEqual(P("Quiet.Bay.2015.1080p.BluRay.x264-GRP").languages, ())
        self.assertEqual(P("Quiet Bay (2015) [1080p BluRay x264 DTS 5.1]-GRP.mkv").languages, ())

    def test_a_title_word_or_a_group_is_no_language(self):
        self.assertEqual(P("Example.Show.S06E15.The.French.Parcel.1080p.WEB-DL.x264-ITA").languages, (),
                         "a Title-case word is the episode's title; the group is a name")
        self.assertEqual(P("The.French.Lantern.1971.1080p.BluRay.x264-GRP").languages, ())


class RoundTrip(unittest.TestCase):
    def test_roundtrip_property_edge_names(self):
        for r in releases():
            name = format_movie_name(r, ".mkv")
            self.assertEqual(parse_release(name), r, name)

    def test_token_order_is_todays(self):
        r = parse_release("Quiet Bay (2015) [2160p WEB-DL HDR10+ DV HEVC 10bit DDP 5.1 Atmos REPACK]-GRP.mkv")
        self.assertEqual(format_movie_name(r, ".mkv"),
                         "Quiet Bay (2015) [2160p WEB-DL HDR10+ DV HEVC 10bit DDP 5.1 Atmos REPACK]-GRP.mkv")

    def test_no_tokens_and_no_group_write_neither(self):
        r = parse_release("Quiet Bay (2015).mkv")
        self.assertEqual(format_movie_name(r, ".mkv"), "Quiet Bay (2015).mkv")

    def test_a_bracket_with_two_hdr_words_keeps_the_most_specific(self):
        self.assertEqual(P("Quiet Bay (2015) [2160p BluRay HDR HDR10 DV HEVC]-GRP.mkv").hdr, "HDR10")
        self.assertEqual(P("Quiet Bay (2015) [2160p WEB-DL HDR10 HDR10+ DV HEVC]-GRP.mkv").hdr, "HDR10+")
        r = P("Quiet Bay (2015) [2160p BluRay HDR HDR10 DV HEVC]-GRP.mkv")
        self.assertEqual(format_movie_name(r, ".mkv"), "Quiet Bay (2015) [2160p BluRay HDR10 DV HEVC]-GRP.mkv",
                         "one HDR word, the most specific, then DV: the old renamer's order")

    def test_eac3_spellings_and_ddpa(self):
        for spelling, atmos in (("E-AC-3.5.1", None), ("EAC3.5.1", None), ("DDPA5.1", True), ("DD+A.5.1", True)):
            r = parse_release(f"Quiet.Bay.2015.1080p.WEB-DL.{spelling}.H.264-GRP")
            self.assertEqual((r.audio, r.channels, r.atmos), ("DDP", "5.1", atmos), spelling)

    def test_source_rank_is_best_first(self):
        order = ["UHD BluRay REMUX", "BluRay REMUX", "UHD BluRay", "BluRay", "WEB-DL", "WEBRip", "HDTV", "DVD",
                 "DVDRip"]
        self.assertEqual(sorted(order, key=SOURCE_RANK.get, reverse=True), order)
        self.assertEqual(SOURCE_RANK["REMUX"], SOURCE_RANK["BluRay REMUX"])
        self.assertEqual(SOURCE_RANK["WEB"], SOURCE_RANK["WEBRip"])


if __name__ == "__main__":
    unittest.main()
