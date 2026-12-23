"""Step 1, ported: what a movie file is and what it should be called (made-up titles only)."""
import unittest

from automatic.nfo.plexinfo import PlexStreams
from automatic.nfo.release import parse_release
from automatic.nfo.step1 import describe, promote_edition, stream_hdr, strip_group

UHD_NAME = "Quiet Bay (2015) [2160p UHD BluRay REMUX HDR10 DV HEVC 10bit TrueHD 7.1 Atmos]-GRP.mkv"


def streams(res="1080", codec="h264", profile="high", title="1080p (H.264)", ext_title="", dovi=False,
            audio="dca", ch=6, width=1920, bitrate=9000, year=2015, plex_title="Quiet Bay", edition="",
            color_trc="", ready=True, dovi_profile=None, dovi_compat=None,
            plus=False):
    return PlexStreams(rating_key="77", title=plex_title, year=year, edition=edition, guids=(), width=width,
                       video_resolution=res, video_codec=codec, video_profile=profile, bitrate=bitrate,
                       audio_codec=audio, audio_channels=ch, dovi=dovi, display_title=title, color_trc=color_trc,
                       ready=ready, extended_display_title=ext_title, dovi_profile=dovi_profile,
                       dovi_compat=dovi_compat, hdr10plus=plus)


UHD = dict(res="4k", codec="hevc", profile="main 10", title="4K DoVi/HDR10 (HEVC Main 10)", dovi=True,
           audio="truehd", ch=8, width=3840, bitrate=70000)


class Step1(unittest.TestCase):
    def test_dolby_vision_without_an_hdr10_base_never_proves_hdr10(self):
        # The hub's A34 as corrected 12-22 (Plex pipeline's tagger): every HDR10 proof needs PQ or
        # "HDR10" in Plex's title, since a display without DV sees only the base layer's own transfer.
        # The DV fields only take proof away: Profile 5 never proves, nor compat ID 0 with the
        # profile unknown.
        name = "Quiet.Bay.2015.2160p.WEB-DL.DDP5.1-GRP.mkv"
        dv = dict(UHD, title="4K DoVi/HDR10 (HEVC Main 10)", color_trc="smpte2084")
        no_word = "4K DoVi (HEVC Main 10)"

        def hdr(**kw):
            return describe(name, "Quiet Bay (2015)", streams(**{**dv, **kw}), "movie").release.hdr
        self.assertEqual(hdr(dovi_profile=5, dovi_compat=0), "none")
        self.assertEqual(hdr(dovi_profile=None, dovi_compat=0), "none")
        self.assertEqual(hdr(dovi_profile=8, dovi_compat=0, title=no_word), "HDR10", "P8, compat 0, PQ")
        self.assertEqual(hdr(dovi_profile=8, dovi_compat=0, color_trc="", title=no_word), "none")
        for prof, compat in ((7, 6), (8, 1), (8, 6)):
            self.assertEqual(hdr(dovi_profile=prof, dovi_compat=compat, title=no_word), "HDR10", (prof, compat, "PQ"))
            self.assertEqual(hdr(dovi_profile=prof, dovi_compat=compat, color_trc="bt709", title=no_word), "none",
                             (prof, compat, "never by profile alone"))
            self.assertEqual(hdr(dovi_profile=prof, dovi_compat=compat, color_trc="", title=no_word), "none")
        self.assertEqual(hdr(dovi_profile=8, dovi_compat=1, color_trc="bt709"), "HDR10", "HDR10 in Plex's title")
        self.assertEqual(hdr(dovi_profile=8, dovi_compat=1, ext_title="4K DoVi/HDR10+ (HEVC Main 10)"), "HDR10+")
        self.assertEqual(hdr(dovi_profile=8, dovi_compat=6, ext_title="4K DoVi/HDR10+ (HEVC Main 10)"), "HDR10+")
        self.assertEqual(hdr(dovi_profile=8, dovi_compat=1, title=no_word, plus=True), "HDR10+", "its own field, not in the title")
        self.assertEqual(hdr(dovi=False, title="4K (HEVC Main 10)", plus=True), "HDR10+")
        self.assertEqual(hdr(dovi_profile=5, dovi_compat=0, plus=True), "none", "no HDR10 base")
        self.assertEqual(hdr(dovi=False, title="4K (HEVC Main 10)"), "HDR10", "PQ without DV is HDR10, as the tagger")
        self.assertEqual(hdr(dovi=False, title="4K (HEVC Main 10)", color_trc="arib-std-b67"), "HDR", "HLG")
        self.assertEqual(hdr(dovi_profile=8, dovi_compat=2, color_trc="bt709", title=no_word), "none", "P8.2: SDR base")
        self.assertEqual(hdr(dovi_profile=8, dovi_compat=4, color_trc="arib-std-b67", title=no_word), "HDR",
                         "P8.4: an HLG base, by its transfer")
        self.assertEqual(hdr(dovi_profile=8, dovi_compat=4, color_trc="", title=no_word), "none")

    def test_an_unproven_p81_keeps_its_stated_hdr10_and_its_dv(self):
        # The one G1 stream this changes: P8.1 that Plex reports as bt709, its name stating HDR10.
        bt709 = streams(**dict(UHD, title="4K DoVi (HEVC Main 10)", color_trc="bt709"), dovi_profile=8, dovi_compat=1)
        d = describe(UHD_NAME, "Quiet Bay (2015)", bt709, "movie")
        self.assertEqual((d.release.hdr, d.release.dv, d.planned_name), ("HDR10", True, UHD_NAME))
        p7 = streams(**dict(UHD, title="4K DoVi (HEVC Main 10)", color_trc=""), dovi_profile=7, dovi_compat=6)
        d = describe(UHD_NAME, "Quiet Bay (2015)", p7, "movie")
        self.assertEqual((d.release.hdr, d.release.dv, d.planned_name), ("HDR10", True, UHD_NAME))
        self.assertEqual(stream_hdr(p7), "none", "kept as stated, not proven")

    def test_a_stated_hdr10_or_dv_word_is_never_lost_on_plexs_word(self):
        # W1's hdr is the name plus what the streams prove (the hub, 12-22).
        p5 = streams(**dict(UHD, color_trc="smpte2084"), dovi_profile=5, dovi_compat=0)
        d = describe(UHD_NAME, "Quiet Bay (2015)", p5, "movie")
        self.assertEqual((d.release.hdr, d.release.dv, d.planned_name), ("HDR10", True, UHD_NAME))
        sdr = streams(**dict(UHD, title="4K (HEVC Main 10)", dovi=False))
        d = describe(UHD_NAME, "Quiet Bay (2015)", sdr, "movie")
        self.assertEqual((d.release.hdr, d.release.dv, d.planned_name), ("HDR10", True, UHD_NAME))

    def test_plex_streams_and_name_tokens_give_todays_name(self):
        d = describe("Quiet.Bay.2015.2160p.UHD.BluRay.REMUX.TrueHD.Atmos-GRP.mkv", "Quiet Bay (2015)",
                     streams(**UHD), "movie")
        self.assertEqual(d.planned_name, UHD_NAME)
        self.assertEqual((d.keep_name, d.source_from, d.width, d.made_from), (None, "name", 3840, None))
        self.assertEqual((d.release.title, d.release.year, d.release.bitdepth), ("Quiet Bay", 2015, 10))

    def test_an_already_canonical_name_plans_itself(self):
        d = describe(UHD_NAME, "Quiet Bay (2015)", streams(**UHD), "movie")
        self.assertEqual(d.planned_name, UHD_NAME)

    def test_hdr10_plus_is_read_from_the_extended_title(self):
        d = describe(UHD_NAME, "Quiet Bay (2015)", streams(**dict(UHD, ext_title="4K DoVi/HDR10+ (HEVC Main 10)")),
                     "movie")
        self.assertEqual(d.release.hdr, "HDR10+")
        sdr = describe("Quiet Bay (2015).mkv", "Quiet Bay (2015)",
                       streams(res="4k", codec="hevc", title="4K (HEVC)", color_trc="arib-std-b67"), "movie")
        self.assertEqual(sdr.release.hdr, "HDR")

    def test_folder_title_supplies_casing(self):
        d = describe("quiet.bay.of.the.dead.2015.1080p.bluray.x264-GRP.mkv", "Quiet Bay of the Dead (2015)",
                     streams(plex_title="Quiet Bay Of The Dead"), "movie")
        self.assertEqual(d.planned_name, "Quiet Bay of the Dead (2015) [1080p BluRay x264 DTS 5.1]-GRP.mkv")
        loose = describe("quiet.bay.2015.1080p.bluray.x264-GRP.mkv", None, streams(plex_title="Quiet Bay: Part One"),
                         "movie")
        self.assertEqual(loose.planned_name, "Quiet Bay - Part One (2015) [1080p BluRay x264 DTS 5.1]-GRP.mkv")

    def test_a_fan_cut_title_is_kept(self):
        name = "Quiet Bay Encore (2015) {edition-IMAX Encore} [2160p WEB-DL HEVC 10bit DDP 5.1].mkv"
        d = describe(name, "Quiet Bay (2015)",
                     streams(res="4k", codec="hevc", profile="main 10", title="4K (HEVC Main 10)", audio="eac3",
                             width=3840, edition="IMAX Encore"), "movie")
        self.assertEqual(d.planned_name, name)

    def test_year_mismatch_keeps_the_name(self):
        d = describe("Quiet Bay (2014) [1080p BluRay x264 DTS 5.1].mkv", "Quiet Bay (2014)", streams(year=2015),
                     "movie")
        self.assertEqual((d.keep_name, d.planned_name), ("year-mismatch", None))

    def test_specials_and_group_only_after_the_year(self):
        d = describe("Sky-Hook.1999.1080p.BluRay.x264.DTS.5.1.mkv", "Sky-Hook (1999)",
                     streams(plex_title="Sky-Hook", year=1999), "movie")
        self.assertEqual(d.planned_name, "Sky-Hook (1999) [1080p BluRay x264 DTS 5.1].mkv")
        e = describe("An.Extended.Evening.2011.1080p.BluRay.x264-GRP.mkv", "An Extended Evening (2011)",
                     streams(plex_title="An Extended Evening", year=2011), "movie")
        self.assertEqual(e.planned_name, "An Extended Evening (2011) [1080p BluRay x264 DTS 5.1]-GRP.mkv")

    def test_edition_promotion_skips_a_title_word(self):
        d = describe("Extended Stay (2004) [1080p BluRay x264 DTS 5.1 Extended].mkv", "Extended Stay (2004)",
                     streams(plex_title="Extended Stay", year=2004), "movie")
        self.assertEqual(d.planned_name, "Extended Stay (2004) [1080p BluRay x264 DTS 5.1 Extended].mkv")
        p = describe("Quiet Bay (2015) [1080p BluRay x264 DTS 5.1 REPACK Extended]-GRP.mkv", "Quiet Bay (2015)",
                     streams(), "movie")
        self.assertEqual(p.planned_name, "Quiet Bay (2015) {edition-Extended} [1080p BluRay x264 DTS 5.1 REPACK]-GRP.mkv")

    def test_promote_edition_order_and_60fps(self):
        r = parse_release("Quiet Bay (2015) [2160p UHD BluRay HEVC 10bit TrueHD 7.1 AI-Enhanced 60fps RIFE OpenMatte].mkv")
        self.assertEqual((promote_edition(r, "Quiet Bay (2015)").edition,
                          promote_edition(r, "Quiet Bay (2015)").specials),
                         ("OpenMatte", ("AI-Enhanced", "60fps", "RIFE")))
        r60 = parse_release("Quiet Bay (2015) [2160p UHD BluRay HEVC 10bit TrueHD 7.1 RIFE 60fps].mkv")
        self.assertEqual(promote_edition(r60, "Quiet Bay (2015)").edition, "60 FPS")
        has = parse_release("Quiet Bay (2015) {edition-IMAX} [1080p BluRay x264 Extended].mkv")
        self.assertEqual(promote_edition(has, "Quiet Bay (2015)"), has)

    def test_junk_group_is_stripped(self):
        self.assertIsNone(strip_group("YTS"))
        self.assertIsNone(strip_group("sigma"))
        self.assertEqual(strip_group("GRP"), "GRP")
        d = describe("Quiet.Bay.2015.1080p.BluRay.x264.DTS-RARBG.mkv", "Quiet Bay (2015)", streams(), "movie")
        self.assertEqual(d.planned_name, "Quiet Bay (2015) [1080p BluRay x264 DTS 5.1].mkv")

    def test_uhd_claim_on_a_1080p_file_is_bluray(self):
        d = describe("Quiet.Bay.2015.UHD.BluRay.REMUX.x264-GRP.mkv", "Quiet Bay (2015)", streams(), "movie")
        self.assertEqual((d.release.source, d.release.resolution), ("BluRay REMUX", "1080p"))

    def test_bitrate_decides_the_source_when_the_name_says_nothing(self):
        for kw, src in ((dict(res="4k", codec="hevc", width=3840, bitrate=65000), "UHD BluRay REMUX"),
                        (dict(res="4k", codec="hevc", width=3840, bitrate=20000), "WEB-DL"),
                        (dict(bitrate=13000), "BluRay"), (dict(bitrate=3000), "WEBRip")):
            d = describe("Quiet Bay (2015).mkv", "Quiet Bay (2015)", streams(**kw), "movie")
            self.assertEqual((d.release.source, d.source_from), (src, "plex"), kw)

    def test_sd_resolution_uses_the_width(self):
        self.assertEqual(describe("Quiet Bay (2015).mkv", None, streams(res="sd", width=1280), "movie")
                         .release.resolution, "720p")
        self.assertEqual(describe("Quiet Bay (2015).mkv", None, streams(res="sd", width=720), "movie")
                         .release.resolution, "480p")

    def test_visionary_master_stack_extra_and_tv_keep_their_names(self):
        master = describe("Quiet Bay (2015) [2160p WEB-DL HEVC 10bit DDP 5.1]-GRP HDR10 DV upscaled.mkv",
                          "Quiet Bay (2015)", streams(**UHD), "movie")
        self.assertEqual((master.keep_name, master.planned_name, master.made_from),
                         ("visionary-master", None, ("", "visionary")))
        self.assertEqual((master.release.resolution, master.release.dv, master.release.source, master.release.audio,
                          master.source_from), ("2160p", True, "WEB-DL", "DDP", "name"))
        self.assertEqual(describe("Quiet Bay (2015) - cd1.avi", "Quiet Bay (2015)", streams(), "movie").keep_name,
                         "stack")
        self.assertEqual(describe("Trailer.mkv", "Quiet Bay (2015)", streams(), "movie").keep_name, "extra")
        tv = describe("Example Show - S01E01 [1080p WEB-DL x264 AAC 2.0]-GRP.mkv", "Season 01", streams(), "show")
        self.assertEqual((tv.keep_name, tv.planned_name, tv.release.episodes), ("tv", None, (1,)))
        self.assertEqual(describe("Quiet Bay (2015).mkv", "Quiet Bay (2015)", None, "movie").keep_name, "no-plex")

    def test_a_cinema_recording_keeps_its_name(self):
        """The library's names have no word for one, and a guess from its bitrate would call it a WEBRip."""
        for name in ("Quiet.Bay.2015.V2.1080p.NEW.SOURCE.HDTS.English.Mic.Audio.x264-GRP.mkv", "Quiet.Bay.2015.1080p.TELESYNC.x264-GRP.mkv",
                     "Quiet.Bay.2015.1080p.CAM.x264-GRP.mkv", "Quiet.Bay.2015.720p.TS.x264-GRP.mkv"):
            d = describe(name, "Quiet Bay (2015)", streams(bitrate=4000), "movie")
            self.assertEqual((d.keep_name, d.planned_name), ("cinema-copy", None), name)
        d = describe("Quiet Bay (2015).mkv", "Quiet Bay (2015)", streams(bitrate=4000), "movie", release_name="Quiet.Bay.2015.1080p.HDTS.x264-GRP")
        self.assertEqual((d.keep_name, d.planned_name), ("cinema-copy", None), "only its release says so")
        self.assertIsNone(describe("Cam.2018.1080p.WEB-DL.x264-GRP.mkv", "Cam (2018)", streams(plex_title="Cam", year=2018), "movie").keep_name,
                          "a title is no word of its source")

    def test_an_episode_master_is_a_master_and_reads_its_source_from_the_bracket(self):
        name = "Example Show - S01E01 [1080p WEB-DL x264 DDP 5.1]-GRP HDR10 DV upscaled.mkv"
        bare = describe(name, "Season 01", None, "show")
        self.assertEqual((bare.keep_name, bare.planned_name, bare.made_from),
                         ("visionary-master", None, ("", "visionary")))
        r = bare.release
        self.assertEqual((r.title, r.season, r.episodes, r.source, r.audio, r.channels, r.group, bare.source_from),
                         ("Example Show", 1, (1,), "WEB-DL", "DDP", "5.1", "GRP", "name"))
        self.assertEqual((r.hdr, r.dv), ("", None), "the suffix says what Visionary made, not what the name knows")
        seen = describe(name, "Season 01", streams(**UHD), "show").release
        self.assertEqual((seen.resolution, seen.dv, seen.hdr, seen.source, seen.group), ("2160p", True, "HDR10", "WEB-DL", "GRP"))
        sdr = describe("Example Show - S01E02 [720p HDTV x264 AAC 2.0]-GRP SDR upscaled.mkv", "Season 01", None, "show")
        self.assertEqual((sdr.keep_name, sdr.made_from, sdr.release.group, sdr.release.episodes),
                         ("visionary-master", ("", "visionary"), "GRP", (2,)))

    def test_streams_plex_has_not_read_yet_keep_the_name(self):
        d = describe("Quiet Bay (2015) [1080p BluRay x264 DTS 5.1]-GRP.mkv", "Quiet Bay (2015)",
                     streams(res="", codec="", audio="", ch=None, width=None, bitrate=None, title="", ready=False),
                     "movie")
        self.assertEqual((d.keep_name, d.planned_name), ("no-plex", None))

    def test_ai_specials_mark_the_file_as_made(self):
        d = describe("Quiet Bay (2015) {edition-60 FPS} [2160p UHD BluRay HEVC 10bit TrueHD 7.1 Atmos AI-Enhanced RIFE]"
                     "-Grp.mkv", "Quiet Bay (2015)", streams(**dict(UHD, title="4K (HEVC Main 10)", dovi=False)),
                     "movie")
        self.assertEqual(d.made_from, ("", "ai"))

    def test_tv_source_from_sonarr_then_unknown(self):
        for name, sonarr, src, frm in (("Example Show - S01E01.mkv", "WEBDL-1080p", "WEB-DL", "sonarr"),
                                       ("Example Show - S01E01.mkv", "Bluray-2160p Remux", "UHD BluRay REMUX",
                                        "sonarr"),
                                       ("Example Show - S01E01.mkv", None, None, "unknown"),
                                       ("Example.Show.S01E01.1080p.BluRay.x264-GRP.mkv", "WEBDL-1080p", "BluRay",
                                        "name")):
            d = describe(name, "Season 01", None, "show", sonarr_quality=sonarr)
            self.assertEqual((d.release.source, d.source_from), (src, frm), name)

    def test_release_name_is_carried(self):
        d = describe(UHD_NAME, "Quiet Bay (2015)", streams(**UHD), "movie", release_name="Quiet.Bay.2015-GRP")
        self.assertEqual(d.release_name, "Quiet.Bay.2015-GRP")
        self.assertEqual(describe(UHD_NAME, "Quiet Bay (2015)", streams(**UHD), "movie").release_name, "")

    def test_name_only_describe_leaves_unknown_empty(self):
        from automatic.nfo.doc import Quality
        for name in ("Quiet Bay (2015) [1080p WEB-DL x264 AAC 2.0]-GRP.mkv", "Quiet Bay (2015).mkv"):
            d = describe(name, "Quiet Bay (2015)", None, "movie")
            q = Quality.from_release(d.release, source_from=d.source_from)
            self.assertEqual((q.hdr, q.dv, q.atmos, q.specials), ("", "", "", ""), name)
        self.assertEqual(q.source, "", "an unknown source is empty, never the word unknown")

    def test_plex_knows_sdr_and_no_dv_but_not_that_atmos_is_absent(self):
        from automatic.nfo.doc import Quality
        for name in ("Quiet Bay (2015) [1080p BluRay x264 DTS 5.1]-GRP.mkv", "Quiet Bay (2015) SDR upscaled.mkv"):
            d = describe(name, "Quiet Bay (2015)", streams(), "movie")
            q = Quality.from_release(d.release, source_from=d.source_from)
            self.assertEqual((q.hdr, q.dv, q.atmos), ("none", "false", ""), name)


if __name__ == "__main__":
    unittest.main()
