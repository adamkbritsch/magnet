"""The .nfo package's shared constants (I5) and types (I2), exactly as the master plan names them."""
import unittest


class Basics(unittest.TestCase):
    def test_constants_match_the_master_plan(self):
        from automatic.nfo import constants as c
        self.assertEqual((c.MAX_LINKS, c.LOW_SCORE, c.CHECK_EVERY_DAYS, c.DEAD_CHECKS, c.METADATA_TIMEOUT_S,
                          c.RECHECK_MONTHS, c.REVIVE_SEEDERS, c.REVIVE_CHECKS, c.ALIVE_MIN_SEEDERS,
                          c.RENAME_GUARD_MAX, c.CHECK_CATEGORY),
                         (5, 60, 7, 4, 300, 6, 2, 2, 2, 50, "magnet-check"))
        self.assertEqual((c.NFO_MOVIE, c.NFO_SHOW, c.SCHEMA_VERSION, c.CHECKS_KEPT),
                         ("movie.nfo", "tvshow.nfo", 1, 8))
        self.assertEqual(c.VIDEO_EXTS, (".mkv", ".mp4", ".avi", ".m4v", ".mov", ".wmv"))

    def test_types_are_frozen_with_the_master_plans_fields(self):
        from dataclasses import fields, FrozenInstanceError
        from automatic.nfo.types import Candidate, Check, ScoredLink
        self.assertEqual([f.name for f in fields(Candidate)],
                         ["name", "infohash", "magnet", "seeders", "leechers", "size", "page", "site", "size_tol",
                          "confirmed"])
        self.assertEqual(Candidate("n", "h", None, 1, 0, 10, None, "s").size_tol, 0)
        self.assertEqual([f.name for f in fields(Check)],
                         ["at", "seeders", "leechers", "completed", "trackers", "method", "confirmed"])
        self.assertEqual([f.name for f in fields(ScoredLink)], ["id", "covers", "odds", "dep_key", "of"])
        with self.assertRaises(FrozenInstanceError):
            Check("t", 1, 0, 0, 1, "qb", 1).seeders = 2


if __name__ == "__main__":
    unittest.main()
