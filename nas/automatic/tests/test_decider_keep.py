"""How much a title would be missed: the numbers of the spec, on made-up titles."""
import unittest

from automatic.decider.facts import Title, Unit
from automatic.decider.keep import WEIGHTS, offload_value, plays_part, score

NOW, DAY = 1_800_000_000, 86400
MONTH = 365.25 / 12


def ago(months):
    return NOW - months * MONTH * DAY


def title(kind="movie", plays=(), added=30, last=None, best=False, **kw):
    """plays: how many months ago each was finished, the newest first."""
    last = last if last is not None else plays[0] if plays else None
    kw = {"collections": (), "stars": 3.0, "times": len(plays), **kw}
    return Title(guid="plex://x/1", kind=kind, title="Example Film", year=2019, genres=("Drama",), minutes=100, folder="/queue/Disk1/movies-automated/x",
                 pool=True, bytes=10 ** 9, seasons=None, added=ago(added), tags=(), finished=tuple(map(ago, plays)),
                 last=None if last is None else ago(last), units={"a.mkv": Unit(95, 10 ** 9, (), False, True, best)}, **kw)


class Plays(unittest.TestCase):
    def test_watched_once_two_years_ago(self):
        self.assertAlmostEqual(plays_part([24]), 0.12, places=2)

    def test_watched_four_times(self):
        self.assertAlmostEqual(plays_part([1, 6, 24, 36]), 0.86, places=2)

    def test_never(self):
        self.assertEqual(plays_part([]), 0)

    def test_a_show_seen_once_is_worth_a_film_seen_once(self):
        self.assertAlmostEqual(plays_part([24] * 62, first=62, of=62), plays_part([24]))
        self.assertLess(plays_part([24, 24], first=2, of=8), plays_part([24]) / 3, "two episodes of eight")
        self.assertGreater(plays_part([1] * 62 + [24] * 62, first=62, of=62), 0.6, "and once more last month")


class Score(unittest.TestCase):
    def points(self, *args, **kw):
        roles, back = kw.pop("roles", {}), kw.pop("back", {})
        return score(title(*args, **kw), NOW, roles, back).points

    def test_the_weights(self):
        self.assertEqual(sum(w for w in WEIGHTS.values() if w > 0), 100)
        self.assertEqual(sum(w for name, w in WEIGHTS.items() if w > 0 and name != "a show's life"), 90)

    def test_never_played(self):
        # its stars alone are 0.3 x 5; a film is scaled from 90
        self.assertEqual([self.points(added=months) for months in (5, 7, 23, 25)], [round(p / 0.9) for p in (11.5, 6.5, 6.5, 2.5)])

    def test_a_film_reaches_100_without_a_shows_part(self):
        every = dict(plays=[0] * 30, others=2, collections=("X",), best=True, stars=5.0)
        # everything but "wanted", which a played film can't have
        self.assertEqual(self.points(**every, roles={"X": "leaning"}, back={"plex://x/1": NOW}), round(80 / 0.9))
        self.assertEqual(self.points("show", **every, again=True, episodes=(1, 1), roles={"X": "leaning"}, back={"plex://x/1": NOW}), 90)

    def test_given_up_early(self):
        tried = dict(added=30, last=7, stars=3.0)
        self.assertEqual(self.points(**tried, reached=0.19), 0, "never under 0")
        full = self.points(**tried, others=2)
        self.assertEqual(full - self.points(**tried, others=2, reached=0.19), full, "all it had")
        self.assertEqual(self.points(**tried, others=2, reached=0.2), full, "far enough to count as tried")
        self.assertEqual(self.points(**{**tried, "last": 5}, others=2, reached=0.1), full, "not long enough ago")

    def test_a_show_given_up_early(self):
        some = dict(plays=[7], episodes=(1, 10), others=2)
        self.assertLess(self.points("show", **some), self.points("show", **{**some, "episodes": (2, 10)}))

    def test_how_many_people(self):
        base = self.points("show", plays=[30])
        self.assertEqual([self.points("show", plays=[30], others=n) - base for n in (0, 1, 2, 5)], [0, 2, 5, 5])
        self.assertEqual(self.points("show", last=30, others=1), self.points("show", last=30), "one person, and it isn't the owner")

    def test_what_a_collection_says(self):
        points = lambda **roles: self.points("show", plays=[1], collections=("X", "Y"), roles=roles)
        neutral = points()
        self.assertEqual((points(X="leaning") - neutral, points(X="friendly") - neutral), (15, -8))
        self.assertEqual((points(X="leaning", Y="friendly"), points(X="set")), (points(X="leaning"), neutral), "the strongest role")

    def test_a_shows_life(self):
        seen = lambda last, **kw: self.points("show", plays=[last], **{"episodes": (10, 10), "others": 5, **kw})
        self.assertAlmostEqual(seen(3, again=True) - seen(3), 10, delta=1)
        self.assertLess(seen(13), seen(13, episodes=(9, 10)), "finished and untouched for a year")
        self.assertEqual(seen(11), seen(11, episodes=(9, 10)), "not for a year yet")

    def test_the_owners_stars(self):
        self.assertEqual([self.points("show", plays=[1], stars=s) - self.points("show", plays=[1], stars=None) for s in (5.0, 4.0, 3.5, 2.0, 0.5)], [3, 3, 0, -4, -4])

    def test_the_owner_brought_it_back_before(self):
        base = self.points("show", plays=[1])
        self.assertEqual([self.points("show", plays=[1], back={"plex://x/1": ago(months)}) - base for months in (0, 24, 48)], [10, 5, 2])

    def test_it_stays_between_0_and_100_and_names_three_reasons(self):
        s = score(title(plays=[1, 2], others=3, collections=("Quiet Ones",), best=True, stars=5.0), NOW, {"Quiet Ones": "leaning"}, {})
        self.assertTrue(0 <= s.points <= 100)
        self.assertEqual(s.reasons, ("played 2 times", 'in "Quiet Ones"', "4 people played it"))
        self.assertEqual(score(title(added=25, stars=None), NOW).reasons, ("never played",), "no stars are no reason")
        self.assertEqual(score(title(last=9, reached=0.05), NOW).reasons, ("stopped early",))


class Value(unittest.TestCase):
    def test_a_small_unloved_film_goes_before_a_big_liked_one(self):
        self.assertAlmostEqual(offload_value(60, 50), 15.0)
        self.assertAlmostEqual(offload_value(20, 10), 16.2)


if __name__ == "__main__":
    unittest.main()
