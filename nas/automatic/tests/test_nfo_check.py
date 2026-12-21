"""W4 Task 6: reading a scrape (or qB's tracker list) into a Check, and what a Check means."""
import unittest

from automatic.nfo.check import add_check, interpret, interpret_qb, is_alive, is_zero, status
from automatic.nfo.constants import CHECKS_KEPT
from automatic.nfo.types import Check

AT = "2026-12-21T12:00:00+00:00"


def pt(seeders, leechers=0, completed=0, tracker="udp://t.example.invalid:1337/announce"):
    """One tracker that answered."""
    return {"tracker": tracker, "ok": True, "seeders": seeders, "leechers": leechers, "completed": completed}


def nok(tracker="udp://quiet.example.invalid:6969/announce"):
    """One tracker that gave no answer: no counts at all, never zeros."""
    return {"tracker": tracker, "ok": False}


def qb(url, status, seeds, leeches=0, downloaded=0):
    return {"url": url, "status": status, "tier": 0, "num_peers": 0, "num_seeds": seeds,
            "num_leeches": leeches, "num_downloaded": downloaded, "msg": ""}


class InterpretTest(unittest.TestCase):
    def test_scrape_interpretation_lone_one_not_alive(self):
        c = interpret([pt(1), pt(0), pt(0)], AT)
        self.assertEqual((c.seeders, c.trackers, c.confirmed, c.method, c.at), (1, 3, 1, "scrape", AT))
        self.assertFalse(is_alive(c))
        self.assertFalse(is_zero(c))
        self.assertEqual(status([c]), "no-seeders")

    def test_one_confirmed_on_second_tracker_is_alive(self):
        c = interpret([pt(1), pt(1), pt(0)], AT)
        self.assertEqual((c.seeders, c.confirmed), (1, 2))
        self.assertTrue(is_alive(c))
        self.assertEqual(status([c]), "alive")
        self.assertTrue(is_alive(interpret([pt(2), pt(0)], AT)))          # ALIVE_MIN_SEEDERS on its own

    def test_dead_only_when_every_answering_tracker_says_zero(self):
        self.assertTrue(is_zero(interpret([pt(0), pt(0), nok()], AT)))
        self.assertFalse(is_zero(interpret([pt(0), pt(3)], AT)))

    def test_no_answer_is_unchecked_not_dead(self):
        c = interpret([nok(), nok("http://other.example.invalid/announce")], AT)
        self.assertEqual((c.seeders, c.trackers, c.confirmed), (0, 0, 0))
        self.assertFalse(is_zero(c))
        self.assertFalse(is_alive(c))
        self.assertEqual(status([c]), "unchecked")
        self.assertEqual(status([]), "unchecked")

    def test_counts_come_from_the_best_tracker(self):
        c = interpret([pt(3, leechers=9, completed=100), pt(7, leechers=2, completed=40), pt(5, leechers=30)], AT)
        self.assertEqual((c.seeders, c.leechers, c.completed), (7, 2, 40))

    def test_qb_rows_skip_disabled_and_minus_one(self):
        rows = [qb("** [DHT] **", 2, 40), qb("** [PeX] **", 2, 12), qb("** [LSD] **", 0, 0),   # swarm, not trackers
                qb("udp://a.example.invalid:1337/announce", 2, 4, leeches=3, downloaded=50),
                qb("udp://b.example.invalid:1337/announce", 2, -1),          # working, but no count: no answer
                qb("udp://c.example.invalid:1337/announce", 4, 0),           # not working
                qb("udp://d.example.invalid:1337/announce", 0, 9),           # disabled
                qb("udp://e.example.invalid:1337/announce", 2, 1)]
        c = interpret_qb(rows, AT)
        self.assertEqual((c.seeders, c.leechers, c.completed, c.trackers, c.confirmed, c.method),
                         (4, 3, 50, 2, 2, "qb"))
        self.assertEqual(interpret_qb([qb("udp://b.example.invalid:1337/announce", 2, -1)], AT).trackers, 0)

    def test_add_check_keeps_newest_eight(self):
        def at(i):
            return "2026-12-%02dT00:00:00+00:00" % (i + 1)
        checks = []
        for i in range(10):
            checks = add_check(checks, Check(at(i), i, 0, 0, 1, "scrape", 1 if i else 0))
        self.assertEqual(len(checks), CHECKS_KEPT)
        self.assertEqual([c.at for c in checks], [at(i) for i in range(9, 1, -1)])     # newest first
        self.assertEqual(status(checks), "alive")                                       # the newest decides


if __name__ == "__main__":
    unittest.main()
