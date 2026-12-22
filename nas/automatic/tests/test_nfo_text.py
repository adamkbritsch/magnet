"""W4 Task 21: what a release's own .nfo or mediainfo text says about the floor attributes."""
import unittest

from automatic.nfo.nfotext import read_text, text_file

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
        self.assertEqual(read_text(MEDIAINFO), {"resolution": "2160p", "hdr": "HDR10", "dv": "true", "audio": "TrueHD",
                                                "channels": "7.1", "atmos": "true"})

    def test_a_groups_summary_lines_are_read(self):
        self.assertEqual(read_text(SUMMARY), {"resolution": "2160p", "hdr": "HDR10", "audio": "DDP", "channels": "5.1",
                                              "atmos": "true"})

    def test_a_second_tracks_atmos_says_nothing_about_the_first(self):
        text = ("Audio #1\nFormat : AAC LC\nChannel(s) : 2 channels\n\n"
                "Audio #2\nFormat : MLP FBA 16-ch\nCommercial name : Dolby TrueHD with Dolby Atmos\nChannel(s) : 8 channels\n")
        self.assertEqual(read_text(text), {"audio": "AAC", "channels": "2.0"})

    def test_profile_5_dolby_vision_claims_no_hdr10_base(self):
        text = "Video\nFormat : HEVC\nHDR format : Dolby Vision, Version 1.0, dvhe.05.06, BL+RPU\nWidth : 3 840 pixels\n"
        self.assertEqual(read_text(text), {"resolution": "2160p", "dv": "true"})

    def test_hdr10_plus_is_read(self):
        text = "Video\nHDR format : SMPTE ST 2094 App 4, Version 1, HDR10+ Profile A compatible\nWidth : 3 840 pixels\n"
        self.assertEqual(read_text(text)["hdr"], "HDR10+")

    def test_text_with_no_technical_lines_says_nothing(self):
        self.assertEqual(read_text("  greetings to all our friends\n  HDR releases soon!\n  ---- \n"), {})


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
