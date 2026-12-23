"""GET /v1/nfo/missing: which shows lack episodes, and whether their volume has room (made-up titles only)."""
import json
import os
import types
import unittest
from unittest import mock

import test_nfo_api

TV, AUTO, TV3 = "/queue/Disk2/TV-Shows", "/queue/Disk2/tv-automated", "/queue/Disk3/TV-Shows"


class Missing(unittest.TestCase):
    # The real handler on a free port, as the other /v1/nfo tests run it.
    setUp, call = test_nfo_api.Endpoints.setUp, test_nfo_api.Endpoints.call

    def index(self, path, n, linked=0, size=0, unconfirmed=0, kind="show"):
        self.store.nfo_index(path, kind, None, "", 1, 1,
                             json.dumps({"n": n, "linked": linked, "bytes": size, "unconfirmed": unconfirmed}))

    def missing(self):
        code, got = self.call("GET", "/v1/nfo/missing")
        self.assertEqual(code, 200)
        return got

    def test_missing_lists_shows_with_missing_episodes_most_first(self):
        self.index(f"{TV}/B Show", 2, 1, 900)
        self.index(f"{TV}/C Show", 5, 5, 4000)
        self.index(f"{TV}/A Show", 2)
        self.index(f"{TV}/Unsure Show", 0, unconfirmed=7)
        self.store.nfo_index(f"{TV}/Not Counted", "show", None, "", 1, 1)       # written before the lists were
        got = self.missing()
        self.assertEqual([(m["show"], m["missing_real"], m["with_links"], m["est_bytes"]) for m in got],
                         [("C Show", 5, 5, 4000), ("A Show", 2, 0, 0), ("B Show", 2, 1, 900)])
        self.assertEqual(set(got[0]), {"show", "missing_real", "with_links", "est_bytes", "volume", "volume_free_bytes"})

    def test_free_space_is_the_shows_own_volume(self):
        disk3 = os.path.join(self.tmp, "Disk3")
        os.makedirs(disk3)
        self.nfo.ctx.paths.relay_map["/queue/Disk3"] = disk3
        self.nfo.ctx.paths.relay_map["/queue/Disk4"] = os.path.join(self.tmp, "Disk4")          # not mounted
        for path in (f"{TV}/A Show", f"{TV3}/B Show", "/queue/Disk4/TV-Shows/C Show", f"{TV3}/D Show"):
            self.index(path, 1)
        asked = []

        def statvfs(path):
            asked.append(path)
            if not os.path.isdir(path):
                raise FileNotFoundError(path)
            return types.SimpleNamespace(f_bavail=30 if path == disk3 else 20, f_frsize=1000, f_bfree=99, f_bsize=1)
        with mock.patch("automatic.nfo.service.os.statvfs", statvfs):
            got = self.missing()
        self.assertEqual([(m["show"], m["volume"], m["volume_free_bytes"]) for m in got],
                         [("A Show", "/queue/Disk2", 20000), ("B Show", "/queue/Disk3", 30000),
                          ("C Show", "/queue/Disk4", None), ("D Show", "/queue/Disk3", 30000)])
        self.assertEqual(len(asked), 3, "each volume once")

    def test_missing_is_404_when_the_writer_is_off(self):
        self.api.nfo_api = None
        self.assertEqual(self.call("GET", "/v1/nfo/missing"), (404, {"error": "no such endpoint"}))

    def test_a_show_in_two_roots_is_one_row(self):
        self.index(f"{TV}/Example Show", 3)
        self.index(f"{AUTO}/Example Show", 0)                # the lists count a show's missing in one of its folders
        self.assertEqual([m["show"] for m in self.missing()], ["Example Show"])

    def test_a_show_whose_two_folders_each_miss_something_is_one_row(self):
        for path, n, linked, size in ((f"{TV}/Example Show", 3, 0, 0), (f"{AUTO}/Example Show (2009)", 1, 1, 700), (f"{TV}/B Show", 2, 0, 0)):
            self.index(path, n, linked, size)
        for path in (f"{TV}/Example Show", f"{AUTO}/Example Show (2009)"):
            self.store.nfo_ids_set(path, ["tvdb://100001"])
        self.assertEqual([(m["show"], m["missing_real"], m["with_links"], m["est_bytes"]) for m in self.missing()],
                         [("Example Show", 4, 1, 700), ("B Show", 2, 0, 0)])


if __name__ == "__main__":
    unittest.main()
