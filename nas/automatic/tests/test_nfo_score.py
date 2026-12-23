"""W4 Task 9: a link's odds of still being downloadable, and the re-download score (I2)."""
import math
import unittest
from unittest import mock

from automatic.nfo import score
from automatic.nfo.score import dep_key, link_odds, redownload, score_movie, score_show
from automatic.nfo.types import Check, ScoredLink


def chk(seeders, day=0, confirmed=None, trackers=3):
    """A scrape check; `day` orders them (higher is newer)."""
    if confirmed is None:
        confirmed = trackers if seeders else 0
    return Check("2026-12-%02dT00:00:00+00:00" % (day + 1), seeders, 0, 0, trackers, "scrape", confirmed)


def newest_first(*seeders):
    return [chk(s, day=len(seeders) - i) for i, s in enumerate(seeders)]


def sl(id, covers, odds, dep):
    return ScoredLink(id, frozenset(covers), odds, dep)


EIGHT = round(1 - math.exp(-1), 4)          # 0.6321


class OddsTest(unittest.TestCase):
    def test_odds_follow_seeders_on_log_scale(self):
        self.assertAlmostEqual(link_odds([chk(8)], 3, None), EIGHT, places=4)
        self.assertEqual(link_odds([chk(40)], 3, None), 0.99)                 # 1 - exp(-5) = 0.9933, capped

    def test_zero_or_not_alive_gives_005(self):
        self.assertEqual(link_odds([chk(0)], 3, None), 0.05)
        self.assertEqual(link_odds([chk(1, confirmed=1)], 3, None), 0.05)    # a lone 1 is not alive
        self.assertEqual(link_odds([], 0, None), 0.05)

    def test_falling_trend_needs_three_checks(self):
        self.assertAlmostEqual(link_odds(newest_first(10, 30, 40), 3, None), (1 - math.exp(-10 / 8)) * 0.7, places=6)
        self.assertAlmostEqual(link_odds(newest_first(5, 40), 3, None), 1 - math.exp(-5 / 8), places=6)

    def test_one_tracker_and_page_gone_factors(self):
        self.assertAlmostEqual(link_odds([chk(8)], 1, False), (1 - math.exp(-1)) * 0.85 * 0.9, places=6)
        self.assertAlmostEqual(link_odds([chk(8)], 2, None), 1 - math.exp(-1), places=6)   # None: unknown, no factor


class RedownloadTest(unittest.TestCase):
    def test_uncovered_unit_gives_zero(self):
        self.assertEqual(redownload(["S01E01", "S01E02"], [sl("a", ["S01E01"], 0.99, "g:a")], "seed"), 0)
        self.assertEqual(redownload([], [sl("a", ["S01E01"], 0.99, "g:a")], "seed"), 0)

    def test_single_link_score_is_its_odds(self):
        self.assertEqual(redownload(["v"], [sl("a", ["v"], EIGHT, "g:a")], "seed"), 63)

    def test_shared_group_scores_lower_than_independent(self):
        same = [sl(f"l{i}", ["v"], 0.5, "g:grp") for i in range(5)]
        apart = [sl(f"l{i}", ["v"], 0.5, f"g:grp{i}") for i in range(5)]
        self.assertEqual(redownload(["v"], same, "seed"), 73)
        self.assertEqual(redownload(["v"], apart, "seed"), 97)

    def test_the_parts_of_one_link_live_and_die_together(self):
        def part(id, covers, odds, of, dep="g:a"):
            return ScoredLink(id, frozenset(covers), odds, dep, of)
        parts = [part("a", ["x", "y"], 0.4, "a"), part("a=", ["x"], 0.8, "a")]
        self.assertEqual(redownload(["x"], parts, "seed"), 80, "the surer part, no more")
        self.assertEqual(redownload(["x", "y"], parts, "seed"), 40, "the weaker part, no less")
        both = parts + [sl("b", ["y"], 0.8, "g:b")]
        self.assertEqual(redownload(["x", "y"], both, "seed"), 72)          # 0.4 + 0.4 x 0.8
        with mock.patch.object(score, "EXACT_MAX_LINKS", 0):
            self.assertAlmostEqual(redownload(["x", "y"], both, "seed"), 72, delta=1)

    def test_exact_and_monte_carlo_agree_within_one_point(self):
        units = [f"S01E{e:02d}" for e in range(1, 7)]
        links = [sl(f"l{i}", [units[i % 6], units[(i + 1) % 6]], 0.35 + 0.05 * i, f"g:{i % 4}") for i in range(12)]
        exact = score._exact(units, links)
        drawn = score._monte_carlo(units, links, "seed")
        self.assertLessEqual(abs(round(exact * 100) - round(drawn * 100)), 1)
        self.assertEqual(redownload(units, links, "seed"), round(exact * 100))   # 12 links: exact

    def test_monte_carlo_is_stable_for_a_seed(self):
        units = [f"S01E{e:02d}" for e in range(1, 8)]
        links = [sl(f"l{i}", [units[i % 7]], 0.4 + 0.04 * i, f"s:{i % 5}") for i in range(14)]
        self.assertEqual(redownload(units, links, "show-1"), redownload(units, links, "show-1"))
        self.assertEqual(score._monte_carlo(units, links, "show-1"), score._monte_carlo(units, links, "show-1"))


def link(id, seeders, **kw):
    d = {"id": id, "checks": [chk(seeders)], "trackers_answering": 3, "page_alive": None,
         "group": None, "size": None, "infohash": id * 40}
    d.update(kw)
    return d


class ScoreTest(unittest.TestCase):
    def test_dep_key(self):
        self.assertEqual(dep_key("GRP", 100, "ab"), "g:grp")
        self.assertEqual(dep_key(None, 100, "ab"), "s:100")
        self.assertEqual(dep_key("", None, "ab"), "h:ab")

    def test_show_score_is_every_episode_and_seasons_are_split(self):
        units = [{"key": "S01E01", "season": 1, "covered_by": ["a"]}, {"key": "S01E02", "season": 1, "covered_by": ["a"]},
                 {"key": "S02E01", "season": 2, "covered_by": ["b"]}, {"key": "S02E02", "season": 2, "covered_by": []}]
        links = [link("a", 8, group="ONE"), link("b", 40, group="TWO")]
        self.assertEqual(score_show(units, links, "show"), {"show": 0, "seasons": {1: 63, 2: 0}})
        units[3]["covered_by"] = ["b"]
        self.assertEqual(score_show(units, links, "show"), {"show": round(EIGHT * 0.99 * 100), "seasons": {1: 63, 2: 99}})

    def test_movie_summary_is_lowest_version(self):
        versions = [{"key": "1080p", "covered_by": ["a"]}, {"key": "2160p", "covered_by": ["b"]}]
        out = score_movie(versions, [link("a", 8), link("b", 40)], "movie")
        self.assertEqual(out, {"1080p": 63, "2160p": 99, "summary": 63})


if __name__ == "__main__":
    unittest.main()
