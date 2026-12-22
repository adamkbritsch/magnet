"""match / rank: the equal-or-better rule and link ordering (made-up titles only)."""
import unittest

from automatic.nfo.match import EDITION_LIKE, KIND_ORDER, LOCAL_SPECIALS, match, rank
from automatic.nfo.release import SPECIALS_ORDER, parse_release
from automatic.nfo.types import Candidate

NAS = parse_release("Quiet Bay (2015) [2160p UHD BluRay REMUX HDR10 DV HEVC 10bit TrueHD 7.1 Atmos]-GRP.mkv")
SAME = "Quiet.Bay.2015.2160p.UHD.BluRay.REMUX.HDR10.DV.HEVC.TrueHD.7.1.Atmos-{}"


def cand(name, infohash, seeders, size, size_tol=0):
    return Candidate(name, infohash, "magnet:?xt=urn:btih:" + infohash, seeders, 0, size, None, "site",
                     size_tol)


class Match(unittest.TestCase):
    def test_unknown_and_known_none_are_alike(self):
        name = parse_release("Quiet.Bay.2015.1080p.BluRay.x264.DTS.5.1-GRP")      # hdr "", dv and atmos None
        plex_sdr = name.__class__(**{**name.__dict__, "hdr": "none", "dv": False, "atmos": False})
        self.assertEqual(match(plex_sdr, name, None, None), "exact")
        self.assertEqual(match(name, plex_sdr, None, None), "exact")
        hdr = parse_release("Quiet.Bay.2015.1080p.BluRay.HDR10.x265.DTS.5.1-GRP")
        self.assertIsNone(match(hdr, name, None, None), "a name with no HDR token is no HDR release")

    def test_same_release_is_exact(self):
        self.assertEqual(match(NAS, parse_release(SAME.format("GRP")), None, None), "exact")

    def test_missing_dv_or_lossless_or_atmos_is_no_match(self):
        for worse in ("Quiet.Bay.2015.2160p.UHD.BluRay.REMUX.HDR10.HEVC.TrueHD.7.1.Atmos-X",
                      "Quiet.Bay.2015.2160p.UHD.BluRay.REMUX.HDR10.DV.HEVC.DDP.7.1.Atmos-X",
                      "Quiet.Bay.2015.2160p.UHD.BluRay.REMUX.HDR10.DV.HEVC.TrueHD.7.1-X"):
            self.assertIsNone(match(NAS, parse_release(worse), None, None), worse)

    def test_sdr_never_matches_hdr(self):
        hdr = parse_release("Quiet Bay (2015) [1080p WEB-DL HDR x264 AAC 2.0].mkv")
        self.assertIsNone(match(hdr, parse_release("Quiet.Bay.2015.1080p.WEB-DL.x264.AAC2.0-X"), None, None))

    def test_edition_like_specials_must_match(self):
        imax = parse_release("Quiet Bay (2015) {edition-IMAX} [1080p BluRay x264 DTS 5.1].mkv")
        self.assertIsNone(match(imax, parse_release("Quiet.Bay.2015.1080p.BluRay.x264.DTS-X"), None, None))
        self.assertEqual(match(imax, parse_release("Quiet.Bay.2015.IMAX.1080p.BluRay.x264.DTS.5.1-X"), None, None),
                         "exact")

    def test_the_frame_rate_class_must_match(self):
        for high in (SAME.format("X").replace("Atmos", "Atmos.60fps"), SAME.format("X").replace("2160p", "2160p.HFR")):
            self.assertIsNone(match(NAS, parse_release(high), None, None, cand_name=high), high)
        native = "Quiet Bay (2015) [2160p WEB-DL HDR10 HEVC DDP 5.1 60fps]-GRP.mkv"
        self.assertEqual(plain(native, "Quiet.Bay.2015.2160p.WEB-DL.HDR10.HEVC.DDP5.1.60fps-GRP"), "exact")
        self.assertIsNone(plain(native, "Quiet.Bay.2015.2160p.WEB-DL.HDR10.HEVC.DDP5.1-GRP"), "a 60fps file's links are 60fps")
        made = "Quiet Bay (2015) {edition-60 FPS} [2160p UHD BluRay HEVC 10bit TrueHD 7.1 Atmos AI-Enhanced RIFE 60fps]-GRP.mkv"
        self.assertEqual(plain(made, "Quiet.Bay.2015.2160p.UHD.BluRay.HEVC.TrueHD.7.1.Atmos-GRP"), "exact",
                         "made here: its link is its original's regular release")
        self.assertIsNone(plain(made, "Quiet.Bay.2015.2160p.UHD.BluRay.HEVC.TrueHD.7.1.Atmos.60fps-GRP"))
        rated = [cand(SAME.format("GRP").replace("Atmos", "Atmos.60fps"), "high", 900, 1),
                 cand(SAME.format("GRP"), "regular", 1, 1)]
        self.assertEqual([c.infohash for c in rank(NAS, None, rated)], ["regular"], "rank reads the names")

    def test_dv_counts_as_an_hdr10_base_from_a_uhd_bluray_or_a_stated_profile(self):
        floor = "Quiet Bay (2015) [2160p WEB-DL HDR10 HEVC AAC 5.1]-GRP.mkv"
        for name, want in (
                ("Quiet.Bay.2015.2160p.UHD.BluRay.REMUX.DV.HEVC.TrueHD.7.1-OTHER", "better"),
                ("Quiet.Bay.2015.2160p.UHD.BluRay.DV.x265.DDP.5.1-OTHER", "better"),
                ("Quiet.Bay.2015.2160p.DSNP.WEB-DL.DV.HEVC.DDP5.1-OTHER", None),         # often Profile 5
                ("Quiet.Bay.2015.2160p.DSNP.WEB-DL.DV.HDR.HEVC.DDP5.1-OTHER", "better"),
                ("Quiet.Bay.2015.2160p.WEB-DL.DV.P8.HEVC.DDP5.1-OTHER", "better"),
                ("Quiet.Bay.2015.2160p.UHD.BluRay.DV.P5.x265.DDP.5.1-OTHER", None),       # a stated profile wins
                ("Quiet.Bay.2015.2160p.WEB-DL.HDR10.DoVi.P5.HEVC.DDP5.1-OTHER", None),
                ("Quiet.Bay.2015.2160p.WEB-DL.HDR10.HEVC.AAC.5.1-OTHER", "exact")):
            self.assertEqual(plain(floor, name), want, name)
        self.assertEqual(plain("Quiet Bay (2015) [2160p UHD BluRay HDR10 DV HEVC AAC 5.1]-GRP.mkv",
                               "Quiet.Bay.2015.2160p.UHD.BluRay.DV.x265.AAC.5.1-OTHER"), "exact",
                         "an inferred HDR10 base is the same HDR10")
        self.assertEqual(plain(floor, "Quiet.Bay.2015.2160p.BluRay.DV.x265.AAC.5.1-OTHER"), "better",
                         "a 2160p BluRay is a UHD disc")

    def test_codec_and_repack_are_ignored_and_more_channels_is_better(self):
        nas = parse_release("Quiet Bay (2015) [1080p BluRay x264 DTS 5.1].mkv")
        self.assertEqual(match(nas, parse_release("Quiet.Bay.2015.REPACK.1080p.BluRay.HEVC.DTS.7.1-X"), None, None),
                         "better")

    def test_unknown_nas_source_is_source_unverified(self):
        nas = parse_release("Example Show - S01E01 [1080p x264 AAC 2.0].mkv")
        self.assertEqual(match(nas, parse_release("Example.Show.S01.1080p.BluRay.x264.AAC2.0-X"), None, None),
                         "source-unverified")

    def test_title_and_year_must_agree(self):
        self.assertIsNone(match(NAS, parse_release(SAME.format("GRP").replace("Quiet", "Loud")), None, None))
        self.assertIsNone(match(NAS, parse_release(SAME.format("GRP").replace("2015", "2016")), None, None))

    def test_a_nas_web_needs_web_dl_and_a_candidate_web_counts_as_webrip(self):
        web = parse_release("Quiet Bay (2015) [1080p WEB x264 AAC 2.0].mkv")
        self.assertIsNone(match(web, parse_release("Quiet.Bay.2015.1080p.WEB.x264.AAC2.0-X"), None, None))
        self.assertEqual(match(web, parse_release("Quiet.Bay.2015.1080p.WEB-DL.x264.AAC2.0-X"), None, None),
                         "better")
        webdl = parse_release("Quiet Bay (2015) [1080p WEB-DL x264 AAC 2.0].mkv")
        self.assertIsNone(match(webdl, parse_release("Quiet.Bay.2015.1080p.WEB.x264.AAC2.0-X"), None, None))

    def test_a_candidate_without_a_feature_the_nas_has_fails(self):
        nas = parse_release("Quiet Bay (2015) [1080p BluRay x264 DTS 5.1].mkv")
        self.assertIsNone(match(nas, parse_release("Quiet.Bay.2015.1080p.BluRay.x264.DTS-X"), None, None))


class Rank(unittest.TestCase):
    def test_rank_orders_size_then_group_then_exact_then_seeders_and_hides_better_when_exact_exists(self):
        cands = [cand(SAME.format("BBB"), "exact", 50, 3000),
                 cand(SAME.format("GRP"), "group", 2, 2000),
                 cand(SAME.format("AAA"), "size", 1, 1000),
                 cand("Quiet.Bay.2015.2160p.UHD.BluRay.REMUX.HDR10+.DV.HEVC.TrueHD.7.1.Atmos-CCC", "better", 99, 4000),
                 cand("Quiet.Bay.2015.1080p.BluRay.x264-DDD", "worse", 100, 1000)]
        self.assertEqual([c.infohash for c in rank(NAS, 1000, cands)], ["size", "group", "exact"])

    def test_better_is_kept_when_no_exact_exists(self):
        cands = [cand("Quiet.Bay.2015.2160p.UHD.BluRay.REMUX.HDR10+.DV.HEVC.TrueHD.7.1.Atmos-CCC", "better", 9, 4000)]
        self.assertEqual([c.infohash for c in rank(NAS, 1000, cands)], ["better"])

    def test_duplicates_by_infohash_keep_the_most_seeders(self):
        cands = [cand(SAME.format("AAA"), "h1", 3, 5000), cand(SAME.format("AAA"), "h1", 7, 5000)]
        got = rank(NAS, 1000, cands)
        self.assertEqual([(c.infohash, c.seeders) for c in got], [("h1", 7)])

    def test_rank_counts_a_rounded_size_within_its_tolerance_as_the_same_size(self):
        other = cand(SAME.format("BBB"), "other", 10, 5000)
        self.assertEqual([c.infohash for c in rank(NAS, 1000, [other, cand(SAME.format("AAA"), "near", 1, 1050, 50)])],
                         ["near", "other"])
        self.assertEqual([c.infohash for c in rank(NAS, 1000, [other, cand(SAME.format("AAA"), "near", 1, 1050, 49)])],
                         ["other", "near"])

    def test_an_unknown_size_is_never_the_same_size(self):
        a = cand(SAME.format("AAA"), "a", 1, None)
        b = cand(SAME.format("BBB"), "b", 5, 3000)
        self.assertEqual([c.infohash for c in rank(NAS, None, [a, b])], ["b", "a"])



def stand_in(master, name):
    return match(parse_release(master), parse_release(name), None, None, stand_in=True, cand_name=name)


def plain(nas, name):
    return match(parse_release(nas), parse_release(name), None, None, cand_name=name)


class StandIn(unittest.TestCase):
    """A Visionary master's source (design 10.6): nas is the master's name parse."""

    def test_stand_in_ignores_the_masters_own_video_fields(self):
        master = "Quiet Bay (2015) [2160p BluRay HEVC 10bit DTS 5.1]-GRP HDR10 DV upscaled.mkv"
        sdr = "Quiet.Bay.2015.1080p.BluRay.x264.DTS.5.1-OTHER"
        self.assertEqual(stand_in(master, sdr), "stand-in")
        self.assertIsNone(match(parse_release(master), parse_release(sdr), None, None), "the plain rule still refuses")
        self.assertEqual(stand_in(master, "Quiet.Bay.2015.720p.BluRay.XviD.DTS.5.1-OTHER"), "stand-in")

    def test_stand_in_needs_what_the_name_says_about_the_original(self):
        master = "Quiet Bay (2015) [2160p BluRay HEVC 10bit DTS-HD MA 7.1 Atmos AI-Enhanced 60fps]-GRP HDR10 DV upscaled.mkv"
        for name, want in (
                ("Quiet.Bay.2015.1080p.BluRay.x264.TrueHD.7.1.Atmos-OTHER", "stand-in"),
                ("Quiet.Bay.2015.2160p.UHD.BluRay.REMUX.HEVC.DTS-HD.MA.7.1.Atmos-OTHER", "stand-in"),
                ("Quiet.Bay.2015.1080p.WEB-DL.x264.TrueHD.7.1.Atmos-OTHER", None),        # a lower source
                ("Quiet.Bay.2015.1080p.BluRay.x264.DTS.7.1.Atmos-OTHER", None),           # lossy for lossless
                ("Quiet.Bay.2015.1080p.BluRay.x264.TrueHD.5.1.Atmos-OTHER", None),        # fewer channels
                ("Quiet.Bay.2015.1080p.BluRay.x264.TrueHD.7.1-OTHER", None),              # no Atmos
                ("Quiet.Bay.2015.1080p.BluRay.x264-OTHER", None)):                        # says nothing of audio
            self.assertEqual(stand_in(master, name), want, name)

    def test_stand_in_keeps_the_edition_but_not_what_was_made_here(self):
        sixty = "Quiet Bay (2015) {edition-60 FPS} [1080p BluRay x264 DTS 5.1 RIFE 60fps]-GRP HDR10 DV upscaled.mkv"
        self.assertEqual(stand_in(sixty, "Quiet.Bay.2015.1080p.BluRay.x264.DTS.5.1-OTHER"), "stand-in")
        imax = "Quiet Bay (2015) {edition-IMAX} [1080p BluRay x264 DTS 5.1 AI-Enhanced]-GRP HDR10 DV upscaled.mkv"
        self.assertEqual(stand_in(imax, "Quiet.Bay.2015.IMAX.1080p.BluRay.x264.DTS.5.1-OTHER"), "stand-in")
        self.assertIsNone(stand_in(imax, "Quiet.Bay.2015.1080p.BluRay.x264.DTS.5.1-OTHER"))
        # Every special besides the made-here ones and REPACK/PROPER is edition-like, so the edition
        # rule is what requires them; a new special has to be placed in one group or the other.
        self.assertEqual(set(SPECIALS_ORDER) - EDITION_LIKE - set(LOCAL_SPECIALS), {"REPACK", "PROPER"})

    def test_a_stand_in_is_never_a_high_frame_rate_release(self):
        made = "Quiet Bay (2015) {edition-60 FPS} [1080p BluRay x264 DTS 5.1 RIFE 60fps]-GRP HDR10 DV upscaled.mkv"
        for master in (made, "Quiet Bay (2015) [1080p BluRay x264 DTS 5.1]-GRP HDR10 DV upscaled.mkv"):
            self.assertEqual(stand_in(master, "Quiet.Bay.2015.1080p.BluRay.x264.DTS.5.1-OTHER"), "stand-in")
            for high in ("Quiet.Bay.2015.1080p.BluRay.x264.DTS.5.1.60fps-OTHER",
                         "Quiet.Bay.2015.1080p.HFR.BluRay.x264.DTS.5.1-OTHER",
                         "Quiet.Bay.2015.1080p.BluRay.x264.DTS.5.1.50.FPS-OTHER"):
                self.assertIsNone(stand_in(master, high), high)
        cands = [cand("Quiet.Bay.2015.1080p.HFR.BluRay.x264.DTS.5.1-OTHER", "hfr", 900, 9000),
                 cand("Quiet.Bay.2015.1080p.BluRay.x264.DTS.5.1-OTHER", "regular", 1, 9000)]
        self.assertEqual([c.infohash for c in rank(parse_release(made), None, cands, stand_in=True)], ["regular"])
        native = "Quiet Bay (2015) [1080p BluRay x264 DTS 5.1 60fps]-GRP HDR10 DV upscaled.mkv"   # the original's 60fps
        self.assertEqual(stand_in(native, "Quiet.Bay.2015.1080p.BluRay.x264.DTS.5.1.60fps-OTHER"), "stand-in")
        self.assertIsNone(stand_in(native, "Quiet.Bay.2015.1080p.BluRay.x264.DTS.5.1-OTHER"))

    def test_stand_in_with_no_bracket_takes_any_release_of_the_film(self):
        master = "Quiet Bay (2015) HDR10 DV upscaled.mkv"
        for name in ("Quiet.Bay.2015.720p.WEBRip.x264.AAC-GRP", "Quiet.Bay.2015.480p.DVDRip.XviD-GRP",
                     "Quiet.Bay.2015.2160p.UHD.BluRay.REMUX.HDR10.DV.HEVC.TrueHD.7.1.Atmos-OTHER"):
            self.assertEqual(stand_in(master, name), "stand-in", name)
        for name in ("Quiet.Bay.2016.1080p.BluRay.x264-GRP", "Quiet.Harbor.2015.1080p.BluRay.x264-GRP",
                     "Quiet.Bay.2015.Extended.1080p.BluRay.x264-GRP"):
            self.assertIsNone(stand_in(master, name), name)

    def test_stand_in_rank_prefers_the_group_then_the_highest_ranked(self):
        master = parse_release("Quiet Bay (2015) [1080p BluRay x264 DTS 5.1]-GRP.mkv")
        cands = [cand("Quiet.Bay.2015.1080p.BluRay.x264.DTS.5.1-AAA", "bluray-1080", 50, 9000),
                 cand("Quiet.Bay.2015.1080p.BluRay.REMUX.AVC.DTS-HD.MA.7.1-BBB", "remux", 5, 9000),
                 cand("Quiet.Bay.2015.1080p.BluRay.x264.DTS.5.1-GRP", "group", 1, 9000),
                 cand("Quiet.Bay.2015.2160p.UHD.BluRay.HEVC.DTS.5.1-CCC", "uhd", 100, 9000),
                 cand("Quiet.Bay.2015.720p.BluRay.x264.DTS.5.1-DDD", "bluray-720", 500, 9000),
                 cand("Quiet.Bay.2015.1080p.BluRay.x264.DTS.5.1-EEE", "bluray-1080-more", 60, 9000),
                 cand("Quiet.Bay.2015.1080p.WEB-DL.x264.DTS.5.1-GRP", "web", 900, 9000)]
        # A 1080p REMUX outranks a 2160p UHD BluRay: the source comes before the resolution.
        self.assertEqual([c.infohash for c in rank(master, 9000, cands, stand_in=True)],
                         ["group", "remux", "uhd", "bluray-1080-more", "bluray-1080", "bluray-720"])
        self.assertEqual(list(KIND_ORDER), ["exact", "better", "source-unverified", "stand-in"])

if __name__ == "__main__":
    unittest.main()
