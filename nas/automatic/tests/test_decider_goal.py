"""How full each volume may get: made-up disks, nothing read from this one."""
import os
import shutil
import tempfile
import types
import unittest
from datetime import date

from automatic.decider.goal import Goals, Volume, episodes_ahead
from automatic.store import Store

ONE, TWO, THREE = "/queue/Disk1", "/queue/Disk2", "/queue/Disk3"
TODAY = date(2027, 4, 20)


class Sums(unittest.TestCase):
    def test_room_and_what_must_leave(self):
        v = Volume("A", ONE, size=1000, free=50, goal=90)
        self.assertEqual((v.full, v.room, v.must_leave), (95.0, 0, 50))
        v = Volume("B", TWO, 1000, 200, 90)
        self.assertEqual((v.full, v.room, v.must_leave), (80.0, 100, 0))

    def test_what_is_on_its_way_counts_as_there(self):
        v = Volume("A", ONE, 1000, 200, 90, coming=80)
        self.assertEqual((v.full, v.room, v.must_leave), (80.0, 20, 0))
        v = Volume("A", ONE, 1000, 200, 90, coming=80, episodes=50)
        self.assertEqual((v.full, v.room, v.must_leave), (80.0, 0, 30))

    def test_the_coming_months_episodes_count_as_there(self):
        dates = ["2027-04-19", "2027-04-20", "2027-04-27", "2027-05-04", "2027-05-20", "2027-05-21"]
        self.assertEqual(episodes_ahead([(ONE + "/TV-Shows/Example Show", dates, [10, 20, 30, 900])], TODAY), {ONE: 80})
        self.assertEqual(episodes_ahead([(ONE + "/TV-Shows/Example Show", dates[1:3], [10, 21]), (ONE + "/tv-automated/Third Show", dates[1:2], [7]),
                                         (TWO + "/TV-Shows/Quiet Orbit", dates[1:2], [5])], TODAY), {ONE: 38, TWO: 5})

    def test_a_show_without_a_file_or_a_date_counts_nothing(self):
        shows = [(ONE + "/TV-Shows/Example Show", ["2027-04-21"], []), (ONE + "/TV-Shows/Third Show", ["", None, "2027"], [10])]
        self.assertEqual(episodes_ahead(shows, TODAY), {})


class Disks(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp)
        self.store, self.lines = Store(os.path.join(tmp, "automatic.db")), []
        self.addCleanup(self.store.close)
        self.disks = {ONE: (1, 1000, 50), TWO: (2, 1000, 200), THREE: (3, 2000, 1000)}      # device, size, free
        self.goals = self.make([THREE, ONE, TWO])

    def make(self, paths):
        return Goals(self.store, paths, self.lines.append, stat=self.stat, device=lambda path: self.disks[path][0])

    def stat(self, path):
        if self.disks[path] is None:
            raise OSError("not there")
        _, size, free = self.disks[path]
        return types.SimpleNamespace(f_frsize=1, f_blocks=size, f_bavail=free, f_bfree=free + 5)

    def seen(self, **kw):
        return [(v.shelf, v.path, v.size, v.free, v.goal) for v in self.goals.volumes(**kw)]

    def test_the_shelves_are_named_in_a_fixed_order(self):
        self.assertEqual(self.seen(), [("A", ONE, 1000, 50, 90), ("B", TWO, 1000, 200, 90), ("C", THREE, 2000, 1000, 90)])

    def test_what_comes_is_kept_with_its_volume(self):
        got = self.goals.volumes(coming={TWO: 30}, episodes={TWO: 40, ONE: 1})
        self.assertEqual([(v.coming, v.episodes) for v in got], [(0, 1), (30, 40), (0, 0)])

    def test_the_coming_episodes_are_remembered_until_they_are_counted_again(self):
        self.goals.expect({TWO: 40})
        self.assertEqual([v.episodes for v in self.goals.volumes()], [0, 40, 0])
        self.assertEqual([v["episodes"] for v in self.make([TWO]).listed()["volumes"]], [40], "after a restart too")
        self.goals.expect({ONE: 5})
        self.assertEqual([v.episodes for v in self.goals.volumes()], [5, 0, 0])

    def test_a_goal_is_a_whole_number_from_50_to_95(self):
        for bad in (49, 96, "90", 90.5, True, None):
            with self.assertRaises(ValueError):
                self.goals.set(TWO, bad)
        with self.assertRaises(ValueError):
            self.goals.set("/queue/Other", 80)
        self.goals.set(TWO, 85), self.goals.set(ONE, 95), self.goals.set(ONE, 50)
        self.goals = self.make([ONE, TWO, THREE])
        self.assertEqual([goal for *_, goal in self.seen()], [50, 85, 90])

    def test_a_volume_that_cannot_be_read_is_left_out_and_said(self):
        for gone in (None, (2, 0, 0)):
            with self.subTest(gone):
                self.lines.clear()
                self.disks[TWO] = gone
                for _ in range(3):
                    self.assertEqual([shelf for shelf, *_ in self.seen()], ["A", "C"], "the others keep their letters")
                self.assertEqual(len(self.lines), 1)
                self.disks[TWO] = (2, 1000, 200)
                self.assertEqual(len(self.seen()), 3)

    def test_two_paths_on_one_disk_are_one_volume(self):
        self.disks[TWO] = (1, 1000, 50)
        self.assertEqual([path for _, path, *_ in self.seen()], [ONE, THREE])
        self.assertEqual(self.lines, [], "that is how it is set up, and no fault")


if __name__ == "__main__":
    unittest.main()
