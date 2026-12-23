"""The keep bars and the last-legs reading: one place answers whether a unit is on its last legs (the arrivals design)."""
import unittest
from types import SimpleNamespace

from automatic.nfo import bars
from automatic.nfo.types import Check


def chk(seeders, confirmed=0, day=1):
    return Check(f"2026-12-{day:02d}T00:00:00+00:00", seeders, 0, 0, 3, "scrape", confirmed)


def link(*checks, status="alive"):
    return SimpleNamespace(status=status, checks=list(checks))


def history(*seeders):
    """A link's kept checks, newest first: the seeders in the order given."""
    return link(*(chk(s, day=len(seeders) - i) for i, s in enumerate(seeders)))


class BarTest(unittest.TestCase):
    def test_the_three_bars(self):
        self.assertEqual(bars.bar("movie"), 90)
        self.assertEqual(bars.bar("season"), 95)
        self.assertEqual(bars.bar("episode"), 97)

    def test_no_other_kind_has_a_bar(self):
        with self.assertRaises(KeyError):
            bars.bar("episode-pack")


class AliveTest(unittest.TestCase):
    def test_a_status_says_so_without_checks(self):
        self.assertTrue(bars.link_alive(link(status="alive")))
        self.assertFalse(bars.link_alive(link(status="no-seeders")))

    def test_the_newest_check_decides(self):
        self.assertTrue(bars.link_alive(link(chk(2), status="unchecked")))     # two seeders: alive
        self.assertTrue(bars.link_alive(link(chk(1, confirmed=2), status="no-seeders")))   # one on two trackers
        self.assertFalse(bars.link_alive(link(chk(1), status="unchecked")))    # a lone one is not alive
        self.assertFalse(bars.link_alive(link(chk(0), status="alive")))        # the history says dead now


class FadingTest(unittest.TestCase):
    def test_more_than_half_gone_over_the_kept_checks(self):
        self.assertTrue(bars.fading(history(4, 9, 14, 20)))
        self.assertFalse(bars.fading(history(11, 12, 16, 20)))                 # less than half

    def test_fewer_than_two_checks_never_fade(self):
        self.assertFalse(bars.fading(history(20)))
        self.assertFalse(bars.fading(link()))

    def test_from_at_least_two_down(self):
        self.assertFalse(bars.fading(history(1, 0)))                           # one seeder is already a lone one

    def test_only_the_kept_checks_count(self):
        self.assertFalse(bars.fading(history(*([2] * 8) + [0])))               # the old 2 is past the window


class WordTest(unittest.TestCase):
    def test_words(self):
        self.assertEqual(bars.word([]), bars.NONE)
        self.assertEqual(bars.word([link(chk(0))]), bars.NONE)
        self.assertEqual(bars.word([link(chk(6))]), bars.ONE_LEFT)
        self.assertEqual(bars.word([link(chk(6)), history(4, 9, 12, 20)]), bars.FADING)
        self.assertEqual(bars.word([link(chk(6)), link(chk(9))]), bars.STRONG)


class LastLegsTest(unittest.TestCase):
    def test_under_the_bar_is_last_legs(self):
        links = [link(chk(6)), link(chk(9))]
        self.assertEqual(bars.last_legs(links, "movie", 89), (True, bars.STRONG))
        self.assertEqual(bars.last_legs(links, "movie", 90), (False, bars.STRONG))

    def test_one_link_left_is_last_legs(self):
        self.assertEqual(bars.last_legs([link(chk(6))], "season", 100), (True, bars.ONE_LEFT))

    def test_fading_is_last_legs(self):
        self.assertEqual(bars.last_legs([link(chk(6)), history(4, 9, 18, 30)], "episode", 99), (True, bars.FADING))

    def test_a_healthy_unit_is_not_offered(self):
        self.assertEqual(bars.last_legs([link(chk(6)), link(chk(9))], "season", 96), (False, bars.STRONG))

    def test_an_unscored_unit_only_decays_by_its_links(self):
        self.assertEqual(bars.last_legs([link(chk(6)), link(chk(9))], "season", None), (False, bars.STRONG))
        self.assertEqual(bars.last_legs([link(chk(6)), history(5, 10, 20)], "season", None), (True, bars.FADING))

    def test_no_link_is_not_last_legs(self):
        self.assertEqual(bars.last_legs([link(chk(0))], "movie", 0), (False, bars.NONE))


if __name__ == "__main__":
    unittest.main()