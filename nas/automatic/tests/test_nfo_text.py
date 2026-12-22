"""W4 Task 21: what a release's own .nfo or mediainfo text says about the floor attributes."""
import unittest

from automatic.nfo.nfotext import matched_attrs, mediainfo_dumps, read_text, text_file

MEDIAINFO = """General
Complete name                            : Example.Show.S01E01.2160p.UHD.BluRay.REMUX.mkv
Format                                   : Matroska

Video
ID                                       : 1
Format                                   : HEVC
HDR format                               : Dolby Vision, Version 1.0, dvhe.07.06, BL+EL+RPU / SMPTE ST 2086, HDR10 compatible
Width                                    : 3 840 pixels
Height                                   : 1 608 pixels
Frame rate                               : 23.976 (24000/1001) FPS

Audio #1
ID                                       : 2
Format                                   : MLP FBA 16-ch
Commercial name                          : Dolby TrueHD with Dolby Atmos
Channel(s)                               : 8 channels
Language                                 : English

Audio #2
Format                                   : AC-3
Commercial name                          : Dolby Digital
Channel(s)                               : 2 channels
Title                                    : Commentary
"""

SUMMARY = """
          ___  ____ ____ _  _ ___
  RELEASE.....: Example.Show.S02.2160p.WEB-DL-GRP
  VIDEO.......: HEVC 3840x2160 HDR10
  AUDIO.......: English DD+ 5.1 Atmos
  SUBS........: English
"""


class ReadTextTest(unittest.TestCase):
    def test_a_mediainfo_dump_gives_video_and_the_first_audio_track(self):
        self.assertEqual(read_text(MEDIAINFO), {"resolution": "2160p", "hdr": "HDR10", "dv": "true", "dv_profile": "7",
                                                "fps": "23.976", "audio": "TrueHD", "channels": "7.1", "atmos": "true",
                                                "language": "en"})

    def test_a_groups_summary_lines_are_read(self):
        self.assertEqual(read_text(SUMMARY), {"resolution": "2160p", "hdr": "HDR10", "audio": "DDP", "channels": "5.1",
                                              "atmos": "true", "language": "en"})        # SUBS' English isn't audio

    def test_a_second_tracks_atmos_says_nothing_about_the_first(self):
        text = ("Audio #1\nFormat : AAC LC\nChannel(s) : 2 channels\n\n"
                "Audio #2\nFormat : MLP FBA 16-ch\nCommercial name : Dolby TrueHD with Dolby Atmos\nChannel(s) : 8 channels\n")
        self.assertEqual(read_text(text), {"audio": "AAC", "channels": "2.0"})

    def test_profile_5_dolby_vision_claims_no_hdr10_base(self):
        text = "Video\nFormat : HEVC\nHDR format : Dolby Vision, Version 1.0, dvhe.05.06, BL+RPU\nWidth : 3 840 pixels\n"
        self.assertEqual(read_text(text), {"resolution": "2160p", "dv": "true", "dv_profile": "5"})

    def test_every_audio_tracks_language_is_read_in_track_order_default_first(self):
        # Automatic's form: ISO 639-1 codes, comma-separated, the default track's first ("fr,en")
        text = MEDIAINFO.replace("Title                                    : Commentary",
                                 "Language                                 : Spanish")
        self.assertEqual(read_text(text)["language"], "en,es")
        self.assertEqual(read_text(MEDIAINFO.replace("English", "eng"))["language"], "en")
        two = "Audio #1\nFormat : AC-3\nLanguage : French\n\nAudio #2\nFormat : AC-3\nLanguage : English\n"
        self.assertEqual(read_text(two)["language"], "fr,en")
        default = two.replace("Language : English\n", "Language : English\nDefault : Yes\n")
        self.assertEqual(read_text(default)["language"], "en,fr")
        same = "Audio #1\nLanguage : English\n\nAudio #2\nLanguage : English\nTitle : Commentary\n"
        self.assertEqual(read_text(same)["language"], "en")

    def test_a_track_with_no_language_says_nothing_of_it(self):
        self.assertNotIn("language", read_text("Audio\nFormat : AC-3\nChannel(s) : 6 channels\n"))

    def test_the_scan_type_is_read_and_mbaff_kept_apart(self):
        for shown, want in (("Progressive", "progressive"), ("Interlaced", "interlaced"), ("MBAFF", "mbaff"),
                            ("PAFF", "interlaced")):
            with self.subTest(shown=shown):
                text = f"Video\nFormat : AVC\nScan type : {shown}\nWidth : 1 920 pixels\n"
                self.assertEqual(read_text(text)["scan"], want)
        self.assertNotIn("scan", read_text(MEDIAINFO))

    def test_a_per_file_summary_gives_its_first_files_video_audio_and_languages(self):
        # a remux group's summary: no frame rate in it, so none is read
        text = ("Filename......: Example.Show.S01E01.UHD.BluRay.2160p.TrueHD.Atmos.7.1.DV.HEVC.REMUX-GRP.mkv\n"
                "FileSize......: 19.94 GiB\n"
                "Video.........: HEVC Main 10@L5.1@High | 3840x2160 @ 69.1 Mb/s | HDR10 / DV (Profile 7 \u00a6 Level 6)\n"
                "Audio.........: English | Dolby TrueHD with Dolby Atmos | 8 CH @ 3 633 kb/s / Spanish | Dolby Digital"
                " | 6 CH @ 640 kb/s\n"
                "Subtitle......: English / French / German\n")
        self.assertEqual(read_text(text), {"resolution": "2160p", "hdr": "HDR10", "dv": "true", "dv_profile": "7",
                                           "audio": "TrueHD", "channels": "7.1", "atmos": "true", "language": "en,es"})

    def test_a_summarys_frame_rate_is_read(self):
        self.assertEqual(read_text("VIDEO.......: HEVC | 1920x1080 | 23.976 fps | 10 bit\n")["fps"], "23.976")
        self.assertEqual(read_text("Frame rate....: 25.000 FPS\nVIDEO......: AVC 1080p\n")["fps"], "25.000")

    def test_a_year_and_the_ids_a_text_lists_are_read(self):
        # Automatic's A35: the year (four digits) and IMDb / TVDB ids confirm a TV link's identity
        text = ("TITLE.......: Example Show (2016)\n"
                "IMDB........: https://www.imdb.com/title/tt0000001/\n"
                "TVDB........: https://thetvdb.com/?tab=series&id=100001\n")
        self.assertEqual({a: read_text(text).get(a) for a in ("year", "imdb", "tvdb")},
                         {"year": "2016", "imdb": "tt0000001", "tvdb": "100001"})
        self.assertEqual(read_text("YEAR........: 2016\nIMDb........: tt0000001\nTVDB ID.....: 100001\n"),
                         {"year": "2016", "imdb": "tt0000001", "tvdb": "100001"})
        self.assertEqual(read_text("General\nMovie name : Example Show (2016)\n")["year"], "2016")

    def test_a_date_is_never_read_as_the_shows_year(self):
        text = ("General\nEncoded date : 2021-12-29 08:00:00 UTC\nTagged date : 2021-12-29\n\n"
                "RELEASE DATE: 2022-01-02\nRIP DATE....: 2022\n")
        self.assertNotIn("year", read_text(text))
        self.assertNotIn("year", read_text("TITLE.......: Example Show 1080p\nYEAR........: 3016\n"))

    def test_hdr10_plus_is_read(self):
        text = "Video\nHDR format : SMPTE ST 2094 App 4, Version 1, HDR10+ Profile A compatible\nWidth : 3 840 pixels\n"
        self.assertEqual(read_text(text)["hdr"], "HDR10+")

    def test_text_with_no_technical_lines_says_nothing(self):
        self.assertEqual(read_text("  greetings to all our friends\n  HDR releases soon!\n  ---- \n"), {})


TWO_DUMPS = """General
Complete name                            : D:\\Rips\\Example.Show.S01E01.2160p.UHD.BluRay.REMUX-GRP.mkv
File size                                : 43.2 GiB

Video
Format                                   : HEVC
HDR format                               : Dolby Vision, Version 1.0, Profile 7.6, dvhe.07.06, BL+EL+RPU / SMPTE ST 2086, HDR10 compatible
Width                                    : 3 840 pixels
Frame rate                               : 23.976 (24000/1001) FPS

Audio
Format                                   : MLP FBA 16-ch
Commercial name                          : Dolby TrueHD with Dolby Atmos
Channel(s)                               : 8 channels

General
Complete name                            : Example.Show.S01E02.2160p.UHD.BluRay.REMUX-GRP.mkv
File size                                : 52123456789

Video
Format                                   : HEVC
HDR format                               : SMPTE ST 2086, HDR10 compatible
Width                                    : 3 840 pixels
Frame rate                               : 24.000 FPS
"""
E01 = "Example.Show.S01/Example.Show.S01E01.2160p.UHD.BluRay.REMUX-GRP.mkv"


class MediainfoDumpTest(unittest.TestCase):
    """The hub's rule A33: only mediainfo output whose file name or size matches one of the torrent's own
    files is evidence; a title, a free-text description or a summary is never."""

    def test_a_text_splits_into_its_mediainfo_dumps(self):
        a, b = mediainfo_dumps(TWO_DUMPS)
        self.assertEqual((a["name"], a["size"], a["attrs"]["fps"], a["attrs"]["dv_profile"]),
                         ("Example.Show.S01E01.2160p.UHD.BluRay.REMUX-GRP.mkv", "43.2 GiB", "23.976", "7"))
        self.assertEqual((b["name"], b["size"], b["attrs"]["fps"], b["attrs"]["hdr"]),
                         ("Example.Show.S01E02.2160p.UHD.BluRay.REMUX-GRP.mkv", "52123456789", "24.000", "HDR10"))

    def test_a_summary_or_sections_with_no_file_are_no_dump(self):
        self.assertEqual(mediainfo_dumps(SUMMARY), [])
        self.assertEqual(mediainfo_dumps(MEDIAINFO.replace("Complete name", "Movie name")), [])

    E01_SIZE = round(43.23 * 2 ** 30)                   # prints as "43.2 GiB", E01's dump's shown size

    def test_a_dump_naming_a_file_counts_when_its_shown_size_fits_that_file(self):
        # the hub's A33 refinement: a name ties a dump to a file only together with a fitting size
        got = matched_attrs(mediainfo_dumps(TWO_DUMPS), [[E01, self.E01_SIZE]])
        self.assertEqual((got["fps"], got["dv"], got["audio"]), ("23.976", "true", "TrueHD"))

    def test_a_dump_naming_a_file_whose_size_doesnt_fit_is_not_evidence(self):
        self.assertEqual(matched_attrs(mediainfo_dumps(TWO_DUMPS), [[E01, 1000]]), {})
        self.assertEqual(matched_attrs(mediainfo_dumps(TWO_DUMPS), [[E01, round(43.30 * 2 ** 30)]]), {})
        nameless = TWO_DUMPS.replace("File size                                : 43.2 GiB\n", "")
        self.assertEqual(matched_attrs(mediainfo_dumps(nameless), [[E01, self.E01_SIZE]]), {})   # no size shown

    def test_a_dump_naming_another_file_counts_only_by_its_size_in_exact_bytes(self):
        dumps = mediainfo_dumps(TWO_DUMPS)
        self.assertEqual(matched_attrs(dumps, [["x/renamed.mkv", 52123456789]])["fps"], "24.000")
        spaced = mediainfo_dumps(TWO_DUMPS.replace("52123456789", "52 123 456 789 Bytes"))
        self.assertEqual(matched_attrs(spaced, [["x/renamed.mkv", 52123456789]])["fps"], "24.000")

    def test_a_dump_naming_another_file_with_only_a_fitting_rounded_size_is_not_evidence(self):
        self.assertEqual(matched_attrs(mediainfo_dumps(TWO_DUMPS), [["x/renamed.mkv", self.E01_SIZE]]), {})

    def test_no_matching_file_and_no_dump_are_no_evidence(self):
        self.assertEqual(matched_attrs(mediainfo_dumps(TWO_DUMPS), [["x/other.mkv", 1000]]), {})
        self.assertEqual(matched_attrs(mediainfo_dumps(SUMMARY), [[E01, 1000]]), {})

    def test_a_dump_inside_a_copied_nfo_counts_but_the_nfos_own_lines_stay_page_text(self):
        text = ("RELEASE.....: Example.Film.2017.1080p.WEB-DL-GRP\nAUDIO.......: French DTS 5.1\n\n"
                "General\nComplete name : Example.Film.2017.mkv\nFile size : 2 000 Bytes\n\n"
                "Video\nFrame rate : 23.976 FPS\n\n"
                "AUDIO.......: English DD+ 5.1 Atmos\nNOTES.......: Enjoy\n")
        got = matched_attrs(mediainfo_dumps(text), [["Example.Film.2017/Example.Film.2017.mkv", 2000]])
        self.assertEqual(got, {"fps": "23.976"})

    def test_matching_dumps_that_disagree_keep_only_what_they_share(self):
        both = [[E01, self.E01_SIZE], ["Example.Show.S01/Example.Show.S01E02.2160p.UHD.BluRay.REMUX-GRP.mkv",
                                        52123456789]]
        got = matched_attrs(mediainfo_dumps(TWO_DUMPS), both)
        self.assertEqual((got.get("fps"), got.get("resolution"), got.get("hdr")), (None, "2160p", "HDR10"))
        self.assertNotIn("audio", got)                  # one file's dump says it, the other's says nothing


class TextFileTest(unittest.TestCase):
    def test_the_nfo_or_a_mediainfo_txt_is_chosen_never_a_video_or_a_big_file(self):
        files = [["Example.Show.S01/RARBG.txt", 31], ["Example.Show.S01/Example.Show.S01E01.mkv", 9_000_000_000],
                 ["Example.Show.S01/Example.Show.S01.nfo", 6214]]
        self.assertEqual(text_file(files), (2, "Example.Show.S01/Example.Show.S01.nfo"))
        self.assertEqual(text_file([["a/MediaInfo.txt", 4000], ["a/a.mkv", 9]]), (0, "a/MediaInfo.txt"))
        self.assertIsNone(text_file([["a/RARBG.txt", 31], ["a/a.mkv", 9]]))
        self.assertIsNone(text_file([["a/huge.nfo", 5 * 1024 * 1024]]))
        self.assertIsNone(text_file([["../outside.nfo", 300]]))
        self.assertIsNone(text_file([["a/../../outside.nfo", 300]]))
        self.assertIsNone(text_file([["/etc/release.nfo", 300]]))


if __name__ == "__main__":
    unittest.main()
