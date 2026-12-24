import os
import tempfile
import unittest

from automatic.space import GB, SeedboxSpace
from automatic.store import Store


class QB:
    def __init__(self):
        self.rows = [{"completed": 50 * GB}, {"completed": 5 * GB}]
        self.disk = 2182 * GB

    def get_json(self, path, params=None):
        assert path == "/api/v2/torrents/info"
        return self.rows

    def free_space(self):
        return self.disk


class Relay:
    def __init__(self, total):
        self.total = total

    def call(self, method, path, params=None, body=None):
        assert (method, path, params) == ("GET", "v1/stat", {"path": "/seedbox/downloads"})
        return {"bytes": self.total, "files": 1408}


class SpaceTest(unittest.TestCase):
    def setUp(self):
        self.store = Store(os.path.join(tempfile.mkdtemp(), "s.db"))
        self.addCleanup(self.store.close)
        self.qb = QB()
        self.now = [1000.0]
        self.space = SeedboxSpace(self.qb, self.store, Relay(57 * GB), log=lambda m: None,
                                  clock=lambda: self.now[0])

    def test_without_a_plan_size_it_is_qbittorrents_figure(self):
        self.assertEqual(self.space.free(), 2182 * GB)

    def test_with_a_plan_it_is_the_plan_less_what_the_account_holds(self):
        self.store.put("seedbox.quota_bytes", 750 * GB)
        self.assertEqual(self.space.free(), 695 * GB, "torrents only, until the seedbox is counted")
        self.space.measure()
        self.assertEqual(self.store.get("seedbox.other_bytes"), 2 * GB, "what torrents do not explain")
        self.assertEqual(self.space.free(), 693 * GB)
        view = self.space.view()
        self.assertEqual((view["quotaBytes"], view["usedBytes"], view["freeBytes"]), (750 * GB, 57 * GB, 693 * GB))

    def test_the_plan_size_is_checked(self):
        with self.assertRaisesRegex(ValueError, "between 1 GB"):
            self.space.set_quota(5)
        self.space.set_quota(0)
        self.assertIsNone(self.space.quota())

    def test_a_full_plan_has_no_room_rather_than_less_than_none(self):
        self.store.put("seedbox.quota_bytes", 40 * GB)
        self.assertEqual(self.space.free(), 0)


if __name__ == "__main__":
    unittest.main()
