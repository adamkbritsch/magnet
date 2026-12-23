"""The per-minute floor for a season (the hub, 12-22): a merged cut on the NAS against per-episode sets, and
per-episode seasons once both runtimes are known. A set's rate is its size over its own summed runtime; the
NAS side's is its size over the episodes' listed total, never a cut's own runtime (made-up titles only)."""
import unittest
from dataclasses import replace
from types import SimpleNamespace

from automatic.nfo import check, search
from automatic.nfo.doc import Episode, Link, MadeFrom, Quality, Season, ShowDoc
from automatic.nfo.evidence import format_states, parse_states
from automatic.nfo.match import (BITRATE_FLOOR, FLOOR_ATTRS, RUNTIME_SPREAD, STATE_ATTRS, SeasonFloor, match_detail,
                                 rank, tier)
from automatic.nfo.release import parse_release
from automatic.nfo.types import Candidate

GB, HOUR = 1000 ** 3, 3600
CUT_FILE = "Season 1/E01 - Example Show S01 Film Cut - The Long Road v2 2160p.mkv"
EP_FILE = "Season 1/Example Show (2019) - S01E0{0} - Part {0} [WEBDL-2160p][HDR10][EAC3 5.1][h265]-GRP.mkv"
PACK = "Example.Show.S01.2160p.WEB-DL.HDR.DDP5.1.H.265-{}"
MULTI = "Example.Show.S01-S03.2160p.WEB-DL.HDR.DDP5.1.H.265-OTHER"
CUT = SeasonFloor(size=30 * GB, runtime=8 * HOUR, cut=True)       # 8 episodes listed at an hour each
NAS_CUT = replace(parse_release(CUT_FILE.rsplit("/", 1)[-1]), title="Example Show")
NAS_EP = replace(parse_release(EP_FILE.format(1).rsplit("/", 1)[-1]), title="Example Show")


def detail(size, runtime=None, season=CUT, name=PACK.format("OTHER"), nas=NAS_CUT, files=None):
    """match_detail for one candidate; runtime is the release's own, summed over its files (the probe's), and
    files its file list ([name, size], as its metadata read keeps it)."""
    return match_detail(nas, parse_release(name), cand_name=name, cand_size=size, season=season, cand_files=files,
                        evidence={"runtime": str(runtime)} if runtime else None)


def pack_files(e01=2_250_000_000, e02=3_000_000_000):
    """A season pack's file list against NAS episodes of 3 GB (E01) and 4 GB (E02): an episode the NAS lacks,
    its text file and its sample beside them."""
    d = "Example.Show.S01.2160p.WEB-DL-OTHER/"
    return [[d + "Example.Show.S01E01.2160p.WEB-DL-OTHER.mkv", e01], [d + "Example.Show.S01E02.2160p.WEB-DL-OTHER.mkv", e02],
            [d + "Example.Show.S01E03.2160p.WEB-DL-OTHER.mkv", 1_000_000_000], [d + "Example.Show.S01E01.nfo", 6000],
            [d + "Sample/Example.Show.S01E01.sample.mkv", 60_000_000]]


TWO = (("S01E01", 3 * GB), ("S01E02", 4 * GB))


def cand(name, infohash, seeders, size):
    return Candidate(name, infohash, "magnet:?xt=urn:btih:" + infohash, seeders, 0, size, None, "site", 0)


def listed(*rows):
    """W6's EpisodeList as Lists.get gives it: Listed rows with key, season, runtime (minutes) and kind."""
    return SimpleNamespace(episodes=tuple(SimpleNamespace(key=k, season=int(k[1:3]), runtime=r, kind="regular")
                                          for k, r in rows))


EIGHT = listed(*[(f"S01E0{n}", 60) for n in range(1, 9)])


def show(*eps, title="Example Show (2019)"):
    """A show doc as the writer leaves it: the season folder in each file, no release name (Automatic, 12-22)."""
    return ShowDoc(title=title, seasons=[Season(number=1, episodes=list(eps))])


def cut_doc():
    """A season that is one merged cut on the NAS, seated as its first episode, the rest listed but not here."""
    return show(Episode(key="S01E01", file=CUT_FILE, size=30 * GB),
                *[Episode(key=f"S01E0{n}", on_nas=False) for n in range(2, 9)])


class CutFloor(unittest.TestCase):
    def test_a_set_below_the_floor_is_no_match_for_a_merged_cut(self):
        self.assertIsNone(detail(12 * GB, 8 * HOUR)[0], "12 GB over 8 h is 0.4 of 30 GB over the listed 8 h")
        self.assertIsNotNone(detail(18 * GB, 8 * HOUR)[0], "0.6 of it")

    def test_the_set_runs_on_its_own_summed_runtime(self):
        self.assertIsNone(detail(18 * GB, 12 * HOUR)[0], "18 GB over its own 12 h is 0.4 of the cut's rate")

    def test_a_probed_runtime_that_clears_it_is_evidence(self):
        self.assertEqual(detail(18 * GB, 8 * HOUR)[1]["bitrate"], "evidenced")

    def test_a_set_of_three_quarters_the_cuts_size_passes_on_size_alone(self):
        self.assertEqual(RUNTIME_SPREAD * BITRATE_FLOOR, 0.75)
        kind, states = detail(22.5 * GB, season=SeasonFloor(30 * GB, None, True))
        self.assertIsNotNone(kind)
        self.assertNotIn("bitrate", states, "no set runs past 1.5x the listed total (the hub's ruling)")

    def test_an_unknown_listed_total_ranks_the_set_lower(self):
        unlisted = SeasonFloor(30 * GB, None, True)
        kind, states = detail(18 * GB, 8 * HOUR, season=unlisted)
        self.assertIsNotNone(kind, "an unknown is never worse")
        self.assertEqual((states["bitrate"], tier(states)), ("unknown", 2))
        small, big = cand(PACK.format("AAA"), "a" * 40, 50, 18 * GB), cand(PACK.format("BBB"), "b" * 40, 5, 24 * GB)
        self.assertEqual([c.infohash for c in rank(NAS_CUT, None, [small, big], season=unlisted)],
                         ["b" * 40, "a" * 40])

    def test_the_listed_total_refuses_an_unprobed_set_but_never_clears_it(self):
        # the hub (12-22): a set of the cut's season holds the same episodes, so under half the cut's size it is
        # under the floor; from half to 0.75x its rate waits on its own runtime, which may run to 1.5x the total
        kind, states = detail(12 * GB)
        self.assertEqual((kind, states["refused"]), (None, "bitrate"))
        kind, states = detail(18 * GB)
        self.assertIsNotNone(kind)
        self.assertEqual((states["bitrate"], tier(states)), ("unknown", 2))
        self.assertNotIn("bitrate", detail(22.5 * GB)[1], "0.75x passes on size")

    def test_a_set_at_six_tenths_passes_probed_up_to_its_threshold(self):
        # 18 GB of a 30 GB cut clears half its rate up to 1.2x the listed 8 h: 9.6 h
        kind, states = detail(18 * GB, int(9.5 * HOUR))
        self.assertIsNotNone(kind)
        self.assertEqual(states["bitrate"], "evidenced")
        self.assertIsNone(detail(18 * GB, int(9.7 * HOUR))[0], "probed just over it")

    def test_a_multi_season_pack_never_passes_on_size(self):
        self.assertEqual(detail(60 * GB, name=MULTI)[1].get("bitrate"), "unknown", "its size is three seasons'")
        self.assertIsNotNone(detail(60 * GB, 24 * HOUR, name=MULTI)[0])
        self.assertIsNone(detail(40 * GB, 24 * HOUR, name=MULTI)[0], "1.67 GB/h under half of 3.75 GB/h")

    def test_a_set_of_unknown_size_is_unknown(self):
        self.assertEqual(detail(None)[1]["bitrate"], "unknown")


class PerEpisodeSeason(unittest.TestCase):
    SEASON = SeasonFloor(size=30 * GB, runtime=8 * HOUR, cut=False)
    UNLISTED = SeasonFloor(size=7 * GB, runtime=None, cut=False, files=TWO)

    def test_a_pack_under_half_the_seasons_rate_is_no_match(self):
        self.assertIsNone(detail(12 * GB, 8 * HOUR, season=self.SEASON, nas=NAS_EP)[0])
        self.assertIsNotNone(detail(18 * GB, 8 * HOUR, season=self.SEASON, nas=NAS_EP)[0])

    def test_without_both_runtimes_or_its_files_the_floor_is_unknown(self):
        for season, runtime in ((self.SEASON, None), (self.UNLISTED, 8 * HOUR)):
            kind, states = detail(1 * GB, runtime, season=season, nas=NAS_EP)
            self.assertIsNotNone(kind, "an unknown is never worse")
            self.assertEqual((states["bitrate"], tier(states)), ("unknown", 2))

    def test_a_pack_passes_file_by_file_at_three_quarters_of_each_nas_episode(self):
        # the hub (12-22): the merged cut's shortcut, episode by episode; coverage is checked apart
        kind, states = detail(6 * GB, season=self.UNLISTED, nas=NAS_EP, files=pack_files())
        self.assertIsNotNone(kind)
        self.assertNotIn("bitrate", states)

    def test_one_file_under_three_quarters_leaves_it_unknown_not_refused(self):
        kind, states = detail(6 * GB, season=self.UNLISTED, nas=NAS_EP, files=pack_files(e02=2_900_000_000))
        self.assertIsNotNone(kind)
        self.assertEqual(states["bitrate"], "unknown")

    def test_files_holding_no_nas_episode_decide_nothing(self):
        files = [["X/Example.Show.S01E05.2160p.WEB-DL-OTHER.mkv", 9 * GB]]
        self.assertEqual(detail(9 * GB, season=self.UNLISTED, nas=NAS_EP, files=files)[1]["bitrate"], "unknown")


class States(unittest.TestCase):
    def test_bitrate_is_a_state_not_a_floor_attribute(self):
        self.assertNotIn("bitrate", FLOOR_ATTRS)
        self.assertIn("bitrate", STATE_ATTRS)
        self.assertEqual(parse_states("bitrate:unknown, atmos:stated"), {"bitrate": "unknown", "atmos": "stated"})
        self.assertEqual(format_states({"bitrate": "unknown", "atmos": "stated"}), "atmos:stated, bitrate:unknown")

    def test_check_shares_matchs_runtime_spread(self):
        self.assertIs(check.RUNTIME_SPREAD, RUNTIME_SPREAD)


class SeasonUnit(unittest.TestCase):
    def test_a_merged_cut_gives_its_size_and_the_seasons_listed_total(self):
        got = search._unit(cut_doc(), "S01", "season", None, listed=EIGHT)
        self.assertEqual(got[6], SeasonFloor(30 * GB, 8 * HOUR, True))
        self.assertIsNone(got[1], "a season's per-file size checks stay off")

    def test_with_no_list_or_a_runtime_missing_the_listed_total_is_unknown(self):
        self.assertEqual(search._unit(cut_doc(), "S01", "season", None)[6], SeasonFloor(30 * GB, None, True))
        partial = listed(*[(f"S01E0{n}", None if n == 5 else 60) for n in range(1, 9)])
        self.assertIsNone(search._unit(cut_doc(), "S01", "season", None, listed=partial)[6].runtime)

    def test_a_per_episode_season_sums_its_own_files_and_leaves_masters_out(self):
        master = Episode(key="S01E03", file="Season 1/Example Show S01E03 [2160p] HDR10 DV upscaled.mkv", size=40 * GB,
                         made_from=MadeFrom(release="Example.Show.S01E03.1080p.WEB-DL.DDP5.1.H.264-GRP", by="x"))
        doc = show(Episode(key="S01E01", file=EP_FILE.format(1), size=3 * GB),
                   Episode(key="S01E02", file=EP_FILE.format(2), size=4 * GB), master,
                   Episode(key="S01E04", on_nas=False))
        self.assertEqual(search._unit(doc, "S01", "season", None, listed=EIGHT)[6],
                         SeasonFloor(7 * GB, 2 * HOUR, False, TWO))

    def test_a_single_episode_file_is_not_a_merged_cut(self):
        doc = show(Episode(key="S01E01", file=EP_FILE.format(1), size=3 * GB), Episode(key="S01E02", on_nas=False))
        self.assertEqual(search._unit(doc, "S01", "season", None, listed=EIGHT)[6],
                         SeasonFloor(3 * GB, HOUR, False, (("S01E01", 3 * GB),)))

    def test_arc_cuts_in_a_per_episode_season_leave_its_listed_total_unknown(self):
        # Automatic (12-22): arc cuts, several a season, are seated at one key each by their folder number, yet
        # each holds several episodes; one episode's runtime against an arc's bytes would refuse good sets
        doc = show(Episode(key="S01E01", file="Season 1/01 The Long Arc Film Cut 2160p.mkv", size=12 * GB),
                   Episode(key="S01E02", file="Season 1/02 The Far Shore Film Cut 2160p.mkv", size=9 * GB),
                   Episode(key="S01E03", file=EP_FILE.format(3), size=3 * GB))
        self.assertEqual(search._unit(doc, "S01", "season", None, listed=EIGHT)[6],
                         SeasonFloor(24 * GB, None, False, (("S01E03", 3 * GB),)), "only E03 compares file by file")

    def test_an_episode_unit_has_no_season_floor(self):
        doc = show(Episode(key="S01E01", file=EP_FILE.format(1), size=3 * GB))
        self.assertIsNone(search._unit(doc, "S01E01", "episode", None, listed=EIGHT)[6])


class ShowTitle(unittest.TestCase):
    """A TV unit's title is the show's, not its file's path (Automatic, 12-22): the writer keeps the season
    folder in an episode's file, and Plex gives no release name."""

    def test_an_episode_file_in_its_season_folder_matches(self):
        doc = show(Episode(key="S01E01", file=EP_FILE.format(1), size=3 * GB))
        for unit, kind, name in (("S01E01", "episode", "Example.Show.S01E01.2160p.WEB-DL.HDR.DDP5.1.H.265-OTHER"),
                                 ("S01", "season", PACK.format("OTHER"))):
            nas = search._unit(doc, unit, kind, None)[0]
            self.assertIsNotNone(match_detail(nas, parse_release(name), cand_name=name)[0], unit)

    def test_a_merged_cuts_season_matches_a_season_pack(self):
        nas = search._unit(cut_doc(), "S01", "season", None)[0]
        self.assertIsNotNone(match_detail(nas, parse_release(PACK.format("OTHER")), cand_name=PACK.format("OTHER"))[0])


class DeleteGate(unittest.TestCase):
    """link_unknowns: an undecided cut floor holds a delete (deletes are strict) and asks for no text read."""

    def gate(self, size, lst=None, gating=True):
        doc = cut_doc()
        ln = Link(id="L1", kind="season-pack", covers="S01", status="alive", infohash="a" * 40,
                  name=PACK.format("OTHER"), size=size, quality=Quality(fps="23.976", language="en"))
        doc.links = [ln]
        return check.link_unknowns(doc, ln, gating=gating, listed=lst)

    def test_an_unknown_cut_floor_holds_the_delete_gate(self):
        self.assertIn("bitrate", self.gate(18 * GB))

    def test_it_is_no_text_reads_business(self):
        self.assertNotIn("bitrate", self.gate(18 * GB, gating=False), "only a probe's runtime settles it")

    def test_a_floor_cleared_on_size_holds_nothing(self):
        self.assertNotIn("bitrate", self.gate(24 * GB))

    def test_an_unprobed_set_under_three_quarters_holds_with_the_listed_total_known(self):
        self.assertIn("bitrate", self.gate(18 * GB, EIGHT))

    def test_a_per_episode_season_gates_on_the_packs_files(self):
        doc = show(Episode(key="S01E01", file=EP_FILE.format(1), size=3 * GB),
                   Episode(key="S01E02", file=EP_FILE.format(2), size=4 * GB))
        ln = Link(id="L1", kind="season-pack", covers="S01", status="alive", infohash="a" * 40,
                  name=PACK.format("OTHER"), size=6 * GB, quality=Quality(fps="23.976", language="en"))
        doc.links = [ln]
        self.assertIn("bitrate", check.link_unknowns(doc, ln, gating=True), "its files not read yet")
        self.assertNotIn("bitrate", check.link_unknowns(doc, ln, gating=True, files=pack_files()))

    def test_a_link_that_matches_nothing_is_never_the_empty_answer_of_a_proved_one(self):
        doc = show(Episode(key="S01E01", file=EP_FILE.format(1), size=3 * GB))
        ln = Link(id="L1", kind="season-pack", covers="S01", status="alive", infohash="a" * 40, size=3 * GB,
                  name="Example.Show.S01.720p.WEB-DL.DDP5.1.H.264-OTHER", quality=Quality(fps="23.976", language="en"))
        doc.links = [ln]
        self.assertIn("match", check.link_unknowns(doc, ln, gating=True, files=[["a.mkv", 3 * GB + 1]]))
        self.assertNotIn("match", check.link_unknowns(doc, ln), "no text would settle it")
        ln.name = PACK.format("OTHER")
        self.assertNotIn("match", check.link_unknowns(doc, ln, gating=True))


class NamelessSeason(unittest.TestCase):
    """A file whose own name says no season stands where its entry does; judged as a film, every link was refused."""

    def kind(self, key, unit, kind, file, name):
        doc = show(Episode(key=key, file=file, size=30 * GB))
        got = search._unit(doc, unit, kind, None)
        return got[0], match_detail(got[0], parse_release(name), cand_name=name)[0]

    def test_a_seasons_merged_cut(self):
        nas, kind = self.kind("S01E01", "S01", "season", "Season 1/E01 - Example Show Hardcover Edition Film Cut v2 2160p.mkv",
                              PACK.format("OTHER"))
        self.assertEqual((nas.season, nas.episodes), (1, ()))
        self.assertIsNotNone(kind)

    def test_a_plain_episode(self):
        nas, kind = self.kind("S01E03-E04", "S01E03-E04", "episode", "Season 1/E03 - Example Show 2160p.mkv",
                              "Example.Show.S01E03E04.2160p.WEB-DL.HDR.DDP5.1.H.265-OTHER")
        self.assertEqual((nas.season, nas.episodes), (1, (3, 4)))
        self.assertIsNotNone(kind)

    def test_a_daily_episode(self):
        nas, kind = self.kind("2019-04-05", "2019-04-05", "episode", "Season 1/Example Show 2160p.mkv",
                              "Example.Show.2019.04.05.2160p.WEB-DL.HDR.DDP5.1.H.265-OTHER")
        self.assertEqual(nas.air_date, "2019-04-05")
        self.assertIsNotNone(kind)

    def test_a_master_whose_source_nobody_knows(self):
        doc = show(Episode(key="S01E01", file="Season 1/E01 - Example Show 2160p HDR10 DV upscaled.mkv", size=30 * GB,
                           made_from=MadeFrom(by="visionary")))
        for unit, kind in (("S01", "season"), ("S01E01", "episode")):
            got = search._unit(doc, unit, kind, None)
            self.assertEqual((got[0].season, got[5]), (1, True), unit)

    def test_a_name_that_says_its_season_is_left_alone(self):
        nas, _ = self.kind("S01E01", "S01", "season", EP_FILE.format(1), PACK.format("OTHER"))
        self.assertEqual((nas.season, nas.episodes), (1, (1,)))


class TwoListedAsOne(unittest.TestCase):
    def test_a_file_holding_two_listed_episodes_under_one_key_counts_both(self):
        doc = show(Episode(key="S01E01", file=EP_FILE.format(1), size=3 * GB), Episode(key="S01E02", file=EP_FILE.format(2), size=4 * GB))
        floor = lambda *rows: search._season_floor_of(doc.seasons[0], listed(*rows)).runtime
        self.assertEqual(floor(("S01E01", 60), ("S01E02", 60)), 2 * HOUR)
        self.assertEqual(floor(("S01E01", 60), ("S01E02", 60), ("S01E02", 60)), 3 * HOUR)
        self.assertIsNone(floor(("S01E01", 60), ("S01E02", 60), ("S01E02", None)))


if __name__ == "__main__":
    unittest.main()
