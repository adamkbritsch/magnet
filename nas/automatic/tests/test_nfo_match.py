"""match / rank: the equal-or-better rule and link ordering (made-up titles only)."""
import unittest

from automatic.nfo.match import (BITRATE_FLOOR, FLOOR_ATTRS, KIND_ORDER, LEARN_MIN, LOCAL_SPECIALS,
                                 STATES, learned_key, match, match_detail, rank, tier, unconfirmed)
from dataclasses import replace

from automatic.nfo.names import SPECIAL_CUTS, SPECIAL_LABELS
from automatic.nfo.release import SPECIALS_ORDER, parse_release
from automatic.nfo.types import Candidate

NAS = parse_release("Quiet Bay (2015) [2160p UHD BluRay REMUX HDR10 DV HEVC 10bit TrueHD 7.1 Atmos]-GRP.mkv")
SAME = "Quiet.Bay.2015.2160p.UHD.BluRay.REMUX.HDR10.DV.HEVC.TrueHD.7.1.Atmos-{}"


def cand(name, infohash, seeders, size, size_tol=0):
    return Candidate(name, infohash, "magnet:?xt=urn:btih:" + infohash, seeders, 0, size, None, "site",
                     size_tol)


EX_EP = "Example Show (2016) - S01E01 - Pilot [WEBDL-1080p][EAC3 5.1][h264]-GRP.mkv"


class Match(unittest.TestCase):
    def test_unknown_and_known_none_are_alike(self):
        name = parse_release("Quiet.Bay.2015.1080p.BluRay.x264.DTS.5.1-GRP")      # hdr "", dv and atmos None
        plex_sdr = name.__class__(**{**name.__dict__, "hdr": "none", "dv": False, "atmos": False})
        self.assertEqual(match(plex_sdr, name, None, None), "exact")
        self.assertEqual(match(name, plex_sdr, None, None), "exact")
        hdr = parse_release("Quiet.Bay.2015.1080p.BluRay.HDR10.x265.DTS.5.1-GRP")
        kind, states = match_detail(hdr, name)
        self.assertEqual((kind, unconfirmed(states)), ("exact", ["hdr"]),
                         "a name with no HDR token says nothing of HDR: unconfirmed, never refused")

    def test_same_release_is_exact(self):
        self.assertEqual(match(NAS, parse_release(SAME.format("GRP")), None, None), "exact")

    def test_lossy_for_lossless_is_no_match(self):
        worse = "Quiet.Bay.2015.2160p.UHD.BluRay.REMUX.HDR10.DV.HEVC.DDP.7.1.Atmos-X"
        self.assertIsNone(match(NAS, parse_release(worse), None, None), "a stated worse value still refuses")

    def test_a_name_silent_on_dv_or_atmos_is_unconfirmed(self):
        for silent, attr in (("Quiet.Bay.2015.2160p.UHD.BluRay.REMUX.HDR10.HEVC.TrueHD.7.1.Atmos-X", "dv"),
                             ("Quiet.Bay.2015.2160p.UHD.BluRay.REMUX.HDR10.DV.HEVC.TrueHD.7.1-X", "atmos")):
            kind, states = match_detail(NAS, parse_release(silent), cand_name=silent)
            self.assertEqual((kind, unconfirmed(states)), ("exact", [attr]), silent)

    def test_known_sdr_never_matches_hdr(self):
        hdr = parse_release("Quiet Bay (2015) [1080p WEB-DL HDR x264 AAC 2.0].mkv")
        silent = parse_release("Quiet.Bay.2015.1080p.WEB-DL.x264.AAC2.0-X")
        self.assertIsNone(match_detail(hdr, silent, evidence={"hdr": "none"})[0], "evidence says SDR")
        self.assertEqual(unconfirmed(match_detail(hdr, silent)[1]), ["hdr"], "the name alone says nothing")

    def test_edition_like_specials_must_match(self):
        imax = parse_release("Quiet Bay (2015) {edition-IMAX} [1080p BluRay x264 DTS 5.1].mkv")
        self.assertIsNone(match(imax, parse_release("Quiet.Bay.2015.Extended.1080p.BluRay.x264.DTS-X"), None, None),
                          "a name that states another cut is no match")
        self.assertIsNone(match(imax, parse_release("Quiet.Bay.2015.Theatrical.1080p.BluRay.x264.DTS-X"), None, None))
        self.assertIsNone(match(NAS, parse_release(SAME.format("X").replace("2015.", "2015.Extended.")), None, None),
                          "a cut the NAS file lacks is no match")
        self.assertEqual(match(imax, parse_release("Quiet.Bay.2015.IMAX.1080p.BluRay.x264.DTS.5.1-X"), None, None),
                         "exact")

    def test_a_name_silent_on_the_edition_is_unknown_never_refused(self):
        # The hub's P1 (12-22): edition must match, with the same states as the floor.
        imax = parse_release("Quiet Bay (2015) {edition-IMAX} [1080p BluRay x264 DTS 5.1].mkv")
        kind, states = match_detail(imax, parse_release("Quiet.Bay.2015.1080p.BluRay.x264.DTS.5.1-X"))
        self.assertEqual((kind, unconfirmed(states), tier(states)), ("exact", ["edition"], 2))
        kind, states = match_detail(imax, parse_release("Quiet.Bay.2015.IMAX.1080p.BluRay.x264.DTS.5.1-X"))
        self.assertEqual((kind, states.get("edition")), ("exact", "stated"))
        theatrical = parse_release("Quiet.Bay.2015.Theatrical.1080p.BluRay.x264.DTS.5.1-X")
        self.assertEqual(match(parse_release("Quiet Bay (2015) [1080p BluRay x264 DTS 5.1].mkv"), theatrical, None, None),
                         "exact", "Theatrical is the film with no edition")

    def test_audio_language_must_match(self):
        english = replace(NAS, languages=("en",))           # Plex: the default audio stream is English
        dub = parse_release(SAME.format("X").replace("2015.", "2015.FRENCH."))
        self.assertIsNone(match(english, dub, None, None), "a dub without the NAS file's language")
        kind, states = match_detail(english, parse_release(SAME.format("X")))
        self.assertEqual((kind, "language" in states), ("exact", False), "an untagged name is the usual English")
        kind, states = match_detail(english, parse_release(SAME.format("X").replace("2015.", "2015.MULTi.")))
        self.assertEqual((kind, states.get("language")), ("exact", "inferred"))
        french = replace(NAS, languages=("fr",))
        self.assertEqual(match_detail(french, dub)[1].get("language"), "stated")
        kind, states = match_detail(french, parse_release(SAME.format("X")))
        self.assertEqual((kind, unconfirmed(states)), ("exact", ["language"]), "silent: unknown, ranks lower")
        kind, states = match_detail(NAS, dub)
        self.assertEqual((kind, unconfirmed(states)), ("exact", ["language"]),
                         "the NAS file's language unknown: a tagged dub may be one, so it ranks lower")

    def test_the_frame_rate_class_must_match(self):
        for high in (SAME.format("X").replace("Atmos", "Atmos.60fps"), SAME.format("X").replace("2160p", "2160p.HFR")):
            self.assertIsNone(match(NAS, parse_release(high), None, None, cand_name=high), high)
        native = "Quiet Bay (2015) [2160p WEB-DL HDR10 HEVC DDP 5.1 60fps]-GRP.mkv"
        self.assertEqual(plain(native, "Quiet.Bay.2015.2160p.WEB-DL.HDR10.HEVC.DDP5.1.60fps-GRP"), "exact")
        kind, states = match_detail(parse_release(native), parse_release("Quiet.Bay.2015.2160p.WEB-DL.HDR10.HEVC.DDP5.1-GRP"),
                                    cand_name="Quiet.Bay.2015.2160p.WEB-DL.HDR10.HEVC.DDP5.1-GRP")
        self.assertEqual((kind, unconfirmed(states)), ("exact", ["fps"]),
                         "a 60fps file's link with no fps word: unknown, never refused (the hub's A33)")
        made = "Quiet Bay (2015) {edition-60 FPS} [2160p UHD BluRay HEVC 10bit TrueHD 7.1 Atmos AI-Enhanced RIFE 60fps]-GRP.mkv"
        self.assertIsNone(plain(made, "Quiet.Bay.2015.2160p.UHD.BluRay.HEVC.TrueHD.7.1.Atmos.24fps-GRP"),
                          "a download, not made here: the regular release is not its own (the hub, 12-22)")
        self.assertEqual(plain(made, "Quiet.Bay.2015.2160p.UHD.BluRay.HEVC.TrueHD.7.1.Atmos.60fps-GRP"), "exact")
        rated = [cand(SAME.format("GRP").replace("Atmos", "Atmos.60fps"), "high", 900, 1),
                 cand(SAME.format("GRP"), "regular", 5, 1)]
        self.assertEqual([c.infohash for c in rank(NAS, None, rated)], ["regular"], "rank reads the names")

    def test_tv_titles_drop_a_trailing_year_and_season_words(self):
        # The hub's A35: a pack's name carries the show's year and season words after its title.
        nas = replace(parse_release(EX_EP), year=2016)
        for name in ("Example.Show.2016.S01.1080p.WEB-DL.DDP5.1.H.264-GRP",
                     "Example Show (2016) Season 1 1080p WEB-DL DDP5.1 H.264-GRP",
                     "Example.Show.S01-S03.1080p.WEB-DL.DDP5.1.H.264-GRP",
                     "Example Show Seasons 1 and 2 1080p WEB-DL DDP5.1 H.264-GRP",
                     "Example.Show.Complete.Series.1080p.WEB-DL.DDP5.1.H.264-GRP",
                     "Example Show Complete 1080p WEB-DL DDP5.1 H.264-GRP"):
            self.assertIsNotNone(match_detail(nas, parse_release(name), cand_name=name)[0], name)
        other = "Example.Show.Returns.S01.1080p.WEB-DL.DDP5.1.H.264-GRP"
        self.assertIsNone(match_detail(nas, parse_release(other), cand_name=other)[0], "another show's title")

    def test_a_tv_title_ends_where_its_season_words_begin(self):
        nas = replace(parse_release(EX_EP), year=2016)
        for name in ("Example Show - Season 1 - Mp4 x264 AC3 1080p", "Example Show Season 1 2 3 - somebody", "Example Show Season 1. somebody",
                     "Example Show - Season 1 (Complete) - Mp4 x264 AC3 1080p", "Example Show (Season 01) SomeStudio",
                     "Example Show (2016) English SERVICE Season 1 Complete 1080p WEB DL x264 AAC", "[AbC] Example Show Season 1 [1080p;WEB-DL x264]"):
            wanted = "English" not in name                      # words before the season are the title's
            self.assertEqual(match_detail(nas, parse_release(name), cand_name=name)[0] is not None, wanted, name)
        for name in ("Example Show Returns - Season 1 - Mp4 x264 AC3 1080p", "The Example Show Show Seasons 1-5 Complete",
                     "Example Show (1985) - Season 1 - Mp4 x264 AC3 1080p", "Season 1 Example Show 1080p WEB-DL",
                     "Example Show Redemption Season 1 1080p WEB-DL", "Example Show Redemption S01 1080p WEB-DL", "Example Show: Origins Seasons 1-2 1080p WEB-DL"):
            self.assertIsNone(match_detail(nas, parse_release(name), cand_name=name)[0], name)

    def test_a_tv_year_on_both_sides_must_agree(self):
        nas = replace(parse_release(EX_EP), year=2016)
        old = "Example.Show.1985.S01.1080p.WEB-DL.DDP5.1.H.264-GRP"
        self.assertIsNone(match_detail(nas, parse_release(old), cand_name=old)[0], "the 1985 show")
        same = "Example.Show.2016.S01.1080p.WEB-DL.DDP5.1.H.264-GRP"
        self.assertIsNotNone(match_detail(nas, parse_release(same), cand_name=same)[0], "the 2016 show")
        self.assertIsNone(match_detail(replace(nas, year=None), parse_release(old), cand_name=old)[0],
                          "the NAS name's own (2016) counts when the .nfo has no year")

    def test_a_releases_own_show_id_confirms_or_refuses_its_identity(self):
        twin = replace(parse_release(EX_EP), year=2016, shared_title=True, show_ids=("imdb:tt0000001", "tvdb:100001"))
        plain = "Example.Show.S01.1080p.WEB-DL.DDP5.1.H.264-GRP"
        kind, states = match_detail(twin, parse_release(plain), cand_name=plain, evidence={"tvdb": "100001"})
        self.assertEqual((kind is not None, states.get("identity")), (True, "evidenced"))
        self.assertIsNone(match_detail(twin, parse_release(plain), cand_name=plain, evidence={"imdb": "tt0000002"})[0],
                          "its own .nfo names another show")
        kind, states = match_detail(replace(twin, show_ids=()), parse_release(plain), cand_name=plain,
                                    evidence={"tvdb": "100001"})
        self.assertEqual(states.get("identity"), "unknown", "the show's own ids unknown: nothing to compare")
        dated = "Example.Show.2016.S01.1080p.WEB-DL.DDP5.1.H.264-GRP"
        self.assertIsNone(match_detail(twin, parse_release(dated), cand_name=dated, evidence={"tvdb": "100002"})[0],
                          "years agree, but its own .nfo names another show")

    def test_a_yearless_tv_match_is_unknown_identity_when_the_title_is_shared(self):
        nas = replace(parse_release(EX_EP), year=2016)
        plain = "Example.Show.S01.1080p.WEB-DL.DDP5.1.H.264-GRP"
        kind, states = match_detail(nas, parse_release(plain), cand_name=plain)
        self.assertEqual((kind is not None, "identity" in states), (True, False), "TVDB knows one show: by title")
        for twin in (replace(nas, shared_title=True), replace(nas, shared_title=None)):
            kind, states = match_detail(twin, parse_release(plain), cand_name=plain)
            self.assertEqual((kind is not None, unconfirmed(states)[-1:]), (True, ["identity"]),
                             "kept, ranked lower, never confirmed; not looked up yet counts as shared")
            kind, states = match_detail(twin, parse_release(plain), cand_name=plain, evidence={"year": "2016"})
            self.assertEqual(states.get("identity"), "evidenced", "a year in the release's .nfo or mediainfo")
            self.assertIsNone(match_detail(twin, parse_release(plain), cand_name=plain, evidence={"year": "1985"})[0])
        bare = replace(parse_release("Example Show - S01E01 - Pilot [WEBDL-1080p][EAC3 5.1][h264]-GRP.mkv"),
                       shared_title=True)
        dated = "Example.Show.2016.S01.1080p.WEB-DL.DDP5.1.H.264-GRP"
        self.assertEqual(match_detail(bare, parse_release(dated), cand_name=dated)[1].get("identity"), "unknown",
                         "the NAS side has no year either way round")
        dated_nas = replace(nas, shared_title=True)
        self.assertNotIn("identity", match_detail(dated_nas, parse_release(dated), cand_name=dated)[1],
                         "both years agree: known")

    def test_a_stream_header_proves_hdr_by_the_one_rule_but_never_hdr10_plus(self):
        # The hub's A39: Torrents' header facts, read with step 1's stream_hdr (A34).
        silent = "Quiet.Bay.2015.2160p.WEB-DL.HEVC.DDP5.1-GRP"
        hdr10 = parse_release("Quiet.Bay.2015.2160p.WEB-DL.HDR10.HEVC.DDP5.1-GRP")
        p81 = {"transfer": "smpte2084", "dv_profile": "8", "dv_compat": "1"}
        kind, states = match_detail(hdr10, parse_release(silent), cand_name=silent, evidence=p81)
        self.assertEqual(states.get("hdr"), "evidenced")
        self.assertIsNotNone(kind)
        plus = replace(hdr10, hdr="HDR10+")
        kind, states = match_detail(plus, parse_release(silent), cand_name=silent, evidence=p81)
        self.assertEqual((kind is not None, states.get("hdr")), (True, "unknown"),
                         "a header can't show HDR10+: unknown against an HDR10+ copy, never refused")
        for ev in ({"transfer": "bt709", "dv_profile": "none"}, {"dv_profile": "5", "dv_compat": "0"},
                   {"transfer": "bt709", "dv_profile": "8", "dv_compat": "1"}):
            self.assertIsNone(match_detail(hdr10, parse_release(silent), cand_name=silent, evidence=ev)[0], ev)
        # The DV fields only take proof away (the hub, 12-22): with no transfer read, P8.1 is unknown,
        # never refused on the missing fact.
        kind, states = match_detail(hdr10, parse_release(silent), cand_name=silent,
                                    evidence={"dv_profile": "8", "dv_compat": "1"})
        self.assertEqual((kind is not None, states.get("hdr")), (True, "unknown"))

    def test_language_evidence_settles_the_must_match_language(self):
        french = replace(NAS, languages=("fr",))
        silent = parse_release(SAME.format("X"))
        kind, states = match_detail(french, silent, evidence={"language": "fr,en"})
        self.assertEqual((kind, states.get("language")), ("exact", "evidenced"))
        self.assertIsNone(match_detail(french, silent, evidence={"language": "en"})[0], "evidence of English only")

    def test_the_nas_files_measured_frame_rate_sets_its_class(self):
        # The hub's A33: 47 fps or more measured is high, with no fps word in the name.
        fifty = replace(NAS, fps="50.000", scan="progressive")
        kind, states = match_detail(fifty, parse_release(SAME.format("X")), cand_name=SAME.format("X"))
        self.assertEqual((kind, unconfirmed(states)), ("exact", ["fps"]), "no fps word: unknown, ranks lower")
        high = SAME.format("X").replace("Atmos", "Atmos.50fps")
        self.assertEqual(match_detail(fifty, parse_release(high), cand_name=high)[1].get("fps"), "stated")
        self.assertIsNone(match_detail(fifty, parse_release(SAME.format("X")), cand_name=SAME.format("X"),
                                       evidence={"fps": "23.976"})[0], "evidence says regular: no match")
        film = replace(NAS, fps="23.976", scan="progressive")
        self.assertIsNone(match(film, parse_release(high), None, None, cand_name=high))
        self.assertIsNone(match_detail(film, parse_release(SAME.format("X")), cand_name=SAME.format("X"),
                                       evidence={"fps": "59.940"})[0], "evidence says high: no match")
        kind, states = match_detail(film, parse_release(SAME.format("X")), cand_name=SAME.format("X"))
        self.assertEqual((kind, "fps" in states), ("exact", False), "regular against regular, as now")
        made = replace(parse_release("Quiet Bay (2015) {edition-60 FPS} [2160p UHD BluRay HEVC 10bit TrueHD 7.1 Atmos "
                                     "AI-Enhanced RIFE 60fps]-GRP.mkv"), fps="59.940")
        regular = "Quiet.Bay.2015.2160p.UHD.BluRay.HEVC.TrueHD.7.1.Atmos.24fps-GRP"
        self.assertEqual(match(made, parse_release(regular), None, None, stand_in=True, cand_name=regular), "stand-in",
                         "made here: its original is regular, whatever it measures")
        self.assertIsNone(match(made, parse_release(regular), None, None, cand_name=regular), "a download matches its own class")

    def test_an_interlaced_side_leaves_the_frame_rate_class_unknown(self):
        # The hub's A38: an interlaced stream's rate does not say whether its motion is film or video.
        interlaced = replace(NAS, fps="25.000", scan="interlaced")
        high = SAME.format("X").replace("Atmos", "Atmos.50fps")
        kind, states = match_detail(interlaced, parse_release(high), cand_name=high)
        self.assertEqual((kind, unconfirmed(states)), ("exact", ["fps"]))
        film = replace(NAS, fps="23.976", scan="progressive")
        tv = SAME.format("X").replace("2160p", "1080i")
        self.assertEqual(unconfirmed(match_detail(film, parse_release(tv), cand_name=tv)[1])[-1:], ["fps"])
        kind, states = match_detail(film, parse_release(SAME.format("X")), cand_name=SAME.format("X"),
                                    evidence={"fps": "50.000", "scan": "MBAFF"})
        self.assertEqual((kind, states.get("fps")), ("exact", "unknown"), "evidence of interlacing: unknown")

    def test_dv_counts_as_an_hdr10_base_from_a_uhd_bluray_or_a_stated_profile(self):
        floor = "Quiet Bay (2015) [2160p WEB-DL HDR10 HEVC AAC 5.1]-GRP.mkv"
        for name, want in (
                ("Quiet.Bay.2015.2160p.UHD.BluRay.REMUX.DV.HEVC.TrueHD.7.1-OTHER", "better"),
                ("Quiet.Bay.2015.2160p.UHD.BluRay.DV.x265.DDP.5.1-OTHER", "better"),
                ("Quiet.Bay.2015.2160p.DSNP.WEB-DL.DV.HEVC.DDP5.1-OTHER", "better"),     # HDR unconfirmed, below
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
        streaming = "Quiet.Bay.2015.2160p.DSNP.WEB-DL.DV.HEVC.DDP5.1-OTHER"     # often Profile 5
        states = match_detail(parse_release(floor), parse_release(streaming), cand_name=streaming)[1]
        self.assertEqual(states["hdr"], "unknown", "streaming DV alone: no HDR10 base until evidence says")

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
        self.assertIsNone(match(NAS, parse_release(SAME.format("GRP").replace("2015", "2017")), None, None))

    def test_a_nas_web_needs_web_dl_and_a_candidate_web_may_be_one(self):
        web = parse_release("Quiet Bay (2015) [1080p WEB x264 AAC 2.0].mkv")
        self.assertEqual(match(web, parse_release("Quiet.Bay.2015.1080p.WEB.x264.AAC2.0-X"), None, None), "exact")
        self.assertIsNone(match(web, parse_release("Quiet.Bay.2015.1080p.WEBRip.x264.AAC2.0-X"), None, None))
        self.assertEqual(match(web, parse_release("Quiet.Bay.2015.1080p.WEB-DL.x264.AAC2.0-X"), None, None),
                         "better")
        webdl = parse_release("Quiet Bay (2015) [1080p WEB-DL x264 AAC 2.0].mkv")
        self.assertEqual(match(webdl, parse_release("Quiet.Bay.2015.1080p.WEB.x264.AAC2.0-X"), None, None), "exact")

    def test_a_candidate_silent_on_a_feature_the_nas_has_is_unconfirmed(self):
        nas = parse_release("Quiet Bay (2015) [1080p BluRay x264 DTS 5.1].mkv")
        kind, states = match_detail(nas, parse_release("Quiet.Bay.2015.1080p.BluRay.x264.DTS-OTHER"))
        self.assertEqual((kind, unconfirmed(states)), ("exact", ["channels"]))   # ("DTS-X" reads as DTS:X)


GB = 1000 ** 3


def detail(nas, name, **kw):
    return match_detail(parse_release(nas), parse_release(name), cand_name=name, **kw)


class Detail(unittest.TestCase):
    """W1 Task 17, the owner's ruling: an unknown is never worse."""
    WEB = "Quiet Bay (2015) [2160p WEB-DL HDR10 HEVC DDP 5.1 Atmos]-GRP.mkv"

    def test_the_constants(self):
        self.assertEqual(FLOOR_ATTRS, ("resolution", "source", "hdr", "dv", "audio", "channels", "atmos"))
        self.assertEqual(STATES, ("stated", "evidenced", "inferred", "unknown"))
        self.assertEqual((BITRATE_FLOOR, LEARN_MIN), (0.5, 3))

    def test_an_unknown_floor_attribute_is_unconfirmed_not_refused(self):
        kind, states = detail(self.WEB, "Quiet.Bay.2015.2160p.WEB-DL.HDR10.HEVC.DDP5.1-OTHER")
        self.assertEqual(kind, "exact")
        self.assertEqual(states, {"resolution": "stated", "source": "stated", "hdr": "stated", "audio": "stated",
                                  "channels": "stated", "atmos": "unknown"}, "only what the NAS file has")
        self.assertEqual(unconfirmed(states), ["atmos"])

    def test_atmos_the_nas_file_lacks_is_better(self):
        nas = "Quiet Bay (2015) [1080p BluRay x264 DTS 5.1]-GRP.mkv"
        self.assertEqual(detail(nas, "Quiet.Bay.2015.1080p.BluRay.x264.DTS.5.1.Atmos-OTHER")[0], "better")
        self.assertEqual(detail(nas, "Quiet.Bay.2015.1080p.BluRay.x264.DTS.5.1-OTHER")[0], "exact")

    def test_a_name_that_says_sdr_is_refused_against_hdr(self):
        self.assertIsNone(detail(self.WEB, "Quiet.Bay.2015.2160p.WEB-DL.SDR.HEVC.DDP5.1.Atmos-OTHER")[0],
                          "SDR stated is known SDR: worse than HDR10")

    def test_a_stated_worse_value_is_still_refused(self):
        self.assertIsNone(detail(self.WEB, "Quiet.Bay.2015.1080p.WEB-DL.HDR10.HEVC.DDP5.1.Atmos-OTHER")[0])

    def test_uhd_bluray_dv_infers_an_hdr10_base(self):
        kind, states = detail(self.WEB, "Quiet.Bay.2015.2160p.UHD.BluRay.DV.HEVC.DDP5.1.Atmos-OTHER")
        self.assertEqual((kind, states["hdr"]), ("better", "inferred"))

    def test_dv_profile_8_infers_hdr10_and_profile_5_none(self):
        kind, states = detail(self.WEB, "Quiet.Bay.2015.2160p.WEB-DL.DV.P8.HEVC.DDP5.1.Atmos-OTHER")
        self.assertEqual((kind, states["hdr"]), ("better", "inferred"))
        self.assertIsNone(detail(self.WEB, "Quiet.Bay.2015.2160p.WEB-DL.DV.P5.HEVC.DDP5.1.Atmos-OTHER")[0],
                          "an inferred none is a value: worse")

    def test_dv_with_hdr_in_the_name_states_both(self):
        nas = "Quiet Bay (2015) [2160p WEB-DL HDR10 DV HEVC DDP 5.1]-GRP.mkv"
        kind, states = detail(nas, "Quiet.Bay.2015.2160p.WEB-DL.DV.HDR10.HEVC.DDP5.1-OTHER")
        self.assertEqual((kind, states["hdr"], states["dv"]), ("exact", "stated", "stated"))

    def test_streaming_dv_alone_leaves_hdr_unknown(self):
        kind, states = detail(self.WEB, "Quiet.Bay.2015.2160p.DSNP.WEB-DL.DV.HEVC.DDP5.1.Atmos-OTHER")
        self.assertEqual((kind, unconfirmed(states)), ("better", ["hdr"]))

    def test_evidence_fills_an_unknown(self):
        name = "Quiet.Bay.2015.2160p.WEB-DL.HDR10.HEVC.DDP5.1-OTHER"
        kind, states = detail(self.WEB, name, evidence={"atmos": "true"})
        self.assertEqual((kind, states["atmos"], unconfirmed(states)), ("exact", "evidenced", []))
        self.assertIsNone(detail(self.WEB, name, evidence={"atmos": "false"})[0], "evidence of worse refuses")
        stated = detail(self.WEB, "Quiet.Bay.2015.2160p.WEB-DL.HDR10.HEVC.DDP5.1.Atmos-OTHER",
                        evidence={"atmos": "false"})[1]
        self.assertEqual(stated["atmos"], "stated", "a stated value is never overridden")

    def test_a_learned_rule_infers_after_three_agreeing_findings(self):
        name = "Quiet.Bay.2015.2160p.WEB-DL.HDR10.HEVC.DDP5.1-OTHER"
        key = learned_key("OTHER", "WEB-DL", "atmos")
        for table, want in (({key: {"true": 3}}, "inferred"), ({key: {"true": 2}}, "unknown"),
                            ({key: {"true": 3, "false": 1}}, "unknown"), ({}, "unknown")):
            self.assertEqual(detail(self.WEB, name, learned=table)[1]["atmos"], want, table)
        other = learned_key("ELSE", "WEB-DL", "atmos")
        self.assertEqual(detail(self.WEB, name, learned={other: {"true": 9}})[1]["atmos"], "unknown",
                         "another group's rule says nothing")

    def test_under_half_the_size_is_worse(self):
        same = SAME.format("OTHER")
        self.assertIsNone(match(NAS, parse_release(same), 40 * GB, 19.9 * GB))
        self.assertEqual(match(NAS, parse_release(same), 40 * GB, 20 * GB), "exact")
        self.assertEqual(match(NAS, parse_release(same), None, 1), "exact", "an unknown size checks nothing")

    def test_the_size_floor_skips_different_covers_and_stand_ins(self):
        ep = parse_release("Example Show (2019) - S01E01 [1080p WEB-DL x264 AAC 2.0].mkv")
        pack = parse_release("Example.Show.2019.S01.1080p.WEB-DL.x264.AAC2.0-X")
        self.assertIsNotNone(match(ep, pack, 10 * GB, 1 * GB), "a season pack against one episode: no size check")
        same_ep = parse_release("Example.Show.2019.S01E01.1080p.WEB-DL.x264.AAC2.0-X")
        self.assertIsNone(match(ep, same_ep, 2 * GB, 0.5 * GB), "the same episode: checked")
        master = parse_release("Quiet Bay (2015) [1080p BluRay x264 DTS 5.1]-GRP HDR10 DV upscaled.mkv")
        self.assertEqual(match(master, parse_release("Quiet.Bay.2015.1080p.BluRay.x264.DTS.5.1-OTHER"), 90 * GB,
                               1 * GB, stand_in=True), "stand-in", "a master's size says nothing")

    def test_a_merged_cut_compares_bitrate_with_the_episodes_runtimes_summed(self):
        # The hub's P3 (12-22): a film cut merged from a season's episodes, against that season's
        # per-episode set. The cut is in a TV parse's form here (title with the year): how a merged
        # cut's name parses is the hub's open question.
        cut = replace(parse_release("Example Show 2019 [1080p WEB-DL x264 AAC 2.0]-GRP HDR10 DV upscaled.mkv"),
                      title="Example Show 2019", year=None)
        pack = parse_release("Example.Show.2019.S01.1080p.WEB-DL.x264.AAC2.0-X")
        hour = 3600
        self.assertIsNone(match_detail(cut, pack, stand_in=True, nas_size=10 * GB, cand_size=6 * GB,
                                       nas_runtime=4 * hour, cand_runtime=5 * hour)[0],
                          "6 GB over 5 h is 0.48 of 10 GB over 4 h: worse, though 6 GB is over half of 10")
        self.assertEqual(match_detail(cut, pack, stand_in=True, nas_size=10 * GB, cand_size=4.5 * GB,
                                      nas_runtime=4 * hour, cand_runtime=2 * hour)[0], "stand-in",
                         "4.5 GB over 2 h is 0.9 of its bitrate, though under half its size")
        self.assertEqual(match_detail(cut, pack, stand_in=True, nas_size=10 * GB, cand_size=1 * GB)[0], "stand-in",
                         "a runtime unknown: no check")
        # Torrents' all-files header probe (12-22): "runtime" is the release's own runtime, every
        # episode file's duration summed; it stands in for cand_runtime when no caller gives one.
        self.assertIsNone(match_detail(cut, pack, stand_in=True, nas_size=10 * GB, cand_size=6 * GB,
                                       nas_runtime=4 * hour, evidence={"runtime": str(5 * hour)})[0])
        self.assertEqual(match_detail(cut, pack, stand_in=True, nas_size=10 * GB, cand_size=6 * GB, nas_runtime=4 * hour,
                                      evidence={"duration": str(5 * hour)})[0], "stand-in",
                         "one file's duration is not the release's runtime")

    def test_a_master_with_a_known_source_compares_against_that_source(self):
        master = parse_release("Quiet Bay (2015) [1080p BluRay x264 DTS 5.1]-GRP HDR10 DV upscaled.mkv")
        small = parse_release("Quiet.Bay.2015.1080p.BluRay.x264.DTS.5.1-OTHER")
        self.assertIsNone(match_detail(master, small, stand_in=True, nas_size=90 * GB, cand_size=4 * GB,
                                       source_size=10 * GB)[0], "under half its source's size")
        self.assertEqual(match_detail(master, small, stand_in=True, nas_size=90 * GB, cand_size=6 * GB,
                                      source_size=10 * GB)[0], "stand-in")

    def test_rank_keeps_only_live_links(self):
        # The hub's P2 (12-22): the Alive rule is 2 seeders, or 1 seen on a second tracker.
        one = cand(SAME.format("AAA"), "one", 1, None)
        seen_twice = replace(cand(SAME.format("AAA"), "twice", 1, None), confirmed=2)
        two = cand(SAME.format("AAA"), "two", 2, None)
        self.assertEqual([c.infohash for c in rank(NAS, None, [one, seen_twice, two])], ["two", "twice"])
        self.assertEqual([c.infohash for c in rank(NAS, None, [one, two], floor=False)], ["two", "one"],
                         "the weakest-link search ranks dead links too")

    def test_within_a_tier_links_under_5_seeders_go_last(self):
        few = cand(SAME.format("GRP"), "few-same-group", 4, None)
        many = cand(SAME.format("OTHER"), "many", 5, None)
        self.assertEqual([c.infohash for c in rank(NAS, None, [few, many])], ["many", "few-same-group"])
        unknown = cand(SAME.format("OTHER").replace(".Atmos", ""), "unconfirmed", 900, None)
        self.assertEqual([c.infohash for c in rank(NAS, None, [unknown, few])], ["few-same-group", "unconfirmed"],
                         "the tier comes first")

    def test_rank_puts_confirmed_before_inferred_before_unconfirmed(self):
        cands = [cand("Quiet.Bay.2015.2160p.WEB-DL.HDR10.HEVC.DDP5.1-OTHER", "unconfirmed", 90, 30 * GB),
                 cand("Quiet.Bay.2015.2160p.WEB-DL.HDR10.HEVC.DDP5.1-LRN", "inferred", 50, 30 * GB),
                 cand("Quiet.Bay.2015.2160p.WEB-DL.HDR10.HEVC.DDP5.1.Atmos-OTHER", "stated", 5, 30 * GB)]
        learned = {learned_key("LRN", "WEB-DL", "atmos"): {"true": 3}}
        got = rank(parse_release(self.WEB), 20 * GB, cands, learned=learned)
        self.assertEqual([c.infohash for c in got], ["stated", "inferred", "unconfirmed"])
        evidence = {"unconfirmed": {"atmos": "true"}}
        got = rank(parse_release(self.WEB), 20 * GB, cands, learned=learned,
                   evidence_of=lambda c: evidence.get(c.infohash))
        self.assertEqual([c.infohash for c in got], ["unconfirmed", "stated", "inferred"],
                         "evidenced counts as stated; then seeders")

    def test_rank_keeps_same_size_first(self):
        cands = [cand("Quiet.Bay.2015.2160p.WEB-DL.HDR10.HEVC.DDP5.1.Atmos-OTHER", "stated", 90, 30 * GB),
                 cand("Quiet.Bay.2015.2160p.WEB-DL.HDR10.HEVC.DDP5.1-GRP", "same-size", 5, 20 * GB)]
        self.assertEqual([c.infohash for c in rank(parse_release(self.WEB), 20 * GB, cands)], ["same-size", "stated"])

    def test_an_unconfirmed_exact_never_hides_a_confirmed_better(self):
        cands = [cand("Quiet.Bay.2015.2160p.WEB-DL.HDR10.HEVC.DDP5.1-OTHER", "unconfirmed-exact", 9, 30 * GB),
                 cand("Quiet.Bay.2015.2160p.UHD.BluRay.HDR10.HEVC.DDP5.1.Atmos-OTHER", "better", 5, 30 * GB)]
        self.assertEqual({c.infohash for c in rank(parse_release(self.WEB), 20 * GB, cands)},
                         {"unconfirmed-exact", "better"})


class Refused(unittest.TestCase):
    """What a refusal names, for the search job's log line: never read by a decision."""
    NAS = "Example.Film.2017.1080p.BluRay.REMUX.HDR.HEVC.DTS-HD.MA.5.1-GRP"

    def why(self, name, nas=NAS, **kw):
        kind, states = detail(nas, name, **kw)
        self.assertIsNone(kind, name)
        return states["refused"]

    def test_each_refusal_names_the_first_thing_that_was_worse(self):
        for name, want in (("Other.Film.2017.1080p.BluRay.REMUX.HDR.HEVC.DTS-HD.MA.5.1-AAA", "title"),
                           ("Example.Film.1999.1080p.BluRay.REMUX.HDR.HEVC.DTS-HD.MA.5.1-AAA", "year"),
                           ("Example.Film.2017.Extended.1080p.BluRay.REMUX.HDR.HEVC.DTS-HD.MA.5.1-AAA", "edition"),
                           ("Example.Film.2017.HFR.1080p.BluRay.REMUX.HDR.HEVC.DTS-HD.MA.5.1-AAA", "fps"),
                           ("Example.Film.2017.720p.BluRay.REMUX.HDR.HEVC.DTS-HD.MA.5.1-AAA", "resolution"),
                           ("Example.Film.2017.1080p.WEB-DL.HDR.HEVC.DTS-HD.MA.5.1-AAA", "source"),
                           ("Example.Film.2017.1080p.BluRay.REMUX.SDR.HEVC.DTS-HD.MA.5.1-AAA", "hdr"),
                           ("Example.Film.2017.1080p.BluRay.REMUX.HDR.HEVC.AC3.2.0-AAA", "audio")):
            self.assertEqual(self.why(name), want, name)

    def test_a_file_under_half_the_size_names_its_size(self):
        self.assertEqual(self.why(self.NAS, nas_size=1000, cand_size=499), "size")

    def test_a_match_names_no_refusal(self):
        kind, states = detail(self.NAS, self.NAS)
        self.assertEqual((kind, "refused" in states), ("exact", False))


class Rank(unittest.TestCase):
    def test_rank_orders_size_then_group_then_exact_then_seeders_and_puts_better_last(self):
        cands = [cand(SAME.format("BBB"), "exact", 50, 3000),
                 cand(SAME.format("GRP"), "group", 5, 2000),
                 cand(SAME.format("AAA"), "size", 5, 1000),
                 cand("Quiet.Bay.2015.2160p.UHD.BluRay.REMUX.HDR10+.DV.HEVC.TrueHD.7.1.Atmos-CCC", "better", 99, 4000),
                 cand("Quiet.Bay.2015.1080p.BluRay.x264-DDD", "worse", 100, 1000)]
        self.assertEqual([c.infohash for c in rank(NAS, 1000, cands)], ["size", "group", "exact", "better"])

    def test_better_is_kept_when_no_exact_exists(self):
        cands = [cand("Quiet.Bay.2015.2160p.UHD.BluRay.REMUX.HDR10+.DV.HEVC.TrueHD.7.1.Atmos-CCC", "better", 9, 4000)]
        self.assertEqual([c.infohash for c in rank(NAS, 1000, cands)], ["better"])

    def test_duplicates_by_infohash_keep_the_most_seeders(self):
        cands = [cand(SAME.format("AAA"), "h1", 3, 5000), cand(SAME.format("AAA"), "h1", 7, 5000)]
        got = rank(NAS, 1000, cands)
        self.assertEqual([(c.infohash, c.seeders) for c in got], [("h1", 7)])

    def test_rank_counts_a_rounded_size_within_its_tolerance_as_the_same_size(self):
        other = cand(SAME.format("BBB"), "other", 10, 5000)
        self.assertEqual([c.infohash for c in rank(NAS, 1000, [other, cand(SAME.format("AAA"), "near", 5, 1050, 50)])],
                         ["near", "other"])
        self.assertEqual([c.infohash for c in rank(NAS, 1000, [other, cand(SAME.format("AAA"), "near", 5, 1050, 49)])],
                         ["other", "near"])

    def test_an_unknown_size_is_never_the_same_size(self):
        a = cand(SAME.format("AAA"), "a", 5, None)
        b = cand(SAME.format("BBB"), "b", 9, 3000)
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
                ("Quiet.Bay.2015.1080p.BluRay.x264.TrueHD.7.1-OTHER", "stand-in"),        # Atmos unconfirmed
                ("Quiet.Bay.2015.1080p.BluRay.x264-OTHER", "stand-in")):                  # audio unconfirmed
            self.assertEqual(stand_in(master, name), want, name)
        silent = "Quiet.Bay.2015.1080p.BluRay.x264-OTHER"
        states = match_detail(parse_release(master), parse_release(silent), stand_in=True, cand_name=silent)[1]
        self.assertEqual(unconfirmed(states), ["audio", "channels", "atmos"])

    def test_stand_in_keeps_the_edition_but_not_what_was_made_here(self):
        sixty = "Quiet Bay (2015) {edition-60 FPS} [1080p BluRay x264 DTS 5.1 RIFE 60fps]-GRP HDR10 DV upscaled.mkv"
        self.assertEqual(stand_in(sixty, "Quiet.Bay.2015.1080p.BluRay.x264.DTS.5.1-OTHER"), "stand-in")
        imax = "Quiet Bay (2015) {edition-IMAX} [1080p BluRay x264 DTS 5.1 AI-Enhanced]-GRP HDR10 DV upscaled.mkv"
        self.assertEqual(stand_in(imax, "Quiet.Bay.2015.IMAX.1080p.BluRay.x264.DTS.5.1-OTHER"), "stand-in")
        self.assertIsNone(stand_in(imax, "Quiet.Bay.2015.Extended.1080p.BluRay.x264.DTS.5.1-OTHER"))
        self.assertEqual(stand_in(imax, "Quiet.Bay.2015.1080p.BluRay.x264.DTS.5.1-OTHER"), "stand-in",
                         "silent on the edition: unknown, never refused (the hub's P1)")
        # Every special besides the made-here ones and REPACK/PROPER is edition-like, so the edition
        # rule is what requires them; a new special has to be placed in one group or the other.
        self.assertEqual(set(SPECIALS_ORDER) - set(SPECIAL_CUTS) - set(SPECIAL_LABELS) - set(LOCAL_SPECIALS), {"REPACK", "PROPER"})

    def test_a_stand_in_is_never_a_high_frame_rate_release(self):
        made = "Quiet Bay (2015) {edition-60 FPS} [1080p BluRay x264 DTS 5.1 RIFE 60fps]-GRP HDR10 DV upscaled.mkv"
        for master in (made, "Quiet Bay (2015) [1080p BluRay x264 DTS 5.1]-GRP HDR10 DV upscaled.mkv"):
            self.assertEqual(stand_in(master, "Quiet.Bay.2015.1080p.BluRay.x264.DTS.5.1-OTHER"), "stand-in")
            for high in ("Quiet.Bay.2015.1080p.BluRay.x264.DTS.5.1.60fps-OTHER",
                         "Quiet.Bay.2015.1080p.HFR.BluRay.x264.DTS.5.1-OTHER",
                         "Quiet.Bay.2015.1080p.BluRay.x264.DTS.5.1.50.FPS-OTHER"):
                self.assertIsNone(stand_in(master, high), high)
        cands = [cand("Quiet.Bay.2015.1080p.HFR.BluRay.x264.DTS.5.1-OTHER", "hfr", 900, 9000),
                 cand("Quiet.Bay.2015.1080p.BluRay.x264.DTS.5.1-OTHER", "regular", 5, 9000)]
        self.assertEqual([c.infohash for c in rank(parse_release(made), None, cands, stand_in=True)], ["regular"])
        native = "Quiet Bay (2015) [1080p BluRay x264 DTS 5.1 60fps]-GRP HDR10 DV upscaled.mkv"   # the original's 60fps
        self.assertEqual(stand_in(native, "Quiet.Bay.2015.1080p.BluRay.x264.DTS.5.1.60fps-OTHER"), "stand-in")
        self.assertEqual(stand_in(native, "Quiet.Bay.2015.1080p.BluRay.x264.DTS.5.1-OTHER"), "stand-in",
                         "no fps word against a high original: unknown (the hub's A33)")

    def test_stand_in_with_no_bracket_takes_any_release_of_the_film(self):
        master = "Quiet Bay (2015) HDR10 DV upscaled.mkv"
        for name in ("Quiet.Bay.2015.720p.WEBRip.x264.AAC-GRP", "Quiet.Bay.2015.480p.DVDRip.XviD-GRP",
                     "Quiet.Bay.2015.2160p.UHD.BluRay.REMUX.HDR10.DV.HEVC.TrueHD.7.1.Atmos-OTHER"):
            self.assertEqual(stand_in(master, name), "stand-in", name)
        for name in ("Quiet.Bay.2017.1080p.BluRay.x264-GRP", "Quiet.Harbor.2015.1080p.BluRay.x264-GRP",
                     "Quiet.Bay.2015.Extended.1080p.BluRay.x264-GRP"):
            self.assertIsNone(stand_in(master, name), name)

    def test_stand_in_rank_prefers_the_group_then_the_highest_ranked(self):
        master = parse_release("Quiet Bay (2015) [1080p BluRay x264 DTS 5.1]-GRP.mkv")
        cands = [cand("Quiet.Bay.2015.1080p.BluRay.x264.DTS.5.1-AAA", "bluray-1080", 50, 9000),
                 cand("Quiet.Bay.2015.1080p.BluRay.REMUX.AVC.DTS-HD.MA.7.1-BBB", "remux", 5, 9000),
                 cand("Quiet.Bay.2015.1080p.BluRay.x264.DTS.5.1-GRP", "group", 5, 9000),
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
